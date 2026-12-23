"""Sparse cell sampling and resource checks. No dense point-to-grid matrix."""

from __future__ import annotations

import json
import sqlite3
from array import array
from contextlib import nullcontext
from itertools import groupby
from operator import itemgetter
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from .cells import inlier_mask, summarize_cell
from .grid import Grid, Monitor
from .models import DemConfig, InsufficientSupportError, ResourceLimitError

# Estimated working set, excluding loaded libraries and caller-owned objects.
RESERVED_BYTES = 12 * 1024**2
FIT_BYTES_PER_SAMPLE = 1536
CELL_BYTES_PER_POINT = 256


def query_limit(cfg: DemConfig, samples: int) -> int:
    remaining = cfg.memory_limit_mb * 1024**2 - RESERVED_BYTES - samples * FIT_BYTES_PER_SAMPLE
    cost = 1024 + (64 * cfg.idw_k if cfg.interpolation == "idw" else 0)
    if remaining < cost:
        raise ResourceLimitError(
            f"At least {samples} cell samples exceed the fit budget. Increase memory_limit_mb, "
            "use larger cells or reduce the area."
        )
    return remaining // cost


def aggregate(
    db: sqlite3.Connection,
    cfg: DemConfig,
    grid: Grid,
    count: int,
    monitor: Monitor,
    histograms: Path | None,
) -> dict:
    """Summarize one sorted group at a time. M2 is sum((z - mean)**2)."""
    db.execute("""CREATE TABLE cells (
        tile INTEGER, row INTEGER, col INTEGER, n INTEGER, obs REAL,
        median REAL, mean REAL, m2 REAL, lo REAL, hi REAL,
        PRIMARY KEY (tile, row, col)) WITHOUT ROWID""")
    cap = (cfg.memory_limit_mb * 1024**2 - RESERVED_BYTES) // CELL_BYTES_PER_POINT
    monitor.emit("cells", 0, count)
    samples = n_cells = removed = n_points = low_count = no_peak = max_n = selected = 0
    rows = db.execute("SELECT iy, ix, z FROM raw ORDER BY iy DESC, ix, seq")
    stream = histograms.open("w", encoding="utf-8", newline="\n") if histograms else nullcontext()
    with stream as audit:
        for (iy, ix), group in groupby(rows, key=itemgetter(0, 1)):
            data = array("d")
            for _, _, z in group:
                if len(data) >= cap:
                    raise ResourceLimitError(
                        "One cell exceeds the histogram memory budget. Use smaller cells "
                        "or increase memory_limit_mb."
                    )
                data.append(z)
                n_points += 1
                if n_points % 2048 == 0:
                    monitor.emit("cells", n_points, count)
            if n_cells % 128 == 0:
                monitor.check()
            n_cells += 1
            heights = np.frombuffer(data, dtype=np.float64)
            info = summarize_cell(heights, cfg)
            if info.removed:
                heights = heights[inlier_mask(heights, cfg)]
            n = info.count
            removed += info.removed
            max_n = max(max_n, n)
            if info.value is not None:
                samples += 1
                selected += info.selected_count
                query_limit(cfg, samples)
            elif n < cfg.min_points_per_cell:
                low_count += 1
            else:
                no_peak += 1
            row, col = grid.north - 1 - iy, ix - grid.west
            stats: tuple[float | None, ...]
            if n:
                # Centre first so repeated identical elevations have exactly zero scatter.
                base = float(heights[0])
                mean = base + float((heights - base).mean())
                stats = (
                    float(np.median(heights)),
                    mean,
                    float(np.square(heights - mean).sum()),
                    float(heights.min()),
                    float(heights.max()),
                )
            else:
                stats = (None,) * 5
            db.execute(
                "INSERT INTO cells VALUES (?,?,?,?,?,?,?,?,?,?)",
                (grid.tile_number(row, col), row, col, n, info.value, *stats),
            )
            if audit is not None:
                json.dump(
                    {
                        "row": row,
                        "col": col,
                        "count": n,
                        "outliers": info.removed,
                        "bins": info.histogram,
                        "selected_bin": info.selected_bin,
                        "selected_count": info.selected_count,
                        "observation_m": info.value,
                    },
                    audit,
                    separators=(",", ":"),
                    allow_nan=False,
                )
                audit.write("\n")
            # A previous large histogram must not survive into the next cell.
            del info, heights, data
    monitor.emit("cells", n_points, count)
    if not samples:
        raise InsufficientSupportError(
            f"No supported cell samples. {low_count} cells below min_points_per_cell, "
            f"{no_peak} without a supported peak."
        )
    area = grid.width * grid.height
    return {
        "occupied_before_outlier_filter": n_cells,
        "empty_before_outlier_filter": area - n_cells,
        "outliers_removed": removed,
        "remaining_points": count - removed,
        "below_min_points": low_count,
        "without_supported_mode": no_peak,
        "samples": samples,
        "selected_points": selected,
        "max_points_per_cell": max_n,
        "mean_points_per_grid_cell": (count - removed) / area,
    }


def load_samples(
    db: sqlite3.Connection,
    grid: Grid,
    count: int,
    monitor: Monitor,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Use exactly one unweighted sample per eligible cell."""
    xy = np.empty((count, 2), dtype=np.float64)
    z = np.empty(count, dtype=np.float64)
    rows = db.execute(
        "SELECT row, col, obs FROM cells WHERE obs IS NOT NULL ORDER BY tile, row, col"
    )
    for i, (r, c, value) in enumerate(rows):
        if i % 4096 == 0:
            monitor.check()
        tx = grid.transform
        xy[i] = tx.c + (c + 0.5) * tx.a, tx.f + (r + 0.5) * tx.e
        z[i] = value
    return xy, z
