---
status: complete
created: 2026-09-27
updated: 2026-09-27
impact: low
effort: med
risk: med
depends_on: []
related: ["feed-surface-polish"]
---

# Base UI controls

Shipped 2026-09-27 (`3ecfb90`). The clip dialog, feed inputs, filter chips, tag list, and download menu use `@base-ui/react` 1.8.0. Class names and the look stay; the keyboard behavior comes from Base UI.

## Why

- **Why it mattered**: the modal claimed `aria-modal` without trapping Tab, and the filter chips and co-op segment buttons were hand-rolled toggles.
- **Why now**: full shadcn was rejected because Tailwind v4 does not share a pipeline with this SCSS. Nobody was blocked. Pipeline and review screens were out of this slice.
- **Settled**: `@base-ui/react` primitives only. No Tailwind, no shadcn CLI, no separate Radix package. Pin `1.8.0`. `date-fns` is an optional peer and was not added.
- **Settled**: convert a control when Base UI has that control and the behavior is real — Dialog, Input, ToggleGroup, Checkbox, Popover, Menu. `feed-surface-polish` still owns date/search height and the focus ring.
- **Settled**: search, the from/to dates, the clip-title input, and the detail tag input are `Input`. Dates stay `type="date"` with the browser picker. No calendar component and no new "Date" label. Native `min`/`max` only gray the calendar, so an inverted typed range is refused in `onValueChange` and the field snaps back.
- **Settled**: `Toggle` and `ToggleGroup` values are strings. Game and user ids convert at the boundary. Game and user chips may be empty. Recent/By game, Featured, Audio, Layout, and the nudge-target picker `details.cancel()` an empty next value.
- **Settled**: the tag filter is `Popover` + `Checkbox`, and the download menu is `Menu`. Both require `Portal`. The `Positioner` owns placement (`side`, `align`, `sideOffset={8}`). Popup classes keep surface styles only.
- **Settled**: the download menu portals into `.vdl` (`container` is the ref object), stays controlled by `downloadOpen`, and uses `modal={false}` so the default fixed backdrop does not cover the page. Items are `Menu.LinkItem` with `closeOnClick`.
- **Settled**: the tag popup keeps Base UI's dialog role and `aria-label="Filter by tag"`. Do not set `role="group"` on `Popover.Popup`.
- **Settled**: `Dialog.Popup` `finalFocus` is the element focused on the modal's first render, so a scrim click returns focus to the opening card. Close is `Dialog.Close`. "Full page" stays a normal button. `window.confirm` still guards unsaved edits.
- **Settled**: one Escape closes the top popup only. The delete confirm's capture-phase listener in `useDismiss.ts` still runs first and keeps `stopPropagation()`.
- **Settled**: a `ToggleGroup` is one tab stop. Layout stays inside the `feed-surface-polish` disclosure; the toggles live inside it.
- **Settled**: left alone — the mobile filter sheet, the delete confirm, textareas, the scrubber and transport, the synced clock, native `<details>`, native `title` tooltips, and the pipeline/review UI.

## Verified

- `npm run build` in `frontend/` passed after the rebase onto `f8200a7` (2026-09-27).
- Local feed at `http://127.0.0.1:5180` (2026-09-27): game and user chips toggle, Recent/By game stay pressed on a second click, search narrows the feed, Escape and a scrim click close the dialog and return focus to the card, Featured and Side stay pressed on a second click, and the download menu shows Web · 720p and Original with no page dim. A typed To date before From snaps back. The tag check is a small tick centered in the square.

## Accepted limitations

- Tab staying inside the dialog was not confirmed. This browser's Tab key does not move focus.
- Not walked by hand: unsaved-edit confirm, delete-confirm Escape, arrow-key seek, and Full page / Back.
- A download-menu item was not chosen. Either choice starts a download, and Original has no capture file on this Mac.
- The nudge-target group was not exercised. The co-op clip used for the pass has two tiles.
