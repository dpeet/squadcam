# Click-through and visual testing

Two automated checks stand in for clicking through the UI by hand. Both run on the server against the dev harness:

- **Click-through suite** (`frontend/e2e/`, `npm run e2e`): Playwright Test drives every Base UI surface and asserts behavior (focus, keyboard, selection, filtering, navigation). Run it after any frontend change or dependency bump.
- **Visual comparison** (`scripts/ui-compare.sh <old-ref>`): screenshots the same UI states from two git refs and pixel-diffs them. Run it after any change that could alter how the UI looks, because the suite checks behavior, not looks. Base UI ships unstyled and our SCSS does all the styling, yet a version bump can still move a popup (Positioner), add a wrapper element, or change inline styles.

## Upgrade routine

1. `scripts/dev-harness.sh` from the repo root (Vite :5180 → backend :8001 on a fresh `.backup` copy of the prod DB).
2. From `frontend/`: `npm run e2e`; every test passes.
3. For any dependency that renders or styles UI (`@base-ui/react`, React, Vite, sass, fonts, and their kin) or any SCSS change: commit, then `scripts/ui-compare.sh HEAD~1` (or the pre-change commit). Exit 0 = no visual change. Exit 1 lists the screenshots that differ and writes red-marked copies to `dev/ui-compare/<stamp>/diff/`; open them and decide whether each change is intended.
4. Stop the harness: `tmux kill-session -t squadcam-dev`, then `fuser -k 8001/tcp` if the backend lingers.

## Click-through suite

`npm run e2e` type-checks `e2e/` and `visual-compare/` (`tsc -p e2e`), then runs headless Chromium one test at a time (`workers: 1`, because every test shares one backend and DB copy). It reuses the running harness and fails fast with "start scripts/dev-harness.sh" when it is down, because the harness owns the DB copy and ports. `SQUADCAM_E2E_BASE_URL` points it elsewhere. A failure keeps a trace: `npx playwright show-trace test-results/<test>/trace.zip`.

Coverage (add a row when you add a spec):

| Surface (Base UI part) | Spec | Checked |
|---|---|---|
| Clip dialog (Dialog) | `clip-dialog`, `clip-deep-link` | opens from a card; Tab stays inside; Escape closes, clears `?clip=`, returns focus to the card; `?clip=<id>` reopens it; "Open full page" goes to `/clip/<id>` |
| Download menu (Menu) | `clip-dialog` | opens from the player; two items with rendition/original links; ArrowDown focuses the first; Escape closes only the menu |
| Game chips (Toggle) | `game-filter-chip` | press narrows the feed to that game; second press clears |
| Search (Input) | `search-clips` | a title finds its card; no match shows "No clips match those filters." |
| Edit form (Input) + discard guard | `clip-edit` | fields take input; Enter adds a tag chip; Escape with unsaved edits asks "Discard your unsaved edits?" and declining keeps them; Cancel discards |
| Co-op player (ToggleGroup) | `synced-player` | Featured video and Audio source keep exactly one selected and never empty; arrows move focus; exactly one tile unmuted |
| Auto editor lines (clip page) | `auto-edit` | an edited clip shows its trimmed line and exactly one enabled Undo trim, plus Trim / Keep whole while a proposal is pending; never clicks them; skips unless the DB holds an auto-edited clip (seed one with `SQUADCAM_DEV_AUTO_EDIT=1` and the scratch-root pair) |

