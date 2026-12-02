---
status: complete
created: 2026-08-31
updated: 2026-09-01
parent: coop-synced-player.md
---

# Co-op Synced Player — Build Brief (frozen contract)

Shared contract for the parallel build of the co-op synced player. Three agents build against **this file**; it is the single source of truth for names and shapes so backend and frontend converge without re-negotiation. Read the parent `coop-synced-player.md` for the *why* (Phase 0 findings, settled forks); this brief is the *what to build*.

## Decisions locked (Devon, 2026-08-31)

- **PiP is the default layout, switchable.** Layout segmented control: `PiP` (default) · `Side` · `Stack` · `Focus`. Prototype (recovered HTML, scratchpad) is the reference for transport + layouts.
- **Remove the CoopRail on the co-op detail surface.** The synced player *is* the angles UI — every POV on screen at once. No same-fight rail beside it. (`CoopRail.tsx` stays in the tree for now; ClipDetail just stops rendering it when `angles > 1`.)
- **Coupled foreground:** picking a foreground POV makes that tile the **big** one (in PiP/Focus) AND the **audible** one. One control drives both. Single-source audio — all other tiles muted (renditions already carry game+mic per bd08e19).
- **Full scope:** Phase 1 (data plumbing) + Phase 2 (transport) + Phase 3 (layouts + persist manual nudge) + Phase 4 (auto-sync via cross-correlation).

## Clock model (frozen)

