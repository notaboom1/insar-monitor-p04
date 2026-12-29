"""Bounded public GLO-30 + EGM2008 acquisition for the desktop worker only."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import time
import uuid
import zipfile

import httpx
import numpy as np

from .desktop_jobs import FileLease, atomic_json, read_json, sha256_file, utc_now
from .path_safety import is_junction

COP = "https://copernicus-dem-30m.s3.eu-central-1.amazonaws.com/"
PROJ = "https://cdn.proj.org/"
GEOID = "us_nga_egm08_25.tif"
LICENSE = (
    "https://dataspace.copernicus.eu/explore-data/data-collections/"
    "copernicus-contributing-missions/collections-description/COP-DEM"
)
NOTICE = (
    "produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence "
    "and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA"
    "; all rights reserved."
)
BLOCK_ROWS = 128
MIB = 1024**2
QUOTA = 8 * 1024**3


def available_memory():
    """Conservative physical headroom, including a Linux v2 container cap when exposed."""
    try:
        if os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [
                    ("length", ctypes.c_uint32),
                    ("load", ctypes.c_uint32),
                    ("total", ctypes.c_uint64),
                    ("available", ctypes.c_uint64),
                    ("other", ctypes.c_uint64 * 5),
                ]

            report = Status()
            report.length = ctypes.sizeof(report)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(report)):
                return int(report.available)
        else:
            line = next(
                s for s in Path("/proc/meminfo").read_text().splitlines() if s.startswith("MemAvailable:")
            )
            available = int(line.split()[1]) * 1024
            cap = Path("/sys/fs/cgroup/memory.max")
            if cap.is_file():
                limit = cap.read_text().strip()
                if limit.isdigit():
                    available = min(available, int(limit) - int(cap.with_name("memory.current").read_text()))
            return max(0, available)
    except (OSError, ValueError, StopIteration, AttributeError, IndexError):
        pass
    return 1024 * MIB


def layout(bounds):
    """Buffer the full selected radar support, including the AOI, by 0.05°."""
    from isce2_s1.pixel_roi import normalize_roi

    w, s, e, n = normalize_roi({"space": "wgs84", "bbox": bounds})["bbox"]
    if w < -179.9 or e > 179.9 or s < -85 or n > 85:
        raise ValueError("DEM_EXTENT: split dateline / polar regions or select a manual DEM")
    # Snap outwards. Do not silently downsample beyond the declared product spacing.
    x0, y0 = math.floor((w - 0.05) * 3600), math.floor((s - 0.05) * 3600)
    x1, y1 = math.ceil((e + 0.05) * 3600), math.ceil((n + 0.05) * 3600)
    nodes = (x1 - x0 + 1) * (y1 - y0 + 1)
    # RegularDEM still materializes float64 arrays at run time. Leave at least
    # half of available memory for SAR work and the rest of the application.
    needed = 32 * nodes
    if needed > available_memory() // 2:
        raise ValueError(f"DEM_LIMIT: insufficient engine memory for {nodes} nodes (reserve {needed} bytes)")
    if 4 * nodes > QUOTA:
        raise ValueError("DEM_DISK: DEM exceeds local cache budget")
    # East and south duplicate nodes were removed by the COG producer.
    tiles = [
        (x, y)
        for x in range(x0 // 3600, (x1 + 10) // 3600 + 1)
        for y in range((y0 - 1) // 3600, (y1 - 1) // 3600 + 1)
    ]
    if len(tiles) * 96 * MIB + 136 * MIB + 4 * nodes + 2 * MIB > QUOTA:
        raise ValueError("DEM_LIMIT: tile and output budgets exceed the project DEM quota")
    return x0, y0, x1, y1, tiles


def _url(x, y):
    name = (
        f"Copernicus_DSM_COG_10_{'N' if y >= 0 else 'S'}{abs(y):02}_00_"
        f"{'E' if x >= 0 else 'W'}{abs(x):03}_00_DEM"
    )
    return COP + name + "/" + name + ".tif"


def _check(cancelled):
    if cancelled():
        raise InterruptedError("DEM cancelled")


def _room(root, size):
    used = sum(p.lstat().st_size for p in root.iterdir())
    if used + size > QUOTA or shutil.disk_usage(root).free < size + 128 * MIB:
        raise ValueError("DEM_DISK: free space or 8 GiB cache quota exhausted")


def _publish(tmp, path, meta, record):
    """Commit a cache entry under the project lease, retaining a recoverable journal."""
    pending = meta.with_suffix(".json.pending")
    if (
        any(f.is_symlink() or is_junction(f) for f in (tmp, path, meta, pending))
        or path.exists()
        or meta.exists()
    ):
        raise ValueError("DEM_CACHE: output already exists or is linked")
    atomic_json(pending, record)
    os.replace(tmp, path)
    os.replace(pending, meta)


def _recover(path, meta, cancelled, limit):
    pending = meta.with_suffix(".json.pending")
    if pending.is_symlink() or is_junction(pending):
        raise ValueError("DEM_CACHE: linked publication journal")
    if not pending.exists() or meta.exists() or not path.exists():
        return
    record = read_json(pending)
    if not 0 < path.stat().st_size <= limit or record.get("sha256") != sha256_file(path, cancelled=cancelled):
        raise ValueError("DEM_CHECKSUM: interrupted publication differs from journal")
    os.replace(pending, meta)


def _fetch(root, url, limit, cancelled, notify, *, expected=None):
    path = root / url.rsplit("/", 1)[-1]
    meta = path.with_suffix(path.suffix + ".json")
    _check(cancelled)
    if any(p.is_symlink() or is_junction(p) for p in (path, meta)):
        raise ValueError("DEM_CACHE: unsafe path")
    _recover(path, meta, cancelled, limit)
    if meta.exists() or path.exists():
        if not meta.is_file() or not path.is_file():
            raise ValueError("DEM_CACHE: incomplete cache entry. Choose a manual DEM or inspect the cache.")
        record = read_json(meta)
        if (
            record["url"] != url
            or not 0 < path.stat().st_size <= limit
            or sha256_file(path, cancelled=cancelled) != record["sha256"]
            or (expected and record["sha256"] != expected)
        ):
            raise ValueError(f"DEM_CHECKSUM: damaged cache {path.name}")
        return path, record
    _room(root, limit)
    tmp = root / ("sarvex-" + uuid.uuid4().hex + ".part")
    started = time.monotonic()
    try:
        digest = hashlib.sha256()
        size = 0
        with httpx.stream(
            "GET",
            url,
            follow_redirects=False,
            trust_env=False,
            headers={"Accept-Encoding": "identity"},
            timeout=30,
        ) as response:
            if response.status_code != 200:
                raise ValueError(f"DEM_SOURCE: {path.name} HTTP {response.status_code}")
            header = response.headers.get("content-length")
            if header is not None and (
                not header.isascii()
                or not header.isdigit()
                or len(header) > 16
                or not 0 < int(header) <= limit
            ):
                raise ValueError("DEM_SIZE: invalid or excessive content length")
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise ValueError("DEM_SIZE: unexpected response encoding")
            declared = int(header) if header is not None else None
            maximum = declared or limit
            with tmp.open("xb") as writer:
                for data in response.iter_raw(chunk_size=256 * 1024):
                    _check(cancelled)
                    size += len(data)
                    if size > maximum or time.monotonic() - started > 600:
                        raise ValueError("DEM_LIMIT: byte or transfer time limit")
                    digest.update(data)
                    writer.write(data)
                    notify(size / maximum)
                writer.flush()
                os.fsync(writer.fileno())
        if (
            not size
            or (declared is not None and size != declared)
            or (expected and expected != digest.hexdigest())
        ):
            raise ValueError(f"DEM_CHECKSUM: incomplete or unexpected {path.name}")
        _check(cancelled)
        record = dict(url=url, downloaded_utc=utc_now(), bytes=size, sha256=digest.hexdigest())
        _publish(tmp, path, meta, record)
        return path, record
    except httpx.HTTPError as exc:
        raise ValueError(f"DEM_NETWORK: {path.name}, {type(exc).__name__}. Select a manual DEM.") from exc
    finally:
        tmp.unlink(missing_ok=True)


def _geoid_checksum(path):
    data = json.loads(path.read_bytes())
    records = [
        feature["properties"] for feature in data["features"] if feature["properties"].get("name") == GEOID
    ]
    if (
        len(records) != 1
        or records[0].get("target_crs_code") != "EPSG:3855"
        or records[0].get("source_crs_code") != "EPSG:4979"
        or len(records[0].get("sha256sum", "")) != 64
    ):
        raise ValueError("DEM_GEOID: PROJ must identify WGS84 3D and EGM2008 height")
    return records[0]["sha256sum"]


def _raster(src, geoid=False):
    tags = {k.lower(): v for k, v in {**src.tags(), **src.tags(1)}.items()}
    if (
        src.driver != "GTiff"
        or src.count != 1
        or src.dtypes != ("float32",)
        or not src.crs
        or src.crs.to_epsg() not in ((4326, 4979) if geoid else (4326,))
        or src.transform.b
        or src.transform.d
        or src.scales != (1.0,)
        or src.offsets != (0.0,)
        or src.units[0] not in (None, "", "m", "metre", "meter")
        or tags.get("area_or_point", "Point") != "Point"
    ):
        raise ValueError("DEM_CRS: expected geographic WGS84 metre grid with point samples")
    # AWS COGs can omit the vertical CRS and band unit. The fixed product and
    # distribution are essential to this contract. Never infer datum on user files.
    for name in ("vertical_datum", "vertical_crs", "vert_datum", "height_reference"):
        if name in tags and tags[name].upper() not in ("EGM2008", "EPSG:3855", "3855"):
            raise ValueError("DEM_DATUM: conflicting EGM2008 metadata")


def _heights(paths, lon, lat, cancelled):
    """Read only required COG rows. Interpolate longitude at native row spacing."""
    import rasterio
    from rasterio.windows import Window

    result = np.full((len(lat), len(lon)), np.nan, "f4")
    for south in sorted({y for x, y in paths}):
        rows = np.flatnonzero((lat > south) & (lat <= south + 1))
        if not len(rows):
            continue
        north = south + 1
        start = round((north - lat[rows[-1]]) * 3600)
        blocks, axes = [], []
        for x, y in sorted(paths):
            if y != south:
                continue
            _check(cancelled)
            with rasterio.open(paths[x, y], driver="GTiff") as src:
                _raster(src)
                width = src.width
                if (
                    src.height != 3600
                    or width not in (3600, 2400, 1800, 1200, 720, 360)
                    or not np.allclose(
                        [*src.xy(0, 0), src.transform.a, src.transform.e],
                        [x, north, 1 / width, -1 / 3600],
                        atol=1.0e-9,
                        rtol=0,
                    )
                ):
                    raise ValueError("DEM_GEOMETRY: unexpected GLO-30 tile coordinates")
                i0 = max(0, math.floor((lon[0] - x) * width) - 1)
                i1 = min(width, math.ceil((lon[-1] - x) * width) + 2)
                if i1 <= i0:
                    continue
                window = Window(i0, start, i1 - i0, len(rows))
                blocks.append(src.read(1, window=window, masked=True).filled(np.nan)[::-1])
                axes.append(x + np.arange(i0, i1) / width)
        axis = np.concatenate(axes)
        for i, row in zip(rows, np.concatenate(blocks, axis=1)):
            if i % 64 == 0:
                _check(cancelled)
            result[i] = np.interp(lon, axis, row, left=np.nan, right=np.nan)
    if not np.isfinite(result).all():
        raise ValueError("DEM_NODATA: incomplete GLO-30 coverage")
    return result


def _geoid_transform(geoid):
    import rasterio
    from pyproj import Transformer

    if '"' in str(geoid):
        raise ValueError("DEM_GEOID: unsupported quote in project path")
    with rasterio.open(geoid, driver="GTiff") as src:
        _raster(src, geoid=True)
        if (src.width, src.height) != (8640, 4321):
            raise ValueError("DEM_GEOID: expected 2.5 minute global EGM2008")
    # NGA grid stores undulations N. Explicit positive multiplier gives h = H + N.
    # Local verified path only. No optional grid or ballpark transformation.
    return Transformer.from_pipeline(f'+proj=vgridshift +grids="{geoid.as_posix()}" +multiplier=1')


def _ellipsoid(heights, lon, lat, op, cancelled):
    for i in range(0, len(lat), 64):
        _check(cancelled)
        x, y = np.meshgrid(lon, lat[i : i + 64])
        _, _, h = op.transform(x, y, heights[i : i + 64], errcheck=True)
        if not np.isfinite(h).all():
            raise ValueError("DEM_GEOID: no undulation value")
        heights[i : i + 64] = h


def _write_grid(handle, paths, lon, lat, geoid, cancelled, event):
    """Emit the existing NPZ contract sequentially without a second DEM or a full RAM array."""
    op = _geoid_transform(geoid)
    rows = max(1, min(BLOCK_ROWS, (32 * MIB) // (len(lon) * 64)))
    with zipfile.ZipFile(handle, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
        for key, array in (
            ("latitudes", lat),
            ("longitudes", lon),
            ("height_reference", np.array("ELLIPSOIDAL_H")),
        ):
            with archive.open(key + ".npy", "w") as member:
                np.lib.format.write_array(member, array, allow_pickle=False)
        with archive.open("heights.npy", "w", force_zip64=True) as member:
            np.lib.format.write_array_header_1_0(
                member, dict(descr="<f4", fortran_order=False, shape=(len(lat), len(lon)))
            )
            for start in range(0, len(lat), rows):
                _check(cancelled)
                block = lat[start : start + rows]
                heights = _heights(paths, lon, block, cancelled)
                _ellipsoid(heights, lon, block, op, cancelled)
                member.write(heights.astype("<f4", copy=False).tobytes())
                event(0.8 + 0.16 * (start + len(block)) / len(lat))


def build_dem(spec, progress, cancelled):
    root = Path(spec["base"]) / ".sarvex-dem-v1"
    if (
        not root.parent.is_dir()
        or not root.is_absolute()
        or any(p.is_symlink() or is_junction(p) for p in (root, *root.parents))
    ):
        raise ValueError("DEM_CACHE: unsafe project directory")
    root.mkdir(exist_ok=True, mode=0o700)
    with FileLease(root / "cache.lock"):
        # Only this module's interrupted temporary writes, never products.
        import re

        for path in root.glob("sarvex-*.part"):
            if re.fullmatch("sarvex-[a-f0-9]{32}[.]part", path.name) and not path.is_symlink():
                path.unlink()
        return _build_locked(spec, root, progress, cancelled)


def _build_locked(spec, root, progress, cancelled):
    import rasterio

    x0, y0, x1, y1, tiles = layout(spec["bounds"])
    sources = []

    def event(fraction):
        progress(dict(stage="INITIAL_DEM", workflow_step="build_dem", fraction=fraction))

    def get(url, limit, expected=None):
        count = len(tiles) + 2
        path, record = _fetch(
            root,
            url,
            limit * MIB,
            cancelled,
            lambda f: event(0.8 * (len(sources) + f) / count),
            expected=expected,
        )
        sources.append(record)
        event(0.8 * len(sources) / count)
        return path

    index = get(PROJ + "files.geojson", 8)
    geoid = get(PROJ + GEOID, 128, _geoid_checksum(index))
    paths = {tile: get(_url(*tile), 96) for tile in tiles}
    provenance = dict(
        schema="sarvex-initial-dem/1",
        bounds=spec["bounds"],
        sources=sources,
        crs="EPSG:4326",
        units="m",
        height_reference="ELLIPSOIDAL_H",
        input="Copernicus GLO-30 Public DSM / EPSG:3855",
        license=LICENSE,
        credit=NOTICE,
        geoid="NGA EGM2008 2.5 minute / public domain",
        conversion="h = H + N",
        grid_arcsec=1,
        margin_deg=0.05,
        x0=x0,
        x1=x1,
        y0=y0,
        y1=y1,
    )
    key = hashlib.sha256(json.dumps(provenance, sort_keys=True).encode()).hexdigest()
    out = root / (key + ".npz")
    receipt = out.with_suffix(".json")
    if out.is_symlink() or receipt.is_symlink():
        raise ValueError("DEM_CACHE: unsafe output")
    _recover(out, receipt, cancelled, QUOTA)
    if out.exists() or receipt.exists():
        cached = read_json(receipt)
        if cached["provenance"] != provenance or sha256_file(out, cancelled=cancelled) != cached["sha256"]:
            raise ValueError("DEM_CHECKSUM: cached ellipsoidal DEM changed")
        return dict(path=str(out), **cached, reused=True)
    _room(root, (x1 - x0 + 1) * (y1 - y0 + 1) * 4 + 2 * MIB)
    lon, lat = np.arange(x0, x1 + 1) / 3600, np.arange(y0, y1 + 1) / 3600
    tmp = root / ("sarvex-" + uuid.uuid4().hex + ".part")
    try:
        with (
            rasterio.Env(
                GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_PAM_ENABLED="NO", GDAL_CACHEMAX=64 * MIB
            ),
            tmp.open("xb") as handle,
        ):
            _write_grid(handle, paths, lon, lat, geoid, cancelled, event)
            handle.flush()
            os.fsync(handle.fileno())
        _check(cancelled)
        info = dict(provenance=provenance, sha256=sha256_file(tmp, cancelled=cancelled))
        _check(cancelled)
        _publish(tmp, out, receipt, info)
        return dict(path=str(out), **info, reused=False)
    finally:
        tmp.unlink(missing_ok=True)
