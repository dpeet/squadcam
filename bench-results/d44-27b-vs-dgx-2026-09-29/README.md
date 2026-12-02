# D44: 27B on violet2 vs DGX Flash-Next, killfeed reanalysis requests (2026-09-29)

**Result: the 27B on violet2 is a usable `auto-vision` lane. It was 1.3x faster than the DGX on the same requests (65.4 s vs 86.3 s on 91-frame clips), and all 20 outputs were valid JSON. But it said `auto_post: true` on all 10 clips, while the DGX said it on 8. Both agreed on the kill content of 9 of 10 clips.** Ten clips can't rank the two models' quality.

## Setup

- **Requests:** 10 real reanalysis requests, built by `scripts/bench_rg_vs_dgx.py prepare` and sent by `scripts/bench_d44_router_lane.py`. They sample at 2 fps with the stored transcript and use temperature 0, `enable_thinking: false`, and streaming. Byte-identical bodies went to both legs.
- **Clips:** 298, 297, 296, 295, 294, 293, 292, 291, 290 and 225. Seven have 91 frames (~84k prompt tokens), two have 41 frames and one has 26.
- **Legs, run sequentially:**
  - router: llm-router `:8444` with model `auto-vision`. All 10 were served with `X-Router-Model: rg:qwen27b-a100` and `X-Router-Lane: rg`.
  - dgx: the model server directly with the resident `qwen38-flash-next-nvfp4-mtp`.

## Speed (wall time per request, client side)

| Frames | Clips | 27B violet2 mean | DGX Flash-Next mean |
|---|---|---|---|
| 91 | 7 | 65.4 s | 86.3 s |
| 41 | 2 | 27.4 s | 46.6 s |
| 26 | 1 | 19.4 s | 35.4 s |
| all | 10 | 53.2 s | 73.3 s |

For reference, the GH200 Flash-Next took 11.6 s on 91-frame clips in the 2026-09-28 bench.

## Verdicts

- **JSON:** 10 of 10 valid on each leg. No `finish_reason: length`.
- **Posting:** the 27B said `auto_post: true` on 10 of 10 (confidence 0.85–0.95), and the DGX on 8 of 10. The DGX said no, at 0.6, on 294 and 290.
- **Owner Post clicks** (only a weak label, because `DM_SENT` just means "not posted yet"):
  - 290 was POSTED: the 27B matches and the DGX doesn't.
  - 294 is DM_SENT: the DGX matches and the 27B doesn't.
  - 291 and 292 were POSTED: both models said post.
- **Kill content:** the models agree on 9 of 10 clips. The exception is 297: the 27B says an RPG-7V2 destroyed a tank, the DGX says a long-range launcher destroyed an IFV. That wasn't checked against the frames.
- **Detail:** the 27B's `reason` is shorter and less specific on 294, where it omits the RPG vehicle damage and the jet the DGX describes.
- **Precision risk:** a model that never says no weakens killfeed's precision-first rule (D2) if auto-post is ever turned on. It's harmless today, because auto-post is off and the owner's Post click decides.

**Owner-corrected ground truth for the four disputed clips (297, 294, 290, 296) is in `owner-labels.md`.** It supersedes the kill-content and post-call notes above: on 297 the 27B was right about both the weapon and the tank; on 294 the DGX's aircraft event was real (a UH-79); 290 is a clear post; and 296 happened after landing, not mid-air.

Raw rows: `router.jsonl` and `dgx.jsonl`. Clip manifest: `rg-vs-dgx-clips.json`.
