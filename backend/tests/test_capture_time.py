"""Capture-time parser tests (TDD — the load-bearing, empirically-verified logic).

Ground truth is the spike (`docs/research/spike-filename-formats.md`), confirmed by
`ffprobe` on the real BF6 samples: filename-local wall-clock + the user's DST-correct
offset == the container's UTC `creation_time`, to the second.

Test list:
  - NVIDIA video / screenshot / bare-manual (.DVR optional) grammar
  - the two confirmed BF6 samples -> exact UTC (PDT, summer)
  - a winter sample -> PST offset (UTC-8), proving zoneinfo not a fixed offset
  - Sam's ET zone on the same wall-clock -> different UTC
  - DST fold defaults to the pre-transition (DST-active) occurrence
  - DST gap (nonexistent local time) is flagged, not silently normalized
  - Steam / Xbox grammars
  - a non-matching name returns None
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from conftest import not_none

from squadcam_backend.capture_time import (
    NonexistentLocalTime,
    filename_capture_time,
    local_to_utc,
    parse_filename,
)
from squadcam_backend.models import SourceTool

PT = "America/Los_Angeles"
ET = "America/New_York"


# --- filename grammar ---------------------------------------------------------

def test_nvidia_video_filename_parses():
    p = parse_filename("Battlefield 6 2026.08.18 - 21.17.03.10.DVR.mp4")
    assert p is not None
    assert p.source_tool is SourceTool.NVIDIA
    assert p.game_token == "Battlefield 6"
    assert p.is_screenshot is False
    assert p.naive_local == datetime(2026, 8, 18, 21, 17, 3)


def test_nvidia_counter_is_not_subsecond():
    # trailing ".10" is NVIDIA's sequential index, NOT centiseconds — seconds stay 03.
    p = not_none(parse_filename("Battlefield 6 2026.08.18 - 21.17.03.10.DVR.mp4"))
    assert p.naive_local.second == 3
    assert p.naive_local.microsecond == 0


def test_nvidia_video_dvr_token_optional():
    # A manual Alt+F9 recording lacks .DVR but is still NVIDIA video.
    p = parse_filename("Battlefield 6 2026.08.18 - 21.17.03.10.mp4")
    assert p is not None
    assert p.source_tool is SourceTool.NVIDIA
    assert p.naive_local == datetime(2026, 8, 18, 21, 17, 3)


def test_nvidia_screenshot_filename_parses():
    p = parse_filename("Battlefield 6 Screenshot 2026.08.17 - 21.10.09.74.jxr")
    assert p is not None
    assert p.source_tool is SourceTool.NVIDIA
    assert p.game_token == "Battlefield 6"
    assert p.is_screenshot is True
    assert p.naive_local == datetime(2026, 8, 17, 21, 10, 9)


def test_steam_screenshot_filename_parses():
    p = parse_filename("20260716184415_1.jpg")
    assert p is not None
    assert p.source_tool is SourceTool.STEAM
    assert p.game_token is None
    assert p.naive_local == datetime(2026, 7, 16, 18, 44, 15)


def test_xbox_video_filename_parses():
    p = parse_filename("Halo Infinite 2026-08-18 21-17-03.mp4")
    assert p is not None
    assert p.source_tool is SourceTool.XBOX
    assert p.game_token == "Halo Infinite"
    assert p.naive_local == datetime(2026, 8, 18, 21, 17, 3)


def test_unparseable_filename_returns_none():
    assert parse_filename("random-clip-final-v2.mp4") is None


# --- naive local -> UTC (the confirmed samples) -------------------------------

def test_confirmed_sample_one_pdt():
    # The spike's worked example: 21:17:03 PDT (UTC-7) -> 04:17:03Z next day.
    got = filename_capture_time("Battlefield 6 2026.08.18 - 21.17.03.10.DVR.mp4", PT)
    assert got == datetime(2026, 8, 19, 4, 17, 3, tzinfo=UTC)


def test_confirmed_sample_two_pdt():
    got = filename_capture_time("Battlefield 6 2026.08.18 - 21.22.04.11.DVR.mp4", PT)
    assert got == datetime(2026, 8, 19, 4, 22, 4, tzinfo=UTC)


def test_winter_sample_is_pst_not_pdt():
    # 2026-02-26 is standard time: PST = UTC-8, so +8h (a fixed -7 would be wrong).
    got = filename_capture_time("Battlefield 6 2026.02.26 - 21.02.28.03.DVR.mp4", PT)
    assert got == datetime(2026, 2, 27, 5, 2, 28, tzinfo=UTC)


def test_same_wallclock_different_zone_differs():
    # Devon (PT) and Sam (ET) at the same local label are 3h apart in UTC.
    name = "Battlefield 6 2026.08.18 - 21.17.03.10.DVR.mp4"
    pt = filename_capture_time(name, PT)
    et = filename_capture_time(name, ET)
    # 21:17:03 EDT (UTC-4) -> 01:17:03Z next day.
    assert et == datetime(2026, 8, 19, 1, 17, 3, tzinfo=UTC)
    assert (not_none(pt) - not_none(et)).total_seconds() == 3 * 3600


# --- DST edges ----------------------------------------------------------------

def test_dst_fold_defaults_to_pre_transition():
    # 2026-11-01 01:30 PT occurs twice; default to the first (PDT, UTC-7) -> 08:30Z.
    got = local_to_utc(datetime(2026, 11, 1, 1, 30, 0), PT)
    assert got == datetime(2026, 11, 1, 8, 30, 0, tzinfo=UTC)


def test_dst_gap_is_flagged():
    # 2026-03-08 02:30 PT does not exist (spring-forward). Flag, don't normalize.
    with pytest.raises(NonexistentLocalTime):
        local_to_utc(datetime(2026, 3, 8, 2, 30, 0), PT)
