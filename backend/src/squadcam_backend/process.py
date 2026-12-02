"""Process (S3): HDR->SDR tonemap + transcode to a browser-playable web rendition.

Adapts the HDR-detect / tonemap approach of
`docs/reference/video_reference/reencode_video.py` (D7 "adapt, don't rebuild") but
targets **H.264** (libx264, or a hardware H.264 encoder picked by `_select_encoder`)
instead of the reference's HEVC — browsers don't universally play HEVC, and R4/D9
pin the web rendition to 720p H.264 progressive MP4 with +faststart. The reference file is left untouched; this is a new module.

Emits a 720p H.264 rendition + a single-frame JPEG thumbnail, and reports duration.
Requires ffmpeg + ffprobe on PATH.
"""

from __future__ import annotations

import logging
import os
import platform
import re
import shlex
import subprocess
import tempfile
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import TypedDict

from .config import Settings, get_settings
from .errors import describe, describe_exit, redact, summarize
from .probe import probe_duration

logger = logging.getLogger(__name__)

AUDIO_BITRATE_K = 128
CRF = 23  # libx264: good quality/size for a share rendition (ffmpeg-recipes table)
# A wedged thumbnail ffmpeg must not hold a thread — the detect-side re-cut runs on
# the single worker, and try/except can't catch a hang, only a timeout can (F1).
_THUMB_TIMEOUT_S = 120
# Frames the baseline decimates to before `thumbnail` picks the representative one
# — spans the whole clip without buffering every full-res frame (Phase 0.2).
_THUMB_BASELINE_FRAMES = 100
# VideoToolbox has no CRF; its constant-quality knob (-q:v) runs 0-100 with higher
# = better — the inverse of CRF — so it can't reuse the CRF value. 60 ≈ the CRF-23
# target for a 720p H.264 share rendition (matches the HEVC reference script's
# q:v 65, nudged for H.264's lower efficiency).
VIDEOTOOLBOX_QUALITY = 60

# Rendition bitrate ceiling. CRF/CQP alone let high-motion 720p balloon — a 45s BF6
# clip hit 27 Mbps / 155 MB, which fails Slack upload over the server's 50 Mbit uplink and
# blows the R12 public-playback budget. Cap peak bitrate so a rendition stays
# uploadable/streamable: libx264/NVENC keep quality-first CRF under a VBV cap; QSV's
# low-power VDENC ignores a cap in CQP mode, so it uses VBR (target + maxrate). 8 Mbps
# 720p is good for gameplay and a 45s clip lands ~45 MB (~7s to upload at 50 up).
RENDITION_MAXRATE_K = 8000
RENDITION_BUFSIZE_K = 16000  # 2x maxrate — standard VBV buffer
QSV_TARGET_K = 6000  # VBR average for QSV; maxrate is the ceiling

# HDR->SDR tonemap (CPU zscale), lifted from the reference. Input transfer +
# primaries/matrix are pinned so an untagged/mislabeled HDR clip can't fail with
# "no path between colorspaces". Ends 8-bit, dithered to avoid banding. Pixel
# format is parameterized: libx264/NVENC take yuv420p; QSV wants nv12 fed to it
# directly since there's no explicit hwupload in this graph (ffmpeg-recipes).
#
# The rendition resizes right after linearizing, in its own zscale, so the float
# tonemap runs at the output size: with the QSV encode 71.1 -> 52.5 s on a 20 s 4K60
# HDR clip (314) and 88.1 -> 49.4 s on 319, VMAF 92.4 vs 92.4 and 91.9 vs 92.3, and
# 99.1 lossless against tonemapping at the source size (the server, 2026-10-16). The resize
# must be its own call: zimg resizes in the INPUT transfer, so a w/h on the
# linearizing call resizes the PQ signal, and a scale before it measured visibly
# softer (86.7 vs 92.4 VMAF after the same encode).
_TONEMAP = (
    "zscale=pin=bt2020:min=bt2020nc:tin={tin}:t=linear:npl=100,format=gbrpf32le,"
    "zscale=w={w}:h={h}:f=lanczos,zscale=p=709,tonemap=hable:desat=0,"
    "zscale=t=709:m=709:r=tv:dither=error_diffusion,format={pix_fmt}"
)
# The HUD reader's source decode tonemaps at the source size and resizes last (in
# linear light too, since one zscale doing w/h plus t= resizes before converting).
# It keeps this older order because it tonemaps only its 2 fps frames, so there is
# little to win, and any change to its OCR pixels needs the ground-truth scorer.
_TONEMAP_THEN_RESIZE = (
    "zscale=pin=bt2020:min=bt2020nc:tin={tin}:t=linear:npl=100,format=gbrpf32le,"
    "zscale=p=709,tonemap=hable:desat=0,"
    "zscale=w={w}:h={h}:t=709:m=709:r=tv:f=lanczos:dither=error_diffusion,format={pix_fmt}"
)
_SCALE_ONLY = "scale=w={w}:h={h}:flags=lanczos,format={pix_fmt}"

# color_transfer values that actually carry HDR (need tone-mapping).
_HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}

# --- Rendition audio loudness (rendition-audio-loudness) ----------------------
# One ebur128 pass measures the source's tracks before the encode; `plan_mix`
# turns those numbers into a per-clip mic weight + a linear normalization gain,
# because no fixed weight serves both capture PCs (measured mic-vs-bed gaps run
# from +21 LU to −17 LU across the corpus).
#
# Bounds on the computed mic weight. 0.02 ≈ −34 dB (the corpus floor is 0.028,
# for a mic 21 LU hotter than its bed); 8.0 = +18 dB, which covers the corpus
# maximum (7.16 — clip 265 at GAP 0) with margin. The cap is NOT noise
# protection: MIC_SPEECH_BAND already keeps noise-only mics off the matched path,
# and the one mic that needs +17 dB gates to a −70 dB floor between words, which
# lands at −61 dB in the finished mix (measured 2026-09-02). At the old 4.0 it
# clamped four of Sam's clips by 2–5 dB — silently under-correcting exactly
# the quiet-mic case this feature exists to fix.
MIC_WEIGHT_MIN = 0.02
MIC_WEIGHT_MAX = 8.0
# Bounds on the normalization gain, because a very quiet bed (a bizhawk capture
# at −36 LUFS) would otherwise ask for +20 dB and lift its noise floor with it.
GAIN_MIN_DB = -20.0
GAIN_MAX_DB = 15.0
# Below this a track carries no content: ebur128 reports −70 LUFS for a silent
# track, while the quietest track with real content in the corpus is −55.
SILENT_LUFS = -60.0
# Mic loudness band separating "room noise only" from "someone is speaking".
# Corpus is all noise floor below the low edge (≤ −46) and all speech above the
# high edge (≥ −30); in between the weight interpolates, so a sparse-speech clip
# can't swing ~20 dB on which side of a hard line it happens to land.
MIC_SPEECH_BAND = (-45.0, -35.0)
# STARTING true-peak ceiling for the mixed/normalized track, in dBTP. It is a
# true-peak ceiling because the limiter runs oversampled (see `_limiter_filter`);
# a bare `alimiter` bounds SAMPLE peak, which left 1.2 dB of intersample slop
# (a −5 sample ceiling measured −3.8 dBTP on clip 238).
#
# It is only a STARTING value because no fixed ceiling can bound the ENCODED
# peak: AAC at 128k adds an erratic amount on top — measured +1.6 to +3.7 dB on
# one clip across four ceilings, uncorrelated with the ceiling itself. That is
# why `_converge_peak` verifies the real encode and lowers this per clip. −3
# starts most clips inside the acceptance bound in one shot without giving away
# loudness the rest of the feed does not need.
LIMIT_DB = -3.0
# Acceptance for the finished file. −1.1 rather than −1.0 absorbs meter and
# content variation, per EBU Tech 3343 / AES TD1004 guidance on lossy delivery.
_PEAK_CEILING_DBTP = -1.1
# Each pass is a throwaway audio-only encode (~1 s against a ~12 s full encode).
_PEAK_MAX_PASSES = 3
# Extra dB taken off beyond the measured excess, because the encoder's
# contribution is not repeatable enough to correct for exactly.
_PEAK_GUARD_DB = 0.5

