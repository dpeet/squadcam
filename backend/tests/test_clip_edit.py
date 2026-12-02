"""Edit-request queue + runner tests (clip-reanalyze Phase 2).

`detect.reanalyze_clip` is stubbed everywhere: its own behavior is covered in
test_detect.py. This suite asserts the request state machine, the error copy, the
resume rules, and the one-analysis guard. In-memory StaticPool engine patched
onto every module the runner touches, same shape as the other suites.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from conftest import not_none
from sqlalchemy import event
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from squadcam_backend import (
    auto_edit,
    clip_edit,
    detect,
    export_slack,
    process,
    trim,
    worker,
)
from squadcam_backend.clip_edit import (
    EditActive,
    EditBadState,
    EditClipNotFound,
    EditClipNotReady,
    EditFilenameMismatch,
    EditNeedsRebuild,
    EditRequestNotFound,
    EditUnavailable,
    NoteTooLong,
    create_request,
    requeue_interrupted,
    retry_request,
    run_one_edit_request,
)
from squadcam_backend.config import Settings
from squadcam_backend.models import (
    Clip,
    ClipEditRequest,
    ClipStatus,
    CoopGroup,
    EditStatus,
    Export,
    ExportStatus,
    Game,
    TimeSource,
    User,
    utcnow,
)
from squadcam_backend.process import ProcessResult

CONFIGURED = Settings(detect_enabled=True, dgx_base_url="http://dgx.test", slack_dm_on_ready=False)
# Captured before trim_env stubs it, for the tests that run the real repost.
_REAL_REPOST = export_slack.repost_dm_after_trim
UNCONFIGURED = Settings(detect_enabled=False)
FILENAME = "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"


@pytest.fixture
def db(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        owner = User(
            gamertag="WolfRunner", real_name="Devon", tz="America/Los_Angeles",
            resilio_folder="Devon", slack_user_id="U0DEVON",
        )
        s.add(owner)
        s.add(Game(name="Battlefield 6", aliases=["BF6"]))
        s.commit()
        s.refresh(owner)
        game = s.exec(select(Game)).one()
        assert owner.id is not None and game.id is not None
        clip = Clip(
            owner_user_id=owner.id, game_id=game.id, original_filename=FILENAME,
            original_path="/drop/Devon/clip.mp4", status=ClipStatus.READY, published_at=utcnow(),
            web_rendition_path="/media/renditions/1.mp4", duration_s=20.0,
        )
        s.add(clip)
        s.commit()
        s.refresh(clip)
        clip_id = clip.id
    for module in (auto_edit, clip_edit, detect, export_slack, worker, trim):
        monkeypatch.setattr(module, "engine", engine)
    # Every note parses as reanalyze-only unless a trim test overrides this: the
    # real parse would call the (fake) DGX URL and arm the process-wide cooldown.
    monkeypatch.setattr(clip_edit, "parse_intent", _reanalyze_only_intent)
    return engine, clip_id


def _reanalyze_only_intent(note, duration_s, settings, *, prior_error, clip_id=None,
                           session_key=None):
    return {"trim": None, "analysis_note": note, "provider": None, "model": None}


@pytest.fixture
def refresher(monkeypatch):
    """The DM-card refresh the runner calls (lazily imported from export_slack)."""
    spy = MagicMock(return_value=False)
    monkeypatch.setattr(export_slack, "refresh_dm_card", spy)
    return spy


def _reanalyze_ok(engine, *, provider="dgx", calls=None):
    """A reanalyze_clip stand-in that lands a verdict the way the real one does
    (detect._persist with history) and reports its provider."""

    def _f(clip_id, *, note, request_id, prior_error=None, settings=None, diag=None, **k):
        if calls is not None:
            calls.append({"note": note, "request_id": request_id, "prior_error": prior_error})
        detect._persist(
            clip_id,
            {"title": "Ragdoll", "confidence": 0.5, "provider": provider,
             "trigger": "reanalyze", "request_id": request_id},
            [],
            title="Ragdoll",
            caption="flies",
            history_request_id=request_id,
        )
        if diag is not None:
            diag["provider"] = provider

    return _f


def _reanalyze_fails(kind, *, dgx_error=None, calls=None):
    def _f(clip_id, *, note, request_id, prior_error=None, settings=None, diag=None, **k):
        if calls is not None:
            calls.append({"prior_error": prior_error})
        if diag is not None and dgx_error is not None:
            diag["dgx_error"] = dgx_error
        return kind

    return _f


def _request(engine, request_id) -> ClipEditRequest:
    with Session(engine) as s:
        req = s.get(ClipEditRequest, request_id)
        assert req is not None
        return req


def _clip(engine, clip_id) -> Clip:
    with Session(engine) as s:
        clip = s.get(Clip, clip_id)
        assert clip is not None
        return clip


def _set_clip(engine, clip_id, **fields) -> None:
    with Session(engine) as s:
        clip = s.get(Clip, clip_id)
        assert clip is not None
        for name, value in fields.items():
            setattr(clip, name, value)
        s.add(clip)
        s.commit()


def _add_request(engine, clip_id, **kw) -> int:
    with Session(engine) as s:
        req = ClipEditRequest(clip_id=clip_id, original_filename=FILENAME, source="web", **kw)
        s.add(req)
        s.commit()
        assert req.id is not None
        return req.id


def _create(clip_id, note="the ragdoll at 0:37 is the whole point", **kw) -> dict:
    kw.setdefault("settings", CONFIGURED)
    return create_request(clip_id, FILENAME, note, source="web", requested_by_user_id=1, **kw)


# --- create_request ----------------------------------------------------------


def test_create_queues_a_request_with_the_note_stripped(db):
    engine, clip_id = db
    out = _create(clip_id, note="  the ragdoll  ")
    assert out["status"] == "queued" and out["note"] == "the ragdoll"
    assert out["clip_id"] == clip_id and out["trim"] is None
    assert out["created_at"].endswith("Z")
    assert _request(engine, out["id"]).status == EditStatus.QUEUED


def test_create_allows_an_empty_note_as_the_plain_rerun(db):
    _engine, clip_id = db
    assert _create(clip_id, note="")["note"] == ""


def test_create_refuses_a_stale_filename(db):
    _engine, clip_id = db
    with pytest.raises(EditFilenameMismatch) as exc:
        create_request(clip_id, "other.mp4", "", source="web", requested_by_user_id=1,
                       settings=CONFIGURED)
    assert exc.value.status == 409 and exc.value.detail == "clip changed, refresh"


def test_create_refuses_a_missing_clip(db):
    with pytest.raises(EditClipNotFound) as exc:
        _create(999)
    assert exc.value.status == 404


def test_create_refuses_a_clip_that_is_not_ready(db):
    engine, clip_id = db
    _set_clip(engine, clip_id, status=ClipStatus.PROCESSING)
    with pytest.raises(EditClipNotReady) as exc:
        _create(clip_id)
    assert exc.value.status == 409


def test_create_refuses_a_note_over_the_limit(db):
    _engine, clip_id = db
    assert _create(clip_id, note="x" * 500)["note"] == "x" * 500
    with pytest.raises(NoteTooLong) as exc:
        _create(clip_id + 1000, note="x" * 501)  # the length check runs first
    assert exc.value.status == 422


def test_create_refuses_a_second_active_request(db):
    _engine, clip_id = db
    _create(clip_id)
    with pytest.raises(EditActive) as exc:
        _create(clip_id)
    assert exc.value.status == 409


def test_create_maps_the_unique_index_to_edit_active(db, monkeypatch):
    # The near-simultaneous web + Slack case: both pass the pre-check.
    engine, clip_id = db
    monkeypatch.setattr(clip_edit, "blocking_request", lambda *a, **k: None)
    _create(clip_id)
    with pytest.raises(EditActive):
        _create(clip_id)
    with Session(engine) as s:
        assert len(s.exec(select(ClipEditRequest)).all()) == 1


def test_create_is_unavailable_when_analysis_is_not_configured(db):
    _engine, clip_id = db
    with pytest.raises(EditUnavailable) as exc:
        _create(clip_id, settings=UNCONFIGURED)
    assert exc.value.status == 503
    assert exc.value.detail == "Analysis isn't set up on this server."


def test_create_refuses_while_a_failed_trim_awaits_its_rebuild(db):
    engine, clip_id = db
    _add_request(engine, clip_id, status=EditStatus.FAILED, result={"trim_applied": True})
    with pytest.raises(EditNeedsRebuild) as exc:
        _create(clip_id)
    assert exc.value.detail == "Finish the trim first — Try again."


# --- retry_request -----------------------------------------------------------


def test_retry_requeues_a_failed_request_keeping_intent_and_result(db):
    engine, clip_id = db
    rid = _add_request(
        engine, clip_id, status=EditStatus.FAILED, attempts=2, error="busy",
        intent={"trim": None, "analysis_note": "x"}, result={"dgx_error": "dgx_no_vision"},
    )
    out = retry_request(clip_id, rid, settings=CONFIGURED)
    assert out["status"] == "queued" and out["error"] is None
    req = _request(engine, rid)
    assert req.attempts == 0
    assert req.intent == {"trim": None, "analysis_note": "x"}
    assert req.result == {"dgx_error": "dgx_no_vision"}


@pytest.mark.parametrize("status", [EditStatus.QUEUED, EditStatus.RUNNING, EditStatus.DONE])
def test_retry_only_accepts_a_failed_request(db, status):
    engine, clip_id = db
    rid = _add_request(engine, clip_id, status=status)
    with pytest.raises(EditBadState) as exc:
        retry_request(clip_id, rid, settings=CONFIGURED)
    assert exc.value.status == 409


def test_retry_refuses_a_request_id_from_another_clip(db):
    engine, clip_id = db
    rid = _add_request(engine, clip_id, status=EditStatus.FAILED)
    with pytest.raises(EditRequestNotFound) as exc:
        retry_request(clip_id + 1, rid, settings=CONFIGURED)
    assert exc.value.status == 404


# --- the runner ----------------------------------------------------------------


def test_runner_happy_path_sets_done_and_edited_at_and_refreshes_the_card(db, monkeypatch, refresher):
    engine, clip_id = db
    calls: list = []
    monkeypatch.setattr(detect, "reanalyze_clip", _reanalyze_ok(engine, calls=calls))
    rid = _create(clip_id, note="the ragdoll")["id"]

    assert run_one_edit_request(CONFIGURED) is True

    req = _request(engine, rid)  # a fresh Session sees every committed marker
    assert req.status == EditStatus.DONE and req.error is None
    assert req.attempts == 1 and req.started_at is not None and req.finished_at is not None
    assert req.intent is not None
    assert req.intent["trim"] is None and req.intent["analysis_note"] == "the ragdoll"
    assert req.result is not None
    assert req.result["reanalyzed"] is True and req.result["provider"] == "dgx"
    assert calls == [{"note": "the ragdoll", "request_id": rid, "prior_error": None}]
    assert _clip(engine, clip_id).edited_at is not None
    assert refresher.call_count == 2  # on claim, and on the terminal state
    refresher.assert_called_with(clip_id)


def test_runner_returns_false_on_an_empty_queue(db, refresher):
    assert run_one_edit_request(CONFIGURED) is False
    refresher.assert_not_called()


def test_runner_failure_stores_the_dgx_kind_and_busy_copy(db, monkeypatch, refresher):
    engine, clip_id = db
    monkeypatch.setattr(
        detect, "reanalyze_clip", _reanalyze_fails("dgx_no_vision", dgx_error="dgx_no_vision")
    )
    rid = _create(clip_id)["id"]
    run_one_edit_request(CONFIGURED)
    req = _request(engine, rid)
    assert req.status == EditStatus.FAILED
    assert req.error == "The analyzer is busy. Try again in a few minutes."
    assert req.result is not None and req.result["dgx_error"] == "dgx_no_vision"
    assert _clip(engine, clip_id).edited_at is None


def test_retry_feeds_the_stored_dgx_kind_as_prior_error(db, monkeypatch, refresher):
    engine, clip_id = db
    monkeypatch.setattr(
        detect, "reanalyze_clip", _reanalyze_fails("dgx_no_vision", dgx_error="dgx_no_vision")
    )
    rid = _create(clip_id)["id"]
    run_one_edit_request(CONFIGURED)
    calls: list = []
    monkeypatch.setattr(detect, "reanalyze_clip", _reanalyze_ok(engine, calls=calls))
    retry_request(clip_id, rid, settings=CONFIGURED)
    run_one_edit_request(CONFIGURED)
    assert calls[0]["prior_error"] == "dgx_no_vision"
    assert _request(engine, rid).status == EditStatus.DONE


@pytest.mark.parametrize(
    ("kind", "dgx_error", "prior", "copy"),
    [
        ("dgx_unreachable", "dgx_unreachable", None,
         "The analyzer couldn't be reached. Try again later."),
        ("gemini:gemini_error", "dgx_unreachable", None,
         "The analyzer couldn't be reached. Try again later."),
        # A second consecutive 503 with no Gemini configured: not "busy" any more.
        ("dgx_no_vision", "dgx_no_vision", "dgx_no_vision",
         "The analyzer couldn't be reached. Try again later."),
        # A first 429 reads as busy; one after a 503 is the second consecutive refusal.
        ("dgx_busy", "dgx_busy", None, "The analyzer is busy. Try again in a few minutes."),
        ("dgx_busy", "dgx_busy", "dgx_no_vision",
         "The analyzer couldn't be reached. Try again later."),
        ("no_frames", None, None, "The analysis failed (no_frames). Try again."),
    ],
)
def test_runner_failure_copy(db, monkeypatch, refresher, kind, dgx_error, prior, copy):
    engine, clip_id = db
    rid = _add_request(
        engine, clip_id, result={"dgx_error": prior} if prior else None,
    )
    monkeypatch.setattr(detect, "reanalyze_clip", _reanalyze_fails(kind, dgx_error=dgx_error))
    run_one_edit_request(CONFIGURED)
    assert _request(engine, rid).error == copy


def test_runner_fails_a_request_whose_clip_was_deleted(db, monkeypatch, refresher):
    engine, clip_id = db
    rid = _create(clip_id)["id"]
    with Session(engine) as s:
        s.delete(s.get(Clip, clip_id))
        s.commit()
    monkeypatch.setattr(detect, "reanalyze_clip", lambda *a, **k: pytest.fail("no analysis"))
    run_one_edit_request(CONFIGURED)
    req = _request(engine, rid)
    assert req.status == EditStatus.FAILED and req.error == "The clip is gone."


def test_runner_fails_a_request_whose_rowid_was_reused(db, monkeypatch, refresher):
    engine, clip_id = db
    rid = _create(clip_id)["id"]
    _set_clip(engine, clip_id, original_filename="someone else's clip.mp4")
    monkeypatch.setattr(detect, "reanalyze_clip", lambda *a, **k: pytest.fail("no analysis"))
    run_one_edit_request(CONFIGURED)
    assert _request(engine, rid).error == "The clip is gone."


def test_runner_fails_a_clip_that_is_not_ready(db, monkeypatch, refresher):
    engine, clip_id = db
    rid = _create(clip_id)["id"]
    _set_clip(engine, clip_id, status=ClipStatus.QUEUED)
    monkeypatch.setattr(detect, "reanalyze_clip", lambda *a, **k: pytest.fail("no analysis"))
    run_one_edit_request(CONFIGURED)
    assert _request(engine, rid).status == EditStatus.FAILED


def test_runner_exception_fails_the_request_without_raising(db, monkeypatch, refresher):
    engine, clip_id = db

    def _boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(detect, "reanalyze_clip", _boom)
    rid = _create(clip_id)["id"]
    assert run_one_edit_request(CONFIGURED) is True
    req = _request(engine, rid)
    assert req.status == EditStatus.FAILED and req.error == "Something went wrong. Try again."
    assert refresher.call_count == 2


def test_resumed_request_whose_verdict_already_landed_skips_a_second_analysis(
    db, monkeypatch, refresher
):
    engine, clip_id = db
    rid = _add_request(engine, clip_id, status=EditStatus.RUNNING, attempts=1)
    _set_clip(engine, clip_id,
              detection_json={"title": "x", "provider": "gemini", "request_id": rid})
    assert requeue_interrupted() == 1
    monkeypatch.setattr(detect, "reanalyze_clip", lambda *a, **k: pytest.fail("second analysis"))
    run_one_edit_request(CONFIGURED)
    req = _request(engine, rid)
    assert req.status == EditStatus.DONE
    assert req.result is not None and req.result["provider"] == "gemini"


def test_requeue_interrupted_resets_running_and_fails_a_twice_claimed_row(db, caplog):
    engine, clip_id = db
    with Session(engine) as s:
        other = Clip(owner_user_id=1, original_filename="o.mp4", original_path="/o.mp4",
                     status=ClipStatus.READY, published_at=utcnow())
        s.add(other)
        s.commit()
        other_id = other.id
    once = _add_request(engine, clip_id, status=EditStatus.RUNNING, attempts=1)
    twice = _add_request(engine, other_id, status=EditStatus.RUNNING, attempts=2)

    assert requeue_interrupted() == 1

    assert _request(engine, once).status == EditStatus.QUEUED
    failed = _request(engine, twice)
    assert failed.status == EditStatus.FAILED
    assert failed.error == "Something went wrong. Try again."
    assert "edit requests interrupted" in caplog.text


# --- co-op group copy ------------------------------------------------------------


def _group_with_partner(engine, clip_id, *, partner_posted: bool) -> int:
    with Session(engine) as s:
        group = CoopGroup(game_id=1, title="Old group title", caption="old", member_clip_ids=[])
        s.add(group)
        s.commit()
        assert group.id is not None
        partner = Clip(owner_user_id=1, game_id=1, original_filename="p.mp4",
                       original_path="/p.mp4", status=ClipStatus.READY, published_at=utcnow(),
                       coop_group_id=group.id)
        s.add(partner)
        clip = s.get(Clip, clip_id)
        assert clip is not None
        clip.coop_group_id = group.id
        s.add(clip)
        s.commit()
        if partner_posted:
            assert partner.id is not None
            s.add(Export(clip_id=partner.id, target="slack", status=ExportStatus.POSTED,
                         posted_at=datetime(2026, 9, 1, tzinfo=UTC)))
            s.commit()
        assert group.id is not None
        return group.id


@pytest.mark.parametrize(("posted", "title"), [(False, None), (True, "Old group title")])
def test_done_clears_group_copy_only_while_no_member_is_posted(
    db, monkeypatch, refresher, posted, title
):
    engine, clip_id = db
    group_id = _group_with_partner(engine, clip_id, partner_posted=posted)
    monkeypatch.setattr(detect, "reanalyze_clip", _reanalyze_ok(engine))
    _create(clip_id)
    run_one_edit_request(CONFIGURED)
    with Session(engine) as s:
        group = s.get(CoopGroup, group_id)
        assert group is not None and group.title == title


# --- one-analysis guard --------------------------------------------------------------


def test_a_runner_pass_leaves_nothing_for_the_worker_to_detect_or_export(db, monkeypatch, refresher):
    engine, clip_id = db
    # A configured worker (the blanked test env would make _detect_one_pending vacuous).
    monkeypatch.setattr(worker, "get_settings", lambda: CONFIGURED)
    detect_spy, export_spy = MagicMock(), MagicMock()
    monkeypatch.setattr(worker, "_detect", detect_spy)
    monkeypatch.setattr(worker, "_export", export_spy)
    monkeypatch.setattr(detect, "reanalyze_clip", _reanalyze_ok(engine))
    _create(clip_id)

    run_one_edit_request(CONFIGURED)

    assert _clip(engine, clip_id).status == ClipStatus.READY
    assert worker._detect_one_pending() is False
    detect_spy.assert_not_called()
    export_spy.assert_not_called()


# --- guards' building blocks -----------------------------------------------------


def test_blocking_request_holds_after_a_trim_until_the_analysis_lands(db):
    engine, clip_id = db
    rid = _add_request(engine, clip_id, status=EditStatus.FAILED,
                       result={"trim_applied": True, "rendition_remade": True})
    with Session(engine) as s:
        req = clip_edit.blocking_request(s, clip_id)
        assert req is not None and req.id == rid
        assert clip_edit.blocking_detail(req) == "Finish the trim first — Try again."
    with Session(engine) as s:
        req = s.get(ClipEditRequest, rid)
        assert req is not None
        req.result = {**(req.result or {}), "reanalyzed": True}
        s.add(req)
        s.commit()
    with Session(engine) as s:
        assert clip_edit.blocking_request(s, clip_id) is None


def test_a_plain_failed_reanalysis_does_not_block(db):
    engine, clip_id = db
    _add_request(engine, clip_id, status=EditStatus.FAILED, result={"dgx_error": "x"})
    with Session(engine) as s:
        assert clip_edit.blocking_request(s, clip_id) is None


def test_latest_request_is_the_newest_or_none(db):
    engine, clip_id = db
    assert clip_edit.latest_request(clip_id) is None
    _add_request(engine, clip_id, status=EditStatus.DONE)
    newest = _add_request(engine, clip_id, status=EditStatus.FAILED, error="nope")
    out = clip_edit.latest_request(clip_id)
    assert out is not None and out["id"] == newest
    assert out["status"] == "failed" and out["error"] == "nope"


# --- the trim flow in the runner (5.3, 5.6, 5.8) -----------------------------------

SOURCE_LEN = 20.0


@pytest.fixture
def trim_env(db, monkeypatch, refresher, tmp_path):
    """A real source file in the owner's drop, and every heavy step stubbed at the
    trim module's boundary: the probes, the cut (which, like os.replace, gives the
    source a new inode), process_clip, and the DM repost. Returns a namespace of
    the engine, clip id, settings, and call logs."""
    engine, clip_id = db
    drop = tmp_path / "drop" / "Devon"
    drop.mkdir(parents=True)
    src = drop / FILENAME
    src.write_bytes(b"original")
    _set_clip(engine, clip_id, original_path=str(src), duration_s=SOURCE_LEN,
              time_source=TimeSource.FILENAME, capture_time_utc=datetime(2026, 8, 22, 4, 22, 4),
              detection_json={"title": "old", "thumbnail_refined_ts": 3.0})
    settings = CONFIGURED.model_copy(
        update={"resilio_root": tmp_path / "drop", "media_root": tmp_path / "media"}
    )
    env = MagicMock()
    env.engine, env.clip_id, env.settings, env.src = engine, clip_id, settings, src
    env.cuts, env.rebuilds, env.reposts, env.relinks, env.analyses = [], [], [], [], []
    env.kept = None

    def _probe(path):
        return env.kept if path.read_bytes() == b"cut" else SOURCE_LEN

    def _cut(src, snapped, end, dur, *, expected_ino, backup):
        env.cuts.append((snapped, end, expected_ino, backup.name))
        tmp = src.with_name(src.name + ".new")
        tmp.write_bytes(b"cut")
        os.replace(tmp, src)
        env.kept = end - snapped
        return env.kept

    def _process(path, cid):
        env.rebuilds.append(cid)
        return ProcessResult(tmp_path / "r.mp4", tmp_path / "t.jpg", env.kept, False, {"mode": "mix"})

    def _repost(cid, *, request_id, **k):
        env.reposts.append(cid)
        marker = {"card_ts": "2.0", "file_id": "F2"}
        with Session(engine) as s:
            req = s.get(ClipEditRequest, request_id)
            assert req is not None
            req.result = {**(req.result or {}), "dm_reposted": marker}
            s.add(req)
            s.commit()
        return marker

    monkeypatch.setattr(trim, "probe_duration", _probe)
    monkeypatch.setattr(
        trim, "snap_start", lambda p, t, *, latest_s: 0.0 if t < 0.25 else round(t * 2) / 2
    )
    monkeypatch.setattr(trim, "cut_source", _cut)
    monkeypatch.setattr(process, "process_clip", _process)
    monkeypatch.setattr(trim, "relink_after_trim", lambda s, c, cut, st: env.relinks.append(cut))
    monkeypatch.setattr(export_slack, "repost_dm_after_trim", _repost)

    def _parse(start, end, note=""):
        monkeypatch.setattr(
            clip_edit, "parse_intent",
            lambda n, d, s, *, prior_error, clip_id=None, session_key=None: {
                "trim": {"start_s": start, "end_s": end}, "analysis_note": note,
                "provider": "dgx", "model": "m",
            },
        )

    env.parse = _parse

    def _analysis(ok=True):
        def _f(cid, *, note, request_id, prior_error=None, trim_offset_s=None, settings=None,
               diag=None, **k):
            env.analyses.append({"note": note, "trim_offset_s": trim_offset_s})
            if not ok:
                return "dgx_http_error"
            return _reanalyze_ok(engine)(cid, note=note, request_id=request_id, diag=diag)

        monkeypatch.setattr(detect, "reanalyze_clip", _f)

    env.analysis = _analysis
    return env


def test_a_trim_runs_every_step_and_one_analysis_in_one_claim(trim_env, monkeypatch):
    env = trim_env
    monkeypatch.setattr(worker, "get_settings", lambda: env.settings)
    detect_spy, export_spy = MagicMock(), MagicMock()
    monkeypatch.setattr(worker, "_detect", detect_spy)
    monkeypatch.setattr(worker, "_export", export_spy)
    env.parse(10.1, 18.0, note="the double kill")
    env.analysis()
    ino = env.src.stat().st_ino
    rid = _create(env.clip_id, note="trim to 10–18, the double kill")["id"]

    assert run_one_edit_request(env.settings) is True

    req = _request(env.engine, rid)
    assert req.status == EditStatus.DONE, req.error
    assert req.intent is not None
    t = req.intent["trim"]
    assert (t["snapped_start_s"], t["source_duration_s"], t["source_ino"]) == (10.0, SOURCE_LEN, ino)
    assert env.cuts == [(10.0, 18.0, ino, f"{env.clip_id}-{rid}.mp4")]
    assert env.rebuilds == [env.clip_id] and env.relinks == [10.0] and env.reposts == [env.clip_id]
    assert env.analyses == [{"note": "the double kill", "trim_offset_s": 10.0}]
    assert req.result is not None
    assert req.result["trim_applied"] and req.result["rendition_remade"] and req.result["reanalyzed"]
    assert req.result["dm_reposted"] == {"card_ts": "2.0", "file_id": "F2"}
    clip = _clip(env.engine, env.clip_id)
    assert clip.duration_s == 8.0 and clip.audio_mix_json == {"mode": "mix"}
    # FILENAME time is the END instant: cutting the last 2s moves it 2s earlier.
    assert clip.capture_time_utc == datetime(2026, 8, 22, 4, 22, 2)
    assert clip.edited_at is not None
    assert worker._detect_one_pending() is False
    detect_spy.assert_not_called()
    export_spy.assert_not_called()


def test_the_rebuild_drops_the_pre_trim_poster_time(trim_env):
    env = trim_env
    env.parse(10.0, 18.0)
    env.analysis(ok=False)
    _create(env.clip_id, note="trim to 10–18")
    run_one_edit_request(env.settings)
    dj = _clip(env.engine, env.clip_id).detection_json
    assert dj is not None and "thumbnail_refined_ts" not in dj


def test_a_snapped_trim_that_keeps_everything_cuts_nothing(trim_env):
    env = trim_env
    env.parse(0.2, SOURCE_LEN)  # validates, but snaps to 0
    env.analysis()
    rid = _create(env.clip_id, note="keep 0.2 to 20")["id"]

    run_one_edit_request(env.settings)

    req = _request(env.engine, rid)
    assert req.status == EditStatus.DONE
    assert req.intent is not None and req.intent["trim"] is None
    assert env.cuts == [] and env.rebuilds == []
    assert env.analyses == [{"note": "keep 0.2 to 20", "trim_offset_s": None}]


def test_a_committed_intent_is_never_parsed_again(trim_env, monkeypatch):
    env = trim_env
    env.analysis()
    rid = _add_request(env.engine, env.clip_id, note="trim to 10–18",
                       intent={"trim": None, "analysis_note": "kept"})
    monkeypatch.setattr(clip_edit, "parse_intent", lambda *a, **k: pytest.fail("re-parsed"))
    run_one_edit_request(env.settings)
    assert _request(env.engine, rid).status == EditStatus.DONE
    assert env.analyses == [{"note": "kept", "trim_offset_s": None}]


def _committed_trim(env, *, start, end, result=None, status=EditStatus.QUEUED) -> int:
    ino = env.src.stat().st_ino
    return _add_request(
        env.engine, env.clip_id, note="trim", status=status, result=result,
        intent={"trim": {"start_s": start, "end_s": end, "snapped_start_s": start,
                         "source_duration_s": SOURCE_LEN, "source_ino": ino, "source_size": 8,
                         "capture_time_before": "2026-08-22T04:22:04"},
                "analysis_note": "", "provider": "dgx", "model": "m"},
    )


def test_a_crash_after_the_cut_resumes_without_a_second_cut(trim_env):
    env = trim_env
    env.analysis()
    # A 0.5s start trim: the duration moves by exactly one keyframe spacing, so
    # only the inode can tell the cut landed.
    rid = _committed_trim(env, start=0.5, end=SOURCE_LEN, status=EditStatus.RUNNING)
    backup = env.settings.trim_originals_dir / f"{env.clip_id}-{rid}.mp4"
    backup.parent.mkdir(parents=True)
    os.link(env.src, backup)  # cut_source links the original before the replace
    tmp = env.src.with_name("landed")
    tmp.write_bytes(b"cut")
    os.replace(tmp, env.src)  # the cut landed, then the process died
    env.kept = SOURCE_LEN - 0.5
    requeue_interrupted()

    run_one_edit_request(env.settings)

    req = _request(env.engine, rid)
    assert req.status == EditStatus.DONE, req.error
    assert env.cuts == []
    assert req.result is not None and req.result["trim_applied"] is True
    assert env.rebuilds == [env.clip_id]


def test_a_replaced_source_with_no_backup_is_never_taken_for_the_cut(trim_env):
    # A new inode whose length happens to match the cut, but no backup of the
    # pinned original: someone else replaced the file, and the runner must not
    # rebuild and report it as the trim.
    env = trim_env
    env.analysis()
    rid = _committed_trim(env, start=10.0, end=18.0, status=EditStatus.RUNNING)
    tmp = env.src.with_name("resynced")
    tmp.write_bytes(b"cut")
    os.replace(tmp, env.src)
    env.kept = 8.0
    requeue_interrupted()

    run_one_edit_request(env.settings)

    req = _request(env.engine, rid)
    assert req.status == EditStatus.FAILED
    assert "source changed" in (req.error or "")
    assert not (req.result or {}).get("trim_applied")
    assert env.cuts == [] and env.rebuilds == []


def test_a_resume_after_the_rebuild_does_not_shift_the_capture_time_twice(trim_env):
    env = trim_env
    env.analysis()
    _set_clip(env.engine, env.clip_id, capture_time_utc=datetime(2026, 8, 22, 4, 22, 2))
    rid = _committed_trim(env, start=10.0, end=18.0,
                          result={"trim_applied": True, "rendition_remade": True})

    run_one_edit_request(env.settings)

    assert _request(env.engine, rid).status == EditStatus.DONE
    assert env.cuts == [] and env.rebuilds == []
    assert _clip(env.engine, env.clip_id).capture_time_utc == datetime(2026, 8, 22, 4, 22, 2)


def test_retry_after_a_failed_rebuild_remakes_only_the_rendition(trim_env, monkeypatch):
    env = trim_env
    env.parse(10.0, 18.0)
    env.analysis()
    monkeypatch.setattr(process, "process_clip", MagicMock(side_effect=RuntimeError("oom")))
    rid = _create(env.clip_id, note="trim to 10–18")["id"]

    run_one_edit_request(env.settings)

    req = _request(env.engine, rid)
    assert req.status == EditStatus.FAILED
    assert req.error == "The original is trimmed but the video didn't rebuild. Try again."
    with Session(env.engine) as s:
        assert clip_edit.blocking_request(s, env.clip_id) is not None  # Post/export held

    rebuilt: list = []
    monkeypatch.setattr(process, "process_clip", lambda p, cid: rebuilt.append(cid) or ProcessResult(
        p, p, 8.0, False))
    retry_request(env.clip_id, rid, settings=env.settings)
    run_one_edit_request(env.settings)

    assert _request(env.engine, rid).status == EditStatus.DONE
    assert len(env.cuts) == 1 and rebuilt == [env.clip_id]
    with Session(env.engine) as s:
        assert clip_edit.blocking_request(s, env.clip_id) is None


def test_a_failed_analysis_after_a_trim_holds_post_and_marks_the_clip_edited(trim_env):
    env = trim_env
    env.parse(10.0, 18.0)
    env.analysis(ok=False)
    rid = _create(env.clip_id, note="trim to 10–18")["id"]

    run_one_edit_request(env.settings)

    req = _request(env.engine, rid)
    assert req.status == EditStatus.FAILED
    assert req.error == "Trimmed, but the analysis failed. Try again."
    assert _clip(env.engine, env.clip_id).edited_at is not None
    with Session(env.engine) as s:
        blocker = clip_edit.blocking_request(s, env.clip_id)
        assert blocker is not None and blocker.id == rid


def test_retry_after_a_failed_analysis_posts_no_second_dm_video(trim_env, monkeypatch):
    env = trim_env
    # trim_env's other stubs stay: only the repost runs for real here, and the
    # rebuilt rendition is the (real) source file, so the upload finds a file.
    monkeypatch.setattr(export_slack, "repost_dm_after_trim", _REAL_REPOST)
    monkeypatch.setattr(process, "process_clip", lambda p, cid: ProcessResult(p, p, 8.0, False))
    client = MagicMock()
    client.conversations_open.return_value = {"channel": {"id": "D0DEVON"}}
    client.files_upload_v2.return_value = {"files": [{"id": "F2"}]}
    client.chat_postMessage.return_value = {"ts": "2.0"}
    monkeypatch.setattr(export_slack, "_web_client", lambda s: client)
    slack = env.settings.model_copy(update={
        "slack_bot_token": "xoxb", "slack_app_token": "xapp", "slack_channel": "#kf",
        "slack_upload_settle_s": 0.0,
    })
    with Session(env.engine) as s:
        s.add(Export(clip_id=env.clip_id, target="slack", dm_message_ts="1.0",
                     status=ExportStatus.DM_SENT))
        s.commit()
    _set_clip(env.engine, env.clip_id, web_rendition_path=str(env.src))
    rid = _committed_trim(env, start=10.0, end=18.0)
    env.analysis(ok=False)

    run_one_edit_request(slack)
    assert _request(env.engine, rid).status == EditStatus.FAILED
    assert client.files_upload_v2.call_count == 1 and client.chat_postMessage.call_count == 1

    env.analysis(ok=True)
    retry_request(env.clip_id, rid, settings=slack)
    run_one_edit_request(slack)

    assert _request(env.engine, rid).status == EditStatus.DONE
    assert client.files_upload_v2.call_count == 1  # no second video
    assert client.chat_postMessage.call_count == 1  # no second card


def test_an_unparseable_trim_fails_before_anything_is_cut(trim_env, monkeypatch):
    env = trim_env
    monkeypatch.setattr(
        clip_edit, "parse_intent",
        MagicMock(side_effect=clip_edit.IntentFailed("bad_intent")),
    )
    rid = _create(env.clip_id, note="trim it weird")["id"]
    run_one_edit_request(env.settings)
    req = _request(env.engine, rid)
    assert req.status == EditStatus.FAILED
    assert req.error == "I couldn't tell what to cut. Try something like “keep 10–18s”."
    assert req.intent is None and env.cuts == []


def test_a_first_503_on_the_parse_stores_the_kind_for_the_retry(trim_env, monkeypatch):
    env = trim_env
    monkeypatch.setattr(
        clip_edit, "parse_intent",
        MagicMock(side_effect=clip_edit.IntentFailed("dgx_no_vision", dgx_error="dgx_no_vision")),
    )
    rid = _create(env.clip_id, note="trim to 10–18")["id"]
    run_one_edit_request(env.settings)
    req = _request(env.engine, rid)
    assert req.error == "The analyzer is busy. Try again in a few minutes."
    assert req.result is not None and req.result["dgx_error"] == "dgx_no_vision"


def test_a_source_outside_the_drop_fails_the_trim_with_the_guards_detail(trim_env):
    env = trim_env
    env.parse(10.0, 18.0)
    _set_clip(env.engine, env.clip_id, original_path="/elsewhere/clip.mp4")
    rid = _create(env.clip_id, note="trim to 10–18")["id"]
    run_one_edit_request(env.settings)
    req = _request(env.engine, rid)
    assert req.status == EditStatus.FAILED
    assert req.error is not None and "outside the drop; refusing to trim" in req.error
    assert env.cuts == []


def test_trim_result_text_formats_the_exact_span():
    trim_ = {"snapped_start_s": 10.0, "end_s": 18.0, "source_duration_s": 45.0}
    assert clip_edit.trim_result_text(trim_) == "Trimmed to 0:10.0–0:18.0 (8.0s of 45.0s)"
    assert clip_edit.trim_span_text({**trim_, "end_s": 99.0}) == "0:10.0–0:45.0"
    assert clip_edit.format_cut_time(59.96) == "1:00.0"


def test_the_rebuild_computes_the_capture_time_from_the_stored_pre_trim_value(trim_env):
    # Absolute, never a delta on the current value: whatever the row holds when the
    # rebuild runs, the result is capture_time_before − the cut tail.
    env = trim_env
    env.analysis()
    _set_clip(env.engine, env.clip_id, capture_time_utc=datetime(2026, 8, 22, 4, 22, 2))
    tmp = env.src.with_name("landed")
    tmp.write_bytes(b"cut")
    os.replace(tmp, env.src)
    env.kept = 8.0
    _committed_trim(env, start=10.0, end=18.0, result={"trim_applied": True})

    run_one_edit_request(env.settings)

    assert _clip(env.engine, env.clip_id).capture_time_utc == datetime(2026, 8, 22, 4, 22, 2)


def test_retry_after_a_failed_analysis_relinks_co_op_only_once(trim_env):
    # relink_after_trim adds the start cut to a MANUAL offset, so a second run
    # would shift it twice.
    env = trim_env
    env.parse(10.0, 18.0)
    env.analysis(ok=False)
    rid = _create(env.clip_id, note="trim to 10–18")["id"]
    run_one_edit_request(env.settings)
    assert env.relinks == [10.0]

    env.analysis(ok=True)
    retry_request(env.clip_id, rid, settings=env.settings)
    run_one_edit_request(env.settings)

    req = _request(env.engine, rid)
    assert req.status == EditStatus.DONE, req.error
    assert env.relinks == [10.0]
    assert req.result is not None and req.result["coop_relinked"] is True


def test_the_rebuild_moves_the_capture_time_for_every_time_source(trim_env):
    # coop._clip_interval reads every clip's time as the END instant.
    env = trim_env
    env.parse(10.0, 18.0)
    env.analysis()
    _set_clip(env.engine, env.clip_id, time_source=TimeSource.CONTAINER)
    _create(env.clip_id, note="trim to 10–18")
    run_one_edit_request(env.settings)
    assert _clip(env.engine, env.clip_id).capture_time_utc == datetime(2026, 8, 22, 4, 22, 2)


def test_a_trim_that_fails_before_its_cut_is_re_pinned_on_retry(trim_env, monkeypatch):
    # The pinned inode is what failed; reusing it would fail every Retry the same way.
    env = trim_env
    env.parse(10.0, 18.0)
    env.analysis()
    monkeypatch.setattr(trim, "cut_source", MagicMock(side_effect=trim.TrimFailed("source changed")))
    rid = _create(env.clip_id, note="trim to 10–18")["id"]

    run_one_edit_request(env.settings)

    req = _request(env.engine, rid)
    assert req.status == EditStatus.FAILED
    assert req.error == "Couldn't trim the clip (source changed). The original is untouched."
    assert req.intent is None

    cuts: list = []
    monkeypatch.setattr(trim, "cut_source", lambda src, *a, **k: cuts.append(k["expected_ino"]) or 8.0)
    env.src.unlink()
    env.src.write_bytes(b"resynced")  # a new inode
    new_ino = env.src.stat().st_ino
    retry_request(env.clip_id, rid, settings=env.settings)
    run_one_edit_request(env.settings)

    req = _request(env.engine, rid)
    assert req.status == EditStatus.DONE, req.error
    assert cuts == [new_ino]


def test_a_failed_rebuild_keeps_the_pinned_intent(trim_env, monkeypatch):
    env = trim_env
    env.parse(10.0, 18.0)
    env.analysis()
    monkeypatch.setattr(process, "process_clip", MagicMock(side_effect=RuntimeError("oom")))
    rid = _create(env.clip_id, note="trim to 10–18")["id"]
    run_one_edit_request(env.settings)
    req = _request(env.engine, rid)
    assert req.status == EditStatus.FAILED
    assert req.intent is not None and req.intent["trim"]["snapped_start_s"] == 10.0


def test_a_trim_whose_kept_part_would_be_under_a_second_cuts_nothing(trim_env, monkeypatch):
    env = trim_env
    env.parse(10.0, 18.0)
    monkeypatch.setattr(trim, "probe_duration", lambda p: 10.5)  # the source is shorter than the row
    rid = _create(env.clip_id, note="trim to 10–18")["id"]
    run_one_edit_request(env.settings)
    req = _request(env.engine, rid)
    assert req.status == EditStatus.FAILED
    assert req.error is not None and "under a second" in req.error
    assert req.intent is None and env.cuts == []


def test_claiming_a_request_disarms_the_clips_automatic_retry(trim_env, monkeypatch):
    # An armed retry would run a second, unsteered analysis on the trimmed clip.
    env = trim_env
    monkeypatch.setattr(worker, "get_settings", lambda: env.settings)
    detect_spy = MagicMock()
    monkeypatch.setattr(worker, "_detect", detect_spy)
    _set_clip(env.engine, env.clip_id, detection_attempted_at=datetime(2026, 8, 22, tzinfo=UTC),
              detection_retry_count=1, detection_next_retry_at=datetime(2026, 8, 22))
    env.parse(10.0, 18.0)
    env.analysis(ok=False)
    _create(env.clip_id, note="trim to 10–18")

    run_one_edit_request(env.settings)

    clip = _clip(env.engine, env.clip_id)
    assert clip.detection_next_retry_at is None and clip.detection_retry_count is None
    assert worker._detect_one_pending() is False
    detect_spy.assert_not_called()


def test_a_never_analyzed_clip_with_a_request_is_left_to_the_request(trim_env, monkeypatch):
    # A recent clip whose automatic detection never ran, and whose owner's request
    # failed: the reconcile must not run an unsteered analysis (and a strand DM) on
    # it, because the owner's Retry is what analyzes it.
    env = trim_env
    monkeypatch.setattr(worker, "get_settings", lambda: env.settings)
    detect_spy, export_spy = MagicMock(), MagicMock()
    monkeypatch.setattr(worker, "_detect", detect_spy)
    monkeypatch.setattr(worker, "_export", export_spy)
    _set_clip(env.engine, env.clip_id, detection_attempted_at=None, created_at=utcnow())
    assert _clip(env.engine, env.clip_id).detection_attempted_at is None
    env.parse(10.0, 18.0)
    env.analysis(ok=False)
    rid = _create(env.clip_id, note="trim to 10–18")["id"]

    run_one_edit_request(env.settings)

    assert _request(env.engine, rid).status == EditStatus.FAILED
    assert worker._detect_one_pending() is False
    detect_spy.assert_not_called()
    export_spy.assert_not_called()


def test_request_dict_formats_the_trim_lines_for_both_surfaces(trim_env):
    env = trim_env
    env.parse(10.0, 18.0)
    env.analysis()
    rid = _create(env.clip_id, note="trim to 10–18")["id"]
    queued = clip_edit.request_dict(_request(env.engine, rid))
    assert queued["trim_span"] is None and queued["trim_result"] is None  # not pinned yet

    run_one_edit_request(env.settings)

    done = clip_edit.request_dict(_request(env.engine, rid))
    assert done["trim_span"] == "0:10.0–0:18.0"
    assert done["trim_result"] == "Trimmed to 0:10.0–0:18.0 (8.0s of 20.0s)"
    assert done["trim_dropped"] is False


@pytest.mark.parametrize(
    ("dropped", "text"),
    [
        ({"reason": "past_end", "start_s": 14.0, "end_s": 25.0, "duration_s": 20.0},
         "Not trimmed: 0:14.0–0:25.0 runs past the clip’s end (0:20.0), so nothing was cut"),
        # A row from before the drop record carried a bare True.
        (True, clip_edit.TRIM_DROPPED_TEXT),
    ],
)
def test_a_dropped_trim_says_why_nothing_was_cut_on_both_surfaces(trim_env, monkeypatch, dropped, text):
    # The note read like a trim but validate_intent dropped it: the result line must
    # say why, as a warning, not read as a plain "Updated" (D1 has no confirm, so
    # this line is where it shows).
    env = trim_env
    monkeypatch.setattr(
        clip_edit, "parse_intent",
        lambda n, d, s, *, prior_error, clip_id=None, session_key=None: {
            "trim": None, "analysis_note": n, "trim_dropped": dropped, "provider": "dgx", "model": "m",
        },
    )
    env.analysis()
    rid = _create(env.clip_id, note="trim to 14–25, the ragdoll at 0:37")["id"]
    run_one_edit_request(env.settings)

    done = clip_edit.request_dict(_request(env.engine, rid))
    assert done["status"] == "done" and done["trim_span"] is None
    assert done["trim_result"] == text and done["trim_dropped"] is True
    assert env.cuts == []
    line = export_slack._edit_status_line(done)
    assert line is not None and line.startswith(":warning:") and text in line


def test_a_declined_trim_shows_the_models_reason_as_a_warning(trim_env, monkeypatch):
    env = trim_env
    reason = "You didn't say which part is <boring> & where it ends"
    monkeypatch.setattr(
        clip_edit, "parse_intent",
        lambda n, d, s, *, prior_error, clip_id=None, session_key=None: {
            "trim": None, "analysis_note": n, "trim_declined": reason, "provider": "dgx", "model": "m",
        },
    )
    env.analysis()
    rid = _create(env.clip_id, note="trim out the boring part")["id"]
    run_one_edit_request(env.settings)

    done = clip_edit.request_dict(_request(env.engine, rid))
    assert done["trim_result"] == f"Not trimmed: {reason}" and done["trim_dropped"] is True
    assert env.cuts == []
    line = export_slack._edit_status_line(done)
    # The model's words are escaped for mrkdwn, so they can't open a link or a mention.
    assert line is not None and line.startswith(":warning:")
    assert "&lt;boring&gt; &amp; where" in line


@pytest.mark.parametrize(
    ("dropped", "text"),
    [
        ({"reason": "unreadable", "duration_s": 20.0}, "couldn’t read a span"),
        ({"reason": "not_in_note", "duration_s": 20.0}, "didn’t match the ones in your note"),
        ({"reason": "nothing_left", "start_s": 0.0, "end_s": -10.0, "duration_s": 20.0},
         "would leave nothing of the 20.0s clip"),
        ({"reason": "too_short", "start_s": 10.0, "end_s": 10.8, "duration_s": 20.0},
         "0:10.0–0:10.8 is under the 1s minimum"),
        ({"reason": "keeps_all", "start_s": 0.0, "end_s": 20.0, "duration_s": 20.0},
         "0:00.0–0:20.0 keeps the whole 20.0s clip"),
    ],
)
def test_each_drop_reason_has_its_own_line(dropped, text):
    assert text in clip_edit.trim_dropped_text(dropped)


# --- Failure detail in result (errors.describe), beside the human copy ---------

# The clock `create_request` pins for a note typed on the db fixture's uncut clip.
_NO_COPY_PIN = {"note_head_cut_s": 0.0, "note_served_duration_s": 20.0}


def test_a_crash_keeps_its_cause_in_the_result(db, monkeypatch, refresher):
    engine, clip_id = db

    def _boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(detect, "reanalyze_clip", _boom)
    rid = _create(clip_id)["id"]
    run_one_edit_request(CONFIGURED)
    req = _request(engine, rid)
    assert req.error == "Something went wrong. Try again."  # copy unchanged
    assert req.result == {**_NO_COPY_PIN, "error_detail": {"type": "RuntimeError", "message": "boom"}}


def test_a_failed_analysis_keeps_the_dgx_and_gemini_causes(db, monkeypatch, refresher):
    engine, clip_id = db
    attempts = [{"tier": "free", "model": "m", "type": "ServerError", "status": 500}]

    def _fails(clip_id, *, note, request_id, prior_error=None, settings=None, diag=None, **k):
        assert diag is not None
        diag.update(
            dgx_error="dgx_unreachable",
            error_detail={"type": "URLError", "message": "refused"},
            fallback_error_detail={"type": "ServerError", "status": 500},
            gemini_attempts=attempts,
        )
        return "gemini:gemini_error"

    monkeypatch.setattr(detect, "reanalyze_clip", _fails)
    rid = _create(clip_id)["id"]
    run_one_edit_request(CONFIGURED)
    req = _request(engine, rid)
    assert req.error == "The analyzer couldn't be reached. Try again later."
    assert req.result == {
        **_NO_COPY_PIN,
        "dgx_error": "dgx_unreachable",
        "error_detail": {"type": "URLError", "message": "refused"},
        "fallback_error_detail": {"type": "ServerError", "status": 500},
        "gemini_attempts": attempts,
    }


def test_a_failed_intent_parse_keeps_its_cause(db, monkeypatch, refresher):
    engine, clip_id = db
    detail = {"error_detail": {"type": "URLError"},
              "fallback_error_detail": {"type": "ServerError", "status": 500}}
    monkeypatch.setattr(clip_edit, "parse_intent", MagicMock(side_effect=clip_edit.IntentFailed(
        "gemini:gemini_error", dgx_error="dgx_unreachable", detail=detail)))
    rid = _create(clip_id)["id"]
    run_one_edit_request(CONFIGURED)
    assert _request(engine, rid).result == {**_NO_COPY_PIN, "dgx_error": "dgx_unreachable", **detail}


def test_retry_drops_the_last_failures_detail_but_keeps_the_dgx_kind(db):
    engine, clip_id = db
    rid = _add_request(
        engine, clip_id, status=EditStatus.FAILED, error="x",
        result={"dgx_error": "dgx_no_vision", "error_detail": {"type": "HTTPError"},
                "gemini_attempts": [], "trim_applied": True},
    )
    retry_request(clip_id, rid, settings=CONFIGURED)
    assert _request(engine, rid).result == {"dgx_error": "dgx_no_vision", "trim_applied": True}


def test_a_failed_rebuild_keeps_process_clips_error(trim_env, monkeypatch):
    env = trim_env
    env.parse(10.0, 18.0)
    env.analysis()
    monkeypatch.setattr(process, "process_clip", MagicMock(
        side_effect=RuntimeError("ffmpeg encode failed: Conversion failed!")))
    rid = _create(env.clip_id, note="trim to 10–18")["id"]
    run_one_edit_request(env.settings)
    req = _request(env.engine, rid)
    assert req.error == "The original is trimmed but the video didn't rebuild. Try again."
    assert req.result is not None
    assert req.result["error_detail"] == {
        "type": "RuntimeError", "message": "ffmpeg encode failed: Conversion failed!",
    }


def test_a_failed_cut_keeps_ffmpegs_stderr(trim_env, monkeypatch):
    env = trim_env
    env.parse(10.0, 18.0)
    tail = "[mp4 @ 0x1] Could not find tag for codec pcm_s16le\nConversion failed!"

    def _cut_fails(*a, **k):
        raise trim.TrimFailed(f"ffmpeg failed: {tail[-20:]}", stderr=tail)

    monkeypatch.setattr(trim, "cut_source", _cut_fails)
    rid = _create(env.clip_id, note="trim to 10–18")["id"]
    run_one_edit_request(env.settings)
    req = _request(env.engine, rid)
    assert req.error is not None and req.error.startswith("Couldn't trim the clip (ffmpeg failed:")
    assert req.result is not None and req.result["error_detail"]["stderr"] == tail


# --- progress stages (the web box's spinner label, the DM card's working line) ------


@pytest.fixture
def stages():
    """Every (stage, stage_label) the request row is flushed with, in order,
    consecutive repeats folded (a `result`-only update re-flushes the same pair)."""
    seen: list[tuple[str | None, str | None]] = []

    def _record(mapper, connection, target):
        pair = (target.stage, target.stage_label)
        if not seen or seen[-1] != pair:
            seen.append(pair)

    event.listen(ClipEditRequest, "after_update", _record)
    yield seen
    event.remove(ClipEditRequest, "after_update", _record)


def _reanalyze_reporting(engine, steps):
    """A reanalyze_clip stand-in that reports `steps` ((stage, info) pairs) through
    `progress` the way the real one does, then lands a verdict."""

    def _f(clip_id, *, note, request_id, progress=None, diag=None, **k):
        for stage, info in steps:
            if progress is not None:
                progress(stage, **info)
        return _reanalyze_ok(engine)(clip_id, note=note, request_id=request_id, diag=diag)

    return _f


_DGX_STEPS = [
    ("transcribing", {}), ("sampling", {"frames": 40}), ("analyzing_dgx", {}), ("writing", {}),
]


def test_a_reanalysis_records_each_stage_in_order(db, monkeypatch, refresher, stages):
    engine, clip_id = db
    monkeypatch.setattr(detect, "reanalyze_clip", _reanalyze_reporting(engine, _DGX_STEPS))
    rid = _create(clip_id, note="the ragdoll")["id"]

    run_one_edit_request(CONFIGURED)

    assert stages == [
        ("reading", "Reading your note…"),
        ("transcribing", "Transcribing audio…"),
        ("sampling", "Pulling 40 frames…"),
        ("analyzing_dgx", "Analyzing on the DGX…"),
        ("writing", "Writing the title and caption…"),
        ("done", "Done"),
    ]
    req = _request(engine, rid)
    assert (req.stage, req.stage_label) == ("done", "Done")


def test_a_plain_rerun_starts_without_reading_a_note(db, monkeypatch, refresher, stages):
    engine, clip_id = db
    monkeypatch.setattr(detect, "reanalyze_clip", _reanalyze_ok(engine))
    _create(clip_id, note="")
    run_one_edit_request(CONFIGURED)
    assert stages[0] == ("reading", "Starting…")


def test_a_trim_records_each_stage_in_order(trim_env, monkeypatch, stages):
    env = trim_env
    env.parse(10.1, 18.0, note="the double kill")
    monkeypatch.setattr(detect, "reanalyze_clip", _reanalyze_reporting(env.engine, _DGX_STEPS))
    rid = _create(env.clip_id, note="trim to 10–18, the double kill")["id"]

    run_one_edit_request(env.settings)

    assert _request(env.engine, rid).status == EditStatus.DONE
    assert [label for _stage, label in stages] == [
        "Reading your note…",
        "Cutting to 0:10.0–0:18.0…",
        "Rebuilding the video…",
        "Updating Slack…",
        "Transcribing audio…",
        "Pulling 40 frames…",
        "Analyzing on the DGX…",
        "Writing the title and caption…",
        "Done",
    ]


def test_a_failed_request_ends_on_the_failed_stage(db, monkeypatch, refresher, stages):
    engine, clip_id = db
    monkeypatch.setattr(detect, "reanalyze_clip", _reanalyze_fails("no_frames"))
    rid = _create(clip_id)["id"]
    run_one_edit_request(CONFIGURED)
    req = _request(engine, rid)
    assert (req.stage, req.stage_label) == ("failed", "Failed")


def test_retry_clears_the_stage(db):
    engine, clip_id = db
    rid = _add_request(engine, clip_id, status=EditStatus.FAILED, stage="failed",
                       stage_label="Failed")
    out = retry_request(clip_id, rid, settings=CONFIGURED)
    assert out["stage"] is None and out["stage_label"] is None


def test_a_requeued_request_clears_its_stage(db):
    engine, clip_id = db
    rid = _add_request(engine, clip_id, status=EditStatus.RUNNING, attempts=1,
                       stage="analyzing_dgx", stage_label="Analyzing on the DGX…")
    requeue_interrupted()
    req = _request(engine, rid)
    assert req.status == EditStatus.QUEUED and req.stage is None and req.stage_label is None


def _real_reanalysis(engine, clip_id, monkeypatch, tmp_path, *, duration_s):
    """Run the real detect.reanalyze_clip under the runner, with ffmpeg, ASR, and
    the poster cut stubbed at detect's boundary."""
    rendition = tmp_path / "r.mp4"
    rendition.write_bytes(b"mp4")
    frame = tmp_path / "f_0001.jpg"
    frame.write_bytes(b"\xff\xd8\xff")
    _set_clip(engine, clip_id, web_rendition_path=str(rendition), duration_s=duration_s)
    monkeypatch.setattr(detect, "sample_frames", lambda rendition, n, dest, **_diag: [(frame, 1.0)])
    monkeypatch.setattr(detect, "transcribe", lambda *a, **k: None)
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: None)


