"""ASR transcript-context tests (3.3 / D10). The Parakeet HTTP call is mocked
everywhere except the one opt-in `slow` live test; this suite asserts the
degrade contract (disabled / down / timeout / silent -> None, never raises) and
that a transcript flows into the detection prompt while ASR-off leaves detection
untouched. In-memory StaticPool engine for the detect_clip integration tests,
same shape as test_detect.py.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from email.message import Message
from pathlib import Path

import pytest
from conftest import not_none
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from squadcam_backend import asr, detect
from squadcam_backend.config import Settings
from squadcam_backend.models import Clip, ClipStatus, User

ASR_ON = Settings(asr_enabled=True, asr_base_url="http://asr.test")
ASR_OFF = Settings(asr_enabled=False)
# Detection configured AND ASR configured — the live wiring the integration
# tests exercise (both must be on for a transcript to reach the prompt).
DETECT_ASR_ON = Settings(
    detect_enabled=True, dgx_base_url="http://dgx.test",
    asr_enabled=True, asr_base_url="http://asr.test",
)
# Detection on, ASR off — detection must run identically with no transcript.
DETECT_ASR_OFF = Settings(detect_enabled=True, dgx_base_url="http://dgx.test")

_ASR_BODY = {
    "segments": [
        {"start": 11.68, "end": 14.32, "text": "I'm in a trash can, okay."},
        {"start": 17.28, "end": 19.28, "text": "It is not even close on this one."},
    ],
    "words": [],
    "text": "I'm in a trash can, okay. It is not even close on this one.",
}


class _FakeResp:
    def __init__(self, payload):
        self._b = json.dumps(payload).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _mock_urlopen(monkeypatch, payload):
    from squadcam_backend.dgx_http import user_agent

    def _open(req, timeout):
        assert req.get_header("User-agent") == user_agent("asr")
        return _FakeResp(payload)

    monkeypatch.setattr(asr.urllib.request, "urlopen", _open)


def _clip_file(tmp_path) -> Path:
    p = tmp_path / "clip.mp4"
    p.write_bytes(b"\x00\x00\x00\x18ftypmp42fakebytes")  # not real mp4 — HTTP is mocked
    return p


# --- format_transcript: response-shape handling --------------------------------

_TIMED = (
    "[0:11.7–0:14.3] I'm in a trash can, okay.\n"
    "[0:17.3–0:19.3] It is not even close on this one."
)


def test_format_transcript_prefers_timed_segments():
    assert asr.format_transcript(_ASR_BODY) == _TIMED


def test_format_transcript_renders_minutes():
    body = {"segments": [{"start": 72.04, "end": 75.0, "text": " no way "}], "text": "no way"}
    assert asr.format_transcript(body) == "[1:12.0–1:15.0] no way"


def test_format_transcript_segments_without_times_fall_back_to_top_level_text():
    body = {"segments": [{"text": "hi"}, {"start": 1.0, "text": "there"}], "text": "hi there all"}
    assert asr.format_transcript(body) == "hi there all"


def test_format_transcript_falls_back_to_segment_texts():
    body = {"segments": [{"text": " hi "}, {"text": "there"}], "text": ""}
    assert asr.format_transcript(body) == "hi there"


def test_format_transcript_drops_a_segment_with_a_non_finite_start():
    body = {
        "segments": [
            {"start": float("nan"), "end": 2.0, "text": "lost"},
            {"start": 3.0, "end": float("inf"), "text": "also lost"},
            {"start": 4.0, "end": 5.5, "text": "kept"},
            {"start": 6.0, "end": 7.0, "text": "   "},
        ],
        "text": "lost also lost kept",
    }
    assert asr.format_transcript(body) == "[0:04.0–0:05.5] kept"


def test_format_transcript_empty_speech_is_blank():
    assert asr.format_transcript({"segments": [], "words": [], "text": ""}) == ""
    assert asr.format_transcript({}) == ""
    assert asr.format_transcript("nonsense") == ""  # bad shape -> ""


# --- transcribe: happy path + every degrade -----------------------------------

def test_transcribe_returns_timed_lines(monkeypatch, tmp_path):
    _mock_urlopen(monkeypatch, _ASR_BODY)
    out = asr.transcribe(_clip_file(tmp_path), ASR_ON)
    assert out == _TIMED


def test_transcribe_all_blank_segments_and_text_returns_none(monkeypatch, tmp_path):
    _mock_urlopen(monkeypatch, {"segments": [{"start": 0.0, "end": 1.0, "text": " "}], "text": ""})
    assert asr.transcribe(_clip_file(tmp_path), ASR_ON) is None


def test_transcribe_empty_speech_returns_none(monkeypatch, tmp_path):
    # No speech is a valid result, not an error -> None (nothing to feed prompt).
    _mock_urlopen(monkeypatch, {"segments": [], "words": [], "text": ""})
    assert asr.transcribe(_clip_file(tmp_path), ASR_ON) is None


def test_transcribe_disabled_returns_none_without_calling(monkeypatch, tmp_path):
    def _boom(req, timeout):
        raise AssertionError("must not hit the service when ASR is off")
    monkeypatch.setattr(asr.urllib.request, "urlopen", _boom)
    assert asr.transcribe(_clip_file(tmp_path), ASR_OFF) is None


def test_transcribe_service_down_returns_none(monkeypatch, tmp_path):
    def _raise(req, timeout):
        raise asr.urllib.error.URLError("connection refused")
    monkeypatch.setattr(asr.urllib.request, "urlopen", _raise)
    assert asr.transcribe(_clip_file(tmp_path), ASR_ON) is None


def test_transcribe_timeout_returns_none(monkeypatch, tmp_path):
    def _raise(req, timeout):
        raise TimeoutError("timed out")
    monkeypatch.setattr(asr.urllib.request, "urlopen", _raise)
    assert asr.transcribe(_clip_file(tmp_path), ASR_ON) is None


def test_transcribe_bad_json_returns_none(monkeypatch, tmp_path):
    class _BadResp(_FakeResp):
        def read(self):
            return b"<html>not json</html>"
    monkeypatch.setattr(asr.urllib.request, "urlopen", lambda req, timeout: _BadResp({}))
    assert asr.transcribe(_clip_file(tmp_path), ASR_ON) is None


def test_transcribe_missing_rendition_returns_none(monkeypatch, tmp_path):
    def _boom(req, timeout):
        raise AssertionError("must not upload a missing file")
    monkeypatch.setattr(asr.urllib.request, "urlopen", _boom)
    assert asr.transcribe(tmp_path / "nope.mp4", ASR_ON) is None


def test_transcribe_bad_base_url_returns_none(monkeypatch, tmp_path):
    def _boom(req, timeout):
        raise AssertionError("must not call a non-http URL")
    monkeypatch.setattr(asr.urllib.request, "urlopen", _boom)
    bad = Settings(asr_enabled=True, asr_base_url="file:///etc/passwd")
    assert asr.transcribe(_clip_file(tmp_path), bad) is None


def test_transcribe_never_raises(monkeypatch, tmp_path):
    # An unexpected internal error must degrade to None, not propagate into
    # detect_clip's flow.
    def _explode(req, timeout):
        raise RuntimeError("boom")
    monkeypatch.setattr(asr.urllib.request, "urlopen", _explode)
    assert asr.transcribe(_clip_file(tmp_path), ASR_ON) is None


# --- diag: a failed call is told apart from a silent clip ----------------------

def _urlopen_raises(monkeypatch, exc):
    def _raise(req, timeout):
        raise exc
    monkeypatch.setattr(asr.urllib.request, "urlopen", _raise)


def test_transcribe_diag_names_an_unreachable_service(monkeypatch, tmp_path):
    _urlopen_raises(monkeypatch, asr.urllib.error.URLError("connection refused"))
    diag: dict = {}
    assert asr.transcribe(_clip_file(tmp_path), ASR_ON, diag=diag) is None
    assert diag["asr_error"] == "asr_unreachable"
    assert diag["asr_error_detail"]["type"] == "URLError"
    assert "connection refused" in diag["asr_error_detail"]["message"]


def test_transcribe_diag_names_a_timeout(monkeypatch, tmp_path):
    _urlopen_raises(monkeypatch, TimeoutError("timed out"))
    diag: dict = {}
    asr.transcribe(_clip_file(tmp_path), ASR_ON, diag=diag)
    assert diag["asr_error"] == "asr_timeout"


def test_transcribe_diag_names_an_http_error_with_its_status(monkeypatch, tmp_path):
    _urlopen_raises(monkeypatch, asr.urllib.error.HTTPError(
        "http://asr.test/transcribe_upload", 500, "Internal Server Error", Message(), None))
    diag: dict = {}
    asr.transcribe(_clip_file(tmp_path), ASR_ON, diag=diag)
    assert diag["asr_error"] == "asr_http_error"
    assert diag["asr_error_detail"]["status"] == 500


def test_transcribe_diag_names_a_bad_body(monkeypatch, tmp_path):
    class _BadResp(_FakeResp):
        def read(self):
            return b"<html>not json</html>"
    monkeypatch.setattr(asr.urllib.request, "urlopen", lambda req, timeout: _BadResp({}))
    diag: dict = {}
    asr.transcribe(_clip_file(tmp_path), ASR_ON, diag=diag)
    assert diag["asr_error"] == "asr_bad_body"


@pytest.mark.parametrize("body", [[], {"unexpected": True}, {"segments": None, "text": 3}])
def test_transcribe_diag_names_json_that_is_not_a_transcript(monkeypatch, tmp_path, body):
    # Valid JSON of the wrong shape is a failed call, never read as a silent clip.
    _mock_urlopen(monkeypatch, body)
    diag: dict = {}
    assert asr.transcribe(_clip_file(tmp_path), ASR_ON, diag=diag) is None
    assert diag["asr_error"] == "asr_bad_body"


def test_transcribe_diag_names_an_unexpected_failure(monkeypatch, tmp_path):
    _urlopen_raises(monkeypatch, RuntimeError("boom"))
    diag: dict = {}
    assert asr.transcribe(_clip_file(tmp_path), ASR_ON, diag=diag) is None
    assert diag["asr_error"] == "asr_exception"
    assert diag["asr_error_detail"] == {"type": "RuntimeError", "message": "boom"}


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_transcribe_diag_stays_empty_for_a_silent_clip(monkeypatch, tmp_path):
    _mock_urlopen(monkeypatch, {"segments": [], "words": [], "text": ""})
    clip = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=1",
                    "-f", "lavfi", "-i", "anullsrc=d=1", "-c:v", "libx264", "-c:a", "aac",
                    "-shortest", str(clip)], check=True)
    diag: dict = {}
    assert asr.transcribe(clip, ASR_ON, diag=diag) is None
    assert diag == {}  # silence is not a failure, and its audio track uploaded as .m4a


def test_transcribe_diag_stays_empty_with_asr_off(tmp_path):
    diag: dict = {}
    asr.transcribe(_clip_file(tmp_path), ASR_OFF, diag=diag)
    assert diag == {}


# --- detect_clip integration: transcript flows in, ASR-off/failure still runs -

@pytest.fixture
def db(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(User(
            gamertag="WolfRunner", real_name="Devon",
            tz="America/Los_Angeles", resilio_folder="atlas",
        ))
        s.commit()
    monkeypatch.setattr(detect, "engine", engine)
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    return engine


def _add_clip(engine, rendition: str) -> int:
    with Session(engine) as s:
        clip = Clip(
            owner_user_id=1, original_filename="c.mp4", original_path="/c.mp4",
            status=ClipStatus.READY, web_rendition_path=rendition,
        )
        s.add(clip)
        s.commit()
        return not_none(clip.id)


_GOOD_RAW = {"auto_post": False, "confidence": 0.5,
             "reason": "r", "caption": "c", "tags": ["t"]}


def _capture_messages(monkeypatch):
    """Stub call_vlm to capture the messages it's handed, returning a valid verdict."""
    seen = {}

    def _fake_call_vlm(messages, settings, diag=None, **kwargs):
        seen["messages"] = messages
        return dict(_GOOD_RAW)

    monkeypatch.setattr(detect, "call_vlm", _fake_call_vlm)
    return seen


