"""OpenAI cloud fallback tests for `edit_intent.parse_intent` and its live gate.

Unit tests fake `detect.call_vlm`, `detect.call_gemini_text`, and `openai_client.chat` — no
network calls. The opt-in `slow` live gate (`test_live_openai_smoke`, skipped unless
`SQUADCAM_INTENT_LIVE_OPENAI_KEY` is set) runs the high-risk phrasing rows against OpenAI twice
each before `openai_intent_enabled` is flipped on, because a parsed trim cuts the owner's source
capture with no confirm step (D1) and `prompts/edit_intent.md` was tuned on the DGX model.
"""

from __future__ import annotations

import json
import os
from typing import Any

import pytest
from test_edit_intent import (
    CONFIGURED,
    DECLINED_NOTES,
    GEMINI_SMOKE_NOTES,
    TABLE,
    _check,
)

from squadcam_backend import detect, openai_client
from squadcam_backend.config import Settings
from squadcam_backend.edit_intent import (
    IntentFailed,
    intent_messages,
    parse_intent,
    validate_intent,
)

_GOOD_INTENT = {"trim": {"keep_start_s": 10, "keep_end_s": 18}, "analysis_note": ""}
_GOOD_JSON = json.dumps(_GOOD_INTENT)

BOTH_CLOUDS = CONFIGURED.model_copy(
    update={
        "gemini_api_key": "gk",
        "openai_api_key_paid": "sk-test-key",
        "openai_intent_enabled": True,
    }
)
OPENAI_ONLY = CONFIGURED.model_copy(
    update={
        "gemini_api_key": None,
        "openai_api_key_paid": "sk-test-key",
        "openai_intent_enabled": True,
    }
)
OPENAI_DISABLED_WITH_GEMINI = CONFIGURED.model_copy(
    update={
        "gemini_api_key": "gk",
        "openai_api_key_paid": "sk-test-key",
        "openai_intent_enabled": False,
    }
)
OPENAI_DISABLED_ALONE = CONFIGURED.model_copy(
    update={
        "gemini_api_key": None,
        "openai_api_key_paid": "sk-test-key",
        "openai_intent_enabled": False,
    }
)


def _dgx_fails(kind: str, detail: dict[str, Any] | None = None):
    def _vlm(messages: list[dict], settings: Settings, diag: dict | None = None, **k: Any) -> None:
        assert diag is not None
        diag["error"] = kind
        if detail is not None:
            diag["error_detail"] = detail

    return _vlm


def _gemini_fails(
    kind: str = "gemini_error",
    detail: dict[str, Any] | None = None,
    attempts: list[dict[str, Any]] | None = None,
):
    def _gem(
        system: str,
        user: str,
        settings: Settings,
        diag: dict | None = None,
        *,
        timeout_s: float,
        clip_id: int | None = None,
    ) -> None:
        assert diag is not None
        diag["error"] = kind
        if detail is not None:
            diag["error_detail"] = detail
        if attempts is not None:
            diag["gemini_attempts"] = attempts

    return _gem


def test_openai_intent_enabled_defaults_false() -> None:
    assert Settings().openai_intent_enabled is False


@pytest.mark.parametrize(
    ("kind", "prior"),
    [
        ("dgx_unreachable", None),
        ("dgx_no_vision", "dgx_no_vision"),
        ("dgx_no_vision", "dgx_busy"),
    ],
)
def test_parse_intent_falls_back_to_openai_when_gemini_fails(
    monkeypatch: pytest.MonkeyPatch, kind: str, prior: str | None
) -> None:
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails(kind))
    monkeypatch.setattr(detect, "call_gemini_text", _gemini_fails("gemini_error"))
    seen: dict[str, Any] = {}

    def _chat(
        messages: list[dict[str, Any]],
        settings: Settings,
        diag: dict[str, Any],
        *,
        timeout_s: float,
        label: str | None = None,
    ) -> str:
        seen["messages"] = messages
        seen["timeout_s"] = timeout_s
        seen["label"] = label
        diag["openai_model"] = "gpt-6-luna"
        return _GOOD_JSON

    monkeypatch.setattr(openai_client, "chat", _chat)
    out = parse_intent("trim to 10–18", 45.0, BOTH_CLOUDS, prior_error=prior, clip_id=297)
    assert seen["timeout_s"] == BOTH_CLOUDS.edit_intent_timeout_s == 60.0
    assert seen["label"] == "clip 297"
    assert seen["messages"] == intent_messages("trim to 10–18", 45.0)
    assert (out["provider"], out["model"]) == ("openai", "gpt-6-luna")
    assert out["trim"] == {"start_s": 10.0, "end_s": 18.0}


def test_parse_intent_falls_back_to_openai_when_gemini_unconfigured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_unreachable"))
    monkeypatch.setattr(
        detect, "call_gemini_text", lambda *a, **k: pytest.fail("gemini unconfigured")
    )

    def _chat(
        messages: list[dict[str, Any]],
        settings: Settings,
        diag: dict[str, Any],
        *,
        timeout_s: float,
        label: str | None = None,
    ) -> str:
        diag["openai_model"] = "gpt-6-luna"
        return _GOOD_JSON

    monkeypatch.setattr(openai_client, "chat", _chat)
    out = parse_intent("trim to 10–18", 45.0, OPENAI_ONLY, prior_error=None)
    assert (out["provider"], out["model"]) == ("openai", "gpt-6-luna")
    assert out["trim"] == {"start_s": 10.0, "end_s": 18.0}


