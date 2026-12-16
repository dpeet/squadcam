"""Benchmark the app's real clip-reanalysis VLM request: a shared GPU cluster GH200 vs DGX Spark.

Decides whether bursting squadcam batches to an RG GPU beats the DGX. Sends the
exact reanalysis body production builds (detect.build_messages +
detect.build_vlm_payload, 2 fps frames capped at reanalyze_max_frames, the clip's
stored transcript, no owner note — like the 2026-09-27 42-clip batch), with the
benchmark overrides the comparison needs: temperature 0, explicit
enable_thinking=false, and streaming so prefill and decode separate.

Steps (run from backend/ so the app package imports):
  uv run python ../scripts/bench_rg_vs_dgx.py prepare --clips 296,295,...
  uv run python ../scripts/bench_rg_vs_dgx.py run rg
  uv run python ../scripts/bench_rg_vs_dgx.py run dgx
  uv run python ../scripts/bench_rg_vs_dgx.py report   # -> rg-vs-dgx-generated.md

`prepare` writes each clip's request body once, so both hosts get byte-identical
frames and text. Requests are strictly sequential. Both hosts go through the DGX router
(router-next, :8444), which places the call itself: `run rg` needs an RG hold serving the
model and `run dgx` needs the DGX serving it, and a request served on the other lane stops
the run (see HOSTS).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlmodel import Session

from squadcam_backend.auto_edit import analysis_rendition_path
from squadcam_backend.config import get_settings
from squadcam_backend.db import engine
from squadcam_backend.detect import (
    _REANALYZE_ADAPTER,
    EDIT_MAX_TOKENS,
    _clip_length_line,
    _parse_content,
    build_messages,
    build_roster_context,
    build_vlm_payload,
    edit_adapter_on,
    load_prompt,
    sample_frames,
    verdict_response_format,
)
from squadcam_backend.dgx_http import UNATTENDED, bench_session_key, dgx_request
from squadcam_backend.hud.timeline import facts_block
from squadcam_backend.models import Clip, Game
from squadcam_backend.probe import probe_duration

RESULTS_DIR = Path(__file__).resolve().parent.parent / "bench-results"
# Request bodies are ~10 MB each, so they stay out of the repo.
PAYLOAD_DIR = Path(tempfile.gettempdir()) / "kf-bench-payloads"
# The DGX router (router-next). A chat call can't pick a node, so each host is the router lane
# (X-Router-Lane: dgx, rg, or a shared-cluster lane) the run expects; a request served on another lane stops the
# run, because its timing would land in the wrong column. A pinned model id only reaches an
# instance already running it (no swap); with none running the router answers 503 no_capacity.
HOSTS = {
    "rg": {"model": "qwen3.8-flash-next", "lane": "rg"},
    "dgx": {"model": "qwen3.8-flash-next", "lane": "dgx"},
}
REQUEST_TIMEOUT_S = 900.0


def router_base() -> str:
    """Router OpenAI-compatible `/v1` base built from `SQUADCAM_DGX_BASE_URL` (set without `/v1`)."""
    raw = (get_settings().dgx_base_url or "").strip().rstrip("/")
    if not raw:
        sys.exit("SQUADCAM_DGX_BASE_URL is not set (e.g. https://host:8444, without /v1)")
    return raw if raw.endswith("/v1") else f"{raw}/v1"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _get_json(url: str, timeout: float = 15.0) -> Any:
    with urllib.request.urlopen(dgx_request(url, "bench"), timeout=timeout) as resp:
        return json.load(resp)


def prepare(clip_ids: list[int]) -> None:
    """Build each clip's reanalysis body with the app's own builders, save it."""
    settings = get_settings()
    PAYLOAD_DIR.mkdir(parents=True, exist_ok=True)
    manifest = []
    for clip_id in clip_ids:
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            assert clip is not None and clip.web_rendition_path, clip_id
            # The untouched rendition, because duration_s is the source's.
            rendition = analysis_rendition_path(clip, settings)
            assert rendition is not None, clip_id
            context = build_roster_context(clip, session)
            game = session.get(Game, clip.game_id) if clip.game_id else None
            game_name = game.name if game else None
            transcript = (clip.detection_json or {}).get("transcript")
            duration = clip.duration_s or probe_duration(rendition) or 0.0
            # The context, prompt, budget and schema reanalyze_clip builds from one
            # adapter decision.
            adapter = edit_adapter_on(settings, game_name)
            if adapter and (length_line := _clip_length_line(clip.duration_s)):
                context += f"\n{length_line}"
            if hud_facts := facts_block(clip.hud_events_json):
                context += f"\n\n{hud_facts}"
        prompt, *_ = load_prompt(settings, game_name, edit_adapter=adapter)
        # Same frame count rule as reanalyze_clip.
        n = min(settings.reanalyze_max_frames, max(1, math.ceil(duration * settings.reanalyze_fps)))
        with tempfile.TemporaryDirectory(prefix="kf-bench-") as tmp:
            frames = sample_frames(rendition, n, Path(tmp))
            assert frames, f"no frames for clip {clip_id}"
            messages = build_messages(prompt + _REANALYZE_ADAPTER, context, frames, transcript)
        payload = build_vlm_payload(
            messages, "__MODEL__", settings, EDIT_MAX_TOKENS if adapter else None,
            response_format=verdict_response_format(edit_adapter=adapter),
        )
        path = PAYLOAD_DIR / f"clip_{clip_id}.json"
        path.write_text(json.dumps(payload))
        entry = {
            "clip_id": clip_id, "game": game_name, "duration_s": round(duration, 1),
            "frames": len(frames), "had_transcript": bool(transcript),
            "payload_mb": round(path.stat().st_size / 1e6, 2),
        }
        manifest.append(entry)
        print(json.dumps(entry), flush=True)
    RESULTS_DIR.mkdir(exist_ok=True)
    (RESULTS_DIR / "rg-vs-dgx-clips.json").write_text(json.dumps(manifest, indent=1) + "\n")


def _bench_body(payload: dict, model: str) -> dict:
    """Production body plus the comparison's fixed overrides."""
    body = dict(payload)
    body.update(
        model=model,
        temperature=0,
        chat_template_kwargs={"enable_thinking": False},
        stream=True,
        stream_options={"include_usage": True},
    )
    return body


