"""Slack export tests (R6/D6) — the DM-first ladder, with the Slack client mocked.

Covers: the Block Kit DM is well-formed and carries the clip id; dm_owner records
`dm_sent`; the button's post path posts to SQUADCAM_SLACK_CHANNEL and advances the export
to `posted`; and the module is INERT (no client calls, no rows) with no tokens.

Live Slack (real conversations_open / chat_postMessage / the Socket Mode websocket
round-trip) needs the user's actual app — see the report / module docstring.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from conftest import not_none
from slack_sdk.web.slack_response import SlackResponse
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from squadcam_backend import clip_delete, clip_edit, export_slack
from squadcam_backend.config import Settings
from squadcam_backend.export_slack import (
    DELETE_ACTION_ID,
    POST_ACTION_ID,
    _clip_view,
    _extract_verdict,
    _handle_delete_action,
    build_channel_blocks,
    build_deleted_card,
    build_dm_card,
    channel_comment_solo,
    clip_link,
    clip_title,
    display_title,
    dm_content_text,
    dm_owner,
    mrkdwn_escape,
    notify_dgx_swap,
    post_clip_to_channel,
)
from squadcam_backend.models import (
    Clip,
    ClipEditRequest,
    ClipStatus,
    EditStatus,
    Export,
    ExportStatus,
    Game,
    User,
    utcnow,
)

CONFIGURED = Settings(
    slack_bot_token="xoxb-test",
    slack_app_token="xapp-test",
    slack_channel="#kill-feed",
    slack_upload_settle_s=0.0,  # no real sleep between the DM video and card in tests
    base_url="https://squadcam.test",
)
UNCONFIGURED = Settings(slack_bot_token=None, slack_app_token=None, slack_channel=None)


@pytest.fixture
def db(monkeypatch):
    """In-memory DB seeded with one owner (Slack-mapped) + one ready clip; the
    module's engine is monkeypatched onto it so dm_owner/post_clip_to_channel use it.
    """
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        owner = User(
            gamertag="WolfRunner", real_name="Devon",
            tz="America/Los_Angeles", resilio_folder="Devon",
            login="dpeet@github", slack_user_id="U0DEVON",
        )
        s.add(owner)
        s.add(Game(name="Battlefield 6", aliases=["Battlefield 6", "BF6"]))
        s.commit()
        s.refresh(owner)
        game = not_none(s.exec(select(Game)).first())
        clip = Clip(
            owner_user_id=not_none(owner.id), game_id=game.id,
            original_filename="Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4",
            original_path="/drop/Devon/clip.mp4",
            capture_time_utc=datetime(2026, 8, 22, 4, 22, 4, tzinfo=UTC),
            status=ClipStatus.READY, published_at=utcnow(),
        )
        s.add(clip)
        s.commit()
        s.refresh(clip)
        clip_id = clip.id
    monkeypatch.setattr(export_slack, "engine", engine)
    # delete_clip_core (called by _handle_delete_action) opens its own
    # Session(clip_delete.engine) — without this patch the delete-handler tests
    # below would hit the LIVE DB (todo 4.2).
    monkeypatch.setattr(clip_delete, "engine", engine)
    # create_request/retry_request (the Slack instruct handlers) open their own
    # Session(clip_edit.engine), so this keeps them off the live DB too.
    monkeypatch.setattr(clip_edit, "engine", engine)
    return engine, clip_id


class _FakeUploadResponse:
    """Stands in for slack_sdk's `SlackResponse`: `.get()`/`[]` read the body, but
    `dict(resp)` RAISES (it iterates as a sequence, not key/value pairs) — the prod
    runtime the plain-dict mock hid. f4b6b7c added `dict(resp)`, which raised on the
    real response and, sitting outside the upload try/except, aborted dm_owner before
    it posted the card+button. Returning this from the mock makes the upload tests
    exercise the real contract instead of `dict(a_dict)`."""

    def __init__(self, data: dict):
        self.data = data

    def get(self, key, default=None):
        return self.data.get(key, default)

    def __getitem__(self, key):
        return self.data[key]

    def __iter__(self):
        # No keys()/mapping protocol, so dict() falls to the iterable-of-pairs path
        # and raises ValueError — matching dict(SlackResponse) in production.
        return iter(self.data)


def _mock_client() -> MagicMock:
    client = MagicMock()
    client.conversations_open.return_value = {"channel": {"id": "D0DEVON"}}
    client.chat_postMessage.return_value = {"ts": "1700000000.000100"}
    # #kill-feed → C999 (files_upload_v2 needs an id; names are rejected). A real
    # SlackResponse, because a bare dict hid that _resolve_channel_id dropped prod's
    # SlackResponse as a "bad reply" and uploaded with the raw #name.
    client.conversations_list.return_value = SlackResponse(
        client=None, http_verb="GET", api_url="conversations.list", req_args={},
        data={"ok": True, "channels": [{"id": "C999", "name": "kill-feed"}]},
        headers={}, status_code=200,
    )
    # completeUploadExternal shape — file id + channel share ts (for threading
    # co-op follow-ups under the lead video). A SlackResponse-shaped object, NOT a
    # bare dict, so the parsers are exercised the way prod calls them.
    client.files_upload_v2.return_value = _FakeUploadResponse({
        "files": [{
            "id": "F0CLIP",
            "shares": {"public": {"C999": [{"ts": "1700000000.000100"}]}},
        }],
    })
    return client


def _set_rendition(engine, clip_id: int, path) -> None:
    """Point the fixture clip's web_rendition_path at a real file on disk."""
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.web_rendition_path = str(path)
        s.add(clip)
        s.commit()


# --- Block Kit shape ---------------------------------------------------------

def test_dm_card_well_formed_and_carries_clip_id():
    view = {"clip_id": 42, "title": "Battlefield 6", "user": "WolfRunner", "game": "Battlefield 6",
            "caption": None, "verdict": None, "original_filename": "clip.mp4"}
    blocks = build_dm_card(view, "https://squadcam.test/clips/42", "#kill-feed")

    # One actions block with exactly three buttons (Post, Delete, Reanalyze or
    # trim), styled, targeting our action_ids.
    actions = [b for b in blocks if b["type"] == "actions"]
    assert len(actions) == 1
    assert len(actions[0]["elements"]) == 3
    button = actions[0]["elements"][0]
    assert button["type"] == "button"
    assert button["action_id"] == POST_ACTION_ID
    assert button["value"] == "42"  # clip id rides in the button value (as a string)
    assert "#kill-feed" in button["text"]["text"]
    rendered = str(blocks)
    assert "Battlefield 6" in rendered  # title
    assert "https://squadcam.test/clips/42" in rendered  # the watch link


def test_dm_card_delete_button_has_a_danger_confirm_dialog():
    # R1: Delete carries a `confirm` composition, styled danger, within Slack's
    # character limits (title <=100 / text <=300 / confirm <=30 / deny <=30).
    view = {"clip_id": 42, "title": "Battlefield 6", "user": "WolfRunner", "game": "Battlefield 6",
            "caption": None, "verdict": None, "original_filename": "clip.mp4"}
    blocks = build_dm_card(view, "https://squadcam.test/clips/42", "#kill-feed")
    actions = [b for b in blocks if b["type"] == "actions"]
    delete_button = actions[0]["elements"][1]  # Post stays elements[0]

    assert delete_button["type"] == "button"
    assert delete_button["action_id"] == DELETE_ACTION_ID
    assert delete_button["style"] == "danger"
    confirm = delete_button["confirm"]
    assert confirm["style"] == "danger"
    assert len(confirm["title"]["text"]) <= 100
    assert len(confirm["text"]["text"]) <= 300
    assert len(confirm["confirm"]["text"]) <= 30
    assert len(confirm["deny"]["text"]) <= 30


def test_dm_card_delete_button_value_carries_clip_id_and_filename():
    # R2 (value half): the rowid-reuse guard rides as JSON, not a bare clip id.
    view = {"clip_id": 42, "title": "Battlefield 6", "user": "WolfRunner", "game": "Battlefield 6",
            "caption": None, "verdict": None, "original_filename": "clip-42.mp4"}
    blocks = build_dm_card(view, "https://squadcam.test/clips/42", "#kill-feed")
    actions = [b for b in blocks if b["type"] == "actions"]
    delete_button = actions[0]["elements"][1]

    value = json.loads(delete_button["value"])
    assert value == {"clip_id": 42, "original_filename": "clip-42.mp4"}


def test_build_deleted_card_has_no_actions_block():
    # R3 (shape half): the retired card carries neither Post nor Delete.
    blocks = build_deleted_card(reason="Deleted.")
    assert not any(b["type"] == "actions" for b in blocks)
    assert "Deleted." in str(blocks)


# --- _handle_delete_action (Slack-feedback logic, plain-function per todo 3.5) ---


def _stage_source(engine, clip_id: int, tmp_path) -> Settings:
    """Point the clip at a real file under a scratch resilio root, and hand back
    the matching Settings — delete_clip_core's source-guard needs a real,
    contained path to unlink (FS behavior itself is covered by test_clip_delete.py;
    these tests exercise the Slack-feedback branching)."""
    resilio = tmp_path / "resilio"
    source = resilio / "Devon" / "clip.mp4"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"source")
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        assert clip is not None
        clip.original_path = str(source)
        s.add(clip)
        s.commit()
    return Settings(
        slack_bot_token=CONFIGURED.slack_bot_token,
        slack_app_token=CONFIGURED.slack_app_token,
        slack_channel=CONFIGURED.slack_channel,
        base_url=CONFIGURED.base_url,
        resilio_root=resilio,
        media_root=tmp_path / "media",
    )


def _delete_body(clip_id: int, original_filename: str, *, user_id: str = "U0DEVON") -> dict:
    """A hand-built block_actions envelope shaped like the one Bolt hands the
    handler: the JSON value plus the channel/message/user the handler reads."""
    return {
        "actions": [{"value": json.dumps({"clip_id": clip_id, "original_filename": original_filename})}],
        "user": {"id": user_id},
        "channel": {"id": "D0DEVON"},
        "message": {"ts": "1700000000.000200"},
    }


def test_handle_delete_action_success_deletes_clip_and_updates_card(db, tmp_path):
    engine, clip_id = db
    settings = _stage_source(engine, clip_id, tmp_path)
    filename = "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"
    client, respond = AsyncMock(), AsyncMock()
    body = _delete_body(clip_id, filename)

    asyncio.run(_handle_delete_action(body=body, client=client, respond=respond, settings=settings))

    respond.assert_awaited_once_with("Deleted.")
    client.chat_update.assert_awaited_once_with(
        channel="D0DEVON",
        ts="1700000000.000200",
        blocks=build_deleted_card(reason="Deleted."),
        text="Clip deleted.",
    )
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is None


def test_handle_delete_action_still_responds_when_chat_update_raises(db, tmp_path):
    # R3 invariant: the ephemeral respond is mandatory even when the best-effort
    # buttonless-card update fails.
    engine, clip_id = db
    settings = _stage_source(engine, clip_id, tmp_path)
    filename = "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"
    client, respond = AsyncMock(), AsyncMock()
    client.chat_update.side_effect = Exception("network blip")
    body = _delete_body(clip_id, filename)

    asyncio.run(_handle_delete_action(body=body, client=client, respond=respond, settings=settings))

    respond.assert_awaited_once_with("Deleted.")
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is None  # the delete itself still committed


def test_handle_delete_action_non_owner_leaves_card_and_clip(db, tmp_path):
    # R4: the clicking user isn't the owner (U0DEVON) — refused, card untouched.
    engine, clip_id = db
    settings = _stage_source(engine, clip_id, tmp_path)
    filename = "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"
    client, respond = AsyncMock(), AsyncMock()
    body = _delete_body(clip_id, filename, user_id="U0IMPOSTER")

    asyncio.run(_handle_delete_action(body=body, client=client, respond=respond, settings=settings))

    respond.assert_awaited_once_with("Only the clip's owner can delete it.")
    client.chat_update.assert_not_called()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None


def test_handle_delete_action_null_user_id_does_not_delete(db, tmp_path):
    # R4 fail-open guard: a payload with user.id=None must NOT reach the core —
    # there, require_owner_slack_user_id=None is the web route's open-delete
    # sentinel, so a falsy id would BYPASS the owner check. The clip stays put.
    engine, clip_id = db
    settings = _stage_source(engine, clip_id, tmp_path)
    filename = "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"
    client, respond = AsyncMock(), AsyncMock()
    body = _delete_body(clip_id, filename)
    body["user"]["id"] = None

    asyncio.run(_handle_delete_action(body=body, client=client, respond=respond, settings=settings))

    respond.assert_awaited_once_with("Couldn't verify who you are; delete cancelled.")
    client.chat_update.assert_not_called()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None  # clip row intact — core never ran


def test_handle_delete_action_missing_user_id_does_not_delete(db, tmp_path):
    # Same R4 guard, id key absent entirely: body["user"]["id"] raises KeyError
    # inside the outer try, so the malformed-envelope fallback responds and the
    # clip is left untouched (the core never ran).
    engine, clip_id = db
    settings = _stage_source(engine, clip_id, tmp_path)
    filename = "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"
    client, respond = AsyncMock(), AsyncMock()
    body = _delete_body(clip_id, filename)
    body["user"] = {}

    asyncio.run(_handle_delete_action(body=body, client=client, respond=respond, settings=settings))

    respond.assert_awaited_once()
    client.chat_update.assert_not_called()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None  # clip row intact — core never ran


def test_handle_delete_action_status_conflict_responds_only(db):
    engine, clip_id = db
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.status = ClipStatus.PROCESSING
        s.add(clip)
        s.commit()
    filename = "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"
    client, respond = AsyncMock(), AsyncMock()
    body = _delete_body(clip_id, filename)

    asyncio.run(_handle_delete_action(body=body, client=client, respond=respond, settings=CONFIGURED))

    respond.assert_awaited_once_with("This clip is still processing — try again once it's ready.")
    client.chat_update.assert_not_called()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None


def test_handle_delete_action_malformed_envelope_responds_once_never_raises(db):
    # Central silent-handler risk (todo risk #1): a missing envelope key (here,
    # "channel") must still surface feedback instead of vanishing into Bolt's log.
    engine, clip_id = db
    filename = "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"
    client, respond = AsyncMock(), AsyncMock()
    body = _delete_body(clip_id, filename)
    del body["channel"]

    asyncio.run(_handle_delete_action(body=body, client=client, respond=respond, settings=CONFIGURED))

    respond.assert_awaited_once()
    client.chat_update.assert_not_called()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None  # never reached the core


def test_handle_delete_action_malformed_json_value_responds_once_never_raises(db):
    engine, clip_id = db
    client, respond = AsyncMock(), AsyncMock()
    body = _delete_body(clip_id, "irrelevant.mp4")
    body["actions"][0]["value"] = "not-json"

    asyncio.run(_handle_delete_action(body=body, client=client, respond=respond, settings=CONFIGURED))

    respond.assert_awaited_once()
    client.chat_update.assert_not_called()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None


def test_handle_delete_action_stale_filename_retires_card(db, tmp_path):
    # FilenameMismatch/ClipNotFound path: a stale card whose value filename no
    # longer matches the row → retire the card to the buttonless "no longer
    # available" card AND tell the owner; the clip itself is untouched.
    engine, clip_id = db
    settings = _stage_source(engine, clip_id, tmp_path)
    client, respond = AsyncMock(), AsyncMock()
    body = _delete_body(clip_id, "Battlefield 6 2026.01.01 - 00.00.00.00.DVR.mp4")

    asyncio.run(_handle_delete_action(body=body, client=client, respond=respond, settings=settings))

    respond.assert_awaited_once()
    client.chat_update.assert_awaited_once_with(
        channel="D0DEVON",
        ts="1700000000.000200",
        blocks=build_deleted_card(reason="This clip is no longer available."),
        text="This clip is no longer available.",
    )
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None


def test_handle_delete_action_source_guard_refusal_responds_without_retiring(db, tmp_path):
    # Inner ClipDeleteError path: the core's containment guard refuses a symlinked
    # source capture (same provocation as test_clip_delete.py's source guard) —
    # the handler surfaces the detail and leaves the card AND clip intact.
    engine, clip_id = db
    settings = _stage_source(engine, clip_id, tmp_path)
    symlink = settings.resilio_root / "Devon" / "link.mp4"
    symlink.symlink_to(settings.resilio_root / "Devon" / "clip.mp4")
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.original_path = str(symlink)
        s.add(clip)
        s.commit()
    filename = "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"
    client, respond = AsyncMock(), AsyncMock()
    body = _delete_body(clip_id, filename)

    asyncio.run(_handle_delete_action(body=body, client=client, respond=respond, settings=settings))

    respond.assert_awaited_once_with("Couldn't delete: source capture is a symlink; refusing to delete")
    client.chat_update.assert_not_called()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None


def test_dm_content_text_carries_title_and_caption():
    view = {"clip_id": 42, "title": "Battlefield 6 · Aug 18", "user": "WolfRunner",
            "game": "Battlefield 6", "caption": "gg", "verdict": None}
    text = dm_content_text(view)
    assert "Battlefield 6 · Aug 18" in text and "gg" in text  # video's initial_comment


# --- link + title ------------------------------------------------------------

def test_clip_link_uses_the_query_param_the_spa_can_route():
    # `?clip=` opens the modal; a /clips/<id> path would 404 on reload (no router yet).
    assert clip_link(CONFIGURED, 42) == "https://squadcam.test/?clip=42"


def test_clip_link_tolerates_a_trailing_slash_in_base_url():
    settings = Settings(base_url="https://squadcam.test/")
    assert clip_link(settings, 42) == "https://squadcam.test/?clip=42"


def test_clip_title_is_game_plus_local_capture_time():
    clip = Clip(
        owner_user_id=1, original_filename="whatever.mp4", original_path="/x.mp4",
        capture_time_utc=datetime(2026, 8, 22, 4, 22, 4, tzinfo=UTC),
    )
    assert clip_title(clip, "Battlefield 6", "America/Los_Angeles") == "Battlefield 6 · Aug 21, 21:22"
    # Naive datetimes (SQLite drops tzinfo on read) are read as UTC, not local.
    clip.capture_time_utc = datetime(2026, 8, 22, 4, 22, 4)
    assert clip_title(clip, "Battlefield 6", "America/Los_Angeles") == "Battlefield 6 · Aug 21, 21:22"


def test_clip_title_falls_back_to_the_filename_stem_and_drops_an_unknown_time():
    clip = Clip(
        owner_user_id=1, original_filename="mystery clip.mp4", original_path="/x.mp4",
        capture_time_utc=None,
    )
    assert clip_title(clip, None, "UTC") == "mystery clip"
    assert clip_title(clip, "Battlefield 6", "UTC") == "Battlefield 6"


def test_display_title_strips_only_an_exact_fallback():
    clip = Clip(
        owner_user_id=1, original_filename="whatever.mp4", original_path="/x.mp4",
        capture_time_utc=datetime(2026, 8, 22, 4, 22, 4, tzinfo=UTC),
    )
    fallback = clip_title(clip, "Battlefield 6", "America/Los_Angeles")
    assert display_title(fallback, clip, "Battlefield 6", "America/Los_Angeles") == "Aug 21, 21:22"
    # Day is zero-padded, so the guard's \d{2} matches a single-digit day.
    clip.capture_time_utc = datetime(2026, 8, 4, 21, 22, tzinfo=UTC)
    padded = clip_title(clip, "Battlefield 6", "UTC")
    assert padded == "Battlefield 6 · Aug 04, 21:22"
    assert display_title(padded, clip, "Battlefield 6", "UTC") == "Aug 04, 21:22"
    # A rename keeps the old name on aliases; the stored fallback still strips.
    alias_title = clip_title(clip, "Chainedvehicles", "UTC")
    assert display_title(alias_title, clip, "Chained Wheels", "UTC", ["Chainedvehicles"]) == "Aug 04, 21:22"
    # A saved title that merely looks like the pattern is not this clip's fallback.
    lookalike = "Battlefield 6 · Aug 21, 21:22"
    assert display_title(lookalike, clip, "Battlefield 6", "UTC") == lookalike
    assert display_title("stuck the tank", clip, "Battlefield 6", "UTC") == "stuck the tank"
    stem = "Battlefield 6 2026.06.02 - 12.00.00.DVR"
    assert display_title(stem, clip, "Battlefield 6", "UTC") == stem
    assert display_title(lookalike, clip, None, "UTC") == lookalike
    # No capture time: the fallback is the game name alone, and it stays whole.
    clip.capture_time_utc = None
    assert display_title("Battlefield 6", clip, "Battlefield 6", "UTC") == "Battlefield 6"
    # The prefix is the whole name, so a separator inside the name is not a split.
    named = "Clair Obscur · Expedition 33"
    clip.capture_time_utc = datetime(2026, 8, 4, 21, 22, tzinfo=UTC)
    dotted = clip_title(clip, named, "UTC")
    assert display_title(dotted, clip, named, "UTC") == "Aug 04, 21:22"
    # A tz the host can't load keeps the stored title instead of raising.
    assert display_title(dotted, clip, named, "Not/AZone") == dotted
    # ZoneInfo raises ValueError for a path-like key, not ZoneInfoNotFoundError.
    assert display_title(dotted, clip, named, "/etc/passwd") == dotted


