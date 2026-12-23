"""Detection tests (R5/D10). The VLM HTTP call and ffmpeg are mocked everywhere
except the one `slow` real-frame-sampling test; this suite asserts the verdict
contract, the degrade paths, roster context, and the worker reconcile — the logic
that keeps a bad model response or a downed DGX from crashing or stalling the
pipeline. In-memory StaticPool engine monkeypatched onto the modules, same shape
as test_worker.py.
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from email.message import Message
from pathlib import Path

import pytest
from conftest import not_none
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine
from tenacity import wait_none

from squadcam_backend import detect, worker
from squadcam_backend.config import Settings
from squadcam_backend.models import (
    Clip,
    ClipStatus,
    Gamertag,
    User,
    utcnow,
)

DGX_ON = Settings(
    detect_enabled=True,
    dgx_base_url="http://dgx.test",
    slack_dm_on_ready=False,
    dgx_retry_attempts=1,  # single probe -> no tenacity backoff waits in unit tests
    dgx_model="qwen3.8-27b-vl",  # pinned: swap-fallback assertions depend on it (not a shell SQUADCAM_*)
)
DGX_ON_DM = Settings(
    detect_enabled=True, dgx_base_url="http://dgx.test", slack_dm_on_ready=True,
    dgx_retry_attempts=1,
)
DGX_OFF = Settings(detect_enabled=False)
# Pass 2 is off by default (D14); the rescore tests opt in at the old 0.5 bar.
RESCORE_ON = DGX_ON.model_copy(update={"detect_rescore_threshold": 0.5})
# DGX unreachable + Gemini configured -> the cloud fallback path.
DGX_ON_GEMINI = Settings(
    detect_enabled=True, dgx_base_url="http://dgx.test", gemini_api_key="test-key",
    dgx_retry_attempts=1,
)

_GOOD_RAW = {
    "title": "Two headshots on the M2010",
    "auto_post": True,
    "confidence": 0.72,
    "reason": "two headshots",
    "caption": "108m headshot",
    "tags": ["sniper", "headshot"],
}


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
    monkeypatch.setattr(worker, "engine", engine)
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    return engine


def _add_clip(engine, *, ready=True, rendition="/x.mp4", **kw) -> int:
    with Session(engine) as s:
        clip = Clip(
            owner_user_id=1, original_filename="c.mp4", original_path="/c.mp4",
            status=ClipStatus.READY if ready else ClipStatus.QUEUED,
            web_rendition_path=rendition, **kw,
        )
        s.add(clip)
        s.commit()
        return not_none(clip.id)


# --- validate_verdict: the type contract that guards ai_tags (C2) -------------

def test_validate_coerces_and_clamps():
    v = detect.validate_verdict({"auto_post": True, "confidence": 1.5, "tags": ["a", "b"]})
    assert v["auto_post"] is True
    assert v["confidence"] == 1.0  # clamped
    assert v["tags"] == ["a", "b"]
    assert v["caption"] == "" and v["title"] == ""  # missing -> safe default
    assert "category" not in v


def test_game_prompt_path_slugifies():
    bf6 = detect._game_prompt_path("Battlefield 6")
    assert bf6 is not None and bf6.name == "battlefield-6.md"
    assert detect._game_prompt_path("PEAK") is None  # no per-game file yet
    assert detect._game_prompt_path(None) is None


def test_load_prompt_prefers_game_file():
    # No KF override → BF6 picks battlefield-6.md; unknown game → detect.md.
    text, _, source, fallback = detect.load_prompt(DGX_OFF, "Battlefield 6")
    assert fallback is False
    assert source.endswith("battlefield-6.md")
    assert "Only in Battlefield" in text
    _, _, generic, _ = detect.load_prompt(DGX_OFF, "PEAK")
    assert generic.endswith("detect.md")


def test_validate_nonlist_tags_becomes_empty_list():
    # A hallucinated string/dict for tags must never reach ai_tags as a non-list
    # (the frontend .map()s it). Also a non-bool auto_post is not truthy-coerced.
    assert detect.validate_verdict({"tags": "sniper"})["tags"] == []
    assert detect.validate_verdict({"tags": {"a": 1}})["tags"] == []
    assert detect.validate_verdict({"auto_post": "yes"})["auto_post"] is False
    assert detect.validate_verdict({"confidence": "high"})["confidence"] == 0.0


def test_validate_stringifies_mixed_tags():
    assert detect.validate_verdict({"tags": ["a", 3, 1.5, None, {}]})["tags"] == ["a", "3", "1.5"]


def test_validate_best_frame_ts_missing_and_invalid_become_none():
    # None sentinel (not 0.0) so R1b can tell "no timestamp" from "peak at second 0".
    assert detect.validate_verdict({})["best_frame_ts"] is None
    assert detect.validate_verdict({"best_frame_ts": "soon"})["best_frame_ts"] is None
    assert detect.validate_verdict({"best_frame_ts": -3})["best_frame_ts"] is None
    assert detect.validate_verdict({"best_frame_ts": float("nan")})["best_frame_ts"] is None
    assert detect.validate_verdict({"best_frame_ts": float("inf")})["best_frame_ts"] is None
    assert detect.validate_verdict({"best_frame_ts": "12.5"})["best_frame_ts"] == 12.5
    assert detect.validate_verdict({"best_frame_ts": 0})["best_frame_ts"] == 0.0  # real zero survives


def test_validate_segments_normalizes_and_drops_malformed():
    raw = {"segments": [
        {"start": 5, "end": 8, "text": "kill"},          # ok, out of order (later)
        {"start": 0, "end": 2, "text": "spawn"},         # ok, earlier -> sorts first
        {"start": "x", "end": 3, "text": "bad start"},   # unparseable -> dropped
        {"start": 9, "end": 4, "text": "end<start"},     # dropped
        "not a dict",                                     # dropped
        {"start": -1, "end": 1},                          # negative clamped to 0, no text -> ""
    ]}
    segs = detect.validate_verdict(raw)["segments"]
    # Sort by start is stable, so the two start=0 entries keep input order
    # (spawn at input idx 1 before the clamped -1 at idx 5).
    assert [(s["start"], s["end"], s["text"]) for s in segs] == [
        (0.0, 2.0, "spawn"), (0.0, 1.0, ""), (5.0, 8.0, "kill"),
    ]
    assert detect.validate_verdict({"segments": "nope"})["segments"] == []
    assert detect.validate_verdict({})["segments"] == []


def test_build_messages_labels_each_frame_with_its_time(tmp_path):
    f1 = tmp_path / "a.jpg"; f1.write_bytes(b"\xff\xd8\xff")
    f2 = tmp_path / "b.jpg"; f2.write_bytes(b"\xff\xd8\xff")
    msgs = detect.build_messages("SYS", "CTX", [(f1, 2.0), (f2, 15.5), (f2, 75.4)])
    content = msgs[1]["content"]
    labels = [c["text"] for c in content if c["type"] == "text"]
    # m:ss rides beside the seconds so an owner's "0:15" matches a label directly.
    assert labels[1:] == [
        "Frame at ~2.0s (0:02):", "Frame at ~15.5s (0:15):", "Frame at ~75.4s (1:15):",
    ]
    # one label + one image per frame, plus the leading context block
    assert sum(1 for c in content if c["type"] == "image_url") == 3


def test_sample_frames_keeps_frames_in_order_past_100(monkeypatch, tmp_path):
    # ffmpeg numbers outputs from 1 through the image2 pattern; with a 2-digit
    # pattern f_100.jpg sorts between f_10 and f_11 and mislabels later frames.
    import subprocess

    rendition = tmp_path / "r.mp4"; rendition.write_bytes(b"x")
    monkeypatch.setattr(detect, "probe_duration", lambda _p: 60.0)

    def fake_run(cmd, **_kw):
        pattern = cmd[-1]
        for i in range(1, 121):
            Path(pattern % i).write_bytes(b"\xff\xd8\xff")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(detect.subprocess, "run", fake_run)
    dest = tmp_path / "frames"; dest.mkdir()

    frames = detect.sample_frames(rendition, 120, dest)

    assert len(frames) == 120
    stamps = [ts for _p, ts in frames]
    assert stamps == sorted(stamps)
    numbers = [int(p.stem.split("_")[1]) for p, _ts in frames]
    assert numbers == list(range(1, 121))


# --- call_vlm: parse, cooldown, transport failure -----------------------------

class _FakeResp:
    def __init__(self, payload, headers=None):
        self._b = json.dumps(payload).encode()
        self.headers = headers or {}  # http.client.HTTPResponse always has one
    def read(self):
        return self._b
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


def _chat(content: str) -> dict:
    return {"choices": [{"message": {"content": content}}]}


def test_call_vlm_parses_json_object(monkeypatch):
    from squadcam_backend.dgx_http import user_agent

    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    reqs: list = []

    def _open(req, timeout):
        reqs.append(req)
        return _FakeResp(_chat(json.dumps(_GOOD_RAW)))

    monkeypatch.setattr(detect.urllib.request, "urlopen", _open)
    assert detect.call_vlm([], DGX_ON) == _GOOD_RAW
    assert [(r.get_method(), r.get_header("User-agent")) for r in reqs] == [
        ("GET", user_agent("models-probe")),
        ("POST", user_agent("detect")),
    ]
    reqs.clear()
    assert detect.call_vlm([], DGX_ON, component="reanalyze") == _GOOD_RAW
    assert reqs[-1].get_header("User-agent") == user_agent("reanalyze")
    # A pinned model gets no session key, even when keyed, but its chat POST is still
    # marked unattended: it goes to router-next too, which refuses an unmarked one.
    reqs.clear()
    assert detect.call_vlm([], DGX_ON, session_key="squadcam:clip:7") == _GOOD_RAW
    assert all(r.get_header("X-session-affinity") is None for r in reqs)
    assert [(r.get_method(), r.get_header("X-attended")) for r in reqs] == [
        ("GET", None), ("POST", "false")]
    # Through the router only the chat POST carries the key; a root job has no parent.
    router = DGX_ON.model_copy(update={"dgx_model": "auto-vision"})
    reqs.clear()
    assert detect.call_vlm([], router, session_key="squadcam:clip:7") == _GOOD_RAW
    probe, post = reqs
    assert probe.get_header("X-session-affinity") is None
    assert post.get_header("X-session-affinity") == "squadcam:clip:7"
    # Unattended by the header, so the class doesn't hang on a router User-Agent rule.
    assert (probe.get_header("X-attended"), post.get_header("X-attended")) == (None, "false")
    assert post.get_header("X-parent-session-id") is None
    assert post.get_header("User-agent") == user_agent("detect")
    reqs.clear()
    assert detect.call_vlm([], router) == _GOOD_RAW  # an unkeyed caller sends none
    assert reqs[-1].get_header("X-session-affinity") is None
    assert reqs[-1].get_header("X-attended") == "false"


def _chat_full(content: str, finish_reason: str) -> dict:
    return {"choices": [{"message": {"content": content}, "finish_reason": finish_reason}]}


def test_call_vlm_diag_records_truncation(monkeypatch):
    # A response cut off at max_tokens (finish_reason=length) with unterminated JSON
    # must be classified truncated_json, distinct from a genuinely malformed body —
    # this is what makes the truncation rate measurable (Q2 pressure test).
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    truncated = '{"title": "Won the Fight", "reason": "the jet noses into the sea and'
    monkeypatch.setattr(
        detect.urllib.request, "urlopen",
        lambda req, timeout: _FakeResp(_chat_full(truncated, "length")),
    )
    diag: dict = {}
    assert detect.call_vlm([], DGX_ON, diag=diag) is None
    assert diag["error"] == "truncated_json"
    assert diag["finish_reason"] == "length"
    assert diag["content_chars"] == len(truncated)


def test_call_vlm_diag_records_finish_reason_on_success(monkeypatch):
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    monkeypatch.setattr(
        detect.urllib.request, "urlopen",
        lambda req, timeout: _FakeResp(_chat_full(json.dumps(_GOOD_RAW), "stop")),
    )
    diag: dict = {}
    assert detect.call_vlm([], DGX_ON, diag=diag) == _GOOD_RAW
    assert diag["finish_reason"] == "stop"
    assert diag["content_chars"] > 0
    assert "error" not in diag


def test_call_vlm_diag_records_unreachable(monkeypatch):
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    def _boom(req, timeout):
        raise OSError("connection refused")
    monkeypatch.setattr(detect.urllib.request, "urlopen", _boom)
    diag: dict = {}
    assert detect.call_vlm([], DGX_ON, diag=diag) is None
    assert diag["error"] == "dgx_unreachable"


def test_call_vlm_strips_code_fence(monkeypatch):
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    fenced = "```json\n" + json.dumps(_GOOD_RAW) + "\n```"
    monkeypatch.setattr(
        detect.urllib.request, "urlopen", lambda req, timeout: _FakeResp(_chat(fenced))
    )
    assert detect.call_vlm([], DGX_ON) == _GOOD_RAW


def test_call_vlm_cooldown_fast_fails(monkeypatch):
    import time as _t
    monkeypatch.setattr(detect, "_cooldown_until", _t.monotonic() + 999)
    called = {"n": 0}
    def _boom(req, timeout):
        called["n"] += 1
        raise AssertionError("should not call during cooldown")
    monkeypatch.setattr(detect.urllib.request, "urlopen", _boom)
    assert detect.call_vlm([], DGX_ON) is None
    assert called["n"] == 0


def test_call_vlm_transport_error_arms_cooldown(monkeypatch):
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    def _raise(req, timeout):
        raise detect.urllib.error.URLError("connection refused")
    monkeypatch.setattr(detect.urllib.request, "urlopen", _raise)
    assert detect.call_vlm([], DGX_ON) is None
    import time as _t
    assert detect._cooldown_until > _t.monotonic()  # cooldown armed


def test_call_vlm_rejects_non_http_url(monkeypatch):
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    assert detect.call_vlm([], Settings(detect_enabled=True, dgx_base_url="file:///etc")) is None


# --- call_vlm: probe-retry gate (real tenacity, backoff suppressed) -----------

def _no_backoff(monkeypatch):
    # Replace wait_exponential with wait_none so the real Retrying loop doesn't sleep.
    monkeypatch.setattr(detect, "wait_exponential", lambda **k: wait_none())


def test_call_vlm_probe_retries_then_posts(monkeypatch):
    _no_backoff(monkeypatch)
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    calls = {"probe": 0}
    def _probe(base, timeout):
        calls["probe"] += 1
        if calls["probe"] < 2:
            raise detect.urllib.error.URLError("connection refused")  # transient blip
    monkeypatch.setattr(detect, "_probe_dgx", _probe)
    monkeypatch.setattr(
        detect.urllib.request, "urlopen", lambda req, timeout: _FakeResp(_chat(json.dumps(_GOOD_RAW)))
    )
    s = Settings(detect_enabled=True, dgx_base_url="http://dgx.test", dgx_retry_attempts=3)
    assert detect.call_vlm([], s) == _GOOD_RAW
    assert calls["probe"] == 2  # retried once, then the DGX answered -> one POST


def test_call_vlm_probe_exhaustion_degrades_not_retryerror(monkeypatch):
    # C2: after all probes fail, call_vlm must return None (degrade) with
    # dgx_unreachable + cooldown — NOT let tenacity.RetryError escape.
    _no_backoff(monkeypatch)
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    def _probe(base, timeout):
        raise detect.urllib.error.URLError("refused")
    monkeypatch.setattr(detect, "_probe_dgx", _probe)
    monkeypatch.setattr(
        detect.urllib.request, "urlopen",
        lambda *a, **k: pytest.fail("POST must not run when the probe never passes"),
    )
    diag: dict = {}
    s = Settings(detect_enabled=True, dgx_base_url="http://dgx.test", dgx_retry_attempts=3)
    assert detect.call_vlm([], s, diag=diag) is None  # not a raised RetryError
    assert diag["error"] == "dgx_unreachable"
    import time as _t
    assert detect._cooldown_until > _t.monotonic()  # cooldown armed for the fallback


def test_call_vlm_connect_timeout_wrapped_in_urlerror_is_probe_bounded(monkeypatch):
    # C1: a connect-timeout arrives as URLError(reason=TimeoutError). The probe path
    # bounds it with dgx_probe_timeout_s (NOT the 600s POST timeout), so a regression
    # that probed at dgx_timeout_s would be caught by the timeout-arg assertion.
    _no_backoff(monkeypatch)
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    seen: dict = {}
    def _probe(base, timeout):
        seen["timeout"] = timeout
        raise detect.urllib.error.URLError(TimeoutError("timed out"))
    monkeypatch.setattr(detect, "_probe_dgx", _probe)
    monkeypatch.setattr(detect.urllib.request, "urlopen", lambda *a, **k: pytest.fail("no POST"))
    diag: dict = {}
    s = Settings(detect_enabled=True, dgx_base_url="http://dgx.test", dgx_retry_attempts=2,
                 dgx_probe_timeout_s=5.0, dgx_timeout_s=600.0)
    assert detect.call_vlm([], s, diag=diag) is None
    assert diag["error"] == "dgx_unreachable"
    assert seen["timeout"] == 5.0  # probed at the cheap timeout, not the cold-swap budget


def test_call_vlm_probe_failure_under_caller_bound_does_not_arm_cooldown(monkeypatch):
    # A HUD icon call's short caller bound (after a slow OCR pass) times out a healthy
    # probe; that must not arm the process-wide cooldown, or the clip's own detection
    # right after degrades to dgx_cooldown -> Gemini egress.
    _no_backoff(monkeypatch)
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    probe_ok = {"v": False}
    def _probe(base, timeout):
        if not probe_ok["v"]:
            raise TimeoutError("timed out")
    monkeypatch.setattr(detect, "_probe_dgx", _probe)
    monkeypatch.setattr(
        detect.urllib.request, "urlopen", lambda req, timeout: _FakeResp(_chat(json.dumps(_GOOD_RAW)))
    )
    diag: dict = {}
    assert detect.call_vlm([], DGX_ON, diag=diag, retry=False, timeout_s=0.2) is None
    assert diag["error"] == "dgx_timeout"
    import time as _t
    assert detect._cooldown_until <= _t.monotonic()  # cooldown NOT armed
    probe_ok["v"] = True
    plain: dict = {}
    assert detect.call_vlm([], DGX_ON, diag=plain) == _GOOD_RAW
    assert plain.get("error") != "dgx_cooldown"


def test_call_vlm_probe_httperror_is_reachable(monkeypatch):
    # A DGX that ANSWERS the probe with 404/401 (misconfig / auth proxy) is reachable,
    # NOT unreachable — _probe_dgx swallows HTTPError and the POST classifies it as
    # dgx_http_error, so no cooldown and no Gemini egress.
    _no_backoff(monkeypatch)
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    def _http404(req, timeout):
        raise detect.urllib.error.HTTPError(req.full_url, 404, "not found", Message(), None)
    monkeypatch.setattr(detect.urllib.request, "urlopen", _http404)
    diag: dict = {}
    assert detect.call_vlm([], DGX_ON, diag=diag) is None
    assert diag["error"] == "dgx_http_error"  # not dgx_unreachable
    import time as _t
    assert detect._cooldown_until <= _t.monotonic()  # no cooldown -> no fallback


def test_call_vlm_post_failure_after_probe_arms_cooldown(monkeypatch):
    _no_backoff(monkeypatch)
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    monkeypatch.setattr(detect, "_probe_dgx", lambda base, timeout: None)  # probe passes
    def _post_fail(req, timeout):
        raise detect.urllib.error.URLError("connection reset")
    monkeypatch.setattr(detect.urllib.request, "urlopen", _post_fail)
    diag: dict = {}
    assert detect.call_vlm([], DGX_ON, diag=diag) is None
    assert diag["error"] == "dgx_unreachable"
    import time as _t
    assert detect._cooldown_until > _t.monotonic()  # POST flicker after a passing probe arms cooldown


def test_call_vlm_post_httperror_is_not_unreachable(monkeypatch):
    # HTTPError (DGX up, error status) must NOT arm cooldown or trigger fallback.
    _no_backoff(monkeypatch)
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    monkeypatch.setattr(detect, "_probe_dgx", lambda base, timeout: None)  # probe passes
    def _http_err(req, timeout):
        raise detect.urllib.error.HTTPError("http://dgx.test", 500, "err", Message(), None)
    monkeypatch.setattr(detect.urllib.request, "urlopen", _http_err)
    diag: dict = {}
    assert detect.call_vlm([], DGX_ON, diag=diag) is None
    assert diag["error"] == "dgx_http_error"
    import time as _t
    assert detect._cooldown_until <= _t.monotonic()  # cooldown NOT armed


# --- _select_model + resident-vision preference (avoid the model server cold-loads) --

def test_bare_settings_never_carries_live_slack_creds():
    # Guard for the 2026-09-08 test-spam incident: conftest.py must keep a
    # credential-free Settings() from being slack_configured, so no test path can
    # post to the real #kill-feed via a token inherited from the dev .env.
    s = Settings()
    assert s.slack_configured is False
    assert not s.slack_bot_token and not s.slack_app_token and not s.slack_channel
    # owner id too: root .env carries a live one, but a bare Settings() must not
    # inherit it (else a swap-notice DMs the real owner instead of the channel).
    assert not s.slack_owner_user_id


def test_bare_settings_never_carries_live_detection_creds():
    # Guard for env-unification (2026-09-08): config.py now reads the repo-root
    # .env, which carries live SQUADCAM_DGX_BASE_URL/SQUADCAM_GEMINI_API_KEY/SQUADCAM_ASR_BASE_URL.
    # conftest.py must keep a credential-free Settings() from being
    # dgx/gemini/asr_configured, so no non-live test path hits the real DGX or
    # egresses a clip to Gemini via a value inherited from the .env.
    s = Settings()
    assert s.dgx_configured is False
    assert s.gemini_configured is False
    assert s.asr_configured is False
    assert not s.dgx_base_url and not s.gemini_api_key and not s.asr_base_url
    assert not s.gemini_api_key_paid  # a paid key must never be read from the .env either
    # cover-art fetch (covers.py) gates on this key's truthiness — blanked too.
    assert not s.steamgriddb_key


def _model_entry(mid: str, *, loaded: bool, vision: bool) -> dict:
    """A /v1/models `data` entry, shaped like the model server's real response."""
    return {
        "id": mid,
        "status": {"value": "loaded" if loaded else "unloaded"},
        "architecture": {"input_modalities": ["text", "image"] if vision else ["text"]},
    }


