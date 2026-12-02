"""Auto editor: cut obvious junk off a clip's head and tail into an edited copy.

`plan_junk_cut` is the pure, game-agnostic junk rule over the HUD timeline's event
kinds (`down`, `deploy`, `black`, `kill`, `label`, `ribbon`; see `hud.timeline`);
`plan_for_record` adds the record-level guards; `run_auto_edit` is the never-raising
worker stage that plans, renders the copy through `process.process_span` and records
`clips.edit_json`, then `offer_proposal` attaches the verdict's story cut (the edit
adapter's `edit_proposal`) as a pending proposal, never applied automatically. The
source capture and `renditions/{id}.mp4` stay untouched: the copy
lives at `edited/{id}.mp4`, `web_rendition_path` points at it, and every analysis reader
goes through `analysis_rendition_path`. Every persisted boundary is source time;
`to_copy_time`/`to_source_time` are the only conversion between the two clocks.
Design and settled calls: `docs/todo/auto-editor.md`.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlmodel import Session, select

from .config import Settings, get_settings
from .db import engine
from .errors import describe, summarize
from .models import Clip, ClipStatus, Game, is_published, utcnow

log = logging.getLogger("squadcam.auto_edit")

EDIT_VERSION = 1

# The kept span must be at least this long, because a shorter clip is no longer a clip.
MIN_KEPT_S = 5.0
# A black-only sequence keeps this much before the gameplay resume; a dead-time head
# keeps this much before its last junk frame.
BLACK_MARGIN_S = 0.5
DEAD_TIME_MARGIN_S = 0.5
# A trailing death is cut only when the down starts at least this long before the clip's
# end, and the cut keeps this much after the down for a reaction.
TAIL_MIN_S = 3.0
TAIL_KEEP_AFTER_DOWN_S = 2.5
# The first black/deploy span after a down must start within this long of the down's
# end, because the killcam sits between them (307: 1.75 s; BF6 killcams run ~5 s).
KILLCAM_MAX_S = 12.0
# Banner texts that only report a death (`REDFOX13 DOWNED`, `<name> DEAD`: the suffix
# kind, hud/games.py `banner_suffixes`). Only these pass after the owner's last down;
# any other stakes banner (SQUAD WIPE, VICTORY IS IMMINENT …) may be the payoff, so it
# blocks the trailing-death cut (precision over recall).
DEATH_BANNER_SUFFIXES = (" DOWNED", " DEAD")
# Consecutive black/deploy spans this close together are one between-lives block
# (294's deploy map reads as two spans 1.5 s apart at 4 fps, 2.0 s at 2 fps).
CHAIN_GAP_S = 2.5
# A dead-time head (no down) must start within this long of t = 0.
HEAD_START_MAX_S = 1.0
# A story proposal is offered only when an edge differs from the junk cut (or the
# whole clip) by more than this, because a smaller difference is not worth a click.
PROPOSAL_MIN_DIFF_S = 2.0
# A proposed boundary within this long of a HUD event's start or end moves onto it
# (detect imports this as its snap distance), because Pass-1 frame labels are
# centre-of-bin estimates (±2.8 s on 45 s). It is also how far a proposal's best frame
# may sit outside its span: a snapped edge can land this far from the model's number
# (296's "to the end" 45.3 lands on 45.0, its best frame is 45.1); render_copy then
# recuts the poster at the nearest span edge.
BEST_FRAME_TOLERANCE_S = 1.0
# Edges this close to the clip's own are rounding, not a cut (keep_end is stored to
# 3 decimals, duration_s is not).
SPAN_EPSILON_S = 0.05
# The HUD stage samples at 2 fps by default (`SQUADCAM_HUD_FPS`).
DEFAULT_FRAME_INTERVAL_S = 0.5

_JUNK_SPANS = ("black", "deploy")

Event = dict[str, Any]


@dataclass(frozen=True)
class JunkCut:
    """A cut to make: keep [keep_start, keep_end] of the source timeline."""

    keep_start: float
    keep_end: float
    duration_s: float
    reasons: tuple[str, ...]

    @property
    def head_cut_s(self) -> float:
        return self.keep_start

    @property
    def tail_cut_s(self) -> float:
        return max(0.0, self.duration_s - self.keep_end)


class ClipChanged(LookupError):
    """The clip was deleted, or its id reused by a new ingest, while its copy rendered."""


@dataclass(frozen=True)
class NoCut:
    """No cut, and why (the `edit_json.skipped` value); `hud_error` names the HUD
    record's own error behind a `hud_error` skip (`hud_timeout`, …)."""

    reason: str
    hud_error: str | None = None


@dataclass(frozen=True)
class Proposal:
    """A story cut to offer the owner: keep [keep_start, keep_end] of the source."""

    keep_start: float
    keep_end: float
    story: str
    story_type: str | None


@dataclass(frozen=True)
class _Sequence:
    end: float  # last junk frame
    keep_start: float
    reasons: tuple[str, ...]


def _end(e: Event) -> float:
    end = e.get("t_end")
    return float(end) if end is not None else float(e["t"])


def _alive(e: Event) -> bool:
    """Evidence the owner is playing: their own new kill line, or a label/ribbon."""
    kind = e.get("kind")
    if kind == "kill":
        return bool(e.get("owner_killer")) and not e.get("pre_existing")
    return kind in ("label", "ribbon")


