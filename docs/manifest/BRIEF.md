# Squadcam — Shaping Brief

_A running map of the open questions this idea raises. Structure = one section per question. Status lives in each section's `status` line — nothing else tracks convergence._

**One-line gist:** A better system for a ~10-person gaming clan to capture, process, and share game clips — bringing AI in to kill the manual toil and surface the good moments — currently a hand-rolled record → sync → ffmpeg → post-to-Slack flow run by two people.

**Known ground (not open questions):**
- Runs on **The server** (1000 down / **50 up** — the up-rate is the real ceiling for public playback).
- Two power sharers: Sam (Orion PC → Vision server) and Devon (Atlas PC → the server). ~10 clan members total.
- **Resilio Sync** moves files between devices. **DGX Spark** available for local LLM/video analysis.
- Auth via **Caddy header-trust** (`caddy-tailscale` plugin injects `X-Webauth-User`; managed outside this repo). Tailnet-default, with random public links for outside sharing.
- Stack: Python backend (`backend/`, uv, py3.14), Vite/React/shadcn/SCSS frontend (`frontend/`).
- Current games: Battlefield 6, Sea of Thieves, Halo: Campaign Evolved, Ghost of Tsushima: DC.
- Prior art in scope: gamerdvr, guardian.theater, fireshare, SteelSeries Moments.

---

## Q1 — Pipeline or destination? _(load-bearing, sharpening)_
**Question:** Where do clips ultimately *live* — does Slack stay the home, or does Squadcam become the home with Slack as one output?
**Resolved direction:** **Both, sequenced — Squadcam is the destination; posting to Slack is one thing the destination does.** End-to-end Slack automation is the immediate pain _and_ a valued goal in its own right (not a throwaway MVP). Beyond that, the full website offers what Slack's surface can't. Unifying consequence: you don't build a throwaway pipeline — every clip flows *into* Squadcam (ingest → process → store), and "post the finished clip to the right Slack channel" is the first automated *output* of that spine. Slack toil dies day one; the library grows on the same rails.
**Framings:**
- _A. Pipeline-to-Slack (standalone)_ `set-aside` — would be throwaway; rejected.
- _B. Destination app_ `solid` — clips live in Squadcam; feed, search, playback, links.
- _C. Ingest-spine-first_ `solid` — the reconciliation: B's spine built first, Slack-post as its first output. **This is the direction.**
**Status:** `sharp` ✅ _(user-confirmed: clips push into Squadcam, auto-process; a non-highlight still lives in the library, just never exported)_

---

## Q2 — How autonomous is the AI?
**Question:** Does AI *suggest* or *act*?
**Resolved:** **Hybrid, gated by confidence.** AI auto-posts only clips it judges genuinely awesome; everything is also manually postable via a UI button. The governing constraint is an **error asymmetry**: the record button is easy to bump, so many ingested clips have *no highlight in them*. A **false-positive auto-post is the costly error** (spams the channel with nothing); a false-negative just means a clip waits in the library for a human to post it. So the auto-post bar is set high — when unsure, don't post. This makes Q6's detector a **precision-first** problem, not recall-first.
**Deferred (build when the pain shows):** DM-the-clip-to-the-Slack-user-first with a "post from here" button — nicer, harder, not now.
**Later (2026-08-21):** DM-first promoted to the first live mode (D2/D10) because the owner's click is a free precision label.
**Live (2026-08-24):** every ready clip DMs its owner with the AI verdict + Post button; auto-post still off.
**Status:** `sharp` ✅

---

## Q3 — What's the #1 pain?
**Resolved:** Two-layer. **Immediate pain = the Slack-sharing toil** (record → sync → ffmpeg → post), which end-to-end automation kills. **Ambition = the destination platform** (feed, library, links) that offers what Slack's surface can't. Not either/or — the toil-killer is the wedge, the platform is the goal.
**Status:** `sharp` ✅

---

## P — Cross-cutting principle: loose coupling, pluggable modules
_Not a question — a design constraint that governs the others._ Keep the architecture decoupled. The pipeline stages (ingest → process → detect → export) are independent; **"post to Slack" is one export module** hanging off the pipeline, easy to swap or duplicate for "post to Discord" later. Don't tie the destination app, the AI detector, or the export targets tightly to each other. Naming: **`squadcam`, one word** (for now).

---

## Q4 — Public sharing under 50 up
**Question:** Random public links for outside-tailnet sharing — is browser playback a must-have or occasional? 50 Mbps up caps concurrent streams hard.
**Framings:** direct-stream from the server `tentative` · pre-transcoded small files `tentative` · offload to external host/CDN for public only `tentative`.
**Status:** `resolved` — answered by D9, **ratified 2026-08-22** (the server-first; R2 deferred until the 50↑ hurts). R12 public share links themselves are still unbuilt. See D9.

---

## Q5 — The related / co-op feed
**Resolved:** **Signature feature** (strong desire, loosely held). Design: **main feed = reverse-chronological, all users, with filters**; clicking a clip opens a **detail page** with its related (same-moment, multi-user) clips. _Enhancement:_ visually group same-moment clips in the main feed itself, openable as a group.
**Day-one ingest requirements this imposes:**
1. **Capture-time is the correlation key** — the real moment-time, parsed from the **video filename** (the likely signal), captured at ingest for every clip.
2. **Store UTC, normalize on display** — clan spans **PT and ET**, so all times normalize to UTC at ingest and render in the viewer's zone.
3. **⚠ The ambiguity trap:** a filename timestamp is almost always *local wall-clock with no offset* (e.g. `BF6_2026-08-21_13-45-30`). Squadcam **cannot** convert it to UTC from the filename alone — it must also know **which user/machine produced the clip and that machine's timezone**. So ingest must bind every clip → known source user → that source's TZ. Tractable today: 2 known sharers on known machines (Devon/Atlas/PT, Sam/Orion/ET).
**Status:** `sharp` ✅ _(confirmed: attribution enforced at setup — a clip arrives already bound to a known user, so "Devon file → PT" is a safe inference)_
**Open thread → research:** exact filename format per capture tool per game (BF6, SoT, Halo CE, GoT) — a `/understand` spike, related to Q6.

---

## Plates & next steps _(orchestration, not a shaping question)_
- **Foundation** ✅ — VISION / PRD / DECISIONS / AGENTS.md / README.md authored from this brief + the reference primary sources.
- **Design plate** ✅ first draft — `DESIGN.md` + `DESIGN_RATIONALE.md` at root (dark-first gold/hex/Tron, contrast-verified). Still to do: diff against the upstream designmd.co / google-labs specs. User drives refinement from here (DQ1–DQ6 open). _Note: this agent was hand-briefed, **not** run through `/meta-prompt`._
- **Spikes** — steering = **Mixed**. ✅ **filename-formats** (`docs/research/spike-filename-formats.md` — TZ chain verified on real clips) · ✅ **public-playback** (D9 — 720p H.264 + R2 offload) · ✅ **highlight-detection** (`docs/research/spike-highlight-detection.md` — recommendation landed as D10, DECISIONS.md D6 Resolved).

---

## Q6 — AI highlight detection — scope & feasibility
**Question:** Which games, and what signals drive "this is a highlight"? (kill-feed OCR, audio spikes, scoreboard deltas, motion?) This is the research-heavy unknown.
**Status:** `resolved` — the spike ran (`docs/research/spike-highlight-detection.md`); see DECISIONS.md D6 (Resolved).
