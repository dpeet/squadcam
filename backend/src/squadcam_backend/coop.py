"""Co-op correlation (C8/R9): grouping same-moment clips across owners.

Two clips are the "same moment" iff they share a game, have *different*
`owner_user_id`, both have `time_source == FILENAME` (container/mtime-derived
times aren't trustworthy enough to correlate — see capture_time.py's docstring
on why FILENAME is the only source R8 counts on), both are READY, and their
real-world time spans actually OVERLAP (± `coop_overlap_tolerance_s` grace).
A clip's span is `[capture_time_utc - duration_s, capture_time_utc]` because
`capture_time_utc` is the save/END instant (NVIDIA Instant Replay mark — see
`group_timeline_starts`). We match on genuine overlap, not mere proximity,
because the co-op view composes the angles on one shared timeline: two clips
seconds apart but not actually overlapping have no shared footage to compose.
A "group" is the transitive closure of that pairwise relation within one game —
three clips whose spans form a continuous chain (A overlaps B, B overlaps C)
group even if A and C don't themselves overlap, because each adjacent pair does.

Trade-off (peer review, accepted — homelab scale): `moment_groups` only sees
whatever clip list its caller already fetched. `app.feed()` passes it the
*filtered* result set, so a same-moment partner excluded by an active filter
(a different game/user/date-range chip) silently shrinks or breaks a group —
group_id/group_size are filter-local counts, not the clip's true global group.
`group_of`/`same_moment_clips` (the detail rail) don't have this problem —
they always query the clip's own game, unfiltered.
"""

from __future__ import annotations

import logging
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from sqlmodel import Session, select

from .auto_edit import analysis_rendition_path
from .config import Settings, get_settings
from .db import engine
from .errors import describe
from .hud.timeline import facts_block
from .models import (
    PUBLISHED,
    Clip,
    ClipStatus,
    CoopGroup,
    Export,
    ExportStatus,
    Game,
    TimeSource,
    User,
    is_published,
    utcnow,
)

log = logging.getLogger("squadcam.coop")

# ~3 frames per angle keeps a group synth's token load well under one solo pass-1 detect
# (detect_fps over the whole clip), because each angle's own verdict already read it densely.
_FRAMES_PER_ANGLE = 3
_BUNDLED_COOP_PROMPT = Path(__file__).parent / "prompts" / "coop_group.md"


def _eligible(clip: Clip) -> bool:
    """A clip can only participate in co-op correlation once it's READY, has a
    FILENAME-derived capture time (the only time_source R8 trusts), and has a
    known game (grouping is scoped to "same game" — a gameless clip has no
    game to be "same" as).
    """
    return (
        clip.status == ClipStatus.READY
        and clip.time_source == TimeSource.FILENAME
        and clip.capture_time_utc is not None
        and clip.game_id is not None
    )


def _clip_interval(c: Clip) -> tuple[datetime, datetime]:
    """The real-world span `[start, end]` a clip covers. `capture_time_utc` is
    the save/END instant (NVIDIA Instant Replay — the corpus is NVIDIA-only, so
    every FILENAME clip carries save-mark semantics; if a source whose filename
    time means something else ever appears, revisit this), and `duration_s`
    back-dates the start. A clip missing `duration_s` degrades to a zero-length
    point at `capture_time_utc` — defensive only, since worker.py sets
    `duration_s` with `status=READY` before coop runs and `_eligible` requires
    READY, so a matched clip always has one — and a point only matches a partner
    whose span actually covers that instant, strictly tighter than proximity.
    Caller guards `capture_time_utc is not None`.
    """
    end = c.capture_time_utc
    assert end is not None  # caller-guarded (via _eligible / explicit None check)
    start = end - timedelta(seconds=c.duration_s) if c.duration_s is not None else end
    return start, end


