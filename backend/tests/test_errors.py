"""errors.describe / errors.redact: the failure detail every persisting site stores.

Real exception classes throughout (google-genai, slack_sdk, httpx, urllib,
subprocess), because `describe` duck-types their attributes and a hand-rolled fake
would only prove the fake's shape.
"""

from __future__ import annotations

import io
import json
import subprocess
import urllib.error
from email.message import Message

import httpx
import pytest
from google.genai import errors as genai_errors
from slack_sdk.errors import SlackApiError
from slack_sdk.web import SlackResponse

from squadcam_backend.config import Settings
from squadcam_backend.errors import (
    MESSAGE_CHARS,
    describe,
    describe_exit,
    redact,
    summarize,
)

# A made-up key in the real shape (AIza + 35 url-safe chars).
FAKE_GOOGLE_KEY = "AIza" + "SyD3adB33fC0ffee0123456789abcdefghi"


def _slack_error(error: str, status: int = 200) -> SlackApiError:
    resp = SlackResponse(
        client=None, http_verb="POST", api_url="https://slack.com/api/files.upload",
        req_args={}, data={"ok": False, "error": error}, headers={}, status_code=status,
    )
    return SlackApiError("The request to the Slack API failed.", resp)


# --- describe: status, provider code, message --------------------------------


def test_a_gemini_500_keeps_its_status_code_and_message():
    exc = genai_errors.ServerError(500, {"error": {
        "code": 500, "status": "INTERNAL", "message": "Internal error encountered.",
    }})
    detail = describe(exc)
    assert detail["type"] == "ServerError"
    assert detail["status"] == 500 and detail["code"] == "INTERNAL"
    assert "Internal error encountered." in detail["message"]


def test_a_gemini_429_keeps_the_quota_id_it_names():
    exc = genai_errors.ClientError(429, {"error": {
        "code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota",
        "details": [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}],
    }})
    detail = describe(exc)
    assert detail["status"] == 429 and detail["code"] == "RESOURCE_EXHAUSTED"
    assert "PerProjectPerModel-FreeTier" in detail["message"]


def test_a_slack_api_error_keeps_slacks_error_code():
    detail = describe(_slack_error("not_in_channel"))
    assert detail["type"] == "SlackApiError"
    assert detail["code"] == "not_in_channel" and detail["status"] == 200


def test_a_slack_rate_limit_keeps_the_http_status():
    assert describe(_slack_error("ratelimited", status=429))["status"] == 429


def test_an_httpx_status_error_keeps_the_response_status():
    req = httpx.Request("GET", "https://example.test/x")
    exc = httpx.HTTPStatusError("boom", request=req, response=httpx.Response(502, request=req))
    assert describe(exc)["status"] == 502


def test_a_urllib_http_error_keeps_its_code():
    exc = urllib.error.HTTPError("http://dgx.test", 503, "Service Unavailable", Message(), None)
    detail = describe(exc)
    assert detail["status"] == 503 and "Service Unavailable" in detail["message"]


def test_a_plain_exception_is_type_and_message_only():
    assert describe(RuntimeError("boom")) == {"type": "RuntimeError", "message": "boom"}


def test_an_exception_with_no_message_is_just_its_type():
    assert describe(TimeoutError()) == {"type": "TimeoutError"}


def test_the_message_is_trimmed():
    detail = describe(RuntimeError("x" * 5000))
    assert len(detail["message"]) == MESSAGE_CHARS


def test_the_detail_is_json_safe():
    exc = genai_errors.ServerError(503, {"error": {"code": 503, "status": "UNAVAILABLE"}})
    json.dumps(describe(exc))  # a JSON column must take it as-is


# --- describe: subprocess stderr ----------------------------------------------


def test_an_ffmpeg_failure_keeps_the_stderr_tail_and_returncode():
    stderr = "noise\n" * 200 + "moov atom not found\n"
    exc = subprocess.CalledProcessError(1, ["ffmpeg", "-i", "x.mp4"], stderr=stderr)
    detail = describe(exc)
    assert detail["returncode"] == 1
    assert detail["stderr"].endswith("moov atom not found")  # the tail, where ffmpeg's error is
    assert len(detail["stderr"]) == MESSAGE_CHARS


def test_bytes_stderr_is_decoded():
    exc = subprocess.CalledProcessError(1, "ffmpeg", stderr=b"Invalid data found\n")
    assert describe(exc)["stderr"] == "Invalid data found"


def test_a_timeout_without_stderr_has_no_stderr_key():
    detail = describe(subprocess.TimeoutExpired("ffmpeg", 15))
    assert "stderr" not in detail and "timed out" in detail["message"]


