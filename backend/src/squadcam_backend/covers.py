"""Game cover art, fetch-once-cache (C6b).

SteamGridDB grids by Steam app id when the game has one, else a search by game
name -> first 600x900 result, cached to
`settings.media_root/covers/{game_id}.png` on the first request for that game;
every later request is a cache hit (a plain file read, no outbound call).
stdlib `urllib` only — one GET-then-download doesn't earn a whole HTTP client
dependency.

Never blocks or 500s the feed path: an unset key, no SteamGridDB match, or any
network/parse error all fall through to `None` (callers 404), logged at WARN.
Nothing is cached on failure — a transient SteamGridDB outage or a rate-limit
should self-heal on the next request rather than freeze into a permanent miss.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .config import Settings

log = logging.getLogger("squadcam.covers")

_SEARCH_URL = "https://www.steamgriddb.com/api/v2/search/autocomplete/{query}"
_GRID_URL = "https://www.steamgriddb.com/api/v2/grids/game/{game_id}?dimensions=600x900"
# Grids by platform id — the `/grids/{platform}/{id}` route the official
# node-steamgriddb client's getGridsBySteamAppId calls. One request, and no
# dependence on the name search finding the right title.
_STEAM_GRID_URL = "https://www.steamgriddb.com/api/v2/grids/steam/{appid}?dimensions=600x900"
_TIMEOUT_S = 10
# Cloudflare fronts steamgriddb.com and rejects Python urllib's default
# User-Agent with error 1010 (live-verified 2026-08-22), so every request
# must carry a real UA.
_USER_AGENT = "squadcam/1.0"


def _get_json(url: str, api_key: str) -> dict:
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {api_key}", "User-Agent": _USER_AGENT}
    )
    with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as resp:
        return json.load(resp)


def _first_grid_bytes(grids: dict) -> bytes | None:
    grid_hits = grids.get("data") or []
    if not grid_hits:
        return None
    image_url = grid_hits[0]["url"]
    image_req = urllib.request.Request(image_url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(image_req, timeout=_TIMEOUT_S) as resp:
        return resp.read()


def _fetch_cover_bytes(game_name: str, api_key: str, steam_appid: int | None = None) -> bytes | None:
    """First grid's raw image bytes, or None when nothing matches.

    With a Steam app id, grids for that app first; a name search only when there
    is no app id or it has no grid, because the id is exact and the name may be a
    filename token SteamGridDB doesn't know ("Chainedvehicles")."""
    if steam_appid is not None:
        found = _first_grid_bytes(_get_json(_STEAM_GRID_URL.format(appid=int(steam_appid)), api_key))
        if found:
            return found
    # safe="" — a game name containing "/" must not reshape the URL path.
    quoted = urllib.parse.quote(game_name, safe="")
    search = _get_json(_SEARCH_URL.format(query=quoted), api_key)
    matches = search.get("data") or []
    if not matches:
        return None
    sgdb_game_id = matches[0]["id"]
    return _first_grid_bytes(_get_json(_GRID_URL.format(game_id=sgdb_game_id), api_key))


def cover_cache_path(game_id: int, settings: Settings) -> Path:
    return settings.media_root / "covers" / f"{game_id}.png"


def has_cached_cover(game_id: int, settings: Settings) -> bool:
    return cover_cache_path(game_id, settings).is_file()


def get_or_fetch_cover(
    game_id: int, game_name: str, settings: Settings, steam_appid: int | None = None
) -> Path | None:
    """Cached cover path for `game_id`, fetching + caching from SteamGridDB on a
    miss. Returns None (never raises) when the key is unset, the search comes up
    empty, or the fetch fails for any reason.

    Broad `except Exception` around the network call is deliberate: this path
    must never turn an unreachable/rate-limited/malformed-response SteamGridDB
    into a 500 on the clip feed — every failure mode degrades to "no cover".
    """
    cache_path = cover_cache_path(game_id, settings)
    if cache_path.is_file():
        return cache_path
    if not settings.steamgriddb_key:
        log.warning("cover fetch for game %s (%r) skipped — SQUADCAM_STEAMGRIDDB_KEY unset", game_id, game_name)
        return None
    try:
        image_bytes = _fetch_cover_bytes(game_name, settings.steamgriddb_key, steam_appid)
    except Exception:
        log.warning("cover fetch for game %s (%r) failed", game_id, game_name, exc_info=True)
        return None
    if not image_bytes:
        log.warning("cover fetch for game %s (%r): no SteamGridDB match", game_id, game_name)
        return None
    # Write to a sibling temp file then rename into place — atomic, so a
    # concurrent reader of cache_path never sees a partially-written file and a
    # disk/permission error mid-write never leaves a corrupt cache entry behind
    # (and, per the "never 500" contract, degrades to a 404 like every other
    # failure mode here).
    tmp_path: Path | None = None
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=cache_path.parent, prefix=f".{game_id}-", suffix=".tmp")
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "wb") as f:
            f.write(image_bytes)
        os.replace(tmp_path, cache_path)
    except OSError:
        log.warning("cover fetch for game %s (%r): cache write failed", game_id, game_name, exc_info=True)
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        return None
    return cache_path
