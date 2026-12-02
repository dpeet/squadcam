"""Bring-up: ask the DGX router (router-next) to start vision capacity before clips need it.

`POST /v1/bringup` with `{"target": <SQUADCAM_DGX_MODEL, e.g. auto-vision>, "mode", "duration",
"min_ctx"}` (contract: the router's repo router_next/README.md "Bring-up"; a body that
still names `family`, `node` or `caller` answers 400). The router answers 200 when the
target is already serving, or 202 `starting` with a `poll` path this module GETs every
`_POLL_INTERVAL_S` until 200 `serving`, an error, or the `rg_bulk_wait_s` budget runs out.
`warmup` fires per clip, in a daemon thread, because a clip is only a signal that more are
coming and must not wait on placement. `bulk` runs synchronously before a
`backfill_detection` batch, in the router's `bulk` mode, which itself waits up to
`wait_seconds` for 200 (504 past it).

Like asr.py and detect.call_vlm: stdlib `urllib` only, and NEVER raises; every outcome
logs one line and a failure returns None. Errors log the router's own `code` (503
`none_idle`/`none_with_ctx`, 502 `launch_failed` or a failed hold, 504 on a bulk wait
running out), and a 400 or 413 logs at ERROR, because it means squadcam sent a request
the contract refuses. INERT unless `rg_bringup_enabled`, `dgx_configured`, and
`dgx_model` is a router alias, because the model server directly has no router to bring anything up.
"""

from __future__ import annotations

import http.client
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime

from . import detect
from .config import Settings
from .dgx_http import UNATTENDED, dgx_request, router_error

log = logging.getLogger("squadcam.rg_bringup")

# After any warm-up or bulk call STARTS, no warm-up for this long, because a 141-clip
# import must not send 141 calls and a down or undeployed endpoint must not log per clip
# (a call that polls past this window is still the only one: see `_in_flight`).
_THROTTLE_S = 300.0
# Bulk's HTTP timeout exceeds wait_seconds by this, so squadcam still receives the
# router's own 504 answer at wait_seconds instead of timing out first.
_BULK_TIMEOUT_MARGIN_S = 120
# Poll cadence for a 202 `starting` answer: an RG model boots in 6-12 min, so 10 s
# polls see `serving` promptly at ~60 cheap GETs per boot.
_POLL_INTERVAL_S = 10.0

_next_warmup_at = 0.0  # monotonic; see _THROTTLE_S
# Latest `hold_ends_at` from any `serving` answer (aware UTC), for the logs and tests;
# a DGX-resident model has no hold and leaves it unchanged.
_last_ready_hold_end: datetime | None = None
_lock = threading.Lock()
_in_flight = False


def _active(settings: Settings) -> bool:
    return bool(settings.rg_bringup_enabled and settings.dgx_configured
                and detect._is_router_alias(settings.dgx_model))


def _str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _hold_end(value: object) -> datetime | None:
    """`hold_ends_at` as aware UTC, or None when missing or unparsable."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)  # accepts a trailing Z on 3.11+
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).astimezone(UTC)
    except (ValueError, OverflowError):  # OverflowError: a year-9999 end west of UTC
        return None


def _send(req: urllib.request.Request, mode: str, timeout: float) -> tuple[int, object] | None:
    """One HTTP exchange: `(status, parsed body)` on a 2xx, or None after logging the
    failure (an HTTP error's router `code`, a transport error, a timeout)."""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.load(resp)
    except urllib.error.HTTPError as exc:
        why = router_error(exc)
        # 400/413: the contract refused what we sent; 401/403: the tailnet identity or an
        # Origin header broke. Squadcam bugs either way, not an outage.
        level = logging.ERROR if exc.code in (400, 401, 403, 413) else logging.WARNING
        log.log(level, "bringup %s: router answered HTTP %s code=%s message=%r hint=%r",
                mode, exc.code, why.get("code"), why.get("message"), why.get("hint"))
        return None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException,
            ValueError, RecursionError) as exc:  # RecursionError: a deeply nested body
        if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
            log.warning("bringup %s: timed out after %.0fs — outcome unknown — capacity may "
                        "have been started", mode, timeout)
        else:
            log.warning("bringup %s: request failed (%s)", mode, exc)
        return None


def _normalize(body: dict, status: str) -> dict[str, object]:
    ctx = body.get("ctx_limit")
    return {
        "status": status, "node": _str(body.get("node")),
        "ctx_limit": ctx if isinstance(ctx, int) and not isinstance(ctx, bool) else None,
        "hold_ends_at": _hold_end(body.get("hold_ends_at")),
        "model": _str(body.get("model")), "profile": _str(body.get("profile")),
        # A Slurm job id may arrive as a number; keep it as text either way.
        "job": _str(str(job) if isinstance(job := body.get("job"), int)
                    and not isinstance(job, bool) else job),
        "poll": _str(body.get("poll")),
    }


