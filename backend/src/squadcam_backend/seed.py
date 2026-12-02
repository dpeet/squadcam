"""Seed the roster (users, gamertags) and games. Idempotent — safe to run on every startup.

Players and per-game Slack channels come from `SQUADCAM_ROSTER` (config.py), not
hardcoded constants. Request identity is the tailnet login Caddy injects as
`X-Webauth-User` (auth.py), matched case-insensitively against `User.login`.
`resilio_folder` is the per-user subdir of `SQUADCAM_RESILIO_ROOT` that attributes
a dropped clip to its owner.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping

from sqlmodel import Session, select

from .config import get_settings
from .db import engine
from .ingest import game_key
from .models import Game, Gamertag, User

log = logging.getLogger("squadcam.seed")

_GAMES: list[dict] = [
    # aliases carry the literal filename game-token(s) NVIDIA/Xbox write.
    # Per-game Slack channel ids come from SQUADCAM_ROSTER's `game_channels`,
    # falling back to SQUADCAM_SLACK_CHANNEL when unset.
    {
        "name": "Battlefield 6",
        "aliases": ["Battlefield 6", "BF6"],
    },
    # The games below (C2, 2026-08-22 onward) come from filename tokens in the live
    # corpus. Where the token is clean, name = the token verbatim; where NVIDIA
    # mangles it, name is the display title and the NVIDIA spelling stays an alias.
    {"name": "Halo Campaign Evolved", "aliases": ["Halo Campaign Evolved"]},
    {"name": "PEAK", "aliases": ["PEAK"]},
    # NVIDIA writes a colon/apostrophe as a double space or drops it ("Clair
    # Obscur  Expedition 33", "Ghost of Tsushima  Directors Cut"). The name is the
    # display title; the NVIDIA spelling stays an alias so it's visible in the row,
    # though game_key already matches it. reconcile_games renames an existing row
    # in place, keeping its id.
    {
        "name": "Clair Obscur: Expedition 33",
        "aliases": ["Clair Obscur: Expedition 33", "Clair Obscur  Expedition 33"],
    },
    {
        "name": "Ghost of Tsushima Director's Cut",
        "aliases": ["Ghost of Tsushima Director's Cut", "Ghost of Tsushima  Directors Cut"],
    },
    # NVIDIA writes this title's token as "Chainedvehicles" (also "ChainedVehicles"),
    # which is neither its store name nor findable on SteamGridDB by name.
    # reconcile_games renames an existing row in place by the alias, so its clips
    # keep their game_id. To map another stray token, add it to `aliases`.
    {
        "name": "Chained Wheels",
        "aliases": ["Chained Wheels", "Chainedvehicles"],
        "steam_appid": 4243690,
    },
    {"name": "Baldur's Gate 3", "aliases": ["Baldur's Gate 3"]},
]


def reconcile_games(
    session: Session,
    game_channels: Mapping[str, str] | None = None,
) -> list[str]:
    """Upsert `_GAMES` into `session` and return one line per change made; the
    caller commits. Shared by seed() and backfill_games, so the startup seed and
    the backfill's plan can't disagree.

    A seeded game matches an existing row by exact name first, else by any
    name/alias game_key — so a row created under an alias (the legacy
    "Chainedvehicles") is renamed in place rather than duplicated beside the
    canonical name. On a match, aliases the row lacks are appended (the old name
    stays an alias, so its token still classifies), and `slack_channel` (from
    `game_channels`, defaulting to `get_settings().roster.game_channels`) /
    `steam_appid` are filled only when unset, never clobbering a hand edit.
    """
    if game_channels is None:
        roster = get_settings().roster
        channels: Mapping[str, str] = roster.game_channels if roster is not None else {}
    else:
        channels = game_channels

    changes: list[str] = []
    games = list(session.exec(select(Game)))
    for spec in _GAMES:
        name: str = spec["name"]
        aliases: list[str] = spec["aliases"]
        channel = channels.get(name)
        spec_keys = {game_key(name), *(game_key(a) for a in aliases)}
        row = next((g for g in games if g.name == name), None) or next(
            (g for g in games if spec_keys & {game_key(g.name), *(game_key(a) for a in g.aliases)}),
            None,
        )
        if row is None:
            row = Game(**spec, slack_channel=channel)
            session.add(row)
            games.append(row)
            changes.append(f"create game {name!r}")
            continue
        edits: list[str] = []
        if row.name != name:
            edits.append(f"rename {row.name!r} -> {name!r}")
            old_name = row.name
            row.name = name
            if game_key(old_name) not in {game_key(a) for a in row.aliases}:
                row.aliases = [*row.aliases, old_name]
        have = {game_key(a) for a in row.aliases}
        missing = [a for a in aliases if game_key(a) not in have]
        if missing:
            # A new list, not an in-place append: the JSON column only notices
            # reassignment.
            row.aliases = [*row.aliases, *missing]
            edits.append(f"add alias {', '.join(map(repr, missing))}")
        if row.slack_channel is None and channel:
            # Backfill the channel onto a game seeded before per-game routing
            # existed. Only when unset — never clobber a hand-edited channel.
            row.slack_channel = channel
            edits.append(f"set slack_channel {row.slack_channel}")
        if row.steam_appid is None and spec.get("steam_appid"):
            row.steam_appid = spec["steam_appid"]
            edits.append(f"set steam_appid {row.steam_appid}")
        if edits:
            session.add(row)
            changes.append(f"game {row.id}: {'; '.join(edits)}")
    for line in changes:
        log.info("seed: %s", line)
    return changes


def seed() -> None:
    roster = get_settings().roster
    with Session(engine) as session:
        if roster is None:
            log.warning("no SQUADCAM_ROSTER set: seeding games only")
            reconcile_games(session, game_channels={})
            session.commit()
            return

        for u in roster.users:
            exists = session.exec(
                select(User).where(User.gamertag == u.gamertag)
            ).first()
            if not exists:
                session.add(
                    User(
                        gamertag=u.gamertag,
                        real_name=u.real_name,
                        tz=u.tz,
                        resilio_folder=u.resilio_folder,
                        login=u.login,
                        slack_user_id=u.slack_user_id,
                    )
                )
            elif exists.slack_user_id is None and u.slack_user_id:
                # Backfill the Slack id onto a user seeded before the ids were
                # known. Only when unset — never clobber a hand-edited id.
                exists.slack_user_id = u.slack_user_id
                session.add(exists)
        reconcile_games(session, game_channels=roster.game_channels)
        # Flush so users added this run have ids before we resolve the FK below.
        session.flush()

        # Roster (R10). Idempotent on (user_id, platform, tag); the tag column is
        # NOCASE so `tag == …` folds case (no func.lower needed). A (platform, tag)
        # already owned by a DIFFERENT person is a conflict — log and skip rather
        # than create an ambiguous mapping or trip the unique constraint (C3).
        users_by_gamertag = {u.gamertag: u for u in session.exec(select(User))}
        for gt in roster.gamertags:
            owner = users_by_gamertag.get(gt.owner)
            if owner is None:
                log.warning("seed: gamertag %r has no seeded owner %r — skipping", gt.tag, gt.owner)
                continue
            existing = session.exec(
                select(Gamertag).where(
                    Gamertag.platform == gt.platform, Gamertag.tag == gt.tag
                )
            ).first()
            if existing is not None:
                if existing.user_id != owner.id:
                    log.warning(
                        "seed: %s/%s already maps to user %s, not %s — keeping existing",
                        gt.platform, gt.tag, existing.user_id, owner.id,
                    )
                continue
            assert owner.id is not None
            session.add(Gamertag(user_id=owner.id, platform=gt.platform, tag=gt.tag))
        session.commit()