# A 45 s clip measures in ~0.3 s, so this is a hang guard for the single worker
# thread, not a real budget.
_MEASURE_TIMEOUT_S = 120
# ffprobe and the 1-frame encoder probes are fast and local; this only exists so a
# wedged probe cannot hold the single worker thread forever, which a bare
# subprocess.run would.
_PROBE_TIMEOUT_S = 30
# The full rendition encode's hang guard, scaled by the source's duration. Measured
# on the server at nice 19 as a worst case (2026-10-23): a 45 s 4K SDR source took 22 s on
# QSV and 36 s on libx264, and a 20 s 4K60 HDR source ~48 s on either, audio passes
# included (~2.4x realtime, the CPU tonemap). 20x keeps 8x headroom over HDR; the
# floor covers short clips, whose fixed setup cost dominates.
_ENCODE_TIMEOUT_FLOOR_S = 600
_ENCODE_TIMEOUT_PER_SOURCE_S = 20
# libva prints eight `libva info:` lines on every QSV device init whatever -loglevel
# says (oneVPL opens its own VA display, which writes straight to stderr), so without
# this the empty-stderr probe rule would reject a working QSV and silently put prod
# on libx264 (the server, 2026-10-23). Level 1 still prints libva errors.
_LIBVA_QUIET_ENV = {"LIBVA_MESSAGING_LEVEL": "1"}
# Convergence stops inside EBU R 128's own ±1.0 LU tolerance rather than chasing
# the target exactly, because each extra dB of gain buys less loudness and more
# limiting. Three passes is empirically enough: the loop contracts ~0.35/pass.
_CONVERGE_TOLERANCE_LU = 1.0
_CONVERGE_MAX_PASSES = 3

_EBUR128_BLOCK = re.compile(r"\[Parsed_ebur128_(\d+) @ [^\]]*\]\s*Summary:")
_EBUR128_I = re.compile(r"^\s+I:\s+(-?[\d.]+|-inf)\s+LUFS")
# The `Peak:` line is read only under a `True peak:` heading, because a future
# `peak=sample+true` prints a Sample-peak block with the identical line shape and
# we must not silently plan off the wrong one.
_EBUR128_TRUE_PEAK = re.compile(r"^\s+True peak:")
_EBUR128_PEAK = re.compile(r"^\s+Peak:\s+(-?[\d.]+|-inf)\s+dBFS")
# Whole-summary form, for reading one true-peak value out of a probe encode.
_EBUR128_TP_VALUE = re.compile(r"True peak:\s*\n\s+Peak:\s+(-?[\d.]+)\s+dBFS")


@dataclass(frozen=True)
class ProcessResult:
    rendition_path: Path
    thumbnail_path: Path
    duration_s: float
    tonemapped: bool
    # What the audio mix actually did (MixPlan.as_json()). LAST and defaulted
    # because callers construct ProcessResult positionally.
    audio_mix: dict | None = None
    # What the video/audio process stage ran with and any fallbacks it took.
    process: dict | None = None


def note(
    trace: list[dict] | None, kind: str, detail: dict | None = None, **fields: object
) -> None:
    """Append one degrade `{kind, **fields, detail?}` to `trace` when recording."""
    if trace is None:
        return
    entry: dict = {"kind": kind, **fields}
    if detail is not None:
        entry["detail"] = detail
    trace.append(entry)


def _degrade(
    trace: list[dict] | None,
    kind: str,
    detail: dict | None,
    msg: str,
    *args: object,
    level: int = logging.WARNING,
    **fields: object,
) -> None:
    """The process stage's one way to report a degrade (log + record)."""
    if detail is not None:
        logger.log(level, f"{msg} (%s)", *args, summarize(detail))
    else:
        logger.log(level, msg, *args)
    note(trace, kind, detail, **fields)


@dataclass(frozen=True)
class LoudnessMeasure:
    """Integrated (gated) loudness + true peak per source track, from one
    ebur128 pass. `mic_*` is None on a single-track source, and a `-inf` peak
    (a fully silent track) parses as None."""

    game_i: float
    game_tp: float | None = None
    mic_i: float | None = None
    mic_tp: float | None = None


class _Measured(TypedDict):
    """The four measured fields every non-degraded plan carries through. A
    TypedDict, not a bare dict, so `**measured` maps onto exactly these keys and
    cannot silently reach MixPlan's bool/int fields."""

    game_i: float | None
    game_tp: float | None
    mic_i: float | None
    mic_tp: float | None


@dataclass(frozen=True)
class MixPlan:
    """What the encode should do to the audio, plus the measurements it was
    derived from — `as_json()` is the whole `clips.audio_mix_json` contract, and
    every mode (degraded ones included) serializes to a non-null dict so the
    backfill's `audio_mix_json IS NULL` predicate is idempotent."""

    mode: str
    mic_weight: float
    gain_db: float
    limit: bool
    target_lufs: float | None = None
    game_i: float | None = None
    game_tp: float | None = None
    mic_i: float | None = None
    mic_tp: float | None = None
    # The knob and the ceiling that were actually in force, plus whether either
    # bound bit — without these a −3 and a −4 encode serialize identically, and a
    # clamped weight still reports `mode: matched` while quietly under-correcting.
    gap_lu: float | None = None
    weight_clamped: bool = False
    gain_clamped: bool = False
    # The limiter ceiling actually applied (dBTP), lowered per clip by
    # `_converge_peak` until the ENCODED file measures under the acceptance
    # bound, and the rate the oversampled limiter returns to. Always populated —
    # `limit` alone decides whether it is applied, so there is no limit=True
    # state that silently ships without a limiter.
    limit_db: float = LIMIT_DB
    sample_rate: int = 48000
    # True peak of the finished AAC, and how many encode probes it took.
    encoded_tp: float | None = None
    peak_passes: int = 0
    # What the finished chain measured, and how many passes it took (0 = the gain
    # was never verified against real output).
    measured_i: float | None = None
    passes: int = 0

    def as_json(self) -> dict:
        return {
            "version": 2,
            "mode": self.mode,
            "game_i": self.game_i,
            "game_tp": self.game_tp,
            "mic_i": self.mic_i,
            "mic_tp": self.mic_tp,
            "mic_weight": self.mic_weight,
            "gain_db": self.gain_db,
            "target_lufs": self.target_lufs,
            "gap_lu": self.gap_lu,
            "limit_db": self.limit_db if self.limit else None,
            "sample_rate": self.sample_rate,
            "encoded_tp": self.encoded_tp,
            "peak_passes": self.peak_passes,
            "weight_clamped": self.weight_clamped,
            "gain_clamped": self.gain_clamped,
            "measured_i": self.measured_i,
            "passes": self.passes,
        }


def _probe_one(
    path: Path, entry: str, stream: str = "v:0", *, trace: list[dict] | None = None
) -> str:
    # ffprobe has no -nostdin (it rejects the option), so stdin is closed instead.
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", stream,
             "-show_entries", entry, "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, encoding="utf-8", errors="replace", check=False,
            stdin=subprocess.DEVNULL, timeout=_PROBE_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as exc:
        # "" is what a failed probe already returns, so a timeout behaves like one.
        _degrade(
            trace, "probe_timeout", describe(exc),
            "_probe_one: ffprobe timed out reading %s of %s", entry, path.name,
            entry=entry,
        )
        return ""
    if out.returncode != 0:
        _degrade(
            trace, "probe_failed", describe_exit(out),
            "_probe_one: ffprobe failed reading %s of %s", entry, path.name,
            entry=entry,
        )
    return (out.stdout or "").strip().splitlines()[0] if (out.stdout or "").strip() else ""


