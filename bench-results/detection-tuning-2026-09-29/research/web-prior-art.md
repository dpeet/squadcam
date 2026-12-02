# Prior Art Brief: structuring VLM analysis of short gameplay clips

Researched 2026-09-29 via WebSearch/WebFetch plus `gh api`/`curl` reads of repos and HF configs. Quotes marked "(via fetch summarizer)" came through WebFetch's summarizing model and should be spot-checked against the primary page before anyone relies on them; numbers read directly from code/config are marked "(read directly)".

**Bottom line:** The strongest prior art for this failure set is not a better VLM prompt. It is a hybrid. A dense, cheap, deterministic pass over the killfeed region (OCR or template matching at ~4 fps) produces a timestamped kill log. The VLM then sees denser frames, or native video with timestamps, and judges on top of that log. One open-source project already does killfeed OCR for **Battlefield 6** specifically (montage_maker, Finding 5.1). The owner's codec-like idea has direct published prior art (CodecCap, ProgressCaptioner). Both papers show that off-the-shelf VLMs are weak at frame-to-frame deltas without fine-tuning, and that they hallucinate progression. So it is worth a bench, but it is not a known-good zero-shot technique.

Assumption: "Qwen3.8" is in the Qwen3-VL lineage. The token math below uses the published Qwen3-VL processor configs, and it reproduces the ~900 tokens/frame at 720p that the project already observed.

## 1. Frame sampling density

### Finding 1.1: Qwen3-VL native video path: 2 fps default, textual timestamps, 2-frame temporal patches (half the tokens per frame vs separate images)
- **Source**: https://github.com/QwenLM/Qwen3-VL ; https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct/resolve/main/video_preprocessor_config.json ; https://arxiv.org/html/2511.21631v1
- **Evidence type**: implementation (model config + README + tech report)
- **Solution**: Frames go in as a `video`, not N images. Each temporal patch is prefixed with a text timestamp. The README (via fetch summarizer) says the default is "fps is set to 2" with `do_sample_frames=True`. A pre-extracted frame list can be passed as `"type": "video"` with `sample_fps` so timestamps are computed. vLLM accepts `mm_processor_kwargs: {"fps": 2, "do_sample_frames": True}`. The tech report says "each video temporal patch is prefixed with a timestamp expressed as a formatted text string—e.g., <3.0 seconds>" (via fetch summarizer).
- **Result**: The config (read directly) has `"patch_size": 16, "temporal_patch_size": 2, "merge_size": 2`, and the video `longest_edge` is 25165824 px (= 24,576 tokens × 32×32). Computed: 1280×720 / (32×32) = 900 tokens per image, which matches the observed ~900. In video mode two consecutive frames share one token grid, so the cost is ~450 tokens/frame. A 45 s clip at 2 fps is 90 frames ≈ 45 × 900 ≈ 40.5k tokens, which exceeds the 24,576-token default budget, so the processor would downscale. The tech report used "2 fps ... for all other benchmarks" (4 fps for Charades-STA) with "Maximum tokens per frame ... 640 to 768" (via fetch summarizer).
- **Status**: confirmed (config read directly). Timestamp and eval-fps quotes are partial (summarizer).
- **Caveats**: Whether Qwen3.8/Flash-Next keeps `temporal_patch_size=2` and text timestamps is UNVERIFIED. Check the model's `video_preprocessor_config.json`. Merging a frame pair can blur two kills that land 0.5 s apart.

### Finding 1.2: Gemini static mode samples 1 fps by default, and Google itself warns this misses fast action
- **Source**: https://ai.google.dev/gemini-api/docs/video-understanding ; https://ai.google.dev/gemini-api/docs/media-resolution
- **Evidence type**: capability (official docs)
- **Solution**: "Frames are extracted at 1 FPS and placed into context (default for all models)". An `fps` override exists in the processing config, and so do `start_offset`/`end_offset` clipping and `MM:SS` timestamps in prompts.
- **Result**: Low resolution is "66 tokens per frame" and high is "258 tokens per frame", with "32 tokens per second" for audio: "Approximately 100 tokens per second of video at default (low) media resolution, or approximately 300 ... at high" (via fetch summarizer). For Gemini 3, `low`/`medium` = 70 and `high` = 280 tokens per frame, and "For video, `low` and `medium` settings are treated identically". Use `high` "when the use case involves reading dense text (OCR) or small details". Static mode may "miss details in videos with rapid motion or quick scene changes".
- **Status**: confirmed (official docs; the two doc pages give slightly different per-frame numbers, 258 vs 280, which likely reflects model generations).
- **Caveats**: Budget math for a 45 s clip at fps=4 and high resolution is ~180 × 280 ≈ 50k tokens (computed, UNVERIFIED against billing). Killfeed text is exactly the "small text" case that needs `high`.

