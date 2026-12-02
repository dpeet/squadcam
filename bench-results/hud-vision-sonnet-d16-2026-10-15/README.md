# D16: Sonnet unaided over the 1,656 full-history BF6 frames

Runs Claude Sonnet (`claude-sonnet-5-5`), unaided (no OCR hint), over every frame named in [`../hud-inventory-2026-10-14/frame_selection.json`](../hud-inventory-2026-10-14/frame_selection.json) (1,656 frames over 282 clips, from 2706da2), to build the llm-bench reference ([`docs/todo/hud-vision-suite-llm-bench.md`](../../docs/todo/hud-vision-suite-llm-bench.md); hold condition in [`docs/complete/hud-event-timeline-2026-10.md`](../../docs/complete/hud-event-timeline-2026-10.md) Open Questions D16: launch only after 4.1, 4.2 and 4.4 have landed). It is the one approved Anthropic frame egress of 2026-10-14; it writes nothing to production code, the live DB or the hud-vision-cases reference.

## How it reproduces the 28-frame trial

The [blinded trial](../hud-inventory-2026-10-14/sonnet-vs-ocr-trial.md)'s M1 ran Sonnet as a Claude Code subagent (`claude-sonnet-5-5`) that Read each frame and answered the trial's `SCHEMA.md` element-listing prompt in its UNAIDED variant (the OCR hint replaced with `(none)` and "use them for text and" dropped), plus the subagent brief's instructions: text exactly as shown, mark unreadable text instead of guessing, be exhaustive, a confidence per element. `run.py` sends that same text (`TASK`) through the same path headless: one `claude -p --model claude-sonnet-5-5 --tools Read --safe-mode --strict-mcp-config` call per frame, billed to the Claude subscription, no API key. Two differences from the trial: the frame comes from the **source capture** rather than the 720p rendition (as the D16 wording asks; the Read tool downscales large images, so a 4K source costs only ~900 more input tokens than a 720p one and Sonnet does not see native 4K), and the prompt names the frame's real size instead of "1280x720" (boxes stay on the 0–1000 grid).

Frame extraction reuses [`../hud-vision-cases/extract_source_frames.py`](../hud-vision-cases/extract_source_frames.py)'s `probe`/`decode` (HDR tone-mapped with process.py's filter): the source is decoded at the manifest's `t` + k/fps for k in −2..+1, and the k whose 1280x720 downscale is closest (mean absolute pixel difference) to the rendition's frame at `t` is kept. JPEGs (q92, 4:4:4) go to `~/.cache/kf-d16/frames/` (`KF_D16_FRAMES` overrides), outside the repo and the Resilio tree; the DB is opened `mode=ro` and the source is only read.

## Output

`out/<clip>_<i>.json`, one per answered frame: `clip_id`, `i`, `t`, `variant: "unaided"`, `frame` (source file, size, HDR, chosen offset and MAE per offset, JPEG sha256), `call` (model, usage, CLI-reported cost, wall time, attempt), then the answer: `screen_state`, `vehicle`, `mode_hint`, `elements[{name, kind, box, text, meaning, confidence}]`, `notes`. A failed frame writes nothing in `out/` (it is logged in `run.log` and retried by the next launch), so completion is the file count.

## Run

```
tmux new-session -d -s kf-d16 'cd <repo>/bench-results/hud-vision-sonnet-d16-2026-10-15 && uv run run.py 2>&1 | tee -a console.log'
```

Self-resuming: a relaunch skips frames whose output exists. Concurrency 4 (the cap). A failed call (CLI error, 429/overload/usage limit, unparseable answer, 600 s timeout) retries up to 6 times with backoff 30 s → 15 min. Progress and completion:

```
ls bench-results/hud-vision-sonnet-d16-2026-10-15/out/*.json | wc -l    # done at 1656
cd bench-results/hud-vision-sonnet-d16-2026-10-15 && uv run run.py --summary
```

## Smoke (2026-10-15, 4 frames: 3_0, 3_2, 3_4 from a 720p HDR AV1 source, 282_0 from a 4K h264 source)

All four answered on the first attempt with well-formed JSON (19–24 elements, plausible ticket counters, kill feed and flags against the frame's OCR); every chosen source frame was k=0 with a clear MAE minimum. Per frame: ~9.8k input tokens (5.9k cache read, 3.9k cache write, the image plus the CLI's system prompt), ~2.1k output, 16–23 s per call, CLI-reported $0.034–0.048. Estimate for 1,656 frames at 4 workers: ~16M input tokens (mostly cache), ~3.5M output, ~$65 CLI-reported (subscription-billed), and about 2.5–3.5 h wall (call plus up to ~12 s of 4K extraction per frame), longer if the subscription's usage window throttles it.

## Results (full run, 2026-10-15 05:47–08:47 UTC)

- **1,623 of 1,656 frames answered**, all by `claude-sonnet-5-5`; the 33 unanswered frames are every frame of clips 140, 141, 143, 145 and 146, whose source captures no longer exist (checked read-only against the live DB's `original_path`), so a relaunch cannot recover them and no rendition was substituted, because D16 measures the source.
- Tokens: 6.5k input, 10.74M cache read, 5.67M cache write, 3.45M output (per frame ~6.6k / 3.5k / 2.1k output); $58.27 CLI-reported, subscription-billed; wall per call median 17.5 s, max 34.5 s; ~3 h at 4 workers alongside the HUD acceptance runs.
- Screen states read: gameplay 1,302, down 91, deploy 67, menu 63, other 41, spectate 34, killcam 12, scoreboard 9, black 3, loading 1; mean 19.2 elements per frame.
- Not yet done: scoring against the eye-reviewed reference (`hud-vision-cases/reference/`, updated by 4.4) and the llm-bench reference build (hud-vision-suite-llm-bench.md), because the trial's scorer was an Opus judge, not a committed script.
