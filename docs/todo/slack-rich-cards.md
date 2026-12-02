---
status: develop
created: 2026-11-13
updated: 2026-11-28
impact: high
effort: med
risk: low
depends_on: []
related: [slack-weekly-recap, slack-app-home, slack-work-objects]
---

# Slack rich cards

Rebuild the owner DM card and the game-channel post with Slack's 2026 Block Kit blocks (card block, event timeline, co-op angles). Pasted-link unfurls moved to [slack-work-objects](slack-work-objects.md), whose Work Object card replaces a blocks unfurl.

## Why

- **Why it matters**: before this work the bot's Block Kit was text only (sections, context, one actions row; channel posts were an `initial_comment` with no blocks), while the data for a much better card was already stored and unused in Slack: verdict `segments` and `tags`, the peak-moment poster, HUD kill and banner events, co-op group copy.
- **Why now**: Slack shipped `card` (2026-04), `data_table` (2026-05-20) and `data_visualization` (2026-06-16), and every card builder written here is reused by [slack-weekly-recap](slack-weekly-recap.md) and [slack-app-home](slack-app-home.md).

## Key decisions

- Code builds every block from stored columns; no LLM writes Block Kit, because every working agent-UI project (OpenClaw, assistant-ui, json-render) has the model fill a fixed format and code render it.
- Our Block Kit cards carry no poster in the DM or in channels, because a bot-private `slack_file` showed as a broken image in a `card` hero (live check 2026-11-13) and the clip's video sits right above the card. A poster reaches Slack two other ways: as the Work Object's `preview` (a `slack_file`, which does render) and, on the Home tab, as an `image_url` to the poster-only signed link `/s/poster/{id}`.
- The inline video upload stays (D11); the card sits beside it, it doesn't replace it.
- Cards and Work Objects coexist: one message can carry our blocks and a Work Object entity (spike 2026-11-13), so this card stays the DM's main surface.

## Context

- All Slack code is `export_slack.py`: `build_dm_card`, `_render_dm_card`, `refresh_dm_card`, `_post_solo_to_channel`, `_post_group_to_channel`, `build_channel_blocks`; `build_app` registers the actions, the modal view and the events.
- Every new surface applies the publish gate (`is_published`, `coop.group_of(published_only=True)`).
- HUD events cover BF6 English clips only (52 of 361 clips on 2026-11-13), and `icon_class` is unreliable ([hud-weapon-icon-class](hud-weapon-icon-class.md)), so the timeline falls back to verdict `segments`.

## Plan

### Phase 0: Render check

- [x] 0.1 `blocks.validate` and one test DM with `header`, `card`, `data_visualization` (line), `data_table` and `context` (2026-11-13: all valid, sent `ok`; `data_table` needs `caption`, and its `rows` are arrays of cells with the header as row 0)
- [x] 0.2 Owner checked the test DM (2026-11-13): card, line chart with legend and axis labels, and `data_table` (with Slack's search / expand / overflow controls) all render natively; the line chart is smoothed between points

### Phase 1: DM card

- [x] 1.1 Upload the poster once per clip as a Slack file and keep its id in `clips.slack_poster_json` (`ensure_poster_file`); it now feeds only the Work Object preview
- [x] 1.2 Card block: title, verdict line, caption (no poster hero, see Key decisions); keep the existing buttons and action_ids unchanged
- [x] 1.3 Moment timeline from HUD kills and banners, falling back to `segments` (a `context`/`rich_text` row, ≤ 10 items)
- [x] 1.4 Co-op angle list when the clip has a published group
- [x] 1.5 A meaningful top-level `text` on every post and update, because `chat.update` with blocks still uses `text` for notifications
- [x] 1.6 Validate built blocks in tests against the documented limits (plus an opt-in live `blocks.validate` test behind `SQUADCAM_SLACK_VALIDATE_TOKEN`: 8 representative views valid, 2026-11-13); at runtime, on `invalid_blocks` resend the current text-only card and log the pointer (`_card_call`)

### Phase 2: Channel post

- [x] 2.1 Follow the lead video with a block message (poster card, title, moment line, co-op angles, Watch link) instead of the bare `initial_comment`, keeping inline video per D11 (`build_channel_card`, `_post_card_under_video`)
- [x] 2.2 Same for the shared channel sends

### Phase 3: Ship

- [x] 3.1 `uv run ruff check`, `uv run ty check`, `uv run pytest -q` from `backend/` (2026-11-13: clean, 1735 passed, and 12 DM and channel views valid on live `blocks.validate`)
- [ ] 3.2 Deploy (`git pull --ff-only && dcub` on the server), then check one real clip's DM card and channel post (2026-11-13, deployed: clip 365's channel post showed the video, then the card with hero, timeline and Watch link under it, and the hero rendered for a second member; the DM card is still to see. A bare video upload returns no share ts, so `exports.channel_message_ts` is now NULL for new posts; nothing reads it)

## Open questions

- How the DM delivers the video: the inline upload stays for now (D11), but the Work Object side panel also plays it; pick once [slack-work-objects](slack-work-objects.md) ships.

## Decision log

| Decision | Because | See |
|---|---|---|
| Poster file id lives on `clips.slack_poster_json` as `{file_id, mtime_ns, size}` | Work Object previews reuse it, and the stat makes a recut poster re-upload; the superseded file is left in Slack because older messages still reference it | 1.1 |
| An over-long title is shortened in the card; an over-long caption or reason moves below it as a section | `card` caps title and subtitle at 150 chars and body and subtext at 200, and a card with no title reads as broken | 1.2 |
| Timeline times are on the served video's clock | While an edited copy is live the owner watches the copy, so items shift by the head cut and drop outside the kept span | 1.3 |
| Over 10 timeline items: banners first, then an even spread of the rest | A banner is the stakes line, and a spread keeps the clip's arc instead of its first seconds | 1.3 |
| A channel card that fails under a posted video falls back to the old caption as a plain message, and the export stays POSTED | The video already went, so a card error must not leave it untitled or flip the post to FAILED | 2.1 |
| The channel card never carries the verdict line | Confidence and the reason are the owner's decision aid, DM-only | 2.1 |
| Link unfurls moved to slack-work-objects; old Phase 3 (unfurls) dropped and Phase 4 (Ship) renumbered to 3 | The Work Object card and embed proved out in the spike and do more than a blocks unfurl | [slack-work-objects](slack-work-objects.md) |

## Rejected ideas

| Idea | Why rejected |
|---|---|
| OpenGraph meta for Slack's crawler (PRD R12 G1) | Needs public links, which are delayed; a bot-built unfurl needs no public exposure |
| `video` block instead of upload | Needs an embeddable player URL that Slack checks for a 2xx, which a tailnet URL can't serve |

## Reference

- Blocks: https://docs.slack.dev/reference/block-kit/blocks/card-block, …/data-visualization-block, …/data-table-block; `blocks.validate`: https://docs.slack.dev/reference/methods/blocks.validate