def _probe_audio_streams(path: Path, *, trace: list[dict] | None = None) -> int:
    """Count audio streams in `path`. Returns -1 on a probe FAILURE (nonzero
    ffprobe exit) — which the caller MUST treat differently from a genuine 0:
    a failed probe reported as "no audio" would silently ship a video-only
    rendition (dropping ALL audio), so failure falls back to the optional
    `-map 0:a:0?` path instead. Only a successful probe returning 0 is a real
    audio-less source."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a",
             "-show_entries", "stream=index", "-of", "csv=p=0", str(path)],
            capture_output=True, encoding="utf-8", errors="replace", check=False,
            stdin=subprocess.DEVNULL, timeout=_PROBE_TIMEOUT_S,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        # The docstring promises −1 on failure; a raise here would fail the clip
        # instead, and a hang would hold the single worker thread forever.
        _degrade(
            trace, "audio_probe_failed", describe(exc),
            "_probe_audio_streams: ffprobe did not complete for %s", path.name,
        )
        return -1
    if out.returncode != 0:
        _degrade(
            trace, "audio_probe_failed", describe_exit(out),
            "_probe_audio_streams: ffprobe failed for %s", path.name,
        )
        return -1
    return len([ln for ln in (out.stdout or "").splitlines() if ln.strip()])


def _parse_ebur128(stderr: str) -> dict[int, tuple[float, float | None]]:
    """Map each ebur128 filter index -> (integrated LUFS, true peak dBFS|None).

    Pure. ffmpeg prints one `[Parsed_ebur128_N @ …] Summary:` header per filter
    followed by indented `I:` / `Peak:` lines (verified on 7.1.5 and 8.1.2). A
    `-inf` peak (fully silent track) reads as None; unparseable input yields {}
    so the caller degrades rather than guessing.
    """
    loudness: dict[int, float] = {}
    peaks: dict[int, float | None] = {}
    index: int | None = None
    in_true_peak = False
    for line in stderr.splitlines():
        header = _EBUR128_BLOCK.search(line)
        if header is not None:
            index = int(header.group(1))
            in_true_peak = False
            continue
        if index is None:
            continue
        if _EBUR128_TRUE_PEAK.match(line) is not None:
            in_true_peak = True
            continue
        found_i = _EBUR128_I.match(line)
        if found_i is not None and index not in loudness:
            raw = found_i.group(1)
            # −inf reads as −70, the value ffmpeg itself prints for a silent
            # track: it must stay finite because this lands in a JSON column and
            # `-Infinity` is not valid JSON.
            loudness[index] = -70.0 if raw == "-inf" else float(raw)
            continue
        found_peak = _EBUR128_PEAK.match(line)
        if found_peak is not None and in_true_peak and index not in peaks:
            raw = found_peak.group(1)
            peaks[index] = None if raw == "-inf" else float(raw)
    return {i: (lufs, peaks.get(i)) for i, lufs in loudness.items()}


def _measure_loudness(
    src: Path, n_audio: int, *, trace: list[dict] | None = None
) -> LoudnessMeasure | None:
    """Measure the source's first (and, when present, second) audio track in ONE
    ffmpeg pass. Returns None — never raises — on any problem, so the caller
    degrades to the fixed mic weight instead of failing the clip.

    The filter graph is built from `n_audio` because a literal `[0:a:1]` on a
    single-track source hard-fails with "matches no streams".
    """
    tracks = 2 if n_audio >= 2 else 1
    labels = ["g", "m"][:tracks]
    graph = ";".join(
        f"[0:a:{i}]ebur128=peak=true:framelog=quiet[{label}]"
        for i, label in enumerate(labels)
    )
    maps: list[str] = []
    for label in labels:
        maps += ["-map", f"[{label}]"]
    cmd = (
        ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", str(src), "-filter_complex", graph]
        + maps + ["-f", "null", "-"]
    )
    try:
        out = subprocess.run(
            cmd, capture_output=True, encoding="utf-8", errors="replace",
            check=False, timeout=_MEASURE_TIMEOUT_S,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        _degrade(
            trace, "loudness_measure_failed", describe(exc),
            "_measure_loudness: ffmpeg did not complete for %s", src.name,
        )
        return None
    if out.returncode != 0:
        _degrade(
            trace, "loudness_measure_failed", describe_exit(out),
            "_measure_loudness: ffmpeg exited %s for %s", out.returncode, src.name,
        )
        return None
    blocks = _parse_ebur128(out.stderr or "")
    if any(i not in blocks for i in range(tracks)):
        _degrade(
            trace, "loudness_measure_failed", None,
            "_measure_loudness: parsed %d of %d ebur128 blocks for %s",
            len(blocks), tracks, src.name,
            reason="ebur128_blocks_missing",
        )
        return None
    game_i, game_tp = blocks[0]
    if tracks == 1:
        return LoudnessMeasure(game_i, game_tp)
    mic_i, mic_tp = blocks[1]
    return LoudnessMeasure(game_i, game_tp, mic_i, mic_tp)


def _limiter_filter(limit_db: float, sample_rate: int) -> str:
    """A TRUE-peak limiter, built by oversampling around `alimiter`.

    `alimiter` bounds sample peak only — ffmpeg 8.x exposes no true-peak mode —
    so on its own the ceiling means less than it says. Running it at 4× and
    coming back down makes the chain's measured true peak land exactly on the
    ceiling (verified: −1.0/−2.0/−3.0/−5.0 requested, same measured). BS.1770
    itself defines true peak by 4× oversampling, so this mirrors the meter.

    `level=false` is load-bearing (the default auto-levels and would undo the
    gain just applied); `latency=true` compensates the 5 ms lookahead so a:0
    stays sample-aligned with the raw separates.
    """
    return (
        f"aresample={sample_rate * 4},"
        f"alimiter=limit={10 ** (limit_db / 20):.4f}:attack=5:release=50:"
        f"level=false:latency=true,"
        f"aresample={sample_rate}"
    )


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _clamped(value: float, low: float, high: float) -> tuple[float, bool]:
    """Clamp, and report whether a bound actually bit — recorded per clip so a
    silently under-corrected mix is queryable instead of merely sounding wrong."""
    out = _clamp(value, low, high)
    return out, out != value


def plan_mix(
    measure: LoudnessMeasure | None,
    n_audio: int,
    settings: Settings,
    sample_rate: int = 48000,
) -> MixPlan:
    """Pure: turn a measurement into mix parameters (the todo's rules table).

    The gain moves the bed (or, when the game is silent, the mic) onto
    `rendition_target_lufs`, and the matched weight puts the mic's own gated
    loudness `rendition_mic_gap_lu` LU under that target — the two terms compose
    so the voice lands at `target − gap` in absolute terms, which is why a gap of
    0 is plain dialogue normalization. (The knob reads as "under the game bed"
    only when the bed is at the target, which is the normalized case.) Every
    branch returns a plan, including the degraded ones, because `as_json()`
    doubles as the backfill's completion signal.
    """
    fallback_weight = settings.rendition_mic_weight
    target = settings.rendition_target_lufs if settings.rendition_normalize else None
    gap = settings.rendition_mic_gap_lu
    band_lo, band_hi = MIC_SPEECH_BAND

    def gain_for(reference: float | None) -> tuple[float, bool]:
        if target is None or reference is None:
            return 0.0, False
        value, clamped = _clamped(target - reference, GAIN_MIN_DB, GAIN_MAX_DB)
        return round(value, 2), clamped

    if n_audio == 0:
        # Nothing to mix or limit, but still a non-null plan.
        return MixPlan("no_audio", fallback_weight, 0.0, limit=False,
                       target_lufs=target, gap_lu=gap, sample_rate=sample_rate)
    if measure is None:
        # Probe failed (n < 0) or measurement failed: fixed weight and no gain.
        # The LIMITER still applies whenever we know audio exists, because a
        # failed measurement is exactly when an unbounded peak is most likely —
        # only a failed probe (n < 0) skips it, since there may be no stream to
        # filter at all.
        return MixPlan("fallback", fallback_weight, 0.0, limit=n_audio >= 1,
                       target_lufs=target, gap_lu=gap, sample_rate=sample_rate)

    measured: _Measured = {
        "game_i": measure.game_i, "game_tp": measure.game_tp,
        "mic_i": measure.mic_i, "mic_tp": measure.mic_tp,
    }

    def weight_for(mic_level: float, gain_db: float) -> tuple[float, bool]:
        """Weight that lands the mic's OWN gated loudness on the anchor.

        The anchor is absolute (`target − gap`) whenever normalization is on, so
        the voice still reaches it when `gain_db` hits a clamp; with
        normalization off there is nothing absolute to aim at, so it falls back
        to the bed. With an unclamped gain the two are identical, because
        `target − gain_db == game_i` — which is why this leaves every corpus
        clip's weight unchanged while removing the bed's ability to drag the
        voice down with it.
        """
        anchor = (target - gap) if target is not None else (measure.game_i - gap)
        return _clamped(
            10 ** ((anchor - gain_db - mic_level) / 20), MIC_WEIGHT_MIN, MIC_WEIGHT_MAX,
        )
    if n_audio == 1:
        # Some builds read −70 on sub-400 ms clips; a silent bed gets no gain.
        reference = measure.game_i if measure.game_i >= SILENT_LUFS else None
        gain, gain_clamped = gain_for(reference)
        return MixPlan("single", fallback_weight, gain, limit=True, target_lufs=target,
                       gap_lu=gap, limit_db=LIMIT_DB, sample_rate=sample_rate, gain_clamped=gain_clamped, **measured)

    game_i = measure.game_i
    mic_i = measure.mic_i if measure.mic_i is not None else float("-inf")
    if game_i < SILENT_LUFS:
        if mic_i < band_lo:
            return MixPlan("silent", fallback_weight, 0.0,
                           limit=True, target_lufs=target, gap_lu=gap, limit_db=LIMIT_DB,
                       sample_rate=sample_rate, **measured)
        # The mic is the only content, so it is also the reference. It goes
        # through the same anchor as every other mode, which is what lets a mic
        # quieter than GAIN_MAX_DB can lift still reach the target: the weight
        # takes over where the gain clamps.
        gain, gain_clamped = gain_for(mic_i)
        weight, weight_clamped = weight_for(mic_i, gain)
        return MixPlan("game_silent", round(weight, 4), gain, limit=True, target_lufs=target,
                       gap_lu=gap, limit_db=LIMIT_DB, sample_rate=sample_rate, weight_clamped=weight_clamped, gain_clamped=gain_clamped,
                       **measured)
    if mic_i < band_lo:
        # Room noise or an absent mic: don't amplify a noise floor.
        gain, gain_clamped = gain_for(game_i)
        return MixPlan("mic_quiet", fallback_weight, gain, limit=True, target_lufs=target,
                       gap_lu=gap, limit_db=LIMIT_DB, sample_rate=sample_rate, gain_clamped=gain_clamped, **measured)
    gain, gain_clamped = gain_for(game_i)
    matched, weight_clamped = weight_for(mic_i, gain)
    if mic_i < band_hi:
        # Sparse speech: interpolate so nothing flips on a hard threshold. The
        # interpolation is GEOMETRIC (linear in dB) because a linear-amplitude
        # lerp piles nearly all its travel into the bottom of the band — a mic at
        # −42.5 would already sit near unity gain.
        share = (mic_i - band_lo) / (band_hi - band_lo)
        base = fallback_weight if fallback_weight > 0 else MIC_WEIGHT_MIN
        weight = base * (matched / base) ** share
        return MixPlan("matched_partial", round(weight, 4), gain, limit=True,
                       target_lufs=target, gap_lu=gap, weight_clamped=weight_clamped,
                       gain_clamped=gain_clamped, **measured)
    return MixPlan("matched", round(matched, 4), gain, limit=True, target_lufs=target,
                   gap_lu=gap, limit_db=LIMIT_DB, sample_rate=sample_rate, weight_clamped=weight_clamped, gain_clamped=gain_clamped,
                   **measured)


def _target_dims(path: Path, height: int) -> tuple[int, int]:
    raw_w = _probe_one(path, "stream=width")
    if not raw_w:
        raise ValueError(f"could not read stream=width of {path.name}")
    raw_h = _probe_one(path, "stream=height")
    if not raw_h:
        raise ValueError(f"could not read stream=height of {path.name}")
    sw = int(float(raw_w))
    sh = int(float(raw_h))
    height -= height % 2  # yuv420p rejects odd dimensions
    w = round(sw / sh * height / 2) * 2
    return w, height


def video_filter(trc: str, w: int, h: int, pix_fmt: str = "yuv420p", *,
                 resize_first: bool = True) -> tuple[str, bool]:
    """The rendition's video filter to `w`x`h` for a stream whose color_transfer is
    `trc` (the tonemap chain for HDR, a plain scale otherwise) and whether it tonemaps.
    The HUD reader decodes the source capture through it too (`hud.readers`), with
    `resize_first=False` (see _TONEMAP_THEN_RESIZE)."""
    if trc in _HDR_TRANSFERS:
        chain = _TONEMAP if resize_first else _TONEMAP_THEN_RESIZE
        return chain.format(tin=trc, w=w, h=h, pix_fmt=pix_fmt), True
    return _SCALE_ONLY.format(w=w, h=h, pix_fmt=pix_fmt), False


def _build_vf(
    path: Path,
    w: int,
    h: int,
    pix_fmt: str = "yuv420p",
    *,
    color_transfer: str | None = None,
) -> tuple[str, bool]:
    trc = _probe_one(path, "stream=color_transfer") if color_transfer is None else color_transfer
    return video_filter(trc, w, h, pix_fmt)


def _video_flags(encoder: str) -> list[str]:
    # VBV cap applied to every encoder so a rendition can't exceed the uplink/Slack
    # budget (see RENDITION_MAXRATE_K). VideoToolbox honors -maxrate but ignores
    # -bufsize (harmless); the rest honor both.
    cap = ["-maxrate", f"{RENDITION_MAXRATE_K}k", "-bufsize", f"{RENDITION_BUFSIZE_K}k"]
    if encoder == "videotoolbox":
        # macOS Apple-Silicon hardware. Constant-quality (-q:v) is VideoToolbox's
        # CRF analog but inverted (0-100, higher = better), so VIDEOTOOLBOX_QUALITY
        # not CRF. VideoToolbox uploads yuv420p itself (no nv12/hwdevice like QSV),
        # and no -tag:v hvc1 (that's HEVC only; this rendition is H.264). Tonemap
        # still runs on CPU. -maxrate caps the constant-quality output.
        return ["-c:v", "h264_videotoolbox", "-q:v", str(VIDEOTOOLBOX_QUALITY)] + cap
    if encoder == "nvenc":
        # NVENC quality mode: -cq is the CRF analog; -maxrate turns it into
        # capped-quality VBR. Tonemap still runs on CPU.
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", str(CRF), "-b:v", "0"] + cap
    if encoder == "qsv":
        # UHD 730 (Gen12) does H.264 encode only via VDENC (-low_power 1). Its CQP
        # mode (-q:v) IGNORES a bitrate cap, so to actually bound size we use VBR:
        # -b:v is the average target, -maxrate the ceiling. (ICQ/-global_quality
        # prints "ratecontrol mode is unsupported" on this VDENC and still exits 0,
        # which `_probe_encode`'s empty-stderr rule rejects — verified 2026-10-23.)
        # A rejected mode falls back to libx264, which is also capped, so a clip is
        # never left uncapped. Tonemap runs on CPU.
        return ["-c:v", "h264_qsv", "-preset", "medium", "-low_power", "1",
                "-b:v", f"{QSV_TARGET_K}k"] + cap
    # libx264: quality-first CRF constrained by the VBV cap (capped CRF).
    return ["-c:v", "libx264", "-crf", str(CRF), "-preset", "medium"] + cap


# Hardware encoders rejected by `_encoder_listed` or `_probe_encode` in this process,
# keyed by encoder name (`h264_nvenc`, `h264_qsv`, `h264_videotoolbox`).
_HW_REJECTED: dict[str, dict] = {}


def _encoder_listed(name: str) -> bool:
    """Whether this ffmpeg build has `name` compiled in. Says nothing about the
    device, which only the probe encode can tell."""
    try:
        listed = subprocess.run(
            ["ffmpeg", "-nostdin", "-hide_banner", "-encoders"],
            capture_output=True, encoding="utf-8", errors="replace", check=False,
            timeout=_PROBE_TIMEOUT_S,
        ).stdout
    except subprocess.TimeoutExpired as exc:
        detail = describe(exc)
        _HW_REJECTED[name] = {"kind": "listing_timeout", "detail": detail}
        logger.warning("_encoder_listed: ffmpeg -encoders timed out looking for %s (%s)",
                       name, summarize(detail))
        return False
    return name in (listed or "")


def _probe_encode(name: str, cmd: list[str], env: dict[str, str] | None = None) -> bool:
    """Run a 1-frame throwaway encode with the real flags. Usable only when it exits
    0 AND prints nothing at -loglevel error, because a rejected rate-control mode can
    fall back to another mode, still encode and exit 0: `h264_qsv -low_power 1
    -global_quality 20` on the server's UHD 730 prints "Selected ratecontrol mode is
    unsupported" and exits 0 (2026-10-23). `env` is merged over this process's."""
    try:
        probe = subprocess.run(
            cmd, capture_output=True, encoding="utf-8", errors="replace", check=False,
            timeout=_PROBE_TIMEOUT_S, env={**os.environ, **env} if env else None,
        )
    except subprocess.TimeoutExpired as exc:
        detail = describe(exc)
        _HW_REJECTED[name] = {"kind": "probe_timeout", "detail": detail}
        logger.warning("_probe_encode: %s probe timed out; not using it (%s)",
                       name, summarize(detail))
        return False
    stderr = (probe.stderr or "").strip()
    if probe.returncode == 0 and not stderr:
        _HW_REJECTED.pop(name, None)
        return True
    if probe.returncode == 0:
        # The silent-fallback case: worth a WARNING because it moves prod's encoder.
        _HW_REJECTED[name] = {
            "kind": "probe_warned",
            "detail": {"stderr": redact(stderr, tail=True)},
        }
        logger.warning("_probe_encode: %s exited 0 but warned, so not using it: %s",
                       name, redact(stderr, 300, tail=True))
    else:
        detail = describe_exit(probe)
        _HW_REJECTED[name] = {"kind": "probe_exit", "detail": detail}
        logger.info("_probe_encode: %s unusable (exit %s): %s",
                    name, probe.returncode, redact(stderr, 300, tail=True))
    return False


@cache  # probe once per process, not once per clip (the plan's "probe once at first job")
def _nvenc_usable() -> bool:
    if not _encoder_listed("h264_nvenc"):
        return False
    return _probe_encode(
        "h264_nvenc",
        ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "color=c=black:s=320x240:d=0.1"] + _video_flags("nvenc")
        + ["-frames:v", "1", "-f", "null", "-"],
    )


