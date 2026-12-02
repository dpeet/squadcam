# syntax=docker/dockerfile:1
# Squadcam image: build the Vite/React frontend, then the FastAPI backend that
# serves the API + the built frontend. The in-image layout mirrors the repo
# (/app/backend + /app/frontend/dist) on purpose — app.py resolves the frontend
# at parents[3]/frontend/dist, i.e. relative to the backend package.

FROM node:26-alpine AS frontend
WORKDIR /app/frontend
COPY frontend/package*.json ./
# Cache mount keeps npm's download cache across builds so a source-only change
# re-runs `npm ci` against warm packages instead of re-downloading. Cache is a
# perf hint, not a build input — an empty/GC'd cache still produces a full ci.
RUN --mount=type=cache,target=/root/.npm npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.14-slim AS runtime
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/
# ffmpeg/ffprobe are required at runtime: the process stage does HDR->SDR
# tonemap + AV1/HEVC->H.264. Switched 2026-09-08 from Debian's stock ffmpeg to
# jellyfin-ffmpeg8, pulled from the official Jellyfin apt repo the same way the
# base OS (the server) gets it — matching the repo codename to this image's Debian
# release (trixie) keeps the package in step with the host's build (verified
# 2026-09-08: both resolve to 8.1.2-4). jellyfin-ffmpeg installs self-contained
# under /usr/lib/jellyfin-ffmpeg (its own RPATH'd libs, so no clash with system
# packages) rather than onto PATH, hence the PATH extension below — matches how
# bare `ffmpeg`/`ffprobe` resolve on the host. It also bundles its own VAAPI
# driver + oneVPL stack (lib/dri/iHD_drv_video.so, libmfx-gen, libvpl) and its
# own `vainfo`, all RPATH'd to itself — so the separate intel-media-va-driver /
# libmfx-gen1.2 / libvpl2 / vainfo packages from the old stock-ffmpeg setup are
# redundant and were dropped 2026-09-09. Verified live on the server: `vainfo` (the
# jellyfin one, now first on PATH) opens /dev/dri via its bundled iHD driver
# and a real h264_qsv encode exits 0 — see docker-compose.yml QSV block for the
# required /dev/dri passthrough.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        curl \
        gnupg \
    && mkdir -p /etc/apt/keyrings \
    && curl -fsSL https://repo.jellyfin.org/jellyfin_team.gpg.key \
        | gpg --dearmor -o /etc/apt/keyrings/jellyfin.gpg \
    && echo "deb [signed-by=/etc/apt/keyrings/jellyfin.gpg] https://repo.jellyfin.org/debian trixie main" \
        > /etc/apt/sources.list.d/jellyfin.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        jellyfin-ffmpeg8 \
    && rm -rf /var/lib/apt/lists/*
# jellyfin-ffmpeg's binaries live at /usr/lib/jellyfin-ffmpeg, not a PATH dir —
# prepend it so the bare `ffmpeg`/`ffprobe` calls throughout backend/ resolve
# to it, same as they do on the host.
ENV PATH="/usr/lib/jellyfin-ffmpeg:${PATH}"
# Force the iHD driver so libva doesn't guess; QSV surface allocation rides VAAPI.
ENV LIBVA_DRIVER_NAME=iHD

WORKDIR /app/backend
ENV UV_LINK_MODE=copy
# Deps first (cached layer), then the project — two-step so a source change
# doesn't re-resolve dependencies. --no-install-project needs no src/ present.
COPY backend/pyproject.toml backend/uv.lock ./
# Both syncs share uv's download cache (UV_LINK_MODE=copy above is what makes a
# cache mount on a separate fs safe — copy instead of hardlink). Cache is a perf
# hint only; the resolved venv still lands in the image layer, so an empty cache
# rebuilds correctly.
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project
COPY backend/src ./src
COPY backend/README.md ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev

COPY --from=frontend /app/frontend/dist /app/frontend/dist

EXPOSE 8000
CMD ["uv", "run", "--frozen", "--no-dev", "backend"]
