# /// script
# requires-python = ">=3.11,<3.13"
# dependencies = ["rapidocr_onnxruntime", "opencv-python-headless", "numpy<2.3"]
# ///
"""Spike (D4, 2026-09-29): deterministic BF6 HUD OCR -> timestamped kill log for a VLM hint.

Reads two HUD regions at --fps on CPU with RapidOCR (ONNX; the server has no tesseract binary and
no apt installs, because rapidocr ships as a pip wheel):
  feed    top-right kill log: "<killer> [weapon icon] <victim>"; a row is an owner kill when
          the owner's tag fuzzy-matches left of the weapon-icon column
  center  the kill-confirm ribbons under the crosshair: "KILL", "KILL x3", "DOUBLE KILL",
          "TRIPLE KILL", "VEHICLE DESTROYED", "SPAWNED ON", ... (owner-only by construction)
Ideas (ROI, icon column, 0.55 name similarity, per-victim dedup) adapted from
rlmsinclair/montage_maker core/detect_killfeed.py + games/bf6/profile.json; no code copied,
because that repo carries no license file.

  uv run scripts/spike_killfeed_ocr.py <rendition> --owner <tag> [--fps 4] [--json out]
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from difflib import SequenceMatcher

import numpy as np

# x, y, w, h as frame fractions. FEED is montage_maker's BF6 profile ROI. CENTER was found by
# reading full frames of 296 (TRIPLE KILL at 45.2 s) and 297 (KILL at 42 s): the ribbons sit
# at y~0.58-0.71 left of centre; the bottom edge stops above the squad list (y~0.74) because
# squad gamertags there would otherwise read as text every frame.
FEED_ROI = (0.7083, 0.0074, 0.2917, 0.2315)
CENTER_ROI = (0.15, 0.55, 0.40, 0.18)
ICON_FRAC = 0.5357  # weapon-icon column in the feed ROI: killer left of it, victim right
NAME_SIM = 0.55
UPSCALE = 2  # 720p HUD text is ~10 px tall; 2x lifts RapidOCR's read rate
FEED_RISE_WINDOW_S = 1.5  # see feed_events
FEED_DEDUP_S = 6.0  # a feed row lives ~5-6 s; the same victim inside this window = same kill
BURST_GAP_S = 1.5  # centre kill ribbon absent this long ends a burst (ribbon count resets)
CENTER_DEDUP_S = 2.0  # same non-kill centre text repeats while it stays on screen

_ocr = None


def _init_worker() -> None:
    global _ocr
    from rapidocr_onnxruntime import RapidOCR

    # onnxruntime defaults to one thread per core in EVERY worker; pinning to 2 keeps
    # workers*2 under the server's cores (the unpinned first run hit load ~100 on 12 cores).
    _ocr = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)


def _norm(s: str) -> str:
    return "".join(c for c in s.lower() if c.isalnum())


def _sim(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def _crop(frame: np.ndarray, roi: tuple[float, float, float, float]) -> np.ndarray:
    import cv2

    h, w = frame.shape[:2]
    x, y, rw, rh = roi
    c = frame[int(y * h) : int((y + rh) * h), int(x * w) : int((x + rw) * w)]
    return cv2.resize(c, None, fx=UPSCALE, fy=UPSCALE, interpolation=cv2.INTER_CUBIC)


def _read(img: np.ndarray) -> list[tuple[int, int, str, float]]:
    """-> [(x_left, y_center, text, score)] in un-upscaled ROI pixels."""
    assert _ocr is not None
    res, _ = _ocr(img)
    out = []
    for box, text, score in res or []:
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        out.append((int(min(xs) / UPSCALE), int(sum(ys) / len(ys) / UPSCALE), text, float(score)))
    return out


def ocr_frame(args: tuple[float, bytes, int, int]) -> dict:
    t, buf, w, h = args
    frame = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
    return {"t": t, "feed": _read(_crop(frame, FEED_ROI)), "center": _read(_crop(frame, CENTER_ROI))}


def iter_frames(path: str, fps: float):
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "json", path],
        capture_output=True, text=True, check=True,
    )
    st = json.loads(probe.stdout)["streams"][0]
    w, h = int(st["width"]), int(st["height"])
    proc = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", path, "-an", "-vf", f"fps={fps}", "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1"],
        stdout=subprocess.PIPE,
    )
    assert proc.stdout is not None
    size, i = w * h * 3, 0
    while (buf := proc.stdout.read(size)) and len(buf) == size:
        yield (round(i / fps, 2), buf, w, h)
        i += 1
    proc.wait()


# ---- feed: owner-killer rows -> one kill per distinct victim


def feed_rows(tokens: list[tuple[int, int, str, float]], owner: str, roi_w: int) -> list[dict]:
    """Group tokens into rows by y; keep rows whose killer (left of icon) matches the owner."""
    icon_x = int(ICON_FRAC * roi_w)
    rows: list[list[tuple[int, int, str, float]]] = []
    for tok in sorted(tokens, key=lambda k: k[1]):
        if rows and abs(rows[-1][0][1] - tok[1]) <= 6:
            rows[-1].append(tok)
        else:
            rows.append([tok])
    out = []
    for row in rows:
        left = [k for k in row if k[0] < icon_x and len(_norm(k[2])) >= 5]
        if not any(_sim(_norm(k[2]), owner) >= NAME_SIM for k in left):
            continue
        right = [_norm(k[2]) for k in row if k[0] >= icon_x and len(_norm(k[2])) >= 4]
        out.append({"y": row[0][1], "victim": max(right, key=len) if right else None, "raw": " | ".join(k[2] for k in row)})
    return out


def _same_victim(a: str, b: str) -> bool:
    return _sim(a, b) >= 0.6 or (min(len(a), len(b)) >= 6 and (a in b or b in a))


def feed_events(frames: list[dict], owner: str, roi_w: int) -> list[dict]:
    """Owner kills from the feed, by two signals that cover each other's blind spot.

    1. Rise count: a kill when the number of owner-killer rows on screen exceeds its max
       over the previous FEED_RISE_WINDOW_S (bridges one-frame OCR dropouts). The owner
       tag reads reliably; victims often don't, because BF6 draws enemy names in red,
       which reads as noise over sky/fire (296: "rorerstcrhen" vs "lororslorhan" for one
       row). Blind spot: an old row scrolling off while a new one arrives keeps the count
       flat (290 at 37.5 s).
    2. Confirmed victim: a victim name read in >= 2 frames that matches no kill in the last
       FEED_DEDUP_S. It first claims a rise-count kill still unnamed (or tentatively named
       alike) inside that window, so one kill is never counted by both signals.
    Squad-wipe rows ("<killer> <skulls> GARGOYLE SQUAD") are skipped: they repeat a kill."""
    events: list[dict] = []
    history: list[tuple[float, int]] = []
    cands: list[dict] = []  # victim reads: {name, hits, last_t, confirmed}
    for fr in frames:
        t = fr["t"]
        rows = [r for r in feed_rows(fr["feed"], owner, roi_w) if not (r["victim"] or "").endswith("squad")]
        base = max((n for ts, n in history if t - ts <= FEED_RISE_WINDOW_S), default=0)
        new = len(rows) - base
        if new > 0:
            # the log appends at the bottom, so the newest kills are the lowest rows
            for r in sorted(rows, key=lambda r: r["y"])[-new:]:
                events.append({"t": t, "source": "feed", "text": r["raw"], "kind": "kill", "victim": r["victim"], "claimed": False})
        history.append((t, len(rows)))
        for r in rows:
            v = r["victim"]
            if not v:
                continue
            c = next((c for c in cands if t - c["last_t"] <= FEED_DEDUP_S and _same_victim(c["name"], v)), None)
            if c is None:
                cands.append({"name": v, "hits": 1, "last_t": t, "confirmed": False})
                continue
            c["hits"] += 1
            c["last_t"] = t
            if c["confirmed"] or c["hits"] < 2:
                continue
            c["confirmed"] = True
            recent = [e for e in events if t - e["t"] <= FEED_DEDUP_S and not e["claimed"]]
            e = next((e for e in recent if e["victim"] and _same_victim(e["victim"], v)), None) or next(
                (e for e in recent if not e["victim"] or not any(_same_victim(e["victim"], x["name"]) for x in cands if x["confirmed"] and x is not c)), None
            )
            if e is not None:
                e["claimed"], e["victim"] = True, c["name"]
            else:
                events.append({"t": t, "source": "feed", "text": r["raw"], "kind": "kill", "victim": c["name"], "claimed": True})
    for e in events:
        e.pop("claimed")
    return sorted(events, key=lambda e: e["t"])


# ---- center: kill ribbons and banners (owner-only)

_MULTI = {"DOUBLE": 2, "TRIPLE": 3, "QUAD": 4, "QUADRUPLE": 4, "PENTA": 5, "MULTI": 2}


_HUD_OTHER = re.compile(r"ASSIST|HEADSHOT|SPAWN|DAMAGE|REVIV|DOWN|SPOT|SUPPRESS|DISABLED|CAPTUR|NEUTRAL|OBJECTIVE|RESUPPL|HEAL|REPAIR|PARACHUTE|BOMB|ARMED|DEFUS")


def classify_center(text: str) -> tuple[str, int]:
    """-> (kind, kills_implied). Text is OCR'd without spaces, e.g. 'KILLX3', 'TRIPLEKILL'."""
    u = re.sub(r"[^A-Z0-9+]", "", text.upper())
    m = re.search(r"(DOUBLE|TRIPLE|QUADRUPLE|QUAD|PENTA|MULTI)KI", u)
    if m:
        return "multikill", _MULTI[m.group(1)]
    m = re.fullmatch(r"\+?\d*[KR][IRL1]{1,3}(?:X(.))?", u)
    if m:
        # a non-digit multiplier ("RILLXS") is ambiguous (3? 5?): count it as >=1 kill only
        return "kill", int(m.group(1)) if (m.group(1) or "").isdigit() else 1
    if re.search(r"DESTR|VEHICLEDEST|VEWLLEO", u):
        return "vehicle", 0
    if _HUD_OTHER.search(u):
        return "other", 0
    # anything else (squad comms callouts, map labels, score digits) is noise for the log
    return "noise", 0


