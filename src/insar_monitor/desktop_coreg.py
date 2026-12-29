"""Read-only diagnostic access to finished pairs in an active or completed SAFE stack.

Only published paths under the selected local job are read. Bounded source sampling
does not depend on the PS/SBAS solver, or create new interferograms.
"""

from __future__ import annotations

import base64
import io
import re
import threading
from contextlib import ExitStack
from functools import lru_cache
from pathlib import Path

import numpy as np
from fastapi import HTTPException, Query

from .desktop_jobs import file_identity, owned_product_directory, read_json, sha256_file

_LIMIT = 32 * 1024**2
_GATE = threading.BoundedSemaphore(2)


@lru_cache(maxsize=256)
def _verified(path, stamp, digest):
    if not digest or sha256_file(path) != digest or file_identity(path) != stamp:
        raise ValueError("Coregistration artifact does not match its receipt")
    return True


def _verify(path, source):
    stamp = file_identity(path)
    if not isinstance(source, dict) or source.get("bytes") != stamp[2]:
        raise ValueError("Coregistration inventory missing or changed")
    _verified(path, stamp, source.get("sha256"))
    return path, stamp


def _source(queue, job_id):
    try:
        job = queue.get(job_id)
    except KeyError as exc:
        raise HTTPException(404, "Unknown job") from exc
    if job["kind"] not in {"safe_ps", "safe_sbas", "safe_coreg"}:
        raise HTTPException(409, "This viewer requires a per-burst SAFE stack")
    spec = queue.request(job_id)
    if job["state"] in {"QUEUED", "CANCELLED", "INTERRUPTED"}:
        return job, spec, None, {}
    try:
        root = owned_product_directory(queue.root / job_id, "output/safe_stack")
        source = root / "manifest.json"
        doc = read_json(source, limit=_LIMIT)
        if (
            not isinstance(doc, dict)
            or not isinstance(doc.get("dates"), list)
            or not all(isinstance(day, str) for day in doc["dates"])
            or not isinstance(doc.get("coregistered"), dict)
        ):
            raise ValueError("Malformed SAFE stack manifest")
    except FileNotFoundError:
        if job["state"] == "COMPLETED":
            raise HTTPException(410, "SAFE stack manifest is missing") from None
        return job, spec, None, {}
    if job["state"] == "COMPLETED":
        receipt = root.parent / "job.json"
        _verified(
            receipt,
            file_identity(receipt),
            job["completion"]["pipeline_receipt_sha256"],
        )
        sources = read_json(receipt, limit=_LIMIT).get("sources", [])
        hashes = [item for item in sources if Path(item["path"]).resolve() == source]
        # PS also records this input once per prepared burst. All copies must agree.
        if not hashes or any(entry != hashes[0] for entry in hashes[1:]):
            raise ValueError("Missing or conflicting stack receipt")
        _verify(source, hashes[0])
    if (
        doc.get("kind") != "ISCE2_S1_COMMON_REFERENCE_STACK"
        or doc.get("reference_date") != spec["reference_date"]
        or (doc.get("coregistered") and doc.get("pixel_roi") != spec.get("pixel_roi"))
    ):
        raise ValueError("Stack and request do not agree")
    return job, spec, root, doc


def _index(job, spec, doc):
    entries = doc.get("coregistered", {})
    dates = [
        d for d in doc.get("dates", []) if d in entries and re.fullmatch(r"\d{8}", d)
    ]
    # Older builds have no provisional master receipt. Wait for their final inventory.
    if not doc.get("artifacts") and not doc.get("coreg_view_assets"):
        dates = []
    return {
        "state": job["state"],
        "started_utc": job.get("started_utc"),
        "finished_utc": job.get("finished_utc"),
        "progress": job.get("progress"),
        "completed_pairs": sum(d != spec["reference_date"] for d in dates),
        "total_pairs": max(0, len(spec.get("acquisitions") or []) - 1),
        "coreg_source": (job.get("completion") or {}).get("coreg_source"),
        "error": (job.get("error") or {}).get("message"),
        "reference": spec["reference_date"],
        "dates": dates,
        "bursts": sorted(map(int, spec["bursts"])),
        "swath": spec["pair_config"]["swath"],
        "polarization": spec["pair_config"]["polarization"],
        "pixel_roi": spec.get("pixel_roi"),
        "scientific_acceptance": False,
    }


