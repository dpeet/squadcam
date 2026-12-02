"""Slack export module (R6 / D4 pluggable export / D6+D10 DM-first ladder).

The DM-first rung of the confidence ladder: DM the clip owner the bare video,
then a Block Kit card (title · caption · AI verdict · moment timeline · co-op
angles · Watch link; no poster hero, because the video sits right above it) with a **"Post to #channel" button** (plus Delete / Reanalyze or trim / Undo trim / Try again); the owner's
click posts the clip to the game's channel (SQUADCAM_SLACK_CHANNEL when it has none) and is the precision label that calibrates
the auto-post bar (D10). Auto-post is NOT in scope here — only the button posts.
A second button (and the web clip page) sends the clip to SQUADCAM_SLACK_BROS_CHANNEL on
its own export rows — see BROS_TARGET and `send_to_bros`.

Channel and shared-channel posts upload the solo/lead video bare and follow it with a card
(`build_channel_card`, no poster hero either). `build_app` also serves `link_shared`
(Work Object unfurls), `entity_details_requested` (the side panel,
`present_clip_details`) and `app_home_opened` (`publish_home`). Posters reach Slack
two ways: a Work Object's `preview` is a bot-private Slack file (`ensure_poster_file`),
and a Home tab card's hero is a poster-only signed link (`public_embed.poster_url`),
because a bot-private file showed as a broken image in a card's `hero_image`.

Socket Mode (not a public webhook) because the app is tailnet-only and must not
expose a public callback URL: the bot dials out to Slack over a websocket.

INERT unless both SQUADCAM_SLACK_* tokens and SQUADCAM_SLACK_CHANNEL are set — dm_owner no-ops (logs once) and the
listener never starts — so the app runs fine without Slack configured.

The real work lives in plain functions that take a `WebClient` (`dm_owner`,
`post_clip_to_channel`); the Socket Mode handler is thin glue that delegates to
them, so tests exercise the logic with a mocked client and no live Slack.

USER-SIDE PREREQUISITE (cannot be done in code): a Slack app with
  - a bot token (xoxb-…) → SQUADCAM_SLACK_BOT_TOKEN, with the scopes, events and
    features in docs/reference/slack-app-manifest.yaml (the live app's manifest).
    This module relies on chat:write, chat:write.public, im:write, files:write
    (inline video upload), files:read, and channels:read + groups:read (resolve
    #channel names → ids).
  - an app-level token (xapp-…) with scope connections:write → SQUADCAM_SLACK_APP_TOKEN
  - Socket Mode enabled + Interactivity on, and the bot invited to the target
    channel(s) → SQUADCAM_SLACK_CHANNEL. Co-op/game clips post to the per-game channel.

Clips are shared as INLINE video uploads (watch without leaving Slack — D11), NOT
remote-file links; that's why the rendition is bitrate-capped (D9) so the upload
fits the server's 50↑. remote_files:* is held only for the documented fallback path.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError
from slack_sdk.web.slack_response import SlackResponse
from sqlmodel import Session, select

from . import clip_edit
from .auto_edit import _clock, edit_view, live_copy, served_duration_s, to_copy_time
from .clip_delete import (
    ClipDeleteError,
    ClipNotFound,
    ClipStatusConflict,
    FilenameMismatch,
    OwnerMismatch,
    delete_clip_core,
)
from .config import Settings, get_settings
from .db import engine
from .errors import describe, summarize
from .models import (
    Clip,
    ClipEditRequest,
    CoopGroup,
    Export,
    ExportStatus,
    Game,
    User,
    is_published,
    naive_utc,
    utcnow,
)

log = logging.getLogger("squadcam.export.slack")

# action_id on the button; the Socket Mode handler is registered against it. The
# clicked clip id rides in the button's `value` (Slack echoes it back in the event).
POST_ACTION_ID = "kf_post_to_channel"
# action_id on the Delete button; registered against _on_delete in build_app. The
# value carries JSON {clip_id, original_filename} — the filename is the rowid-reuse
# guard (a DM card lives for weeks; SQLite reuses rowids here), checked exactly as
# the web route's 409.
DELETE_ACTION_ID = "kf_delete_clip"
# clip-reanalyze: the "Reanalyze or trim" button opens a modal (value JSON {clip_id,
# original_filename}, the same rowid guard as Delete); its submission arrives on
# the modal's callback_id. "Try again" on a failed request carries {clip_id,
# request_id}, checked against each other by clip_edit.retry_request.
INSTRUCT_ACTION_ID = "kf_open_instruct"
INSTRUCT_SUBMIT_CALLBACK_ID = "kf_instruct_submit"
EDIT_RETRY_ACTION_ID = "kf_edit_retry"
# "Undo trim" on a trimmed clip's card (value JSON {clip_id, original_filename},
# the Delete button's rowid guard); owner only, like the other edit buttons.
UNDO_TRIM_ACTION_ID = "kf_undo_trim"
# The auto editor (docs/todo/auto-editor.md): "Undo trim" on a live edited copy,
# and "Trim" / "Keep whole" on a pending story proposal. Value JSON {clip_id,
# original_filename}, the Delete button's rowid guard; owner only, like Undo trim.
AUTO_UNDO_ACTION_ID = "kf_auto_edit_undo"
AUTO_APPLY_ACTION_ID = "kf_auto_edit_apply"
AUTO_KEEP_ACTION_ID = "kf_auto_edit_keep"
# The card's bound on the proposal's story, the same 200 chars validate_verdict keeps.
_STORY_MAX_CHARS = 200
# Shared-channel send button (docs/complete/shared-channel-send-button-2026-10.md): value JSON {clip_id,
# original_filename}, the Delete button's rowid guard. Open to whoever clicks, like
# Post — only the owner sees the DM card anyway.
BROS_ACTION_ID = "kf_send_bros"
# "Post" on an unfurled clip link's Work Object (slack-work-objects 1.4): value JSON
# {clip_id, original_filename}, the Delete button's rowid guard; owner only.
ENTITY_POST_ACTION_ID = "kf_entity_post"
# The Work Object's "Watch in Squadcam" url button: acked and ignored, like the Home
# tab's Open buttons, because a url button still sends Slack an action.
ENTITY_WATCH_ACTION_ID = "kf_entity_watch"
# The Home tab (docs/todo/slack-app-home.md): Post on a "waiting on you" row, value
# JSON {clip_id, original_filename} like the DM buttons; owner only. Its "Open" link
# buttons carry ids under HOME_OPEN_ACTION_PREFIX, acked and ignored, because a url
# button still sends Slack an action.
HOME_POST_ACTION_ID = "kf_home_post"
HOME_OPEN_ACTION_PREFIX = "kf_home_open"
# exports.target values: the game-channel Post row (also the DM card's row), and the
# shared-channel row, kept separate so a send there never reads as posted to the game
# channel (every posted-state reader filters on target).
SLACK_TARGET = "slack"
BROS_TARGET = "slack:bros"
# A Slack channel id (C…/G…), which mrkdwn renders as a channel link via <#id>; a
# #name (SQUADCAM_SLACK_CHANNEL may hold one) is shown as plain text instead.
_CHANNEL_ID_RE = re.compile(r"^[CG][A-Z0-9]+$")
# The modal's one input: its block_id is the key a view_submission error targets.
_NOTE_BLOCK_ID = "note"
_NOTE_ACTION_ID = "note_input"
# The web box's copy (ClipInstruct.tsx), which carries the trim example in its
# hint line instead, because its phone-width placeholder clipped it.
_NOTE_PLACEHOLDER = (
    "Tell the AI what matters — “the ragdoll at 0:37 is the whole point” — "
    "or ask for a trim: “keep 10–18s”."
)
_NOTE_HINT = "Trims permanently cut the original on the capture PC."
_NOT_OWNER = "Only the clip's owner can do this."
_UNVERIFIED = "Couldn't verify who you are."
_SOMETHING_WRONG = "Something went wrong — try again."

_inert_logged = False


def _log_inert_once() -> None:
    global _inert_logged
    if not _inert_logged:
        log.info("Slack export INERT — SQUADCAM_SLACK_BOT_TOKEN/APP_TOKEN/CHANNEL not all set; no-op")
        _inert_logged = True


def _web_client(settings: Settings) -> WebClient:
    return WebClient(token=settings.slack_bot_token)


# Human-readable "why we're swapping" for the alert (mirrors detect._select_model).
_SWAP_REASON_TEXT = {
    "none_loaded": "nothing was loaded",
    "resident_not_vision": "the resident model has no vision",
    "resident_not_allowlisted": "the resident vision model isn't allowlisted",
    "prefer_disabled": "prefer-resident is disabled (SQUADCAM_DGX_PREFER_LOADED_VISION=false)",
    "no_model_list": "the model list was unreadable",
}


def notify_dgx_swap(
    settings: Settings, *, chosen: str, resident: list[str], reason: str
) -> None:
    """DM the owner when a DGX request will force a model-server cold-load.

    Fired by detect.call_vlm whenever the model it must POST isn't already resident
    (covers both "a swap is needed" and "the resident model isn't allowlisted"). A
    cold load costs minutes; this is the heads-up. `resident` is the currently-loaded
    model ids (call_vlm already computed them — this function doesn't re-derive
    the model server's shape). DMs slack_owner_user_id; falls back to slack_channel when
    that's unset. No-op (logs once) when Slack isn't configured — like the rest of
    this module, it must never block detection.
    """
    if not settings.slack_configured:
        _log_inert_once()
        return
    # Escape the box-supplied ids: a backtick in an id would otherwise break the code
    # span and let mrkdwn (e.g. <!channel>) through. Trusted box, but cheap defense.
    resident_text = ", ".join(f"`{mrkdwn_escape(r)}`" for r in resident) if resident else "nothing"
    why = _SWAP_REASON_TEXT.get(reason, reason)
    text = (
        f":arrows_counterclockwise: *DGX model swap* — scoring will cold-load "
        f"`{chosen}` (a few minutes). Resident: {resident_text}; {why}."
    )
    client = _web_client(settings)
    if settings.slack_owner_user_id:
        # Open (or reuse) the IM with the owner, then post into that DM channel.
        im = client.conversations_open(users=settings.slack_owner_user_id)
        client.chat_postMessage(channel=im["channel"]["id"], text=text)
    else:
        # No owner id set — fall back to the channel so the alert still lands.
        client.chat_postMessage(channel=settings.slack_channel or "", text=text)


_HEALTH_STATUS_TEXT = {
    "no_vision": "no vision capacity is serving (router 503)",
    "unreachable": "it isn't answering",
    "error": "it answered with an error",
    "down": "its calls are failing",
}


def notify_health(
    settings: Settings, *, service: str, status: str, previous: str, detail: str | None
) -> None:
    """DM the owner that `service` (DGX or ASR) changed state; fired by health.observe
    when real DGX or ASR calls start or stop failing.

    Same recipient rule as notify_dgx_swap: slack_owner_user_id, else slack_channel.
    Raises on a Slack error so the caller can retry on its next call."""
    if not settings.slack_configured:
        _log_inert_once()
        return
    if status == "ok":
        text = f":large_green_circle: *{service} recovered* — was {previous}."
    else:
        impact = ("clips fall back to Gemini, then OpenAI" if service == "DGX"
                  else "clips get no transcript")
        why = _HEALTH_STATUS_TEXT.get(status, status)
        text = f":red_circle: *{service} is failing* — {why}; {impact} until it recovers."
        if detail:
            text += f"\n`{mrkdwn_escape(detail[:200])}`"
    client = _web_client(settings)
    if settings.slack_owner_user_id:
        im = client.conversations_open(users=settings.slack_owner_user_id)
        client.chat_postMessage(channel=im["channel"]["id"], text=text)
    else:
        client.chat_postMessage(channel=settings.slack_channel or "", text=text)


def clip_title(clip: Clip, game_name: str | None, tz: str | None) -> str:
    """Title fallback (DESIGN.md): "{game} · {capture-time}" when a clip is untitled.

    Shared with the feed (app._clip_dict) — it lives here, not in app.py, because
    app imports this module and the reverse import would be a cycle. The time is
    rendered in the owner's zone: two clips of the same game are otherwise
    indistinguishable in a list. Falls back to the filename stem with no game, and
    drops the time when the capture-time never resolved.
    """
    base = game_name or Path(clip.original_filename).stem
    when = clip.capture_time_utc
    if when is None:
        return base
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)  # SQLite drops tzinfo on read
    if tz:
        when = when.astimezone(ZoneInfo(tz))
    return f"{base} · {when:%b %d, %H:%M}"


# C-locale `%b` plus zero-padded `%d`. A locale that localizes `%b` simply
# fails this guard and the full title is kept.
_FALLBACK_TIME = re.compile(
    r"^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{2}, \d{2}:\d{2}$"
)


def display_title(
    title: str,
    clip: Clip,
    game_name: str | None,
    tz: str | None,
    aliases: list[str] | None = None,
) -> str:
    """Short display of a title that is exactly `clip_title`'s fallback.

    The worker stores that string when a clip has no title yet, and a later
    game rename keeps the old name on `Game.aliases` without rewriting it.
    Equality with one of those recomputed strings is what makes a title a
    fallback: a saved title that only looks like "{game} · {time}" stays.
    The time pattern is a second guard so a future `clip_title` shape is not
    chopped. No game name means there is no fallback to strip.
    """
    if not game_name:
        return title
    names: list[str] = []
    for name in (game_name, *(aliases or [])):
        if name and name not in names:
            names.append(name)
    for name in names:
        # clip_title resolves tz. A bad zone used to throw only for untitled
        # clips; this runs for every titled clip, so ZoneInfoNotFoundError and
        # the ValueError ZoneInfo raises for a path-like key keep the stored
        # title instead of 500ing the feed.
        try:
            fallback = clip_title(clip, name, tz)
        except (ZoneInfoNotFoundError, ValueError):
            return title
        if title != fallback:
            continue
        prefix = f"{name} · "
        if not title.startswith(prefix):
            continue
        rest = title[len(prefix) :]
        if _FALLBACK_TIME.fullmatch(rest):
            return rest
    return title


def mrkdwn_escape(text: str) -> str:
    """Escape Slack mrkdwn's three reserved characters (docs.slack.dev/messaging).

    `&` must go first — escaping it after `<`/`>` would double-escape the
    entities those two just introduced (turning `&lt;` into `&amp;lt;`).
    """
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _posted_current(export: Export | None, clip: Clip | None) -> bool:
    """True when the clip's channel post shows its current state: a POSTED export
    made at or after the clip's last edit (clip-reanalyze). An edit after the post
    makes it stale, so the clip can be posted again; the first channel message is
    left alone."""
    if export is None or export.status != ExportStatus.POSTED:
        return False
    edited_at = clip.edited_at if clip is not None else None
    if edited_at is None:
        return True
    if export.posted_at is None:
        return False
    return naive_utc(export.posted_at) >= naive_utc(edited_at)


def _slack_export(session: Session, clip_id: int, target: str = SLACK_TARGET) -> Export | None:
    return session.exec(
        select(Export).where(Export.clip_id == clip_id, Export.target == target)
    ).first()


def is_posted(session: Session, clip_id: int, target: str = SLACK_TARGET) -> bool:
    """True when a current channel export exists — the idempotency guard (R6)."""
    return _posted_current(
        _slack_export(session, clip_id, target), session.get(Clip, clip_id)
    )


def _posted_rows(session: Session, target: str = SLACK_TARGET) -> list[tuple[Export, Clip]]:
    return list(session.exec(
        select(Export, Clip)
        .join(Clip, Clip.id == Export.clip_id)  # ty: ignore[invalid-argument-type]
        .where(Export.target == target, Export.status == ExportStatus.POSTED)
    ).all())


def posted_clip_ids(session: Session, target: str = SLACK_TARGET) -> set[int]:
    """Clip ids with a current channel export — one query for a whole feed page."""
    return {e.clip_id for e, c in _posted_rows(session, target) if _posted_current(e, c)}


def stale_posted_clip_ids(session: Session, target: str = SLACK_TARGET) -> set[int]:
    """Clip ids posted before their last edit — they can be posted again, and the
    UI labels the button "Post again" rather than reading as never posted."""
    return {e.clip_id for e, c in _posted_rows(session, target) if not _posted_current(e, c)}


def _extract_verdict(detection_json: dict | None) -> dict | None:
    """The AI verdict fields the DM card surfaces (D10 v1), or None when a clip
    has no usable verdict — detection off, still pending, or a degrade record
    (which carries an `error` and no `confidence`). Keeps the card's verdict
    branch off any malformed/partial detection row."""
    if not detection_json or "error" in detection_json or "confidence" not in detection_json:
        return None
    return {
        "title": detection_json.get("title") or "",
        "confidence": detection_json.get("confidence"),
        "reason": detection_json.get("reason") or "",
        "caption": detection_json.get("caption") or "",
        "auto_post": detection_json.get("auto_post") is True,
        # A reanalysis from the owner's note (clip-reanalyze): its confidence means
        # nothing, so the card shows "rewritten from your note" instead.
        "steered": detection_json.get("steered") is True,
        "note": detection_json.get("note") or "",
    }


def _clip_view(clip: Clip, session: Session) -> dict:
    """Flatten a clip + its owner/game into the fields the card needs."""
    owner = session.get(User, clip.owner_user_id)
    game = session.get(Game, clip.game_id) if clip.game_id else None
    game_name = game.name if game else None
    # The stored title/caption columns are the single source for copy on every
    # Slack surface: detect._persist mirrors the AI verdict's title/caption into
    # them, and a web PATCH overwrites them, so the most recent explicit action
    # wins. `verdict` feeds only the DM judgment line. Same fallback shape as
    # app._clip_dict.
    title = clip.title or clip_title(clip, game_name, owner.tz if owner else None)
    return {
        "clip_id": clip.id,
        "original_filename": clip.original_filename,  # rowid-reuse guard on the Delete button
        "title": title,
        "user": owner.gamertag if owner else "unknown",
        "owner_slack_user_id": owner.slack_user_id if owner else None,
        "game": game_name,
        "game_channel": game.slack_channel if game else None,  # per-game routing (R6)
        "caption": clip.caption,
        "verdict": _extract_verdict(clip.detection_json),  # AI judgment (D10 v1, 3.2)
        "web_rendition_path": clip.web_rendition_path,
        "posted_stale": is_posted_stale(session, clip),  # "Post again" (clip-reanalyze)
    }


def is_posted_stale(session: Session, clip: Clip, target: str = SLACK_TARGET) -> bool:
    """POSTED, but edited since (see _posted_current)."""
    assert clip.id is not None
    export = _slack_export(session, clip.id, target)
    return (
        export is not None
        and export.status == ExportStatus.POSTED
        and not _posted_current(export, clip)
    )


def _headline(view: dict) -> str:
    """The card's bold headline: the stored title (see _clip_view)."""
    return view["title"]


def _subtitle(view: dict) -> str | None:
    """The stored caption as a second line, when it has one distinct from the
    headline."""
    caption = view.get("caption")
    if caption and caption != view["title"]:
        return caption
    return None


def resolve_channel(view: dict, settings: Settings) -> str:
    """The channel a clip posts to: its game's channel, else the global fallback.

    Per-game routing (e.g. Battlefield → its own channel); SQUADCAM_SLACK_CHANNEL catches
    games with no channel set and clips with no game.
    """
    return view.get("game_channel") or settings.slack_channel or ""


def _verdict_line(verdict: dict) -> str:
    """The DM-only judgment line (D10 v1): should-it-ship + confidence + why. Shown
    to the owner to decide, NOT carried to the channel post. A steered verdict
    (clip-reanalyze) replaces the should-it-ship + confidence half, because the note
    already made that call and its confidence is meaningless."""
    line = _verdict_head(verdict)
    if verdict["reason"]:
        line += f"\n{mrkdwn_escape(verdict['reason'])}"
    return line


def _verdict_head(verdict: dict) -> str:
    """`_verdict_line` without the reason: the rich card's subtitle."""
    if verdict.get("steered"):
        return ":robot_face: Rewritten from your note"
    conf = verdict["confidence"]
    conf_str = f"{conf:.0%}" if isinstance(conf, (int, float)) else "?"
    ship = "ship it" if verdict["auto_post"] else "your call"
    return f":robot_face: *{ship}* · {conf_str} confidence"


def dm_content_text(view: dict) -> str:
    """The text-only DM card's headline section (D10 v1; message 2, under the bare video):
    the stored title in bold + the stored caption as the description. The
    judgment line, Watch link and buttons follow it in the same card (build_dm_card)."""
    text = f"*{mrkdwn_escape(_headline(view))}*"
    subtitle = _subtitle(view)
    if subtitle:
        text += f"\n{mrkdwn_escape(subtitle)}"
    return text


def _edit_status_line(edit: dict | None) -> str | None:
    """The card's context line for the clip's latest edit request (clip-reanalyze),
    or None when it has none. The note and error are user/runner text, so escaped."""
    if not edit:
        return None
    status, note = edit.get("status"), mrkdwn_escape(edit.get("note") or "")
    kind = edit.get("kind")
    if kind == clip_edit.AUTO_EDIT_KIND or kind == clip_edit.UNDO_AUTO_EDIT_KIND:
        return _auto_status_line(edit)
    # From here the kind is None (a note) or clip_edit.UNDO_KIND.
    if status == "running" and edit.get("stage_label"):
        # The runner's current step (clip_edit._set_stage re-renders on each change).
        line = f":hourglass_flowing_sand: {edit['stage_label']}"
        span = edit.get("trim_span")
        if span and span not in edit["stage_label"]:
            # D1 has no confirm, so the parsed cut stays visible past the cutting step.
            line = f":hourglass_flowing_sand: Trimming to {span} · {edit['stage_label']}"
        return f"{line} Your note: “{note}”" if note else line
    if status in ("queued", "running"):
        if kind == clip_edit.UNDO_KIND:
            return ":hourglass_flowing_sand: Undoing the trim…"
        if edit.get("trim_span"):
            # D1 has no confirm, so the parsed cut shows while it runs.
            return (f":hourglass_flowing_sand: Trimming to {edit['trim_span']}… "
                    f"Your note: “{note}”")
        if note:
            return f":hourglass_flowing_sand: Working on your note: “{note}”"
        return ":hourglass_flowing_sand: Re-running the analysis…"
    if status == "done" and edit.get("trim_result"):
        # A dropped trim is a warning: the analysis ran but the cut asked for didn't.
        mark = ":warning:" if edit.get("trim_dropped") else ":white_check_mark:"
        # Escaped, because a declined trim's reason is the model's own words.
        line = f"{mark} {mrkdwn_escape(edit['trim_result'])}"
        return f"{line}. Your note: “{note}”" if note else line
    if status == "done":
        # An empty note is the plain re-run; "from your note" would name a note
        # that doesn't exist.
        return ":white_check_mark: Updated from your note" if note else ":white_check_mark: Re-ran the analysis"
    if status == "failed":
        return f":warning: {mrkdwn_escape(edit.get('error') or 'That didn’t work. Try again.')}"
    return None


def _auto_status_line(edit: dict) -> str | None:
    """`_edit_status_line` for the auto editor's Apply and Undo, which carry no note
    and run no analysis."""
    status = edit.get("status")
    if status in ("queued", "running"):
        if edit.get("kind") == clip_edit.AUTO_EDIT_KIND:
            return ":hourglass_flowing_sand: Applying the trim…"
        if edit.get("undo_to") == "junk":
            return ":hourglass_flowing_sand: Restoring the auto trim…"
        return ":hourglass_flowing_sand: Restoring the untrimmed clip…"
    if status == "done" and edit.get("trim_result"):
        return f":white_check_mark: {edit['trim_result']}"
    if status == "failed":
        return f":warning: {mrkdwn_escape(edit.get('error') or 'That didn’t work. Try again.')}"
    return None


def _auto_edit_blocks(auto: dict | None) -> list[dict]:
    """The auto editor's lines: the cut made ("Trimmed 0:00–0:11: previous life,
    deploy screen") as context while a copy is live, and the pending story proposal
    ("Trim to 0:35–0:45? story: …", in copy time) as a section with no accessory,
    because its buttons ride the card's one actions block."""
    if not auto:
        return []
    blocks: list[dict] = []
    if auto.get("live") and auto.get("trimmed_text"):
        blocks.append({"type": "context",
                       "elements": [{"type": "mrkdwn", "text": f":scissors: {auto['trimmed_text']}"}]})
    proposal = auto.get("proposal") or {}
    if auto.get("proposal_span") and proposal.get("decision") == "pending":
        story = str(proposal.get("story") or "")[:_STORY_MAX_CHARS]
        text = f"Trim to {auto['proposal_span']}?"
        if story:
            text += f" story: {mrkdwn_escape(story)}"
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": text}})
    return blocks


def _trim_awaiting_analysis(edit: dict | None) -> bool:
    """A failed request whose trim landed but whose analysis didn't: the case
    clip_edit.blocking_request refuses Post for, so the card omits the button."""
    if not edit or edit.get("status") != "failed":
        return False
    return clip_edit.trim_awaits_analysis(edit.get("result"))


# Slack's documented card-block limits (blocks.validate rejects one char over), and the
# timeline's own bounds: a context block holds at most 10 elements, and the timeline
# keeps to that count even in its single element so it stays one glanceable row.
CARD_TITLE_MAX = 150
CARD_SUBTITLE_MAX = 150
CARD_BODY_MAX = 200
CARD_SUBTEXT_MAX = 200
TIMELINE_MAX_ITEMS = 10
_TIMELINE_LABEL_MAX = 60
SECTION_TEXT_MAX = 3000


def _shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _card_blocks(
    *,
    title: str,
    subtitle: str | None = None,
    body: str | None = None,
    subtext: str | None = None,
    image_url: str | None = None,
) -> list[dict]:
    """A rich card's lead: one `card` block (an optional poster hero from a public
    `image_url`, title, an mrkdwn subtitle, `body` and `subtext` as raw text, escaped
    here). The hero is a URL, never a `slack_file`, because a bot-private poster file
    rendered as a broken image in a card hero (live check 2026-11-13). A body or
    subtext too long for the card follows it whole as a section, as the text-only card
    shows it; the title is shortened instead, because a card with no title reads as
    broken and the full title still rides the message `text`."""
    card: dict = {"type": "card"}
    after: list[dict] = []
    if image_url:
        card["hero_image"] = {"type": "image", "image_url": image_url, "alt_text": "Clip poster"}
    if title:
        card["title"] = {"type": "plain_text", "text": _shorten(title, CARD_TITLE_MAX)}
    if subtitle:
        card["subtitle"] = {"type": "mrkdwn", "text": _shorten(subtitle, CARD_SUBTITLE_MAX)}
    for key, raw, limit in (("body", body, CARD_BODY_MAX), ("subtext", subtext, CARD_SUBTEXT_MAX)):
        if not raw:
            continue
        text = mrkdwn_escape(raw)
        if len(text) <= limit:
            card[key] = {"type": "mrkdwn", "text": text}
        else:
            after.append({"type": "section",
                          "text": {"type": "mrkdwn", "text": _shorten(text, SECTION_TEXT_MAX)}})
    return [card, *after]


def _dm_card_blocks(view: dict) -> list[dict]:
    """The DM card's lead (`_card_blocks`): title, the verdict line, caption and the
    verdict's reason. No poster hero, because the clip's video sits right above the
    card."""
    verdict = view.get("verdict")
    return _card_blocks(
        title=_headline(view),
        subtitle=_verdict_head(verdict) if verdict else None,
        body=_subtitle(view),
        subtext=verdict["reason"] if verdict else None,
    )


def _moment_timeline(clip: Clip) -> list[tuple[float, str]]:
    """The card's moment row as (seconds, label) on the served video's clock, at most
    TIMELINE_MAX_ITEMS: the HUD timeline's owner kills and banners, else the verdict's
    segments (most clips have no HUD read: non-BF6, or HUD off). Weapon `icon_class`
    is left out, because it is unreliable (hud-weapon-icon-class)."""
    hud: list[tuple[float, str, bool]] = []  # (t, label, is_banner)
    for ev in (clip.hud_events_json or {}).get("events") or []:
        t = ev.get("t") if isinstance(ev, dict) else None
        if not isinstance(t, (int, float)):
            continue
        if ev.get("kind") == "banner" and ev.get("text"):
            hud.append((float(t), str(ev["text"]), True))
        elif ev.get("kind") == "kill" and ev.get("owner_killer") and not ev.get("pre_existing"):
            hud.append((float(t), f"Killed {ev['victim']}" if ev.get("victim") else "Kill", False))
    items = _served_items(clip, hud)
    if not items:
        segments = (clip.detection_json or {}).get("segments") or []
        items = _served_items(clip, [
            (float(s["start"]), str(s["text"]), False)
            for s in segments
            if isinstance(s, dict) and isinstance(s.get("start"), (int, float)) and s.get("text")
        ])
    # The HUD reader can log one kill line more than once at the same time (it is
    # re-read as it scrolls), and each repeat would use one of the row's slots.
    items = sorted(dict.fromkeys(items), key=lambda item: item[0])
    if len(items) > TIMELINE_MAX_ITEMS:
        # Banners first, because a banner is the stakes line ("SQUAD WIPE"); the
        # remaining slots take an even spread of the rest, because it keeps the
        # clip's arc instead of its first ten seconds.
        banners = [i for i in items if i[2]][:TIMELINE_MAX_ITEMS]
        rest = [i for i in items if not i[2]]
        room = TIMELINE_MAX_ITEMS - len(banners)
        spread = ([rest[round(k * (len(rest) - 1) / (room - 1))] for k in range(room)]
                  if room > 1 else rest[:room])
        items = sorted(banners + spread, key=lambda item: item[0])
    return [(t, _shorten(label, _TIMELINE_LABEL_MAX)) for t, label, _banner in items]


def _served_items(clip: Clip, items: list[tuple[float, str, bool]]) -> list[tuple[float, str, bool]]:
    """Stored (source) times onto the served video's clock: while an edited copy is
    live the owner watches the copy, so times shift by its head cut and items outside
    the kept span drop."""
    if not live_copy(clip):
        return list(items)
    edit = clip.edit_json or {}
    kept = float(edit.get("keep_end") or 0.0) - float(edit.get("keep_start") or 0.0)
    shifted = [(to_copy_time(clip, t), label, banner) for t, label, banner in items]
    return [item for item in shifted if 0.0 <= item[0] <= kept]


def _timeline_stale(edit: dict | None) -> bool:
    """No timeline while an edit is in flight or its trim still awaits analysis: a
    trim clears the HUD read but leaves the verdict's segments on the pre-trim clock
    until the reanalysis replaces them."""
    return bool(edit) and (edit.get("status") in ("queued", "running") or _trim_awaiting_analysis(edit))


def _timeline_block(items: list[tuple[float, str]] | None) -> dict | None:
    if not items:
        return None
    text = "  ·  ".join(f"`{_clock(t)}` {mrkdwn_escape(label)}" for t, label in items)
    return {"type": "context", "elements": [{"type": "mrkdwn", "text": text}]}


def _angles_block(angles: list[tuple[str, str]] | None, label: str = "Other angles") -> dict | None:
    """Co-op angles as links (gamertag, clip link): the DM's other published angles,
    or every angle on a channel group card."""
    if not angles:
        return None
    links = " · ".join(f"<{link}|{mrkdwn_escape(name)}>" for name, link in angles)
    return {"type": "context", "elements": [{"type": "mrkdwn", "text": f":movie_camera: {label}: {links}"}]}


def build_dm_card(
    view: dict, link: str, button_text: str, *, rich: bool = False, settings: Settings | None = None
) -> list[dict]:
    """Block Kit for the DM's info card (message 2), posted right after the bare
    video (message 1): AI title + caption, then the judgment, the Watch link, and
    the Post button — everything-else in one message, so the owner gets the video
    by itself and then all the context together.

    A file-upload message can't carry an interactive button, which is why the
    button lives here and not on the video. The button `value` carries the clip id
    (Slack values are strings). The judgment line is omitted when a clip has no
    verdict yet (detection off/pending). `button_text` is the full label
    (e.g. "Post to #clips" or "Post 2 angles to the Battlefield 6 channel").

    `view["edit"]` (the latest edit request, clip-reanalyze) adds a status line.
    While it is queued/running the card has NO actions block, because Post, Delete,
    and a new request would all 409 mid-run; a failed one adds "Try again".
    `view["auto_edit"]` (auto_edit.edit_view) adds the cut made with "Undo trim" and
    a pending story proposal with "Trim" / "Keep whole" (`_auto_edit_blocks`).

    `rich` (slack-rich-cards) swaps the headline and verdict sections for a `card`
    block (`_dm_card_blocks`, no hero), then the moment
    timeline (`view["timeline"]`) and the other co-op angles (`view["coop_angles"]`);
    everything from the Watch link down is the same either way. The text-only card is
    what `_card_call` resends when Slack rejects the rich blocks."""
    verdict = view.get("verdict")
    if rich:
        blocks: list[dict] = _dm_card_blocks(view)
        for extra in (_timeline_block(view.get("timeline")), _angles_block(view.get("coop_angles"))):
            if extra:
                blocks.append(extra)
    else:
        blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": dm_content_text(view)}}]
        if verdict:
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": _verdict_line(verdict)}})
    blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": f"<{link}|Watch in Squadcam>"}})
    posted_channel = view.get("posted_channel")
    if posted_channel:
        where = f"<#{posted_channel}>" if _CHANNEL_ID_RE.match(posted_channel) else posted_channel
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": f"Posted to {where}"}]})
    bros = view.get("bros")
    bros_line = _bros_status_line(bros, settings)
    if bros_line:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": bros_line}]})
    edit = view.get("edit")
    edit_line = _edit_status_line(edit)
    if edit_line:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": edit_line}]})
    if edit and edit.get("status") in ("queued", "running"):
        return blocks
    auto = view.get("auto_edit")
    blocks.extend(_auto_edit_blocks(auto))
    elements: list[dict] = []
    if not _trim_awaiting_analysis(edit) and not posted_channel:
        elements.append({
            "type": "button",
            "text": {"type": "plain_text", "text": button_text},
            "style": "primary",
            "action_id": POST_ACTION_ID,
            "value": str(view["clip_id"]),
        })
    elements.append({
        # Delete rides beside Post as a SECOND element of this one actions
        # block (not a second block — shape tests index elements[0]). Its
        # value carries the rowid-reuse guard filename as JSON; subscript
        # so a view missing the key fails loud (a Delete button must carry
        # the guard filename — _clip_view guarantees it).
        "type": "button",
        "text": {"type": "plain_text", "text": "Delete"},
        "style": "danger",
        "action_id": DELETE_ACTION_ID,
        "value": json.dumps(
            {"clip_id": view["clip_id"], "original_filename": view["original_filename"]}
        ),
        "confirm": {
            "title": {"type": "plain_text", "text": "Delete this clip?"},
            "text": {
                "type": "mrkdwn",
                "text": "This deletes the clip and its source capture. This can't be undone.",
            },
            "confirm": {"type": "plain_text", "text": "Delete"},
            "deny": {"type": "plain_text", "text": "Cancel"},
            "style": "danger",
        },
    })
    elements.append({
        # Appended third, so Post/Delete keep their indices.
        "type": "button",
        "text": {"type": "plain_text", "text": "Reanalyze or trim"},
        "action_id": INSTRUCT_ACTION_ID,
        "value": json.dumps(
            {"clip_id": view["clip_id"], "original_filename": view["original_filename"]}
        ),
    })
    bros_text = _bros_button_text(bros, settings) if bros else None
    if bros_text and not _trim_awaiting_analysis(edit):
        # After Reanalyze, before the conditional Undo/Try again, so Post/Delete/
        # Reanalyze keep their indices. Hidden under Post's gates.
        elements.append({
            "type": "button",
            "text": {"type": "plain_text", "text": bros_text},
            "action_id": BROS_ACTION_ID,
            "value": json.dumps(
                {"clip_id": view["clip_id"], "original_filename": view["original_filename"]}
            ),
        })
    if edit and edit.get("undo_available"):
        # clip_edit.undo_target decides when it's on offer (right after a trim or
        # an Undo, while the backup exists).
        elements.append({
            "type": "button",
            "text": {"type": "plain_text", "text": "Undo trim"},
            "action_id": UNDO_TRIM_ACTION_ID,
            "value": json.dumps(
                {"clip_id": view["clip_id"], "original_filename": view["original_filename"]}
            ),
        })
    if auto and not _trim_awaiting_analysis(edit):
        # The auto editor's buttons, appended to this one actions block (Slack allows
        # 25 elements) so Post/Delete/Reanalyze keep their indices.
        guard = json.dumps(
            {"clip_id": view["clip_id"], "original_filename": view["original_filename"]}
        )
        if auto.get("live"):
            # An applied story cut over a junk cut undoes back to the junk cut (D2).
            undo_text = "Undo story cut" if auto.get("undo_to") == "junk" else "Undo trim"
            elements.append({
                "type": "button",
                "text": {"type": "plain_text", "text": undo_text},
                "action_id": AUTO_UNDO_ACTION_ID,
                "value": guard,
            })
        if auto.get("proposal_span") and (auto.get("proposal") or {}).get("decision") == "pending":
            elements.append({
                "type": "button",
                "text": {"type": "plain_text", "text": "Trim"},
                "action_id": AUTO_APPLY_ACTION_ID,
                "value": guard,
            })
            elements.append({
                "type": "button",
                "text": {"type": "plain_text", "text": "Keep whole"},
                "action_id": AUTO_KEEP_ACTION_ID,
                "value": guard,
            })
    if edit and edit.get("status") == "failed":
        elements.append({
            "type": "button",
            "text": {"type": "plain_text", "text": "Try again"},
            "action_id": EDIT_RETRY_ACTION_ID,
            "value": json.dumps({"clip_id": view["clip_id"], "request_id": edit["id"]}),
        })
    blocks.append({"type": "actions", "elements": elements})
    return blocks


def build_instruct_modal(clip_id: int, original_filename: str) -> dict:
    """The "Reanalyze or trim" modal: one optional free-text note (an empty note is
    the plain re-run). `private_metadata` carries the clip and its rowid-guard
    filename to the submission handler; `max_length` matches the server's cap."""
    return {
        "type": "modal",
        "callback_id": INSTRUCT_SUBMIT_CALLBACK_ID,
        "title": {"type": "plain_text", "text": "Reanalyze or trim"},
        "submit": {"type": "plain_text", "text": "Send"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "private_metadata": json.dumps({"clip_id": clip_id, "original_filename": original_filename}),
        "blocks": [{
            "type": "input",
            "block_id": _NOTE_BLOCK_ID,
            "optional": True,
            "label": {"type": "plain_text", "text": "Your note"},
            "hint": {"type": "plain_text", "text": _NOTE_HINT},
            "element": {
                "type": "plain_text_input",
                "action_id": _NOTE_ACTION_ID,
                "multiline": True,
                "max_length": clip_edit.NOTE_MAX_CHARS,
                "placeholder": {"type": "plain_text", "text": _NOTE_PLACEHOLDER},
            },
        }],
    }


def build_deleted_card(*, reason: str) -> list[dict]:
    """Block Kit for the retired card after a delete (or a stale/gone clip): a
    section noting the outcome + a context line, and — the load-bearing part — NO
    actions block, so neither Post nor Delete can outlive the clip (R3). Used by
    the handler's chat.update to strip both buttons off the DM message.

    `reason` is the section text (e.g. "Deleted." / "This clip is no longer
    available.").
    """
    return [
        {"type": "section", "text": {"type": "mrkdwn", "text": mrkdwn_escape(reason)}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": ":wastebasket:"}]},
    ]


async def _handle_delete_action(*, body, client, respond, settings: Settings) -> None:
    """Delete a clip from the DM card's Delete button, with feedback on EVERY
    outcome — the whole point of this handler is to never be the silent no-op that
    `_on_post` is on a missing clip.

    The ENTIRE body — every `body[...]` read included — is wrapped in one try/except
    whose fallback calls `respond`, because a malformed envelope (missing
    channel/message/ts/user) or a bad JSON `value` must still produce feedback, never
    propagate to Bolt's swallow-into-log. `respond` is bound to the response_url and
    injects independently of the body dict, so it works even when a body key is
    missing.

    Outcome → feedback:
      success        → best-effort respond("Deleted.") + best-effort chat.update to
                       the buttonless card, run AFTER the try/except and EACH in its
                       own try/except: because delete_clip_core has already committed,
                       a failure of either is logged, never mis-reported as "didn't go
                       through" (a stale Post is an inert no-op — the clip is gone).
      OwnerMismatch  → respond only; card left unchanged.
      ClipNotFound / FilenameMismatch → chat.update "no longer available" card + respond.
      ClipStatusConflict → respond "still processing", or the conflict's own detail
                       ("clip is being edited").
      any other      → log.exception + respond "delete failed".
    """
    try:
        value = json.loads(body["actions"][0]["value"])
        clip_id = int(value["clip_id"])
        original_filename = value["original_filename"]
        clicking_user = body["user"]["id"]
        channel = body["channel"]["id"]
        message_ts = body["message"]["ts"]

        # R4: a null/empty Slack user id must NOT reach the core — there,
        # require_owner_slack_user_id=None is the WEB route's open-delete sentinel
        # ("do not enforce owner"), so passing a falsy id would BYPASS the owner
        # check. Refuse rather than fail open; the clip stays put.
        if not isinstance(clicking_user, str) or not clicking_user:
            await respond("Couldn't verify who you are; delete cancelled.")
            return

        try:
            # Sync core off the event loop so the socket stays responsive. Owner
            # check lives in the core (require_owner_slack_user_id) — no handler-side
            # pre-read, which would open a TOCTOU window.
            await asyncio.to_thread(
                delete_clip_core,
                clip_id,
                original_filename,
                settings=settings,
                require_owner_slack_user_id=clicking_user,
            )
        except OwnerMismatch:
            await respond("Only the clip's owner can delete it.")
            return
        except (ClipNotFound, FilenameMismatch):
            # The clip is gone / changed under this stale card — retire the card so
            # neither button can act on the wrong clip, and tell the owner.
            try:
                await client.chat_update(
                    channel=channel,
                    ts=message_ts,
                    blocks=build_deleted_card(reason="This clip is no longer available."),
                    text="This clip is no longer available.",
                )
            except Exception:
                log.exception("delete: chat_update failed retiring stale card for clip %s", clip_id)
            await respond("This clip is no longer available.")
            return
        except ClipStatusConflict as exc:
            if exc.detail == ClipStatusConflict.detail:
                await respond("This clip is still processing — try again once it's ready.")
            else:
                await respond(f"Couldn't delete: {exc.detail}.")  # e.g. "clip is being edited"
            return
        except ClipDeleteError as exc:
            # Source-guard refusal / owner-missing / unlink failure — surface it.
            log.error("delete: clip %s refused: %s", clip_id, exc.detail)
            await respond(f"Couldn't delete: {exc.detail}")
            return

    except Exception:
        # Malformed envelope / bad JSON value / anything unexpected — never silent.
        log.exception("delete handler failed")
        try:
            await respond("Sorry, that delete didn't go through — try again.")
        except Exception:
            log.exception("delete handler: fallback respond failed")
        return

    # Success — reached ONLY when delete_clip_core returned without raising (every
    # error branch above returns, and the outer except returns). The delete has
    # already committed, so the success respond and chat.update run OUTSIDE the
    # outer try, EACH best-effort: a failure here is logged, never mis-reported as
    # "didn't go through".
    log.info("deleted clip %s by slack user %s", clip_id, clicking_user)
    try:
        await respond("Deleted.")
    except Exception:
        log.exception("delete: success respond failed after deleting clip %s", clip_id)
    try:
        await client.chat_update(
            channel=channel,
            ts=message_ts,
            blocks=build_deleted_card(reason="Deleted."),
            text="Clip deleted.",
        )
    except Exception:
        # Best-effort: the clip is already gone; a stale Post is inert.
        log.exception("delete: chat_update failed after deleting clip %s", clip_id)


class _EditNotOwner(clip_edit.EditError):
    status = 403
    detail = _NOT_OWNER


def _require_clip_owner(clip_id: int, slack_user_id: str) -> int:
    """The `User.id` of the Slack user when they own the clip; raises an
    `EditError` otherwise. The DM card is the owner's, so only they may edit from it
    (the web route is open to any clan member)."""
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise clip_edit.EditClipNotFound
        user = session.exec(select(User).where(User.slack_user_id == slack_user_id)).first()
        if user is None or user.id is None or user.id != clip.owner_user_id:
            raise _EditNotOwner
        return user.id


def _queue_from_slack(
    clip_id: int, original_filename: str, note: str, slack_user_id: str, settings: Settings
) -> dict:
    user_id = _require_clip_owner(clip_id, slack_user_id)
    return clip_edit.create_request(
        clip_id, original_filename, note,
        source="slack", requested_by_user_id=user_id, settings=settings,
    )


def _retry_from_slack(clip_id: int, request_id: int, slack_user_id: str, settings: Settings) -> dict:
    _require_clip_owner(clip_id, slack_user_id)
    return clip_edit.retry_request(clip_id, request_id, settings=settings)


def _auto_edit_from_slack(
    action: str, clip_id: int, original_filename: str, slack_user_id: str, settings: Settings
) -> None:
    """The auto editor's three buttons, owner only: "apply" and "undo" queue a
    request (`clip_edit.create_auto_edit_request`), "keep" records the rejection."""
    user_id = _require_clip_owner(clip_id, slack_user_id)
    if action == "keep":
        clip_edit.keep_whole(clip_id, original_filename, source="slack",
                             decided_by_user_id=user_id)
        return
    kind = clip_edit.AUTO_EDIT_KIND if action == "apply" else clip_edit.UNDO_AUTO_EDIT_KIND
    clip_edit.create_auto_edit_request(
        clip_id, original_filename, kind=kind,
        source="slack", requested_by_user_id=user_id, settings=settings,
    )


def _undo_from_slack(clip_id: int, original_filename: str, slack_user_id: str, settings: Settings) -> dict:
    user_id = _require_clip_owner(clip_id, slack_user_id)
    return clip_edit.create_undo_request(
        clip_id, original_filename, source="slack", requested_by_user_id=user_id, settings=settings,
    )


async def _handle_instruct_open(*, body, client, respond) -> None:
    """Open the instruct modal from the card's "Reanalyze or trim" button. No DB
    work comes first, because `views_open` must use the trigger_id within 3s of the
    click; the submission re-checks everything."""
    try:
        value = json.loads(body["actions"][0]["value"])
        await client.views_open(
            trigger_id=body["trigger_id"],
            view=build_instruct_modal(int(value["clip_id"]), value["original_filename"]),
        )
    except Exception:
        log.exception("instruct: couldn't open the modal")
        try:
            await respond("Couldn't open the box — try again.")
        except Exception:
            log.exception("instruct: fallback respond failed")


async def _handle_instruct_submit(*, ack, body, view, client, settings: Settings) -> None:
    """Queue an edit request from the modal. Fail closed like the delete handler:
    every refusal (unverified user, non-owner, any `EditError`, a malformed
    envelope) comes back as an inline error on the note field, and nothing is
    queued. `ack` is called exactly once. The insert runs inside Slack's 3s ack
    window (it is one fast write); the card refresh runs after the ack."""
    clip_id: int | None = None
    error: str | None = None
    try:
        slack_user_id = body["user"]["id"]
        if not isinstance(slack_user_id, str) or not slack_user_id:
            error = _UNVERIFIED
        else:
            meta = json.loads(view["private_metadata"])
            clip_id = int(meta["clip_id"])
            # An empty optional plain_text_input submits `value: None`.
            note = view["state"]["values"][_NOTE_BLOCK_ID][_NOTE_ACTION_ID].get("value") or ""
            await asyncio.to_thread(
                _queue_from_slack, clip_id, meta["original_filename"], note, slack_user_id, settings,
            )
            log.info("instruct: clip %s edit request queued by slack user %s", clip_id, slack_user_id)
    except clip_edit.EditError as exc:
        error = exc.detail
    except Exception:
        log.exception("instruct: submission failed")
        error = _SOMETHING_WRONG
    if error is not None:
        await ack(response_action="errors", errors={_NOTE_BLOCK_ID: error})
        return
    await ack()
    assert clip_id is not None
    # Best-effort: refresh_dm_card never raises and logs its own failures.
    await asyncio.to_thread(refresh_dm_card, clip_id, settings=settings)


async def _handle_edit_retry(*, body, respond, settings: Settings) -> None:
    """Re-queue a failed request from the card's "Try again" button, owner only
    (fail closed like the delete handler), then refresh the card so it shows the
    request running."""
    try:
        value = json.loads(body["actions"][0]["value"])
        clip_id, request_id = int(value["clip_id"]), int(value["request_id"])
        slack_user_id = body["user"]["id"]
        if not isinstance(slack_user_id, str) or not slack_user_id:
            await respond(_UNVERIFIED)
            return
        try:
            await asyncio.to_thread(_retry_from_slack, clip_id, request_id, slack_user_id, settings)
        except clip_edit.EditError as exc:
            await respond(exc.detail)
            return
    except Exception:
        log.exception("edit retry handler failed")
        try:
            await respond(_SOMETHING_WRONG)
        except Exception:
            log.exception("edit retry handler: fallback respond failed")
        return
    log.info("edit request %s (clip %s) retried by slack user %s", request_id, clip_id, slack_user_id)
    await asyncio.to_thread(refresh_dm_card, clip_id, settings=settings)


async def _handle_undo_trim(*, body, respond, settings: Settings) -> None:
    """Queue an Undo from the card's "Undo trim" button, owner only and fail
    closed like the delete handler (every refusal answers, nothing is queued),
    then refresh the card so it shows the Undo running."""
    try:
        value = json.loads(body["actions"][0]["value"])
        clip_id, original_filename = int(value["clip_id"]), value["original_filename"]
        slack_user_id = body["user"]["id"]
        if not isinstance(slack_user_id, str) or not slack_user_id:
            await respond(_UNVERIFIED)
            return
        try:
            await asyncio.to_thread(_undo_from_slack, clip_id, original_filename, slack_user_id, settings)
        except clip_edit.EditError as exc:
            await respond(exc.detail)
            return
    except Exception:
        log.exception("undo trim handler failed")
        try:
            await respond(_SOMETHING_WRONG)
        except Exception:
            log.exception("undo trim handler: fallback respond failed")
        return
    log.info("clip %s trim undo queued by slack user %s", clip_id, slack_user_id)
    await asyncio.to_thread(refresh_dm_card, clip_id, settings=settings)


async def _handle_auto_edit(*, action: str, body, respond, settings: Settings) -> None:
    """The auto editor's Undo trim / Trim / Keep whole buttons (`action` "undo",
    "apply", "keep"), templated on `_handle_undo_trim`: owner only and fail closed
    (every refusal answers, nothing is queued or recorded), then refresh the card."""
    try:
        value = json.loads(body["actions"][0]["value"])
        clip_id, original_filename = int(value["clip_id"]), value["original_filename"]
        slack_user_id = body["user"]["id"]
        if not isinstance(slack_user_id, str) or not slack_user_id:
            await respond(_UNVERIFIED)
            return
        try:
            await asyncio.to_thread(
                _auto_edit_from_slack, action, clip_id, original_filename, slack_user_id, settings,
            )
        except clip_edit.EditError as exc:
            await respond(exc.detail)
            return
    except Exception:
        log.exception("auto edit %s handler failed", action)
        try:
            await respond(_SOMETHING_WRONG)
        except Exception:
            log.exception("auto edit %s handler: fallback respond failed", action)
        return
    log.info("clip %s auto edit %s by slack user %s", clip_id, action, slack_user_id)
    await asyncio.to_thread(refresh_dm_card, clip_id, settings=settings)


def channel_comment_solo(view: dict, link: str) -> str:
    """The solo post's plain caption — title · shared by · caption · Watch link —
    posted as a plain message under the video when the channel card fails
    (`_post_card_under_video`), and the source of `build_channel_blocks`."""
    meta = f"*{mrkdwn_escape(_headline(view))}* — shared by {mrkdwn_escape(view['user'])}"
    if view.get("game"):
        meta += f" · {mrkdwn_escape(view['game'])}"
    subtitle = _subtitle(view)
    if subtitle:
        meta += f"\n{mrkdwn_escape(subtitle)}"
    meta += f"\n<{link}|Watch in Squadcam>"
    return meta


def channel_comment_group(
    title: str,
    caption: str | None,
    users: list[str],
    game: str | None,
    link: str,
) -> str:
    """`channel_comment_solo` for a co-op group's card."""
    who = " & ".join(users) if len(users) <= 2 else ", ".join(users[:-1]) + f" & {users[-1]}"
    meta = f"*{mrkdwn_escape(title)}* — shared by {mrkdwn_escape(who)}"
    if game:
        meta += f" · {mrkdwn_escape(game)}"
    if caption:
        meta += f"\n{mrkdwn_escape(caption)}"
    meta += f"\n<{link}|Watch in Squadcam>"
    return meta


def build_channel_blocks(view: dict, link: str) -> list[dict]:
    """Text-only Block Kit for a game-channel post whose video upload failed: what
    `_card_call` sends when Slack rejects the channel card there."""
    # Split comment on the Watch link so Block Kit keeps two sections.
    comment = channel_comment_solo(view, link)
    body, _, watch = comment.rpartition("\n")
    return [
        {"type": "section", "text": {"type": "mrkdwn", "text": body or comment}},
        {"type": "section", "text": {"type": "mrkdwn", "text": watch or f"<{link}|Watch in Squadcam>"}},
    ]


def build_group_channel_blocks(
    title: str,
    caption: str | None,
    users: list[str],
    game: str | None,
    link: str,
) -> list[dict]:
    """`build_channel_blocks` for a co-op group whose every video upload failed."""
    comment = channel_comment_group(title, caption, users, game, link)
    body, _, watch = comment.rpartition("\n")
    return [
        {"type": "section", "text": {"type": "mrkdwn", "text": body or comment}},
        {"type": "section", "text": {"type": "mrkdwn", "text": watch or f"<{link}|Watch in Squadcam>"}},
    ]


def build_channel_card(
    *,
    title: str,
    who: str,
    game: str | None,
    caption: str | None,
    link: str,
    timeline: list[tuple[float, str]] | None = None,
    angles: list[tuple[str, str]] | None = None,
    compact: bool = False,
) -> list[dict]:
    """The channel's card under the video (slack-rich-cards Phase 2): title, "shared
    by <who> · <game>", caption, the moment timeline, the co-op angles and the Watch
    link. No poster hero, because the video sits right above the card. Never the
    DM-only verdict line (`_verdict_line`).

    `compact` is the form sent with a Work Object attached: only the title line, the
    timeline and the angles, because the Work Object under it already shows the
    poster, the caption and the Watch button, and the full card repeated all three
    right under the video."""
    subtitle = f"shared by {mrkdwn_escape(who)}"
    if game:
        subtitle += f" · {mrkdwn_escape(game)}"
    if compact:
        head = f"*{mrkdwn_escape(_shorten(title, CARD_TITLE_MAX))}*\n{subtitle}"
        blocks: list[dict] = [{"type": "section", "text": {"type": "mrkdwn", "text": head}}]
    else:
        blocks = _card_blocks(title=title, subtitle=subtitle, body=caption)
    for extra in (_timeline_block(timeline), _angles_block(angles, "Angles")):
        if extra:
            blocks.append(extra)
    if not compact:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": f"<{link}|Watch in Squadcam>"}})
    return blocks


def _channel_text(title: str, who: str) -> str:
    """A channel message's top-level `text` (what a notification shows)."""
    return f"{mrkdwn_escape(title)} — shared by {mrkdwn_escape(who)}"


def _join_names(users: list[str]) -> str:
    return " & ".join(users) if len(users) <= 2 else ", ".join(users[:-1]) + f" & {users[-1]}"


def _card_timeline(clip_id: int) -> list[tuple[float, str]]:
    """A channel card's moment timeline for the clip whose video sits above the card."""
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        return _moment_timeline(clip) if clip else []


def _post_card_under_video(
    client: WebClient, *, channel: str, clip_id: int, blocks: list[dict], text: str,
    fallback_text: str, settings: Settings, entities: list[dict] | None = None,
    compact_blocks: list[dict] | None = None,
) -> None:
    """Post the card under a channel video that already went. Never raises, because
    the video counts as posted whatever happens here: on any failure the caption goes
    as a plain message (`channel_comment_*`, today's text) so the video isn't left
    untitled, and a failure of that too is only logged. Waits `slack_upload_settle_s`
    first so the card lands under the video, as in the DM pair.

    `entities` (Work Objects, slack-work-objects 1.3) ride as the message metadata
    with `compact_blocks` (`build_channel_card(compact=True)`) above them; a post with
    them that Slack rejects is retried once as the full card without, because an
    entity problem must never cost the card."""
    if settings.slack_upload_settle_s > 0:
        time.sleep(settings.slack_upload_settle_s)
    attempts: list[dict] = [{"blocks": blocks}]
    if entities:
        attempts.insert(0, {"blocks": compact_blocks or blocks, "metadata": {"entities": entities}})
    for attempt in attempts:
        extra = "metadata" in attempt
        try:
            client.chat_postMessage(channel=channel, text=text, **attempt)
            return
        except Exception as exc:  # noqa: BLE001 — the next attempt or the caption covers it
            errors = exc.response.get("errors") if isinstance(exc, SlackApiError) else None
            # Retry without Work Objects only when Slack rejected the message: after a
            # timeout the first card may have landed, and a second would duplicate it.
            retry = bool(extra) and isinstance(exc, SlackApiError)
            then = "retrying without Work Objects" if retry else "posting the plain caption"
            log.warning("clip %s: channel card failed (%s errors=%s), %s",
                        clip_id, summarize(describe(exc)), errors, then)
            if not retry:
                break
    try:
        client.chat_postMessage(channel=channel, text=fallback_text)
    except Exception as exc:  # noqa: BLE001 — the video is posted; the caption is best-effort
        log.warning("clip %s: plain channel caption failed too (%s)", clip_id, summarize(describe(exc)))


def build_clip_entity(
    view: dict,
    *,
    link: str,
    file_id: str | None,
    duration_s: float | None = None,
    link_url: str | None = None,
    offer_post: bool = False,
    preview_url: str | None = None,
) -> dict:
    """A clip as a Slack Work Object (`slack#/entities/content_item`, the shape the
    2026-11-13 spike proved in dev/slack_lab.py): title, caption, owner, poster, game
    and length, with "Watch in Squadcam" and, when `offer_post`, the owner's Post.

    Never the verdict (confidence, reason): it is the owner's DM-only decision aid.
    Every entity says it supports the side-panel embed; `preview_url` (the page the
    panel embeds) is set only in the answer to `entity_details_requested`
    (`present_clip_details`), stamped `metadata_last_modified` so Slack takes it as new.
    `link_url` (the pasted URL) makes it an unfurl (`app_unfurl_url`)."""
    attributes: dict = {
        "title": {"text": _shorten(view["title"] or f"Clip {view['clip_id']}", CARD_TITLE_MAX)},
        "display_id": f"#{view['clip_id']}",
        "display_type": "Clip",
        "product_name": "Squadcam",
    }
    attributes["full_size_preview"] = {"is_supported": True, "mime_type": "application/vnd.slack-embed"}
    if preview_url:
        attributes["full_size_preview"]["preview_url"] = preview_url
        attributes["metadata_last_modified"] = int(time.time())
    owner = ({"user_id": view["owner_slack_user_id"]} if view.get("owner_slack_user_id")
             else {"text": view["user"]})
    fields: dict = {"created_by": {"type": "slack#/types/user", "user": owner}}
    if view.get("caption"):
        fields["description"] = {"value": view["caption"]}
    if file_id:
        fields["preview"] = {"type": "slack#/types/image", "alt_text": "Clip poster", "slack_file": {"id": file_id}}
    custom = [{"key": "game", "label": "Game", "value": view.get("game") or "Unknown", "type": "string"}]
    if duration_s:
        custom.append({"key": "length", "label": "Length", "value": _clock(duration_s), "type": "string"})
    actions = [{"text": "Watch in Squadcam", "action_id": ENTITY_WATCH_ACTION_ID, "url": link}]
    if offer_post:
        actions.append({
            "text": "Post", "action_id": ENTITY_POST_ACTION_ID, "style": "primary",
            "value": json.dumps({"clip_id": view["clip_id"], "original_filename": view["original_filename"]}),
        })
    entity: dict = {
        "url": link,
        "external_ref": {"id": str(view["clip_id"]), "type": "clip"},
        "entity_type": "slack#/entities/content_item",
        "entity_payload": {"attributes": attributes, "fields": fields, "custom_fields": custom,
                           "actions": {"primary_actions": actions}},
    }
    if link_url:
        entity["app_unfurl_url"] = link_url
    return entity


def _clip_entity(
    clip_id: int, client: WebClient, settings: Settings, *, link_url: str | None = None,
    unfurl: bool = False, preview_url: str | None = None,
) -> dict | None:
    """`build_clip_entity` for a clip row, or None when the clip is missing or
    unpublished (D1: nobody sees a clip still being analyzed). An unfurl (`unfurl`)
    offers Post while the clip isn't posted to its game channel.

    Never raises (a failure logs a WARNING and returns None), because the channel
    post builds it between the video upload and marking the export POSTED: an error
    escaping there would leave a posted video unrecorded and re-uploaded on retry."""
    try:
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            if clip is None or not is_published(clip):
                log.info("work object: clip %s missing or unpublished, no entity", clip_id)
                return None
        file_id = ensure_poster_file(clip_id, client, settings)
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            if clip is None:
                return None
            view = _clip_view(clip, session)
            return build_clip_entity(
                view, link=clip_link(settings, clip_id), file_id=file_id,
                duration_s=served_duration_s(clip), link_url=link_url,
                offer_post=unfurl and not is_posted(session, clip_id), preview_url=preview_url,
            )
    except Exception as exc:  # noqa: BLE001 — a Work Object is an extra; the card goes without it
        log.warning("work object: clip %s entity failed (%s)", clip_id, summarize(describe(exc)))
        return None


def clip_id_from_url(url: str, settings: Settings) -> int | None:
    """The clip a Squadcam link points at (`/clip/{id}` or `?clip={id}`) on the
    configured SQUADCAM_BASE_URL host or any SQUADCAM_SLACK_LEGACY_LINK_HOSTS entry,
    else None."""
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").casefold()
        want = urlparse(settings.base_url).hostname
        allowed = {h.strip().casefold() for h in settings.slack_legacy_link_hosts if h.strip()}
        if want:
            allowed.add(want.casefold())
        if not host or host not in allowed:
            return None
        match = re.fullmatch(r"/clip/([0-9]{1,9})/?", parsed.path)
        if match:
            return int(match.group(1))
        if parsed.path in ("", "/"):
            values = parse_qs(parsed.query).get("clip") or []
            if len(values) == 1 and re.fullmatch(r"[0-9]{1,9}", values[0]):
                return int(values[0])
    except ValueError:
        return None
    return None


def unfurl_links(event: dict, *, client: WebClient | None = None, settings: Settings | None = None) -> None:
    """`link_shared`: unfurl each published Squadcam clip link as a Work Object
    (`chat.unfurl` with `metadata.entities`, the spike's call). Never raises: a
    failure logs a WARNING and the link stays a plain link."""
    settings = settings or get_settings()
    try:
        client = client or _web_client(settings)
        entities = []
        for link in event.get("links") or []:
            url = link.get("url") if isinstance(link, dict) else None
            clip_id = clip_id_from_url(url, settings) if isinstance(url, str) else None
            if clip_id is None:
                continue
            entity = _clip_entity(clip_id, client, settings, link_url=url, unfurl=True)
            if entity is not None:
                entities.append(entity)
        if not entities:
            return
        payload = {"channel": event.get("channel"), "ts": event.get("message_ts"), "unfurls": {},
                   "source": event.get("source"), "unfurl_id": event.get("unfurl_id"),
                   "metadata": {"entities": entities}}
        client.api_call("chat.unfurl", json={k: v for k, v in payload.items() if v is not None})
    except Exception as exc:  # noqa: BLE001 — an unfurl is best-effort; the link still works
        log.warning("link_shared: unfurl failed (%s)", summarize(describe(exc)))


def present_clip_details(
    event: dict, body: dict, *, client: WebClient | None = None, settings: Settings | None = None
) -> None:
    """`entity_details_requested` (a click on a Work Object card): open Slack's side
    panel on the clip, embedding its page (`entity.presentDetails` with `preview_url`,
    the spike's call). By default the embed is the clip page itself, so it loads only
    where Caddy admits the viewer (the tailnet and the trusted home LAN); with
    `SQUADCAM_PUBLIC_EMBED_ENABLED` it is a signed, short-lived public page. Never raises.

    Logs the requesting user on every call, as the record of who opened the panel;
    Slack asks per viewer, so each signed URL goes only to the viewer who clicked."""
    settings = settings or get_settings()
    try:
        ref = (event.get("external_ref") or {}).get("id")
        trigger_id = event.get("trigger_id") or body.get("trigger_id")
        log.info("entity_details_requested: user=%s clip=%s", event.get("user"), ref)
        if not trigger_id or not isinstance(ref, str) or not re.fullmatch(r"[0-9]{1,9}", ref):
            return
        clip_id = int(ref)
        client = client or _web_client(settings)
        # With the signed public embed on, a link minted for this click, so the panel
        # plays off the tailnet too (public_embed.embed_url); otherwise the standalone
        # clip page (`/clip/{id}`), the route the spike embedded, not `clip_link`'s
        # feed-overlay form. Imported here because public_embed imports this module.
        from . import public_embed

        preview_url = (public_embed.embed_url(settings, clip_id)
                       or f"{settings.base_url.rstrip('/')}/clip/{clip_id}")
        entity = _clip_entity(clip_id, client, settings, unfurl=True, preview_url=preview_url)
        if entity is None:
            return
        client.api_call("entity.presentDetails", json={"trigger_id": trigger_id, "metadata": entity})
    except Exception as exc:  # noqa: BLE001 — the card still works without its side panel
        log.warning("entity_details_requested: presentDetails failed (%s)", summarize(describe(exc)))


def _owner_post(clip_id: int, original_filename: str, slack_user_id: str, settings: Settings) -> list[int]:
    """The Work Object's and the Home tab's Post, owner only: the DM Post button's path
    (`post_and_refresh`), behind the same owner and rowid checks as the DM's edit
    buttons."""
    _require_clip_owner(clip_id, slack_user_id)
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None or clip.original_filename != original_filename:
            raise clip_edit.EditFilenameMismatch
    return post_and_refresh(clip_id, settings=settings)


async def _handle_owner_post(*, body: dict, client, settings: Settings, source: str = "entity") -> None:
    """Post from the unfurled Work Object or the Home tab (`source`, for the log).
    Slack hasn't documented the Work Object payload to us, so every field is read
    defensively and the top-level keys are logged for the first live check. A
    refusal or failure goes back as an ephemeral message when the payload names a
    channel (the Home tab has none), else only to the log."""
    log.info("%s post: payload keys %s", source, sorted(body) if isinstance(body, dict) else type(body))
    user, channel_obj, container = (body.get(k) for k in ("user", "channel", "container"))
    slack_user_id = (user.get("id") if isinstance(user, dict) else None) or body.get("user_id")
    channel = ((channel_obj.get("id") if isinstance(channel_obj, dict) else body.get("channel_id"))
               or (container.get("channel_id") if isinstance(container, dict) else None))
    message: str | None = None
    try:
        actions = body.get("actions") or [{}]
        value = json.loads(actions[0].get("value") or "{}")
        clip_id, original_filename = int(value["clip_id"]), str(value["original_filename"])
        if not slack_user_id:
            message = _UNVERIFIED
        else:
            posted = await asyncio.to_thread(_owner_post, clip_id, original_filename,
                                             slack_user_id, settings)
            log.info("%s post: clip %s by %s → %s", source, clip_id, slack_user_id, posted)
            if not posted:
                message = "Nothing was posted. Check the clip's card in your DMs."
    except _EditNotOwner:
        message = _NOT_OWNER
    except clip_edit.EditError as exc:
        message = exc.detail
    except Exception:
        log.exception("%s post handler failed", source)
        message = _SOMETHING_WRONG
    if message and channel and slack_user_id:
        try:
            await client.chat_postEphemeral(channel=channel, user=slack_user_id, text=message)
        except Exception:
            log.exception("%s post: ephemeral reply failed", source)
    elif message:
        log.info("%s post: %s (no channel to reply in)", source, message)


def _group_copy(
    session: Session, members: list[Clip], group: CoopGroup | None
) -> tuple[str, str | None]:
    """Group title+caption: synthesized copy when present, else a deterministic
    one-liner (first member's stored title + 'N angles from A & B'). Never stacks
    every caption. Callers that want DGX fill attempt synth before this."""
    if group and group.title:
        return group.title, group.caption
    views = [_clip_view(m, session) for m in members]
    best = views[0]["title"] if views else ""
    if not best:
        best = "Co-op moment"
    names = [v["user"] for v in views]
    who = " & ".join(names) if len(names) <= 2 else ", ".join(names[:-1]) + f" & {names[-1]}"
    return best, f"{len(members)} angles from {who}"


def clip_link(settings: Settings, clip_id: int) -> str:
    # `?clip=<id>` opens the clip as a modal over the feed (R8); the standalone
    # `/clip/<id>` page (C7) is a separate route, which Slack uses only as the side panel's
    # embed when the public embed is off (`present_clip_details`).
    # rstrip so a SQUADCAM_BASE_URL with a trailing slash doesn't yield "//?clip=".
    return f"{settings.base_url.rstrip('/')}/?clip={clip_id}"


def _resolve_channel_id(client: WebClient, channel: str) -> str:
    """Map a configured "#name" to a Slack channel id (C…).

    files_upload_v2 rejects names; chat.postMessage accepts them. Game routing
    already stores ids (e.g. C0GAME0001); SQUADCAM_SLACK_CHANNEL may still be a #name.
    """
    if channel.startswith(("C", "G", "D")) and " " not in channel:
        return channel
    want = channel.lstrip("#").casefold()
    try:
        cursor: str | None = None
        for _ in range(20):  # hard cap — never spin on a bad/mocked reply
            kwargs: dict = {
                "types": "public_channel,private_channel",
                "limit": 200,
                "exclude_archived": True,
            }
            if cursor:
                kwargs["cursor"] = cursor
            resp = client.conversations_list(**kwargs)
            # The live client returns a SlackResponse, not a dict; unwrap it, or every
            # #name falls through to the raw value and the video upload is rejected.
            if isinstance(resp, SlackResponse):
                resp = resp.data
            if not isinstance(resp, dict):
                break
            channels = resp.get("channels")
            if not isinstance(channels, list):
                break
            for ch in channels:
                if not isinstance(ch, dict):
                    continue
                if (ch.get("name") or "").casefold() == want and ch.get("id"):
                    return ch["id"]
            meta = resp.get("response_metadata")
            next_cursor = meta.get("next_cursor") if isinstance(meta, dict) else None
            cursor = next_cursor if isinstance(next_cursor, str) and next_cursor else None
            if not cursor:
                break
    except Exception:
        log.exception(
            "resolve_channel_id: conversations_list failed for %s — uploading with raw value",
            channel,
        )
    return channel


def _file_id_from_upload(resp: Any) -> str | None:
    files = resp.get("files") or []
    return files[0].get("id") if files and isinstance(files[0], dict) else None


def _share_ts_from_upload(resp: Any) -> str | None:
    """Message ts of the channel share created by files_upload_v2, if present.

    completeUploadExternal has no top-level message ts; the share lives under
    files[0].shares.{public,private}.{CHANNEL_ID}[0].ts. Stored on the export
    row as channel_message_ts.
    """
    files = resp.get("files") or []
    if not files or not isinstance(files[0], dict):
        return None
    shares = files[0].get("shares") or {}
    for kind in ("public", "private"):
        by_chan = shares.get(kind) or {}
        if not isinstance(by_chan, dict):
            continue
        for entries in by_chan.values():
            if isinstance(entries, list) and entries:
                ts = entries[0].get("ts") if isinstance(entries[0], dict) else None
                if ts:
                    return ts
    return None


def _upload_rendition(
    client: WebClient,
    *,
    channel: str,
    view: dict,
    thread_ts: str | None = None,
    initial_comment: str | None = None,
    file_title: str | None = None,
    failure: dict | None = None,
) -> tuple[bool, str | None, str | None]:
    """Upload the clip's 720p rendition to Slack. Best-effort: the card/text alone
    is the documented degraded mode, so any failure — missing file, upload error —
    is logged and swallowed, never raised.

    `initial_comment` renders as the message text ABOVE the inline video player —
    a co-op group's non-lead angles use it for their "{player}'s angle" line (the
    lead and solo videos go bare, with the channel card under them). `thread_ts` is currently unused by every caller
    (DM and channel posts are all top-level). `file_title`
    overrides the Slack file title (co-op angles use "{player}'s angle").

    Returns (posted, file_id, share_ts): `posted` is True when a video message
    actually reached Slack; `share_ts` is the channel message ts when Slack
    included it in the upload reply (may be None even on success). On a failure,
    `failure` (when given) receives why (errors.describe), for the export row.
    """
    rendition_path = view.get("web_rendition_path")
    if not rendition_path or not Path(rendition_path).is_file():
        log.warning(
            "clip %s: no rendition file at %s — posting without video",
            view["clip_id"], rendition_path,
        )
        if failure is not None:
            failure.update(type="no_rendition", message=f"no rendition file at {rendition_path}")
        return False, None, None
    kwargs: dict = {
        "channel": channel,
        "file": str(rendition_path),
        "title": file_title or _headline(view),
    }
    if thread_ts is not None:
        kwargs["thread_ts"] = thread_ts
    if initial_comment is not None:
        kwargs["initial_comment"] = initial_comment
    try:
        resp = client.files_upload_v2(**kwargs)
    except Exception as exc:
        log.exception("clip %s: files_upload_v2 failed — posted without video", view["clip_id"])
        if failure is not None:
            failure.update(describe(exc))
        return False, None, None
    # Pass the SlackResponse straight to the parsers (they only .get() it). The
    # `dict(resp)` that f4b6b7c added to appease the type checker raised at runtime
    # on a real SlackResponse (dict() needs 2-tuples) — and, sitting outside the
    # try above, killed dm_owner before it posted the card+button (video went, card
    # didn't). Parsing must never break the DM: on a shape it can't read the helpers
    # return None and the card still posts.
    return True, _file_id_from_upload(resp), _share_ts_from_upload(resp)


def _dm_button_text(view: dict, group_size: int, settings: Settings) -> str:
    """Full Post-button label. Co-op (≥2 angles) names the count; game channel
    shows the game name instead of a raw C… id; else the fallback #channel. A clip
    edited since its post reads "Post again" (a co-op repost is that one angle, D4)."""
    if view.get("posted_stale"):
        if view.get("game") and (group_size >= 2 or view.get("game_channel")):
            return f"Post again to the {view['game']} channel"
        return f"Post again to {settings.slack_channel}"
    if group_size >= 2 and view.get("game"):
        return f"Post {group_size} angles to the {view['game']} channel"
    if view.get("game_channel") and view.get("game"):
        return f"Post to the {view['game']} channel"
    return f"Post to {settings.slack_channel}"


def _bros_state(session: Session, members: list[Clip], settings: Settings) -> dict | None:
    """The card's shared-channel state over the clip's live group: how many angles are
    sent and current, and whether any was edited since its send. None when
    SQUADCAM_SLACK_BROS_CHANNEL is unset (no button)."""
    if not settings.slack_bros_channel:
        return None
    ids = [m.id for m in members if m.id is not None]
    return {
        "total": len(ids),
        "sent": sum(is_posted(session, mid, BROS_TARGET) for mid in ids),
        "stale": any(is_posted_stale(session, m, BROS_TARGET) for m in members if m.id is not None),
    }


def _bros_button_text(bros: dict, settings: Settings | None = None) -> str | None:
    """The shared-channel button label, or None when every angle is sent and current
    (the card then shows only a context line — a button there would be a no-op)."""
    label = (settings or get_settings()).slack_bros_label
    if bros["stale"]:
        return f"Send again to {label}"
    if bros["sent"] >= bros["total"]:
        return None
    if bros["sent"]:
        return f"Send the rest to {label}"
    if bros["total"] >= 2:
        return f"Send {bros['total']} angles to {label}"
    return f"Send to {label}"


def _bros_status_line(bros: dict | None, settings: Settings | None = None) -> str | None:
    """The card's "Sent to …" context line once anything is sent to the shared channel."""
    if not bros or not bros["sent"]:
        return None
    label = (settings or get_settings()).slack_bros_label
    if bros["sent"] >= bros["total"] or bros["total"] == 1:
        return f"Sent to {label}"
    return f"Sent {bros['sent']} of {bros['total']} angles to {label}"


def _dm_card_text(view: dict) -> str:
    """The card message's top-level `text`: what a notification (post or update)
    shows, so the title plus the one state the owner acts on."""
    text = f"Your clip: {mrkdwn_escape(view['title'])}"  # notification fallback
    edit = view.get("edit") or {}
    auto = view.get("auto_edit") or {}
    verdict = view.get("verdict")
    if edit.get("status") in ("queued", "running"):
        state = "working on your edit"
    elif edit.get("status") == "failed":
        state = "your edit failed, try again"
    elif view.get("posted_channel"):
        state = "posted"
    elif auto.get("proposal_span") and (auto.get("proposal") or {}).get("decision") == "pending":
        state = f"trim to {auto['proposal_span']}?"
    elif verdict and verdict.get("steered"):
        state = "rewritten from your note"
    elif verdict:
        conf = verdict.get("confidence")
        conf_str = f" ({conf:.0%})" if isinstance(conf, (int, float)) else ""
        state = ("ship it" if verdict["auto_post"] else "your call") + conf_str
    else:
        state = "ready to post"
    return f"{text} · {state}"


def _poster_path(thumbnail_path: str | None, settings: Settings) -> Path | None:
    """The clip's poster when it resolves under SQUADCAM_MEDIA_ROOT, else None."""
    if not thumbnail_path:
        return None
    path = Path(thumbnail_path)
    return path if path.resolve().is_relative_to(settings.media_root.resolve()) else None


def _stored_poster_id(stored: dict | None, st: os.stat_result) -> str | None:
    """`clips.slack_poster_json`'s file id while it was uploaded from this exact file."""
    stored = stored or {}
    if stored.get("file_id") and stored.get("mtime_ns") == st.st_mtime_ns and stored.get("size") == st.st_size:
        return stored["file_id"]
    return None


def ensure_poster_file(clip_id: int, client: WebClient, settings: Settings) -> str | None:
    """The clip poster's Slack file id for a Work Object's `preview` (`_clip_entity`,
    cached in `clips.slack_poster_json`), uploading it as a private file (no channel)
    when it was never uploaded or the poster on disk changed since (detection,
    reanalysis and the auto editor recut it). Only the Work Object uses it, because a
    bot-private file renders there but showed as a broken image in a Block Kit card's
    `hero_image` (live check 2026-11-13).

    Never raises: no poster, one outside SQUADCAM_MEDIA_ROOT, or any Slack error logs a
    WARNING and returns None, and the Work Object goes without a preview."""
    try:
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            if clip is None:
                return None
            path_str, stored = clip.thumbnail_path, clip.slack_poster_json or {}
        if not path_str:
            log.warning("clip %s: no poster on record, Work Object goes without a preview", clip_id)
            return None
        path = _poster_path(path_str, settings)
        if path is None:
            log.warning("clip %s: poster %s is outside the media root %s, not uploading it",
                        clip_id, path_str, settings.media_root)
            return None
        st = path.stat()
        cached = _stored_poster_id(stored, st)
        if cached:
            return cached
        resp = client.files_upload_v2(file=str(path), filename=path.name,
                                      title=f"Squadcam clip {clip_id} poster")
        file = resp.get("file")
        file_id = (file.get("id") if isinstance(file, dict) else None) or _file_id_from_upload(resp)
        if not file_id:
            log.warning("clip %s: poster upload returned no file id, Work Object goes without a preview", clip_id)
            return None
        # files_upload_v2 returns before Slack finishes processing, and a slack_file
        # ref to an unprocessed file is rejected, so wait the same settle the DM video
        # gets (the Phase 0 spike waited 2 s) rather than poll files.info.
        if settings.slack_upload_settle_s > 0:
            time.sleep(settings.slack_upload_settle_s)
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            if clip is not None:
                clip.slack_poster_json = {"file_id": file_id, "mtime_ns": st.st_mtime_ns,
                                          "size": st.st_size}
                session.add(clip)
                session.commit()
        return file_id
    except Exception as exc:  # noqa: BLE001 — a missing preview is never worth losing the Work Object
        log.warning("clip %s: poster upload failed (%s), Work Object goes without a preview",
                    clip_id, summarize(describe(exc)))
        return None


def _card_call(
    call, *, clip_id: int, settings: Settings, blocks: list[dict], text: str,
    plain_blocks: list[dict] | None = None, **kwargs,
) -> Any:
    """Post or update a rich card (`call` is chat_postMessage or chat_update). When
    Slack rejects the rich blocks (`invalid_blocks`), log its error pointers and resend
    the text-only card: `plain_blocks` when given (the channel's degrade card), else the
    DM card's, so the owner never loses the Post button."""
    try:
        return call(blocks=blocks, text=text, **kwargs)
    except SlackApiError as exc:
        if exc.response.get("error") != "invalid_blocks":
            raise
        log.warning("clip %s: Slack rejected the rich card (errors=%s metadata=%s), sending the text-only card",
                    clip_id, exc.response.get("errors"), exc.response.get("response_metadata"))
        if plain_blocks is not None:
            return call(blocks=plain_blocks, text=text, **kwargs)
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            if clip is None:
                raise
            plain, _text = _render_dm_card(session, clip, settings, rich=False)
        return call(blocks=plain, text=text, **kwargs)


def _render_dm_card(
    session: Session, clip: Clip, settings: Settings, *, rich: bool = True
) -> tuple[list[dict], str]:
    """The DM info card's blocks + notification text, rendered from the clip's
    current row. One home so `dm_owner` and `refresh_dm_card` render identically.
    `rich=False` is the text-only card (`build_dm_card`), `_card_call`'s fallback."""
    assert clip.id is not None
    view = _clip_view(clip, session)
    # clip-reanalyze: the card renders by the latest edit request's state.
    view["edit"] = clip_edit.latest_request_in(session, clip.id, settings)
    # The auto editor's live cut and pending proposal (auto_edit.edit_view).
    view["auto_edit"] = edit_view(clip)
    # Live group size for the button label (do not wait to DM for a partner).
    from .coop import group_of

    found = group_of(session, clip, settings, published_only=True)
    group_size = len(found[1]) if found else 1
    view["bros"] = _bros_state(session, found[1] if found else [clip], settings)
    # Posted and current: the card says where instead of offering Post again (a
    # click would only hit post_clip_to_channel's "already posted" skip).
    export = _slack_export(session, clip.id)
    view["posted_channel"] = export.channel if is_posted(session, clip.id) and export else None
    link = clip_link(settings, clip.id)
    button_text = _dm_button_text(view, group_size, settings)
    if rich:
        view["timeline"] = [] if _timeline_stale(view["edit"]) else _moment_timeline(clip)
        angles = []
        for member in found[1] if found else []:
            if member.id is None or member.id == clip.id:
                continue
            owner = session.get(User, member.owner_user_id)
            angles.append((owner.gamertag if owner else "unknown", clip_link(settings, member.id)))
        view["coop_angles"] = angles
    blocks = build_dm_card(view, link, button_text, rich=rich, settings=settings)
    return blocks, _dm_card_text(view)


_card_refresh_lock = threading.Lock()


def refresh_dm_card(clip_id: int, *, client: WebClient | None = None, settings: Settings | None = None) -> bool:
    """Re-render the owner's DM card in place (chat.update) from the clip's
    current row. True when Slack accepted the update.

    Never raises: every caller is a side path (a web PATCH, an edit request), so
    Slack unconfigured, no DM on record, an unmapped owner, or any Slack error
    logs and returns False.

    Serialized by `_card_refresh_lock`, read through update, because the Slack
    modal handler and the worker both refresh around an edit request: unserialized,
    the handler's "working" render could land after the worker's faster "failed"
    one and leave the card stale with no Try again button.
    """
    settings = settings or get_settings()
    if not settings.slack_configured:
        log.info("refresh_dm_card: clip %s — Slack not configured, skipping", clip_id)
        return False
    try:
        with _card_refresh_lock:
            with Session(engine) as session:
                clip = session.get(Clip, clip_id)
                export = _slack_export(session, clip_id)
                if clip is None or export is None or not export.dm_message_ts:
                    log.info("refresh_dm_card: clip %s has no DM card on record, skipping", clip_id)
                    return False
                owner = session.get(User, clip.owner_user_id)
                slack_uid = owner.slack_user_id if owner else None
                if not slack_uid:
                    log.info("refresh_dm_card: clip %s owner has no slack_user_id, skipping", clip_id)
                    return False
                dm_ts = export.dm_message_ts
                blocks, text = _render_dm_card(session, clip, settings)
            client = client or _web_client(settings)
            im = client.conversations_open(users=slack_uid)
            _card_call(client.chat_update, clip_id=clip_id, settings=settings, blocks=blocks, text=text,
                       channel=im["channel"]["id"], ts=dm_ts)
    except Exception:
        log.exception("refresh_dm_card: clip %s card update failed", clip_id)
        return False
    return True


def dm_owner(clip_id: int, *, client: WebClient | None = None, settings: Settings | None = None) -> None:
    """DM the clip's owner the review card. Records an `exports` row (dm_sent).

    No-op (logs once) when Slack isn't configured, or when the owner has no
    `slack_user_id` mapped — the module must never block the pipeline.
    """
    settings = settings or get_settings()
    if not settings.slack_configured:
        _log_inert_once()
        return
    client = client or _web_client(settings)

    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            log.warning("dm_owner: clip %s not found", clip_id)
            return
        view = _clip_view(clip, session)
        blocks, text = _render_dm_card(session, clip, settings)

    slack_uid = view["owner_slack_user_id"]
    if not slack_uid:
        log.info("dm_owner: clip %s owner %s has no slack_user_id — skipping DM", clip_id, view["user"])
        return

    # Open (or reuse) the IM channel with the owner, then post into it. im:write
    # opens the DM; chat:write posts it.
    im = client.conversations_open(users=slack_uid)
    dm_channel = im["channel"]["id"]
    failure: dict = {}
    slack_file_id, card_ts = _send_video_then_card(
        client, dm_channel, view, blocks, text, settings, failure=failure
    )

    with Session(engine) as session:
        session.add(Export(
            clip_id=clip_id,
            target="slack",
            dm_message_ts=card_ts,  # the decision message — the one the Post button lives on
            slack_file_id=slack_file_id,
            error_detail=failure or None,
            status=ExportStatus.DM_SENT,
        ))
        session.commit()
    log.info("dm_owner: DM sent for clip %s to %s (ts=%s)", clip_id, view["user"], card_ts)


class _VideoNotPosted(Exception):
    """`_send_video_then_card(require_video=True)`: the upload failed, no card went.
    `detail` is the upload's failure (errors.describe)."""

    def __init__(self, detail: dict) -> None:
        super().__init__(summarize(detail))
        self.detail = detail


def _send_video_then_card(
    client: WebClient,
    channel: str,
    view: dict,
    blocks: list[dict],
    text: str,
    settings: Settings,
    *,
    require_video: bool = False,
    failure: dict | None = None,
) -> tuple[str | None, str]:
    """Post the review pair into the owner's DM: the bare video as a top-level
    message, then the card under it. Returns `(slack_file_id, card_ts)`. Shared by
    `dm_owner` and `repost_dm_after_trim`, so a trimmed clip's repost lands in the
    same order as the first DM. `require_video` raises `_VideoNotPosted` before
    any card when the upload fails (the repost: a card alone would retire the old
    one with no trimmed video to show). `failure` is `_upload_rendition`'s."""
    # Message 1 — the video by itself (no caption, no thread_ts). Slack posts a
    # video share a few seconds after processing, so wait `slack_upload_settle_s`
    # before the card so the video lands ABOVE it (message order is by timestamp).
    # Degraded mode (no rendition) skips this and the card still carries the full
    # context.
    failure = {} if failure is None else failure
    posted, slack_file_id, _share_ts = _upload_rendition(
        client, channel=channel, view=view, failure=failure
    )
    if require_video and not posted:
        raise _VideoNotPosted(failure)
    if posted and settings.slack_upload_settle_s > 0:
        time.sleep(settings.slack_upload_settle_s)
    # Message 2 — everything else in one card: title + caption + judgment + link +
    # the Post button (a file-upload message can't carry an interactive button).
    resp = _card_call(client.chat_postMessage, clip_id=view["clip_id"], settings=settings,
                      blocks=blocks, text=text, channel=channel)
    return slack_file_id, resp["ts"]


TRIM_RETIRED = "Trimmed, new version below."
UNDO_RETIRED = "Trim undone, original below."
UNDO_TO_JUNK_RETIRED = "Story cut undone, auto trim below."


def repost_dm_after_trim(
    clip_id: int,
    *,
    request_id: int,
    client: WebClient | None = None,
    settings: Settings | None = None,
    retired_text: str = TRIM_RETIRED,
) -> dict | None:
    """After a trim (clip-reanalyze D3), or an Undo of one (`retired_text`
    `UNDO_RETIRED`, the restored rendition), or an auto editor Apply or Undo: post the trimmed rendition as a new
    top-level DM message with a fresh card under it, move the export's
    `dm_message_ts` to the new card, and retire the old card's buttons. The old
    DM video stays, and nothing is ever `files_delete`d, because a posted export's
    `slack_file_id` holds the CHANNEL file id.

    Returns the `result.dm_reposted` marker `{card_ts, file_id}` (committed here
    together with the export row, so a Retry never posts a second video), or None
    when skipped (Slack unconfigured, no DM card on record, unmapped owner) or on
    any Slack error. A failed video upload posts no card, retires nothing, and
    commits no marker, so the old card stays live (the closing card refresh lands
    the new copy on it) and a Retry after a failed analysis tries the repost
    again. Never raises: the repost is a side path of the trim.
    """
    settings = settings or get_settings()
    if not settings.slack_configured:
        log.info("repost_dm_after_trim: clip %s — Slack not configured, skipping", clip_id)
        return None
    try:
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            export = _slack_export(session, clip_id)
            if clip is None or export is None or not export.dm_message_ts:
                log.info("repost_dm_after_trim: clip %s has no DM card on record, skipping", clip_id)
                return None
            view = _clip_view(clip, session)
            slack_uid = view["owner_slack_user_id"]
            if not slack_uid:
                log.info("repost_dm_after_trim: clip %s owner has no slack_user_id, skipping", clip_id)
                return None
            old_ts = export.dm_message_ts
            blocks, text = _render_dm_card(session, clip, settings)
        client = client or _web_client(settings)
        im = client.conversations_open(users=slack_uid)
        dm_channel = im["channel"]["id"]
        file_id, card_ts = _send_video_then_card(
            client, dm_channel, view, blocks, text, settings, require_video=True
        )
        marker = {"card_ts": card_ts, "file_id": file_id}
        # Committed BEFORE retiring the old card, so a failed chat_update can't
        # leave an unrecorded repost that a Retry would post a second time.
        with Session(engine) as session:
            export = _slack_export(session, clip_id)
            if export is not None:
                export.dm_message_ts = card_ts
                if export.status != ExportStatus.POSTED and file_id:
                    export.slack_file_id = file_id
                session.add(export)
            req = session.get(ClipEditRequest, request_id)
            if req is not None:
                # An earlier attempt's failure is history once the repost lands.
                kept = {k: v for k, v in (req.result or {}).items() if k != "dm_repost_error_detail"}
                req.result = {**kept, "dm_reposted": marker}
                session.add(req)
            session.commit()
    except _VideoNotPosted as exc:
        log.warning("repost_dm_after_trim: clip %s trimmed video didn't upload (%s), old card kept",
                    clip_id, exc)
        _record_repost_failure(request_id, exc.detail)
        return None
    except Exception as exc:
        log.exception("repost_dm_after_trim: clip %s repost failed", clip_id)
        _record_repost_failure(request_id, describe(exc))
        return None
    try:
        client.chat_update(
            channel=dm_channel, ts=old_ts,
            blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": retired_text}}],
            text=retired_text,
        )
    except Exception:
        log.exception("repost_dm_after_trim: clip %s old card %s not retired", clip_id, old_ts)
    log.info("repost_dm_after_trim: clip %s reposted (card %s, file %s)", clip_id, card_ts, file_id)
    return marker


def _record_repost_failure(request_id: int, detail: dict) -> None:
    """Keep a failed repost's cause on the request (`result.dm_repost_error_detail`),
    because the repost is best-effort and the request goes on to DONE regardless.
    Never raises: a failure here is only logged."""
    try:
        with Session(engine) as session:
            req = session.get(ClipEditRequest, request_id)
            if req is not None:
                req.result = {**(req.result or {}), "dm_repost_error_detail": detail}
                session.add(req)
                session.commit()
    except Exception:
        log.exception("repost_dm_after_trim: request %s: could not record the failure", request_id)


def _mark_export_posted(
    session: Session,
    clip_id: int,
    *,
    channel: str,
    channel_message_ts: str | None,
    slack_file_id: str | None,
    error_detail: dict | None = None,
    target: str = SLACK_TARGET,
) -> None:
    """`error_detail` is this post's upload failure, None when its video went (a
    stale failure from the DM upload is cleared)."""
    export = _slack_export(session, clip_id, target)
    if export is None:
        export = Export(clip_id=clip_id, target=target)
        session.add(export)
    export.status = ExportStatus.POSTED
    export.channel = channel
    export.channel_message_ts = channel_message_ts
    if slack_file_id is not None:
        export.slack_file_id = slack_file_id
    export.error_detail = error_detail
    export.posted_at = utcnow()
    session.add(export)


def _mark_export_failed(
    session: Session, clip_id: int, *, target: str, channel: str, error_detail: dict
) -> None:
    """Record a shared-channel angle whose video didn't go (see ExportStatus.FAILED). A row
    already POSTED (a stale resend that failed) stays POSTED — its first message is
    still in the channel — and only takes the new cause."""
    export = _slack_export(session, clip_id, target)
    if export is None:
        export = Export(clip_id=clip_id, target=target)
        session.add(export)
    if export.status != ExportStatus.POSTED:
        export.status = ExportStatus.FAILED
        export.channel = channel
    export.error_detail = error_detail
    session.add(export)


def _target_channel(view: dict, settings: Settings, target: str) -> str:
    """The channel a post to `target` lands in: the shared channel by its configured id, else
    the game's channel (resolve_channel)."""
    if target == BROS_TARGET:
        return settings.slack_bros_channel or ""
    return resolve_channel(view, settings)


def _post_solo_to_channel(
    clip_id: int,
    view: dict,
    client: WebClient,
    settings: Settings,
    *,
    target: str = SLACK_TARGET,
    failures: dict[int, dict] | None = None,
) -> list[int]:
    """Channel solo: the bare video, then the channel card under it
    (`build_channel_card`; `_post_card_under_video` falls back to the plain caption).
    The export's `channel_message_ts`/`slack_file_id` stay the video share's. When the
    rendition upload fails the card goes alone (text-only blocks on `invalid_blocks`)
    — for the game channel only: a
    shared-channel send that loses its video is recorded FAILED and reported instead,
    because a link-only post there reads as sent while showing nothing to watch.
    """
    target_channel = _target_channel(view, settings, target)
    link = clip_link(settings, clip_id)
    comment = channel_comment_solo(view, link)
    upload_channel = _resolve_channel_id(client, target_channel)
    card_args: dict = {"title": _headline(view), "who": view["user"], "game": view.get("game"),
                       "caption": _subtitle(view), "link": link, "timeline": _card_timeline(clip_id)}
    card = build_channel_card(**card_args)
    text = _channel_text(view["title"], view["user"])
    failure: dict = {}
    posted, slack_file_id, share_ts = _upload_rendition(
        client, channel=upload_channel, view=view, failure=failure,
    )
    if not posted and target == BROS_TARGET:
        with Session(engine) as session:
            _mark_export_failed(
                session, clip_id, target=target, channel=target_channel, error_detail=failure
            )
            session.commit()
        if failures is not None:
            failures[clip_id] = failure
        log.warning("post_clip_to_channel: clip %s not sent to %s: %s", clip_id, target_channel, failure)
        return []
    if posted:
        entity = _clip_entity(clip_id, client, settings)
        _post_card_under_video(client, channel=upload_channel, clip_id=clip_id, blocks=card,
                               text=text, fallback_text=comment, settings=settings,
                               entities=[entity] if entity else None,
                               compact_blocks=build_channel_card(**card_args, compact=True))
    else:
        resp = _card_call(client.chat_postMessage, clip_id=clip_id, settings=settings,
                          blocks=card, text=text, plain_blocks=build_channel_blocks(view, link),
                          channel=target_channel)
        share_ts = resp["ts"]
        slack_file_id = None
    with Session(engine) as session:
        _mark_export_posted(
            session, clip_id,
            channel=target_channel,
            channel_message_ts=share_ts,
            slack_file_id=slack_file_id,
            error_detail=failure or None,
            target=target,
        )
        session.commit()
    log.info("post_clip_to_channel: clip %s posted to %s (ts=%s)", clip_id, target_channel, share_ts)
    return [clip_id]


def _post_group_to_channel(
    members: list[Clip],
    click_clip_id: int,
    client: WebClient,
    settings: Settings,
    *,
    target: str = SLACK_TARGET,
    failures: dict[int, dict] | None = None,
) -> list[int]:
    """Every co-op angle as a top-level channel video (not threaded).

    The lead video goes bare with the group card (`build_channel_card`: group copy,
    every angle's link and the lead's timeline; compact when Work Objects ride on it)
    posted right under it; other
    angles get a short "{player}'s angle" comment. Late partners post the same way
    into the channel main — no new group card (except a shared-channel lead whose first
    upload failed), no thread.

    For the shared-channel target an angle whose upload fails is recorded FAILED (into
    `failures`, no text-card fallback — see _post_solo_to_channel), and the return
    is only the members now sent, so the next click's late-partner branch uploads
    just the rest.
    """
    bros = target == BROS_TARGET
    member_ids: list[int] = []
    for member in members:
        assert member.id is not None
        member_ids.append(member.id)

    # Before any upload or synth: an edit request on ANY member holds the whole
    # group post (it may re-link audio sync against a source mid-edit).
    with Session(engine) as session:
        for mid in sorted({*member_ids, click_clip_id}):
            if clip_edit.blocking_request(session, mid) is not None:
                log.info("post_clip_to_channel: clip %s has an edit in progress — skipping", mid)
                return []

    # Belt-and-suspenders: if group title wasn't synthesized at detect time, try
    # once more on the owner's Post click before building the channel copy.
    # maybe_synthesize_coop_copy never raises; template fallback still applies.
    with Session(engine) as session:
        needs_synth = True
        for mid in member_ids:
            m = session.get(Clip, mid)
            if m is None or not m.coop_group_id:
                continue
            g = session.get(CoopGroup, m.coop_group_id)
            if g is not None and g.title:
                needs_synth = False
                break
    if needs_synth:
        from .coop import maybe_synthesize_coop_copy

        maybe_synthesize_coop_copy(click_clip_id, settings=settings)

    with Session(engine) as session:
        # Re-load members in this session (caller's instances may be detached).
        loaded = [session.get(Clip, mid) for mid in member_ids]
        members = sorted(
            (m for m in loaded if m is not None),
            key=lambda c: (c.capture_time_utc, c.id),
        )
        member_ids = []
        for member in members:
            assert member.id is not None
            member_ids.append(member.id)
        views = {m.id: _clip_view(m, session) for m in members}
        group = None
        for m in members:
            if m.coop_group_id:
                group = session.get(CoopGroup, m.coop_group_id)
                if group:
                    break
        title, caption = _group_copy(session, members, group)
        game_name = views[members[0].id].get("game")
        users = [views[m.id]["user"] for m in members]
        target_channel = _target_channel(views[click_clip_id], settings, target)

        # `already_posted` picks which members to upload (posted AND current);
        # `any_posted` picks the branch. A member posted before its last edit still
        # counts as posted for the branch, because otherwise a group whose only
        # posted angle was edited would read as never posted and take the fresh
        # lead-post branch instead of D4's top-level angle message. `lead_failed`:
        # a shared-channel lead whose first upload failed, so its retry still carries the
        # group copy instead of an angle label.
        already_posted: dict[int, bool] = {}
        any_posted = False
        lead_failed = False
        existing_channel: str | None = None
        members_by_id = {m.id: m for m in members}
        for mid in member_ids:
            row = _slack_export(session, mid, target)
            export = row if row is not None and row.status == ExportStatus.POSTED else None
            already_posted[mid] = _posted_current(export, members_by_id.get(mid))
            any_posted = any_posted or export is not None
            if export is not None and existing_channel is None:
                existing_channel = export.channel
            if mid == member_ids[0] and row is not None and row.status == ExportStatus.FAILED:
                lead_failed = True

    link = clip_link(settings, click_clip_id)
    group_comment = channel_comment_group(title, caption, users, game_name, link)
    upload_channel = _resolve_channel_id(
        client, existing_channel or target_channel
    )
    record_channel = existing_channel or target_channel
    # The group card rides under the lead's video, so its timeline is the lead's: the
    # times on it match the video right above it.
    # Built on first use, because a late-partner post usually sends no group card.
    lead_id = member_ids[0]
    group_text = _channel_text(title, _join_names(users))
    card_cache: dict[bool, list[dict]] = {}

    def _group_card(compact: bool = False) -> list[dict]:
        if not card_cache:
            timeline = _card_timeline(lead_id)
            for form in (False, True):
                card_cache[form] = build_channel_card(
                    title=title, who=_join_names(users), game=game_name, caption=caption, link=link,
                    timeline=timeline, compact=form,
                    angles=[(views[mid]["user"], clip_link(settings, mid)) for mid in member_ids],
                )
        return card_cache[compact]

    def _upload_angle(mid: int) -> tuple[bool, str | None, str | None]:
        """One angle's video. The lead goes bare with the group card posted under it
        (only when its video went: a lead that failed has no card, as it had no copy
        before); every other angle keeps its short "{player}'s angle" comment."""
        view = views[mid]
        angle = f"{view['user']}'s angle"
        is_lead = mid == lead_id
        result = _upload_rendition(
            client,
            channel=upload_channel,
            view=view,
            initial_comment=None if is_lead else f"*{mrkdwn_escape(angle)}* · {mrkdwn_escape(title)}",
            file_title=angle,
            failure=upload_failures.setdefault(mid, {}),
        )
        if is_lead and result[0]:
            # One Work Object per published angle (_clip_entity skips any other).
            entities = [e for e in (_clip_entity(m, client, settings) for m in member_ids) if e]
            _post_card_under_video(client, channel=upload_channel, clip_id=mid, blocks=_group_card(),
                                   text=group_text, fallback_text=group_comment, settings=settings,
                                   entities=entities or None, compact_blocks=_group_card(compact=True))
        return result
    upload_failures: dict[int, dict] = {}

    def _record(mids: list[int], ok: dict[int, bool], file_ids: dict, share_ts_by_id: dict) -> None:
        """Mark each uploaded member posted; a failed shared-channel member FAILED."""
        with Session(engine) as session:
            for mid in mids:
                if bros and not ok[mid]:
                    _mark_export_failed(
                        session, mid, target=target, channel=record_channel,
                        error_detail=upload_failures.get(mid) or {},
                    )
                    if failures is not None:
                        failures[mid] = upload_failures.get(mid) or {}
                    continue
                _mark_export_posted(
                    session, mid,
                    channel=record_channel,
                    channel_message_ts=share_ts_by_id.get(mid),
                    slack_file_id=file_ids.get(mid),
                    error_detail=upload_failures.get(mid) or None,
                    target=target,
                )
            session.commit()

    if any_posted:
        # Late-partner / partial: remaining angles as top-level channel videos.
        unposted = [mid for mid, posted in already_posted.items() if not posted]
        file_ids: dict[int, str | None] = {}
        share_ts_by_id: dict[int, str | None] = {}
        ok: dict[int, bool] = {}
        for mid in unposted:
            if mid == lead_id and not lead_failed:
                # A lead edited since its post goes again as an angle (D4), not
                # with a second group card.
                view = views[mid]
                angle = f"{view['user']}'s angle"
                ok[mid], fid, share_ts = _upload_rendition(
                    client,
                    channel=upload_channel,
                    view=view,
                    initial_comment=f"*{mrkdwn_escape(angle)}* · {mrkdwn_escape(title)}",
                    file_title=angle,
                    failure=upload_failures.setdefault(mid, {}),
                )
            else:
                ok[mid], fid, share_ts = _upload_angle(mid)
            file_ids[mid] = fid
            share_ts_by_id[mid] = share_ts
            if not ok[mid]:
                log.warning(
                    "post_clip_to_channel: late-partner upload skipped for clip %s", mid
                )

        _record(unposted, ok, file_ids, share_ts_by_id)
        log.info(
            "post_clip_to_channel: late-partner posted clips %s to %s (main channel)",
            unposted, record_channel,
        )
        if bros:
            return [mid for mid in member_ids if already_posted[mid] or ok.get(mid)]
        return member_ids

    # Fresh group post: every angle top-level. The lead is followed by the group card;
    # others get a short angle label. The group card alone if every upload fails
    # (game channel only).
    file_ids: dict[int, str | None] = {}
    share_ts_by_id: dict[int, str | None] = {}
    ok: dict[int, bool] = {}
    for mid in member_ids:
        ok[mid], fid, share_ts = _upload_angle(mid)
        file_ids[mid] = fid
        share_ts_by_id[mid] = share_ts
        if not ok[mid]:
            log.warning("post_clip_to_channel: group video skipped for clip %s", mid)

    if not any(ok.values()) and not bros:
        resp = _card_call(
            client.chat_postMessage, clip_id=lead_id, settings=settings,
            blocks=_group_card(), text=group_text,
            plain_blocks=build_group_channel_blocks(title, caption, users, game_name, link),
            channel=target_channel,
        )
        for mid in member_ids:
            share_ts_by_id[mid] = resp["ts"]
            ok[mid] = True  # the text card stands in for every angle

    _record(member_ids, ok, file_ids, share_ts_by_id)
    log.info(
        "post_clip_to_channel: group clips %s posted to %s (main channel)",
        member_ids, target_channel,
    )
    if bros:
        return [mid for mid in member_ids if ok[mid]]
    return member_ids


# One lock per (target, group-or-clip): held from the idempotency check through the
# last mark, because a double-click or a DM + web click at once would otherwise
# upload the same video twice in the seconds an upload takes over the server's 50↑. Keyed
# rather than global so one group's DGX copy synth (up to dgx_timeout_s) doesn't
# stall every other clip's post. One small Lock per clip ever sent — fine at ~10
# users. A `docker exec` one-off runs in another process, outside it.
_send_locks: dict[tuple[str, int], threading.Lock] = {}
_send_locks_guard = threading.Lock()


def _send_lock(key: tuple[str, int]) -> threading.Lock:
    with _send_locks_guard:
        return _send_locks.setdefault(key, threading.Lock())


def post_clip_to_channel(
    clip_id: int,
    *,
    target: str = SLACK_TARGET,
    failures: dict[int, dict] | None = None,
    client: WebClient | None = None,
    settings: Settings | None = None,
) -> list[int]:
    """Post the clip (or its whole co-op group) to the channel; mark export(s) posted.

    Solo → the bare video, then the channel card under it.
    Group → every angle as a top-level channel video, the group card under the lead's.
    Idempotent on the clicked clip; late partners post remaining angles in-channel.
    Returns the clip ids that are now POSTED (for the UI to flip).

    `target=BROS_TARGET` sends to the shared channel (SQUADCAM_SLACK_BROS_CHANNEL) on its own export
    rows instead. There "already sent" needs every group member sent and current,
    not just the clicked clip, because a failed angle is left unsent (see
    _post_group_to_channel) and must stay retryable from any angle's button. A
    failed angle's cause lands in `failures` (clip id → errors.describe), so `[]`
    with empty `failures` means blocked or missing, not failed.
    """
    settings = settings or get_settings()
    if not settings.slack_configured:
        _log_inert_once()
        return []
    if target == BROS_TARGET and not settings.slack_bros_channel:
        log.info("post_clip_to_channel: SQUADCAM_SLACK_BROS_CHANNEL unset — clip %s not sent", clip_id)
        return []
    client = client or _web_client(settings)

    from .coop import group_of

    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None or not is_published(clip):
            # An unpublished clip is still being analyzed and nobody sees it (D1).
            log.warning("post_clip_to_channel: clip %s not found or not published", clip_id)
            return []
        found = group_of(session, clip, settings, published_only=True)
        lock_key = min((m.id for m in found[1] if m.id is not None), default=clip_id) if found else clip_id

    with _send_lock((target, lock_key)):
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            if clip is None:
                log.warning("post_clip_to_channel: clip %s not found", clip_id)
                return []
            view = _clip_view(clip, session)
            blocker = clip_edit.group_blocking_request(session, clip, settings)
            if blocker is not None:
                # clip-reanalyze: never post a clip (or a group member) mid-edit, or
                # after a trim whose rebuild/analysis hasn't landed.
                log.info(
                    "post_clip_to_channel: clip %s blocked by edit request %s (%s) — skipping",
                    clip_id, blocker.id, clip_edit.blocking_detail(blocker),
                )
                return []
            found = group_of(session, clip, settings, published_only=True)
            if is_posted(session, clip_id, target) and (
                target == SLACK_TARGET
                or found is None
                or all(is_posted(session, m.id, target) for m in found[1] if m.id is not None)
            ):
                log.info("post_clip_to_channel: clip %s already posted — skipping", clip_id)
                if found:
                    return [m.id for m in found[1] if m.id is not None]
                return [clip_id]

            if found is None:
                return _post_solo_to_channel(
                    clip_id, view, client, settings, target=target, failures=failures
                )
            member_ids = [m.id for m in found[1]]

        with Session(engine) as session:
            members = [session.get(Clip, mid) for mid in member_ids]
            members = [m for m in members if m is not None]
        return _post_group_to_channel(
            members, clip_id, client, settings, target=target, failures=failures
        )


def post_and_refresh(
    clip_id: int, *, client: WebClient | None = None, settings: Settings | None = None
) -> list[int]:
    """Post (post_clip_to_channel), then re-render each posted clip's DM card so
    it says "Posted to …" instead of still offering Post — the stale button is what
    invited a second, skipped click. Shared by the DM Post button and the owner's
    Work Object and Home tab Post (`_owner_post`)."""
    posted = post_clip_to_channel(clip_id, client=client, settings=settings)
    for mid in posted:
        refresh_dm_card(mid, client=client, settings=settings)
    return posted


@dataclass
class BrosSend:
    """What a shared-channel send did, for the Slack reply and the web route alike.

    `status`: sent | partial | failed | already_sent | blocked | not_found |
    unconfigured. `failed` maps a clip id to its one-line cause (errors.summarize);
    `message` is the reply text either surface shows."""

    status: str
    message: str
    sent_ids: list[int] = field(default_factory=list)
    failed: dict[int, str] = field(default_factory=dict)


def send_to_bros(
    clip_id: int,
    *,
    original_filename: str | None = None,
    client: WebClient | None = None,
    settings: Settings | None = None,
) -> BrosSend:
    """Send the clip — every co-op angle — to the shared channel, then refresh each angle's
    DM card. The shared core behind the DM button and `POST
    /api/clips/{id}/export-bros`, so both report the same outcomes.

    `original_filename` is the DM button's rowid-reuse guard (the Delete button's);
    the web route passes None. Never raises for an expected outcome; a Slack or DB
    exception propagates for the caller to report."""
    settings = settings or get_settings()
    label = settings.slack_bros_label
    if not settings.slack_configured or not settings.slack_bros_channel:
        return BrosSend("unconfigured", f"Sending to {label} isn't set up.")
    from .coop import group_of

    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None or not is_published(clip) or (
            original_filename is not None and clip.original_filename != original_filename
        ):
            return BrosSend("not_found", "This clip is no longer available.")
        found = group_of(session, clip, settings, published_only=True)
        members = found[1] if found else [clip]
        member_ids = [m.id for m in members if m.id is not None]
        names = {m.id: (_clip_view(m, session)["user"]) for m in members}
        if all(is_posted(session, mid, BROS_TARGET) for mid in member_ids):
            return BrosSend("already_sent", f"Already in {label}.", sent_ids=member_ids)

    failures: dict[int, dict] = {}
    sent = post_clip_to_channel(
        clip_id, target=BROS_TARGET, failures=failures, client=client, settings=settings
    )
    for mid in member_ids:
        refresh_dm_card(mid, client=client, settings=settings)

    failed = {mid: summarize(detail) for mid, detail in failures.items()}
    if not sent and not failed:
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            blocker = (
                clip_edit.group_blocking_request(session, clip, settings) if clip else None
            )
        if blocker is not None:
            return BrosSend("blocked", f"Can't send yet: {clip_edit.blocking_detail(blocker)}.")
        return BrosSend("not_found", "This clip is no longer available.")
    reasons = "; ".join(f"{names.get(mid, mid)}'s angle failed: {why}" for mid, why in failed.items())
    if not failed:
        what = f"{len(sent)} angles" if len(sent) >= 2 else "the clip"
        return BrosSend("sent", f"Sent {what} to {label}.", sent_ids=sent)
    if not sent:
        return BrosSend("failed", f"Couldn't send to {label} — {reasons}.", failed=failed)
    return BrosSend(
        "partial",
        f"Sent {len(sent)} of {len(member_ids)} angles to {label} — {reasons}. "
        "Click again to retry the rest.",
        sent_ids=sent,
        failed=failed,
    )


async def _handle_bros_action(*, body, respond, settings: Settings) -> None:
    """The DM card's shared-channel send button, with feedback on every outcome (the
    silent `_on_post` is what this avoids). Open to whoever clicks, like Post.

    The whole body sits in one try/except whose fallback responds, the delete
    handler's shape, because a malformed envelope or a Slack error must still reach
    the clicker rather than Bolt's log."""
    label = settings.slack_bros_label
    try:
        value = json.loads(body["actions"][0]["value"])
        clip_id = int(value["clip_id"])
        original_filename = value["original_filename"]
        await respond(f"Sending to {label}…")
        result = await asyncio.to_thread(
            send_to_bros, clip_id, original_filename=original_filename, settings=settings
        )
        log.info("bros: clip %s → %s %s", clip_id, result.status, result.sent_ids)
        await respond(result.message)
    except Exception:
        log.exception("bros handler failed")
        try:
            await respond(f"Sorry, that didn't reach {label} — try again.")
        except Exception:
            log.exception("bros handler: fallback respond failed")


# Home tab (slack-app-home 1.2/1.3). Sizes keep the view far under Slack's 100 blocks:
# 5 waiting rows x 2 blocks, 5 cards x up to 2 blocks, plus headers and the chart.
HOME_WAITING_MAX = 5
HOME_RECENT_MAX = 5
HOME_WEEKS = 8
# "Not posted yet" counts as waiting only this long, because an older unposted clip
# was the owner's call to skip, not a pending one.
HOME_UNPOSTED_DAYS = 7
_HOME_STATE_MAX = 300


def _zone(tz: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(tz) if tz else ZoneInfo("UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _local(dt: datetime, zone: ZoneInfo) -> datetime:
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).astimezone(zone)


def _waiting_row(session: Session, clip: Clip, settings: Settings, since: datetime) -> dict | None:
    """What the player still has to do on this clip, by precedence: a story proposal
    on offer (decided on the clip page), a failed edit (retried there), then a recent
    DM'd clip not yet posted (Post right here)."""
    assert clip.id is not None
    auto = edit_view(clip) or {}
    if auto.get("proposal_span") and (auto.get("proposal") or {}).get("decision") == "pending":
        return {"state": f"Trim to {auto['proposal_span']}? Decide on the clip page.", "post": False}
    edit = clip_edit.latest_request_in(session, clip.id, settings)
    if edit and edit.get("status") == "failed":
        return {"state": f"Your edit failed: {edit.get('error') or 'try again on the clip page'}",
                "post": False}
    export = _slack_export(session, clip.id)
    captured = clip.capture_time_utc or clip.created_at
    if (export is not None and export.status == ExportStatus.DM_SENT
            and naive_utc(captured) >= naive_utc(since)):
        return {"state": "Not posted yet", "post": True}
    return None


def home_data(session: Session, user: User | None, settings: Settings) -> dict:
    """Everything the Home tab shows a player, from their own published clips only
    (D1: an unpublished clip is visible to nobody, the owner included). A recent
    card's poster is a poster-only signed link (`public_embed.poster_url`), None while
    the public embed is off, so the card goes without a hero."""
    # Imported here, because public_embed imports this module.
    from . import public_embed

    if user is None or user.id is None:
        return {"linked": False, "owner_slack_user_id": settings.slack_owner_user_id}
    clips = [c for c in session.exec(select(Clip).where(Clip.owner_user_id == user.id)).all()
             if is_published(c) and c.id is not None]
    clips.sort(key=lambda c: (naive_utc(c.capture_time_utc or c.created_at), c.id or 0), reverse=True)
    zone = _zone(user.tz)
    now = utcnow()
    since = now - timedelta(days=HOME_UNPOSTED_DAYS)
    waiting = []
    for clip in clips:
        row = _waiting_row(session, clip, settings, since)
        if row is None:
            continue
        view = _clip_view(clip, session)
        waiting.append({**row, "clip_id": clip.id, "title": view["title"],
                        "original_filename": clip.original_filename, "link": clip_link(settings, _require_id(clip))})
        if len(waiting) == HOME_WAITING_MAX:
            break
    recent = []
    for clip in clips[:HOME_RECENT_MAX]:
        view = _clip_view(clip, session)
        captured = _local(clip.capture_time_utc or clip.created_at, zone)
        bits = [mrkdwn_escape(view["game"]) if view["game"] else None, f"{captured:%b} {captured.day}"]
        duration = served_duration_s(clip)
        if duration:
            bits.append(_clock(duration))
        recent.append({
            "clip_id": clip.id, "title": view["title"], "subtitle": " · ".join(b for b in bits if b),
            "caption": _subtitle(view), "link": clip_link(settings, _require_id(clip)),
            "image_url": (public_embed.poster_url(settings, _require_id(clip))
                          if _poster_path(clip.thumbnail_path, settings) else None),
        })
    this_week = _local(now, zone).date()
    this_week -= timedelta(days=this_week.weekday())  # weeks start on Monday
    starts = [this_week - timedelta(weeks=i) for i in range(HOME_WEEKS - 1, -1, -1)]
    counts = dict.fromkeys(starts, 0)
    for clip in clips:
        day: date = _local(clip.capture_time_utc or clip.created_at, zone).date()
        start = day - timedelta(days=day.weekday())
        if start in counts:
            counts[start] += 1
    ids = [c.id for c in clips]
    rows = session.exec(select(Export).where(
        Export.clip_id.in_(ids),  # ty: ignore[missing-attribute]
        Export.status == ExportStatus.POSTED,
    )).all() if ids else []
    return {
        "linked": True,
        "gamertag": user.gamertag,
        "waiting": waiting,
        "recent": recent,
        "weeks": [(f"{d:%b} {d.day}", counts[d]) for d in starts],
        "totals": {"clips": len(clips),
                   "posted": sum(r.target == SLACK_TARGET for r in rows),
                   "bros": sum(r.target == BROS_TARGET for r in rows)},
        "bros_label": settings.slack_bros_label,
    }


def _require_id(clip: Clip) -> int:
    assert clip.id is not None
    return clip.id


def _open_button(link: str, action_id: str) -> dict:
    return {"type": "button", "text": {"type": "plain_text", "text": "Open"}, "url": link,
            "action_id": action_id}


def build_home_view(data: dict, *, settings: Settings | None = None) -> dict:
    """The Home tab view (`views.publish`) from `home_data`: waiting on you, recent
    clips as cards, and a bar chart of clips per week (bars, because Slack smooths a
    line chart between points)."""
    blocks: list[dict] = [{"type": "header", "text": {"type": "plain_text", "text": "Squadcam"}}]
    if not data.get("linked"):
        ask = f"<@{data['owner_slack_user_id']}>" if data.get("owner_slack_user_id") else "the Squadcam owner"
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": (
            "Your Slack account isn't linked to a Squadcam player yet. "
            f"Ask {ask} to link it, and your clips will show up here.")}})
        return {"type": "home", "blocks": blocks}

    blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": "*Waiting on you*"}})
    if not data["waiting"]:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": "Nothing waiting on you."}]})
    for row in data["waiting"]:
        state = _shorten(mrkdwn_escape(row["state"]), _HOME_STATE_MAX)
        title = _shorten(mrkdwn_escape(row["title"]), CARD_TITLE_MAX)
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": f"*{title}*\n{state}"}})
        elements = [_open_button(row["link"], f"{HOME_OPEN_ACTION_PREFIX}:w:{row['clip_id']}")]
        if row["post"]:
            elements.append({
                "type": "button", "text": {"type": "plain_text", "text": "Post"}, "style": "primary",
                "action_id": HOME_POST_ACTION_ID,
                "value": json.dumps({"clip_id": row["clip_id"], "original_filename": row["original_filename"]}),
            })
        blocks.append({"type": "actions", "elements": elements})

    if data["recent"]:
        blocks.append({"type": "divider"})
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": "*Recent clips*"}})
    for clip in data["recent"]:
        cards = _card_blocks(title=clip["title"], subtitle=clip["subtitle"], body=clip["caption"],
                             image_url=clip["image_url"])
        cards[0]["actions"] = [_open_button(clip["link"], f"{HOME_OPEN_ACTION_PREFIX}:r:{clip['clip_id']}")]
        blocks.extend(cards)

    totals = data["totals"]
    if totals["clips"]:
        labels = [label for label, _n in data["weeks"]]
        blocks.append({"type": "divider"})
        blocks.append({"type": "data_visualization", "title": "Your clips per week", "chart": {
            "type": "bar",
            "series": [{"name": "Clips", "data": [{"label": lb, "value": n} for lb, n in data["weeks"]]}],
            "axis_config": {"categories": labels, "x_label": "Week", "y_label": "Clips"},
        }})
        bros_label = (
            settings.slack_bros_label
            if settings is not None
            else (data.get("bros_label") or get_settings().slack_bros_label)
        )
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": (
            f"{totals['clips']} clips · {totals['posted']} posted to the game channel · "
            f"{totals['bros']} sent to {bros_label}")}]})
    return {"type": "home", "blocks": blocks}


