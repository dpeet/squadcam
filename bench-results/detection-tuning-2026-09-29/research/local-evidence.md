## Local Investigation Brief

Scope: what killfeed has already measured or decided about how clips reach the VLM (frame count/density, fps, dense rescore, Gemini native video incl. agentic vs STATIC, transcript, two-stage ideas), and what that implies for (a) moving the live path from 8 frames to 1–2 fps, (b) a sequential/delta ("codec-like") narration pass, (c) a perception-then-judgment split. Gathered 2026-09-29 on the server from the repo, git history, a read-only query of the prod DB (`sqlite3 -readonly …/app_data/killfeed.db`), and read-only greps of `/opt/ai/the router's repo` on the DGX. No model endpoints were called.

**Headline:** the 1–2 fps decision is real but was made for **owner-steered reanalysis only** (clip-reanalyze, 2026-09-26). The live path has sent 8 evenly spaced frames since 2026-08-23 and no doc proposes changing it. On the DGX, request time grows linearly with frame count because prefill runs at a flat ~1,100–1,500 tok/s at ~0.92–1.18k tokens/frame. 8 → 45 → 90 frames measured ~45 → ~58 → ~100 s. So "speed didn't vary much" holds for 8 → ~45 frames (+~30%), not for 2 fps on a 45 s clip (~2.2×). The live path's wall time today is dominated by reasoning decode, not prefill.

### Measurements (each: number, file:line or commit, date, host/model)

Latency vs frame count:
- **8 / 45 / 90 frames → ~45 / ~58 / ~100 s end to end**, clip 297 (45 s), serial, idle. "The whole increase is prefill at a flat ~1,500 tok/s, so time is linear in frames; decode is flat at 34–37 tok/s with ~1.1–1.4k output tokens. ~1,180 tokens per frame. 90 frames = 82.5k prompt tokens vs max_model_len 262,144. The router buffers rather than streams, so client-side TTFT is meaningless." `docs/complete/clip-reanalyze-2026-09.md:82`, measured 2026-09-26, DGX `qwen38-flash-next-vllm` via `auto-vision`. This is the only frame-count sweep in the repo, with one clip and one run per point.
- **91 frames (~84k prompt tokens), reanalysis body at 2 fps, thinking off, T=0, streamed:** DGX TTFT 63–68 s, wall 72–79 s, decode ~38 tok/s. 26 frames (25.8k tok): TTFT 21.5 s, wall 29.9 s. 41 frames (39.3k tok): TTFT 30.4 s, wall 38.9 s. Means over 10 clips: DGX wall 64.8 s, TTFT 55.2 s. RG GH200 wall 10.0 s, TTFT 8.7 s, decode 260 tok/s. `bench-results/rg-vs-dgx-2026-09-28.md:47-65`, 2026-09-28, DGX Flash-Next NVFP4 vs GH200 Flash-Next AWQ-W4A16. Frames came out at **~923 tokens each** (`:10`). The implied DGX image prefill is ~1,300 tok/s (84k / 64 s).
- **D44 (2026-09-29), same 2 fps reanalysis bodies:** 91 frames 65.4 s (27B on RG violet2) vs 86.3 s (DGX Flash-Next direct). 41 frames 27.4 vs 46.6 s. 26 frames 19.4 vs 35.4 s. `bench-results/d44-27b-vs-dgx-2026-09-29/README.md:15-20`, commit fe9a53d.
- **Live 8-frame body (prompt ~9.6k tokens total) on DGX `qwen38-flash-next-nvfp4-mtp`, today's uncommitted tuning bench:**
  - Thinking off (`effort none`): TTFT 6.3–7.6 s on rep 0–1 and 1.3–2.6 s on rep 2 (a possible prefix-cache effect, not verified). Wall 14–24 s, 370–630 completion tokens.
  - Production body (`reasoning_effort: low`, server-default thinking): TTFT 29–51 s (reasoning precedes content), wall 43.6–67.3 s, 1.2–2.1k completion tokens, 2.4–5.2k reasoning chars.
  - Source: `bench-results/detection-tuning-2026-09-29/live.dgx-flash.prod.{none,prod}.jsonl` and `scorecard.json` (kept local, not in the repo), 2026-09-29 22:04Z+.
  - Implication: at 8 frames, prefill is ~7 s of a ~45–67 s production wall, and **reasoning decode is the live-path cost**.