def test_dm_card_title_uses_the_shared_fallback(db):
    _engine, clip_id = db
    client = _mock_client()

    dm_owner(clip_id, client=client, settings=CONFIGURED)

    # No rendition on the fixture clip -> content text (msg 1) + decision (msg 2);
    # the title rides msg 1, the link msg 2, so check across both.
    rendered = str(client.chat_postMessage.call_args_list)
    assert "Battlefield 6 · " in rendered
    assert f"https://squadcam.test/?clip={clip_id}" in rendered


def test_dm_card_uses_the_stored_title_when_present(db):
    # C6a PATCH sets clip.title; the card must carry that, not silently fall
    # back to the computed game+time title (peer review finding).
    engine, clip_id = db
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.title = "Custom"
        s.add(clip)
        s.commit()
    client = _mock_client()

    dm_owner(clip_id, client=client, settings=CONFIGURED)

    rendered = str(client.chat_postMessage.call_args_list)  # both DM messages
    assert "Custom" in rendered
    assert "Battlefield 6 · " not in rendered


# --- dm_owner → dm_sent ------------------------------------------------------

def test_dm_owner_dms_owner_and_records_dm_sent(db):
    engine, clip_id = db
    client = _mock_client()

    dm_owner(clip_id, client=client, settings=CONFIGURED)

    # Opened the IM with the owner's Slack id, then posted the card into it.
    client.conversations_open.assert_called_once_with(users="U0DEVON")
    kwargs = client.chat_postMessage.call_args.kwargs
    assert kwargs["channel"] == "D0DEVON"
    actions = next(b for b in kwargs["blocks"] if b["type"] == "actions")
    assert actions["elements"][0]["value"] == str(clip_id)

    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
    assert export.status == ExportStatus.DM_SENT
    assert export.dm_message_ts == "1700000000.000100"
    assert export.posted_at is None


def test_notify_dgx_swap_dms_the_owner_id_when_set(monkeypatch):
    client = _mock_client()
    monkeypatch.setattr(export_slack, "_web_client", lambda s: client)
    settings = CONFIGURED.model_copy(update={"slack_owner_user_id": "U0ALEX0001"})
    notify_dgx_swap(settings, chosen="qwen3.8-27b-vl", resident=["gemma-4-31b"],
                    reason="resident_not_vision")
    client.conversations_open.assert_called_once_with(users="U0ALEX0001")
    kwargs = client.chat_postMessage.call_args.kwargs
    assert kwargs["channel"] == "D0DEVON"  # the opened IM channel, not #kill-feed
    assert "qwen3.8-27b-vl" in kwargs["text"] and "gemma-4-31b" in kwargs["text"]


def test_notify_dgx_swap_falls_back_to_channel_without_owner_id(monkeypatch):
    client = _mock_client()
    monkeypatch.setattr(export_slack, "_web_client", lambda s: client)
    notify_dgx_swap(CONFIGURED, chosen="qwen3.8-27b-vl", resident=[],
                    reason="none_loaded")  # slack_owner_user_id unset
    client.conversations_open.assert_not_called()
    assert client.chat_postMessage.call_args.kwargs["channel"] == "#kill-feed"


def test_notify_dgx_swap_escapes_resident_ids(monkeypatch):
    # A resident id with mrkdwn control chars must be escaped, not injected.
    client = _mock_client()
    monkeypatch.setattr(export_slack, "_web_client", lambda s: client)
    settings = CONFIGURED.model_copy(update={"slack_owner_user_id": "U0DEVON"})
    notify_dgx_swap(settings, chosen="qwen3.8-27b-vl", resident=["evil<!channel>"],
                    reason="resident_not_vision")
    text = client.chat_postMessage.call_args.kwargs["text"]
    assert "<!channel>" not in text and "&lt;!channel&gt;" in text


def test_notify_dgx_swap_inert_when_slack_unconfigured(monkeypatch):
    # Must not even build a client when Slack isn't configured — fail if it tries.
    monkeypatch.setattr(export_slack, "_web_client",
                        lambda s: pytest.fail("built a Slack client while unconfigured"))
    notify_dgx_swap(UNCONFIGURED, chosen="qwen3.8-27b-vl", resident=[], reason="none_loaded")


def test_dm_owner_skips_when_owner_has_no_slack_id(db):
    engine, clip_id = db
    with Session(engine) as s:
        owner = not_none(s.exec(select(User)).first())
        owner.slack_user_id = None
        s.add(owner)
        s.commit()
    client = _mock_client()

    dm_owner(clip_id, client=client, settings=CONFIGURED)

    client.chat_postMessage.assert_not_called()
    with Session(engine) as s:
        assert s.exec(select(Export)).first() is None


# --- button handler path → posted -------------------------------------------

def test_post_clip_to_channel_posts_and_records_posted(db):
    engine, clip_id = db
    # Owner was already DM'd — the row is in dm_sent, awaiting the click.
    with Session(engine) as s:
        s.add(Export(clip_id=clip_id, target="slack", dm_message_ts="1700000000.000100"))
        s.commit()
    client = _mock_client()

    post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)

    kwargs = client.chat_postMessage.call_args.kwargs
    assert kwargs["channel"] == "#kill-feed"  # posts to SQUADCAM_SLACK_CHANNEL, not the DM
    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
    assert export.status == ExportStatus.POSTED
    assert export.channel == "#kill-feed"
    assert export.posted_at is not None


def test_post_routes_to_the_games_channel(db):
    engine, clip_id = db
    # Give the clip's game a channel id — the post should target it, not the fallback.
    with Session(engine) as s:
        game = not_none(s.exec(select(Game)).first())
        game.slack_channel = "C0GAME0001"
        s.add(game)
        s.commit()
    client = _mock_client()

    post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)

    assert client.chat_postMessage.call_args.kwargs["channel"] == "C0GAME0001"
    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
    assert export.channel == "C0GAME0001"


def test_post_falls_back_to_global_channel_when_game_has_none(db):
    _engine, clip_id = db  # seeded game has no slack_channel
    client = _mock_client()

    post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)

    assert client.chat_postMessage.call_args.kwargs["channel"] == "#kill-feed"


def test_post_clip_to_channel_is_idempotent(db):
    engine, clip_id = db
    with Session(engine) as s:
        s.add(Export(clip_id=clip_id, target="slack", status=ExportStatus.POSTED))
        s.commit()
    client = _mock_client()

    post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)

    client.chat_postMessage.assert_not_called()  # already posted — no second post


# --- video upload into the card's thread (C1) --------------------------------

def test_dm_owner_uploads_bare_video_then_the_card(db, tmp_path):
    engine, clip_id = db
    rendition = tmp_path / "clip.mp4"
    rendition.write_bytes(b"fake mp4 bytes")
    _set_rendition(engine, clip_id, rendition)
    client = _mock_client()

    dm_owner(clip_id, client=client, settings=CONFIGURED)

    # DM message 1: the video by ITSELF — inline (no thread_ts), no caption text.
    kwargs = client.files_upload_v2.call_args.kwargs
    assert kwargs["channel"] == "D0DEVON"
    assert "thread_ts" not in kwargs  # inline in the DM, not a collapsed thread reply
    assert "initial_comment" not in kwargs  # video alone; the text is the card below
    assert kwargs["file"] == str(rendition)
    # DM message 2: the info card with everything else + the button.
    assert client.chat_postMessage.call_count == 1
    actions = next(b for b in client.chat_postMessage.call_args.kwargs["blocks"] if b["type"] == "actions")
    assert actions["elements"][0]["value"] == str(clip_id)

    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
    assert export.slack_file_id == "F0CLIP"


def test_dm_owner_posts_card_even_when_upload_response_is_not_a_plain_dict(db, tmp_path):
    # Regression (f4b6b7c): the upload returns a SlackResponse, not a dict; the old
    # `dict(resp)` raised outside the try/except and killed dm_owner AFTER the video
    # upload but BEFORE the card, so the owner got the video with no Post button.
    # _mock_client now returns a SlackResponse-shaped object, so this reproduces it.
    engine, clip_id = db
    rendition = tmp_path / "clip.mp4"
    rendition.write_bytes(b"fake mp4 bytes")
    _set_rendition(engine, clip_id, rendition)
    client = _mock_client()
    # Guard the premise: dict(resp) really would have blown up on this response.
    with pytest.raises(ValueError):
        dict(client.files_upload_v2.return_value)

    dm_owner(clip_id, client=client, settings=CONFIGURED)

    # The card (message 2) with the Post button must still go out.
    assert client.chat_postMessage.call_count == 1
    actions = next(b for b in client.chat_postMessage.call_args.kwargs["blocks"] if b["type"] == "actions")
    assert actions["elements"][0]["action_id"] == POST_ACTION_ID
    # And dm_owner ran to completion — the export row is written with the parsed id.
    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
    assert export.slack_file_id == "F0CLIP"


def test_post_clip_to_channel_uploads_video_with_comment(db, tmp_path):
    """The bare video, then the channel card under it (slack-rich-cards Phase 2)."""
    engine, clip_id = db
    rendition = tmp_path / "clip.mp4"
    rendition.write_bytes(b"fake mp4 bytes")
    _set_rendition(engine, clip_id, rendition)
    client = _mock_client()

    post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)

    kwargs = client.files_upload_v2.call_args.kwargs
    assert kwargs["channel"] == "C999"  # #kill-feed resolved via conversations_list
    assert "thread_ts" not in kwargs
    assert "initial_comment" not in kwargs
    assert kwargs["file"] == str(rendition)
    card = client.chat_postMessage.call_args.kwargs
    assert card["blocks"][0]["type"] == "section"  # compact: the Work Object carries the rest
    assert "Watch in Squadcam" not in str(card["blocks"])
    assert card["metadata"]["entities"]

    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
    assert export.slack_file_id == "F0CLIP"
    assert export.channel_message_ts == "1700000000.000100"


def test_post_clip_to_channel_resolves_hash_name_to_channel_id(db, tmp_path):
    # SQUADCAM_SLACK_CHANNEL is "#kill-feed"; files_upload_v2 needs the C… id.
    engine, clip_id = db
    rendition = tmp_path / "clip.mp4"
    rendition.write_bytes(b"fake mp4 bytes")
    _set_rendition(engine, clip_id, rendition)
    client = _mock_client()

    post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)

    client.conversations_list.assert_called()
    assert client.files_upload_v2.call_args.kwargs["channel"] == "C999"
    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
    assert export.channel == "#kill-feed"  # export row still records the configured target


def test_dm_owner_posts_card_and_export_row_even_when_upload_raises(db, tmp_path):
    engine, clip_id = db
    rendition = tmp_path / "clip.mp4"
    rendition.write_bytes(b"fake mp4 bytes")
    _set_rendition(engine, clip_id, rendition)
    client = _mock_client()
    client.files_upload_v2.side_effect = RuntimeError("slack is down")

    dm_owner(clip_id, client=client, settings=CONFIGURED)  # must not raise

    # Upload raised -> no video, but the info card (which carries the full title/
    # caption/judgment) still posts: one chat_postMessage, export row still written.
    client.chat_postMessage.assert_called_once()
    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
    assert export.status == ExportStatus.DM_SENT
    assert export.slack_file_id is None  # degraded mode: no video


def test_post_clip_to_channel_falls_back_to_card_when_upload_raises(db, tmp_path):
    engine, clip_id = db
    rendition = tmp_path / "clip.mp4"
    rendition.write_bytes(b"fake mp4 bytes")
    _set_rendition(engine, clip_id, rendition)
    client = _mock_client()
    client.files_upload_v2.side_effect = RuntimeError("slack is down")

    post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)  # must not raise

    client.chat_postMessage.assert_called_once()  # text-only fallback
    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
    assert export.status == ExportStatus.POSTED
    assert export.slack_file_id is None
    assert export.channel_message_ts == "1700000000.000100"


def test_upload_response_missing_files_or_ts_does_not_crash(db, tmp_path):
    engine, clip_id = db
    rendition = tmp_path / "clip.mp4"
    rendition.write_bytes(b"fake mp4 bytes")
    _set_rendition(engine, clip_id, rendition)
    client = _mock_client()
    # No "files" key at all, and (unlike chat.postMessage) no "ts" either — a
    # files.completeUploadExternal reply never carries a message ts.
    client.files_upload_v2.return_value = {"ok": True}

    dm_owner(clip_id, client=client, settings=CONFIGURED)  # must not raise/crash

    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
    assert export.status == ExportStatus.DM_SENT
    assert export.slack_file_id is None

    # An empty "files" list is equally realistic (e.g. a partial failure) and
    # must not crash either.
    client.files_upload_v2.return_value = {"files": []}
    post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)
    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
    assert export.status == ExportStatus.POSTED
    assert export.slack_file_id is None


def test_missing_rendition_file_skips_upload_but_still_sends_the_card(db, tmp_path):
    engine, clip_id = db
    # web_rendition_path points at a file that was never written (e.g. process_clip
    # hasn't run yet, or was cleaned up) — not merely unset.
    _set_rendition(engine, clip_id, tmp_path / "never-written.mp4")
    client = _mock_client()

    dm_owner(clip_id, client=client, settings=CONFIGURED)

    # No rendition -> no upload, but the info card still posts (it carries the full
    # title/caption/judgment on its own): one chat_postMessage.
    client.chat_postMessage.assert_called_once()
    client.files_upload_v2.assert_not_called()
    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
    assert export.status == ExportStatus.DM_SENT
    assert export.slack_file_id is None


def test_unset_rendition_path_falls_back_to_channel_card(db):
    _engine, clip_id = db  # fixture clip has web_rendition_path=None
    client = _mock_client()

    post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)

    client.chat_postMessage.assert_called_once()
    client.files_upload_v2.assert_not_called()


def test_channel_comment_solo_carries_title_caption_and_link():
    view = {
        "clip_id": 7, "title": "M2010 double headshot", "user": "WolfRunner",
        "game": "Battlefield 6", "caption": "108m headshot into a squad wipe",
        "verdict": _extract_verdict({
            "title": "M2010 double headshot", "auto_post": True, "confidence": 0.72,
            "reason": "two long-range headshots",
            "caption": "108m headshot into a squad wipe", "tags": ["sniper"],
        }),
    }
    text = channel_comment_solo(view, "https://squadcam.test/?clip=7")
    assert "M2010 double headshot" in text
    assert "108m headshot into a squad wipe" in text
    assert "WolfRunner" in text
    assert "https://squadcam.test/?clip=7" in text
    assert "confidence" not in text  # judgment stays out of the channel


# --- mrkdwn escaping (C1) ------------------------------------------------------

def test_mrkdwn_escape_escapes_ampersand_first():
    # If `<`/`>` were escaped before `&`, the entities they introduce would get
    # double-escaped (&lt; -> &amp;lt;). Assert the actual, correct output instead
    # of just the ordering, so a regression in either direction fails loudly.
    assert mrkdwn_escape("Tom & Jerry <3 > 2") == "Tom &amp; Jerry &lt;3 &gt; 2"


def test_mrkdwn_escape_all_three_reserved_characters():
    assert mrkdwn_escape("a & b < c > d") == "a &amp; b &lt; c &gt; d"
    assert mrkdwn_escape("no special chars") == "no special chars"


def test_build_blocks_escape_user_influenced_title_and_caption():
    # "user" and "game" are also user-influenced (gamertag; game names come from
    # filenames) and get the same treatment — see the dedicated test below.
    view = {
        "clip_id": 1,
        "title": "Clutch <win> & win",
        "user": "WolfRunner",
        "game": None,
        "caption": "gg & gg <3",
        "verdict": None,
    }
    dm_content = dm_content_text(view)  # title + caption ride above the DM video
    assert "Clutch &lt;win&gt; &amp; win" in dm_content
    assert "gg &amp; gg &lt;3" in dm_content
    assert "Clutch <win> & win" not in dm_content  # the raw, unescaped form is gone

    channel_rendered = str(build_channel_blocks(view, "https://squadcam.test/?clip=1"))
    assert "Clutch &lt;win&gt; &amp; win" in channel_rendered
    assert "gg &amp; gg &lt;3" in channel_rendered


def test_build_blocks_escape_user_and_game_too():
    # user + game appear only on the channel post now (the DM leads with the video
    # + title/caption); both are user-influenced and must be escaped there.
    view = {
        "clip_id": 1,
        "title": "Ace",
        "user": "Bear & <Runner>",
        "game": "Tom & Jerry <Kart>",
        "caption": None,
        "verdict": None,
    }
    channel_rendered = str(build_channel_blocks(view, "https://squadcam.test/?clip=1"))
    assert "Bear &amp; &lt;Runner&gt;" in channel_rendered
    assert "Tom &amp; Jerry &lt;Kart&gt;" in channel_rendered
    assert "Bear & <Runner>" not in channel_rendered
    assert "Tom & Jerry <Kart>" not in channel_rendered


# --- inert with no tokens ----------------------------------------------------

def test_dm_owner_inert_without_tokens(db):
    engine, clip_id = db
    client = _mock_client()

    dm_owner(clip_id, client=client, settings=UNCONFIGURED)

    client.conversations_open.assert_not_called()
    client.chat_postMessage.assert_not_called()
    with Session(engine) as s:
        assert s.exec(select(Export)).first() is None


def test_settings_slack_configured_flag():
    assert CONFIGURED.slack_configured is True
    assert UNCONFIGURED.slack_configured is False


def test_socket_mode_loop_returns_immediately_when_inert(monkeypatch):
    # Not configured → returns without importing/starting the aiohttp handler, so
    # awaiting it completes instead of blocking on a connection.

    monkeypatch.setattr(export_slack, "get_settings", lambda: UNCONFIGURED)
    asyncio.run(export_slack.socket_mode_loop(asyncio.Event()))


# --- Detection verdict on the card (3.2 / D10 v1) ----------------------------


_VERDICT = {
    "title": "M2010 double headshot",
    "auto_post": True,
    "confidence": 0.72,
    "reason": "two long-range headshots",
    "caption": "108m headshot into a squad wipe",
    "tags": ["sniper"],
}


def test_extract_verdict_ignores_degrade_and_pending():
    assert _extract_verdict(None) is None                       # detection off/pending
    assert _extract_verdict({"error": "vlm_failed"}) is None     # degrade record
    assert _extract_verdict({"reason": "x"}) is None             # no confidence -> not usable
    v = not_none(_extract_verdict(_VERDICT))
    assert v["confidence"] == 0.72 and v["auto_post"] is True and v["title"] == "M2010 double headshot"
    assert "category" not in v


def test_dm_shows_ai_title_subtitle_and_judgment():
    # The shape detect._persist produces: the verdict title/caption mirrored into
    # the stored title/caption columns, which the card renders.
    view = {"clip_id": 7, "title": "M2010 double headshot", "user": "WolfRunner",
            "game": "Battlefield 6", "caption": "108m headshot into a squad wipe",
            "verdict": _extract_verdict(_VERDICT), "original_filename": "clip.mp4"}
    # Message 1 (video's initial_comment): AI title (headline) + caption (subtitle).
    content = dm_content_text(view)
    assert "M2010 double headshot" in content
    assert "108m headshot into a squad wipe" in content
    # Message 2 (the info card): title + caption + the judgment + button.
    card = str(build_dm_card(view, "https://squadcam.test/?clip=7", "#kill-feed"))
    assert "M2010 double headshot" in card and "108m headshot into a squad wipe" in card
    assert "72% confidence" in card
    assert "two long-range headshots" in card               # the reason


def test_channel_post_carries_ai_title_subtitle_but_not_the_judgment():
    view = {"clip_id": 7, "title": "M2010 double headshot", "user": "WolfRunner",
            "game": "Battlefield 6", "caption": "108m headshot into a squad wipe",
            "verdict": _extract_verdict(_VERDICT)}
    rendered = str(build_channel_blocks(view, "https://squadcam.test/?clip=7"))
    assert "M2010 double headshot" in rendered              # AI title shared
    assert "108m headshot into a squad wipe" in rendered    # AI caption (subtitle) shared
    assert "confidence" not in rendered                     # judgment stays private to the DM
    assert "two long-range headshots" not in rendered


def _set_edited_copy(engine, clip_id: int) -> None:
    """A clip whose verdict says one thing and whose stored title/caption (a web
    PATCH) say another — the edited-title bug's shape."""
    with Session(engine) as s:
        clip = s.get(Clip, clip_id)
        assert clip is not None
        clip.detection_json = dict(_VERDICT)
        clip.title = "Owner's own title"
        clip.caption = "owner wrote this"
        s.add(clip)
        s.commit()


def test_edited_title_and_caption_beat_the_verdict_on_every_slack_surface(db):
    engine, clip_id = db
    _set_edited_copy(engine, clip_id)
    with Session(engine) as s:
        clip = s.get(Clip, clip_id)
        assert clip is not None
        view = _clip_view(clip, s)

    surfaces = {
        "dm_content_text": dm_content_text(view),
        "build_dm_card": str(build_dm_card(view, "https://squadcam.test/?clip=1", "Post")),
        "channel_comment_solo": channel_comment_solo(view, "https://squadcam.test/?clip=1"),
    }
    for name, text in surfaces.items():
        assert "Owner's own title" in text, name
        assert "owner wrote this" in text, name
        assert "M2010 double headshot" not in text, name
        assert "108m headshot into a squad wipe" not in text, name


def test_edited_title_is_the_uploaded_file_title(db, tmp_path):
    engine, clip_id = db
    _set_edited_copy(engine, clip_id)
    rendition = tmp_path / "clip.mp4"
    rendition.write_bytes(b"fake mp4 bytes")
    _set_rendition(engine, clip_id, rendition)
    client = _mock_client()

    post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)

    assert client.files_upload_v2.call_args.kwargs["title"] == "Owner's own title"


