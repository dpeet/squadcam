---
status: define
created: 2026-10-16
updated: 2026-10-16
impact: high
effort: med
risk: low
depends_on: []
related: [hud-vision-suite-llm-bench.md, ../complete/hud-event-timeline-2026-10.md]
---

# Media pipeline speed and quality — ship the safe speed wins, stop bit-starving the clips, then pick the OCR engine on measurement

The 2026-10-16 Speed Pass ([artifact](https://claude.ai/artifact/PWyXRtXka39K1vVPxPgWXJ); bench files in that session's scratchpad `media-bench/`, `COMPARISON.md` and `exec/RESULTS.md`) found that a 4K HDR capture spends ~80 s in the rendition and ~80 s in the HUD read before the owner's DM (clip 314: 194 s capture-to-DM). This todo ships the changes that keep output the same (Phase A), then sets the capture and rendition bitrates from Netflix VMAF scores (Phase B), then picks the OCR setup on an expanded truth set (Phase C). Every phase's code checks are `uv run ruff check`, `uv run ty check` and `uv run pytest -q` from `backend/`, all passing.

## Why

- **Why it matters**: the wait from capture to DM is mostly these two stages, and the owner has felt for weeks that the clips are bit-starved, both in the captures and in our conversions. Small HUD text is hard to read, for people and OCR alike.
- **Why now**: the server has spare CPU and the DGX has spare GPU, the owner wants no speed or quality win left on the table, and the owner is expanding the HUD truth set in parallel (Phase C's gate).
- **Settled — both ends are starved (measured 2026-10-16)**:
  - **Sam's captures (orion)** are 4K60 AV1 at 14–17 Mbps (clips 311, 315–318); before 311 they were 720p H.264 at 15–19 Mbps.
  - **Devon's captures (atlas)** were 720p/1080p HDR AV1 at 11–14 Mbps through 313, and are 4K HDR at 36–42 Mbps from 314 (the owner's bump).
  - **Renditions** sit at 6.49 Mbps median and 6.54 p90 (64 clips since 2026-08-30, largest 37 MB), because QSV's VBR target (6 Mbps, `QSV_TARGET_K`) binds, not the 8 Mbps ceiling.
  - **On 314** both today's encode and the faster chain have the same 23 frames under 60 VMAF in the high-motion stretch from frame 660, so the encoder runs out of bits there whatever chain feeds it.
- **Settled — the old bench's quality numbers are not reusable**: its SSIM paired frames by timestamp, and on these captures (NVIDIA's ~59.94 fps timing, `r_frame_rate=19001/317`) that pairs neighbouring frames. Re-run on 311 with frames paired by index, prod scores SSIM 0.930 (not the 0.840 "floor") and VMAF 85.5 (not 54.5). So D2's "0.008 under what the cap already allows" is withdrawn. Every quality score here pairs by frame index (`setpts=N/(60000/1001)/TB` on both inputs) and asserts equal frame counts.
- **Settled — resize in linear light, not in PQ**: today's last `zscale` resizes in linear light, so today's chain already is the linear-light ideal. Its lossless encode scores 98.8 against an explicit linear-light reference, which is what identical content scores. The bench's "CPU scale first" resizes the PQ signal and is a visible loss: 93.3 lossless against today, and 86.7 vs 92.4 after the QSV encode. Linearizing at 4K, resizing in float linear light, then tonemapping at 720p (`LSF`) scores 99.06 lossless. With the prod QSV encode on 314 it takes 44.7 s against today's 72.7 s and scores 92.36 vs 92.42 VMAF; its VMAF NEG is 88.7 vs 90.4, which A.1's gate has to explain. The user's `ffmpeg-recipes` skill was corrected to this on 2026-10-16.
- **Settled — VMAF tooling**: the jellyfin-ffmpeg in the image and on the server (the same 8.1.3 build with QSV) has no `libvmaf`. BtbN's static `ffmpeg-n8.1-latest-linux64-gpl` build has it, with `vmaf_v0.6.1` and `vmaf_v0.6.1neg` built in, and runs on the server. VMAF is bench-only, so the prod image doesn't change. Identical content scores ~97–99, not 100. `vmaf_v0.6.1` assumes 1080p viewing, so a native 720p score ranks variants correctly but isn't on Netflix's absolute scale; upscale both inputs to 1080p bicubic when an absolute number matters.
- **Settled — Slack is not the cap's reason**: Slack takes files up to 1 GB. The cap exists for the server's 50 Mbit uplink (D9). The 155 MB failure in D9 most likely ran past `slack_sdk`'s default 30 s `WebClient` timeout (`export_slack.py` sets none); the logs are gone, so that isn't proven.
- **Settled — the rendition and the HUD stay serial**: `hud/readers.choose_input` probes the finished rendition's packet clock (`rendition_slots`) and falls back to the rendition, so the HUD needs the rendition done first. Running them in parallel did save 3 s with two QSV sessions (59.2 vs 62.2 s), but at the cost of that dependency and double the iGPU load beside Frigate.

## Plan

### Phase A — ship the speed wins that keep output the same

Each step lands on its own with its own parity check, because a combined change can't be bisected when one moves output.

- [x] A.1 **HDR rendition in linear light at 720p.** In `process.py`, give the rendition the `LSF` chain: `zscale=pin=bt2020:min=bt2020nc:tin={tin}:t=linear:npl=100,format=gbrpf32le,zscale=w={w}:h={h}:f=lanczos,zscale=p=709,tonemap=hable:desat=0,zscale=t=709:m=709:r=tv:dither=error_diffusion,format={pix_fmt}`. Keep the HUD's source decode (`readers.choose_input`, the only other `video_filter` caller) on today's chain under its own name, because the HUD tonemaps only its 2 fps frames (little to win) and any pixel change there needs the ground-truth scorer. The HUD's rendition-fallback path does read LSF pixels; A.1's gate covers it. SDR sources are unchanged. Update `test_process.py`'s tonemap tests (`test_an_hdr_transfer_selects_the_tonemap_chain`, `test_the_tonemap_chain_carries_the_requested_output_size`, `test_qsv_pix_fmt_applies_to_the_tonemap_chain_too`), and keep `test_hud_source.py`'s tonemap assertion on the HUD chain.
  - **Done when**, on 314 and the other 4K HDR clips with HUD records, plus one 720p HDR clip (the chain now runs in a new order there):
    - LSF+QSV is within 0.5 VMAF of today's QSV encode (mean, scored against today's lossless). 0.5 sits well above the ~98.8–99.06 identical-content noise.
    - Its 1 % low and its frames-under-60 count are no worse.
    - Its NEG gap is explained, or under 0.5.
    - The HUD reading the rendition fallback gives the same events.
  - **Result (2026-10-16, QSV prod flags, VMAF std / NEG / encode s, old → new)**:
    - 314: 92.42 / 90.39 / 71.1 → 92.36 / 88.68 / 52.5;
    - 319: 91.91 / 89.69 / 88.1 → 92.26 / 87.41 / 49.4;
    - 320: 88.46 / 86.05 / 61.3 → 88.06 / 83.62 / 39.5;
    - 313 (720p HDR): identical, 73.11 / 70.95, because there's nothing to resize.
    - 1 % low and frames under 60 are the same or better on every clip.
  - **The NEG gap (−1.7 to −2.4) is inherent to tonemapping after the resize, not a kernel artifact.** Lossless on 314, against today's chain: lanczos 99.06 / 96.98, spline16 98.88 / 96.61, bicubic 98.16 / 95.91, bilinear 89.64 / 85.33, with identical content at 98.8 / 98.8. So lanczos stays. **The owner accepted the gap (2026-10-17)**; on 314's frame 1061 the two chains look the same.
  - **The HUD's rendition-fallback read of 314 differs from the old rendition's in both directions**: one name right instead of wrong, one name's case, and one squad kill at 13.0 s instead of 11.0 s that the source read doesn't have at all. No label that survives `norm_label` changed. **The owner accepted it (2026-10-17)**: wrong → right is an improvement, and the move doesn't matter. The owner also read the 13.0 s line itself: a squad mate's four-dot icon beside `ROYAL SQUAD` is a kill of a player (or squad) named ROYAL SQUAD, a real feed line the source read misses.
