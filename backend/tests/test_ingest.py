"""Ingest tests (S2) — the drop-dir scan, owner attribution, and dedupe.

Same style as the other suites: an in-memory StaticPool engine monkeypatched onto
the module, no TestClient. `get_settings` is monkeypatched (not env-poked) because
it's `lru_cache`d, and `probe_creation_time_utc` is stubbed by default so a scan
over zero-byte fixture files never shells out to ffprobe.

Test list:
  - new files enqueue, attributed to the owner of the folder they sit in (their tz)
  - a second scan enqueues nothing (dedupe on (owner, filename)), incl. same name
    under two owners
  - unknown game token -> the game is created verbatim; game_id None only for an
    unparseable or non-game name; an alias ("BF6") matches
  - reencode_video.py outputs ("-15mb.mp4", "-8mb.mp4") are skipped
  - .mkv is skipped with a warning, warned once per file across scans
  - anything under `<user>/.sync/` (Resilio metadata + its Archive) is skipped
  - screenshots (.jxr/.png/.jpg) are never enqueued
  - a user whose folder doesn't exist is skipped, not fatal
  - capture-time fallback order: filename -> container -> mtime
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import not_none
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from squadcam_backend import ingest
from squadcam_backend.config import Settings
from squadcam_backend.ingest import _classify_game, _resolve_capture_time, scan_once
from squadcam_backend.models import (
    Clip,
    ClipStatus,
    Game,
    SourceTool,
    TimeSource,
    User,
)
from squadcam_backend.seed import reconcile_games

PT = "America/Los_Angeles"
ET = "America/New_York"

# A real BF6 sample name (spike §2a): local wall-clock 21:17:03 on 2026-08-18.
BF6_NAME = "Battlefield 6 2026.08.18 - 21.17.03.10.DVR.mp4"


@pytest.fixture
def db(monkeypatch, tmp_path):
    """In-memory DB + a tmp drop root, with two users' folders created.

    Returns (engine, root). ffprobe is stubbed to "no container tag" so the scan
    stays offline; tests that want the container branch re-patch it.
    """
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(User(gamertag="WolfRunner", real_name="Devon", tz=PT, resilio_folder="Devon"))
        s.add(User(gamertag="Tayrific", real_name="Sam", tz=ET, resilio_folder="Sam"))
        s.add(Game(name="Battlefield 6", aliases=["Battlefield 6", "BF6"]))
        s.commit()

    root = tmp_path / "drop"
    (root / "Devon").mkdir(parents=True)
    (root / "Sam").mkdir(parents=True)

    monkeypatch.setattr(ingest, "engine", engine)
    monkeypatch.setattr(ingest, "get_settings", lambda: Settings(resilio_root=root))
    monkeypatch.setattr(ingest, "probe_creation_time_utc", lambda path: None)
    # Module-global "warn once" set leaks across tests otherwise.
    ingest._warned_unsupported.clear()
    return engine, root


def _touch(path: Path, *, age_s: float = 120.0) -> Path:
    """Create an empty fixture file, back-dating its mtime by `age_s` seconds.

    Default 120s > ingest.SETTLE_SECONDS so scan_once's settle guard treats it as
    a finished file; pass a smaller age to exercise the guard (still-writing) or a
    negative age to exercise a future-dated mtime.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    mtime = datetime.now(UTC).timestamp() - age_s
    os.utime(path, (mtime, mtime))
    return path


def _clips(engine) -> list[Clip]:
    with Session(engine) as s:
        return list(s.exec(select(Clip).order_by(Clip.id)))  # ty: ignore[invalid-argument-type]


def _user_id(engine, gamertag: str) -> int:
    with Session(engine) as s:
        return not_none(s.exec(select(User).where(User.gamertag == gamertag)).one().id)


# --- enqueue + owner attribution ---------------------------------------------

