# Squadcam — Architecture

_The technical HOW. Derived from [PRD.md](PRD.md) (R1–R12) and [DECISIONS.md](DECISIONS.md) (D1–D10). Homelab scale — smallest thing that works (AGENTS.md), scale a piece only when it hurts._

## Stack (ratified 2026-08-21)

- **Backend:** FastAPI (Python 3.14, uv) — REST API + serves the built frontend.
- **DB:** SQLite (single file, zero-ops). Revisit Postgres only if concurrent-writer or size pain shows.
- **Worker:** an **in-process async task** in the FastAPI app that walks each clip through the pipeline as **DB status transitions** — no Redis/Celery. Ingest is a **periodic scan** of the Resilio drop dirs.
- **Media:** ffmpeg via the reused scripts (D7) — `reencode_video.py`, `jxr_to_sdr.py`, **adapted to emit an H.264 web rendition** (see Process).
- **Detection (R5/D10):** HTTP client to the DGX router (router-next on `:8444`, OpenAI-compatible `/v1/chat/completions`, model alias `auto-vision` = placed on serving DGX, RG or a shared cluster vision capacity, warmed up by `POST /v1/bringup`) plus Parakeet ASR — **v1 live**, flag-gated (`SQUADCAM_DETECT_ENABLED` / `SQUADCAM_ASR_ENABLED`).
- **Auth:** trust the Caddy reverse-proxy identity header (tailnet-default, R11). Confirmed contract: Caddy's `caddy-tailscale` plugin (not tsidp OIDC) injects `X-Webauth-User` = the tailnet login (`{tailscale_user}`, e.g. `dpeet@github`); the app resolves it via the `current_user` dependency (`auth.py`), matched case-insensitively against `User.login`. Safe only because docker-compose publishes the port on host loopback so Caddy is the sole ingress. Public routes (feed, share links) omit the dependency to bypass.
- **Frontend:** Vite + React + shadcn/SCSS, themed from `DESIGN.md` tokens.

## Component map

```
Resilio drop dirs (per user)
   │  periodic scan (ingest)
   ▼
┌─────────────────────────────────────────────┐
│  FastAPI app (on the server)                        │
│                                               │
│  ingest ─▶ [clips table: status] ◀─ worker    │
│                    │                           │
│   worker: process▶hud▶detect▶edit▶export      │   hud/detect/edit/export = flag-gated
│                    │                           │
│  SQLite  ◀─────────┘        media store (disk) │
│     ▲                              ▲           │
│     └──── REST API ────────────────┘           │
└───────────────┬───────────────────────────────┘
                │  (Caddy: HTTPS, tailnet URL, identity header — outside repo)
      React frontend (feed, playback)
Externals: DGX the model server + Parakeet ASR · Slack API (Discord later)
```

Stages are independent (D4): each is a module with a clear input/output contract; the worker sequences them by status, so `export` (Slack→Discord) swaps without touching `ingest`/`process`/`detect`.

## Data model (SQLite)

- **users** — `id, gamertag, real_name, tz (IANA), resilio_folder, slack_user_id?` — seeded from `SQUADCAM_ROSTER` for attribution (D5) + roster (D10).
- **games** — `id, name, aliases[], filename_patterns?` — maps a clip's game-name token to a canonical game.
- **clips** — `id, owner_user_id→users, game_id→games, original_filename, source_tool, capture_time_utc, duration_s, status, original_path, web_rendition_path?, thumbnail_path?, caption?, detection_json?, hud_events_json? (the HUD event timeline: `{version, game, fps, reader_s, stats, events[], error?}`), edit_json? (the auto editor's cut, proposal and decision with who made it, the junk cut an applied story cut replaced, or a `{version, skipped}` tombstone; boundaries in source time), published_at? (set once the analysis stages ran; NULL on a READY clip = still being analyzed and shown to nobody), created_at`.
- **coop_groups** — same-moment correlation is derived in memory (`coop.py`, true interval overlap of clip spans ± a small tolerance); the `coop_groups` table (`models.CoopGroup`) caches the group's Slack title and caption.
- **share_links** _(R12, unbuilt)_ — `token (random), clip_id, expires_at?, created_at`.
- **exports** _(P1 export)_ — `id, clip_id, target` (`'slack'` for the game channel, `'slack:bros'` for the shared channel (`SQUADCAM_SLACK_BROS_LABEL`)), `channel?, dm_message_ts?, posted_at?, status`, plus the upload columns in `models.Export`.

**Clip status machine:** `queued → processing → ready` then HUD read (flag-gated), detect (flag-gated, never blocks), auto edit (flag-gated), then Slack DM (flag-gated). Export rows record DM/channel post. Skeleton historically stopped at `ready`; live system does not.

## Pipeline stages (contracts)

