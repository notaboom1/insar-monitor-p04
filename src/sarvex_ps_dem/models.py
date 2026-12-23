"""Public, GUI-independent types. All height fields and grid distances are metres."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


class DemError(Exception):
    """Base class for errors raised by this package."""


class DemInputError(DemError, ValueError):
    """Invalid parameters or ambiguous input records."""


class CrsError(DemInputError):
    """Invalid or unsupported horizontal reference or transformation."""


class VerticalReferenceError(DemInputError):
    """Missing or incompatible height references."""


class InsufficientSupportError(DemError):
    """Not enough observations or unsuitable spatial geometry."""


class ResourceLimitError(DemError):
    """A configured memory or grid bound would be exceeded."""


class BuildCancelled(DemError):
    """Cooperative cancellation before publication."""


class DemIOError(DemError):
    """Could not stage, write or publish a result."""


@dataclass(frozen=True, slots=True)
class PSPoint:
    """Use X=easting/longitude and Y=northing/latitude. None is a missing value."""

    id: str | int
    x: float | None
    y: float | None
    height_m: float | None
    coherence: float | None
    height_error_m: float | None = None
    residual_height_m: float | None = None
    ground_confirmed: bool | None = None
    vertical_reference: str | None = None
    crs: str | None = None


@dataclass(frozen=True, slots=True)
class ExternalDEM:
    """Provenance of optional PS minus external DEM differences, never a height source."""

    source_id: str
    vertical_reference: str


@dataclass(frozen=True, slots=True)
class PointSource:
    """Common metadata for a homogeneous point stream."""

    source_id: str
    crs: str
    vertical_reference: str
    external_dem: ExternalDEM | None = None
    ground_selection: str | None = None


Method = Literal["nearest", "linear", "idw", "poly1", "poly2"]
Statistic = Literal["dominant_mode", "lowest_mode", "median"]
Mode = Literal["dem", "ground_candidates", "dtm"]


@dataclass(frozen=True, slots=True)
class DemConfig:
    """Settings for one output grid, its sampling and spatial support."""

    output_crs: str | None = None
    cell_size_m: float = 20.0
    origin_x_m: float = 0.0
    origin_y_m: float = 0.0
    # Optional, grid-aligned half-open extent: west, south, east, north.
    bounds: tuple[float, float, float, float] | None = None
    mode: Mode = "dem"
    statistic: Statistic | None = None
    min_coherence: float = 0.7
    max_height_error_m: float | None = None
    min_points_per_cell: int = 3
    bin_width_m: float = 1.0
    min_mode_count: int = 2
    min_mode_fraction: float = 0.1
    outlier_mad_factor: float | None = None
    outlier_floor_m: float = 0.5
    interpolation: Method = "linear"
    max_distance_m: float = 40.0
    max_edge_m: float = 60.0
    min_neighbors: int = 1
    idw_k: int = 8
    idw_power: float = 2.0
    memory_limit_mb: int = 512
    max_grid_cells: int = 25_000_000
    save_histograms: bool = False

    def __post_init__(self) -> None:
        if self.statistic is None:
            default = "lowest_mode" if self.mode == "ground_candidates" else "dominant_mode"
            object.__setattr__(self, "statistic", default)


@dataclass(frozen=True, slots=True)
class Progress:
    """Stage work units. fraction is a weighted overall estimate in [0, 1]."""

    stage: str
    completed: int
    total: int | None
    fraction: float


ProgressCallback = Callable[[Progress], None]
CancelCallback = Callable[[], bool]


@dataclass(frozen=True, slots=True)
class ResidualStats:
    """Population statistics across supported observations, all in metres."""

    count: int
    mean_m: float | None
    std_m: float | None
    rmse_m: float | None
    min_m: float | None
    max_m: float | None


@dataclass(frozen=True, slots=True)
class DemResult:
    """Paths point to a published, complete run."""

    surface_path: Path
    residuals_path: Path
    density_path: Path
    fit_residuals_path: Path
    support_path: Path
    report_path: Path
    histograms_path: Path | None
    width: int
    height: int
    sample_cells: int
    valid_cells: int
    point_residuals: ResidualStats
    fit_residuals: ResidualStats
