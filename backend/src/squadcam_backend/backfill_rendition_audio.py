"""Backfill: re-encode existing renditions so their default track is the
loudness-matched, normalized mix (rendition-audio-loudness).

Renditions built before that change used a fixed mic weight (and, before
rendition-audio-merge-track, no mic at all), which left one capture PC's voice
inaudible and the other's louder than the game. This re-runs `process_clip` over
READY clips, which measures each source and records what it applied in
`clips.audio_mix_json`.

Scope: by default only sources with >=2 audio tracks (the two-track problem this
fixes); `--include-single-track` widens to 1-track sources, which get the same
normalize+limit but are 84% of the feed — opt in deliberately.

Idempotent / resumable: the candidate predicate is `audio_mix_json IS NULL`, and
every processed clip gets a non-null value (degraded modes included), so a re-run
picks up exactly what's left. Each clip commits in its own Session immediately
after its encode, so a restart mid-run loses at most one clip.

`--repair-thumbnails` runs the poster repair alone: no re-encode, just re-cutting
the posters that were actually REVERTED — detection recorded a
`thumbnail_refined_ts` and the thumbnail file's mtime is later than
`detection_attempted_at` (`process_clip` always re-cuts the *baseline* thumbnail,
which silently reverts detection's refined frame — it did exactly that to six
clips on 2026-08-30). Narrow on purpose: re-cutting every refined poster would
destroy that mtime signal for next time.

Safe to run with the server up: `process_clip` writes atomically (.part ->
os.replace) and this touches only READY clips (the worker only processes QUEUED);
DB writes are one column, under WAL. Prefer a quiet window to avoid QSV
contention with a live encode. Run detached so it survives an ssh/tmux drop:

    tmux new-session -d -s kf-backfill-audio -c <repo>/backend \\
      'uv run python -m squadcam_backend.backfill_rendition_audio >> dev/backfill-audio.log 2>&1'

Scope defaults to the last 14 days (--days N to widen, --all for everything);
--dry-run lists what would be rebuilt without encoding. `--force` re-selects clips
that already have a recorded mix, which the normal `IS NULL` predicate can never
reach again — that is the flag to reach for after changing a constant like the
limiter ceiling. `--clip-ids 265,246` names
clips outright — it ignores --days, the already-recorded predicate, and the
audio-track filter, so it re-encodes a clip that already has a mix (a re-listen
after changing SQUADCAM_RENDITION_MIC_GAP_LU, say) and is the path for the acceptance
set. It composes with --repair-thumbnails to re-cut named posters.
"""

from __future__ import annotations

import argparse
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlmodel import Session, select

from .auto_edit import live_copy
from .config import get_settings
from .db import engine, init_db
from .models import Clip, ClipStatus
from .process import _probe_audio_streams, cut_thumbnail, process_clip

log = logging.getLogger("squadcam.backfill_rendition_audio")


def _clip_id_list(raw: str) -> list[int]:
    """`--clip-ids 265,246,270` -> [265, 246, 270]. argparse turns a ValueError
    here into a usage error, so a typo fails before anything is re-encoded."""
    ids = [int(part) for part in raw.replace(" ", "").split(",") if part]
    if not ids:
        raise ValueError("no clip ids given")
    return ids


def _refined_ts(clip: Clip) -> float | None:
    """Detection's refined poster timestamp, when it recorded one."""
    value = (clip.detection_json or {}).get("thumbnail_refined_ts")
    return float(value) if isinstance(value, int | float) else None


def _poster_was_reverted(clip: Clip) -> bool:
    """True when this clip's thumbnail was rewritten AFTER detection refined it —
    i.e. a re-encode put the baseline frame back over detection's chosen one. The
    mtime-vs-`detection_attempted_at` comparison is the same signal that found the
    six posters the 2026-08-30 backfill reverted, so repair stays narrow (and the
    diagnostic keeps working) instead of re-cutting all 63 refined posters."""
    if clip.detection_attempted_at is None or clip.id is None:
        return False
    thumbnail = get_settings().thumbnails_dir / f"{clip.id}.jpg"
    if not thumbnail.is_file():
        return False
    # `detection_attempted_at` is stored naive-UTC, so normalize the mtime to match.
    written = datetime.fromtimestamp(thumbnail.stat().st_mtime, UTC).replace(tzinfo=None)
    return written > clip.detection_attempted_at


