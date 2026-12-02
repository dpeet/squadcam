# Smoke-test results — 2026-11-01

Glimpse in the Elorian console (default effort, one run per clip) vs the stored DGX verdict. Bar = `auto_post`.

| Clip | Game | Your label | DGX conf / auto_post | Glimpse conf / auto_post | Glimpse time | Note |
|---|---|---|---|---|---|---|
| 136 | PEAK | highlight (save at 0:14) | 0.20 / no (8-frame live) | 0.45 / no | not recorded | Found the 0:14 moment (`best_frame_ts` 14.8) but read the save as a funny ledge pile-up |
| 274 | BF6 | POSTED | 0.50 / no | 0.62 / no | 139 s | Squad wipe → VICTORY; says correctly-or-not that the owner has no kill in the clip |
| 320 | BF6 | POSTED (truth: 1 feed-only kill at start + 1 scoped kill at 12 s) | 0.55 / no | 0.55 / no | 242 s | Split: DGX counted 2 kills (right count, called the first a melee); Glimpse saw the scoped kill but missed the feed-only kill at the start |
| 316 | BF6 | POSTED (truth: 8 kills in one life — single, triple, quad) | 0.90 / yes | 0.92 / yes | 259 s | Glimpse right (8 kills); DGX undercounted to a quad |
| 153 | Chained Together | highlight (label sheet 2026-11-02: "Funny moment") | 0.60 / no (2 fps reanalysis); 0.20 / no (live) | 0.55 / yes | 139 s | Glimpse right, DGX missed; `auto_post` true at 0.55 — the flag and the score disagree |
| 289 | BF6 | highlight (seen / likely posted on the web feed) | 0.93 / yes | 0.90 / yes | 244 s | Both see squad wipe + quad kill |
| 331 | BF6 | highlight (forgot to post) | 0.92 / yes | 0.88 / yes | 214 s | Both see a 4-kill tank squad wipe |

Contract: all 7 answers are valid JSON with the prompt's fields, timestamps inside each clip's duration, and the right owner credited. 3 of 7 (136, 153, 274) put Elorian console links (`[0:14](video:file-…)`) inside `reason`.

Ground truth from Devon, 2026-11-01: 2 of the 3 "not posted" clips (289, 331) are real highlights, so "not posted" is not a usable negative label. 153 was labeled a highlight on 2026-11-02.
