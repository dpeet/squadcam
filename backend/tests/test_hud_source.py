"""HUD reader on the source capture (hud-event-timeline 5.1, D17): `choose_input`'s
fallbacks, the retime that keeps the source's frames on the rendition's clock, and the
2x OCR crops landing on the same HUD content at the source's scale. Every video is a
small synthetic one made in the test's temp dir by real ffmpeg, hence `slow`.
"""

from __future__ import annotations

import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from squadcam_backend.config import Settings
from squadcam_backend.hud import games, readers, timeline
from squadcam_backend.process import video_filter

BF6 = games.hud_for_game("Battlefield 6")
assert BF6 is not None


def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args], check=True)


def _rendition(src: Path, out: Path, *extra: str) -> Path:
    """A rendition the way process.py makes one: the whole source through the same
    720p filter, default (VFR) sync onto 1/rate slots."""
    vf, _ = video_filter("bt709", readers.W, readers.H)
    _ffmpeg("-i", str(src), *extra, "-vf", vf, "-c:v", "libx264", "-qp", "0", str(out))
    return out


def _ramp_source(path: Path, size: str = "1920x1080", seconds: int = 3) -> Path:
    """60 fps, each frame one luma step brighter than the last (so a frame's mean names
    its index), with capture-clock jitter like the DVR's (a frame up to 1.2 ms early, so
    frame 15 sits at 0.2498 s like 309's 0.249878 s), on a 1/90000 time base like the
    DVR's. `settb` and `-enc_time_base` carry the 1/90000 base through filter and
    encoder, because on lavfi's 1/60 base setpts rounds the jitter away."""
    _ffmpeg("-f", "lavfi", "-i", f"color=c=black:s={size}:r=60:d={seconds}",
            "-vf", "eq=brightness=n*0.004:eval=frame,settb=1/90000,"
            "setpts='(N/60-0.0002*mod(N,7))/TB'",
            "-fps_mode", "passthrough", "-enc_time_base", "1/90000",
            "-video_track_timescale", "90000",
            "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", str(path))
    return path


def _means(frames) -> list[tuple[float, float]]:
    return [(t, round(float(readers.frame_720(f).mean()), 1)) for t, f in frames]


def test_rendition_slots_round_to_the_nearest_slot_and_never_reuse_one():
    tb, rate = Fraction(1, 90000), Fraction(60)
    # 289's drift: a frame at slot 1612.51 jumps to 1614, and the next (1614.46) then
    # takes 1615, not its nearest 1614.
    pts = [round(s * 1500) for s in (1611.45, 1612.51, 1613.46, 1614.40)]
    assert readers.rendition_slots(pts, tb, rate) == [1611, 1613, 1614, 1615]
    # A frame just early of its slot (309's 0.249878 s) lands on the slot.
    assert readers.rendition_slots([0, 22489], tb, rate) == [0, 15]


@pytest.mark.slow
def test_source_frames_carry_the_renditions_timestamps(tmp_path):
    src = _ramp_source(tmp_path / "src.mp4")
    rend = _rendition(src, tmp_path / "rend.mp4")
    # The jitter survives into the file: frame 15 is early of its 0.25 s slot.
    probe = readers._probe(src)
    assert probe is not None and probe["pts"][15] == 22482  # 0.2498 s at 1/90000
    inp = readers.choose_input(src, rend)
    assert inp.record == {"read": "source", "height": 1080, "tonemapped": False}
    from_rendition = _means(readers.iter_frames(rend, 2.0))
    from_source = list(readers.iter_frames(src, 2.0, retime_vf=inp.retime_vf,
                                           source_vf=inp.source_vf))
    assert from_source[0][1].shape == (readers.H2, readers.W2, 3)
    # Same labels, and each label shows the same frame (a neighbour is ~1.2 luma off).
    assert [t for t, _ in from_source] == [t for t, _ in from_rendition] == [
        0.0, 0.5, 1.0, 1.5, 2.0, 2.5]
    assert np.allclose([m for _, m in _means(from_source)],
                       [m for _, m in from_rendition], atol=0.5)
    # The retime is what does it: the raw capture clock samples a neighbour on the
    # jittered slot edges (the edge frame is early of 0.25 s, so it falls in slot 0).
    raw = _means(readers.iter_frames(src, 2.0, source_vf=inp.source_vf))
    assert not np.allclose([m for _, m in raw], [m for _, m in from_rendition], atol=0.5)