def _is_same_moment(a: Clip, b: Clip, tolerance_s: float) -> bool:
    if a.id == b.id or a.owner_user_id == b.owner_user_id or a.game_id != b.game_id:
        return False
    if not _eligible(a) or not _eligible(b):
        return False
    if a.capture_time_utc is None or b.capture_time_utc is None:
        return False
    a_start, a_end = _clip_interval(a)
    b_start, b_end = _clip_interval(b)
    # Intervals overlap (boundary inclusive) when neither starts more than the
    # tolerance grace after the other ends. For disjoint spans only the gap-
    # facing inequality binds (the other is trivially true), so the effective
    # slack is one tolerance, not two.
    grace = timedelta(seconds=tolerance_s)
    return a_start <= b_end + grace and b_start <= a_end + grace


def _sort_key(c: Clip) -> tuple:
    # (capture_time, id) — the id tiebreak makes ordering deterministic for
    # two clips at the exact same capture second (peer review finding).
    return (c.capture_time_utc, c.id)


def moment_groups(clips: list[Clip], settings: Settings | None = None) -> dict[int, list[Clip]]:
    """Connected components of the same-moment relation, computed in memory
    over an already-fetched clip list (homelab scale — the feed already
    fetched every candidate clip for the page; no per-clip query here). See
    the module docstring's Trade-off note: a filtered caller gets filter-
    local groups, not global ones.

    Returns `{group_id: members}` for groups of 2+ only — a clip with no
    same-moment partner simply doesn't appear in the result, and the caller
    (app.feed) treats that as ungrouped. `group_id` is the minimum clip id in
    the group (stable regardless of iteration order); `members` are sorted by
    (capture_time, id).
    """
    settings = settings or get_settings()
    tolerance_s = settings.coop_overlap_tolerance_s

    by_game: dict[int, list[Clip]] = defaultdict(list)
    for c in clips:
        if _eligible(c) and c.game_id is not None:
            by_game[c.game_id].append(c)

    # Union-find, weighted so the root of every component is always its
    # smallest clip id — attaching the larger root under the smaller one on
    # every union keeps that invariant regardless of union order, so the
    # group_id (id of the winning root) is guaranteed to be the min id.
    parent: dict[int, int] = {
        c.id: c.id for c in clips if _eligible(c) and c.id is not None
    }

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]  # path halving
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    for game_clips in by_game.values():
        for i in range(len(game_clips)):
            for j in range(i + 1, len(game_clips)):
                if _is_same_moment(game_clips[i], game_clips[j], tolerance_s):
                    a_id = game_clips[i].id
                    b_id = game_clips[j].id
                    if a_id is not None and b_id is not None:
                        union(a_id, b_id)

    members_by_root: dict[int, list[int]] = defaultdict(list)
    for clip_id in parent:
        members_by_root[find(clip_id)].append(clip_id)

    by_id = {c.id: c for c in clips}
    return {
        root: sorted((by_id[cid] for cid in member_ids), key=_sort_key)
        for root, member_ids in members_by_root.items()
        if len(member_ids) >= 2
    }


def group_of(
    session: Session,
    clip: Clip,
    settings: Settings | None = None,
    *,
    published_only: bool = False,
) -> tuple[int, list[Clip]] | None:
    """The transitive same-moment group containing `clip`, queried fresh
    (unfiltered — every READY clip in `clip.game_id`, not whatever list a
    caller happened to already have) — `(group_id, members)` including `clip`
    itself, sorted by (capture_time, id), or None if `clip` has no same-moment
    partner. Reuses `moment_groups` so this and `app.feed()`'s badge use the
    identical transitive-closure rule (peer review finding: a naive pairwise-
    only query here would omit chain members the feed already counts — e.g.
    three clips whose spans form a continuous chain (A overlaps B, B overlaps C)
    are one group even though A and C don't themselves overlap).

    `published_only` is for what the clan sees (the clip JSON's rail and sync
    anchor, the DM card, Post, the shared channel): only published clips are candidates, and
    an unpublished `clip` has no group, because a still-analyzing partner must not
    be shown or uploaded (D1). The pipeline's own callers (linking, audio sync,
    synth, the auto editor's window) keep the default, the full READY group.
    """
    settings = settings or get_settings()
    if not _eligible(clip) or (published_only and not is_published(clip)):
        return None
    stmt = select(Clip).where(Clip.game_id == clip.game_id, Clip.status == ClipStatus.READY)
    if published_only:
        stmt = stmt.where(PUBLISHED)
    candidates = session.exec(stmt).all()
    for group_id, members in moment_groups(list(candidates), settings).items():
        if any(m.id == clip.id for m in members):
            return group_id, members
    return None


