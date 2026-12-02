"""Owner edit requests (clip-reanalyze): a DB queue the single worker drains.

An owner's note ("the ragdoll at 0:37 is the whole point") becomes one
`clip_edit_requests` row, created from the web route or the Slack modal and run
by `worker_loop` between new captures and the reconcile pass. The worker, not the
HTTP/Slack thread, runs it, because the single worker serializes the pipeline's
ffmpeg and DGX work, a row survives a restart, and its `status` is what both
surfaces render. A note asks for a reanalysis, a trim (edit_intent parses which,
once per request), or both, and each request runs exactly one analysis. An Undo
(`create_undo_request`, kind `undo_trim`) rides the same queue: it restores the
latest trim's pre-trim original, then runs that one analysis too. The auto
editor's Apply and Undo (`create_auto_edit_request`, kinds `auto_edit` and
`undo_auto_edit`) ride it too, but render or drop the edited copy and run no
analysis, because the verdict that proposed the cut already knows the story.

Templated on clip_delete.py: typed errors carrying `status`/`detail` and no
FastAPI import, so the route re-raises `HTTPException(e.status, e.detail)` and the
Slack handler switches on the type. export_slack imports this module, so the
DM-card refresh here is a lazy import.
"""

from __future__ import annotations

import logging
import os
import stat
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from . import auto_edit, detect, trim
from .clip_delete import SourceCaptureRefused, guarded_source_path
from .config import Settings, get_settings
from .coop import clear_unposted_group_copy, group_of
from .db import engine
from .dgx_http import session_key
from .edit_intent import KEEP_ALL_S, TRIM_MIN_S, IntentFailed, parse_intent
from .errors import describe
from .models import (
    Clip,
    ClipEditRequest,
    ClipStatus,
    EditStatus,
    User,
    is_published,
    naive_utc,
    utcnow,
)

log = logging.getLogger("squadcam.clip_edit")

# A longer text isn't a note, and the cap bounds prompt size. The Slack modal sets
# the same max_length itself.
NOTE_MAX_CHARS = 500

_ACTIVE = (EditStatus.QUEUED, EditStatus.RUNNING)

# The guard detail for an active request (delete, Post, export all refuse with it).
BEING_EDITED = "clip is being edited"

# Runner failure copy, shown verbatim on the web box and the DM card.
_ERROR_COPY = {
    # A first router refusal (no capacity, busy, backend failed; detect._DGX_WAIT_FIRST).
    "busy": "The analyzer is busy. Try again in a few minutes.",
    "unreachable": "The analyzer couldn't be reached. Try again later.",
    "failed": "The analysis failed ({kind}). Try again.",
    "gone": "The clip is gone.",
    "not_ready": "The clip is still processing. Try again once it's ready.",
    "crash": "Something went wrong. Try again.",
    "trim_failed": "Couldn't trim the clip ({detail}). The original is untouched.",
    "rebuild_failed": "The original is trimmed but the video didn't rebuild. Try again.",
    "trimmed_analysis_failed": "Trimmed, but the analysis failed. Try again.",
    "undo_failed": "Couldn't undo the trim ({detail}). The video is untouched.",
    "undo_rebuild_failed": "The original is back but the video didn't rebuild. Try again.",
    "undone_analysis_failed": "Trim undone, but the analysis failed. Try again.",
    "auto_edit_failed": "Couldn't apply the trim. The video is untouched. Try again.",
    "undo_auto_edit_failed": "Couldn't restore the untrimmed clip. Try again.",
    "undo_to_junk_failed": "Couldn't restore the auto trim. The story cut is still on. Try again.",
    "nothing_to_undo": "There's no trim to undo.",
    "proposal_gone": "That trim is no longer on offer. Nothing changed.",
}

# `ClipEditRequest.kind` of an Undo; a note request's kind is None.
UNDO_KIND = "undo_trim"
# The auto editor's kinds (docs/todo/auto-editor.md): apply the stored story
# proposal as an edited copy, and serve the untouched rendition again. Neither cuts
# the source nor reanalyzes, so neither needs the DGX.
AUTO_EDIT_KIND = "auto_edit"
UNDO_AUTO_EDIT_KIND = "undo_auto_edit"
AUTO_KINDS = frozenset({AUTO_EDIT_KIND, UNDO_AUTO_EDIT_KIND})


# The runner's steps, in run order, and the label each one shows on the web box's
# button and the DM card while the request is active. `{span}` is the trim span
# ("0:10.0–0:18.0"); the frame count comes from reanalyze_clip, which computes it
# for this clip (2 fps x duration, capped), so the label can't drift from it.
_STAGE_LABELS = {
    "reading": "Reading your note…",
    "restoring": "Restoring the original…",
    "applying": "Applying the trim…",
    "restoring_copy": "Restoring the untrimmed clip…",
    "restoring_junk": "Restoring the auto trim…",
    "cutting": "Cutting to {span}…",
    "rebuilding": "Rebuilding the video…",
    "updating_slack": "Updating Slack…",
    "transcribing": "Transcribing audio…",
    "sampling": "Pulling {frames} frames…",
    "analyzing_dgx": "Analyzing on the DGX…",
    "analyzing_gemini": "Analyzing with Gemini…",
    "analyzing_openai": "Analyzing with OpenAI…",
    "writing": "Writing the title and caption…",
    "done": "Done",
    "failed": "Failed",
}

# Stages that don't re-render the DM card: the repost replaces the card anyway,
# and writing lasts about a second before the terminal refresh. That keeps a trim
# at ~7 chat.update calls and a reanalysis at ~5 (4 with ASR off).
_CARD_QUIET_STAGES = frozenset({"updating_slack", "writing"})


def stage_label(stage: str, **info: object) -> str:
    """The human label for a runner stage; info keys a label doesn't use are ignored."""
    if stage == "reading" and not info.get("note", True):
        return "Starting…"  # the plain re-run has no note to read
    if stage == "sampling" and info.get("frames") == 1:
        return "Pulling 1 frame…"
    return _STAGE_LABELS[stage].format(**info)


# The cause of the latest failure, kept in `result` beside the human `error` copy
# (errors.describe shapes; detect_clip's degrade-record names). Diagnosis only:
# neither surface renders them, and a Retry drops them with `error`.
_DETAIL_KEYS = ("error_detail", "fallback_error_detail", "gemini_attempts", "fallback_chain")


class EditError(Exception):
    """Base for every edit-request failure; carries the HTTP `status` + `detail`."""

    status: int = 500
    detail: str = "edit request failed"

    def __init__(self, detail: str | None = None, *, status: int | None = None) -> None:
        self.detail = detail if detail is not None else type(self).detail
        self.status = status if status is not None else type(self).status
        super().__init__(self.detail)


class EditClipNotFound(EditError):
    status = 404
    detail = "clip not found"


class EditFilenameMismatch(EditError):
    status = 409
    detail = "clip changed, refresh"


class EditClipNotReady(EditError):
    status = 409
    detail = "clip is still processing"


class EditActive(EditError):
    status = 409
    detail = "an edit is already running for this clip"


class EditNeedsRebuild(EditError):
    status = 409
    detail = "Finish the trim first — Try again."


