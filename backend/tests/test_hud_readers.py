"""HUD readers (hud-event-timeline Phase 1): the per-game registry, the templates, and
the per-frame readers on synthetic frames, with the OCR engine faked so the unit tests
need no model. One `slow` test reads a real frame of clip 309 at 16.5 s; it skips
unless SQUADCAM_HUD_ACCEPT_RENDITIONS_DIR names the real renditions dir (read-only), because
conftest.py points every data path at a temp dir. It copies the rendition into the
test's temp dir first, because conftest's audit hook refuses any subprocess argv
naming a path under conftest.PROD_ROOT (the live data root from SQUADCAM_DATA_ROOT),
read or not.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from conftest import not_none

from squadcam_backend import detect
from squadcam_backend.hud import games, readers, timeline

BF6 = games.hud_for_game("Battlefield 6")
assert BF6 is not None


def _blank(luma: int = 0) -> np.ndarray:
    return np.full((readers.H, readers.W, 3), luma, np.uint8)


def _paste_template(frame: np.ndarray, name: str) -> None:
    """Paint a template's grayscale pixels into the middle of its search box."""
    assert BF6 is not None
    spec = next(s for s in BF6.templates if s.name == name)
    tpl = readers.load_templates(BF6)[name]
    x, y, w, h = spec.search
    th, tw = tpl.shape
    ox, oy = x + (w - tw) // 2, y + (h - th) // 2
    frame[oy : oy + th, ox : ox + tw] = tpl[:, :, None]


# --- registry ----------------------------------------------------------------


def test_battlefield_6_has_a_registry_entry():
    assert BF6 is not None
    assert BF6.slug == "battlefield-6"
    assert BF6.template_dir.name == "bf6"
    assert BF6.feed_box == (940, 18, 330, 280)
    assert BF6.label_box == (192, 410, 384, 135)
    assert BF6.card_box == (1011, 439, 256, 263)


def test_an_unknown_or_missing_game_has_no_entry():
    assert games.hud_for_game("Ghost of Tsushima") is None
    assert games.hud_for_game(None) is None
    assert games.hud_for_game("") is None


def test_the_slug_folds_case_and_punctuation_like_the_prompt_lookup():
    assert games.hud_for_game("BATTLEFIELD  6") is BF6
    assert games.hud_for_game("battlefield-6") is BF6
    prompt = detect._game_prompt_path("Battlefield 6")
    assert prompt is not None and prompt.stem == games.game_slug("Battlefield 6")


# --- templates and the cheap readers ------------------------------------------


def test_every_template_loads_at_its_cut_size():
    assert BF6 is not None
    tpls = readers.load_templates(BF6)
    assert {name: t.shape for name, t in tpls.items()} == {
        "player_card": (18, 96), "damage_log": (18, 95), "deploy": (20, 72), "customize": (15, 82),
    }


def test_a_pasted_template_matches_and_a_blank_frame_does_not():
    assert BF6 is not None
    frame = _blank(40)
    _paste_template(frame, "customize")
    gray = frame[:, :, 0]
    spec = next(s for s in BF6.templates if s.name == "customize")
    tpl = readers.load_templates(BF6)["customize"]
    assert readers.ncc(gray, spec.search, tpl) >= 0.99
    assert readers.ncc(_blank(40)[:, :, 0], spec.search, tpl) < BF6.ncc_on


def test_black_is_mean_luma_under_four():
    assert BF6 is not None
    assert readers.mean_luma(_blank(0)) < BF6.black_luma
    # The darkest non-black frame measured (303's vehicle optics) read 7.4.
    assert readers.mean_luma(_blank(7)) >= BF6.black_luma


# --- OCR plumbing, with the engine faked --------------------------------------


class _FakeOcrResult:
    """rapidocr 3.x's result object: boxes, txts and scores, None when empty."""

    def __init__(self, hits):
        if hits:
            self.boxes = np.array([h[0] for h in hits], dtype=np.float32)
            self.txts = tuple(h[1] for h in hits)
            self.scores = tuple(h[2] for h in hits)
        else:
            self.boxes = self.txts = self.scores = None


class _FakeEngine:
    """Answers by crop size, so each region gets its own canned hits (in 2x crop px)."""

    def __init__(self, by_shape):
        self.by_shape = by_shape
        self.calls: list[tuple[int, int]] = []

    def __call__(self, img):
        shape = img.shape[:2]
        self.calls.append(shape)
        return _FakeOcrResult(self.by_shape.get(shape, []))


