---
status: develop
created: 2026-11-13
updated: 2026-11-28
impact: med
effort: med
risk: low
depends_on: []
related: [slack-rich-cards, slack-app-home]
---

# Slack Work Objects and embeds

Turn Squadcam clip links and bot posts into Slack Work Objects: a Slack-rendered clip card that opens a side panel (the "flexpane") embedding the clip page itself, player included.

## Why

- **Why it matters**: the clip card (title, description, poster, fields) works for everyone in Slack, and for a viewer on the tailnet the side panel opens the full clip page (video, tags, co-op rail, Post / the shared channel / note box) one click from any message that mentions the clip; on the trusted home LAN it plays the clip but its identity-bound actions fail. With the signed public embed on (Phase 2), the panel shows its view-only page instead.
- **Why now**: the 2026-11-13 spike proved every piece works on our Free workspace over Socket Mode, so it left production code to write, not unknowns.

## Key decisions

- Inline video uploads stay the clan's way to watch in Slack (D11), because most of the clan isn't on the tailnet, and the embed loads only where Caddy lets the viewer in: the tailnet and the trusted home LAN; everyone else, the owner on cellular included, gets Caddy's 403 unless the signed public embed (Phase 2) is on.
- Off-tailnet clan members get the embed through a public, signed, short-lived route under Caddy's existing `/s/*` path (option b; Devon, 2026-11-13), because the panel should play for the whole clan and an hour of reachability per signed link is obscure enough. The bot mints the link per click in `entity_details_requested`, so only a workspace member who clicked receives one.
- The tailnet embed of `/clip/{id}` ships first, because its handler is what shows whether Slack asks per viewer; if Slack caches one viewer's `preview_url` for others, fall back to PRD R12 permanent share links.
- Work Objects complement the rich cards: a message can carry Block Kit blocks and a Work Object together, so they ride on the channel card message; the owner DM carries none (1.3).
- The Work Object unfurl replaces the classic `chat.unfurl` blocks unfurl that [slack-rich-cards](slack-rich-cards.md) used to plan (its unfurl phase was dropped).

## Context

- Flow: `link_shared` → `chat.unfurl` with `metadata.entities[]` (`entity_type: slack#/entities/content_item`, `external_ref.id` = clip id, `full_size_preview: {is_supported: true, mime_type: application/vnd.slack-embed}`) → a click fires `entity_details_requested` → `entity.presentDetails` with the same entity plus `preview_url`. A bot post carries the entity as `chat.postMessage` `metadata`.
- Card fields: `attributes.title`, `display_id`, `display_type`, `product_name`; `fields.description`, `created_by` (Slack user or text), `preview` (a `slack_file` id, because Slack can't fetch from the server); `custom_fields` for game and length; `actions.primary_actions` (≤ 2, a `url` button or an action_id).
- The live clan Slack bot manifest already carries everything this needs (`rich_previews`, the `killfeed.example.com` and `squadcam.example.com` unfurl domains, the three events): [slack-app-manifest.yaml](../reference/slack-app-manifest.yaml).
- Inside the embed on the trusted LAN, `/api/me` and `/api/clips/{id}/edit-requests/latest` return 401 (no identity header), while `/api/clips/{id}`, the thumbnail and the rendition return 200 for a published clip because they check `is_published` but not identity, so the clip plays but identity-bound actions can't work there.

## Plan

### Phase 0: Spike

- [x] 0.1 Work Object card from `chat.postMessage` metadata and from a pasted link, side panel on click, on the Free workspace (2026-11-13: all worked)
- [x] 0.2 Embed of `/clip/{id}`: loads with the player on the tailnet desktop and on the owner's phone on home Wi-Fi (trusted LAN); the mobile panel has Preview / Details / Conversations tabs and a "Squadcam Actions" sheet

### Phase 1: Card, side panel and embed

- [x] 1.1 (code and tests 2026-11-13; live unfurl is checked in 1.6) `@app.event("link_shared")`: parse `/clip/{id}` and `?clip={id}`, apply the publish gate, `chat.unfurl` with the entity (poster uploaded once and its file id reused, shared with [slack-rich-cards](slack-rich-cards.md) 1.1)
- [x] 1.2 `@app.event("entity_details_requested")` → `entity.presentDetails` with `preview_url` = `{base}/clip/{id}` (`present_clip_details`; a refresh fires the same event). It logs the requesting user on every call, for 1.6's per-viewer check
- [x] 1.3 Attach the entity to the card message of the game-channel post and the shared-channel send, one per published angle; the owner DM gets none
- [x] 1.4 Work Object actions: "Watch in Squadcam" (`url`) and, on an unfurled link while the clip isn't posted, an owner-checked Post (`kf_entity_post` → `post_and_refresh`); its payload shape is unconfirmed until 1.6
- [ ] 1.5 Keep `allow_same_origin: true` in the manifest; if a future response adds a CSP or `X-Frame-Options`, it must allow the Slack origins listed in the docs, or the embed breaks
- [ ] 1.6 `ruff`, `ty`, `pytest`; deploy; paste a fresh clip link and open it on desktop and phone; confirm from the log that a second viewer's click fires its own `entity_details_requested` (2026-11-13, deployed: unfurl card with poster and Post, the desktop side panel with the player, and per-viewer requests all confirmed; still to see: the phone panel, a click on Watch, and a click on the unfurl's Post, whose payload shape is unconfirmed)

