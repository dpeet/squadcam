"""Detection tuning (2026-09-29): prompt x reasoning effort x model/lane against the owner's labels.

Builds the app's real requests once, then replays them per config so only the axis under test
changes. Two request shapes:
  live       detect_clip's pass 1 as production sends it today: detect_fps sampling capped at
             detect_max_frames, the roster context, the HUD facts block when the clip has one,
             and the stored timestamped transcript; plus, only when production would run it
             (detect_rescore_threshold > 0, auto_post false and confidence under it), the dense
             rescore (maybe_rescore)
  reanalyze  the 2 fps reanalysis body bench_rg_vs_dgx.py `prepare` writes (clip_<id>.json)
Plus a gemini shape: the app's own call_gemini_vlm on the full rendition, PAID key only.

Run from backend/ (the app package imports):
  uv run python ../scripts/bench_detection_tuning.py prepare --clips 297,294,290,296
  uv run python ../scripts/bench_detection_tuning.py run <config> --clips 297,294 --reps 3
  uv run python ../scripts/bench_detection_tuning.py score
Rows append to bench-results/detection-tuning-2026-09-29/<config>[.<tag>].jsonl; a rerun skips
the (clip, rep) pairs already there whose system-prompt and payload hashes match the current ones,
so a stopped run resumes, and refuses to append beside rows made from a different prompt or
payload (pass --tag for a fresh file).

A config's prompt part names a prompt SET (PROMPT_SETS): `prod` is production's load_prompt for
each clip's game; a candidate set maps game slugs to candidate files, so a PEAK clip and a BF6
clip in one run each get their own prompt.
  uv run python ../scripts/bench_detection_tuning.py prepare --clips 297,294,136
  uv run python ../scripts/bench_detection_tuning.py run live.router.prod.prod --clips ... --reps 3
  uv run python ../scripts/bench_detection_tuning.py run live.router.cand3.prod --clips ... --reps 3
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import re
import secrets
import statistics
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any, Self

from sqlmodel import Session

from squadcam_backend import detect
from squadcam_backend.auto_edit import analysis_rendition_path
from squadcam_backend.config import get_settings
from squadcam_backend.db import engine
from squadcam_backend.dgx_http import dgx_request
from squadcam_backend.hud.games import game_slug
from squadcam_backend.hud.timeline import facts_block
from squadcam_backend.models import Clip, Game
from squadcam_backend.probe import probe_duration

SCRIPTS = Path(__file__).resolve().parent
REPO = SCRIPTS.parent
OUT = REPO / "bench-results" / "detection-tuning-2026-09-29"
PAYLOAD_DIR = Path(tempfile.gettempdir()) / "kf-bench-payloads"
PROMPTS = REPO / "backend" / "src" / "squadcam_backend" / "prompts"
SETTINGS = get_settings()

RAISED_MAX_TOKENS = 16384  # because reasoning shares max_tokens with the JSON body


def _router_base() -> str:
    """Router OpenAI-compatible `/v1` base built from `SQUADCAM_DGX_BASE_URL` (set without `/v1`)."""
    raw = (SETTINGS.dgx_base_url or "").strip().rstrip("/")
    if not raw:
        sys.exit("SQUADCAM_DGX_BASE_URL is not set (e.g. https://host:8444, without /v1)")
    return raw if raw.endswith("/v1") else f"{raw}/v1"


# lane -> (base URL or None for SQUADCAM_DGX_BASE_URL, model id, expected X-Router-Lane). Router
# lanes go through router-next, which places the call itself (a chat call can't pick a node), so
# run() stops before writing a row served on any other lane than expected; None expected = not
# routed (the ssh tunnel) or any lane (the `auto-vision` alias). A pinned id only reaches an
# instance already running it, never a swap.
LANES: dict[str, tuple[str | None, str, str | None]] = {
    "dgx-flash-vllm": (None, "qwen3.8-flash-next", "dgx"),
    "dgx-27b": (None, "qwen3.8-27b", "dgx"),
    "router": (None, "auto-vision", None),
    # 27B and Swift1.5 27B on an RG node (violet2 in the 2026-11-01 runs).
    "v2-27b": (None, "qwen3.8-27b", "rg"),
    "v2-swift27b": (None, "swift1.5-27b", "rg"),
    # UkisAI Swift1.5 Flash-Next NVFP4 on the DGX's sglang, a campaign container bound to DGX
    # loopback :30022 while production's Flash-Next is unloaded; reached via `ssh -L 30022:...`.
    "dgx-swiftfn": ("http://127.0.0.1:30022/v1", "swift1.5-flash-next", None),
}


def wrong_lane(lane: str, headers: dict[str, str]) -> str | None:
    """The X-Router-Lane a request was served on, when `lane` expects a different one; else
    None, including for a request with no lane header (an error row: nothing was served)."""
    expected = LANES[lane][2]
    served = next((v for k, v in headers.items() if k.lower() == "x-router-lane"), None)
    return None if expected is None or served is None or served == expected else served


# Prompt sets: None = production's own detect.load_prompt for the clip's game (battlefield-6.md
# for BF6, detect.md otherwise). A candidate set maps a game slug to its file, DEFAULT_GAME_KEY to
# the file for every other game, and a game it doesn't cover gets production's prompt. Files are
# checked when a clip needs one, so a set can name a file that is still being written.
DEFAULT_GAME_KEY = "*"
CANDIDATES = PROMPTS / "candidates"
PROMPT_SETS: dict[str, dict[str, Path] | None] = {
    "prod": None,
    "cand1": {"battlefield-6": CANDIDATES / "battlefield-6.cand1.md"},
    "cand2": {"battlefield-6": CANDIDATES / "battlefield-6.cand2.md"},
    "cand3": {"battlefield-6": CANDIDATES / "battlefield-6.cand3.md",
              DEFAULT_GAME_KEY: CANDIDATES / "detect.cand3.md"},
    "cand4": {"battlefield-6": CANDIDATES / "battlefield-6.cand4.md",
              DEFAULT_GAME_KEY: CANDIDATES / "detect.cand4.md"},
    "cand5": {"battlefield-6": CANDIDATES / "battlefield-6.cand5.md",
              DEFAULT_GAME_KEY: CANDIDATES / "detect.cand5.md"},
}
# Bumped when prepare's payload shape changes; run() refuses older payloads, because a v1 payload
# is the 8-frame era without the HUD block and would silently bench the wrong request.
PAYLOAD_VERSION = 2
# effort: "prod" = production's body untouched (reasoning_effort low, server-default thinking);
# "none" = thinking off explicitly (the D44 bench body); low/medium/high = thinking on at that
# effort with RAISED_MAX_TOKENS.
CONFIGS: dict[str, dict[str, Any]] = {}
for _lane in LANES:
    for _prompt in PROMPT_SETS:
        for _effort in ("prod", "none", "low", "medium", "high", "xhigh"):
            for _shape in ("live", "reanalyze"):
                CONFIGS[f"{_shape}.{_lane}.{_prompt}.{_effort}"] = {
                    "shape": _shape, "lane": _lane, "prompt": _prompt, "effort": _effort}
for _prompt in PROMPT_SETS:
    CONFIGS[f"gemini.paid.{_prompt}"] = {"shape": "gemini", "lane": "gemini-paid",
                                         "prompt": _prompt, "effort": "n/a"}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _get_json(url: str) -> Any:
    with urllib.request.urlopen(dgx_request(url, "bench"), timeout=15) as resp:
        return json.load(resp)


def _frames_b64(frames: list[tuple[Path, float]]) -> list[list]:
    return [[base64.b64encode(p.read_bytes()).decode("ascii"), ts] for p, ts in frames]


def _unpack(frames: list[list], dest: Path) -> list[tuple[Path, float]]:
    out = []
    for i, (b64, ts) in enumerate(frames):
        p = dest / f"f_{i:04d}.jpg"
        p.write_bytes(base64.b64decode(b64))
        out.append((p, ts))
    return out


def prepare(clip_ids: list[int]) -> None:
    """Per clip: pass 1's user content exactly as detect_clip builds it, so every prompt set
    replays byte-identical user content. Reads the app DB read-only (run it against a .backup
    copy via SQUADCAM_DB_PATH, never the live file); the HUD facts and transcript are frozen into the
    payload because they exist only in that DB."""
    PAYLOAD_DIR.mkdir(parents=True, exist_ok=True)
    threshold = SETTINGS.detect_rescore_threshold
    for clip_id in clip_ids:
        with Session(engine) as session:
            clip = session.get(Clip, clip_id)
            assert clip is not None and clip.web_rendition_path, clip_id
            game = session.get(Game, clip.game_id) if clip.game_id else None
            game_name = game.name if game else None
            roster = detect.build_roster_context(clip, session)
            # detect_clip appends the block whenever the clip HAS a HUD record, whatever
            # hud_enabled says now (that flag gates the scan, not the prompt).
            hud_facts = facts_block(clip.hud_events_json)
            # Production's choice on this host's settings, because the server's .env turns the auto
            # editor on (SQUADCAM_AUTO_EDIT_ENABLED), so prod's pass 1 sends the edit adapter, its
            # clip-length line and EDIT_MAX_TOKENS; run prepare where that .env applies.
            adapter = detect.edit_adapter_on(SETTINGS, game_name)
            length_line = detect._clip_length_line(clip.duration_s) if adapter else ""
            rec = {
                "payload_version": PAYLOAD_VERSION,
                "clip_id": clip_id, "game": game_name,
                # The untouched rendition, because duration_s is the source's.
                "rendition": str(analysis_rendition_path(clip)), "duration_s": clip.duration_s,
                "roster_context": roster, "hud_facts": hud_facts,
                "context": roster + (f"\n{length_line}" if length_line else "")
                + (f"\n\n{hud_facts}" if hud_facts else ""),
                "gemini_context": detect.build_roster_context(clip, session, first_name_only=True),
                # What production sent on this clip's last detection (detect_clip stores it).
                "transcript": (clip.detection_json or {}).get("transcript"),
                "edit_adapter": adapter,
            }
        rendition = Path(rec["rendition"])
        sampled_duration = rec["duration_s"] or probe_duration(rendition)
        n, capped = detect.frames_for_rate(sampled_duration, SETTINGS.detect_fps,
                                           SETTINGS.detect_max_frames)
        with tempfile.TemporaryDirectory(prefix="kf-tune-") as tmp:
            p1 = detect.sample_frames(rendition, n, Path(tmp))
            assert p1, f"clip {clip_id}: no frames sampled from {rendition}"
            p2: list[tuple[Path, float]] = []
            if threshold > 0 and SETTINGS.detect_rescore_frames > 0:  # maybe_rescore's skip rule
                d = Path(tmp) / "dense"
                d.mkdir()
                p2 = detect.sample_frames_dense(rendition, SETTINGS.detect_rescore_frames, d,
                                                rec["duration_s"])
            rec["p1"], rec["p2"] = _frames_b64(p1), _frames_b64(p2)
        rec["sampling"] = {
            "fps_configured": SETTINGS.detect_fps, "max_frames": SETTINGS.detect_max_frames,
            "frames": len(p1), "capped": capped,
            "fps": round(len(p1) / sampled_duration, 3) if sampled_duration else None,
            "rescore_threshold": threshold,
        }
        (PAYLOAD_DIR / f"live_{clip_id}.json").write_text(json.dumps(rec))
        print(f"clip {clip_id} ({rec['game']}): p1 {len(p1)} frames (fps {SETTINGS.detect_fps}, "
              f"cap {SETTINGS.detect_max_frames}, capped {capped}), p2 {len(p2)} frames, "
              f"hud={bool(hud_facts)}, transcript={bool(rec['transcript'])}", flush=True)


def _sha256(data: str | bytes) -> str:
    return hashlib.sha256(data.encode("utf-8") if isinstance(data, str) else data).hexdigest()


def system_prompt(set_name: str, game: str | None, edit_adapter: bool) -> tuple[str, str]:
    """(text, source path) of the system prompt a prompt set gives a clip of `game`, with the
    edit adapter appended when the prepared payload says production sends it. A candidate
    file that does not exist ends the run, never falls back silently."""
    files = PROMPT_SETS[set_name]
    slug = game_slug(game)
    path = None if files is None else files.get(slug or "") or files.get(DEFAULT_GAME_KEY)
    if path is None:
        text, _digest, source, _fallback = detect.load_prompt(SETTINGS, game, edit_adapter=edit_adapter)
        return text, source
    if not path.is_file():
        sys.exit(f"prompt set {set_name!r} names {path} for game {game!r}, and it does not exist")
    text = path.read_text(encoding="utf-8")
    if edit_adapter:  # the same suffix load_prompt appends
        text += "\n\n" + detect._EDIT_ADAPTER.read_text(encoding="utf-8")
    return text, str(path)


def load_payload(clip_id: int) -> tuple[dict, str]:
    """The prepared live payload and the sha256 of its bytes."""
    path = PAYLOAD_DIR / f"live_{clip_id}.json"
    if not path.is_file():
        sys.exit(f"no payload {path}: run `prepare --clips {clip_id}` first")
    raw = path.read_bytes()
    rec = json.loads(raw)
    if rec.get("payload_version") != PAYLOAD_VERSION:
        sys.exit(f"{path} is payload v{rec.get('payload_version', 1)}, need v{PAYLOAD_VERSION}: "
                 f"rerun `prepare --clips {clip_id}`")
    return rec, _sha256(raw)


def _body(messages: list[dict], cfg: dict, model: str, max_tokens: int | None = None,
          fmt: dict | None = None) -> dict:
    body = detect.build_vlm_payload(messages, model, SETTINGS, max_tokens, fmt)
    body.update(temperature=0, stream=True, stream_options={"include_usage": True})
    effort = cfg["effort"]
    if effort == "none":
        body["chat_template_kwargs"] = {"enable_thinking": False}
    elif effort in ("low", "medium", "high", "xhigh"):
        body.update(reasoning_effort=effort, max_tokens=RAISED_MAX_TOKENS,
                    chat_template_kwargs={"enable_thinking": True})
    return body


_last_headers: dict[str, str] = {}
_last_model: list[str] = []  # the `model` the answering server put in its stream chunks
_real_urlopen = urllib.request.urlopen


class _ModelSniffer:
    """Wraps the streamed response so the answering model id (each SSE chunk's `model`, which a
    router alias like auto-vision resolves to the serving model) is recorded without changing
    what bench_rg_vs_dgx.stream_request reads."""

    def __init__(self, resp: Any) -> None:
        self._resp = resp
        self.headers = resp.headers

    def __enter__(self) -> Self:
        self._resp.__enter__()
        return self

    def __exit__(self, *exc: object) -> None:
        self._resp.__exit__(*exc)

    def __iter__(self):
        for raw in self._resp:
            if not _last_model:
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("data:") and line[5:].strip() != "[DONE]":
                    try:
                        model = json.loads(line[5:]).get("model")
                    except (ValueError, AttributeError):
                        model = None
                    if isinstance(model, str) and model:
                        _last_model.append(model)
            yield raw


def _urlopen(req, *a, **kw):
    resp = _real_urlopen(req, *a, **kw)
    _last_headers.clear()
    _last_headers.update({k: v for k, v in resp.headers.items() if k.lower().startswith("x-router")})
    return _ModelSniffer(resp)


def _send(base: str, body: dict) -> dict:
    spec_bench = _bench_module()
    spec_bench.urllib.request.urlopen = _urlopen
    _last_headers.clear()
    _last_model.clear()
    try:
        result = spec_bench.stream_request(base, body)
    except (OSError, ValueError, http.client.HTTPException) as exc:
        result = {"error": repr(exc), "json_ok": False}
    result["headers"] = dict(_last_headers)
    result["model_answered"] = _last_model[0] if _last_model else None
    return result


_BENCH = None


def _bench_module():
    global _BENCH
    if _BENCH is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("bench", SCRIPTS / "bench_rg_vs_dgx.py")
        assert spec and spec.loader
        _BENCH = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_BENCH)
    return _BENCH


def _verdict(result: dict) -> dict | None:
    out = result.get("output")
    return detect.validate_verdict(out) if isinstance(out, dict) else None


def _game_for_reanalyze(clip_id: int) -> str | None:
    """bench_rg_vs_dgx's clip_<id>.json carries no game, so take it from the live payload; a clip
    without one is the fixture's original game."""
    path = PAYLOAD_DIR / f"live_{clip_id}.json"
    return json.loads(path.read_text()).get("game") if path.is_file() else "Battlefield 6"


