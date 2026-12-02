"""Destructive stream-copy trim of a clip's source capture (clip-reanalyze Phase 5).

LosslessCut-style: no re-encode, the source in the owner's Resilio drop is cut in
place (`.kftrim.part` beside it, then `os.replace`), Resilio carries the shorter
file back to the capture PC, and the rendition is re-made from it. The pre-trim
file is kept as a hardlink under the media root's `trim_originals/` (D1's
recovery copy). `apply_trim` runs the cut, the rebuild, and the co-op re-link as
resumable steps for `clip_edit`'s runner, which owns the request's lifecycle.

Templated on process.cut_thumbnail: every subprocess is bounded (the single
worker can't catch a wedged ffmpeg, only time it out) and every write is atomic.
"""

from __future__ import annotations

import json
import logging
import os
import stat
import subprocess
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from sqlmodel import Session

from . import auto_edit, process
from .clip_delete import TRIM_PART_SUFFIX as PART_SUFFIX
from .clip_delete import guarded_source_path
from .config import Settings
from .coop import relink_after_trim
from .db import engine
from .models import Clip, ClipEditRequest, User, utcnow

log = logging.getLogger("squadcam.trim")

_PROBE_TIMEOUT_S = 30
_CUT_TIMEOUT_S = 120
# How far the start may snap to the NEAREST keyframe (either way). NVIDIA and the
# -hybrid re-encodes key every ~0.5s, so the nearest is always within this; the
# `-share.mp4` sources key 1-10s apart, and past this the start falls back to the
# keyframe at or before the ask, keeping a little extra rather than cutting
# footage the owner asked to keep.
_SNAP_S = 0.25
# A cut's output must land this close to the kept length (keyframe snap + mux).
DURATION_TOLERANCE_S = 0.35
# An end this close to the source's end keeps the tail: no `-t`.
_END_SLACK_S = 0.05


class TrimFailed(Exception):
    """A pre-swap failure: the source is untouched. `detail` names why (short: it
    lands in the owner's error copy); `stderr` keeps a failed ffmpeg's longer tail
    for errors.describe, which persists it in the request's `result.error_detail`."""

    def __init__(self, detail: str, *, stderr: str | None = None) -> None:
        self.detail = detail
        self.stderr = stderr
        super().__init__(detail)


class RebuildFailed(Exception):
    """The source is cut but `process_clip` failed: the rendition is stale."""


