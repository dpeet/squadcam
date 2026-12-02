---
status: discover
created: 2026-10-16
updated: 2026-10-16
impact: med
effort: low
risk: low
depends_on: []
related: [../complete/hud-event-timeline-2026-10.md, hud-vision-suite-llm-bench.md, detection-tuning.md]
---

# HUD weapon-icon class — stop a misread icon from naming the clip

The HUD reader sends each new owner kill-feed line's row crop to the DGX router once (`timeline.classify_owner_icons`, prompt `_ICON_PROMPT`) and stores the answer as the kill's `icon_class` (`gun`, `sniper`, `gadget`, `launcher`, `vehicle`, `melee`, `squad_wipe`, `environment`, `unknown`). The facts block passes those classes to detection, whose prompts rank the facts above the frames, so a wrong class becomes the verdict's wording. This todo makes the class right more often, or stops it from overriding what the frames show.

## Why

- **Why it matters**: on the first live night (2026-10-16) clip 315 (deleted 2026-10-16) was a shotgun double kill, and both owner lines came back `sniper`; the facts block said "weapon icons (model-read): 2 sniper", and the verdict titled it "Sniper Double, Both To The Dome" and described lining up the scope. The prompt defines sniper as "long rifle with a scope", and the shotgun carried an optic. The kills, times and story span were right; only the weapon was wrong, but it is the part the clan reads first.
- **Why now**: it is the one HUD gap from the live run worth fixing (the rest stayed Low in [hud-event-timeline](../complete/hud-event-timeline-2026-10.md)'s known gaps), and DGX bench runs are free under the standing approval for sending clips to the DGX router (AGENTS.md).
- **Settled**: decide on measurement, not by editing the prompt blind, because the acceptance floor depends on the same call (309's icons must stay ≥ 2 sniper + 4 gadget from the source).

## Plan

- [ ] 1.1 Build a labeled set of owner row crops with known weapons: 309's six lines (2 sniper, 4 C4, from `tests/fixtures/hud_truth.json`), new live clips with a shotgun, SMG or scoped rifle (the weapon read from the killer card or by eye), cut with `timeline.owner_row_crops` from the production reader's frames.
- [ ] 1.2 Bench the current `_ICON_PROMPT` on that set through the DGX router, ≥ 2 repetitions per crop, counting confident-wrong answers separately.
- [ ] 1.3 Bench the two candidate fixes against it: (a) prompt wording that separates a scoped shotgun or rifle from a sniper rifle (or a `shotgun` class), (b) facts wording that ranks a model-read weapon class below what the frames show while names, counts and times stay authoritative.
- [ ] 1.4 Ship the better option, rerun the slow acceptance test's icon floor, and record the before/after numbers here.
