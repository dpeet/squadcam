# Squadcam

Self-hosted clip pipeline and library for a small gaming clan (built for about ten players; two use it daily). Drop a raw capture from your PC, and Squadcam normalizes the video and audio, reads the HUD and voice chat, scores the clip with a vision model, trims obvious dead time, DMs the owner a verdict with one-click Post/Delete controls, and groups overlapping captures from different players into a synchronized co-op view.

![The Squadcam feed: AI-titled clips with tags, filters by game and player](docs/images/feed.png)

*The live feed, with player names replaced by pseudonyms and thumbnails blurred, because the game HUD prints gamertags.*

## What it does

- **Synced-folder ingest:** Watches per-player Resilio Sync drop folders, attributes each clip to its owner, parses local wall-clock capture times from filenames into UTC using the player's IANA timezone, and creates new game entries from filenames automatically.
- **HDR→SDR and browser-ready processing:** Tonemaps HDR captures to SDR, transcodes HEVC/AV1 to a 720p H.264 progressive MP4 (`+faststart`, 8 Mbps peak cap for reliable uploads on a 50 Mbps uplink), measures and loudness-normalizes the game + mic mix, and extracts a poster frame (Intel QSV / NVENC / VideoToolbox with `libx264` fallback).
- **AI verdict and HUD-anchored cleanup:** Reads game HUD events (for supported games), transcribes voice chat, scores the clip with a vision LLM for title/caption/tags/timestamps, and automatically cuts unambiguous dead time (previous life, deploy screen, trailing death) into an edited copy while leaving the source untouched.
- **Owner DM review:** Sends the clip as an inline playable video in a Slack DM with the AI title, caption, judgment ("ship it" / "your call"), and buttons to **Post**, **Delete** (which unlinks the source capture so Resilio syncs the deletion), **Send to the shared channel**, apply/undo trims, or send a plain-English note to reanalyze or trim.
- **Slack sharing and web co-op feed:** One click uploads inline video to the per-game Slack channel (grouping co-op angles together), unfurls pasted links as Slack Work Objects, and publishes to a web feed with search, filters, tags, cover art, and a **co-op view** that aligns multiple players' angles of the same overlapping moment via audio cross-correlation.

## How the AI is used

- **VLM + ASR scoring:** Samples frames at 1 fps (capped at 80 frames) and pairs them with a timestamped Parakeet ASR voice transcript (treated as weak context, never a standalone trigger) to produce a structured JSON verdict (`title`, `caption`, `tags`, `segments`, `best_frame_ts`, `confidence`, `auto_post`).
- **Precision-first human loop:** Channel auto-posting stays off. Every clip DMs its owner and the owner's **Post** click is the precision label, so verdicts are tuned for recall on the DM without risking channel spam ([DECISIONS D2 & D10](docs/manifest/DECISIONS.md)).
- **Local-first router with cloud fallback:** Requests go to a local OpenAI-compatible router (`auto-vision` on a local GPU box, optionally bursting to a shared GPU cluster). Only on an outage or sustained capacity refusal does detection fall back to Gemini (free tier → paid tier) and then OpenAI (`gpt-6-luna`, plus `whisper-1` when local ASR is down).
- **Dedicated HUD reader + auto editor:** Because whole-frame VLMs misread small HUD text and icons, a local stage runs OpenCV template matching, luma checks, and RapidOCR on fixed 2× crops from the source capture, plus targeted VLM calls only for weapon-icon classes on the owner's kill lines ([HUD event timeline](docs/complete/hud-event-timeline-2026-10.md)). Those timestamped facts feed into detection and anchor deterministic junk cuts; story cuts are only proposed for one-click approval ([auto-editor](docs/todo/auto-editor.md)).
- **Natural-language trim and reanalysis:** One free-text box on Slack or the web lets an owner steer copy/poster selection ("the animation at 0:37 is the point") or trim ("keep 10–18s"). A model parses intent; trims run as keyframe-snapped stream copies with a hardlinked backup for one-click Undo ([clip-reanalyze](docs/complete/clip-reanalyze-2026-09.md)).

## Does it work

Live database snapshot (**2026-12-01**): **372 published clips** from 2026-08-22 to 2026-12-01 across **10 games** from **2 players**; **60 posted** to per-game channels and **16 sent** to the shared channel by an owner's click; **226 scored** by the detection model; **62** with HUD timelines read; **8** trimmed automatically by the auto editor; **6 co-op groups**.

Headline benchmark outcomes (full tables, methods, and caveats in [`docs/results.md`](docs/results.md)):

- **Detection recall:** On a 34-clip owner-labeled fixture (same 1 fps payloads for both arms), the iterated judgment prompt (`cand5`) lifted highlight recall from **74% (60/81)** to **93% (75/81)** over the production prompt while cutting reasoning-loop truncations from **11/102** to **3/102**.
- **HUD reading from source captures:** At 2 fps on 6 Battlefield 6 acceptance clips (43 hand-checked events), reading the source capture found **40/43** events (median error 0.10 s) vs **36/43** from 720p renditions, and lifted exact small-text match on hard 4K frames from **15% to 40%**.
- **Auto-editor safety:** Unassisted VLM trimming made **6/36** confident catastrophic cuts at 1 fps, so automatic cuts stay deterministic on HUD anchors. For human-approved story proposals, the shipped adapter (`edit-adapter.md`) cut confident catastrophic proposals from **10/80 to 2/80** (p = 0.016).

These numbers reflect a small clan (2 active players, small labeled fixtures, mostly Battlefield 6) rather than a large multi-game benchmark.

## Architecture

![Squadcam pipeline overview](docs/manifest/squadcam-overview.svg)