def _assets(root, doc, date, burst):
    # The request only selects entries. Never use arbitrary paths supplied by a client.
    name = f"burst_{burst:04d}"
    ref = owned_product_directory(root, f"reference/{name}")
    pair = owned_product_directory(root, f"coregistered/{date}")
    full = owned_product_directory(pair, f"{name}/full")
    receipt = pair / "manifest.json"
    assets = doc.get("artifacts") or doc.get("coreg_view_assets", {})
    expected = assets.get(f"coregistered/{date}/manifest.json")
    if expected is None:
        raise ValueError("Missing submitted pair receipt")
    _verify(receipt, expected)
    pair_doc = read_json(receipt, limit=_LIMIT)
    matches = [
        b for b in pair_doc.get("bursts", []) if b.get("reference_burst") == burst
    ]
    if (
        pair_doc.get("status") != "COMPLETED"
        or pair_doc.get("reference_date") != doc["reference_date"]
        or pair_doc.get("secondary_date") != date
        or len(matches) != 1
        or Path(matches[0]["full_directory"]).as_posix() != f"{name}/full"
    ):
        raise ValueError("Incomplete or incompatible coregistration receipt")
    shape = tuple(matches[0]["full_shape"])
    if len(shape) != 2 or any(
        type(i) is not int or i < 1 or i > 1_000_000 for i in shape
    ):
        raise ValueError("Invalid reference grid")
    if doc.get("pixel_roi") and "window" not in doc.get("roi_windows", {}).get(
        str(burst), {}
    ):
        raise ValueError("Clipped stack lacks a recorded pixel window")
    crop = doc.get("roi_windows", {}).get(str(burst), {})
    storage = crop.get("storage_window", [0, shape[0], 0, shape[1]])
    parent = crop.get("source_shape", list(shape))
    if (len(storage)!=4 or len(parent)!=2 or not
            (0<=storage[0]<storage[1]<=parent[0] and 0<=storage[2]<storage[3]<=parent[1])
            or shape!=(storage[1]-storage[0],storage[3]-storage[2])):
        raise ValueError("Invalid cropped reference grid")
    win = crop.get("window", [0, shape[0], 0, shape[1]])
    win = [max(win[0],storage[0]),min(win[1],storage[1]),
           max(win[2],storage[2]),min(win[3],storage[3])]
    files = []
    for filename in ("slc", "valid", "latitude", "longitude"):
        path = ref / (filename + ".npy")
        files.append(_verify(path, assets.get(path.relative_to(root).as_posix())))
    for filename in ("secondary", "valid"):
        path = full / (filename + ".npy")
        files.append(
            _verify(path, pair_doc["artifacts"].get(path.relative_to(pair).as_posix()))
        )
    details = {
        "reference_id": pair_doc["reference"],
        "secondary_id": pair_doc["secondary"],
        "secondary_burst": matches[0]["secondary_burst"],
        "full_valid_fraction": matches[0]["full_valid_fraction"],
        "applied_shift_px": pair_doc.get("applied_secondary_azimuth_shift_pixels"),
        "esd_applied": pair_doc["esd"].get("applied", False),
        "esd_residual_px": pair_doc["esd"].get("residual_offset_pixels"),
        "method": pair_doc["config"]["coregistration"],
        "shape": tuple(parent),
        "storage_window": tuple(storage),
        "window": win,
    }
    return tuple(files), details


def _values(files, shape, roi, rows, cols, storage_window=None):
    sy,ey,sx,ex = storage_window or (0,shape[0],0,shape[1])
    with ExitStack() as stack:
        arrays = []
        for (path, stamp), kind in zip(
            files, ("c", "bu", "f", "f", "c", "bu"), strict=True
        ):
            arr = np.load(path, mmap_mode="r", allow_pickle=False)
            stack.callback(arr._mmap.close)
            if arr.shape != (ey-sy,ex-sx) or arr.dtype.kind not in kind:
                raise ValueError("Incompatible coregistration array")
            arrays.append(arr[rows-sy, cols-sx])
        ref, rm, lat, lon, sec, sm = arrays
        valid = (
            (rm != 0)
            & (sm != 0)
            & np.isfinite(ref)
            & np.isfinite(sec)
            & np.isfinite(lat)
            & np.isfinite(lon)
            & (np.abs(lat) <= 90)
            & (np.abs(lon) <= 180)
        )
        if roi:
            from isce2_s1.pixel_roi import inside

            valid &= inside(roi, rows, cols, lat, lon)
        if any(file_identity(path) != stamp for path, stamp in files):
            raise ValueError("Array changed during inspection")
        return ref, sec, valid, lat, lon