def _warmup_body(payload: dict, model: str) -> dict:
    """A 1-frame request: system prompt + context text + the first image."""
    body = _bench_body(payload, model)
    system, user = payload["messages"]
    first_image = next(p for p in user["content"] if p["type"] == "image_url")
    body["messages"] = [system, {"role": "user", "content": [user["content"][0], first_image]}]
    return body


def stream_request(base: str, body: dict) -> dict:
    """POST one streamed chat completion; return client-side timings and the output.

    t_send is taken before urlopen, so upload + prefill both land in TTFT, which
    is the real cost a burst pays.
    """
    data = json.dumps(body).encode("utf-8")
    req = dgx_request(
        f"{base}/chat/completions", "bench", data=data, method="POST",
        headers={"Content-Type": "application/json", **UNATTENDED,
                 "x-session-affinity": bench_session_key()},
    )
    content: list[str] = []
    headers: dict[str, str] = {}
    stream_error = None
    reasoning_chars = 0
    usage: dict = {}
    finish = None
    t_first = t_last = None
    t_send = time.monotonic()
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_S) as resp:
        headers = {k.lower(): v for k, v in resp.headers.items() if k.lower().startswith("x-router")}
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            chunk = line[5:].strip()
            if chunk == "[DONE]":
                break
            obj = json.loads(chunk)
            if obj.get("error"):
                # router-next ends a stream that fails or is preempted after its first
                # byte with one `error` event (DESIGN.md "Forwarding"): not an answer.
                stream_error = obj["error"]
                break
            if obj.get("usage"):
                usage = obj["usage"]
            for choice in obj.get("choices") or []:
                delta = choice.get("delta") or {}
                reasoning_chars += len(delta.get("reasoning") or delta.get("reasoning_content") or "")
                if delta.get("content"):
                    now = time.monotonic()
                    t_first = t_first or now
                    t_last = now
                    content.append(delta["content"])
                if choice.get("finish_reason"):
                    finish = choice["finish_reason"]
    t_end = time.monotonic()
    text = "".join(content)
    completion = usage.get("completion_tokens")
    decode = None
    if t_first and t_last and completion and completion > 1 and t_last > t_first:
        decode = round((completion - 1) / (t_last - t_first), 1)
    parsed = None if stream_error else _parse_content(text)
    result = {
        "payload_mb": round(len(data) / 1e6, 2),
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": completion,
        "ttft_s": round(t_first - t_send, 2) if t_first else None,
        "decode_tok_s": decode,
        "wall_s": round(t_end - t_send, 2),
        "finish_reason": finish,
        "reasoning_chars": reasoning_chars,
        "json_ok": parsed is not None,
        "output": parsed if parsed is not None else (None if stream_error else text),
        "headers": headers,
    }
    if stream_error:
        # No output and an `error`, so bench_detection_tuning retries it as unanswered.
        result["error"] = f"stream error: {json.dumps(stream_error)[:300]}"
    return result


