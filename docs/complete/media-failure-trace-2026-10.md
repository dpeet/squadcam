---
status: complete
created: 2026-10-23
updated: 2026-10-27
impact: med
effort: med
risk: low
depends_on: []
related: [../reference/clip-history.md, ../todo/media-pipeline-speed-quality.md, ../todo/detection-redetect-ui.md]
---

# Media failure trace — make every ffmpeg/ffprobe fallback traceable after a deploy

Every fallback and caught failure around the media subprocess calls (`process`, `probe`, `audio_offset`, `detect`, `trim`, `asr`, `hud/readers`) now leaves a cause someone can read weeks later: a log line that survives `dcub`, and, when the fallback changed what a clip shows, a persisted record on that clip. Shipped in 509b3aa, deployed to the server 2026-10-23 ~19:15 PDT, and confirmed on real clips 329 and 330 (item 6.5).

## Why

- **Why it mattered**: a fallback that changes output was invisible once the container was recreated. The encoder that made a rendition, a QSV probe rejection that silently moved prod to libx264, a skipped HDR tonemap, a defaulted 48 kHz sample rate and a failed co-op audio sync left no trace in the DB, and several of those paths didn't even log. Detect, HUD, ASR, trim and the auto editor already persisted a kind plus an `errors.describe` detail; the process stage and co-op sync didn't.
- **Why then**: commit f8381f1 made the encoder probes stricter (rc 0 **and** empty stderr), so a probe rejection had a new way to happen, and its only signal was one WARNING that the next `dcub` wiped.

## Key decisions

- **Two layers, one rule**: every handled failure logs a WARNING carrying its cause at the site, and every fallback that changes a clip's output also lands as a `{kind, detail}` entry in that stage's persisted record, because logs answer "what happened around then" and records answer "what happened to clip N".
- **Container logs go to journald**, because a recreated container deletes its json-file log, journald keeps lines after `docker rm` (`docker logs` reads the current container on Docker 29, spiked on the server 2026-10-23, and `journalctl CONTAINER_NAME=killfeed` reads across recreates), and journald on the server is persistent back to 2026-09-15.
- **One `clips.process_json` record for the process stage**, holding every degrade of that stage (audio ones included), and `audio_mix_json` keeps its shape, because the audio backfill keys on `audio_mix_json IS NULL` and AGENTS.md documents its keys.
- **Degrade details reuse `errors.describe`** (plus a new `describe_exit` for a `check=False` non-zero exit), because it already redacts keys and tokens and trims stderr to its tail, and every other stage's `*_error_detail` uses it.
- **Degrades are collected through an explicit `trace` parameter** (a `list[dict] | None` keyword, `None` meaning "don't record"), the same shape as detect's `diag: dict | None`, because module-level or context-var state would leak between clips on the single worker thread.

## What shipped

- `clips.process_json` `{version, encoder, selected, tonemapped, color_transfer, hw_rejected?, fallbacks}` from `process.process_clip`; `edit_json.copy_process` (same shape minus `tonemapped`/`color_transfer`) from `process.process_span`; `clips.sync_json` for the last co-op audio-sync attempt. Keys are documented in AGENTS.md "Failure causes are persisted beside the kinds", and the read-only queries are in [clip-history.md](../reference/clip-history.md).
- `hw_rejected` repeats NVENC's `probe_exit` on every the server clip (NVENC is compiled into jellyfin-ffmpeg and the server has no NVIDIA GPU). It is truthful and about 1 KB per clip (measured 955 bytes on the server 2026-10-23); drop `probe_exit` entries for encoders earlier in the chain only if it proves noisy.
- Journald keeps unredacted log lines for weeks, readable by root and the `adm` group on the server. Anything a log line prints (paths, gamertags, ffmpeg stderr) was already on the host.

## Phases

Test comments cite Phase 3 and Phase 4, so the headings stay.

### Phase 1: Logs survive a deploy

- 1.1 `docker-compose.yml` logs the `killfeed` service to journald (`tag: killfeed`), with a comment saying why.
- 1.2 AGENTS.md "Live system" explains how to read past logs (`journalctl CONTAINER_NAME=killfeed --since …`) and that journald lines are not redacted.

### Phase 2: Shared primitives

- 2.1 `errors.describe_exit(proc)` gives a `check=False` non-zero exit the same redacted `{type, message, returncode, stderr}` shape as a raised one.
- 2.2 `process.note(trace, kind, detail=None, **fields)` is the only way the process stage records a degrade.

### Phase 3: Process-stage record

- 3.1 `Clip.process_json` and `ProcessResult.process`.
- 3.2 Record shape above; `encoder` is what made the file, `selected` is what `_select_encoder` returned.
- 3.3 Probe rejections are stored in `_HW_REJECTED` (`probe_timeout` / `probe_warned` / `probe_exit` / `listing_timeout`) and copied into `hw_rejected` only when hardware is enabled; an encoder not compiled in isn't a rejection.
- 3.4 `trace` threaded through the process stage via `_degrade`: probe failures, `color_transfer_unread`, `audio_probe_failed`, `audio_tracks_dropped`, `loudness_measure_failed` / `chain_measure_failed` / `true_peak_failed`, `sample_rate_default` (not for an audio-less source), `encode_failed`, `thumbnail_seek_fallback`; `_target_dims` raises with the probe's cause.
- 3.5 `worker.py`, `trim._rebuild` and `backfill_rendition_audio.py` persist `result.process`.
- 3.6 `process_span` returns the record and `auto_edit` stores it as `edit_json.copy_process`, dropped with `copy_path` on undo/clear.
- 3.7 Tests in `test_process.py`, `test_worker.py`, `test_auto_edit.py`.