def center_events(frames: list[dict]) -> list[dict]:
    events: list[dict] = []
    burst_count, last_kill_t = 0, -99.0
    last_text: dict[str, float] = {}
    for fr in frames:
        t = fr["t"]
        if t - last_kill_t > BURST_GAP_S:
            burst_count = 0
        frame_kills, frame_banner = 0, None
        for _x, _y, text, score in fr["center"]:
            if score < 0.6:
                continue
            kind, n = classify_center(text)
            if kind == "noise":
                continue
            if kind in ("kill", "multikill"):
                frame_kills = max(frame_kills, n)
                last_kill_t = t
                if kind == "multikill":
                    frame_banner = text
                continue
            hud = _HUD_OTHER.search(re.sub(r"[^A-Z]", "", text.upper()))
            key = hud.group(0) if kind == "other" and hud else kind
            if t - last_text.get(key, -99) > CENTER_DEDUP_S:
                events.append({"t": t, "source": "center", "text": text, "kind": kind, "victim": None})
            last_text[key] = t
        for k in range(burst_count + 1, frame_kills + 1):
            events.append({"t": t, "source": "center", "text": f"KILL x{k}" + (f" [{frame_banner}]" if frame_banner else ""), "kind": "multikill" if k > 1 else "kill", "victim": None, "ordinal": k})
        burst_count = max(burst_count, frame_kills)
    return events


