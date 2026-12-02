"""scripts/dev-harness.sh's DB and filesystem guards, run against temp paths only.

The script stops after its function definitions when sourced, so each test sources
it in a bash subprocess, points the function's globals (DEV_DB, SCRATCH_PREFIX, …) at
pytest's tmp_path, and calls one function. Nothing here launches the harness, backs
up the live DB or touches the live media root."""

import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest
from conftest import not_none
from sqlmodel import Session, SQLModel, create_engine, select

from squadcam_backend.models import Clip, ClipEditRequest, ClipStatus, EditStatus

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "dev-harness.sh"

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("sqlite3") is None,
    reason="the harness needs bash and the sqlite3 CLI",
)


def _source_and_run(snippet: str, *args: str) -> subprocess.CompletedProcess:
    """Source the script (functions only) and run `snippet`; `args` are $2, $3, …"""
    return subprocess.run(
        ["bash", "-c", f'source "$1"; {snippet}', "harness-test", str(SCRIPT), *args],
        capture_output=True, text=True, check=False,
    )


@pytest.fixture
def dev_db(tmp_path):
    """A copy-shaped dev DB with the app's real schema and one row per state."""
    path = tmp_path / "squadcam.dev.db"
    engine = create_engine(f"sqlite:///{path}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        for i, status in enumerate([ClipStatus.QUEUED, ClipStatus.PROCESSING,
                                    ClipStatus.READY, ClipStatus.READY, ClipStatus.READY,
                                    ClipStatus.READY]):
            s.add(Clip(owner_user_id=1, original_filename=f"c{i}.mp4",
                       original_path=f"/drop/c{i}.mp4", status=status,
                       detection_next_retry_at=datetime(2026, 10, 14, 23, 0)))
        s.commit()
        # One request per clip, because only one active request is allowed per clip.
        for clip_id, status in [(3, EditStatus.QUEUED), (4, EditStatus.RUNNING),
                                (5, EditStatus.DONE), (6, EditStatus.FAILED)]:
            s.add(ClipEditRequest(clip_id=clip_id, original_filename=f"c{clip_id - 1}.mp4",
                                  kind="auto_edit", source="web", status=status,
                                  error="earlier failure" if status == EditStatus.FAILED
                                  else None))
        s.commit()
    yield engine
    engine.dispose()


def _neutralize(engine, path: Path, stages: str) -> None:
    engine.dispose()
    done = _source_and_run('DEV_DB="$2"; neutralize_dev_db "$3"', str(path), stages)
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("stages", ["0", "1"])
def test_every_mode_fails_the_copied_in_flight_work(dev_db, tmp_path, stages):
    _neutralize(dev_db, tmp_path / "squadcam.dev.db", stages)
    with Session(dev_db) as s:
        clips = {c.id: c for c in s.exec(select(Clip))}
        requests = {r.clip_id: r for r in s.exec(select(ClipEditRequest))}
    for clip_id in (1, 2):  # QUEUED, PROCESSING: startup would requeue and re-encode them
        assert clips[clip_id].status == ClipStatus.FAILED
        assert clips[clip_id].error == "dev harness: copied mid-pipeline"
    assert clips[3].status == ClipStatus.READY and clips[3].error is None
    for clip_id in (3, 4):  # QUEUED, RUNNING: the edit runner would claim them
        req = requests[clip_id]
        assert req.status == EditStatus.FAILED
        assert req.error == "dev harness: cancelled in-flight request"
        assert req.stage == "failed" and req.stage_label == "Failed"
        assert req.finished_at is not None
    assert requests[5].status == EditStatus.DONE and requests[5].error is None
    assert requests[6].error == "earlier failure"


