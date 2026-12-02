---
status: complete
created: 2026-08-25
updated: 2026-09-08
impact: med
effort: med
risk: low
depends_on: []
related:
  - docs/todo/detection-tuning.md
  - backend/src/esp_killfeed_backend/export_slack.py
  - backend/src/esp_killfeed_backend/coop.py
---

# Slack BF6 co-op post

Routed Battlefield 6 channel posts to `#battlefield` (`C0GAME0001`) and made co-op groups post as one channel card with every angle in the thread, using a single synthesized group title/caption.

## Why

- **Why it mattered**: Solo Post on co-op pairs created duplicate channel threads; the clan wants one shared moment with every POV. BF6 already had its own Slack channel — testing had left routing on the global `#clips` fallback.
- **Settled**: synthesize group copy in the worker after every member is detection-attempted, not on the Post click — latency / a DGX outage must not block sharing. Live `group_of` stays the correlation source of truth; the table caches copy + export FK. Template fallback if synth is missing — never stack N individual captions.

## What shipped

- BF6 `slack_channel: C0GAME0001` restored in seed (NULL backfill) + tests.
- `CoopGroup` table + `clips.coop_group_id`; `link_coop_group` runs after READY.
- `prompts/coop_group.md` + `maybe_synthesize_coop_copy` after detect.
- Group-aware `post_clip_to_channel`: one channel card, N videos, late-partner attach, DM "N angles" label.
- API `posted_ids` + frontend marks every sibling in a group Posted at once.

## Verified / accepted

- Deployed on the server: bot invited to `C0GAME0001`, code live in the running container.