def inputs(cfg: dict, clip_id: int) -> tuple[str, dict, dict]:
    """(system prompt, payload, provenance) for one clip under one config, built before any
    request so run() can compare the hashes with the rows already written."""
    if cfg["shape"] == "reanalyze":
        path = PAYLOAD_DIR / f"clip_{clip_id}.json"
        raw = path.read_bytes()
        rec, payload_sha, game = json.loads(raw), _sha256(raw), _game_for_reanalyze(clip_id)
        sampling = None
    else:
        rec, payload_sha = load_payload(clip_id)
        game, sampling = rec["game"], rec["sampling"]
    adapter = cfg["shape"] != "reanalyze" and bool(rec.get("edit_adapter"))
    prompt, source = system_prompt(cfg["prompt"], game, adapter)
    if cfg["shape"] == "reanalyze":
        prompt += detect._REANALYZE_ADAPTER
    # The prod set sends production's verdict schema, so a prod run mirrors production;
    # a candidate file may ask for other keys, which the schema would forbid, so it stays
    # on json_object (None). Stored in each row, so resume never mixes the two formats.
    fmt = (detect.verdict_response_format(edit_adapter=adapter)
           if PROMPT_SETS[cfg["prompt"]] is None else None)
    prov = {"game": game, "prompt_source": source, "prompt_sha256": _sha256(prompt),
            "payload_sha256": payload_sha, "sampling": sampling, "response_format": fmt}
    return prompt, rec, prov