def test_only_a_stage_switch_stamps_detection(dev_db, tmp_path):
    path = tmp_path / "squadcam.dev.db"
    _neutralize(dev_db, path, "0")
    with Session(dev_db) as s:
        clip = not_none(s.get(Clip, 3))
        # Detection is off in the default mode, so nothing re-detects; leave it alone.
        assert clip.detection_attempted_at is None
        assert clip.detection_next_retry_at is not None
    _neutralize(dev_db, path, "1")
    with Session(dev_db) as s:
        clip = not_none(s.get(Clip, 3))
        assert clip.detection_attempted_at is not None
        assert clip.detection_next_retry_at is None


def test_neutralize_runs_unconditionally_before_the_worker_starts():
    lines = SCRIPT.read_text().splitlines()
    call = lines.index('neutralize_dev_db "$STAGES"')  # a bare statement: every mode
    start = next(i for i, line in enumerate(lines) if line.startswith("tmux new-session"))
    assert call < start


@pytest.mark.parametrize("alias", ["link", "dotdot", "slash", "inside"])
def test_every_mode_refuses_a_caller_media_root_that_is_the_live_one(tmp_path, alias):
    live = tmp_path / "app_data" / "media"
    live.mkdir(parents=True)
    (tmp_path / "media-link").symlink_to(live)
    caller = {"link": tmp_path / "media-link",
              "dotdot": f"{tmp_path}/app_data/renditions/../media",
              "slash": f"{live}/",
              "inside": tmp_path / "media-link" / "scratch"}[alias]
    snippet = 'LIVE_MEDIA_ROOT="$2"; SQUADCAM_DEV_MEDIA_ROOT="$3"; refuse_live_media_root'
    refused = _source_and_run(snippet, str(live), str(caller))
    assert refused.returncode == 1
    assert "the live media root" in refused.stdout
    scratch = tmp_path / "scratch-media"
    scratch.mkdir()
    assert _source_and_run(snippet, str(live), str(scratch)).returncode == 0
    # A sibling whose name merely starts with the live path is not inside it.
    assert _source_and_run(snippet, str(live), f"{live}-scratch").returncode == 0


@pytest.mark.parametrize("relation", ["app_data", "player", "root", "data", "relative"])
def test_a_caller_media_root_overlapping_the_live_data_tree_is_refused(tmp_path, relation):
    data = tmp_path / "killfeed"
    live = data / "app_data" / "media"
    live.mkdir(parents=True)
    (data / "atlas").mkdir()
    work = tmp_path / "work"
    work.mkdir()
    # A relative alias resolves against the caller's cwd, which _source_and_run inherits.
    caller = {"app_data": data / "app_data", "player": data / "atlas" / "x", "root": "/",
              "data": data, "relative": "../killfeed/atlas"}[relation]
    snippet = ('cd "$5"; LIVE_DATA_ROOT="$2"; LIVE_MEDIA_ROOT="$3"; SQUADCAM_DEV_MEDIA_ROOT="$4"; '
               'refuse_live_media_root')
    refused = _source_and_run(snippet, str(data), str(live), str(caller), str(work))
    assert refused.returncode == 1
    assert "overlaps the live data tree" in refused.stdout
    scratch = tmp_path / "scratch-media"
    scratch.mkdir()
    assert _source_and_run(snippet, str(data), str(live), str(scratch), str(work)).returncode == 0
    assert _source_and_run(snippet, str(data), str(live), "../scratch-media",
                           str(work)).returncode == 0


def test_relative_overrides_resolve_once_against_the_callers_cwd(tmp_path):
    """The checks run in the caller's cwd but the backend after `cd backend`, so the
    script must carry the resolved absolute path, not the raw relative string."""
    work = tmp_path / "a" / "b"
    work.mkdir(parents=True)
    snippet = ('SQUADCAM_DEV_RESILIO_ROOT=../drop SQUADCAM_DEV_MEDIA_ROOT=../../media; source "$1"; '
               'printf "%s|%s|%s|%s" "$RESILIO_ROOT" "$MEDIA_ROOT" '
               '"$SQUADCAM_DEV_RESILIO_ROOT" "$SQUADCAM_DEV_MEDIA_ROOT"')
    done = subprocess.run(
        ["bash", "-c", snippet, "harness-test", str(SCRIPT)],
        capture_output=True, text=True, check=False, cwd=work,
    )
    assert done.returncode == 0, done.stderr
    drop, media = str(tmp_path / "a" / "drop"), str(tmp_path / "media")
    assert done.stdout.split("|") == [drop, media, drop, media]


