"""Process tests (S3) — the filter-graph decisions (fast) + real encodes (slow).

Everything except the `slow` integration tests runs without touching ffmpeg:
`_probe_one` is stubbed, so the HDR predicate and the scaling math are asserted
as pure functions. The integration tests are marked `slow` and skip cleanly when
ffmpeg/ffprobe aren't on PATH.

Test list:
  - an HDR transfer (smpte2084 / arib-std-b67) selects the tonemap chain and pins
    the input transfer; SDR and untagged clips get scale-only
  - target dims preserve aspect and never go odd (yuv420p rejects odd)
  - QSV gets nv12 in the filter chain (no hwupload in this graph); _video_flags
    names the right codec per encoder (incl. h264_videotoolbox / -q:v for macOS)
  - encoder selection is platform-aware: Linux/Windows do NVENC -> QSV -> libx264,
    macOS does VideoToolbox -> libx264; hardware disabled skips every probe, NVENC
    winning short-circuits the QSV probe, and neither OS probes the other's
    encoders (macOS never probes NVENC/QSV, Linux never probes VideoToolbox)
  - VideoToolbox probe/encode carry no -init_hw_device and feed yuv420p (not nv12)
  - a mid-job encode failure (not just the startup probe) falls back to
    libx264 and still produces a rendition; libx264 itself has no fallback; a
    stale .part from the failed hardware attempt doesn't survive into the
    libx264 output
  - the QSV probe and real-encode command argv shape (init_hw_device, nv12,
    +faststart, audio flags); NVENC/QSV probes are @cache'd per process, so a
    second clip's `_select_encoder` call doesn't re-probe
  - loudness (rendition-audio-loudness): `_parse_ebur128` reads both summary
    blocks and maps a `-inf` peak to None; `plan_mix` covers every rules-table row
    with the real corpus numbers (matched / matched_partial / mic_quiet /
    game_silent / silent / single / no_audio / fallback), and every mode
    serializes to a non-null record; `_measure_loudness` degrades to None on a
    nonzero exit, a short read, a timeout, or a missing ffmpeg, and never names
    [0:a:1] on a single-track source; `_audio_args` puts volume+alimiter on the
    mix (and only the mix), normalizes a single track, and emits neither for a
    limit=False plan (a real fallback plan keeps the limiter when audio exists)
  - [slow] a real 1s clip transcodes to a faststart H.264 rendition + a thumbnail,
    with the duration reported back and no .part files left behind
  - [slow] the 3-track rendition's default track is loudness-matched and lands on
    the target with headroom; a single-track source is normalized too
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from squadcam_backend import backfill_rendition_audio, process, trim
from squadcam_backend.config import Settings
from squadcam_backend.models import Clip, ClipEditRequest, ClipStatus, User
from squadcam_backend.process import (
    MixPlan,
    ProcessResult,
    _build_vf,
    _target_dims,
    process_clip,
    video_filter,
)

FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg/ffprobe not on PATH")

DUMMY = Path("/nowhere/clip.mp4")  # never opened — _probe_one is stubbed


def _stub_probe(monkeypatch, **entries: str) -> None:
    """Answer `_probe_one(path, entry)` from a dict, so no ffprobe runs."""
    monkeypatch.setattr(
        process,
        "_probe_one",
        lambda path, entry, stream="v:0", *, trace=None: entries.get(entry, ""),
    )


@pytest.fixture
def _clear_hw_probe_cache():
    """`_nvenc_usable`/`_qsv_usable`/`_videotoolbox_usable` are `@cache`d (probe
    once per process). Any test that calls the *real* functions (not a
    monkeypatched replacement) must clear that cache before and after, or it
    leaks into other tests in the run."""
    process._HW_REJECTED.clear()
    for probe in (process._nvenc_usable, process._qsv_usable, process._videotoolbox_usable):
        probe.cache_clear()
    yield
    process._HW_REJECTED.clear()
    for probe in (process._nvenc_usable, process._qsv_usable, process._videotoolbox_usable):
        probe.cache_clear()


# --- HDR detection ------------------------------------------------------------

@pytest.mark.parametrize("transfer", ["smpte2084", "arib-std-b67"])
def test_an_hdr_transfer_selects_the_tonemap_chain(monkeypatch, transfer):
    _stub_probe(monkeypatch, **{"stream=color_transfer": transfer})

    vf, tonemapped = _build_vf(DUMMY, 1280, 720)

    assert tonemapped is True
    assert "tonemap=hable" in vf
    # The clip's own transfer is pinned as the zscale input, so an HDR file that's
    # mistagged upstream can't fail with "no path between colorspaces".
    assert f"tin={transfer}" in vf
    assert vf.endswith("format=yuv420p")  # 8-bit SDR out


@pytest.mark.parametrize("transfer", ["bt709", "smpte170m", "", "unknown"])
def test_sdr_and_untagged_clips_get_scale_only(monkeypatch, transfer):
    _stub_probe(monkeypatch, **{"stream=color_transfer": transfer})

    vf, tonemapped = _build_vf(DUMMY, 1280, 720)

    assert tonemapped is False
    assert "tonemap" not in vf
    assert vf == "scale=w=1280:h=720:flags=lanczos,format=yuv420p"


def test_the_tonemap_chain_carries_the_requested_output_size(monkeypatch):
    _stub_probe(monkeypatch, **{"stream=color_transfer": "smpte2084"})

    vf, _ = _build_vf(DUMMY, 960, 540)

    assert "w=960:h=540" in vf


def test_the_rendition_resizes_in_linear_light_before_the_tonemap(monkeypatch):
    _stub_probe(monkeypatch, **{"stream=color_transfer": "smpte2084"})

    vf, _ = _build_vf(DUMMY, 1280, 720)

    steps = vf.split(",")
    linearize = next(i for i, s in enumerate(steps) if "t=linear" in s)
    resize = steps.index("zscale=w=1280:h=720:f=lanczos")
    # Its own zscale after linearizing: on the linearizing call zimg would resize the
    # PQ signal (see process._TONEMAP).
    assert "w=" not in steps[linearize]
    assert linearize < resize < next(i for i, s in enumerate(steps) if s.startswith("tonemap"))


def test_the_hud_chain_tonemaps_before_it_resizes():
    vf, tonemapped = video_filter("smpte2084", 2560, 1440, resize_first=False)

    assert tonemapped
    assert vf.index("tonemap=hable") < vf.index("w=2560:h=1440")


# --- target dimensions --------------------------------------------------------

@pytest.mark.parametrize(("sw", "sh", "height", "expected"), [
    (1920, 1080, 720, (1280, 720)),   # 16:9 -> 720p
    (2560, 1440, 720, (1280, 720)),
    (1440, 1080, 720, (960, 720)),    # 4:3 keeps its aspect
    (1920, 1080, 721, (1280, 720)),   # odd requested height rounds down
    (128, 128, 128, (128, 128)),      # square passthrough
])
def test_target_dims_preserve_aspect_and_stay_even(monkeypatch, sw, sh, height, expected):
    _stub_probe(monkeypatch, **{"stream=width": str(sw), "stream=height": str(sh)})

    assert _target_dims(DUMMY, height) == expected


def test_target_width_is_rounded_to_an_even_number(monkeypatch):
    # 1000x563 at h=360 gives 639.6 wide — yuv420p would reject an odd width.
    _stub_probe(monkeypatch, **{"stream=width": "1000", "stream=height": "563"})

    w, h = _target_dims(DUMMY, 360)

    assert w % 2 == 0 and h % 2 == 0


# --- QSV pixel format wiring ---------------------------------------------------

def test_qsv_pix_fmt_feeds_nv12_into_the_filter_chain(monkeypatch):
    _stub_probe(monkeypatch, **{"stream=color_transfer": "bt709"})

    vf, _ = _build_vf(DUMMY, 1280, 720, pix_fmt="nv12")

    assert vf.endswith("format=nv12")


def test_qsv_pix_fmt_applies_to_the_tonemap_chain_too(monkeypatch):
    _stub_probe(monkeypatch, **{"stream=color_transfer": "smpte2084"})

    vf, tonemapped = _build_vf(DUMMY, 1280, 720, pix_fmt="nv12")

    assert tonemapped is True
    assert vf.endswith("format=nv12")


def test_video_flags_for_qsv_names_h264_qsv_and_caps_bitrate():
    flags = process._video_flags("qsv")

    assert flags[:2] == ["-c:v", "h264_qsv"]
    assert "-low_power" in flags
    # VDENC CQP ignores a bitrate cap, so QSV uses VBR (-b:v target) under -maxrate,
    # NOT constant-QP (-q:v). This is what actually bounds the rendition size.
    assert "-b:v" in flags and "-q:v" not in flags
    assert "-maxrate" in flags


@pytest.mark.parametrize("encoder", ["libx264", "qsv", "nvenc", "videotoolbox"])
def test_every_encoder_caps_the_bitrate(encoder):
    # A rendition must never exceed the uplink/Slack budget regardless of encoder
    # (a 27 Mbps QSV/CRF clip failed Slack upload over the 50 up link).
    flags = process._video_flags(encoder)
    assert "-maxrate" in flags
    assert flags[flags.index("-maxrate") + 1] == f"{process.RENDITION_MAXRATE_K}k"


def test_video_flags_for_nvenc_names_h264_nvenc():
    flags = process._video_flags("nvenc")

    assert flags[:2] == ["-c:v", "h264_nvenc"]


def test_video_flags_default_is_libx264():
    flags = process._video_flags("libx264")

    assert flags[:2] == ["-c:v", "libx264"]


def test_video_flags_for_videotoolbox_names_h264_videotoolbox_and_a_quality_knob():
    flags = process._video_flags("videotoolbox")

    assert flags[:2] == ["-c:v", "h264_videotoolbox"]
    # Constant-quality (-q:v), not CRF: VideoToolbox's scale is inverted (0-100).
    assert "-q:v" in flags
    assert str(process.VIDEOTOOLBOX_QUALITY) in flags
    # H.264 rendition — the HEVC-only -tag:v hvc1 must not leak in.
    assert "hvc1" not in flags


# --- audio args: merged-track rendition (rendition-audio-merge-track) ----------

def _plan(mic_weight: float = 0.15, gain_db: float = 0.0, limit: bool = False, **kw) -> MixPlan:
    """A MixPlan for the argv tests — defaults to today's untouched-audio shape
    (fixed weight, no gain, no limiter) so each test opts into what it asserts."""
    return MixPlan("matched", mic_weight, gain_db, limit=limit, target_lufs=-16.0, **kw)


def test_audio_args_two_tracks_puts_the_mix_first_and_default():
    pre_map, maps, codecs = process._audio_args(2, _plan())

    # amix of the two source tracks, weighted, in one filter arg.
    assert pre_map[0] == "-filter_complex"
    assert "amix=inputs=2" in pre_map[1]
    assert "weights=1 0.15" in pre_map[1] and "normalize=0" in pre_map[1]
    # Mixed track mapped FIRST (Slack/Chrome play stream order, not disposition),
    # then the two source tracks.
    assert maps == ["-map", "[mixed]", "-map", "0:a:0", "-map", "0:a:1"]
    # a:0 is the default; the separates are not.
    assert codecs[codecs.index("-disposition:a:0") + 1] == "default"
    assert codecs[codecs.index("-disposition:a:1") + 1] == "0"
    assert codecs[codecs.index("-disposition:a:2") + 1] == "0"
    assert "-c:a" in codecs and "aac" in codecs
    # Titles carry NO embedded quotes (subprocess has no shell to strip them).
    assert "title=Mixed (Game+Voice)" in codecs
    assert not any('"' in a for a in codecs)


def test_audio_args_mic_weight_comes_from_the_plan():
    pre_map, _, _ = process._audio_args(2, _plan(mic_weight=0.3))

    assert "weights=1 0.3" in pre_map[1]


def test_audio_args_single_track_maps_only_first_and_never_touches_a1():
    pre_map, maps, codecs = process._audio_args(1, _plan())

    assert pre_map == []  # no filter_complex when the plan asks for no processing
    assert maps == ["-map", "0:a:0"]  # regression guard: no 0:a:1 (which crashes)
    assert "0:a:1" not in maps
    assert "-c:a" in codecs and "aac" in codecs


def test_audio_args_zero_audio_is_video_only():
    assert process._audio_args(0, _plan()) == ([], [], [])


def test_audio_args_probe_failure_falls_back_to_optional_map_not_silence():
    # n < 0 signals a FAILED probe; it must keep any audio via the optional map,
    # NOT drop to the video-only (0-audio) branch.
    pre_map, maps, codecs = process._audio_args(-1, _plan())

    assert pre_map == []
    assert maps == ["-map", "0:a:0?"]  # optional — carries audio if present, never crashes
    assert "-c:a" in codecs and "aac" in codecs


# --- loudness measurement + mix planning (rendition-audio-loudness) -----------

# Verbatim ffmpeg stderr from a dual-ebur128 pass (8.1.2; 7.1.5 prints the same
# shape): a real track and a fully silent one (-70.0 LUFS / -inf dBFS peak).
EBUR128_STDERR = """\
[Parsed_ebur128_0 @ 0x7501c4003680] Summary:

  Integrated loudness:
    I:         -21.8 LUFS
    Threshold: -31.8 LUFS

  Loudness range:
    LRA:         0.0 LU
    Threshold:   0.0 LUFS
    LRA low:     0.0 LUFS
    LRA high:    0.0 LUFS

  True peak:
    Peak:      -18.1 dBFS
