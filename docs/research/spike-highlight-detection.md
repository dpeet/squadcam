# Spike — Highlight Detection (R5/D6)

_Steered `/understand` spike, 2026-08-21. Status: ratified as [D10](../manifest/DECISIONS.md). Grounded on the real BF6 samples in [../reference/video_reference/Battlefield 6/](../reference/video_reference/Battlefield%206/) + live probes against the DGX._

## Verdict

**Automatic, precision-first highlight flagging is feasible now for Battlefield 6, and the design is far simpler than first assumed: one vision-LLM call per clip.** Show `qwen3.8-27b-vl` (already running on the DGX) a handful of frames sampled across the clip, plus the clip owner's identity and any voice transcript, and ask "is this a cool, shareable moment?" On all four real clips tested it matched clan taste — accepting two genuine highlights and a clutch-survival, rating a died-at-the-end kill sequence as borderline — while reading the scoreboard, kill feed, and banners itself. Precision lives in the **prompt + a tunable confidence threshold**, calibrated against a growing corpus of the clan's own clips.

## What changed from the initial framing

The first design was a cheap CPU gate (audio + kill-feed OCR agreement) in front of an occasional VLM, to avoid "a VLM on every clip won't scale." **That premise was wrong for this context** and was retired:

- **Latency is a non-constraint.** Today clips post next-day if at all; even minutes is a categorical win. The clip is captured mid-match, so there's natural slack before anyone can watch it anyway.
- **Compute is off the gaming PC.** Inference runs on the DGX (`gpu-box`), so it costs the gaming loop / FPS nothing — there is no utilization pressure to optimize away.
- **The VLM subsumes OCR.** In testing it read the scoreboard (`005–003`), the kill feed, and banners ("WE HAVE TAKEN THE LEAD", "SURVIVAL") directly — so a separate OCR stage isn't needed for v1 either.

