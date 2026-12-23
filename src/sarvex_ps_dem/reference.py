"""Validate grid parameters and keep horizontal and vertical references separate."""

from __future__ import annotations

import math
import re
from functools import lru_cache

from pyproj import CRS, Transformer
from pyproj.exceptions import ProjError

from .models import (
    CrsError,
    DemConfig,
    DemInputError,
    ExternalDEM,
    PointSource,
    PSPoint,
    VerticalReferenceError,
)


def _number(name: str, value: float) -> None:
    # Both JSON metadata and float64 calculations must handle the value.
    try:
        finite = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise DemInputError(f"{name} must be a finite number.")


def validate_config(config: DemConfig) -> None:
    """Validate settings before allocating storage or reading the input stream."""
    if not isinstance(config, DemConfig):
        raise DemInputError("config must be a DemConfig.")
    for name, choices in (
        ("mode", ("dem", "ground_candidates", "dtm")),
        ("statistic", ("dominant_mode", "lowest_mode", "median")),
        ("interpolation", ("nearest", "linear", "idw", "poly1", "poly2")),
    ):
        value = getattr(config, name)
        if not isinstance(value, str) or value not in choices:
            raise DemInputError(f"{name} must be one of {', '.join(choices)}.")
    if config.mode == "ground_candidates" and config.statistic != "lowest_mode":
        raise DemInputError("ground_candidates requires statistic='lowest_mode'.")
    if not isinstance(config.save_histograms, bool):
        raise DemInputError("save_histograms must be a boolean.")

    for name, minimum in (
        ("min_points_per_cell", 1),
        ("min_mode_count", 1),
        ("memory_limit_mb", 32),
        ("max_grid_cells", 1),
        ("idw_k", 1),
        ("min_neighbors", 1),
    ):
        value = getattr(config, name)
        if type(value) is not int or value < minimum:
            raise DemInputError(f"{name} must be an integer >= {minimum}.")
        if name in ("idw_k", "min_neighbors") and value > 256:
            raise DemInputError(f"{name} cannot exceed 256.")
    if config.interpolation == "idw" and config.idw_k < config.min_neighbors:
        raise DemInputError("idw_k must be >= min_neighbors for IDW.")

    for name in ("min_coherence", "min_mode_fraction"):
        value = getattr(config, name)
        _number(name, value)
        if not 0 <= value <= 1:
            raise DemInputError(f"{name} must lie in [0, 1].")
    for name in (
        "cell_size_m",
        "bin_width_m",
        "idw_power",
        "max_distance_m",
        "max_edge_m",
        "outlier_mad_factor",
        "outlier_floor_m",
        "max_height_error_m",
    ):
        value = getattr(config, name)
        if value is None and name in ("max_height_error_m", "outlier_mad_factor"):
            continue
        _number(name, value)
        if name in ("max_height_error_m", "outlier_floor_m"):
            if value < 0:
                raise DemInputError(f"{name} must be non-negative.")
        elif value <= 0:
            raise DemInputError(f"{name} must be positive.")

    _number("origin_x_m", config.origin_x_m)
    _number("origin_y_m", config.origin_y_m)
    if config.bounds is not None:
        if not isinstance(config.bounds, tuple) or len(config.bounds) != 4:
            raise DemInputError("bounds must be a tuple (west, south, east, north).")
        for value in config.bounds:
            _number("bounds", value)
        west, south, east, north = config.bounds
        if west >= east or south >= north:
            raise DemInputError("bounds require west < east and south < north.")


def _label(value: object, name: str, error: type[DemInputError] = DemInputError) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise error(f"{name} must be a non-empty string without NUL characters.")
    return value.strip()


def _vertical(label: str) -> str:
    value = _label(label, "vertical_reference", VerticalReferenceError)
    if value.casefold() in {
        "unknown",
        "nan",
        "not available",
        "невизначено",
        "none",
        "null",
        "unspecified",
        "undefined",
        "n/a",
        "na",
        "not set",
        "not specified",
        "not known",
        "tbd",
        "?",
        "-",
        "невідомо",
    }:
        raise VerticalReferenceError("Specify a known vertical_reference for absolute heights.")
    # User-defined names remain opaque, including epoch/model/realization qualifiers.
    if not value.casefold().startswith("epsg"):
        return value
    match = re.fullmatch(r"EPSG\s*:\s*([0-9]+)", value, flags=re.IGNORECASE)
    if match is None:
        raise VerticalReferenceError("Use EPSG:<vertical CRS code> or an explicit datum label.")
    return _vertical_epsg(match[1])