def test_describe_exit_matches_called_process_error_for_str_and_bytes_and_redacts():
    proc_str = subprocess.CompletedProcess(
        ["ffprobe", "x.mp4"], 1, stdout="", stderr="moov atom not found\n"
    )
    detail_str = describe_exit(proc_str)
    assert detail_str["type"] == "CalledProcessError"
    assert detail_str["returncode"] == 1
    assert detail_str["stderr"] == "moov atom not found"
    assert "Command" in detail_str["message"]

    proc_bytes = subprocess.CompletedProcess(
        ["ffprobe", f"https://x.test/?key={FAKE_GOOGLE_KEY}"],
        2,
        stdout=b"",
        stderr=f"Invalid data for key={FAKE_GOOGLE_KEY}\n".encode(),
    )
    detail_bytes = describe_exit(proc_bytes)
    assert detail_bytes["returncode"] == 2
    assert "Invalid data" in detail_bytes["stderr"]
    assert FAKE_GOOGLE_KEY not in json.dumps(detail_bytes)
    assert "[redacted]" in detail_bytes["stderr"]


# --- redaction ----------------------------------------------------------------


def test_redacts_a_google_api_key():
    out = redact(f"401 for key {FAKE_GOOGLE_KEY} rejected")
    assert FAKE_GOOGLE_KEY not in out and "[redacted]" in out


@pytest.mark.parametrize("param", ["key", "api_key", "apikey", "token", "access_token"])
def test_redacts_a_secret_query_param(param):
    out = redact(f"GET https://x.test/v1/models?alt=json&{param}=s3cr3tvalue&x=1")
    assert "s3cr3tvalue" not in out
    assert f"{param}=[redacted]&x=1" in out


def test_redacts_a_bearer_token():
    out = redact("headers: {'Authorization': 'Bearer abc.DEF-123_xyz=='}")
    assert "abc.DEF-123_xyz" not in out and "Bearer [redacted]" in out


@pytest.mark.parametrize(
    "token",
    [
        "xoxb-" + "1234-5678-AbCdEf",
        "xoxp-" + "99-abc",
        "xapp-" + "1-A0B-123-deadbeef",
    ],
)
def test_redacts_slack_tokens(token):
    assert token not in redact(f"auth failed for {token} (invalid_auth)")


def test_redacts_the_google_key_header():
    out = redact("{'x-goog-api-key': 'plainsecret123', 'content-type': 'json'}")
    assert "plainsecret123" not in out and "content-type" in out


def test_redacts_a_configured_key_in_any_shape(monkeypatch):
    # A key the patterns don't recognize is still caught by its configured value.
    monkeypatch.setattr(
        "squadcam_backend.config.get_settings",
        lambda: Settings(gemini_api_key="odd-shaped-key-42", slack_bot_token="tok-xyz-000"),
    )
    out = redact("sent odd-shaped-key-42 and tok-xyz-000")
    assert "odd-shaped-key-42" not in out and "tok-xyz-000" not in out


def test_a_short_configured_value_is_not_redacted_everywhere(monkeypatch):
    # A test key like "k" must not blank every "k" in the message.
    monkeypatch.setattr("squadcam_backend.config.get_settings",
                        lambda: Settings(gemini_api_key="k"))
    assert redact("keep the kind") == "keep the kind"


def test_redaction_survives_a_settings_error(monkeypatch):
    def _broken():
        raise RuntimeError("bad .env")

    monkeypatch.setattr("squadcam_backend.config.get_settings", _broken)
    assert "[redacted]" in redact(f"key {FAKE_GOOGLE_KEY}")


def test_describe_redacts_the_message_and_stderr():
    exc = subprocess.CalledProcessError(
        1, ["curl", f"https://x.test/?key={FAKE_GOOGLE_KEY}"],
        stderr=f"GET https://x.test/?key={FAKE_GOOGLE_KEY} failed",
    )
    detail = describe(exc)
    assert "message" in detail and "stderr" in detail
    assert FAKE_GOOGLE_KEY not in json.dumps(detail)


def test_describe_redacts_a_slack_error_message():
    resp = _slack_error("invalid_auth").response
    exc = SlackApiError("token " + "xoxb-" + "1111-2222-SeCrEt was rejected", resp)
    detail = describe(exc)
    assert "SeCrEt" not in detail["message"] and detail["code"] == "invalid_auth"


def test_redact_tail_keeps_the_end():
    assert redact("a" * 10 + "END", 5, tail=True) == "…aEND"


# --- summarize ----------------------------------------------------------------


def test_summarize_is_one_log_line():
    exc = genai_errors.ServerError(500, {"error": {"code": 500, "status": "INTERNAL",
                                                   "message": "Internal error"}})
    assert summarize(describe(exc)).startswith("ServerError 500 INTERNAL: 500 INTERNAL.")


def test_summarize_prefers_stderr():
    exc = subprocess.CalledProcessError(1, "ffmpeg", stderr="moov atom not found")
    assert summarize(describe(exc)) == "CalledProcessError 1: moov atom not found"


def test_summarize_tolerates_a_missing_detail():
    assert summarize(None) == "no detail"


def test_an_http_error_body_is_not_read_by_describe():
    # describe never reads a response body (a read can stall); detect's
    # _http_error_detail does that best-effort itself.
    fp = io.BytesIO(b"no vision model resident")
    exc = urllib.error.HTTPError("http://dgx.test", 503, "Service Unavailable", Message(), fp)
    assert "body" not in describe(exc)
    assert fp.tell() == 0