class EditUnavailable(EditError):
    # The same gate that makes detect_clip inert.
    status = 503
    detail = "Analysis isn't set up on this server."


class EditRequestNotFound(EditError):
    status = 404
    detail = "edit request not found"


class EditBadState(EditError):
    status = 409
    detail = "only a failed request can be retried"


class EditNothingToUndo(EditError):
    status = 409
    detail = "There's no trim to undo."


class EditNoProposal(EditError):
    status = 409
    detail = "There's no proposed trim to apply."


class NoteTooLong(EditError):
    status = 422
    detail = f"The note is too long (max {NOTE_MAX_CHARS} characters)."


_BAD_INTENT_COPY = "I couldn't tell what to cut. Try something like “keep 10–18s”."


def format_cut_time(seconds: float) -> str:
    """m:ss.s, minutes unpadded ("0:10.0"), the trim lines' time format (5.9);
    rounds to tenths before splitting minutes, like asr.format_transcript."""
    tenths = round(seconds * 10)
    return f"{tenths // 600}:{(tenths % 600) / 10:04.1f}"


def trim_span_text(trim: dict) -> str:
    """ "0:10.0–0:18.0" from a committed `intent.trim`."""
    return f"{format_cut_time(trim['snapped_start_s'])}–{format_cut_time(_kept_end(trim))}"


def trim_result_text(trim: dict) -> str:
    """ "Trimmed to 0:10.0–0:18.0 (8.0s of 45.0s)": the exact result line, and the
    only place a misread shows, since D1 removed the confirm."""
    kept = _kept_end(trim) - trim["snapped_start_s"]
    return f"Trimmed to {trim_span_text(trim)} ({kept:.1f}s of {trim['source_duration_s']:.1f}s)"


# The result line for a note that looked like a trim but cut nothing, when the
# drop record names no reason (rows from before the record stored a bare True).
TRIM_DROPPED_TEXT = "Not trimmed: the span wasn’t clear, so nothing was cut. To cut, try “keep 10–18s”"


def trim_dropped_text(dropped: object) -> str:
    """The result line for a note that looked like a trim but cut nothing, saying
    why from edit_intent.check_span's drop record ("Not trimmed: 0:14.0–0:25.0 runs
    past the clip's end (0:20.0), so nothing was cut"), because a plain "Updated"
    would read as the cut having happened and a generic "wasn't clear" was false
    when the span was clear (375's ":14 - :20")."""
    d = dropped if isinstance(dropped, dict) else {}
    reason = d.get("reason")
    if reason == "unreadable":
        return "Not trimmed: I couldn’t read a span from your note, so nothing was cut. To cut, try “keep 10–18s”"
    if reason == "not_in_note":
        return ("Not trimmed: the times I read didn’t match the ones in your note, so nothing was cut. "
                "To cut, try “keep 10–18s”")
    if reason in ("past_end", "nothing_left", "too_short", "keeps_all"):
        span = f"{format_cut_time(d['start_s'])}–{format_cut_time(d['end_s'])}"
        if reason == "past_end":
            return (f"Not trimmed: {span} runs past the clip’s end "
                    f"({format_cut_time(d['duration_s'])}), so nothing was cut")
        if reason == "nothing_left":
            return f"Not trimmed: that cut would leave nothing of the {d['duration_s']:.1f}s clip"
        if reason == "too_short":
            return f"Not trimmed: {span} is under the {TRIM_MIN_S:.0f}s minimum, so nothing was cut"
        return f"Not trimmed: {span} keeps the whole {d['duration_s']:.1f}s clip, so there was nothing to cut"
    return TRIM_DROPPED_TEXT


def _kept_end(trim: dict) -> float:
    return min(trim["end_s"], trim["source_duration_s"])


def _iso(dt: datetime | None) -> str | None:
    """Naive-UTC ISO with a `Z`, the shape app._clip_dict gives the frontend.
    SQLite drops tzinfo on read while fresh in-memory values are aware."""
    if dt is None:
        return None
    return naive_utc(dt).replace(microsecond=0).isoformat() + "Z"


def trim_awaits_analysis(result: dict | None) -> bool:
    """A request result whose trim (or Undo's restore) landed but whose analysis
    didn't: Post, export, and a new request stay held until a Retry finishes it
    (`blocking_request`)."""
    result = result or {}
    return bool(result.get("trim_applied") or result.get("restored")) and not result.get("reanalyzed")


def undo_result_text(result: dict) -> str:
    """ "Trim undone. Back to 45.0s": the Undo's result line, shaped like the trim's.
    An auto-edit Undo that went back to the junk cut (D2) says so: "Story cut undone.
    Back to the auto trim, 34.4s"."""
    if result.get("restored_to") == "junk":
        return f"Story cut undone. Back to the auto trim, {float(result['duration_after']):.1f}s"
    return f"Trim undone. Back to {float(result['duration_after']):.1f}s"


def auto_result_text(result: dict) -> str:
    """ "Trimmed to 0:35.0–0:45.0 (10.0s of 45.0s)": an applied story cut's result
    line, in source time like a manual trim's, because it names what was kept of
    the original."""
    start, end = float(result["keep_start"]), float(result["keep_end"])
    return (f"Trimmed to {format_cut_time(start)}–{format_cut_time(end)} "
            f"({end - start:.1f}s of {float(result['duration_before']):.1f}s)")


def request_dict(req: ClipEditRequest) -> dict:
    """The API/card shape of a request. `trim_span` ("0:10.0–0:18.0", once the cut
    is pinned) and `trim_result` (the result line, once the cut landed) are
    formatted here for both the web box and the DM card, so the two can never
    round a span differently. A dropped trim's `trim_result` is
    `trim_dropped_text`, and a cut the model declined reads "Not trimmed: <its
    reason>"; both are flagged by `trim_dropped` so both surfaces show a warning."""
    intent = req.intent or {}
    trim = intent.get("trim")
    pinned = bool(trim) and "snapped_start_s" in trim
    trim_result = None
    if pinned and (req.result or {}).get("trim_applied"):
        trim_result = trim_result_text(trim)
    elif intent.get("trim_dropped"):
        trim_result = trim_dropped_text(intent["trim_dropped"])
    elif intent.get("trim_declined"):
        # The model's own words (edit_intent.validate_intent): the cut it declined
        # and why, e.g. "Not trimmed: you didn't say which seconds are boring".
        trim_result = f"Not trimmed: {intent['trim_declined']}"
    elif req.kind == UNDO_KIND and (req.result or {}).get("restored"):
        trim_result = undo_result_text(req.result or {})
    elif req.kind == AUTO_EDIT_KIND and (req.result or {}).get("applied"):
        trim_result = auto_result_text(req.result or {})
    elif req.kind == UNDO_AUTO_EDIT_KIND and (req.result or {}).get("restored_copy"):
        trim_result = undo_result_text(req.result or {})
    return {
        "id": req.id,
        "clip_id": req.clip_id,
        # None (a note), "undo_trim", "auto_edit" or "undo_auto_edit".
        "kind": req.kind,
        # An auto-edit Undo's target pinned at create: "junk" (back to the auto trim,
        # D2) or "whole"; None for every other kind and for rows from before the pin.
        "undo_to": ((intent.get("undo_auto_edit") or {}).get("to")
                    if req.kind == UNDO_AUTO_EDIT_KIND else None),
        "status": EditStatus(req.status).value,
        "note": req.note,
        "trim": trim,
        "trim_span": trim_span_text(trim) if pinned else None,
        "trim_result": trim_result,
        # The note asked for a cut but nothing was cut (the code dropped it or the
        # model declined it): `trim_result` says why, and
        # the web box and DM card show it as a warning, not a success.
        "trim_dropped": bool(intent.get("trim_dropped") or intent.get("trim_declined")) and not pinned,
        "error": req.error,
        # The runner's current step and its label ("Pulling 40 frames…"); None
        # while queued.
        "stage": req.stage,
        "stage_label": req.stage_label,
        "created_at": _iso(req.created_at),
        "finished_at": _iso(req.finished_at),
        "result": req.result,
        # Whether to offer Undo; only the clip's latest request can (latest_request_in).
        "undo_available": False,
    }


