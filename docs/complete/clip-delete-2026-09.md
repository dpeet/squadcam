---
status: complete
created: 2026-09-08
updated: 2026-09-08
impact: med
effort: low
risk: high
depends_on: []
related:
  - DESIGN.md
  - docker-compose.yml
  - scripts/dev-harness.sh
  - backend/src/esp_killfeed_backend/app.py
  - backend/src/esp_killfeed_backend/ingest.py
  - backend/src/esp_killfeed_backend/coop.py
  - frontend/src/ClipDetail.tsx
  - frontend/src/useDismiss.ts
---

# Delete a clip (hard delete, source included, popover confirm)

Shipped 2026-09-08 (`2eacd8a`, with `e820b61` and `7463200` alongside; live on the server the same evening, prod smoke passed by Devon). A text-style **Delete** in the clip detail action row (modal and standalone page) opens an inline confirm popover; confirming calls `DELETE /api/clips/{id}?original_filename=…`, which unlinks the source capture in the Resilio drop, detaches co-op membership, deletes the `exports` rows and the `clips` row, commits, then removes the rendition and thumbnail. The feed drops the card and whichever surface held it closes.

## Why

- **A row-only delete was self-undoing.** `ingest.scan_once` dedupes on `(owner_user_id, original_filename)` every `KF_SCAN_INTERVAL` (5 s in prod), and the source capture is immortal in the Resilio drop, so removing the row alone re-ingested the same file as a new id within seconds: re-transcode, re-detect, re-DM. The delete had to remove the source or leave a tombstone. **Devon chose the source** (2026-09-08): there is no case where a soft delete is wanted, and "delete" means the recording is gone everywhere, including the capture PC.
- **Deleting the source propagates to the capture PC by design.** Resilio mounts the drop read-write and both shares are Read & Write keys on the server (Devon confirmed), so the unlink reaches the PC, whose `.sync/Archive` keeps the file for Resilio's default retention. AGENTS.md's "never write under a synced hostname folder" rule now names this route as its one sanctioned exception.
- **The app container was the only thing holding the drop read-only.** `docker-compose.yml` bound the drop `:ro` with `app_data` re-bound read-write on top. That `:ro` was the only guard between a bug and a deleted recording; it is now a single read-write bind, and the route's own containment is the guard (below).
- **Nothing cascades.** `PRAGMA foreign_keys` is never enabled, `clips.coop_group_id` carries no FK on disk (additive ALTER), and `coop_groups.member_clip_ids` is a JSON array, so the route does its own unhooking via `coop._detach_from_group` and deletes `exports` rows explicitly.
- **Per-clip footprint is three files**: the source (about 26 MB), `renditions/{id}.mp4` and `thumbnails/{id}.jpg` (about 16 MB). Covers are per-game and shared; detection frames are tempdirs; transcript and verdict live in `detection_json`.

## Settled forks

