---
status: complete
created: 2026-08-22
updated: 2026-08-24
impact: med
effort: med
risk: low
depends_on: []
related:
  - docs/todo/manifest-execution/README.md
  - docs/complete/branded-video-controls-2026-09.md
  - docs/design/prototype/README.md
  - DESIGN.md
---

# Design Parity (production → prototype)

Shipped 2026-08-23. Closed the detection-independent frontend gaps from the 2026-08-22 screen-by-screen audit (artifact `088b4bd1`). Live at `killfeed.example.com` (verified 2026-08-24): co-op rail in the modal, deck cards, human offsets, Share + Full page, Tags filter, Recent/By-game grouping, GAME/USER labels, mobile filter sheet.

## Why

- **Why it mattered**: The bones already matched the prototype — brand, chamfered gold-glow cards, feed grid, hex avatars, deep-linkable modal + standalone page, edit-in-place, Post/Posted. What was missing was the differentiation: co-op is the product's headline and rendered as a lone badge with no rail in the modal, and the detail/filter surfaces read thinner than the design.
- **Why then**: The audit surfaced these with no tracked home — `manifest-execution` 2.6 had been checked off with remaining deviations only "recorded in-code." Co-op was live-exercisable on a real cross-owner group (group 142, 4 clips, 2026-08-22), so the gaps were visible on real data — not blocked on Sam's Orion sync.
- **Settled**:
  - **Scope boundary** — Pipeline (G1) and Review/detection/trim (G2) stayed in `manifest-execution` Phase 3. Empty tag pills (G13) and filename-derived titles (G14) are detection outputs, also Phase 3. This slice was detection-independent parity only.
  - Native `<video controls>` was functionally complete; **branded control bar (G7) deferred** (Devon, 2026-08-23) as the one item needing real React player state. Spun to [`branded-video-controls-2026-09.md`](branded-video-controls-2026-09.md), shipped 2026-08-24.
  - **Shared `CoopRail`** extracted and rendered by both `ClipModal` (two-column grid) and `ClipPage`.
  - **Token vocabulary** — port prototype CSS by translating names to the frontend's collision-free set; no new tokens, no `--kf-color-*` export.
  - **3 deliberate prototype overrides** kept as-is (don't "correct" to DESIGN.md literal prose): **O1** desktop cards chamfer all four corners; **O2** every card glows on hover (gold / teal co-op); **O3** `filter: drop-shadow()` not `box-shadow` on `clip-path`-cut surfaces.

## What shipped

| Phase | Scope | Status |
|---|---|---|
| 1 — Co-op signature | rail-in-modal, deck card, chip/blurb/human offsets (G3–G5) | done 2026-08-23 |
| 2 — Detail actions | Share, Full-page button (G6, G8); G7 spun out | done 2026-08-23 |
| 3 — Filter bar | Tags, grouping, labels, mobile Sheet (G9–G12) | done 2026-08-23 |

- [x] 1.1 G3 — same-fight rail in the watch modal (`CoopRail.tsx`)
- [x] 1.2 G4 — co-op feed card variant (stacked deck + teal hover)
- [x] 1.3 G5 — co-op detail texture (chip, blurb, `m:ss earlier/later`)
- [x] 2.1 G6 — Share (`navigator.share` + clipboard fallback; swaps to R12 `/s/:token` when 2.5 lands)
- [x] 2.2 G8 — Full-page chip in the modal header
- [x] 2.3 G7 — branded video controls — **deferred**, shipped as [`branded-video-controls-2026-09.md`](branded-video-controls-2026-09.md)
- [x] 3.1–3.4 G9–G12 — Tags filter, Recent/By-game grouping, GAME/USER labels, mobile filter sheet
