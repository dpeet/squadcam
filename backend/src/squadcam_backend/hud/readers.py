"""Per-frame HUD readers: decode a rendition at a fixed rate and read each frame.

Readers by region, chosen on measurement (HUD timeline spike, 2026-10-13): mean luma
for black frames, NCC text templates for the screen states (down, deploy), and
RapidOCR on 2x crops for the kill feed, the label row, the centre banner row and
the killer card. OCR is the whole cost: ~0.45 s a frame for the feed, ~0.86 s for the
label row and ~0.72 s for the banner on each frame it OCRs (the server, 2026-10-14). So the
killer-card OCR runs only while the game's card-gate template matches, because the card
is on screen only then, and the banner OCR only behind a contrast gate
(`banner_stroke_px`), because the row is empty on most frames.

OpenCV, ONNX Runtime and RapidOCR are imported lazily, inside the functions that need
them, so a missing wheel surfaces as an ImportError the timeline stage records in
`hud_events_json.error` instead of breaking the worker's import.
"""

from __future__ import annotations

import inspect
import json
import logging
import math
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from ..errors import describe, describe_exit, summarize
from .games import Box, GameHud

log = logging.getLogger(__name__)

W, H = 1280, 720
# OCR crops are upscaled 2x: the HUD text is ~9-12 px tall at 720p, and the spike read
# it reliably at 2x (1x is an untested optimisation held in reserve).
OCR_SCALE = 2
# A source capture is decoded at the 2x OCR grid, so a region cut at box x OCR_SCALE has
# exactly the pixel size of a rendition's 2x crop (OCR cost per frame unchanged) while
# its pixels come from the source: cropping at the source's scale (box x height/720) and
# resizing to that size, done once per frame by the decode's own scaler (D17).
W2, H2 = W * OCR_SCALE, H * OCR_SCALE
# The source is read only when its duration is within this of the rendition's, because
# the rendition is the whole source re-encoded from t=0 (process.process_clip) and every
# stored time is rendition time; all 277 BF6 pairs on 2026-10-14 were within 0.04 s.
SOURCE_DURATION_TOLERANCE_S = 0.5
PROBE_TIMEOUT_S = 30  # an ffprobe of a local file returns in well under a second


class HudDecodeError(RuntimeError):
    """ffmpeg failed while decoding the rendition (its stderr tail is the message)."""


class HudDecodeTimeout(RuntimeError):
    """The watchdog killed ffmpeg because the stage budget ran out mid-decode."""


@dataclass
class FeedLine:
    """One kill-feed row: its centre y (the icon crop's row), killer (None for an
    environment death), victim, and the lower OCR confidence of the two names."""

    y: int
    killer: str | None
    victim: str
    conf: float
    # The weapon icon's (w, h) from the colour-mask segmentation, or None when no icon
    # ink was found between the names (comms lines, fading rows).
    icon: tuple[int, int] | None = None


@dataclass
class FrameRead:
    t: float
    luma: float
    ncc: dict[str, float] = field(default_factory=dict)
    feed: list[FeedLine] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    # Killer-card fields (killer, title, weapon, weapon_class) read by position; None
    # when the card gate did not match.
    card: dict[str, str] | None = None
    # Centre banner row OCR strings (empty when the game has no banner box).
    banners: list[str] = field(default_factory=list)
    ocr_s: float = 0.0
    # OCR seconds by region (feed, label, banner, card), so one region's cost is
    # measurable; `ocr_s` is their total.
    ocr_region_s: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> FrameRead:
        feed = []
        for ln in d.get("feed") or []:
            icon = ln.get("icon")
            feed.append(FeedLine(
                y=int(ln["y"]), killer=ln.get("killer"), victim=str(ln["victim"]),
                conf=float(ln.get("conf", 0.0)),
                icon=(int(icon[0]), int(icon[1])) if icon else None,
            ))
        return cls(
            t=float(d["t"]), luma=float(d["luma"]), ncc=dict(d.get("ncc") or {}), feed=feed,
            labels=list(d.get("labels") or []), card=d.get("card"),
            banners=list(d.get("banners") or []), ocr_s=float(d.get("ocr_s", 0.0)),
            ocr_region_s={k: float(v) for k, v in (d.get("ocr_region_s") or {}).items()},
        )