def _run_live(cfg: dict, prompt: str, rec: dict, base: str, model: str, fmt: dict | None) -> dict:
    row: dict[str, Any] = {}
    max_tokens = detect.EDIT_MAX_TOKENS if rec.get("edit_adapter") else None  # as detect_clip
    with tempfile.TemporaryDirectory(prefix="kf-tune-") as tmp:
        frames = _unpack(rec["p1"], Path(tmp))
        msgs = detect.build_messages(prompt, rec["context"], frames, rec["transcript"])
        row["p1"] = _send(base, _body(msgs, cfg, model, max_tokens, fmt))
    v1 = _verdict(row["p1"])
    final = v1
    threshold = SETTINGS.detect_rescore_threshold
    # maybe_rescore's skip rule; prepare samples p2 only under the same condition.
    if (v1 is not None and threshold > 0 and rec["p2"] and not v1["auto_post"]
            and v1["confidence"] < threshold):
        with tempfile.TemporaryDirectory(prefix="kf-tune-") as tmp:
            frames = _unpack(rec["p2"], Path(tmp))
            msgs = detect.build_messages(prompt, rec["context"], frames, rec["transcript"])
            row["p2"] = _send(base, _body(msgs, cfg, model, max_tokens, fmt))
        v2 = _verdict(row["p2"])
        # maybe_rescore's promote rule: pass 2 wins only when it beats pass 1 AND clears the bar.
        if v2 and v2["confidence"] > v1["confidence"] and (v2["confidence"] >= threshold or v2["auto_post"]):
            final = v2
    row["final"] = final
    return row


