"""API tests for the manual-post endpoint and the `posted` feed field (R6).

Calls the route functions directly against an in-memory StaticPool engine — the
same no-TestClient style as test_auth.py / test_export_slack.py (a style choice;
httpx is only a transitive dependency). The Slack `WebClient` is mocked at `export_slack._web_client`, so the
real `post_clip_to_channel` runs end-to-end without touching Slack.

Auth gating is asserted structurally (the route declares `current_user`), because
without a TestClient there is no request to send header-less.
"""

from __future__ import annotations

import asyncio
import errno
import logging
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest
from conftest import not_none
from fastapi import BackgroundTasks, HTTPException
from fastapi.routing import APIRoute
from pydantic import ValidationError
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select
from starlette.routing import Match

from squadcam_backend import app as app_module
from squadcam_backend import clip_delete, clip_edit, export_slack
from squadcam_backend.app import (
    ClipUpdate,
    app,
    clip_detail,
    clip_original,
    clip_page,
    clip_rendition,
    clip_thumbnail,
    delete_clip,
    export_clip,
    export_clip_bros,
    feed,
    game_cover,
    games_list,
    update_clip,
)
from squadcam_backend.auth import current_user
from squadcam_backend.config import Settings
from squadcam_backend.models import (
    Clip,
    ClipStatus,
    CoopGroup,
    Export,
    ExportStatus,
    Game,
    TimeSource,
    User,
    utcnow,
)

CONFIGURED = Settings(
    slack_bot_token="xoxb-test",
    slack_app_token="xapp-test",
    slack_channel="#kill-feed",
    base_url="https://squadcam.test",
)
UNCONFIGURED = Settings(slack_bot_token=None, slack_app_token=None, slack_channel=None)


def _api_routes() -> list[APIRoute]:
    """`app.routes` is typed `list[BaseRoute]` (Starlette's base); every route this
    app declares is really an `APIRoute` (FastAPI's subclass with `.methods` and
    `.dependant`), so this cast just tells ty what's already true at runtime.
    """

    return cast(list[APIRoute], app.routes)


