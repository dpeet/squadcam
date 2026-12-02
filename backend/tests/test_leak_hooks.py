"""End-to-end tests for scripts/hooks/{pre-commit,commit-msg,pre-push}.

All tests run against temporary git repositories, a temporary local bare
remote, a temporary SQLite database, a temporary `.env`, and a temporary
denylist directory populated with strictly fake terms — never touching live
data, `.env`, `~/.config/squadcam-public/`, or the real repo's git config.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOKS_SRC = REPO_ROOT / "scripts" / "hooks"
SCAN_SCRIPT = REPO_ROOT / "scripts" / "leak_scan.py"
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build_denylist.py"
BACKEND_DIR = REPO_ROOT / "backend"

# Minimal non-UTF-8 PNG bytes for unallowlisted binary/image tests.
FAKE_PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe\xfd"


def _base_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for key in (
        "SQUADCAM_DB_PATH",
        "SQUADCAM_LEAK_LISTS_DIR",
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "VIRTUAL_ENV",
    ):
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def _git(
    repo: Path,
    *args: str,
    env: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        text=True,
        capture_output=True,
        env=_base_env(env),
        check=check,
    )


def _create_fake_db(db_path: Path) -> Path:
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                gamertag TEXT NOT NULL,
                real_name TEXT NOT NULL,
                tz TEXT NOT NULL DEFAULT 'UTC',
                resilio_folder TEXT NOT NULL,
                login TEXT,
                slack_user_id TEXT
            );
            CREATE TABLE gamertags (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                platform TEXT NOT NULL,
                tag TEXT NOT NULL
            );
            CREATE TABLE games (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                slack_channel TEXT
            );
            """
        )
        conn.execute(
            "INSERT INTO users (gamertag, real_name, resilio_folder, login, slack_user_id) "
            "VALUES (?, ?, ?, ?, ?)",
            ("FakeTagger99", "Zorblax Prime", "quuxhost", "zorblax@example.invalid", "UFAKE0001"),
        )
        conn.execute(
            "INSERT INTO gamertags (user_id, platform, tag) VALUES (?, ?, ?)",
            (1, "pc", "FakeTagger99"),
        )
        conn.execute(
            "INSERT INTO games (name, slack_channel) VALUES (?, ?)",
            ("Game Alpha", "CFAKE0001"),
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def _setup_hooked_repo(tmp_path: Path) -> tuple[Path, Path, Path, dict[str, str]]:
    """Create a temp git repo with copied hooks, a local bare remote, and fake lists."""
    remote = tmp_path / "remote.git"
    subprocess.run(
        ["git", "init", "--bare", str(remote)],
        text=True,
        capture_output=True,
        env=_base_env(),
        check=True,
    )

    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "remote", "add", "origin", str(remote))

    # Provide the uv project and scanner scripts inside the temp repo without tracking them.
    (repo / "backend").symlink_to(BACKEND_DIR)
    (repo / "scripts").mkdir()
    shutil.copy2(SCAN_SCRIPT, repo / "scripts" / "leak_scan.py")
    shutil.copy2(BUILD_SCRIPT, repo / "scripts" / "build_denylist.py")

    db_path = _create_fake_db(tmp_path / "fake.db")
    (repo / ".env").write_text(f'SQUADCAM_DB_PATH="{db_path}"\n', encoding="utf-8")

    lists_dir = tmp_path / "lists"
    lists_dir.mkdir()
    (lists_dir / "hand.txt").write_text(
        "substr: zorblax\nword: flim\n",
        encoding="utf-8",
    )
    build_proc = subprocess.run(
        [
            sys.executable,
            str(BUILD_SCRIPT),
            "--out-dir",
            str(lists_dir),
            "--repo-root",
            str(repo),
        ],
        text=True,
        capture_output=True,
        env=_base_env(),
        check=False,
    )
    assert build_proc.returncode == 0, build_proc.stderr

    hooks_dir = tmp_path / "hooks"
    hooks_dir.mkdir()
    for name in ("pre-commit", "commit-msg", "pre-push"):
        shutil.copy2(HOOKS_SRC / name, hooks_dir / name)

    _git(repo, "config", "core.hooksPath", str(hooks_dir))
    hook_env = {"SQUADCAM_LEAK_LISTS_DIR": str(lists_dir)}

    # Seed one clean initial commit on main and push it to the bare remote.
    (repo / ".gitignore").write_text("/.env\n/backend\n/scripts/\n", encoding="utf-8")
    (repo / "README.md").write_text("clean initial file\n", encoding="utf-8")
    _git(repo, "add", ".gitignore", "README.md")
    init_commit = _git(repo, "commit", "-m", "initial commit", env=hook_env, check=False)
    assert init_commit.returncode == 0, init_commit.stdout + init_commit.stderr
    init_push = _git(repo, "push", "-u", "origin", "main", env=hook_env, check=False)
    assert init_push.returncode == 0, init_push.stdout + init_push.stderr

    return repo, remote, hooks_dir, hook_env


