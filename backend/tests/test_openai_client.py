"""Unit tests for openai_client (Chat Completions + audio transcription), OpenAI config/redaction,
and the errors.describe body-preservation regression for detect._http_error_detail.

Every HTTP call is faked via `monkeypatch` on `openai_client.urllib.request.urlopen` — no network.
"""

from __future__ import annotations

import http.client
import io
import json
import logging
import urllib.error
from email.message import Message
from typing import Any, Self

import pytest

from squadcam_backend import detect, openai_client
from squadcam_backend.config import Settings
from squadcam_backend.dgx_http import VERSION
from squadcam_backend.errors import describe, redact

FAKE_OPENAI_KEY = "sk-proj-" + "AbCdEf1234567890GhIjKlMnOpQrStUvWxYz"
OPENAI_ON = Settings(openai_api_key_paid=FAKE_OPENAI_KEY)
OPENAI_OFF = Settings(openai_api_key_paid=None)

_MESSAGES = [
    {"role": "system", "content": "Return JSON."},
    {"role": "user", "content": [{"type": "text", "text": "score this clip"}]},
]


class _FakeResp:
    def __init__(self, payload: Any, raw: bytes | None = None):
        self._b = raw if raw is not None else json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._b

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *a: object) -> bool:
        return False


def _http_error(
    status: int,
    body: dict[str, Any] | bytes | None = None,
    *,
    url: str = "https://api.openai.com/v1/chat/completions",
    reason: str = "Error",
) -> urllib.error.HTTPError:
    if isinstance(body, dict):
        fp: io.BytesIO | None = io.BytesIO(json.dumps(body).encode("utf-8"))
    elif isinstance(body, bytes):
        fp = io.BytesIO(body)
    else:
        fp = None
    return urllib.error.HTTPError(url, status, reason, Message(), fp)


def _mock_urlopen(monkeypatch: pytest.MonkeyPatch, payload: Any, *, raw: bytes | None = None):
    captured: dict[str, Any] = {}

    def _open(req, timeout):
        captured["req"] = req
        captured["timeout"] = timeout
        return _FakeResp(payload, raw=raw)

    monkeypatch.setattr(openai_client.urllib.request, "urlopen", _open)
    return captured


def _urlopen_raises(monkeypatch: pytest.MonkeyPatch, exc: BaseException) -> None:
    def _raise(req, timeout):
        raise exc

    monkeypatch.setattr(openai_client.urllib.request, "urlopen", _raise)


# --- config + conftest isolation ----------------------------------------------


def test_openai_settings_defaults_and_configured_property():
    bare = Settings()
    assert bare.openai_configured is False
    assert bare.openai_model == "gpt-6-luna"
    assert bare.openai_asr_model == "whisper-1"
    assert bare.openai_timeout_s == 120.0
    assert bare.openai_max_completion_tokens == 16000
    assert Settings(openai_api_key_paid="").openai_configured is False
    assert OPENAI_ON.openai_configured is True


# --- chat: request shape + happy path -----------------------------------------


def test_chat_request_body_headers_and_usage(monkeypatch, caplog):
    payload = {
        "model": "gpt-6-luna-2026-11-01",
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": '{"title": "Clutch"}'},
            }
        ],
        "usage": {
            "prompt_tokens": 1234,
            "completion_tokens": 456,
            "completion_tokens_details": {"reasoning_tokens": 300},
        },
    }
    captured = _mock_urlopen(monkeypatch, payload)
    diag: dict[str, Any] = {}

    with caplog.at_level(logging.INFO, logger="squadcam.openai"):
        out = openai_client.chat(_MESSAGES, OPENAI_ON, diag, timeout_s=45.0, label="clip 42")

    assert out == '{"title": "Clutch"}'
    req = captured["req"]
    assert req.full_url == "https://api.openai.com/v1/chat/completions"
    assert req.get_method() == "POST"
    assert captured["timeout"] == 45.0
    assert req.get_header("Authorization") == f"Bearer {FAKE_OPENAI_KEY}"
    assert req.get_header("Content-type") == "application/json"
    assert req.get_header("User-agent") == f"squadcam/{VERSION} (openai)"
    assert req.get_header("X-attended") is None
    assert req.get_header("X-session-affinity") is None

    sent = json.loads(req.data.decode("utf-8"))
    assert "temperature" not in sent
    assert sent["model"] == "gpt-6-luna"
    assert sent["reasoning_effort"] == "low"
    assert sent["max_completion_tokens"] == 16000
    assert sent["response_format"] == {"type": "json_object"}
    assert sent["messages"] == _MESSAGES

    assert diag["openai_model"] == "gpt-6-luna-2026-11-01"
    assert diag["finish_reason"] == "stop"
    assert diag["content_chars"] == len('{"title": "Clutch"}')
    assert diag["openai_usage"] == {
        "prompt_tokens": 1234,
        "completion_tokens": 456,
        "reasoning_tokens": 300,
    }
    assert isinstance(diag["openai_latency_s"], float)
    assert "error" not in diag

    info_lines = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
    assert len(info_lines) == 1
    assert "clip 42: answered by OPENAI (paid)" in info_lines[0]
    assert "gpt-6-luna-2026-11-01" in info_lines[0]