@pytest.mark.parametrize("relation", ["same", "inside", "contains", "root", "link"])
def test_a_caller_drop_overlapping_the_live_data_tree_is_refused(tmp_path, relation):
    data = tmp_path / "killfeed"
    (data / "atlas").mkdir(parents=True)
    (tmp_path / "drop-link").symlink_to(data / "atlas")
    caller = {"same": data, "inside": data / "atlas", "contains": tmp_path, "root": "/",
              "link": tmp_path / "drop-link"}[relation]
    snippet = 'LIVE_DATA_ROOT="$2"; SQUADCAM_DEV_RESILIO_ROOT="$3"; refuse_live_resilio_root'
    refused = _source_and_run(snippet, str(data), str(caller))
    assert refused.returncode == 1
    assert "overlaps the live data tree" in refused.stdout
    scratch = tmp_path / "scratch-drop"
    scratch.mkdir()
    assert _source_and_run(snippet, str(data), str(scratch)).returncode == 0
    assert _source_and_run(snippet, str(data), f"{data}-scratch").returncode == 0


@pytest.mark.parametrize("alias", ["symlink", "hardlink"])
def test_a_dev_db_that_is_the_live_db_is_refused(tmp_path, alias):
    live = tmp_path / "app_data" / "killfeed.db"
    live.parent.mkdir()
    live.write_bytes(b"live")
    dev = tmp_path / "dev" / "squadcam.dev.db"
    dev.parent.mkdir()
    if alias == "symlink":
        dev.symlink_to(live)
    else:
        dev.hardlink_to(live)
    snippet = 'DEV_DB="$2"; LIVE_DB="$3"; refuse_live_dev_db'
    refused = _source_and_run(snippet, str(dev), str(live))
    assert refused.returncode == 1
    assert "is the live DB" in refused.stdout
    other = tmp_path / "dev" / "copy.db"
    other.write_bytes(b"live")  # a real copy with the same bytes passes
    assert _source_and_run(snippet, str(other), str(live)).returncode == 0
    assert _source_and_run(snippet, str(tmp_path / "missing.db"), str(live)).returncode == 0


def test_the_dev_db_check_precedes_reuse_and_neutralize():
    lines = SCRIPT.read_text().splitlines()
    check = lines.index("refuse_live_dev_db || exit 1")
    assert check < lines.index('if [[ "$REUSE" == "1" && -f "$DEV_DB" ]]; then')
    assert check < lines.index('neutralize_dev_db "$STAGES"')
    assert lines.index("refuse_live_resilio_root || exit 1") < check


def test_sweep_scratch_skips_a_symlinked_scratch_entry(tmp_path):
    dev = tmp_path / "dev"
    dev.mkdir()
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / ".harness-owned").touch()  # even a marked target is never followed
    (target / "keep.mp4").write_bytes(b"keep")
    (dev / "scratch-20261014-000000").symlink_to(target)
    stale = dev / "scratch-20261014-000001"
    stale.mkdir()
    (stale / ".harness-owned").touch()

    done = _source_and_run('SCRATCH_PREFIX="$2"; sweep_scratch', f"{dev}/scratch-")

    assert done.returncode == 0, done.stderr
    assert "Skipping symlinked" in done.stdout
    assert (target / "keep.mp4").read_bytes() == b"keep"
    assert (target / ".harness-owned").exists()
    assert (dev / "scratch-20261014-000000").is_symlink()
    assert not stale.exists()  # a real stale scratch is still swept