@dataclass(frozen=True)
class HudInput:
    """What the reader decodes: `path`, for a source the `iter_frames` filters
    (`retime_vf`, `source_vf`; None for the rendition), and `record`, stored as
    `hud_events_json.input`: {"read": "source", "height", "tonemapped"} or
    {"read": "rendition", "fallback": <why not the source>}."""

    path: Path
    record: dict[str, Any]
    retime_vf: str | None = None
    source_vf: str | None = None
    # The format a QSV decode of the source downloads its frames in (p010le for a
    # 10-bit source, nv12 for 8-bit; see qsv_decode_format), or None to decode on the CPU.
    qsv_format: str | None = None


def _probe(path: Path, *, diag: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Duration, start time, codec, height, color_transfer, pix_fmt, r_frame_rate, time base and every packet's pts
    (sorted: presentation order) of `path`'s first video stream, or None when ffprobe
    cannot read it (recording the `describe_exit` / `describe` detail in `diag["error"]`
    when `diag` is provided). Packets only, so nothing is decoded (~0.3 s on a 4K 45 s clip)."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
             ("format=duration,start_time:stream=codec_name,height,color_transfer,pix_fmt,"
              "r_frame_rate,time_base:packet=pts"),
             "-of", "json", str(path)],
            capture_output=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, timeout=PROBE_TIMEOUT_S, check=False,
        )
        if out.returncode != 0:
            detail = describe_exit(out)
            log.warning("hud: ffprobe exited %s on %s (%s)",
                        out.returncode, path.name, summarize(detail))
            if diag is not None:
                diag["error"] = detail
            return None
        body = json.loads(out.stdout or "{}")
        stream = (body.get("streams") or [{}])[0]
        return {"duration": float(body["format"]["duration"]),
                "start": Fraction(str(body["format"].get("start_time") or "0")),
                "height": int(stream["height"]),
                "trc": str(stream.get("color_transfer") or ""),
                "pix_fmt": str(stream.get("pix_fmt") or ""),
                "codec": str(stream.get("codec_name") or ""),
                "rate": Fraction(str(stream["r_frame_rate"])),
                "time_base": Fraction(str(stream["time_base"])),
                "pts": sorted(int(p["pts"]) for p in body.get("packets") or [])}
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, IndexError,
            ZeroDivisionError) as exc:
        detail = describe(exc)
        log.warning("hud: probing %s failed (%s)", path.name, summarize(detail))
        if diag is not None:
            diag["error"] = detail
        return None


def rendition_slots(pts: list[int], time_base: Fraction, rate: Fraction) -> list[int]:
    """Where the rendition encode put each source frame, in 1/rate slots: ffmpeg's
    VFR sync rounds a frame's time to the nearest slot and never reuses one, so a frame
    lands on max(previous + 1, round(t x rate)) (checked against 268 of the 277 BF6
    pairs, 2026-10-14; the other 9 are pre-2026-09 renditions off the slot grid). The
    rendition is the whole source from t=0 (process.process_clip), so its frame k is the
    source's frame k at slot k's time. `RETIME_VF` does the same in the decode."""
    out: list[int] = []
    for p in pts:
        x = p * time_base * rate
        r = math.floor(x + Fraction(1, 2)) if x >= 0 else -math.floor(-x + Fraction(1, 2))
        out.append(r if not out else max(out[-1] + 1, r))
    return out


# `rendition_slots` as filters ahead of the fps filter: settb onto the 1/rate base rounds
# each time to the nearest slot (half away from zero), setpts keeps slots increasing.
RETIME_VF = ("settb={den}/{num},"
             "setpts='if(isnan(PREV_OUTPTS),PTS,max(PREV_OUTPTS+1,PTS))'")