def test_subtitle_is_omitted_when_the_caption_repeats_the_title():
    view = {"clip_id": 7, "title": "Same line", "user": "WolfRunner", "game": None,
            "caption": "Same line", "verdict": None}
    assert dm_content_text(view) == "*Same line*"


def test_group_fallback_copy_uses_the_first_members_stored_title(db, tmp_path):
    engine, clip_id = db
    partner_id = _add_coop_partner(engine, clip_id, tmp_path)
    _set_edited_copy(engine, clip_id)
    with Session(engine) as s:
        members = [c for c in (s.get(Clip, clip_id), s.get(Clip, partner_id)) if c is not None]
        title, _caption = export_slack._group_copy(s, members, None)
    assert title == "Owner's own title"


def test_dm_degrades_to_title_when_no_verdict():
    # No verdict (detection off/pending/degraded) -> content is the stored title +
    # user caption; the decision message carries no judgment line, just the button.
    view = {"clip_id": 7, "title": "Battlefield 6 · Aug 18", "user": "WolfRunner",
            "game": "Battlefield 6", "caption": "gg", "verdict": None,
            "original_filename": "clip.mp4"}
    card = str(build_dm_card(view, "https://squadcam.test/?clip=7", "#kill-feed"))
    assert "Battlefield 6 · Aug 18" in card and "gg" in card
    assert "confidence" not in card


def test_clip_view_surfaces_the_stored_verdict(db):
    engine, clip_id = db
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.detection_json = dict(_VERDICT)
        s.add(clip)
        s.commit()
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        view = _clip_view(clip, s)
    assert view["verdict"]["caption"] == "108m headshot into a squad wipe"
    assert view["verdict"]["confidence"] == 0.72


# --- Co-op group channel post ------------------------------------------------


def _add_coop_partner(engine, clip_id: int, tmp_path, *, offset_s: float = 30) -> int:
    """Second owner + READY FILENAME clip whose span overlaps `clip_id`'s. Both
    clips get a 45s duration so that, at the default 30s capture offset, their
    real-world spans [capture-45, capture] genuinely overlap (~15s) under the
    interval-overlap correlation rule."""
    from datetime import timedelta

    from squadcam_backend.models import TimeSource

    rendition = tmp_path / f"partner-{clip_id}.mp4"
    rendition.write_bytes(b"fake mp4")
    with Session(engine) as s:
        primary = not_none(s.get(Clip, clip_id))
        partner = User(
            gamertag="redfox13", real_name="Sam",
            tz="America/New_York", resilio_folder="orion",
            slack_user_id="U0SAM",
        )
        s.add(partner)
        s.commit()
        s.refresh(partner)
        primary.time_source = TimeSource.FILENAME
        primary.duration_s = 45.0
        primary.web_rendition_path = str(tmp_path / "primary.mp4")
        (tmp_path / "primary.mp4").write_bytes(b"fake")
        s.add(primary)
        other = Clip(
            owner_user_id=not_none(partner.id),
            game_id=primary.game_id,
            original_filename="partner.mp4",
            original_path="/drop/orion/partner.mp4",
            capture_time_utc=not_none(primary.capture_time_utc) + timedelta(seconds=offset_s),
            time_source=TimeSource.FILENAME,
            status=ClipStatus.READY, published_at=utcnow(),
            duration_s=45.0,
            web_rendition_path=str(rendition),
        )
        s.add(other)
        s.commit()
        s.refresh(other)
        return not_none(other.id)


def _group_card_text(client: MagicMock) -> str:
    """The one channel card message a group post sent (under the lead video)."""
    client.chat_postMessage.assert_called_once()
    return str(client.chat_postMessage.call_args.kwargs["blocks"])


def test_group_post_all_angles_top_level_in_channel(db, tmp_path):
    engine, clip_id = db
    partner_id = _add_coop_partner(engine, clip_id, tmp_path)
    client = _mock_client()

    posted = post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)

    assert set(posted) == {clip_id, partner_id}
    assert client.files_upload_v2.call_count == 2
    lead = client.files_upload_v2.call_args_list[0].kwargs
    follow = client.files_upload_v2.call_args_list[1].kwargs
    assert "initial_comment" not in lead  # the lead goes bare, the group card follows it
    card = _group_card_text(client)
    assert "Watch in Squadcam" not in card  # compact: the Work Objects carry the Watch buttons
    assert "shared by WolfRunner" in card and "Angles:" in card
    assert "thread_ts" not in lead
    assert "thread_ts" not in follow
    assert follow["title"] == "redfox13's angle"
    assert "redfox13's angle" in follow["initial_comment"]

    with Session(engine) as s:
        for cid in (clip_id, partner_id):
            export = s.exec(select(Export).where(Export.clip_id == cid)).one()
            assert export.status == ExportStatus.POSTED
            assert export.channel_message_ts == "1700000000.000100"


def test_group_post_uses_synthesized_copy_when_present(db, tmp_path, monkeypatch):
    from squadcam_backend import coop as coop_module
    from squadcam_backend.coop import link_coop_group
    from squadcam_backend.models import CoopGroup

    engine, clip_id = db
    partner_id = _add_coop_partner(engine, clip_id, tmp_path)
    with Session(engine) as s:
        link_coop_group(s, not_none(s.get(Clip, clip_id)))
        group = s.exec(select(CoopGroup)).one()
        group.title = "Rooftop trade from two POVs"
        group.caption = "Devon and Sam catch the same push."
        s.add(group)
        s.commit()
    synth = MagicMock()
    monkeypatch.setattr(coop_module, "maybe_synthesize_coop_copy", synth)
    client = _mock_client()

    post_clip_to_channel(partner_id, client=client, settings=CONFIGURED)

    synth.assert_not_called()
    comment = _group_card_text(client)
    assert "Rooftop trade from two POVs" in comment  # the compact card has no caption


def test_group_post_synthesizes_copy_on_the_fly_when_missing(db, tmp_path, monkeypatch):
    """Post-time belt-and-suspenders: missing group title → synth before card."""
    from squadcam_backend import coop as coop_module
    from squadcam_backend.coop import link_coop_group
    from squadcam_backend.models import CoopGroup

    engine, clip_id = db
    _add_coop_partner(engine, clip_id, tmp_path)
    monkeypatch.setattr(coop_module, "engine", engine)
    calls: list[int] = []

    def fake_synth(cid: int, *, settings=None) -> None:
        calls.append(cid)
        with Session(engine) as s:
            group = link_coop_group(s, not_none(s.get(Clip, cid)))
            assert group is not None
            group.title = "On-the-fly rooftop trade"
            group.caption = "Synthed at post time."
            s.add(group)
            s.commit()

    monkeypatch.setattr(coop_module, "maybe_synthesize_coop_copy", fake_synth)
    client = _mock_client()

    post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)

    assert calls == [clip_id]
    comment = _group_card_text(client)
    assert "On-the-fly rooftop trade" in comment  # the compact card has no caption
    with Session(engine) as s:
        assert s.exec(select(CoopGroup)).one().title == "On-the-fly rooftop trade"


def test_group_post_template_fallback_when_synth_fails(db, tmp_path, monkeypatch):
    """Synth failure must not fail the post — template copy still ships."""
    from squadcam_backend import coop as coop_module

    engine, clip_id = db
    partner_id = _add_coop_partner(engine, clip_id, tmp_path)
    synth = MagicMock()  # no-op: leaves title null
    monkeypatch.setattr(coop_module, "maybe_synthesize_coop_copy", synth)
    client = _mock_client()

    posted = post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)

    assert set(posted) == {clip_id, partner_id}
    synth.assert_called_once_with(clip_id, settings=CONFIGURED)
    comment = _group_card_text(client)
    assert "WolfRunner" in comment  # the compact card has no caption
    assert "redfox13" in comment


def test_group_post_late_partner_posts_top_level(db, tmp_path):
    engine, clip_id = db
    partner_id = _add_coop_partner(engine, clip_id, tmp_path)
    # A was posted solo before B existed — B's Post should add B as another
    # top-level channel video (not threaded under A's message).
    with Session(engine) as s:
        s.add(Export(
            clip_id=clip_id, target="slack", status=ExportStatus.POSTED,
            channel="#kill-feed", channel_message_ts="1700000000.000100",
            posted_at=datetime(2026, 8, 22, tzinfo=UTC),
        ))
        s.commit()
    client = _mock_client()

    posted = post_clip_to_channel(partner_id, client=client, settings=CONFIGURED)

    assert set(posted) == {clip_id, partner_id}
    client.chat_postMessage.assert_not_called()
    assert client.files_upload_v2.call_count == 1  # only B's video
    kwargs = client.files_upload_v2.call_args.kwargs
    assert "thread_ts" not in kwargs
    assert kwargs["title"] == "redfox13's angle"
    assert "redfox13's angle" in kwargs["initial_comment"]

    with Session(engine) as s:
        b_export = s.exec(select(Export).where(Export.clip_id == partner_id)).one()
        assert b_export.status == ExportStatus.POSTED
        assert b_export.channel_message_ts == "1700000000.000100"


def test_dm_button_says_n_angles_when_group_exists(db, tmp_path):
    engine, clip_id = db
    _add_coop_partner(engine, clip_id, tmp_path)
    with Session(engine) as s:
        game = not_none(s.exec(select(Game)).first())
        game.slack_channel = "C0GAME0001"
        s.add(game)
        s.commit()
    client = _mock_client()

    dm_owner(clip_id, client=client, settings=CONFIGURED)

    button = next(
        b for b in client.chat_postMessage.call_args.kwargs["blocks"] if b["type"] == "actions"
    )["elements"][0]
    assert button["text"]["text"] == "Post 2 angles to the Battlefield 6 channel"


# --- refresh_dm_card (clip-reanalyze 1.3) --------------------------------------


def _add_dm_export(engine, clip_id: int, *, ts: str | None = "1700000000.000555") -> None:
    with Session(engine) as s:
        s.add(Export(clip_id=clip_id, target="slack", status=ExportStatus.DM_SENT, dm_message_ts=ts))
        s.commit()


def test_refresh_dm_card_updates_the_stored_dm_message_with_the_new_title(db):
    engine, clip_id = db
    _add_dm_export(engine, clip_id)
    with Session(engine) as s:
        clip = s.get(Clip, clip_id)
        assert clip is not None
        clip.title = "Fresh title"
        s.add(clip)
        s.commit()
    client = _mock_client()

    assert export_slack.refresh_dm_card(clip_id, client=client, settings=CONFIGURED) is True

    client.conversations_open.assert_called_once_with(users="U0DEVON")
    kwargs = client.chat_update.call_args.kwargs
    assert kwargs["channel"] == "D0DEVON"
    assert kwargs["ts"] == "1700000000.000555"
    assert "Fresh title" in str(kwargs["blocks"])
    assert "Fresh title" in kwargs["text"]
    client.chat_postMessage.assert_not_called()


def test_refresh_dm_card_reads_and_updates_under_one_lock(db, monkeypatch):
    # The modal handler and the worker both refresh around an edit request; held
    # from the read through chat.update, the later refresh always renders the
    # newer state, so a stale "working" card can't land after the "failed" one.
    engine, clip_id = db
    _add_dm_export(engine, clip_id)
    held: list[tuple[str, bool]] = []
    real_render = export_slack._render_dm_card

    def _render(*a, **k):
        held.append(("render", export_slack._card_refresh_lock.locked()))
        return real_render(*a, **k)

    monkeypatch.setattr(export_slack, "_render_dm_card", _render)
    client = _mock_client()
    client.chat_update.side_effect = lambda **k: held.append(
        ("update", export_slack._card_refresh_lock.locked())
    )

    assert export_slack.refresh_dm_card(clip_id, client=client, settings=CONFIGURED) is True

    assert held == [("render", True), ("update", True)]
    assert not export_slack._card_refresh_lock.locked()


def test_refresh_dm_card_renders_the_same_card_dm_owner_sent(db):
    _engine, clip_id = db
    client = _mock_client()
    dm_owner(clip_id, client=client, settings=CONFIGURED)
    sent = client.chat_postMessage.call_args.kwargs

    assert export_slack.refresh_dm_card(clip_id, client=client, settings=CONFIGURED) is True

    updated = client.chat_update.call_args.kwargs
    assert updated["blocks"] == sent["blocks"]
    assert updated["text"] == sent["text"]


def test_refresh_dm_card_without_an_export_row_makes_no_slack_call(db):
    _engine, clip_id = db
    client = _mock_client()

    assert export_slack.refresh_dm_card(clip_id, client=client, settings=CONFIGURED) is False

    client.conversations_open.assert_not_called()
    client.chat_update.assert_not_called()


def test_refresh_dm_card_without_a_dm_ts_makes_no_slack_call(db):
    engine, clip_id = db
    _add_dm_export(engine, clip_id, ts=None)
    client = _mock_client()

    assert export_slack.refresh_dm_card(clip_id, client=client, settings=CONFIGURED) is False

    client.chat_update.assert_not_called()


def test_refresh_dm_card_without_an_owner_slack_id_makes_no_slack_call(db):
    engine, clip_id = db
    _add_dm_export(engine, clip_id)
    with Session(engine) as s:
        owner = s.exec(select(User)).first()
        assert owner is not None
        owner.slack_user_id = None
        s.add(owner)
        s.commit()
    client = _mock_client()

    assert export_slack.refresh_dm_card(clip_id, client=client, settings=CONFIGURED) is False

    client.conversations_open.assert_not_called()
    client.chat_update.assert_not_called()


def test_refresh_dm_card_inert_when_slack_unconfigured(db):
    engine, clip_id = db
    _add_dm_export(engine, clip_id)
    client = _mock_client()

    assert export_slack.refresh_dm_card(clip_id, client=client, settings=UNCONFIGURED) is False

    client.chat_update.assert_not_called()


def test_refresh_dm_card_returns_false_and_logs_when_chat_update_raises(db, caplog):
    engine, clip_id = db
    _add_dm_export(engine, clip_id)
    client = _mock_client()
    client.chat_update.side_effect = RuntimeError("slack down")

    with caplog.at_level("ERROR", logger="squadcam.export.slack"):
        assert export_slack.refresh_dm_card(clip_id, client=client, settings=CONFIGURED) is False

    assert any(f"refresh_dm_card: clip {clip_id}" in r.getMessage() for r in caplog.records)


# --- clip-reanalyze: repost after an edit, edit guards (2.9/2.10) --------------

_POSTED_AT = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)
_EDITED_AT = datetime(2026, 9, 2, 12, 0, tzinfo=UTC)


def _mark_posted(engine, clip_id: int, *, posted_at=_POSTED_AT) -> None:
    with Session(engine) as s:
        s.add(Export(
            clip_id=clip_id, target="slack", status=ExportStatus.POSTED,
            channel="#kill-feed", channel_message_ts="1700000000.000001",
            slack_file_id="F0OLD", posted_at=posted_at,
        ))
        s.commit()


def _mark_edited(engine, clip_id: int, *, edited_at=_EDITED_AT) -> None:
    with Session(engine) as s:
        clip = s.get(Clip, clip_id)
        assert clip is not None
        clip.edited_at = edited_at
        s.add(clip)
        s.commit()


def _add_edit_request(engine, clip_id: int, status_name: str = "RUNNING", **kw) -> None:
    from squadcam_backend.models import ClipEditRequest, EditStatus

    with Session(engine) as s:
        clip = s.get(Clip, clip_id)
        assert clip is not None
        s.add(ClipEditRequest(
            clip_id=clip_id, original_filename=clip.original_filename, source="web",
            status=EditStatus[status_name], **kw,
        ))
        s.commit()


def test_an_edit_after_the_post_makes_the_clip_postable_again(db):
    engine, clip_id = db
    _mark_posted(engine, clip_id)
    _mark_edited(engine, clip_id)
    with Session(engine) as s:
        assert export_slack.is_posted(s, clip_id) is False
        assert export_slack.posted_clip_ids(s) == set()
        assert export_slack.stale_posted_clip_ids(s) == {clip_id}
    client = _mock_client()

    assert post_clip_to_channel(clip_id, client=client, settings=CONFIGURED) == [clip_id]

    client.files_upload_v2.assert_not_called()  # no rendition: the text card path
    client.chat_postMessage.assert_called_once()
    with Session(engine) as s:
        assert export_slack.is_posted(s, clip_id) is True
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
        assert export.channel_message_ts == "1700000000.000100"  # the new post's ts


def test_an_edit_before_the_post_leaves_the_clip_posted(db):
    engine, clip_id = db
    _mark_edited(engine, clip_id, edited_at=_POSTED_AT)
    _mark_posted(engine, clip_id, posted_at=_EDITED_AT)
    with Session(engine) as s:
        assert export_slack.is_posted(s, clip_id) is True
        assert export_slack.stale_posted_clip_ids(s) == set()


def test_dm_button_says_post_again_for_a_stale_post(db):
    engine, clip_id = db
    _mark_posted(engine, clip_id)
    _mark_edited(engine, clip_id)
    with Session(engine) as s:
        clip = s.get(Clip, clip_id)
        assert clip is not None
        view = _clip_view(clip, s)
    assert view["posted_stale"] is True
    assert export_slack._dm_button_text(view, 1, CONFIGURED) == "Post again to #kill-feed"


def test_a_stale_co_op_angle_reposts_only_that_angle(db, tmp_path):
    engine, clip_id = db
    partner_id = _add_coop_partner(engine, clip_id, tmp_path)
    _mark_posted(engine, clip_id)
    _mark_posted(engine, partner_id)
    _mark_edited(engine, clip_id)
    client = _mock_client()

    post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)

    assert client.files_upload_v2.call_count == 1  # D4: only the edited angle
    kwargs = client.files_upload_v2.call_args.kwargs
    assert kwargs["title"] == "WolfRunner's angle"
    assert "WolfRunner's angle" in kwargs["initial_comment"]


def test_a_groups_only_posted_angle_edited_still_takes_the_angle_path(db, tmp_path):
    # The edited angle was the only POSTED member: the group must not read as never
    # posted (a fresh lead post with the group copy); it takes the late-partner path.
    engine, clip_id = db
    partner_id = _add_coop_partner(engine, clip_id, tmp_path)
    _mark_posted(engine, clip_id)
    _mark_edited(engine, clip_id)
    client = _mock_client()

    posted = post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)

    assert set(posted) == {clip_id, partner_id}
    comments = [c.kwargs["initial_comment"] for c in client.files_upload_v2.call_args_list]
    assert all("'s angle" in c for c in comments)
    assert not any("Watch in Squadcam" in c for c in comments)  # no fresh lead post


def test_an_active_edit_request_makes_the_post_a_no_op(db):
    engine, clip_id = db
    _add_edit_request(engine, clip_id, "QUEUED")
    client = _mock_client()

    assert post_clip_to_channel(clip_id, client=client, settings=CONFIGURED) == []

    client.files_upload_v2.assert_not_called()
    client.chat_postMessage.assert_not_called()
    with Session(engine) as s:
        assert s.exec(select(Export)).first() is None


def test_a_failed_trim_awaiting_its_analysis_blocks_the_post(db):
    engine, clip_id = db
    _add_edit_request(engine, clip_id, "FAILED",
                      result={"trim_applied": True, "rendition_remade": True})
    client = _mock_client()
    assert post_clip_to_channel(clip_id, client=client, settings=CONFIGURED) == []
    client.chat_postMessage.assert_not_called()


def test_a_partners_post_waits_while_another_member_is_being_edited(db, tmp_path, monkeypatch):
    from squadcam_backend import coop as coop_module

    engine, clip_id = db
    partner_id = _add_coop_partner(engine, clip_id, tmp_path)
    _add_edit_request(engine, clip_id, "RUNNING")
    synth = MagicMock()
    monkeypatch.setattr(coop_module, "maybe_synthesize_coop_copy", synth)
    client = _mock_client()

    assert post_clip_to_channel(partner_id, client=client, settings=CONFIGURED) == []

    client.files_upload_v2.assert_not_called()
    synth.assert_not_called()


def test_handle_delete_action_says_the_clip_is_being_edited(db):
    engine, clip_id = db
    _add_edit_request(engine, clip_id, "RUNNING")
    client, respond = AsyncMock(), AsyncMock()
    body = _delete_body(clip_id, "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4")

    asyncio.run(_handle_delete_action(body=body, client=client, respond=respond, settings=CONFIGURED))

    respond.assert_awaited_once_with("Couldn't delete: clip is being edited.")
    client.chat_update.assert_not_called()


# --- clip-reanalyze Phase 4: the Slack instruction flow ------------------------

_FILENAME = "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"
# create_request refuses with 503 unless analysis is configured (dgx_configured).
EDIT_SETTINGS = CONFIGURED.model_copy(update={"detect_enabled": True, "dgx_base_url": "http://dgx.test"})


def _card_view(**edit) -> dict:
    view = {"clip_id": 42, "title": "Battlefield 6", "user": "WolfRunner", "game": "Battlefield 6",
            "caption": None, "verdict": None, "original_filename": "clip-42.mp4"}
    if edit:
        view["edit"] = {"id": 7, "clip_id": 42, "note": "", "error": None, "result": None, **edit}
    return view


def _actions(blocks: list[dict]) -> list[dict]:
    found = [b for b in blocks if b["type"] == "actions"]
    assert len(found) <= 1
    return found[0]["elements"] if found else []


def _contexts(blocks: list[dict]) -> str:
    return str([b for b in blocks if b["type"] == "context"])