def _home_data_for(slack_user_id: str, settings: Settings) -> dict:
    with Session(engine) as session:
        user = session.exec(select(User).where(User.slack_user_id == slack_user_id)).first()
        return home_data(session, user, settings)


def publish_home(slack_user_id: str, *, client: WebClient | None = None, settings: Settings | None = None) -> None:
    """Publish the player's Home tab. Called only when they open it or act from it,
    because `views.publish` is rate-limited. Each open re-mints the posters' signed
    links (`home_data`), so they never outlive the tab by more than a day.
    Never raises: a failure logs a WARNING."""
    settings = settings or get_settings()
    if not settings.slack_configured:
        return
    try:
        client = client or _web_client(settings)
        client.views_publish(
            user_id=slack_user_id,
            view=build_home_view(_home_data_for(slack_user_id, settings), settings=settings),
        )
    except Exception as exc:  # noqa: BLE001 — the Home tab is best-effort
        log.warning("publish_home: %s failed (%s)", slack_user_id, summarize(describe(exc)))


async def _handle_home_post(*, body: dict, client, settings: Settings) -> None:
    """Post from a Home tab row (`_handle_owner_post`), then republish the tab so the
    row reflects it."""
    await _handle_owner_post(body=body, client=client, settings=settings, source="home")
    user = body.get("user")
    slack_user_id = user.get("id") if isinstance(user, dict) else None
    if slack_user_id:
        await asyncio.to_thread(publish_home, slack_user_id, settings=settings)