- **Master = the group anchor tile** — the earliest-starting clip (longest position on the shared timeline), FIXED. It does not change when the foreground/audio tile changes. Followers drift-correct against it.
- Shared timeline anchor = the earliest clip start = `t=0`. Each tile's start position on that timeline is its `sync_offset_s` (≥ 0; anchor tile = 0).
- Follower expected time = `masterCurrentTime − tileSyncOffset` (prototype's `T - offsetA`). Drift > ~1 frame (33ms) trims via `playbackRate` or a soft seek; the prototype's 0.08s hard-seek threshold is the working reference. Outside a tile's active window `[sync_offset_s, sync_offset_s + duration_s]` it shows a dimmed frozen frame ("waiting") and the scrubber renders each tile's active range as a segment.

## API contract (frozen)

### `CoopClip` / each entry of `clip.coop` — ADD these fields

| field | type | meaning |
|---|---|---|
| `rendition_url` | `string \| null` | `/api/clips/{id}/rendition` when `web_rendition_path` set, else null (mirror `_clip_dict` app.py:117). A tile with null rendition is skipped + placeholder. |
| `duration_s` | `number \| null` | `Clip.duration_s`. Needed for the active-window + timeline length. |
| `sync_offset_s` | `number` | **Group-relative start position on the shared timeline**, seconds ≥ 0 (anchor clip = 0). Precedence: stored `MANUAL` > stored `AUDIO` > computed filename fallback. ALWAYS a number. |

- Keep the existing `offset_s` field (other − this capture delta) for back-compat; it is unused by the player but may still be read elsewhere. Do not remove it in this pass.
- The **current** clip also needs its own `sync_offset_s` + `rendition_url` + `duration_s` so the player can place ALL tiles on one timeline. Add a `sync_offset_s` to the clip-detail response (`_clip_dict_with_group_and_coop`) OR have the frontend treat the current clip as anchor(0) when it is the earliest — **backend computes and emits `sync_offset_s` for the current clip too** (cleaner; frontend stays dumb about anchoring).

### Filename-fallback seed (when no stored offset)

Start-based, per Phase 0: a clip's timeline start = `capture_time_utc − duration_s` (NVIDIA filename marks save/END instant). Group anchor = `min(start)` across members. `sync_offset_s = clip_start − anchor_start`, clamped ≥ 0. Requires `duration_s` present on every member; if a member lacks `duration_s`, fall back that tile to `offset_s`-derived and log.

### PATCH `/api/clips/{id}` — manual nudge persistence (Phase 3)

Extend `ClipUpdate` (app.py:303) with optional `sync_offset_s: float | None`. When present: store `Clip.sync_offset_s`, set `sync_offset_source = "MANUAL"`, `sync_offset_at = now()`. MANUAL wins forever (never overwritten by AUDIO). Frontend calls this on nudge-commit; nudge is session-local until committed.

### Model fields (Phase 3) — additive migration only

Add to `Clip` (models.py), all nullable, via the existing additive-migration path (db.py:49-105) — NO destructive SQL, NO hand-run ALTER:

- `sync_offset_s: float | None = None`
- `sync_offset_source: str | None = None`  # "MANUAL" | "AUDIO" | null
- `sync_offset_at: datetime | None = None`

### Audio auto-sync module (Phase 4) — `backend/src/esp_killfeed_backend/audio_offset.py`

**Frozen function signature** (backend hook imports exactly this):

```python
def compute_sync_offset(anchor_src: Path, other_src: Path) -> tuple[float, float] | None:
    """Group-relative start offset of `other` vs `anchor` via raw-waveform FFT
    cross-correlation over all track-pair combos (take max sharpness).
    Returns (offset_s, sharpness) where offset_s = other_start − anchor_start
    (≥ 0 if other starts later), sharpness = peak / 99th-pct. Returns None if
    below the precision gate or extraction fails (degrade, never raise)."""
```

- Method (Phase 0, proven on 240/241 → −21.7s pairwise, sharpness 18.6): extract each track to 16 kHz mono; FFT cross-correlate EVERY track-pair combo across the two clips; take the max-sharpness peak. `numpy` + `scipy` only (no librosa). Game-audio-only pairs are noise — the gate rejects them.
- Precision gate: `KF_COOP_OFFSET_MIN_XCORR` (config.py, ~8–10; comment the value). Below gate → None → falls through to filename seed. Also `KF_COOP_OFFSET_MAX_LAG_S` (~±clip length search window).
- Convert pairwise lag → group-relative `sync_offset_s` using `duration_s` geometry (the offset here is start-vs-start already if computed from the aligned starts; document the sign carefully and VALIDATE against 240/241).
- **Hook:** in `link_coop_group` (coop.py:172), once ≥2 members READY, for each non-anchor member compute vs the anchor, and if a value clears the gate store `sync_offset_s` + `source="AUDIO"` + `at=now` — but NEVER overwrite an existing `MANUAL`. Read the ORIGINAL source files (renditions drop track t2); store only the scalar.
- **Ground-truth self-check:** on clips 240 (anchor, longer) + 241, the module must reproduce the known geometry (~21.7s, sharpness ≈ 18.6). Corpus: `$SQUADCAM_DATA_ROOT/app_data/` (DB + media), read-only.

## File ownership (disjoint — no cross-edits)

- **agy-flash:** `backend/src/esp_killfeed_backend/audio_offset.py` (NEW, this file only).
- **Sonnet-backend:** `app.py` (`_coop_dict` + `_clip_dict_with_group_and_coop` + `ClipUpdate`/`update_clip` PATCH), `models.py` (3 fields), `config.py` (2 gate vars), `coop.py` (hook `compute_sync_offset` into `link_coop_group`), DB additive-migration. Imports `audio_offset.compute_sync_offset` per the frozen signature.
- **Sonnet-frontend:** `frontend/src/SyncedPlayer.tsx` (NEW), `api.ts` (extend `CoopClip`, add nudge PATCH), `ClipDetail.tsx` (branch `angles > 1` → `<SyncedPlayer>`, drop `CoopRail` there, thread group clips), `styles.scss` (`.cv__*` layout classes).

## Post-review fixes (2026-09-01, live review with Devon)

- **Decoupled audio vs. video foreground** (supersedes the earlier "coupled" decision): two independent controls — **Featured** (big video tile) and **Audio** (which POV is audible). Audio defaults to the anchor; featured auto-follows the opened clip (below).
- **Auto-feature the opened clip**: the featured (big) tile is the anchor (plays-first clip) until the opened clip's window begins, then auto-switches to the opened clip, and switches back when it ends (never features a black/inactive tile). A manual Featured pick disables the auto-behavior.
- **Waiting tiles render BLACK** (not a dimmed frozen frame) with a "starts m:ss" hint.
- **Offset-hydration bug (fixed)**: ClipModal opened with the *feed* clip and hydrated only `coop`, so the self clip's `sync_offset_s` was `undefined → 0` and every angle collapsed onto the same start. Fix: hydrate the FULL detail clip. Also removed a `liveOffsets` seeding effect that cached the stale `0`.
- **Video-remount bug (FIXED + verified 2026-09-01)**: PiP/Focus rendered the featured tile in a different DOM parent (`.cv__sync-pip-rail`) than the insets, so changing the featured tile — via auto-switch at the window boundary, a manual pick, a layout change, or a seek across the boundary — reparented and thus **remounted the `<video>`, resetting it to 0/paused** (this was BOTH the "switch stops playback" and "seek breaks everything" reports). Fix: render every tile once as a stable direct child of `.cv__sync-stage`; big-vs-inset is a CSS class (`is-fg`) only, so no `<video>` ever moves in the DOM. Verified with a real-compositor Playwright harness (`--headless=new`, which fires `requestVideoFrameCallback` — plain headless does NOT, which invalidated earlier tests): across the 21s boundary the follower starts playing at its window (t=0.35 ≈ 21.71−21.3) while the master keeps playing uninterrupted; a seek keeps both playing/synced; the featured `is-fg` tile auto-switches at boundaries and a manual pick survives a seek.

## Wall-clock refactor (2026-09-01, post 3-way review — codex+gemini+fable)

Three-way peer review (all `code_review` tier) unanimously flagged **B1**: the clock was the earliest-starting `<video>` as master, but a video only advances to its own duration, so a follower's tail (or a gap) past the master's end was unreachable and froze the clock. Latent on the two current real pairs (in both, the longest clip also starts first) but bites on equal-length-with-offset pairs (a normal NVIDIA shape). Decision (Devon): do the **wall-clock refactor**, which all three agreed is both more correct and simpler.

New clock model: **the timebase is the currently-audible tile** (it free-runs at native rate → clean audio, and it's always an *active* tile so it never caps the timeline); a **wall-clock (rAF) bridges gaps** when no tile is audible. All tiles are followers drift-corrected toward `sharedTime − offset`; the audible tile is never rate-adjusted. `masterId`/`pickMasterId` are removed. This also dissolves codex's hydration-master-swap bug (no master to tear down).

Folded in (all from the review): derive active/audible/featured **in render** from `displayTime` via shared pure helpers (kills the 10fps idle re-render; removes `activeTileIds`/`audibleTileId` state and the interval-owns-derived-state smell); `&& !video.ended` on the follower play branch (B2 flicker); pointer-capture + cancel/lost handlers on the scrubber (B3 drag-stuck); reset/commit **delete** the `liveOffsets` key instead of writing the base value (B4 offset-shadow class); gate auto-feature `desiredFg` on the tile being active+playable (B5); removed the dead `foregroundId`/`masterId` fields (and `pickMasterId`) entirely. KEPT (fable+codex over gemini): the three offset maps, the playbackRate drift-trim, and partial-window handling — each serves a distinct contract need. codex's hydration-master-swap bug is dissolved (no master to tear down; the rAF loop keys on `[isPlaying]`, not tile identity).

**VERIFIED 2026-09-01** (real-compositor Playwright, `--headless=new`): (1) **B1 proven fixed** on a synthetic pair where the short clip starts first (258 @0 dur20.2, 259 @10 dur45 → timeline 55): playback advances *past* the anchor's 20.2s end — 258 ends & pauses cleanly (no B2 flicker) while the clock continues 0:20→0:22 with 259 as the new timebase — and a seek to 40s lands correctly (259 @30.24); the old master-clock froze at 20.2. (2) **Real-pair regression clean**: across the 21s boundary the follower starts at its window while the master keeps playing (no reset); a seek keeps both synced; featured auto-switches; renders correctly in PiP. tsc clean; `tsc -b && vite build` clean.

## Success criteria

- Frontend: `SyncedPlayer` renders N tiles, PiP default, layout switch works, master/follower stays in sync on 240/241, foreground switch swaps big-tile + audio together, nudge adjusts + persists via PATCH. Lint (`biome`) + `tsc` clean.
- Backend: PATCH persists MANUAL offset; `_coop_dict` emits the 3 new fields with correct precedence; `audio_offset` reproduces the 240/241 ground truth and stores AUDIO offset via the hook; ruff + `ty` clean; additive migration applies on startup without data loss.