def test_idle_card_keeps_post_and_delete_and_appends_the_instruct_button():
    elements = _actions(build_dm_card(_card_view(), "https://squadcam.test/clips/42", "#kill-feed"))

    assert [e["action_id"] for e in elements] == [
        POST_ACTION_ID, DELETE_ACTION_ID, export_slack.INSTRUCT_ACTION_ID,
    ]
    instruct = elements[2]
    assert instruct["text"]["text"] == "Reanalyze or trim"
    assert json.loads(instruct["value"]) == {"clip_id": 42, "original_filename": "clip-42.mp4"}


@pytest.mark.parametrize("status", ["queued", "running"])
def test_a_running_request_card_has_no_actions_and_shows_the_escaped_note(status):
    view = _card_view(status=status, note="the <ragdoll> & the fall")

    blocks = build_dm_card(view, "https://squadcam.test/clips/42", "#kill-feed")

    assert _actions(blocks) == []  # Post/Delete/Instruct would all 409 mid-run
    context = _contexts(blocks)
    assert "Working on your note: “the &lt;ragdoll&gt; &amp; the fall”" in context
    assert "<ragdoll>" not in str(blocks)


def test_a_running_card_shows_the_runners_current_stage():
    view = _card_view(status="running", note="the <ragdoll>", stage="sampling",
                      stage_label="Pulling 90 frames…")

    blocks = build_dm_card(view, "https://squadcam.test/clips/42", "#kill-feed")

    context = _contexts(blocks)
    assert "Pulling 90 frames… Your note: “the &lt;ragdoll&gt;”" in context
    assert _actions(blocks) == []


def test_a_running_trim_keeps_its_span_beside_a_later_stage():
    view = _card_view(status="running", note="", trim=_TRIM,
                      trim_span=clip_edit.trim_span_text(_TRIM),
                      stage="rebuilding", stage_label="Rebuilding the video…")

    blocks = build_dm_card(view, "https://squadcam.test/clips/42", "#kill-feed")

    assert "Trimming to 0:10.0–0:18.0 · Rebuilding the video…" in _contexts(blocks)


def test_a_running_empty_note_says_it_is_re_running_the_analysis():
    blocks = build_dm_card(_card_view(status="running", note=""), "https://x.test", "#kill-feed")

    assert "Re-running the analysis" in _contexts(blocks)
    assert _actions(blocks) == []


def test_a_done_request_card_says_updated_and_keeps_the_normal_actions():
    blocks = build_dm_card(_card_view(status="done", note="the ragdoll"), "https://x.test", "#kill-feed")

    assert ":white_check_mark: Updated from your note" in _contexts(blocks)
    assert [e["action_id"] for e in _actions(blocks)] == [
        POST_ACTION_ID, DELETE_ACTION_ID, export_slack.INSTRUCT_ACTION_ID,
    ]


def test_a_done_plain_re_run_does_not_claim_a_note():
    blocks = build_dm_card(_card_view(status="done", note=""), "https://x.test", "#kill-feed")

    assert ":white_check_mark: Re-ran the analysis" in _contexts(blocks)
    assert "your note" not in _contexts(blocks)


def test_a_failed_request_card_shows_the_error_and_a_try_again_button():
    view = _card_view(status="failed", note="x", error="The analyzer is busy. <Try> again.")

    blocks = build_dm_card(view, "https://x.test", "#kill-feed")

    assert ":warning: The analyzer is busy. &lt;Try&gt; again." in _contexts(blocks)
    elements = _actions(blocks)
    assert [e["action_id"] for e in elements] == [
        POST_ACTION_ID, DELETE_ACTION_ID, export_slack.INSTRUCT_ACTION_ID,
        export_slack.EDIT_RETRY_ACTION_ID,
    ]
    assert elements[3]["text"]["text"] == "Try again"
    assert json.loads(elements[3]["value"]) == {"clip_id": 42, "request_id": 7}


def test_a_failed_trim_awaiting_its_analysis_omits_post_but_offers_try_again():
    view = _card_view(status="failed", note="trim", error="boom",
                      result={"trim_applied": True, "rendition_remade": True})

    ids = [e["action_id"] for e in _actions(build_dm_card(view, "https://x.test", "#kill-feed"))]

    assert POST_ACTION_ID not in ids  # blocking_request refuses it until the Retry lands
    assert ids[-1] == export_slack.EDIT_RETRY_ACTION_ID


def test_a_steered_verdict_replaces_the_confidence_line():
    verdict = _extract_verdict({
        "title": "Ragdoll", "confidence": 0.2, "reason": "flies off the bridge", "caption": "",
        "auto_post": False, "steered": True, "note": "the ragdoll",
    })
    assert verdict is not None
    view = {**_card_view(), "verdict": verdict}

    rendered = str(build_dm_card(view, "https://x.test", "#kill-feed"))

    assert ":robot_face: Rewritten from your note" in rendered
    assert "confidence" not in rendered
    assert "flies off the bridge" in rendered


def test_an_unsteered_verdict_keeps_the_confidence_line():
    verdict = _extract_verdict({"title": "t", "confidence": 0.8, "reason": "", "caption": "",
                                "auto_post": True, "steered": False, "note": ""})
    assert verdict is not None
    rendered = str(build_dm_card({**_card_view(), "verdict": verdict}, "https://x.test", "#kill-feed"))
    assert "80% confidence" in rendered


def test_the_rendered_card_follows_the_clips_latest_request(db):
    engine, clip_id = db
    _add_edit_request(engine, clip_id, "RUNNING", note="the ragdoll")
    with Session(engine) as s:
        clip = s.get(Clip, clip_id)
        assert clip is not None
        blocks, _text = export_slack._render_dm_card(s, clip, CONFIGURED)

    assert _actions(blocks) == []
    assert "Working on your note: “the ragdoll”" in _contexts(blocks)


def test_build_instruct_modal_carries_the_clip_and_a_500_char_note_input():
    modal = export_slack.build_instruct_modal(42, "clip-42.mp4")

    assert modal["type"] == "modal"
    assert modal["callback_id"] == export_slack.INSTRUCT_SUBMIT_CALLBACK_ID == "kf_instruct_submit"
    assert modal["title"]["text"] == "Reanalyze or trim"
    assert modal["submit"]["text"] == "Send"
    assert json.loads(modal["private_metadata"]) == {"clip_id": 42, "original_filename": "clip-42.mp4"}
    (block,) = modal["blocks"]
    assert block["type"] == "input"
    assert block["block_id"] == "note"
    assert block["optional"] is True
    element = block["element"]
    assert element["type"] == "plain_text_input"
    assert element["action_id"] == "note_input"
    assert element["multiline"] is True
    assert element["max_length"] == clip_edit.NOTE_MAX_CHARS == 500
    assert "the ragdoll at 0:37 is the whole point" in element["placeholder"]["text"]


def _instruct_click(clip_id: int = 42, filename: str = "clip-42.mp4") -> dict:
    return {
        "trigger_id": "T0TRIGGER",
        "actions": [{"value": json.dumps({"clip_id": clip_id, "original_filename": filename})}],
        "user": {"id": "U0DEVON"},
    }


def test_the_instruct_button_opens_the_modal_on_the_trigger_id():
    client, respond = AsyncMock(), AsyncMock()

    asyncio.run(export_slack._handle_instruct_open(body=_instruct_click(), client=client, respond=respond))

    client.views_open.assert_awaited_once_with(
        trigger_id="T0TRIGGER", view=export_slack.build_instruct_modal(42, "clip-42.mp4"),
    )
    respond.assert_not_called()


def test_a_views_open_failure_responds_and_never_raises():
    client, respond = AsyncMock(), AsyncMock()
    client.views_open.side_effect = Exception("expired_trigger_id")

    asyncio.run(export_slack._handle_instruct_open(body=_instruct_click(), client=client, respond=respond))

    respond.assert_awaited_once_with("Couldn't open the box — try again.")


def _submission(clip_id: int, *, note: str | None = "the ragdoll at 0:37", user_id: str | None = "U0DEVON",
                filename: str = _FILENAME) -> tuple[dict, dict]:
    view = {
        "callback_id": "kf_instruct_submit",
        "private_metadata": json.dumps({"clip_id": clip_id, "original_filename": filename}),
        "state": {"values": {"note": {"note_input": {"type": "plain_text_input", "value": note}}}},
    }
    return {"user": {"id": user_id}, "view": view}, view


def _requests(engine) -> list:
    from squadcam_backend.models import ClipEditRequest

    with Session(engine) as s:
        return list(s.exec(select(ClipEditRequest)).all())


def _submit(body: dict, view: dict, settings: Settings = EDIT_SETTINGS) -> AsyncMock:
    ack = AsyncMock()
    asyncio.run(export_slack._handle_instruct_submit(
        ack=ack, body=body, view=view, client=AsyncMock(), settings=settings,
    ))
    return ack


def test_the_owners_submission_queues_exactly_one_slack_request(db, monkeypatch):
    engine, clip_id = db
    refresh = MagicMock(return_value=True)
    monkeypatch.setattr(export_slack, "refresh_dm_card", refresh)

    ack = _submit(*_submission(clip_id))

    ack.assert_awaited_once_with()
    (req,) = _requests(engine)
    with Session(engine) as s:
        owner = s.exec(select(User)).one()
    assert (req.note, req.source, req.requested_by_user_id) == ("the ragdoll at 0:37", "slack", owner.id)
    refresh.assert_called_once_with(clip_id, settings=EDIT_SETTINGS)


def test_an_empty_optional_note_submits_as_a_plain_re_run(db, monkeypatch):
    engine, clip_id = db
    monkeypatch.setattr(export_slack, "refresh_dm_card", MagicMock(return_value=True))

    ack = _submit(*_submission(clip_id, note=None))  # Slack sends value: None

    ack.assert_awaited_once_with()
    (req,) = _requests(engine)
    assert req.note == ""


def _assert_refused(ack: AsyncMock, message: str) -> None:
    ack.assert_awaited_once_with(response_action="errors", errors={"note": message})


def test_a_non_owner_submission_is_refused_without_a_row(db, monkeypatch):
    engine, clip_id = db
    with Session(engine) as s:
        s.add(User(gamertag="Atlas", real_name="Atlas", tz="UTC", resilio_folder="Atlas",
                   login="c@github", slack_user_id="U0ATLAS"))
        s.commit()
    refresh = MagicMock()
    monkeypatch.setattr(export_slack, "refresh_dm_card", refresh)

    _assert_refused(_submit(*_submission(clip_id, user_id="U0ATLAS")), "Only the clip's owner can do this.")
    assert _requests(engine) == []
    refresh.assert_not_called()


def test_an_unmapped_slack_user_is_refused_as_a_non_owner(db):
    engine, clip_id = db
    _assert_refused(_submit(*_submission(clip_id, user_id="U0NOBODY")), "Only the clip's owner can do this.")
    assert _requests(engine) == []


@pytest.mark.parametrize("user_id", [None, ""])
def test_a_null_slack_user_is_refused_without_a_row(db, user_id):
    engine, clip_id = db
    _assert_refused(_submit(*_submission(clip_id, user_id=user_id)), "Couldn't verify who you are.")
    assert _requests(engine) == []


def test_a_submission_while_a_request_is_active_is_refused(db):
    engine, clip_id = db
    _add_edit_request(engine, clip_id, "QUEUED")

    _assert_refused(_submit(*_submission(clip_id)), clip_edit.EditActive.detail)
    assert len(_requests(engine)) == 1


def test_a_submission_for_a_changed_clip_is_refused(db):
    engine, clip_id = db
    _assert_refused(_submit(*_submission(clip_id, filename="other.mp4")), clip_edit.EditFilenameMismatch.detail)
    assert _requests(engine) == []


def test_a_submission_when_analysis_is_not_set_up_shows_the_503_copy(db):
    engine, clip_id = db
    _assert_refused(_submit(*_submission(clip_id), settings=CONFIGURED), clip_edit.EditUnavailable.detail)
    assert _requests(engine) == []


@pytest.mark.parametrize("mangle", [
    lambda body, view: view.pop("private_metadata"),
    lambda body, view: view.update(private_metadata="{not json"),
    lambda body, view: body.pop("user"),
    lambda body, view: view["state"]["values"].pop("note"),
])
def test_a_malformed_submission_is_refused_and_never_raises(db, mangle):
    engine, clip_id = db
    body, view = _submission(clip_id)
    mangle(body, view)

    _assert_refused(_submit(body, view), "Something went wrong — try again.")
    assert _requests(engine) == []


def _retry_click(clip_id: int, request_id: int, *, user_id: str | None = "U0DEVON") -> dict:
    return {
        "actions": [{"value": json.dumps({"clip_id": clip_id, "request_id": request_id})}],
        "user": {"id": user_id},
    }


def _failed_request_id(engine, clip_id: int) -> int:
    _add_edit_request(engine, clip_id, "FAILED", error="The analyzer is busy.", attempts=1,
                      result={"dgx_error": "dgx_no_vision"})
    (req,) = _requests(engine)
    assert req.id is not None
    return req.id


def _retry(body: dict, settings: Settings = EDIT_SETTINGS) -> AsyncMock:
    respond = AsyncMock()
    asyncio.run(export_slack._handle_edit_retry(body=body, respond=respond, settings=settings))
    return respond


def test_the_owners_try_again_requeues_the_request_and_refreshes_the_card(db, monkeypatch):
    engine, clip_id = db
    request_id = _failed_request_id(engine, clip_id)
    refresh = MagicMock(return_value=True)
    monkeypatch.setattr(export_slack, "refresh_dm_card", refresh)

    respond = _retry(_retry_click(clip_id, request_id))

    respond.assert_not_called()
    (req,) = _requests(engine)
    assert req.status.name == "QUEUED"
    assert req.result == {"dgx_error": "dgx_no_vision"}  # kept for prior_error
    refresh.assert_called_once_with(clip_id, settings=EDIT_SETTINGS)


def test_a_non_owners_try_again_is_refused(db, monkeypatch):
    engine, clip_id = db
    request_id = _failed_request_id(engine, clip_id)
    refresh = MagicMock()
    monkeypatch.setattr(export_slack, "refresh_dm_card", refresh)

    respond = _retry(_retry_click(clip_id, request_id, user_id="U0NOBODY"))

    respond.assert_awaited_once_with("Only the clip's owner can do this.")
    assert _requests(engine)[0].status.name == "FAILED"
    refresh.assert_not_called()


def test_a_null_user_try_again_is_refused(db):
    engine, clip_id = db
    request_id = _failed_request_id(engine, clip_id)

    respond = _retry(_retry_click(clip_id, request_id, user_id=None))

    respond.assert_awaited_once_with("Couldn't verify who you are.")
    assert _requests(engine)[0].status.name == "FAILED"


def test_a_try_again_on_a_request_that_is_not_failed_responds_with_the_detail(db):
    engine, clip_id = db
    _add_edit_request(engine, clip_id, "DONE")
    (req,) = _requests(engine)

    respond = _retry(_retry_click(clip_id, req.id))

    respond.assert_awaited_once_with(clip_edit.EditBadState.detail)


def test_a_malformed_try_again_responds_and_never_raises(db):
    respond = _retry({"actions": [{"value": "{nope"}], "user": {"id": "U0DEVON"}})
    respond.assert_awaited_once_with("Something went wrong — try again.")


def test_refresh_after_a_done_reanalysis_renders_the_new_copy(db):
    # Acceptance 1 (mocked client): the owner's note lands, and the DM card updates
    # in place with the new title/caption and the steered-verdict line.
    engine, clip_id = db
    _add_dm_export(engine, clip_id)
    _add_edit_request(engine, clip_id, "DONE", note="the ragdoll at 0:37 is the whole point",
                      result={"reanalyzed": True, "provider": "dgx"})
    with Session(engine) as s:
        clip = s.get(Clip, clip_id)
        assert clip is not None
        clip.title = "Ragdoll off the bridge"
        clip.caption = "He flew."
        clip.detection_json = {
            "title": "Ragdoll off the bridge", "caption": "He flew.", "confidence": 0.3,
            "reason": "the ragdoll", "auto_post": False, "trigger": "reanalyze", "steered": True,
            "note": "the ragdoll at 0:37 is the whole point", "request_id": 1,
        }
        s.add(clip)
        s.commit()
    client = _mock_client()

    assert export_slack.refresh_dm_card(clip_id, client=client, settings=CONFIGURED) is True

    kwargs = client.chat_update.call_args.kwargs
    rendered = str(kwargs["blocks"])
    assert "Ragdoll off the bridge" in rendered
    assert "He flew." in rendered
    assert "Rewritten from your note" in rendered
    assert "Updated from your note" in rendered
    assert len(_actions(kwargs["blocks"])) == 3


# --- trim (clip-reanalyze 5.8/5.9): result lines and the DM repost -----------------

_TRIM = {"start_s": 10.0, "end_s": 18.0, "snapped_start_s": 10.0, "source_duration_s": 45.0}


def test_a_running_trim_shows_the_span_it_is_cutting():
    blocks = build_dm_card(_card_view(status="running", note="trim to 10–18", trim=_TRIM,
                                      trim_span=clip_edit.trim_span_text(_TRIM)),
                           "https://squadcam.test/clips/42", "#kill-feed")
    assert "Trimming to 0:10.0–0:18.0…" in _contexts(blocks)
    assert "trim to 10–18" in _contexts(blocks)
    assert _actions(blocks) == []


def test_a_done_trim_shows_the_exact_result_line_with_the_note():
    blocks = build_dm_card(
        _card_view(status="done", note="trim to 10–18", trim=_TRIM,
                   trim_result=clip_edit.trim_result_text(_TRIM),
                   result={"trim_applied": True, "reanalyzed": True}),
        "https://squadcam.test/clips/42", "#kill-feed",
    )
    assert "Trimmed to 0:10.0–0:18.0 (8.0s of 45.0s)" in _contexts(blocks)
    assert "trim to 10–18" in _contexts(blocks)


def test_the_modal_offers_a_trim_and_says_it_is_permanent():
    (block,) = export_slack.build_instruct_modal(42, "clip-42.mp4")["blocks"]
    assert "“keep 10–18s”" in block["element"]["placeholder"]["text"]
    assert block["hint"]["text"] == "Trims permanently cut the original on the capture PC."


def _edit_request_id(engine, clip_id: int) -> int:
    from squadcam_backend.models import ClipEditRequest

    _add_edit_request(engine, clip_id, "RUNNING", note="trim to 10–18",
                      intent={"trim": _TRIM, "analysis_note": ""})
    with Session(engine) as s:
        req = s.exec(select(ClipEditRequest)).one()
        assert req.id is not None
        return req.id


def _repost_setup(db, tmp_path, *, posted: bool = False):
    engine, clip_id = db
    rendition = tmp_path / "clip.mp4"
    rendition.write_bytes(b"trimmed mp4")
    _set_rendition(engine, clip_id, rendition)
    with Session(engine) as s:
        s.add(Export(
            clip_id=clip_id, target="slack", dm_message_ts="1700000000.000555",
            slack_file_id="F0CHANNEL" if posted else "F0DM",
            status=ExportStatus.POSTED if posted else ExportStatus.DM_SENT,
        ))
        s.commit()
    return engine, clip_id, _edit_request_id(engine, clip_id)


def test_repost_after_trim_posts_a_new_top_level_video_and_card(db, tmp_path, monkeypatch):
    engine, clip_id, rid = _repost_setup(db, tmp_path)
    client = _mock_client()
    client.files_upload_v2.return_value = _FakeUploadResponse({"files": [{"id": "F0NEW"}]})
    client.chat_postMessage.return_value = {"ts": "1700000000.000999"}
    order: list[str] = []
    client.files_upload_v2.side_effect = lambda **k: order.append("upload") or client.files_upload_v2.return_value
    client.chat_postMessage.side_effect = lambda **k: order.append("card") or client.chat_postMessage.return_value
    monkeypatch.setattr(export_slack.time, "sleep", lambda s: order.append(f"sleep {s}"))
    settings = CONFIGURED.model_copy(update={"slack_upload_settle_s": 3.0})

    marker = export_slack.repost_dm_after_trim(clip_id, request_id=rid, client=client, settings=settings)

    assert marker == {"card_ts": "1700000000.000999", "file_id": "F0NEW"}
    upload = client.files_upload_v2.call_args.kwargs
    assert upload["channel"] == "D0DEVON" and "thread_ts" not in upload
    assert order == ["upload", "sleep 3.0", "card"]  # the video lands above the card
    retire = client.chat_update.call_args.kwargs
    assert retire["ts"] == "1700000000.000555"  # the OLD card
    assert "Trimmed, new version below" in str(retire["blocks"])
    assert _actions(retire["blocks"]) == []
    client.files_delete.assert_not_called()
    from squadcam_backend.models import ClipEditRequest

    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
        assert export.dm_message_ts == "1700000000.000999"
        assert export.slack_file_id == "F0NEW"
        req = s.get(ClipEditRequest, rid)
        assert req is not None and req.result == {"dm_reposted": marker}


def test_repost_after_trim_keeps_a_posted_rows_channel_file_id(db, tmp_path):
    engine, clip_id, rid = _repost_setup(db, tmp_path, posted=True)
    client = _mock_client()

    assert export_slack.repost_dm_after_trim(clip_id, request_id=rid, client=client,
                                             settings=CONFIGURED) is not None

    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
        assert export.slack_file_id == "F0CHANNEL"  # a delete must never reach the channel video
        assert export.dm_message_ts == "1700000000.000100"
    client.files_delete.assert_not_called()


