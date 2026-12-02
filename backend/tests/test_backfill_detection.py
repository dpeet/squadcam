"""backfill_detection: the router-alias capacity guard.

With SQUADCAM_DGX_MODEL=auto-vision a corpus backfill with no vision capacity would refuse
every clip straight into the reconcile -> Gemini path (full-clip egress for the whole
batch). router-next's /v1/models doesn't say what is resident, so the guard is the
router's own answers: start only after a `bulk` bring-up answers `serving`, and stop
on the first clip that comes back with a capacity-loss kind. A concrete SQUADCAM_DGX_MODEL
is not guarded, because no router refusal sends it to Gemini.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from squadcam_backend import backfill_detection, rg_bringup
from squadcam_backend.config import Settings
from squadcam_backend.models import Clip, ClipStatus

ROUTER = Settings(detect_enabled=True, dgx_base_url="http://dgx.test:8444", dgx_model="auto-vision")
ROUTER_RG = Settings(detect_enabled=True, dgx_base_url="http://dgx.test:8444",
                     dgx_model="auto-vision", rg_bringup_enabled=True)
DIRECT = Settings(detect_enabled=True, dgx_base_url="http://dgx.test", dgx_model="qwen3.8-27b-vl")
T0 = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
_SERVING = {"status": "serving", "model": "qwen3.8-flash-next", "node": "violet1",
            "hold_ends_at": T0}


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(backfill_detection, "engine", engine)
    with Session(engine) as s:
        for i in range(3):
            s.add(Clip(owner_user_id=1, original_filename=f"x{i}.mp4",
                       original_path=f"/x{i}.mp4", status=ClipStatus.READY))
        s.commit()
    return engine


def _run(monkeypatch, settings, *, bulk, on_clip=None):
    """Run main() with `bulk` standing in for rg_bringup.bulk and `on_clip(clip_id, n)`
    run by the detect_clip stub; returns (exit code or None, detect_clip calls)."""
    calls: list = []
    monkeypatch.setattr(backfill_detection, "get_settings", lambda: settings)
    monkeypatch.setattr(rg_bringup, "bulk", bulk)
    def _detect(cid, settings=None):
        calls.append(cid)
        if on_clip is not None:
            on_clip(cid, len(calls))
    monkeypatch.setattr(backfill_detection, "detect_clip", _detect)
    try:
        backfill_detection.main()
    except SystemExit as exc:
        return exc.code, calls
    return None, calls


def _set_error(engine, cid, detection_json):
    with Session(engine) as s:
        clip = s.get(Clip, cid)
        assert clip is not None
        clip.detection_json = detection_json
        s.add(clip)
        s.commit()


def test_serving_bringup_runs_the_whole_batch(db, monkeypatch, capsys):
    code, calls = _run(monkeypatch, ROUTER_RG, bulk=lambda s: _SERVING)
    assert code is None and len(calls) == 3
    assert "bring-up serving model=qwen3.8-flash-next" in capsys.readouterr().out


@pytest.mark.parametrize("bulk_answer", [
    {**_SERVING, "status": "starting"},  # the wait budget ran out first
    None,  # an error, a 503 none_idle, the router's 504, or a timeout
])
def test_refuses_to_start_unless_bringup_serves(db, monkeypatch, capsys, bulk_answer):
    code, calls = _run(monkeypatch, ROUTER_RG, bulk=lambda s: bulk_answer)
    assert code == 1 and calls == []
    assert "refusing to run" in capsys.readouterr().out


def test_refuses_to_start_with_bringup_disabled(db, monkeypatch, capsys):
    code, calls = _run(monkeypatch, ROUTER, bulk=lambda s: pytest.fail("bring-up is off"))
    assert code == 1 and calls == []
    assert "SQUADCAM_RG_BRINGUP_ENABLED=false" in capsys.readouterr().out


@pytest.mark.parametrize("detection_json", [
    {"error": "dgx_no_vision"},
    {"error": "dgx_busy"},
    {"error": "dgx_backend_failed"},
    {"error": "dgx_unreachable"},
    {"provider": "gemini", "fallback_reason": "dgx_unreachable"},  # Gemini answered
])
def test_lost_capacity_stops_the_run(db, monkeypatch, capsys, detection_json):
    code, calls = _run(monkeypatch, ROUTER_RG, bulk=lambda s: _SERVING,
                       on_clip=lambda cid, n: _set_error(db, cid, detection_json))
    assert code == 1 and len(calls) == 1
    assert "stopping after 1/3" in capsys.readouterr().out


@pytest.mark.parametrize("kind", ["bad_json", "dgx_upstream_error"])  # neither egresses
def test_other_errors_keep_going(db, monkeypatch, kind):
    code, calls = _run(monkeypatch, ROUTER_RG, bulk=lambda s: _SERVING,
                       on_clip=lambda cid, n: _set_error(db, cid, {"error": kind}))
    assert code is None and len(calls) == 3


def test_real_model_id_is_not_guarded(db, monkeypatch):
    code, calls = _run(monkeypatch, DIRECT, bulk=lambda s: pytest.fail("no bring-up direct"),
                       on_clip=lambda cid, n: _set_error(db, cid, {"error": "dgx_no_vision"}))
    assert code is None and len(calls) == 3


def test_no_pending_clips_means_no_bulk(db, monkeypatch, capsys):
    with Session(db) as s:
        for clip in s.exec(select(Clip)).all():
            clip.detection_attempted_at = T0
            s.add(clip)
        s.commit()
    code, calls = _run(monkeypatch, ROUTER_RG, bulk=lambda s: pytest.fail("no hold for nothing"))
    assert code is None and calls == []
    assert "nothing to score" in capsys.readouterr().out