### Finding 1.3: Denser sampling helps momentary events, but not monotonically; counting stays the worst task
- **Source**: https://www.alphaxiv.org/abs/2606.02522 (Moment-Video; code https://github.com/VisionXLab/Moment-Video)
- **Evidence type**: benchmark
- **Solution**: This benchmark targets "momentary visual events", with a Temporal Counting category among others.
- **Result**: "denser sampling generally improves performance, but the gains are model-dependent and not strictly monotonic". For Gemini-3.1-Pro, "26.9% (1 FPS) to 38.3% (5 FPS)", then "36.3% (8 FPS) and 36.6% (16 FPS)". The best model reached "31.14% on counting tasks versus 50.37% on temporal occurrence detection". Models "still struggle to count transient actions or fast-changing objects" (via fetch summarizer).
- **Status**: partial (summarizer quotes; arXiv preprint).
- **Caveats**: The ~5 fps knee is one model on one benchmark. Still, it is the only sourced fps-vs-accuracy curve for brief events found, and it argues for 2–5 fps around action rather than 8 frames per 45 s (~0.18 fps).

### Finding 1.4: VLM repetition counting is near-random at typical sampling
- **Source**: https://arxiv.org/abs/2604.23407 (PushupBench) ; https://arxiv.org/html/2501.02955v1 (MotionBench, CVPR 2025)
- **Evidence type**: benchmark
- **Result**: PushupBench uses "446 long-form clips (avg. 36.7s)", which is close to this project's clip length. "The best frontier model achieves 42.1% exact accuracy; open-source 4B models score ~6%", and "weaker models exploit the modal count rather than reason temporally". MotionBench says for Repetition Count "all models, except GLM-4V-9B with TE Fusion and GLM-4V-plus, scored near random", and fast motion showed the lowest performance (via fetch summarizer).
- **Status**: confirmed (abstract-level) / partial (MotionBench category detail).
- **Caveats**: These count repetitions of one action, not HUD-announced kills. The takeaway is that asking the VLM to count is the weak link, so counts should come from a deterministic signal (Mechanism 5).

### Finding 1.5: fps sampling beats uniform-N sampling (Apollo)
- **Source**: https://arxiv.org/abs/2412.10360
- **Evidence type**: benchmark (training/design study)
- **Result**: The paper "demonstrated that fps sampling during training is vastly preferable to uniform frame sampling" (via fetch summarizer).
- **Status**: partial (a training-time finding; inference implication inferred)
- **Caveats**: Models trained with fps sampling and timestamps (Qwen3-VL is) expect time-consistent spacing. "8 frames evenly spread" with no timestamps throws away the time signal the model was trained on.

