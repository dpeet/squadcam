---
status: develop
created: 2026-09-28
updated: 2026-11-18
impact: med
effort: med
risk: med
depends_on: []
related:
  - bench-results/rg-vs-dgx-2026-09-28.md
  - scripts/bench_rg_vs_dgx.py
  - docs/todo/batch-upload-pipeline-frailty.md
  - docs/todo/detection-tuning.md
---

# RG serving — Squadcam's side of a shared GPU cluster on-demand

Make Squadcam use a shared GPU cluster (RG) GPUs through the DGX router (router-next; llm-router before 2026-11-18). Squadcam keeps POSTing `auto-vision` to the router. On every clip it asks the router to bring up an RG GPU for 2 h, and before a reanalysis batch it asks and waits. The router, hold tooling, page, and routing are owned by the DGX-side spec: `/opt/ai/the router's repo/docs/todo/rg-on-demand.md` on the DGX (`ssh dgx`), with hold mechanics in `rg-hold-requests.md` beside it. This todo covers only what Squadcam builds, measures, and asks of that side.

## Why

- **Why it matters**: RG GPUs served Squadcam several times faster than the DGX. In the Squadcam reanalysis bench, the GH200 took 10.0 s/clip against 64.8 s on the DGX (bench 2026-09-28, 10 clips). The DGX side's 42-clip batch took ~21 s/clip against ~110 s (rg-burst-runbook, 2026-09-27). An RG burst also takes Squadcam load off the shared family DGX.
- **Why now**: the DGX-side router design settled on 2026-09-28, so Squadcam can design what it sends. The bring-up endpoint's schema gets designed in the DGX side's next `/plan-feature` pass, which is the window to shape it.
- **Settled — the router picks the lane, and Squadcam keeps one model name** (DGX side, 2026-09-28). A served RG model is one more resident backend, ranked ahead of the DGX lanes for `auto-vision`. Rejected alternatives:
  - Squadcam choosing a second base URL;
  - the model server, which owns local model lifecycle, not remote Slurm lanes;
  - a standalone burst controller;
  - an `auto-vision-bulk` model name that held each request open, because hold start plus a ~6 min boot exceeds any per-request timeout.
- **Settled — reserve 2 h whenever a clip is sent** (user, 2026-09-28). This replaces the earlier "first live clip" trigger and the idle-timeout policy, because holds are never released automatically: they end at their time limit or when the owner releases them. Squadcam doesn't distinguish live, import, and reanalysis clips for this, and it accepts that a 1–2 clip session holds a shared GPU for 2 h.
- **Settled — the router's bring-up action owns deduplication, with a 30-min renewal window** (user, 2026-09-28). Squadcam can't see RG state, so it calls warm-up on every clip and the router decides:
  - a serving hold with more than ~30 min left makes the call a no-op;
  - with 30 min or less left, the router places a new 2 h hold on another idle GPU, so it boots while the old one serves and the 5-min drain hands over with no cold gap;
  - if no GPU is idle, nothing is placed and the DGX covers the rest.

  This was chosen over no extension (a late clip rides out the hold and the next pays a cold start) and over a `--follow` hold on the same node (which queues behind the current job and still boots cold). Asked of the DGX side 2026-09-28; its current same-node duplicate check doesn't provide it, because best-available picks an idle node.