[Parsed_ebur128_1 @ 0x7501c4003a40] Summary:

  Integrated loudness:
    I:         -70.0 LUFS
    Threshold:   0.0 LUFS

  Loudness range:
    LRA:         0.0 LU
    Threshold:   0.0 LUFS
    LRA low:     0.0 LUFS
    LRA high:    0.0 LUFS

  True peak:
    Peak:       -inf dBFS
"""


def _settings(**kw: Any) -> Settings:
    """Loudness settings pinned explicitly, so a SQUADCAM_* var exported in the shell
    can't move a number an assertion depends on. The gap is pinned at 10, not the shipped default of
    0, because these assertions encode the corpus arithmetic as it was measured;
    the shipped value has its own tests below."""
    base: dict[str, Any] = {
        "rendition_mic_weight": 0.15, "rendition_mic_gap_lu": 10.0,
        "rendition_normalize": True, "rendition_target_lufs": -16.0,
    }
    return Settings(**(base | kw))


def test_parse_ebur128_reads_both_blocks_and_maps_inf_peak_to_none():
    parsed = process._parse_ebur128(EBUR128_STDERR)

    assert parsed[0] == (-21.8, -18.1)
    # A silent track: -70 LUFS is a real number, but -inf peak is not — None, so
    # the JSON record can't claim a peak that doesn't exist.
    assert parsed[1] == (-70.0, None)
    # `Threshold:` lines share the block; only I:/Peak: are read.
    assert len(parsed) == 2


def test_parse_ebur128_keeps_a_minus_inf_loudness_finite():
    # -Infinity is not valid JSON and this lands in a DB column, so an `I: -inf`
    # reads as the -70 ffmpeg prints for a silent track.
    stderr = EBUR128_STDERR.replace("I:         -70.0 LUFS", "I:         -inf LUFS")

    assert process._parse_ebur128(stderr)[1] == (-70.0, None)


def test_parse_ebur128_reads_the_true_peak_not_a_sample_peak():
    # `peak=sample+true` prints a Sample-peak block with the identical line shape
    # first; the parser must not plan off it.
    stderr = EBUR128_STDERR.replace(
        "  True peak:\n    Peak:      -18.1 dBFS",
        "  Sample peak:\n    Peak:      -30.0 dBFS\n\n  True peak:\n    Peak:      -18.1 dBFS",
        1,
    )

    assert process._parse_ebur128(stderr)[0] == (-21.8, -18.1)


def test_parse_ebur128_on_garbage_is_empty_not_a_guess():
    assert process._parse_ebur128("ffmpeg: no such file or directory") == {}
    assert process._parse_ebur128("") == {}


def test_plan_mix_matched_boosts_a_quiet_mic_up_to_the_gap():
    # Corpus clip 265 (Sam): mic 17 LU under the bed, inaudible at the fixed
    # 0.15 weight — the whole reason this feature exists.
    plan = process.plan_mix(
        process.LoudnessMeasure(-8.6, -0.0, -25.7, -3.2), 2, _settings()
    )

    assert plan.mode == "matched"
    assert plan.mic_weight == pytest.approx(2.26, abs=0.01)  # 10^((-8.6+25.7-10)/20)
    assert plan.gain_db == pytest.approx(-7.4, abs=0.01)  # target -16 vs a -8.6 bed
    assert plan.limit is True


def test_plan_mix_matched_attenuates_a_hot_mic_without_clamping():
    # Corpus clip 246 (Devon): mic 21 LU ABOVE the bed. 0.028 is well inside the
    # 0.02 floor, so the corpus never hits the clamp.
    plan = process.plan_mix(process.LoudnessMeasure(-22.2, -0.0, -1.1, -0.0), 2, _settings())

    assert plan.mode == "matched"
    assert plan.mic_weight == pytest.approx(0.0279, abs=0.0005)
    assert plan.mic_weight > process.MIC_WEIGHT_MIN

    mild = process.plan_mix(process.LoudnessMeasure(-14.6, -0.0, -9.6, -0.0), 2, _settings())
    assert mild.mic_weight == pytest.approx(0.178, abs=0.001)  # clip 270, the mild case
    assert mild.gain_db == pytest.approx(-1.4, abs=0.01)


def test_plan_mix_sparse_speech_interpolates_geometrically_not_linearly():
    # Corpus clip 243: mic -42.5 LUFS is brief speech the gate mostly discards.
    # It must land BETWEEN the fallback weight and the fully-matched one, so a
    # clip near the edge can't swing ~20 dB on which side it falls.
    plan = process.plan_mix(process.LoudnessMeasure(-22.5, -1.0, -42.5, -7.0), 2, _settings())

    matched = 10 ** ((-22.5 + 42.5 - 10) / 20)
    assert plan.mode == "matched_partial"
    assert 0.15 < plan.mic_weight < matched
    # GEOMETRIC (linear in dB), not a linear-amplitude lerp: a quarter of the way
    # up the band is a quarter of the way up in dB. The lerp would put this clip
    # at ~0.90 — near unity, +10.7 dB per LU at the bottom edge.
    assert plan.mic_weight == pytest.approx(0.15 * (matched / 0.15) ** 0.25, abs=0.001)
    assert plan.mic_weight < 0.15 + (matched - 0.15) * 0.25

    # Monotone in dB: at the band's midpoint the weight is the geometric mean of
    # the fallback weight and THAT clip's fully-matched weight — w_m is computed
    # from the clip's own mic_i, so the interpolation endpoint moves with it.
    middle = process.plan_mix(
        process.LoudnessMeasure(-22.5, -1.0, -40.0, -7.0), 2, _settings()
    )
    matched_middle = 10 ** ((-22.5 + 40.0 - 10) / 20)
    assert middle.mic_weight == pytest.approx((0.15 * matched_middle) ** 0.5, abs=0.001)
    assert plan.mic_weight < middle.mic_weight < matched


def test_the_shipped_gap_of_zero_lands_the_mic_on_the_target():
    # What GAP actually means: mic contribution = mic_i + 20log10(w) = game_i at
    # gap 0, and the gain then moves that onto the target. So the voice ends up at
    # `target - gap` in absolute terms, whatever the bed was doing — this is the
    # property listening selected on 2026-09-02, and it is why 0 is dialogue
    # normalization rather than "no separation from the game".
    settings = _settings(rendition_mic_gap_lu=Settings().rendition_mic_gap_lu)
    assert settings.rendition_mic_gap_lu == 0.0  # the shipped default

    for game_i, mic_i in ((-8.6, -25.7), (-22.2, -1.1), (-14.6, -9.6)):
        plan = process.plan_mix(
            process.LoudnessMeasure(game_i, -1.0, mic_i, -3.0), 2, settings
        )
        landed = mic_i + 20 * math.log10(plan.mic_weight) + plan.gain_db
        assert landed == pytest.approx(settings.rendition_target_lufs, abs=0.1)


def test_the_weight_cap_no_longer_clamps_the_quietest_corpus_mic():
    # Clip 265 at gap 0 wants 7.16; the old 4.0 cap cut it to 4.0 and left Sam
    # 5.1 dB short of the match — under-correcting the case the feature exists for.
    plan = process.plan_mix(
        process.LoudnessMeasure(-8.6, -0.0, -25.7, -3.2), 2, _settings(rendition_mic_gap_lu=0.0)
    )

    assert plan.mic_weight == pytest.approx(7.16, abs=0.01)
    assert plan.mic_weight < process.MIC_WEIGHT_MAX


def test_the_target_anchor_closes_the_silent_game_cliff():
    # Before the anchor fix, 0.2 LU of measurement moved the voice 28 dB: at
    # game_i -59.9 the weight clamped to MIC_WEIGHT_MIN and the gain to +15,
    # landing the voice at -43.98, while -60.1 took the game_silent branch and
    # landed it at -16.00. Both sides now land on the anchor (cross-validated
    # 2026-09-08; the remaining silent/game_silent edge is tracked as H6).
    s = _settings(rendition_mic_gap_lu=0.0)
    landed = []
    for game_i in (-59.9, -60.1):
        plan = process.plan_mix(process.LoudnessMeasure(game_i, -1.0, -25.0, -3.0), 2, s)
        landed.append(-25.0 + 20 * math.log10(plan.mic_weight) + plan.gain_db)

    assert landed[0] == pytest.approx(-16.0, abs=0.1)
    assert landed[1] == pytest.approx(-16.0, abs=0.1)
    assert abs(landed[0] - landed[1]) < 0.2  # no audible step across the boundary


def test_the_target_anchor_stops_a_clamped_gain_dragging_the_voice_down():
    # Bed -40 with a mic at -20: both have headroom, but the gain clamps at +15
    # and the OLD bed-relative weight then left the voice 9 LU under target,
    # because it chased the bed rather than the target.
    plan = process.plan_mix(
        process.LoudnessMeasure(-40.0, -1.0, -20.0, -3.0), 2, _settings(rendition_mic_gap_lu=0.0)
    )

    assert plan.gain_clamped is True
    assert -20.0 + 20 * math.log10(plan.mic_weight) + plan.gain_db == pytest.approx(-16.0, abs=0.1)


def test_the_target_anchor_leaves_every_corpus_weight_unchanged():
    # The fix is only safe to ship because it is a no-op wherever the gain is not
    # clamped: target - gain_db == game_i there, so the arithmetic is identical.
    s = _settings(rendition_mic_gap_lu=0.0)
    for game_i, mic_i, expected in ((-8.6, -25.7, 7.1614), (-22.2, -1.1, 0.0881),
                                    (-14.6, -9.6, 0.5623)):
        plan = process.plan_mix(process.LoudnessMeasure(game_i, -1.0, mic_i, -3.0), 2, s)
        assert plan.mic_weight == pytest.approx(expected, abs=0.0002)
        assert plan.gain_clamped is False and plan.weight_clamped is False


def test_a_clamped_weight_is_recorded_rather_than_silently_under_correcting():
    # mode stays "matched" when the cap bites, so the flag is the only way to
    # tell a real match from a clip that quietly fell short.
    plan = process.plan_mix(
        process.LoudnessMeasure(-8.0, -1.0, -35.0, -20.0), 2, _settings(rendition_mic_gap_lu=0.0)
    )

    assert plan.mode == "matched"
    assert plan.weight_clamped is True
    assert plan.as_json()["weight_clamped"] is True


def test_the_record_distinguishes_the_limiter_ceiling_and_the_gap():
    # A -3 and a -4 encode serialized identically under version 1, and the gap in
    # force was unrecoverable from the record at all.
    record = process.plan_mix(
        process.LoudnessMeasure(-8.6, -1.0, -25.7, -3.0), 2, _settings(rendition_mic_gap_lu=0.0)
    ).as_json()

    assert record["limit_db"] == process.LIMIT_DB
    assert record["gap_lu"] == 0.0
    assert process.plan_mix(None, -1, _settings()).as_json()["limit_db"] is None


def _converging_measures(*values):
    """Stub `_measure_chain` returning each value in turn."""
    seq = list(values)
    return lambda src, chain, **_: seq.pop(0) if seq else values[-1]


def test_convergence_stops_inside_tolerance_without_chasing_the_target(monkeypatch):
    # +-1 LU is EBU R 128's own tolerance; chasing -16.00 exactly just drives
    # further into a limiter that is already doing 0.5-1.2 LU of work.
    monkeypatch.setattr(process, "_measure_chain", _converging_measures(-16.4))
    plan = process.plan_mix(
        process.LoudnessMeasure(-22.2, -1.0, -1.1, -0.0), 2, _settings(rendition_mic_gap_lu=0.0)
    )

    out = process._converge_gain(DUMMY, 2, plan)

    assert out.passes == 1
    assert out.gain_db == plan.gain_db  # inside tolerance: nothing to correct
    assert out.measured_i == -16.4


def test_convergence_corrects_a_real_miss_and_records_what_it_measured(monkeypatch):
    monkeypatch.setattr(process, "_measure_chain", _converging_measures(-18.5, -16.2))
    plan = process.plan_mix(
        process.LoudnessMeasure(-22.2, -1.0, -1.1, -0.0), 2, _settings(rendition_mic_gap_lu=0.0)
    )
    before = plan.gain_db

    out = process._converge_gain(DUMMY, 2, plan)

    assert out.gain_db == pytest.approx(before + 2.5, abs=0.01)  # -18.5 -> +2.5 dB
    assert out.passes == 2
    assert out.measured_i == -16.2


def test_convergence_is_capped_when_the_mix_never_reaches_target(monkeypatch):
    # A chain that stays 2 LU low however much gain it is given must not loop
    # forever; every pass is a real ffmpeg run.
    plan = process.plan_mix(
        process.LoudnessMeasure(-22.2, -1.0, -1.1, -0.0), 2, _settings(rendition_mic_gap_lu=0.0)
    )
    monkeypatch.setattr(process, "_measure_chain", lambda src, chain, **_: -18.0)

    assert process._converge_gain(DUMMY, 2, plan).passes == process._CONVERGE_MAX_PASSES


def test_convergence_stops_early_once_the_gain_is_pinned_at_a_bound(monkeypatch):
    # Chasing a target the gain clamp cannot reach would burn the remaining
    # passes re-measuring an identical chain.
    plan = process.plan_mix(
        process.LoudnessMeasure(-22.2, -1.0, -1.1, -0.0), 2, _settings(rendition_mic_gap_lu=0.0)
    )
    monkeypatch.setattr(process, "_measure_chain", lambda src, chain, **_: -25.0)

    out = process._converge_gain(DUMMY, 2, plan)

    assert out.gain_db == process.GAIN_MAX_DB
    assert out.gain_clamped is True
    assert out.passes < process._CONVERGE_MAX_PASSES


def test_convergence_degrades_to_the_estimate_when_measurement_fails(monkeypatch):
    plan = process.plan_mix(
        process.LoudnessMeasure(-22.2, -1.0, -1.1, -0.0), 2, _settings(rendition_mic_gap_lu=0.0)
    )
    monkeypatch.setattr(process, "_measure_chain", lambda src, chain, **_: None)

    degraded = process._converge_gain(DUMMY, 2, plan)

    assert degraded.gain_db == plan.gain_db  # the estimate survives a failed measure
    assert degraded.measured_i is None


def test_the_limiter_oversamples_around_the_source_rate():
    # alimiter bounds SAMPLE peak; ffmpeg 8.x has no true-peak mode. Running it at
    # 4x and back makes the ceiling mean true peak, and it must return to the
    # SOURCE rate — hardcoding 48k would silently resample a 44.1k capture.
    at_48k = process._limiter_filter(-3.0, 48000)
    assert at_48k.startswith("aresample=192000,") and at_48k.endswith(",aresample=48000")

    at_44k = process._limiter_filter(-3.0, 44100)
    assert at_44k.startswith("aresample=176400,") and at_44k.endswith(",aresample=44100")


def test_peak_convergence_accepts_an_encode_already_under_the_bound(monkeypatch):
    monkeypatch.setattr(process, "_encoded_true_peak", lambda src, chain, **_: -2.4)
    plan = _plan(gain_db=6.5, limit=True)

    out = process._converge_peak(DUMMY, 2, plan)

    assert out.limit_db == plan.limit_db  # nothing to correct
    assert out.encoded_tp == -2.4
    assert out.peak_passes == 1


def test_peak_convergence_lowers_the_ceiling_by_the_excess_plus_a_guard(monkeypatch):
    # No fixed ceiling can bound the encoded peak — AAC adds an erratic +1.6 to
    # +3.7 dB — so the loop corrects against what the encoder actually produced.
    seen = iter([-0.4, -1.8])
    monkeypatch.setattr(process, "_encoded_true_peak", lambda src, chain, **_: next(seen))
    plan = _plan(gain_db=6.5, limit=True)
    start = plan.limit_db

    out = process._converge_peak(DUMMY, 2, plan)

    excess = -0.4 - process._PEAK_CEILING_DBTP
    assert out.limit_db == pytest.approx(start - excess - process._PEAK_GUARD_DB, abs=0.01)
    assert out.encoded_tp == -1.8
    assert out.peak_passes == 2


def test_peak_convergence_is_capped_so_a_clip_cannot_loop_forever(monkeypatch):
    # Every pass is a real encode; a clip the encoder keeps pushing over must not
    # spend unbounded time on it.
    monkeypatch.setattr(process, "_encoded_true_peak", lambda src, chain, **_: 0.5)

    out = process._converge_peak(DUMMY, 2, _plan(gain_db=6.5, limit=True))

    assert out.peak_passes == process._PEAK_MAX_PASSES
    assert out.limit_db < process.LIMIT_DB  # it did keep lowering


def test_peak_convergence_degrades_when_the_probe_encode_fails(monkeypatch):
    monkeypatch.setattr(process, "_encoded_true_peak", lambda src, chain, **_: None)
    plan = _plan(gain_db=6.5, limit=True)

    out = process._converge_peak(DUMMY, 2, plan)

    assert out.limit_db == plan.limit_db  # the starting ceiling still ships
    assert out.encoded_tp is None


def test_peak_convergence_skips_a_plan_with_no_limiter(monkeypatch):
    def explode(src, chain, **_):
        raise AssertionError("must not probe-encode a plan that applies no limiter")
    monkeypatch.setattr(process, "_encoded_true_peak", explode)

    out = process._converge_peak(DUMMY, 2, _plan(gain_db=0.0, limit=False))

    assert out.peak_passes == 0


def test_loudness_recovery_takes_the_louder_mix_only_when_it_verifies(monkeypatch):
    # A lowered ceiling can cost several LU. Re-deriving the gain wins it back,
    # but the encoded peak is not monotonic in gain, so the louder plan must be
    # re-measured rather than assumed safe.
    verified = _plan(gain_db=5.2, limit=True, encoded_tp=-2.2, peak_passes=2)
    monkeypatch.setattr(process, "_converge_gain",
                        lambda src, n, plan, **_: replace(plan, gain_db=7.0))
    monkeypatch.setattr(process, "_encoded_true_peak", lambda src, chain, **_: -2.7)

    out = process._recover_loudness(DUMMY, 2, verified)

    assert out.gain_db == 7.0
    assert out.encoded_tp == -2.7


def test_loudness_recovery_keeps_the_verified_mix_when_the_louder_one_breaches(monkeypatch):
    verified = _plan(gain_db=5.2, limit=True, encoded_tp=-2.2, peak_passes=2)
    monkeypatch.setattr(process, "_converge_gain",
                        lambda src, n, plan, **_: replace(plan, gain_db=7.0))
    monkeypatch.setattr(process, "_encoded_true_peak", lambda src, chain, **_: -0.3)

    out = process._recover_loudness(DUMMY, 2, verified)

    assert out.gain_db == 5.2  # the safe, already-measured plan ships
    assert out.encoded_tp == -2.2


def test_loudness_recovery_does_nothing_without_a_verified_baseline(monkeypatch):
    def explode(src, chain, **_):
        raise AssertionError("must not probe without a verified plan to fall back to")
    monkeypatch.setattr(process, "_encoded_true_peak", explode)

    out = process._recover_loudness(DUMMY, 2, _plan(gain_db=5.2, limit=True))

    assert out.encoded_tp is None


def test_probe_sample_rate_falls_back_rather_than_raising(monkeypatch):
    monkeypatch.setattr(process, "_probe_one", lambda path, entry, stream="v:0", **_: "")
    assert process._probe_sample_rate(DUMMY) == 48000
    monkeypatch.setattr(process, "_probe_one", lambda path, entry, stream="v:0", **_: "not-a-number")
    assert process._probe_sample_rate(DUMMY) == 48000
    monkeypatch.setattr(process, "_probe_one", lambda path, entry, stream="v:0", **_: "44100")
    assert process._probe_sample_rate(DUMMY) == 44100


@needs_ffmpeg
def test_probe_sample_rate_reads_the_audio_stream(tmp_path):
    # A 44.1 kHz capture must not be read as 48 kHz: the limiter returns to this rate.
    clip = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=1",
                    "-f", "lavfi", "-i", "sine=f=440:r=44100:d=1", "-c:v", "libx264",
                    "-c:a", "aac", "-shortest", str(clip)], check=True)
    assert process._probe_sample_rate(clip) == 44100


def test_probe_audio_streams_returns_the_sentinel_when_ffprobe_hangs(monkeypatch):
    # The docstring promises -1 on failure; a raise would fail the clip and a hang
    # would hold the single worker thread forever.
    def hang(*a, **kw):
        raise subprocess.TimeoutExpired(cmd="ffprobe", timeout=30)
    monkeypatch.setattr(process.subprocess, "run", hang)
    assert process._probe_audio_streams(DUMMY) == -1

    def missing(*a, **kw):
        raise OSError("No such file or directory: 'ffprobe'")
    monkeypatch.setattr(process.subprocess, "run", missing)
    assert process._probe_audio_streams(DUMMY) == -1


def test_plan_mix_leaves_a_noise_only_mic_at_the_fallback_weight():
    plan = process.plan_mix(process.LoudnessMeasure(-14.0, -1.0, -50.0, -30.0), 2, _settings())

    assert plan.mode == "mic_quiet"
    assert plan.mic_weight == 0.15  # never amplify a room-noise floor
    assert plan.gain_db == pytest.approx(-2.0, abs=0.01)  # still normalized to the bed


def test_plan_mix_silent_game_lands_the_mic_on_the_anchor_like_every_other_mode():
    # Corpus clips 58/257: no game audio at all, speech on the mic.
    plan = process.plan_mix(process.LoudnessMeasure(-70.0, None, -16.7, -1.0), 2, _settings())

    assert plan.mode == "game_silent"
    # The weight comes from the same anchor as every other mode now. It is unity
    # only at gap 0; `_settings()` pins gap 10, so the voice sits 10 LU under the
    # target and the weight is 0.3162. The old hardcoded 1.0 ignored the gap knob
    # entirely, so `game_silent` silently opted out of the one control tuned by ear.
    assert plan.mic_weight == pytest.approx(0.3162, abs=0.0001)
    landed = -16.7 + 20 * math.log10(plan.mic_weight) + plan.gain_db
    assert landed == pytest.approx(-16.0 - 10.0, abs=0.05)
    assert plan.gain_db == pytest.approx(0.7, abs=0.01)  # reference is the mic, not the bed


def test_plan_mix_both_silent_applies_no_gain():
    plan = process.plan_mix(process.LoudnessMeasure(-70.0, None, -70.0, None), 2, _settings())

    assert plan.mode == "silent"
    assert plan.gain_db == 0.0


def test_plan_mix_single_track_normalizes_and_clamps_an_extreme_gain():
    # A bizhawk capture at -36 LUFS would ask for +20 dB and lift its noise with
    # it; GAIN_MAX_DB is the only clamp any corpus clip reaches.
    plan = process.plan_mix(process.LoudnessMeasure(-36.0, -12.0), 1, _settings())

    assert plan.mode == "single"
    assert plan.gain_db == process.GAIN_MAX_DB
    assert plan.limit is True


def test_plan_mix_single_track_silent_source_gets_no_gain():
    # Some builds read -70 on sub-400ms clips — don't push a silent track up 15 dB.
    plan = process.plan_mix(process.LoudnessMeasure(-70.0, None), 1, _settings())

    assert plan.mode == "single"
    assert plan.gain_db == 0.0


def test_plan_mix_without_normalization_still_matches_and_limits():
    plan = process.plan_mix(
        process.LoudnessMeasure(-8.6, -0.0, -25.7, -3.2), 2,
        _settings(rendition_normalize=False),
    )

    assert plan.mic_weight == pytest.approx(2.26, abs=0.01)
    assert plan.gain_db == 0.0
    assert plan.limit is True  # the mic boost alone can push peaks over 0
    assert plan.target_lufs is None


def test_plan_mix_degrades_to_the_fixed_weight_when_measurement_fails():
    plan = process.plan_mix(None, 2, _settings())

    assert plan.mode == "fallback"
    assert plan.mic_weight == 0.15
    assert plan.gain_db == 0.0
    # The LIMITER stays on. A failed measurement is exactly when an unbounded peak
    # is most likely, and several corpus beds already sit at 0.0 dBTP, so dropping
    # the limiter here would clip precisely when the analysis broke.
    assert plan.limit is True


def test_plan_mix_skips_the_limiter_only_when_the_probe_itself_failed():
    # n < 0 means we do not know a stream exists; `_audio_args` maps it optionally
    # as `0:a:0?`, so there may be nothing to attach a filter to.
    plan = process.plan_mix(None, -1, _settings())

    assert plan.mode == "fallback"
    assert plan.limit is False


def test_plan_mix_records_a_non_null_json_for_every_mode():
    # The backfill's `audio_mix_json IS NULL` predicate is only idempotent if
    # even the degraded modes serialize.
    for plan in (
        process.plan_mix(None, -1, _settings()),
        process.plan_mix(None, 0, _settings()),
        process.plan_mix(process.LoudnessMeasure(-8.6, -0.0, -25.7, -3.2), 2, _settings()),
    ):
        record = plan.as_json()
        assert record["version"] == 2
        assert set(record) == {
            "version", "mode", "game_i", "game_tp", "mic_i", "mic_tp",
            "mic_weight", "gain_db", "target_lufs", "gap_lu", "limit_db",
            "weight_clamped", "gain_clamped", "measured_i", "passes",
            "sample_rate", "encoded_tp", "peak_passes",
        }
    assert process.plan_mix(None, 0, _settings()).as_json()["mode"] == "no_audio"


def test_measure_loudness_returns_none_on_a_nonzero_exit(monkeypatch):
    monkeypatch.setattr(
        process.subprocess, "run",
        lambda *a, **k: MagicMock(returncode=1, stderr="Invalid data found"),
    )

    assert process._measure_loudness(DUMMY, 2) is None


def test_measure_loudness_returns_none_when_a_track_block_is_missing(monkeypatch):
    # One block parsed for a two-track source means the graph or the source is
    # not what we think — degrade rather than plan off half a measurement.
    one_block = EBUR128_STDERR.split("[Parsed_ebur128_1")[0]
    monkeypatch.setattr(
        process.subprocess, "run",
        lambda *a, **k: MagicMock(returncode=0, stderr=one_block),
    )

    assert process._measure_loudness(DUMMY, 2) is None
    assert process._measure_loudness(DUMMY, 1) == process.LoudnessMeasure(-21.8, -18.1)


def test_measure_loudness_survives_a_hung_or_missing_ffmpeg(monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired(["ffmpeg"], 120)

    monkeypatch.setattr(process.subprocess, "run", boom)
    assert process._measure_loudness(DUMMY, 2) is None

    monkeypatch.setattr(process.subprocess, "run", MagicMock(side_effect=OSError("no ffmpeg")))
    assert process._measure_loudness(DUMMY, 2) is None


def test_measure_loudness_builds_a_single_track_graph_that_never_names_a1(monkeypatch):
    # A literal [0:a:1] on a single-track source hard-fails ("matches no streams").
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        return MagicMock(returncode=0, stderr=EBUR128_STDERR)

    monkeypatch.setattr(process.subprocess, "run", fake_run)
    process._measure_loudness(DUMMY, 1)

    graph = captured["cmd"][captured["cmd"].index("-filter_complex") + 1]
    assert "[0:a:1]" not in graph
    assert graph.count("ebur128") == 1
    assert captured["cmd"].count("-map") == 1


def test_audio_args_applies_the_gain_and_limiter_to_the_mix_only():
    plan = _plan(mic_weight=2.2646, gain_db=-7.4, limit=True)
    pre_map, maps, _ = process._audio_args(2, plan)

    chain = pre_map[1]
    assert "amix=inputs=2" in chain and "weights=1 2.2646" in chain
    assert "volume=-7.4dB" in chain
    # The limiter ceiling is DERIVED from LIMIT_DB — pinning the literal here
    # would let the constant drift away from the filter it is supposed to set.
    # The limiter is oversampled so its ceiling bounds TRUE peak, not sample peak.
    assert f"aresample={48000 * 4}," in chain and ",aresample=48000" in chain
    assert f"alimiter=limit={10 ** (process.LIMIT_DB / 20):.4f}" in chain
    # level=false is load-bearing: alimiter's default auto-level undoes the gain.
    assert "level=false" in chain and "latency=true" in chain
    # The raw separates stay untouched — only [mixed] runs through the chain.
    assert maps == ["-map", "[mixed]", "-map", "0:a:0", "-map", "0:a:1"]
    assert chain.endswith("[mixed]")


def test_audio_args_single_track_gets_its_own_normalized_chain():
    pre_map, maps, codecs = process._audio_args(1, _plan(gain_db=3.0, limit=True))

    assert pre_map[0] == "-filter_complex"
    limiter = process._limiter_filter(process.LIMIT_DB, 48000)
    assert pre_map[1] == f"[0:a:0]volume=3.0dB,{limiter}[norm]"
    # level=false is load-bearing: the default auto-levels and would undo the gain.
    assert "level=false" in limiter and "latency=true" in limiter
    assert maps == ["-map", "[norm]"]
    assert "-c:a" in codecs and "aac" in codecs


def test_audio_args_fallback_mode_emits_no_loudness_filters():
    fallback = MixPlan("fallback", 0.15, 0.0, limit=False, target_lufs=-16.0)

    mixed_pre_map, _, _ = process._audio_args(2, fallback)
    assert "volume=" not in mixed_pre_map[1] and "alimiter" not in mixed_pre_map[1]

    assert process._audio_args(1, fallback) == ([], ["-map", "0:a:0"],
                                                ["-c:a", "aac", "-b:a", "128k", "-ac", "2"])


def test_probe_audio_streams_returns_negative_on_probe_failure(monkeypatch):
    monkeypatch.setattr(
        process.subprocess, "run",
        lambda *a, **k: MagicMock(returncode=1, stdout=""),
    )

    assert process._probe_audio_streams(DUMMY) == -1


def test_probe_audio_streams_counts_lines_on_success(monkeypatch):
    monkeypatch.setattr(
        process.subprocess, "run",
        lambda *a, **k: MagicMock(returncode=0, stdout="1\n2\n"),
    )

    assert process._probe_audio_streams(DUMMY) == 2


# --- hardware encoder selection -------------------------------------------------

def _force_platform(monkeypatch, name: str) -> None:
    """Pin platform.system() so selection tests exercise a known HW chain
    (Linux/Windows => NVENC->QSV, Darwin => VideoToolbox) regardless of the
    machine the suite runs on."""
    monkeypatch.setattr(process.platform, "system", lambda: name)


def test_hardware_disabled_selects_libx264_without_probing(monkeypatch):
    nvenc_probe = MagicMock(return_value=True)
    qsv_probe = MagicMock(return_value=True)
    vt_probe = MagicMock(return_value=True)
    monkeypatch.setattr(process, "_nvenc_usable", nvenc_probe)
    monkeypatch.setattr(process, "_qsv_usable", qsv_probe)
    monkeypatch.setattr(process, "_videotoolbox_usable", vt_probe)

    assert process._select_encoder(use_hardware=False) == "libx264"
    nvenc_probe.assert_not_called()
    qsv_probe.assert_not_called()
    vt_probe.assert_not_called()


def test_qsv_selected_when_nvenc_is_unusable(monkeypatch):
    _force_platform(monkeypatch, "Linux")
    monkeypatch.setattr(process, "_nvenc_usable", lambda: False)
    monkeypatch.setattr(process, "_qsv_usable", lambda: True)

    assert process._select_encoder(use_hardware=True) == "qsv"


def test_probe_failure_on_both_falls_back_to_libx264(monkeypatch):
    _force_platform(monkeypatch, "Linux")
    monkeypatch.setattr(process, "_nvenc_usable", lambda: False)
    monkeypatch.setattr(process, "_qsv_usable", lambda: False)

    assert process._select_encoder(use_hardware=True) == "libx264"


def test_nvenc_beats_qsv_and_short_circuits_the_qsv_probe(monkeypatch):
    _force_platform(monkeypatch, "Linux")
    qsv_probe = MagicMock(return_value=True)
    monkeypatch.setattr(process, "_nvenc_usable", lambda: True)
    monkeypatch.setattr(process, "_qsv_usable", qsv_probe)

    assert process._select_encoder(use_hardware=True) == "nvenc"
    qsv_probe.assert_not_called()  # NVENC already won; no need to probe QSV


def test_videotoolbox_selected_on_macos(monkeypatch):
    _force_platform(monkeypatch, "Darwin")
    monkeypatch.setattr(process, "_videotoolbox_usable", lambda: True)

    assert process._select_encoder(use_hardware=True) == "videotoolbox"


def test_macos_never_probes_nvenc_or_qsv(monkeypatch):
    _force_platform(monkeypatch, "Darwin")
    nvenc_probe = MagicMock(return_value=True)
    qsv_probe = MagicMock(return_value=True)
    monkeypatch.setattr(process, "_nvenc_usable", nvenc_probe)
    monkeypatch.setattr(process, "_qsv_usable", qsv_probe)
    monkeypatch.setattr(process, "_videotoolbox_usable", lambda: False)

    # No VideoToolbox (e.g. Intel Mac) -> libx264, and the Linux-only encoders
    # are never probed on macOS.
    assert process._select_encoder(use_hardware=True) == "libx264"
    nvenc_probe.assert_not_called()
    qsv_probe.assert_not_called()


def test_linux_never_probes_videotoolbox(monkeypatch):
    _force_platform(monkeypatch, "Linux")
    vt_probe = MagicMock(return_value=True)
    monkeypatch.setattr(process, "_nvenc_usable", lambda: False)
    monkeypatch.setattr(process, "_qsv_usable", lambda: False)
    monkeypatch.setattr(process, "_videotoolbox_usable", vt_probe)

    assert process._select_encoder(use_hardware=True) == "libx264"
    vt_probe.assert_not_called()  # the server has no VideoToolbox; don't waste a probe on it


# --- real-job encode fallback (mocked — no ffmpeg involved) --------------------

def test_real_encode_failure_falls_back_to_libx264_and_still_produces_a_rendition(
    monkeypatch, tmp_path
):
    part = tmp_path / "7.mp4.part"
    calls = []

    def fake_run_ffmpeg_encode(
        src, out_part, w, h, encoder, n_audio, plan, timeout_s=None, **_
    ):
        calls.append(encoder)
        if encoder == "qsv":
            raise subprocess.CalledProcessError(1, ["ffmpeg"], stderr="qsv session init failed")
        out_part.write_bytes(b"fake mp4 bytes")  # stands in for a real libx264 encode
        return False

    monkeypatch.setattr(process, "_run_ffmpeg_encode", fake_run_ffmpeg_encode)
    monkeypatch.setattr(process, "_plan_audio", lambda src, **_: (2, _plan()))

    tonemapped, plan, used = process._encode_with_fallback(DUMMY, part, 1280, 720, "qsv", 45.0)

    assert calls == ["qsv", "libx264"]
    assert used == "libx264"
    assert tonemapped is False
    # The plan cascades out for the caller to record on the clip.
    assert plan.mic_weight == 0.15
    assert part.read_bytes() == b"fake mp4 bytes"  # libx264 fallback actually produced output


def test_encode_raises_when_the_libx264_fallback_also_fails(monkeypatch, tmp_path):
    part = tmp_path / "7.mp4.part"

    def always_fail(src, out_part, w, h, encoder, n_audio, plan, timeout_s=None, **_):
        raise subprocess.CalledProcessError(1, ["ffmpeg"], stderr=f"{encoder} boom")

    monkeypatch.setattr(process, "_run_ffmpeg_encode", always_fail)
    monkeypatch.setattr(process, "_plan_audio", lambda src, **_: (2, _plan()))

    with pytest.raises(RuntimeError, match="ffmpeg encode failed"):
        process._encode_with_fallback(DUMMY, part, 1280, 720, "qsv", 45.0)


def test_libx264_selection_makes_only_one_attempt_no_hardware_to_fall_back_from(
    monkeypatch, tmp_path
):
    part = tmp_path / "7.mp4.part"
    calls = []

    def fake(src, out_part, w, h, encoder, n_audio, plan, timeout_s=None, **_):
        calls.append(encoder)
        raise subprocess.CalledProcessError(1, ["ffmpeg"], stderr="boom")

    monkeypatch.setattr(process, "_run_ffmpeg_encode", fake)
    monkeypatch.setattr(process, "_plan_audio", lambda src, **_: (2, _plan()))

    with pytest.raises(RuntimeError):
        process._encode_with_fallback(DUMMY, part, 1280, 720, "libx264", 45.0)

    assert calls == ["libx264"]


def test_leftover_part_from_a_failed_hardware_attempt_is_cleared_before_libx264_runs(
    monkeypatch, tmp_path
):
    part = tmp_path / "7.mp4.part"
    part.write_bytes(b"stale bytes from a half-finished qsv attempt")  # ffmpeg can leave this on failure

    def fake_run_ffmpeg_encode(
        src, out_part, w, h, encoder, n_audio, plan, timeout_s=None, **_
    ):
        if encoder == "qsv":
            raise subprocess.CalledProcessError(1, ["ffmpeg"], stderr="qsv failed mid-encode")
        out_part.write_bytes(b"real libx264 bytes")
        return False

    monkeypatch.setattr(process, "_run_ffmpeg_encode", fake_run_ffmpeg_encode)
    monkeypatch.setattr(process, "_plan_audio", lambda src, **_: (2, _plan()))

    process._encode_with_fallback(DUMMY, part, 1280, 720, "qsv", 45.0)

    # Exactly the libx264 output — no trace of the stale qsv leftover survives.
    assert part.read_bytes() == b"real libx264 bytes"


# --- probe / real-encode command shape (argv capture) ---------------------------

def test_qsv_probe_command_includes_the_hw_device_init_and_encoder(
    monkeypatch, _clear_hw_probe_cache
):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if "-encoders" in cmd:
            return MagicMock(returncode=0, stdout="... h264_qsv ...")
        return MagicMock(returncode=0, stderr="")

    monkeypatch.setattr(process.subprocess, "run", fake_run)

    assert process._qsv_usable() is True

    probe_cmd = calls[-1]
    assert "-init_hw_device" in probe_cmd
    assert probe_cmd[probe_cmd.index("-init_hw_device") + 1] == "qsv=hw"
    assert "-c:v" in probe_cmd and "h264_qsv" in probe_cmd


def _probe_run(encoder: str, *, returncode: int = 0, stderr: str = "", calls=None):
    """A fake `subprocess.run` that lists `encoder` and answers its probe encode."""

    def fake_run(cmd, **kwargs):
        if calls is not None:
            calls.append((cmd, kwargs))
        if "-encoders" in cmd:
            return MagicMock(returncode=0, stdout=f"... {encoder} ...")
        return MagicMock(returncode=returncode, stderr=stderr)

    return fake_run


@pytest.mark.parametrize(
    "probe, encoder",
    [
        (process._nvenc_usable, "h264_nvenc"),
        (process._qsv_usable, "h264_qsv"),
        (process._videotoolbox_usable, "h264_videotoolbox"),
    ],
)
def test_a_probe_that_exits_0_but_warns_is_not_usable(
    monkeypatch, _clear_hw_probe_cache, probe, encoder
):
    # the server's UHD 730 prints this for `-global_quality`, encodes on another mode and
    # exits 0; an rc-only probe would pass a mode that ignores its settings.
    warning = f"[{encoder} @ 0x5f] Selected ratecontrol mode is unsupported"
    monkeypatch.setattr(process.subprocess, "run", _probe_run(encoder, stderr=warning))

    assert probe() is False


@pytest.mark.parametrize(
    "probe, encoder",
    [
        (process._nvenc_usable, "h264_nvenc"),
        (process._qsv_usable, "h264_qsv"),
        (process._videotoolbox_usable, "h264_videotoolbox"),
    ],
)
def test_a_probe_that_exits_0_with_empty_stderr_is_usable(
    monkeypatch, _clear_hw_probe_cache, probe, encoder
):
    monkeypatch.setattr(process.subprocess, "run", _probe_run(encoder, stderr=""))

    assert probe() is True


def test_a_probe_that_exits_nonzero_is_not_usable(monkeypatch, _clear_hw_probe_cache):
    monkeypatch.setattr(process.subprocess, "run", _probe_run("h264_qsv", returncode=1))

    assert process._qsv_usable() is False


def test_qsv_probe_quiets_libva_and_bounds_every_call(monkeypatch, _clear_hw_probe_cache):
    # Without LIBVA_MESSAGING_LEVEL=1 libva prints eight `libva info:` lines on every
    # device init, and the empty-stderr rule would push prod onto libx264.
    monkeypatch.setenv("SQUADCAM_PROBE_TEST_MARKER", "kept")
    calls = []
    monkeypatch.setattr(process.subprocess, "run", _probe_run("h264_qsv", calls=calls))

    assert process._qsv_usable() is True

    probe_cmd, probe_kwargs = calls[-1]
    assert probe_kwargs["env"]["LIBVA_MESSAGING_LEVEL"] == "1"
    assert probe_kwargs["env"]["SQUADCAM_PROBE_TEST_MARKER"] == "kept"  # merged, not replaced
    assert "-nostdin" in probe_cmd
    assert all(kwargs.get("timeout") for _, kwargs in calls)


def test_a_probe_that_hangs_is_not_usable(monkeypatch, _clear_hw_probe_cache):
    def fake_run(cmd, **kwargs):
        if "-encoders" in cmd:
            return MagicMock(returncode=0, stdout="... h264_qsv ...")
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(process.subprocess, "run", fake_run)

    assert process._qsv_usable() is False


def test_a_hung_hardware_encode_falls_back_to_libx264(monkeypatch, tmp_path):
    part = tmp_path / "7.mp4.part"
    timeouts = []

    def fake_run_ffmpeg_encode(
        src, out_part, w, h, encoder, n_audio, plan, timeout_s=0.0, **_
    ):
        timeouts.append(timeout_s)
        if encoder == "qsv":
            raise subprocess.TimeoutExpired(["ffmpeg"], timeout_s, stderr=b"stalled")
        out_part.write_bytes(b"fake mp4 bytes")
        return False

    monkeypatch.setattr(process, "_run_ffmpeg_encode", fake_run_ffmpeg_encode)
    monkeypatch.setattr(process, "_plan_audio", lambda src, **_: (2, _plan()))

    process._encode_with_fallback(DUMMY, part, 1280, 720, "qsv", 45.0)

    assert part.read_bytes() == b"fake mp4 bytes"
    # 45 s x 20 = 900 s, above the 600 s floor.
    assert timeouts == [900.0, 900.0]


def test_an_encode_that_times_out_on_both_encoders_says_it_timed_out(monkeypatch, tmp_path):
    # The tail of a killed encode is banner/progress text, so the stored error has to
    # name the timeout itself.
    def fake_run_ffmpeg_encode(
        src, out_part, w, h, encoder, n_audio, plan, timeout_s=0.0, **_
    ):
        raise subprocess.TimeoutExpired(["ffmpeg"], timeout_s, stderr=b"handler_name: SoundHandler")

    monkeypatch.setattr(process, "_run_ffmpeg_encode", fake_run_ffmpeg_encode)
    monkeypatch.setattr(process, "_plan_audio", lambda src, **_: (2, _plan()))

    with pytest.raises(RuntimeError, match=r"timed out after 600s; handler_name: SoundHandler"):
        process._encode_with_fallback(DUMMY, tmp_path / "7.mp4.part", 1280, 720, "qsv", 10.0)


def test_qsv_real_encode_command_feeds_nv12_and_keeps_audio_and_faststart(
    monkeypatch, tmp_path
):
    _stub_probe(monkeypatch, **{"stream=color_transfer": "bt709"})
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        return MagicMock(returncode=0)

    monkeypatch.setattr(process.subprocess, "run", fake_run)
    part = tmp_path / "1.mp4.part"

    process._run_ffmpeg_encode(DUMMY, part, 1280, 720, "qsv", 1, _plan(), timeout_s=600)

    cmd = captured["cmd"]
    vf_value = cmd[cmd.index("-vf") + 1]
    assert vf_value.endswith("format=nv12")  # no explicit hwupload in this graph
    assert "-c:v" in cmd and "h264_qsv" in cmd
    assert "-movflags" in cmd and "+faststart" in cmd
    assert "-c:a" in cmd and "aac" in cmd
    assert "-b:a" in cmd and f"{process.AUDIO_BITRATE_K}k" in cmd


def test_videotoolbox_probe_command_has_no_hwdevice_and_names_the_encoder(
    monkeypatch, _clear_hw_probe_cache
):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if "-encoders" in cmd:
            return MagicMock(returncode=0, stdout="... h264_videotoolbox ...")
        return MagicMock(returncode=0, stderr="")

    monkeypatch.setattr(process.subprocess, "run", fake_run)

    assert process._videotoolbox_usable() is True

    probe_cmd = calls[-1]
    # VideoToolbox uploads yuv420p itself — no -init_hw_device / nv12 dance.
    assert "-init_hw_device" not in probe_cmd
    assert "-c:v" in probe_cmd and "h264_videotoolbox" in probe_cmd


def test_videotoolbox_real_encode_feeds_yuv420p_and_no_hwdevice(monkeypatch, tmp_path):
    _stub_probe(monkeypatch, **{"stream=color_transfer": "bt709"})
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        return MagicMock(returncode=0)

    monkeypatch.setattr(process.subprocess, "run", fake_run)
    part = tmp_path / "1.mp4.part"

    process._run_ffmpeg_encode(DUMMY, part, 1280, 720, "videotoolbox", 1, _plan(), timeout_s=600)

    cmd = captured["cmd"]
    vf_value = cmd[cmd.index("-vf") + 1]
    assert vf_value.endswith("format=yuv420p")  # not nv12; VideoToolbox takes yuv420p
    assert "-init_hw_device" not in cmd
    assert "-c:v" in cmd and "h264_videotoolbox" in cmd
    assert "-movflags" in cmd and "+faststart" in cmd


def test_hw_probe_result_is_cached_so_a_second_clip_does_not_reprobe(
    monkeypatch, _clear_hw_probe_cache
):
    _force_platform(monkeypatch, "Linux")
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if "-encoders" in cmd:
            return MagicMock(returncode=0, stdout="... h264_nvenc ...")
        return MagicMock(returncode=0, stderr="")

    monkeypatch.setattr(process.subprocess, "run", fake_run)

    first_clip = process._select_encoder(use_hardware=True)
    second_clip = process._select_encoder(use_hardware=True)

    assert first_clip == second_clip == "nvenc"
    # NVENC probe is 2 subprocess.run calls ("-encoders" listing + throwaway
    # encode); a second clip in the same process must not add any more.
    assert len(calls) == 2


# --- cut_thumbnail (R1b) ------------------------------------------------------

def test_cut_thumbnail_baseline_builds_decimate_then_thumbnail(monkeypatch, tmp_path):
    captured = {}

    def fake_run(cmd, timeout):
        captured["cmd"] = cmd
        captured["timeout"] = timeout
        Path(cmd[-1]).write_bytes(b"jpg")  # stand in for the produced .part

    monkeypatch.setattr(process, "_run_thumb_ffmpeg", fake_run)
    dest = tmp_path / "t.jpg"

    process.cut_thumbnail(Path("/x/rend.mp4"), dest, duration=20.0)

    cmd = captured["cmd"]
    vf = cmd[cmd.index("-vf") + 1]
    assert vf.startswith("fps=") and f"thumbnail=n={process._THUMB_BASELINE_FRAMES}" in vf
    assert "-ss" not in cmd  # baseline is a whole-clip filter, not a seek
    assert captured["timeout"] == process._THUMB_TIMEOUT_S  # always bounded (F1)
    assert dest.is_file()  # atomic replace happened


def test_cut_thumbnail_baseline_falls_back_to_ten_percent_seek(monkeypatch, tmp_path):
    seen = []

    def fake_run(cmd, timeout):
        seen.append(cmd)
        if any("thumbnail=n=" in a for a in cmd):
            raise subprocess.CalledProcessError(1, cmd, stderr="filter boom")
        Path(cmd[-1]).write_bytes(b"jpg")

    monkeypatch.setattr(process, "_run_thumb_ffmpeg", fake_run)
    dest = tmp_path / "t.jpg"

    process.cut_thumbnail(Path("/x/rend.mp4"), dest, duration=20.0)

    assert len(seen) == 2  # baseline filter, then the seek fallback
    fallback = seen[-1]
    assert "-ss" in fallback
    assert float(fallback[fallback.index("-ss") + 1]) == pytest.approx(2.0)  # 10% of 20s
    assert dest.is_file()


def test_cut_thumbnail_at_ts_seeks_and_clamps_into_the_clip(monkeypatch, tmp_path):
    captured = {}

    def fake_run(cmd, timeout):
        captured["cmd"] = cmd
        Path(cmd[-1]).write_bytes(b"jpg")

    monkeypatch.setattr(process, "_run_thumb_ffmpeg", fake_run)

    process.cut_thumbnail(Path("/x/rend.mp4"), tmp_path / "t.jpg", duration=20.0, at=999.0)

    cmd = captured["cmd"]
    assert float(cmd[cmd.index("-ss") + 1]) == pytest.approx(19.9)  # clamped to dur-0.1
    assert "thumbnail=n=" not in " ".join(cmd)  # a direct seek, not the filter


def test_cut_thumbnail_at_ts_reraises_so_detect_can_degrade(monkeypatch, tmp_path):
    # The refine path must surface a timeout/error to detect_clip's try/except (F1),
    # which keeps the baseline. (Baseline mode swallows+falls back; refine re-raises.)
    def fake_run(cmd, timeout):
        raise subprocess.TimeoutExpired(cmd, timeout)

    monkeypatch.setattr(process, "_run_thumb_ffmpeg", fake_run)

    with pytest.raises(subprocess.TimeoutExpired):
        process.cut_thumbnail(Path("/x/rend.mp4"), tmp_path / "t.jpg", duration=20.0, at=5.0)


# --- the real encode (slow) ---------------------------------------------------

def _make_test_clip(path: Path) -> None:
    """~1s of 128x128 testsrc + a 440Hz tone. Small on purpose: the point is the
    output's shape, not the encoder's quality."""
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "testsrc=size=128x128:rate=15:duration=1",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", str(path)],
        check=True, capture_output=True,
    )


def _ffprobe(path: Path, entry: str) -> str:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", entry,
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, encoding="utf-8", check=True,
    )
    return out.stdout.strip().splitlines()[0]


@pytest.mark.slow
@needs_ffmpeg
def test_process_clip_produces_a_faststart_h264_rendition(tmp_path, monkeypatch):
    src = tmp_path / "Battlefield 6 2026.08.18 - 21.17.03.10.DVR.mp4"
    _make_test_clip(src)
    settings = Settings(
        media_root=tmp_path / "media",
        db_path=tmp_path / "kf.db",
        rendition_height=128,  # source is 128x128; no reason to upscale in a test
        use_hardware_encoder=False,  # keep the run deterministic across machines
    )
    monkeypatch.setattr(process, "get_settings", lambda: settings)

    result = process_clip(src, clip_id=7)

    # Named by clip id, under the configured media root.
    assert result.rendition_path == tmp_path / "media" / "renditions" / "7.mp4"
    assert result.thumbnail_path == tmp_path / "media" / "thumbnails" / "7.jpg"
    assert result.rendition_path.is_file() and result.rendition_path.stat().st_size > 0
    assert result.thumbnail_path.is_file() and result.thumbnail_path.stat().st_size > 0

    # R4/D9: H.264, and the moov atom ahead of mdat so it streams before it's
    # fully downloaded (that's all "+faststart" means, and it's checkable directly).
    assert _ffprobe(result.rendition_path, "stream=codec_name") == "h264"
    head = result.rendition_path.read_bytes()
    assert head.index(b"moov") < head.index(b"mdat")

    # Duration survives the transcode, and is what the worker records.
    assert result.duration_s == pytest.approx(1.0, abs=0.3)
    assert float(_ffprobe(result.rendition_path, "format=duration")) == pytest.approx(1.0, abs=0.3)

    # An SDR source needs no tonemap, and the atomic-write scratch files are gone.
    assert result.tonemapped is False
    assert list((tmp_path / "media").rglob("*.part")) == []


def _make_dual_track_clip(path: Path) -> None:
    """~1s clip with a video stream + TWO audio tracks, mimicking an NVIDIA
    dual-track capture. The 'game' track (a:0) is LOUD (0.3) and the 'mic' (a:1)
    is QUIET (0.05) on purpose: the plan measures both and sets the mic weight
    per clip (here a boost, mic_weight > 1; 0.15 is only the fallback weight), so
    the test can assert the 'matched' mode, the measured game loudness, and a mix
    that sits well above the raw mic track — which a silenced mix fails."""
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "testsrc=size=128x128:rate=15:duration=1",
         "-f", "lavfi", "-i", "aevalsrc=0.3*sin(440*t)|0.3*sin(440*t):d=1:s=48000",  # stereo game (loud)
         "-f", "lavfi", "-i", "aevalsrc=0.05*sin(880*t):d=1:s=48000",                # mono mic (quiet)
         "-map", "0:v", "-map", "1:a", "-map", "2:a",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", str(path)],
        check=True, capture_output=True,
    )


def _integrated_lufs(path: Path, stream: int) -> tuple[float, float | None]:
    """(integrated LUFS, true peak dBFS) of one audio stream — the same ebur128
    measurement the encode plans from, run on the ENCODED output. True peak is
    measured here, not from the pre-encode plan, because AAC can overshoot."""
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-map", f"0:a:{stream}",
         "-filter:a", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"],
        capture_output=True, encoding="utf-8", check=True,
    ).stderr
    parsed = process._parse_ebur128(out)
    assert parsed, f"no ebur128 summary for a:{stream} in:\n{out}"
    return next(iter(parsed.values()))


def _mean_volume_db(path: Path, stream: int) -> float:
    """Mean volume (dB) of one audio stream, via ffmpeg's volumedetect."""
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-map", f"0:a:{stream}",
         "-filter:a", "volumedetect", "-f", "null", "-"],
        capture_output=True, encoding="utf-8", check=True,
    ).stderr
    for line in out.splitlines():
        if "mean_volume:" in line:
            return float(line.split("mean_volume:")[1].split("dB")[0])
    raise AssertionError(f"no mean_volume for a:{stream} in:\n{out}")


