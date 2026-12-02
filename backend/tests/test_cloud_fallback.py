"""Cloud fallback chain tests (Gemini -> OpenAI) for detection, reanalysis, and ASR."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from conftest import not_none
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from squadcam_backend import (
    asr,
    clip_edit,
    detect,
    export_slack,
    health,
    openai_client,
    worker,
)
from squadcam_backend.config import Settings
from squadcam_backend.models import Clip, ClipStatus, Game, Gamertag, User, utcnow

DGX_ON = Settings(
    detect_enabled=True,
    dgx_base_url="http://dgx.test",
    slack_dm_on_ready=False,
    dgx_retry_attempts=1,
    dgx_model="qwen3.8-27b-vl",
)
DGX_ON_OPENAI = DGX_ON.model_copy(update={"openai_api_key_paid": "sk-test-openai-key-1234567890"})
DGX_ON_BOTH = DGX_ON_OPENAI.model_copy(update={"gemini_api_key": "test-gemini-key"})
DGX_ON_OPENAI_ASR = DGX_ON_OPENAI.model_copy(
    update={"asr_enabled": True, "asr_base_url": "http://asr.test"}
)

_VERDICT = {
    "title": "OpenAI Squad Wipe",
    "auto_post": True,
    "confidence": 0.82,
    "reason": "clean triple",
    "caption": "three down on B",
    "tags": ["triple", "clutch"],
    "segments": [{"start": 1.0, "end": 4.0, "text": "pushes B"}],
    "best_frame_ts": 2.5,
}
_OLD_VERDICT = {
    "title": "Old AI title",
    "caption": "old caption",
    "confidence": 0.3,
    "tags": ["old"],
}
_NOTE = "the ragdoll at 0:37 is the whole point"
_ADAPTER_HEADING = "## Edit — where the clip's story starts and ends"
_HUD = {
    "version": 1,
    "events": [
        {
            "t": 16.5,
            "kind": "kill",
            "reader": "ocr",
            "killer": "WolfRlnner",
            "victim": "Wildwoods04",
            "owner_killer": True,
            "owner_victim": False,
            "owner_tag": "WolfRunner",
            "icon_class": "sniper",
            "icon_reader": "vlm",
            "pre_existing": False,
        }
    ],
}
_FACT_LINE = "- 16.5s: kill feed, the owner (WolfRunner) killed Wildwoods04"


@pytest.fixture
def db(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(
            User(
                gamertag="WolfRunner",
                real_name="Devon Peet",
                tz="America/Los_Angeles",
                resilio_folder="atlas",
            )
        )
        s.add(
            User(
                gamertag="Orion",
                real_name="Sam Carter",
                tz="America/Los_Angeles",
                resilio_folder="orion",
            )
        )
        s.commit()
        s.add(Gamertag(user_id=1, platform="steam", tag="WolfRunner"))
        s.add(Gamertag(user_id=2, platform="steam", tag="Orion"))
        s.commit()
    monkeypatch.setattr(detect, "engine", engine)
    monkeypatch.setattr(worker, "engine", engine)
    monkeypatch.setattr(detect, "_cooldown_until", 0.0)
    return engine


def _add_clip(engine, *, rendition: str, duration_s: float = 20.0, **kw) -> int:
    with Session(engine) as s:
        clip = Clip(
            owner_user_id=1,
            original_filename="c.mp4",
            original_path="/c.mp4",
            status=ClipStatus.READY,
            web_rendition_path=rendition,
            duration_s=duration_s,
            **kw,
        )
        s.add(clip)
        s.commit()
        return not_none(clip.id)


def _setup_clip(db, monkeypatch, tmp_path, *, duration_s: float = 20.0, transcript=None, **kw):
    frame = tmp_path / "f_0001.jpg"
    frame.write_bytes(b"\xff\xd8\xff")
    sample_calls = {"n": 0}

    def _sample(*a, **k):
        sample_calls["n"] += 1
        return [(frame, 1.0), (frame, 12.5)]

    monkeypatch.setattr(detect, "sample_frames", _sample)
    monkeypatch.setattr(detect, "transcribe", lambda *a, **k: transcript)
    monkeypatch.setattr(detect, "cut_thumbnail", lambda *a, **k: None)
    cid = _add_clip(db, rendition=str(frame), duration_s=duration_s, **kw)
    return cid, sample_calls


def _dgx_fails(kind: str, detail: dict | None = None, *, model_resident: bool | None = None):
    def _f(*a, diag=None, **k):
        if diag is not None:
            diag["error"] = kind
            if detail is not None:
                diag["error_detail"] = detail
            if model_resident is not None:
                diag["model_resident"] = model_resident

    return _f


def _gemini_fails(kind: str = "gemini_error", detail: dict | None = None, attempts=None):
    def _f(*a, diag=None, **k):
        if diag is not None:
            diag["error"] = kind
            if detail is not None:
                diag["error_detail"] = detail
            if attempts is not None:
                diag["gemini_attempts"] = attempts

    return _f


def _openai_returns(verdict: dict | str, *, model: str = "gpt-6-luna"):
    seen: dict = {}

    def _chat(messages, settings, diag, *, timeout_s, label=None):
        seen["messages"] = messages
        seen["timeout_s"] = timeout_s
        seen["label"] = label
        body = verdict if isinstance(verdict, str) else json.dumps(verdict)
        diag.update(
            openai_model=model,
            openai_usage={"prompt_tokens": 1200, "completion_tokens": 180, "reasoning_tokens": 40},
            openai_latency_s=1.4,
            finish_reason="stop",
            content_chars=len(body),
        )
        return body

    return _chat, seen


def _openai_fails(kind: str = "openai_overloaded", detail: dict | None = None):
    def _chat(messages, settings, diag, *, timeout_s, label=None):
        diag["error"] = kind
        if detail is not None:
            diag["error_detail"] = detail

    return _chat


def _get(db, cid: int) -> Clip:
    with Session(db) as s:
        return not_none(s.get(Clip, cid))


def _dj(db, cid: int) -> dict:
    return not_none(_get(db, cid).detection_json)


# --- detect_clip: Gemini -> OpenAI fallback chain -----------------------------


def test_detect_clip_gemini_fails_falls_back_to_openai(db, monkeypatch, tmp_path):
    cid, sample_calls = _setup_clip(db, monkeypatch, tmp_path, transcript="[0:01.0–0:02.0] nice")
    dgx_detail = {"type": "URLError", "message": "connection refused"}
    gem_detail = {"type": "ServerError", "status": 503, "message": "high demand"}
    gem_attempts = [{"tier": "free", "model": "gemini-3.8-flash", "status": 503}]
    monkeypatch.setattr(
        detect, "call_vlm", _dgx_fails("dgx_unreachable", dgx_detail, model_resident=False)
    )
    monkeypatch.setattr(
        detect, "call_gemini_vlm", _gemini_fails("gemini_error", gem_detail, gem_attempts)
    )
    chat, seen = _openai_returns(_VERDICT)
    monkeypatch.setattr(openai_client, "chat", chat)
    monkeypatch.setattr(
        detect, "maybe_rescore", lambda *a, **k: pytest.fail("no rescore on openai path")
    )

    detect.detect_clip(cid, settings=DGX_ON_BOTH)

    assert sample_calls["n"] == 1  # DGX frames reused, never re-sampled
    dj = _dj(db, cid)
    assert dj["provider"] == "openai"
    assert dj["model"] == "gpt-6-luna"
    assert dj["fallback_reason"] == "dgx_unreachable"
    assert dj["fallback_reason_detail"] == dgx_detail
    assert dj["fallback_chain"] == [
        {"provider": "gemini", "kind": "gemini_error", "detail": gem_detail},
        {"provider": "openai", "kind": "ok"},
    ]
    assert dj["gemini_attempts"] == gem_attempts
    assert dj["rescore"] == {"triggered": False, "skipped": "provider_openai"}
    assert dj["sampling"]["frames"] > 0  # kept because OpenAI saw the sampled frames
    assert dj["had_transcript"] is True and dj["transcript"] == "[0:01.0–0:02.0] nice"
    assert dj["openai_usage"] == {
        "prompt_tokens": 1200, "completion_tokens": 180, "reasoning_tokens": 40,
    }
    assert dj["openai_latency_s"] == 1.4
    assert dj["finish_reason"] == "stop"
    assert dj["content_chars"] == len(json.dumps(_VERDICT))
    assert "model_resident" not in dj
    assert "error" not in dj and "fallback_error_detail" not in dj
    clip = _get(db, cid)
    assert clip.title == "OpenAI Squad Wipe" and clip.ai_tags == ["triple", "clutch"]
    assert seen["timeout_s"] == DGX_ON_BOTH.openai_timeout_s
    assert seen["label"] == f"clip {cid}"
    # User content carries text block followed by frame label + image blocks for both frames.
    user_blocks = seen["messages"][1]["content"]
    assert len(user_blocks) == 1 + 2 * 2
    assert user_blocks[1] == {"type": "text", "text": "Frame at ~1.0s (0:01):"}
    assert user_blocks[2]["type"] == "image_url"


def test_detect_clip_gemini_unconfigured_uses_openai(db, monkeypatch, tmp_path):
    cid, _ = _setup_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_cooldown"))
    monkeypatch.setattr(
        detect, "call_gemini_vlm", lambda *a, **k: pytest.fail("gemini unconfigured")
    )
    chat, _ = _openai_returns(_VERDICT)
    monkeypatch.setattr(openai_client, "chat", chat)

    detect.detect_clip(cid, settings=DGX_ON_OPENAI)

    dj = _dj(db, cid)
    assert dj["provider"] == "openai"
    assert dj["fallback_reason"] == "dgx_cooldown"
    assert dj["fallback_chain"] == [{"provider": "openai", "kind": "ok"}]


def test_detect_clip_both_clouds_fail_degrades_and_arms_retry(db, monkeypatch, tmp_path):
    cid, _ = _setup_clip(db, monkeypatch, tmp_path)
    gem_detail = {"type": "ServerError", "status": 503}
    openai_detail = {"type": "HTTPError", "status": 429, "code": "rate_limit_exceeded"}
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_unreachable"))
    monkeypatch.setattr(detect, "call_gemini_vlm", _gemini_fails("gemini_error", gem_detail))
    monkeypatch.setattr(openai_client, "chat", _openai_fails("openai_overloaded", openai_detail))

    detect.detect_clip(cid, settings=DGX_ON_BOTH)

    clip = _get(db, cid)
    dj = not_none(clip.detection_json)
    assert dj["error"] == "dgx_unreachable"
    assert dj["fallback_error"] == "openai_overloaded"
    assert dj["fallback_error_detail"] == openai_detail
    assert dj["fallback_chain"] == [
        {"provider": "gemini", "kind": "gemini_error", "detail": gem_detail},
        {"provider": "openai", "kind": "openai_overloaded", "detail": openai_detail},
    ]
    assert clip.detection_retry_count == 1
    due = not_none(clip.detection_next_retry_at).replace(tzinfo=None)
    assert timedelta(minutes=4) < due - utcnow().replace(tzinfo=None) <= timedelta(minutes=6)


def test_detect_clip_neither_cloud_configured_skips_both(db, monkeypatch, tmp_path):
    cid, _ = _setup_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_unreachable"))
    monkeypatch.setattr(detect, "call_gemini_vlm", lambda *a, **k: pytest.fail("no gemini"))
    monkeypatch.setattr(openai_client, "chat", lambda *a, **k: pytest.fail("no openai"))

    detect.detect_clip(cid, settings=DGX_ON)

    dj = _dj(db, cid)
    assert dj["error"] == "dgx_unreachable"
    assert "fallback_chain" not in dj and "fallback_error" not in dj


def test_detect_clip_wait_first_holds_both_clouds(db, monkeypatch, tmp_path):
    cid, _ = _setup_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_no_vision"))
    monkeypatch.setattr(detect, "call_gemini_vlm", lambda *a, **k: pytest.fail("first 503 waits"))
    monkeypatch.setattr(openai_client, "chat", lambda *a, **k: pytest.fail("first 503 waits"))

    detect.detect_clip(cid, settings=DGX_ON_BOTH)

    clip = _get(db, cid)
    assert not_none(clip.detection_json)["error"] == "dgx_no_vision"
    assert "fallback_chain" not in not_none(clip.detection_json)
    assert clip.detection_next_retry_at is not None

    # Second consecutive refusal falls through Gemini failure to OpenAI.
    monkeypatch.setattr(detect, "call_gemini_vlm", _gemini_fails("gemini_error"))
    chat, _ = _openai_returns(_VERDICT)
    monkeypatch.setattr(openai_client, "chat", chat)
    detect.detect_clip(cid, settings=DGX_ON_BOTH)
    dj = _dj(db, cid)
    assert dj["provider"] == "openai" and dj["fallback_reason"] == "dgx_no_vision"


# --- reanalyze_clip: OpenAI hop, note once, stages, sampling, failure kind ----


def test_reanalyze_openai_note_appears_once_with_stages_and_sampling(db, monkeypatch, tmp_path):
    cid, _ = _setup_clip(
        db, monkeypatch, tmp_path,
        duration_s=45.0, detection_json=dict(_OLD_VERDICT),
        title="Old AI title", caption="old caption", hud_events_json=_HUD,
    )
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_unreachable"))
    monkeypatch.setattr(detect, "call_gemini_vlm", _gemini_fails("gemini_error"))
    chat, seen = _openai_returns(_VERDICT)
    monkeypatch.setattr(openai_client, "chat", chat)

    stages: list[str] = []
    diag: dict = {}
    err = detect.reanalyze_clip(
        cid, note=_NOTE, request_id=9, settings=DGX_ON_BOTH, diag=diag,
        progress=lambda stage, **info: stages.append(stage),
    )

    assert err is None
    assert stages == ["sampling", "analyzing_dgx", "analyzing_gemini", "analyzing_openai", "writing"]
    assert diag == {"dgx_error": "dgx_unreachable", "provider": "openai"}
    system = seen["messages"][0]["content"]
    user_text = seen["messages"][1]["content"][0]["text"]
    assert system.endswith(detect._REANALYZE_ADAPTER)
    assert user_text.count(_NOTE) == 1
    assert user_text.count("OWNER'S NOTE") == 1
    assert _FACT_LINE in user_text
    assert user_text.index(_FACT_LINE) < user_text.index("OWNER'S NOTE")
    dj = _dj(db, cid)
    assert dj["provider"] == "openai"
    assert dj["prompt_version"] == detect._prompt_hash(system)
    assert dj["sampling"] == {"fps": round(2 / 45.0, 3), "frames": 2, "capped": True}
    assert dj["fallback_chain"] == [
        {"provider": "gemini", "kind": "gemini_error"},
        {"provider": "openai", "kind": "ok"},
    ]


def test_reanalyze_openai_failure_returns_openai_kind_and_clip_edit_copy(db, monkeypatch, tmp_path):
    cid, _ = _setup_clip(
        db, monkeypatch, tmp_path,
        detection_json=dict(_OLD_VERDICT), title="Old AI title", caption="old caption",
    )
    gem_detail = {"type": "ServerError", "status": 503}
    openai_detail = {"type": "HTTPError", "status": 502}
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_unreachable", {"type": "URLError"}))
    monkeypatch.setattr(
        detect, "call_gemini_vlm",
        _gemini_fails("gemini_error", gem_detail, [{"tier": "free", "model": "m", "status": 503}]),
    )
    monkeypatch.setattr(openai_client, "chat", _openai_fails("openai_overloaded", openai_detail))

    diag: dict = {}
    kind = detect.reanalyze_clip(cid, note=_NOTE, request_id=9, settings=DGX_ON_BOTH, diag=diag)

    assert kind == "openai:openai_overloaded"
    assert diag["dgx_error"] == "dgx_unreachable"
    assert diag["error_detail"] == {"type": "URLError"}
    assert diag["fallback_error_detail"] == openai_detail
    assert diag["fallback_chain"] == [
        {"provider": "gemini", "kind": "gemini_error", "detail": gem_detail},
        {"provider": "openai", "kind": "openai_overloaded", "detail": openai_detail},
    ]
    assert _dj(db, cid) == _OLD_VERDICT  # failed reanalysis persists nothing
    assert clip_edit._STAGE_LABELS["analyzing_openai"] == "Analyzing with OpenAI…"
    assert "fallback_chain" in clip_edit._DETAIL_KEYS
    assert (
        clip_edit._error_copy("openai:openai_overloaded", None)
        == clip_edit._ERROR_COPY["unreachable"]
    )


# --- PII boundary: no full real names in detect or reanalyze OpenAI payloads --


def test_openai_payload_never_contains_full_real_names(db, monkeypatch, tmp_path):
    cid, _ = _setup_clip(
        db, monkeypatch, tmp_path,
        detection_json=dict(_OLD_VERDICT), title="Old AI title", caption="old caption",
    )
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_unreachable"))

    chat_detect, seen_detect = _openai_returns(_VERDICT)
    monkeypatch.setattr(openai_client, "chat", chat_detect)
    detect.detect_clip(cid, settings=DGX_ON_OPENAI)
    detect_blob = json.dumps(seen_detect["messages"])
    assert "Devon" in detect_blob and "Sam" in detect_blob
    assert "Peet" not in detect_blob and "Smith" not in detect_blob

    chat_reanalyze, seen_reanalyze = _openai_returns(_VERDICT)
    monkeypatch.setattr(openai_client, "chat", chat_reanalyze)
    assert detect.reanalyze_clip(cid, note=_NOTE, request_id=10, settings=DGX_ON_OPENAI) is None
    reanalyze_blob = json.dumps(seen_reanalyze["messages"])
    assert "Devon" in reanalyze_blob and "Sam" in reanalyze_blob
    assert "Peet" not in reanalyze_blob and "Smith" not in reanalyze_blob


# --- adapter truncation retry -> dgx_unreachable -> OpenAI gets bare prompt ---


def test_adapter_truncation_then_dgx_unreachable_sends_bare_prompt_to_openai(
    db, monkeypatch, tmp_path
):
    with Session(db) as s:
        s.add(Game(name="Battlefield 6"))
        s.commit()
    cid, _ = _setup_clip(db, monkeypatch, tmp_path, duration_s=45.4, game_id=1, hud_events_json=_HUD)
    answers = ["truncated_json", "dgx_unreachable"]

    def _vlm(messages, settings, diag=None, **k):
        kind = answers.pop(0)
        if diag is not None:
            diag["error"] = kind
            if kind == "truncated_json":
                diag.update(finish_reason="length", content_chars=9000)

    monkeypatch.setattr(detect, "call_vlm", _vlm)
    chat, seen = _openai_returns(_VERDICT)
    monkeypatch.setattr(openai_client, "chat", chat)

    settings = DGX_ON_OPENAI.model_copy(
        update={"auto_edit_enabled": True, "auto_edit_proposals": True}
    )
    detect.detect_clip(cid, settings=settings)

    bare_prompt, bare_hash, _, _ = detect.load_prompt(settings, "Battlefield 6", edit_adapter=False)
    assert _ADAPTER_HEADING not in seen["messages"][0]["content"]
    assert seen["messages"][0]["content"] == bare_prompt
    dj = _dj(db, cid)
    assert dj["provider"] == "openai"
    assert dj["prompt_version"] == bare_hash


# --- OpenAI ASR fallback inside the OpenAI hop --------------------------------


@pytest.mark.parametrize(
    "asr_error", ["asr_unreachable", "asr_timeout", "asr_http_error", "asr_bad_body"]
)
def test_asr_fallback_fires_on_parakeet_service_errors(db, monkeypatch, tmp_path, asr_error):
    cid, _ = _setup_clip(db, monkeypatch, tmp_path)

    def _parakeet_fails(rendition, settings, *, diag=None):
        if diag is not None:
            diag["asr_error"] = asr_error

    monkeypatch.setattr(detect, "transcribe", _parakeet_fails)
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_unreachable"))
    monkeypatch.setattr(asr, "_upload_body", lambda p, d: ("clip.m4a", b"audio-bytes", "audio/mp4"))
    monkeypatch.setattr(
        openai_client, "transcribe", lambda n, b, ct, s, d: {"text": "he is behind the tank"}
    )
    monkeypatch.setattr(
        health, "record_asr", lambda *a, **k: pytest.fail("never call health.record_asr")
    )
    chat, seen = _openai_returns(_VERDICT)
    monkeypatch.setattr(openai_client, "chat", chat)

    detect.detect_clip(cid, settings=DGX_ON_OPENAI_ASR)

    user_text = seen["messages"][1]["content"][0]["text"]
    assert "he is behind the tank" in user_text
    dj = _dj(db, cid)
    assert dj["had_transcript"] is True
    assert dj["transcript"] == "he is behind the tank"
    assert dj["asr_provider"] == "openai"
    assert "asr_fallback_error" not in dj


@pytest.mark.parametrize(
    ("settings", "asr_error", "transcript"),
    [
        (DGX_ON_OPENAI_ASR, None, None),  # silent clip from Parakeet
        (DGX_ON_OPENAI_ASR, "asr_exception", None),  # local bug, not a service failure
        (DGX_ON_OPENAI, "asr_unreachable", None),  # ASR unconfigured
        (DGX_ON_OPENAI_ASR, None, "[0:01.0–0:02.0] already transcribed"),
    ],
)
def test_asr_fallback_does_not_fire_outside_service_failures(
    db, monkeypatch, tmp_path, settings, asr_error, transcript
):
    cid, _ = _setup_clip(db, monkeypatch, tmp_path)

    def _parakeet(rendition, s, *, diag=None):
        if asr_error and diag is not None:
            diag["asr_error"] = asr_error
        return transcript

    monkeypatch.setattr(detect, "transcribe", _parakeet)
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_unreachable"))
    monkeypatch.setattr(asr, "_upload_body", lambda *a, **k: pytest.fail("no upload extract"))
    monkeypatch.setattr(openai_client, "transcribe", lambda *a, **k: pytest.fail("no openai asr"))
    chat, _ = _openai_returns(_VERDICT)
    monkeypatch.setattr(openai_client, "chat", chat)

    detect.detect_clip(cid, settings=settings)

    dj = _dj(db, cid)
    assert dj["provider"] == "openai"
    assert "asr_provider" not in dj and "asr_fallback_error" not in dj


def test_asr_fallback_skips_mp4_fallback_and_non_audio(db, monkeypatch, tmp_path):
    # Case 1: Parakeet already recorded mp4_fallback -> skip without re-extracting.
    cid1, _ = _setup_clip(db, monkeypatch, tmp_path)

    def _parakeet_mp4(rendition, s, *, diag=None):
        if diag is not None:
            diag.update(asr_error="asr_unreachable", asr_upload="mp4_fallback")

    monkeypatch.setattr(detect, "transcribe", _parakeet_mp4)
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_unreachable"))
    monkeypatch.setattr(asr, "_upload_body", lambda *a, **k: pytest.fail("skip extraction"))
    monkeypatch.setattr(openai_client, "transcribe", lambda *a, **k: pytest.fail("no openai asr"))
    chat, _ = _openai_returns(_VERDICT)
    monkeypatch.setattr(openai_client, "chat", chat)
    detect.detect_clip(cid1, settings=DGX_ON_OPENAI_ASR)
    assert _dj(db, cid1)["asr_fallback_error"] == "no_audio"

    # Case 2: _upload_body falls back to video/mp4 -> skip transcribe, record no_audio.
    cid2, _ = _setup_clip(db, monkeypatch, tmp_path)

    def _parakeet_down(rendition, s, *, diag=None):
        if diag is not None:
            diag["asr_error"] = "asr_timeout"

    monkeypatch.setattr(detect, "transcribe", _parakeet_down)
    monkeypatch.setattr(asr, "_upload_body", lambda p, d: ("clip.mp4", b"mp4", "video/mp4"))
    detect.detect_clip(cid2, settings=DGX_ON_OPENAI_ASR)
    assert _dj(db, cid2)["asr_fallback_error"] == "no_audio"


def test_asr_fallback_too_large_and_empty_text(db, monkeypatch, tmp_path):
    def _parakeet_down(rendition, s, *, diag=None):
        if diag is not None:
            diag["asr_error"] = "asr_unreachable"

    # Case 1: over 25 MB hits openai_client.transcribe's local guard, chat still runs on frames.
    cid1, _ = _setup_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "transcribe", _parakeet_down)
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_unreachable"))
    monkeypatch.setattr(
        asr, "_upload_body",
        lambda p, d: ("big.m4a", b"x" * (openai_client.MAX_TRANSCRIBE_BYTES + 1), "audio/mp4"),
    )
    chat1, _ = _openai_returns(_VERDICT)
    monkeypatch.setattr(openai_client, "chat", chat1)
    detect.detect_clip(cid1, settings=DGX_ON_OPENAI_ASR)
    dj1 = _dj(db, cid1)
    assert dj1["provider"] == "openai"
    assert dj1["asr_fallback_error"] == "openai_too_large"
    assert dj1["asr_fallback_error_detail"]["limit"] == openai_client.MAX_TRANSCRIBE_BYTES

    # Case 2: empty transcription text is a silent clip, not an error.
    cid2, _ = _setup_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "transcribe", _parakeet_down)
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_unreachable"))
    monkeypatch.setattr(asr, "_upload_body", lambda p, d: ("clip.m4a", b"audio", "audio/mp4"))
    asr_calls = {"n": 0}

    def _empty_asr(*a, **k):
        asr_calls["n"] += 1
        return {"text": "   "}

    monkeypatch.setattr(openai_client, "transcribe", _empty_asr)
    chat2, seen2 = _openai_returns(_VERDICT)
    monkeypatch.setattr(openai_client, "chat", chat2)
    detect.detect_clip(cid2, settings=DGX_ON_OPENAI_ASR)
    assert asr_calls["n"] == 1
    dj2 = _dj(db, cid2)
    assert dj2["had_transcript"] is False and dj2["transcript"] is None
    assert "asr_provider" not in dj2 and "asr_fallback_error" not in dj2
    assert "Players said" not in seen2["messages"][1]["content"][0]["text"]


# --- clip gone & bad JSON & health DM wording ---------------------------------


def test_clip_gone_before_openai_makes_no_call(db, monkeypatch, tmp_path):
    cid, _ = _setup_clip(db, monkeypatch, tmp_path)

    def _delete_during_dgx(*a, diag=None, **k):
        with Session(db) as s:
            clip = s.get(Clip, cid)
            if clip is not None:
                s.delete(clip)
                s.commit()
        if diag is not None:
            diag["error"] = "dgx_unreachable"

    monkeypatch.setattr(detect, "call_vlm", _delete_during_dgx)
    monkeypatch.setattr(detect, "call_gemini_vlm", lambda *a, **k: pytest.fail("clip gone"))
    monkeypatch.setattr(openai_client, "chat", lambda *a, **k: pytest.fail("clip gone"))
    monkeypatch.setattr(openai_client, "transcribe", lambda *a, **k: pytest.fail("clip gone"))

    detect.detect_clip(cid, settings=DGX_ON_BOTH)
    with Session(db) as s:
        assert s.get(Clip, cid) is None


def test_openai_bad_json_degrades_with_openai_bad_json(db, monkeypatch, tmp_path):
    cid, _ = _setup_clip(db, monkeypatch, tmp_path)
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_unreachable"))
    chat, _ = _openai_returns("definitely not json")
    monkeypatch.setattr(openai_client, "chat", chat)

    detect.detect_clip(cid, settings=DGX_ON_OPENAI)

    clip = _get(db, cid)
    dj = not_none(clip.detection_json)
    assert dj["error"] == "dgx_unreachable"
    assert dj["fallback_error"] == "openai_bad_json"
    assert dj["fallback_error_detail"] == {"body": "definitely not json"}
    assert dj["fallback_chain"] == [
        {"provider": "openai", "kind": "openai_bad_json", "detail": {"body": "definitely not json"}}
    ]
    assert clip.detection_next_retry_at is not None


def test_export_slack_health_dm_mentions_gemini_then_openai(monkeypatch):
    posted: list[str] = []

    class _Client:
        def conversations_open(self, users):
            return {"channel": {"id": "D1"}}

        def chat_postMessage(self, channel, text):
            posted.append(text)

    monkeypatch.setattr(export_slack, "_web_client", lambda s: _Client())
    s = Settings(
        slack_bot_token="x", slack_app_token="y", slack_channel="C1", slack_owner_user_id="U1"
    )
    export_slack.notify_health(s, service="DGX", status="unreachable", previous="ok", detail=None)
    assert "clips fall back to Gemini, then OpenAI until it recovers." in posted[0]


# --- OpenAI user text == DGX user text, roster aside ---------------------------


@pytest.mark.parametrize("path", ["detect", "reanalyze"])
def test_openai_user_text_matches_the_dgx_text_except_the_roster(db, monkeypatch, tmp_path, path):
    # The length line and HUD facts are what the DGX appends to the roster; the OpenAI
    # hop must rebuild them with the DGX's separators, not Gemini's blank-line suffix.
    cid, _ = _setup_clip(
        db, monkeypatch, tmp_path,
        detection_json=dict(_OLD_VERDICT), title="Old AI title", caption="old caption",
    )
    monkeypatch.setattr(detect, "edit_adapter_on", lambda *a, **k: True)
    monkeypatch.setattr(detect, "facts_block", lambda *a, **k: "HUD events:\n- 0:05 kill")
    dgx_seen: dict = {}

    def _vlm(messages, *a, diag=None, **k):
        dgx_seen["messages"] = messages
        if diag is not None:
            diag["error"] = "dgx_unreachable"

    monkeypatch.setattr(detect, "call_vlm", _vlm)
    chat, seen = _openai_returns(_VERDICT)
    monkeypatch.setattr(openai_client, "chat", chat)
    if path == "detect":
        detect.detect_clip(cid, settings=DGX_ON_OPENAI)
    else:
        assert detect.reanalyze_clip(cid, note=_NOTE, request_id=11, settings=DGX_ON_OPENAI) is None

    dgx_text = dgx_seen["messages"][1]["content"][0]["text"]
    openai_text = seen["messages"][1]["content"][0]["text"]
    assert "Clip length" in dgx_text and "HUD events" in dgx_text
    first_names = dgx_text.replace("Devon Peet", "Devon").replace("Sam Carter", "Sam")
    assert openai_text == first_names
