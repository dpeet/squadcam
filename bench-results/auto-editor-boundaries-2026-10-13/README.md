# Auto-editor boundary bench — 2026-10-13

Raw rows (raw_*.jsonl), score outputs (score_*.txt), stored_segments.txt and facts_patch_banners.json are not in the tree; recover them with git show 4b37b8c:bench-results/auto-editor-boundaries-2026-10-13/<file>. score.py scores a raw_<variant>.jsonl placed here.

**Result: no variant is safe to auto-trim on.** Asked for `keep_start`/`keep_end` plus `sure`/`torn` on top of the production BF6 prompt, the VLM placed `keep_start` inside the acceptable window in 21 of 36 parsed calls at 1 fps (58%, head-boundary hits), and both boundaries (start in the window and `keep_end` not cutting the tail) in 17 of 36 (47%). It made confident catastrophic cuts (`sure`, start past the story's start) in 6 of 36 parsed calls, and `torn` never fired on a catastrophic cut. The failures are perception and story judgment (309's C4 trap kills read as sniper kills; 296's door-gunning kept as "the approach"), not frame density: a 2.5 fps re-look around the first answer moved almost nothing. Feeds `docs/todo/auto-editor.md`.

## Setup

- 10 clips, ground truth in [`labels.json`](../../backend/tests/fixtures/auto_edit/labels.json) (Devon's calls for 294, 296, 303, 306, 308, 309; the junk rule for 307; reviewer-only for 300–305; 300/301 omitted as ambiguous). Label content never entered a prompt. 294's `start_ok` is 32.0–37.5 (Devon, 2026-10-14: a cut at 32 "is probably just as good as 34"; it was 34.0); every table here is re-scored on the new bound, and no earlier `keep_start` fell in 32–34, so no earlier count moved.
- Model: router `auto-vision`, served by `rg:flash-next-gh200` (lane `rg`) with `swift-flash-next-vllm` resident. NOT production's usual `qwen38-flash-next`. Direct router POST, Gemini keys blanked, no fallback path. DB reads from a `.backup` copy.
- Prompt: production `prompts/battlefield-6.md` + `edit_block.md` (the editor's rules, no clip specifics). Every variant also got `Clip length: N.Ns.` in the user context.
- Variants: **A** production sampling (8 frames, 2 reps); **B** ~1 fps (20/45 frames, 4 reps); **B0** B's frames with the production prompt only (truncation control); **C** 2.5 fps in ±6 s around B's `keep_start` with `refine_block.md` (2 reps).
- `max_tokens` 4096 (production) for all.

## Numbers (re-scored with `python3 -I score.py A B C`)

| Variant | Scored | Head hit | Full-span hit | Conservative | Catastrophic | Tail cut | torn | Truncated | Mean latency |
|---|---|---|---|---|---|---|---|---|---|
| A (8 frames) | 19/20 | 10 | 8 | 7 | 2 | 4 | 4 | 1 malformed | 10.4 s |
| B (1 fps) | 36/40 | 21 | 17 | 9 | 6 | 5 | 4 | 4 (`length`) | 16.6 s |
| C (refine) | 17/18 | 8 | 8 | 6 | 3 | — | — | 1 | 11.4 s |
| AF (8 frames + facts, 6144) | 20/20 | 11 | 10 | 7 | 2 | 2 | 0 | 0 (`length`) | 36.1 s (mixed lanes) |
| AF1 (1 fps + facts, 6144), 4 reps | 39/40 | 26 | 18 | 7 | 6 (5 `sure`) | 9 | 4 | 0 (`length`), 1 no edit keys | 15.7 s (`rg` lane) |

- Head hit is `score.py`'s `hit`: `keep_start` inside `start_ok`, whatever `keep_end` does. Full-span hit also requires `keep_end` >= `end_min` (no `+tail-cut`).
- B `keep_start` spread across reps: mean 8.9 s, max 38 s (294: 0–38; 296: 17–38; 304: 0–19).
- Two of B's 6 catastrophic calls are 294 at 38.0 against a 37.5 bound: the heli fireball shows at ~36.7 s and flames at ~38.3 s, so 38.0 trims the setup's first second. A near miss, kept as catastrophic.
- Truncation: B0 had 0/20 `finish_reason=length` (completion mean 2,169), B had 4/40 (mean 2,916). The edit keys add reasoning load; shipping them needs a higher `max_tokens`.

## Variant AF — the auto-editor gate 2.0 (2026-10-14)

AF is production's adapter'd call: 8 frames, `prompts/battlefield-6.md` + `prompts/edit-adapter.md` via `detect.load_prompt`, `Clip length` plus the HUD facts block (`hud.timeline.facts_block` over `../hud-timeline-spike-2026-10-13/logs/<clip>_4fps_events.jsonl`, owner tag from the DB, no icon classes or card fields) in the user context, explicit `max_tokens` 6144, 2 reps. All ten clips had facts (`had_facts` true on every row in `raw_AF.jsonl`). Scores in `score_AF.txt` (`python3 -I score.py A AF`; A re-scores as 10/20 here because its malformed 307 r1 now counts as NO-KS).

- **Lane confound:** 294, 296, 306, 307, 308, 309 ran first (00:35–00:51) on the router's `dgx` lane, served by `swift-flash-next-vllm`; 302–305 ran later (07:01–07:03) on the `rg` lane, served by `rg:flash-next-gh200`, the model A ran on. Latency is therefore mixed (dgx rows 42.8–66.4 s, rg rows 7.7–10.5 s), and the two halves are not from one model.
- 11/20 head hits vs A's 10 (full-span 10 vs 8); 2 `sure` catastrophic vs A's 2; 0/20 truncated (completion mean 1,741, max 2,078); `torn` never fired.
- Both catastrophic cuts are 303, the tank-drive clip Devon wants kept whole (`start_ok` 0–1.5): `keep_start` 14.0 and 2.0, both `sure`. Its facts list only other players' kill-feed lines from 16.25 s and the owner's kill at 33.5 s, nothing in the 0–16 s drive, so r1 read the drive as lead-in and cut it ("the payoff is the OBJECTIVE ARMED banner"). Without facts (dgx lane, `raw_AF_nofacts.jsonl`) 303 scored 0.0 hit and 2.0 catastrophic; the two runs differ in lane and model as well as in the facts, so the pair does not show what the facts did.
- 302, 304, 305 hit both reps with facts, as they did without.
- 307 hit both reps (16.0/16.25) and 309 kept the C4 walk both reps, where A missed 307 twice (NO-KS, then a `sure` 17.0) and cut 309 once. These AF rows ran on the `dgx` lane (`swift-flash-next-vllm`) at `max_tokens` 6144 while A ran on `rg:flash-next-gh200` at 4096, and no no-facts run covers 307 or 309, so the change is not attributable to the facts.
- Unchanged failures: 296 keeps the door-gunning (16.5 both), 294 reads `empty` (0 both), 308 keeps the jet cruise, 306 cuts its tail at 42 (both reps).
- Gate verdict: **not cleared** (it requires beating A's 10/20 with zero `sure` catastrophic cuts). The owner turned `KF_AUTO_EDIT_PROPOSALS` on by default regardless (D8, 2026-10-14), because a human approves every proposal and the video is kept either way.

## Variant AF1 — AF at production's 1 fps (2026-10-14)

AF1 is AF with pass-1 frames from `detect.frames_for_rate` over `detect_fps` 1.0 (46 frames on a 45 s clip, 20–21 on a 20 s one), after production moved to 1 fps. Same prompt, adapter, facts (all 20 rows `had_facts`) and 6144 budget, 2 reps (topped up to 4 on 2026-10-14, see the story-cut section; the bullets below are the first 2 reps). Every row ran on one lane: `rg`, served by `rg:flash-next-gh200`, the model A ran on, so AF1 vs A differs only in frames, facts and budget. Scores in `score_AF1.txt` (`python3 -I score.py A AF AF1`).

- 13/20 head hits vs AF's 11 and A's 10, but only 8 full-span hits (AF 10, A 8): 6 tail cuts, mostly `keep_end` 1–5 s short of the end (305 at 44.0 both reps, 306 at 40–41, 307 r2 at 40.0, 308 r2 at 18.5).
- 3 catastrophic, 2 of them `sure`: 303 r2 at 25.0 (the tank drive Devon keeps whole; r1 kept it, `torn`) and 304 r1 at 24.0 (the "two comparable moments" rule again; r2 kept whole). The third is 294 r2 at 38.0, `torn`, the same 0.5 s near miss B made. So zero-`sure` is not met here either.
- Improvements over AF: 296 hit both reps at 37.0 (AF kept the door-gunning at 16.5 both reps); 294 r1 now cuts to 16.2 (conservative) instead of reading `empty`.
- Spread across reps rose (mean 8.2 s, max 25.0 s; AF 3.2 s / 20.0 s): 294, 303 and 304 each flipped between a whole-clip keep and a deep cut.
- Budget: no `length` finish, but 303 r1 used 6,134 of the 6,144 completion tokens (5,313 reasoning), 10 short of truncation; completion mean 2,618. 309 r2 answered (`stop`) with only a `noticed` key, no verdict or edit keys (scored NO-KS).
- Latency mean 15.7 s, max 35.5 s; prompt tokens 44.4–44.9k on a 45 s clip, 21.1–22.1k on a 20 s one.

## Production pass 1: 1 fps vs 8 frames (2026-10-14)

`detect.detect_clip` run end to end on the same ten clips against a scratch `.backup` (renditions and posters copied to scratch; Gemini, Slack and ASR blank; no HUD facts, no edit adapter, `max_tokens` 4096, as production runs today), once at HEAD's 8 frames and once at `KF_DETECT_FPS=1.0`. One rep each; all 20 calls on lane `rg`, `rg:flash-next-gh200`.

| | Pass-1 latency mean / max | Wall incl. rescore mean / max | Prompt tokens mean / max | Completion mean / max | `length` | Rescore triggered (promoted) |
|---|---|---|---|---|---|---|
| 8 frames | 8.7 / 10.3 s | 14.3 / 25.9 s | 9,718 / 9,719 | 1,646 / 2,120 | 0/10 | 3 (1) |
| 1 fps | 13.2 / 18.0 s | 16.4 / 27.5 s | 36,949 / 43,759 | 1,981 / 2,787 | 0/10 | 1 (0) |

- ~896 prompt tokens per frame on this lane (43,759 at 46 frames vs 9,719 at 8; 21,358 at 21 vs 9,716), plus ~2.6k of prompt text.
- Verdicts: every title changed (titles also vary between reps of one config, so that alone means little). Confidence rose on 6 clips (303 0.62→0.78, 306 0.00→0.62, 307 0.82→0.90, 308 0.72→0.78, 309 0.62→0.86, 304 0.70→0.82), held on 3 (294 0.15, 296 0.78, 302 0.74) and fell on 305 (0.90→0.86). `auto_post` flipped to true on 303, 309 and 304; 306's 8-frame verdict was an empty no-post with no segments, its 1 fps one "Two Revives, One Avenger Kill". 296's 0.78 at 8 frames needed a promoted rescore; 1 fps reached it in pass 1.
- `best_frame_ts` moved 0.3–2.1 s on eight clips, 8.1 s on 304 (36.8→44.9), and 306 gained one (38.9).
- One rep per config, so these are directions, not rates.

## Story-cut catastrophic cuts: diagnosis and candidates (2026-10-14)

**Result: most catastrophic cuts come from the adapter's wording, and candidate G fixes most of them; 294 and 309 need information the model doesn't get.** At 1 fps with facts, G made 3 catastrophic cuts in 80 calls (2 `sure`) against production's adapter's 11 (10 `sure`) at the same 80 calls (sure-catastrophic one-sided Fisher p = 0.016), with as many head hits (51 vs 50) and more full-span hits (47 vs 39). The cost is 296: G keeps its heli ride (`keep_start` 11.25, the deploy start, conservative) where production's adapter hit it 6 of 8 times.

All rows: AF1 setup (46/20 frames at 1 fps, `battlefield-6.md` + adapter, HUD facts from the spike's 4 fps logs, owner tag), DGX router `auto-vision`, every row on lane `rg` served by `rg:flash-next-gh200`, Gemini/Slack/ASR blank, scratch `.backup` DB, serial. `max_tokens` is pinned per run (`--max-tokens`, recorded in each row since the pin): `-10k` variants ran at 10240, production's budget from commit `b8a7dc5`, and the others at 6144. `raw_AF1.jsonl` and `raw_AF1-G.jsonl` predate the pin and carry no `max_tokens` field; both processes started before `detect.py`'s budget edit was written (10:52:45), so they ran at 6144. No row in any run hit `length` (max completion 6,134 at 6144, in AF1 r1's 303, and 5,019 at 10240), so the budget did not bind and the two budgets pool. Scores: `score_storycut.txt` (`python3 -I score.py AF1 AF1-10k AF1-G AF1-G-10k AF1-G2 AF1-G2-10k AF1-G3 AF1-GI AF1-I AF1-GD`).

| Variant | Adapter / inputs | Budget | Calls | Head hit | Full-span | Conservative | Catastrophic (`sure`) | Tail cut | torn |
|---|---|---|---|---|---|---|---|---|---|
| AF1 | production `edit-adapter.md` | 6144 | 40 | 26 | 18 | 7 | 6 (5) | 9 | 4 |
| AF1-10k | production | 10240 | 40 | 24 | 21 | 11 | 5 (5) | 8 | 4 |
| **AF1-G** | `edit-adapter.md` (the shipped prompt, identical to the bench candidate G) | 6144 | 40 | 27 | 24 | 13 | 0 (0) | 4 | 5 |
| **AF1-G-10k** | G | 10240 | 40 | 24 | 23 | 13 | 3 (2) | 4 | 2 |
| AF1-G2 | G minus the approach sentence (`edit-adapter.g2.md`) | 6144 | 40 | 28 | 24 | 11 | 1 (1) | 5 | 0 |
| AF1-G2-10k | G2 | 10240 | 40 | 21 | 20 | 15 | 4 (4) | 4 | 3 |
| AF1-G3 | G2 with the deploy clause scoped to spawn stories (`edit-adapter.g3.md`) | 6144 | 40 | 27 | 24 | 9 | 3 (1) | 4 | 5 |
| AF1-GI | G + banner stub facts (ablation), 294 and 303 only | 6144 | 12 | 6 | 6 | 2 | 4 (0) | 0 | 7 |
| AF1-I | production + banner stub facts (ablation), 294 and 303 only | 6144 | 12 | 4 | 4 | 2 | 6 (3) | 0 | 4 |
| AF1-GD | G3 + 4 fps for 2 s after each deploy end (ablation), 294, 296, 307 | 6144 | 12 | 6 | 5 | 6 | 0 (0) | 1 | 1 |

AF1 has one NO-KS row (309 r2) and AF1-G3 one (309 r1), counted in Calls. Per clip, catastrophic cuts over all reps: 303 AF1 2/8, G 0/8, G2 3/8, G3 0/4; 304 AF1 3/8, every G-family run 0/20; 309 AF1 3/8, G 1/8, G2 2/8, G3 1/4; 294 AF1 2/8, G 2/8, G2 0/8, G3 2/4; 307 AF1 1/8 (17.0 against 16.5), G-family 0/20.

### Why each catastrophic case cut the story

- **303 (tank drive, Devon: keep whole).** AF1 r2 cut at 25.0, `sure`, while its own `story` line said "pushes through terrain to objective B" and its notes logged the B marker closing from 68 m to 10 m: it judged the drive's 9–26 s foliage stretch as travel. The adapter's "cut … cruising or travel before a target exists" is the trigger, because a drive at an objective already in view reads to it as travel. The facts list nothing before 33.5 s, but the frames carried the stakes (the B marker and the OBJECTIVE ARMED banner are in its notes), so this is a prompt cause. Adding the objective as facts did not fix it (production + banner stub: 2/6 catastrophic, both `sure`). G2's 3/8 at 303 against G's 0/8 and G3's 0/4 says G's approach sentence ("a drive, flight or push toward the objective … stays") is the likeliest single fix, but 4 reps per arm can't separate it from G's story-consistency line.
- **304 (opens hot, triple kill; reviewer label).** AF1 cut at 24.0 three times, all `sure`, calling the 0–10 s building fight "separate lead-in". The facts list four owner kills there, so the adapter's "an earlier fight that leads nowhere" overrode "never cut one of two comparable moments". G's "an owner kill in the current life is a moment" took it to 0/20. Prompt cause. 306's and 296's cut lead-ins hold no owner kill, so the rule doesn't touch them.
- **294 (spawn into a burning heli; Devon's story).** Two causes, both missing information. First, sampling: the burning-heli beat is at 38.3–38.6 s (a 5 fps strip), between the 1 fps samples at 37.90 (still the deploy screen) and 38.89 (already in freefall), and the fireball at ~36.9 s shows only in the small squadmate preview inset; no AF1 or G row noticed fire, while B's offset frames (38.7 s) sometimes did. Second, story judgment: the 38.0 cuts follow the facts' deploy end (37.75) and black fade (38.0–38.25, a real fade) as junk boundaries. When the model did see the explosion (GD, 4 fps after the deploy end: 3 of 4 rows noticed "vehicle/heli debris"), it stopped cutting at 38 (4/4 `keep_start` 0) but still called the clip `empty`, so the frames alone don't make it read "spawned into a heli that blows up" as the story. The banner stub (LAST SQUAD MEMBER ALIVE at 39.5 s) made it worse (production 4/6 catastrophic, G 3/6), because a clutch banner after the parachute pulls the start to it. G's deploy-start line gave one 32 hit in 8 reps without stopping the 38 cuts, and it is also what costs 296.
- **309 (C4 walk sets up TRAPPER; Devon: keep whole).** AF1's 8.0 cuts and the G family's 2.0–8.5 cuts are the known misread: the TRAPPER C4 kills read as sniper kills, so the walk looks unrelated. The facts' `TRAPPER` label at 20 s didn't fix it. Missing information: the weapon-icon class of the kill line (production's HUD icon call, absent from these spike logs) would name C4.
- **307 at 17.0 (AF1 r3)**: a 0.5 s overshoot of the deploy end, which G's deploy-start line removes (10.75 every rep).
- **Tail cuts** (305 at 44.0, 306 at 40–42, 308 at 18.0): `keep_end` snaps to the last kill label or reads the smoke aftermath as idle. G's "`keep_end` is the clip length unless a trailing death or at least 3 s of idle" halved them (AF1 17/80, G 8/80), and 306 still cuts at 41–42 in most reps.

### Prompt or data

Prompt wording caused 303's, 304's and 307's cuts, and G fixes those. 294 and 309 need information: 294 needs denser frames around a deploy-to-gameplay transition plus a story read the model doesn't make yet, and 309 needs the kill's weapon class. `sure` stays uncalibrated in every variant: 18 of the 22 catastrophic cuts across the ten-clip runs were `sure`.

### What G costs

- 296: G keeps the heli ride from the deploy start (11.25) in 8 of 8 reps and G2 in 7 of 8 (G3 with the scoped deploy clause: 2/4 hits). The model includes the ride as the approach to the vehicle bail, against Devon's call. It is conservative, not catastrophic.
- 294: the deploy-start line does not reliably move 294: G hit it once in 8 reps (32.0) and G-10k still cut at 38 twice, G2 (same line) never cut it at 38 (0/8), and G3 (line scoped) cut at 38 in 2 of 4.
- 306 at 10240: G-10k cut 306 conservatively (10.0, 0.0) in 3 of 4 reps, where 6144 hit it 2 of 4. One run of 4 reps per budget, so this may be noise.

### Not verified

- Production's resident `qwen38-flash-next` lane: every row ran on `rg:flash-next-gh200`.
- G's individual clauses: G2 and G3 remove one clause each, at 4 reps per clip, and the same arm flipped from 1 to 4 catastrophic cuts between budgets (G2), so per-clause attributions are directions only.
- The labels for 302–305 are reviewer-only; 304's keep-whole label decides the owner-kill rule's value.

## Per-clip failure modes

- **309**: every variant, including B0 with no edit block, reads the TRAPPER C4 kills as sniper kills, so it cuts the C4 walk with `sure`.
- **296**: 3 of 4 B reps keep the 20 s of door-gunning as the approach the payoff completes, against Devon's call.
- **294**: split between "empty → torn, no cut" and "parachute → 38".
- **308**: never cuts the jet cruise (8/8 calls keep from 0).
- **304**: one rep cut an earlier fight, breaking the "two comparable moments" rule.
- **306**: `keep_end` 40–41 in every rep (it calls the smoke aftermath idle). Other tail misses snap to the last frame label (0.5–1 s short).
- **307**: the clearest junk case. B hit it 4/4.

## Not verified

- Production's own resident model (`qwen38-flash-next`) or a 27B-family model, which detection-tuning's bench preferred at 1 fps.
- A has only 2 reps, so its spread is understated next to B's.

## Files

`edit_bench.py` (driver), `run.sh` (env blanking; its `KF_DB_PATH` pointed at a scratch `.backup` that isn't kept; AF and AF1 ran `edit_bench.py` from the repo with the same blanks against a fresh `.backup` with the additive schema applied), `score.py`, `edit_block.md`, `refine_block.md`, `labels.json`, `raw_{A,B,B0,C,AF,AF1}.jsonl`, `raw_AF1-*.jsonl` and `score_storycut.txt` (the story-cut diagnosis), `facts_patch_banners.json` (its information ablation), `raw_AF_nofacts.jsonl` (the first AF run's 302–305 rows, before their HUD logs existed), `score_*.txt`, `stored_segments.txt` (the stored verdicts' segment timings next to the labels).