# Pin the fields the assertions below depend on, so a SQUADCAM_* var exported in the
# shell (conftest disables the .env file but doesn't blank the DGX knobs) can't
# flip these literal expectations.
_SEL = Settings(
    detect_enabled=True, dgx_base_url="http://dgx.test",
    dgx_model="qwen3.8-27b-vl", dgx_prefer_loaded_vision=True,
    dgx_vision_models="qwen3.8-27b-vl,qwen38-flash-next-nvfp4-mtp",
)
_FLASH = "qwen38-flash-next-nvfp4-mtp"


def test_select_model_prefers_resident_allowlisted_vision():
    models = [_model_entry(_FLASH, loaded=True, vision=True),
              _model_entry("qwen3.8-27b", loaded=False, vision=False)]
    assert detect._select_model(models, _SEL) == (_FLASH, "resident_vision")


def test_select_model_resident_vision_off_allowlist_falls_back():
    s = Settings(detect_enabled=True, dgx_base_url="http://dgx.test",
                 dgx_model="qwen3.8-27b-vl",  # pinned: the default is the auto-vision alias
                 dgx_vision_models="qwen3.8-27b-vl")  # flash-next NOT trusted
    models = [_model_entry(_FLASH, loaded=True, vision=True)]
    assert detect._select_model(models, s) == ("qwen3.8-27b-vl", "resident_not_allowlisted")


def test_select_model_resident_non_vision_falls_back():
    models = [_model_entry("gemma-4-31b", loaded=True, vision=False)]
    assert detect._select_model(models, _SEL) == ("qwen3.8-27b-vl", "resident_not_vision")


def test_select_model_nothing_loaded_falls_back():
    models = [_model_entry(_FLASH, loaded=False, vision=True)]
    assert detect._select_model(models, _SEL) == ("qwen3.8-27b-vl", "none_loaded")


def test_select_model_prefer_disabled_falls_back():
    s = Settings(detect_enabled=True, dgx_base_url="http://dgx.test",
                 dgx_model="qwen3.8-27b-vl",  # pinned: the default is the auto-vision alias
                 dgx_prefer_loaded_vision=False)
    models = [_model_entry(_FLASH, loaded=True, vision=True)]
    assert detect._select_model(models, s) == ("qwen3.8-27b-vl", "prefer_disabled")


def test_select_model_no_list_falls_back():
    assert detect._select_model(None, _SEL) == ("qwen3.8-27b-vl", "no_model_list")


def test_select_model_tolerates_malformed_entries():
    # A box/proxy could reshape entries (bare-string status, non-list modalities,
    # non-str id). _select_model runs OUTSIDE call_vlm's try, so it must NOT raise.
    models = [
        {"id": "m1", "status": "loaded", "architecture": {"input_modalities": ["image"]}},
        {"id": 42, "status": {"value": "loaded"}, "architecture": {"input_modalities": ["image"]}},
        {"status": {"value": "loaded"}},  # no id
        "not-a-dict",
        _model_entry(_FLASH, loaded=True, vision=True),  # the one real, usable entry
    ]
    assert detect._select_model(models, _SEL) == (_FLASH, "resident_vision")  # ty: ignore[invalid-argument-type]
    assert detect._loaded_ids(models) == {_FLASH}  # ty: ignore[invalid-argument-type]  # malformed entries skipped, no raise


def test_select_model_prefers_dgx_model_when_it_is_resident():
    # Two allowlisted vision models loaded; dgx_model (the tuned one) wins over list order.
    models = [_model_entry(_FLASH, loaded=True, vision=True),
              _model_entry("qwen3.8-27b-vl", loaded=True, vision=True)]
    assert detect._select_model(models, _SEL) == ("qwen3.8-27b-vl", "resident_vision")


def _urlopen_router(models_payload: dict, posted: dict | None = None):
    """Serve the /v1/models GET probe and the /v1/chat/completions POST distinctly;
    capture the POSTed model into `posted` when given."""
    def _open(req, timeout):
        if req.get_full_url().endswith("/v1/models"):
            return _FakeResp(models_payload)
        if posted is not None:
            posted["model"] = json.loads(req.data)["model"]
        return _FakeResp(_chat(json.dumps(_GOOD_RAW)))
    return _open


def test_call_vlm_uses_resident_vision_without_swap_alert(monkeypatch):
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    posted: dict = {}
    models = {"data": [_model_entry(_FLASH, loaded=True, vision=True)]}
    monkeypatch.setattr(detect.urllib.request, "urlopen", _urlopen_router(models, posted))
    alerted: list = []
    monkeypatch.setattr("squadcam_backend.export_slack.notify_dgx_swap",
                        lambda settings, **kw: alerted.append(kw))
    diag: dict = {}
    assert detect.call_vlm([], DGX_ON, diag=diag) == _GOOD_RAW
    assert posted["model"] == _FLASH  # POSTed the resident model, not SQUADCAM_DGX_MODEL
    assert diag["model"] == _FLASH and diag["model_resident"] is True
    assert alerted == []  # no swap -> no alert


def test_call_vlm_alerts_and_falls_back_on_swap(monkeypatch):
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    monkeypatch.setattr(detect, "_swap_alert_until", 0.0)
    posted: dict = {}
    models = {"data": [_model_entry("gemma-4-31b", loaded=True, vision=False)]}
    monkeypatch.setattr(detect.urllib.request, "urlopen", _urlopen_router(models, posted))
    alerted: list = []
    monkeypatch.setattr("squadcam_backend.export_slack.notify_dgx_swap",
                        lambda settings, **kw: alerted.append(kw))
    diag: dict = {}
    assert detect.call_vlm([], DGX_ON, diag=diag) == _GOOD_RAW
    assert posted["model"] == "qwen3.8-27b-vl"  # swapped to the fallback
    assert diag["model_resident"] is False
    assert len(alerted) == 1
    assert alerted[0]["chosen"] == "qwen3.8-27b-vl"
    assert alerted[0]["reason"] == "resident_not_vision"


def test_call_vlm_swap_alert_throttled_within_cooldown(monkeypatch):
    # A swap keeps /v1/models unreadable for minutes; every clip in that window must
    # NOT re-alert (the channel-spam incident). Two swaps back-to-back -> one alert.
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    monkeypatch.setattr(detect, "_swap_alert_until", 0.0)
    models = {"data": [_model_entry("gemma-4-31b", loaded=True, vision=False)]}
    monkeypatch.setattr(detect.urllib.request, "urlopen", _urlopen_router(models))
    alerted: list = []
    monkeypatch.setattr("squadcam_backend.export_slack.notify_dgx_swap",
                        lambda settings, **kw: alerted.append(kw))
    assert detect.call_vlm([], DGX_ON) == _GOOD_RAW
    assert detect.call_vlm([], DGX_ON) == _GOOD_RAW  # second clip, same swap window
    assert len(alerted) == 1  # throttled: only the first alerted


def test_call_vlm_no_model_list_does_not_alert(monkeypatch):
    # An unreadable /v1/models (200 without a usable list, or a swallowed HTTPError)
    # is `no_model_list` — it doesn't CONFIRM a swap (usually the swap already in
    # flight), so it must fall back silently, never Slack.
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    monkeypatch.setattr(detect, "_swap_alert_until", 0.0)
    monkeypatch.setattr(detect.urllib.request, "urlopen",
                        _urlopen_router({"nope": []}))  # no "data" key -> probe returns None
    alerted: list = []
    monkeypatch.setattr("squadcam_backend.export_slack.notify_dgx_swap",
                        lambda settings, **kw: alerted.append(kw))
    diag: dict = {}
    assert detect.call_vlm([], DGX_ON, diag=diag) == _GOOD_RAW
    # residency UNKNOWN (couldn't read the list) -> None, not a false False.
    assert diag["model"] == "qwen3.8-27b-vl" and diag["model_resident"] is None
    assert alerted == []  # no_model_list is suppressed


def test_call_vlm_swap_alert_retries_after_a_failed_send(monkeypatch):
    # The throttle arms only AFTER a successful send, so a transient Slack failure
    # doesn't eat the one alert for this swap — the next clip re-attempts.
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    monkeypatch.setattr(detect, "_swap_alert_until", 0.0)
    models = {"data": [_model_entry("gemma-4-31b", loaded=True, vision=False)]}
    monkeypatch.setattr(detect.urllib.request, "urlopen", _urlopen_router(models))
    calls: list = []
    def _flaky(settings, **kw):
        calls.append(kw)
        if len(calls) == 1:
            raise RuntimeError("slack down")  # first send fails
    monkeypatch.setattr("squadcam_backend.export_slack.notify_dgx_swap", _flaky)
    assert detect.call_vlm([], DGX_ON) == _GOOD_RAW  # send raised -> throttle NOT armed
    assert detect.call_vlm([], DGX_ON) == _GOOD_RAW  # retried, succeeds -> arms
    assert len(calls) == 2


def test_call_vlm_swap_alert_failure_never_breaks_detection(monkeypatch):
    # The degrade contract: a Slack error on the swap alert must not stop the POST.
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    monkeypatch.setattr(detect, "_swap_alert_until", 0.0)
    models = {"data": [_model_entry("gemma-4-31b", loaded=True, vision=False)]}
    monkeypatch.setattr(detect.urllib.request, "urlopen", _urlopen_router(models))
    def _boom(settings, **kw):
        raise RuntimeError("slack down")
    monkeypatch.setattr("squadcam_backend.export_slack.notify_dgx_swap", _boom)
    assert detect.call_vlm([], DGX_ON) == _GOOD_RAW


def test_call_vlm_non_json_probe_body_degrades_not_raises(monkeypatch):
    # A 200 /v1/models with a non-JSON body (proxy HTML) must not raise out of
    # call_vlm — _probe_dgx returns None, selection falls back, POST proceeds.
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    monkeypatch.setattr(detect, "_swap_alert_until", 0.0)
    class _HtmlResp(_FakeResp):
        def __init__(self):
            self._b = b"<html>502 Bad Gateway</html>"
    def _open(req, timeout):
        if req.get_full_url().endswith("/v1/models"):
            return _HtmlResp()
        return _FakeResp(_chat(json.dumps(_GOOD_RAW)))
    monkeypatch.setattr(detect.urllib.request, "urlopen", _open)
    monkeypatch.setattr("squadcam_backend.export_slack.notify_dgx_swap",
                        lambda settings, **kw: None)
    assert detect.call_vlm([], DGX_ON) == _GOOD_RAW  # degraded, never raised


# --- router alias (auto-vision): piggyback the resident vision model, never swap --

# The DGX piggyback router on :8444 — auto-vision is resolved server-side.
DGX_ROUTER = Settings(
    detect_enabled=True, dgx_base_url="http://dgx.test:8444",
    dgx_retry_attempts=1, dgx_model="auto-vision",
)


def _router_models(*, vision_loaded: bool) -> dict:
    """The router's /v1/models: the model server's entries plus status-less auto-* aliases."""
    return {"data": [
        _model_entry("qwen3.8-27b", loaded=not vision_loaded, vision=False),
        _model_entry("qwen3.8-27b-vl", loaded=vision_loaded, vision=True),
        {"id": "auto-vision", "status": None, "architecture": None, "owned_by": "llm-router"},
    ]}


def test_default_dgx_model_is_the_router_alias():
    # Guards the wiring itself: the live .env sets no SQUADCAM_DGX_MODEL, so the config
    # default IS what prod POSTs. (SQUADCAM_DGX_MODEL exported in the shell would flip
    # this — conftest disables the .env file but doesn't blank the DGX knobs.)
    s = Settings(detect_enabled=True, dgx_base_url="http://dgx.test:8444")
    assert detect._select_model(None, s) == ("auto-vision", "router_alias")


def test_select_model_router_alias_short_circuits():
    # Even with an allowlisted vision model resident, the alias is what gets POSTed —
    # a specific id would bypass the router.
    s = Settings(detect_enabled=True, dgx_base_url="http://dgx.test:8444",
                 dgx_model="auto-vision", dgx_prefer_loaded_vision=True)
    models = _router_models(vision_loaded=True)["data"]
    assert detect._select_model(models, s) == ("auto-vision", "router_alias")


def test_call_vlm_router_alias_posts_alias_records_served_model_no_alert(monkeypatch):
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    monkeypatch.setattr(detect, "_swap_alert_until", 0.0)
    posted: dict = {}
    def _open(req, timeout):
        if req.get_full_url().endswith("/v1/models"):
            return _FakeResp(_router_models(vision_loaded=True))
        posted["model"] = json.loads(req.data)["model"]
        return _FakeResp(_chat(json.dumps(_GOOD_RAW)), headers={"X-Router-Model": "qwen3.8-27b-vl"})
    monkeypatch.setattr(detect.urllib.request, "urlopen", _open)
    alerted: list = []
    monkeypatch.setattr("squadcam_backend.export_slack.notify_dgx_swap",
                        lambda settings, **kw: alerted.append(kw))
    diag: dict = {}
    assert detect.call_vlm([], DGX_ROUTER, diag=diag) == _GOOD_RAW
    assert posted["model"] == "auto-vision"
    assert diag["model"] == "qwen3.8-27b-vl" and diag["model_resident"] is True
    assert alerted == []  # the alias isn't in the resident list, but it's never a swap


def test_call_vlm_router_503_is_no_vision_retriable_without_cooldown(monkeypatch):
    # No vision model resident: the router 503s instead of loading one. That's
    # "vision unavailable right now" — Gemini-fallback/retry class, no cooldown,
    # no swap alert.
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    monkeypatch.setattr(detect, "_swap_alert_until", 0.0)
    def _open(req, timeout):
        if req.get_full_url().endswith("/v1/models"):
            return _FakeResp(_router_models(vision_loaded=False))
        raise _router_http_error(req.full_url, 503, "no_capacity")
    monkeypatch.setattr(detect.urllib.request, "urlopen", _open)
    alerted: list = []
    monkeypatch.setattr("squadcam_backend.export_slack.notify_dgx_swap",
                        lambda settings, **kw: alerted.append(kw))
    diag: dict = {}
    assert detect.call_vlm([], DGX_ROUTER, diag=diag) is None
    assert diag["error"] == "dgx_no_vision"
    assert diag["model_resident"] is False  # the 503 IS the residency answer
    assert alerted == []
    import time as _t
    assert detect._cooldown_until <= _t.monotonic()  # cooldown NOT armed


def _router_http_error(url: str, status: int, code: str, retry_after: str | None = None):
    import io
    headers = Message()
    if retry_after:
        headers["Retry-After"] = retry_after
    body = json.dumps({"error": {"message": f"{code} msg", "type": "router_error", "code": code}})
    return detect.urllib.error.HTTPError(url, status, code, headers, io.BytesIO(body.encode()))


@pytest.mark.parametrize(("status", "code", "retry_after", "kind"), [
    (503, "no_capacity", None, "dgx_no_vision"),
    (503, "not_ready", None, "dgx_no_vision"),
    (429, "wait_expired", "60", "dgx_busy"),
    (429, "preempted", "60", "dgx_busy"),
    (502, "failed", None, "dgx_backend_failed"),
    (502, "launch_failed", None, "dgx_backend_failed"),
])
def test_call_vlm_router_capacity_refusals_are_retriable_without_cooldown(
        monkeypatch, status, code, retry_after, kind):
    # router-next answered but has no vision capacity for us: the retry-then-Gemini
    # class (_DGX_UNAVAILABLE, _DGX_WAIT_FIRST), with the router's code and
    # Retry-After kept in error_detail, and no cooldown (the router is up).
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    def _open(req, timeout):
        if req.get_full_url().endswith("/v1/models"):
            return _FakeResp(_router_models(vision_loaded=False))
        raise _router_http_error(req.full_url, status, code, retry_after)
    monkeypatch.setattr(detect.urllib.request, "urlopen", _open)
    diag: dict = {}
    assert detect.call_vlm([], DGX_ROUTER, diag=diag) is None
    assert diag["error"] == kind and kind in detect._DGX_UNAVAILABLE and kind in detect._DGX_WAIT_FIRST
    assert diag["error_detail"]["code"] == code
    assert diag["error_detail"].get("retry_after") == retry_after
    import time as _t
    assert detect._cooldown_until <= _t.monotonic()


def test_call_vlm_router_upstream_error_is_retry_only(monkeypatch):
    # 502 upstream_error reached a backend and failed mid-answer, which can be one
    # heavy clip's read timeout: retried on the DGX, never a Gemini fallback.
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    def _open(req, timeout):
        if req.get_full_url().endswith("/v1/models"):
            return _FakeResp(_router_models(vision_loaded=True))
        raise _router_http_error(req.full_url, 502, "upstream_error")
    monkeypatch.setattr(detect.urllib.request, "urlopen", _open)
    diag: dict = {}
    assert detect.call_vlm([], DGX_ROUTER, diag=diag) is None
    assert diag["error"] == "dgx_upstream_error"
    assert "dgx_upstream_error" not in detect._DGX_UNAVAILABLE
    assert detect._retriable_degrade({"error": "dgx_upstream_error"}) is True


def test_detect_clip_upstream_error_retries_on_the_dgx_but_never_egresses(db, monkeypatch, tmp_path):
    cid = _setup_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_upstream_error"))
    monkeypatch.setattr(detect, "call_gemini_vlm", lambda *a, **k: pytest.fail("no egress"))
    detect.detect_clip(cid, settings=DGX_ON_GEMINI)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
        assert clip.detection_next_retry_at is not None  # +5 min DGX retry armed
    detect.detect_clip(cid, settings=DGX_ON_GEMINI)  # the retry fails the same way
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert not_none(clip.detection_json)["error"] == "dgx_upstream_error"


@pytest.mark.parametrize(("status", "code"), [
    (400, "unknown_model"), (400, "unsupported_capability"), (400, "request_too_large"),
    (413, "body_too_large"), (401, "no_identity"), (403, "out_of_scope"),
])
def test_call_vlm_router_client_errors_log_loudly_and_never_fall_back(
        monkeypatch, caplog, status, code):
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    def _open(req, timeout):
        if req.get_full_url().endswith("/v1/models"):
            return _FakeResp(_router_models(vision_loaded=True))
        raise _router_http_error(req.full_url, status, code)
    monkeypatch.setattr(detect.urllib.request, "urlopen", _open)
    diag: dict = {}
    with caplog.at_level(logging.WARNING, logger="squadcam.detect"):
        assert detect.call_vlm([], DGX_ROUTER, diag=diag) is None
    assert diag["error"] == "dgx_http_error" and diag["error_detail"]["code"] == code
    assert any(r.levelno == logging.ERROR and f"code={code}" in r.getMessage()
               for r in caplog.records)


def test_call_vlm_503_against_llama_swap_direct_stays_http_error(monkeypatch):
    # Only the router's 503 means "no vision resident"; a real model id against
    # the model server keeps the old classification (answered -> no fallback, no retry).
    _no_backoff(monkeypatch)
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    monkeypatch.setattr(detect, "_probe_dgx", lambda base, timeout: None)
    def _http_err(req, timeout):
        raise detect.urllib.error.HTTPError("http://dgx.test", 503, "err", Message(), None)
    monkeypatch.setattr(detect.urllib.request, "urlopen", _http_err)
    monkeypatch.setattr("squadcam_backend.export_slack.notify_dgx_swap",
                        lambda settings, **kw: None)
    diag: dict = {}
    assert detect.call_vlm([], DGX_ON, diag=diag) is None
    assert diag["error"] == "dgx_http_error"


# --- call_gemini_vlm: cloud fallback (mocked client, no real API) -------------

class _FakeGemFile:
    def __init__(self, state="ACTIVE", name="files/x"):
        self.state = type("S", (), {"name": state})()  # enum-like: has .name
        self.name = name
        self.uri = "https://generativelanguage.googleapis.com/v1/files/x"
        self.mime_type = "video/mp4"


class _FakeGemCand:
    def __init__(self, text=None, finish="STOP", blocked=False):
        if blocked:
            self.content = None
        else:
            part = type("P", (), {"text": text, "thought": False})()
            self.content = type("C", (), {"parts": [part]})()
        self.finish_reason = finish


class _FakeGemResp:
    def __init__(self, cand):
        self.candidates = [cand] if cand else []
        self.usage_metadata = type("U", (), {"prompt_token_count": 100, "candidates_token_count": 50})()


class _FakeGemClient:
    def __init__(self, resp=None, upload_state="ACTIVE"):
        self._resp = resp
        self._state = upload_state
        self.deleted: list = []
        self.files = self
        self.models = self
    def upload(self, file):
        return _FakeGemFile(state=self._state)
    def get(self, name):
        return _FakeGemFile(state="ACTIVE")
    def generate_content(self, model, contents, config):
        return self._resp
    def delete(self, name):
        self.deleted.append(name)