def same_moment_clips(session: Session, clip: Clip, settings: Settings | None = None) -> list[Clip]:
    """Other clips in `clip`'s same-moment group (the detail-rail query) —
    the full transitive group, not just clips pairwise within the window of
    `clip` itself (see `group_of`'s docstring) — ordered by (capture_time, id).
    """
    found = group_of(session, clip, settings)
    if found is None:
        return []
    _group_id, members = found
    return [m for m in members if m.id != clip.id]


def group_timeline_starts(members: list[Clip]) -> dict[int, datetime]:
    """Group-relative timeline start for each member (coop-synced-player
    filename-fallback seed): `capture_time_utc - duration_s` — NVIDIA Instant
    Replay's filename mark is the save/END instant, confirmed Phase 0, so the
    seed must be start-based, not the raw end-delta the legacy `offset_s`
    field serves. The member with the minimum start here is "the anchor"
    (group-relative `sync_offset_s` = 0).

    A member missing `duration_s` can't have its start computed precisely;
    it's degraded to `capture_time_utc` itself (equivalent to the legacy
    end-delta `offset_s`) so it still gets *a* start, at reduced precision,
    rather than being dropped from anchor consideration entirely — logged so
    the degrade is visible.

    Shared by app.py's read-time `sync_offset_s` resolution AND this module's
    audio-sync anchor pick (`_apply_audio_sync_offsets`) — both must agree on
    which member is the anchor, or a stored AUDIO offset (relative to
    whichever member THIS function picked) would misalign against a sibling
    still relying on the fallback at read time.
    """
    starts: dict[int, datetime] = {}
    for m in members:
        if m.id is None or m.capture_time_utc is None:
            continue
        if m.duration_s is not None:
            starts[m.id] = m.capture_time_utc - timedelta(seconds=m.duration_s)
        else:
            log.warning(
                "group_timeline_starts: clip %s has no duration_s — degrading to "
                "capture_time-based (offset_s-derived) start estimate",
                m.id,
            )
            starts[m.id] = m.capture_time_utc
    return starts


_SYNC_DIAG_KEYS = ("sharpness", "min_xcorr", "max_lag_s", "failed_tracks", "detail")


def _sync_record(
    anchor_id: int | None, diag: dict, *, now: datetime | None = None
) -> dict:
    """Build a `Clip.sync_json` v1 record for one audio-sync attempt."""
    rec: dict = {
        "version": 1,
        "at": (now or utcnow()).isoformat(),
        "anchor_clip_id": anchor_id,
        "outcome": diag.get("outcome", "error"),
    }
    for k in _SYNC_DIAG_KEYS:
        if k in diag:
            rec[k] = diag[k]
    return rec