def choose_input(source: Path | None, rendition: Path) -> HudInput:
    """The source capture when it is readable and on the rendition's clock, else the
    rendition. Only reads: the source sits in a player's Resilio tree.

    On the rendition's clock means its frames, retimed by `rendition_slots`, land on
    exactly the rendition's frame times, so the fps filter samples the same frames and
    every stored time stays rendition time; without the retime a frame on a slot edge
    flips to its neighbour (309 at 2 fps showed the next frame on all 40 samples)."""

    def fallback(reason: str, **extra: Any) -> HudInput:
        return HudInput(rendition, {"read": "rendition", "fallback": reason, **extra})

    if source is None:
        return fallback("no_source")
    if not source.is_file():
        return fallback("source_missing")
    src_diag: dict[str, Any] = {}
    src = _probe(source, diag=src_diag)
    if src is None:
        return fallback(
            "source_unreadable",
            **({"source_probe_error": src_diag["error"]} if "error" in src_diag else {}),
        )
    rend_diag: dict[str, Any] = {}
    rend = _probe(rendition, diag=rend_diag)
    if rend is None:
        return fallback(
            "rendition_unprobed",
            **({"rendition_probe_error": rend_diag["error"]} if "error" in rend_diag else {}),
        )
    # Two empty packet lists would pass the clock check below as equal.
    if not src["pts"] or not rend["pts"]:
        return fallback("packets_missing", source_packets=len(src["pts"]),
                        rendition_packets=len(rend["pts"]))
    if abs(src["duration"] - rend["duration"]) > SOURCE_DURATION_TOLERANCE_S:
        return fallback("duration_mismatch", source_s=round(src["duration"], 3),
                        rendition_s=round(rend["duration"], 3))
    # The ffmpeg CLI subtracts each input's start_time from its frames, so equal packet
    # clocks under different start times would still put the labels on different frames.
    if src["start"] != rend["start"]:
        return fallback("start_mismatch", source_start=str(src["start"]),
                        rendition_start=str(rend["start"]))
    rate = rend["rate"]
    if rate <= 0 or rate != src["rate"]:
        return fallback("rate_mismatch", source_rate=str(src["rate"]),
                        rendition_rate=str(rend["rate"]))
    want = [p * rend["time_base"] * rate for p in rend["pts"]]
    if rendition_slots(src["pts"], src["time_base"], rate) != want:
        return fallback("clock_mismatch")
    from ..process import video_filter

    vf, tonemapped = video_filter(src["trc"], W2, H2, resize_first=False)
    return HudInput(source, {"read": "source", "height": src["height"],
                             "tonemapped": tonemapped},
                    retime_vf=RETIME_VF.format(den=rate.denominator, num=rate.numerator),
                    source_vf=vf, qsv_format=qsv_decode_format(src["codec"], src["pix_fmt"]))


# 4:2:0 sources only: the QSV decoder hands back nv12 (8-bit) or p010 (10-bit) surfaces.
_QSV_FORMATS = {"yuv420p": "nv12", "yuvj420p": "nv12", "nv12": "nv12",
                "yuv420p10le": "p010le", "p010le": "p010le"}
# Codecs whose QSV decode matched libavcodec bit for bit through the HUD chain (AV1 8/10-bit
# captures, HEVC Main10 PQ and HLG; the server UHD 730, 2026-10-17); add one only after the same
# check. H.264 stays on the CPU: on a capture with a dropped frame (307) the iGPU conceals
# the gap differently, so 27 frames differ from the decode the rendition was cut from, and
# High 10 doesn't decode; a 720p H.264 capture is cheap on the CPU anyway.
_QSV_CODECS = {"av1", "hevc"}


def qsv_decode_format(codec: str, pix_fmt: str) -> str | None:
    """The hwdownload format for a QSV decode of a `codec`/`pix_fmt` stream, or None when
    the source should be decoded on the CPU."""
    return _QSV_FORMATS.get(pix_fmt) if codec in _QSV_CODECS else None


_qsv_probe_error: dict[str, Any] | None = None


def qsv_probe_error() -> dict[str, Any] | None:
    """The `errors.describe` / `describe_exit` detail from a failed `qsv_decode_available`
    probe in this process, or None."""
    return dict(_qsv_probe_error) if _qsv_probe_error is not None else None


