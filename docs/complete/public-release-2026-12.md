---
status: complete
created: 2026-12-01
updated: 2026-12-02
impact: med
effort: med
risk: med
depends_on: []
related:
  - docs/todo/rename-to-squadcam.md
  - docs/todo/hud-vision-suite-llm-bench.md
---

# Public Release

Made this repo publishable as a public GitHub example of an AI side project people really use. Clean it in place (pseudonyms, generic infra, runtime values in config), move it to a new public repo with a fresh initial commit, and keep working there in public.

## Why

- **Why it matters**: Squadcam is a working VLM + ASR + OCR pipeline with a precision-first human label loop, used for real. The live DB has 370 published clips, 58 game-channel posts and 16 the shared channel sends from 2 players, 2026-08-22 to 2026-11-28. The agent-driven workflow (`AGENTS.md`, todos, decision records) is part of what it shows.
- **Why now**: a trial scrub of a throwaway clone (2026-12-01) showed the code side is mostly mechanical: ruff, ty and the build stayed clean, and 3 tests failed. What remains is hand work on OCR fragments, infrastructure prose and docs. History holds no real secrets: no `.env`, DB or media blob was ever committed, and the token-shaped strings are test fakes.

## Key decisions

- **Clean in place, then publish fresh.** Work in public on a new repo with a fresh initial commit, because the old history keeps every real name in 326 commits, and a squash or force-push leaves old commits fetchable by SHA.
- **Pseudonyms for everyone except the owner's identity.** The owner's name, `dpeet` and email stay, because they are the GitHub identity anyway. The owner's gamertag must not appear. Strangers' gamertags in test fixtures stay. The real-to-pseudonym key lives only in gitignored `dev/public-release/`, never in a tracked file, this todo included.
- **Generic infrastructure.** No tailnet name, GPU-box hostname, institution names, server name, data-pool paths or model-server product names in tracked files. `RG` stays as an opaque acronym, because it is in env var names.
- **Runtime values move to the gitignored `.env` before the scrub.** That covers the roster as JSON, Slack ids, hosts, paths and labels. A scrubbed `seed.py` deployed to prod would insert pseudonymous users with fake Slack ids, and a scrubbed legacy link host would silently stop unfurls.
- **Local hooks are the real gate, not CI.** CI on a public repo only sees a leak after it is already public. The hooks scan content, paths, commit messages and changed media before anything leaves the server. The full denylist, including credential values, stays local and outside the repo, and every scan fails closed when that list is missing or stale. Agents re-add private names constantly: 35 of the last 50 commits added 209 such lines outside `bench-results/`.

| Phase | Scope | Status |
|-------|-------|--------|
| 1 | Runtime values into config | Done (deployed 2026-12-01) |
| 2 | Denylist, scanner and scrub in place | Done |
| 3 | Enable the guard; private ops overlay | Done |
| 4 | Public-facing content (README, LICENSE, results) | Done |
| 5 | Cutover to the public repo | Done (public 2026-12-02) |

## Decisions (owner, 2026-12-01)

- **D1 Infra:** describe it generically.
- **D2 People:** pseudonyms; strangers' gamertags stay in fixtures.
- **D3 Workflow:** it ships publicly (`AGENTS.md`, `docs/todo/`, `docs/complete/`).
- **D4 License:** MIT.
- **D5 Cutover:**
  1. Rename the private repo to `squadcam-archive`.
  2. Create the public `dpeet/squadcam`.
  3. Archive the old repo only once the public one is verified.

  The server checkout, the prod compose dir, is the only clone.
- **D6 Identity:** the owner's name, `dpeet` and email may stay; the owner's gamertag must not appear.
- **D7 Residual terms:**
  - The shared-channel send's internal key and label move to config, with a data migration.
  - `RG` stays.
  - The server name, data-pool paths and model-server name leave tracked files.
  - Gitignored data (raw bench outputs) stays local.

## Plan

### Phase 1: Runtime Values Into Config