- **Live 8-frame body on RG violet2 27B** (`qwen3.8-27b`, :8445): wall 16–28 s, TTFT 12–24 s including reasoning, decode 300–555 tok/s. Same jsonl dir, `live.v2-27b.prod.prod.jsonl`, 2026-09-29.
- **Dense rescore pass 2 (12 frames, ~10.5–11.5k prompt tokens):** 19–24 s with thinking off, 47–76 s with the production body on DGX Flash-Next. Same files (the `p2` fields).
- **Prod DB, live `auto` verdicts** (read-only query, 2026-09-29): 27b-vl 83 rows avg 113 s (33–565 s, 2026-08-24..09-02); 27b-vl 11 rows avg 115 s; flash-next-nvfp4-mtp 6 rows avg 132 s (59–298 s, 09-08/09, likely swap-inflated); rg:qwen27b-a100 2 rows avg 24.3 s (09-29). Reanalysis rows: `qwen3.8-flash-next` (the borrowed RG vLLM node) 27 rows avg **20.3 s** at avg 83 frames; `qwen38-flash-next-vllm` (DGX) 17 rows avg 104.8 s at avg 88 frames.
  - **Discrepancy:** `docs/todo/rg-serving.md:47` says "first-pass detection with 8 frames averages 20.3 s/clip on the DGX (prod DB, 27 Flash-Next verdicts)". The only 27-row / 20.3 s group in the DB is the 2026-09-27 reanalysis batch on the borrowed RG node at ~83 frames. That line looks misattributed. Confidence: medium-high, because n and mean match exactly.
- **D10 original:** 27b-vl at `reasoning_effort: low` ~35 s/clip, down from 60–135 s at higher effort, on ~6–8 frames. `docs/research/spike-highlight-detection.md:29`, `docs/manifest/DECISIONS.md:44`, 2026-08-21. The config comment says "27b-vl inference on 8 frames runs 75–281 s" (cold swap ~281 s), `backend/src/esp_killfeed_backend/config.py:170`.
- **`noticed` field cost:** it "adds ~230 completion tokens, with no change in wall time because prefill dominates" (DGX, T=0.2, 2 fps reanalysis bodies). Commit 7ba7661 body, 2026-09-28.

DGX-side throughput (`/opt/ai/the router's repo`, read-only):
- **Worst-case killfeed request is 120 inline JPEG frames ≈ 140.7k tokens** (`serve/rg/README.md:52`). The router budgets 1,200 tokens per image (`docs/todo/rg-on-demand.md:229`).
- **DGX vLLM Flash-Next, 120 frames:** TTFT 96.3 s, decode 48.0 tok/s, MTP accept 3.74 (`docs/RESULTS.md:182`). That implies ~1,460 tok/s image prefill. Elsewhere at 140k frames, DGX TTFT is 128.8 s vs GH200 9.0–12.5 s, and decode is 48.4 vs 355 tok/s (`docs/RESULTS.md:43`, 2026-09-28).
- **Text cold prefill (~3.8k tokens):** DGX vLLM Flash-Next ~1,759 tok/s; sglang Flash-Next 2,263–2,455; DGX 27B sglang 2,520–2,620; GH200 ~17k (`docs/RESULTS.md:22-32`). Flash-Next vision prefill "~1.3–2k tok/s" (`docs/flash-next-vision-activation.md:52`). The DGX lane's image prefill is "~1,090" per D37 (`docs/todo/rg-on-demand.md:394`).
- **violet2 27B vision:** image prefill 1,547 tok/s; 100 frames (117k tokens) took 54.4 / 75.8 s (`docs/RESULTS.md:32,142`).
- **Images do not hurt MTP acceptance** on the vLLM lane: 1 image 2.31, 4 images 2.39, text 2.02 (`docs/RESULTS.md:38`).