def test_detect_clip_passes_transcript_into_prompt(db, monkeypatch, tmp_path):
    frame = tmp_path / "f_01.jpg"; frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "transcribe", lambda *a, **k: "hello gg nice shot")
    seen = _capture_messages(monkeypatch)
    cid = _add_clip(db, str(frame))

    detect.detect_clip(cid, settings=DETECT_ASR_ON)

    user_text = seen["messages"][1]["content"][0]["text"]
    assert "hello gg nice shot" in user_text
    assert "Players said (timestamped; weak context, may be unrelated banter):" in user_text
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert not_none(clip.detection_json)["had_transcript"] is True
    assert not_none(clip.detection_json)["transcript"] == "hello gg nice shot"


def test_detect_clip_runs_with_asr_off(db, monkeypatch, tmp_path):
    # ASR unconfigured: real transcribe() returns None immediately; detection
    # produces its verdict with no "Players said" block.
    frame = tmp_path / "f_01.jpg"; frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    seen = _capture_messages(monkeypatch)
    cid = _add_clip(db, str(frame))

    detect.detect_clip(cid, settings=DETECT_ASR_OFF)

    user_text = seen["messages"][1]["content"][0]["text"]
    assert "Players said" not in user_text
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert not_none(clip.detection_json)["had_transcript"] is False
    assert not_none(clip.detection_json)["transcript"] is None
    assert clip.ai_tags == ["t"]  # detection still ran and stored the verdict


