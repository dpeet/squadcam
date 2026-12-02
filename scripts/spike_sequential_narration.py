"""Spike (2026-09-29): does separating perception from judgment, and walking the clip frame by frame
("codec-like": each step records only what changed since the previous frame), fix the owner-labeled
failures that single-shot 8-frame scoring makes?

Three variants, each scored with bench_detection_tuning.py's scorer (same jsonl row shape):
  dense1fps   today's single-shot prompt (battlefield-6.md), frames at 1 fps instead of 8 total.
              Isolates frame density.
  loggjudge   one perception call over the 1 fps frames that writes ONLY a timestamped event log,
              then a text-only judgment call on that log. Isolates the perception/judgment split.
  seqdelta    one call per frame showing the previous and the current frame plus the running log;
              each call writes only the changes. Then the same text-only judgment call. The owner's
              codec idea: time is accounted for step by step.

Frames come from the 2 fps reanalysis bodies bench_rg_vs_dgx.py `prepare` writes
(/tmp/kf-bench-payloads/clip_<id>.json), subsampled to --fps (default 1). Run from backend/:
  uv run python ../scripts/spike_sequential_narration.py <variant> <lane> --clips 297,294,290,296 --reps 1
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("tuning", SCRIPTS / "bench_detection_tuning.py")
assert spec and spec.loader
tuning = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tuning)
detect = tuning.detect

PERCEPTION_RULES = """Read the HUD yourself: kill-confirm skulls and KILL text in the centre, multi-kill banners (DOUBLE/TRIPLE KILL), the kill feed, score popups (+25 VEHICLE DAMAGE, VEHICLE DESTROYED), badges, event banners, the downed/death screen, the deploy map, and the equipped-weapon label in the lower-right HUD. An interaction or pickup prompt (Hold E to pick up, a weapon name over a crate) names an item on the ground, not the weapon in hand. A main battle tank (M1A2 SEPv3, Leo A4) is low and wide with one long main gun; an IFV (M3A3 Bradley, Strf 09 A4) is a taller, boxier troop carrier with a thin autocannon. Track whether the owner is on foot on the ground, in the air (freefall, parachute, riding an aircraft), or in a vehicle. Report only what a frame shows; do not guess."""

SEQ_SYSTEM = f"""You are building a running log of a Battlefield 6 gameplay clip, one frame at a time, the way a video codec stores only what changes between frames. Each turn you get the log so far, the previous frame, and the current frame with their times.

{PERCEPTION_RULES}

Respond with ONLY a JSON object:
- "changes": array of short strings, every new event or change visible in the current frame compared with the previous one (a kill confirm, a banner appearing, a hit marker, a death, a respawn, a jump, a landing, entering or leaving a vehicle, a weapon switch). Empty array if nothing changed.
- "state": one short line describing the owner right now: where they are (on foot / in the air / in which vehicle), the weapon in hand, and alive / downed / dead / deploy screen."""

LOG_SYSTEM = f"""You write the event log of a Battlefield 6 gameplay clip from frames sampled across it, each labeled `Frame at ~Ns`.

{PERCEPTION_RULES}

Respond with ONLY a JSON object:
- "events": array of {{"t": number, "event": string}} in time order: every kill confirm (with the victim name when readable), multi-kill banner, vehicle damage or destruction, badge, event banner, death or downed screen, respawn (and into what), jump, landing, vehicle entry or exit, and weapon switch, each with the frame time where it shows.
- "vehicles": array of short strings naming any vehicle the owner uses or destroys, with the evidence (HUD text or shape)."""

JUDGE_ADAPTER = """