Quality signals tied to frame density:
- **Audio-peak spike** (4 BF6 clips): audio-RMS peaks hit the real highlight in 4/4. "Uniform systematically misses late-clip payoffs… clip 8's 43s multi-kill was missed entirely (last uniform frame 39.5s, empty scope)". Scene-change (scdet) is noisy. `docs/research/spike-highlight-detection.md:21-24`, 2026-08-29.
- **Rescore in prod** (current verdicts): 4 triggered, 3 promoted (279: 0.45→0.52, 284: 0.45→0.72, 299: 0.38→0.72). Most rescore-era verdicts have since been replaced by reanalyses. The todo cites ~26% of the corpus (16/62) sub-0.5 at landing. `docs/todo/detection-tuning.md:39`.
- **Density was not the fix in the RG-vs-DGX misses.** At 2 fps / 91 frames, the DGX still invented a "downed → revenge kill" story (196) and RG missed a second double kill (214) (`bench-results/rg-vs-dgx-2026-09-28.md:32-36`). The `noticed` prompt change fixed both in 5/5 runs (commit 7ba7661). In D44 (2 fps), the DGX undercounted clip 290's "5 kills in a handful of seconds" as three (`bench-results/d44-27b-vs-dgx-2026-09-29/owner-labels.md`).
- **Today's live 8-frame scorecard** (4 owner-labeled clips × 3 reps; `scorecard.json`, uncommitted):
  - DGX Flash-Next, thinking off: post-agree 7/12, facts 16 correct / 2 wrong / 18 omitted, mean wall 25.7 s.
  - DGX Flash-Next, production body: 6/12, 15 / 5 / 16, mean wall 79.0 s.
  - violet2 27B, production body: 12/12, 21 / 6 / 9, mean wall 33.1 s.
  - Gemini paid (full video): 2/4 JSON (503s).
  - The large "omitted" counts at 8 frames are suggestive of under-sampling, but no matching 2 fps run on the same labels exists yet. The bench's `reanalyze` shape supports that run (`scripts/bench_detection_tuning.py:8`).

### Decisions about frames/fps (quote + file:line + date; say whether it covered live, rescore, or reanalysis)

- **Live, 2026-08-21 (D10):** "Frames: sample across the whole clip (not just the last 10s…). ~6–8 frames worked." `docs/research/spike-highlight-detection.md:30`. D10 also says "latency is a non-constraint (clips post next-day…)". `docs/manifest/DECISIONS.md:44`. Implemented as `detect_frames: int = Field(default=8)` with the comment "spike: ~6-8 worked; 8 ≈ 7040 img tokens" (`config.py:177-178`), commit 8bf04e5, 2026-08-23. **Unchanged since.** `git log -S detect_frames` shows only 8bf04e5 plus a coop comment in c0f1001.
- **Live, sampling prior, 2026-08-23:** "Evenly spaced frames across the clip are the v1 default; a denser second pass around the end (or around ASR reaction / audio-RMS peaks) is the reserve when 1-kill / save moments get missed." `docs/todo/detection-tuning.md:28`.
- **Rescore, 2026-09-01:** item 2 landed. When pass 1 < 0.5 and not auto_post, a 12-frame pass on audio-RMS peaks + 3 context + end cluster runs, promote-only. `docs/todo/detection-tuning.md:39`, `config.py:223-225`, commit 3a2a3f9. "ASR is not re-run… an 'ASR speech window' for frame placement stays a future option."
- **Reanalysis, 2026-09-26 (the fps decision):** "Settled — sampling is fixed-rate, not focused: reanalysis samples the whole clip at a fixed rate (`reanalyze_fps`, 2 fps default, 1 fps acceptable)… Rejected a note-parsing pre-step that locates the moment and samples a dense burst there, and any second rescore pass on reanalysis. At 2 fps a one-second animation already gets two frames… The ~100s cost on a 45s clip is irrelevant because review is async." `docs/complete/clip-reanalyze-2026-09.md:23`. "Why then: … The DGX had become fast enough that dense sampling was cheap (measured below)." (`:19`). Code: `config.py:230-241` (`reanalyze_fps=2.0`, "1.0 is acceptable if DGX time ever matters", `reanalyze_max_frames=120`), commit cfa0232. **Covers reanalysis only.**
- **Reanalysis/RG sizing, 2026-09-28:** "Settled — filter nodes by context, don't shrink frames… because fewer frames costs reanalysis quality." `docs/todo/rg-serving.md:36`. Mirrored on the DGX side (`docs/todo/rg-on-demand.md:36`). This is an owner assertion, not a measured quality curve.
- **Co-op synthesis:** `_FRAMES_PER_ANGLE = 3`, so "~3 frames per angle keeps group-synth token load near one solo detect (~8 frames)". `coop.py:52-53`.
- **Transcript, live + reanalysis, 2026-09-26 (clip-reanalyze D5):** timestamped `[m:ss.s–m:ss.s]` transcript lines and `Frame at ~Ns (m:ss):` labels for all detection. No native audio to the DGX: "Devon judged it unnecessary, and the DGX vision model may not accept it." `docs/complete/clip-reanalyze-2026-09.md:24,39`. Transcript stays "weak context… never a standalone trigger" (`detection-tuning.md:24`, `detect.py:585`).

