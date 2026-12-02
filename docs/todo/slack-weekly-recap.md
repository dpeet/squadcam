---
status: define
created: 2026-11-13
updated: 2026-11-13
impact: low
effort: med
risk: low
depends_on: []
related: [slack-rich-cards]
---

# Slack weekly recap

Post a clan recap to `#clips` every Monday: the week's clips per player, top clips, co-op moments, standout HUD moments, one chart, and a short written "what happened" paragraph.

## Why

- **Why it matters**: clips land one at a time in DMs and game channels, so nobody sees the week as a whole, and the best moments scroll away. A recap gives the clan a reason to open Squadcam and rewards the players who post.
- **Why now**: Slack's native `data_visualization`, `card` and `data_table` blocks (2026) render a recap like this with no images, and the stored data (verdicts, exports, co-op groups, HUD events) already covers it.

## Key decisions

- Mondays to `#clips`.
- Stats are computed in SQL; the LLM writes only the narrative paragraph, on the DGX router, because a model that invents a number in a clan-wide post is worse than no recap (D2).
- Lists only published clips, and ranks "top clips" by owner Post, then verdict confidence, because the Post click is the precision label.

## Context

- Volume on 2026-11-13: about 5–20 clips a week (recent weeks 20 / 12 / 6 / 8 / 16 / 1 / 5 / 7), 6 co-op groups ever, 2 users with a `slack_user_id`.
- No scheduler exists: `app.py` lifespan starts only `scanner_loop`, `worker_loop` and `socket_mode_loop`.
- HUD stats (multi-kills, squad wipes) cover BF6 English clips only; mentions work only for users with a `slack_user_id`, so other players appear by gamertag.
- New Slack code stays in the export module (D4), so a Discord copy can follow.

## Plan

- [ ] 1.1 Confirm `#clips` exists and the bot can post there (`chat:write.public` is held; private channels need an invite)
- [ ] 1.2 Recap query: per player clips / Posted / the shared channel, top 3 clips, co-op moments, HUD highlights, prior 4 weeks for the trend
- [ ] 1.3 Narrative: DGX `auto-text` call given only the computed facts; on any failure post without the paragraph
- [ ] 1.4 Block builder: header, top-clip cards (poster as Slack file, reusing [slack-rich-cards](slack-rich-cards.md) 1.1), one bar chart of weekly counts (Slack smooths line charts, which misreads 4 discrete weeks), a `data_table`, an "Open Squadcam" button; validate in tests, and fall back to text on `invalid_blocks`
- [ ] 1.5 Scheduler: a lifespan loop that posts Monday 09:00 America/Los_Angeles once, recording the week in the DB so a restart doesn't post twice, and posts nothing in an empty week
- [ ] 1.6 Flag `SQUADCAM_SLACK_RECAP_ENABLED` (default off) and `SQUADCAM_SLACK_RECAP_CHANNEL`
- [ ] 1.7 Dry run: render last week's recap as a DM to the owner, then switch to `#clips`
- [ ] 1.8 `ruff`, `ty`, `pytest`; deploy

## Open questions

- Monday at what time? 09:00 Pacific is assumed.
- Mention players (`<@U…>`) or plain names? Mentions notify, which may feel spammy weekly.

## Rejected ideas

| Idea | Why rejected |
|---|---|
| LLM writes the whole recap's Block Kit | Validation failures and invented numbers; prior art constrains the model to a fixed format |
| Re-upload the week's videos in the recap | Every upload spends the 50 Mbps uplink (D9); posters and links cost almost nothing |