@lru_cache(maxsize=16)
def _vertical_epsg(code: str) -> str:
    value = f"EPSG:{code}"
    try:
        vertical = CRS.from_epsg(int(code))
    except (ProjError, ValueError, OverflowError) as exc:
        raise VerticalReferenceError(f"Invalid vertical CRS {value!r}.") from exc
    axes = vertical.axis_info
    if (
        not vertical.is_vertical
        or vertical.is_compound
        or len(axes) != 1
        or axes[0].direction != "up"
        or axes[0].unit_conversion_factor != 1.0
    ):
        raise VerticalReferenceError(
            f"{value!r} must identify a standalone vertical height CRS in metres, positive up."
        )
    return f"EPSG:{int(code)}"


@lru_cache(maxsize=16)
def _horizontal(value: str) -> CRS:
    try:
        crs = CRS.from_user_input(value)
    except (ProjError, ValueError, OverflowError) as exc:
        raise CrsError(f"Invalid horizontal CRS {value!r}.") from exc
    axes = crs.axis_info
    if (
        crs.is_compound
        or not (crs.is_projected or crs.is_geographic)
        or len(axes) != 2
        or {axis.direction for axis in axes} != {"east", "north"}
    ):
        raise CrsError("Use a 2D horizontal geographic or projected CRS with east/north axes.")
    if crs.is_geographic and any(
        not math.isclose(axis.unit_conversion_factor, math.pi / 180, rel_tol=1e-12) for axis in axes
    ):
        raise CrsError("Geographic coordinates must use longitude and latitude in degrees.")
    return crs


class Reference:
    """A single homogeneous stream. Never pass the supplied heights to PROJ."""

    def __init__(self, source: PointSource, config: DemConfig) -> None:
        validate_config(config)
        if not isinstance(source, PointSource):
            raise DemInputError("source must be a PointSource.")
        _label(source.source_id, "source_id")
        if config.mode == "dtm" or source.ground_selection is not None:
            _label(source.ground_selection, "ground_selection")
        self._source = source
        self._vertical = _vertical(source.vertical_reference)
        if source.external_dem is not None:
            if not isinstance(source.external_dem, ExternalDEM):
                raise DemInputError("external_dem must be an ExternalDEM.")
            _label(source.external_dem.source_id, "external_dem.source_id")
            if _vertical(source.external_dem.vertical_reference) != self._vertical:
                raise VerticalReferenceError(
                    "External DEM and PS vertical references differ. Reconcile them upstream."
                )

        self.source_crs = _horizontal(_label(source.crs, "source.crs", CrsError))
        self.output_crs = (
            self.source_crs
            if config.output_crs is None
            else _horizontal(_label(config.output_crs, "output_crs", CrsError))
        )
        if not self.output_crs.is_projected or any(
            axis.unit_conversion_factor != 1.0 for axis in self.output_crs.axis_info
        ):
            raise CrsError("Set output_crs to a projected CRS in metres.")
        self.transformer: Transformer | None = None
        if not self.source_crs.equals(self.output_crs, ignore_axis_order=True):
            try:
                self.transformer = Transformer.from_crs(
                    self.source_crs, self.output_crs, always_xy=True, allow_ballpark=False
                )
            except ProjError as exc:
                raise CrsError(
                    "Cannot transform source.crs to output_crs without a ballpark operation."
                ) from exc

    def check_point(self, point: PSPoint) -> None:
        """Reject mixed references even when a row would fail a quality filter."""
        if not isinstance(point, PSPoint):
            raise DemInputError("Each input record must be a PSPoint.")
        if point.ground_confirmed is not None and type(point.ground_confirmed) is not bool:
            raise DemInputError(f"Point {point.id!r}: ground_confirmed must be bool or None.")
        if point.crs is not None:
            value = _label(point.crs, "point.crs", CrsError)
            if value != self._source.crs and not self.source_crs.equals(
                _horizontal(value), ignore_axis_order=True
            ):
                raise CrsError(f"Point {point.id!r} has a different horizontal CRS.")
        if point.vertical_reference is not None:
            label = _label(
                point.vertical_reference, "point.vertical_reference", VerticalReferenceError
            )
            if label != self._source.vertical_reference and _vertical(label) != self._vertical:
                raise VerticalReferenceError(
                    f"Point {point.id!r} has a different vertical reference."
                )
        if (
            self._source.external_dem is None
            and point.residual_height_m is not None
            and math.isfinite(point.residual_height_m)
        ):
            raise VerticalReferenceError(
                f"Point {point.id!r} has residual_height_m but source.external_dem is missing."
            )
