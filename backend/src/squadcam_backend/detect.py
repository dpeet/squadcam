"""Detection stage (R5 / D6 / D10 v1): VLM highlight scoring.

Slots into the worker's `_detect` seam (D4). For each ready clip: sample a handful
of frames across the already-SDR web rendition, hand them plus the owner + roster
(and, when ASR is on, a voice transcript — 3.3/asr.py) to a vision model on the
DGX (its router, router-next — OpenAI-compatible `/v1/chat/completions`),
and store a
verdict (`_VERDICT_KEYS`: title, auto_post, confidence, reason, caption, tags,
segments, best_frame_ts) on the clip.

Model choice avoids the model server cold-loads (~221s+, the "vision timeout" incident).
Default: `SQUADCAM_DGX_MODEL=auto-vision`, an alias that router-next (`SQUADCAM_DGX_BASE_URL` on
:8444) places on serving DGX, RG or a shared cluster vision capacity, which `rg_bringup` asks it to
start. Its refusals map through `_ROUTER_CAPACITY_CODES` (no capacity = `dgx_no_vision`,
busy = `dgx_busy`, a failed start = `dgx_backend_failed`, sharing the retry-then-cloud
policy on `wait_first` in `_cloud_fallback`) or are retry-only (`_DGX_RETRY_ONLY`).
Pointed at the model server directly with a real model id (no longer reachable on the
tailnet), the older client-side pick applies:
`call_vlm` reads `/v1/models`, POSTs an allowlisted resident vision model
(`SQUADCAM_DGX_VISION_MODELS`) when there is one, and only otherwise POSTs
`SQUADCAM_DGX_MODEL` (which then swaps in). See `_select_model`.

D10 v1: run on EVERY ready clip; the verdict is shadow data (auto-post stays OFF)
and the owner's Slack DM-click is the precision label. So detection must never
block or fail the pipeline: any error — DGX down, ffmpeg hang, malformed JSON —
DEGRADES (stamps `detection_attempted_at`, records the failure, leaves the clip
READY), it never raises into the worker.

stdlib `urllib` only, matching covers.py — one POST doesn't earn an HTTP client.

INERT unless `SQUADCAM_DETECT_ENABLED` and `SQUADCAM_DGX_BASE_URL` are both set (`dgx_configured`).
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import http.client
import json
import logging
import math
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlmodel import Session, select
from tenacity import Retrying, stop_after_attempt, wait_exponential

from . import asr, health, openai_client
from .asr import transcribe
from .auto_edit import (
    BEST_FRAME_TOLERANCE_S,
    analysis_rendition_path,
    live_copy,
    poster_under_media_root,
)
from .config import Settings, get_settings
from .db import engine
from .dgx_http import (
    UNATTENDED,
    Component,
    dgx_request,
    parse_router_error,
    session_key,
)
from .errors import describe, redact, summarize
from .hud.games import game_slug, hud_for_game
from .hud.timeline import facts_block
from .models import Clip, Game, Gamertag, User, utcnow
from .probe import probe_duration
from .process import cut_thumbnail

log = logging.getLogger("squadcam.detect")

# The keys the verdict contract guarantees to downstream consumers (the DM card
# in 3.2, the frontend tag pills). validate_verdict normalizes every raw
# model dict to exactly these types so a hallucinated shape can't crash them.
# Taxonomy lives in freeform `tags` (not a forced single category). `segments` is
# a timestamped timeline; `best_frame_ts` marks the peak moment for the poster (R2).
# `edit_proposal` is present only when the edit adapter asked for it (auto-editor).
_VERDICT_KEYS = (
    "title", "auto_post", "confidence", "reason", "caption", "tags",
    "segments", "best_frame_ts", "edit_proposal",
)

# Bundled prompts: per-game file when present (`battlefield-6.md` for "Battlefield 6"),
# else `detect.md`. SQUADCAM_DETECT_PROMPT_PATH overrides both.
_PROMPTS_DIR = Path(__file__).parent / "prompts"
_BUNDLED_PROMPT = _PROMPTS_DIR / "detect.md"
# The auto editor's story-proposal block (auto-editor Phase 2), appended to the system
# prompt only for a game with a HUD registry entry while SQUADCAM_AUTO_EDIT_PROPOSALS is on.
_EDIT_ADAPTER = _PROMPTS_DIR / "edit-adapter.md"
# The adapter'd verdict call's token budget, because the edit keys add reasoning load:
# the boundary bench truncated 4/40 answers at 4096 with them against 0/20 without
# (bench-results/auto-editor-boundaries-2026-10-13), and at 1 fps one answer then used
# 6,134 of a 6,144 budget (bench AF1, clip 303 r1); Devon raised it to 10240 on
# 2026-10-14 because the budget only caps output, so headroom costs nothing unless the
# model needs it. Every other call keeps detect_max_tokens.
EDIT_MAX_TOKENS = 10240
_EDIT_KEYS = ("story", "story_type", "keep_start", "keep_end", "edit_confidence")
_STORY_TYPES = frozenset({"justifying_play", "squad_save", "cinema", "resolution", "comedy",
                          "rare_oddity", "empty"})
_STORY_MAX_CHARS = 200
# Snap distance: defined once in auto_edit (with its because), shared with the
# best-frame tolerance.
_SNAP_S = BEST_FRAME_TOLERANCE_S

# Frame-extraction subprocess deadline (C4): a wedged ffmpeg must not hold the
# single worker. Generous vs a real encode, tight vs "forever".
_FFMPEG_TIMEOUT_S = 120

# --- Second-pass (rescore) sampling knobs (detection-tuning item 2) -----------
# Per-frame `-ss` seek is a single decoded frame — fast; a tight cap so 12 dense
# seeks can't sum to _FFMPEG_TIMEOUT_S each on the one worker (the whole pass
# aborts on the first timeout, since a wedge repeats).
_RESCORE_FRAME_TIMEOUT_S = 15
# The astats audio scan reads the whole track once; bounded well under the frame
# budget so a stuck probe degrades to end-of-clip-only sampling, not a hang.
_RESCORE_ASTATS_TIMEOUT_S = 30
# Min spacing between chosen audio peaks — because sustained gunfire would else
# cluster every peak into one burst; 2s spreads them across distinct moments.
_RESCORE_PEAK_MIN_GAP_S = 2.0
# Exclude the last ~0.75s from peaks/end-frames — because a peak or end-frame
# there lands on the fade-to-black, not the payoff (audio spike F4).
_RESCORE_END_GUARD_S = 0.75
# The "usually last ~10s" beat window the end-cluster densifies (spec sampling
# prior); clamped to the clip length for short clips.
_RESCORE_END_WINDOW_S = 10.0
# Evenly-spaced whole-clip frames reserved in the dense set — because peaks + end
# frames alone can show only the final seconds, and pass 2 needs the setup to
# attribute the play (owner vs teammate, mode) rather than guess from the climax.
_RESCORE_CONTEXT_FRAMES = 3
# End-of-clip frames reserved BEFORE peaks — because peaks alone starve the last
# ~10s on a loud clip (a full frame budget of high-RMS windows leaves no room), yet
# the beat is usually there (spec prior); reserving guarantees end coverage even
# when every peak ranks early (e.g. near-constant vehicle/ambient noise).
_RESCORE_END_FRAMES = 4
# Cross-set de-dup gap when merging peaks/context/end frames — one astats window
# (~0.5s), so an end-frame near a peak is dropped but a peak in the final ~5s
# (where the payoff clusters, spike F2) survives. Distinct from the 2s PEAK gap,
# which governs peak-vs-peak selection only.
_RESCORE_MERGE_GAP_S = 0.5

# Process-local DGX cooldown (C4): monotonic deadline before which call_vlm
# fast-degrades instead of paying the full timeout on a known-down DGX.
_cooldown_until = 0.0
# What armed that cooldown (errors.describe of the unreachable error), so a
# `dgx_cooldown` degrade can say which failure it is riding out.
_cooldown_cause: dict | None = None

# Process-local throttle for the DGX swap Slack alert. A single swap can hold the
# box in a swap-needed state for MINUTES; without this, every clip scored in that
# window would fire its own alert. One alert per window is the heads-up; the rest
# are logged, not Slacked. Process-local, so the worker and a concurrent
# backfill_detection run throttle independently (acceptable at homelab scale).
# NOTE: this is NOT what caused the 2026-09-08 test-spam — that was the test suite
# posting with live creds inherited from the dev .env, fixed in tests/conftest.py.
_swap_alert_until = 0.0

_inert_logged = False

# The DGX-failure error kinds that mean "DGX unavailable" and should route a clip
# to the cloud fallback (Gemini, then OpenAI). dgx_no_vision (router 503: no vision
# capacity serving for us) is in: the DGX is up but CAN'T score, which the cloud can
# fix — same as an outage from the clip's point of view (_cloud_fallback's `wait_first`
# defers that fallback to a second consecutive refusal, except on the last retry). NOT dgx_http_error /
# dgx_bad_body / truncated_json / dgx_misconfigured — those mean the DGX answered
# (or the config is wrong), which the cloud can't fix and shouldn't trigger cloud egress.
# dgx_busy (router 429) and dgx_backend_failed (router 502 `failed`/`launch_failed`)
# are in on the same grounds as dgx_no_vision; _call_vlm's HTTPError branch says what
# each covers.
_DGX_UNAVAILABLE = frozenset({
    "dgx_unreachable", "dgx_cooldown", "dgx_no_vision", "dgx_busy", "dgx_backend_failed",
})
# Router refusals whose first occurrence waits one reconcile cycle (+5 min) for the
# DGX before cloud fallback (_cloud_fallback's `wait_first`), because the router is up and
# capacity often frees within minutes; any two in a row count as consecutive.
_DGX_WAIT_FIRST = frozenset({"dgx_no_vision", "dgx_busy", "dgx_backend_failed"})
# router-next error `code` -> call_vlm kind for "answered, but no vision capacity for
# us", keyed on the router's own code, not the status alone, because a backend 4xx
# (a backend's own 429) passes through the router unchanged (DESIGN.md "Request
# pipeline").
_ROUTER_CAPACITY_CODES = {
    "no_capacity": "dgx_no_vision", "not_ready": "dgx_no_vision",  # 503
    "wait_expired": "dgx_busy", "preempted": "dgx_busy",  # 429
    "failed": "dgx_backend_failed", "launch_failed": "dgx_backend_failed",  # 502
}
# Retried on the DGX on the _RETRY_BACKOFF schedule but never sent to Gemini, because
# none of these shows the router out of capacity: dgx_upstream_error is a router 502
# `upstream_error` (a backend failed mid-answer, which DESIGN.md "Forwarding" also gives
# a read timeout before the first chunk, so it can be one heavy clip on healthy
# capacity), a 429/502/503 without a recognized router code (a passed-through backend
# 429, a proxy's 502), or the router POST timing out while it may still be queueing us.
# Egressing a clip's full video on any of those would be cloud egress for a non-outage.
_DGX_RETRY_ONLY = frozenset({"dgx_upstream_error"})

# Timed-retry schedule for degraded-but-retriable clips (detection-fallback-resilience).
# The reconcile loop re-attempts a degraded clip at each offset in turn, then gives up:
# two entries -> two retries after the inline attempt (+5min, then +1h). Kept short
# because this recovers a *transient* provider blip (2026-09-09: DGX timeout + a
# simultaneous Gemini 503, both gone minutes later); a clip still degraded an hour on
# is a longer outage the next capture rides through anyway.
_RETRY_BACKOFF = (timedelta(minutes=5), timedelta(hours=1))


def _retriable_degrade(detection_json: dict) -> bool:
    """True when a degrade record describes a TRANSIENT failure worth retrying.

    Retriable: the DGX was unavailable (_DGX_UNAVAILABLE), the router failed
    mid-answer (_DGX_RETRY_ONLY, retried on the DGX only), or
    Gemini was tried and failed (a `fallback_error` — 503/timeout/reset, almost
    always transient).
    Permanent (no retry): no_rendition / no_frames (bad inputs), dgx_http_error /
    dgx_bad_body / truncated_json (the DGX answered — a retry gets the same answer),
    and the last-resort `exception` (likely a code bug). A record with no `error`
    key is a verdict, not a degrade -> False.
    """
    error = detection_json.get("error")
    if error is None:
        return False
    if error in _DGX_UNAVAILABLE or error in _DGX_RETRY_ONLY:
        return True
    # Defensive / currently unreachable: today `fallback_error` is only ever set
    # alongside an `error ∈ _DGX_UNAVAILABLE` (the Gemini leg runs only on a DGX
    # outage), so the check above already caught it. Kept so a future Gemini-primary
    # path whose transient failure isn't DGX-gated still classifies as retriable.
    return bool(detection_json.get("fallback_error"))

# Appended to the system prompt on the Gemini path only: Gemini gets the whole
# video + native audio, not the sampled stills detect.md describes.
_GEMINI_VIDEO_ADAPTER = (
    "\n\nADAPTER: You are given the FULL VIDEO with native audio, not sampled frames. "
    "best_frame_ts may be any second in the clip. Keep the exact JSON contract above."
)

# Appended to the system prompt on an owner-requested reanalysis only
# (clip-reanalyze), for either provider — so it is worded provider-neutrally ("you
# are shown the whole clip"), because "frames are sampled" is false for Gemini's
# native video. The note is a given, not a hint the model may overrule.
_REANALYZE_ADAPTER = (
    "\n\nREANALYSIS: The clip's owner asked for this clip to be described again, and "
    "you are shown the whole clip. When an OWNER'S NOTE is included, this clip IS worth "
    "sharing for the reason it gives: write title, caption, tags, and segments that "
    "capture that reason, and set best_frame_ts to the shown moment that best shows "
    "what the note describes. confidence and auto_post are unused on this run but are "
    "still required: keep the exact JSON contract above."
)


def _note_block(note: str) -> str:
    """The owner's note as prompt text — one home for the DGX user message and the
    Gemini context, so both providers read the same framing."""
    return f"OWNER'S NOTE (why they kept this clip; treat it as a given, not a hint):\n{note}"


# Process-cached Gemini clients, one per API key (the free and paid keys are
# different Google projects), built lazily so a missing google-genai dep can't
# break detect.py's import (worker._detect imports it).
_gemini_clients: dict[str, Any] = {}


def _log_inert_once() -> None:
    global _inert_logged
    if not _inert_logged:
        log.info("Detection INERT — SQUADCAM_DETECT_ENABLED / SQUADCAM_DGX_BASE_URL not both set; no-op")
        _inert_logged = True


def frames_for_rate(duration: float | None, fps: float, cap: int) -> tuple[int, bool]:
    """Frame count for sampling a clip of `duration` seconds at `fps`, capped at
    `cap`: (n, capped). At least 1, so an unknown duration still asks sample_frames,
    which then degrades on its own duration probe."""
    wanted = max(1, math.ceil((duration or 0.0) * fps))
    return min(cap, wanted), wanted > cap


def sample_frames(
    rendition: Path, n: int, dest: Path, *, diag: dict | None = None
) -> list[tuple[Path, float]]:
    """Extract up to `n` frames evenly across `rendition`, each paired with its
    clip-relative timestamp (seconds).

    The rendition is already SDR/720p (process.py tonemapped it) — no re-tonemap.
    One ffmpeg pass via the `fps` filter samples across the whole clip (the moment
    isn't always at the end). Each emitted frame k (0-indexed) lands at ~the
    center of its sampling bin, `(k + 0.5) * duration / n` (Phase 0.1 empirical) —
    a center-of-bin estimate good to ±`duration/(2n)`, enough to label the frame
    for the model and seed a poster. Returns [] on any failure (missing/zero
    duration, ffmpeg error, or timeout) so the caller degrades — never raises.
    `diag` (optional) receives `error_detail` (errors.describe) on an ffmpeg failure.
    """
    if not rendition.is_file():
        log.warning("sample_frames: no rendition at %s", rendition)
        return []
    duration = probe_duration(rendition)
    if not duration or duration <= 0:
        log.warning("sample_frames: no positive duration for %s", rendition)
        return []
    # frames/sec that yields ~n frames over the whole clip; -frames:v caps it so a
    # rounding overshoot on a short clip can't spill extra frames.
    fps = max(n, 1) / duration
    # 4 digits because the paths are ordered by name below: with %02d, f_100
    # sorts between f_10 and f_11 once a sample reaches 100 frames, silently
    # mislabelling every later frame's timestamp.
    pattern = str(dest / "f_%04d.jpg")
    cmd = [
        "ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", str(rendition),
        "-vf", f"fps={fps:.6f}", "-frames:v", str(n), "-q:v", "3", pattern,
    ]
    try:
        subprocess.run(
            cmd, check=True, capture_output=True, encoding="utf-8",
            errors="replace", timeout=_FFMPEG_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as exc:
        log.warning("sample_frames: ffmpeg timed out (>%ss) on %s", _FFMPEG_TIMEOUT_S, rendition)
        if diag is not None:
            diag["error_detail"] = describe(exc)
        return []
    except subprocess.CalledProcessError as exc:
        log.warning("sample_frames: ffmpeg failed on %s: %s", rendition, (exc.stderr or "").strip()[-300:])
        if diag is not None:
            diag["error_detail"] = describe(exc)
        return []
    paths = sorted(dest.glob("f_*.jpg"))
    return [(p, (k + 0.5) * duration / max(n, 1)) for k, p in enumerate(paths)]


def _parse_astats_rms(stdout: str) -> list[tuple[float, float]]:
    """Parse `ametadata=print` output into `[(pts_time, rms_db)]`, dropping non-finite
    RMS (silence prints -inf/nan). Pure — unit-testable without ffmpeg.

    Lines pair up: a frame line carries `pts_time:<float>`, the next carries
    `lavfi.astats.Overall.RMS_level=<dB>` (louder = closer to 0). We hold the last
    seen pts_time and emit a pair when the RMS line arrives.
    """
    out: list[tuple[float, float]] = []
    ts: float | None = None
    for line in stdout.splitlines():
        if "pts_time:" in line:
            try:
                ts = float(line.split("pts_time:", 1)[1].split()[0])
            except (ValueError, IndexError):
                ts = None
        elif "RMS_level=" in line and ts is not None:
            try:
                rms = float(line.split("RMS_level=", 1)[1].strip())
            except ValueError:
                continue
            if math.isfinite(rms):
                out.append((ts, rms))
    return out


def _select_peaks(
    rms: list[tuple[float, float]], k: int, *, min_gap: float, end_guard: float, duration: float
) -> list[float]:
    """Top-`k` loudest window timestamps, greedily enforcing `min_gap` between picks
    and excluding the last `end_guard` seconds. Pure — unit-testable.

    Sorted loudest-first, we accept a window only if it's `min_gap` from every
    already-accepted peak, so sustained loud stretches contribute one peak, not many.
    Returned ascending.
    """
    picks: list[float] = []
    latest = duration - end_guard
    for ts, _ in sorted(rms, key=lambda p: p[1], reverse=True):
        if len(picks) >= k:
            break
        if ts > latest:
            continue
        if all(abs(ts - p) >= min_gap for p in picks):
            picks.append(ts)
    return sorted(picks)


def audio_peak_times(
    rendition: Path, duration: float, k: int, *, diag: dict | None = None
) -> list[float]:
    """Up to `k` loud-moment timestamps via one ffmpeg astats pass. [] on any
    failure/timeout (degrade — caller falls back to end-of-clip-only sampling).

    `ametadata=print` emits at ffmpeg's INFO level, so `-loglevel error` would
    silently suppress it — we route the metadata to STDOUT via `file=-` and keep
    `-loglevel error` for a clean stderr (empirically verified). `diag` (optional)
    records `astats_status` so a silent clip (ok, no peaks) is distinguishable from
    a probe failure.
    """
    cmd = [
        "ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(rendition), "-vn",
        "-af",
        (
            "aresample=16000,asetnsamples=n=8000:p=0,astats=metadata=1:reset=1,"
            "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-"
        ),
        "-f", "null", "-",
    ]
    try:
        proc = subprocess.run(
            cmd, check=True, capture_output=True, encoding="utf-8",
            errors="replace", timeout=_RESCORE_ASTATS_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        log.warning("audio_peak_times: astats timed out on %s", rendition)
        if diag is not None:
            diag["astats_status"] = "timeout"
        return []
    except subprocess.CalledProcessError as exc:
        stderr = (exc.stderr or "").strip()
        # A rendition with no audio stream is the expected path for a silent capture,
        # not a fault — record it distinctly so the meta doesn't read as a probe error.
        no_audio = "does not contain any stream" in stderr or "matches no streams" in stderr
        log.warning("audio_peak_times: astats %s on %s: %s",
                    "no-audio" if no_audio else "failed", rendition, stderr[-200:])
        if diag is not None:
            diag["astats_status"] = "no_audio" if no_audio else "error"
        return []
    peaks = _select_peaks(
        _parse_astats_rms(proc.stdout), k,
        min_gap=_RESCORE_PEAK_MIN_GAP_S, end_guard=_RESCORE_END_GUARD_S, duration=duration,
    )
    if diag is not None:
        diag["astats_status"] = "ok"
    return peaks


def _dense_timestamps(duration: float, peaks: list[float], n: int) -> list[float]:
    """Choose up to `n` sample timestamps clustered on the beat. Pure — unit-testable.

    De-dup survival order (greedy, `_RESCORE_MERGE_GAP_S` apart): audio peaks (the
    loud payoff) win, then the end-of-clip cluster (guaranteed last-~10s coverage),
    then whole-clip context frames (attribution). The end cluster is reserved
    (`_RESCORE_END_FRAMES`) so peaks can't starve it on a loud clip, and grows to
    absorb leftover budget so a quiet clip (few/no peaks) still reaches `n`. Returns
    [] for a non-positive/non-finite duration, or a clip too short to sample (≤ the
    end guard) — those degrade to no second pass.
    """
    if not math.isfinite(duration) or duration <= 0:
        return []
    latest = max(0.0, duration - _RESCORE_END_GUARD_S)

    def _spread(lo: float, hi: float, count: int) -> list[float]:
        if count <= 0 or hi <= lo:
            return []
        if count == 1:
            return [(lo + hi) / 2]
        step = (hi - lo) / (count - 1)
        return [lo + step * i for i in range(count)]

    # Context frames span the SETUP region (before the end window); the end window is
    # densified separately. A short clip (< end window) collapses the setup region to
    # empty, so it's all end-cluster over the whole clip.
    end_lo = max(0.0, duration - _RESCORE_END_WINDOW_S)
    context = _spread(0.0, end_lo, _RESCORE_CONTEXT_FRAMES)
    # Reserve the end cluster, but let it grow into any budget peaks+context leave so
    # a quiet clip still fills `n` instead of returning only a few frames.
    end_count = max(_RESCORE_END_FRAMES, n - len(peaks) - len(context))
    end_cluster = _spread(end_lo, latest, end_count)

    chosen: list[float] = []
    for ts in [*peaks, *end_cluster, *context]:  # peaks win de-dup, then end coverage
        if len(chosen) >= n:
            break
        if 0.0 <= ts <= latest and all(abs(ts - c) >= _RESCORE_MERGE_GAP_S for c in chosen):
            chosen.append(ts)
    return sorted(chosen)


def sample_frames_dense(
    rendition: Path, n: int, dest: Path, duration: float | None, *, diag: dict | None = None
) -> list[tuple[Path, float]]:
    """Extract up to `n` frames clustered on the beat (audio peaks + whole-clip
    context + end-of-clip), each paired with its timestamp. [] on any failure so the
    caller degrades to the pass-1 verdict — never raises.

    Requires a finite positive `duration` (the caller passes `clip.duration_s`,
    already known), so a missing duration fails fast to [] rather than spend a
    probe on it. `diag` (optional) records peaks, astats_status,
    and extraction counts for the rescore meta.
    """
    if duration is None or not math.isfinite(duration) or duration <= 0:
        if diag is not None:
            diag["error"] = "no_duration"
        return []
    # Reserve budget for context + the guaranteed end cluster; skip the astats scan
    # entirely when nothing is left for peaks (a tiny configured frame count).
    peak_budget = max(0, n - _RESCORE_CONTEXT_FRAMES - _RESCORE_END_FRAMES)
    peaks = audio_peak_times(rendition, duration, peak_budget, diag=diag) if peak_budget > 0 else []
    times = _dense_timestamps(duration, peaks, n)
    if diag is not None:
        diag["peaks"] = [round(p, 2) for p in peaks]
        diag["timestamps"] = [round(t, 2) for t in times]
    frames: list[tuple[Path, float]] = []
    dropped = 0
    for i, ts in enumerate(times):
        out = dest / f"d_{i:02d}.jpg"
        cmd = [
            "ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss", f"{ts:.3f}",
            "-i", str(rendition), "-frames:v", "1", "-q:v", "3", str(out),
        ]
        try:
            subprocess.run(
                cmd, check=True, capture_output=True, encoding="utf-8",
                errors="replace", timeout=_RESCORE_FRAME_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired as exc:
            # Fail closed: a wedged seek signals a broken rendition (and repeats), so
            # degrade to the pass-1 verdict rather than score the VLM on a truncated,
            # unreliable frame set (D2 precision-first).
            log.warning("sample_frames_dense: extraction timed out at %.1fs on %s — degrading", ts, rendition)
            if diag is not None:
                diag["error"] = "extract_timeout"
                diag["error_detail"] = describe(exc)
            return []
        except subprocess.CalledProcessError as exc:
            # Timestamps are pre-validated in-range, so a seek failure means a broken
            # file — fail closed too, don't send a partial set to the VLM.
            log.warning("sample_frames_dense: extraction failed at %.1fs on %s — degrading: %s",
                        ts, rendition, (exc.stderr or "").strip()[-300:])
            if diag is not None:
                diag["error"] = "extract_failed"
                diag["error_detail"] = describe(exc)
            return []
        if out.is_file() and out.stat().st_size > 0:  # a seek past the last frame exits 0 with no file
            frames.append((out, ts))
        else:
            dropped += 1
            log.warning("sample_frames_dense: seek at %.1fs on %s wrote no frame — dropping",
                        ts, rendition)
    if diag is not None:
        diag["extracted"] = len(frames)
        if dropped:
            diag["dropped"] = dropped
    return frames


def _game_prompt_path(game_name: str | None) -> Path | None:
    """`prompts/<slug>.md` for a game name, or None if no matching file exists.

    "Battlefield 6" → battlefield-6.md (hud.games.game_slug, the HUD registry's
    key too); unknown/missing games fall through to the generic bundle.
    """
    slug = game_slug(game_name)
    if slug is None:
        return None
    path = _PROMPTS_DIR / f"{slug}.md"
    return path if path.is_file() else None


def edit_adapter_on(settings: Settings, game_name: str | None) -> bool:
    """The verdict call asks for a story proposal: SQUADCAM_AUTO_EDIT_PROPOSALS and
    SQUADCAM_AUTO_EDIT_ENABLED are both on (the auto_edit stage offers nothing while it is
    disabled) and the game has a HUD registry entry (its events are the proposal's
    anchors)."""
    return (settings.auto_edit_proposals and settings.auto_edit_enabled
            and hud_for_game(game_name) is not None)


def load_prompt(
    settings: Settings, game_name: str | None = None, *, edit_adapter: bool | None = None
) -> tuple[str, str, str, bool]:
    """Return (text, sha256, source_path, fallback_used) for the system prompt.

    Precedence: SQUADCAM_DETECT_PROMPT_PATH (when set and present) → per-game bundled
    file → generic `detect.md`. A configured-but-missing override falls back
    (flagged, so the stored verdict records that the intended prompt wasn't
    used — peer-review C5). `edit_adapter` appends `prompts/edit-adapter.md` (None =
    `edit_adapter_on`; detect_clip's truncation retry passes False), and the hash
    covers it.
    """
    fallback = False
    path = settings.detect_prompt_path
    if path is not None and not Path(path).is_file():
        log.warning("load_prompt: SQUADCAM_DETECT_PROMPT_PATH %s missing — using bundled prompt", path)
        path = None
        fallback = True
    if path is not None:
        source = Path(path)
    else:
        source = _game_prompt_path(game_name) or _BUNDLED_PROMPT
    text = source.read_text(encoding="utf-8")
    if edit_adapter is None:
        edit_adapter = edit_adapter_on(settings, game_name)
    if edit_adapter:
        text += "\n\n" + _EDIT_ADAPTER.read_text(encoding="utf-8")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    return text, digest, str(source), fallback


def build_roster_context(clip: Clip, session: Session, *, first_name_only: bool = False) -> str:
    """Owner attribution + the full gamertag→person roster for the prompt.

    Marking the clip as the owner's is what keeps the VLM from crediting a
    teammate's kills to them (spike). The roster lets it recognize teammates by
    name across platforms (R10).

    `first_name_only` trims real names to first names — used on the cloud fallback
    paths (Gemini and OpenAI) so the roster (the one artifact that de-pseudonymizes
    gamertags to full names) leaks less PII off-box than the local DGX path needs
    (D10 amendment).
    """
    def _name(full: str | None) -> str:
        n = full or "?"
        return n.split()[0] if first_name_only and n.split() else n

    owner = session.get(User, clip.owner_user_id)
    game = session.get(Game, clip.game_id) if clip.game_id else None
    names = {u.id: _name(u.real_name) for u in session.exec(select(User))}
    roster = session.exec(select(Gamertag)).all()
    # "tag (platform) -> person" lines; fall back to User.gamertag if the roster
    # table is empty so attribution still works before it's seeded.
    if roster:
        lines = [f"{g.tag} ({g.platform}) -> {names.get(g.user_id, '?')}" for g in roster]
    else:
        lines = [f"{u.gamertag} -> {_name(u.real_name)}" for u in session.exec(select(User))]
    owner_tag = owner.gamertag if owner else "unknown"
    owner_name = _name(owner.real_name) if owner else "unknown"
    parts = [
        (
            f"This clip belongs to {owner_tag} (real name {owner_name}); it is THEIR clip — "
            "credit only their own plays to them."
        ),
        f"Game: {game.name}." if game else "Game: unknown.",
        "Roster (gamertag -> person):\n" + "\n".join(lines),
    ]
    return "\n".join(parts)


def _image_block(path: Path) -> dict:
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}


def _user_text(
    context: str,
    transcript: str | None = None,
    note: str | None = None,
) -> str:
    """Assemble the user message's text block: context, optional reanalysis note,
    and optional transcript (re-headed on a steered run so the model treats voice
    lines as potential note targets)."""
    user_text = context
    if note is not None:
        user_text += f"\n\n{_note_block(note)}"
    if transcript:
        heading = (
            "Voice transcript (timestamped; the owner's note may point at a line here):"
            if note is not None
            else "Players said (timestamped; weak context, may be unrelated banter):"
        )
        user_text += f"\n\n{heading}\n{transcript}"
    return user_text


def build_messages(
    prompt: str,
    context: str,
    frames: list[tuple[Path, float]],
    transcript: str | None = None,
    *,
    note: str | None = None,
) -> list[dict]:
    """OpenAI chat messages: stable system prompt + per-clip context + frames.

    Each `(path, ts)` frame is prefixed with a `Frame at ~{ts}s (m:ss):` text block
    so the model can reference clip-relative time (R2 — feeds `best_frame_ts`/
    `segments`). The m:ss (floored, as a player's clock shows it) lets an owner's
    "0:37" match a label directly; the `Frame at ~Ns` prefix is what the prompts
    describe, so it stays.
    `transcript` is optional weak context (3.3) — appended to the user text, never
    a standalone trigger. `note` (a reanalysis, clip-reanalyze) adds the owner's
    note after the roster context and re-heads the transcript, because on a steered
    run a voice line may be the very thing the note points at.
    """
    content: list[dict] = [{"type": "text", "text": _user_text(context, transcript, note)}]
    for path, ts in frames:
        minutes, seconds = divmod(int(ts), 60)
        content.append({"type": "text", "text": f"Frame at ~{ts:.1f}s ({minutes}:{seconds:02d}):"})
        content.append(_image_block(path))
    return [
        {"role": "system", "content": prompt},
        {"role": "user", "content": content},
    ]


def _probe_dgx(base: str, timeout: float) -> list[dict] | None:
    """Cheap DGX reachability check: GET {base}/v1/models. Doubles as the input to
    model selection — returns the model server's parsed model list (the `data` array,
    carrying each model's `status.value` and `architecture.input_modalities`) so
    call_vlm can prefer an already-resident vision model over a cold-load. Raises
    urlopen's URLError/TimeoutError/OSError on a genuine connection failure so
    call_vlm's tenacity loop can retry it — a probe is timeout-bounded (~5s)
    regardless of the exception type, which sidesteps the URLError-wraps-TimeoutError
    trap a connect-timeout would otherwise spring on a POST-retry (that would re-wait
    dgx_timeout_s).

    An HTTP error status (404 from a base URL that wrongly includes /v1, 401/403 from
    an auth proxy, 5xx) means the host ANSWERED — it's reachable, NOT down. Swallow
    it (returning None → _select_model falls back to SQUADCAM_DGX_MODEL) so the single POST
    produces the real dgx_http_error classification, instead of a probe HTTPError
    (subclass of URLError) being read as unreachable → cloud egress. A 200 with an
    unparseable/odd body likewise yields None — reachable, just no usable model list.
    """
    # Keeps its two-arg signature and fixed "models-probe" tag because tests
    # stub _probe_dgx as (base, timeout).
    req = dgx_request(f"{base}/v1/models", "models-probe", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.load(resp)
    except urllib.error.HTTPError:
        return None
    except ValueError:
        # A 200 with a non-JSON body (auth-proxy HTML, captive portal, a body
        # truncated mid-swap): reachable but no usable list. JSONDecodeError and
        # UnicodeDecodeError are both ValueError — catch here so call_vlm's contract
        # (never raises; degrades) holds. A connection/read failure (URLError,
        # TimeoutError, OSError, http.client.HTTPException) still propagates to the
        # retry loop, which is the reachability signal — don't swallow those.
        return None
    data = body.get("data") if isinstance(body, dict) else None
    return data if isinstance(data, list) else None


# The /v1/models entries come off a tailnet box we don't control; a model-server
# upgrade or a proxy could reshape them. These accessors tolerate any shape (a
# bare-string status, a non-list modalities, a non-str id) and return a benign
# default rather than raising — call_vlm runs _select_model OUTSIDE its try, so an
# AttributeError/TypeError here would escape the "never raises" degrade contract.
def _model_loaded(m: object) -> bool:
    """True iff this entry reports status.value == 'loaded' (dict-shaped status)."""
    if not isinstance(m, dict) or not isinstance(m.get("id"), str):
        return False
    status = m.get("status")
    return isinstance(status, dict) and status.get("value") == "loaded"


def _model_is_vision(m: dict) -> bool:
    """True iff architecture.input_modalities lists 'image'."""
    arch = m.get("architecture")
    mods = arch.get("input_modalities") if isinstance(arch, dict) else None
    return isinstance(mods, list) and "image" in mods


def _loaded_ids(models: list[dict] | None) -> set[str]:
    """Ids the model server reports resident right now (status.value == 'loaded')."""
    if not models:
        return set()
    return {m["id"] for m in models if _model_loaded(m)}


def _is_router_alias(model: str) -> bool:
    """True for the DGX router's capability aliases (`auto-vision`, `auto-text`),
    which the router places server-side on serving capacity — never a client pick.
    Keyed on the id prefix, not `owned_by` from /v1/models, because the
    choice must hold when the list is unreadable (models=None)."""
    return model.startswith("auto-")


def _select_model(models: list[dict] | None, settings: Settings) -> tuple[str, str]:
    """Pick the model to POST and say why. Returns (chosen_id, reason).

    A router alias (`auto-vision`) short-circuits: the router itself places the
    call on serving vision capacity, so there is nothing to choose client-side —
    and POSTing a specific id would bypass it.
    Otherwise prefers an already-resident, allowlisted, vision-capable model so we
    skip a model-server cold-load. Falls back to settings.dgx_model (itself the swap
    target) when the flag is off, no model list is available, or nothing resident
    qualifies. `reason` is one of: router_alias (never a swap) / resident_vision
    (no swap) / prefer_disabled / resident_not_allowlisted / resident_not_vision /
    none_loaded / no_model_list — call_vlm turns a non-resident choice into a Slack
    swap alert.
    """
    fallback = settings.dgx_model
    if _is_router_alias(fallback):
        return fallback, "router_alias"
    if not settings.dgx_prefer_loaded_vision:
        return fallback, "prefer_disabled"
    if models is None:
        return fallback, "no_model_list"

    allow = settings.dgx_vision_model_set
    loaded_any = loaded_vision = False
    # If dgx_model itself is resident+vision+allowlisted, prefer it — it's the model
    # the prompt/max_tokens were tuned against — over another allowlisted vision model.
    for m in models:
        if not _model_loaded(m):
            continue
        loaded_any = True
        if _model_is_vision(m):
            loaded_vision = True
            if m["id"] == fallback and fallback in allow:
                return fallback, "resident_vision"
    for m in models:
        if _model_loaded(m) and _model_is_vision(m) and m["id"] in allow:
            return m["id"], "resident_vision"

    if not loaded_any:
        return fallback, "none_loaded"
    # Something is resident but unusable: a vision model off the allowlist, or a
    # text/audio-only model. Distinguish for the alert; both incur a swap.
    return fallback, "resident_not_allowlisted" if loaded_vision else "resident_not_vision"


def build_vlm_payload(
    messages: list[dict],
    model: str,
    settings: Settings,
    max_tokens: int | None = None,
    response_format: dict | None = None,
) -> dict[str, Any]:
    """The `/v1/chat/completions` body call_vlm POSTs. Split out so
    scripts/bench_rg_vs_dgx.py sends exactly what production sends. `max_tokens`
    overrides `detect_max_tokens` for one call (only the edit adapter's verdict call
    passes it, EDIT_MAX_TOKENS). `response_format` defaults to `json_object`, which a
    verdict call replaces with `verdict_response_format`; the HUD icon, coop and
    edit-intent calls aren't verdicts and keep the default."""
    return {
        "model": model,
        "reasoning_effort": "low",  # spike: high effort burns the whole budget -> empty output
        # preflight: json_object is honored and removes truncation/fences
        "response_format": response_format or {"type": "json_object"},
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": max_tokens or settings.detect_max_tokens,
    }


def _call_vlm(
    messages: list[dict],
    settings: Settings,
    diag: dict | None = None,
    *,
    retry: bool = True,
    timeout_s: float | None = None,
    max_tokens: int | None = None,
    component: Component = "detect",
    session_key: str | None = None,
    response_format: dict | None = None,
) -> dict | None:
    """Score via the DGX and return the raw parsed JSON verdict.

    First retries a cheap reachability probe (not the expensive POST); only when
    the DGX answers does it POST once at the full dgx_timeout_s. Returns None
    (never raises) on cooldown, unreachable-after-retries, HTTP error, or
    unparseable body — the degrade path. An unreachable outcome arms the
    process-local cooldown so a DGX outage doesn't cost every clip the retry loop
    (C4). The returned dict is RAW — validate_verdict normalizes it. `retry=False`
    makes it a single probe (coop best-effort synthesis). `timeout_s` bounds the probe
    and the POST below dgx_timeout_s for a caller with its own budget (the HUD
    stage's icon calls); a probe that fails under that caller bound, or a POST that
    runs into it, does NOT arm the cooldown, because a short budget expiring says nothing about the DGX being down,
    and a cooldown would push the clip's own detection onto the Gemini fallback.
    `max_tokens` overrides `detect_max_tokens` for this call, and `response_format`
    replaces the default `json_object` (build_vlm_payload).
    Every chat POST carries `x-attended: false` (`dgx_http.UNATTENDED`); `session_key`
    (`dgx_http.session_key`) goes out as `x-session-affinity` on the chat POST to a router
    alias only. The models probe gets neither, and no `x-parent-session-id` is sent,
    because every squadcam job is a root.

    `diag` (optional): a dict the caller passes in to receive observability —
    `finish_reason` ("stop" vs "length"=hit max_tokens), `content_chars`, and on
    failure a specific `error` kind plus, where there is a cause to keep, an
    `error_detail` (errors.describe; the response body on an HTTP error, the
    cooldown's arming error on `dgx_cooldown`). `dgx_unreachable` / `dgx_cooldown` /
    `dgx_no_vision` / `dgx_busy` / `dgx_backend_failed` (router 503 / 429 / 502: no
    vision capacity for us) mean the DGX is UNAVAILABLE (route to the Gemini fallback); `dgx_http_error` / `dgx_bad_body`
    / `dgx_bad_shape` / `truncated_json` / `bad_json` / `dgx_misconfigured` mean it
    answered (or is misconfigured) and must NOT trigger cloud egress.
    """
    def _note(**kw: object) -> None:
        if diag is not None:
            diag.update(kw)

    global _cooldown_until, _cooldown_cause
    now = time.monotonic()
    if now < _cooldown_until:
        log.warning("call_vlm: in DGX cooldown (%.0fs left) — degrading", _cooldown_until - now)
        _note(error="dgx_cooldown", error_detail={
            "cooldown_left_s": round(_cooldown_until - now), "armed_by": _cooldown_cause,
        })
        return None

    base = (settings.dgx_base_url or "").rstrip("/")
    if not base.startswith(("http://", "https://")):
        log.warning("call_vlm: SQUADCAM_DGX_BASE_URL not an http(s) URL — degrading")
        _note(error="dgx_misconfigured")
        return None

    # Reachability gate: retry a CHEAP GET /v1/models probe (not the dgx_timeout_s POST) so a
    # rebooting DGX is ridden out without a 30-min stall. reraise=True surfaces the
    # last real exception, NOT tenacity.RetryError (which would slip past the except
    # below, skip the cooldown/fallback, and persist a sticking {"error":"exception"}).
    attempts = max(1, settings.dgx_retry_attempts if retry else 1)
    models: list[dict] | None = None
    try:
        for _attempt in Retrying(
            stop=stop_after_attempt(attempts),
            wait=wait_exponential(multiplier=2, min=2, max=30),
            reraise=True,
        ):
            with _attempt:
                models = _probe_dgx(
                    base,
                    settings.dgx_probe_timeout_s if timeout_s is None
                    else min(settings.dgx_probe_timeout_s, timeout_s),
                )
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        if timeout_s is not None:
            # A caller-bounded probe never arms the cooldown (see the docstring): the
            # clip's own detection probes next at the full bound and arms it if the
            # DGX is really down.
            timed_out = isinstance(exc, TimeoutError) or isinstance(
                getattr(exc, "reason", None), TimeoutError)
            log.warning("call_vlm: probe failed under the caller's %.1fs bound — degrading",
                        timeout_s)
            _note(error="dgx_timeout" if timed_out else "dgx_unreachable",
                  error_detail=describe(exc))
            return None
        _cooldown_until = time.monotonic() + settings.detect_cooldown_s
        _cooldown_cause = describe(exc)
        log.warning("call_vlm: DGX unreachable after %d probe(s) (%s) — cooldown %.0fs",
                    attempts, summarize(_cooldown_cause), settings.detect_cooldown_s)
        _note(error="dgx_unreachable", error_detail=_cooldown_cause)
        return None

    # Prefer an already-resident allowlisted vision model over a cold model-swap.
    # A chosen model that isn't currently loaded WILL trigger a model-server load
    # (minutes). Slack the owner — but at most once per window, because a swap holds
    # the box swap-needed for the whole load and every clip scored in that window
    # would otherwise re-alert. `no_model_list` is NOT alerted: an unreadable list
    # doesn't confirm a swap (it's usually the swap already in flight), and its
    # residency is UNKNOWN (record None, not False). The alert must never break the
    # degrade contract, so it's fully guarded.
    global _swap_alert_until
    model, reason = _select_model(models, settings)
    resident_ids = _loaded_ids(models)
    is_router = _is_router_alias(model)
    # A router alias can't swap, so it's never alerted. Tri-state: None = residency
    # unknown — the list was unreadable, or a router alias, whose residency the
    # response settles (200 -> served model from X-Router-Model, 503 -> False).
    known_resident = is_router or model in resident_ids
    _note(model=model, model_resident=(None if models is None or is_router else known_resident))
    if not known_resident:
        log.info("call_vlm: swapping DGX to %s (reason=%s) — cold load expected", model, reason)
        now = time.monotonic()
        # Window spans a full cold load (dgx_timeout_s bounds one POST/load), so a
        # multi-minute swap doesn't re-alert past the shorter cooldown knob.
        if reason != "no_model_list" and now >= _swap_alert_until:
            try:
                from .export_slack import notify_dgx_swap
                notify_dgx_swap(settings, chosen=model, resident=sorted(resident_ids), reason=reason)
                # Arm the throttle only AFTER a successful send — a transient Slack
                # failure then retries on the next clip instead of silently eating
                # the one alert for this swap episode.
                _swap_alert_until = now + max(settings.detect_cooldown_s, settings.dgx_timeout_s)
            except Exception:
                log.warning("call_vlm: DGX swap Slack alert failed", exc_info=True)

    url = f"{base}/v1/chat/completions"
    payload = build_vlm_payload(messages, model, settings, max_tokens, response_format)
    # Every chat POST goes to router-next (the DGX base URL), a pinned model included,
    # and it refuses an unmarked one, so x-attended is unconditional.
    headers = {"Content-Type": "application/json", **UNATTENDED}
    if is_router and session_key:
        headers["x-session-affinity"] = session_key
    req = dgx_request(
        url, component, data=json.dumps(payload).encode("utf-8"),
        headers=headers, method="POST",
    )
    try:
        post_timeout = settings.dgx_timeout_s if timeout_s is None else timeout_s
        with urllib.request.urlopen(req, timeout=post_timeout) as resp:
            body = json.load(resp)
            # Through the router `model` is an alias; X-Router-Model names the model
            # that actually served, so detection_json.model stays queryable per model.
            served = resp.headers.get("X-Router-Model")
            # Which lane served it (`dgx`, `rg` or another router lane), so
            # detection_json shows where each verdict ran. Stored verbatim, never parsed.
            lane = resp.headers.get("X-Router-Lane")
    except urllib.error.HTTPError as exc:
        detail = _http_error_detail(exc)
        router_kind = None
        if is_router and exc.code in (429, 502, 503):
            # Anything but a recognized capacity code is retry-only (see _DGX_RETRY_ONLY).
            router_kind = _ROUTER_CAPACITY_CODES.get(detail.get("code", ""), "dgx_upstream_error")
        if router_kind is not None:
            # The router answered but has no vision capacity for us right now: 503
            # `no_capacity`/`not_ready`, 429 `wait_expired`/`preempted` (we are
            # unattended, so a person's request may take our stream), or 502
            # `failed`/`launch_failed` (`upstream_error` is retry-only, see
            # _DGX_RETRY_ONLY). Vision is UNAVAILABLE — routes like unreachable
            # (timed reconcile retry, then Gemini, via _DGX_UNAVAILABLE and
            # _DGX_WAIT_FIRST) but WITHOUT the cooldown: the router is up and the
            # next refusal is cheap. Retry-After is recorded, not slept on, because
            # the worker is serial and the reconcile retry is the wait; a retry that
            # comes before it (a startup's Retry-After can pass 5 min) queues or is
            # refused again and counts as the second refusal.
            log.warning("call_vlm: router HTTP %s code=%s retry_after=%s — %s, degrading",
                        exc.code, detail.get("code"), detail.get("retry_after"), router_kind)
            _note(error=router_kind, model_resident=False, error_detail=detail)
            return None
        # The probe passed, so the DGX is UP but returned an error status. Not
        # "unavailable" — Gemini can't fix it, so DON'T arm cooldown or fall back
        # (HTTPError subclasses URLError, so it must be caught first). A 400
        # (`unknown_model`, `unsupported_capability`, `request_too_large`) or 413
        # (`body_too_large`) means squadcam sent what the contract refuses, and a 401
        # (`no_identity`) or 403 (`forbidden`, `out_of_scope`) means the tailnet
        # identity or scope broke: config bugs, logged at ERROR so they aren't
        # mistaken for an outage.
        level = logging.ERROR if exc.code in (400, 401, 403, 413) else logging.WARNING
        log.log(level, "call_vlm: DGX returned HTTP %s code=%s %r — degrading (no fallback)",
                exc.code, detail.get("code"), detail.get("message") or detail.get("body", ""))
        _note(error="dgx_http_error", error_detail=detail)
        return None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        if timeout_s is not None and (
            isinstance(exc, TimeoutError)
            or isinstance(getattr(exc, "reason", None), TimeoutError)
        ):
            # The caller's own bound ran out (see the docstring): no cooldown.
            log.warning("call_vlm: POST hit the caller's %.0fs bound — degrading", timeout_s)
            _note(error="dgx_timeout", error_detail=describe(exc))
            return None
        if is_router and (isinstance(exc, TimeoutError)
                          or isinstance(getattr(exc, "reason", None), TimeoutError)):
            # The router answered the probe and may still be queueing us (it holds a
            # startup waiter past any fixed bound when a profile's expected ready time
            # is long), so a timeout is no proof of an outage: retry-only, no cooldown.
            log.warning("call_vlm: router POST timed out after %.0fs — retrying later, "
                        "no fallback", settings.dgx_timeout_s)
            _note(error="dgx_upstream_error", error_detail=describe(exc))
            return None
        # POST failed after a passing probe — the DGX flickered. Arm the cooldown.
        _cooldown_until = time.monotonic() + settings.detect_cooldown_s
        _cooldown_cause = describe(exc)
        log.warning("call_vlm: DGX POST failed (%s) — cooldown %.0fs",
                    summarize(_cooldown_cause), settings.detect_cooldown_s)
        _note(error="dgx_unreachable", error_detail=_cooldown_cause)
        return None
    except (ValueError, RecursionError) as exc:  # bad JSON, bad UTF-8, or absurd nesting
        log.warning("call_vlm: DGX response was not JSON: %s", exc)
        _note(error="dgx_bad_body", error_detail=describe(exc))
        return None
    if lane:
        _note(lane=lane)

    try:
        choice = body["choices"][0]
        content = choice["message"]["content"]
    except (KeyError, IndexError, TypeError):
        log.warning("call_vlm: unexpected response shape: %s", str(body)[:300])
        _note(error="dgx_bad_shape", error_detail={"body": redact(str(body))})
        return None
    finish = choice.get("finish_reason") if isinstance(choice, dict) else None
    _note(finish_reason=finish, content_chars=len(content or ""))
    if is_router and served:
        _note(model=served, model_resident=True)  # served by the router = resident, no swap

    parsed = _parse_content(content)
    if parsed is None:
        # finish_reason=length means the model ran into max_tokens — a truncation
        # we can fix by raising detect_max_tokens, distinct from a genuinely broken
        # body. Recording the distinction is the whole point of `diag`.
        if finish == "length":
            log.warning("call_vlm: verdict TRUNCATED at max_tokens=%s (finish_reason=length)",
                        payload["max_tokens"])
            _note(error="truncated_json")
        else:
            _note(error="bad_json")
            if content and content.strip():
                _note(error_detail={"body": redact(content)})
    return parsed


def call_vlm(
    messages: list[dict],
    settings: Settings,
    diag: dict | None = None,
    *,
    retry: bool = True,
    timeout_s: float | None = None,
    max_tokens: int | None = None,
    component: Component = "detect",
    session_key: str | None = None,
    response_format: dict | None = None,
) -> dict | None:
    """`_call_vlm` (the DGX call and its full contract), then report the outcome to
    `health.record_dgx`, which DMs the owner when DGX calls start or stop failing."""
    if diag is None:
        diag = {}
    raw = _call_vlm(messages, settings, diag, retry=retry, timeout_s=timeout_s,
                    max_tokens=max_tokens, component=component, session_key=session_key,
                    response_format=response_format)
    health.record_dgx(diag, settings)
    return raw


def _http_error_detail(exc: urllib.error.HTTPError) -> dict:
    """errors.describe plus WHY (urllib's str carries only the status line): the
    router's `code`/`message`/`hint`/`retry_after` when it sent its error body, else
    the first 500 bytes of the body (the model server's text). Both reads are best-effort:
    a stall there must not escape call_vlm's never-raises contract."""
    detail = describe(exc)
    raw = b""
    with contextlib.suppress(Exception):
        # Uncapped, like the success path's read, because the router's hint lists every
        # candidate profile and a cut-off body doesn't parse, which loses `code`.
        raw = exc.read()
    why = parse_router_error(raw, exc.headers)
    detail.update({k: redact(v) for k, v in why.items()})
    body = raw.decode("utf-8", "replace").strip()
    if "code" not in why and body:
        detail["body"] = redact(body[:500])
    return detail


def _parse_content(content: str | None) -> dict | None:
    """Parse the model's message content into a dict. Defensive: json_object and
    json_schema modes return bare JSON, but strip a code fence if a future prompt/model
    adds one."""
    if not isinstance(content, str) or not content.strip():
        return None
    text = content.strip()
    if text.startswith("```"):
        # ```json\n{...}\n``` -> the middle block
        parts = text.split("```")
        text = parts[1].removeprefix("json").strip() if len(parts) >= 2 else text
    try:
        obj = json.loads(text)
    except (ValueError, RecursionError) as exc:
        log.warning("verdict JSON parse failed (%s): %s", exc, text[:300])
        return None
    return obj if isinstance(obj, dict) else None


def _gemini_client(settings: Settings, api_key: str):
    """Process-cached google.genai Client for `api_key`. Lazy-imports
    google.genai so a missing dep can't break detect.py's import — worker._detect
    imports detect_clip at the top of the function, outside its try."""
    from google import genai
    from google.genai import types
    client = _gemini_clients.get(api_key)
    if client is None:
        client = _gemini_clients[api_key] = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=int(settings.gemini_timeout_s * 1000),
                retry_options=types.HttpRetryOptions(attempts=1),  # no silent SDK retry vs quota
            ),
        )
    return client


def _file_state(f: object) -> str:
    """Gemini file state as a bare name ('ACTIVE'/'PROCESSING'/'FAILED'),
    tolerating either an enum (has .name) or a plain string."""
    st = getattr(f, "state", None)
    return getattr(st, "name", None) or str(st)


def _gemini_overloaded(exc: Exception) -> bool:
    """True for the Gemini errors that fall through to the next model in
    `settings.gemini_models` (see that field): a 503 UNAVAILABLE / "high demand",
    or a 504 DEADLINE_EXCEEDED, because both are Google's server running out of
    capacity, not a bad request (2026-10-31: 504s on 3.8-flash between 503s left
    clip 334 unscored). Duck-typed on the SDK's APIError `.code` so google.genai
    stays a lazy import."""
    code, text = getattr(exc, "code", None), str(exc)
    if code == 504:
        return "DEADLINE_EXCEEDED" in text
    return code == 503 and ("UNAVAILABLE" in text or "high demand" in text.lower())


def _gemini_quota_exhausted(exc: Exception) -> bool:
    """True for a 429 RESOURCE_EXHAUSTED quota error, the one error that moves
    the free key's walk toward the paid key (see `_gemini_chain`)."""
    return getattr(exc, "code", None) == 429 and "RESOURCE_EXHAUSTED" in str(exc)


def _gemini_per_model_quota(exc: Exception) -> bool:
    """True when the 429 names a per-model quota bucket. The SDK's APIError str
    carries the full error JSON, and the real free-tier 429 names
    `quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier` (the per-minute
    free limit is `...PerMinutePerProjectPerModel-FreeTier`)."""
    return "PerModel" in str(exc)


class _GeminiStop(Exception):
    """Ends a Gemini call with a specific error kind (`gemini_upload_timeout`,
    `gemini_upload_failed`, `gemini_deadline`) instead of the generic
    `gemini_error`, and is never walked past to another model or key."""

    def __init__(self, kind: str, detail: str | None = None):
        super().__init__(kind)
        self.kind = kind
        self.detail = detail


def _stop_detail(stop: _GeminiStop) -> dict | None:
    """The `error_detail` for a `_GeminiStop`: the error that ended the walk when a
    deadline stop chains one (`raise ... from exc`), else the stop's own detail."""
    if stop.__cause__ is not None:
        return describe(stop.__cause__)
    return {"message": redact(stop.detail)} if stop.detail else None


def _gemini_fail_log(caller: str, exc: Exception, detail: dict) -> None:
    """Log a Gemini failure with its cause. An HTTP-status failure is Google's
    answer (a 500, a 503, a 403) and the status + message say it all, so no
    traceback; anything else may be our bug, so it keeps the traceback."""
    if "status" in detail:
        log.warning("%s: failed (%s) — degrading", caller, summarize(detail))
    else:
        log.warning("%s: failed (%s) — degrading", caller, summarize(detail), exc_info=exc)


def _gemini_chain(
    settings: Settings,
    deadline: float,
    attempt: Callable[[Any, str], Any],
    *,
    caller: str,
    clip_id: int | None,
    attempts: list[dict] | None = None,
) -> tuple[Any, str, str]:
    """Walk the Gemini key tiers x `settings.gemini_models` until one call answers,
    and return `(response, model, key_tier)`. `attempt(client, model)` makes one
    generate call; it raises on failure. Every failed call is appended to
    `attempts` (when given) as `{tier, model, **errors.describe(exc)}`, so a
    persisted failure shows which key and model got which status.

    Order: the free key (`gemini_api_key`) down the model chain, then, only when
    `gemini_api_key_paid` is set, the paid key down the same chain from its head.
    - A 503 overloaded (or 504 deadline, `_gemini_overloaded`) moves to the next
      model on the same key (D6); one on the last free model moves to the paid key, because on 2026-10-31 free 3.8-flash
      was "high demand" for hours and clips went unscored (Devon chose to
      pay over going blank).
    - A free-key 429 quota error moves toward the paid key: to the next FREE model
      when the 429 names a per-model quota, because each free model has its own
      daily bucket (the real 429 names `...PerProjectPerModel-FreeTier`, and free
      3.7-flash answered while 3.8-flash was exhausted), so free capacity is used
      before paid; any other 429 goes straight to the paid key, because a
      project-wide quota would reject every free model alike. Once the free models
      run out, the paid key starts at the chain head.
    - Anything else, a paid-key 429, a free 429 with no paid key (the chain as it
      was before the paid tier), or a failure with no step left, is re-raised.
    Before every step past the first, the `deadline` gate raises
    `_GeminiStop("gemini_deadline")`, so the whole walk shares one budget.
    """
    tiers = [("free", settings.gemini_api_key or "")]
    if settings.gemini_api_key_paid:
        tiers.append(("paid", settings.gemini_api_key_paid))
    models = settings.gemini_models
    for t, (tier, key) in enumerate(tiers):
        paid_next = t + 1 < len(tiers)
        client = _gemini_client(settings, key)
        for i, model in enumerate(models):
            try:
                resp = attempt(client, model)
            except _GeminiStop:
                raise
            except Exception as exc:
                if attempts is not None:
                    attempts.append({"tier": tier, "model": model, **describe(exc)})
                quota = paid_next and _gemini_quota_exhausted(exc)
                if not (quota or _gemini_overloaded(exc)):
                    raise
                next_model = i + 1 < len(models) and (not quota or _gemini_per_model_quota(exc))
                if not (next_model or paid_next):
                    raise
                log.warning("%s: %s %s on the %s key — %s", caller, model,
                            "quota exhausted (429)" if quota else f"overloaded ({getattr(exc, 'code', None)})", tier,
                            f"trying {models[i + 1]}" if next_model else "switching to the paid key")
                if time.monotonic() > deadline:  # the same budget gate as the first generate
                    raise _GeminiStop("gemini_deadline") from exc
                if next_model:
                    continue
                break
            if tier == "paid":
                log.info("%s: clip %s answered by the PAID Gemini key (%s)", caller, clip_id, model)
            return resp, model, tier
    raise AssertionError("unreachable: the last step of the walk always returns or raises")


def _gemini_upload(client: Any, rendition: Path, deadline: float,
                   uploads: list[tuple[Any, str]]) -> Any:
    """Upload `rendition` with `client` and wait for it to go ACTIVE. The file is
    recorded in `uploads` as soon as it exists, so the caller's cleanup deletes it
    even on a timeout. Raises `_GeminiStop` on a FAILED file or a spent deadline."""
    up = client.files.upload(file=str(rendition))
    uploads.append((client, up.name))
    # A video enters PROCESSING first; poll files.get until ACTIVE, bounded by
    # the total deadline, and bail on FAILED — never spin to the bound.
    while _file_state(up) == "PROCESSING":
        if time.monotonic() > deadline:
            raise _GeminiStop("gemini_upload_timeout")
        time.sleep(2)
        up = client.files.get(name=up.name)
    if _file_state(up) != "ACTIVE":
        raise _GeminiStop(
            "gemini_upload_failed", f"file state {_file_state(up)}: {getattr(up, 'error', None)}"
        )
    if time.monotonic() > deadline:  # upload+poll ate the budget — don't add a full generate
        raise _GeminiStop("gemini_upload_timeout")
    return up


def call_gemini_vlm(
    rendition: Path, prompt: str, context: str, settings: Settings, *,
    diag: dict | None = None, clip_id: int | None = None,
) -> dict | None:
    """Cloud fallback: score the FULL rendition video with Gemini when the DGX is
    unreachable, so a clip still gets a verdict. Returns the raw verdict dict, or
    None (never raises) on any failure — unconfigured, upload/processing failure,
    SAFETY block, quota, timeout, or malformed body.

    EGRESSES the clip video+audio + a first-name roster to Google (D10 amendment).
    safety_settings are OFF because FPS/gaming violence would otherwise be blocked
    (the whole point of the fallback is BF6 clips the DGX couldn't score). Every
    uploaded file is deleted after the call (don't leave clips on Google's API 48h).

    The generate call walks `_gemini_chain` (key tiers x the D6 model chain); each
    key uploads once and its models share that upload, because a file uploaded
    under the free key's project can't be read with the paid key.
    `diag["gemini_model"]` / `diag["gemini_key_tier"]` record what answered; on a
    failure `diag["error_detail"]` keeps its cause, and `diag["gemini_attempts"]`
    lists every failed call of the walk (success or not).
    """
    def _note(**kw: object) -> None:
        if diag is not None:
            diag.update(kw)

    if not settings.gemini_configured:
        _note(error="gemini_unconfigured")
        return None

    deadline = time.monotonic() + settings.gemini_total_deadline_s
    uploads: list[tuple[Any, str]] = []
    attempts: list[dict] = []
    try:
        from google.genai import types
        safety = [
            types.SafetySetting(category=c, threshold="BLOCK_NONE")  # it's a game
            for c in ("HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH",
                      "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT")
        ]
        config = types.GenerateContentConfig(
            system_instruction=prompt + _GEMINI_VIDEO_ADAPTER,
            temperature=0.2,
            safety_settings=safety,
        )  # NO response_mime_type — it fights the pipeline (spike)
        video_parts: dict[int, Any] = {}  # id(client) -> the Part for its upload

        def _attempt(client: Any, model: str) -> Any:
            part = video_parts.get(id(client))
            if part is None:
                up = _gemini_upload(client, rendition, deadline, uploads)
                part = video_parts[id(client)] = types.Part(
                    file_data=types.FileData(file_uri=up.uri, mime_type=up.mime_type),
                    media_processing="STATIC",  # spike: agentic ~2.5x cost, no gain on <45s clips
                )
            return client.models.generate_content(
                model=model,
                contents=[part, types.Part(text=context)],  # no transcript: Gemini has native audio
                config=config,
            )

        resp, model, tier = _gemini_chain(settings, deadline, _attempt, caller="call_gemini_vlm",
                                          clip_id=clip_id, attempts=attempts)
        cand = (resp.candidates or [None])[0]
        content = getattr(cand, "content", None) if cand else None
        parts = getattr(content, "parts", None) if content else None
        if not parts:  # SAFETY block or empty -> content/parts is None
            _note(error="gemini_blocked", gemini_finish=str(getattr(cand, "finish_reason", None)))
            return None
        text = "".join(
            p.text for p in parts
            if getattr(p, "text", None) and not getattr(p, "thought", False)
        )
        usage = getattr(resp, "usage_metadata", None)
        _note(gemini_model=model, gemini_key_tier=tier,
              prompt_token_count=getattr(usage, "prompt_token_count", None),
              candidates_token_count=getattr(usage, "candidates_token_count", None))
        parsed = _parse_content(text)  # reuse the fence-stripping parser
        if parsed is None:
            _note(error="gemini_bad_body", error_detail={"body": redact(text)})
        return parsed
    except _GeminiStop as stop:
        _note(error=stop.kind)
        if (detail := _stop_detail(stop)) is not None:
            _note(error_detail=detail)
        return None
    except Exception as exc:  # noqa: BLE001 — logged with its cause by _gemini_fail_log
        detail = describe(exc)
        _gemini_fail_log(f"call_gemini_vlm ({rendition.name})", exc, detail)
        _note(error="gemini_error", error_detail=detail)
        return None
    finally:
        if attempts:
            _note(gemini_attempts=attempts)
        # Each key's client deletes its own upload: a file lives in the project
        # that uploaded it.
        for client, name in uploads:
            with contextlib.suppress(Exception):
                client.files.delete(name=name)


def call_gemini_text(
    system: str, user: str, settings: Settings, diag: dict | None = None, *,
    timeout_s: float, clip_id: int | None = None,
) -> dict | None:
    """Text-only Gemini call returning the parsed JSON object, or None (never
    raises). The clip-reanalyze intent parse's fallback when the DGX is
    unavailable (D2): no upload, walks the same `_gemini_chain` (key tiers x the
    D6 model chain, one `gemini_total_deadline_s` budget) as `call_gemini_vlm`, and
    `diag["gemini_model"]` / `diag["gemini_key_tier"]` record what answered.

    `timeout_s` is passed per request as `http_options`, because the cached
    `_gemini_client` carries `gemini_timeout_s` (300s) and is keyed only by the API
    key, so a copied Settings would not shorten it.

    EGRESSES `user` verbatim (the owner's note) to Google.
    `diag["error_detail"]` / `diag["gemini_attempts"]` are call_gemini_vlm's.
    """
    def _note(**kw: object) -> None:
        if diag is not None:
            diag.update(kw)

    if not settings.gemini_configured:
        _note(error="gemini_unconfigured")
        return None
    deadline = time.monotonic() + settings.gemini_total_deadline_s
    attempts: list[dict] = []
    try:
        from google.genai import types
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=0.0,  # a parse, not copy: the same note should read the same way
            http_options=types.HttpOptions(timeout=int(timeout_s * 1000)),
        )

        def _attempt(client: Any, model: str) -> Any:
            return client.models.generate_content(model=model, contents=user, config=config)

        resp, model, tier = _gemini_chain(settings, deadline, _attempt, caller="call_gemini_text",
                                          clip_id=clip_id, attempts=attempts)
        cand = (resp.candidates or [None])[0]
        content = getattr(cand, "content", None) if cand else None
        parts = getattr(content, "parts", None) if content else None
        if not parts:
            _note(error="gemini_blocked", gemini_finish=str(getattr(cand, "finish_reason", None)))
            return None
        text = "".join(
            p.text for p in parts
            if getattr(p, "text", None) and not getattr(p, "thought", False)
        )
        _note(gemini_model=model, gemini_key_tier=tier)
        parsed = _parse_content(text)
        if parsed is None:
            _note(error="gemini_bad_body", error_detail={"body": redact(text)})
        return parsed
    except _GeminiStop as stop:
        _note(error=stop.kind)
        if (detail := _stop_detail(stop)) is not None:
            _note(error_detail=detail)
        return None
    except Exception as exc:  # noqa: BLE001 — logged with its cause by _gemini_fail_log
        detail = describe(exc)
        _gemini_fail_log("call_gemini_text", exc, detail)
        _note(error="gemini_error", error_detail=detail)
        return None
    finally:
        if attempts:
            _note(gemini_attempts=attempts)