def _chain(spans: list[Event], i: int, events: list[Event]) -> list[Event]:
    """Spans from `i` on that form one between-lives block: each starts within
    CHAIN_GAP_S of the previous one's end, with no down or alive event between them."""
    chain = [spans[i]]
    for nxt in spans[i + 1:]:
        prev_end = _end(chain[-1])
        if nxt["t"] - prev_end > CHAIN_GAP_S + 1e-6:
            break
        if any(prev_end < e["t"] < nxt["t"] and (e.get("kind") == "down" or _alive(e))
               for e in events):
            break
        chain.append(nxt)
    return chain


def _keep_start(chain: list[Event], interval: float) -> tuple[float, tuple[str, ...]]:
    """`keep_start` for a block that ends in a gameplay resume: the start of its last
    deploy span with no margin (the deploy preview can hold the story's first beat),
    else resume − 0.5 s for a black-only block. A black flash after the deploy screen is
    the hand-over into gameplay, so a block with any deploy span counts as ending in
    deploy."""
    deploys = [s for s in chain if s["kind"] == "deploy"]
    if deploys:
        return float(deploys[-1]["t"]), ("deploy_screen",)
    resume = _end(chain[-1]) + interval
    return max(0.0, resume - BLACK_MARGIN_S), ("black_screen",)


def _head_sequences(events: list[Event], duration: float, interval: float) -> list[_Sequence]:
    """Every complete between-lives block: a dead-time head from t = 0, and each `down`
    followed (after its killcam) by black/deploy spans and then gameplay. A `down` with
    no black or deploy after it is a revive, or a trailing death, never a head block.
    A block with no `deploy` span is complete only when the owner's own play (`_alive`)
    follows it, because a black frame alone (a killcam fade with the deploy screen
    unread, a dark scene) never affirms a respawn, while the deploy screen does."""
    spans = sorted((e for e in events if e.get("kind") in _JUNK_SPANS), key=lambda e: e["t"])
    downs = sorted((e for e in events if e.get("kind") == "down"), key=lambda e: e["t"])
    out: list[_Sequence] = []

    def complete(chain: list[Event]) -> bool:
        end = _end(chain[-1])
        if end + interval >= duration - 1e-6:
            return False
        return (any(s["kind"] == "deploy" for s in chain)
                or any(e["t"] > end and _alive(e) for e in events))

    if spans and spans[0]["t"] <= HEAD_START_MAX_S and not any(
        d["t"] <= spans[0]["t"] for d in downs
    ):
        chain = _chain(spans, 0, events)
        if complete(chain):
            end = _end(chain[-1])
            kinds = {s["kind"] for s in chain}
            reasons = ("dead_time",) + (("deploy_screen",) if "deploy" in kinds else ())
            out.append(_Sequence(end, max(0.0, end - DEAD_TIME_MARGIN_S), reasons))

    for k, down in enumerate(downs):
        down_end = _end(down)
        next_down = downs[k + 1]["t"] if k + 1 < len(downs) else float("inf")
        first = next(
            (i for i, s in enumerate(spans) if s["t"] >= down["t"] and s["t"] < next_down), None
        )
        if first is None:
            continue
        start = spans[first]["t"]
        if start - down_end > KILLCAM_MAX_S + 1e-6:
            continue
        if any(down_end < e["t"] < start and _alive(e) for e in events):
            continue  # revived and played on before this black/deploy
        chain = _chain(spans, first, events)
        if not complete(chain):
            continue  # junk to the end of the clip: the tail rule's case
        keep, reasons = _keep_start(chain, interval)
        out.append(_Sequence(_end(chain[-1]), keep, ("previous_life", *reasons)))
    return out


def _tail_down(events: list[Event], duration: float, interval: float) -> Event | None:
    """The last `down` when only its card, black screens, death banners or other players'
    kill lines follow it to the clip's end, it starts at least TAIL_MIN_S before the end, and the
    life affirmatively ended: the down runs to the clip's end, or a `black` span (the
    killcam's hand-over) follows it. A down that ends mid-clip with nothing after it is
    a revive, because a revived owner shows the down and plays on. A banner counts as
    following the down when it is still showing on the down's first frame (it starts on
    that frame, or earlier and runs to it), because the stakes it shows are the same."""
    downs = [e for e in events if e.get("kind") == "down"]
    if not downs:
        return None
    last = max(downs, key=lambda e: e["t"])
    after = [e for e in events if e is not last and (
        e["t"] > last["t"] or (e.get("kind") == "banner" and _end(e) >= last["t"] - 1e-6))]
    for e in after:
        kind = e.get("kind")
        # A death banner (`REDFOX13 DOWNED` while the owner is dead) is never the owner's
        # play (see `_alive`), so it never keeps a dead life; see DEATH_BANNER_SUFFIXES.
        if kind == "black" or (kind == "kill" and not _alive(e)):
            continue
        if kind == "banner" and str(e.get("text", "")).endswith(DEATH_BANNER_SUFFIXES):
            continue
        return None
    if duration - last["t"] < TAIL_MIN_S - 1e-6:
        return None
    to_the_end = _end(last) + interval >= duration - 1e-6
    black_after = any(e.get("kind") == "black" and e["t"] >= _end(last) - 1e-6 for e in after)
    return last if to_the_end or black_after else None


