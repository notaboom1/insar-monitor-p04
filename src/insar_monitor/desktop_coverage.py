"""Small read-only previews for the selected SAFE stack. No SAR jobs in HTTP."""

from __future__ import annotations

import base64
import io
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np
from fastapi import HTTPException

from .desktop_jobs import file_identity

_gate = threading.BoundedSemaphore(2)


def _swath(entry, body):
    from isce2_s1.safe import read_safe

    if (
        not isinstance(entry, dict)
        or set(entry) - {"safe", "orbit"}
        or not isinstance(entry.get("safe"), str)
    ):
        raise ValueError("Expected one local SAFE acquisition")
    if not Path(entry["safe"]).is_absolute() or (
        entry.get("orbit")
        and (
            not isinstance(entry["orbit"], str)
            or not Path(entry["orbit"]).is_absolute()
        )
    ):
        raise ValueError("Select absolute local paths")
    if body.get("swath") not in ("IW1", "IW2", "IW3") or body.get(
        "polarization"
    ) not in ("VV", "VH", "HH", "HV"):
        raise ValueError("Select IW and polarization")
    return read_safe(
        entry["safe"],
        body["swath"],
        body["polarization"],
        entry.get("orbit") or None,
        require_orbit_coverage=False,
    )


def _grid(swath):
    from scipy.interpolate import LinearNDInterpolator
    from scipy.spatial import QhullError

    from isce2_s1.safe import _float, _text, _utc, _xml

    grid = _xml(swath.annotation).find("geolocationGrid/geolocationGridPointList")
    if grid is None:
        return None
    points = grid.findall("geolocationGridPoint")
    if len(points) < 4 or len(points) > 4096 or grid.get("count") != str(len(points)):
        raise ValueError("Invalid geolocation grid")
    xy = []
    ll = []
    for p in points:
        lon, lat = _float(p, "longitude"), _float(p, "latitude")
        if abs(lon) > 180 or abs(lat) > 90:
            raise ValueError("Invalid annotation coordinate")
        xy.append(
            [
                _utc(_text(p, "azimuthTime")) - swath.bursts[0].sensing_start,
                _float(p, "pixel"),
            ]
        )
        ll.append([lon, lat])
    if np.ptp(np.array(ll)[:, 0]) > 180:
        raise ValueError("Split the stack at the antimeridian")
    try:
        return LinearNDInterpolator(xy, ll, rescale=True)
    except QhullError as exc:
        raise ValueError("Degenerate SAFE geolocation grid") from exc


def _outline(swath, b, grid, dem):
    """Interpolate along the valid-sample boundary in zero-Doppler time and pixel."""
    rows = np.flatnonzero((b.first_valid >= 0) & (b.last_valid > b.first_valid))
    if len(rows) < 2:
        raise ValueError("Burst lacks usable lines")
    ys = rows[np.linspace(0, len(rows) - 1, min(20, len(rows)), dtype=int)]
    top, bottom = ys[0], ys[-1]
    across = lambda row: np.linspace(b.first_valid[row], b.last_valid[row], 25)
    rr = np.r_[np.full(25, top), ys[1:-1], np.full(25, bottom), ys[-2:0:-1]]
    cc = np.r_[
        across(top),
        b.last_valid[ys[1:-1]],
        across(bottom)[::-1],
        b.first_valid[ys[-2:0:-1]],
    ]
    times = b.sensing_start + rr * b.azimuth_interval
    if grid is not None:
        coords = grid(times - swath.bursts[0].sensing_start, cc)
        if np.isfinite(coords).all():
            return coords, "SAFE"
    if dem is None:
        raise ValueError(
            "Для контуру потрібна DEM. Сітка геолокації SAFE не покриває межі burst."
        )
    from isce2_s1.geometry import ecef_to_llh, rdr2geo

    xyz, valid = rdr2geo(
        swath.orbit, times, b.starting_range + cc * b.range_pixel_spacing, dem()
    )
    lat, lon, _ = ecef_to_llh(xyz)
    if not np.all(valid) or not np.all(np.isfinite([lon, lat])):
        raise ValueError("DEM та орбіта не покривають контур burst")
    return np.column_stack([lon, lat]), "DEM"