def test_call_gemini_vlm_parses_and_cleans_up(monkeypatch):
    client = _FakeGemClient(resp=_FakeGemResp(_FakeGemCand(text=json.dumps(_GOOD_RAW))))
    monkeypatch.setattr(detect, "_gemini_client", lambda s, k: client)
    diag: dict = {}
    out = detect.call_gemini_vlm(Path("/x.mp4"), "P", "C", Settings(gemini_api_key="k"), diag=diag)
    assert out == _GOOD_RAW
    assert diag["gemini_model"] == "gemini-3.8-flash"  # the chain's head answered
    assert diag["prompt_token_count"] == 100 and diag["candidates_token_count"] == 50
    assert client.deleted == ["files/x"]  # uploaded file deleted after the call


# --- Gemini model chain (clip-reanalyze 1.8 / D6) ------------------------------


def _overloaded():
    from google.genai import errors

    return errors.ServerError(503, {"error": {
        "code": 503, "status": "UNAVAILABLE",
        "message": "This model is currently experiencing high demand. Please try again later.",
    }})


class _ChainGemClient(_FakeGemClient):
    """generate_content answers per model: an exception is raised, else returned."""

    def __init__(self, outcomes: dict):
        super().__init__()
        self.outcomes = outcomes
        self.models_tried: list[str] = []

    def generate_content(self, model, contents, config):
        self.models_tried.append(model)
        out = self.outcomes[model]
        if isinstance(out, BaseException):
            raise out
        return out


_CHAIN = Settings(gemini_api_key="k", gemini_models=["gem-primary", "gem-secondary"])


def _good_resp():
    return _FakeGemResp(_FakeGemCand(text=json.dumps(_GOOD_RAW)))


def test_gemini_chain_primary_success_does_not_try_the_secondary(monkeypatch):
    client = _ChainGemClient({"gem-primary": _good_resp(), "gem-secondary": _good_resp()})
    monkeypatch.setattr(detect, "_gemini_client", lambda s, k: client)
    diag: dict = {}

    assert detect.call_gemini_vlm(Path("/x.mp4"), "P", "C", _CHAIN, diag=diag) == _GOOD_RAW

    assert client.models_tried == ["gem-primary"]
    assert diag["gemini_model"] == "gem-primary"


def test_gemini_chain_falls_through_on_a_high_demand_503(monkeypatch):
    client = _ChainGemClient({"gem-primary": _overloaded(), "gem-secondary": _good_resp()})
    monkeypatch.setattr(detect, "_gemini_client", lambda s, k: client)
    diag: dict = {}

    assert detect.call_gemini_vlm(Path("/x.mp4"), "P", "C", _CHAIN, diag=diag) == _GOOD_RAW

    assert client.models_tried == ["gem-primary", "gem-secondary"]
    assert diag["gemini_model"] == "gem-secondary"
    assert client.deleted == ["files/x"]  # one upload, reused, cleaned up once


def test_gemini_chain_all_overloaded_fails_with_the_error_kind(monkeypatch):
    client = _ChainGemClient({"gem-primary": _overloaded(), "gem-secondary": _overloaded()})
    monkeypatch.setattr(detect, "_gemini_client", lambda s, k: client)
    diag: dict = {}

    assert detect.call_gemini_vlm(Path("/x.mp4"), "P", "C", _CHAIN, diag=diag) is None

    assert client.models_tried == ["gem-primary", "gem-secondary"]
    assert diag["error"] == "gemini_error"
    assert "gemini_model" not in diag


def test_gemini_chain_other_errors_do_not_fall_through(monkeypatch):
    from google.genai import errors

    quota = errors.ClientError(429, {"error": {
        "code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota"}})
    server = errors.ServerError(500, {"error": {
        "code": 500, "status": "INTERNAL", "message": "boom"}})
    for exc in (quota, server, TimeoutError("read timed out")):
        client = _ChainGemClient({"gem-primary": exc, "gem-secondary": _good_resp()})
        monkeypatch.setattr(detect, "_gemini_client", lambda s, k, c=client: c)
        diag: dict = {}

        assert detect.call_gemini_vlm(Path("/x.mp4"), "P", "C", _CHAIN, diag=diag) is None

        assert client.models_tried == ["gem-primary"]
        assert diag["error"] == "gemini_error"


def test_gemini_chain_does_not_start_the_next_model_past_the_deadline(monkeypatch):
    client = _ChainGemClient({"gem-primary": _overloaded(), "gem-secondary": _good_resp()})
    monkeypatch.setattr(detect, "_gemini_client", lambda s, k: client)
    # monotonic: deadline base, pre-generate gate, then the chain's gate (past budget)
    clock = iter([0.0, 0.0, 10_000.0])
    monkeypatch.setattr(detect.time, "monotonic", lambda: next(clock, 10_000.0))
    diag: dict = {}

    assert detect.call_gemini_vlm(Path("/x.mp4"), "P", "C", _CHAIN, diag=diag) is None

    assert client.models_tried == ["gem-primary"]
    assert diag["error"] == "gemini_deadline"


# --- call_gemini_text: the intent parse's text-only fallback (clip-reanalyze 5.2)


class _TextGemClient(_ChainGemClient):
    """Records each generate's contents and config; no upload is expected."""

    def __init__(self, outcomes: dict):
        super().__init__(outcomes)
        self.configs: list = []
        self.contents: list = []

    def generate_content(self, model, contents, config):
        self.configs.append(config)
        self.contents.append(contents)
        return super().generate_content(model, contents, config)

    def upload(self, file):
        raise AssertionError("a text call must not upload anything")


def _text_resp(obj: dict):
    return _FakeGemResp(_FakeGemCand(text=json.dumps(obj)))


def test_call_gemini_text_passes_the_timeout_per_request(monkeypatch):
    answer = {"trim": None, "analysis_note": "x"}
    client = _TextGemClient({"gem-primary": _text_resp(answer)})
    monkeypatch.setattr(detect, "_gemini_client", lambda s, k: client)
    diag: dict = {}

    out = detect.call_gemini_text("SYS", "USER", _CHAIN, diag, timeout_s=60.0)

    assert out == answer
    assert client.contents == ["USER"]
    assert client.configs[0].system_instruction == "SYS"
    # Per request, because the cached client carries gemini_timeout_s (300s).
    assert client.configs[0].http_options.timeout == 60_000
    assert diag["gemini_model"] == "gem-primary"


def test_call_gemini_text_walks_the_model_chain_on_a_high_demand_503(monkeypatch):
    answer = {"trim": None, "analysis_note": "x"}
    client = _TextGemClient({"gem-primary": _overloaded(), "gem-secondary": _text_resp(answer)})
    monkeypatch.setattr(detect, "_gemini_client", lambda s, k: client)
    diag: dict = {}

    assert detect.call_gemini_text("S", "U", _CHAIN, diag, timeout_s=60.0) == answer
    assert client.models_tried == ["gem-primary", "gem-secondary"]
    assert diag["gemini_model"] == "gem-secondary"


def test_call_gemini_text_degrades_without_raising(monkeypatch):
    diag: dict = {}
    assert detect.call_gemini_text("S", "U", Settings(), diag, timeout_s=60.0) is None
    assert diag["error"] == "gemini_unconfigured"

    client = _TextGemClient({"gem-primary": _overloaded(), "gem-secondary": _overloaded()})
    monkeypatch.setattr(detect, "_gemini_client", lambda s, k: client)
    diag = {}
    assert detect.call_gemini_text("S", "U", _CHAIN, diag, timeout_s=60.0) is None
    assert diag["error"] == "gemini_error"


def test_detect_clip_records_the_gemini_model_that_answered(db, monkeypatch, tmp_path):
    cid = _setup_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_unreachable"))
    client = _ChainGemClient({"gem-primary": _overloaded(), "gem-secondary": _good_resp()})
    monkeypatch.setattr(detect, "_gemini_client", lambda s, k: client)
    settings = Settings(detect_enabled=True, dgx_base_url="http://dgx.test",
                        gemini_api_key="k", gemini_models=["gem-primary", "gem-secondary"])

    detect.detect_clip(cid, settings=settings)

    with Session(db) as s:
        clip = s.get(Clip, cid)
    assert clip is not None and clip.detection_json is not None
    dj = clip.detection_json
    assert dj["provider"] == "gemini"
    assert dj["gemini_model"] == "gem-secondary"
    assert dj["model"] == "gem-secondary"


# --- Paid-key tier: free key first, paid key on a free 429 or a 503 on every free model ----


def _quota(model: str = "gem-primary", *, per_model: bool = True):
    """A 429 in the real free-tier shape (a QuotaFailure naming a per-model daily
    quota, as seen 2026-09-26); `per_model=False` swaps in a project-wide quota id,
    a shape not yet observed, to pin the straight-to-paid branch."""
    from google.genai import errors

    quota_id = ("GenerateRequestsPerDayPerProjectPerModel-FreeTier" if per_model
                else "GenerateRequestsPerDayPerProject-FreeTier")
    return errors.ClientError(429, {"error": {
        "code": 429, "status": "RESOURCE_EXHAUSTED",
        "message": "You exceeded your current quota, please check your plan and billing details.",
        "details": [{
            "@type": "type.googleapis.com/google.rpc.QuotaFailure",
            "violations": [{
                "quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                "quotaId": quota_id,
                "quotaDimensions": {"location": "global", "model": model},
                "quotaValue": "20",
            }],
        }],
    }})


class _TierGemClient(_TextGemClient):
    """A per-key fake: counts uploads and allows them (the text fake forbids them)."""

    def __init__(self, outcomes: dict):
        super().__init__(outcomes)
        self.uploads = 0

    def upload(self, file):
        self.uploads += 1
        return _FakeGemFile(state=self._state)


_TIERED = Settings(gemini_api_key="free-k", gemini_api_key_paid="paid-k",
                   gemini_models=["gem-primary", "gem-secondary"])


def _tiers(monkeypatch, free: dict, paid: dict) -> tuple[_TierGemClient, _TierGemClient]:
    clients = {"free-k": _TierGemClient(free), "paid-k": _TierGemClient(paid)}
    monkeypatch.setattr(detect, "_gemini_client", lambda s, k: clients[k])
    return clients["free-k"], clients["paid-k"]


def _vlm(settings: Settings = _TIERED, **kw) -> tuple[dict | None, dict]:
    diag: dict = {}
    out = detect.call_gemini_vlm(Path("/x.mp4"), "P", "C", settings, diag=diag, **kw)
    return out, diag


def test_paid_tier_unused_when_the_free_head_answers(monkeypatch):
    _free, paid = _tiers(monkeypatch, {"gem-primary": _good_resp()}, {})

    out, diag = _vlm()

    assert out == _GOOD_RAW
    assert (diag["gemini_model"], diag["gemini_key_tier"]) == ("gem-primary", "free")
    assert paid.models_tried == [] and paid.uploads == 0


def test_free_503_walks_the_free_chain_not_the_paid_key(monkeypatch):
    _free, paid = _tiers(monkeypatch, {"gem-primary": _overloaded(), "gem-secondary": _good_resp()}, {})

    out, diag = _vlm()

    assert out == _GOOD_RAW
    assert (diag["gemini_model"], diag["gemini_key_tier"]) == ("gem-secondary", "free")
    assert paid.uploads == 0


def test_free_429s_switch_to_the_paid_head_and_clean_up_both_uploads(monkeypatch):
    free, paid = _tiers(monkeypatch,
                        {"gem-primary": _quota("gem-primary"), "gem-secondary": _quota("gem-secondary")},
                        {"gem-primary": _good_resp()})

    out, diag = _vlm()

    assert out == _GOOD_RAW
    assert free.models_tried == ["gem-primary", "gem-secondary"]  # per-model buckets: free first
    assert paid.models_tried == ["gem-primary"]
    assert (diag["gemini_model"], diag["gemini_key_tier"]) == ("gem-primary", "paid")
    # The free project's file can't be read by the paid key: one upload per key,
    # and each client deletes its own.
    assert (free.uploads, paid.uploads) == (1, 1)
    assert free.deleted == ["files/x"] and paid.deleted == ["files/x"]


def test_a_per_model_free_429_tries_the_next_free_model_before_paying(monkeypatch):
    _free, paid = _tiers(monkeypatch, {"gem-primary": _quota("gem-primary"), "gem-secondary": _good_resp()}, {})

    out, diag = _vlm()

    assert out == _GOOD_RAW
    assert diag["gemini_key_tier"] == "free" and paid.uploads == 0


def test_a_project_wide_free_429_goes_straight_to_the_paid_key(monkeypatch):
    free, _paid = _tiers(monkeypatch,
                        {"gem-primary": _quota(per_model=False), "gem-secondary": _good_resp()},
                        {"gem-primary": _good_resp()})

    out, diag = _vlm()

    assert out == _GOOD_RAW
    assert free.models_tried == ["gem-primary"]
    assert (diag["gemini_model"], diag["gemini_key_tier"]) == ("gem-primary", "paid")


def test_a_free_503_after_a_free_429_still_reaches_the_paid_key(monkeypatch):
    # 3.8's free quota is spent and free 3.7 is overloaded: the free quota ran out,
    # so paid 3.8 is the next step, not a failure.
    _free, _paid = _tiers(monkeypatch,
                        {"gem-primary": _quota("gem-primary"), "gem-secondary": _overloaded()},
                        {"gem-primary": _good_resp()})

    out, diag = _vlm()

    assert out == _GOOD_RAW and diag["gemini_key_tier"] == "paid"


def test_paid_503_walks_the_paid_chain(monkeypatch):
    _free, paid = _tiers(monkeypatch,
                        {"gem-primary": _quota(per_model=False)},
                        {"gem-primary": _overloaded(), "gem-secondary": _good_resp()})

    out, diag = _vlm()

    assert out == _GOOD_RAW
    assert paid.models_tried == ["gem-primary", "gem-secondary"]
    assert (diag["gemini_model"], diag["gemini_key_tier"]) == ("gem-secondary", "paid")
    assert paid.uploads == 1  # the paid chain shares its one upload


def test_free_503s_on_every_model_switch_to_the_paid_head(monkeypatch):
    # 2026-10-31: free 3.8 and 3.7 were both "high demand" for hours.
    free, paid = _tiers(monkeypatch, {"gem-primary": _overloaded(), "gem-secondary": _overloaded()},
                        {"gem-primary": _good_resp()})

    out, diag = _vlm()

    assert out == _GOOD_RAW
    assert free.models_tried == ["gem-primary", "gem-secondary"]
    assert paid.models_tried == ["gem-primary"]
    assert (diag["gemini_model"], diag["gemini_key_tier"]) == ("gem-primary", "paid")


def test_a_free_504_deadline_moves_to_the_paid_key_like_a_503(monkeypatch):
    from google.genai import errors

    deadline = errors.ServerError(504, {"error": {
        "code": 504, "status": "DEADLINE_EXCEEDED",
        "message": "Deadline expired before operation could complete.",
    }})
    free, paid = _tiers(monkeypatch, {"gem-primary": deadline, "gem-secondary": deadline},
                        {"gem-primary": _good_resp()})

    out, diag = _vlm()

    assert out == _GOOD_RAW and diag["gemini_key_tier"] == "paid"
    assert free.models_tried == ["gem-primary", "gem-secondary"]
    assert paid.models_tried == ["gem-primary"]


def test_without_a_paid_key_free_503s_on_every_model_fail_as_before(monkeypatch):
    _free, paid = _tiers(monkeypatch, {"gem-primary": _overloaded(), "gem-secondary": _overloaded()}, {})

    out, diag = _vlm(_TIERED.model_copy(update={"gemini_api_key_paid": ""}))

    assert out is None and diag["error"] == "gemini_error"
    assert paid.uploads == 0 and paid.models_tried == []


def test_without_a_paid_key_a_free_429_fails_as_before(monkeypatch):
    free, paid = _tiers(monkeypatch, {"gem-primary": _quota("gem-primary"), "gem-secondary": _good_resp()}, {})

    out, diag = _vlm(_TIERED.model_copy(update={"gemini_api_key_paid": ""}))

    assert out is None and diag["error"] == "gemini_error"
    assert free.models_tried == ["gem-primary"]  # no fall-through, exactly as before the paid tier
    assert paid.uploads == 0


def test_errors_other_than_503_and_429_do_not_fall_through_to_the_paid_key(monkeypatch):
    from google.genai import errors

    server = errors.ServerError(500, {"error": {"code": 500, "status": "INTERNAL", "message": "boom"}})
    for exc in (server, TimeoutError("read timed out")):
        free, paid = _tiers(monkeypatch, {"gem-primary": exc, "gem-secondary": _good_resp()},
                            {"gem-primary": _good_resp()})

        out, diag = _vlm()

        assert out is None and diag["error"] == "gemini_error"
        assert free.models_tried == ["gem-primary"] and paid.uploads == 0


def test_a_paid_429_ends_the_walk(monkeypatch):
    free, paid = _tiers(monkeypatch, {"gem-primary": _quota(per_model=False)},
                        {"gem-primary": _quota(per_model=False), "gem-secondary": _good_resp()})

    out, diag = _vlm()

    assert out is None and diag["error"] == "gemini_error"
    assert paid.models_tried == ["gem-primary"]
    assert free.deleted == ["files/x"] and paid.deleted == ["files/x"]  # both cleaned on failure too


def test_a_failed_paid_upload_still_cleans_up_both_keys(monkeypatch):
    free, paid = _tiers(monkeypatch, {"gem-primary": _quota(per_model=False)}, {"gem-primary": _good_resp()})
    paid._state = "FAILED"

    out, diag = _vlm()

    assert out is None and diag["error"] == "gemini_upload_failed"
    assert paid.models_tried == []
    assert free.deleted == ["files/x"] and paid.deleted == ["files/x"]


def test_the_deadline_stops_the_switch_to_the_paid_key(monkeypatch):
    free, paid = _tiers(monkeypatch, {"gem-primary": _quota(per_model=False)}, {"gem-primary": _good_resp()})
    # monotonic: deadline base, pre-generate gate, then the walk's gate (past budget)
    clock = iter([0.0, 0.0, 10_000.0])
    monkeypatch.setattr(detect.time, "monotonic", lambda: next(clock, 10_000.0))

    out, diag = _vlm()

    assert out is None and diag["error"] == "gemini_deadline"
    assert paid.uploads == 0 and paid.models_tried == []
    assert free.deleted == ["files/x"]


def test_the_paid_key_logs_one_info_line_with_the_clip_and_model(monkeypatch, caplog):
    _tiers(monkeypatch, {"gem-primary": _quota(per_model=False)}, {"gem-primary": _good_resp()})

    with caplog.at_level("INFO", logger=detect.log.name):
        _vlm(clip_id=297)

    paid_lines = [r for r in caplog.records if r.levelname == "INFO" and "PAID" in r.getMessage()]
    assert len(paid_lines) == 1
    assert "clip 297" in paid_lines[0].getMessage() and "gem-primary" in paid_lines[0].getMessage()


def test_call_gemini_text_switches_to_the_paid_key_on_a_free_429(monkeypatch):
    answer = {"trim": None, "analysis_note": "x"}
    free, paid = _tiers(monkeypatch, {"gem-primary": _quota(per_model=False)}, {"gem-primary": _text_resp(answer)})
    diag: dict = {}

    assert detect.call_gemini_text("S", "U", _TIERED, diag, timeout_s=60.0) == answer

    assert (diag["gemini_model"], diag["gemini_key_tier"]) == ("gem-primary", "paid")
    assert free.uploads == 0 and paid.uploads == 0  # a text call never uploads


def test_call_gemini_text_records_the_free_tier(monkeypatch):
    answer = {"trim": None, "analysis_note": "x"}
    _tiers(monkeypatch, {"gem-primary": _text_resp(answer)}, {})
    diag: dict = {}

    assert detect.call_gemini_text("S", "U", _TIERED, diag, timeout_s=60.0) == answer
    assert diag["gemini_key_tier"] == "free"


def test_call_gemini_text_respects_the_total_deadline_across_the_walk(monkeypatch):
    _free, paid = _tiers(monkeypatch, {"gem-primary": _quota(per_model=False)},
                        {"gem-primary": _text_resp({"trim": None, "analysis_note": "x"})})
    clock = iter([0.0, 10_000.0])  # deadline base, then the walk's gate
    monkeypatch.setattr(detect.time, "monotonic", lambda: next(clock, 10_000.0))
    diag: dict = {}

    assert detect.call_gemini_text("S", "U", _TIERED, diag, timeout_s=60.0) is None
    assert diag["error"] == "gemini_deadline" and paid.models_tried == []


def test_detect_clip_records_the_gemini_key_tier(db, monkeypatch, tmp_path):
    cid = _setup_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_unreachable"))
    _tiers(monkeypatch, {"gem-primary": _quota(per_model=False)}, {"gem-primary": _good_resp()})
    settings = _TIERED.model_copy(update={"detect_enabled": True, "dgx_base_url": "http://dgx.test"})

    detect.detect_clip(cid, settings=settings)

    with Session(db) as s:
        dj = not_none(not_none(s.get(Clip, cid)).detection_json)
    assert (dj["provider"], dj["gemini_model"], dj["gemini_key_tier"]) == ("gemini", "gem-primary", "paid")


def test_kf_gemini_api_key_paid_reads_from_the_env(monkeypatch):
    monkeypatch.setenv("SQUADCAM_GEMINI_API_KEY_PAID", "pk")
    assert Settings().gemini_api_key_paid == "pk"