def _normalize_best_ts(value: object) -> float | None:
    """Peak-moment timestamp in seconds, or None when absent/invalid — the missing
    sentinel, distinct from a real 0.0 (so R1b falls back to the baseline rather
    than re-cutting frame 0). No upper clamp here (validate_verdict has no
    duration); R1b clamps to the clip length at cut time."""
    try:
        ts = float(value)  # ty: ignore[invalid-argument-type]
    except (TypeError, ValueError, OverflowError):  # OverflowError: a huge int in the JSON
        return None
    if not math.isfinite(ts) or ts < 0:
        return None
    return ts


def _normalize_segments(value: object) -> list[dict]:
    """Coerce the model's timeline to `[{start, end, text}]` with float bounds,
    dropping any malformed entry. Non-list or all-dropped -> []; never raises."""
    if not isinstance(value, list):
        return []
    out: list[dict] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        try:
            start = float(item.get("start"))
            end = float(item.get("end"))
        except (TypeError, ValueError, OverflowError):  # OverflowError: a huge int in the JSON
            continue
        if not (math.isfinite(start) and math.isfinite(end)):
            continue
        start, end = max(0.0, start), max(0.0, end)
        if end < start:
            continue
        out.append({"start": start, "end": end, "text": str(item.get("text") or "")})
    out.sort(key=lambda s: s["start"])
    return out


