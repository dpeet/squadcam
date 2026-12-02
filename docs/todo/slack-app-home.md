---
status: develop
created: 2026-11-13
updated: 2026-11-28
impact: med
effort: med
risk: low
depends_on: [slack-rich-cards, slack-work-objects]
related: [slack-weekly-recap, slack-work-objects]
---

# Slack App Home tab

A per-player Home tab in the Squadcam app: your recent clips as cards, anything waiting on you (Post, a pending Trim proposal, a failed edit), and your own stats.

## Why

- **Why it matters**: today a player's pending decisions are scattered across DM cards; a Home tab is one place to see and act on them without leaving Slack.
- **Why now**: it reuses the card builder from [slack-rich-cards](slack-rich-cards.md).

## Context

- `views.publish` per user, up to 100 blocks.
- The Home tab is enabled on the live app and `app_home_opened` is subscribed; a `card` and a bar `data_visualization` rendered there in the 2026-11-13 spike (`dev/slack_lab.py`, gitignored, has the working `views.publish` handler).
- Only users with a `slack_user_id` can be mapped to their clips (2 on 2026-11-13); others see a "link your account" message.
- Same publish gate as every other surface.

## Plan

- [x] 1.1 Manifest: Home tab on, `app_home_opened` event (live 2026-11-13)
- [x] 1.2 Publish on open only (and after the user acts from it), because `views.publish` is rate-limited (`publish_home`, one publish per open)
- [x] 1.3 Sections: waiting on you, recent clips (cards), your stats chart (`home_data`, `build_home_view`; 3 home views valid on live `blocks.validate`, 2026-11-13)
- [ ] 1.4 Live check on desktop and phone (2026-11-13 desktop: waiting rows, Post and Open buttons and recent cards render; every recent card's poster showed as a broken image, cause not yet known; chart and phone still to see)
- [ ] 1.5 `ruff`, `ty`, `pytest`; deploy

## Decision log

| Decision | Because | See |
|---|---|---|
| Waiting on you holds at most 5 rows, one per clip: a trim proposal on offer, else a failed edit, else a clip captured in the last 7 days that was DMed and not posted | Most clips are never posted on purpose, so an unbounded list would be the whole library | 1.3 |
| Only the not-posted row has a Post button; trim and retry link to the clip page | Their handlers are built around the DM card's message, and the clip page already has them | 1.3 |
| A refused Home Post is only logged | The Home tab has no channel for an ephemeral reply, and the viewer is the owner by construction | 1.3 |
| Recent-clip posters are an `image_url` to `/s/poster/{id}`, a poster-only signed link minted on each open and valid for a day (`public_embed.poster_url`) | A bot-private `slack_file` showed as a broken image in the tab (live check 2026-11-13); the tab is re-rendered on every open, so a short link is enough; with the public embed off the cards have no poster | 1.3 |
