#!/usr/bin/env python3
"""Scan a git tree, staged diff, commit range, pre-push refs, or message for leaks.

Modes:
  --tree [PATH]      Scan all tracked files (`git ls-files -z`), defaulting to
                     the repository root.
  --staged           Scan staged changes (`git diff --cached`).
  --range REV_RANGE  Scan every commit in `git rev-list <rev-range>` (content,
                     changed paths, blobs, and commit message).
  --message FILE     Scan a commit message file.
  --refs             Read pre-push ref records on stdin and scan ref names plus
                     every unpushed commit.

Checks:
  1. Case-insensitive substring (`deny-substr.txt`) and whole-word
     (`deny-words.txt`) matches in content/messages, paths, and ref names -> BLOCK.
  2. Fuzzy tag near-misses (alnum tokens length 5-20, within ±3 of the tag's
     length, not in the English stoplist, with difflib ratio >= 0.7 against
     `tags.txt`) -> BLOCK under `backend/tests/` or `bench-results/`, WARN
     elsewhere.
  3. `data:...base64,` URIs with an actual payload of >= 64 base64 characters ->
     BLOCK unless the file path is allowlisted in `media-allowlist.txt`.
  4. Binary or media blobs (non-UTF-8 / NUL byte, or media extension) whose
     SHA-256 is not in `media-allowlist.txt` -> BLOCK.

Output:
  `BLOCK|WARN <path>[:<line>] <check> <label>` — never prints matched terms or
  matched text. Summary counts at the end.

Exit codes:
  0  Clean (0 BLOCK findings; may have WARN).
  1  One or more BLOCK findings.
  2  Fail-closed error (missing/empty lists, stale inputs.sha256, git failure,
     or bad invocation).
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import importlib.util
import re
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

DEFAULT_LISTS_DIR = Path.home() / ".config" / "squadcam-public"
DENY_SUBSTR_NAME = "deny-substr.txt"
DENY_WORDS_NAME = "deny-words.txt"
TAGS_NAME = "tags.txt"
INPUTS_HASH_NAME = "inputs.sha256"
HAND_NAME = "hand.txt"
ALLOWLIST_NAME = "media-allowlist.txt"

EMPTY_TREE_OID = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"

MEDIA_EXTENSIONS: frozenset[str] = frozenset(
    {
        "png",
        "jpg",
        "jpeg",
        "gif",
        "webp",
        "mp4",
        "mov",
        "webm",
        "mp3",
        "wav",
        "m4a",
        "ogg",
        "pdf",
    }
)

FUZZY_BLOCK_PREFIXES: tuple[str, ...] = ("backend/tests/", "bench-results/")
FUZZY_MIN_LEN = 5
FUZZY_MAX_LEN = 20
FUZZY_LEN_DELTA = 3
FUZZY_RATIO_THRESHOLD = 0.7
FUZZY_STOPLIST: frozenset[str] = frozenset(
    {
        "arrive",
        "bearer",
        "bearers",
        "behave",
        "career",
        "derive",
        "derived",
        "descent",
        "distant",
        "driver",
        "drivers",
        "earlier",
        "easier",
        "historical",
        "isinstance",
        "nearer",
        "observer",
        "repeat",
        "repeated",
        "repeats",
        "replacement",
        "reset",
        "resets",
        "respects",
        "retrieve",
        "retrieved",
        "revert",
        "server",
        "servers",
        "wherever",
    }
)

ALNUM_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
DATA_URI_BASE64_RE = re.compile(
    r"data:[^\s\"'<>`]*base64,[A-Za-z0-9+/=_-]{64,}",
    re.IGNORECASE,
)
SHA256_RE = re.compile(r"[0-9a-fA-F]{64}")
HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class ScanError(Exception):
    """Fail-closed operational error (maps to exit code 2)."""


@dataclass(frozen=True)
class Finding:
    severity: str  # "BLOCK" or "WARN"
    display_path: str
    line_no: int | None
    check: str
    label: str


@dataclass
class DenyLists:
    substrs: list[tuple[int, str]]  # (1-based index, lowercased term)
    words: list[tuple[int, re.Pattern[str]]]  # (1-based index, compiled regex)
    tags: list[tuple[int, str]]  # (1-based index, lowercased tag)
    redaction_patterns: list[re.Pattern[str]]
    fuzzy_cache: dict[str, list[int]]


@dataclass(frozen=True)
class MediaAllowlist:
    hashes: frozenset[str]
    data_uri_paths: frozenset[str]


@dataclass(frozen=True)
class RawDiffEntry:
    dst_mode: str
    dst_oid: str
    rel_path: str


def _norm_path(path: str) -> str:
    norm = path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _has_media_extension(path: str) -> bool:
    suffix = Path(path).suffix.lower().lstrip(".")
    return suffix in MEDIA_EXTENSIONS


def _is_binary_bytes(data: bytes) -> bool:
    if b"\x00" in data:
        return True
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def _is_zero_oid(oid: str) -> bool:
    return len(oid) >= 40 and set(oid) == {"0"}


def _load_list_file(path: Path, name: str) -> list[str]:
    if not path.is_file():
        raise ScanError(f"denylist file missing: {path}")
    try:
        lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    except OSError as exc:
        raise ScanError(f"failed to read denylist file {path}: {exc}") from exc
    entries = [line for line in lines if line]
    if not entries:
        raise ScanError(f"denylist file is empty: {name} ({path})")
    return entries


def load_denylists(lists_dir: Path) -> DenyLists:
    lists_dir = lists_dir.expanduser().resolve()
    if not lists_dir.is_dir():
        raise ScanError(f"denylist directory not found: {lists_dir}")

    raw_substrs = _load_list_file(lists_dir / DENY_SUBSTR_NAME, DENY_SUBSTR_NAME)
    raw_words = _load_list_file(lists_dir / DENY_WORDS_NAME, DENY_WORDS_NAME)
    raw_tags = _load_list_file(lists_dir / TAGS_NAME, TAGS_NAME)

    substrs = [(idx, term.lower()) for idx, term in enumerate(raw_substrs, start=1)]
    words = [
        (idx, re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE))
        for idx, term in enumerate(raw_words, start=1)
    ]
    tags = [(idx, term.lower()) for idx, term in enumerate(raw_tags, start=1)]

    # Build redaction patterns (longest first) so displayed paths/refs can never
    # echo a denied term or tag.
    substr_like = sorted(
        {t for _, t in substrs} | {t for _, t in tags},
        key=len,
        reverse=True,
    )
    redaction_patterns: list[re.Pattern[str]] = [
        re.compile(re.escape(t), re.IGNORECASE) for t in substr_like
    ]
    redaction_patterns.extend(pat for _, pat in words)

    return DenyLists(
        substrs=substrs,
        words=words,
        tags=tags,
        redaction_patterns=redaction_patterns,
        fuzzy_cache={},
    )


def load_media_allowlist(path: Path, *, required: bool) -> MediaAllowlist:
    if not path.is_file():
        if required:
            raise ScanError(f"media allowlist not found: {path}")
        return MediaAllowlist(hashes=frozenset(), data_uri_paths=frozenset())
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ScanError(f"failed to read media allowlist {path}: {exc}") from exc

    hashes: set[str] = set()
    data_uri_paths: set[str] = set()
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) == 2 and SHA256_RE.fullmatch(parts[0]):
            hashes.add(parts[0].lower())
        else:
            data_uri_paths.add(_norm_path(line))
    return MediaAllowlist(
        hashes=frozenset(hashes),
        data_uri_paths=frozenset(data_uri_paths),
    )


def _load_builder_module() -> ModuleType:
    builder_path = Path(__file__).resolve().with_name("build_denylist.py")
    if not builder_path.is_file():
        raise ScanError(f"build_denylist.py not found alongside leak_scan.py: {builder_path}")
    spec = importlib.util.spec_from_file_location("_squadcam_build_denylist", builder_path)
    if spec is None or spec.loader is None:
        raise ScanError(f"unable to load build_denylist.py from {builder_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def check_staleness(
    lists_dir: Path,
    repo_root: Path,
    *,
    db_override: Path | None = None,
    hand_override: Path | None = None,
) -> None:
    """Verify `inputs.sha256` still matches current hand.txt, .env, and DB."""
    lists_dir = lists_dir.expanduser().resolve()
    hash_file = lists_dir / INPUTS_HASH_NAME
    if not hash_file.is_file():
        raise ScanError(
            f"missing {hash_file}; rerun scripts/build_denylist.py to refresh the denylist"
        )
    try:
        recorded_hash = hash_file.read_text(encoding="utf-8").strip().lower()
    except OSError as exc:
        raise ScanError(f"failed to read {hash_file}: {exc}") from exc
    if not SHA256_RE.fullmatch(recorded_hash):
        raise ScanError(
            f"invalid hash in {hash_file}; rerun scripts/build_denylist.py to refresh the denylist"
        )

    builder = _load_builder_module()
    hand_file = (
        hand_override.expanduser().resolve()
        if hand_override is not None
        else lists_dir / HAND_NAME
    )
    env_file = repo_root / ".env"
    try:
        dotenv_entries = builder.parse_dotenv(env_file)
        db_path = builder.resolve_db_path(repo_root, dotenv_entries, db_override=db_override)
        current_hash: str = builder.compute_inputs_hash(hand_file, env_file, db_path)
    except Exception as exc:
        raise ScanError(
            f"cannot verify denylist freshness ({exc}); rerun scripts/build_denylist.py"
        ) from exc

    if current_hash.lower() != recorded_hash:
        raise ScanError(
            "denylist is stale (inputs.sha256 does not match current hand.txt/.env/DB); "
            "rerun scripts/build_denylist.py"
        )


def _run_git(repo_dir: Path, args: list[str]) -> bytes:
    cmd = ["git", "-C", str(repo_dir), "-c", "core.quotepath=false", *args]
    try:
        proc = subprocess.run(cmd, capture_output=True, check=False)
    except OSError as exc:
        raise ScanError(f"failed to execute git: {exc}") from exc
    if proc.returncode != 0:
        err_msg = proc.stderr.decode("utf-8", errors="replace").strip()
        raise ScanError(f"git command failed (exit {proc.returncode}): {err_msg or 'unknown error'}")
    return proc.stdout


def _resolve_repo_root(start_dir: Path, explicit_root: Path | None) -> Path:
    if explicit_root is not None:
        return explicit_root.expanduser().resolve()
    out = _run_git(start_dir, ["rev-parse", "--show-toplevel"])
    root_str = out.decode("utf-8", errors="replace").strip()
    if not root_str:
        raise ScanError("git rev-parse --show-toplevel returned empty path")
    return Path(root_str).resolve()


def _redact_display_path(display_path: str, lists: DenyLists) -> str:
    safe = display_path
    for pat in lists.redaction_patterns:
        safe = pat.sub("<redacted>", safe)
    return safe


def _fuzzy_match_tags(tok_lower: str, lists: DenyLists) -> list[int]:
    if tok_lower in FUZZY_STOPLIST:
        return []
    cached = lists.fuzzy_cache.get(tok_lower)
    if cached is not None:
        return cached
    tok_len = len(tok_lower)
    hits: list[int] = []
    for idx, tag_lower in lists.tags:
        tag_len = len(tag_lower)
        if abs(tok_len - tag_len) > FUZZY_LEN_DELTA:
            continue
        # Upper bound on SequenceMatcher.ratio(): 2 * min(la, lb) / (la + lb).
        if 2 * min(tok_len, tag_len) < FUZZY_RATIO_THRESHOLD * (tok_len + tag_len):
            continue
        if difflib.SequenceMatcher(None, tok_lower, tag_lower).ratio() >= FUZZY_RATIO_THRESHOLD:
            hits.append(idx)
    lists.fuzzy_cache[tok_lower] = hits
    return hits


def _scan_path_or_ref(
    raw_value: str,
    display_path: str,
    lists: DenyLists,
    findings: list[Finding],
    *,
    is_ref: bool = False,
) -> None:
    lower = raw_value.lower()
    substr_check = "ref-substr" if is_ref else "path-substr"
    word_check = "ref-word" if is_ref else "path-word"
    for idx, term in lists.substrs:
        if term in lower:
            findings.append(
                Finding("BLOCK", display_path, None, substr_check, f"deny-substr#{idx}")
            )
    for idx, pat in lists.words:
        if pat.search(raw_value) is not None:
            findings.append(
                Finding("BLOCK", display_path, None, word_check, f"deny-words#{idx}")
            )


def _scan_text_lines(
    lines: Iterable[tuple[int, str]],
    *,
    display_path: str,
    norm_path: str,
    lists: DenyLists,
    allowlist: MediaAllowlist,
    findings: list[Finding],
) -> None:
    fuzzy_severity = (
        "BLOCK" if norm_path.startswith(FUZZY_BLOCK_PREFIXES) else "WARN"
    )
    allow_data_uri = bool(norm_path) and norm_path in allowlist.data_uri_paths

    for line_no, text in lines:
        lower = text.lower()
        for idx, term in lists.substrs:
            if term in lower:
                findings.append(
                    Finding("BLOCK", display_path, line_no, "substr", f"deny-substr#{idx}")
                )
        for idx, pat in lists.words:
            if pat.search(text) is not None:
                findings.append(
                    Finding("BLOCK", display_path, line_no, "word", f"deny-words#{idx}")
                )

        matched_tag_indices: set[int] = set()
        for match in ALNUM_TOKEN_RE.finditer(text):
            tok = match.group(0)
            if FUZZY_MIN_LEN <= len(tok) <= FUZZY_MAX_LEN:
                for tag_idx in _fuzzy_match_tags(tok.lower(), lists):
                    matched_tag_indices.add(tag_idx)
        for tag_idx in sorted(matched_tag_indices):
            findings.append(
                Finding(fuzzy_severity, display_path, line_no, "fuzzy", f"tags#{tag_idx}")
            )

        if not allow_data_uri and DATA_URI_BASE64_RE.search(text) is not None:
            findings.append(
                Finding("BLOCK", display_path, line_no, "data-uri", "media-allowlist")
            )


def _check_blob(
    data: bytes,
    rel_path: str,
    allowlist: MediaAllowlist,
    findings: list[Finding],
) -> bool:
    """Run check 4 on blob bytes. Returns True if the blob is binary (non-UTF-8)."""
    is_bin = _is_binary_bytes(data)
    if is_bin or _has_media_extension(rel_path):
        digest = hashlib.sha256(data).hexdigest()
        if digest not in allowlist.hashes:
            findings.append(
                Finding("BLOCK", rel_path, None, "binary", "media-allowlist")
            )
    return is_bin


def _parse_raw_diff(raw_output: bytes) -> list[RawDiffEntry]:
    if not raw_output:
        return []
    tokens = raw_output.split(b"\x00")
    entries: list[RawDiffEntry] = []
    idx = 0
    while idx < len(tokens):
        meta_bytes = tokens[idx]
        if not meta_bytes:
            idx += 1
            continue
        meta = meta_bytes.decode("utf-8", errors="replace")
        if not meta.startswith(":"):
            raise ScanError("unexpected git diff --raw output format")
        parts = meta[1:].split()
        if len(parts) < 5:
            raise ScanError("unexpected git diff --raw metadata fields")
        dst_mode = parts[1]
        dst_oid = parts[3]
        if idx + 1 >= len(tokens):
            raise ScanError("truncated git diff --raw path entry")
        rel_path = _norm_path(tokens[idx + 1].decode("utf-8", errors="replace"))
        entries.append(RawDiffEntry(dst_mode=dst_mode, dst_oid=dst_oid, rel_path=rel_path))
        idx += 2
    return entries


def _parse_diff_plus_path(line: str) -> str | None:
    if line == "+++ /dev/null":
        return None
    if line.startswith("+++ b/"):
        return _norm_path(line[6:])
    if line.startswith('+++ "b/') and line.endswith('"'):
        inner = line[7:-1]
        try:
            decoded = bytes(inner, "utf-8").decode("unicode_escape")
        except UnicodeDecodeError:
            decoded = inner
        return _norm_path(decoded)
    return None


def _parse_added_lines(diff_bytes: bytes) -> dict[str, list[tuple[int, str]]]:
    """Parse `-U0` unified diff bytes into `{rel_path: [(line_no, text), ...]}`."""
    text = diff_bytes.decode("utf-8", errors="replace")
    per_file: dict[str, list[tuple[int, str]]] = {}
    current_path: str | None = None
    rem_old = 0
    rem_new = 0
    cur_new_line = 0

    for line in text.splitlines():
        if rem_old > 0 or rem_new > 0:
            if line.startswith("+"):
                rem_new -= 1
                if current_path is not None:
                    per_file.setdefault(current_path, []).append((cur_new_line, line[1:]))
                cur_new_line += 1
            elif line.startswith("-"):
                rem_old -= 1
            elif line.startswith(" "):
                rem_old -= 1
                rem_new -= 1
                cur_new_line += 1
            elif line.startswith("\\"):
                # "\ No newline at end of file" does not consume hunk counts.
                continue
            else:
                # Defensive reset if git emitted a boundary outside counts.
                rem_old = 0
                rem_new = 0
            continue

        if line.startswith("diff --git "):
            current_path = None
            continue
        if line.startswith("+++ "):
            current_path = _parse_diff_plus_path(line)
            continue
        match = HUNK_HEADER_RE.match(line)
        if match is not None:
            rem_old = int(match.group(2)) if match.group(2) is not None else 1
            cur_new_line = int(match.group(3))
            rem_new = int(match.group(4)) if match.group(4) is not None else 1

    return per_file


def _scan_diff_pair(
    repo_root: Path,
    raw_args: list[str],
    patch_args: list[str],
    lists: DenyLists,
    allowlist: MediaAllowlist,
    findings: list[Finding],
) -> None:
    raw_out = _run_git(repo_root, raw_args)
    entries = _parse_raw_diff(raw_out)
    for entry in entries:
        _scan_path_or_ref(entry.rel_path, entry.rel_path, lists, findings, is_ref=False)
        if entry.dst_mode == "160000" or _is_zero_oid(entry.dst_oid):
            continue
        blob = _run_git(repo_root, ["cat-file", "blob", entry.dst_oid])
        _check_blob(blob, entry.rel_path, allowlist, findings)

    patch_out = _run_git(repo_root, patch_args)
    added = _parse_added_lines(patch_out)
    for rel_path, lines in added.items():
        _scan_text_lines(
            lines,
            display_path=rel_path,
            norm_path=rel_path,
            lists=lists,
            allowlist=allowlist,
            findings=findings,
        )


def scan_tree(
    target_path: Path,
    repo_root: Path,
    lists: DenyLists,
    allowlist: MediaAllowlist,
    findings: list[Finding],
) -> None:
    resolved_target = target_path.expanduser().resolve()
    if not resolved_target.exists():
        raise ScanError(f"target path does not exist: {target_path}")

    ls_args = ["ls-files", "-z"]
    if resolved_target != repo_root:
        try:
            rel_scope = resolved_target.relative_to(repo_root)
        except ValueError as exc:
            raise ScanError(
                f"target path {resolved_target} is outside repository root {repo_root}"
            ) from exc
        ls_args.extend(["--", rel_scope.as_posix()])

    out = _run_git(repo_root, ls_args)
    paths = [
        _norm_path(raw.decode("utf-8", errors="replace"))
        for raw in out.split(b"\x00")
        if raw
    ]

    for rel_path in paths:
        _scan_path_or_ref(rel_path, rel_path, lists, findings, is_ref=False)
        full_path = repo_root / rel_path
        if full_path.is_symlink():
            try:
                target_text = str(full_path.readlink())
            except OSError as exc:
                raise ScanError(f"failed to read symlink {rel_path}: {exc}") from exc
            _scan_text_lines(
                [(1, target_text)],
                display_path=rel_path,
                norm_path=rel_path,
                lists=lists,
                allowlist=allowlist,
                findings=findings,
            )
            continue
        if full_path.is_dir():
            # Tracked gitlink / submodule directory
            continue
        if full_path.is_file():
            try:
                data = full_path.read_bytes()
            except OSError as exc:
                raise ScanError(f"failed to read file {rel_path}: {exc}") from exc
        else:
            # Tracked in index but missing in working tree: scan indexed blob.
            data = _run_git(repo_root, ["show", f":{rel_path}"])

        is_bin = _check_blob(data, rel_path, allowlist, findings)
        if not is_bin:
            text = data.decode("utf-8")
            _scan_text_lines(
                enumerate(text.splitlines(), start=1),
                display_path=rel_path,
                norm_path=rel_path,
                lists=lists,
                allowlist=allowlist,
                findings=findings,
            )


def scan_staged(
    repo_root: Path,
    lists: DenyLists,
    allowlist: MediaAllowlist,
    findings: list[Finding],
) -> None:
    _scan_diff_pair(
        repo_root,
        ["diff", "--cached", "--raw", "-z", "--no-renames", "--diff-filter=ACMRT"],
        [
            "diff",
            "--cached",
            "-U0",
            "--no-color",
            "--no-ext-diff",
            "--no-renames",
            "--diff-filter=ACMRT",
        ],
        lists,
        allowlist,
        findings,
    )


def _scan_commit(
    repo_root: Path,
    sha: str,
    lists: DenyLists,
    allowlist: MediaAllowlist,
    findings: list[Finding],
) -> None:
    msg_bytes = _run_git(repo_root, ["log", "-1", "--format=%B", sha])
    msg_text = msg_bytes.decode("utf-8", errors="replace")
    _scan_text_lines(
        enumerate(msg_text.splitlines(), start=1),
        display_path=f"commit:{sha[:12]}",
        norm_path="",
        lists=lists,
        allowlist=allowlist,
        findings=findings,
    )

    parents_out = _run_git(repo_root, ["rev-list", "--parents", "-n", "1", sha])
    parent_tokens = parents_out.decode("utf-8", errors="replace").strip().split()
    base_oid = parent_tokens[1] if len(parent_tokens) >= 2 else EMPTY_TREE_OID

    _scan_diff_pair(
        repo_root,
        ["diff", "--raw", "-z", "--no-renames", "--diff-filter=ACMRT", base_oid, sha],
        [
            "diff",
            "-U0",
            "--no-color",
            "--no-ext-diff",
            "--no-renames",
            "--diff-filter=ACMRT",
            base_oid,
            sha,
        ],
        lists,
        allowlist,
        findings,
    )


def scan_range(
    repo_root: Path,
    rev_range: str,
    lists: DenyLists,
    allowlist: MediaAllowlist,
    findings: list[Finding],
) -> None:
    out = _run_git(repo_root, ["rev-list", rev_range])
    commits = [line.strip() for line in out.decode("utf-8", errors="replace").splitlines() if line.strip()]
    for sha in commits:
        _scan_commit(repo_root, sha, lists, allowlist, findings)


def scan_refs(
    repo_root: Path,
    stdin_text: str,
    lists: DenyLists,
    allowlist: MediaAllowlist,
    findings: list[Finding],
) -> None:
    seen_commits: set[str] = set()
    for line_no, raw_line in enumerate(stdin_text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) != 4:
            raise ScanError(f"malformed pre-push ref record on stdin line {line_no}")
        local_ref, local_oid, remote_ref, remote_oid = parts
        if _is_zero_oid(local_oid):
            # Ref deletion: skip.
            continue

        _scan_path_or_ref(local_ref, f"ref:{local_ref}", lists, findings, is_ref=True)
        if remote_ref != local_ref:
            _scan_path_or_ref(remote_ref, f"ref:{remote_ref}", lists, findings, is_ref=True)

        if _is_zero_oid(remote_oid):
            rev_out = _run_git(repo_root, ["rev-list", local_oid, "--not", "--remotes"])
        else:
            rev_out = _run_git(repo_root, ["rev-list", f"{remote_oid}..{local_oid}"])

        for sha_line in rev_out.decode("utf-8", errors="replace").splitlines():
            sha = sha_line.strip()
            if sha and sha not in seen_commits:
                seen_commits.add(sha)
                _scan_commit(repo_root, sha, lists, allowlist, findings)


def scan_message(
    message_file: Path,
    lists: DenyLists,
    allowlist: MediaAllowlist,
    findings: list[Finding],
) -> None:
    if not message_file.is_file():
        raise ScanError(f"commit message file not found: {message_file}")
    try:
        text = message_file.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ScanError(f"failed to read commit message file {message_file}: {exc}") from exc
    _scan_text_lines(
        enumerate(text.splitlines(), start=1),
        display_path="commit-msg",
        norm_path="",
        lists=lists,
        allowlist=allowlist,
        findings=findings,
    )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scan a git tree, staged diff, commit range, refs, or message for private leaks."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--tree",
        nargs="?",
        const="",
        default=None,
        metavar="PATH",
        help="Scan all tracked files under PATH (default: repository root).",
    )
    mode.add_argument(
        "--staged",
        action="store_true",
        help="Scan staged changes (git diff --cached).",
    )
    mode.add_argument(
        "--range",
        dest="rev_range",
        default=None,
        metavar="REV_RANGE",
        help="Scan every commit in `git rev-list <rev-range>`.",
    )
    mode.add_argument(
        "--message",
        type=Path,
        default=None,
        metavar="FILE",
        help="Scan a commit message file.",
    )
    mode.add_argument(
        "--refs",
        action="store_true",
        help="Read pre-push ref records from stdin and scan refs and commits.",
    )

    parser.add_argument(
        "--lists-dir",
        type=Path,
        default=DEFAULT_LISTS_DIR,
        help=f"Directory holding deny-substr.txt, deny-words.txt, tags.txt (default: {DEFAULT_LISTS_DIR}).",
    )
    parser.add_argument(
        "--no-stale-check",
        action="store_true",
        help="Skip verifying inputs.sha256 against current hand.txt, .env, and DB.",
    )
    parser.add_argument(
        "--ci",
        action="store_true",
        help="CI mode: equivalent to --no-stale-check using lists from --lists-dir.",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=None,
        help="Explicit repository root (default: auto-detected via git rev-parse).",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Optional explicit SQLite DB path for the staleness check.",
    )
    parser.add_argument(
        "--hand-file",
        type=Path,
        default=None,
        help="Optional explicit hand.txt path for the staleness check.",
    )
    parser.add_argument(
        "--allowlist",
        type=Path,
        default=None,
        help="Optional explicit media-allowlist.txt path (default: <repo-root>/media-allowlist.txt).",
    )
    return parser.parse_args(argv)


def _detect_start_dir(args: argparse.Namespace) -> Path:
    if args.tree:
        target = Path(args.tree).expanduser().resolve()
        if not target.exists():
            raise ScanError(f"target path does not exist: {args.tree}")
        return target if target.is_dir() else target.parent
    return Path.cwd().resolve()


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return 0 if code == 0 else 2

    skip_stale = bool(args.no_stale_check or args.ci)

    try:
        lists = load_denylists(args.lists_dir)

        start_dir = _detect_start_dir(args)
        if args.message is not None and args.repo_root is None:
            try:
                repo_root = _resolve_repo_root(start_dir, None)
            except ScanError:
                repo_root = Path(__file__).resolve().parents[1]
        else:
            repo_root = _resolve_repo_root(start_dir, args.repo_root)

        if not skip_stale:
            check_staleness(
                args.lists_dir,
                repo_root,
                db_override=args.db,
                hand_override=args.hand_file,
            )

        allowlist_path = (
            args.allowlist.expanduser().resolve()
            if args.allowlist is not None
            else repo_root / ALLOWLIST_NAME
        )
        allowlist = load_media_allowlist(
            allowlist_path,
            required=args.allowlist is not None,
        )

        findings: list[Finding] = []
        if args.tree is not None:
            tree_target = Path(args.tree) if args.tree else repo_root
            scan_tree(tree_target, repo_root, lists, allowlist, findings)
        elif args.staged:
            scan_staged(repo_root, lists, allowlist, findings)
        elif args.rev_range is not None:
            scan_range(repo_root, args.rev_range, lists, allowlist, findings)
        elif args.message is not None:
            scan_message(args.message, lists, allowlist, findings)
        elif args.refs:
            scan_refs(repo_root, sys.stdin.read(), lists, allowlist, findings)
    except ScanError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    block_count = 0
    warn_count = 0
    for f in findings:
        if f.severity == "BLOCK":
            block_count += 1
        else:
            warn_count += 1
        safe_path = _redact_display_path(f.display_path, lists)
        loc = f"{safe_path}:{f.line_no}" if f.line_no is not None else safe_path
        print(f"{f.severity} {loc} {f.check} {f.label}")

    print(f"Summary: {block_count} BLOCK, {warn_count} WARN")
    return 1 if block_count > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