def coverage(body):
    from shapely.geometry import Polygon, mapping
    from shapely.ops import unary_union

    from isce2_s1.coregistration import validate_pair
    from isce2_s1.geometry import RegularDEM

    entries = body.get("acquisitions")
    indices = body.get("bursts")
    if not isinstance(entries, list) or not 1 <= len(entries) <= 512:
        raise ValueError("Select 1–512 local acquisitions")
    if (
        not isinstance(indices, list)
        or len(indices) > 256
        or any(type(i) is not int or i < 0 for i in indices)
        or len(set(indices)) != len(indices)
    ):
        raise ValueError("Invalid selected burst list")

    @lru_cache(maxsize=1)
    def terrain():
        # Limit the fallback DEM used for sparse previews. Normal SAFE geolocation
        # grids need no raster allocation. Never load a whole scene measurement.
        path = Path(body["dem"])
        if path.suffix.lower() == ".npz":
            import zipfile

            try:
                with zipfile.ZipFile(path) as z:
                    size = sum(entry.file_size for entry in z.infolist())
            except zipfile.BadZipFile as exc:
                raise ValueError("Invalid preview DEM archive") from exc
        elif path.suffix.lower() in {".tif", ".tiff"}:
            import tifffile

            with tifffile.TiffFile(path) as tif:
                size = sum(page.nbytes for page in tif.pages)
        else:
            raise ValueError("Expected a GeoTIFF or NPZ DEM")
        if size > 128 * 1024**2:
            raise ValueError(
                "Preview fallback DEM exceeds 128 MiB uncompressed. Use a regional DEM."
            )
        return RegularDEM.load(path)

    if body.get("dem") and (
        not isinstance(body["dem"], str) or not Path(body["dem"]).is_absolute()
    ):
        raise ValueError("Expected local DEM")
    dates = []
    seen = set()
    first = None
    common = None
    master = None
    for i, item in enumerate(entries):
        sw = _swath(item, body)
        if len(sw.bursts) > 256:
            raise ValueError("Too many bursts for a map preview")
        if first is None:
            first = sw
        else:
            validate_pair(first, sw)
        date = sw.acquisition_id[:8]
        if date in seen:
            raise ValueError("Two slices share a date. Assemble the acquisition first.")
        seen.add(date)
        dates.append(
            {"date": date, "id": sw.acquisition_id, "index": i, "platform": sw.platform}
        )
        is_master = date == body.get("reference_date") or (
            not body.get("reference_date") and i == 0
        )
        epoch = []
        parts = []
        grid = _grid(sw)
        for b in sw.bursts:
            # Secondary numbering may differ. Only the chosen master bursts are
            # displayed. The engine itself matches bursts during preflight.
            if is_master and indices and b.index not in indices:
                continue
            coordinates, source = _outline(
                sw, b, grid, terrain if body.get("dem") else None
            )
            if (
                np.ptp(coordinates[:, 0]) > 180
                or np.abs(coordinates[:, 1]).max() > 85.05112878
            ):
                raise ValueError("Footprint outside the supported Web Mercator window")
            shape = Polygon(coordinates)
            if not shape.is_valid or shape.area <= 0:
                raise ValueError("Invalid burst footprint")
            epoch.append(shape)
            if is_master:
                parts.append(
                    {
                        "index": b.index,
                        "shape": [b.lines, b.samples],
                        "ring": list(shape.exterior.coords),
                        "source": source,
                    }
                )
        if is_master:
            if not parts or (indices and len(parts) != len(indices)):
                raise ValueError("Selected bursts unavailable on master")
            master = {
                "date": date,
                "bursts": parts,
                "direction": sw.direction,
                "track": sw.relative_orbit,
            }
        union = unary_union(epoch)
        common = union if common is None else common.intersection(union)
    if master is None:
        raise ValueError("Selected master is absent from this stack")
    return {
        "dates": sorted(dates, key=lambda d: d["date"]),
        "master": master,
        "common": mapping(common) if not common.is_empty and common.area > 0 else None,
        "approximate": True,
        "scientific_acceptance": False,
    }