ADAPTER: You are not shown frames on this run. You are given the clip's timestamped event log, written by an observer who watched the clip at one frame per second, in time order. Treat it as what the frames showed. `noticed` restates the log's key events; `segments` and `best_frame_ts` use its times."""


def _pairs(clip_id: int, fps: float) -> tuple[str, list[tuple[float, dict]]]:
    payload = json.loads((tuning.PAYLOAD_DIR / f"clip_{clip_id}.json").read_text())
    content = payload["messages"][1]["content"]
    context = content[0]["text"]
    frames: list[tuple[float, dict]] = []
    for label, image in zip(content[1::2], content[2::2], strict=True):
        m = re.search(r"~([\d.]+)s", label["text"])
        assert m, label["text"]
        ts = float(m.group(1))
        frames.append((ts, image))
    step = max(1, round(2.0 / fps))  # the payloads sample at 2 fps
    return context, frames[::step]


def _frame_content(frames: list[tuple[float, dict]]) -> list[dict]:
    out: list[dict] = []
    for ts, image in frames:
        m, s = divmod(int(ts), 60)
        out += [{"type": "text", "text": f"Frame at ~{ts:.1f}s ({m}:{s:02d}):"}, image]
    return out


def _call(base: str, model: str, messages: list[dict], *, thinking: bool, max_tokens: int = 4096) -> dict:
    body = {"model": model, "messages": messages, "temperature": 0, "max_tokens": max_tokens,
            "response_format": {"type": "json_object"}, "stream": True,
            "stream_options": {"include_usage": True}}
    if thinking:
        body["reasoning_effort"] = "low"  # production's setting
    else:
        body["chat_template_kwargs"] = {"enable_thinking": False}
    return tuning._send(base, body)


def _judge(base: str, model: str, context: str, log_text: str) -> dict:
    system = tuning._system_prompt("prod") + JUDGE_ADAPTER
    user = f"{context}\n\nEVENT LOG (clip time in seconds):\n{log_text}"
    return _call(base, model, [{"role": "system", "content": system},
                               {"role": "user", "content": user}], thinking=True)


def run_clip(variant: str, base: str, model: str, clip_id: int, fps: float = 1.0) -> dict:
    context, frames = _pairs(clip_id, fps)
    calls: list[dict] = []
    log_text = ""
    if variant == "dense1fps":
        r = _call(base, model, [{"role": "system", "content": tuning._system_prompt("prod")},
                                {"role": "user", "content": [{"type": "text", "text": context},
                                                             *_frame_content(frames)]}], thinking=True)
        calls.append(r)
        final = r
    elif variant == "loggjudge":
        r = _call(base, model, [{"role": "system", "content": LOG_SYSTEM},
                                {"role": "user", "content": [{"type": "text", "text": context},
                                                             *_frame_content(frames)]}], thinking=False)
        calls.append(r)
        out = r.get("output")
        log_text = json.dumps(out, indent=0) if isinstance(out, dict) else str(out)
        final = _judge(base, model, context, log_text)
        calls.append(final)
    else:  # seqdelta
        lines: list[str] = []
        prev: tuple[float, dict] | None = None
        for ts, image in frames:
            user: list[dict] = [{"type": "text", "text": context + "\n\nLOG SO FAR:\n" + ("\n".join(lines) or "(start of clip)")}]
            if prev is not None:
                user += [{"type": "text", "text": f"Previous frame (~{prev[0]:.1f}s):"}, prev[1]]
            user += [{"type": "text", "text": f"Current frame (~{ts:.1f}s):"}, image]
            r = _call(base, model, [{"role": "system", "content": SEQ_SYSTEM},
                                    {"role": "user", "content": user}], thinking=False, max_tokens=600)
            calls.append(r)
            answer = r.get("output")
            step: dict[str, Any] = answer if isinstance(answer, dict) else {}
            changes = "; ".join(step.get("changes") or [])
            lines.append(f"~{ts:.0f}s: {changes or 'no change'} | {step.get('state', '')}")
            prev = (ts, image)
        log_text = "\n".join(lines)
        final = _judge(base, model, context, log_text)
        calls.append(final)
    out = final.get("output")
    verdict = detect.validate_verdict(out) if isinstance(out, dict) else None
    p1 = {"wall_s": round(sum(c.get("wall_s") or 0 for c in calls), 2), "calls": len(calls),
          "json_ok": verdict is not None, "finish_reason": final.get("finish_reason"),
          "reasoning_chars": sum(c.get("reasoning_chars") or 0 for c in calls),
          "prompt_tokens": sum(c.get("prompt_tokens") or 0 for c in calls),
          "completion_tokens": sum(c.get("completion_tokens") or 0 for c in calls),
          "headers": final.get("headers"), "error": final.get("error")}
    return {"p1": p1, "final": verdict, "log": log_text, "frames": len(frames),
            "judge_output": out}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("variant", choices=("dense1fps", "loggjudge", "seqdelta"))
    ap.add_argument("lane", choices=sorted(tuning.LANES))
    ap.add_argument("--clips", required=True)
    ap.add_argument("--reps", type=int, default=1)
    # The fps sweep (0.5 / 1 / 2): frames come from the 2 fps reanalysis bodies, so 2 is the ceiling.
    ap.add_argument("--fps", type=float, default=1.0, choices=(0.5, 1.0, 2.0))
    args = ap.parse_args()
    base, model, _ = tuning.LANES[args.lane]
    # 1 fps keeps the original config name so earlier rows stay comparable.
    config = f"spike.{args.variant}.{args.lane}" + ("" if args.fps == 1.0 else f".fps{args.fps:g}")
    out = tuning.OUT / f"{config}.jsonl"
    done = set()
    if out.exists():
        done = {(r["clip_id"], r["rep"]) for r in map(json.loads, out.read_text().splitlines())}
    consecutive_bad = 0
    for rep in range(args.reps):
        for clip_id in map(int, args.clips.split(",")):
            if (clip_id, rep) in done:
                continue
            started = tuning._now()
            t0 = time.monotonic()
            row: dict[str, Any] = {"config": config, "shape": "spike", "lane": args.lane,
                                   "variant": args.variant, "clip_id": clip_id, "rep": rep, "started": started,
                                   **run_clip(args.variant, base, model, clip_id, args.fps)}
            row["elapsed_s"] = round(time.monotonic() - t0, 1)
            if lane := tuning.wrong_lane(args.lane, row["p1"].get("headers") or {}):
                sys.exit(f"[{config}] clip {clip_id} rep {rep} was served on lane {lane}, not "
                         f"{tuning.LANES[args.lane][2]}: stopping without writing the row")
            with out.open("a") as f:
                f.write(json.dumps(row) + "\n")
            # Same stop rule as bench_detection_tuning.run: 2 consecutive failures end the config,
            # because a dead server (e.g. a hold ending) otherwise writes a row of failures per clip.
            consecutive_bad = 0 if row["p1"]["json_ok"] else consecutive_bad + 1
            if consecutive_bad >= 2:
                sys.exit(f"[{config}] 2 consecutive failed outputs: config FAILED")
            v = row["final"] or {}
            print(f"[{config}] clip {clip_id} rep {rep}: {row['p1']['calls']} calls, wall {row['p1']['wall_s']}s, "
                  f"json {row['p1']['json_ok']} post {v.get('auto_post')} conf {v.get('confidence')} "
                  f"| {v.get('title')}", flush=True)


if __name__ == "__main__":
    main()
