# HUD timeline spike — reading BF6's HUD from our 720p renditions (2026-10-13)

**Answer: yes.** On 1280x720 renditions, fixed crops plus three cheap readers produce a timestamped event log that matches hand-checked times to a **median 0.05 s, max 0.45 s at 4 fps (41/43 events found)**, and to a median 0.20 s, max 0.90 s at 2 fps (39/43 found). The readers are NCC text templates and mean luma for the screen states (down, deploy, black), RapidOCR for the kill feed, label row and killer card, and the DGX VLM for kill-feed weapon icons only. Both acceptance checks pass. On 309, OCR reads WolfRunner's kill lines at 16.5 s and the VLM classes their icons correctly. On 307, the owner's down reads at 3.75 s (truth 3.7 s) and the killer card reads `SHADOWRANGER807 / USG-90 / SUBMACHINE GUN`. **Cost is OCR**: about 1.1 s of wall time per sampled frame with all 12 the server cores busy. A 45 s clip at 4 fps takes about 200 s, and a 20 s clip about 73 s. The screen-state readers alone take 1.5–2.6 s per clip.

Feeds `docs/complete/hud-event-timeline-2026-10.md`. Everything here is read-only: frames and crops lived in the session scratchpad, and templates are re-cut from renditions by `make_templates.py`.

## Ground-truth corrections found while hand-checking

- **309 is six kills, not five.** At 16.5 s the feed shows WolfRunner → Wildwoods04 (sniper + arrow + headshot skull, a collateral) and WolfRunner → spatial_tub57 (sniper + headshot), then four C4 kills. The other HUD regions agree: `HEADSHOT x2` (17.0 s), six skulls on the kill card, the `MARAUDER 6` ribbon (18.0 s) and `KILL x4` (18.3 s). The Wildwoods04 line is on screen for only ~0.1 s before the burst scrolls it out of the top. `TRAPPER` is a rotating ribbon at 20.0 s, after `HEADHUNTER 3` at 19.4 s, not a kill-card label.
- **307's owner goes down at 3.7 s**: the HUD drops, the `PLAYER CARD` prompt shows and the feed line appears. The killer card (`DAMAGE LOG`) follows at 5.3 s. After that come the killcam (7.8–9.4 s), black (≈9.5–10.7 s), the deploy screen (10.8–15.9 s), black again (16.0–16.3 s) and gameplay from 16.4 s.
- **308's** kill feed line is at 16.0 s, `KILL` at 16.4 s and `FLYING ACE` at 16.5 s (it stays up to ~20 s).
- **306's** smoke-grenade kill line appears at 38.0 s (the brief said ~37.7 s), and `REVIVE` at 34.0 s.
- **296's** RPG triple kill puts three owner feed lines up at 43.3 s, `DOUBLE KILL` at 43.8 s and `TRIPLE KILL` at 45.0 s.

## Inputs

- Renditions: every clip is h264 1280x720, at 60 fps (Devon's) or 59.94 fps (Sam's). Sources are 3840x2160 (Sam, 294) and 1920x1080 or 1280x720 (Devon). All are 16:9, so the HUD scales uniformly.
- Owners: `users` 1 = WolfRunner (Devon: 301, 302, 308, 309) and 2 = redfox13 (Sam: the rest).
- No `-share.mp4` source is among 294–309. Clip 214 (an April `-share` source, older game version) was run as an extra robustness check.
- Segra (GPL-2) was cloned into the scratchpad and read only for its numbers. No code was copied or run.

## Crop map (x, y, w, h at 1280x720)

Segra's constants are fractions of the screen with a 2160 px reference height. Its OCR upscales each crop to that height (3x at 720p), polls every 250 ms and back-dates each event by 0.5 s. The table scales each crop to 720p and records what the frames showed when checked by eye.