def test_parse_intent_skips_openai_when_intent_flag_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        detect, "call_vlm", _dgx_fails("dgx_unreachable", {"type": "URLError"})
    )
    monkeypatch.setattr(
        detect,
        "call_gemini_text",
        _gemini_fails(
            "gemini_error",
            detail={"type": "ServerError", "status": 503},
            attempts=[{"tier": "free", "model": "m", "status": 503}],
        ),
    )
    monkeypatch.setattr(openai_client, "chat", lambda *a, **k: pytest.fail("openai disabled"))
    with pytest.raises(IntentFailed) as err:
        parse_intent("trim to 10–18", 45.0, OPENAI_DISABLED_WITH_GEMINI, prior_error=None)
    assert (err.value.kind, err.value.dgx_error) == ("gemini:gemini_error", "dgx_unreachable")
    assert err.value.detail == {
        "error_detail": {"type": "URLError"},
        "fallback_error_detail": {"type": "ServerError", "status": 503},
        "gemini_attempts": [{"tier": "free", "model": "m", "status": 503}],
    }


def test_parse_intent_skips_openai_alone_when_intent_flag_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_unreachable"))
    monkeypatch.setattr(openai_client, "chat", lambda *a, **k: pytest.fail("openai disabled"))
    with pytest.raises(IntentFailed) as err:
        parse_intent("trim to 10–18", 45.0, OPENAI_DISABLED_ALONE, prior_error=None)
    assert (err.value.kind, err.value.dgx_error) == ("dgx_unreachable", "dgx_unreachable")


def test_parse_intent_falls_back_to_openai_when_gemini_returns_bad_intent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_unreachable"))

    def _gem_non_dict(
        system: str,
        user: str,
        settings: Settings,
        diag: dict | None = None,
        *,
        timeout_s: float,
        clip_id: int | None = None,
    ) -> list[str]:
        return ["not", "a", "dict"]

    def _chat(
        messages: list[dict[str, Any]],
        settings: Settings,
        diag: dict[str, Any],
        *,
        timeout_s: float,
        label: str | None = None,
    ) -> str:
        diag["openai_model"] = "gpt-6-luna"
        return _GOOD_JSON

    monkeypatch.setattr(detect, "call_gemini_text", _gem_non_dict)
    monkeypatch.setattr(openai_client, "chat", _chat)
    out = parse_intent("trim to 10–18", 45.0, BOTH_CLOUDS, prior_error=None)
    assert (out["provider"], out["model"]) == ("openai", "gpt-6-luna")
    assert out["trim"] == {"start_s": 10.0, "end_s": 18.0}


def test_parse_intent_both_clouds_fail_records_fallback_chain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dgx_detail = {"type": "URLError"}
    gem_detail = {"type": "ServerError", "status": 503}
    gem_attempts = [{"tier": "free", "model": "gemini-3.8-flash", "status": 503}]
    openai_detail = {"type": "HTTPError", "status": 503, "message": "busy"}

    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_unreachable", dgx_detail))
    monkeypatch.setattr(
        detect,
        "call_gemini_text",
        _gemini_fails("gemini_error", detail=gem_detail, attempts=gem_attempts),
    )

    def _chat_fails(
        messages: list[dict[str, Any]],
        settings: Settings,
        diag: dict[str, Any],
        *,
        timeout_s: float,
        label: str | None = None,
    ) -> None:
        diag.update(error="openai_overloaded", error_detail=openai_detail)

    monkeypatch.setattr(openai_client, "chat", _chat_fails)
    with pytest.raises(IntentFailed) as err:
        parse_intent("trim to 10–18", 45.0, BOTH_CLOUDS, prior_error=None)
    assert (err.value.kind, err.value.dgx_error) == (
        "openai:openai_overloaded",
        "dgx_unreachable",
    )
    assert err.value.detail == {
        "error_detail": dgx_detail,
        "fallback_error_detail": openai_detail,
        "gemini_attempts": gem_attempts,
        "fallback_chain": [
            {"provider": "gemini", "kind": "gemini_error", "detail": gem_detail},
            {"provider": "openai", "kind": "openai_overloaded", "detail": openai_detail},
        ],
    }


@pytest.mark.parametrize("kind", ["dgx_no_vision", "dgx_busy", "dgx_backend_failed"])
def test_parse_intent_wait_first_calls_neither_cloud(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails(kind))
    monkeypatch.setattr(detect, "call_gemini_text", lambda *a, **k: pytest.fail("gemini egress"))
    monkeypatch.setattr(openai_client, "chat", lambda *a, **k: pytest.fail("openai egress"))
    with pytest.raises(IntentFailed) as err:
        parse_intent("trim to 10–18", 45.0, BOTH_CLOUDS, prior_error=None)
    assert (err.value.kind, err.value.dgx_error) == (kind, kind)