- **Hard delete, source first, commit before media.** Order: 404 if missing → 409 "clip is still processing" for QUEUED/PROCESSING (the worker would otherwise write the rendition back over the unlink) → 409 "clip changed, refresh" on a filename mismatch → containment → source unlink → detach, delete exports, flush, delete row, commit → media unlinks (warn-and-continue, canonical paths unioned with stored ones so a FAILED clip's orphaned rendition goes too). A source-unlink failure other than "already gone" returns 500 with nothing else changed, because a row deleted while the source survives re-ingests. The commit lands before media cleanup so a media failure can never strand a live row; the mirror case (commit fails after the source unlink) leaves a row whose source is gone, and a retry cleans it up. Frontend copy for a 500 is "Couldn't finish deleting. Try again." and never claims nothing was removed.
- **Containment is the clip owner's own drop folder, symlinks refused, media under the media root.** The first cut checked against `KF_RESILIO_ROOT`, which also contains the live DB and media, and ingest stores `path.resolve()`, so a `*.mp4` symlink in a drop folder could have targeted the database (reproduced in sandbox by two reviewers). Scoped to `resilio_root / owner.resilio_folder`, `is_symlink()` checked on the unresolved path, media paths must resolve under `media_root` or are skipped.
- **`original_filename` is a required query param.** SQLite reuses the deleted max rowid (observed: 277 reused by the next ingest), so a tab left open on a deleted id would otherwise delete whatever clip inherited it. `AUTOINCREMENT` is not additive-schema-safe (table rebuild) and was deferred; the filename guard is the homelab-sized fix.
- **The scanner skips any `.sync/` path component.** `rglob("*")` was walking Resilio's `.sync/Archive`: clip 262 was ingested from it, and four live clips (120, 145, 251, 271) had archived twins that would have re-ingested seconds after a delete freed the dedupe key. Pre-existing gap; the delete made it bite, so it shipped with the feature. Live-verified: a decoy under `atlas/.sync/Archive/` was never ingested.
- **Any authenticated member may delete any clip**, matching edit and post (no per-owner restriction; `/api/me` does not return an id).
- **Text button, filled on hover; the popover's confirm is filled at rest.** DESIGN.md's `button-destructive` became text-only `error-bright` with `button-destructive-hover` (`error-surface` fill). The popover uses the system's popover tokens (`surface-container-highest`, `shadow-overlay`, `r-md`, `z-dropdown` 40), opens upward (downward it was clipped at the panel edge), spans the action row under 480 px, moves focus to Cancel on open and back to the trigger on any non-delete close. Copy: "Delete this clip? The original file is removed from the owner's capture PC too. Slack posts stay." ("recording" is a banned term; "your" was false for another user's clip.)
- **One shared dismiss hook** (`frontend/src/useDismiss.ts`) replaces three hand-rolled outside-click/Escape effects (tag filter, download menu, delete confirm): document-level capture-phase Escape with `stopPropagation()`, because ClipModal listens for Escape on `window` and one Escape was closing the popover and the modal behind it. Accepted delta: with two popovers open, one Escape closes both.
- **Feed removal mirrors `applyClipUpdate`** but reads ref mirrors of `selected`/`pageClip`, because a delete in flight while the user closes the modal and opens clip B must not close B when it completes. The feed refetches after a delete so co-op survivors lose stale badges; a same-query refetch keeps the rows instead of flashing the skeleton.
- **Test with copied clips in a scratch drop, never the live one.** `scripts/dev-harness.sh` gained `KF_DEV_RESILIO_ROOT` / `KF_DEV_MEDIA_ROOT`, refused unless set as a pair, because a scratch drop with the default live media root lets a dev ingest hand a prod clip's id to a dev clip and overwrite the prod rendition.

## Verified

- 2026-09-08 review: seven reviewers (Correctness, Safety, Craft, Backend-domain, Design on opus; Codex gpt-5.6-sol; Gemini 3.1-pro) found 3 Critical + 3 High, all fixed the same evening; the three Criticals were the archive re-ingest, the containment scope, and the id-reuse stale tab.
- Harness QA (Playwright, both surfaces, 375 and 1280 px): Cancel focused on open, Escape closes only the popover, focus returns to the trigger, confirm → 204, source + rendition + thumbnail + row + exports gone, no re-ingest, archive decoy untouched, wrong filename → 409, missing filename → 422.
- Live on the server after `dcub`: drop bind `rw=true`, feed 200, 401 without identity, 409 with a wrong filename and nothing touched, 273 clips and one archive-sourced row unchanged across scan cycles. Devon then deleted a real clip from the UI and it was gone on the capture PC.
- ruff, ty, pytest (475 passed) and the frontend build green at ship.

## Accepted limitations

- A delete inside the post-READY detect/DM window can insert one orphan `exports` row (`dm_owner` re-reads nothing before its INSERT). Nothing cascades off it.
- The scanner can list a source between the unlink and the row delete and enqueue a ghost row for a missing file; it lands FAILED and is deletable. Measured about 15 ms of scan per 5 s interval.
- Slack messages and the uploaded video stay standing; the card's `/clip/{id}` link falls back to the feed.
- Clip 262 remains sourced from `.sync/Archive` (ingested before the skip); deleting it would refuse containment unless its source is moved out of the archive first.
- Dev harness header-less auth on `0.0.0.0:8001` now includes DELETE for any tailnet host while the harness runs.

## Related work shipped alongside

- `e820b61` `_detach_from_group` deletes emptied `coop_groups` rows and re-bases survivors' AUDIO offsets so the timeline keeps a 0 anchor (surfaced by this review).
- `7463200` the single-column feed grid uses `minmax(0, 1fr)`; a bare `1fr` plus the nowrap card title pinned the column at 536 px on phones.
