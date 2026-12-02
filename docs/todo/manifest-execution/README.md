---
status: develop
created: 2026-08-21
updated: 2026-08-24
impact: high
effort: high
risk: med
depends_on: []
related:
  - docs/manifest/VISION.md
  - docs/manifest/PRD.md
  - docs/manifest/ARCHITECTURE.md
  - docs/manifest/DECISIONS.md
  - docs/todo/detection-tuning.md
  - docs/complete/env-unification-2026-09.md
  - docs/complete/detection-2026-08.md
  - docs/complete/design-parity-2026-08.md
---

# Manifest Execution (P1 → P3)

Execute the remainder of the Squadcam manifest. **P1 and P2 are live** at [squadcam.example.com](https://squadcam.example.com) (236 clips, co-op rail + grouping, filters/search/tags, Post to Slack, AI tags). **P3 detection v1 is live in prod** (VLM + Parakeet ASR + Slack DM verdict + Post; auto-post OFF). Remaining frontier: detection polish (ladder/review UI, roster seed, per-game tuning) and two deferred hardening items. **R12 public links delayed** (Devon, 2026-08-24).

## Why

- **Why it matters**: The toil-killer wedge is fully live — Resilio ingest, QSV transcode, DM-on-ready with AI verdict, manual post-to-channel from the designed UI, all under Docker compose. The platform layer is built (stored titles/tags, feed search/filters, SteamGridDB cover art, standalone clip detail, co-op correlation, vendored fonts). Detection v1 closes the intelligence loop: every ready clip is VLM-scored and ASR-transcribed; the owner gets a DM with title, caption, ship-it judgment, and a Post button. What still separates Squadcam from the clan's full destination: detection needs the review UI + roster completeness + per-game tuning before auto-post can be reconsidered.
- **Why now**: Foundation is empirically green and live; D10 v1 shipped to prod 2026-08-24. Both capture PCs are ingesting (`atlas` + `orion`). Remaining work is polish, not greenfield. **R12 delayed** until the clan actually needs outside-tailnet links.
- **Settled forks**: Stack ratified — FastAPI + SQLite + in-process async worker (no Redis/Celery), Vite/React/shadcn/SCSS. DM-first is the first live export mode (D2 ladder). R11 = caddy-tailscale `X-Webauth-User` header trust (not tsidp OIDC); open-on-tailnet media routes accepted by design. Process stage re-implemented for H.264 (not literal HEVC-script reuse). **D10 v1 (ratified 2026-08-22):** detector runs on every clip, DM carries AI title + subtitle + should-it-ship/why/confidence, Post button posts title + subtitle to channel, auto-post OFF, provisional for a few weeks. **Compose is the live deploy** — root `.env` required (the two-location cleanup shipped 2026-09-08, [`env-unification-2026-09.md`](../../complete/env-unification-2026-09.md)). **QSV on UHD 730 (Gen12)** uses VDENC/low-power + CQP (`-low_power 1 -q:v`); ICQ needs the full EncSlice entrypoint the chip lacks. **D9 the server-first** — R2 deferred until 50↑ hurts. **D5** — NVIDIA branch live; Xbox/Steam parse deferred (0.4). **Auth posture (R11):** stay at header trust; OIDC only when needed. `squadcam.example.com` live behind this; `/s/*` public bypass reserved for R12 (crowdsec-protected). **R12 delayed (Devon, 2026-08-24)** — Caddy `/s/*` stays reserved; do not build share tokens yet. Clan is tailnet-only.

## Phase status

| Phase | Scope | Status |
|---|---|---|
| 0 — Blockers | Decisions + user-side actions (B1–B7) | All decisions ratified (D5/D9/D10). Open: 0.4 Xbox/Steam parse (future). **0.8 orion synced (Devon, 2026-08-24)** |
| 1 — Finish P1 | R6 end-to-end, deploy seam, doc drift, pipeline tests | **Done** — live on compose, QSV in-container, Caddy/tailnet up |
| 2 — Platform (P2) | R7 filters/search/tags/cover-art, R8/R9 co-op, clip detail, fonts, R12 links | **Done.** 2.5 R12 **delayed** (Devon, 2026-08-24) |
| 3 — Intelligence (P3) | R5 detection per D10, Parakeet ASR, ladder rollout | **v1 live in prod 2026-08-24; 3.4–3.6 open** |

## Plan

### Phase 0: Blockers — decisions and user-side actions

- [x] 0.1 **B1 — Slack user IDs**: `users.list` mapping in `seed.py` (only-when-unset backfill); Devon=`wolfrunner`, Sam=`stormiercoast55`.
- [x] 0.2 **B2 — R11 auth pivot**: caddy-tailscale `X-Webauth-User` header trust; OIDC (tsidp) deferred until needed.
- [x] 0.3 **B3 — media-route auth posture**: feed/clip/rendition/thumbnail unauthenticated on tailnet by design; Caddy wiring via 1.8.
- [ ] 0.4 **B4 — Xbox/Steam capture-PC parse (future work)**: per D5, deferred until a non-NVIDIA capture source comes online. When it does: run the 6 empirical checks (`docs/research/spike-filename-formats.md` §6) on the real box — Xbox Game Bar filename grammar + whether `creation_time` is UTC, counter reset, per-game quirks, EXIF fallback — then add the parse branch. NVIDIA is the only live source today.
- [x] 0.5 **B5 — DGX detection model**: `qwen3.8-27b-vl` served by the model server; P3 unblocked.
- [x] 0.6 **B6 — Ratify D9 (public playback)**: the server-first ratified; R2 deferred until 50↑ hurts. Unblocks 2.5 R12.
- [x] 0.7 **Ratify D10 + D5**: D10 v1 = DM-everything-with-verdict; D5 NVIDIA path live, Xbox/Steam deferred (0.4).
- [x] 0.8 **B7 — Sam's Orion sync**: **done (Devon, 2026-08-24)** — `orion` Resilio folder is live on the server next to `atlas`. Scanner no longer skips it. `redfox13` was already producing live co-op groups.

### Phase 1: Finish P1 — R6 reachable end-to-end, hardening

- [x] 1.1 **Config/deploy seam**: `config.py` env_file anchored to `backend/.env`; env-file split documented (root `.env` = compose, `backend/.env` = native).
- [x] 1.2 **Doc drift sweep**: AGENTS.md/PRD/BRIEF/backend-README reconciled to R11 header-trust.
- [x] 1.3 **Wire DM-first live**: backfill drained, `SQUADCAM_SLACK_DM_ON_READY` ON; new captures DM owner on ready-to-export transition. DMs carry AI verdict via 3.2.
- [x] 1.4 **Manual post**: `POST /api/clips/{id}/export`, `posted` flag, Post button in modal; live-smoked.
- [x] 1.5 **Test wave**: ingest/export/worker coverage expanded; orphan-requeue regression fixed.
- [x] 1.6 **Docker verify → compose live deploy**: identity-path binds, root `.env`, QSV VDENC/CQP armed in-container.
- [x] 1.7 **Small edges**: unsupported-video warn-once dedup, shared `clip_title` helper, `clip_link`→`?clip={id}`.
- [x] 1.8 **Caddy site block on the server**: `squadcam.example.com` live, tailnet identity via caddy-tailscale, `/s/*` bypass reserved for R12.
- [x] 1.9 **Slack post carries the video**: `files_upload_v2` threads 720p rendition in DM + channel.
- [x] 1.10 **Ingest settle guard**: skip files with mtime within `SETTLE_SECONDS` (30s) to avoid mid-write transcode failures.
- [ ] 1.11 **Retry-of-FAILED safety net**: a partial file that slips the settle guard FAILS transcode and filename-dedupe blocks re-ingest — terminal without manual requeue. **Deferred** (low frequency post-guard). Fix when it recurs: bounded periodic sweep in `worker.py` for transient probe/duration errors, capped retries, skip missing source paths.

### Phase 2: Platform (P2 — R7, R8/R9, R12)

- [x] 2.1 **DB migration story**: idempotent additive steps in `init_db`; real migration tooling deferred to first destructive change.
- [x] 2.2 **R7 filters/search/tags/cover-art**: stored title/caption/tags/ai_tags, PATCH edit API, FilterBar with SteamGridDB cover art, AI-badged tags.
- [x] 2.3 **Standalone clip detail page**: `/clip/:id` with shared ClipDetail + inline edit; `?clip=` modal untouched for Slack cards.
- [x] 2.4 **R8/R9 co-op correlation**: same-game + different-owner + ±120s grouping in `coop.py`; detail rail + feed badges; live cross-owner groups (`redfox13` syncing).
- [ ] 2.5 **R12 public share links — delayed (Devon, 2026-08-24).** Clan is tailnet-only for now. Spec when picked up: random token, optional expiry, `noindex`, OG/Twitter-card meta (G1), served from the server; Caddy `/s/*` bypass already exists (1.8). Add share-token route + `/s/:token` view; validate ~3.5 Mbps against real BF6 clips (D9). Do not start this until Devon un-delays it.
- [x] 2.6 **Frontend design adoption**: design-parity polish **complete** — archived to [`docs/complete/design-parity-2026-08.md`](../../complete/design-parity-2026-08.md). Core prototype live (feed, cards, modal, detail, filters, co-op). Detection-dependent screens (Pipeline, Review modal) remain in 3.4.
- [x] 2.7 **Self-hosted fonts**: @fontsource CP/Inter/JBM vendored with full unicode subsets.

### Phase 3: Intelligence (P3 — R5 per D10) — v1 live; 3.4–3.6 remain

D10 v1 is live: detector runs on every ready clip, verdict rides the DM, auto-post OFF. Build detail archived to [`docs/complete/detection-2026-08.md`](../../complete/detection-2026-08.md).

- [x] 3.1 **Detection module**: `detect.py` VLM scoring → `detection_json` + `ai_tags`; wired in worker behind `SQUADCAM_DETECT_ENABLED`. **Enabled in prod 2026-08-24** (the server root compose `.env`).
- [x] 3.2 **DM carries the verdict**: AI title + caption + ship-it judgment in DM; channel post gets title + subtitle only; degrades gracefully when detection off/pending.
- [x] 3.3 **Parakeet ASR transcript context**: `asr.py` uploads rendition to DGX Parakeet; wired into `detect_clip`. **Enabled in prod** (`SQUADCAM_ASR_ENABLED` + `SQUADCAM_ASR_BASE_URL` in the server compose `.env`).
- [ ] 3.4 **Ladder rollout + review UI**: v1 is DM-everything-with-verdict + human posts (auto-post OFF); revisit thresholds/auto-post only after Devon's few-weeks quality read. Build quick-look "Needs a look" review modal (no `/review` UI yet).
- [ ] 3.5 **Gamertag roster seed completeness**: `gamertags` table + schema **shipped** with detection (R10 pulled forward). Remaining: confirm/extend `SQUADCAM_ROSTER` in `.env` (the roster lives there, not in `seed.py`; confirm Sam's platform tags now that `orion` is live).
- [ ] 3.6 **Per-game extension**: BF6 → Halo: CE (announcer audio) → Sea of Thieves (scene tags + corroboration); Ghost of Tsushima stays manual-only. Tuning ideas + calibration log live in [`detection-tuning.md`](../detection-tuning.md).
