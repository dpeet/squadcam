"""DGX + ASR failure alerts from real calls: DM the owner when the calls the app
actually makes start failing, and again when they work again.

There is no probe loop, because the point is to know when detection is failing,
not to monitor the DGX: `detect.call_vlm` reports every DGX vision call's outcome
through `record_dgx`, and `asr.transcribe` every ASR call's through `record_asr`.
An idle app sends the DGX nothing and never alerts.

Alerting on a confirmed state CHANGE, not on each failure, is what keeps this
quiet without a throttle: a plain outage costs two DMs however many clips arrive
during it, and one that moves between failure states costs one more per move.
A change is confirmed after `health_confirm_calls` consecutive calls
agree (default 1, because `call_vlm` already retries its reachability probe
before it gives up, so one failed call is not a blip). The confirmed state is
process-local and starts at "ok", so the first failing call after a restart
re-sends the "down" DM once.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

from .config import Settings

log = logging.getLogger("squadcam.health")

OK = "ok"

# call_vlm error kind -> DGX status. Kinds left out record nothing: `dgx_cooldown`
# made no call (it rides out a failure already recorded), `dgx_timeout` is a
# caller's short budget expiring (the HUD icon calls), which call_vlm itself says
# is no sign of the DGX being down, `dgx_busy` is the router queueing or preempting
# our unattended request for someone else's (a working service), and
# `truncated_json` / `bad_json` are one clip's output running long or malformed, not
# the service failing.
_DGX_STATUS = {
    "dgx_unreachable": "unreachable",
    "dgx_no_vision": "no_vision",
    "dgx_backend_failed": "error",
    "dgx_upstream_error": "error",
    "dgx_http_error": "error",
    "dgx_bad_body": "error",
    "dgx_bad_shape": "error",
    "dgx_misconfigured": "error",
}
_DGX_SKIP = frozenset({"dgx_cooldown", "dgx_timeout", "dgx_busy", "truncated_json", "bad_json"})

# transcribe's asr_error kinds that say nothing about the service: the clip had no
# rendition, the URL setting is malformed, or our own code raised.
_ASR_SKIP = frozenset({"asr_no_rendition", "asr_bad_url", "asr_exception"})


@dataclass
class ServiceHealth:
    """One service's confirmed state plus the streak of disagreeing calls."""

    name: str
    confirmed: str = OK
    pending: str | None = None
    streak: int = 0


_services = {"DGX": ServiceHealth("DGX"), "ASR": ServiceHealth("ASR")}
# HUD icon calls and the worker can report at once; the lock keeps one state change
# from sending two DMs.
_lock = threading.Lock()


def observe(svc: ServiceHealth, status: str, detail: str | None, settings: Settings) -> None:
    """Fold one call's outcome into `svc`, DMing the owner when a change is confirmed.

    The confirmed state moves only after the DM is sent, so a Slack failure retries
    the alert on the next call instead of losing it."""
    if status == svc.confirmed:
        svc.pending, svc.streak = None, 0
        return
    if status != svc.pending:
        svc.pending, svc.streak = status, 0
    svc.streak += 1
    if svc.streak < settings.health_confirm_calls:
        return
    previous = svc.confirmed
    log.warning("health: %s %s -> %s (%s)", svc.name, previous, status, detail)
    try:
        from .export_slack import notify_health
        notify_health(settings, service=svc.name, status=status, previous=previous, detail=detail)
    except Exception:
        log.warning("health: %s alert failed — retrying on the next call", svc.name, exc_info=True)
        return
    svc.confirmed, svc.pending, svc.streak = status, None, 0


def _record(name: str, status: str, detail: str | None, settings: Settings) -> None:
    """Never raises: an alerting bug must not break the call that reported."""
    try:
        with _lock:
            observe(_services[name], status, detail, settings)
    except Exception:
        log.warning("health: recording a %s outcome failed", name, exc_info=True)


def record_dgx(diag: dict, settings: Settings) -> None:
    """Record one finished `call_vlm` from its diag: no `error` is a working call."""
    error = diag.get("error")
    if error in _DGX_SKIP:
        return
    status = OK if error is None else _DGX_STATUS.get(error, "error")
    _record("DGX", status, None if status == OK else f"{error}: {diag.get('error_detail')}", settings)


def record_asr(diag: dict, settings: Settings) -> None:
    """Record one finished `transcribe` call from its diag: no `asr_error` (a
    transcript or a silent clip) is a working call."""
    error = diag.get("asr_error")
    if error in _ASR_SKIP:
        return
    if error is None:
        _record("ASR", OK, None, settings)
    else:
        _record("ASR", "down", f"{error}: {diag.get('asr_error_detail')}", settings)