def _apply_audio_sync_offsets(session: Session, members: list[Clip]) -> None:
    """Phase 4 hook: for each non-anchor member of a same-moment group, try to
    replace the filename-fallback `sync_offset_s` with a precision cross-
    correlation result (coop-synced-player Phase 4). Anchor = earliest start
    (`group_timeline_starts`) — the same rule app.py's read-time fallback
    uses, so a stored AUDIO value stays anchor-consistent with any sibling
    still relying on the fallback. Reads the ORIGINAL source files, not the
    renditions (which also keep both source tracks, after the mix at a:0);
    stores only the resolved scalar offset, plus a `sync_json` record of the
    last audio-sync attempt (`outcome`, `anchor_clip_id`, `sharpness`,
    `min_xcorr`, `max_lag_s`, `failed_tracks`, `detail`) on each non-anchor, non-MANUAL member.

    Degrade-not-raise throughout, matching the codebase's degrade norm
    (`sample_frames`/`maybe_synthesize_coop_copy`): an `audio_offset` import
    failure (a defensive guard — the module exists), an IO failure, or a
    sub-gate cross-correlation all just leave the filename fallback to serve
    at read time — this function never raises into `link_coop_group`.
    """
    starts = group_timeline_starts(members)
    if not starts:
        return
    anchor_id = min(starts, key=lambda cid: starts[cid])
    anchor = next((m for m in members if m.id == anchor_id), None)
    if anchor is None:
        return
    try:
        from .audio_offset import compute_sync_offset
    except ImportError as exc:
        log.warning(
            "link_coop_group: audio_offset module unavailable — leaving filename fallback"
        )
        detail = describe(exc)
        now = utcnow()
        for member in members:
            if member.id == anchor.id or member.sync_offset_source == "MANUAL":
                continue
            member.sync_json = _sync_record(
                anchor.id, {"outcome": "unavailable", "detail": detail}, now=now
            )
            session.add(member)
        return
    anchor_src = Path(anchor.original_path)
    for member in members:
        if member.id == anchor.id:
            continue
        if member.sync_offset_source == "MANUAL":
            continue  # manual nudge wins forever — never overwritten by AUDIO
        diag: dict = {}
        try:
            result = compute_sync_offset(
                anchor_src, Path(member.original_path), diag=diag
            )
        except Exception as exc:
            diag.update(outcome="error", detail=describe(exc))
            member.sync_json = _sync_record(anchor.id, diag)
            session.add(member)
            log.exception(
                "link_coop_group: compute_sync_offset failed for clip %s vs anchor %s "
                "— leaving filename fallback to serve",
                member.id,
                anchor.id,
            )
            continue
        now = utcnow()
        if result is None:
            member.sync_json = _sync_record(anchor.id, diag, now=now)
            session.add(member)
            continue
        offset_s, sharpness = result
        member.sync_offset_s = offset_s
        member.sync_offset_source = "AUDIO"
        member.sync_offset_at = now
        diag.update(outcome="audio", sharpness=sharpness)
        member.sync_json = _sync_record(anchor.id, diag, now=now)
        session.add(member)
        log.info(
            "link_coop_group: clip %s sync_offset_s=%.2f source=AUDIO sharpness=%.1f "
            "(anchor %s)",
            member.id,
            offset_s,
            sharpness,
            anchor.id,
        )


def _reset_audio_sync(clip: Clip) -> None:
    """Drop a clip's AUDIO-derived `sync_offset_s` (and `sync_json`). `sync_json`
    is cleared whenever `_reset_audio_sync` runs, which includes every member on a
    trim relink (`relink_after_trim`), not only a member leaving a group; the
    anchor and MANUAL members then have no sync_json until a later attempt writes
    one. An AUDIO offset is relative to that group's anchor and is meaningless
    outside it, and would be served verbatim if the clip later became a *new*
    group's anchor (which `_apply_audio_sync_offsets` skips, so nothing else
    would reset it). Clearing source lets the read-time filename fallback
    recompute. A MANUAL nudge is the user's and survives (matching the
    MANUAL-wins rule elsewhere).
    """
    if clip.sync_offset_source == "AUDIO":
        clip.sync_offset_s = None
        clip.sync_offset_source = None
        clip.sync_offset_at = None
    clip.sync_json = None


