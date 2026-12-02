"""Tripwires for conftest.py's isolation from the live `.env` and the live data
root derived from SQUADCAM_DATA_ROOT (see the conftest docstring for why each
layer exists)."""

import importlib
import os
import pkgutil
import sys
from pathlib import Path

import pytest
from conftest import PROD_ROOT, TEST_DATA_ROOT

import squadcam_backend
from squadcam_backend import config, db
from squadcam_backend.config import Settings, get_settings


def _path_values(settings: Settings) -> dict[str, Path]:
    fields = {name: getattr(settings, name) for name in type(settings).model_fields}
    props = {
        name: getattr(settings, name)
        for name in ("renditions_dir", "thumbnails_dir", "trim_originals_dir")
    }
    return {k: v for k, v in {**fields, **props}.items() if isinstance(v, Path)}


def _all_app_modules() -> list[str]:
    names = []
    for info in pkgutil.iter_modules(squadcam_backend.__path__):
        name = f"{squadcam_backend.__name__}.{info.name}"
        importlib.import_module(name)
        names.append(name)
    return names


def _require_prod_root() -> str:
    if PROD_ROOT is None:
        pytest.skip("no .env: no live data root to guard")
    return PROD_ROOT


def _is_under_root(path: str, root: str) -> bool:
    return path == root or path.startswith(root + os.sep)


def test_settings_paths_are_never_under_prod():
    assert get_settings().db_path.is_relative_to(TEST_DATA_ROOT)
    root = _require_prod_root()
    for label, settings in (
        ("Settings()", Settings()),
        ("get_settings()", get_settings()),
        ("db._settings", db._settings),
        # A test's usual shape: a few flags set, the paths left to the defaults.
        ("Settings(detect_enabled=True)", Settings(detect_enabled=True)),
    ):
        for name, path in _path_values(settings).items():
            assert not _is_under_root(str(path), root), f"{label}.{name} = {path}"


def test_every_module_engine_is_outside_prod():
    """db.engine and every module's own `from .db import engine` binding."""
    root = _require_prod_root()
    checked = 0
    for name in _all_app_modules():
        engine = getattr(sys.modules[name], "engine", None)
        if engine is None or not hasattr(engine, "url"):
            continue
        checked += 1
        database = engine.url.database or ""
        assert not _is_under_root(database, root), f"{name}.engine -> {database}"
    assert checked >= 2  # db itself plus at least one importer, or the walk found nothing


def test_repo_env_file_does_not_leak_into_settings():
    # Settings() must equal a Settings built with no env file at all: nothing it
    # holds came from the repo .env (paths, flags, URLs, or credentials).
    assert Settings().model_dump() == Settings(_env_file=None).model_dump()
    assert config.Settings.model_config.get("env_file") is None


def test_repo_env_values_are_not_what_tests_see():
    """Concrete form of the above against this checkout's own `.env`: no non-empty
    value it sets reaches a bare Settings() (unless it is also the default)."""
    env_file = config._ENV_FILE
    if not env_file.is_file():
        pytest.skip("no repo .env in this checkout")
    from dotenv import dotenv_values

    with_env = Settings(_env_file=env_file)
    bare = Settings()
    default = Settings(_env_file=None)
    prefix = config.Settings.model_config.get("env_prefix", "")
    for key, value in dotenv_values(env_file).items():
        field = key.lower().removeprefix(prefix.lower())
        if not value or field not in Settings.model_fields or key in os.environ:
            continue  # blank, unknown, or overridden by conftest / the dev's shell
        if getattr(with_env, field) == getattr(default, field):
            continue  # the .env value is the default: nothing to tell apart
        assert getattr(bare, field) != getattr(with_env, field), f"{key} leaked from .env"


@pytest.mark.parametrize(
    ("event", "build_args"),
    [
        ("open", lambda r: (f"{r}/app_data/killfeed.db", "wb", 0)),
        ("open", lambda r: (f"{r}/x.mp4", None, os.O_WRONLY | os.O_CREAT)),
        ("os.mkdir", lambda r: (f"{r}/app_data/media/renditions", 0o777, -1)),
        ("os.remove", lambda r: (f"{r}/app_data/media/trim_originals/1-2.mp4", -1)),
        ("os.rename", lambda r: ("/tmp/part", f"{r}/devon/a.mp4", -1, -1)),
        ("shutil.copyfile", lambda r: ("/tmp/a", f"{r}/a.mp4")),
        ("sqlite3.connect", lambda r: (f"{r}/app_data/killfeed.db",)),
        ("subprocess.Popen", lambda r: ("ffmpeg", ["ffmpeg", "-i", "x", f"{r}/r.mp4"], None, None)),
    ],
)
def test_audit_hook_refuses_prod_writes(event, build_args):
    root = _require_prod_root()
    # sys.audit raises the event without performing the operation, so a missing
    # hook fails this test instead of writing to prod.
    with pytest.raises(PermissionError, match="test isolation"):
        sys.audit(event, *build_args(root))


def test_audit_hook_allows_prod_reads_and_other_writes(tmp_path):
    root = _require_prod_root()
    sys.audit("open", f"{root}/app_data/killfeed.db.pre-overnight", "rb", 0)
    sys.audit("open", str(tmp_path / "x"), "wb", 0)
    sys.audit("os.mkdir", str(tmp_path / "d"), 0o777, -1)
