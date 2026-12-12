"""Explicit, rate-limited OpenStreetMap Nominatim place lookup."""
from __future__ import annotations

from collections import OrderedDict
import json
import math
import threading
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


_LOCK = threading.Lock()
_CACHE: OrderedDict[str, list[dict]] = OrderedDict()
_LAST_REQUEST = 0.0
_MAX_CACHE = 128
_MAX_RESPONSE_BYTES = 1024 * 1024


class GeocodingUnavailable(RuntimeError):
    pass


def search_places(query: str) -> list[dict]:
    """Search Nominatim only after an explicit user action; cache by query in memory."""
    if not isinstance(query, str):
        raise ValueError("Place name must be text")
    query = " ".join(query.split())
    if not query or len(query) > 120:
        raise ValueError("Enter a place name from 1 to 120 characters")
    key = query.casefold()
    global _LAST_REQUEST
    with _LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return [dict(item) for item in _CACHE[key]]
        delay = 1.0 - (time.monotonic() - _LAST_REQUEST)
        if delay > 0:
            time.sleep(delay)
        params = urlencode({"format": "jsonv2", "limit": "5", "q": query})
        request = Request(
            "https://nominatim.openstreetmap.org/search?" + params,
            headers={"User-Agent": "SARVEX-InSAR-Monitor/0.3.0", "Accept": "application/json"},
        )
        _LAST_REQUEST = time.monotonic()
        try:
            with urlopen(request, timeout=8) as response:
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
        except (OSError, URLError, TimeoutError) as exc:
            raise GeocodingUnavailable("Place search is unavailable; you can still draw an AOI on the map") from exc
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise GeocodingUnavailable("Place search response exceeded its size limit")
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise GeocodingUnavailable("Place search returned invalid data") from exc
    if not isinstance(payload, list):
        raise GeocodingUnavailable("Place search returned an unexpected response")
    results = []
    for item in payload[:5]:
        if not isinstance(item, dict):
            continue
        try:
            lat, lon = float(item["lat"]), float(item["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if not math.isfinite(lat) or not math.isfinite(lon) or not -90 <= lat <= 90 or not -180 <= lon <= 180:
            continue
        results.append({"display_name": str(item.get("display_name", ""))[:300], "lat": lat, "lon": lon})
    with _LOCK:
        _CACHE[key] = results
        _CACHE.move_to_end(key)
        while len(_CACHE) > _MAX_CACHE:
            _CACHE.popitem(last=False)
    return [dict(item) for item in results]