def test_repost_after_trim_skips_without_a_dm_card(db):
    engine, clip_id = db
    rid = _edit_request_id(engine, clip_id)
    client = _mock_client()
    assert export_slack.repost_dm_after_trim(clip_id, request_id=rid, client=client,
                                             settings=CONFIGURED) is None
    client.files_upload_v2.assert_not_called()
    client.chat_postMessage.assert_not_called()


def test_repost_after_trim_never_raises(db, tmp_path):
    _engine, clip_id, rid = _repost_setup(db, tmp_path)
    client = _mock_client()
    client.conversations_open.side_effect = RuntimeError("slack down")
    assert export_slack.repost_dm_after_trim(clip_id, request_id=rid, client=client,
                                             settings=CONFIGURED) is None


def test_repost_after_trim_posts_no_card_when_the_video_upload_fails(db, tmp_path):
    # A card alone would retire the old one with no trimmed video to show, and its
    # marker would stop a Retry from ever uploading it.
    engine, clip_id, rid = _repost_setup(db, tmp_path)
    client = _mock_client()
    client.files_upload_v2.side_effect = RuntimeError("upload failed")

    assert export_slack.repost_dm_after_trim(clip_id, request_id=rid, client=client,
                                             settings=CONFIGURED) is None

    client.chat_postMessage.assert_not_called()
    client.chat_update.assert_not_called()  # the old card stays live
    from squadcam_backend.models import ClipEditRequest

    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
        assert export.dm_message_ts == "1700000000.000555"
        req = s.get(ClipEditRequest, rid)
        assert req is not None and "dm_reposted" not in (req.result or {})


# --- Upload/repost failure detail (errors.describe) ---------------------------


def _slack_api_error(error: str):
    from slack_sdk.errors import SlackApiError
    from slack_sdk.web import SlackResponse

    resp = SlackResponse(
        client=None, http_verb="POST", api_url="https://slack.com/api/files.completeUploadExternal",
        req_args={}, data={"ok": False, "error": error}, headers={}, status_code=200,
    )
    return SlackApiError("The request to the Slack API failed.", resp)


def test_dm_owner_keeps_the_slack_upload_error_on_the_export_row(db, tmp_path):
    engine, clip_id = db
    rendition = tmp_path / "clip.mp4"
    rendition.write_bytes(b"fake mp4 bytes")
    _set_rendition(engine, clip_id, rendition)
    client = _mock_client()
    client.files_upload_v2.side_effect = _slack_api_error("not_in_channel")

    dm_owner(clip_id, client=client, settings=CONFIGURED)

    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
    assert export.slack_file_id is None
    detail = not_none(export.error_detail)
    assert detail["type"] == "SlackApiError" and detail["code"] == "not_in_channel"


def test_dm_owner_leaves_no_error_detail_when_the_video_goes(db, tmp_path):
    engine, clip_id = db
    rendition = tmp_path / "clip.mp4"
    rendition.write_bytes(b"fake mp4 bytes")
    _set_rendition(engine, clip_id, rendition)
    dm_owner(clip_id, client=_mock_client(), settings=CONFIGURED)
    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
    assert export.error_detail is None


def test_a_channel_post_keeps_its_upload_error_and_a_video_clears_it(db, tmp_path):
    engine, clip_id = db
    rendition = tmp_path / "clip.mp4"
    rendition.write_bytes(b"fake mp4 bytes")
    _set_rendition(engine, clip_id, rendition)
    client = _mock_client()
    client.files_upload_v2.side_effect = _slack_api_error("file_upload_size_exceeded")

    post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)

    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
        assert not_none(export.error_detail)["code"] == "file_upload_size_exceeded"
        # The same row, re-marked by a later post whose video went.
        export_slack._mark_export_posted(
            s, clip_id, channel="C1", channel_message_ts="1.0", slack_file_id="F1",
        )
        s.commit()
        assert s.exec(select(Export).where(Export.clip_id == clip_id)).one().error_detail is None


def test_a_failed_repost_keeps_slacks_error_on_the_request(db, tmp_path):
    engine, clip_id, rid = _repost_setup(db, tmp_path)
    client = _mock_client()
    client.files_upload_v2.side_effect = _slack_api_error("invalid_auth")

    assert export_slack.repost_dm_after_trim(clip_id, request_id=rid, client=client,
                                             settings=CONFIGURED) is None

    from squadcam_backend.models import ClipEditRequest

    with Session(engine) as s:
        req = not_none(s.get(ClipEditRequest, rid))
    detail = not_none(req.result)["dm_repost_error_detail"]
    assert detail["type"] == "SlackApiError" and detail["code"] == "invalid_auth"


def test_a_repost_that_lands_drops_an_earlier_failure(db, tmp_path):
    engine, clip_id, rid = _repost_setup(db, tmp_path)
    failing = _mock_client()
    failing.conversations_open.side_effect = _slack_api_error("ratelimited")
    export_slack.repost_dm_after_trim(clip_id, request_id=rid, client=failing, settings=CONFIGURED)

    from squadcam_backend.models import ClipEditRequest

    with Session(engine) as s:
        assert "dm_repost_error_detail" in not_none(not_none(s.get(ClipEditRequest, rid)).result)
    client = _mock_client()
    client.files_upload_v2.return_value = _FakeUploadResponse({"files": [{"id": "F0NEW"}]})
    marker = export_slack.repost_dm_after_trim(clip_id, request_id=rid, client=client,
                                               settings=CONFIGURED)
    with Session(engine) as s:
        assert not_none(s.get(ClipEditRequest, rid)).result == {"dm_reposted": marker}


# --- Undo trim ------------------------------------------------------------------


def test_the_card_offers_undo_trim_only_when_the_latest_request_says_so():
    done = _card_view(status="done", undo_available=True, trim_result="Trimmed to 0:10.0–0:18.0 (8.0s of 45.0s)")
    elements = _actions(build_dm_card(done, "https://x.test", "#kill-feed"))
    undo = elements[-1]
    assert undo["action_id"] == export_slack.UNDO_TRIM_ACTION_ID == "kf_undo_trim"
    assert undo["text"]["text"] == "Undo trim"
    assert json.loads(undo["value"]) == {"clip_id": 42, "original_filename": "clip-42.mp4"}
    # Post/Delete/instruct keep their indices.
    assert [e["action_id"] for e in elements[:3]] == [
        POST_ACTION_ID, DELETE_ACTION_ID, export_slack.INSTRUCT_ACTION_ID,
    ]
    plain = _card_view(status="done", undo_available=False)
    assert export_slack.UNDO_TRIM_ACTION_ID not in str(build_dm_card(plain, "https://x.test", "#kf"))
    running = _card_view(status="running", kind="undo_trim", stage_label="Restoring the original…")
    assert _actions(build_dm_card(running, "https://x.test", "#kf")) == []


def test_the_card_shows_an_undo_running_and_its_result_line():
    queued = _card_view(status="queued", kind="undo_trim")
    assert ":hourglass_flowing_sand: Undoing the trim…" in _contexts(build_dm_card(queued, "https://x", "#kf"))
    running = _card_view(status="running", kind="undo_trim", stage_label="Restoring the original…")
    assert "Restoring the original…" in _contexts(build_dm_card(running, "https://x", "#kf"))
    done = _card_view(status="done", kind="undo_trim", trim_result="Trim undone. Back to 45.0s")
    line = _contexts(build_dm_card(done, "https://x", "#kf"))
    assert ":white_check_mark: Trim undone. Back to 45.0s" in line
    assert "Your note" not in line  # an Undo has no note of its own


def _undo_click(clip_id: int, *, user_id: str | None = "U0DEVON", filename=_FILENAME) -> dict:
    return {
        "actions": [{"value": json.dumps({"clip_id": clip_id, "original_filename": filename})}],
        "user": {"id": user_id},
    }


def _undoable(engine, clip_id: int, tmp_path) -> Settings:
    """A DONE trim with a live backup, and settings whose media root holds it."""
    settings = EDIT_SETTINGS.model_copy(update={"media_root": tmp_path / "media"})
    _add_edit_request(engine, clip_id, "DONE", note="trim to 10–18",
                      intent={"trim": _TRIM, "analysis_note": ""},
                      result={"trim_applied": True, "reanalyzed": True, "duration_after": 8.0})
    (req,) = _requests(engine)
    backup = settings.trim_originals_dir / f"{clip_id}-{req.id}.mp4"
    backup.parent.mkdir(parents=True)
    backup.write_bytes(b"original")
    return settings


def _undo_trim(body: dict, settings: Settings) -> AsyncMock:
    respond = AsyncMock()
    asyncio.run(export_slack._handle_undo_trim(body=body, respond=respond, settings=settings))
    return respond


def test_the_owners_undo_trim_queues_an_undo_and_refreshes_the_card(db, tmp_path, monkeypatch):
    engine, clip_id = db
    settings = _undoable(engine, clip_id, tmp_path)
    refresh = MagicMock(return_value=True)
    monkeypatch.setattr(export_slack, "refresh_dm_card", refresh)

    respond = _undo_trim(_undo_click(clip_id), settings)

    respond.assert_not_called()
    undo = _requests(engine)[-1]
    assert undo.kind == "undo_trim" and undo.status.name == "QUEUED" and undo.source == "slack"
    refresh.assert_called_once_with(clip_id, settings=settings)


@pytest.mark.parametrize(
    ("user_id", "message"),
    [("U0NOBODY", "Only the clip's owner can do this."), (None, "Couldn't verify who you are."),
     ("", "Couldn't verify who you are.")],
)
def test_undo_trim_by_anyone_but_the_owner_is_refused(db, tmp_path, monkeypatch, user_id, message):
    engine, clip_id = db
    settings = _undoable(engine, clip_id, tmp_path)
    refresh = MagicMock()
    monkeypatch.setattr(export_slack, "refresh_dm_card", refresh)

    respond = _undo_trim(_undo_click(clip_id, user_id=user_id), settings)

    respond.assert_awaited_once_with(message)
    assert len(_requests(engine)) == 1  # nothing queued
    refresh.assert_not_called()


def test_undo_trim_with_nothing_to_undo_or_a_stale_card_responds_with_the_detail(db, tmp_path):
    engine, clip_id = db
    respond = _undo_trim(_undo_click(clip_id), EDIT_SETTINGS)
    respond.assert_awaited_once_with("There's no trim to undo.")
    settings = _undoable(engine, clip_id, tmp_path)
    respond = _undo_trim(_undo_click(clip_id, filename="other.mp4"), settings)
    respond.assert_awaited_once_with("clip changed, refresh")
    assert len(_requests(engine)) == 1


def test_a_malformed_undo_trim_responds_and_never_raises(db):
    respond = _undo_trim({"actions": [{"value": "{nope"}], "user": {"id": "U0DEVON"}}, EDIT_SETTINGS)
    respond.assert_awaited_once_with("Something went wrong — try again.")


def test_the_undo_repost_retires_the_old_card_as_undone(db, tmp_path):
    _engine, clip_id, rid = _repost_setup(db, tmp_path)
    client = _mock_client()
    client.files_upload_v2.return_value = _FakeUploadResponse({"files": [{"id": "F0NEW"}]})
    client.chat_postMessage.return_value = {"ts": "1700000000.000999"}
    settings = CONFIGURED.model_copy(update={"slack_upload_settle_s": 0.0})

    marker = export_slack.repost_dm_after_trim(
        clip_id, request_id=rid, client=client, settings=settings,
        retired_text=export_slack.UNDO_RETIRED,
    )

    assert marker == {"card_ts": "1700000000.000999", "file_id": "F0NEW"}
    retire = client.chat_update.call_args.kwargs
    assert retire["ts"] == "1700000000.000555"
    assert retire["text"] == "Trim undone, original below."
    assert _actions(retire["blocks"]) == []


# --- auto editor: the card's cut, proposal and buttons ----------------------------

_AUTO_IDS = (export_slack.AUTO_UNDO_ACTION_ID, export_slack.AUTO_APPLY_ACTION_ID,
             export_slack.AUTO_KEEP_ACTION_ID)


def _auto_edit_json(*, live=True, decision="pending", story="bail-out into the RPG triple kill"):
    edit: dict = {"version": 1, "mode": "auto" if live else None, "keep_start": 11.0,
                  "keep_end": 45.0, "head_cut_s": 11.0, "tail_cut_s": 0.0,
                  "reasons": ["previous_life", "deploy_screen"],
                  "copy_path": "/media/edited/42.mp4" if live else None,
                  "copy_duration_s": 34.0 if live else None}
    if decision is not None:
        edit["proposal"] = {"keep_start": 35.0, "keep_end": 45.0, "story": story,
                            "story_type": "clutch", "decision": decision}
    return edit


def _auto_view(**kw) -> dict:
    from squadcam_backend.auto_edit import edit_view

    edit = _auto_edit_json(**kw)
    clip = Clip(id=42, owner_user_id=1, original_filename="clip-42.mp4", original_path="/x",
                duration_s=45.0, edit_json=edit,
                web_rendition_path=edit["copy_path"] or "/media/renditions/42.mp4")
    return edit_view(clip) or {}


def _auto_card(auto: dict, **edit) -> list[dict]:
    view = _card_view(**edit)
    view["auto_edit"] = auto
    return build_dm_card(view, "https://squadcam.test/clips/42", "#kill-feed")


def test_the_card_shows_the_cut_and_the_proposal_in_copy_time_with_three_buttons():
    blocks = _auto_card(_auto_view())

    assert ":scissors: Trimmed 0:00–0:11: previous life, deploy screen" in _contexts(blocks)
    # The proposal (source 35–45 s) shows on the copy's clock, 11 s earlier.
    (proposal,) = [b for b in blocks if b["type"] == "section" and "Trim to" in b["text"]["text"]]
    assert proposal["text"]["text"] == "Trim to 0:24–0:34? story: bail-out into the RPG triple kill"
    assert "accessory" not in proposal
    ids = [e["action_id"] for e in _actions(blocks)]  # one actions block (the helper asserts it)
    assert ids[:3] == [POST_ACTION_ID, DELETE_ACTION_ID, export_slack.INSTRUCT_ACTION_ID]
    assert all(i in ids for i in _AUTO_IDS)
    by_id = {e["action_id"]: e for e in _actions(blocks)}
    assert by_id[export_slack.AUTO_UNDO_ACTION_ID]["text"]["text"] == "Undo trim"
    assert by_id[export_slack.AUTO_APPLY_ACTION_ID]["text"]["text"] == "Trim"
    assert by_id[export_slack.AUTO_KEEP_ACTION_ID]["text"]["text"] == "Keep whole"
    assert json.loads(by_id[export_slack.AUTO_APPLY_ACTION_ID]["value"]) == {
        "clip_id": 42, "original_filename": "clip-42.mp4"}


def test_without_a_copy_the_proposal_shows_in_source_time_and_undo_is_not_offered():
    blocks = _auto_card(_auto_view(live=False))

    assert "Trimmed" not in _contexts(blocks)
    assert "Trim to 0:35–0:45?" in str(blocks)
    ids = [e["action_id"] for e in _actions(blocks)]
    assert export_slack.AUTO_UNDO_ACTION_ID not in ids
    assert export_slack.AUTO_APPLY_ACTION_ID in ids and export_slack.AUTO_KEEP_ACTION_ID in ids


@pytest.mark.parametrize("decision", ["accepted", "rejected", None])
def test_a_decided_or_absent_proposal_offers_no_trim_or_keep_whole(decision):
    blocks = _auto_card(_auto_view(decision=decision))

    assert "Trim to" not in str(blocks)
    ids = [e["action_id"] for e in _actions(blocks)]
    assert export_slack.AUTO_APPLY_ACTION_ID not in ids
    assert export_slack.AUTO_KEEP_ACTION_ID not in ids
    assert export_slack.AUTO_UNDO_ACTION_ID in ids


def test_the_story_is_escaped_and_bounded():
    blocks = _auto_card(_auto_view(story="<b> & " + "x" * 400))

    (proposal,) = [b for b in blocks if b["type"] == "section" and "Trim to" in b["text"]["text"]]
    text = proposal["text"]["text"]
    assert "&lt;b&gt; &amp; " in text and "<b>" not in text
    assert text.count("x") == 200 - len("<b> & ")


@pytest.mark.parametrize("status", ["queued", "running"])
def test_a_queued_or_running_request_hides_the_auto_edit_lines_and_buttons(status):
    blocks = _auto_card(_auto_view(), status=status, kind="auto_edit",
                        stage_label="Applying the trim…")

    assert _actions(blocks) == []
    assert "Trim to" not in str(blocks)
    assert ":hourglass_flowing_sand: Applying the trim…" in _contexts(blocks)


def test_the_status_lines_of_the_auto_edit_kinds():
    def line(**edit) -> str:
        return _contexts(build_dm_card(_card_view(**edit), "https://x", "#kf"))

    assert "Restoring the untrimmed clip…" in line(status="queued", kind="undo_auto_edit")
    done = line(status="done", kind="auto_edit",
                trim_result="Trimmed to 0:35.0–0:45.0 (10.0s of 45.0s)")
    assert ":white_check_mark: Trimmed to 0:35.0–0:45.0 (10.0s of 45.0s)" in done
    assert "Re-ran the analysis" not in done and "Your note" not in done
    failed = line(status="failed", kind="auto_edit", error="Couldn't apply the trim. Try again.")
    assert ":warning: Couldn't apply the trim. Try again." in failed


def _set_edit(engine, clip_id: int, edit: dict, *, live: bool) -> None:
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.edit_json = edit
        clip.duration_s = 45.0
        clip.web_rendition_path = edit["copy_path"] if live else "/media/renditions/1.mp4"
        s.add(clip)
        s.commit()


def test_the_rendered_card_carries_the_clips_auto_edit(db):
    engine, clip_id = db
    _set_edit(engine, clip_id, _auto_edit_json(), live=True)
    with Session(engine) as s:
        blocks, _text = export_slack._render_dm_card(s, not_none(s.get(Clip, clip_id)), CONFIGURED)

    assert "Trimmed 0:00–0:11" in _contexts(blocks)
    assert "Trim to 0:24–0:34?" in str(blocks)


def _auto_click(engine, clip_id: int, action: str, settings: Settings = EDIT_SETTINGS,
                **kw) -> AsyncMock:
    respond = AsyncMock()
    asyncio.run(export_slack._handle_auto_edit(
        action=action, body=_undo_click(clip_id, **kw), respond=respond, settings=settings,
    ))
    return respond


def test_the_owners_trim_queues_an_auto_edit(db, monkeypatch):
    engine, clip_id = db
    _set_edit(engine, clip_id, _auto_edit_json(), live=True)
    refresh = MagicMock(return_value=True)
    monkeypatch.setattr(export_slack, "refresh_dm_card", refresh)

    respond = _auto_click(engine, clip_id, "apply")

    respond.assert_not_called()
    (req,) = _requests(engine)
    assert (req.kind, req.status.name, req.source) == ("auto_edit", "QUEUED", "slack")
    assert req.intent == {"auto_edit": {"keep_start": 35.0, "keep_end": 45.0}}  # source time
    assert req.requested_by_user_id is not None
    refresh.assert_called_once_with(clip_id, settings=EDIT_SETTINGS)


def test_the_owners_undo_queues_an_undo_auto_edit(db, monkeypatch):
    engine, clip_id = db
    _set_edit(engine, clip_id, _auto_edit_json(), live=True)
    monkeypatch.setattr(export_slack, "refresh_dm_card", MagicMock())

    _auto_click(engine, clip_id, "undo").assert_not_called()

    (req,) = _requests(engine)
    assert (req.kind, req.status.name) == ("undo_auto_edit", "QUEUED")


def test_the_owners_keep_whole_rejects_the_proposal_with_no_request_row(db, monkeypatch):
    engine, clip_id = db
    _set_edit(engine, clip_id, _auto_edit_json(), live=True)
    refresh = MagicMock(return_value=True)
    monkeypatch.setattr(export_slack, "refresh_dm_card", refresh)

    _auto_click(engine, clip_id, "keep").assert_not_called()

    assert _requests(engine) == []
    with Session(engine) as s:
        proposal = not_none(s.get(Clip, clip_id)).edit_json["proposal"]  # ty: ignore[not-subscriptable]
    assert proposal["decision"] == "rejected" and proposal["source"] == "slack"
    assert proposal["decided_at"]
    refresh.assert_called_once_with(clip_id, settings=EDIT_SETTINGS)


@pytest.mark.parametrize("action", ["apply", "undo", "keep"])
@pytest.mark.parametrize(
    ("user_id", "message"),
    [("U0NOBODY", "Only the clip's owner can do this."), (None, "Couldn't verify who you are.")],
)
def test_the_auto_edit_buttons_are_owner_only(db, monkeypatch, action, user_id, message):
    engine, clip_id = db
    _set_edit(engine, clip_id, _auto_edit_json(), live=True)
    refresh = MagicMock()
    monkeypatch.setattr(export_slack, "refresh_dm_card", refresh)

    respond = _auto_click(engine, clip_id, action, user_id=user_id)

    respond.assert_awaited_once_with(message)
    assert _requests(engine) == []
    with Session(engine) as s:
        assert not_none(s.get(Clip, clip_id)).edit_json["proposal"]["decision"] == "pending"  # ty: ignore[not-subscriptable]
    refresh.assert_not_called()


