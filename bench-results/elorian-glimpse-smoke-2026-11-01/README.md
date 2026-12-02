# Elorian Glimpse vs DGX — console smoke test, 2026-11-01

**Finding:** on 7 prod clips, Glimpse made the same auto-post call as the DGX on 6 of 7 clips, and the one split (153, a highlight) went Glimpse's way, so a better video model would have changed one verdict of seven. The three highlights both models miss (136 co-op save, 274 match-winning finish, 320 single kill + ragdoll) look like a judgment-bar problem more than a perception one, but this smoke test can't separate the two: the inputs differed (whole video + audio vs stored DGX verdicts from three different model/frame-rate eras), it is n=1 per clip, and Glimpse misread 136's save and missed 320's feed-only kill, so perception still contributes. Glimpse described the clips more accurately (1 clear win, 1 split, 1 partial) at roughly 10x the DGX's latency, and costs money beyond the free console. Decision: fix the prompt on the DGX first; keep Glimpse in reserve for if detail accuracy (kill counts, attribution) becomes the problem.

One run per clip on one model each is a smoke test, not a score — no repeatability or precision claim rests on it.

## Setup

- **Glimpse:** Elorian web console on the free chat plan, default effort (`xhigh` per the API docs; the console's actual setting not shown), one new chat per clip. Input: the clip's web rendition + the exact prompt the app's Gemini fallback sends (game system prompt + `_GEMINI_VIDEO_ADAPTER` + first-name roster context), built inside the live container by `detect.load_prompt` / `detect.build_roster_context` on the server at commit `7159dc6`. No transcript — Glimpse transcribes the audio itself.
- **DGX:** the verdict already stored in prod (`clips.detection_json`, and the replaced one from `detection_history` where a reanalysis exists) — see `dgx-verdicts.json`. The stored verdicts span three DGX eras, so they are not one baseline: 136, 274, 289 are `qwen3.8-27b-vl` from the 8-frame era (frame count not recorded); 316 (46 frames), 320 (16) and 331 (21) are current 1 fps pass-1 verdicts (`detect_fps=1.0`, capped at `detect_max_frames=80`) on `rg:flash-next-gh200` / `swift-flash-next-vllm`; 153 is a 2 fps reanalysis (91 frames, `qwen38-flash-next-vllm`). All got the transcript. Glimpse watched the whole video, so neither side saw identical inputs.
- **Clips:** chosen to cover DGX misses on real highlights (136, 274, 320), an agreed positive (316), co-op non-BF6 (153), and high-scoring unposted clips (289, 331). Renditions are not stored here; re-fetch from the server at `$SQUADCAM_DATA_ROOT/app_data/media/renditions/<id>.mp4`.

## Files

- `results.md` — the per-clip comparison table with Devon's ground truth.
- `glimpse-<id>.json` — Glimpse's answer, verbatim.
- `dgx-verdicts.json` — the stored DGX verdict fields per clip (`dgx_current`, `dgx_first_history`) and which prompt file applied.

## Findings

- **Verdicts:** both models auto-post 316, 289, 331 (all real highlights) and both miss 136, 274, 320 (all real highlights). The only split is 153 (Chained Together, labeled a highlight on 2026-11-02, so Glimpse got it right): Glimpse `auto_post` true at 0.55, DGX false at 0.60.
- **Scores on the misses rose but stayed under the bar:** 136 0.20 → 0.45, 274 0.50 → 0.62, 320 0.55 → 0.55.
- **Detail accuracy:** 316 — Glimpse found all 8 kills (single, triple, quad), the DGX undercounted to a quad. 320 — the truth is one kill shown only in the feed at the start plus one scoped kill at 12 s; the DGX got the count of 2 but called the first a melee, Glimpse described the scoped kill well and missed the feed-only kill. 136 — the save is at 0:14; Glimpse put `best_frame_ts` at 14.8 but read it as a funny ledge pile-up, the DGX saw nothing.
- **Audio:** Glimpse lined voice reactions up with the beats ("there's that double kill", "We just won!", "that was iconic").
- **Contract:** all 7 answers were valid JSON with the prompt's fields, in-range timestamps and the right owner credited (incl. 316, Sam on Xbox as `stormiercoast`). 3 of 7 embedded Elorian console links (`[0:14](video:file-…)`) in `reason`, which would leak into Slack text.
- **Latency:** 139–259 s per clip in the console vs ~20 s (DGX live) / ~65 s (DGX reanalysis). The API's faster `high` effort is untested.
- **Labels:** 2 of the 3 "not posted" clips (289, 331) are real highlights (seen on the web feed; forgot to post), so "not posted" is not a usable negative label for any future bench — negatives must be marked explicitly.

## Glimpse API facts (from the quickstart, read 2026-11-01)

OpenAI-compatible at `https://api.elorian.ai/v1`, model `glimpse`; video via `/v1/files` upload (≤512 MB) then a `video_url` part with `file://<id>`, one video per request; clips ≲5 min are watched whole; built-in ASR; `reasoning_effort` high / xhigh (default) / max; no custom function tools; zero data retention for API requests (console conversations are kept); API requires purchased credits ($0.60 / $3.00 per M input/output tokens). Also on OpenRouter as `elorian/glimpse`.
