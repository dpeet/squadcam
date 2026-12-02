# Detection-tuning scorecard (LLM judge)

Judge rows from `bench-results/detection-tuning-2026-09-29/judge/sonnet-only`, graded against `fixtures.json`. Post agreement skips clips with expected_post null; a failed verdict counts as a miss. Facts: correct / **wrong** / omitted / judge_error, kept separate because a wrong fact is a trust failure and an omission is not. Profile: reps that pass (post right, no wrong fact) per clip; `?` = a judge_error rep. Confidence: the model's own confidence on clips the owner says post vs. not, mean [min-max].

| config | post agree | facts c/**w**/o/err | per-clip profile | flaky | conf should-post | conf should-not | median wall/clip s | escalated | jev tokens |
|---|---|---|---|---|---|---|---|---|---|
| gemini.paid.prod | 2/6 (4 failed) | 3/**2**/0/0 | 290:0/1 294:0/2 296:0/1 297:1/2 | 1 | 0.82 [0.80-0.85] | - | 36.4 | 5/5 | 0 |
| live.dgx-flash.cand2.prod | 8/12 | 17/**4**/15/0 | 290:0/3 294:3/3 296:2/3 297:0/3 | 1 | 0.74 [0.62-0.86] | 0.12 [0.05-0.20] | 87.0 | 36/36 | 0 |
| live.dgx-flash.prod.low | 8/12 | 14/**5**/17/0 | 290:0/3 294:3/3 296:3/3 297:0/3 | 0 | 0.71 [0.55-0.82] | 0.12 [0.08-0.15] | 79.6 | 36/36 | 0 |
| live.dgx-flash.prod.medium | 6/12 | 15/**5**/16/0 | 290:0/3 294:3/3 296:3/3 297:0/3 | 0 | 0.68 [0.55-0.82] | 0.11 [0.08-0.12] | 126.8 | 36/36 | 0 |
| live.dgx-flash.prod.none | 7/12 | 14/**2**/20/0 | 290:0/3 294:3/3 296:1/3 297:2/3 | 2 | 0.69 [0.50-0.95] | 0.33 [0.10-0.60] | 21.3 | 36/36 | 0 |
| live.dgx-flash.prod.prod | 6/12 | 16/**3**/17/0 | 290:0/3 294:3/3 296:2/3 297:0/3 | 1 | 0.66 [0.55-0.82] | 0.22 [0.08-0.38] | 83.0 | 36/36 | 0 |
| live.v2-27b.cand1.prod | 3/12 | 14/**6**/16/0 | 290:0/3 294:3/3 296:0/3 297:0/3 | 0 | 0.67 [0.60-0.72] | 0.55 [0.55-0.55] | 25.6 | 36/36 | 0 |
| live.v2-27b.prod.low | 12/12 | 17/**6**/13/0 | 290:0/3 294:3/3 296:3/3 297:0/3 | 0 | 0.74 [0.70-0.80] | 0.60 [0.60-0.60] | 33.1 | 36/36 | 0 |
| live.v2-27b.prod.prod | 21/21 | 19/**8**/16/0 | 242:2/2 274:2/2 289:0/2 290:0/3 292:3/3 294:3/3 296:3/3 297:0/3 | 0 | 0.75 [0.60-0.85] | 0.60 [0.60-0.60] | 19.0 | 43/43 | 0 |
| reanalyze.v2-27b.cand1.prod | 0/1 | 2/**0**/0/0 | 297:0/1 | 0 | 0.72 [0.72-0.72] | - | 82.2 | 2/2 | 0 |
| reanalyze.v2-27b.prod.prod | 12/12 | 25/**5**/6/0 | 290:0/3 294:3/3 296:3/3 297:3/3 | 0 | 0.80 [0.70-0.85] | 0.60 [0.60-0.60] | 93.5 | 36/36 | 0 |
| spike.dense1fps.v2-27b | 12/12 | 22/**6**/8/0 | 290:0/3 294:3/3 296:2/3 297:3/3 | 1 | 0.79 [0.72-0.85] | 0.55 [0.55-0.55] | 58.8 | 36/36 | 0 |
| spike.loggjudge.v2-27b | 12/12 | 15/**3**/18/0 | 290:0/3 294:3/3 296:3/3 297:3/3 | 0 | 0.79 [0.72-0.84] | 0.10 [0.10-0.10] | 32.9 | 36/36 | 0 |
| spike.seqdelta.v2-27b | 12/12 | 33/**0**/3/0 | 290:3/3 294:3/3 296:3/3 297:3/3 | 0 | 0.87 [0.78-0.92] | 0.15 [0.15-0.15] | 179.8 | 36/36 | 0 |

Escalation to Sonnet: 446/446 facts (100%). Jev: 0 input tokens = $0.00000.
Provenance (fixtures_sha/rubric_sha/mode): 29143756c4af/20b3b6e2b764/sonnet-only, 624778663994/20b3b6e2b764/sonnet-only
