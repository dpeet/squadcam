---
status: complete
created: 2026-08-23
updated: 2026-09-08
impact: med
effort: low
risk: med
depends_on: []
related:
  - backend/src/esp_killfeed_backend/config.py
  - backend/tests/conftest.py
  - docker-compose.yml
  - .env.example
---

# Env Config Unification (one `.env`, Option PB) — shipped 2026-09-08

Collapsed the **two** `.env` locations into **one** repo-root `.env`. Before: native dev (`uv run backend`) read `backend/.env` while the docker-compose deploy read a repo-root `.env`, so shared secrets were duplicated and "where does this var go?" was ambiguous. After: a single repo-root `.env` serves both; `config.py` anchors `env_file` to it regardless of cwd, and `backend/.env(.example)` is gone.

## Why it mattered

Two partly-overlapping `.env` files are a maintenance trap — a value set in one silently doesn't apply to the other (it bit `KF_STEAMGRIDDB_KEY`, which had to be copied into `backend/.env`, 2026-08-23). Fixed cheaply before more deploy-specific vars (detection/DGX, ASR, Gemini, Slack) accreted the same way.

## Settled decisions (do not relitigate)

- **PB over PA (Devon, 2026-08-23)** — one *location* + per-machine values + single keys, NOT one file holding both dev+prod profiles via a `KF_ENV` switch. Smaller refactor, least deploy risk. PA was explicitly not built.
- **Kept compose's `environment:` path pins** (`KF_DB_PATH`/`KF_MEDIA_ROOT`/`KF_RESILIO_ROOT`) rather than removing them for "single source." Peer review (codex + gemini, 2026-09-08) showed that removing them while `env_file` stays `required: false` lets a partial `.env` silently fall back to the relative defaults (`killfeed.db`/`media`/`drop`) in the container's **ephemeral** layer → an empty DB scanning the populated drop = a full re-ingest/re-transcode storm. The pins are the safety fallback; a real container env var beats the dotenv anyway, so they always win.
- **Dropped the `GEMINI_FREE_KEY` orphan** — a non-`KF_` research var pydantic never read (`env_prefix="KF_"`); the spike doc now sources it from the shell instead of the deleted `backend/.env`.

## What shipped

- **`config.py`**: `_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"` (repo root; was `parents[2]` = `backend/`). Real process env still overrides, so the container is unaffected — in-container it resolves to a nonexistent `/app/.env` and config comes from compose `env_file` + `environment:` (probe-verified in the running container, 2026-09-08).
- **Test isolation (`conftest.py`)**: repointing at root `.env` exposed the live creds it carries, so conftest blanks `KF_SLACK_*` / `KF_SLACK_OWNER_USER_ID` / `KF_DGX_BASE_URL` / `KF_GEMINI_API_KEY` / `KF_ASR_BASE_URL` / `KF_STEAMGRIDDB_KEY` at import (empty wins over the dotenv because `env_ignore_empty` defaults False — verified against the installed pydantic-settings 2.15.0). Two guard tests (`test_bare_settings_never_carries_live_slack_creds` / `..._detection_creds`) assert a bare `Settings()` stays unconfigured. This closed the class that posted ~24 real Slack messages during a plain `pytest` on 2026-09-08. The opt-in `slow` live ASR test reads a dedicated `KF_ASR_LIVE_URL` so the blank doesn't disable it.
- **`.env.example`**: the single source — every `KF_` key documented, including the `os.environ`-only caveat for `KF_HOST`/`KF_PORT`/`KF_COOP_OFFSET_*`. `backend/.env.example` deleted.
- **Docs repointed**: README.md, backend/README.md, AGENTS.md, ARCHITECTURE.md. `dev-harness.sh` hardened to blank live detection/Gemini/Slack (defense-in-depth; the empty-resilio scanner-neuter had been the only safeguard against the copy-DB dev backend touching live services).
- **Per-machine**: `backend/.env` deleted on the server and Mac; each machine's root `.env` holds its own values (the server = prod, Mac = dev).

## Accepted limitations / known drift

- `KF_COOP_OFFSET_MIN_XCORR` / `KF_COOP_OFFSET_MAX_LAG_S` are read via `os.environ.get` in `audio_offset.py`, bypassing `Settings` (though also defined as Settings fields) — pre-existing drift, left as-is and documented in `.env.example` (set them as real shell vars for native dev).
- `.dockerignore` doesn't list `.env*` — belt-and-suspenders only (the Dockerfile never COPYs `.env`); tracked separately in `docker-deploy-dx`.

## Verification (2026-09-08, the server)

- 423 tests pass; ruff + `ty` clean on touched files.
- Reviewed by codex (luna·xhigh) + gemini (3.1-pro) + fable — all three confirmed the core sound; their findings (ASR live-test regression, four missing example keys, an NVENC-only encoder comment, the Mac ordering precondition) were fixed pre-commit.
- Live container rebuilt + recreated on the `<data pool>` paths: **272 clips READY (no re-ingest storm)**, worker requeued 0 orphans, Slack Socket Mode reconnected, 0 tracebacks; in-container `_ENV_FILE=/app/.env` (absent) → config from env vars, paths correct.
- Mac reconciled (root `.env` → dev values, `backend/.env` deleted) before its first native run.
