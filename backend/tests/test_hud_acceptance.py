"""HUD timeline acceptance (hud-event-timeline Phase 3): the real readers and the DGX
icon call on six real renditions, scored against the hand-checked truth table.

Opt-in and slow: skipped unless SQUADCAM_HUD_ACCEPT_RENDITIONS_DIR (the real renditions dir,
read-only) and SQUADCAM_HUD_ACCEPT_DGX_URL (the router, no /v1) are both set, because conftest
points every data path at a temp dir and blanks the DGX. Each rendition is copied into
the test's temp dir first, because conftest's audit hook refuses any subprocess argv
naming a path under conftest.PROD_ROOT (the live data root from SQUADCAM_DATA_ROOT).
Gemini and Slack stay blank (asserted), so nothing leaves
for the cloud. Run with `-s` to see the per-event table and the wall time per clip:

    SQUADCAM_HUD_ACCEPT_RENDITIONS_DIR=$SQUADCAM_DATA_ROOT/app_data/media/renditions \\
    SQUADCAM_HUD_ACCEPT_DGX_URL=https://gpu-box.example.ts.net:8444 \\
    SQUADCAM_HUD_ACCEPT_SOURCES_DIR=<dir of <clip>.mp4 source captures> \\
    uv run pytest -m slow -s tests/test_hud_acceptance.py

SQUADCAM_HUD_ACCEPT_SOURCES_DIR (optional) reads each clip from its source capture, as
production does (D17), and asserts every clip took the source path. It names a directory
holding a copy of each clip's capture as `<clip>.mp4`, made outside the test (conftest
refuses a sqlite3 connection to the live DB), read-only, e.g. for each clip:
`cp "$(sqlite3 -readonly <live db> "select original_path from clips where id=307")" <dir>/307.mp4`.

Truth: `fixtures/hud_truth.json`, the spike's `score_events.py` table (first 10 fps
frame showing each event). An event counts as found when the reader reports it from
1 s before to 3 s after its truth time, the spike's window. The floors are the run
recorded in docs/complete/hud-event-timeline-2026-10.md (3.1 for the rendition, 5.1 for the source):
a miss outside `ALLOWED_MISSES` (`SOURCE_ALLOWED_MISSES` when reading the sources), a
missed death/deploy transition, or a timing error past `MAX_ERR_S` (`SOURCE_MAX_ERR_S`)
fails.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from squadcam_backend.config import Settings
from squadcam_backend.dgx_http import bench_session_key
from squadcam_backend.hud import games, timeline

TRUTH = json.loads((Path(__file__).parent / "fixtures" / "hud_truth.json").read_text())
CLIPS = ("307", "309", "294", "296", "308", "306")
RENDITIONS = os.environ.get("SQUADCAM_HUD_ACCEPT_RENDITIONS_DIR")
DGX_URL = os.environ.get("SQUADCAM_HUD_ACCEPT_DGX_URL")
SOURCES = os.environ.get("SQUADCAM_HUD_ACCEPT_SOURCES_DIR")

# Truth-table indices each rate may miss on the rendition, as recorded in the todo's 3.1
# run. 2 fps (36/43): 307 worriedwarrior57 (6), 309 Wildwoods04 (11, on screen ~0.1 s),
# 309 HEADSHOT x2 (19), 309 TRAPPER (22, after the clip's last 2 fps frame), 296's
# owner-death feed line (30; its down is found) and 296's RPG lines 2-3 (34, 35, bright
# sand). 4 fps (40/43): 296's three RPG lines.
ALLOWED_MISSES = {2.0: {6, 11, 19, 22, 30, 34, 35}, 4.0: {33, 34, 35}}
# Measured max |err|: 0.60 s at 2 fps; 1.60 s at 4 fps (307 worriedwarrior57 matched late).
MAX_ERR_S = {2.0: 0.6, 4.0: 1.6}
# The source path's floors (production since D17), taken from the logs of the two 2 fps
# acceptance runs of 2026-10-15 rather than a fresh run, because both read all six
# sources and scored identically (40/43): only 309 TRAPPER and 296's RPG lines 2-3 miss;
# Wildwoods04, HEADSHOT x2 and 296's owner-death line are found; 307 worriedwarrior57 is
# found but late (`SOURCE_LATE`); every other event within 0.40 s. 4 fps from the source
# was never measured, so it keeps the rendition's 4 fps floors.
# 4 fps from the sources was first run on 2026-10-17: 42/43, missing only 307's
# worriedwarrior57 line (6), which HEAD's serial reader misses on the same frames too.
SOURCE_ALLOWED_MISSES = {2.0: {22, 34, 35}, 4.0: {6} | ALLOWED_MISSES[4.0]}
SOURCE_MAX_ERR_S = {2.0: 0.4, 4.0: MAX_ERR_S[4.0]}
# Found only inside the spike's window: 307 worriedwarrior57 at 27.0 s (+1.1 s), matched
# from a later sighting of the same line.
SOURCE_LATE = {6}
# The death and deploy screens the auto editor's junk rule anchors on: never a miss.
TRANSITIONS = ("down", "down_end", "card", "black", "deploy", "deploy_end")

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(not (RENDITIONS and DGX_URL),
                       reason="SQUADCAM_HUD_ACCEPT_RENDITIONS_DIR and SQUADCAM_HUD_ACCEPT_DGX_URL not set"),
]


def _settings(fps: float) -> Settings:
    # 2 fps runs inside the production budget (SQUADCAM_HUD_TIMEOUT_S default), which is part
    # of what it accepts; 4 fps is measured, not shipped, and a 45 s clip at 4 fps takes
    # ~240 s on the server, so it gets room to finish.
    settings = Settings(hud_enabled=True, hud_fps=fps, detect_enabled=True,
                        dgx_base_url=DGX_URL)
    if fps > 2:
        settings = settings.model_copy(update={"hud_timeout_s": 900.0})
    # Nothing in this run may reach the cloud or Slack.
    assert not settings.gemini_configured and not settings.gemini_api_key_paid
    assert not settings.slack_bot_token and not settings.slack_app_token
    return settings


@pytest.fixture(scope="module", params=[2.0, 4.0], ids=["2fps", "4fps"])
def run(request, tmp_path_factory) -> dict[str, Any]:
    """{fps, records: {clip: record}, wall: {clip: s}, load: {clip: (1-min load at
    start, at end)}} for every clip at one rate."""
    assert RENDITIONS is not None
    game = games.hud_for_game("Battlefield 6")
    assert game is not None
    fps = request.param
    settings = _settings(fps)
    tmp = tmp_path_factory.mktemp(f"hud_accept_{int(fps)}")
    records, wall, load = {}, {}, {}
    for clip in CLIPS:
        local = tmp / f"{clip}.mp4"
        shutil.copyfile(Path(RENDITIONS) / f"{clip}.mp4", local)
        source = None
        if SOURCES:
            source = tmp / f"{clip}.source.mp4"
            shutil.copyfile(Path(SOURCES) / f"{clip}.mp4", source)
        load0 = os.getloadavg()[0]
        t0 = time.monotonic()
        records[clip] = timeline.build_timeline(local, game, TRUTH["owners"][clip], settings,
                                                source=source, job_key=bench_session_key())
        wall[clip] = time.monotonic() - t0
        load[clip] = (load0, os.getloadavg()[0])
        local.unlink()
        if source is not None:
            source.unlink()
    return {"fps": fps, "records": records, "wall": wall, "load": load,
            "budget_s": settings.hud_timeout_s}


def _victim_has(e: dict, match: str) -> bool:
    v = str(e.get("victim") or "").lower()
    return match in v or match in v.replace("0", "o").replace("1", "l")


def find(events: list[dict], kind: str, match: str | None, truth: float) -> float | None:
    """The reader's time for one truth event (the spike's score_events.find rules)."""
    lo, hi = truth - 1.0, truth + 3.0
    for e in events:
        k = e["kind"]
        if kind in ("down", "deploy", "black") and k == kind and lo <= e["t"] <= hi:
            return e["t"]
        if kind in ("down_end", "deploy_end") and k == kind[:-4] and lo <= e["t_end"] <= hi:
            return e["t_end"]
        if kind == "card" and k == "down" and e.get("card_t") is not None \
                and lo <= e["card_t"] <= hi:
            return e["card_t"]
        if kind == "feed" and k == "kill" and match and lo <= e["t"] <= hi \
                and _victim_has(e, match):
            return e["t"]
        if kind == "label" and k in ("label", "ribbon") and e["text"] == match \
                and lo <= e["t"] <= hi:
            return e["t"]
    return None


def test_hud_timeline_against_the_truth_table(run):
    fps, records = run["fps"], run["records"]
    errs: dict[str, float | None] = {}
    print(f"\n--- {fps:g} fps ---")
    for i, ev in enumerate(TRUTH["events"]):
        record = records[ev["clip"]]
        got = find(record["events"], ev["kind"], ev["match"], ev["t"])
        err = None if got is None else round(got - ev["t"], 2)
        errs[f"{i}"] = err
        cell = "miss" if got is None else f"{got:.2f} ({err:+.2f})"
        print(f"{ev['clip']} {ev['note']:<58} truth {ev['t']:>5.1f}  {cell}")
    for clip in CLIPS:
        r = records[clip]
        print(f"{clip}: wall {run['wall'][clip]:.1f} s of a {run['budget_s']:.0f} s budget "
              f"(reader_s {r.get('reader_s')}), load {run['load'][clip][0]:.1f}->"
              f"{run['load'][clip][1]:.1f}, input {r.get('input')}, "
              f"ocr_s {r['stats']['ocr_s']}, frames {r['stats']['frames']}, "
              f"icon calls {r['stats']['icon_calls']}, error {r.get('error')}")
        # 4.5: the banner row's cost beside the wall time, and what it read.
        banners = [(e["t"], e.get("t_end"), e.get("text")) for e in r["events"] if e["kind"] == "banner"]
        print(f"{clip}: ocr_region_s {r['stats'].get('ocr_region_s')}, banner OCR frames "
              f"{r['stats'].get('banner_ocr_frames')}/{r['stats']['frames']}, banners {banners}")
    found = [abs(e) for e in errs.values() if e is not None]
    found.sort()
    print(f"{fps:g} fps: {len(found)}/{len(errs)} found, median |err| "
          f"{found[len(found) // 2]:.2f} s, max |err| {max(found):.2f} s")

    owner_kills = [e for e in records["309"]["events"] if e["kind"] == "kill"
                   and e.get("owner_killer") and not e.get("pre_existing")]
    icons = Counter(e.get("icon_class") for e in owner_kills)
    print(f"309 owner lines {[(e['t'], e['victim'], e.get('icon_class')) for e in owner_kills]}")
    print(f"309 icon split at {fps:g} fps: {dict(icons)} (truth {TRUTH['owner_icons']['309']})")

    for clip in CLIPS:
        assert records[clip].get("error") is None, (clip, records[clip].get("error"))
        if SOURCES:
            assert records[clip]["input"]["read"] == "source", (clip, records[clip]["input"])
    # The source floors only when every clip read the source (asserted above), so a
    # regression to rendition quality on the production path fails.
    allowed = (SOURCE_ALLOWED_MISSES if SOURCES else ALLOWED_MISSES)[fps]
    max_err = (SOURCE_MAX_ERR_S if SOURCES else MAX_ERR_S)[fps]
    missed = {int(i) for i, e in errs.items() if e is None}
    unexpected = sorted(missed - allowed)
    assert not unexpected, [(i, TRUTH["events"][i]["note"]) for i in unexpected]
    transitions_missed = [ev["note"] for i, ev in enumerate(TRUTH["events"])
                          if ev["kind"] in TRANSITIONS and int(i) in missed]
    assert not transitions_missed, transitions_missed
    # The timing floor holds on the events the floors expect found on time; an allowed
    # miss or a `SOURCE_LATE` event that is found late is still inside the spike's window.
    untimed = allowed | (SOURCE_LATE if SOURCES else set())
    timed = [abs(e) for i, e in errs.items() if e is not None and int(i) not in untimed]
    assert max(timed) <= max_err + 1e-6
    (down,) = [e for e in records["307"]["events"]
               if e["kind"] == "down" and abs(e["t"] - 3.7) <= 1.0]
    # Measured 3.50 at 2 fps, 3.75 at 4 fps.
    assert abs(down["t"] - 3.7) <= 0.2 + 1e-6
    assert abs(min(e["t"] for e in owner_kills) - 16.5) <= 0.5
    at_burst = [e for e in owner_kills if abs(e["t"] - 16.5) <= 1.0]
    # The Wildwoods04 collateral line is on screen ~0.1 s, so 2 fps on the rendition may
    # miss it; the source finds it at 2 fps.
    assert len(at_burst) >= (6 if fps >= 4 or SOURCES else 5)
    # No phantom: every owner line in 309 is the burst.
    assert len(owner_kills) == len(at_burst)
    # Measured 1 sniper + 4 gadget at 2 fps on the rendition (the missed sixth line is a
    # sniper), and the truth's 2 + 4 at 4 fps and at 2 fps from the source.
    assert icons["sniper"] >= (2 if fps >= 4 or SOURCES else 1) and icons["gadget"] >= 4