def test_parse_intent_upstream_error_calls_neither_cloud(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_upstream_error"))
    monkeypatch.setattr(detect, "call_gemini_text", lambda *a, **k: pytest.fail("gemini egress"))
    monkeypatch.setattr(openai_client, "chat", lambda *a, **k: pytest.fail("openai egress"))
    with pytest.raises(IntentFailed) as err:
        parse_intent("trim to 10–18", 45.0, BOTH_CLOUDS, prior_error="dgx_upstream_error")
    assert (err.value.kind, err.value.dgx_error) == ("dgx_upstream_error", "dgx_upstream_error")


def test_parse_intent_openai_bad_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_unreachable"))

    def _chat_bad_json(
        messages: list[dict[str, Any]],
        settings: Settings,
        diag: dict[str, Any],
        *,
        timeout_s: float,
        label: str | None = None,
    ) -> str:
        diag["openai_model"] = "gpt-6-luna"
        return "not json at all"

    monkeypatch.setattr(openai_client, "chat", _chat_bad_json)
    with pytest.raises(IntentFailed) as err:
        parse_intent("trim to 10–18", 45.0, OPENAI_ONLY, prior_error=None)
    assert (err.value.kind, err.value.dgx_error) == (
        "openai:openai_bad_json",
        "dgx_unreachable",
    )
    assert err.value.detail == {
        "fallback_error_detail": {"body": "not json at all"},
        "fallback_chain": [
            {
                "provider": "openai",
                "kind": "openai_bad_json",
                "detail": {"body": "not json at all"},
            },
        ],
    }


# --- Live gate (openai-cloud-fallback 3.2): high-risk rows before enabling OpenAI on trim parse ---

_SELF_CONTRADICTION_NOTES = (
    "trim to 10–18, the ragdoll at 0:37 is why I saved it",
    "trim 1s off the end, the ending is the whole point",
    "trim 2s off the start, the opening is the funniest part",
    "lose the first 3 seconds, the start is the whole joke",
    "cut the last 4 seconds, the end is where it pays off",
)
_KEEP_MOMENT_NOTES = (
    "trim 2s off the start, the kill at 0:10 is the point",
    "keep 0:05 to 0:15, the clutch is at 0:12",
)
_NEGATED_NOTES = tuple(
    row[0] for row in TABLE if row[0].startswith(("dont", "don't", "do not", "no "))
)
_TABLE_BY_NOTE = {row[0]: row for row in TABLE}

# Rows looked up from test_edit_intent.TABLE so expectations stay in one place.
OPENAI_SMOKE_NOTES = (
    *GEMINI_SMOKE_NOTES,
    *_SELF_CONTRADICTION_NOTES,
    *_KEEP_MOMENT_NOTES,
    *_NEGATED_NOTES,
)
OPENAI_SMOKE = [_TABLE_BY_NOTE[note] for note in OPENAI_SMOKE_NOTES]
OPENAI_SMOKE_CASES = [(*row, rep) for row in OPENAI_SMOKE for rep in (1, 2)]


def test_openai_smoke_rows_cover_every_gate_group() -> None:
    assert len(set(OPENAI_SMOKE_NOTES)) == len(OPENAI_SMOKE_NOTES) == 14
    assert set(_SELF_CONTRADICTION_NOTES) <= DECLINED_NOTES
    assert len(_SELF_CONTRADICTION_NOTES) == 5
    assert len(_KEEP_MOMENT_NOTES) == 2
    assert all(_TABLE_BY_NOTE[n][2] is not None for n in _KEEP_MOMENT_NOTES)
    assert len(_NEGATED_NOTES) == 4
    assert all(_TABLE_BY_NOTE[n][2] is None for n in _NEGATED_NOTES)
    assert len(OPENAI_SMOKE_CASES) == 28


@pytest.mark.slow
@pytest.mark.parametrize(
    ("note", "length", "expected", "note_left", "rep"),
    OPENAI_SMOKE_CASES,
    ids=[f"{row[0]} [rep {row[4]}]" for row in OPENAI_SMOKE_CASES],
)
def test_live_openai_smoke(
    note: str,
    length: float,
    expected: tuple[float, float] | None,
    note_left: bool,
    rep: int,
) -> None:
    key = os.environ.get("SQUADCAM_INTENT_LIVE_OPENAI_KEY")
    if not key:
        pytest.skip("SQUADCAM_INTENT_LIVE_OPENAI_KEY not set")
    # Build Settings explicitly because conftest.py blanks SQUADCAM_OPENAI_API_KEY_PAID.
    settings = Settings(openai_api_key_paid=key, openai_intent_enabled=True)
    diag: dict[str, Any] = {}
    content = openai_client.chat(
        intent_messages(note, length),
        settings,
        diag,
        timeout_s=settings.edit_intent_timeout_s,
        label=f"intent-smoke rep={rep}",
    )
    assert content is not None, diag
    raw = detect._parse_content(content)
    assert raw is not None, {"content": content, **diag}
    _check(validate_intent(raw, note, length), expected, note_left, note)