- **Settled — filter nodes by context, don't shrink frames** (user, 2026-09-28; accepted by the DGX side). Warm-up and bulk take a `min_ctx`, and best-available skips nodes below it. This was chosen over Squadcam sizing frames to the node, because fewer frames costs reanalysis quality.
- **Settled — every Squadcam bring-up sends `min_ctx` 128000** (user, 2026-09-28), warm-up included. A clip's warm-up starts the hold that later reanalysis rides, so it must fit a reanalysis request. This was chosen over a ≈16k live value, which would let best-available pick violet2 (64k), where reanalysis of clips longer than ~32 s would skip the hold. The cost is that violet2 is never picked for Squadcam.
- **Settled — RG failures are retried on the DGX inside the router** (DGX side, 2026-09-28). A transport error, timeout, 5xx, or 400 from RG is retried on a DGX lane, so Squadcam sees a slow 200. That was chosen over Squadcam mapping a distinct RG error kind.
- **Accepted risk — a slow RG failure can still reach Gemini** (user, 2026-09-28: "the fallback is fine for now"). If the router waits long on a hung RG node and the DGX retry is slow, the total can pass Squadcam's 600 s `dgx_timeout_s`. Squadcam then records `dgx_unreachable` and falls back to Gemini. Revisit only if `X-Router-Lane: dgx-retry` verdicts show up next to Gemini fallbacks.
- **Settled — warm-up for clips, bulk for batches.** A clip never waits on the ~6 min cold start: its warm-up returns at once and the clip runs on whatever serves now (the DGX on a cold start). A reanalysis batch calls bulk once, waits for "ready on <node>" or "fell back to DGX", then sends its requests as usual.
- **Settled — the router drains an RG lane 5 min before its hold ends** and falls back to the DGX (DGX-side D6), so Squadcam never sees a hold's end mid-request as long as one request stays well under 5 min.

## Evidence

- **Speed**: see Why. On full 91-frame clips (~84k prompt tokens), the GH200 took 11.6 s vs 75.4 s on the DGX. Most of the gap is upload plus prefill (TTFT 8.7 s vs 55.2 s). Decode ran at 260 vs 38 tok/s (bench 2026-09-28).
- **Cold start**: 4.5–6 min on the GH200 from Slurm request to first answer (RG session, 2026-09-28).
- **Live path**: first-pass detection with 8 frames averages 20.3 s/clip on the DGX (prod DB, 27 Flash-Next verdicts, read 2026-09-28). The GH200 time for the same request isn't measured yet.
- **Sessions are sparse**: splitting clips at 20-min gaps in `capture_time_utc` gives a median of 1 clip per session and a max of 7 (prod DB, 293 clips, read 2026-09-28). Most 2 h holds will therefore serve few clips. That cost was accepted in Why.
- **Context per node** (DGX spec, 2026-09-28):
  - GH200: vLLM, 180k tokens;
  - violet1 (H100): vLLM AWQ, 150k;
  - violet2 (A100): llama.cpp, **64k**.

  The longest prod clip, 45.5 s, would be 91 frames (~84k tokens) at 2 fps, and none of 293 clips exceeds 60 s; the reanalysis cap is 80 frames (`reanalyze_max_frames`), ≈74k at ≈0.92k tokens/frame, so a clip over 40 s samples below 2 fps. So a reanalysis of a clip longer than ~32 s doesn't fit violet2, while live pass 1 (1 fps, capped at 80 frames by `detect_max_frames`) sends the longest prod clip 46 frames (≈42k tokens), which fits everywhere; a clip over ~65 s would reach violet2's 64k (prod DB, read 2026-09-28).
- **Quality**: kill content agreed on 8 of 10 clips, and the two disagreements split 1–1 against the frames. Ten clips is too few to rank the DGX's NVFP4 quantization against the GH200's AWQ-W4A16 (bench 2026-09-28).
- **Squadcam's per-request ceiling is `dgx_timeout_s` = 600 s** (`config.py:173`), which exceeds the router's 5-min drain margin. DGX verdicts average 96 s and have run up to 565 s; RG requests take 10–20 s, so the drain margin holds (prod DB, read 2026-09-28).
- **Batches**: the one real reanalysis batch was 46 requests on 2026-09-27, averaging 65 s each on the DGX and trickling in over ~4 h of wall time. Imports have come in bursts of 90–141 clips a day. Output is 700–1,826 chars per verdict against `max_tokens` 4096, and none has hit the limit (prod DB, read 2026-09-28).

## Open

- **Does ASR (parakeet) ride the same hold?** Today it's vision only.

## Current contract: router-next

