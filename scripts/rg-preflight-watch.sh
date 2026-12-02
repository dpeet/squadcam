#!/usr/bin/env bash
# rg-serving preflight 2.0, ready path: wait until an RG node that fits squadcam's
# min_ctx is free, or any hold (the owner's included) already serves Flash-Next with
# that context, then make the one owner-approved bulk call (30 min hold) through
# squadcam's own rg_bringup.bulk and record the response. The serving-hold trigger
# is DGX-side D43: since D36 a bring-up reuses such a hold, whoever placed it, and
# answers `ready` without placing one.
#
# Polls the DGX rg-api overview (read-only: sinfo/squeue) rather than calling bulk
# on a timer, because every bulk fallback posts to Slack and a free node is what
# makes bulk return `ready`. Stops after MAX_FALLBACKS races lost to someone else.
#
# Runs detached so it outlives any Claude session; the result file is the done
# marker, so a relaunch after it exists is a no-op (self-resuming otherwise):
#   tmux new-session -d -s kf-rg-preflight "scripts/rg-preflight-watch.sh"
#   tmux attach -t kf-rg-preflight      # watch; Ctrl-b d to detach
# Output: dev/rg-preflight/{watch.log,result.json}   (dev/ is gitignored)
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="${OUT_DIR:-$REPO_DIR/dev/rg-preflight}"
LOG="$OUT_DIR/watch.log"
RESULT="$OUT_DIR/result.json"
OVERVIEW_URL="${RG_OVERVIEW_URL:?set RG_OVERVIEW_URL to the router rg-api overview URL (e.g. https://host/api/rg/overview)}"
MIN_CTX="${SQUADCAM_RG_BRINGUP_MIN_CTX:-128000}"
POLL_S="${POLL_S:-300}"               # 5 min: node frees are hours apart
DEADLINE_S="${DEADLINE_S:-93600}"     # 26 h: the last busy GH200 frees ~06:35 EDT 2026-09-30
MAX_FALLBACKS="${MAX_FALLBACKS:-3}"   # each lost race is one Slack post

mkdir -p "$OUT_DIR"
log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" | tee -a "$LOG"; }

finish() { # finish <outcome> <response>; a non-JSON response is kept as a string
  local detail="$2"
  jq . >/dev/null 2>&1 <<<"$detail" || detail="$(jq -Rn --arg r "$detail" '$r')"
  jq -n --arg outcome "$1" --arg at "$(date -u +%FT%TZ)" --argjson detail "$detail" \
    '{outcome: $outcome, at: $at, response: $detail}' >"$RESULT"
  log "DONE outcome=$1 -> $RESULT"
  exit 0
}

if [[ -f "$RESULT" ]]; then
  log "result already recorded at $RESULT — nothing to do"
  exit 0
fi

start=$(date +%s)
fallbacks=0
log "watching $OVERVIEW_URL for a free node or serving hold with flash-next ctx >= $MIN_CTX (poll ${POLL_S}s)"
while (($(date +%s) - start < DEADLINE_S)); do
  overview="$(curl -fsS -m 60 "$OVERVIEW_URL" || true)"
  if [[ -z "$overview" ]]; then
    log "overview fetch failed — retrying next poll"
    sleep "$POLL_S"
    continue
  fi
  targets="$(jq -r --argjson min "$MIN_CTX" '
      [.nodes[] | {name, fits: [.profiles[]? | select(.family == "flash-next"
                                 and (.ctx_limit // 0) >= $min) | .id]}] as $fit
      | ([.nodes[] | select(.availability == "free") | .name as $n
          | select(any($fit[]; .name == $n and (.fits | length) > 0)) | "free:\($n)"]
       + [.holds[]? | select(.serving.state == "serving") | . as $h
          | select(any($fit[]; .name == $h.node and (.fits | index($h.serving.profile))))
          | "serving:\(.node)/\(.job)"]) | join(",")' <<<"$overview" || true)"
  if [[ -z "$targets" ]]; then
    log "nothing fitting free or serving ($(jq -r '[.nodes[] | "\(.name)=\(.availability)"] + [.holds[]? | "\(.job)@\(.node)=\(.serving.state // "-")"] | join(" ")' <<<"$overview" || echo '?'))"
    sleep "$POLL_S"
    continue
  fi

  log "ready to call: $targets — running the preflight bulk call"
  response="$(cd "$REPO_DIR/backend" && SQUADCAM_RG_BRINGUP_ENABLED=true SQUADCAM_RG_BRINGUP_DURATION=30m \
    SQUADCAM_RG_BULK_WAIT_S=900 uv run python -c '
import json, logging
logging.basicConfig(level=logging.INFO)
from squadcam_backend import rg_bringup
from squadcam_backend.config import get_settings
print(json.dumps(rg_bringup.bulk(get_settings()), default=str))' 2>>"$LOG" | tail -n 1 || true)"
  log "response: ${response:-<none>}"
  status="$(jq -r '.status // "none"' <<<"${response:-null}" 2>/dev/null || echo none)"
  case "$status" in
    ready) finish ready "$response" ;;
    fallback)
      fallbacks=$((fallbacks + 1))
      if ((fallbacks >= MAX_FALLBACKS)); then finish gave_up_after_fallbacks "$response"; fi
      ;;
    *) finish error "${response:-null}" ;;
  esac
  sleep "$POLL_S"
done
finish deadline_no_free_node null
