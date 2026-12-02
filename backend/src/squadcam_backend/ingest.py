"""Ingest (S2): scan each user's Resilio drop dir and enqueue new clips.

Per clip: attribute to the owner (by which user folder it sits in -> their tz),
classify tool + game, resolve capture-time -> UTC, insert a `clips` row `queued`.
A game token no existing game matches creates that game (D16), so a new title
never reaches detection as "Game: unknown." (clip 298, 2026-09-26).

Idempotent: dedupe on (owner_user_id, original_filename). Any copy or re-sync step
can change a file's timestamps, so the filename — not the timestamps — is the
identity.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from pathlib import Path

from sqlmodel import Session, select

from .capture_time import NonexistentLocalTime, local_to_utc, parse_filename
from .config import get_settings
from .db import engine
from .models import Clip, ClipStatus, Game, SourceTool, TimeSource, User
from .probe import probe_creation_time_utc

log = logging.getLogger("squadcam.ingest")

# Extensions we ingest as clips. Screenshots (.jxr/.png/.jpg) are recognized by the
# parser but not enqueued — the skeleton processes video only.
VIDEO_SUFFIXES = {".mp4"}

# Video containers we deliberately do NOT ingest, because all three capture tools
# (NVIDIA / Xbox Game Bar / Steam) emit .mp4 today. Processing would read them (it
# re-encodes every input), but capture_time's filename grammar and probe's
# creation_time only cover those tools' .mp4 files (an OBS .mkv would arrive with no
# game and an mtime capture time, the co-op key), and trim.cut_source writes MP4 over
# the source's own name. Warn once per file so the gap is observable if a tool changes.
UNSUPPORTED_VIDEO_SUFFIXES = {".mkv", ".mov", ".webm", ".avi"}
_warned_unsupported: set[str] = set()

# reencode_video.py's manual-share outputs ("… - 21.02.28.03.DVR-15mb.mp4") are
# re-encodes of a capture that sits beside them in the sync tree. Ingesting them
# duplicates the moment, and — because the "-15mb" suffix breaks filename parsing —
# they fall back to file-timestamp capture times, which would pollute the co-op
# correlation key (D5). Skip them at ingest.
REENCODE_OUTPUT_RE = re.compile(r"-\d+mb\.mp4$", re.IGNORECASE)

# A capture can be enqueued mid-write: any in-place copy into the drop dir — a
# manual `cp`/`rsync`, or an initial Resilio sync that writes to the final name —
# grows the file byte-by-byte with a *fresh* mtime, and these .DVR.mp4 recordings
# put the moov atom last, so until the whole file lands ffprobe reads no duration
# and processing fails ("could not read a positive duration"; hit 2026-08-23 when
# a test clip was hand-copied into orion mid-scan). Skip a file whose mtime is
# within the last SETTLE_SECONDS — still being written — and let a later pass
# ingest it once it stops changing; no clips row is created, so the retry is
# automatic. A *settled* Resilio file is safe here: Resilio preserves the source
# mtime (verified against the atlas feed — mtime == capture time), which is
# always older than this window. 30s clears a LAN copy of a ~80MB clip while
# still ingesting within a few scan intervals.
SETTLE_SECONDS = 30


# Filename tokens that parse cleanly but name no game. NVIDIA labels a capture
# taken outside any recognised game "Desktop …"; auto-creating a "Desktop" game
# from it would be junk. Compared by game_key.
_NON_GAME_KEYS = frozenset({"desktop"})


def game_key(name: str) -> str:
    """The identity a filename token and a game's name/aliases are matched on:
    casefolded, letters and digits only.

    Because the capture tools spell one title several ways — NVIDIA turns a colon
    into a double space ("Clair Obscur  Expedition 33"), drops an apostrophe for
    some titles and keeps it for others, and has written both "Chainedvehicles"
    and "ChainedVehicles" — and a key that ignores case, spacing and punctuation
    keeps each spelling on one game. Two real titles differing only in those is
    not a case this corpus has.
    """
    return "".join(ch for ch in name.casefold() if ch.isalnum())


def _game_keys(game: Game) -> set[str]:
    return {game_key(game.name), *(game_key(a) for a in game.aliases)}


def find_game(game_token: str | None, games: list[Game]) -> Game | None:
    """The game whose name or an alias matches `game_token` by game_key, first hit
    in `games` order; None for no token or no match."""
    if not game_token:
        return None
    key = game_key(game_token)
    if not key:
        return None
    return next((g for g in games if key in _game_keys(g)), None)


def _classify_game(game_token: str | None, games: list[Game]) -> int | None:
    game = find_game(game_token, games)
    return game.id if game else None


def get_or_create_game(session: Session, game_token: str, games: list[Game]) -> tuple[Game | None, bool]:
    """(game, created) for a token that `parse_filename` positively identified.

    Matches an existing game first; otherwise creates one named with the token
    verbatim (stripped) — the same convention the seeded rows follow, so NVIDIA's
    double-space-for-colon form is kept — and appends it to `games` so the next
    clip of that game in the same pass reuses it. Returns (None, False) for a
    token with no letters/digits or a known non-game token. Flushes so the new
    row has an id; the caller commits.

    Only pass a token from a full grammar match, never a tolerant extraction,
    because that's the guard against creating games from misparsed names.
    """
    existing = find_game(game_token, games)
    if existing is not None:
        return existing, False
    name = game_token.strip()
    key = game_key(name)
    if not key or key in _NON_GAME_KEYS:
        return None, False
    game = Game(name=name, aliases=[name])
    session.add(game)
    session.flush()
    games.append(game)
    log.info("created game %s %r from filename token", game.id, game.name)
    return game, True


def _resolve_capture_time(path: Path, tz: str):
    """(utc_datetime, TimeSource). filename -> container creation_time -> mtime.

    Takes no SourceTool: `parse_filename` already identifies the tool from the name,
    so a caller-supplied hint would be redundant, never contradictory.
    """
    parsed = parse_filename(path.name)
    if parsed is not None:
        try:
            return local_to_utc(parsed.naive_local, tz), TimeSource.FILENAME
        except NonexistentLocalTime:
            pass  # bad clock / hand-edited name — fall through to container/mtime

    container = probe_creation_time_utc(path)
    if container is not None:
        return container, TimeSource.CONTAINER

    mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
    return mtime, TimeSource.MTIME


def scan_once() -> int:
    """One ingest pass over all users' drop dirs. Returns the count newly enqueued."""
    settings = get_settings()
    root = settings.resilio_root
    new = 0

    with Session(engine) as session:
        users = list(session.exec(select(User)))
        games = list(session.exec(select(Game)))

        for user in users:
            user_dir = root / user.resilio_folder
            if not user_dir.is_dir():
                continue

            for path in sorted(user_dir.rglob("*")):
                if not path.is_file():
                    continue
                if ".sync" in path.parts:
                    # Resilio's metadata dir, and its Archive of deleted files.
                    # rglob matches dot-names (unlike a shell glob), so without
                    # this the archive is an ingest source: clip 262 was ingested
                    # straight out of `.sync/Archive` today, and every archived
                    # twin of a live clip would re-ingest seconds after that clip
                    # is deleted — the exact loop DELETE /api/clips/{id} exists
                    # to prevent, since dedupe is (owner, filename) only.
                    continue
                suffix = path.suffix.lower()
                if suffix not in VIDEO_SUFFIXES:
                    if suffix in UNSUPPORTED_VIDEO_SUFFIXES and str(path) not in _warned_unsupported:
                        _warned_unsupported.add(str(path))
                        log.warning("skipping %s — only %s is ingested", path.name, "/".join(sorted(VIDEO_SUFFIXES)))
                    continue
                if REENCODE_OUTPUT_RE.search(path.name):
                    log.debug("skipping re-encode output %s", path.name)
                    continue

                try:
                    mtime = path.stat().st_mtime
                except OSError:
                    # Vanished between rglob() and here (a Resilio rename, or the
                    # source removed) — don't abort the whole scan for one file.
                    continue
                age_s = datetime.now(UTC).timestamp() - mtime
                # `0 <=` guards a future-dated mtime (source clock ahead): a
                # negative age is a settled file, not a still-writing one, so it
                # must be ingested, not perpetually skipped.
                if 0 <= age_s < SETTLE_SECONDS:
                    log.debug("skipping %s — modified %.0fs ago, still settling", path.name, age_s)
                    continue

                already = session.exec(
                    select(Clip).where(
                        Clip.owner_user_id == user.id,
                        Clip.original_filename == path.name,
                    )
                ).first()
                if already:
                    continue

                parsed = parse_filename(path.name)
                tool = parsed.source_tool if parsed else SourceTool.UNKNOWN
                game = (
                    get_or_create_game(session, parsed.game_token, games)[0]
                    if parsed and parsed.game_token else None
                )
                game_id = game.id if game else None
                capture_utc, time_source = _resolve_capture_time(path, user.tz)

                assert user.id is not None
                session.add(Clip(
                    owner_user_id=user.id,
                    game_id=game_id,
                    original_filename=path.name,
                    original_path=str(path.resolve()),
                    source_tool=tool,
                    capture_time_utc=capture_utc,
                    time_source=time_source,
                    status=ClipStatus.QUEUED,
                ))
                new += 1
        session.commit()
    return new