@pytest.mark.slow
@needs_ffmpeg
def test_process_clip_builds_a_three_track_rendition_with_the_mix_first(tmp_path, monkeypatch):
    # The pure-argv tests prove the command shape; this proves ffmpeg actually
    # emits the three ordered streams with the right dispositions and channels.
    src = tmp_path / "Battlefield 6 2026.08.18 - 21.17.03.10.DVR.mp4"
    _make_dual_track_clip(src)
    settings = Settings(
        media_root=tmp_path / "media",
        db_path=tmp_path / "kf.db",
        rendition_height=128,
        use_hardware_encoder=False,
    )
    monkeypatch.setattr(process, "get_settings", lambda: settings)

    result = process_clip(src, clip_id=8)

    streams = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a",
         "-show_entries", "stream=codec_name,channels:stream_disposition=default",
         "-of", "json", str(result.rendition_path)],
        capture_output=True, encoding="utf-8", check=True,
    ).stdout

    audio = json.loads(streams)["streams"]
    assert len(audio) == 3  # mixed + game + mic
    assert audio[0]["disposition"]["default"] == 1  # the mix is a:0/default
    assert audio[1]["disposition"]["default"] == 0
    assert audio[2]["disposition"]["default"] == 0
    assert all(s["codec_name"] == "aac" for s in audio)  # all re-encoded to aac
    assert all(s["channels"] == 2 for s in audio)  # -ac 2 stereo-izes even the mono mic
    # Titles land in MP4's per-stream `name` tag (not `title`, which is MKV's key),
    # and carry NO literal quotes — guards the subprocess-quote gotcha.
    names = [
        subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", f"a:{i}",
             "-show_entries", "stream_tags=name", "-of", "csv=p=0", str(result.rendition_path)],
            capture_output=True, encoding="utf-8", check=True,
        ).stdout.strip()
        for i in range(3)
    ]
    assert names == ["Mixed (Game+Voice)", "Game", "Voice"]

    # Content, not just structure: the mix (a:0) must sit well above the raw quiet
    # mic (a:2), so a silenced mix fails this. The mic weight is measured per clip
    # (asserted below), so this no longer pins a fixed game/mic ratio.
    # (codex + fable review 2026-08-29: structural asserts alone can't catch a
    # silenced/inverted mix.)
    mix_db = _mean_volume_db(result.rendition_path, 0)
    mic_db = _mean_volume_db(result.rendition_path, 2)
    assert mix_db > mic_db + 8  # the mic SEPARATE stays raw, so the mix towers over it

    # Loudness: the source measures game -13.4 / mic -30.3 LUFS, so the plan
    # boosts the mic up to the bed (the default gap is 0 LU) and pulls the mix
    # onto the target. The mix's own I is approximated by the bed's, so the mic's
    # added energy can push it over — hence -3/+3.5, not a symmetric tolerance.
    # This fixture is a WORST CASE for the gain approximation: both tracks are
    # continuous tones, so at the shipped gap of 0 the mic adds a full +3 dB of
    # energy the bed-anchored gain never accounted for. Real speech is sparse
    # (~25% duty), which measures +0.6 to +1.1 LU — clip 246 landed at -16.4 and
    # 265 at -16.0 live on 2026-09-02, both inside the -3/+1 window the
    # single-track test still asserts. See the todo's follow-up on estimating the
    # mix's loudness instead of approximating it by the bed's.
    target = settings.rendition_target_lufs
    integrated, true_peak = _integrated_lufs(result.rendition_path, 0)
    assert target - 3 <= integrated <= target + 3.5
    assert true_peak is not None and true_peak <= -0.5  # measured on the ENCODED file
    assert result.audio_mix is not None
    assert result.audio_mix["mode"] == "matched"
    assert result.audio_mix["mic_weight"] > 1  # this mic needs boosting, not cutting
    assert result.audio_mix["game_i"] == pytest.approx(-13.4, abs=1.0)