### Gemini video spike findings (quote + source)

Source: `docs/research/spike-highlight-detection.md`, status complete, 2026-09-01, commit 4b7ce10.
- "Instead of ingesting a video at a fixed frame rate ('static'), the model runs an internal tool loop to dynamically search/scan/re-sample the video… Google's pitch is up to 88% fewer tokens… explicitly for long-form video (10-min to multi-hour). Our clips are 20–45s, so that regime does not apply to us."
- Cost, same model (gemini-3.7-flash, clip 136, 20 s): "static **3,641** total; agentic **8,937** total (6,655 of it tool-reingest + 857 thinking) — roughly **2.5× static**, and the gain was marginal (0.70 vs 0.58 on the same model; static already caught the miss)."
- On clip 136 (PEAK cliff save), static 0.58 (3.7) / 0.82 (3.6) and agentic 0.70 all found the moment the old qwen scored 0.20. That qwen baseline came from a superseded prompt ("may partly be a stale-prompt artifact"), and the re-score is still an open item.
- Recommendation: "the lever is a stronger *base* VLM, not agentic… Gemini **static**… OR the denser-second-pass sampling we already specced locally… The trial validates building item 2 more than buying agentic." "Agentic specifically: skip it… ~2.5× cost, marginal gain on short clips."
- API gotcha: "Do NOT set `response_mime_type="application/json"` with agentic" (empty output). The code carries this as `# NO response_mime_type` (`detect.py:1157`).
- Adoption: STATIC full-video Gemini became the **outage fallback only** (D10 amendment, 2026-09-01, `DECISIONS.md:48`; commit cd82419). Code: `media_processing="STATIC",  # spike: agentic ~2.5x cost, no gain on <45s clips` (`detect.py:1167`), no transcript sent because "Gemini has native audio" (`detect.py:1171`). Gemini is the only path where native audio reaches a model (`clip-reanalyze-2026-09.md:43,94`).
- Scale: 3,641 tokens for a 20 s clip (video + audio) vs ~9.6k for 8 JPEG frames on qwen. Gemini's static video is far cheaper per second of coverage than inline JPEGs. This is an observation from the numbers above; the spike doesn't state it.

### Existing proposals/todos for density, two-stage, or sequential narration (status)

