"""The owner note's intent parse (clip-reanalyze 5.1/5.2): what a note asks for.

A note can ask for a trim, a reanalysis, both, or neither. The model reads it
(`prompts/edit_intent.md`, DGX first, Gemini then OpenAI on an outage) and decides, including
negation and which moment matters; `validate_intent` checks only that its numbers
come from the note and give a real span (D14). Wording templates are gone because
they missed natural phrasings live, and the safety net for a misread is the
pre-trim backup plus Undo, with the exact cut always shown. clip_edit's runner
calls `parse_intent` once per request and commits the result.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from . import detect, openai_client
from .config import Settings
from .errors import redact


class IntentFailed(Exception):
    """The trim/reanalyze intent parse failed, BEFORE anything was cut.

    `kind` is the failure kind (`bad_intent`, a DGX kind, `gemini:<kind>`, or
    `openai:<kind>`); `dgx_error` is the DGX kind to store in `result.dgx_error`
    (so a first router refusal makes the owner's Retry go to the cloud fallback,
    the `wait_first` rule). `detail` is the cause, stored beside it in `result`
    (`error_detail`, plus `fallback_error_detail` / `gemini_attempts` /
    `fallback_chain` when a cloud fallback was tried)."""

    def __init__(
        self, kind: str, *, dgx_error: str | None = None, detail: dict | None = None
    ) -> None:
        self.kind = kind
        self.dgx_error = dgx_error
        self.detail = detail or {}
        super().__init__(kind)


_INTENT_PROMPT = Path(__file__).parent / "prompts" / "edit_intent.md"

# A slip can't leave a sub-second clip.
TRIM_MIN_S = 1.0
# A "trim" that keeps within this of both ends keeps everything: no trim.
KEEP_ALL_S = 0.25
# How close a model's number must be to one the note gives, because the model
# rounds (it answered 19.1 for 20.07 − 1 on clip 298) and sees the clip length to
# one decimal. Well under the gap between two times an owner would write.
NUMBER_TOLERANCE_S = 0.25
# A kept end this far past the clip's end is the clip's end, because an owner
# writes the round length they see in the player (":14 - :20" for a 19.999922s
# clip, 375) and the model sees the length to one decimal. A span that runs
# further past is a different moment or a misread, so it is still dropped.
END_SNAP_S = 1.5
# The model's reason for declining a cut is shown to the owner on one result line,
# so a runaway answer is cut to a line's length.
DECLINE_REASON_MAX_CHARS = 200

# A time the owner wrote: "1:02.5" / "0:37" (m:ss) or "37" / "37s" / "1.5" / ".5"
# (seconds). The bare-dot form comes first, or ".5" would read as 5.
_NOTE_NUMBER = re.compile(r"(\d+):(\d{1,2}(?:\.\d+)?)|\d*\.\d+|\d+")
_CUT_KEYS = frozenset({"cut_start_s", "cut_end_s"})
_KEEP_KEYS = frozenset({"keep_start_s", "keep_end_s"})


def note_numbers(note: str) -> list[float]:
    """Every number the note gives, in seconds: m:ss converted, a unit ignored."""
    out: list[float] = []
    for m in _NOTE_NUMBER.finditer(note):
        if m.group(1) is not None:
            out.append(int(m.group(1)) * 60 + float(m.group(2)))
        else:
            out.append(float(m.group(0)))
    return out


def _is_number(value: object) -> bool:
    if not isinstance(value, int | float) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:  # an int past float range (a model's 2**1100)
        return False


def _traced(value: float, candidates: list[float]) -> float | None:
    """The candidate `value` came from (the nearest within NUMBER_TOLERANCE_S), or
    None: check (a), a model number must be one the note gives."""
    near = sorted((abs(c - value), c) for c in candidates if abs(c - value) <= NUMBER_TOLERANCE_S)
    return near[0][1] if near else None


def kept_span(trim: object, note: str, duration_s: float) -> tuple[float, float] | None:
    """The span a model's trim keeps, or None when it fails a check. Pure; see
    `check_span` for the checks and the reason a trim fails."""
    span = check_span(trim, note, duration_s)
    return span if isinstance(span, tuple) else None


def check_span(trim: object, note: str, duration_s: float) -> tuple[float, float] | dict:
    """The span a model's trim keeps, or the drop record saying why it can't be cut:
    `{"reason", "duration_s"}`, plus the `start_s`/`end_s` it read once there is a
    span. Pure.

    The model decides whether the note asks for a cut and answers in one of two
    shapes (prompts/edit_intent.md); code checks only three things (D14):
    (a) every number traces to the note (`note_numbers`), and the cut then uses
        the note's number, not the model's rounding of it. A keep bound may also
        be a clip end (0, or the length, which the model is given) or the length
        minus a note number ("keep the last 8 seconds"). Reason `not_in_note`;
    (b) the kept span is computed from the clip's real duration: a cut of N from
        the start and M from the end keeps N → duration − M;
    (c) the span lies within the clip (an end up to END_SNAP_S past it is the
        clip's end) and is at least TRIM_MIN_S long. Reasons `past_end`,
        `nothing_left` (it ends where or before it starts), `too_short`.
    A malformed shape (mixed keys, a non-number, a negative) is `unreadable`."""
    unreadable = {"reason": "unreadable", "duration_s": duration_s}
    not_in_note = {"reason": "not_in_note", "duration_s": duration_s}
    if not isinstance(trim, dict) or not trim:
        return unreadable
    keys = set(trim)
    numbers = note_numbers(note)
    if keys <= _CUT_KEYS:
        cuts: dict[str, float] = {}
        for key in _CUT_KEYS:
            value = trim.get(key)
            if value is None or value == 0:
                cuts[key] = 0.0
                continue
            if not _is_number(value) or value < 0:
                return unreadable
            traced = _traced(float(value), numbers)
            if traced is None:
                return not_in_note
            cuts[key] = traced
        start, end = cuts["cut_start_s"], duration_s - cuts["cut_end_s"]
    elif keys == _KEEP_KEYS:
        if not all(_is_number(trim[k]) for k in _KEEP_KEYS):
            return unreadable
        from_end = [duration_s - n for n in numbers]
        traced_start = _traced(float(trim["keep_start_s"]), [*numbers, 0.0, *from_end])
        traced_end = _traced(float(trim["keep_end_s"]), [*numbers, duration_s, *from_end])
        if traced_start is None or traced_end is None:
            return not_in_note
        start, end = traced_start, traced_end
    else:
        return unreadable
    dropped = {"start_s": start, "end_s": end, "duration_s": duration_s}
    if duration_s < end <= duration_s + END_SNAP_S:
        end = duration_s
    if end > duration_s or start >= duration_s:
        return {"reason": "past_end", **dropped}
    if start >= end:
        return {"reason": "nothing_left", **dropped}
    if end - start < TRIM_MIN_S:
        return {"reason": "too_short", **dropped}
    return start, end


def validate_intent(raw: object, note: str, duration_s: float) -> dict:
    """Normalize a model's intent answer to `{"trim": {"start_s", "end_s"} | None,
    "analysis_note": str}`. Pure.

    A non-dict answer raises `IntentFailed("bad_intent")`: nothing was understood.
    A trim that fails `check_span`'s checks is dropped to no trim, and the result
    carries its drop record as `trim_dropped` so the result line says why nothing
    was cut (`clip_edit.trim_dropped_text`) instead of reading as a plain success;
    the reanalysis still runs. A span that keeps everything is no trim either
    (reason `keeps_all`). When the model itself declines a cut the note asked for,
    its `no_trim_reason` sentence is kept as `trim_declined` (trimmed, without a
    final period, capped at DECLINE_REASON_MAX_CHARS) so the owner reads why
    (`clip_edit.request_dict`); a blank or non-string reason is no decline, since
    most no-trim notes never asked for a cut. Whenever the result is no trim, the
    analysis gets the owner's whole note, never the model's rewording (which could
    blank it and silently turn a note into a plain re-run)."""
    if not isinstance(raw, dict):
        raise IntentFailed("bad_intent")
    no_trim = {"trim": None, "analysis_note": note}
    trim = raw.get("trim")
    if trim is None:
        reason = raw.get("no_trim_reason")
        reason = reason.strip().rstrip(".").strip() if isinstance(reason, str) else ""
        if reason:
            return {**no_trim, "trim_declined": reason[:DECLINE_REASON_MAX_CHARS]}
        return no_trim
    span = check_span(trim, note, duration_s)
    if not isinstance(span, tuple):
        return {**no_trim, "trim_dropped": span}
    start, end = span
    if start < KEEP_ALL_S and end > duration_s - KEEP_ALL_S:
        return {**no_trim, "trim_dropped": {
            "reason": "keeps_all", "start_s": start, "end_s": end, "duration_s": duration_s,
        }}
    analysis_note = raw.get("analysis_note")
    if not isinstance(analysis_note, str):
        analysis_note = note
    return {"trim": {"start_s": start, "end_s": end}, "analysis_note": analysis_note.strip()}


def intent_messages(note: str, duration_s: float) -> list[dict]:
    """The intent parse's chat messages, shared by the DGX and OpenAI calls and the
    live phrasing-table passes (tests/test_edit_intent.py,
    tests/test_edit_intent_openai.py)."""
    return [
        {"role": "system", "content": _INTENT_PROMPT.read_text(encoding="utf-8")},
        {"role": "user", "content": f"Clip length: {duration_s:.1f}s.\nOwner's instruction: {note}"},
    ]


def parse_intent(
    note: str, duration_s: float, settings: Settings, *, prior_error: str | None,
    clip_id: int | None = None, session_key: str | None = None,
) -> dict:
    """Work out what the owner's note asks for: `{"trim", "analysis_note",
    "provider", "model"}` (validated by `validate_intent`), plus `gemini_key_tier`
    ("free"/"paid") on a Gemini parse. Raises `IntentFailed` before anything is
    cut. `clip_id` only labels the log line when a paid cloud provider answers;
    `session_key` (`dgx_http.session_key`) keys the DGX call to its router session:
    the edit request's own in production, so the parse and its reanalysis group together.

    A blank note is the plain re-run, with no model call. Otherwise a text-only
    DGX call (the same alias, bounded by `edit_intent_timeout_s`), then on a
    DGX-unavailable kind the analysis's own `wait_first` rule (see
    detect._cloud_fallback): a first router refusal (`detect._DGX_WAIT_FIRST`) fails
    the request so the source is never cut while the analysis can't run, and any other
    outage (or a second consecutive refusal) walks the cloud fallback:
    `detect.call_gemini_text` when configured, then `openai_client.chat` when
    `openai_configured` and `openai_intent_enabled` are both set."""
    note = (note or "").strip()
    if not note:
        return {"trim": None, "analysis_note": "", "provider": None, "model": None}
    messages = intent_messages(note, duration_s)
    diag: dict[str, Any] = {}
    # `timeout_s`, not a dgx_timeout_s override, so a router still queueing us past the
    # bound reads as the caller's own `dgx_timeout` (no cooldown, no health alert).
    raw = detect.call_vlm(
        messages, settings, diag, timeout_s=settings.edit_intent_timeout_s,
        component="edit-intent",
        session_key=session_key,
    )
    if raw is not None:
        return {
            **validate_intent(raw, note, duration_s),
            "provider": "dgx",
            "model": diag.get("model"),
        }
    kind = diag.get("error", "vlm_failed")
    detail: dict[str, Any] = (
        {"error_detail": diag["error_detail"]} if "error_detail" in diag else {}
    )
    wait_first = kind in detect._DGX_WAIT_FIRST and prior_error not in detect._DGX_WAIT_FIRST
    use_openai = settings.openai_configured and settings.openai_intent_enabled
    if kind not in detect._DGX_UNAVAILABLE or wait_first or not (
        settings.gemini_configured or use_openai
    ):
        raise IntentFailed(kind, dgx_error=kind, detail=detail)

    chain: list[dict[str, Any]] = []
    if settings.gemini_configured:
        gdiag: dict[str, Any] = {}
        raw = detect.call_gemini_text(
            messages[0]["content"], messages[1]["content"], settings, gdiag,
            timeout_s=settings.edit_intent_timeout_s, clip_id=clip_id,
        )
        if "gemini_attempts" in gdiag:
            detail["gemini_attempts"] = gdiag["gemini_attempts"]
        if raw is not None:
            try:
                validated = validate_intent(raw, note, duration_s)
            except IntentFailed as exc:
                # A non-dict Gemini answer still falls through to OpenAI when enabled,
                # because every Gemini failure means the cloud hop didn't answer cleanly.
                if not use_openai or exc.kind != "bad_intent":
                    raise
                chain.append({"provider": "gemini", "kind": exc.kind})
            else:
                return {
                    **validated,
                    "provider": "gemini",
                    "model": gdiag.get("gemini_model"),
                    "gemini_key_tier": gdiag.get("gemini_key_tier"),
                }
        else:
            gerr = gdiag.get("error", "gemini_failed")
            gdetail = gdiag.get("error_detail")
            if not use_openai:
                if gdetail is not None:
                    detail["fallback_error_detail"] = gdetail
                raise IntentFailed(f"gemini:{gerr}", dgx_error=kind, detail=detail)
            hop: dict[str, Any] = {"provider": "gemini", "kind": gerr}
            if gdetail is not None:
                hop["detail"] = gdetail
            chain.append(hop)

    odiag: dict[str, Any] = {}
    label = f"clip {clip_id}" if clip_id is not None else None
    content = openai_client.chat(
        messages, settings, odiag, timeout_s=settings.edit_intent_timeout_s, label=label,
    )
    raw = None
    if content is not None:
        raw = detect._parse_content(content)
        if raw is None:
            odiag["error"] = "openai_bad_json"
            if content.strip():
                odiag["error_detail"] = {"body": redact(content)}
    if raw is None:
        oerr = odiag.get("error", "openai_failed")
        odetail = odiag.get("error_detail")
        hop = {"provider": "openai", "kind": oerr}
        if odetail is not None:
            hop["detail"] = odetail
        chain.append(hop)
        if odetail is not None:
            detail["fallback_error_detail"] = odetail
        detail["fallback_chain"] = chain
        raise IntentFailed(f"openai:{oerr}", dgx_error=kind, detail=detail)
    return {
        **validate_intent(raw, note, duration_s),
        "provider": "openai",
        "model": odiag.get("openai_model"),
    }
