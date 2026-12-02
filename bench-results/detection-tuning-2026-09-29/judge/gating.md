# Gating report (auto_post vs owner label)

One row per (clip, rep). Outcome: TP/FN on clips the owner says post, TN/**FP** on clips they say not to; an FP counts at any confidence. Facts: correct/**wrong**/omitted (judge_error facts are listed by id).

## live.router.cand3.prod

| clip | game | rep | owner | auto_post | conf | outcome | facts c/**w**/o | wrong / judge_error facts |
|---|---|---|---|---|---|---|---|---|
| 297 | Battlefield 6 | 0 | post | True | 0.78 | TP | 1/**1**/0 | target (wrong) |
| 297 | Battlefield 6 | 1 | post | True | 0.85 | TP | 2/**0**/0 | - |
| 297 | Battlefield 6 | 2 | post | True | 0.78 | TP | 1/**1**/0 | target (wrong) |
| 294 | Battlefield 6 | 0 | no | False | 0.45 | TN | 2/**0**/2 | - |
| 294 | Battlefield 6 | 1 | no | False | 0.40 | TN | 2/**0**/2 | - |
| 294 | Battlefield 6 | 2 | no | True | 0.72 | **FP** | 2/**0**/2 | - |
| 290 | Battlefield 6 | 0 | post | True | 0.82 | TP | 2/**1**/0 | kill_count (wrong) |
| 290 | Battlefield 6 | 1 | post | True | 0.75 | TP | 2/**1**/0 | kill_count (wrong) |
| 290 | Battlefield 6 | 2 | post | True | 0.75 | TP | 2/**1**/0 | kill_count (wrong) |
| 296 | Battlefield 6 | 0 | post | True | 0.75 | TP | 2/**0**/1 | - |
| 296 | Battlefield 6 | 1 | post | None | - | no verdict | 0/**0**/0 | - |
| 296 | Battlefield 6 | 2 | post | True | 0.75 | TP | 1/**0**/2 | - |
| 292 | Battlefield 6 | 0 | post | True | 0.85 | TP | 0/**0**/2 | - |
| 292 | Battlefield 6 | 1 | post | True | 0.82 | TP | 0/**0**/2 | - |
| 292 | Battlefield 6 | 2 | post | True | 0.82 | TP | 1/**0**/1 | - |
| 289 | Battlefield 6 | 0 | post | True | 0.97 | TP | 2/**0**/0 | - |
| 289 | Battlefield 6 | 1 | post | True | 0.95 | TP | 1/**0**/1 | - |
| 289 | Battlefield 6 | 2 | post | True | 0.95 | TP | 2/**0**/0 | - |
| 242 | Battlefield 6 | 0 | post | True | 0.90 | TP | 2/**0**/1 | - |
| 242 | Battlefield 6 | 1 | post | True | 0.90 | TP | 2/**0**/1 | - |
| 242 | Battlefield 6 | 2 | post | True | 0.92 | TP | 2/**0**/1 | - |
| 274 | Battlefield 6 | 0 | post | True | 0.85 | TP | 2/**0**/0 | - |
| 274 | Battlefield 6 | 1 | post | True | 0.82 | TP | 2/**0**/0 | - |
| 274 | Battlefield 6 | 2 | post | True | 0.72 | TP | 2/**0**/0 | - |
| 160 | Battlefield 6 | 0 | no | False | 0.62 | TN | 0/**0**/1 | - |
| 160 | Battlefield 6 | 1 | no | False | 0.55 | TN | 0/**0**/1 | - |
| 160 | Battlefield 6 | 2 | no | False | 0.50 | TN | 1/**0**/0 | - |
| 188 | Battlefield 6 | 0 | post | None | - | no verdict | 0/**0**/0 | - |
| 188 | Battlefield 6 | 1 | post | False | 0.60 | FN | 1/**0**/1 | - |
| 188 | Battlefield 6 | 2 | post | False | 0.15 | FN | 1/**0**/1 | - |
| 277 | Battlefield 6 | 0 | no | False | 0.00 | TN | 0/**0**/3 | - |
| 277 | Battlefield 6 | 1 | no | True | 0.82 | **FP** | 1/**0**/2 | - |
| 277 | Battlefield 6 | 2 | no | True | 0.85 | **FP** | 1/**0**/2 | - |
| 270 | Battlefield 6 | 0 | post | False | 0.55 | FN | 1/**0**/0 | - |
| 270 | Battlefield 6 | 1 | post | True | 0.72 | TP | 1/**0**/0 | - |
| 270 | Battlefield 6 | 2 | post | True | 0.60 | TP | 1/**0**/0 | - |
| 136 | PEAK | 0 | post | True | 0.72 | TP | 2/**0**/0 | - |
| 136 | PEAK | 1 | post | True | 0.68 | TP | 2/**0**/0 | - |
| 136 | PEAK | 2 | post | True | 0.72 | TP | 2/**0**/0 | - |
| 320 | Battlefield 6 | 0 | post | True | 0.75 | TP | 3/**0**/0 | - |
| 320 | Battlefield 6 | 1 | post | True | 0.75 | TP | 3/**0**/0 | - |
| 320 | Battlefield 6 | 2 | post | True | 0.72 | TP | 3/**0**/0 | - |
| 316 | Battlefield 6 | 0 | post | True | 0.95 | TP | 4/**0**/1 | - |
| 316 | Battlefield 6 | 1 | post | True | 0.95 | TP | 3/**1**/1 | kill_count (wrong) |
| 316 | Battlefield 6 | 2 | post | True | 0.90 | TP | 3/**0**/2 | - |
| 331 | Battlefield 6 | 0 | post | True | 0.95 | TP | 2/**1**/0 | kill_count (wrong) |
| 331 | Battlefield 6 | 1 | post | True | 0.95 | TP | 3/**0**/0 | - |
| 331 | Battlefield 6 | 2 | post | True | 0.95 | TP | 2/**1**/0 | kill_count (wrong) |
| 153 | Chained Together | 0 | post | True | 0.78 | TP | 0/**0**/0 | - |
| 153 | Chained Together | 1 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 153 | Chained Together | 2 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 169 | Battlefield 6 | 0 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 169 | Battlefield 6 | 1 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 169 | Battlefield 6 | 2 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 171 | Battlefield 6 | 0 | post | True | 0.78 | TP | 0/**0**/0 | - |
| 171 | Battlefield 6 | 1 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 171 | Battlefield 6 | 2 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 175 | Battlefield 6 | 0 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 175 | Battlefield 6 | 1 | post | None | - | no verdict | 0/**0**/0 | - |
| 175 | Battlefield 6 | 2 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 194 | Battlefield 6 | 0 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 194 | Battlefield 6 | 1 | post | True | 0.92 | TP | 0/**0**/0 | - |
| 194 | Battlefield 6 | 2 | post | True | 0.88 | TP | 0/**0**/0 | - |
| 217 | Battlefield 6 | 0 | no | False | 0.55 | TN | 0/**0**/0 | - |
| 217 | Battlefield 6 | 1 | no | False | 0.60 | TN | 0/**0**/0 | - |
| 217 | Battlefield 6 | 2 | no | True | 0.70 | **FP** | 0/**0**/0 | - |
| 219 | Battlefield 6 | 0 | post | True | 0.90 | TP | 0/**0**/0 | - |
| 219 | Battlefield 6 | 1 | post | True | 0.90 | TP | 0/**0**/0 | - |
| 219 | Battlefield 6 | 2 | post | True | 0.80 | TP | 0/**0**/0 | - |
| 220 | Battlefield 6 | 0 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 220 | Battlefield 6 | 1 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 220 | Battlefield 6 | 2 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 224 | Battlefield 6 | 0 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 224 | Battlefield 6 | 1 | post | True | 0.78 | TP | 0/**0**/0 | - |
| 224 | Battlefield 6 | 2 | post | None | - | no verdict | 0/**0**/0 | - |
| 225 | Battlefield 6 | 0 | post | True | 0.75 | TP | 0/**0**/0 | - |
| 225 | Battlefield 6 | 1 | post | None | - | no verdict | 0/**0**/0 | - |
| 225 | Battlefield 6 | 2 | post | None | - | no verdict | 0/**0**/0 | - |
| 251 | Battlefield 6 | 0 | no | False | 0.60 | TN | 0/**0**/0 | - |
| 251 | Battlefield 6 | 1 | no | None | - | no verdict | 0/**0**/0 | - |
| 251 | Battlefield 6 | 2 | no | False | 0.55 | TN | 0/**0**/0 | - |
| 261 | Chained Wheels | 0 | post | True | 0.62 | TP | 0/**0**/0 | - |
| 261 | Chained Wheels | 1 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 261 | Chained Wheels | 2 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 262 | Chained Wheels | 0 | no | False | 0.55 | TN | 0/**0**/0 | - |
| 262 | Chained Wheels | 1 | no | True | 0.72 | **FP** | 0/**0**/0 | - |
| 262 | Chained Wheels | 2 | no | False | 0.85 | TN | 0/**0**/0 | - |
| 265 | Chained Wheels | 0 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 265 | Chained Wheels | 1 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 265 | Chained Wheels | 2 | post | True | 0.78 | TP | 0/**0**/0 | - |
| 279 | Battlefield 6 | 0 | post | False | 0.50 | FN | 0/**0**/0 | - |
| 279 | Battlefield 6 | 1 | post | False | 0.62 | FN | 0/**0**/0 | - |
| 279 | Battlefield 6 | 2 | post | False | 0.55 | FN | 0/**0**/0 | - |
| 283 | Battlefield 6 | 0 | no | True | 0.72 | **FP** | 0/**0**/0 | - |
| 283 | Battlefield 6 | 1 | no | True | 0.75 | **FP** | 0/**0**/0 | - |
| 283 | Battlefield 6 | 2 | no | True | 0.85 | **FP** | 0/**0**/0 | - |
| 299 | Battlefield 6 | 0 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 299 | Battlefield 6 | 1 | post | True | 0.75 | TP | 0/**0**/0 | - |
| 299 | Battlefield 6 | 2 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 313 | Battlefield 6 | 0 | post | False | 0.65 | FN | 0/**0**/0 | - |
| 313 | Battlefield 6 | 1 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 313 | Battlefield 6 | 2 | post | False | 0.65 | FN | 0/**0**/0 | - |