def test_chat_usage_without_completion_tokens_details(monkeypatch):
    payload = {
        "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }
    _mock_urlopen(monkeypatch, payload)
    diag: dict[str, Any] = {}
    assert openai_client.chat(_MESSAGES, OPENAI_ON, diag, timeout_s=30.0) == "{}"
    assert diag["openai_model"] == "gpt-6-luna"
    assert diag["openai_usage"] == {"prompt_tokens": 10, "completion_tokens": 5}


# --- chat: 200 response checks (refusal -> truncation -> missing content) -----


def test_chat_checks_refusal_before_truncation(monkeypatch, caplog):
    payload = {
        "model": "gpt-6-luna",
        "choices": [
            {
                "finish_reason": "length",
                "message": {"content": None, "refusal": "I cannot assist with that."},
            }
        ],
    }
    _mock_urlopen(monkeypatch, payload)
    diag: dict[str, Any] = {}
    with caplog.at_level(logging.WARNING, logger="squadcam.openai"):
        assert openai_client.chat(_MESSAGES, OPENAI_ON, diag, timeout_s=30.0) is None
    assert diag["error"] == "openai_refused"
    assert "cannot assist" in diag["error_detail"]["message"]
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_chat_truncation_returns_none(monkeypatch, caplog):
    payload = {
        "model": "gpt-6-luna",
        "choices": [
            {
                "finish_reason": "length",
                "message": {"content": '{"title": "cut off'},
            }
        ],
    }
    _mock_urlopen(monkeypatch, payload)
    diag: dict[str, Any] = {}
    with caplog.at_level(logging.WARNING, logger="squadcam.openai"):
        assert openai_client.chat(_MESSAGES, OPENAI_ON, diag, timeout_s=30.0) is None
    assert diag["error"] == "openai_truncated"
    assert diag["finish_reason"] == "length"
    assert any(r.levelno == logging.WARNING for r in caplog.records)


@pytest.mark.parametrize(
    "payload",
    [
        {"choices": [{"finish_reason": "stop", "message": {"content": None}}]},
        {"choices": [{"finish_reason": "stop", "message": {}}]},
        {"choices": [{"finish_reason": "stop", "message": {"content": 123}}]},
        {"choices": []},
        ["not", "a", "dict"],
    ],
)
def test_chat_missing_or_invalid_content_returns_bad_body(monkeypatch, payload):
    _mock_urlopen(monkeypatch, payload)
    diag: dict[str, Any] = {}
    assert openai_client.chat(_MESSAGES, OPENAI_ON, diag, timeout_s=30.0) is None
    assert diag["error"] == "openai_bad_body"


# --- chat: HTTP + transport + JSON errors -------------------------------------


@pytest.mark.parametrize(
    ("exc", "expected_kind", "expected_level"),
    [
        (
            _http_error(
                429,
                {
                    "error": {
                        "code": "insufficient_quota",
                        "type": "insufficient_quota",
                        "message": "You exceeded your current quota.",
                    }
                },
            ),
            "openai_quota",
            logging.ERROR,
        ),
        (
            _http_error(
                429,
                {
                    "error": {
                        "code": "billing_hard_limit_reached",
                        "type": "billing_hard_limit_reached",
                        "message": "Hard limit reached.",
                    }
                },
            ),
            "openai_quota",
            logging.ERROR,
        ),
        (
            _http_error(
                429,
                {
                    "error": {
                        "code": "slow_down",
                        "type": "rate_limit_error",
                        "message": "Slow down.",
                    }
                },
            ),
            "openai_overloaded",
            logging.WARNING,
        ),
        (
            _http_error(
                429,
                {
                    "error": {
                        "code": "rate_limit_exceeded",
                        "type": "rate_limit_error",
                        "message": "Rate limit reached.",
                    }
                },
            ),
            "openai_overloaded",
            logging.WARNING,
        ),
        (
            _http_error(502, b"<html>Bad Gateway</html>"),
            "openai_overloaded",
            logging.WARNING,
        ),
        (
            _http_error(
                503,
                {"error": {"code": None, "type": "server_error", "message": "Overloaded."}},
            ),
            "openai_overloaded",
            logging.WARNING,
        ),
        (
            _http_error(
                400,
                {
                    "error": {
                        "code": "invalid_request_error",
                        "type": "invalid_request_error",
                        "message": "Unsupported parameter.",
                    }
                },
            ),
            "openai_http_error",
            logging.ERROR,
        ),
        (
            _http_error(
                401,
                {
                    "error": {
                        "code": "invalid_api_key",
                        "type": "invalid_request_error",
                        "message": "Incorrect API key.",
                    }
                },
            ),
            "openai_http_error",
            logging.ERROR,
        ),
        (urllib.error.URLError("connection refused"), "openai_unreachable", logging.WARNING),
        (
            urllib.error.URLError(TimeoutError("connect timed out")),
            "openai_timeout",
            logging.WARNING,
        ),
        (TimeoutError("read timed out"), "openai_timeout", logging.WARNING),
        (
            http.client.RemoteDisconnected("Remote end closed connection"),
            "openai_unreachable",
            logging.WARNING,
        ),
    ],
)
def test_chat_error_classification_and_log_levels(
    monkeypatch, caplog, exc, expected_kind, expected_level
):
    _urlopen_raises(monkeypatch, exc)
    diag: dict[str, Any] = {}
    with caplog.at_level(logging.WARNING, logger="squadcam.openai"):
        assert openai_client.chat(_MESSAGES, OPENAI_ON, diag, timeout_s=30.0) is None
    assert diag["error"] == expected_kind
    assert isinstance(diag["error_detail"], dict)
    assert any(r.levelno == expected_level for r in caplog.records)


def test_chat_invalid_json_returns_bad_body(monkeypatch):
    _mock_urlopen(monkeypatch, None, raw=b"<html>not json</html>")
    diag: dict[str, Any] = {}
    assert openai_client.chat(_MESSAGES, OPENAI_ON, diag, timeout_s=30.0) is None
    assert diag["error"] == "openai_bad_body"
    assert diag["error_detail"]["type"] == "JSONDecodeError"


def test_chat_never_raises_on_unexpected_exception(monkeypatch):
    _urlopen_raises(monkeypatch, RuntimeError("boom"))
    diag: dict[str, Any] = {}
    assert openai_client.chat(_MESSAGES, OPENAI_ON, diag, timeout_s=30.0) is None
    assert diag["error"] == "openai_exception"
    assert diag["error_detail"] == {"type": "RuntimeError", "message": "boom"}


def test_unconfigured_makes_no_request(monkeypatch):
    def _boom(req, timeout):
        raise AssertionError("must not make a request when unconfigured")

    monkeypatch.setattr(openai_client.urllib.request, "urlopen", _boom)

    chat_diag: dict[str, Any] = {}
    assert openai_client.chat(_MESSAGES, OPENAI_OFF, chat_diag, timeout_s=30.0) is None
    assert chat_diag["error"] == "openai_unconfigured"

    asr_diag: dict[str, Any] = {}
    assert openai_client.transcribe("clip.m4a", b"abc", "audio/mp4", OPENAI_OFF, asr_diag) is None
    assert asr_diag["error"] == "openai_unconfigured"


# --- transcribe: multipart upload, 25 MB cap, errors --------------------------


def test_transcribe_posts_multipart_and_returns_dict(monkeypatch):
    captured = _mock_urlopen(monkeypatch, {"text": "nice shot bro"})
    diag: dict[str, Any] = {}
    audio = b"\x00\x01\x02fake-m4a-bytes"

    out = openai_client.transcribe("clip.m4a", audio, "audio/mp4", OPENAI_ON, diag)

    assert out == {"text": "nice shot bro"}
    assert "error" not in diag
    assert diag["openai_asr_model"] == "whisper-1"
    assert isinstance(diag["openai_asr_latency_s"], float)

    req = captured["req"]
    assert req.full_url == "https://api.openai.com/v1/audio/transcriptions"
    assert req.get_method() == "POST"
    assert captured["timeout"] == OPENAI_ON.openai_timeout_s
    assert req.get_header("Authorization") == f"Bearer {FAKE_OPENAI_KEY}"
    assert req.get_header("User-agent") == f"squadcam/{VERSION} (openai)"
    ct = req.get_header("Content-type")
    assert ct.startswith("multipart/form-data; boundary=")

    body: bytes = req.data
    assert b'name="model"\r\n\r\nwhisper-1\r\n' in body
    assert b'name="response_format"\r\n\r\njson\r\n' in body
    assert b'name="file"; filename="clip.m4a"\r\nContent-Type: audio/mp4\r\n\r\n' + audio in body


def test_transcribe_refuses_over_25mb_without_request(monkeypatch):
    def _boom(req, timeout):
        raise AssertionError("must not upload files over 25 MB")

    monkeypatch.setattr(openai_client.urllib.request, "urlopen", _boom)
    diag: dict[str, Any] = {}
    oversized = b"x" * (openai_client.MAX_TRANSCRIBE_BYTES + 1)

    out = openai_client.transcribe("huge.m4a", oversized, "audio/mp4", OPENAI_ON, diag)

    assert out is None
    assert diag["error"] == "openai_too_large"
    assert diag["error_detail"]["bytes"] == len(oversized)


def test_transcribe_bad_shape_and_http_error(monkeypatch):
    _mock_urlopen(monkeypatch, {"unexpected": True})
    diag: dict[str, Any] = {}
    assert openai_client.transcribe("clip.m4a", b"abc", "audio/mp4", OPENAI_ON, diag) is None
    assert diag["error"] == "openai_bad_body"

    _urlopen_raises(
        monkeypatch,
        _http_error(
            429,
            {"error": {"code": "insufficient_quota", "type": "insufficient_quota", "message": "x"}},
            url="https://api.openai.com/v1/audio/transcriptions",
        ),
    )
    diag2: dict[str, Any] = {}
    assert openai_client.transcribe("clip.m4a", b"abc", "audio/mp4", OPENAI_ON, diag2) is None
    assert diag2["error"] == "openai_quota"


# --- redaction + errors.describe non-draining regression ----------------------


def test_redacts_sk_key_in_401_error_body(monkeypatch):
    leaked = "sk-proj-" + "SecretKeyValue1234567890abcdef"
    _urlopen_raises(
        monkeypatch,
        _http_error(
            401,
            {
                "error": {
                    "code": "invalid_api_key",
                    "type": "invalid_request_error",
                    "message": f"Incorrect API key provided: {leaked}. Check your dashboard.",
                }
            },
        ),
    )
    diag: dict[str, Any] = {}
    assert openai_client.chat(_MESSAGES, OPENAI_ON, diag, timeout_s=30.0) is None
    assert diag["error"] == "openai_http_error"
    assert leaked not in json.dumps(diag)
    assert "[redacted]" in diag["error_detail"]["message"]


def test_errors_redact_catches_configured_openai_key_in_any_shape(monkeypatch):
    monkeypatch.setattr(
        "squadcam_backend.config.get_settings",
        lambda: Settings(openai_api_key_paid="custom-openai-token-999"),
    )
    assert "custom-openai-token-999" not in redact("rejected custom-openai-token-999")
    assert "[redacted]" in redact(f"bad key {FAKE_OPENAI_KEY} rejected")


def test_detect_http_error_detail_still_reads_router_503_body_after_describe():
    # Regression guard: errors.describe must NOT consume HTTPError bodies, or
    # detect._http_error_detail would see an empty stream and misclassify router capacity refusals.
    body = json.dumps(
        {"error": {"code": "no_capacity", "message": "no vision lanes", "hint": "retry"}}
    ).encode("utf-8")
    fp = io.BytesIO(body)
    exc = urllib.error.HTTPError(
        "http://dgx.test/v1/chat/completions", 503, "Service Unavailable", Message(), fp
    )

    assert "code" not in describe(exc)
    assert fp.tell() == 0

    detail = detect._http_error_detail(exc)
    assert detail["status"] == 503
    assert detail["code"] == "no_capacity"
    assert detail["message"] == "no vision lanes"
    assert detail["hint"] == "retry"