def test_scan_enqueues_a_new_clip_as_queued(db):
    engine, root = db
    _touch(root / "Devon" / BF6_NAME)

    assert scan_once() == 1

    clip = _clips(engine)[0]
    assert clip.original_filename == BF6_NAME
    assert clip.original_path == str((root / "Devon" / BF6_NAME).resolve())
    assert clip.status == ClipStatus.QUEUED
    assert clip.source_tool == SourceTool.NVIDIA


def test_owner_is_the_folder_the_file_sits_in(db):
    engine, root = db
    _touch(root / "Devon" / BF6_NAME)
    _touch(root / "Sam" / "Battlefield 6 2026.08.18 - 22.00.00.01.DVR.mp4")

    scan_once()

    by_name = {c.original_filename: c.owner_user_id for c in _clips(engine)}
    assert by_name[BF6_NAME] == _user_id(engine, "WolfRunner")
    assert by_name["Battlefield 6 2026.08.18 - 22.00.00.01.DVR.mp4"] == _user_id(engine, "Tayrific")


def test_capture_time_uses_the_owning_users_timezone(db):
    # The same wall-clock name in two folders resolves to two different UTC
    # instants — attribution feeds the tz, which feeds the correlation key (R8).
    engine, root = db
    _touch(root / "Devon" / BF6_NAME)
    _touch(root / "Sam" / BF6_NAME)

    assert scan_once() == 2

    times = sorted(not_none(c.capture_time_utc) for c in _clips(engine))
    assert times[0] == datetime(2026, 8, 19, 1, 17, 3)  # ET (UTC-4), naive on read
    assert times[1] == datetime(2026, 8, 19, 4, 17, 3)  # PT (UTC-7)


def test_clips_in_nested_subdirs_are_found(db):
    engine, root = db
    _touch(root / "Devon" / "2026" / "August" / BF6_NAME)

    assert scan_once() == 1
    assert _clips(engine)[0].original_filename == BF6_NAME


# --- dedupe -------------------------------------------------------------------

def test_second_scan_enqueues_nothing(db):
    engine, root = db
    _touch(root / "Devon" / BF6_NAME)

    assert scan_once() == 1
    assert scan_once() == 0
    assert len(_clips(engine)) == 1


def test_dedupe_is_per_owner_not_global(db):
    # Same filename under two owners is two distinct moments, not a duplicate.
    engine, root = db
    _touch(root / "Devon" / BF6_NAME)
    scan_once()
    _touch(root / "Sam" / BF6_NAME)

    assert scan_once() == 1
    assert len(_clips(engine)) == 2


# --- settle guard (mid-write race) --------------------------------------------

def test_still_writing_file_is_skipped(db):
    # A file whose mtime is within SETTLE_SECONDS is still being written (a copy
    # in flight) — skip it so a partial .mp4 never gets queued and fails ffprobe.
    engine, root = db
    _touch(root / "Devon" / BF6_NAME, age_s=0)

    assert scan_once() == 0
    assert _clips(engine) == []


def test_settled_file_is_ingested_on_a_later_pass(db):
    # Same file, once it stops changing (mtime now older than the window), is
    # picked up — no clips row was created while it settled, so retry is automatic.
    engine, root = db
    path = _touch(root / "Devon" / BF6_NAME, age_s=0)
    assert scan_once() == 0

    # Re-stamp an old mtime to simulate the copy finishing.
    old = datetime.now(UTC).timestamp() - (ingest.SETTLE_SECONDS + 5)
    os.utime(path, (old, old))

    assert scan_once() == 1
    assert len(_clips(engine)) == 1


def test_future_dated_mtime_is_not_blocked(db):
    # Source clock ahead of ours -> negative age. A negative age is a settled
    # file, not a still-writing one; the `0 <=` clamp must let it through rather
    # than skip it forever until our clock catches up.
    engine, root = db
    _touch(root / "Devon" / BF6_NAME, age_s=-3600)

    assert scan_once() == 1
    assert len(_clips(engine)) == 1


