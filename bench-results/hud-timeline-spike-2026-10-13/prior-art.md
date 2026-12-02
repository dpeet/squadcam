# HUD event timeline — prior art brief (2026-10-13)

Gemini grounded web research (route `agy`, subscription leg), reshaped by a Sonnet agent that opened the four load-bearing URLs. Everything marked *unverified* came back as an inline model-written link that was not opened; treat those as leads, not facts.

## BF6 HUD readers

- **Segra** — https://github.com/Segergren/Segra/blob/main/Backend/Games/Battlefield6/Battlefield6Integration.cs (opened). Crops as fractions of the screen, scaled to a 2160 px reference height:

  | Region | X | Y | W | H |
  |---|---|---|---|---|
  | Label row | 0.15 | 0.692 | 0.30 | 0.063 |
  | Ribbon | 0.18 | 0.58 | 0.24 | 0.055 |
  | Skull | 0.30 | 0.624 | 0.12 | 0.076 |
  | Killer card | 0.79 | 0.61 | 0.20 | 0.365 |

  Vocabulary: KILL, HEADSHOT, "KILL x2", DOUBLE KILL, TRIPLE KILL, QUAD KILL, MARAUDER (5+); death-card keywords PLAYER CARD, DAMAGE LOG, FOE. KILL allows 1 edit and HEADSHOT 2 (fuzzy match); the skull is template-matched. Source comment: "Detects kills and deaths from the HUD, Battlefield 6 has no log or API for them." The 250 ms poll, local-mean subtraction, horizontal-line erasure and a 14x17 NCC at 0.8 are attributed to `Backend/Games/OcrIntegration.cs` (*unverified*).
- **mydnic/battlefield6-highlights-auto-clip** (MIT) — https://github.com/mydnic/battlefield6-highlights-auto-clip (opened): `cv2.matchTemplate` against `templates/kill_box.png` and `templates/headshot_skull.png`. Its write-up (*unverified*, https://mydnic.be/post/how-i-built-an-automatic-highlight-clipper-for-battlefield-6-python-opencv-ffmpeg) reportedly found brightness thresholding gave false positives and text matching collided with same-font cards (DEFENDING, SQUAD SAVIOR); the fix was matching the orange headshot skull icon, a tall ROI, and deriving multikills from timestamp clustering. Thresholds 0.72/0.88, 6 s multikill clustering, working width 1280 (*unverified*).
- **luandev/batlefield_killefeed** (MIT) — https://github.com/luandev/batlefield_killefeed (opened): scans ShadowPlay recordings, detects kill-feed white boxes, builds an indexed timeline (kills, multikills). Config ROI stored as percentages, default x 0–35 %, y 65–90 %, picked visually with a `set-roi` command. Other numbers (brightness threshold 200, 3x3 morphology, contour area 100–5000, 3 fps sampling, 0.8 s grouping) are *unverified*.
- **Overwolf GEP** — https://dev.overwolf.com/ow-native/live-game-data-gep/supported-games/battlefield-6 (opened): match_start, match_end, elimination, knockdown, round_outcome, `scene` (lobby/ingame/summary). Live in-game hook only; useless for recordings.

## No official event API

Segra's source comment above is the only cited statement. tracker.gg / gametools give aggregate career stats; Portal rules have no outbound HTTP (*unverified*).

## Icon map

No published BF6 kill-feed weapon-icon atlas was found. The repos hand-crop icons from clean stills. Ribbon labels beyond Segra's list (TRAPPER, FLYING ACE, SQUAD SAVIOR, PROTECTOR) came with generic citations only (*unverified*).
