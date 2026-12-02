"""Build DGX-bound urllib Requests with a squadcam User-Agent for router-log attribution."""

from __future__ import annotations

import functools
import http.client
import importlib.metadata
import json
import time
import urllib.error
import urllib.request
from email.message import Message
from typing import Literal

Component = Literal[
    "detect",
    "rescore",
    "reanalyze",
    "edit-intent",
    "coop",
    "hud-icon",
    "models-probe",
    "asr",
    "rg-bringup",
    "bench",
]

try:
    VERSION = importlib.metadata.version("squadcam_backend")
except importlib.metadata.PackageNotFoundError:
    VERSION = "unknown"


def user_agent(component: Component) -> str:
    return f"squadcam/{VERSION} ({component})"


# Every squadcam router call is unattended work (nobody waits on a clip's verdict). Sent
# on each router POST that router-next classifies (chat and bring-up), because with
# `enforce_attended` on it refuses an unmarked chat request with 400 `no_attended`, and
# the header keeps the class independent of a User-Agent client rule.
UNATTENDED = {"x-attended": "false"}


# The logical job a router call belongs to: a clip's detection (inline, its reconcile
# retries, backfill, rescore and HUD icon calls), an owner's edit request (intent parse
# and reanalysis, Retry included), a co-op group's shared copy, or one run of a live
# test or bench driver (keyed by its start time, so a run's calls don't count as unkeyed).
SessionKind = Literal["clip", "edit", "coop", "bench"]


def session_key(kind: SessionKind, job_id: int) -> str:
    """router-next's `x-session-affinity` value for one logical job, so the fleet map
    groups a job's calls and retries and keeps independent jobs apart. Built from the
    job's integer DB id, because that is stable across retries and restarts, carries
    nothing sensitive, and always fits the router's `[A-Za-z0-9._:-]{1,64}`."""
    return f"squadcam:{kind}:{job_id}"


@functools.cache
def bench_session_key() -> str:
    """The router session for this process's live test or bench run (scripts/bench_*,
    the live DGX tests), keyed by the run's start time, so a run's calls group as one
    job on the fleet map instead of counting as unkeyed traffic."""
    return session_key("bench", int(time.time()))


def dgx_request(
    url: str,
    component: Component,
    *,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    method: str | None = None,
) -> urllib.request.Request:
    merged: dict[str, str] = (
        {k: v for k, v in headers.items() if k.lower() != "user-agent"}
        if headers
        else {}
    )
    merged["User-Agent"] = user_agent(component)
    return urllib.request.Request(url, data=data, headers=merged, method=method)


def router_error(exc: urllib.error.HTTPError) -> dict[str, str]:
    """`parse_router_error` over the error's own body. Best-effort: a failed or
    stalled body read leaves only the header fields, because callers must never
    raise on an error answer."""
    try:
        body = exc.read(4096)
    except (OSError, http.client.HTTPException, AttributeError, ValueError):  # no or closed body
        body = b""
    return parse_router_error(body, exc.headers)


def parse_router_error(body: bytes, headers: Message | None) -> dict[str, str]:
    """The router's own reason for an HTTP error: `code`, `message` and `hint` from its
    `{"error": {...}}` body, plus `retry_after` from the header (a 429's). Fields the
    answer lacks are left out, so a model-server or proxy error body yields only what
    its headers carry."""
    out: dict[str, str] = {}
    retry_after = headers.get("Retry-After") if headers is not None else None
    if retry_after:
        out["retry_after"] = retry_after
    try:
        obj = json.loads(body)
    except (ValueError, RecursionError):
        return out
    err = obj.get("error") if isinstance(obj, dict) else None
    if isinstance(err, dict):
        for key in ("code", "message", "hint"):
            value = err.get(key)
            if value is not None and value != "":
                out[key] = value if isinstance(value, str) else json.dumps(value)[:500]
    return out
