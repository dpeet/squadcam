"""Auth dependency tests (`current_user`) — TDD for the R11 identity seam.

The app trusts Caddy's `X-Webauth-User` header (caddy-tailscale {tailscale_user});
`current_user` maps it to a `User`. Tested by calling the dependency directly (no
TestClient, matching the parser suite) against a temp SQLite seeded with the two
real tailnet logins.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine
from starlette.requests import Request

from squadcam_backend.auth import current_user
from squadcam_backend.config import Settings
from squadcam_backend.models import User


@pytest.fixture
def session():
    # StaticPool shares one connection so create_all and the session see the same
    # in-memory DB (a per-connection ":memory:" would otherwise be empty in the session).
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(User(
            gamertag="WolfRunner", real_name="Devon",
            tz="America/Los_Angeles", resilio_folder="Devon",
            login="dpeet@github",
        ))
        s.add(User(
            gamertag="redfox13", real_name="Sam",
            tz="America/New_York", resilio_folder="Sam",
            login="RedFox13@github",
        ))
        # A pre-auth / login=NULL row: must be unimpersonable by any header.
        s.add(User(
            gamertag="ghost", real_name="Ghost",
            tz="UTC", resilio_folder="Ghost", login=None,
        ))
        s.commit()
        yield s


def make_request(headers: dict[str, str]) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "headers": raw})


def test_header_present_known_login_returns_user(session):
    req = make_request({"X-Webauth-User": "dpeet@github"})
    user = current_user(req, session=session, settings=Settings(dev_user=None))
    assert user.real_name == "Devon"


def test_header_absent_uses_dev_user(session):
    req = make_request({})
    user = current_user(req, session=session, settings=Settings(dev_user="RedFox13@github"))
    assert user.real_name == "Sam"


def test_unknown_login_is_403(session):
    req = make_request({"X-Webauth-User": "nobody@github"})
    with pytest.raises(HTTPException) as exc:
        current_user(req, session=session, settings=Settings(dev_user=None))
    assert exc.value.status_code == 403


def test_absent_header_no_dev_user_is_401(session):
    req = make_request({})
    with pytest.raises(HTTPException) as exc:
        current_user(req, session=session, settings=Settings(dev_user=None))
    assert exc.value.status_code == 401


def test_login_match_is_case_insensitive(session):
    # Tailnet logins carry mixed case ("RedFox13@github"); the login column's NOCASE
    # collation makes both the lookup and the unique constraint case-insensitive.
    req = make_request({"X-Webauth-User": "REDFOX13@GITHUB"})
    user = current_user(req, session=session, settings=Settings(dev_user=None))
    assert user.real_name == "Sam"


def test_dev_user_unknown_login_is_403(session):
    # A misconfigured SQUADCAM_DEV_USER (a login not in the roster) must 403, never
    # silently authenticate.
    req = make_request({})
    with pytest.raises(HTTPException) as exc:
        current_user(req, session=session, settings=Settings(dev_user="ghost@nowhere"))
    assert exc.value.status_code == 403


def test_whitespace_header_is_401(session):
    # A blank/whitespace header is "no identity" (401), not an unknown login (403).
    req = make_request({"X-Webauth-User": "   "})
    with pytest.raises(HTTPException) as exc:
        current_user(req, session=session, settings=Settings(dev_user=None))
    assert exc.value.status_code == 401


def test_null_login_user_is_never_resolved(session):
    # The seeded login=NULL user ("Ghost") must be unimpersonable — no header value
    # can resolve to a NULL login (SQL: `col == x` is never true when col is NULL).
    req = make_request({"X-Webauth-User": "Ghost"})
    with pytest.raises(HTTPException) as exc:
        current_user(req, session=session, settings=Settings(dev_user=None))
    assert exc.value.status_code == 403