Retiring premature optimization follows the homelab rule (solve today's problem; optimize after measuring a bottleneck). The cheap gate and dedicated OCR move to **reserve** (below).

Also corrected: **"good" ≠ kills.** The first prompt over-indexed on kills (biased by the name "kill feed"). The clan's real target is *cool shareable moments* — multi-kills, clutch/high-intensity survival, down-to-the-wire wins, cinematic "Battlefield moments" (a jet clipping a chasing heli), funny/surprising bits. The broadened prompt is what flipped clip 2 (survive-while-targeted-until-we-won) from a wrong reject to a correct accept.

## Recommended architecture (v1)

Slots into the existing Detect stage (D4), no coupling changes:

```
ingest → process (SDR/H.264) → ONE VLM call → {auto_post, confidence, category, reason, caption, tags} → export
```

- **Model:** `qwen3.8-27b-vl` on the DGX, served by **the model server** (OpenAI-compatible `/v1/chat/completions`, loads on demand). `reasoning_effort: low` by default — it fixed an empty-output failure (the reasoning model burned its whole token budget "thinking" on the ambiguous case) **and** cut latency from 60–135s to ~35s/clip. Keep a high-reasoning escalation only if a flagged-ambiguous case ever needs it.
- **Frames:** sample **across the whole clip** (not just the last 10s — the moment isn't always at the end; e.g. the close-win ticket count showed at ~13s). ~6–8 frames worked.
- **Input:** frames + **identities** (below) + **transcript** (below). Output strict JSON with a `category`, a `reason`, a ready-to-post `caption`, and `confidence`.
- **Decode HDR first:** run on the Process-stage SDR output; raw captures are 10-bit AV1/PQ and must be tonemapped (hable) before the VLM. Note the Process output is 720p — fine for VLM scene understanding (OCR-of-tiny-text would want ≥1080p, but the VLM doesn't need it here).

### Identities into the prompt _(tracked requirement)_

- **Feed the clip owner's gamertag + real name**, and mark it as *their* clip. This is what separated "WolfRunner's play" from a teammate's kills in testing — without it the detector credits the wrong person. Free from ingest attribution (D5).
- **Feed the roster** (gamertag → person map) so teammates are recognized and their kills aren't miscredited to the owner.
- **Template the prompt per file:** the source folder tells us `wolfrunner = Devon` and that it's Devon's clip — fill those variables in before the call. The prompt/threshold should be trivially editable; tuning it is the ongoing product work.

### Transcription as context

- Add local ASR (**Parakeet** on the DGX, plenty of VRAM; Whisper large-v3 as fallback — Parakeet has been live on the DGX since 2026-08-24, see `asr.py`). Feed the transcript into the VLM prompt as *context* ("players said: …"), **never as a standalone trigger** — often it's unrelated banter.
- **Probed and confirmed:** voice chat is mixed into the single 48 kHz stereo game-audio track (no separate mic track needed). Of the tested clips, the two positives had **no speech**, and clip 2 had two lines — `"I'm in a fucking trash can."` (banter) and `"Dude, it is not even close."` at t≈14–18s (a genuinely relevant cue about the tense finish). So it's a *bonus signal when present*, exactly as expected.

## Rollout — a confidence ladder, not a switch

The precision guard is a human-in-the-loop that also builds the labeled corpus:

1. **Shadow mode.** Score every clip, post nothing; surface the verdict/caption in the library UI. Calibrate the threshold against clip history (posted clips = positives; ignored bumped-button clips = negatives).
2. **DM-first _(now the first live mode, promoted from D2's deferred idea)_.** DM the clip + draft caption to the **owner**, who clicks a "post to channel" button. **The click is the label** — this is how the corpus and threshold get tuned on real taste, at zero risk of channel spam.
3. **Auto-post to the channel** once DM-mode precision holds. This is the original D2 end state; DM-first is the safe on-ramp to it.

## Per-game feasibility

| Game | Verdict | Primary signal (VLM reads it) |
|------|---------|-------------------------------|
| **Battlefield 6** | Tractable now (beachhead) | kill feed, event ticker, scoreboard/tickets, banners |
| **Halo: Campaign Evolved** | Next — audio-led | announcer medals ("Double Kill"/"Killtacular") via transcript; combat intensity |
| **Sea of Thieves** | Later — semi-structured | VLM scene tags (ship battle/kraken/PvP sink) + cross-clip corroboration |
| **Ghost of Tsushima: DC** | Manual-only | subjective/aesthetic; no honest precision bar exists — leave to the manual button |

## Validation evidence (grounded, small N = 4)

All on real clips, corrected broad prompt, owner=`WolfRunner`, `reasoning_effort: low`:

| Clip | Ground truth | VLM verdict | Read the right thing? |
|------|--------------|-------------|-----------------------|
| Close win (`…02.26…-15mb`) | highlight | ✅ accept 0.85 · clutch_hold_victory | neck-and-neck `005–003` + "TAKEN THE LEAD" + victory |
| Battlefield moment (`…07.21…-trim`) | highlight | ✅ accept 0.90 · cinematic_vehicle_destruction | turret → heli → damage → explosion |
| Survive-till-win (`…21.22.04…`) | good (clan) | ✅ accept 0.72 · clutch survival | countdown, squad downed, SURVIVAL badge, gauntlet gold |
| Kills-then-died (`…21.17.03…`) | borderline | ✅ accept 0.72 · multi-kill/long-range headshot | 108 m headshot + kills, ends downed |

Clean highlights land at **0.85–0.90**; good-but-caveated at **0.72** — a threshold in that gap separates them. Empirical probes also confirmed: RapidOCR reads the kill feed on CPU (~1–2 s/frame, names 0.91–1.00, roster-fuzzy-matchable); audio RMS marks combat cleanly (~20 dB over median). VLM caveat: mild caption embellishment (e.g. "cleaned up the whole squad" for a 2-kill sequence) and occasional garbled names — grounding with OCR'd facts is a later refinement, not needed for the accept/reject call.

## Reserve — build only if a real problem shows

Researched and viable, but **not v1** (would be premature):
- **Cheap CPU gate** (audio-intensity + owner-attributed kill-feed OCR agreement) — add if DGX throughput ever bottlenecks (large backlog / more users / more games).
- **Dedicated OCR** (RapidOCR + rapidfuzz roster match) — add if we need cheap exact kill counts the VLM shouldn't be trusted to tally.
- **Audio-event model** (PANNs CNN14: gunshot/explosion classes) and **cross-clip corroboration** (two users clipping the same UTC window — the co-op-feed key, R8) as confidence boosters.

## Tuning & eval

Prompt and threshold are tuned on a growing corpus; the DM-first clicks are the labels. **Do not build a bespoke tuning harness yet** — evaluate adopting the existing eval bench at `../llm-bench/vision_test` once the pipeline works end-to-end. Get it working before bikeshedding the harness.

## Open items / risks

- **Small N (4 clips).** Trust comes from the corpus; the threshold is a conservative hand-set value until data accrues.
- **Untested genres:** Halo announcer-audio, SoT scenes, GoT — BF6 first, then extend.
- **Xbox-capture audio:** confirm voice is also in the mix for Sam's Xbox Game Bar captures (only NVIDIA-app BF6 clips probed).
- **Parakeet setup** on the DGX is pending (handoff prompt written).
- **VLM embellishment / hallucinated detail** in captions — spot-check; ground with OCR facts later if it matters.

## Hardware facts (appendix, sourced)

DGX Spark GB10: 128 GB unified LPDDR5X, **~273 GB/s bandwidth** (the real limit; a quarter of a 4090's) [NVIDIA/LMSYS/StorageReview]. Throughput is memory-bandwidth-bound, so single-stream is modest (Llama-8B FP8 ~20 tok/s; a 30B MoE ~89 tok/s) but capacity fits anything we'd run. For occasional clip judging this is comfortable. Live check: the box runs the model server with `qwen3.8-27b`, `qwen3.8-27b-vl`, `qwen3.6-35b-a3b` (MoE), `gemma-4-26b/31b`, `muse-glimmer-30b`.

## Follow-up spike: audio-peak frame selection (2026-08-29)

- Audio RMS peaks (0.5 s windows, `astats`) landed on the real highlight in 4 of 4 BF6 clips; scene-change scores (`scdet`) fired on camera swings and HUD flashes, so they were dropped.
- Uniform sampling misses late payoffs because captures are triggered after the moment: the last of 8 uniform frames sits near 7/8 of the clip, before the climax (a 43 s multi-kill was missed entirely).
- Peaks need a minimum gap and an end guard, or the loudest window is the final fade. Built as `detect.audio_peak_times` feeding the dense second pass (the rescore pass, off by default since D14); pass 1 samples at 1 fps.
- Validated only on loud BF6 kill-confirms; quiet highlights and music over gameplay are untested.

## Follow-up spike: Gemini agentic video vs the local detector (2026-09-01)

- Gemini fixed qwen's false negative on clip 136 (qwen 0.20, every Gemini config 0.58-0.82), but `media_processing="AGENTIC"` is not worth it for 20-45 s clips: Google's token savings are for 10-minute-plus video. The real axis is cloud versus local (the D10 Gemini-fallback amendment).
- API facts (google-genai 2.21.0): agentic is a per-Part flag, not a model; do not set `response_mime_type="application/json"` with it (the tool loop returns empty text); read `finish_reason` and every part, because `resp.text` drops non-text parts.
- Free tier is about 20 requests per day per model, counted per attempt including 503 retries, plus a per-minute throttle; each model has its own bucket.
- Caveat: clip 136's qwen verdict predates the current prompt, so "qwen missed it" is partly a stale-prompt artifact.
