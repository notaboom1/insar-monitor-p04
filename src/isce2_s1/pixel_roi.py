"""Crop on the common reference grid, never on the raw TOPS overlap."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .errors import ProcessingError
from .runtime import check_cancelled, managed_memmaps, track_memmap


def normalize_roi(value: dict) -> dict:
    """WGS84 bounds contain pixel centres. Radar windows are zero-based, half-open."""
    if type(value) is not dict:
        raise ProcessingError("ROI_INVALID", "Expected a rectangle descriptor")
    if set(value) == {"space", "bbox"} and value["space"] == "wgs84":
        v = value["bbox"]
        if (
            type(v) is list
            and len(v) == 4
            and all(
                type(a) in (int, float) and -180 <= a <= 180 and math.isfinite(a)
                for a in v
            )
            and v[0] < v[2]
            and -90 <= v[1] < v[3] <= 90
        ):
            return {"space": "wgs84", "bbox": list(map(float, v))}
        raise ProcessingError(
            "ROI_INVALID",
            "Expected west < east and south < north in WGS84. Split dateline crossings.",
        )
    if set(value) == {"space", "window"} and value["space"] == "radar":
        v = value["window"]
        if (
            type(v) is list
            and len(v) == 4
            and all(type(a) is int and 0 <= a < 2**31 for a in v)
            and v[0] < v[1]
            and v[2] < v[3]
        ):
            return {"space": "radar", "window": v.copy()}
    raise ProcessingError(
        "ROI_INVALID", "Use wgs84/bbox or radar/window [row0,row1,col0,col1]"
    )


def inside(roi: dict, rows, cols, lat, lon):
    if roi["space"] == "radar":
        y0, y1, x0, x1 = roi["window"]
        return (rows >= y0) & (rows < y1) & (cols >= x0) & (cols < x1)
    w, s, e, n = roi["bbox"]
    return (lon >= w) & (lon <= e) & (lat >= s) & (lat <= n)


def _open(path):
    return track_memmap(np.load(path, mmap_mode="r", allow_pickle=False))


@managed_memmaps
def prepare_window(
    directory: Path, roi: dict, looks, tile_rows: int, *, cancelled=None
) -> dict:
    """Write the exact membership mask and retain the original multilook lattice."""
    roi = normalize_roi(roi)
    valid = _open(directory / "valid.npy")
    lat, lon = (_open(directory / f"{name}.npy") for name in ("latitude", "longitude"))
    h, w = valid.shape
    if lat.shape != valid.shape or lon.shape != valid.shape:
        raise ProcessingError(
            "ROI_GRID_MISMATCH", "Geolocation is not on the master grid"
        )
    if "window" in roi and (roi["window"][1] > h or roi["window"][3] > w):
        raise ProcessingError(
            "ROI_OUTSIDE_GRID", "Radar rectangle exceeds reference burst"
        )
    membership = track_memmap(
        np.lib.format.open_memmap(
            directory / "roi_mask.npy", mode="w+", dtype="u1", shape=(h, w)
        )
    )
    count, y0, y1, x0, x1 = 0, h, 0, w, 0
    columns = np.arange(w)[None, :]
    for start in range(0, h, tile_rows):
        check_cancelled(cancelled)
        stop = min(h, start + tile_rows)
        a, b = lat[start:stop], lon[start:stop]
        keep = inside(roi, np.arange(start, stop)[:, None], columns, a, b)
        keep &= (valid[start:stop] != 0) & np.isfinite(a) & np.isfinite(b)
        keep &= (np.abs(a) <= 90) & (np.abs(b) <= 180)
        membership[start:stop] = keep
        count += int(keep.sum())
        occupied = np.flatnonzero(keep.any(axis=1))
        if occupied.size:
            c = np.flatnonzero(keep.any(axis=0))
            y0, y1 = min(y0, start + int(occupied[0])), start + int(occupied[-1]) + 1
            x0, x1 = min(x0, int(c[0])), max(x1, int(c[-1]) + 1)
    if not count:
        raise ProcessingError(
            "ROI_EMPTY", f"No valid master pixel in rectangle for {directory.name}"
        )
    if "window" in roi:
        y0, y1, x0, x1 = roi["window"]
    ay, rx = looks
    a0, a1 = y0 // ay * ay, min(h // ay, (y1 + ay - 1) // ay) * ay
    r0, r1 = x0 // rx * rx, min(w // rx, (x1 + rx - 1) // rx) * rx
    if a1 <= a0 or r1 <= r0:
        raise ProcessingError(
            "ROI_NO_LOOKS", "No complete parent look cell intersects this rectangle"
        )
    return {
        "source_shape": [h, w],
        "window": [y0, y1, x0, x1],
        "processing_window": [a0, a1, r0, r1],
        "valid_centres": count,
        "look_origin": [a0 // ay, r0 // rx],
        "looks": [ay, rx],
        "membership": "valid master pixel centres; original look lattice; outside ROI masked",
    }


def local_reference(pixel, window):
    """Translate a parent-grid SBAS reference, never silently choose a different pixel."""
    row, col = pixel
    y0, y1, x0, x1 = window["processing_window"]
    ay, rx = window["looks"]
    if not (y0 // ay <= row < y1 // ay and x0 // rx <= col < x1 // rx):
        raise ProcessingError(
            "ROI_REFERENCE_OUTSIDE", "SBAS reference is outside the selected rectangle"
        )
    return (row - y0 // ay, col - x0 // rx)


def sample_window(window, stride, bounds):
    """Intersect an existing point lattice with the ROI without shifting its phase."""
    y0, y1, x0, x1 = window
    dy, dx = stride
    top, bottom, left, right = bounds
    first_row = y0 + max(0, (top - y0 + dy - 1) // dy) * dy
    first_col = x0 + max(0, (left - x0 + dx - 1) // dx) * dx
    return first_row, min(y1, bottom), first_col, min(x1, right)
