"""Signed public embed (slack-work-objects Phase 2): the repo's only internet-reachable routes.

Caddy forwards `squadcam.example.com/s/*` to this backend without tailnet identity
(crowdsec-protected, `X-Webauth-*` stripped, `X-Real-IP` set), so the Slack Work
Object side panel can play a clip for clan members off the tailnet. Access is a
short-lived HMAC over (clip id, expiry) with a server secret, minted per click by
the bot (`embed_url`); there is no table and no identity. Every input is hostile:

- The signature is checked BEFORE the DB is touched, and every refusal (feature
  off, bad or expired signature, unknown or unpublished clip, missing file, a
  path outside the media root, any other path under `/s/`) is the same bare 404,
  so the route is no oracle for which clip ids exist.
- Only published clips (`is_published`), and only their served rendition (the
  edited copy when live) and poster — never the original capture.
- Each page view and each video playback start logs the clip id and client IP,
  never the token.
- A poster-only link (`poster_url`, `GET /s/poster/{id}`, the Slack Home tab's card
  heroes) is signed under its own scope, so it can never open the page or the
  video, and an embed link never opens it.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import logging
import re
import time
from pathlib import Path

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import FileResponse, HTMLResponse
from sqlmodel import Session

from .config import Settings, get_settings
from .db import engine
from .export_slack import clip_title, display_title
from .models import Clip, Game, User, is_published

log = logging.getLogger("squadcam.public_embed")

# A shorter secret is brute-forceable offline from one leaked link (feature_on).
MIN_SECRET_CHARS = 32
_VERSION = "v1"
# Signature scopes (`sign`): an embed link opens the page, video and poster; a poster
# link opens only `/s/poster/{id}`.
SCOPE_EMBED = "embed"
SCOPE_POSTER = "poster"
# Canonical decimal only: ASCII digits (str.isdigit would accept "١٢"), no leading
# zero (so one clip has one URL), and bounded so a 30-digit id or expiry is refused
# before int() and before SQLite's 64-bit integer column sees it.
_CLIP_ID_RE = re.compile(r"[1-9][0-9]{0,9}")
_EXPIRY_RE = re.compile(r"[1-9][0-9]{0,11}")
# urlsafe base64 of a 32-byte SHA-256 digest, padding stripped, is exactly 43 chars.
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")

# The Slack origins Work Object embeds require in frame-ancestors, verbatim from
# https://docs.slack.dev/messaging/work-objects-embeds ("If any of these origins is
# missing, Work Objects embeds fail to load"; slack-mcps-host.com is for mobile).
SLACK_FRAME_ANCESTORS = (
    "https://*.slack.com https://*.slack-gov.com "
    "https://*.slack-mcps.com https://slack-mcps-host.com"
)
PAGE_CSP = (
    "default-src 'none'; media-src 'self'; img-src 'self'; "
    f"style-src 'unsafe-inline'; frame-ancestors {SLACK_FRAME_ANCESTORS}"
)
_COMMON_HEADERS = {
    "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}

_warned_short_secret = False


def feature_on(settings: Settings) -> bool:
    """Enabled and carrying a long-enough secret; a short one warns once and stays off."""
    global _warned_short_secret
    if not settings.public_embed_enabled or not settings.public_embed_secret:
        return False
    if len(settings.public_embed_secret) < MIN_SECRET_CHARS:
        if not _warned_short_secret:
            log.warning(
                "public embed: SQUADCAM_PUBLIC_EMBED_SECRET is shorter than %d chars; the public embed stays off",
                MIN_SECRET_CHARS,
            )
            _warned_short_secret = True
        return False
    return True


def sign(clip_id: int, expires_at: int, secret: str, *, scope: str = SCOPE_EMBED) -> str:
    """HMAC-SHA256 over the scope's message, urlsafe base64 without padding:
    `v1:{clip_id}:{expires_at}` for the embed (page, video, poster) and
    `v1:poster:{clip_id}:{expires_at}` for a poster-only link.

    The version prefix and the fixed separators keep each message unambiguous, so a
    future v2 message can never verify under a v1 signature, and the two scopes can
    never sign the same bytes (the embed's second field is always digits).
    """
    if scope == SCOPE_EMBED:
        message = f"{_VERSION}:{clip_id}:{expires_at}"
    elif scope == SCOPE_POSTER:
        message = f"{_VERSION}:{SCOPE_POSTER}:{clip_id}:{expires_at}"
    else:
        raise ValueError(f"unknown signature scope {scope!r}")
    digest = hmac.new(secret.encode("utf-8"), message.encode("ascii"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def verify(
    clip_id: str, expires_at: str | None, token: str | None, secret: str, *,
    now: float | None = None, scope: str = SCOPE_EMBED,
) -> bool:
    """Whether `token` signs this clip id and expiry under `scope` and the expiry
    hasn't passed.

    Takes the raw strings off the URL and never raises: anything malformed,
    non-ASCII, oversized, expired or signed under another key, version or scope is False.
    """
    if not (secret and expires_at and token):
        return False
    if not (_CLIP_ID_RE.fullmatch(clip_id) and _EXPIRY_RE.fullmatch(expires_at) and _TOKEN_RE.fullmatch(token)):
        return False
    expiry = int(expires_at)
    if expiry <= (time.time() if now is None else now):
        return False
    return hmac.compare_digest(sign(int(clip_id), expiry, secret, scope=scope), token)


def embed_url(settings: Settings, clip_id: int, *, now: float | None = None) -> str | None:
    """`{base_url}/s/embed/{id}?e=<unix expiry>&t=<sig>`, or None while the feature is off."""
    if not feature_on(settings):
        return None
    expiry = int(time.time() if now is None else now) + settings.public_embed_ttl_s
    token = sign(clip_id, expiry, settings.public_embed_secret)
    # rstrip so a SQUADCAM_BASE_URL with a trailing slash doesn't yield "//s/embed".
    return f"{settings.base_url.rstrip('/')}/s/embed/{clip_id}?e={expiry}&t={token}"


def poster_url(settings: Settings, clip_id: int, *, now: float | None = None) -> str | None:
    """`{base_url}/s/poster/{id}?e=<unix expiry>&t=<sig>`, a poster-only link signed
    under SCOPE_POSTER (lifetime SQUADCAM_PUBLIC_EMBED_POSTER_TTL_S), or None while the
    feature is off."""
    if not feature_on(settings):
        return None
    expiry = int(time.time() if now is None else now) + settings.public_embed_poster_ttl_s
    token = sign(clip_id, expiry, settings.public_embed_secret, scope=SCOPE_POSTER)
    return f"{settings.base_url.rstrip('/')}/s/poster/{clip_id}?e={expiry}&t={token}"


def _not_found() -> Response:
    # Bare and identical for every refusal (module docstring).
    return Response(status_code=404, headers=_COMMON_HEADERS)


def _client_ip(request: Request) -> str:
    # Caddy sets X-Real-IP; %r plus the cap keeps a forged value from injecting log lines.
    ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "?")
    return ip[:64]


def _authorized_clip(
    clip_id: str, e: str | None, t: str | None, settings: Settings, *, scope: str = SCOPE_EMBED,
) -> Clip | None:
    """The published clip a valid signature under `scope` opens, else None (signature
    first, then DB)."""
    if not feature_on(settings) or not verify(clip_id, e, t, settings.public_embed_secret, scope=scope):
        return None
    with Session(engine) as session:
        clip = session.get(Clip, int(clip_id))
        if clip is None or not is_published(clip):
            return None
        session.expunge(clip)
        return clip


def _media_file(path: str | None, settings: Settings) -> Path | None:
    """The stored path when it is a file resolving under SQUADCAM_MEDIA_ROOT, else None."""
    if not path:
        return None
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(settings.media_root.resolve()) or not resolved.is_file():
        return None
    return resolved


def _remaining_ttl(e: str) -> int:
    return max(0, int(e) - int(time.time()))


def _page_html(clip: Clip, title: str, query: str) -> str:
    base = f"/s/embed/{clip.id}"
    poster = f' poster="{html.escape(f"{base}/poster?{query}")}"' if clip.thumbnail_path else ""
    caption = f"<p>{html.escape(clip.caption)}</p>" if clip.caption else ""
    safe_title = html.escape(title)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<meta name="referrer" content="no-referrer">
<title>{safe_title}</title>
<style>
html, body {{ margin: 0; background: #0e0f12; color: #e8e9ec; font: 15px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; }}
main {{ max-width: 960px; margin: 0 auto; padding: 12px; }}
video {{ display: block; width: 100%; max-height: 80vh; background: #000; border-radius: 6px; }}
h1 {{ font-size: 1.05rem; margin: 12px 0 4px; overflow-wrap: anywhere; }}
p {{ margin: 0; color: #a9adb6; overflow-wrap: anywhere; white-space: pre-line; }}
</style>
</head>
<body>
<main>
<video controls playsinline preload="metadata"{poster} src="{html.escape(f"{base}/video?{query}")}"></video>
<h1>{safe_title}</h1>
{caption}
</main>
</body>
</html>
"""


def _title(clip: Clip) -> str:
    # Same title the feed shows (app._clip_dict): the stored one, else the fallback.
    with Session(engine) as session:
        user = session.get(User, clip.owner_user_id)
        game = session.get(Game, clip.game_id) if clip.game_id else None
        game_name = game.name if game else None
        tz = user.tz if user else None
        title = clip.title or clip_title(clip, game_name, tz)
        return display_title(title, clip, game_name, tz, game.aliases if game else None)


router = APIRouter()


@router.get("/s/embed/{clip_id}", include_in_schema=False)
def embed_page(
    clip_id: str, request: Request, e: str | None = None, t: str | None = None,
    settings: Settings = Depends(get_settings),
) -> Response:
    clip = _authorized_clip(clip_id, e, t, settings)
    if clip is None or e is None or t is None:
        return _not_found()
    log.info("public embed: page view clip=%s ip=%r", clip.id, _client_ip(request))
    body = _page_html(clip, _title(clip), f"e={e}&t={t}")
    headers = {**_COMMON_HEADERS, "Cache-Control": "private, no-store", "Content-Security-Policy": PAGE_CSP}
    return HTMLResponse(body, headers=headers)


@router.get("/s/embed/{clip_id}/video", include_in_schema=False)
def embed_video(
    clip_id: str, request: Request, e: str | None = None, t: str | None = None,
    settings: Settings = Depends(get_settings),
) -> Response:
    clip = _authorized_clip(clip_id, e, t, settings)
    path = _media_file(clip.web_rendition_path, settings) if clip else None
    if clip is None or path is None or e is None:
        return _not_found()
    # One line per playback start, not per seek: a player's Range requests are many.
    range_header = request.headers.get("range", "")
    if not range_header or range_header.replace(" ", "").startswith("bytes=0-"):
        log.info("public embed: video start clip=%s ip=%r", clip.id, _client_ip(request))
    headers = {**_COMMON_HEADERS, "Cache-Control": f"private, max-age={_remaining_ttl(e)}"}
    # Starlette's FileResponse serves Range requests (206), as /api/clips/{id}/rendition relies on.
    return FileResponse(path, media_type="video/mp4", headers=headers)


@router.get("/s/embed/{clip_id}/poster", include_in_schema=False)
def embed_poster(
    clip_id: str, e: str | None = None, t: str | None = None,
    settings: Settings = Depends(get_settings),
) -> Response:
    clip = _authorized_clip(clip_id, e, t, settings)
    path = _media_file(clip.thumbnail_path, settings) if clip else None
    if path is None or e is None:
        return _not_found()
    headers = {**_COMMON_HEADERS, "Cache-Control": f"private, max-age={_remaining_ttl(e)}"}
    return FileResponse(path, media_type="image/jpeg", headers=headers)


@router.get("/s/poster/{clip_id}", include_in_schema=False)
def poster_only(
    clip_id: str, e: str | None = None, t: str | None = None,
    settings: Settings = Depends(get_settings),
) -> Response:
    """The poster behind a poster-scope link (`poster_url`), under `embed_poster`'s rules."""
    clip = _authorized_clip(clip_id, e, t, settings, scope=SCOPE_POSTER)
    path = _media_file(clip.thumbnail_path, settings) if clip else None
    if path is None or e is None:
        return _not_found()
    headers = {**_COMMON_HEADERS, "Cache-Control": f"private, max-age={_remaining_ttl(e)}"}
    return FileResponse(path, media_type="image/jpeg", headers=headers)


# Any other path or method under /s/ is the same bare 404, so nothing there falls
# through to the frontend's StaticFiles mount at "/". Registered last in the router.
@router.api_route(
    "/s/{rest:path}",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    include_in_schema=False,
)
def embed_catch_all(rest: str) -> Response:
    return _not_found()