@pytest.mark.slow
@needs_ffmpeg
def test_process_clip_normalizes_a_single_track_source_too(tmp_path, monkeypatch):
    # 84% of the feed is single-track; new clips get the same normalize+limit so
    # playback volume is consistent across the whole feed, not just 2-track clips.
    src = tmp_path / "Battlefield 6 2026.08.18 - 21.17.03.10.DVR.mp4"
    _make_test_clip(src)
    settings = Settings(
        media_root=tmp_path / "media",
        db_path=tmp_path / "kf.db",
        rendition_height=128,
        use_hardware_encoder=False,
        rendition_normalize=True,
        rendition_target_lufs=-16.0,
    )
    monkeypatch.setattr(process, "get_settings", lambda: settings)

    result = process_clip(src, clip_id=9)

    streams = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a",
         "-show_entries", "stream=codec_name", "-of", "json", str(result.rendition_path)],
        capture_output=True, encoding="utf-8", check=True,
    ).stdout)["streams"]
    assert len(streams) == 1  # one track in, one track out — no phantom mix

    assert result.audio_mix is not None
    assert result.audio_mix["mode"] == "single"
    assert result.audio_mix["mic_i"] is None  # nothing to measure on a:1
    integrated, true_peak = _integrated_lufs(result.rendition_path, 0)
    assert -19 <= integrated <= -15  # target -16, -3/+1
    assert true_peak is not None and true_peak <= -0.5