def _rebase_audio_sync(session: Session, survivors: list[Clip]) -> None:
    """Re-anchor a group's stored offsets after a member left, so the shared
    timeline still starts at 0. Stored offsets are group-relative (anchor = 0),
    so when the departed clip WAS the anchor every survivor keeps a positive
    offset, `app._timeline_offset_s` serves those stored values verbatim, and
    the synced player opens on that much dead space. Subtracting the smallest
    survivor offset from all of them restores a 0 anchor while preserving the
    sync the cross-correlation measured, because a rigid shift changes no
    pairwise distance — which is why this beats re-running
    `_apply_audio_sync_offsets`: that shells out to ffmpeg per member, and
    nothing about the audio changed. `source` stays AUDIO (the values are
    still that measurement, just re-anchored); `sync_offset_at` re-stamps
    because the stored number did change.

    Two shapes are deliberately left untouched, both early-returning before
    anything is written:
    * a survivor with no stored offset — it is on the read-time filename
      fallback, which re-derives its position from the *surviving* group, so
      the earliest-start survivor already resolves to 0 and there is no dead
      space to remove; shifting only its stored siblings would misalign them
      against it.
    * a survivor with a MANUAL offset — the user's nudge is never ours to move
      (the MANUAL-wins rule `_apply_audio_sync_offsets` and `_reset_audio_sync`
      both honour), and shifting only its AUDIO siblings would break their
      alignment to it. Such a group keeps its leading dead space until the user
      nudges again — the cheaper of the two wrongs, since relative sync is what
      makes the composed view watchable at all.
    """
    measured: list[tuple[Clip, float]] = []
    for m in survivors:
        if m.sync_offset_source != "AUDIO" or m.sync_offset_s is None:
            return
        measured.append((m, m.sync_offset_s))
    if not measured:
        return
    shift = min(offset for _m, offset in measured)
    if shift <= 0:
        return  # an offset-0 survivor is still anchoring the timeline
    for m, offset in measured:
        m.sync_offset_s = offset - shift
        m.sync_offset_at = utcnow()
        session.add(m)
    log.info(
        "_detach_from_group: re-based %d survivor offset(s) by -%.2fs (anchor left the group)",
        len(measured),
        shift,
    )


def _detach_from_group(session: Session, clip: Clip) -> None:
    """Clear a clip's now-invalid co-op membership. Called when live recompute
    shows the clip no longer belongs to its stored group — it went solo, or a
    re-tune of the overlap rule split its old pair. Without this the stale
    `coop_group_id` lingers, and `_synthesize_coop_copy` gathers its VLM frames
    by that FK (`WHERE coop_group_id == group.id`), so a dropped clip would leak
    into a later group that reuses the same row.

    Beyond clearing the clip's own FK it keeps the whole row honest: drops the
    clip from `member_clip_ids`, invalidates the group's synthesized copy (it
    describes a membership that no longer holds, so synthesis must re-run for
    whatever remains), and — if fewer than two members are left — disbands the
    group so the lone survivor isn't stranded pointing at a size-1 row, deleting
    the emptied row outright. When two or more members remain it re-bases their
    stored audio offsets (`_rebase_audio_sync`) so the shared timeline keeps a
    0 anchor even when the clip that left was the one holding it.
    """
    old_id = clip.coop_group_id
    if old_id is None:
        return
    clip.coop_group_id = None
    _reset_audio_sync(clip)
    session.add(clip)
    old = session.get(CoopGroup, old_id)
    if old is None:
        return
    remaining = [cid for cid in (old.member_clip_ids or []) if cid != clip.id]
    old.member_clip_ids = remaining
    old.title = None
    old.caption = None
    old.synthesized_at = None
    session.add(old)
    if len(remaining) < 2:
        for cid in remaining:
            m = session.get(Clip, cid)
            if m is not None and m.coop_group_id == old.id:
                m.coop_group_id = None
                _reset_audio_sync(m)
                session.add(m)
        old.member_clip_ids = []
        # Drop the now-empty row rather than leave an orphan, because every
        # reader reaches a group *through* a clip's `coop_group_id`
        # (`_synthesize_coop_copy`'s FK gather, export_slack's `session.get`,
        # link_coop_group's row reuse) and every FK pointing here was just
        # cleared — an empty row can only be re-found by id and re-adopted.
        session.delete(old)
    else:
        survivors = [c for c in (session.get(Clip, cid) for cid in remaining) if c is not None]
        _rebase_audio_sync(session, survivors)