def test_gemini_models_default_chain(monkeypatch):
    monkeypatch.delenv("SQUADCAM_GEMINI_MODEL", raising=False)
    monkeypatch.delenv("SQUADCAM_GEMINI_MODELS", raising=False)
    assert Settings().gemini_models == ["gemini-3.8-flash"]


def test_kf_gemini_model_overrides_only_the_chain_head(monkeypatch):
    monkeypatch.delenv("SQUADCAM_GEMINI_MODELS", raising=False)
    monkeypatch.setenv("SQUADCAM_GEMINI_MODEL", "gemini-9-flash")
    assert Settings().gemini_models == ["gemini-9-flash"]


def test_kf_gemini_model_naming_the_second_entry_does_not_repeat_it(monkeypatch):
    monkeypatch.setenv("SQUADCAM_GEMINI_MODELS", '["gemini-a", "gemini-b"]')
    monkeypatch.setenv("SQUADCAM_GEMINI_MODEL", "gemini-b")
    assert Settings().gemini_models == ["gemini-b"]


def test_call_gemini_vlm_safety_block_degrades(monkeypatch):
    client = _FakeGemClient(resp=_FakeGemResp(_FakeGemCand(blocked=True, finish="SAFETY")))
    monkeypatch.setattr(detect, "_gemini_client", lambda s, k: client)
    diag: dict = {}
    assert detect.call_gemini_vlm(Path("/x.mp4"), "P", "C", Settings(gemini_api_key="k"), diag=diag) is None
    assert diag["error"] == "gemini_blocked"
    assert client.deleted == ["files/x"]  # still cleaned up on the degrade path


def test_call_gemini_vlm_inert_without_key():
    diag: dict = {}
    assert detect.call_gemini_vlm(Path("/x.mp4"), "P", "C", Settings(), diag=diag) is None
    assert diag["error"] == "gemini_unconfigured"


def test_call_gemini_vlm_upload_failed_degrades(monkeypatch):
    client = _FakeGemClient(resp=None, upload_state="FAILED")
    monkeypatch.setattr(detect, "_gemini_client", lambda s, k: client)
    diag: dict = {}
    assert detect.call_gemini_vlm(Path("/x.mp4"), "P", "C", Settings(gemini_api_key="k"), diag=diag) is None
    assert diag["error"] == "gemini_upload_failed"


def test_call_gemini_vlm_exception_never_raises(monkeypatch):
    def _boom(s, k):
        raise RuntimeError("client init blew up")
    monkeypatch.setattr(detect, "_gemini_client", _boom)
    diag: dict = {}
    assert detect.call_gemini_vlm(Path("/x.mp4"), "P", "C", Settings(gemini_api_key="k"), diag=diag) is None
    assert diag["error"] == "gemini_error"


def test_call_gemini_vlm_upload_stuck_hits_deadline(monkeypatch):
    # A clip stuck in PROCESSING must hit the total deadline, not spin forever.
    client = _FakeGemClient(resp=None, upload_state="PROCESSING")
    client.get = lambda name: _FakeGemFile(state="PROCESSING")  # never becomes ACTIVE, overrides the fake's own get
    monkeypatch.setattr(detect, "_gemini_client", lambda s, k: client)
    diag: dict = {}
    s = Settings(gemini_api_key="k", gemini_total_deadline_s=0.0)  # deadline already passed
    assert detect.call_gemini_vlm(Path("/x.mp4"), "P", "C", s, diag=diag) is None
    assert diag["error"] == "gemini_upload_timeout"
    assert client.deleted == ["files/x"]  # cleaned up


def test_call_gemini_vlm_empty_candidates_degrades(monkeypatch):
    # A prompt-level block returns no candidates -> must degrade, not IndexError.
    client = _FakeGemClient(resp=_FakeGemResp(None))  # candidates == []
    monkeypatch.setattr(detect, "_gemini_client", lambda s, k: client)
    diag: dict = {}
    assert detect.call_gemini_vlm(Path("/x.mp4"), "P", "C", Settings(gemini_api_key="k"), diag=diag) is None
    assert diag["error"] == "gemini_blocked"


# --- roster context (R10) -----------------------------------------------------

def test_roster_context_marks_owner_and_lists_tags(db):
    with Session(db) as s:
        s.add(Gamertag(user_id=1, platform="pc", tag="WolfRunner"))
        s.add(User(gamertag="redfox13", real_name="Sam", tz="America/New_York", resilio_folder="orion"))
        s.commit()
        s.add(Gamertag(user_id=2, platform="xbox", tag="stormiercoast"))
        s.commit()
        clip = Clip(owner_user_id=1, original_filename="c.mp4", original_path="/c.mp4")
        s.add(clip); s.commit()
        ctx = detect.build_roster_context(clip, s)
    assert "WolfRunner" in ctx and "THEIR clip" in ctx
    assert "stormiercoast (xbox) -> Sam" in ctx


def test_roster_context_falls_back_to_users_when_empty(db):
    with Session(db) as s:
        clip = Clip(owner_user_id=1, original_filename="c.mp4", original_path="/c.mp4")
        s.add(clip); s.commit()
        ctx = detect.build_roster_context(clip, s)
    assert "WolfRunner -> Devon" in ctx


# --- detect_clip: persistence, degrade, inert ---------------------------------

def test_detect_clip_persists_verdict_and_ai_tags(db, monkeypatch, tmp_path):
    frame = tmp_path / "f_01.jpg"
    frame.write_bytes(b"\xff\xd8\xff")  # a few JPEG-ish bytes; base64-encodable
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: dict(_GOOD_RAW))
    cid = _add_clip(db, rendition=str(frame))  # rendition must exist for the is_file() guard
    detect.detect_clip(cid, settings=DGX_ON)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert clip.detection_attempted_at is not None
    assert clip.ai_tags == ["sniper", "headshot"]
    assert not_none(clip.detection_json)["confidence"] == 0.72
    assert not_none(clip.detection_json)["title"] == "Two headshots on the M2010"
    assert clip.title == "Two headshots on the M2010"
    assert clip.caption == "108m headshot"
    assert not_none(clip.detection_json)["raw"] == _GOOD_RAW
    assert "category" not in not_none(clip.detection_json)


@pytest.mark.parametrize(("duration", "fps", "cap", "expected"), [
    (45.3, 1.0, 120, (46, False)),  # a 45 s clip at 1 fps
    (20.0, 1.0, 120, (20, False)),
    (300.0, 1.0, 120, (120, True)),  # past the cap: below the rate, flagged
    (None, 1.0, 120, (1, False)),  # unknown duration: sample_frames degrades on its probe
])
def test_frames_for_rate(duration, fps, cap, expected):
    assert detect.frames_for_rate(duration, fps, cap) == expected


@pytest.mark.parametrize(("fps", "expected"), [(1.0, 46), (0.5, 23)])
def test_detect_clip_samples_pass1_at_detect_fps(db, monkeypatch, tmp_path, fps, expected):
    frame = tmp_path / "f_01.jpg"
    frame.write_bytes(b"\xff\xd8\xff")
    asked: list[int] = []
    monkeypatch.setattr(detect, "sample_frames",
                        lambda rendition, n, dest, **_k: asked.append(n) or [(frame, 1.0)])
    monkeypatch.setattr(detect, "transcribe", lambda *a, **k: None)
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: None)
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: dict(_GOOD_RAW))
    cid = _add_clip(db, rendition=str(frame), duration_s=45.3)
    detect.detect_clip(cid, settings=DGX_ON.model_copy(update={"detect_fps": fps}))
    with Session(db) as s:
        dj = not_none(not_none(s.get(Clip, cid)).detection_json)
    assert asked == [expected]
    assert dj["sampling"] == {"fps_configured": fps, "fps": round(1 / 45.3, 3), "frames": expected, "capped": False}


@pytest.mark.parametrize(("duration", "frames", "fps", "capped"), [
    (45.3, 46, round(46 / 45.3, 3), False),  # uncapped: achieved ~ configured
    (100.0, 80, 0.8, True),  # capped at 80: achieved below the configured 1.0
])
def test_detect_clip_sampling_records_configured_and_achieved_fps(
        db, monkeypatch, tmp_path, duration, frames, fps, capped):
    frame = tmp_path / "f_01.jpg"
    frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames",
                        lambda rendition, n, dest, **_k: [(frame, 1.0)] * n)
    monkeypatch.setattr(detect, "transcribe", lambda *a, **k: None)
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: None)
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: dict(_GOOD_RAW))
    cid = _add_clip(db, rendition=str(frame), duration_s=duration)
    detect.detect_clip(cid, settings=DGX_ON)
    with Session(db) as s:
        dj = not_none(not_none(s.get(Clip, cid)).detection_json)
    assert dj["sampling"] == {"fps_configured": 1.0, "fps": fps, "frames": frames,
                              "capped": capped}


def test_detect_clip_degrades_leaves_title_caption_alone(db, monkeypatch, tmp_path):
    frame = tmp_path / "f_01.jpg"
    frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: None)
    cid = _add_clip(db, rendition=str(frame), title="Battlefield 6 · Aug 21", caption="keep me")
    detect.detect_clip(cid, settings=DGX_ON)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert not_none(clip.detection_json)["error"] == "vlm_failed"
    assert clip.title == "Battlefield 6 · Aug 21"
    assert clip.caption == "keep me"


def test_detect_clip_degrades_on_vlm_failure(db, monkeypatch, tmp_path):
    frame = tmp_path / "f_01.jpg"; frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: None)  # DGX down
    cid = _add_clip(db, rendition=str(frame))
    detect.detect_clip(cid, settings=DGX_ON)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert clip.detection_attempted_at is not None  # stamped so it isn't retried forever
    assert not_none(clip.detection_json)["error"] == "vlm_failed"
    assert clip.ai_tags == []  # untouched on degrade


def test_detect_clip_degrades_on_missing_rendition(db, monkeypatch):
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: pytest.fail("should not call VLM"))
    cid = _add_clip(db, rendition="/does/not/exist.mp4")
    detect.detect_clip(cid, settings=DGX_ON)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert not_none(clip.detection_json)["error"] == "no_rendition"
    assert clip.detection_attempted_at is not None


def test_detect_clip_recuts_thumbnail_at_best_frame_ts(db, monkeypatch, tmp_path):
    frame = tmp_path / "f_01.jpg"; frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: {**_GOOD_RAW, "best_frame_ts": 12.5})
    calls = []
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: calls.append((a, k)))
    cid = _add_clip(db, rendition=str(frame), thumbnail_path=str(tmp_path / "t.jpg"), duration_s=20.0)
    detect.detect_clip(cid, settings=DGX_ON.model_copy(update={"media_root": tmp_path}))
    # cut_thumbnail called with at=best_frame_ts, and the marker is recorded.
    assert len(calls) == 1
    assert calls[0][1].get("at") == 12.5
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert not_none(clip.detection_json)["thumbnail_refined_ts"] == 12.5


def test_detect_clip_never_recuts_a_poster_outside_the_media_root(db, monkeypatch, tmp_path, caplog):
    # A dev DB copied from prod stores the LIVE media root's absolute thumbnail_path:
    # detection on that copy must skip the recut, not overwrite a prod poster.
    frame = tmp_path / "f_01.jpg"; frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: {**_GOOD_RAW, "best_frame_ts": 12.5})
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: pytest.fail("must not re-cut"))
    live = tmp_path / "live-media" / "thumbnails" / "t.jpg"
    cid = _add_clip(db, rendition=str(frame), thumbnail_path=str(live), duration_s=20.0)
    s = DGX_ON.model_copy(update={"media_root": tmp_path / "scratch-media"})
    detect.detect_clip(cid, settings=s)
    dj = _dj(db, cid)
    assert dj["title"] == "Two headshots on the M2010"  # the verdict still lands
    assert "thumbnail_refined_ts" not in dj
    assert "outside the media root" in caplog.text


def test_detect_clip_recut_failure_still_persists_verdict(db, monkeypatch, tmp_path):
    # F5: a failing/hanging re-cut must never fail detection — the verdict persists,
    # the baseline thumbnail stands, and no thumbnail_refined_ts is recorded.
    frame = tmp_path / "f_01.jpg"; frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: {**_GOOD_RAW, "best_frame_ts": 12.5})
    def _boom(*a, **k):
        raise RuntimeError("ffmpeg exploded")
    monkeypatch.setattr(detect, "cut_thumbnail", _boom)
    cid = _add_clip(db, rendition=str(frame), thumbnail_path=str(tmp_path / "t.jpg"), duration_s=20.0)
    detect.detect_clip(cid, settings=DGX_ON)  # must not raise
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert clip.title == "Two headshots on the M2010"  # verdict still persisted
    assert "thumbnail_refined_ts" not in not_none(clip.detection_json)


def test_detect_clip_no_recut_without_best_frame_ts(db, monkeypatch, tmp_path):
    frame = tmp_path / "f_01.jpg"; frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: dict(_GOOD_RAW))  # no best_frame_ts
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: pytest.fail("must not re-cut"))
    cid = _add_clip(db, rendition=str(frame), thumbnail_path=str(tmp_path / "t.jpg"), duration_s=20.0)
    detect.detect_clip(cid, settings=DGX_ON)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert "thumbnail_refined_ts" not in not_none(clip.detection_json)


def test_detect_clip_inert_when_not_configured(db):
    cid = _add_clip(db)
    detect.detect_clip(cid, settings=DGX_OFF)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert clip.detection_attempted_at is None  # not stamped -> reconcile can pick it up later
    assert clip.detection_json is None


# --- worker reconcile (C1) ----------------------------------------------------
# The reconcile grinds published clips only; an unpublished one belongs to
# worker._finish_unpublished (test_worker.py), which also owns the one DM.

def test_reconcile_detects_recent_unattempted(db, monkeypatch):
    monkeypatch.setattr(worker, "get_settings", lambda: DGX_ON)
    seen = []
    monkeypatch.setattr(worker, "_detect", lambda cid: seen.append(cid))
    cid = _add_clip(db, published_at=utcnow())  # ready, attempted=None, created_at=now
    assert worker._detect_one_pending() is True
    assert seen == [cid]


def test_reconcile_skips_old_attempted_and_unpublished(db, monkeypatch):
    monkeypatch.setattr(worker, "get_settings", lambda: DGX_ON)
    monkeypatch.setattr(worker, "_detect", lambda cid: pytest.fail("should not detect"))
    old = utcnow() - timedelta(hours=99)
    _add_clip(db, created_at=old, published_at=old)        # too old -> backfill's job
    _add_clip(db, detection_attempted_at=utcnow(), published_at=utcnow())  # already attempted
    _add_clip(db, ready=False)                             # not ready
    _add_clip(db)                                          # unpublished -> the finisher's
    assert worker._detect_one_pending() is False


def test_reconcile_noop_when_detection_disabled(db, monkeypatch):
    monkeypatch.setattr(worker, "get_settings", lambda: DGX_OFF)
    _add_clip(db, published_at=utcnow())
    assert worker._detect_one_pending() is False


@pytest.mark.parametrize("attempted", [False, True])
def test_reconcile_never_dms_a_published_clip(db, monkeypatch, attempted):
    # A published clip was DMed by worker._publish; a backlog detect or a due retry
    # must not DM it again, export row or not.
    monkeypatch.setattr(worker, "get_settings", lambda: DGX_ON_DM)
    monkeypatch.setattr(worker, "_detect", lambda cid: None)
    monkeypatch.setattr(worker, "_export", lambda cid: pytest.fail("must not DM"))
    kw = {"detection_attempted_at": utcnow(), "detection_retry_count": 1,
          "detection_next_retry_at": utcnow() - timedelta(seconds=1)} if attempted else {}
    _add_clip(db, published_at=utcnow(), **kw)
    assert worker._detect_one_pending() is True


# --- second-pass rescoring: pure sampling helpers (no ffmpeg) -----------------

_ASTATS_SAMPLE = """\
[Parsed_ametadata_3 @ 0x0] frame:0    pts:0       pts_time:0
[Parsed_ametadata_3 @ 0x0] lavfi.astats.Overall.RMS_level=-44.1
[Parsed_ametadata_3 @ 0x0] frame:1    pts:8000    pts_time:0.5
[Parsed_ametadata_3 @ 0x0] lavfi.astats.Overall.RMS_level=-inf
[Parsed_ametadata_3 @ 0x0] frame:2    pts:16000   pts_time:1.0
[Parsed_ametadata_3 @ 0x0] lavfi.astats.Overall.RMS_level=-12.3
[Parsed_ametadata_3 @ 0x0] frame:3    pts:24000   pts_time:1.5
[Parsed_ametadata_3 @ 0x0] lavfi.astats.Overall.RMS_level=nan
"""


def test_parse_astats_rms_pairs_and_skips_nonfinite():
    pairs = detect._parse_astats_rms(_ASTATS_SAMPLE)
    # -inf and nan windows are dropped; the two finite windows survive, paired.
    assert pairs == [(0.0, -44.1), (1.0, -12.3)]
    assert detect._parse_astats_rms("") == []


def test_select_peaks_orders_by_loudness_with_min_gap_and_end_guard():
    rms = [(0.0, -40.0), (1.0, -10.0), (1.5, -9.0), (9.5, -8.0), (5.0, -30.0)]
    # duration 10, end_guard 0.75 -> latest 9.25 excludes 9.5 (the loudest).
    peaks = detect._select_peaks(rms, 3, min_gap=2.0, end_guard=0.75, duration=10.0)
    # 1.5 (loudest allowed) then 1.0 is within 2.0s -> skipped; 5.0 next. Ascending.
    assert peaks == [1.5, 5.0]


def test_dense_timestamps_silent_clip_fills_from_context_and_end():
    # No peaks (quiet clip) -> still returns ~n timestamps (a boundary de-dup may
    # drop one), spanning the setup AND densifying the end window, ascending/in-range.
    ts = detect._dense_timestamps(30.0, [], 12)
    assert 10 <= len(ts) <= 12
    assert ts == sorted(ts)
    assert all(0.0 <= t <= 30.0 - detect._RESCORE_END_GUARD_S for t in ts)
    assert any(t < 20.0 for t in ts)          # setup coverage (context region)
    assert sum(1 for t in ts if t > 20.0) >= 3  # real end-cluster, not just the end_lo frame


def test_dense_timestamps_end_cluster_survives_many_early_peaks():
    # The regression Fable caught: loud early peaks must NOT starve the last ~10s.
    # 5 early peaks on a 30s clip -> the reserved end cluster still lands >=3 late frames.
    ts = detect._dense_timestamps(30.0, [0.0, 2.0, 4.0, 6.0, 8.0], 12)
    assert sum(1 for t in ts if t > 20.0) >= 3


def test_dense_timestamps_peaks_survive_dedup_against_end_cluster():
    # A peak in the final seconds must not be evicted by a nearby end-cluster frame.
    ts = detect._dense_timestamps(20.0, [19.0], 12)
    assert 19.0 in ts


def test_dense_timestamps_bad_duration_returns_empty():
    assert detect._dense_timestamps(0.0, [], 12) == []
    assert detect._dense_timestamps(float("nan"), [], 12) == []


# --- second-pass rescoring: maybe_rescore (promote-only, degrade) --------------

def _v(**kw) -> dict:
    """A validated pass-1 verdict with overrides."""
    return detect.validate_verdict(kw)


def _rescore(monkeypatch, pass1, *, dense=None, vlm=None, settings=RESCORE_ON):
    """Run maybe_rescore with sample_frames_dense/call_vlm stubbed."""
    frame = object()  # sample_frames_dense is stubbed, so the value is opaque
    monkeypatch.setattr(detect, "sample_frames_dense", dense or (lambda *a, **k: [(frame, 10.0)]))
    if vlm is not None:
        monkeypatch.setattr(detect, "call_vlm", vlm)
    monkeypatch.setattr(detect, "build_messages", lambda *a, **k: [])
    return detect.maybe_rescore(
        pass1, dict(pass1), rendition=Path("/x.mp4"), duration_s=20.0,
        prompt="P", context="C", transcript=None, settings=settings,
    )


def test_maybe_rescore_skips_above_threshold(monkeypatch):
    def _never(*a, **k):
        pytest.fail("must not sample/call when pass 1 is above the bar")
    monkeypatch.setattr(detect, "sample_frames_dense", _never)
    monkeypatch.setattr(detect, "call_vlm", _never)
    v, _raw, meta = detect.maybe_rescore(
        _v(confidence=0.8), {"confidence": 0.8}, rendition=Path("/x.mp4"), duration_s=20.0,
        prompt="P", context="C", transcript=None, settings=DGX_ON,
    )
    assert meta == {"triggered": False}
    assert v["confidence"] == 0.8


def test_maybe_rescore_skips_accepted_clip(monkeypatch):
    monkeypatch.setattr(detect, "sample_frames_dense", lambda *a, **k: pytest.fail("no rescore for an accept"))
    v, _, meta = detect.maybe_rescore(
        _v(confidence=0.3, auto_post=True), {}, rendition=Path("/x.mp4"), duration_s=20.0,
        prompt="P", context="C", transcript=None, settings=DGX_ON,
    )
    assert meta == {"triggered": False} and v["auto_post"] is True


def test_maybe_rescore_disabled_when_threshold_zero(monkeypatch):
    monkeypatch.setattr(detect, "sample_frames_dense", lambda *a, **k: pytest.fail("disabled"))
    off = Settings(detect_enabled=True, dgx_base_url="http://dgx.test", detect_rescore_threshold=0.0)
    _, _, meta = _rescore(monkeypatch, _v(confidence=0.2), settings=off)
    assert meta == {"triggered": False}