@cache  # probe once per process, not once per clip (the plan's "probe once at first job")
def _qsv_usable() -> bool:
    """Mirrors `_nvenc_usable`'s probe-then-fallback shape for Intel QSV.
    `-init_hw_device qsv=hw` registers the VAAPI/MFX device once; `format=nv12`
    feeds the encoder a pixel format it accepts (no explicit hwupload in this
    graph, so the frame has to already be in a QSV-friendly format). libva is
    quieted (`_LIBVA_QUIET_ENV`) so its device-init chatter doesn't fail the probe."""
    if not _encoder_listed("h264_qsv"):
        return False
    return _probe_encode(
        "h264_qsv",
        ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
         "-init_hw_device", "qsv=hw",
         "-f", "lavfi", "-i", "color=c=black:s=320x240:d=0.1", "-vf", "format=nv12"]
        + _video_flags("qsv") + ["-frames:v", "1", "-f", "null", "-"],
        env=_LIBVA_QUIET_ENV,
    )


@cache  # probe once per process, not once per clip (the plan's "probe once at first job")
def _videotoolbox_usable() -> bool:
    """macOS VideoToolbox counterpart to the NVENC/QSV probes. No hwdevice or
    nv12 needed — VideoToolbox uploads yuv420p itself — so the probe is just the
    listing check plus a 1-frame constant-quality encode with the real flags.
    Constant-quality (-q:v) is Apple-Silicon only; an Intel Mac fails the probe
    here and correctly falls back to libx264."""
    if not _encoder_listed("h264_videotoolbox"):
        return False
    return _probe_encode(
        "h264_videotoolbox",
        ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "color=c=black:s=320x240:d=0.1"] + _video_flags("videotoolbox")
        + ["-frames:v", "1", "-f", "null", "-"],
    )