def test_nothing_to_apply_or_undo_responds_with_the_detail(db, monkeypatch):
    engine, clip_id = db
    _set_edit(engine, clip_id, _auto_edit_json(live=False, decision="rejected"), live=False)
    monkeypatch.setattr(export_slack, "refresh_dm_card", MagicMock())

    _auto_click(engine, clip_id, "apply").assert_awaited_once_with("There's no proposed trim to apply.")
    _auto_click(engine, clip_id, "undo").assert_awaited_once_with("There's no trim to undo.")
    _auto_click(engine, clip_id, "keep").assert_awaited_once_with("There's no proposed trim to apply.")
    assert _requests(engine) == []


def test_the_auto_edit_buttons_respond_unavailable_without_the_dgx(db, monkeypatch):
    engine, clip_id = db
    _set_edit(engine, clip_id, _auto_edit_json(), live=True)
    monkeypatch.setattr(export_slack, "refresh_dm_card", MagicMock())

    respond = _auto_click(engine, clip_id, "apply", settings=CONFIGURED)  # no DGX

    respond.assert_awaited_once()
    assert _requests(engine) == []


def test_an_applied_story_cut_over_a_junk_cut_offers_undo_story_cut():
    # D2: Undo of the story cut goes back to the junk cut, and the card says so.
    from squadcam_backend.auto_edit import edit_view

    edit = _auto_edit_json(decision="accepted")
    junk = {k: edit[k] for k in ("keep_start", "keep_end", "head_cut_s", "tail_cut_s",
                                 "reasons")}
    edit.update({"mode": "proposal", "keep_start": 35.0, "head_cut_s": 35.0,
                 "copy_duration_s": 10.0, "reasons": ["story"], "junk": junk})
    clip = Clip(id=42, owner_user_id=1, original_filename="clip-42.mp4", original_path="/x",
                duration_s=45.0, edit_json=edit, web_rendition_path=edit["copy_path"])
    auto = edit_view(clip) or {}
    assert auto["undo_to"] == "junk"
    by_id = {e["action_id"]: e for e in _actions(_auto_card(auto))}
    assert by_id[export_slack.AUTO_UNDO_ACTION_ID]["text"]["text"] == "Undo story cut"
    running = _auto_card(auto, status="running", kind="undo_auto_edit", undo_to="junk")
    assert ":hourglass_flowing_sand: Restoring the auto trim…" in _contexts(running)


def test_the_owners_keep_whole_records_who_decided(db, monkeypatch):
    # D3: the label says who clicked, so the owner's calls read apart from a clan
    # member's on the web.
    engine, clip_id = db
    _set_edit(engine, clip_id, _auto_edit_json(), live=True)
    monkeypatch.setattr(export_slack, "refresh_dm_card", MagicMock())

    _auto_click(engine, clip_id, "keep").assert_not_called()

    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        assert not_none(clip.edit_json)["proposal"]["decided_by"] == clip.owner_user_id


# --- Rich DM card (slack-rich-cards Phase 1) -----------------------------------

_LINK = "https://squadcam.test/?clip=42"
_RICH_VERDICT = {"title": "Triple", "confidence": 0.82, "reason": "Three kills in four seconds.",
            "caption": "", "auto_post": True, "steered": False, "note": ""}


def _rich_view(**over) -> dict:
    view = {"clip_id": 42, "title": "Rooftop triple", "user": "WolfRunner", "game": "Battlefield 6",
            "caption": "Three down off the roof", "verdict": dict(_RICH_VERDICT),
            "original_filename": "clip-42.mp4",
            "timeline": [], "coop_angles": []}
    view.update(over)
    return view


def _timeline_events(n_kills: int, banners: int = 0) -> list[dict]:
    kills = [{"t": 2.0 + i, "kind": "kill", "victim": f"v{i}", "owner_killer": True,
              "pre_existing": False, "icon_class": "gun"} for i in range(n_kills)]
    return kills + [{"t": 30.0 + i, "kind": "banner", "text": "SQUAD WIPE"} for i in range(banners)]


def _timeline_clip(**over) -> Clip:
    fields: dict = {"id": 42, "owner_user_id": 1, "original_filename": "clip-42.mp4",
                    "original_path": "/x", "duration_s": 45.0,
                    "web_rendition_path": "/media/renditions/42.mp4"}
    fields.update(over)
    return Clip(**fields)


# Representative views, shared by the offline limit check and the live blocks.validate.
REPRESENTATIVE_VIEWS: dict[str, dict] = {
    "no_verdict": _rich_view(verdict=None, caption=None),
    "steered": _rich_view(verdict={**_RICH_VERDICT, "steered": True, "note": "the ragdoll"}),
    "long_title_caption": _rich_view(
        title="T" * 400, caption="C" * 900,
        verdict={**_RICH_VERDICT, "reason": "R & <b> " * 120}),
    "hud_timeline": _rich_view(timeline=export_slack._moment_timeline(
        _timeline_clip(hud_events_json={"events": _timeline_events(14, banners=2)}))),
    "segments_fallback": _rich_view(timeline=export_slack._moment_timeline(_timeline_clip(
        detection_json={"segments": [{"start": float(i), "end": i + 1.0, "text": "S" * 300}
                                     for i in range(25)]}))),
    "live_edited_copy": _rich_view(
        auto_edit=_auto_view(), timeline=[(1.0, "Killed x")]),
    "coop_group": _rich_view(coop_angles=[("redfox13", "https://squadcam.test/?clip=43"),
                                          ("Third <&>", "https://squadcam.test/?clip=44")]),
}


def _rich_blocks(name: str) -> list[dict]:
    return build_dm_card(REPRESENTATIVE_VIEWS[name], _LINK, "Post to #kill-feed", rich=True)


def test_rich_card_leads_with_a_card_block_holding_title_verdict_and_caption():
    card = build_dm_card(_rich_view(), _LINK, "Post", rich=True)[0]

    assert card["type"] == "card"
    assert card["title"]["text"] == "Rooftop triple"
    assert "ship it" in card["subtitle"]["text"] and "82%" in card["subtitle"]["text"]
    assert card["body"]["text"] == "Three down off the roof"
    assert card["subtext"]["text"] == "Three kills in four seconds."


@pytest.mark.parametrize("name", list(REPRESENTATIVE_VIEWS))
def test_dm_card_never_has_a_poster_hero(name):
    # The clip's video sits right above the card, and a bot-private file hero broke.
    assert "hero_image" not in str(_rich_blocks(name))


@pytest.mark.parametrize("name", list(REPRESENTATIVE_VIEWS))
def test_rich_card_keeps_the_text_only_cards_buttons(name):
    view = REPRESENTATIVE_VIEWS[name]
    plain = build_dm_card(view, _LINK, "Post to #kill-feed")
    assert _actions(_rich_blocks(name)) == _actions(plain)


@pytest.mark.parametrize("name", list(REPRESENTATIVE_VIEWS))
def test_rich_card_respects_slacks_documented_limits(name):
    _assert_within_limits(_rich_blocks(name))
    assert len(REPRESENTATIVE_VIEWS[name]["timeline"]) <= export_slack.TIMELINE_MAX_ITEMS


def _assert_within_limits(blocks: list[dict]) -> None:
    assert len(blocks) <= 50
    card = blocks[0]
    assert card["type"] in ("card", "section")  # a compact channel card leads with a section
    for key, limit in (("title", 150), ("subtitle", 150), ("body", 200), ("subtext", 200)):
        if key in card:
            assert 1 <= len(card[key]["text"]) <= limit, key
    for block in blocks[1:] if card["type"] == "card" else blocks:
        if block["type"] == "section":
            assert len(block["text"]["text"]) <= 3000
        if block["type"] == "context":
            assert len(block["elements"]) <= 10
            assert all(len(e["text"]) <= 3000 for e in block["elements"])
        if block["type"] == "actions":
            assert len(block["elements"]) <= 25


def test_rich_card_moves_an_overlong_caption_and_reason_below_the_card_whole():
    blocks = _rich_blocks("long_title_caption")
    card = blocks[0]

    assert "body" not in card and "subtext" not in card
    assert card["title"]["text"].endswith("…")
    sections = [b["text"]["text"] for b in blocks if b["type"] == "section"]
    assert "C" * 900 in sections
    assert any(s.startswith("R &amp; &lt;b&gt;") for s in sections)


def test_timeline_lists_owner_kills_and_banners_without_weapon_classes():
    clip = _timeline_clip(hud_events_json={"events": [
        {"t": 5.0, "kind": "kill", "victim": "zxrq1", "owner_killer": True, "pre_existing": False,
         "icon_class": "sniper"},
        {"t": 6.0, "kind": "kill", "victim": "other", "owner_killer": False, "pre_existing": False},
        {"t": 1.0, "kind": "kill", "victim": "old", "owner_killer": True, "pre_existing": True},
        {"t": 41.0, "t_end": 43.0, "kind": "banner", "text": "SQUAD WIPE"},
        {"t": 9.0, "kind": "deploy"},
    ]}, detection_json={"segments": [{"start": 0.0, "end": 1.0, "text": "ignored"}]})

    assert export_slack._moment_timeline(clip) == [(5.0, "Killed zxrq1"), (41.0, "SQUAD WIPE")]
    block = export_slack._timeline_block(export_slack._moment_timeline(clip))
    assert block == {"type": "context", "elements": [
        {"type": "mrkdwn", "text": "`0:05` Killed zxrq1  ·  `0:41` SQUAD WIPE"}]}
    assert "sniper" not in str(block)


def test_timeline_falls_back_to_verdict_segments():
    clip = _timeline_clip(detection_json={"segments": [
        {"start": 12.0, "end": 19.0, "text": "Results"}, {"start": 0.0, "end": 1.0, "text": "Boost"}]})

    assert export_slack._moment_timeline(clip) == [(0.0, "Boost"), (12.0, "Results")]


def test_timeline_drops_repeated_hud_lines():
    kill = {"t": 20.5, "kind": "kill", "victim": "Clutch", "owner_killer": True}
    clip = _timeline_clip(hud_events_json={"events": [kill, dict(kill), {**kill, "victim": "PdS"}]})

    assert export_slack._moment_timeline(clip) == [(20.5, "Killed Clutch"), (20.5, "Killed PdS")]


def test_timeline_is_stale_while_an_edit_is_in_flight_or_its_trim_awaits_analysis(monkeypatch):
    assert not export_slack._timeline_stale(None)
    assert not export_slack._timeline_stale({"status": "done"})
    assert export_slack._timeline_stale({"status": "queued"})
    assert export_slack._timeline_stale({"status": "running"})
    monkeypatch.setattr(export_slack.clip_edit, "trim_awaits_analysis", lambda result: result == "trimmed")
    assert export_slack._timeline_stale({"status": "failed", "result": "trimmed"})
    assert not export_slack._timeline_stale({"status": "failed", "result": None})


def test_no_timeline_block_without_items():
    assert export_slack._moment_timeline(_timeline_clip()) == []
    blocks = build_dm_card(_rich_view(timeline=[]), _LINK, "Post", rich=True)
    assert all("`0:" not in str(b) for b in blocks)


def test_timeline_on_a_live_copy_shifts_by_the_head_cut_and_drops_cut_moments():
    edit = _auto_edit_json()  # keep 11.0–45.0, copy live
    clip = _timeline_clip(edit_json=edit, web_rendition_path=edit["copy_path"],
                          hud_events_json={"events": [
                              {"t": 5.0, "kind": "kill", "victim": "cut", "owner_killer": True},
                              {"t": 20.0, "kind": "kill", "victim": "kept", "owner_killer": True},
                          ]})

    assert export_slack._moment_timeline(clip) == [(9.0, "Killed kept")]


def test_timeline_caps_at_ten_keeping_banners_and_an_even_spread():
    clip = _timeline_clip(hud_events_json={"events": _timeline_events(30, banners=2)})

    items = export_slack._moment_timeline(clip)

    assert len(items) == export_slack.TIMELINE_MAX_ITEMS
    assert [label for _t, label in items].count("SQUAD WIPE") == 2
    kills = [t for t, label in items if label != "SQUAD WIPE"]
    assert kills[0] == 2.0 and kills[-1] == 31.0  # first and last kill both kept


def test_rich_card_lists_the_other_published_coop_angles(db, tmp_path):
    engine, clip_id = db
    partner_id = _add_coop_partner(engine, clip_id, tmp_path)

    with Session(engine) as s:
        blocks, _text = export_slack._render_dm_card(s, not_none(s.get(Clip, clip_id)), CONFIGURED)

    angles = [b for b in blocks if b["type"] == "context" and "Other angles" in str(b)]
    assert len(angles) == 1
    assert f"<https://squadcam.test/?clip={partner_id}|redfox13>" in angles[0]["elements"][0]["text"]


def test_rich_card_hides_an_unpublished_coop_partner(db, tmp_path):
    engine, clip_id = db
    partner_id = _add_coop_partner(engine, clip_id, tmp_path)
    with Session(engine) as s:
        partner = not_none(s.get(Clip, partner_id))
        partner.published_at = None
        s.add(partner)
        s.commit()

    with Session(engine) as s:
        blocks, _text = export_slack._render_dm_card(s, not_none(s.get(Clip, clip_id)), CONFIGURED)

    assert "Other angles" not in str(blocks)


def test_card_text_names_the_title_and_the_owners_state():
    view = _rich_view()
    assert export_slack._dm_card_text(view) == "Your clip: Rooftop triple · ship it (82%)"
    view["posted_channel"] = "C1"
    assert export_slack._dm_card_text(view) == "Your clip: Rooftop triple · posted"
    view = _card_view(status="running")
    assert export_slack._dm_card_text(view) == "Your clip: Battlefield 6 · working on your edit"


def test_dm_owner_posts_the_rich_card_with_a_meaningful_text(db):
    _engine, clip_id = db
    client = _mock_client()

    dm_owner(clip_id, client=client, settings=CONFIGURED)

    sent = client.chat_postMessage.call_args.kwargs
    assert sent["blocks"][0]["type"] == "card"
    assert sent["text"].startswith("Your clip: ") and " · " in sent["text"]


# --- poster upload (ensure_poster_file) ----------------------------------------


def _poster_settings(tmp_path) -> Settings:
    return CONFIGURED.model_copy(update={"media_root": tmp_path})


def _set_poster(engine, clip_id: int, path) -> None:
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.thumbnail_path = str(path)
        s.add(clip)
        s.commit()


def _poster_client(file_id: str = "F0POSTER") -> MagicMock:
    client = _mock_client()
    client.files_upload_v2.return_value = _FakeUploadResponse({"file": {"id": file_id}})
    return client


def test_poster_uploads_once_privately_and_is_reused_while_unchanged(db, tmp_path):
    engine, clip_id = db
    poster = tmp_path / "thumbnails" / f"{clip_id}.jpg"
    poster.parent.mkdir()
    poster.write_bytes(b"jpeg")
    _set_poster(engine, clip_id, poster)
    client = _poster_client()
    settings = _poster_settings(tmp_path)

    assert export_slack.ensure_poster_file(clip_id, client, settings) == "F0POSTER"
    assert export_slack.ensure_poster_file(clip_id, client, settings) == "F0POSTER"

    assert client.files_upload_v2.call_count == 1
    assert "channel" not in client.files_upload_v2.call_args.kwargs  # a private file
    with Session(engine) as s:
        stored = not_none(not_none(s.get(Clip, clip_id)).slack_poster_json)
    assert stored == {"file_id": "F0POSTER", "mtime_ns": poster.stat().st_mtime_ns, "size": 4}


def test_a_recut_poster_uploads_again(db, tmp_path):
    engine, clip_id = db
    poster = tmp_path / "p.jpg"
    poster.write_bytes(b"jpeg")
    _set_poster(engine, clip_id, poster)
    settings = _poster_settings(tmp_path)
    export_slack.ensure_poster_file(clip_id, _poster_client("F0OLD"), settings)

    poster.write_bytes(b"recut jpeg")
    client = _poster_client("F0NEW")

    assert export_slack.ensure_poster_file(clip_id, client, settings) == "F0NEW"
    assert client.files_upload_v2.call_count == 1


def test_poster_outside_the_media_root_is_not_uploaded(db, tmp_path):
    engine, clip_id = db
    poster = tmp_path / "p.jpg"
    poster.write_bytes(b"jpeg")
    _set_poster(engine, clip_id, poster)
    client = _poster_client()

    assert export_slack.ensure_poster_file(clip_id, client, _poster_settings(tmp_path / "media")) is None
    client.files_upload_v2.assert_not_called()


@pytest.mark.parametrize("case", ["no_thumbnail", "missing_file", "slack_error"])
def test_poster_failures_return_none_without_raising(db, tmp_path, case):
    engine, clip_id = db
    client = _poster_client()
    if case != "no_thumbnail":
        _set_poster(engine, clip_id, tmp_path / "p.jpg")
    if case == "slack_error":
        (tmp_path / "p.jpg").write_bytes(b"jpeg")
        client.files_upload_v2.side_effect = RuntimeError("slack is down")

    assert export_slack.ensure_poster_file(clip_id, client, _poster_settings(tmp_path)) is None


def test_refresh_uploads_no_poster_and_the_card_has_no_hero(db, tmp_path):
    engine, clip_id = db
    _add_dm_export(engine, clip_id)
    poster = tmp_path / "p.jpg"
    poster.write_bytes(b"jpeg")
    _set_poster(engine, clip_id, poster)
    client = _poster_client()

    assert export_slack.refresh_dm_card(clip_id, client=client, settings=_poster_settings(tmp_path))

    client.files_upload_v2.assert_not_called()
    assert "hero_image" not in str(client.chat_update.call_args.kwargs["blocks"])


def test_dm_owner_uploads_only_the_video_never_a_poster(db, tmp_path):
    engine, clip_id = db
    poster = tmp_path / "p.jpg"
    poster.write_bytes(b"jpeg")
    _set_poster(engine, clip_id, poster)
    rendition = tmp_path / "clip.mp4"
    rendition.write_bytes(b"fake mp4 bytes")
    _set_rendition(engine, clip_id, rendition)
    client = _poster_client()

    dm_owner(clip_id, client=client, settings=_poster_settings(tmp_path))

    assert [c.kwargs["file"] for c in client.files_upload_v2.call_args_list] == [str(rendition)]
    assert "hero_image" not in str(client.chat_postMessage.call_args.kwargs["blocks"])


# --- invalid_blocks fallback -----------------------------------------------------


def _invalid_blocks_error() -> Exception:
    from slack_sdk.errors import SlackApiError

    resp = SlackResponse(
        client=None, http_verb="POST", api_url="chat.postMessage", req_args={},
        data={"ok": False, "error": "invalid_blocks",
              "errors": [{"pointer": "/0/title/text", "message": "must be less than 151 characters"}]},
        headers={}, status_code=200,
    )
    return SlackApiError("invalid_blocks", resp)


def test_dm_owner_resends_the_text_only_card_when_slack_rejects_the_blocks(db, caplog):
    _engine, clip_id = db
    client = _mock_client()
    client.chat_postMessage.side_effect = [_invalid_blocks_error(), {"ts": "1700000000.000200"}]

    dm_owner(clip_id, client=client, settings=CONFIGURED)

    first, second = (c.kwargs for c in client.chat_postMessage.call_args_list)
    assert first["blocks"][0]["type"] == "card"
    assert all(b["type"] != "card" for b in second["blocks"])
    assert POST_ACTION_ID in [e["action_id"] for e in _actions(second["blocks"])]
    assert second["text"] == first["text"]
    assert "/0/title/text" in caplog.text


def test_refresh_resends_the_text_only_card_when_slack_rejects_the_blocks(db):
    engine, clip_id = db
    _add_dm_export(engine, clip_id)
    client = _mock_client()
    client.chat_update.side_effect = [_invalid_blocks_error(), {"ok": True}]

    assert export_slack.refresh_dm_card(clip_id, client=client, settings=CONFIGURED) is True

    second = client.chat_update.call_args_list[1].kwargs
    assert all(b["type"] != "card" for b in second["blocks"])
    assert second["ts"] == "1700000000.000555"


def test_other_slack_errors_are_not_retried_as_text_only(db):
    from slack_sdk.errors import SlackApiError

    engine, clip_id = db
    _add_dm_export(engine, clip_id)
    client = _mock_client()
    resp = SlackResponse(client=None, http_verb="POST", api_url="chat.update", req_args={},
                         data={"ok": False, "error": "message_not_found"}, headers={}, status_code=200)
    client.chat_update.side_effect = SlackApiError("message_not_found", resp)

    assert export_slack.refresh_dm_card(clip_id, client=client, settings=CONFIGURED) is False
    assert client.chat_update.call_count == 1


# --- live blocks.validate (opt-in) -------------------------------------------------


@pytest.mark.skipif(not os.environ.get("SQUADCAM_SLACK_VALIDATE_TOKEN"),
                    reason="set SQUADCAM_SLACK_VALIDATE_TOKEN to check the cards against Slack's blocks.validate")
@pytest.mark.parametrize("name", list(REPRESENTATIVE_VIEWS))
def test_rich_card_passes_slack_blocks_validate(name):
    # Reads only its own var, because conftest switches the .env off. blocks.validate
    # sends nothing anywhere.
    from slack_sdk import WebClient

    client = WebClient(token=os.environ["SQUADCAM_SLACK_VALIDATE_TOKEN"])
    resp = client.api_call("blocks.validate", params={"blocks": json.dumps(_rich_blocks(name))})
    assert resp["ok"], resp.data


# --- Channel card (slack-rich-cards Phase 2) ------------------------------------

