## Grounded Web Brief
(route: agy — Gemini 3.8 Flash, job 20260929-155505-56914d65; links are model-written, so each load-bearing one was re-fetched via WebFetch/HF API. WebFetch uses a small summarizer, so treat file lists as approximate.)

### Finding 1: llama.cpp supports the architecture (qwen4exp) including vision
- **Source**: https://github.com/ggml-org/llama.cpp/pull/27742
- **Claim**: PR adds Qwen3.8-Flash-Next (`qwen4_exp`), merged 2026-08-27 by ngxson. Vision uses the stock Qwen3-VL ViT through the existing clip path (mmproj), with a fix hashing the image placeholder for multimodal batches. The PLE is a 97.7 GiB n-gram hash table with host-side row indexing.
- **Status**: cited

### Finding 2: UkisAI GGUF repo has IQ4_XS plus a separate BF16 mmproj
- **Source**: https://huggingface.co/api/models/ukisai/Swift-1.5-Qwen3.8-Flash-Next-GGUF
- **Claim**: `IQ4_XS/…-IQ4_XS-0000{1,2,3}-of-00003.gguf` (3 shards, in a subdirectory) and root `mmproj-Swift-1.5-Qwen3.8-Flash-Next-BF16.gguf`. Tags include image-text-to-text and llama.cpp. 262,144 context, arch Qwen4exp.
- **Status**: cited for the file layout. The "IQ4_XS = 97.7 GB, recommended for 128 GB" and "mmproj = 908 MB" figures were not confirmed by the fetch (no sizes returned); the 97.7 figure may be conflated with the PLE size in PR #27742.

### Finding 3: GSQ-RCO GGUF is the smaller option, with its own mmproj
- **Source**: https://huggingface.co/api/models/ukisai/Swift-1.5-Qwen3.8-Flash-Next-GSQ-RCO-GGUF
- **Claim**: `Swift-Qwen3.8-Flash-Next-GSQ-RCO-IQ3_XXS-0000{1,2}-of-00002.gguf`, `mmproj-Swift-Qwen3.8-Flash-Next-BF16.gguf`, plus IQ2_XS and Q2_0 variants. Gemini's flags (not verified against the README): `llama-server -m <IQ3_XXS-00001> --mmproj <mmproj> --jinja -fa on -ngl 99 -c 262144`. The 75.97 GB size is not verified.
- **Status**: cited for files. Flags and sizes are UNCITED.

### Finding 4: UkisAI NVFP4 is NOT confirmed as a single-Spark option
- **Source**: https://huggingface.co/api/models/ukisai/Swift-1.5-Qwen3.8-Flash-Next-NVFP4
- **Claim**: The repo has `embedding-*` PLE shards, 48 `model-layer-*` files plus `model-tail`, and `hf_quant_config.json`. The API summary gave a total of about 119.6 GB (59.2 GB BF16, 60.4 GB U8). This CONFLICTS with Gemini's 173.65 GB / 186.4 GB, 96 files and "PLE in BF16 = 95.37 GB". The fetch summary was truncated (it listed only embedding shards 6-36 of 131), so the size is unresolved.
- **Status**: repo existence cited. Gemini's "does not fit / BF16 PLE" claim is UNCITED and disputed. Re-check with `curl https://huggingface.co/api/models/ukisai/Swift-1.5-Qwen3.8-Flash-Next-NVFP4?blobs=true` and sum the sizes.

### Finding 5: 63.4% and 1.8x claims
- **Source**: https://ukisai.com/swift-1-5-flash-next
- **Claim**: 63.4% is the median thinking-token reduction on GPQA-Diamond at xhigh reasoning effort, with accuracy loss under 1%. 1.8x is the demo game-build (8m52s vs 4m56s, about 1.79x). Hardware is TP=8 on a multi-GPU node with the BF16 checkpoint (about 360 GB). The page says nothing about DGX Spark or single-GPU serving.
- **Status**: cited. Gemini's specific 17,683 / 7,823 token figures are UNCITED.

### Finding 6: NVIDIA/SGLang/vLLM single-Spark recipes (base model, not the finetune)
- **Source**: https://docs.sglang.io/cookbook/autoregressive/Qwen/Qwen3.8-Flash-Next, https://huggingface.co/nvidia/Qwen3.8-Flash-Next-NVFP4, https://raw.githubusercontent.com/MiaAI-Lab/Qwen3.8-Flash-Next-Single-DGX-Spark/main/README.md
- **Claim**: Gemini says the base NVFP4 (FP8 PLE, 47.7 GiB) is served on one Spark via SGLang `--ple-offload-embedding --ple-offload-backend file --ple-offload-dir`, or via MiaAI-Lab's packed vLLM checkpoint. It also says the finetune cannot reuse these because its PLE is BF16.
- **Status**: UNCITED (not fetched; not needed to answer the focal question, but the "cannot reuse" conclusion depends on the disputed Finding 4).

### Finding 7: mmproj caveats on hybrid recurrent models
- **Source**: none given (only "community issue reports")
- **Claim**: positional warnings in `llama_memory_recurrent` when alternating text and image turns. Auto-fit memory estimation may OOM unless `--no-mmproj-offload` or margin flags are used.
- **Status**: UNCITED

### Summary
- **Verified answer**: yes, plausibly today. Use UkisAI's GGUF (IQ4_XS, or the smaller GSQ-RCO IQ3_XXS) with the separate BF16 `mmproj`, on llama.cpp `llama-server`. llama.cpp master has qwen4exp plus the Qwen3-VL clip path since PR #27742 (merged 2026-08-27), so the build must be newer than that.
- **Not verified**: that IQ4_XS fits in 128 GB alongside KV cache and mmproj (the 97.7 GB figure is unconfirmed), and the exact flags. The GSQ-RCO README flags are a Gemini quote.
- **Open conflict**: the NVFP4 total size (about 119.6 GB from the HF API summary vs 186 GB per Gemini) decides whether an SGLang/vLLM route is viable. Do not rely on Gemini's "cannot fit" claim until the blob sizes are summed.
- **Marketing claims** (63.4% / 1.8x): confirmed as GPQA-Diamond xhigh median-token reduction and a single demo run on a TP=8 cluster. They are not Spark measurements.
