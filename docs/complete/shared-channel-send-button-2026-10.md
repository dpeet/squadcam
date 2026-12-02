---
status: complete
created: 2026-10-13
updated: 2026-10-13
impact: med
effort: med
risk: low
depends_on: []
related: [detection-tuning.md]
---

# Send to the shared channel button

Shipped 2026-10-13 (`fcb8d13` feature → `93b6824` live-send record → `ffded0d` the Post card's "Posted to …" line; deployed via `dcub` on the server, live-verified). A "Send to the shared channel" button on the owner's Slack DM card and on the web clip page uploads the clip — every co-op angle — as inline video to the private `the shared channel` channel (`C0BROS0001`), tracked apart from the per-game channel post. (D-numbers below are this feature's own; manifest decisions are cited as "DECISIONS D10".)

## Why

- **Why it mattered**: a clip could go to exactly one place — its game's channel (or `#clips`). Sharing a moment with the crew in `the shared channel` meant downloading and re-uploading by hand, the toil the app exists to kill. Devon asked for it 2026-10-13.
- **Settled (D1)**: every co-op angle is sent, the same shape as Post (lead carries the group copy, others "{player}'s angle"), over only the clicked clip — Devon's call, because the angles together are the point of a co-op moment.
- **Settled (D2)**: the clicker gets an immediate "Sending to the shared channel…" ephemeral, then the outcome or failure reason; the card swaps the button for a "Sent to the shared channel" context line once every angle is sent and current, shows "Sent 1 of 2 angles" with a "Send the rest" button on a partial send, and "Send again" after an edit — over an ephemeral-only reply, because Post's click gave no feedback and a silent no-op reads as broken.
- **Settled (D3)**: the channel is config, `KF_SLACK_BROS_CHANNEL` (a channel id), and the button and route are absent when it is unset — over a hard-coded id, matching the module's inert-when-unconfigured posture. An id, not `the shared channel`, because `_resolve_channel_id` passes a `C…` id straight through while a name needs a `conversations_list` lookup a rename can break.
- **Settled (D4)**: both surfaces — Slack DM card and web clip page.
- **Settled (D5)**: anyone may send — any signed-in clan member on the web (like Post's identity-only `export_clip`) and no owner check on the Slack button (like Post; only the owner sees the DM card) — over owner-only, because an owner gate protects nothing D1 doesn't already ship: one click sends every partner's angle, mic audio included.
- **Settled (D6)**: a shared-channel send counts as a positive precision label, like the game-channel Post (DECISIONS D10) — Devon's call. `scripts/bench_detection_tuning.py:_db_posted` needed no change: its `max(status)` over all exports ranks `POSTED` above `FAILED` and `DM_SENT`.
- **Settled (D7)**: the shared-channel comment keeps the "Watch in Kill Feed" link, because the channel is Devon (wolfrunner) and stormiercoast, both on the tailnet. Revisit if it grows past the tailnet.
- **Settled (tracking)**: a separate `exports` row per clip with `target="slack:bros"` (`export_slack.BROS_TARGET`), not the `"slack"` row, because every posted-state reader filters `target == "slack"`; sharing that row would overwrite its `channel`/`channel_message_ts` and make Post think the clip was posted. No schema change — `target` is free text with no unique constraint.
- **Settled (no link-only fallback)**: an angle whose upload fails is recorded `ExportStatus.FAILED` with its `error_detail` and reported, over Post's text-card-with-link fallback, because a link-only "sent" is a silent failure. Every reader treats non-POSTED as unsent.
- **Settled (one path)**: the shared channel is a `target` mode of `post_clip_to_channel` / `_post_solo_to_channel` / `_post_group_to_channel`, over a parallel copy, reusing the edit blocker and group logic. `post_clip_to_channel` keeps `-> list[int]`; failures come back through a `failures` out-param (the `_upload_rendition(failure=…)` idiom), so `export_clip`'s contract was untouched. `send_to_bros` is the shared core behind the Slack handler and `POST /api/clips/{id}/export-bros`.
- **Settled (group-aware idempotency)**: for the shared-channel target "already sent" means every live group member is sent and current, not just the clicked clip — because Post's early `is_posted(clicked)` return would strand a failed sibling. A retry from any angle uploads only the missing ones, and a failed lead angle keeps the group copy on retry.
- **Settled (send lock)**: a per-(target, group-or-clip) `threading.Lock` around check-and-send, because a double-click or a DM + web click would otherwise upload twice in the seconds an upload takes over the 50↑; keyed, not global, so one group's DGX copy synth can't stall every other post. A `docker exec` one-off runs outside it.
- **Settled (group copy)**: `coop.clear_unposted_group_copy` stays `target == "slack"`, so a title edit after a shared-channel-only send still rewrites copy for the canonical game-channel post.
- **Settled (Post card, found in the live run)**: a posted, current clip's card shows a "Posted to <#channel>" line instead of the Post button, and the Post click (Slack and web) now refreshes the DM cards afterwards (`post_and_refresh`), because the stale button invited a second click that only hit the "already posted" skip (clip 309).

## What shipped

- Backend: `Settings.slack_bros_channel`; `ExportStatus.FAILED`; target-aware `_slack_export` / `is_posted` / `is_posted_stale` / `posted_clip_ids` / `stale_posted_clip_ids` / `_mark_export_posted` plus `_mark_export_failed`; `send_to_bros` + `BrosSend`; `_handle_bros_action` on `BROS_ACTION_ID` (rowid-reuse guard in the value, whole body in one try/except → `respond`); `POST /api/clips/{id}/export-bros` (404/409/502/503 with the reason); `/api/me.bros_enabled`; `bros_sent` / `bros_sent_stale` in clip payloads (batched in the feed); `worker.py`'s strand-DM check filters `target == "slack"` so a web send before the DM can't suppress it.
- Frontend: `sendClipToBros` in `api.ts`; a "Send to the shared channel" button beside Post to Slack in `ClipDetail.tsx`, shown when `me.bros_enabled`, with `brosEnabled` threaded App → ClipModal / ClipPage → ClipDetail. Only the clicked clip flips locally; siblings show theirs on next load.
- Tests: `backend/tests/test_export_bros.py` (card states, solo/group sends, FAILED rows, partial retry from the sent angle, lead-angle retry, Post unaffected, lock, handler replies, web route codes, the "Posted to …" card and refresh) and a worker strand-DM test.

## Verified (2026-10-13)

- Checks: ruff, ty, `pytest` 1055 passed; `npm run build` (tsc) clean.
- Read-only `conversations.info` on `C0BROS0001`: private, not archived, bot `is_member: true` — no invite or new scope needed.
- Live send (`send_to_bros(240)` via `docker exec` on the deployed image): co-op group 1 (clips 240 WolfRunner + 241 redfox13) → `sent`; both angles in the shared channel as `video/mp4` uploads (lead with the group copy, then "redfox13's angle"; read back with `conversations.history`); two POSTED `slack:bros` rows beside the untouched #battlefield rows; both owners' DM cards refreshed to "Sent to the shared channel" with no button.
- Post label (after `ffded0d`, `refresh_dm_card` on 309/240/241, read back from the DMs): clip 309's card reads "Posted to <#C0GAME0001>" with no Post button and still offers "Send to the shared channel"; 240/241 show both lines.
- Every posted clip's DM card (27 with a card on record) was re-rendered with `refresh_dm_card` and read back: 26 show "Posted to …" with no Post button; clip 301 shows "Post again", correctly, because it was reanalyzed after its post.

## Accepted limitations

- The Slack and web buttons were not clicked for real; the live send called `send_to_bros` directly, the same core both buttons call.
- `channel_message_ts` is NULL on the shared-channel rows (and on 22 of 29 game-channel POSTED rows): `files_upload_v2`'s reply often omits the share ts. Nothing reads it for this target.
