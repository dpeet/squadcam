"""D44 (DGX side, 2026-09-29): should the 27B on violet2 keep `auto-vision`?

Sends the same reanalysis bodies as bench_rg_vs_dgx.py (built by its `prepare`) two ways:
  router  -> the router's `auto-vision` alias, expected on an RG model (`X-Router-Lane: rg`)
  dgx     -> the Flash-Next id pinned through the router, expected on the DGX
             (`X-Router-Lane: dgx`; a pinned id only reaches a running instance, never a swap)
Both go through router-next on :8444, which places the call itself; a row served on another
lane than its leg expects is written with its headers and flagged `wrong_lane`.
Results land in bench-results/d44-27b-vs-dgx-2026-09-29/ (bench_rg_vs_dgx.py's own
files stay untouched). Run from backend/:
  uv run python ../scripts/bench_d44_router_lane.py 298,297,...
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("bench", SCRIPTS / "bench_rg_vs_dgx.py")
assert spec and spec.loader
bench: Any = importlib.util.module_from_spec(spec)  # a loaded script: no static attributes
spec.loader.exec_module(bench)

OUT = SCRIPTS.parent / "bench-results" / "d44-27b-vs-dgx-2026-09-29"
bench.RESULTS_DIR = OUT  # prepare() writes its manifest here, not over the 09-28 one
LEGS = {
    "router": "auto-vision",
    "dgx": "qwen3.8-flash-next",
}

LEG_LANES = {"router": "rg", "dgx": "dgx"}


def main() -> None:
    clip_ids = [int(c) for c in sys.argv[1].split(",")]
    base = bench.router_base()
    OUT.mkdir(parents=True, exist_ok=True)
    if not (OUT / "rg-vs-dgx-clips.json").exists():
        bench.prepare(clip_ids)
    manifest = json.loads((OUT / "rg-vs-dgx-clips.json").read_text())
    for leg, model in LEGS.items():
        out = OUT / f"{leg}.jsonl"
        done = {json.loads(line)["clip_id"] for line in out.open()} if out.exists() else set()
        for entry in manifest:
            clip_id = entry["clip_id"]
            if clip_id in done:
                continue
            payload = json.loads((bench.PAYLOAD_DIR / f"clip_{clip_id}.json").read_text())
            started = bench._now()
            try:
                result = bench.stream_request(base, bench._bench_body(payload, model))
            except (OSError, ValueError) as exc:  # record and move on: one bad clip shouldn't end the run
                result = {"error": repr(exc)}
            row = {"leg": leg, "clip_id": clip_id, "frames": entry["frames"], "started": started,
                   "headers": {}, **result}  # stream_request's X-Router-* headers, when it answered
            served = row["headers"].get("x-router-lane")
            row["wrong_lane"] = None if served is None else served != LEG_LANES[leg]  # None: no answer
            with out.open("a") as f:
                f.write(json.dumps(row) + "\n")
            print(f"[{leg}] clip {clip_id} frames {entry['frames']}: wall {row.get('wall_s')}s "
                  f"pt {row.get('prompt_tokens')} json={row.get('json_ok')} "
                  f"{row['headers'] or ''} {row.get('error', '')}", flush=True)


if __name__ == "__main__":
    main()
