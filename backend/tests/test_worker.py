"""Worker tests (S3) — the queued -> processing -> ready/failed transitions.

`process_clip` is stubbed everywhere here: this suite asserts the DB state machine
and the deferred seams, not ffmpeg (that's test_process.py's slow test). Engine is
an in-memory StaticPool monkeypatched onto the module, same as the other suites.

Test list:
  - requeue_orphans resets processing -> queued and reports the count (0 when none)
  - _process_one claims the oldest queued clip, marks it ready, and records the
    rendition/thumbnail/duration
  - a raising process_clip marks the clip failed with a truncated error, and still
    reports that work was done
  - _process_one returns False when the queue is empty (and when only ready/failed
    clips exist)
  - the _export seam stays out of Slack unless SQUADCAM_SLACK_DM_ON_READY is on, and a
    Slack failure there is non-fatal
  - the READY flip seeds clip.title (C6a) from game + capture-time when the clip
    is titleless, and never overwrites a title that's already set
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from conftest import not_none
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from squadcam_backend import auto_edit, export_slack, worker
from squadcam_backend.config import Settings
from squadcam_backend.models import Clip, ClipStatus, Game, User, utcnow
from squadcam_backend.process import ProcessResult
from squadcam_backend.worker import (
    _detect_one_pending,
    _process_one,
    requeue_orphans,
)

DM_OFF = Settings(slack_dm_on_ready=False)
DM_ON = Settings(slack_dm_on_ready=True)

# Regression guard: requeue_orphans once built its log line from commit-expired
# instances after the Session closed (DetachedInstanceError), which killed the
# worker task at startup whenever an orphan existed — stalling the whole queue
# with no log line (caught + fixed 2026-08-21). The orphan-path tests below must
# run the log branch, not just the DB transition.


@pytest.fixture
def db(monkeypatch):
    """In-memory DB with one owner; the worker's engine points at it.

    Settings default to DM-off (production default) so a test that doesn't care
    about Slack can't accidentally reach it.
    """
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(User(
            gamertag="WolfRunner", real_name="Devon",
            tz="America/Los_Angeles", resilio_folder="Devon",
        ))
        s.commit()
    monkeypatch.setattr(worker, "engine", engine)
    monkeypatch.setattr(auto_edit, "engine", engine)
    monkeypatch.setattr(worker, "get_settings", lambda: DM_OFF)
    return engine


def _add_clip(engine, status: ClipStatus = ClipStatus.QUEUED, **kwargs) -> int:
    with Session(engine) as s:
        clip = Clip(
            owner_user_id=not_none(s.exec(select(User)).one().id),
            original_filename="Battlefield 6 2026.08.18 - 21.17.03.10.DVR.mp4",
            original_path="/drop/Devon/bf6.mp4",
            status=status,
            **kwargs,
        )
        s.add(clip)
        s.commit()
        s.refresh(clip)
        return not_none(clip.id)


def _get(engine, clip_id: int) -> Clip:
    with Session(engine) as s:
        return not_none(s.get(Clip, clip_id))


def _stub_process(monkeypatch, result=None, raises: Exception | None = None) -> MagicMock:
    """Patch worker.process_clip — never run real ffmpeg from this suite."""
    mock = MagicMock(
        side_effect=raises,
        return_value=result or ProcessResult(
            rendition_path=Path("/media/renditions/1.mp4"),
            thumbnail_path=Path("/media/thumbnails/1.jpg"),
            duration_s=12.5,
            tonemapped=False,
        ),
    )
    monkeypatch.setattr(worker, "process_clip", mock)
    return mock


# --- requeue_orphans ----------------------------------------------------------

def test_requeue_orphans_resets_processing_to_queued(db):
    orphan = _add_clip(db, ClipStatus.PROCESSING)

    assert requeue_orphans() == 1
    assert _get(db, orphan).status == ClipStatus.QUEUED


def test_requeue_orphans_returns_zero_when_there_are_none(db):
    _add_clip(db, ClipStatus.QUEUED)
    _add_clip(db, ClipStatus.READY)
    _add_clip(db, ClipStatus.FAILED)

    assert requeue_orphans() == 0


def test_requeue_orphans_leaves_other_states_alone(db):
    queued = _add_clip(db, ClipStatus.QUEUED)
    ready = _add_clip(db, ClipStatus.READY)
    failed = _add_clip(db, ClipStatus.FAILED)
    processing = _add_clip(db, ClipStatus.PROCESSING)

    assert requeue_orphans() == 1
    assert _get(db, queued).status == ClipStatus.QUEUED
    assert _get(db, ready).status == ClipStatus.READY
    assert _get(db, failed).status == ClipStatus.FAILED
    assert _get(db, processing).status == ClipStatus.QUEUED


def test_requeue_orphans_counts_every_orphan(db):
    ids = [_add_clip(db, ClipStatus.PROCESSING) for _ in range(3)]

    assert requeue_orphans() == 3
    assert all(_get(db, i).status == ClipStatus.QUEUED for i in ids)


# --- _process_one happy path --------------------------------------------------

def test_process_one_marks_the_clip_ready_with_its_outputs(db, monkeypatch):
    clip_id = _add_clip(db)
    _stub_process(monkeypatch)

    assert _process_one() is True

    clip = _get(db, clip_id)
    assert clip.status == ClipStatus.READY
    assert clip.web_rendition_path == "/media/renditions/1.mp4"
    assert clip.thumbnail_path == "/media/thumbnails/1.jpg"
    assert clip.duration_s == 12.5
    assert clip.error is None


def test_process_one_records_what_the_audio_mix_applied(db, monkeypatch):
    # `clips.audio_mix_json` is both the "why does this sound off" surface and the
    # audio backfill's completion signal, so the worker must persist it.
    clip_id = _add_clip(db)
    mix = {"version": 1, "mode": "matched", "mic_weight": 2.2646, "gain_db": -7.4}
    _stub_process(monkeypatch, result=ProcessResult(
        rendition_path=Path("/media/renditions/1.mp4"),
        thumbnail_path=Path("/media/thumbnails/1.jpg"),
        duration_s=12.5,
        tonemapped=False,
        audio_mix=mix,
    ))

    _process_one()

    assert _get(db, clip_id).audio_mix_json == mix


def test_process_one_records_process_json(db, monkeypatch):
    clip_id = _add_clip(db)
    proc = {
        "version": 1,
        "encoder": "qsv",
        "selected": "qsv",
        "tonemapped": False,
        "color_transfer": "bt709",
        "fallbacks": [],
    }
    _stub_process(
        monkeypatch,
        result=ProcessResult(
            rendition_path=Path("/media/renditions/1.mp4"),
            thumbnail_path=Path("/media/thumbnails/1.jpg"),
            duration_s=12.5,
            tonemapped=False,
            process=proc,
        ),
    )

    _process_one()

    assert _get(db, clip_id).process_json == proc


def test_process_one_hands_process_clip_the_original_path_and_id(db, monkeypatch):
    clip_id = _add_clip(db)
    mock = _stub_process(monkeypatch)

    _process_one()

    assert mock.call_args.args == (Path("/drop/Devon/bf6.mp4"), clip_id)


def test_process_one_claims_the_oldest_queued_clip_first(db, monkeypatch):
    first = _add_clip(db)
    second = _add_clip(db)
    _stub_process(monkeypatch)

    _process_one()

    assert _get(db, first).status == ClipStatus.READY
    assert _get(db, second).status == ClipStatus.QUEUED  # one clip per call


def test_the_clip_reads_as_processing_while_the_encode_runs(db, monkeypatch):
    # The intermediate mark is load-bearing: it's what keeps the clip out of the
    # next claim, and it's the state requeue_orphans repairs after an unclean stop.
    clip_id = _add_clip(db)
    seen = {}

    def spy(src, cid):
        with Session(db) as s:
            seen["status"] = not_none(s.get(Clip, cid)).status
        return ProcessResult(Path("/r/1.mp4"), Path("/t/1.jpg"), 12.5, False)

    monkeypatch.setattr(worker, "process_clip", spy)

    _process_one()

    assert seen["status"] == ClipStatus.PROCESSING
    assert _get(db, clip_id).status == ClipStatus.READY


def test_process_one_clears_a_previous_error_on_reclaim(db, monkeypatch):
    clip_id = _add_clip(db, error="ffmpeg fell over last time")
    _stub_process(monkeypatch)

    _process_one()

    assert _get(db, clip_id).error is None


# --- _process_one failure path ------------------------------------------------

def test_process_one_marks_the_clip_failed_and_still_reports_work(db, monkeypatch):
    clip_id = _add_clip(db)
    _stub_process(monkeypatch, raises=RuntimeError("ffmpeg encode failed: boom"))

    assert _process_one() is True  # work was done, even though it failed

    clip = _get(db, clip_id)
    assert clip.status == ClipStatus.FAILED
    assert clip.error == "ffmpeg encode failed: boom"
    assert clip.web_rendition_path is None


def test_a_failure_error_is_truncated_to_a_thousand_chars(db, monkeypatch):
    clip_id = _add_clip(db)
    _stub_process(monkeypatch, raises=RuntimeError("x" * 5000))

    _process_one()

    assert len(not_none(_get(db, clip_id).error)) == 1000


def test_a_failed_clip_is_not_reclaimed_by_the_next_pass(db, monkeypatch):
    _add_clip(db)
    _stub_process(monkeypatch, raises=RuntimeError("boom"))
    assert _process_one() is True

    assert _process_one() is False  # failed clips need an explicit requeue


# --- nothing to do ------------------------------------------------------------

def test_process_one_returns_false_on_an_empty_queue(db, monkeypatch):
    mock = _stub_process(monkeypatch)

    assert _process_one() is False
    mock.assert_not_called()


def test_process_one_ignores_clips_that_are_not_queued(db, monkeypatch):
    _add_clip(db, ClipStatus.READY)
    _add_clip(db, ClipStatus.PROCESSING)
    _add_clip(db, ClipStatus.FAILED)
    mock = _stub_process(monkeypatch)

    assert _process_one() is False
    mock.assert_not_called()


# --- the deferred export seam (D6/D10) ----------------------------------------

def test_export_seam_stays_out_of_slack_when_dm_on_ready_is_off(db, monkeypatch):
    _add_clip(db)
    _stub_process(monkeypatch)
    dm = MagicMock()
    monkeypatch.setattr(export_slack, "dm_owner", dm)

    _process_one()  # fixture settings are DM-off, the production default

    dm.assert_not_called()


def test_export_seam_dms_the_owner_when_dm_on_ready_is_on(db, monkeypatch):
    clip_id = _add_clip(db)
    _stub_process(monkeypatch)
    monkeypatch.setattr(worker, "get_settings", lambda: DM_ON)
    dm = MagicMock()
    monkeypatch.setattr(export_slack, "dm_owner", dm)

    _process_one()

    assert dm.call_args.args == (clip_id,)


def test_a_slack_failure_does_not_fail_the_clip(db, monkeypatch):
    # The DM is a courtesy; a Slack outage must not roll the clip back off ready.
    clip_id = _add_clip(db)
    _stub_process(monkeypatch)
    monkeypatch.setattr(worker, "get_settings", lambda: DM_ON)
    monkeypatch.setattr(export_slack, "dm_owner", MagicMock(side_effect=RuntimeError("slack down")))

    assert _process_one() is True
    assert _get(db, clip_id).status == ClipStatus.READY


# --- title seeding at the READY flip (C6a) --------------------------------------

def test_ready_flip_seeds_the_title_from_game_and_capture_time(db, monkeypatch):
    from datetime import UTC, datetime

    with Session(db) as s:
        s.add(Game(name="Battlefield 6", aliases=["Battlefield 6"]))
        s.commit()
        game_id = s.exec(select(Game)).one().id
    clip_id = _add_clip(
        db, game_id=game_id,
        capture_time_utc=datetime(2026, 8, 22, 4, 22, 4, tzinfo=UTC),
    )
    _stub_process(monkeypatch)

    _process_one()

    # Owner is America/Los_Angeles: 04:22 UTC is 21:22 the previous day.
    assert _get(db, clip_id).title == "Battlefield 6 · Aug 21, 21:22"


def test_ready_flip_leaves_an_already_titled_clip_alone(db, monkeypatch):
    clip_id = _add_clip(db, title="A title someone already set")
    _stub_process(monkeypatch)

    _process_one()

    assert _get(db, clip_id).title == "A title someone already set"


# --- reconcile retries (detection-fallback-resilience) ------------------------

DGX_ON = Settings(detect_enabled=True, dgx_base_url="http://dgx.test", slack_dm_on_ready=False)


def _detect_spy(monkeypatch, settings=DGX_ON):
    """Point the reconcile at a DGX-configured settings and capture _detect calls
    without running real detection."""
    monkeypatch.setattr(worker, "get_settings", lambda: settings)
    spy = MagicMock()
    monkeypatch.setattr(worker, "_detect", spy)
    return spy


def test_reconcile_retries_a_due_degraded_clip(db, monkeypatch):
    spy = _detect_spy(monkeypatch)
    clip_id = _add_clip(
        db, ClipStatus.READY,
        published_at=utcnow(), detection_attempted_at=utcnow(), detection_retry_count=1,
        detection_next_retry_at=utcnow() - timedelta(seconds=1),
    )
    assert _detect_one_pending() is True
    spy.assert_called_once_with(clip_id)


def test_reconcile_skips_a_retry_that_is_not_yet_due(db, monkeypatch):
    spy = _detect_spy(monkeypatch)
    _add_clip(
        db, ClipStatus.READY,
        published_at=utcnow(), detection_attempted_at=utcnow(), detection_retry_count=1,
        detection_next_retry_at=utcnow() + timedelta(hours=1),
    )
    assert _detect_one_pending() is False
    spy.assert_not_called()


def test_reconcile_ignores_a_degrade_with_no_retry_armed(db, monkeypatch):
    # Permanent failure or exhausted budget: attempted, next_retry_at NULL.
    spy = _detect_spy(monkeypatch)
    _add_clip(db, ClipStatus.READY, published_at=utcnow(), detection_attempted_at=utcnow(),
              detection_next_retry_at=None)
    assert _detect_one_pending() is False
    spy.assert_not_called()


def test_reconcile_still_detects_a_never_attempted_clip(db, monkeypatch):
    spy = _detect_spy(monkeypatch)
    clip_id = _add_clip(db, ClipStatus.READY, published_at=utcnow())
    assert _detect_one_pending() is True
    spy.assert_called_once_with(clip_id)


DGX_ON_DM = Settings(detect_enabled=True, dgx_base_url="http://dgx.test", slack_dm_on_ready=True)


def test_reconcile_retry_never_dms_even_with_no_export_row(db, monkeypatch):
    # A published clip was DMed by _publish; a due retry must not DM it again, even
    # in the crash window (Slack sent, Export row uncommitted).
    monkeypatch.setattr(worker, "get_settings", lambda: DGX_ON_DM)
    monkeypatch.setattr(worker, "_detect", MagicMock())
    export_spy = MagicMock()
    monkeypatch.setattr(worker, "_export", export_spy)
    _add_clip(
        db, ClipStatus.READY, published_at=utcnow(),
        detection_attempted_at=utcnow(), detection_retry_count=1,
        detection_next_retry_at=utcnow() - timedelta(seconds=1),
    )  # no Export row, created just now
    assert _detect_one_pending() is True
    export_spy.assert_not_called()


def test_reconcile_leaves_an_unpublished_clip_to_the_finisher(db, monkeypatch):
    spy = _detect_spy(monkeypatch)
    _add_clip(db, ClipStatus.READY)
    _add_clip(db, ClipStatus.READY, detection_attempted_at=utcnow(), detection_retry_count=1,
              detection_next_retry_at=utcnow() - timedelta(seconds=1))
    assert _detect_one_pending() is False
    spy.assert_not_called()


# --- loop order with edit requests (clip-reanalyze 2.8) -----------------------


def _order_spies(monkeypatch, *, capture: bool, edit: bool, reconcile: bool) -> list[str]:
    """Stub the stages of one worker iteration (the finisher finds nothing); each
    records its call and reports whether it found work."""
    from squadcam_backend import clip_edit

    calls: list[str] = []

    def _stage(name: str, found: bool):
        def _f(*a, **k) -> bool:
            calls.append(name)
            return found
        return _f

    monkeypatch.setattr(worker, "_process_one", _stage("capture", capture))
    monkeypatch.setattr(worker, "_finish_unpublished", _stage("finish", False))
    monkeypatch.setattr(clip_edit, "run_one_edit_request", _stage("edit", edit))
    monkeypatch.setattr(worker, "_detect_one_pending", _stage("reconcile", reconcile))
    return calls


def test_a_queued_capture_runs_before_an_edit_request(monkeypatch):
    calls = _order_spies(monkeypatch, capture=True, edit=True, reconcile=True)
    assert worker._work_once() is True
    assert calls == ["capture"]


def test_an_edit_request_runs_before_a_reconcile_candidate(monkeypatch):
    calls = _order_spies(monkeypatch, capture=False, edit=True, reconcile=True)
    assert worker._work_once() is True
    assert calls == ["capture", "finish", "edit"]


def test_the_reconcile_runs_only_when_nothing_else_is_queued(monkeypatch):
    calls = _order_spies(monkeypatch, capture=False, edit=False, reconcile=False)
    assert worker._work_once() is False
    assert calls == ["capture", "finish", "edit", "reconcile"]


def test_a_real_queued_capture_beats_a_real_edit_request(db, monkeypatch):
    # The same order against the real claimers: the capture is processed, and the
    # edit request is still QUEUED afterwards.
    from squadcam_backend import clip_edit
    from squadcam_backend.models import ClipEditRequest, EditStatus

    monkeypatch.setattr(clip_edit, "engine", db)
    stub = _stub_process(monkeypatch)
    ready = _add_clip(db, ClipStatus.READY)
    queued = _add_clip(db, ClipStatus.QUEUED)
    with Session(db) as s:
        req = ClipEditRequest(clip_id=ready, original_filename="x.mp4", source="web")
        s.add(req)
        s.commit()
        rid = req.id

    assert worker._work_once() is True

    stub.assert_called_once()
    assert _get(db, queued).status == ClipStatus.READY
    with Session(db) as s:
        req = s.get(ClipEditRequest, rid)
        assert req is not None and req.status == EditStatus.QUEUED


def test_a_failure_with_no_message_records_its_type(db, monkeypatch):
    clip_id = _add_clip(db)
    _stub_process(monkeypatch, raises=TimeoutError())

    _process_one()

    assert _get(db, clip_id).error == "TimeoutError"


# --- the HUD stage (hud-event-timeline 2.3) ------------------------------------

HUD_ON = Settings(hud_enabled=True, slack_dm_on_ready=False)


def test_process_one_runs_hud_before_detect_before_export(db, monkeypatch):
    calls: list[str] = []
    _stub_process(monkeypatch)
    monkeypatch.setattr(worker, "get_settings", lambda: HUD_ON)
    monkeypatch.setattr(worker, "_hud", lambda cid, **k: calls.append(f"hud:{k}"))
    monkeypatch.setattr(worker, "_detect", lambda cid: calls.append("detect"))
    monkeypatch.setattr(worker, "_auto_edit", lambda cid: calls.append("auto_edit"))
    monkeypatch.setattr(worker, "_export", lambda cid: calls.append("export"))
    _add_clip(db)
    assert _process_one() is True
    assert calls == ["hud:{}", "detect", "auto_edit", "export"]


def test_the_hud_seam_reads_only_when_enabled_and_never_raises(db, monkeypatch):
    from squadcam_backend.hud import timeline

    seen: list = []

    def _read(cid, settings=None, *, only_if_missing=False):
        seen.append((cid, only_if_missing))
        raise RuntimeError("boom")

    monkeypatch.setattr(timeline, "read_clip_hud", _read)
    worker._hud(7)  # DM_OFF: hud_enabled is False
    assert seen == []
    monkeypatch.setattr(worker, "get_settings", lambda: HUD_ON)
    worker._hud(7, only_if_missing=True)  # the raise is logged, not propagated
    assert seen == [(7, True)]


def test_reconcile_reads_a_missing_hud_record_before_detect(db, monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(worker, "get_settings", lambda: DGX_ON)
    monkeypatch.setattr(worker, "_hud", lambda cid, **k: calls.append(f"hud:{k}"))
    monkeypatch.setattr(worker, "_detect", lambda cid: calls.append("detect"))
    _add_clip(db, ClipStatus.READY, published_at=utcnow())
    assert _detect_one_pending() is True
    assert calls == ["hud:{'only_if_missing': True}", "detect"]


# --- the auto-edit stage (auto-editor 1.5) -------------------------------------

SLACK_DM_ON = Settings(
    detect_enabled=True, dgx_base_url="http://dgx.test", slack_dm_on_ready=True,
    slack_bot_token="xoxb-test", slack_app_token="xapp-test", slack_channel="C1",
)
SLACK_DM_AUTO_EDIT_ON = SLACK_DM_ON.model_copy(update={"auto_edit_enabled": True})


def test_the_auto_edit_seam_never_raises(db, monkeypatch):
    def _boom(cid, settings=None):
        raise RuntimeError("boom")

    monkeypatch.setattr(auto_edit, "run_auto_edit", _boom)
    worker._auto_edit(7)  # logged, not propagated


def test_reconcile_runs_the_edit_stage_after_detect_and_never_dms(db, monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(worker, "get_settings", lambda: DGX_ON_DM)
    monkeypatch.setattr(worker, "_hud", lambda cid, **k: calls.append("hud"))
    monkeypatch.setattr(worker, "_detect", lambda cid: calls.append("detect"))
    monkeypatch.setattr(worker, "_auto_edit", lambda cid: calls.append("auto_edit"))
    monkeypatch.setattr(worker, "_export", lambda cid: calls.append("export"))
    _add_clip(db, ClipStatus.READY, published_at=utcnow())
    assert _detect_one_pending() is True
    assert calls == ["hud", "detect", "auto_edit"]


# --- the publish gate (auto-editor 8.2) -----------------------------------------


def _record_dms(db, monkeypatch, calls: list[str]) -> None:
    """`_export` that records the call, asserts the clip is already published (commit
    before DM), and writes the DM row like dm_owner does."""
    from squadcam_backend.models import Export, ExportStatus

    def _dm(cid):
        assert _get(db, cid).published_at is not None, "DM before publish"
        calls.append("export")
        with Session(db) as s:
            s.add(Export(clip_id=cid, target="slack", status=ExportStatus.DM_SENT))
            s.commit()

    monkeypatch.setattr(worker, "_export", _dm)


def test_process_one_publishes_before_its_one_dm(db, monkeypatch):
    calls: list[str] = []
    _stub_process(monkeypatch)
    _record_dms(db, monkeypatch, calls)
    clip_id = _add_clip(db)
    assert _process_one() is True
    assert _get(db, clip_id).published_at is not None
    assert worker._finish_unpublished() is False  # nothing left to finish
    assert calls == ["export"]


def test_flags_off_publish_inline(db, monkeypatch):
    # Every stage inert (the fixture's DM-off settings): the clip publishes right
    # after READY, with no DM.
    _stub_process(monkeypatch)
    clip_id = _add_clip(db)
    _process_one()
    assert _get(db, clip_id).published_at is not None


def test_a_raising_stage_still_publishes(db, monkeypatch):
    calls: list[str] = []
    _stub_process(monkeypatch)
    _record_dms(db, monkeypatch, calls)

    def _boom(cid):
        raise RuntimeError("detect blew up past its own guard")

    monkeypatch.setattr(worker, "_detect", _boom)
    clip_id = _add_clip(db)
    with pytest.raises(RuntimeError):
        _process_one()
    assert _get(db, clip_id).published_at is not None
    assert calls == ["export"]


def test_a_clip_is_hidden_until_the_stages_ran(db, monkeypatch):
    # Every stage sees an unpublished clip; only _publish sets published_at.
    seen: list[bool] = []
    _stub_process(monkeypatch)
    for name in ("_hud", "_detect", "_auto_edit"):
        monkeypatch.setattr(worker, name, lambda cid, **k: seen.append(
            _get(db, cid).published_at is None))
    clip_id = _add_clip(db)
    _process_one()
    assert seen == [True, True, True]
    assert _get(db, clip_id).published_at is not None


def _restart_gap(db, monkeypatch, **clip_kw) -> tuple[int, list[str]]:
    """A READY clip the worker stopped working on before _publish (a restart), with
    detection already run. `_export` writes the DM row like dm_owner does."""
    calls: list[str] = []
    monkeypatch.setattr(worker, "get_settings", lambda: SLACK_DM_AUTO_EDIT_ON)
    monkeypatch.setattr(worker, "_finisher_tried", set())
    monkeypatch.setattr(worker, "_detect", lambda cid: calls.append("detect"))
    _record_dms(db, monkeypatch, calls)

    def _no_render(*a, **k):
        raise AssertionError("must not re-render")

    from squadcam_backend import process

    monkeypatch.setattr(process, "process_span", _no_render)
    clip_id = _add_clip(db, ClipStatus.READY, detection_attempted_at=utcnow(),
                        detection_json={"best_frame_ts": 10.0}, **clip_kw)
    return clip_id, calls


def test_a_restart_before_the_edit_stage_edits_publishes_and_dms_once(db, monkeypatch):
    clip_id, calls = _restart_gap(db, monkeypatch)
    real = worker._auto_edit
    monkeypatch.setattr(worker, "_auto_edit", lambda cid: (calls.append("auto_edit"), real(cid)))
    assert worker._finish_unpublished() is True
    assert worker._finish_unpublished() is False
    assert _detect_one_pending() is False
    assert calls == ["auto_edit", "export"]  # no re-detect, exactly one DM
    # The stage ran (the clip has no game, so it tombstoned).
    assert _get(db, clip_id).edit_json == {"version": 1, "skipped": "no_hud_game"}


def test_a_restart_after_the_edit_commit_publishes_once_without_re_rendering(db, monkeypatch):
    edit = {"version": 1, "mode": "auto", "keep_start": 11.0, "keep_end": 45.4,
            "copy_path": "/media/edited/1.mp4", "copy_duration_s": 34.4}
    clip_id, calls = _restart_gap(db, monkeypatch, edit_json=edit,
                                  web_rendition_path="/media/edited/1.mp4")
    assert worker._finish_unpublished() is True
    assert worker._finish_unpublished() is False
    assert calls == ["export"]
    assert _get(db, clip_id).edit_json == edit
    assert _get(db, clip_id).published_at is not None


def test_a_restart_before_detection_detects_then_publishes(db, monkeypatch):
    clip_id, calls = _restart_gap(db, monkeypatch, edit_json={"version": 1, "skipped": "x"})
    with Session(db) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.detection_attempted_at = None
        s.add(clip)
        s.commit()
    assert worker._finish_unpublished() is True
    assert calls == ["detect", "export"]


def test_the_finisher_runs_with_the_dgx_unconfigured(db, monkeypatch):
    # No DGX, no auto editor: the stages are inert and the clip still publishes,
    # with its DM.
    calls: list[str] = []
    monkeypatch.setattr(worker, "get_settings", lambda: DM_ON)
    monkeypatch.setattr(worker, "_finisher_tried", set())
    _record_dms(db, monkeypatch, calls)
    clip_id = _add_clip(db, ClipStatus.READY)
    assert worker._finish_unpublished() is True
    assert _get(db, clip_id).published_at is not None
    assert calls == ["export"]


def test_a_second_selection_publishes_without_re_running_the_stages(db, monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(worker, "_finisher_tried", set())
    monkeypatch.setattr(worker, "_hud", lambda cid, **k: calls.append("hud"))
    monkeypatch.setattr(worker, "_auto_edit", lambda cid: calls.append("auto_edit"))
    real_publish = worker._publish
    monkeypatch.setattr(worker, "_publish", lambda cid: calls.append("publish-lost"))
    clip_id = _add_clip(db, ClipStatus.READY, detection_attempted_at=utcnow())
    assert worker._finish_unpublished() is True
    assert _get(db, clip_id).published_at is None
    monkeypatch.setattr(worker, "_publish", real_publish)
    assert worker._finish_unpublished() is True
    assert calls == ["hud", "auto_edit", "publish-lost"]
    assert _get(db, clip_id).published_at is not None


def test_a_published_clip_is_never_re_published_or_re_dmed(db, monkeypatch):
    calls: list[str] = []
    _record_dms(db, monkeypatch, calls)
    stamp = utcnow() - timedelta(hours=1)
    clip_id = _add_clip(db, ClipStatus.READY, published_at=stamp)
    worker._publish(clip_id)
    assert calls == []
    assert _get(db, clip_id).published_at == stamp.replace(tzinfo=None)


# --- the Q1 hold: a degraded first detection waits for its +5 min retry ---------


def _degrading_detect(db, monkeypatch, calls: list[str], outcomes: list[str]):
    """`_detect` that writes what detect._persist would: the first call degrades and
    arms the +5 min retry; later calls take the next outcome from `outcomes`."""
    def _detect(cid):
        calls.append("detect")
        with Session(db) as s:
            clip = not_none(s.get(Clip, cid))
            clip.detection_attempted_at = utcnow()
            outcome = outcomes.pop(0)
            if outcome == "verdict":
                clip.detection_retry_count = None
                clip.detection_next_retry_at = None
                clip.detection_json = {"title": "t"}
            else:  # degrade: arm the next backoff step
                n = clip.detection_retry_count or 0
                clip.detection_retry_count = n + 1
                clip.detection_next_retry_at = utcnow() + (
                    timedelta(minutes=5) if n == 0 else timedelta(hours=1))
            s.add(clip)
            s.commit()

    monkeypatch.setattr(worker, "_detect", _detect)


def _make_due(db, clip_id: int) -> None:
    with Session(db) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.detection_next_retry_at = utcnow() - timedelta(seconds=1)
        s.add(clip)
        s.commit()


@pytest.mark.parametrize("second", ["verdict", "degrade"])
def test_a_degraded_clip_is_held_then_published_at_its_retry(db, monkeypatch, second):
    calls: list[str] = []
    monkeypatch.setattr(worker, "_finisher_tried", set())
    _stub_process(monkeypatch)
    _record_dms(db, monkeypatch, calls)
    _degrading_detect(db, monkeypatch, calls, ["degrade", second])
    monkeypatch.setattr(worker, "_auto_edit", lambda cid: calls.append("auto_edit"))
    clip_id = _add_clip(db)

    assert _process_one() is True
    assert _get(db, clip_id).published_at is None  # held: no edit, no publish, no DM
    assert calls == ["detect"]
    assert worker._finish_unpublished() is False  # its retry isn't due yet

    _make_due(db, clip_id)
    assert worker._finish_unpublished() is True
    assert _get(db, clip_id).published_at is not None
    assert calls == ["detect", "detect", "auto_edit", "export"]
    # The +1 h retry, if armed, runs on the published clip, with no second DM.
    if second == "degrade":
        assert _get(db, clip_id).detection_retry_count == 2
    assert worker._finish_unpublished() is False


# --- Phase 8 review follow-ups ---------------------------------------------------


def test_a_clip_dmed_before_publication_is_published_without_stages_or_a_second_dm(
        db, monkeypatch):
    # A roll forward after a rollback: old code readied and DMed this clip without
    # writing published_at. The finisher publishes it, never cuts it, never re-DMs.
    from squadcam_backend.models import Export, ExportStatus

    calls: list[str] = []
    monkeypatch.setattr(worker, "get_settings", lambda: SLACK_DM_AUTO_EDIT_ON)
    monkeypatch.setattr(worker, "_finisher_tried", set())
    for name in ("_hud", "_detect", "_auto_edit", "_export"):
        monkeypatch.setattr(worker, name, lambda cid, _n=name, **k: calls.append(_n))
    clip_id = _add_clip(db, ClipStatus.READY)  # never detected, so the stages would run
    with Session(db) as s:
        s.add(Export(clip_id=clip_id, target="slack", status=ExportStatus.DM_SENT))
        s.commit()

    assert worker._finish_unpublished() is True
    assert _get(db, clip_id).published_at is not None
    assert calls == []
    assert worker._finish_unpublished() is False


def test_a_restart_before_the_first_detection_still_holds_for_its_retry(db, monkeypatch):
    # Q1 in the finisher: its own first detection degrades and arms the +5 min retry,
    # so the clip stays unpublished until that retry, then publishes on its result.
    calls: list[str] = []
    monkeypatch.setattr(worker, "_finisher_tried", set())
    _record_dms(db, monkeypatch, calls)
    _degrading_detect(db, monkeypatch, calls, ["degrade", "verdict"])
    monkeypatch.setattr(worker, "_auto_edit", lambda cid: calls.append("auto_edit"))
    clip_id = _add_clip(db, ClipStatus.READY)

    assert worker._finish_unpublished() is True
    assert _get(db, clip_id).published_at is None
    assert calls == ["detect"]
    assert worker._finish_unpublished() is False  # not due yet

    _make_due(db, clip_id)
    assert worker._finish_unpublished() is True
    assert _get(db, clip_id).published_at is not None
    assert calls == ["detect", "detect", "auto_edit", "export"]


def test_a_raising_co_op_link_still_publishes(db, monkeypatch):
    from squadcam_backend import coop

    calls: list[str] = []
    _stub_process(monkeypatch)
    _record_dms(db, monkeypatch, calls)

    def _boom(*a, **k):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(coop, "link_coop_group", _boom)
    clip_id = _add_clip(db)
    with pytest.raises(RuntimeError):
        _process_one()
    assert _get(db, clip_id).published_at is not None
    assert calls == ["export"]
