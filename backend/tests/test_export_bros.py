"""Shared-channel send tests (docs/complete/shared-channel-send-button-2026-10.md) — the second Slack target, with
the Slack client mocked.

Covers: the DM card's button and its states; a send uploads to the configured
channel on its own `slack:bros` export row and never reads as posted to the game
channel; a failed upload is recorded FAILED with no text-card fallback; a partially
sent co-op group retries only the missing angle, from any angle's button; the send
lock; the DM handler's replies; the web route's status codes; and the Post
button giving way to a "Posted to …" line once a clip is posted (with the card
refreshed after the click).
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from unittest.mock import AsyncMock

import pytest
from conftest import not_none
from fastapi import HTTPException
from sqlmodel import Session, select
from test_export_slack import _add_coop_partner, _mock_client, _set_rendition
from test_export_slack import db as _slack_db  # noqa: F401 — used as a fixture below

from squadcam_backend import app as app_module
from squadcam_backend import export_slack
from squadcam_backend.app import export_clip_bros, me
from squadcam_backend.config import Settings
from squadcam_backend.export_slack import (
    BROS_ACTION_ID,
    BROS_TARGET,
    DELETE_ACTION_ID,
    INSTRUCT_ACTION_ID,
    POST_ACTION_ID,
    _bros_button_text,
    _bros_status_line,
    _handle_bros_action,
    _render_dm_card,
    is_posted,
    post_clip_to_channel,
    send_to_bros,
)
from squadcam_backend.models import Clip, Export, ExportStatus, User

BROS = Settings(
    slack_bot_token="xoxb-test",
    slack_app_token="xapp-test",
    slack_channel="#kill-feed",
    slack_bros_channel="C0BROS",
    slack_bros_label="#crew",
    slack_upload_settle_s=0.0,
    base_url="https://squadcam.test",
)
NO_BROS = BROS.model_copy(update={"slack_bros_channel": None})
DEFAULT_LABEL_BROS = Settings(
    slack_bot_token="xoxb-test",
    slack_app_token="xapp-test",
    slack_channel="#kill-feed",
    slack_bros_channel="C0BROS",
    slack_upload_settle_s=0.0,
    base_url="https://squadcam.test",
)
FILENAME = "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"


@pytest.fixture(name="db")
def _db(request):
    """test_export_slack's seeded DB (one Slack-mapped owner, one READY clip)."""
    return request.getfixturevalue("_slack_db")


def _bros_row(engine, clip_id: int) -> Export | None:
    with Session(engine) as s:
        return s.exec(
            select(Export).where(Export.clip_id == clip_id, Export.target == BROS_TARGET)
        ).first()


def _card(engine, clip_id: int, settings: Settings) -> list[dict]:
    with Session(engine) as s:
        blocks, _text = _render_dm_card(s, not_none(s.get(Clip, clip_id)), settings)
    return blocks


def _actions(blocks: list[dict]) -> list[dict]:
    return next(b for b in blocks if b["type"] == "actions")["elements"]


def _contexts(blocks: list[dict]) -> list[str]:
    return [b["elements"][0]["text"] for b in blocks if b["type"] == "context"]


# --- DM card -------------------------------------------------------------------


def test_card_has_no_bros_button_when_the_channel_is_unset(db):
    engine, clip_id = db
    elements = _actions(_card(engine, clip_id, NO_BROS))
    assert [e["action_id"] for e in elements] == [POST_ACTION_ID, DELETE_ACTION_ID, INSTRUCT_ACTION_ID]


def test_card_appends_the_bros_button_after_reanalyze(db):
    engine, clip_id = db
    elements = _actions(_card(engine, clip_id, BROS))
    assert [e["action_id"] for e in elements] == [
        POST_ACTION_ID, DELETE_ACTION_ID, INSTRUCT_ACTION_ID, BROS_ACTION_ID,
    ]
    bros = elements[3]
    assert bros["text"]["text"] == "Send to #crew"
    # The Delete button's rowid-reuse guard rides in the value.
    assert json.loads(bros["value"]) == {"clip_id": clip_id, "original_filename": FILENAME}