# --- game classification ------------------------------------------------------

def test_known_game_token_sets_game_id(db):
    engine, root = db
    _touch(root / "Devon" / BF6_NAME)
    scan_once()

    with Session(engine) as s:
        game_id = s.exec(select(Game)).one().id
    assert _clips(engine)[0].game_id == game_id


def test_alias_token_matches_the_same_game(db):
    engine, root = db
    _touch(root / "Devon" / "BF6 2026.08.18 - 21.17.03.10.DVR.mp4")
    scan_once()

    with Session(engine) as s:
        game_id = s.exec(select(Game)).one().id
    assert _clips(engine)[0].game_id == game_id


GHOST_NAME = "Ghost of Tsushima  Directors Cut 2026.09.26 - 20.56.07.07.DVR.mp4"


def _games(engine) -> list[Game]:
    with Session(engine) as s:
        return list(s.exec(select(Game).order_by(Game.id)))  # ty: ignore[invalid-argument-type]


def test_unknown_game_token_creates_the_game_verbatim(db, caplog):
    """D16: clip 298 reached detection as "Game: unknown." because its token
    matched no seeded game. The token now becomes a game, named as NVIDIA wrote it
    (double space for the colon, like "Clair Obscur  Expedition 33")."""
    engine, root = db
    _touch(root / "Devon" / GHOST_NAME)

    with caplog.at_level(logging.INFO, logger="squadcam.ingest"):
        scan_once()

    ghost = _games(engine)[-1]
    assert (ghost.name, ghost.aliases) == (
        "Ghost of Tsushima  Directors Cut", ["Ghost of Tsushima  Directors Cut"],
    )
    clip = _clips(engine)[0]
    assert clip.game_id == ghost.id
    assert clip.source_tool == SourceTool.NVIDIA
    assert any("created game" in r.getMessage() and "Ghost of Tsushima" in r.getMessage()
               for r in caplog.records if r.levelno == logging.INFO)


def test_a_created_game_is_reused_across_case_and_spacing_variants(db):
    engine, root = db
    _touch(root / "Devon" / GHOST_NAME)
    # Same pass: a case variant from the other owner.
    _touch(root / "Sam" / "GHOST OF TSUSHIMA  DIRECTORS CUT 2026.09.26 - 21.00.00.08.DVR.mp4")
    scan_once()
    # Later pass: a single-space spelling, and Xbox Game Bar's grammar.
    _touch(root / "Devon" / "Ghost of Tsushima Directors Cut 2026.09.27 - 10.00.00.09.DVR.mp4")
    _touch(root / "Devon" / "Ghost of Tsushima Director's Cut 2026-09-27 11-00-00.mp4")
    scan_once()

    names = [g.name for g in _games(engine)]
    assert names == ["Battlefield 6", "Ghost of Tsushima  Directors Cut"]
    ghost_id = _games(engine)[-1].id
    assert [c.game_id for c in _clips(engine)] == [ghost_id] * 4


def test_a_token_matching_a_seeded_game_by_spacing_creates_nothing(db):
    engine, root = db
    with Session(engine) as s:
        s.add(Game(name="Clair Obscur  Expedition 33", aliases=["Clair Obscur  Expedition 33"]))
        s.commit()
    _touch(root / "Devon" / "Clair Obscur Expedition 33 2026.09.01 - 10.00.00.01.DVR.mp4")
    scan_once()

    assert [g.name for g in _games(engine)] == ["Battlefield 6", "Clair Obscur  Expedition 33"]
    assert _clips(engine)[0].game_id == _games(engine)[-1].id