def _snap(t: float | None, anchors: list[float], duration: float | None) -> float | None:
    """Clamp a proposed boundary to [0, duration], then move it onto the nearest HUD
    event time within _SNAP_S."""
    if t is None:
        return None
    if duration:
        t = min(t, float(duration))
    near = min(anchors, key=lambda a: abs(a - t), default=None)
    if near is not None and abs(near - t) <= _SNAP_S + 1e-9:
        t = near
    return round(t, 3)


def normalize_edit_proposal(
    raw: dict, hud_events: list[dict] | None = None, duration_s: float | None = None
) -> dict | None:
    """The edit adapter's five keys as `edit_proposal`, or None when the raw answer
    has none of them. `story` is bounded to 200 chars, an unknown `story_type` or
    `edit_confidence` reads None, and each boundary is clamped to [0, duration] and
    snapped to the nearest HUD event start or end within 1 s (banners excluded)."""
    if not any(k in raw for k in _EDIT_KEYS):
        return None
    # A banner is never an anchor: it states the stakes, and offered as a boundary it
    # made story cuts worse (the model started the story at the banner, 7bc1166).
    anchors = sorted({
        float(v) for e in hud_events or [] if e.get("kind") != "banner"
        for v in (e.get("t"), e.get("t_end"))
        if isinstance(v, int | float) and not isinstance(v, bool)
    })
    story_type = raw.get("story_type")
    confidence = raw.get("edit_confidence")
    return {
        "story": str(raw.get("story") or "")[:_STORY_MAX_CHARS],
        # isinstance first, because an unhashable value (a list) raises on the
        # frozenset membership test and would throw away the whole verdict.
        "story_type": story_type if isinstance(story_type, str) and story_type in _STORY_TYPES
        else None,
        "keep_start": _snap(_normalize_best_ts(raw.get("keep_start")), anchors, duration_s),
        "keep_end": _snap(_normalize_best_ts(raw.get("keep_end")), anchors, duration_s),
        "edit_confidence": confidence if isinstance(confidence, str)
        and confidence in ("sure", "torn") else None,
    }


