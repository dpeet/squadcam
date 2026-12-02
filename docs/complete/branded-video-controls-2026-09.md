---
status: complete
created: 2026-08-24
updated: 2026-09-08
impact: low
effort: med
risk: low
depends_on: []
related:
  - docs/complete/design-parity-2026-08.md
  - docs/design/prototype/README.md
  - frontend/src/VideoPlayer.tsx
  - frontend/src/ClipDetail.tsx
---

# Branded video controls

Replaced native `<video controls>` with Kill Feed chrome: gold progress, hex scrubber knob, volume / PiP / fullscreen. Spun out of design-parity G7 (deferred 2026-08-23).

## Why

- **Why it mattered**: native browser chrome was the last obvious mismatch with the design prototype. Cosmetic — playback already worked.
- **Settled**: native `<video>` + overlay chrome, not vidstack/media-chrome — the Media element API already covers seek/volume/fullscreen. Hex knob uses `filter: drop-shadow` matching `--kf-glow-gold` because `clip-path` clips `box-shadow`. No quality/speed/PiP-settings menu, no half-skin of native controls.

## What shipped

- Custom control bar (`.vctrls`/`.vscrub`/`.vtrack`/`.vprog`/`.vknob`/`.vbig`) over the rendition player in `frontend/src/VideoPlayer.tsx`, gradient scrim, hex knob via `clip-path: var(--kf-hex)` + `--kf-glow-gold` drop-shadow.
- Keyboard (space to play/pause, arrow-key seek/volume, f/m for fullscreen/mute) and mobile (tap-to-toggle chrome, distinct from tap-to-play) without breaking native fullscreen or PiP.

## Verified / accepted

- Landed 2026-08-24 (`eb23cbb`, `aabfa96`), extended 2026-09-01 for the co-op synced player.
- Confirmed live on the server 2026-09-08: `.vknob` compiled into the running container's frontend bundle.