router-next replaced llm-router on 2026-11-18, and its contract is `router_next/README.md` ("Request contract", "Bring-up") and `DESIGN.md` in the router's repo. Squadcam's side: `rg_bringup._call` POSTs `/v1/bringup` with `{"target": SQUADCAM_DGX_MODEL, "mode", "min_ctx", "duration"}` (plus `wait_seconds` in bulk), accepts 200 `serving`, and polls a 202 `starting` answer's `poll` path every 10 s up to `rg_bulk_wait_s`; `backfill_detection` starts only on a `serving` bulk answer and stops on the first clip with a `_CAPACITY_LOST` kind; `detect._ROUTER_CAPACITY_CODES` maps the router's chat refusal codes to the retry-then-Gemini kinds, and anything else is retry-only (`_DGX_RETRY_ONLY`). `X-Router-Lane` is `dgx`, `rg`, or a shared-cluster lane. The two sections below record the llm-router design this todo built against and are superseded.

## Bring-up contract (llm-router, superseded by router-next)

Source: `rg-on-demand.md` on the DGX, Design → "Bring-up (Phase 4)" and "Router: opportunistic routing" (received 2026-09-28).

- **Endpoint**: `POST /v1/rg/bringup` on llm-router (tailnet `:8444`).
- **Request**:
  - `mode`: `warmup` or `bulk` (required);
  - `caller`: `"killfeed"` (required);
  - `family`: `"flash-next"`;
  - `min_ctx`: `128000`;
  - `duration`: `"2h"`;
  - `node`: `"best"`;
  - `wait_seconds`: 60–1800, bulk only.
- **Response**: always HTTP 200 with these fields, each null when unknown:
  - `status`: `ready`, `starting`, or `fallback`;
  - `node`;
  - `ctx_limit`;
  - `hold_ends_at` (UTC, `Z`);
  - `model`: e.g. `rg:flash-next-gh200`, the same value as `X-Router-Model`;
  - `job`;
  - `reason`: one of `none_idle`, `none_with_ctx`, `endpoint_error`, `launch_failed`, `timeout`.
- **Warm-up**: idempotent, with the 30-min renewal window, under the rg-hold ledger flock.
- **Bulk**: never queues. It returns `fallback` within seconds when nothing suitable is idle; otherwise it waits for `ready`. Squadcam's HTTP timeout on this call must exceed `wait_seconds`.
- **Routing**: `auto-vision` goes to a served RG model first when the request fits its `ctx_limit` and image count and the hold has ≥5 min left.
- **Provenance**: the `X-Router-Lane` response header is `rg`, `dgx`, or `dgx-retry`, and `X-Router-Model` names the RG model distinctly.
- **Rollout**: routing ships enabled when the DGX side's Phase 3 deploys, so Squadcam traffic will reach RG holds that anyone launched for serving before Squadcam's own bring-up call exists. The DGX side will message this session (squadcam on the server) when Phase 4 is live.

## Plan

### Phase 1: Shape the bring-up contract with the DGX side

- [x] 1.1 Reply to the DGX session with:
  - Squadcam's worst-case request (frames, prompt tokens, output budget);
  - the per-request timeout;
  - a typical batch's length;
  - the fields Squadcam wants back from bulk: node, context limit, hold end time, and the model id the router will report;
  - the renewal-window dedupe rule, `min_ctx` filtering, and the mid-request-death contract.
- [x] 1.2 Record the endpoint path and schema (see Bring-up contract).

### Phase 2: Build (planned and verified 2026-09-28)

**Design.** Add a new module, `rg_bringup.py`, of about 100 lines. It stands on its own because it is neither detection nor transport. Neither of its calls ever raises: each catches `urllib.error.URLError`, `TimeoutError`, `OSError`, `http.client.HTTPException`, and `ValueError`, unlike `_probe_dgx`, which deliberately lets connection errors propagate.