- **Ingest (R1–R3).** Scan each user's Resilio drop dir → for each new file: attribute to that user (→ tz), classify tool + game by filename/path, **parse capture-time → UTC** (parse-order filename → container `creation_time` → mtime; per-user `zoneinfo`; DST-fold rule — D5), insert `clips` row `status=queued`. Idempotent (dedupe on `owner+original_filename`, since Resilio rewrites mtime).
- **Process (R4/D7).** `queued→processing`: HDR→SDR tonemap + transcode to a **720p H.264 progressive MP4, faststart** web rendition (browser-universal — the existing script emits HEVC, so **add an H.264 target to `reencode_video.py`**), extract a thumbnail (one ffmpeg frame), fill `duration_s`. `→ready`. Load the `ffmpeg-recipes` skill before touching the encode.
- **HUD (`hud/`) — flag-gated (`SQUADCAM_HUD_ENABLED`), default off.** Before detect, for a registry game only: read the clip's HUD (templates, luma, local OCR) into `hud_events_json`, a timestamped event log in rendition time. Never fails the clip; an empty or errored record is stored, not raised.
- **Detect (R5/D10) — live, flag-gated.** On READY: sample frames at `SQUADCAM_DETECT_FPS` (1 fps, capped at `SQUADCAM_DETECT_MAX_FRAMES`, 80) + owner/roster + optional transcript → one VLM call → `{auto_post, confidence, category, reason, caption, tags}` into `detection_json`; the HUD events, when present, enter the prompt as a `HUD events` facts block, and with the auto editor's proposals on the verdict also carries `detection_json.edit_proposal` (a story cut). Degrades gracefully (DGX down → stays `ready`, never fails the clip). Auto-post field is shadow data only.
- **Auto edit (D12) — flag-gated, default off.** After detection: cut a registry game's obvious junk (previous life, deploy dead time, trailing death) from the HUD timeline into an edited copy at `edited/{id}.mp4`, repoint `web_rendition_path` at it, and attach the verdict's story cut as a pending proposal; analysis keeps reading `renditions/{id}.mp4` (`auto_edit.analysis_rendition_path`). It cuts only an unpublished clip (D4).
- **Publish (D1).** After the stages above (a clip whose first detection degraded waits for its +5 min retry): set `published_at`, then hand off to Export. Nothing before this point is visible on the web or in Slack; `worker._finish_unpublished` completes a clip a restart left unpublished.
- **Export (R6/D10) — live, flag-gated.** Slack module: DM the owner the clip, then a card (AI title/caption + judgment, moment timeline, co-op angles) with a "post to channel" button (DM-first ladder); channel posts put the video up bare with a card under it; pasted clip links unfurl as Work Objects and a Home tab lists each player's clips; UI Post button always available. Auto-post to channel is not wired.

## Storage & config

- **Media store** on the server: `originals/` (or read in place from Resilio), `renditions/` (720p H.264, never overwritten by the auto editor), `edited/` (the auto editor's copies), `thumbnails/`. Served by FastAPI (static/range) in the skeleton; Caddy/R2 later per D9.
- **Config via `.env`** (never hardcode — D-convention): `SQUADCAM_DATA_ROOT` (the three compose identity paths derive from it), `SQUADCAM_RENDER_GID`, `SQUADCAM_ROSTER`, `SQUADCAM_DB_PATH`, `SQUADCAM_MEDIA_ROOT`, `SQUADCAM_RESILIO_ROOT`, `SQUADCAM_SCAN_INTERVAL`, `SQUADCAM_DGX_BASE_URL`, `SQUADCAM_DETECT_ENABLED`, `SQUADCAM_ASR_BASE_URL`, `SQUADCAM_ASR_ENABLED`, Slack tokens. A **single repo-root `.env`** serves both native dev and compose (env-unification, 2026-09-08); config.py anchors to it regardless of cwd, and compose pins the three identity paths from `SQUADCAM_DATA_ROOT` in its `environment:` block so they resolve to the container layout.

## Walking skeleton — first build slice (S1–S5)

_Historical first slice, shipped._ Original scope: **drop a clip in a Resilio folder → it appears, playable, in a bare feed.** Live system (2026-08-24) exceeds this: detection, Slack DM, co-op rail, filters/search/tags, clip detail. Still unbuilt from that original "no" list: public share links (R12).

- **S1 — Scaffold.** Backend deps (fastapi, uvicorn, sqlmodel or sqlalchemy, pydantic-settings), app skeleton, SQLite `create_all` (no migrations yet), settings from `.env`. Seed users (Devon→PT folder, Sam→ET) + games (BF6…).
- **S2 — Ingest + capture-time.** Scanner + attribution + the filename/UTC parser. **Unit-test the parser first** against the real sample filenames (TDD — it's the load-bearing, verified logic). Insert `clips` rows.
- **S3 — Process + worker.** Adapt `reencode_video.py` for the H.264 web target; worker consumes `queued`, produces rendition + thumbnail, sets `ready`. Feed it the real BF6 samples as test input.
- **S4 — API.** `GET /feed` (ready clips, reverse-chron), `GET /clips/{id}`, range-serve renditions + thumbnails.
- **S5 — Minimal feed UI.** React page: grid of clip cards (thumbnail + meta) → click → play in-browser. DESIGN.md tokens wired as CSS vars.

Each slice is independently verifiable (parser has tests; process produces a playable file; `/feed` returns rows; the page plays a clip).

## Deferred (smallest-thing — build when the phase/pain arrives)

Public share links (R12) + R2 offload when the 50↑ hurts (D9) · auto-post rung of the D2 ladder · Discord export module · Xbox/Steam filename parse (D5) · general DB migrations (additive ALTER is live) · a detection eval harness (adopt `llm-bench/vision_test` later, not now). Caddy identity injection, detection v1, Slack DM, and co-op grouping have shipped.