def test_detect_clip_runs_when_asr_fails(db, monkeypatch, tmp_path):
    # ASR configured but the service is down (transcribe -> None): detection is
    # unaffected, verdict still stored, had_transcript False.
    frame = tmp_path / "f_01.jpg"; frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "transcribe", lambda *a, **k: None)
    _capture_messages(monkeypatch)
    cid = _add_clip(db, str(frame))

    detect.detect_clip(cid, settings=DETECT_ASR_ON)

    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert not_none(clip.detection_json)["had_transcript"] is False
    assert clip.ai_tags == ["t"]


# --- live DGX (opt-in, slow) --------------------------------------------------

@pytest.mark.slow
def test_transcribe_live_dgx():
    """Real Parakeet call on the known-good sample. Skips unless SQUADCAM_ASR_LIVE_URL
    is set (the service is tailnet-only) and the sample clip is present.
    Uses SQUADCAM_ASR_LIVE_URL, not SQUADCAM_ASR_BASE_URL: conftest.py blanks the latter for
    test isolation, so reading it here would always skip even when explicitly set."""
    base = os.environ.get("SQUADCAM_ASR_LIVE_URL")
    if not base:
        pytest.skip("SQUADCAM_ASR_LIVE_URL not set")
    sample = (
        Path(__file__).resolve().parents[2]
        / "docs/reference/video_reference/Battlefield 6"
        / "Battlefield 6 2026.08.18 - 21.22.04.11.DVR.mp4"
    )
    if not sample.is_file():
        pytest.skip(f"sample clip not present at {sample}")
    out = asr.transcribe(sample, Settings(asr_enabled=True, asr_base_url=base))
    assert out is not None
    assert "close" in out.lower()  # from "it is not even close on this one"