# HW-encoder preference per platform, best first. macOS uses Apple's VideoToolbox;
# the Linux homelab (the server = Intel QSV, no NVIDIA GPU by design) and Windows PCs
# use NVENC then QSV. Each OS only probes what it could actually have, so the server
# never probes VideoToolbox and a Mac never probes NVENC.
_HW_CHAIN = {
    "Darwin": ["videotoolbox"],
    "Linux": ["nvenc", "qsv"],
    "Windows": ["nvenc", "qsv"],
}


def _select_encoder(use_hardware: bool) -> str:
    """Pick the encoder: the first usable hardware encoder for this platform
    (VideoToolbox on macOS; NVENC -> QSV on Linux/Windows), else libx264. Any
    hardware being unusable (not compiled in, probe encode failing) falls through
    the chain so a broken/absent GPU never blocks a clip from going ready. Order
    also bounds probe cost — a working first choice never probes the rest."""
    if not use_hardware:
        return "libx264"
    # Resolve probes by name at call time so tests can monkeypatch them.
    probes = {"nvenc": _nvenc_usable, "qsv": _qsv_usable, "videotoolbox": _videotoolbox_usable}
    for enc in _HW_CHAIN.get(platform.system(), ["nvenc", "qsv"]):
        if probes[enc]():
            return enc
    return "libx264"


def _loudness_filters(plan: MixPlan) -> list[str]:
    """The `volume`/`alimiter` tail appended to the mixed (or single) track's
    chain. Empty when the plan asks for neither — gain 0 AND no limiter, i.e.
    `no_audio` and a probe-failed (n < 0) `fallback` — which is today's untouched
    audio. A measurement-failed `fallback` (audio known to exist) still gets the
    limiter. Only the default track is filtered; the raw separates stay as-is so
    they still preserve the original tracks."""
    filters: list[str] = []
    if plan.gain_db:
        filters.append(f"volume={plan.gain_db}dB")
    if plan.limit:
        filters.append(_limiter_filter(plan.limit_db, plan.sample_rate))
    return filters


def _mix_chain(n_audio: int, plan: MixPlan) -> str | None:
    """The filter chain producing the default track, WITHOUT its output label —
    or None when the plan filters nothing. Shared by the encode argv and the
    convergence measurement, so what we measure is exactly what we encode.

    weights is a space-separated list inside the one filter arg; no shell here,
    so it stays a single subprocess token. normalize=0 keeps the game at unity
    (it won't jump when a shorter mic track ends), mic scaled by plan.mic_weight;
    duration=longest keeps the full game tail. Gain + limiter ride the same
    chain, so only a:0 is normalized.
    """
    tail = _loudness_filters(plan)
    if n_audio >= 2:
        amix = (
            f"[0:a:0][0:a:1]amix=inputs=2:duration=longest:dropout_transition=2:"
            f"weights=1 {plan.mic_weight}:normalize=0"
        )
        return ",".join([amix, *tail])
    if n_audio == 1 and tail:
        return f"[0:a:0]{','.join(tail)}"
    return None


def _measure_chain(
    src: Path, chain: str, *, trace: list[dict] | None = None
) -> float | None:
    """Integrated loudness of a filter chain's output. None — never raises — on
    any problem, so convergence degrades to the unverified plan."""
    graph = f"{chain},ebur128=framelog=quiet[out]"
    try:
        out = subprocess.run(
            ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", str(src),
             "-filter_complex", graph, "-map", "[out]", "-f", "null", "-"],
            capture_output=True, encoding="utf-8", errors="replace",
            check=False, timeout=_MEASURE_TIMEOUT_S,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        _degrade(
            trace, "chain_measure_failed", describe(exc),
            "_measure_chain: ffmpeg did not complete for %s", src.name,
        )
        return None
    if out.returncode != 0:
        _degrade(
            trace, "chain_measure_failed", describe_exit(out),
            "_measure_chain: ffmpeg exited %s for %s", out.returncode, src.name,
        )
        return None
    blocks = _parse_ebur128(out.stderr or "")
    if not blocks:
        _degrade(
            trace, "chain_measure_failed", None,
            "_measure_chain: no ebur128 block parsed for %s", src.name,
            reason="ebur128_blocks_missing",
        )
        return None
    return next(iter(blocks.values()))[0]


def _probe_sample_rate(
    path: Path, *, n_audio: int = 1, trace: list[dict] | None = None
) -> int:
    """a:0's sample rate, or 48000 if it cannot be read. The oversampled limiter
    has to return to the SOURCE rate — hardcoding 48 kHz would silently resample
    a 44.1 kHz capture."""
    raw = _probe_one(path, "stream=sample_rate", stream="a:0", trace=trace)
    try:
        if raw:
            return int(raw)
    except ValueError:
        pass
    msg = "_probe_sample_rate: sample_rate unread (%r) for %s; defaulting to 48000"
    if n_audio == 0:
        logger.info(msg, raw, path.name)
    else:
        _degrade(
            trace, "sample_rate_default", None, msg, raw, path.name, raw=raw, n_audio=n_audio
        )
    return 48000