@pytest.mark.parametrize(("duration_s", "frames"), [(20.0, 40), (45.0, 80), (120.0, 80), (300.0, 80)])
def test_the_frames_label_counts_what_this_clip_samples(
    db, monkeypatch, refresher, stages, tmp_path, duration_s, frames
):
    engine, clip_id = db
    _real_reanalysis(engine, clip_id, monkeypatch, tmp_path, duration_s=duration_s)
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: {"title": "t", "confidence": 0.5})
    rid = _create(clip_id)["id"]

    run_one_edit_request(CONFIGURED)

    assert _request(engine, rid).status == EditStatus.DONE
    assert ("sampling", f"Pulling {frames} frames…") in stages


def test_the_label_switches_to_gemini_when_the_fallback_runs(
    db, monkeypatch, refresher, stages, tmp_path
):
    engine, clip_id = db
    _real_reanalysis(engine, clip_id, monkeypatch, tmp_path, duration_s=20.0)

    def _dgx_down(*a, diag=None, **k):
        if diag is not None:
            diag["error"] = "dgx_unreachable"

    monkeypatch.setattr(detect, "call_vlm", _dgx_down)
    monkeypatch.setattr(detect, "call_gemini_vlm",
                        lambda *a, **k: {"title": "t", "confidence": 0.5})
    settings = CONFIGURED.model_copy(update={"gemini_api_key": "test-key"})
    rid = _create(clip_id, settings=settings)["id"]

    run_one_edit_request(settings)

    assert _request(engine, rid).status == EditStatus.DONE
    labels = [label for _stage, label in stages]
    assert labels[labels.index("Analyzing on the DGX…") + 1] == "Analyzing with Gemini…"


