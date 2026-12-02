# Leak Response Runbook

> **Prevention is the primary defense.** Once a personal identifier (name, gamertag, hostname, or private path) reaches a public repository, it can be scraped or forked within seconds and cannot be reliably undone. Keep the local git hooks enabled (`git config core.hooksPath scripts/hooks`) and the private denylist fresh (`scripts/build_denylist.py`).

If a private identifier, secret, or unallowlisted media blob is pushed to the public repository, work through these steps in order.

## 1. Rotate any exposed credential first

Assume any pushed API key, bot/app token, signing secret, or password is compromised the moment the push completes — do **not** wait for history cleanup.

1. Revoke or rotate the credential at its provider immediately.
2. Update the server's gitignored `.env` with the new value and restart the service so prod uses the replacement.
3. Rerun `uv run --project backend python scripts/build_denylist.py`. The builder merges monotonically, so both the revoked value and the new value stay forbidden.

## 2. Remove the affected history

A corrective follow-up commit does **not** fix a leak: the leaked blob, path, or commit message remains reachable in the ancestor commit by SHA.

1. Stop other pushes to the repository until cleanup finishes.
2. Rewrite history to remove the offending commit(s), file(s), or text (e.g., `git filter-repo` or rebuilding from a clean snapshot) and verify locally with `uv run --project backend python scripts/leak_scan.py --tree` and `--range`.
3. Force-push every affected branch and tag (`git push --force-with-lease --all` / `--tags`) so no branch, tag, or PR head ref still points at the leaked commit.
4. Expire local reflogs and prune unreachable objects on the local clone (`git reflog expire --expire=now --all && git gc --prune=now`).

Rewriting and force-pushing removes branch references only — GitHub may still serve the old SHA from dangling objects or cached commit/PR views, and existing forks keep their own copy.

## 3. Purge GitHub cached views and check forks

1. Contact **GitHub Support** to request a cache purge and garbage collection of the exposed commit SHA(s) and any pull-request/commit view URLs that rendered them.
2. Inspect the repository's **Forks** and network graph (`Settings` / `Insights → Network`) to see whether any fork captured the affected commit before the force-push.

## 4. Harden the guard

1. Confirm `git config core.hooksPath` still points to `scripts/hooks` on the clone.
2. If a personal identifier or OCR variant slipped past the lists, add it to `~/.config/squadcam-public/hand.txt`, rerun `scripts/build_denylist.py`, and update the `LEAK_SCAN_LISTS` GitHub Actions secret (non-credential identifiers only).