@lru_cache(maxsize=8)
def _image(files, shape, box, roi_tuple, side, storage_window=None):
    from PIL import Image

    y0, y1, x0, x1 = box
    h, w = y1 - y0, x1 - x0
    scale = min(1, side / max(h, w))
    ny, nx = max(1, round(h * scale)), max(1, round(w * scale))
    rows = y0 + ((np.arange(ny) + 0.5) * h / ny).astype(int)[:, None]
    cols = x0 + ((np.arange(nx) + 0.5) * w / nx).astype(int)[None, :]
    roi = (
        None if not roi_tuple else {"space": roi_tuple[0], roi_tuple[1]: roi_tuple[2:]}
    )
    ref, sec, valid, _, _ = _values(files, shape, roi, rows, cols, storage_window)
    rgba = np.zeros((ny, nx, 4), np.uint8)
    bounds = None
    if valid.any():
        amplitudes = np.log1p(
            np.abs(np.stack((ref[valid], sec[valid]), axis=-1).astype(np.complex128))
        )
        lo, hi = np.percentile(amplitudes, [1, 99])
        if hi - lo <= np.finfo(np.float32).eps * max(1.0, abs(hi)):
            lo, hi = 0.0, max(1.0, float(hi))
        rgba[valid, :2] = np.rint(
            np.clip((amplitudes - lo) / (hi - lo), 0, 1) * 255
        ).astype(np.uint8)
        rgba[valid, 3] = 255
        bounds = [float(lo), float(hi)]
    stream = io.BytesIO()
    Image.fromarray(rgba).save(stream, "PNG", compress_level=3)
    return {
        "png": base64.b64encode(stream.getvalue()).decode("ascii"),
        "preview_shape": [ny, nx],
        "valid_samples": int(valid.sum()),
        "box": box,
        "log1p_limits": bounds,
    }


def install_coreg_routes(app, queue):
    @app.get("/api/jobs/{job_id}/coreg")
    def coreg_index(job_id: str):
        job, spec, _, doc = _source(queue, job_id)
        return _index(job, spec, doc)

    @app.get("/api/jobs/{job_id}/coreg/{date}/{burst}")
    def coreg_image(
        job_id: str,
        date: str,
        burst: int,
        side: int = Query(960, ge=32, le=1200),
        row: int | None = None,
        col: int | None = None,
        box: str | None = Query(None, max_length=60),
    ):
        if not _GATE.acquire(timeout=10):
            raise HTTPException(503, "Coregistration preview is busy")
        try:
            job, spec, root, doc = _source(queue, job_id)
            index = _index(job, spec, doc)
            if date not in index["dates"] or burst not in index["bursts"]:
                raise HTTPException(404, "Pair or burst not published")
            files, details = _assets(root, doc, date, burst)
            y0, y1, x0, x1 = details["window"]
            h, w = details["shape"]
            if not (0 <= y0 < y1 <= h and 0 <= x0 < x1 <= w):
                raise ValueError("Invalid ROI window")
            roi = doc.get("pixel_roi")
            if row is not None or col is not None:
                if box is not None:
                    raise ValueError("Request either one source pixel or a preview box")
                if (
                    row is None
                    or col is None
                    or not (y0 <= row < y1 and x0 <= col < x1)
                ):
                    raise ValueError("Pixel outside the selected window")
                a, b, valid, lat, lon = _values(
                    files, details["shape"], roi, np.array([row]), np.array([col]), details["storage_window"]
                )
                return {
                    "row": row,
                    "col": col,
                    "valid": bool(valid[0]),
                    "latitude": float(lat[0]) if valid[0] else None,
                    "longitude": float(lon[0]) if valid[0] else None,
                    "master_amplitude": float(abs(complex(a[0]))) if valid[0] else None,
                    "secondary_amplitude": float(abs(complex(b[0])))
                    if valid[0]
                    else None,
                }
            bounds = tuple(details["window"])
            if box is not None:
                if not re.fullmatch(r"\d+(,\d+){3}", box):
                    raise ValueError("Expected row0,row1,col0,col1")
                bounds = tuple(map(int, box.split(",")))
                a, b, c, d = bounds
                if not (y0 <= a < b <= y1 and x0 <= c < d <= x1):
                    raise ValueError("View outside the selected window")
            roi_key = None
            if roi:
                field = "bbox" if roi["space"] == "wgs84" else "window"
                roi_key = (roi["space"], field, *roi[field])
            result = _image(files, details["shape"], bounds, roi_key, side, details["storage_window"])
            return {**details, **result, "scientific_acceptance": False}
        except (
            KeyError,
            IndexError,
            TypeError,
            AttributeError,
            EOFError,
            OverflowError,
        ) as exc:
            raise ValueError("Invalid coregistration data") from exc
        finally:
            _GATE.release()
