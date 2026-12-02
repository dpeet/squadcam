"""Auto editor (auto-editor Phase 1): the junk rule, the edit record and the stage.

The labels.json gate runs `plan_junk_cut` over each labeled clip's HUD event log
(`tests/fixtures/auto_edit/<clip>_4fps_events.json`, distilled from the HUD spike's
`logs/*_4fps_events.jsonl` into `hud.timeline`'s event shape) subsampled to production's
2 fps, and asserts the exact outcome the todo names per clip plus zero catastrophic cuts
against `tests/fixtures/auto_edit/labels.json`. The verdict fed
to it is each clip's real stored verdict's `best_frame_ts`
(`tests/fixtures/auto_edit/verdicts.json`, read from a `.backup` of the live DB), the
only part of the verdict that gates a cut.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import not_none
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from squadcam_backend import auto_edit, process
from squadcam_backend.auto_edit import (
    JunkCut,
    NoCut,
    Proposal,
    analysis_rendition_path,
    group_window,
    head_cut_s,
    offer_proposal,
    plan_for_record,
    plan_junk_cut,
    render_copy,
    run_auto_edit,
    to_copy_time,
    to_source_time,
    undo_copy,
)
from squadcam_backend.config import Settings
from squadcam_backend.detect import normalize_edit_proposal
from squadcam_backend.hud.timeline import RECORD_VERSION
from squadcam_backend.models import Clip, ClipStatus, CoopGroup, Game, User, utcnow
from squadcam_backend.process import ProcessResult

FIXTURES = Path(__file__).parent / "fixtures" / "auto_edit"
LABELS = json.loads((FIXTURES / "labels.json").read_text())
LABELED = sorted(k for k in LABELS if not k.startswith("_"))
REAL_BEST_FRAME = json.loads((FIXTURES / "verdicts.json").read_text())["best_frame_ts"]


def _load(clip: str) -> list[dict] | None:
    path = FIXTURES / f"{clip}_4fps_events.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text())["events"]


def _grid(t: float, up: bool) -> float:
    return (math.ceil(t * 2 - 1e-9) if up else math.floor(t * 2 + 1e-9)) / 2


def subsample_2fps(events: list[dict]) -> list[dict]:
    """A 4 fps event log as a 2 fps read would see it: frames on the 0.5 s grid, so a
    span starts at the first grid frame inside it and ends at the last (a span with no
    grid frame vanishes), and a point event lands on the next grid frame."""
    out: list[dict] = []
    for e in events:
        e = dict(e)
        if e.get("t_end") is not None:
            start, end = _grid(e["t"], True), _grid(e["t_end"], False)
            if start > end:
                continue
            e["t"], e["t_end"] = start, end
        else:
            e["t"] = _grid(e["t"], True)
        out.append(e)
    return out


def _verdict(duration: float, **kw) -> dict:
    return {"best_frame_ts": round(duration - 1.0, 2), "segments": [], **kw}


def _real_verdict(clip: str) -> dict:
    return {"best_frame_ts": REAL_BEST_FRAME[clip]}


def _first_deploy_after_down(events: list[dict]) -> float:
    down = min(e["t"] for e in events if e["kind"] == "down")
    return min(e["t"] for e in events if e["kind"] == "deploy" and e["t"] > down)


# --- the labels.json gate ------------------------------------------------------------


@pytest.mark.parametrize("clip", LABELED)
def test_junk_rule_matches_the_labeled_outcome_at_2fps(clip):
    raw = _load(clip)
    if raw is None:
        pytest.xfail("log not yet generated")
    label = LABELS[clip]
    duration = label["duration"]
    events = subsample_2fps(raw)
    plan = plan_junk_cut(events, duration, _real_verdict(clip))

    if clip == "307":
        assert isinstance(plan, JunkCut)
        assert plan.keep_start == _first_deploy_after_down(events)
        assert abs(plan.keep_start - 10.8) <= 0.25  # the deploy screen's start
        assert plan.reasons == ("previous_life", "deploy_screen")
    elif clip == "296":
        assert isinstance(plan, JunkCut)
        assert plan.keep_start == _first_deploy_after_down(events)  # the redeploy's deploy
        assert abs(plan.keep_start - 11.1) <= 0.5
    elif clip == "294":
        # The last complete sequence, late as it is, cuts at its deploy screen's start,
        # so the heli fireball on the deploy preview (36.7 s) stays (Devon, 2026-10-14).
        assert isinstance(plan, JunkCut)
        assert plan.keep_start == max(e["t"] for e in events if e["kind"] == "deploy")
        assert plan.keep_start <= 36.7
        assert plan.reasons == ("previous_life", "deploy_screen")
    else:
        assert isinstance(plan, NoCut), plan
    if isinstance(plan, JunkCut):
        assert plan.keep_end == duration  # no tail junk in any labeled clip

    # Zero catastrophic cuts, whatever the outcome.
    keep_start = plan.keep_start if isinstance(plan, JunkCut) else 0.0
    keep_end = plan.keep_end if isinstance(plan, JunkCut) else duration
    assert keep_start <= label["start_ok"][1]
    assert keep_end >= label["end_min"]


@pytest.mark.parametrize("clip", LABELED)
def test_junk_rule_never_cuts_into_the_story_at_4fps(clip):
    raw = _load(clip)
    if raw is None:
        pytest.xfail("log not yet generated")
    label = LABELS[clip]
    plan = plan_junk_cut(raw, label["duration"], _real_verdict(clip), frame_interval_s=0.25)
    if isinstance(plan, JunkCut):
        assert plan.keep_start <= label["start_ok"][1]
        assert plan.keep_end >= label["end_min"]


@pytest.mark.parametrize("shift", [10.0, 15.0])
@pytest.mark.parametrize("fps", [2, 4])
def test_294_shifted_earlier_never_cuts_the_fireball(shift, fps):
    raw = not_none(_load("294"))
    duration = LABELS["294"]["duration"]
    fireball = 36.7 - shift
    shifted = []
    for e in raw:
        e = dict(e)
        end = e.get("t_end")
        if (end if end is not None else e["t"]) - shift < 0:
            continue
        e["t"] = max(0.0, e["t"] - shift)
        if end is not None:
            e["t_end"] = end - shift
        shifted.append(e)
    events = subsample_2fps(shifted) if fps == 2 else shifted
    plan = plan_junk_cut(events, duration, _verdict(duration),
                         frame_interval_s=1 / fps)
    # Wherever the sequence sits, the cut lands on the deploy screen's start, and the
    # fireball on its preview stays.
    assert isinstance(plan, JunkCut)
    assert plan.keep_start <= fireball
    assert plan.keep_start == max(e["t"] for e in events if e["kind"] == "deploy")


# --- synthetic cases -----------------------------------------------------------------


def _span(kind: str, t: float, t_end: float) -> dict:
    return {"t": t, "t_end": t_end, "kind": kind}


def _kill(t: float, *, owner: bool = True) -> dict:
    return {"t": t, "kind": "kill", "owner_killer": owner, "owner_victim": False,
            "pre_existing": False}


DEATH_307 = [_span("down", 3.5, 7.5), _span("black", 9.5, 10.5), _span("deploy", 11.0, 15.5),
             _span("black", 16.0, 16.0), _kill(26.0)]


def test_a_revive_is_never_cut():
    events = [_span("down", 5.0, 8.0), _kill(12.0), {"t": 13.0, "kind": "label", "text": "KILL"}]
    assert plan_junk_cut(events, 45.0, _verdict(45.0)) == NoCut("no_junk")


def test_down_card_resume_with_a_late_unrelated_deploy_is_not_one_sequence():
    # Revived, played on (a kill), then a black flash: the flash is not this down's.
    events = [_span("down", 2.0, 5.0), _kill(8.0), _span("black", 9.0, 9.5), _kill(20.0)]
    assert plan_junk_cut(events, 45.0, _verdict(45.0)) == NoCut("no_junk")


def test_two_deaths_anchor_on_the_last_complete_sequence():
    events = [_span("down", 2.0, 4.0), _span("black", 6.0, 6.5), _span("deploy", 7.0, 10.0),
              _kill(12.0), _span("down", 14.0, 16.0), _span("black", 18.0, 18.0),
              _span("deploy", 19.0, 23.0), _kill(30.0)]
    plan = plan_junk_cut(events, 45.0, _verdict(45.0))
    assert isinstance(plan, JunkCut)
    assert plan.keep_start == 19.0
    assert plan.reasons == ("previous_life", "deploy_screen")


def test_a_late_second_death_anchors_on_it_wherever_it_ends():
    events = [_span("down", 2.0, 4.0), _span("deploy", 6.0, 9.0), _kill(12.0),
              _span("down", 26.0, 28.0), _span("deploy", 30.0, 36.0), _kill(40.0)]
    plan = plan_junk_cut(events, 45.0, _verdict(45.0))
    assert isinstance(plan, JunkCut)
    assert (plan.keep_start, plan.keep_end) == (30.0, 45.0)
    # Unsure still means no cut: a best frame in the earlier life vetoes it all.
    assert plan_junk_cut(events, 45.0, {"best_frame_ts": 12.0}) == NoCut("best_frame_in_cut")


def test_a_black_only_block_with_no_play_after_it_is_not_a_head_sequence():
    # A killcam fade with the deploy screen unread: nothing affirms a respawn, so the
    # head stays, and the trailing-death rule reads the down instead.
    events = [_kill(5.0), _span("down", 30.0, 32.0), _span("black", 34.0, 35.0)]
    plan = plan_junk_cut(events, 45.0, {"best_frame_ts": 5.0})
    assert isinstance(plan, JunkCut)
    assert (plan.keep_start, plan.keep_end) == (0.0, 32.5)
    assert plan.reasons == ("trailing_death",)
    dark_open = [_span("black", 0.0, 12.0)]
    assert plan_junk_cut(dark_open, 20.0, _verdict(20.0)) == NoCut("no_junk")


def test_a_black_only_block_followed_by_the_owners_play_is_cut_however_late():
    events = [_kill(5.0), _span("down", 30.0, 32.0), _span("black", 34.0, 35.0), _kill(40.0)]
    plan = plan_junk_cut(events, 45.0, _verdict(45.0))
    assert isinstance(plan, JunkCut)
    assert plan.keep_start == 35.0  # resume 35.5 - 0.5
    assert plan.reasons == ("previous_life", "black_screen")


def test_a_black_only_sequence_keeps_half_a_second_before_the_resume():
    events = [_span("down", 3.0, 6.0), _span("black", 8.0, 10.0), _kill(15.0)]
    plan = plan_junk_cut(events, 30.0, _verdict(30.0))
    assert isinstance(plan, JunkCut)
    assert plan.keep_start == 10.0  # resume 10.5 - 0.5
    assert plan.reasons == ("previous_life", "black_screen")


def test_a_dead_time_head_cuts_half_a_second_before_its_last_junk_frame():
    events = [_span("deploy", 0.0, 6.0), _span("black", 6.5, 6.5), _kill(12.0)]
    plan = plan_junk_cut(events, 20.0, _verdict(20.0))
    assert isinstance(plan, JunkCut)
    assert plan.keep_start == 6.0
    assert plan.reasons == ("dead_time", "deploy_screen")


def test_a_late_ending_dead_time_head_is_cut_like_an_early_one():
    events = [_span("deploy", 0.0, 13.0), _kill(15.0)]
    plan = plan_junk_cut(events, 20.0, _verdict(20.0))
    assert isinstance(plan, JunkCut)
    assert plan.keep_start == 12.5


def test_an_opening_comedy_death_with_the_best_frame_in_the_head_is_not_cut():
    events = [_span("down", 1.0, 3.0), _span("black", 5.0, 5.5), _span("deploy", 6.0, 9.0),
              _kill(20.0)]
    verdict = {"best_frame_ts": 2.0, "segments": []}
    assert plan_junk_cut(events, 30.0, verdict) == NoCut("best_frame_in_cut")


@pytest.mark.parametrize("best", [None, "12", True])
def test_a_missing_best_frame_means_no_head_cut(best):
    verdict = {"best_frame_ts": best, "segments": []}
    assert plan_junk_cut(DEATH_307, 45.4, verdict) == NoCut("no_best_frame_ts")
    assert plan_junk_cut(DEATH_307, 45.4, None) == NoCut("no_best_frame_ts")


def test_the_best_frame_gate_accepts_exactly_the_keep_start():
    assert isinstance(plan_junk_cut(DEATH_307, 45.4, {"best_frame_ts": 11.0}), JunkCut)
    assert plan_junk_cut(DEATH_307, 45.4, {"best_frame_ts": 10.9}) == NoCut("best_frame_in_cut")


@pytest.mark.parametrize("seg", [(0.0, 8.0), (8.0, 20.0), (11.4, 20.0)])
def test_verdict_segments_never_gate_a_cut(seg):
    # Pass-1 segments narrate the whole clip, junk included (307: "0–8 s goes down").
    verdict = {"best_frame_ts": 30.0, "segments": [{"start": seg[0], "end": seg[1], "text": "x"}]}
    plan = plan_junk_cut(DEATH_307, 45.4, verdict)
    assert isinstance(plan, JunkCut)
    assert plan.keep_start == 11.0


TAIL = [_kill(10.0), _span("down", 38.0, 41.0),
        {"t": 38.5, "kind": "kill", "owner_killer": False, "owner_victim": True,
         "pre_existing": False},
        _kill(39.0, owner=False), _span("black", 43.0, 45.0)]


def test_a_trailing_death_is_cut_two_and_a_half_seconds_after_the_down():
    plan = plan_junk_cut(TAIL, 45.0, {"best_frame_ts": 10.0, "segments": []})
    assert isinstance(plan, JunkCut)
    assert (plan.keep_start, plan.keep_end) == (0.0, 40.5)
    assert plan.tail_cut_s == 4.5
    assert plan.reasons == ("trailing_death",)


def test_a_trailing_down_under_three_seconds_is_not_cut():
    events = [_kill(10.0), _span("down", 42.5, 45.0)]
    assert plan_junk_cut(events, 45.0, _verdict(45.0)) == NoCut("no_junk")


def test_a_mid_clip_revive_with_nothing_after_it_is_not_a_tail_cut():
    # The down ends at 8 s and the owner plays on to 40 s: no killcam black, no down to
    # the end, so nothing says this life ended.
    events = [{"t": 5.0, "t_end": 8.0, "kind": "down"}]
    assert plan_junk_cut(events, 40.0, {"best_frame_ts": 4.0}) == NoCut("no_junk")


def test_a_down_running_to_the_clip_end_is_a_trailing_death():
    events = [_kill(10.0), _span("down", 36.0, 39.5)]
    plan = plan_junk_cut(events, 40.0, {"best_frame_ts": 10.0})
    assert isinstance(plan, JunkCut)
    assert (plan.keep_start, plan.keep_end) == (0.0, 38.5)
    assert plan.reasons == ("trailing_death",)


def test_a_trailing_down_followed_by_play_is_not_cut():
    events = [*TAIL, {"t": 42.0, "kind": "label", "text": "REVIVED"}]
    assert plan_junk_cut(events, 45.0, {"best_frame_ts": 10.0}) == NoCut("no_junk")


def test_a_banner_after_the_last_down_never_blocks_the_trailing_death_cut():
    # A squadmate's DOWNED banner while the owner is dead is stakes text, not play.
    events = [{"t": 2.0, "kind": "label", "text": "KILL"}, _span("down", 30.0, 45.0),
              {"t": 33.0, "t_end": 35.0, "kind": "banner", "text": "REDFOX13 DOWNED"}]
    plan = plan_junk_cut(events, 45.0, {"best_frame_ts": 2.0})
    assert isinstance(plan, JunkCut)
    assert (plan.keep_start, plan.keep_end) == (0.0, 32.5)
    assert plan.reasons == ("trailing_death",)


@pytest.mark.parametrize("text", ["SQUAD WIPE", "VICTORY IS IMMINENT", "DEFEAT IS IMMINENT",
                                  "LAST SQUAD MEMBER ALIVE", "30 SECONDS LEFT"])
def test_a_stakes_banner_after_the_last_down_blocks_the_trailing_death_cut(text):
    # A stakes banner after the owner's death may be the payoff (precision over recall).
    events = [{"t": 2.0, "kind": "label", "text": "KILL"}, _span("down", 30.0, 45.0),
              {"t": 33.0, "t_end": 35.0, "kind": "banner", "text": text}]
    assert plan_junk_cut(events, 45.0, {"best_frame_ts": 2.0}) == NoCut("no_junk")


@pytest.mark.parametrize(("start", "end"), [(30.0, 32.0), (28.0, 30.0), (27.0, 31.5)])
def test_a_stakes_banner_showing_when_the_last_down_starts_blocks_the_trailing_death_cut(
        start, end):
    # Same frame as the down, or begun before it and still showing on its first frame.
    events = [{"t": 2.0, "kind": "label", "text": "KILL"}, _span("down", 30.0, 45.0),
              {"t": start, "t_end": end, "kind": "banner", "text": "SQUAD WIPE"}]
    assert plan_junk_cut(events, 45.0, {"best_frame_ts": 2.0}) == NoCut("no_junk")


@pytest.mark.parametrize(("start", "end"), [(30.0, 32.0), (27.0, 31.5)])
def test_a_death_banner_showing_when_the_last_down_starts_never_blocks(start, end):
    events = [{"t": 2.0, "kind": "label", "text": "KILL"}, _span("down", 30.0, 45.0),
              {"t": start, "t_end": end, "kind": "banner", "text": "REDFOX13 DOWNED"}]
    plan = plan_junk_cut(events, 45.0, {"best_frame_ts": 2.0})
    assert isinstance(plan, JunkCut) and plan.reasons == ("trailing_death",)


def test_a_stakes_banner_that_ended_before_the_last_down_never_blocks():
    events = [{"t": 2.0, "kind": "label", "text": "KILL"}, _span("down", 30.0, 45.0),
              {"t": 20.0, "t_end": 29.5, "kind": "banner", "text": "SQUAD WIPE"}]
    plan = plan_junk_cut(events, 45.0, {"best_frame_ts": 2.0})
    assert isinstance(plan, JunkCut) and plan.reasons == ("trailing_death",)


def test_a_dead_banner_after_the_last_down_never_blocks_the_trailing_death_cut():
    events = [{"t": 2.0, "kind": "label", "text": "KILL"}, _span("down", 30.0, 45.0),
              {"t": 33.0, "t_end": 35.0, "kind": "banner", "text": "REDFOX13 DEAD"}]
    plan = plan_junk_cut(events, 45.0, {"best_frame_ts": 2.0})
    assert isinstance(plan, JunkCut) and plan.reasons == ("trailing_death",)


def test_a_banner_inside_a_previous_life_never_blocks_the_head_cut():
    events = [*DEATH_307,
              {"t": 5.0, "t_end": 9.0, "kind": "banner", "text": "LAST SQUAD MEMBER ALIVE"}]
    plan = plan_junk_cut(events, 45.0, _verdict(45.0))
    assert plan == plan_junk_cut(DEATH_307, 45.0, _verdict(45.0))
    assert isinstance(plan, JunkCut) and plan.keep_start == 11.0


def test_a_trailing_death_with_a_deploy_after_it_is_not_a_tail_cut():
    events = [_kill(10.0), _span("down", 38.0, 40.0), _span("deploy", 42.0, 45.0)]
    assert plan_junk_cut(events, 45.0, {"best_frame_ts": 10.0}) == NoCut("no_junk")


@pytest.mark.parametrize(("best", "reason"), [(60.0, "best_frame_in_cut"),
                                             (-1.0, "best_frame_in_cut"),
                                             (float("inf"), "no_best_frame_ts"),
                                             (float("nan"), "no_best_frame_ts")])
def test_a_best_frame_outside_the_clip_never_passes_the_gate(best, reason):
    assert plan_junk_cut(DEATH_307, 45.4, {"best_frame_ts": best}) == NoCut(reason)


def test_the_tail_gate_needs_the_best_frame_inside_the_kept_span():
    assert plan_junk_cut(TAIL, 45.0, {"best_frame_ts": 42.0}) == NoCut("best_frame_in_cut")
    assert plan_junk_cut(TAIL, 45.0, {"segments": []}) == NoCut("no_best_frame_ts")


def test_a_guard_on_the_tail_never_falls_back_to_the_head_cut_alone():
    events = [*DEATH_307[:-1], _kill(26.0), _span("down", 38.0, 41.0), _span("black", 43.0, 45.0)]
    assert isinstance(plan_junk_cut(events, 45.0, {"best_frame_ts": 30.0}), JunkCut)
    # The best frame in the tail vetoes the whole cut, the head's included.
    assert plan_junk_cut(events, 45.0, {"best_frame_ts": 42.0}) == NoCut("best_frame_in_cut")


def test_a_kept_span_under_five_seconds_is_not_cut():
    events = [_span("deploy", 0.0, 4.0), _kill(6.0)]
    assert plan_junk_cut(events, 8.0, _verdict(8.0)) == NoCut("kept_too_short")


def test_junk_running_to_the_end_is_not_a_head_sequence():
    events = [_kill(3.0), _span("down", 30.0, 33.0), _span("black", 35.0, 36.0),
              _span("deploy", 37.0, 45.0)]
    assert plan_junk_cut(events, 45.0, _verdict(45.0)) == NoCut("no_junk")


def test_empty_events_and_a_bad_duration():
    assert plan_junk_cut([], 45.0, _verdict(45.0)) == NoCut("no_junk")
    assert plan_junk_cut(DEATH_307, None, _verdict(45.0)) == NoCut("no_duration")


def test_the_record_guards():
    good = {"version": RECORD_VERSION, "fps": 2.0, "events": DEATH_307}
    assert isinstance(plan_for_record(good, 45.4, _verdict(45.4)), JunkCut)
    assert plan_for_record(None, 45.4, _verdict(45.4)) == NoCut("hud_missing")
    errored = {**good, "error": "hud_timeout"}
    assert plan_for_record(errored, 45.4, _verdict(45.4)) == NoCut("hud_error", "hud_timeout")
    other = {**good, "version": RECORD_VERSION + 1}
    assert plan_for_record(other, 45.4, _verdict(45.4)) == NoCut("hud_version")
    empty = {"version": RECORD_VERSION, "fps": 2.0, "events": []}
    assert plan_for_record(empty, 45.4, _verdict(45.4)) == NoCut("no_junk")


# --- the stage, the copy and the clocks ----------------------------------------------


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(User(gamertag="redfox13", real_name="Sam", tz="America/Los_Angeles",
                   resilio_folder="orion"))
        s.add(Game(name="Battlefield 6"))
        s.commit()
    monkeypatch.setattr(auto_edit, "engine", engine)
    return engine


@pytest.fixture
def settings(tmp_path) -> Settings:
    s = Settings(auto_edit_enabled=True, media_root=tmp_path / "media")
    s.ensure_dirs()
    return s


def _clip(engine, settings: Settings, **kw) -> int:
    fields: dict[str, Any] = {
        "owner_user_id": 1, "game_id": 1, "original_filename": "bf6.mp4",
        "original_path": "/drop/bf6.mp4", "status": ClipStatus.READY,
        "detection_json": {"best_frame_ts": 31.2, "segments": []},
        "hud_events_json": {"version": RECORD_VERSION, "fps": 2.0, "events": DEATH_307},
        "duration_s": 45.4,
    } | kw
    with Session(engine) as s:
        clip = Clip(**fields)
        s.add(clip)
        s.commit()
        s.refresh(clip)
        clip_id = not_none(clip.id)
        rendition = settings.renditions_dir / f"{clip_id}.mp4"
        rendition.write_bytes(b"rendition")
        clip.web_rendition_path = str(rendition)
        clip.thumbnail_path = str(settings.thumbnails_dir / f"{clip_id}.jpg")
        s.add(clip)
        s.commit()
    return clip_id


def _get(engine, clip_id: int) -> Clip:
    with Session(engine) as s:
        return not_none(s.get(Clip, clip_id))


@pytest.fixture
def renders(monkeypatch):
    """Stub the span render and the poster recut; record their calls."""
    calls: dict[str, list] = {"span": [], "poster": []}

    def _span(clip_id, start, end, settings):
        calls["span"].append((clip_id, start, end))
        out = settings.edited_dir / f"{clip_id}.mp4"
        out.write_bytes(b"copy")
        return ProcessResult(out, settings.thumbnails_dir / f"{clip_id}.jpg",
                             round(end - start, 2), False, None)

    monkeypatch.setattr(process, "process_span", _span)
    monkeypatch.setattr(process, "cut_thumbnail",
                        lambda src, dest, dur, at=None, **k: calls["poster"].append((src, at)))
    return calls


def test_the_stage_cuts_307s_previous_life_into_an_edited_copy(db, settings, renders):
    clip_id = _clip(db, settings)
    edit = not_none(run_auto_edit(clip_id, settings))
    clip = _get(db, clip_id)
    copy = settings.edited_dir / f"{clip_id}.mp4"
    assert renders["span"] == [(clip_id, 11.0, 45.4)]
    assert clip.web_rendition_path == str(copy)
    assert clip.edit_json == edit
    assert edit["mode"] == "auto"
    assert (edit["keep_start"], edit["keep_end"]) == (11.0, 45.4)
    assert (edit["head_cut_s"], edit["tail_cut_s"]) == (11.0, 0.0)
    assert edit["reasons"] == ["previous_life", "deploy_screen"]
    assert edit["copy_path"] == str(copy)
    assert edit["copy_duration_s"] == 34.4
    assert edit["applied_at"]
    # The poster moves to best_frame_ts in copy time; the source stays the source.
    assert renders["poster"] == [(copy, pytest.approx(20.2))]
    assert clip.duration_s == 45.4
    assert (settings.renditions_dir / f"{clip_id}.mp4").read_bytes() == b"rendition"


def test_the_stage_is_idempotent(db, settings, renders):
    clip_id = _clip(db, settings)
    run_auto_edit(clip_id, settings)
    assert run_auto_edit(clip_id, settings) is None
    assert len(renders["span"]) == 1


@pytest.mark.parametrize(("kw", "reason"), [
    ({"hud_events_json": None}, "hud_missing"),
    ({"detection_json": {"error": "dgx_unreachable"}}, "no_verdict"),
    ({"game_id": None}, "no_hud_game"),
    ({"detection_json": {"best_frame_ts": 5.0, "segments": []}}, "best_frame_in_cut"),
])
def test_every_no_cut_run_writes_the_tombstone(db, settings, renders, kw, reason):
    clip_id = _clip(db, settings, **kw)
    assert run_auto_edit(clip_id, settings) == {"version": 1, "skipped": reason}
    assert _get(db, clip_id).edit_json == {"version": 1, "skipped": reason}
    assert renders["span"] == []
    again = run_auto_edit(clip_id, settings)
    if reason in auto_edit.REEVALUATE_SKIPS:
        assert again == {"version": 1, "skipped": reason}  # re-evaluated, same answer
    else:
        assert again is None  # a final tombstone is never re-run
    assert renders["span"] == []


def test_a_hud_error_tombstone_names_the_hud_error_and_warns(db, settings, renders, caplog):
    record = {"version": RECORD_VERSION, "fps": 2.0, "events": DEATH_307, "error": "hud_timeout"}
    clip_id = _clip(db, settings, hud_events_json=record)
    tomb = {"version": 1, "skipped": "hud_error", "hud_error": "hud_timeout"}
    assert run_auto_edit(clip_id, settings) == tomb
    assert _get(db, clip_id).edit_json == tomb
    assert renders["span"] == []
    assert any(r.levelname == "WARNING" and f"clip {clip_id}" in r.getMessage()
               and "hud_timeout" in r.getMessage() for r in caplog.records)
    assert run_auto_edit(clip_id, settings) is None  # final, never re-run


@pytest.mark.parametrize(("kw", "fix"), [
    ({"detection_json": {"error": "dgx_unreachable"}},
     {"detection_json": {"best_frame_ts": 31.2, "segments": []}}),
    ({"hud_events_json": None},
     {"hud_events_json": {"version": RECORD_VERSION, "fps": 2.0, "events": DEATH_307}}),
])
def test_a_no_verdict_or_no_log_tombstone_is_cut_once_the_retry_fixes_it(
    db, settings, renders, kw, fix
):
    # The reconcile's detection retry runs _auto_edit after _detect: a verdict that
    # arrives later (or a HUD log) turns the tombstone into a real cut, once.
    clip_id = _clip(db, settings, **kw)
    assert not_none(run_auto_edit(clip_id, settings))["skipped"] in auto_edit.REEVALUATE_SKIPS
    with Session(db) as s:
        clip = not_none(s.get(Clip, clip_id))
        for key, value in fix.items():
            setattr(clip, key, value)
        s.add(clip)
        s.commit()
    edit = not_none(run_auto_edit(clip_id, settings))
    assert edit["mode"] == "auto" and edit["keep_start"] == 11.0
    assert run_auto_edit(clip_id, settings) is None  # the cut is final
    assert len(renders["span"]) == 1


def test_a_disabled_stage_writes_nothing(db, settings, renders):
    # Flags off is identical behavior: no DB write, and the clip stays eligible for a
    # later run once the stage is enabled.
    clip_id = _clip(db, settings)
    off = Settings(auto_edit_enabled=False, media_root=settings.media_root)
    assert run_auto_edit(clip_id, off) is None
    assert _get(db, clip_id).edit_json is None
    assert renders["span"] == []
    assert not_none(run_auto_edit(clip_id, settings))["mode"] == "auto"


def test_a_failure_after_the_copy_committed_keeps_the_copy_record(db, settings, renders,
                                                                  monkeypatch):
    clip_id = _clip(db, settings)

    def _boom(*a, **k):
        raise RuntimeError("proposal write failed")

    monkeypatch.setattr(auto_edit, "_attach_proposal", _boom)
    edit = not_none(run_auto_edit(clip_id, settings))
    clip = _get(db, clip_id)
    assert clip.edit_json == edit
    assert edit["mode"] == "auto" and edit["copy_path"] == clip.web_rendition_path
    assert edit["error"] == "auto_edit_failed"
    assert auto_edit.live_copy(clip)
    assert analysis_rendition_path(clip, settings) == settings.renditions_dir / f"{clip_id}.mp4"
    assert run_auto_edit(clip_id, settings) is None  # final


def test_a_clip_replaced_during_the_render_gets_no_edit(db, settings, renders, monkeypatch):
    # The clip is deleted and its id reused by ingest while the copy renders.
    clip_id = _clip(db, settings)
    real_span = process.process_span

    def _span(cid, start, end, s):
        made = real_span(cid, start, end, s)
        with Session(db) as session:
            clip = not_none(session.get(Clip, cid))
            clip.original_filename = "another capture.mp4"
            session.add(clip)
            session.commit()
        return made

    monkeypatch.setattr(process, "process_span", _span)
    assert run_auto_edit(clip_id, settings) is None
    clip = _get(db, clip_id)
    assert clip.edit_json is None
    assert clip.web_rendition_path == str(settings.renditions_dir / f"{clip_id}.mp4")
    assert not (settings.edited_dir / f"{clip_id}.mp4").exists()
    assert renders["poster"] == []


# --- D4: automatic cuts only before publication (auto-editor 8.4) -------------------


@pytest.fixture
def refreshed(monkeypatch) -> list[int]:
    from squadcam_backend import export_slack

    calls: list[int] = []
    monkeypatch.setattr(export_slack, "refresh_dm_card", lambda cid, **k: calls.append(cid))
    return calls


@pytest.mark.parametrize("edit_json", [None, {"version": 1, "skipped": "no_verdict"},
                                       {"version": 1, "skipped": "hud_missing"}])
def test_a_published_clip_is_never_cut_but_gets_its_late_proposal(db, settings, renders,
                                                                refreshed, edit_json):
    # A junk-cut log (DEATH_307) and a sure story cut from a late verdict (the +1 h
    # retry or the backlog grind), on a clip the clan may already have seen uncut.
    clip_id = _clip(db, settings, edit_json=edit_json, published_at=utcnow(),
                    detection_json={"best_frame_ts": 38.9, "segments": [],
                                    "edit_proposal": _PROPOSED})
    edit = not_none(run_auto_edit(clip_id, settings))
    assert edit["skipped"] == "published"
    assert edit["proposal"]["decision"] == "pending"
    assert (edit["proposal"]["keep_start"], edit["proposal"]["keep_end"]) == (35.0, 45.4)
    clip = _get(db, clip_id)
    assert clip.edit_json == edit
    assert clip.web_rendition_path == str(settings.renditions_dir / f"{clip_id}.mp4")
    assert renders["span"] == [] and renders["poster"] == []
    assert refreshed == [clip_id]  # the DM card shows the late proposal (Q3)
    assert run_auto_edit(clip_id, settings) is None  # final


def test_a_published_clip_keeps_its_decided_proposal_and_refreshes_nothing(
        db, settings, renders, refreshed):
    rejected = {"keep_start": 30.0, "keep_end": 45.0, "decision": "rejected"}
    clip_id = _clip(db, settings, published_at=utcnow(),
                    edit_json={"version": 1, "skipped": "hud_missing", "mode": None,
                               "proposal": rejected},
                    detection_json={"best_frame_ts": 38.9, "segments": [],
                                    "edit_proposal": _PROPOSED})
    edit = not_none(run_auto_edit(clip_id, settings))
    assert edit == {"version": 1, "skipped": "published", "mode": None, "proposal": rejected}
    assert renders["span"] == [] and refreshed == []


@pytest.mark.parametrize("legacy", ["already_dmed", "owner_seen"])
def test_a_legacy_seen_tombstone_stays_final(db, settings, renders, legacy):
    clip_id = _clip(db, settings, edit_json={"version": 1, "skipped": legacy})
    assert run_auto_edit(clip_id, settings) is None
    assert renders["span"] == []


def test_the_reconcile_refreshes_the_card_when_a_late_proposal_attaches(
        db, settings, renders, refreshed, monkeypatch):
    # worker._detect_one_pending on a published clip: the retry's verdict carries a
    # story cut, the stage attaches it without cutting, and the DM card is re-rendered.
    from squadcam_backend import worker

    on = settings.model_copy(update={"detect_enabled": True,
                                     "dgx_base_url": "http://dgx.test"})
    monkeypatch.setattr(worker, "engine", db)
    monkeypatch.setattr(worker, "get_settings", lambda: on)
    monkeypatch.setattr(worker, "_export", lambda cid: pytest.fail("must not DM again"))
    clip_id = _clip(db, settings, published_at=utcnow(), detection_attempted_at=utcnow(),
                    detection_retry_count=2,
                    detection_next_retry_at=utcnow() - timedelta(seconds=1),
                    detection_json={"error": "dgx_unreachable"},
                    edit_json={"version": 1, "skipped": "no_verdict"})

    def _detect(cid):  # the +1 h retry lands a verdict with a story cut
        with Session(db) as s:
            clip = not_none(s.get(Clip, cid))
            clip.detection_json = {"best_frame_ts": 38.9, "segments": [],
                                   "edit_proposal": _PROPOSED}
            clip.detection_next_retry_at = None
            s.add(clip)
            s.commit()

    monkeypatch.setattr(worker, "_detect", _detect)
    assert worker._detect_one_pending() is True
    assert refreshed == [clip_id]
    assert renders["span"] == []
    assert not_none(_get(db, clip_id).edit_json)["skipped"] == "published"


def test_a_proposal_apply_is_never_blocked_by_its_own_request(db, settings, renders):
    from squadcam_backend.models import ClipEditRequest, Export, ExportStatus

    clip_id = _clip(db, settings)
    with Session(db) as s:
        s.add(Export(clip_id=clip_id, target="slack", status=ExportStatus.DM_SENT))
        s.add(ClipEditRequest(clip_id=clip_id, original_filename="bf6.mp4", kind="auto_edit",
                              source="slack"))
        s.commit()
    edit = auto_edit.render_copy(clip_id, 35.0, 45.4, mode="proposal", reasons=["story"],
                                 settings=settings)
    assert edit["mode"] == "proposal"
    assert _get(db, clip_id).web_rendition_path == str(settings.edited_dir / f"{clip_id}.mp4")


def test_a_decision_made_during_the_stage_is_not_reverted(db, settings, renders, monkeypatch):
    pending = {"keep_start": 30.0, "keep_end": 45.0, "decision": "pending"}
    clip_id = _clip(db, settings, hud_events_json=None,
                    edit_json={"version": 1, "skipped": "hud_missing", "mode": None,
                               "proposal": pending})

    def _plan(record, duration, verdict):
        # A web Keep whole lands between the stage's snapshot and its write.
        with Session(db) as s:
            clip = not_none(s.get(Clip, clip_id))
            clip.edit_json = {**(clip.edit_json or {}),
                              "proposal": {**pending, "decision": "rejected"}}
            s.add(clip)
            s.commit()
        return NoCut("hud_missing")

    monkeypatch.setattr(auto_edit, "plan_for_record", _plan)
    edit = not_none(run_auto_edit(clip_id, settings))
    assert edit["proposal"]["decision"] == "rejected"
    assert _get(db, clip_id).edit_json == edit


def test_undo_and_clear_never_unlink_a_copy_outside_the_edited_dir(db, settings, renders,
                                                                  tmp_path):
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"not ours")
    for fn in (undo_copy, auto_edit.clear_edit):
        clip_id = _clip(db, settings, edit_json={"version": 1, "mode": "auto",
                                                 "keep_start": 11.0, "keep_end": 45.4,
                                                 "copy_path": str(outside)})
        with Session(db) as s:
            clip = not_none(s.get(Clip, clip_id))
            clip.web_rendition_path = str(outside)
            s.add(clip)
            s.commit()
        assert fn(clip_id, settings) is not None
        assert outside.read_bytes() == b"not ours"


def test_a_render_failure_is_recorded_and_never_raises(db, settings, monkeypatch):
    clip_id = _clip(db, settings)

    def _boom(*a, **k):
        raise RuntimeError("ffmpeg span encode failed: nope")

    monkeypatch.setattr(process, "process_span", _boom)
    edit = not_none(run_auto_edit(clip_id, settings))
    assert edit["error"] == "auto_edit_failed"
    assert edit["error_detail"]["type"] == "RuntimeError"
    clip = _get(db, clip_id)
    assert clip.edit_json == edit
    assert clip.web_rendition_path == str(settings.renditions_dir / f"{clip_id}.mp4")


def test_a_best_frame_just_past_a_snapped_edge_recuts_the_poster_at_that_edge(
    db, settings, renders
):
    # 296: "to the end" snaps to 45.0 while the best frame is 45.1.
    clip_id = _clip(db, settings, detection_json={"best_frame_ts": 45.1})
    render_copy(clip_id, 38.0, 45.0, mode="proposal", reasons=["story"], settings=settings)
    assert renders["poster"] == [(settings.edited_dir / f"{clip_id}.mp4", pytest.approx(7.0))]


def test_render_copy_keeps_an_existing_proposal(db, settings, renders):
    proposal = {"keep_start": 30.0, "keep_end": 45.0, "decision": "pending"}
    clip_id = _clip(db, settings, edit_json={"version": 1, "mode": None, "proposal": proposal})
    edit = render_copy(clip_id, 30.0, 45.0, mode="proposal", reasons=["story"],
                       settings=settings)
    assert edit["proposal"] == proposal
    assert edit["mode"] == "proposal"


def test_undo_copy_serves_the_untouched_rendition_again(db, settings, renders):
    clip_id = _clip(db, settings)
    run_auto_edit(clip_id, settings)
    copy = settings.edited_dir / f"{clip_id}.mp4"
    rendition = settings.renditions_dir / f"{clip_id}.mp4"
    edit = not_none(undo_copy(clip_id, settings))
    clip = _get(db, clip_id)
    assert clip.web_rendition_path == str(rendition)
    assert not copy.exists()
    assert edit["undone_at"] and edit["copy_path"] is None and edit["mode"] is None
    assert edit["keep_start"] == 11.0  # the record of what was cut stays
    assert renders["poster"][-1] == (rendition, 31.2)
    assert undo_copy(clip_id, settings) is None


def test_render_copy_persists_copy_process_from_process_span_and_undo_and_clear_drop_it(
    db, settings, monkeypatch
):
    import subprocess

    clip_id = _clip(db, settings)
    monkeypatch.setattr(process, "_select_encoder", lambda hw: "qsv")
    monkeypatch.setattr(process, "probe_duration", lambda path: 34.4)
    monkeypatch.setattr(process, "cut_thumbnail", lambda *a, **k: None)

    def _run(cmd, **kwargs):
        if "h264_qsv" in cmd:
            raise subprocess.CalledProcessError(1, cmd, stderr="qsv span fail")
        from pathlib import Path

        Path(cmd[-1]).write_bytes(b"copy")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(process.subprocess, "run", _run)

    edit = not_none(run_auto_edit(clip_id, settings))
    cp = edit["copy_process"]
    assert cp["version"] == 1
    assert cp["encoder"] == "libx264"
    assert cp["selected"] == "qsv"
    assert "tonemapped" not in cp and "color_transfer" not in cp
    assert len(cp["fallbacks"]) == 1
    assert cp["fallbacks"][0]["kind"] == "encode_failed"
    assert cp["fallbacks"][0]["encoder"] == "qsv"
    assert "qsv span fail" in cp["fallbacks"][0]["detail"]["stderr"]

    undone = not_none(undo_copy(clip_id, settings))
    assert "copy_process" not in undone

    # Re-render and verify clear_edit also drops copy_process.
    rendered = render_copy(
        clip_id, 11.0, 45.4, mode="auto", reasons=["previous_life"], settings=settings
    )
    assert "copy_process" in rendered
    cleared = not_none(auto_edit.clear_edit(clip_id, settings))
    assert "copy_process" not in cleared


@pytest.mark.parametrize("bad", [True, float("nan"), float("inf"), "31.2"])
def test_undo_copy_recuts_no_poster_for_a_non_finite_best_frame(db, settings, renders, bad):
    clip_id = _clip(db, settings)
    run_auto_edit(clip_id, settings)
    with Session(db) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.detection_json = {**(clip.detection_json or {}), "best_frame_ts": bad}
        s.add(clip)
        s.commit()
    before = len(renders["poster"])
    assert not_none(undo_copy(clip_id, settings))["undone_at"]
    assert len(renders["poster"]) == before


def test_a_poster_outside_the_media_root_is_never_recut(db, settings, renders, tmp_path):
    # A dev DB copied from prod stores the LIVE media root's absolute thumbnail_path:
    # rendering or undoing a copy must not write that poster.
    clip_id = _clip(db, settings)
    with Session(db) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.thumbnail_path = str(tmp_path / "live-media" / "thumbnails" / f"{clip_id}.jpg")
        s.add(clip)
        s.commit()
    render_copy(clip_id, 10.0, 40.0, mode="auto", reasons=["previous_life"], settings=settings)
    undo_copy(clip_id, settings)
    assert renders["poster"] == []


def test_the_two_clocks_convert_through_keep_start(db, settings, renders):
    clip_id = _clip(db, settings)
    plain = _get(db, clip_id)
    assert to_copy_time(plain, 5.0) == 5.0  # no copy, one clock
    render_copy(clip_id, 10.8, 45.4, mode="auto", reasons=["previous_life"], settings=settings)
    clip = _get(db, clip_id)
    assert to_source_time(5.0, head_cut_s(clip)) == pytest.approx(15.8)  # a note's "0:05"
    assert to_copy_time(clip, 15.8) == pytest.approx(5.0)


def test_analysis_reads_the_untouched_rendition(db, settings, renders):
    clip_id = _clip(db, settings)
    rendition = settings.renditions_dir / f"{clip_id}.mp4"
    assert analysis_rendition_path(_get(db, clip_id), settings) == rendition
    run_auto_edit(clip_id, settings)
    clip = _get(db, clip_id)
    assert clip.web_rendition_path != str(rendition)
    assert analysis_rendition_path(clip, settings) == rendition


# --- the story proposal (auto-editor Phase 2) ------------------------------------------

RAW_B = json.loads((FIXTURES / "proposals_raw_B.json").read_text())["answers"]


def _proposal_clip(clip: str, answer: dict, *, junk: bool = True) -> Clip:
    """A clip carrying a bench answer as its verdict's `edit_proposal` (normalized and
    snapped as detect does), and its junk cut at 2 fps as `edit_json` when `junk`."""
    duration = LABELS[clip]["duration"]
    events = subsample_2fps(not_none(_load(clip)))
    edit = None
    if junk:
        plan = plan_junk_cut(events, duration, _real_verdict(clip))
        assert isinstance(plan, JunkCut)
        edit = {"version": 1, "mode": "auto", "keep_start": plan.keep_start,
                "keep_end": plan.keep_end}
    return Clip(owner_user_id=1, original_filename="c.mp4", original_path="/c.mp4",
                duration_s=duration, edit_json=edit,
                detection_json={**_real_verdict(clip),
                                "edit_proposal": normalize_edit_proposal(answer, events,
                                                                         duration)})


@pytest.mark.parametrize("key", sorted(RAW_B))
def test_bench_answers_for_296_and_307_are_offered_as_story_cuts(key):
    clip, _ = key.split("/")
    answer = RAW_B[key]
    for junk in (True, False):
        offered = offer_proposal(_proposal_clip(clip, answer, junk=junk))
        assert isinstance(offered, Proposal)
        assert abs(offered.keep_start - float(answer["keep_start"])) <= 1.0  # snapped ≤ 1 s
        assert offered.story == answer["story"][:200]
        assert offered.story_type == "justifying_play"


def test_a_torn_proposal_is_never_offered():
    answer = {**RAW_B["307/1"], "edit_confidence": "torn"}
    assert offer_proposal(_proposal_clip("307", answer)) is None


def test_a_proposal_within_two_seconds_of_the_junk_cut_is_not_offered():
    # 307's junk cut keeps 11.0–45.4 at 2 fps; 12.5 differs by 1.5 s.
    answer = {**RAW_B["307/1"], "keep_start": 12.5, "keep_end": 45.4}
    assert offer_proposal(_proposal_clip("307", answer)) is None
    assert isinstance(offer_proposal(_proposal_clip("307", answer, junk=False)), Proposal)


def test_a_proposal_over_a_live_junk_copy_is_clamped_into_it():
    # A model "no cut" over 307's 11.0–45.4 copy would restore the junk on Apply.
    whole = {**RAW_B["307/1"], "keep_start": 0, "keep_end": 45.4}
    assert offer_proposal(_proposal_clip("307", whole)) is None
    head = {**RAW_B["307/1"], "keep_start": 0, "keep_end": 35.0}
    offered = not_none(offer_proposal(_proposal_clip("307", head)))
    assert (offered.keep_start, offered.keep_end) == (11.0, 35.5)  # 35.0 snapped to a HUD edge


@pytest.mark.parametrize("best", [20.0, None, float("nan"), True])
def test_a_proposal_excluding_the_best_frame_is_not_offered(best):
    # Apply would serve a copy whose poster (left at best_frame_ts) it doesn't contain.
    clip = Clip(owner_user_id=1, original_filename="c.mp4", original_path="/c.mp4",
                duration_s=45.4, detection_json={"best_frame_ts": best,
                                                 "edit_proposal": _PROPOSED})
    assert offer_proposal(clip) is None


def test_a_proposal_matching_the_whole_clip_is_not_offered():
    answer = {**RAW_B["307/1"], "keep_start": 0, "keep_end": 45.4}
    assert offer_proposal(_proposal_clip("307", answer, junk=False)) is None


def test_a_proposal_keeping_under_five_seconds_is_not_offered():
    answer = {**RAW_B["296/3"], "keep_start": 41.0}
    assert offer_proposal(_proposal_clip("296", answer)) is None


def test_a_proposal_missing_a_boundary_is_not_offered():
    answer = {k: v for k, v in RAW_B["296/3"].items() if k != "keep_end"}
    assert offer_proposal(_proposal_clip("296", answer)) is None


_PROPOSED = {"story": "bail-out into the RPG triple kill", "story_type": "justifying_play",
             "keep_start": 35.0, "keep_end": 45.4, "edit_confidence": "sure"}


def test_the_stage_attaches_a_pending_proposal_beside_the_junk_cut(db, settings, renders):
    clip_id = _clip(db, settings, detection_json={"best_frame_ts": 38.9, "segments": [],
                                                  "edit_proposal": _PROPOSED})
    edit = not_none(run_auto_edit(clip_id, settings))
    assert edit["mode"] == "auto" and edit["keep_start"] == 11.0
    assert edit["proposal"] == {"keep_start": 35.0, "keep_end": 45.4,
                                "story": _PROPOSED["story"], "story_type": "justifying_play",
                                "decision": "pending"}
    assert _get(db, clip_id).edit_json == edit
    assert len(renders["span"]) == 1  # the proposal is never applied


def test_a_no_cut_stage_still_offers_the_proposal_with_mode_null(db, settings, renders):
    # No HUD log blocks the junk cut; the story cut is still the owner's.
    clip_id = _clip(db, settings, hud_events_json=None,
                    detection_json={"best_frame_ts": 38.9, "segments": [],
                                    "edit_proposal": _PROPOSED})
    edit = not_none(run_auto_edit(clip_id, settings))
    assert edit["skipped"] == "hud_missing"
    assert edit["mode"] is None
    assert edit["proposal"]["decision"] == "pending"
    assert renders["span"] == []


def test_proposals_off_never_offers_a_stored_edit_proposal(db, settings, renders):
    # The verdict carries an edit_proposal from a run while proposals were on.
    settings.auto_edit_proposals = False
    clip_id = _clip(db, settings, detection_json={"best_frame_ts": 38.9, "segments": [],
                                                  "edit_proposal": _PROPOSED})
    edit = not_none(run_auto_edit(clip_id, settings))
    assert edit["mode"] == "auto" and "proposal" not in edit
    assert "proposal" not in not_none(_get(db, clip_id).edit_json)


def test_a_skipped_stage_offers_nothing(db, settings, renders):
    clip_id = _clip(db, settings, game_id=None,
                    detection_json={"best_frame_ts": 38.9, "edit_proposal": _PROPOSED})
    assert run_auto_edit(clip_id, settings) == {"version": 1, "skipped": "no_hud_game"}


# --- co-op (auto-editor 4.1) ---------------------------------------------------------

# Sam's 45.4 s angle (307's events) saved at T; Devon's 20 s partner saved 20.4 s
# earlier, so the partner covers Sam's 5.0–25.0 s: the group window.
_T = datetime(2026, 10, 13, 19, 29, 39)
_ATTEMPTED = datetime(2026, 10, 13, 19, 30)


def _partner(engine, settings: Settings, group: int, **kw) -> int:
    with Session(engine) as s:
        if s.get(User, 2) is None:
            s.add(User(gamertag="WolfRunner", real_name="Devon", tz="America/Los_Angeles",
                       resilio_folder="atlas"))
            s.commit()
    fields = {"owner_user_id": 2, "coop_group_id": group, "duration_s": 20.0,
              "capture_time_utc": _T - timedelta(seconds=20.4), "hud_events_json": None,
              "detection_json": {"best_frame_ts": 15.0, "segments": []},
              "detection_attempted_at": _ATTEMPTED} | kw
    return _clip(engine, settings, **fields)


def _group(engine) -> int:
    with Session(engine) as s:
        group = CoopGroup(game_id=1)
        s.add(group)
        s.commit()
        s.refresh(group)
        return not_none(group.id)


def _sam(engine, settings: Settings, group: int | None, **kw) -> int:
    return _clip(engine, settings, coop_group_id=group, capture_time_utc=_T,
                 detection_attempted_at=_ATTEMPTED, **kw)


def test_group_window_maps_the_shared_overlap_into_each_angles_own_time(db, settings):
    group = _group(db)
    sam = _sam(db, settings, group)
    devon = _partner(db, settings, group)
    members = [_get(db, sam), _get(db, devon)]
    assert group_window(members[0], members) == pytest.approx((5.0, 25.0), abs=1e-3)
    assert group_window(members[1], members) == pytest.approx((0.0, 20.0), abs=1e-3)
    # A stored AUDIO offset wins over the filename seed (the synced player's rule).
    members[1].sync_offset_s, members[1].sync_offset_source = 7.0, "AUDIO"
    assert group_window(members[0], members) == pytest.approx((7.0, 27.0), abs=1e-3)


def test_a_grouped_angles_junk_cut_is_clamped_to_cover_the_group_window(db, settings, renders):
    group = _group(db)
    sam = _sam(db, settings, group)
    devon = _partner(db, settings, group)

    edit = not_none(run_auto_edit(sam, settings))
    # 307's junk cut would keep 11.0–45.4; the partner's span starts at 5.0.
    assert renders["span"] == [(sam, 5.0, 45.4)]
    assert (edit["keep_start"], edit["keep_end"]) == (5.0, 45.4)
    assert edit["reasons"] == ["previous_life", "deploy_screen"]
    # The partner has no HUD log: no cut of its own, and the kept span covers the window.
    assert not_none(run_auto_edit(devon, settings))["skipped"] == "hud_missing"


def test_a_clamp_that_leaves_nothing_to_cut_tombstones(db, settings, renders):
    group = _group(db)
    sam = _sam(db, settings, group)
    _partner(db, settings, group, capture_time_utc=_T - timedelta(seconds=25.4))  # 0–20 s
    assert run_auto_edit(sam, settings) == {"version": 1, "skipped": "coop_window"}
    assert renders["span"] == []


@pytest.mark.parametrize("kw", [{"status": ClipStatus.PROCESSING},
                                {"detection_attempted_at": None}])
def test_a_group_with_an_angle_not_ready_or_undetected_gets_no_cut(db, settings, renders, kw):
    group = _group(db)
    sam = _sam(db, settings, group, detection_json={
        "best_frame_ts": 31.2, "segments": [], "edit_proposal": _PROPOSED})
    _partner(db, settings, group, **kw)
    assert run_auto_edit(sam, settings) == {"version": 1, "skipped": "coop_incomplete"}
    assert renders["span"] == []
    assert run_auto_edit(sam, settings) is None  # final, like every other skip


def test_a_later_arriving_partner_edits_alone(db, settings, renders):
    sam = _sam(db, settings, None)
    first = not_none(run_auto_edit(sam, settings))
    assert (first["keep_start"], first["keep_end"]) == (11.0, 45.4)

    group = _group(db)
    with Session(db) as s:
        clip = not_none(s.get(Clip, sam))
        clip.coop_group_id = group
        s.add(clip)
        s.commit()
    devon = _partner(db, settings, group, hud_events_json={
        "version": RECORD_VERSION, "fps": 2.0, "events": [_span("deploy", 0.0, 3.0)]})

    edit = not_none(run_auto_edit(devon, settings))
    # Devon's dead-time head (2.5 s) sits inside the window (0–20 s of his clip), so
    # the clamp leaves him whole; Sam's earlier cut is not re-edited.
    assert edit == {"version": 1, "skipped": "coop_window"}
    assert _get(db, sam).edit_json == first
    assert renders["span"] == [(sam, 11.0, 45.4)]


def test_a_proposal_is_widened_to_cover_the_group_window():
    clip = Clip(owner_user_id=1, original_filename="c.mp4", original_path="/c.mp4",
                duration_s=45.4, detection_json={"best_frame_ts": 38.9,
                                                 "edit_proposal": _PROPOSED})
    offered = not_none(offer_proposal(clip, (20.0, 40.0)))
    assert (offered.keep_start, offered.keep_end) == (20.0, 45.4)
    # Widened back to the whole clip, it is no longer worth offering.
    assert offer_proposal(clip, (0.5, 45.0)) is None


def test_the_trimmed_line_ignores_keep_end_rounding():
    # Found live (dev harness, 2026-10-14): keep_end is stored to 3 decimals, so a
    # 45.408229 s source read "Trimmed 0:00–0:11 and 0:45–0:45".
    clip = Clip(owner_user_id=1, original_filename="c.mp4", original_path="/c.mp4",
                duration_s=45.408229, web_rendition_path="/m/edited/1.mp4",
                edit_json={"keep_start": 11.0, "keep_end": 45.408, "mode": "auto",
                           "copy_path": "/m/edited/1.mp4",
                           "reasons": ["previous_life", "deploy_screen"]})
    assert auto_edit.trimmed_text(clip) == "Trimmed 0:00–0:11: previous life, deploy screen"


def test_a_manual_trim_drops_the_junk_undo_target(db, settings, renders):
    # D2's junk cut is source time like the proposal; the trim moved the source.
    clip_id = _clip(db, settings, detection_json={"best_frame_ts": 38.9, "segments": [],
                                                  "edit_proposal": _PROPOSED})
    run_auto_edit(clip_id, settings)  # junk cut 11.0–45.4 plus the pending proposal
    edit = auto_edit.render_copy(clip_id, 35.0, 45.4, mode="proposal", reasons=["story"],
                                 settings=settings)
    assert edit["junk"]["keep_start"] == 11.0
    assert auto_edit.undo_to(_get(db, clip_id)) == "junk"
    cleared = not_none(auto_edit.clear_edit(clip_id, settings))
    assert "junk" not in cleared and cleared["mode"] is None
    assert auto_edit.undo_to(_get(db, clip_id)) is None


def test_a_junk_undo_and_its_actor_survive_a_later_apply(db, settings, renders):
    # D3's label: Undo of a junk copy stamps the record; a later story Apply must not
    # drop it.
    clip_id = _clip(db, settings)
    auto_edit.render_copy(clip_id, 11.0, 45.4, mode="auto", reasons=["previous_life"],
                          settings=settings)
    auto_edit.undo_copy(clip_id, settings, by=7, source="web")
    with Session(db) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.edit_json = {**not_none(clip.edit_json), "proposal": {
            "keep_start": 20.0, "keep_end": 40.0, "decision": "pending"}}
        s.add(clip)
        s.commit()
    edit = auto_edit.render_copy(clip_id, 20.0, 40.0, mode="proposal", reasons=["story"],
                                 settings=settings)
    assert (edit["undone_by"], edit["undone_source"]) == (7, "web")
    assert edit["undone_at"]