# The verdict's JSON Schema, sent as `response_format` on every DGX verdict call so
# vLLM enforces the keys while decoding: `json_object` guarantees JSON but not keys,
# and a verdict once came back without `segments`. It must change together with
# validate_verdict and the prompts' key lists (test_detect checks both). Properties
# follow the prompts' order, because a constrained decoder emits them in schema
# order. `noticed` is battlefield-6.md's scratchpad: offered so grammar decoding
# doesn't strip it, never required because detect.md doesn't ask for it.
# `best_frame_ts` is optional because validate_verdict reads its absence as None.
# Only type/properties/required/items/additionalProperties/enum are used, because a
# keyword a vLLM structured-output backend doesn't support can 400 every verdict;
# validate_verdict clamps ranges instead of `minimum`/`maximum`. validate_verdict
# stays the fallback layer for lanes that don't enforce the schema.
_VERDICT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "noticed": {"type": "array", "items": {"type": "string"}},
        "title": {"type": "string"},
        "auto_post": {"type": "boolean"},
        "confidence": {"type": "number"},
        "reason": {"type": "string"},
        "caption": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "segments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "text": {"type": "string"},
                },
                "required": ["start", "end", "text"],
                "additionalProperties": False,
            },
        },
        "best_frame_ts": {"type": "number"},
    },
    "required": ["title", "auto_post", "confidence", "reason", "caption", "tags", "segments"],
    "additionalProperties": False,
}
# The edit adapter's keys (prompts/edit-adapter.md), appended only when the prompt
# carries the adapter, because offering them to a bare prompt could make a proposal
# no one asked for (normalize_edit_proposal reads any of them as one).
_EDIT_SCHEMA_PROPERTIES: dict[str, Any] = {
    "story": {"type": "string"},
    "story_type": {"type": "string", "enum": sorted(_STORY_TYPES)},
    "keep_start": {"type": "number"},
    "keep_end": {"type": "number"},
    "edit_confidence": {"type": "string", "enum": ["sure", "torn"]},
}