@lru_cache(maxsize=1)
def qsv_decode_available() -> bool:
    """Whether ffmpeg can open the QSV device here (the server's iGPU; not the Mac or a host
    without /dev/dri), probed once per process. A codec the iGPU can't decode still
    fails at decode time, and build_timeline then decodes on the CPU."""
    global _qsv_probe_error
    try:
        out = subprocess.run(
            ["ffmpeg", "-v", "error", "-nostdin", "-init_hw_device", "qsv=hw",
             "-f", "lavfi", "-i", "nullsrc=s=64x64:d=0.04", "-f", "null", "-"],
            capture_output=True, encoding="utf-8", errors="replace",
            timeout=PROBE_TIMEOUT_S, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        detail = describe(exc)
        _qsv_probe_error = detail
        log.info("hud: QSV decode unavailable (%s)", summarize(detail))
        return False
    if out.returncode == 0:
        _qsv_probe_error = None
        return True
    detail = describe_exit(out)
    _qsv_probe_error = detail
    log.info("hud: QSV decode unavailable (exit %s: %s)", out.returncode, summarize(detail))
    return False


def frame_720(img: np.ndarray) -> np.ndarray:
    """`img` on the 1280x720 box grid: a source frame (W2xH2) area-downscaled, a
    rendition frame as is."""
    if img.shape[:2] == (H, W):
        return img
    import cv2

    return cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA)


def iter_frames(
    rendition: Path, fps: float, timeout_s: float | None = None, *,
    retime_vf: str | None = None, source_vf: str | None = None,
    qsv_format: str | None = None,
) -> Iterator[tuple[float, np.ndarray]]:
    """Yield `(t, bgr)` frames sampled at `fps` through one ffmpeg rawvideo pipe.

    With `choose_input`'s filters for a source capture the frames are W2xH2: the
    source is retimed onto the rendition's clock (`retime_vf`), sampled by the same fps
    filter, then scaled or tonemapped (`source_vf`), so each label shows the same
    frame as the rendition's decode (the rendition is the whole source from t=0).

    Frame i is labelled t = i/fps (the fps filter's output grid), but its picture is the
    last source frame before t + 0.5/fps (the filter rounds each source frame to the
    nearest slot and keeps the last; measured on 309: 2 fps "16.5" is source 16.733,
    4 fps "16.5" is 16.617). The label is kept, because it centres the sampling error on
    an event's onset, and nothing seeks the rendition by it (`timeline.RowCrop`).
    Scaled to 1280x720 so the registry boxes hold even if a rendition is ever another
    16:9 size. Raises
    HudDecodeError when ffmpeg exits non-zero; closing the generator early (the stage
    budget ran out) kills ffmpeg. `timeout_s` arms a watchdog that kills ffmpeg once it
    elapses, because a wedged decoder blocks the pipe read forever and the caller's
    between-frames deadline check never runs; a kill by it raises HudDecodeTimeout.
    stderr goes to a temp file, because a PIPE drained only after stdout ends can fill
    and deadlock ffmpeg.

    `qsv_format` (a source only) decodes on the iGPU and downloads only the sampled
    frames, after the fps filter, in that format: 76.4 -> 70.4 s and 646 -> 561 CPU s
    on 314's HUD read, every frame's text identical (the server, 2026-10-16).
    """
    hw: list[str] = []
    if source_vf:
        download = f"hwdownload,format={qsv_format}" if qsv_format else None
        vf = ",".join(f for f in (retime_vf, f"fps={fps}", download, source_vf) if f)
        w, h = W2, H2
        if qsv_format:
            hw = ["-init_hw_device", "qsv=hw", "-hwaccel", "qsv",
                  "-hwaccel_output_format", "qsv"]
    else:
        vf, w, h = f"fps={fps},scale={W}:{H}", W, H
    cmd = [
        "ffmpeg", "-v", "error", "-nostdin", *hw, "-i", str(rendition), "-an",
        "-vf", vf, "-f", "rawvideo", "-pix_fmt", "bgr24", "-",
    ]
    with tempfile.TemporaryFile() as errfile:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errfile)
        assert proc.stdout is not None
        fired = threading.Event()

        def _kill() -> None:
            fired.set()
            proc.kill()

        watchdog = threading.Timer(timeout_s, _kill) if timeout_s is not None else None
        if watchdog is not None:
            watchdog.daemon = True
            watchdog.start()
        n = w * h * 3
        i = 0
        try:
            while True:
                buf = proc.stdout.read(n)
                if len(buf) < n:
                    break
                yield i / fps, np.frombuffer(buf, np.uint8).reshape(h, w, 3)
                i += 1
            code = proc.wait(timeout=30)
            if fired.is_set():
                raise HudDecodeTimeout(f"ffmpeg killed after {timeout_s:.0f}s")
            if code != 0:
                errfile.seek(0)
                err = errfile.read().decode("utf-8", "replace")
                raise HudDecodeError(f"ffmpeg exited {code}: {err[-500:].strip()}")
        finally:
            if watchdog is not None:
                watchdog.cancel()
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
            proc.stdout.close()