def plan_junk_cut(
    events: list[Event],
    duration_s: float | None,
    verdict: dict | None,
    *,
    frame_interval_s: float = DEFAULT_FRAME_INTERVAL_S,
) -> JunkCut | NoCut:
    """The junk rule: a `JunkCut`, or a `NoCut` naming why. Pure and game-agnostic (it
    reads event kinds, never names).

    Head: a previous life is `down` → optional killer card → at least one `black` or
    `deploy` span → gameplay resume (a black-only block needs the owner's own play after
    it); the cut anchors on the last complete block wherever it ends, and everything
    before it goes, its alive part included. A head of `deploy`/`black` from t = 0 with
    no `down` is dead time, cut at its last junk frame − 0.5 s. Tail: a last
    `down` followed only by card/black/other players' kill lines for ≥ 3 s to the end is
    cut at down + 2.5 s, when the down runs to the end or a black span follows it.

    Guards, any one of which means no cut at all (never a smaller cut): a kept span under
    5 s; the verdict's `best_frame_ts` missing, not finite, or outside the kept span. A
    late block is no guard (294's earlier lives hold nothing, and its story is on the
    deploy preview the deploy-start cut keeps). The verdict's `segments` gate nothing, because
    Pass-1 segments narrate the whole clip, junk included (307: "0–8 s goes down"), so
    any overlap test on them blocks every real cut."""
    if not duration_s or duration_s <= 0:
        return NoCut("no_duration")
    duration = float(duration_s)
    events = sorted(events or [], key=lambda e: e["t"])

    head = _head_sequences(events, duration, frame_interval_s)
    anchor = max(head, key=lambda s: s.end) if head else None
    keep_start = anchor.keep_start if anchor else 0.0
    reasons: list[str] = list(anchor.reasons) if anchor else []

    keep_end = duration
    tail = _tail_down(events, duration, frame_interval_s)
    if tail is not None and tail["t"] > keep_start:
        keep_end = float(tail["t"]) + TAIL_KEEP_AFTER_DOWN_S
        reasons.append("trailing_death")

    if keep_start <= 0.0 and keep_end >= duration:
        return NoCut("no_junk")
    if keep_end - keep_start < MIN_KEPT_S:
        return NoCut("kept_too_short")

    verdict = verdict or {}
    best = _finite_ts(verdict.get("best_frame_ts"))
    if best is None:
        return NoCut("no_best_frame_ts")
    # Inside the kept span, which also rejects a best frame outside the clip itself.
    if not keep_start <= best <= keep_end:
        return NoCut("best_frame_in_cut")

    return JunkCut(round(keep_start, 3), round(keep_end, 3), duration, tuple(reasons))


def plan_for_record(
    record: dict | None, duration_s: float | None, verdict: dict | None
) -> JunkCut | NoCut:
    """`plan_junk_cut` over a stored `hud_events_json` record, skipping a missing,
    errored (a timeout included: its events stop early) or other-version record."""
    from .hud.timeline import RECORD_VERSION

    if not record:
        return NoCut("hud_missing")
    if record.get("error"):
        return NoCut("hud_error", str(record["error"]))
    if record.get("version") != RECORD_VERSION:
        return NoCut("hud_version")
    fps = record.get("fps")
    interval = 1.0 / float(fps) if fps else DEFAULT_FRAME_INTERVAL_S
    return plan_junk_cut(record.get("events") or [], duration_s, verdict,
                         frame_interval_s=interval)


# --- the two clocks ------------------------------------------------------------


def live_copy(clip: Clip) -> bool:
    """The clip is served from an edited copy right now."""
    edit = clip.edit_json or {}
    return bool(edit.get("copy_path")) and clip.web_rendition_path == edit.get("copy_path")


def head_cut_s(clip: Clip) -> float:
    """Seconds the served copy starts after the source (0 without a live copy)."""
    return float((clip.edit_json or {}).get("keep_start") or 0.0) if live_copy(clip) else 0.0


def served_duration_s(clip: Clip) -> float | None:
    """The served file's duration: the copy's when one is live, else the source's.
    `clips.duration_s` itself stays the source's, because co-op grouping and the audio
    offsets are measured between sources."""
    if live_copy(clip):
        copy_duration = (clip.edit_json or {}).get("copy_duration_s")
        if copy_duration:
            return float(copy_duration)
    return clip.duration_s


def edit_view(clip: Clip) -> dict | None:
    """The clip JSON's `edit` (source-time boundaries), or None when nothing was cut or
    proposed (no record, a tombstone, an error). `live` says a copy is being served
    (Undo is on offer); `trimmed_text` and `proposal_span` are the display strings the
    DM card shows too, formatted here so the two surfaces never differ."""
    edit = clip.edit_json or {}
    if "keep_start" not in edit and "proposal" not in edit:
        return None
    view = {key: edit.get(key) for key in ("keep_start", "keep_end", "reasons", "mode",
                                           "proposal")}
    view |= {"live": live_copy(clip), "trimmed_text": trimmed_text(clip),
             "proposal_span": proposal_span(clip), "undo_to": undo_to(clip)}
    return view


def undo_to(clip: Clip) -> str | None:
    """Where Undo of the live copy goes: "junk" when an applied story cut replaced a
    junk cut (`edit_json.junk`, D2), "whole" for any other live copy, None when no copy
    is live. Two levels: after the junk cut is restored, its own Undo goes to "whole"."""
    if not live_copy(clip):
        return None
    edit = clip.edit_json or {}
    return "junk" if edit.get("mode") == "proposal" and isinstance(edit.get("junk"), dict) \
        else "whole"