_BROS_SETTINGS = CONFIGURED.model_copy(update={"slack_bros_channel": "C0BROS"})
_TARGETS = [(export_slack.SLACK_TARGET, CONFIGURED), (export_slack.BROS_TARGET, _BROS_SETTINGS)]

# Representative channel cards, shared by the offline limit check and the live validate.
CHANNEL_CARDS: dict[str, list[dict]] = {
    "solo": export_slack.build_channel_card(
        title="Rooftop triple", who="WolfRunner", game="Battlefield 6",
        caption="Three down off the roof", link=_LINK,
        timeline=[(5.0, "Killed zxrq1"), (41.0, "SQUAD WIPE")]),
    "solo_no_poster_no_game": export_slack.build_channel_card(
        title="Clip", who="WolfRunner", game=None, caption=None, link=_LINK),
    "long_copy": export_slack.build_channel_card(
        title="T" * 400, who="N" * 200, game="G" * 100, caption="C & <x> " * 200, link=_LINK,
        timeline=REPRESENTATIVE_VIEWS["segments_fallback"]["timeline"]),
    "group": export_slack.build_channel_card(
        title="Rooftop trade from two POVs", who="WolfRunner & redfox13", game="Battlefield 6",
        caption="2 angles from WolfRunner & redfox13", link=_LINK,
        timeline=REPRESENTATIVE_VIEWS["hud_timeline"]["timeline"],
        angles=[("WolfRunner", _LINK), ("redfox13", "https://squadcam.test/?clip=43")]),
    "solo_compact": export_slack.build_channel_card(
        title="Rooftop triple", who="WolfRunner", game="Battlefield 6",
        caption="Three down off the roof", link=_LINK,
        timeline=[(5.0, "Killed zxrq1"), (41.0, "SQUAD WIPE")], compact=True),
    "long_copy_compact": export_slack.build_channel_card(
        title="T" * 400, who="N" * 200, game="G" * 100, caption="C & <x> " * 200, link=_LINK,
        timeline=REPRESENTATIVE_VIEWS["segments_fallback"]["timeline"], compact=True),
    "group_compact": export_slack.build_channel_card(
        title="Rooftop trade from two POVs", who="WolfRunner & redfox13", game="Battlefield 6",
        caption="2 angles from WolfRunner & redfox13", link=_LINK,
        timeline=REPRESENTATIVE_VIEWS["hud_timeline"]["timeline"],
        angles=[("WolfRunner", _LINK), ("redfox13", "https://squadcam.test/?clip=43")],
        compact=True),
}


@pytest.mark.parametrize("name", list(CHANNEL_CARDS))
def test_channel_card_respects_slacks_documented_limits(name):
    blocks = CHANNEL_CARDS[name]
    _assert_within_limits(blocks)
    if name.endswith("_compact"):
        assert blocks[0]["type"] == "section"
        assert "Watch in Squadcam" not in str(blocks)
    else:
        assert blocks[0]["type"] == "card"
        assert "Watch in Squadcam" in str(blocks[-1])
    # The video sits right above the card, and a bot-private file hero broke.
    assert "hero_image" not in str(blocks)


def test_compact_channel_card_is_title_timeline_and_angles_only():
    blocks = export_slack.build_channel_card(
        title="Rooftop triple", who="WolfRunner", game="Battlefield 6",
        caption="Three down off the roof", link=_LINK,
        timeline=[(5.0, "Killed zxrq1")], angles=[("WolfRunner", _LINK)], compact=True)

    assert [b["type"] for b in blocks] == ["section", "context", "context"]
    assert blocks[0]["text"]["text"] == "*Rooftop triple*\nshared by WolfRunner · Battlefield 6"
    rendered = str(blocks)
    assert "`0:05` Killed zxrq1" in rendered and "Angles:" in rendered
    assert "Watch in Squadcam" not in rendered
    assert "Three down off the roof" not in rendered
    assert "Three down" not in rendered


def _seed_verdict(engine, clip_id: int) -> None:
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.detection_json = {"title": "Rooftop triple", "confidence": 0.82, "auto_post": True,
                               "reason": "Three kills in four seconds.", "caption": "Three down",
                               "segments": [{"start": 4.0, "end": 6.0, "text": "First kill"}]}
        clip.caption = "Three down"
        s.add(clip)
        s.commit()


def _calls(client: MagicMock) -> list[str]:
    """The upload/post sequence, in call order."""
    return [name for name, _a, _k in client.mock_calls
            if name in ("files_upload_v2", "chat_postMessage")]


@pytest.mark.parametrize(("target", "settings"), _TARGETS)
def test_solo_post_sends_the_bare_video_then_the_card(db, tmp_path, target, settings):
    engine, clip_id = db
    _seed_verdict(engine, clip_id)
    _set_rendition(engine, clip_id, tmp_path / "clip.mp4")
    (tmp_path / "clip.mp4").write_bytes(b"fake")
    client = _mock_client()

    assert post_clip_to_channel(clip_id, target=target, client=client, settings=settings) == [clip_id]

    assert _calls(client) == ["files_upload_v2", "chat_postMessage"]
    assert "initial_comment" not in client.files_upload_v2.call_args.kwargs
    card = client.chat_postMessage.call_args.kwargs
    assert card["channel"] == ("C0BROS" if target == export_slack.BROS_TARGET else "C999")
    assert card["text"] == "Battlefield 6 · Aug 21, 21:22 — shared by WolfRunner"
    blocks = card["blocks"]
    assert blocks[0]["type"] == "section"  # compact, because the Work Object rides along
    assert blocks[0]["text"]["text"] == "*Battlefield 6 · Aug 21, 21:22*\nshared by WolfRunner · Battlefield 6"
    assert "Three down" not in str(blocks)
    assert "`0:04` First kill" in str(blocks)
    assert card["metadata"]["entities"]
    with Session(engine) as s:  # the export still records the video share
        row = not_none(export_slack._slack_export(s, clip_id, target))
        assert (row.status, row.slack_file_id, row.channel_message_ts) == (
            ExportStatus.POSTED, "F0CLIP", "1700000000.000100")


def test_solo_post_without_an_entity_sends_the_full_card_once(db, tmp_path, monkeypatch):
    engine, clip_id = db
    _set_rendition(engine, clip_id, tmp_path / "clip.mp4")
    (tmp_path / "clip.mp4").write_bytes(b"fake")
    monkeypatch.setattr(export_slack, "_clip_entity", lambda *a, **k: None)
    client = _mock_client()

    post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)

    client.chat_postMessage.assert_called_once()
    card = client.chat_postMessage.call_args.kwargs
    assert "metadata" not in card
    assert card["blocks"][0]["type"] == "card"
    assert "Watch in Squadcam" in str(card["blocks"])


@pytest.mark.parametrize(("target", "settings"), _TARGETS)
def test_channel_card_never_carries_the_dm_verdict_line(db, tmp_path, target, settings):
    engine, clip_id = db
    _seed_verdict(engine, clip_id)
    _set_rendition(engine, clip_id, tmp_path / "clip.mp4")
    (tmp_path / "clip.mp4").write_bytes(b"fake")
    client = _mock_client()

    post_clip_to_channel(clip_id, target=target, client=client, settings=settings)

    sent = str(client.chat_postMessage.call_args.kwargs)
    for dm_only in ("confidence", "ship it", "82%", "Three kills in four seconds", ":robot_face:"):
        assert dm_only not in sent


@pytest.mark.parametrize(("target", "settings"), _TARGETS)
def test_group_post_sends_lead_then_group_card_then_the_other_angles(db, tmp_path, target, settings):
    engine, clip_id = db
    partner_id = _add_coop_partner(engine, clip_id, tmp_path)
    client = _mock_client()

    posted = post_clip_to_channel(partner_id, target=target, client=client, settings=settings)

    assert set(posted) == {clip_id, partner_id}
    assert _calls(client) == ["files_upload_v2", "chat_postMessage", "files_upload_v2"]
    lead, follow = (c.kwargs for c in client.files_upload_v2.call_args_list)
    assert "initial_comment" not in lead
    assert lead["title"] == "WolfRunner's angle"
    assert "redfox13's angle" in follow["initial_comment"]
    card = client.chat_postMessage.call_args.kwargs
    assert card["text"].endswith("— shared by WolfRunner &amp; redfox13")  # mrkdwn-escaped, as before
    angles = str([b for b in card["blocks"] if "Angles:" in str(b)])
    assert f"<https://squadcam.test/?clip={clip_id}|WolfRunner>" in angles
    assert f"<https://squadcam.test/?clip={partner_id}|redfox13>" in angles


def _slack_error(error: str) -> Exception:
    from slack_sdk.errors import SlackApiError

    resp = SlackResponse(client=None, http_verb="POST", api_url="chat.postMessage", req_args={},
                         data={"ok": False, "error": error}, headers={}, status_code=200)
    return SlackApiError(error, resp)


@pytest.mark.parametrize("error", ["invalid_blocks", "not_in_channel"])
def test_a_failed_channel_card_falls_back_to_the_plain_caption(db, tmp_path, error):
    engine, clip_id = db
    _set_rendition(engine, clip_id, tmp_path / "clip.mp4")
    (tmp_path / "clip.mp4").write_bytes(b"fake")
    client = _mock_client()
    # The card with its Work Object, the card without it, then the plain caption.
    client.chat_postMessage.side_effect = [_slack_error(error), _slack_error(error),
                                           {"ts": "1700000000.000300"}]

    assert post_clip_to_channel(clip_id, client=client, settings=CONFIGURED) == [clip_id]

    fallback = client.chat_postMessage.call_args_list[2].kwargs
    assert "blocks" not in fallback
    with Session(engine) as s:
        view = _clip_view(not_none(s.get(Clip, clip_id)), s)
        row = not_none(export_slack._slack_export(s, clip_id))
    assert fallback["text"] == channel_comment_solo(view, clip_link(CONFIGURED, clip_id))
    assert row.status == ExportStatus.POSTED and row.slack_file_id == "F0CLIP"


def test_a_card_and_caption_that_both_fail_still_leave_the_video_posted(db, tmp_path):
    engine, clip_id = db
    partner_id = _add_coop_partner(engine, clip_id, tmp_path)
    client = _mock_client()
    client.chat_postMessage.side_effect = RuntimeError("slack is down")

    posted = post_clip_to_channel(clip_id, target=export_slack.BROS_TARGET, client=client,
                                  settings=_BROS_SETTINGS)

    assert set(posted) == {clip_id, partner_id}
    # The card with its Work Objects, then the plain caption: an error that isn't
    # Slack rejecting the message (a timeout, an outage) skips the no-entity retry,
    # because the first card may have landed.
    assert client.chat_postMessage.call_count == 2
    assert client.files_upload_v2.call_count == 2  # the other angle still went
    with Session(engine) as s:
        for mid in (clip_id, partner_id):
            row = not_none(export_slack._slack_export(s, mid, export_slack.BROS_TARGET))
            assert row.status == ExportStatus.POSTED


def test_a_game_channel_post_without_video_sends_the_card_alone(db):
    _engine, clip_id = db  # no rendition file
    client = _mock_client()

    assert post_clip_to_channel(clip_id, client=client, settings=CONFIGURED) == [clip_id]

    client.files_upload_v2.assert_not_called()
    assert client.chat_postMessage.call_args.kwargs["blocks"][0]["type"] == "card"


def test_a_rejected_card_without_video_resends_the_text_only_blocks(db):
    _engine, clip_id = db
    client = _mock_client()
    client.chat_postMessage.side_effect = [_slack_error("invalid_blocks"), {"ts": "1700000000.000400"}]

    assert post_clip_to_channel(clip_id, client=client, settings=CONFIGURED) == [clip_id]

    plain = client.chat_postMessage.call_args_list[1].kwargs["blocks"]
    assert [b["type"] for b in plain] == ["section", "section"]


def test_a_group_with_no_video_sends_the_group_card_alone(db, tmp_path):
    engine, clip_id = db
    partner_id = _add_coop_partner(engine, clip_id, tmp_path)
    for mid in (clip_id, partner_id):
        _set_rendition(engine, mid, tmp_path / "missing.mp4")
    client = _mock_client()

    assert set(post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)) == {clip_id, partner_id}

    client.chat_postMessage.assert_called_once()
    assert "Angles:" in str(client.chat_postMessage.call_args.kwargs["blocks"])


@pytest.mark.skipif(not os.environ.get("SQUADCAM_SLACK_VALIDATE_TOKEN"),
                    reason="set SQUADCAM_SLACK_VALIDATE_TOKEN to check the cards against Slack's blocks.validate")
@pytest.mark.parametrize("name", list(CHANNEL_CARDS))
def test_channel_card_passes_slack_blocks_validate(name):
    # See test_rich_card_passes_slack_blocks_validate.
    from slack_sdk import WebClient

    client = WebClient(token=os.environ["SQUADCAM_SLACK_VALIDATE_TOKEN"])
    resp = client.api_call("blocks.validate", params={"blocks": json.dumps(CHANNEL_CARDS[name])})
    assert resp["ok"], resp.data


# --- Work Objects (slack-work-objects 1.1, 1.3, 1.4) ------------------------------

_ENTITY_VIEW = {"clip_id": 42, "title": "Rooftop triple", "user": "WolfRunner",
                "owner_slack_user_id": "U0DEVON", "game": "Battlefield 6",
                "caption": "Three down off the roof", "original_filename": "clip-42.mp4",
                "verdict": {"confidence": 0.82, "reason": "Three kills in four seconds.",
                            "auto_post": True, "steered": False}}


def _entity(*, view: dict | None = None, file_id: str | None = "F0POSTER01", **kw: Any) -> dict:
    return export_slack.build_clip_entity({**_ENTITY_VIEW, **(view or {})}, link=_LINK,
                                          file_id=file_id, **kw)


def _action_ids(entity: dict) -> list[str]:
    return [a["action_id"] for a in entity["entity_payload"]["actions"]["primary_actions"]]


def test_entity_carries_the_clip_card_fields_and_a_watch_link():
    entity = _entity(duration_s=34.4)
    payload = entity["entity_payload"]

    assert entity["entity_type"] == "slack#/entities/content_item"
    assert entity["external_ref"] == {"id": "42", "type": "clip"}
    assert entity["url"] == _LINK and "app_unfurl_url" not in entity
    assert payload["attributes"] == {"title": {"text": "Rooftop triple"}, "display_id": "#42",
                                     "display_type": "Clip", "product_name": "Squadcam",
                                     "full_size_preview": {"is_supported": True,
                                                           "mime_type": "application/vnd.slack-embed"}}
    assert payload["fields"]["description"] == {"value": "Three down off the roof"}
    assert payload["fields"]["created_by"]["user"] == {"user_id": "U0DEVON"}
    assert payload["fields"]["preview"]["slack_file"] == {"id": "F0POSTER01"}
    assert {f["key"]: f["value"] for f in payload["custom_fields"]} == {"game": "Battlefield 6",
                                                                       "length": "0:34"}
    assert payload["actions"]["primary_actions"] == [
        {"text": "Watch in Squadcam", "action_id": "kf_entity_watch", "url": _LINK}]


def test_entity_never_carries_the_dm_only_verdict():
    text = str(_entity(offer_post=True, link_url=_LINK))
    for dm_only in ("confidence", "82%", "0.82", "Three kills in four seconds", "ship it"):
        assert dm_only not in text


def test_entity_names_an_unmapped_owner_by_gamertag_and_skips_a_missing_poster():
    payload = _entity(view={"owner_slack_user_id": None}, file_id=None)["entity_payload"]
    assert payload["fields"]["created_by"]["user"] == {"text": "WolfRunner"}
    assert "preview" not in payload["fields"]


def test_entity_offers_post_with_the_rowid_guard_and_marks_an_unfurl():
    entity = _entity(offer_post=True, link_url="https://squadcam.test/clip/42")

    assert _action_ids(entity) == ["kf_entity_watch", export_slack.ENTITY_POST_ACTION_ID]
    post = entity["entity_payload"]["actions"]["primary_actions"][1]
    assert json.loads(post["value"]) == {"clip_id": 42, "original_filename": "clip-42.mp4"}
    assert entity["app_unfurl_url"] == "https://squadcam.test/clip/42"
    preview = entity["entity_payload"]["attributes"]["full_size_preview"]
    assert preview == {"is_supported": True, "mime_type": "application/vnd.slack-embed"}


def test_clip_id_from_url_refuses_ids_sqlite_cannot_hold_and_unicode_digits():
    base = CONFIGURED.base_url.rstrip("/")
    assert export_slack.clip_id_from_url(f"{base}/clip/{'9' * 30}", CONFIGURED) is None
    assert export_slack.clip_id_from_url(f"{base}/?clip={'9' * 30}", CONFIGURED) is None
    assert export_slack.clip_id_from_url(f"{base}/clip/\u0661\u0662", CONFIGURED) is None