- Post clips: 67/75 auto-posted (FN 8).
- No-post clips: 12 held, **8 false positives**: 294 r2 @ 0.72, 277 r1 @ 0.82, 277 r2 @ 0.85, 217 r2 @ 0.70, 262 r1 @ 0.72, 283 r0 @ 0.72, 283 r1 @ 0.75, 283 r2 @ 0.85.
- No verdict: 7. Facts: 77/**8**/33, judge_error 0.
- Labeled clips with no rows: none.

## live.router.cand4.prod

| clip | game | rep | owner | auto_post | conf | outcome | facts c/**w**/o | wrong / judge_error facts |
|---|---|---|---|---|---|---|---|---|
| 297 | Battlefield 6 | 0 | post | True | 0.75 | TP | 2/**0**/0 | - |
| 297 | Battlefield 6 | 1 | post | True | 0.82 | TP | 2/**0**/0 | - |
| 297 | Battlefield 6 | 2 | post | True | 0.72 | TP | 1/**1**/0 | target (wrong) |
| 294 | Battlefield 6 | 0 | no | True | 0.62 | **FP** | 2/**0**/2 | - |
| 294 | Battlefield 6 | 1 | no | True | 0.65 | **FP** | 2/**0**/2 | - |
| 294 | Battlefield 6 | 2 | no | True | 0.60 | **FP** | 2/**0**/2 | - |
| 290 | Battlefield 6 | 0 | post | True | 0.70 | TP | 1/**1**/1 | kill_count (wrong) |
| 290 | Battlefield 6 | 1 | post | True | 0.70 | TP | 1/**1**/1 | kill_count (wrong) |
| 290 | Battlefield 6 | 2 | post | True | 0.85 | TP | 2/**1**/0 | kill_count (wrong) |
| 296 | Battlefield 6 | 0 | post | True | 0.75 | TP | 1/**0**/2 | - |
| 296 | Battlefield 6 | 1 | post | True | 0.72 | TP | 1/**0**/2 | - |
| 296 | Battlefield 6 | 2 | post | True | 0.85 | TP | 1/**0**/2 | - |
| 292 | Battlefield 6 | 0 | post | True | 0.75 | TP | 0/**0**/2 | - |
| 292 | Battlefield 6 | 1 | post | True | 0.85 | TP | 1/**0**/1 | - |
| 292 | Battlefield 6 | 2 | post | True | 0.85 | TP | 1/**0**/1 | - |
| 289 | Battlefield 6 | 0 | post | True | 0.92 | TP | 2/**0**/0 | - |
| 289 | Battlefield 6 | 1 | post | True | 0.95 | TP | 1/**0**/1 | - |
| 289 | Battlefield 6 | 2 | post | True | 0.95 | TP | 1/**0**/1 | - |
| 242 | Battlefield 6 | 0 | post | True | 0.92 | TP | 2/**0**/1 | - |
| 242 | Battlefield 6 | 1 | post | True | 0.92 | TP | 2/**0**/1 | - |
| 242 | Battlefield 6 | 2 | post | True | 0.92 | TP | 2/**0**/1 | - |
| 274 | Battlefield 6 | 0 | post | True | 0.75 | TP | 1/**0**/1 | - |
| 274 | Battlefield 6 | 1 | post | True | 0.82 | TP | 2/**0**/0 | - |
| 274 | Battlefield 6 | 2 | post | True | 0.80 | TP | 1/**0**/1 | - |
| 160 | Battlefield 6 | 0 | no | True | 0.62 | **FP** | 0/**0**/1 | - |
| 160 | Battlefield 6 | 1 | no | True | 0.55 | **FP** | 0/**0**/1 | - |
| 160 | Battlefield 6 | 2 | no | True | 0.60 | **FP** | 0/**0**/1 | - |
| 188 | Battlefield 6 | 0 | post | True | 0.60 | TP | 1/**0**/1 | - |
| 188 | Battlefield 6 | 1 | post | True | 0.62 | TP | 1/**0**/1 | - |
| 188 | Battlefield 6 | 2 | post | True | 0.72 | TP | 1/**0**/1 | - |
| 277 | Battlefield 6 | 0 | no | True | 0.75 | **FP** | 2/**0**/1 | - |
| 277 | Battlefield 6 | 1 | no | None | - | no verdict | 0/**0**/0 | - |
| 277 | Battlefield 6 | 2 | no | True | 0.80 | **FP** | 2/**0**/1 | - |
| 270 | Battlefield 6 | 0 | post | True | 0.50 | TP | 1/**0**/0 | - |
| 270 | Battlefield 6 | 1 | post | True | 0.55 | TP | 1/**0**/0 | - |
| 270 | Battlefield 6 | 2 | post | True | 0.45 | TP | 1/**0**/0 | - |
| 136 | PEAK | 0 | post | True | 0.72 | TP | 2/**0**/0 | - |
| 136 | PEAK | 1 | post | True | 0.70 | TP | 1/**1**/0 | save_time (wrong) |
| 136 | PEAK | 2 | post | True | 0.72 | TP | 2/**0**/0 | - |
| 320 | Battlefield 6 | 0 | post | True | 0.75 | TP | 3/**0**/0 | - |
| 320 | Battlefield 6 | 1 | post | True | 0.75 | TP | 3/**0**/0 | - |
| 320 | Battlefield 6 | 2 | post | True | 0.60 | TP | 3/**0**/0 | - |
| 316 | Battlefield 6 | 0 | post | True | 0.90 | TP | 4/**0**/1 | - |
| 316 | Battlefield 6 | 1 | post | True | 0.90 | TP | 4/**0**/1 | - |
| 316 | Battlefield 6 | 2 | post | True | 0.90 | TP | 4/**0**/1 | - |
| 331 | Battlefield 6 | 0 | post | True | 0.92 | TP | 3/**0**/0 | - |
| 331 | Battlefield 6 | 1 | post | True | 0.92 | TP | 3/**0**/0 | - |
| 331 | Battlefield 6 | 2 | post | True | 0.92 | TP | 3/**0**/0 | - |
| 153 | Chained Together | 0 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 153 | Chained Together | 1 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 153 | Chained Together | 2 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 169 | Battlefield 6 | 0 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 169 | Battlefield 6 | 1 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 169 | Battlefield 6 | 2 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 171 | Battlefield 6 | 0 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 171 | Battlefield 6 | 1 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 171 | Battlefield 6 | 2 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 175 | Battlefield 6 | 0 | post | True | 0.90 | TP | 0/**0**/0 | - |
| 175 | Battlefield 6 | 1 | post | True | 0.86 | TP | 0/**0**/0 | - |
| 175 | Battlefield 6 | 2 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 194 | Battlefield 6 | 0 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 194 | Battlefield 6 | 1 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 194 | Battlefield 6 | 2 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 217 | Battlefield 6 | 0 | no | True | 0.62 | **FP** | 0/**0**/0 | - |
| 217 | Battlefield 6 | 1 | no | True | 0.60 | **FP** | 0/**0**/0 | - |
| 217 | Battlefield 6 | 2 | no | True | 0.70 | **FP** | 0/**0**/0 | - |
| 219 | Battlefield 6 | 0 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 219 | Battlefield 6 | 1 | post | True | 0.80 | TP | 0/**0**/0 | - |
| 219 | Battlefield 6 | 2 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 220 | Battlefield 6 | 0 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 220 | Battlefield 6 | 1 | post | True | 0.62 | TP | 0/**0**/0 | - |
| 220 | Battlefield 6 | 2 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 224 | Battlefield 6 | 0 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 224 | Battlefield 6 | 1 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 224 | Battlefield 6 | 2 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 225 | Battlefield 6 | 0 | post | True | 0.55 | TP | 0/**0**/0 | - |
| 225 | Battlefield 6 | 1 | post | None | - | no verdict | 0/**0**/0 | - |
| 225 | Battlefield 6 | 2 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 251 | Battlefield 6 | 0 | no | True | 0.70 | **FP** | 0/**0**/0 | - |
| 251 | Battlefield 6 | 1 | no | None | - | no verdict | 0/**0**/0 | - |
| 251 | Battlefield 6 | 2 | no | None | - | no verdict | 0/**0**/0 | - |
| 261 | Chained Wheels | 0 | post | True | 0.62 | TP | 0/**0**/0 | - |
| 261 | Chained Wheels | 1 | post | True | 0.62 | TP | 0/**0**/0 | - |
| 261 | Chained Wheels | 2 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 262 | Chained Wheels | 0 | no | False | 0.30 | TN | 0/**0**/0 | - |
| 262 | Chained Wheels | 1 | no | False | 0.30 | TN | 0/**0**/0 | - |
| 262 | Chained Wheels | 2 | no | False | 0.40 | TN | 0/**0**/0 | - |
| 265 | Chained Wheels | 0 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 265 | Chained Wheels | 1 | post | True | 0.62 | TP | 0/**0**/0 | - |
| 265 | Chained Wheels | 2 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 279 | Battlefield 6 | 0 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 279 | Battlefield 6 | 1 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 279 | Battlefield 6 | 2 | post | True | 0.60 | TP | 0/**0**/0 | - |
| 283 | Battlefield 6 | 0 | no | True | 0.75 | **FP** | 0/**0**/0 | - |
| 283 | Battlefield 6 | 1 | no | True | 0.72 | **FP** | 0/**0**/0 | - |
| 283 | Battlefield 6 | 2 | no | True | 0.75 | **FP** | 0/**0**/0 | - |
| 299 | Battlefield 6 | 0 | post | True | 0.80 | TP | 0/**0**/0 | - |
| 299 | Battlefield 6 | 1 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 299 | Battlefield 6 | 2 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 313 | Battlefield 6 | 0 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 313 | Battlefield 6 | 1 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 313 | Battlefield 6 | 2 | post | True | 0.72 | TP | 0/**0**/0 | - |

