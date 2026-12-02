# Squadcam — UI prototype (build reference)

A clickable, hi-fi prototype of the Squadcam UI, authored with the `/design` canvas and
kept here as the **visual + behavioral reference for building the real frontend**
(`../../../frontend`, Vite + React + TS + SCSS). These are **not React** — they're
[Design Components](https://design.md) (`.dc.html`: HTML + handlebars + a small logic class).
Translate them to React/SCSS; don't import them.

## Files

- **`App.dc.html`** — the desktop app in one routed artboard:
  - **Feed** — search, Game/User chips + a select2-style **tag** filter, `#tags` on cards,
    **Recent / By-game** grouping (cover-art section banners), co-op stacked-deck cards.
  - **Clip view** — every card opens a **modal** in the co-op/detail layout (player + same-fight
    rail + title/meta/actions); a **Full page** control renders the same layout standalone
    (the public-link / deep-link view).
  - **Pipeline** — Queued→Processing→Ready→Posted + Needs-a-look / Failed; status tabs; row
    actions (Post, Retry); **Review** opens the edit/detection/trim modal.
  - **Review modal** — the D10 human-in-the-loop surface: confidence, category, AI reason +
    caption, AI-vs-user tags, capture-time, the confidence-ladder rung (Shadow → DM-first →
    Auto-post), trim, and Post/Skip.
- **`MobileFeed.dc.html`**, **`MobileDetail.dc.html`** — the responsive story: one-column feed
  with a filter Sheet; co-op rail as the one sanctioned horizontal scroller.
- **`canvas.json`** — canvas layout (positions, launch view) for the `/design` editor.

## Token source of truth

`../../../DESIGN.md` is normative. Its tokens are wired into the frontend at
`frontend/src/tokens.scss` (the `--sc-*` custom properties). A canonical machine export
(category-prefixed naming) sits at `../tokens.generated.css`; regenerate with
`npx @google/design.md export DESIGN.md --format css-vars --prefix sc`. The `.dc.html`
class styles show the exact token usage and layout for each component — read them alongside
`DESIGN.md` when building.

## Stand-in assets (not in this dir)

Thumbnails are tone-mapped frames from the real BF6 clips in `docs/reference/video_reference/`;
game cover art is real Steam capsule art. The real app uses real clips + SteamGridDB (R7/G3),
so those assets are intentionally not copied here — the `.dc.html` reference them by class only.

## Deliberate overrides vs DESIGN.md (pending ratification)

The prototype breaks three DESIGN.md guardrails at the owner's request — fold into
DESIGN.md / DESIGN_RATIONALE.md before or during the build so they aren't "corrected" back:

1. **All-four chamfered card corners** (DESIGN.md says never chamfer all four).
2. **Card-hover glow** — gold on regular cards, teal on co-op (glow is otherwise fenced to 4 uses).
3. **`filter: drop-shadow()` for the glow/lift** — because `clip-path` (the chamfer) clips
   `box-shadow`, so the two can't coexist.

## Live canvas

Interactive version (published Artifact, private to the owner's Claude account — share from
the page's share menu to give others access):

**https://claude.ai/code/artifact/85ecc76f-71f0-4f29-9993-ca3436e1944a**

The URL is stable across republishes. The `.dc.html` files here are the durable in-repo
snapshot for build reference; to re-edit the live canvas, `--extract` it with the `design`
skill (the artifact is the editable source of record, these files are a point-in-time copy).