def vlm_kill_log(owner: str, events: list[dict], summary: dict) -> str:
    """The hint block for the VLM prompt: owner-only HUD events, one per line, plus counts.
    Both sources are listed because each misses kills the other catches (290: no centre
    ribbons at all; 296: feed victims unreadable), and the count is the larger of the two."""
    lines = [f"HUD kill log for {owner} (deterministic OCR of the kill feed and the centre kill ribbons; times in seconds):"]
    for e in events:
        if e["kind"] in ("kill", "multikill", "vehicle") or (e["source"] == "center" and "DAMAGE" in e["text"].upper()):
            label = {"kill": "KILL", "multikill": "KILL", "vehicle": "VEHICLE DESTROYED"}.get(e["kind"], e["text"].upper())
            src = "kill feed" if e["source"] == "feed" else "centre ribbon"
            who = f', victim "{e["victim"]}"' if e.get("victim") else ""
            lines.append(f"- {e['t']:.2f}s {label} ({src}{who})")
    n = max(summary["owner_kills_feed"], summary["owner_kills_center"])
    lines.append(f"Owner kills: {n} (kill feed {summary['owner_kills_feed']}, centre ribbons {summary['owner_kills_center']}); vehicles destroyed: {len(summary['vehicle_destroyed_t'])}.")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("rendition")
    ap.add_argument("--owner", required=True)
    ap.add_argument("--fps", type=float, default=4.0)
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--json")
    a = ap.parse_args()
    t0 = time.monotonic()
    with ProcessPoolExecutor(a.workers, initializer=_init_worker) as pool:
        frames = list(pool.map(ocr_frame, iter_frames(a.rendition, a.fps), chunksize=4))
    wall = time.monotonic() - t0
    roi_w = 1280 * FEED_ROI[2]  # reported in un-upscaled pixels; renditions are 1280x720
    owner = _norm(a.owner)
    feed = feed_events(frames, owner, int(roi_w))
    center = center_events(frames)
    events = sorted(feed + center, key=lambda e: e["t"])
    feed_kills = [e["t"] for e in feed]
    center_kills = [e["t"] for e in center if e["kind"] in ("kill", "multikill")]
    summary = {
        "owner": a.owner,
        "frames": len(frames),
        "fps": a.fps,
        "wall_s": round(wall, 1),
        "owner_kills_feed": len(feed_kills),
        "owner_kills_feed_t": feed_kills,
        "owner_kills_center": len(center_kills),
        "owner_kills_center_t": center_kills,
        "vehicle_destroyed_t": [e["t"] for e in center if e["kind"] == "vehicle"],
    }
    summary["vlm_kill_log"] = vlm_kill_log(a.owner, events, summary)
    out = {"rendition": a.rendition, "summary": summary, "events": events, "raw_frames": frames}
    if a.json:
        with open(a.json, "w") as f:
            json.dump(out, f, indent=1)
    for e in events:
        print(f"{e['t']:6.2f}s  {e['source']:6}  {e['kind']:9}  {e['text']}" + (f"  (victim {e['victim']})" if e.get("victim") else ""))
    print(json.dumps(summary), file=sys.stderr)
    print(summary["vlm_kill_log"])


if __name__ == "__main__":
    main()
