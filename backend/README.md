# Squadcam — backend

FastAPI + SQLite + an in-process async worker. Ingests clips from Resilio drop
dirs, transcodes them to a browser-playable 720p H.264 rendition (bitrate-capped
so it fits the server's 50↑ — D9), and serves a feed + playback. Live in prod: header
auth, Slack export (DM + inline-video channel post), detection, and the co-op feed
are all landed.

## Run

```bash
cp ../.env.example ../.env    # one env file at the repo root; edit paths (SQUADCAM_RESILIO_ROOT, SQUADCAM_MEDIA_ROOT, SQUADCAM_DB_PATH)
uv sync
uv run backend                # serves http://0.0.0.0:8000 (config.py finds the root .env regardless of cwd)
```

The app creates the SQLite schema, seeds games (plus users when `SQUADCAM_ROSTER` is set), and starts the scanner +
worker on startup. Drop a `.mp4` into `<SQUADCAM_RESILIO_ROOT>/<user resilio_folder>/`
(e.g. `dev/drop/Devon/`) and it flows `queued -> processing -> ready`, then appears
in `GET /api/feed`, playable.

## Config (`.env`, `SQUADCAM_` prefix)

A leftover `KF_` key in the environment or `.env` makes startup exit with the key names (see AGENTS.md, "Old `KF_` variables refuse to boot").

`SQUADCAM_DB_PATH`, `SQUADCAM_MEDIA_ROOT`, `SQUADCAM_RESILIO_ROOT`, `SQUADCAM_ROSTER`,
`SQUADCAM_SCAN_INTERVAL`, `SQUADCAM_RENDITION_HEIGHT`, `SQUADCAM_USE_HARDWARE_ENCODER` (h264
hardware encode: VideoToolbox on macOS, else NVENC then Intel QSV, then libx264 fallback),
`SQUADCAM_HOST`, `SQUADCAM_PORT`, `SQUADCAM_SLACK_BROS_LABEL`,
`SQUADCAM_SLACK_LEGACY_LINK_HOSTS`, `SQUADCAM_DETECT_*` / `SQUADCAM_DGX_*` (detection, see
below). See the repo-root `.env.example` (the single env file for both native dev and compose).

## Detection (R5/D10)

Each ready clip is scored by a vision-LLM (`auto-vision` via the DGX piggyback router — whichever vision model is resident, never a swap; or a real id on the model server
OpenAI-compatible `/v1`): `detect.py` samples frames across the SDR rendition —
each labeled with its clip-relative timestamp — adds the owner + gamertag roster,
and stores a `{title, auto_post, confidence, reason, caption, tags, segments,
best_frame_ts}` verdict in `clips.detection_json` (+ `ai_tags`). `segments` is a
timestamped timeline and `best_frame_ts` marks the peak moment used to re-cut the
poster thumbnail (R2/R1b). Taxonomy is freeform `tags` (no forced category). D10
v1: runs on every clip, auto-post stays OFF, the verdict is shadow data. **INERT**
unless `SQUADCAM_DETECT_ENABLED=true` and `SQUADCAM_DGX_BASE_URL` are set; any failure (DGX
down, ffmpeg hang, bad JSON) degrades — stamps `detection_attempted_at`, records a
specific error kind, leaves the clip ready — it never blocks the pipeline.
`max_tokens` is 4096 (reasoning + JSON body); `call_vlm` records `finish_reason`
(`stop` vs `length`=truncated) + `content_chars` + the error kind into
`detection_json`, so the truncation rate is queryable, not guessed. Prompts:
per-game `prompts/<slug>.md` when present (e.g. `battlefield-6.md`), else
`prompts/detect.md`; override with `SQUADCAM_DETECT_PROMPT_PATH`. Score the historical
corpus with `uv run python -m squadcam_backend.backfill_detection`.

## Slack export (R6/D10/D11)

`export_slack.py` DMs the clip's owner a Block Kit card (AI title + verdict) with a
**"Post to channel" button**; the click uploads the clip as an **inline video** to
the per-game channel (co-op groups post all angles together). Clips are shared as
inline uploads — watch without leaving Slack (**D11**) — not remote-file links,
which is why the rendition is bitrate-capped (**D9**) so the upload fits the 50↑.
**INERT** unless both `SQUADCAM_SLACK_*` tokens and `SQUADCAM_SLACK_CHANNEL` are set. The live
Slack app's scopes, events and features are in
[`docs/reference/slack-app-manifest.yaml`](../docs/reference/slack-app-manifest.yaml).

## API

- `GET /api/feed` — ready clips, reverse-chronological by capture-time
- `GET /api/clips/{id}` — one clip
- `GET /api/clips/{id}/rendition` — the 720p H.264 MP4 (HTTP range / 206)
- `GET /api/clips/{id}/thumbnail` — JPEG thumbnail
- `GET /api/me` — current user via `Depends(current_user)`, resolved from Caddy's `X-Webauth-User` header (case-insensitive match on `User.login`), with a `SQUADCAM_DEV_USER` fallback for local dev

## Tests

```bash
uv run pytest              # capture-time parser (TDD, the load-bearing logic)
```

## Frontend

Built separately (`cd ../frontend && npm install && npm run build`) to
`../frontend/dist`, which this app serves as static files. Restart the backend
after a fresh build so it picks up the mount.
```
