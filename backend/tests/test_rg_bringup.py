"""rg_bringup: the router's `POST /v1/bringup` calls (router-next contract).

urlopen is faked everywhere (the live endpoint starts real capacity). Covers inert
gating, the cooldown skip, the single in-flight warm-up, the 5-min throttle after
every outcome, the request shape (no `family`/`node`/`caller`, which answer 400),
polling a 202 `starting` answer to `serving`, the polling budget, the router's error
codes and their log levels, timeouts logged as "outcome unknown", defensive parsing,
bulk's HTTP timeout, and `_last_ready_hold_end` only moving forward.
"""

from __future__ import annotations

import io
import json
import logging
import threading
import time
from datetime import UTC, datetime
from email.message import Message

import pytest

from squadcam_backend import detect, rg_bringup
from squadcam_backend.config import Settings

RG = Settings(detect_enabled=True, dgx_base_url="http://dgx.test:8444", dgx_model="auto-vision",
              rg_bringup_enabled=True, rg_bulk_wait_s=900)
_URL = "http://dgx.test:8444/v1/bringup"
_POLL = "/v1/bringup/rg-api/244013"
_SERVING = {"status": "serving", "profile": "flash-next-gh200", "model": "qwen3.8-flash-next",
            "node": "violet1", "ctx_limit": 150000, "hold_ends_at": "2026-11-18T14:00:00Z"}
_STARTING = {"status": "starting", "profile": "flash-next-gh200", "adapter": "rg-api",
             "job": "244013", "poll": _POLL}


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(rg_bringup, "_next_warmup_at", 0.0)
    monkeypatch.setattr(rg_bringup, "_last_ready_hold_end", None)
    monkeypatch.setattr(rg_bringup, "_in_flight", False)
    monkeypatch.setattr(rg_bringup, "_POLL_INTERVAL_S", 0.0)
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)


class _Resp:
    def __init__(self, body: object, status: int = 200):
        self._b = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.status = status
        self.headers = {}
    def read(self, *a):
        return self._b
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


def _router_error(status: int, code: str, retry_after: str | None = None):
    headers = Message()
    if retry_after:
        headers["Retry-After"] = retry_after
    body = json.dumps({"error": {"message": f"{code} message", "type": "router_error",
                                 "code": code}}).encode()
    return detect.urllib.error.HTTPError(_URL, status, code, headers, io.BytesIO(body))


def _fake(monkeypatch, *outcomes) -> list[dict]:
    """urlopen answering successive calls with `outcomes` (the last repeats): a body
    (200), a `(status, body)` pair, or an exception to raise. Returns the recorded
    calls (url, method, payload, timeout)."""
    from squadcam_backend.dgx_http import user_agent

    calls: list[dict] = []
    def _open(req, timeout):
        assert req.get_header("User-agent") == user_agent("rg-bringup")
        assert req.get_header("Origin") is None  # router-next refuses one with 403
        calls.append({"url": req.get_full_url(), "method": req.get_method(), "timeout": timeout,
                      "payload": json.loads(req.data) if req.data else None,
                      "content_type": req.get_header("Content-type"),
                      "attended": req.get_header("X-attended")})
        outcome = outcomes[min(len(calls), len(outcomes)) - 1]
        if isinstance(outcome, BaseException):
            raise outcome
        if isinstance(outcome, tuple):
            return _Resp(outcome[1], outcome[0])
        return _Resp(outcome)
    monkeypatch.setattr(rg_bringup.urllib.request, "urlopen", _open)
    return calls


@pytest.mark.parametrize("settings", [
    Settings(detect_enabled=True, dgx_base_url="http://dgx.test:8444", dgx_model="auto-vision"),
    Settings(detect_enabled=False, dgx_base_url="http://dgx.test:8444", rg_bringup_enabled=True),
    Settings(detect_enabled=True, dgx_base_url="http://dgx.test", dgx_model="qwen3.8-27b-vl",
             rg_bringup_enabled=True),
])
def test_inert_unless_enabled_configured_and_router_alias(monkeypatch, settings):
    calls = _fake(monkeypatch, _SERVING)
    assert rg_bringup.warmup(settings) is None
    assert rg_bringup.bulk(settings) is None
    assert calls == []


def test_warmup_skipped_during_dgx_cooldown(monkeypatch):
    calls = _fake(monkeypatch, _SERVING)
    monkeypatch.setattr(detect, "_cooldown_until", time.monotonic() + 100)
    assert rg_bringup.warmup(RG) is None
    assert calls == []


