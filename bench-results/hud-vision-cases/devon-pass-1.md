# Devon's first review pass: methods and source-quality OCR scored against it

**On Devon's 12 answered items, Sonnet unaided was right most often (text 5 of 7, meaning 5 of 8, screen state 1 of 2); the current OCR + DGX vision method was weakest (text 2 of 7, meaning 2 of 8, screen state 1 of 2); OCR on the source capture instead of the 720p rendition reads small text clearly better (exact segment matches 54% vs 43%, and on 4K sources 63% vs 44%) for about 1.1 s more OCR per frame plus a costlier decode.** This is a 12-item sample, and every item was one the trial left unresolved (the review page queues those first), so it measures the hardest elements only and says nothing about the agreed ones; one item more or less moves any count here by 8 to 14 points.

## What was applied

Devon answered 13 items on 2026-10-14: 8 picks, 4 "None is right" with a typed explanation, 1 skip. `apply_verdicts.py` writes them into `reference/` through `verdict-overrides-pass-1.json`, which records how each explanation and each multi-row pick maps onto the element. Every applied element has `verified_by: "devon"`; the skip (`bf6_296_t40_0` e08, the green hex) stays unverified.

- The four explanations are kept verbatim in `devon_note`, never as the element's text. `bf6_188_t42_5` e02 is `partial` with null text (the eighth chat line is cut off mid-scroll; the line above, e01's last, is "Abstrakter-Bash: can we win this now ? ^^"). `bf6_300_t27_0` e06 is `unreadable` with null text (the third kill-feed row). `bf6_244_t17_5` e10 keeps text "2" with Devon's meaning: his own spot marker, labelled with his squad number. `bf6_267_t15_0` e07 is "1,570/2,000" with his meaning, XP toward an in-match enhancement such as faster regen rather than rank progress; the digits are his, and the comma grouping is how all three methods read it.
- Four picks were whole multi-row readings, so the element's text is just its own row, and the full pick sits in `verified_candidate`: `bf6_244_t3_0` e06 "11.23", `bf6_267_t17_5` e04 "Beefy Curtains [X] XScrutulus", `bf6_282_t12_0` e12 "Aion---Kyoki", and `bf6_296_t7_0` e04 "yawdenaepop [heli] SyKoFReaKz-".
- The screen states are `bf6_294_t40_0` deploy and `bf6_296_t9_0` killcam.
- **One conflict is left open:** Devon's `bf6_267_t17_5` pick spells the second row "Hippie6961", but sibling e03 (judge_only) has "Hippie69961". He was judging the third row, so e03 is unchanged. Source-resolution OCR reads "Hippie69961" (conf 0.98), which supports e03.

## Methods against Devon's answers

The three methods: U is Sonnet unaided, O is the current full-frame RapidOCR plus DGX vision, and H is Sonnet given the OCR hint. ✓ means right, ✗ wrong or missed, ~ partly right, and – means the item doesn't test that dimension. The judge column says whether the Opus judge's seeded reference matched Devon.

| Item | Devon's answer | Text U / O / H | Meaning U / O / H | Judge |
|---|---|---|---|---|
| 188_42.5 e02 chat line | cut off, unreadable | abstain ✓ / ✓ / ✓ | – | ✓ called it cut off |
| 244_17.5 e10 marker | "2", his spot marker | ✗ / ✓ / ✗ | ✗ / ~ "target point" / ✗ | ✓ "likely squad marker 2" |
| 244_3.0 e06 countdown | 11.23, boat out of bounds | ✓ / ✗ "23" / ✓ | ✓ / ✗ capture timer / ✓ | did not commit ("~11.2x") |
| 267_15.0 e07 XP | 1,570/2,000, enhancement XP | ✓ / ✗ 2,060 / ✗ 2,060 | ✗ / ✗ / ✗ (rank progress) | did not commit ("2,0??") |
| 267_17.5 e04 kill feed | XScrutulus | ✓ / ✗ "Schtolol" / ✗ "XSchulois" | ✓ / ✓ / ✓ | ✗ "XSchitolus" |
| 282_12.0 e12 squad name | Aion---Kyoki | ✗ / ✗ / ✓ | ✗ / ✗ / ✓ | ✗ "Aion----Kyoke" |
| 282_39.0 e11 own icon | steering a missile | – | ✓ / ✗ missed / ✗ "own jet" | did not commit |
| 294_40.0 screen | deploy | screen ✗ down / ✓ / ✗ gameplay | – | did not commit |
| 296_44.0 e11 marker | "160 m", friendly objective marker | ✓ / ~ "160m" / ✓ | ✓ / ✓ / ✓ | ✓ text |
| 296_7.0 e04 kill feed | yawdenaepop [heli] SyKoFReaKz- | ✓ / ✓ names / ✗ "SyKoFReaKz--" | ✓ / ✗ melee icon / ✓ | ✓ |
| 296_9.0 screen | killcam | screen ✓ / ✗ gameplay / ✗ other | – | did not commit |
| 300_27.0 e06 kill row | unintelligible | abstain ✓ / ~ / ✓ | – | ✗ "~ENIGMA_TWO" |

