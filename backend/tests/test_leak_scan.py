"""Tests for scripts/build_denylist.py and scripts/leak_scan.py.

All tests run against temporary git repositories, temporary SQLite databases,
temporary `.env` files, and temporary denylist directories using strictly fake
terms — never touching live data or credentials.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build_denylist.py"
SCAN_SCRIPT = REPO_ROOT / "scripts" / "leak_scan.py"

ZERO_OID = "0" * 40
# Minimal non-UTF-8 PNG header + payload bytes for binary/media tests.
FAKE_PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe\xfd"


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env.pop("SQUADCAM_DB_PATH", None)
    if extra:
        env.update(extra)
    return env


def _run_py(
    script: Path,
    args: list[str],
    *,
    cwd: Path,
    stdin_text: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), *args],
        cwd=cwd,
        input=stdin_text,
        text=True,
        capture_output=True,
        env=_clean_env(extra_env),
        check=False,
    )


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        text=True,
        capture_output=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.name", "Test User")
    _git(path, "config", "user.email", "test@example.invalid")
    return path


def _create_fake_db(
    db_path: Path,
    *,
    users: list[tuple[str, str, str | None, str, str | None]] | None = None,
    gamertags: list[tuple[int, str, str]] | None = None,
    games: list[tuple[str, str | None]] | None = None,
) -> Path:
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
        if users is None:
            users = [
                (
                    "FakeTagger99",
                    "Owner Keep",
                    "ownerkeep@example.invalid",
                    "quuxhost",
                    "UFAKE0001",
                ),
                (
                    "Vex",
                    "Zorblax Prime",
                    "zorblax@example.invalid",
                    "box2",
                    "UFAKE0002",
                ),
            ]
        for gt, real_name, login, folder, slack_uid in users:
            conn.execute(
                "INSERT INTO users (gamertag, real_name, resilio_folder, login, slack_user_id) "
                "VALUES (?, ?, ?, ?, ?)",
                (gt, real_name, folder, login, slack_uid),
            )
        if gamertags is None:
            gamertags = [
                (1, "pc", "FakeTagger99"),
                (2, "xbox", "Glimmer_Fox7"),
            ]
        for uid, platform, tag in gamertags:
            conn.execute(
                "INSERT INTO gamertags (user_id, platform, tag) VALUES (?, ?, ?)",
                (uid, platform, tag),
            )
        if games is None:
            games = [
                ("Game Alpha", "CFAKE0001"),
                ("Game Beta", None),
            ]
        for name, chan in games:
            conn.execute(
                "INSERT INTO games (name, slack_channel) VALUES (?, ?)",
                (name, chan),
            )
        conn.commit()
    finally:
        conn.close()
    return db_path


def _write_lists(
    lists_dir: Path,
    *,
    substrs: list[str] | None = None,
    words: list[str] | None = None,
    tags: list[str] | None = None,
) -> Path:
    lists_dir.mkdir(parents=True, exist_ok=True)
    if substrs is None:
        substrs = ["zorblax", "QUUXHOST"]
    if words is None:
        words = ["flim", "zorp"]
    if tags is None:
        tags = ["FakeTagger99"]
    (lists_dir / "deny-substr.txt").write_text(
        "".join(f"{t}\n" for t in substrs), encoding="utf-8"
    )
    (lists_dir / "deny-words.txt").write_text(
        "".join(f"{t}\n" for t in words), encoding="utf-8"
    )
    (lists_dir / "tags.txt").write_text(
        "".join(f"{t}\n" for t in tags), encoding="utf-8"
    )
    return lists_dir


def _assert_no_terms_in_output(
    proc: subprocess.CompletedProcess[str], terms: list[str]
) -> None:
    combined = (proc.stdout + "\n" + proc.stderr).lower()
    for term in terms:
        assert term.lower() not in combined, (
            f"leaked forbidden term in output: {combined!r}"
        )


def test_build_denylist_rules_and_merge(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    db_path = _create_fake_db(tmp_path / "fake.db")
    (repo / ".env").write_text(
        "\n".join(
            [
                f'SQUADCAM_DB_PATH="{db_path}"',
                "SQUADCAM_SLACK_BOT_TOKEN=xoxb-fake-secret-token-1234",
                "SQUADCAM_SHORT_KEY=abc123",
                "SQUADCAM_NORMAL_SETTING=not-a-secret-value-at-all",
                "SQUADCAM_API_PASSWORD='long-fake-password-99' # trailing comment",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    out_dir = tmp_path / "lists"
    out_dir.mkdir()
    # Pre-seed an existing rotated term that must NEVER be dropped on rebuild.
    (out_dir / "deny-substr.txt").write_text("rotatedoldsecret\n", encoding="utf-8")
    (out_dir / "deny-words.txt").write_text("oldw\n", encoding="utf-8")
    (out_dir / "tags.txt").write_text("OldPlayerTag\n", encoding="utf-8")

    (out_dir / "hand.txt").write_text(
        "# Fake hand entries\n"
        "\n"
        "substr: Zorblax\n"
        "substr:    \n"
        "substr: tiny\n"  # < 5 chars -> must move to deny-words
        "word: longwordterm\n"  # word: prefix -> stays in deny-words
        "word: flim\n"
        "keep: Owner Keep\n"
        "keep: ownerkeep@example.invalid\n"
        "keep: \n",
        encoding="utf-8",
    )

    proc = _run_py(
        BUILD_SCRIPT,
        ["--out-dir", str(out_dir), "--repo-root", str(repo)],
        cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stderr
    assert "deny-substr.txt:" in proc.stdout
    assert "deny-words.txt:" in proc.stdout
    assert "tags.txt:" in proc.stdout
    # Never prints values or secrets.
    _assert_no_terms_in_output(
        proc,
        [
            "zorblax",
            "quuxhost",
            "FakeTagger99",
            "xoxb-fake-secret-token-1234",
            "long-fake-password-99",
            "rotatedoldsecret",
        ],
    )

    substrs = set((out_dir / "deny-substr.txt").read_text(encoding="utf-8").splitlines())
    words = set((out_dir / "deny-words.txt").read_text(encoding="utf-8").splitlines())
    tags = set((out_dir / "tags.txt").read_text(encoding="utf-8").splitlines())
    inputs_hash = (out_dir / "inputs.sha256").read_text(encoding="utf-8").strip()

    assert len(inputs_hash) == 64

    # Keep-terms excluded case-insensitively.
    assert all(s.lower() != "owner keep" for s in substrs | words)
    assert all(s.lower() != "ownerkeep@example.invalid" for s in substrs | words)

    # Blank lines dropped.
    assert "" not in substrs
    assert "" not in words
    assert "" not in tags

    # Existing rotated terms preserved.
    assert "rotatedoldsecret" in substrs
    assert "oldw" in words
    assert "OldPlayerTag" in tags

    # Short terms (< 5 chars) and explicit `word:` terms go to deny-words.
    assert {"tiny", "flim", "longwordterm", "box2", "Vex"} <= words
    assert "tiny" not in substrs
    assert "box2" not in substrs
    assert "Vex" not in substrs

    # Longer DB values, secrets (>= 8 chars), and 6-char alnum tag stems go to deny-substr.
    substrs_lower = {s.lower() for s in substrs}
    assert "zorblax" in substrs_lower
    assert "quuxhost" in substrs_lower
    assert "ufake0001" in substrs_lower
    assert "cfake0001" in substrs_lower
    assert "xoxb-fake-secret-token-1234" in substrs_lower
    assert "long-fake-password-99" in substrs_lower
    assert "faketagger99" in substrs_lower
    assert "faketa" in substrs_lower  # first 6 alnum chars of FakeTagger99
    assert "glimme" in substrs_lower  # first 6 alnum chars of Glimmer_Fox7
    # Short secret (< 8 chars) and non-secret setting excluded.
    assert "abc123" not in substrs_lower
    assert "not-a-secret-value-at-all" not in substrs_lower

    # All non-kept gamertags present in tags.txt.
    assert {"FakeTagger99", "Vex", "Glimmer_Fox7", "OldPlayerTag"} <= tags


def test_build_denylist_keep_matches_login_local_part_not_substrings(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    db_path = _create_fake_db(
        tmp_path / "fake.db",
        users=[
            (
                "ownerhandle99",
                "Owner Public",
                "ownerhandle@github",
                "ownerhandle_pc",
                "UFAKE0010",
            ),
            (
                "x_ownerhandle",
                "Other Person",
                "other@ownerhandle",
                "box3",
                "UFAKE0011",
            ),
        ],
        gamertags=[
            (1, "pc", "ownerhandle99"),
            (2, "xbox", "x_ownerhandle"),
        ],
        games=[("Game Alpha", "CFAKE0010")],
    )
    (repo / ".env").write_text(f'SQUADCAM_DB_PATH="{db_path}"\n', encoding="utf-8")

    out_dir = tmp_path / "lists"
    out_dir.mkdir()
    # Pre-seeded kept login from an earlier run is dropped on rebuild; non-kept
    # rotated entries stay forbidden.
    (out_dir / "deny-substr.txt").write_text(
        "ownerhandle@github\nrotatedsecret99\n", encoding="utf-8"
    )
    (out_dir / "hand.txt").write_text(
        "substr: OWNERHANDLE\n"
        "substr: ownerhandle@example.org\n"
        "substr: ownerhandle_box\n"
        "word: flim\n"
        "keep: ownerhandle\n"
        "keep: Owner Public\n",
        encoding="utf-8",
    )

    proc = _run_py(
        BUILD_SCRIPT,
        ["--out-dir", str(out_dir), "--repo-root", str(repo)],
        cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stderr

    substrs = {
        s.lower()
        for s in (out_dir / "deny-substr.txt").read_text(encoding="utf-8").splitlines()
    }
    words = {
        s.lower()
        for s in (out_dir / "deny-words.txt").read_text(encoding="utf-8").splitlines()
    }
    tags = {
        s.lower()
        for s in (out_dir / "tags.txt").read_text(encoding="utf-8").splitlines()
    }

    # Exact case-insensitive match and login local-part@domain are dropped.
    assert "ownerhandle" not in substrs | words
    assert "owner public" not in substrs | words
    assert "ownerhandle@github" not in substrs | words
    assert "ownerhandle@example.org" not in substrs | words

    # Plain substring matches and domain-only matches are NOT dropped.
    assert "ownerhandle99" in substrs
    assert "ownerhandle99" in tags
    assert "x_ownerhandle" in substrs
    assert "x_ownerhandle" in tags
    assert "ownerhandle_pc" in substrs
    assert "ownerhandle_box" in substrs
    assert "other@ownerhandle" in substrs
    assert "rotatedsecret99" in substrs


def test_build_denylist_fails_atomically_on_missing_source(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    out_dir = tmp_path / "lists"
    out_dir.mkdir()
    (out_dir / "deny-substr.txt").write_text("keepexisting\n", encoding="utf-8")

    # Missing hand.txt -> exit 1, existing file untouched.
    proc = _run_py(
        BUILD_SCRIPT,
        ["--out-dir", str(out_dir), "--repo-root", str(repo)],
        cwd=tmp_path,
    )
    assert proc.returncode == 1
    assert (out_dir / "deny-substr.txt").read_text(encoding="utf-8") == "keepexisting\n"
    assert not (out_dir / "inputs.sha256").exists()

    # Hand file exists, .env exists, but --db points to nonexistent DB -> exit 1, untouched.
    (out_dir / "hand.txt").write_text("substr: newterm99\n", encoding="utf-8")
    (repo / ".env").write_text("SQUADCAM_API_KEY=abcdefgh1234\n", encoding="utf-8")
    proc2 = _run_py(
        BUILD_SCRIPT,
        [
            "--out-dir",
            str(out_dir),
            "--repo-root",
            str(repo),
            "--db",
            str(tmp_path / "missing.db"),
        ],
        cwd=tmp_path,
    )
    assert proc2.returncode == 1
    assert (out_dir / "deny-substr.txt").read_text(encoding="utf-8") == "keepexisting\n"


def test_build_denylist_ci_json_excludes_secrets_and_leaves_outdir_untouched(
    tmp_path: Path,
) -> None:
    repo = _init_repo(tmp_path / "repo")
    (repo / "clean.txt").write_text("all clear\n", encoding="utf-8")
    _git(repo, "add", "clean.txt")
    _git(repo, "commit", "-m", "init")

    db_path = _create_fake_db(tmp_path / "fake.db")
    fake_token = "xoxb-" + "fake-123456789"
    fake_password = "long-fake-password-99"
    (repo / ".env").write_text(
        "\n".join(
            [
                f'SQUADCAM_DB_PATH="{db_path}"',
                f"SQUADCAM_SLACK_BOT_TOKEN={fake_token}",
                f"SQUADCAM_API_PASSWORD='{fake_password}'",
                "SQUADCAM_NORMAL_SETTING=not-a-secret-value-at-all",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    out_dir = tmp_path / "lists"
    out_dir.mkdir()
    # Pre-seed out_dir files with prior-run entries to verify CI JSON is a fresh
    # snapshot (never merges old files) and never modifies out_dir outputs.
    (out_dir / "deny-substr.txt").write_text("rotatedoldsecret\n", encoding="utf-8")
    (out_dir / "deny-words.txt").write_text("oldw\n", encoding="utf-8")
    (out_dir / "tags.txt").write_text("OldPlayerTag\n", encoding="utf-8")
    (out_dir / "inputs.sha256").write_text("0" * 64 + "\n", encoding="utf-8")
    (out_dir / "hand.txt").write_text(
        "# Fake hand entries\n"
        "\n"
        "substr: Zorblax\n"
        "substr:   \n"
        "substr: tiny\n"
        "word: longwordterm\n"
        "word: flim\n"
        "keep: Owner Keep\n"
        "keep: ownerkeep@example.invalid\n",
        encoding="utf-8",
    )

    ci_json_path = tmp_path / "ci" / "leak-scan-lists.json"
    proc = _run_py(
        BUILD_SCRIPT,
        [
            "--out-dir",
            str(out_dir),
            "--repo-root",
            str(repo),
            "--ci-json",
            str(ci_json_path),
        ],
        cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stderr
    assert "deny-substr:" in proc.stdout
    assert "deny-words:" in proc.stdout
    assert "tags:" in proc.stdout
    _assert_no_terms_in_output(
        proc,
        ["zorblax", "quuxhost", "FakeTagger99", fake_token, fake_password, "rotatedoldsecret"],
    )

    # Mode 0600 on the output JSON.
    assert stat.S_IMODE(ci_json_path.stat().st_mode) == 0o600

    # Normal out_dir files completely untouched.
    assert (out_dir / "deny-substr.txt").read_text(encoding="utf-8") == "rotatedoldsecret\n"
    assert (out_dir / "deny-words.txt").read_text(encoding="utf-8") == "oldw\n"
    assert (out_dir / "tags.txt").read_text(encoding="utf-8") == "OldPlayerTag\n"
    assert (out_dir / "inputs.sha256").read_text(encoding="utf-8") == "0" * 64 + "\n"

    # JSON round-trips into the workflow's expected keys.
    payload = json.loads(ci_json_path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    assert set(payload.keys()) == {"deny-substr", "deny-words", "tags"}
    for key in ("deny-substr", "deny-words", "tags"):
        assert isinstance(payload[key], str)
        assert payload[key].strip()

    substrs = set(payload["deny-substr"].splitlines())
    words = set(payload["deny-words"].splitlines())
    tags = set(payload["tags"].splitlines())
    substrs_lower = {s.lower() for s in substrs}
    all_lower = {s.lower() for s in substrs | words | tags}

    # Hand + DB + tag stems present; kept terms, blanks, prior-run terms, and .env secrets absent.
    assert {"zorblax", "quuxhost", "ufake0001", "cfake0001", "faketagger99", "faketa", "glimme"} <= substrs_lower
    assert {"tiny", "flim", "longwordterm", "box2", "Vex"} <= words
    assert {"FakeTagger99", "Vex", "Glimmer_Fox7"} == tags
    assert "" not in substrs | words | tags
    assert "owner keep" not in all_lower
    assert "ownerkeep@example.invalid" not in all_lower
    assert "rotatedoldsecret" not in all_lower
    assert "oldw" not in all_lower
    assert "oldplayertag" not in all_lower
    assert fake_token.lower() not in all_lower
    assert fake_password.lower() not in all_lower

    # Materialize the JSON just like .github/workflows/leak-scan.yml and run leak_scan.py --ci.
    ci_lists_dir = tmp_path / "ci-lists"
    ci_lists_dir.mkdir()
    for key in ("deny-substr", "deny-words", "tags"):
        (ci_lists_dir / f"{key}.txt").write_text(
            payload[key].rstrip("\n") + "\n", encoding="utf-8"
        )
    scan_proc = _run_py(
        SCAN_SCRIPT,
        ["--tree", str(repo), "--ci", "--lists-dir", str(ci_lists_dir)],
        cwd=repo,
    )
    assert scan_proc.returncode == 0, scan_proc.stderr


def test_build_denylist_ci_json_does_not_create_outdir_files_and_guards_leaked_secret(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    db_path = _create_fake_db(tmp_path / "fake.db")
    fake_token = "xoxb-" + "fake-123456789"
    (repo / ".env").write_text(
        f'SQUADCAM_DB_PATH="{db_path}"\nSQUADCAM_SLACK_BOT_TOKEN={fake_token}\n',
        encoding="utf-8",
    )

    out_dir = tmp_path / "empty-out-dir"
    hand_file = tmp_path / "hand.txt"
    hand_file.write_text("substr: Zorblax\nword: flim\n", encoding="utf-8")

    # When out_dir does not exist and --hand-file is passed, --ci-json must not create out_dir.
    ci_json_path = tmp_path / "out.json"
    proc_ok = _run_py(
        BUILD_SCRIPT,
        [
            "--out-dir",
            str(out_dir),
            "--hand-file",
            str(hand_file),
            "--repo-root",
            str(repo),
            "--ci-json",
            str(ci_json_path),
        ],
        cwd=tmp_path,
    )
    assert proc_ok.returncode == 0, proc_ok.stderr
    assert not out_dir.exists()
    assert ci_json_path.is_file()

    # Guard: if a .env secret value somehow appears in hand.txt, fail closed naming the key only.
    hand_leaking = tmp_path / "hand-leaking.txt"
    hand_leaking.write_text(f"substr: {fake_token}\nword: flim\n", encoding="utf-8")
    blocked_path = tmp_path / "blocked.json"
    proc_fail = _run_py(
        BUILD_SCRIPT,
        [
            "--out-dir",
            str(out_dir),
            "--hand-file",
            str(hand_leaking),
            "--repo-root",
            str(repo),
            "--ci-json",
            str(blocked_path),
        ],
        cwd=tmp_path,
    )
    assert proc_fail.returncode == 1
    assert not blocked_path.exists()
    assert "SQUADCAM_SLACK_BOT_TOKEN" in proc_fail.stderr
    _assert_no_terms_in_output(proc_fail, [fake_token])


def test_substr_content_and_path_and_no_term_in_output(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    lists = _write_lists(tmp_path / "lists")

    (repo / "notes.txt").write_text("clean line\nmentions ZORBLAX here\n", encoding="utf-8")
    (repo / "quuxhost_config.txt").write_text("totally fine body\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")

    proc = _run_py(
        SCAN_SCRIPT,
        ["--tree", str(repo), "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc.returncode == 1
    assert "BLOCK notes.txt:2 substr deny-substr#1" in proc.stdout
    assert "path-substr deny-substr#2" in proc.stdout
    assert "Summary: 2 BLOCK, 0 WARN" in proc.stdout
    _assert_no_terms_in_output(proc, ["zorblax", "quuxhost"])


def test_word_hit_vs_longer_word(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    lists = _write_lists(tmp_path / "lists", words=["flim"])

    # "sflim" and "flimzy" contain "flim" inside longer words -> must NOT hit.
    (repo / "clean.txt").write_text(
        "sflim is fine and flimzy is fine and my_flim is fine\n", encoding="utf-8"
    )
    _git(repo, "add", "clean.txt")
    _git(repo, "commit", "-m", "clean words")

    proc_clean = _run_py(
        SCAN_SCRIPT,
        ["--tree", str(repo), "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_clean.returncode == 0
    assert "Summary: 0 BLOCK, 0 WARN" in proc_clean.stdout

    # Standalone word "FLIM" -> must BLOCK.
    (repo / "dirty.txt").write_text("hit on FLIM right here\n", encoding="utf-8")
    _git(repo, "add", "dirty.txt")
    proc_dirty = _run_py(
        SCAN_SCRIPT,
        ["--staged", "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_dirty.returncode == 1
    assert "BLOCK dirty.txt:1 word deny-words#1" in proc_dirty.stdout
    _assert_no_terms_in_output(proc_dirty, ["flim"])


def test_fuzzy_near_miss_blocks_in_tests_warns_elsewhere(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    lists = _write_lists(
        tmp_path / "lists",
        substrs=["zorblax"],
        words=["flim"],
        tags=["FakeTagger99"],
    )

    # OCR-style near-miss of FakeTagger99: FakeTaggr98 (high difflib ratio >= 0.6)
    (repo / "docs").mkdir()
    (repo / "docs" / "note.md").write_text("player FakeTaggr98 scored\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "docs note")

    proc_warn = _run_py(
        SCAN_SCRIPT,
        ["--tree", str(repo), "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_warn.returncode == 0
    assert "WARN docs/note.md:1 fuzzy tags#1" in proc_warn.stdout
    assert "Summary: 0 BLOCK, 1 WARN" in proc_warn.stdout
    _assert_no_terms_in_output(proc_warn, ["FakeTagger99", "FakeTaggr98"])

    # Under backend/tests/ -> must BLOCK.
    (repo / "backend" / "tests").mkdir(parents=True)
    (repo / "backend" / "tests" / "test_ocr.py").write_text(
        'SAMPLE = "FakeTaggr98"\n', encoding="utf-8"
    )
    _git(repo, "add", "backend/tests/test_ocr.py")

    proc_block = _run_py(
        SCAN_SCRIPT,
        ["--staged", "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_block.returncode == 1
    assert "BLOCK backend/tests/test_ocr.py:1 fuzzy tags#1" in proc_block.stdout
    _assert_no_terms_in_output(proc_block, ["FakeTagger99", "FakeTaggr98"])


def test_fuzzy_ratio_length_delta_and_stoplist(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    # Fake tags chosen to exercise ratio < 0.7, |len diff| > 3, and stoplist skips.
    lists = _write_lists(
        tmp_path / "lists",
        substrs=["zorblax"],
        words=["flim"],
        tags=["FakeTagger99", "AlphaBeta99", "server9"],
    )

    (repo / "backend" / "tests").mkdir(parents=True)
    # 1. "FakxTxggr88" vs "FakeTagger99": len 11 vs 12 (delta 1), ratio 14/23 (~0.61 < 0.7) -> pass.
    # 2. "AlphaBeta99xxxx" vs "AlphaBeta99": len 15 vs 11 (delta 4 > 3), ratio 22/26 (~0.85) -> pass.
    # 3. "servers" vs "server9": len 7 vs 7, ratio 12/14 (~0.86), in FUZZY_STOPLIST -> pass.
    (repo / "backend" / "tests" / "test_clean.py").write_text(
        'A = "FakxTxggr88"\n'
        'B = "AlphaBeta99xxxx"\n'
        'C = "servers"\n',
        encoding="utf-8",
    )
    _git(repo, "add", "backend/tests/test_clean.py")
    _git(repo, "commit", "-m", "clean fuzzy edge cases")

    proc_ok = _run_py(
        SCAN_SCRIPT,
        ["--tree", str(repo), "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_ok.returncode == 0
    assert "Summary: 0 BLOCK, 0 WARN" in proc_ok.stdout

    # Non-stoplist near-miss within ±3 chars and ratio >= 0.7 still blocks under tests.
    (repo / "backend" / "tests" / "test_hit.py").write_text(
        'HIT = "servex9"\n', encoding="utf-8"
    )
    _git(repo, "add", "backend/tests/test_hit.py")
    proc_block = _run_py(
        SCAN_SCRIPT,
        ["--staged", "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_block.returncode == 1
    assert "BLOCK backend/tests/test_hit.py:1 fuzzy tags#3" in proc_block.stdout
    _assert_no_terms_in_output(proc_block, ["server9", "servex9"])


def test_base64_data_uri_blocks_unless_allowlisted(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    lists = _write_lists(tmp_path / "lists")

    # Code template and short base64 payloads (< 64 chars) must pass unallowlisted.
    code = (
        'url = f"data:image/png;base64,{b64}"\n'
        'tiny = "data:image/png;base64,iVBORw0KGgo="\n'
    )
    (repo / "builder.py").write_text(code, encoding="utf-8")
    _git(repo, "add", "builder.py")
    _git(repo, "commit", "-m", "add data uri template")

    proc_template_ok = _run_py(
        SCAN_SCRIPT,
        ["--tree", str(repo), "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_template_ok.returncode == 0
    assert "Summary: 0 BLOCK, 0 WARN" in proc_template_ok.stdout

    payload = "iVBORw0KGgo" + ("A" * 60) + "="
    html = f'<img src="data:image/png;base64,{payload}">\n'
    (repo / "page.html").write_text(html, encoding="utf-8")
    _git(repo, "add", "page.html")
    _git(repo, "commit", "-m", "add html")

    proc_block = _run_py(
        SCAN_SCRIPT,
        ["--tree", str(repo), "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_block.returncode == 1
    assert "BLOCK page.html:1 data-uri media-allowlist" in proc_block.stdout

    # Allowlist by path -> passes.
    (repo / "media-allowlist.txt").write_text("page.html\n", encoding="utf-8")
    _git(repo, "add", "media-allowlist.txt")
    proc_ok = _run_py(
        SCAN_SCRIPT,
        ["--tree", str(repo), "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_ok.returncode == 0
    assert "Summary: 0 BLOCK, 0 WARN" in proc_ok.stdout


def test_png_binary_allowlist_blocks_and_passes(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    lists = _write_lists(tmp_path / "lists")

    img = repo / "shot.png"
    img.write_bytes(FAKE_PNG_BYTES)
    _git(repo, "add", "shot.png")

    # Initial staged commit (unborn HEAD) with unallowlisted PNG -> BLOCK.
    proc_block = _run_py(
        SCAN_SCRIPT,
        ["--staged", "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_block.returncode == 1
    assert "BLOCK shot.png binary media-allowlist" in proc_block.stdout

    # Add sha256 to media-allowlist.txt -> passes.
    digest = hashlib.sha256(FAKE_PNG_BYTES).hexdigest()
    (repo / "media-allowlist.txt").write_text(f"{digest}  shot.png\n", encoding="utf-8")
    _git(repo, "add", "media-allowlist.txt")
    proc_ok = _run_py(
        SCAN_SCRIPT,
        ["--staged", "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_ok.returncode == 0
    assert "Summary: 0 BLOCK, 0 WARN" in proc_ok.stdout


def test_range_catches_intermediate_deleted_leak(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    lists = _write_lists(tmp_path / "lists")

    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "base")
    base_sha = _git(repo, "rev-parse", "HEAD")

    # Intermediate commit introduces a leak.
    (repo / "app.py").write_text("x = 'zorblax'\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "temp debug")

    # Later commit cleans it back up.
    (repo / "app.py").write_text("x = 2\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "cleanup")

    # Tree is now clean, but --range MUST catch the intermediate commit.
    proc_tree = _run_py(
        SCAN_SCRIPT,
        ["--tree", str(repo), "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_tree.returncode == 0

    proc_range = _run_py(
        SCAN_SCRIPT,
        ["--range", f"{base_sha}..HEAD", "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_range.returncode == 1
    assert "BLOCK app.py:1 substr deny-substr#1" in proc_range.stdout
    _assert_no_terms_in_output(proc_range, ["zorblax"])


def test_message_catches_leaking_commit_message(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    lists = _write_lists(tmp_path / "lists")
    msg_file = tmp_path / "COMMIT_EDITMSG"
    msg_file.write_text("fix deploy on QUUXHOST\n", encoding="utf-8")

    proc = _run_py(
        SCAN_SCRIPT,
        [
            "--message",
            str(msg_file),
            "--lists-dir",
            str(lists),
            "--no-stale-check",
            "--repo-root",
            str(repo),
        ],
        cwd=repo,
    )
    assert proc.returncode == 1
    assert "BLOCK commit-msg:1 substr deny-substr#2" in proc.stdout
    _assert_no_terms_in_output(proc, ["QUUXHOST"])


def test_refs_new_branch_all_zero_remote_oid(tmp_path: Path) -> None:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "--bare", str(remote))

    repo = _init_repo(tmp_path / "repo")
    _git(repo, "remote", "add", "origin", str(remote))
    lists = _write_lists(tmp_path / "lists")

    (repo / "readme.md").write_text("hello\n", encoding="utf-8")
    _git(repo, "add", "readme.md")
    _git(repo, "commit", "-m", "initial")
    _git(repo, "push", "-u", "origin", "main")

    # Create a new local branch with a leaking commit and a clean follow-up.
    _git(repo, "checkout", "-b", "feat/new-branch")
    (repo / "leak.txt").write_text("secret zorblax\n", encoding="utf-8")
    _git(repo, "add", "leak.txt")
    _git(repo, "commit", "-m", "add leak")
    local_oid = _git(repo, "rev-parse", "HEAD")

    stdin_record = f"refs/heads/feat/new-branch {local_oid} refs/heads/feat/new-branch {ZERO_OID}\n"
    proc = _run_py(
        SCAN_SCRIPT,
        ["--refs", "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
        stdin_text=stdin_record,
    )
    assert proc.returncode == 1
    assert "BLOCK leak.txt:1 substr deny-substr#1" in proc.stdout
    _assert_no_terms_in_output(proc, ["zorblax"])

    # Deletion record (all-zero local oid) is skipped -> exit 0.
    del_record = f"(delete) {ZERO_OID} refs/heads/zorblax-old {local_oid}\n"
    proc_del = _run_py(
        SCAN_SCRIPT,
        ["--refs", "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
        stdin_text=del_record,
    )
    assert proc_del.returncode == 0

    # Ref name itself containing a denied term -> BLOCK and redacted.
    _git(repo, "checkout", "main")
    _git(repo, "checkout", "-b", "feat/zorblax-fix")
    (repo / "ok.txt").write_text("clean\n", encoding="utf-8")
    _git(repo, "add", "ok.txt")
    _git(repo, "commit", "-m", "clean change")
    ref_oid = _git(repo, "rev-parse", "HEAD")
    ref_record = f"refs/heads/feat/zorblax-fix {ref_oid} refs/heads/feat/zorblax-fix {ZERO_OID}\n"
    proc_ref = _run_py(
        SCAN_SCRIPT,
        ["--refs", "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
        stdin_text=ref_record,
    )
    assert proc_ref.returncode == 1
    assert "ref-substr deny-substr#1" in proc_ref.stdout
    _assert_no_terms_in_output(proc_ref, ["zorblax"])


def test_missing_or_empty_lists_fail_closed_exit_2(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    (repo / "a.txt").write_text("clean\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-m", "init")

    # Missing directory -> exit 2.
    proc_missing = _run_py(
        SCAN_SCRIPT,
        ["--tree", str(repo), "--lists-dir", str(tmp_path / "no-such-dir"), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_missing.returncode == 2

    # Empty tags.txt -> exit 2.
    lists = _write_lists(tmp_path / "lists")
    (lists / "tags.txt").write_text("\n   \n", encoding="utf-8")
    proc_empty = _run_py(
        SCAN_SCRIPT,
        ["--tree", str(repo), "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_empty.returncode == 2

    # Missing deny-words.txt -> exit 2.
    (lists / "tags.txt").write_text("FakeTagger99\n", encoding="utf-8")
    (lists / "deny-words.txt").unlink()
    proc_missing_file = _run_py(
        SCAN_SCRIPT,
        ["--tree", str(repo), "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_missing_file.returncode == 2


def test_stale_inputs_hash_exit_2_and_bypass(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    db_path = _create_fake_db(tmp_path / "fake.db")
    (repo / ".env").write_text(
        f"SQUADCAM_DB_PATH={db_path}\nSQUADCAM_API_TOKEN=fake-token-value-123\n",
        encoding="utf-8",
    )
    (repo / "clean.txt").write_text("all clear\n", encoding="utf-8")
    _git(repo, "add", "clean.txt")
    _git(repo, "commit", "-m", "init")

    lists = tmp_path / "lists"
    lists.mkdir()
    (lists / "hand.txt").write_text(
        "substr: zorblax\nword: flim\nkeep: Owner Keep\nkeep: ownerkeep@example.invalid\n",
        encoding="utf-8",
    )

    # Build fresh lists -> scan with staleness check passes.
    build_proc = _run_py(
        BUILD_SCRIPT,
        ["--out-dir", str(lists), "--repo-root", str(repo)],
        cwd=repo,
    )
    assert build_proc.returncode == 0, build_proc.stderr

    fresh_scan = _run_py(
        SCAN_SCRIPT,
        ["--tree", str(repo), "--lists-dir", str(lists)],
        cwd=repo,
    )
    assert fresh_scan.returncode == 0, fresh_scan.stderr

    # Mutate .env without rebuilding -> staleness check fails closed (exit 2).
    (repo / ".env").write_text(
        f"SQUADCAM_DB_PATH={db_path}\nSQUADCAM_API_TOKEN=rotated-token-value-999\n",
        encoding="utf-8",
    )
    stale_scan = _run_py(
        SCAN_SCRIPT,
        ["--tree", str(repo), "--lists-dir", str(lists)],
        cwd=repo,
    )
    assert stale_scan.returncode == 2
    assert "build_denylist.py" in stale_scan.stderr

    # --no-stale-check and --ci both bypass the staleness check.
    bypass_scan = _run_py(
        SCAN_SCRIPT,
        ["--tree", str(repo), "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert bypass_scan.returncode == 0

    ci_scan = _run_py(
        SCAN_SCRIPT,
        ["--tree", str(repo), "--lists-dir", str(lists), "--ci"],
        cwd=repo,
    )
    assert ci_scan.returncode == 0


@pytest.mark.parametrize("bad_range", ["nonexistent-rev..HEAD"])
def test_git_error_fails_closed_exit_2(tmp_path: Path, bad_range: str) -> None:
    repo = _init_repo(tmp_path / "repo")
    lists = _write_lists(tmp_path / "lists")
    (repo / "a.txt").write_text("clean\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-m", "init")

    proc = _run_py(
        SCAN_SCRIPT,
        ["--range", bad_range, "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc.returncode == 2


def test_range_catches_message_only_and_evil_merge_and_changed_image(
    tmp_path: Path,
) -> None:
    repo = _init_repo(tmp_path / "repo")
    lists = _write_lists(tmp_path / "lists")

    # Base commit with an allowlisted PNG.
    (repo / "img.png").write_bytes(FAKE_PNG_BYTES)
    digest = hashlib.sha256(FAKE_PNG_BYTES).hexdigest()
    (repo / "media-allowlist.txt").write_text(f"{digest}  img.png\n", encoding="utf-8")
    (repo / "shared.txt").write_text("line1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    base_sha = _git(repo, "rev-parse", "HEAD")

    # 1. Message-only leak (clean file content).
    (repo / "shared.txt").write_text("line1\nline2\n", encoding="utf-8")
    _git(repo, "add", "shared.txt")
    _git(repo, "commit", "-m", "update for QUUXHOST")
    msg_sha = _git(repo, "rev-parse", "HEAD")

    proc_msg = _run_py(
        SCAN_SCRIPT,
        ["--range", f"{base_sha}..{msg_sha}", "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_msg.returncode == 1
    assert f"BLOCK commit:{msg_sha[:12]}:1 substr deny-substr#2" in proc_msg.stdout
    _assert_no_terms_in_output(proc_msg, ["QUUXHOST"])

    # 2. Evil merge: two clean branches, leak introduced only in the merge commit.
    _git(repo, "checkout", "-b", "side", base_sha)
    (repo / "side.txt").write_text("side ok\n", encoding="utf-8")
    _git(repo, "add", "side.txt")
    _git(repo, "commit", "-m", "side clean")

    _git(repo, "checkout", "main")
    _git(repo, "merge", "--no-commit", "--no-ff", "side")
    (repo / "evil.txt").write_text("hidden zorblax\n", encoding="utf-8")
    _git(repo, "add", "evil.txt")
    _git(repo, "commit", "-m", "merge side")
    merge_sha = _git(repo, "rev-parse", "HEAD")

    proc_merge = _run_py(
        SCAN_SCRIPT,
        ["--range", f"{msg_sha}..{merge_sha}", "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_merge.returncode == 1
    assert "BLOCK evil.txt:1 substr deny-substr#1" in proc_merge.stdout
    _assert_no_terms_in_output(proc_merge, ["zorblax"])

    # 3. Changed PNG whose hash no longer matches media-allowlist.txt -> BLOCK.
    (repo / "img.png").write_bytes(FAKE_PNG_BYTES + b"\x01")
    _git(repo, "add", "img.png")
    proc_img = _run_py(
        SCAN_SCRIPT,
        ["--staged", "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc_img.returncode == 1
    assert "BLOCK img.png binary media-allowlist" in proc_img.stdout


def test_fuzzy_blocks_under_bench_results(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    lists = _write_lists(tmp_path / "lists", tags=["FakeTagger99"])

    (repo / "bench-results").mkdir()
    (repo / "bench-results" / "summary.md").write_text("seen FakeTaggr98\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "bench summary")

    proc = _run_py(
        SCAN_SCRIPT,
        ["--tree", str(repo), "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    assert proc.returncode == 1
    assert "BLOCK bench-results/summary.md:1 fuzzy tags#1" in proc.stdout
    _assert_no_terms_in_output(proc, ["FakeTagger99", "FakeTaggr98"])


def test_refs_existing_branch_update_range(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    lists = _write_lists(tmp_path / "lists")

    (repo / "a.txt").write_text("clean\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-m", "first")
    remote_oid = _git(repo, "rev-parse", "HEAD")

    (repo / "a.txt").write_text("clean\nnow flim word\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-m", "second")
    local_oid = _git(repo, "rev-parse", "HEAD")

    record = f"refs/heads/main {local_oid} refs/heads/main {remote_oid}\n"
    proc = _run_py(
        SCAN_SCRIPT,
        ["--refs", "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
        stdin_text=record,
    )
    assert proc.returncode == 1
    assert "BLOCK a.txt:2 word deny-words#1" in proc.stdout
    _assert_no_terms_in_output(proc, ["flim"])


def test_subdir_invocation_scans_whole_repo_including_sibling_dir(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    lists = _write_lists(tmp_path / "lists")

    subdir = repo / "backend"
    sibling = repo / "docs"
    subdir.mkdir()
    sibling.mkdir()
    (subdir / "clean.py").write_text("x = 1\n", encoding="utf-8")
    (sibling / "notes.md").write_text("mentions ZORBLAX here\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")

    proc_root = _run_py(
        SCAN_SCRIPT,
        ["--tree", "--lists-dir", str(lists), "--no-stale-check"],
        cwd=repo,
    )
    proc_sub = _run_py(
        SCAN_SCRIPT,
        ["--tree", "--lists-dir", str(lists), "--no-stale-check"],
        cwd=subdir,
    )
    assert proc_root.returncode == 1
    assert proc_sub.returncode == 1
    assert proc_sub.stdout == proc_root.stdout
    assert "BLOCK docs/notes.md:1 substr deny-substr#1" in proc_sub.stdout
    assert "Summary: 1 BLOCK, 0 WARN" in proc_sub.stdout
    _assert_no_terms_in_output(proc_sub, ["zorblax"])

    # Staged leak in a sibling directory is also found when invoked from subdir.
    (sibling / "staged.md").write_text("host QUUXHOST\n", encoding="utf-8")
    _git(repo, "add", "docs/staged.md")
    proc_staged = _run_py(
        SCAN_SCRIPT,
        ["--staged", "--lists-dir", str(lists), "--no-stale-check"],
        cwd=subdir,
    )
    assert proc_staged.returncode == 1
    assert "BLOCK docs/staged.md:1 substr deny-substr#2" in proc_staged.stdout
    _assert_no_terms_in_output(proc_staged, ["quuxhost"])


