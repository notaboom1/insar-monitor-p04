"""Windowed GeoTIFF output and numerically stable internal diagnostics."""

from __future__ import annotations

import math
import sqlite3
from contextlib import ExitStack
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import Window

from .grid import TILE, Grid, Monitor
from .models import DemConfig, DemInputError, InsufficientSupportError, PointSource, ResidualStats
from .reference import Reference
from .sampling import query_limit
from .surface import Surface

# NaN avoids a numerical sentinel that could collide with an elevation or residual.
LAYERS = {
    "surface": ("float64", float("nan"), "m", "Absolute elevation at cell centre"),
    "residuals": (
        "float64",
        float("nan"),
        "m",
        "Median of retained PS heights minus grid elevation",
    ),
    "fit_residuals": ("float64", float("nan"), "m", "Cell observation minus grid elevation"),
    "density": ("uint32", 4294967295, "points/cell", "Retained PS count, including weak cells"),
    "support": (
        "uint8",
        255,
        "class",
        "0 unsupported, 1 predicted without sample, 2 predicted with sample",
    ),
}


class _Moments:
    """Merge centred sums of squares with a multiplicity for each pixel."""

    def __init__(self) -> None:
        self.n = 0
        self.mean = self.m2 = 0.0
        self.lo, self.hi = math.inf, -math.inf

    def merge(self, n: int, mean: float, m2: float, lo: float, hi: float) -> None:
        diff = mean - self.mean
        total = self.n + n
        self.m2 += m2 + diff * diff * self.n * n / total
        self.mean += diff * n / total
        self.n = total
        self.lo, self.hi = min(self.lo, lo), max(self.hi, hi)

    def result(self) -> ResidualStats:
        if self.n == 0:
            return ResidualStats(0, None, None, None, None, None)
        std = math.sqrt(self.m2 / self.n)
        if not all(map(math.isfinite, (self.mean, self.lo, self.hi, std))):
            raise DemInputError("Residual statistics overflowed. Check heights and units.")
        return ResidualStats(self.n, self.mean, std, math.hypot(self.mean, std), self.lo, self.hi)


def _windows(grid: Grid):
    for top in range(0, grid.height, TILE):
        for left in range(0, grid.width, TILE):
            yield Window(left, top, min(TILE, grid.width - left), min(TILE, grid.height - top))


def _predict(
    surface: Surface,
    window: Window,
    grid: Grid,
    block: int,
    monitor: Monitor,
) -> np.ndarray:
    size = int(window.height * window.width)
    result = np.empty(size, dtype=np.float64)
    tx = grid.transform
    for start in range(0, size, block):
        monitor.check()
        stop = min(start + block, size)
        rows, cols = np.divmod(np.arange(start, stop), window.width)
        xy = np.column_stack(
            (
                tx.c + (cols + window.col_off + 0.5) * tx.a,
                tx.f + (rows + window.row_off + 0.5) * tx.e,
            )
        )
        result[start:stop] = surface.predict(xy)
    if np.isinf(result).any():
        raise DemInputError("Non-finite surface prediction. Check units and input range.")
    return result.reshape((window.height, window.width))


def export(
    directory: Path,
    db: sqlite3.Connection,
    grid: Grid,
    source: PointSource,
    ref: Reference,
    cfg: DemConfig,
    surface: Surface,
    monitor: Monitor,
) -> tuple[dict, ResidualStats, ResidualStats]:
    """Write each tile exactly once. Empty cells have zero density, not unknown density."""
    block = min(TILE**2, query_limit(cfg, surface.diagnostics["samples"]))
    profile = {
        "driver": "GTiff",
        "width": grid.width,
        "height": grid.height,
        "count": 1,
        "crs": ref.output_crs.to_wkt(),
        "transform": grid.transform,
        "compress": "deflate",
        "tiled": True,
        "blockxsize": TILE,
        "blockysize": TILE,
        "BIGTIFF": "IF_SAFER",
    }
    points, fit = _Moments(), _Moments()
    total = grid.width * grid.height
    monitor.emit("rasters", 0, total)
    processed = valid = interpolated = supported_ps_cells = 0
    with ExitStack() as stack:
        stack.enter_context(rasterio.Env(GDAL_CACHEMAX=4 * 1024**2))
        writers = {}
        for key, (dtype, nodata, unit, description) in LAYERS.items():
            dst = stack.enter_context(
                rasterio.open(
                    directory / (key + ".tif"),
                    "w",
                    dtype=dtype,
                    nodata=nodata,
                    **profile,
                )
            )
            dst.set_band_description(1, description)
            dst.set_band_unit(1, unit)
            dst.update_tags(
                AREA_OR_POINT="Area",
                PRODUCT=cfg.mode,
                ROLE=key,
                VERTICAL_REFERENCE=source.vertical_reference,
                SOURCE_ID=source.source_id,
                INDEPENDENT_VALIDATION="not_performed",
            )
            writers[key] = dst
        for tile_number, window in enumerate(_windows(grid)):
            pred = _predict(surface, window, grid, block, monitor)
            flags = np.isfinite(pred).astype("uint8")
            valid += int(flags.sum())
            residuals = np.full_like(pred, np.nan)
            fit_residuals = np.full_like(pred, np.nan)
            density = np.zeros(pred.shape, dtype="uint32")
            cells = db.execute(
                "SELECT row, col, n, obs, median, mean, m2, lo, hi FROM cells WHERE tile = ?",
                (tile_number,),
            )
            for i, (r, c, n, obs, median, mean, m2, lo, hi) in enumerate(cells):
                if i % 1024 == 0:
                    monitor.check()
                index = (r - window.row_off, c - window.col_off)
                if n >= 4294967295:
                    raise DemInputError("Density exceeds the uint32 cell count limit.")
                density[index] = n
                value = float(pred[index])
                if not n or not math.isfinite(value):
                    continue
                supported_ps_cells += 1
                residuals[index] = median - value
                points.merge(n, mean - value, m2, lo - value, hi - value)
                if obs is not None:
                    flags[index] = 2
                    diff = obs - value
                    fit_residuals[index] = diff
                    fit.merge(1, diff, 0.0, diff, diff)
            interpolated += int(np.count_nonzero(flags == 1))
            for key, data in (
                ("surface", pred),
                ("residuals", residuals),
                ("fit_residuals", fit_residuals),
                ("density", density),
                ("support", flags),
            ):
                writers[key].write(data, 1, window=window)
            processed += pred.size
            monitor.emit("rasters", processed, total)
    if valid == 0:
        raise InsufficientSupportError("No predicted pixel meets the spatial support criteria.")
    return (
        {
            "valid_cells": valid,
            "unsupported_cells": total - valid,
            "with_cell_sample": valid - interpolated,
            "without_cell_sample": interpolated,
            "with_point_residual": supported_ps_cells,
            "valid_fraction": valid / total,
            "max_query_block": block,
        },
        points.result(),
        fit.result(),
    )