- `warmup(settings)` POSTs `mode: warmup` and logs the outcome. Its timeout is 75 s, because the router gives its own placement call 60 s: a placement runs the renewal check, an availability ssh, and `rg-hold.sh submit` under a ledger `flock` that can wait up to 120 s (DGX spec, Phase 4 and R5). Only the no-op case, an existing hold with more than 30 min left, returns in well under a second. A client timeout means the outcome is unknown, since the hold may still be placed server-side. It is logged that way, not as a failure. **It runs in a daemon thread** (owner, 2026-09-28). The call returns at once, and at most one warm-up is in flight at a time, guarded by a lock and an in-flight flag. The first clip of a session is only a signal that clips are coming, and the model still has to boot on the GPU after the hold is placed, so no clip should wait on the placement. A blocking call was set aside because it would delay that first clip's verdict by up to ~60 s. Tests call an inline seam (`_warmup_blocking`), or join the returned `Thread`.
- `bulk(settings)` POSTs `mode: bulk` with `wait_seconds` and uses an HTTP timeout of `wait_seconds + 120`. That has to be longer than the router's own `wait_seconds + 90` limit, or Squadcam loses the `reason` field. It logs `status`/`node`/`reason` and returns the parsed response, or None on any error.

Both are inert unless all three hold: `rg_bringup_enabled`, `dgx_configured`, and `dgx_model` is a router alias (`_is_router_alias`). A real model id means the model server directly, which has no router to bring anything up. Warm-up is also skipped while `detect._cooldown_until` is armed, because the router is known to be unreachable then.

- **Module state.** A process-local `_next_warmup_at` is set to now + 5 min after every warm-up or bulk outcome. This keeps a 141-clip import from sending 141 calls and a down or undeployed endpoint from logging on every clip. The module also keeps `_last_ready_hold_end`, the latest `hold_ends_at` seen on any `ready` response, so `backfill_detection` can see renewals that warm-up placed. Tests reset both per test, like `_cooldown_until` (`test_detect.py:76`).
- **What the throttle costs.** A clip that arrives within 5 min of an error makes no reservation attempt, even if a GPU has come free. A renewal also needs a clip to arrive while the hold still has enough time left for a ~6–12 min boot. A late clip only minutes before the drain gets the DGX. Both follow from the sparse sessions the owner accepted.
- **Set aside:** a throttle keyed to `hold_ends_at − 30 min`. It would cache RG state for up to 90 min, so an early owner release or a dead node would leave clips on the DGX with no warm-up until the cache expired.

**Where warm-up fires**, each after the rendition-file check and before ASR or frame sampling, so clips that are about to degrade with `no_clip` or `no_rendition` are skipped:

- `detect_clip`, inside the existing `try`, so its never-raises contract doesn't hang on `warmup` alone;
- `reanalyze_clip`, which has no inert check of its own because every request-creation path is gated on `dgx_configured` (`clip_edit.py:340`, `:381`, `:483`);
- `coop._synthesize_coop_copy`, before its `call_vlm`. Co-op synthesis is a vision call: it sends 3 sampled frames per angle (`coop.py:686-699`). Besides running after detection in the worker, it runs on the owner's Post click with no detection before it (`export_slack.py:1425-1428`).

Together these cover every path that sends clip frames to the VLM: live captures, imports, reconcile retries, reanalyses, co-op synthesis, and `backfill_detection`'s clips. The edit-intent parse is text-only (`edit_intent.py:178-191`) and is skipped.

**Where bulk fires** (llm-router design, superseded; see "Current contract: router-next"): in `backfill_detection.main`, with this order:

1. Query pending clips first; that query moves up from after the guard. If none are pending, exit without calling bulk, so no hold is placed for nothing.
2. Call bulk.
3. While `_last_ready_hold_end − 10 min` is in the future, skip the `vision_resident` guard, both at start and before each clip. The 10 min covers per-clip preparation, meaning ASR and sampling before the POST, the router's 5-min drain, and clock skew. It reads the module state, so a renewal placed by a clip's own warm-up extends the window.
4. While the guard is skipped, read each clip's `detection_json.error` after `detect_clip` and exit 1 on `dgx_no_vision` or `dgx_unreachable`, with a "relaunch once RG or a DGX vision model is serving (self-resuming)" message. `ready` is only a snapshot: an RG node can go unhealthy or be released early. With no DGX vision model resident, the router then 503s, and each clip would reach Gemini through the reconcile's second attempt. Stopping on the first one bounds that leak to one clip.

