---
status: complete
created: 2026-09-09
updated: 2026-09-13
impact: high
effort: low
risk: low
depends_on: []
related: [detection-redetect-ui.md, batch-upload-pipeline-frailty.md, detection-tuning.md]
---

# Detection fallback resilience: timed retries for degraded clips

Detection now survives a transient double-failure. The provider chain (DGX VLM → Gemini) is still tried once inline; when both blip in the same window the clip degrades, and the worker's existing reconcile loop now re-runs detection on that degraded-but-*retriable* clip on a bounded, time-spaced schedule (+5 min, then +1 h, then give up). No third provider — retries alone cover the observed failure.

## Why

- **Why it mattered**: a single transient window silently cost a clip its AI analysis permanently. Detection is fire-once — `detect_clip` → `_persist` ([detect.py](../../backend/src/esp_killfeed_backend/detect.py)) stamps `detection_attempted_at` on **both** success and degrade, and every recovery path (`_detect_one_pending` reconcile in [worker.py](../../backend/src/esp_killfeed_backend/worker.py), `backfill_detection`) selected only `detection_attempted_at IS NULL`. So a degraded clip was invisible to all of them.
- **The trigger**: on 2026-09-09 clips 280/281 degraded because the DGX VLM read-timed-out (armed a 120 s cooldown that swept 281 into `dgx_cooldown`) *and* Gemini returned `503` in the same ~90 s. Both were transient *in time* — same-day clips scored fine on both legs before and after — so a timed retry recovers them with zero human involvement. Before this, they needed a hand-run `docker exec … detect_clip`.
- **Settled — the retry vehicle already existed**: `_detect_one_pending` runs one clip per idle worker iteration (queue-empty, serial, low-priority, self-healing on restart), gated by `worker_poll_interval` (2 s). A `next_retry_at` gate gives the +5 min/+1 h cadence with **no scheduler and no new infra**, consistent with the "no Redis/Celery, DB status transitions" architecture. (Rejected: a standalone APScheduler task — infra this scale doesn't need; and simply clearing `detection_attempted_at` — no budget/spacing, would re-hit Gemini every 2 s idle tick.)
- **Settled — schema migration is free**: `db.py::_apply_additive_schema` auto-`ALTER TABLE ADD COLUMN`s any missing **nullable** model column at `init_db`, so the two new columns landed with no manual DB surgery.
- **Settled — retriable-vs-permanent reused existing kinds**: `detect.py` already separated transient DGX errors (`_DGX_UNAVAILABLE = {dgx_unreachable, dgx_cooldown}`, routed to Gemini) from permanent ones; `_retriable_degrade` reuses that split.
- **Settled — notify-once**: the owner DM is sent by `_export`→`dm_owner` (writes an `Export` row), not by `detect_clip`. Retries are gated out of the strand-DM path (`needs_dm` requires `not is_retry`) — added after peer review (codex) found that keying only on `not has_export` left a double-DM hole: `dm_owner` writes the `Export` row *after* Slack delivery, so a crash between Slack-send and the commit would let a retry re-DM. `not is_retry` closes it and restores the pre-retry invariant (an attempted clip was never strand-DM-eligible). A late retry success lands the verdict in the DB → the web feed shows it (D3: web-UI-only; a Slack `chat.update` refresh is deferred).
- **Settled — third provider deferred**: a third leg only helps if DGX **and** Gemini are both down across the *entire* +5 min and +1 h window — far rarer than the in-window overlap seen, and it drags in an external "which video-capable VLM" evaluation. Solved today's problem first.
- **Settled — Gemini health**: the 2026-09-09 `503` was Google-side model overload (the file *upload* returned 200; only `generateContent` 503'd); it recovered the same day (clip 280 later scored through Gemini, conf 0.78). This is why a retry, not a code fix, was the right mitigation.

## What shipped

- **Schema** ([models.py](../../backend/src/esp_killfeed_backend/models.py)): two nullable `Clip` columns, `detection_retry_count` and `detection_next_retry_at`, added live by `_apply_additive_schema`.
- **Bookkeeping** ([detect.py](../../backend/src/esp_killfeed_backend/detect.py)): `_RETRY_BACKOFF = (5 min, 1 h)` and `_retriable_degrade()` live beside `_DGX_UNAVAILABLE`; `_persist` (the single choke point every degrade flows through) arms `next_retry_at = utcnow() + _RETRY_BACKOFF[n]` and bumps `retry_count` on a retriable degrade, clears both on a verdict, and leaves `next_retry_at` NULL on a permanent degrade or an exhausted budget (WARNING on give-up). *Design note:* the backoff + classifier live in detect.py rather than worker.py because `_persist` is the only place that arms the column; the worker only reads it.
- **Selection** ([worker.py](../../backend/src/esp_killfeed_backend/worker.py)): `_detect_one_pending`'s select broadened to `or_(never-attempted-in-6h-window, due-retry)`; the retry branch is intentionally not `created_at`-bounded (the 2-retry budget bounds it instead). Distinct retry + give-up log lines are the silent-failure guard.
- **Tests**: `_persist` bookkeeping and reconcile selection + the no-double-DM regression guard (test_detect.py, test_worker.py). Acceptance verified 2026-09-13: `ruff` clean, `ty` clean (`--with ty`), `uv run pytest -q` = **486 passed / 1 skipped**.
- **Reviewed** by 6 reviewers (3 local + codex/gemini/fable peers): no Critical/High; the codex double-DM finding was fixed, other Lows documented below.

## Edge cases
- **Infinite retry**: prevented by the budget (`retry_count >= len(_RETRY_BACKOFF)` → `next_retry_at=None`); every degrade including a retry's own re-arms via `_persist`, so a failing retry advances the backoff rather than re-firing every 2 s.
- **Permanent errors entering the pool**: `_retriable_degrade` gates enqueue; `no_rendition` (missing file) never retries.
- **Retry starvation**: retries only run when the queue is empty — fine at ~10-user scale (queue idle almost always); a backlog delays retries, not drops them.
- **`_persist` itself failing during a retry (fable)**: if a due retry's `_persist` write fails (e.g. sustained SQLite `database is locked` past the 5 s busy_timeout), `next_retry_at` never advances and the retry branch — deliberately not `created_at`-bounded — re-selects the same clip every idle tick, burning a provider call each. **Accepted, not fixed**: it requires the DB readable-but-unwritable for a sustained window (which stalls the whole pipeline anyway) and self-heals the instant writes recover; every finite lower-bound fix trades it for permanently stranding a legit clip after a long outage.

## Known limitations
- **Co-op group copy not refreshed on a late retry verdict (fable)**: `maybe_synthesize_coop_copy` returns early once `group.title` is set, and a degraded member counts as detection-attempted — so the group copy is synthesized from the degraded member's empty signal and a later retry verdict doesn't update it. A fix (skip synth while any member has `detection_next_retry_at` set) is one predicate but was out of scope. Same shape as the deferred Slack-card refresh.
- **Forward-only (codex)**: new columns land NULL, so only degrades occurring *after* deploy are scheduled. No rollout backfill was built because prod had **0 degraded clips** at deploy (verified 2026-09-13 — the 280/281 incident was cleared by hand). If a backlog of degrades ever exists at deploy time, seed `detection_next_retry_at` from their `detection_json.error` records once.
- **`dgx_http_error` (incl. 5xx/429) is non-retriable by design**: the DGX *answered*, and the model server blocks up to `dgx_timeout_s` rather than 503-ing on a cold load, so a transient DGX 503 isn't the observed failure mode. Revisit if the DGX starts returning transient HTTP errors.

## Deferred
- Third provider / generalized ordered provider chain — revisit only if a both-legs-down-for-an-hour event occurs.
- Slack card refresh on late success via `chat.update` on the stored `dm_message_ts`.

## Shipped
Committed 2026-09-13. Deploy to the server is `git pull --ff-only && dcub` — the additive columns land automatically at `init_db` (db.py additive schema); no manual migration.