def _quad(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def test_ocr_boxes_maps_the_result_object_back_to_frame_pixels():
    engine = _FakeEngine({(40, 100): [(_quad(10, 4, 60, 24), "KILL", 0.97)]})
    out = readers.ocr_boxes(engine, _blank(), (100, 200, 50, 20))
    assert out == [{"text": "KILL", "conf": 0.97, "x0": 105, "x1": 130, "y0": 202, "y1": 212}]
    assert readers.ocr_boxes(_FakeEngine({}), _blank(), (100, 200, 50, 20)) == []


def test_feed_rows_pair_killer_and_victim_and_drop_left_aligned_text():
    boxes = [
        {"text": "WolfRunner", "conf": 0.99, "x0": 1050, "x1": 1110, "y0": 30, "y1": 40},
        {"text": "Wildwoods04", "conf": 0.95, "x0": 1160, "x1": 1250, "y0": 31, "y1": 41},
        # A scoreboard row ending well left of the right-aligned feed edge.
        {"text": "SQUAD ALPHA", "conf": 0.99, "x0": 960, "x1": 1100, "y0": 210, "y1": 220},
        {"text": "51", "conf": 0.99, "x0": 1200, "x1": 1250, "y0": 60, "y1": 70},  # 2 digits
        {"text": "x", "conf": 0.99, "x0": 1200, "x1": 1250, "y0": 90, "y1": 100},  # 1 char
    ]
    rows = readers.feed_rows(boxes, 1215)
    assert len(rows) == 1
    assert rows[0]["killer"]["text"] == "WolfRunner" and rows[0]["victim"]["text"] == "Wildwoods04"
    assert rows[0]["y"] == 36


def test_feed_rows_keep_a_two_character_gamertag():
    boxes = [
        {"text": "Zi", "conf": 0.99, "x0": 1100, "x1": 1112, "y0": 30, "y1": 40},
        {"text": "OneTeaSpoon", "conf": 0.98, "x0": 1160, "x1": 1250, "y0": 31, "y1": 41},
    ]
    (row,) = readers.feed_rows(boxes, 1215)
    assert row["killer"]["text"] == "Zi" and row["victim"]["text"] == "OneTeaSpoon"


def test_icon_segmentation_finds_the_killer_coloured_icon_between_the_names():
    frame = _blank()
    pale, red = (200, 200, 200), (60, 60, 230)
    frame[30:42, 1000:1060] = pale  # killer name
    frame[30:42, 1080:1106] = pale  # weapon icon, 26x12
    frame[30:42, 1130:1250] = red  # victim name
    row = {
        "y": 36,
        "killer": {"x0": 1000, "x1": 1060, "y0": 30, "y1": 42},
        "victim": {"x0": 1130, "x1": 1250, "y0": 30, "y1": 42},
    }
    icon = readers.pick_icon(readers.icon_segments(frame, row))
    assert icon is not None and (icon["w"], icon["h"]) == (26, 12)
    # No killer (an environment death) has no icon to segment.
    assert readers.icon_segments(frame, {**row, "killer": None}) is None


def test_card_fields_are_read_by_position_not_line_order():
    assert BF6 is not None
    boxes = [  # 307 at 5.5 s, as the 3.x OCR returned it
        {"text": "+100", "x0": 1014, "x1": 1040, "y0": 446, "y1": 464},
        {"text": "YOU0 1FOE", "x0": 1121, "x1": 1200, "y0": 447, "y1": 464},
        {"text": "CAPTURE", "x0": 1030, "x1": 1090, "y0": 466, "y1": 478},
        {"text": "SHADOWRANGER807", "x0": 1055, "x1": 1180, "y0": 492, "y1": 506},
        {"text": "214", "x0": 1220, "x1": 1240, "y0": 496, "y1": 518},  # rank, right of the name
        {"text": "Pax Armata Contractor", "x0": 1054, "x1": 1190, "y0": 510, "y1": 523},
        {"text": "USG-90", "x0": 1019, "x1": 1070, "y0": 627, "y1": 642},
        {"text": "SUBMACHINE GUN", "x0": 1020, "x1": 1120, "y0": 644, "y1": 656},
        {"text": "DAMAGE LOG", "x0": 1099, "x1": 1190, "y0": 677, "y1": 693},
    ]
    assert readers.card_fields(boxes, BF6) == {
        "killer": "SHADOWRANGER807", "title": "Pax Armata Contractor",
        "weapon": "USG-90", "weapon_class": "SUBMACHINE GUN",
    }


def test_read_frame_runs_the_card_ocr_only_while_the_gate_matches(monkeypatch):
    assert BF6 is not None
    feed_shape = (BF6.feed_box[3] * 2, BF6.feed_box[2] * 2)
    card_shape = (BF6.card_box[3] * 2, BF6.card_box[2] * 2)
    engine = _FakeEngine({
        # Feed crop origin is (940, 18); 2x crop px. One row right-aligned to x~1250.
        feed_shape: [
            (_quad(200, 20, 330, 40), "WolfRunner", 0.99),
            (_quad(440, 22, 620, 42), "Wildwoods04", 0.9),
        ],
        card_shape: [(_quad(88, 106, 340, 134), "SHADOWRANGER807", 0.95)],
    })
    monkeypatch.setattr(readers, "ocr_engine", lambda threads: engine)

    plain = readers.read_frame(1.0, _blank(30), BF6)
    assert plain.card is None
    assert card_shape not in engine.calls
    assert [(ln.killer, ln.victim, ln.conf) for ln in plain.feed] == [("WolfRunner", "Wildwoods04", 0.9)]

    gated = _blank(30)
    _paste_template(gated, "damage_log")
    read = readers.read_frame(5.5, gated, BF6)
    assert read.ncc["damage_log"] >= BF6.ncc_on
    assert read.card == {"killer": "SHADOWRANGER807"}


def test_read_frame_reads_the_banner_row_and_times_each_region(monkeypatch):
    assert BF6 is not None and BF6.banner_box is not None
    # The 2x crop (108x680) is padded below to 2:1, so detection runs on 340x680.
    width = BF6.banner_box[2] * 2
    banner_shape = (int(width / readers.MAX_OCR_ASPECT), width)
    engine = _FakeEngine({banner_shape: [(_quad(150, 30, 520, 70), "LAST SQUAD MEMBER ALIVE", 0.96)]})
    monkeypatch.setattr(readers, "ocr_engine", lambda threads: engine)
    read = readers.read_frame(39.5, _with_banner("banner_294_39.0_last_squad_member_alive.png"), BF6)
    assert read.banners == ["LAST SQUAD MEMBER ALIVE"]
    assert banner_shape in engine.calls
    # The card OCR is gated off, so it has no time; the rest add up to the total.
    assert set(read.ocr_region_s) == {"feed", "label", "banner"}
    assert sum(read.ocr_region_s.values()) == pytest.approx(read.ocr_s, abs=0.005)


FIXTURES = Path(__file__).parent / "fixtures" / "hud"
# Real 1x banner-row crops at 2 fps: 162's SQUAD WIPE is the weakest banner in the
# measured set and 201's orange RETURN TO COMBAT AREA never reaches luma 200.
BANNER_CROPS = {
    "banner_162_39.0_squad_wipe.png": "SQUAD WIPE",
    "banner_201_39.0_return_to_combat_area.png": "RETURN TO COMBAT AREA",
    "banner_294_39.0_last_squad_member_alive.png": "LAST SQUAD MEMBER ALIVE",
}


def _with_banner(name: str, luma: int = 30) -> np.ndarray:
    import cv2

    assert BF6 is not None and BF6.banner_box is not None
    frame = _blank(luma)
    x, y, w, h = BF6.banner_box
    frame[y:y + h, x:x + w] = not_none(cv2.imread(str(FIXTURES / name)))
    return frame


def _banner_fake(monkeypatch):
    assert BF6 is not None and BF6.banner_box is not None
    width = BF6.banner_box[2] * 2
    banner_shape = (int(width / readers.MAX_OCR_ASPECT), width)
    engine = _FakeEngine({banner_shape: [(_quad(150, 30, 520, 70), "SQUAD WIPE", 0.96)]})
    monkeypatch.setattr(readers, "ocr_engine", lambda threads: engine)
    return engine, banner_shape


@pytest.mark.parametrize("luma", [0, 30, 128, 255])
def test_a_flat_banner_row_skips_the_banner_ocr(monkeypatch, luma):
    assert BF6 is not None
    engine, banner_shape = _banner_fake(monkeypatch)
    read = readers.read_frame(10.0, _blank(luma), BF6)
    assert banner_shape not in engine.calls
    assert read.banners == [] and "banner" not in read.ocr_region_s


def test_a_noisy_dark_banner_row_skips_the_banner_ocr(monkeypatch):
    assert BF6 is not None
    engine, banner_shape = _banner_fake(monkeypatch)
    frame = np.random.default_rng(0).integers(0, 30, (readers.H, readers.W, 3), np.uint8)
    readers.read_frame(10.0, frame, BF6)
    assert banner_shape not in engine.calls


@pytest.mark.parametrize("name", sorted(BANNER_CROPS))
def test_a_real_banner_crop_passes_the_gate_and_is_read(monkeypatch, name):
    assert BF6 is not None and BF6.banner_box is not None
    frame = _with_banner(name)
    # 2x margin over the threshold, the margin the threshold was chosen with.
    assert readers.banner_stroke_px(frame, BF6.banner_box) >= 2 * readers.BANNER_MIN_STROKE_PX
    engine, banner_shape = _banner_fake(monkeypatch)
    read = readers.read_frame(39.0, frame, BF6)
    assert banner_shape in engine.calls and read.banners == ["SQUAD WIPE"]
    assert "banner" in read.ocr_region_s


@pytest.mark.slow
@pytest.mark.parametrize("name", sorted(BANNER_CROPS))
def test_the_real_ocr_reads_each_banner_crop_past_the_gate(name):
    assert BF6 is not None and BF6.banner_box is not None
    read = readers.read_frame(39.0, _with_banner(name), BF6)
    assert BANNER_CROPS[name] in {timeline.norm_banner(b, BF6) for b in read.banners}, read.banners


def test_a_frame_read_round_trips_through_json():
    read = readers.FrameRead(
        t=16.5, luma=51.8, ncc={"damage_log": 0.2},
        feed=[readers.FeedLine(y=36, killer="WolfRunner", victim="Wildwoods04", conf=1.0, icon=(14, 11))],
        labels=["HEADSHOT x2"], card={"killer": "X"}, banners=["SOUAD WIPE"], ocr_s=1.2,
        ocr_region_s={"feed": 0.5, "label": 0.4, "banner": 0.3},
    )
    assert readers.FrameRead.from_dict(read.to_dict()) == read


# --- ffmpeg -------------------------------------------------------------------


@pytest.mark.slow
def test_iter_frames_samples_on_an_exact_grid(tmp_path):
    clip = tmp_path / "grey.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=640x360:r=30:d=2",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)],
        check=True,
    )
    frames = list(readers.iter_frames(clip, 2.0))
    assert [t for t, _ in frames] == [0.0, 0.5, 1.0, 1.5]
    assert frames[0][1].shape == (720, 1280, 3)
    with pytest.raises(readers.HudDecodeError):
        list(readers.iter_frames(tmp_path / "missing.mp4", 2.0))