| Region | Segra fraction → 720p box | Box used here | What renders there (checked on frames) |
|---|---|---|---|
| Kill feed | not read by Segra | **(940, 18, 330, 280)** | Lines are right-aligned to x≈1255, about 20 px apart, starting at y≈29; up to 6 lines. Mode scoreboards (304's Gauntlet ranking) push the feed down to y≈205–290, hence the tall crop. Each line reads `[▸] killer  icon [arrow] [headshot skull]  victim [platform badge]`, and the newest line is at the bottom. |
| Ribbon | 0.18, 0.58, 0.24, 0.055 → (230, 418, 307, 40) | inside the label box | Ribbons (`TOP BRASS`, `FLYING ACE`, `DOUBLE/TRIPLE/QUAD KILL`, `MARAUDER n`, `TRAPPER`, `HEADHUNTER n`, `TROOPER`) at y≈418–442, x≈370–500 |
| Skull row | 0.30, 0.624, 0.12, 0.076 → (384, 449, 154, 55) | (300, 440, 280, 60) for the NCC test | Kill skulls about 17x23 px (white = kill, red = headshot), points, victim name; y≈450–482 |
| Label row | 0.15, 0.692, 0.30, 0.063 → (192, 498, 384, 45) | **(192, 410, 384, 135)**, which also covers the ribbon and skull rows | Boxed labels (`KILL x2`, `HEADSHOT x2`, `VEHICLE DESTROYED`, `REVIVE`, `SAVIOR`, `AVENGER`…) at y≈485–522. On 308 the row sits at y≈485–500, so **Segra's box cuts it** (its comment notes an 18 px shift at 1080p, 12 px at 720p). |
| Killer card | 0.79, 0.61, 0.20, 0.365 → (1011, 439, 256, 263) | same | Header `YOU n ☠ n FOE`, killer name and title, weapon art, weapon name and class, `DAMAGE LOG` prompt at y≈677–693 |
| Down prompt | — | template `PLAYER CARD` (1071, 677, 96, 18) and `DAMAGE LOG` (1101, 676, 95, 18), searched in (1060, 655, 210, 55) | The `PLAYER CARD` prompt shows from the instant of the down (body diagram and damage list); `DAMAGE LOG` replaces it when the killer card opens |
| Deploy screen | — | templates `DEPLOY` (1100, 667, 72, 20) in (1005, 640, 230, 75) and `CUSTOMIZE` (67, 670, 82, 15) in (20, 645, 200, 60) | The DEPLOY button is replaced by a `00:03` countdown for the first ~3 s (294: 1.6–4.3 s), so `CUSTOMIZE` (bottom left) is the one that marks the whole screen. Key-glyph boxes are left out of the templates because keybinds differ per PC. |
| Black / fade | — | whole-frame mean luma **< 4** | True blacks measure 0–3. A single dark vehicle-optics frame in 303 measured 7.4, so a threshold of 10 false-fires. |

**Sam vs Devon.** Kill feed, label row and ribbon sit at the same pixels on both (309 vs 294/307/306), because both sources are 16:9 and the renditions are scaled to the same 1280x720. The killer card, deploy and black readers are verified only on Sam's clips (294, 296, 307) and the April `-share` clip 214. Devon's four clips contain no death or deploy screen.

**`-share.mp4` (clip 214, April build).** The killer card (`MrGoodbar / M2010 ESR / SNIPER RIFLE`), the deploy screen (templates at NCC 0.996), the kill feed and the labels all read at the same boxes. So does `DAMAGE LOG`, though its key glyph is `F` on both builds.

## Readers compared

Each reader was run on the same crops of the same frames. Latency is on the server (12 cores, RapidOCR via `rapidocr-onnxruntime` 1.x on py3.12) or the DGX router (`auto-vision` = swift-flash-next-vllm, `reasoning_effort: low`).

| Region | RapidOCR on 2x crop | DGX VLM on 3–4x crop | OpenCV template / geometry |
|---|---|---|---|
| Kill feed names | **Recommended for names and timing.** Reads every line on dark or neutral backgrounds (309: all 6 WolfRunner lines at 16.5 s; 294, 306 and 307 cleanly). Owner names come out noisy (`redfoxl3`, `redfof13`, `WolfRlnner`), and the folded fuzzy match in `names.py` handles that. It **fails on bright sky or sand**: 296's RPG lines read 1/3, and 304's Gauntlet feed is mostly unreadable. About 0.42–0.47 s per frame. | Whole-feed crop: 15–35 s per call. It dropped 309's Wildwoods04 line, put headshot skulls on all four C4 lines, mis-classed non-owner icons (AR → sniper, SMG → gadget) and truncated its JSON on a 6-line feed (306). Not recommended for the whole feed. | n/a |
| Kill-feed weapon icon | n/a | **Recommended for owner lines only**: one line cropped (x 940–1270, ±11 px around the OCR row) at 4x. Icon class right on 9 of 11 owner lines: 309 sniper + 4/4 C4 as gadget, 306 smoke as gadget, 308 jet as vehicle, 294 jeep as vehicle, 307 SMG as gun. Both 296 RPG lines came back `sniper` (wrong; the prompt offered `launcher`). **Modifiers are hallucinated** on 9 of 11 lines (`headshot_skull`/`arrow`). 8.9–13.6 s per line. | Colour-mask segmentation (icon = ink in the killer's colour between the names). Some sizes are distinctive: C4 16x15 (4/4 frames), smoke canister 7x16, jet 30x6, RPG ≈52x11. Others aren't: SMG 27x13 matches the 294 jeep at 26x13, and the sniper + arrow + skull line on 309 fragments into 3–14 px blobs. No labelled template library was built, so the NN classifier is untested. A geometry-only class is not reliable. |
| Label row and ribbon | **Recommended.** Found all 16 hand-checked labels and ribbons at 4 fps, at −0.10 to +0.35 s. It mis-reads glued multipliers (`KILLX2`, `OTX3`); `derive.py` fuzzy-maps these to a vocabulary. About 0.65 s per frame (the region holds many boxes). | 3/3 crops transcribed exactly (`TOP BRASS, ENEMY SPOT, HEADSHOT x2`; `FLYING ACE, VEHICLE DAMAGE, KILL, VEHICLE DESTROYED`; `TRIPLE KILL, HEADSHOT`). 7–12 s per call, too slow per frame. | Skull NCC (white skull from 309 at 17.6 s, on the max-of-RGB channel as Segra does): at 0.7, 74% recall (56/76 frames where OCR read KILL/HEADSHOT) with 32 false positives in 986 frames. Not a reliable gate or reader. |
| Killer card | **Recommended**, gated on the `DAMAGE LOG` template: killer, title, weapon and class all read (307 `SHAD0WRANGER807 / USG-90 / SUBMACHINE GUN`, 294 `SaggingMember / Traverser Mark2 / RWS40MMAGL`, 296 `Blunts Legacy / M39EMR / DMR`). About 0.5 s per frame; one frame per down is enough. | 3/3 right (2 cards, 1 non-card frame), 8.7–11.4 s. | `DAMAGE LOG` / `PLAYER CARD` NCC ≥ 0.6 marks the down span to ±0.15 s (below). |
| Deploy / black | n/a | n/a | **Recommended**: `CUSTOMIZE`/`DEPLOY` NCC ≥ 0.6 and luma < 4, within ±0.15 s at 4 fps |

Raw outputs are in `logs/vlm_region_reads.jsonl`, `logs/vlm_feedline_reads.txt` and `logs/*_events.jsonl`.

## Event timing vs hand-checked frames

Truth is the first frame that shows the event on a 10 fps contact sheet viewed by eye. The 2 fps column is every second frame of the same 4 fps reads, so it isolates the effect of sampling. Full table: [`event_scores.md`](event_scores.md), produced by `score_events.py`.

| Summary | 4 fps | 2 fps |
|---|---|---|
| Events found | 41/43 | 39/43 |
| Median abs error | 0.05 s | 0.20 s |
| Max abs error | 0.45 s | 0.90 s |
| Within 0.5 s | 41 | 35 |

Selected rows (reader minus truth):

| Clip | Event | Truth | 4 fps | 2 fps |
|---|---|---|---|---|
| 307 | owner down (PLAYER CARD / feed line) | 3.7 | +0.05 | +0.30 |
| 307 | killer card OCR | 5.3 | −0.05 | +0.20 |
| 307 | deploy screen start / end | 10.8 / 15.9 | −0.05 / −0.15 | +0.20 / −0.40 |
| 307 | DOUBLE / TRIPLE / QUAD KILL ribbons | 27.7 / 32.7 / 38.1 | +0.05 / +0.05 / +0.15 | +0.80 / +0.30 / +0.40 |
| 307 | owner kill line (worriedwarrior57, cloud background) | 25.9 | +0.35 | miss |
| 309 | 6 WolfRunner lines (2 sniper + 4 C4) | 16.5–16.6 | −0.10…+0.15 | −0.10…+0.90 |
| 309 | HEADSHOT x2 / MARAUDER 6 | 17.0 / 18.0 | 0.00 / 0.00 | 0.00 / 0.00 |
| 294 | deploy (countdown phase) / down / down end | 1.6 / 20.3 / 29.2 | −0.10 / −0.05 / +0.05 | −0.10 / +0.20 / −0.20 |
| 296 | owner down / deploy start | 6.2 / 11.1 | +0.05 / +0.15 | +0.30 / +0.40 |
| 296 | 3 RPG owner lines (bright sky) | 43.3 | 1 of 3 (+0.45) | 0 of 3 |
| 308 | owner jet kill line / FLYING ACE | 16.0 / 16.5 | 0.00 / 0.00 | 0.00 / 0.00 |
| 306 | smoke-grenade kill line / REVIVE | 38.0 / 34.0 | 0.00 / 0.00 | 0.00 / 0.00 |

No back-dating was applied. Segra's 0.5 s back-date suits its live 250 ms poll, but offline reads land within one frame interval of the truth.

## Cost per clip

Measured serially on an otherwise idle the server, single process. RapidOCR's onnxruntime spreads over all 12 cores: `cpu_user` was 2018 s over 200 s of wall time.

| Clip | fps | frames | wall | ffmpeg decode + luma + 5 NCC templates | OCR kill feed | OCR label row | OCR card (gated) |
|---|---|---|---|---|---|---|---|
| 308 (20 s) | 2 | 40 | 37 s | <1 s | 9.4 s | 27.0 s | — |
| 308 (20 s) | 4 | 80 | 73 s | 1.5 s (cheap-only run) | 18.7 s | 53.2 s | — |
| 307 (45 s) | 2 | 91 | 104 s | <1 s | 40.6 s | 60.1 s | 2.5 s |
| 307 (45 s) | 4 | 182 | 200 s | 2.6 s (cheap-only run) | 76.6 s | 117.9 s | 4.4 s |

- **VLM is needed only for icon class on new owner lines.** These clips have 1–8 owner lines each (309: 6, 307: about 8, 308: 1). At about 11 s per line, called sequentially, that is an estimated 10–90 s per clip on the DGX. Cropping one call to all the owner lines visible at once would cut the call count but was not tested.
- A pixel-ink change gate in front of the OCR (`gate_sim.py`: IoU of bright-pixel masks < 0.85, or 2 s elapsed) skips only 1–45% of frames (OCR still runs on 55–99%), because the scene moves behind the translucent HUD. It isn't worth having. Two cheaper paths were not tested: running OCR on the label row only for a few seconds after a new feed line or a skull hit, and running OCR at 1x scale.
- Estimate: a full 4 fps pass is about 4.4 s of wall time per second of footage with all cores busy, against the pipeline's existing per-clip work.

## Robustness notes

- **Scroll, fade and dedupe.** Lines scroll up as new ones land at the bottom, fade over about 0.3 s, and can arrive in bursts (309: six lines within 0.1 s). `derive.py` keeps a track per (killer, victim) pair and matches folded names fuzzily (Levenshtein ≤ len/4, or `SequenceMatcher` ≥ 0.6). A track stays alive while it is seen within 3 s. A new track needs a weapon icon segment and OCR confidence ≥ 0.8, because fading lines garble into new-looking names. Without these rules 309 produced eight phantom owner kills from its fade-out frames; with them it produces none.
- **A line visible at t=0** (307 `neighXTOE`, 300's first lines) is a kill from before the clip. A consumer should tag events with t ≤ one frame as "pre-existing", not new (the 300 "pre-clip kill read as fresh" problem).
- **Owner as killer or victim.** `owner_killer`/`owner_victim` come from the fuzzy gamertag match on either name. The owner's lines also carry a `▸` marker and white or pale text, which is a second cue to use if name OCR is weak. Squad wipes read as a kill whose victim is a squad name (`SLEDGEHAMMER SQUAD`).
- **Comms lines share the feed area** (`redfox13 Pinged an enemy soldier` in 304). The weapon-icon requirement drops them.
- **Non-BF6 clips emit nothing.** 298 (Ghost of Tsushima) and 265 (Chained Wheels) both produce zero derived events. 265's raw OCR does read `HOLD 'R' TO RESET` in the feed box, but the icon and confidence rules drop it. Production should still gate on `game_id`.
- Death is better read from `PLAYER CARD` (3.7 s on 307) than from `DAMAGE LOG` (5.3 s), and the two together bridge the hand-off (the spans are merged across a 1 s gap). The killcam itself (307 7.8–9.4 s: grey, no HUD) is not detected. A saturation-plus-no-HUD rule could catch it but was not tried.

## Files

- `hud_spike.py` runs the per-frame readers (decode via ffmpeg pipe, NCC templates, RapidOCR, icon segmentation) and writes JSONL. Modes: full, `--feed-only`, `--cheap-only`.
- `derive.py` turns per-frame JSONL into events and merges several runs by timestamp; `--fps-subsample` gives the 2 fps result from the same reads.
- `names.py` holds the gamertag fold and fuzzy match. `make_templates.py` re-cuts the four text templates from our renditions.
- `vlm_read.py` is the DGX VLM reader (regions: `killfeed`, `feedline`, `label`, `card`); the prompts carry no ground-truth text.
- `skull_gate.py` holds the skull NCC evaluation, and `gate_sim.py` the change-gate simulation.
- `score_events.py` holds the hand-checked truth table and the scorer; `event_scores.md` is its output.
- `logs/` holds the derived event logs (4 fps; 214 at 2 fps) and the raw VLM answers.

Reproduce (frames go to a scratch dir, never the repo): `uv run -q --python 3.12 --with rapidocr-onnxruntime --with opencv-python-headless --with numpy python -I make_templates.py $TPL`, then `SPIKE_TPL=$TPL uv run … python -I hud_spike.py <rendition> 4 <out.jsonl> --owner <gamertag>`, then `python3 derive.py <out.jsonl>`. RapidOCR was run on py3.12; it was not tried on 3.14.

## Not verified

- The killer-card, deploy and black readers on Devon's clips: none of his four clips contains a death or a deploy screen.
- A labelled icon-template classifier, and the VLM classing several owner lines in one call.
- VLM icon accuracy on non-owner lines, and on launcher, melee or vehicle-weapon icons beyond the single jeep, jet and RPG cases.
- 294's second deploy start (32.0 s) and end times, which were checked on a 2 fps sheet only (±0.5 s). 303's tank kill at 44.3 s was not hand-checked (the 2 fps feed-only run shows an owner kill line at 44.0 s).
- 307's later owner-kill line times. `birdsnest333` reads at 29.75 s while `DOUBLE KILL` is at 27.7 s, so that line may have read about 2 s late.
- Whether `TRAPPER` ever appears in the label row (here it is only a rotating ribbon).
- HUD placement on non-16:9 captures, other UI scales or HUD settings, and non-English UI.
