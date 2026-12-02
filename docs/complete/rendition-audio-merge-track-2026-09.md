---
status: complete
created: 2026-08-29
updated: 2026-09-08
impact: high
effort: med
risk: med
depends_on: []
related:
  - backend/src/esp_killfeed_backend/process.py
  - backend/src/esp_killfeed_backend/config.py
  - backend/tests/test_process.py
  - docs/complete/rendition-audio-loudness-2026-09.md
  - docs/complete/coop-synced-player-2026-09.md
---

# Rendition audio: merged default track (+ preserve game & mic)

Rebuilt the 720p rendition's audio to carry **three** tracks — `[0]` = `amix(game + mic)` first/default, `[1]` = game, `[2]` = mic — instead of the single game-only track it shipped before. The old rendition encode mapped only `-map 0:a:0?`, so the recorder's own mic (source track 2) was dropped from every clip, killing a solo player's own commentary.

## Why

- **The mic was gone**: originals have 2 AAC tracks — `t1` = "System sounds" (game + Discord comms) and `t2` = "Microphone" (the recorder's own voice). The rendition kept `t1` only. `amix(t1,t2)` gives game POV + the full conversation with no comb-filtering (the two tracks are voice-disjoint — cross-correlation ≈ noise; see [coop-synced-player-2026-09.md](../complete/coop-synced-player-2026-09.md)).
- **Order, not disposition, decides what plays**: Slack's inline player is the browser's native `<video>`, which plays whichever audio stream is first in stream order and exposes no track-switcher — MP4's `default` disposition bit is largely ignored. The merged track therefore had to be `a:0` in map order (disposition set too, for Safari/VLC/ffplay, but not relied on).
- **Settled — three tracks, not one** (Devon's call, 2026-08-29): `[mix, game, mic]` preserves the separates for future track-switching / Safari / download at ~zero byte cost, over a simpler mix-only track.
- **Settled — track identity is audio-bearing, not cosmetic**: the mix weights game 1.0 / mic ~0.15, so swapping which source track is "game" vs "mic" wrecks the mix, not just the label. Relies on the ShadowPlay/NVIDIA convention (game = lower audio index) — a capture tool that orders tracks mic-first would produce a bad mix. Accepted risk; non-NVIDIA dual-track clips exist in the corpus (clip 252, bizhawk), so a bad-sounding mix on a non-NVIDIA source should prompt checking track order first.
- **Settled — probe-then-branch, not a hard-coded map**: a literal `0:a:1` crashes on single-track sources. `_probe_audio_streams` counts audio streams and picks the path: 2+ → mix+game+mic, 1 → single-track re-encode, 0 → video only, probe failure → degrade to the old `-map 0:a:0?` (never silently ships video-only on a probe hiccup).

## What shipped

- `_probe_audio_streams` (ffprobe stream count, `-1` on probe failure) and `_audio_args(n_audio, mic_weight)` (pure argv builder, mirrors `_video_flags`) in `process.py`, wired into `_run_ffmpeg_encode` so both the hardware and libx264-fallback paths get the same audio graph.
- `amix=inputs=2:duration=longest:dropout_transition=2:weights=1 {mic_w}:normalize=0` for the mix; `>2`-track sources deterministically mix+map the first two and log a warning naming the dropped count.
- `KF_RENDITION_MIC_WEIGHT` config (default 0.15). Clean per-stream titles (`Mixed (Game+Voice)` / `Game` / `Voice`) via MP4's `name` tag, passed unquoted through the subprocess arg list (no shell to strip quotes).
- Shipped 2026-08-30, commit `bd08e19`, deployed to the server; `backfill_rendition_audio.py` rebuilt the prior 21/21 two-track clips in the last-14-days window to 3 tracks.

## Verified / accepted

- Reviewed 2026-08-30 by codex + gemini + fable → approve-with-one-fix. Folded: the integration test now asserts mix *content* (game-dominant, >8 dB over mic), not just stream structure — a weight-swap/silenced-mic regression would have passed the structural check alone.
- Lint (ruff) + ty + `pytest backend/tests/test_process.py` all pass (50 fast + 3 slow process tests, full fast suite 314 passed at ship time).
- Verified structurally on real BF6 clip 255 (3 aac stereo tracks, `a:0` default, clean titles) and via a synthetic dual-track integration test.
- **Mic weight tuning superseded**: no single fixed weight works — measured mic-vs-bed gaps run +21 to −17 LU across the two capture PCs. [rendition-audio-loudness-2026-09.md](rendition-audio-loudness-2026-09.md) replaced the fixed weight with a per-clip measured gain; 0.15 survives only as the quiet-mic/measurement-failure fallback.
- Noted, not folded at ship time (POC-acceptable): `normalize=0` could clip ~+1.2 dB when the game rides near 0 dBFS (loudness todo's limiter now covers this); mono-mic pan-law puts effective weight ~0.106; an undecodable second track fails the encode where the old path shipped game-only (corpus is AAC-only — accepted at homelab scale).