def test_nvidia_tokens_classify_to_the_seeded_display_names(db):
    """The seeded names drop NVIDIA's double space ("Clair Obscur: Expedition 33",
    "Ghost of Tsushima Director's Cut"); ingest must still file NVIDIA's spelling
    there rather than create a double-spaced twin."""
    engine, root = db
    with Session(engine) as s:
        reconcile_games(s)
        s.commit()
    games_before = len(_games(engine))
    _touch(root / "Devon" / GHOST_NAME)
    _touch(root / "Sam" / "Clair Obscur  Expedition 33 2026.09.01 - 10.00.00.01.DVR.mp4")
    scan_once()

    by_id = {g.id: g.name for g in _games(engine)}
    assert len(by_id) == games_before
    assert sorted(by_id[c.game_id] for c in _clips(engine)) == [
        "Clair Obscur: Expedition 33", "Ghost of Tsushima Director's Cut",
    ]


def test_the_chainedvehicles_token_classifies_to_chained_wheels(db):
    engine, root = db
    with Session(engine) as s:
        s.add(Game(name="Chained Wheels", aliases=["Chained Wheels", "Chainedvehicles"]))
        s.commit()
    _touch(root / "Devon" / "Chainedvehicles 2026.03.31 - 16.04.39.04.DVR.mp4")
    _touch(root / "Sam" / "ChainedVehicles 2026.09.01 - 16.24.01.03.DVR.mp4")
    scan_once()

    wheels = _games(engine)[-1]
    assert wheels.name == "Chained Wheels" and len(_games(engine)) == 2
    assert [c.game_id for c in _clips(engine)] == [wheels.id, wheels.id]


@pytest.mark.parametrize("name", [
    # the -share re-export tail breaks the grammar: tool UNKNOWN, no token
    "Some New Game 2026.07.06 - 13.15.40.12.DVR-share.mp4",
    "mystery clip.mp4",
    # a clean parse whose token names no game
    "Desktop 2026.09.26 - 20.56.07.07.DVR.mp4",
])
def test_no_game_is_created_from_an_unparseable_or_non_game_name(db, name):
    engine, root = db
    _touch(root / "Devon" / name)
    scan_once()

    assert [g.name for g in _games(engine)] == ["Battlefield 6"]
    assert _clips(engine)[0].game_id is None


def test_classify_game_matches_case_insensitively_and_ignores_no_token():
    games = [Game(id=7, name="Battlefield 6", aliases=["Battlefield 6", "BF6"])]
    assert _classify_game("battlefield 6", games) == 7
    assert _classify_game("bf6", games) == 7
    assert _classify_game("Battlefield  6", games) == 7
    assert _classify_game("Halo", games) is None
    assert _classify_game(None, games) is None
    assert _classify_game("", games) is None
    assert _classify_game(" - ", games) is None


# --- skips --------------------------------------------------------------------

@pytest.mark.parametrize("name", [
    "Battlefield 6 2026.08.18 - 21.17.03.10.DVR-15mb.mp4",
    "Battlefield 6 2026.08.18 - 21.17.03.10.DVR-8mb.mp4",
    "Battlefield 6 2026.08.18 - 21.17.03.10.DVR-120MB.mp4",
])
def test_reencode_outputs_are_skipped(db, name):
    engine, root = db
    _touch(root / "Devon" / name)

    assert scan_once() == 0
    assert _clips(engine) == []


def test_unsupported_container_is_skipped_and_warned_once(db, caplog):
    engine, root = db
    _touch(root / "Devon" / "Battlefield 6 2026.08.18 - 21.17.03.10.mkv")

    with caplog.at_level(logging.WARNING, logger="squadcam.ingest"):
        assert scan_once() == 0
        assert scan_once() == 0  # warn-once is across scans, not per scan

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert ".mkv" in warnings[0].getMessage()
    assert _clips(engine) == []


@pytest.mark.parametrize("name", [
    "Battlefield 6 Screenshot 2026.08.18 - 21.17.03.10.jxr",
    "Battlefield 6 Screenshot 2026.08.18 - 21.17.03.10.png",
    "20260818211703_1.jpg",
])
def test_screenshots_are_not_enqueued(db, name):
    engine, root = db
    _touch(root / "Devon" / name)

    assert scan_once() == 0
    assert _clips(engine) == []