def _make_sparse_burst_clip(path: Path) -> None:
    """~2s clip whose audio is short loud bursts (20ms of 0.9-amplitude tone every
    500ms). Low integrated loudness (-17 LUFS, so the plan asks for POSITIVE gain)
    with near-full-scale peaks (-0.8 dBFS) — the shape that makes the limiter
    actually engage, which neither of the other integration clips does."""
    burst = r"0.9*sin(440*t)*lt(mod(t\,0.5)\,0.02)"
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "testsrc=size=128x128:rate=15:duration=2",
         "-f", "lavfi", "-i", f"aevalsrc={burst}|{burst}:d=2:s=48000",
         "-map", "0:v", "-map", "1:a",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", str(path)],
        check=True, capture_output=True,
    )


@pytest.mark.slow
@needs_ffmpeg
def test_process_clip_limits_peaks_that_the_gain_would_have_clipped(tmp_path, monkeypatch):
    # A positive normalization gain would clip without the limiter, and AAC adds
    # an erratic overshoot on top of any ceiling (clip 243 measured +1.3 dBFS
    # encoded at a -1 dB ceiling). So the limiter runs oversampled (a true-peak
    # ceiling), LIMIT_DB (-3) is only its starting ceiling, and `_converge_peak`
    # measures the encoded peak and lowers the ceiling per clip until it passes.
    src = tmp_path / "Battlefield 6 2026.08.18 - 21.17.03.10.DVR.mp4"
    _make_sparse_burst_clip(src)
    settings = Settings(
        media_root=tmp_path / "media",
        db_path=tmp_path / "kf.db",
        rendition_height=128,
        use_hardware_encoder=False,
    )
    monkeypatch.setattr(process, "get_settings", lambda: settings)

    result = process_clip(src, clip_id=10)

    assert result.audio_mix is not None
    assert result.audio_mix["gain_db"] > 0  # the source is quiet but peaky
    # Without the limiter this would land above 0 dBFS: the source already peaks
    # at ~-0.8 dBFS and the gain pushes it up.
    assert result.audio_mix["game_tp"] + result.audio_mix["gain_db"] > -0.5

    _integrated, true_peak = _integrated_lufs(result.rendition_path, 0)
    assert true_peak is not None and true_peak <= -0.5  # measured -2.9


