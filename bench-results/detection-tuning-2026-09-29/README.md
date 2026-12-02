# Detection tuning: prompt × effort × model × method (2026-09-29)

Living document, updated as runs land; the Status line says how current it is. Raw rows are the `*.jsonl` files beside this README. Every verdict is graded against the owner's labels in [`fixtures.json`](fixtures.json) by the LLM judge (`scripts/judge_verdicts.py`: Jev typed questions, uncertain answers escalated to Sonnet), whose full table is [`judge/scorecard.md`](judge/scorecard.md).

Not in the tree (`git show 4b37b8c:<path>`): TAKEOVER.md, codec-vs-naive.html, run logs, and the ocr/ crops and per-clip OCR dumps.

**Status (15:18Z, 2026-09-30): all runs finished and judged, including the second DGX window (the DGX's 27B VL build and Swift Flash-Next on seqdelta, plus DGX Flash-Next seqdelta on the 8 added clips). The prod vs cand3/cand4/cand5 prompt bench ran and was judged on 2026-11-01 ([Prompt candidates vs prod](#prompt-candidates-vs-prod-2026-11-01)).**

## Recommendation

- **Live path: keep single-shot scoring, but at 1 fps instead of 8 frames, on a 27B-family model.** Swift1.5 27B on 8 frames matched the owner on 27 of 33 labeled runs (11 clips) and got 297's tank and weapon right every time. The base 27B on 8 frames was 24/24 on the 8 clips it saw. Production today (DGX Flash-Next, 8 frames) is 18/36 on the 12-clip fixture and flips its call between repeats. 1 fps is the knee for both methods (H8), at ~60 s per clip on the violet2 A100.
- **Sequential "codec" narration is the most accurate describer, not yet the best judge.** On the 4 hard clips at 1 fps it was 12/12 with 30 facts correct, 3 wrong, 3 omitted, and a 0.87 vs 0.15 confidence gap, which no other method came close to on order and identity. On the 8 added clips it missed three non-kill highlights (292 animation, 270 physics, 188 bug win) and posted a routine clip (277 at 0.75): 24/36 overall. Its narration is good; its judgment step, the production prompt reading a text log, undervalues moments that aren't kills.
- **On the DGX itself, Swift Flash-Next is the seqdelta model to beat.** On the 4 hard clips at 1 fps it was 12/12 with 30 correct, only **1 wrong**, 5 omitted, and a 0.80 vs 0.13 gap, at 264 s per clip, about the same speed as stock Flash-Next (255 s, 7/12) and 2.4x faster than the DGX's 27B VL build (642 s, 10/12, 31/1/4). It's the only DGX config that gets 297 right in every run. It hasn't seen the 8 added clips, which is where the base 27B's seqdelta fell to 24/36.
- **Reanalysis: sequential delta at 1 fps is the best candidate.** Reanalysis is async, so ~3 min per clip is affordable, and it's where describing the moment correctly matters most. It hasn't been tested with an owner's note yet.
- **Nothing handles non-kill highlights or counts a burst.** 270 (physics), 292 (animation) and 188 (bug win) are missed by every config; 290's 4 kills are counted right only by sequential delta on the DGX (2 of 3 runs each for Flash-Next, Swift Flash-Next and the 27B VL build; the violet2 27B gets it wrong in all 3).
- **Prompt and effort are small levers.** Candidate 2 cut wrong facts; confidence bands backfire; on Flash-Next more effort is slower and no better (`xhigh`: 6/12 at 199 s per clip).

## Before any production change

1. **The DGX's own 27B build is accurate but slow.** The winning 27B runs were the AWQ build on violet2. The DGX's `qwen3.8-27b-vl` (NVFP4, ~12.6 tok/s) ran seqdelta on the 4 hard clips at 10/12, 31/**1**/4, but at 642 s per clip, and it would replace Flash-Next as the resident vision model, which other apps share. Swift Flash-Next matched its facts at 264 s. Neither DGX model has run single-shot at 1 fps.
2. **Non-kill highlights need their own fix,** probably in the judgment prompt (the "What counts" list ranks kills first) rather than in perception.
3. **The recommended combination hasn't run on the full fixture.** Single-shot at 1 fps on a 27B was measured only on the 4 hard clips (12/12 post, 22/8/6 facts); run it on all 12 before switching.
4. **The 12-clip fixture has 3 no-posts,** so precision is still thinly measured.

## Ground truth

- **Fixture:** 12 Battlefield 6 clips labeled by the owner, capped at 12 by the owner ([`fixture-12.md`](fixture-12.md) is the human-readable sheet; [`fixtures.json`](fixtures.json) is the source of truth, 24 facts). 9 posts, 3 no-posts:

| Clip | Post | What matters |
|---|---|---|
| 297 | yes | RPG-7V2 (not the Long-Range Launcher pickup prompt) destroys an M1A2 tank (not an IFV) |
| 294 | **no** | RPG hit on a vehicle, downed, respawns into a UH-79 that's shot down at once, last squad member; no kills |
| 290 | yes | Bradley, then a burst of **4** kills (looks like 5; the kill feed proves 4), objective neutralized |
| 296 | yes | Heli door gunner jumps, lands, then an RPG double and triple kill with a vehicle destroyed |
| 292 | yes | Recorded for a unique animation (non-kill highlight) |
| 289 | yes | Sniper quad kill with a follow-up |
| 242 | yes | Quad kill from a jet, blew up a helicopter |
| 274 | yes | A REDSEC (100-player) win; a kill on an easy ending; high kill score |
| 160 | **no** | A box landed on WolfRunner; funny, but not a clear post |
| 277 | **no** | Quick revives, a payback kill, a grenade; routine |
| 270 | yes | All about the game's crazy physics |
| 188 | yes (hard) | A win through a bug: the player died but wasn't removed, and the other team died to the fire |

- The first 4 are the hard clips from D44 (where the two models disagreed); most results below are on them, 3 repeats each. The other 8 were added mid-run to measure precision and non-kill highlights.

## Hypotheses

| ID | Hypothesis | Test | Status |
|---|---|---|---|
| H1 | Some failures are prompt-fixable | cand1, cand2 vs the production prompt | Partly: cand2 halves wrong facts on the 27B; cand1 regressed |
| H2 | More reasoning effort helps if the budget holds it | none / low / medium / xhigh on Flash-Next | **No.** none ≈ low; medium 6/12 at 127 s; xhigh 6/12 at 199 s |
| H3 | The model matters more than the prompt | Flash-Next vs 27B vs Swift 27B vs Swift Flash-Next vs Gemini | Yes. 8 frames: 27B family ahead, Swift Flash-Next behind. seqdelta: Swift Flash-Next ahead on the hard clips (12/12, 1 wrong fact) |
| H4 | 8 frames over 45 s is too sparse | single-shot at 1 fps | Partly: fixes 297's identities, not 296's order or the count |
| H5 | Separating perception from judgment helps | log-then-judge | Widest confidence gap after seqdelta (0.79 vs 0.10) but omits many facts |
| H6 | Walking frames in order recording only changes fixes order and skipped events | seqdelta | **Yes on the hard clips** (best facts and margin); on the full fixture it misses non-kill highlights and posts one routine clip |
| H7 | Kill-feed OCR can supply counts | OCR on the server CPU | 0 false positives; 290 reads 3 of 4 |
| H8 | Accuracy vs fps has a knee | 0.5 / 1 / 2 fps, seqdelta and single-shot, base 27B | **Yes, at 1 fps** for both methods |

Prior art predicted H6's shape: codec-style captioning improved temporal order far more than counting (CodecCap: +12 vs +1.2 points, after fine-tuning), and zero-shot delta captioning can invent progression (ProgressCaptioner). See Appendix C.

## Results (LLM judge)

**Post** = final `auto_post` agrees with the owner. **Facts** = labeled facts correct / **wrong** / omitted, with wrong kept separate because a wrong claim is worse than a missing one. **Conf** = mean confidence on post clips vs on no-post clips. Wall is per clip.

### The 4 hard clips × 3 repeats

| Config | Post | Facts c/**w**/o | Conf post vs no | Wall |
|---|---|---|---|---|
| **seqdelta, base 27B** | **12/12** | 30/**3**/3 | **0.87 vs 0.15** | 180 s |
| **seqdelta, Swift Flash-Next (DGX)** | **12/12** | 30/**1**/5 | 0.80 vs 0.13 | 264 s |
| seqdelta, DGX 27B VL build | 10/12 | 31/**1**/4 | 0.75 vs 0.22 | 642 s |
| seqdelta, Swift 27B | 11/11 | 24/**6**/3 | 0.75 vs 0.08 | 218 s |
| seqdelta, DGX Flash-Next | 7/12 | 28/**1**/7 | 0.75 vs 0.13 | 255 s |
| log-then-judge, base 27B | 12/12 | 15/**4**/17 | 0.79 vs 0.10 | 33 s |
| single-shot 1 fps, base 27B | 12/12 | 22/**8**/6 | 0.79 vs 0.55 | 59 s |
| single-shot 1 fps, Swift Flash-Next | 9/12 | 27/**5**/4 | 0.77 vs 0.38 | 97 s |
| reanalysis 2 fps, base 27B | 12/12 | 24/**6**/6 | 0.80 vs 0.60 | 94 s |
| 8 frames, base 27B, prod prompt | 12/12 | 18/**6**/12 | 0.74 vs 0.60 | 33 s |
| 8 frames, base 27B, cand2 | 9/12 | 19/**3**/14 | 0.71 vs 0.50 | 37 s |
| 8 frames, base 27B, cand1 | 3/12 | 15/**6**/15 | 0.67 vs 0.55 | 26 s |
| 8 frames, DGX Flash-Next, prod (**production today**) | 6/12 | 14/**4**/18 | 0.66 vs 0.22 | 83 s |
| 8 frames, DGX Flash-Next, thinking off | 7/12 | 14/**2**/20 | 0.69 vs 0.33 | 21 s |
| 8 frames, DGX Flash-Next, effort low, 16k | 8/12 | 16/**6**/14 | 0.71 vs 0.12 | 80 s |
| 8 frames, DGX Flash-Next, effort medium | 6/12 | 15/**5**/16 | 0.68 vs 0.11 | 127 s |
| 8 frames, DGX Flash-Next, cand2 | 8/12 | 17/**4**/15 | 0.74 vs 0.12 | 87 s |
| 8 frames, Swift Flash-Next, prod | 5/12 | 11/**7**/18 | 0.64 vs 0.38 | 50 s |
| 8 frames, Swift Flash-Next, thinking off | 7/12 | 11/**4**/21 | 0.69 vs 0.43 | 23 s |
| 8 frames, Swift Flash-Next, cand2 | 9/12 | 13/**3**/20 | 0.66 vs 0.50 | 59 s |

### fps sweep (H8): base 27B on violet2, 4 hard clips × 3

| Method | fps | Frames / 45 s | Post | Facts c/**w**/o | Conf post vs no | Wall | Calls / clip |
|---|---|---|---|---|---|---|---|
| seqdelta | 0.5 | 23 | 12/12 | 24/**6**/6 | 0.81 vs 0.15 | 76 s | 24 |
| seqdelta | **1** | 46 | **12/12** | **30/3/3** | **0.87 vs 0.15** | 180 s | 47 |
| seqdelta | 2 | 91 | 12/12 | 27/**6**/3 | 0.85 vs 0.20 | 329 s | 92 |
| single-shot | 0.5 | 23 | 9/12 | 20/**4**/11 | 0.77 vs 0.50 | 35 s | 1 |
| single-shot | **1** | 46 | **12/12** | 22/**8**/6 | 0.79 vs 0.55 | 59 s | 1 |
| single-shot | 2 | 91 | 9/12 | 24/**6**/6 | 0.77 vs 0.55 | 104 s | 1 |

2 fps buys nothing over 1 fps for either method at roughly double the cost; 0.5 fps loses facts (seqdelta) or post calls (single-shot).

### The whole 12-clip fixture × 3

Post calls on the 8 clips added mid-run (owner: 292, 289, 242, 274, 270 and 188 post; 160 and 277 no). ✓ = matches the owner in all 3 repeats.

| Config | 292 anim. | 289 | 242 | 274 | 160 no | 277 no | 270 physics | 188 bug win | All 12 clips |
|---|---|---|---|---|---|---|---|---|---|
| seqdelta 1 fps, base 27B | ✗ N 0.60 | ✓ | ✓ | ✓ | ✓ | ✗ Y 0.75 | ✗ N 0.15 | ✗ N 0.05 | 24/36 |
| seqdelta 1 fps, DGX Flash-Next | ✗ N 0.57 | ✓ | ✓ | ✗ N 0.57 | ✓ | ✓ | ✗ N 0.19 | ✗ N 0.07 | 19/36 |
| 8 frames, Swift 27B | ✗ N 0.62 | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ N 0.50 | not run | 27/33 |
| 8 frames, base 27B | ✓ Y 0.72 | ✓ | ✓ | ✓ | not run | not run | not run | not run | 24/24 (8 clips) |
| 8 frames, DGX Flash-Next (production) | ✗ | ✓ | ✓ | ✗ | ✓ | ✓ | ✗ | ✗ | 18/36 |

### Gemini (paid key, full video)

The paid key returns 503 ("high demand") on both flash models, like the free key did earlier today. 6 clip attempts used 11 of the 20 paid calls; 2 answered, both correct (297 post 0.80, 290 post 0.85). The config stopped on its 2-consecutive-failures rule.

### Kill-feed OCR (H7, CPU, 4 fps)

| Clip | Owner | Kill feed | Centre ribbons |
|---|---|---|---|
| 296 | RPG double then triple + vehicle | 3 kills, 43.25–43.75 s | DOUBLE 43.75, 3rd + VEHICLE DESTROYED 44.25 |
| 297 | 1 tank kill | 1 at 42.0 s | KILL 42.0, VEHICLE DESTROYED 42.25 |
| 290 | 4 kills | 3 at 32.0 / 32.5 / 37.75 s | none (ADS, red-tinted screen) |
| 294 | none, +25 vehicle damage | 0 | VEHICLE DAMAGE 20.0 s |

No false positives; ~2.5 min per 45 s clip on the server's i5. Script `scripts/spike_killfeed_ocr.py`, outputs described in [`ocr/README.md`](ocr/README.md).

## Findings

- **Production's `reasoning_effort: low` is what keeps Flash-Next from reasoning at maximum.** The DGX Flash-Next template supports `low`, `medium` and `xhigh`, with **`xhigh` the default** when no effort is sent; `high` is rejected with a 400. On both models, `low` still turns thinking on (the 27B's server default is off).
- **The 27B is deterministic at temperature 0; Flash-Next is not.** Flash-Next flips post calls between repeats of the same clip, which explains much of its disagreement with the owner.
- **Confidence bands in a prompt backfire.** cand1's "single solid kill 0.6–0.75, burst 0.85+ auto_post true" made the 27B say no to everything under 0.85.
- **The live path's 8 frames were a deferred decision that never landed.** On 2026-09-26 the owner measured 8 → 45 → 90 frames at ~45 → ~58 → ~100 s on the DGX and moved reanalysis to 2 fps, but kept live at 8 "as a cost decision" for this todo, where no item existed.
- **Swift1.5 serves fine on this hardware.** Swift 27B (AWQ, no draft) booted in 120 s on violet2 and reads images; Swift Flash-Next NVFP4 booted in 707 s on the DGX's stock sglang with its BF16 MTP draft working and no code changes. The earlier "needs a PLE repack" note was wrong for both engines.
- **The judge is cheap and mostly right.** Jev + Sonnet: 10% of facts escalated to Sonnet, $0.0098 of Jev tokens for 628 facts; it beat the old regex scorer on 66 of 76 disagreements (hand-checked). Sonnet disagreed with itself on ~7% of identical texts.

