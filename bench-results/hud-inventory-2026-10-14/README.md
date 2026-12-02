# HUD inventory over the full Battlefield 6 history (2026-10-14)

Full-frame local OCR at 1 fps read every READY Battlefield 6 clip in the live DB (282 clips, 8,428 frames, 2.1 h of OCR), and the element catalog built from it is [`catalog.md`](catalog.md): 24 element groups the HUD reader does not read, ranked by value, the label-box vocabulary gaps, modes, rare situations (14 jet clips, 10 helicopter-pilot clips, 23 ground-vehicle drivers, 12 turret seats, 2 inferred boats, 6 spectate, 5 out of bounds) and a cross-check of the Gemini web-research list. Meanings in the catalog are **pending a model pass** over the frames named in [`frame_selection.json`](frame_selection.json) (1,656 frames, 5.9 per clip), because the DGX vision pass was dropped part-way: [`sonnet-vs-ocr-trial.md`](sonnet-vs-ocr-trial.md) found it wrong about what elements mean about one time in five.

It started as a 3-clip trial (294, 310, 292); the trial's method gaps were fixed and re-verified on those clips before the full run.

## Files

| File | What it is |
|---|---|
| `inventory.py` | Per clip: 1 fps frames from the untouched rendition, full-frame RapidOCR, screen tags, scene cuts, text regions, a frame pick list; writes `clips/inventory_<id>.json` and `raw/<id>.ocr.jsonl.gz`, deletes the frames. Self-resuming. |
| `clips/inventory_<id>.json` | Per-clip records (282 files); not in the tree, regenerate with `inventory.py` or `git show 4b37b8c:bench-results/hud-inventory-2026-10-14/clips/<file>`. `aggregate.py` needs them. |
| `raw/<id>.ocr.jsonl.gz` | Every OCR box (`i`, `t`, `text`, `conf`, `x0..y1`), 2.6 MB for all clips. |
| `aggregate.py` / `aggregate.json` | Cross-clip regions, a string index, per-clip mode and situation tags, cost totals; `--find "TEXT" …` is the fuzzy string search the catalog's counts come from. |
| `select_frames.py` / `frame_selection.json` | The frame manifest for the model pass: per clip the chosen frames with why each was chosen and that frame's OCR boxes. |
| `catalog.md` | The element catalog (hand-written from `aggregate.json` and `--find` output). |
| `web-research-gemini.md` | Unverified Gemini web research on BF6 HUD strings, cross-checked in the catalog. |
| `sonnet-vs-ocr-trial.md` | The blinded trial that dropped the DGX vision pass. |

Run everything from `backend/` with `uv run python ../bench-results/hud-inventory-2026-10-14/<script>.py`; usage is in each docstring.

## Method

Per clip, `inventory.py`:

1. Extracts 1 fps PNG frames from `renditions/<id>.mp4` (the untouched rendition, never an edited copy) into a scratch dir. Frame `i` is reported at its bin centre, `i + 0.483 s`.
2. Runs ffmpeg `scdet` (threshold 12) for scene cuts.
3. OCRs each whole 1280x720 frame with the reader's own engine (`hud.readers.ocr_engine`, 4 threads, scale 1).
4. Tags each frame's screen: `black` (mean luma ≤ 4), `deploy` (`CUSTOMIZE` on screen), `scoreboard` (`MATCH TIME` / `FULL SCOREBOARD`, or 2.5x the clip's median box count), else `gameplay`.
5. Groups boxes into **slots** (one stable text row: same screen, centre y within 5 px or 35 % of the text height, height within 30 %, a shared left/right/centre anchor within 10 px or half the width overlapping), matched against each slot's median geometry rather than a growing union box; then unions slots into **elements** (stacked rows with a shared anchor and a gap under 1.8 text heights, or one row split around an icon) only when the rows share at least 30 % of their frames.
6. Writes the compact JSON and the raw boxes, then deletes the frames (also on failure).

`aggregate.py` clusters the per-clip elements across clips by screen, text height and centre (`regions`), indexes every string, and tags each clip's mode from its own text: a deploy-screen or lobby title (`CARRIER STRIKE`, `BREAKTHROUGH`, `GAUNTLET: FIGHTER SWEEP`, `BATTLE ROYALE DUOS`) when one is on screen, else a HUD string that in this corpus only co-occurs with one family's titles (`#6 TO ADVANCE` with Gauntlet, `SELECT MISSIONS` with REDSEC Battle Royale, `OPERATIONAL SQUADS` with all-out warfare).

