"""Tests for `SQUADCAM_ROSTER` validation and `seed.seed()` behavior."""

from __future__ import annotations

import json
import logging

import pytest
from pydantic import ValidationError
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from squadcam_backend import seed
from squadcam_backend.config import Settings, get_settings
from squadcam_backend.models import Game, Gamertag, User


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    """Clear `get_settings`'s lru_cache before and after every test so env-var
    rosters never leak across tests.
    """
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _make_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    return engine


def _sample_roster() -> dict:
    return {
        "users": [
            {
                "gamertag": "PlayerOne",
                "real_name": "Alex",
                "tz": "America/Los_Angeles",
                "resilio_folder": "pc-one",
                "login": "alex@test.invalid",
                "slack_user_id": "U00000001",
            },
            {
                "gamertag": "PlayerTwo",
                "real_name": "Sam",
                "tz": "America/New_York",
                "resilio_folder": "pc-two",
                "login": "Sam@test.invalid",
                "slack_user_id": "U00000002",
            },
        ],
        "gamertags": [
            {"owner": "PlayerOne", "platform": "pc", "tag": "PlayerOne"},
            {"owner": "PlayerTwo", "platform": "pc", "tag": "PlayerTwo"},
            {"owner": "PlayerTwo", "platform": "xbox", "tag": "PlayerTwoXbox"},
        ],
        "game_channels": {
            "Battlefield 6": "C00000001",
        },
    }


# --- Roster validation -------------------------------------------------------


def test_roster_rejects_missing_required_user_field(monkeypatch):
    bad = _sample_roster()
    del bad["users"][0]["resilio_folder"]
    monkeypatch.setenv("SQUADCAM_ROSTER", json.dumps(bad))

    with pytest.raises(ValidationError, match="resilio_folder"):
        Settings()


def test_roster_rejects_blank_required_user_field(monkeypatch):
    bad = _sample_roster()
    bad["users"][0]["tz"] = "   "
    monkeypatch.setenv("SQUADCAM_ROSTER", json.dumps(bad))

    with pytest.raises(ValidationError, match="tz"):
        Settings()


@pytest.mark.parametrize("second_tag", ["PlayerOne", "playerone"])
def test_roster_rejects_duplicate_gamertags(monkeypatch, second_tag):
    bad = _sample_roster()
    bad["users"][1]["gamertag"] = second_tag
    bad["gamertags"] = []
    monkeypatch.setenv("SQUADCAM_ROSTER", json.dumps(bad))

    with pytest.raises(ValidationError, match="gamertag"):
        Settings()


def test_roster_rejects_duplicate_logins_case_insensitively(monkeypatch):
    bad = _sample_roster()
    bad["users"][1]["login"] = "ALEX@test.invalid"
    monkeypatch.setenv("SQUADCAM_ROSTER", json.dumps(bad))

    with pytest.raises(ValidationError, match="login"):
        Settings()


def test_roster_rejects_gamertag_with_unknown_owner(monkeypatch):
    bad = _sample_roster()
    bad["gamertags"].append({"owner": "GhostPlayer", "platform": "pc", "tag": "GhostPlayer"})
    monkeypatch.setenv("SQUADCAM_ROSTER", json.dumps(bad))

    with pytest.raises(ValidationError, match="owner"):
        Settings()


def test_roster_rejects_example_slack_user_id(monkeypatch):
    bad = _sample_roster()
    bad["users"][0]["slack_user_id"] = "UEXAMPLE1"
    monkeypatch.setenv("SQUADCAM_ROSTER", json.dumps(bad))

    with pytest.raises(ValidationError, match="slack_user_id"):
        Settings()


def test_roster_rejects_example_game_channel(monkeypatch):
    bad = _sample_roster()
    bad["game_channels"]["Battlefield 6"] = "CEXAMPLE1"
    monkeypatch.setenv("SQUADCAM_ROSTER", json.dumps(bad))

    with pytest.raises(ValidationError, match="game_channels"):
        Settings()


@pytest.mark.parametrize("bad_login", ["alex@example", "ALEX@EXAMPLE"])
def test_roster_rejects_example_login(monkeypatch, bad_login):
    bad = _sample_roster()
    bad["users"][0]["login"] = bad_login
    monkeypatch.setenv("SQUADCAM_ROSTER", json.dumps(bad))

    with pytest.raises(ValidationError, match="login"):
        Settings()


def test_roster_allows_optional_login_and_slack_user_id(monkeypatch):
    payload = _sample_roster()
    payload["users"][0]["login"] = None
    payload["users"][0]["slack_user_id"] = None
    payload["users"][1]["login"] = None
    monkeypatch.setenv("SQUADCAM_ROSTER", json.dumps(payload))

    settings = Settings()
    assert settings.roster is not None
    assert len(settings.roster.users) == 2
    assert settings.roster.users[0].login is None
    assert settings.roster.users[0].slack_user_id is None


