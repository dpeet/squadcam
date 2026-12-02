# Squadcam — Vision

**What it is:** A self-hosted system for a ~10-person gaming clan to capture, auto-process, and share game clips — killing the manual sharing toil today, and growing into the shared home for the clan's best gaming moments.

**Who it's for:** The clan (~10 people). Two power sharers today — Devon (Atlas PC → the server, Pacific) and Sam (Orion PC → Vision, Eastern) — with the rest watching and, over time, contributing.

## The two-layer goal

**Layer 1 — kill the toil (the wedge).** Today, sharing a clip means: hit "record last 30s" → sync the file to another device → hand-edit → run ffmpeg (HDR→SDR, AV1/HEVC→H.264, shrink under the upload cap) → post to the right Slack channel. Two people carry all of it. Squadcam automates that path end to end: a clip dropped by Resilio is ingested, processed, and — if it's genuinely good — posted automatically, or posted with one button click.

**Layer 2 — the clan's clip platform (the goal).** Clips live *in* Squadcam, not Slack. Slack becomes one output. The website offers what a chat surface can't: a browsable chronological feed across all users, per-game filters, watch-in-browser playback, shareable links, and — the signature feature — a **co-op related feed**: clips from multiple players captured at the same real-world moment, stitched into a multi-angle view of one firefight.

## The differentiator

Anyone can build a clip dropbox. The bet here is the **shared-moment feed**: when Devon and Sam both clip the same 30 seconds from different seats, Squadcam recognizes it and shows both angles together. That turns a pile of individual clips into a shared memory of how a moment actually happened. (Prior art: guardian.theater did this for Destiny; nobody does it self-hosted across arbitrary games.)

## Principles

- **Toil-killer first, platform underneath.** Ship the automation that hurts today, but build it on the ingest spine the platform needs — no throwaway pipeline.
- **Loosely coupled, pluggable.** Pipeline stages (ingest → process → detect → export) are independent. "Post to Slack" is one export module, swappable/duplicable for Discord later.
- **Precision over recall for anything automatic.** The record button is easy to bump; a bad auto-post is worse than a missed one. When unsure, don't post — it still lives in the library for a human to share.
- **Homelab scale, not enterprise.** ~10 users, one box (the server), a DGX Spark for AI. Ship working solutions; refine when a real problem shows.

## Non-goals (for now)

- A public/commercial product. This is for the clan.
- Replacing the capture tools themselves (NVIDIA app, Xbox Game Bar, Steam) — Squadcam starts where the recorded file lands.
- Live streaming. This is about clips after the moment, not during.