def test_maybe_rescore_is_off_by_default(monkeypatch):
    # auto-editor D14: pass 2 is off unless a threshold is configured.
    def _never(*a, **k):
        pytest.fail("pass 2 must not run by default")
    default = Settings(detect_enabled=True, dgx_base_url="http://dgx.test")
    assert default.detect_rescore_threshold == 0
    _, _, meta = _rescore(monkeypatch, _v(confidence=0.1), dense=_never, vlm=_never,
                          settings=default)
    assert meta == {"triggered": False}


def test_maybe_rescore_promotes_when_crosses_bar(monkeypatch):
    hi = {"confidence": 0.8, "auto_post": True, "tags": ["clutch"], "title": "Clutch", "caption": "nice"}
    seen: dict = {}

    def _vlm(*a, **k):
        seen["component"] = k.get("component")
        return dict(hi)

    v, raw, meta = _rescore(monkeypatch, _v(confidence=0.3, tags=["x"]), vlm=_vlm)
    assert seen["component"] == "rescore"
    assert meta["promoted"] is True
    assert v["confidence"] == 0.8 and v["tags"] == ["clutch"] and v["title"] == "Clutch"
    assert raw == hi  # winner's raw returned
    assert meta["pass1_confidence"] == 0.3 and meta["pass2_confidence"] == 0.8


def test_maybe_rescore_no_promote_when_below_bar(monkeypatch):
    # Higher than pass 1 (0.3 -> 0.45) but still under the 0.5 bar -> keep pass 1,
    # but record pass2_confidence so the second draw stays observable.
    mid = {"confidence": 0.45, "auto_post": False}
    v, _raw, meta = _rescore(monkeypatch, _v(confidence=0.3, tags=["x"]), vlm=lambda *a, **k: dict(mid))
    assert meta["promoted"] is False
    assert v["confidence"] == 0.3 and v["tags"] == ["x"]  # pass 1 kept
    assert meta["pass2_confidence"] == 0.45


def test_maybe_rescore_never_downgrades(monkeypatch):
    lo = {"confidence": 0.1, "auto_post": False}
    v, _, meta = _rescore(monkeypatch, _v(confidence=0.3), vlm=lambda *a, **k: dict(lo))
    assert v["confidence"] == 0.3 and meta["promoted"] is False


def test_maybe_rescore_no_promote_on_lower_conf_even_if_pass2_wants_autopost(monkeypatch):
    # Pins the strict "beats pass 1" clause: a pass 2 that crosses the bar via
    # auto_post but scores BELOW pass 1 must NOT overwrite the higher pass-1 confidence.
    lo_accept = {"confidence": 0.1, "auto_post": True}
    v, _raw, meta = _rescore(monkeypatch, _v(confidence=0.3), vlm=lambda *a, **k: dict(lo_accept))
    assert v["confidence"] == 0.3 and v["auto_post"] is False and meta["promoted"] is False
    assert meta["pass2_confidence"] == 0.1


def test_sample_frames_dense_fails_closed_on_extract_error(monkeypatch, tmp_path):
    # A seek failure (broken rendition) must degrade to [] — never a partial set to the VLM.
    monkeypatch.setattr(detect, "audio_peak_times", lambda *a, **k: [5.0, 10.0])
    def _boom(*a, **k):
        raise detect.subprocess.CalledProcessError(1, "ffmpeg")
    monkeypatch.setattr(detect.subprocess, "run", _boom)
    diag: dict = {}
    assert detect.sample_frames_dense(Path("/x.mp4"), 12, tmp_path, 30.0, diag=diag) == []
    assert diag["error"] == "extract_failed"


def test_sample_frames_dense_fails_closed_on_timeout(monkeypatch, tmp_path):
    monkeypatch.setattr(detect, "audio_peak_times", lambda *a, **k: [5.0])
    def _timeout(*a, **k):
        raise detect.subprocess.TimeoutExpired("ffmpeg", 15)
    monkeypatch.setattr(detect.subprocess, "run", _timeout)
    diag: dict = {}
    assert detect.sample_frames_dense(Path("/x.mp4"), 12, tmp_path, 30.0, diag=diag) == []
    assert diag["error"] == "extract_timeout"


def test_maybe_rescore_promote_falls_back_for_empty_fields(monkeypatch):
    # Promoted pass 2 with empty tags must not blank the tags pass 1 filled.
    hi = {"confidence": 0.9, "auto_post": True, "tags": [], "title": "", "caption": ""}
    v, _, meta = _rescore(monkeypatch, _v(confidence=0.3, tags=["a"], title="T", caption="C"),
                          vlm=lambda *a, **k: dict(hi))
    assert meta["promoted"] is True
    assert v["tags"] == ["a"] and v["title"] == "T" and v["caption"] == "C"


def test_maybe_rescore_degrades_on_second_vlm_failure(monkeypatch):
    v, _raw, meta = _rescore(monkeypatch, _v(confidence=0.3, tags=["x"]), vlm=lambda *a, **k: None)
    assert v["confidence"] == 0.3 and v["tags"] == ["x"]  # pass 1 kept
    assert meta["triggered"] is True and meta["error"] == "vlm_failed"


def test_maybe_rescore_degrades_when_no_dense_frames(monkeypatch):
    v, _, meta = _rescore(monkeypatch, _v(confidence=0.3), dense=lambda *a, **k: [],
                          vlm=lambda *a, **k: pytest.fail("must not call VLM with no frames"))
    assert v["confidence"] == 0.3 and meta["error"] == "no_dense_frames"


def test_maybe_rescore_degrades_when_sampler_raises(monkeypatch):
    def _boom(*a, **k):
        raise RuntimeError("ffmpeg exploded")
    v, _raw, meta = _rescore(monkeypatch, _v(confidence=0.3, tags=["x"]), dense=_boom)
    assert v["confidence"] == 0.3 and v["tags"] == ["x"]  # pass 1 preserved, no raise
    assert meta["error"] == "exception"


def test_validate_confidence_nan_becomes_zero():
    # json.loads accepts NaN; min(1.0, nan)==1.0 would wrongly read as full confidence
    # and skip the sub-threshold rescore. Non-finite must clamp to 0.0.
    assert detect.validate_verdict({"confidence": float("nan")})["confidence"] == 0.0
    assert detect.validate_verdict({"confidence": float("inf")})["confidence"] == 0.0


def test_validate_huge_int_does_not_raise():
    # json.loads accepts an arbitrarily large int; float(10**400) raises OverflowError,
    # which must be swallowed (not escape into the worker and erase a valid verdict).
    assert detect.validate_verdict({"confidence": 10**400})["confidence"] == 0.0
    assert detect.validate_verdict({"best_frame_ts": 10**400})["best_frame_ts"] is None
    assert detect.validate_verdict({"segments": [{"start": 10**400, "end": 1}]})["segments"] == []


# --- second-pass rescoring: detect_clip end-to-end ----------------------------

def test_detect_clip_rescore_promotes_end_to_end(db, monkeypatch, tmp_path):
    frame = tmp_path / "f_01.jpg"; frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "sample_frames_dense", lambda *a, **k: [(frame, 10.0)])
    monkeypatch.setattr(detect, "transcribe", lambda *a, **k: None)
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: None)
    low = {"confidence": 0.30, "tags": ["maybe"], "title": "low", "caption": ""}
    high = {"confidence": 0.85, "auto_post": True, "tags": ["clutch"], "title": "Clutch save", "caption": "wow"}
    seq = iter([dict(low), dict(high)])
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: next(seq))
    cid = _add_clip(db, rendition=str(frame), duration_s=20.0)
    detect.detect_clip(cid, settings=RESCORE_ON)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert not_none(clip.detection_json)["confidence"] == 0.85  # promoted
    assert not_none(clip.detection_json)["rescore"]["promoted"] is True
    assert not_none(clip.detection_json)["raw"] == high  # winner's raw persisted, not pass 1's
    assert clip.ai_tags == ["clutch"] and clip.title == "Clutch save"


def test_detect_clip_rescore_failure_persists_pass1_once(db, monkeypatch, tmp_path):
    frame = tmp_path / "f_01.jpg"; frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "sample_frames_dense", lambda *a, **k: [(frame, 10.0)])
    monkeypatch.setattr(detect, "transcribe", lambda *a, **k: None)
    low = {"confidence": 0.30, "tags": ["x"], "title": "low", "caption": "c"}
    seq = iter([dict(low), None])  # pass 1 ok, pass 2 DGX failure
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: next(seq))
    persist_calls = {"n": 0}
    real_persist = detect._persist
    def _counted(*a, **k):
        persist_calls["n"] += 1
        return real_persist(*a, **k)
    monkeypatch.setattr(detect, "_persist", _counted)
    cid = _add_clip(db, rendition=str(frame), duration_s=20.0)
    detect.detect_clip(cid, settings=RESCORE_ON)  # must not raise
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert not_none(clip.detection_json)["confidence"] == 0.30  # pass-1 verdict preserved
    assert clip.ai_tags == ["x"]
    assert not_none(clip.detection_json)["rescore"]["error"] == "vlm_failed"
    assert persist_calls["n"] == 1  # a failed rescore must not double-persist


# --- detect_clip: Gemini fallback wiring --------------------------------------

def _dgx_error(kind):
    """A call_vlm stub that degrades with a specific error kind."""
    def _f(*a, diag=None, **k):
        if diag is not None:
            diag["error"] = kind
    return _f


def _gemini_returns(verdict):
    def _f(*a, diag=None, **k):
        if diag is not None:
            diag["gemini_model"] = "gemini-3.7-flash"
        return dict(verdict)
    return _f


def _setup_clip(db, monkeypatch, tmp_path):
    frame = tmp_path / "f_01.jpg"; frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "transcribe", lambda *a, **k: None)
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: None)
    return _add_clip(db, rendition=str(frame), duration_s=20.0)


def test_detect_clip_gemini_fallback_on_dgx_unreachable(db, monkeypatch, tmp_path):
    cid = _setup_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_unreachable"))
    monkeypatch.setattr(detect, "call_gemini_vlm",
                        _gemini_returns({"confidence": 0.7, "tags": ["clutch"],
                                         "title": "Gemini Save", "caption": "nice"}))
    monkeypatch.setattr(detect, "maybe_rescore", lambda *a, **k: pytest.fail("no rescore on gemini path"))
    detect.detect_clip(cid, settings=DGX_ON_GEMINI)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    dj = not_none(clip.detection_json)
    assert dj["provider"] == "gemini" and dj["confidence"] == 0.7
    assert dj["model"] == "gemini-3.7-flash"
    assert dj["fallback_reason"] == "dgx_unreachable"
    assert "error" not in dj  # export_slack hides a verdict with an "error" key
    assert dj["rescore"] == {"triggered": False, "skipped": "provider_gemini"}
    assert "sampling" not in dj  # Gemini watched the video, not the DGX frames
    assert clip.ai_tags == ["clutch"] and clip.title == "Gemini Save"


def test_detect_clip_gemini_fallback_fires_on_cooldown_too(db, monkeypatch, tmp_path):
    # The burst pattern (261 unreachable, 262 cooldown): a cooldown fast-fail must
    # also route to Gemini, or only the first outage clip gets a verdict.
    cid = _setup_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_cooldown"))
    monkeypatch.setattr(detect, "call_gemini_vlm", _gemini_returns({"confidence": 0.6, "title": "X"}))
    detect.detect_clip(cid, settings=DGX_ON_GEMINI)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert not_none(clip.detection_json)["provider"] == "gemini"
    assert not_none(clip.detection_json)["fallback_reason"] == "dgx_cooldown"


def test_detect_clip_router_no_vision_retries_dgx_once_before_gemini(db, monkeypatch, tmp_path):
    # Router 503 plan: try the DGX; on 503 wait +5 min (reconcile retry) and try
    # again; only a second 503 falls back to Gemini.
    cid = _setup_clip(db, monkeypatch, tmp_path)
    refuse = _dgx_error("dgx_no_vision")
    keys: list = []
    def _vlm(*a, session_key=None, **k):
        keys.append(session_key)
        return refuse(*a, **k)
    monkeypatch.setattr(detect, "call_vlm", _vlm)
    gemini_calls: list = []
    def _gem(*a, diag=None, **k):
        assert "session_key" not in k  # router attribution never reaches Gemini
        gemini_calls.append(1)
        return {"confidence": 0.6, "title": "Gemini Later"}
    monkeypatch.setattr(detect, "call_gemini_vlm", _gem)
    detect.detect_clip(cid, settings=DGX_ON_GEMINI)  # attempt 1: inline
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
        assert gemini_calls == []
        assert not_none(clip.detection_json)["error"] == "dgx_no_vision"
        assert clip.detection_retry_count == 1
        due = not_none(clip.detection_next_retry_at).replace(tzinfo=None)
        assert timedelta(minutes=4) < due - utcnow().replace(tzinfo=None) <= timedelta(minutes=5)
    detect.detect_clip(cid, settings=DGX_ON_GEMINI)  # attempt 2: the reconcile retry
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert gemini_calls == [1]
    assert not_none(clip.detection_json)["provider"] == "gemini"
    assert not_none(clip.detection_json)["fallback_reason"] == "dgx_no_vision"
    assert clip.title == "Gemini Later"
    assert clip.detection_retry_count is None  # verdict -> clean slate,
    assert clip.detection_next_retry_at is None  # leaves the retry pool
    # The inline attempt and its reconcile retry are one router session; another
    # clip's detection is a different one.
    assert keys == [f"squadcam:clip:{cid}"] * 2
    other = _add_clip(db, rendition=str(tmp_path / "f_01.jpg"), duration_s=20.0)
    detect.detect_clip(other, settings=DGX_ON_GEMINI)
    assert keys[-1] == f"squadcam:clip:{other}" != keys[0]


def test_detect_clip_busy_then_no_capacity_counts_as_two_refusals(db, monkeypatch, tmp_path):
    # A 429 (preempted) waits +5 min like a 503; a 503 on the retry is the second
    # consecutive router refusal, so it falls back to Gemini.
    cid = _setup_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_busy"))
    monkeypatch.setattr(detect, "call_gemini_vlm", lambda *a, **k: pytest.fail("first 429 waits"))
    detect.detect_clip(cid, settings=DGX_ON_GEMINI)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
        assert not_none(clip.detection_json)["error"] == "dgx_busy"
        assert clip.detection_next_retry_at is not None
    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_no_vision"))
    monkeypatch.setattr(detect, "call_gemini_vlm",
                        lambda *a, **k: {"confidence": 0.6, "title": "Gemini Later"})
    detect.detect_clip(cid, settings=DGX_ON_GEMINI)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert not_none(clip.detection_json)["fallback_reason"] == "dgx_no_vision"


def test_detect_clip_first_503_after_an_unrelated_retry_still_waits(db, monkeypatch, tmp_path):
    # "Another 503" means a second CONSECUTIVE 503: an earlier outage+Gemini-blip
    # retry (retry_count already 1) must not let the clip's first 503 egress at once.
    cid = _setup_clip(db, monkeypatch, tmp_path)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
        clip.detection_json = {"error": "dgx_unreachable", "fallback_error": "gemini_error"}
        clip.detection_retry_count = 1
        s.add(clip); s.commit()
    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_no_vision"))
    monkeypatch.setattr(detect, "call_gemini_vlm", lambda *a, **k: pytest.fail("first 503 -> wait, no Gemini"))
    detect.detect_clip(cid, settings=DGX_ON_GEMINI)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert not_none(clip.detection_json)["error"] == "dgx_no_vision"
    assert clip.detection_retry_count == 2 and clip.detection_next_retry_at is not None


def test_detect_clip_first_503_on_the_last_retry_goes_to_gemini(db, monkeypatch, tmp_path):
    # Clip 334 (2026-10-31): the +1 h retry's 503 followed a timeout, waited for a
    # retry that never comes, and gave up unscored. The last attempt can't wait.
    cid = _setup_clip(db, monkeypatch, tmp_path)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
        clip.detection_json = {"error": "dgx_unreachable", "fallback_error": "gemini_error"}
        clip.detection_retry_count = len(detect._RETRY_BACKOFF)
        s.add(clip); s.commit()
    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_no_vision"))
    monkeypatch.setattr(detect, "call_gemini_vlm", _gemini_returns({"confidence": 0.6, "title": "Last Chance"}))
    detect.detect_clip(cid, settings=DGX_ON_GEMINI)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert not_none(clip.detection_json)["provider"] == "gemini"
    assert not_none(clip.detection_json)["fallback_reason"] == "dgx_no_vision"
    assert clip.title == "Last Chance"


def test_detect_clip_no_fallback_without_gemini_key(db, monkeypatch, tmp_path):
    cid = _setup_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_unreachable"))
    monkeypatch.setattr(detect, "call_gemini_vlm", lambda *a, **k: pytest.fail("no key -> no gemini"))
    detect.detect_clip(cid, settings=DGX_ON)  # no gemini_api_key
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert not_none(clip.detection_json)["error"] == "dgx_unreachable"


def test_detect_clip_no_fallback_on_dgx_bad_body(db, monkeypatch, tmp_path):
    # A DGX that ANSWERS badly (up, malformed) must NOT egress to Google.
    cid = _setup_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_bad_body"))
    monkeypatch.setattr(detect, "call_gemini_vlm", lambda *a, **k: pytest.fail("bad_body must not fall back"))
    detect.detect_clip(cid, settings=DGX_ON_GEMINI)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert not_none(clip.detection_json)["error"] == "dgx_bad_body"


def test_detect_clip_both_dgx_and_gemini_fail(db, monkeypatch, tmp_path):
    cid = _setup_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_unreachable"))
    def _gem_fail(*a, diag=None, **k):
        if diag is not None:
            diag["error"] = "gemini_error"
    monkeypatch.setattr(detect, "call_gemini_vlm", _gem_fail)
    detect.detect_clip(cid, settings=DGX_ON_GEMINI)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert not_none(clip.detection_json)["error"] == "dgx_unreachable"
    assert not_none(clip.detection_json)["fallback_error"] == "gemini_error"


def test_detect_clip_dgx_success_marks_provider_dgx(db, monkeypatch, tmp_path):
    cid = _setup_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: dict(_GOOD_RAW))
    monkeypatch.setattr(detect, "call_gemini_vlm", lambda *a, **k: pytest.fail("no gemini on DGX success"))
    detect.detect_clip(cid, settings=DGX_ON_GEMINI)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
    assert not_none(clip.detection_json)["provider"] == "dgx"
    assert "fallback_reason" not in not_none(clip.detection_json)


# --- real ffmpeg frame sampling (slow) ---------------------------------------

@pytest.mark.slow
def test_sample_frames_real_ffmpeg(tmp_path):
    src = tmp_path / "src.mp4"
    import subprocess
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
         "-i", "testsrc=duration=2:size=320x240:rate=10", str(src)],
        check=True, capture_output=True,
    )
    dest = tmp_path / "frames"; dest.mkdir()
    frames = detect.sample_frames(src, 8, dest)
    assert 1 <= len(frames) <= 8
    # (path, timestamp) tuples: files exist, times are ascending and within the clip.
    assert all(p.is_file() and p.stat().st_size > 0 for p, _ in frames)
    times = [ts for _, ts in frames]
    assert times == sorted(times) and all(0 <= ts <= 2 for ts in times)


def test_sample_frames_missing_file_returns_empty(tmp_path):
    assert detect.sample_frames(tmp_path / "nope.mp4", 8, tmp_path) == []


@pytest.mark.slow
def test_sample_frames_dense_real_ffmpeg(tmp_path):
    # Video + audio track: catches the astats log-level regression (ametadata prints
    # at info level; -loglevel error would suppress it -> zero peaks) which mocks
    # cannot. A real audio track must yield finite RMS windows and extracted frames.
    src = tmp_path / "src.mp4"
    import subprocess
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error",
         "-f", "lavfi", "-i", "testsrc=duration=12:size=320x240:rate=10",
         "-f", "lavfi", "-i", "sine=frequency=1000:duration=12",
         "-shortest", str(src)],
        check=True, capture_output=True,
    )
    dest = tmp_path / "frames"; dest.mkdir()
    diag: dict = {}
    frames = detect.sample_frames_dense(src, 12, dest, 12.0, diag=diag)
    assert diag["astats_status"] == "ok"
    assert len(diag["peaks"]) > 0  # would be 0 if -loglevel suppressed the metadata
    assert 1 <= len(frames) <= 12
    assert all(p.is_file() and p.stat().st_size > 0 for p, _ in frames)
    times = [ts for _, ts in frames]
    assert times == sorted(times) and all(0 <= ts <= 12 for ts in times)


# --- retry bookkeeping in _persist (detection-fallback-resilience) ------------

def _retry_state(engine, clip_id):
    """(retry_count, next_retry_at) with next_retry_at normalized to tz-naive UTC,
    matching what SQLite hands back (it drops tzinfo on read)."""
    with Session(engine) as s:
        c = not_none(s.get(Clip, clip_id))
        n = c.detection_next_retry_at
        if n is not None and n.tzinfo is not None:
            n = n.replace(tzinfo=None)
        return c.detection_retry_count, n


def _now_naive():
    n = utcnow()
    return n.replace(tzinfo=None) if n.tzinfo else n


def test_persist_arms_first_retry_on_a_retriable_degrade(db):
    clip_id = _add_clip(db)
    detect._persist(clip_id, {"error": "dgx_unreachable", "fallback_error": "gemini_error"}, None)
    count, next_at = _retry_state(db, clip_id)
    assert count == 1
    assert timedelta(minutes=4) < (next_at - _now_naive()) < timedelta(minutes=6)


