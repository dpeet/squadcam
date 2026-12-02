---
status: discover
created: 2026-09-09
updated: 2026-09-09
impact: high
effort: med
risk: low
depends_on: []
related: [detection-fallback-resilience.md]
---

# Batch-upload pipeline frailty investigation

Research two threads from the 2026-09-09 incident: (a) **why Sam's clips weren't uploading** in the first place (he reported them not syncing, then uploaded a batch at once), and (b) **whether that batch caused the DGX unreachables** during detection. Both stem from one event — a 7-clip batch (clips 277–283) that Sam (owner 2) ingested in a 46 s window (14:23:56–14:24:42 UTC).

## Why

- **Why it matters**: if clips silently fail to ingest, the toil-killer premise breaks — a player's good moments never enter the system. And if a normal-sized batch destabilises detection, every future multi-clip upload degrades analysis. Both are data-integrity / reliability risks, not cosmetics.
- **Why now**: Sam reported his clips "weren't uploading" and worked around it by uploading a bunch at once. Those uploads (277–283, all older BF6 captures dated 09.06–09.08) then coincided with every detection failure/fallback observed that day — clips 280/281 degraded outright, 277/278 fell back to Gemini. So the workaround for problem (a) plausibly triggered problem (b).
- **Settled (preliminary, from incident triage 2026-09-09)**: the batch–failure *correlation* is confirmed — all failures/fallbacks that day were inside this one batch. Causation by the batch is **not** proven and looks unlikely: clip 279 scored fine on the DGX mid-batch and clip 277 failed at the very start, so the DGX was already unavailable rather than progressively load-crushed by the batch. The VLM read-timeouts + ASR `Errno 104 Connection reset` seen during the 2026-09-09 re-detects were **a concurrent benchmark saturating the DGX** (Devon, 2026-09-09) — NOT evidence the batch strained it, and not a standing detection outage. So the real availability risk to design for is **the DGX being busy with other workloads** (benchmarks, shared homelab use), which detection must survive — it did for clip 280 via the Gemini fallback.

## Plan

### Thread A — why weren't the clips uploading?
- [ ] 1.1 Determine why the 09.06–09.08 captures only ingested on 09.09 — Resilio sync lag/failure on Sam's PC (`orion`), the ingest scanner skipping them (filename form, `.sync` path, non-`.mp4`), or a stalled watcher.
- [ ] 1.2 Check whether ingest silently excludes clips (non-canonical filename → mtime fallback, skipped extensions) in a way that looks like "not uploading" to a user.
- [ ] 1.3 Decide whether the user needs *visibility* into ingest state (what synced, what was skipped and why) so a stuck clip is noticed without a manual batch re-drop.

### Thread B — did the batch cause the DGX unreachables?
- [ ] 2.1 Characterise DGX behaviour under back-to-back detection: is the read-timeout a cold `qwen3.8-27b-vl` model-swap (evicted by ASR/TTS between clips), genuine box overload, or (as on 2026-09-09) contention from a concurrent non-Squadcam workload? Note these are separable causes — the last is out of Squadcam's control and argues for fallback/retry over local tuning.
- [ ] 2.2 Assess serial vs. concurrent detection load — the worker processes clips sequentially (det_at timestamps don't overlap much), so quantify whether it's contention or per-call swap latency.
- [ ] 2.3 Consider mitigations if load-related: pin/keep-warm the VLM during a batch, throttle/space detection calls, or raise `dgx_timeout_s` for cold-load tolerance. Fold retry-based recovery into `detection-fallback-resilience`.
- [ ] 2.4 Confirm ASR (`:8443`) stability under the same load — the connection-reset observed 2026-09-09 suggests it degrades alongside the VLM.
