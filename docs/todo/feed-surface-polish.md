---
status: develop
created: 2026-09-27
updated: 2026-09-27
impact: med
effort: low
risk: low
depends_on: []
related: []
---

# Feed surface polish

A small pass on the live feed and co-op player: show a fallback title as just the capture time, drop the AI mark on tags, give truncated card titles a hover tooltip, restyle the date fields as inputs, match search/date focus to the chip ring, and tuck layout and nudge behind a disclosure. Waiting co-op tiles show that angle's existing thumbnail instead of a black box.

## Why

- **Why it matters**: the feed is the daily surface. Fallback titles repeat the game the thumbnail already names, every tag carries an "AI" chip, truncated titles can't be read, and the co-op player leads with sync calibration.
- **Why now**: design review of the live app on 2026-09-27. Devon accepted this slice and rejected the rest (below).
- **Settled**: filename-stem titles ("Battlefield 6 2026.06.02 - ….DVR-share") stay. That is detection failing to title the clip, not a display bug. This slice only shortens the intentional fallback `"{game} · {Mon DD, HH:MM}"` from `clip_title` in `export_slack.py`.
- **Settled**: the strip lives in Python beside `clip_title`, as `display_title`, and the serializers add a `display_title` field. The stored `title` and Slack copy stay the full string. A frontend regex was rejected: there is no frontend test runner, and `CoopClip` has no `game`, so the client cannot strip sibling titles itself. `buildTiles` copies `display_title ?? title` into the existing `SyncTile.title`. The tile type does not grow a second title field.
- **Settled**: strip only when `title` equals `clip_title` for this clip under the current game name or one of `Game.aliases`, the match starts with `"{that name} · "` (U+00B7), and the remainder full-matches `^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{2}, \d{2}:\d{2}$`. `%d` is zero-padded (`Aug 04`), probed 2026-09-27 on C.UTF-8. Equality is the provenance: the worker stores that exact string when `title` is null (`worker.py`), and a later rename keeps the old name on `aliases` (`seed.reconcile_games`) without rewriting titles. A saved title that only looks like the pattern is left alone. No game name returns the title unchanged. A name that itself contains ` · ` still works, because the prefix is the whole name.
- **Settled**: drop the AI badge and do not replace it. User tags and detection tags render as the same pill. Color is not a substitute. In the combined row, a detection tag whose text matches a user tag after trim and case-fold is omitted, so the same word does not appear twice. In edit mode, user tags stay removable and detection tags stay read-only (`TagsRow` is called with the user list empty, so the omission does not hide a detection tag there). The comments that say the badge is what distinguishes the two lists are rewritten in the same edit.
- **Settled**: the edit field, download name, share title, and aria-labels keep the stored `title`. Opening Edit on a shortened heading shows the full stored title. That is the value being edited.
- **Settled**: date fields stay `<input type="date">`. No "Date" label. They are inputs, not chips, and they sit in the filter row, so their height is the filter-chip 32px. Search stays the large 44px field. Empty text uses `--sc-on-surface-faint` (the browser paints `mm/dd/yyyy` in the input's `color`); a chosen date uses `--sc-on-surface`. Body face, radius sm, `surface-container-high`, padding `0 12px`. Keep `color-scheme: dark`.
- **Settled**: search and date focus use the chip ring — `outline: 2px solid var(--sc-secondary); outline-offset: 2px` on `:focus-visible`. That replaces the border recolor; it does not stack on it. An earlier check thought a click missed `:focus-visible`; the document did not have focus, so neither pseudo matched. Text and date inputs match `:focus-visible` on click when the window is focused. Placeholder contrast is out of this slice. The dialog's accessible name follows the visible heading (`aria-labelledby="clip-detail-title"`); do not add a separate label.
- **Settled**: Featured and Audio stay visible. Layout and Nudge go in one closed `<details>`. There is no accordion component; native `details`/`summary` is the control. The summary reads "Layout & Sync" when a nudge row exists, and "Layout" when it does not (a co-op group whose only playable tile is the anchor). A caret in a fixed box sits after the label, points right when closed and down when open, and does not move the label. The disclosure does not auto-close. An unsaved nudge that survives the viewer closing the panel is accepted at this scale; do not add a dirty badge.
- **Settled**: a waiting tile's poster is that angle's existing `thumbnail_url`. The `<video>` stays at opacity 0 until the window starts — a decoded frame was rejected on 2026-08-31 because a frozen frame looks like the angle is already playing. The still is a different artifact. The `<img>` is a sibling before `.cv__sync-tile__wait`, absolutely filling the tile, `object-fit: contain` like the video (`styles.scss` on `.cv__sync-tile__video`), so the first frame does not jump when the window opens. The wait div keeps `z-index: 1` and, only while the poster is showing, the scrim `color-mix(in srgb, var(--sc-surface-void) 70%, transparent)` already used on `.cv__sync-tag`. "starts m:ss" and the 5→1 countdown stay in that div. No thumbnail, or a failed image, leaves the tile black. A tile that has ended stays black ("clip ended").
- **Settled**: the card tooltip is the native `title` attribute set to the stored title, including when the text is not truncated. Touch has no hover; that limit is accepted. Do not line-clamp the title instead.
- **Settled — not this slice**: contrast on muted/faint text; the long game-name chip on thumbnails; the GAME label's vertical centering when chips wrap.

## Plan

### Phase 1: Titles and tags

- [x] 1.1 `display_title` next to `clip_title` in `export_slack.py`, with the equality-and-alias rule in Why. Tests in `test_export_slack.py` beside `test_clip_title_is_game_plus_local_capture_time`: a fallback strips to the time, including via an alias; a moment title, a filename stem, a game-only title, a lookalike that is not this clip's fallback, a missing game name, and a game name containing ` · ` behave as Why says.
- [x] 1.2 `_clip_dict` and `_coop_dict` add `display_title` and leave `title` unchanged. `Clip` and `CoopClip` in `api.ts` gain optional `display_title`. The card heading and the detail heading (when not editing) render `display_title ?? title`. `buildTiles` copies that same expression into `SyncTile.title` and passes `thumbnail_url` through. Edit input, aria-labels, share, and download keep `title`.
- [x] 1.3 Remove the "AI" badge from `TagsRow.tsx` and delete `.tag-pill__ai-badge`. Omit a detection tag whose text is already in the user tags. Rewrite the comments that describe the badge. Detection tags stay non-removable.
- [x] 1.4 Card heading gets `title={clip.title}` (the stored title).

### Phase 2: Filter inputs

- [x] 2.1 Restyle `.date-range__input` to the filter-row height (32px), radius `--sc-r-sm`, fill `--sc-surface-container-high`, border `--sc-outline`, body face at `0.875rem`, padding `0 var(--sc-sm)`. Empty text is `--sc-on-surface-faint`; a set value is `--sc-on-surface`. Keep `color-scheme: dark`. Leave the From/To `aria-label`s. Do not add a visible Date label.
- [x] 2.2 Replace the border-color highlight on `.search__input:focus` and `.date-range__input:focus` with the chip `:focus-visible` ring.

### Phase 3: Co-op player

- [x] 3.1 Wrap the Layout fieldset and the nudge row in `<details class="cv__sync-more">`, closed by default. Pull Layout out of the Featured/Audio row; those two stay put. Summary uses `.cv__sync-lbl` type, `cursor: pointer`, `list-style: none`, and the chip focus ring. Label "Layout & Sync", or "Layout" when `nudgeTile` is absent. Do not auto-close.
- [x] 3.2 Pass `thumbnail_url` through `SyncTile`. While a tile is inactive and `beforeStart` (this includes the 5→1 countdown; an ended tile is not `beforeStart`), show the image as a sibling before `.cv__sync-tile__wait`, absolutely filling the tile, `object-fit: contain`. The wait div carries the 70% void scrim only while that image is shown. `onError` drops the image. Do not seek the video. Rewrite the 2026-08-31 comment at `styles.scss` so it states the new rule: no video frame is shown; a still plus scrim is the waiting state; ended stays black.

### Check

- [x] 4.1 `uv run pytest -q` from `backend/` (979 passed, then the co-op key-set test after adding `display_title`). `uv run ruff check` and `uv run --with ty ty check` on the Python files touched. `npm run build` in `frontend/`. `test_coop.py` asserted the co-op dict's exact keys, so that set gained `display_title`.

Browser on a local fixture, 2026-09-27: shortened headings, the card `title` attribute is the stored title, Edit shows the stored title, tags are `clutch` and `headshot` with no AI mark and no duplicate, date inputs are 44px on the body face with 12px padding, the disclosure is closed (Layout hidden, Featured visible), the waiting tile's poster is `object-fit: contain` under a 0.7 scrim with the video at opacity 0 and the label "starts 0:10". The teal ring was not pixel-checked: `document.hasFocus()` was false, so focus pseudos did not match. A later headless Chromium click with the window focused did match `:focus-visible` on the date input, which is why the ring uses that pseudo. The countdown and an ended tile were not played. A group with no nudge row was not opened. Date inputs wrap (`flex-wrap`) so the 44px pair does not widen the page at 320px. The waiting label uses `on-surface` while the poster scrim is up. A tz string the host cannot load keeps the stored title.
