---
status: complete
created: 2026-08-23
updated: 2026-08-24
impact: high
effort: high
risk: med
depends_on: []
related:
  - docs/todo/manifest-execution/README.md
  - docs/todo/detection-tuning.md
  - docs/research/spike-highlight-detection.md
  - docs/manifest/DECISIONS.md
---

# Detection (P3 / R5 / D10) — VLM highlight scoring

Shipped 2026-08-23 (code) and enabled in prod 2026-08-24. Every ready clip is VLM-scored on the DGX and ASR-transcribed; the owner is DMed the verdict plus a Post button. Auto-post stays off.

## Why

- **Why it mattered**: Precision-first highlight scoring (D2/D10) without a bad auto-post. The detector writes titles, captions, and tags, plus a shadow `auto_post`/`confidence`; the owner's Slack click is the precision label that calibrates the bar.
- **Why then**: D10 was ratified 2026-08-22; the toil-killer was already live; P3 was the unblocked frontier.
- **Settled**:
  - **v1 = DM-everything-with-verdict, human posts** (Devon, 2026-08-22) — detector runs on every clip, does not gate DM volume, auto-post OFF. Rejected gating DM volume or turning auto-post on before a few-weeks quality read.
  - **Standalone `detect.py`, stdlib urllib, inline in the worker** — rejected a `DETECTING` status + second pass (premature state-machine complexity) and a new HTTP-client dep (matches `covers.py`).
  - **External editable prompt** (`prompts/detect.md`, overridable via `KF_DETECT_PROMPT_PATH`) hashed into `detection_json` so prompt tunes don't need a code redeploy.
  - **Full R10 `gamertags` table now** (pulled 3.5 schema forward) so detection can credit the right player across platforms. Seed completeness stays on `manifest-execution` 3.5.
  - **Code default `KF_DETECT_ENABLED=False`**; on in prod via the server compose `.env`. Historical corpus scored via detached `backfill_detection.py`, not the READY transition.
  - **Degrade never fails the clip** — DGX-down / timeout / bad-JSON logs and leaves a degrade record; worker reconcile restamps un-attempted READY clips.

## What shipped

- `detect.py` + `asr.py` + `backfill_detection.py`; worker `_detect` then `_export`; Slack DM carries AI title/caption + judgment (`ship it`/`your call`); channel post is title+subtitle only.
- Flags: `KF_DETECT_ENABLED` / `KF_DGX_BASE_URL` / `KF_ASR_ENABLED` / `KF_ASR_BASE_URL`. Prod: root compose `.env` on the server. ASR at `https://gpu-box.example.ts.net:8443` (tailscale serve).
- Contract probe 2026-08-23 on the real BF6 `…21.17.03…` sample: cold **281s** / warm **75s**; `response_format: json_object` required; timeout **600s**; `reasoning_effort: low`.
- Live app (`killfeed.example.com`, 2026-08-24) shows AI tags on detail; no in-app review queue (`/review` 404) — that is `manifest-execution` 3.4.

## Remaining work (siblings, not this slice)

- Ladder / "Needs a look" review modal → `manifest-execution` 3.4
- Per-game prompts + calibration → [`docs/todo/detection-tuning.md`](../todo/detection-tuning.md)
- Full gamertag seed → `manifest-execution` 3.5