def test_persist_second_retry_uses_the_hour_backoff(db):
    clip_id = _add_clip(db, detection_retry_count=1)
    detect._persist(clip_id, {"error": "dgx_cooldown"}, None)
    count, next_at = _retry_state(db, clip_id)
    assert count == 2
    assert timedelta(minutes=59) < (next_at - _now_naive()) < timedelta(minutes=61)


def test_persist_exhausts_the_retry_budget(db):
    clip_id = _add_clip(db, detection_retry_count=2)
    detect._persist(clip_id, {"error": "dgx_unreachable", "fallback_error": "gemini_error"}, None)
    count, next_at = _retry_state(db, clip_id)
    assert count == 3
    assert next_at is None  # budget spent -> leaves the retry pool for good


def test_persist_does_not_retry_a_permanent_degrade(db):
    clip_id = _add_clip(db)
    detect._persist(clip_id, {"error": "no_rendition"}, None)
    count, next_at = _retry_state(db, clip_id)
    assert next_at is None
    assert count is None  # untouched — never entered the pool


def test_persist_clears_retry_state_on_a_verdict(db):
    clip_id = _add_clip(
        db, detection_retry_count=1, detection_next_retry_at=utcnow() + timedelta(minutes=5)
    )
    detect._persist(clip_id, {"confidence": 0.7}, ["tag"])
    count, next_at = _retry_state(db, clip_id)
    assert count is None and next_at is None


# --- reanalyze_clip (clip-reanalyze 2.3–2.5) ----------------------------------

_OLD_VERDICT = {"title": "Old AI title", "caption": "old caption", "confidence": 0.3, "tags": ["old"]}
_NOTE = "the ragdoll at 0:37 is the whole point"


def _setup_reanalyze(db, monkeypatch, tmp_path, *, duration_s=45.478, transcript=None):
    """A READY clip with a prior verdict; frame sampling/ASR/poster stubbed. Returns
    (clip_id, asked) where asked["n"] records the frame count requested."""
    frame = tmp_path / "f_0001.jpg"
    frame.write_bytes(b"\xff\xd8\xff")
    asked: dict = {}

    def _sample(rendition, n, dest, **_diag):
        asked["n"] = n
        return [(frame, 1.0), (frame, 37.2)]

    monkeypatch.setattr(detect, "sample_frames", _sample)
    monkeypatch.setattr(detect, "transcribe", lambda *a, **k: transcript)
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: None)
    monkeypatch.setattr(detect, "maybe_rescore", lambda *a, **k: pytest.fail("no rescore on reanalysis"))
    cid = _add_clip(
        db, rendition=str(frame), duration_s=duration_s,
        detection_json=dict(_OLD_VERDICT), title="Old AI title", caption="old caption",
    )
    return cid, asked


def _capture_vlm(result):
    """A call_vlm stub that records the messages it was sent."""
    seen: dict = {}

    def _f(messages, settings, diag=None, **k):
        seen["messages"] = messages
        seen["component"] = k.get("component")
        return dict(result) if result is not None else None

    return _f, seen


def _user_text(messages) -> str:
    return messages[1]["content"][0]["text"]


def _get(db, cid) -> Clip:
    with Session(db) as s:
        clip = s.get(Clip, cid)
        assert clip is not None
        return clip


def _dj(db, cid) -> dict:
    dj = _get(db, cid).detection_json
    assert dj is not None
    return dj


def _history(db, cid) -> list:
    history = _get(db, cid).detection_history
    assert history is not None
    return history


def test_reanalyze_samples_a_40s_clip_at_2_fps(db, monkeypatch, tmp_path):
    cid, asked = _setup_reanalyze(db, monkeypatch, tmp_path, duration_s=40.0)
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: dict(_GOOD_RAW))
    assert detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON) is None
    assert asked["n"] == 80
    assert _dj(db, cid)["sampling"]["capped"] is False


def test_reanalyze_caps_a_long_clip_and_records_it(db, monkeypatch, tmp_path):
    cid, asked = _setup_reanalyze(db, monkeypatch, tmp_path, duration_s=100.0)
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: dict(_GOOD_RAW))
    detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON)
    assert asked["n"] == 80
    assert _dj(db, cid)["sampling"]["capped"] is True


def test_reanalyze_puts_the_note_and_adapter_in_the_messages(db, monkeypatch, tmp_path):
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path, transcript="[0:12.3–0:15.0] no way")
    vlm, seen = _capture_vlm(_GOOD_RAW)
    monkeypatch.setattr(detect, "call_vlm", vlm)
    detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON)
    system = seen["messages"][0]["content"]
    text = _user_text(seen["messages"])
    assert system.endswith(detect._REANALYZE_ADAPTER)
    assert seen["component"] == "reanalyze"
    assert detect._note_block(_NOTE) in text
    assert "Voice transcript (timestamped; the owner's note may point at a line here):" in text
    assert "Players said" not in text


def test_reanalyze_with_an_empty_note_sends_no_note_block(db, monkeypatch, tmp_path):
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path)
    vlm, seen = _capture_vlm(_GOOD_RAW)
    monkeypatch.setattr(detect, "call_vlm", vlm)
    detect.reanalyze_clip(cid, note="", request_id=7, settings=DGX_ON)
    assert "OWNER'S NOTE" not in _user_text(seen["messages"])
    dj = _dj(db, cid)
    assert dj["steered"] is False and dj["trigger"] == "reanalyze"


def test_reanalyze_success_keeps_the_old_verdict_in_history(db, monkeypatch, tmp_path):
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: dict(_GOOD_RAW))
    detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON)
    clip = _get(db, cid)
    history = _history(db, cid)
    assert len(history) == 1
    entry = history[0]
    assert entry["request_id"] == 7
    assert entry["detection_json"] == _OLD_VERDICT
    assert entry["title"] == "Old AI title" and entry["caption"] == "old caption"
    assert clip.title == _GOOD_RAW["title"] and clip.caption == _GOOD_RAW["caption"]
    dj = _dj(db, cid)
    assert dj["trigger"] == "reanalyze" and dj["steered"] is True
    assert dj["note"] == _NOTE and dj["request_id"] == 7
    assert dj["rescore"] == {"triggered": False, "skipped": "reanalyze"}
    # The adapter is part of the prompt, so the hash differs from the automatic one.
    _, bare_hash, _, _ = detect.load_prompt(DGX_ON, None)
    assert dj["prompt_version"] != bare_hash


def test_reanalyze_first_no_vision_changes_nothing_and_skips_gemini(db, monkeypatch, tmp_path):
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_no_vision"))
    monkeypatch.setattr(detect, "call_gemini_vlm", lambda *a, **k: pytest.fail("first 503 waits"))
    diag: dict = {}
    kind = detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON_GEMINI, diag=diag)
    assert kind == "dgx_no_vision" and diag["dgx_error"] == "dgx_no_vision"
    clip = _get(db, cid)
    assert clip.detection_json == _OLD_VERDICT
    assert clip.title == "Old AI title" and clip.caption == "old caption"
    assert clip.detection_next_retry_at is None and clip.detection_history is None


@pytest.mark.parametrize(
    ("kind", "prior"), [("dgx_no_vision", "dgx_no_vision"), ("dgx_unreachable", None)]
)
def test_reanalyze_falls_back_to_gemini_with_the_note(db, monkeypatch, tmp_path, kind, prior):
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_error(kind))
    seen: dict = {}

    def _gem(rendition, prompt, context, settings, diag=None, clip_id=None):
        seen.update(prompt=prompt, context=context)
        if diag is not None:
            diag["gemini_model"] = "gemini-3.7-flash"
        return {"confidence": 0.6, "title": "Ragdoll flight", "caption": "wheee"}

    monkeypatch.setattr(detect, "call_gemini_vlm", _gem)
    diag: dict = {}
    assert detect.reanalyze_clip(
        cid, note=_NOTE, request_id=7, prior_error=prior, settings=DGX_ON_GEMINI, diag=diag,
    ) is None
    assert detect._note_block(_NOTE) in seen["context"]
    assert seen["prompt"].endswith(detect._REANALYZE_ADAPTER)
    dj = _dj(db, cid)
    assert dj["provider"] == "gemini" and dj["sampling"] is None
    assert _get(db, cid).title == "Ragdoll flight"
    assert diag == {"dgx_error": kind, "provider": "gemini"}


def test_reanalyze_reports_its_stages_with_this_clips_frame_count(db, monkeypatch, tmp_path):
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path, duration_s=20.0)
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: dict(_GOOD_RAW))
    seen: list = []
    detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON,
                          progress=lambda stage, **info: seen.append((stage, info)))
    assert seen == [("sampling", {"frames": 40}), ("analyzing_dgx", {}), ("writing", {})]


def test_reanalyze_reports_gemini_only_when_it_is_called(db, monkeypatch, tmp_path):
    # The first 503 waits for the DGX, so no "Analyzing with Gemini…" flash.
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_no_vision"))
    seen: list = []
    detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON_GEMINI,
                          progress=lambda stage, **info: seen.append(stage))
    assert seen == ["sampling", "analyzing_dgx"]


def test_reanalyze_history_captures_a_title_patched_during_the_call(db, monkeypatch, tmp_path):
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path)

    def _vlm_with_a_concurrent_patch(*a, **k):
        with Session(db) as s:  # the web PATCH lands while the model is thinking
            clip = s.get(Clip, cid)
            assert clip is not None
            clip.title = "Hand-edited title"
            s.add(clip)
            s.commit()
        return dict(_GOOD_RAW)

    monkeypatch.setattr(detect, "call_vlm", _vlm_with_a_concurrent_patch)
    detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON)
    assert _history(db, cid)[0]["title"] == "Hand-edited title"


def test_reanalyze_dgx_and_gemini_both_failing_persists_nothing(db, monkeypatch, tmp_path):
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_unreachable"))

    def _gem_fail(*a, diag=None, **k):
        if diag is not None:
            diag["error"] = "gemini_error"

    monkeypatch.setattr(detect, "call_gemini_vlm", _gem_fail)
    diag: dict = {}
    kind = detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON_GEMINI, diag=diag)
    assert kind == "gemini:gemini_error" and diag["dgx_error"] == "dgx_unreachable"
    clip = _get(db, cid)
    assert clip.detection_json == _OLD_VERDICT and clip.detection_history is None
    assert clip.detection_attempted_at is None and clip.detection_next_retry_at is None


def test_reanalyze_trim_offset_tells_the_model_to_subtract(db, monkeypatch, tmp_path):
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path)
    vlm, seen = _capture_vlm(_GOOD_RAW)
    monkeypatch.setattr(detect, "call_vlm", vlm)
    detect.reanalyze_clip(cid, note=_NOTE, request_id=7, trim_offset_s=10.0, settings=DGX_ON)
    assert (
        "(Times in this note refer to the clip before it was trimmed; it now starts at the "
        "original's 10.0s, so subtract 10.0s.)"
    ) in _user_text(seen["messages"])
    assert _dj(db, cid)["trim_offset_s"] == 10.0


def test_reanalyze_without_a_rendition_persists_nothing(db, monkeypatch, tmp_path):
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path)
    with Session(db) as s:
        clip = s.get(Clip, cid)
        assert clip is not None
        clip.web_rendition_path = str(tmp_path / "missing.mp4")
        s.add(clip)
        s.commit()
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: pytest.fail("no model call"))
    assert detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON) == "no_rendition"
    assert _get(db, cid).detection_json == _OLD_VERDICT


def test_reanalyze_with_no_frames_persists_nothing(db, monkeypatch, tmp_path):
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [])
    assert detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON) == "no_frames"
    assert _get(db, cid).detection_json == _OLD_VERDICT


def test_reanalyze_no_frames_hands_ffmpegs_cause_to_the_request(db, monkeypatch, tmp_path):
    # The edit request's result keeps why sampling failed, like detect_clip's record.
    real_sampler = detect.sample_frames
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "sample_frames", real_sampler)
    monkeypatch.setattr(detect, "probe_duration", lambda p: 20.0)

    def _ffmpeg_fails(cmd, **k):
        raise detect.subprocess.CalledProcessError(1, cmd, stderr="r.mp4: moov atom not found\n")

    monkeypatch.setattr(detect.subprocess, "run", _ffmpeg_fails)
    diag: dict = {}
    kind = detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON, diag=diag)
    assert kind == "no_frames"
    assert diag["error_detail"]["stderr"] == "r.mp4: moov atom not found"
    assert diag["error_detail"]["returncode"] == 1
    assert _get(db, cid).detection_json == _OLD_VERDICT


def test_reanalyze_never_raises(db, monkeypatch, tmp_path):
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path)

    def _boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(detect, "call_vlm", _boom)
    assert detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON) == "exception"
    assert _get(db, cid).detection_json == _OLD_VERDICT


def test_build_messages_without_a_note_is_unchanged(tmp_path):
    frame = tmp_path / "f.jpg"
    frame.write_bytes(b"\xff\xd8\xff")
    text = detect.build_messages("sys", "ctx", [(frame, 1.0)], "[0:01.0–0:02.0] hi")[1]["content"][0]["text"]
    assert text == "ctx\n\nPlayers said (timestamped; weak context, may be unrelated banter):\n[0:01.0–0:02.0] hi"


def _poster_setup(db, monkeypatch, tmp_path):
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path)
    poster = tmp_path / "poster.jpg"
    poster.write_bytes(b"old poster")
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
        clip.thumbnail_path = str(poster)
        s.add(clip)
        s.commit()
    monkeypatch.setattr(
        detect, "cut_thumbnail", lambda rendition, dest, duration, at=None, timeout=0: dest.write_bytes(b"new poster")
    )
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: {**_GOOD_RAW, "best_frame_ts": 37.2})
    return cid, poster


def test_reanalyze_swaps_the_poster_in_after_the_verdict_commits(db, monkeypatch, tmp_path):
    cid, poster = _poster_setup(db, monkeypatch, tmp_path)
    s = DGX_ON.model_copy(update={"media_root": tmp_path})
    assert detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=s) is None
    assert poster.read_bytes() == b"new poster"
    assert list(tmp_path.glob("poster.jpg.*")) == []


def test_reanalyze_never_recuts_a_poster_outside_the_media_root(db, monkeypatch, tmp_path):
    cid, poster = _poster_setup(db, monkeypatch, tmp_path)
    s = DGX_ON.model_copy(update={"media_root": tmp_path / "scratch-media"})
    assert detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=s) is None
    assert poster.read_bytes() == b"old poster"
    assert list(tmp_path.glob("poster.jpg.*")) == []


def test_a_failed_reanalysis_persist_leaves_the_old_poster(db, monkeypatch, tmp_path):
    # "A failure persists NOTHING": the poster must not show the new moment while the
    # title and verdict stay old.
    cid, poster = _poster_setup(db, monkeypatch, tmp_path)

    def _boom(*a, **k):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(detect, "_persist", _boom)
    assert detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON) == "exception"
    assert poster.read_bytes() == b"old poster"
    assert list(tmp_path.glob("poster.jpg.*")) == []


# --- Failure detail beside the kind (errors.describe) ---------------------------
# The 2026-09-25 incident: clips 292-297 stored only `dgx_no_vision` +
# `gemini_error`, and the Gemini cause died with the container's logs.


def _server_error(code: int = 500, status: str = "INTERNAL", message: str = "Internal error encountered."):
    from google.genai import errors

    return errors.ServerError(code, {"error": {"code": code, "status": status, "message": message}})


def test_call_gemini_vlm_500_keeps_status_message_and_the_attempt(monkeypatch):
    client = _ChainGemClient({"gem-primary": _server_error(), "gem-secondary": _good_resp()})
    monkeypatch.setattr(detect, "_gemini_client", lambda s, k: client)
    diag: dict = {}

    assert detect.call_gemini_vlm(Path("/x.mp4"), "P", "C", _CHAIN, diag=diag) is None

    assert diag["error"] == "gemini_error"  # the kind stays exactly as it was
    assert diag["error_detail"]["status"] == 500
    assert diag["error_detail"]["code"] == "INTERNAL"
    assert "Internal error encountered." in diag["error_detail"]["message"]
    (attempt,) = diag["gemini_attempts"]
    assert (attempt["tier"], attempt["model"], attempt["status"]) == ("free", "gem-primary", 500)


def test_the_gemini_walk_lists_which_tier_and_model_got_which_status(monkeypatch):
    _tiers(
        monkeypatch,
        {"gem-primary": _overloaded(), "gem-secondary": _quota("gem-secondary")},
        {"gem-primary": _server_error()},
    )
    out, diag = _vlm()
    assert out is None and diag["error"] == "gemini_error"
    assert [(a["tier"], a["model"], a["status"]) for a in diag["gemini_attempts"]] == [
        ("free", "gem-primary", 503), ("free", "gem-secondary", 429), ("paid", "gem-primary", 500),
    ]


def test_a_walk_that_answers_still_records_the_attempts_it_passed(monkeypatch):
    _tiers(monkeypatch, {"gem-primary": _overloaded(), "gem-secondary": _good_resp()}, {})
    out, diag = _vlm()
    assert out == _GOOD_RAW and "error_detail" not in diag
    assert [(a["model"], a["status"]) for a in diag["gemini_attempts"]] == [("gem-primary", 503)]


def test_call_gemini_text_500_keeps_status_and_message(monkeypatch):
    client = _TextGemClient({"gem-primary": _server_error(), "gem-secondary": _good_resp()})
    monkeypatch.setattr(detect, "_gemini_client", lambda s, k: client)
    diag: dict = {}
    assert detect.call_gemini_text("S", "U", _CHAIN, diag, timeout_s=5) is None
    assert diag["error"] == "gemini_error" and diag["error_detail"]["status"] == 500
    assert diag["gemini_attempts"][0]["model"] == "gem-primary"


def test_call_vlm_router_503_keeps_the_routers_body(monkeypatch):
    import io

    monkeypatch.setattr(detect, "_cooldown_until", 0.0)

    def _open(req, timeout):
        if req.get_full_url().endswith("/v1/models"):
            return _FakeResp(_router_models(vision_loaded=False))
        raise detect.urllib.error.HTTPError(
            req.full_url, 503, "Service Unavailable", Message(),
            io.BytesIO(json.dumps({"error": {
                "message": "nothing serving auto-vision", "type": "router_error",
                "code": "no_capacity", "hint": "POST /v1/bringup {\"target\": \"flash-next\"}"}}).encode()),
        )

    monkeypatch.setattr(detect.urllib.request, "urlopen", _open)
    diag: dict = {}
    assert detect.call_vlm([], DGX_ROUTER, diag=diag) is None
    assert diag["error"] == "dgx_no_vision"
    assert diag["error_detail"]["status"] == 503
    assert diag["error_detail"]["code"] == "no_capacity"
    assert "/v1/bringup" in diag["error_detail"]["hint"]


def test_call_vlm_router_503_with_a_long_profile_list_is_still_no_vision(monkeypatch):
    # The router's hint names every profile that could serve the request, so a refusal
    # has no fixed size; a cut-off body loses its `code` and reads as a different failure.
    import io

    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    body = json.dumps({"error": {
        "message": "nothing serving auto-vision", "type": "router_error", "code": "no_capacity",
        "hint": {"profiles": [
            {"profile": f"vision-{i}", "bringup": {"method": "POST", "path": "/v1/bringup"}}
            for i in range(1000)]}}}).encode()
    assert len(body) > 64 * 1024

    def _open(req, timeout):
        if req.get_full_url().endswith("/v1/models"):
            return _FakeResp(_router_models(vision_loaded=False))
        raise detect.urllib.error.HTTPError(
            req.full_url, 503, "Service Unavailable", Message(), io.BytesIO(body))

    monkeypatch.setattr(detect.urllib.request, "urlopen", _open)
    diag: dict = {}
    assert detect.call_vlm([], DGX_ROUTER, diag=diag) is None
    assert diag["error"] == "dgx_no_vision"
    assert diag["error_detail"]["code"] == "no_capacity"
    assert len(diag["error_detail"]["hint"]) <= 500  # persisted detail stays short


@pytest.mark.parametrize(("status", "body"), [
    (429, b'{"error": {"message": "rate limited", "type": "requests", "code": "rate_limit"}}'),
    (502, b"<html>Bad Gateway</html>"),
    (503, b'{"error":"no vision model resident"}'),
], ids=["backend-429-passthrough", "proxy-502", "codeless-503"])
def test_call_vlm_unrecognized_refusals_are_retry_only(monkeypatch, status, body):
    # Only the router's own capacity codes may lead to Gemini; anything else retries on
    # the DGX only, because a backend 429 passes through the router unchanged.
    import io
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)

    def _open(req, timeout):
        if req.get_full_url().endswith("/v1/models"):
            return _FakeResp(_router_models(vision_loaded=True))
        raise detect.urllib.error.HTTPError(req.full_url, status, "x", Message(), io.BytesIO(body))

    monkeypatch.setattr(detect.urllib.request, "urlopen", _open)
    diag: dict = {}
    assert detect.call_vlm([], DGX_ROUTER, diag=diag) is None
    assert diag["error"] == "dgx_upstream_error"
    assert diag["error_detail"]["status"] == status


def test_call_vlm_router_post_timeout_is_retry_only_without_cooldown(monkeypatch):
    # The router may still be queueing us (a startup waiter), so a timeout is no outage.
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)

    def _open(req, timeout):
        if req.get_full_url().endswith("/v1/models"):
            return _FakeResp(_router_models(vision_loaded=True))
        raise TimeoutError("timed out")

    monkeypatch.setattr(detect.urllib.request, "urlopen", _open)
    diag: dict = {}
    assert detect.call_vlm([], DGX_ROUTER, diag=diag) is None
    assert diag["error"] == "dgx_upstream_error"
    import time as _t
    assert detect._cooldown_until <= _t.monotonic()