The guard exists to stop a batch from 503-ing into Gemini when nothing on the DGX can serve vision. It can't see an RG hold, because `vision_resident` counts only the model server-shaped `/v1/models` entries (`detect.py:657-671`) and the router spec doesn't say RG models will appear there. Two alternatives were set aside:

- Guard first, then bulk: a batch could then never run on RG alone.
- Asking the DGX side to list RG models in `/v1/models`: that is a cross-repo dependency this change doesn't need.

Reanalysis has no batch boundary: each `clip_edit_requests` row runs alone in the worker, and the 46 on 2026-09-27 trickled in over ~4 h. So reanalysis relies on per-clip warm-up, and "bulk before a reanalysis batch" is dropped.

**Lane provenance**: `call_vlm` reads `X-Router-Lane` beside `X-Router-Model` on a 200 and records it as `lane`. `detect_clip` and `reanalyze_clip` copy it into `detection_json`, and the rescore's second pass records it as `pass2_lane`.

- A promoted second pass leaves the top-level `lane` describing pass 1, just as the top-level `model` does today (`detect.py:1623-1631`). That model gap is pre-existing and out of scope here.
- `lane` shows `dgx-retry` verdicts and per-host quality. It can't show the accepted RG-to-Gemini leak: a leaked clip timed out, so it got no response and no header, and `lane` is only set on a 200, so a Gemini verdict never carries one. That leak shows up only by time correlation with router logs, which are the source of truth for it.
- Phase 3.3's clips-per-hold count also correlates by time against the DGX side's hold ledger, because the model id `rg:flash-next-gh200` names a profile, not a hold.

**Request size**: the router estimates 1,200 tokens per image plus text and `max_tokens` (DGX spec, Phase 3). That puts a reanalysis at the 80-frame cap (~96k of images, ~110k with text and `max_tokens`) under violet1's 150k. An oversized request just routes to the DGX. Real requests are at most 80 frames (the cap).