def active_request(session: Session, clip_id: int) -> ClipEditRequest | None:
    """The clip's QUEUED or RUNNING request, if any (at most one, by the index)."""
    return session.exec(
        select(ClipEditRequest).where(
            ClipEditRequest.clip_id == clip_id,
            ClipEditRequest.status.in_(_ACTIVE),  # ty: ignore[missing-attribute]
        )
    ).first()


def blocking_request(session: Session, clip_id: int) -> ClipEditRequest | None:
    """The request that must hold Post, export, and a new request for this clip:
    an active one, or a FAILED one whose trim landed but whose analysis didn't.
    Before the rebuild, posting would ship the uncut video; after it but before the
    analysis lands, it would ship the trimmed video under copy written for footage
    that may be gone — the reason a trim always re-analyzes."""
    active = active_request(session, clip_id)
    if active is not None:
        return active
    failed = session.exec(
        select(ClipEditRequest)
        .where(ClipEditRequest.clip_id == clip_id, ClipEditRequest.status == EditStatus.FAILED)
        .order_by(ClipEditRequest.id.desc())  # ty: ignore[missing-attribute]
    ).all()
    for req in failed:
        if trim_awaits_analysis(req.result):
            return req
    return None


def blocking_detail(req: ClipEditRequest) -> str:
    """The 409 detail a guard reports for a blocking request."""
    return BEING_EDITED if req.status in _ACTIVE else EditNeedsRebuild.detail


def group_blocking_request(
    session: Session, clip: Clip, settings: Settings | None = None
) -> ClipEditRequest | None:
    """`blocking_request` over the clip AND every member of its live co-op group,
    because a group post uploads every unposted member and may re-link audio sync
    against a source that is mid-edit."""
    assert clip.id is not None
    ids = {clip.id}
    found = group_of(session, clip, settings)
    if found is not None:
        ids |= {m.id for m in found[1] if m.id is not None}
    for cid in sorted(ids):
        req = blocking_request(session, cid)
        if req is not None:
            return req
    return None


def create_request(
    clip_id: int,
    original_filename: str,
    note: str,
    *,
    source: str,
    requested_by_user_id: int | None,
    settings: Settings | None = None,
) -> dict:
    """Queue one edit request. Raises an `EditError` for every refusal."""
    settings = settings or get_settings()
    note = (note or "").strip()
    if len(note) > NOTE_MAX_CHARS:
        raise NoteTooLong
    if not settings.dgx_configured:
        raise EditUnavailable
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise EditClipNotFound
        if clip.original_filename != original_filename:
            log.warning(
                "clip %s: edit asked for %r, row holds %r — refusing",
                clip_id, original_filename, clip.original_filename,
            )
            raise EditFilenameMismatch
        if not is_published(clip):  # still processing or being analyzed (D1)
            raise EditClipNotReady
        blocker = blocking_request(session, clip_id)
        if blocker is not None:
            raise EditActive if blocker.status in _ACTIVE else EditNeedsRebuild
        req = ClipEditRequest(
            clip_id=clip_id,
            original_filename=original_filename,
            note=note,
            source=source,
            requested_by_user_id=requested_by_user_id,
            # The clock the viewer typed the note's times on, pinned now, because a
            # copy made live (or cleared) before the claim must not shift the span
            # the source is cut at (`_commit_intent`). `result`, so Retry keeps it.
            result={"note_head_cut_s": auto_edit.head_cut_s(clip),
                    "note_served_duration_s": auto_edit.served_duration_s(clip)},
        )
        session.add(req)
        try:
            session.commit()
        except IntegrityError as exc:
            # The partial unique index: a near-simultaneous web + Slack submit got
            # past the check above.
            session.rollback()
            raise EditActive from exc
        session.refresh(req)
        return request_dict(req)


def retry_request(clip_id: int, request_id: int, *, settings: Settings | None = None) -> dict:
    """FAILED -> QUEUED with `attempts` reset. `intent`/`result` are kept, so a step
    that already landed is never redone and `result.dgx_error` feeds the next
    attempt's `prior_error` (the second consecutive 503 goes to Gemini)."""
    settings = settings or get_settings()
    with Session(engine) as session:
        req = session.get(ClipEditRequest, request_id)
        if not settings.dgx_configured:
            # A note and an Undo re-run the analysis; an auto edit is fenced the
            # same way (see create_auto_edit_request).
            raise EditUnavailable
        if req is not None and req.kind is not None and req.kind != UNDO_KIND \
                and req.kind not in AUTO_KINDS:
            raise EditBadState(f"unknown request kind {req.kind!r}")
        # The rowid guard: a request id is only valid for its own clip.
        if req is None or req.clip_id != clip_id:
            raise EditRequestNotFound
        if req.status != EditStatus.FAILED:
            raise EditBadState
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise EditClipNotFound
        if not is_published(clip):
            raise EditClipNotReady
        req.status = EditStatus.QUEUED
        req.attempts = 0
        req.error = None
        req.stage = req.stage_label = None
        if req.result and any(k in req.result for k in _DETAIL_KEYS):
            req.result = {k: v for k, v in req.result.items() if k not in _DETAIL_KEYS}
        req.started_at = None
        req.finished_at = None
        session.add(req)
        try:
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            raise EditActive from exc
        session.refresh(req)
        return request_dict(req)


def _latest(session: Session, clip_id: int) -> ClipEditRequest | None:
    return session.exec(
        select(ClipEditRequest)
        .where(ClipEditRequest.clip_id == clip_id)
        .order_by(ClipEditRequest.id.desc())  # ty: ignore[missing-attribute]
    ).first()


def latest_request_in(
    session: Session, clip_id: int, settings: Settings | None = None
) -> dict | None:
    """The clip's newest request as a dict, read in the caller's session (the DM
    card renders inside one), with `undo_available` filled in."""
    req = _latest(session, clip_id)
    if req is None:
        return None
    return {**request_dict(req), "undo_available": undo_target(session, clip_id, settings) is not None}


def latest_request(clip_id: int, settings: Settings | None = None) -> dict | None:
    """The clip's newest request, or None."""
    with Session(engine) as session:
        return latest_request_in(session, clip_id, settings)