def test_a_real_reanalysis_transcribes_then_samples_then_analyzes(
    db, monkeypatch, refresher, stages, tmp_path
):
    """The labels follow the work: ASR runs under "Transcribing audio…", frames
    are pulled after it, and "Analyzing on the DGX…" is set only as the model call
    starts."""
    engine, clip_id = db
    _real_reanalysis(engine, clip_id, monkeypatch, tmp_path, duration_s=20.0)
    events: list[str] = []
    frame = tmp_path / "f_0001.jpg"

    def _transcribe(*a, **k):
        events.append(f"asr ran after {stages[-1][0]}")
        return "[0:01] nice"

    def _sample(rendition, n, dest, **_diag):
        events.append(f"ffmpeg ran after {stages[-1][0]}")
        return [(frame, 1.0)]

    def _vlm(*a, **k):
        events.append(f"model ran after {stages[-1][0]}")
        return {"title": "t", "confidence": 0.5}

    monkeypatch.setattr(detect, "transcribe", _transcribe)
    monkeypatch.setattr(detect, "sample_frames", _sample)
    monkeypatch.setattr(detect, "call_vlm", _vlm)
    settings = CONFIGURED.model_copy(update={"asr_enabled": True, "asr_base_url": "http://asr.test"})
    rid = _create(clip_id, settings=settings)["id"]

    run_one_edit_request(settings)

    assert _request(engine, rid).status == EditStatus.DONE
    assert [stage for stage, _label in stages] == [
        "reading", "transcribing", "sampling", "analyzing_dgx", "writing", "done",
    ]
    assert events == [
        "asr ran after transcribing", "ffmpeg ran after sampling", "model ran after analyzing_dgx",
    ]