def candidate_clips(
    session: Session,
    cutoff: datetime | None,
    repair_only: bool = False,
    clip_ids: list[int] | None = None,
    force: bool = False,
) -> list[tuple[int, str, float | None, float | None]]:
    """Clips to work on, oldest first, as (id, original_path, refined_ts,
    duration_s).

    Re-encode mode: READY clips with no `audio_mix_json` — the only signal that
    separates a new loudness-matched mix from an old fixed-weight one (an ffprobe
    track count cannot tell them apart). Repair mode: READY clips whose refined
    poster was actually reverted (see `_poster_was_reverted`), whatever their
    audio state.

    `force` (`--force`) drops the recorded-mix predicate so a clip that already
    has a mix is selected again. The predicate exists to make reruns terminate,
    but it also means a clip becomes invisible the moment it is processed — so
    when a CONSTANT changes (a limiter ceiling, a gap), the clips encoded under
    the old value can never be reached. That stranded six clips on 2026-09-08,
    two of them audibly wrong. `--force` is the deliberate way back in.

    `clip_ids` is the named-clips override (`--clip-ids`): exactly those clips,
    whatever their `audio_mix_json`, capture time, or poster evidence says —
    naming a clip IS the intent, and the usual filters exist only to pick a
    sensible default scope. READY is still required, because re-encoding a clip
    the worker is holding would race it. Ids that don't resolve are warned about
    rather than silently dropped, so a typo doesn't look like a no-op run.

    The >=2-audio-track filter is done by ffprobe in `main` so this stays a cheap
    DB pass.
    """
    stmt = select(Clip).where(Clip.status == ClipStatus.READY)
    if clip_ids is not None:
        stmt = stmt.where(Clip.id.in_(clip_ids))  # ty: ignore[missing-attribute]
    else:
        if not repair_only and not force:
            stmt = stmt.where(Clip.audio_mix_json.is_(None))  # ty: ignore[missing-attribute]
        if cutoff is not None:
            stmt = stmt.where(Clip.capture_time_utc >= cutoff)  # ty: ignore[unsupported-operator]
    rows = session.exec(stmt.order_by(Clip.id)).all()  # ty: ignore[invalid-argument-type]
    # A clip served from an auto-edit copy is skipped: re-encoding its rendition (or
    # re-cutting its poster from it) would leave the copy and its poster stale.
    edited = [c.id for c in rows if live_copy(c)]
    if edited:
        log.info("clip(s) %s: served from an auto-edit copy (edited/) — skipping",
                 ", ".join(str(i) for i in edited))
        rows = [c for c in rows if not live_copy(c)]
    if repair_only:
        # Repair needs a refined timestamp to cut at, named or not; the
        # mtime-vs-detection evidence is only how the DEFAULT scope finds clips.
        rows = [
            c for c in rows
            if _refined_ts(c) is not None and (clip_ids is not None or _poster_was_reverted(c))
        ]
    found = [(c.id, c.original_path, _refined_ts(c), c.duration_s) for c in rows if c.id is not None]
    if clip_ids is not None:
        missing = [i for i in clip_ids if i not in {row[0] for row in found}]
        if missing:
            log.warning(
                "clip(s) %s: not selected — unknown id, not READY%s",
                ", ".join(str(i) for i in missing),
                ", or no refined poster to cut at" if repair_only else "",
            )
    return found