def crop(img: np.ndarray, box: Box) -> np.ndarray:
    x, y, w, h = box
    return img[y : y + h, x : x + w]


@lru_cache(maxsize=8)
def load_templates(game: GameHud) -> dict[str, np.ndarray]:
    """The game's grayscale text templates by name; a missing file is left out, so its
    state simply never matches (the slow acceptance test catches a lost template)."""
    import cv2

    out: dict[str, np.ndarray] = {}
    for spec in game.templates:
        path = game.template_dir / spec.file
        if path.is_file():
            img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
            if img is not None:
                out[spec.name] = img
    return out


_engines = threading.local()
_build_lock = threading.Lock()
_spin: str | None = None  # "off" once ORT's spin-wait is turned off, "on" when it can't be


def ocr_spin() -> str | None:
    """Whether the OCR engines' ONNX Runtime threads spin-wait ("on"/"off"), or None
    before the first engine is built; recorded as hud_events_json.input.spin."""
    return _spin


def _turn_off_ort_spinning() -> str:
    """Make every ORT session rapidocr builds from now on sleep instead of spin-waiting
    between ops, because with several OCR workers the spinning threads burn the cores
    the other workers need: at 3 workers x 2 threads it cut 314's HUD read from 434 to
    320 CPU s and 48.7 to 46.9 s, text identical (the server, 2026-10-16). rapidocr 3.10 has
    no setting for it, so this wraps its static OrtInferSession._init_sess_opts; if a
    rapidocr update moves or reshapes that, log it and keep spinning rather than fail
    the stage (deploys run no tests)."""
    try:
        from rapidocr.inference_engine.onnxruntime import main as ort_main
    except ImportError:
        log.warning("hud: rapidocr's ORT session module moved; OCR spin-wait stays on")
        return "on"
    cls = getattr(ort_main, "OrtInferSession", None)
    orig = getattr(cls, "_init_sess_opts", None)
    if (cls is None or not callable(orig)
            or not isinstance(inspect.getattr_static(cls, "_init_sess_opts"), staticmethod)):
        log.warning("hud: rapidocr's OrtInferSession._init_sess_opts moved; OCR spin-wait stays on")
        return "on"
    if getattr(orig, "kf_no_spin", False):
        return "off"

    def init_sess_opts(*args: Any, **kwargs: Any) -> Any:
        opts = orig(*args, **kwargs)
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        return opts

    init_sess_opts.kf_no_spin = True  # ty: ignore[missing-attribute]
    cls._init_sess_opts = staticmethod(init_sess_opts)
    return "off"


def ocr_engine(threads: int) -> Any:
    """This thread's RapidOCR engine for a thread cap, built once per thread (model load
    ~1 s), because timeline._read_frames reads frames on a pool of worker threads and
    one engine shared across them isn't safe to call concurrently.

    `intra_op_num_threads` caps ONNX Runtime, because uncapped it spreads over every
    core and starves the single worker's other work (spike: 12 cores busy).
    """
    cache = getattr(_engines, "by_threads", None)
    if cache is None:
        cache = _engines.by_threads = {}
    if threads not in cache:
        cache[threads] = _build_engine(threads)
    return cache[threads]


def _warm_image() -> np.ndarray:
    """A line of text, so a first call runs detection, the angle classifier and
    recognition."""
    import cv2

    img = np.full((64, 320, 3), 255, np.uint8)
    cv2.putText(img, "KILL 100", (10, 45), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 2)
    return img


def _build_engine(threads: int) -> Any:
    """A RapidOCR engine, built and run once on a line of text while holding a lock,
    because rapidocr downloads a missing model on first use straight into its package
    dir (not part of the image, so after every rebuild), and the OCR workers' first
    calls would otherwise race on the same files."""
    global _spin
    from rapidocr import RapidOCR

    with _build_lock:
        if _spin is None:
            _spin = _turn_off_ort_spinning()
        engine = RapidOCR(params={
            "EngineConfig.onnxruntime.intra_op_num_threads": threads,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            # An empty crop is the common case (no feed line yet); rapidocr logs every
            # one at WARNING otherwise.
            "Global.log_level": "error",
        })
        engine(_warm_image())
        return engine


