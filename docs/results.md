# Results and Benchmarks

Empirical numbers from live use and offline benchmarks. Every figure below comes from the live database snapshot (2026-12-01) or the linked write-ups in `bench-results/` and `docs/`.

## Live Usage (2026-12-01)

From 2026-08-22 to 2026-12-01, across **2 active players** and **10 games**:

- **372** published clips ingested and processed
- **226** clips scored by the detection model
- **62** clips with HUD timelines read
- **8** clips trimmed automatically by the auto editor
- **60** clips posted to per-game Slack channels and **16** sent to the shared channel by an owner's click
- **6** co-op groups (same real-world moment captured by more than one player)

## Detection: Sampling Rate, Model, and Method

Measured on a 12-clip owner-labeled Battlefield 6 fixture (9 post, 3 no-post; 24 labeled facts; 3 repeats per clip), graded by an LLM judge (Jev with 10% uncertain facts escalated to Sonnet; beat the previous regex scorer on 66 of 76 hand-checked disagreements). Most configs ran on the 4 hard clips (12 runs); a subset ran on all 12 (36 runs). Sources: [detection-tuning bench](../bench-results/detection-tuning-2026-09-29/README.md), [detection-tuning todo](todo/detection-tuning.md).

| Config | 4 hard clips (post / 12) | Facts c / **w** / o | All 12 clips (post) | Mean wall / clip |
| --- | --- | --- | --- | --- |
| 8 frames, DGX Flash-Next (prior prod) | 6/12 | 14 / **4** / 18 | 18/36 | 83 s |
| 8 frames, Swift 27B | — | — | 27/33 (11 clips) | — |
| Single-shot 0.5 / **1** / 2 fps, base 27B | 9/12 · **12/12** · 9/12 | 22 / **8** / 6 (1 fps) | — | 35 s · **59 s** · 104 s |
| Seqdelta 1 fps, base 27B | **12/12** | 30 / **3** / 3 | 24/36 | 180 s |
| Seqdelta 1 fps, Swift Flash-Next (DGX) | **12/12** | 30 / **1** / 5 | — | 264 s |
| Seqdelta 1 fps, DGX 27B VL / stock Flash-Next | 10/12 · 7/12 | 31 / **1** / 4 · 28 / **1** / 7 | — | 642 s · 255 s |
| 8 frames, DGX Flash-Next `medium` / `xhigh` | 6/12 · 6/12 | 15 / **5** / 16 (`medium`) | — | 127 s · 199 s |

**What changed:** Production pass 1 moved from 8 frames to **1 fps** (`SQUADCAM_DETECT_FPS=1.0`, capped at 80 frames). In a 10-clip end-to-end check on router lane `rg` ([pass-1 comparison](../bench-results/auto-editor-boundaries-2026-10-13/README.md)), 1 fps averaged 13.2 s (max 18.0 s) vs 8.7 s (max 10.3 s) at 8 frames (prompt tokens up to 43,759 vs 9,719), raised confidence on 6/10 clips, and flipped `auto_post` true on 3. Pass-2 rescore (12 frames) was turned off by default, `reasoning_effort` stayed at `low` (higher effort was slower and no better), and explicit confidence bands in the prompt were rejected (`cand1` dropped base 27B from 12/12 to 3/12).

## Detection: Prompt Iteration and Confidence Calibration

Measured on 34 owner-labeled clips across 4 games (Battlefield 6, PEAK, Chained Together, Chained Wheels; 27 highlights, 7 negatives, 3 labeled by proxy) × 3 repeats (102 runs per config; 16 clips with 41 facts), using byte-identical 1 fps payloads on router lane `rg` (`rg:swift-gh200-e68efc6-awqidx`). Sources: [prompt bench](../bench-results/detection-tuning-2026-09-29/README.md), [detection-tuning todo](todo/detection-tuning.md), [DECISIONS D10](manifest/DECISIONS.md).

