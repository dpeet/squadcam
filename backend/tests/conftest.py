"""Test isolation from the live credentials the dev/prod `.env` carries.

The `.env` config.py loads carries REAL secrets, and pydantic-settings fills any
field a test's `Settings(...)` leaves unset from that file. On 2026-09-08 that
silently made test Settings `slack_configured=True` with the live bot token, so
call_vlm's swap-alert path posted ~24 real messages to the #kill-feed channel
during a plain `pytest` run.

Blanking the credential vars in the process env neutralizes it: pydantic-settings
ranks the env source above the dotenv, and — because `env_ignore_empty` defaults
False — an empty env value is a real "" that wins, so the `*_configured` properties
read False regardless of what a given Settings() omits. (If anyone sets
`env_ignore_empty=True` on Settings later, empty env vars would fall through to the
dotenv again and this protection would silently lapse — the guard tests
test_bare_settings_never_carries_live_slack_creds /
test_bare_settings_never_carries_live_detection_creds are the tripwire for that.)
Runs at import — pytest imports conftest.py before collecting this directory's test
modules, so it lands before any module-level Settings() constant.

Scope widened 2026-09-08 (env-unification): config.py now anchors `env_file` to the
repo-root `.env`, which — unlike the old backend/.env — carries live SQUADCAM_DGX_BASE_URL,
SQUADCAM_GEMINI_API_KEY, SQUADCAM_ASR_BASE_URL and SQUADCAM_SLACK_OWNER_USER_ID. So a bare Settings()
would otherwise read dgx/gemini/asr_configured=True (and a live owner id), and a
non-live path could hit the live DGX, egress a clip to Gemini, DM the real owner, or
hit SteamGridDB. Blanking every outbound-call trigger below makes each `*_configured`
property False and every credential empty. The opt-in `slow` live test
test_asr.test_transcribe_live_dgx reads a DEDICATED var, SQUADCAM_ASR_LIVE_URL (not the
blanked SQUADCAM_ASR_BASE_URL), so it stays runnable when a dev sets it explicitly.

Paths (2026-09-26): the root `.env` also sets SQUADCAM_DB_PATH / SQUADCAM_MEDIA_ROOT /
SQUADCAM_RESILIO_ROOT to the live data root (SQUADCAM_DATA_ROOT), and db.py builds its
module-level engine from them at import. So every test Settings(), get_settings(),
and each module's `from .db import engine` pointed at the prod DB and media, and a
test that forgot one monkeypatch could read or overwrite prod state. Below, before
any app module is imported: (1) PROD_ROOT is derived from SQUADCAM_DATA_ROOT in the
process env or the repo-root `.env` file (None when no `.env` exists in a public
checkout; raises at import if `.env` exists without a usable SQUADCAM_DATA_ROOT);
(2) the three paths are forced to a per-session temp dir (env outranks dotenv, and a
blank-looking value can't fall through); (3) the `.env` file is switched off for
Settings entirely, because each new `.env` key has leaked into tests before anyone
noticed (the credential list above grew one review at a time) — a test gets config
defaults plus what it passes; (4) when PROD_ROOT is set, an audit hook refuses any
write-shaped call (open for writing, mkdir/link/rename/remove/chmod/utime, copy/move
targets, sqlite3.connect, a subprocess argv) on a path under PROD_ROOT, as a backstop
for a path built by hand. Reads stay allowed because
test_db.test_init_db_against_pre_overnight_backup copies the real backup on
purpose. os.stat/lstat are not audit events, so (2) is what keeps a stat off prod.
tests/test_isolation.py is the tripwire for all layers.
"""

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path


def not_none[T](value: T | None) -> T:
    """Assert-narrow a `Session.get`/lookup result the caller knows exists (a
    row it just inserted or committed in this same test). Centralizes the
    `Model | None` -> `Model` narrowing ty needs at these call sites — see
    docs/todo (ty-check-tests cleanup, 2026-09-26).
    """
    assert value is not None
    return value


_REPO_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


def _read_dotenv_key(env_file: Path, key: str) -> str | None:
    """Read one KEY=VALUE entry directly from a `.env` file without importing
    Settings or executing the file."""
    found: str | None = None
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        name, sep, value = line.partition("=")
        if not sep or name.strip() != key:
            continue
        value = value.strip()
        if value and value[0] in ("'", '"'):
            quote = value[0]
            end = value.find(quote, 1)
            value = value[1:end] if end != -1 else value[1:]
        else:
            value = value.split("#", 1)[0].strip()
        found = value.strip()
    return found