def test_no_transcribing_stage_when_asr_is_off(db, monkeypatch, refresher, stages, tmp_path):
    engine, clip_id = db
    _real_reanalysis(engine, clip_id, monkeypatch, tmp_path, duration_s=20.0)
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: {"title": "t", "confidence": 0.5})
    _create(clip_id)

    run_one_edit_request(CONFIGURED)

    assert [stage for stage, _label in stages] == [
        "reading", "sampling", "analyzing_dgx", "writing", "done",
    ]


def test_the_card_is_refreshed_only_when_the_stage_changes(db, monkeypatch, refresher):
    engine, clip_id = db
    repeated = [("sampling", {"frames": 40}), ("sampling", {"frames": 40}),
                ("analyzing_dgx", {}), ("analyzing_dgx", {}), ("writing", {})]
    monkeypatch.setattr(detect, "reanalyze_clip", _reanalyze_reporting(engine, repeated))
    _create(clip_id)

    run_one_edit_request(CONFIGURED)

    # Claim (reading), sampling, analyzing, terminal: a repeat is no change, and
    # writing is too short-lived to be worth a chat.update.
    assert refresher.call_count == 4


def test_a_stage_write_failure_does_not_fail_the_request(db, monkeypatch, refresher, caplog):
    engine, clip_id = db

    def _locked(*a, **k):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(clip_edit, "_write_stage", _locked)
    monkeypatch.setattr(detect, "reanalyze_clip", _reanalyze_reporting(engine, _DGX_STEPS))
    rid = _create(clip_id)["id"]

    run_one_edit_request(CONFIGURED)

    req = _request(engine, rid)
    assert req.status == EditStatus.DONE and req.error is None
    assert "could not record stage 'sampling'" in caplog.text


