# Production HUD reader, source path against rendition path, on the hard-case set (2026-10-15)

**Inside the reader's OCR regions, the production reader matched the reference text exactly on 43 % of small-text segments reading the source capture, against 29 % reading the rendition (189 segments, 28 frames; mean CER 0.33 against 0.43).** Where the two reads differ (70 segments) the source wins 29 exact against 2. This is hud-event-timeline 5.1's scored rerun (D17); all 28 frames took the source path, none fell back.

## Method

`source_path_score_2026_10_15.py` (this directory; raw rows and every OCR string in `source-path-score-2026-10-15.json`). For each of the 28 cases, `hud.readers.iter_frames` decodes the clip at 2 fps twice, once the rendition and once the source capture through `choose_input`'s retime and filter (read-only), and `hud.readers.read_frame` reads the frame labelled with the case's `t`, recording every string its OCR returns: kill feed, label row, the banner row when its stroke gate passes, the killer card when its template gate matches. Scoring is the method behind [devon-pass-1.md](devon-pass-1.md)'s "54 % vs 43 % exact" (f4e7bda): each reference segment of 3+ characters from an agreed, judge_only or verified small-text element takes the best semi-global edit distance over the variant's strings; CER = distance / length, capped at 1; exact = 0. References are the set as updated by eye-review pass 2 (c07d180).

| Segments | n | Rendition exact / mean CER | Source exact / mean CER |
|---|---|---|---|
| All small text (whole frame; outside the regions neither path reads) | 394 | 16% (65) / 0.61 | 24% (96) / 0.54 |
| **Inside the reader's regions** | 189 | 29% (55) / 0.43 | **43% (82) / 0.33** |
| Inside, where the two reads differ | 70 | 3% (2) / 0.50 | 41% (29) / 0.23 |
| Inside, 2160p sources | 48 | 15% (7) / 0.62 | 40% (19) / 0.39 |
| Inside, 1080p sources | 53 | 43% (23) / 0.27 | 58% (31) / 0.21 |
| Inside, 720p sources | 88 | 28% (25) / 0.43 | 36% (32) / 0.37 |
| Inside, the 13 pass-1 frames | 92 | 14% (13) / 0.53 | 37% (34) / 0.38 |

- **The gain is largest on 4K sources** (15 % to 40 %), as the full-frame measurement found, and on the kill feed's names: 296 at 44 s reads `kleel`, `Yulien`, `redfox13`, `538G` and `err-blenk` from the source where the rendition read `mdfax13`/`redfnn3` for every row; 306's `Maverick5389` (rendition `Mv388g9`), 267's `GhostShark`, `WolfRunner`, `Hippie69961`, 304's `heliosdemios` and `Pinged a downed friendly`.
- **720p sources gain too** (28 % to 36 %), unlike the full-frame run (39 % to 34 %): here the source's 720p pixels go through the reader's 2x upscale without the rendition's H.264 pass, and the full-frame run's `redfox73` misreads became `redfox13` on 300.
- **Lower numbers than the full-frame run** (54 % / 43 %): this reads only the reader's regions at its 2x crop size, and the frame is the 2 fps decode's frame for the label `t` (about `t + 0.23 s`, see `readers.iter_frames`), not the `-ss t` frame the references were made on, so some transient text has moved or gone. Both variants see the same frame, so the comparison between them is fair; the absolute rates are not comparable to devon-pass-1.md's.
- **Where the source is worse**: 267 at 17.5 s `15 44 4` (a squad score, the rendition's merged `15444` scores closer) and 310's `II JangoFett II` (`Il`); both are one-character or digit-grouping cases.
- **Decode cost**: decoding up to the case's frame took 4.2 s on average from the source against 1.0 s from the rendition (single decode per case, the server at load ~10–17 with the D16 batch running).

## Caveats

- The references were seeded from rendition-quality reads, so a right source read that differs from the reference counts as an error (e.g. `kleel` against e06's `kleet`/`klet` notes).
- Substring matching can credit the wrong OCR string with a low CER (e.g. `KILL x2` matched inside `KILLx3`).
- The 28 frames were chosen because they are hard, not at random.