### Finding 1.6: Query- and diversity-aware keyframe selection (AKS, Q-Frame, FOCUS, AdaRD-Key)
- **Source**: https://github.com/ncTimTang/AKS (238 stars, CVPR 2025) ; https://arxiv.org/html/2506.22139v2 (Q-Frame) ; https://arxiv.org/pdf/2510.27280 (FOCUS)
- **Evidence type**: implementation (AKS code released)
- **Solution**: Pick keyframes by CLIP-style relevance to the prompt plus temporal coverage, under a fixed frame budget.
- **Result**: Search-snippet claims, UNVERIFIED against the papers: FOCUS improves "Qwen2-VL-7B, LLaVA-OV-7B, and LLaVA-Video-7B models by 4.6–6.7% on LongVideoBench", and "AKS consistently outperforms Q-Frame".
- **Status**: unconfirmed (numbers from search snippets)
- **Caveats**: These are built for long videos (minutes to hours) and semantic queries. For 45 s clips whose question is always "what kills happened", a game-signal selector (killfeed change, audio peak) is more targeted than CLIP relevance. Scene-change selection (ffmpeg `select=gt(scene,0.4)`, per https://blog.gdeltproject.org/using-ffmpegs-scene-detection-to-generate-a-visual-shot-summary-of-television-news/) is a poor fit for continuous first-person footage. I found no source measuring it for VLM input, so the signal is insufficient.

## 2. Sequential / incremental ("codec-like") description

### Finding 2.1: CodecCap: keyframe "I-frame" captions plus residual "P-frame" delta captions (the owner's idea, published)
- **Source**: https://www.alphaxiv.org/abs/2605.26967 ; https://arxiv.org/html/2605.26967
- **Evidence type**: implementation (trained model; dataset "will be released", no code link found)
- **Solution**: "Keyframe captions exhaustively encode stable visual context, while residual captions capture temporally only localized actions, motions and changes." Segments come from codec metadata plus shot detection. Residuals are emitted as `{frame_pair, delta_caption}` JSON that must "describe only visible changes relative to the previous frame". The authors note "Pairwise frame comparison is sensitive to compression artifacts, occlusion, and camera jitter", so they give the VLM a sliding window of consecutive frames. A text-only LLM then validates and synthesizes.
- **Result**: Fine-tuned (Qwen3.5-35B-A3B base, SFT on CodecVDC-100K, 64 H800s) on VidCapQA: overall "49.5%" vs "44.4%" base, Temporal sequence "45.8% (+12.0%)", Counting "38.1% (+1.2%)". Gemini-3.1-Pro-Preview reports 47.9% overall (via fetch summarizer; a second fetch reported 51.8% for Gemini captions, so the table is ambiguous).
- **Status**: partial (preprint, trained model, no code, summarizer numbers disagree on the Gemini baseline)
- **Caveats**: The gain comes from fine-tuning, not prompting. The residual formulation helped temporal order (+12 pts) far more than counting (+1.2 pts), which is exactly the pattern relevant here: codec narration may fix the parachute→landing→RPG order failure but is unlikely to fix the 5-kill undercount.

### Finding 2.2: ProgressCaptioner: off-the-shelf VLMs fail at frame-by-frame progression captions
- **Source**: https://arxiv.org/html/2412.02071 (CVPR 2025) ; project https://vision.cs.utexas.edu/projects/ProgressCaptioner
- **Evidence type**: problem report + implementation (7B model)
- **Solution**: Stage I trains on frame pairs. Stage II extends to full sequences "using a two-frame sliding window".
- **Result**: When GPT-4o, Gemini-1.5-Pro, and Qwen2-VL were prompted to caption consecutive frames, the failures were "overly coarse" near-identical captions, "Temporal hallucination" (models "incorrectly suggest progression that is not visible"), and temporal inconsistency. ProgressCaptioner scored "1.8× to 2.7× better" than open-source VLMs, with 31.6% user preference vs 8.6–15.9% (via fetch summarizer).
- **Status**: confirmed (the failure modes are the paper's motivation) / partial (numbers via summarizer)
- **Caveats**: This is the most direct warning for a zero-shot codec prompt. Expect invented "then he fires again" deltas. Mitigation from both papers: a sliding window of 2+ frames per step, and a verifier pass.

### Finding 2.3: Streaming video-LLMs that narrate over time (VideoLLM-online, StreamingVLM)
- **Source**: https://github.com/showlab/videollm-online (683 stars, CVPR 2024) ; https://github.com/mit-han-lab/streaming-vlm (1085 stars)
- **Evidence type**: implementation
- **Solution**: VideoLLM-online (Llama-3-8B) uses "Frame FPS: 2 for training, 2~10 for inference", "CLS token + 3x3 average pooled spatial tokens" per frame, and decides per frame whether to speak. StreamingVLM (Qwen-VL based) keeps "attention sinks, recent vision/text tokens" in a compact KV cache for live commentary.
- **Result**: VideoLLM-online runs at "5 ~ 10 FPS on NVIDIA 3090 GPU, 10 ~ 15 FPS on A100". StreamingVLM runs "up to 8 FPS on a single H100" with "66.18% vs GPT-4o mini" win rate (via fetch summarizer). From a competing paper (search snippet, UNVERIFIED): "VideoLLM-Online, without any cache management, quickly degenerates into repetitive loops", and "StreamingVLM ... producing short, fragmented sentences".
- **Status**: confirmed (repos exist; throughput figures from READMEs via summarizer)
- **Caveats**: These require their own fine-tuned checkpoints (~10 tokens/frame), not a drop-in prompt for a 27B–180B general VLM. For 45 s offline clips, streaming buys nothing that a one-shot native-video call doesn't.

### Finding 2.4: Streaming Dense Video Captioning (Google): earlier captions fed forward as context
- **Source**: https://arxiv.org/html/2404.01297v1 ; code in https://github.com/google-research/scenic
- **Evidence type**: implementation
- **Solution**: A clustering memory with fixed size, plus "decoding points" where event captions are emitted "incorporating predictions from earlier decoding points as contextual cues" (search summary).
- **Result**: Reported state of the art on ActivityNet, YouCook2, and ViTT (per search summary; exact numbers not fetched, UNVERIFIED).
- **Status**: partial
- **Caveats**: A trained captioner, not a prompting recipe. It is the cleanest academic precedent for "running narrative conditioned on prior output".

### Finding 2.5: Event-VStream: generate text only at detected state transitions
- **Source**: https://arxiv.org/abs/2601.15655
- **Evidence type**: implementation (no code link found)
- **Solution**: It "detects meaningful state transitions by integrating motion, semantic, and predictive cues, and triggers language generation only at those boundaries", then consolidates into a memory bank.
- **Result**: "+10.4 points on OVOBench-Realtime" over VideoLLM-Online-8B (via fetch summarizer).
- **Status**: partial
- **Caveats**: The transferable idea is to emit a delta only when something changed. In this domain the cheap "something changed" detector is a new killfeed row or an audio transient.

### Finding 2.6: Chain-of-Frames / Temporal Chain of Thought: reasoning that must cite frames
- **Source**: https://arxiv.org/html/2506.00318v1 (code https://github.com/SaraGhazanfari/CoF, 40 stars) ; https://arxiv.org/html/2507.02001v1 (Google DeepMind)
- **Evidence type**: implementation (CoF, fine-tuned) / benchmark (TCoT, inference-only)
- **Solution**: CoF uses reasoning traces "with explicit references to frames" ("Frame 1", "Frame 2"). TCoT uses "the VLM itself to iteratively identify and extract the most relevant frames" before answering.
- **Result**: CoF-4B scored "Video-MME: 59.7% (4.8% improvement)" and "MVBench: 76.1% (5.3% improvement)". TCoT on EgoSchema (180 frames) scored "75.2% ... versus 72.6% baseline", and on LVBench "61.7% versus 50.3%" at equal 32K context, with Gemini 1.5 Flash at "258 tokens per frame" (via fetch summarizer).
- **Status**: partial
- **Caveats**: The CoF gains need fine-tuning. The zero-shot analogue is to require each claimed event in the verdict to cite a frame index or timestamp, which is cheap to test. TCoT's gains are largest on long video; for short EgoSchema clips the gain was +2.6 pts.

## 3. Perception-then-judgment separation

### Finding 3.1: LLoVi: dense short-clip captions, then an LLM reasons with a summarize-first prompt
- **Source**: https://arxiv.org/html/2312.17235v3 ; code https://github.com/CeeZh/LLoVi (106 stars, EMNLP 2024)
- **Evidence type**: implementation
- **Solution**: Caption dense short clips with a visual captioner, concatenate the captions, and have the LLM summarize the noisy captions before answering.
- **Result**: "extracting visual captions from consecutive 1-second video clips of the long video input leads to the best results", with performance degrading at 2, 4, and 8 s. Captioner choice mattered: LaViLa "55.2%" vs BLIP-2 "50.6%". Multi-round summarization gave "+3.6%" (via fetch summarizer).
- **Status**: confirmed (code released; numbers via summarizer)
- **Caveats**: The finding that 1 s granularity beats 8 s directly supports denser perception windows. Captioner quality bounds everything downstream, and a caption cannot recover a kill it did not see.

### Finding 3.2: VideoAgent: an LLM agent requests frames and captions iteratively
- **Source**: https://arxiv.org/abs/2403.10517 ; code https://github.com/wxh1996/VideoAgent (153 stars)
- **Evidence type**: implementation
- **Result**: "VideoAgent achieves 54.1% and 71.3% zero-shot accuracy with only 8.4 and 8.2 frames used on average" on EgoSchema and NExT-QA (abstract, verbatim).
- **Status**: confirmed
- **Caveats**: The agent loop suits sparse evidence in long video. For 45 s clips with dense action, an agent loop mainly adds latency. The useful pattern is the second pass: re-query a window when confidence is low.

### Finding 3.3: VideoTree: coarse-to-fine keyframe tree, captions, then LLM reasoning
- **Source**: https://arxiv.org/abs/2405.19209 ; code https://github.com/Ziyang412/VideoTree (171 stars)
- **Evidence type**: implementation
- **Result**: "achieving 61.1% and 75.6% accuracy on the test set without additional video-specific training" on EgoSchema and NExT-QA, "with less inference time" (abstract, verbatim).
- **Status**: confirmed
- **Caveats**: Long-video oriented, so the fit is weak for 45 s. It is included as the canonical training-free caption→reason pipeline.

### Finding 3.4: MM-VID: video-to-script (timestamped textual script) with GPT-4V, then LLM reasoning
- **Source**: https://arxiv.org/abs/2310.19773
- **Evidence type**: implementation description (Microsoft; no code found)
- **Solution**: "MM-VID uses a video-to-script generation with GPT-4V to transcribe multimodal elements into a long textual script", covering "character movements, actions, expressions, and dialogues".
- **Status**: partial (abstract only)
- **Caveats**: This is the closest match to the owner's "narrative that accounts for time" as a separate perception artifact. No quantitative ablation of script vs direct was captured.

### Finding 3.5: HPP: constrain VLM perception to structured, countable outputs aggregated by code
- **Source**: https://arxiv.org/abs/2606.21734 (project awaisrauf.com/HPP)
- **Evidence type**: implementation description
- **Solution**: An LLM "strategically probes content and invokes a vision-language model only when needed for localized perception tasks". Per the search snippet (UNVERIFIED), it uses "a binary or structured-output prompt ... parses it with a regex, turning free-form visual judgments into structured, countable results that can be aggregated programmatically".
- **Status**: partial
- **Caveats**: This is the design pattern most aligned with fixing counts: never let the judge LLM count from prose; count rows in a log.

### Finding 3.6: Socratic Models (original caption-then-reason composition)
- **Source**: https://arxiv.org/abs/2204.00598
- **Evidence type**: capability
- **Solution**: Compose pretrained models via language, including "answering free-form questions about egocentric video".
- **Status**: partial (the world-state-log detail was not verified from the full text)

## 4. Native-video APIs and commercial tooling

### Finding 4.1: Gemini "agentic" video processing mode (launched 2026-09-01)
- **Source**: https://ai.google.dev/gemini-api/docs/video-understanding ; https://blog.google/innovation-and-ai/models-and-research/gemini-models/introducing-agentic-video-in-gemini/
- **Evidence type**: capability (official)
- **Solution**: `"processing": "agentic"` lets "The model dynamically navigate the video timeline, loading only the content it needs". It can raise the frame rate around moments and consult the transcript. It is supported on Gemini 3.8 Flash, 3.7 Flash, 3.6 Flash, and 3.5 Flash Lite.
- **Result**: "Up to 88% more token-efficient and ~7% higher quality on long-form content". The blog says the gains were measured on "LongVideoBench". The docs recommend Static for "Latency-sensitive queries on short clips (under 5 minutes), or cases where frame-level precision across the entire clip is needed", and note agentic "may slightly increase Time to First Token (TTFT) on short clips (<5 minutes)" (via fetch summarizer).
- **Status**: confirmed (official docs)
- **Caveats**: Google's own guidance says 45 s clips want static mode with a raised `fps` and `media_resolution: high` for killfeed text. Agentic mode is aimed at long video.

### Finding 4.2: Commercial auto-clippers mostly use game-event hooks, not vision
- **Source**: https://support.medal.tv/support/solutions/articles/48001167701 ; https://medal.tv/compare/medal-vs-outplayed ; https://www.nvidia.com/en-us/geforce/news/shadowplay-highlights-tutorial ; https://developer.nvidia.com/blog/implementing-nvidia-highlights-plugin-unreal-engine-4
- **Evidence type**: capability
- **Result**: Medal: "most of the Auto Clipping games on Medal use the game's Replay system as a base". Outplayed hooks Overwolf game events (Medal compare page, via search summary). NVIDIA Highlights needs developer-integrated triggers (`NVGSDK_Create()`, `NVGSDK_ConfigureAsync()`).
- **Status**: partial (vendors do not publish internals; Allstar was not researched, and its signal is insufficient)
- **Caveats**: Event hooks give exact counts and timing, which is why the commercial tools don't have this project's counting problem. The project gets clips after the fact, so the equivalent is reading the HUD (Mechanism 5). Eklipse and DOR claim "kill detection and audio hype signals" (marketing, UNVERIFIED).

## 5. Game-specific highlight / kill detection

### Finding 5.1: montage_maker: Tesseract killfeed OCR for Battlefield 6 at 4 fps, one kill per distinct victim
- **Source**: https://github.com/rlmsinclair/montage_maker (`core/detect_killfeed.py`, `core/games/bf6/profile.json`, `core/eval.py`)
- **Evidence type**: implementation (read directly via `gh api`)
- **Solution**: Crop the BF6 killfeed ROI `[0.7083, 0.0074, 0.2917, 0.2315]` (x, y, w, h fractions; top-right), sample at `"fps": 4`, upscale 2×, and OCR with two binarizations (fixed threshold 110 plus adaptive). A row counts as a kill when the player's gamertag fuzzy-matches (`name_sim` 0.55) left of the weapon-icon column (`icon_frac` 0.5357). The code "emit[s] one kill per distinct victim — so multikills are counted and deaths ... are ignored", with dedup `dedup_s: 6.0` and `claim_s: 2.5`. An eval harness checks recall against hand-labelled kill timestamps (±3 s).
- **Result**: No accuracy figures are published. It has 0 stars and was created 2026-06-11. Tuning parameters were read directly from the code.
- **Status**: confirmed (code exists and targets BF6)
- **Caveats**: This is the most transferable single artifact. It gives an ROI, a sample rate, and dedup logic for the exact game. Computed: the ROI at 720p is ~373×167 px, about 60 Qwen3-VL tokens native or ~240 at 2× upscale, so a VLM could also be fed dense killfeed crops cheaply. It depends on the clip owner's gamertag. Its accuracy on this clan's clips is untested.

### Finding 5.2: auto-gaming-montage-maker: template matching or YOLOv8 per game
- **Source**: https://github.com/Noah-Grimaldi/auto-gaming-montage-maker (61 stars)
- **Evidence type**: implementation
- **Result**: "Fortnite, Apex Legends, COD games, Rainbow Six Siege, Destiny 2, PUBG, and Rocket League use template matching", and YOLOv8 models are used for CSGO, Valorant, Overwatch, and Minecraft. Each highlight is treated "as a 3.2 second clip" (via fetch summarizer).
- **Status**: confirmed (repo exists)
- **Caveats**: There is no Battlefield profile. Template matching on kill icons or medals is a second deterministic option alongside OCR.

### Finding 5.3: NiceShot AI and highlightly: YOLO/OpenCV HUD detection
- **Source**: https://github.com/karimm-ai/NiceShot_AI (BO6: YOLOv8n plus RapidOCR, "reduce false clips and improve temporal accuracy") ; https://github.com/CGodiksen/highlightly (Valorant/LoL: "using OpenCV to detect the kill feed and the round events in the VOD"; CS uses GOTV demo events)
- **Evidence type**: implementation
- **Status**: confirmed (repos exist; no accuracy numbers)
- **Caveats**: Both are small projects. Together they corroborate that HUD killfeed detection is the standard open-source approach.

### Finding 5.4: Hybrid audio + HUD + ML clippers (VP Clips, Auto-Clipper)
- **Source**: https://github.com/verticalhost/VPCLIPS ; https://github.com/bendawg2010/Auto-clipper
- **Evidence type**: implementation
- **Result**: VP Clips does "OCR of the game HUD for kills, headshots, multi-kills, deaths, vehicle destroys, wins (40+ game profiles)" plus "loud/hype moments from audio". Auto-Clipper's CV mode uses "muzzle flash, damage vignette, audio peaks, HUD zones ... kill-feed colors", and its Hybrid mode runs CV, YOLO, and Whisper voice triggers "firing in parallel" (via fetch summarizer).
- **Status**: partial (READMEs; internals not verified; no accuracy numbers; Battlefield support unconfirmed)
- **Caveats**: Audio peaks are a proposal generator for where to sample densely, not a counter. Gunfire is continuous in BF6.

### Finding 5.5: X-CLIP fine-tuned on FPS gameplay: kills are harder than deaths
- **Source**: https://arxiv.org/html/2505.07721v1
- **Evidence type**: benchmark
- **Result**: It uses "32 RGB frames of size 224 x 224" per one-second clip, reaching "94.3%" overall across CS:GO, PUBG, Valorant, Overwatch 2, and Fortnite. The authors note "detecting the death event...is much easier than detecting the kill event" (via fetch summarizer).
- **Status**: partial
- **Caveats**: 32 frames per *second* of footage were needed for event classification, a density far above 8 frames per 45 s. No code or Battlefield data.

## Summary

- **Consensus across game-specific tools:** Counts and timestamps of kills come from a deterministic HUD reader (killfeed OCR, template matching, or YOLO) sampled at ≥4 fps, or from game-event hooks. No open-source clipper found asks a general VLM to count kills. montage_maker already does this for BF6 with a published ROI, 4 fps sampling, and victim-name dedup (Finding 5.1).
- **Consensus across research:** Counting transient events is the weakest VLM skill: Moment-Video best 31% (Finding 1.3), PushupBench 42% on ~37 s clips (Finding 1.4), MotionBench near random (Finding 1.4). Denser sampling helps up to ~5 fps and then plateaus (Finding 1.3, one model). At 8 frames per 45 s (~0.18 fps) the current setup is far below any sourced density for momentary events.
- **Perception→judgment separation** (LLoVi, VideoAgent, VideoTree, MM-VID, HPP) is well established and has code. LLoVi's 1 s caption windows beating 8 s windows (Finding 3.1) supports dense perception. HPP's structured, countable perception outputs (Finding 3.5) fit the "judge must not count from prose" fix.
- **The codec-like narration has direct prior art (CodecCap, ProgressCaptioner) and a clear warning.** Zero-shot VLMs produce near-identical or hallucinated progression when captioning consecutive frames (Finding 2.2), and the published fix is fine-tuning plus a ≥2-frame sliding window. CodecCap's residual design improved temporal order by +12 pts but counting by only +1.2 pts (Finding 2.1).
  - Contradiction worth benching: it may fix the order failure (parachute→landing→RPG) and not the count failure.
  - Cost: it is also N sequential calls, whereas a single native-video call with timestamps is one prefill.
- **Native-video input is cheaper than it looks.** For Qwen3-VL, video mode merges frame pairs (~450 tokens/frame at 720p vs 900 as separate images) and injects `<t seconds>` text timestamps (Finding 1.1). Apollo found fps-based sampling beats uniform-N (Finding 1.5). Sending 8 unlabeled images throws away the model's trained time signal. Check that the local Qwen3.8 builds keep `temporal_patch_size: 2`.
- **Gemini fallback:** Google itself recommends static mode (not agentic) for short clips. Use a raised `fps` plus `media_resolution: high` for killfeed text (70 vs 280 tokens/frame on Gemini 3) (Findings 1.2, 4.1).
- **Most transferable, in order:**
  1. A killfeed OCR/crop pass at ~4 fps producing a timestamped kill log that is injected into the VLM prompt as ground truth for counts and order (adapt montage_maker's ROI and dedup).
  2. Switching the live call from 8 images to native video at 2 fps (or dense frames around killfeed/audio events) with timestamps.
  3. Requiring each claimed event in the verdict to cite a timestamp (the zero-shot Chain-of-Frames analogue).
  4. Codec-style sliding-window narration as a benched experiment for the order/identity failures, not as the primary counting fix.
- **Insufficient signal:**
  - No published measurement of scene-change or audio-peak frame selection feeding a VLM.
  - No accuracy numbers from any open-source killfeed-OCR project.
  - No sourced evidence on IFV-vs-tank or pickup-prompt confusion. Plausibly a resolution issue (Gemini's docs tie small detail to higher resolution), but UNVERIFIED.
  - Allstar's and Medal's internals are unpublished.