def _run_reanalyze(cfg: dict, prompt: str, rec: dict, base: str, model: str,
                   fmt: dict | None) -> dict:
    msgs = rec["messages"]
    msgs[0] = {"role": "system", "content": prompt}
    r = _send(base, _body(msgs, cfg, model, fmt=fmt))
    return {"p1": r, "final": _verdict(r)}


def _run_gemini(prompt: str, rec: dict, clip_id: int) -> dict:
    """The app's own Gemini path on the PAID key alone, temperature forced to 0 (production
    uses 0.2): a settings copy whose only key is the paid one, so the walk never touches
    the free budget production's fallback shares."""
    from google.genai import types
    real_cfg = types.GenerateContentConfig

    def _cfg_t0(**kw):
        kw["temperature"] = 0
        return real_cfg(**kw)

    types.GenerateContentConfig = _cfg_t0  # ty: ignore[invalid-assignment]
    settings = SETTINGS.model_copy(update={"gemini_api_key": SETTINGS.gemini_api_key_paid,
                                           "gemini_api_key_paid": None})
    diag: dict = {}
    t0 = time.monotonic()
    try:
        raw = detect.call_gemini_vlm(Path(rec["rendition"]), prompt,
                                     rec["gemini_context"], settings, diag=diag, clip_id=clip_id)
    finally:
        types.GenerateContentConfig = real_cfg
    wall = round(time.monotonic() - t0, 2)
    # Every generate attempt is one paid call: the failed ones in gemini_attempts, plus the answer.
    calls = len(diag.get("gemini_attempts") or []) + (1 if raw is not None or "gemini_model" in diag else 0)
    p1 = {"wall_s": wall, "json_ok": raw is not None, "output": raw,
          "finish_reason": "stop" if raw is not None else diag.get("error"),
          "gemini": {k: v for k, v in diag.items() if k != "error_detail"},
          "error_detail": diag.get("error_detail"), "paid_calls": max(calls, 1),
          "model_answered": diag.get("gemini_model")}
    return {"p1": p1, "final": detect.validate_verdict(raw) if raw else None}


