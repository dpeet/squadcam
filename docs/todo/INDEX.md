# Todo Index

Priority-tiered index of every active todo in this folder, maintained by `~/.claude/scripts/todo_index_drift.py` against each file's YAML frontmatter.
Priority is derived (impact: high=P0, med=P1, low=P3; +1 tier if effort is high; +1 tier if risk is high), so edit `impact`/`effort`/`risk` in the todo file and re-run the script rather than hand-sorting rows. A hand-edited priority that disagrees with the derivation is kept as a manual override.

Check drift: `uv run ~/.claude/scripts/todo_index_drift.py` — rewrite tables: add `--fix`.

## P0 — Now

| Todo | Status | I | E | R | Notes |
|---|---|---|---|---|---|
| `batch-upload-pipeline-frailty` | discover | high | med | low | Research from 2026-09-09 incident: (A) why Sam's clips weren't uploading, (B) did the batch (clips 277–283) cause the DGX unreachables. Correlation confirmed, causation not proven. |
| `media-pipeline-speed-quality` | define | high | med | low | Speed Pass follow-through: A ships the output-identical wins (linear-light 720p HDR chain, HUD QSV decode + 3×2 OCR workers, m4a ASR); B fixes bit starvation in captures and renditions on index-aligned VMAF; C picks the OCR setup on the expanded truth set (RapidOCR variants first). |
| `slack-rich-cards` | develop | high | med | low | Card, moment timeline and co-op angles on the DM card and channel post (Slack's 2026 `card`/`data_visualization`/`data_table` blocks). Render spike passed on desktop and phone 2026-11-13. Link unfurls moved to `slack-work-objects`. |

## P1 — Next

| Todo | Status | I | E | R | Notes |
|---|---|---|---|---|---|
| `auto-editor` | develop | high | low | low | Trim each clip to its story: junk cuts automatic before publication (anchored on HUD events), sure story cuts offered as Trim / Keep whole on the DM card and clip page, edited copy at `media/edited/`, source untouched. Live in prod since 2026-10-15; 7.3 passed on live clips 2026-10-16 (junk cut + Undo, Trim + Undo, Keep whole). Open: 7.4 a week of monitoring queries (through ~2026-10-22), 7.5 Undo from story cut back to a junk cut. Kept at P1 (derived P0 from the low remaining effort) because what's left is monitoring. |
| `detection-tuning` | blocked | high | med | low | Precision across games (per-game prompt library, multi-pass rescore, transcript-as-clock) + calibration log. BF6 prompt landed. 2026-09-29/30 fixture bench (production 18/36; Swift Flash-Next seqdelta 12/12 on the hard clips) put a live-path model/method change on the table (item 4). Paused: 4.1 waits on the Swift Flash-Next violet1 H100 spike. P1 override (derived P0) because it is gated, not "do now" |
| `manifest-execution` | develop | high | high | med | Master todo. P1+P2 live (R12 delayed). P3/D10 v1 live. Open: 3.4 review modal, 3.5 roster seed, 3.6 per-game, deferred 1.11/0.4. `orion` synced 2026-08-24. |
| `detection-redetect-ui` | define | med | low | low | Surface the degrade reason (from `detection_json`) on the detail view. The re-run button moved to `clip-reanalyze` (shipped 2026-09). |
| `feed-surface-polish` | develop | med | low | low | Design-review follow-ups: time-only fallback titles, no AI tag badge, title tooltip, date inputs + focus ring, layout/nudge disclosure, waiting-tile thumbnail. |
| `hud-weapon-icon-class` | discover | med | low | low | The HUD reader's DGX weapon-icon class called a scoped shotgun `sniper` on a live clip (2026-10-16) and the verdict title repeated it, because the facts block outranks the frames. Bench the icon prompt on labeled owner row crops (≥ 2 reps) against softening the facts wording, then ship the better one; split out of the archived hud-event-timeline. |
| `openai-asr-retest` | backlog | med | low | low | Due before 2027-02-26 (whisper-1 shutdown): re-test gpt-transcribe on clip 369, which returned empty text on game audio. |
| `hud-vision-suite-llm-bench` | define | med | med | low | Score vision models on the HUD hard-case set in llm-bench; eye-review done; waits on scoring the D16 frames against `reference/` and building the llm-bench suite (2.1, 2.2) |
| `slack-work-objects` | develop | med | med | low | Work Object clip card on pasted links and bot posts, side panel embedding the clip page with its player. Spike passed 2026-11-13 on the Free plan (desktop on tailnet, phone on home LAN); manifest live; link-unfurl cards, the Post button, the side panel and the signed public embed are coded; live checks remain. |
| `public-release` | develop | med | med | med | Clean in place and work in public: runtime values into config, an out-of-repo denylist guard (hook + CI), pseudonym scrub (trial 2026-12-01: ruff, ty and the build clean, 3 of 2,010 tests to hand-fix), fresh initial commit on a new public repo. D1–D7 decided. |
| `rename-to-squadcam` | develop | med | med | med |  |
| `rg-serving` | develop | med | med | med | Squadcam side of RG on-demand: 2 h warm-up on every clip, bulk before reanalysis batches, via router-next `auto-vision` and `POST /v1/bringup` (contract in the router's repo router_next/README.md). Phase 2.1–2.6 built (inert behind `SQUADCAM_RG_BRINGUP_ENABLED`); 2.0 preflight passed (live `ready`, 2026-09-30); 2.7 flag on and deployed; ported to router-next's `POST /v1/bringup`, live warm-up answered `serving` (2026-11-18). |

## P2 — Queued

| Todo | Status | I | E | R | Notes |
|---|---|---|---|---|---|
| `slack-app-home` | develop | med | med | low | Per-player Home tab: what's waiting on you, recent clip cards, your stats. Reuses the rich-cards builder. P2 override (derived P1): after Work Objects, by owner's order. |

## P3 — Backlog

| Todo | Status | I | E | R | Notes |
|---|---|---|---|---|---|
| `uv-cooldown` | define | low | low | low | Add `exclude-newer = "3 days"` to `backend/pyproject.toml` on/after 2026-10-20, once the 10-13 upgrade's locked versions are 3+ days old (sooner, `uv run` downgrades them). npm half already in `frontend/.npmrc`. |
| `slack-weekly-recap` | define | low | med | low | Monday recap to `#clips`: SQL stats, top published clips, co-op moments, a bar chart and a DGX-written paragraph; flag-gated, dry run as an owner DM first. |