### Phase 2: Signed public embed

- [x] 2.1 (`public_embed.py`) `GET /s/embed/{clip_id}` plus its rendition and poster, HMAC-signed over clip id and expiry with a server secret (no table), published clips only, behind `SQUADCAM_PUBLIC_EMBED_ENABLED` (default off, 404 when off)
- [x] 2.2 A server-rendered view-only page: player, title, caption; no API, no co-op rail, no actions, no identity; `noindex`, and a CSP `frame-ancestors` limited to Slack's origins
- [x] 2.3 `present_clip_details` mints a per-click signed `preview_url` when the flag is on (`public_embed.embed_url`); each public page view and video start logs the clip id and client IP
- [ ] 2.4 Set `SQUADCAM_PUBLIC_EMBED_ENABLED=true` and a 32+ char `SQUADCAM_PUBLIC_EMBED_SECRET` in the root `.env`, deploy, live check off the tailnet (phone on cellular), then decide the expiry (`SQUADCAM_PUBLIC_EMBED_TTL_S`, default 3600)

## Open questions

- Should a channel post drop the inline video and be the Work Object alone, once the signed embed has worked on phones and cellular for a while? It would reverse D11: every view would stream from the server instead of Slack, and nothing plays without a click (raised by Devon, 2026-11-13).

- Should identity-bound buttons on the clip page hide themselves when `/api/me` is 401, since they can't work inside a trusted-LAN embed?

## Decision log

| Decision | Because | See |
|---|---|---|
| The owner DM carries no Work Object | It would show the clip a third time beside the inline video and the card | 1.3 |
| The Work Object never shows confidence or the verdict's reason | The verdict is the owner's DM-only decision aid; the spike's card showed it | 1.1 |
| A card message that fails with entity metadata is retried once without it | An entity problem must never cost the card; `blocks.validate` can't check entities (it rejects a message carrying `metadata`), so only a live post proves the shape | 1.3 |
| Phase 2 (signed public embed) added after the embed-access decision | Option b chosen; Caddy's public `/s/*` handler already exists (crowdsec-protected, identity headers stripped), so it needs no Caddy change | Key decisions |
| Every refusal under `/s/` is the same bare 404, and the signature is checked before the DB | The route must not tell a stranger which clip ids exist | 2.1 |
| The public page is server-rendered HTML with no script | It needs no API and no frontend build, and its CSP can be `default-src 'none'` | 2.2 |
| `frame-ancestors` lists `*.slack.com`, `*.slack-gov.com`, `*.slack-mcps.com` and `slack-mcps-host.com` | Slack's embed docs say the embed fails to load if any is missing; the last is for mobile | 2.2 |
| Slack fires `entity_details_requested` for every viewer's click | Three different users' clicks on clip 365's card each logged their own request (2026-11-13), so a per-click signed `preview_url` reaches only the viewer who clicked | 1.6 |
| A viewer Caddy refuses sees a bare "Forbidden" in the panel | Sam on a work VPN, 2026-11-13; Phase 2's signed embed is the fix | 1.6 |
| With a Work Object attached, the channel message above it is only the title line, timeline and angles | The full card under the video showed the poster three times and the caption twice (live check 2026-11-13); the full card remains the retry when Slack rejects the entity | 1.3 |
| Entity type `content_item` | It has `description`, `created_by` and a `preview` image field, while `item` has only custom fields | Context |
| Adding or removing an unfurl domain needs a reinstall | Slack's docs, and the spike: no `link_shared` arrived until the reinstall | 0.1 |
| A URL the bot already posted as an entity renders as a link chip, not a new card | Observed in the spike: clip 366's URL pasted after Lab A showed as a chip, with no `link_shared` | 0.1 |

## Rejected ideas

| Idea | Why rejected |
|---|---|
| Tailnet-only embed as the end state (option a) | Most of the clan is off the tailnet, and the owner wants the panel to play for them; it ships first only as the step that proves per-viewer requests |
| A public page that plays only the rendition, crowdsec-protected (option c) | Clip ids are sequential, so the whole published library would be enumerable, and crowdsec doesn't stop a patient client; done properly it needs a random per-clip token, which is PRD R12 |
| A separate test Slack app | Took a Free-plan app slot; the live app in a short maintenance window was simpler at our volume |

## Reference

- Unfurls: https://docs.slack.dev/messaging/unfurling-links-in-messages/ (adding a domain needs a reinstall); Socket Mode prior art: https://github.com/jonathanjma/ed-preview-bot
- Spike bot (gitignored, the server only): `dev/slack_lab.py` holds the working `entity()`, `link_shared`, `entity_details_requested` and `app_home_opened` handlers
- https://docs.slack.dev/messaging/work-objects-overview, …/work-objects-implementation, …/work-objects-embeds