| | U (Sonnet unaided) | O (OCR + DGX, current) | H (Sonnet + OCR hint) |
|---|---|---|---|
| Text, 7 literal items | **5** | 2 (3 ignoring the space in "160m") | 3 |
| Abstained on the 2 unreadable items | 2 | 1, plus ~ on 300_27 | 2 |
| Meaning, 8 items | **5** | 2, plus 1 ~ | **5** |
| Screen state, 2 items | 1 | 1 | 0 |

- **Judge:** it committed a reading on 7 items and matched Devon on 4 (188 e02, 244_17.5 e10, 296_44 e11, 296_7 e04), missing on 3: two near-miss spellings and the 300_27 row Devon calls unintelligible. Of the 5 it left unresolved, its hedged notes were consistent with Devon's answer on 3 (11.2x, 2,0??, and "M1 says player steers a missile"), and it made no call on either screen state.
- **The current method's misses are mostly meaning and screen state:** a capture timer for an out-of-bounds countdown, a melee icon for a heli kill, gameplay for a killcam. That matches the trial's finding that the DGX layer gets meaning wrong about one time in five. Its OCR text is fine where the rendition is clean and wrong where it is blurred (2,060, "23", Schtolol).
- **Unaided Sonnet wins on reading blurred names and meaning, but missed two elements** (the "2" marker and the faint first squad name). The OCR hint helped Sonnet on the squad name and hurt it on the XP digits, where it copied OCR's 2,060.
- **300_27 e06 is worth a second look.** Devon calls the row unintelligible, while OCR on the source capture reads "ENIGMA ETWO" at conf 0.977, close to the judge's "~ENIGMA_TWO". At rendition quality Devon is right that it can't be read; on the source the row may be legible. The source read for 267_17.5 e04 is "XSchitoluis" (conf 0.94), nearer the judge's "XSchitolus" than Devon's "XScrutulus", so that row may deserve a look at source quality too.

## Source-quality OCR

For each of the 13 frames, the source capture (`clips.original_path`, read-only) was decoded at the same time, tone-mapped with `process.py`'s `_TONEMAP` filter where HDR, and run through the same full-frame RapidOCR (`hud.readers.ocr_engine(4)`, the backend venv) at source resolution and at 1280×720 (the same filter scaled to 720p, which keeps the resolution and removes only the rendition's H.264 compression). Each rendition frame was re-extracted the way the trial did it (`-ss t`, one frame) and is byte-identical to the trial PNG.

- **Clock:** the rendition and source share a clock. For each frame, the source at t + k/60 (k from −2 to +1), scaled to 720p, was compared with the rendition frame by mean absolute pixel difference. The SDR H.264 sources match best at k = 0 (MAE 0.5–7.4, against 3–40 one frame off). The two AV1 HDR clips (244, 267) match best at k = −1 (MAE 2.8–4.5, against 5.7–9.6 at k = 0): a one-frame seek offset, so their source frames were taken at k = −1.
- **Sources:** 188 is H.264 1280×720 SDR (a "converted/…-share" copy); 244 is AV1 1280×720 HDR PQ (10-bit); 267 is AV1 1920×1080 HDR PQ; 282, 294 and 296 are H.264 3840×2160 SDR (7 frames); 300 is H.264 1280×720 SDR. Only 9 of the 13 frames have a source larger than the rendition.
- **Caveat on the 4K reads:** RapidOCR's default `Global.max_side_len: 2000` shrinks a 4K frame to about 2000×1125 before reading, so the "source" reads on 4K frames are at that size, not native.