def link_coop_group(
    session: Session, clip: Clip, settings: Settings | None = None
) -> CoopGroup | None:
    """Persist co-op membership once a same-moment partner is READY.

    Runs live `group_of`. Solo / ineligible → clear any now-stale membership and
    no-op (None). Two or more members → upsert a `CoopGroup`, set every member's
    `coop_group_id`, refresh `member_clip_ids`, and clear the FK on any member
    that left the group. A membership change also clears stored title/caption so
    synthesis re-runs. Also runs `_apply_audio_sync_offsets` (Phase 4) over the
    group, which may set non-anchor members' `sync_offset_s`/`source=AUDIO` in
    place — degrade-not-raise, never blocks the membership upsert. Caller
    commits. Returns the group or None.
    """
    found = group_of(session, clip, settings)
    if found is None:
        _detach_from_group(session, clip)
        return None
    _query_group_id, members = found
    member_ids = [m.id for m in members if m.id is not None]
    if clip.game_id is None:
        return None

    # Reuse an existing group already linked to any member (prefer the smallest
    # id if somehow split — consolidate onto one row).
    existing_ids = sorted({m.coop_group_id for m in members if m.coop_group_id is not None})
    group: CoopGroup | None = None
    if existing_ids:
        group = session.get(CoopGroup, existing_ids[0])

    if group is None:
        group = CoopGroup(game_id=clip.game_id, member_clip_ids=member_ids)
        session.add(group)
        session.flush()  # need group.id before setting FKs
    else:
        prev = set(group.member_clip_ids or [])
        new = set(member_ids)
        if prev != new:
            # Membership changed (third angle joined, or a re-tune dropped one) —
            # copy is stale.
            group.title = None
            group.caption = None
            group.synthesized_at = None
            group.member_clip_ids = member_ids
            session.add(group)
            # Clear the FK on any member that left, so it can't leak into this
            # group's FK-based synthesis query (`_synthesize_coop_copy`).
            for dropped_id in prev - new:
                dropped = session.get(Clip, dropped_id)
                if dropped is not None and dropped.coop_group_id == group.id:
                    dropped.coop_group_id = None
                    _reset_audio_sync(dropped)
                    session.add(dropped)

    for m in members:
        if m.coop_group_id != group.id:
            m.coop_group_id = group.id
            session.add(m)

    # Phase 4 audio auto-sync (coop-synced-player) — `members` is always >=2
    # READY clips here (group_of only returns non-None for groups of 2+, and
    # _eligible requires READY), matching the "once >=2 members are READY"
    # trigger. Degrade-not-raise; never blocks the FK linking above.
    _apply_audio_sync_offsets(session, members)

    log.info(
        "link_coop_group: group %s game %s members %s",
        group.id, clip.game_id, member_ids,
    )
    return group


def relink_after_trim(
    session: Session, clip: Clip, start_cut_s: float, settings: Settings | None = None
) -> None:
    """Re-measure a trimmed clip's co-op sync (clip-reanalyze 5.7), run after the
    trim's rebuild commit so `group_of` sees the new span. Caller commits.

    Re-measure, not shift: every old member's AUDIO offset is cleared, then
    `link_coop_group` re-derives membership from the new span and re-correlates
    against the trimmed sources. Clearing first is what makes that safe, because
    `_apply_audio_sync_offsets` skips the anchor, so a stale AUDIO value would
    otherwise survive on whichever member becomes the new anchor. The trimmed
    clip's own MANUAL offset gains `start_cut_s` (its start moved that much
    later); a partner's MANUAL value is left for the owner to re-nudge. When the
    clip leaves a group that still has 2+ members, one survivor of each live
    component is re-linked, because their AUDIO values were just cleared, only a
    link over THEIR group re-measures them, and a trimmed bridge member can split
    one chain into two groups."""
    old_gid = clip.coop_group_id
    old: dict[int, Clip] = {}
    if old_gid is not None:
        for m in session.exec(select(Clip).where(Clip.coop_group_id == old_gid)).all():
            if m.id is not None:
                old[m.id] = m
    found = group_of(session, clip, settings)
    if found is not None:
        old.update({m.id: m for m in found[1] if m.id is not None})
    assert clip.id is not None
    old.setdefault(clip.id, clip)
    for m in old.values():
        _reset_audio_sync(m)
        session.add(m)
    if clip.sync_offset_source == "MANUAL" and clip.sync_offset_s is not None:
        clip.sync_offset_s += start_cut_s
        clip.sync_offset_at = utcnow()
        session.add(clip)
    group = link_coop_group(session, clip, settings)
    now_linked = set(group.member_clip_ids or []) if group is not None else set()
    survivors = [m for cid, m in old.items() if cid != clip.id and cid not in now_linked]
    if len(survivors) < 2:
        return
    while survivors:
        first = survivors[0]
        survivor_group = link_coop_group(session, first, settings)
        done = set(survivor_group.member_clip_ids or []) if survivor_group is not None else set()
        survivors = [m for m in survivors[1:] if m.id not in done]