def test_card_swaps_the_button_for_a_context_line_once_sent(db, tmp_path):
    engine, clip_id = db
    _set_rendition(engine, clip_id, tmp_path / "r.mp4")
    (tmp_path / "r.mp4").write_bytes(b"fake")
    post_clip_to_channel(clip_id, target=BROS_TARGET, client=_mock_client(), settings=BROS)

    blocks = _card(engine, clip_id, BROS)
    assert BROS_ACTION_ID not in [e["action_id"] for e in _actions(blocks)]
    assert "Sent to #crew" in _contexts(blocks)


@pytest.mark.parametrize(
    ("bros", "button", "line"),
    [
        ({"total": 1, "sent": 0, "stale": False}, "Send to #crew", None),
        ({"total": 2, "sent": 0, "stale": False}, "Send 2 angles to #crew", None),
        ({"total": 2, "sent": 1, "stale": False}, "Send the rest to #crew",
         "Sent 1 of 2 angles to #crew"),
        ({"total": 2, "sent": 2, "stale": False}, None, "Sent to #crew"),
        ({"total": 1, "sent": 0, "stale": True}, "Send again to #crew", None),
    ],
)
def test_bros_card_states(bros, button, line):
    assert _bros_button_text(bros, BROS) == button
    assert _bros_status_line(bros, BROS) == line


def test_bros_label_defaults_to_the_shared_channel(db):
    _engine, clip_id = db
    assert BROS_TARGET == "slack:bros"
    assert DEFAULT_LABEL_BROS.slack_bros_label == "the shared channel"
    assert _bros_button_text({"total": 1, "sent": 0, "stale": False}, DEFAULT_LABEL_BROS) == (
        "Send to the shared channel"
    )
    assert _bros_status_line({"total": 1, "sent": 1, "stale": False}, DEFAULT_LABEL_BROS) == (
        "Sent to the shared channel"
    )
    unconfigured = DEFAULT_LABEL_BROS.model_copy(update={"slack_bros_channel": None})
    assert send_to_bros(clip_id, client=_mock_client(), settings=unconfigured).message == (
        "Sending to the shared channel isn't set up."
    )


# --- send path -----------------------------------------------------------------


def test_solo_send_uploads_to_the_bros_channel_on_its_own_row(db, tmp_path):
    engine, clip_id = db
    (tmp_path / "r.mp4").write_bytes(b"fake")
    _set_rendition(engine, clip_id, tmp_path / "r.mp4")
    client = _mock_client()

    sent = post_clip_to_channel(clip_id, target=BROS_TARGET, client=client, settings=BROS)

    assert sent == [clip_id]
    assert client.files_upload_v2.call_args.kwargs["channel"] == "C0BROS"
    row = not_none(_bros_row(engine, clip_id))
    assert row.status == ExportStatus.POSTED
    assert row.channel == "C0BROS"
    with Session(engine) as s:
        # A send to the shared channel never reads as posted to the game channel.
        assert not is_posted(s, clip_id)
        assert is_posted(s, clip_id, BROS_TARGET)


def test_a_second_send_reports_already_sent_and_uploads_nothing(db, tmp_path):
    engine, clip_id = db
    (tmp_path / "r.mp4").write_bytes(b"fake")
    _set_rendition(engine, clip_id, tmp_path / "r.mp4")
    client = _mock_client()
    send_to_bros(clip_id, client=client, settings=BROS)
    client.files_upload_v2.reset_mock()

    result = send_to_bros(clip_id, client=client, settings=BROS)

    assert result.status == "already_sent"
    client.files_upload_v2.assert_not_called()


def test_a_failed_upload_is_recorded_failed_with_no_text_card(db):
    engine, clip_id = db  # the fixture clip has no rendition file
    client = _mock_client()

    result = send_to_bros(clip_id, client=client, settings=BROS)

    assert result.status == "failed"
    assert clip_id in result.failed
    client.chat_postMessage.assert_not_called()  # no link-only fallback
    row = not_none(_bros_row(engine, clip_id))
    assert row.status == ExportStatus.FAILED
    assert row.error_detail and row.error_detail["type"] == "no_rendition"
    with Session(engine) as s:
        assert not is_posted(s, clip_id, BROS_TARGET)