# --- seed() behavior ---------------------------------------------------------


def test_seed_without_roster_seeds_games_only_and_logs_warning(monkeypatch, caplog):
    engine = _make_engine()
    monkeypatch.setattr(seed, "engine", engine)
    monkeypatch.delenv("SQUADCAM_ROSTER", raising=False)
    get_settings.cache_clear()

    with caplog.at_level(logging.WARNING, logger="squadcam.seed"):
        seed.seed()

    assert any("no SQUADCAM_ROSTER set: seeding games only" in r.message for r in caplog.records)
    with Session(engine) as s:
        assert s.exec(select(User)).all() == []
        assert s.exec(select(Gamertag)).all() == []
        games = s.exec(select(Game)).all()
        assert len(games) == len(seed._GAMES)
        assert all(g.slack_channel is None for g in games)


def test_seed_with_roster_inserts_users_and_gamertags_idempotently(monkeypatch):
    engine = _make_engine()
    monkeypatch.setattr(seed, "engine", engine)
    monkeypatch.setenv("SQUADCAM_ROSTER", json.dumps(_sample_roster()))
    get_settings.cache_clear()

    seed.seed()
    seed.seed()

    with Session(engine) as s:
        users = s.exec(select(User)).all()
        gamertags = s.exec(select(Gamertag)).all()
        bf6 = s.exec(select(Game).where(Game.name == "Battlefield 6")).one()
        peak = s.exec(select(Game).where(Game.name == "PEAK")).one()

    assert {u.gamertag for u in users} == {"PlayerOne", "PlayerTwo"}
    assert len(users) == 2
    assert {(gt.platform, gt.tag) for gt in gamertags} == {
        ("pc", "PlayerOne"),
        ("pc", "PlayerTwo"),
        ("xbox", "PlayerTwoXbox"),
    }
    assert len(gamertags) == 3
    assert bf6.slack_channel == "C00000001"
    assert peak.slack_channel is None


def test_seed_backfills_null_slack_user_id_without_overwriting_existing(monkeypatch):
    engine = _make_engine()
    monkeypatch.setattr(seed, "engine", engine)
    monkeypatch.setenv("SQUADCAM_ROSTER", json.dumps(_sample_roster()))
    get_settings.cache_clear()

    with Session(engine) as s:
        s.add(
            User(
                gamertag="PlayerOne",
                real_name="Alex",
                tz="America/Los_Angeles",
                resilio_folder="pc-one",
                login="alex@test.invalid",
                slack_user_id=None,
            )
        )
        s.add(
            User(
                gamertag="PlayerTwo",
                real_name="Sam",
                tz="America/New_York",
                resilio_folder="pc-two",
                login="Sam@test.invalid",
                slack_user_id="U_HAND_EDITED",
            )
        )
        s.commit()

    seed.seed()

    with Session(engine) as s:
        p1 = s.exec(select(User).where(User.gamertag == "PlayerOne")).one()
        p2 = s.exec(select(User).where(User.gamertag == "PlayerTwo")).one()

    assert p1.slack_user_id == "U00000001"
    assert p2.slack_user_id == "U_HAND_EDITED"


def test_game_channels_fills_null_and_never_overwrites_set_channel(monkeypatch):
    engine = _make_engine()
    monkeypatch.setattr(seed, "engine", engine)
    payload = _sample_roster()
    payload["game_channels"] = {
        "Battlefield 6": "C00000001",
        "PEAK": "C00000002",
    }
    monkeypatch.setenv("SQUADCAM_ROSTER", json.dumps(payload))
    get_settings.cache_clear()

    with Session(engine) as s:
        s.add(Game(name="Battlefield 6", aliases=["Battlefield 6", "BF6"], slack_channel=None))
        s.add(Game(name="PEAK", aliases=["PEAK"], slack_channel="C_EXISTING"))
        s.commit()

    seed.seed()

    with Session(engine) as s:
        bf6 = s.exec(select(Game).where(Game.name == "Battlefield 6")).one()
        peak = s.exec(select(Game).where(Game.name == "PEAK")).one()
        assert bf6.slack_channel == "C00000001"
        assert peak.slack_channel == "C_EXISTING"
        bf6.slack_channel = "C_CHANGED"
        s.add(bf6)
        s.commit()

    seed.seed()

    with Session(engine) as s:
        bf6 = s.exec(select(Game).where(Game.name == "Battlefield 6")).one()
        assert bf6.slack_channel == "C_CHANGED"