def _assert_term_not_leaked(proc: subprocess.CompletedProcess[str], *terms: str) -> None:
    combined = (proc.stdout + "\n" + proc.stderr).lower()
    for term in terms:
        assert term.lower() not in combined, f"hook output echoed denied term: {combined!r}"


def _head(repo: Path) -> str:
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def test_pre_commit_rejects_denied_term(tmp_path: Path) -> None:
    repo, _, _, hook_env = _setup_hooked_repo(tmp_path)
    before = _head(repo)

    (repo / "notes.txt").write_text("mentions zorblax in code\n", encoding="utf-8")
    _git(repo, "add", "notes.txt")

    proc = _git(repo, "commit", "-m", "add notes", env=hook_env, check=False)
    assert proc.returncode != 0
    assert "BLOCK notes.txt:1 substr" in proc.stdout + proc.stderr
    assert _head(repo) == before
    _assert_term_not_leaked(proc, "zorblax")


def test_commit_msg_rejects_denied_term(tmp_path: Path) -> None:
    repo, _, _, hook_env = _setup_hooked_repo(tmp_path)
    before = _head(repo)

    (repo / "clean.txt").write_text("totally fine text\n", encoding="utf-8")
    _git(repo, "add", "clean.txt")

    proc = _git(repo, "commit", "-m", "fix deploy for zorblax", env=hook_env, check=False)
    assert proc.returncode != 0
    assert "BLOCK commit-msg:1 substr" in proc.stdout + proc.stderr
    assert _head(repo) == before
    _assert_term_not_leaked(proc, "zorblax")