@pytest.mark.slow
@needs_ffmpeg
def test_process_clip_rejects_a_file_with_no_readable_duration(tmp_path, monkeypatch):
    src = tmp_path / "not-really-a-video.mp4"
    src.write_bytes(b"nope")
    monkeypatch.setattr(
        process, "get_settings",
        lambda: Settings(media_root=tmp_path / "media", db_path=tmp_path / "kf.db"),
    )

    with pytest.raises(ValueError, match="positive duration"):
        process_clip(src, clip_id=7)


# --- process_span: the auto editor's copy (auto-editor 1.3) --------------------


def _span_settings(tmp_path: Path, **kw: Any) -> Settings:
    return Settings(media_root=tmp_path / "media", db_path=tmp_path / "kf.db", **kw)


def _stub_span_ffmpeg(monkeypatch, fail: set[str] | None = None) -> list[list[str]]:
    """Record every ffmpeg argv; write the .part output unless the encoder fails."""
    cmds: list[list[str]] = []

    def _run(cmd, **kwargs):
        cmds.append(cmd)
        if any(enc in cmd for enc in (fail or set())):
            raise subprocess.CalledProcessError(1, cmd, stderr="encoder rejected")
        Path(cmd[-1]).write_bytes(b"copy")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(process.subprocess, "run", _run)
    monkeypatch.setattr(process, "probe_duration", lambda path: 34.4)
    return cmds


