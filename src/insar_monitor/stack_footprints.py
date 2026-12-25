"""Approximate geographic footprints from local SAFE annotation tie points.

These polygons describe annotation-grid support. They do not establish valid
complex pixels, phase continuity or an exact processing crop.
"""
from bisect import bisect_left
from datetime import datetime, timezone
from pathlib import Path
import math

from shapely.geometry import Polygon

from .path_safety import is_junction
from .safe_validation import _xml, _text, _integer, _finite


def owned_safe_path(value, root):
    root = Path(root).resolve()
    path = Path(value)
    if not path.is_absolute():
        raise ValueError("SAFE path must be absolute")
    try:
        relative = path.relative_to(root)
    except ValueError:
        raise ValueError("SAFE is outside the completed stack") from None
    cursor = root
    for part in relative.parts:
        cursor = cursor / part
        if part in (".", "..") or cursor.is_symlink() or is_junction(cursor):
            raise ValueError("Linked SAFE paths are not supported")
    if not path.is_dir() or path.suffix.upper() != ".SAFE" or not path.resolve().is_relative_to(root):
        raise ValueError("Completed SAFE directory is unavailable")
    return path


def annotation_footprints(root):
    """Return one approximate WGS84 polygon per annotation burst."""
    timing = root.find("swathTiming/burstList")
    bursts = [] if timing is None else timing.findall("burst")
    lines = _integer(root, "swathTiming/linesPerBurst")
    grid = root.find("geolocationGrid/geolocationGridPointList")
    points = [] if grid is None else grid.findall("geolocationGridPoint")
    if (not 1 <= len(bursts) <= 2000 or lines <= 0 or not 4 <= len(points) <= 4096
            or grid.get("count") != str(len(points))):
        raise ValueError("Incomplete or oversized SAFE geolocation grid")
    rows = {}
    for p in points:
        line, pixel = _integer(p, "line"), _integer(p, "pixel")
        lon, lat = _finite(p, "longitude"), _finite(p, "latitude")
        if line < 0 or pixel < 0 or not -180 <= lon <= 180 or not -85 <= lat <= 85:
            raise ValueError("Invalid SAFE geolocation coordinates")
        row = rows.setdefault(line, {})
        if pixel in row:
            raise ValueError("Duplicate SAFE geolocation point")
        row[pixel] = (lon, lat)
    ys = sorted(rows)
    xs = sorted(rows[ys[0]])
    if len(ys) < 2 or len(xs) < 2 or any(sorted(rows[y]) != xs for y in ys):
        raise ValueError("A rectangular SAFE geolocation grid is required")
    lons = [p[0] for row in rows.values() for p in row.values()]
    if max(lons) - min(lons) > 180:
        raise ValueError("Antimeridian footprints are not supported")

    def at(y, x):
        i = bisect_left(ys, y)
        if i < len(ys) and ys[i] == y:
            return rows[y][x]
        if i == 0 or i == len(ys):
            raise ValueError("Geolocation grid does not cover every burst")
        a, b = ys[i-1], ys[i]
        t = (y-a)/(b-a)
        return tuple(u+(v-u)*t for u,v in zip(rows[a][x], rows[b][x]))

    result = []
    for index in range(len(bursts)):
        top, bottom = index*lines, (index+1)*lines-1
        middle = [y for y in ys if top < y < bottom]
        # Tie points may stop one or more lines before the raster edge.
        # Use only the observed extent, without extrapolating.
        top, bottom = max(top, ys[0]), min(bottom, ys[-1])
        if top >= bottom:
            raise ValueError("Geolocation grid does not cover a burst")
        levels = [top, *[y for y in middle if top < y < bottom], bottom]
        ring = ([at(top,x) for x in xs] + [at(y,xs[-1]) for y in levels[1:]]
                + [at(bottom,x) for x in reversed(xs[:-1])]
                + [at(y,xs[0]) for y in reversed(levels[1:-1])])
        polygon = Polygon(ring)
        if not polygon.is_valid or polygon.area <= 0 or not math.isfinite(polygon.area):
            raise ValueError("Invalid SAFE burst footprint")
        result.append({"index": index, "ring": [list(p) for p in polygon.exterior.coords]})
    return result


