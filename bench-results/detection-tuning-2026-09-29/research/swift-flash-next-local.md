## Local Investigation Brief: Swift Flash-Next servability

Investigated 2026-09-29, read-only (ssh dgx greps, HF API listings, and HTTP range reads of safetensors headers only). Nothing was launched, downloaded, or edited on the DGX.

**Answer:** yes, and probably without code. The Swift NVFP4 checkpoint should load with vision on the DGX's current stock sglang nightly (`--ple-offload-backend file`) via a `--model-path` swap. The premise that "the loaders need NVIDIA's single `model-fp8-mtp-ple.safetensors`" is **false for both engines**. What actually differs is the dtype: Swift's PLE table is **BF16** (102.4 GB, no global scale), where NVIDIA's is FP8. sglang accepts BF16 natively. The DGX's vLLM patch rejects it at a sentinel check. The transformer body is byte-identical in format to NVIDIA's, so decode should land at parity with the sglang base lane *if* Swift's BF16 MTP head loads under NEXTN. That MTP load is the one real unknown.

### Facts (each with file:line, command output, or URL)

**Prior work on the DGX**
- Nobody has benchmarked Swift Flash-Next, in text or vision. `docs/todo/swift-finetune-evaluation.md` scopes it as "**Deferred**: Swift Flash-Next … Needs a layout repack or the GGUF/GSQ-RCO path". The only Swift campaign so far is the 27B.
- No repack script exists. `grep -ril repack` finds only the prose notes (`docs/todo/swift-finetune-evaluation.md`, `docs/flash-next-recipe-results.md:37`, `docs/RESULTS.md`), and `git log --grep=repack` is empty.
- The single-file premise comes from `docs/flash-next-recipe-results.md:37`. That line says both the vLLM `preadv` patch and sglang's file backend "read" `model-fp8-mtp-ple.safetensors`. The code says otherwise (next two groups).

**What the PLE loaders actually require**
- **vLLM patch (`/opt/ai/the router's repo/engines/vllm-flash-next/patch/ple_mmap.py:65-92`) is layout-agnostic.** It reads `model.safetensors.index.json`, finds every file holding a `layers.N.ple.*ngram_embedding.shard_<i>.weight` tensor, and opens each shard at its own byte offset. BF16 is supported (`_DTYPE_BYTES`/`_TORCH_DTYPE` at :22-31). Its only structural requirements are that shards are contiguous 0..n-1 and equal-sized (:97-111).
- **The same vLLM patch blocks Swift on dtype, not layout.**
  - `ple_layer.py:177-185`: whenever `QWEN4EXP_PLE_MMAP=1`, it forces `Qwen4ExpPLEFp8EmbeddingMethod`.
  - That method's `process_weights_after_loading` (:153-157) raises `"FP8 PLE checkpoint is missing its global scale"` if `weight_scale` was never loaded.
  - Swift's index has no PLE `weight_scale` tensor (grep of the index for `ple.*scale` is empty). NVIDIA's has `model.language_model.layers.1.ple.ple_embedding.ngram_embedding.weight_scale`.
  - Result: expected to fail at load until a small patch defaults the scale to 1.0 for BF16 tables. The downstream multiply at :814-819 would then be a no-op.
- **sglang stock nightly (`lmsysorg/sglang:nightly-dev-cu13-20260928-81f27fb3`) accepts Swift's layout and dtype.** Read inside the running container, `/sgl-workspace/sglang/python/sglang/srt/models/`:
  - The generic loader streams every file, and `load_qwen4_exp_ple_shard` (`qwen4_exp.py:2012-2072`) copies each `shard_N` into the table by index.
  - PLE storage dtype is FP8 only if the config/quant says so (`_ple_table_is_fp8`, :85-98). Swift is plain ModelOpt `NVFP4` with `model.language_model.layers.1.ple*` excluded, so the table stays BF16.
  - The offload wrapper explicitly allows `(torch.bfloat16, torch.float8_e4m3fn)` (:825-829), and `weight_scale` defaults to `ones(1)` (:531-533).
  - The file backend (`qwen4_exp_ple_table.py:225-262`) mmaps a sparse `ple_table_<shape>_<dtype>_<bytes>.bin` of whatever dtype it is given.
  - Optional downcast: set `text_config.ple_embedding_dtype="float8_e4m3fn"`, and sglang downcasts BF16 to FP8 on load (warns "downcasting is lossy", :2055-2065). Not recommended, because there is no calibrated scale.