- **Live-path fps change:** **none.** No todo, note, or commit proposes it. `rg-serving.md` Phase 3.1 is open: "Time the live-path request (8 frames plus rescore) on an RG lane against the DGX's 20.3 s" (`docs/todo/rg-serving.md:195`), and that baseline is the misattributed figure above.
- **Denser sampling around the beat:** built as the rescore pass (done 2026-09-01). The audio-peak spike suggests replacing most uniform frames with audio-peak windows in pass 1 too: "If/when we build it… Validate on a wider corpus first" (`docs/research/spike-highlight-detection.md`, audio-peak follow-up, deferred, not built in pass 1). "ASR speech window" frame placement is a future option (`detection-tuning.md:39`).
- **Transcript as clock / weighted higher:** `detection-tuning.md:40` item 3, open (`status: define`, gated on corpus).
- **Two-stage / perception-then-judgment:**
  - No separate-call proposal exists. The closest shipped thing is the **in-call `noticed` scratch list**: "Scan every frame before deciding what to say: list what the HUD shows in `noticed` first, then write the rest from it" (`prompts/battlefield-6.md:32,97`, commit 7ba7661, 2026-09-28). It fixed both RG-vs-DGX misses 5/5. `validate_verdict` drops it, and it stays in `detection_json.raw`.
  - Candidate prompt `prompts/candidates/battlefield-6.cand1.md:38` (untracked, today) extends `noticed` to every event in time order, and adds "the banner often falls between samples".
  - D10 rejected "a multi-signal agreement gate as the v1 primary". Its reserve list is "cheap CPU gate (audio + OCR agreement), dedicated OCR, audio-event model, cross-clip corroboration" (`DECISIONS.md:44`). The spike called "grounding with OCR'd facts… a later refinement" (`spike-highlight-detection.md:73`).
  - clip-reanalyze rejected a pre-step that locates the moment and then samples a burst (`clip-reanalyze-2026-09.md:23`).
- **Sequential/delta ("codec-like") narration:** **nothing** anywhere in the repo or the DGX docs. `grep` for narrat/sequential/delta/codec/perception found no hits relevant to detection.

### Code path facts (file:line)

All paths below are under `backend/src/esp_killfeed_backend/`.
- `detect.py:213-262` `sample_frames`: one ffmpeg `fps=n/duration` pass, `-frames:v n`, JPEG `-q:v 3` on the 720p SDR rendition. Timestamps are `(k+0.5)*duration/n`, so the last of 8 frames on a 45 s clip is at ~42.2 s.
- `detect.py:363-403` `_dense_timestamps`, and `:405-463` `sample_frames_dense`: per-timestamp `-ss` seeks. Priority is peaks, then the end cluster (last 10 s, guard 0.75 s), then 3 context frames. Constants are at `detect.py:87-113`.
- `detect.py:548-591` `build_messages`: system prompt, then a user text block (roster + optional note + timestamped transcript), then one `Frame at ~Ns (m:ss):` text part + one base64 `image_url` per frame. All frames go in a single user turn.
- `detect.py:727-738` `build_vlm_payload`: `reasoning_effort: "low"`, `response_format: json_object`, `temperature 0.2`, `max_tokens = detect_max_tokens` (4096).
- `detect.py:1558-1648` `maybe_rescore`: skips if threshold ≤ 0, frames ≤ 0, auto_post, or conf ≥ threshold. Reuses the pass-1 transcript.
- `detect.py:1700` live: `sample_frames(rendition, settings.detect_frames, …)` then transcribe, `build_messages`, `call_vlm`, `maybe_rescore`.
- `detect.py:1866-1867` reanalysis: `wanted = ceil(duration * reanalyze_fps)`, `n = min(reanalyze_max_frames, wanted)`, with `sampling.{frames,fps,capped}` recorded (`:1937-1939`).
- `detect.py:1115-1175` `call_gemini_vlm`: uploads the full rendition, `media_processing="STATIC"`, system prompt + `_GEMINI_VIDEO_ADAPTER`, no transcript, no `response_mime_type`.
- `config.py:170-178` (`dgx_timeout_s=600`, `detect_frames=8`), `:217-225` (`detect_rescore_threshold=0.5`, `detect_rescore_frames=12`), `:230-241` (`reanalyze_fps=2.0`, `reanalyze_max_frames=120`), `:280-283` (Gemini STATIC note).
- `coop.py:52-53,686-700`: 3 frames per angle.
- Bench harnesses: `scripts/bench_rg_vs_dgx.py:96` (2 fps body), `scripts/bench_detection_tuning.py:128-131` (live 8 + rescore 12). The `effort` axis is at `:68-77`, and `none` sends `enable_thinking: false`.

### Summary

