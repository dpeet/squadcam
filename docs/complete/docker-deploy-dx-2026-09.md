---
status: complete
created: 2026-08-25
updated: 2026-09-08
completed: 2026-09-08
impact: high
effort: med
risk: med
depends_on: []
related:
  - Dockerfile
  - docker-compose.yml
  - .dockerignore
  - AGENTS.md
  - docs/complete/env-unification-2026-09.md
---

# Cached Docker rebuild verification

Hardened and verified the `dcub` cached-rebuild path on the server: BuildKit cache mounts for downloads, a pinned uv image, a leaner build context, and a documented freshness policy — then proved the cache boundary with real before/after builds and rolled out live.

## Why

- **Why it mattered**: `dcub` already preserved Docker's layer cache and `dcubn` deliberately disabled it, but it was unverified whether a pulled source change invalidated only the expected layers and whether the started image was the one just built. A wrong boundary would silently re-resolve dependencies (slow) or, worse, serve a stale image.
- **Settled forks (carried forward)**: kept `down --remove-orphans` in both aliases — this project accepts the stop/restart lifecycle; `dcub` stays the routine cached update and `dcubn` the explicit no-cache rebuild. Aliases live in `~/.zshrc.common` (global, not per-project), so this slice touched repo files only. Base images stayed on major tags rather than digests — clarity over repeatability at homelab scale; only uv (which floated on `:latest`) was pinned. Vite/uvicorn hot-reload remains a separate future slice.

## Resolution

Shipped and live on the server as of 2026-09-08 (container on image `sha256:3cf751…`).

**Changes** — [Dockerfile](../../Dockerfile), [.dockerignore](../../.dockerignore), [AGENTS.md](../../AGENTS.md):
- Cache mounts: `--mount=type=cache,target=/root/.npm` on `npm ci`; `target=/root/.cache/uv` on both `uv sync` steps (`UV_LINK_MODE=copy` makes the separate-fs cache safe).
- Pinned uv `:latest` → `:0.12.11`. The pin was a content no-op — `:latest` already resolved to the same digest (`sha256:79c6…`) — so it removes future drift risk with zero behavior change.
- `.dockerignore` now excludes `.env*` (secrets; injected at runtime via compose `env_file`, never COPYd), `.ruff_cache/`, `**/*.log`, and runtime-media dirs. All five required build inputs still reach the context.
- AGENTS.md deploy paragraph documents the routine update `git pull --ff-only && dcub` and the freshness policy (cached `dcub` / clean `dcubn` / deliberate `--pull`).

**Verification** (real builds on the server, `--progress=plain`):
- Backend-source-only change → rebuild starts exactly at `COPY backend/src`; `npm ci`, `npm run build`, `apt`, and the uv **deps** layer stay cached.
- Frontend-source-only change → `npm ci` stays cached (manifest unchanged); only `npm run build` re-runs.
- Live smoke test post-rollout: feed `/` + `/api/feed` → 200, 272 clips visible via identity binds, Slack Socket Mode connected (#clips), QSV iHD driver 25.2.3 with H.264/HEVC encode entrypoints, exactly one backend writer (no native duplicate), auth boundary intact (`/api/me` → 401 without proxy header).

**Deferred follow-up**: digest-pinning `node:24-alpine` / `python:3.14-slim` — improves repeatability but needs an intentional refresh process; not worth the readability cost yet.