def test_process_span_re_encodes_the_rendition_span_into_the_edited_copy(tmp_path, monkeypatch):
    settings = _span_settings(tmp_path)
    monkeypatch.setattr(process, "_select_encoder", lambda hw: "qsv")
    cmds = _stub_span_ffmpeg(monkeypatch)

    result = process.process_span(7, 11.0, 45.4, settings)

    (cmd,) = cmds
    i = cmd.index("-i")
    assert cmd[i + 1] == str(settings.renditions_dir / "7.mp4")  # the rendition, not the source
    # Input-side, accurate seek: both bounds before -i.
    assert cmd[cmd.index("-ss") + 1] == "11.000" and cmd.index("-ss") < i
    assert cmd[cmd.index("-to") + 1] == "45.400" and cmd.index("-to") < i
    assert "-accurate_seek" in cmd[:i]
    assert ["-init_hw_device", "qsv=hw"] == cmd[3:5]
    assert ["-map", "0:v:0", "-map", "0:a?"] == cmd[i + 2 : i + 6]
    assert cmd[cmd.index("-vf") + 1] == "format=nv12"
    assert "h264_qsv" in cmd and cmd[cmd.index("-maxrate") + 1] == "8000k"
    assert cmd[cmd.index("-c:a") : cmd.index("-c:a") + 6] == ["-c:a", "aac", "-b:a", "128k", "-ac", "2"]
    assert cmd[cmd.index("-movflags") + 1] == "+faststart"
    # It would start the copy's streams past 0 and offset it from to_copy_time.
    assert "-avoid_negative_ts" not in cmd
    assert cmd[-1] == str(settings.edited_dir / "7.mp4.part")
    assert result.rendition_path == settings.edited_dir / "7.mp4"
    assert result.rendition_path.read_bytes() == b"copy"
    assert result.duration_s == 34.4
    assert list(settings.edited_dir.glob("*.part")) == []


def test_process_span_falls_back_to_libx264_when_the_hardware_encode_fails(tmp_path, monkeypatch):
    settings = _span_settings(tmp_path)
    monkeypatch.setattr(process, "_select_encoder", lambda hw: "qsv")
    cmds = _stub_span_ffmpeg(monkeypatch, fail={"h264_qsv"})

    result = process.process_span(7, 0.0, 20.0, settings)

    assert ["h264_qsv" in c for c in cmds] == [True, False]
    assert "libx264" in cmds[1] and cmds[1][cmds[1].index("-vf") + 1] == "format=yuv420p"
    assert "-init_hw_device" not in cmds[1]
    assert result.rendition_path.is_file()


def test_process_span_raises_when_every_encoder_fails(tmp_path, monkeypatch):
    settings = _span_settings(tmp_path)
    monkeypatch.setattr(process, "_select_encoder", lambda hw: "libx264")
    _stub_span_ffmpeg(monkeypatch, fail={"libx264"})

    with pytest.raises(RuntimeError, match="span encode failed: encoder rejected"):
        process.process_span(7, 0.0, 20.0, settings)
    assert not (settings.edited_dir / "7.mp4").exists()
    assert list(settings.edited_dir.glob("*.part")) == []


def test_process_span_timeout_error_reads_as_text_not_bytes(tmp_path, monkeypatch):
    # TimeoutExpired carries stderr as bytes even in text mode.
    settings = _span_settings(tmp_path)
    monkeypatch.setattr(process, "_select_encoder", lambda hw: "libx264")

    def _run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 600, stderr=b"wedged decoder")

    monkeypatch.setattr(process.subprocess, "run", _run)
    with pytest.raises(RuntimeError) as info:
        process.process_span(7, 0.0, 20.0, settings)
    assert str(info.value) == "ffmpeg span encode failed: wedged decoder"


def test_process_span_falls_back_to_libx264_when_the_hardware_copy_has_no_duration(
        tmp_path, monkeypatch):
    settings = _span_settings(tmp_path)
    monkeypatch.setattr(process, "_select_encoder", lambda hw: "qsv")
    cmds = _stub_span_ffmpeg(monkeypatch)
    monkeypatch.setattr(process, "probe_duration",
                        lambda path: 34.4 if len(cmds) > 1 else None)

    result = process.process_span(7, 0.0, 20.0, settings)

    assert ["h264_qsv" in c for c in cmds] == [True, False]
    assert result.duration_s == 34.4 and result.rendition_path.is_file()
    assert list(settings.edited_dir.glob("*.part")) == []