def _recut_refined_poster(clip_id: int, refined_ts: float, duration: float | None) -> bool:
    """Put the poster back on detection's refined frame after a re-encode.
    `process_clip` unconditionally re-cuts the baseline thumbnail, so without
    this the backfill reverts every refined poster it touches. Non-fatal: a
    failed re-cut leaves the (valid) baseline frame in place."""
    settings = get_settings()
    rendition = settings.renditions_dir / f"{clip_id}.mp4"
    thumbnail = settings.thumbnails_dir / f"{clip_id}.jpg"
    if not rendition.is_file() or not duration:
        log.warning("clip %s: cannot re-cut refined poster (no rendition/duration)", clip_id)
        return False
    try:
        cut_thumbnail(rendition, thumbnail, duration, at=refined_ts)
    except Exception as exc:  # noqa: BLE001 — poster repair is never worth failing the run
        log.warning("clip %s: refined poster re-cut failed at %.2fs: %s", clip_id, refined_ts, exc)
        return False
    log.info("clip %s: poster re-cut at refined %.2fs", clip_id, refined_ts)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=14, help="look back this many days (default 14)")
    parser.add_argument("--all", action="store_true", help="ignore --days; consider every READY clip")
    parser.add_argument("--dry-run", action="store_true", help="list candidates without encoding")
    parser.add_argument(
        "--include-single-track", action="store_true",
        help="also re-encode 1-audio-track sources (normalize only; 84%% of the feed)",
    )
    parser.add_argument(
        "--repair-thumbnails", action="store_true",
        help="only re-cut refined posters (no re-encode)",
    )
    parser.add_argument(
        "--force", action="store_true",
        help="re-encode clips that ALREADY have a recorded mix (use after changing a "
             "constant; the normal predicate can never reach them again)",
    )
    parser.add_argument(
        "--clip-ids", type=_clip_id_list, default=None, metavar="ID[,ID...]",
        help="re-encode exactly these clips, ignoring --days and the already-recorded "
             "and audio-track filters (the acceptance/one-off path)",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO)
    # The additive schema runs in the app's lifespan, not here, and this script
    # imports `engine` directly — on a freshly deployed image `audio_mix_json`
    # may not exist yet when the backfill starts. init_db() is idempotent.
    init_db()
    min_tracks = 1 if args.include_single_track else 2
    cutoff = None if args.all else datetime.now(UTC).replace(tzinfo=None) - timedelta(days=args.days)

    with Session(engine) as session:
        candidates = candidate_clips(
            session, cutoff, repair_only=args.repair_thumbnails, clip_ids=args.clip_ids,
            force=args.force,
        )

    if args.repair_thumbnails:
        repaired = 0
        for clip_id, _path, refined_ts, duration in candidates:
            assert refined_ts is not None  # candidate_clips filtered on it
            if args.dry_run:
                log.info("clip %s: WOULD re-cut poster at %.2fs", clip_id, refined_ts)
                repaired += 1
                continue
            repaired += _recut_refined_poster(clip_id, refined_ts, duration)
        verb = "would re-cut" if args.dry_run else "re-cut"
        print(f"backfill_rendition_audio: {verb} {repaired} refined poster(s)")
        return

    reprocessed = skipped = 0
    for clip_id, original_path, refined_ts, _duration in candidates:
        src = Path(original_path)
        if not src.is_file():
            # Missing sources stay NULL forever and re-log every run; INFO, move on.
            log.info("clip %s: original missing (%s) — skipping", clip_id, original_path)
            skipped += 1
            continue
        # Named clips skip the track-count scope filter: the operator picked them.
        if args.clip_ids is None and _probe_audio_streams(src) < min_tracks:
            skipped += 1  # out of scope for this run (see --include-single-track)
            continue
        if args.dry_run:
            log.info("clip %s: WOULD re-encode from %s", clip_id, src.name)
            reprocessed += 1
            continue
        log.info("clip %s: re-encoding loudness-matched rendition from %s", clip_id, src.name)
        try:
            result = process_clip(src, clip_id)
            if result.audio_mix is None:
                # Nothing to record means the clip stays NULL and comes back every
                # run — surface it rather than looping on it forever.
                log.warning("clip %s: no audio_mix on the result — not recording", clip_id)
                skipped += 1
                continue
            # Commit per clip, right after its encode, so a restart mid-run loses
            # at most one clip's work.
            with Session(engine) as session:
                clip = session.get(Clip, clip_id)
                if clip is not None:
                    clip.audio_mix_json = result.audio_mix
                    clip.process_json = result.process
                    session.add(clip)
                    session.commit()
            if refined_ts is not None:
                _recut_refined_poster(clip_id, refined_ts, result.duration_s)
        except Exception:  # one bad clip must not end the run
            # Candidates are ordered by id and a failed clip's row stays NULL, so
            # an uncaught error here would abort every rerun at the same clip.
            log.exception("clip %s: re-encode failed — skipping", clip_id)
            skipped += 1
            continue
        reprocessed += 1

    verb = "would re-encode" if args.dry_run else "re-encoded"
    print(f"backfill_rendition_audio: {verb} {reprocessed} clip(s), skipped {skipped}")


if __name__ == "__main__":
    main()