- [x] 1.0 Push the commits that exist only locally to the private repo (owner's go), and confirm `git status -sb` shows nothing ahead. This happens before any hook exists, because a pre-push hook would block these commits, which contain real names.
- [x] 1.1 Replace `seed.py`'s `_USERS`, `_GAMERTAGS` and each game's `slack_channel` with a `SQUADCAM_ROSTER` setting, JSON in the root `.env`.
  - **Default:** `None`, which means seed only the games and log a WARNING.
  - **Validation before any write:** required fields, unique logins and gamertags, every `_GAMERTAGS` owner present, and no example ids (`UEXAMPLE…`, `@example`). On any error the app fails startup with a clear message, because `seed()` matches users by gamertag and inserts what it doesn't find, `users.login` is unique, and existing rows are never reconciled.
  - `.env.example` documents the shape with obviously fake values.

  The real roster keeps the real `resilio_folder` values (the PC hostnames), because the stored `original_path`s contain them. `reconcile_games` (shared with `backfill_games`) keeps reading game names and aliases from code; only `slack_channel` moves.
- [x] 1.2 `docker-compose.yml`:
  - Replace the literal data root and render gid with `${SQUADCAM_DATA_ROOT:?…}` and `${SQUADCAM_RENDER_GID:?…}`. Compose substitutes an empty string for an unset variable and only warns, which would start prod on a new empty DB (reproduced with `docker compose config`, 2026-12-01).
  - Switch the bind to long syntax with `bind.create_host_path: false`, so a mistyped root fails instead of creating an empty directory.
  - The value is the exact host path stored in the DB, and the bind keeps identical text on both sides.
  - Keep the compose comment's safety-fallback reasoning; `:?` plus `create_host_path: false` now provide it.
- [x] 1.3 Settings or env in place of literals, each with its own variable because their shapes differ:
  - `export_slack.LEGACY_LINK_HOST` → `SQUADCAM_SLACK_LEGACY_LINK_HOSTS`
  - Vite `allowedHosts` → `SQUADCAM_DEV_ALLOWED_HOSTS`, read with Vite's `loadEnv` from the repo root, because `process.env` doesn't see `.env`
  - `dev-harness.sh` dev identity → a new `SQUADCAM_DEV_HARNESS_USER`, which the harness passes to its own backend as `SQUADCAM_DEV_USER`. Never put `SQUADCAM_DEV_USER` in `.env`: compose would hand it to prod, which then accepts header-less requests as that user (`config.py` `dev_user`: "Leave unset in prod").
  - `dev-harness.sh` `TAILNET_HOST` → env
  - the bench scripts' router base (`…/v1`) → `SQUADCAM_DGX_BASE_URL`
  - `rg-preflight-watch.sh`'s overview URL (a different path) → its own `RG_OVERVIEW_URL`, already its override, with no default
  - the read-only DB path in `bench_detection_tuning.py` → env
- [x] 1.4 The safety guards take their root from the real `.env`'s `SQUADCAM_DATA_ROOT`, read as a file, because conftest switches the `.env` off for Settings. That covers `conftest.py` `PROD_ROOT` and `dev-harness.sh`'s `LIVE_*` paths.
  - Rewrite `test_isolation.py`'s probes (`f"{PROD_ROOT}/killfeed/…"`) relative to that root, and update `test_dev_harness.py`.
  - No `.env` (a public checkout) means no guard. A `.env` without the key means refuse to run.
  - On the server, confirm `test_isolation.py` still refuses a write under the live root.
- [x] 1.5 Make the shared-channel send generic in code:
  - `BROS_TARGET` becomes `slack:bros`.
  - Every `BROS_LABEL` use (the button text, status lines, the "isn't set up", "already sent" and "sent" messages), the `app.py` send route's error and log strings, and the frontend copy (`ClipDetail.tsx` and the components that pass the label down) read a `SQUADCAM_SLACK_BROS_LABEL` setting served through `/api/me`. Its generic default ("the shared channel") is never `None`.
  - Inventory every `shared channel` hit (99 after the trial scrub) and update the SQL in `AGENTS.md` and `docs/reference/clip-history.md`, `docs/manifest/ARCHITECTURE.md`, the `models.py` comments, and `test_export_bros.py`.

  Old DM buttons are unaffected: their action id is `kf_send_bros`, and their value holds only `clip_id` and filename.
- [x] 1.6 Before deploying, fill in the new keys in the server's `.env`: `SQUADCAM_ROSTER`, `SQUADCAM_DATA_ROOT`, `SQUADCAM_RENDER_GID`, `SQUADCAM_SLACK_BROS_LABEL`, `SQUADCAM_SLACK_LEGACY_LINK_HOSTS`, `SQUADCAM_DEV_HARNESS_USER`. Then rehearse: run `scripts/dev-harness.sh` against a fresh `.backup` copy with the new roster, start it twice, and check `users`, `gamertags` and the games' `slack_channel` are unchanged.
- [x] 1.7 Deploy with the one-off key migration, per AGENTS.md's live-DB rule. The SQL lives in gitignored `dev/` beside its reverse, because a permanent startup UPDATE would put the old literal back into tracked code.
  1. `docker compose build` (from a clean tree)
  2. `docker compose down`
  3. `.backup`
  4. `UPDATE exports SET target='slack:bros' WHERE target='slack:bros'` (16 rows today, all POSTED)
  5. `docker compose up -d`

  Rolling the image back needs the reverse UPDATE, or the 16 sent clips offer "Send" again.
- [x] 1.8 Checks:
  - From `backend/`: `uv run ruff check` and `uv run ty check` on touched files, then `uv run pytest -q`.
  - From `frontend/`: `npm run build`.
  - After deploy, inside the container: `ls` one stored `original_path`, count clips (370 or more), and check `users` = 2 with no roster WARNING, and `SQUADCAM_DEV_USER` absent from the container's environment.
  - Confirm DMs, unfurls, the shared-channel button's label and sent-state on an already-sent clip, and the dev harness.

### Phase 2: Denylist, Scanner and Scrub in Place

- [x] 2.1 Move this todo's private specifics (the real-to-pseudonym key, real terms, OCR fragment examples, observed counts by term) into gitignored `dev/public-release/PRIVATE.md`, and keep this file in generic terms.
- [x] 2.2 `scripts/build_denylist.py` (stdlib) writes `~/.config/squadcam-public/deny-substr.txt`, `deny-words.txt` and `tags.txt` atomically, only after every source reads successfully. It never drops a term already listed, so rotated or renamed values stay forbidden. It also records a hash of its inputs so the scanner can tell when the lists are stale. Sources:
  - a hand list in `~/.config/squadcam-public/hand.txt`
  - the live DB via `sqlite3 -readonly`: users, logins, Slack ids, gamertags, `resilio_folder`, channel ids
  - the values of secret-like keys in `.env`

  How the lists are built:
  - D6's keep-list (owner name, `dpeet`, email) is excluded.
  - Blank lines are dropped.
  - Short or common words (the institution acronym, the server name) go to the word list, matched with `grep -w`, because a substring match hits `space`.
  - Tag stems go to the substring list.

  Rerun it after any `.env`, roster or channel change.
- [x] 2.3 `scripts/leak_scan.py` (stdlib) scans a tree, staged changes, a commit range or a message for:
  - substring and word hits
  - near-misses of the real tags in added lines (difflib ratio ≥ 0.6 against `tags.txt`), blocking under `backend/tests/` and `bench-results/` and warning elsewhere, because new HUD fixtures carry OCR misreads the exact lists can't know
  - `data:` base64 URIs in added lines
  - any added or modified binary, image, audio or video blob whose content hash is not in tracked `media-allowlist.txt`

  It prints file names, labels and counts, never the term. It exits 1 when the lists are missing, empty or stale against `.env` and the DB, or when git fails.
- [x] 2.4 Update `dev/public-release/scrub.py` (gitignored) for D6 and D7, then run it:
  - Drop the owner-name, `dpeet` and email rules.
  - Add context-aware rules for the server name ("the server"), data-pool paths (`<data root>`) and the model-server name. Check each rewritten path and sentence by hand, because a blind rewrite breaks prose and paths.
  - Keep `kf_*` action ids untouched.
  - Use exact rules everywhere. Run fuzzy tag alignment (same-length pseudonyms, difflib ratio ≥ 0.72) only under `backend/tests/`, because outside tests it rewrote `Bearer` in `openai_client.py`'s auth header and pytest didn't notice.
- [x] 2.5 Untrack raw bench outputs. Ignore `bench-results/**` with negations that keep `*.md` and its directories tracked, then `git rm --cached` the rest. Fix Markdown links into the dropped files, and point the `hud-vision-suite-llm-bench` todo at their local path.
- [x] 2.6 Hand fixes:
  - the 3 `test_hud_timeline.py` tests still failing after the trial
  - the remaining tag fragments 2.3 reports
  - the infrastructure prose 2.3 reports
  - the README's demo section
  - renaming `docs/complete/shared-channel-send-button-2026-10.md` and its links
  - building every fake `AIza…` and `sk-proj-…` key in tests by string concatenation, so GitHub push protection doesn't stop the first push
- [x] 2.7 Checks:
  - ruff, `ty check`, pytest, and `npm ci && npm run build`
  - `leak_scan.py` over the whole tree with zero blocking hits
  - a diff of every non-comment line changed under `backend/src`, `scripts`, `frontend` and compose, to confirm none is a runtime value Phase 1 should have moved
  - `git ls-files -ci --exclude-standard` returns nothing

### Phase 3: Enable the Guard; Private Ops Overlay

The hooks switch on after the scrub, because before it every edit to a line that still holds a real name would be blocked.

- [x] 3.1 Tracked hooks in `scripts/hooks/`, executable, enabled with `git config core.hooksPath scripts/hooks`:
  - **pre-commit:** `leak_scan.py` on staged changes.
  - **commit-msg:** the scan on the message.
  - **pre-push:** read every ref record on stdin. For a new ref (an all-zero remote id), scan `git rev-list <local> --not --remotes`; otherwise scan `<remote>..<local>`. Cover each commit's content, message and the ref names, and fail closed on any git error.

  Test each case on a throwaway repo: an intermediate leaking commit later cleaned up, a leaking merge, a new branch, a message-only leak and a changed image.
- [x] 3.2 A GitHub Action runs `leak_scan.py` over the tree with a CI-only list of identifiers from a repo secret. That list never carries credential values, because a workflow change could expose its secrets, and GitHub push protection already covers credential formats. The Action fails when the secret is empty. It is a backstop only.
- [x] 3.3 Bypass rules:
  - Project `.claude/settings.json` denies `git commit --no-verify`, `git commit -n`, `git push --no-verify` and `-c core.hooksPath`.
  - `AGENTS.md` gains a rule for every agent, Codex included: write people as pseudonyms or roles ("the owner"), never real names, gamertags or hostnames, and never skip or redirect the hooks.
- [x] 3.4 Gitignored `CLAUDE.local.md` (add the `.gitignore` line in the same commit) holds only machine-local facts, such as where the dev harness's scratch lives. It holds no name key, because agents that read real names echo them; the real values stay in `.env`.
- [x] 3.5 Back up `dev/public-release/` (scrub map, `PRIVATE.md`, migration SQL) and `hand.txt` to the private repo `dpeet/squadcam-private-notes`, because they exist only on the server. The generated deny lists stay local, because they hold live credential values; `scripts/build_denylist.py` rebuilds them. A secret gist was rejected because anyone with its URL can read it.
- [x] 3.6 Leak runbook in `docs/reference/`:
  1. Rotate any exposed credential first.
  2. Remove the affected history; a corrective commit alone leaves the leak in an ancestor.
  3. Ask GitHub Support to purge cached views and check forks.

  Disclosure of a personal identifier can't be reliably undone, so the hooks matter more than the runbook.

### Phase 4: Public-Facing Content

- [x] 4.1 A README for strangers:
  - what it does, with a GIF or screenshot from staged or blurred clips (every frame checked, then hashed into `media-allowlist.txt`)
  - `docs/manifest/squadcam-overview.svg` as the architecture picture
  - how AI is used (VLM verdicts, Parakeet ASR, HUD OCR, the router → Gemini → OpenAI fallback, the owner's click as the precision label)
  - how it is built (agent-driven: `AGENTS.md`, todos, decision records)
  - the real usage numbers, and how to run it
- [x] 4.2 `LICENSE`: MIT.
- [x] 4.3 `docs/results.md`: detection precision and bench outcomes from `docs/todo/detection-tuning.md` and the bench READMEs.

### Phase 5: Cutover to the Public Repo

This clone's `origin` URL is the public repo's future URL. So from the rename until 5.4, any push from this clone could publish the old history, and every step below keeps that window closed.

- [x] 5.1 Confirm `git status -sb` shows nothing ahead of the private repo. Check `git remote get-url --push --all origin` and any `url.*.insteadOf` rule (none on 2026-12-01).
- [x] 5.2 Rename the private repo to `squadcam-archive`. Immediately repoint this clone with `git remote set-url origin git@github.com:dpeet/squadcam-archive.git`, before the public repo exists.
- [x] 5.3 Build the public tree from a clean `git status`:
  1. `git archive HEAD` into a fresh directory outside the repo
  2. `git init -b main` and `git config core.hooksPath scripts/hooks`
  3. One initial commit authored as the owner, which runs the hooks
  4. `leak_scan.py` over the commit, plus every check
  5. Create the public `dpeet/squadcam`, set the Action's secret, turn on secret scanning with push protection, and push (the owner's call, because it is an outward action)
- [x] 5.4 Switch this clone over:
  1. Delete every local branch other than `main`, plus any tags and stashes (none on 2026-12-01).
  2. `docker compose down`
  3. `git remote add public …`, `git fetch public`, `git reset --hard public/main`
  4. `git remote remove origin`, rename `public` to `origin`, and `git branch -u origin/main`
  5. `git reflog expire --expire=now --all && git gc --prune=now`
  6. Confirm `git rev-list --all | wc -l` = 1
  7. `git config core.hooksPath scripts/hooks`
  8. `dcub`, then check the running image against HEAD per AGENTS.md "Live system"

  The gitignored files (`.env`, `dev/`, `CLAUDE.local.md`) survive `reset --hard`, and the compose project name stays the same, because it comes from the directory.
- [x] 5.5 Verify from outside: a fresh clone passes the scan (tree and every commit), and the Action is green. The new repo was created private and verified first, so every step up to here could be undone; CI needed jellyfin-ffmpeg8, the same build the Docker image ships, because the tests shell out to ffmpeg and Ubuntu's stock build writes audio-track titles differently.
- [x] 5.6 Made `dpeet/squadcam` public (2026-12-02), turned on secret scanning with push protection, and archived `squadcam-archive` (still private).

## Reference

The trial scrub ran on 2026-12-01 against a throwaway clone of `bdeda4e`, using `dev/public-release/scrub.py` before the D6 update.

- **Scale:** 138 text files changed. Raw `bench-results/` (2,135 files) was dropped and its 33 `.md` files kept.
- **Checks on the scrubbed tree:**
  - ruff clean
  - `ty check` clean
  - `npm run build` clean
  - pytest 2,007 passed and 3 failed, all in `test_hud_timeline.py`
- **Static checks don't prove the scrub is safe:** a repo-wide fuzzy pass corrupted an auth header and every check still passed.
- **OCR misreads:** the tests depend on OCR misreads of the owners' tags. A different-length pseudonym broke 11 tests; same-length pseudonyms with difflib alignment of each misread fixed 8 of them.
- **Embedded images:** the base64 images in `hud-auto-editor.html` and `squadcam-overview.svg` decode clean. The 7 PNGs outside `bench-results/` are HUD text crops with no names.
- **`git archive HEAD`:** checked in a sandbox. It leaves out untracked and ignored files, but still ships a file that was committed first and gitignored later; hence 2.7's `ls-files -ci` check.
- **Scrub run (2026-12-01):** 147 text files changed. Some OCR fragments of the tags score below any usable ratio cutoff, because common words like `server` and `derive` score the same, so the scrub force-aligns an explicit fragment list; three 3-letter fragments in the 312 fixture were aligned by hand. The matcher's `fold()` treats `i` and `l` as one letter, so a fragment that matched through that fold had to keep the track's misread letter. Every HUD fixture replays to identical events under the pseudonyms.
- **Scanner fixes found during the scrub:** run from a subdirectory, the first scanner scanned only that subdirectory and reported a false 0 BLOCK; it now anchors at the repo root. Its fuzzy check needed a common-word stoplist and a length window, and its `data:` URI check now requires a real base64 payload.
- **Compose:** an unset variable gives an empty string and only a warning, so `:?` is required.

## Rejected ideas

| Idea | Why rejected |
|---|---|
| Keep this repo private and export allowlisted, scrubbed snapshots to a public repo | The owner chose working in public. It remains the fallback if the Phase 3 guard proves too noisy in daily agent work. |
| Make the existing private repo public after cleaning it | History holds every name and host in 326 commits, and dangling commits carry over when a repo goes public (Truffle Security). |
| Rewrite history with filter-repo (`--replace-text`, `--invert-paths`, mailmap) | Text replacement can't scrub the gamertags in bench frames' pixels, and commit messages carry names too. A fresh initial commit avoids both. |
| Copybara or josh for a mirror | Java/Bazel, or a proxy service: too heavy for one person, and unneeded once work happens in public. |
| A startup migration for the `exports.target` rename | It would keep the old literal in tracked code forever and run on every boot for 16 rows. The stopped-window one-off (1.7) follows AGENTS.md's live-DB rule. |
| gitleaks for the guard | Its secret patterns duplicate GitHub push protection, and it doesn't do fuzzy tag matching or the D6 keep-list. |
| A nightly the server job re-scanning the public repo | The server is the only clone, and its pre-push hook already scans every pushed commit. |
| A real-to-pseudonym key in `CLAUDE.local.md` | Agents that read real names echo them; the real values already live in `.env`. |

## Decision log

| Date | Decision | Because |
|---|---|---|
| 2026-12-01 | Phases renumbered after review: Phase 2 Scrub was 3, Phase 3 Guard was 2 | Installing the hooks before the scrub would block every edit to a line that still holds a real name; the denylist and scanner moved into Phase 2 so the scrub can be verified with them |