def _resolve_prod_root(env_file: Path) -> str | None:
    """Derive the live data root from SQUADCAM_DATA_ROOT (process env, else
    repo-root `.env`). No `.env` means a public checkout with no live root; a
    `.env` without a usable key refuses to run tests unguarded."""
    raw = os.environ.get("SQUADCAM_DATA_ROOT", "").strip()
    if not raw:
        if not env_file.is_file():
            return None
        raw = (_read_dotenv_key(env_file, "SQUADCAM_DATA_ROOT") or "").strip()
        if not raw:
            raise RuntimeError(
                f"{env_file} exists but has no usable SQUADCAM_DATA_ROOT; "
                "set SQUADCAM_DATA_ROOT in .env or the environment so tests "
                "cannot write to the live data root"
            )
    resolved = Path(raw).expanduser().resolve()
    if resolved == Path("/"):
        raise RuntimeError(
            "SQUADCAM_DATA_ROOT resolved to '/'; set it to the live data root directory"
        )
    return str(resolved)


PROD_ROOT: str | None = _resolve_prod_root(_REPO_ENV_FILE)


for _var in (
    "SQUADCAM_SLACK_BOT_TOKEN",
    "SQUADCAM_SLACK_APP_TOKEN",
    "SQUADCAM_SLACK_CHANNEL",
    "SQUADCAM_SLACK_OWNER_USER_ID",  # root .env carries a live owner id; a test with an
    # unset owner_id must fall back to the channel, not DM the real owner.
    "SQUADCAM_DGX_BASE_URL",
    "SQUADCAM_GEMINI_API_KEY",
    "SQUADCAM_GEMINI_API_KEY_PAID",  # root .env carries the paid-tier key too (2026-09-26)
    "SQUADCAM_OPENAI_API_KEY_PAID",  # root .env carries the paid OpenAI fallback key
    "SQUADCAM_ASR_BASE_URL",
    "SQUADCAM_STEAMGRIDDB_KEY",  # gates the outbound cover-art fetch (covers.py) on
    # truthiness — blank so a bare Settings() can't call SteamGridDB in a test.
):
    os.environ[_var] = ""
# A flag exported in a dev shell must never let a test place a real RG hold; "false",
# not "", because a blank string fails bool parsing.
os.environ["SQUADCAM_RG_BRINGUP_ENABLED"] = "false"

if "squadcam_backend.db" in sys.modules:
    # db.py's engine is already bound to whatever the env said at its import.
    raise RuntimeError("conftest.py ran after squadcam_backend.db was imported")

TEST_DATA_ROOT = Path(tempfile.mkdtemp(prefix="kf-tests-"))
atexit.register(shutil.rmtree, TEST_DATA_ROOT, ignore_errors=True)
for _var, _sub in (
    ("SQUADCAM_DB_PATH", "app_data/killfeed.db"),
    ("SQUADCAM_MEDIA_ROOT", "app_data/media"),
    ("SQUADCAM_RESILIO_ROOT", "drop"),
):
    os.environ[_var] = str(TEST_DATA_ROOT / _sub)

# Imported only now: the env above must be set before any app module loads.
from squadcam_backend import config as _config

_config.Settings.model_config["env_file"] = None
_config.get_settings.cache_clear()

# Write-shaped audit events and the argument index holding the path(s) they write.
_WRITE_EVENTS = {
    "os.mkdir": (0,), "os.link": (0, 1), "os.symlink": (1,), "os.rename": (0, 1),
    "os.remove": (0,), "os.rmdir": (0,), "os.chmod": (0,), "os.chown": (0,),
    "os.utime": (0,), "os.truncate": (0,), "shutil.copyfile": (1,), "shutil.copytree": (1,),
    "shutil.move": (0, 1), "shutil.rmtree": (0,), "sqlite3.connect": (0,),
}


def _under_prod(value: object) -> bool:
    if PROD_ROOT is None:
        return False
    if isinstance(value, (str, bytes, os.PathLike)):
        try:
            path = os.fsdecode(value)
        except (TypeError, ValueError):
            return False
        return path == PROD_ROOT or path.startswith(PROD_ROOT + os.sep)
    return False


def prod_write_guard(event: str, args: tuple) -> None:
    """sys.addaudithook callback: raise PermissionError on a write-shaped event whose
    target is under PROD_ROOT. Never hooks compile/exec, whose args carry source text
    that can contain the path literal."""
    if PROD_ROOT is None:
        return
    if event == "open":
        path, mode, flags = (tuple(args) + (None, None, 0))[:3]
        writes = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
            isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)
        )
        hit = path if writes and _under_prod(path) else None
    elif event == "subprocess.Popen":
        argv = args[1] if len(args) > 1 else None
        items = argv if isinstance(argv, (list, tuple)) else [argv]
        hit = next((a for a in items if _under_prod(a)), None)
    elif event in _WRITE_EVENTS:
        hit = next((args[i] for i in _WRITE_EVENTS[event] if i < len(args) and _under_prod(args[i])), None)
    else:
        return
    if hit is not None:
        raise PermissionError(f"test isolation: {event} on a prod path {os.fsdecode(hit)!r}")


if PROD_ROOT is not None:
    sys.addaudithook(prod_write_guard)
