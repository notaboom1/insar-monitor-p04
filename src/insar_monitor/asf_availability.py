"""Bounded, metadata-only ASF availability hints for the desktop search form."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from threading import Lock
import time
import httpx

from .aoi import buffered_aoi, provider_search_polygon
from .config import load_settings
from .http_source import AsfHttpSource, CatalogueProtocolError
from .models import SearchRequest

FIRST_DAY = date(2014, 1, 1)
_cache: dict[tuple, tuple[float, dict]] = {}
_lock = Lock()


def _base(query: SearchRequest, *, bursts: bool) -> dict:
    area = buffered_aoi(query.aoi, query.reference_buffer_m)
    params = {"dataset": "SLC-BURST" if bursts else "SENTINEL-1",
              "processingLevel": "BURST" if bursts else "SLC", "beamMode": "IW",
              "platform": ",".join(query.platforms),
              "intersectsWith": provider_search_polygon(area).wkt}
    if len(query.directions) == 1:
        params["flightDirection"] = query.directions[0]
    if query.group_id:
        params["groupID"] = query.group_id
    return params


def _settings():
    return load_settings().model_copy(update={"retries": 1, "connect_timeout_s": 8,
                                              "read_timeout_s": 15})


def _date_time(day: date) -> str:
    return datetime.combine(day, datetime.min.time(), timezone.utc).isoformat()


def _exists(source, params, lo, hi, deadline):
    # Inclusive calendar days, using the provider's timestamp interval.
    rows = source.lookup({**params, "start": _date_time(lo),
                          "end": _date_time(hi + timedelta(days=1)), "maxResults": 1},
                         deadline=deadline)
    return bool(rows)


def _edge(params, first, last, earliest, deadline):
    with httpx.Client(follow_redirects=False) as client:
        source = AsfHttpSource(_settings(), client=client)
        lo, hi = first, last
        while lo < hi:
            span = (hi - lo).days
            if earliest:
                mid = lo + timedelta(days=span // 2)
                if _exists(source, params, lo, mid, deadline):
                    hi = mid
                else:
                    lo = mid + timedelta(days=1)
            else:
                mid = lo + timedelta(days=(span + 1) // 2)
                if _exists(source, params, mid, hi, deadline):
                    lo = mid
                else:
                    hi = mid - timedelta(days=1)
    return lo.isoformat()


def burst_date_bounds(query: SearchRequest) -> dict:
    """Find actual IW burst acquisition days for the AOI and platform/direction.

    Polarization, subswath and the user date range are deliberately excluded.
    Bounds are a guide for the date picker, not a processing readiness test.
    """
    params = _base(query, bursts=True)
    last = datetime.now(timezone.utc).date()
    deadline = time.monotonic() + 85
    source = AsfHttpSource(_settings())
    if not _exists(source, params, FIRST_DAY, last, deadline):
        return {"first_date": None, "last_date": None, "scope": "IW_BURSTS"}
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(_edge, params, FIRST_DAY, last, True, deadline)
        end = pool.submit(_edge, params, FIRST_DAY, last, False, deadline)
        return {"first_date": first.result(), "last_date": end.result(), "scope": "IW_BURSTS"}


def available_orbits(query: SearchRequest, product_type: str) -> dict:
    """Discover orbit candidates from parent SLCs and verify burst intersections.

    A capped catalogue is explicitly marked incomplete. Search remains available
    across all orbits even if the hints cannot be fully determined.
    """
    if product_type not in ("BURST", "SLC"):
        raise ValueError("Unknown ASF product type")
    settings = _settings().model_copy(update={"max_requests": 48, "search_deadline_s": 85,
                                              "read_timeout_s": 45})
    deadline = time.monotonic() + 85
    params = {**_base(query, bursts=False), "start": query.start.isoformat(),
              "end": query.end.isoformat()}
    with httpx.Client(follow_redirects=False) as client:
        source = AsfHttpSource(settings, client=client)
        try:
            rows = source.lookup({**params, "maxResults": 5001}, deadline=deadline)
            complete = len(rows) < 5001
            rows = rows[:5000]
        except CatalogueProtocolError as exc:
            if "exceeds byte limit" not in str(exc):
                raise
            result = source.fetch(params, max_products=5000)
            rows, complete = result.features, result.complete
    candidates: dict[int, set[str]] = {}
    frames: dict[tuple[int, str], set[int]] = {}
    for feature in rows:
        p = feature["properties"]
        if product_type == "SLC" and query.slc_polarization not in (None, "ANY"):
            channels = str(p.get("polarization", "")).upper().replace("/", "+").split("+")
            if set(channels) != set(query.slc_polarization.split("+")):
                continue
        try:
            orbit = int(p["pathNumber"])
        except (KeyError, TypeError, ValueError):
            continue
        if 1 <= orbit <= 175:
            direction = str(p.get("flightDirection", ""))
            candidates.setdefault(orbit, set()).add(direction)
            if product_type == "SLC":
                from .catalogue import _frame_number
                frame = _frame_number(p.get("frameNumber"))
                if frame is not None:
                    frames.setdefault((orbit, direction), set()).add(frame)
    if product_type == "BURST":
        all_swaths = set(query.subswaths) == {"IW1", "IW2", "IW3"}
        burst_params = {**_base(query, bursts=True), "polarization": query.polarization,
                        "start": query.start.isoformat(), "end": query.end.isoformat(),
                        "maxResults": 1 if all_swaths else 501}
        with httpx.Client(follow_redirects=False) as client, ThreadPoolExecutor(max_workers=4) as pool:
            def verify(orbit):
                rows = AsfHttpSource(settings, client=client).lookup(
                    {**burst_params, "relativeOrbit": orbit}, deadline=deadline)
                if all_swaths:
                    return bool(rows), True
                matches = any((row["properties"].get("burst") or {}).get("subswath") in query.subswaths
                              for row in rows)
                return matches, matches or len(rows) < 501
            verified = dict(zip(candidates, pool.map(verify, candidates)))
        complete = complete and all(certain for _, certain in verified.values())
        candidates = {orbit: directions for orbit, directions in candidates.items() if verified[orbit][0]}
    return {"orbits": [{"relative_orbit": orbit, "directions": sorted(directions)}
                       for orbit, directions in sorted(candidates.items())],
            **({"frames": [{"relative_orbit": orbit, "direction": direction, "frame_numbers": sorted(numbers)}
                       for (orbit, direction), numbers in sorted(frames.items())]} if product_type == "SLC" else {}),
            "catalogue_complete": complete}


def cached_availability(query: SearchRequest, phase: str, product_type: str) -> dict:
    # The cache key excludes dates for bounds and excludes the selected orbit.
    key = (phase, product_type if phase == "orbits" else "BURST",
           repr(_base(query, bursts=True)),
           (query.start, query.end, query.polarization, query.slc_polarization, tuple(query.subswaths))
           if phase == "orbits" else None)
    with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < 900:
            return hit[1]
    result = burst_date_bounds(query) if phase == "bounds" else available_orbits(query, product_type)
    with _lock:
        if len(_cache) >= 64:
            _cache.pop(next(iter(_cache)))
        _cache[key] = (time.monotonic(), result)
    return result
