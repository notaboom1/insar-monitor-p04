"""Reduce one cell of finite absolute heights to a supported observation."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from .models import DemConfig, DemInputError

Histogram = tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class CellSummary:
    """Counts and sparse histogram after rejection, even for unsupported cells."""

    count: int
    removed: int
    value: float | None
    selected_count: int
    histogram: Histogram
    selected_bin: int | None


def inlier_mask(heights: NDArray[np.float64], config: DemConfig) -> NDArray[np.bool_]:
    """Apply an optional symmetric MAD cutoff within this one cell.

    Input has already passed point-level quality checks. A floor in metres
    avoids rejecting all variation when many heights coincide. A single MAD
    filter can reject true secondary modes, so it is off by default.
    """
    values = np.asarray(heights, dtype=np.float64)
    if values.ndim != 1 or not np.isfinite(values).all():
        raise DemInputError("Cell heights must be a finite one-dimensional array.")
    factor = config.outlier_mad_factor
    if factor is None or values.size == 0:
        return np.ones(values.size, dtype=np.bool_)
    try:
        with np.errstate(over="raise", invalid="raise"):
            deviations = np.abs(values - np.median(values))
            cutoff = max(config.outlier_floor_m, 1.4826 * np.median(deviations) * factor)
    except FloatingPointError as exc:
        raise DemInputError("Cell heights or MAD cutoff exceed float64 range.") from exc
    return deviations <= cutoff


def _bin_indices(values: NDArray[np.float64], width: float) -> NDArray[np.int64]:
    """Use half-open [k*w, (k+1)*w) bins with a global origin at 0 m."""
    with np.errstate(over="ignore", under="ignore", invalid="ignore", divide="ignore"):
        q = values / width
        # At larger quotients, rounding can absorb a substantial part of a bin.
        if not np.isfinite(q).all() or np.any(np.abs(q) >= 2**48):
            raise DemInputError(
                "Height/bin width ratio is too large for stable binning. "
                "Check height units or increase bin_width_m."
            )
        # E.g. 0.3 / 0.1 in binary64 falls just below 3. Snap both signs.
        edge = np.rint(q)
        close = np.abs(q - edge) <= 4 * np.spacing(np.abs(q))
        np.copyto(q, edge, where=close)
        return np.floor(q).astype(np.int64)


def _peaks(histogram: Histogram) -> Iterator[tuple[int, int]]:
    """Yield the lowest bin of each local maximum, including flat peaks.

    Absent bins have frequency zero. A plateau must exceed both adjacent
    frequencies. Its per-bin count, not the sum over the plateau, is used.
    """
    i = 0
    while i < len(histogram):
        first, frequency = histogram[i]
        left = 0
        if i and histogram[i - 1][0] == first - 1:
            left = histogram[i - 1][1]
        i += 1
        while i < len(histogram) and histogram[i] == (histogram[i - 1][0] + 1, frequency):
            i += 1
        right = 0
        if i < len(histogram) and histogram[i][0] == histogram[i - 1][0] + 1:
            right = histogram[i][1]
        if frequency > left and frequency > right:
            yield first, frequency


def summarize_cell(heights: NDArray[np.float64], config: DemConfig) -> CellSummary:
    """Extract a cell median or the median within the selected modal bin.

    Both mode thresholds apply to one bin after outlier removal. Ties favor
    lower heights. Lack of support never triggers fallback to another method.
    """
    values = np.asarray(heights, dtype=np.float64)
    keep = inlier_mask(values, config)
    if config.outlier_mad_factor is not None:
        values = values[keep]
    count = int(values.size)
    removed = int(keep.size - count)
    bins = _bin_indices(values, config.bin_width_m)
    keys, frequencies = np.unique(bins, return_counts=True)
    histogram = tuple((int(k), int(n)) for k, n in zip(keys, frequencies))
    unsupported = CellSummary(count, removed, None, 0, histogram, None)
    if count < config.min_points_per_cell or count == 0:
        return unsupported
    if config.statistic == "median":
        selected = values
        index = None
    else:
        candidates = (
            (k, n)
            for k, n in _peaks(histogram)
            if n >= config.min_mode_count and n / count >= config.min_mode_fraction
        )
        if config.statistic == "lowest_mode":
            peak = next(candidates, None)
        elif config.statistic == "dominant_mode":
            peak = max(candidates, key=lambda item: item[1], default=None)
        else:
            raise DemInputError(f"Unknown cell statistic: {config.statistic!r}")
        if peak is None:
            return unsupported
        index = peak[0]
        selected = values[bins == index]
    try:
        with np.errstate(over="raise", invalid="raise"):
            value = float(np.median(selected))
    except FloatingPointError as exc:
        raise DemInputError("Cell median exceeds float64 range.") from exc
    return CellSummary(count, removed, value, int(selected.size), histogram, index)
