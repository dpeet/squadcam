"""In-process async worker + scanner (S3).

No Redis/Celery — the pipeline is DB status transitions driven by an asyncio task
(ARCHITECTURE.md). The scanner periodically ingests; the worker walks
`queued -> processing -> ready`. ffmpeg is blocking, so process runs in a thread.

After READY the analysis stages run inline (`_hud`, `_detect` = detect_clip then co-op
copy synthesis, `_auto_edit`), then `_publish` sets `published_at` and `_export` DMs the
owner (dm_owner). Nothing is shown on the web or sent to Slack before `_publish` (D1,
auto-editor Phase 8); each stage is inert unless configured, so with every flag off a
clip publishes right after READY.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from pathlib import Path

from sqlalchemy import and_, exists, or_
from sqlmodel import Session, select

from . import clip_edit
from .config import get_settings
from .db import engine
from .errors import redact
from .ingest import scan_once
from .models import (
    PUBLISHED,
    Clip,
    ClipEditRequest,
    ClipStatus,
    Export,
    Game,
    User,
    utcnow,
)
from .process import process_clip

log = logging.getLogger("squadcam.worker")


def _claim_one_queued(session: Session) -> Clip | None:
    """Move one queued clip to processing and return it (None when none are queued).

    SELECT-then-UPDATE, so NOT atomic: two claimers could hand out the same clip.
    Safe as written because the single in-process `worker_loop` task is the only
    caller (ARCHITECTURE.md — no Redis/Celery). A second worker would need a
    conditional UPDATE ... WHERE status='queued' and a rowcount check instead.
    """
    clip = session.exec(
        select(Clip).where(Clip.status == ClipStatus.QUEUED).order_by(Clip.id)  # ty: ignore[invalid-argument-type]
    ).first()
    if clip is None:
        return None
    clip.status = ClipStatus.PROCESSING
    clip.error = None
    session.add(clip)
    session.commit()
    session.refresh(clip)
    return clip


def _process_one() -> bool:
    """Process one queued clip if any. Returns True if it did work."""
    with Session(engine) as session:
        clip = _claim_one_queued(session)
        if clip is None:
            return False
        assert clip.id is not None
        clip_id = clip.id
        src = Path(clip.original_path)

    try:
        result = process_clip(src, clip_id)
    except Exception as exc:
        log.exception("processing failed for clip %s", clip_id)
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            if clip is None:
                return True
            clip.status = ClipStatus.FAILED
            # process.py folds ffmpeg's stderr tail into the message; the type name
            # stands in when there is no message (a bare `TimeoutError()`).
            clip.error = redact(str(exc) or type(exc).__name__, 1000)
            session.add(clip)
            session.commit()
        return True

    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            return True
        clip.web_rendition_path = str(result.rendition_path)
        clip.thumbnail_path = str(result.thumbnail_path)
        clip.duration_s = result.duration_s
        clip.audio_mix_json = result.audio_mix
        clip.process_json = result.process
        clip.status = ClipStatus.READY
        if clip.title is None:
            # Seed the title here, not read-time, so a clip is never titleless
            # (C6a). Imported locally, same as _export's dm_owner import below —
            # no actual cycle today (export_slack doesn't import worker), but
            # keeping export_slack's imports out of worker's top level matches
            # the module's existing lazy-import convention for that dependency.
            from .export_slack import clip_title

            owner = session.get(User, clip.owner_user_id)
            game = session.get(Game, clip.game_id) if clip.game_id else None
            clip.title = clip_title(clip, game.name if game else None, owner.tz if owner else None)
        session.add(clip)
        session.commit()

    held = False
    try:
        # Inside the try, so a raise here still publishes in the finally like any stage.
        _link_coop(clip_id)
        _hud(clip_id)  # HUD timeline seam (inert unless hud_enabled and a registry game)
        _detect(clip_id)  # detection seam (inert unless dgx_configured)
        held = _held_for_retry(clip_id)
        if not held:
            _auto_edit(clip_id)  # auto editor seam (inert unless enabled; never raises)
    finally:
        # In a finally, because the clip is published even when a stage blows up:
        # every stage is non-fatal, and an unpublished clip is invisible to everyone.
        if not held:
            _publish(clip_id)  # then the Slack DM seam (inert unless slack_dm_on_ready)
    log.info("clip %s ready%s", clip_id, " (held for its detection retry)" if held else "")
    return True


def _link_coop(clip_id: int) -> None:
    """Persist co-op membership as soon as a same-moment partner is READY (before
    detect — synth runs after every member is detection-attempted)."""
    from .coop import link_coop_group

    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            return
        link_coop_group(session, clip)
        session.commit()


def _dmed(session: Session, clip_id: int) -> bool:
    """Whether the clip already has a DM/Post (`target='slack'`) export row."""
    return session.exec(
        select(Export.id).where(Export.clip_id == clip_id, Export.target == "slack")
    ).first() is not None


def _held_for_retry(clip_id: int) -> bool:
    """Q1 hold (Devon, 2026-10-15): when the inline detection degraded and armed its
    first retry (+5 min, detect._RETRY_BACKOFF), the clip stays unpublished until that
    attempt, so the owner's first look carries a verdict and its cut.
    _finish_unpublished picks it up once due and publishes on whatever that attempt
    yields; the +1 h retry, if any, runs on the published clip."""
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        return (
            clip is not None
            and clip.detection_next_retry_at is not None
            and clip.detection_retry_count == 1
        )


def _publish(clip_id: int) -> None:
    """Publish gate (D1): commit `published_at`, then send the DM. Commit first, so a
    clip is DMed at most once: a crash between the two loses one DM (the policy dm_owner
    already has between its Slack send and its export row), while the reverse order
    would DM a clip the web still hides and DM it again after the restart. A clip that
    is already published or no longer READY is left alone, and one that already has a
    DM row is published without a second DM (code from before the gate, or a roll
    forward after a rollback, DMs without writing `published_at`)."""
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None or clip.status != ClipStatus.READY or clip.published_at is not None:
            return
        clip.published_at = utcnow()
        session.add(clip)
        session.commit()
        dmed = _dmed(session, clip_id)
    log.info("clip %s published%s", clip_id, " (already DMed)" if dmed else "")
    if not dmed:
        _export(clip_id)


def _hud(clip_id: int, *, only_if_missing: bool = False) -> None:
    """HUD timeline seam (hud-event-timeline): read the rendition's HUD into
    `hud_events_json` before _detect, whose prompt gets it as facts. Inert unless
    hud_enabled and the clip's game has a registry entry; read_clip_hud never raises
    and records its own failures, so detection proceeds without facts either way.
    The reconcile passes `only_if_missing`, because a retry reuses the stored record."""
    settings = get_settings()
    if not settings.hud_enabled:
        return
    from .hud.timeline import read_clip_hud

    try:
        read_clip_hud(clip_id, settings, only_if_missing=only_if_missing)
    except Exception:
        log.exception("HUD read failed for clip %s (non-fatal)", clip_id)


def _detect(clip_id: int) -> None:
    """Detection seam (R5/D10): VLM highlight scoring. Runs inline after READY,
    before _export, so the verdict is ready for the DM (3.2). detect_clip is INERT
    unless configured and is non-fatal on its own, so a bare call is safe; the
    extra guard here matches _export's belt-and-suspenders shape. After detect,
    maybe_synthesize_coop_copy fills group title/caption when every member has
    been detection-attempted."""
    settings = get_settings()
    if not settings.dgx_configured:
        return
    from .coop import maybe_synthesize_coop_copy
    from .detect import detect_clip

    try:
        detect_clip(clip_id, settings=settings)
    except Exception:
        log.exception("detection failed for clip %s (non-fatal)", clip_id)
    try:
        maybe_synthesize_coop_copy(clip_id, settings=settings)
    except Exception:
        log.exception("coop group synth failed for clip %s (non-fatal)", clip_id)


def _auto_edit(clip_id: int) -> None:
    """Auto editor seam (auto-editor): cut obvious junk into an edited copy after
    _detect, whose verdict gates the cut, and before _publish, whose DM uploads the
    copy. run_auto_edit never raises and is idempotent (a stored edit_json returns
    at once, except a `no_verdict`/`hud_missing` tombstone, which a later run
    re-evaluates), so a restart never re-renders. It cuts only an unpublished clip
    (D4); on a published one (the reconcile's retry or backlog grind) it may attach a
    late story proposal and re-render the DM card."""
    from .auto_edit import run_auto_edit

    try:
        run_auto_edit(clip_id, get_settings())
    except Exception:
        log.exception("auto edit failed for clip %s (non-fatal)", clip_id)


# Detection-recovery window (peer-review C1): published clips readied within this
# span whose detection never ran get detected by the idle loop. Wide, because it
# doubles as the overnight backlog scorer (Devon: fine to grind the recent corpus).
RECONCILE_WINDOW = timedelta(hours=6)


# Clips _finish_unpublished already ran the stages for in this process. A second
# selection publishes at once, because a clip that is still unpublished after its
# stages ran (a publish that raised) must not re-run them on every idle turn.
_finisher_tried: set[int] = set()


def _finish_unpublished() -> bool:
    """Finish one READY clip that was never published: a restart that stopped the
    worker between READY and _publish, or a clip held for its first detection retry
    (_held_for_retry) once that retry is due. Runs only the stages still owed (the HUD
    read when missing, detection when never attempted or its retry is due, the auto
    edit, which returns at once on a final edit_json) and publishes in a finally, so it
    always ends published, with one DM. Needs no DGX, auto-edit or Slack setting,
    because every stage is inert on its own and the publish is owed regardless. True if
    it finished one."""
    now = utcnow()
    with Session(engine) as session:
        row = session.exec(
            select(Clip.id, Clip.detection_attempted_at, Clip.detection_next_retry_at)
            .where(
                Clip.status == ClipStatus.READY,
                Clip.published_at.is_(None),  # ty: ignore[missing-attribute]
                or_(
                    Clip.detection_next_retry_at.is_(None),  # ty: ignore[missing-attribute]
                    Clip.detection_next_retry_at <= now,  # ty: ignore[unsupported-operator]
                ),
            )
            .order_by(Clip.id)  # ty: ignore[invalid-argument-type]
        ).first()
    if row is None:
        return False
    clip_id, attempted_at, next_retry_at = row
    with Session(engine) as session:
        dmed = _dmed(session, clip_id)
    if dmed:
        # Already DMed by code that never wrote published_at (a roll forward after a
        # rollback): the clan has seen it uncut, so publish without the stages (no cut,
        # D4) and without a second DM; a pending retry runs later on the published clip.
        log.info("reconcile: clip %s was DMed but never published — publishing", clip_id)
        _publish(clip_id)
        return True
    if clip_id in _finisher_tried:
        log.warning("reconcile: clip %s is still unpublished after its stages — publishing",
                    clip_id)
        _publish(clip_id)
        return True
    _finisher_tried.add(clip_id)
    log.info("reconcile: finishing unpublished clip %s", clip_id)
    held = False
    try:
        _hud(clip_id, only_if_missing=True)
        if attempted_at is None or next_retry_at is not None:
            _detect(clip_id)
            # The Q1 hold applies here too: a restart before the first detection must
            # not publish a clip whose detection just armed its +5 min retry.
            held = _held_for_retry(clip_id)
        if not held:
            _auto_edit(clip_id)
    finally:
        if not held:
            _publish(clip_id)
    if held:
        # Not "tried": its due retry must run the stages, not force-publish.
        _finisher_tried.discard(clip_id)
        log.info("reconcile: clip %s held for its detection retry", clip_id)
    return True


def _detect_one_pending() -> bool:
    """Detect one published clip whose detection never ran (within RECONCILE_WINDOW, the
    overnight backlog grind) or whose degraded-but-retriable backoff has elapsed
    (detection-fallback-resilience). Never DMs: a published clip was DMed by _publish,
    and an unpublished one belongs to _finish_unpublished. Lower priority than new
    captures and edit requests (the loop calls this only when both are empty) and
    serializes one clip per idle iteration. Returns True if it detected one.
    """
    settings = get_settings()
    if not settings.dgx_configured:
        return False
    now = utcnow()
    cutoff = now - RECONCILE_WINDOW
    with Session(engine) as session:
        clip = session.exec(
            select(Clip)
            .where(
                PUBLISHED,
                or_(
                    # Never-attempted recent clip: the overnight backlog grind. Not
                    # one the owner has already asked to analyze (clip-reanalyze):
                    # its request, or the owner's Retry of a failed one, is its one
                    # analysis.
                    and_(
                        Clip.detection_attempted_at.is_(None),  # ty: ignore[missing-attribute]
                        Clip.created_at >= cutoff,  # ty: ignore[invalid-argument-type]
                        ~exists().where(ClipEditRequest.clip_id == Clip.id),  # ty: ignore[invalid-argument-type]
                    ),
                    # Degraded-but-retriable clip whose backoff has elapsed. NOT
                    # bounded by the created_at window — _persist only arms
                    # next_retry_at for transient degrades, and the budget (two
                    # offsets) bounds it instead.
                    and_(
                        Clip.detection_next_retry_at.is_not(None),  # ty: ignore[missing-attribute]
                        Clip.detection_next_retry_at <= now,  # ty: ignore[unsupported-operator]
                    ),
                ),
            )
            .order_by(Clip.id)  # ty: ignore[invalid-argument-type]
        ).first()
        if clip is None:
            return False
        assert clip.id is not None
        clip_id = clip.id
        is_retry = clip.detection_attempted_at is not None
        retry_count = clip.detection_retry_count
    if is_retry:
        log.info("reconcile: retrying degraded clip %s (attempt %s)", clip_id, retry_count)
    else:
        log.info("reconcile: detecting un-attempted ready clip %s", clip_id)
    _hud(clip_id, only_if_missing=True)
    _detect(clip_id)
    _auto_edit(clip_id)
    return True


def _export(clip_id: int) -> None:
    """Slack export seam (R6/D6/D10). DM the owner the review card — but ONLY when
    SQUADCAM_SLACK_DM_ON_READY is on. Default off so dev/tests never DM. When on, each
    newly published clip DMs its owner the verdict card — not gated by detection confidence.
    dm_owner() can also be triggered manually.

    export_slack is INERT on its own when the tokens aren't set, so this is doubly
    safe. Runs inside the worker thread, so the sync Slack client is fine here.
    """
    settings = get_settings()
    if not settings.slack_dm_on_ready:
        return
    from .export_slack import dm_owner

    try:
        dm_owner(clip_id, settings=settings)
    except Exception:
        log.exception("slack DM failed for clip %s (non-fatal)", clip_id)


def requeue_orphans() -> int:
    """Reset PROCESSING clips back to QUEUED. Called once at worker startup.

    With the single in-process worker, any PROCESSING row at boot is an orphan
    from an unclean stop (kill mid-transcode) and would otherwise stay stuck
    forever — the worker only claims QUEUED. Re-running process_clip is safe:
    renditions are written to a .part file and atomically replaced.
    """
    with Session(engine) as session:
        orphans = list(session.exec(
            select(Clip).where(Clip.status == ClipStatus.PROCESSING)
        ))
        # Capture ids inside the session: after commit the instances are
        # expired, and reading .id on them once the session closes raises
        # DetachedInstanceError (which killed the worker task at startup).
        orphan_ids = [c.id for c in orphans]
        for clip in orphans:
            clip.status = ClipStatus.QUEUED
            session.add(clip)
        session.commit()
    if orphan_ids:
        log.warning("requeued %d orphaned processing clip(s): %s",
                    len(orphan_ids), orphan_ids)
    return len(orphan_ids)


def _work_once() -> bool:
    """One worker iteration: a new capture first, then one unpublished clip to finish
    (a restart strand or a held retry), then one owner edit request (clip-reanalyze),
    then one reconcile candidate — so new captures stay first, a clip nobody can see
    yet beats work on visible ones, and an owner's request beats the backlog grind.
    True if any did work."""
    if _process_one():
        return True
    if _finish_unpublished():
        return True
    if clip_edit.run_one_edit_request():
        return True
    # Queue empty: spend the idle turn reconciling one crash-stranded ready clip
    # (C1). Lower priority than new captures by construction.
    return _detect_one_pending()


async def worker_loop(stop: asyncio.Event) -> None:
    settings = get_settings()
    requeued = await asyncio.to_thread(requeue_orphans)
    edits = await asyncio.to_thread(clip_edit.requeue_interrupted)
    log.info("worker started (requeued %d orphan(s), %d edit request(s))", requeued, edits)
    while not stop.is_set():
        # Guard like scanner_loop does: an unhandled exception here (e.g. a
        # transient "database is locked") would kill the task SILENTLY and the
        # queue would stall forever with no log line.
        try:
            did_work = await asyncio.to_thread(_work_once)
        except Exception:
            log.exception("worker iteration failed")
            did_work = False
        if not did_work:
            try:
                await asyncio.wait_for(stop.wait(), timeout=settings.worker_poll_interval)
            except TimeoutError:
                pass


async def scanner_loop(stop: asyncio.Event) -> None:
    settings = get_settings()
    while not stop.is_set():
        try:
            count = await asyncio.to_thread(scan_once)
            if count:
                log.info("ingested %d new clip(s)", count)
        except Exception:
            log.exception("ingest scan failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.scan_interval)
        except TimeoutError:
            pass