@pytest.mark.slow
def test_read_frame_on_a_real_309_frame(tmp_path):
    """309 at 16.5 s: WolfRunner's sniper line onto Wildwoods04 is on screen."""
    renditions = os.environ.get("SQUADCAM_HUD_ACCEPT_RENDITIONS_DIR")
    if not renditions:
        pytest.skip("SQUADCAM_HUD_ACCEPT_RENDITIONS_DIR not set")
    assert BF6 is not None
    local = tmp_path / "309.mp4"
    shutil.copyfile(Path(renditions) / "309.mp4", local)
    frame = next(img for t, img in readers.iter_frames(local, 2.0) if t == 16.5)
    read = readers.read_frame(16.5, frame, BF6)
    # OCR garbles the owner's name ("WolfRlnner"); the fuzzy match is the timeline's job.
    owner = [ln for ln in read.feed if ln.killer and ln.killer.lower().startswith("bear")]
    assert owner, [(ln.killer, ln.victim) for ln in read.feed]
    assert any(ln.icon is not None and ln.conf >= 0.8 for ln in owner)
    assert read.luma > BF6.black_luma and read.card is None


def _stub_ffmpeg(monkeypatch, script: str) -> None:
    """Run `sh -c script` in place of ffmpeg, keeping iter_frames' stdout/stderr wiring."""
    real = subprocess.Popen

    def _popen(_cmd, **kw):
        return real(["sh", "-c", script], **kw)

    monkeypatch.setattr(readers.subprocess, "Popen", _popen)


