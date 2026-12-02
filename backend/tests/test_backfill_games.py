"""Backfill-games tests (C2) — reclassifying NULL-game clips post-ingest.

Covers the two filename-suffix variants that break `_NVIDIA_RE`'s anchor
(`-trim`, a hand-edited `-00.00.00.000` timecode tail) but still carry a
matchable leading game token; a plain unseeded-game filename once its game is
seeded; a filename with no date stamp at all (stays NULL, reported); a clip
that already has a game_id (left untouched); and `seed()`'s upsert-by-name
idempotency for every game in `_GAMES`.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import not_none
from sqlalchemy import Engine
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from squadcam_backend import backfill_games, seed
from squadcam_backend.backfill_games import reclassify_null_games
from squadcam_backend.config import Roster, Settings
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


def _add_clip(session: Session, owner: User, filename: str, game_id: int | None = None) -> Clip:
    clip = Clip(
        owner_user_id=not_none(owner.id),
        game_id=game_id,
        original_filename=filename,
        original_path=f"/drop/Devon/{filename}",
        status=ClipStatus.READY,
    )
    session.add(clip)
    session.commit()
    session.refresh(clip)
    return clip


def test_trim_suffix_variant_reclassifies_to_bf6(monkeypatch):
    engine = _make_engine()
    monkeypatch.setattr(backfill_games, "engine", engine)
    with Session(engine) as s:
        owner = _add_owner(s)
        s.add(Game(name="Battlefield 6", aliases=["Battlefield 6", "BF6"]))
        s.commit()
        clip = _add_clip(s, owner, "Battlefield 6 2026.07.21 - 13.34.10.16.DVR-trim.mp4")
        clip_id = clip.id

        result = reclassify_null_games(s)

        assert result.matched == 1
        assert result.unmatched == 0
        bf6 = s.exec(select(Game).where(Game.name == "Battlefield 6")).one()
        assert not_none(s.get(Clip, clip_id)).game_id == bf6.id


def test_hand_edited_timecode_suffix_variant_reclassifies(monkeypatch):
    engine = _make_engine()
    monkeypatch.setattr(backfill_games, "engine", engine)
    with Session(engine) as s:
        owner = _add_owner(s)
        s.add(Game(name="Battlefield 6", aliases=["Battlefield 6", "BF6"]))
        s.commit()
        clip = _add_clip(s, owner, "Battlefield 6 2026.08.18 - 21.17.03.10.DVR-00.00.00.000.mp4")
        clip_id = clip.id

        result = reclassify_null_games(s)

        assert result.matched == 1
        bf6 = s.exec(select(Game).where(Game.name == "Battlefield 6")).one()
        assert not_none(s.get(Clip, clip_id)).game_id == bf6.id


def test_plain_unseeded_game_filename_reclassifies_once_seeded(monkeypatch):
    engine = _make_engine()
    monkeypatch.setattr(backfill_games, "engine", engine)
    with Session(engine) as s:
        owner = _add_owner(s)
        s.add(Game(name="PEAK", aliases=["PEAK"]))
        s.commit()
        clip = _add_clip(s, owner, "PEAK 2025.12.01 - 10.00.00.01.mp4")
        clip_id = clip.id

        result = reclassify_null_games(s)

        assert result.matched == 1
        peak = s.exec(select(Game).where(Game.name == "PEAK")).one()
        assert not_none(s.get(Clip, clip_id)).game_id == peak.id


def test_filename_with_no_date_pattern_stays_null_and_is_reported(monkeypatch):
    engine = _make_engine()
    monkeypatch.setattr(backfill_games, "engine", engine)
    with Session(engine) as s:
        owner = _add_owner(s)
        s.add(Game(name="Battlefield 6", aliases=["Battlefield 6", "BF6"]))
        s.commit()
        clip = _add_clip(s, owner, "mystery clip.mp4")
        clip_id = clip.id

        result = reclassify_null_games(s)

        assert result.matched == 0
        assert result.unmatched == 1
        assert result.unmatched_filenames == ["mystery clip.mp4"]
        assert not_none(s.get(Clip, clip_id)).game_id is None


def test_clip_that_already_has_a_game_id_is_untouched(monkeypatch):
    engine = _make_engine()
    monkeypatch.setattr(backfill_games, "engine", engine)
    with Session(engine) as s:
        owner = _add_owner(s)
        s.add(Game(name="Battlefield 6", aliases=["Battlefield 6", "BF6"]))
        s.add(Game(name="PEAK", aliases=["PEAK"]))
        s.commit()
        bf6 = s.exec(select(Game).where(Game.name == "Battlefield 6")).one()
        # Already classified as BF6 even though its filename token is "PEAK" —
        # the backfill must never override an existing game_id.
        clip = _add_clip(s, owner, "PEAK 2025.12.01 - 10.00.00.01.mp4", game_id=bf6.id)
        clip_id = clip.id

        result = reclassify_null_games(s)

        assert result.matched == 0
        assert result.unmatched == 0
        assert not_none(s.get(Clip, clip_id)).game_id == bf6.id


def test_seed_upserts_the_five_new_games_idempotently(monkeypatch):
    engine = _make_engine()
    monkeypatch.setattr(seed, "engine", engine)
    monkeypatch.setattr(
        seed,
        "get_settings",
        lambda: Settings(roster=Roster(users=[], game_channels={"Battlefield 6": "C000TEST1"})),
    )

    seed.seed()
    seed.seed()

    with Session(engine) as s:
        names = {g.name for g in s.exec(select(Game))}
        count = len(s.exec(select(Game)).all())
        bf6 = s.exec(select(Game).where(Game.name == "Battlefield 6")).one()

    expected = {
        "Battlefield 6",
        "Halo Campaign Evolved",
        "PEAK",
        "Clair Obscur: Expedition 33",
        "Ghost of Tsushima Director's Cut",
        "Chained Wheels",
        "Baldur's Gate 3",
    }
    assert expected <= names
    assert count == len(expected)  # unchanged on the second run — no duplicates
    assert bf6.slack_channel == "C000TEST1"


def test_seed_backfills_bf6_slack_channel_when_null(monkeypatch):
    """Prod BF6 was seeded before per-game routing — slack_channel is NULL.
    seed() fills it once; a hand-edited channel must not be clobbered.
    """
    engine = _make_engine()
    monkeypatch.setattr(seed, "engine", engine)
    monkeypatch.setattr(
        seed,
        "get_settings",
        lambda: Settings(roster=Roster(users=[], game_channels={"Battlefield 6": "C000TEST1"})),
    )

    with Session(engine) as s:
        s.add(Game(name="Battlefield 6", aliases=["Battlefield 6", "BF6"]))
        s.commit()

    seed.seed()

    with Session(engine) as s:
        bf6 = s.exec(select(Game).where(Game.name == "Battlefield 6")).one()
        assert bf6.slack_channel == "C000TEST1"
        bf6.slack_channel = "C_HAND_EDITED"
        s.add(bf6)
        s.commit()

    seed.seed()

    with Session(engine) as s:
        bf6 = s.exec(select(Game).where(Game.name == "Battlefield 6")).one()
        assert bf6.slack_channel == "C_HAND_EDITED"


def test_reclassify_seeds_the_games_itself_so_no_duplicates_arise(monkeypatch):
    """The live one-shot runs with the server stopped, so app-startup seeding
    hasn't happened. reclassify_null_games reconciles the seeded games first, so
    each clip lands on its seeded game (Chainedvehicles on "Chained Wheels")
    rather than on an auto-created twin, and a later seed() adds nothing.
    """
    engine = _make_engine()
    monkeypatch.setattr(seed, "engine", engine)
    monkeypatch.setattr(backfill_games, "engine", engine)

    filenames = [
        "Halo Campaign Evolved 2026.03.01 - 09.00.00.01.mp4",
        "PEAK 2025.12.01 - 10.00.00.01.mp4",
        "Clair Obscur  Expedition 33 2026.01.15 - 20.00.00.01.mp4",
        "Chainedvehicles 2026.02.02 - 18.00.00.01.mp4",
        "Baldur's Gate 3 2026.04.04 - 22.00.00.01.mp4",
    ]
    with Session(engine) as s:
        owner = _add_owner(s)
        clip_ids = [_add_clip(s, owner, fn).id for fn in filenames]

        result = reclassify_null_games(s)
        assert result.matched == 5
        assert result.unmatched == 0
        assert result.created_games == []
        for clip_id in clip_ids:
            assert not_none(s.get(Clip, clip_id)).game_id is not None
        chained = not_none(s.get(Clip, clip_ids[3]))
        assert not_none(s.get(Game, chained.game_id)).name == "Chained Wheels"
        count = len(s.exec(select(Game)).all())

    seed.seed()

    with Session(engine) as s:
        assert len(s.exec(select(Game)).all()) == count


# --- D16: auto-created games, the Chained Wheels rename, and the CLI ----------

GHOST = "Ghost of Tsushima  Directors Cut 2026.09.26 - 20.56.07.07.DVR.mp4"
# Not seeded (Devon kept it its own game, 2026-09-26), so the backfill creates it.
CHAINED_TOGETHER = "Chained Together 2026.09.20 - 21.00.00.01.DVR.mp4"


def test_seed_renames_the_legacy_chainedvehicles_row_in_place(monkeypatch):
    engine = _make_engine()
    monkeypatch.setattr(seed, "engine", engine)
    with Session(engine) as s:
        s.add(Game(name="Chainedvehicles", aliases=["Chainedvehicles"]))
        s.commit()
        legacy_id = s.exec(select(Game)).one().id

    seed.seed()
    seed.seed()

    with Session(engine) as s:
        wheels = s.exec(select(Game).where(Game.name == "Chained Wheels")).all()
        assert [g.id for g in wheels] == [legacy_id]
        assert wheels[0].aliases == ["Chainedvehicles", "Chained Wheels"]
        assert wheels[0].steam_appid == 4243690
        assert s.exec(select(Game).where(Game.name == "Chainedvehicles")).first() is None


def test_reclassify_creates_a_game_from_a_parsed_token_and_reuses_it():
    engine = _make_engine()
    with Session(engine) as s:
        owner = _add_owner(s)
        first = _add_clip(s, owner, CHAINED_TOGETHER).id
        # A -share tail doesn't parse, but its leading token matches the game the
        # first clip creates.
        second = _add_clip(s, owner, CHAINED_TOGETHER.replace(".DVR.mp4", ".DVR-share.mp4")).id

        result = reclassify_null_games(s)

        assert result.created_games == ["Chained Together"]
        assert [(p.clip_id, p.game_name, p.outcome) for p in result.clips] == [
            (first, "Chained Together", "created"),
            (second, "Chained Together", "created"),
        ]
        assert not_none(s.get(Clip, first)).game_id == not_none(s.get(Clip, second)).game_id


def test_nvidia_spellings_classify_to_the_display_named_games():
    """The seeded display names drop NVIDIA's double space; the NVIDIA tokens must
    still land on those games, and the legacy Clair Obscur row is renamed in place."""
    engine = _make_engine()
    with Session(engine) as s:
        s.add(Game(name="Clair Obscur  Expedition 33", aliases=["Clair Obscur  Expedition 33"]))
        s.commit()
        clair_id = s.exec(select(Game)).one().id
        owner = _add_owner(s)
        ghost = _add_clip(s, owner, GHOST).id
        clair = _add_clip(s, owner, "Clair Obscur  Expedition 33 2026.01.15 - 20.00.00.01.DVR.mp4").id

        result = reclassify_null_games(s)

        rename = f"game {clair_id}: rename 'Clair Obscur  Expedition 33' -> 'Clair Obscur: Expedition 33'"
        assert rename in result.game_changes
        assert result.created_games == []
        assert [(p.clip_id, p.game_name) for p in result.clips] == [
            (ghost, "Ghost of Tsushima Director's Cut"),
            (clair, "Clair Obscur: Expedition 33"),
        ]
        assert not_none(s.get(Clip, clair)).game_id == clair_id
        renamed = not_none(s.get(Game, clair_id))
        assert (renamed.name, renamed.aliases) == ("Clair Obscur: Expedition 33", ["Clair Obscur  Expedition 33"])


def test_reclassify_never_creates_a_game_from_a_tolerant_token():
    engine = _make_engine()
    with Session(engine) as s:
        owner = _add_owner(s)
        clip = _add_clip(s, owner, "Unseen Game 2026.07.06 - 13.15.40.12.DVR-share.mp4")

        result = reclassify_null_games(s)

        assert result.created_games == []
        [plan] = result.clips
        assert plan.outcome == "unclassified"
        assert "'Unseen Game' matches no game" in not_none(plan.reason)
        assert not_none(s.get(Clip, clip.id)).game_id is None
        assert s.exec(select(Game).where(Game.name == "Unseen Game")).first() is None


def _file_db(tmp_path, monkeypatch) -> tuple[Path, Engine]:
    """A WAL-mode file DB shaped like prod before D16: a legacy Chainedvehicles
    row, no steam_appid column yet, and NULL-game clips. Points the module's
    settings and engine at it; returns (path, engine)."""
    path = tmp_path / "kf.db"
    setup = create_engine(f"sqlite:///{path}")
    SQLModel.metadata.create_all(setup)
    with Session(setup) as s:
        s.add(Game(name="Battlefield 6", aliases=["Battlefield 6", "BF6"]))
        s.add(Game(name="Chainedvehicles", aliases=["Chainedvehicles"]))
        s.add(Game(name="Clair Obscur  Expedition 33", aliases=["Clair Obscur  Expedition 33"]))
        s.commit()
        owner = _add_owner(s)
        _add_clip(s, owner, GHOST)
        _add_clip(s, owner, "Battlefield 6 2026.07.06 - 13.15.40.12.DVR-share.mp4")
        _add_clip(s, owner, "mystery clip.mp4")
    with setup.begin() as conn:
        conn.exec_driver_sql("PRAGMA journal_mode=WAL")
        conn.exec_driver_sql("ALTER TABLE games DROP COLUMN steam_appid")
    setup.dispose()
    monkeypatch.setattr(backfill_games, "get_settings", lambda: Settings(db_path=path))
    target = create_engine(f"sqlite:///{path}")
    monkeypatch.setattr(backfill_games, "engine", target)
    return path, target


def _dump(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


def test_dry_run_prints_the_plan_and_writes_nothing(tmp_path, monkeypatch, capsys):
    path, _ = _file_db(tmp_path, monkeypatch)
    before = _dump(path)

    backfill_games.main([])

    out = capsys.readouterr().out
    assert _dump(path) == before
    assert "rename 'Chainedvehicles' -> 'Chained Wheels'" in out
    assert "set steam_appid 4243690" in out
    assert "game 3: rename 'Clair Obscur  Expedition 33' -> 'Clair Obscur: Expedition 33'" in out
    assert 'create game "Ghost of Tsushima Director\'s Cut"' in out
    assert '-> "Ghost of Tsushima Director\'s Cut" (game' in out
    assert "Directors Cut'" not in out  # no NVIDIA spelling as a name
    assert "-> 'Battlefield 6' (game 1, existing)" in out
    assert "UNCLASSIFIED" in out and "mystery clip.mp4" in out
    assert "DRY RUN" in out


def test_apply_writes_the_plan_and_a_rerun_changes_nothing(tmp_path, monkeypatch, capsys):
    path, target = _file_db(tmp_path, monkeypatch)

    backfill_games.main(["--apply"])
    target.dispose()
    after_first = _dump(path)
    capsys.readouterr()
    backfill_games.main(["--apply"])
    target.dispose()

    out = capsys.readouterr().out
    assert _dump(path) == after_first
    assert "Games:\n  (no changes)" in out
    assert "0 game(s) created" in out
    with Session(target) as s:
        names = [g.name for g in s.exec(select(Game).order_by(Game.id))]  # ty: ignore[invalid-argument-type]
        assert names.count("Ghost of Tsushima Director's Cut") == 1
        assert not_none(s.get(Game, 2)).name == "Chained Wheels"  # id unchanged
        assert not_none(s.get(Game, 3)).name == "Clair Obscur: Expedition 33"  # id unchanged
        nulls = s.exec(select(Clip).where(Clip.game_id.is_(None))).all()  # ty: ignore[missing-attribute]
        assert [c.original_filename for c in nulls] == ["mystery clip.mp4"]


def test_apply_refuses_while_another_process_has_the_db_open(tmp_path, monkeypatch, capsys):
    path, _ = _file_db(tmp_path, monkeypatch)
    before = _dump(path)
    holder_code = (
        "import sqlite3, sys, time\n"
        "c = sqlite3.connect(sys.argv[1]); c.execute('select count(*) from games').fetchall()\n"
        "print('open', flush=True); time.sleep(60)"
    )
    holder = subprocess.Popen(
        [sys.executable, "-c", holder_code, str(path)],
        stdout=subprocess.PIPE, text=True,
    )
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "open"
        with pytest.raises(SystemExit) as exc:
            backfill_games.main(["--apply"])
    finally:
        holder.kill()
        holder.wait()

    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "Stop the server" in err and ".backup" in err
    assert _dump(path) == before


def test_the_in_use_probe_is_clear_once_the_other_process_exits(tmp_path, monkeypatch):
    path, _ = _file_db(tmp_path, monkeypatch)
    subprocess.run(
        [sys.executable, "-c",
         "import sqlite3, sys; sqlite3.connect(sys.argv[1]).execute('select 1').fetchall()",
         str(path)],
        check=True,
    )
    assert backfill_games.db_held_by_another_process(path) is False
