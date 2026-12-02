"""OpenAI cloud fallback client (Chat Completions + audio transcription).

Stdlib `urllib` only (no SDK, because SDK auto-retries would fight the reconcile backoff), and
degrades on every failure: records `error` + `error_detail` in `diag`, logs, and returns None —
never raises. Kept independent of `detect` so `detect` and `edit_intent` can import it without a
cycle.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import logging
import time
import urllib.error
import urllib.request
import uuid
from typing import Any

from .config import Settings
from .dgx_http import VERSION
from .errors import describe, redact, summarize

log = logging.getLogger("squadcam.openai")

_CHAT_URL = "https://api.openai.com/v1/chat/completions"
_TRANSCRIBE_URL = "https://api.openai.com/v1/audio/transcriptions"
# Same squadcam/<version> (<component>) shape as dgx_http.user_agent without router headers.
_USER_AGENT = f"squadcam/{VERSION} (openai)"

# OpenAI's /v1/audio/transcriptions hard upload cap; refusing locally avoids uploading bytes the
# endpoint will reject with 413.
MAX_TRANSCRIBE_BYTES = 25 * 1024 * 1024

# OpenAI 429 error codes that mean the account is out of credit rather than transiently busy.
_QUOTA_CODES = frozenset({"insufficient_quota", "billing_hard_limit_reached"})
# Failure kinds that need a human (billing or auth/config), so they log at ERROR instead of WARNING.
_ERROR_LEVEL_KINDS = frozenset({"openai_quota", "openai_http_error"})


def _http_error_detail(exc: urllib.error.HTTPError) -> dict[str, Any]:
    """`errors.describe` plus OpenAI's `error.{code,type,message}`, redacted.

    Calls `describe(exc)` first (which never reads the body), then reads up to 4096 bytes once
    best-effort so a broken stream can never escape the never-raises contract.
    """
    detail = describe(exc)
    raw = b""
    with contextlib.suppress(Exception):
        raw = exc.read(4096)
    parsed: dict[str, str] = {}
    if raw:
        with contextlib.suppress(ValueError, RecursionError):
            obj = json.loads(raw)
            err = obj.get("error") if isinstance(obj, dict) else None
            if isinstance(err, dict):
                for key in ("code", "type", "message"):
                    value = err.get(key)
                    if value is not None and value != "":
                        text = value if isinstance(value, str) else json.dumps(value)[:500]
                        parsed[key] = redact(text)
    if parsed:
        detail.update(parsed)
    else:
        body = raw.decode("utf-8", "replace").strip()
        if body:
            detail["body"] = redact(body[:500])
    return detail


def _http_error_kind(status: int, detail: dict[str, Any]) -> str:
    if status == 429:
        if detail.get("code") in _QUOTA_CODES:
            return "openai_quota"
        return "openai_overloaded"
    if 500 <= status <= 599:
        return "openai_overloaded"
    return "openai_http_error"


def _post_json(
    req: urllib.request.Request,
    timeout_s: float,
    diag: dict[str, Any],
    op: str,
) -> tuple[Any, float] | None:
    """POST `req` via urllib and return `(parsed_json, latency_s)`, or None after recording the
    failure kind and redacted detail into `diag`."""
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = json.load(resp)
    except urllib.error.HTTPError as exc:
        detail = _http_error_detail(exc)
        kind = _http_error_kind(exc.code, detail)
        level = logging.ERROR if kind in _ERROR_LEVEL_KINDS else logging.WARNING
        log.log(level, "openai %s: HTTP %s (%s) — %s", op, exc.code, kind, summarize(detail))
        diag.update(error=kind, error_detail=detail)
        return None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        timed_out = isinstance(exc, TimeoutError) or isinstance(
            getattr(exc, "reason", None), TimeoutError
        )
        kind = "openai_timeout" if timed_out else "openai_unreachable"
        detail = describe(exc)
        log.warning("openai %s: %s (%s)", op, kind, summarize(detail))
        diag.update(error=kind, error_detail=detail)
        return None
    except (ValueError, RecursionError) as exc:
        detail = describe(exc)
        log.warning("openai %s: invalid JSON response (%s)", op, summarize(detail))
        diag.update(error="openai_bad_body", error_detail=detail)
        return None
    return body, round(time.monotonic() - t0, 3)


def _extract_usage(body: dict[str, Any]) -> dict[str, int] | None:
    usage = body.get("usage")
    if not isinstance(usage, dict):
        return None
    out: dict[str, int] = {}
    for key in ("prompt_tokens", "completion_tokens"):
        val = usage.get(key)
        if isinstance(val, int) and not isinstance(val, bool):
            out[key] = val
    details = usage.get("completion_tokens_details")
    if isinstance(details, dict):
        reasoning = details.get("reasoning_tokens")
        if isinstance(reasoning, int) and not isinstance(reasoning, bool):
            out["reasoning_tokens"] = reasoning
    return out or None


def _chat(
    messages: list[dict[str, Any]],
    settings: Settings,
    diag: dict[str, Any],
    *,
    timeout_s: float,
    label: str | None = None,
) -> str | None:
    # No temperature field because reasoning-capable models reject non-default temperatures;
    # reasoning_effort="low" overrides gpt-6-luna's medium default to keep latency and cost down.
    payload = {
        "model": settings.openai_model,
        "messages": messages,
        "reasoning_effort": "low",
        "max_completion_tokens": settings.openai_max_completion_tokens,
        "response_format": {"type": "json_object"},
    }
    req = urllib.request.Request(
        _CHAT_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {settings.openai_api_key_paid}",
            "Content-Type": "application/json",
            "User-Agent": _USER_AGENT,
        },
        method="POST",
    )
    res = _post_json(req, timeout_s, diag, "chat")
    if res is None:
        return None
    body, latency_s = res
    diag["openai_latency_s"] = latency_s
    if not isinstance(body, dict):
        log.warning("openai chat: unexpected response shape: %s", redact(str(body), 300))
        diag.update(error="openai_bad_body", error_detail={"body": redact(str(body))})
        return None

    served_model = body.get("model")
    diag["openai_model"] = (
        served_model if isinstance(served_model, str) and served_model else settings.openai_model
    )
    usage = _extract_usage(body)
    if usage is not None:
        diag["openai_usage"] = usage

    choices = body.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        log.warning("openai chat: unexpected choices shape: %s", redact(str(body), 300))
        diag.update(error="openai_bad_body", error_detail={"body": redact(str(body))})
        return None
    choice = choices[0]
    message = choice.get("message")
    if not isinstance(message, dict):
        log.warning("openai chat: missing message in choice: %s", redact(str(body), 300))
        diag.update(error="openai_bad_body", error_detail={"body": redact(str(body))})
        return None

    finish_reason = choice.get("finish_reason")
    content = message.get("content")
    refusal = message.get("refusal")
    diag["finish_reason"] = finish_reason
    diag["content_chars"] = len(content) if isinstance(content, str) else 0

    # Check refusal before truncation because a refused response should not be misclassified as a
    # token-budget exhaustion even if it also hit the completion limit.
    if isinstance(refusal, str) and refusal.strip():
        redacted_refusal = redact(refusal)
        log.warning("openai chat: model refused (%s)", redacted_refusal)
        diag.update(error="openai_refused", error_detail={"message": redacted_refusal})
        return None
    if finish_reason == "length":
        log.warning(
            "openai chat: answer truncated at max_completion_tokens=%s (finish_reason=length)",
            settings.openai_max_completion_tokens,
        )
        diag.update(
            error="openai_truncated",
            error_detail={
                "finish_reason": "length",
                "max_completion_tokens": settings.openai_max_completion_tokens,
            },
        )
        return None
    if not isinstance(content, str):
        log.warning("openai chat: missing or non-string content: %s", redact(str(body), 300))
        diag.update(error="openai_bad_body", error_detail={"body": redact(str(body))})
        return None

    prefix = f"{label}: " if label else ""
    log.info(
        "%sanswered by OPENAI (paid) (model=%s, %.2fs)",
        prefix,
        diag["openai_model"],
        latency_s,
    )
    return content


def chat(
    messages: list[dict[str, Any]],
    settings: Settings,
    diag: dict[str, Any],
    *,
    timeout_s: float,
    label: str | None = None,
) -> str | None:
    """POST `messages` to OpenAI Chat Completions and return `choices[0].message.content`, or None
    on any failure. Never raises; records observability and failure diagnostics into `diag`."""
    if not settings.openai_configured:
        diag["error"] = "openai_unconfigured"
        return None
    try:
        return _chat(messages, settings, diag, timeout_s=timeout_s, label=label)
    except Exception as exc:
        log.warning("openai chat: unexpected failure — degrading", exc_info=True)
        diag.update(error="openai_exception", error_detail=describe(exc))
        return None


def _encode_multipart(
    fields: dict[str, str],
    file_field: tuple[str, str, bytes, str],
) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n"
            ).encode()
        )
    field_name, filename, data, content_type = file_field
    safe_name = filename.replace('"', "_").replace("\r", "").replace("\n", "")
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{field_name}"; filename="{safe_name}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode()
        + data
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _transcribe(
    filename: str,
    data: bytes,
    content_type: str,
    settings: Settings,
    diag: dict[str, Any],
) -> dict[str, Any] | None:
    if len(data) > MAX_TRANSCRIBE_BYTES:
        log.warning(
            "openai transcribe: %s is %d bytes (limit %d) — skipping",
            filename,
            len(data),
            MAX_TRANSCRIBE_BYTES,
        )
        diag.update(
            error="openai_too_large",
            error_detail={"bytes": len(data), "limit": MAX_TRANSCRIBE_BYTES},
        )
        return None

    body_bytes, multipart_ct = _encode_multipart(
        {"model": settings.openai_asr_model, "response_format": "json"},
        ("file", filename, data, content_type),
    )
    req = urllib.request.Request(
        _TRANSCRIBE_URL,
        data=body_bytes,
        headers={
            "Authorization": f"Bearer {settings.openai_api_key_paid}",
            "Content-Type": multipart_ct,
            "User-Agent": _USER_AGENT,
        },
        method="POST",
    )
    res = _post_json(req, settings.openai_timeout_s, diag, "transcribe")
    if res is None:
        return None
    body, latency_s = res
    diag["openai_asr_model"] = settings.openai_asr_model
    diag["openai_asr_latency_s"] = latency_s
    if not isinstance(body, dict) or not isinstance(body.get("text"), str):
        log.warning("openai transcribe: unexpected response shape: %s", redact(str(body), 300))
        diag.update(error="openai_bad_body", error_detail={"body": redact(str(body))})
        return None
    return body


def transcribe(
    filename: str,
    data: bytes,
    content_type: str,
    settings: Settings,
    diag: dict[str, Any],
) -> dict[str, Any] | None:
    """POST audio bytes to OpenAI `/v1/audio/transcriptions` and return the parsed JSON dict, or
    None on any failure. Never raises; records failure diagnostics into `diag`."""
    if not settings.openai_configured:
        diag["error"] = "openai_unconfigured"
        return None
    try:
        return _transcribe(filename, data, content_type, settings, diag)
    except Exception as exc:
        log.warning("openai transcribe: unexpected failure — degrading", exc_info=True)
        diag.update(error="openai_exception", error_detail=describe(exc))
        return None