def verdict_response_format(*, edit_adapter: bool) -> dict[str, Any]:
    """The `response_format` for a DGX verdict call whose prompt does (or doesn't)
    carry the edit adapter."""
    schema = _VERDICT_SCHEMA
    if edit_adapter:
        schema = {
            **schema,
            "properties": {**schema["properties"], **_EDIT_SCHEMA_PROPERTIES},
            "required": [*schema["required"], *_EDIT_SCHEMA_PROPERTIES],
        }
    return {"type": "json_schema", "json_schema": {"name": "verdict", "strict": True, "schema": schema}}


def validate_verdict(
    raw: dict, *, hud_events: list[dict] | None = None, duration_s: float | None = None
) -> dict:
    """Coerce a raw model dict to the typed verdict contract (peer-review C2).

    Guarantees every consumer sees the right types — critically `tags` as a
    list[str], since it's mirrored into `ai_tags` which the frontend `.map()`s.
    Missing/wrong-typed fields fall back to safe defaults rather than propagating.
    The edit adapter's keys become `edit_proposal` (normalize_edit_proposal, which
    `hud_events` and `duration_s` feed) only when the answer carries them.
    """
    confidence = raw.get("confidence")
    try:
        confidence = float(confidence or 0.0)
    except (TypeError, ValueError, OverflowError):  # OverflowError: json.loads accepts a huge int
        confidence = 0.0
    # NaN/inf must not read as a real score: min(1.0, nan) == 1.0 would clamp a
    # garbage verdict to full confidence, wrongly SKIPPING the sub-threshold rescore
    # and storing a false 1.0 (Python json.loads accepts NaN). Treat non-finite as 0.
    if not math.isfinite(confidence):
        confidence = 0.0
    confidence = max(0.0, min(1.0, confidence))
    raw_tags = raw.get("tags")
    tags = [str(t) for t in raw_tags if isinstance(t, (str, int, float))] if isinstance(raw_tags, list) else []
    verdict: dict[str, Any] = {
        "title": str(raw.get("title") or ""),  # AI headline (D10, distinct from caption)
        "auto_post": raw.get("auto_post") is True,  # only a real bool True; anything else -> False
        "confidence": confidence,
        "reason": str(raw.get("reason") or ""),
        "caption": str(raw.get("caption") or ""),
        "tags": tags,
        "segments": _normalize_segments(raw.get("segments")),  # timestamped timeline (R2)
        "best_frame_ts": _normalize_best_ts(raw.get("best_frame_ts")),  # poster peak (R2)
    }
    proposal = normalize_edit_proposal(raw, hud_events, duration_s)
    if proposal is not None:
        verdict["edit_proposal"] = proposal
    return verdict


