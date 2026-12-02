---
status: complete
created: 2026-09-13
updated: 2026-09-13
impact: med
effort: med
risk: med
depends_on: []
related:
  - detection-redetect-ui
  - docs/complete/slack-dm-delete-acceptance-2026-09.md
---

# Slack DM Delete button

Shipped 2026-09-13 (`fe67340` feature → `b913911` local-review fixes → `fbb6879` peer-review fix (R4 null-user fail-open) → `3e32620` docs; deployed via `dcub` on the server, live-verified). A danger-styled **Delete** button now sits beside **Post** on Kill Feed's Slack DM review card, so a clip owner can reject a clip without leaving Slack — reusing the exact safety of the web delete (confirm dialog, rowid-reuse guard, owner check, self-retiring card) rather than reinventing it. Acceptance runbook: [slack-dm-delete-acceptance-2026-09.md](slack-dm-delete-acceptance-2026-09.md).

## Why

- **Why it mattered**: the DM card's only action was Post — deleting a bad clip meant leaving Slack for the web UI. Detection is live and DMs go out on every ready clip, so the owner's click is the precision label; a one-click reject belongs next to the one-click accept.
- **The web delete route (`DELETE /api/clips/{id}`) already carried the real safety** (source-capture unlink under a containment guard → Resilio archives it on the capture PC, co-op detach, media cleanup); this feature reuses that logic, it doesn't reinvent it.
- **Settled — new `clip_delete.py` module**, over an app.py-resident helper or an export_slack.py-resident one: delete is filesystem + coop + DB work, not Slack posting and not routing (an app.py home would also cycle, since app.py imports export_slack.py). Verified: `clip_delete.py` depends only on coop/models/db/config and is imported by both app.py and export_slack.py — no cycle.
- **Settled — the shared core raises only typed exceptions; each caller maps them.** `clip_delete.py` imports no FastAPI. A base `ClipDeleteError(status, detail)` with subclasses lets the route re-raise `HTTPException(e.status, e.detail)` (preserving the frontend's `body.detail` contract exactly, api.ts:205-211) and lets the Slack handler switch on exception *type* for per-outcome feedback. The owner check lives in the core (gated by the handler passing the clicking user id), not a handler-side pre-check, because a second handler-side DB read would open a TOCTOU window.
- **Settled — Delete button `value` is JSON `{clip_id, original_filename}`; Post left as-is.** A DM card lives for weeks and SQLite reuses rowids here (id 277 was observed reused), so the handler verifies `original_filename` exactly as the route's 409 does. Hardening Post's silent no-op on a missing clip was left out of scope.
- **Settled — feedback on every outcome, never inherit Post's silent `ack()`.** `_on_post` on a missing clip was a silent no-op (`ack()` → `post_clip_to_channel` gets `None` → `log.warning` + `return []`, no user feedback). The whole `_handle_delete_action` body (envelope reads included) is wrapped in one `try/except` → `respond`, so even a malformed envelope or malformed JSON `value` produces feedback instead of Bolt's silent swallow-into-log. Success emits a **mandatory** `respond` regardless of whether the follow-up `chat.update` (buttonless "Deleted" card) succeeds — chat.update is best-effort, respond is the invariant.
- **Settled — tested as plain factored functions, not Bolt glue** — no repo precedent tested `_on_post`/`build_app`/a fake `block_actions` body directly. Delete DB/FS logic lives in testable `delete_clip_core`; Slack-feedback logic in testable module-level `_handle_delete_action`; the nested `@app.action` handler stays a thin ack+delegate wrapper (Bolt kwarg-injection of `client`/`respond`/`ack`/`body` confirmed working, exercised live).
- **Settled — fail closed on a null Slack user id** (found in peer review, fixed in `fbb6879`): a `"user":{"id":null}` payload fell through to `require_owner_slack_user_id=None`, which is the core's web-route "any authenticated member" sentinel — bypassing the owner check (R4 fail-open). Fixed with 2 regression tests.
- **Minor deviations kept**: pruned `Export` from app.py's imports (F401 cleanup); `_handle_delete_action` has an inner `except ClipDeleteError` giving a specific `respond(f"Couldn't delete: {detail}")` for `SourceCaptureRefused`/`OwnerMissing`/`SourceUnlinkFailed`; handler tests stage a real source file (`Clip.original_path` is NOT NULL); both `db` fixtures patch `clip_delete.engine` so the core's `Session` never touches the live DB in tests.

## Verified

- **R1–R5 confirmed live 2026-09-13**: owner deleted clip 287 (`Battlefield 6 …DVR.mp4`) from the DM Delete button end-to-end — confirm dialog shown, card retired to a buttonless "Deleted." state, `killfeed.clip_delete` logged `deleted clip 287 … freed 39,722,647 bytes`, `killfeed.export.slack` logged actor `U0ALEX0001`, no error/fallback path.
- **Checks green** (own run 2026-09-13, from `backend/`): `ruff check` clean; `ty --with ty check` clean on the 3 source files (pre-existing `Clip|None`/`Game|None` Optional-narrowing noise in test files tolerated, source clean); `pytest -q` = 519 passed, 1 skipped (22 new tests; 499 baseline).
- **Review**: 3 opus local reviewers + an empirical lane, then codex/gemini/fable peers (`code_review`). No blockers; the one real introduced defect (R4 null-user fail-open, above) was fixed same session. gemini came back clean; fable flagged LOW-only; both cross-confirmed the source guards moved byte-for-byte, the owner check sits before any unlink, and there's no import cycle.
- Runbook [slack-dm-delete-acceptance-2026-09.md](slack-dm-delete-acceptance-2026-09.md)'s primary flow is RUN (live-verified above); the capture-PC `.sync/Archive` propagation (Resilio, async) is the one hop left to eyeball.

## Accepted limitations / follow-ups

- **"Keep" button** (record a no-post decision) beside Post/Delete — explicitly deferred.
- **Post's silent no-op on a missing clip** is not hardened to Delete's feedback parity.
- **R2 atomicity** (codex, pre-existing): the load→validate→delete sequence isn't atomic — a concurrent delete+reinsert of the same rowid between validation and `session.delete` could delete a replacement row. Identical in the web route today; negligible at homelab scale (10 users, manual clicks) and the filename guard covers the common recycled-id case.
- **R3 chat.update fallback** (codex, cosmetic): if `chat.update` fails after a committed delete, the card keeps both buttons (Post is inert, so harmless). A hardening option is falling back to `respond(replace_original=True, blocks=build_deleted_card(...))` via the interaction `response_url`.
- **Containment TOCTOU / `resilio_folder` hardening** (codex, pre-existing): the ancestor-symlink race and an absolute/`..` `resilio_folder` escaping `resilio_root` are both pre-existing in the shared guard (byte-for-byte preserved, no weakening introduced); require host/DB compromise, negligible for trusted family users.
- **Slack video outlives delete** (codex + gemini, info): the inline video and any channel post remain in Slack after delete — matches the web delete's behavior; the confirm text promises only the clip + source capture. Add a `files.delete` step only if "delete" should also purge Slack.
- **UNVERIFIED** (runbook-only, non-blocking): exact Resilio `.sync/Archive` default retention (~30 days, `sync_trash_ttl`, 0=never) — confirm against the live deployment config if the reversibility window becomes load-bearing.
