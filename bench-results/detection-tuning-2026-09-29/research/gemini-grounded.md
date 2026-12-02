## Grounded Web Brief
(route: agy — inline model-written links; load-bearing ones re-fetched with WebFetch. Note the model wrote the vision URL for video claims; the real page is video-understanding.)

### Finding 1: Gemini video defaults and agentic mode
- **Source**: https://ai.google.dev/gemini-api/docs/video-understanding
- **Claim**: Video is sampled at 1 FPS by default; `"fps": 0.5` is shown as a custom rate (via a `processing` config object, not necessarily `video_metadata`). Low resolution is 66 tokens/frame, high is 258 tokens/frame. Timestamps are queried in MM:SS. Agentic mode "uses up to 88% fewer tokens for long-form content" versus static processing (listed on Gemini 3.8 Flash, 3.7 Flash, 3.6 Flash, 3.5 Flash Lite).
- **Status**: cited (the 88% is for long-form content; not shown for 20-45 s clips)

### Finding 2: Gemini token rate
- **Source**: https://ai.google.dev/gemini-api/docs/tokens
- **Claim**: Video is "263 tokens per second (applies to static processing)"; audio is 32 tokens/second. Model's "~3,000 to ~8,700 tokens per 30 s" range is roughly consistent with 66-258 tokens/frame at 1 FPS but not quoted by the page.
- **Status**: cited (tokens/s); the $0.0013 per-clip price is UNCITED (pricing page not fetched)

### Finding 3: Perception-then-reasoning pipelines beat end-to-end (LLoVi)
- **Source**: https://arxiv.org/abs/2312.17235
- **Claim**: "On EgoSchema ... our method achieves 50.3% accuracy, outperforming the previous best-performing approach by 18.1% (absolute gain)." Short-clip captioner followed by an LLM reasoner.
- **Status**: cited

### Finding 4: Agentic frame inspection (VideoAgent)
- **Source**: https://arxiv.org/abs/2403.10517
- **Claim**: "VideoAgent achieves 54.1% and 71.3% zero-shot accuracy with only 8.4 and 8.2 frames used on average" (EgoSchema, NExT-QA).
- **Status**: cited

### Finding 5: Iterative frame selection (Temporal Chain of Thought)
- **Source**: https://arxiv.org/abs/2507.02001
- **Claim**: The VLM itself "iteratively identif[ies] and extract[s] the most relevant frames"; more inference-time compute for context selection improves accuracy. The model's "DeepMind" attribution is unverified. Results are on hour-long videos, not short clips.
- **Status**: cited (core claim only)

### Finding 6: Streaming / incremental video LLM (VideoLLM-online)
- **Source**: https://arxiv.org/abs/2406.11816
- **Claim**: LIVE framework "enables temporally aligned, long-context, and real-time conversation within a continuous video stream"; over 10 FPS on an A100 for 5-minute videos. Requires model training, so not a prompt-only technique.
- **Status**: cited

### Finding 7: Killfeed CV uses template matching plus OCR (Valoscribe)
- **Source**: https://github.com/SphinxNumberNine/valoscribe
- **Claim**: Template matching for agent detection; OCR + template matching for score/timer/spike; Tesseract required "for killfeed text extraction". The model's "weapon icons" and "near-realtime" specifics were not confirmed.
- **Status**: cited (general approach only)

### Finding 8: Frame-count/FPS plateau for temporal order
- **Source**: https://arxiv.org/abs/2410.10818 (TemporalBench)
- **Claim**: TemporalBench covers event order/frequency, and GPT-4o reaches only 38.5%. The page did NOT support "uniform FPS beyond 2-4 plateaus or degrades order accuracy"; MVBench and Video-MME claims (arXiv:2311.17005, 2405.21075) were not fetched.
- **Status**: UNCITED (the plateau/static-bias and "32-64 frames" claims)

### Finding 9: Other model-asserted claims not verified
- **Source**: none fetched (Flash-VStream arXiv:2406.08085, VideoTree 2405.19209, Socratic Models 2204.00598, Qwen2.5-VL 2502.13923, Overwolf GEP, NVIDIA Highlights, Allstar.gg)
- **Claim**: Existence of these systems is plausible; specifics (Qwen2.5-VL min/max_frames 4/768, Overwolf hooks the game engine, Allstar parses demos) are unchecked. The "100% precision on kill counts" claim for the OCR+VLM hybrid is the model's own assertion.
- **Status**: UNCITED

### Summary
- Native video: Gemini samples 1 FPS by default, fps is configurable, MM:SS timestamps are supported, and 263 tokens/s makes a 30 s clip cheap (about 8k tokens). Raising fps for burst kills is a supported knob.
- Two-stage split (dense timestamped perception log, then LLM judgment) is the best-supported architecture (LLoVi, VideoAgent, Socratic-style), though evidence comes from long egocentric QA, not games.
- Iterative or streaming approaches (T-CoT, VideoLLM-online) support the "sequential/delta narration" idea in principle; VideoLLM-online needs training.
- Killfeed OCR/template matching on cropped HUD regions is used in open-source esports parsers (Valoscribe); the claim that it guarantees exact counts is UNVERIFIED and should be tested on BF6 clips.
- The claim that more frames degrade temporal order was not supported by the cited page; do not rely on it.