def _persist(
    clip_id: int,
    detection_json: dict,
    ai_tags: list[str] | None,
    *,
    title: str | None = None,
    caption: str | None = None,
    history_request_id: int | None = None,
) -> None:
    """Stamp detection_attempted_at (always) + store the verdict/degrade record.

    On a valid verdict, also write `ai_tags` and the AI title/caption onto the
    clip columns the feed reads — so the library shows what detection wrote,
    not only Slack. A degrade leaves those columns untouched so a later
    successful re-attempt (reconcile) can fill them.

    `history_request_id` (a reanalysis) first appends the row's current verdict and
    title/caption to `detection_history`, in the same commit. Snapshotting here
    rather than before the ~100s model call is what lets a title PATCH made during
    the call still land in history.
    """
    with Session(engine) as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            return
        if history_request_id is not None:
            entry = {
                "replaced_at": utcnow().isoformat(),
                "request_id": history_request_id,
                "detection_json": clip.detection_json,
                "title": clip.title,
                "caption": clip.caption,
            }
            # A new list, never an in-place append: the JSON column has no mutation tracking.
            clip.detection_history = [*(clip.detection_history or []), entry]
        clip.detection_attempted_at = utcnow()
        clip.detection_json = detection_json
        if ai_tags is not None:
            clip.ai_tags = ai_tags
        # Non-empty AI title replaces the READY-seeded "{game} · {time}" fallback
        # (and any prior AI title on rescore). Empty title leaves the column alone.
        if title:
            clip.title = title
        if caption is not None:
            clip.caption = caption or None
        # Retry bookkeeping (detection-fallback-resilience): a retriable degrade arms
        # detection_next_retry_at on the bounded backoff so the reconcile loop
        # re-attempts it; a verdict, a permanent degrade, or an exhausted budget
        # clears it so the clip leaves the retry pool.
        if "error" not in detection_json:
            clip.detection_retry_count = None  # verdict — clean slate
            clip.detection_next_retry_at = None
        elif _retriable_degrade(detection_json):
            n = clip.detection_retry_count or 0
            clip.detection_retry_count = n + 1
            clip.detection_next_retry_at = (
                utcnow() + _RETRY_BACKOFF[n] if n < len(_RETRY_BACKOFF) else None
            )
            if clip.detection_next_retry_at is None:
                log.warning(
                    "detect_clip: clip %s permanently degraded after %d reconcile "
                    "retries (dgx=%s fallback=%s) — giving up",
                    clip_id, n,
                    detection_json.get("error"), detection_json.get("fallback_error"),
                )
        else:
            clip.detection_next_retry_at = None  # permanent failure — never retry
        session.add(clip)
        session.commit()


def _failure_detail(error_detail: dict | None, meta: dict) -> dict:
    """The detail keys a failed analysis records beside its kinds, present only when
    known: `error_detail` (the DGX / ffmpeg / exception cause), and from
    `_cloud_fallback`'s `meta` the `fallback_error_detail`, `gemini_attempts`, and
    `fallback_chain`. reanalyze_clip's `diag` mirrors detect_clip's degrade record
    with it."""
    out = {"error_detail": error_detail} if error_detail is not None else {}
    for k in ("fallback_error_detail", "gemini_attempts", "fallback_chain"):
        if k in meta:
            out[k] = meta[k]
    return out


# _cloud_fallback's "the clip vanished mid-flight" outcome: persist nothing.
_CLIP_GONE = "clip_gone"

# Parakeet failure kinds that mean the ASR service itself failed (not a local bug like
# asr_exception or missing rendition), eligible for the OpenAI ASR fallback.
_ASR_SERVICE_ERRORS = frozenset({
    "asr_unreachable", "asr_timeout", "asr_http_error", "asr_bad_body",
})


def _openai_asr_fallback(rendition: Path, settings: Settings, meta: dict) -> str | None:
    """Fallback transcription via OpenAI on the OpenAI hop when Parakeet's service
    failed. Never raises and never calls health.record_asr (OpenAI isn't the DGX ASR
    service health tracks)."""
    if not settings.asr_configured or meta.get("asr_error") not in _ASR_SERVICE_ERRORS:
        return None
    if meta.get("asr_upload") == "mp4_fallback":
        # Parakeet's upload already failed audio extraction, so there is no audio track
        # worth re-extracting or sending to OpenAI.
        meta["asr_fallback_error"] = "no_audio"
        return None
    try:
        name, data, ctype = asr._upload_body(rendition, {})
    except Exception as exc:
        log.warning("detect: OpenAI ASR audio extract failed on %s — continuing without transcript",
                    rendition, exc_info=True)
        meta["asr_fallback_error"] = "asr_fallback_exception"
        meta["asr_fallback_error_detail"] = describe(exc)
        return None
    if not ctype.startswith("audio/"):
        meta["asr_fallback_error"] = "no_audio"
        return None
    adiag: dict[str, Any] = {}
    body = openai_client.transcribe(name, data, ctype, settings, adiag)
    if body is None:
        meta["asr_fallback_error"] = adiag.get("error", "openai_asr_failed")
        if "error_detail" in adiag:
            meta["asr_fallback_error_detail"] = adiag["error_detail"]
        return None
    text = asr.format_transcript(body)
    if text:
        meta["transcript"] = text
        meta["had_transcript"] = True
        meta["asr_provider"] = "openai"
        return text
    return None


def _cloud_fallback(
    clip_id: int,
    rendition: Path,
    prompt: str,
    meta: dict,
    *,
    dgx_prompt: str,
    messages: list[dict],
    transcript: str | None,
    error: str,
    prior_error: str | None,
    settings: Settings,
    context_suffix: str = "",
    context_tail: str = "",
    note: str | None = None,
    error_detail: dict | None = None,
    on_cloud: Callable[[str], None] | None = None,
    final_attempt: bool = False,
) -> tuple[dict | None, str | None]:
    """The DGX-unavailable -> Gemini -> OpenAI policy, shared by `detect_clip` and
    `reanalyze_clip` so it has one home. Returns `(raw, last_error)`:

    - `(None, None)`: no fallback — the DGX kind isn't an outage, neither cloud
      provider is configured, or `wait_first` holds; the caller degrades with the
      DGX kind.
    - `(None, _CLIP_GONE)`: the clip vanished before any cloud call; persist nothing.
    - `(None, kind)`: every configured cloud hop failed, with `kind` as the last
      hop's error; `meta` gains `fallback_chain`, `fallback_error_detail` (from the
      last hop), and `gemini_attempts` (when Gemini ran) for the degrade record.
    - `(raw, None)`: a cloud verdict; `meta` is updated in place to describe it
      (including `fallback_chain`), `error_detail` (the DGX failure's) landing as
      `fallback_reason_detail`.

    `prompt` is the system prompt for Gemini (its `prompt_version` hashes it plus
    `_GEMINI_VIDEO_ADAPTER`); `dgx_prompt` is the system prompt last sent to the DGX
    and is sent verbatim to OpenAI (its `prompt_version` hashes it). `context_suffix`
    carries length + HUD facts for Gemini; `context_tail` is the same pair as the DGX
    appended it (`_context_tail`), so OpenAI's user text differs from the DGX's only
    in the roster; `note` is the optional reanalysis note, placed for Gemini before
    `context_suffix` and for OpenAI via `_user_text` (matching DGX).
    `on_cloud(provider)` runs just before each cloud provider is actually called.
    """
    # Cloud fallback: the DGX is UNAVAILABLE (unreachable / in cooldown) and a cloud
    # provider is configured — score with Gemini, then OpenAI, instead of degrading to
    # no text (the failure that left clips 261–268 blank). A router refusal
    # (_DGX_WAIT_FIRST: 503 no capacity, 429 busy, 502 backend failed) re-tries the
    # DGX after one reconcile cycle (+5 min) and only a SECOND consecutive refusal
    # falls back, because every clip that scores locally is one that never egresses
    # (Devon, 2026-09-13). A first refusal on the LAST scheduled attempt goes straight
    # to the cloud, because there is no later retry left to wait for (clip 334,
    # 2026-10-31, gave up unscored when its +1 h retry's 503 followed a timeout).
    wait_first = (
        error in _DGX_WAIT_FIRST and prior_error not in _DGX_WAIT_FIRST and not final_attempt
    )
    if (
        error not in _DGX_UNAVAILABLE
        or not (settings.gemini_configured or settings.openai_configured)
        or wait_first
    ):
        return None, None
    # First-name-only roster (less PII off-box); re-open a session since the DGX one
    # is closed and this path only runs during an outage.
    with Session(engine) as session:
        gclip = session.get(Clip, clip_id)
        if gclip is None:
            # Clip vanished mid-flight — the persist would no-op anyway, so
            # don't call either cloud provider (and never with the full-name context).
            log.warning("detect: clip %s gone before cloud fallback", clip_id)
            return None, _CLIP_GONE
        base_context = build_roster_context(gclip, session, first_name_only=True)

    chain: list[dict[str, Any]] = []
    last_err: str | None = None
    last_detail: dict | None = None

    if settings.gemini_configured:
        gcontext = "\n\n".join(
            part for part in (
                base_context,
                _note_block(note) if note is not None else "",
                context_suffix,
            ) if part
        )
        if on_cloud is not None:
            on_cloud("gemini")
        gem_diag: dict[str, Any] = {}
        g0 = time.monotonic()
        raw = call_gemini_vlm(rendition, prompt, gcontext, settings, diag=gem_diag, clip_id=clip_id)
        gem_latency = round(time.monotonic() - g0, 1)
        if "gemini_attempts" in gem_diag:
            meta["gemini_attempts"] = gem_diag["gemini_attempts"]
        if raw is not None:
            chain.append({"provider": "gemini", "kind": "ok"})
            meta["fallback_chain"] = chain
            # Gemini succeeded. Note WHY the DGX failed under fallback_reason, NOT
            # "error" — export_slack hides any verdict whose json has an "error" key.
            meta["provider"] = "gemini"
            meta["model"] = gem_diag.get("gemini_model")
            # model_resident described the FAILED DGX attempt — meaningless for a
            # Gemini verdict, and would skew a "swap avoided" query over detection_json.
            meta.pop("model_resident", None)
            # Gemini watches the uploaded video, not the sampled frames (see reanalyze_clip).
            meta.pop("sampling", None)
            meta["prompt_version"] = _prompt_hash(prompt + _GEMINI_VIDEO_ADAPTER)
            meta["fallback_reason"] = error
            if error_detail is not None:
                meta["fallback_reason_detail"] = error_detail
            meta["had_transcript"] = False  # Gemini used native audio, not the ASR text
            meta["transcript"] = None  # keep transcript consistent with had_transcript
            meta["gemini_latency_s"] = gem_latency
            for k in ("gemini_model", "gemini_key_tier", "prompt_token_count",
                      "candidates_token_count"):
                if k in gem_diag:
                    meta[k] = gem_diag[k]
            log.info("detect: clip %s scored by GEMINI fallback (DGX %s) in %.1fs",
                     clip_id, error, gem_latency)
            return raw, None
        last_err = gem_diag.get("error", "gemini_failed")
        last_detail = gem_diag.get("error_detail")
        hop: dict[str, Any] = {"provider": "gemini", "kind": last_err}
        if last_detail is not None:
            hop["detail"] = last_detail
        chain.append(hop)

    if settings.openai_configured:
        if on_cloud is not None:
            on_cloud("openai")
        openai_transcript = transcript
        if openai_transcript is None:
            openai_transcript = _openai_asr_fallback(rendition, settings, meta)
        # The DGX's own tail (not Gemini's `context_suffix`, which joins with blank
        # lines), so the OpenAI user text differs from the DGX's only in the roster.
        ocontext = base_context + context_tail
        # Reuse the DGX's frame-label and base64 image blocks (everything after its
        # initial text block) so frames are not re-sampled and full real names from
        # the DGX roster text never leave the box.
        frame_blocks = messages[1]["content"][1:]
        openai_messages = [
            {"role": "system", "content": dgx_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": _user_text(ocontext, openai_transcript, note)},
                    *frame_blocks,
                ],
            },
        ]
        o_diag: dict[str, Any] = {}
        o0 = time.monotonic()
        content = openai_client.chat(
            openai_messages,
            settings,
            o_diag,
            timeout_s=settings.openai_timeout_s,
            label=f"clip {clip_id}",
        )
        openai_latency = round(time.monotonic() - o0, 1)
        raw = None
        if content is not None:
            raw = _parse_content(content)
            if raw is None:
                o_diag["error"] = "openai_bad_json"
                if content.strip():
                    o_diag["error_detail"] = {"body": redact(content)}
        if raw is not None:
            chain.append({"provider": "openai", "kind": "ok"})
            meta["fallback_chain"] = chain
            meta["provider"] = "openai"
            meta["model"] = o_diag.get("openai_model") or settings.openai_model
            meta["prompt_version"] = _prompt_hash(dgx_prompt)
            meta["fallback_reason"] = error
            if error_detail is not None:
                meta["fallback_reason_detail"] = error_detail
            meta.pop("model_resident", None)
            for k in ("openai_usage", "openai_latency_s", "finish_reason", "content_chars"):
                if k in o_diag:
                    meta[k] = o_diag[k]
            log.info(
                "detect: clip %s scored by OPENAI fallback (DGX %s) in %.1fs",
                clip_id, error, o_diag.get("openai_latency_s", openai_latency),
            )
            return raw, None
        last_err = o_diag.get("error", "openai_failed")
        last_detail = o_diag.get("error_detail")
        hop = {"provider": "openai", "kind": last_err}
        if last_detail is not None:
            hop["detail"] = last_detail
        chain.append(hop)

    meta["fallback_chain"] = chain
    if last_detail is not None:
        meta["fallback_error_detail"] = last_detail
    return None, last_err