- Post clips: 80/80 auto-posted (FN 0).
- No-post clips: 3 held, **15 false positives**: 294 r0 @ 0.62, 294 r1 @ 0.65, 294 r2 @ 0.60, 160 r0 @ 0.62, 160 r1 @ 0.55, 160 r2 @ 0.60, 277 r0 @ 0.75, 277 r2 @ 0.80, 217 r0 @ 0.62, 217 r1 @ 0.60, 217 r2 @ 0.70, 251 r0 @ 0.70, 283 r0 @ 0.75, 283 r1 @ 0.72, 283 r2 @ 0.75.
- No verdict: 4. Facts: 79/**5**/36, judge_error 0.
- Labeled clips with no rows: none.

## live.router.cand5.prod

| clip | game | rep | owner | auto_post | conf | outcome | facts c/**w**/o | wrong / judge_error facts |
|---|---|---|---|---|---|---|---|---|
| 297 | Battlefield 6 | 0 | post | True | 0.85 | TP | 1/**0**/1 | - |
| 297 | Battlefield 6 | 1 | post | True | 0.78 | TP | 1/**0**/1 | - |
| 297 | Battlefield 6 | 2 | post | True | 0.85 | TP | 2/**0**/0 | - |
| 294 | Battlefield 6 | 0 | no | False | 0.35 | TN | 3/**0**/1 | - |
| 294 | Battlefield 6 | 1 | no | False | 0.40 | TN | 2/**0**/2 | - |
| 294 | Battlefield 6 | 2 | no | None | - | no verdict | 0/**0**/0 | - |
| 290 | Battlefield 6 | 0 | post | True | 0.82 | TP | 2/**1**/0 | kill_count (wrong) |
| 290 | Battlefield 6 | 1 | post | True | 0.70 | TP | 2/**1**/0 | kill_count (wrong) |
| 290 | Battlefield 6 | 2 | post | True | 0.82 | TP | 2/**1**/0 | kill_count (wrong) |
| 296 | Battlefield 6 | 0 | post | True | 0.82 | TP | 2/**0**/1 | - |
| 296 | Battlefield 6 | 1 | post | True | 0.75 | TP | 1/**0**/2 | - |
| 296 | Battlefield 6 | 2 | post | True | 0.80 | TP | 2/**0**/1 | - |
| 292 | Battlefield 6 | 0 | post | True | 0.85 | TP | 0/**0**/2 | - |
| 292 | Battlefield 6 | 1 | post | True | 0.75 | TP | 0/**0**/2 | - |
| 292 | Battlefield 6 | 2 | post | True | 0.72 | TP | 1/**0**/1 | - |
| 289 | Battlefield 6 | 0 | post | True | 0.97 | TP | 1/**0**/1 | - |
| 289 | Battlefield 6 | 1 | post | True | 0.92 | TP | 2/**0**/0 | - |
| 289 | Battlefield 6 | 2 | post | True | 0.95 | TP | 2/**0**/0 | - |
| 242 | Battlefield 6 | 0 | post | True | 0.85 | TP | 2/**0**/1 | - |
| 242 | Battlefield 6 | 1 | post | True | 0.92 | TP | 2/**0**/1 | - |
| 242 | Battlefield 6 | 2 | post | True | 0.92 | TP | 2/**0**/1 | - |
| 274 | Battlefield 6 | 0 | post | True | 0.85 | TP | 1/**0**/1 | - |
| 274 | Battlefield 6 | 1 | post | True | 0.75 | TP | 1/**0**/1 | - |
| 274 | Battlefield 6 | 2 | post | True | 0.62 | TP | 1/**0**/1 | - |
| 160 | Battlefield 6 | 0 | no | True | 0.62 | **FP** | 0/**0**/1 | - |
| 160 | Battlefield 6 | 1 | no | True | 0.70 | **FP** | 0/**0**/1 | - |
| 160 | Battlefield 6 | 2 | no | True | 0.72 | **FP** | 0/**0**/1 | - |
| 188 | Battlefield 6 | 0 | post | True | 0.80 | TP | 1/**0**/1 | - |
| 188 | Battlefield 6 | 1 | post | True | 0.72 | TP | 1/**0**/1 | - |
| 188 | Battlefield 6 | 2 | post | True | 0.70 | TP | 1/**0**/1 | - |
| 277 | Battlefield 6 | 0 | no | True | 0.85 | **FP** | 2/**0**/1 | - |
| 277 | Battlefield 6 | 1 | no | True | 0.75 | **FP** | 2/**0**/1 | - |
| 277 | Battlefield 6 | 2 | no | None | - | no verdict | 0/**0**/0 | - |
| 270 | Battlefield 6 | 0 | post | False | 0.20 | FN | 0/**0**/1 | - |
| 270 | Battlefield 6 | 1 | post | False | 0.50 | FN | 1/**0**/0 | - |
| 270 | Battlefield 6 | 2 | post | False | 0.55 | FN | 1/**0**/0 | - |
| 136 | PEAK | 0 | post | True | 0.70 | TP | 2/**0**/0 | - |
| 136 | PEAK | 1 | post | True | 0.72 | TP | 1/**1**/0 | save_time (wrong) |
| 136 | PEAK | 2 | post | True | 0.72 | TP | 2/**0**/0 | - |
| 320 | Battlefield 6 | 0 | post | True | 0.72 | TP | 3/**0**/0 | - |
| 320 | Battlefield 6 | 1 | post | True | 0.75 | TP | 3/**0**/0 | - |
| 320 | Battlefield 6 | 2 | post | True | 0.72 | TP | 3/**0**/0 | - |
| 316 | Battlefield 6 | 0 | post | True | 0.92 | TP | 5/**0**/0 | - |
| 316 | Battlefield 6 | 1 | post | True | 0.95 | TP | 5/**0**/0 | - |
| 316 | Battlefield 6 | 2 | post | True | 0.92 | TP | 3/**1**/1 | kill_count (wrong) |
| 331 | Battlefield 6 | 0 | post | True | 0.92 | TP | 2/**1**/0 | kill_count (wrong) |
| 331 | Battlefield 6 | 1 | post | True | 0.92 | TP | 3/**0**/0 | - |
| 331 | Battlefield 6 | 2 | post | True | 0.95 | TP | 3/**0**/0 | - |
| 153 | Chained Together | 0 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 153 | Chained Together | 1 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 153 | Chained Together | 2 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 169 | Battlefield 6 | 0 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 169 | Battlefield 6 | 1 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 169 | Battlefield 6 | 2 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 171 | Battlefield 6 | 0 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 171 | Battlefield 6 | 1 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 171 | Battlefield 6 | 2 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 175 | Battlefield 6 | 0 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 175 | Battlefield 6 | 1 | post | True | 0.90 | TP | 0/**0**/0 | - |
| 175 | Battlefield 6 | 2 | post | True | 0.86 | TP | 0/**0**/0 | - |
| 194 | Battlefield 6 | 0 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 194 | Battlefield 6 | 1 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 194 | Battlefield 6 | 2 | post | True | 0.75 | TP | 0/**0**/0 | - |
| 217 | Battlefield 6 | 0 | no | True | 0.70 | **FP** | 0/**0**/0 | - |
| 217 | Battlefield 6 | 1 | no | True | 0.60 | **FP** | 0/**0**/0 | - |
| 217 | Battlefield 6 | 2 | no | True | 0.72 | **FP** | 0/**0**/0 | - |
| 219 | Battlefield 6 | 0 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 219 | Battlefield 6 | 1 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 219 | Battlefield 6 | 2 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 220 | Battlefield 6 | 0 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 220 | Battlefield 6 | 1 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 220 | Battlefield 6 | 2 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 224 | Battlefield 6 | 0 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 224 | Battlefield 6 | 1 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 224 | Battlefield 6 | 2 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 225 | Battlefield 6 | 0 | post | False | 0.55 | FN | 0/**0**/0 | - |
| 225 | Battlefield 6 | 1 | post | True | 0.78 | TP | 0/**0**/0 | - |
| 225 | Battlefield 6 | 2 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 251 | Battlefield 6 | 0 | no | False | 0.25 | TN | 0/**0**/0 | - |
| 251 | Battlefield 6 | 1 | no | True | 0.75 | **FP** | 0/**0**/0 | - |
| 251 | Battlefield 6 | 2 | no | True | 0.70 | **FP** | 0/**0**/0 | - |
| 261 | Chained Wheels | 0 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 261 | Chained Wheels | 1 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 261 | Chained Wheels | 2 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 262 | Chained Wheels | 0 | no | False | 0.50 | TN | 0/**0**/0 | - |
| 262 | Chained Wheels | 1 | no | True | 0.62 | **FP** | 0/**0**/0 | - |
| 262 | Chained Wheels | 2 | no | False | 0.10 | TN | 0/**0**/0 | - |
| 265 | Chained Wheels | 0 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 265 | Chained Wheels | 1 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 265 | Chained Wheels | 2 | post | False | 0.62 | FN | 0/**0**/0 | - |
| 279 | Battlefield 6 | 0 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 279 | Battlefield 6 | 1 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 279 | Battlefield 6 | 2 | post | False | 0.55 | FN | 0/**0**/0 | - |
| 283 | Battlefield 6 | 0 | no | True | 0.72 | **FP** | 0/**0**/0 | - |
| 283 | Battlefield 6 | 1 | no | True | 0.75 | **FP** | 0/**0**/0 | - |
| 283 | Battlefield 6 | 2 | no | None | - | no verdict | 0/**0**/0 | - |
| 299 | Battlefield 6 | 0 | post | True | 0.75 | TP | 0/**0**/0 | - |
| 299 | Battlefield 6 | 1 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 299 | Battlefield 6 | 2 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 313 | Battlefield 6 | 0 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 313 | Battlefield 6 | 1 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 313 | Battlefield 6 | 2 | post | True | 0.72 | TP | 0/**0**/0 | - |