def wrong_lane(host: str, result: dict) -> str | None:
    """The lane the router served on, when it isn't the one `host` benches; else None.
    A 200 with no lane header reads as wrong ("none"), because only router-next answers here."""
    lane = result.get("headers", {}).get("x-router-lane")
    return None if lane == HOSTS[host]["lane"] else str(lane or "none")


def run(host: str) -> None:
    cfg = HOSTS[host]
    base = router_base()
    manifest = json.loads((RESULTS_DIR / "rg-vs-dgx-clips.json").read_text())
    out = RESULTS_DIR / f"rg-vs-dgx-{host}.jsonl"
    events = RESULTS_DIR / "rg-vs-dgx-events.jsonl"

    def event(kind: str, **kw: object) -> None:
        with events.open("a") as f:
            f.write(json.dumps({"ts": _now(), "host": host, "event": kind, **kw}) + "\n")

    first = json.loads((PAYLOAD_DIR / f"clip_{manifest[0]['clip_id']}.json").read_text())
    try:
        warm = stream_request(base, _warmup_body(first, cfg["model"]))
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        event("error", phase="warmup", error=repr(exc))
        sys.exit(f"{host} warm-up failed: {exc!r} — stopping, no retry")
    event("warmup", **{k: v for k, v in warm.items() if k != "output"})
    if (lane := wrong_lane(host, warm)) is not None:
        sys.exit(f"{host} warm-up was served on lane {lane}, not {cfg['lane']} — stopping")
    print(f"[{host}] warm-up {warm['wall_s']}s", flush=True)

    for entry in manifest:
        clip_id = entry["clip_id"]
        payload = json.loads((PAYLOAD_DIR / f"clip_{clip_id}.json").read_text())
        if payload.get("response_format", {}).get("type") != "json_schema":
            # A body prepared before verdict calls carried the schema isn't what
            # production sends.
            sys.exit(f"clip {clip_id}'s body predates the verdict schema: rerun `prepare`")
        started = _now()
        try:
            result = stream_request(base, _bench_body(payload, cfg["model"]))
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            event("error", clip_id=clip_id, error=repr(exc))
            sys.exit(f"{host} clip {clip_id} failed: {exc!r} — stopping, no retry")
        if (lane := wrong_lane(host, result)) is not None:
            event("wrong_lane", clip_id=clip_id, lane=lane, headers=result["headers"])
            sys.exit(f"{host} clip {clip_id} was served on lane {lane}, not {cfg['lane']} — "
                     "stopping without writing the row")
        row = {"host": host, "clip_id": clip_id, "frames": entry["frames"], "started": started,
               **result}
        with out.open("a") as f:
            f.write(json.dumps(row) + "\n")
        print(f"[{host}] clip {clip_id}: ttft {row['ttft_s']}s decode {row['decode_tok_s']} tok/s "
              f"wall {row['wall_s']}s pt {row['prompt_tokens']} ct {row['completion_tokens']} "
              f"{row['finish_reason']} json={row['json_ok']}", flush=True)


RG_COLD_START_S = 360  # Slurm request -> first answer, per the burst plan


def _mean(xs: list) -> float:
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else float("nan")