def mean_luma(img: np.ndarray) -> float:
    import cv2

    return float(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).mean())


def ncc(gray: np.ndarray, search: Box, tpl: np.ndarray) -> float:
    """Best normalised cross-correlation of `tpl` inside `search` (-1..1)."""
    import cv2

    region = crop(gray, search)
    if region.shape[0] < tpl.shape[0] or region.shape[1] < tpl.shape[1]:
        return 0.0
    return float(cv2.matchTemplate(region, tpl, cv2.TM_CCOEFF_NORMED).max())


# RapidOCR's detector scales a crop until its SHORT side is 736 px (limit_type "min"),
# so a wide, short crop runs detection on a huge image: the 2x banner crop (680x108)
# became ~4600x736 and took ~2.0 s a frame on 294, against ~0.65 s padded with black
# to 2:1 (measured 2026-10-14, the server at load ~10, same text read).
MAX_OCR_ASPECT = 2.0


# Banner OCR gate: OCR the banner row only when its crop holds thin strokes brighter
# than their surroundings (a 5x5 white top-hat on the max colour channel, so orange
# RETURN TO COMBAT AREA and SQUAD WIPE count as well as white text; their luma stays
# under 200, so a plain brightness test misses them). Measured over 1,138 2 fps frames
# of 19 clips holding 101 stakes-banner frames (2026-10-14): the weakest real banner
# (162's SQUAD WIPE at 39.0 s) has 416 stroke pixels, so 200 keeps every banner with a
# 2x margin and skips ~46 % of the acceptance clips' frames (flat, dark or blurred rows).
# The top-hat level a stroke pixel must reach: 40, because the dark-row noise test's
# 0-30 levels stay under it while 162's weak SQUAD WIPE still has 416 pixels there
# (159 at 60). The 5x5 kernel is the smallest that keeps 162 over 200 (194 at 3x3), and
# a larger one admits more of the band's soft gradients (fixtures in
# tests/fixtures/hud, measured 2026-10-15).
BANNER_STROKE_DELTA = 40
BANNER_STROKE_KERNEL = 5
BANNER_MIN_STROKE_PX = 200


def banner_stroke_px(img: np.ndarray, box: Box) -> int:
    """Pixels in the banner crop that are text-stroke-like (see BANNER_MIN_STROKE_PX)."""
    import cv2

    v = crop(img, box).max(axis=2)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (BANNER_STROKE_KERNEL, BANNER_STROKE_KERNEL))
    return int((cv2.morphologyEx(v, cv2.MORPH_TOPHAT, kernel) >= BANNER_STROKE_DELTA).sum())