# The DM card's and clip page's words for each junk-rule reason (plan_junk_cut).
_REASON_WORDS = {
    "previous_life": "previous life",
    "deploy_screen": "deploy screen",
    "black_screen": "black screen",
    "dead_time": "dead time",
    "trailing_death": "trailing death",
    "story": "story cut",
}


def _clock(t: float) -> str:
    """m:ss, minutes unpadded ("0:11"), rounding the total once like the frontend's
    formatDuration."""
    total = max(0, round(t))
    return f"{total // 60}:{total % 60:02d}"


def trimmed_text(clip: Clip) -> str | None:
    """ "Trimmed 0:00–0:11: previous life, deploy screen" while a copy is live: the
    removed spans in source time (what was cut from the original), then why. None
    without a live copy."""
    if not live_copy(clip):
        return None
    edit = clip.edit_json or {}
    start, end = float(edit.get("keep_start") or 0.0), float(edit.get("keep_end") or 0.0)
    duration = float(clip.duration_s or end)
    spans = []
    if start > 0:
        spans.append(f"{_clock(0)}–{_clock(start)}")
    # A tail cut, not the rounding of keep_end to 3 decimals (45.408 of 45.408229).
    if duration - end > SPAN_EPSILON_S:
        spans.append(f"{_clock(end)}–{_clock(duration)}")
    words = [_REASON_WORDS.get(r, str(r).replace("_", " ")) for r in edit.get("reasons") or []]
    text = f"Trimmed {' and '.join(spans)}" if spans else "Trimmed"
    return f"{text}: {', '.join(words)}" if words else text


def offerable_proposal(clip: Clip) -> dict | None:
    """The pending proposal while it can still be applied, else None. A manual trim or
    undo-trim (`clear_edit`, `cleared_at`) moved the source's time origin under the
    proposal's source-time span, so from then on it is kept only as a label."""
    edit = clip.edit_json or {}
    proposal = edit.get("proposal")
    if (not isinstance(proposal, dict) or proposal.get("decision") != "pending"
            or proposal.get("undone_at") or edit.get("cleared_at")):
        return None
    return proposal


def proposal_span(clip: Clip) -> str | None:
    """ "0:35–0:45": the pending proposal's span as the viewer sees it on the player,
    so in copy time while a copy is live (`to_copy_time`); a start before the copy's
    own start shows as 0:00. None when no proposal is on offer (`offerable_proposal`)."""
    proposal = offerable_proposal(clip)
    if proposal is None:
        return None
    start = to_copy_time(clip, float(proposal["keep_start"]))
    end = to_copy_time(clip, float(proposal["keep_end"]))
    return f"{_clock(start)}–{_clock(end)}"


def to_copy_time(clip: Clip, t: float) -> float:
    """Source time to the served copy's time (identity without a live copy)."""
    return t - head_cut_s(clip)


def to_source_time(t: float, head_cut: float) -> float:
    """The served copy's time to source time, given the head cut of the copy the time was
    read on (`head_cut_s(clip)` now, or the value pinned when a note was typed)."""
    return t + head_cut


