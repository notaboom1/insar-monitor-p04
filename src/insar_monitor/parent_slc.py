"""Resolve selected ASF bursts to their catalogued original IW SLC archives.

Only metadata is requested. Archive links are opened explicitly by the user.
"""
from __future__ import annotations

import re
import time

from .config import load_settings
from .http_source import AsfHttpSource, CatalogueProtocolError

MAX_BURSTS = 20
MAX_PARENTS = 10
BURST_ID = re.compile(r"[A-Z0-9_]{10,100}-BURST")
PARENT = r"S1[ABCD]_IW_SLC__1S[SD][VH]_\d{8}T\d{6}_\d{8}T\d{6}_(\d{6})_[0-9A-F]{6}_[0-9A-F]{4}"
BURST_URL = re.compile(
    r"https://sentinel1-burst\.asf\.alaska\.edu/(" + PARENT +
    r")/(IW[123])/(VV|VH|HH|HV)/(\d+)\.tiff"
)
GROUP_ID = re.compile(r"S1[ABCD]_IW[SD][VH]_\d{4}_\d{4}_\d{6}_\d{3}")


def catalogued_slc_archive(scene) -> dict | None:
    """Expose only an exact, catalogued original IW SLC archive URL."""
    match = re.fullmatch(PARENT, str(scene.granule_id))
    if scene.product_type != "SLC" or not match:
        return None
    parent = match[0]
    if scene.platform != "Sentinel-1" + parent[2] or scene.absolute_orbit != int(match[1]):
        return None
    url = f"https://datapool.asf.alaska.edu/SLC/S{parent[2]}/{parent}.zip"
    if scene.url != url:
        return None
    return {"parent_slc_id": parent, "url": url, "bytes": scene.size_bytes,
            "polarizations": scene.available_polarizations, "footprint": scene.footprint,
            "platform": scene.platform, "direction": scene.direction,
            "relative_orbit": scene.relative_orbit, "acquired_at": scene.acquired_at.isoformat(),
            "frame_number": getattr(scene, "frame_number", None),
            "absolute_orbit": scene.absolute_orbit,
            "processing_date": getattr(scene, "processing_date", None).isoformat()
            if getattr(scene, "processing_date", None) else None}


def prepare_parent_slcs(burst_ids: list[str], *, source=None, settings=None) -> list[dict]:
    """Return verified catalogue links, deduplicated by original SLC identity."""
    if (not isinstance(burst_ids, list) or not 1 <= len(burst_ids) <= MAX_BURSTS
            or any(not isinstance(x, str) or not BURST_ID.fullmatch(x) for x in burst_ids)
            or len(set(burst_ids)) != len(burst_ids)):
        raise ValueError(f"Оберіть від 1 до {MAX_BURSTS} унікальних ASF burst.")
    settings = settings or load_settings()
    source = source or AsfHttpSource(settings)
    deadline = time.monotonic() + min(settings.search_deadline_s, 90)
    features = source.lookup({"granule_list": ",".join(burst_ids)}, deadline=deadline)
    bursts = {}
    for feature in features:
        p = feature["properties"]
        ident = p.get("sceneName")
        if ident not in burst_ids or ident in bursts or p.get("processingLevel") != "BURST":
            raise CatalogueProtocolError("ASF повернув неочікуваний burst.")
        match = BURST_URL.fullmatch(str(p.get("url", "")))
        group = p.get("groupID")
        if not match or not isinstance(group, str) or not GROUP_ID.fullmatch(group):
            raise CatalogueProtocolError("ASF не підтвердив батьківський SLC для burst.")
        parent, orbit = match[1], int(match[2])
        if str(p.get("orbit")) != str(orbit) or group[:3] != parent[:3]:
            raise CatalogueProtocolError("Орбіта або платформа burst не збігається з SLC.")
        bursts[ident] = (parent, group, orbit)
    if set(bursts) != set(burst_ids):
        raise CatalogueProtocolError("Не всі вибрані burst знайдено в ASF. Повторіть пошук.")
    parents = {v[0] for v in bursts.values()}
    if len(parents) > MAX_PARENTS:
        raise ValueError(f"За один раз можна підготувати до {MAX_PARENTS} повних SLC.")
    result = []
    for group in sorted({v[1] for v in bursts.values()}):
        rows = source.lookup({"groupID": group, "processingLevel": "SLC", "maxResults": 25},
                             deadline=deadline)
        if len(rows) >= 25:
            raise CatalogueProtocolError("Відповідь ASF для групи SLC може бути неповною.")
        for parent in sorted({v[0] for v in bursts.values() if v[1] == group}):
            matches = [f["properties"] for f in rows if f["properties"].get("sceneName") == parent
                       and f["properties"].get("processingLevel") == "SLC"
                       and f["properties"].get("groupID") == group]
            if len(matches) != 1:
                raise CatalogueProtocolError("Оригінальний SLC не знайдено однозначно в ASF.")
            p = matches[0]
            expected = f"https://datapool.asf.alaska.edu/SLC/S{parent[2]}/{parent}.zip"
            if p.get("url") != expected:
                raise CatalogueProtocolError("Адреса архіву ASF не відповідає SLC.")
            raw_size = str(p.get("bytes") or "")
            size = int(raw_size) if raw_size.isdecimal() and len(raw_size) <= 15 else None
            result.append({"parent_slc_id": parent, "url": expected, "bytes": size,
                           "polarization": str(p.get("polarization") or "")[:40],
                           "burst_ids": [i for i in burst_ids if bursts[i][0] == parent]})
    return sorted(result, key=lambda item: item["parent_slc_id"])