def test_the_request_dict_carries_the_stage(db):
    engine, clip_id = db
    _add_request(engine, clip_id, status=EditStatus.RUNNING, stage="sampling",
                 stage_label="Pulling 90 frames…")
    out = clip_edit.latest_request(clip_id)
    assert out is not None
    assert (out["stage"], out["stage_label"]) == ("sampling", "Pulling 90 frames…")


def test_the_frames_label_is_singular_for_one_frame():
    assert clip_edit.stage_label("sampling", frames=1) == "Pulling 1 frame…"


# --- Undo trim ------------------------------------------------------------------


@pytest.fixture
def undo_env(trim_env, monkeypatch):
    """trim_env whose stubbed cut links the backup first (as cut_source does) and
    writes its length into the file ("cut:8.0"), so probes and the rebuild read
    the length of whatever the source now holds, and a real `trim.restore_source`
    runs against real files. `env.trim(...)` runs one trim through the runner and
    returns its request id."""
    env = trim_env

    def _probe(path):
        data = path.read_bytes()
        return float(data[4:]) if data.startswith(b"cut:") else SOURCE_LEN

    def _cut(src, snapped, end, dur, *, expected_ino, backup):
        env.cuts.append((snapped, end, expected_ino, backup.name))
        backup.parent.mkdir(parents=True, exist_ok=True)
        os.link(src, backup)
        tmp = src.with_name(src.name + ".new")
        tmp.write_bytes(f"cut:{end - snapped}".encode())
        os.replace(tmp, src)
        env.kept = end - snapped
        return env.kept

    def _process(path, cid):
        env.rebuilds.append(cid)
        return ProcessResult(path, path, _probe(path), False, {"mode": "mix"})

    monkeypatch.setattr(trim, "probe_duration", _probe)
    monkeypatch.setattr(trim, "cut_source", _cut)
    monkeypatch.setattr(process, "process_clip", _process)
    env.original_ino = env.src.stat().st_ino

    def _trim(start=10.0, end=18.0, note="the double kill") -> int:
        env.parse(start, end, note=note)
        env.analysis()
        rid = _create(env.clip_id, note=f"trim to {start}–{end}, {note}")["id"]
        run_one_edit_request(env.settings)
        assert _request(env.engine, rid).status == EditStatus.DONE
        return rid

    env.trim = _trim
    return env


def _undo(env, **kw) -> dict:
    kw.setdefault("settings", env.settings)
    return clip_edit.create_undo_request(
        env.clip_id, FILENAME, source="web", requested_by_user_id=1, **kw
    )


def _backup(env, trim_rid):
    return trim.backup_path(env.settings, env.clip_id, trim_rid)


def test_undo_restores_the_original_rebuilds_relinks_and_reanalyzes_once(undo_env, stages):
    env = undo_env
    trim_rid = env.trim()
    assert not_none(clip_edit.latest_request(env.clip_id, env.settings))["undo_available"] is True

    uid = _undo(env)["id"]
    assert run_one_edit_request(env.settings) is True

    req = _request(env.engine, uid)
    assert req.status == EditStatus.DONE, req.error
    assert req.kind == clip_edit.UNDO_KIND
    assert env.src.read_bytes() == b"original"
    assert env.src.stat().st_ino == env.original_ino  # the backup's inode, not a copy
    assert not _backup(env, trim_rid).exists()  # consumed
    assert not list(env.src.parent.glob("*.kftrim.part"))
    assert req.result is not None
    assert req.result["restored"] and req.result["rendition_remade"] and req.result["coop_relinked"]
    assert (req.result["duration_before"], req.result["duration_after"]) == (8.0, SOURCE_LEN)
    assert (_request(env.engine, trim_rid).result or {})["undone_by"] == uid
    # Co-op: the trim moved the start 10s later, the Undo moves it back.
    assert env.relinks == [10.0, -10.0]
    assert env.reposts == [env.clip_id, env.clip_id]
    # One analysis, with the trim's analysis note, on the untrimmed timeline.
    assert env.analyses[-1] == {"note": "the double kill", "trim_offset_s": None}
    assert len(env.analyses) == 2
    clip = _clip(env.engine, env.clip_id)
    assert clip.duration_s == SOURCE_LEN
    assert clip.capture_time_utc == datetime(2026, 8, 22, 4, 22, 4)  # the stored pre-trim value
    out = clip_edit.latest_request(env.clip_id, env.settings)
    assert out is not None and out["trim_result"] == "Trim undone. Back to 20.0s"
    assert out["undo_available"] is False  # one trim, walked all the way back
    # In order (the fixture also sees the trim row's own "Done" re-flushed by `undone_by`).
    labels = iter(label for _stage, label in stages)
    assert all(step in labels for step in (
        "Restoring the original…", "Rebuilding the video…", "Updating Slack…", "Done",
    ))


def test_undo_passes_the_undo_retired_text_to_the_repost(undo_env, monkeypatch):
    env = undo_env
    env.trim()
    seen: list = []
    monkeypatch.setattr(export_slack, "repost_dm_after_trim",
                        lambda cid, *, request_id, settings, retired_text: seen.append(retired_text))
    _undo(env)
    run_one_edit_request(env.settings)
    assert seen == ["Trim undone, original below."]


class _Crash(BaseException):
    """A process death: run_one_edit_request catches Exception, not this."""


def test_a_crash_after_the_restore_resumes_without_restoring_twice(undo_env, monkeypatch):
    env = undo_env
    trim_rid = env.trim()
    uid = _undo(env)["id"]
    real_restore = trim.restore_source
    restores: list = []

    def _restore_then_die(*a, **k):
        restores.append(1)
        real_restore(*a, **k)
        raise _Crash

    monkeypatch.setattr(trim, "restore_source", _restore_then_die)
    with pytest.raises(_Crash):
        run_one_edit_request(env.settings)
    assert env.src.read_bytes() == b"original"
    assert _request(env.engine, uid).status == EditStatus.RUNNING
    requeue_interrupted()

    run_one_edit_request(env.settings)

    req = _request(env.engine, uid)
    assert req.status == EditStatus.DONE, req.error
    assert restores == [1]  # the resume saw the backup's inode in place and skipped
    assert env.src.read_bytes() == b"original"
    assert not _backup(env, trim_rid).exists()
    assert env.relinks == [10.0, -10.0]


def test_retry_after_a_failed_analysis_restores_and_relinks_only_once(undo_env, monkeypatch):
    env = undo_env
    env.trim()
    uid = _undo(env)["id"]
    env.analysis(ok=False)
    run_one_edit_request(env.settings)
    req = _request(env.engine, uid)
    assert req.status == EditStatus.FAILED
    assert req.error == "Trim undone, but the analysis failed. Try again."
    with Session(env.engine) as s:
        blocker = clip_edit.blocking_request(s, env.clip_id)
        assert blocker is not None and blocker.id == uid  # Post held until it lands

    monkeypatch.setattr(trim, "restore_source", lambda *a, **k: pytest.fail("restored twice"))
    env.analysis(ok=True)
    retry_request(env.clip_id, uid, settings=env.settings)
    run_one_edit_request(env.settings)

    assert _request(env.engine, uid).status == EditStatus.DONE
    assert env.relinks == [10.0, -10.0] and len(env.reposts) == 2