A single FastAPI process runs the REST API, serves the built React app, and executes an in-process async worker backed by SQLite (no Redis or Celery). Each clip moves sequentially through independent stages: `Resilio drop → Ingest → Process → HUD → Detect → Auto edit → Publish`, and stays invisible on both web and Slack until `published_at` is set. Auth trusts a reverse-proxy header (`X-Webauth-User` injected by Caddy + Tailscale outside this repo), enforced by publishing port 8000 on loopback only; an optional HMAC-signed route (`/s/*`) serves expiring embeds and posters for Slack's side panel and Home tab. See [`docs/manifest/ARCHITECTURE.md`](docs/manifest/ARCHITECTURE.md) and [`docs/manifest/DECISIONS.md`](docs/manifest/DECISIONS.md) for details.

## How it's built

Squadcam is developed with coding agents using repo-native operational docs: [`AGENTS.md`](AGENTS.md) is the operating manual and live-system runbook; [`VISION.md`](docs/manifest/VISION.md), [`PRD.md`](docs/manifest/PRD.md), [`ARCHITECTURE.md`](docs/manifest/ARCHITECTURE.md), and [`DECISIONS.md`](docs/manifest/DECISIONS.md) hold stable requirements and design rationale; [`docs/todo/INDEX.md`](docs/todo/INDEX.md) and `docs/complete/` preserve plans, benchmarks, and post-mortems. Non-trivial plans and benchmark analyses go through cross-model peer review, and local git hooks ([`scripts/hooks/pre-commit`](scripts/hooks/pre-commit), [`commit-msg`](scripts/hooks/commit-msg), [`pre-push`](scripts/hooks/pre-push)) run [`scripts/leak_scan.py`](scripts/leak_scan.py) before anything leaves the machine (backed by a CI scan and [`docs/reference/leak-runbook.md`](docs/reference/leak-runbook.md)).

## Run it yourself

### Requirements

- **Docker path:** Docker + Compose (the image bundles Node 26 for the frontend build, Python 3.14 + `uv`, and `jellyfin-ffmpeg8` with Intel QSV drivers).
- **Native dev path:** Python 3.14, [`uv`](https://docs.astral.sh/uv/), Node.js, and `ffmpeg`/`ffprobe` on `PATH`.
- **Optional integrations:** Slack app tokens (Socket Mode, manifest in [`docs/reference/slack-app-manifest.yaml`](docs/reference/slack-app-manifest.yaml)), an OpenAI-compatible vision endpoint (or Gemini/OpenAI API keys), Parakeet ASR, and a SteamGridDB key for game covers.

### Configuration

Copy [`.env.example`](.env.example) to `.env` at the repo root (one file serves both Docker Compose and native dev):

- `SQUADCAM_ROSTER` — JSON defining players (`gamertag`, `real_name`, `tz`, `resilio_folder`, `login`, optional `slack_user_id`), platform gamertags, and per-game Slack channels. If unset, only bundled games are seeded.
- `SQUADCAM_DATA_ROOT` and `SQUADCAM_RENDER_GID` — required by [`docker-compose.yml`](docker-compose.yml) (guarded with `:?` and `bind.create_host_path: false` so a misconfigured host path fails instead of booting on an empty DB).

### Docker Compose (server deploy)

```bash
cp .env.example .env
# Edit .env: set SQUADCAM_DATA_ROOT, SQUADCAM_RENDER_GID, SQUADCAM_ROSTER, and any Slack/AI settings
docker compose up -d --build
```

Compose publishes `127.0.0.1:8000:8000`; put a reverse proxy (such as Caddy with Tailscale auth) in front of it to terminate TLS and inject `X-Webauth-User`.

### Native dev / demo mode with your own clips

You can boot a self-contained local instance with no existing database or media—the pipeline builds `dev/squadcam.db`, renditions, and thumbnails from whatever `.mp4` files sit in `backend/dev/drop/<resilio_folder>/`:

```bash
cp .env.example .env
# In .env:
#   - Set SQUADCAM_ROSTER with each player's resilio_folder matching a drop folder
#     and one login matching SQUADCAM_DEV_USER
#   - Set SQUADCAM_DEV_USER=you@example  (local dev only; never set in prod)
#   - Leave detection/Slack vars commented out for an offline run

mkdir -p backend/dev/drop/pc-one
# Drop .mp4 clips there. NVIDIA naming ("<Game> YYYY.MM.DD - HH.MM.SS.NN.DVR.mp4")
# parses local capture-time to UTC for co-op overlap; other .mp4 names fall back
# to file mtime and skip co-op grouping.

(cd frontend && npm ci && npm run build)
(cd backend && uv run backend)
```

Open `http://localhost:8000`. To test the co-op view locally, add two players in `SQUADCAM_ROSTER` and place two `.mp4` files for the same game whose UTC capture spans overlap (within `SQUADCAM_COOP_OVERLAP_TOLERANCE_S`, default 2 s) in their respective drop folders.

## Stack

- **Backend:** Python 3.14 (`uv`), FastAPI, SQLModel, SQLite, `slack-bolt` (Socket Mode), `rapidocr` + `onnxruntime` + `opencv-python-headless`, `numpy`/`scipy` (audio sync), `google-genai`, `ffmpeg` (`jellyfin-ffmpeg8` in Docker).
- **Frontend:** React 19, TypeScript, Vite 8, Base UI (`@base-ui/react`), SCSS, Playwright E2E.
- **Infra:** Docker Compose (`127.0.0.1:8000`), Caddy + Tailscale header-trust auth (outside repo), Resilio Sync for capture transport.

## License

MIT — see [`LICENSE`](LICENSE).
