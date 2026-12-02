---
status: complete
created: 2026-09-01
updated: 2026-09-09
impact: high
effort: med
risk: med
depends_on: []
related:
  - docs/complete/rendition-audio-merge-track-2026-09.md
  - backend/src/esp_killfeed_backend/models.py
  - backend/src/esp_killfeed_backend/worker.py
  - backend/src/esp_killfeed_backend/process.py
  - backend/src/esp_killfeed_backend/config.py
  - backend/src/esp_killfeed_backend/backfill_rendition_audio.py
  - backend/tests/test_process.py
---

# Rendition audio: measure-then-mix (loudness-matched mic, normalized mix)

Replaced the fixed `amix` mic weight (`KF_RENDITION_MIC_WEIGHT=0.15`) with a per-clip weight from a measured loudness gap between the game bed and the mic, then normalized the mixed default track to a −16 LUFS web target and bounded its true peak with a per-clip-verified limiter. One ebur128 measurement pass before the encode; no new dependencies. Shipped and deployed on the server 2026-09-08; the whole 268-clip library was backfilled onto the target by 2026-09-09.

## Why it mattered

- **A fixed weight could not serve both capture PCs.** Measured on 36 two-track originals (2026-09-01, ebur128 integrated LUFS, gated): when the mic is speaking, Devon's (`atlas`) mic sat **+5 to +21 LU above** his game bed (clip 270: game −14.6 / mic −9.6; 246: −22.2 / −1.1), while Sam's (`orion`) sat **−12 to −17 LU below** his (265: −8.6 / −25.7; 264: −13.4 / −25.3). At weight 0.15 Sam's voice landed ~33 dB under the bed (inaudible) while Devon's ranged 11 dB under to 4.6 dB *above* — uncontrolled for everyone. This was the "tune by ear" item left open by [rendition-audio-merge-track-2026-09.md](rendition-audio-merge-track-2026-09.md); no single number closed it.
- **Renditions spanned ~17 LU across the feed** (game beds −8.6 to −27.6 LUFS, several at 0.0 dBTP), so normalization was needed for consistent playback volume and headroom for the mic boost.
- **Silent-ish tracks are common and needed explicit cases**: no-speech mics read −42 to −55 LUFS (room noise), absent mics −70 / −inf, and two clips (58/257) have a silent game track with speech on the mic. A naive gap formula would boost noise floors or mute the only voice present.

## What shipped

One ffmpeg pass measures the source (graph built from `n_audio` — a literal `[0:a:1]` on a single-track source hard-fails "matches no streams"):

```
# n >= 2
ffmpeg -hide_banner -nostats -i SRC -filter_complex "[0:a:0]ebur128=peak=true:framelog=quiet[g];[0:a:1]ebur128=peak=true:framelog=quiet[m]" -map "[g]" -map "[m]" -f null -
# n == 1: drop the [m] track
```

`plan_mix(measure, n_audio, settings) -> MixPlan` (pure function, [process.py](../../backend/src/esp_killfeed_backend/process.py)) derives the weight and gain by mode:

| Case | mic_weight | gain reference | mode |
|---|---|---|---|
| Normal: game_i ≥ SILENT, mic_i ≥ BAND.hi | `clamp(10^((game_i − mic_i − GAP)/20), MIN, MAX)` | game_i | `matched` |
| Sparse speech: BAND.lo ≤ mic_i < BAND.hi | dB-domain interpolate fallback↔matched | game_i | `matched_partial` |
| Mic noise only / absent (mic_i < BAND.lo) | 0.15 (don't boost noise) | game_i | `mic_quiet` |
| Game silent (game_i < SILENT), mic ≥ BAND.lo | 1.0 (mic is the only content) | mic_i | `game_silent` |
| Both silent | 0.15 | none (gain 0) | `silent` |
| n==1 single track | n/a | a:0's I (≥ SILENT, else gain 0) | `single` |
| n==0 no audio / measurement failed | n/a | none | `no_audio` / `fallback` |

`gain_db = clamp(TARGET − reference_i, GAIN_MIN, GAIN_MAX)`. The mixed output is `amix(weights=1 {w}:normalize=0),volume={gain_db}dB,alimiter=…`; the limiter runs in every mode except `fallback`. Constants live module-level in `process.py`, each with a "because": `MIX_GAP_LU=0`, `MIX_TARGET_LUFS=-16`, `MIC_WEIGHT_MAX=8.0` (corpus max 7.16), `GAIN_MAX_DB=+15`, `SILENT_LUFS=-60`, `MIC_SPEECH_BAND=(-45,-35)`. `KF_RENDITION_NORMALIZE=false` is the off switch (weight-match + limiter still apply). Every processed clip records what was applied in the nullable `clips.audio_mix_json` (version 2: `mode, game_i/tp, mic_i/tp, mic_weight, gain_db, gap_lu, limit_db, sample_rate, weight_clamped, gain_clamped, measured_i, encoded_tp, peak_passes, passes`) — the observability surface and the backfill's completion signal.

**GAP is distance under the target, not under the bed** (listening verdict 2026-09-02): the matched weight puts the mic's contribution at `game_i` and the gain moves that to the target, so the voice lands at `target − gap` whatever the bed did. Devon listened to A/B renders at gaps 10/6/3/0 and chose **0** — at gap 10 his own voice "didn't pop out of the bed at all". The weight cap was raised 4.0→8.0 in the same pass: at gap 0 four of Sam's clips (259/261/263/265) clamped at 4.0 by 1.9–5.1 dB, under-correcting the exact case the feature exists for.

**The gain anchor was corrected after cross-validation** (Codex `gpt-5.6-sol` + Fable, 2026-09-08). The pre-ship claim that anchoring gain on the bed is accurate to ±0.5 LU was false — two errors cancelling at the shipped setting (BS.1770 relative-gate non-monotonicity + the limiter acting as a real gain stage; real mixes entered the limiter at +3.1 dBTP on 265 and +5.0 on 246). The weight is now anchored on `(target − gap) − gain_db − mic_i` — where the voice should *land* — a provable no-op wherever the gain is unclamped (every corpus clip; re-encoding the acceptance six reproduced weights 0.0881 / 7.1614 / 0.5623 / 0.4054 exactly).

### Peak ceiling is verified per clip, not guessed

`alimiter` bounds *sample* peak and ffmpeg 8.x has no true-peak mode, so a fixed ceiling never meant what it said (a −5 sample ceiling measured −3.8 dBTP in the chain); AAC at 128k then adds an erratic, non-monotonic +1.6 to +3.7 dB. No pre-encode constant can bound that. So the limiter runs **4×-oversampled** (BS.1770's true-peak definition, making the chain's TP land on the ceiling) and `LIMIT_DB` is only a starting value: `_converge_peak` encodes audio-only with production settings (~1 s), measures the *decoded* true peak, and lowers the ceiling until the finished file is under −1.1 dBTP (the probe predicts the full encode to the decimal). `_recover_loudness` then re-derives gain at the settled ceiling and re-verifies, keeping the quieter plan if the louder one breaches. No established tool closes this AAC-overshoot loop (ffmpeg-normalize, loudgain, rsgain, bs1770gain, Auphonic all stop at PCM; AES TD1004 and EBU Tech 3343 confirm data-reduced delivery needs a sub-−1 dBTP threshold).

## Results (verified)

- **Two-track set** (41 clips, `--all --force` 2026-09-08): modes 20 `matched` / 18 `mic_quiet` / 3 `game_silent` / 1 `matched_partial`, **zero `fallback`**; **zero above −1 dBTP**, 40/41 fully in the −19..−14 LUFS band. Ceiling lowered from the −3 start on only 5 clips (238/243/247/275/276).
- **Single-track backlog** (`--all --include-single-track` 2026-09-09): **222 re-encoded, 5 skipped** (missing source 140/141/143/145/146), all mode `single`, zero `fallback`. **219/225 land in −19..−14 LUFS**; the peak-verify loop lowered the ceiling on **55/225 (24%)** at 315 probe encodes.
- **Feed-wide**: 268 records (225 single + 43 two-track), whole-feed max encoded true peak **−1.1 dBTP, zero above −1.0** (independently re-measured in-container on clip 230: −1.1 dBTP / −16.6 LUFS, matching its recorded `encoded_tp`/`measured_i` to the decimal). **For the first time the entire library sits on the −16 LUFS target rather than spanning ~17 LU.**

## Accepted limitations

- **Gain-clamped quiet/silent beds land below the band** — the same `GAIN_MAX_DB=+15` limit, not a failure: two-track clip 252 (−21.5, bed −36.2, the bizhawk case called out at planning) and single-track 40 (−23.9) / 104 (−23.3) / 78 (−23.0) / 93 (−21.5) plus two silent-source tracks 53/79 (−70.0). Unfixable by re-encoding.
- **Missing-source clips stay `NULL` by design** (140/141/143/145/146), re-logged and skipped every run. (An earlier draft also listed clip 271 as a −28.8 straggler — 271 was deleted as a clip on 2026-09-08 via clip-delete; the id no longer exists, so the missing-source set is five, not six.)
- **The mix runs ~1 LU hot** because the gain is anchored on the bed alone, which adds energy the anchor ignores once the mic is level with it: +0.6 measured on 246, +1.1 on 265. Inside the −3/+1 window on real clips.
- **`SILENT_LUFS` is a hard cliff on the game side** (H6, tracked): a bed at −59.9 with mic speech takes the `matched` path and clamps, landing the voice ~−36 LUFS. A cliff only because nothing in the corpus sits between −60 and −36; the fix, when a clip lands there, is a `game_silent`↔`matched` interpolation band like the mic side.
- **Concurrent backfill runs are unguarded** — two would re-encode the same NULL rows twice (last-writer-wins, atomic encode so output stays valid). Single operator, one tmux session; accepted over a lock.

## Deferred (would revisit for)

- **Sidechain ducking** is the real "pop out" mechanism — a compressor on the bed keyed off the mic steps the game back ~6 dB while someone speaks, separation without raising the voice's average. Needs both tracks; not expressible as any single `amix` weight (unlike per-track normalization, which is algebraically what the weight+`volume` already do). This, not `loudnorm`, is the reason to revisit.
- **Mic dynamics (`speechnorm`)** for a voice that drifts (265's quiet aside sits 10 dB below the same speaker's normal level). Deliberately deferred: it addresses intra-clip drift, not the cross-PC mismatch, and classification still runs on the raw mic (H7).
- **Estimate the mix's loudness** rather than approximating it by the bed's (the source of the ~1 LU error) — needs a duty-cycle term or a second measurement pass on the mixed output, which the plan avoided.

## Design forks settled

- **`ebur128` + `volume` + `alimiter`, not two-pass `loudnorm`.** `loudnorm=linear=true` silently reverts to dynamic (pumping) mode when the linear gain would breach the TP/LRA target, with no error, and resamples to 192 kHz internally (Gemini grounded brief 2026-09-01; the pass on 265's mic itself reported `"normalization_type": "dynamic"`). The chosen chain is deterministic and inspectable. Rejected: single-pass `loudnorm`, `speechnorm`/`dynaudnorm` as the gain mechanism, `astats` (no K-weighting/gating).
- **Integrated (gated) loudness, not short-term**, for the sparse mic — the −70 absolute + −10 relative gate reflects the speech portions (265: I −25.7 while overall RMS −36). Short-term max would key on one shout.
- **Normalize only the mixed a:0; leave the Game/Voice separates raw** (they preserve the originals for track-switching). Single-track sources get the same normalize+limit on their one track. The backfill defaulted to two-track only (36 clips), with `--include-single-track` opting the rest in — re-encoding 84% of the feed to fix a two-track problem was the wrong default blast radius.
- **Degrade, never fail, on measurement problems** — a failure (nonzero exit, unparseable stderr, too few blocks) logs a warning and falls back to the fixed weight, no gain, no limiter (`mode == "fallback"`, queryable). Mirrors `_probe_audio_streams`'s sentinel pattern.
- **`audio_mix_json` uses `Column(JSON(none_as_null=True))`**, not a bare `Column(JSON)` — SQLAlchemy's JSON type persists a Python `None` as the JSON literal `null`, which would *not* satisfy `audio_mix_json IS NULL`, so an ORM-inserted row would make the backfill select nothing. Caught by the predicate test.
- **`--force` re-selects clips that already have a record** (drops the `IS NULL` predicate), needed after a constant changes; `--clip-ids` names clips outright for one-off re-listens. `--repair-thumbnails` re-cuts refined posters a re-encode reverted (thumbnail mtime later than `detection_attempted_at`) — the 2026-08-30 merge-track run had reverted eight (237/239/242/243/247/251/253/254).