def test_resilio_sync_archive_is_never_ingested(db):
    # Resilio archives deleted files under `<user>/.sync/Archive/`, and rglob
    # matches dot-names, so without the skip an archived twin re-ingests seconds
    # after its live clip is deleted (dedupe is owner + filename, never the path).
    engine, root = db
    _touch(root / "Devon" / ".sync" / "Archive" / "Battlefield 6" / BF6_NAME)
    live = _touch(root / "Devon" / "Battlefield 6" / "Battlefield 6 2026.08.19 - 10.00.00.01.DVR.mp4")

    assert scan_once() == 1

    paths = [c.original_path for c in _clips(engine)]
    assert paths == [str(live.resolve())]


def test_missing_user_folder_is_skipped_not_fatal(db):
    engine, root = db
    _touch(root / "Devon" / BF6_NAME)
    (root / "Sam").rmdir()  # Sam hasn't synced yet

    assert scan_once() == 1
    assert len(_clips(engine)) == 1


def test_empty_drop_root_enqueues_nothing(db):
    engine, _root = db
    assert scan_once() == 0
    assert _clips(engine) == []


# --- capture-time fallback ladder ---------------------------------------------

def test_capture_time_prefers_the_filename(db, tmp_path, monkeypatch):
    # A container tag is available and deliberately wrong — the filename wins.
    monkeypatch.setattr(
        ingest, "probe_creation_time_utc",
        lambda path: datetime(2001, 1, 1, tzinfo=UTC),
    )
    path = _touch(tmp_path / BF6_NAME)

    when, source = _resolve_capture_time(path, PT)

    assert source == TimeSource.FILENAME
    assert when == datetime(2026, 8, 19, 4, 17, 3, tzinfo=UTC)


def test_capture_time_falls_back_to_the_container(db, tmp_path, monkeypatch):
    tagged = datetime(2026, 8, 19, 4, 17, 3, tzinfo=UTC)
    monkeypatch.setattr(ingest, "probe_creation_time_utc", lambda path: tagged)
    path = _touch(tmp_path / "unparseable-name.mp4")

    when, source = _resolve_capture_time(path, PT)

    assert source == TimeSource.CONTAINER
    assert when == tagged


def test_capture_time_falls_back_to_mtime_last(db, tmp_path, monkeypatch):
    monkeypatch.setattr(ingest, "probe_creation_time_utc", lambda path: None)
    path = _touch(tmp_path / "unparseable-name.mp4")
    stamp = datetime(2026, 8, 19, 4, 17, 3, tzinfo=UTC).timestamp()
    os.utime(path, (stamp, stamp))

    when, source = _resolve_capture_time(path, PT)

    assert source == TimeSource.MTIME
    assert when == datetime(2026, 8, 19, 4, 17, 3, tzinfo=UTC)


def test_a_dst_gap_filename_falls_through_to_the_container(db, tmp_path, monkeypatch):
    # 2026-03-08 02:30 never happens in PT (spring forward) — a bad clock or a
    # hand-edited name. Must not be silently normalized; fall down the ladder.
    tagged = datetime(2026, 3, 8, 10, 30, tzinfo=UTC)
    monkeypatch.setattr(ingest, "probe_creation_time_utc", lambda path: tagged)
    path = _touch(tmp_path / "Battlefield 6 2026.03.08 - 02.30.00.01.DVR.mp4")

    when, source = _resolve_capture_time(path, PT)

    assert source == TimeSource.CONTAINER
    assert when == tagged


def test_scan_records_the_time_source_it_used(db):
    engine, root = db
    _touch(root / "Devon" / BF6_NAME)
    scan_once()

    assert _clips(engine)[0].time_source == TimeSource.FILENAME
