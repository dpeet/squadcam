"""Backfill (C6a): store `.title` on READY clips whose title is still NULL —
pre-existing rows the worker's READY-flip seeding (worker.py) never touched,
since that only runs for clips that flip to READY after tonight's deploy.

HARD GATE: refuses to run (raises, and `main()` exits nonzero) if ANY clip in
the table has a NULL `game_id` — not just READY ones. A NULL-game clip's title
falls back to the filename stem forever (export_slack.clip_title has no game
name to render), so backfilling titles before C2's game backfill has landed
would freeze those clips titleless. Run this only after the game
backfill's live apply verifies the NULL-game count is 0.

Run standalone against the live DB, server stopped, after that verification:

    uv run python -m squadcam_backend.backfill_titles
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass

from sqlmodel import Session, select

from .db import engine
from .export_slack import clip_title
from .models import Clip, ClipStatus, Game, User

log = logging.getLogger("squadcam.backfill_titles")


@dataclass(frozen=True)
class BackfillResult:
    titled: int


def backfill_titles(session: Session) -> BackfillResult:
    """Sets `.title` on every READY clip with a NULL title.

    Raises RuntimeError (the hard gate, see module docstring) if any clip —
    regardless of status — still has a NULL `game_id`.
    """
    blocker = session.exec(select(Clip).where(Clip.game_id.is_(None))).first()  # ty: ignore[missing-attribute]
    if blocker is not None:
        raise RuntimeError(
            "backfill_titles: refusing to run — at least one clip has a NULL "
            "game_id (run backfill_games and verify the count is 0 first)"
        )

    users = {u.id: u for u in session.exec(select(User)) if u.id is not None}
    games = {g.id: g for g in session.exec(select(Game)) if g.id is not None}

    clips = list(session.exec(
        select(Clip).where(Clip.status == ClipStatus.READY, Clip.title.is_(None))  # ty: ignore[missing-attribute]
    ))
    for clip in clips:
        owner = users.get(clip.owner_user_id)
        game = games.get(clip.game_id) if clip.game_id else None
        clip.title = clip_title(clip, game.name if game else None, owner.tz if owner else None)
        session.add(clip)
    session.commit()

    log.info("backfill_titles: titled %d clip(s)", len(clips))
    return BackfillResult(titled=len(clips))


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    with Session(engine) as session:
        try:
            result = backfill_titles(session)
        except RuntimeError as exc:
            print(exc)
            sys.exit(1)
    print(result)


if __name__ == "__main__":
    main()