def test_a_dgx_cooldown_names_the_error_that_armed_it(monkeypatch):
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)

    def _raise(req, timeout):
        raise detect.urllib.error.URLError("connection refused")

    monkeypatch.setattr(detect.urllib.request, "urlopen", _raise)
    first: dict = {}
    assert detect.call_vlm([], DGX_ON, diag=first) is None
    assert first["error"] == "dgx_unreachable" and first["error_detail"]["type"] == "URLError"
    second: dict = {}
    assert detect.call_vlm([], DGX_ON, diag=second) is None
    assert second["error"] == "dgx_cooldown"
    assert "connection refused" in second["error_detail"]["armed_by"]["message"]


def test_detect_clip_persists_the_gemini_500_beside_both_kinds(db, monkeypatch, tmp_path):
    # The incident's shape: a second router 503 falls back, and Gemini 500s.
    cid = _setup_clip(db, monkeypatch, tmp_path)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
        clip.detection_json = {"error": "dgx_no_vision"}
        s.add(clip)
        s.commit()
    dgx_detail = {"type": "HTTPError", "status": 503, "body": "no vision model resident"}

    def _no_vision(*a, diag=None, **k):
        if diag is not None:
            diag.update(error="dgx_no_vision", error_detail=dgx_detail)

    monkeypatch.setattr(detect, "call_vlm", _no_vision)
    client = _ChainGemClient({"gem-primary": _server_error(), "gem-secondary": _good_resp()})
    monkeypatch.setattr(detect, "_gemini_client", lambda s, k: client)

    detect.detect_clip(cid, settings=DGX_ON_GEMINI.model_copy(update={"gemini_models": _CHAIN.gemini_models}))

    dj = _dj(db, cid)
    assert dj["error"] == "dgx_no_vision" and dj["fallback_error"] == "gemini_error"
    assert dj["error_detail"] == dgx_detail
    assert dj["fallback_error_detail"]["status"] == 500
    assert "Internal error encountered." in dj["fallback_error_detail"]["message"]
    assert dj["gemini_attempts"][0]["status"] == 500


def test_a_gemini_verdict_keeps_the_dgx_failure_as_fallback_reason_detail(db, monkeypatch, tmp_path):
    cid = _setup_clip(db, monkeypatch, tmp_path)

    def _unreachable(*a, diag=None, **k):
        if diag is not None:
            diag.update(error="dgx_unreachable", error_detail={"type": "URLError", "message": "refused"})

    monkeypatch.setattr(detect, "call_vlm", _unreachable)
    monkeypatch.setattr(detect, "call_gemini_vlm", _gemini_returns({"confidence": 0.6, "title": "X"}))
    detect.detect_clip(cid, settings=DGX_ON_GEMINI)
    dj = _dj(db, cid)
    assert "error" not in dj and "error_detail" not in dj  # still a verdict, not a degrade
    assert dj["fallback_reason"] == "dgx_unreachable"
    assert dj["fallback_reason_detail"]["message"] == "refused"


def test_detect_clip_no_frames_persists_ffmpegs_stderr(db, monkeypatch, tmp_path):
    rendition = tmp_path / "r.mp4"
    rendition.write_bytes(b"not really an mp4")
    cid = _add_clip(db, rendition=str(rendition), duration_s=20.0)
    monkeypatch.setattr(detect, "probe_duration", lambda p: 20.0)

    def _ffmpeg_fails(cmd, **k):
        raise detect.subprocess.CalledProcessError(1, cmd, stderr="r.mp4: moov atom not found\n")

    monkeypatch.setattr(detect.subprocess, "run", _ffmpeg_fails)
    detect.detect_clip(cid, settings=DGX_ON)
    dj = _dj(db, cid)
    assert dj["error"] == "no_frames"
    assert dj["error_detail"]["stderr"] == "r.mp4: moov atom not found"
    assert dj["error_detail"]["returncode"] == 1


def test_detect_clip_last_resort_exception_persists_its_cause(db, monkeypatch, tmp_path):
    cid = _setup_clip(db, monkeypatch, tmp_path)

    def _boom(*a, **k):
        raise KeyError("roster")

    monkeypatch.setattr(detect, "build_messages", _boom)
    detect.detect_clip(cid, settings=DGX_ON)
    assert _dj(db, cid) == {
        "error": "exception", "error_detail": {"type": "KeyError", "message": "'roster'"},
    }


def test_maybe_rescore_keeps_the_pass2_dgx_failure_detail(monkeypatch, tmp_path):
    frame = tmp_path / "d.jpg"
    frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames_dense", lambda *a, **k: [(frame, 1.0)])

    def _http_error(*a, diag=None, **k):
        if diag is not None:
            diag.update(error="dgx_http_error", error_detail={"type": "HTTPError", "status": 500})

    monkeypatch.setattr(detect, "call_vlm", _http_error)
    pass1 = detect.validate_verdict({**_GOOD_RAW, "auto_post": False, "confidence": 0.2})
    settings = DGX_ON.model_copy(update={"detect_rescore_threshold": 0.5, "detect_rescore_frames": 12})
    _v, _raw, meta = detect.maybe_rescore(
        pass1, {}, rendition=frame, duration_s=20.0, prompt="P", context="C",
        transcript=None, settings=settings,
    )
    assert meta["error"] == "dgx_http_error" and meta["error_detail"]["status"] == 500


def test_reanalyze_failure_hands_the_cause_to_the_caller(db, monkeypatch, tmp_path):
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path)

    def _unreachable(*a, diag=None, **k):
        if diag is not None:
            diag.update(error="dgx_unreachable", error_detail={"type": "URLError"})

    def _gem_500(*a, diag=None, **k):
        if diag is not None:
            diag.update(error="gemini_error", error_detail={"type": "ServerError", "status": 500},
                        gemini_attempts=[{"tier": "free", "model": "m", "status": 500}])

    monkeypatch.setattr(detect, "call_vlm", _unreachable)
    monkeypatch.setattr(detect, "call_gemini_vlm", _gem_500)
    diag: dict = {}
    kind = detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON_GEMINI, diag=diag)
    assert kind == "gemini:gemini_error"
    assert diag["dgx_error"] == "dgx_unreachable"
    assert diag["error_detail"] == {"type": "URLError"}
    assert diag["fallback_error_detail"]["status"] == 500
    assert diag["gemini_attempts"] == [{"tier": "free", "model": "m", "status": 500}]
    assert _dj(db, cid) == _OLD_VERDICT  # still persists nothing


def test_reanalyze_exception_hands_its_cause_to_the_caller(db, monkeypatch, tmp_path):
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path)

    def _boom(*a, **k):
        raise ValueError("bad frame list")

    monkeypatch.setattr(detect, "build_messages", _boom)
    diag: dict = {}
    assert detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON, diag=diag) == "exception"
    assert diag["error_detail"] == {"type": "ValueError", "message": "bad frame list"}


# --- RG bring-up warm-up and lane provenance (rg-serving) ---------------------

DGX_RG = Settings(
    detect_enabled=True, dgx_base_url="http://dgx.test:8444", dgx_retry_attempts=1,
    dgx_model="auto-vision", rg_bringup_enabled=True,
)


def _vlm_with_lane(result: dict, lane: str):
    """A call_vlm stub that answers `result` and notes `lane`, as a router 200 would."""
    def _f(messages, settings, diag=None, **k):
        if diag is not None:
            diag["lane"] = lane
        return dict(result)
    return _f


def test_detect_clip_fires_one_real_warmup_that_never_raises_into_it(db, monkeypatch, tmp_path):
    from squadcam_backend import rg_bringup
    monkeypatch.setattr(rg_bringup, "_next_warmup_at", 0.0)
    monkeypatch.setattr(rg_bringup, "_in_flight", False)
    frame = tmp_path / "f_01.jpg"
    frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "transcribe", lambda *a, **k: None)
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: None)
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: dict(_GOOD_RAW))
    bringups: list = []
    def _open(req, timeout):
        assert req.get_full_url() == "http://dgx.test:8444/v1/bringup"
        bringups.append(req)
        raise detect.urllib.error.URLError("endpoint down")
    monkeypatch.setattr(rg_bringup.urllib.request, "urlopen", _open)
    real = rg_bringup.warmup
    threads: list = []
    def _warmup_and_join(settings):
        thread = real(settings)
        threads.append(thread)
        if thread is not None:
            thread.join(5)
        return thread
    monkeypatch.setattr(rg_bringup, "warmup", _warmup_and_join)
    cid = _add_clip(db, rendition=str(frame))
    detect.detect_clip(cid, settings=DGX_RG)
    assert len(threads) == 1 and len(bringups) == 1
    assert _dj(db, cid)["confidence"] == 0.72  # the failed warm-up didn't touch the verdict


def test_detect_clip_skips_warmup_without_a_rendition(db, monkeypatch):
    from squadcam_backend import rg_bringup
    monkeypatch.setattr(rg_bringup, "warmup", lambda s: pytest.fail("no warm-up for no_rendition"))
    cid = _add_clip(db, rendition="/does/not/exist.mp4")
    detect.detect_clip(cid, settings=DGX_RG)
    assert _dj(db, cid)["error"] == "no_rendition"


def test_call_vlm_records_the_router_lane(monkeypatch):
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    def _open(req, timeout):
        if req.get_full_url().endswith("/v1/models"):
            return _FakeResp(_router_models(vision_loaded=True))
        return _FakeResp(_chat(json.dumps(_GOOD_RAW)),
                         headers={"X-Router-Model": "rg:flash-next-gh200", "X-Router-Lane": "rg"})
    monkeypatch.setattr(detect.urllib.request, "urlopen", _open)
    diag: dict = {}
    assert detect.call_vlm([], DGX_ROUTER, diag=diag) == _GOOD_RAW
    assert diag["lane"] == "rg" and diag["model"] == "rg:flash-next-gh200"


def test_call_vlm_without_a_lane_header_records_none(monkeypatch):
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    monkeypatch.setattr(detect.urllib.request, "urlopen",
                        _urlopen_router(_router_models(vision_loaded=True)))
    diag: dict = {}
    detect.call_vlm([], DGX_ROUTER, diag=diag)
    assert "lane" not in diag


def test_detect_clip_copies_lane_into_detection_json(db, monkeypatch, tmp_path):
    frame = tmp_path / "f_01.jpg"
    frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "transcribe", lambda *a, **k: None)
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: None)
    monkeypatch.setattr(detect, "call_vlm", _vlm_with_lane(_GOOD_RAW, "dgx-retry"))
    cid = _add_clip(db, rendition=str(frame))
    detect.detect_clip(cid, settings=DGX_ON)
    assert _dj(db, cid)["lane"] == "dgx-retry"


def test_reanalyze_copies_lane_into_detection_json(db, monkeypatch, tmp_path):
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _vlm_with_lane(_GOOD_RAW, "rg"))
    assert detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON) is None
    assert _dj(db, cid)["lane"] == "rg"


def test_maybe_rescore_records_pass2_lane(monkeypatch):
    hi = {"confidence": 0.8, "auto_post": True, "title": "Clutch"}
    _, _, meta = _rescore(monkeypatch, _v(confidence=0.3), vlm=_vlm_with_lane(hi, "rg"))
    assert meta["pass2_lane"] == "rg" and meta["promoted"] is True


# --- HUD facts (hud-event-timeline 2.4) ----------------------------------------

_HUD = {"version": 1, "events": [
    {"t": 16.5, "kind": "kill", "reader": "ocr", "killer": "WolfRlnner", "victim": "Wildwoods04",
     "owner_killer": True, "owner_victim": False, "owner_tag": "WolfRunner",
     "icon_class": "sniper", "icon_reader": "vlm", "pre_existing": False},
]}
_FACT_LINE = "- 16.5s: kill feed, the owner (WolfRunner) killed Wildwoods04"


def test_detect_clip_puts_the_hud_facts_in_the_context_rescore_reuses(db, monkeypatch, tmp_path):
    cid = _setup_clip(db, monkeypatch, tmp_path)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
        clip.hud_events_json = _HUD
        s.add(clip)
        s.commit()
    vlm, seen = _capture_vlm({**_GOOD_RAW, "confidence": 0.3})
    monkeypatch.setattr(detect, "call_vlm", vlm)
    rescore: dict = {}

    def _rescore(verdict, raw, **kw):
        rescore.update(kw)
        return verdict, raw, {"triggered": False}

    monkeypatch.setattr(detect, "maybe_rescore", _rescore)
    detect.detect_clip(cid, settings=DGX_ON)
    text = _user_text(seen["messages"])
    assert "HUD events (read from the screen" in text and _FACT_LINE in text
    assert "Absence is not evidence" in text
    assert _FACT_LINE in rescore["context"]


def test_detect_clip_without_a_hud_record_sends_no_facts(db, monkeypatch, tmp_path):
    cid = _setup_clip(db, monkeypatch, tmp_path)
    vlm, seen = _capture_vlm(_GOOD_RAW)
    monkeypatch.setattr(detect, "call_vlm", vlm)
    detect.detect_clip(cid, settings=DGX_ON)
    assert "HUD events" not in _user_text(seen["messages"])


def _gemini_spy():
    seen: dict = {}

    def _f(rendition, prompt, context, settings, *, diag=None, clip_id=None):
        seen["context"] = context
        return {"confidence": 0.6, "title": "G"}

    return _f, seen


def test_the_gemini_fallback_gets_the_hud_facts_as_its_context_suffix(db, monkeypatch, tmp_path):
    cid = _setup_clip(db, monkeypatch, tmp_path)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
        clip.hud_events_json = _HUD
        s.add(clip)
        s.commit()
    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_unreachable"))
    gem, seen = _gemini_spy()
    monkeypatch.setattr(detect, "call_gemini_vlm", gem)
    detect.detect_clip(cid, settings=DGX_ON_GEMINI)
    assert _FACT_LINE in seen["context"]
    assert seen["context"].index("Roster") < seen["context"].index("HUD events")


def test_reanalyze_puts_the_hud_facts_in_the_messages_and_the_gemini_suffix(db, monkeypatch, tmp_path):
    cid, _ = _setup_reanalyze(db, monkeypatch, tmp_path)
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
        clip.hud_events_json = _HUD
        s.add(clip)
        s.commit()
    vlm, seen = _capture_vlm(_GOOD_RAW)
    monkeypatch.setattr(detect, "call_vlm", vlm)
    detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=DGX_ON)
    assert _FACT_LINE in _user_text(seen["messages"])

    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_unreachable"))
    gem, gseen = _gemini_spy()
    monkeypatch.setattr(detect, "call_gemini_vlm", gem)
    detect.reanalyze_clip(cid, note=_NOTE, request_id=8, settings=DGX_ON_GEMINI)
    context = gseen["context"]
    assert detect._note_block(_NOTE) in context and _FACT_LINE in context
    assert context.index("OWNER'S NOTE") < context.index("HUD events")


def test_a_caller_bounded_post_timeout_does_not_arm_the_cooldown(monkeypatch):
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    monkeypatch.setattr(detect, "_probe_dgx", lambda base, timeout: None)
    seen: dict = {}

    def _urlopen(req, timeout=None):
        seen["timeout"] = timeout
        raise TimeoutError("timed out")

    monkeypatch.setattr(detect.urllib.request, "urlopen", _urlopen)
    diag: dict = {}
    assert detect.call_vlm([], DGX_ON, diag, retry=False, timeout_s=12.0) is None
    assert seen["timeout"] == 12.0
    assert diag["error"] == "dgx_timeout"
    assert detect._cooldown_until == 0.0
    # Without a caller bound the same timeout is an outage and arms the cooldown.
    assert detect.call_vlm([], DGX_ON, {}, retry=False) is None
    assert detect._cooldown_until > 0.0


# --- the edit adapter's story proposal (auto-editor Phase 2) -------------------------

PROPOSALS_ON = Settings(
    detect_enabled=True, dgx_base_url="http://dgx.test", dgx_retry_attempts=1,
    dgx_model="qwen3.8-27b-vl", slack_dm_on_ready=False, auto_edit_proposals=True, auto_edit_enabled=True,
)
PROPOSALS_ON_GEMINI = Settings(
    detect_enabled=True, dgx_base_url="http://dgx.test", dgx_retry_attempts=1,
    gemini_api_key="test-key", auto_edit_proposals=True, auto_edit_enabled=True,
)
_ADAPTER_HEADING = "## Edit — where the clip's story starts and ends"
# 307's junk at 2 fps: down, black, deploy, black flash.
_EVENTS_307: list[dict] = [
    {"t": 4.0, "t_end": 7.5, "kind": "down"}, {"t": 9.5, "t_end": 10.5, "kind": "black"},
    {"t": 11.0, "t_end": 15.5, "kind": "deploy"}, {"t": 16.0, "t_end": 16.0, "kind": "black"},
]
_HUD_307 = {"version": 1, "fps": 2.0, "events": _EVENTS_307}
_EDIT_RAW = {**_GOOD_RAW, "best_frame_ts": 38.9, "story": "parachutes onto B, quad kill",
             "story_type": "justifying_play", "keep_start": 15.6, "keep_end": 45.4,
             "edit_confidence": "sure"}


def test_edit_adapter_needs_the_auto_editor_on_too():
    # Proposals alone offer nothing (auto_edit's stage skips "disabled"), so the
    # adapter's token budget and truncation retry must not run.
    assert detect.edit_adapter_on(PROPOSALS_ON, "Battlefield 6")
    assert not detect.edit_adapter_on(
        PROPOSALS_ON.model_copy(update={"auto_edit_enabled": False}), "Battlefield 6")
    # Proposals default on (D8), so enabling the stage alone asks for them.
    assert detect.edit_adapter_on(Settings(auto_edit_enabled=True), "Battlefield 6")


def test_load_prompt_appends_the_edit_adapter_only_for_registry_games_with_the_flag():
    on, on_hash, _, _ = detect.load_prompt(PROPOSALS_ON, "Battlefield 6")
    off, off_hash, _, _ = detect.load_prompt(DGX_ON, "Battlefield 6")
    assert _ADAPTER_HEADING in on and "HUD events block" in on
    assert _ADAPTER_HEADING not in off
    assert on_hash != off_hash  # the hash covers the adapter
    assert _ADAPTER_HEADING not in detect.load_prompt(PROPOSALS_ON, "PEAK")[0]  # no registry
    assert _ADAPTER_HEADING not in detect.load_prompt(PROPOSALS_ON, None)[0]
    bare, bare_hash, _, _ = detect.load_prompt(PROPOSALS_ON, "Battlefield 6", edit_adapter=False)
    assert bare == off and bare_hash == off_hash


def test_build_vlm_payload_takes_an_explicit_max_tokens():
    assert detect.build_vlm_payload([], "m", DGX_ON)["max_tokens"] == DGX_ON.detect_max_tokens
    assert detect.build_vlm_payload([], "m", DGX_ON, 6144)["max_tokens"] == 6144


def test_call_vlm_posts_the_explicit_max_tokens_and_otherwise_the_setting(monkeypatch):
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    monkeypatch.setattr(detect, "_probe_dgx", lambda base, timeout: None)
    posted: list[int] = []

    def _urlopen(req, timeout=None):
        posted.append(json.loads(req.data)["max_tokens"])
        return _FakeResp(_chat_full(json.dumps(_GOOD_RAW), "stop"))

    monkeypatch.setattr(detect.urllib.request, "urlopen", _urlopen)
    detect.call_vlm([], DGX_ON, max_tokens=detect.EDIT_MAX_TOKENS)
    detect.call_vlm([], DGX_ON)
    assert posted == [10240, DGX_ON.detect_max_tokens]


def _bf6_clip(db, monkeypatch, tmp_path, **kw) -> int:
    from squadcam_backend.models import Game

    with Session(db) as s:
        s.add(Game(name="Battlefield 6"))
        s.commit()
    frame = tmp_path / "f_01.jpg"
    frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "transcribe", lambda *a, **k: None)
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: None)
    return _add_clip(db, rendition=str(frame), duration_s=45.4, game_id=1,
                     hud_events_json=_HUD_307, **kw)


def _vlm_script(*answers):
    """A call_vlm stub answering in turn: a dict is a verdict, a str a degrade kind
    (with finish_reason=length for truncated_json). Records each call."""
    calls: list[dict] = []
    queue = list(answers)

    def _f(messages, settings, diag=None, **k):
        calls.append({"system": messages[0]["content"], "user": messages[1]["content"][0]["text"],
                      **k})
        answer = queue.pop(0)
        if isinstance(answer, str):
            if diag is not None:
                diag.update(error=answer, content_chars=9000,
                            **({"finish_reason": "length"} if answer == "truncated_json" else {}))
            return None
        if diag is not None:
            diag.update(finish_reason="stop", content_chars=900)
        return dict(answer)

    return _f, calls


def test_the_adapterd_call_alone_passes_10240_and_the_proposal_is_snapped(db, monkeypatch, tmp_path):
    cid = _bf6_clip(db, monkeypatch, tmp_path)
    vlm, calls = _vlm_script(_EDIT_RAW)
    monkeypatch.setattr(detect, "call_vlm", vlm)
    detect.detect_clip(cid, settings=PROPOSALS_ON)
    assert len(calls) == 1
    assert calls[0]["max_tokens"] == detect.EDIT_MAX_TOKENS
    assert _ADAPTER_HEADING in calls[0]["system"]
    assert "Clip length: 45.4s." in calls[0]["user"]
    dj = _dj(db, cid)
    assert dj["edit_proposal"] == {
        "story": "parachutes onto B, quad kill", "story_type": "justifying_play",
        "keep_start": 15.5,  # 15.6 snapped onto the deploy screen's end
        "keep_end": 45.4, "edit_confidence": "sure",
    }
    assert "proposal_retry" not in dj


