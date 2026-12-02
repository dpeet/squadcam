#!/usr/bin/env bash
# Dev harness: Vite HMR frontend + a copy-DB backend on an alt port, so the whole
# UI hot-reloads on edit with real coop data — no `npm run build`, no touching the
# prod :8000 container. Runs on the server (where the prod DB + media live).
#
# What it does, in a detached tmux session `squadcam-dev` (survives your shell, so
# Sam can keep viewing over the tailnet):
#   win 0 `backend`  native `uv run backend` on :8001, pointed at a FRESH .backup
#                    copy of the prod DB, real media (read), an empty resilio root
#                    (scanner neutered), and SQUADCAM_DEV_USER so header-less auth works.
#                    Software encoder (SQUADCAM_USE_HARDWARE_ENCODER=false) — QSV is the
#                    prod container's, and a native dev encode shouldn't contend.
#   win 1 `vite`     `npm run dev -- --host` with SQUADCAM_API_PROXY -> :8001, bound to
#                    0.0.0.0 so it's reachable at http://$SQUADCAM_DEV_TAILNET_HOST:5180
#
# Usage:  scripts/dev-harness.sh          # fresh DB copy each launch (default)
#         scripts/dev-harness.sh --reuse  # skip the backup, reuse the last copy
#         SQUADCAM_DEV_RESILIO_ROOT=/path/to/scratch-drop scripts/dev-harness.sh   # ingest a seeded scratch drop instead of the empty one
#         SQUADCAM_DEV_MEDIA_ROOT=/path/to/scratch-media scripts/dev-harness.sh    # write renditions/thumbnails to a scratch dir instead of the live media root
#         SQUADCAM_DEV_HUD=1 scripts/dev-harness.sh   # HUD timeline on (SQUADCAM_HUD_ENABLED=true) plus detection on the DGX only (SQUADCAM_DETECT_ENABLED=true with the root .env's router URL), so its icon calls run; Gemini, OpenAI and Slack stay blank
#         SQUADCAM_DEV_AUTO_EDIT=1 scripts/dev-harness.sh   # the auto editor end to end: SQUADCAM_AUTO_EDIT_ENABLED + SQUADCAM_AUTO_EDIT_PROPOSALS + SQUADCAM_HUD_ENABLED + detection (SQUADCAM_DETECT_ENABLED with the root .env's DGX router and ASR URLs), because the junk cut's best_frame_ts gate needs a real verdict; Gemini, OpenAI and Slack stay blank
#         SQUADCAM_DEV_AUTO_EDIT=1 SQUADCAM_DEV_SEED_CLIPS="307 309" scripts/dev-harness.sh   # also seed the scratch drop with those prod clips' source captures (copied read-only, renamed ….99.DVR.mp4), so they ingest as new dev clips
#         tmux attach -t squadcam-dev     # watch logs / Ctrl-b n to switch windows
#         scripts/dev-harness.sh --stop   # stop the harness: kill the session, free :8001/:5180, remove the scratch dir
#
# --stop runs `fuser -k` on :8001 and :5180 whatever holds them, not only this
# harness's processes, because the uvicorn child and Vite can outlive the session by
# reparenting to init and the harness owns those two ports by convention: don't run
# anything else on them.
#
# SCRATCH: with SQUADCAM_DEV_HUD=1 or SQUADCAM_DEV_AUTO_EDIT=1 and no SQUADCAM_DEV_RESILIO_ROOT/SQUADCAM_DEV_MEDIA_ROOT pair, the script makes one per-launch dir, dev/scratch-<timestamp>/ (gitignored, beside the dev DB copy, on the repo's disk rather than a RAM-backed /tmp, because seeded captures and their renditions run to hundreds of MB), holding drop/ (the scanner's resilio root) and media/ (the media root), and removes it when the backend window exits: Ctrl-C, a crash, `--stop`, or a plain `tmux kill-session -t squadcam-dev` (the window's bash runs an EXIT trap on the SIGHUP). A launch also sweeps any dev/scratch-* a dead launch left behind (marked by its .harness-owned file; with no `squadcam-dev` session running, every one is stale). A caller-supplied pair is never deleted.
#
# WARNING: SQUADCAM_DEV_RESILIO_ROOT and SQUADCAM_DEV_MEDIA_ROOT are a PAIR and the script refuses to start with only one of them. Each is resolved to an absolute path against the caller's cwd before any check, so the path checked is the path the backend uses. In every mode it also refuses a SQUADCAM_DEV_MEDIA_ROOT or a SQUADCAM_DEV_RESILIO_ROOT that is, contains or sits inside the live data root (SQUADCAM_DATA_ROOT), and a dev DB that is the live DB through a symlink or hardlink (the `refuse_live_*` functions). A scratch drop with the DEFAULT (live) media root is the destructive combination: the dev backend really ingests and transcodes the seeded clip, and because the dev DB is a `.backup` copy while prod keeps allocating ids from the same sequence, a dev clip can be handed a prod clip's id and atomically overwrite `{live_media}/renditions/<id>.mp4` and its thumbnail — a dev delete then unlinks a prod clip's media. With the DEFAULT empty drop nothing is deletable at all: every copied-DB clip's `original_path` sits outside the scratch resilio root, so the delete endpoint's containment check refuses with a 500 before it touches a file. SQUADCAM_DEV_HUD=1 and SQUADCAM_DEV_AUTO_EDIT=1 never run against the live media root (the pair, or the script's own scratch, see SCRATCH), because they turn detection and the DGX URL on, and the auto editor writes `edited/{id}.mp4`; the poster recut also refuses any stored `thumbnail_path` outside SQUADCAM_MEDIA_ROOT, because the copied clips' paths still point at the live media root. Every mode fails the dev DB copy's in-flight work (QUEUED/PROCESSING clips, QUEUED/RUNNING edit requests) before the worker starts, and with a switch on also stamps its clips as detected (see `neutralize_dev_db`), so only clips ingested from the drop flow through HUD → detect → auto edit. The default mode (no switch) refuses note edits, Undo trim and auto-edit Apply/Undo at create and Retry, and an auto-edit Apply/Undo request also at run time (`clip_edit._run_auto`), because its DGX URL is blank and those paths require `dgx_configured`.
#
# NOTE: dev auth has NO Caddy in front, so every tailnet viewer (incl. Sam)
# resolves to the single SQUADCAM_DEV_USER identity below — fine for previewing the UI,
# but the dev backend can't tell viewers apart. Real per-user identity in dev would
# need a Caddy dev route (out of scope; homelab bar).
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Read one key from the repo-root `.env` without sourcing the whole file (which holds
# live prod credentials). A quoted value is returned whole (spaces and `#` kept, no escape
# processing); an unquoted one loses its inline ` # comment` and surrounding whitespace.
dotenv_value() {
  local raw
  raw="$(grep -m1 "^$1=" "$REPO/.env" 2>/dev/null | cut -d= -f2- || true)"
  raw="${raw#"${raw%%[![:space:]]*}"}"   # trim leading whitespace
  if [[ "$raw" =~ ^\'([^\']*)\' ]] || [[ "$raw" =~ ^\"([^\"]*)\" ]]; then
    printf '%s\n' "${BASH_REMATCH[1]}"
    return 0
  fi
  raw="${raw%% #*}"
  raw="${raw%"${raw##*[![:space:]]}"}"   # trim trailing whitespace
  printf '%s\n' "$raw"
}

_DATA_ROOT="${SQUADCAM_DATA_ROOT:-$(dotenv_value SQUADCAM_DATA_ROOT)}"
if [[ "$_DATA_ROOT" != "/" ]]; then _DATA_ROOT="${_DATA_ROOT%/}"; fi
LIVE_DATA_ROOT="$_DATA_ROOT"   # the live data root (SQUADCAM_DATA_ROOT): Resilio-synced player folders plus app_data
LIVE_MEDIA_ROOT="${_DATA_ROOT:+$_DATA_ROOT/app_data/media}"
LIVE_DB="${_DATA_ROOT:+$_DATA_ROOT/app_data/killfeed.db}"
# Resolve each caller override to an absolute path once, against the caller's cwd,
# because the `refuse_live_*` checks run here while the backend runs after `cd backend`:
# a relative path would be checked as one directory and used as another.
if [[ -n "${SQUADCAM_DEV_MEDIA_ROOT:-}" ]]; then SQUADCAM_DEV_MEDIA_ROOT="$(realpath -m -- "$SQUADCAM_DEV_MEDIA_ROOT")"; fi
if [[ -n "${SQUADCAM_DEV_RESILIO_ROOT:-}" ]]; then SQUADCAM_DEV_RESILIO_ROOT="$(realpath -m -- "$SQUADCAM_DEV_RESILIO_ROOT")"; fi
MEDIA_ROOT="${SQUADCAM_DEV_MEDIA_ROOT:-$LIVE_MEDIA_ROOT}"   # override => scratch media (see WARNING above)
DEV_DB="$REPO/dev/squadcam.dev.db"        # under dev/ (gitignored) — never committed
EMPTY_RESILIO="$REPO/dev/empty-resilio"   # empty => the ingest scanner finds nothing
RESILIO_ROOT="${SQUADCAM_DEV_RESILIO_ROOT:-$EMPTY_RESILIO}"   # override => a seeded scratch drop the scanner really ingests
API_PORT=8001
VITE_PORT=5180   # keep in sync with server.port in frontend/vite.config.ts
SESSION="squadcam-dev"

REUSE=0
STOP=0
case "${1:-}" in
  --reuse) REUSE=1 ;;
  --stop) STOP=1 ;;
esac
SCRATCH_PREFIX="$REPO/dev/scratch-"
SCRATCH_MARK=".harness-owned"   # only a dir carrying this was made by this script, so only those are ever removed

# Remove every script-made scratch dir, printing each one's size. Called only when no
# `squadcam-dev` session runs, because the session name is the one-harness lock: any
# scratch dir left then belongs to a dead launch.
sweep_scratch() {
  local d
  for d in "$SCRATCH_PREFIX"*/; do
    # A symlink is never script-made, and `rm -rf -- link/` follows the slash and empties its target.
    [[ -L "${d%/}" ]] && { echo "Skipping symlinked ${d%/}"; continue; }
    [[ -f "$d$SCRATCH_MARK" ]] || continue
    echo "Removing scratch ${d%/} ($(du -sh --apparent-size "$d" | cut -f1))"
    rm -rf -- "$d"
  done
}

# Fail the dev copy's in-flight work before the worker starts, in every mode: startup
# requeues PROCESSING clips and the edit runner claims QUEUED/RUNNING requests, and
# the default mode runs against the live media root, so it would re-encode prod's
# `renditions/{id}.mp4` or render/delete its `edited/{id}.mp4`. With a stage switch on
# ($1 = 1) the reconcile loop would also re-detect every READY clip with a NULL
# detection_attempted_at (and any armed retry), a DGX call for a clip nobody seeded,
# so those are stamped too, and just drop-ingested clips flow through HUD → detect →
# auto edit. Every mode also publishes the copy's READY clips (`clips.published_at`,
# the publish gate), because a READY clip prod was still analyzing would otherwise be
# picked up by worker._finish_unpublished and run its stages and auto edit against the
# live media root; a copy taken before the column existed gets it from init_db, which
# publishes every READY clip on the boot that adds it. Touches the dev copy only.
# Idempotent, so --reuse runs it too.
neutralize_dev_db() {
  local stamp="" publish=""
  [[ "${1:-0}" == "1" ]] && stamp="
    UPDATE clips SET detection_attempted_at = coalesce(detection_attempted_at, datetime('now')),
                     detection_next_retry_at = NULL;"
  if [[ "$(sqlite3 "$DEV_DB" "SELECT count(*) FROM pragma_table_info('clips') WHERE name = 'published_at'")" == "1" ]]; then
    publish="
    UPDATE clips SET published_at = coalesce(published_at, datetime('now')) WHERE status = 'READY';"
  fi
  sqlite3 "$DEV_DB" "$stamp$publish
    UPDATE clips SET status = 'FAILED', error = 'dev harness: copied mid-pipeline'
      WHERE status IN ('QUEUED', 'PROCESSING');
    UPDATE clip_edit_requests SET status = 'FAILED', error = 'dev harness: cancelled in-flight request',
                                  stage = 'failed', stage_label = 'Failed', finished_at = datetime('now')
      WHERE status IN ('QUEUED', 'RUNNING');"
}

# The pair's whole point is scratch media (see WARNING above), so in every mode a
# caller-supplied SQUADCAM_DEV_MEDIA_ROOT that resolves (a symlink, `..`, a trailing slash)
# to the live media root or inside it is refused, and so is one that is, contains or
# sits inside the live data tree (app_data, a Resilio-synced player folder, `/`),
# because dev renditions, posters and edited copies would then land in a folder that
# syncs to a player's PC or alias prod paths. Reads SQUADCAM_DEV_MEDIA_ROOT; returns 1 to refuse.
refuse_live_media_root() {
  [[ -n "${SQUADCAM_DEV_MEDIA_ROOT:-}" ]] || return 0
  local media live data
  media="$(realpath -m -- "$SQUADCAM_DEV_MEDIA_ROOT")"
  if [[ -n "${LIVE_MEDIA_ROOT:-}" ]]; then
    live="$(realpath -m -- "$LIVE_MEDIA_ROOT")"
    if [[ "$media" == "$live" || "$media" == "$live"/* ]]; then
      echo "SQUADCAM_DEV_MEDIA_ROOT=$SQUADCAM_DEV_MEDIA_ROOT is (inside) the live media root ($LIVE_MEDIA_ROOT): the dev backend writes renditions, posters and edited copies there, so point it at a scratch dir"
      return 1
    fi
  fi
  if [[ -n "${LIVE_DATA_ROOT:-}" ]]; then
    data="$(realpath -m -- "$LIVE_DATA_ROOT")"
    if [[ "$media" == "$data" || "$media" == "$data"/* || "$data" == "$media"/* || "$media" == / ]]; then
      echo "SQUADCAM_DEV_MEDIA_ROOT=$SQUADCAM_DEV_MEDIA_ROOT overlaps the live data tree ($LIVE_DATA_ROOT): dev renditions, posters and edited copies would land in a synced player folder or alias prod paths, so point it at a scratch dir"
      return 1
    fi
  fi
}

# A caller-supplied SQUADCAM_DEV_RESILIO_ROOT that is, contains, or sits inside the live data
# tree is refused, because the scanner would ingest the players' hostname folders and a
# dev delete or trim would pass `clip_delete.guarded_source_path` and sync to their PCs.
# Reads SQUADCAM_DEV_RESILIO_ROOT; returns 1 to refuse.
refuse_live_resilio_root() {
  [[ -n "${SQUADCAM_DEV_RESILIO_ROOT:-}" ]] || return 0
  local drop data
  drop="$(realpath -m -- "$SQUADCAM_DEV_RESILIO_ROOT")"
  data="$(realpath -m -- "$LIVE_DATA_ROOT")"
  if [[ "$drop" == "$data" || "$drop" == "$data"/* || "$data" == "$drop"/* || "$drop" == / ]]; then
    echo "SQUADCAM_DEV_RESILIO_ROOT=$SQUADCAM_DEV_RESILIO_ROOT overlaps the live data tree ($LIVE_DATA_ROOT): the scanner would ingest players' synced folders and a dev delete would reach their PCs, so point it at a scratch dir"
    return 1
  fi
}

# Refuse a DEV_DB that is the live DB under another name (a symlink resolving to it, or
# a hardlink sharing its device+inode), because neutralize_dev_db writes the dev copy in
# every mode and would fail prod's in-flight work. Reads DEV_DB and LIVE_DB; returns 1 to refuse.
refuse_live_dev_db() {
  [[ -e "$DEV_DB" ]] || return 0
  if [[ "$(realpath -m -- "$DEV_DB")" == "$(realpath -m -- "$LIVE_DB")" ]] \
    || { [[ -e "$LIVE_DB" ]] && [[ "$(stat -L -c '%d:%i' -- "$DEV_DB")" == "$(stat -L -c '%d:%i' -- "$LIVE_DB")" ]]; }; then
    echo "DEV_DB=$DEV_DB is the live DB ($LIVE_DB) through a symlink or hardlink: remove it so the harness can make a real .backup copy"
    return 1
  fi
}

# Sourced (by backend/tests/test_dev_harness.py), stop here with only the functions
# defined, so a test can run them against a temp DB and temp dirs.
if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then
  return 0
fi

if [[ "$STOP" == "1" ]]; then
  scratch="$(tmux show-environment -t "=$SESSION" SQUADCAM_DEV_SCRATCH 2>/dev/null | cut -d= -f2- || true)"
  [[ -n "$scratch" && -d "$scratch" ]] && echo "Scratch $scratch: $(du -sh --apparent-size "$scratch" | cut -f1)"
  tmux kill-session -t "=$SESSION" 2>/dev/null || echo "No '$SESSION' session running"
  # The uvicorn child can outlive the session (it reparents to init), and so can Vite.
  fuser -k "$API_PORT/tcp" "$VITE_PORT/tcp" 2>/dev/null || true
  sleep 1   # let the backend window's EXIT trap finish its rm first
  sweep_scratch
  [[ -n "$scratch" ]] && { [[ -e "$scratch" ]] && echo "WARNING: $scratch still exists" || echo "Scratch $scratch removed"; }
  exit 0
fi

if [[ -z "$LIVE_DATA_ROOT" || "$LIVE_DATA_ROOT" == "/" ]]; then
  echo "SQUADCAM_DATA_ROOT is not set in env or $REPO/.env — cannot determine the live data root"
  exit 1
fi

# Both overrides or neither: a scratch drop with the live media root writes dev
# renditions over prod files (see WARNING above).
if [[ -n "${SQUADCAM_DEV_RESILIO_ROOT:-}" && -z "${SQUADCAM_DEV_MEDIA_ROOT:-}" ]] || [[ -z "${SQUADCAM_DEV_RESILIO_ROOT:-}" && -n "${SQUADCAM_DEV_MEDIA_ROOT:-}" ]]; then
  echo "set both SQUADCAM_DEV_RESILIO_ROOT and SQUADCAM_DEV_MEDIA_ROOT, or neither — a scratch drop with the live media root writes dev renditions over prod files"
  exit 1
fi

# The stage switches never use the live media root: they turn detection and the DGX
# URL on, and the auto editor writes `edited/{id}.mp4`. Without the caller's pair the
# script makes its own per-launch scratch (see SCRATCH above); it is created below,
# after the one-harness check.
STAGES=0
[[ "${SQUADCAM_DEV_HUD:-}" == "1" || "${SQUADCAM_DEV_AUTO_EDIT:-}" == "1" ]] && STAGES=1
refuse_live_media_root || exit 1
refuse_live_resilio_root || exit 1
SCRATCH=""
if [[ "$STAGES" == "1" && -z "${SQUADCAM_DEV_RESILIO_ROOT:-}" ]]; then
  SCRATCH="$SCRATCH_PREFIX$(date +%Y%m%d-%H%M%S)"
  RESILIO_ROOT="$SCRATCH/drop"
  MEDIA_ROOT="$SCRATCH/media"
fi
# The script's own roots get the same checks, resolved, because a symlinked dev/ (or
# scratch path) would carry the empty drop or the scratch media into the live tree.
RESILIO_ROOT="$(realpath -m -- "$RESILIO_ROOT")"
SQUADCAM_DEV_RESILIO_ROOT="$RESILIO_ROOT" refuse_live_resilio_root || exit 1
if [[ -n "$SCRATCH" ]]; then
  MEDIA_ROOT="$(realpath -m -- "$MEDIA_ROOT")"
  SQUADCAM_DEV_MEDIA_ROOT="$MEDIA_ROOT" refuse_live_media_root || exit 1
fi
# Seeding writes into the drop, so only into the script's own scratch: the empty
# default drop runs against the live media root, and a caller's pair is theirs.
if [[ -n "${SQUADCAM_DEV_SEED_CLIPS:-}" && -z "$SCRATCH" ]]; then
  echo "SQUADCAM_DEV_SEED_CLIPS seeds the script's own scratch drop: set SQUADCAM_DEV_HUD=1 or SQUADCAM_DEV_AUTO_EDIT=1, without SQUADCAM_DEV_RESILIO_ROOT/SQUADCAM_DEV_MEDIA_ROOT"
  exit 1
fi

command -v tmux >/dev/null || { echo "tmux not found (needed to hold the two servers)"; exit 1; }
[[ -f "$LIVE_DB" ]] || { echo "prod DB not found at $LIVE_DB — run this on the server"; exit 1; }
DEV_USER="${SQUADCAM_DEV_HARNESS_USER:-$(dotenv_value SQUADCAM_DEV_HARNESS_USER)}"
: "${DEV_USER:?set SQUADCAM_DEV_HARNESS_USER in env or .env (never SQUADCAM_DEV_USER in .env, which prod also reads)}"
TAILNET_HOST="${SQUADCAM_DEV_TAILNET_HOST:-$(dotenv_value SQUADCAM_DEV_TAILNET_HOST)}"
TAILNET_HOST="${TAILNET_HOST:-localhost}"

# `=` forces an exact name: tmux prefix-matches otherwise, so a `squadcam-dev-ae`
# session would read as this harness running.
if tmux has-session -t "=$SESSION" 2>/dev/null; then
  echo "Session '$SESSION' already running. Attach: tmux attach -t $SESSION  |  Stop: scripts/dev-harness.sh --stop"
  exit 0
fi

mkdir -p "$REPO/dev" "$EMPTY_RESILIO"
sweep_scratch
if [[ -n "$SCRATCH" ]]; then
  mkdir -p "$RESILIO_ROOT" "$MEDIA_ROOT"
  touch "$SCRATCH/$SCRATCH_MARK"
fi

# Fresh copy each launch (default). .backup (NOT cp) — WAL-safe online snapshot of
# the live DB the prod container is actively writing (AGENTS.md).
refuse_live_dev_db || exit 1
if [[ "$REUSE" == "1" && -f "$DEV_DB" ]]; then
  echo "Reusing existing DB copy: $DEV_DB"
else
  echo "Backing up live DB -> $DEV_DB (fresh copy) ..."
  rm -f "$DEV_DB" "$DEV_DB-wal" "$DEV_DB-shm"
  sqlite3 "$LIVE_DB" ".backup '$DEV_DB'"
fi

neutralize_dev_db "$STAGES"

# Copy each seeded clip's source capture (read-only, from the live DB's original_path)
# into the scratch drop under its owner's <hostname>/ folder. The last filename field
# becomes 99 (`….12.DVR.mp4` → `….99.DVR.mp4`), because ingest dedupes on (owner,
# filename) and the dev copy already holds the original; that field is not parsed, so
# the capture time stays. --preserve=timestamps keeps the old mtime, so the scanner's
# settle wait doesn't hold the copy back.
for id in ${SQUADCAM_DEV_SEED_CLIPS:-}; do
  [[ "$id" =~ ^[0-9]+$ ]] || { echo "SQUADCAM_DEV_SEED_CLIPS: '$id' is not a clip id"; exit 1; }
  row="$(sqlite3 -readonly -separator $'\t' "$LIVE_DB" \
    "SELECT u.resilio_folder, c.original_path FROM clips c JOIN users u ON u.id = c.owner_user_id WHERE c.id = $id")"
  folder="${row%%$'\t'*}"
  src="${row#*$'\t'}"
  [[ -n "$row" && -f "$src" ]] || { echo "SQUADCAM_DEV_SEED_CLIPS: clip $id has no source capture on disk"; exit 1; }
  name="$(basename "$src" | sed -E 's/\.[0-9]+\.DVR\.mp4$/.99.DVR.mp4/')"
  [[ "$name" == *.99.DVR.mp4 ]] || { echo "SQUADCAM_DEV_SEED_CLIPS: clip $id's $(basename "$src") is not a ….NN.DVR.mp4 capture, so it can't be renamed past the dedupe"; exit 1; }
  mkdir -p "$RESILIO_ROOT/$folder"
  cp --preserve=timestamps -- "$src" "$RESILIO_ROOT/$folder/$name"
  echo "Seeded clip $id -> $RESILIO_ROOT/$folder/$name"
done
# --apparent-size, because ZFS allocates a just-copied file late and plain du reads ~0.
[[ -n "$SCRATCH" ]] && echo "Scratch: $SCRATCH ($(du -sh --apparent-size "$SCRATCH" | cut -f1)) — removed when the harness stops"

# Backend on :8001 against the copy. Env vars win over the root .env (pydantic
# ranks the process env above the dotenv). Since env-unification the root .env
# carries LIVE detection/Gemini/Slack creds, so blank them here (empty wins over
# the dotenv) — the copy-DB dev backend must never score against the live DGX,
# egress a clip to Gemini, or post to Slack. (The empty resilio root already
# neuters ingest; this is defense-in-depth for anything that isn't scan-gated.)
# SQUADCAM_DEV_HUD=1 / SQUADCAM_DEV_AUTO_EDIT=1 turn detection on against the DGX router only,
# which has the owner's standing approval (AGENTS.md): the HUD icon calls and the
# verdict need dgx_configured (SQUADCAM_DETECT_ENABLED + the router URL), and the auto
# editor's junk cut needs that verdict's best_frame_ts. Every Gemini and Slack
# variable stays blank either way, so a DGX outage degrades instead of egressing.
# Without a switch, detection, HUD and the auto editor are off, whatever the root .env says.
STAGE_ENV="SQUADCAM_DETECT_ENABLED=false SQUADCAM_HUD_ENABLED=false SQUADCAM_AUTO_EDIT_ENABLED=false SQUADCAM_AUTO_EDIT_PROPOSALS=false SQUADCAM_DGX_BASE_URL= SQUADCAM_ASR_BASE_URL="
if [[ "${SQUADCAM_DEV_AUTO_EDIT:-}" == "1" ]]; then
  STAGE_ENV="SQUADCAM_DETECT_ENABLED=true SQUADCAM_HUD_ENABLED=true SQUADCAM_AUTO_EDIT_ENABLED=true SQUADCAM_AUTO_EDIT_PROPOSALS=true SQUADCAM_DGX_BASE_URL='$(dotenv_value SQUADCAM_DGX_BASE_URL)' SQUADCAM_ASR_BASE_URL='$(dotenv_value SQUADCAM_ASR_BASE_URL)'"
elif [[ "${SQUADCAM_DEV_HUD:-}" == "1" ]]; then
  STAGE_ENV="SQUADCAM_DETECT_ENABLED=true SQUADCAM_HUD_ENABLED=true SQUADCAM_AUTO_EDIT_ENABLED=false SQUADCAM_AUTO_EDIT_PROPOSALS=false SQUADCAM_DGX_BASE_URL='$(dotenv_value SQUADCAM_DGX_BASE_URL)' SQUADCAM_ASR_BASE_URL="
fi

# The EXIT trap removes this launch's scratch when the backend exits, a kill-session's
# SIGHUP included; SQUADCAM_DEV_SCRATCH (set on the session by `-e`) is also how --stop finds it.
CLEANUP=""
[[ -n "$SCRATCH" ]] && CLEANUP="trap 'rm -rf -- \\\"\\\$SQUADCAM_DEV_SCRATCH\\\"' EXIT; "
BACKEND_CMD="${CLEANUP}cd '$REPO/backend' && \
  SQUADCAM_PORT=$API_PORT SQUADCAM_HOST=0.0.0.0 \
  SQUADCAM_DB_PATH='$DEV_DB' \
  SQUADCAM_RESILIO_ROOT='$RESILIO_ROOT' \
  SQUADCAM_MEDIA_ROOT='$MEDIA_ROOT' \
  SQUADCAM_DEV_USER='$DEV_USER' \
  SQUADCAM_USE_HARDWARE_ENCODER=false \
  SQUADCAM_SLACK_BOT_TOKEN= SQUADCAM_SLACK_APP_TOKEN= SQUADCAM_SLACK_CHANNEL= SQUADCAM_SLACK_BROS_CHANNEL= \
  SQUADCAM_SLACK_OWNER_USER_ID= SQUADCAM_GEMINI_API_KEY= SQUADCAM_GEMINI_API_KEY_PAID= SQUADCAM_OPENAI_API_KEY_PAID= \
  $STAGE_ENV \
  uv run backend"

# Vite HMR, proxy /api -> the dev backend, bound to 0.0.0.0 for tailnet viewers.
VITE_CMD="cd '$REPO/frontend' && \
  SQUADCAM_API_PROXY='http://localhost:$API_PORT' \
  npm run dev -- --host"

tmux new-session -d -s "$SESSION" -e "SQUADCAM_DEV_SCRATCH=$SCRATCH" -n backend "bash -lc \"$BACKEND_CMD\""
tmux new-window  -t "$SESSION" -n vite      "bash -lc \"$VITE_CMD\""

echo
echo "  squadcam-dev up (tmux session '$SESSION')"
echo "  Frontend (HMR):  http://$TAILNET_HOST:$VITE_PORT     <- browse this; Sam too"
echo "  Dev API:         http://localhost:$API_PORT/api      (copy DB, safe to write)"
echo "  Attach logs:     tmux attach -t $SESSION   (Ctrl-b n switches backend<->vite)"
echo "  Stop:            scripts/dev-harness.sh --stop"
[[ -n "$SCRATCH" ]] && echo "  Scratch:         $SCRATCH"
echo
echo "  Edit any .tsx/.scss -> hot-reloads instantly. Restart only for backend changes."