def _finite_ts(value: object) -> float | None:
    """A verdict timestamp as a float, or None for anything not a finite real number
    (missing, bool, NaN, inf, a string)."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return float(value)


def analysis_rendition_path(clip: Clip, settings: Settings | None = None) -> Path | None:
    """The rendition every analysis reader uses: the untouched `renditions/{id}.mp4`
    when an edited copy is being served, because verdict, HUD and co-op times are all
    source time; otherwise `web_rendition_path` as before."""
    if not clip.web_rendition_path:
        return None
    if live_copy(clip):
        settings = settings or get_settings()
        return settings.renditions_dir / f"{clip.id}.mp4"
    return Path(clip.web_rendition_path)


# --- the copy --------------------------------------------------------------------


def poster_under_media_root(thumbnail: Path, clip_id: int, settings: Settings) -> bool:
    """Whether a poster write to `thumbnail` stays under `settings.media_root`; logs a
    WARNING when it doesn't. `thumbnail_path` is a stored absolute string, so a dev DB
    copied from prod points every clip at the LIVE media root, and a recut there would
    overwrite a prod poster (AGENTS.md: media paths must resolve under SQUADCAM_MEDIA_ROOT)."""
    if thumbnail.resolve().is_relative_to(settings.media_root.resolve()):
        return True
    log.warning("clip %s poster %s is outside the media root %s; not writing it", clip_id,
                thumbnail, settings.media_root)
    return False


def _recut_poster(rendition: Path, thumbnail: Path | None, duration: float,
                  at: float | None, clip_id: int, settings: Settings) -> None:
    from .process import cut_thumbnail

    if thumbnail is None or at is None or not poster_under_media_root(thumbnail, clip_id,
                                                                      settings):
        return
    try:
        cut_thumbnail(rendition, thumbnail, duration, at=at)
    except Exception:
        log.warning("auto_edit: clip %s poster recut failed; keeping the old one", clip_id,
                    exc_info=True)


def render_copy(
    clip_id: int,
    start_s: float,
    end_s: float,
    *,
    mode: str,
    reasons: list[str] | tuple[str, ...],
    settings: Settings | None = None,
    proposal_update: dict | None = None,
) -> dict:
    """Render the copy of [start_s, end_s] (source time), recut the poster onto the
    verdict's `best_frame_ts` when it lies inside the span (within
    BEST_FRAME_TOLERANCE_S, clamped onto the span's edge), and record `edit_json` and
    repoint `web_rendition_path` in one commit. Raises on a render failure, leaving the
    clip untouched. Keeps an existing `proposal` and its decision. Raises `ClipChanged`,
    with the copy removed and nothing written, when the clip is gone, no longer READY,
    or its `original_filename` changed during the render (a delete plus an id reused by
    ingest), because the copy is of the old clip. An applied story cut (mode "proposal")
    over a live junk cut keeps that cut as `junk`, so Undo can go back to it (D2);
    `proposal_update` is merged into the kept proposal in the same commit (undo_copy's
    `undone_*` stamp). No "seen" re-check is needed at
    commit: an automatic cut runs only before publication (D4), and the worker publishes
    on the same serial thread after this stage returns, so nobody can see the clip
    during the encode."""
    from .process import process_span

    settings = settings or get_settings()
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise ClipChanged(f"clip {clip_id} vanished before rendering its copy")
        filename = clip.original_filename

    def _check(clip: Clip | None) -> Clip:
        if clip is None or clip.status != ClipStatus.READY or clip.original_filename != filename:
            made.rendition_path.unlink(missing_ok=True)
            raise ClipChanged(f"clip {clip_id} changed while rendering its copy")
        return clip

    made = process_span(clip_id, start_s, end_s, settings)
    with Session(engine) as session:
        clip = _check(session.get(Clip, clip_id))
        duration = float(clip.duration_s or end_s)
        best = _finite_ts((clip.detection_json or {}).get("best_frame_ts"))
        thumbnail = Path(clip.thumbnail_path) if clip.thumbnail_path else None
    if (best is not None
            and start_s - BEST_FRAME_TOLERANCE_S <= best <= end_s + BEST_FRAME_TOLERANCE_S):
        # A best frame just past a snapped edge recuts at that edge (offer_proposal).
        at = min(max(float(best), start_s), end_s) - start_s
        _recut_poster(made.rendition_path, thumbnail, made.duration_s, at, clip_id, settings)

    with Session(engine) as session:
        clip = _check(session.get(Clip, clip_id))
        prior = clip.edit_json or {}
        edit: dict[str, Any] = {
            "version": EDIT_VERSION,
            "mode": mode,
            "keep_start": round(start_s, 3),
            "keep_end": round(end_s, 3),
            "head_cut_s": round(start_s, 3),
            "tail_cut_s": round(max(0.0, duration - end_s), 3),
            "reasons": list(reasons),
            "copy_path": str(made.rendition_path),
            "copy_duration_s": made.duration_s,
            **({"copy_process": made.process} if made.process is not None else {}),
            "applied_at": utcnow().isoformat(),
        }
        if prior.get("proposal") is not None:
            edit["proposal"] = {**prior["proposal"], **(proposal_update or {})}
        # An earlier Undo of a junk copy and who made it (D3) stay as the label.
        edit |= {key: prior[key] for key in ("undone_at", "undone_by", "undone_source")
                 if key in prior}
        if mode == "proposal":
            if prior.get("mode") == "auto" and live_copy(clip):
                edit["junk"] = {key: prior.get(key) for key in (
                    "keep_start", "keep_end", "head_cut_s", "tail_cut_s", "reasons",
                    "applied_at")}
            elif isinstance(prior.get("junk"), dict):
                edit["junk"] = prior["junk"]
        clip.edit_json = edit
        clip.web_rendition_path = str(made.rendition_path)
        session.add(clip)
        session.commit()
    log.info("auto_edit: clip %s kept %.2f–%.2f s (%s) as %s", clip_id, start_s, end_s,
             ", ".join(reasons), made.rendition_path.name)
    return edit


def _unlink_copy(copy: Path, clip_id: int, settings: Settings) -> None:
    """Delete an edited copy, only at its own `edited/{clip_id}.mp4`, because
    `edit_json.copy_path` is a stored string and must never reach another file."""
    own = settings.edited_dir / f"{clip_id}.mp4"
    if copy.resolve() != own.resolve():
        log.warning("auto_edit: clip %s copy_path %s is not %s; not deleting it", clip_id,
                    copy, own)
        return
    copy.unlink(missing_ok=True)


def undo_copy(
    clip_id: int,
    settings: Settings | None = None,
    *,
    by: int | None = None,
    source: str | None = None,
) -> dict | None:
    """Undo the live copy. An applied story cut that replaced a junk cut goes back to
    the junk cut (D2, Devon 2026-10-15): the junk span is re-rendered as mode "auto",
    `junk` dropped and `proposal.undone_at` stamped, so the next Undo goes to the whole
    clip; a render failure raises before anything commits, so the story copy stays
    live and the request can be retried. The one exception: `process_span` swaps the
    new render over `edited/{id}.mp4` before `render_copy`'s commit, so a DB failure at
    that commit serves the junk span under the story cut's record until the Retry
    re-renders it and commits. Any other copy: serve the untouched rendition
    again (repoint `web_rendition_path`, delete the copy, recut the poster at the
    verdict's `best_frame_ts`, set `undone_at`, and `proposal.undone_at` when the copy
    was a story cut). Either way the proposal stays accepted and is never offered again
    (Q4). Who clicked (D3: `by`, a `User.id`, and `source`) is stamped beside the undone
    time: `proposal.undone_by`/`undone_source` for a story copy, top-level
    `undone_by`/`undone_source` for a junk copy. Returns the new `edit_json`, or None
    when there was no live copy."""
    settings = settings or get_settings()
    rendition = settings.renditions_dir / f"{clip_id}.mp4"
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None or not live_copy(clip):
            return None
        edit = dict(clip.edit_json or {})
        now = utcnow().isoformat()
        story = edit.get("mode") == "proposal" and isinstance(edit.get("proposal"), dict)
        junk = edit.get("junk") if story else None
        if not isinstance(junk, dict):
            copy = Path(edit["copy_path"])
            edit.update({"mode": None, "copy_path": None, "copy_duration_s": None,
                         "undone_at": now})
            edit.pop("copy_process", None)
            edit.pop("junk", None)
            if story:
                edit["proposal"] = {**edit["proposal"], "undone_at": now, "undone_by": by,
                                    "undone_source": source}
            else:
                edit.update({"undone_by": by, "undone_source": source})
            clip.edit_json = edit
            clip.web_rendition_path = str(rendition)
            best = _finite_ts((clip.detection_json or {}).get("best_frame_ts"))
            thumbnail = Path(clip.thumbnail_path) if clip.thumbnail_path else None
            duration = float(clip.duration_s or 0.0)
            session.add(clip)
            session.commit()
    if not isinstance(junk, dict):
        _unlink_copy(copy, clip_id, settings)
        if best is not None and duration > 0:
            _recut_poster(rendition, thumbnail, duration, best, clip_id, settings)
        log.info("auto_edit: clip %s copy undone", clip_id)
        return edit
    restored = render_copy(clip_id, float(junk["keep_start"]), float(junk["keep_end"]),
                           mode="auto", reasons=list(junk.get("reasons") or []),
                           settings=settings,
                           proposal_update={"undone_at": now, "undone_by": by,
                                            "undone_source": source})
    log.info("auto_edit: clip %s story cut undone back to the junk cut", clip_id)
    return restored


def clear_edit(clip_id: int, settings: Settings | None = None) -> dict | None:
    """A manual trim or undo-trim wins over the auto edit: delete the copy, serve
    `renditions/{id}.mp4` again (trim._rebuild then re-makes it from the changed
    source), and set `mode`/`copy_path` null and `cleared_at`, keeping `proposal` and
    its decision so the label survives. Called before the rebuild, so the clip never
    points at a deleted copy. Never nulls `edit_json`; a tombstone, an error record or
    an already-cleared record is left alone. Returns the new `edit_json`, or None when
    there was nothing to clear."""
    settings = settings or get_settings()
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            return None
        edit = dict(clip.edit_json or {})
        if edit.get("cleared_at") or ("keep_start" not in edit and "proposal" not in edit):
            return None
        copy = Path(edit["copy_path"]) if edit.get("copy_path") else None
        if live_copy(clip):
            clip.web_rendition_path = str(settings.renditions_dir / f"{clip_id}.mp4")
        edit.update({"mode": None, "copy_path": None, "copy_duration_s": None,
                     "cleared_at": utcnow().isoformat()})
        edit.pop("copy_process", None)
        edit.pop("junk", None)  # the trim moved the source under its span too
        clip.edit_json = edit
        session.add(clip)
        session.commit()
    if copy is not None:
        _unlink_copy(copy, clip_id, settings)
    log.info("auto_edit: clip %s edit cleared by a manual trim", clip_id)
    return edit


# --- the story proposal --------------------------------------------------------------


def offer_proposal(clip: Clip, window: tuple[float, float] | None = None) -> Proposal | None:
    """The verdict's story cut as a proposal, or None. Offered only when the model is
    `sure`, the kept span is at least MIN_KEPT_S, and an edge differs from the junk
    cut (the live copy's span, else the whole clip) by more than PROPOSAL_MIN_DIFF_S.
    A co-op `window` (`group_window`) widens the span to cover it first, so the synced
    player never loses the shared moment; over a live junk cut the span is then clamped
    into the junk cut's kept span, so a proposal never brings junk back. The verdict's
    finite `best_frame_ts` must lie inside the final span, give or take
    BEST_FRAME_TOLERANCE_S. Pure: reads `detection_json.edit_proposal`
    (source time, already clamped and snapped by detect.validate_verdict) and
    `edit_json`."""
    raw = (clip.detection_json or {}).get("edit_proposal")
    if not isinstance(raw, dict) or raw.get("edit_confidence") != "sure":
        return None
    start, end = raw.get("keep_start"), raw.get("keep_end")
    if not all(isinstance(v, int | float) and not isinstance(v, bool) for v in (start, end)):
        return None
    start, end = float(start), float(end)
    if window is not None:
        start, end = min(start, window[0]), max(end, window[1])
    edit = clip.edit_json or {}
    if edit.get("mode") == "auto":
        # Clamped into the live junk cut (itself already widened to the co-op window),
        # because Apply renders the proposal's span and would otherwise restore the junk.
        start = max(start, float(edit["keep_start"]))
        end = min(end, float(edit["keep_end"]))
    if end - start < MIN_KEPT_S:
        return None
    # The affirmative gate the junk rule uses: the verdict's best frame must be inside
    # the kept span (within the snap tolerance), because otherwise the story cut drops
    # the moment and the served poster is a frame the copy doesn't contain.
    best = _finite_ts((clip.detection_json or {}).get("best_frame_ts"))
    if (best is None
            or not start - BEST_FRAME_TOLERANCE_S <= best <= end + BEST_FRAME_TOLERANCE_S):
        return None
    if edit.get("mode"):
        base = (float(edit["keep_start"]), float(edit["keep_end"]))
    else:
        base = (0.0, float(clip.duration_s or end))
    if (abs(start - base[0]) <= PROPOSAL_MIN_DIFF_S
            and abs(end - base[1]) <= PROPOSAL_MIN_DIFF_S):
        return None
    return Proposal(round(start, 3), round(end, 3), str(raw.get("story") or ""),
                    raw.get("story_type"))


def _attach_proposal(clip_id: int, window: tuple[float, float] | None = None) -> dict | None:
    """Write `offer_proposal`'s answer into `edit_json.proposal` with decision
    "pending" (`mode` null when no junk cut ran). Leaves an existing proposal and its
    decision alone. Returns the new `edit_json`, or None when nothing was offered."""
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None or "proposal" in (clip.edit_json or {}):
            return None
        proposal = offer_proposal(clip, window)
        if proposal is None:
            return None
        edit: dict[str, Any] = {"version": EDIT_VERSION, "mode": None, **(clip.edit_json or {})}
        edit["proposal"] = {
            "keep_start": proposal.keep_start, "keep_end": proposal.keep_end,
            "story": proposal.story, "story_type": proposal.story_type,
            "decision": "pending",
        }
        clip.edit_json = edit
        session.add(clip)
        session.commit()
    log.info("auto_edit: clip %s story cut proposed %.2f–%.2f s", clip_id,
             proposal.keep_start, proposal.keep_end)
    return edit


# --- co-op ------------------------------------------------------------------------


def _group_members(session: Session, clip: Clip) -> list[Clip]:
    """Every clip in `clip`'s co-op group (itself included), or [] when ungrouped."""
    if clip.coop_group_id is None:
        return []
    return list(session.exec(select(Clip).where(Clip.coop_group_id == clip.coop_group_id)).all())


def group_window(clip: Clip, members: list[Clip]) -> tuple[float, float] | None:
    """The group's shared overlap window in `clip`'s own (source) time, clamped to
    `[0, duration_s]`, or None when the angles share no span. Each member sits on the
    group timeline the way the synced player places it (app._timeline_offset_s): a
    stored MANUAL/AUDIO `sync_offset_s` wins, else its `capture_time_utc − duration_s`
    start against the earliest one (`coop.group_timeline_starts`); offsets are source
    time, so an edited copy's head cut plays no part."""
    from .coop import group_timeline_starts

    starts = group_timeline_starts(members)
    if not starts or clip.id not in starts or not clip.duration_s:
        return None
    anchor = min(starts.values())
    spans: dict[int, tuple[float, float]] = {}
    for m in members:
        if m.id is None or m.id not in starts or not m.duration_s:
            continue
        if m.sync_offset_source in ("MANUAL", "AUDIO") and m.sync_offset_s is not None:
            offset = float(m.sync_offset_s)
        else:
            offset = max(0.0, (starts[m.id] - anchor).total_seconds())
        spans[m.id] = (offset, offset + float(m.duration_s))
    lo = max(a for a, _ in spans.values())
    hi = min(b for _, b in spans.values())
    if hi <= lo:
        return None
    own = spans[clip.id][0]
    duration = float(clip.duration_s)
    start, end = max(0.0, lo - own), min(duration, hi - own)
    return (round(start, 3), round(end, 3)) if end > start else None


def clamp_to_window(plan: JunkCut, window: tuple[float, float]) -> JunkCut | NoCut:
    """Widen a junk cut so its kept span covers the co-op window, because the synced
    player shows every angle of the shared moment; the edges beyond the window stay this
    angle's own. A cut the clamp removes entirely is `NoCut("coop_window")`."""
    keep_start = min(plan.keep_start, window[0])
    keep_end = max(plan.keep_end, window[1])
    if keep_start <= 0.0 and keep_end >= plan.duration_s:
        return NoCut("coop_window")
    reasons = tuple(r for r in plan.reasons
                    if (r != "trailing_death" or keep_end < plan.duration_s)
                    and (r == "trailing_death" or keep_start > 0.0))
    return JunkCut(round(keep_start, 3), round(keep_end, 3), plan.duration_s, reasons)


# --- the stage ---------------------------------------------------------------------


# Tombstones that are not final: a degraded verdict (`no_verdict`) or a missing HUD
# log (`hud_missing`) can be fixed by a later stage run, so the stage re-evaluates such
# a clip when it runs again (worker._finish_unpublished after a held retry), and may
# still cut it while it is unpublished. On a published clip the re-evaluation writes the
# final `published` instead (D4). Every other tombstone, an error record and a real cut
# stay final; the legacy `already_dmed`/`owner_seen` tombstones (before the publish
# gate) are final too.
REEVALUATE_SKIPS = frozenset({"no_verdict", "hud_missing"})


def _final(edit: dict | None) -> bool:
    return edit is not None and edit.get("skipped") not in REEVALUATE_SKIPS


def _store(clip_id: int, edit: dict) -> dict:
    """Write a tombstone or error record, keeping the proposal stored right now (read in
    this session, so a Trim/Keep whole made while the stage ran is never reverted) and,
    for an error after `render_copy` committed, the live copy's record beside it."""
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            return edit
        stored = clip.edit_json or {}
        if "error" in edit and live_copy(clip):
            edit = {**stored, **edit}
        elif "proposal" in stored:
            edit = {**edit, "mode": None, "proposal": stored["proposal"]}
        clip.edit_json = edit
        session.add(clip)
        session.commit()
    return edit


def _skip_reason(clip: Clip, game: Game | None, members: list[Clip],
                 settings: Settings) -> str | None:
    from .detect import _game_prompt_path
    from .hud.games import hud_for_game

    name = game.name if game else None
    if hud_for_game(name) is None:
        return "no_hud_game"
    if _game_prompt_path(name) is None:
        return "no_game_prompt"
    # Co-op angles are trimmed together: the clamp needs every angle's verdict in, so a
    # group with a member still processing or undetected gets no automatic cut.
    if any(m.status != ClipStatus.READY or m.detection_attempted_at is None
           for m in members if m.id != clip.id):
        return "coop_incomplete"
    verdict = clip.detection_json
    if not verdict or verdict.get("error"):
        return "no_verdict"
    if not (settings.renditions_dir / f"{clip.id}.mp4").is_file():
        return "no_rendition"
    return None


def run_auto_edit(clip_id: int, settings: Settings | None = None) -> dict | None:
    """The worker stage: plan → render → offer the story proposal. Never raises. Returns
    at once (None) without writing anything when the stage is disabled, and when the
    clip already has a final `edit_json` (a cut, an error, any tombstone outside
    REEVALUATE_SKIPS), so a restart never re-renders and never loops. An automatic cut
    happens only before publication (D4, Devon 2026-10-15): a published clip (a late
    detection retry or the backlog grind) gets the final tombstone `published`, keeping
    any proposal, and a story proposal from its new verdict is attached and its DM card
    re-rendered (Q3), because offering is not cutting. A run that cuts
    nothing writes the tombstone `{version, skipped}` (keeping a stored proposal); a
    failure is a WARNING plus `{version, error, error_detail}`, beside the copy's record
    when the copy already committed; a clip changed under the render (`ClipChanged`)
    gets nothing."""
    settings = settings or get_settings()
    if not settings.auto_edit_enabled:
        return None  # flags off writes nothing, so a later enable still sees the clip
    try:
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            if clip is None or _final(clip.edit_json):
                return None
            game = session.get(Game, clip.game_id) if clip.game_id else None
            members = _group_members(session, clip)
            skipped = _skip_reason(clip, game, members, settings)
            window = group_window(clip, members) if members and not skipped else None
            published = is_published(clip)
            record, duration, verdict = clip.hud_events_json, clip.duration_s, clip.detection_json
        # A published clip is never cut (D4): the clan may already have seen it uncut.
        offer = skipped is None
        plan: JunkCut | NoCut = (
            NoCut("published") if published
            else NoCut(skipped) if skipped
            else plan_for_record(record, duration, verdict)
        )
        if window is not None and isinstance(plan, JunkCut):
            plan = clamp_to_window(plan, window)
        if isinstance(plan, NoCut):
            # A re-evaluated tombstone keeps its proposal (`_store`).
            tomb: dict[str, Any] = {"version": EDIT_VERSION, "skipped": plan.reason}
            if plan.hud_error:
                # Final, so a HUD read that tripped (a timeout under host load) is the
                # reason this clip is never auto-edited; say so where it is queryable.
                tomb["hud_error"] = plan.hud_error
                log.warning("auto_edit: clip %s not cut (hud_error: %s)", clip_id,
                            plan.hud_error)
            else:
                log.info("auto_edit: clip %s not cut (%s)", clip_id, plan.reason)
            edit = _store(clip_id, tomb)
        else:
            edit = render_copy(clip_id, plan.keep_start, plan.keep_end, mode="auto",
                               reasons=plan.reasons, settings=settings)
        # A skipped stage (co-op, no verdict …) offers nothing either; a planning guard
        # (best_frame_in_cut, kept_too_short …) or publication still leaves the story cut
        # to the owner. With proposals off, a verdict's stored edit_proposal (from a run
        # while they were on) is never offered.
        if offer and settings.auto_edit_proposals:
            attached = _attach_proposal(clip_id, window)
            if attached is not None and published:
                # The DM went out without it; show the late proposal on the card (Q3).
                from .export_slack import refresh_dm_card

                refresh_dm_card(clip_id)
            edit = attached or edit
        return edit
    except ClipChanged:
        log.info("auto_edit: clip %s changed while its copy rendered; nothing written", clip_id)
        return None
    except Exception as exc:
        detail = describe(exc)
        log.warning("auto_edit: clip %s failed (%s)", clip_id, summarize(detail), exc_info=True)
        edit = {"version": EDIT_VERSION, "error": "auto_edit_failed", "error_detail": detail}
        try:
            edit = _store(clip_id, edit)
        except Exception:
            log.warning("auto_edit: clip %s error record could not be stored", clip_id,
                        exc_info=True)
        return edit