def test_without_the_flag_the_verdict_call_keeps_the_setting(db, monkeypatch, tmp_path):
    cid = _bf6_clip(db, monkeypatch, tmp_path)
    vlm, calls = _vlm_script(_GOOD_RAW)
    monkeypatch.setattr(detect, "call_vlm", vlm)
    detect.detect_clip(cid, settings=DGX_ON)
    assert calls[0].get("max_tokens") is None
    assert _ADAPTER_HEADING not in calls[0]["system"]
    assert "Clip length" not in calls[0]["user"]
    assert "edit_proposal" not in _dj(db, cid)


def test_a_truncated_adapterd_answer_retries_once_on_the_dgx_without_it(db, monkeypatch, tmp_path):
    cid = _bf6_clip(db, monkeypatch, tmp_path)
    vlm, calls = _vlm_script("truncated_json", _GOOD_RAW)
    monkeypatch.setattr(detect, "call_vlm", vlm)
    monkeypatch.setattr(detect, "call_gemini_vlm", lambda *a, **k: pytest.fail("no Gemini"))
    detect.detect_clip(cid, settings=PROPOSALS_ON_GEMINI)
    assert len(calls) == 2
    assert _ADAPTER_HEADING in calls[0]["system"] and _ADAPTER_HEADING not in calls[1]["system"]
    assert calls[1].get("max_tokens") is None
    dj = _dj(db, cid)
    assert dj["proposal_retry"]["error"] == "truncated_json"
    assert dj["proposal_retry"]["finish_reason"] == "length"
    assert dj["proposal_retry"]["outcome"] == "verdict"
    assert dj["prompt_version"] == detect.load_prompt(
        PROPOSALS_ON, "Battlefield 6", edit_adapter=False)[1]
    assert dj["finish_reason"] == "stop"  # the retry's own diag
    assert "error" not in dj and "edit_proposal" not in dj


def test_a_retry_that_also_truncates_degrades_without_gemini(db, monkeypatch, tmp_path):
    cid = _bf6_clip(db, monkeypatch, tmp_path)
    vlm, calls = _vlm_script("truncated_json", "truncated_json")
    monkeypatch.setattr(detect, "call_vlm", vlm)
    monkeypatch.setattr(detect, "call_gemini_vlm", lambda *a, **k: pytest.fail("no Gemini"))
    detect.detect_clip(cid, settings=PROPOSALS_ON_GEMINI)
    assert len(calls) == 2
    dj = _dj(db, cid)
    assert dj["error"] == "truncated_json"
    assert dj["proposal_retry"]["outcome"] == "truncated_json"


def test_a_truncated_answer_without_the_adapter_is_not_retried(db, monkeypatch, tmp_path):
    cid = _bf6_clip(db, monkeypatch, tmp_path)
    vlm, calls = _vlm_script("truncated_json")
    monkeypatch.setattr(detect, "call_vlm", vlm)
    detect.detect_clip(cid, settings=DGX_ON)
    assert len(calls) == 1
    assert "proposal_retry" not in _dj(db, cid)


def test_the_gemini_fallback_keeps_the_edit_keys(db, monkeypatch, tmp_path):
    cid = _bf6_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_error("dgx_unreachable"))
    seen: dict = {}

    def _gem(rendition, prompt, context, settings, *, diag=None, clip_id=None):
        seen.update(prompt=prompt, context=context)
        return dict(_EDIT_RAW)

    monkeypatch.setattr(detect, "call_gemini_vlm", _gem)
    detect.detect_clip(cid, settings=PROPOSALS_ON_GEMINI)
    assert _ADAPTER_HEADING in seen["prompt"]
    assert "Clip length: 45.4s." in seen["context"]
    dj = _dj(db, cid)
    assert dj["provider"] == "gemini"
    assert dj["edit_proposal"]["keep_start"] == 15.5


def test_normalize_edit_proposal_never_snaps_to_a_banner():
    # 294's LAST SQUAD MEMBER ALIVE banner at 39.5-41.5 s is the stakes, not a boundary.
    events = [{"t": 39.5, "t_end": 41.5, "kind": "banner", "text": "LAST SQUAD MEMBER ALIVE"},
              {"t": 43.0, "kind": "kill"}]
    p = not_none(detect.normalize_edit_proposal(
        {"keep_start": 39.2, "keep_end": 42.4}, events, 45.0))
    assert p["keep_start"] == 39.2  # 0.3 s from the banner's start: left alone
    assert p["keep_end"] == 43.0  # the kill line still anchors


def test_normalize_edit_proposal_bounds_snaps_and_clamps():
    events = _EVENTS_307
    long_story = "x" * 500
    p = not_none(detect.normalize_edit_proposal(
        {"story": long_story, "story_type": "epic", "keep_start": 9.2, "keep_end": 60,
         "edit_confidence": "maybe"}, events, 45.4))
    assert len(p["story"]) == 200
    assert p["story_type"] is None and p["edit_confidence"] is None
    assert p["keep_start"] == 9.5  # within 1 s of the black screen's start
    assert p["keep_end"] == 45.4  # clamped to the clip
    far = not_none(detect.normalize_edit_proposal({"keep_start": 13.0}, events, 45.4))
    assert far["keep_start"] == 13.0  # no event within 1 s
    assert far["keep_end"] is None
    assert detect.normalize_edit_proposal({"keep_start": "soon"}, None, None) == {
        "story": "", "story_type": None, "keep_start": None, "keep_end": None,
        "edit_confidence": None}
    assert detect.normalize_edit_proposal(_GOOD_RAW) is None
    assert "edit_proposal" not in detect.validate_verdict(_GOOD_RAW)
    assert detect.validate_verdict(_EDIT_RAW)["edit_proposal"]["keep_start"] == 15.6


def test_the_note_line_maps_copy_and_trim_times_onto_the_analysed_clip():
    # A trim alone: the note's times are pre-trim (unchanged wording).
    assert detect.note_with_offsets("ragdoll at 0:37", 10.0, None).endswith(
        "it now starts at the original's 10.0s, so subtract 10.0s.)")
    # A live copy alone: the analysis reads the whole source, so add the head cut.
    assert detect.note_with_offsets("ragdoll at 0:05", None, 10.8).endswith(
        "you see the whole original, so add 10.8s.)")
    # Both: "keep 10–18s" on a 16 s head cut trimmed at 26 s nets −10 s.
    assert detect.note_with_offsets("keep 10–18s", 26.0, 16.0).endswith(
        "the clip now starts at the original's 26.0s, so subtract 10.0s.)")
    assert detect.note_with_offsets("keep it", 16.0, 16.0) == "keep it"
    assert detect.note_with_offsets("", 10.0, 5.0) == ""


def test_validate_verdict_keeps_the_verdict_when_edit_keys_are_malformed():
    # An unhashable story_type (a list) used to raise TypeError on the frozenset
    # membership test and throw away the whole verdict.
    raw = {**_GOOD_RAW, "story_type": [], "edit_confidence": {}, "keep_start": [1]}
    v = detect.validate_verdict(raw)
    assert v["title"] == detect.validate_verdict(_GOOD_RAW)["title"]
    p = v["edit_proposal"]
    assert p["story_type"] is None and p["edit_confidence"] is None
    assert p["keep_start"] is None


def _live_copy_clip(db, tmp_path, settings, **kw) -> int:
    """A READY clip served from an edited copy that keeps 10–30 s of a 40 s source."""
    cid = _add_clip(db, rendition="/placeholder.mp4", duration_s=40.0,
                    thumbnail_path=str(settings.thumbnails_dir / "t.jpg"), **kw)
    copy = settings.edited_dir / f"{cid}.mp4"
    with Session(db) as s:
        clip = not_none(s.get(Clip, cid))
        clip.web_rendition_path = str(copy)
        clip.edit_json = {"version": 1, "mode": "auto", "keep_start": 10.0, "keep_end": 30.0,
                          "copy_path": str(copy)}
        s.add(clip)
        s.commit()
    settings.renditions_dir.mkdir(parents=True, exist_ok=True)
    (settings.renditions_dir / f"{cid}.mp4").write_bytes(b"\x00")
    return cid


@pytest.mark.parametrize(("best", "recut"), [(5.0, False), (35.0, False), (12.5, True)])
def test_detect_clip_recuts_a_live_copys_poster_only_inside_the_kept_span(
        db, monkeypatch, tmp_path, best, recut):
    # The served video is the copy, so a peak outside [keep_start, keep_end] is a frame
    # it doesn't have: keep the poster.
    s = DGX_ON.model_copy(update={"media_root": tmp_path / "media"})
    frame = tmp_path / "f_01.jpg"; frame.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(detect, "sample_frames", lambda *a, **k: [(frame, 1.0)])
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: {**_GOOD_RAW, "best_frame_ts": best})
    calls = []
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: calls.append(k.get("at")))
    cid = _live_copy_clip(db, tmp_path, s)
    detect.detect_clip(cid, settings=s)
    assert calls == ([best] if recut else [])
    assert ("thumbnail_refined_ts" in _dj(db, cid)) is recut


@pytest.mark.parametrize(("best", "recut"), [(5.0, False), (12.5, True)])
def test_reanalyze_recuts_a_live_copys_poster_only_inside_the_kept_span(
        db, monkeypatch, tmp_path, best, recut):
    s = DGX_ON.model_copy(update={"media_root": tmp_path / "media"})
    _setup_reanalyze(db, monkeypatch, tmp_path)
    calls = []
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: calls.append(k.get("at")))
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: {**_GOOD_RAW, "best_frame_ts": best})
    cid = _live_copy_clip(db, tmp_path, s, detection_json=dict(_OLD_VERDICT))
    assert detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=s) is None
    assert calls == ([best] if recut else [])


def test_sample_frames_dense_logs_and_counts_dropped_frames_in_rescore_meta(
    monkeypatch, tmp_path, caplog
):
    monkeypatch.setattr(detect, "audio_peak_times", lambda *a, **k: [5.0, 10.0])

    def fake_run(cmd, **kwargs):
        out = Path(cmd[-1])
        # Drop the very first seek (writes no file); write the remaining frames.
        if not out.name.endswith("d_00.jpg"):
            out.write_bytes(b"\xff\xd8\xff")
        return detect.subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(detect.subprocess, "run", fake_run)
    monkeypatch.setattr(detect, "build_messages", lambda *a, **k: [])
    monkeypatch.setattr(
        detect, "call_vlm", lambda *a, **k: {"confidence": 0.8, "auto_post": True}
    )

    with caplog.at_level("WARNING"):
        _v2, _raw, meta = detect.maybe_rescore(
            _v(confidence=0.3),
            {"confidence": 0.3},
            rendition=tmp_path / "x.mp4",
            duration_s=20.0,
            prompt="P",
            context="C",
            transcript=None,
            settings=RESCORE_ON,
        )

    assert meta["dropped"] == 1
    assert meta["extracted"] >= 1
    assert any("wrote no frame" in r.getMessage() for r in caplog.records)


# --- verdict response_format: the json_schema the DGX decodes against ---------

_PORTABLE_KEYWORDS = {"type", "properties", "required", "items", "additionalProperties", "enum"}


def _prompt_keys(name: str) -> list[str]:
    """The `- "key":` bullets a bundled prompt asks the model to answer with, in order."""
    import re

    text = (detect._PROMPTS_DIR / name).read_text(encoding="utf-8")
    return re.findall(r'^- "([a-z_]+)":', text, flags=re.MULTILINE)


def _schema(edit_adapter: bool) -> dict:
    fmt = detect.verdict_response_format(edit_adapter=edit_adapter)
    assert fmt["type"] == "json_schema"
    assert fmt["json_schema"]["name"] == "verdict" and fmt["json_schema"]["strict"] is True
    return fmt["json_schema"]["schema"]


def _walk(node):
    yield node
    for child in (node.get("properties") or {}).values():
        yield from _walk(child)
    if isinstance(node.get("items"), dict):
        yield from _walk(node["items"])


def test_verdict_schema_requires_the_keys_validate_verdict_returns_but_best_frame_ts():
    # validate_verdict reads None for an absent best_frame_ts, so it stays optional.
    returned = set(detect.validate_verdict({}))
    assert set(_schema(False)["required"]) == returned - {"best_frame_ts"}
    assert returned <= set(_schema(False)["properties"])


@pytest.mark.parametrize("prompt", ["battlefield-6.md", "detect.md"])
def test_verdict_schema_offers_every_key_the_prompt_asks_for_in_its_order(prompt):
    keys = _prompt_keys(prompt)
    props = list(_schema(False)["properties"])
    assert [k for k in props if k in keys] == keys  # constrained decoders emit in schema order


def test_the_adapter_schema_requires_the_edit_keys_after_the_verdict_keys():
    keys = _prompt_keys("edit-adapter.md")
    assert keys == list(detect._EDIT_KEYS)
    base, adapter = _schema(False), _schema(True)
    assert list(adapter["properties"]) == [*base["properties"], *keys]
    assert adapter["required"] == [*base["required"], *keys]
    assert not set(keys) & set(base["properties"])  # a bare prompt can't be steered into a proposal
    assert set(adapter["properties"]["story_type"]["enum"]) == detect._STORY_TYPES


def test_noticed_is_offered_but_never_required():
    # battlefield-6.md's scratchpad; detect.md doesn't ask for it.
    for adapter in (False, True):
        schema = _schema(adapter)
        assert next(iter(schema["properties"])) == "noticed"
        assert "noticed" not in schema["required"]


@pytest.mark.parametrize("adapter", [False, True])
def test_verdict_schema_uses_only_portable_keywords_and_closes_every_object(adapter):
    for node in _walk(_schema(adapter)):
        assert set(node) <= _PORTABLE_KEYWORDS, set(node) - _PORTABLE_KEYWORDS
        if node.get("type") == "object":
            assert node["additionalProperties"] is False


def _violations(value, schema: dict, path: str = "$") -> list[str]:
    """A validator for exactly the keywords the verdict schema may use (jsonschema isn't a
    dependency): type, properties, required, items, additionalProperties, enum."""
    kinds = {"object": dict, "array": list, "string": str, "boolean": bool}
    t = schema.get("type")
    if t == "number":
        ok = isinstance(value, int | float) and not isinstance(value, bool)
    else:
        ok = t is None or isinstance(value, kinds[t])
    if not ok:
        return [f"{path}: not {t}"]
    out = [f"{path}: {value!r} not in enum"] if "enum" in schema and value not in schema["enum"] else []
    if t == "object":
        props = schema.get("properties", {})
        out += [f"{path}.{k}: missing" for k in schema.get("required", []) if k not in value]
        if schema.get("additionalProperties") is False:
            out += [f"{path}.{k}: not allowed" for k in value if k not in props]
        for k, sub_schema in props.items():
            if k in value:
                out += _violations(value[k], sub_schema, f"{path}.{k}")
    if t == "array" and "items" in schema:
        for i, item in enumerate(value):
            out += _violations(item, schema["items"], f"{path}[{i}]")
    return out


_SCHEMA_ANSWER = {
    "noticed": ["~35s DOUBLE KILL"], "title": "t", "auto_post": True, "confidence": 0.8,
    "reason": "r", "caption": "c", "tags": ["x"],
    "segments": [{"start": 1.0, "end": 2.0, "text": "s"}], "best_frame_ts": 1.0,
}


@pytest.mark.parametrize("adapter,answer", [
    (False, _SCHEMA_ANSWER),
    (True, {**_SCHEMA_ANSWER, **{k: _EDIT_RAW[k] for k in detect._EDIT_KEYS}}),
])
def test_a_schema_valid_answer_round_trips_through_validate_verdict(adapter, answer):
    assert _violations(answer, _schema(adapter)) == []
    v = detect.validate_verdict(answer)
    assert {k: answer[k] for k in v if k != "edit_proposal"} == {
        k: x for k, x in v.items() if k != "edit_proposal"}
    assert ("edit_proposal" in v) is adapter


@pytest.mark.parametrize("adapter,change,expected", [
    (False, {"segments": [{"start": 1.0, "text": "s"}]}, "$.segments[0].end: missing"),
    (False, {"segments": [{"start": 1.0, "end": 2.0, "text": "s", "why": "x"}]},
     "$.segments[0].why: not allowed"),
    (False, {"confidence": "high"}, "$.confidence: not number"),
    (False, {"auto_post": 1}, "$.auto_post: not boolean"),
    (False, {"tags": ["x", 3]}, "$.tags[1]: not string"),
    (False, {"story": "s"}, "$.story: not allowed"),  # a bare prompt can't carry edit keys
    (True, {"story_type": "highlight"}, "$.story_type: 'highlight' not in enum"),
    (True, {"edit_confidence": "maybe"}, "$.edit_confidence: 'maybe' not in enum"),
])
def test_the_schema_rejects_a_malformed_answer(adapter, change, expected):
    answer = {**_SCHEMA_ANSWER, **({k: _EDIT_RAW[k] for k in detect._EDIT_KEYS} if adapter else {})}
    assert expected in _violations({**answer, **change}, _schema(adapter))


@pytest.mark.parametrize("key", ["title", "segments", "confidence"])
def test_the_schema_rejects_an_answer_missing_a_required_key(key):
    answer = {k: v for k, v in _SCHEMA_ANSWER.items() if k != key}
    assert _violations(answer, _schema(False)) == [f"$.{key}: missing"]


def test_build_vlm_payload_defaults_to_json_object_and_takes_a_response_format():
    # The HUD icon, coop and edit-intent calls aren't verdicts and keep json_object.
    assert detect.build_vlm_payload([], "m", DGX_ON)["response_format"] == {"type": "json_object"}
    fmt = detect.verdict_response_format(edit_adapter=False)
    assert detect.build_vlm_payload([], "m", DGX_ON, response_format=fmt)["response_format"] == fmt


def test_call_vlm_posts_the_given_response_format(monkeypatch):
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    monkeypatch.setattr(detect, "_probe_dgx", lambda base, timeout: None)
    posted: list = []

    def _urlopen(req, timeout=None):
        posted.append(json.loads(req.data)["response_format"])
        return _FakeResp(_chat_full(json.dumps(_GOOD_RAW), "stop"))

    monkeypatch.setattr(detect.urllib.request, "urlopen", _urlopen)
    fmt = detect.verdict_response_format(edit_adapter=True)
    detect.call_vlm([], DGX_ON, response_format=fmt)
    detect.call_vlm([], DGX_ON)
    assert posted == [fmt, {"type": "json_object"}]


@pytest.mark.parametrize("settings,adapter", [(DGX_ON, False), (PROPOSALS_ON, True)])
def test_detect_clip_sends_the_schema_matching_its_prompt(db, monkeypatch, tmp_path, settings, adapter):
    cid = _bf6_clip(db, monkeypatch, tmp_path)
    vlm, calls = _vlm_script(_EDIT_RAW if adapter else _GOOD_RAW)
    monkeypatch.setattr(detect, "call_vlm", vlm)
    detect.detect_clip(cid, settings=settings)
    assert calls[0]["response_format"] == detect.verdict_response_format(edit_adapter=adapter)


def test_the_retry_without_the_adapter_sends_the_bare_schema(db, monkeypatch, tmp_path):
    cid = _bf6_clip(db, monkeypatch, tmp_path)
    vlm, calls = _vlm_script("truncated_json", _GOOD_RAW)
    monkeypatch.setattr(detect, "call_vlm", vlm)
    detect.detect_clip(cid, settings=PROPOSALS_ON)
    assert [c["response_format"] for c in calls] == [
        detect.verdict_response_format(edit_adapter=True),
        detect.verdict_response_format(edit_adapter=False),
    ]


@pytest.mark.parametrize("settings,truncate_first,adapter", [
    (DGX_ON, False, False),
    (PROPOSALS_ON, False, True),
    (PROPOSALS_ON, True, False),  # the bare retry's prompt, so the bare schema
])
def test_the_rescore_pass_sends_the_schema_of_pass_ones_prompt(
    db, monkeypatch, tmp_path, settings, truncate_first, adapter
):
    cid = _bf6_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "sample_frames_dense", lambda *a, **k: [(tmp_path / "f_01.jpg", 10.0)])
    low = {**(_EDIT_RAW if adapter else _GOOD_RAW), "confidence": 0.2, "auto_post": False}
    answers = ("truncated_json", low, low) if truncate_first else (low, low)
    vlm, calls = _vlm_script(*answers)
    monkeypatch.setattr(detect, "call_vlm", vlm)
    detect.detect_clip(cid, settings=settings.model_copy(update={"detect_rescore_threshold": 0.5}))
    rescore = calls[-1]
    assert rescore["component"] == "rescore"
    assert rescore["response_format"] == detect.verdict_response_format(edit_adapter=adapter)
    assert (_ADAPTER_HEADING in rescore["system"]) is adapter


@pytest.mark.parametrize("settings,adapter", [(DGX_ON, False), (PROPOSALS_ON, True)])
def test_reanalyze_sends_the_schema_matching_its_prompt(db, monkeypatch, tmp_path, settings, adapter):
    cid = _bf6_clip(db, monkeypatch, tmp_path)
    seen: dict = {}

    def _vlm(messages, settings, diag=None, **k):
        seen.update(k)
        return dict(_GOOD_RAW)

    monkeypatch.setattr(detect, "call_vlm", _vlm)
    detect.reanalyze_clip(cid, note=_NOTE, request_id=7, settings=settings)
    assert seen["response_format"] == detect.verdict_response_format(edit_adapter=adapter)