PAID_CALL_CAP = 20  # the owner's cap for this experiment (2026-09-29)


def _paid_calls_used() -> int:
    """Every paid generate attempt across all gemini.paid.* configs, answered or failed. A clip's
    walk can spend up to 2 (one per model in the chain), so the cap is checked before each clip."""
    return sum(r["p1"].get("paid_calls", 0) for path in OUT.glob("gemini.paid.*.jsonl")
               for r in _rows(path))


def _bad(result: dict | None) -> bool:
    return not result or not result.get("json_ok") or result.get("finish_reason") == "length"


# A request that got no answer at all (router 503/429/502 with no capacity for it, connection drop,
# timeout) is retried rather than written, because a written row counts as done on resume and
# would leave a hole only deleting rows could fill. Up to an hour, then stop (the run's policy).
UNANSWERED_BACKOFF_S = (60, 120, 300, 600, 600, 600, 600, 600)


# More than this many bad outputs in a row stops a config. 3, because on the RG Swift Flash-Next
# lane ~10% of production-shaped calls run out of reasoning budget (2026-11-01), so two in a
# row is routine and stopped the cand3 run at 61 of 102 rows.
MAX_CONSECUTIVE_BAD = 3


def _unanswered(row: dict) -> bool:
    p1 = row.get("p1") or {}
    return bool(p1.get("error")) and p1.get("finish_reason") is None and not p1.get("output")