def test_clean_commit_passes(tmp_path: Path) -> None:
    repo, _, _, hook_env = _setup_hooked_repo(tmp_path)
    before = _head(repo)

    (repo / "clean.txt").write_text("completely clean change\n", encoding="utf-8")
    _git(repo, "add", "clean.txt")

    proc = _git(repo, "commit", "-m", "add clean note", env=hook_env, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _head(repo) != before


def test_pre_commit_rejects_changed_unallowlisted_image(tmp_path: Path) -> None:
    repo, _, _, hook_env = _setup_hooked_repo(tmp_path)
    before = _head(repo)

    (repo / "frame.png").write_bytes(FAKE_PNG_BYTES)
    _git(repo, "add", "frame.png")

    blocked = _git(repo, "commit", "-m", "add screenshot", env=hook_env, check=False)
    assert blocked.returncode != 0
    assert "BLOCK frame.png binary media-allowlist" in blocked.stdout + blocked.stderr
    assert _head(repo) == before

    # Allowlisting the image hash lets the commit succeed.
    digest = hashlib.sha256(FAKE_PNG_BYTES).hexdigest()
    (repo / "media-allowlist.txt").write_text(f"{digest}  frame.png\n", encoding="utf-8")
    _git(repo, "add", "media-allowlist.txt")

    passed = _git(repo, "commit", "-m", "add allowlisted screenshot", env=hook_env, check=False)
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert _head(repo) != before


def test_pre_push_rejects_leaking_intermediate_commit_on_new_branch(tmp_path: Path) -> None:
    repo, remote, _, hook_env = _setup_hooked_repo(tmp_path)

    _git(repo, "checkout", "-b", "feat/intermediate-leak")
    # Simulate an intermediate leaking commit in the temp repo, then clean it up.
    (repo / "work.txt").write_text("temp zorblax debug\n", encoding="utf-8")
    _git(repo, "add", "work.txt")
    _git(repo, "-c", "core.hooksPath=/dev/null", "commit", "-m", "wip debug")

    (repo / "work.txt").write_text("clean final version\n", encoding="utf-8")
    _git(repo, "add", "work.txt")
    cleanup = _git(repo, "commit", "-m", "clean up debug", env=hook_env, check=False)
    assert cleanup.returncode == 0, cleanup.stdout + cleanup.stderr

    # Even though HEAD is clean, pre-push scans the whole unpushed branch and rejects.
    push = _git(repo, "push", "-u", "origin", "feat/intermediate-leak", env=hook_env, check=False)
    assert push.returncode != 0
    assert "BLOCK work.txt:1 substr" in push.stdout + push.stderr
    _assert_term_not_leaked(push, "zorblax")

    remote_refs = _git(remote, "for-each-ref", "--format=%(refname)").stdout
    assert "refs/heads/feat/intermediate-leak" not in remote_refs


def test_pre_push_rejects_message_only_leak_and_leaking_merge_and_allows_clean(
    tmp_path: Path,
) -> None:
    repo, remote, _, hook_env = _setup_hooked_repo(tmp_path)

    # 1. Message-only leak on a new branch -> rejected by pre-push.
    _git(repo, "checkout", "-b", "feat/msg-leak")
    (repo / "ok.txt").write_text("clean body\n", encoding="utf-8")
    _git(repo, "add", "ok.txt")
    _git(repo, "-c", "core.hooksPath=/dev/null", "commit", "-m", "mention quuxhost in msg")

    push_msg = _git(repo, "push", "-u", "origin", "feat/msg-leak", env=hook_env, check=False)
    assert push_msg.returncode != 0
    _assert_term_not_leaked(push_msg, "quuxhost")
    assert "refs/heads/feat/msg-leak" not in _git(remote, "for-each-ref").stdout

    # 2. Leaking side branch merged into a clean branch -> rejected by pre-push.
    _git(repo, "checkout", "main")
    _git(repo, "checkout", "-b", "side-leak")
    (repo / "side.txt").write_text("side branch zorblax\n", encoding="utf-8")
    _git(repo, "add", "side.txt")
    _git(repo, "-c", "core.hooksPath=/dev/null", "commit", "-m", "side work")

    _git(repo, "checkout", "main")
    _git(repo, "checkout", "-b", "feat/merge-leak")
    (repo / "other.txt").write_text("clean main-line work\n", encoding="utf-8")
    _git(repo, "add", "other.txt")
    assert _git(repo, "commit", "-m", "clean work", env=hook_env, check=False).returncode == 0
    _git(repo, "-c", "core.hooksPath=/dev/null", "merge", "--no-ff", "side-leak", "-m", "merge side")

    push_merge = _git(repo, "push", "-u", "origin", "feat/merge-leak", env=hook_env, check=False)
    assert push_merge.returncode != 0
    _assert_term_not_leaked(push_merge, "zorblax")
    assert "refs/heads/feat/merge-leak" not in _git(remote, "for-each-ref").stdout

    # 3. Clean branch -> pre-push allows push.
    _git(repo, "checkout", "main")
    _git(repo, "checkout", "-b", "feat/clean")
    (repo / "feature.txt").write_text("nothing private here\n", encoding="utf-8")
    _git(repo, "add", "feature.txt")
    assert _git(repo, "commit", "-m", "add clean feature", env=hook_env, check=False).returncode == 0

    push_clean = _git(repo, "push", "-u", "origin", "feat/clean", env=hook_env, check=False)
    assert push_clean.returncode == 0, push_clean.stdout + push_clean.stderr
    assert "refs/heads/feat/clean" in _git(remote, "for-each-ref").stdout


def test_hooks_fail_closed_when_uv_missing(tmp_path: Path) -> None:
    repo, _, hooks_dir, hook_env = _setup_hooked_repo(tmp_path)
    git_bin = shutil.which("git")
    bash_bin = shutil.which("bash")
    assert git_bin is not None and bash_bin is not None

    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    (fake_bin / "git").symlink_to(git_bin)

    env = _base_env({**hook_env, "PATH": str(fake_bin)})
    proc = subprocess.run(
        [bash_bin, str(hooks_dir / "pre-commit")],
        cwd=repo,
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 2
    assert "uv" in proc.stderr.lower()
