# Slack DM Delete button — acceptance runbook

Confirms the Delete button on the Slack DM review card deletes a clip (and its source capture) with the same safety as the web delete. Change: commits `fe67340` → `b913911` → `fbb6879` on `main` (feature + two review follow-ups). Requirements R1–R5 in `docs/complete/slack-dm-delete-button-2026-09.md`.

**Legend:** ✓ = already verified by me (2026-09-13); ☐ = you (Devon) run it — needs a live Slack workspace and/or the capture PC, which I cannot touch from here.

## Automated evidence (already green)

- ✓ `cd backend && uv run ruff check src tests` — clean.
- ✓ `cd backend && uv run --with ty ty check src/esp_killfeed_backend/{clip_delete,app,export_slack}.py` — clean (test files carry pre-existing `Clip|None` Optional-narrowing noise; source is clean).
- ✓ `cd backend && uv run pytest -q` — **519 passed, 1 skipped** (22 new tests). These assert behavior, not string presence: filename-mismatch refuses without unlinking (R2), owner-mismatch and null/empty Slack user id refuse without deleting (R4), a 2-member coop group dissolves, the deleted card has no actions block (R3), the handler responds on every outcome incl. a malformed envelope (never a silent swallow), and the web-delete route still returns its exact 204/404/409/500 + detail strings through the shared `delete_clip_core`.

## Preconditions (for the live steps)

Deploy first — this is committed on `main` but **not deployed**: on the server, `git pull --ff-only && dcub` (see AGENTS.md "Live system"). Then: the Slack app is running (Socket Mode); you are signed into Slack as a clip **owner** who has a `slack_user_id` mapped; there is at least one recently-DM'd clip whose card still shows the **Post** button; you can reach `https://killfeed.example.com` to confirm the row is gone; you can see the capture PC's `.sync/Archive` (atlas = you, orion = Sam).

## Primary flow — owner deletes their own clip

1. ☐ Open the bot DM and find a recent clip's review card. **Expect:** the card shows two buttons side by side — **Post** (primary) and **Delete** (red/danger).
2. ☐ Click **Delete**. **Expect:** a Slack confirmation dialog appears (title asks to confirm; a red **Delete** confirm button + a **Cancel**). (R1)
3. ☐ Click **Cancel** in the dialog. **Expect:** nothing happens; the card is unchanged, both buttons still live.
4. ☐ Click **Delete** again, then confirm. **Expect:** within ~1–2s the card rewrites to a "Deleted" state (a section line + a 🗑️ context line) with **both buttons gone**, and an ephemeral **"Deleted."** message appears to you. (R3 + feedback invariant)
5. ☐ In the web app (`killfeed.example.com`), look for that clip. **Expect:** it's gone from the feed (the row and its rendition/thumbnail are deleted).
6. ☐ On the **capture PC** that recorded it, check `<repo synced tree>/.sync/Archive`. **Expect:** the original capture file has been moved there (Resilio propagated the unlink; recoverable for the archive window, ~30 days by default). This is the "same safety as the web delete" — the source capture really left the drop.

## Edges that matter

7. ☐ **Stale card (clip already gone).** Delete the clip via the web UI first, then click **Delete** on its still-open DM card. **Expect:** an ephemeral note that the clip is no longer available, and the card retires to a "no longer available" state — no error, no crash. (Handles a card that has lived for weeks.)
8. ☐ **Non-owner click.** Have a *different* clan member (not the clip's owner) click **Delete** on a card they can see. **Expect:** an ephemeral "only the owner can delete this" and the card is left intact (still deletable by the real owner). (R4) — Note: cards are DM'd only to the owner, so reaching this needs a shared/forwarded card; it's belt-and-suspenders.
9. ✓ **Rowid-reuse guard (R2)** and **null/empty user id fail-closed (R4)** are covered by automated tests (they can't be provoked by a normal live click) — see `backend/tests/test_clip_delete.py` and `test_export_slack.py`. No live step needed.

## Exploratory nudge (one, timeboxed)

- ☐ Delete a clip that belongs to a **2-member co-op group**, then open the surviving clip's detail page. **Expect:** the survivor is a plain solo clip (the group dissolved cleanly, no dangling group). Automated test covers the DB side; this confirms the UI reflects it.

## If something's off

- Card didn't retire but you got "Deleted." — a transient `chat.update` failure; the delete still succeeded (Post is now inert). Logged server-side as "chat_update failed after deleting clip …". (Known best-effort behavior; hardening is a noted follow-up.)
- "Sorry, that delete didn't go through — try again." — an unexpected error; the clip is likely still deletable on a retry (the core tolerates an already-missing source). Check the server logs for the traceback.
