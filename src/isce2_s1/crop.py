"""Window planning and coordinate transforms for cropped reference-grid stacks."""
from dataclasses import replace
from pathlib import Path

import numpy as np

from .errors import ProcessingError
from .geometry import ecef_to_llh, rdr2geo
from .pixel_roi import inside
from .runtime import check_cancelled, managed_memmaps, track_memmap


def plan_window(reference, burst, dem, roi, looks, tile_rows, *, cancelled=None, progress=None):
    """Find exact valid master pixel centres before reading any SLC samples.

    Geographic requests scan geometry in bounded strips. The result stays on
    the original look lattice so that cropping cannot shift cell centres.
    """
    h, w = burst.lines, burst.samples
    ay, rx = looks
    if roi["space"] == "radar":
        y0, y1, x0, x1 = roi["window"]
        if y1 > h or x1 > w:
            raise ProcessingError("ROI_OUTSIDE_GRID", "Radar rectangle exceeds reference burst")
    else:
        y0, y1, x0, x1 = h, 0, w, 0
        columns = np.arange(w)[None, :]
        for start in range(0, h, tile_rows):
            check_cancelled(cancelled)
            stop = min(h, start + tile_rows)
            if progress: progress(start, h)
            rows = np.arange(start, stop)[:, None]
            times = np.broadcast_to(burst.sensing_start + rows * burst.azimuth_interval, (stop-start, w))
            ranges = np.broadcast_to(burst.starting_range + columns * burst.range_pixel_spacing, times.shape)
            xyz, valid = rdr2geo(reference.orbit, times, ranges, dem, cancelled=cancelled)
            lat, lon, _ = ecef_to_llh(xyz)
            keep = valid & burst.valid_mask(start, stop) & inside(roi, rows, columns, lat, lon)
            rr, cc = np.nonzero(keep)
            if len(rr):
                y0, y1 = min(y0, start + int(rr.min())), max(y1, start + int(rr.max()) + 1)
                x0, x1 = min(x0, int(cc.min())), max(x1, int(cc.max()) + 1)
        if y1 <= y0 or x1 <= x0:
            raise ProcessingError("ROI_EMPTY", f"No valid master geometry in burst {burst.index}")
    a0, a1 = y0 // ay * ay, min(h // ay, (y1 + ay - 1) // ay) * ay
    r0, r1 = x0 // rx * rx, min(w // rx, (x1 + rx - 1) // rx) * rx
    if a1 <= a0 or r1 <= r0:
        raise ProcessingError("ROI_NO_LOOKS", "No complete look cell intersects the requested area")
    return {"source_shape": [h, w], "window": [y0, y1, x0, x1],
            "processing_window": [a0, a1, r0, r1], "storage_window": [a0, a1, r0, r1],
            "look_origin": [a0 // ay, r0 // rx], "looks": [ay, rx],
            "membership": "valid master pixel centres; original look lattice; cropped storage"}


@managed_memmaps
def write_crop_mask(directory, roi, plan, *, cancelled=None):
    """Write exact AOI membership in cropped storage using parent coordinates."""
    directory = Path(directory)
    lat, lon, valid = (track_memmap(np.load(directory / (name + ".npy"), mmap_mode="r", allow_pickle=False))
                       for name in ("latitude", "longitude", "valid"))
    y0, y1, x0, x1 = plan["storage_window"]
    if lat.shape != (y1-y0, x1-x0) or lon.shape != lat.shape or valid.shape != lat.shape:
        raise ProcessingError("ROI_GRID_MISMATCH", "Cropped geometry does not match its parent window")
    mask = track_memmap(np.lib.format.open_memmap(directory / "roi_mask.npy", mode="w+", dtype="u1", shape=lat.shape))
    count = 0
    for start in range(0, lat.shape[0], 64):
        check_cancelled(cancelled)
        stop = min(lat.shape[0], start + 64)
        rows = np.arange(y0 + start, y0 + stop)[:, None]
        cols = np.arange(x0, x1)[None, :]
        keep = (valid[start:stop] != 0) & np.isfinite(lat[start:stop]) & np.isfinite(lon[start:stop])
        keep &= inside(roi, rows, cols, lat[start:stop], lon[start:stop])
        mask[start:stop] = keep
        count += int(keep.sum())
    if not count:
        raise ProcessingError("ROI_EMPTY", "No valid reference pixels remain in the selected area")
    mask.flush()
    # Prevent the reference from contributing outside the AOI to downstream
    # amplitude statistics and validity checks.
    writable_valid = track_memmap(np.load(directory / 'valid.npy', mmap_mode='r+', allow_pickle=False))
    slc = track_memmap(np.load(directory / 'slc.npy', mmap_mode='r+', allow_pickle=False))
    for start in range(0, lat.shape[0], 64):
        check_cancelled(cancelled)
        stop = min(lat.shape[0], start + 64)
        outside = mask[start:stop] == 0
        writable_valid[start:stop][outside] = 0
        slc[start:stop][outside] = 0
    writable_valid.flush()
    slc.flush()
    return {**plan, "valid_centres": count}


def storage_slices(plan):
    """Translate the requested parent processing window into stored array slices."""
    y0, y1, x0, x1 = plan["processing_window"]
    sy, _, sx, _ = plan.get("storage_window", [0, 0, 0, 0])
    return slice(y0-sy, y1-sy), slice(x0-sx, x1-sx)


def cropped_burst(burst, window):
    """Geometry-only view of a parent burst for geographic mosaic sampling."""
    y0, y1, x0, x1 = window
    if not (0 <= y0 < y1 <= burst.lines and 0 <= x0 < x1 <= burst.samples):
        raise ProcessingError("ROI_OUTSIDE_GRID", "Crop exceeds the parent burst")
    first = burst.first_valid[y0:y1].copy()
    last = burst.last_valid[y0:y1].copy()
    ok = (first >= 0) & (last >= first) & (last >= x0) & (first < x1)
    first = np.where(ok, np.maximum(first-x0, 0), -1)
    last = np.where(ok, np.minimum(last-x0, x1-x0-1), -1)
    return replace(burst, line_offset=burst.line_offset+y0, lines=y1-y0, samples=x1-x0,
                   sensing_start=burst.sensing_start+y0*burst.azimuth_interval,
                   starting_range=burst.starting_range+x0*burst.range_pixel_spacing,
                   first_valid=first, last_valid=last)
