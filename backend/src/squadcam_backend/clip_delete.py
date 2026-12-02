"""Shared clip-delete core (factored out of app.delete_clip so the Slack DM
Delete button reuses the exact same safety the web delete has).

Filesystem + coop + DB work — deliberately NOT Slack posting and NOT HTTP routing,
so it lives in its own module: an app.py home would cycle (app imports export_slack,
which would import back), an export_slack home would be wrong-concern. This module
depends only on coop/models/db/config and is imported by both callers → no cycle.

Zero FastAPI import: the core raises only typed `ClipDeleteError`s carrying a
`status` + `detail`, so the web route re-raises `HTTPException(e.status, e.detail)`
(preserving the frontend's `body.detail` contract) and the Slack handler switches
on the exception *type* for per-outcome feedback.
"""

from __future__ import annotations

import logging
from pathlib import Path

from sqlmodel import Session, select

from .config import Settings
from .coop import _detach_from_group
from .db import engine
from .models import Clip, ClipEditRequest, ClipStatus, EditStatus, Export, User

log = logging.getLogger("squadcam.clip_delete")

# trim.cut_source's temp file beside the source. Defined here, not in trim,
# because trim imports this module (the delete cleans the temp file up too).
TRIM_PART_SUFFIX = ".kftrim.part"


class ClipDeleteError(Exception):
    """Base for every delete failure. Carries the HTTP `status` + `detail` the web
    route re-raises verbatim; the Slack handler switches on the subclass instead.
    Subclasses set class-level defaults matching today's route exactly; a raise may
    override `detail` where it's per-site (see SourceCaptureRefused)."""

    status: int = 500
    detail: str = "clip delete failed"

    def __init__(self, detail: str | None = None, *, status: int | None = None) -> None:
        self.detail = detail if detail is not None else type(self).detail
        self.status = status if status is not None else type(self).status
        super().__init__(self.detail)


class ClipNotFound(ClipDeleteError):
    status = 404
    detail = "clip not found"


class ClipStatusConflict(ClipDeleteError):
    status = 409
    detail = "clip is still processing"


class FilenameMismatch(ClipDeleteError):
    status = 409
    detail = "clip changed, refresh"


class OwnerMissing(ClipDeleteError):
    status = 500
    detail = "clip owner unknown"


class SourceCaptureRefused(ClipDeleteError):
    # 500; per-site detail passed at the raise (symlink vs. outside-the-drop).
    status = 500
    detail = "source capture refusing to delete"


class SourceUnlinkFailed(ClipDeleteError):
    status = 500
    detail = "couldn't delete the source capture"


class OwnerMismatch(ClipDeleteError):
    # Slack-only — the web route never raises it (require_owner_slack_user_id=None).
    status = 403
    detail = "not the clip owner"


def _file_size(path: Path) -> int:
    """Bytes on disk, 0 if it isn't there — the freed-bytes tally is a log line,
    not an assertion, so a missing file must not abort the delete."""
    try:
        return path.stat().st_size
    except OSError:
        return 0


def guarded_source_path(clip: Clip, owner: User, settings: Settings, *, action: str = "delete") -> Path:
    """The clip's source capture, checked safe to write: the one safety check for
    a write under a Resilio-synced folder, shared by delete's unlink and trim's
    in-place replace so two copies can't drift apart. Raises
    `SourceCaptureRefused` (its detail naming `action`) for a symlink or a path
    outside `resilio_root/<owner.resilio_folder>`.

    Containment is the owner's own drop folder, not the whole data root (which
    also holds the live DB and the media store), and a symlink is refused
    outright, because `resolve()` validates the target while `unlink()` /
    `os.replace()` act on the link."""
    source = Path(clip.original_path)
    if source.is_symlink():
        # Checked on the UNRESOLVED path: containment inspects the target but the
        # write acts on the link, so a symlink is two objects and the check would
        # be talking about the wrong one.
        log.error("clip %s: original_path %s is a symlink — refusing to %s", clip.id, source, action)
        raise SourceCaptureRefused(f"source capture is a symlink; refusing to {action}")
    drop = (settings.resilio_root / owner.resilio_folder).resolve()
    if not source.resolve().is_relative_to(drop):
        # A bad original_path must never turn into an arbitrary write.
        log.error(
            "clip %s: original_path %s is outside %s — refusing to %s",
            clip.id, source, drop, action,
        )
        raise SourceCaptureRefused(f"source capture is outside the drop; refusing to {action}")
    return source


