---
status: define
created: 2026-10-14
updated: 2026-10-15
impact: med
effort: med
risk: low
depends_on: []
related: [../complete/hud-event-timeline-2026-10.md, ../../bench-results/hud-vision-cases/README.md, ../../bench-results/hud-inventory-2026-10-14/sonnet-vs-ocr-trial.md, ../../bench-results/hud-inventory-2026-10-14/README.md]
---

# HUD vision suite in llm-bench — score vision models on the HUD hard-case set

Add a Squadcam HUD suite to `../llm-bench/vision_test` that runs vision models (Sonnet, Codex Luna, Gemini 3.8 Flash, Jev, the DGX router's models) against the owner-verified HUD hard-case set at `bench-results/hud-vision-cases/` and shows the results in the existing console at `llmbench.example.com/vision/` as a new dataset.

## Why

- **Why it matters**: the blinded trial on 28 hard frames (2026-10-14, Opus judge viewing every frame, `sonnet-vs-ocr-trial.md`) found the current inventory method — full-frame RapidOCR plus one DGX-router vision call — right on 214 of 419 elements against ~360 for Sonnet (unaided 359, OCR-hinted 362), mostly because the DGX model misread what elements mean. Which model reads the HUD best decides the HUD inventory's interpretation pass, and later any model-read element of the HUD reader, so the comparison should be a reusable, re-runnable benchmark rather than a one-off judge's opinion.
- **Why now**: the hard-case set exists (28 cases, 417 elements, commit 3d9f68f) and the full-history HUD inventory will add more hard cases; the owner's eye-review pass on the review page (claude.ai/artifact/FEpAN42gHR1iERFAA35i3V) turns its seeded answers into verified references, which is what the suite scores against.
- **Settled — score by eye first, build the suite after** (Devon, 2026-10-14): the review page is the temporary scoring tool now; the suite waits for verified references, because a suite built today would only score models against the Opus judge's reading (a same-family opinion on Sonnet), and the review pass shows which element kinds and error types the scorer must weigh.
- **Settled — run inside llm-bench, don't copy its console here**: llm-bench's `explorer/` is a ~108 KB results console tied to the visitor-alert schema; a Squadcam dataset added to its `RUNS` registry reuses the matrix and case views and the live deployment, where a copy would need its scoring rewritten and then drift. The todo lives in Squadcam for now (Devon, 2026-10-14) because the cases and their verification live here.
- **Settled — frames may go to cloud vision models for this benchmark** (Devon, 2026-10-14: "it would also be fine (generally) to get gemini flash 3.8 or codex luna 6 involved. Maybe even Jev"), through llm-bench's own API keys — never Squadcam's production Gemini fallback key, whose free-tier daily quota is the production fallback's budget.

## Plan

- [x] 1.1 Owner eye-review pass on the review page; pull the verdicts back (ArtifactData `list` on `verdicts` with `query.limit: 1000`, then `python3 bench-results/hud-vision-cases/apply_verdicts.py <dir> --dry-run`, then without `--dry-run`) and commit the verified `reference/`.
  - As built: pass 1 (f4e7bda) and pass 2 (c07d180) plus Devon's four typed readings (267 e03/e04, 301 e08, 304 e06) are applied to `reference/` (23 verdicts, 18 cases, 1 Skip left); 91 items remain (tier B 23, C 30, D 38); finish B, then D's 28 random spot-checks, and treat C as optional because nothing consumes those elements (the review page orders the tiers A, B, D, C).
- [ ] 1.2 Add the full-history inventory's hard cases (frames where the model passes disagree) to the set and queue them on the review page.
- [ ] 2.1 llm-bench HUD suite: a case loader for this `cases.json` (llm-bench's case model rejects unknown fields and requires the doorbell-camera ones), a run path that calls the provider layer with the HUD answer schema instead of the visitor answer format, and a `--suite squadcam-hud` (or equivalent) entry in `run_suite.py`.
- [ ] 2.2 HUD scorer: match elements by box overlap and text; per element kind (kill feed, centre banner, ribbons/XP, squad list, chat, objective/timer/counters, vehicle HUD, killer card/deploy/downed, minimap/compass, ammo/gadget) report correct / wrong text / wrong meaning / missed / invented, plus character-level text accuracy, weighted by what the review pass showed matters.
- [ ] 2.3 Confirm llm-bench's `GEMINI_API_KEY` is not Squadcam's production key before the first Gemini run.
- [ ] 3.1 Run Sonnet, Codex Luna, Gemini 3.8 Flash, Jev and the DGX router's resident vision model; add the result file to `explorer/app.js` `RUNS`; adjust the Decision tab's visitor-specific wording for this dataset.
- [ ] 3.2 Record the winner per element kind in this todo and feed it into the HUD inventory's interpretation pass and the HUD reader's next batch.
