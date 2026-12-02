"""Capture-time parsing: clip filename (or container / mtime) -> UTC instant.

This is the co-op correlation key (R8) — get it right at ingest. The rules are
empirically verified in `docs/research/spike-filename-formats.md` (D5):

  * Filenames carry **local wall-clock time with no offset**. Convert with the
    owner's IANA zone (`zoneinfo`), never a fixed offset — DST makes the same
    label mean different UTC instants across the year.
  * Parse-order: filename grammar -> container `creation_time` (ffprobe, already
    UTC for NVIDIA) -> file mtime (last resort; any copy step can change mtime).
  * DST fold (a local time that occurs twice): default to the pre-transition
    (DST-active, first) occurrence.
  * DST gap (a local time that never occurs): flag it — it signals a bad clock
    or hand-edited filename, and must not be silently normalized.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from .models import SourceTool


class NonexistentLocalTime(ValueError):
    """A naive local time that falls in a spring-forward DST gap (never happened)."""


@dataclass(frozen=True)
class ParsedFilename:
    source_tool: SourceTool
    naive_local: datetime
    game_token: str | None  # the literal game name in the filename; None for Steam
    is_screenshot: bool


# NVIDIA: "<game> [Screenshot ]<YYYY.MM.DD> - <HH.MM.SS>.<counter>[.DVR].<ext>"
# The trailing counter is a sequential index, NOT centiseconds (spike §2a).
_NVIDIA_RE = re.compile(
    r"^(?P<game>.+?)"
    r"(?P<shot> Screenshot)?"
    r" (?P<Y>\d{4})\.(?P<Mo>\d{2})\.(?P<D>\d{2})"
    r" - (?P<H>\d{2})\.(?P<Mi>\d{2})\.(?P<S>\d{2})"
    r"\.(?P<counter>\d+)"
    r"(?P<dvr>\.DVR)?"
    r"\.(?P<ext>mp4|jxr|png)$"
)

# Steam overlay stills: "YYYYMMDDHHMMSS_N.jpg" — all-digit stem, no game name.
_STEAM_RE = re.compile(r"^(?P<dt>\d{14})_(?P<n>\d+)\.jpg$")

# Xbox Game Bar video (Win11): "<game> YYYY-MM-DD HH-MM-SS.mp4".
_XBOX_VIDEO_RE = re.compile(
    r"^(?P<game>.+) (?P<Y>\d{4})-(?P<Mo>\d{2})-(?P<D>\d{2})"
    r" (?P<H>\d{2})-(?P<Mi>\d{2})-(?P<S>\d{2})\.mp4$"
)


def parse_filename(name: str) -> ParsedFilename | None:
    """Match `name` against the known tool grammars, most-confirmed first.

    Returns None if nothing matches (caller falls back to container / mtime).
    """
    m = _NVIDIA_RE.match(name)
    if m:
        naive = datetime(
            int(m["Y"]), int(m["Mo"]), int(m["D"]),
            int(m["H"]), int(m["Mi"]), int(m["S"]),
        )
        return ParsedFilename(
            source_tool=SourceTool.NVIDIA,
            naive_local=naive,
            game_token=m["game"].strip(),
            is_screenshot=m["shot"] is not None,
        )

    m = _STEAM_RE.match(name)
    if m:
        naive = datetime.strptime(m["dt"], "%Y%m%d%H%M%S")
        return ParsedFilename(
            source_tool=SourceTool.STEAM,
            naive_local=naive,
            game_token=None,
            is_screenshot=True,
        )

    m = _XBOX_VIDEO_RE.match(name)
    if m:
        naive = datetime(
            int(m["Y"]), int(m["Mo"]), int(m["D"]),
            int(m["H"]), int(m["Mi"]), int(m["S"]),
        )
        return ParsedFilename(
            source_tool=SourceTool.XBOX,
            naive_local=naive,
            game_token=m["game"].strip(),
            is_screenshot=False,
        )

    return None


def local_to_utc(naive_local: datetime, tz: str) -> datetime:
    """Interpret a naive wall-clock time in `tz` and return the UTC instant.

    fold=0 (Python's default) picks the pre-transition occurrence in a DST fold,
    which is exactly the spike's rule. A spring-forward gap raises
    NonexistentLocalTime (the round-trip through UTC doesn't come back unchanged).
    """
    zone = ZoneInfo(tz)
    aware = naive_local.replace(tzinfo=zone)  # fold=0 default -> first occurrence
    # A gap time is "imaginary": normalizing it through UTC and back changes it.
    if aware.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != naive_local:
        raise NonexistentLocalTime(f"{naive_local} does not exist in {tz} (DST gap)")
    return aware.astimezone(UTC)


def filename_capture_time(name: str, tz: str) -> datetime | None:
    """Convenience: parse `name` and convert to UTC via `tz`. None if unparseable."""
    parsed = parse_filename(name)
    if parsed is None:
        return None
    return local_to_utc(parsed.naive_local, tz)