def delete_clip_core(
    clip_id: int,
    original_filename: str,
    *,
    settings: Settings,
    require_owner_slack_user_id: str | None = None,
) -> int:
    """Hard-delete a clip: source capture first, then the DB row, then the media.
    Returns bytes freed (for the caller's log line).

    `original_filename` is REQUIRED and must match the row's, because SQLite reuses
    rowids here (no AUTOINCREMENT — id 277 was observed reused): a stale reference to
    an already-deleted id would otherwise delete whatever clip inherited that id. A
    mismatch raises `FilenameMismatch` (the route's 409 "clip changed, refresh").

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
    a live row whose source is already gone.

    `require_owner_slack_user_id` gates the delete on the clicking Slack user: when
    not None the clip owner's `slack_user_id` must match or `OwnerMismatch` is raised
    BEFORE any unlink. None (the web route) means any authenticated clan member may
    delete any clip. The owner check lives here, not in the handler, so there's no
    second DB read opening a TOCTOU window.
    """
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise ClipNotFound
        if clip.status in (ClipStatus.QUEUED, ClipStatus.PROCESSING):
            # process_clip would write the rendition back on top of the unlink.
            raise ClipStatusConflict
        if clip.status == ClipStatus.READY and clip.published_at is None:
            # Still being analyzed (D1): the worker's stages would write it back, and
            # nobody can see it yet to ask for the delete.
            raise ClipStatusConflict
        if clip.original_filename != original_filename:
            log.warning(
                "clip %s: delete asked for %r, row holds %r — refusing",
                clip_id, original_filename, clip.original_filename,
            )
            raise FilenameMismatch
        # An active edit request (clip-reanalyze) would write the clip back or cut
        # its source mid-delete. Queried from the model directly, never through
        # clip_edit, because clip_edit and trim import this module's source guard
        # (an import cycle).
        editing = session.exec(
            select(ClipEditRequest).where(
                ClipEditRequest.clip_id == clip_id,
                ClipEditRequest.status.in_((EditStatus.QUEUED, EditStatus.RUNNING)),  # ty: ignore[missing-attribute]
            )
        ).first()
        if editing is not None:
            raise ClipStatusConflict("clip is being edited")

        filename = clip.original_filename
        stored_media = [p for p in (clip.web_rendition_path, clip.thumbnail_path) if p]
        owner = session.get(User, clip.owner_user_id)
        if owner is None:
            log.error("clip %s: owner_user_id %s has no user row", clip_id, clip.owner_user_id)
            raise OwnerMissing

        if require_owner_slack_user_id is not None and owner.slack_user_id != require_owner_slack_user_id:
            log.warning(
                "clip %s: %s tried to delete but owner slack_user_id is %r — refusing",
                clip_id, require_owner_slack_user_id, owner.slack_user_id,
            )
            raise OwnerMismatch

        source = guarded_source_path(clip, owner, settings) if clip.original_path else None
        freed = 0
        if source is not None:
            freed += _file_size(source)
            try:
                source.unlink()
            except FileNotFoundError:
                pass  # already gone (e.g. deleted on the capture PC) — fine
            except OSError as exc:
                # EROFS (drop remounted read-only), EPERM, … — stop here with
                # nothing else changed, so the clip stays deletable on a retry.
                log.error("clip %s: could not unlink source %s: %s", clip_id, source, exc)
                raise SourceUnlinkFailed from exc
            # A trim killed mid-ffmpeg leaves its temp file beside the source, and
            # nothing else sweeps it (Resilio ignores *.part, so it never syncs).
            part = source.with_name(source.name + TRIM_PART_SUFFIX)
            freed += _file_size(part)
            try:
                part.unlink(missing_ok=True)
            except OSError as exc:
                log.warning("clip %s: could not unlink %s: %s", clip_id, part, exc)

        _detach_from_group(session, clip)
        # No FK enforcement in this DB (PRAGMA foreign_keys is never set), so
        # the exports rows have to go explicitly — and flush them before the
        # clip DELETE so the statement order stays legal if FKs are ever on.
        for export in session.exec(select(Export).where(Export.clip_id == clip_id)).all():
            session.delete(export)
        # Edit requests too: a surviving row would attach to a reused rowid.
        for req in session.exec(
            select(ClipEditRequest).where(ClipEditRequest.clip_id == clip_id)
        ).all():
            session.delete(req)
        session.flush()
        session.delete(clip)
        session.commit()

    # Canonical paths as well as the stored ones: a FAILED clip never recorded a
    # rendition or thumbnail, but process.py may have written one before it died.
    media = {
        settings.renditions_dir / f"{clip_id}.mp4",
        settings.thumbnails_dir / f"{clip_id}.jpg",
        # The auto editor's copy (auto-editor): stored as web_rendition_path while
        # live, but an undone or failed copy can still sit on disk.
        settings.edited_dir / f"{clip_id}.mp4",
        *(Path(p) for p in stored_media),
    }
    # The .part sibling only exists if an encode died mid-write; it is invisible
    # to the app but still occupies the disk.
    media |= {p.with_name(p.name + ".part") for p in media}
    # Pre-trim recovery links (trim.cut_source): the clip is gone, so is its undo.
    media |= set(settings.trim_originals_dir.glob(f"{clip_id}-*.mp4"))
    media_dir = settings.media_root.resolve()
    for target in sorted(media):
        if not target.resolve().is_relative_to(media_dir):
            # Same distrust as original_path: a bad media path is not an unlink.
            log.warning("clip %s: media path %s is outside %s — skipping", clip_id, target, media_dir)
            continue
        size = _file_size(target)
        try:
            target.unlink(missing_ok=True)
        except OSError as exc:
            # A leftover 16 MB beats a half-deleted clip; the row is already gone.
            log.warning("clip %s: could not unlink %s: %s", clip_id, target, exc)
            continue
        freed += size
    # Actor-agnostic — each caller logs its own actor (the route's gamertag, the
    # handler's slack_user_id), so the core stays free of any User/actor it lacks.
    log.info("deleted clip %s (%s) freed %d bytes", clip_id, filename, freed)
    return freed