def _backup_is_live(settings: Settings, clip_id: int, request_id: int) -> bool:
    try:
        return stat.S_ISREG(os.lstat(trim.backup_path(settings, clip_id, request_id)).st_mode)
    except OSError:
        return False


def undo_target(
    session: Session, clip_id: int, settings: Settings | None = None
) -> ClipEditRequest | None:
    """The trim an Undo would restore, or None when Undo isn't on offer.

    Offered only right after a finished trim or Undo (the latest request is DONE
    and is one of those), because after a later reanalysis an Undo's own
    reanalysis would overwrite that newer copy with the trim's note. The target
    is the newest applied trim not yet undone (`undone_by`), so Undo walks back
    one trim at a time, and only while its backup exists: a pruned backup ends
    the walk rather than skipping to an older trim, which would drop a later cut
    the owner never asked to lose."""
    settings = settings or get_settings()
    # One Undo per card: while an edited copy is live, its own Undo (the auto editor's)
    # is the one on offer, so the card and the clip page never show two "Undo trim".
    clip = session.get(Clip, clip_id)
    if clip is not None and auto_edit.live_copy(clip):
        return None
    # The auto editor's Apply/Undo never cut the source and never reanalyze, so a
    # newer one must not hide the manual trim's Undo: the walk reads the newest
    # note or Undo row.
    latest = session.exec(
        select(ClipEditRequest)
        .where(ClipEditRequest.clip_id == clip_id,
               ClipEditRequest.kind.is_(None) | (ClipEditRequest.kind == UNDO_KIND))  # ty: ignore[missing-attribute]
        .order_by(ClipEditRequest.id.desc())  # ty: ignore[missing-attribute]
    ).first()
    if latest is None or latest.status != EditStatus.DONE:
        return None
    if latest.kind is None:
        if not (latest.result or {}).get("trim_applied"):
            return None
    elif latest.kind != UNDO_KIND:
        return None
    trims = session.exec(
        select(ClipEditRequest)
        .where(ClipEditRequest.clip_id == clip_id, ClipEditRequest.kind.is_(None))  # ty: ignore[missing-attribute]
        .order_by(ClipEditRequest.id.desc())  # ty: ignore[missing-attribute]
    ).all()
    for req in trims:
        result = req.result or {}
        if not result.get("trim_applied") or result.get("undone_by"):
            continue
        assert req.id is not None
        return req if _backup_is_live(settings, clip_id, req.id) else None
    return None


def create_undo_request(
    clip_id: int,
    original_filename: str,
    *,
    source: str,
    requested_by_user_id: int | None,
    settings: Settings | None = None,
) -> dict:
    """Queue an Undo of the clip's latest trim (`undo_target`). The same refusals
    as `create_request`, plus `EditNothingToUndo` (409) when none is on offer."""
    settings = settings or get_settings()
    if not settings.dgx_configured:
        # The Undo re-runs the analysis on the restored video.
        raise EditUnavailable
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise EditClipNotFound
        if clip.original_filename != original_filename:
            log.warning(
                "clip %s: undo asked for %r, row holds %r — refusing",
                clip_id, original_filename, clip.original_filename,
            )
            raise EditFilenameMismatch
        if not is_published(clip):  # still processing or being analyzed (D1)
            raise EditClipNotReady
        blocker = blocking_request(session, clip_id)
        if blocker is not None:
            raise EditActive if blocker.status in _ACTIVE else EditNeedsRebuild
        target = undo_target(session, clip_id, settings)
        if target is None:
            raise EditNothingToUndo
        req = ClipEditRequest(
            clip_id=clip_id,
            original_filename=original_filename,
            kind=UNDO_KIND,
            source=source,
            requested_by_user_id=requested_by_user_id,
            intent={"undo_trim": {"trim_request_id": target.id}},
        )
        session.add(req)
        try:
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            raise EditActive from exc
        session.refresh(req)
        return request_dict(req)


def create_auto_edit_request(
    clip_id: int,
    original_filename: str,
    *,
    kind: str,
    source: str,
    requested_by_user_id: int | None,
    settings: Settings | None = None,
) -> dict:
    """Queue the auto editor's Apply (`kind="auto_edit"`, the pending story
    proposal) or Undo (`kind="undo_auto_edit"`, the live edited copy). The same
    refusals as `create_request`, `EditUnavailable` included although rendering and
    repointing need no model, because the dev harness blanks the DGX URL as its
    write fence (a copied DB against the live media root) and prod always has the
    router URL; plus `EditNoProposal` / `EditNothingToUndo` (409)
    when there is nothing to apply or undo. Apply pins the proposal's span, stored
    in source time, as the request's intent, so the copy is exactly what the owner
    was shown (the card and page show it in copy time via auto_edit.to_copy_time)."""
    if kind not in AUTO_KINDS:
        raise ValueError(f"not an auto-edit kind: {kind!r}")
    settings = settings or get_settings()
    if not settings.dgx_configured:
        raise EditUnavailable
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise EditClipNotFound
        if clip.original_filename != original_filename:
            log.warning(
                "clip %s: auto edit asked for %r, row holds %r — refusing",
                clip_id, original_filename, clip.original_filename,
            )
            raise EditFilenameMismatch
        if not is_published(clip):  # still processing or being analyzed (D1)
            raise EditClipNotReady
        blocker = blocking_request(session, clip_id)
        if blocker is not None:
            raise EditActive if blocker.status in _ACTIVE else EditNeedsRebuild
        intent: dict | None = None
        if kind == AUTO_EDIT_KIND:
            proposal = auto_edit.offerable_proposal(clip)
            if proposal is None:
                raise EditNoProposal
            intent = {"auto_edit": {"keep_start": float(proposal["keep_start"]),
                                    "keep_end": float(proposal["keep_end"])}}
        elif kind == UNDO_AUTO_EDIT_KIND:
            to = auto_edit.undo_to(clip)
            if to is None:
                raise EditNothingToUndo
            # Pinned, so the card names where Undo goes and a resume after the junk
            # copy committed is recognized (`_run_auto`).
            undo: dict = {"to": to}
            if to == "junk":
                junk = (clip.edit_json or {})["junk"]
                undo |= {"keep_start": float(junk["keep_start"]),
                         "keep_end": float(junk["keep_end"])}
            intent = {"undo_auto_edit": undo}
        req = ClipEditRequest(
            clip_id=clip_id,
            original_filename=original_filename,
            kind=kind,
            source=source,
            requested_by_user_id=requested_by_user_id,
            intent=intent,
        )
        session.add(req)
        try:
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            raise EditActive from exc
        session.refresh(req)
        return request_dict(req)