def test_iter_frames_watchdog_kills_a_wedged_decoder(monkeypatch, tmp_path):
    # One frame, then a decoder that blocks the pipe forever: the between-frames check
    # never runs, so only the watchdog ends it.
    _stub_ffmpeg(monkeypatch, f"head -c {readers.W * readers.H * 3} /dev/zero; exec sleep 60")
    got = []
    with pytest.raises(readers.HudDecodeTimeout):
        for t, _img in readers.iter_frames(tmp_path / "x.mp4", 2.0, timeout_s=0.5):
            got.append(t)
    assert got == [0.0]


def test_iter_frames_survives_a_stderr_flood_and_keeps_its_tail(monkeypatch, tmp_path):
    # 256 KiB of stderr before any frame fills a 64 KiB pipe; a temp file cannot.
    _stub_ffmpeg(monkeypatch, "head -c 262144 /dev/zero | tr '\\0' e >&2; "
                 f"head -c {readers.W * readers.H * 3} /dev/zero; echo boom >&2; exit 3")
    got = []
    with pytest.raises(readers.HudDecodeError, match="ffmpeg exited 3: .*boom"):
        for t, _img in readers.iter_frames(tmp_path / "x.mp4", 2.0, timeout_s=10):
            got.append(t)
    assert got == [0.0]