def ocr_crop(img: np.ndarray, box: Box, scale: int = OCR_SCALE,
             hires: np.ndarray | None = None) -> np.ndarray:
    """The region as OCR sees it: cut from `hires` (a W2xH2 source frame) at box x
    OCR_SCALE when given, else cut from the 720p `img` and upscaled by `scale`."""
    import cv2

    if hires is not None and scale == OCR_SCALE:
        return crop(hires, (box[0] * scale, box[1] * scale, box[2] * scale, box[3] * scale))
    c = crop(img, box)
    if scale != 1:
        c = cv2.resize(c, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    return c


def ocr_boxes(engine: Any, img: np.ndarray, box: Box, scale: int = OCR_SCALE,
              *, pad_wide: bool = False, hires: np.ndarray | None = None) -> list[dict]:
    """OCR one region; each hit as {text, conf, x0, x1, y0, y1} in frame pixels.
    `pad_wide` pads the scaled crop with black below it to at most MAX_OCR_ASPECT
    (width over height); the padding is below the text, so coordinates are unchanged.
    `hires` is the source frame the crop is cut from (`ocr_crop`).

    rapidocr 3.x returns a result object whose `boxes` (N x 4 x 2 corners), `txts`
    and `scores` are None when nothing was found.
    """
    c = ocr_crop(img, box, scale, hires)
    if pad_wide and c.shape[1] > MAX_OCR_ASPECT * c.shape[0]:
        padded = np.zeros((int(c.shape[1] / MAX_OCR_ASPECT), c.shape[1], *c.shape[2:]), c.dtype)
        padded[: c.shape[0]] = c
        c = padded
    res = engine(c)
    boxes, txts, scores = res.boxes, res.txts, res.scores
    if boxes is None or txts is None or scores is None:
        return []
    out = []
    for pts, text, conf in zip(boxes, txts, scores, strict=False):
        xs = [float(p[0]) / scale + box[0] for p in pts]
        ys = [float(p[1]) / scale + box[1] for p in pts]
        out.append({
            "text": str(text), "conf": round(float(conf), 2),
            "x0": int(min(xs)), "x1": int(max(xs)), "y0": int(min(ys)), "y1": int(max(ys)),
        })
    return out


def _feed_text(text: str) -> bool:
    """A feed OCR box worth keeping: 3+ characters, or 2 with a letter, because
    gamertags can be two characters (Zi, clip 312) while 2-digit boxes are distances
    and counters (`51` at the region's edge on 307)."""
    t = text.strip()
    return len(t) >= 3 or (len(t) == 2 and any(ch.isalpha() for ch in t))


def feed_rows(boxes: list[dict], right_edge: int) -> list[dict]:
    """Group kill-feed OCR boxes into rows: killer = leftmost text, victim = rightmost
    (the feed is right-aligned). Rows ending left of `right_edge` are dropped."""
    boxes = sorted((b for b in boxes if _feed_text(b["text"])),
                   key=lambda b: (b["y0"] + b["y1"]) / 2)
    rows: list[list[dict]] = []
    cur: list[dict] = []
    for b in boxes:
        yc = (b["y0"] + b["y1"]) / 2
        if cur and abs(yc - (cur[-1]["y0"] + cur[-1]["y1"]) / 2) > 7:
            rows.append(cur)
            cur = []
        cur.append(b)
    if cur:
        rows.append(cur)
    out = []
    for r in rows:
        r.sort(key=lambda b: b["x0"])
        if r[-1]["x1"] < right_edge:
            continue
        victim = r[-1]
        killer = r[0] if len(r) > 1 else None
        out.append({"y": int((victim["y0"] + victim["y1"]) / 2), "killer": killer, "victim": victim})
    return out


def _text_color(img: np.ndarray, b: dict) -> np.ndarray | None:
    """Median colour of the brightest third of pixels in the left part of an OCR box
    (the glyphs, not the background; the box can swallow the icon on its right)."""
    x0 = b["x0"]
    x1 = b["x0"] + max(8, int((b["x1"] - b["x0"]) * 0.6))
    patch = img[b["y0"] : b["y1"], x0:x1].reshape(-1, 3).astype(np.int32)
    if len(patch) == 0:
        return None
    v = patch.max(axis=1)
    sel = patch[v >= np.percentile(v, 67)]
    return np.median(sel, axis=0)


def icon_segments(img: np.ndarray, row: dict) -> list[dict] | None:
    """Killer-coloured ink between the killer's name and the victim's, split into
    column runs (gap >= 5 px). None when the row has no killer or no room."""
    k, v = row["killer"], row["victim"]
    if k is None:
        return None
    col = _text_color(img, k)
    if col is None:
        return None
    yc = row["y"]
    y0, y1 = max(0, yc - 10), yc + 10
    x0, x1 = k["x0"], v["x0"] - 1
    if x1 - x0 < 20:
        return None
    strip = img[y0:y1, x0:x1].astype(np.int32)
    dist = np.abs(strip - col.reshape(1, 1, 3)).sum(axis=2)
    bright = strip.max(axis=2) >= 0.6 * col.max()
    mask = (dist < 110) & bright
    # The headshot skull and platform badges take the victim's colour; keep only the
    # pixels nearer the killer's colour.
    vcol = _text_color(img, v)
    if vcol is not None:
        vdist = np.abs(strip - vcol.reshape(1, 1, 3)).sum(axis=2)
        mask &= dist < vdist
    mask = mask.astype(np.uint8)
    cols = mask.sum(axis=0) > 0
    runs: list[tuple[int, int]] = []
    start: int | None = None
    end = 0
    gap = 0
    for x, on in enumerate(cols):
        if on:
            if start is None:
                start = x
            gap = 0
            end = x
        elif start is not None:
            gap += 1
            if gap >= 5:
                runs.append((start, end))
                start, gap = None, 0
    if start is not None:
        runs.append((start, end))
    segs = []
    for a, b in runs:
        m = mask[:, a : b + 1]
        ys = np.where(m.sum(axis=1) > 0)[0]
        segs.append({"x0": x0 + a, "x1": x0 + b, "w": b - a + 1, "h": int(ys[-1] - ys[0] + 1)})
    return segs


def pick_icon(segs: list[dict] | None) -> dict | None:
    """The weapon icon: the rightmost killer-coloured run after the killer's name,
    skipping a headshot skull (~10x15) and an arrow (~12x8) right of it."""
    segs = [s for s in (segs or []) if s["w"] > 6 or s["h"] > 8]  # drop the squad/owner marker
    if len(segs) < 2:
        return None
    cand = segs[1:]  # segs[0] is the killer's name
    if len(cand) >= 2 and 8 <= cand[-1]["w"] <= 12 and 12 <= cand[-1]["h"] <= 16:
        cand = cand[:-1]
    if len(cand) >= 2 and cand[-1]["w"] <= 14 and cand[-1]["h"] <= 10:
        cand = cand[:-1]
    return cand[-1]


def card_fields(boxes: list[dict], game: GameHud) -> dict[str, str]:
    """Killer-card OCR boxes to named fields by position: each field is the boxes whose
    centre falls in its band, joined left to right. Positions, not line order, because
    the card also carries score pops (`+100`, `CAPTURE`) and a distance that OCR
    interleaves with the names."""
    out: dict[str, str] = {}
    for name, (lo, hi) in game.card_fields:
        hits = sorted(
            (b for b in boxes
             if lo <= (b["y0"] + b["y1"]) / 2 < hi and b["x0"] < game.card_max_x
             and b["text"].strip()),
            key=lambda b: b["x0"],
        )
        if hits:
            out[name] = " ".join(b["text"].strip() for b in hits)
    return out


def read_frame(t: float, frame: np.ndarray, game: GameHud, *, ocr_threads: int = 2) -> FrameRead:
    """Every reader on one BGR frame: a 1280x720 rendition frame, or a W2xH2 source
    frame, whose OCR crops are cut from it at full size while luma, templates and the
    icon colours read its 720p downscale."""
    import cv2

    hires = None if frame.shape[:2] == (H, W) else frame
    frame = frame_720(frame)
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    read = FrameRead(t=round(t, 3), luma=round(float(gray.mean()), 1))
    templates = load_templates(game)
    for spec in game.templates:
        tpl = templates.get(spec.name)
        if tpl is not None:
            read.ncc[spec.name] = round(ncc(gray, spec.search, tpl), 3)

    engine = ocr_engine(ocr_threads)
    t0 = time.monotonic()
    mark = t0

    def _lap(region: str) -> None:
        nonlocal mark
        now = time.monotonic()
        read.ocr_region_s[region] = round(now - mark, 3)
        mark = now

    for row in feed_rows(ocr_boxes(engine, frame, game.feed_box, hires=hires), game.feed_right_edge):
        icon = pick_icon(icon_segments(frame, row))
        k, v = row["killer"], row["victim"]
        read.feed.append(FeedLine(
            y=row["y"], killer=k["text"] if k else None, victim=v["text"],
            conf=min(b["conf"] for b in (k, v) if b),
            icon=(icon["w"], icon["h"]) if icon else None,
        ))
    _lap("feed")
    read.labels = [b["text"] for b in ocr_boxes(engine, frame, game.label_box, hires=hires)]
    _lap("label")
    # A gated-off banner row records no `banner` time, so stats count the OCR'd frames.
    if game.banner_box is not None and banner_stroke_px(frame, game.banner_box) >= BANNER_MIN_STROKE_PX:
        read.banners = [b["text"] for b in ocr_boxes(engine, frame, game.banner_box,
                                                     pad_wide=True, hires=hires)]
        _lap("banner")
    if read.ncc.get(game.card_gate, 0.0) >= game.ncc_on:
        read.card = card_fields(ocr_boxes(engine, frame, game.card_box, hires=hires), game)
        _lap("card")
    read.ocr_s = round(time.monotonic() - t0, 3)
    return read