### Phase 4: Co-op audio sync record

- 4.1 `Clip.sync_json` `{version, at, anchor_clip_id, outcome, sharpness?, min_xcorr?, max_lag_s?, failed_tracks?, detail?}`; `outcome` is one of `audio`, `source_missing`, `no_tracks`, `probe_failed`, `extract_failed`, `below_gate`, `error`, `unavailable`.
- 4.2 `audio_offset.compute_sync_offset(diag=…)` reports the outcome and gate values; `_extract_audio_tracks` logs the stderr tail.
- 4.3 `coop._apply_audio_sync_offsets` writes it per tried member (not `MANUAL`), and `_reset_audio_sync` clears it, which includes every member on a trim relink.
- 4.4 Tests in `test_coop.py`.

### Phase 5: Remaining silent sites

- 5.1 `hud_events_json.input.source_probe_error` / `rendition_probe_error` beside the `choose_input` fallback kinds.
- 5.2 `input.qsv_probe_error` beside `decode_skip: "no_device"`.
- 5.3 `detection_json.asr_upload_detail` beside `asr_upload: "mp4_fallback"`.
- 5.4 `sample_frames_dense` logs a dropped frame; the rescore meta counts it as `dropped`.
- 5.5 Tests per site.

### Phase 6: Docs and verification

- 6.1 AGENTS.md extended with every new key and the Key-decisions rule as the convention for new code.
- 6.2 Read-only queries in `docs/reference/clip-history.md`.
- 6.3 `uv run pytest -q`, `uv run ruff check`, `uv run ty check` from `backend/` all passed.
- 6.4 Live check on the server with `process.process_clip` into a scratch media root and the dev harness: `qsv`/`qsv`, `fallbacks: []`, `hw_rejected.h264_nvenc.kind == "probe_exit"`.
- 6.5 Production check, 2026-10-27: clips 329 and 330 (processed 2026-10-27 ~17:31 and ~17:38 PDT, published) both read `encoder: "qsv"`, `selected: "qsv"`, `fallbacks: []`, with `hw_rejected` holding only `h264_nvenc` (`probe_exit`, rc 255). `docker inspect killfeed` reads `journald`, and `journalctl CONTAINER_NAME=killfeed` shows the app's lines from the container's start (2026-10-23 19:14:58) through clip 329's processing. Survival across a recreate was then observed the same day: after a `docker compose up -d --force-recreate` and a `dcub` (17:46 and 17:47 PDT), `journalctl CONTAINER_NAME=killfeed` listed three container ids and still showed the first container's lines (e.g. `clip 329 published`), and the new container came back serving (`/api/feed` 200 locally and via `https://killfeed.example.com`). A co-op `sync_json` outcome was observed in prod on 2026-10-31: clips 333 and 334 (both `qsv`/`qsv`, `fallbacks: []`) joined co-op group 5, and clip 333 reads `{outcome: "audio", anchor_clip_id: 334, sharpness: 14.57, min_xcorr: 8.0, max_lag_s: 46.0}`; the anchor has none by design. `edit_json.copy_process` was observed only in the dev harness on 2026-10-27 (`KF_DEV_AUTO_EDIT=1 KF_DEV_SEED_CLIPS="324"`, dev clip 333: 12.5 s head cut, `encoder: "libx264"`, `fallbacks: []`, because the harness forces the software encoder). Not observed: `copy_process.encoder: "qsv"` on a prod auto cut, because no prod clip was cut after the deploy (clips 329–334 are `no_junk` or `published`).

## Decision log

| Decision | Because | See |
|---|---|---|
| Record only fallbacks that change a clip's output, log everything | A record full of expected events (an audio-less source, NVENC absent) hides the one that matters; logs carry the rest. | Phase 3–5 |
| The process stage reports every degrade through `_degrade(trace, kind, detail, msg, *args, level=…, **fields)`, which logs and calls `note` | The log-plus-record pair repeated about 17 times, and one call is how the two-layer rule stays one rule at each new site. | 3.4 |
| Test fakes accept the new `trace=`/`diag=` keywords; production never branches to suit a fake | A fork per call site (or a `TypeError` retry) to keep positional fakes working ran only in tests, so the tests exercised a path production never takes. | 3.4, 5.1 |
| `_target_dims` raises with the probe's cause instead of recording a fallback | A clip with unreadable dimensions can't be encoded, so it fails; the fix is a readable `clips.error`, not a degrade entry. | 3.4 |
| `edit_json.copy_process` rather than a new column for the edited copy | The copy's lifecycle (apply, undo, clear) already lives in `edit_json`, so its record must appear and disappear with `copy_path`. | 3.6 |
| HUD and ASR causes go beside their existing kinds in `hud_events_json` / `detection_json` | Those stages already have records and kinds; a cause belongs next to its kind (AGENTS.md "Failure causes are persisted beside the kinds"). | Phase 5 |

## Rejected ideas

| Idea | Why rejected |
|---|---|
| Logs only (journald plus more log lines), no persisted records | Logs aren't joined to clips and age out after about five weeks, so "why is clip 312 libx264?" means grepping by filename and time, if the lines still exist. |
| An app-level rotating log file under `app_data` | Duplicates journald with a second retention policy, and puts unredacted logs on the data volume next to the DB. |
| Store the encoder and fallbacks inside `audio_mix_json` | Mixes two stages' concerns into a record whose shape AGENTS.md documents and whose NULL-ness drives the audio backfill. |
| A per-call `ffmpeg` runner wrapper that logs and records every call | Every site already handles its own result differently (raise, default, fall back); a wrapper would have to re-express each policy, which is the one-off logic it was meant to remove. |
