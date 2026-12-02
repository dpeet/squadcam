"""Runtime configuration, loaded from the environment / a `.env` file.

Every path and tunable lives here (never hardcoded — per the manifest convention).
Prefix all vars with `SQUADCAM_`, e.g. `SQUADCAM_RESILIO_ROOT=/data/drop`.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from dotenv import dotenv_values
from pydantic import AliasChoices, BaseModel, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# Single env file at the REPO ROOT (env-unification, 2026-09-08): one `.env` for
# both native dev and the docker-compose deploy, instead of the old split where
# native read backend/.env and compose read the root .env. env_file=".env" alone
# resolves against the process cwd, so anchor to this source file's location
# instead — `uv run backend` (or pytest) then finds the same root .env from the
# repo root or from backend/. NOTE: this anchors WHICH FILE is read, not the
# relative `dev/...` VALUES inside it (those still resolve against cwd at runtime).
# Real process env vars still override the file — pydantic-settings' default source
# order (init > env > dotenv) is unchanged, so compose's `environment:` path pins
# still win in the container.
# parents: [0]=squadcam_backend [1]=src [2]=backend [3]=repo root.
_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"

_UNSET = object()


# Temporary startup guard until docs/todo/rename-to-squadcam.md 6.1 (target 2026-12-31) because unmigrated KF_ vars would silently leave services disabled.
def _check_no_kf_vars(env_file: Any) -> None:
    leftover: dict[str, list[str]] = {}
    for key in sorted(os.environ):
        if key.startswith("KF_"):
            leftover.setdefault(key, []).append("os.environ")

    if env_file is not None:
        paths = [env_file] if isinstance(env_file, (str, os.PathLike)) else list(env_file)
        for p in paths:
            file_path = Path(p)
            if file_path.is_file():
                for key in dotenv_values(file_path):
                    if key and key.startswith("KF_"):
                        leftover.setdefault(key, []).append(str(file_path))

    if leftover:
        lines = [
            "Found deprecated KF_* environment variables. Rename them to SQUADCAM_*:",
        ]
        for key in sorted(leftover):
            sources = ", ".join(leftover[key])
            lines.append(f"  {key} (from {sources})")
        raise SystemExit("\n".join(lines))


class RosterUser(BaseModel):
    """One clan member in `SQUADCAM_ROSTER`."""

    gamertag: str = Field(min_length=1)
    real_name: str = Field(min_length=1)
    tz: str = Field(min_length=1)
    resilio_folder: str = Field(min_length=1)
    login: str | None = None
    slack_user_id: str | None = None

    @field_validator("gamertag", "real_name", "tz", "resilio_folder")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class RosterGamertag(BaseModel):
    """One platform-scoped gamertag mapping in `SQUADCAM_ROSTER`."""

    owner: str = Field(min_length=1)
    platform: str = Field(min_length=1)
    tag: str = Field(min_length=1)

    @field_validator("owner", "platform", "tag")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class Roster(BaseModel):
    """Runtime player roster and per-game Slack channels loaded from `SQUADCAM_ROSTER`."""

    users: list[RosterUser]
    gamertags: list[RosterGamertag] = Field(default_factory=list)
    game_channels: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_roster(self) -> Roster:
        seen_gamertags: set[str] = set()
        exact_gamertags: set[str] = set()
        seen_logins: set[str] = set()

        for user in self.users:
            gt_key = user.gamertag.casefold()
            if gt_key in seen_gamertags:
                raise ValueError(f"duplicate user gamertag: {user.gamertag!r}")
            seen_gamertags.add(gt_key)
            exact_gamertags.add(user.gamertag)

            if user.login is not None:
                if not user.login.strip():
                    raise ValueError(f"blank login for user {user.gamertag!r}")
                if user.login.casefold().endswith("@example"):
                    raise ValueError(f"login {user.login!r} uses an example placeholder")
                login_key = user.login.casefold()
                if login_key in seen_logins:
                    raise ValueError(f"duplicate login: {user.login!r}")
                seen_logins.add(login_key)

            if user.slack_user_id is not None and user.slack_user_id.upper().startswith(
                ("UEXAMPLE", "CEXAMPLE")
            ):
                raise ValueError(
                    f"slack_user_id {user.slack_user_id!r} uses an example placeholder"
                )

        for gt in self.gamertags:
            if gt.owner not in exact_gamertags:
                raise ValueError(
                    f"gamertags[].owner {gt.owner!r} does not match any user gamertag"
                )

        for game_name, channel_id in self.game_channels.items():
            if channel_id.upper().startswith(("UEXAMPLE", "CEXAMPLE")):
                raise ValueError(
                    f"game_channels[{game_name!r}] channel id {channel_id!r} uses an example placeholder"
                )

        return self


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SQUADCAM_",
        env_file=_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Overriding __init__ directly inspects caller-passed _env_file before pydantic-settings source loading.
    def __init__(self, *args: Any, _env_file: Any = _UNSET, **values: Any) -> None:
        target_env_file = self.model_config.get("env_file") if _env_file is _UNSET else _env_file
        _check_no_kf_vars(target_env_file)
        if _env_file is not _UNSET:
            values["_env_file"] = _env_file
        super().__init__(*args, **values)

    # Where SQLite lives.
    db_path: Path = Field(default=Path("squadcam.db"))
    # Media store root — renditions/ and thumbnails/ are created under it.
    media_root: Path = Field(default=Path("media"))
    # Root of the Resilio drop area; each user's `resilio_folder` is a subdir of this.
    resilio_root: Path = Field(default=Path("drop"))
    # Seconds between ingest scans of the drop dirs.
    scan_interval: float = Field(default=10.0)
    # Seconds the worker sleeps when it finds no queued clips.
    worker_poll_interval: float = Field(default=2.0)
    # Output height for the web rendition (width follows aspect).
    rendition_height: int = Field(default=720)
    # Try a hardware encoder if one is usable — VideoToolbox on macOS, NVENC → QSV
    # on Linux/Windows — falling back to libx264 if none is.
    use_hardware_encoder: bool = Field(default=False)

    # Rendition audio mix (rendition-audio-merge-track). When a source has two
    # audio tracks (NVIDIA dual-track: a:0 = game+comms, a:1 = own mic), the
    # rendition's first/default track is amix(game + mic); this is the mic's amix
    # weight relative to game=1.0. Fallback weight, used when the mic is quiet
    # (room noise only) or the loudness measurement fails — otherwise the weight
    # is measured per clip (rendition-audio-loudness). Also the base the
    # `matched_partial` mode interpolates from (process.py, sparse-speech band).
    rendition_mic_weight: float = Field(default=0.15)
    # How far under the TARGET the mic's own speech lands, in LU — not under the
    # game bed, despite how it reads: the matched weight plus the normalization
    # gain put the mic's gated loudness at `rendition_target_lufs − this`. 0 is
    # therefore plain dialogue normalization (speech at the target), and is what
    # listening picked on 2026-09-02 across both capture PCs. The original 10 was
    # reasoned against the bed's INTEGRATED loudness, which is set by loud action
    # moments rather than the quiet passages people actually talk over — so it
    # measured "10 LU under the game" while sounding far more buried than that.
    rendition_mic_gap_lu: float = Field(default=0.0)
    # Normalize the mixed/default track to `rendition_target_lufs`. Explicit off
    # switch (weight matching + the limiter still apply when false) — a nullable
    # float would read an empty env value as a pydantic parse error instead.
    rendition_normalize: bool = Field(default=True)
    # Playback loudness target for the rendition's default track. −16 LUFS is the
    # usual web/stereo target and gives headroom for the mic boost; renditions
    # otherwise span ~17 LU across the feed.
    rendition_target_lufs: float = Field(default=-16.0)

    # SteamGridDB API key for game cover art (C6b, GET /api/games/{id}/cover).
    # Unset -> the cover endpoint 404s (frontend falls back to a generated tile);
    # never required for the app to run.
    steamgriddb_key: str | None = Field(default=None)

    # --- Co-op correlation (C8/R9) -------------------------------------------
    # Two different owners' FILENAME-sourced clips are the "same moment" when
    # their real-world time spans [capture_time_utc - duration_s, capture_time_utc]
    # actually OVERLAP (capture_time_utc is the save/END instant). This grace is
    # added to each side of the interval-overlap test (coop.py's _is_same_moment)
    # so second-resolution rounding of the two capture times doesn't split a pair
    # that truly abuts — for disjoint spans only the gap-facing side binds, so the
    # effective tolerance is one grace, not two. 2s ~= up to 1s of rounding on each
    # clip's capture second. ge=0/allow_inf_nan=False: a negative value would
    # reject shallow real overlaps and NaN/inf would raise on timedelta conversion.
    coop_overlap_tolerance_s: float = Field(default=2.0, ge=0, allow_inf_nan=False)
    # Reserved for a future session-level grouping view (e.g. "same squad
    # session" spanning several moments) — not read by any endpoint yet, C8
    # only implements moment-level grouping. Also provisional.
    coop_session_window_s: int = Field(default=1800)

    # --- Co-op synced player (coop-synced-player, Phase 4 audio auto-sync) ---
    # Precision gate on cross-correlation sharpness (peak / 99th-pct) — Phase 0
    # measured the true comms-bus match at 18.6 vs the best spurious peak at
    # 3.5 on the one real 240/241 pair; 8.0 sits well clear of both so future
    # pairs with more noise still clear a genuine match while spurious peaks
    # keep failing. Below gate -> compute_sync_offset returns None -> the
    # filename fallback serves instead (audio_offset.py, degrade not raise).
    # NOT read: audio_offset.py reads SQUADCAM_COOP_OFFSET_MIN_XCORR from os.environ
    # with its own DEFAULT_MIN_XCORR, bypassing this Settings field.
    coop_offset_min_xcorr: float = Field(default=8.0)
    # Max |lag| in seconds the cross-correlation search window covers. NVIDIA
    # Instant Replay's default max save window is ~45s, so ±46s comfortably
    # bounds a same-moment pair's true offset without hardcoding to either
    # observed clip's own duration_s.
    # NOT read: audio_offset.py reads SQUADCAM_COOP_OFFSET_MAX_LAG_S from os.environ
    # with its own DEFAULT_MAX_LAG_S, bypassing this Settings field.
    coop_offset_max_lag_s: float = Field(default=46.0)

    # Proxy-trusted identity header Caddy injects (caddy-tailscale sets
    # X-Webauth-User = the tailnet login). Trusted ONLY because docker-compose
    # publishes the port on host loopback so Caddy is the sole ingress (see auth.py)
    # — never trust it on a direct connection.
    auth_header: str = Field(default="X-Webauth-User")
    # Login used when the header is absent — LOCAL DEV ONLY. Leave unset in prod so a
    # header-less (non-tailnet) request gets 401 instead of a silent identity.
    dev_user: str | None = Field(default=None)

    # --- Player roster & per-game Slack channels (seed.py) -------------------
    # Loaded from SQUADCAM_ROSTER (JSON) so real people, logins, Slack ids and
    # channel ids stay out of tracked code. Unset (None) seeds only the bundled
    # games and logs a WARNING. Validated at Settings load before seed() writes
    # anything, because seed() matches users by gamertag and inserts what it
    # doesn't find, users.login is unique NOCASE, and existing rows are never
    # reconciled — a bad or example roster would insert bogus rows into the DB.
    # Each user's real `resilio_folder` must match the folder name already stored
    # inside existing clips' `original_path`s.
    roster: Roster | None = Field(default=None)

    # --- Slack export (R6/D6/D10, DM-first ladder) ---------------------------
    # All three must be set for the module to be live; any absent → INERT (the
    # listener never starts and dm_owner no-ops), so the app runs without Slack.
    # Socket Mode (not a public webhook) because the app is tailnet-only.
    slack_bot_token: str | None = Field(default=None)  # xoxb-… scopes: docs/reference/slack-app-manifest.yaml
    slack_app_token: str | None = Field(default=None)  # xapp-… scope connections:write
    slack_channel: str | None = Field(default=None)  # C… or #name; Post's fallback for a game with no channel
    # The shared-channel send button's channel (docs/complete/shared-channel-send-button-2026-10.md): unset -> no
    # button, and the web route answers 503. A channel id (C…), not a #name, because _resolve_channel_id
    # passes an id straight through while a name needs a conversations_list lookup a
    # rename can break.
    slack_bros_channel: str | None = Field(default=None)
    # Display name for the shared channel (e.g. a channel name with `#`). Non-None
    # default so every message naming the channel reads sensibly even when unconfigured.
    slack_bros_label: str = Field(default="the shared channel")
    # Slack member id (U…) that ops alerts DM — the DGX model-swap notice
    # (notify_dgx_swap) and the failing/recovered DMs (notify_health). Unset -> those
    # alerts fall back to slack_channel. The Home tab also names this person to an
    # unlinked viewer. This is the admin/owner, distinct from a clip's per-owner DM (that uses User.slack_user_id).
    slack_owner_user_id: str | None = Field(default=None)
    # Auto-DM the owner when a clip is published. Default OFF so dev/tests never
    # DM; when on, each newly published clip DMs its owner the verdict card (not gated
    # by detection confidence). dm_owner can also be triggered manually.
    slack_dm_on_ready: bool = Field(default=False)
    # Base URL Caddy serves the app at, used to build the clip link in the Slack
    # card (e.g. https://squadcam.tailnet.ts.net). No trailing slash.
    base_url: str = Field(default="http://localhost:8000")
    # Extra hostnames whose clip links (`link_shared`) also unfurl (e.g. a domain
    # used before a rename). Env: SQUADCAM_SLACK_LEGACY_LINK_HOSTS as a
    # comma-separated string or JSON list; empty by default.
    slack_legacy_link_hosts: Annotated[list[str], NoDecode] = Field(default_factory=list)
    # Seconds to wait after uploading the DM video before posting the info card,
    # so Slack's (laggy) video-share message lands ABOVE the card rather than
    # below it. Best-effort ordering — bump if a big clip's share still sinks
    # below the card. 0 disables the wait (used in tests).
    slack_upload_settle_s: float = Field(default=3.0)

    # --- Signed public embed (public_embed.py, slack-work-objects Phase 2) ----
    # The repo's only internet-reachable routes (`/s/embed/...`, `/s/poster/...`,
    # Caddy's public `/s/*`). ON only when enabled AND the secret is >= 32 chars
    # (public_embed.feature_on), because a short secret is guessable offline from
    # any one leaked link. Rotating the secret revokes every outstanding link.
    public_embed_enabled: bool = Field(default=False)
    public_embed_secret: str = Field(default="")
    # Lifetime of one signed link, in seconds; the bot mints a fresh one per click.
    public_embed_ttl_s: int = Field(default=3600)
    # Lifetime of a poster-only link (`/s/poster/{id}`, the Home tab's card heroes),
    # in seconds. A day, because the Home tab re-mints it on every open and it opens
    # only a still frame, never the page or the video.
    public_embed_poster_ttl_s: int = Field(default=86400)

    # --- Detection (R5/D10, VLM highlight scoring) ---------------------------
    # DGX OpenAI-compatible endpoint, no /v1. Live: router-next on :8444
    # (https://…ts.net:8444) — tailnet identity, no API key; its `squadcam/`
    # User-Agent rule classes every call unattended — paired with the auto-vision
    # alias below; it places the call on serving vision capacity (DGX, RG or a shared cluster)
    # and answers 503/429/502 when it has none for us (handled as a degrade). The
    # tailnet root (:443) no longer serves /v1, so there is no the model server-direct
    # endpoint left for the dgx_model fallback knobs below. Detection is
    # INERT unless detect_enabled AND dgx_base_url are both set — the worker seam
    # no-ops, so the app runs fine without detection configured.
    dgx_base_url: str | None = Field(default=None)  # e.g. https://…ts.net:8444 (no /v1)
    # Model id to POST. `auto-vision` = the router's capability alias (the router
    # places it); detect._select_model short-circuits on any `auto-*` id, so the
    # two knobs below only matter with a REAL model id against the model server directly
    # (there it is the swap-in FALLBACK when no allowlisted vision model is resident).
    dgx_model: str = Field(default="auto-vision")
    # the model server-direct only (ignored for an auto-* alias): prefer an already-loaded,
    # allowlisted, vision-capable model over dgx_model so we don't force a cold-load
    # (~221s for 27b-vl, ~9min for flash-next — the "vision timeout" incident).
    # Kill-switch: set false to always POST dgx_model regardless of what's resident.
    dgx_prefer_loaded_vision: bool = Field(default=True)
    # the model server-direct only: trusted vision model ids allowed for auto-use when
    # resident. Comma-separated STRING, not list[str] — pydantic-settings parses a
    # list field from env as JSON, which mangles a plain comma list;
    # dgx_vision_model_set splits it.
    dgx_vision_models: str = Field(default="qwen3.8-27b-vl,qwen38-flash-next-nvfp4-mtp")
    # Generous on purpose: the router's GH200 lane averages 13.2 s (max 18.0 s) per
    # pass 1 at 1 fps, but 27b-vl inference on 8 frames ran 75-281s (46 frames is
    # untimed). On top of inference, router-next queues instead of refusing: a call
    # waiting on an RG startup may be held for the instance's expected ready time
    # (600 s) plus the bulk wait bound (300 s) before admission (router-next DESIGN.md
    # "Wait bounds"). 1200 s covers that plus inference, because a socket timeout
    # before the router's own 429 reads as dgx_unreachable and skips the +5 min wait
    # before Gemini.
    dgx_timeout_s: float = Field(default=1200.0)
    # Run detection on every ready clip. Default OFF (like slack_dm_on_ready): dev
    # and tests must never hammer the DGX; enabled in the live .env for shadow data.
    detect_enabled: bool = Field(default=False)
    # Pass 1 samples the whole clip at this fixed rate (a 45 s clip -> 46 frames, ~44k
    # prompt tokens at ~900 per frame, measured 2026-10-14), because the owner chose
    # 1 fps over 8 evenly spaced frames (Devon, 2026-10-14) and the detection-tuning
    # bench found 1 fps the knee: 0.5 fps lost facts, 2 fps was no better at ~2x the cost.
    detect_fps: float = Field(default=1.0, gt=0)
    # Pass-1 frame cap: a clip that needs more frames than this at detect_fps samples
    # below the rate and records `sampling.capped`, because the smallest vision lane is
    # the RG lane at 128,000 tokens (rg_bringup_min_ctx; the resident
    # qwen38-flash-next-nvfp4-mtp reports 131,072) and frames cost ~956 tokens each on
    # the RG lane (44k for 46 frames, bench-results/auto-editor-boundaries-2026-10-13)
    # and ~1,180 on qwen38-flash-next-vllm: at 128,000, 80 frames (<= ~94k) + the
    # 10,240-token completion reserve + ~5-7k of prompt text leaves ~17k of margin,
    # where 90 would leave ~5k and 120 overruns into a router 400 `request_too_large`
    # (`dgx_http_error`, which neither retries nor falls back).
    detect_max_frames: int = Field(default=80, ge=1)
    # max_tokens the VLM may generate per verdict — bounds reasoning tokens AND the
    # JSON body together. Bumped 2048->4096 after a live re-score truncated a verbose
    # clip mid-`reason` (qwen `reasoning_effort: low` + R2's `segments` body overran
    # 2048 -> Unterminated JSON -> degrade, which STICKS since reconcile/backfill skip
    # attempted clips). Tokens are ~free on the local DGX; the cost of headroom is only
    # latency, so err high. call_vlm records finish_reason/content_chars so the actual
    # truncation rate is measurable in detection_json (see the 14-day pressure test).
    detect_max_tokens: int = Field(default=4096)
    # After the DGX reachability probe fails all retries, skip further DGX probes
    # for this many seconds — during which clips route STRAIGHT to the Gemini
    # fallback (when configured) instead of re-probing. Process-local; resets on
    # restart. Not "degrade latency" — it gates the DGX re-probe cadence during an
    # outage, so setting it low makes every clip pay the probe-retry loop again.
    detect_cooldown_s: float = Field(default=120.0)
    # DGX reachability is retried (cheap GET /v1/models probe, not the expensive
    # POST) this many times with exponential backoff before giving up and arming the
    # cooldown / falling back — rides out a brief DGX restart without a 30-min stall.
    dgx_retry_attempts: int = Field(default=3)
    # Timeout for the reachability probe (seconds). Short — a live DGX answers
    # /v1/models in well under 1s; this is not the cold-model-swap budget (that's
    # dgx_timeout_s, applied to the one real POST once the probe passes).
    dgx_probe_timeout_s: float = Field(default=5.0)
    # --- Failure alerts (health.py): DM the owner when real DGX or ASR calls start or
    # stop failing. Consecutive agreeing calls before a state change DMs; 1 because
    # call_vlm already retries before it reports a failure (see health.py).
    health_confirm_calls: int = Field(default=1, ge=1)
    # --- Bring-up (rg_bringup.py): ask the router to start vision capacity ----
    # Default OFF (like detect_enabled) so dev never places a real hold. Also inert
    # unless dgx_configured and dgx_model is a router alias (see rg_bringup).
    rg_bringup_enabled: bool = Field(default=False)
    # Smallest context an RG node must offer; a reanalysis at the 80-frame cap needs
    # ~110-112k tokens with its completion reserve (see detect_max_frames).
    rg_bringup_min_ctx: int = Field(default=128000)
    # Hold length requested (router max 24h); each throttled warm-up asks again, so
    # a session of clips keeps capacity up.
    rg_bringup_duration: str = Field(default="2h")
    # HTTP timeout for one warm-up POST or one poll GET; a timeout means "outcome
    # unknown", because the router may have started capacity anyway.
    rg_bringup_timeout_s: float = Field(default=75.0)
    # How long a bring-up waits for `serving`: bulk's wait_seconds (the router answers
    # 504 past it; bulk's HTTP timeout is this + 120) and the polling budget after a
    # 202 `starting`. Covers a 6-12 min model boot with margin.
    rg_bulk_wait_s: int = Field(default=1200)
    # --- Multi-pass rescoring (detection-tuning item 2, promote-only) ---------
    # When pass 1 scores a clip UNDER this confidence (and didn't auto-post), run a
    # denser second pass clustered on the real beat (end-of-clip + audio-RMS peaks)
    # and adopt it ONLY if it clears the bar (precision-first D2 — never downgrades).
    # Default 0 = pass 2 off, code kept (no separate enable flag — cutoff IS the
    # switch), because pass 1 now sees about one frame per second, so the 12-frame
    # promote-only pass 2 is the sparser look; its whole history (4 triggered, 3
    # promoted, 1 posted: clip 284) is from the 8-frame era (auto-editor D14). Revisit when the
    # owner posts clips scored under 0.5 anyway: set 0.5 (~26% of the old corpus
    # retriggered) and rerun at 2 fps with those examples.
    detect_rescore_threshold: float = Field(default=0.0)
    # Frames the dense second pass samples, clustered on the beat (audio peaks + the
    # clip's end) rather than spread like pass 1's detect_fps; ~12 ≈ 13k prompt tokens.
    detect_rescore_frames: int = Field(default=12)
    # The tunable system prompt. Unset -> the bundled per-game prompts/<game-slug>.md
    # if one exists, else prompts/detect.md (detect.load_prompt). The path
    # actually used + a fallback flag are recorded in detection_json (C5).
    detect_prompt_path: Path | None = Field(default=None)

    # --- Owner-steered reanalysis (clip-reanalyze) ----------------------------
    # A reanalysis samples the whole clip at this fixed rate; the owner's note and
    # the m:ss frame labels tell the model which frames matter, so there is no
    # focused burst and no rescore pass. 2 fps gives a one-second animation two
    # frames; 1.0 is acceptable if DGX time ever matters (review is async).
    reanalyze_fps: float = Field(default=2.0, gt=0)
    # Frame cap per reanalysis, the same arithmetic as detect_max_frames: on the RG
    # lane's 128,000 tokens (the smallest; the resident model reports 131,072), 80
    # frames x ~1,180 tokens + 10,240 completion + ~5-7k prompt leaves ~17k of margin,
    # so a clip over
    # 40 s samples below 2 fps (the 45.5 s corpus maximum gets ~1.8 fps). vLLM's
    # per-prompt image limit is its default 999 (DGX read-only check 2026-09-26), so
    # context, not images, binds. The cap is recorded as `sampling.capped`.
    reanalyze_max_frames: int = Field(default=80, ge=1)
    # POST bound for the text-only trim-intent parse, because it would otherwise
    # inherit dgx_timeout_s (1200 s) and a trim request could hold the single worker
    # for two 20-minute bounds.
    edit_intent_timeout_s: float = Field(default=60.0, gt=0)

    # --- HUD event timeline (hud-event-timeline) -----------------------------
    # Reads the game's own HUD (kill feed, labels, killer card, deploy/black screens)
    # into clips.hud_events_json before detection, whose prompt gets it as facts.
    # INERT unless hud_enabled AND the clip's game has a hud.games registry entry.
    hud_enabled: bool = Field(default=False)
    # Sampling rate: 2 fps finds 39/43 hand-checked events at a median 0.20 s error;
    # 4 fps finds 41/43 at 0.05 s but doubles the cost, which is almost all OCR.
    hud_fps: float = Field(default=2.0, gt=0)
    # OCR worker threads, each reading whole frames with its own engine, and ONNX
    # Runtime intra-op threads per worker (uncapped it takes every core and starves
    # the single worker): 3 x 2 with spin-wait off read 314 in 47.4 s against 70.4 s
    # for 1 x 4, every frame's text identical (the server, 2026-10-16). 1 worker reads on
    # the stage's own thread.
    hud_ocr_workers: int = Field(default=3, ge=1)
    hud_ocr_threads: int = Field(default=2, ge=1)
    # Decode the source capture on the iGPU (QSV) when ffmpeg can open it; a QSV
    # failure reads the source again on the CPU (hud_events_json.input.decode).
    hud_hw_decode: bool = Field(default=True)
    # Wall budget for one clip's HUD stage (reads + icon calls); past it the stage
    # records error "hud_timeout" and keeps the events read so far.
    hud_timeout_s: float = Field(default=240.0, gt=0)
    # At most this many DGX icon-class calls per clip (~11 s each); later owner kill
    # lines keep icon_class null.
    hud_icon_calls: int = Field(default=8, ge=0)

    # --- Auto editor (auto-editor) ---------------------------------------------
    # Cut obvious junk (a previous life, deploy dead time, a trailing death) off each
    # new READY clip's head and tail into an edited copy under media_root/edited/,
    # anchored on the HUD timeline. INERT unless on and the game has a HUD registry entry.
    auto_edit_enabled: bool = Field(default=False)
    # Ask detection's verdict call for a story cut (keep_start/keep_end, story,
    # story_type, edit_confidence) via prompts/edit-adapter.md, for HUD-registry games
    # only; the proposal is offered on the card, never applied automatically. Needs
    # auto_edit_enabled too, because the disabled stage offers nothing. On by default
    # although the bench gate (auto-editor 2.0) did not clear it, because the owner
    # judged it riskless (Devon, 2026-10-14, D8): a human approves every proposal and
    # the source capture and rendition are kept either way.
    auto_edit_proposals: bool = Field(default=True)

    # --- ASR transcript context (R5/D10, 3.3) --------------------------------
    # Parakeet ASR on the DGX feeds the detector what players said as WEAK
    # context (build_messages appends it; never a standalone trigger). INERT
    # unless asr_enabled AND asr_base_url are both set; degrades (never blocks
    # detection) when the service is unreachable.
    asr_enabled: bool = Field(default=False)
    # parakeet-asr base URL, no path — the backend POSTs {base}/transcribe_upload.
    # The service (nvidia/parakeet-tdt-0.6b-v3) stands on the DGX bound to
    # localhost; expose it to the tailnet before setting this.
    asr_base_url: str | None = Field(default=None)
    # Upload+transcribe request timeout. A short clip transcribes in a few
    # seconds; generous vs a cold model load.
    asr_timeout_s: float = Field(default=120.0)

    # --- Gemini fallback (dgx-fallback, cloud backup when the DGX can't score) --
    # When the DGX is UNREACHABLE (after probe retries, or during its cooldown), or
    # the router has no vision model resident on a clip's SECOND attempt (detect._cloud_fallback
    # `wait_first`), detection falls back to the Gemini API so a clip still gets a
    # verdict instead of degrading to no text. INERT unless gemini_api_key is set;
    # fires AUTO when it is. NOTE: this EGRESSES the clip video+audio + a first-name
    # roster to Google (D10 amendment, DECISIONS.md) — a conscious departure from
    # local-first, during outages and no-vision windows. Free-tier keys may train.
    gemini_api_key: str | None = Field(default=None)
    # Optional PAID-tier key (a different Google project), tried only after the free
    # key above hits a 429 RESOURCE_EXHAUSTED quota error or a 503/504 on every model; unset/empty = free key only,
    # the chain exactly as without it. Free first because Devon wants the free route
    # and pays only when the free route can't answer (2026-09-26, 503s added 2026-10-31); the free tier's
    # may-train data terms are accepted by Devon. Walk order: detect._gemini_chain.
    gemini_api_key_paid: str | None = Field(default=None)
    # Gemini model chain for the fallback (clip-reanalyze D6), tried in order: a 503
    # UNAVAILABLE / "high demand" or 504 DEADLINE_EXCEEDED reply retries the identical request on the next
    # model (past the last free model, to the paid key), and a free-key 429 quota error
    # walks on toward the paid key when one is set (detect._gemini_chain); any other
    # error ends the walk. The default is 3.8-flash alone, because 3.7-flash is
    # deprecated (Devon, 2026-10-31); a free 503 then goes to paid 3.8-flash. STATIC
    # not AGENTIC video scoring (agentic is ~2.5x cost, no gain on <45s clips).
    # Env: SQUADCAM_GEMINI_MODELS as a JSON list.
    gemini_models: list[str] = Field(default=["gemini-3.8-flash"], min_length=1)
    # SQUADCAM_GEMINI_MODEL replaces only the chain's FIRST entry, rather than being
    # migrated to a list-shaped var, because promoting a new primary is the only
    # thing an operator ever needs from that knob. Applied by _apply_gemini_model.
    gemini_model_override: str | None = Field(
        default=None, validation_alias=AliasChoices("SQUADCAM_GEMINI_MODEL", "gemini_model_override")
    )
    # Per-HTTP-request timeout for the Gemini client (upload / poll / generate each).
    gemini_timeout_s: float = Field(default=300.0)
    # One monotonic budget for a whole Gemini call: the upload's ACTIVE-poll plus
    # every step of the key x model walk (detect._gemini_chain), video and text
    # (call_gemini_text) alike. Each individual request is still separately capped
    # by gemini_timeout_s, so worst case ≈ deadline + one gemini_timeout_s — enough
    # that a stuck upload can't hold the single worker for
    # several × gemini_timeout_s.
    gemini_total_deadline_s: float = Field(default=600.0)

    # --- OpenAI fallback (docs/complete/openai-cloud-fallback-2026-11.md, paid last cloud hop) ---------
    # Paid OpenAI API key tried only after Gemini fails or when Gemini isn't
    # configured, because a Gemini outage (2026-11-22: 503 on both free and paid
    # keys) otherwise drops every verdict, reanalysis, and trim parse. INERT
    # unless set; egresses sampled frames, transcript or audio, a first-name
    # roster, HUD facts, and owner notes to OpenAI (D10 amendment).
    openai_api_key_paid: str | None = Field(default=None)
    # Chat Completions model for detection, reanalysis, and trim-intent parsing;
    # gpt-6-luna takes text and images and defaults to medium reasoning, so
    # openai_client.chat pins reasoning_effort="low".
    openai_model: str = Field(default="gpt-6-luna")
    # Audio transcription model used only on the OpenAI hop when Parakeet ASR
    # failed. whisper-1, because gpt-transcribe returned empty text on game audio
    # (in-game voice-over over the game bed) while transcribing clean speech fine,
    # and whisper-1 heard every line (clip 369, 2026-11-22). whisper-1 shuts down
    # 2027-02-26: docs/todo/openai-asr-retest.md re-tests gpt-transcribe before then.
    openai_asr_model: str = Field(default="whisper-1")
    # Per-request timeout (seconds) for one OpenAI chat or transcription POST;
    # kept far below the DGX's 1200 s queue-wait budget because a hung cloud
    # call would otherwise stall the single worker.
    openai_timeout_s: float = Field(default=120.0)
    # max_completion_tokens budget for gpt-6-luna chat answers; set high because
    # reasoning tokens share this budget with the JSON output and truncating
    # mid-JSON wastes the paid call.
    openai_max_completion_tokens: int = Field(default=16000)
    # Keep the OpenAI hop off the trim-intent parse until the live gate
    # (docs/complete/openai-cloud-fallback-2026-11.md 3.2) passes, because a parsed trim cuts
    # the owner's source with no confirm step (D1) and the intent prompt was tuned
    # on the DGX model.
    openai_intent_enabled: bool = Field(default=False)

    @field_validator("slack_bros_label", mode="before")
    @classmethod
    def _default_slack_bros_label(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return "the shared channel"
        return value.strip() if isinstance(value, str) else value

    @field_validator("slack_legacy_link_hosts", mode="before")
    @classmethod
    def _parse_slack_legacy_link_hosts(cls, value: Any) -> Any:
        if value is None:
            return []
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                parsed = json.loads(stripped)
                if not isinstance(parsed, list):
                    raise ValueError("must be a JSON list of hostnames or a comma-separated string")
                return [
                    h.strip() if isinstance(h, str) else h
                    for h in parsed
                    if not isinstance(h, str) or h.strip()
                ]
            return [h.strip() for h in stripped.split(",") if h.strip()]
        if isinstance(value, list):
            return [
                h.strip() if isinstance(h, str) else h
                for h in value
                if not isinstance(h, str) or h.strip()
            ]
        return value

    @model_validator(mode="after")
    def _apply_gemini_model(self) -> Settings:
        if self.gemini_model_override:
            chain = [self.gemini_model_override, *self.gemini_models[1:]]
            # dedupe: naming the second entry must not retry the same model twice
            self.gemini_models = list(dict.fromkeys(chain))
        return self

    @property
    def slack_configured(self) -> bool:
        return bool(self.slack_bot_token and self.slack_app_token and self.slack_channel)

    @property
    def dgx_configured(self) -> bool:
        return bool(self.detect_enabled and self.dgx_base_url)

    @property
    def dgx_vision_model_set(self) -> set[str]:
        return {m.strip() for m in self.dgx_vision_models.split(",") if m.strip()}

    @property
    def asr_configured(self) -> bool:
        return bool(self.asr_enabled and self.asr_base_url)

    @property
    def gemini_configured(self) -> bool:
        return bool(self.gemini_api_key)

    @property
    def openai_configured(self) -> bool:
        return bool(self.openai_api_key_paid)

    @property
    def renditions_dir(self) -> Path:
        return self.media_root / "renditions"

    @property
    def thumbnails_dir(self) -> Path:
        return self.media_root / "thumbnails"

    @property
    def trim_originals_dir(self) -> Path:
        # The pre-trim source kept as a hardlink (clip-reanalyze D1's recovery
        # copy): under the media root, so Resilio never sees it, and on the drop's
        # filesystem, so the link copies no bytes.
        return self.media_root / "trim_originals"

    @property
    def edited_dir(self) -> Path:
        # The auto editor's copies; the untouched rendition stays in renditions/.
        return self.media_root / "edited"

    def ensure_dirs(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.renditions_dir.mkdir(parents=True, exist_ok=True)
        self.thumbnails_dir.mkdir(parents=True, exist_ok=True)
        self.trim_originals_dir.mkdir(parents=True, exist_ok=True)
        self.edited_dir.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    return Settings()
