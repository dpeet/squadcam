# Battlefield 6 HUD text templates

Grayscale crops matched by NCC (score >= 0.6) inside the search boxes in `hud/games.py`. Each was cut once from a 1280x720 rendition with the HUD timeline spike's `make_templates.py` method (`bench-results/hud-timeline-spike-2026-10-13/`): one exact-seek frame, the box below, converted to grayscale. Key glyphs are left out of every box, because keybinds differ per PC.

| File | Source clip | Time | Box (x, y, w, h) | What it marks |
|---|---|---|---|---|
| `deploy.png` | 294 | 5.0 s | (1100, 667, 72, 20) | The DEPLOY button on the deploy screen |
| `customize.png` | 294 | 5.0 s | (67, 670, 82, 15) | CUSTOMIZE, bottom left of the deploy screen; present during the pre-deploy countdown, when the DEPLOY button is a timer |
| `player_card.png` | 307 | 4.5 s | (1071, 677, 96, 18) | The PLAYER CARD prompt shown from the instant of the down |
| `damage_log.png` | 307 | 6.5 s | (1101, 676, 95, 18) | The DAMAGE LOG prompt shown while the killer card is open; gates the killer-card OCR |

Re-cut them the same way (and bump `GameHud.version`) when a game update moves or restyles the prompts.