def test_warmup_posts_the_contract_payload(monkeypatch):
    calls = _fake(monkeypatch, _SERVING)
    thread = rg_bringup.warmup(RG)
    assert thread is not None and thread.daemon
    thread.join(5)
    assert calls == [{"url": _URL, "method": "POST", "timeout": 75.0,
                      "content_type": "application/json", "attended": "false", "payload": {
                          "target": "auto-vision", "mode": "warmup", "min_ctx": 128000,
                          "duration": "2h"}}]
    assert rg_bringup._in_flight is False


def test_starting_is_polled_until_serving(monkeypatch):
    calls = _fake(monkeypatch, (202, _STARTING), (202, _STARTING), _SERVING)
    out = rg_bringup._warmup_blocking(RG)
    assert out is not None and out["status"] == "serving" and out["node"] == "violet1"
    assert [(c["method"], c["url"]) for c in calls] == [
        ("POST", _URL), ("GET", f"http://dgx.test:8444{_POLL}"),
        ("GET", f"http://dgx.test:8444{_POLL}")]
    assert [c["attended"] for c in calls] == ["false", None, None]  # the router checks only the POST
    assert rg_bringup._last_ready_hold_end == datetime(2026, 11, 18, 14, 0, tzinfo=UTC)


def test_unverified_is_polled_like_starting(monkeypatch):
    calls = _fake(monkeypatch, (202, {**_STARTING, "status": "unverified"}), _SERVING)
    out = rg_bringup._warmup_blocking(RG)
    assert out is not None and out["status"] == "serving" and len(calls) == 2


@pytest.mark.parametrize("body", [{**_SERVING, "hold_ends_at": "9999-12-31T23:59:59-14:00"},
                                  b"[" * 100000])
def test_hostile_bodies_never_raise(monkeypatch, body):
    _fake(monkeypatch, body)
    out = rg_bringup._warmup_blocking(RG)  # an overflowing end reads as None; deep nesting is an error
    assert out is None or out["hold_ends_at"] is None


def test_polling_stops_at_the_wait_budget(monkeypatch):
    calls = _fake(monkeypatch, (202, _STARTING))
    monkeypatch.setattr(rg_bringup, "_POLL_INTERVAL_S", 10.0)
    out = rg_bringup._warmup_blocking(RG.model_copy(update={"rg_bulk_wait_s": 5}))
    assert out is not None and out["status"] == "starting" and out["poll"] == _POLL
    assert len(calls) == 1  # the next poll would have passed the budget


def test_a_poll_that_fails_is_an_error(monkeypatch):
    _fake(monkeypatch, (202, _STARTING), _router_error(502, "launch_failed"))
    assert rg_bringup._warmup_blocking(RG) is None


@pytest.mark.parametrize("body", [{**_STARTING, "poll": None}, {**_STARTING, "poll": "/elsewhere"},
                                  {"status": "serving"}])
def test_a_202_without_a_bringup_poll_path_is_an_error(monkeypatch, body):
    calls = _fake(monkeypatch, (202, body))
    assert rg_bringup._warmup_blocking(RG) is None
    assert len(calls) == 1


def test_200_ready_reads_as_serving(monkeypatch):
    # DESIGN.md's name for an automatic reuse's 200; README says `serving`.
    _fake(monkeypatch, {**_SERVING, "status": "ready"})
    out = rg_bringup.bulk(RG)
    assert out is not None and out["status"] == "serving"


def test_only_one_warmup_in_flight(monkeypatch):
    started, release = threading.Event(), threading.Event()
    calls: list = []
    def _open(req, timeout):
        calls.append(req)
        started.set()
        release.wait(5)
        return _Resp(_SERVING)
    monkeypatch.setattr(rg_bringup.urllib.request, "urlopen", _open)
    first = rg_bringup.warmup(RG)
    assert first is not None and started.wait(5)
    monkeypatch.setattr(rg_bringup, "_next_warmup_at", 0.0)  # isolate the in-flight guard
    assert rg_bringup.warmup(RG) is None
    release.set()
    first.join(5)
    assert len(calls) == 1 and rg_bringup._in_flight is False


@pytest.mark.parametrize("outcome", [
    _SERVING,
    _router_error(503, "none_idle", "60"),
    b"<html>not json",
    detect.urllib.error.HTTPError(_URL, 404, "Not Found", Message(), None),
    detect.urllib.error.URLError("refused"),
    TimeoutError("timed out"),
], ids=["serving", "none_idle", "malformed", "404", "unreachable", "timeout"])
def test_every_outcome_throttles_the_next_warmup(monkeypatch, outcome):
    calls = _fake(monkeypatch, outcome)
    rg_bringup._warmup_blocking(RG)  # never raises, whatever the outcome
    assert rg_bringup._next_warmup_at > time.monotonic() + 250
    assert rg_bringup.warmup(RG) is None
    assert len(calls) == 1


def test_bulk_outcome_throttles_warmup_too(monkeypatch):
    calls = _fake(monkeypatch, _router_error(503, "none_with_ctx", "60"))
    assert rg_bringup.bulk(RG) is None
    assert rg_bringup.warmup(RG) is None
    assert len(calls) == 1