def _hud_scene(height: int) -> np.ndarray:
    """One HUD-like picture drawn at 4K and area-downscaled to `height`, so both scales
    show the same content: white text in the kill feed and the label row."""
    import cv2

    k = 3
    img = np.full((720 * k, 1280 * k, 3), 40, np.uint8)
    assert BF6 is not None
    for (x, y, w, h), text in ((BF6.feed_box, "WolfRunner  Wildwoods04"),
                               (BF6.label_box, "KILL CONFIRMED")):
        cv2.putText(img, text, ((x + 20) * k, (y + 40) * k), cv2.FONT_HERSHEY_SIMPLEX,
                    0.6 * k, (255, 255, 255), 2 * k, cv2.LINE_AA)
    return cv2.resize(img, (height * 16 // 9, height), interpolation=cv2.INTER_AREA)


def _still(img: np.ndarray, path: Path) -> Path:
    import cv2

    png = path.with_suffix(".png")
    cv2.imwrite(str(png), img)
    _ffmpeg("-loop", "1", "-i", str(png), "-t", "1", "-r", "60", "-c:v", "libx264",
            "-qp", "0", "-pix_fmt", "yuv444p", str(path))
    return path


@pytest.mark.slow
def test_ocr_crops_land_on_the_same_hud_content_at_both_scales(tmp_path, monkeypatch):
    assert BF6 is not None
    src = _still(_hud_scene(1080), tmp_path / "src.mp4")
    rend = _rendition(src, tmp_path / "rend.mp4")
    inp = readers.choose_input(src, rend)
    assert inp.record["read"] == "source"
    hires = next(f for _, f in readers.iter_frames(src, 2.0, retime_vf=inp.retime_vf,
                                                   source_vf=inp.source_vf))
    low = next(f for _, f in readers.iter_frames(rend, 2.0))

    def ink_centre(c: np.ndarray) -> np.ndarray:
        ys, xs = np.nonzero(c.max(axis=2) > 150)
        return np.array([xs.mean(), ys.mean()])

    for box in (BF6.feed_box, BF6.label_box):
        a = readers.ocr_crop(low, box)
        b = readers.ocr_crop(low, box, hires=hires)
        # The rendition's 2x size, the same text in the same place.
        assert a.shape == b.shape == (box[3] * 2, box[2] * 2, 3)
        assert np.abs(ink_centre(a) - ink_centre(b)).max() < 2.0
        assert np.corrcoef(a.mean(axis=2).ravel(), b.mean(axis=2).ravel())[0, 1] > 0.9

    # read_frame hands OCR crops of the rendition's size on both paths.
    seen: dict[str, list[tuple[int, ...]]] = {"low": [], "hires": []}

    class _Engine:
        key = "low"

        def __call__(self, crop):
            seen[self.key].append(crop.shape)
            return type("R", (), {"boxes": None, "txts": None, "scores": None})()

    engine = _Engine()
    monkeypatch.setattr(readers, "ocr_engine", lambda _threads: engine)
    readers.read_frame(0.0, low, BF6)
    engine.key = "hires"
    read = readers.read_frame(0.0, hires, BF6)
    assert seen["hires"] == seen["low"] and seen["low"]
    # Luma and templates read the 720p view of the source frame.
    assert abs(read.luma - readers.read_frame(0.0, low, BF6).luma) < 2.0


@pytest.mark.slow
def test_choose_input_falls_back_to_the_rendition(tmp_path):
    src = _ramp_source(tmp_path / "src.mp4", size="640x360")
    rend = _rendition(src, tmp_path / "rend.mp4")
    short = _rendition(src, tmp_path / "short.mp4", "-t", "2")
    garbage = tmp_path / "garbage.mp4"
    garbage.write_bytes(b"not a video" * 100)

    assert readers.choose_input(None, rend).record == {"read": "rendition",
                                                       "fallback": "no_source"}
    missing = readers.choose_input(tmp_path / "gone.mp4", rend)
    assert (missing.path, missing.record["fallback"]) == (rend, "source_missing")
    assert readers.choose_input(garbage, rend).record["fallback"] == "source_unreadable"
    mismatch = readers.choose_input(src, short)
    assert mismatch.path == short and mismatch.source_vf is None
    assert mismatch.record == {"read": "rendition", "fallback": "duration_mismatch",
                               "source_s": pytest.approx(3.0, abs=0.05),
                               "rendition_s": pytest.approx(2.0, abs=0.05)}
    # Off the slot grid (like the pre-2026-09 renditions, every second frame 3 ms
    # late): the clock check refuses.
    shifted = tmp_path / "shifted.mp4"
    _ffmpeg("-i", str(rend), "-vf", "setpts='PTS+mod(N,2)*0.003/TB'", "-fps_mode",
            "passthrough", "-enc_time_base", "1/15360", "-video_track_timescale", "15360",
            "-c:v", "libx264", "-qp", "0", str(shifted))
    assert readers.choose_input(src, shifted).record["fallback"] == "clock_mismatch"
    # A different start time (the CLI subtracts it per input) refuses before the clock.
    offset = tmp_path / "offset.mp4"
    _ffmpeg("-i", str(src), "-c", "copy", "-output_ts_offset", "0.5", str(offset))
    assert readers.choose_input(offset, rend).record == {
        "read": "rendition", "fallback": "start_mismatch", "source_start": "1/2",
        "rendition_start": "0"}


def test_choose_input_falls_back_when_a_probe_has_no_video_packets(tmp_path, monkeypatch):
    # Two empty packet lists compare equal, so the clock check alone would accept them.
    src = tmp_path / "src.mp4"
    src.write_bytes(b"x")
    probe = {"duration": 3.0, "start": Fraction(0), "height": 1080, "trc": "bt709",
             "rate": Fraction(60), "time_base": Fraction(1, 90000)}
    monkeypatch.setattr(readers, "_probe", lambda path, **_: {**probe, "pts": []})
    assert readers.choose_input(src, tmp_path / "rend.mp4").record == {
        "read": "rendition", "fallback": "packets_missing", "source_packets": 0,
        "rendition_packets": 0}
    monkeypatch.setattr(readers, "_probe", lambda path, **_: {
        **probe, "pts": [0, 1500] if path == src else []})
    assert readers.choose_input(src, tmp_path / "rend.mp4").record["fallback"] == (
        "packets_missing")


def test_choose_input_records_source_and_rendition_probe_errors_distinctly(
    tmp_path, monkeypatch
):
    src = tmp_path / "src.mp4"
    rend = tmp_path / "rend.mp4"
    src.write_bytes(b"x")
    rend.write_bytes(b"y")
    probe = {"duration": 3.0, "start": Fraction(0), "height": 1080, "trc": "bt709",
             "rate": Fraction(60), "time_base": Fraction(1, 90000), "pts": [0, 1500]}

    def fail_src(path, *, diag=None):
        if diag is not None:
            diag["error"] = {"type": "CalledProcessError", "returncode": 1, "stderr": "bad src"}

    monkeypatch.setattr(readers, "_probe", fail_src)
    src_rec = readers.choose_input(src, rend).record
    assert src_rec["fallback"] == "source_unreadable"
    assert src_rec["source_probe_error"]["stderr"] == "bad src"
    assert "rendition_probe_error" not in src_rec

    def fail_rend(path, *, diag=None):
        if path == src:
            return probe
        if diag is not None:
            diag["error"] = {"type": "CalledProcessError", "returncode": 1, "stderr": "bad rend"}
        return None

    monkeypatch.setattr(readers, "_probe", fail_rend)
    rend_rec = readers.choose_input(src, rend).record
    assert rend_rec["fallback"] == "rendition_unprobed"
    assert rend_rec["rendition_probe_error"]["stderr"] == "bad rend"
    assert "source_probe_error" not in rend_rec


def _garbage_payload(src: Path, out: Path) -> Path:
    """`src` with every byte of its mdat payload replaced by noise: the container and
    packet table are intact, so `choose_input` accepts it, but ffmpeg decodes no frame
    and exits non-zero (69 on ffmpeg 9, checked 2026-10-15)."""
    import random

    data = bytearray(src.read_bytes())
    i = data.find(b"mdat")
    size = int.from_bytes(data[i - 4 : i], "big")
    rng = random.Random(1)
    data[i + 4 : i - 4 + size] = bytes(rng.randrange(256) for _ in range(size - 8))
    out.write_bytes(bytes(data))
    return out


@pytest.mark.slow
def test_choose_input_tonemaps_an_hdr_source(tmp_path):
    src = tmp_path / "hdr.mp4"
    # Tagged like 309's capture (PQ, BT.2020, full range); libx265 drops -color_trc.
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=60:d=1",
            "-vf", "format=yuv420p10le,setparams=range=pc:color_primaries=bt2020:"
            "color_trc=smpte2084:colorspace=bt2020nc",
            "-c:v", "libx265", "-x265-params", "log-level=error", str(src))
    rend = tmp_path / "rend.mp4"
    vf, tonemapped = video_filter("smpte2084", readers.W, readers.H)
    assert tonemapped
    _ffmpeg("-i", str(src), "-vf", vf, "-c:v", "libx264", "-qp", "0", str(rend))
    inp = readers.choose_input(src, rend)
    assert inp.record == {"read": "source", "height": 1080, "tonemapped": True}
    assert inp.source_vf is not None and "tonemap" in inp.source_vf
    # The HUD keeps tonemapping at the source size (process._TONEMAP_THEN_RESIZE).
    assert inp.source_vf.index("tonemap") < inp.source_vf.index(f"w={readers.W2}")
    frames = list(readers.iter_frames(src, 2.0, retime_vf=inp.retime_vf,
                                      source_vf=inp.source_vf))
    assert [t for t, _ in frames] == [0.0, 0.5]
    assert frames[0][1].shape == (readers.H2, readers.W2, 3)


@pytest.mark.slow
def test_build_timeline_reads_the_source_and_records_it(tmp_path):
    src = _ramp_source(tmp_path / "src.mp4", seconds=1)
    rend = _rendition(src, tmp_path / "rend.mp4")
    shapes = []

    def read(t, img, _game, **_k):
        shapes.append(img.shape)
        return readers.FrameRead(t=t, luma=float(img.mean()))

    settings = Settings(hud_enabled=True)
    assert BF6 is not None
    record = timeline.build_timeline(rend, BF6, [], settings, source=src, read=read)
    # The ramp is H.264, which the HUD decodes on the CPU (readers._QSV_CODECS).
    # `spin` joins once any OCR engine was built in this process (readers.ocr_spin).
    record["input"].pop("spin", None)
    assert record["input"] == {"read": "source", "height": 1080, "tonemapped": False,
                               "decode_skip": "format", "decode": "cpu"}
    assert shapes == [(readers.H2, readers.W2, 3)] * 2
    shapes.clear()
    record = timeline.build_timeline(rend, BF6, [], settings, source=tmp_path / "gone.mp4",
                                     read=read)
    # `spin` joins once any OCR engine was built in this process (readers.ocr_spin).
    record["input"].pop("spin", None)
    assert record["input"] == {"read": "rendition", "fallback": "source_missing",
                               "decode": "cpu"}
    assert shapes == [(readers.H, readers.W, 3)] * 2


@pytest.mark.slow
def test_a_source_that_fails_to_decode_is_read_again_from_the_rendition(tmp_path):
    good = _ramp_source(tmp_path / "good.mp4", size="640x360", seconds=1)
    rend = _rendition(good, tmp_path / "rend.mp4")
    src = _garbage_payload(good, tmp_path / "src.mp4")
    assert readers.choose_input(src, rend).record["read"] == "source"
    shapes = []

    def read(t, img, _game, **_k):
        shapes.append(img.shape)
        return readers.FrameRead(t=t, luma=float(img.mean()))

    assert BF6 is not None
    record = timeline.build_timeline(rend, BF6, [], Settings(hud_enabled=True),
                                     source=src, read=read)
    assert record["input"]["read"] == "rendition"
    assert record["input"]["fallback"] == "source_decode_failed"
    assert "exited" in record["input"]["source_error"]["message"]
    assert "error" not in record and record["stats"]["frames"] == 2
    assert shapes == [(readers.H, readers.W, 3)] * 2


@pytest.mark.slow
@pytest.mark.skipif(not readers.qsv_decode_available(), reason="no QSV device here")
def test_a_qsv_decode_yields_the_cpu_decodes_frames(tmp_path):
    # An HEVC encode, a codec the HUD decodes on the iGPU (readers._QSV_CODECS).
    src = tmp_path / "src.mp4"
    _ffmpeg("-i", str(_ramp_source(tmp_path / "ramp.mp4", seconds=1)), "-c:v", "libx265",
            "-x265-params", "log-level=error:crf=4", "-pix_fmt", "yuv420p",
            "-video_track_timescale", "90000", str(src))
    inp = readers.choose_input(src, _rendition(src, tmp_path / "rend.mp4"))
    assert inp.qsv_format == "nv12", inp.record
    cpu = list(readers.iter_frames(src, 2.0, retime_vf=inp.retime_vf,
                                   source_vf=inp.source_vf))
    qsv = list(readers.iter_frames(src, 2.0, retime_vf=inp.retime_vf,
                                   source_vf=inp.source_vf, qsv_format=inp.qsv_format))
    assert [t for t, _ in qsv] == [t for t, _ in cpu] == [0.0, 0.5]
    for (_, a), (_, b) in zip(cpu, qsv, strict=True):
        # The same frame (each is one luma step brighter than the last), though the iGPU
        # decoder may round a pixel differently from libavcodec.
        assert abs(float(a.mean()) - float(b.mean())) < 0.5


@pytest.mark.parametrize(("codec", "pix_fmt", "want"), [
    ("av1", "yuv420p10le", "p010le"), ("hevc", "yuv420p", "nv12"),
    ("h264", "yuv420p", None),  # a dropped frame is concealed differently on the iGPU
    ("vp9", "yuv420p", None),  # never compared against the CPU decode
    ("hevc", "yuv422p10le", None), ("mpeg4", "yuv420p", None),
])
def test_qsv_decodes_only_codecs_that_match_the_cpu_decode(codec, pix_fmt, want):
    assert readers.qsv_decode_format(codec, pix_fmt) == want
