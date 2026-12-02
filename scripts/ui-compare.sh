#!/usr/bin/env bash
# Before/after visual comparison of the frontend between two git refs — the check
# for a UI-library upgrade (e.g. @base-ui/react) that behavior tests can't see.
#
# Builds each ref's frontend/ into dev/ui-compare/<stamp>/{old,new} (gitignored),
# serves both with Vite on :5181 (old) and :5182 (new) against the running dev
# harness backend (:8001), screenshots the same UI states in each with
# frontend/visual-compare/, and pixel-diffs them with scripts/ui_compare_diff.py.
# Both builds hit the same backend at the same moment, so live data cancels out.
#
# Usage:  scripts/dev-harness.sh                 # first: backend :8001 on a DB copy
#         scripts/ui-compare.sh <old-ref> [new-ref]   # new-ref defaults to HEAD
#   e.g.  scripts/ui-compare.sh HEAD~1            # last commit was the upgrade
#
# Exit 0 = no visual difference; 1 = differences (red-marked PNGs in the printed
# diff dir); anything else = setup failure. Guide: docs/reference/e2e-testing.md.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OLD_REF="${1:?usage: scripts/ui-compare.sh <old-ref> [new-ref]}"
NEW_REF="${2:-HEAD}"
API="http://localhost:8001"
WORK="$REPO/dev/ui-compare/$(date +%Y%m%d-%H%M%S)"

curl -sf -o /dev/null "$API/api/me" || { echo "dev harness backend not answering on $API — run scripts/dev-harness.sh first"; exit 2; }

PIDS=()
cleanup() { for p in "${PIDS[@]}"; do kill "$p" 2>/dev/null || true; done; }
trap cleanup EXIT

serve() {  # serve <name> <ref> <port>
  local dir="$WORK/$1"
  mkdir -p "$dir"
  git -C "$REPO" archive "$2" frontend | tar -x -C "$dir"
  echo "[$1] $2: npm ci, @base-ui/react $(jq -r '.packages["node_modules/@base-ui/react"].version // "?"' "$dir/frontend/package-lock.json")"
  (cd "$dir/frontend" && npm ci --silent --no-audit --no-fund >/dev/null 2>&1)
  # Pass both because a pre-rename ref's vite.config.ts still reads KF_API_PROXY.
  (cd "$dir/frontend" && KF_API_PROXY="$API" SQUADCAM_API_PROXY="$API" exec npx vite --port "$3" --strictPort >"$dir/vite.log" 2>&1) &
  PIDS+=($!)
  for _ in $(seq 1 60); do curl -sf -o /dev/null "http://localhost:$3/" && return 0; sleep 1; done
  echo "[$1] Vite on :$3 never came up — see $dir/vite.log"; exit 2
}

serve old "$OLD_REF" 5181
serve new "$NEW_REF" 5182

for side in old new; do
  port=$([[ $side == old ]] && echo 5181 || echo 5182)
  mkdir -p "$WORK/shots/$side"
  (cd "$REPO/frontend" && SHOT_DIR="$WORK/shots/$side" SHOT_BASE="http://localhost:$port" \
    npx playwright test -c visual-compare/playwright.config.ts) || { echo "capture failed on $side ($port)"; exit 2; }
done

echo
echo "Diff ($OLD_REF -> $NEW_REF), screenshots in $WORK/shots, red-marked changes in $WORK/diff:"
uv run -q "$REPO/scripts/ui_compare_diff.py" "$WORK/shots/old" "$WORK/shots/new" "$WORK/diff"