**The Swift NVFP4 checkpoint** (`https://huggingface.co/api/models/ukisai/Swift-1.5-Qwen3.8-Flash-Next-NVFP4?blobs=true`)
- Repo state: sha `3ff0520`, lastModified 2026-09-24T16:21Z, so no commit has changed the layout since the DGX note. 100 files, 186.47 GB. The API reports `gated: false`, even though the README front matter says `gated: true`.
- **PLE layout** (correcting "131 files"): 31 files named `embedding-model-000NN-of-00131.safetensors` (99.20 GB) plus `embedding-mixed.safetensors` (3.20 GB). Together they hold `layers.1.ple.ple_embedding.ngram_embedding.shard_0..127`, 128 shards. The range-read header of `embedding-model-00006` shows each shard is **BF16 [2500012, 160]**. Total PLE is about 102.4 GB (95.4 GiB), twice NVIDIA's FP8 table (~51 GB, 47.7 GiB).
- `QUANTIZATION_MANIFEST.json` says:
  - `recipe: NVFP4_EXPERTS_ONLY_CFG` with "bitwise PLE shard passthrough", so the PLE is left at source precision.
  - `runtime_validation: "passed: vLLM TP4/EP, H100 Marlin weight-only fallback"` and `blackwell_native_validation: "not_run"`.
  - `quantized_vision_tensors: 0`.
- **Transformer body: format matches NVIDIA's byte for byte.** Layer 10 in both checkpoints is experts U8 1.258 GB + F8_E4M3 scales 0.157 GB, and non-expert BF16 0.155 GB (Swift from an HF range read of `model-layer-00010`; NVIDIA from the local shard headers). Both have `num_experts 512`, `num_experts_per_tok 10`, and `moe_intermediate_size 640`.
- **`model-tail.safetensors` (8.67 GB, header range-read):** vision `model.visual.*` is 333 tensors in BF16 (0.90 GB), with `lm_head` and `embed_tokens` in BF16. **MTP is BF16** (5.21 GB) in the fused HF layout: `mtp.layers.0.mlp.experts.gate_up_proj [512,1280,2560]` / `down_proj [512,2560,640]`. NVIDIA's MTP is FP8, per-expert (`mtp.layers.0.mlp.experts.N.{gate,up,down}_proj.weight` + `weight_scale_inv`).
- **Vision metadata is present.** `tokenizer_config.json` carries `image_token`/`vision_*`/`video_token`; the Swift 27B lacked these. `preprocessor_config.json` is byte-identical to NVIDIA's after `jq -S`. Swift lacks NVIDIA's `processor_config.json`.
- Config diffs vs NVIDIA (`diff` of `config.json` without `quantization_config`):
  - Swift omits `text_config.norm_topk_prob`/`number_of_conv_states`, which sglang's `configs/qwen4_exp.py` and `models/qwen4_exp.py` never read.
  - `vision_config.model_type` is `qwen4_exp`, not `qwen4_exp_vision`. That matches sglang's own `Qwen4ExpVisionConfig.model_type` (`configs/qwen4_exp.py:8`), and sglang builds it from the dict (:150-151).
- Non-PLE weight: 75.33 GB (48 `model-layer-*`) + 8.67 GB tail = **84.0 GB**, or 78.8 GB without MTP. NVIDIA's non-PLE is about 79 GB, and sglang reported "weights 80.68 GB" for it (`docs/flash-next-recipe-results.md:21`).