def _prompt_hash(text: str) -> str:
    """The 16-hex `prompt_version` every stored verdict carries (load_prompt's form)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _copy_span(clip: Clip) -> tuple[float, float] | None:
    """A live copy's kept span in source time (auto_edit.edit_json), else None."""
    if not live_copy(clip):
        return None
    edit = clip.edit_json or {}
    start, end = edit.get("keep_start"), edit.get("keep_end")
    if not isinstance(start, int | float) or not isinstance(end, int | float):
        return None
    return float(start), float(end)


def _recut_poster(
    clip_id: int,
    best_ts: float | None,
    rendition: Path | None,
    thumbnail: Path | None,
    duration_s: float | None,
    meta: dict,
    settings: Settings,
    copy_span: tuple[float, float] | None = None,
) -> None:
    """R1b: move the poster onto the model's peak moment, re-cutting in place over
    the same thumbnail path (atomic). Timeout-bounded and best-effort — a slow or
    failing re-cut must never fail or hang detection (F1); it just leaves the
    process baseline. Records `thumbnail_refined_ts` in `meta` for the persist.
    `copy_span` is a live copy's kept [keep_start, keep_end] (source time): a peak
    outside it is skipped, because the served copy doesn't have that frame. A
    `thumbnail` outside `settings.media_root` is skipped too (`poster_under_media_root`)."""
    if copy_span is not None and best_ts is not None and not (
        copy_span[0] <= best_ts <= copy_span[1]
    ):
        return
    if (
        best_ts is not None and thumbnail is not None
        and duration_s is not None and rendition is not None and rendition.is_file()
        and poster_under_media_root(thumbnail, clip_id, settings)
    ):
        try:
            cut_thumbnail(rendition, thumbnail, duration_s, at=best_ts, timeout=_FFMPEG_TIMEOUT_S)
            meta["thumbnail_refined_ts"] = best_ts
        except Exception as exc:
            # The summary carries ffmpeg's stderr tail, which the traceback doesn't.
            log.warning(
                "detect: clip %s thumbnail re-cut at %.1fs failed (%s) — keeping baseline",
                clip_id, best_ts, summarize(describe(exc)), exc_info=True,
            )


def maybe_rescore(
    pass1_verdict: dict,
    pass1_raw: dict,
    *,
    rendition: Path,
    duration_s: float | None,
    prompt: str,
    context: str,
    transcript: str | None,
    settings: Settings,
    max_tokens: int | None = None,
    job_key: str | None = None,
    response_format: dict | None = None,
) -> tuple[dict, dict, dict]:
    """Promote-only second pass for a sub-threshold pass-1 verdict (detection-tuning
    item 2). Returns (final_verdict, final_raw, rescore_meta).

    Never raises and can only RAISE a verdict, never lower it (D2 precision-first):
    any failure (feature off, no dense frames, DGX down, malformed JSON, or an
    unexpected exception) returns the pass-1 verdict, and pass 2 is adopted only when
    it beats pass 1 AND clears the bar the clip fell under. `final_raw` is the winning
    verdict's raw; on a promote with empty pass-2 fields the stored title/caption/tags
    fall back to pass 1, so those columns can differ from `final_raw` — pass 1's full
    raw is kept in `rescore.pass1_raw` for the calibration log. `max_tokens` is pass 1's
    (EDIT_MAX_TOKENS when its prompt carries the edit adapter), and so is
    `response_format` (verdict_response_format for pass 1's prompt).
    """
    threshold = settings.detect_rescore_threshold
    # Skip: feature disabled (threshold 0 or no frame budget), already accepted
    # (promote-only can't improve an accept), or already at/above the bar.
    if (threshold <= 0 or settings.detect_rescore_frames <= 0
            or pass1_verdict["auto_post"] or pass1_verdict["confidence"] >= threshold):
        return pass1_verdict, pass1_raw, {"triggered": False}

    # pass1_raw stays in meta so "why did pass 1 say 0.3 and pass 2 say 0.8?" is still
    # answerable after a promote swaps the top-level raw to pass 2's.
    meta: dict = {
        "triggered": True, "promoted": False,
        "pass1_confidence": pass1_verdict["confidence"], "pass1_raw": pass1_raw,
    }
    try:
        with tempfile.TemporaryDirectory(prefix="kf-rescore-") as tmp:
            sample_diag: dict = {}
            frames = sample_frames_dense(
                rendition, settings.detect_rescore_frames, Path(tmp), duration_s, diag=sample_diag,
            )
            meta.update({
                k: sample_diag[k]
                for k in (
                    "peaks",
                    "astats_status",
                    "extracted",
                    "dropped",
                    "error",
                    "error_detail",
                )
                if k in sample_diag
            })
            if not frames:
                meta.setdefault("error", "no_dense_frames")
                return pass1_verdict, pass1_raw, meta
            messages = build_messages(prompt, context, frames, transcript)  # reuse pass-1 transcript
            vlm_diag: dict = {}
            t0 = time.monotonic()
            raw2 = call_vlm(
                messages, settings, diag=vlm_diag, max_tokens=max_tokens, component="rescore",
                session_key=job_key, response_format=response_format,
            )
            meta["pass2_latency_s"] = round(time.monotonic() - t0, 1)
            if "lane" in vlm_diag:
                meta["pass2_lane"] = vlm_diag["lane"]
            if raw2 is None:
                meta["error"] = vlm_diag.get("error", "vlm_failed")
                if "error_detail" in vlm_diag:
                    meta["error_detail"] = vlm_diag["error_detail"]
                return pass1_verdict, pass1_raw, meta
            # Validate + decide INSIDE the try so even a malformed pass 2 (e.g. a huge
            # int that overflows float()) degrades to pass 1 instead of escaping into
            # detect_clip's outer handler, which would erase the valid pass-1 verdict.
            pass2 = validate_verdict(raw2)
            meta["pass2_confidence"] = pass2["confidence"]
            # Adopt pass 2 only when it BEATS pass 1 AND crosses the bar the clip fell
            # under. A mere 0.20->0.35 bump that crosses nothing is discarded — it would
            # only inflate confidence and skew item 3.4's calibration log (rescored rows
            # would be a max of two draws while single-pass rows aren't). pass2's score
            # stays in meta regardless.
            crosses = pass2["confidence"] >= threshold or pass2["auto_post"]
            if pass2["confidence"] > pass1_verdict["confidence"] and crosses:
                # Keep pass 2's score/timeline but fall back to pass 1 for any field
                # pass 2 left empty, so a promote never blanks good metadata.
                final = dict(pass2)
                final["title"] = pass2["title"] or pass1_verdict["title"]
                final["caption"] = pass2["caption"] or pass1_verdict["caption"]
                final["tags"] = pass2["tags"] or pass1_verdict["tags"]
                meta["promoted"] = True
                return final, raw2, meta
            return pass1_verdict, pass1_raw, meta
    except Exception as exc:
        # The wrap is load-bearing: detect_clip's outer handler persists a verdict-less
        # {"error":"exception"}, so an escaping pass-2 bug would erase the valid pass-1
        # score (and stick, since `exception` is a permanent degrade reconcile never retries).
        log.exception("maybe_rescore: unexpected failure — keeping pass-1 verdict")
        meta["error"] = "exception"
        meta["error_detail"] = describe(exc)
        return pass1_verdict, pass1_raw, meta


def _context_tail(length_line: str, hud_facts: str | None) -> str:
    """What `detect_clip` and `reanalyze_clip` append to the roster to make the DGX
    context, so the OpenAI hop can rebuild the same text on a first-name roster with
    the same separators."""
    tail = f"\n{length_line}" if length_line else ""
    return tail + (f"\n\n{hud_facts}" if hud_facts else "")


def _clip_length_line(duration_s: float | None) -> str:
    """The user-message line the edit adapter's boundaries need (its "no cut" is
    `keep_end` = the clip length)."""
    return f"Clip length: {duration_s:.1f}s." if duration_s else ""


def _retry_without_adapter(
    messages: list[dict], first_diag: dict, settings: Settings, game_name: str | None,
    meta: dict, job_key: str,
) -> tuple[dict | None, dict, str]:
    """The adapter'd verdict ran into max_tokens: ask the DGX once more with the bare
    prompt and detect_max_tokens, so the edit keys can never cause a degrade or a
    Gemini fallback. Records `meta["proposal_retry"]` (the first call's kind, finish
    reason and size, and the retry's outcome) and points `prompt_version` at the bare
    prompt. Returns (raw, the retry's diag, the bare prompt)."""
    bare, bare_hash, _source, _fallback = load_prompt(settings, game_name, edit_adapter=False)
    log.warning("detect: edit-adapter verdict truncated (%s chars) — retrying on the DGX "
                "without the adapter", first_diag.get("content_chars"))
    diag: dict = {}
    t0 = time.monotonic()
    raw = call_vlm([{"role": "system", "content": bare}, *messages[1:]], settings, diag=diag,
                   session_key=job_key,
                   response_format=verdict_response_format(edit_adapter=False))
    meta["proposal_retry"] = {
        **{k: first_diag[k] for k in ("error", "finish_reason", "content_chars", "lane")
           if k in first_diag},
        "retry_latency_s": round(time.monotonic() - t0, 1),
        "outcome": "verdict" if raw is not None else diag.get("error", "vlm_failed"),
    }
    meta["prompt_version"] = bare_hash
    return raw, diag, bare