def build_app(settings: Settings):
    """Build the AsyncApp with the DM card's handlers (Post, Delete, Reanalyze or trim + its modal, Try again, Undo trim, the auto editor's three, Send to the shared channel), `link_shared` unfurls, the side panel, the Work Object's Post, and the Home tab registered.

    Imported lazily inside so the slack_bolt async stack (aiohttp) is only pulled
    when Slack is actually configured.
    """
    from slack_bolt.async_app import AsyncApp

    app = AsyncApp(token=settings.slack_bot_token)

    @app.action(POST_ACTION_ID)
    async def _on_post(ack, body) -> None:
        await ack()
        clip_id = int(body["actions"][0]["value"])
        # The sync WebClient call runs off the event loop so the socket stays responsive.
        await asyncio.to_thread(post_and_refresh, clip_id, settings=settings)

    @app.action(DELETE_ACTION_ID)
    async def _on_delete(ack, body, client, respond) -> None:
        # Thin ack+delegate wrapper — the testable feedback logic is in
        # _handle_delete_action. Bolt injects client/respond/ack/body by kwarg name.
        await ack()
        await _handle_delete_action(body=body, client=client, respond=respond, settings=settings)

    @app.action(INSTRUCT_ACTION_ID)
    async def _on_instruct(ack, body, client, respond) -> None:
        await ack()
        await _handle_instruct_open(body=body, client=client, respond=respond)

    @app.view(INSTRUCT_SUBMIT_CALLBACK_ID)
    async def _on_instruct_submit(ack, body, view, client) -> None:
        # The handler acks itself: a refusal must ack with response_action=errors.
        await _handle_instruct_submit(ack=ack, body=body, view=view, client=client, settings=settings)

    @app.action(EDIT_RETRY_ACTION_ID)
    async def _on_edit_retry(ack, body, respond) -> None:
        await ack()
        await _handle_edit_retry(body=body, respond=respond, settings=settings)

    @app.action(UNDO_TRIM_ACTION_ID)
    async def _on_undo_trim(ack, body, respond) -> None:
        await ack()
        await _handle_undo_trim(body=body, respond=respond, settings=settings)

    @app.action(AUTO_UNDO_ACTION_ID)
    async def _on_auto_undo(ack, body, respond) -> None:
        await ack()
        await _handle_auto_edit(action="undo", body=body, respond=respond, settings=settings)

    @app.action(AUTO_APPLY_ACTION_ID)
    async def _on_auto_apply(ack, body, respond) -> None:
        await ack()
        await _handle_auto_edit(action="apply", body=body, respond=respond, settings=settings)

    @app.action(AUTO_KEEP_ACTION_ID)
    async def _on_auto_keep(ack, body, respond) -> None:
        await ack()
        await _handle_auto_edit(action="keep", body=body, respond=respond, settings=settings)

    @app.action(BROS_ACTION_ID)
    async def _on_send_bros(ack, body, respond) -> None:
        await ack()
        await _handle_bros_action(body=body, respond=respond, settings=settings)

    @app.event("link_shared")
    async def _on_link_shared(event) -> None:
        # Sync WebClient work (poster upload, chat.unfurl) runs off the event loop.
        await asyncio.to_thread(unfurl_links, event, settings=settings)

    @app.event("entity_details_requested")
    async def _on_entity_details(event, body) -> None:
        await asyncio.to_thread(present_clip_details, event, body, settings=settings)

    @app.action(ENTITY_POST_ACTION_ID)
    async def _on_entity_post(ack, body, client) -> None:
        await ack()
        await _handle_owner_post(body=body, client=client, settings=settings)

    @app.event("app_home_opened")
    async def _on_home_opened(event) -> None:
        if event.get("tab") != "home" or not event.get("user"):
            return
        await asyncio.to_thread(publish_home, event["user"], settings=settings)

    @app.action(HOME_POST_ACTION_ID)
    async def _on_home_post(ack, body, client) -> None:
        await ack()
        await _handle_home_post(body=body, client=client, settings=settings)

    @app.action(re.compile(f"^{HOME_OPEN_ACTION_PREFIX}:"))
    async def _on_home_open(ack) -> None:
        await ack()  # a url button: Slack opens the link itself

    @app.action(ENTITY_WATCH_ACTION_ID)
    async def _on_entity_watch(ack) -> None:
        await ack()  # a url button: Slack opens the link itself

    return app


async def socket_mode_loop(stop: asyncio.Event) -> None:
    """Run the Socket Mode listener until `stop` is set. Only started when configured.

    Uses connect_async (non-blocking) so we can await the stop event and close
    cleanly on shutdown, rather than start_async's sleep-forever.
    """
    settings = get_settings()
    if not settings.slack_configured:
        _log_inert_once()
        return
    from slack_bolt.adapter.socket_mode.aiohttp import AsyncSocketModeHandler

    handler = AsyncSocketModeHandler(build_app(settings), settings.slack_app_token)
    await handler.connect_async()
    log.info("Slack Socket Mode listener connected (channel target %s)", settings.slack_channel)
    try:
        await stop.wait()
    finally:
        await handler.close_async()
        log.info("Slack Socket Mode listener stopped")
