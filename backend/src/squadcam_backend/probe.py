"""Thin ffprobe wrappers. ffprobe must be on PATH."""

from __future__ import annotations

import logging
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from .errors import describe, describe_exit, redact, summarize

log = logging.getLogger(__name__)

# A header read of a local file returns in well under a second; this only exists so
# a wedged ffprobe cannot hold the single worker thread forever.
_PROBE_TIMEOUT_S = 30


def _probe(path: Path, entry: str) -> str:
    # ffprobe has no -nostdin (it rejects the option), so stdin is closed instead.
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", entry,
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, encoding="utf-8", errors="replace", check=False,
            stdin=subprocess.DEVNULL, timeout=_PROBE_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as exc:
        # "" is what a failed probe already returns, and both callers read it as None.
        log.warning("probe: ffprobe timed out reading %s of %s (%s)",
                    entry, path.name, summarize(describe(exc)))
        return ""
    if out.returncode != 0:
        log.warning("probe: ffprobe failed reading %s of %s (%s)",
                    entry, path.name, summarize(describe_exit(out)))
    return (out.stdout or "").strip()


def probe_duration(path: Path) -> float | None:
    raw = _probe(path, "format=duration")
    if not raw:
        return None
    line = raw.splitlines()[0]
    try:
        return float(line)
    except ValueError:
        log.warning("probe_duration: unparseable duration %r for %s", redact(line, 100), path.name)
        return None


def probe_creation_time_utc(path: Path) -> datetime | None:
    """Container `creation_time`, as an aware UTC datetime.

    Confirmed genuinely-UTC for NVIDIA `.DVR.mp4` (spike §1) — a straight read,
    no timezone conversion. Returns None when the tag is absent (screenshots).
    """
    raw = _probe(path, "format_tags=creation_time")
    if not raw:
        return None
    text = raw.splitlines()[0].replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        log.warning("probe_creation_time_utc: unparseable creation_time %r for %s",
                    redact(text, 100), path.name)
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)