**The other Swift quants** (HF API `?blobs=true`)
- W4A16-AWQ: 177.32 GB, sha `598afc9`. **Same BF16 sharded PLE** (`embedding-model-000NN-of-00131`, 3.2 GB each), plus `model_mtp.safetensors` at 5.21 GB. `runtime_validation: vLLM 0.29, four H100s, TP4 with EP`.
- W4A16-AutoRound: 177.30 GB, same layout family.
- GGUF (sha `0142554`): IQ1_S 70.1 GB, IQ3_XXS 88.0, IQ4_XS 97.7, Q4_K_M 119.6, Q8_0 188.3. It includes `mmproj-Swift-1.5-Qwen3.8-Flash-Next-BF16.gguf` (0.9 GB). No MTP GGUF is in the repo.
- GSQ-RCO-GGUF (sha `b22d729`): IQ3_XXS 75.97 GB, IQ2_XS 68.15, Q2_0 66.55, plus a BF16 mmproj (0.91 GB).
  - The tensor allocation for IQ2_XS has `per_layer_token_embd.weight=IQ4_NL` (~29 GB).
  - Its README quotes KLD vs Swift BF16 of 0.24 (IQ3_XXS) and 0.34 (IQ2_XS), and says the "evaluation … does not measure vision-task accuracy".

**DGX state** (`ssh dgx`)
- Disk: `/opt/ai`, the model dirs, `/opt/ai/cache`, and the HF cache all sit on `/dev/nvme0n1p3`, 3.6 T with **2.7 T free**. Existing checkpoints: NVIDIA Flash-Next 124G, muse GGUF 22G, and Swift 27B in `/opt/ai/cache/huggingface/hub`.
- Memory (`free -g`): 121 GiB total, 106 used, 14 available. Resident now are sglang `qwen38-flash-next-nvfp4-mtp` (nightly 20260928) and `parakeet-asr`.
- sglang production flags (`serve/compose.flash-next.yaml:107,122-145`): mem-fraction 0.85, context 131072, `max-running-requests=4`, NEXTN 3/1/4 with token map, `--ple-offload-embedding --ple-offload-backend=file --ple-offload-dir=/ple`, and `SGLANG_QWEN4_PLE_FILE_RSS_BUDGET_GB=4.0`. It serves images (`has_image_understanding: true`, `docs/flash-next-recipe-results.md:21`).
- Base speeds for comparison (`docs/RESULTS.md:22-23`):
  - vLLM NVFP4 + MTP3: 30.1 short / 32.6 balanced / ~91 at 4 streams.
  - sglang NVFP4 + NEXTN3: 28.3 / 26.4 / ~71, prefill 2,263–2,455 tok/s.
  - NVIDIA boot on sglang: 770 s to healthy, 603 s of it weight load (`recipe-results:21`).
