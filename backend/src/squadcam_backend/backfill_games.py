"""Backfill (C2, extended for D16): give NULL-game clips a game, creating games
the way ingest now does, and apply the seeded game renames/aliases.

Per NULL-game clip, oldest first:

1. `parse_filename` matches a tool grammar → `ingest.get_or_create_game` on its
   token: an existing game, or a new one (D16 — clip 298's Ghost of Tsushima
   reached detection as "Game: unknown." and was called RDR2).
2. Otherwise the tolerant leading token (below) → an EXISTING game only. It is
   never used to create one, because a name the grammar rejects is exactly the
   kind of misparse that would mint junk games.
3. Otherwise the clip stays NULL and the plan says why.

Before that, `seed.reconcile_games` runs, so the seeded renames and aliases land
in the same transaction (e.g. game 5 "Chainedvehicles" -> "Chained Wheels").

Why a separate extractor instead of `parse_filename`/`_NVIDIA_RE` for step 2:
that regex anchors the whole filename (`...\\.(?P<ext>mp4|jxr|png)$`), so any
tail beyond the NVIDIA grammar's counter/DVR/ext — e.g. `reencode_video.py`'s
"-trim"/"-share" or a hand-edited "-00.00.00.000" timecode suffix — fails the
match entirely even though the filename's *leading* game name is intact. This
module only needs that leading token, so it uses its own tolerant regex rather
than touching `_NVIDIA_RE`, which is pinned by test_capture_time.py and used for
the (higher-stakes) capture-time parse.

Usage (from backend/, SQUADCAM_DB_PATH naming the DB):

    uv run python -m squadcam_backend.backfill_games            # dry run (default)
    uv run python -m squadcam_backend.backfill_games --apply

The dry run applies everything to an in-memory snapshot of the DB and prints the
plan, so it writes nothing and is safe while the server runs. `--apply` refuses
while another process has the DB open (the server), so stop it first
(`docker compose down`) and take a backup (`sqlite3 <db> ".backup <db>.pre-backfill-games.db"`).
Idempotent and self-resuming: it only ever looks at clips still NULL, in one
transaction, so a re-run after a crash or a completed run just re-plans what's left.
"""

from __future__ import annotations

import argparse
import fcntl
import logging
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import Engine
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from .capture_time import parse_filename
from .config import get_settings
from .db import _apply_additive_schema, engine
from .ingest import find_game, get_or_create_game
from .models import Clip, Game
from .seed import reconcile_games

log = logging.getLogger("squadcam.backfill_games")

# The leading game-token ends right before the NVIDIA dot-separated date stamp
# (" 2026.08.21" etc.) — same date grammar as _NVIDIA_RE's Y/Mo/D group, but
# unanchored: no requirement that anything in particular follows it. Xbox's
# dash-separated dates ("2026-08-21") are out of scope tonight (D5 held) —
# do not widen this to match them.
_DATE_STAMP_RE = re.compile(r" 20\d{2}\.\d{2}\.\d{2}")

# SQLite's WAL "dead man switch" byte in the -shm file (WALINDEX_LOCK_OFFSET 120
# + 8 lock slots). Every open WAL connection holds a shared lock on it for its
# whole life — /proc/locks on the server shows the running container's `128 128` read
# lock on the live killfeed.db-shm (2026-09-26) — so failing to take it
# exclusively means another process has the DB open.
_WAL_DMS_BYTE = 128

BACKUP_HINT = 'sqlite3 "{db}" ".backup {db}.pre-backfill-games.db"'


@dataclass(frozen=True)
class ClipPlan:
    clip_id: int
    filename: str
    game_id: int | None
    game_name: str | None
    # "existing" | "created" (the game is new in this run) | "unclassified"
    outcome: str
    reason: str | None = None


@dataclass(frozen=True)
class BackfillResult:
    matched: int
    unmatched: int
    unmatched_filenames: list[str] = field(default_factory=list)
    clips: list[ClipPlan] = field(default_factory=list)
    game_changes: list[str] = field(default_factory=list)
    created_games: list[str] = field(default_factory=list)


def _leading_game_token(filename: str) -> str | None:
    """Substring before the first ' YYYY.MM.DD' date stamp, or None if absent."""
    m = _DATE_STAMP_RE.search(filename)
    if not m:
        return None
    return filename[: m.start()].strip()


def _classify(session: Session, filename: str, games: list[Game]) -> tuple[Game | None, bool, str | None]:
    """(game, created, reason-if-none) for one clip's filename."""
    parsed = parse_filename(filename)
    if parsed is not None and parsed.game_token:
        game, created = get_or_create_game(session, parsed.game_token, games)
        if game is not None:
            return game, created, None
        return None, False, f"token {parsed.game_token!r} is not a game"
    token = _leading_game_token(filename)
    if token is None:
        return None, False, "no ' YYYY.MM.DD' date stamp to find a game token before"
    game = find_game(token, games)
    if game is not None:
        return game, False, None
    return None, False, (
        f"leading token {token!r} matches no game, and the name doesn't fully parse, "
        "so no game is created from it"
    )


