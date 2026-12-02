"""Failure detail worth keeping: one compact, JSON-safe, redacted description of an
exception, for the rows that persist a failure and the log lines that report one.

The short kind fields (`detection_json.error`, `fallback_error`, `result.dgx_error`,
…) stay what the code, UI, and queries key on; `describe(exc)` is the sibling
`*_detail` next to them, because a bare kind loses the cause for good once the
container's stdout is gone (clips 292–297, 2026-09-25: `gemini_error` with no status
or message anywhere). Everything this module returns has been through `redact`.
"""

from __future__ import annotations

import re
import subprocess
from typing import Any

# Enough for a Google error's status + message + the quota id it names, and for the
# last lines of an ffmpeg stderr; small enough that a JSON column stays readable.
MESSAGE_CHARS = 500

# Configured values shorter than this are never redacted verbatim — because a test
# key like "k" would otherwise blank every "k" in the message.
_MIN_SECRET_CHARS = 8

_REDACTED = "[redacted]"
_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Google API keys.
    (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), _REDACTED),
    # OpenAI API keys (sk-..., sk-proj-..., sk-svcacct-...).
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"), _REDACTED),
    # Slack tokens: bot/user/app/refresh (xoxb-, xoxp-, xoxa-, xoxe-, xapp-…).
    (re.compile(r"\bxox[a-z]-[0-9A-Za-z\-]+"), _REDACTED),
    (re.compile(r"\bxapp-[0-9A-Za-z\-]+"), _REDACTED),
    # `?key=…` / `&api_key=…` / `token=…` query or form params.
    (re.compile(r"(?i)\b((?:api_?key|key|access_token|token)=)[^&\s'\"]+"), rf"\1{_REDACTED}"),
    # Authorization headers and the Google key header, however they're quoted.
    (re.compile(r"(?i)\b(bearer\s+)[0-9A-Za-z._~+/\-]+=*"), rf"\1{_REDACTED}"),
    (re.compile(r"(?i)(x-goog-api-key['\"]?\s*[:=]\s*['\"]?)[^'\"\s,}]+"), rf"\1{_REDACTED}"),
)


def _configured_secrets() -> list[str]:
    """The live credential values from Settings, so a key in a shape the patterns
    miss is still caught. Best-effort: redaction must never raise."""
    try:
        from .config import get_settings

        s = get_settings()
        values = (
            s.gemini_api_key, s.gemini_api_key_paid, s.openai_api_key_paid,
            s.slack_bot_token, s.slack_app_token, s.steamgriddb_key,
        )
    except Exception:  # noqa: BLE001 — the patterns still apply; a settings error can't block a log
        return []
    return [v for v in values if v and len(v) >= _MIN_SECRET_CHARS]


def redact(text: str, limit: int | None = MESSAGE_CHARS, *, tail: bool = False) -> str:
    """`text` with secrets replaced by `[redacted]`, then trimmed to `limit` chars
    (the head, or the `tail` for stderr, where the error is the last line)."""
    for secret in _configured_secrets():
        text = text.replace(secret, _REDACTED)
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    if limit is not None and len(text) > limit:
        text = "…" + text[-(limit - 1):] if tail else text[: limit - 1] + "…"
    return text


def _http_status(exc: BaseException) -> int | None:
    """The HTTP status: google-genai APIError / urllib HTTPError `.code`, or the
    `response.status_code` httpx and slack_sdk errors carry."""
    code = getattr(exc, "code", None)
    if isinstance(code, int) and not isinstance(code, bool) and 100 <= code <= 599:
        return code
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(status, int) and not isinstance(status, bool):
        return status
    return None


def _provider_code(exc: BaseException) -> str | None:
    """The provider's own error name: google-genai's `status` ("UNAVAILABLE",
    "RESOURCE_EXHAUSTED") or Slack's `response["error"]` ("not_in_channel")."""
    status = getattr(exc, "status", None)
    if isinstance(status, str) and status:
        return status
    get = getattr(getattr(exc, "response", None), "get", None)
    if callable(get):
        try:
            err = get("error")
        except Exception:  # noqa: BLE001 — a foreign `.response` shape just has no code
            return None
        if isinstance(err, str) and err:
            return err
    return None


def describe(exc: BaseException) -> dict[str, Any]:
    """`{type, status?, code?, message?, returncode?, stderr?}` for `exc`, redacted
    and trimmed, every value a str or int. `stderr` is the tail of any `.stderr` the
    exception carries (subprocess errors, trim.TrimFailed)."""
    detail: dict[str, Any] = {"type": type(exc).__name__}
    status = _http_status(exc)
    if status is not None:
        detail["status"] = status
    code = _provider_code(exc)
    if code is not None:
        detail["code"] = redact(code, 100)
    message = str(exc).strip()
    if message:
        detail["message"] = redact(message)
    returncode = getattr(exc, "returncode", None)
    if isinstance(returncode, int) and not isinstance(returncode, bool):
        detail["returncode"] = returncode
    stderr = getattr(exc, "stderr", None)
    if isinstance(stderr, bytes):
        stderr = stderr.decode("utf-8", "replace")
    if isinstance(stderr, str) and stderr.strip():
        detail["stderr"] = redact(stderr.strip(), tail=True)
    return detail


def describe_exit(proc: subprocess.CompletedProcess[Any]) -> dict[str, Any]:
    """`describe` for a `check=False` non-zero `CompletedProcess` — same redacted
    `{type, message, returncode, stderr}` shape as a raised `CalledProcessError`."""
    return describe(
        subprocess.CalledProcessError(
            proc.returncode, proc.args, output=None, stderr=proc.stderr
        )
    )


def summarize(detail: object) -> str:
    """One log-line rendering of a `describe` dict: `ServerError 500 INTERNAL: …`.
    Takes any value, because callers pass whatever a JSON record holds."""
    if not isinstance(detail, dict) or not detail:
        return "no detail"
    head = " ".join(
        str(detail[k]) for k in ("type", "status", "code", "returncode") if k in detail
    )
    body = detail.get("stderr") or detail.get("message")
    return f"{head}: {body}" if body else head
