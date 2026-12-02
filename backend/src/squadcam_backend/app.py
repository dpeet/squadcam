"""FastAPI app (S4): feed + clip API, range-served media, and the built frontend.

Lifespan starts the in-process scanner + worker (S3) and creates/seeds the DB (S1).
Identity (R11) is the Caddy-injected `X-Webauth-User` header, resolved by the
`current_user` dependency (auth.py); public routes omit it.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import String, cast, or_
from sqlmodel import Session, select

from . import clip_edit, export_slack, public_embed
from .auth import current_user
from .auto_edit import edit_view, head_cut_s, served_duration_s
from .clip_delete import ClipDeleteError, delete_clip_core
from .config import Settings, get_settings
from .coop import (
    clear_unposted_group_copy,
    group_of,
    group_timeline_starts,
    moment_groups,
)
from .covers import get_or_fetch_cover, has_cached_cover
from .db import engine, init_db
from .errors import describe, summarize
from .export_slack import (
    BROS_TARGET,
    clip_title,
    display_title,
    is_posted,
    is_posted_stale,
    post_clip_to_channel,
    posted_clip_ids,
    send_to_bros,
    socket_mode_loop,
    stale_posted_clip_ids,
)
from .models import PUBLISHED, Clip, ClipStatus, Game, User, is_published, naive_utc
from .seed import seed
from .worker import scanner_loop, worker_loop

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
log = logging.getLogger("squadcam.app")

# repo/frontend/dist — app.py is repo/backend/src/squadcam_backend/app.py
FRONTEND_DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    seed()
    stop = asyncio.Event()
    tasks = [
        asyncio.create_task(scanner_loop(stop)),
        asyncio.create_task(worker_loop(stop)),
    ]
    # Slack Socket Mode listener — only when configured (else the module is inert
    # and the task would just no-op). Owner's button click posts to the channel.
    if get_settings().slack_configured:
        tasks.append(asyncio.create_task(socket_mode_loop(stop)))
        log.info("scanner + worker + Slack listener started")
    else:
        log.info("scanner + worker started (Slack export inert — tokens unset)")
    try:
        yield
    finally:
        stop.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        log.info("scanner + worker stopped")


app = FastAPI(title="Squadcam", lifespan=lifespan)
# The signed public embed (`/s/embed/...`, `/s/poster/...`) declares no `current_user`, because it is
# reached through Caddy's public `/s/*` with identity stripped; its signature is the
# gate. It also owns every other `/s/...` path as a bare 404, so none of them reaches
# the frontend mount below.
app.include_router(public_embed.router)


def _media_url(kind: str, clip_id: int | None, path: str | None) -> str | None:
    """`/api/clips/{id}/{kind}?v=<mtime>`, or None when the clip has no such file.

    The `?v=` version is there because a trim replaces `renditions/{id}.mp4` and a
    reanalysis re-cuts `thumbnails/{id}.jpg` at the same URL, and browsers would
    keep playing the cached bytes. The routes ignore the query param. A file that
    can't be stat'ed gets the bare URL (its GET 404s the same either way).
    """
    if not path:
        return None
    url = f"/api/clips/{clip_id}/{kind}"
    try:
        return f"{url}?v={int(Path(path).stat().st_mtime)}"
    except OSError as exc:
        log.debug("media url: can't stat %s for clip %s (%s)", kind, clip_id, exc)
        return url


def _clip_dict(
    clip: Clip,
    users: dict[int, User],
    games: dict[int, Game],
    posted: set[int],
    group: tuple[int, int] | None = None,
    stale: set[int] | None = None,
    bros_sent: set[int] | None = None,
    bros_stale: set[int] | None = None,
) -> dict:
    """`group` is `(group_id, group_size)` for a clip that's in a same-moment
    group (C8/R9). feed() computes this in memory over the page's already-
    fetched clips (coop.moment_groups); clip_detail/update_clip compute it via
    coop.group_of instead (a single fresh, unfiltered query — see that
    function's docstring for why feed's in-memory version isn't reused there).
    Omitted (None) means "ungrouped": group_id reads null, group_size reads 1,
    same as a real group of one would if such a thing existed.
    """
    user = users.get(clip.owner_user_id)
    game = games.get(clip.game_id) if clip.game_id else None
    game_name = game.name if game else None
    # SQLite drops tzinfo, so stamp the UTC marker the frontend needs to render
    # the capture-time in the viewer's zone (never a naive-local misread).
    when = None
    if clip.capture_time_utc:
        when = clip.capture_time_utc.replace(microsecond=0).isoformat() + "Z"
    # Stored title (C6a) wins; fall back to the computed one for a clip the
    # worker/backfill hasn't titled yet (should only be true mid-migration).
    title = clip.title or clip_title(clip, game_name, user.tz if user else None)
    return {
        "id": clip.id,
        "title": title,
        # Feed/detail heading. The stored title above is what edit, share,
        # download, and Slack keep.
        "display_title": display_title(
            title,
            clip,
            game_name,
            user.tz if user else None,
            game.aliases if game else None,
        ),
        "user": user.gamertag if user else "unknown",
        # Not shown — it's what the frontend's "User" filter chips send back as
        # /api/feed's `user` param (C6b); gamertag alone can't round-trip there.
        "user_id": clip.owner_user_id,
        "game": game_name,
        "capture_time_utc": when,
        # The served file's (an edited copy's when one is live); clips.duration_s
        # stays the source's for co-op grouping (auto_edit.served_duration_s).
        "duration_s": served_duration_s(clip),
        "status": clip.status,
        # Drives the UI's post button state (R6) — true once a channel export landed.
        "posted": clip.id in posted,
        # POSTED but edited since (clip-reanalyze): the clip can be posted again,
        # and the UI says "Post again" rather than reading as never posted.
        "posted_stale": clip.id in (stale or set()),
        # The shared-channel send button's state, tracked apart from `posted` (a send
        # there never counts as posted to the game channel).
        "bros_sent": clip.id in (bros_sent or set()),
        "bros_sent_stale": clip.id in (bros_stale or set()),
        "thumbnail_url": _media_url("thumbnail", clip.id, clip.thumbnail_path),
        "rendition_url": _media_url("rendition", clip.id, clip.web_rendition_path),
        # Authenticated capture-file download (often HEVC/HDR). Always advertised
        # — the GET 404s if Resilio later deleted the source.
        "original_url": f"/api/clips/{clip.id}/original",
        "original_filename": clip.original_filename,
        "caption": clip.caption,
        "tags": clip.tags or [],
        "ai_tags": clip.ai_tags or [],
        # Same-moment group (C8/R9) — drives the feed card's "N angles" badge.
        "group_id": group[0] if group else None,
        "group_size": group[1] if group else 1,
        # The auto editor's cut or proposal, in source time (auto-editor).
        "edit": edit_view(clip),
    }


def _lookups(session: Session) -> tuple[dict[int, User], dict[int, Game]]:
    users = {u.id: u for u in session.exec(select(User)) if u.id is not None}
    games = {g.id: g for g in session.exec(select(Game)) if g.id is not None}
    return users, games


def _timeline_offset_s(
    clip: Clip, starts: dict[int, datetime], anchor_start: datetime | None
) -> float:
    """Resolve one member's group-relative `sync_offset_s` (coop-synced-
    player): stored `MANUAL`/`AUDIO` wins outright; otherwise the filename-
    fallback start position relative to the group's anchor (earliest start),
    clamped >= 0. `starts`/`anchor_start` come from `coop.group_timeline_starts`
    over the FULL group (see `_clip_dict_with_group_and_coop`), not just this
    one clip, so every member — including the anchor itself, whose fallback
    naturally computes to 0 — resolves consistently on one shared timeline.

    The resolved offset is source time; an edited copy's tile starts `head_cut_s`
    later on the shared timeline, so the served value adds it (auto-editor).
    """
    head = head_cut_s(clip)
    if clip.sync_offset_source in ("MANUAL", "AUDIO") and clip.sync_offset_s is not None:
        return clip.sync_offset_s + head
    start = starts.get(clip.id) if clip.id is not None else None
    if start is None or anchor_start is None:
        return head
    return max(0.0, (start - anchor_start).total_seconds()) + head


def _coop_dict(
    other: Clip,
    clip: Clip,
    users: dict[int, User],
    games: dict[int, Game],
    sync_offset_s: float,
) -> dict:
    """One entry of clip_detail's `coop` list (C8/R9 rail). `offset_s` stays
    the legacy signed-seconds end-delta (`other.capture_time_utc -
    clip.capture_time_utc`, rail copy: `+n.ns` / `-n.ns`) — untouched, for
    back-compat. `sync_offset_s` is the coop-synced-player's group-relative
    timeline position (seconds >= 0, group anchor = 0); the caller resolves
    it (via `_timeline_offset_s`) because that needs the full group, not just
    this pair.
    """
    user = users.get(other.owner_user_id)
    game = games.get(other.game_id) if other.game_id else None
    game_name = game.name if game else None
    title = other.title or clip_title(other, game_name, user.tz if user else None)
    if other.capture_time_utc is None or clip.capture_time_utc is None:
        raise HTTPException(500, "co-op clip has no capture time")
    offset_s = (other.capture_time_utc - clip.capture_time_utc).total_seconds()
    return {
        "id": other.id,
        "title": title,
        "display_title": display_title(
            title,
            other,
            game_name,
            user.tz if user else None,
            game.aliases if game else None,
        ),
        "user": user.gamertag if user else "unknown",
        "offset_s": offset_s,
        "duration_s": served_duration_s(other),
        "rendition_url": _media_url("rendition", other.id, other.web_rendition_path),
        "sync_offset_s": sync_offset_s,
        "thumbnail_url": _media_url("thumbnail", other.id, other.thumbnail_path),
    }


def _clip_dict_with_group_and_coop(
    session: Session,
    clip: Clip,
    users: dict[int, User],
    games: dict[int, Game],
    posted: set[int],
    stale: set[int] | None = None,
) -> dict:
    """clip_detail/update_clip's response: `_clip_dict` plus this clip's own
    group_id/group_size *and* its coop rail — one `coop.group_of` query
    answers both (rather than a separate group-tuple query plus
    same_moment_clips' own group_of call), since both are just different
    slices of the same transitive group.
    """
    found = group_of(session, clip, published_only=True)
    group = (found[0], len(found[1])) if found else None
    assert clip.id is not None
    bros_sent = {clip.id} if is_posted(session, clip.id, BROS_TARGET) else set()
    bros_stale = {clip.id} if is_posted_stale(session, clip, BROS_TARGET) else set()
    result = _clip_dict(clip, users, games, posted, group, stale, bros_sent, bros_stale)
    # sync_offset_s (coop-synced-player) needs the FULL group (this clip
    # included) to find the shared anchor — a group of 1 (found is None)
    # still resolves via _timeline_offset_s to 0 (its own trivial anchor).
    members = found[1] if found else [clip]
    starts = group_timeline_starts(members)
    anchor_start = min(starts.values()) if starts else None
    result["sync_offset_s"] = _timeline_offset_s(clip, starts, anchor_start)
    others = [m for m in members if m.id != clip.id] if found else []
    result["coop"] = [
        _coop_dict(o, clip, users, games, _timeline_offset_s(o, starts, anchor_start))
        for o in others
    ]
    return result


_LIKE_ESCAPE = "\\"


def _escape_like(text: str) -> str:
    """Escape LIKE metacharacters in user-supplied search text (peer review
    finding, C6a) — a literal `%` or `_` in `q` must match itself, not act as a
    wildcard. The escape char itself must be escaped first, or a `q` containing
    a literal backslash would corrupt the pattern it introduces.
    """
    return (
        text.replace(_LIKE_ESCAPE, _LIKE_ESCAPE * 2)
        .replace("%", f"{_LIKE_ESCAPE}%")
        .replace("_", f"{_LIKE_ESCAPE}_")
    )


@app.get("/api/me")
def me(
    user: User = Depends(current_user), settings: Settings = Depends(get_settings)
) -> dict:
    """The authenticated user (R11), resolved from the Caddy identity header, plus
    `bros_enabled` (whether the clip page offers the shared-channel send button) and
    `bros_label` (its display name)."""
    return {
        "gamertag": user.gamertag,
        "real_name": user.real_name,
        "tz": user.tz,
        "login": user.login,
        "bros_enabled": bool(settings.slack_configured and settings.slack_bros_channel),
        "bros_label": settings.slack_bros_label,
    }


@app.get("/api/feed")
def feed(
    q: str | None = None,
    game: int | None = None,
    user: int | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> list[dict]:
    """Published clips, reverse-chronological by capture-time.

    All params optional and additive (AND'd together); omitting all of them
    reproduces today's feed exactly — same query, same order (C6a). `q` is a
    plain case-insensitive LIKE across stored title, caption, the tags JSON
    text, the clip's game name, and original_filename — homelab scale, no FTS.

    `date_to` is an EXCLUSIVE upper bound (`<`, not `<=`) — peer review finding:
    the frontend's date-range picker sends the *next* local midnight as
    `date_to` (so a whole selected day is covered without a same-day boundary
    clip getting cut at its literal midnight), and an inclusive `<=` would
    double-count that boundary instant. `date_from` stays inclusive (`>=`) —
    it's already the start of the picked day, nothing to exclude.
    """
    with Session(engine) as session:
        users, games = _lookups(session)
        stmt = select(Clip).where(PUBLISHED)
        if game is not None:
            stmt = stmt.where(Clip.game_id == game)
        if user is not None:
            stmt = stmt.where(Clip.owner_user_id == user)
        # naive_utc, because capture_time_utc reads back naive (C6a): a tz-aware
        # `...-07:00` bound compared directly would silently mis-bound by the offset.
        if date_from is not None:
            stmt = stmt.where(Clip.capture_time_utc >= naive_utc(date_from))  # ty: ignore[unsupported-operator]
        if date_to is not None:
            stmt = stmt.where(Clip.capture_time_utc < naive_utc(date_to))  # ty: ignore[unsupported-operator]
        if q:
            like = f"%{_escape_like(q)}%"
            stmt = stmt.outerjoin(Game, Clip.game_id == Game.id).where(  # ty: ignore[invalid-argument-type]
                or_(
                    Clip.title.like(like, escape=_LIKE_ESCAPE),  # ty: ignore[missing-attribute]
                    Clip.caption.like(like, escape=_LIKE_ESCAPE),  # ty: ignore[missing-attribute]
                    # cast()ing the JSON tags column to text and LIKE-ing it can
                    # false-positive on the JSON punctuation itself (e.g. a `q`
                    # that happens to match `", "` between two unrelated tags,
                    # or a tag substring that only appears once bracket/quote
                    # chars are counted) — accepted at homelab scale (C6a plan).
                    cast(Clip.tags, String).like(like, escape=_LIKE_ESCAPE),
                    Game.name.like(like, escape=_LIKE_ESCAPE),  # ty: ignore[missing-attribute]
                    Clip.original_filename.like(like, escape=_LIKE_ESCAPE),  # ty: ignore[missing-attribute]
                )
            )
        stmt = stmt.order_by(Clip.capture_time_utc.desc(), Clip.id.desc())  # ty: ignore[missing-attribute]
        clips = session.exec(stmt).all()
        posted = posted_clip_ids(session)
        stale = stale_posted_clip_ids(session)
        bros_sent = posted_clip_ids(session, BROS_TARGET)
        bros_stale = stale_posted_clip_ids(session, BROS_TARGET)
        # Groups computed once over this page's already-fetched clips (C8) —
        # no per-clip query; homelab-scale feed sizes make this cheap even as
        # an O(n^2) per-game comparison (coop.moment_groups).
        groups = moment_groups(list(clips))
        group_of_clip: dict[int, tuple[int, int]] = {
            member.id: (group_id, len(members))
            for group_id, members in groups.items()
            for member in members
            if member.id is not None
        }
        return [
            _clip_dict(
                c, users, games, posted, group_of_clip.get(c.id), stale, bros_sent, bros_stale
            )
            for c in clips
        ]


@app.get("/api/clips/{clip_id}")
def clip_detail(clip_id: int) -> dict:
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        # Unpublished reads as missing, the owner included (D1, Q2).
        if not clip or not is_published(clip):
            raise HTTPException(404, "clip not found")
        users, games = _lookups(session)
        posted = {clip_id} if is_posted(session, clip_id) else set()
        stale = {clip_id} if is_posted_stale(session, clip) else set()
        return _clip_dict_with_group_and_coop(session, clip, users, games, posted, stale)


class ClipUpdate(BaseModel):
    """PATCH /api/clips/{id} body (C6a). Every field optional — only fields the
    caller actually sends are applied (`exclude_unset`, not a None check), so a
    request that omits `tags` leaves it alone rather than clearing it. `tags`
    typed as `list[str] | None` so pydantic itself 422s a non-list/non-str
    payload; `ai_tags` is deliberately absent — this model can never write it.
    """

    title: str | None = None
    caption: str | None = None
    tags: list[str] | None = None
    # coop-synced-player manual nudge (Phase 3) — presence (not nullness) is
    # the signal: a request that includes this key sets it (and stamps
    # source=MANUAL/at=now in update_clip), one that omits it leaves the
    # stored offset alone entirely (same exclude_unset convention as tags).
    sync_offset_s: float | None = None


@app.patch("/api/clips/{clip_id}")
def update_clip(
    clip_id: int,
    body: ClipUpdate,
    background_tasks: BackgroundTasks,
    user: User = Depends(current_user),
) -> dict:
    """Edit a clip's title/caption/tags (C6a). Auth-gated like export_clip — any
    authenticated clan member may edit any clip (direction default; no
    per-owner restriction). Never touches ai_tags (detection-owned, P3).

    `sync_offset_s` (coop-synced-player Phase 3) is handled separately from
    the generic setattr loop below: sending it also stamps
    `sync_offset_source="MANUAL"` and `sync_offset_at=now` — a manual nudge
    wins over any stored/future AUDIO value forever (coop.py's
    `_apply_audio_sync_offsets` skips MANUAL members outright).

    A title/caption edit re-renders the owner's Slack DM card after the response
    (`export_slack.refresh_dm_card`), and on a co-op member whose group has no
    posted member it clears the group's cached copy: the worker synthesizes group
    copy before any post and `_group_copy` returns cached copy as-is, so the edit
    would otherwise never reach the group's channel post. Post-time synthesis then
    rewrites it from the stored titles. Once a member is posted the group copy
    stays, matching the post already in the channel.
    """
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None or not is_published(clip):
            raise HTTPException(404, "clip not found")
        updates = body.model_dump(exclude_unset=True)
        if "sync_offset_s" in updates:
            # The client sends the served (copy-time) offset; store source time so
            # a PATCH of the served value round-trips unchanged (auto-editor).
            offset = updates.pop("sync_offset_s")
            clip.sync_offset_s = offset - head_cut_s(clip) if offset is not None else None
            clip.sync_offset_source = "MANUAL"
            clip.sync_offset_at = datetime.now(UTC)
        for field, value in updates.items():
            setattr(clip, field, value)
        copy_edited = "title" in updates or "caption" in updates
        if copy_edited and clip.coop_group_id is not None:
            clear_unposted_group_copy(session, clip.coop_group_id)
        session.add(clip)
        session.commit()
        session.refresh(clip)
        users, games = _lookups(session)
        posted = {clip_id} if is_posted(session, clip_id) else set()
        stale = {clip_id} if is_posted_stale(session, clip) else set()
        # group_id/group_size + coop must both be present post-edit (peer
        # review: applyClipUpdate/App.tsx replaces the whole clip wholesale,
        # so an update response missing either would wipe the feed's angles
        # badge or blank the standalone page's rail after a save).
        result = _clip_dict_with_group_and_coop(session, clip, users, games, posted, stale)
    if copy_edited:
        background_tasks.add_task(export_slack.refresh_dm_card, clip_id)
    log.info("clip %s edited by %s", clip_id, user.gamertag)
    return result


@app.delete("/api/clips/{clip_id}", status_code=204)
def delete_clip(
    clip_id: int,
    original_filename: str,
    user: User = Depends(current_user),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Hard-delete a clip: source capture first, then the DB row, then the media.

    `original_filename` is a REQUIRED query param and must match the row's, because
    SQLite reuses rowids here (no AUTOINCREMENT — id 277 was observed reused): a tab
    left open on an already-deleted id would otherwise delete whatever clip inherited
    that id. A mismatch is 409 "clip changed, refresh".

    The source goes first and a failure there aborts the whole delete, because a
    row deleted while the source survives is re-ingested by `scan_once` within
    SQUADCAM_SCAN_INTERVAL (dedupe is owner + original_filename) — a row-only delete
    silently undoes itself in seconds. Unlinking under a Resilio-synced folder
    is the one sanctioned write there (AGENTS.md): the deletion propagates to
    the capture PC, which is the point of "delete" here. Containment is the
    clip owner's own drop folder — not the whole data root, which also holds the
    live DB and the media store — and a symlinked source is refused outright,
    because `resolve()` validates the target while `unlink()` removes the link.

    The commit lands BEFORE the media cleanup, so a media failure can never strand
    a live row whose source is already gone (that row would show a card with a 404
    thumbnail and, worse, is the state the user is told did not happen). The
    residual is the mirror case: a commit failure after the source unlink leaves a
    row whose source is gone, and a retry cleans it up — step 2 tolerates a missing
    source (FileNotFoundError).

    Auth-gated like update_clip/export_clip — any authenticated clan member may
    delete any clip (no per-owner restriction).

    Accepted residual: the 409 gate covers QUEUED/PROCESSING and a READY clip not
    yet published, so only a delete between worker._publish's commit and the DM can
    insert one orphan `exports` row after the delete has run (dm_owner re-reads
    nothing before its INSERT). Nothing cascades off it; accepted at homelab scale.
    """
    # The real work (source unlink under the containment guard, coop detach, DB
    # delete, media cleanup) lives in delete_clip_core so the Slack DM Delete
    # button reuses the exact same safety. require_owner_slack_user_id=None keeps
    # the route's "any authenticated clan member may delete" behavior.
    try:
        freed = delete_clip_core(
            clip_id, original_filename, settings=settings, require_owner_slack_user_id=None
        )
    except ClipDeleteError as e:
        # Re-raise as HTTP, preserving every status AND detail the frontend reads
        # (body.detail, api.ts deleteClip).
        raise HTTPException(e.status, e.detail) from e
    log.info(
        "deleted clip %s (%s) freed %d bytes for %s",
        clip_id, original_filename, freed, user.gamertag,
    )
    return Response(status_code=204)


@app.post("/api/clips/{clip_id}/export")
def export_clip(
    clip_id: int,
    user: User = Depends(current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Manually post a clip to its Slack channel (R6 — the UI-button half).

    Identity-gated because it's mutating and fans out to a channel; the media GETs
    stay open. The clip is validated before the Slack config check so a bad id
    reports 404 rather than a misleading 503. `posted_ids` lists every clip the
    export marked Posted (the click target alone, or every co-op sibling) so the
    UI can flip siblings without a refresh.
    """
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise HTTPException(404, "clip not found")
        if not is_published(clip):
            # An unpublished READY clip is still being analyzed (D1).
            status = "analyzing" if clip.status == ClipStatus.READY else clip.status
            raise HTTPException(409, f"clip is not exportable (status: {status})")
        # clip-reanalyze: an edit on this clip or any live co-op partner holds the
        # post (a group post uploads every unposted member).
        blocker = clip_edit.group_blocking_request(session, clip, settings)
        if blocker is not None:
            raise HTTPException(409, clip_edit.blocking_detail(blocker))
        if is_posted(session, clip_id):
            # Still return the full group so the UI can mark siblings Posted.
            from .coop import group_of

            found = group_of(session, clip, published_only=True)
            posted_ids = [m.id for m in found[1]] if found else [clip_id]
            return {"ok": True, "status": "already_posted", "posted_ids": posted_ids}
    if not settings.slack_configured:
        raise HTTPException(503, "Slack export is not configured")

    posted_ids = post_clip_to_channel(clip_id, settings=settings)
    # The DM cards now say "Posted to …" (refresh_dm_card never raises).
    for posted_id in posted_ids:
        export_slack.refresh_dm_card(posted_id, settings=settings)
    if not posted_ids:
        # post_clip_to_channel re-checks the edit guard; a request queued since the
        # check above means nothing was posted, which must not read as Posted.
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            blocker = (
                clip_edit.group_blocking_request(session, clip, settings) if clip is not None else None
            )
            if blocker is not None:
                raise HTTPException(409, clip_edit.blocking_detail(blocker))
    log.info("clip %s manually exported by %s (posted_ids=%s)", clip_id, user.gamertag, posted_ids)
    return {"ok": True, "status": "posted", "posted_ids": posted_ids or [clip_id]}


# send_to_bros outcome → HTTP status for the web route. `failed` is 502 because
# Slack, not the request, is what went wrong; sent/partial/already_sent are 200.
_BROS_HTTP_ERRORS = {"not_found": 404, "blocked": 409, "unconfigured": 503, "failed": 502}


@app.post("/api/clips/{clip_id}/export-bros")
def export_clip_bros(
    clip_id: int,
    user: User = Depends(current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Send a clip — every co-op angle — to the shared channel (the clip page's button).

    Open to any signed-in clan member, like Post (docs/complete/shared-channel-send-button-2026-10.md, D5). The
    shared core is `export_slack.send_to_bros`, the DM button's too, so both
    surfaces report the same outcomes; a Slack exception becomes a 502 carrying its
    summary rather than a bare 500.
    """
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise HTTPException(404, "clip not found")
        if not is_published(clip):
            # An unpublished READY clip is still being analyzed (D1).
            status = "analyzing" if clip.status == ClipStatus.READY else clip.status
            raise HTTPException(409, f"clip is not exportable (status: {status})")
    label = settings.slack_bros_label
    try:
        result = send_to_bros(clip_id, settings=settings)
    except Exception as exc:
        log.exception("clip %s: %s send failed", clip_id, label)
        raise HTTPException(502, f"Couldn't send to {label}: {summarize(describe(exc))}") from exc
    log.info(
        "clip %s sent to %s by %s: %s %s",
        clip_id, label, user.gamertag, result.status, result.sent_ids,
    )
    if result.status in _BROS_HTTP_ERRORS:
        raise HTTPException(_BROS_HTTP_ERRORS[result.status], result.message)
    return {
        "ok": True,
        "status": result.status,
        "message": result.message,
        "sent_ids": result.sent_ids,
        "failed": [{"clip_id": cid, "reason": why} for cid, why in result.failed.items()],
    }


class EditRequestCreate(BaseModel):
    """POST /api/clips/{id}/edit-requests body (clip-reanalyze). `original_filename`
    is the rowid-reuse guard, as on delete; an empty note is the plain re-run."""

    note: str = ""
    original_filename: str


def _edit_http_error(e: clip_edit.EditError) -> HTTPException:
    return HTTPException(e.status, e.detail)


@app.post("/api/clips/{clip_id}/edit-requests", status_code=202)
def create_edit_request(
    clip_id: int,
    body: EditRequestCreate,
    user: User = Depends(current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Queue the owner's note, a reanalysis or trim (clip-reanalyze). Any clan member,
    matching PATCH. 202: the worker runs it; poll `.../latest` for the outcome."""
    try:
        req = clip_edit.create_request(
            clip_id, body.original_filename, body.note,
            source="web", requested_by_user_id=user.id, settings=settings,
        )
    except clip_edit.EditError as e:
        raise _edit_http_error(e) from e
    log.info("clip %s edit request %s queued by %s", clip_id, req["id"], user.gamertag)
    return req


class UndoTrimCreate(BaseModel):
    """POST /api/clips/{id}/edit-requests/undo-trim body: the rowid-reuse guard."""

    original_filename: str


@app.post("/api/clips/{clip_id}/edit-requests/undo-trim", status_code=202)
def create_undo_trim_request(
    clip_id: int,
    body: UndoTrimCreate,
    user: User = Depends(current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Queue an Undo of the clip's latest trim: the same auth and 409s as a note,
    plus 409 when no trim is on offer to undo."""
    try:
        req = clip_edit.create_undo_request(
            clip_id, body.original_filename,
            source="web", requested_by_user_id=user.id, settings=settings,
        )
    except clip_edit.EditError as e:
        raise _edit_http_error(e) from e
    log.info("clip %s trim undo %s queued by %s", clip_id, req["id"], user.gamertag)
    return req


class AutoEditAction(BaseModel):
    """POST /api/clips/{id}/auto-edit body (auto-editor): apply the pending story
    proposal, undo the live edited copy, or keep the clip whole (reject the
    proposal). `original_filename` is the rowid-reuse guard, as on delete."""

    action: Literal["apply", "undo", "keep"]
    original_filename: str


@app.post("/api/clips/{clip_id}/auto-edit", status_code=202)
def auto_edit_action(
    clip_id: int,
    body: AutoEditAction,
    background_tasks: BackgroundTasks,
    user: User = Depends(current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    """The auto editor's three buttons. Any clan member, like a note and undo-trim
    (the Slack buttons are owner-only because the DM card is the owner's). "apply"
    and "undo" queue a request and return it (poll `.../edit-requests/latest`);
    "keep" records `decision: "rejected"` with no request row and returns
    `{"edit": ...}`, the clip's new `edit` view, and re-renders the owner's DM card
    so it drops the proposal (the runner refreshes it for the other two)."""
    try:
        if body.action == "keep":
            edit = clip_edit.keep_whole(clip_id, body.original_filename, source="web",
                                        decided_by_user_id=user.id)
            background_tasks.add_task(export_slack.refresh_dm_card, clip_id)
            log.info("clip %s story cut kept whole by %s", clip_id, user.gamertag)
            return {"edit": edit}
        kind = (clip_edit.AUTO_EDIT_KIND if body.action == "apply"
                else clip_edit.UNDO_AUTO_EDIT_KIND)
        req = clip_edit.create_auto_edit_request(
            clip_id, body.original_filename, kind=kind,
            source="web", requested_by_user_id=user.id, settings=settings,
        )
    except clip_edit.EditError as e:
        raise _edit_http_error(e) from e
    log.info("clip %s auto edit %s %s queued by %s", clip_id, body.action, req["id"],
             user.gamertag)
    return req


@app.get("/api/clips/{clip_id}/edit-requests/latest")
def latest_edit_request(
    clip_id: int,
    user: User = Depends(current_user),
    settings: Settings = Depends(get_settings),
) -> dict | None:
    """The clip's newest edit request, or null. Logged at DEBUG, not INFO, because
    the web box polls it every few seconds while a request runs."""
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None or not is_published(clip):  # D1, like the other reads
            raise HTTPException(404, "clip not found")
    req = clip_edit.latest_request(clip_id, settings)
    log.debug("clip %s latest edit request read by %s", clip_id, user.gamertag)
    return req


@app.post("/api/clips/{clip_id}/edit-requests/{request_id}/retry")
def retry_edit_request(
    clip_id: int,
    request_id: int,
    user: User = Depends(current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Re-queue a FAILED request, keeping what already landed."""
    try:
        req = clip_edit.retry_request(clip_id, request_id, settings=settings)
    except clip_edit.EditError as e:
        raise _edit_http_error(e) from e
    log.info("clip %s edit request %s retried by %s", clip_id, request_id, user.gamertag)
    return req


@app.get("/api/clips/{clip_id}/rendition")
def clip_rendition(clip_id: int) -> FileResponse:
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if not clip or not is_published(clip) or not clip.web_rendition_path:
            raise HTTPException(404, "rendition not available")
        path = Path(clip.web_rendition_path)
    if not path.is_file():
        raise HTTPException(404, "rendition file missing")
    # FileResponse honors the Range header (206 partial content) for video seeking.
    return FileResponse(path, media_type="video/mp4")


_VIDEO_TYPES = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
}


def _video_media_type(path: Path) -> str:
    return _VIDEO_TYPES.get(path.suffix.lower(), "application/octet-stream")


@app.get("/api/clips/{clip_id}/original")
def clip_original(clip_id: int, _user: User = Depends(current_user)) -> FileResponse:
    """Authenticated download of the capture file (often HEVC/HDR).

    Gated because this is not the public-safe 720p H.264 rendition — R12 and
    the 50↑ both assume we don't stream originals off the server. Playback media
    (rendition + thumbnail) stays unauthenticated by contrast.
    """
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if not clip or not is_published(clip) or not clip.original_path:
            raise HTTPException(404, "original not available")
        path = Path(clip.original_path)
        filename = clip.original_filename
    if not path.is_file():
        raise HTTPException(404, "original file missing")
    return FileResponse(path, media_type=_video_media_type(path), filename=filename)


@app.get("/api/clips/{clip_id}/thumbnail")
def clip_thumbnail(clip_id: int) -> FileResponse:
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if not clip or not is_published(clip) or not clip.thumbnail_path:
            raise HTTPException(404, "thumbnail not available")
        path = Path(clip.thumbnail_path)
    if not path.is_file():
        raise HTTPException(404, "thumbnail file missing")
    return FileResponse(path, media_type="image/jpeg")


@app.get("/api/games")
def games_list(settings: Settings = Depends(get_settings)) -> list[dict]:
    """Every known game, for the filter bar's game chips (C6b). `cover: bool` is
    a cache-presence hint only — false doesn't mean "no cover exists", just that
    nobody has loaded `/api/games/{id}/cover` for it yet (the chip's <img> GET
    is what actually triggers the fetch-and-cache).
    """
    with Session(engine) as session:
        games = session.exec(select(Game)).all()
        return [
            {"id": g.id, "name": g.name, "cover": has_cached_cover(g.id, settings)}
            for g in games
            if g.id is not None
        ]


@app.get("/api/games/{game_id}/cover")
def game_cover(
    game_id: int, settings: Settings = Depends(get_settings)
) -> FileResponse:
    """Grid cover art for a game (C6b) — fetch-once-cache from SteamGridDB.

    404 (never 500) whenever a cover isn't available: unset key, no SteamGridDB
    match, or a fetch error — covers.get_or_fetch_cover logs the reason at WARN.
    The frontend falls back to a generated tile on any non-2xx.
    """
    with Session(engine) as session:
        game = session.get(Game, game_id)
        if game is None:
            raise HTTPException(404, "game not found")
        game_name, steam_appid = game.name, game.steam_appid
    path = get_or_fetch_cover(game_id, game_name, settings, steam_appid)
    if path is None:
        raise HTTPException(404, "cover not available")
    return FileResponse(path, media_type="image/png")


@app.get("/clip/{clip_id:int}")
def clip_page(clip_id: int) -> FileResponse:
    """Standalone clip detail page (C7) — same SPA shell as the feed, served
    under its own path so a direct load (browser refresh, a bookmark, a
    typed URL) renders App.tsx's standalone view instead of the feed. The
    frontend does its own client-side routing off `window.location.pathname`
    (no server-side router); this route's only job is making sure `/clip/{id}`
    resolves to `index.html` rather than falling through to the StaticFiles
    mount, which 404s any path that isn't a real file (html=True serves
    index.html only for directory URLs — there is no SPA fallback).

    Registered before the mount, like the /api routes, and deliberately not a
    `/{path:path}` catch-all — that would shadow the mount from one side or
    the other depending on registration order, for every static asset path.

    The `:int` convertor (peer review hardening) means a non-numeric segment
    (`/clip/abc`) simply doesn't match this route at all — Starlette moves on
    to the next one (the mount, which 404s any path that isn't a real
    file) instead of this route accepting it and pydantic bouncing it with
    a raw 422. The frontend treats a non-positive/unparseable id the same way
    either way, since it never gets a numeric id to work with.

    404 (same message as _no_frontend's) when dist is missing — e.g. tests,
    or a checkout that hasn't run `npm run build` yet; unlike _no_frontend
    this route reports it as an actual 404 rather than 200, since a missing
    build genuinely means "nothing here" for this path.
    """
    if not FRONTEND_DIST.is_dir():
        raise HTTPException(
            404, "frontend not built — run `npm run build` in frontend/"
        )
    return FileResponse(FRONTEND_DIST / "index.html")


# Serve the built frontend last, so /api/* wins. html=True serves index.html for `/`
# (directory URLs only — unmatched paths 404, which is why /clip/{id} has its own route).
if FRONTEND_DIST.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
else:

    @app.get("/")
    def _no_frontend() -> dict:
        return {"detail": "frontend not built — run `npm run build` in frontend/"}