@lru_cache(maxsize=6)
def _preview(path, stamp, offset, lines, samples, first, last):
    from PIL import Image

    from isce2_s1.safe import _check_tiff

    layout = _check_tiff(path)
    n = layout["pixel_bytes"]
    if (
        layout["width"] != samples
        or offset + lines > layout["height"]
        or samples * n > 16 * 1024**2
    ):
        raise ValueError("Invalid or oversized TIFF row")
    # Sample original rows and columns at bounded resolution, never allocate the SLC.
    factor = min(1, 960 / max(samples, lines))
    h, w = max(1, round(lines * factor)), max(1, round(samples * factor))
    rows = ((np.arange(h) + 0.5) * lines / h).astype(int)
    cols = ((np.arange(w) + 0.5) * samples / w).astype(int)
    values = np.full((h, w), np.nan)
    left = np.frombuffer(first, dtype="<i8")
    right = np.frombuffer(last, dtype="<i8")
    with path.open("rb") as reader:
        for j, row in enumerate(rows):
            if left[row] < 0:
                continue
            strip, local = divmod(offset + int(row), layout["rowsperstrip"])
            reader.seek(layout["offsets"][strip] + local * samples * n)
            raw = reader.read(samples * n)
            if len(raw) != samples * n:
                raise ValueError("Incomplete TIFF row")
            if layout["encoding"] == "ci16":
                iq = (
                    np.frombuffer(raw, dtype=layout["byteorder"] + "i2")
                    .reshape(-1, 2)[cols]
                    .astype(float)
                )
                amp = np.hypot(iq[:, 0], iq[:, 1])
            else:
                amp = np.abs(
                    np.frombuffer(
                        raw,
                        dtype=layout["byteorder"]
                        + layout["encoding"].replace("cf", "c"),
                    )[cols]
                )
            valid = (cols >= left[row]) & (cols <= right[row]) & np.isfinite(amp)
            values[j, valid] = np.log1p(amp[valid])
    if file_identity(path) != stamp:
        raise ValueError("SAFE changed while reading")
    mask = np.isfinite(values)
    if not mask.any():
        raise ValueError("No valid master samples in this preview")
    lo, hi = np.percentile(values[mask], [1, 99])
    if hi - lo <= np.finfo("f").eps * max(1.0, hi):
        lo, hi = 0.0, max(1.0, hi)
    rgba = np.zeros((h, w, 4), np.uint8)
    rgba[mask, :3] = np.rint(
        255 * np.clip((values[mask] - lo) / (hi - lo), 0, 1)
    ).astype("u1")[:, None]
    rgba[mask, 3] = 255
    out = io.BytesIO()
    Image.fromarray(rgba).save(out, "PNG")
    return {
        "png": base64.b64encode(out.getvalue()).decode("ascii"),
        "shape": [lines, samples],
        "preview_shape": [h, w],
        "limits": [float(lo), float(hi)],
        "unit": "log(1 + |SLC|)",
        "geometry": "radar",
    }


def master_preview(body):
    sw = _swath(body.get("acquisition"), body)
    i = body.get("burst")
    if (
        type(i) is not int
        or not 0 <= i < len(sw.bursts)
        or body.get("date") != sw.acquisition_id[:8]
    ):
        raise ValueError("Master date or burst mismatch")
    b = sw.bursts[i]
    return {
        **_preview(
            b.measurement,
            file_identity(b.measurement),
            b.line_offset,
            b.lines,
            b.samples,
            b.first_valid.astype("<i8").tobytes(),
            b.last_valid.astype("<i8").tobytes(),
        ),
        "acquisition_id": sw.acquisition_id,
        "burst": i,
    }


def install_coverage(app):
    def bounded(func, body):
        if not _gate.acquire(timeout=5):
            raise HTTPException(503, "Preview busy")
        try:
            return func(body)
        finally:
            _gate.release()

    @app.post("/api/processing/coverage")
    def footprints(body: dict):
        return bounded(coverage, body)

    @app.post("/api/processing/master")
    def master(body: dict):
        return bounded(master_preview, body)