def run(config: str, clip_ids: list[int], reps: int, tag: str | None = None) -> None:
    cfg = CONFIGS[config]
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / (f"{config}.{tag}.jsonl" if tag else f"{config}.jsonl")
    # Every clip's prompt and payload are resolved before the first request, so a missing
    # candidate file or an unprepared clip stops the run before it spends a call.
    prepared = {cid: inputs(cfg, cid) for cid in clip_ids}
    done: set[tuple[int, int]] = set()
    stale: list[str] = []
    for r in _rows(out) if out.exists() else []:
        if r["clip_id"] not in prepared:
            continue
        prov = prepared[r["clip_id"]][2]
        # Resume only from rows built from this exact prompt, payload and response_format;
        # rows written before provenance existed carry neither hash and so never match.
        if ((r.get("prompt_sha256"), r.get("payload_sha256"), r.get("response_format"))
                == (prov["prompt_sha256"], prov["payload_sha256"], prov["response_format"])):
            done.add((r["clip_id"], r["rep"]))
        else:
            stale.append(f"{r['clip_id']}/{r['rep']}")
    if stale:
        sys.exit(f"{out.name} already holds {len(stale)} rows ({', '.join(stale[:8])}...) built from a "
                 "different system prompt, payload or response_format; pass --tag <name> to write a fresh file "
                 "rather than mixing them")
    if cfg["lane"] in LANES:
        raw_base, model, _ = LANES[cfg["lane"]]
        base = _router_base() if raw_base is None else raw_base
    else:
        base, model = "", ""
    run_id = f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{secrets.token_hex(3)}"
    print(f"[{config}] run {run_id} -> {out.name}", flush=True)
    consecutive_bad = 0
    for rep in range(reps):
        for clip_id in clip_ids:
            if (clip_id, rep) in done:
                continue
            prompt, rec, prov = prepared[clip_id]
            if cfg["shape"] == "gemini" and _paid_calls_used() + 2 > PAID_CALL_CAP:
                sys.exit(f"paid Gemini cap reached ({PAID_CALL_CAP} calls): stopping")
            for wait in (*UNANSWERED_BACKOFF_S, None):
                started = _now()
                if cfg["shape"] == "live":
                    row = _run_live(cfg, prompt, rec, base, model, prov["response_format"])
                elif cfg["shape"] == "reanalyze":
                    row = _run_reanalyze(cfg, prompt, rec, base, model, prov["response_format"])
                else:
                    row = _run_gemini(prompt, rec, clip_id)
                if cfg["shape"] == "gemini" or not _unanswered(row):
                    break
                if wait is None:
                    sys.exit(f"[{config}] clip {clip_id} rep {rep}: no answer for an hour "
                             f"({row['p1'].get('error')}): stopping without writing the row")
                print(f"[{config}] clip {clip_id} rep {rep}: no answer ({row['p1'].get('error')}), "
                      f"retrying in {wait}s", flush=True)
                time.sleep(wait)
            for leg in ("p1", "p2"):  # p2: the rescore pass, when production would run one
                served = (row.get(leg) or {}).get("headers") or {}
                if cfg["lane"] in LANES and (lane := wrong_lane(cfg["lane"], served)):
                    sys.exit(f"[{config}] clip {clip_id} rep {rep} {leg} was served on lane {lane}, "
                             f"not {LANES[cfg['lane']][2]}: stopping without writing the row")
            record: dict[str, Any] = {
                "config": config, **cfg, "clip_id": clip_id, "rep": rep, "started": started,
                "run_id": run_id, "base_url": base, "model_requested": model,
                "model_answered": row["p1"].get("model_answered"), **prov, **row}
            with out.open("a") as f:
                f.write(json.dumps(record) + "\n")
            p1: dict[str, Any] = record["p1"]
            fin: dict[str, Any] = record["final"] or {}
            print(f"[{config}] clip {clip_id} rep {rep} ({record['model_answered']}): wall {p1.get('wall_s')}s "
                  f"finish {p1.get('finish_reason')} reason_chars {p1.get('reasoning_chars')} "
                  f"json {p1.get('json_ok')} rescored {'p2' in record} post {fin.get('auto_post')} "
                  f"conf {fin.get('confidence')} {p1.get('headers') or ''} {p1.get('error', '')}",
                  flush=True)
            consecutive_bad = consecutive_bad + 1 if _bad(p1) else 0
            if consecutive_bad > MAX_CONSECUTIVE_BAD:
                sys.exit(f"[{config}] {consecutive_bad} consecutive empty/truncated outputs: config FAILED")


