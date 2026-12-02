#!/usr/bin/env python3
"""Build the out-of-repo leak-guard denylists atomically from private sources.

Sources:
  1. `<out-dir>/hand.txt` (default `~/.config/squadcam-public/hand.txt`):
     `substr: <term>`, `word: <term>`, `keep: <term>` (`#` comments, blanks ignored).
  2. The SQLite DB (read-only `file:...?mode=ro`), resolved from `--db`, else
     `SQUADCAM_DB_PATH` in the environment, else `SQUADCAM_DB_PATH` in `<repo-root>/.env`:
     `users.(gamertag, real_name, login, resilio_folder, slack_user_id)`,
     `gamertags.tag`, `games.slack_channel` (non-null).
  3. Values of secret-like keys (`TOKEN|SECRET|KEY|PASSWORD`, len >= 8) in `.env`.

Outputs (written atomically only after every source succeeds):
  - `deny-substr.txt`  case-insensitive substrings
  - `deny-words.txt`   case-insensitive whole words
  - `tags.txt`         gamertags for fuzzy near-miss matching
  - `inputs.sha256`    SHA-256 of the inputs for `leak_scan.py` staleness checks

With `--ci-json PATH`, builds a fresh, credential-free snapshot (hand list + DB
identifiers + tag stems, excluding `.env` secret values and without merging
prior runs) and writes `{"deny-substr", "deny-words", "tags"}` atomically with
mode 0600 without touching `--out-dir` output files.

Existing entries in the output files are never dropped (rotated/renamed values
stay forbidden). Never prints term or secret values — only per-file counts.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import urllib.parse
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

DEFAULT_OUT_DIR = Path.home() / ".config" / "squadcam-public"
SECRET_KEY_RE = re.compile(r"TOKEN|SECRET|KEY|PASSWORD", re.IGNORECASE)
INLINE_COMMENT_RE = re.compile(r"\s+#")

DENY_SUBSTR_NAME = "deny-substr.txt"
DENY_WORDS_NAME = "deny-words.txt"
TAGS_NAME = "tags.txt"
INPUTS_HASH_NAME = "inputs.sha256"
HAND_NAME = "hand.txt"


class DenylistError(Exception):
    """Raised when any source cannot be read or validated."""


@dataclass(frozen=True)
class HandEntries:
    substrs: list[str]
    words: list[str]
    keeps: list[str]


@dataclass(frozen=True)
class DbEntries:
    gamertags: list[str]
    other: list[str]


def parse_dotenv(env_file: Path) -> dict[str, str]:
    """Parse KEY=VALUE pairs from a `.env` file without printing values."""
    if not env_file.is_file():
        raise DenylistError(f".env file not found: {env_file}")
    try:
        raw_text = env_file.read_text(encoding="utf-8")
    except OSError as exc:
        raise DenylistError(f"failed to read .env file {env_file}: {exc}") from exc

    entries: dict[str, str] = {}
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, sep, raw_val = line.partition("=")
        if not sep:
            continue
        key = key.strip()
        if not key:
            continue
        val = raw_val.strip()
        if val and val[0] in ("'", '"'):
            quote = val[0]
            if quote == '"':
                end = _find_unescaped_quote(val, 1, '"')
                val = val[1:end] if end != -1 else val[1:]
                val = val.replace('\\"', '"')
            else:
                end = val.find("'", 1)
                val = val[1:end] if end != -1 else val[1:]
        else:
            match = INLINE_COMMENT_RE.search(val)
            if match is not None:
                val = val[: match.start()].rstrip()
        entries[key] = val.strip()
    return entries


def _find_unescaped_quote(text: str, start: int, quote: str) -> int:
    idx = start
    while idx < len(text):
        ch = text[idx]
        if ch == "\\" and idx + 1 < len(text):
            idx += 2
            continue
        if ch == quote:
            return idx
        idx += 1
    return -1


def parse_hand_file(hand_file: Path) -> HandEntries:
    """Parse `substr:`, `word:`, `keep:` lines from `hand.txt`."""
    if not hand_file.is_file():
        raise DenylistError(f"hand list not found: {hand_file}")
    try:
        raw_text = hand_file.read_text(encoding="utf-8")
    except OSError as exc:
        raise DenylistError(f"failed to read hand list {hand_file}: {exc}") from exc

    substrs: list[str] = []
    words: list[str] = []
    keeps: list[str] = []
    for line_no, raw_line in enumerate(raw_text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        kind, sep, rest = line.partition(":")
        if not sep:
            raise DenylistError(
                f"invalid entry in {hand_file}:{line_no} (expected 'substr:', 'word:', or 'keep:')"
            )
        kind_lower = kind.strip().lower()
        term = rest.strip()
        if kind_lower == "substr":
            if term:
                substrs.append(term)
        elif kind_lower == "word":
            if term:
                words.append(term)
        elif kind_lower == "keep":
            if term:
                keeps.append(term)
        else:
            raise DenylistError(
                f"unknown prefix in {hand_file}:{line_no} (expected 'substr:', 'word:', or 'keep:')"
            )
    return HandEntries(substrs=substrs, words=words, keeps=keeps)


def resolve_db_path(
    repo_root: Path,
    dotenv_entries: dict[str, str],
    db_override: Path | None = None,
) -> Path:
    """Resolve the SQLite DB path from `--db`, else env, else `.env`."""
    if db_override is not None:
        return db_override.expanduser().resolve()
    env_val = os.environ.get("SQUADCAM_DB_PATH", "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()
    dotenv_val = dotenv_entries.get("SQUADCAM_DB_PATH", "").strip()
    if not dotenv_val:
        raise DenylistError(
            "SQUADCAM_DB_PATH is not set in the environment or in .env"
        )
    candidate = Path(dotenv_val).expanduser()
    if not candidate.is_absolute():
        candidate = repo_root / candidate
    return candidate.resolve()


def read_db_entries(db_path: Path) -> DbEntries:
    """Read identity and channel strings from the SQLite DB in read-only mode."""
    if not db_path.is_file():
        raise DenylistError(f"SQLite DB not found: {db_path}")
    uri = f"file:{urllib.parse.quote(str(db_path.resolve()), safe='/')}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        raise DenylistError(f"failed to open DB read-only at {db_path}: {exc}") from exc

    gamertags: set[str] = set()
    other: set[str] = set()
    try:
        cur = conn.cursor()
        for row in cur.execute(
            "SELECT gamertag, real_name, login, resilio_folder, slack_user_id FROM users"
        ):
            gt, real_name, login, resilio_folder, slack_user_id = row
            if isinstance(gt, str) and gt.strip():
                gamertags.add(gt.strip())
            for val in (real_name, login, resilio_folder, slack_user_id):
                if isinstance(val, str) and val.strip():
                    other.add(val.strip())

        for (tag,) in cur.execute("SELECT tag FROM gamertags"):
            if isinstance(tag, str) and tag.strip():
                gamertags.add(tag.strip())

        for (channel,) in cur.execute(
            "SELECT slack_channel FROM games WHERE slack_channel IS NOT NULL"
        ):
            if isinstance(channel, str) and channel.strip():
                other.add(channel.strip())
    except sqlite3.Error as exc:
        raise DenylistError(f"failed to query DB at {db_path}: {exc}") from exc
    finally:
        conn.close()

    return DbEntries(gamertags=sorted(gamertags), other=sorted(other))


def compute_inputs_hash(
    hand_file: Path,
    env_file: Path,
    db_path: Path,
    db_entries: DbEntries | None = None,
) -> str:
    """Compute a deterministic SHA-256 over hand.txt, .env, and queried DB rows."""
    if not hand_file.is_file():
        raise DenylistError(f"hand list not found: {hand_file}")
    if not env_file.is_file():
        raise DenylistError(f".env file not found: {env_file}")
    try:
        hand_bytes = hand_file.read_bytes()
        env_bytes = env_file.read_bytes()
    except OSError as exc:
        raise DenylistError(f"failed to read input files for hash: {exc}") from exc

    entries = db_entries if db_entries is not None else read_db_entries(db_path)
    db_payload = json.dumps(
        {"gamertags": entries.gamertags, "other": entries.other},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")

    digest = hashlib.sha256()
    for label, payload in ((b"hand", hand_bytes), (b"env", env_bytes), (b"db", db_payload)):
        digest.update(label)
        digest.update(b"\x00")
        digest.update(str(len(payload)).encode("ascii"))
        digest.update(b"\x00")
        digest.update(payload)
        digest.update(b"\x00")
    return digest.hexdigest()


def _read_existing_list(path: Path) -> list[str]:
    if not path.exists():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DenylistError(f"failed to read existing list {path}: {exc}") from exc
    return [line.strip() for line in text.splitlines() if line.strip()]


def _merge_terms(existing: Iterable[str], new: Iterable[str]) -> list[str]:
    """Union existing and new terms, deduping case-insensitively and sorting."""
    by_lower: dict[str, str] = {}
    for term in existing:
        cleaned = term.strip()
        if cleaned and cleaned.lower() not in by_lower:
            by_lower[cleaned.lower()] = cleaned
    for term in new:
        cleaned = term.strip()
        if cleaned and cleaned.lower() not in by_lower:
            by_lower[cleaned.lower()] = cleaned
    return sorted(by_lower.values(), key=lambda s: (s.lower(), s))


def _atomic_write_text(dest: Path, content: str) -> None:
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=dest.parent,
            prefix=f".{dest.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, dest)
    except OSError as exc:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise DenylistError(f"failed to write {dest}: {exc}") from exc


def _tag_stem(tag: str) -> str:
    alnum = "".join(ch.lower() for ch in tag if ch.isalnum())
    return alnum[:6]


def _is_kept(term: str, keep_lower: set[str]) -> bool:
    """Return True when a candidate is explicitly public via `keep:` entries.

    Matches exact case-insensitive equality OR a login (`local@domain`) whose
    local part before `@` equals a keep term. Never uses plain substring
    matching, because a kept short name can be a substring of a private tag.
    """
    lower = term.strip().lower()
    if not lower:
        return False
    if lower in keep_lower:
        return True
    local, sep, domain = lower.partition("@")
    return bool(sep and local and domain and local in keep_lower)


def _dotenv_secrets(dotenv_entries: dict[str, str]) -> list[tuple[str, str]]:
    """Return (key, value) pairs for secret-like `.env` entries (len >= 8)."""
    secrets: list[tuple[str, str]] = []
    for key, raw_val in dotenv_entries.items():
        val = raw_val.strip()
        if SECRET_KEY_RE.search(key) and len(val) >= 8:
            secrets.append((key, val))
    return secrets


def _collect_terms(
    hand: HandEntries,
    db_entries: DbEntries,
    *,
    extra_substrs: Iterable[str] = (),
) -> tuple[list[str], list[str], list[str], set[str]]:
    """Classify hand, DB, and optional extra terms with keep-list filtering."""
    keep_lower = {k.strip().lower() for k in hand.keeps if k.strip()}

    new_substr: list[str] = []
    new_words: list[str] = []
    new_tags: list[str] = []

    def add_candidate(raw_term: str, *, force_word: bool = False) -> None:
        term = raw_term.strip()
        if not term or _is_kept(term, keep_lower):
            return
        if force_word or len(term) < 5:
            new_words.append(term)
        else:
            new_substr.append(term)

    for term in hand.substrs:
        add_candidate(term, force_word=False)
    for term in hand.words:
        add_candidate(term, force_word=True)

    for tag in db_entries.gamertags:
        cleaned = tag.strip()
        if not cleaned or _is_kept(cleaned, keep_lower):
            continue
        new_tags.append(cleaned)
        add_candidate(cleaned, force_word=False)
        stem = _tag_stem(cleaned)
        if len(stem) >= 5 and not _is_kept(stem, keep_lower):
            new_substr.append(stem)

    for val in db_entries.other:
        add_candidate(val, force_word=False)

    for val in extra_substrs:
        add_candidate(val, force_word=False)

    return new_substr, new_words, new_tags, keep_lower


def _assert_no_secrets_in_terms(
    term_lists: dict[str, list[str]],
    dotenv_entries: dict[str, str],
) -> None:
    """Fail closed if any `.env` secret value appears in any CI term."""
    secrets = _dotenv_secrets(dotenv_entries)
    for list_name, terms in term_lists.items():
        for term in terms:
            term_lower = term.lower()
            for key, secret_val in secrets:
                if secret_val.lower() in term_lower:
                    raise DenylistError(
                        f"refusing to write CI payload: value of .env key {key} "
                        f"appeared in {list_name}"
                    )


def build_denylist(
    out_dir: Path,
    repo_root: Path,
    db_override: Path | None = None,
    hand_override: Path | None = None,
) -> dict[str, int]:
    """Read all sources, merge with existing lists, and write atomically."""
    out_dir = out_dir.expanduser().resolve()
    repo_root = repo_root.expanduser().resolve()
    hand_file = (
        hand_override.expanduser().resolve()
        if hand_override is not None
        else out_dir / HAND_NAME
    )
    env_file = repo_root / ".env"

    # 1. Read every source BEFORE writing anything.
    hand = parse_hand_file(hand_file)
    dotenv_entries = parse_dotenv(env_file)
    db_path = resolve_db_path(repo_root, dotenv_entries, db_override=db_override)
    db_entries = read_db_entries(db_path)
    inputs_hash = compute_inputs_hash(hand_file, env_file, db_path, db_entries=db_entries)

    existing_substr = _read_existing_list(out_dir / DENY_SUBSTR_NAME)
    existing_words = _read_existing_list(out_dir / DENY_WORDS_NAME)
    existing_tags = _read_existing_list(out_dir / TAGS_NAME)

    # 2. Classify new terms (including `.env` secret values).
    new_substr, new_words, new_tags, keep_lower = _collect_terms(
        hand,
        db_entries,
        extra_substrs=(val for _, val in _dotenv_secrets(dotenv_entries)),
    )

    # 3. Merge old ∪ new (never drop prior non-kept terms), dedupe, sort.
    kept_existing_substr = [t for t in existing_substr if not _is_kept(t, keep_lower)]
    kept_existing_words = [t for t in existing_words if not _is_kept(t, keep_lower)]
    kept_existing_tags = [t for t in existing_tags if not _is_kept(t, keep_lower)]
    merged_substr = _merge_terms(kept_existing_substr, new_substr)
    merged_words = _merge_terms(kept_existing_words, new_words)
    merged_tags = _merge_terms(kept_existing_tags, new_tags)

    # 4. Write all outputs atomically.
    out_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(
        out_dir / DENY_SUBSTR_NAME,
        "".join(f"{t}\n" for t in merged_substr),
    )
    _atomic_write_text(
        out_dir / DENY_WORDS_NAME,
        "".join(f"{t}\n" for t in merged_words),
    )
    _atomic_write_text(
        out_dir / TAGS_NAME,
        "".join(f"{t}\n" for t in merged_tags),
    )
    _atomic_write_text(out_dir / INPUTS_HASH_NAME, f"{inputs_hash}\n")

    return {
        DENY_SUBSTR_NAME: len(merged_substr),
        DENY_WORDS_NAME: len(merged_words),
        TAGS_NAME: len(merged_tags),
    }


def build_ci_json(
    ci_json_path: Path,
    out_dir: Path,
    repo_root: Path,
    db_override: Path | None = None,
    hand_override: Path | None = None,
) -> dict[str, int]:
    """Build a fresh, credential-free CI JSON payload and write it atomically (0600)."""
    ci_json_path = ci_json_path.expanduser().resolve()
    out_dir = out_dir.expanduser().resolve()
    repo_root = repo_root.expanduser().resolve()
    hand_file = (
        hand_override.expanduser().resolve()
        if hand_override is not None
        else out_dir / HAND_NAME
    )
    env_file = repo_root / ".env"

    # 1. Read every source BEFORE writing anything (never read/touch out_dir outputs).
    hand = parse_hand_file(hand_file)
    dotenv_entries = parse_dotenv(env_file)
    db_path = resolve_db_path(repo_root, dotenv_entries, db_override=db_override)
    db_entries = read_db_entries(db_path)

    # 2. Classify fresh snapshot (hand + DB + tag stems, excluding `.env` secrets).
    new_substr, new_words, new_tags, _ = _collect_terms(hand, db_entries)
    ci_substr = _merge_terms((), new_substr)
    ci_words = _merge_terms((), new_words)
    ci_tags = _merge_terms((), new_tags)

    # 3. Fail closed if any `.env` secret value leaked into any term list.
    _assert_no_secrets_in_terms(
        {
            "deny-substr": ci_substr,
            "deny-words": ci_words,
            "tags": ci_tags,
        },
        dotenv_entries,
    )

    # 4. Write the JSON payload atomically with mode 0600.
    payload = {
        "deny-substr": "".join(f"{t}\n" for t in ci_substr),
        "deny-words": "".join(f"{t}\n" for t in ci_words),
        "tags": "".join(f"{t}\n" for t in ci_tags),
    }
    ci_json_path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(ci_json_path, json.dumps(payload, indent=2) + "\n")

    return {
        "deny-substr": len(ci_substr),
        "deny-words": len(ci_words),
        "tags": len(ci_tags),
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    default_repo_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description="Build out-of-repo leak-guard denylists from private sources."
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help=f"Output directory for denylist files (default: {DEFAULT_OUT_DIR})",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=default_repo_root,
        help="Repository root containing .env (default: auto-detected from script location)",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Optional explicit path to the SQLite DB (overrides SQUADCAM_DB_PATH)",
    )
    parser.add_argument(
        "--hand-file",
        type=Path,
        default=None,
        help="Optional explicit path to hand.txt (default: <out-dir>/hand.txt)",
    )
    parser.add_argument(
        "--ci-json",
        type=Path,
        default=None,
        help=(
            "Write a fresh, credential-free JSON payload for CI (LEAK_SCAN_LISTS) to PATH "
            "with mode 0600 without touching --out-dir output files"
        ),
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        if args.ci_json is not None:
            counts = build_ci_json(
                ci_json_path=args.ci_json,
                out_dir=args.out_dir,
                repo_root=args.repo_root,
                db_override=args.db,
                hand_override=args.hand_file,
            )
        else:
            counts = build_denylist(
                out_dir=args.out_dir,
                repo_root=args.repo_root,
                db_override=args.db,
                hand_override=args.hand_file,
            )
    except DenylistError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    for name, count in counts.items():
        print(f"{name}: {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