def keep_whole(
    clip_id: int, original_filename: str, *, source: str, decided_by_user_id: int | None
) -> dict | None:
    """"Keep whole": record the rejection of the pending story proposal
    (`decision: "rejected"`, `decided_at`, `source`, `decided_by` = the clicking
    `User.id`, D3) with no request row, because
    nothing renders. The decision is the label (D2's confidence ladder). Refused
    while a request is active, because a queued Apply would overwrite it. Returns
    the clip's new `edit` view."""
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise EditClipNotFound
        if clip.original_filename != original_filename:
            raise EditFilenameMismatch
        if not is_published(clip):
            raise EditClipNotReady
        if active_request(session, clip_id) is not None:
            raise EditActive
        proposal = auto_edit.offerable_proposal(clip)
        if proposal is None:
            raise EditNoProposal
        edit = dict(clip.edit_json or {})
        edit["proposal"] = {**proposal, "decision": "rejected",
                            "decided_at": utcnow().isoformat(), "source": source,
                            "decided_by": decided_by_user_id}
        clip.edit_json = edit
        session.add(clip)
        session.commit()
        session.refresh(clip)
        log.info("clip %s story cut kept whole (%s)", clip_id, source)
        return auto_edit.edit_view(clip)


def _refresh_card(clip_id: int) -> None:
    """Best-effort DM card re-render; `refresh_dm_card` never raises and its False
    is a logged side path."""
    from .export_slack import refresh_dm_card

    refresh_dm_card(clip_id)


def _write_stage(request_id: int, stage: str, label: str) -> bool:
    """Commit the stage in its own transaction; True when it changed."""
    with Session(engine) as session:
        req = session.get(ClipEditRequest, request_id)
        if req is None or (req.stage, req.stage_label) == (stage, label):
            return False
        req.stage, req.stage_label = stage, label
        session.add(req)
        session.commit()
        return True


def _set_stage(request_id: int, clip_id: int, stage: str, **info: object) -> None:
    """Record the runner's current step and re-render the DM card when it changed
    (never per call, so a repeated stage costs no chat.update). Best-effort and
    never raises, because a progress line isn't worth failing a trim or an
    analysis over: a failed write is logged and the run goes on."""
    try:
        changed = _write_stage(request_id, stage, stage_label(stage, **info))
    except Exception:
        log.warning("edit request %s: could not record stage %r", request_id, stage,
                    exc_info=True)
        return
    if changed and stage not in _CARD_QUIET_STAGES:
        _refresh_card(clip_id)


def _error_copy(kind: str, prior_error: str | None) -> str:
    if kind in detect._DGX_WAIT_FIRST and prior_error not in detect._DGX_WAIT_FIRST:
        return _ERROR_COPY["busy"]
    if kind in detect._DGX_UNAVAILABLE or kind.startswith(("gemini:", "openai:")):
        # The DGX was unavailable and the cloud fallback failed or isn't configured.
        return _ERROR_COPY["unreachable"]
    return _ERROR_COPY["failed"].format(kind=kind)


def _finish(
    request_id: int,
    status: EditStatus,
    *,
    error: str | None = None,
    result: dict | None = None,
    repin: bool = False,
) -> None:
    """Close a request out in its own commit (merging `result` into the stored one).

    `repin` (a trim that failed before its cut, or an Undo before its restore)
    drops the committed intent unless the step landed, so a Retry re-parses and
    re-pins against the source as it is now. The pinned inode and snapped start are what failed ("source changed"),
    and reusing them would fail every Retry the same way; nothing was cut, so a
    fresh parse is safe."""
    with Session(engine) as session:
        req = session.get(ClipEditRequest, request_id)
        if req is None:
            return
        req.status = status
        req.error = error
        req.stage = EditStatus(status).value
        req.stage_label = stage_label(req.stage)
        req.finished_at = utcnow()
        if result:
            req.result = {**(req.result or {}), **result}
        if repin and not (req.result or {}).get("trim_applied") and not (req.result or {}).get("restored"):
            # An Undo keeps which trim it reverses and re-pins only the files.
            if req.kind is None:
                req.intent = None
            elif req.kind == UNDO_KIND:
                target = ((req.intent or {}).get("undo_trim") or {}).get("trim_request_id")
                req.intent = {"undo_trim": {"trim_request_id": target}}
            # An auto edit's intent is the proposal's span, never re-pinned.
        session.add(req)
        session.commit()