@pytest.fixture
def db(monkeypatch):
    """One owner + one ready clip; both app.py's and export_slack's engines point here."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        owner = User(
            gamertag="WolfRunner",
            real_name="Devon",
            tz="America/Los_Angeles",
            resilio_folder="Devon",
            login="dpeet@github",
            slack_user_id="U0DEVON",
        )
        s.add(owner)
        s.add(Game(name="Battlefield 6", aliases=["Battlefield 6", "BF6"]))
        s.commit()
        s.refresh(owner)
        game = not_none(s.exec(select(Game)).first())
        clip = Clip(
            owner_user_id=not_none(owner.id),
            game_id=game.id,
            original_filename="Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4",
            original_path="/drop/Devon/clip.mp4",
            status=ClipStatus.READY, published_at=utcnow(),
        )
        s.add(clip)
        s.commit()
        s.refresh(clip)
        clip_id, owner_id = clip.id, owner.id
    monkeypatch.setattr(app_module, "engine", engine)
    monkeypatch.setattr(export_slack, "engine", engine)
    # delete_clip_core opens its own Session(clip_delete.engine) — without this the
    # web-delete tests below would hit the LIVE DB (todo 4.2).
    monkeypatch.setattr(clip_delete, "engine", engine)
    return engine, clip_id, owner_id


@pytest.fixture
def slack_client(monkeypatch):
    """Mock WebClient wired in where post_clip_to_channel builds its own."""
    from unittest.mock import MagicMock

    client = MagicMock()
    client.conversations_open.return_value = {"channel": {"id": "D0DEVON"}}
    client.chat_postMessage.return_value = {"ts": "1700000000.000100"}
    client.conversations_list.return_value = {
        "channels": [{"id": "C999", "name": "kill-feed"}],
    }
    client.files_upload_v2.return_value = {
        "files": [{
            "id": "F0CLIP",
            "shares": {"public": {"C999": [{"ts": "1700000000.000100"}]}},
        }],
    }
    monkeypatch.setattr(export_slack, "_web_client", lambda settings: client)
    return client


def _owner(engine, owner_id: int) -> User:
    with Session(engine) as s:
        return not_none(s.get(User, owner_id))


# --- POST /api/clips/{id}/export ---------------------------------------------


def test_export_posts_the_clip_and_reports_posted(db, slack_client):
    engine, clip_id, owner_id = db

    result = export_clip(clip_id, user=_owner(engine, owner_id), settings=CONFIGURED)

    assert result == {"ok": True, "status": "posted", "posted_ids": [clip_id]}
    assert slack_client.chat_postMessage.call_args.kwargs["channel"] == "#kill-feed"
    with Session(engine) as s:
        export = s.exec(select(Export).where(Export.clip_id == clip_id)).one()
    assert export.status == ExportStatus.POSTED
    assert export.posted_at is not None


def test_export_of_an_already_posted_clip_does_not_repost(db, slack_client):
    engine, clip_id, owner_id = db
    with Session(engine) as s:
        s.add(Export(clip_id=clip_id, target="slack", status=ExportStatus.POSTED))
        s.commit()

    result = export_clip(clip_id, user=_owner(engine, owner_id), settings=CONFIGURED)

    assert result == {"ok": True, "status": "already_posted", "posted_ids": [clip_id]}
    slack_client.chat_postMessage.assert_not_called()


def test_export_unknown_clip_is_404(db, slack_client):
    engine, _clip_id, owner_id = db
    with pytest.raises(HTTPException) as exc:
        export_clip(9999, user=_owner(engine, owner_id), settings=CONFIGURED)
    assert exc.value.status_code == 404
    slack_client.chat_postMessage.assert_not_called()


@pytest.mark.parametrize(
    "status", [ClipStatus.QUEUED, ClipStatus.PROCESSING, ClipStatus.FAILED]
)
def test_export_of_a_clip_that_is_not_ready_is_409(db, slack_client, status):
    engine, clip_id, owner_id = db
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.status = status
        s.add(clip)
        s.commit()

    with pytest.raises(HTTPException) as exc:
        export_clip(clip_id, user=_owner(engine, owner_id), settings=CONFIGURED)
    assert exc.value.status_code == 409
    slack_client.chat_postMessage.assert_not_called()


def test_export_without_slack_configured_is_503(db, slack_client):
    engine, clip_id, owner_id = db

    with pytest.raises(HTTPException) as exc:
        export_clip(clip_id, user=_owner(engine, owner_id), settings=UNCONFIGURED)
    assert exc.value.status_code == 503
    slack_client.chat_postMessage.assert_not_called()
    with Session(engine) as s:
        assert s.exec(select(Export)).first() is None  # no half-written export row


def test_export_route_requires_an_identity():
    """The route declares `current_user`, so an unauthenticated request 401s (R11)."""
    route = next(
        r
        for r in _api_routes()
        if getattr(r, "path", None) == "/api/clips/{clip_id}/export"
        and "POST" in not_none(r.methods)
    )
    calls = {d.call for d in route.dependant.dependencies}
    assert current_user in calls
    # Playback media (rendition + thumbnail) stays unauthenticated for Range
    # seeking and future public share links. The original capture is not.
    rendition = next(
        r
        for r in _api_routes()
        if getattr(r, "path", None) == "/api/clips/{clip_id}/rendition"
    )
    assert current_user not in {d.call for d in rendition.dependant.dependencies}


def test_original_route_requires_an_identity():
    """Originals are the capture file (often HEVC/HDR) — not the public-safe
    720p H.264 rendition — so the route declares `current_user`."""
    route = next(
        r
        for r in _api_routes()
        if getattr(r, "path", None) == "/api/clips/{clip_id}/original"
    )
    assert current_user in {d.call for d in route.dependant.dependencies}


def test_clip_detail_includes_original_download(db):
    _engine, clip_id, _owner_id = db
    detail = clip_detail(clip_id)
    assert detail["original_url"] == f"/api/clips/{clip_id}/original"
    assert (
        detail["original_filename"] == "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"
    )


def test_clip_original_serves_the_capture(db, tmp_path):
    engine, clip_id, owner_id = db
    src = tmp_path / "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"
    src.write_bytes(b"fake-hevc")
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.original_path = str(src)
        s.add(clip)
        s.commit()

    resp = clip_original(clip_id, _user=_owner(engine, owner_id))
    assert resp.media_type == "video/mp4"
    assert Path(resp.path).read_bytes() == b"fake-hevc"
    disposition = resp.headers.get("content-disposition", "").lower()
    assert "attachment" in disposition
    assert "battlefield%206%202026.08.21%20-%2021.22.04.01.dvr.mp4" in disposition


def test_clip_original_404_when_file_missing(db):
    engine, clip_id, owner_id = db
    with pytest.raises(HTTPException) as exc:
        clip_original(clip_id, _user=_owner(engine, owner_id))
    assert exc.value.status_code == 404


# --- media cache-busting (clip-reanalyze 1.7) -----------------------------------


def _set_media(engine, clip_id: int, *, rendition, thumbnail) -> None:
    with Session(engine) as s:
        clip = s.get(Clip, clip_id)
        assert clip is not None
        clip.web_rendition_path = str(rendition)
        clip.thumbnail_path = str(thumbnail)
        s.add(clip)
        s.commit()


def test_media_urls_carry_the_file_mtime_as_a_version(db, tmp_path):
    import os

    engine, clip_id, _owner_id = db
    rendition = tmp_path / "r.mp4"; rendition.write_bytes(b"v")
    thumbnail = tmp_path / "t.jpg"; thumbnail.write_bytes(b"t")
    os.utime(rendition, (1_700_000_000, 1_700_000_000))
    os.utime(thumbnail, (1_700_000_123, 1_700_000_123))
    _set_media(engine, clip_id, rendition=rendition, thumbnail=thumbnail)

    item = clip_detail(clip_id)

    assert item["rendition_url"] == f"/api/clips/{clip_id}/rendition?v=1700000000"
    assert item["thumbnail_url"] == f"/api/clips/{clip_id}/thumbnail?v=1700000123"


def test_media_urls_are_bare_when_the_file_is_missing(db, tmp_path):
    engine, clip_id, _owner_id = db
    _set_media(engine, clip_id, rendition=tmp_path / "gone.mp4", thumbnail=tmp_path / "gone.jpg")

    item = clip_detail(clip_id)

    assert item["rendition_url"] == f"/api/clips/{clip_id}/rendition"
    assert item["thumbnail_url"] == f"/api/clips/{clip_id}/thumbnail"


def test_media_urls_stay_null_without_a_path(db):
    _engine, clip_id, _owner_id = db

    item = clip_detail(clip_id)

    assert item["rendition_url"] is None
    assert item["thumbnail_url"] is None


def test_coop_rail_media_urls_carry_the_version(db, tmp_path):
    import os

    engine, clip_id, _owner_id = db
    rendition = tmp_path / "p.mp4"; rendition.write_bytes(b"v")
    thumbnail = tmp_path / "p.jpg"; thumbnail.write_bytes(b"t")
    os.utime(rendition, (1_700_000_000, 1_700_000_000))
    os.utime(thumbnail, (1_700_000_000, 1_700_000_000))
    with Session(engine) as s:
        other_owner = User(gamertag="Atlas", real_name="Casey", tz="UTC", resilio_folder="atlas")
        s.add(other_owner)
        s.commit()
        s.refresh(other_owner)
        clip = s.get(Clip, clip_id)
        assert clip is not None and other_owner.id is not None
        clip.capture_time_utc = datetime(2026, 8, 22, 4, 0, 0)
        clip.duration_s = 30.0
        clip.time_source = TimeSource.FILENAME
        partner = Clip(
            owner_user_id=other_owner.id, game_id=clip.game_id, time_source=TimeSource.FILENAME,
            original_filename="p.mp4", original_path="/drop/Devon/p.mp4",
            capture_time_utc=datetime(2026, 8, 22, 4, 0, 10), duration_s=30.0,
            status=ClipStatus.READY, published_at=utcnow(),
            web_rendition_path=str(rendition), thumbnail_path=str(thumbnail),
        )
        s.add_all([clip, partner])
        s.commit()
        partner_id = partner.id

    coop = {c["id"]: c for c in clip_detail(clip_id)["coop"]}

    assert coop[partner_id]["rendition_url"] == f"/api/clips/{partner_id}/rendition?v=1700000000"
    assert coop[partner_id]["thumbnail_url"] == f"/api/clips/{partner_id}/thumbnail?v=1700000000"


# --- the `posted` field on feed + detail --------------------------------------


def test_feed_reports_posted_false_then_true(db, slack_client):
    engine, clip_id, owner_id = db

    assert [c["posted"] for c in feed()] == [False]

    export_clip(clip_id, user=_owner(engine, owner_id), settings=CONFIGURED)

    items = feed()
    assert [c["posted"] for c in items] == [True]
    assert items[0]["id"] == clip_id


def test_clip_detail_reports_posted(db):
    engine, clip_id, _owner_id = db
    assert clip_detail(clip_id)["posted"] is False

    with Session(engine) as s:
        s.add(Export(clip_id=clip_id, target="slack", status=ExportStatus.POSTED))
        s.commit()

    assert clip_detail(clip_id)["posted"] is True


def test_a_dm_sent_export_is_not_posted(db):
    # dm_sent means the owner was asked, not that it landed in the channel.
    engine, clip_id, _owner_id = db
    with Session(engine) as s:
        s.add(Export(clip_id=clip_id, target="slack", status=ExportStatus.DM_SENT))
        s.commit()

    assert clip_detail(clip_id)["posted"] is False


def test_clip_page_serves_index_html_when_dist_exists(tmp_path, monkeypatch):
    # C7: /clip/{id} is the standalone-page shell — it always serves the same
    # index.html regardless of clip_id (the frontend does its own client-side
    # routing), so this doesn't need the `db` fixture at all.
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html></html>")
    monkeypatch.setattr(app_module, "FRONTEND_DIST", dist)

    response = clip_page(42)

    assert response.path == dist / "index.html"


def test_clip_page_is_404_when_dist_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "FRONTEND_DIST", tmp_path / "no-dist")

    with pytest.raises(HTTPException) as exc:
        clip_page(42)

    assert exc.value.status_code == 404


def test_clip_page_route_only_matches_integer_ids():
    """The `:int` convertor (peer-review hardening) — a non-numeric segment
    must NOT match this route at all, so Starlette falls through to whatever's
    next (the StaticFiles mount's SPA fallback, or a plain 404 if dist is
    missing) instead of this route accepting it and pydantic bouncing it with
    a raw 422. In keeping with the suite's no-TestClient style, this checks
    route matching directly rather than an end-to-end response.
    """
    route = next(
        r for r in _api_routes() if getattr(r, "path", None) == "/clip/{clip_id:int}"
    )

    match, _ = route.matches({"type": "http", "method": "GET", "path": "/clip/42"})
    assert match is Match.FULL

    match, _ = route.matches({"type": "http", "method": "GET", "path": "/clip/abc"})
    assert match is Match.NONE


def test_feed_title_carries_game_and_capture_time(db):
    engine, clip_id, _owner_id = db
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.capture_time_utc = datetime(2026, 8, 22, 4, 22, 4, tzinfo=UTC)
        s.add(clip)
        s.commit()

    # Owner is America/Los_Angeles: 04:22 UTC is 21:22 the previous day.
    assert feed()[0]["title"] == "Battlefield 6 · Aug 21, 21:22"


def test_feed_title_prefers_the_stored_title_over_the_computed_one(db):
    # C6a: a titled clip's stored title wins, even though its computed title
    # (game + capture-time) would come out differently.
    engine, clip_id, _owner_id = db
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.title = "My best clip yet"
        s.add(clip)
        s.commit()

    assert feed()[0]["title"] == "My best clip yet"


def test_feed_dict_carries_caption_and_tags(db):
    engine, clip_id, _owner_id = db
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.caption = "Nice clutch"
        clip.tags = ["clutch"]
        clip.ai_tags = ["headshot"]
        s.add(clip)
        s.commit()

    item = feed()[0]
    assert item["caption"] == "Nice clutch"
    assert item["tags"] == ["clutch"]
    assert item["ai_tags"] == ["headshot"]


def test_feed_dict_carries_the_owner_user_id(db):
    # C6b: the frontend's "User" filter chips need an id to send back as
    # /api/feed's `user` param — gamertag alone can't round-trip.
    _engine, _clip_id, owner_id = db
    item = feed()[0]
    assert item["user_id"] == owner_id


def test_feed_dict_defaults_tags_to_an_empty_list(db):
    # A pre-C6a row (ALTER TABLE ADD COLUMN with no default) reads back as
    # None, not []; the feed dict must not leak that None to the frontend.
    engine, clip_id, _owner_id = db
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.tags = None  # ty: ignore[invalid-assignment]  # simulates the pre-C6a None the comment above describes
        clip.ai_tags = None  # ty: ignore[invalid-assignment]
        s.add(clip)
        s.commit()

    item = feed()[0]
    assert item["tags"] == []
    assert item["ai_tags"] == []


# --- PATCH /api/clips/{id} (C6a) ------------------------------------------------


def test_patch_updates_title_caption_and_tags(db):
    engine, clip_id, owner_id = db

    result = update_clip(
        clip_id,
        ClipUpdate(title="New title", caption="New caption", tags=["clutch", "ace"]),
        BackgroundTasks(),
        user=_owner(engine, owner_id),
    )

    assert result["title"] == "New title"
    assert result["caption"] == "New caption"
    assert result["tags"] == ["clutch", "ace"]
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
    assert clip.title == "New title"
    assert clip.caption == "New caption"
    assert clip.tags == ["clutch", "ace"]


def test_patch_only_applies_the_fields_that_were_sent(db):
    engine, clip_id, owner_id = db
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.title = "Original title"
        clip.caption = "Original caption"
        s.add(clip)
        s.commit()

    update_clip(clip_id, ClipUpdate(tags=["only-this"]), BackgroundTasks(), user=_owner(engine, owner_id))

    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
    assert clip.title == "Original title"
    assert clip.caption == "Original caption"
    assert clip.tags == ["only-this"]


def test_patch_never_touches_ai_tags(db):
    engine, clip_id, owner_id = db
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.ai_tags = ["detected-headshot"]
        s.add(clip)
        s.commit()

    update_clip(clip_id, ClipUpdate(tags=["user-tag"]), BackgroundTasks(), user=_owner(engine, owner_id))

    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
    assert clip.ai_tags == ["detected-headshot"]
    assert clip.tags == ["user-tag"]


def _scheduled(tasks: BackgroundTasks) -> list:
    return [t.func for t in tasks.tasks]


@pytest.mark.parametrize("body", [ClipUpdate(title="New title"), ClipUpdate(caption="New caption")])
def test_patch_of_title_or_caption_schedules_one_dm_card_refresh(db, monkeypatch, body):
    engine, clip_id, owner_id = db
    calls: list[int] = []

    def fake_refresh(cid, **_kw):
        calls.append(cid)
        return True

    monkeypatch.setattr(export_slack, "refresh_dm_card", fake_refresh)
    tasks = BackgroundTasks()

    update_clip(clip_id, body, tasks, user=_owner(engine, owner_id))

    assert len(tasks.tasks) == 1
    asyncio.run(tasks())
    assert calls == [clip_id]


def test_patch_of_tags_only_schedules_no_dm_card_refresh(db, monkeypatch):
    engine, clip_id, owner_id = db
    monkeypatch.setattr(export_slack, "refresh_dm_card", lambda *_a, **_k: True)
    tasks = BackgroundTasks()

    update_clip(clip_id, ClipUpdate(tags=["x"]), tasks, user=_owner(engine, owner_id))

    assert _scheduled(tasks) == []


def _group_with_copy(engine, clip_id: int) -> int:
    """Put the fixture clip in a persisted co-op group with synthesized copy."""
    with Session(engine) as s:
        clip = s.get(Clip, clip_id)
        assert clip is not None and clip.game_id is not None
        group = CoopGroup(
            game_id=clip.game_id, title="Group title", caption="Group caption",
            member_clip_ids=[clip_id], synthesized_at=datetime(2026, 9, 1),
        )
        s.add(group)
        s.commit()
        s.refresh(group)
        assert group.id is not None
        group_id = group.id
        clip.coop_group_id = group_id
        s.add(clip)
        s.commit()
        return group_id


def test_patch_title_on_an_unposted_groups_member_clears_the_cached_group_copy(db, monkeypatch):
    engine, clip_id, owner_id = db
    monkeypatch.setattr(export_slack, "refresh_dm_card", lambda *_a, **_k: True)
    group_id = _group_with_copy(engine, clip_id)

    update_clip(clip_id, ClipUpdate(title="Edited angle"), BackgroundTasks(), user=_owner(engine, owner_id))

    with Session(engine) as s:
        group = s.get(CoopGroup, group_id)
    assert group is not None
    assert (group.title, group.caption, group.synthesized_at) == (None, None, None)


def test_patch_title_on_a_posted_groups_member_keeps_the_group_copy(db, monkeypatch):
    engine, clip_id, owner_id = db
    monkeypatch.setattr(export_slack, "refresh_dm_card", lambda *_a, **_k: True)
    group_id = _group_with_copy(engine, clip_id)
    with Session(engine) as s:
        s.add(Export(clip_id=clip_id, target="slack", status=ExportStatus.POSTED))
        s.commit()

    update_clip(clip_id, ClipUpdate(title="Edited angle"), BackgroundTasks(), user=_owner(engine, owner_id))

    with Session(engine) as s:
        group = s.get(CoopGroup, group_id)
    assert group is not None
    assert group.title == "Group title"
    assert group.caption == "Group caption"


def test_patch_tags_on_an_unposted_groups_member_keeps_the_group_copy(db):
    engine, clip_id, owner_id = db
    group_id = _group_with_copy(engine, clip_id)

    update_clip(clip_id, ClipUpdate(tags=["x"]), BackgroundTasks(), user=_owner(engine, owner_id))

    with Session(engine) as s:
        group = s.get(CoopGroup, group_id)
    assert group is not None and group.title == "Group title"


def test_patch_unknown_clip_is_404(db):
    engine, _clip_id, owner_id = db
    with pytest.raises(HTTPException) as exc:
        update_clip(9999, ClipUpdate(title="x"), BackgroundTasks(), user=_owner(engine, owner_id))
    assert exc.value.status_code == 404


def test_patch_route_requires_an_identity():
    """The route declares `current_user`, so an unauthenticated request 401s (R11)."""
    route = next(
        r
        for r in _api_routes()
        if getattr(r, "path", None) == "/api/clips/{clip_id}" and "PATCH" in not_none(r.methods)
    )
    calls = {d.call for d in route.dependant.dependencies}
    assert current_user in calls


def test_patch_tags_rejects_a_non_list_value():
    with pytest.raises(ValidationError):
        ClipUpdate(tags="not-a-list")


def test_patch_tags_rejects_non_string_items():
    with pytest.raises(ValidationError):
        ClipUpdate(tags=[1, 2, 3])  # ty: ignore[invalid-argument-type]  # deliberately wrong item type, asserts pydantic rejects it


# --- GET /api/feed search + filters (C6a) ---------------------------------------


@pytest.fixture
def search_db(monkeypatch):
    """Two owners, two games, three ready clips spread across dates, for feed()
    search + filter coverage. clip c has no game and no title (the computed-title
    fallback path); clip b has no caption/tags (the None -> [] coercion path).
    """
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        devon = User(
            gamertag="WolfRunner",
            real_name="Devon",
            tz="America/Los_Angeles",
            resilio_folder="Devon",
        )
        casey = User(
            gamertag="Atlas",
            real_name="Casey",
            tz="America/Los_Angeles",
            resilio_folder="atlas",
        )
        s.add(devon)
        s.add(casey)
        bf6 = Game(name="Battlefield 6", aliases=["Battlefield 6", "BF6"])
        peak = Game(name="PEAK", aliases=["PEAK"])
        s.add(bf6)
        s.add(peak)
        s.commit()
        s.refresh(devon)
        s.refresh(casey)
        s.refresh(bf6)
        s.refresh(peak)

        clip_a = Clip(
            owner_user_id=not_none(devon.id),
            game_id=bf6.id,
            original_filename="Battlefield 6 2026.08.01 - 10.00.00.01.DVR.mp4",
            original_path="/drop/Devon/a.mp4",
            status=ClipStatus.READY, published_at=utcnow(),
            title="Clutch ace on Manifest",
            caption="Insane 1v3",
            tags=["ace", "clutch"],
            capture_time_utc=datetime(2026, 8, 1, 10, 0, 0, tzinfo=UTC),
        )
        clip_b = Clip(
            owner_user_id=not_none(casey.id),
            game_id=peak.id,
            original_filename="PEAK 2026.08.10 - 12.00.00.01.mp4",
            original_path="/drop/atlas/b.mp4",
            status=ClipStatus.READY, published_at=utcnow(),
            title="Summit run",
            capture_time_utc=datetime(2026, 8, 10, 12, 0, 0, tzinfo=UTC),
        )
        clip_c = Clip(
            owner_user_id=not_none(devon.id),
            game_id=None,
            original_filename="weird-capture.mp4",
            original_path="/drop/Devon/c.mp4",
            status=ClipStatus.READY, published_at=utcnow(),
            capture_time_utc=datetime(2026, 8, 20, 8, 0, 0, tzinfo=UTC),
        )
        s.add(clip_a)
        s.add(clip_b)
        s.add(clip_c)
        s.commit()
        s.refresh(clip_a)
        s.refresh(clip_b)
        s.refresh(clip_c)
        ids = {"a": clip_a.id, "b": clip_b.id, "c": clip_c.id}
        user_ids = {"devon": devon.id, "casey": casey.id}
        game_ids = {"bf6": bf6.id, "peak": peak.id}
    monkeypatch.setattr(app_module, "engine", engine)
    return engine, ids, user_ids, game_ids


def test_feed_q_matches_stored_title(search_db):
    _engine, ids, _users, _games = search_db
    assert [c["id"] for c in feed(q="clutch")] == [ids["a"]]


def test_feed_q_matches_caption(search_db):
    _engine, ids, _users, _games = search_db
    assert [c["id"] for c in feed(q="1v3")] == [ids["a"]]


def test_feed_q_matches_tags(search_db):
    _engine, ids, _users, _games = search_db
    assert [c["id"] for c in feed(q="ace")] == [ids["a"]]


def test_feed_q_matches_game_name(search_db):
    _engine, ids, _users, _games = search_db
    assert [c["id"] for c in feed(q="PEAK")] == [ids["b"]]


def test_feed_q_matches_original_filename(search_db):
    _engine, ids, _users, _games = search_db
    assert [c["id"] for c in feed(q="weird-capture")] == [ids["c"]]


def test_feed_q_is_case_insensitive(search_db):
    _engine, ids, _users, _games = search_db
    assert [c["id"] for c in feed(q="CLUTCH")] == [ids["a"]]


def test_feed_filters_by_game(search_db):
    _engine, ids, _users, games = search_db
    assert [c["id"] for c in feed(game=games["bf6"])] == [ids["a"]]


def test_feed_filters_by_user(search_db):
    _engine, ids, users, _games = search_db
    assert [c["id"] for c in feed(user=users["casey"])] == [ids["b"]]


def test_feed_filters_by_date_range(search_db):
    _engine, ids, _users, _games = search_db
    result = feed(
        date_from=datetime(2026, 8, 5, tzinfo=UTC),
        date_to=datetime(2026, 8, 15, tzinfo=UTC),
    )
    assert [c["id"] for c in result] == [ids["b"]]


def test_feed_filters_are_composable(search_db):
    _engine, ids, _users, games = search_db
    assert [c["id"] for c in feed(q="clutch", game=games["bf6"])] == [ids["a"]]
    assert feed(q="clutch", game=games["peak"]) == []


def test_feed_with_no_params_is_unchanged(search_db):
    _engine, ids, _users, _games = search_db
    # Reverse-chronological by capture time: c (Aug 20) > b (Aug 10) > a (Aug 1).
    assert [c["id"] for c in feed()] == [ids["c"], ids["b"], ids["a"]]


def test_feed_date_from_normalizes_a_tz_aware_boundary_to_naive_utc(db):
    # Peer review finding: capture_time_utc reads back naive from SQLite, so a
    # tz-aware date_from must be converted to naive UTC before comparison, not
    # compared as-is. -07:00 is Pacific summer time — 12:00:00-07:00 == 19:00:00Z.
    engine, clip_id, _owner_id = db
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.capture_time_utc = datetime(2026, 8, 22, 19, 0, 0, tzinfo=UTC)
        s.add(clip)
        s.commit()
    pdt = timezone(timedelta(hours=-7))

    # At the boundary (inclusive, >=): the clip still matches.
    at_boundary = feed(date_from=datetime(2026, 8, 22, 12, 0, 0, tzinfo=pdt))
    assert [c["id"] for c in at_boundary] == [clip_id]

    # One second past the boundary: the clip is now excluded.
    past_boundary = feed(date_from=datetime(2026, 8, 22, 12, 0, 1, tzinfo=pdt))
    assert past_boundary == []


def test_feed_date_to_is_an_exclusive_upper_bound(db):
    # Peer review finding: the frontend sends the *next* local midnight as
    # date_to, so a clip landing exactly on that instant belongs to the next
    # day, not the selected one — `<`, not `<=`.
    engine, clip_id, _owner_id = db
    boundary = datetime(2026, 8, 23, 0, 0, 0, tzinfo=UTC)
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.capture_time_utc = boundary
        s.add(clip)
        s.commit()

    assert feed(date_to=boundary) == []
    assert [c["id"] for c in feed(date_to=boundary + timedelta(seconds=1))] == [clip_id]


def test_feed_q_escapes_like_metacharacters(search_db):
    # Peer review finding: '%'/'_' in q must match literally, not act as LIKE
    # wildcards — "100%" must not match every clip.
    _engine, _ids, _users, _games = search_db
    assert feed(q="100%") == []


# --- GET /api/games + /api/games/{id}/cover (C6b) -------------------------------


def test_games_list_reports_id_name_and_cover_flag(search_db, tmp_path):
    _engine, _ids, _users, games = search_db
    settings = Settings(media_root=tmp_path / "media")

    result = games_list(settings=settings)

    by_id = {g["id"]: g for g in result}
    assert by_id[games["bf6"]] == {
        "id": games["bf6"],
        "name": "Battlefield 6",
        "cover": False,
    }
    assert by_id[games["peak"]] == {"id": games["peak"], "name": "PEAK", "cover": False}


def test_games_list_reports_cover_true_once_cached(search_db, tmp_path):
    _engine, _ids, _users, games = search_db
    settings = Settings(media_root=tmp_path / "media")
    cover_path = settings.media_root / "covers" / f"{games['bf6']}.png"
    cover_path.parent.mkdir(parents=True)
    cover_path.write_bytes(b"fake-png")

    result = games_list(settings=settings)

    by_id = {g["id"]: g for g in result}
    assert by_id[games["bf6"]]["cover"] is True


def test_game_cover_cache_hit_serves_the_cached_file_without_fetching(
    search_db, tmp_path
):
    # search_db already monkeypatches app_module.engine to the test DB.
    _engine, _ids, _users, games = search_db
    settings = Settings(media_root=tmp_path / "media", steamgriddb_key="test-key")
    cover_path = settings.media_root / "covers" / f"{games['bf6']}.png"
    cover_path.parent.mkdir(parents=True)
    cover_path.write_bytes(b"fake-png")

    with patch("squadcam_backend.covers.urllib.request.urlopen") as urlopen:
        response = game_cover(games["bf6"], settings=settings)

    assert response.path == cover_path
    urlopen.assert_not_called()


def test_game_cover_passes_the_games_steam_appid(search_db, tmp_path, monkeypatch):
    engine, _ids, _users, games = search_db
    with Session(engine) as s:
        peak = s.get(Game, games["peak"])
        assert peak is not None
        peak.steam_appid = 3527290
        s.add(peak)
        s.commit()
    settings = Settings(media_root=tmp_path / "media", steamgriddb_key="test-key")
    calls = []
    monkeypatch.setattr(app_module, "get_or_fetch_cover", lambda *a: calls.append(a))

    with pytest.raises(HTTPException):
        game_cover(games["peak"], settings=settings)

    assert calls == [(games["peak"], "PEAK", settings, 3527290)]


def test_game_cover_unset_key_is_404_and_does_not_fetch(search_db, tmp_path):
    _engine, _ids, _users, games = search_db
    settings = Settings(media_root=tmp_path / "media", steamgriddb_key=None)

    with (
        patch("squadcam_backend.covers.urllib.request.urlopen") as urlopen,
        pytest.raises(HTTPException) as exc,
    ):
        game_cover(games["bf6"], settings=settings)

    assert exc.value.status_code == 404
    urlopen.assert_not_called()


def test_game_cover_fetch_error_is_404_and_does_not_cache(search_db, tmp_path):
    _engine, _ids, _users, games = search_db
    settings = Settings(media_root=tmp_path / "media", steamgriddb_key="test-key")

    with (
        patch(
            "squadcam_backend.covers.urllib.request.urlopen",
            side_effect=TimeoutError("boom"),
        ),
        pytest.raises(HTTPException) as exc,
    ):
        game_cover(games["bf6"], settings=settings)

    assert exc.value.status_code == 404
    assert not (settings.media_root / "covers" / f"{games['bf6']}.png").is_file()


def test_game_cover_unknown_game_is_404(search_db, tmp_path):
    _engine, _ids, _users, _games = search_db
    settings = Settings(media_root=tmp_path / "media", steamgriddb_key="test-key")

    with pytest.raises(HTTPException) as exc:
        game_cover(999999, settings=settings)

    assert exc.value.status_code == 404
# --- DELETE /api/clips/{id} (clip-delete) ---------------------------------------


def _staged(engine, clip_id: int, tmp_path: Path):
    """Point the fixture clip at real files: source inside a scratch drop,
    rendition + thumbnail inside a scratch media root. Returns the matching
    Settings plus the three paths."""
    resilio, media = tmp_path / "resilio", tmp_path / "media"
    source = resilio / "Devon" / "Battlefield 6" / "clip.mp4"
    rendition = media / "renditions" / f"{clip_id}.mp4"
    thumbnail = media / "thumbnails" / f"{clip_id}.jpg"
    for path, data in ((source, b"source"), (rendition, b"rendition"), (thumbnail, b"thumb")):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.original_path = str(source)
        clip.web_rendition_path = str(rendition)
        clip.thumbnail_path = str(thumbnail)
        s.add(clip)
        s.commit()
    return Settings(resilio_root=resilio, media_root=media), source, rendition, thumbnail


def _filename(engine, clip_id: int) -> str:
    """The row's `original_filename` — the route takes it as a required query
    param and 409s on a mismatch (stale-tab guard against SQLite rowid reuse)."""
    with Session(engine) as s:
        return not_none(s.get(Clip, clip_id)).original_filename


def test_delete_removes_source_media_row_and_exports(db, tmp_path):
    engine, clip_id, owner_id = db
    settings, source, rendition, thumbnail = _staged(engine, clip_id, tmp_path)
    with Session(engine) as s:
        s.add(Export(clip_id=clip_id, target="slack", status=ExportStatus.DM_SENT))
        s.commit()

    response = delete_clip(clip_id, _filename(engine, clip_id), user=_owner(engine, owner_id), settings=settings)

    assert response.status_code == 204
    assert not source.exists()
    assert not rendition.exists()
    assert not thumbnail.exists()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is None
        assert s.exec(select(Export).where(Export.clip_id == clip_id)).first() is None
    assert feed() == []
    with pytest.raises(HTTPException) as exc:
        clip_detail(clip_id)
    assert exc.value.status_code == 404


def test_delete_also_removes_a_leftover_part_sibling(db, tmp_path):
    # A died-mid-encode .part is invisible to the app but still on the disk.
    engine, clip_id, owner_id = db
    settings, _source, rendition, _thumbnail = _staged(engine, clip_id, tmp_path)
    part = rendition.with_name(rendition.name + ".part")
    part.write_bytes(b"half an encode")

    delete_clip(clip_id, _filename(engine, clip_id), user=_owner(engine, owner_id), settings=settings)

    assert not part.exists()


def test_delete_changes_nothing_when_the_source_unlink_fails(db, tmp_path, monkeypatch):
    # EROFS/EPERM on the source: the row must survive, because a row deleted
    # while the source lives is re-ingested within SQUADCAM_SCAN_INTERVAL.
    engine, clip_id, owner_id = db
    settings, source, rendition, thumbnail = _staged(engine, clip_id, tmp_path)
    with Session(engine) as s:
        s.add(Export(clip_id=clip_id, target="slack", status=ExportStatus.POSTED))
        s.commit()
    real_unlink = Path.unlink

    def refuse_the_source(self, *args, **kwargs):
        if self == source:
            raise PermissionError(errno.EACCES, "read-only mount")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", refuse_the_source)

    with pytest.raises(HTTPException) as exc:
        delete_clip(clip_id, _filename(engine, clip_id), user=_owner(engine, owner_id), settings=settings)

    assert exc.value.status_code == 500
    assert source.exists() and rendition.exists() and thumbnail.exists()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None
        assert s.exec(select(Export).where(Export.clip_id == clip_id)).first() is not None


def test_delete_tolerates_a_source_that_is_already_gone(db, tmp_path):
    # Deleted on the capture PC first — the row and the media still go.
    engine, clip_id, owner_id = db
    settings, source, rendition, thumbnail = _staged(engine, clip_id, tmp_path)
    source.unlink()

    response = delete_clip(clip_id, _filename(engine, clip_id), user=_owner(engine, owner_id), settings=settings)

    assert response.status_code == 204
    assert not rendition.exists() and not thumbnail.exists()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is None


def _repoint_source(engine, clip_id: int, path) -> None:
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.original_path = str(path)
        s.add(clip)
        s.commit()


def test_delete_refuses_a_source_that_traverses_out_of_the_owner_folder(db, tmp_path):
    # `..` inside the owner's folder: only resolve() catches this, so a lexical
    # check would pass it. Containment is the owner's drop dir, not the data root.
    engine, clip_id, owner_id = db
    settings, source, rendition, thumbnail = _staged(engine, clip_id, tmp_path)
    outside = tmp_path / "resilio" / "other" / "x.mp4"
    outside.parent.mkdir(parents=True, exist_ok=True)
    outside.write_bytes(b"someone else's file")
    _repoint_source(engine, clip_id, tmp_path / "resilio" / "Devon" / ".." / "other" / "x.mp4")

    with pytest.raises(HTTPException) as exc:
        delete_clip(clip_id, _filename(engine, clip_id), user=_owner(engine, owner_id), settings=settings)

    assert exc.value.status_code == 500
    assert outside.exists() and source.exists()
    assert rendition.exists() and thumbnail.exists()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None


def test_delete_refuses_a_symlinked_source(db, tmp_path):
    # A `.mp4` symlink in the drop makes ingest store the TARGET as original_path,
    # so containment alone would happily unlink a file under media_root (or the
    # live DB). The symlink is refused before anything is touched.
    engine, clip_id, owner_id = db
    settings, source, rendition, thumbnail = _staged(engine, clip_id, tmp_path)
    target = tmp_path / "media" / "renditions" / "999.mp4"
    target.write_bytes(b"not a capture")
    link = source.with_name("link.mp4")
    link.symlink_to(target)
    _repoint_source(engine, clip_id, link)

    with pytest.raises(HTTPException) as exc:
        delete_clip(clip_id, _filename(engine, clip_id), user=_owner(engine, owner_id), settings=settings)

    assert exc.value.status_code == 500
    assert target.exists() and link.is_symlink()
    assert source.exists() and rendition.exists() and thumbnail.exists()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None


def test_delete_refuses_a_source_in_another_users_folder(db, tmp_path):
    # Under resilio_root but not under THIS clip owner's folder.
    engine, clip_id, owner_id = db
    settings, source, rendition, thumbnail = _staged(engine, clip_id, tmp_path)
    theirs = tmp_path / "resilio" / "Sam" / "Battlefield 6" / "clip.mp4"
    theirs.parent.mkdir(parents=True, exist_ok=True)
    theirs.write_bytes(b"sam's capture")
    _repoint_source(engine, clip_id, theirs)

    with pytest.raises(HTTPException) as exc:
        delete_clip(clip_id, _filename(engine, clip_id), user=_owner(engine, owner_id), settings=settings)

    assert exc.value.status_code == 500
    assert theirs.exists() and source.exists()
    assert rendition.exists() and thumbnail.exists()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None


def test_delete_with_a_stale_original_filename_is_409(db, tmp_path):
    # SQLite reuses rowids, so a tab left open on a deleted id would delete the
    # clip that inherited it. The filename the client saw has to match the row.
    engine, clip_id, owner_id = db
    settings, source, rendition, thumbnail = _staged(engine, clip_id, tmp_path)

    with pytest.raises(HTTPException) as exc:
        delete_clip(
            clip_id,
            "Battlefield 6 2026.01.01 - 00.00.00.00.DVR.mp4",
            user=_owner(engine, owner_id),
            settings=settings,
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == "clip changed, refresh"
    assert source.exists() and rendition.exists() and thumbnail.exists()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None


def test_delete_removes_canonical_media_a_failed_clip_never_recorded(db, tmp_path):
    # A FAILED clip has no web_rendition_path/thumbnail_path, but process.py may
    # already have written {renditions_dir}/{id}.mp4 (and a .part) before it died.
    engine, clip_id, owner_id = db
    settings, _source, rendition, thumbnail = _staged(engine, clip_id, tmp_path)
    part = rendition.with_name(rendition.name + ".part")
    part.write_bytes(b"half an encode")
    with Session(engine) as s:
        s.add(Export(clip_id=clip_id, target="slack", status=ExportStatus.DM_SENT))
        clip = not_none(s.get(Clip, clip_id))
        clip.status = ClipStatus.FAILED
        clip.web_rendition_path = None
        clip.thumbnail_path = None
        s.add(clip)
        s.commit()

    response = delete_clip(clip_id, _filename(engine, clip_id), user=_owner(engine, owner_id), settings=settings)

    assert response.status_code == 204
    assert not rendition.exists() and not thumbnail.exists() and not part.exists()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is None
        assert s.exec(select(Export).where(Export.clip_id == clip_id)).first() is None


def test_second_delete_of_the_same_clip_is_404(db, tmp_path):
    engine, clip_id, owner_id = db
    settings, _source, _rendition, _thumbnail = _staged(engine, clip_id, tmp_path)
    name = _filename(engine, clip_id)  # the row is gone before the second call
    delete_clip(clip_id, name, user=_owner(engine, owner_id), settings=settings)

    with pytest.raises(HTTPException) as exc:
        delete_clip(clip_id, name, user=_owner(engine, owner_id), settings=settings)

    assert exc.value.status_code == 404


@pytest.mark.parametrize("status", [ClipStatus.QUEUED, ClipStatus.PROCESSING])
def test_delete_of_a_clip_still_processing_is_409(db, tmp_path, status):
    # process_clip would write the rendition back on top of the unlink.
    engine, clip_id, owner_id = db
    settings, source, _rendition, _thumbnail = _staged(engine, clip_id, tmp_path)
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.status = status
        s.add(clip)
        s.commit()

    with pytest.raises(HTTPException) as exc:
        delete_clip(clip_id, _filename(engine, clip_id), user=_owner(engine, owner_id), settings=settings)

    assert exc.value.status_code == 409
    assert source.exists()
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is not None


def test_a_failed_clip_can_be_deleted(db, tmp_path):
    engine, clip_id, owner_id = db
    settings, _source, _rendition, _thumbnail = _staged(engine, clip_id, tmp_path)
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.status = ClipStatus.FAILED
        s.add(clip)
        s.commit()

    response = delete_clip(clip_id, _filename(engine, clip_id), user=_owner(engine, owner_id), settings=settings)

    assert response.status_code == 204
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is None


def test_delete_survives_a_rendition_unlink_error(db, tmp_path, monkeypatch, caplog):
    # A leftover 16 MB is a better failure than an undeletable clip.
    engine, clip_id, owner_id = db
    settings, _source, rendition, thumbnail = _staged(engine, clip_id, tmp_path)
    real_unlink = Path.unlink

    def refuse_the_rendition(self, *args, **kwargs):
        if self == rendition:
            raise OSError(errno.EBUSY, "device or resource busy")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", refuse_the_rendition)

    with caplog.at_level(logging.WARNING, logger="squadcam.clip_delete"):
        response = delete_clip(clip_id, _filename(engine, clip_id), user=_owner(engine, owner_id), settings=settings)

    assert response.status_code == 204
    assert rendition.exists()  # the one that refused
    assert not thumbnail.exists()  # cleanup carried on past it
    assert "could not unlink" in caplog.text
    with Session(engine) as s:
        assert s.get(Clip, clip_id) is None


def test_delete_detaches_the_clip_from_its_coop_group(db, tmp_path):
    # Two-member group: deleting one leaves the survivor unattached and the
    # group disbanded (coop._detach_from_group's shape).
    engine, clip_id, owner_id = db
    settings, _source, _rendition, _thumbnail = _staged(engine, clip_id, tmp_path)
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        survivor = Clip(
            owner_user_id=owner_id,
            game_id=clip.game_id,
            original_filename="Battlefield 6 2026.08.21 - 21.22.06.01.DVR.mp4",
            original_path=str(tmp_path / "resilio" / "Devon" / "other.mp4"),
            status=ClipStatus.READY, published_at=utcnow(),
        )
        s.add(survivor)
        s.commit()
        s.refresh(survivor)
        group = CoopGroup(game_id=not_none(clip.game_id), member_clip_ids=[clip_id, not_none(survivor.id)])
        s.add(group)
        s.commit()
        s.refresh(group)
        clip.coop_group_id = group.id
        survivor.coop_group_id = group.id
        s.add(clip)
        s.add(survivor)
        s.commit()
        survivor_id, group_id = survivor.id, group.id

    delete_clip(clip_id, _filename(engine, clip_id), user=_owner(engine, owner_id), settings=settings)

    with Session(engine) as s:
        assert not_none(s.get(Clip, survivor_id)).coop_group_id is None
        assert s.get(CoopGroup, group_id) is None  # a group left with one member is deleted, not emptied


def test_delete_route_requires_an_identity():
    """The route declares `current_user`, so an unauthenticated request 401s (R11)."""
    route = next(
        r
        for r in _api_routes()
        if getattr(r, "path", None) == "/api/clips/{clip_id}" and "DELETE" in not_none(r.methods)
    )
    assert current_user in {d.call for d in route.dependant.dependencies}


# --- clip-reanalyze: edit-request routes + export guard (2.9–2.11) ------------

EDIT_ON = Settings(detect_enabled=True, dgx_base_url="http://dgx.test")
EDIT_OFF = Settings(detect_enabled=False)


@pytest.fixture
def edit_db(db, monkeypatch):
    from squadcam_backend import clip_edit

    monkeypatch.setattr(clip_edit, "engine", db[0])
    return db


def _edit_route(path: str, method: str) -> APIRoute:
    return next(
        r for r in app.routes
        if isinstance(r, APIRoute) and r.path == path and method in (r.methods or set())
    )


def _create_edit(clip_id, owner, *, note="the ragdoll", filename=None, settings=EDIT_ON):
    from squadcam_backend.app import EditRequestCreate, create_edit_request

    body = EditRequestCreate(
        note=note, original_filename=filename or "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"
    )
    return create_edit_request(clip_id, body, user=owner, settings=settings)


@pytest.mark.parametrize(
    ("path", "method"),
    [
        ("/api/clips/{clip_id}/edit-requests", "POST"),
        ("/api/clips/{clip_id}/edit-requests/latest", "GET"),
        ("/api/clips/{clip_id}/edit-requests/{request_id}/retry", "POST"),
        ("/api/clips/{clip_id}/edit-requests/undo-trim", "POST"),
    ],
)
def test_edit_request_routes_require_an_identity(path, method):
    route = _edit_route(path, method)
    assert current_user in {d.call for d in route.dependant.dependencies}


def test_create_edit_request_is_202_with_the_request(edit_db):
    engine, clip_id, owner_id = edit_db
    assert _edit_route("/api/clips/{clip_id}/edit-requests", "POST").status_code == 202

    out = _create_edit(clip_id, _owner(engine, owner_id))

    assert out["status"] == "queued" and out["note"] == "the ragdoll"
    assert out["clip_id"] == clip_id


@pytest.mark.parametrize(
    ("kwargs", "status", "detail"),
    [
        ({"settings": EDIT_OFF}, 503, "Analysis isn't set up on this server."),
        ({"filename": "other.mp4"}, 409, "clip changed, refresh"),
        ({"note": "x" * 501}, 422, "The note is too long (max 500 characters)."),
    ],
)
def test_create_edit_request_errors(edit_db, kwargs, status, detail):
    engine, clip_id, owner_id = edit_db
    with pytest.raises(HTTPException) as exc:
        _create_edit(clip_id, _owner(engine, owner_id), **kwargs)
    assert exc.value.status_code == status and exc.value.detail == detail


def test_a_second_edit_request_is_409(edit_db):
    engine, clip_id, owner_id = edit_db
    _create_edit(clip_id, _owner(engine, owner_id))
    with pytest.raises(HTTPException) as exc:
        _create_edit(clip_id, _owner(engine, owner_id))
    assert exc.value.status_code == 409
    assert exc.value.detail == "an edit is already running for this clip"


def test_latest_edit_request_is_null_then_the_newest(edit_db):
    from squadcam_backend.app import latest_edit_request

    engine, clip_id, owner_id = edit_db
    owner = _owner(engine, owner_id)
    assert latest_edit_request(clip_id, user=owner) is None
    created = _create_edit(clip_id, owner)
    latest = latest_edit_request(clip_id, user=owner)
    assert latest is not None and latest["id"] == created["id"]


def test_latest_edit_request_exposes_the_stage_and_its_label(edit_db):
    from squadcam_backend.app import latest_edit_request
    from squadcam_backend.models import ClipEditRequest, EditStatus

    engine, clip_id, owner_id = edit_db
    owner = _owner(engine, owner_id)
    rid = _create_edit(clip_id, owner)["id"]
    queued = latest_edit_request(clip_id, user=owner)
    assert queued is not None and queued["stage"] is None and queued["stage_label"] is None
    with Session(engine) as s:
        req = s.get(ClipEditRequest, rid)
        assert req is not None
        req.status, req.stage, req.stage_label = EditStatus.RUNNING, "sampling", "Pulling 90 frames…"
        s.add(req)
        s.commit()
    running = latest_edit_request(clip_id, user=owner)
    assert running is not None
    assert (running["stage"], running["stage_label"]) == ("sampling", "Pulling 90 frames…")


def test_retry_edit_request_status_codes(edit_db):
    from squadcam_backend.app import retry_edit_request
    from squadcam_backend.models import ClipEditRequest, EditStatus

    engine, clip_id, owner_id = edit_db
    owner = _owner(engine, owner_id)
    rid = _create_edit(clip_id, owner)["id"]
    with pytest.raises(HTTPException) as exc:  # still queued
        retry_edit_request(clip_id, rid, user=owner, settings=EDIT_ON)
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:  # another clip's id
        retry_edit_request(clip_id + 1, rid, user=owner, settings=EDIT_ON)
    assert exc.value.status_code == 404
    with Session(engine) as s:
        req = s.get(ClipEditRequest, rid)
        assert req is not None
        req.status = EditStatus.FAILED
        s.add(req)
        s.commit()
    assert retry_edit_request(clip_id, rid, user=owner, settings=EDIT_ON)["status"] == "queued"


def test_export_is_409_while_the_clip_is_being_edited(edit_db, slack_client):
    engine, clip_id, owner_id = edit_db
    _create_edit(clip_id, _owner(engine, owner_id))

    with pytest.raises(HTTPException) as exc:
        export_clip(clip_id, user=_owner(engine, owner_id), settings=CONFIGURED)

    assert exc.value.status_code == 409 and exc.value.detail == "clip is being edited"
    slack_client.chat_postMessage.assert_not_called()


def test_export_is_409_when_an_edit_lands_between_the_check_and_the_post(
    edit_db, slack_client, monkeypatch
):
    # The endpoint's guard passed, then a request queued before post_clip_to_channel's
    # own check refused the upload: the reply must not say Posted.
    import squadcam_backend.app as app_module

    engine, clip_id, owner_id = edit_db
    owner = _owner(engine, owner_id)

    def _post_loses_the_race(cid, *, settings):
        _create_edit(cid, owner)
        return []

    monkeypatch.setattr(app_module, "post_clip_to_channel", _post_loses_the_race)
    with pytest.raises(HTTPException) as exc:
        export_clip(clip_id, user=owner, settings=CONFIGURED)
    assert exc.value.status_code == 409 and exc.value.detail == "clip is being edited"


def test_export_is_409_after_a_trim_whose_analysis_failed(edit_db, slack_client):
    from squadcam_backend.models import ClipEditRequest, EditStatus

    engine, clip_id, owner_id = edit_db
    with Session(engine) as s:
        s.add(ClipEditRequest(
            clip_id=clip_id, original_filename="x", source="web", status=EditStatus.FAILED,
            result={"trim_applied": True, "rendition_remade": True},
        ))
        s.commit()
    with pytest.raises(HTTPException) as exc:
        export_clip(clip_id, user=_owner(engine, owner_id), settings=CONFIGURED)
    assert exc.value.status_code == 409
    assert exc.value.detail == "Finish the trim first — Try again."


def test_clip_detail_marks_a_post_made_before_the_last_edit_as_stale(edit_db):
    engine, clip_id, _owner_id = edit_db
    with Session(engine) as s:
        s.add(Export(clip_id=clip_id, target="slack", status=ExportStatus.POSTED,
                     posted_at=datetime(2026, 9, 1, tzinfo=UTC)))
        clip = s.get(Clip, clip_id)
        assert clip is not None
        clip.edited_at = datetime(2026, 9, 2, tzinfo=UTC)
        s.add(clip)
        s.commit()
    out = clip_detail(clip_id)
    assert out["posted"] is False and out["posted_stale"] is True
    assert feed()[0]["posted_stale"] is True


def test_clip_detail_is_not_stale_without_an_edit(edit_db):
    _engine, clip_id, _owner_id = edit_db
    assert clip_detail(clip_id)["posted_stale"] is False


def _undoable_trim(engine, clip_id, tmp_path) -> Settings:
    """A DONE trim whose backup exists, and settings whose media root holds it."""
    from squadcam_backend.models import ClipEditRequest, EditStatus

    settings = EDIT_ON.model_copy(update={"media_root": tmp_path / "media"})
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        req = ClipEditRequest(
            clip_id=clip_id, original_filename=clip.original_filename, source="web",
            status=EditStatus.DONE, note="trim to 10–18",
            intent={"trim": {"start_s": 10.0, "end_s": 18.0, "snapped_start_s": 10.0,
                             "source_duration_s": 45.0}, "analysis_note": ""},
            result={"trim_applied": True, "reanalyzed": True, "duration_after": 8.0},
        )
        s.add(req)
        s.commit()
        backup = settings.trim_originals_dir / f"{clip_id}-{req.id}.mp4"
    backup.parent.mkdir(parents=True)
    backup.write_bytes(b"original")
    return settings


def _undo_trim(clip_id, owner, settings, *, filename=None):
    from squadcam_backend.app import UndoTrimCreate, create_undo_trim_request

    body = UndoTrimCreate(original_filename=filename or "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4")
    return create_undo_trim_request(clip_id, body, user=owner, settings=settings)


def test_undo_trim_is_202_and_offered_on_the_latest_request(edit_db, tmp_path):
    from squadcam_backend.app import latest_edit_request

    engine, clip_id, owner_id = edit_db
    owner = _owner(engine, owner_id)
    settings = _undoable_trim(engine, clip_id, tmp_path)
    assert _edit_route("/api/clips/{clip_id}/edit-requests/undo-trim", "POST").status_code == 202
    assert not_none(latest_edit_request(clip_id, user=owner, settings=settings))["undo_available"] is True

    out = _undo_trim(clip_id, owner, settings)

    assert out["status"] == "queued" and out["kind"] == "undo_trim"
    assert not_none(latest_edit_request(clip_id, user=owner, settings=settings))["undo_available"] is False


# --- auto editor: POST /api/clips/{id}/auto-edit (auto-editor 3.4) -----------------

_AUTO_FILENAME = "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"


def _with_proposal(engine, clip_id, *, live: bool = False) -> None:
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.status = ClipStatus.READY
        clip.duration_s = 45.0
        copy = "/media/edited/x.mp4"
        clip.edit_json = {"version": 1, "mode": "auto" if live else None,
                          "keep_start": 11.0, "keep_end": 45.0,
                          "copy_path": copy if live else None,
                          "proposal": {"keep_start": 35.0, "keep_end": 45.0, "story": "s",
                                       "story_type": None, "decision": "pending"}}
        if live:
            clip.web_rendition_path = copy
        s.add(clip)
        s.commit()


def _clan_member(engine) -> User:
    with Session(engine) as s:
        member = User(gamertag="redfox13", real_name="Sam", tz="America/Los_Angeles",
                      resilio_folder="orion")
        s.add(member)
        s.commit()
        s.refresh(member)
        return member


def _auto_edit(clip_id, user, action, *, filename=_AUTO_FILENAME, settings=EDIT_ON):
    from squadcam_backend.app import AutoEditAction, auto_edit_action

    tasks = BackgroundTasks()
    out = auto_edit_action(clip_id, AutoEditAction(action=action, original_filename=filename),
                           tasks, user=user, settings=settings)
    return out, tasks


def test_auto_edit_route_requires_an_identity_and_is_202():
    route = _edit_route("/api/clips/{clip_id}/auto-edit", "POST")
    assert route.status_code == 202
    assert current_user in {d.call for d in route.dependant.dependencies}


def test_any_clan_member_applies_and_undoes(edit_db):
    from squadcam_backend.models import ClipEditRequest, EditStatus

    engine, clip_id, _owner_id = edit_db
    _with_proposal(engine, clip_id, live=True)
    member = _clan_member(engine)

    out, _tasks = _auto_edit(clip_id, member, "apply")

    assert out["kind"] == "auto_edit" and out["status"] == "queued"
    with Session(engine) as s:
        req = not_none(s.get(ClipEditRequest, out["id"]))
        assert req.requested_by_user_id == member.id and req.source == "web"
        req.status = EditStatus.DONE
        s.add(req)
        s.commit()
    out, _tasks = _auto_edit(clip_id, member, "undo")
    assert out["kind"] == "undo_auto_edit"


def test_keep_whole_rejects_the_proposal_with_no_request_and_refreshes_the_card(edit_db):
    from squadcam_backend.models import ClipEditRequest

    engine, clip_id, owner_id = edit_db
    _with_proposal(engine, clip_id)

    out, tasks = _auto_edit(clip_id, _owner(engine, owner_id), "keep")

    assert out["edit"]["proposal"]["decision"] == "rejected"
    assert out["edit"]["proposal"]["source"] == "web"
    assert [t.func for t in tasks.tasks] == [export_slack.refresh_dm_card]
    with Session(engine) as s:
        assert s.exec(select(ClipEditRequest)).first() is None


def test_auto_edit_errors(edit_db):
    engine, clip_id, owner_id = edit_db
    owner = _owner(engine, owner_id)
    with pytest.raises(HTTPException) as exc:  # nothing proposed yet
        _auto_edit(clip_id, owner, "apply")
    assert (exc.value.status_code, exc.value.detail) == (409, "There's no proposed trim to apply.")
    with pytest.raises(HTTPException) as exc:
        _auto_edit(clip_id, owner, "undo")
    assert (exc.value.status_code, exc.value.detail) == (409, "There's no trim to undo.")
    _with_proposal(engine, clip_id)
    with pytest.raises(HTTPException) as exc:
        _auto_edit(clip_id, owner, "apply", filename="other.mp4")
    assert (exc.value.status_code, exc.value.detail) == (409, "clip changed, refresh")
    with pytest.raises(HTTPException) as exc:
        _auto_edit(10_000, owner, "keep")
    assert exc.value.status_code == 404
    _auto_edit(clip_id, owner, "apply")
    with pytest.raises(HTTPException) as exc:  # the Apply is still queued
        _auto_edit(clip_id, owner, "keep")
    assert (exc.value.status_code, exc.value.detail) == (409, "an edit is already running for this clip")
    with pytest.raises(ValidationError):
        from squadcam_backend.app import AutoEditAction

        AutoEditAction(action="explode", original_filename="x")  # ty: ignore[invalid-argument-type]


def test_undo_trim_errors(edit_db, tmp_path):
    engine, clip_id, owner_id = edit_db
    owner = _owner(engine, owner_id)
    with pytest.raises(HTTPException) as exc:  # no trim at all
        _undo_trim(clip_id, owner, EDIT_ON)
    assert (exc.value.status_code, exc.value.detail) == (409, "There's no trim to undo.")
    settings = _undoable_trim(engine, clip_id, tmp_path)
    with pytest.raises(HTTPException) as exc:
        _undo_trim(clip_id, owner, settings, filename="other.mp4")
    assert (exc.value.status_code, exc.value.detail) == (409, "clip changed, refresh")
    with pytest.raises(HTTPException) as exc:
        _undo_trim(clip_id, owner, EDIT_OFF)
    assert exc.value.status_code == 503
    _undo_trim(clip_id, owner, settings)
    with pytest.raises(HTTPException) as exc:  # the first Undo is still queued
        _undo_trim(clip_id, owner, settings)
    assert (exc.value.status_code, exc.value.detail) == (409, "an edit is already running for this clip")


# --- the publish gate (auto-editor 8.3): nobody sees an unpublished clip ------------


def _unpublish(engine, clip_id: int) -> None:
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.published_at = None
        s.add(clip)
        s.commit()


def test_an_unpublished_clip_reads_as_missing_everywhere(db, tmp_path):
    engine, clip_id, owner_id = db
    media = tmp_path / "m.mp4"
    media.write_bytes(b"x")
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.web_rendition_path = clip.thumbnail_path = clip.original_path = str(media)
        s.add(clip)
        s.commit()
    _unpublish(engine, clip_id)
    owner = _owner(engine, owner_id)

    assert feed() == []
    for call in (
        lambda: clip_detail(clip_id),
        lambda: clip_rendition(clip_id),
        lambda: clip_thumbnail(clip_id),
        lambda: clip_original(clip_id, _user=owner),
        lambda: update_clip(clip_id, ClipUpdate(title="x"), BackgroundTasks(), user=owner),
    ):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 404
    with Session(engine) as s:
        assert not_none(s.get(Clip, clip_id)).title is None  # the PATCH wrote nothing


def test_an_unpublished_clip_is_not_exportable(db, slack_client):
    engine, clip_id, owner_id = db
    _unpublish(engine, clip_id)
    owner = _owner(engine, owner_id)
    bros = CONFIGURED.model_copy(update={"slack_bros_channel": "C0BROS"})
    for route in (export_clip, export_clip_bros):
        with pytest.raises(HTTPException) as exc:
            route(clip_id, user=owner, settings=bros)
        assert exc.value.status_code == 409
        assert "analyzing" in exc.value.detail
    slack_client.files_upload_v2.assert_not_called()


def test_an_unpublished_clip_takes_no_edit_and_no_delete(db, monkeypatch):
    from squadcam_backend.models import ClipEditRequest, EditStatus

    engine, clip_id, owner_id = db
    monkeypatch.setattr(clip_edit, "engine", engine)
    dgx = Settings(detect_enabled=True, dgx_base_url="http://dgx.test")
    filename = "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        clip.edit_json = {"version": 1, "mode": None, "proposal": {
            "keep_start": 1.0, "keep_end": 9.0, "decision": "pending"}}
        s.add(clip)
        failed = ClipEditRequest(clip_id=clip_id, original_filename=filename, source="web",
                                 status=EditStatus.FAILED)
        s.add(failed)
        s.commit()
        failed_id = not_none(failed.id)
    _unpublish(engine, clip_id)

    for call in (
        lambda: clip_edit.create_request(clip_id, filename, "trim it", source="web",
                                         requested_by_user_id=owner_id, settings=dgx),
        lambda: clip_edit.create_undo_request(clip_id, filename, source="web",
                                              requested_by_user_id=owner_id, settings=dgx),
        lambda: clip_edit.create_auto_edit_request(
            clip_id, filename, kind=clip_edit.AUTO_EDIT_KIND, source="web",
            requested_by_user_id=owner_id, settings=dgx),
        lambda: clip_edit.keep_whole(clip_id, filename, source="web",
                                      decided_by_user_id=owner_id),
        lambda: clip_edit.retry_request(clip_id, failed_id, settings=dgx),
    ):
        with pytest.raises(clip_edit.EditClipNotReady):
            call()
    with pytest.raises(HTTPException) as exc:
        delete_clip(clip_id, filename, user=_owner(engine, owner_id),
                    settings=Settings(resilio_root=Path("/drop")))
    assert exc.value.status_code == 409
    assert exc.value.detail == "clip is still processing"


def test_a_published_clips_rail_leaves_out_an_unpublished_partner(db):
    # The partner is still being analyzed: no rail entry, no group size, and it
    # can't become the sync anchor (it starts earlier, so it would be).
    engine, clip_id, _owner_id = db
    with Session(engine) as s:
        other_owner = User(gamertag="Atlas", real_name="Casey", tz="UTC", resilio_folder="atlas")
        s.add(other_owner)
        s.commit()
        s.refresh(other_owner)
        clip = not_none(s.get(Clip, clip_id))
        clip.capture_time_utc = datetime(2026, 8, 22, 4, 0, 10)
        clip.duration_s = 30.0
        clip.time_source = TimeSource.FILENAME
        partner = Clip(
            owner_user_id=not_none(other_owner.id), game_id=clip.game_id,
            time_source=TimeSource.FILENAME, original_filename="p.mp4",
            original_path="/drop/Devon/p.mp4", capture_time_utc=datetime(2026, 8, 22, 4, 0, 0),
            duration_s=30.0, status=ClipStatus.READY,
        )
        s.add_all([clip, partner])
        s.commit()

    detail = clip_detail(clip_id)
    assert detail["coop"] == []
    assert detail["group_size"] in (None, 1)
    assert detail["sync_offset_s"] == 0


def test_a_web_keep_whole_records_the_clan_member_who_clicked(edit_db):
    engine, clip_id, owner_id = edit_db
    _with_proposal(engine, clip_id)
    member = _clan_member(engine)

    out, _tasks = _auto_edit(clip_id, member, "keep")

    assert out["edit"]["proposal"]["decided_by"] == member.id != owner_id


def test_an_unpublished_clips_latest_edit_request_reads_as_missing(db, monkeypatch):
    from squadcam_backend.app import latest_edit_request

    engine, clip_id, owner_id = db
    monkeypatch.setattr(clip_edit, "engine", engine)
    owner = _owner(engine, owner_id)
    assert latest_edit_request(clip_id, user=owner, settings=CONFIGURED) is None
    _unpublish(engine, clip_id)
    with pytest.raises(HTTPException) as exc:
        latest_edit_request(clip_id, user=owner, settings=CONFIGURED)
    assert exc.value.status_code == 404
