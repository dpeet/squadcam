from __future__ import annotations

from pathlib import Path

import pytest

from squadcam_backend.config import Settings


def test_kf_env_var_raises_system_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KF_SLACK_BOT_TOKEN", "xoxb-test-token")
    with pytest.raises(SystemExit) as exc_info:
        Settings(_env_file=None)
    msg = str(exc_info.value)
    assert "KF_SLACK_BOT_TOKEN" in msg
    assert "os.environ" in msg
    assert "SQUADCAM_" in msg


def test_kf_dotenv_file_raises_system_exit_without_secrets(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    secret_token = "xoxb-verysecrettoken12345"
    secret_key = "AIza" + "SySecretGeminiKey67890"
    env_file.write_text(
        f"KF_SLACK_BOT_TOKEN={secret_token}\nKF_GEMINI_API_KEY={secret_key}\n",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit) as exc_info:
        Settings(_env_file=env_file)
    msg = str(exc_info.value)
    assert "KF_SLACK_BOT_TOKEN" in msg
    assert "KF_GEMINI_API_KEY" in msg
    assert secret_token not in msg
    assert secret_key not in msg
    assert "SQUADCAM_" in msg
    assert str(env_file) in msg


def test_clean_env_with_squadcam_only_file(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("SQUADCAM_RENDITION_HEIGHT=1080\n", encoding="utf-8")
    settings = Settings(_env_file=env_file)
    assert settings.rendition_height == 1080


def test_env_file_none_skips_file_check(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("KF_SLACK_BOT_TOKEN=secret\n", encoding="utf-8")
    monkeypatch.setitem(Settings.model_config, "env_file", env_file)  # ty: ignore[invalid-argument-type]
    settings = Settings(_env_file=None)
    assert settings is not None
    with pytest.raises(SystemExit) as exc_info:
        Settings()
    assert "KF_SLACK_BOT_TOKEN" in str(exc_info.value)