def _run(request_id: int, settings: Settings) -> None:
    """The claimed request's body: validate the clip, parse the intent (once),
    run the trim's steps when it asks for one, run (or skip) the one analysis, and
    close the request. Every exit sets a terminal status. The auto editor's kinds
    branch off to `_run_auto` before any of that."""
    with Session(engine) as session:
        req = session.get(ClipEditRequest, request_id)
        if req is None:
            return
        clip = _runnable_clip(session, req)
        if clip is None:
            return
        if req.kind in AUTO_KINDS:
            auto = True
        elif req.kind is None or req.kind == UNDO_KIND:
            auto = False
        else:
            _fail_in_session(session, req, _ERROR_COPY["crash"])
            return
        prior_error = (req.result or {}).get("dgx_error")
        clip_id = req.clip_id
        undo = req.kind == UNDO_KIND
        # An auto edit pins nothing here: its span was pinned at create.
        if undo and "backup_ino" not in ((req.intent or {}).get("undo_trim") or {}):
            # Pinned once, at the first claim, like a trim's cut.
            try:
                _commit_undo_intent(session, req, clip, settings)
            except (trim.TrimFailed, SourceCaptureRefused) as exc:
                req.result = {**(req.result or {}), "error_detail": describe(exc)}
                _fail_in_session(session, req, _ERROR_COPY["undo_failed"].format(
                    detail=getattr(exc, "detail", str(exc))))
                return
        elif req.kind is None and req.intent is None:
            # Parsed once and committed, so a resume or Retry can never re-parse the
            # same note into a different trim.
            try:
                intent = _commit_intent(session, req, clip, settings, prior_error)
            except IntentFailed as exc:
                req.result = {**(req.result or {}), "dgx_error": exc.dgx_error, **exc.detail}
                _fail_in_session(session, req, _intent_error_copy(exc, prior_error))
                return
            except (trim.TrimFailed, SourceCaptureRefused) as exc:
                req.result = {**(req.result or {}), "error_detail": describe(exc)}
                _fail_in_session(session, req, _ERROR_COPY["trim_failed"].format(
                    detail=getattr(exc, "detail", str(exc))))
                return
        intent = req.intent or {}
        note = intent.get("analysis_note", req.note)
        cut = intent.get("trim")
        note_offset_s = intent.get("note_offset_s")
    if auto:
        _run_auto(request_id, clip_id, settings)
        return

    def _progress(stage: str, **info: object) -> None:
        _set_stage(request_id, clip_id, stage, **info)

    trim_offset_s: float | None = None
    if undo:
        try:
            done = trim.apply_undo(request_id, clip_id, settings, progress=_progress)
        except (trim.TrimFailed, SourceCaptureRefused) as exc:
            _finish(request_id, EditStatus.FAILED, error=_ERROR_COPY["undo_failed"].format(
                detail=getattr(exc, "detail", str(exc))), repin=True,
                result={"error_detail": describe(exc)})
            return
        except trim.RebuildFailed as exc:
            _finish(request_id, EditStatus.FAILED, error=_ERROR_COPY["undo_rebuild_failed"],
                    result={"error_detail": describe(exc.__cause__ or exc)})
            return
        if not done.get("dm_reposted"):
            from .export_slack import UNDO_RETIRED, repost_dm_after_trim

            _progress("updating_slack")
            repost_dm_after_trim(clip_id, request_id=request_id, settings=settings,
                                 retired_text=UNDO_RETIRED)
    elif cut:
        trim_offset_s = float(cut["snapped_start_s"])
        span = trim_span_text(cut)
        try:
            # The cutting stage's refresh is also what shows the pinned span on
            # the card while it runs (D1 has no confirm).
            done = trim.apply_trim(request_id, clip_id, settings,
                                   progress=lambda stage: _progress(stage, span=span))
        except (trim.TrimFailed, SourceCaptureRefused) as exc:
            _finish(request_id, EditStatus.FAILED, error=_ERROR_COPY["trim_failed"].format(
                detail=getattr(exc, "detail", str(exc))), repin=True,
                result={"error_detail": describe(exc)})
            return
        except trim.RebuildFailed as exc:
            # The cause is process_clip's error (its ffmpeg stderr tail), not the wrapper.
            _finish(request_id, EditStatus.FAILED, error=_ERROR_COPY["rebuild_failed"],
                    result={"error_detail": describe(exc.__cause__ or exc)})
            return
        if not done.get("dm_reposted"):
            # D3, best-effort: it commits its own marker, and a failure is logged.
            from .export_slack import repost_dm_after_trim

            _progress("updating_slack")
            repost_dm_after_trim(clip_id, request_id=request_id, settings=settings)

    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        detection_json = (clip.detection_json if clip is not None else None) or {}
    # The analysis already persisted before a crash: skip straight to DONE, so a
    # resumed request never runs a second analysis.
    already = detection_json.get("request_id") == request_id
    provider = detection_json.get("provider") if already else None

    result: dict = {}
    if not already:
        if undo or cut:
            # trim._rebuild nulled the HUD record (new time origin); re-read the
            # rebuilt rendition so the analysis gets facts on the current timeline.
            # Inert unless hud_enabled; never raises.
            from .hud.timeline import read_clip_hud

            read_clip_hud(clip_id, settings, only_if_missing=True)
        diag: dict = {}
        kind = detect.reanalyze_clip(
            clip_id, note=note, request_id=request_id, prior_error=prior_error,
            trim_offset_s=trim_offset_s, note_offset_s=note_offset_s, settings=settings,
            diag=diag, progress=_progress,
        )
        result["dgx_error"] = diag.get("dgx_error")
        if kind is not None:
            result.update({k: diag[k] for k in _DETAIL_KEYS if k in diag})
            log.info("edit request %s (clip %s) failed: %s", request_id, clip_id, kind)
            if undo:
                error = _ERROR_COPY["undone_analysis_failed"]
            elif cut:
                error = _ERROR_COPY["trimmed_analysis_failed"]
            else:
                error = _error_copy(kind, prior_error)
            _finish(request_id, EditStatus.FAILED, error=error, result=result)
            return
        provider = diag.get("provider")

    with Session(engine) as session:
        req = session.get(ClipEditRequest, request_id)
        clip = session.get(Clip, clip_id)
        if req is None:
            return
        now = utcnow()
        req.status = EditStatus.DONE
        req.error = None
        req.stage, req.stage_label = "done", stage_label("done")
        req.finished_at = now
        req.result = {**(req.result or {}), **result, "reanalyzed": True, "provider": provider}
        session.add(req)
        if clip is not None:
            clip.edited_at = now
            if clip.coop_group_id is not None:
                # An unposted group's cached copy was written from the old verdict;
                # clearing it lets post-time synthesis rewrite it from the new one.
                clear_unposted_group_copy(session, clip.coop_group_id)
            session.add(clip)
        session.commit()
    log.info("edit request %s (clip %s) done via %s", request_id, clip_id, provider)


def _runnable_clip(session: Session, req: ClipEditRequest) -> Clip | None:
    """The request's clip when it can run, else None with the request failed."""
    clip = session.get(Clip, req.clip_id)
    if clip is None or clip.original_filename != req.original_filename:
        # Defensive: delete refuses while a request is active, but a rowid reused
        # under a stale request must never be analyzed as if it were the clip.
        _fail_in_session(session, req, _ERROR_COPY["gone"])
        return None
    if clip.status != ClipStatus.READY:
        _fail_in_session(session, req, _ERROR_COPY["not_ready"])
        return None
    return clip


