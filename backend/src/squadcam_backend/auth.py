"""Request-time identity for the tailnet-only backend (R11).

Caddy's `caddy-tailscale` plugin authenticates the tailnet user and injects
`X-Webauth-User` = the tailnet login (`{tailscale_user}`, e.g. "dpeet@github")
before proxying. We consume that claim directly — no OIDC/token parsing in-app.

SECURITY: trusting this header is safe ONLY because Caddy is the sole ingress —
docker-compose publishes the port on the host loopback (`127.0.0.1:8000:8000`), so
nothing but Caddy can reach it to forge the header. (The app binds 0.0.0.0 *inside*
the container — required for Docker's port forwarding — so the bare `uv run backend`
dev entrypoint is NOT safe to expose; run it only behind Caddy or on a trusted host.)
Caddy MUST *replace* this header (delete any client-supplied copy, then set it),
never append — `request.headers.get` returns the first value, so an appended
client copy would win. `current_user` is a per-route dependency, so public routes
(feed, future /s/* share links) omit it to bypass auth.
"""

from __future__ import annotations

from fastapi import Depends, HTTPException, Request
from sqlmodel import Session, select

from .config import Settings, get_settings
from .db import get_session
from .models import User


def current_user(
    request: Request,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> User:
    """Resolve the authenticated user from the proxy identity header.

    header present → look up by login; absent + SQUADCAM_DEV_USER set → that dev login;
    absent/blank + no dev user → 401 (no identity); unknown login → 403. The match
    is case-insensitive via the login column's NOCASE collation (models.py), because
    tailnet logins carry mixed case (e.g. "RedFox13@github").
    """
    # strip() so a blank/whitespace header reads as "no identity" (401), not an
    # unknown login (403), and a stray space from the proxy can't 403 a real user.
    login = (request.headers.get(settings.auth_header) or settings.dev_user or "").strip()
    if not login:
        raise HTTPException(401, "no identity (proxy auth header absent)")
    user = session.exec(select(User).where(User.login == login)).first()
    if not user:
        raise HTTPException(403, f"unknown login: {login}")
    return user