The 13 items' text:

| Item (truth) | Rendition | Source | Source at 720p |
|---|---|---|---|
| 267_15 e07 (1,570/2,000) | 1,570/2,060 | **1,570/2,000** | 1,570/2,060 |
| 282_12 e12 (Aion---Kyoki) | not read | **Aion--Kyoki** | Aien |
| 267_17.5 e04 (XScrutulus) | victim not read | XSchitoluis | XSchitoluie |
| 267_17.5 e03 (Hippie69961, WolfRunner) | Hlppie69961, WolfRlnnen | **Hippie69961, WolfRunner** | **Hippie69961, WolfRunner** |
| 300_27 e06 (unreadable) | nothing | ENIGMA ETWO | ENIGMA ETWO |
| 244_3 e06 (11.23) | 23 | 23 | 23 |
| 296_44 e11 (160 m) | 160m | 160m | 160m |
| 296_7 e04 (yawdenaepop, SyKoFReaKz-) | both right | both right | both right |
| 244_17.5 e10 ("2"), 188_42.5 e02 | nothing | nothing | nothing |

Across all small text in the 13 frames, each reference segment (an element's text split into rows, names and values of 3 or more characters, from agreed, judge_only and verified elements) was scored by the best character error rate (CER) of any OCR string in the frame against it, using substring alignment so a merged OCR line still counts:

| Segments | n | Rendition exact / mean CER | Source exact / mean CER | Source 720p exact / mean CER |
|---|---|---|---|---|
| All small text | 191 | 43% / 0.26 | **54% / 0.21** | 48% / 0.24 |
| Where the three reads differ | 56 | 9% / 0.38 | **45% / 0.19** | 23% / 0.30 |
| 4K sources, all small text | 91 | 44% / 0.25 | **63% / 0.16** | 53% / 0.21 |
| 1080p source, all small text | 39 | 49% / 0.22 | **64% / 0.17** | 56% / 0.21 |
| 720p sources, all small text | 61 | 39% / 0.31 | 34% / 0.29 | 34% / 0.29 |

- **The gain is resolution, plus some compression:** on 4K and 1080p sources the source read fixes names, chat and counters the rendition garbles (GhostShark, WolfRunner, MommyMoth, jaredjordan, Fonzie, "RETRIEVE THE BOMB", "ENEMY AIR DEFENSE", "096.1%", "399/3,000"). Taking only the rendition's compression away (source at 720p) recovers about half of that gain. On 720p sources there is no net gain: the source reads more boxes (122 against 102) and some rows the rendition misses ("umread_thorn4", "ENIGMA ETWO"), but it also misreads "redfox13" as "redfox73" three times, so exact matches drop slightly.
- **Cost:** OCR averaged 1.53 s per frame on the rendition, 2.62 s on 4K sources (read at 2000 px) and 2.72 s on the 1080p source; the 720p-scaled source took 1.65–1.9 s. A seek-and-decode of one frame took 2.4 s from a 4K source, 1.1 s from the 1080p HDR source with tone-mapping, and 0.6 s from the rendition. The server's load average was 13–18 on 12 cores during the run, so treat these times as rough. At the HUD reader's 2 fps the OCR difference alone is about +2.2 s per clip-second.
- **Caveats:** the reference segments were seeded from rendition-quality reads (the judge and the methods all saw the rendition), so a source read that is right but differs from the reference counts as an error (e.g. "kleet" against reference "kleel"). Substring matching can credit the wrong OCR string with a low CER. The frames are the 13 of this pass, chosen because they are hard, not at random.

## Not verified

- The comma grouping in 1,570/2,000 (Devon typed 1570/2000).
- "Hippie6961" against "Hippie69961" (above).
- Whether 300_27 e06 and 267_17.5 e04 read differently at source quality: Devon reviewed rendition crops.
- The CER table rests on unverified agreed and judge_only references, not Devon's answers, except for the rows in the items table.
- The timings were taken under heavy load and are single runs.