def test_a_missing_backup_offers_no_undo_and_refuses_one(undo_env):
    env = undo_env
    trim_rid = env.trim()
    _backup(env, trim_rid).unlink()

    assert not_none(clip_edit.latest_request(env.clip_id, env.settings))["undo_available"] is False
    with pytest.raises(clip_edit.EditNothingToUndo) as exc:
        _undo(env)
    assert exc.value.status == 409


def test_a_backup_gone_before_the_claim_fails_cleanly_and_touches_nothing(undo_env):
    env = undo_env
    trim_rid = env.trim()
    uid = _undo(env)["id"]
    _backup(env, trim_rid).unlink()

    run_one_edit_request(env.settings)

    req = _request(env.engine, uid)
    assert req.status == EditStatus.FAILED
    assert req.error == "Couldn't undo the trim (the original is gone). The video is untouched."
    assert env.src.read_bytes().startswith(b"cut:")
    assert (_request(env.engine, trim_rid).result or {}).get("undone_by") is None


def test_a_source_replaced_since_the_trim_is_never_overwritten(undo_env):
    env = undo_env
    env.trim()
    uid = _undo(env)["id"]
    env.src.write_bytes(b"the owner's re-export")  # probes as SOURCE_LEN, not the cut's 8s

    run_one_edit_request(env.settings)

    req = _request(env.engine, uid)
    assert req.status == EditStatus.FAILED and "source changed" in (req.error or "")
    assert env.src.read_bytes() == b"the owner's re-export"


def _replace_by_rename(path: Path, data: bytes) -> None:
    # How Resilio or an editor lands a file: a new inode under the same name.
    tmp = path.with_name(path.name + ".sync")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def test_a_same_length_file_put_there_since_the_trim_is_never_overwritten(undo_env):
    env = undo_env
    trim_rid = env.trim()
    assert (_request(env.engine, trim_rid).result or {})["trimmed_ino"] == env.src.stat().st_ino
    uid = _undo(env)["id"]
    _replace_by_rename(env.src, b"cut:8.0")  # other footage, probing at the cut's own 8s

    run_one_edit_request(env.settings)

    req = _request(env.engine, uid)
    assert req.status == EditStatus.FAILED and "source changed" in (req.error or "")
    assert env.src.read_bytes() == b"cut:8.0"
    assert _backup(env, trim_rid).read_bytes() == b"original"


def test_a_file_swapped_in_at_the_backup_path_is_never_restored(undo_env):
    env = undo_env
    trim_rid = env.trim()
    uid = _undo(env)["id"]
    _replace_by_rename(_backup(env, trim_rid), b"not the original")  # probes as SOURCE_LEN

    run_one_edit_request(env.settings)

    req = _request(env.engine, uid)
    assert req.status == EditStatus.FAILED and "the original changed" in (req.error or "")
    assert env.src.read_bytes().startswith(b"cut:")


def test_a_resume_keeps_the_backup_when_the_restored_file_was_replaced(undo_env, monkeypatch):
    # A death between the `restored` commit and the backup's unlink, then the drop
    # file replaced before the Retry: the backup is the only original left.
    env = undo_env
    trim_rid = env.trim()
    uid = _undo(env)["id"]
    real_samestat = os.path.samestat

    def _die_before_the_unlink(a, b):
        monkeypatch.setattr(trim.os.path, "samestat", real_samestat)
        raise _Crash

    monkeypatch.setattr(trim.os.path, "samestat", _die_before_the_unlink)
    with pytest.raises(_Crash):
        run_one_edit_request(env.settings)
    assert (_request(env.engine, uid).result or {}).get("restored") is True
    _replace_by_rename(env.src, b"cut:8.0")  # the PC's trimmed copy synced back
    requeue_interrupted()

    run_one_edit_request(env.settings)

    assert _backup(env, trim_rid).read_bytes() == b"original"


def test_undo_walks_back_one_trim_at_a_time(undo_env):
    env = undo_env
    first = env.trim(10.0, 18.0)
    second = env.trim(2.0, 6.0)  # 2–6 of the 8s cut
    assert env.src.read_bytes().startswith(b"cut:")

    _undo(env)
    run_one_edit_request(env.settings)
    assert (_request(env.engine, second).result or {}).get("undone_by") is not None
    assert not _backup(env, second).exists() and _backup(env, first).exists()
    assert not_none(clip_edit.latest_request(env.clip_id, env.settings))["undo_available"] is True

    _undo(env)
    run_one_edit_request(env.settings)
    assert env.src.read_bytes() == b"original"
    assert (_request(env.engine, first).result or {}).get("undone_by") is not None


def test_a_pruned_newest_backup_ends_the_walk_instead_of_skipping_a_trim(undo_env):
    env = undo_env
    first = env.trim(10.0, 18.0)
    second = env.trim(2.0, 6.0)
    _backup(env, second).unlink()
    assert _backup(env, first).exists()
    with Session(env.engine) as s:
        assert clip_edit.undo_target(s, env.clip_id, env.settings) is None


def test_undo_is_not_offered_after_a_later_reanalysis(undo_env):
    # The Undo's own reanalysis would overwrite that newer copy with the trim's note.
    env = undo_env
    env.trim()
    env.parse(0.0, SOURCE_LEN)  # parses as a keep-everything: no trim
    _create(env.clip_id, note="make the title punchier")
    run_one_edit_request(env.settings)
    assert not_none(clip_edit.latest_request(env.clip_id, env.settings))["undo_available"] is False
    with pytest.raises(clip_edit.EditNothingToUndo):
        _undo(env)


def test_undo_is_refused_while_a_request_is_active(undo_env):
    env = undo_env
    env.trim()
    _create(env.clip_id, note="the ragdoll")
    with pytest.raises(EditActive):
        _undo(env)


def test_undo_is_refused_while_a_failed_trim_awaits_its_analysis(undo_env):
    env = undo_env
    env.parse(10.0, 18.0)
    env.analysis(ok=False)
    _create(env.clip_id, note="trim to 10–18")
    run_one_edit_request(env.settings)
    with pytest.raises(EditNeedsRebuild):
        _undo(env)


def test_undo_refuses_a_stale_filename_a_clip_not_ready_and_no_analysis(undo_env):
    env = undo_env
    env.trim()
    with pytest.raises(EditFilenameMismatch):
        clip_edit.create_undo_request(env.clip_id, "other.mp4", source="web",
                                      requested_by_user_id=1, settings=env.settings)
    with pytest.raises(EditUnavailable):
        _undo(env, settings=UNCONFIGURED)
    _set_clip(env.engine, env.clip_id, status=ClipStatus.PROCESSING)
    with pytest.raises(EditClipNotReady):
        _undo(env)
    with pytest.raises(EditClipNotFound):
        clip_edit.create_undo_request(999, FILENAME, source="web", requested_by_user_id=1,
                                      settings=env.settings)


def test_a_running_undo_blocks_delete_and_offers_nothing(undo_env, monkeypatch):
    from squadcam_backend import clip_delete

    env = undo_env
    monkeypatch.setattr(clip_delete, "engine", env.engine)
    env.trim()
    _undo(env)
    assert not_none(clip_edit.latest_request(env.clip_id, env.settings))["undo_available"] is False
    with pytest.raises(clip_delete.ClipStatusConflict):
        clip_delete.delete_clip_core(env.clip_id, FILENAME, settings=env.settings)
    with Session(env.engine) as s:
        assert clip_edit.blocking_request(s, env.clip_id) is not None  # Post/export held


def test_undo_restores_a_manual_co_op_offset(undo_env, monkeypatch):
    from squadcam_backend import coop

    env = undo_env
    monkeypatch.setattr(trim, "relink_after_trim", coop.relink_after_trim)
    monkeypatch.setattr(coop, "engine", env.engine, raising=False)
    _set_clip(env.engine, env.clip_id, sync_offset_source="MANUAL", sync_offset_s=3.0)
    env.trim(10.0, 18.0)
    assert _clip(env.engine, env.clip_id).sync_offset_s == 13.0
    _undo(env)
    run_one_edit_request(env.settings)
    assert _clip(env.engine, env.clip_id).sync_offset_s == 3.0


# --- HUD record across a source change (hud-event-timeline 2.3) ----------------


def _hud_reread(env, monkeypatch) -> list:
    """Stand in for the HUD stage: record what the clip held when it ran, then store
    a fresh record, the way read_clip_hud would on the rebuilt rendition."""
    from squadcam_backend.hud import timeline

    seen: list = []

    def _read(clip_id, settings=None, *, only_if_missing=False):
        held = _clip(env.engine, clip_id).hud_events_json
        seen.append(held)
        if only_if_missing and held is not None:
            return None
        _set_clip(env.engine, clip_id, hud_events_json={"version": 1, "events": [], "n": len(seen)})
        return {}

    monkeypatch.setattr(timeline, "read_clip_hud", _read)
    return seen


def test_a_trim_nulls_the_hud_record_and_reanalysis_sees_the_re_read(trim_env, monkeypatch):
    env = trim_env
    _set_clip(env.engine, env.clip_id, hud_events_json={"version": 1, "events": [], "old": True})
    seen = _hud_reread(env, monkeypatch)
    at_analysis: list = []
    env.parse(10.0, 18.0)

    def _analysis(cid, *, note, request_id, diag=None, **k):
        at_analysis.append(_clip(env.engine, cid).hud_events_json)
        return _reanalyze_ok(env.engine)(cid, note=note, request_id=request_id, diag=diag)

    monkeypatch.setattr(detect, "reanalyze_clip", _analysis)
    rid = _create(env.clip_id, note="trim to 10–18")["id"]
    run_one_edit_request(env.settings)

    assert _request(env.engine, rid).status == EditStatus.DONE
    assert seen == [None]  # the rebuild nulled the old-origin record before the re-read
    assert at_analysis == [{"version": 1, "events": [], "n": 1}]


def test_an_undo_also_re_reads_the_hud_before_its_analysis(undo_env, monkeypatch):
    env = undo_env
    env.trim()
    _set_clip(env.engine, env.clip_id, hud_events_json={"version": 1, "events": [], "old": True})
    seen = _hud_reread(env, monkeypatch)
    uid = _undo(env)["id"]
    run_one_edit_request(env.settings)
    assert _request(env.engine, uid).status == EditStatus.DONE
    assert seen == [None]
    assert _clip(env.engine, env.clip_id).hud_events_json == {"version": 1, "events": [], "n": 1}


def test_a_plain_reanalysis_keeps_the_stored_hud_record(trim_env, monkeypatch):
    env = trim_env
    record = {"version": 1, "events": [], "kept": True}
    _set_clip(env.engine, env.clip_id, hud_events_json=record)
    seen = _hud_reread(env, monkeypatch)
    monkeypatch.setattr(clip_edit, "parse_intent", _reanalyze_only_intent)
    env.analysis()
    _create(env.clip_id, note="the ragdoll is the point")
    run_one_edit_request(env.settings)
    assert seen == []
    assert _clip(env.engine, env.clip_id).hud_events_json == record


# --- auto editor: Apply / Undo / Keep whole (auto-editor Phase 3) -----------------

# No DGX: rendering and repointing need no model.
NO_DGX = Settings(detect_enabled=False, slack_dm_on_ready=False)
_PROPOSAL = {"keep_start": 35.0, "keep_end": 45.0, "story": "bail-out into the RPG triple kill",
             "story_type": "clutch", "decision": "pending"}


@pytest.fixture
def auto_env(db, monkeypatch, refresher, tmp_path):
    """A 45 s clip with a pending story proposal and a real `renditions/{id}.mp4`;
    `process.process_span` writes the copy file, the DM repost is recorded, and any
    reanalysis fails the test."""
    from squadcam_backend import auto_edit

    engine, clip_id = db
    monkeypatch.setattr(auto_edit, "engine", engine)
    settings = CONFIGURED.model_copy(update={"media_root": tmp_path / "media"})
    settings.renditions_dir.mkdir(parents=True)
    rendition = settings.renditions_dir / f"{clip_id}.mp4"
    rendition.write_bytes(b"rendition")
    _set_clip(engine, clip_id, duration_s=45.0, web_rendition_path=str(rendition),
              detection_json={"title": "t", "best_frame_ts": 40.0},
              edit_json={"version": 1, "mode": None, "proposal": dict(_PROPOSAL)})
    env = MagicMock()
    env.engine, env.clip_id, env.settings, env.rendition = engine, clip_id, settings, rendition
    env.spans, env.reposts = [], []

    def _span(cid, start, end, s=None):
        env.spans.append((cid, start, end))
        out = settings.edited_dir / f"{cid}.mp4"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"copy")
        return ProcessResult(out, out, end - start, False)

    def _repost(cid, *, request_id, retired_text=export_slack.TRIM_RETIRED, **k):
        env.reposts.append(retired_text)

    def _no_analysis(*a, **k):
        raise AssertionError("an auto edit never reanalyzes")

    monkeypatch.setattr(process, "process_span", _span)
    monkeypatch.setattr(export_slack, "repost_dm_after_trim", _repost)
    monkeypatch.setattr(detect, "reanalyze_clip", _no_analysis)
    return env


def _auto(env, kind=clip_edit.AUTO_EDIT_KIND, **kw) -> dict:
    kw.setdefault("settings", env.settings)
    return clip_edit.create_auto_edit_request(
        env.clip_id, FILENAME, kind=kind, source="web", requested_by_user_id=1, **kw
    )


def test_apply_renders_the_proposal_as_the_copy_and_marks_it_accepted(auto_env, stages):
    env = auto_env
    rid = _auto(env)["id"]

    assert run_one_edit_request(env.settings) is True

    req = _request(env.engine, rid)
    assert req.status == EditStatus.DONE, req.error
    assert req.intent == {"auto_edit": {"keep_start": 35.0, "keep_end": 45.0}}
    assert env.spans == [(env.clip_id, 35.0, 45.0)]
    clip = _clip(env.engine, env.clip_id)
    edit = not_none(clip.edit_json)
    assert clip.web_rendition_path == edit["copy_path"] == str(env.settings.edited_dir / f"{env.clip_id}.mp4")
    assert edit["mode"] == "proposal" and (edit["keep_start"], edit["keep_end"]) == (35.0, 45.0)
    assert edit["proposal"]["decision"] == "accepted" and edit["proposal"]["source"] == "web"
    assert edit["proposal"]["decided_at"]
    assert clip.edited_at is not None  # a posted clip reads "Post again"
    assert env.reposts == [export_slack.TRIM_RETIRED]
    out = not_none(clip_edit.latest_request(env.clip_id, env.settings))
    assert out["kind"] == "auto_edit"
    assert out["trim_result"] == "Trimmed to 0:35.0–0:45.0 (10.0s of 45.0s)"
    labels = [label for _stage, label in stages]
    assert "Applying the trim…" in labels and "Updating Slack…" in labels