def reconcile_coop_groups(session: Session, settings: Settings | None = None) -> int:
    """One-shot: drop stored co-op memberships the current overlap rule no longer
    supports. Run once when the correlation rule changes (the proximity→overlap
    migration): a pair linked under the old ±120s window whose spans don't
    actually overlap (e.g. clips 261/262, a 95s gap) keeps its stored
    `coop_group_id` — nothing re-links existing rows, since the worker only links
    on a fresh READY transition — so `_synthesize_coop_copy` would still gather
    both by FK and spend a VLM call titling a non-group. This detaches every clip
    whose stored membership isn't part of a live overlap group. Idempotent;
    returns the number of clips detached. It only *removes* invalid memberships —
    a genuinely-overlapping set that was never linked is already served correctly
    by the read-time recompute (`moment_groups`/`group_of`), so there's nothing to
    create. Caller commits.
    """
    settings = settings or get_settings()
    clips = list(session.exec(select(Clip).where(Clip.status == ClipStatus.READY)).all())
    live_members = {
        cid
        for members in moment_groups(clips, settings).values()
        for cid in (m.id for m in members)
    }
    detached = 0
    for c in clips:
        if c.coop_group_id is not None and c.id not in live_members:
            _detach_from_group(session, c)
            detached += 1
    log.info("reconcile_coop_groups: detached %d clip(s) with invalidated membership", detached)
    return detached


def clear_unposted_group_copy(session: Session, group_id: int) -> None:
    """Drop a co-op group's cached title/caption when none of its members is
    posted yet, so post-time synthesis rewrites it from the members' current copy
    (a web title edit, app.update_clip; a landed reanalysis, clip_edit). Once a
    member is posted the group copy stays, matching the post already in the
    channel. The caller commits."""
    group = session.get(CoopGroup, group_id)
    if group is None or not (group.title or group.caption):
        return
    member_ids = list(session.exec(select(Clip.id).where(Clip.coop_group_id == group_id)))
    posted = session.exec(
        select(Export).where(
            Export.clip_id.in_(member_ids),  # ty: ignore[missing-attribute]
            Export.target == "slack",
            Export.status == ExportStatus.POSTED,
        )
    ).first()
    if posted is not None:
        return
    group.title = None
    group.caption = None
    group.synthesized_at = None
    session.add(group)


def maybe_synthesize_coop_copy(
    clip_id: int, *, settings: Settings | None = None
) -> None:
    """Synthesize group title+caption once every member has been detection-attempted.

    Runs after individual detect (worker + reconcile), and again at Slack group
    post time if copy is still missing. No-op when DGX is off, the clip has no
    same-moment partner, any member is still un-attempted, or copy already
    exists. Reuses detect.call_vlm; failure leaves title/caption null (post-time
    template fallback). Never raises into the worker or export path.
    """
    settings = settings or get_settings()
    if not settings.dgx_configured:
        return
    try:
        _synthesize_coop_copy(clip_id, settings)
    except Exception:
        log.exception("maybe_synthesize_coop_copy: unexpected failure for clip %s", clip_id)