## Not run

- **Swift Flash-Next seqdelta on the 8 added clips:** the second DGX window (09:40–10:56Z) ran only the 4 hard clips.
- **Swift 27B seqdelta, clip 296 rep 2:** the one missing row of its 12; violet2 has since been released.
- **Swift 27B cand2 and 1 fps single-shot:** lost when hold 165666 ended; not rerun because the base 27B won seqdelta.
- **Gemini beyond 6 attempts:** 503s on both models; 9 paid calls left.
- **Flash-Next `high` effort:** the value doesn't exist on this model (see Findings); `xhigh` was run instead.
- **The base 27B on 8 frames for 160, 277, 270 and 188**, and **Swift 27B on 188:** those clips were added after violet2 moved on.
- **A VLM run fed the OCR kill log:** OCR was spiked, but not wired into a verdict.
- **The DGX's `qwen3.8-27b-vl` build beyond seqdelta:** only seqdelta on the 4 hard clips ran (06:08–08:29Z window); see "Before any production change".

## Prod vs candidate prompt bench (2026-11-01)

The harness was reworked so the production prompt and a candidate can be compared on identical requests; every result above predates it.

- **Prompt sets.** A config's prompt part names a set (`PROMPT_SETS` in `scripts/bench_detection_tuning.py`): `prod` is the app's own `detect.load_prompt` per clip game (battlefield-6.md for BF6, detect.md otherwise), and `cand3` maps BF6 to `prompts/candidates/battlefield-6.cand3.md` and every other game to `detect.cand3.md`. A missing candidate file stops the run before any request.
- **Production parity.** `prepare` builds pass 1 as `detect_clip` does today: `detect_fps` sampling capped at `detect_max_frames` (both read from settings and stored in the payload's `sampling`), the roster context, the clip's HUD facts block whenever it has a HUD record, and the timestamped transcript production stored. Both are frozen into the payload, so prod and cand3 get byte-identical user content. The edit adapter, its `Clip length:` line and `EDIT_MAX_TOKENS` are included exactly when `detect.edit_adapter_on` says production sends them (the server's `.env` sets `KF_AUTO_EDIT_ENABLED=true`, so BF6 gets them there; games with no HUD registry entry never do), so run `prepare` on the server where that `.env` applies; the choice is stored per clip as the payload's `edit_adapter`, and candidate prompts get the same `edit-adapter.md` suffix. The rescore pass runs only when `detect_rescore_threshold` > 0 (default 0, off). Payloads from before this change (v1) are refused.
- **Provenance.** Every row records `run_id`, lane, `model_requested`, `model_answered` (the stream's `model`, i.e. what `auto-vision` resolved to), `prompt_sha256`, `prompt_source`, `payload_sha256`, `sampling` and `game`. A rerun resumes only from rows whose prompt and payload hashes match, and stops rather than append beside rows from a different prompt or payload (`--tag` writes a fresh file).
- **Fixture.** Clips 136 (PEAK, co-op cliff save at ~14 s), 320, 316 (Sam's, as stormiercoast) and 331 were added as posts with owner-confirmed facts only, 13 facts in all (16 clips, 41 facts). Clips may carry an optional `game`, which the judge passes to its grader; clips without it are graded as Battlefield 6, so the original 12 clips' hashes and judged rows are unchanged. On 2026-11-02 the owner's label sheet added 18 previously unposted clips with `expected_post` and the owner's note but no facts (14 highlights; 217, 251, 262 and 283 not), so the fixture is 34 clips with 7 negatives and they count only in `gating`.
- **Gating report.** `judge_verdicts.py gating [--configs ...]` writes `judge/gating.md`: per clip and repeat, `auto_post` vs the owner's label, confidence, and the fact grades, with false positives (every `expected_post: false` clip, at any confidence) totalled and listed apart.

Run from `backend/` on the server, with `KF_DB_PATH` pointed at a `.backup` copy of the live DB:

```
CLIPS=297,294,290,296,292,289,242,274,160,188,277,270,136,320,316,331,153,169,171,175,194,217,219,220,224,225,251,261,262,265,279,283,299,313
uv run python ../scripts/bench_detection_tuning.py prepare --clips $CLIPS
uv run python ../scripts/bench_detection_tuning.py run live.router.prod.prod --clips $CLIPS --reps 3
uv run python ../scripts/bench_detection_tuning.py run live.router.cand3.prod --clips $CLIPS --reps 3
uv run python ../scripts/judge_verdicts.py judge --configs live.router.prod.prod,live.router.cand3.prod
uv run python ../scripts/judge_verdicts.py gating --configs live.router.prod.prod,live.router.cand3.prod
```

## Prompt candidates vs prod, 2026-11-01

**Answer: cand5 is now the production prompt (adopted by Devon on 2026-11-01, after a cross-validation by three peer models).** It posted 75 of 81 highlight runs against prod's 60, and its `auto_post` means what the DM card shows: "ship it" for a clear highlight, "your call" for a borderline one, which still reaches the owner. The other configs:
- **cand4** posted the most highlights, 80 of 81, but its `auto_post` is true on 95 of 98 answered verdicts. On the card that reads "ship it" on nearly every clip.
- **cand3** (the first candidate) flagged the fewest duds: 8 of 21 negative runs.

The false-positive differences between configs (8–15 of 21) are within noise on 7 negative clips. What decides whether cand5 is right is the live click rate by card label, plus more owner-labeled negatives, not another run of this fixture.

All four configs ran on the server on 2026-11-01 (19:24–21:09 PST) from the commands above, against a `.backup` of the live DB taken at 19:22. They used the same 34 prepared payloads (byte-identical user content), with the edit adapter on the 29 BF6 payloads as production sends it. Raw rows are `live.router.{prod.prod,cand3.prod,cand4.prod,cand5.prod}.jsonl`, and the per-rep grades are [`judge/gating.md`](judge/gating.md).

### The candidates

- **cand3:** categories are peers, any one is enough and no kill is needed (see the 4.3 todo).
- **cand4** is cand3 plus four changes:
  - **Recall-first prior:** cand3's "a nothing-clip promoted is costlier than a miss" becomes "a missed highlight costs more than flagging a dud", matching the 2026-11-02 policy.
  - **Squad outcomes count while the owner is dead or spectating:** this covers a squad win, a wipe, or a glitch that decides the result, and the "Empty" line no longer rejects every spectated win.
  - **Decide once:** being torn is itself the answer, a middling confidence.
  - **Counts and vehicle classes only from evidence:** a banner, the HUD events, or the listed kill-confirms; otherwise "multiple".

  `auto_post` is redefined as "would the owner plausibly want to post this".
- **cand5** is cand4 with `auto_post` as "would the DM card say *ship it*": true for a clear highlight the owner would likely post as is, false for borderline, which the card shows as "your call".

The files are `prompts/candidates/{battlefield-6,detect}.cand{3,4,5}.md`, and each is a small diff of the one before.

### Totals

| | prod | cand3 | cand4 | cand5 |
|---|---|---|---|---|
| Recall: highlight runs posted / 81 | 60 (74%) | 67 (83%) | **80 (99%)** | 75 (93%) |
| Highlight clips posted in all 3 repeats / 27 | 11 | 19 | **26** | 23 |
| False positives / 21 negative runs | 11 | **8** | 15 | 13 |
| `auto_post` true / answered runs | 71/91 | 75/95 | 95/98 | 88/99 |
| Confidence ranks highlights over duds (AUC) | 0.75 | 0.78 | **0.80** | 0.78 |
| At confidence ≥ 0.75: highlight runs / negative runs | 40 / 5 | 50 / 5 | 42 / 4 | 45 / 4 |
| Clips whose call flips across repeats | 9 | 6 | **0** | 5 |
| No verdict (`finish: length`) / 102 | 11 | 7 | 4 | **3** |
| Facts, 16 fact clips: correct / **wrong** / omitted | 74 / **4** / 29 | 77 / **8** / 33 | 79 / **5** / 36 | 79 / **6** / 31 |
| Median latency | 13.0 s | 12.3 s | 12.0 s | 12.5 s |

False positives by clip (posted out of 3):

| Negative clip | prod | cand3 | cand4 | cand5 |
|---|---|---|---|---|
| 294 | 1 | 1 | 3 | 0 |
| 160 (box lands on owner) | 0 | 0 | 3 | 3 |
| 277 (routine revives) | 2 | 2 | 2 | 2 |
| 217 | 3 | 1 | 3 | 3 |
| 251 | 2 | 0 | 1 | 2 |
| 262 (Chained Wheels) | 0 | 1 | 0 | 1 |
| 283 (rifle kills a heli) | 3 | 3 | 3 | 2 |

The duds the candidates flag sit at 0.55–0.85 confidence, inside the highlights' range. These counts can't rank the prompts on precision:
- **False positives:** a paired sign test over the 7 negative clips gives p = 1.0 for every pair of configs. A clip bootstrap puts cand4's false-positive rate minus prod's at −0.10 to +0.52.
- **Confidence ranking:** run-level AUC is 0.75–0.80 under every prompt, but the bootstrap interval on the cand4 − prod difference is about −0.06 to +0.16. The data shows neither a better nor a worse ranking.
- **Recall is the measured difference:** cand4 beat prod on 15 highlight clips and lost none (p ≈ 0.0001). cand3 against prod is not established (10 better, 4 worse, p ≈ 0.18).

Only two negatives carry owner notes that call them borderline (160 "not a clear post", 277 "probably wouldn't post"). The rest are a bare "post no", and three of them (217, 251, 283) were labeled by Devon for Sam. The fixture is 27 highlights to 7 negatives, so the `auto_post` rates above are higher than live traffic would show. In production `auto_post` is already true on about 70% of verdicts.

Wrong facts:
- **prod:** 290 kill count ×2, 316 ×1, 331 ×1.
- **cand3:** 290 ×3, 297 target ×2 (an IFV, not the tank), 316 ×1, 331 ×2.
- **cand4:** 290 ×3, 297 target ×1, 136 save time ×1.
- **cand5:** 290 ×3, 316 ×1, 331 ×1, 136 ×1.

Differences of 4–8 wrong facts are within the judge's own noise. The counting rule is not shown to help: cand5 carries it and still miscounts 316/331 twice. 290's 4 kills are counted right once (prod r1) and undercounted in nearly every other answered run.

### Named clips: highlight runs posted out of 3

A `t` marks repeats with no verdict. The first table is 4.3's list of highlights that aren't a kill (320's is two kills). The second is clips the owners kept for a kill: 313 for a knife kill, 169 and 175 for two quick kills. A post call is not the same as finding the moment: every config posts 292 without ever describing its animation (the judge marks `unique_animation` omitted in all runs).

| 4.3 highlight | prod | cand3 | cand4 | cand5 |
|---|---|---|---|---|
| 292 animation | 2 (1t) | 3 | 3 | 3 |
| 270 physics | 1 | 2 | **3** | 0 |
| 188 bug win, spectated | 1 | 0 (1t) | **3** | **3** |
| 274 REDSEC win | 2 (1t) | 3 | 3 | 3 |
| 136 PEAK save | 1 | 3 | 3 | 3 |
| 320 | 2 | 3 | 3 | 3 |
| 153 Chained Together | 3 | 3 | 3 | 3 |
| 279 revive comedy | 1 (1t) | 0 | **3** | 2 |
| 261 Chained Wheels | 3 | 3 | 3 | 3 |
| 265 Chained Wheels | 2 | 3 | 3 | 2 |
| **Total / 30** | 18 | 23 | **30** | 25 |

| Kill-led highlight | prod | cand3 | cand4 | cand5 |
|---|---|---|---|---|
| 169 | 3 | 3 | 3 | 3 |
| 171 | 3 | 3 | 3 | 3 |
| 175 | 2 (1t) | 2 (1t) | 3 | 3 |
| 220 | 2 (1t) | 3 | 3 | 3 |
| 313 knife kill | 1 | 1 | **3** | **3** |
| **Total / 15** | 11 | 12 | **15** | **15** |

Three clips explain the differences between candidates:
- **188:** the spectating rule did what it was for. cand4 and cand5 post the glitch win in every repeat, where cand3 held it because "the owner did nothing toward it".
- **270:** cand5's loss. It sees "a fun 'only in Battlefield' physics moment" and still says "your call" (0.20–0.55), because a mild physics gag isn't a *clear* highlight. That's the cost of tying `auto_post` to "ship it": the clips this work set out to catch are exactly the borderline-looking ones.
- **160:** cand4 and cand5 now flag it 3/3, as a squad completing the hack objective with a RECON EXPERT badge. No run in any config mentions the box landing on the owner, which is why the clip was saved. So the squad-outcome rule produces this false positive for a reason the owner never gave. That rule rests on one clip (188), and in production it will flag completed objectives and squad wins the owner watched while dead.

### Provenance

- **Model:** all 408 rows were answered by `swift-flash-next-vllm` on router lane `rg` (`X-Router-Model: rg:swift-gh200-e68efc6-awqidx`), so the resident model did not change across the four runs. This is the a shared GPU cluster Swift Flash-Next, not the DGX's own `qwen38-flash-next-nvfp4-mtp`.
- **Runs:**
  - prod: `20261102T032425Z-5accea`.
  - cand3: `20261102T034832Z-3fd640` (61 rows) plus its resume `20261102T040319Z-7cbd43` (41 rows), with identical prompt and payload hashes.
  - cand4: `20261102T042330Z-b03c67`.
  - cand5: `20261102T044700Z-e7db15`.
- **Payloads:** 46 frames at 1 fps for a 45 s clip, prompts of 15–45k tokens. 4 clips carry a HUD facts block and 24 a transcript, as production stored them.
- **Parity gaps with production:**
  - **Temperature:** the bench sends temperature 0, production 0.2 (`detect.build_vlm_payload`), so flips are measured in a less random regime than live.
  - **Retry:** production retries a truncated adapter call without the adapter, which the bench doesn't replay.
- **Scoring defect:** cand3 clip 277 rep 0 returned a JSON object with only `noticed`. `validate_verdict` filled the missing fields, so it scored as a "no" at 0.00 rather than as a failed verdict. Excluding it changes cand3's flips from 6 to 5 and its AUC from 0.78 to 0.77.

Harness changes in `scripts/bench_detection_tuning.py`, so a run can go unattended:
- A request that gets no answer (HTTP error, connection drop, timeout) is retried with backoff for up to an hour and never written as a row, because a written row counts as done on resume. It never fired.
- A config stops after more than 3 consecutive bad outputs instead of 2, because truncation ran at ~10% for prod on this lane.
- `cand4` and `cand5` were added to `PROMPT_SETS`.

### Truncation is a reasoning loop, not a short budget

Every `finish: length` row ended with 25–47k characters of reasoning and no JSON at `EDIT_MAX_TOKENS` (10,240). The budget isn't bound by context: these vision lanes report 262,144 tokens (`nemotron-3.5-super-vl` reports 131,072) and prompts here ran 15–45k. To test it, 7 truncated payloads (prod 292, 274, 251, 279; cand3 188, 225, 224) were sent again with a 32k budget:
- 6 finished normally in 1.2–3.9k completion tokens.
- 225 finished at 8.9k after repeating the same four sentences about 60 times ("But is this really a highlight? … Let me reconsider."), then answered "no, 0.25" on a labeled highlight.

All 7 finished under the original cap, so the evidence shows truncation is nondeterministic and that at least one run looped. It does not show whether a bigger cap helps; that needs a re-send at the same 10,240 cap as a control. The "decide once" line coincides with fewer truncations (prod 11, cand3 7, cand4 4, cand5 3 of 102; Fisher p ≈ 0.10 and 0.05 against prod), which suggests it helps but doesn't show it. In production a truncated adapter call is retried once without the edit adapter (`_retry_without_adapter`), which the harness doesn't replay. None of the 31 live verdicts that record a lane (clips 303–334) shows a `proposal_retry` yet.

### Recommendation and cross-validation

cand5 is the production prompt. Three peer reviews (codex `gpt-6-astra`, gemini `gemini-4-argon`, claude `fable`, all given the prompts, raw rows, fixture and this write-up) reproduced every total above. All three rejected the first recommendation here: cand4, with the card's "ship it" taken from confidence ≥ 0.75. That rule puts "ship it" on 42 of 81 highlight runs, fewer than prod's own boolean (60), and on 8 of 30 named non-kill runs. cand5 was chosen over cand4 for four reasons:
- **The card reads right without a code change.** cand5's `auto_post` is the card's "ship it" by definition.
- **The two candidates rank clips the same way by confidence.** At a 0.6 threshold both give 76 of 81 highlight runs.
- **It holds back 294,** the one negative with a written owner explanation; cand4 flags it 3/3.
- **It has the fewest truncations,** 3 of 102.

It still posts 75 of 81 highlight runs against prod's 60.

What ends this work is live evidence and labels, not more runs of this fixture. Two candidates were written after studying its failures, so another round risks fitting it.
- **Live click rate by card label:** the owner's Post click is already recorded as an `exports` row (`target='slack'`, `status='POSTED'`). Compare it against the card label and confidence for verdicts made by cand5. Before cand5, 25 of the 38 posted clips carried `auto_post` true.
- **Labels from the clip owners:** Sam labels 283, 217 and 251 directly. Every config posts 283 in every repeat, and every reading of it is the same rifle-vs-helicopter play. Then add more owner-labeled negatives (4.4).
- **Known false-positive class:** the squad-outcome rule (from 188 alone) flags completed objectives and squad wins the owner watched while dead (160). Narrow it to "a glitch or oddity that decides the result" if the live clicks show those cards being skipped.

Everything here comes from one model (RG Swift Flash-Next) on one lane at 3 repeats.

## Appendix A: setup

- **Requests:** built with the app's own code (`detect.sample_frames`, `sample_frames_dense`, `build_messages`, `build_vlm_payload`, `build_roster_context`) by `scripts/bench_detection_tuning.py prepare`. Live bodies land in `/tmp/kf-bench-payloads/live_<clip>.json` and 2 fps bodies in `clip_<id>.json` (ephemeral; rebuild with `prepare`). Temperature 0 on every request.
- **Effort settings:** `prod` = production body unchanged (`reasoning_effort: low`); `none` = `enable_thinking: false`; `low|medium|xhigh` = thinking on at that effort with `max_tokens` 16384.
- **Rescore:** run only when production would (pass 1 `auto_post` false and confidence < 0.5), with `maybe_rescore`'s promote-only rule.
- **Lanes:** `dgx-flash` = the model server directly with the resident model (each request checks residency, so the bench never triggers a swap); `v2-27b` / `v2-swift27b` = violet2 A100 via terminal `rg.sh up --jobid` on `:8445`; `dgx-swiftfn` = Swift Flash-Next in a campaign container on DGX loopback `:30022` during the production window; `gemini-paid` = the app's `call_gemini_vlm` with only the paid key and temperature 0.
- **Spike driver:** `scripts/spike_sequential_narration.py`. Frames are the 2 fps reanalysis frames subsampled by `--fps` (0.5 / 1 / 2 → 23 / 46 / 91 frames per 45 s clip). seqdelta shows the previous and current frame plus the running log, thinking off, ≤600 tokens per step; the judge step is the production prompt plus an adapter saying it gets a log, not frames.
- **Stop rules:** a config stops after more than 3 consecutive failed or truncated outputs; paid Gemini calls are capped at 20 in code.

## Appendix B: judging

`scripts/judge_verdicts.py` grades only what a verdict shows (title, reason, caption, tags, segments), never images or clips. One Jev request per verdict asks all of that clip's facts as typed Choice/Noul questions with a "not mentioned" option; answers are banded (Noul 0.30–0.70 uncertain; Choice accepted at top ≥0.85 and margin ≥0.5) and uncertain ones go to Sonnet. Rows are stamped with the fixtures and rubric hashes. The design is borrowed from `llm-bench/vision_test` (see `research/llm-bench-inspiration.md`). The original regex scorer in `bench_detection_tuning.py` is kept only for comparison (`judge_verdicts.py compare`).

## Appendix C: research briefs

In [`research/`](research/): `local-evidence.md`, `web-prior-art.md`, `gemini-grounded.md`, `swift-flash-next-local.md`, `swift-flash-next-grounded.md`, `llm-bench-inspiration.md`.

## Appendix D: GPU changes

See [`swap-log.md`](swap-log.md). violet2 ran the base 27B (22:10Z), then Swift 27B (00:39Z) on hold 165666, and the base 27B again on the owner's follow-on hold 165679 (from 02:13Z). The DGX's production Flash-Next was down 23:40–00:55Z for the Swift Flash-Next window; no live clips arrived in it. Each violet2 swap leaves rg-api's registry naming `flash-next-a100`, the auto-text 404 risk the owner accepted.

## Appendix E: excluded rows

In [`excluded/`](excluded/): one Flash-Next medium row cut by a deliberate the model server restart (~22:28Z); two Flash-Next `high` rows rejected with a 400 (unsupported value); Swift 27B rows written after hold 165666's server stopped at 01:52Z. None is a model result.

## Appendix F: owner labels given during the run

- 289: "a sniper quad kill with a follow up, that was great, good post".
- 242: "we were in a jet and blew up a heli".
- 274: "any win in redsec (100 players) is worth posting, and getting the kill on a relatively easy and stress free ending is a bonus with the high kill score".
- 160: "recorded because a box landed on top of me (wolfrunner) and that was funny. not a clear post though".
- 277: "quick revives and a clean payback kill plus a grenade. probably wouldn't post this one".
- 270: "all about the crazy physics of the game" (post: yes).
- 188: "a win that happened because of a bug ... they won because the other team died to the fire. so yes post because it's a bug, but this one is really hard".
- 290: "4 actual kills. it looks like 5 but the kill feed proves it's 4".