def report() -> None:
    """Numbers tables + side-by-side outputs; the agreement verdict is written by hand."""
    rows = {h: {r["clip_id"]: r for r in map(json.loads, (RESULTS_DIR / f"rg-vs-dgx-{h}.jsonl")
                                                  .read_text().splitlines())} for h in HOSTS}
    manifest = json.loads((RESULTS_DIR / "rg-vs-dgx-clips.json").read_text())
    rg_wall = _mean([r["wall_s"] for r in rows["rg"].values()])
    dgx_wall = _mean([r["wall_s"] for r in rows["dgx"].values()])
    break_even = math.ceil(RG_COLD_START_S / (dgx_wall - rg_wall))
    lines = [
        (
            f"**Mean wall per clip: GH200 {rg_wall:.1f} s vs DGX {dgx_wall:.1f} s "
            f"({dgx_wall / rg_wall:.1f}x faster on the GH200); break-even batch is "
            f"{break_even} clips** with a {RG_COLD_START_S} s cold RG start."
        ),
        "",
        "## Per clip",
        "",
        (
            "| clip | frames | prompt tok | compl tok RG / DGX | RG TTFT s | RG tok/s "
            "| RG wall s | DGX TTFT s | DGX tok/s | DGX wall s |"
        ),
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for e in manifest:
        rg, dgx = rows["rg"][e["clip_id"]], rows["dgx"][e["clip_id"]]
        lines.append(
            f"| {e['clip_id']} | {e['frames']} | {rg['prompt_tokens']} | "
            f"{rg['completion_tokens']} / {dgx['completion_tokens']} | {rg['ttft_s']} | "
            f"{rg['decode_tok_s']} | {rg['wall_s']} | {dgx['ttft_s']} | {dgx['decode_tok_s']} | "
            f"{dgx['wall_s']} |"
        )
    lines += ["", "## Totals and means", "",
              ("| host | clips | total wall s | mean wall s | mean TTFT s | mean decode tok/s "
               "| prompt tok | compl tok |"),
              "|---|---|---|---|---|---|---|---|"]
    for h in HOSTS:
        rs = list(rows[h].values())
        lines.append(
            f"| {h} | {len(rs)} | {sum(r['wall_s'] for r in rs):.1f} | "
            f"{_mean([r['wall_s'] for r in rs]):.1f} | {_mean([r['ttft_s'] for r in rs]):.1f} | "
            f"{_mean([r['decode_tok_s'] for r in rs]):.1f} | "
            f"{sum(r['prompt_tokens'] for r in rs)} | {sum(r['completion_tokens'] for r in rs)} |"
        )
    lines += [
        "",
        (
            f"GH200-over-DGX mean wall ratio: {rg_wall / dgx_wall:.3f} (DGX/GH200 = "
            f"{dgx_wall / rg_wall:.2f}). Break-even: ceil({RG_COLD_START_S} / "
            f"({dgx_wall:.1f} - {rg_wall:.1f})) = {break_even} clips."
        ),
        "",
        "## Output quality flags",
        "",
    ]
    for h in HOSTS:
        bad = [r for r in rows[h].values()
               if not r["json_ok"] or r["finish_reason"] != "stop" or r["reasoning_chars"]]
        lines.append(f"- {h}: {len(bad)} of {len(rows[h])} requests non-JSON, not `stop`, "
                     f"or carrying reasoning" + (f" ({[r['clip_id'] for r in bad]})" if bad else ""))
    lines += ["", "## Outputs side by side", ""]
    for e in manifest:
        lines.append(f"### Clip {e['clip_id']} ({e['game']}, {e['duration_s']} s)")
        lines.append("")
        for h in HOSTS:
            o = rows[h][e["clip_id"]]["output"]
            if isinstance(o, dict):
                segs = "; ".join(f"{s.get('start')}-{s.get('end')}s {s.get('text')}"
                                 for s in o.get("segments") or [])
                lines.append(f"- **{h}**: *{o.get('title')}* — {o.get('caption')} "
                             f"Segments: {segs}")
            else:
                lines.append(f"- **{h}**: (non-JSON) {str(o)[:300]}")
        lines.append("")
    (RESULTS_DIR / "rg-vs-dgx-generated.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:1]))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--clips", required=True, help="comma-separated clip ids, in run order")
    r = sub.add_parser("run")
    r.add_argument("host", choices=sorted(HOSTS))
    sub.add_parser("report")
    args = ap.parse_args()
    if args.cmd == "prepare":
        prepare([int(c) for c in args.clips.split(",")])
    elif args.cmd == "run":
        run(args.host)
    else:
        report()


if __name__ == "__main__":
    main()
