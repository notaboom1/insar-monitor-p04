"""Read-only, bounded access to EOX Sentinel-2 Cloudless WMTS tiles."""
from __future__ import annotations

from functools import lru_cache

import httpx

from .desktop_services import UpstreamServiceError

_LAYERS = {2025: "s2cloudless-2025_3857"}
_ROOT = "https://tiles.maps.eox.at/wmts/1.0.0"
_MAX_BYTES = 2 * 1024**2


@lru_cache(maxsize=1)
def _client():
    return httpx.Client(timeout=httpx.Timeout(15.0, connect=5.0), follow_redirects=False,
                        limits=httpx.Limits(max_connections=24, max_keepalive_connections=12))


@lru_cache(maxsize=512, typed=True)
def imagery_tile(year: int, level: int, row: int, column: int) -> bytes:
    if (any(type(v) is not int for v in (year, level, row, column)) or year not in _LAYERS
            or not 0 <= level <= 14 or not 0 <= row < 2**level or not 0 <= column < 2**level):
        raise UpstreamServiceError("TILE_COORDINATE_INVALID", "Unsupported imagery tile", 400)
    url = f"{_ROOT}/{_LAYERS[year]}/default/g/{level}/{row}/{column}.jpg"
    try:
        with _client().stream("GET", url, headers={"Accept": "image/jpeg"}) as response:
            if response.status_code != 200 or "image/jpeg" not in response.headers.get("content-type", "").lower():
                raise UpstreamServiceError("EOX_TILE_FAILED", "EOX imagery tile is unavailable", 502)
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > _MAX_BYTES:
                    raise UpstreamServiceError("EOX_TILE_TOO_LARGE", "EOX imagery tile exceeded its size limit", 502)
            if not data.startswith(b"\xff\xd8\xff"):
                raise UpstreamServiceError("EOX_TILE_INVALID", "EOX returned an invalid JPEG", 502)
            return bytes(data)
    except httpx.HTTPError:
        raise UpstreamServiceError("EOX_UNAVAILABLE", "EOX imagery service is unavailable", 503) from None
