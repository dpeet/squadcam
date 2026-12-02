"""Unit tests for `dgx_http`: User-Agent format, header merging, version fallback."""

from __future__ import annotations

import importlib
import importlib.metadata
import re

from squadcam_backend import dgx_http
from squadcam_backend.dgx_http import VERSION, dgx_request, user_agent


def test_user_agent_format() -> None:
    assert VERSION == importlib.metadata.version("squadcam_backend")
    assert user_agent("detect") == f"squadcam/{VERSION} (detect)"
    assert user_agent("rg-bringup") == f"squadcam/{VERSION} (rg-bringup)"


def test_dgx_request_merges_headers_and_user_agent_wins() -> None:
    req = dgx_request(
        "http://dgx:8444/v1/chat/completions",
        "bench",
        data=b"{}",
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer none",
            "user-agent": "Python-urllib/3.14",
        },
        method="POST",
    )
    assert req.full_url == "http://dgx:8444/v1/chat/completions"
    assert req.data == b"{}"
    assert req.get_method() == "POST"
    assert req.get_header("Content-type") == "application/json"
    assert req.get_header("Authorization") == "Bearer none"
    assert req.get_header("User-agent") == f"squadcam/{VERSION} (bench)"
    assert [k for k in req.headers if k.lower() == "user-agent"] == ["User-agent"]


def test_version_falls_back_to_unknown_when_package_missing(monkeypatch) -> None:
    def _missing(name: str) -> str:
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", _missing)
    importlib.reload(dgx_http)
    try:
        assert dgx_http.VERSION == "unknown"
        assert dgx_http.user_agent("asr") == "squadcam/unknown (asr)"
    finally:
        monkeypatch.undo()
        importlib.reload(dgx_http)


def test_bench_session_key_is_one_router_session_per_process() -> None:
    key = dgx_http.bench_session_key()
    assert key == dgx_http.bench_session_key()  # every call in a run shares it
    assert re.fullmatch(r"squadcam:bench:\d+", key)
    assert re.fullmatch(r"[A-Za-z0-9._:-]{1,64}", key)  # router-next's affinity charset
