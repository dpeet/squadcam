---
status: complete
created: 2026-08-29
updated: 2026-09-08
impact: high
effort: med
risk: med
depends_on: []
related: [detection-tuning.md, ../complete/coop-synced-player-2026-09.md]
---

# Timestamped Detection Verdict + Best-Moment Thumbnail

Two dependent changes to the detection/process path. **R2**: gave the VLM clip-relative frame timestamps and had it return a `segments` timeline (`[{start, end, text}]`) plus a `best_frame_ts` marking the peak moment. **R1b**: cut the clip thumbnail at that peak moment instead of a content-blind fixed-10%, with a `thumbnail`-filter baseline that improves even when detection is off.

## Why

- **Why it mattered**: detection could score a clip but couldn't say *when* the highlight was — no time field on the verdict, no timestamps on the frames sent to the model. The poster thumbnail was cut at a blind 10% into the clip, so it routinely landed on a spawn/lull instead of the moment.
- **Settled — two-phase thumbnail** (baseline cut at *process*, refined re-cut at *detect*): chosen over moving thumbnail generation into detect, which would leave every INERT / no-DGX clip and the whole READY→detect gap (75–281s) thumbnail-less — the feed renders thumbnails at READY. Process always guarantees a thumbnail exists; detect only improves it.
- **Settled — frame timestamps via the midpoint formula** `t_k = (k + 0.5) * duration / n`, not per-frame `-ss` seeks (empirically validated against a burned-in-clock test clip: predicted vs observed times matched within the expected ±`duration/(2n)` label uncertainty) — the existing single-pass `fps` sampling is unchanged, frames are only labeled.
- **Settled — `segments`/`best_frame_ts` live inside `detection_json`**, no new column — keeps this a pure prompt+schema change. `best_frame_ts` uses a `None` sentinel (not `0.0`) so "model gave no timestamp" is distinguishable from "peak is at second 0"; R1b falls back to the baseline thumbnail rather than re-cutting frame 0.
- **Settled — degrade-only, never hang**: every new fallible step (the detect-side re-cut, any probe) runs under an ffmpeg `timeout`, not just `try/except` (which can't catch a wedged subprocess) — matches `sample_frames`' existing bound. A truncated/malformed verdict or a failed/slow re-cut leaves a working clip with a working (baseline) thumbnail.

## What shipped

- `sample_frames` (`detect.py`) returns `list[tuple[Path, float]]`; `build_messages` interleaves a `"Frame at ~{ts:.1f}s:"` label before each frame's image block.
- `validate_verdict`/`_VERDICT_KEYS` gained `segments` (list of `{start, end, text}`, clamped/sorted/never-raising) and `best_frame_ts` (float or `None`).
- `cut_thumbnail(rendition, dest, duration, at=None, timeout=...)` extracted in `process.py` — `at=None` is the baseline (`fps`+`thumbnail` filter, falling back to the fixed-10% seek on error); `at=<ts>` is the detect-side refinement, clamped to `[0, dur-0.1]`. Both write via `.part` + `os.replace` (atomic).
- `detect_clip` re-cuts the thumbnail after a good verdict, before `_persist`, in the same commit as the rest of `detection_json` — wrapped in try/except so a re-cut failure never fails or hangs detection.
- `detect_max_tokens` bumped 1536 → 2048 → **4096** (a pressure test at 2048 truncated mid-`reason` on a verbose clip; 4096 verified 0/10 truncated on the 10 most-verbose recent clips).

## Verified / accepted

- All code + tests landed 2026-08-29, ruff+ty clean, 302 passed / 2 skipped at ship time.
- **Rollout + re-score completed** (contrary to an earlier unchecked box in this file): the server image running today includes this code, and the DB shows the 46 pre-rollout-window clips were re-detected in one batch on 2026-08-30 and now carry `best_frame_ts`; all clips captured in the 14 days since also carry it. Older clips outside that window keep their fixed-10% thumbnails (forward-only, by design).
- **Risk accepted**: a truncated-verdict degrade is not auto-recovered — `detection_attempted_at` is stamped either way, so reconcile/backfill skip it and it stays degraded until a deliberate re-score. The token bump (1.5) is the primary mitigation, not retry.
- **Q2 resolution empirically verified**: 4096 tokens, 0/10 truncated on a pressure test of the most-verbose recent clips (954–1295 response chars).