# ---- scoring against owner-labels.md ------------------------------------------------------

def _text(v: dict) -> str:
    segs = " ".join(str(s.get("text", "")) for s in v.get("segments") or [])
    return " ".join([str(v.get("title", "")), str(v.get("reason", "")), str(v.get("caption", "")),
                     " ".join(v.get("tags") or []), segs]).lower()


def _has(t: str, *pats: str) -> bool:
    return any(re.search(p, t) for p in pats)


def _fact(correct: bool, wrong: bool) -> str:
    return "wrong" if wrong else "correct" if correct else "omitted"


def _facts_297(t: str, v: dict) -> dict:
    return {
        "weapon=RPG-7V2": _fact(_has(t, r"\brpg"), _has(t, r"long[- ]range launcher") and not _has(t, r"\brpg")),
        "target=tank": _fact(_has(t, r"\btank\b(?! buster)", r"m1a2", r"abrams", r"\bmbt\b"),
                             _has(t, r"\bifv\b", r"bradley", r"strf")),
    }


def _facts_294(t: str, v: dict) -> dict:
    return {
        "RPG hit on vehicle": _fact(_has(t, r"\brpg", r"vehicle damage", r"\+25"), False),
        "respawn heli shot down": _fact(_has(t, r"heli", r"uh-79", r"chopper", r"little bird"),
                                        _has(t, r"\bjet\b") and not _has(t, r"heli", r"uh-79", r"chopper")),
        "last squad member alive": _fact(_has(t, r"last squad member", r"last (man|one) (alive|standing)"), False),
    }


def _facts_290(t: str, v: dict) -> dict:
    five = _has(t, r"\bfive\b", r"\b5[- ]?(kill|x)", r"\b5 (enem|kills)", r"penta", r"\bquint")
    under = _has(t, r"\bthree\b", r"\b3[- ]?kill", r"\btriple\b", r"\bdouble\b", r"\btwo\b", r"\bfour\b", r"\bquad")
    return {
        "Bradley IFV": _fact(_has(t, r"bradley", r"\bifv\b"), False),
        "5 kills": _fact(five, under and not five),
        "objective neutralized": _fact(_has(t, r"neutrali", r"objective"), False),
    }


def _facts_296(t: str, v: dict) -> dict:
    airborne = _has(t, r"mid-?air", r"while (parachuting|falling|in the air)", r"from the (air|sky|chute)",
                    r"in mid", r"before (he )?land")
    landed = _has(t, r"\bland", r"touch(es|ed)? down", r"hits? the ground", r"on the ground", r"ground")
    # segment order: the first segment naming the kill/RPG should start at or after the landing (~41 s)
    kill_starts = [s.get("start") for s in v.get("segments") or []
                   if re.search(r"rpg|kill|triple|double", str(s.get("text", "")).lower())
                   and isinstance(s.get("start"), (int, float))]
    seg_ok = bool(kill_starts) and min(kill_starts) >= 40.0
    return {
        "RPG kills after landing": _fact(landed and not airborne, airborne),
        "segments order (kills >= 40s)": _fact(seg_ok, bool(kill_starts) and not seg_ok),
        "triple kill": _fact(_has(t, r"triple"), False),
        "vehicle destroyed": _fact(_has(t, r"vehicle (destroy|down|kill)", r"destroy\w* (a|the|an) \w*",
                                        r"vehicle"), False),
    }


# Unposted clips the owner later said were posts (2026-09-29): 289 a sniper quad kill with a
# follow-up, 242 a quad kill from a jet that blew up a helicopter. Post-decision only, no fact rubric.
OWNER_SAID_POST = {289, 242}
LABELS = {297: (True, _facts_297), 294: (False, _facts_294), 290: (True, _facts_290), 296: (True, _facts_296)}