def test_a_partial_group_retries_only_the_missing_angle_from_the_sent_one(db, tmp_path):
    engine, clip_id = db
    partner_id = _add_coop_partner(engine, clip_id, tmp_path)
    with Session(engine) as s:  # the partner's upload will fail: no rendition file
        partner = not_none(s.get(Clip, partner_id))
        partner.web_rendition_path = str(tmp_path / "missing.mp4")
        s.add(partner)
        s.commit()
    client = _mock_client()

    first = send_to_bros(clip_id, client=client, settings=BROS)
    assert first.status == "partial"
    assert first.sent_ids == [clip_id]
    assert list(first.failed) == [partner_id]

    (tmp_path / "missing.mp4").write_bytes(b"fake")
    client.files_upload_v2.reset_mock()
    # Retried from the angle that already went — Post's clicked-clip check would
    # have stopped here and stranded the partner.
    second = send_to_bros(clip_id, client=client, settings=BROS)

    assert second.status == "sent"
    assert client.files_upload_v2.call_count == 1
    assert client.files_upload_v2.call_args.kwargs["title"] == "redfox13's angle"
    assert not_none(_bros_row(engine, partner_id)).status == ExportStatus.POSTED


def test_a_failed_lead_angle_retries_with_the_group_copy(db, tmp_path):
    engine, clip_id = db
    partner_id = _add_coop_partner(engine, clip_id, tmp_path)
    (tmp_path / "primary.mp4").unlink()  # the lead (earliest capture) fails first
    client = _mock_client()
    first = send_to_bros(clip_id, client=client, settings=BROS)
    assert first.sent_ids == [partner_id]

    (tmp_path / "primary.mp4").write_bytes(b"fake")
    client.files_upload_v2.reset_mock()
    send_to_bros(partner_id, client=client, settings=BROS)

    retry = client.files_upload_v2.call_args.kwargs
    assert "initial_comment" not in retry  # the lead goes bare, with the group card under it
    card = client.chat_postMessage.call_args.kwargs
    assert card["channel"] == "C0BROS"
    assert card["blocks"][0]["type"] == "section" and "Angles:" in str(card["blocks"])  # compact, with Work Objects


def test_post_to_the_game_channel_is_unaffected_by_a_bros_send(db, tmp_path):
    engine, clip_id = db
    (tmp_path / "r.mp4").write_bytes(b"fake")
    _set_rendition(engine, clip_id, tmp_path / "r.mp4")
    client = _mock_client()
    send_to_bros(clip_id, client=client, settings=BROS)

    posted = post_clip_to_channel(clip_id, client=client, settings=BROS)

    assert posted == [clip_id]
    with Session(engine) as s:
        rows = s.exec(select(Export).where(Export.clip_id == clip_id)).all()
    assert {(r.target, r.status) for r in rows} == {
        ("slack", ExportStatus.POSTED), (BROS_TARGET, ExportStatus.POSTED),
    }


def test_post_keeps_its_text_card_fallback(db):
    _engine, clip_id = db  # no rendition: Post degrades to a text card, as before
    client = _mock_client()
    assert post_clip_to_channel(clip_id, client=client, settings=BROS) == [clip_id]
    client.chat_postMessage.assert_called_once()


def test_an_edit_in_progress_blocks_the_send(db, monkeypatch):
    _engine, clip_id = db
    from squadcam_backend import clip_edit

    blocker = type("Req", (), {"id": 7, "status": "queued"})()
    monkeypatch.setattr(clip_edit, "group_blocking_request", lambda *a, **k: blocker)
    monkeypatch.setattr(clip_edit, "blocking_detail", lambda b: "clip is being edited")
    client = _mock_client()

    result = send_to_bros(clip_id, client=client, settings=BROS)

    assert result.status == "blocked"
    client.files_upload_v2.assert_not_called()