- [x] A.2 **HUD: QSV decode, 3 OCR workers × 2 threads, ONNX Runtime spin-wait off.**
  - **Decode.** In `readers.iter_frames`, decode the source with `-init_hw_device qsv=hw -hwaccel qsv -hwaccel_output_format qsv`, adding `fps=N,hwdownload,format=<p010le if 10-bit, else nv12>` ahead of the existing chain. Pick the format from the probed stream (bit depth / `trc`), not a string sniff. Keep the TemporaryFile stderr and the `fired`-flag watchdog (`test_iter_frames_survives_a_stderr_flood_and_keeps_its_tail`, `test_iter_frames_watchdog_kills_a_wedged_decoder`).
  - **Fallback.** On a QSV probe or decode failure, read the source again with CPU decode before any rendition fallback, because QSV can crash when Plex or Frigate contend for the iGPU (ffmpeg-recipes). Record it in `hud_events_json.input` as `decode: qsv|cpu`, `decode_fallback: qsv_failed` with `decode_fallback_at_s` and `qsv_error` (kept when the rendition fallback follows), and `decode_skip: off|no_device|format` when QSV was never tried. Only a decode failure (`hud_decode_failed`) retries on the CPU, because a reader exception isn't the decoder's and would fail again. A late failure on a 45 s clip plus a CPU re-read can pass the 240 s `SQUADCAM_HUD_TIMEOUT_S` and end as `hud_timeout` with partial events; that's accepted, because it shows in the record.
  - **Workers.** Use one module-level `ThreadPoolExecutor(SQUADCAM_HUD_OCR_WORKERS=3)`, created lazily and kept alive across clips, so a clip and its rendition-fallback re-read don't reload models. Each worker thread gets its own engine through an `ocr_engine`-shaped seam the existing test patches still hit (`lambda threads: engine` in `test_hud_source.py:148`, `test_hud_readers.py` 208/228/262). `SQUADCAM_HUD_OCR_THREADS` (default 4 → 2) becomes per-worker; update `.env.example`. Three resident engines cost roughly +300 MB RSS (bench 1576 → 1878 MB, which over-counts shared pages).
  - **Ordering and timeout.** `_read_frames` keeps at most 6 frames in flight and consumes results in decode order on the calling thread, so `reads` and `owner_row_crops` stay serial. Every frame handed to the pool before the deadline (or a decode error) is still read and kept, so a timeout keeps up to 2 × workers more frames than a serial read and ends a few seconds past the budget. After a failed read the queued frames are cancelled. A read failing after the deadline keeps `hud_timeout` as the error.
  - **Spin-wait off.** rapidocr 3.10 has no config key for it, so before the first engine is built, wrap `rapidocr.inference_engine.onnxruntime.main.OrtInferSession._init_sess_opts` to add `session.intra_op.allow_spinning=0`. Check the attribute with `hasattr` at runtime: if a floating rapidocr update moved it, log one WARNING and run with spin on, because deploy (`dcub`) runs no tests. Record `spin: off|on` in `input`, and add a unit test that fails if the attribute moves.
  - **Done when**:
    - every frame's text and every event are identical to today's on 314, 311 and 307 (the bench's `hud_parity.py`);
    - the acceptance scorer still gives 40/43;
    - 314's HUD wall time is ≤ 50 s (bench: 76.4 → 47.4 s);
    - AGENTS.md gains the health query `select json_extract(hud_events_json,'$.input.decode'), json_extract(hud_events_json,'$.input.spin'), count(*) from clips group by 1, 2`.
  - **Result (2026-10-16)**: against HEAD's reader, 0 text-diff frames and identical events on 314 (40 frames, 9 events), 311 (90, 23) and 307 (91, 42). Wall time: 314 73.9 → 45.5 s and 311 155.7 → 93.5 s with `decode: qsv`, `spin: off`; 307 146.9 → 92.8 s on the CPU decode.
    - **QSV decodes only AV1 and HEVC** (`readers._QSV_CODECS`; VP9 decodes on the iGPU but was never compared against the CPU decode). The iGPU matched libavcodec bit for bit through the HUD chain on 314 (AV1 10-bit PQ), 311 (AV1 8-bit) and synthetic HEVC Main10 PQ/HLG. On 307 (H.264) it conceals a dropped frame differently, so 27 frames differed from the decode the rendition was cut from. H.264 High 10 doesn't decode at all. H.264 and anything outside 4:2:0 therefore read on the CPU with `decode_skip: format`. Two things showed up in tests:
    - The lossless test ramps (H.264 High 4:4:4 Predictive) don't decode on QSV, so they exercise the CPU fallback.
    - A pool's timeout keeps up to 2 × workers more frames than a serial read, because those frames were handed over before the deadline.
  - **Acceptance scorer, from the sources (2026-10-17)**: 40/43 at 2 fps, median error 0.10 s, and the three misses are exactly the allowed ones (309 TRAPPER, 296's RPG lines 2–3). 308 and 309 (AV1 10-bit HDR) read on QSV, and the four H.264 clips on the CPU, all with `spin: off`; the 309 icon split is 2 sniper and 4 gadget, as in the truth table. At 4 fps (not production's rate) it is 42/43, missing only 307's worriedwarrior57 line. That 4 fps source floor had never been measured; HEAD's serial reader misses the same line on text-identical frames (307, 182 frames), so `SOURCE_ALLOWED_MISSES[4.0]` now records it.
  - **First-use model download**: rapidocr downloads a missing model into its package dir on the first OCR call, not at construction (checked against an empty model dir, 2026-10-17). Those models aren't part of the image, so each engine is built and run once on a line of text under one lock (`readers._build_engine`), so the three workers' first calls don't race on the same files after a rebuild.
- [x] A.3 **ASR uploads the audio track only.** In `asr._transcribe`, stream-copy `-map 0:a:0? -c copy` from the rendition to an `.m4a` in a temp dir (with a bounded ffmpeg timeout) and upload it as `audio/mp4`. On extraction failure or an empty file, upload the mp4 as today with a WARNING and `diag["asr_upload"] = "mp4_fallback"`. Fix the module docstring. The tests' fake mp4 bytes exercise the fallback; add one test that extracts from a real tiny encode. **Done when**: 311's transcript is identical (bench: 8.1 → 1.2 s), and an audio-less rendition degrades exactly as today.
  - **Result (2026-10-16, live DGX)**: 311's transcript is identical (206 chars, md5 20114952…), and the call takes 12.6 → 1.6 s.
- [ ] A.4 **Measure and record**: run the dev harness (`SQUADCAM_DEV_HUD=1 SQUADCAM_DEV_SEED_CLIPS="314 311 307" scripts/dev-harness.sh`) with A.1–A.3 on and record the capture-to-DM time here. AGENTS.md's HUD paragraph already carries A.2's bench walls (about 90 s and 45 s); replace them with the harness numbers if those differ.

### Phase B — stop bit-starving the captures and the renditions, on VMAF

- [ ] B.1 **Slack timeout first.** Give `export_slack`'s `WebClient` an explicit timeout sized for the largest rendition B.4 could allow over the 50 Mbit uplink (e.g. 120 s). Log upload duration and bytes per video upload, so a bigger file can't fail silently on the 30 s default and the cost of a higher bitrate is measured.
- [ ] B.2 **Harness**: `scripts/bench_rendition_quality.py` (template: `scripts/bench_detection_tuning.py`; outputs in `bench-results/`).
  - **Tools.** Encodes use the server's jellyfin-ffmpeg. Scoring uses the BtbN build fetched into `dev/` (gitignored), with index-paired frames and a frame-count assert.
  - **Lossless intermediate.** Encode each clip's chain once to a lossless 720p intermediate (`libx264 -qp 0` of today's chain, the linear-light ideal), and run the encoder matrix from it, so the filter chain neither dominates the timings nor muddies the encoder comparison. Time the full chain only for the finalists.
  - **Recorded per run**:
    - VMAF (`vmaf_v0.6.1` mean, harmonic mean, 1 % low, frames under 60) and VMAF NEG (`vmaf_v0.6.1neg`, which discounts sharpening gains);
    - size and mean Mbps;
    - encode wall/CPU/GPU seconds (the bench's fdinfo sampler), with Frigate's load at the time;
    - projected upload seconds at 50 Mbit.
  - **Serial runs**, because QSV crashes under contention.
- [ ] B.3 **Corpus**: 314, 311, 307 plus 5–7 more chosen for variety:
  - content: high-motion vehicle/air, dark interiors, smoke, a menu;
  - sources: both players, HDR 4K, SDR 4K and 720p;
  - at least two captures at the new higher bitrates, so the matrix shows how much of the gain comes from the source and how much from the rendition.
- [ ] B.4 **Rendition matrix**, ranked on VMAF against encode wall plus upload seconds (capture-to-DM is the goal, not just looks):
  - QSV VBR at targets 6 / 8 / 10 / 12 Mbps, maxrate ≈ 1.33× target. Raising the binding 6 Mbps target alone may capture most of the gain.
  - Any QSV rate-control or lookahead option the UHD 730's low-power VDENC accepts; probe each with a 1-frame encode first.
  - libx264 capped CRF 20 / 23, presets medium and slow, under 8 and 12 Mbps caps.
  - GOP length, against 314's every-~20-frames lows.
  - The bench's GPU HDR variants re-scored on VMAF, because their D1/D2 SSIM was misaligned.
- [ ] B.5 **Capture settings**: from the same corpus, write a per-player capture recommendation (resolution, bitrate, codec) for the NVIDIA app, sized to what the HUD and the rendition can use. The owner applies it on the capture PCs; this repo only documents it, in [`Save-and-screenshot-locations.md`](../reference/video_reference/Save-and-screenshot-locations.md) or beside it.
- [ ] B.6 **Decide and ship**: pick the encoder, preset and target/cap with the owner from the table. Change `process.py`'s constants, `_video_flags` and its comment, and `test_process.py:1560`'s `8000k` assert. Update D9 in DECISIONS.md, AGENTS.md's "bitrate-capped at 8 Mbps peak" constraint line, and `docs/todo/auto-editor.md`'s "8 Mbps cap". Confirm one live clip's DM upload time from the B.1 log line.

### Phase C — OCR setup on the expanded truth set

- [ ] C.0 **Gate**: the owner's expanded truth set is in `tests/fixtures/hud_truth.json` (or beside it), large enough that one event isn't the margin. The size is the owner's call; today it is 43 events on 6 clips. Each truth clip records its capture resolution and bitrate, so engine scores aren't confounded with source quality.
- [ ] C.1 **Tier 1, in the prod image**: score the already-scripted RapidOCR variants on the truth set:
  - the native-size detector on all regions (17 s HUD on 314);
  - the per-region detector, D3 (22.9 s);
  - English recognition (the default is Chinese, the likely source of stray CJK in labels);
  - PP-OCRv6 tiny.
  Ship the best that ties or beats today on events, behind a setting, and rerun the acceptance test.
- [ ] C.2 **Tier 2, only if Tier 1 misses a target the owner sets**:
  - a frame cache (decode each truth clip once, save region crops to `dev/`);
  - a bench-only `Dockerfile.bench` `FROM` the prod image, adding tesseract-ocr, the Intel OpenCL runtime (OpenVINO on the iGPU), openvino, and PaddleOCR with paddlepaddle;
  - candidates: int8 models, recognition-only label/banner reads, OpenVINO CPU/iGPU, Tesseract 5, PaddleOCR native, EasyOCR/docTR, and one DGX GPU lane (clip data to the DGX is pre-approved).
- [ ] C.3 Update AGENTS.md's HUD paragraph for whatever ships.

## Not doing

- **The bench's PQ-domain scale-first and GPU-scale renditions as-is**: VMAF shows the PQ-domain resize is a real loss (B.4 re-scores the GPU variants).
- **Starting ASR and frame sampling during the HUD**: it saves ~1.7 s after A.3, about 1.5 % of the post-Phase-A path, for a new `detect_clip` argument, a long-lived temp dir and stage-order test churn. Revisit only if A.4 shows prep on the critical path.
- **The seeked first poster** (−0.55 s): it changes the poster on every clip detection doesn't refine.
- **The label-row OCR gate**: it was calibrated on 3 clips and is worth ~1 s once Phase C lands.