Outside the suite: actions that write or call Slack (Save, Delete, Post to Slack, Send to the shared channel (`SQUADCAM_SLACK_BROS_LABEL`), the reanalyze Send box); Copy link and Share (clipboard and share sheet don't run headless); video playback and fullscreen. The Tags popover (Popover + Checkbox) renders only when some clip has user tags, which live data lacks, so the visual comparison covers it after seeding tags (below).

Playwright's test agents (`npx playwright init-agents --loop=claude|codex`) can draft specs from a written plan, and some of these specs started that way. They stay uncommitted because the plan has to carry the app knowledge anyway (co-op exclusion, shared name prefixes), the generator does not run its own output, and its drafts needed hand fixes. Commit them once the suite passes ~15 specs or Codex should maintain it.

## Visual comparison

`scripts/ui-compare.sh <old-ref> [new-ref=HEAD]` needs the harness backend on :8001. It `git archive`s each ref's `frontend/` into `dev/ui-compare/<stamp>/{old,new}` (gitignored), runs `npm ci` in each, serves them with Vite on :5181 and :5182 against that one backend, captures the states in `frontend/visual-compare/capture.spec.ts` at 1280 and 375 px, and diffs them with `scripts/ui_compare_diff.py`. It compares two refs instead of stored baselines because both builds read the same data at the same moment, while baselines would go stale as clips arrive daily.

States captured: feed, Tags popover open and with a box checked, game chip on, by-game layout, clip dialog, download menu, edit form, full clip page, co-op player; a step whose control is absent at that width (Tags and game chips on mobile) is skipped in both builds. Capture hides transitions and the seek bar's buffered fill (`.vbuf`), and the diff ignores channel differences of 16/255 or less, because animation frames, buffering progress, and font anti-aliasing vary run to run.

To include the Tags popover, tag a clip in the harness copy first and clear it after (the copy is disposable; this never touches prod):

```bash
curl -s -X PATCH -H 'Content-Type: application/json' -d '{"tags":["e2e-sample","clutch"]}' http://localhost:8001/api/clips/<id>
scripts/ui-compare.sh HEAD~1
curl -s -X PATCH -H 'Content-Type: application/json' -d '{"tags":[]}' http://localhost:8001/api/clips/<id>
```

## Exploring the UI before writing a test

Drive the real page with Playwright's agent CLI, which ships inside `@playwright/test`: `npx playwright cli -s=kf open --config=<file> http://localhost:5180/`, then `snapshot`, `click '<locator>'`, `press Escape`, `eval '<js>'`, `close`. The `--config` file holds `{"browser":{"browserName":"chromium"}}`, because the CLI defaults to the Chrome channel, which the server lacks. Snapshots land in `frontend/.playwright-cli/` (gitignored). In zsh, wrap it in a function (`pc() { npx playwright cli -s=kf "$@"; }`), because a `$VAR` holding the whole command does not word-split.

## Writing tests

- **Keep every test read-only**, because the DB is a prod copy and the backend is real. Opening Edit and pressing Cancel is fine; any control that saves, deletes, or posts stays unclicked. A test that needs a write uses the harness's paired `SQUADCAM_DEV_RESILIO_ROOT`/`SQUADCAM_DEV_MEDIA_ROOT` scratch roots (see AGENTS.md).
- **Assert structure, not rows**, because data changes daily: take "the first single-angle card" and read its title from the page. Single-angle cards match `^Play (?!.*angles of this moment)`; co-op cards open the synced player.
- **Locate by role and label** (`getByRole`, `getByLabel`); the app has aria labels throughout and no `data-testid`. Add `exact: true` or a regex where names share a prefix ("Play Flying Ace" matches five cards). Read text with `textContent`, because `innerText` returns CSS-uppercased headings ("FLYING ACE").
- **Wait with web-first `expect(...)` assertions**, which retry until the UI settles, because fixed `waitForTimeout` sleeps are the top cause of flaky agent-written suites.
- **Diagnose a failure before editing the test**, because a failure after an upgrade is the suite doing its job. Change an assertion only when the behavior change is intended, and keep assertions you did not write. A library bump can change an accessible name with no visual change (Base UI 1.9 renamed the download menu from "Download" to "Download clip" by dropping an `aria-labelledby`), so compare the element's aria attributes across refs before calling a role+name failure a regression.
- **Prove a new test can fail**: break the behavior it guards, watch it fail, revert. Known breaks: `finalFocus={false}` on the clip dialog; `game: undefined` in App's feed fetch; `if (false && !window.confirm(…))` in ClipModal's close guard; `if (false)` for SyncedPlayer's empty-selection guard. Copy the file aside and restore that copy, and only mutate files `git status` shows clean, because Vite hot-reloads the shared working tree and a restore can overwrite another session's edits.