def test_concurrent_sends_of_one_clip_upload_once(db, tmp_path):
    engine, clip_id = db
    (tmp_path / "r.mp4").write_bytes(b"fake")
    _set_rendition(engine, clip_id, tmp_path / "r.mp4")
    client = _mock_client()
    upload = client.files_upload_v2.return_value

    def slow_upload(**kwargs):
        time.sleep(0.2)  # the window a double-click lands in
        return upload

    client.files_upload_v2.side_effect = slow_upload
    threads = [
        threading.Thread(
            target=post_clip_to_channel,
            args=(clip_id,),
            kwargs={"target": BROS_TARGET, "client": client, "settings": BROS},
        )
        for _ in range(2)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert client.files_upload_v2.call_count == 1


def test_send_is_inert_without_the_channel(db):
    _engine, clip_id = db
    client = _mock_client()
    assert send_to_bros(clip_id, client=client, settings=NO_BROS).status == "unconfigured"
    assert post_clip_to_channel(clip_id, target=BROS_TARGET, client=client, settings=NO_BROS) == []
    client.files_upload_v2.assert_not_called()


# --- DM handler ----------------------------------------------------------------


def _bros_body(clip_id: int, original_filename: str) -> dict:
    return {
        "actions": [{"value": json.dumps({"clip_id": clip_id, "original_filename": original_filename})}],
        "user": {"id": "U0SOMEONE"},
    }


def test_handler_sends_and_replies(db, tmp_path, monkeypatch):
    engine, clip_id = db
    (tmp_path / "r.mp4").write_bytes(b"fake")
    _set_rendition(engine, clip_id, tmp_path / "r.mp4")
    monkeypatch.setattr(export_slack, "_web_client", lambda settings: _mock_client())
    respond = AsyncMock()

    asyncio.run(_handle_bros_action(body=_bros_body(clip_id, FILENAME), respond=respond, settings=BROS))

    replies = [c.args[0] for c in respond.call_args_list]
    assert replies == ["Sending to #crew…", "Sent the clip to #crew."]


def test_handler_refuses_a_card_whose_rowid_was_reused(db, monkeypatch):
    _engine, clip_id = db
    client = _mock_client()
    monkeypatch.setattr(export_slack, "_web_client", lambda settings: client)
    respond = AsyncMock()

    asyncio.run(_handle_bros_action(body=_bros_body(clip_id, "other.mp4"), respond=respond, settings=BROS))

    assert respond.call_args.args[0] == "This clip is no longer available."
    client.files_upload_v2.assert_not_called()


def test_handler_replies_on_a_malformed_body(db):
    respond = AsyncMock()
    asyncio.run(_handle_bros_action(body={"actions": []}, respond=respond, settings=BROS))
    assert respond.call_args.args[0] == "Sorry, that didn't reach #crew — try again."


# --- web route -----------------------------------------------------------------


@pytest.fixture
def web(db, monkeypatch):
    engine, clip_id = db
    monkeypatch.setattr(app_module, "engine", engine)
    client = _mock_client()
    monkeypatch.setattr(export_slack, "_web_client", lambda settings: client)
    with Session(engine) as s:
        user = not_none(s.exec(select(User)).first())
    return engine, clip_id, user, client


def test_web_send_reports_sent(web, tmp_path):
    engine, clip_id, user, _client = web
    (tmp_path / "r.mp4").write_bytes(b"fake")
    _set_rendition(engine, clip_id, tmp_path / "r.mp4")

    result = export_clip_bros(clip_id, user=user, settings=BROS)

    assert result["status"] == "sent"
    assert result["sent_ids"] == [clip_id]
    assert result["failed"] == []


def test_web_send_with_a_failed_upload_is_502(web):
    _engine, clip_id, user, _client = web
    with pytest.raises(HTTPException) as exc:
        export_clip_bros(clip_id, user=user, settings=BROS)
    assert exc.value.status_code == 502


def test_web_send_unknown_clip_is_404_and_unconfigured_is_503(web):
    _engine, clip_id, user, _client = web
    with pytest.raises(HTTPException) as exc:
        export_clip_bros(9999, user=user, settings=BROS)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        export_clip_bros(clip_id, user=user, settings=NO_BROS)
    assert exc.value.status_code == 503


def test_web_send_turns_a_slack_exception_into_502(web, monkeypatch):
    _engine, clip_id, user, _client = web
    monkeypatch.setattr(export_slack, "post_clip_to_channel", _raise_slack_down)

    with pytest.raises(HTTPException) as exc:
        export_clip_bros(clip_id, user=user, settings=BROS)

    assert exc.value.status_code == 502
    assert "Couldn't send to #crew" in exc.value.detail
    assert "slack is down" in exc.value.detail


def _raise_slack_down(*_a, **_k):
    raise RuntimeError("slack is down")


def test_me_reports_whether_bros_is_enabled(web):
    _engine, _clip_id, user, _client = web
    assert me(user=user, settings=BROS)["bros_enabled"] is True
    assert me(user=user, settings=BROS)["bros_label"] == "#crew"
    assert me(user=user, settings=NO_BROS)["bros_enabled"] is False
    assert me(user=user, settings=DEFAULT_LABEL_BROS)["bros_label"] == "the shared channel"


# --- Post label: a posted card says so (and refreshes after the click) ----------


def test_a_posted_card_says_where_instead_of_offering_post(db, tmp_path):
    engine, clip_id = db
    (tmp_path / "r.mp4").write_bytes(b"fake")
    _set_rendition(engine, clip_id, tmp_path / "r.mp4")
    post_clip_to_channel(clip_id, client=_mock_client(), settings=BROS)

    blocks = _card(engine, clip_id, BROS)

    assert POST_ACTION_ID not in [e["action_id"] for e in _actions(blocks)]
    assert "Posted to #kill-feed" in _contexts(blocks)  # a #name stays plain text


def test_a_posted_card_links_a_channel_id(db, tmp_path):
    engine, clip_id = db
    (tmp_path / "r.mp4").write_bytes(b"fake")
    _set_rendition(engine, clip_id, tmp_path / "r.mp4")
    post_clip_to_channel(clip_id, client=_mock_client(), settings=BROS.model_copy(update={"slack_channel": "C0GAME"}))
    assert "Posted to <#C0GAME>" in _contexts(_card(engine, clip_id, BROS))


def test_a_post_edited_since_still_offers_post_again(db, tmp_path):
    engine, clip_id = db
    from datetime import UTC, datetime

    (tmp_path / "r.mp4").write_bytes(b"fake")
    _set_rendition(engine, clip_id, tmp_path / "r.mp4")
    post_clip_to_channel(clip_id, client=_mock_client(), settings=BROS)
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.edited_at = datetime(2100, 1, 1, tzinfo=UTC)
        s.add(clip)
        s.commit()

    elements = _actions(_card(engine, clip_id, BROS))

    assert elements[0]["action_id"] == POST_ACTION_ID
    assert elements[0]["text"]["text"].startswith("Post again")


def test_post_and_refresh_updates_the_dm_card(db, tmp_path):
    from squadcam_backend.export_slack import post_and_refresh

    engine, clip_id = db
    (tmp_path / "r.mp4").write_bytes(b"fake")
    _set_rendition(engine, clip_id, tmp_path / "r.mp4")
    with Session(engine) as s:
        s.add(Export(clip_id=clip_id, target="slack", status=ExportStatus.DM_SENT, dm_message_ts="1700000000.000555"))
        s.commit()
    client = _mock_client()

    assert post_and_refresh(clip_id, client=client, settings=BROS) == [clip_id]

    update = client.chat_update.call_args.kwargs
    assert update["ts"] == "1700000000.000555"
    assert "Posted to #kill-feed" in _contexts(update["blocks"])
    assert POST_ACTION_ID not in [e["action_id"] for e in _actions(update["blocks"])]


# --- the publish gate (auto-editor 8.3) ------------------------------------------


def _unpublish(engine, clip_id: int) -> None:
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.published_at = None
        s.add(clip)
        s.commit()


def test_an_unpublished_partner_is_left_out_of_the_card_post_and_send(db, tmp_path):
    # The partner is still being analyzed: the published angle's card counts one
    # angle, and Post and the shared channel upload only it (D1, Q2).
    engine, clip_id = db
    partner_id = _add_coop_partner(engine, clip_id, tmp_path)
    _unpublish(engine, partner_id)

    post = next(e for e in _actions(_card(engine, clip_id, BROS))
                if e["action_id"] == POST_ACTION_ID)
    assert "angles" not in post["text"]["text"]

    client = _mock_client()
    assert post_clip_to_channel(clip_id, client=client, settings=BROS) == [clip_id]
    assert client.files_upload_v2.call_count == 1
    sent = send_to_bros(clip_id, client=client, settings=BROS)
    assert sent.sent_ids == [clip_id]
    assert _bros_row(engine, partner_id) is None


def test_an_unpublished_clip_is_never_posted_or_sent(db, tmp_path):
    engine, clip_id = db
    (tmp_path / "r.mp4").write_bytes(b"fake")
    _set_rendition(engine, clip_id, tmp_path / "r.mp4")
    _unpublish(engine, clip_id)
    client = _mock_client()

    assert post_clip_to_channel(clip_id, client=client, settings=BROS) == []
    assert send_to_bros(clip_id, client=client, settings=BROS).status == "not_found"
    client.files_upload_v2.assert_not_called()
