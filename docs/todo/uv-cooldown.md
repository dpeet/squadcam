---
status: define
created: 2026-10-13
updated: 2026-10-13
impact: low
effort: low
risk: low
depends_on: []
related:
  - frontend/.npmrc
  - backend/pyproject.toml
---

# uv supply-chain cooldown

Add the backend's 3-day release-age cooldown (`[tool.uv] exclude-newer = "3 days"` in `backend/pyproject.toml`), the uv half of the cooldown the frontend already has in `frontend/.npmrc` (`min-release-age=3`).

## Why

- **Why it matters**: a cooldown keeps upgrades automatic while skipping releases younger than 3 days, because most published-malware incidents are pulled within days. It replaces pinning as the supply-chain guard.
- **Why now**: it is gated on **2026-10-20**. `cdc1889` locked several packages published 2026-10-06..13 (google-genai 2.30.1, sqlalchemy 2.1.4, fastapi 0.143.0, pydantic 2.14.1, starlette 1.8.0). A relative `exclude-newer` makes the next `uv run` (not only `uv lock`) re-resolve and downgrade anything under 3 days old (scratch-verified 2026-10-13: sqlalchemy 2.1.4 → 2.0.54 on a bare `uv run`). From 10-20, every locked version is old enough and the lock stays put.
- **Settled**: relative span over an absolute date, because an absolute `exclude-newer` freezes upgrades until someone bumps it by hand. npm needs no gate, because `npm ci`/`npm install` honor the lockfile and only new resolution is cooled (verified 2026-10-13).

## Plan

- [ ] 1.1 On or after 2026-10-20: add `[tool.uv]` / `exclude-newer = "3 days"` to `backend/pyproject.toml`, run `uv lock`, and confirm the diff only adds the `exclude-newer-span = "P3D"` option (no package version changes).
- [ ] 1.2 `uv run pytest -q`, `uv run ty check src`, `uv run ruff check src`; then `dcub` builds clean (the image uses `uv sync --frozen`, so the span does not re-resolve there).