def test_apply_over_a_live_junk_copy_still_cuts_the_proposals_source_span(auto_env):
    """The card shows the proposal on the copy's clock; Apply renders the stored
    source-time span from the untouched rendition."""
    from squadcam_backend import auto_edit

    env = auto_env
    copy = env.settings.edited_dir / f"{env.clip_id}.mp4"
    copy.parent.mkdir(parents=True)
    copy.write_bytes(b"junk copy")
    _set_clip(env.engine, env.clip_id, web_rendition_path=str(copy), edit_json={
        "version": 1, "mode": "auto", "keep_start": 11.0, "keep_end": 45.0,
        "reasons": ["previous_life", "deploy_screen"], "copy_path": str(copy),
        "copy_duration_s": 34.0, "proposal": dict(_PROPOSAL)})
    clip = _clip(env.engine, env.clip_id)
    assert auto_edit.proposal_span(clip) == "0:24–0:34"  # what the viewer saw
    assert auto_edit.to_source_time(24.0, auto_edit.head_cut_s(clip)) == 35.0

    rid = _auto(env)["id"]
    run_one_edit_request(env.settings)

    assert _request(env.engine, rid).status == EditStatus.DONE
    assert env.spans == [(env.clip_id, 35.0, 45.0)]


def test_undo_serves_the_untouched_rendition_again_and_keeps_the_label(auto_env):
    env = auto_env
    _auto(env)
    run_one_edit_request(env.settings)
    copy = env.settings.edited_dir / f"{env.clip_id}.mp4"
    assert copy.exists()

    uid = _auto(env, clip_edit.UNDO_AUTO_EDIT_KIND)["id"]
    run_one_edit_request(env.settings)

    req = _request(env.engine, uid)
    assert req.status == EditStatus.DONE, req.error
    clip = _clip(env.engine, env.clip_id)
    assert clip.web_rendition_path == str(env.rendition)
    assert not copy.exists()
    edit = not_none(clip.edit_json)
    assert edit["mode"] is None and edit["undone_at"]
    assert edit["proposal"]["decision"] == "accepted"  # the label survives
    assert env.reposts == [export_slack.TRIM_RETIRED, export_slack.UNDO_RETIRED]
    out = not_none(clip_edit.latest_request(env.clip_id, env.settings))
    assert out["trim_result"] == "Trim undone. Back to 45.0s"


def test_a_render_failure_fails_the_request_and_leaves_the_clip_untouched(auto_env, monkeypatch):
    env = auto_env

    def _boom(*a, **k):
        raise RuntimeError("ffmpeg exploded")

    monkeypatch.setattr(process, "process_span", _boom)
    before = _clip(env.engine, env.clip_id)
    rid = _auto(env)["id"]

    run_one_edit_request(env.settings)

    req = _request(env.engine, rid)
    assert req.status == EditStatus.FAILED
    assert req.error == "Couldn't apply the trim. The video is untouched. Try again."
    assert not_none(req.result)["error_detail"]["type"] == "RuntimeError"
    after = _clip(env.engine, env.clip_id)
    assert after.edit_json == before.edit_json
    assert after.web_rendition_path == before.web_rendition_path
    assert env.reposts == []


def test_a_failed_apply_retries(auto_env, monkeypatch):
    env = auto_env
    calls = {"n": 0}
    real = process.process_span

    def _flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("busy")
        return real(*a, **k)

    monkeypatch.setattr(process, "process_span", _flaky)
    rid = _auto(env)["id"]
    run_one_edit_request(env.settings)
    assert _request(env.engine, rid).status == EditStatus.FAILED

    retry_request(env.clip_id, rid, settings=env.settings)
    run_one_edit_request(env.settings)

    assert _request(env.engine, rid).status == EditStatus.DONE
    assert not_none(_clip(env.engine, env.clip_id).edit_json)["proposal"]["decision"] == "accepted"


@pytest.mark.parametrize("kind", [clip_edit.AUTO_EDIT_KIND, clip_edit.UNDO_AUTO_EDIT_KIND])
def test_an_auto_edit_run_without_the_dgx_fails_and_touches_no_file(auto_env, kind):
    """A request queued on prod and claimed by a dev harness (DGX URL blank) against
    the live media root must not render or delete the copy; a later Retry on a
    configured server still runs it."""
    env = auto_env
    copy = env.settings.edited_dir / f"{env.clip_id}.mp4"
    if kind == clip_edit.UNDO_AUTO_EDIT_KIND:
        _auto(env)
        run_one_edit_request(env.settings)
        env.spans.clear()
        env.reposts.clear()
    before = _clip(env.engine, env.clip_id)
    copy_bytes = copy.read_bytes() if copy.exists() else None
    rid = _auto(env, kind)["id"]

    assert run_one_edit_request(env.settings.model_copy(update={"dgx_base_url": ""})) is True

    req = _request(env.engine, rid)
    assert req.status == EditStatus.FAILED
    assert req.error == EditUnavailable.detail
    after = _clip(env.engine, env.clip_id)
    assert (after.edit_json, after.web_rendition_path) == (before.edit_json,
                                                           before.web_rendition_path)
    assert (copy.read_bytes() if copy.exists() else None) == copy_bytes
    assert env.rendition.read_bytes() == b"rendition"
    assert env.spans == [] and env.reposts == []

    retry_request(env.clip_id, rid, settings=env.settings)
    run_one_edit_request(env.settings)
    assert _request(env.engine, rid).status == EditStatus.DONE


def test_a_note_retry_still_needs_the_dgx(auto_env):
    env = auto_env
    rid = _add_request(env.engine, env.clip_id, status=EditStatus.FAILED, note="x")
    with pytest.raises(EditUnavailable):
        retry_request(env.clip_id, rid, settings=NO_DGX)


def test_the_auto_edit_creators_refuse_nothing_to_apply_or_undo_and_an_active_request(auto_env):
    env = auto_env
    with pytest.raises(clip_edit.EditNothingToUndo):
        _auto(env, clip_edit.UNDO_AUTO_EDIT_KIND)  # no live copy
    _add_request(env.engine, env.clip_id, status=EditStatus.QUEUED, note="x")
    with pytest.raises(EditActive):
        _auto(env)
    with pytest.raises(EditActive):
        clip_edit.keep_whole(env.clip_id, FILENAME, source="web", decided_by_user_id=1)
    with pytest.raises(EditFilenameMismatch):
        clip_edit.create_auto_edit_request(env.clip_id, "other.mp4", kind="auto_edit",
                                           source="web", requested_by_user_id=1,
                                           settings=env.settings)


def test_keep_whole_rejects_the_proposal_and_then_nothing_is_left_to_apply(auto_env):
    env = auto_env
    view = clip_edit.keep_whole(env.clip_id, FILENAME, source="web", decided_by_user_id=1)

    assert view is not None and view["proposal"]["decision"] == "rejected"
    assert view["proposal_span"] is None
    proposal = not_none(_clip(env.engine, env.clip_id).edit_json)["proposal"]
    assert proposal["source"] == "web" and proposal["decided_at"]
    with pytest.raises(clip_edit.EditNoProposal):
        _auto(env)
    with pytest.raises(clip_edit.EditNoProposal):
        clip_edit.keep_whole(env.clip_id, FILENAME, source="web", decided_by_user_id=1)


def test_a_manual_trims_undo_is_still_offered_after_a_newer_auto_edit(undo_env):
    env = undo_env
    env.trim()
    _add_request(env.engine, env.clip_id, kind=clip_edit.AUTO_EDIT_KIND, status=EditStatus.DONE,
                 intent={"auto_edit": {"keep_start": 2.0, "keep_end": 8.0}},
                 result={"applied": True, "keep_start": 2.0, "keep_end": 8.0,
                         "duration_before": 8.0})

    out = not_none(clip_edit.latest_request(env.clip_id, env.settings))
    assert out["kind"] == "auto_edit" and out["undo_available"] is True
    assert _undo(env)["kind"] == "undo_trim"


def test_an_auto_edit_claim_starts_on_its_own_stage(auto_env, stages, monkeypatch):
    env = auto_env
    seen: list = []
    monkeypatch.setattr(clip_edit, "_run", lambda rid, s: seen.append(rid))
    _auto(env)
    run_one_edit_request(env.settings)
    assert stages[0] == ("applying", "Applying the trim…")


# --- auto editor × manual trim (auto-editor 4.2) ------------------------------------


def _live_copy(env, *, keep_start: float, keep_end: float, proposal: dict | None = None) -> Path:
    """Serve an edited copy of [keep_start, keep_end] on the env's clip."""
    copy = env.settings.edited_dir / f"{env.clip_id}.mp4"
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(b"copy")
    edit = {"version": 1, "mode": "auto", "keep_start": keep_start, "keep_end": keep_end,
            "head_cut_s": keep_start, "tail_cut_s": 0.0, "reasons": ["previous_life"],
            "copy_path": str(copy), "copy_duration_s": keep_end - keep_start,
            "applied_at": "2026-10-14T00:00:00"}
    if proposal is not None:
        edit["proposal"] = proposal
    _set_clip(env.engine, env.clip_id, edit_json=edit, web_rendition_path=str(copy))
    return copy


@pytest.mark.parametrize("decision", ["accepted", "rejected", "pending"])
def test_a_manual_trim_clears_the_copy_and_keeps_the_proposals_decision(undo_env, decision):
    env = undo_env
    proposal = dict(_PROPOSAL, keep_start=4.0, keep_end=18.0, decision=decision)
    copy = _live_copy(env, keep_start=2.0, keep_end=20.0, proposal=proposal)

    env.trim(start=1.0, end=19.0)  # copy time: lands at 3–21 → 3–20 of the source

    clip = _clip(env.engine, env.clip_id)
    edit = not_none(clip.edit_json)
    assert not copy.exists()
    assert clip.web_rendition_path != str(copy)
    assert edit["mode"] is None and edit["copy_path"] is None and edit["cleared_at"]
    assert edit["proposal"] == proposal  # the label survives, decision included
    assert not auto_edit.live_copy(clip)
    # A cleared proposal's source-time span no longer fits the source: never offered.
    assert auto_edit.offerable_proposal(clip) is None
    assert auto_edit.proposal_span(clip) is None
    cleared_at = edit["cleared_at"]

    rid = _undo(env)["id"]
    run_one_edit_request(env.settings)
    assert _request(env.engine, rid).status == EditStatus.DONE
    # The undo-trim leaves an already-cleared record as it was.
    assert not_none(_clip(env.engine, env.clip_id).edit_json)["cleared_at"] == cleared_at


def test_a_live_copy_hides_the_manual_trims_undo_so_the_card_has_one(undo_env):
    env = undo_env
    env.trim()
    assert not_none(clip_edit.latest_request(env.clip_id, env.settings))["undo_available"] is True
    _live_copy(env, keep_start=1.0, keep_end=8.0)

    assert not_none(clip_edit.latest_request(env.clip_id, env.settings))["undo_available"] is False
    with pytest.raises(clip_edit.EditNothingToUndo):
        _undo(env)

    # Once the copy's own Undo has run, the manual trim's Undo is back.
    assert auto_edit.undo_copy(env.clip_id, env.settings) is not None
    assert not_none(clip_edit.latest_request(env.clip_id, env.settings))["undo_available"] is True


def test_a_tombstone_is_never_cleared(undo_env):
    env = undo_env
    _set_clip(env.engine, env.clip_id, edit_json={"version": 1, "skipped": "no_junk"})
    env.trim()
    assert _clip(env.engine, env.clip_id).edit_json == {"version": 1, "skipped": "no_junk"}


def test_a_trim_note_on_a_live_copy_is_read_on_the_copys_clock(trim_env, monkeypatch):
    """"keep 10–18s" on a copy with a 16 s head cut lands at 26–34 s of the source, and
    the analysis is told the note's times are copy time."""
    env = trim_env
    monkeypatch.setattr(trim, "probe_duration",
                        lambda path: env.kept if path.read_bytes() == b"cut" else 45.0)
    _set_clip(env.engine, env.clip_id, duration_s=45.0)
    copy = _live_copy(env, keep_start=16.0, keep_end=45.0)
    parsed: list = []
    monkeypatch.setattr(
        clip_edit, "parse_intent",
        lambda n, d, s, *, prior_error, clip_id=None, session_key=None: parsed.append((d, session_key)) or {
            "trim": {"start_s": 10.0, "end_s": 18.0}, "analysis_note": "the double kill",
            "provider": "dgx", "model": "m",
        },
    )
    seen: list = []

    def _analysis(cid, *, note, request_id, trim_offset_s=None, note_offset_s=None,
                  diag=None, **k):
        seen.append((note, trim_offset_s, note_offset_s))
        return _reanalyze_ok(env.engine)(cid, note=note, request_id=request_id, diag=diag)

    monkeypatch.setattr(detect, "reanalyze_clip", _analysis)
    rid = _create(env.clip_id, note="keep 10–18s, the double kill")["id"]

    run_one_edit_request(env.settings)

    req = _request(env.engine, rid)
    assert req.status == EditStatus.DONE, req.error
    # the copy's duration, the clock the owner saw; keyed to the request's router session
    assert parsed == [(29.0, f"squadcam:edit:{rid}")]
    t = not_none(req.intent)["trim"]
    assert (t["start_s"], t["end_s"], t["snapped_start_s"]) == (26.0, 34.0, 26.0)
    assert not_none(req.intent)["note_offset_s"] == 16.0
    assert env.cuts[0][:2] == (26.0, 34.0)
    assert seen == [("the double kill", 26.0, 16.0)]
    assert not copy.exists()  # the manual trim cleared the copy


