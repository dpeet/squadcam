---
status: complete
created: 2026-09-01
updated: 2026-09-01
impact: med
effort: low
risk: low
depends_on: []
related: [coop-synced-player-build-brief-2026-09.md, coop-synced-player-2026-09.md, branded-video-controls-2026-09.md]
---

# Co-op Player Polish — countdown + fullscreen

Two teammate-reported items (stormiercoast55, live-testing 2026-09-01) on the shipped co-op synced player (`frontend/src/SyncedPlayer.tsx`), both frontend-only. Shipped to prod on the server 2026-09-01.

## Why

- **Why it mattered**: the synced player is N `<video>` tiles in one `.cv__sync` container, so native browser fullscreen on a single `<video>` only fullscreens that one tile — there was no fullscreen for the composed view at all (the teammate's "2 players in a trench coat" bug). Separately, a waiting later-joining tile showed only a static `starts 0:21`, with no sense of imminence.
- **Settled — fullscreen targets `.cv__sync`** (stage + transport), not a tile, mirroring `VideoPlayer.tsx`'s handler. Dropped VideoPlayer's `webkitEnterFullscreen` fallback deliberately: it only works on a single `<video>`, which is exactly the bug being fixed. iPhone Safari can't element-fullscreen a `<div>`, so the button is gated behind `document.fullscreenEnabled` and doesn't render there — accepted limitation, not a regression.
- **Settled — countdown rides the existing clock.** `displayTime` already ticks ~10fps in the rAF loop (`DISPLAY_TICK_MS`), so the number counts itself down with no new timer; paused-before-start keeps the static `starts m:ss`.

## What shipped

- **Countdown**: a waiting tile shows a big `5→1` count (`Math.ceil(tOffset − displayTime)`) in its last 5s before the window opens, replacing the static `starts m:ss`.
- **Fullscreen**: a transport-bar button requests fullscreen on `.cv__sync`; `.cv__sync:fullscreen` CSS fills/letterboxes the stage across all four layouts (PiP/Side/Stack/Focus) with the transport + Featured/Audio/nudge controls reachable.

## Verified / accepted

Reviewed by a 5-model peer panel (codex, gemini, Fable 5.1, 2× Opus) plus headless-Chromium screenshot checks; no Critical/High. Countdown math holds at every boundary (never 0/6/negative; clean 5→1). Applied fixes:

- **Stack fullscreen**: `align-content: safe center`, not `place-content: center` — plain centering clipped the top tile above the scroll origin where scrolling couldn't reach it (screenshot-confirmed; one of four reviewers caught it).
- **PiP/Focus fullscreen**: center the wrapper + cap the block stage to the featured tile, so the PiP inset stays attached on taller-than-16:9 screens instead of floating in the void below.
- **iPhone Safari**: no composed fullscreen (element FS is video-only there) → button hidden via `document.fullscreenEnabled`.
- `requestFullscreen`/`exitFullscreen` wrapped in try/catch; countdown number carries an `aria-label` ("starts in N") for screen readers.
