---
status: backlog
created: 2026-11-22
updated: 2026-11-22
impact: med
effort: low
risk: low
depends_on: []
related:
  - docs/complete/openai-cloud-fallback-2026-11.md
---

# Re-test the OpenAI ASR Model Before whisper-1 Shuts Down

The OpenAI ASR fallback (`SQUADCAM_OPENAI_ASR_MODEL`) uses `whisper-1`, which OpenAI shuts down on 2027-02-26; before then, pick its replacement.

## Why

- **Why it matters**: after the shutdown the ASR fallback fails, so a full DGX outage scores clips from frames alone.
- **Why now**: tracked, not started; it is due before 2027-02-26.

## Plan

- [ ] 1.1 Re-run `gpt-transcribe` on clip 369's audio track (`asr._upload_body` on its rendition through `openai_client.transcribe`); on 2026-11-22 it returned empty text on game audio while transcribing clean speech, with every request variant tried.
- [ ] 1.2 If it now hears the voice-over lines Parakeet hears, set `openai_asr_model` (config.py) to it; otherwise compare whatever OpenAI lists as current, or drop the ASR fallback.