def test_a_plain_note_on_a_live_copy_pins_its_offset(trim_env, monkeypatch):
    env = trim_env
    _set_clip(env.engine, env.clip_id, duration_s=20.0)
    _live_copy(env, keep_start=10.8, keep_end=20.0)
    seen: list = []

    def _analysis(cid, *, note, request_id, trim_offset_s=None, note_offset_s=None,
                  diag=None, **k):
        seen.append((trim_offset_s, note_offset_s))
        return _reanalyze_ok(env.engine)(cid, note=note, request_id=request_id, diag=diag)

    monkeypatch.setattr(detect, "reanalyze_clip", _analysis)
    rid = _create(env.clip_id, note="the ragdoll at 0:05")["id"]
    run_one_edit_request(env.settings)

    assert _request(env.engine, rid).status == EditStatus.DONE
    assert seen == [(None, 10.8)]
    # The analysis reads the untouched source, so 0:05 on the copy is 15.8 s there.
    assert detect.note_with_offsets("the ragdoll at 0:05", None, 10.8).endswith(
        "you see the whole original, so add 10.8s.)")


# --- review fixes: the note's clock, undo's offset, a stale Apply ---------------------


def test_a_note_typed_before_a_copy_went_live_is_read_on_the_clock_it_was_typed_on(
    trim_env, monkeypatch
):
    """B1: the clock is pinned at create, so a copy made live between the note and the
    claim never shifts the note's span onto the copy's clock."""
    env = trim_env
    monkeypatch.setattr(trim, "probe_duration",
                        lambda path: env.kept if path.read_bytes() == b"cut" else 45.0)
    _set_clip(env.engine, env.clip_id, duration_s=45.0)
    parsed: list = []
    monkeypatch.setattr(
        clip_edit, "parse_intent",
        lambda n, d, s, *, prior_error, clip_id=None, session_key=None: parsed.append((d, session_key)) or {
            "trim": {"start_s": 10.0, "end_s": 18.0}, "analysis_note": "the double kill",
            "provider": "dgx", "model": "m",
        },
    )
    env.analysis()
    rid = _create(env.clip_id, note="keep 10–18s, the double kill")["id"]
    assert not_none(_request(env.engine, rid).result) == {
        "note_head_cut_s": 0.0, "note_served_duration_s": 45.0}
    _live_copy(env, keep_start=16.0, keep_end=45.0)  # the edit stage lands first

    run_one_edit_request(env.settings)

    req = _request(env.engine, rid)
    assert req.status == EditStatus.DONE, req.error
    assert parsed == [(45.0, f"squadcam:edit:{rid}")]
    t = not_none(req.intent)["trim"]
    assert (t["start_s"], t["end_s"]) == (10.0, 18.0)
    assert "note_offset_s" not in not_none(req.intent)
    assert env.cuts[0][:2] == (10.0, 18.0)


def test_retry_keeps_the_notes_pinned_clock(db):
    engine, clip_id = db
    rid = _add_request(engine, clip_id, status=EditStatus.FAILED, note="x",
                       result={"note_head_cut_s": 16.0, "note_served_duration_s": 29.0,
                               "error_detail": {"type": "X"}})
    retry_request(clip_id, rid, settings=CONFIGURED)
    assert _request(engine, rid).result == {"note_head_cut_s": 16.0, "note_served_duration_s": 29.0}


def test_undoing_a_trim_made_on_a_copy_keeps_the_notes_offset(undo_env, monkeypatch):
    """B2: the Undo's reanalysis reads the trim's note on the copy's clock too."""
    env = undo_env
    _live_copy(env, keep_start=2.0, keep_end=20.0)
    trim_rid = env.trim(start=1.0, end=10.0)
    assert not_none(_request(env.engine, trim_rid).intent)["note_offset_s"] == 2.0
    seen: list = []

    def _analysis(cid, *, note, request_id, trim_offset_s=None, note_offset_s=None,
                  diag=None, **k):
        seen.append((note, trim_offset_s, note_offset_s))
        return _reanalyze_ok(env.engine)(cid, note=note, request_id=request_id, diag=diag)

    monkeypatch.setattr(detect, "reanalyze_clip", _analysis)
    uid = _undo(env)["id"]
    run_one_edit_request(env.settings)

    assert _request(env.engine, uid).status == EditStatus.DONE
    assert not_none(_request(env.engine, uid).intent)["note_offset_s"] == 2.0
    assert seen == [("the double kill", None, 2.0)]


def _failed_apply(env, monkeypatch) -> int:
    real = process.process_span
    monkeypatch.setattr(process, "process_span", MagicMock(side_effect=RuntimeError("busy")))
    rid = _auto(env)["id"]
    run_one_edit_request(env.settings)
    assert _request(env.engine, rid).status == EditStatus.FAILED
    monkeypatch.setattr(process, "process_span", real)
    return rid


@pytest.mark.parametrize("supersede", ["keep_whole", "cleared", "new_span"])
def test_a_retried_apply_refuses_a_proposal_that_was_superseded(auto_env, monkeypatch, supersede):
    """B3: Retry re-runs the pinned span only while that proposal is still on offer."""
    env = auto_env
    rid = _failed_apply(env, monkeypatch)
    before = not_none(_clip(env.engine, env.clip_id).edit_json)
    if supersede == "keep_whole":
        clip_edit.keep_whole(env.clip_id, FILENAME, source="web", decided_by_user_id=1)
    elif supersede == "cleared":
        _set_clip(env.engine, env.clip_id, edit_json={**before, "cleared_at": "2026-10-14T00:00:00"})
    else:
        _set_clip(env.engine, env.clip_id, edit_json={
            **before, "proposal": dict(_PROPOSAL, keep_start=30.0)})
    edit = _clip(env.engine, env.clip_id).edit_json

    retry_request(env.clip_id, rid, settings=env.settings)
    run_one_edit_request(env.settings)

    req = _request(env.engine, rid)
    assert req.status == EditStatus.FAILED
    assert req.error == "That trim is no longer on offer. Nothing changed."
    assert env.spans == []
    assert _clip(env.engine, env.clip_id).edit_json == edit
    assert env.reposts == []

def test_the_auto_edit_paths_are_fenced_off_without_the_dgx(auto_env, monkeypatch):
    """B4: the dev harness blanks the DGX URL so no edit writes to the live media root."""
    env = auto_env
    rid = _failed_apply(env, monkeypatch)
    off = env.settings.model_copy(update={"dgx_base_url": ""})
    with pytest.raises(EditUnavailable):
        _auto(env, settings=off)
    with pytest.raises(EditUnavailable):
        retry_request(env.clip_id, rid, settings=off)


# --- Undo of a story cut goes back to the junk cut (auto-editor 8.5, D2) ------------


@pytest.fixture
def junk_env(auto_env):
    """auto_env with a live junk copy (11.0–45.0) under the pending story proposal,
    then the proposal applied, so a story copy replaced the junk copy."""
    env = auto_env
    copy = env.settings.edited_dir / f"{env.clip_id}.mp4"
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(b"junk copy")
    _set_clip(env.engine, env.clip_id, web_rendition_path=str(copy), edit_json={
        "version": 1, "mode": "auto", "keep_start": 11.0, "keep_end": 45.0,
        "head_cut_s": 11.0, "tail_cut_s": 0.0, "reasons": ["previous_life", "deploy_screen"],
        "copy_path": str(copy), "copy_duration_s": 34.0, "applied_at": "2026-10-15T00:00:00",
        "proposal": dict(_PROPOSAL)})
    _auto(env)
    run_one_edit_request(env.settings)
    edit = not_none(_clip(env.engine, env.clip_id).edit_json)
    assert edit["mode"] == "proposal"
    env.spans.clear()
    return env


def test_apply_over_a_junk_cut_keeps_it_as_the_undo_target(junk_env):
    edit = not_none(_clip(junk_env.engine, junk_env.clip_id).edit_json)
    assert edit["junk"] == {"keep_start": 11.0, "keep_end": 45.0, "head_cut_s": 11.0,
                            "tail_cut_s": 0.0, "reasons": ["previous_life", "deploy_screen"],
                            "applied_at": "2026-10-15T00:00:00"}


def test_undo_of_a_story_cut_re_renders_the_junk_cut_then_the_whole_clip(junk_env, stages):
    env = junk_env
    uid = _auto(env, clip_edit.UNDO_AUTO_EDIT_KIND)["id"]
    assert _request(env.engine, uid).intent == {
        "undo_auto_edit": {"to": "junk", "keep_start": 11.0, "keep_end": 45.0}}
    out = not_none(clip_edit.latest_request(env.clip_id, env.settings))
    assert out["undo_to"] == "junk"

    run_one_edit_request(env.settings)

    req = _request(env.engine, uid)
    assert req.status == EditStatus.DONE, req.error
    assert req.result is not None and req.result["restored_to"] == "junk"
    assert env.spans == [(env.clip_id, 11.0, 45.0)]
    clip = _clip(env.engine, env.clip_id)
    edit = not_none(clip.edit_json)
    assert edit["mode"] == "auto" and (edit["keep_start"], edit["keep_end"]) == (11.0, 45.0)
    assert "junk" not in edit
    assert edit["proposal"]["decision"] == "accepted" and edit["proposal"]["undone_at"]
    assert clip.web_rendition_path == edit["copy_path"]
    assert env.reposts[-1] == export_slack.UNDO_TO_JUNK_RETIRED
    out = not_none(clip_edit.latest_request(env.clip_id, env.settings))
    assert out["trim_result"] == "Story cut undone. Back to the auto trim, 34.0s"
    from squadcam_backend import auto_edit
    assert auto_edit.offerable_proposal(clip) is None  # Q4: never offered again
    assert auto_edit.undo_to(clip) == "whole"

    # The second Undo goes to the whole clip.
    uid2 = _auto(env, clip_edit.UNDO_AUTO_EDIT_KIND)["id"]
    run_one_edit_request(env.settings)
    assert _request(env.engine, uid2).status == EditStatus.DONE
    clip = _clip(env.engine, env.clip_id)
    assert clip.web_rendition_path == str(env.rendition)
    assert not_none(clip.edit_json)["mode"] is None
    assert env.reposts[-1] == export_slack.UNDO_RETIRED


def test_the_undo_stage_names_the_auto_trim(junk_env, stages):
    env = junk_env
    _auto(env, clip_edit.UNDO_AUTO_EDIT_KIND)
    run_one_edit_request(env.settings)
    assert "Restoring the auto trim…" in [label for _stage, label in stages]


def test_a_failed_junk_render_keeps_the_story_copy_and_retries(junk_env, monkeypatch):
    env = junk_env
    real = process.process_span

    def _boom(*a, **k):
        raise RuntimeError("ffmpeg exploded")

    monkeypatch.setattr(process, "process_span", _boom)
    uid = _auto(env, clip_edit.UNDO_AUTO_EDIT_KIND)["id"]
    run_one_edit_request(env.settings)

    req = _request(env.engine, uid)
    assert req.status == EditStatus.FAILED
    assert req.error == clip_edit._ERROR_COPY["undo_to_junk_failed"]
    clip = _clip(env.engine, env.clip_id)
    assert not_none(clip.edit_json)["mode"] == "proposal"
    assert clip.web_rendition_path == not_none(clip.edit_json)["copy_path"]

    monkeypatch.setattr(process, "process_span", real)
    clip_edit.retry_request(env.clip_id, uid, settings=env.settings)
    run_one_edit_request(env.settings)
    assert _request(env.engine, uid).status == EditStatus.DONE
    assert not_none(_clip(env.engine, env.clip_id).edit_json)["mode"] == "auto"


def test_a_resumed_undo_to_junk_never_renders_twice(junk_env):
    from squadcam_backend import auto_edit

    env = junk_env
    uid = _auto(env, clip_edit.UNDO_AUTO_EDIT_KIND)["id"]
    auto_edit.undo_copy(env.clip_id, env.settings)  # the junk copy committed, then a crash
    env.spans.clear()

    run_one_edit_request(env.settings)

    req = _request(env.engine, uid)
    assert req.status == EditStatus.DONE, req.error
    assert req.result is not None and req.result["restored_to"] == "junk"
    assert env.spans == []
    assert not_none(_clip(env.engine, env.clip_id).edit_json)["mode"] == "auto"


# --- who clicked (auto-editor 8.6, D3) -------------------------------------------


def test_apply_records_who_decided(auto_env):
    env = auto_env
    rid = _auto(env)["id"]
    run_one_edit_request(env.settings)
    assert _request(env.engine, rid).status == EditStatus.DONE
    proposal = not_none(_clip(env.engine, env.clip_id).edit_json)["proposal"]
    assert proposal["decided_by"] == 1 and proposal["source"] == "web"


def test_keep_whole_records_who_decided(auto_env):
    view = clip_edit.keep_whole(auto_env.clip_id, FILENAME, source="slack",
                                decided_by_user_id=1)
    assert not_none(view)["proposal"]["decided_by"] == 1


def test_both_undo_levels_record_who_undid(junk_env):
    env = junk_env
    _auto(env, clip_edit.UNDO_AUTO_EDIT_KIND)
    run_one_edit_request(env.settings)  # story cut -> junk cut: stamped on the proposal
    edit = not_none(_clip(env.engine, env.clip_id).edit_json)
    assert (edit["proposal"]["undone_by"], edit["proposal"]["undone_source"]) == (1, "web")
    assert "undone_by" not in edit

    _auto(env, clip_edit.UNDO_AUTO_EDIT_KIND)
    run_one_edit_request(env.settings)  # junk cut -> whole clip: stamped on the record
    edit = not_none(_clip(env.engine, env.clip_id).edit_json)
    assert (edit["undone_by"], edit["undone_source"]) == (1, "web")