# --- the ASR failure lands in detection_json, beside had_transcript ------------

def test_detect_clip_records_a_failed_asr_call(db, monkeypatch, tmp_path):
    frame = tmp_path / "f_01.jpg"; frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: None)
    _urlopen_raises(monkeypatch, asr.urllib.error.URLError("connection refused"))
    _capture_messages(monkeypatch)
    cid = _add_clip(db, str(frame))

    detect.detect_clip(cid, settings=DETECT_ASR_ON)

    with Session(db) as s:
        dj = not_none(not_none(s.get(Clip, cid)).detection_json)
    assert dj["had_transcript"] is False and dj["asr_error"] == "asr_unreachable"
    assert dj["asr_error_detail"]["type"] == "URLError"
    assert dj["confidence"] == 0.5  # the verdict still landed


def test_detect_clip_records_no_asr_error_for_a_silent_clip(db, monkeypatch, tmp_path):
    frame = tmp_path / "f_01.jpg"; frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: None)
    _mock_urlopen(monkeypatch, {"segments": [], "text": ""})
    _capture_messages(monkeypatch)
    cid = _add_clip(db, str(frame))

    detect.detect_clip(cid, settings=DETECT_ASR_ON)

    with Session(db) as s:
        dj = not_none(not_none(s.get(Clip, cid)).detection_json)
    assert dj["had_transcript"] is False and "asr_error" not in dj


