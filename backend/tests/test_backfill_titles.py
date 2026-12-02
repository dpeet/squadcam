"""Backfill-titles tests (C6a) — stamping `.title` on pre-existing READY clips.

Covers: a READY clip with a NULL title gets titled via the same game+capture-time
formula the worker uses; an already-titled clip is left alone; a QUEUED/PROCESSING/
FAILED clip is never titled (only READY clips display, per the feed); and the hard
gate — any clip anywhere with a NULL game_id refuses the whole run (raises from
`backfill_titles`, and `main()` exits nonzero) rather than freezing filename-stem
titles for the un-gamed clips.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from conftest import not_none
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from squadcam_backend import backfill_titles
from squadcam_backend.backfill_titles import backfill_titles as run_backfill
from squadcam_backend.models import Clip, ClipStatus, Game, User


def _make_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    return engine


def _add_owner(session: Session) -> User:
    owner = User(
        gamertag="WolfRunner", real_name="Devon",
        tz="America/Los_Angeles", resilio_folder="Devon",
    )
    session.add(owner)
    session.commit()
    session.refresh(owner)
    return owner


def _add_clip(session: Session, owner: User, game_id: int | None, **kwargs) -> Clip:
    clip = Clip(
        owner_user_id=not_none(owner.id),
        game_id=game_id,
        original_filename=kwargs.pop("original_filename", "Battlefield 6 2026.08.18 - 21.17.03.10.DVR.mp4"),
        original_path="/drop/Devon/clip.mp4",
        status=kwargs.pop("status", ClipStatus.READY),
        **kwargs,
    )
    session.add(clip)
    session.commit()
    session.refresh(clip)
    return clip


def test_titles_a_ready_clip_with_a_null_title(monkeypatch):
    engine = _make_engine()
    monkeypatch.setattr(backfill_titles, "engine", engine)
    with Session(engine) as s:
        owner = _add_owner(s)
        game = Game(name="Battlefield 6", aliases=["Battlefield 6"])
        s.add(game)
        s.commit()
        s.refresh(game)
        clip = _add_clip(
            s, owner, game.id,
            capture_time_utc=datetime(2026, 8, 22, 4, 22, 4, tzinfo=UTC),
        )
        clip_id = clip.id

        result = run_backfill(s)

        assert result.titled == 1
        # Owner is America/Los_Angeles: 04:22 UTC is 21:22 the previous day.
        assert not_none(s.get(Clip, clip_id)).title == "Battlefield 6 · Aug 21, 21:22"


def test_leaves_an_already_titled_clip_alone(monkeypatch):
    engine = _make_engine()
    monkeypatch.setattr(backfill_titles, "engine", engine)
    with Session(engine) as s:
        owner = _add_owner(s)
        game = Game(name="Battlefield 6", aliases=["Battlefield 6"])
        s.add(game)
        s.commit()
        s.refresh(game)
        clip = _add_clip(s, owner, game.id, title="Custom title")
        clip_id = clip.id

        result = run_backfill(s)

        assert result.titled == 0
        assert not_none(s.get(Clip, clip_id)).title == "Custom title"


@pytest.mark.parametrize("status", [ClipStatus.QUEUED, ClipStatus.PROCESSING, ClipStatus.FAILED])
def test_does_not_title_a_clip_that_is_not_ready(monkeypatch, status):
    engine = _make_engine()
    monkeypatch.setattr(backfill_titles, "engine", engine)
    with Session(engine) as s:
        owner = _add_owner(s)
        game = Game(name="Battlefield 6", aliases=["Battlefield 6"])
        s.add(game)
        s.commit()
        s.refresh(game)
        clip = _add_clip(s, owner, game.id, status=status)
        clip_id = clip.id

        result = run_backfill(s)

        assert result.titled == 0
        assert not_none(s.get(Clip, clip_id)).title is None


def test_refuses_to_run_when_any_clip_has_a_null_game_id(monkeypatch):
    engine = _make_engine()
    monkeypatch.setattr(backfill_titles, "engine", engine)
    with Session(engine) as s:
        owner = _add_owner(s)
        game = Game(name="Battlefield 6", aliases=["Battlefield 6"])
        s.add(game)
        s.commit()
        s.refresh(game)
        # One titleable clip, plus one un-gamed clip elsewhere in the table —
        # the gate looks at the whole table, not just the ready-and-titleless set.
        _add_clip(s, owner, game.id)
        _add_clip(s, owner, None, original_filename="mystery clip.mp4")

        with pytest.raises(RuntimeError, match="NULL"):
            run_backfill(s)

        # Nothing was titled — the gate fires before any row is touched.
        assert all(c.title is None for c in s.exec(select(Clip)))


def test_main_exits_nonzero_when_the_gate_blocks(monkeypatch, capsys):
    engine = _make_engine()
    monkeypatch.setattr(backfill_titles, "engine", engine)
    with Session(engine) as s:
        owner = _add_owner(s)
        _add_clip(s, owner, None, original_filename="mystery clip.mp4")

    with pytest.raises(SystemExit) as exc:
        backfill_titles.main()

    assert exc.value.code == 1
    assert "NULL" in capsys.readouterr().out
