"""Grid alignment and progress bookkeeping shared by the pipeline."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import ClassVar

from rasterio.transform import Affine

from .models import (
    BuildCancelled,
    CancelCallback,
    DemConfig,
    DemInputError,
    Progress,
    ProgressCallback,
    ResourceLimitError,
)

TILE = 128


class Monitor:
    """Poll cancellation independently of the user-facing progress frequency."""

    _weights: ClassVar[dict[str, tuple[float, float]]] = {
        "input": (0.0, 0.30),
        "cells": (0.30, 0.55),
        "fit": (0.55, 0.65),
        "rasters": (0.65, 0.98),
        "finalize": (0.98, 1.0),
    }

    def __init__(self, callback: ProgressCallback | None, cancelled: CancelCallback | None):
        self._callback = callback
        self._cancelled = cancelled
        self._fraction = 0.0

    def check(self) -> None:
        if self._cancelled is not None and self._cancelled():
            raise BuildCancelled("DEM build cancelled before publication.")

    def emit(self, stage: str, completed: int, total: int | None) -> None:
        self.check()
        if self._callback is not None:
            begin, end = self._weights[stage]
            ratio = min(completed / total, 1.0) if total else 0.0
            self._fraction = max(self._fraction, begin + ratio * (end - begin))
            self._callback(Progress(stage, completed, total, self._fraction))
            self.check()


def _coordinate_index(value: float, origin: float, step: float, *, edge: bool) -> int:
    q = (value - origin) / step
    if not math.isfinite(q) or abs(q) >= 2**48 or math.ulp(value) >= step / 8:
        raise DemInputError("Grid cannot resolve the supplied coordinates. Check CRS and spacing.")
    nearest = round(q)
    # Keep decimal grid boundaries stable despite subtracting a large origin.
    tolerance = 4 * max(math.ulp(q), math.ulp(value) / step, math.ulp(origin) / step)
    if abs(q - nearest) <= tolerance:
        return nearest
    if edge:
        raise DemInputError("bounds must align with cell_size_m and the grid origin.")
    return math.floor(q)


def indices(x: float, y: float, cfg: DemConfig, *, edge: bool = False) -> tuple[int, int]:
    return (
        _coordinate_index(x, cfg.origin_x_m, cfg.cell_size_m, edge=edge),
        _coordinate_index(y, cfg.origin_y_m, cfg.cell_size_m, edge=edge),
    )


@dataclass(frozen=True, slots=True)
class Grid:
    # Indices increase toward the east and north. Maximum indices are exclusive.
    west: int
    south: int
    east: int
    north: int
    transform: Affine

    @classmethod
    def create(cls, cfg: DemConfig, west: int, south: int, east: int, north: int) -> Grid:
        w, h = east - west, north - south
        if min(w, h) <= 0:
            raise DemInputError("Grid extent must span at least one cell per axis.")
        if w * h > cfg.max_grid_cells or max(w, h) >= 2**31:
            raise ResourceLimitError(
                f"Requested grid {w} x {h} exceeds the grid limit. Check CRS, bounds or cell size."
            )
        s = cfg.cell_size_m
        tx = Affine(s, 0, cfg.origin_x_m + west * s, 0, -s, cfg.origin_y_m + north * s)
        if not all(map(math.isfinite, (tx.c, tx.f, tx.c + tx.a * w, tx.f + tx.e * h))):
            raise DemInputError("Grid extent exceeds floating-point coordinate range.")
        return cls(west, south, east, north, tx)

    @classmethod
    def requested(cls, cfg: DemConfig) -> Grid | None:
        if cfg.bounds is None:
            return None
        xl, yl, xr, yr = cfg.bounds
        return cls.create(cfg, *indices(xl, yl, cfg, edge=True), *indices(xr, yr, cfg, edge=True))

    @property
    def width(self) -> int:
        return self.east - self.west

    @property
    def height(self) -> int:
        return self.north - self.south

    @property
    def tile_columns(self) -> int:
        return (self.width + TILE - 1) // TILE

    def tile_number(self, row: int, col: int) -> int:
        return row // TILE * self.tile_columns + col // TILE

    def contains(self, ix: int, iy: int) -> bool:
        return self.west <= ix < self.east and self.south <= iy < self.north