- vLLM Flash-Next launcher (`engines/vllm-flash-next/launch-vllm-flash-next.sh:30,54-76`): points at the NVIDIA dir, bind-mounts `ple_layer.py`/`ple_mmap.py`/`model_state.py`, the reduced-vocab `mtp_draft_vocab.py`, and a patched `modelopt.py` that adds `FP8_PB_WO` for NVIDIA's MTP MoE (`recipe-results:24`).
- llama.cpp on the DGX:
  - The only general llama-server image is `llama-muse:b11223` (`serve/Dockerfile.muse`: upstream tag b11223, `CMAKE_CUDA_ARCHITECTURES=121`, builds `llama-server` + `llama-mtmd-cli`). The model server has no Flash-Next GGUF profile.
  - The violet2 Flash-Next rows (`serve/rg/violet/matrix-violet2.tsv` V2-06..06i) ran the **Unsloth fork** `b11160-mix-a6922cc` (`docs/RESULTS.md:86`) with `-ot per_layer_token_embd=CPU`, an external `mtp-…-Q8_0.gguf`, and `--spec-type draft-mtp`.
  - Upstream llama.cpp has qwen4exp support (#27941 merged) but **no MTP** (#28243 is an open draft, `docs/todo/qwen38-serving-watch-dgx-spark.md:63`). The sm_120/121 mmproj crash #25717 was last recorded open on 2026-08-15 (`docs/todo/qwen38-vision-engine-revisit.md:27`); its current state is unverified.

### Candidate paths

Throughout, "base" means NVIDIA's `Qwen3.8-Flash-Next-NVFP4` on the same engine.

**P1: Swift NVFP4 on stock sglang nightly, file PLE backend (BF16 table)**
- **Checkpoint:** `ukisai/Swift-1.5-Qwen3.8-Flash-Next-NVFP4` @ `3ff0520`.
- **Engine:** the image already present (`nightly-dev-cu13-20260928-81f27fb3`), on a campaign port. The pattern follows `serve/launch-flashnext-sg-nightly.sh` and `launch-swift27b-campaign.sh`.
- **Work:** no code, only a launcher clone.
  - `--model-path` → Swift; a distinct `--served-model-name`.
  - A **separate** `--ple-offload-dir`, cleared before boot.
  - Keep `--ple-offload-embedding --ple-offload-backend=file`, mf 0.85, ctx 131072.
  - Drop `--speculative-token-map` for the first boot, since that map was built on base traffic. Re-add it later as a lever.
  - Optionally place NVIDIA's `processor_config.json` beside the weights via a local dir of symlinks, if the multimodal processor fails to build without it.
- **Fits in memory?** Probably yes. On-GPU weights are ~84.0 GB with the BF16 MTP (vs 80.68 GB for base), so the KV pool shrinks by roughly 3 GB from base's 211,968 tokens. The 95.4 GiB BF16 table lives in a sparse NVMe file under the 4 GiB RSS trim, just as base's 47.7 GiB table does.
- **Download/boot:** 186.5 GB download; DGX link speed unrecorded, so 31 min at 100 MB/s or 62 min at 50 MB/s. Boot extrapolates to ~15–25 min: it reads 186 GB and writes a 95 GiB table, vs base's 132 GB read and 47.7 GiB written in 770 s.
- **Expected speed:** **text decode at parity with the sglang base lane** (~26–28 tok/s single-stream, ~71 at 4 streams) *if* NEXTN loads Swift's MTP. That follows from the identical body format (the same argument held empirically for Swift 27B: 43.04 vs 43.27 tok/s KV-matched). If MTP must be disabled, expect a clear drop; there is no measured no-spec number on this box. Prefill should be ~2.3k tok/s. PLE gathers read 320 B/row instead of 160, which should be negligible per token.
- **Risk: medium.**
  1. MTP: Swift's MTP is BF16 in the fused `experts.gate_up_proj` layout, under an NVFP4 config that lists `mtp.*` in `exclude_modules`. sglang has a fused-expert mapping (`qwen4_exp.py:1954-1956,2162`), but whether `qwen4_exp_mtp.py` takes that path for an excluded, unquantized MoE is unread and untested. Fallback: boot without `--speculative-*`.
  2. The ModelOpt `NVFP4` (non-MIXED) config on Qwen4Exp in sglang has only been exercised with NVIDIA's MIXED_PRECISION checkpoint here.
  3. Boot writes ~95 GiB to NVMe.

**P2: Swift NVFP4 on the DGX vLLM lane (`vllm-flash-next:8a728663-baked-v1`), mmap PLE**
- **Checkpoint:** same as P1.
- **Work:** patch plus a boot or two of debugging.
  - (a) `ple_layer.py`: tolerate a missing global scale when the mmapped table is BF16 (set `weight_scale=1.0` instead of raising at :156-157). This is a few lines.
  - (b) Probably also the MTP side. `mtp_draft_vocab.py` and the `modelopt.py` overlay were written against NVIDIA's FP8 per-expert MTP ("the patches key on its tensor layout", `recipe-results:32`), and Swift's is a BF16 fused tensor under a different quant algo. Fallback: no MTP.
  - (c) A launcher run with `MODEL_HOST` pointed at the Swift snapshot.
- **Fits in memory?** Same weights as P1, at gmu 0.76. The PLE stays in page cache (2× bytes per row vs base).
- **Download/boot:** same download as P1; boot unmeasured.
- **Expected speed:** parity with the vLLM base lane (30.1 / 32.6 / ~91) if MTP3 works; notably slower if not.
- **Risk: medium-high.** Patched pinned wheel, untested BF16 MTP. Swift's own validation ran vLLM 0.29 at TP4/EP on H100 with MTP disabled per the README ("MTP disabled"), not this wheel on GB10.

**P3: Swift GGUF on llama.cpp with the mmproj (`llama-muse:b11223` upstream build, or a new Unsloth-fork build)**
- **Checkpoint:** GSQ-RCO IQ3_XXS (76 GB) or standard Q4_K_M (119.6 GB), plus `mmproj-…-BF16.gguf`.
- **Work:** a new llama-server invocation with `-ot per_layer_token_embd=CPU --mmproj …`.
  - The upstream b11223 build has **no MTP**. Getting MTP means building the Unsloth fork and using a base MTP GGUF, which is not on the DGX and was trained on base weights.
  - Vision on sm_121 carries the open-or-unknown mmproj crash risk (#25717).
- **Fits in memory?**
  - IQ3_XXS: yes, ~47 GB device + ~29 GB mmapped PLE.
  - Q4_K_M: ~90 GB device + ~29 GB PLE, which is tight.
- **Download:** 76–120 GB.
- **Expected speed:** unmeasured on GB10. Without MTP it is likely below the NVFP4 lanes; there is no DGX llama.cpp Flash-Next row to anchor it.
- **Risk: high for this purpose.** The quant differs from the base lanes (KLD 0.24 at IQ3_XXS), so a Swift-vs-base comparison is confounded. Vision accuracy is unmeasured by ukisai. No MTP on the available build.

**P4: Swift W4A16-AWQ / AutoRound on vLLM**
- **Checkpoint:** 177 GB, with the same BF16 sharded PLE, so it has P2's scale problem.
- **Engine and speed:** W4A16 needs Marlin on sm_121, which is slower than native NVFP4 on GB10. Stock vLLM's native (non-mmap) PLE path OOMs on unified memory (`recipe-results:24`).
- **Verdict:** worse than P1/P2 on every axis; listed only for completeness.

### Blockers
- There is no layout blocker. Both loaders take multi-file PLE shards (`ple_mmap.py:65-92`; sglang's generic loader + `qwen4_exp.py:2012-2072`).
- **vLLM lane blocker (P2):** `ple_layer.py:153-157,177-185` raises on a BF16 PLE with no global scale. This needs a local patch.
- **Unknown on both NVFP4 paths:** whether Swift's BF16 fused-expert MTP head loads as a NEXTN/MTP drafter. Without it, decode loses its spec-decode multiplier.
- **Operational:** production Flash-Next must be evicted, because two ~80 GB checkpoints cannot co-reside (MemAvailable is 14 GiB now). The owner has allowed this. `llm-router` auto-vision/auto-text will 503 during the window.
- Download bandwidth to the DGX is unrecorded, so the download time is the largest uncertainty in the time estimate.

### Summary
**Most feasible path today: P1.** Serve Swift NVFP4 on the stock sglang nightly already on the DGX, with `--ple-offload-backend file`, vision on, and a campaign port. No code; only a launcher clone and a fresh PLE dir. Try NEXTN 3/1/4 first and fall back to no-spec if the MTP head fails to load. Expect text and image decode at parity with the sglang base lane (~26–28 tok/s single-stream, ~71 at 4 streams) if MTP loads.

**Rough time:** download 0.5–1 h (bandwidth-dependent), evict plus boot ~20–30 min, one possible no-MTP reboot +20 min, smoke/vision check 10 min. That totals **~1.5–2.5 h wall**, most of it unattended download. Production is down for ~1 h of that, plus the bench itself.

**UNVERIFIED:**
- Whether sglang's `qwen4_exp_mtp.py` loads the BF16 fused MTP under ModelOpt NVFP4 with `mtp.*` excluded.
- Whether ModelOpt plain `NVFP4` (non-MIXED) boots Qwen4Exp on this nightly.
- Whether the multimodal processor builds without `processor_config.json`.
- Actual boot time with the 95 GiB BF16 table write.
- The DGX's HF download speed.
- The no-MTP decode rate.
- Swift vision quality: ukisai reports only ERQA at BF16, and no NVFP4 or Blackwell validation was run.
- The current state of llama.cpp #25717.