| Prompt | Highlight recall / 81 | Non-kill highlights / 30 | False positives / 21 | AUC | Call flips | Truncations / 102 | Wrong facts | Median wall |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `prod` (prior) | 60 (74%) | 18 | 11 | 0.75 | 9 | 11 | 4 | 13.0 s |
| `cand3` | 67 (83%) | 23 | **8** | 0.78 | 6 | 7 | 8 | 12.3 s |
| `cand4` | **80 (99%)** | **30** | 15 | **0.80** | **0** | 4 | 5 | 12.0 s |
| `cand5` (shipped) | 75 (93%) | 25 | 13 | 0.78 | 5 | **3** | 6 | 12.5 s |

**What changed:** `cand5` shipped on 2026-11-01 after three-model cross-validation rejected `cand4` + confidence ≥ 0.75 (which put "ship it" on only 42/81 highlight runs). `cand4` set `auto_post: true` on 95/98 answered verdicts, whereas `cand5` keeps `auto_post` aligned with the DM card's "ship it" vs "your call" while lifting recall from 74% to 93% and reducing reasoning-loop truncations from 11/102 to 3/102. False-positive differences across the 7 negatives were within noise (paired sign test p = 1.0).

**Inverted-confidence fix (2026-11-21):** `qwen3.8-flash-next` sometimes scored title-screen duds at 0.92–0.95 with `auto_post: false` (scoring certainty of its "no"). Rewording the `confidence` prompt line cut inversion on clip 365 from 4/20 (7/29 including an earlier run) to **0/20** in an A/B on the RG lane while highlight means held ([calibration log](todo/detection-tuning.md)).

## HUD Event Timeline

Sources: [HUD event timeline](complete/hud-event-timeline-2026-10.md), [HUD spike](../bench-results/hud-timeline-spike-2026-10-13/README.md), [source-path score](../bench-results/hud-vision-cases/source-path-score-2026-10-15.md), [Sonnet vs OCR trial](../bench-results/hud-inventory-2026-10-14/sonnet-vs-ocr-trial.md), [HUD inventory](../bench-results/hud-inventory-2026-10-14/README.md), [D16 Sonnet run](../bench-results/hud-vision-sonnet-d16-2026-10-15/README.md).

- **Event timing (6 BF6 clips, 43 hand-checked events):** In the spike on 720p renditions, 4 fps found **41/43** (median error 0.05 s, max 0.45 s) and 2 fps subsampling found **39/43** (0.20 s / 0.90 s). In production acceptance at 2 fps, reading the **source capture** found **40/43** (median 0.10 s, max 0.40 s on expected events) vs **36/43** (0.20 s / 0.60 s) from the 720p rendition.
- **Source vs rendition OCR (28 hard frames, 189 small-text segments inside reader regions):** Source capture matched **43%** exact (mean CER 0.33) vs rendition **29%** (CER 0.43); on 4K sources the jump was **40% vs 15%**.
- **Weapon-icon VLM call (spike):** Classed **9/11** owner kill lines correctly; headshot/arrow modifiers were hallucinated on 9/11 lines and discarded.
- **Blinded 28-frame inventory trial (419 elements):** Sonnet unaided scored **86%** correct (3.9% string error, 1.6% meaning error) vs local OCR + DGX VLM at **51%** correct (16.1% string error, 19.9% meaning error). The judge was also a Claude model grading Claude output, which the trial write-up flags as a possible same-family bias.

**What changed:** Shipped a 2 fps source-capture HUD reader (NCC templates + luma for screen states, RapidOCR on 2× fixed crops, DGX VLM only for weapon-icon class on owner lines). Parallel OCR (`3 × 2` ONNX threads) plus QSV decode cut 2 fps source wall time to ~90 s on a 45 s clip and ~45 s on a 20 s clip ([AGENTS.md](../AGENTS.md), HUD event timeline bullet). The blinded trial ended the DGX vision pass over the 282-clip / 8,428-frame HUD inventory after 62 clips; a Sonnet pass answered 1,623 of 1,656 selected source frames ($58.27 CLI-reported).

## Auto-Editor Boundary Bench