def safe_annotation(safe_path, swath, polarization):
    if swath not in ("IW1", "IW2", "IW3") or polarization not in ("VV", "VH", "HH", "HV"):
        raise ValueError("Invalid SAFE swath or polarization")
    if safe_path.is_file() and safe_path.suffix.lower() == ".zip":
        from isce2_s1.archive_safe_reader import SafeArchive
        from isce2_s1.safe import _xml as parse
        matches = []
        for member in SafeArchive(safe_path).annotations:
            if member.entry.size > 16 * 1024**2:
                raise ValueError("Oversized annotation")
            root = parse(member)
            if (root.find("adsHeader") is not None and _text(root, "adsHeader/swath").upper() == swath
                    and _text(root, "adsHeader/polarisation").upper() == polarization):
                matches.append(root)
                if len(matches) > 1:
                    raise ValueError("Duplicate SAFE channel")
        if not matches:
            raise ValueError("Missing SAFE channel")
        return matches[0]
    directory = safe_path / "annotation"
    if directory.is_symlink() or is_junction(directory) or not directory.is_dir():
        raise ValueError("SAFE annotation directory is unavailable")
    candidates = []
    for path in sorted(directory.glob("*.xml")):
        if is_junction(path):
            raise ValueError("Linked annotation is not supported")
        root = _xml(path, 16 * 1024**2)
        if (root.find("adsHeader") is not None
                and _text(root, "adsHeader/swath").upper() == swath
                and _text(root, "adsHeader/polarisation").upper() == polarization):
            candidates.append(root)
    if len(candidates) != 1:
        raise ValueError("Expected one annotation for the selected swath and polarization")
    return candidates[0]


def safe_burst_footprints(safe_path, swath, polarization):
    return annotation_footprints(safe_annotation(safe_path, swath, polarization))


def local_safe_inventory(values, swath, polarization, reference=None):
    """Read only annotation metadata from explicitly selected SAFE directories or ZIPs."""
    if not isinstance(values, list) or not 2 <= len(values) <= 512:
        raise ValueError("Select between 2 and 512 SAFE directories or ZIPs")
    if reference is not None and (not isinstance(reference, str) or len(reference) != 8 or not reference.isdigit()):
        raise ValueError("Invalid reference date")
    by_date = {}
    for value in values:
        if not isinstance(value, str) or len(value) > 4096:
            raise ValueError("Expected a local SAFE directory")
        # Windows extraction can return an extended-length local drive path.
        if value.startswith("\\\\?\\") and len(value) > 7 and value[4].isalpha() and value[5:7] == ":\\":
            pass
        elif value.startswith(("\\\\", "//")):
            raise ValueError("Expected a local SAFE directory")
        path = Path(value)
        if (not path.is_absolute() or path.is_symlink() or is_junction(path)
                or not ((path.suffix.upper() == ".SAFE" and path.is_dir())
                        or (path.suffix.upper() == ".ZIP" and path.is_file()))):
            raise ValueError("Expected a local SAFE directory or ZIP")
        root = safe_annotation(path, swath, polarization)
        if _text(root, "adsHeader/productType").upper() != "SLC" or _text(root, "adsHeader/mode").upper() != "IW":
            raise ValueError("Only Sentinel-1 IW SLC SAFE is supported")
        if _text(root, "adsHeader/missionId").upper() not in ("S1A", "S1B", "S1C", "S1D"):
            raise ValueError("Unsupported Sentinel-1 mission")
        try:
            instant = datetime.fromisoformat(_text(root, "adsHeader/startTime").removeprefix("UTC=").replace("Z", "+00:00"))
            if instant.tzinfo is None:
                instant = instant.replace(tzinfo=timezone.utc)
            if instant.utcoffset() != timezone.utc.utcoffset(instant):
                raise ValueError("Expected UTC")
            day = instant.astimezone(timezone.utc).strftime("%Y%m%d")
        except ValueError as exc:
            raise ValueError("Invalid SAFE acquisition timestamp") from exc
        if day in by_date:
            raise ValueError("SAFE acquisition dates must be unique")
        by_date[day] = root if reference == day else None
    result = {"dates": sorted(by_date), "swath": swath, "polarization": polarization,
              "scope": "ANNOTATION_GRID_APPROXIMATE_WHOLE_BURST_SELECTION"}
    if reference is not None:
        if reference not in by_date:
            raise ValueError("Reference date is not in the selected SAFE directories")
        result["bursts"] = annotation_footprints(by_date[reference])
    return result
