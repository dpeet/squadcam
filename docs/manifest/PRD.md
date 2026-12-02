# Squadcam — Product Requirements (draft)

_Derived from [BRIEF.md](BRIEF.md). Requirements, not implementation. Handles (R1, R2…) are stable — answer/reference by handle._

## The pipeline (the spine)

Every clip flows through the same stages; each stage is independent and swappable (see [DECISIONS.md](DECISIONS.md) D4).

**Ingest → Process → Detect → (Export | Library)**

- **R1 — Ingest.** Watch Resilio-synced drop folders; pick up new clips. Every clip arrives **already attributed to a known source user** (by which folder/user it came from), which supplies the user's timezone (R3). Record source user, game, original filename, file times, and the **parsed capture-time** (R2).
- **R2 — Capture-time parsing.** Parse the real moment-time from the filename. NVIDIA regex **confirmed** (`docs/research/spike-filename-formats.md`): `<game> <YYYY.MM.DD> - <HH.MM.SS>.<counter>.DVR.mp4`, **local wall-clock, no offset** (trailing digits = sequential counter, not frame/centisec). **Parse-order: filename → container `creation_time` (a verified UTC fallback) → mtime (last resort — Resilio rewrites mtime, so it's unreliable).** Xbox Game Bar / Steam formats still need an empirical check on the Windows boxes.
- **R3 — Timezone normalization.** Filename time is local with no offset, so convert to **UTC using the source user's timezone** (Devon → PT, Sam → ET) via per-user IANA zones (`zoneinfo`), store UTC, render in the viewer's zone. Handle the **DST fold** (default to the pre-transition occurrence). This is the precondition for R8's co-op correlation. **Verified** against real BF6 clips (D5).
- **R4 — Process.** HDR→SDR tonemap, HEVC/AV1→H.264 (browser-playable), shrink to a shareable size. **Reuse the existing scripts** (`docs/reference/video_reference/reencode_video.py`, `jxr_to_sdr.py`) — adapt, don't rebuild. NVENC available on the capture boxes; the server/DGX for server-side.
- **R5 — Detect.** Score clips for "is this an actual highlight." **Precision-first** — the record button is easy to bump, so many clips have no highlight; a false-positive auto-post is the costly error (D2). **v1 is live (D10, 2026-08-24):** every ready clip is VLM-scored + ASR-transcribed; the owner is DMed the verdict; auto-post stays off. Per-game tuning and the auto-post bar wait on a few-weeks corpus.
- **R6 — Export modules.** Pluggable outputs off the pipeline. **v1 Slack is live:** DM the owner with a "post to channel" button (the owner's click is the precision label) plus a UI Post button. Auto-posting follows a **confidence ladder** (D2/D10): shadow-inside-the-DM → DM-first (current) → auto-post once precision holds. Future: Discord (a duplicate of the same module shape).

## The website (the platform)

- **R7 — Main feed.** Reverse-chronological, all users, with filters (game, user, date) **and free-text search across titles, tags, and games** (G2). Clips carry **user-editable tags** alongside the detection-generated ones (D10). Games render with **cover art** (G3 — e.g. SteamGridDB, fetched once and cached locally; fall back to a generated tile when none is found). Watch-in-browser playback.
- **R8 — Clip detail page.** A clip plus its **related (same-moment, multi-user) clips** — the co-op feed. Correlation key = actual overlap of the clips' capture time spans (R2/R3) within a game.
- **R9 — Same-moment grouping (enhancement).** Group co-op clips visually in the main feed itself, openable as a group.
- **R10 — Multi-user.** Everyone in the clan has an identity. **A person has multiple platform-scoped gamertags** — e.g. Sam = `redfox13` (PC) / `stormiercoast` (Xbox), Devon = `WolfRunner` (PC) — so identity is *one person ↔ many gamertags*, and the **roster maps every gamertag → person**. That roster drives clip attribution (D5) and lets detection credit the right player across platforms (D10). Clips are attributed; anyone can browse.
- **R11 — Auth.** Tailnet-default via **header-trust**: Caddy's `caddy-tailscale` plugin injects `X-Webauth-User`, which the app trusts (Caddy handles HTTPS + the tailnet URL, outside this repo). Pivoted off the earlier tsidp OIDC plan — see the ratified record in [ARCHITECTURE.md](ARCHITECTURE.md) (ratified 2026-08-21).
- **R12 — Public share links.** Optional random links to view a single clip outside the tailnet. A **720p H.264 progressive MP4 (~3.5 Mbps, faststart)** public rendition, **served directly from the server to start** (~11 concurrent viewers on the 50↑ — fine at clan scale). **Cloudflare R2 offload is the known upgrade path, built only when the 50↑ actually hurts** (D9, smallest-thing-first). Guards now: random unguessable token, optional expiry, `noindex`. Note: remote **tailnet** playback also shares the 50↑ (WireGuard), so it isn't bandwidth-free — only same-LAN viewers get LAN speed. **Rich link previews (G1):** the public share view emits OpenGraph + Twitter-card meta (and oEmbed where supported) — thumbnail, title, user/game — so a pasted link unfurls as a card in Discord/Slack/etc. rather than a bare URL.

## Constraints

- **Runs on the server**, 1000 down / **50 up** (the up-rate ceilings public playback).
- **DGX Spark** available for local LLM/video analysis (R5).
- **Stack:** Python backend (`backend/`, uv, py3.14), Vite/React/shadcn/SCSS frontend (`frontend/`).
- **Resilio Sync** is the file-transport substrate into ingest (R1).

## Phasing (as of 2026-08-24)

- **P1 — Toil-killer.** R1–R4, R6 (Slack DM-first + manual post), R10–R11. **Shipped live.**
- **P2 — Platform.** R7–R9 **shipped live** (feed, filters/search/tags/cover art, co-op rail + grouping, clip detail). **R12 public share links delayed** (Devon, 2026-08-24) — tailnet-only for now.
- **P3 — Intelligence.** R5 auto-highlight + auto-captioning. **D10 v1 shipped live** (VLM + ASR + DM verdict); remaining is ladder/review UI, per-game tuning, and the auto-post rung.

## Non-goals

Live streaming; replacing capture tools; non-clan/public product; in-app heavy editing (simple start/end trim is a stretch, BRIEF stretch list).

## Deferred backlog (FireShare competitive analysis, 2026-08-21)

Parked per smallest-thing-first; revisit when actually wanted: **view counts** (G4); **collection/filter-as-a-link sharing** (G5 — fits co-op groups R8/R9 and per-user/per-game views); **password-protected clips** (G6 — random tokens are already unguessable); **public RSS feed** (G7); **optional browser-upload** as a secondary ingest path (Resilio auto-ingest stays primary, R1). Auth extras from FireShare (LDAP/AD, in-app 2FA/TOTP, login-IP whitelisting) are **not** backlog — superseded by Caddy header-trust auth + tailnet-default (R11), which handle identity and network restriction upstream.
