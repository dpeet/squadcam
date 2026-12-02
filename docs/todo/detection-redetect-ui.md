---
status: define
created: 2026-09-09
updated: 2026-09-26
impact: med
effort: low
risk: low
depends_on: []
related: [detection-fallback-resilience.md, detection-tuning.md, ../complete/clip-reanalyze-2026-09.md]
---

# Detection failure visibility in the UI

Surface *why* a clip's detection degraded (which provider failed, with what error) in the detail view, so a degraded clip is diagnosable without reading `detection_json` by hand. The re-run button this todo originally planned moved to `clip-reanalyze` (2026-09-26, shipped; [`docs/complete/clip-reanalyze-2026-09.md`](../complete/clip-reanalyze-2026-09.md)), where a reanalyze with an empty note is that re-run.

## Why

- **Why it matters**: when detection degrades, the clip goes `READY` with no AI analysis and nothing in the UI says why or offers a retry. Recovery today is a hand-run `docker exec squadcam … detect_clip(id)` (app ORM), which only an operator on the server can do — and `backfill_detection` won't re-pick it because `detection_attempted_at` is already stamped. A clip owner has no path at all.
- **Why now**: clips 280/281 sat with no analysis after a transient DGX-VLM-timeout + Gemini-503 double failure on 2026-09-09; diagnosing it required reading `detection_json` and container logs by hand. The failure kind is already persisted (`detection_json.error`, `.fallback_chain` / `.fallback_error`, and `call_vlm` records `finish_reason`/`content_chars`/error kind) — it just isn't exposed.
- **Settled**: the failure reason is already in `detection_json` (the degrade record: `error`, `fallback_chain`, `fallback_error`, `latency_s`, `model`, `provider`) — this todo *surfaces* that, it does not need new capture.
- **Settled**: the re-run action lives in `clip-reanalyze` (Devon, 2026-09-26), because a plain re-run is a reanalyze with no note, and one entry point beats two.

## Plan

- [ ] 1.4 Frontend: surface the degrade reason on the detail view — a compact "AI analysis unavailable: DGX unreachable / Gemini 503 / OpenAI overloaded" line derived from `detection_json.error` plus `detection_json.fallback_chain` (each `{provider, kind, detail?}` hop tried, falling back to `detection_json.fallback_error` for rows without `fallback_chain`), not just a blank space.
- [ ] 1.5 Consider an operator-only view of the raw `detection_json` (behind admin) for deeper debugging without DB access.