def reclassify_null_games(session: Session) -> BackfillResult:
    """Reconcile seeded games, then classify every NULL-game clip. Commits."""
    game_changes = reconcile_games(session)
    session.flush()
    games = list(session.exec(select(Game)))
    clips = list(
        session.exec(
            select(Clip)
            .where(Clip.game_id.is_(None))  # ty: ignore[missing-attribute]
            .order_by(Clip.id)  # ty: ignore[invalid-argument-type]
        )
    )

    plans: list[ClipPlan] = []
    created_games: list[str] = []
    for clip in clips:
        assert clip.id is not None
        game, created, reason = _classify(session, clip.original_filename, games)
        if game is None:
            plans.append(ClipPlan(clip.id, clip.original_filename, None, None, "unclassified", reason))
            log.warning("backfill_games: clip %s unclassified — %s", clip.id, reason)
            continue
        if created:
            created_games.append(game.name)
        clip.game_id = game.id
        session.add(clip)
        plans.append(ClipPlan(
            clip.id, clip.original_filename, game.id, game.name,
            "created" if game.name in created_games else "existing",
        ))

    session.commit()

    unmatched = [p.filename for p in plans if p.outcome == "unclassified"]
    result = BackfillResult(
        matched=len(plans) - len(unmatched),
        unmatched=len(unmatched),
        unmatched_filenames=unmatched,
        clips=plans,
        game_changes=game_changes,
        created_games=created_games,
    )
    log.info(
        "backfill_games: matched=%d unmatched=%d created_games=%d (of %d NULL-game clips)",
        result.matched, result.unmatched, len(created_games), len(clips),
    )
    return result


def db_held_by_another_process(db_path: Path) -> bool:
    """True when some other process has `db_path` open in WAL mode (the server).

    Must run before THIS process opens the DB: POSIX locks are per process, so
    our own connection's lock wouldn't conflict, and closing this probe's fd would
    drop it. No -shm file means no WAL connection is open. Raises OSError when the
    -shm can't be opened read-write — the caller can't write the DB then either.
    """
    shm = Path(f"{db_path}-shm")
    if not shm.exists():
        return False
    with open(shm, "r+b") as f:
        try:
            fcntl.lockf(f, fcntl.LOCK_EX | fcntl.LOCK_NB, 1, _WAL_DMS_BYTE)
        except OSError:
            return True
        fcntl.lockf(f, fcntl.LOCK_UN, 1, _WAL_DMS_BYTE)
    return False


def _prepare_schema(target: Engine) -> None:
    # The app's lifespan normally does this; `games.steam_appid` may not exist yet
    # on a DB last opened by older code.
    SQLModel.metadata.create_all(target)
    _apply_additive_schema(target)


def _snapshot_engine(db_path: Path) -> Engine:
    """An in-memory copy of `db_path`, opened read-only, for the dry run."""
    source = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    memory = sqlite3.connect(":memory:", check_same_thread=False)
    try:
        source.backup(memory)
    finally:
        source.close()
    return create_engine("sqlite://", creator=lambda: memory, poolclass=StaticPool)


def _print_plan(result: BackfillResult, *, applied: bool) -> None:
    print("Games:")
    for line in result.game_changes:
        print(f"  {line}")
    for name in result.created_games:
        print(f"  create game {name!r} (from a filename token)")
    if not result.game_changes and not result.created_games:
        print("  (no changes)")
    print("Clips:")
    for p in result.clips:
        if p.outcome == "unclassified":
            print(f"  {p.clip_id}: UNCLASSIFIED — {p.reason}  [{p.filename}]")
        else:
            print(f"  {p.clip_id} -> {p.game_name!r} (game {p.game_id}, {p.outcome})")
    if not result.clips:
        print("  (no NULL-game clips)")
    print(
        f"Summary: {result.matched} of {len(result.clips)} NULL-game clips classified, "
        f"{len(result.created_games)} game(s) created, {result.unmatched} unclassified."
    )
    if not applied:
        print("DRY RUN — nothing was written. Re-run with --apply once the server is stopped.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="backfill_games",
        description="Classify NULL-game clips, creating games from filename tokens.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="print the plan, write nothing (default)")
    mode.add_argument(
        "--apply", action="store_true",
        help="write it; refuses while the server has the DB open — stop it and take a .backup first",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    db_path = Path(get_settings().db_path)

    if not args.apply:
        target = _snapshot_engine(db_path)
    else:
        try:
            held = db_held_by_another_process(db_path)
        except OSError as exc:
            print(f"Refusing --apply: can't check whether {db_path} is in use ({exc}).", file=sys.stderr)
            sys.exit(2)
        if held:
            print(
                f"Refusing --apply: another process (the server?) has {db_path} open.\n"
                "Stop the server first (`docker compose down` in the repo on the server), then take a "
                f"backup:\n  {BACKUP_HINT.format(db=db_path)}\nand re-run with --apply.",
                file=sys.stderr,
            )
            sys.exit(2)
        print(f"Applying to {db_path}. You should have a fresh backup: {BACKUP_HINT.format(db=db_path)}")
        target = engine

    _prepare_schema(target)
    with Session(target) as session:
        result = reclassify_null_games(session)
    _print_plan(result, applied=args.apply)


if __name__ == "__main__":
    main()