def _rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _db_posted() -> dict[int, str]:
    import sqlite3
    db_path = SETTINGS.db_path
    if not db_path or not str(db_path).strip():
        sys.exit("SQUADCAM_DB_PATH is not set (path to the SQLite DB to read)")
    resolved = db_path.resolve()
    if not resolved.is_file():
        sys.exit(f"SQUADCAM_DB_PATH does not point to an existing SQLite DB: {resolved}")
    uri = f"{resolved.as_uri()}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    return dict(con.execute("select clip_id, max(status) from exports where target = 'slack' group by clip_id").fetchall())


def score() -> None:
    posted = _db_posted()
    summary = []
    for path in sorted(OUT.glob("*.jsonl")):
        rows = _rows(path)
        labeled = [r for r in rows if r["clip_id"] in LABELS]
        agree = n = 0
        facts: dict[str, int] = {"correct": 0, "wrong": 0, "omitted": 0}
        per_clip: dict[int, list] = {}
        conf_post, conf_nopost = [], []
        for r in labeled:
            want, fn = LABELS[r["clip_id"]]
            v = r.get("final")
            n += 1
            if not v:
                per_clip.setdefault(r["clip_id"], []).append("FAIL")
                continue
            agree += v["auto_post"] == want
            f = fn(_text(v), v)
            for val in f.values():
                facts[val] += 1
            per_clip.setdefault(r["clip_id"], []).append(
                f"{'Y' if v['auto_post'] else 'N'}{v['confidence']:.2f}")
            (conf_post if want else conf_nopost).append(v["confidence"])
        weak = [r for r in rows if r["clip_id"] not in LABELS
                and (posted.get(r["clip_id"]) == "POSTED" or r["clip_id"] in OWNER_SAID_POST)]
        weak_agree = sum(bool(r.get("final") and r["final"]["auto_post"]) for r in weak)
        p1s = [r["p1"] for r in rows]
        walls = [r["p1"].get("wall_s", 0) + (r.get("p2") or {}).get("wall_s", 0) for r in rows]
        summary.append({
            "config": path.stem, "n": len(rows),
            "labeled_post_agree": f"{agree}/{n}",
            "facts": facts,
            "per_clip": per_clip,
            "conf_post_mean": round(statistics.mean(conf_post), 2) if conf_post else None,
            "conf_nopost_mean": round(statistics.mean(conf_nopost), 2) if conf_nopost else None,
            "weak_posted_said_post": f"{weak_agree}/{len(weak)}",
            "json_ok": f"{sum(bool(p.get('json_ok')) for p in p1s)}/{len(p1s)}",
            "finish": sorted({str(p.get('finish_reason')) for p in p1s}),
            "rescored": sum("p2" in r for r in rows),
            "reasoning_chars_mean": round(statistics.mean([p.get("reasoning_chars") or 0 for p in p1s])),
            "wall_mean_s": round(statistics.mean(walls), 1) if walls else None,
            "wall_max_s": round(max(walls), 1) if walls else None,
            "lanes": sorted({json.dumps(p.get("headers") or {}) for p in p1s}),
        })
    text = json.dumps(summary, indent=1)
    (OUT / "scorecard.json").write_text(text + "\n")
    print(text)


def facts_detail(config: str) -> None:
    """Every labeled row's fact verdicts, for the hand check of the keyword scorer."""
    for r in _rows(OUT / f"{config}.jsonl"):
        if r["clip_id"] in LABELS and r.get("final"):
            v = r["final"]
            print(r["clip_id"], r["rep"], v["auto_post"], v["confidence"],
                  LABELS[r["clip_id"]][1](_text(v), v), "|", v["title"], "|", v["reason"][:300])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--clips", required=True)
    r = sub.add_parser("run")
    r.add_argument("config", choices=sorted(CONFIGS))
    r.add_argument("--clips", required=True)
    r.add_argument("--reps", type=int, default=3)
    r.add_argument("--tag", help="write <config>.<tag>.jsonl instead of <config>.jsonl")
    sub.add_parser("score")
    d = sub.add_parser("facts")
    d.add_argument("config")
    args = ap.parse_args()
    if args.cmd == "prepare":
        prepare([int(c) for c in args.clips.split(",")])
    elif args.cmd == "run":
        run(args.config, [int(c) for c in args.clips.split(",")], args.reps, args.tag)
    elif args.cmd == "facts":
        facts_detail(args.config)
    else:
        score()


if __name__ == "__main__":
    main()