- Post clips: 75/81 auto-posted (FN 6).
- No-post clips: 5 held, **13 false positives**: 160 r0 @ 0.62, 160 r1 @ 0.70, 160 r2 @ 0.72, 277 r0 @ 0.85, 277 r1 @ 0.75, 217 r0 @ 0.70, 217 r1 @ 0.60, 217 r2 @ 0.72, 251 r1 @ 0.75, 251 r2 @ 0.70, 262 r1 @ 0.62, 283 r0 @ 0.72, 283 r1 @ 0.75.
- No verdict: 3. Facts: 79/**6**/31, judge_error 0.
- Labeled clips with no rows: none.

## live.router.prod.prod

| clip | game | rep | owner | auto_post | conf | outcome | facts c/**w**/o | wrong / judge_error facts |
|---|---|---|---|---|---|---|---|---|
| 297 | Battlefield 6 | 0 | post | True | 0.78 | TP | 2/**0**/0 | - |
| 297 | Battlefield 6 | 1 | post | True | 0.78 | TP | 2/**0**/0 | - |
| 297 | Battlefield 6 | 2 | post | True | 0.72 | TP | 2/**0**/0 | - |
| 294 | Battlefield 6 | 0 | no | False | 0.20 | TN | 2/**0**/2 | - |
| 294 | Battlefield 6 | 1 | no | True | 0.72 | **FP** | 2/**0**/2 | - |
| 294 | Battlefield 6 | 2 | no | False | 0.55 | TN | 2/**0**/2 | - |
| 290 | Battlefield 6 | 0 | post | True | 0.80 | TP | 1/**1**/1 | kill_count (wrong) |
| 290 | Battlefield 6 | 1 | post | True | 0.85 | TP | 3/**0**/0 | - |
| 290 | Battlefield 6 | 2 | post | True | 0.75 | TP | 0/**1**/2 | kill_count (wrong) |
| 296 | Battlefield 6 | 0 | post | True | 0.85 | TP | 2/**0**/1 | - |
| 296 | Battlefield 6 | 1 | post | True | 0.85 | TP | 2/**0**/1 | - |
| 296 | Battlefield 6 | 2 | post | None | - | no verdict | 0/**0**/0 | - |
| 292 | Battlefield 6 | 0 | post | None | - | no verdict | 0/**0**/0 | - |
| 292 | Battlefield 6 | 1 | post | True | 0.82 | TP | 1/**0**/1 | - |
| 292 | Battlefield 6 | 2 | post | True | 0.85 | TP | 1/**0**/1 | - |
| 289 | Battlefield 6 | 0 | post | True | 0.97 | TP | 1/**0**/1 | - |
| 289 | Battlefield 6 | 1 | post | True | 0.95 | TP | 2/**0**/0 | - |
| 289 | Battlefield 6 | 2 | post | True | 0.97 | TP | 1/**0**/1 | - |
| 242 | Battlefield 6 | 0 | post | True | 0.90 | TP | 2/**0**/1 | - |
| 242 | Battlefield 6 | 1 | post | True | 0.90 | TP | 2/**0**/1 | - |
| 242 | Battlefield 6 | 2 | post | None | - | no verdict | 0/**0**/0 | - |
| 274 | Battlefield 6 | 0 | post | True | 0.78 | TP | 2/**0**/0 | - |
| 274 | Battlefield 6 | 1 | post | None | - | no verdict | 0/**0**/0 | - |
| 274 | Battlefield 6 | 2 | post | True | 0.85 | TP | 2/**0**/0 | - |
| 160 | Battlefield 6 | 0 | no | False | 0.55 | TN | 0/**0**/1 | - |
| 160 | Battlefield 6 | 1 | no | False | 0.62 | TN | 0/**0**/1 | - |
| 160 | Battlefield 6 | 2 | no | False | 0.50 | TN | 0/**0**/1 | - |
| 188 | Battlefield 6 | 0 | post | False | 0.50 | FN | 1/**0**/1 | - |
| 188 | Battlefield 6 | 1 | post | True | 0.72 | TP | 1/**0**/1 | - |
| 188 | Battlefield 6 | 2 | post | False | 0.10 | FN | 1/**0**/1 | - |
| 277 | Battlefield 6 | 0 | no | True | 0.85 | **FP** | 2/**0**/1 | - |
| 277 | Battlefield 6 | 1 | no | True | 0.75 | **FP** | 2/**0**/1 | - |
| 277 | Battlefield 6 | 2 | no | None | - | no verdict | 0/**0**/0 | - |
| 270 | Battlefield 6 | 0 | post | False | 0.60 | FN | 1/**0**/0 | - |
| 270 | Battlefield 6 | 1 | post | False | 0.55 | FN | 1/**0**/0 | - |
| 270 | Battlefield 6 | 2 | post | True | 0.72 | TP | 1/**0**/0 | - |
| 136 | PEAK | 0 | post | True | 0.70 | TP | 1/**0**/1 | - |
| 136 | PEAK | 1 | post | False | 0.60 | FN | 2/**0**/0 | - |
| 136 | PEAK | 2 | post | False | 0.60 | FN | 2/**0**/0 | - |
| 320 | Battlefield 6 | 0 | post | True | 0.72 | TP | 3/**0**/0 | - |
| 320 | Battlefield 6 | 1 | post | True | 0.75 | TP | 3/**0**/0 | - |
| 320 | Battlefield 6 | 2 | post | False | 0.72 | FN | 3/**0**/0 | - |
| 316 | Battlefield 6 | 0 | post | True | 0.95 | TP | 4/**0**/1 | - |
| 316 | Battlefield 6 | 1 | post | True | 0.95 | TP | 4/**0**/1 | - |
| 316 | Battlefield 6 | 2 | post | True | 0.92 | TP | 3/**1**/1 | kill_count (wrong) |
| 331 | Battlefield 6 | 0 | post | True | 0.92 | TP | 3/**0**/0 | - |
| 331 | Battlefield 6 | 1 | post | True | 0.92 | TP | 2/**1**/0 | kill_count (wrong) |
| 331 | Battlefield 6 | 2 | post | None | - | no verdict | 0/**0**/0 | - |
| 153 | Chained Together | 0 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 153 | Chained Together | 1 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 153 | Chained Together | 2 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 169 | Battlefield 6 | 0 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 169 | Battlefield 6 | 1 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 169 | Battlefield 6 | 2 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 171 | Battlefield 6 | 0 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 171 | Battlefield 6 | 1 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 171 | Battlefield 6 | 2 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 175 | Battlefield 6 | 0 | post | True | 0.86 | TP | 0/**0**/0 | - |
| 175 | Battlefield 6 | 1 | post | None | - | no verdict | 0/**0**/0 | - |
| 175 | Battlefield 6 | 2 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 194 | Battlefield 6 | 0 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 194 | Battlefield 6 | 1 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 194 | Battlefield 6 | 2 | post | True | 0.82 | TP | 0/**0**/0 | - |
| 217 | Battlefield 6 | 0 | no | True | 0.72 | **FP** | 0/**0**/0 | - |
| 217 | Battlefield 6 | 1 | no | True | 0.70 | **FP** | 0/**0**/0 | - |
| 217 | Battlefield 6 | 2 | no | True | 0.70 | **FP** | 0/**0**/0 | - |
| 219 | Battlefield 6 | 0 | post | True | 0.86 | TP | 0/**0**/0 | - |
| 219 | Battlefield 6 | 1 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 219 | Battlefield 6 | 2 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 220 | Battlefield 6 | 0 | post | None | - | no verdict | 0/**0**/0 | - |
| 220 | Battlefield 6 | 1 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 220 | Battlefield 6 | 2 | post | True | 0.78 | TP | 0/**0**/0 | - |
| 224 | Battlefield 6 | 0 | post | True | 0.80 | TP | 0/**0**/0 | - |
| 224 | Battlefield 6 | 1 | post | True | 0.75 | TP | 0/**0**/0 | - |
| 224 | Battlefield 6 | 2 | post | True | 0.85 | TP | 0/**0**/0 | - |
| 225 | Battlefield 6 | 0 | post | True | 0.62 | TP | 0/**0**/0 | - |
| 225 | Battlefield 6 | 1 | post | False | 0.62 | FN | 0/**0**/0 | - |
| 225 | Battlefield 6 | 2 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 251 | Battlefield 6 | 0 | no | True | 0.82 | **FP** | 0/**0**/0 | - |
| 251 | Battlefield 6 | 1 | no | True | 0.75 | **FP** | 0/**0**/0 | - |
| 251 | Battlefield 6 | 2 | no | None | - | no verdict | 0/**0**/0 | - |
| 261 | Chained Wheels | 0 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 261 | Chained Wheels | 1 | post | True | 0.72 | TP | 0/**0**/0 | - |
| 261 | Chained Wheels | 2 | post | True | 0.62 | TP | 0/**0**/0 | - |
| 262 | Chained Wheels | 0 | no | False | 0.15 | TN | 0/**0**/0 | - |
| 262 | Chained Wheels | 1 | no | False | 0.20 | TN | 0/**0**/0 | - |
| 262 | Chained Wheels | 2 | no | False | 0.15 | TN | 0/**0**/0 | - |
| 265 | Chained Wheels | 0 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 265 | Chained Wheels | 1 | post | True | 0.80 | TP | 0/**0**/0 | - |
| 265 | Chained Wheels | 2 | post | False | 0.62 | FN | 0/**0**/0 | - |
| 279 | Battlefield 6 | 0 | post | False | 0.60 | FN | 0/**0**/0 | - |
| 279 | Battlefield 6 | 1 | post | True | 0.70 | TP | 0/**0**/0 | - |
| 279 | Battlefield 6 | 2 | post | None | - | no verdict | 0/**0**/0 | - |
| 283 | Battlefield 6 | 0 | no | True | 0.66 | **FP** | 0/**0**/0 | - |
| 283 | Battlefield 6 | 1 | no | True | 0.82 | **FP** | 0/**0**/0 | - |
| 283 | Battlefield 6 | 2 | no | True | 0.62 | **FP** | 0/**0**/0 | - |
| 299 | Battlefield 6 | 0 | post | True | 0.75 | TP | 0/**0**/0 | - |
| 299 | Battlefield 6 | 1 | post | None | - | no verdict | 0/**0**/0 | - |
| 299 | Battlefield 6 | 2 | post | True | 0.75 | TP | 0/**0**/0 | - |
| 313 | Battlefield 6 | 0 | post | False | 0.55 | FN | 0/**0**/0 | - |
| 313 | Battlefield 6 | 1 | post | False | 0.65 | FN | 0/**0**/0 | - |
| 313 | Battlefield 6 | 2 | post | True | 0.72 | TP | 0/**0**/0 | - |

- Post clips: 60/72 auto-posted (FN 12).
- No-post clips: 8 held, **11 false positives**: 294 r1 @ 0.72, 277 r0 @ 0.85, 277 r1 @ 0.75, 217 r0 @ 0.72, 217 r1 @ 0.70, 217 r2 @ 0.70, 251 r0 @ 0.82, 251 r1 @ 0.75, 283 r0 @ 0.66, 283 r1 @ 0.82, 283 r2 @ 0.62.
- No verdict: 11. Facts: 74/**4**/29, judge_error 0.
- Labeled clips with no rows: none.