def _ffprobe_json(args: list[str], src: Path) -> dict:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", *args, "-of", "json", str(src)],
            capture_output=True, encoding="utf-8", errors="replace",
            check=False, stdin=subprocess.DEVNULL, timeout=_PROBE_TIMEOUT_S,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise TrimFailed(f"ffprobe did not complete: {exc}") from exc
    if out.returncode != 0:
        stderr = (out.stderr or "").strip()
        raise TrimFailed(f"ffprobe failed: {stderr[-300:]}", stderr=stderr)
    try:
        body = json.loads(out.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise TrimFailed("ffprobe returned bad JSON") from exc
    return body if isinstance(body, dict) else {}


def probe_duration(src: Path) -> float:
    """The container duration, bounded at 30s because this runs on the single
    worker; raises TrimFailed where probe.probe_duration would return None."""
    body = _ffprobe_json(["-show_entries", "format=duration"], src)
    try:
        duration = float(body["format"]["duration"])
    except (KeyError, TypeError, ValueError) as exc:
        raise TrimFailed("no duration") from exc
    if duration <= 0:
        raise TrimFailed("no duration")
    return duration


def _stream_count(src: Path) -> int:
    return len(_ffprobe_json(["-show_entries", "stream=index"], src).get("streams") or [])


def snap_start(src: Path, t: float, *, latest_s: float) -> float:
    """The keyframe a cut asked to start at `t` starts at, in seconds from the
    file's start: 0.0 when `t` is within `_SNAP_S` of the first keyframe (or
    before it), else the nearest keyframe within `_SNAP_S` that isn't past
    `latest_s`, else the last keyframe at or before `t`. JSON output, never csv,
    because csv ignores the -show_entries field order."""
    body = _ffprobe_json(
        ["-select_streams", "v:0", "-show_entries", "packet=pts_time,flags:format=start_time"], src
    )
    try:
        start = float((body.get("format") or {}).get("start_time") or 0.0)
    except (TypeError, ValueError):
        start = 0.0
    keys: list[float] = []
    for packet in body.get("packets") or []:
        if "K" not in str(packet.get("flags", "")):
            continue
        try:
            keys.append(float(packet["pts_time"]) - start)
        except (KeyError, TypeError, ValueError):
            continue
    if not keys:
        raise TrimFailed("no_keyframes")
    keys.sort()
    if t <= keys[0] + _SNAP_S:
        return 0.0
    close = [k for k in keys if abs(k - t) <= _SNAP_S and k <= latest_s]
    if close:
        return min(close, key=lambda k: abs(k - t))
    return max(k for k in keys if k <= t)


def _identity(st: os.stat_result) -> tuple[int, int, int]:
    return st.st_ino, st.st_size, st.st_mtime_ns


def cut_source(
    src: Path,
    snapped_start_s: float,
    end_s: float,
    source_duration_s: float,
    *,
    expected_ino: int,
    backup: Path,
) -> float:
    """Cut `src` in place to `[snapped_start_s, end_s]` by stream copy and return
    the new duration. Any failure unlinks the part, leaves `src` untouched, and
    raises `TrimFailed`.

    The start seeks 1ms past the snapped keyframe, because an input `-ss` lands on
    the last keyframe ≤ the seek. Before the swap `src` is re-checked against its
    pre-ffmpeg stat and the inode committed with the intent: a delete (or the
    owner removing the file on the PC) mid-cut would otherwise be undone by the
    replace, and ingest would take the resurrected file as a new clip. The
    pre-trim file is then hard-linked to `backup`; a backup already holding
    `src`'s inode (a crash between link and replace) is reused, so a Retry can't
    trip on `FileExistsError`."""
    part = src.with_name(src.name + PART_SUFFIX)
    try:
        before = os.stat(src)
    except OSError as exc:
        raise TrimFailed(f"source missing: {exc}") from exc
    keep_tail = end_s >= source_duration_s - _END_SLACK_S
    expected = (source_duration_s if keep_tail else end_s) - snapped_start_s
    cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error"]
    if snapped_start_s > 0:
        cmd += ["-ss", f"{snapped_start_s + 0.001:.3f}"]
    cmd += ["-i", str(src)]
    if not keep_tail:
        cmd += ["-t", f"{end_s - snapped_start_s:.3f}"]
    cmd += ["-map", "0", "-c", "copy", "-avoid_negative_ts", "make_zero", "-f", "mp4", str(part)]
    try:
        # A part left by a killed run (or a link planted in the drop) goes first:
        # unlink removes a symlink itself, never its target, and ffmpeg then
        # creates a fresh file.
        part.unlink(missing_ok=True)
        # Counted before ffmpeg: the source may change under the cut (checked below).
        src_streams = _stream_count(src)
        try:
            out = subprocess.run(
                cmd, capture_output=True, encoding="utf-8", errors="replace",
                check=False, timeout=_CUT_TIMEOUT_S,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            raise TrimFailed(f"ffmpeg did not complete: {exc}") from exc
        if out.returncode != 0:
            tail = (out.stderr or "").strip()[-500:]
            log.error("cut_source: ffmpeg failed on %s: %s", src.name, tail)
            raise TrimFailed(f"ffmpeg failed: {tail[-200:]}", stderr=tail)
        got = probe_duration(part)
        if abs(got - expected) > DURATION_TOLERANCE_S:
            raise TrimFailed(f"cut is {got:.2f}s, expected {expected:.2f}s")
        if _stream_count(part) != src_streams:
            raise TrimFailed("cut lost a stream")
        # Re-checked before the chown: as root, chown/chmod/replace through a
        # symlink would re-own and move its target into the owner's drop.
        if not stat.S_ISREG(os.lstat(part).st_mode):
            raise TrimFailed("the cut's temp file is not a regular file")
        # The container runs as root; captures belong to the owner (uid 1000).
        os.chown(part, before.st_uid, before.st_gid)
        os.chmod(part, stat.S_IMODE(before.st_mode))
        try:
            now = os.stat(src)
        except OSError:
            now = None
        if now is None or _identity(now) != _identity(before) or now.st_ino != expected_ino:
            raise TrimFailed("source changed")
        try:
            backup.parent.mkdir(parents=True, exist_ok=True)
            if not (backup.exists() and backup.stat().st_ino == now.st_ino):
                backup.unlink(missing_ok=True)
                os.link(src, backup)
        except OSError as exc:
            # EXDEV if the drop and the media root ever sit behind separate mounts.
            raise TrimFailed(f"couldn't keep the original: {exc}") from exc
        os.replace(part, src)
    except TrimFailed as exc:
        part.unlink(missing_ok=True)
        log.error("cut_source: %s left untouched: %s", src.name, exc.detail)
        raise
    except Exception as exc:
        part.unlink(missing_ok=True)
        log.exception("cut_source: %s left untouched", src.name)
        raise TrimFailed(f"unexpected: {exc}") from exc
    log.info("cut_source: %s cut to %.3f–%.3f (%.2fs)", src.name, snapped_start_s, end_s, got)
    return got


def _commit_result(request_id: int, **updates: object) -> dict:
    """Merge `updates` into the request's `result` in its own commit (assigning a
    new dict: plain JSON columns track no in-place mutation)."""
    with Session(engine) as session:
        req = session.get(ClipEditRequest, request_id)
        if req is None:
            return dict(updates)
        req.result = {**(req.result or {}), **updates}
        session.add(req)
        session.commit()
        return dict(req.result)


def backup_path(settings: Settings, clip_id: int, request_id: int) -> Path:
    """The pre-trim hardlink a trim request keeps (and an Undo restores)."""
    return settings.trim_originals_dir / f"{clip_id}-{request_id}.mp4"


def apply_trim(
    request_id: int,
    clip_id: int,
    settings: Settings,
    progress: Callable[[str], None] | None = None,
) -> dict:
    """Run a committed trim's steps (cut, rebuild, co-op re-link), each skipped on
    resume when its marker is set, because a Retry and a crash-resume both
    re-enter from the top. Returns the request's merged `result`.

    `progress(stage)` is told `cutting` and `rebuilding` as each step that runs
    starts (the runner's stage line); it must not raise.

    Raises `TrimFailed` (nothing cut), `SourceCaptureRefused` (the guard), or
    `RebuildFailed` (cut but the rendition didn't re-make)."""
    with Session(engine) as session:
        req = session.get(ClipEditRequest, request_id)
        clip = session.get(Clip, clip_id)
        if req is None or clip is None:
            raise TrimFailed("clip gone")
        owner = session.get(User, clip.owner_user_id)
        if owner is None:
            raise TrimFailed("clip owner unknown")
        src = guarded_source_path(clip, owner, settings, action="trim")
        trim = dict((req.intent or {})["trim"])
        result = dict(req.result or {})

    snapped = float(trim["snapped_start_s"])
    source_duration = float(trim["source_duration_s"])
    end = min(float(trim["end_s"]), source_duration)

    # Cut. os.replace always gives src a new inode, so a changed inode means the
    # cut landed before a crash (a duration check can't tell: a 0.5s start snap
    # changes the duration by exactly the keyframe spacing). cut_source links the
    # backup before the replace, so a landed cut always left a backup holding the
    # pinned inode; without one, the new file is someone else's (a Resilio
    # re-sync, the owner's own edit) and is never taken for the cut.
    if not result.get("trim_applied"):
        if progress is not None:
            progress("cutting")
        try:
            current = os.stat(src)
        except OSError as exc:
            raise TrimFailed(f"source missing: {exc}") from exc
        backup = backup_path(settings, clip_id, request_id)
        if current.st_ino != trim["source_ino"]:
            try:
                backup_ino = backup.stat().st_ino
            except OSError:
                backup_ino = None
            if backup_ino != trim["source_ino"]:
                raise TrimFailed("source changed")
            new_duration = probe_duration(src)
            if abs(new_duration - (end - snapped)) > DURATION_TOLERANCE_S:
                raise TrimFailed("source changed")
            log.info("apply_trim: request %s cut already landed, resuming", request_id)
            trimmed_ino = current.st_ino
        else:
            new_duration = cut_source(
                src, snapped, end, source_duration, expected_ino=trim["source_ino"], backup=backup
            )
            trimmed_ino = os.stat(src).st_ino
        result = _commit_result(
            request_id,
            trim_applied=True,
            # The file the cut left: an Undo restores over this inode only, so a
            # same-length file the owner put there since is never overwritten.
            trimmed_ino=trimmed_ino,
            cut={"start_s": snapped, "end_s": end},
            duration_before=source_duration,
            duration_after=new_duration,
        )

    before = trim.get("capture_time_before")
    # capture_time_utc is the save/END instant for every time source
    # (coop._clip_interval), so cutting the tail moves it earlier. Computed from
    # the stored pre-trim value, never as a delta on the current one, so a re-run
    # can't shift it twice.
    capture_time = (
        datetime.fromisoformat(before) - timedelta(seconds=source_duration - end) if before else None
    )
    # The owner's explicit cut wins over the auto edit's copy (auto_edit.clear_edit).
    auto_edit.clear_edit(clip_id, settings)
    result = _rebuild(request_id, clip_id, src, capture_time, result, progress)
    # The trimmed clip's start moved `snapped` later.
    return _relink(request_id, clip_id, snapped, settings, result)


def _rebuild(
    request_id: int,
    clip_id: int,
    src: Path,
    capture_time: datetime | None,
    result: dict,
    progress: Callable[[str], None] | None,
) -> dict:
    """Re-make the rendition from the changed source, once (`rendition_remade`):
    process_clip only (no status change, no _detect/_export: the one-analysis
    guard), then one commit. `capture_time` (None keeps the row's) is absolute."""
    if result.get("rendition_remade"):
        return result
    if progress is not None:
        progress("rebuilding")
    try:
        made = process.process_clip(src, clip_id)
    except Exception as exc:
        log.exception("clip %s rendition re-make failed after the source changed", clip_id)
        raise RebuildFailed(str(exc)) from exc
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        req = session.get(ClipEditRequest, request_id)
        if clip is None or req is None:
            raise TrimFailed("clip gone")
        clip.web_rendition_path = str(made.rendition_path)
        clip.thumbnail_path = str(made.thumbnail_path)
        clip.duration_s = made.duration_s
        clip.audio_mix_json = made.audio_mix
        clip.process_json = made.process
        if capture_time is not None:
            clip.capture_time_utc = capture_time
        # The posted video is now stale ("Post again" once the analysis lands).
        clip.edited_at = utcnow()
        # The HUD record's times are on the old source's time origin; clip_edit._run
        # re-reads the rebuilt rendition before the analysis, so none is reused.
        clip.hud_events_json = None
        # Drop thumbnail_refined_ts, so backfill_rendition_audio can't re-cut
        # the poster at a stale time if the analysis then fails.
        if clip.detection_json:
            clip.detection_json = {
                k: v for k, v in clip.detection_json.items() if k != "thumbnail_refined_ts"
            }
        req.result = {**(req.result or {}), "rendition_remade": True}
        session.add(clip)
        session.add(req)
        session.commit()
        return dict(req.result)


def _relink(request_id: int, clip_id: int, start_shift_s: float, settings: Settings, result: dict) -> dict:
    """Co-op: once, marked in the same commit. The AUDIO re-measure would be
    harmless to repeat, but a MANUAL offset gains `start_shift_s` each run."""
    if result.get("coop_relinked"):
        return result
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        req = session.get(ClipEditRequest, request_id)
        if clip is not None and req is not None:
            relink_after_trim(session, clip, start_shift_s, settings)
            req.result = {**(req.result or {}), "coop_relinked": True}
            session.add(req)
            session.commit()
            result = dict(req.result)
    return result


def restore_source(src: Path, backup: Path, *, expected_ino: int, backup_ino: int,
                   expected_duration_s: float) -> float:
    """Put the pre-trim original back in place of `src` and return its duration:
    the Undo's mirror of `cut_source`, through the same temp name and atomic
    replace. Any failure unlinks the part, leaves `src` untouched, and raises
    `TrimFailed`.

    The part is a hardlink to `backup`, not a copy, because the backup already
    sits on the drop's filesystem (cut_source linked it there) and a link costs
    no I/O. Its mtime is set to now, because Resilio resolves a conflict by the
    newer mtime and the original's is older than the trimmed file on the PC.
    `src` must still be the inode pinned at claim (`expected_ino`), and `backup`
    the pinned original (`backup_ino`), so a file the owner replaced since is
    never overwritten and a swapped backup is never restored."""
    part = src.with_name(src.name + PART_SUFFIX)
    try:
        before = os.stat(src)
    except OSError as exc:
        raise TrimFailed(f"source missing: {exc}") from exc
    if before.st_ino != expected_ino:
        raise TrimFailed("source changed")
    try:
        b = os.lstat(backup)
    except OSError as exc:
        raise TrimFailed("the original is gone") from exc
    if not stat.S_ISREG(b.st_mode) or b.st_ino != backup_ino:
        raise TrimFailed("the original changed")
    try:
        # A part left by a killed run (or a link planted in the drop) goes first.
        part.unlink(missing_ok=True)
        os.link(backup, part, follow_symlinks=False)
        # Re-checked before the chown: as root, chown/chmod/replace through a
        # symlink would re-own and move its target into the owner's drop. The
        # inode is re-checked too, because the backup could be swapped between
        # the lstat above and the link.
        linked = os.lstat(part)
        if not stat.S_ISREG(linked.st_mode):
            raise TrimFailed("the restore's temp file is not a regular file")
        if linked.st_ino != backup_ino:
            raise TrimFailed("the original changed")
        got = probe_duration(part)
        if abs(got - expected_duration_s) > DURATION_TOLERANCE_S:
            raise TrimFailed(f"the original is {got:.2f}s, expected {expected_duration_s:.2f}s")
        # The container runs as root; captures belong to the owner (uid 1000).
        os.chown(part, before.st_uid, before.st_gid)
        os.chmod(part, stat.S_IMODE(before.st_mode))
        os.utime(part)
        try:
            now = os.stat(src)
        except OSError:
            now = None
        if now is None or _identity(now) != _identity(before):
            raise TrimFailed("source changed")
        os.replace(part, src)
    except TrimFailed as exc:
        part.unlink(missing_ok=True)
        log.error("restore_source: %s left untouched: %s", src.name, exc.detail)
        raise
    except Exception as exc:
        part.unlink(missing_ok=True)
        log.exception("restore_source: %s left untouched", src.name)
        raise TrimFailed(f"unexpected: {exc}") from exc
    log.info("restore_source: %s restored from %s (%.2fs)", src.name, backup.name, got)
    return got


def apply_undo(
    request_id: int,
    clip_id: int,
    settings: Settings,
    progress: Callable[[str], None] | None = None,
) -> dict:
    """Run a committed Undo's steps (restore, rebuild, co-op re-link), each
    skipped on resume when its marker is set, like `apply_trim`. Returns the
    request's merged `result`.

    The restore commits `restored` on the Undo and `undone_by` on the trim it
    reverses in one transaction, so the next Undo walks back to the trim before
    it. The consumed backup is then unlinked, because the drop file now IS that
    inode: the name holds nothing the source doesn't, and a kept one would offer
    to restore a trim that is already undone. Only while that is still true: a
    resume that finds another file at `src` (replaced after the restore landed)
    keeps the backup, the one remaining copy of the original.

    `progress(stage)` is told `restoring` and `rebuilding`. Raises `TrimFailed`
    (nothing restored), `SourceCaptureRefused`, or `RebuildFailed`."""
    with Session(engine) as session:
        req = session.get(ClipEditRequest, request_id)
        clip = session.get(Clip, clip_id)
        if req is None or clip is None:
            raise TrimFailed("clip gone")
        owner = session.get(User, clip.owner_user_id)
        if owner is None:
            raise TrimFailed("clip owner unknown")
        src = guarded_source_path(clip, owner, settings, action="undo the trim")
        undo = dict((req.intent or {})["undo_trim"])
        result = dict(req.result or {})
    backup = backup_path(settings, clip_id, int(undo["trim_request_id"]))

    # Restore. After the replace, src IS the backup's inode, so a crash between
    # the replace and the commit resumes here without restoring twice.
    if not result.get("restored"):
        if progress is not None:
            progress("restoring")
        try:
            current = os.stat(src)
        except OSError as exc:
            raise TrimFailed(f"source missing: {exc}") from exc
        if current.st_ino == undo["backup_ino"]:
            duration = probe_duration(src)
            log.info("apply_undo: request %s restore already landed, resuming", request_id)
        else:
            duration = restore_source(
                src, backup, expected_ino=undo["source_ino"], backup_ino=undo["backup_ino"],
                expected_duration_s=float(undo["duration_after"]),
            )
        with Session(engine) as session:
            req = session.get(ClipEditRequest, request_id)
            target = session.get(ClipEditRequest, int(undo["trim_request_id"]))
            if req is None:
                raise TrimFailed("request gone")
            req.result = {
                **(req.result or {}), "restored": True,
                "duration_before": undo["duration_before"], "duration_after": duration,
            }
            session.add(req)
            if target is not None:
                target.result = {**(target.result or {}), "undone_by": request_id}
                session.add(target)
            session.commit()
            result = dict(req.result)
    try:
        redundant = os.path.samestat(os.stat(src), os.lstat(backup))
    except OSError:
        redundant = False  # the backup is already gone, or src is: nothing to compare
    if redundant:
        try:
            backup.unlink()
        except OSError:
            log.warning("apply_undo: couldn't remove the consumed backup %s", backup, exc_info=True)
    elif backup.exists():
        log.warning("apply_undo: %s no longer holds the restored original, keeping %s",
                    src.name, backup)

    before = undo.get("capture_time_before")
    capture_time = datetime.fromisoformat(before) if before else None
    auto_edit.clear_edit(clip_id, settings)  # see apply_trim
    result = _rebuild(request_id, clip_id, src, capture_time, result, progress)
    # The restored clip's start moved `snapped` earlier.
    return _relink(request_id, clip_id, -float(undo["snapped_start_s"]), settings, result)