def _encoded_true_peak(
    src: Path, chain: str, *, trace: list[dict] | None = None
) -> float | None:
    """True peak of the chain encoded with the PRODUCTION audio settings and
    decoded back — the only number that describes the finished file.

    A throwaway audio-only encode, ~1 s against a ~12 s full encode. It exists
    because no pre-encode ceiling predicts this: AAC at 128k adds an erratic
    +1.6 to +3.7 dB, uncorrelated with the ceiling it was given. Returns None,
    never raises, so peak convergence degrades to the starting ceiling.
    """
    with tempfile.TemporaryDirectory() as tmp:
        probe = Path(tmp) / "peak.m4a"
        try:
            enc = subprocess.run(
                ["ffmpeg", "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
                 "-i", str(src), "-filter_complex", f"{chain}[probe]", "-map", "[probe]",
                 "-c:a", "aac", "-b:a", f"{AUDIO_BITRATE_K}k", "-ac", "2", str(probe)],
                capture_output=True, encoding="utf-8", errors="replace",
                check=False, timeout=_MEASURE_TIMEOUT_S,
            )
            if enc.returncode != 0:
                _degrade(
                    trace, "true_peak_failed", describe_exit(enc),
                    "_encoded_true_peak: probe encode failed for %s", src.name,
                )
                return None
            if not probe.is_file():
                _degrade(
                    trace, "true_peak_failed", None,
                    "_encoded_true_peak: probe encode failed for %s", src.name,
                    reason="no_output",
                )
                return None
            out = subprocess.run(
                ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", str(probe),
                 "-map", "0:a:0",
                 "-filter:a", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"],
                capture_output=True, encoding="utf-8", errors="replace",
                check=False, timeout=_MEASURE_TIMEOUT_S,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            _degrade(
                trace, "true_peak_failed", describe(exc),
                "_encoded_true_peak: did not complete for %s", src.name,
            )
            return None
    found = _EBUR128_TP_VALUE.search(out.stderr or "")
    if out.returncode != 0:
        detail = describe_exit(out)
        if found:
            logger.warning(
                "_encoded_true_peak: ebur128 read exited %s for %s (%s)",
                out.returncode,
                src.name,
                summarize(detail),
            )
            return float(found.group(1))
        _degrade(
            trace,
            "true_peak_failed",
            detail,
            "_encoded_true_peak: ebur128 read exited %s for %s",
            out.returncode,
            src.name,
        )
        return None
    if not found:
        _degrade(
            trace,
            "true_peak_failed",
            None,
            "_encoded_true_peak: no true peak parsed for %s",
            src.name,
            reason="no_true_peak",
        )
        return None
    return float(found.group(1))


def _converge_peak(
    src: Path, n_audio: int, plan: MixPlan, *, trace: list[dict] | None = None
) -> MixPlan:
    """Lower the limiter ceiling until the ENCODED file is under the acceptance
    bound, verifying against a real encode rather than a constant.

    This exists because the ceiling was tuned four times (−1, −3, −4, −5) and
    still missed: the encoder's contribution is content-dependent and not
    repeatable, so no fixed value can bound the finished file. Correcting by the
    measured excess plus a guard converges in one or two probes.

    Degrades to the plan as-is on any measurement problem — a clip that cannot be
    probed keeps the starting ceiling, which is what shipped before this existed.
    """
    if not plan.limit:
        return plan
    ceiling = plan.limit_db  # local: `plan` is rebound below, losing the narrowing
    for attempt in range(1, _PEAK_MAX_PASSES + 1):
        chain = _mix_chain(n_audio, plan)
        if chain is None:
            return plan
        peak = _encoded_true_peak(src, chain, trace=trace)
        if peak is None:
            return replace(plan, peak_passes=attempt - 1)
        if peak <= _PEAK_CEILING_DBTP:
            return replace(plan, encoded_tp=round(peak, 2), peak_passes=attempt)
        lowered = round(ceiling - ((peak - _PEAK_CEILING_DBTP) + _PEAK_GUARD_DB), 2)
        logger.info(
            "process_clip: %s encoded at %+.1f dBTP — lowering the ceiling %.1f -> %.1f",
            src.name, peak, ceiling, lowered,
        )
        ceiling = lowered
        plan = replace(plan, limit_db=lowered,
                       encoded_tp=round(peak, 2), peak_passes=attempt)
    return plan


def _recover_loudness(
    src: Path, n_audio: int, plan: MixPlan, *, trace: list[dict] | None = None
) -> MixPlan:
    """Try to win back the loudness a lowered ceiling cost, keeping the verified
    plan if the attempt breaches.

    Peak convergence can drop the ceiling several dB, and the gain derived before
    that no longer reaches the target — clip 238 landed 1.8 LU low. Re-deriving
    the gain at the settled ceiling recovers it, but the encoded peak is NOT
    monotonic in gain (238 measured −0.4 dBTP at +5.2 dB and −3.2 at +6.1), so
    the louder plan has to be re-verified rather than reasoned about. If it
    breaches, the already-verified plan ships unchanged.
    """
    if plan.encoded_tp is None:  # never verified — nothing safe to fall back to
        return plan
    louder = _converge_gain(src, n_audio, plan, trace=trace)
    if louder.gain_db == plan.gain_db:
        return plan
    chain = _mix_chain(n_audio, louder)
    if chain is None:
        return plan
    peak = _encoded_true_peak(src, chain, trace=trace)
    if peak is None or peak > _PEAK_CEILING_DBTP:
        logger.info(
            "process_clip: %s keeping the quieter verified mix (%+.2f dB); the louder "
            "one measured %s dBTP", src.name, plan.gain_db,
            f"{peak:+.1f}" if peak is not None else "unreadable",
        )
        return plan
    return replace(louder, encoded_tp=round(peak, 2), peak_passes=plan.peak_passes + 1)


def _converge_gain(
    src: Path, n_audio: int, plan: MixPlan, *, trace: list[dict] | None = None
) -> MixPlan:
    """Trim the gain against the MEASURED output of the real chain.

    The bed-derived gain is only an estimate, for two measured reasons: the mix's
    integrated loudness is not the bed's, because BS.1770's relative gate is
    non-monotonic under added mic energy (clip 265 measured 1.1 LU BELOW its
    bed-derived prediction at a mid weight, and back ON target at a high one);
    and the limiter is a working gain stage rather than a rare-peak safety net —
    real mixes enter it at +3 to +5 dBTP and leave 0.5–1.2 LU quieter.

    Stops inside ±1 LU (EBU R 128's own tolerance) instead of chasing the target,
    because each further dB of gain buys less loudness and more limiting. Costs
    ~0.2 s per pass against a ~12 s encode. Never raises: any measurement problem
    returns the plan as-is, with `passes` recording how far it actually got.
    """
    if plan.target_lufs is None or not (plan.gain_db or plan.limit):
        return plan
    target = plan.target_lufs  # local: `plan` is rebound below, losing the narrowing
    chain = _mix_chain(n_audio, plan)
    if chain is None:
        return plan
    for attempt in range(1, _CONVERGE_MAX_PASSES + 1):
        measured = _measure_chain(src, chain, trace=trace)
        if measured is None:
            logger.warning(
                "process_clip: loudness convergence failed for %s — keeping the "
                "estimated gain %+.2f dB", src.name, plan.gain_db,
            )
            return replace(plan, passes=attempt - 1)
        error = measured - target
        if abs(error) <= _CONVERGE_TOLERANCE_LU:
            return replace(plan, measured_i=round(measured, 2), passes=attempt)
        gain, clamped = _clamped(plan.gain_db - error, GAIN_MIN_DB, GAIN_MAX_DB)
        if round(gain, 2) == plan.gain_db:
            # Pinned at a bound: further passes would measure the same thing.
            return replace(plan, measured_i=round(measured, 2), passes=attempt,
                           gain_clamped=True)
        plan = replace(plan, gain_db=round(gain, 2), gain_clamped=clamped,
                       measured_i=round(measured, 2), passes=attempt)
        chain = _mix_chain(n_audio, plan)
        if chain is None:  # unreachable, but the type says it can be
            return plan
    return plan


def _audio_args(n_audio: int, plan: MixPlan) -> tuple[list[str], list[str], list[str]]:
    """Build the audio portion of the encode as (pre_map, maps, codecs), so the
    caller can slot each into its right place (a `-filter_complex` must precede
    the `-map` that references its `[mixed]` output; codecs follow the maps).

    Branches on the source's audio-stream count (see `_probe_audio_streams`):
      - n >= 2: three tracks — amix(a:0 game + a:1 mic) FIRST/default, then the
        two source tracks. Slack/Chrome play the first stream and ignore MP4's
        `default` disposition, so track *order* (mix at a:0) is load-bearing; the
        disposition is set too (free, helps Safari/VLC). The mix is weighted
        (game 1.0, mic `plan.mic_weight`) so it is NOT order-independent: this
        relies on the ShadowPlay/NVIDIA convention that game is the lower index.
      - n == 1: single source track, normalized+limited per `plan` when the plan
        asks for it (so feed loudness is consistent for 1- and 2-track clips
        alike), else today's plain `-map 0:a:0`.
      - n == 0: no audio (a genuinely audio-less source).
      - n < 0: probe FAILED — fall back to optional `-map 0:a:0?` so any audio
        that exists still carries and the encode never crashes on a bad probe.
    """
    codec = ["-c:a", "aac", "-b:a", f"{AUDIO_BITRATE_K}k", "-ac", "2"]
    if n_audio >= 2:
        mixed = f"{_mix_chain(n_audio, plan)}[mixed]"
        maps = ["-map", "[mixed]", "-map", "0:a:0", "-map", "0:a:1"]
        # Titles carry NO embedded quotes — subprocess passes args verbatim (no
        # shell to strip them), so `title="x"` would write literal quotes.
        meta = [
            "-disposition:a:0", "default", "-disposition:a:1", "0", "-disposition:a:2", "0",
            "-metadata:s:a:0", "title=Mixed (Game+Voice)",
            "-metadata:s:a:1", "title=Game",
            "-metadata:s:a:2", "title=Voice",
        ]
        return ["-filter_complex", mixed], maps, codec + meta
    if n_audio == 1:
        chain = _mix_chain(n_audio, plan)
        if chain is not None:
            # The filtered path drops the source stream's `name` tag; accepted
            # (the single-track rendition never carried a useful one).
            return ["-filter_complex", f"{chain}[norm]"], ["-map", "[norm]"], codec
        return [], ["-map", "0:a:0"], codec
    if n_audio == 0:
        return [], [], []
    # Probe failed (n < 0): optional map so a missing/undetected track can't crash.
    return [], ["-map", "0:a:0?"], codec


def _run_ffmpeg_encode(
    src: Path, part: Path, w: int, h: int, encoder: str, n_audio: int, plan: MixPlan,
    *, timeout_s: float, color_transfer: str | None = None,
) -> bool:
    """One encode attempt with `encoder`, writing to `part`. Returns tonemapped.
    The audio probe/measurement is the caller's (it is per-clip, not per-attempt).
    Raises subprocess.CalledProcessError on failure, or subprocess.TimeoutExpired
    past `timeout_s` (caller decides fallback)."""
    pix_fmt = "nv12" if encoder == "qsv" else "yuv420p"
    vf, tonemapped = _build_vf(
        src, w, h, pix_fmt=pix_fmt, color_transfer=color_transfer
    )
    hw_device_flags = ["-init_hw_device", "qsv=hw"] if encoder == "qsv" else []
    pre_map, audio_maps, audio_codecs = _audio_args(n_audio, plan)
    cmd = (
        ["ffmpeg", "-nostdin", "-y"] + hw_device_flags
        + ["-i", str(src)] + pre_map
        + ["-map", "0:v:0", "-vf", vf] + audio_maps
        + _video_flags(encoder)
        + audio_codecs
        + ["-movflags", "+faststart", "-f", "mp4", str(part)]
    )
    logger.info("process_clip: encoding with %s: %s", encoder, shlex.join(cmd))
    subprocess.run(cmd, check=True, capture_output=True, encoding="utf-8", errors="replace",
                   timeout=timeout_s)
    return tonemapped


def _plan_audio(
    src: Path, *, trace: list[dict] | None = None
) -> tuple[int, MixPlan]:
    """Probe + measure + plan the audio ONCE per clip. Lives here, not in
    `_run_ffmpeg_encode`, because a hardware-encoder fallback would otherwise
    re-run the measurement pass for the same clip."""
    n_audio = _probe_audio_streams(src, trace=trace)
    if n_audio < 0:
        logger.warning(
            "process_clip: audio probe failed for %s — falling back to -map 0:a:0?", src.name
        )
    elif n_audio > 2:
        # Deterministic policy: mix + carry the first two tracks only. No source in
        # the corpus has >2, so this is a guard, not a real path — log if it happens.
        _degrade(
            trace,
            "audio_tracks_dropped",
            None,
            "process_clip: %s has %d audio tracks — mixing/keeping the first two, dropping %d",
            src.name,
            n_audio,
            n_audio - 2,
            n_audio=n_audio,
        )
    # Measure before encoding so the mic weight and the gain are this clip's, not
    # a fixed guess. n < 0 (probe failed) never measures — the graph would be a
    # guess too — and degrades to the fixed weight.
    if n_audio >= 1:
        measure = _measure_loudness(src, n_audio, trace=trace)
    else:
        measure = None
    if n_audio >= 1 and measure is None:
        logger.warning(
            "process_clip: loudness measurement failed for %s — using fixed mic weight",
            src.name,
        )
    sr = _probe_sample_rate(src, n_audio=n_audio, trace=trace)
    plan = plan_mix(measure, n_audio, get_settings(), sr)
    # Loudness first on the cheap PCM chain, then the peak against a real encode:
    # lowering the ceiling costs ~0.3 LU, which stays inside the loudness
    # tolerance, so the two loops do not have to chase each other.
    gained = _converge_gain(src, n_audio, plan, trace=trace)
    plan = _converge_peak(src, n_audio, gained, trace=trace)
    recovered = _recover_loudness(src, n_audio, plan, trace=trace)
    return n_audio, recovered


def _encode_with_fallback(
    src: Path,
    part: Path,
    w: int,
    h: int,
    encoder: str,
    duration: float,
    *,
    trace: list[dict] | None = None,
    color_transfer: str | None = None,
) -> tuple[bool, MixPlan, str]:
    """Try `encoder`; any failure — not just the startup probe, a mid-job hiccup
    or a hang past the timeout too — falls back to libx264 so a clip always
    reaches ready. Returns (tonemapped, the mix plan every attempt applied,
    the encoder that succeeded)."""
    n_audio, plan = _plan_audio(src, trace=trace)
    timeout_s = max(_ENCODE_TIMEOUT_FLOOR_S, duration * _ENCODE_TIMEOUT_PER_SOURCE_S)
    candidates = [encoder] if encoder == "libx264" else [encoder, "libx264"]
    last_error = ""
    last_exc: subprocess.CalledProcessError | subprocess.TimeoutExpired | None = None
    for i, enc in enumerate(candidates):
        try:
            tonemapped = _run_ffmpeg_encode(
                src, part, w, h, enc, n_audio, plan,
                timeout_s=timeout_s, color_transfer=color_transfer,
            )
            return tonemapped, plan, enc
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            last_exc = exc
            Path(part).unlink(missing_ok=True)
            # TimeoutExpired carries stderr as bytes even in text mode.
            stderr = exc.stderr
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", errors="replace")
            last_error = (stderr or "").strip()
            if isinstance(exc, subprocess.TimeoutExpired):
                # The tail of a killed encode is banner/progress text, not a cause.
                last_error = f"timed out after {timeout_s:.0f}s; {last_error}"
            msg = (
                "process_clip: %s encode failed, falling back to libx264"
                if i < len(candidates) - 1
                else "process_clip: %s encode failed"
            )
            _degrade(trace, "encode_failed", describe(exc), msg, enc, encoder=enc)
    assert last_exc is not None
    raise RuntimeError(f"ffmpeg encode failed: {last_error[-500:]}") from last_exc


def _run_thumb_ffmpeg(cmd: list[str], timeout: float) -> None:
    """Run one thumbnail ffmpeg, always bounded by `timeout` (F1). Raises
    CalledProcessError / TimeoutExpired for the caller to handle."""
    subprocess.run(
        cmd, check=True, capture_output=True, encoding="utf-8",
        errors="replace", timeout=timeout,
    )


def cut_thumbnail(
    rendition: Path,
    dest: Path,
    duration: float,
    at: float | None = None,
    timeout: float = _THUMB_TIMEOUT_S,
    *,
    trace: list[dict] | None = None,
) -> None:
    """Write a single-frame JPEG thumbnail from the SDR rendition (single home for
    thumbnail logic, shared by process baseline and the detect re-cut).

    `at=None` (baseline): decimate to ~`_THUMB_BASELINE_FRAMES` frames across the
    whole clip and let the `thumbnail` filter pick the most representative
    (Phase 0.2, memory-safe); on ffmpeg failure fall back to a fixed ~10% seek.
    `at=<ts>` (refine): seek to that second (clamped to `[0, duration-0.1]`) and
    grab the frame — detect uses this to move the poster onto `best_frame_ts`.

    Every subprocess is bounded by `timeout` — this can run on the single worker
    thread and a wedged ffmpeg can't be caught by try/except, only a timeout (F1).
    Writes atomically (`.part` + `os.replace`). Baseline raises only if BOTH the
    filter and the seek fallback fail (process guarantees a thumbnail at READY);
    the refine caller catches and keeps the baseline.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    max_seek = max(0.0, duration - 0.1)

    if at is not None:
        seek = max(0.0, min(at, max_seek))
        cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss", f"{seek:.3f}",
               "-i", str(rendition), "-frames:v", "1", "-q:v", "3",
               "-f", "image2", str(part)]
        try:
            _run_thumb_ffmpeg(cmd, timeout)
            os.replace(part, dest)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            Path(part).unlink(missing_ok=True)
            raise
        return

    k = _THUMB_BASELINE_FRAMES
    fps = k / duration if duration > 0 else 1.0
    baseline = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", str(rendition),
                "-vf", f"fps={fps:.6f},thumbnail=n={k}", "-frames:v", "1",
                "-q:v", "3", "-f", "image2", str(part)]
    try:
        _run_thumb_ffmpeg(baseline, timeout)
        os.replace(part, dest)
        return
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        Path(part).unlink(missing_ok=True)
        _degrade(
            trace, "thumbnail_seek_fallback", describe(exc),
            "cut_thumbnail: baseline filter failed on %s, trying 10%% seek", rendition,
        )

    seek = max(0.0, min(duration * 0.1, max_seek))
    fallback = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss", f"{seek:.3f}",
                "-i", str(rendition), "-frames:v", "1", "-q:v", "3",
                "-f", "image2", str(part)]
    try:
        _run_thumb_ffmpeg(fallback, timeout)
        os.replace(part, dest)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        Path(part).unlink(missing_ok=True)
        detail = getattr(exc, "stderr", "") or ""
        raise RuntimeError(f"ffmpeg thumbnail failed: {detail.strip()[-500:]}") from exc


def process_clip(src: Path, clip_id: int) -> ProcessResult:
    """Transcode `src` to a 720p H.264 rendition + thumbnail. Raises on failure.

    `result.process` is the persisted `clips.process_json` record:
    `{version: 1, encoder, selected, tonemapped, color_transfer, hw_rejected?, fallbacks}`
    where `encoder` made the file, `selected` is `_select_encoder`'s choice, `hw_rejected`
    maps any hardware encoder whose probe rejected it in this process to `{kind, detail}`
    (included when hardware is enabled and non-empty), and `fallbacks` is the degrade
    trace (`[]` when clean).
    """
    settings = get_settings()
    settings.ensure_dirs()

    duration = probe_duration(src)
    if not duration or duration <= 0:
        raise ValueError(f"could not read a positive duration from {src.name}")

    w, h = _target_dims(src, settings.rendition_height)
    selected = _select_encoder(settings.use_hardware_encoder)
    trace: list[dict] = []
    color_transfer = _probe_one(src, "stream=color_transfer", trace=trace)
    if not color_transfer:
        _degrade(
            trace,
            "color_transfer_unread",
            None,
            "process_clip: color_transfer unread for %s; encoding without tonemap",
            src.name,
        )

    rendition = settings.renditions_dir / f"{clip_id}.mp4"
    thumbnail = settings.thumbnails_dir / f"{clip_id}.jpg"

    # Encode to a .part sibling and atomically replace, so an interrupted encode
    # never leaves a truncated file that looks done.
    part = rendition.with_name(rendition.name + ".part")
    tonemapped, plan, used = _encode_with_fallback(
        src, part, w, h, selected, duration, trace=trace, color_transfer=color_transfer
    )
    os.replace(part, rendition)

    # Thumbnail from the finished SDR rendition (already tonemapped) so we never
    # re-tonemap and the thumb matches what plays. Baseline picks the most
    # representative frame across the clip; detect re-cuts at best_frame_ts (R1b).
    cut_thumbnail(rendition, thumbnail, duration, trace=trace)

    record: dict = {
        "version": 1,
        "encoder": used,
        "selected": selected,
        "tonemapped": tonemapped,
        "color_transfer": color_transfer,
        **(
            {"hw_rejected": dict(_HW_REJECTED)}
            if settings.use_hardware_encoder and _HW_REJECTED
            else {}
        ),
        "fallbacks": trace,
    }
    return ProcessResult(rendition, thumbnail, duration, tonemapped, plan.as_json(), record)


# A span re-encode of a 45 s 720p rendition takes ~7 s in software; a wedged ffmpeg
# must not hold the single worker thread, and only a timeout can free it (F1).
_SPAN_TIMEOUT_S = 600


def process_span(
    clip_id: int, start_s: float, end_s: float, settings: Settings | None = None
) -> ProcessResult:
    """Re-encode `renditions/{clip_id}.mp4` between `start_s` and `end_s` into the auto
    editor's copy `edited/{clip_id}.mp4`. Raises on failure.

    A re-encode, not a stream copy, because renditions carry a keyframe only every
    ~4.2 s; input-side `-ss`/`-to` with accurate seek makes the cut frame-exact and gives
    audio and video the same span. The rendition is already tonemapped, 720p and
    loudness-normalized, so the video only needs the encoder's pixel format and every
    audio track is re-encoded as stereo aac at `AUDIO_BITRATE_K` (the codec settings
    `_audio_args` gives the rendition). A failed hardware encode, or one whose output
    has no readable duration, is retried with libx264. Returns the copy's probed
    duration; `thumbnail_path` is the clip's usual poster, which the caller recuts."""
    settings = settings or get_settings()
    settings.ensure_dirs()
    src = settings.renditions_dir / f"{clip_id}.mp4"
    out = settings.edited_dir / f"{clip_id}.mp4"
    part = out.with_name(out.name + ".part")
    encoder = _select_encoder(settings.use_hardware_encoder)
    trace: list[dict] = []
    error = ""
    for enc in [encoder] if encoder == "libx264" else [encoder, "libx264"]:
        cmd = (
            ["ffmpeg", "-nostdin", "-y"] + (["-init_hw_device", "qsv=hw"] if enc == "qsv" else [])
            + ["-accurate_seek", "-ss", f"{start_s:.3f}", "-to", f"{end_s:.3f}", "-i", str(src),
               "-map", "0:v:0", "-map", "0:a?",
               "-vf", "format=nv12" if enc == "qsv" else "format=yuv420p"]
            + _video_flags(enc)
            # No `-avoid_negative_ts make_zero`, because on this re-encode it shifts the
            # copy past libx264's negative B-frame DTS (video starting at 0.033 s, audio
            # at 0.012 s) and the copy then plays ~2 frames behind `to_copy_time`.
            + ["-c:a", "aac", "-b:a", f"{AUDIO_BITRATE_K}k", "-ac", "2",
               "-movflags", "+faststart", "-f", "mp4", str(part)]
        )
        logger.info("process_span: encoding with %s: %s", enc, shlex.join(cmd))
        try:
            subprocess.run(cmd, check=True, capture_output=True, encoding="utf-8",
                           errors="replace", timeout=_SPAN_TIMEOUT_S)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            part.unlink(missing_ok=True)
            # TimeoutExpired carries stderr as bytes even in text mode.
            stderr = exc.stderr
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", errors="replace")
            error = str(stderr or exc).strip()[-500:]
            _degrade(
                trace, "encode_failed", describe(exc),
                "process_span: %s encode failed for clip %s", enc, clip_id,
                encoder=enc,
            )
            continue
        duration = probe_duration(part)
        if not duration or duration <= 0:
            # A hardware encode that wrote an unreadable file gets the libx264 try too.
            part.unlink(missing_ok=True)
            error = f"edited copy of clip {clip_id} has no readable duration"
            _degrade(
                trace, "copy_unreadable", None,
                "process_span: %s output for clip %s has no readable duration",
                enc, clip_id,
                encoder=enc,
            )
            continue
        os.replace(part, out)
        thumbnail = settings.thumbnails_dir / f"{clip_id}.jpg"
        record: dict = {
            "version": 1,
            "encoder": enc,
            "selected": encoder,
            **(
                {"hw_rejected": dict(_HW_REJECTED)}
                if settings.use_hardware_encoder and _HW_REJECTED
                else {}
            ),
            "fallbacks": trace,
        }
        return ProcessResult(out, thumbnail, duration, False, None, record)
    raise RuntimeError(f"ffmpeg span encode failed: {error}")
