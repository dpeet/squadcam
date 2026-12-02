"""Cover art fetch-once-cache tests (C6b). All `urllib.request.urlopen` calls are
mocked — never hits the live SteamGridDB API.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from squadcam_backend.config import Settings
from squadcam_backend.covers import (
    cover_cache_path,
    get_or_fetch_cover,
    has_cached_cover,
)


def _settings(tmp_path, **overrides) -> Settings:
    overrides.setdefault("steamgriddb_key", "test-key")
    return Settings(media_root=tmp_path / "media", **overrides)


def _http_response(payload) -> MagicMock:
    """A context-manager mock standing in for urlopen's response object."""
    resp = MagicMock()
    resp.__enter__.return_value = resp
    if isinstance(payload, (bytes, bytearray)):
        resp.read.return_value = bytes(payload)
    else:
        resp.read.return_value = json.dumps(payload).encode()
    return resp


def test_cache_hit_skips_fetch_entirely(tmp_path):
    settings = _settings(tmp_path)
    cache_path = cover_cache_path(1, settings)
    cache_path.parent.mkdir(parents=True)
    cache_path.write_bytes(b"already-cached-png-bytes")

    with patch("squadcam_backend.covers.urllib.request.urlopen") as urlopen:
        result = get_or_fetch_cover(1, "Battlefield 6", settings)

    assert result == cache_path
    urlopen.assert_not_called()


def test_unset_key_404s_without_any_network_call(tmp_path):
    settings = _settings(tmp_path, steamgriddb_key=None)

    with patch("squadcam_backend.covers.urllib.request.urlopen") as urlopen:
        result = get_or_fetch_cover(1, "Battlefield 6", settings)

    assert result is None
    urlopen.assert_not_called()
    assert not cover_cache_path(1, settings).is_file()


def test_successful_fetch_caches_the_image_and_returns_its_path(tmp_path):
    settings = _settings(tmp_path)
    search_resp = _http_response({"data": [{"id": 12345}]})
    grid_resp = _http_response({"data": [{"url": "https://example.test/grid.png"}]})
    image_resp = _http_response(b"\x89PNG-fake-bytes")

    with patch(
        "squadcam_backend.covers.urllib.request.urlopen",
        side_effect=[search_resp, grid_resp, image_resp],
    ) as urlopen:
        result = get_or_fetch_cover(7, "Battlefield 6", settings)

    assert urlopen.call_count == 3
    assert result == cover_cache_path(7, settings)
    assert result.read_bytes() == b"\x89PNG-fake-bytes"
    assert has_cached_cover(7, settings) is True


def test_no_search_result_404s_and_does_not_cache(tmp_path):
    settings = _settings(tmp_path)
    empty_search = _http_response({"data": []})

    with patch(
        "squadcam_backend.covers.urllib.request.urlopen", return_value=empty_search
    ) as urlopen:
        result = get_or_fetch_cover(2, "Some Unknown Game", settings)

    assert result is None
    assert urlopen.call_count == 1  # search only — no grid lookup for a miss
    assert not cover_cache_path(2, settings).is_file()


def test_no_grid_result_404s_and_does_not_cache(tmp_path):
    settings = _settings(tmp_path)
    search_resp = _http_response({"data": [{"id": 999}]})
    empty_grids = _http_response({"data": []})

    with patch(
        "squadcam_backend.covers.urllib.request.urlopen",
        side_effect=[search_resp, empty_grids],
    ):
        result = get_or_fetch_cover(3, "Some Game", settings)

    assert result is None
    assert not cover_cache_path(3, settings).is_file()


def test_fetch_error_404s_and_does_not_cache(tmp_path):
    settings = _settings(tmp_path)

    with patch(
        "squadcam_backend.covers.urllib.request.urlopen", side_effect=TimeoutError("boom")
    ):
        result = get_or_fetch_cover(4, "Battlefield 6", settings)

    assert result is None
    assert not cover_cache_path(4, settings).is_file()


def test_malformed_json_response_404s_and_does_not_cache(tmp_path):
    settings = _settings(tmp_path)
    bad_resp = MagicMock()
    bad_resp.__enter__.return_value = bad_resp
    bad_resp.read.return_value = b"not json"

    with patch("squadcam_backend.covers.urllib.request.urlopen", return_value=bad_resp):
        result = get_or_fetch_cover(5, "Battlefield 6", settings)

    assert result is None
    assert not cover_cache_path(5, settings).is_file()


def _requested_urls(urlopen) -> list[str]:
    return [c.args[0].full_url for c in urlopen.call_args_list]


def test_a_steam_appid_fetches_grids_by_app_id_without_a_name_search(tmp_path):
    """Game 5's name token ("Chainedvehicles") finds nothing by name; the app id
    is exact, so it's tried first."""
    settings = _settings(tmp_path)
    grid_resp = _http_response({"data": [{"url": "https://example.test/grid.png"}]})
    image_resp = _http_response(b"\x89PNG-wheels")

    with patch(
        "squadcam_backend.covers.urllib.request.urlopen",
        side_effect=[grid_resp, image_resp],
    ) as urlopen:
        result = get_or_fetch_cover(5, "Chained Wheels", settings, steam_appid=4243690)

    assert _requested_urls(urlopen) == [
        "https://www.steamgriddb.com/api/v2/grids/steam/4243690?dimensions=600x900",
        "https://example.test/grid.png",
    ]
    assert result is not None and result.read_bytes() == b"\x89PNG-wheels"


def test_a_steam_appid_with_no_grid_falls_back_to_the_name_search(tmp_path):
    settings = _settings(tmp_path)
    empty_grids = _http_response({"data": []})
    search_resp = _http_response({"data": [{"id": 12345}]})
    grid_resp = _http_response({"data": [{"url": "https://example.test/grid.png"}]})
    image_resp = _http_response(b"\x89PNG-by-name")

    with patch(
        "squadcam_backend.covers.urllib.request.urlopen",
        side_effect=[empty_grids, search_resp, grid_resp, image_resp],
    ) as urlopen:
        result = get_or_fetch_cover(5, "Chained Wheels", settings, steam_appid=4243690)

    assert "/search/autocomplete/Chained%20Wheels" in _requested_urls(urlopen)[1]
    assert result is not None and result.read_bytes() == b"\x89PNG-by-name"