def _member_signal_block(owner_tag: str, clip: Clip) -> str:
    dj = clip.detection_json or {}
    tags = dj.get("tags") or clip.ai_tags or []
    tags_str = ", ".join(str(t) for t in tags) if isinstance(tags, list) else ""
    lines = [
        f"### {owner_tag}'s angle (clip {clip.id})",
        # Stored columns first: a web-edited angle title must feed synthesis
        # (see export_slack._clip_view).
        f"title: {clip.title or dj.get('title') or ''}",
        f"caption: {clip.caption or dj.get('caption') or ''}",
        f"reason: {dj.get('reason') or ''}",
        f"tags: {tags_str}",
    ]
    transcript = dj.get("transcript")
    if transcript:
        lines.append(f"transcript: {transcript}")
    hud_facts = facts_block(clip.hud_events_json)
    if hud_facts:
        lines.append(hud_facts)
    return "\n".join(lines)


def _synthesize_coop_copy(clip_id: int, settings: Settings) -> None:
    # Lazy: detect must not import coop (would cycle through worker wiring).
    from .detect import build_messages, call_vlm, sample_frames
    from .dgx_http import session_key
    from .rg_bringup import warmup

    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            return
        group = session.get(CoopGroup, clip.coop_group_id) if clip.coop_group_id else None
        if group is None:
            group = link_coop_group(session, clip, settings)
            session.commit()
            if group is None:
                return
            # Re-load after commit so we hold a attached row with a stable id.
            group = session.get(CoopGroup, group.id)
        if group is None or group.title:
            return

        members = list(
            session.exec(select(Clip).where(Clip.coop_group_id == group.id)).all()
        )
        if len(members) < 2:
            return
        if any(m.detection_attempted_at is None for m in members):
            log.info(
                "maybe_synthesize_coop_copy: group %s incomplete (waiting on detection)",
                group.id,
            )
            return

        game = session.get(Game, group.game_id) if group.game_id else None
        game_name = game.name if game else "unknown"
        owners = {u.id: u for u in session.exec(select(User))}
        context_parts = [
            f"Game: {game_name}.",
            f"{len(members)} angles of the same real-world moment:",
            "",
        ]
        for m in sorted(members, key=_sort_key):
            owner = owners.get(m.owner_user_id)
            tag = owner.gamertag if owner else "unknown"
            context_parts.append(_member_signal_block(tag, m))
        context = "\n".join(context_parts)
        renditions = [
            (m.id, analysis_rendition_path(m, settings))  # source time (auto-editor)
            for m in members
        ]
        group_id = group.id

    prompt = _BUNDLED_COOP_PROMPT.read_text(encoding="utf-8")
    warmup(settings)  # a vision call too: see detect_clip
    with tempfile.TemporaryDirectory(prefix="kf-coop-") as tmp:
        # (path, ts) tuples across all angles — build_messages labels each frame
        # with its per-angle clip-relative time (harmless for group copy, which
        # doesn't reason about per-frame time). R2 signature change, no logic change.
        frames: list[tuple[Path, float]] = []
        for mid, rendition in renditions:
            if rendition is None or not rendition.is_file():
                continue
            dest = Path(tmp) / str(mid)
            dest.mkdir()
            frames.extend(sample_frames(rendition, _FRAMES_PER_ANGLE, dest))
        messages = build_messages(prompt, context, frames)
        raw = call_vlm(messages, settings, component="coop",
                       session_key=session_key("coop", group_id) if group_id is not None else None)

    if raw is None:
        log.warning("maybe_synthesize_coop_copy: group %s vlm failed — leaving copy null", group_id)
        return
    title = str(raw.get("title") or "").strip()
    caption = str(raw.get("caption") or "").strip()
    if not title:
        log.warning("maybe_synthesize_coop_copy: group %s empty title — leaving copy null", group_id)
        return

    with Session(engine) as session:
        group = session.get(CoopGroup, group_id)
        if group is None or group.title:
            return  # raced / already filled
        group.title = title
        group.caption = caption or None
        group.synthesized_at = utcnow()
        session.add(group)
        session.commit()
    log.info(
        "maybe_synthesize_coop_copy: group %s title=%r members=%s",
        group_id, title, [mid for mid, _ in renditions],
    )
