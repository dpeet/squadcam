---
status: complete
created: 2026-11-22
updated: 2026-11-22
impact: high
effort: med
risk: med
depends_on: []
related:
  - docs/todo/detection-tuning.md
  - docs/todo/detection-redetect-ui.md
  - docs/todo/openai-asr-retest.md
---

# OpenAI Cloud Fallback After Gemini

OpenAI became the last cloud hop: when the DGX is unavailable and Gemini fails (or isn't configured), `gpt-6-luna` scores the clip, rewrites a reanalysis, or parses a trim note from the DGX's frames-plus-transcript request, and `whisper-1` transcribes the audio when the DGX's Parakeet ASR is down too. Shipped in `e5b9a8f` and deployed 2026-11-22.

## Why

- **Why it mattered**: on 2026-11-22 `gemini-3.8-flash` answered 503 "high demand" on all 4 free-key calls and on the paid key, and it was the chain's only model after 3.7-flash's deprecation (2026-10-31), so a DGX outage dropped every verdict, reanalysis and trim parse.
- **Why then**: the trim-intent work exposed the dead fallback, and the OpenAI key (`SQUADCAM_OPENAI_API_KEY_PAID`) was already in `.env`.

## Key decisions

- **OpenAI runs after any Gemini failure and when Gemini isn't configured** (Devon), because every Gemini failure kind means "the cloud didn't answer" and an OpenAI call costs ~1¢. The order is DGX → `wait_first` → Gemini free → Gemini paid → OpenAI; the DGX-side gates (`_DGX_UNAVAILABLE`, `wait_first`, `_DGX_RETRY_ONLY`) are unchanged.
- **Frames plus transcript, not video**: `gpt-6-luna` takes text and images only, so the hop reuses the DGX's system prompt, frame blocks and context tail with the roster rebuilt first-name-only, because the DGX context carries full real names and the D10 boundary is a first-name roster.
- **Chat Completions over stdlib `urllib`, no SDK**: `reasoning_effort: "low"` (Luna defaults to `medium`), `max_completion_tokens: 16000` (reasoning shares the budget), `json_object`, no `temperature`, because dgx_http and asr already use urllib and the SDK's auto-retries would fight the reconcile backoff.
- **OpenAI ASR only on the OpenAI hop, only when Parakeet's service failed, on `whisper-1`**, because Gemini hears audio natively, a DGX verdict keeps its behavior, and `gpt-transcribe` returned empty text on game audio while transcribing clean speech fine. `whisper-1` shuts down 2027-02-26 (`docs/todo/openai-asr-retest.md`).
- **No in-call retry**: an OpenAI failure degrades like a Gemini one and `_RETRY_BACKOFF` (+5 min, +1 h) retries the clip, because a busy cloud is transient and the worker is single-threaded; worst case adds ~4 min to a detection and ~1 min to the trim parse (~4 min total), accepted at homelab scale.

## Rejected ideas

| Idea | Why rejected |
|---|---|
| Add `gemini-4-hydrogen` to the Gemini chain | Its video path was untested; OpenAI covers the outage with the tested frames format (Devon dropped it) |
| OpenAI ASR whenever Parakeet fails, even with a DGX verdict | Sends audio to the cloud while the DGX scores locally; Devon scoped it to the DGX being fully down |
| `gpt-transcribe` for the ASR fallback | Empty text on game audio on every request variant tried: `.m4a`/`.wav`/`.mp3`, a `languages[]=en` hint, a context prompt, an 11 s speech-only window and a speech-band filter, while clean synthesized speech transcribed perfectly (clip 369) |
| OpenAI SDK | Its auto-retries fight the reconcile backoff; urllib matches dgx_http and asr |
| A health DM for the OpenAI hop | Gemini has none either; the smoke rerun on model changes is the homelab-scale check |

## What shipped

Phase and item numbers are kept because code comments cite them (`config.openai_intent_enabled` cites 3.2).

### Phase 1: OpenAI client, config, redaction

- 1.1 `config.Settings`: `openai_api_key_paid`, `openai_model` (`gpt-6-luna`), `openai_asr_model` (`whisper-1`), `openai_timeout_s` (120, per request), `openai_max_completion_tokens` (16000), `openai_configured`; mirrored in `.env.example`.
- 1.2–1.6 `openai_client.py` (no import of `detect`): `chat` returns the message content and checks a refusal before truncation before a missing body; `transcribe` takes the audio bytes. Error kinds: 429 `insufficient_quota`/`billing_hard_limit_reached` → `openai_quota`, any other 429 or 5xx → `openai_overloaded`, other 4xx → `openai_http_error` (both of the latter two at ERROR), plus `openai_timeout`, `openai_unreachable`, `openai_bad_body`, `openai_refused`, `openai_truncated`. Its own `_http_error_detail` reads the error body once, because `errors.describe` must not drain it before `detect._http_error_detail` parses router refusals.
- 1.7–1.8 `errors.py` redacts `sk-` keys and the configured key; `conftest.py` blanks `SQUADCAM_OPENAI_API_KEY_PAID`; 31 tests in `test_openai_client.py`.

### Phase 2: Detection and reanalysis hop, ASR fallback

- 2.1–2.3 `detect._cloud_fallback` (was `_gemini_fallback`) runs Gemini then OpenAI. OpenAI gets `dgx_prompt` (the bare prompt after `_retry_without_adapter`, hashed into `prompt_version`), the DGX's frame blocks, and `_user_text(first-name roster + _context_tail(...), transcript, note)`, so its user text differs from the DGX's only in the roster and the note appears once. Gemini's context string is unchanged.
- 2.4 `detection_json.fallback_chain` lists every cloud hop tried (`{provider, kind, detail?}`, success included); `fallback_error`/`fallback_error_detail` are the last hop's.
- 2.5 `_openai_asr_fallback` runs on the OpenAI hop when `asr_error` is a service failure (not `asr_exception`), skips audio-less and over-25 MB uploads, and records `asr_provider` / `asr_fallback_error`; never through `health.record_asr`.
- 2.6–2.8 Stage `analyzing_openai`, `openai:<kind>` failure copy, rescore skip `provider_<name>`, the health-DM text "Gemini, then OpenAI"; 24 tests in `test_cloud_fallback.py`. Accepted gaps: the stage reads "Analyzing with OpenAI…" while the OpenAI transcription runs, and a Gemini-success record now carries `fallback_chain` too.

### Phase 3: Trim intent parse hop, live gate

- 3.1 `edit_intent.parse_intent` falls through to OpenAI after a Gemini failure, a Gemini `bad_intent`, or with Gemini unconfigured, behind `openai_intent_enabled`.
- 3.2 Live gate (`test_live_openai_smoke`, 14 high-risk rows × 2 reps): 27/28, and the one miss, a wrong decline on "keep 0:05 to 0:15, the clutch is at 0:12", went 6/6 on repeat; no wrong cut in 34 calls. Devon enabled the hop on that result (`SQUADCAM_OPENAI_INTENT_ENABLED=true`), because a miss declines rather than cuts.
- 3.3 15 unit tests in `test_edit_intent_openai.py`.

### Phase 4: Live acceptance (clip 369, 2026-11-22)

- 4.1 Detection at the 80-frame cap (10.3 MB request): accepted with no `temperature` and effort low, `finish_reason: stop`, 90,493 prompt tokens (~1,100 per 720p frame), 650 completion, 13.4 s.
- 4.2 Reanalysis with a note: 90,526 prompt tokens, 568 completion, 12.3 s, a title that follows the note.
- 4.3 Transcription: `gpt-transcribe` empty on clips 369 and 362; `whisper-1` heard all 5 of 369's voice-over lines, `gpt-4o-transcribe` 2.
- 4.4 Cost: ~$0.0093 per detection or reanalysis call ($0.10/M in, $0.50/M out); a trim parse ~$0.0002.

### Phase 5: Docs and egress record

- 5.1 DECISIONS D10 amended for OpenAI as the second cloud vendor (Devon, 2026-11-22).
- 5.2 AGENTS.md: the OpenAI hop bullet with its queries, egress, failure-cause fields, health note, and the OpenAI smoke in the rerun rule.
- 5.3 `detection-tuning.md` excludes `provider='openai'` from calibration, `detection-redetect-ui.md` reads `fallback_chain`, and `clip-reanalyze-acceptance.md` step 19 covers Gemini then OpenAI.

## Limits

- The hop is unmonitored: no health DM, so a dead OpenAI hop shows only on the smoke rerun or the next outage.
- A full-outage verdict on OpenAI sees frames plus a `whisper-1` transcript, not native audio as Gemini does.
- The first production run of the hop will be the next DGX outage; everything above ran through tests and direct calls.
