"""Signed public embed (public_embed.py): the internet-reachable `/s/embed/...` and `/s/poster/...` routes.

Driven through a header-less TestClient against the real `app`, because what these
tests defend is the HTTP surface Caddy's public `/s/*` exposes: which requests get
a byte back without identity, and that every refusal looks the same.
"""

from __future__ import annotations

import time

import pytest
from conftest import not_none
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from squadcam_backend import app as app_module
from squadcam_backend import public_embed
from squadcam_backend.app import app
from squadcam_backend.config import Settings, get_settings
from squadcam_backend.models import Clip, ClipStatus, Game, User, utcnow
from squadcam_backend.public_embed import (
    SCOPE_POSTER,
    embed_url,
    feature_on,
    poster_url,
    sign,
    verify,
)

SECRET = "s" * 40
NOW = 1_800_000_000


def _settings(media_root, **over) -> Settings:
    kw: dict = {
        "public_embed_enabled": True,
        "public_embed_secret": SECRET,
        "public_embed_ttl_s": 3600,
        "base_url": "https://squadcam.test",
        "media_root": media_root,
        "dev_user": None,
    }
    kw.update(over)
    return Settings(**kw)


@pytest.fixture
def env(monkeypatch, tmp_path):
    """Two published clips (A, B) with media under a temp media root, and a header-less client."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    media = tmp_path / "media"
    (media / "renditions").mkdir(parents=True)
    (media / "thumbnails").mkdir()
    (media / "edited").mkdir()
    with Session(engine) as s:
        owner = User(gamertag="WolfRunner", real_name="Devon", tz="America/Los_Angeles",
                     resilio_folder="Devon", login="dpeet@github")
        game = Game(name="Battlefield 6", aliases=["Battlefield 6"])
        s.add(owner)
        s.add(game)
        s.commit()
        ids = []
        for n in range(2):
            clip = Clip(owner_user_id=not_none(owner.id), game_id=game.id,
                        original_filename=f"Battlefield 6 2026.08.21 - 21.22.0{n}.01.DVR.mp4",
                        original_path=f"/drop/Devon/{n}.mp4", status=ClipStatus.READY,
                        published_at=utcnow(), title=f"Clip {n}", caption="a caption")
            s.add(clip)
            s.commit()
            s.refresh(clip)
            cid = not_none(clip.id)
            rendition = media / "renditions" / f"{cid}.mp4"
            rendition.write_bytes(bytes(range(256)) * 4 + bytes([cid]))
            thumb = media / "thumbnails" / f"{cid}.jpg"
            thumb.write_bytes(b"jpeg-" + bytes([cid]))
            clip.web_rendition_path = str(rendition)
            clip.thumbnail_path = str(thumb)
            s.add(clip)
            s.commit()
            ids.append(cid)
    monkeypatch.setattr(public_embed, "engine", engine)
    monkeypatch.setattr(app_module, "engine", engine)
    settings = _settings(media)
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        yield {"engine": engine, "ids": ids, "media": media, "client": TestClient(app), "settings": settings}
    finally:
        app.dependency_overrides.clear()


def _q(clip_id: int, *, secret: str = SECRET, expiry: int | None = None) -> str:
    e = expiry if expiry is not None else int(time.time()) + 600
    return f"e={e}&t={sign(clip_id, e, secret)}"


def _update(engine, clip_id: int, **fields) -> None:
    with Session(engine) as s:
        clip = not_none(s.get(Clip, clip_id))
        for k, v in fields.items():
            setattr(clip, k, v)
        s.add(clip)
        s.commit()


def _assert_bare_404(resp) -> None:
    assert resp.status_code == 404
    assert resp.content == b""
    assert resp.headers["x-robots-tag"] == "noindex, nofollow"


# --- sign / verify ---------------------------------------------------------------


def test_sign_verify_round_trip():
    t = sign(42, NOW + 60, SECRET)
    assert verify("42", str(NOW + 60), t, SECRET, now=NOW)


@pytest.mark.parametrize(
    ("clip_id", "expiry", "token_for"),
    [
        ("43", str(NOW + 60), (42, NOW + 60)),  # tampered id
        ("42", str(NOW + 61), (42, NOW + 60)),  # tampered expiry
        ("42", str(NOW - 1), (42, NOW - 1)),  # expired
        ("42", str(NOW), (42, NOW)),  # expiring this second
        ("٤٢", str(NOW + 60), (42, NOW + 60)),  # unicode digits in the id
        ("42", "١" + str(NOW + 60), (42, NOW + 60)),  # unicode digits in the expiry
        ("042", str(NOW + 60), (42, NOW + 60)),  # non-canonical id
        ("1" * 30, str(NOW + 60), (42, NOW + 60)),  # 30-digit id
        ("42", "9" * 30, (42, NOW + 60)),  # 30-digit expiry
        ("-42", str(NOW + 60), (42, NOW + 60)),
    ],
)
def test_verify_rejects_tampered_or_malformed_input(clip_id, expiry, token_for):
    assert not verify(clip_id, expiry, sign(*token_for, SECRET), SECRET, now=NOW)


@pytest.mark.parametrize(
    "token",
    [
        sign(42, NOW + 60, SECRET)[:-1],  # truncated
        sign(42, NOW + 60, "x" * 40),  # wrong secret
        sign(42, NOW + 60, SECRET) + "=",  # padded
        sign(42, NOW + 60, SECRET)[:-1] + "é",  # non-ASCII
        "A" * 5000,  # oversized
        "",
    ],
)
def test_verify_rejects_bad_tokens(token):
    assert not verify("42", str(NOW + 60), token, SECRET, now=NOW)


def test_verify_rejects_a_signature_over_another_version():
    import base64
    import hashlib
    import hmac

    digest = hmac.new(SECRET.encode(), f"v2:42:{NOW + 60}".encode(), hashlib.sha256).digest()
    token = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    assert not verify("42", str(NOW + 60), token, SECRET, now=NOW)


def _hmac_token(message: str) -> str:
    import base64
    import hashlib
    import hmac

    digest = hmac.new(SECRET.encode(), message.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def test_signed_messages_are_pinned_per_scope():
    # The embed message stays byte-for-byte what links already in Slack were signed over.
    assert sign(42, NOW + 60, SECRET) == _hmac_token(f"v1:42:{NOW + 60}")
    assert sign(42, NOW + 60, SECRET, scope=SCOPE_POSTER) == _hmac_token(f"v1:poster:42:{NOW + 60}")


def test_a_signature_verifies_only_under_its_own_scope():
    embed_t = sign(42, NOW + 60, SECRET)
    poster_t = sign(42, NOW + 60, SECRET, scope=SCOPE_POSTER)
    assert verify("42", str(NOW + 60), poster_t, SECRET, now=NOW, scope=SCOPE_POSTER)
    assert not verify("42", str(NOW + 60), poster_t, SECRET, now=NOW)
    assert not verify("42", str(NOW + 60), embed_t, SECRET, now=NOW, scope=SCOPE_POSTER)


def test_verify_rejects_missing_parts():
    assert not verify("42", None, sign(42, NOW + 60, SECRET), SECRET, now=NOW)
    assert not verify("42", str(NOW + 60), None, SECRET, now=NOW)
    assert not verify("42", str(NOW + 60), sign(42, NOW + 60, ""), "", now=NOW)


# --- feature flag and embed_url --------------------------------------------------


def test_embed_url_shape_and_it_verifies(tmp_path):
    url = embed_url(_settings(tmp_path), 7, now=NOW)
    e = NOW + 3600
    assert url == f"https://squadcam.test/s/embed/7?e={e}&t={sign(7, e, SECRET)}"
    assert verify("7", str(e), sign(7, e, SECRET), SECRET, now=NOW)


def test_feature_is_off_when_disabled_or_secretless(tmp_path):
    assert embed_url(_settings(tmp_path, public_embed_enabled=False), 7) is None
    assert embed_url(_settings(tmp_path, public_embed_secret=""), 7) is None


def test_a_short_secret_keeps_the_feature_off_and_warns_once(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(public_embed, "_warned_short_secret", False)
    short = _settings(tmp_path, public_embed_secret="x" * 31)
    with caplog.at_level("WARNING", logger="squadcam.public_embed"):
        assert not feature_on(short)
        assert not feature_on(short)
    assert len([r for r in caplog.records if r.levelname == "WARNING"]) == 1
    assert embed_url(short, 7) is None


def test_feature_off_404s_a_validly_signed_url(env):
    cid = env["ids"][0]
    app.dependency_overrides[get_settings] = lambda: _settings(env["media"], public_embed_enabled=False)
    for suffix in ("", "/video", "/poster"):
        _assert_bare_404(env["client"].get(f"/s/embed/{cid}{suffix}?{_q(cid)}"))


def test_short_secret_404s_a_url_signed_with_it(env):
    cid = env["ids"][0]
    short = "x" * 31
    app.dependency_overrides[get_settings] = lambda: _settings(env["media"], public_embed_secret=short)
    _assert_bare_404(env["client"].get(f"/s/embed/{cid}?{_q(cid, secret=short)}"))


# --- the page --------------------------------------------------------------------


def test_page_plays_the_clip_with_signed_media_urls(env):
    cid = env["ids"][0]
    q = _q(cid)
    resp = env["client"].get(f"/s/embed/{cid}?{q}")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    q_html = q.replace("&", "&amp;")
    assert f'src="/s/embed/{cid}/video?{q_html}"' in resp.text
    assert f'poster="/s/embed/{cid}/poster?{q_html}"' in resp.text
    assert "playsinline" in resp.text and "<script" not in resp.text
    assert "Clip 0" in resp.text and "a caption" in resp.text


def test_page_escapes_title_and_caption(env):
    cid = env["ids"][0]
    _update(env["engine"], cid, title="</title><script>alert(1)</script>", caption='<img src=x onerror="a()">')
    text = env["client"].get(f"/s/embed/{cid}?{_q(cid)}").text
    assert "<script>" not in text and "<img" not in text
    assert "&lt;/title&gt;&lt;script&gt;alert(1)&lt;/script&gt;" in text


def test_page_headers(env):
    cid = env["ids"][0]
    h = env["client"].get(f"/s/embed/{cid}?{_q(cid)}").headers
    assert h["x-robots-tag"] == "noindex, nofollow"
    assert h["referrer-policy"] == "no-referrer"
    assert h["cache-control"] == "private, no-store"
    assert h["x-content-type-options"] == "nosniff"
    csp = h["content-security-policy"]
    assert "default-src 'none'" in csp and "media-src 'self'" in csp and "img-src 'self'" in csp
    assert "style-src 'unsafe-inline'" in csp
    assert (
        "frame-ancestors https://*.slack.com https://*.slack-gov.com "
        "https://*.slack-mcps.com https://slack-mcps-host.com"
    ) in csp


def test_page_view_logs_clip_and_ip_but_never_the_token(env, caplog):
    cid = env["ids"][0]
    q = _q(cid)
    with caplog.at_level("INFO", logger="squadcam.public_embed"):
        env["client"].get(f"/s/embed/{cid}?{q}", headers={"X-Real-IP": "203.0.113.9"})
    lines = [r.getMessage() for r in caplog.records]
    assert any(f"clip={cid}" in m and "203.0.113.9" in m for m in lines)
    token = q.split("t=")[1]
    assert not any(token in m for m in lines)


# --- uniform refusal -------------------------------------------------------------


def _refusals(env) -> dict[str, str]:
    a, b = env["ids"]
    expired = int(time.time()) - 1
    return {
        "bad signature": f"/s/embed/{a}?e={int(time.time()) + 600}&t={'A' * 43}",
        "expired": f"/s/embed/{a}?{_q(a, expiry=expired)}",
        "no query": f"/s/embed/{a}",
        "A's signature on B": f"/s/embed/{b}?{_q(a)}",
        "unknown clip, valid signature": f"/s/embed/9999?{_q(9999)}",
        "non-numeric id": f"/s/embed/abc?{_q(a)}",
        "30-digit id": f"/s/embed/{'1' * 30}?{_q(a)}",
    }


def test_every_refusal_is_the_same_bare_404(env):
    for path in _refusals(env).values():
        for suffix in ("", "/video", "/poster"):
            if "?" in path:
                base, query = path.split("?", 1)
                url = f"{base}{suffix}?{query}"
            else:
                url = f"{path}{suffix}"
            _assert_bare_404(env["client"].get(url))


@pytest.mark.parametrize(
    "fields",
    [
        {"published_at": None},
        {"status": ClipStatus.PROCESSING},
        {"status": ClipStatus.FAILED},
    ],
)
def test_unpublished_clip_with_a_valid_signature_is_the_same_404(env, fields):
    cid = env["ids"][0]
    _update(env["engine"], cid, **fields)
    for suffix in ("", "/video", "/poster"):
        _assert_bare_404(env["client"].get(f"/s/embed/{cid}{suffix}?{_q(cid)}"))


def test_a_bad_signature_never_touches_the_db(env, monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("DB opened before the signature was checked")

    monkeypatch.setattr(public_embed, "Session", boom)
    cid = env["ids"][0]
    _assert_bare_404(env["client"].get(f"/s/embed/{cid}?e={int(time.time()) + 600}&t={'A' * 43}"))


def test_signature_for_clip_a_does_not_open_clip_b(env):
    a, b = env["ids"]
    assert env["client"].get(f"/s/embed/{a}?{_q(a)}").status_code == 200
    _assert_bare_404(env["client"].get(f"/s/embed/{b}/video?{_q(a)}"))


# --- media -----------------------------------------------------------------------


def test_video_range_request_returns_206_with_the_right_bytes(env):
    cid = env["ids"][0]
    resp = env["client"].get(f"/s/embed/{cid}/video?{_q(cid)}", headers={"Range": "bytes=10-19"})
    assert resp.status_code == 206
    assert resp.content == bytes(range(10, 20))
    assert resp.headers["content-range"].startswith("bytes 10-19/")
    assert resp.headers["x-robots-tag"] == "noindex, nofollow"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["cache-control"].startswith("private, max-age=")


def test_poster_serves_the_thumbnail(env):
    cid = env["ids"][0]
    resp = env["client"].get(f"/s/embed/{cid}/poster?{_q(cid)}")
    assert resp.status_code == 200
    assert resp.content == b"jpeg-" + bytes([cid])
    assert resp.headers["content-type"] == "image/jpeg"


def test_live_edited_copy_is_what_the_video_serves(env):
    cid = env["ids"][0]
    copy = env["media"] / "edited" / f"{cid}.mp4"
    copy.write_bytes(b"edited-copy")
    _update(env["engine"], cid, web_rendition_path=str(copy),
            edit_json={"version": 1, "mode": "auto", "copy_path": str(copy)})
    resp = env["client"].get(f"/s/embed/{cid}/video?{_q(cid)}")
    assert resp.content == b"edited-copy"


@pytest.mark.parametrize(("field", "suffix"), [("web_rendition_path", "/video"), ("thumbnail_path", "/poster")])
def test_media_outside_the_media_root_is_404(env, tmp_path, field, suffix):
    cid = env["ids"][0]
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"secret")
    _update(env["engine"], cid, **{field: str(outside)})
    _assert_bare_404(env["client"].get(f"/s/embed/{cid}{suffix}?{_q(cid)}"))


def test_media_symlink_escaping_the_media_root_is_404(env, tmp_path):
    cid = env["ids"][0]
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"secret")
    link = env["media"] / "renditions" / "link.mp4"
    link.symlink_to(outside)
    _update(env["engine"], cid, web_rendition_path=str(link))
    _assert_bare_404(env["client"].get(f"/s/embed/{cid}/video?{_q(cid)}"))


def test_missing_media_file_is_404(env):
    cid = env["ids"][0]
    _update(env["engine"], cid, web_rendition_path=str(env["media"] / "renditions" / "gone.mp4"))
    _assert_bare_404(env["client"].get(f"/s/embed/{cid}/video?{_q(cid)}"))


# --- poster-only link (/s/poster/{id}) -------------------------------------------


def _pq(clip_id: int, *, expiry: int | None = None) -> str:
    e = expiry if expiry is not None else int(time.time()) + 600
    return f"e={e}&t={sign(clip_id, e, SECRET, scope=SCOPE_POSTER)}"


def test_poster_url_shape_and_it_verifies_only_as_a_poster(tmp_path):
    url = poster_url(_settings(tmp_path), 7, now=NOW)
    e = NOW + 86400  # public_embed_poster_ttl_s default
    t = sign(7, e, SECRET, scope=SCOPE_POSTER)
    assert url == f"https://squadcam.test/s/poster/7?e={e}&t={t}"
    assert verify("7", str(e), t, SECRET, now=NOW, scope=SCOPE_POSTER)
    assert not verify("7", str(e), t, SECRET, now=NOW)


def test_poster_url_is_none_while_the_feature_is_off(tmp_path):
    assert poster_url(_settings(tmp_path, public_embed_enabled=False), 7) is None
    assert poster_url(_settings(tmp_path, public_embed_secret="x" * 31), 7) is None


def test_poster_link_serves_the_thumbnail(env):
    cid = env["ids"][0]
    resp = env["client"].get(f"/s/poster/{cid}?{_pq(cid)}")
    assert resp.status_code == 200
    assert resp.content == b"jpeg-" + bytes([cid])
    assert resp.headers["content-type"] == "image/jpeg"
    assert resp.headers["x-robots-tag"] == "noindex, nofollow"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert resp.headers["x-content-type-options"] == "nosniff"
    max_age = int(resp.headers["cache-control"].removeprefix("private, max-age="))
    assert 0 < max_age <= 600


def test_a_poster_link_never_opens_the_page_video_or_embed_poster(env):
    cid = env["ids"][0]
    q = _pq(cid)
    for suffix in ("", "/video", "/poster"):
        _assert_bare_404(env["client"].get(f"/s/embed/{cid}{suffix}?{q}"))


def test_an_embed_link_never_opens_the_poster_route(env):
    cid = env["ids"][0]
    assert env["client"].get(f"/s/embed/{cid}/poster?{_q(cid)}").status_code == 200
    _assert_bare_404(env["client"].get(f"/s/poster/{cid}?{_q(cid)}"))


def test_poster_route_refusals_are_the_same_bare_404(env):
    a, b = env["ids"]
    now = int(time.time())
    for url in (
        f"/s/poster/{a}?e={now + 600}&t={'A' * 43}",
        f"/s/poster/{a}?{_pq(a, expiry=now - 1)}",
        f"/s/poster/{a}",
        f"/s/poster/{b}?{_pq(a)}",
        f"/s/poster/9999?{_pq(9999)}",
        f"/s/poster/abc?{_pq(a)}",
        f"/s/poster/{a}/extra?{_pq(a)}",
    ):
        _assert_bare_404(env["client"].get(url))
    app.dependency_overrides[get_settings] = lambda: _settings(env["media"], public_embed_enabled=False)
    _assert_bare_404(env["client"].get(f"/s/poster/{a}?{_pq(a)}"))


@pytest.mark.parametrize("fields", [{"published_at": None}, {"status": ClipStatus.PROCESSING}])
def test_poster_route_404s_an_unpublished_clip(env, fields):
    cid = env["ids"][0]
    _update(env["engine"], cid, **fields)
    _assert_bare_404(env["client"].get(f"/s/poster/{cid}?{_pq(cid)}"))


def test_poster_route_404s_a_thumbnail_outside_the_media_root(env, tmp_path):
    cid = env["ids"][0]
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(b"secret")
    _update(env["engine"], cid, thumbnail_path=str(outside))
    _assert_bare_404(env["client"].get(f"/s/poster/{cid}?{_pq(cid)}"))


def test_poster_route_bad_signature_never_touches_the_db(env, monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("DB opened before the signature was checked")

    monkeypatch.setattr(public_embed, "Session", boom)
    cid = env["ids"][0]
    _assert_bare_404(env["client"].get(f"/s/poster/{cid}?{_q(cid)}"))


# --- auth boundary ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/s/anything-else"),
        ("GET", "/s/"),
        ("GET", "/s/index.html"),
        ("GET", "/s/embed"),
        ("GET", "/s/embed/1/original"),
        ("GET", "/s/embed/1/video/extra"),
        ("POST", "/s/embed/1"),
        ("HEAD", "/s/anything-else"),
    ],
)
def test_other_paths_under_s_are_a_bare_404_without_identity(env, method, path):
    resp = env["client"].request(method, path)
    assert resp.status_code == 404
    assert resp.content == b""


def test_an_authenticated_api_route_still_401s_without_identity(env):
    assert env["client"].get("/api/me").status_code == 401
    cid = env["ids"][0]
    assert env["client"].get(f"/api/clips/{cid}/original").status_code == 401