def test_a_symlinked_dev_dir_into_the_live_tree_is_refused_before_any_write(tmp_path):
    """The script's own roots (empty drop, scratch) are checked resolved too, because a
    `dev/` symlinked into a player's folder would carry them into the live tree."""
    live = tmp_path / "live"
    (live / "app_data" / "media").mkdir(parents=True)
    (live / "atlas").mkdir()
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    text = SCRIPT.read_text()
    for name, value in (("LIVE_DATA_ROOT", live), ("LIVE_MEDIA_ROOT", live / "app_data" / "media"),
                        ("LIVE_DB", tmp_path / "missing.db")):
        text = "\n".join(f'{name}="{value}"' if line.startswith(f"{name}=") else line
                         for line in text.splitlines())
    (repo / "scripts" / "dev-harness.sh").write_text(text)
    (repo / "dev").symlink_to(live / "atlas")
    for env in ({}, {"SQUADCAM_DEV_AUTO_EDIT": "1"}):
        done = subprocess.run(["bash", str(repo / "scripts" / "dev-harness.sh")], cwd=tmp_path,
                              env={"PATH": "/usr/bin:/bin", **env},
                              capture_output=True, text=True, check=False)
        assert done.returncode == 1 and "overlaps the live data tree" in done.stdout, done.stdout
    assert list((live / "atlas").iterdir()) == []


@pytest.mark.parametrize("stages", ["0", "1"])
def test_every_mode_publishes_the_copied_ready_clips(dev_db, tmp_path, stages):
    # A READY clip prod was still analyzing must not be finished (its stages run
    # against the live media root) by worker._finish_unpublished in the dev backend.
    _neutralize(dev_db, tmp_path / "squadcam.dev.db", stages)
    with Session(dev_db) as s:
        clips = {c.id: c for c in s.exec(select(Clip))}
    assert all(clips[i].published_at is not None for i in (3, 4, 5, 6))
    assert clips[1].published_at is None and clips[2].published_at is None  # now FAILED


def test_a_copy_from_before_the_publish_gate_is_neutralized_without_it(dev_db, tmp_path):
    # Prod's DB before the deploy has no published_at; init_db adds and backfills it.
    path = tmp_path / "squadcam.dev.db"
    dev_db.dispose()
    with dev_db.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE clips DROP COLUMN published_at")
    _neutralize(dev_db, path, "0")
    with dev_db.connect() as conn:
        statuses = [r[0] for r in conn.exec_driver_sql("SELECT status FROM clips ORDER BY id")]
    assert statuses[:2] == ["FAILED", "FAILED"]


@pytest.mark.parametrize("key", [
    "SQUADCAM_GEMINI_API_KEY", "SQUADCAM_GEMINI_API_KEY_PAID", "SQUADCAM_OPENAI_API_KEY_PAID",
])
def test_backend_command_blanks_every_cloud_key_in_every_mode(key):
    # An empty process var overrides the root .env's live value; the stage switches
    # only ever re-add the DGX/ASR URLs, so the blank must sit in the unconditional part.
    text = SCRIPT.read_text()
    cmd = text[text.index('BACKEND_CMD="'):text.index("uv run backend\"")]
    assert f" {key}= " in cmd


def _dotenv_value(tmp_path, line: str, key: str = "K") -> str:
    (tmp_path / ".env").write_text(line + "\n")
    result = _source_and_run('REPO="$2"; dotenv_value "$3"', str(tmp_path), key)
    assert result.returncode == 0, result.stderr
    return result.stdout.rstrip("\n")


@pytest.mark.parametrize(("line", "want"), [
    ("K=plain", "plain"),
    ("K=plain # inline comment", "plain"),
    ("K='a b c'", "a b c"),
    ('K="a b"', "a b"),
    ("K='a # b'", "a # b"),
    ('K="a # b" # trailing', "a # b"),
    ("K=", ""),
    ("OTHER=x", ""),
])
def test_dotenv_value_returns_the_full_value(tmp_path, line, want):
    assert _dotenv_value(tmp_path, line) == want