Measured on 10 labeled BF6 clips (6 owner-labeled, 1 junk-rule, 3 reviewer-only) on router lane `rg` (`rg:flash-next-gh200`). Sources: [boundary bench](../bench-results/auto-editor-boundaries-2026-10-13/README.md), [auto-editor todo](todo/auto-editor.md).

| Variant | Scored / calls | Head hit | Full-span hit | Catastrophic (`sure`) | Tail cuts |
| --- | --- | --- | --- | --- | --- |
| `B` (1 fps, no HUD facts) | 36/40 | 21 (58%) | 17 (47%) | 6 (6) | 5 |
| `C` (2.5 fps refine around `B`) | 17/18 | 8 (47%) | 8 (47%) | 3 (—) | — |
| `AF1` + `AF1-10k` (1 fps + facts, prior adapter) | 79/80 (AF1-10k's count not recorded) | 50 | 39 | 11 (10) | 17 |
| `AF1-G` + `AF1-G-10k` (1 fps + facts, cand G) | 80/80 | **51** | **47** | **3 (2)** | **8** |

**What changed:** VLM-placed automatic trims were rejected (`torn` never caught a catastrophic cut in `B`). Automatic cuts only strip deterministic junk (`down` → `black`/`deploy` → resume, gated by `best_frame_ts`) into an edited copy (`edited/{id}.mp4`) while leaving the source and original rendition untouched. Candidate G cut `sure` catastrophic proposals from 10/80 to 2/80 (one-sided Fisher p = 0.016) and shipped as `prompts/edit-adapter.md` for one-click human-approved proposals only.

## Inference Latency and External Smoke Checks

- **Shared GPU cluster vs local GPU box** ([RG vs DGX](../bench-results/rg-vs-dgx-2026-09-28.md), [D44 27B vs DGX](../bench-results/d44-27b-vs-dgx-2026-09-29/README.md)): Across 10 real 2 fps reanalysis requests (up to 91 frames / ~84k prompt tokens), GH200 Flash-Next averaged **10.0 s** (260.5 tok/s) vs **64.8 s** (38.1 tok/s) on the local DGX Spark (**6.5× faster**, paying off a 360 s cold bring-up from 7 clips). On a separate 10-clip set, A100 27B averaged **53.2 s** vs DGX Flash-Next **73.3 s** (65.4 s vs 86.3 s on 91-frame clips).
- **Hosted video model smoke test (2026-11-01)** ([Elorian Glimpse smoke test](../bench-results/elorian-glimpse-smoke-2026-11-01/README.md)): n=1 across 7 clips (whole video + audio vs stored DGX verdicts from mixed eras). Agreed on `auto_post` on **6/7** (splitting on clip 153, a highlight Glimpse caught); both missed 3 highlights (136, 274, 320), at 139–259 s per clip (~10× DGX live latency). Motivated fixing the local prompt before adopting a hosted video model.

## Limits and Caveats

- **Small sample sizes:** The detection fixtures have 12 clips (3 negatives) and 34 clips (7 negatives, 3 proxy-labeled); the auto-editor bench has 10 clips (3 reviewer-only); HUD timing truth covers 6 BF6 clips (43 events). False-positive rates across prompt candidates are not statistically separable (p = 1.0).
- **Two players, mostly one game:** Live counts come from 2 active players across 10 games, heavily skewed toward Battlefield 6 (345 of 372 published clips). HUD reading and auto-editing are Battlefield 6 only so far. "Not posted" is not a negative label (an 18-clip unposted label sheet returned 14 highlights and 4 non-highlights).
- **Bench vs live parity:** Offline benches ran at temperature 0 (production uses 0.2), mostly on one router lane (`rg`), without replaying production's adapter-truncation retry.
- **Calibration hygiene:** Cloud-fallback verdicts (`gemini`/`openai`), promoted 8-frame-era rescores, owner-steered reanalyses, and pre-2026-11-21 inverted-confidence verdicts (≥0.9 with `auto_post: false`) are excluded from threshold calibration ([detection-tuning todo](todo/detection-tuning.md)).