def test_reanalyze_records_a_failed_asr_call(db, monkeypatch, tmp_path):
    frame = tmp_path / "f_01.jpg"; frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: None)
    _urlopen_raises(monkeypatch, TimeoutError("timed out"))
    _capture_messages(monkeypatch)
    cid = _add_clip(db, str(frame))

    assert detect.reanalyze_clip(cid, note="", request_id=7, settings=DETECT_ASR_ON) is None

    with Session(db) as s:
        dj = not_none(not_none(s.get(Clip, cid)).detection_json)
    assert dj["trigger"] == "reanalyze" and dj["had_transcript"] is False
    assert dj["asr_error"] == "asr_timeout"
    assert dj["asr_error_detail"] == {"type": "TimeoutError", "message": "timed out"}


# --- the upload: audio track only ------------------------------------------------

def _capture_upload(monkeypatch) -> dict:
    seen: dict = {}

    def post(url, field, name, data, content_type, timeout, diag):
        seen.update(name=name, size=len(data), content_type=content_type)
        return dict(_ASR_BODY)

    monkeypatch.setattr(asr, "_post_multipart", post)
    return seen


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_transcribe_uploads_only_the_audio_track(monkeypatch, tmp_path):
    clip = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=2",
                    "-f", "lavfi", "-i", "sine=f=440:d=2", "-c:v", "libx264", "-c:a", "aac",
                    "-shortest", str(clip)], check=True)
    seen = _capture_upload(monkeypatch)
    diag: dict = {}
    assert asr.transcribe(clip, ASR_ON, diag=diag) == _TIMED
    assert (seen["name"], seen["content_type"]) == ("clip.m4a", "audio/mp4")
    assert 0 < seen["size"] < clip.stat().st_size / 2
    assert "asr_upload" not in diag


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
@pytest.mark.parametrize("audioless", [True, False], ids=["video-only", "unreadable"])
def test_an_audioless_or_unreadable_rendition_uploads_the_mp4(monkeypatch, tmp_path, audioless):
    seen = _capture_upload(monkeypatch)
    if audioless:
        clip = tmp_path / "clip.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=s=320x180:r=30:d=1", "-c:v", "libx264", str(clip)], check=True)
    else:
        clip = _clip_file(tmp_path)
    diag: dict = {}
    assert asr.transcribe(clip, ASR_ON, diag=diag) == _TIMED
    assert (seen["name"], seen["content_type"]) == ("clip.mp4", "video/mp4")
    assert seen["size"] == clip.stat().st_size
    assert diag["asr_upload"] == "mp4_fallback"
    assert diag["asr_upload_detail"]


def test_detect_clip_records_asr_upload_detail_on_mp4_fallback(db, monkeypatch, tmp_path):
    frame = tmp_path / "f_01.jpg"
    frame.write_bytes(b"\xff\xd8\xff")
    rend = _clip_file(tmp_path)
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: None)
    monkeypatch.setattr(
        asr.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "Output file is empty"),
    )
    _mock_urlopen(monkeypatch, _ASR_BODY)
    _capture_messages(monkeypatch)
    cid = _add_clip(db, str(rend))

    detect.detect_clip(cid, settings=DETECT_ASR_ON)

    with Session(db) as s:
        dj = not_none(not_none(s.get(Clip, cid)).detection_json)
    assert dj["asr_upload"] == "mp4_fallback"
    assert dj["asr_upload_detail"]["stderr"] == "Output file is empty"
    assert dj["asr_upload_detail"]["returncode"] == 1