def _run_auto(request_id: int, clip_id: int, settings: Settings) -> None:
    """An auto edit's body: Apply renders the stored proposal's span (source time,
    pinned in `intent.auto_edit` at create) as the edited copy and marks the
    proposal accepted; Undo serves the untouched rendition again. Then the DM is
    reposted with the video now served, like a trim's (D3), and the request closes.
    No reanalysis, because the analysis that proposed the cut already knows the
    story. A render failure leaves `edit_json` and the served video untouched."""
    from .export_slack import (
        TRIM_RETIRED,
        UNDO_RETIRED,
        UNDO_TO_JUNK_RETIRED,
        repost_dm_after_trim,
    )

    if not settings.dgx_configured:
        # The create/Retry write fence again at run time, because a dev harness copies
        # prod's in-flight requests into a DB that runs against the live media root;
        # failing (not dropping) the row lets a later Retry on prod run it.
        _finish(request_id, EditStatus.FAILED, error=EditUnavailable.detail)
        return
    with Session(engine) as session:
        req = session.get(ClipEditRequest, request_id)
        if req is None:
            return
        kind, source, by = req.kind, req.source, req.requested_by_user_id
        span = dict((req.intent or {}).get("auto_edit") or {})
        undo = dict((req.intent or {}).get("undo_auto_edit") or {})
        reposted = bool((req.result or {}).get("dm_reposted"))

    def _progress(stage: str, **info: object) -> None:
        _set_stage(request_id, clip_id, stage, **info)

    result: dict = {}
    if kind == AUTO_EDIT_KIND:
        start, end = float(span["keep_start"]), float(span["keep_end"])
        _progress("applying")
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            edit = (clip.edit_json if clip is not None else None) or {}
            # A resume after the render committed: never render twice.
            rendered = (clip is not None and auto_edit.live_copy(clip)
                        and edit.get("mode") == "proposal"
                        and edit.get("keep_start") == round(start, 3)
                        and edit.get("keep_end") == round(end, 3))
            # A Retry after a manual trim, Keep whole, another Apply, or a new
            # verdict must not render a span the owner is no longer offered.
            proposal = auto_edit.offerable_proposal(clip) if clip is not None else None
            stale = not rendered and (proposal is None or (
                float(proposal["keep_start"]), float(proposal["keep_end"])) != (start, end))
        if stale:
            _finish(request_id, EditStatus.FAILED, error=_ERROR_COPY["proposal_gone"])
            return
        if not rendered:
            try:
                edit = auto_edit.render_copy(clip_id, start, end, mode="proposal",
                                             reasons=["story"], settings=settings)
            except Exception as exc:
                log.warning("edit request %s (clip %s): the copy didn't render", request_id,
                            clip_id, exc_info=True)
                _finish(request_id, EditStatus.FAILED, error=_ERROR_COPY["auto_edit_failed"],
                        result={"error_detail": describe(exc)})
                return
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            if clip is None:
                _finish(request_id, EditStatus.FAILED, error=_ERROR_COPY["gone"])
                return
            edit = dict(clip.edit_json or {})
            proposal = dict(edit.get("proposal") or {})
            if proposal.get("decision") != "accepted":
                # decided_by: who clicked (D3), so the labels tell the owner's calls
                # from a clan member's on the web.
                proposal.update({"decision": "accepted", "decided_at": utcnow().isoformat(),
                                 "source": source, "decided_by": by})
                edit["proposal"] = proposal
                clip.edit_json = edit
            clip.edited_at = utcnow()  # a posted clip now shows a different video
            session.add(clip)
            session.commit()
            result = {"applied": True, "keep_start": start, "keep_end": end,
                      "duration_before": clip.duration_s,
                      "duration_after": edit.get("copy_duration_s")}
        retired = TRIM_RETIRED
    elif kind == UNDO_AUTO_EDIT_KIND:
        to_junk = undo.get("to") == "junk"
        _progress("restoring_junk" if to_junk else "restoring_copy")
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            edit = (clip.edit_json if clip is not None else None) or {}
            # A resume after the junk copy committed: the pinned junk span is live as
            # mode "auto", so never undo again (that would go on to the whole clip).
            restored = (to_junk and clip is not None and auto_edit.live_copy(clip)
                        and edit.get("mode") == "auto"
                        and edit.get("keep_start") == round(float(undo["keep_start"]), 3)
                        and edit.get("keep_end") == round(float(undo["keep_end"]), 3))
        if not restored:
            try:
                edit = auto_edit.undo_copy(clip_id, settings, by=by, source=source)
            except Exception as exc:
                log.warning("edit request %s (clip %s): the copy didn't undo", request_id,
                            clip_id, exc_info=True)
                failed = "undo_to_junk_failed" if to_junk else "undo_auto_edit_failed"
                _finish(request_id, EditStatus.FAILED, error=_ERROR_COPY[failed],
                        result={"error_detail": describe(exc)})
                return
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            if clip is None:
                _finish(request_id, EditStatus.FAILED, error=_ERROR_COPY["gone"])
                return
            # None from undo_copy is also a resume after its commit: the copy is
            # already gone and `undone_at` set.
            if edit is None and not (clip.edit_json or {}).get("undone_at"):
                _finish(request_id, EditStatus.FAILED, error=_ERROR_COPY["nothing_to_undo"])
                return
            clip.edited_at = utcnow()
            session.add(clip)
            session.commit()
            # Where it went is what undo_copy did, not the pin: a copy cleared or
            # replaced since the click goes to the whole clip.
            restored_to = "junk" if (clip.edit_json or {}).get("mode") == "auto" else "whole"
            result = {"restored_copy": True, "restored_to": restored_to,
                      "duration_after": auto_edit.served_duration_s(clip)}
        retired = UNDO_TO_JUNK_RETIRED if restored_to == "junk" else UNDO_RETIRED
    else:
        _finish(request_id, EditStatus.FAILED, error=_ERROR_COPY["crash"])
        return

    if not reposted:
        _progress("updating_slack")
        repost_dm_after_trim(clip_id, request_id=request_id, settings=settings,
                             retired_text=retired)

    with Session(engine) as session:
        req = session.get(ClipEditRequest, request_id)
        if req is None:
            return
        req.status = EditStatus.DONE
        req.error = None
        req.stage, req.stage_label = "done", stage_label("done")
        req.finished_at = utcnow()
        req.result = {**(req.result or {}), **result}
        session.add(req)
        session.commit()
    log.info("edit request %s (clip %s) %s done", request_id, clip_id, kind)


def _commit_intent(
    session: Session, req: ClipEditRequest, clip: Clip, settings: Settings, prior_error: str | None
) -> dict:
    """Parse the note and, for a trim, pin the cut to the source (5.3) before
    committing it all as `req.intent`: the snapped start, the source's duration and
    inode, and the pre-trim capture time, so a resume, the result line, and the
    timeline update all see the same values. Raises `IntentFailed`, `TrimFailed`,
    or `SourceCaptureRefused` with nothing committed.

    With an edited copy live when the note was typed (the clock `create_request` pinned
    in `result`; a row without the pin reads the clip as it is now), the owner typed the
    note's times on the copy's clock: the note parses against the copy's duration, the
    parsed span converts to source time (`auto_edit.to_source_time` with the copy's head cut) before the snap, and that head cut is pinned as
    `note_offset_s` for the analysis's note line."""
    pinned = req.result or {}
    if "note_head_cut_s" in pinned:
        offset = float(pinned["note_head_cut_s"])
        served = pinned.get("note_served_duration_s")
    else:
        offset = auto_edit.head_cut_s(clip)
        served = auto_edit.served_duration_s(clip)
    assert req.id is not None  # a persisted request
    intent = parse_intent(req.note, float(served or 0.0), settings,
                          prior_error=prior_error, clip_id=clip.id,
                          session_key=session_key("edit", req.id))
    wanted = intent.get("trim")
    if offset:
        intent = {**intent, "note_offset_s": offset}
        if wanted:
            wanted = {**wanted,
                      "start_s": auto_edit.to_source_time(wanted["start_s"], offset),
                      "end_s": auto_edit.to_source_time(wanted["end_s"], offset)}
            intent["trim"] = wanted
    if wanted:
        owner = session.get(User, clip.owner_user_id)
        if owner is None:
            raise trim.TrimFailed("clip owner unknown")
        src = guarded_source_path(clip, owner, settings, action="trim")
        source_duration = trim.probe_duration(src)
        end = min(wanted["end_s"], source_duration)
        snapped = trim.snap_start(src, wanted["start_s"], latest_s=end - TRIM_MIN_S)
        if end - snapped < TRIM_MIN_S:
            # Only a source shorter than the clip row says can get here: the snap
            # never moves past `end - TRIM_MIN_S`.
            raise trim.TrimFailed("the kept part is under a second")
        if snapped < KEEP_ALL_S and end > source_duration - KEEP_ALL_S:
            # A start of 0.2 validates but snaps to 0: a full-length rewrite synced
            # to the PC for nothing.
            log.info("edit request %s: the snapped trim keeps everything, no cut", req.id)
            intent = {**intent, "trim": None, "analysis_note": req.note}
        else:
            st = src.stat()
            intent = {**intent, "trim": {
                **wanted,
                "snapped_start_s": snapped,
                "source_duration_s": source_duration,
                "source_ino": st.st_ino,
                "source_size": st.st_size,
                "capture_time_before": (
                    clip.capture_time_utc.isoformat() if clip.capture_time_utc else None
                ),
            }}
    req.intent = intent
    session.add(req)
    session.commit()
    return intent