def detect_clip(clip_id: int, *, settings: Settings | None = None) -> None:
    """Score one clip and persist the verdict. Never raises (worker seam contract).

    Inert (no stamp) when detection isn't configured, so enabling it later lets
    the worker's idle-loop reconcile pick up clips readied within RECONCILE_WINDOW
    (older ones need backfill_detection). Every other outcome stamps
    `detection_attempted_at`; a transient (retriable) degrade is re-attempted on
    `_RETRY_BACKOFF`, anything else is final.
    """
    settings = settings or get_settings()
    if not settings.dgx_configured:
        _log_inert_once()
        return
    try:
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            if clip is None:
                log.warning("detect_clip: clip %s not found", clip_id)
                return
            # Source time: the untouched rendition, never an edited copy (auto-editor).
            rendition = analysis_rendition_path(clip, settings)
            copy_span = _copy_span(clip)
            thumbnail = Path(clip.thumbnail_path) if clip.thumbnail_path else None
            duration_s = clip.duration_s  # set by worker._process_one from process_clip; reuse, no re-probe (F1)
            # The previous attempt's degrade kind (None on a verdict or a fresh clip) —
            # the two-attempt refusal policy below keys on it, not on the shared retry
            # counter, so an unrelated earlier retry doesn't count as "the second refusal".
            prior_error = (clip.detection_json or {}).get("error")
            # Mirrors _persist's give-up test: no retry is scheduled after this one.
            final_attempt = (clip.detection_retry_count or 0) >= len(_RETRY_BACKOFF)
            context = build_roster_context(clip, session)
            game = session.get(Game, clip.game_id) if clip.game_id else None
            game_name = game.name if game else None
            adapter = edit_adapter_on(settings, game_name)
            length_line = _clip_length_line(duration_s) if adapter else ""
            if length_line:
                context += f"\n{length_line}"
            # The HUD facts ride in `context`, so maybe_rescore (which reuses it) sees
            # them too; Gemini rebuilds its context, so it gets them as a suffix.
            hud_facts = facts_block(clip.hud_events_json)
            if hud_facts:
                context += f"\n\n{hud_facts}"
            hud_events = (clip.hud_events_json or {}).get("events")

        prompt, prompt_hash, prompt_source, prompt_fallback = load_prompt(
            settings, game_name, edit_adapter=adapter
        )
        max_tokens = EDIT_MAX_TOKENS if adapter else None
        meta = {
            "model": settings.dgx_model,
            "provider": "dgx",  # overridden to "gemini" or "openai" on the cloud-fallback path
            "prompt_version": prompt_hash,
            "prompt_source": prompt_source,
            "prompt_fallback": prompt_fallback,
        }

        if rendition is None or not rendition.is_file():
            log.warning("detect_clip: clip %s has no rendition file — degrading", clip_id)
            _persist(clip_id, {**meta, "error": "no_rendition"}, None)
            return
        # Signal that clips are coming so the router can bring up an RG hold; returns
        # at once (daemon thread). Lazy: rg_bringup imports detect.
        from .rg_bringup import warmup
        warmup(settings)

        sampled_duration = duration_s or probe_duration(rendition)
        n, capped = frames_for_rate(sampled_duration, settings.detect_fps,
                                    settings.detect_max_frames)
        # `fps` is the achieved rate (frames / duration, as in reanalyze), `fps_configured`
        # the setting, because a capped clip samples below the rate and the two differ.
        meta["sampling"] = {"fps_configured": settings.detect_fps, "fps": None,
                            "frames": n, "capped": capped}
        with tempfile.TemporaryDirectory(prefix="kf-detect-") as tmp:
            sample_diag: dict = {}
            frames = sample_frames(rendition, n, Path(tmp), diag=sample_diag)
            if frames and sampled_duration:
                meta["sampling"]["fps"] = round(len(frames) / sampled_duration, 3)
            if not frames:
                _persist(clip_id, {**meta, "error": "no_frames", **sample_diag}, None)
                return
            # Weak context (3.3): what players said, if ASR is on and there's
            # speech. None when disabled/failed/silent — detection runs either way.
            asr_diag: dict = {}
            transcript = transcribe(rendition, settings, diag=asr_diag)
            messages = build_messages(prompt, context, frames, transcript)
            vlm_diag: dict = {}
            t0 = time.monotonic()
            dgx_format = verdict_response_format(edit_adapter=adapter)
            raw = call_vlm(messages, settings, diag=vlm_diag, max_tokens=max_tokens,
                           session_key=session_key("clip", clip_id), response_format=dgx_format)
            # The DGX's prompt, budget and schema; the Gemini fallback keeps `prompt`
            # (the edit keys add no egress there).
            dgx_prompt = prompt
            if raw is None and adapter and vlm_diag.get("error") == "truncated_json":
                raw, vlm_diag, dgx_prompt = _retry_without_adapter(
                    messages, vlm_diag, settings, game_name, meta, session_key("clip", clip_id))
                max_tokens = None
                dgx_format = verdict_response_format(edit_adapter=False)
            latency_s = round(time.monotonic() - t0, 1)

        # Record what (if anything) ASR contributed, so a verdict is debuggable,
        # and why not when the call failed (`asr_error`), which a silent clip
        # would otherwise look identical to.
        meta["had_transcript"] = transcript is not None
        meta["transcript"] = transcript
        meta.update(asr_diag)
        # Fold in the VLM call diagnostics so EVERY verdict — success or degrade —
        # carries the truncation signal (finish_reason=length + content_chars) AND
        # which model actually scored it (`model` overrides the dgx_model placeholder
        # above when a resident model was preferred; `model_resident` says a swap was
        # avoided), making both queryable across detection_json.
        for k in ("finish_reason", "content_chars", "model", "model_resident", "lane"):
            if k in vlm_diag:
                meta[k] = vlm_diag[k]

        if raw is None:
            error = vlm_diag.get("error", "vlm_failed")  # specific kind, not a generic lump
            error_detail = vlm_diag.get("error_detail")
            # Kept beside the kind (errors.describe) so the cause outlives the logs.
            detail = {"error_detail": error_detail} if error_detail is not None else {}
            raw, gerr = _cloud_fallback(
                clip_id, rendition, prompt, meta,
                dgx_prompt=dgx_prompt, messages=messages, transcript=transcript,
                error=error, prior_error=prior_error, settings=settings,
                context_suffix="\n\n".join(part for part in (length_line, hud_facts) if part),
                context_tail=_context_tail(length_line, hud_facts),
                error_detail=error_detail, final_attempt=final_attempt,
            )
            if gerr == _CLIP_GONE:
                return
            if gerr is not None:
                # Cloud fallback also failed — record both reasons and degrade as before.
                _persist(clip_id, {**meta, "error": error, **detail, "fallback_error": gerr,
                                   "latency_s": latency_s}, None)
                log.info("detect_clip: clip %s degraded (dgx=%s fallback=%s: %s)", clip_id, error,
                         gerr, summarize(meta.get("fallback_error_detail")))
                return
            if raw is None:
                _persist(clip_id, {**meta, "error": error, **detail, "latency_s": latency_s}, None)
                log.info("detect_clip: clip %s degraded (%s) in %.1fs", clip_id, error, latency_s)
                return

        verdict = validate_verdict(raw, hud_events=hud_events, duration_s=duration_s)

        # Second pass (detection-tuning item 2): a sub-threshold pass-1 verdict gets a
        # denser re-score clustered on the beat. Promote-only. Skip it on cloud
        # fallback paths — rescore would re-hit the down DGX and mix providers within
        # one clip's verdict.
        if meta["provider"] == "dgx":
            verdict, raw, rescore_meta = maybe_rescore(
                verdict, raw, rendition=rendition, duration_s=duration_s,
                prompt=dgx_prompt, context=context, transcript=transcript, settings=settings,
                max_tokens=max_tokens, job_key=session_key("clip", clip_id),
                response_format=dgx_format,
            )
            meta["rescore"] = rescore_meta
            if rescore_meta.get("promoted"):
                verdict.pop("edit_proposal", None)
                proposal = normalize_edit_proposal(raw, hud_events, duration_s)
                if proposal is not None:
                    verdict["edit_proposal"] = proposal
        else:
            meta["rescore"] = {"triggered": False, "skipped": f"provider_{meta['provider']}"}

        _recut_poster(clip_id, verdict["best_frame_ts"], rendition, thumbnail, duration_s, meta,
                      settings, copy_span)

        detection_json = {**verdict, **meta, "latency_s": latency_s, "raw": raw}
        _persist(
            clip_id,
            detection_json,
            verdict["tags"],
            title=verdict["title"].strip() or None,
            caption=verdict["caption"].strip(),
        )
        log.info(
            "detect_clip: clip %s scored conf %.2f auto_post=%s in %.1fs",
            clip_id, verdict["confidence"], verdict["auto_post"], latency_s,
        )
    except Exception as exc:
        # Last-resort: never let detection raise into the worker. Best-effort stamp
        # so a genuinely broken clip isn't reconciled in a tight loop forever.
        log.exception("detect_clip: unexpected failure for clip %s", clip_id)
        with contextlib.suppress(Exception):
            _persist(clip_id, {"error": "exception", "error_detail": describe(exc)}, None)


def note_with_offsets(note: str, trim_offset_s: float | None,
                      note_offset_s: float | None) -> str:
    """The owner's note with a line telling the model how its times map onto the clip
    it analyses (the untouched source rendition, or the rebuilt one after a trim).
    `trim_offset_s` is a trim's snapped start: the note's times are pre-trim.
    `note_offset_s` is a live edited copy's head cut when the note was typed: its times
    are on the copy's clock. With both, the line states the net shift."""
    if not note:
        return note
    if note_offset_s:
        # Copy time → the analysed clip's time: + the copy's head cut, − a trim's
        # snapped start (both in source time).
        shift = note_offset_s - (trim_offset_s or 0.0)
        if abs(shift) < 0.05:
            return note
        now = (f"the clip now starts at the original's {trim_offset_s:.1f}s"
               if trim_offset_s else "you see the whole original")
        verb = "add" if shift > 0 else "subtract"
        return (f"{note} (Times in this note refer to an edited copy that started at the "
                f"original's {note_offset_s:.1f}s; {now}, so {verb} {abs(shift):.1f}s.)")
    if trim_offset_s is not None:
        return (f"{note} (Times in this note refer to the clip before it was trimmed; it "
                f"now starts at the original's {trim_offset_s:.1f}s, so subtract "
                f"{trim_offset_s:.1f}s.)")
    return note


def reanalyze_clip(
    clip_id: int,
    *,
    note: str,
    request_id: int,
    prior_error: str | None = None,
    trim_offset_s: float | None = None,
    note_offset_s: float | None = None,
    settings: Settings | None = None,
    diag: dict | None = None,
    progress: Callable[..., None] | None = None,
) -> str | None:
    """One owner-requested analysis (clip-reanalyze): None on success, else an error
    kind. Never raises.

    Fixed-rate sampling over the whole clip (`reanalyze_fps`, capped at
    `reanalyze_max_frames`), the owner's note in the prompt as a given, and
    `_REANALYZE_ADAPTER` on the system prompt; no rescore pass. The provider path is
    detect_clip's (DGX first, `_cloud_fallback` on an outage, `prior_error` feeding
    its `wait_first`). A failure persists NOTHING — the verdict, title, caption,
    poster, and retry schedule stay as they were — because an automatic retry would
    run a second analysis without the owner's note. On success the replaced verdict
    goes to `detection_history` and the new one is tagged `trigger: "reanalyze"`.

    `trim_offset_s` (a trim's snapped start) tells the model the note's times are
    pre-trim. `note_offset_s` (the edited copy's head cut when the note was typed,
    `intent.note_offset_s`) says they are on the copy's clock, which starts that much
    into the source the analysis reads; with both, the line states the net shift. `diag` receives `dgx_error` (the DGX kind, whether or not a cloud fallback then
    answered or failed) and `provider`, so the caller can feed the next attempt's
    `prior_error` and record who answered; on a failure it also receives the
    detail keys detect_clip's degrade record carries (`_failure_detail`).

    `progress(stage, **info)` is told each step as it starts: `transcribing` (only
    when ASR is configured), `sampling` (with `frames`, the count this clip
    samples), `analyzing_dgx` (as the model call starts), `analyzing_gemini` /
    `analyzing_openai` (only when the fallback really calls that provider), and
    `writing`. The caller owns the labels and must not raise.
    """
    settings = settings or get_settings()

    def _note_diag(**kw: object) -> None:
        if diag is not None:
            diag.update(kw)

    def _progress(stage: str, **info: object) -> None:
        if progress is not None:
            progress(stage, **info)

    try:
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            if clip is None:
                log.warning("reanalyze_clip: clip %s not found", clip_id)
                return "no_clip"
            # Source time: the untouched rendition, never an edited copy (auto-editor).
            rendition = analysis_rendition_path(clip, settings)
            copy_span = _copy_span(clip)
            thumbnail = Path(clip.thumbnail_path) if clip.thumbnail_path else None
            duration_s = clip.duration_s
            context = build_roster_context(clip, session)
            game = session.get(Game, clip.game_id) if clip.game_id else None
            game_name = game.name if game else None
            adapter = edit_adapter_on(settings, game_name)  # see detect_clip
            length_line = _clip_length_line(duration_s) if adapter else ""
            if length_line:
                context += f"\n{length_line}"
            hud_facts = facts_block(clip.hud_events_json)  # see detect_clip
            if hud_facts:
                context += f"\n\n{hud_facts}"
            hud_events = (clip.hud_events_json or {}).get("events")

        prompt, _bare_hash, prompt_source, prompt_fallback = load_prompt(
            settings, game_name, edit_adapter=adapter)
        steered_prompt = prompt + _REANALYZE_ADAPTER
        meta: dict = {
            "model": settings.dgx_model,
            "provider": "dgx",
            # The adapter changes the system prompt, so the hash covers it: a steered
            # run and an automatic one must not share a prompt_version.
            "prompt_version": _prompt_hash(steered_prompt),
            "prompt_source": prompt_source,
            "prompt_fallback": prompt_fallback,
        }
        if rendition is None or not rendition.is_file():
            log.warning("reanalyze_clip: clip %s has no rendition file", clip_id)
            return "no_rendition"
        from .rg_bringup import warmup  # see detect_clip
        warmup(settings)

        duration = duration_s or probe_duration(rendition) or 0.0
        n, capped = frames_for_rate(duration, settings.reanalyze_fps, settings.reanalyze_max_frames)
        analysis_note = note_with_offsets(note, trim_offset_s, note_offset_s)

        # Stage order is the work order: transcribe, then pull frames, then
        # "analyzing" only once the model call starts, so the label never claims
        # the model is running while ASR or ffmpeg is. No transcribing stage when
        # ASR is off, since transcribe() returns at once then.
        if settings.asr_configured:
            _progress("transcribing")
        asr_diag: dict = {}
        transcript = transcribe(rendition, settings, diag=asr_diag)
        with tempfile.TemporaryDirectory(prefix="kf-reanalyze-") as tmp:
            _progress("sampling", frames=n)
            sample_diag: dict = {}
            frames = sample_frames(rendition, n, Path(tmp), diag=sample_diag)
            if not frames:
                # sample_frames logged the ffmpeg cause; the request keeps it too.
                _note_diag(**_failure_detail(sample_diag.get("error_detail"), {}))
                return "no_frames"
            messages = build_messages(
                steered_prompt, context, frames, transcript, note=analysis_note or None
            )
            vlm_diag: dict = {}
            _progress("analyzing_dgx")
            t0 = time.monotonic()
            raw = call_vlm(messages, settings, diag=vlm_diag,
                           max_tokens=EDIT_MAX_TOKENS if adapter else None,
                           component="reanalyze", session_key=session_key("edit", request_id),
                           response_format=verdict_response_format(edit_adapter=adapter))
            latency_s = round(time.monotonic() - t0, 1)

        meta["had_transcript"] = transcript is not None
        meta["transcript"] = transcript
        meta.update(asr_diag)  # see detect_clip
        for k in ("finish_reason", "content_chars", "model", "model_resident", "lane"):
            if k in vlm_diag:
                meta[k] = vlm_diag[k]

        if raw is None:
            error = vlm_diag.get("error", "vlm_failed")
            _note_diag(dgx_error=error)
            raw, gerr = _cloud_fallback(
                clip_id, rendition, steered_prompt, meta,
                dgx_prompt=steered_prompt, messages=messages, transcript=transcript,
                error=error, prior_error=prior_error, settings=settings,
                context_suffix="\n\n".join(part for part in (length_line, hud_facts) if part),
                context_tail=_context_tail(length_line, hud_facts),
                note=analysis_note or None,
                error_detail=vlm_diag.get("error_detail"),
                on_cloud=lambda provider: _progress(f"analyzing_{provider}"),
            )
            if gerr == _CLIP_GONE:
                return "no_clip"
            if raw is None:
                if gerr is not None:
                    chain = meta.get("fallback_chain") or []
                    last_provider = chain[-1]["provider"] if chain else "gemini"
                    kind = f"{last_provider}:{gerr}"
                else:
                    kind = error
                _note_diag(**_failure_detail(vlm_diag.get("error_detail"), meta))
                log.info("reanalyze_clip: clip %s failed (%s) — nothing persisted", clip_id, kind)
                return kind

        verdict = validate_verdict(raw, hud_events=hud_events, duration_s=duration_s)
        _progress("writing")
        meta["rescore"] = {"triggered": False, "skipped": "reanalyze"}
        # The poster is cut beside the live one and swapped in only after the
        # verdict commits, so a failed persist leaves the old poster with the old
        # title (the "persists NOTHING" rule above).
        staged = thumbnail.with_name(thumbnail.name + ".reanalyze") if thumbnail else None
        _recut_poster(clip_id, verdict["best_frame_ts"], rendition, staged, duration_s, meta,
                      settings, copy_span)
        sampling = None
        if meta["provider"] in ("dgx", "openai"):
            sampling = {
                "fps": round(len(frames) / duration, 3) if duration else None,
                "frames": len(frames),
                "capped": capped,
            }
        detection_json = {
            **verdict, **meta,
            "trigger": "reanalyze",
            "steered": bool(note),
            "note": note,
            "request_id": request_id,
            "sampling": sampling,  # None on a Gemini verdict: it saw native video
            "trim_offset_s": trim_offset_s,
            "latency_s": latency_s,
            "raw": raw,
        }
        try:
            _persist(
                clip_id,
                detection_json,
                verdict["tags"],
                title=verdict["title"].strip() or None,
                caption=verdict["caption"].strip(),
                history_request_id=request_id,
            )
            if staged is not None and thumbnail is not None and staged.is_file():
                os.replace(staged, thumbnail)
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)
        _note_diag(provider=meta["provider"])
        log.info(
            "reanalyze_clip: clip %s rewritten by %s (request %s, %d frames) in %.1fs",
            clip_id, meta["provider"], request_id, len(frames), latency_s,
        )
        return None
    except Exception as exc:
        log.exception("reanalyze_clip: unexpected failure for clip %s", clip_id)
        _note_diag(error_detail=describe(exc))
        return "exception"