def _call(settings: Settings, mode: str, post_timeout: float, extra: dict) -> dict | None:
    """POST one bring-up and poll a `starting` answer until `serving` or the
    `rg_bulk_wait_s` budget ends. Returns the normalized answer (`status` is
    `serving`, or `starting` when the budget ran out first), or None on any error."""
    global _next_warmup_at, _last_ready_hold_end
    _next_warmup_at = time.monotonic() + _THROTTLE_S  # every outcome, success or not
    base = (settings.dgx_base_url or "").rstrip("/")
    if not base.startswith(("http://", "https://")):
        log.warning("bringup %s: SQUADCAM_DGX_BASE_URL not an http(s) URL — skipped", mode)
        return None
    payload = {
        "target": settings.dgx_model, "mode": mode,
        "min_ctx": settings.rg_bringup_min_ctx, "duration": settings.rg_bringup_duration,
        **extra,
    }
    deadline = time.monotonic() + settings.rg_bulk_wait_s
    answer = _send(dgx_request(
        f"{base}/v1/bringup", "rg-bringup", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **UNATTENDED}, method="POST",
    ), mode, post_timeout)
    while True:
        if answer is None:
            return None
        code, body = answer
        if not isinstance(body, dict):
            log.warning("bringup %s: unexpected answer HTTP %s %s", mode, code, str(body)[:300])
            return None
        status = body.get("status")
        # DESIGN.md calls an automatic reuse's 200 `ready`, README `serving`: same meaning.
        if code == 200 and status in ("serving", "ready"):
            out = _normalize(body, "serving")
            break
        poll = _str(body.get("poll"))
        # `unverified`: rg-api submitted a hold it can't confirm yet, also a 202 with
        # the poll URL (router-next DESIGN.md "Daemon status mapping").
        if (code != 202 or status not in ("starting", "unverified") or not poll
                or not poll.startswith("/v1/bringup/")):
            log.warning("bringup %s: unexpected answer HTTP %s %s", mode, code, str(body)[:300])
            return None
        if time.monotonic() + _POLL_INTERVAL_S > deadline:
            out = _normalize(body, "starting")
            log.warning("bringup %s: still starting after %ss — stopped polling %s",
                        mode, settings.rg_bulk_wait_s, poll)
            return out
        time.sleep(_POLL_INTERVAL_S)
        answer = _send(dgx_request(f"{base}{poll}", "rg-bringup"), mode,
                       settings.rg_bringup_timeout_s)
    end = out["hold_ends_at"]
    if isinstance(end, datetime) and (_last_ready_hold_end is None or end > _last_ready_hold_end):
        _last_ready_hold_end = end
    log.info("bringup %s: serving model=%s node=%s ctx_limit=%s hold_ends_at=%s", mode,
             out["model"], out["node"], out["ctx_limit"],
             end.isoformat() if isinstance(end, datetime) else None)
    return out


def _warmup_blocking(settings: Settings) -> dict | None:
    """The warm-up itself, run inline (the seam tests call directly)."""
    return _call(settings, "warmup", settings.rg_bringup_timeout_s, {})


def _run_warmup(settings: Settings) -> None:
    global _in_flight
    try:
        _warmup_blocking(settings)
    finally:
        with _lock:
            _in_flight = False


def warmup(settings: Settings) -> threading.Thread | None:
    """Start a warm-up in a daemon thread and return it, or None when skipped:
    inert, in the DGX cooldown (router known unreachable), throttled, or one in flight."""
    global _in_flight
    if not _active(settings) or time.monotonic() < detect._cooldown_until:
        return None
    with _lock:
        if _in_flight or time.monotonic() < _next_warmup_at:
            return None
        _in_flight = True
    thread = threading.Thread(target=_run_warmup, args=(settings,), name="rg-warmup", daemon=True)
    try:
        thread.start()
    except RuntimeError:  # can't start a thread; never raise into a clip
        log.warning("bringup warmup: could not start a thread — skipped")
        with _lock:
            _in_flight = False
        return None
    return thread


def bulk(settings: Settings) -> dict | None:
    """Bring up capacity before a batch and wait for `serving`.
    Returns the normalized answer (`hold_ends_at` parsed), or None when inert or
    on any error, including a timeout and the router's 504 at `wait_seconds`."""
    if not _active(settings):
        return None
    wait = settings.rg_bulk_wait_s
    return _call(settings, "bulk", wait + _BULK_TIMEOUT_MARGIN_S, {"wait_seconds": wait})
