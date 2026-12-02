# BF6 HUD OCR spike (D4, 2026-09-29)

**Verdict: usable as strong hints, and close to ground truth for the owner's kill count, on these 4 clips.** Every OCR kill was a real owner kill: 0 false positives, and no misses on 296, 297 or 294. On 290 the OCR found 3 owner kills against the owner's "~5". The kill feed for 290 shows only 3 owner rows (frames checked by eye at 32.3, 34.5, 37.6 and 42.5 s), so the gap is either downs or assists that never reach the feed, or an approximate owner count. That gap is unresolved. Four clips are too few to call it ground truth for gating, so feed it to the VLM as a hint block.

Script: [`scripts/spike_killfeed_ocr.py`](../../../scripts/spike_killfeed_ocr.py) (PEP 723). The OCR engine is RapidOCR (ONNX, CPU, pip wheel), because the server has no `tesseract` binary and the spike rules allow no apt installs. It reads the frames at 4 fps with a 2x upscale over two regions:

- **feed:** the top-right kill log, using montage_maker's BF6 region `[0.7083, 0.0074, 0.2917, 0.2315]`. The weapon-icon column sits at 0.5357, and the owner's tag must fuzzy-match at ≥ 0.55 left of it.
- **centre:** the kill-confirm ribbons, at region `[0.15, 0.55, 0.40, 0.18]`. It reads "KILL", "KILL x3", "DOUBLE/TRIPLE KILL", "VEHICLE DESTROYED" and "VEHICLE DAMAGE". I found this region by reading full frames of 296 at 45.2 s and 297 at 42 s.

Ideas are adapted from rlmsinclair/montage_maker. No code was copied, because that repo has no license file.

| Clip | Owner label | OCR owner kills (feed / centre) | OCR times (s) | Timing vs label | False positives | Wall (s) |
|---|---|---|---|---|---|---|
| 296 | double kill 44.1, then triple kill + vehicle destroyed 45.1 → 3 kills | **3 / 3** | feed 43.25, 43.50, 43.75. Centre KILL x1+x2 ("DOUBLE KILL") at 43.75, then x3 and VEHICLE DESTROYED at 44.25. The TRIPLE KILL banner reads at 45.0 | −0.35 to −0.85 s | 0 | 133 |
| 297 | RPG-7V2 kills an M1A2 tank at ~40 s → 1 vehicle kill | **1 / 1** | feed 42.00 (victim "SourMoosNunk", the crew), centre KILL 42.00, VEHICLE DESTROYED 42.25 | +2 s vs the owner's "~40" (40 s is when he scopes; the kill confirms at 42) | 0 | 131 |
| 290 | ~5 kills in a handful of seconds in the alleys | **3 / 0** | feed 32.00 (JOHNSON FLOP), 32.50 (nonename), 37.75 (BigSugarDaddy33) | n/a | 0 | 151 |
| 294 | no kills; an RPG hit for +25 vehicle damage | **0 / 0** | centre VEHICLE DAMAGE at 20.00 | n/a | 0 | 150 |

## What worked, what didn't

- **Both regions pay off, and each covers the other's blind spot.** The feed tag "redfox13" reads in most frames, while the victim names are red and often turn to noise over sky or fire. On 296, one row read as "rorerstcrhen" and "lororslorhan", so montage_maker's one-kill-per-distinct-victim rule would have overcounted there (it gave 4). The spike counts rises in the number of owner rows instead, and uses a victim name to confirm a kill only when it reads in 2 or more frames. The centre ribbons are exact when present ("KILL x3", "VEHICLE DESTROYED"), but 290 shows none at all: the player is ADS with the screen tinted red at low health. On 294, the centre is the only place the +25 vehicle damage shows.
- **Noise the parser drops:** squad-comms callouts in the centre region ("strictlypurple[16]"), mangled ribbons ("KRLX3", "RILLXS"; a non-digit multiplier counts as ≥ 1 only), and squad-wipe feed rows ("xCosmohhh → GARGOYLE SQUAD"), which repeat a kill.
- **Cost:** about 130–155 s wall for a 45 s clip on the i5-12400, using 5 workers × 2 onnx threads, with other the server load at 8–30. That is about 3.3x slower than realtime. My first run had unpinned onnx threads and hit load ~100, so the pinning is required. Cheaper options, all untested: 2 fps, a centre-only pass, or a pass limited to the window around a detector hit.
- **Victim text is best-effort.** It is the first confirmed read ("bigrugeruaddy33"), not a clean name. Treat it as a hint, never a fact.

## Kill log handed to the VLM

This is `summary.vlm_kill_log` for 296. It is also printed at the end of each run.

```
HUD kill log for redfox13 (deterministic OCR of the kill feed and the centre kill ribbons; times in seconds):
- 43.25s KILL (kill feed)
- 43.50s KILL (kill feed, victim "atrblonk")
- 43.75s KILL (kill feed, victim "533g")
- 43.75s KILL (centre ribbon)
- 43.75s KILL (centre ribbon)
- 44.25s VEHICLE DESTROYED (centre ribbon)
- 44.25s KILL (centre ribbon)
Owner kills: 3 (kill feed 3, centre ribbons 3); vehicles destroyed: 1.
```

The count line takes the larger of the two sources, because they list the same kills twice and each source misses kills the other catches.

Files:
- `<clip>.json` holds `summary`, `events` and `raw_frames` (every OCR token per frame), so a parser change can be replayed without re-running OCR.
- `<clip>.log.txt` is the run's stdout.
- `crops/` holds example feed and centre crops from 296.