`select_frames.py` scores each frame of a clip: a text region first seen in the clip (more when its 10x10 screen cell carries persistent text in under 5 % of clips), a string new to its region (half weight in the kill feed), a centre-banner-row string, a vehicle or downed-screen word, a scene cut (more at scdet ≥ 20), the first frame of a text-poor run (under 40 % of the clip's median box count, not black), the first frame of a deploy or scoreboard screen. It keeps the best frames at least 2 s apart, up to a budget of 4 plus one per unusual signal the clip shows (rare cell, vehicle word, downed word, text-poor run, strong cut, deploy, scoreboard), capped at 10 and at one per 3 s of clip.

### Fixes over the trial, re-verified on 294, 310 and 292

- **Vision boxes on one grid.** The prompt asks for Qwen's 0–1000 `[x0, y0, x1, y1]` grid on every call and flags any box off it; none of the 244 calls returned one off the grid.
- **No neighbour merging.** Slots match median geometry, and screens never mix, so the trial's two chains are gone: in 294 the chat (`MommyMoth: rpg'd the attack heli`, gameplay) and the deploy screen's `OBLITERATION` title are separate elements, and in 310 the kill feed and the REDSEC counters (`10252`) are separate. On the deploy screen itself, chat lines that are on screen together with the mode title still join it (same left edge, same height): one open problem below.
- **Vision frames by novelty.** 294's `LAST SQUAD MEMBER ALIVE` (t 39.5–41.5), missed by the trial's even spacing, is now in a picked frame (t 40.48), and 294's scene cut at 23.39 s (score 52) gets a frame.
- **Compact output.** Per-clip JSON dropped from 111–271 KB to 1–86 KB with the raw boxes moved to `raw/`.

## Totals

- **Clips:** 282 of 282 READY Battlefield 6 clips (ids 3–310), none skipped, no failures. 160 Devon (mostly 20 s clips), 122 Sam (mostly 45 s); 2.36 h of video, median 20.4 s.
- **Modes** (from each clip's text; details in the catalog): about 34 all-out warfare (Carrier Strike 10, Breakthrough 7, Obliteration 6, Conquest 5, Escalation 2, King of the Hill 1, unnamed 3), 67 Gauntlet (23 with the mission named), 67 REDSEC Battle Royale, 23 REDSEC-ruleset (BR or Gauntlet), 91 unknown.
- **OCR:** 8,428 frames in 7,607 s (2.11 h), 0.90 s per frame, while other sessions loaded the box (load average 13–15).
- **DGX vision (dropped):** 244 calls on 62 clips (3–61 by id, plus 292, 294 and 310 in the re-verification) before the owner dropped the pass; all on lane `rg`, served model `rg:flash-next-gh200`; latency min 5.2 s, median 11.5 s, p90 15.6 s, max 22.0 s, 0.78 h in all, 17:41–18:34 UTC; no errors, no 503s; 2 calls ended `finish_reason: length` (294's scoreboard frame, before the prompt capped the element list at 40, and clip 10 at t 4.48). Those answers stay in the 62 clips' `vlm` sections with a `vlm_note`; the other 220 clips have `vlm_status: "not_run"`. The catalog uses none of them.
- **Frame selection:** 1,656 frames over 282 clips (min 1, median 6, max 10, mean 5.9); 64 clips with four or more unusual signals got 7–10. Unusual signals: text-poor run 129 clips, vehicle word 129, downed word 125, rare region 100, strong cut 98, deploy screen 52, scoreboard 16. Screens: 1,547 gameplay, 77 deploy, 32 scoreboard.
- **Scratch:** frames lived only in the session scratchpad, one clip at a time, and were deleted per clip; none remain. No frame images are kept.

## Open method problems

- On the deploy screen, chat lines on screen together with the mode title join the title's element (same left edge, same text height, same frames); the catalog separates them by string.
- The compass splits into several elements per clip (its degree labels move), and world-space distance tags make many one-frame regions; both are noise the catalog lists once.
- 1 fps undersamples anything under a second (hit markers, short ribbons); the reader's 2 fps has the same blind spot for shorter items.
- 91 clips have no mode text at all (mid-match clips without a deploy screen); the model pass may recover some from the minimap or the ticket bar.
- Vehicle seats are inferred from the key-hint strip; a seat with hints turned off, or a passenger seat that only shows `E EXIT`, is not classed. The two boat clips are an inference from `DEPLOY RAMP` plus the trial's judgment of 244.
- `inventory.py`'s per-clip `vlm_picks` were chosen with clip-order-dependent rarity and are superseded by `frame_selection.json`, which uses corpus-wide rarity.
- The catalog's meanings and value notes are the author's reading of the strings; no frame was viewed in the full run.

## Not verified

- Whether `feed_right_edge` drops the Gauntlet standing line (`#6 TO ADVANCE`) and the REDSEC counters inside `feed_box`, or the reader logs them as feed lines.
- Whether `MAN DOWN` (33 clips) is the player's own down or a squadmate's.
- That no clip has a non-English HUD.
- Every count in the catalog is an OCR count: an element on screen but unread (small, blurred, coloured) is undercounted.
