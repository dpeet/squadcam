"""Backfill (P3/D10): score the existing READY corpus with detection.

The worker only detects NEW captures inline (and reconciles clips readied in the
last few hours — worker.RECONCILE_WINDOW). Scoring the historical corpus for
calibration is this script's deliberate, opt-in job, because at ~75-281s/clip a
few hundred clips is multi-hour and would otherwise silently occupy the DGX.

Self-resuming: `detect_clip` stamps `detection_attempted_at` on every attempt
(success or degrade), and this only selects clips where it's still NULL — so a
re-run picks up exactly what a previous run didn't finish. Judge completion by the
NULL count reaching 0, not by this printing DONE.

Run detached (survives an ssh/tmux drop) with the server RUNNING is fine — this
opens its own sessions and `detect_clip` writes are single-row commits; but the
DGX contention with live detection is real, so prefer a quiet window:

    tmux new-session -d -s kf-backfill -c <repo>/backend \\
      'uv run python -m squadcam_backend.backfill_detection >> dev/backfill-detect.log 2>&1'

Requires SQUADCAM_DETECT_ENABLED=true and SQUADCAM_DGX_BASE_URL set (else it exits nonzero,
since detect_clip would be inert and the run would do nothing).

Through the router (`auto-vision`) with no vision capacity, every clip would 503 in
seconds and, per detect_clip's two-attempt policy, the worker's reconcile would send
each one to Gemini ~5 min later — full-clip egress for the whole batch. router-next's
`/v1/models` does not say what is resident, so the router's own answers are the
guard: with a router alias configured this first asks for capacity
(`rg_bringup.bulk`, the router's `bulk` bring-up, which waits up to SQUADCAM_RG_BULK_WAIT_S;
needs SQUADCAM_RG_BRINGUP_ENABLED) and REFUSES to start unless it answers `serving`. Then a
clip that comes back with a capacity-loss kind (`_CAPACITY_LOST`: no capacity, busy,
backend failed, unreachable) stops the run (exit 1), because `serving` was only a
snapshot and the next clips would leak to Gemini; relaunch once vision serves again,
and the NULL-attempted_at selection resumes where it stopped. Not applied to a concrete
SQUADCAM_DGX_MODEL (not `auto-*`), which no router refusal ever sends to Gemini. With no pending clips it
exits before bulk, so no capacity is started for nothing.
"""

from __future__ import annotations

import logging
import sys

from sqlmodel import Session, select

from . import rg_bringup
from .config import get_settings
from .db import engine
from .detect import _is_router_alias, detect_clip
from .models import Clip, ClipStatus

log = logging.getLogger("squadcam.backfill_detection")

# Per-clip DGX kinds that mean the router's vision capacity stopped serving
# (detect._call_vlm names each).
_CAPACITY_LOST = frozenset({
    "dgx_no_vision", "dgx_busy", "dgx_backend_failed", "dgx_unreachable", "dgx_cooldown",
})


def pending_clip_ids(session: Session) -> list[int]:
    """READY clips detection has never attempted, oldest first."""
    rows = session.exec(
        select(Clip)
        .where(Clip.status == ClipStatus.READY, Clip.detection_attempted_at.is_(None))  # ty: ignore[missing-attribute]
        .order_by(Clip.id)  # ty: ignore[invalid-argument-type]
    ).all()
    return [c.id for c in rows if c.id is not None]


def _dgx_error(clip_id: int) -> str | None:
    """The DGX failure kind detect_clip recorded: `error` on a degrade, or
    `fallback_reason` when Gemini then answered (it never lands under `error`)."""
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        dj = (clip.detection_json if clip else None) or {}
    return dj.get("error") or dj.get("fallback_reason")


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = get_settings()
    if not settings.dgx_configured:
        print(
            "backfill_detection: refusing to run — set SQUADCAM_DETECT_ENABLED=true and "
            "SQUADCAM_DGX_BASE_URL first (detection would be inert otherwise)."
        )
        sys.exit(1)

    with Session(engine) as session:
        clip_ids = pending_clip_ids(session)
    total = len(clip_ids)
    log.info("backfill_detection: %d un-attempted ready clip(s) to score", total)
    if not clip_ids:
        print("backfill_detection: nothing to score")
        return

    # Router alias: never start (or continue) a batch that would 503 into Gemini.
    # No answer counts as no capacity — the conservative side, because a wrong "go"
    # egresses the corpus while a wrong "stop" costs a relaunch.
    guard = _is_router_alias(settings.dgx_model)
    if guard:
        rg = rg_bringup.bulk(settings) if settings.rg_bringup_enabled else None
        if rg is None or rg["status"] != "serving":
            if not settings.rg_bringup_enabled:
                state = "nothing (SQUADCAM_RG_BRINGUP_ENABLED=false)"
            elif rg is None:
                state = "no answer"
            else:
                state = f"status={rg['status']}"
            print(
                f"backfill_detection: refusing to run — the router's bulk bring-up gave {state}, "
                f"so with SQUADCAM_DGX_MODEL={settings.dgx_model} every clip could 503 and be "
                "re-scored by Gemini via reconcile. Retry once vision capacity serves."
            )
            sys.exit(1)
        print(f"backfill_detection: bring-up serving model={rg['model']} node={rg['node']} "
              f"hold_ends_at={rg['hold_ends_at']}")

    for i, clip_id in enumerate(clip_ids, start=1):
        log.info("backfill_detection: [%d/%d] clip %s", i, total, clip_id)
        detect_clip(clip_id, settings=settings)  # never raises; stamps attempted_at
        if guard and (kind := _dgx_error(clip_id)) in _CAPACITY_LOST:
            print(
                f"backfill_detection: stopping after {i}/{total} — clip {clip_id} got {kind}; "
                "relaunch once vision capacity serves again (self-resuming)."
            )
            sys.exit(1)
    print(f"backfill_detection: attempted {total} clip(s)")


if __name__ == "__main__":
    main()