def _commit_undo_intent(session: Session, req: ClipEditRequest, clip: Clip, settings: Settings) -> None:
    """Pin an Undo to the files as they are now and commit it as `req.intent`: the
    backup's and the source's inodes (trim.restore_source's guards), the trim's
    snapped start and pre-trim capture time, both lengths, and the trim's analysis
    note (the Undo's one reanalysis). Raises `TrimFailed` or
    `SourceCaptureRefused` with nothing committed.

    The source must still be the file the trim left (its inode, `trimmed_ino`,
    and its length), because a file the owner replaced on the PC since must never
    be overwritten by the old original. The backup must still be the trim's
    pinned original (`source_ino`), so a file swapped in at its path is never
    restored."""
    target_id = ((req.intent or {}).get("undo_trim") or {}).get("trim_request_id")
    target = session.get(ClipEditRequest, target_id) if target_id is not None else None
    target_result = (target.result or {}) if target is not None else {}
    if (target is None or target.clip_id != clip.id or not target_result.get("trim_applied")
            or target_result.get("undone_by")):
        raise trim.TrimFailed("that trim can't be undone")
    owner = session.get(User, clip.owner_user_id)
    if owner is None:
        raise trim.TrimFailed("clip owner unknown")
    src = guarded_source_path(clip, owner, settings, action="undo the trim")
    assert target.id is not None and clip.id is not None
    backup = trim.backup_path(settings, clip.id, target.id)
    try:
        backup_st = os.lstat(backup)
    except OSError as exc:
        raise trim.TrimFailed("the original is gone") from exc
    if not stat.S_ISREG(backup_st.st_mode):
        raise trim.TrimFailed("the original is not a regular file")
    cut = (target.intent or {}).get("trim") or {}
    if cut.get("source_ino") is not None and backup_st.st_ino != cut["source_ino"]:
        raise trim.TrimFailed("the original changed")
    src_ino = src.stat().st_ino
    # A trim from before `trimmed_ino` was recorded has only the length check.
    trimmed_ino = target_result.get("trimmed_ino")
    if trimmed_ino is not None and src_ino != trimmed_ino:
        raise trim.TrimFailed("source changed")
    current = trim.probe_duration(src)
    after = target_result.get("duration_after")
    if after is not None and abs(current - float(after)) > trim.DURATION_TOLERANCE_S:
        raise trim.TrimFailed("source changed")
    req.intent = {
        "undo_trim": {
            "trim_request_id": target.id,
            "backup_ino": backup_st.st_ino,
            "source_ino": src_ino,
            "snapped_start_s": float(cut.get("snapped_start_s", 0.0)),
            "duration_before": current,
            "duration_after": float(cut.get("source_duration_s") or target_result["duration_before"]),
            "capture_time_before": cut.get("capture_time_before"),
        },
        "analysis_note": (target.intent or {}).get("analysis_note", ""),
    }
    note_offset_s = (target.intent or {}).get("note_offset_s")
    if note_offset_s:
        # The note was typed on a copy's clock, and the restored source is the one
        # that copy was cut from.
        req.intent["note_offset_s"] = note_offset_s
    session.add(req)
    session.commit()


def _intent_error_copy(exc: IntentFailed, prior_error: str | None) -> str:
    if exc.kind == "bad_intent":
        return _BAD_INTENT_COPY
    return _error_copy(exc.kind, prior_error)


def _fail_in_session(session: Session, req: ClipEditRequest, error: str) -> None:
    req.status = EditStatus.FAILED
    req.error = error
    req.stage, req.stage_label = "failed", stage_label("failed")
    req.finished_at = utcnow()
    session.add(req)
    session.commit()
    log.info("edit request %s (clip %s) failed: %s", req.id, req.clip_id, error)


def run_one_edit_request(settings: Settings | None = None) -> bool:
    """Claim and run the oldest QUEUED request. True when one was claimed.

    SELECT-then-UPDATE like worker._claim_one_queued: safe because the single
    in-process worker is the only caller. Never raises into the worker, and never
    touches `Clip.status`, `worker._detect`, or `worker._export` — that is the
    one-analysis guard (a READY flip would re-enter auto-detect).
    """
    settings = settings or get_settings()
    with Session(engine) as session:
        req = session.exec(
            select(ClipEditRequest)
            .where(ClipEditRequest.status == EditStatus.QUEUED)
            .order_by(ClipEditRequest.id)  # ty: ignore[invalid-argument-type]
        ).first()
        if req is None:
            return False
        req.status = EditStatus.RUNNING
        req.started_at = utcnow()
        req.attempts += 1
        # The first stage rides the claim commit, so the claim's card refresh
        # below already shows it.
        if req.kind is None:
            req.stage, req.stage_label = "reading", stage_label("reading", note=req.note)
        elif req.kind == UNDO_KIND:
            req.stage, req.stage_label = "restoring", stage_label("restoring")
        elif req.kind == AUTO_EDIT_KIND:
            req.stage, req.stage_label = "applying", stage_label("applying")
        elif req.kind == UNDO_AUTO_EDIT_KIND:
            stage = ("restoring_junk"
                     if ((req.intent or {}).get("undo_auto_edit") or {}).get("to") == "junk"
                     else "restoring_copy")
            req.stage, req.stage_label = stage, stage_label(stage)
        session.add(req)
        clip = session.get(Clip, req.clip_id)
        if clip is not None and clip.detection_next_retry_at is not None:
            # The owner's request takes over the clip's analysis. An armed automatic
            # retry would otherwise run a second, unsteered analysis on a clip that
            # is mid-edit or just trimmed (the one-analysis rule); on a failure the
            # owner's Retry is the way back.
            clip.detection_next_retry_at = None
            clip.detection_retry_count = None
            session.add(clip)
        session.commit()
        assert req.id is not None
        request_id, clip_id = req.id, req.clip_id
    log.info("edit request %s (clip %s) claimed", request_id, clip_id)
    _refresh_card(clip_id)
    try:
        _run(request_id, settings)
    except Exception as exc:
        log.exception("edit request %s (clip %s) crashed", request_id, clip_id)
        try:
            _finish(request_id, EditStatus.FAILED, error=_ERROR_COPY["crash"],
                    result={"error_detail": describe(exc)})
        except Exception:
            log.exception("edit request %s: could not record the failure", request_id)
    _refresh_card(clip_id)
    return True


def requeue_interrupted() -> int:
    """Reset RUNNING requests to QUEUED at worker startup (the single worker means
    any RUNNING row at boot was interrupted). A row already claimed twice goes to
    FAILED instead, so a request that kills the process (say an OOM in a 4K
    encode) can't block the worker on every restart. Returns the requeued count."""
    with Session(engine) as session:
        rows = list(session.exec(
            select(ClipEditRequest).where(ClipEditRequest.status == EditStatus.RUNNING)
        ))
        requeued: list[int | None] = []
        failed: list[int | None] = []
        for req in rows:
            if req.attempts >= 2:
                req.status = EditStatus.FAILED
                req.error = _ERROR_COPY["crash"]
                req.stage, req.stage_label = "failed", stage_label("failed")
                req.finished_at = utcnow()
                failed.append(req.id)
            else:
                req.status = EditStatus.QUEUED
                req.stage = req.stage_label = None
                requeued.append(req.id)
            session.add(req)
        session.commit()
    if requeued or failed:
        log.warning(
            "edit requests interrupted by a restart: requeued %s, failed %s", requeued, failed
        )
    return len(requeued)