**Settings** (`config.py`, beside the DGX block, and documented in `.env.example`'s Detection section): `rg_bringup_enabled` (default False), `rg_bringup_min_ctx` = 128000, `rg_bringup_duration` = "2h", `rg_bringup_timeout_s` = 75, `rg_bulk_wait_s` = 1200. The flag defaults off, like `detect_enabled`, so dev never places a hold. `tests/conftest.py` forces `SQUADCAM_RG_BRINGUP_ENABLED=false`, so a flag exported in a dev shell can't reach a test; it also already blanks `SQUADCAM_DGX_BASE_URL` and switches `env_file` off. The container and the host-run `backfill_detection` read the same repo-root `.env` (`config._ENV_FILE`, the compose service's `env_file:`), so one flag governs both.

**Failure visibility**:
- Every warm-up and bulk outcome logs one line at INFO on success and WARNING otherwise, with `status`, `node`, `reason`, and `hold_ends_at`. A timeout is logged as "outcome unknown".
- A 404 (the endpoint isn't deployed) logs WARNING at most once per 5-min throttle window.
- Backfill prints bulk's outcome and whether it is skipping the guard.

**Edge cases**:
- Response fields can be null or the wrong shape: every field is read defensively, and a malformed body counts as an error.
- `hold_ends_at` is parsed with `datetime.fromisoformat`, which accepts `Z` on Python 3.14. An unparsable value means the guard is not skipped.
- A bulk timeout returns None and the backfill falls back to the guard.

**Checks run while planning (2026-09-28)**:
- The router is up at `:8444`, and `/v1/models` lists the model server's models plus the `auto-*` aliases, with no RG entries.
- `/v1/rg/bringup` currently returns 404, as expected before Phase 4.
- `X-Router-Lane` can't be observed until the DGX side's Phase 3 deploys.

- [x] 2.0 Preflight. The DGX side reported Phase 4 live on 2026-09-29 around 12:15 EDT. **Passed 2026-09-30:** both paths verified live, which unblocks 2.7.
  - **Fallback path: verified.** The live run at 2026-09-29T16:16Z answered in 1.1 s with `{'status': 'fallback', 'node': None, 'ctx_limit': None, 'hold_ends_at': None, 'model': None, 'job': None, 'reason': 'none_idle'}`. That parsed cleanly, logged a WARNING, and placed no hold. It was expected: every node with at least 128k context was busy, violet1 until ~15:20 EDT and the GH200s until ~23:55 and ~06:35 EDT.
  - **Ready path: verified.** At 2026-09-30T07:43:43Z the watcher's bulk call, through Squadcam's own `rg_bringup.bulk`, answered `{"status": "ready", "node": "violet1", "ctx_limit": 150000, "hold_ends_at": "2026-09-30 17:33:04+00:00", "model": "rg:flash-next-h100", "job": "165651", "reason": null}`. The router reused the owner's violet1 hold (D43). Every field parsed to the expected type, and `hold_ends_at` became aware UTC 17:33:04. The router sends `hold_ends_at` with a space separator and `+00:00`, not the `T…Z` form the fallback-era examples showed; `_hold_end` accepts both. The live call didn't exercise the backfill skip, so an offline replay of that exact body through `_call` (urlopen mocked) set `_last_ready_hold_end` to 17:33:04Z and made `backfill_detection._rg_hold_serving()` return True.
  - How the watcher ran (kept for reference). Since 2026-09-29, `scripts/rg-preflight-watch.sh` ran in tmux session `kf-rg-preflight`:
    - It polls the rg-api overview every 5 min, and makes the one bulk call only when a node with at least 128k context is `free`, because each fallback posts to Slack.
    - It gives up after 26 h or 3 lost races.
    - It writes `dev/rg-preflight/result.json` (outcome plus response) and logs to `dev/rg-preflight/watch.log`.
    - The owner decided to wait for a `ready` result here before turning the flag on (2.7).
  - violet2's Flash-Next lane (`flash-next-a100`, V2-06i) allows 65,536 tokens per request: llama.cpp `-np 2 -c 131072` gives each request one 64k slot. It is also not a vision lane (DGX-side D37: image prefill ~381 tok/s, about 3x slower than the DGX), so `auto-vision` never routes there, and `min_ctx` 128000 excludes it anyway. The earlier 16,384 figure came from the retired V2-06c config (`-np 4 -c 65536`). Source: the DGX's `serve/rg/catalog.toml`, read 2026-09-30.
  - Original item: one real `bulk` call, runnable once the DGX side reports Phase 4 live: one real `bulk` call from the server with `duration: "30m"` (the spec's floor) and `wait_seconds: 900`, long enough to see `ready` after a 6–12 min boot. Check that each response field matches the Bring-up contract. The owner approved it on 2026-09-28; it runs as soon as the DGX side reports the router, rg-api and a test hold live. It goes through Squadcam's own code path, run from `backend/`:

  ```bash
  SQUADCAM_RG_BRINGUP_ENABLED=true SQUADCAM_RG_BRINGUP_DURATION=30m SQUADCAM_RG_BULK_WAIT_S=900 uv run python -c "import logging; logging.basicConfig(level=logging.INFO); from squadcam_backend import rg_bringup; from squadcam_backend.config import get_settings; print(rg_bringup.bulk(get_settings()))"
  ```
- [x] 2.1 `config.py` gets the five settings above, `.env.example` gets the five commented `SQUADCAM_RG_*` keys, and `tests/conftest.py` forces the flag off.
- [x] 2.2 `rg_bringup.py`: `warmup` (a daemon thread with a single in-flight guard) and `bulk` (synchronous); the 5-min throttle; `_last_ready_hold_end`; the cooldown skip; logging; and defensive parsing. Template: `asr.py`'s inert gating, and `call_vlm`'s exception set.
- [x] 2.3 Call `warmup` from `detect_clip` (inside its `try`), `reanalyze_clip`, and `coop._synthesize_coop_copy`. Reorder `backfill_detection.main`: query pending clips, call bulk, skip the guard while `_last_ready_hold_end − 10 min` is ahead, and stop on a per-clip `dgx_no_vision` or `dgx_unreachable` during the skip.
- [x] 2.4 `lane` in `call_vlm`, the two copy sites, and rescore `pass2_lane`.
- [x] 2.5 Tests, with urlopen dispatched by URL per `test_detect.py:525-534` and module state reset per test:
  - `tests/test_rg_bringup.py` (new): inert gating and the cooldown skip; one warm-up thread in flight at a time; the throttle for each outcome; a timeout logged as unknown; malformed or null bodies; a 404; the bulk timeout of `wait_seconds + 120`; `_last_ready_hold_end` advancing on a later `ready`.
  - `test_detect.py`: warm-up called once per `detect_clip` and never raising into it; `lane` and `pass2_lane` recorded.
  - `test_backfill_detection.py`: no pending clips means no bulk; `ready` skips the guard; a renewal extends the skip; a `dgx_no_vision` clip during the skip stops the run; bulk fallback keeps the guard.
  - The co-op synth test: warm-up called before `call_vlm`.
- [x] 2.6 `ruff`, `ty`, and `pytest` all pass: 1024 passed and 53 skipped (2026-09-28). Deviations from the design above, as built:
  - The backfill's stop check also reads `fallback_reason`, not just `error`. When the DGX is unreachable and Gemini is configured, `detect_clip` falls back to Gemini on the spot and records `dgx_unreachable` there, so checking `error` alone would miss exactly the leak it exists to stop.
  - Backfill calls `bulk` only when `rg_bringup_enabled` is on and the model is a router alias.
  - `bulk` returns a normalized dict: wrong-shape fields become None, `hold_ends_at` is parsed, and a numeric `job` is kept as text. A `status` outside `ready`/`starting`/`fallback` counts as malformed.
  - Co-op warm-up fires just before frame sampling, which is after every early return.
  - `warmup` and `bulk` refuse a non-http(s) `SQUADCAM_DGX_BASE_URL`, like `call_vlm`.
  - Checked against the live router by 2.0: the response field shapes and `hold_ends_at` parsing both hold. Still not observed: the real `X-Router-Lane` values, which 2.7's first real clip will show.
- [ ] 2.7 After 2.0 passes: set `SQUADCAM_RG_BRINGUP_ENABLED=true` in the live `.env`, restart, and watch one real clip's warm-up log line and `lane`.
  - Flag set and container rebuilt by the owner on 2026-09-30 (up 15:14Z). The rebuild was required: the previous image (built 2026-09-28 19:09Z) predated `3ae6133`, so the flag alone would have done nothing. Still to watch: the first real clip's `rg warmup:` line and its `lane`.

### Phase 3: Measure

- [ ] 3.1 Time the live-path request (pass 1 at 1 fps, capped at `SQUADCAM_DETECT_MAX_FRAMES` = 80 frames; rescore is off by default, D14) on an RG lane against the DGX; the 20.3 s DGX baseline was measured at the old 8 frames. Partial: the auto-editor bench measured the router's `rg` lane at 13.2 s mean / 18.0 s max per pass 1 on the ten labeled clips (`bench-results/auto-editor-boundaries-2026-10-13/README.md`), and 7.7–10.5 s for the story-cut calls; the DGX baseline at 1 fps and 27b-vl at 46 frames are still to be measured.
- [ ] 3.2 Parity run: ≥3 runs per clip per host on ≥20 clips, scored on kill content only. Reuses `scripts/bench_rg_vs_dgx.py`.
- [ ] 3.3 After a week of use, count clips served per hold from `detection_json` and report it to the DGX side for the 2 h default.