def _make_rendition_like_clip(path: Path) -> None:
    """10 s of 1280x720 60 fps video with a keyframe only every ~4.2 s (like a real
    rendition) and two aac tracks (mix + game)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=60:duration=10",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=10",
         "-f", "lavfi", "-i", "sine=frequency=880:duration=10",
         "-map", "0:v", "-map", "1:a", "-map", "2:a",
         "-c:v", "libx264", "-preset", "ultrafast", "-g", "250", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "128k", "-ac", "2", str(path)],
        check=True, capture_output=True,
    )


def _stream_starts(path: Path) -> dict[str, list[float]]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,start_time",
         "-of", "json", str(path)],
        capture_output=True, encoding="utf-8", check=True,
    )
    starts: dict[str, list[float]] = {}
    for stream in json.loads(out.stdout)["streams"]:
        starts.setdefault(stream["codec_type"], []).append(float(stream["start_time"]))
    return starts


@pytest.mark.slow
@needs_ffmpeg
def test_process_span_cuts_a_real_clip_frame_exact_with_audio_in_step(tmp_path):
    settings = _span_settings(tmp_path, use_hardware_encoder=False)
    _make_rendition_like_clip(settings.renditions_dir / "7.mp4")

    result = process.process_span(7, 2.3, 7.8, settings)

    # 2.3 s is far from a keyframe (0 s, 4.17 s): a stream copy would snap; this must not.
    assert result.duration_s == pytest.approx(5.5, abs=0.1)
    assert float(_ffprobe(result.rendition_path, "format=duration")) == pytest.approx(5.5, abs=0.1)
    assert _ffprobe(result.rendition_path, "stream=codec_name") == "h264"
    starts = _stream_starts(result.rendition_path)
    assert len(starts["audio"]) == 2  # every audio track carried
    for audio_start in starts["audio"]:
        assert abs(audio_start - starts["video"][0]) <= 0.05
    head = result.rendition_path.read_bytes()
    assert head.index(b"moov") < head.index(b"mdat")  # +faststart
    assert list(settings.edited_dir.glob("*.part")) == []


# --- process_json trace record (media-failure-trace Phase 3) ------------------


@pytest.mark.parametrize(
    ("entries", "missing"),
    [
        ({"stream=height": "1080"}, "stream=width"),
        ({"stream=width": "1920"}, "stream=height"),
    ],
)
def test_target_dims_names_the_unreadable_entry(monkeypatch, entries, missing):
    _stub_probe(monkeypatch, **entries)

    with pytest.raises(ValueError, match=rf"could not read {missing} of clip\.mp4"):
        _target_dims(DUMMY, 720)


def _mock_process_clip_env(
    monkeypatch,
    tmp_path: Path,
    *,
    color_transfer: str = "bt709",
    use_hardware: bool = True,
    fail_encoders: set[str] | None = None,
    probe_qsv_stderr: str = "",
    probe_nvenc_returncode: int | None = None,
) -> Settings:
    settings = Settings(
        media_root=tmp_path / "media",
        db_path=tmp_path / "kf.db",
        use_hardware_encoder=use_hardware,
    )
    monkeypatch.setattr(process, "get_settings", lambda: settings)
    monkeypatch.setattr(process, "probe_duration", lambda path: 12.0)
    _stub_probe(
        monkeypatch,
        **{
            "stream=width": "1920",
            "stream=height": "1080",
            "stream=color_transfer": color_transfer,
        },
    )
    monkeypatch.setattr(process, "_plan_audio", lambda src, *, trace=None: (1, _plan()))
    _force_platform(monkeypatch, "Linux")

    def fake_run(cmd, **kwargs):
        if "-encoders" in cmd:
            encoders = ["h264_qsv"]
            if probe_nvenc_returncode is not None:
                encoders.append("h264_nvenc")
            return subprocess.CompletedProcess(cmd, 0, " ".join(encoders), "")
        if "-frames:v" in cmd and cmd[-1] == "-":
            if "h264_nvenc" in cmd and probe_nvenc_returncode is not None:
                return subprocess.CompletedProcess(
                    cmd, probe_nvenc_returncode, "", "Cannot load libcuda.so.1"
                )
            return subprocess.CompletedProcess(cmd, 0, "", probe_qsv_stderr)
        for enc in fail_encoders or set():
            if enc in cmd:
                raise subprocess.CalledProcessError(1, cmd, stderr=f"{enc} encode exploded")
        if cmd[-1] != "-":
            Path(cmd[-1]).write_bytes(b"ok")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(process.subprocess, "run", fake_run)
    return settings


def test_process_clip_records_clean_qsv_encode(monkeypatch, tmp_path, _clear_hw_probe_cache):
    _mock_process_clip_env(monkeypatch, tmp_path)

    result = process_clip(DUMMY, clip_id=7)

    assert result.process == {
        "version": 1,
        "encoder": "qsv",
        "selected": "qsv",
        "tonemapped": False,
        "color_transfer": "bt709",
        "fallbacks": [],
    }


def test_process_clip_records_qsv_encode_fallback_to_libx264(
    monkeypatch, tmp_path, _clear_hw_probe_cache
):
    _mock_process_clip_env(monkeypatch, tmp_path, fail_encoders={"h264_qsv"})

    result = process_clip(DUMMY, clip_id=7)

    assert result.process is not None
    assert result.process["encoder"] == "libx264"
    assert result.process["selected"] == "qsv"
    assert len(result.process["fallbacks"]) == 1
    fb = result.process["fallbacks"][0]
    assert fb["kind"] == "encode_failed"
    assert fb["encoder"] == "qsv"
    assert "h264_qsv encode exploded" in fb["detail"]["stderr"]


def test_process_clip_records_rejected_hw_probes(monkeypatch, tmp_path, _clear_hw_probe_cache):
    _mock_process_clip_env(
        monkeypatch,
        tmp_path,
        probe_nvenc_returncode=1,
        probe_qsv_stderr="[h264_qsv @ 0x1] Selected ratecontrol mode is unsupported",
    )

    result = process_clip(DUMMY, clip_id=7)

    assert result.process is not None
    assert result.process["selected"] == "libx264"
    assert result.process["encoder"] == "libx264"
    rejected = result.process["hw_rejected"]
    assert rejected["h264_nvenc"]["kind"] == "probe_exit"
    assert "libcuda" in rejected["h264_nvenc"]["detail"]["stderr"]
    assert rejected["h264_qsv"]["kind"] == "probe_warned"
    assert "ratecontrol" in rejected["h264_qsv"]["detail"]["stderr"]


def test_process_clip_notes_unread_color_transfer(monkeypatch, tmp_path, _clear_hw_probe_cache):
    _mock_process_clip_env(monkeypatch, tmp_path, color_transfer="")

    result = process_clip(DUMMY, clip_id=7)

    assert result.process is not None
    assert result.process["color_transfer"] == ""
    assert result.process["tonemapped"] is False
    assert {"kind": "color_transfer_unread"} in result.process["fallbacks"]


def test_encoded_true_peak_parses_summary_on_nonzero_exit_and_notes_no_output(monkeypatch):
    # When ebur128 exits non-zero on a trailing corrupt packet after printing the
    # summary block, `_encoded_true_peak` logs a WARNING but notes nothing in trace,
    # because the output did not change and the parsed peak is returned.
    def fake_run_with_summary(cmd, **kwargs):
        if "-c:a" in cmd:
            Path(cmd[-1]).write_bytes(b"aac")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.CompletedProcess(
            cmd, 1, "", EBUR128_STDERR + "\nError decoding last packet"
        )

    monkeypatch.setattr(process.subprocess, "run", fake_run_with_summary)
    trace: list[dict] = []
    peak = process._encoded_true_peak(DUMMY, "[0:a:0]anull[out]", trace=trace)
    assert peak == -18.1
    assert trace == []

    # When it returns None after a non-zero exit, note true_peak_failed once with describe_exit.
    def fake_run_nonzero_no_summary(cmd, **kwargs):
        if "-c:a" in cmd:
            Path(cmd[-1]).write_bytes(b"aac")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.CompletedProcess(cmd, 1, "", "fatal ebur128 crash")

    monkeypatch.setattr(process.subprocess, "run", fake_run_nonzero_no_summary)
    trace_err: list[dict] = []
    assert process._encoded_true_peak(DUMMY, "[0:a:0]anull[out]", trace=trace_err) is None
    assert len(trace_err) == 1
    assert trace_err[0]["kind"] == "true_peak_failed"
    assert trace_err[0]["detail"]["returncode"] == 1

    # When it returns None after a zero exit, note once with reason="no_true_peak".
    def fake_run_zero_no_summary(cmd, **kwargs):
        if "-c:a" in cmd:
            Path(cmd[-1]).write_bytes(b"aac")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.CompletedProcess(cmd, 0, "", "no summary here")

    monkeypatch.setattr(process.subprocess, "run", fake_run_zero_no_summary)
    trace_no_peak: list[dict] = []
    assert process._encoded_true_peak(DUMMY, "[0:a:0]anull[out]", trace=trace_no_peak) is None
    assert trace_no_peak == [{"kind": "true_peak_failed", "reason": "no_true_peak"}]

    # When the probe encode exits 0 without writing an output file, `reason="no_output"`
    # is noted without a bogus exit-0 `describe_exit` detail.
    monkeypatch.setattr(
        process.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "", ""),
    )
    trace_no_out: list[dict] = []
    assert process._encoded_true_peak(DUMMY, "[0:a:0]anull[out]", trace=trace_no_out) is None
    assert trace_no_out == [{"kind": "true_peak_failed", "reason": "no_output"}]


def test_plan_audio_silent_source_does_not_note_sample_rate_default(monkeypatch):
    monkeypatch.setattr(process, "get_settings", _settings)
    monkeypatch.setattr(process, "_probe_audio_streams", lambda src, **_: 0)
    monkeypatch.setattr(process, "_probe_one", lambda path, entry, stream="v:0", **_: "")
    trace: list[dict] = []

    n_audio, plan = process._plan_audio(DUMMY, trace=trace)

    assert n_audio == 0
    assert plan.mode == "no_audio"
    assert trace == []


def test_plan_audio_records_all_four_audio_degrade_kinds_in_trace(monkeypatch):
    monkeypatch.setattr(process, "get_settings", _settings)

    # 1) audio_probe_failed + sample_rate_default (n_audio == -1)
    monkeypatch.setattr(
        process.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "probe err"),
    )
    trace_probe: list[dict] = []
    process._plan_audio(DUMMY, trace=trace_probe)
    kinds_probe = [d["kind"] for d in trace_probe]
    assert "audio_probe_failed" in kinds_probe
    assert "sample_rate_default" in kinds_probe
    sr_entry = next(d for d in trace_probe if d["kind"] == "sample_rate_default")
    assert sr_entry["n_audio"] == -1
    assert sr_entry["raw"] == ""

    # 2) loudness_measure_failed + chain_measure_failed + true_peak_failed
    def fake_audio_runs(cmd, **kwargs):
        if cmd[0] == "ffprobe":
            if "stream=index" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "0\n", "")
            return subprocess.CompletedProcess(cmd, 0, "48000\n", "")
        return subprocess.CompletedProcess(cmd, 1, "", "ffmpeg audio step failed")

    monkeypatch.setattr(process.subprocess, "run", fake_audio_runs)
    trace_steps: list[dict] = []
    process._plan_audio(DUMMY, trace=trace_steps)
    kinds_steps = [d["kind"] for d in trace_steps]
    assert "loudness_measure_failed" in kinds_steps
    assert "true_peak_failed" in kinds_steps

    # 3) chain_measure_failed when initial loudness succeeds and chain pass fails
    def fake_chain_fail(cmd, **kwargs):
        if cmd[0] == "ffprobe":
            if "stream=index" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "0\n", "")
            return subprocess.CompletedProcess(cmd, 0, "48000\n", "")
        if "-filter_complex" in cmd and "volume=" not in cmd[cmd.index("-filter_complex") + 1]:
            return subprocess.CompletedProcess(cmd, 0, "", EBUR128_STDERR)
        return subprocess.CompletedProcess(cmd, 1, "", "chain pass failed")

    monkeypatch.setattr(process.subprocess, "run", fake_chain_fail)
    trace_chain: list[dict] = []
    process._plan_audio(DUMMY, trace=trace_chain)
    kinds_chain = [d["kind"] for d in trace_chain]
    assert "chain_measure_failed" in kinds_chain
    assert "true_peak_failed" in kinds_chain


def test_plan_audio_drops_extra_tracks_and_notes_degrade(monkeypatch):
    monkeypatch.setattr(process, "get_settings", _settings)
    monkeypatch.setattr(process, "_probe_audio_streams", lambda src, **_: 3)
    monkeypatch.setattr(process, "_probe_one", lambda path, entry, stream="v:0", **_: "48000")
    monkeypatch.setattr(
        process,
        "_measure_loudness",
        lambda src, n, **_: process.LoudnessMeasure(-20.0, -1.0, -26.0, -5.0),
    )
    monkeypatch.setattr(
        process,
        "_measure_chain",
        lambda src, chain, **_: -16.0,
    )
    monkeypatch.setattr(
        process,
        "_encoded_true_peak",
        lambda src, chain, **_: -1.5,
    )
    trace: list[dict] = []
    n_audio, plan = process._plan_audio(DUMMY, trace=trace)
    assert n_audio == 3
    assert plan.mode == "matched"
    dropped_entry = next((d for d in trace if d["kind"] == "audio_tracks_dropped"), None)
    assert dropped_entry is not None
    assert dropped_entry["n_audio"] == 3


def test_trim_rebuild_persists_process_json(monkeypatch, tmp_path):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"mp4")
    proc_rec = {
        "version": 1,
        "encoder": "qsv",
        "selected": "qsv",
        "tonemapped": False,
        "color_transfer": "bt709",
        "fallbacks": [],
    }
    monkeypatch.setattr(trim, "engine", engine)
    monkeypatch.setattr(
        process,
        "process_clip",
        lambda path, cid: ProcessResult(
            rendition_path=tmp_path / "r.mp4",
            thumbnail_path=tmp_path / "t.jpg",
            duration_s=15.0,
            tonemapped=False,
            audio_mix={"version": 2, "mode": "single"},
            process=proc_rec,
        ),
    )

    with Session(engine) as session:
        user = User(
            email="d@e",
            gamertag="d",
            real_name="Devon",
            resilio_folder="atlas",
            tz="UTC",
        )
        session.add(user)
        session.commit()
        session.refresh(user)
        assert user.id is not None
        clip = Clip(
            owner_user_id=user.id,
            original_filename="clip.mp4",
            original_path=str(src),
            status=ClipStatus.READY,
        )
        session.add(clip)
        session.commit()
        session.refresh(clip)
        assert clip.id is not None
        req = ClipEditRequest(
            clip_id=clip.id,
            original_filename="clip.mp4",
            requested_by_user_id=user.id,
            note="trim",
            source="web",
            status="RUNNING",
        )
        session.add(req)
        session.commit()
        session.refresh(req)
        assert req.id is not None
        clip_id, req_id = clip.id, req.id

    trim._rebuild(req_id, clip_id, src, None, {}, None)

    with Session(engine) as session:
        rebuilt = session.get(Clip, clip_id)
        assert rebuilt is not None
        assert rebuilt.process_json == proc_rec


def test_backfill_rendition_audio_persists_process_json(monkeypatch, tmp_path):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"mp4")
    proc_rec = {
        "version": 1,
        "encoder": "libx264",
        "selected": "libx264",
        "tonemapped": False,
        "color_transfer": "bt709",
        "fallbacks": [],
    }

    with Session(engine) as session:
        user = User(
            email="d@e",
            gamertag="d",
            real_name="Devon",
            resilio_folder="atlas",
            tz="UTC",
        )
        session.add(user)
        session.commit()
        session.refresh(user)
        assert user.id is not None
        clip = Clip(
            owner_user_id=user.id,
            original_filename="clip.mp4",
            original_path=str(src),
            status=ClipStatus.READY,
        )
        session.add(clip)
        session.commit()
        session.refresh(clip)
        assert clip.id is not None
        clip_id = clip.id

    monkeypatch.setattr(backfill_rendition_audio, "init_db", lambda: None)
    monkeypatch.setattr(backfill_rendition_audio, "engine", engine)
    monkeypatch.setattr(
        backfill_rendition_audio,
        "process_clip",
        lambda path, cid: ProcessResult(
            rendition_path=tmp_path / "r.mp4",
            thumbnail_path=tmp_path / "t.jpg",
            duration_s=10.0,
            tonemapped=False,
            audio_mix={"version": 2, "mode": "matched"},
            process=proc_rec,
        ),
    )
    monkeypatch.setattr(sys, "argv", ["backfill", "--clip-ids", str(clip_id)])

    backfill_rendition_audio.main()

    with Session(engine) as session:
        refreshed = session.get(Clip, clip_id)
        assert refreshed is not None
        assert refreshed.process_json == proc_rec