def test_the_ort_spin_patch_finds_rapidocrs_session_options():
    # rapidocr floats; if it moves OrtInferSession._init_sess_opts the HUD keeps
    # running with spin-wait on (readers._turn_off_ort_spinning), and this says so.
    from rapidocr.inference_engine.onnxruntime import main as ort_main

    assert callable(getattr(ort_main.OrtInferSession, "_init_sess_opts", None))
    assert readers._turn_off_ort_spinning() == "off"
    class Cfg(dict):
        enable_cpu_mem_arena = False

    opts = ort_main.OrtInferSession._init_sess_opts(Cfg())
    assert opts.get_session_config_entry("session.intra_op.allow_spinning") == "0"
    assert readers._turn_off_ort_spinning() == "off"  # idempotent


def test_each_thread_gets_its_own_ocr_engine(monkeypatch):
    import threading

    built = []
    monkeypatch.setattr(readers, "_build_engine", lambda threads: built.append(threads) or object())
    monkeypatch.setattr(readers, "_engines", threading.local())
    here = readers.ocr_engine(2)
    assert readers.ocr_engine(2) is here
    other = []
    t = threading.Thread(target=lambda: other.append(readers.ocr_engine(2)))
    t.start()
    t.join()
    assert other[0] is not here and built == [2, 2]


def test_choose_input_records_source_probe_error_when_probe_fails(monkeypatch, tmp_path, caplog):
    src = tmp_path / "src.mp4"
    rend = tmp_path / "rend.mp4"
    src.write_bytes(b"bad")
    rend.write_bytes(b"bad")

    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, "", "moov atom not found")

    monkeypatch.setattr(readers.subprocess, "run", fake_run)
    with caplog.at_level("WARNING"):
        inp = readers.choose_input(src, rend)

    assert inp.record["fallback"] == "source_unreadable"
    assert inp.record["source_probe_error"]["returncode"] == 1
    assert "moov atom not found" in inp.record["source_probe_error"]["stderr"]
    assert any("moov atom not found" in r.getMessage() for r in caplog.records)


def test_qsv_decode_available_records_probe_error_next_to_no_device(monkeypatch, tmp_path, caplog):
    from squadcam_backend.config import Settings

    assert BF6 is not None
    readers.qsv_decode_available.cache_clear()
    monkeypatch.setattr(readers, "_qsv_probe_error", None)

    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, "", "Cannot open /dev/dri/renderD128")

    monkeypatch.setattr(readers.subprocess, "run", fake_run)
    monkeypatch.setattr(
        readers,
        "choose_input",
        lambda s, r: readers.HudInput(
            s,
            {"read": "source", "height": 2160, "tonemapped": False},
            retime_vf="settb=1/60",
            source_vf="scale=2560:1440",
            qsv_format="nv12",
        ),
    )

    try:
        with caplog.at_level("INFO"):
            record = timeline.build_timeline(
                tmp_path / "r.mp4",
                BF6,
                [],
                Settings(hud_enabled=True, hud_hw_decode=True),
                source=tmp_path / "s.mp4",
                frames=lambda _p, fps, **k: iter([(0.0, None)]),
                read=lambda t, *_a, **_k: readers.FrameRead(t=t, luma=50.0),
            )
        assert record["input"]["decode_skip"] == "no_device"
        assert record["input"]["qsv_probe_error"]["returncode"] == 1
        assert "renderD128" in record["input"]["qsv_probe_error"]["stderr"]
        assert any("renderD128" in r.getMessage() for r in caplog.records)
    finally:
        readers.qsv_decode_available.cache_clear()
        readers._qsv_probe_error = None