**(a) Live path 8 frames → 1–2 fps.**
- Cost on the DGX Flash-Next lane is predictable and linear: ~0.92–1.18k tokens/frame at ~1.1–1.5k tok/s of image prefill.
  - A 45 s clip goes from ~9.6k to ~42k tokens at 1 fps (~45 frames) or ~84k at 2 fps (91 frames).
  - That adds roughly +25–35 s (1 fps) or +55–65 s (2 fps) of prefill per clip on top of today's live wall. Today's live wall is ~15–25 s thinking-off, or ~44–67 s with the production reasoning body.
  - On RG GH200 the 91-frame request is ~11.6 s. On violet2 27B it is ~65 s.
- D10 says latency is a non-constraint (next-day posting, async DM), and reanalysis already accepted ~100 s/clip on the same reasoning.
- Evidence that density helps quality is indirect:
  - uniform sampling misses late payoffs (audio spike);
  - rescore promoted 3/4 recent triggers;
  - the owner asserted "fewer frames costs reanalysis quality".
- Evidence that density is not sufficient is direct: at 2 fps the models still made kill-count and story errors, and the `noticed` prompt change fixed them.
- No A/B of 8 frames vs 1–2 fps against owner labels exists. `scripts/bench_detection_tuning.py` already builds both shapes for the 4 labeled clips, so it is the smallest next check.
- Side effect to weigh: at 2 fps the live request would need ≥ ~110k context on long clips, which interacts with the `min_ctx` 128000 node filter (fine) and with the rescore pass (probably redundant at 2 fps, as clip-reanalyze concluded for reanalysis).

**(b) Sequential/delta narration pass.** No prior measurement, proposal, or rejection exists. Relevant priors:
- The model already gets time-labelled frames and a timestamped transcript in one turn.
- The `noticed` time-ordered event list is a single-call approximation of narration, and it measurably fixed the omissions it was aimed at, at ~230 extra output tokens.
- A multi-call sequential pass would multiply decode cost. Decode is the DGX's weak side (~34–48 tok/s) and already dominates live wall.
- Gemini STATIC shows native video is ~4–25× cheaper in tokens per second of coverage than inline JPEGs, but it is cloud-only by D10.

**(c) Perception-then-judgment split.**
- D10 rejected a cheap multi-signal gate as the *primary* path. It kept OCR / audio-event / CPU gates as reserves "only if a bottleneck shows".
- clip-reanalyze rejected a locate-then-burst pre-step as "extra machinery bought nothing".
- The in-call split (`noticed` first, then verdict) is shipped for BF6 and is the evidence-backed form. A two-call split has no measurement.
- The disputed-clip labels show perception errors (weapon/vehicle identity, missed aircraft, kill undercount) rather than judgment errors as the dominant failure. A perception-focused stage would target the right failure class, but that is an inference.

**Owner's "we decided 1–2 fps" memory.** Supported for the **reanalysis path only** (clip-reanalyze, 2026-09-26: "2 fps default, 1 fps acceptable", justified by "DGX had become fast enough that dense sampling was cheap" and "review is async"). "Speed didn't vary much" matches the 8 → 45-frame step (~45 → ~58 s), but the same measurement says time is linear in frames, and 90 frames took ~100 s (2.2×). Nothing extended the decision to the live path. `detect_frames=8` has been untouched since 2026-08-23.

**Still unknown:**
- Quality at 8 frames vs 1 fps vs 2 fps on the live prompt against owner labels. This is the main gap, and the bench can run it.
- Whether the rep-2 TTFT drop (7 s → 1.5 s) on the DGX nvfp4-mtp lane is prefix caching. If it is, repeated-body benches understate cold prefill.
- The true live-path baseline on Flash-Next. `rg-serving.md:47`'s 20.3 s appears to be reanalysis-on-RG rows, and prod holds only ~9 live Flash-Next/RG rows.
- Clip 136's re-score with the current qwen prompt (open since the Gemini spike).
- Whether the DGX vision lanes accept native video or audio input. The docs only say "may not accept".
- How often the rescore would still fire, or matter, if pass 1 were dense.
