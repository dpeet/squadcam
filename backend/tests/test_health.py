"""health: failure alerts from real DGX/ASR calls and the confirm-then-DM state machine.

The Slack notifier is faked everywhere, and the DGX is faked at urlopen. Covers the
mapping from call_vlm and transcribe outcomes to states (including the kinds that
record nothing), that an outage costs exactly one failing and one recovered DM, that
a failed DM is retried on the next call, and that call_vlm reports every call.
"""

from __future__ import annotations

import io
import json
import urllib.error
from email.message import Message
from typing import ClassVar

import pytest

from squadcam_backend import detect, export_slack, health
from squadcam_backend.config import Settings

ON = Settings(detect_enabled=True, dgx_base_url="http://dgx.test:8444", dgx_model="auto-vision",
              asr_enabled=True, asr_base_url="http://asr.test:8443", health_confirm_calls=1)


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch):
    monkeypatch.setattr(health, "_services",
                        {"DGX": health.ServiceHealth("DGX"), "ASR": health.ServiceHealth("ASR")})


@pytest.fixture
def dms(monkeypatch) -> list:
    sent: list = []
    monkeypatch.setattr(export_slack, "notify_health",
                        lambda settings, **kw: sent.append((kw["service"], kw["status"])))
    return sent


TWO = ON.model_copy(update={"health_confirm_calls": 2})


def test_one_blip_never_dms_when_two_calls_must_agree(dms):
    svc = health.ServiceHealth("DGX")
    for status in ("unreachable", "ok", "unreachable", "ok"):
        health.observe(svc, status, None, TWO)
    assert dms == [] and svc.confirmed == "ok"


def test_an_outage_dms_once_down_and_once_recovered(dms):
    svc = health.ServiceHealth("DGX")
    for status in ["unreachable"] * 2 + ["no_vision"] * 10 + ["ok"] * 3:
        health.observe(svc, status, None, ON)
    # unreachable -> no_vision is a change too: the fix differs (wait vs load a model).
    assert dms == [("DGX", "unreachable"), ("DGX", "no_vision"), ("DGX", "ok")]


def test_a_failed_dm_retries_on_the_next_call(monkeypatch):
    calls: list = []

    def _flaky(settings, **kw):
        calls.append(kw["status"])
        if len(calls) == 1:
            raise RuntimeError("slack down")

    monkeypatch.setattr(export_slack, "notify_health", _flaky)
    svc = health.ServiceHealth("ASR")
    for _ in range(3):
        health.observe(svc, "down", None, ON)
    assert calls == ["down", "down"] and svc.confirmed == "down"


def test_notify_health_text(monkeypatch):
    posted: list = []

    class _Client:
        def conversations_open(self, users):
            return {"channel": {"id": "D1"}}

        def chat_postMessage(self, channel, text):
            posted.append(text)

    monkeypatch.setattr(export_slack, "_web_client", lambda s: _Client())
    s = ON.model_copy(update={"slack_bot_token": "x", "slack_app_token": "y",
                              "slack_channel": "C1", "slack_owner_user_id": "U1"})
    export_slack.notify_health(s, service="DGX", status="no_vision", previous="ok", detail="503 body")
    export_slack.notify_health(s, service="DGX", status="ok", previous="no_vision", detail=None)
    assert "DGX is failing" in posted[0] and "no vision capacity" in posted[0] and "Gemini" in posted[0]
    assert "DGX recovered" in posted[1]


def test_record_dgx_maps_call_vlm_kinds(dms):
    health.record_dgx({"error": "dgx_no_vision", "error_detail": {"status": 503}}, ON)
    health.record_dgx({"error": "dgx_unreachable"}, ON)
    health.record_dgx({"error": "dgx_http_error"}, ON)
    health.record_dgx({"finish_reason": "stop"}, ON)
    assert dms == [("DGX", "no_vision"), ("DGX", "unreachable"), ("DGX", "error"), ("DGX", "ok")]


@pytest.mark.parametrize("kind", ["dgx_backend_failed", "dgx_upstream_error"])
def test_record_dgx_maps_router_failures_to_error(dms, kind):
    health.record_dgx({"error": kind}, ON)
    assert dms == [("DGX", "error")]


@pytest.mark.parametrize("kind", ["dgx_cooldown", "dgx_timeout", "dgx_busy", "truncated_json", "bad_json"])
def test_record_dgx_ignores_kinds_that_are_not_a_failing_dgx(dms, kind):
    health.record_dgx({"error": kind}, ON)
    assert dms == [] and health._services["DGX"].streak == 0


def test_record_asr(dms):
    health.record_asr({"asr_error": "asr_no_rendition"}, ON)  # not the service: nothing
    health.record_asr({"asr_error": "asr_timeout", "asr_error_detail": {"type": "TimeoutError"}}, ON)
    health.record_asr({}, ON)  # a transcript or a silent clip: working
    assert dms == [("ASR", "down"), ("ASR", "ok")]


def _http_error(code: int, body: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("http://x", code, "err", Message(), io.BytesIO(body.encode()))


class _Resp(io.BytesIO):
    """A 200 body; BytesIO is already a context manager."""

    headers: ClassVar[dict] = {}


def test_call_vlm_reports_each_real_call(monkeypatch, dms):
    """A router 503 then a 200, with no diag passed: one failing and one recovered DM."""
    outcomes = [_http_error(503, '{"error": {"code": "no_capacity", "type": "router_error"}}'),
                {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]}]
    monkeypatch.setattr(detect, "_probe_dgx", lambda base, timeout: [])
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)

    def _open(req, timeout=None):
        out = outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return _Resp(json.dumps(out).encode())

    monkeypatch.setattr(detect.urllib.request, "urlopen", _open)
    detect.call_vlm([{"role": "user", "content": "x"}], ON)
    detect.call_vlm([{"role": "user", "content": "x"}], ON)
    assert dms == [("DGX", "no_vision"), ("DGX", "ok")]