def test_clip_entity_never_raises(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(export_slack, "Session", boom)
    assert export_slack._clip_entity(1, MagicMock(), CONFIGURED) is None


@pytest.mark.parametrize(("url", "expected"), [
    ("https://squadcam.test/clip/42", 42),
    ("https://squadcam.test/clip/42/", 42),
    ("https://squadcam.test/?clip=7", 7),
    ("https://SquadCam.test/?foo=1&clip=7", 7),
    ("https://squadcam.test?clip=7", 7),
    ("https://old.example.test/clip/42", 42),
    ("https://old.example.test/?clip=7", 7),
    ("https://Old.Example.Test/clip/42", 42),
    ("https://old.example.test.evil.test/clip/42", None),
    ("https://other.test/clip/42", None),
    ("https://squadcam.test.evil.test/clip/42", None),
    ("https://squadcam.test/clip/abc", None),
    ("https://squadcam.test/clip/42/edit", None),
    ("https://squadcam.test/feed?clip=7", None),
    ("https://squadcam.test/?clip=7&clip=8", None),
    ("not a url", None),
    ("http://[::1", None),
])
def test_clip_id_from_url(url, expected):
    settings = CONFIGURED.model_copy(update={"slack_legacy_link_hosts": ["old.example.test"]})
    assert export_slack.clip_id_from_url(url, settings) == expected


def test_clip_id_from_url_with_empty_base_url():
    empty = Settings(base_url="")
    assert export_slack.clip_id_from_url("https://squadcam.test/clip/42", empty) is None
    assert export_slack.clip_id_from_url("https://old.example.test/clip/42", empty) is None
    assert export_slack.clip_id_from_url("/clip/42", empty) is None
    assert export_slack.clip_id_from_url("https://old.example.test/clip/42", CONFIGURED) is None
    with_legacy = Settings(base_url="", slack_legacy_link_hosts=["old.example.test"])
    assert export_slack.clip_id_from_url("https://old.example.test/clip/42", with_legacy) == 42


@pytest.mark.parametrize(("raw", "expected"), [
    ("", []),
    ("old.example.test", ["old.example.test"]),
    ("old.example.test, older.example.test ", ["old.example.test", "older.example.test"]),
    ('["old.example.test", "older.example.test"]', ["old.example.test", "older.example.test"]),
])
def test_slack_legacy_link_hosts_env_parsing(monkeypatch, raw, expected):
    monkeypatch.setenv("SQUADCAM_SLACK_LEGACY_LINK_HOSTS", raw)
    assert Settings(_env_file=None).slack_legacy_link_hosts == expected


def _shared(*urls: str) -> dict:
    return {"channel": "C0CHAN", "message_ts": "1700000000.000900", "source": "conversations_history",
            "unfurl_id": "U123", "links": [{"url": u, "domain": "squadcam.test"} for u in urls]}


def test_link_shared_unfurls_a_published_clip_with_post_offered(db):
    _engine, clip_id = db
    client = _mock_client()

    export_slack.unfurl_links(_shared(f"https://squadcam.test/clip/{clip_id}", "https://other.test/x"),
                              client=client, settings=CONFIGURED)

    client.api_call.assert_called_once()
    method, = client.api_call.call_args.args
    body = client.api_call.call_args.kwargs["json"]
    assert method == "chat.unfurl"
    assert (body["channel"], body["ts"], body["unfurls"]) == ("C0CHAN", "1700000000.000900", {})
    assert (body["source"], body["unfurl_id"]) == ("conversations_history", "U123")
    entity, = body["metadata"]["entities"]
    assert entity["app_unfurl_url"] == f"https://squadcam.test/clip/{clip_id}"
    assert export_slack.ENTITY_POST_ACTION_ID in _action_ids(entity)


@pytest.mark.parametrize("case", ["unpublished", "processing", "unknown"])
def test_link_shared_never_unfurls_a_clip_the_clan_cant_see(db, case, caplog):
    engine, clip_id = db
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        if case == "unpublished":
            clip.published_at = None
        if case == "processing":
            clip.status = ClipStatus.PROCESSING
        s.add(clip)
        s.commit()
    client = _mock_client()
    target = clip_id + 99 if case == "unknown" else clip_id

    with caplog.at_level("INFO"):
        export_slack.unfurl_links(_shared(f"https://squadcam.test/?clip={target}"),
                                  client=client, settings=CONFIGURED)

    client.api_call.assert_not_called()
    client.files_upload_v2.assert_not_called()
    assert all(r.levelname in ("DEBUG", "INFO") for r in caplog.records)


def _details(clip_id, **over) -> dict:
    return {"user": "U0VIEWER", "trigger_id": "T1", "external_ref": {"id": str(clip_id), "type": "clip"}, **over}


def test_entity_details_open_the_side_panel_on_the_clip_page(db):
    _engine, clip_id = db
    client = _mock_client()

    export_slack.present_clip_details(_details(clip_id), {}, client=client, settings=CONFIGURED)

    client.api_call.assert_called_once()
    method, = client.api_call.call_args.args
    body = client.api_call.call_args.kwargs["json"]
    assert (method, body["trigger_id"]) == ("entity.presentDetails", "T1")
    attributes = body["metadata"]["entity_payload"]["attributes"]
    assert attributes["full_size_preview"]["preview_url"] == f"https://squadcam.test/clip/{clip_id}"
    assert isinstance(attributes["metadata_last_modified"], int)
    assert "app_unfurl_url" not in body["metadata"]


def test_entity_details_use_a_signed_public_link_when_the_public_embed_is_on(db):
    from squadcam_backend import public_embed

    _engine, clip_id = db
    client = _mock_client()
    settings = CONFIGURED.model_copy(update={"public_embed_enabled": True, "public_embed_secret": "s" * 40})

    export_slack.present_clip_details(_details(clip_id), {}, client=client, settings=settings)

    attributes = client.api_call.call_args.kwargs["json"]["metadata"]["entity_payload"]["attributes"]
    url = attributes["full_size_preview"]["preview_url"]
    assert url.startswith(f"https://squadcam.test/s/embed/{clip_id}?e=")
    expiry, token = url.split("?e=")[1].split("&t=")
    assert public_embed.verify(str(clip_id), expiry, token, "s" * 40)


def test_entity_details_never_open_a_clip_the_clan_cant_see(db):
    engine, clip_id = db
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.published_at = None
        s.add(clip)
        s.commit()
    client = _mock_client()

    export_slack.present_clip_details(_details(clip_id), {}, client=client, settings=CONFIGURED)
    export_slack.present_clip_details(_details("9" * 30), {}, client=client, settings=CONFIGURED)
    export_slack.present_clip_details(_details(clip_id, trigger_id=None), {}, client=client, settings=CONFIGURED)

    client.api_call.assert_not_called()


def test_entity_details_failure_logs_and_never_raises(db, caplog):
    _engine, clip_id = db
    client = _mock_client()
    client.api_call.side_effect = _slack_error("invalid_trigger")

    export_slack.present_clip_details(_details(clip_id), {}, client=client, settings=CONFIGURED)

    assert any("presentDetails failed" in r.message for r in caplog.records)


def test_link_shared_failure_logs_and_never_raises(db, caplog):
    _engine, clip_id = db
    client = _mock_client()
    client.api_call.side_effect = _slack_error("cannot_unfurl_url")

    export_slack.unfurl_links(_shared(f"https://squadcam.test/clip/{clip_id}"),
                              client=client, settings=CONFIGURED)

    assert "unfurl failed" in caplog.text


def test_entity_offers_no_post_once_the_clip_is_posted_and_shows_the_served_length(db):
    engine, clip_id = db
    edit = _auto_edit_json()  # keep 11.0–45.0 as a live 34 s copy
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.duration_s, clip.edit_json, clip.web_rendition_path = 45.0, edit, edit["copy_path"]
        s.add(clip)
        s.add(Export(clip_id=clip_id, target="slack", status=ExportStatus.POSTED, channel="C1",
                     posted_at=utcnow()))
        s.commit()

    entity = not_none(export_slack._clip_entity(clip_id, _mock_client(), CONFIGURED, unfurl=True))

    assert _action_ids(entity) == ["kf_entity_watch"]
    lengths = [f["value"] for f in entity["entity_payload"]["custom_fields"] if f["key"] == "length"]
    assert lengths == ["0:34"]


@pytest.mark.parametrize(("target", "settings"), _TARGETS)
def test_solo_channel_card_carries_the_clips_work_object(db, tmp_path, target, settings):
    engine, clip_id = db
    _set_rendition(engine, clip_id, tmp_path / "clip.mp4")
    (tmp_path / "clip.mp4").write_bytes(b"fake")
    client = _mock_client()

    post_clip_to_channel(clip_id, target=target, client=client, settings=settings)

    entity, = client.chat_postMessage.call_args.kwargs["metadata"]["entities"]
    assert entity["external_ref"]["id"] == str(clip_id)
    assert _action_ids(entity) == ["kf_entity_watch"]  # Post is offered only on unfurls


@pytest.mark.parametrize(("target", "settings"), _TARGETS)
def test_group_channel_card_carries_one_work_object_per_angle(db, tmp_path, target, settings):
    engine, clip_id = db
    partner_id = _add_coop_partner(engine, clip_id, tmp_path)
    client = _mock_client()

    post_clip_to_channel(clip_id, target=target, client=client, settings=settings)

    entities = client.chat_postMessage.call_args.kwargs["metadata"]["entities"]
    assert [e["external_ref"]["id"] for e in entities] == [str(clip_id), str(partner_id)]


def test_a_rejected_work_object_retries_the_card_without_it(db, tmp_path, caplog):
    engine, clip_id = db
    _set_rendition(engine, clip_id, tmp_path / "clip.mp4")
    (tmp_path / "clip.mp4").write_bytes(b"fake")
    client = _mock_client()
    client.chat_postMessage.side_effect = [_slack_error("invalid_metadata"), {"ts": "1700000000.000500"}]

    post_clip_to_channel(clip_id, client=client, settings=CONFIGURED)

    first, second = (c.kwargs for c in client.chat_postMessage.call_args_list)
    assert "metadata" in first and "metadata" not in second
    assert first["blocks"][0]["type"] == "section"  # compact with the Work Object
    assert second["blocks"][0]["type"] == "card"  # the retry is the full card
    assert "Watch in Squadcam" in str(second["blocks"])
    assert "retrying without Work Objects" in caplog.text


def _entity_post_body(clip_id: int, *, user: str = "U0DEVON", filename: str | None = None,
                      channel: str | None = "C0CHAN") -> dict:
    body: dict = {"type": "block_actions", "user": {"id": user}, "actions": [{
        "action_id": export_slack.ENTITY_POST_ACTION_ID,
        "value": json.dumps({"clip_id": clip_id, "original_filename":
                             filename or "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"}),
    }]}
    if channel:
        body["channel"] = {"id": channel}
    return body


def _run_entity_post(monkeypatch, body: dict) -> tuple[MagicMock, AsyncMock]:
    post = MagicMock(return_value=[1])
    monkeypatch.setattr(export_slack, "post_and_refresh", post)
    client = AsyncMock()
    asyncio.run(export_slack._handle_owner_post(body=body, client=client, settings=CONFIGURED))
    return post, client


def test_entity_post_by_the_owner_takes_the_dm_post_path(db, monkeypatch):
    _engine, clip_id = db
    post, client = _run_entity_post(monkeypatch, _entity_post_body(clip_id))

    post.assert_called_once_with(clip_id, settings=CONFIGURED)
    client.chat_postEphemeral.assert_not_called()


def test_entity_post_by_someone_else_never_reaches_the_post_path(db, monkeypatch):
    _engine, clip_id = db
    post, client = _run_entity_post(monkeypatch, _entity_post_body(clip_id, user="U0STRANGER"))

    post.assert_not_called()
    client.chat_postEphemeral.assert_awaited_once_with(
        channel="C0CHAN", user="U0STRANGER", text="Only the clip's owner can do this.")


def test_entity_post_refuses_a_reused_rowid_and_logs_without_a_channel(db, monkeypatch):
    _engine, clip_id = db
    post, client = _run_entity_post(
        monkeypatch, _entity_post_body(clip_id, filename="other.mp4", channel=None))

    post.assert_not_called()
    client.chat_postEphemeral.assert_not_called()


def test_entity_post_without_a_user_never_reaches_the_post_path(db, monkeypatch):
    _engine, clip_id = db
    body = _entity_post_body(clip_id)
    del body["user"]
    post, _client = _run_entity_post(monkeypatch, body)

    post.assert_not_called()


# --- Home tab (slack-app-home 1.2, 1.3) ---------------------------------------------

_HOME_NOW = datetime(2026, 11, 13, 12, 0)  # a Friday; its week starts Monday Nov 9


def _home_clip(engine, owner_id: int, *, title: str, captured: datetime, published: bool = True,
               **fields: Any) -> int:
    with Session(engine) as s:
        clip = Clip(owner_user_id=owner_id, original_filename=f"{title}.mp4", original_path="/x",
                    capture_time_utc=captured, status=ClipStatus.READY, title=title,
                    published_at=utcnow() if published else None, **fields)
        s.add(clip)
        s.commit()
        s.refresh(clip)
        return not_none(clip.id)


def _owner_id(engine, clip_id: int) -> int:
    with Session(engine) as s:
        return not_none(s.get(Clip, clip_id)).owner_user_id


def _home(engine, slack_user_id: str = "U0DEVON", settings: Settings = CONFIGURED) -> dict:
    with Session(engine) as s:
        user = s.exec(select(User).where(User.slack_user_id == slack_user_id)).first()
        return export_slack.home_data(s, user, settings)


@pytest.fixture
def home_now(monkeypatch):
    monkeypatch.setattr(export_slack, "utcnow", lambda: _HOME_NOW)


def _published_view(client: MagicMock, index: int = -1) -> dict:
    return client.views_publish.call_args_list[index].kwargs["view"]


def test_home_for_an_unlinked_slack_user_asks_the_owner_and_shows_no_clips(db):
    _engine, _clip_id = db
    client = _mock_client()
    settings = CONFIGURED.model_copy(update={"slack_owner_user_id": "U0OWNER"})

    export_slack.publish_home("U0NOBODY", client=client, settings=settings)

    view = _published_view(client)
    assert view["type"] == "home"
    text = str(view)
    assert "isn't linked to a Squadcam player" in text and "<@U0OWNER>" in text
    assert "Battlefield 6" not in text and "Recent clips" not in text
    assert client.views_publish.call_args.kwargs["user_id"] == "U0NOBODY"


def test_home_shows_only_the_players_own_published_clips(db, home_now):
    engine, clip_id = db
    owner = _owner_id(engine, clip_id)
    with Session(engine) as s:
        other = User(gamertag="redfox13", real_name="Sam", tz="UTC", resilio_folder="orion",
                     slack_user_id="U0SAM")
        s.add(other)
        s.commit()
        other_id = not_none(other.id)
    hidden = [
        _home_clip(engine, owner, title="Still analyzing", captured=_HOME_NOW, published=False),
        _home_clip(engine, other_id, title="Sams clip", captured=_HOME_NOW),
    ]
    with Session(engine) as s:
        for cid in hidden:
            s.add(Export(clip_id=cid, target="slack", status=ExportStatus.DM_SENT))
        s.commit()

    text = str(export_slack.build_home_view(_home(engine)))

    assert "Still analyzing" not in text and "Sams clip" not in text
    assert _home(engine)["totals"]["clips"] == 1


def test_home_lists_each_kind_of_waiting_row_newest_first(db, home_now):
    engine, clip_id = db
    owner = _owner_id(engine, clip_id)
    proposal = _home_clip(engine, owner, title="Proposal", captured=_HOME_NOW - timedelta(days=30),
                          duration_s=45.0, edit_json=_auto_edit_json(live=False))
    failed = _home_clip(engine, owner, title="Failed", captured=_HOME_NOW - timedelta(days=20))
    unposted = _home_clip(engine, owner, title="Unposted", captured=_HOME_NOW - timedelta(days=2))
    stale = _home_clip(engine, owner, title="Old unposted", captured=_HOME_NOW - timedelta(days=9))
    with Session(engine) as s:
        s.add(ClipEditRequest(clip_id=failed, original_filename="Failed.mp4", source="web",
                              status=EditStatus.FAILED, error="The DGX was busy."))
        for cid in (unposted, stale):
            s.add(Export(clip_id=cid, target="slack", status=ExportStatus.DM_SENT))
        s.commit()

    waiting = _home(engine)["waiting"]

    assert [(w["title"], w["post"]) for w in waiting] == [
        ("Unposted", True), ("Failed", False), ("Proposal", False)]
    assert waiting[1]["state"] == "Your edit failed: The DGX was busy."
    assert waiting[2]["state"].startswith("Trim to 0:35–0:45?")
    blocks = export_slack.build_home_view(_home(engine))["blocks"]
    posts = [e for b in blocks if b["type"] == "actions" for e in b["elements"]
             if e["action_id"] == export_slack.HOME_POST_ACTION_ID]
    assert [json.loads(p["value"]) for p in posts] == [
        {"clip_id": unposted, "original_filename": "Unposted.mp4"}]
    assert stale not in {w["clip_id"] for w in waiting}
    assert proposal in {w["clip_id"] for w in waiting}


def test_home_says_when_nothing_is_waiting(db, home_now):
    engine, _clip_id = db
    text = str(export_slack.build_home_view(_home(engine)))
    assert "Nothing waiting on you." in text


def test_home_buckets_clips_per_week_with_empty_weeks(db, home_now):
    engine, clip_id = db  # the fixture clip (Aug 2026) is older than the 8 weeks shown
    owner = _owner_id(engine, clip_id)
    for captured in (datetime(2026, 11, 10, 3), datetime(2026, 11, 3), datetime(2026, 11, 8, 23)):
        _home_clip(engine, owner, title=f"c{captured:%d%H}", captured=captured)

    data = _home(engine)

    # WolfRunner's zone is America/Los_Angeles: Nov 10 03:00 UTC is Nov 9 local.
    assert data["weeks"] == [("Sep 21", 0), ("Sep 28", 0), ("Oct 5", 0), ("Oct 12", 0),
                             ("Oct 19", 0), ("Oct 26", 0), ("Nov 2", 2), ("Nov 9", 1)]
    chart = next(b for b in export_slack.build_home_view(data)["blocks"]
                 if b["type"] == "data_visualization")
    assert chart["chart"]["type"] == "bar"
    assert chart["chart"]["axis_config"]["categories"] == [w for w, _n in data["weeks"]]
    assert data["totals"]["clips"] == 4


def test_home_skips_the_chart_for_a_player_with_no_clips(db):
    engine, clip_id = db
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.published_at = None
        s.add(clip)
        s.commit()

    blocks = export_slack.build_home_view(_home(engine))["blocks"]

    assert all(b["type"] != "data_visualization" for b in blocks)


def test_home_totals_count_game_channel_posts_and_bros_sends_apart(db):
    engine, clip_id = db
    with Session(engine) as s:
        s.add(Export(clip_id=clip_id, target="slack", status=ExportStatus.POSTED))
        s.add(Export(clip_id=clip_id, target=export_slack.BROS_TARGET, status=ExportStatus.POSTED))
        s.commit()

    assert export_slack.BROS_TARGET == "slack:bros"
    default_data = _home(engine)
    assert default_data["totals"] == {"clips": 1, "posted": 1, "bros": 1}
    assert "1 sent to the shared channel" in str(export_slack.build_home_view(default_data))
    custom = CONFIGURED.model_copy(update={"slack_bros_label": "#crew"})
    assert "1 sent to #crew" in str(export_slack.build_home_view(_home(engine, settings=custom), settings=custom))


_EMBED_SECRET = "s" * 40


def _home_poster_settings(tmp_path, *, embed: bool = True) -> Settings:
    return _poster_settings(tmp_path).model_copy(update={
        "public_embed_enabled": embed, "public_embed_secret": _EMBED_SECRET})


def test_home_card_hero_is_a_poster_scoped_signed_link(db, tmp_path):
    from urllib.parse import parse_qs, urlparse

    from squadcam_backend import public_embed

    engine, clip_id = db
    poster = tmp_path / "p.jpg"
    poster.write_bytes(b"jpeg")
    _set_poster(engine, clip_id, poster)
    client = _poster_client()

    export_slack.publish_home("U0DEVON", client=client, settings=_home_poster_settings(tmp_path))

    client.views_publish.assert_called_once()
    client.files_upload_v2.assert_not_called()
    card = next(b for b in _published_view(client)["blocks"] if b["type"] == "card")
    hero = card["hero_image"]
    assert hero["type"] == "image" and hero["alt_text"] == "Clip poster" and "slack_file" not in hero
    url = urlparse(hero["image_url"])
    assert (url.scheme, url.netloc, url.path) == ("https", "squadcam.test", f"/s/poster/{clip_id}")
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert public_embed.verify(str(clip_id), q["e"], q["t"], _EMBED_SECRET, scope=public_embed.SCOPE_POSTER)
    assert not public_embed.verify(str(clip_id), q["e"], q["t"], _EMBED_SECRET)  # never an embed link


def test_home_card_has_no_hero_while_the_public_embed_is_off(db, tmp_path):
    engine, clip_id = db
    poster = tmp_path / "p.jpg"
    poster.write_bytes(b"jpeg")
    _set_poster(engine, clip_id, poster)
    client = _poster_client()

    export_slack.publish_home("U0DEVON", client=client, settings=_home_poster_settings(tmp_path, embed=False))

    client.views_publish.assert_called_once()
    client.files_upload_v2.assert_not_called()
    assert "hero_image" not in str(_published_view(client))


def test_home_card_has_no_hero_without_a_thumbnail(db, tmp_path):
    engine, _clip_id = db
    data = _home(engine, settings=_home_poster_settings(tmp_path))
    assert [c["image_url"] for c in data["recent"]] == [None]


def test_home_publish_failure_never_raises(db, caplog):
    client = _mock_client()
    client.views_publish.side_effect = _slack_error("not_enabled")

    export_slack.publish_home("U0DEVON", client=client, settings=CONFIGURED)

    assert "publish_home" in caplog.text


def _home_post_body(clip_id: int, user: str) -> dict:
    return {"type": "block_actions", "user": {"id": user}, "container": {"type": "view"},
            "actions": [{"action_id": export_slack.HOME_POST_ACTION_ID, "value": json.dumps(
                {"clip_id": clip_id, "original_filename": "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"})}]}


@pytest.mark.parametrize(("user", "posts"), [("U0DEVON", True), ("U0STRANGER", False)])
def test_home_post_is_owner_checked_and_republishes(db, monkeypatch, user, posts):
    _engine, clip_id = db
    post = MagicMock(return_value=[clip_id])
    publish = MagicMock()
    monkeypatch.setattr(export_slack, "post_and_refresh", post)
    monkeypatch.setattr(export_slack, "publish_home", publish)

    asyncio.run(export_slack._handle_home_post(body=_home_post_body(clip_id, user), client=AsyncMock(),
                                               settings=CONFIGURED))

    assert post.called is posts
    publish.assert_called_once_with(user, settings=CONFIGURED)


def _worst_case_home() -> dict:
    return {
        "linked": True, "gamertag": "WolfRunner",
        "waiting": [{"clip_id": i, "title": "T" * 400, "state": "S & <x> " * 200, "post": True,
                     "original_filename": "f" * 200, "link": _LINK} for i in range(5)],
        "recent": [{"clip_id": i, "title": "T" * 400, "subtitle": "G" * 300, "caption": "C & " * 2000,
                    "link": _LINK, "image_url": f"https://squadcam.test/s/poster/{i + 1}?e=1800086400&t={'A' * 43}"}
                   for i in range(5)],
        "weeks": [(f"Nov {d}", d) for d in range(1, 9)],
        "totals": {"clips": 9999, "posted": 9999, "bros": 9999},
    }


HOME_VIEWS: dict[str, dict] = {
    "worst_case": export_slack.build_home_view(_worst_case_home()),
    "unlinked": export_slack.build_home_view({"linked": False, "owner_slack_user_id": "U0OWNER01"}),
    "empty": export_slack.build_home_view({"linked": True, "gamertag": "x", "waiting": [], "recent": [],
                                           "weeks": [], "totals": {"clips": 0, "posted": 0, "bros": 0}}),
}


@pytest.mark.parametrize("name", list(HOME_VIEWS))
def test_home_view_stays_within_slacks_limits(name):
    blocks = HOME_VIEWS[name]["blocks"]

    assert len(blocks) <= 100
    for block in blocks:
        kind = block["type"]
        if kind == "header":
            assert len(block["text"]["text"]) <= 150
        if kind == "section":
            assert len(block["text"]["text"]) <= 3000
        if kind == "card":
            for key, limit in (("title", 150), ("subtitle", 150), ("body", 200), ("subtext", 200)):
                assert len(block.get(key, {}).get("text", "")) <= limit
            assert len(block.get("actions", [])) <= 3
        if kind == "actions":
            assert len(block["elements"]) <= 25
        if kind == "data_visualization":
            assert len(block["title"]) <= 50
            series = block["chart"]["series"]
            assert all(len(p["label"]) <= 20 for p in series[0]["data"]) and len(series[0]["data"]) <= 20
    assert sum(b["type"] == "data_visualization" for b in blocks) <= 2


@pytest.mark.skipif(not os.environ.get("SQUADCAM_SLACK_VALIDATE_TOKEN"),
                    reason="set SQUADCAM_SLACK_VALIDATE_TOKEN to check the views against Slack's blocks.validate")
@pytest.mark.parametrize("name", list(HOME_VIEWS))
def test_home_view_passes_slack_blocks_validate(name):
    # A view validates through blocks.validate's `view` argument (one of blocks,
    # message or view); see test_rich_card_passes_slack_blocks_validate.
    from slack_sdk import WebClient

    client = WebClient(token=os.environ["SQUADCAM_SLACK_VALIDATE_TOKEN"])
    resp = client.api_call("blocks.validate", params={"view": json.dumps(HOME_VIEWS[name])})
    assert resp["ok"], resp.data