@pytest.mark.parametrize(("error", "level"), [
    (_router_error(503, "none_idle", "60"), logging.WARNING),
    (_router_error(502, "launch_failed"), logging.WARNING),
    (_router_error(504, "timeout"), logging.WARNING),
    (_router_error(400, "bad_input"), logging.ERROR),
    (_router_error(413, "body_too_large"), logging.ERROR),
], ids=["503", "502", "504", "400", "413"])
def test_router_errors_log_their_code(monkeypatch, caplog, error, level):
    _fake(monkeypatch, error)
    with caplog.at_level(logging.WARNING, logger="squadcam.rg_bringup"):
        assert rg_bringup._warmup_blocking(RG) is None
    [record] = caplog.records
    assert record.levelno == level and f"code={error.msg}" in record.getMessage()


@pytest.mark.parametrize("exc", [TimeoutError("timed out"),
                                 detect.urllib.error.URLError(TimeoutError("timed out"))])
def test_timeout_is_logged_as_outcome_unknown(monkeypatch, caplog, exc):
    _fake(monkeypatch, exc)
    with caplog.at_level(logging.WARNING, logger="squadcam.rg_bringup"):
        assert rg_bringup._warmup_blocking(RG) is None
    assert "outcome unknown" in caplog.text


def test_404_logs_one_warning_per_throttle_window(monkeypatch, caplog):
    calls = _fake(monkeypatch, detect.urllib.error.HTTPError(_URL, 404, "Not Found", Message(), None))
    with caplog.at_level(logging.WARNING, logger="squadcam.rg_bringup"):
        assert rg_bringup._warmup_blocking(RG) is None
        for _ in range(5):
            assert rg_bringup.warmup(RG) is None
    assert len(calls) == 1
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


@pytest.mark.parametrize("body", [b"not json", [1, 2], {"status": None}, {"status": "weird"}, None])
def test_malformed_body_is_an_error(monkeypatch, body):
    _fake(monkeypatch, body)
    assert rg_bringup.bulk(RG) is None
    assert rg_bringup._last_ready_hold_end is None


def test_null_and_wrong_shape_fields_read_as_none(monkeypatch):
    _fake(monkeypatch, {"status": "serving", "node": None, "ctx_limit": True,
                        "hold_ends_at": "soon", "model": 7, "job": None})
    out = rg_bringup.bulk(RG)
    assert out == {"status": "serving", "node": None, "ctx_limit": None, "hold_ends_at": None,
                   "model": None, "profile": None, "job": None, "poll": None}
    assert rg_bringup._last_ready_hold_end is None


def test_numeric_job_id_is_kept_as_text(monkeypatch):
    _fake(monkeypatch, {**_SERVING, "job": 165472})
    out = rg_bringup.bulk(RG)
    assert out is not None and out["job"] == "165472"


def test_bulk_sends_wait_seconds_and_a_longer_http_timeout(monkeypatch):
    calls = _fake(monkeypatch, _SERVING)
    out = rg_bringup.bulk(RG)
    assert out is not None and out["node"] == "violet1" and out["ctx_limit"] == 150000
    assert calls[0]["url"] == _URL
    assert calls[0]["payload"] == {"target": "auto-vision", "mode": "bulk", "min_ctx": 128000,
                                   "duration": "2h", "wait_seconds": 900}
    assert calls[0]["timeout"] == 900 + 120


def test_last_ready_hold_end_only_advances_on_serving(monkeypatch):
    _fake(monkeypatch, _SERVING)
    rg_bringup.bulk(RG)
    first = datetime(2026, 11, 18, 14, 0, tzinfo=UTC)
    assert rg_bringup._last_ready_hold_end == first
    _fake(monkeypatch, {**_SERVING, "hold_ends_at": "2026-11-18T16:00:00Z"})
    rg_bringup._warmup_blocking(RG)
    assert rg_bringup._last_ready_hold_end == datetime(2026, 11, 18, 16, 0, tzinfo=UTC)
    _fake(monkeypatch, {**_SERVING, "hold_ends_at": "2026-11-18T15:00:00Z"})  # earlier: kept
    rg_bringup._warmup_blocking(RG)
    monkeypatch.setattr(rg_bringup, "_POLL_INTERVAL_S", 10.0)
    _fake(monkeypatch, (202, {**_STARTING, "hold_ends_at": "2026-11-18T18:00:00Z"}))
    rg_bringup._warmup_blocking(RG.model_copy(update={"rg_bulk_wait_s": 5}))  # not serving
    assert rg_bringup._last_ready_hold_end == datetime(2026, 11, 18, 16, 0, tzinfo=UTC)
