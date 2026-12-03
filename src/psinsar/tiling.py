"""Spatial tiles, checked overlap datums and durable mosaic orchestration.

An overlap identifies a relative gauge only. It is not independent evidence
that phase branches, atmospheric corrections or physical ground motion are
correct. Disconnected tile components never acquire a common datum merely
because their bounding boxes touch.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import hashlib
import json
from pathlib import Path
import tempfile
import time

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import lsqr

from . import __version__
from . import pipeline as _pipeline
from .io import (Result, RESULT_SCHEMA, export_result, json_safe, read_result,
                 validate_result, validate_result_metadata, write_json)
from .model import InputError, ProcessingCancelled, Stack
from .pipeline import PipelineConfig


@dataclass(frozen=True)
class TileConfig:
    tile_size_m: float = 2000.0
    halo_m: float = 400.0
    max_tile_points: int = 20000
    max_tiles: int = 4096
    max_split_depth: int = 32
    min_shared_points: int = 6
    max_overlap_residual_mm: float = 1.0
    max_overlap_velocity_residual_mm_year: float = 0.5
    max_overlap_phase_residual_rad: float = 0.25
    max_loop_residual_mm: float = 0.5
    max_loop_velocity_residual_mm_year: float = 0.25
    max_loop_phase_residual_rad: float = 0.1
    disconnected_policy: str = "separate"
    max_merge_memory_mb: int = 2048
    max_alignment_nodes: int = 32768
    max_overlap_edges: int = 131072

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict):
            raise InputError("Tile configuration must be a JSON object")
        try:
            result = cls(**value)
            result.validate()
            return result
        except (TypeError, ValueError) as exc:
            raise InputError(f"Invalid tile configuration: {exc}") from exc

    def validate(self):
        for name in ("max_tile_points", "max_tiles", "max_split_depth", "min_shared_points",
                     "max_merge_memory_mb", "max_alignment_nodes", "max_overlap_edges"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise InputError(f"{name} must be a positive integer")
        if self.max_tile_points < 3 or self.min_shared_points < 3:
            raise InputError("max_tile_points and min_shared_points must be at least 3")
        for name in ("tile_size_m", "halo_m", "max_overlap_residual_mm",
                     "max_overlap_velocity_residual_mm_year", "max_overlap_phase_residual_rad",
                     "max_loop_residual_mm", "max_loop_velocity_residual_mm_year",
                     "max_loop_phase_residual_rad"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value) or value < 0:
                raise InputError(f"{name} must be finite and nonnegative")
        if self.tile_size_m <= 0:
            raise InputError("tile_size_m must be positive")
        if self.disconnected_policy not in {"separate", "error"}:
            raise InputError("disconnected_policy must be 'separate' or 'error'")


@dataclass(frozen=True)
class _Tile:
    core_bbox_m: tuple[float, float, float, float]
    halo_bbox_m: tuple[float, float, float, float]
    core_point_count: int
    input_point_count: int


def _check_cancel(cancel):
    if cancel is not None and cancel():
        raise ProcessingCancelled("processing cancelled")


def _inside(xy, bounds):
    x0, y0, x1, y1 = bounds
    return ((xy[:, 0] >= x0) & (xy[:, 0] < x1)
            & (xy[:, 1] >= y0) & (xy[:, 1] < y1))


def _plan_tiles(stack, cfg, tc, cancel):
    """Partition cores completely; bound every halo without discarding points."""
    xy = stack.xy_m
    origin = np.min(xy, axis=0)
    relative = (xy - origin) / tc.tile_size_m
    if not np.all(np.isfinite(relative)) or np.max(relative) >= np.iinfo(np.int64).max:
        raise InputError("Coordinate extent is too large for the requested tile_size_m")
    cells = np.floor(relative).astype(np.int64)
    occupied = np.unique(cells, axis=0)
    if len(occupied) > tc.max_tiles:
        raise InputError("Occupied spatial tiles exceed max_tiles; increase tile_size_m or the explicit limit")
    bytes_per_point = stack.shape[1] * 8 * 18 + cfg.network_neighbors * 128
    point_limit = min(tc.max_tile_points, cfg.max_working_memory_mb * 1024 ** 2 // bytes_per_point)
    if point_limit < cfg.min_selected_points:
        raise InputError("The per-tile memory budget cannot hold min_selected_points")
    plan = []

    def partition(bounds, core, depth):
        _check_cancel(cancel)
        halo = (bounds[0] - tc.halo_m, bounds[1] - tc.halo_m,
                bounds[2] + tc.halo_m, bounds[3] + tc.halo_m)
        count = int(np.count_nonzero(_inside(xy, halo)))
        if count <= point_limit:
            if count < cfg.min_selected_points:
                raise InputError("A nonempty tile has fewer candidates than min_selected_points; increase tile size or halo")
            plan.append(_Tile(tuple(bounds), halo, len(core), count))
            if len(plan) > tc.max_tiles:
                raise InputError("Adaptive spatial splitting exceeds max_tiles")
            return
        if len(core) < 2 or depth >= tc.max_split_depth:
            raise InputError("Tile halo exceeds max_tile_points or memory budget even after splitting; reduce halo_m or raise the explicit budget")
        spread = np.ptp(xy[core], axis=0)
        axis = int(np.argmax(spread))
        coordinates = np.unique(xy[core, axis])
        if len(coordinates) < 2:
            raise InputError("Cannot split dense tile within the requested resource budget")
        middle = len(coordinates) // 2
        # The upper coordinate itself is an exact deterministic half-open
        # boundary; a floating midpoint may round onto the lower coordinate.
        cut = float(coordinates[middle])
        left, right = list(bounds), list(bounds)
        left[axis + 2], right[axis] = cut, cut
        mask = xy[core, axis] < cut
        partition(left, core[mask], depth + 1)
        partition(right, core[~mask], depth + 1)

    for cell in occupied:
        _check_cancel(cancel)
        core = np.flatnonzero(np.all(cells == cell, axis=1))
        low = origin + cell * tc.tile_size_m
        high = origin + (cell + 1) * tc.tile_size_m
        if not np.all(np.isfinite(high)) or np.any(high <= low):
            raise InputError("Tile boundaries are not representable at this coordinate scale")
        partition([float(low[0]), float(low[1]), float(high[0]), float(high[1])], core, 0)
    return sorted(plan, key=lambda item: item.core_bbox_m)


_POINT_FIELDS = (
    "xy_m", "lonlat_deg", "wrapped_phase_rad", "unwrapped_phase_rad", "topo_phase_per_m",
    "dem_phase_rad", "aps_phase_rad", "orbital_ramp_phase_rad", "selection_dem_error_m",
    "selection_coherence", "selection_p_values", "amplitude_dispersion", "displacement_mm",
    "velocity_mm_year", "velocity_std_mm_year", "dem_error_m", "dem_error_std_m",
    "residual_rms_rad", "temporal_coherence", "valid_observations", "fit_condition_number",
    "fit_ok", "fit_weights", "observation_weights",
    "fit_outlier_fraction", "fit_effective_observations", "aps_supported",
    "aps_temporal_support_count", "aps_spatial_support_count",
    "temporal_support_count", "spatial_support_count", "temporal_cycle_residual_rms_rad",
    "unresolved_reason",
)
_SOURCE_LOCAL_FIELDS = {
    "aps_phase_rad", "orbital_ramp_phase_rad", "selection_dem_error_m", "selection_p_values",
    "fit_weights", "observation_weights", "fit_outlier_fraction", "fit_effective_observations",
    "aps_supported", "aps_temporal_support_count", "aps_spatial_support_count",
    "temporal_support_count", "spatial_support_count", "temporal_cycle_residual_rms_rad",
    "unresolved_reason",
}
_REQUIRED = {
    "point_ids", "xy_m", "dates", "component_labels", "reference_point_ids",
    "displacement_mm", "velocity_mm_year", "topo_phase_per_m", "dem_error_m",
    "unwrapped_phase_rad", "fit_ok", "residual_rms_rad", "temporal_coherence",
    "selection_coherence", "velocity_std_mm_year", "dem_error_std_m",
}


class _Source:
    """Keep point descriptors in memory and read time-series slices on demand."""
    def __init__(self, value, index, memory_budget):
        self.value, self.index = value, index
        self.path = None if isinstance(value, Result) else Path(value)
        if self.path is None:
            validate_result(value)
            self.metadata = value.metadata
            self.specs = {key: (np.asarray(array).shape, np.asarray(array).dtype)
                          for key, array in value.arrays.items()}
        else:
            import h5py
            with h5py.File(self.path, "r") as handle:
                try:
                    self.metadata = json.loads(handle.attrs["manifest_json"])
                except (ValueError, KeyError) as exc:
                    raise InputError("Tile result has no valid manifest") from exc
                if self.metadata.get("schema") != RESULT_SCHEMA:
                    raise InputError("Tile result uses an unsupported schema")
                self.specs = {key: (handle[key].shape, handle[key].dtype) for key in handle}
        missing = _REQUIRED - self.specs.keys()
        if missing:
            raise InputError(f"Tile result is missing datasets: {', '.join(sorted(missing))}")
        n = self.specs["point_ids"][0]
        if len(n) != 1 or n[0] == 0 or self.specs["point_ids"][1].kind not in "iu":
            raise InputError("Tile point_ids must be a nonempty integer vector")
        self.n = n[0]
        date_shape = self.specs["dates"][0]
        if len(date_shape) != 1 or date_shape[0] < 2:
            raise InputError("Tile dates must be a vector of at least two acquisitions")
        self.t = date_shape[0]
        validate_result_metadata(self.metadata, epoch_count=self.t)
        if self.n * 192 > memory_budget:
            raise InputError("Tile descriptors exceed max_merge_memory_mb")
        original_ids = self.read("point_ids")
        if original_ids.dtype.kind == "u" and np.any(original_ids > np.iinfo(np.int64).max):
            raise InputError("Tile point IDs must fit signed 64-bit integers without loss")
        self.ids = original_ids.astype(np.int64)
        self.labels = self.read("component_labels")
        if (len(np.unique(self.ids)) != self.n or self.labels.shape != (self.n,)
                or self.labels.dtype.kind not in "iu" or np.any(self.labels < 0)):
            raise InputError("Tile IDs must be unique and component labels must be an integer vector")
        self.reference_ids = self.read("reference_point_ids")
        if (self.reference_ids.shape != (self.n,) or self.reference_ids.dtype.kind not in "iu"
                or (self.reference_ids.dtype.kind == "u"
                    and np.any(self.reference_ids > np.iinfo(np.int64).max))):
            raise InputError("Tile reference IDs must fit signed 64-bit integers without loss")
        self.reference_ids = self.reference_ids.astype(np.int64)
        declared_references = self.metadata["reference_point_ids"]
        if set(declared_references) != {str(int(label)) for label in np.unique(self.labels)}:
            raise InputError("Tile reference metadata must describe exactly its component labels")
        for label in np.unique(self.labels):
            members = self.labels == label
            references = np.unique(self.reference_ids[members])
            if len(references) != 1 or not np.any(self.ids[members] == references[0]):
                raise InputError("Each tile component must use one reference ID belonging to that component")
            if declared_references[str(int(label))] != str(int(references[0])):
                raise InputError("Tile reference metadata disagrees with component reference IDs")
        if self.specs["xy_m"][0] != (self.n, 2):
            raise InputError("Tile xy_m must have shape (point_count, 2)")
        for key in ("displacement_mm", "topo_phase_per_m", "unwrapped_phase_rad"):
            if self.specs[key][0] != (self.n, self.t):
                raise InputError(f"Tile {key} has incompatible dimensions")
        for key in ("reference_point_ids", "velocity_mm_year", "dem_error_m", "fit_ok",
                    "residual_rms_rad", "temporal_coherence", "selection_coherence",
                    "velocity_std_mm_year", "dem_error_std_m"):
            if self.specs[key][0] != (self.n,):
                raise InputError(f"Tile {key} must be a point vector")
        self.dates = self.read("dates").astype("datetime64[D]")
        if np.any(np.isnat(self.dates)) or np.any(np.diff(self.dates).astype(int) <= 0):
            raise InputError("Tile dates must be finite, unique and sorted")
        validate_result_metadata(self.metadata, epoch_count=self.t, dates=self.dates)
        if self.specs["fit_ok"][1].kind != "b":
            raise InputError("Tile fit_ok must be stored as a boolean mask")
        self._validate_streamed_arrays(memory_budget)
        self.fit_ok = self.read("fit_ok")
        self.coherence = np.nan_to_num(self.read("temporal_coherence"), nan=-np.inf)
        self.selection = np.nan_to_num(self.read("selection_coherence"), nan=-np.inf)
        self.rms = np.nan_to_num(self.read("residual_rms_rad"), nan=np.inf)
        xy = self.read("xy_m")
        if xy.dtype.kind not in "fiu" or not np.all(np.isfinite(xy)) or len(np.unique(xy, axis=0)) != self.n:
            raise InputError("Tile coordinates must be finite")
        self.bounds = np.r_[np.min(xy, axis=0), np.max(xy, axis=0)]
        self.node_labels = np.unique(self.labels)
        self.nodes = {}

    def _validate_streamed_arrays(self, memory_budget):
        """Check point/time products in bounded row slices before merge admission."""
        n, t = self.n, self.t
        point_vectors = {key for key, (shape, _) in self.specs.items()
                         if key in _POINT_FIELDS and key not in {"xy_m", "lonlat_deg"}
                         and key not in {"wrapped_phase_rad", "unwrapped_phase_rad", "topo_phase_per_m",
                                         "dem_phase_rad", "aps_phase_rad", "orbital_ramp_phase_rad",
                                         "displacement_mm", "temporal_support_count", "spatial_support_count",
                                         "fit_weights", "observation_weights", "aps_supported",
                                         "aps_temporal_support_count", "aps_spatial_support_count",
                                         "unresolved_reason"}}
        time_matrices = {key for key in self.specs if key in {
            "wrapped_phase_rad", "unwrapped_phase_rad", "topo_phase_per_m", "dem_phase_rad",
            "aps_phase_rad", "orbital_ramp_phase_rad", "displacement_mm", "fit_weights", "observation_weights",
            "aps_supported", "aps_temporal_support_count", "aps_spatial_support_count",
            "temporal_support_count", "spatial_support_count", "unresolved_reason"}}
        for key in point_vectors:
            if self.specs[key][0] != (n,):
                raise InputError(f"Tile {key} must be a point vector")
        for key in time_matrices:
            if self.specs[key][0] != (n, t):
                raise InputError(f"Tile {key} must have shape (point_count, epoch_count)")
        if "lonlat_deg" in self.specs and self.specs["lonlat_deg"][0] != (n, 2):
            raise InputError("Tile lonlat_deg must have shape (point_count, 2)")
        numeric = {"xy_m", "lonlat_deg", "displacement_mm", "velocity_mm_year", "topo_phase_per_m", "dem_error_m",
                   "unwrapped_phase_rad", "residual_rms_rad", "temporal_coherence", "selection_coherence",
                   "velocity_std_mm_year", "dem_error_std_m"} | (point_vectors - {
                       "fit_ok", "unresolved_reason"}) | (time_matrices - {"aps_supported"})
        for key in numeric:
            if key not in self.specs:
                continue
            if self.specs[key][1].kind not in "fiu":
                raise InputError(f"Tile {key} must contain real numeric values")
            row_width = max(1, self.specs[key][0][1] if len(self.specs[key][0]) == 2 else 1)
            rows_per_chunk = max(1, min(n, memory_budget // max(8, row_width * 8)))
            for start in range(0, n, rows_per_chunk):
                block = self.read(key, slice(start, min(n, start + rows_per_chunk)))
                if np.isinf(block).any():
                    raise InputError(f"Tile {key} contains infinity; use NaN for missing data")
                if key == "lonlat_deg" and (
                        not np.all(np.isfinite(block)) or np.any(np.abs(block[:, 0]) > 180)
                        or np.any(np.abs(block[:, 1]) > 90)):
                    raise InputError("Tile lonlat_deg must contain finite WGS84 longitude and latitude")
        fit_chunk = max(1, min(n, memory_budget // 16))
        for start in range(0, n, fit_chunk):
            stop = min(n, start + fit_chunk)
            fit_ok = self.read("fit_ok", slice(start, stop))
            velocity = self.read("velocity_mm_year", slice(start, stop))
            if np.any(fit_ok & ~np.isfinite(velocity)):
                raise InputError("Tile successful fit masks require finite velocities")
        reference_epoch = int(self.metadata["reference_epoch"])
        rows_per_chunk = max(1, min(n, memory_budget // max(8, t * 8)))
        for start in range(0, n, rows_per_chunk):
            block = self.read("displacement_mm", slice(start, min(n, start + rows_per_chunk)))
            at_reference = block[:, reference_epoch]
            if np.any(np.isfinite(at_reference) & (np.abs(at_reference) > 1e-6)):
                raise InputError("Tile displacement must be zero or missing at the reference epoch")
        reference_rows = np.flatnonzero(np.isin(self.ids, np.unique(self.reference_ids)))
        if len(reference_rows) != len(np.unique(self.reference_ids)):
            raise InputError("Tile component reference IDs are not uniquely present")
        ref_displacement = self.read("displacement_mm", reference_rows)
        ref_velocity = self.read("velocity_mm_year", reference_rows)
        if (np.any(np.isfinite(ref_displacement) & (np.abs(ref_displacement) > 1e-6))
                or np.any(np.isfinite(ref_velocity) & (np.abs(ref_velocity) > 1e-6))):
            raise InputError("Tile component reference values must remain zero or missing")

    def read(self, key, rows=None):
        if self.path is None:
            data = np.asarray(self.value.arrays[key])
            return data.copy() if rows is None else data[rows]
        import h5py
        with h5py.File(self.path, "r") as handle:
            if rows is None:
                return handle[key][...]
            if isinstance(rows, slice):
                return handle[key][rows]
            rows = np.asarray(rows, dtype=np.int64)
            if len(rows) == 0:
                return np.empty((0,) + handle[key].shape[1:], dtype=handle[key].dtype)
            order = np.argsort(rows)
            return handle[key][rows[order]][np.argsort(order)]

    def channels(self, rows):
        d = self.read("displacement_mm", rows)
        v = self.read("velocity_mm_year", rows)
        g = self.read("topo_phase_per_m", rows)
        h = (self.read("dem_phase_rad", rows) if "dem_phase_rad" in self.specs
             else g * self.read("dem_error_m", rows)[:, None])
        p = self.read("unwrapped_phase_rad", rows)
        return np.column_stack([d, v, h, p])


def _median_and_scatter(delta, minimum):
    finite = np.isfinite(delta)
    support = np.sum(finite, axis=0)
    if np.any(support < minimum):
        return None
    median = np.nanmedian(np.where(finite, delta, np.nan), axis=0)
    # A 90th-percentile residual is deliberately reported alongside robust
    # offsets: a median alone could hide inconsistent shared points.
    residual = np.nanquantile(np.abs(delta - median), .9, axis=0)
    return median, residual, support


def _limits(tc, t, *, loop=False):
    prefix = "max_loop" if loop else "max_overlap"
    return np.r_[np.full(t, getattr(tc, prefix + "_residual_mm")),
                 getattr(tc, prefix + "_velocity_residual_mm_year"),
                 np.full(2 * t, getattr(tc, prefix + "_phase_residual_rad"))]


def _memory_check(required, tc, label):
    limit = tc.max_merge_memory_mb * 1024 ** 2
    if required > limit:
        raise InputError(f"{label} estimates {int(np.ceil(required / 1024 ** 2))} MiB, exceeding max_merge_memory_mb={tc.max_merge_memory_mb}")


def _solve_graph(node_count, edges, channels, tc, cancel):
    """Weighted sparse gauge solve; fail on incompatible overlap loops."""
    if edges:
        a = np.array([e["a"] for e in edges], dtype=np.int64)
        b = np.array([e["b"] for e in edges], dtype=np.int64)
        adjacency = sparse.coo_matrix((np.ones(2 * len(edges)), (np.r_[a, b], np.r_[b, a])),
                                      shape=(node_count, node_count)).tocsr()
        count, labels = sparse.csgraph.connected_components(adjacency, directed=False)
    else:
        count, labels = node_count, np.arange(node_count, dtype=np.int64)
    if count > 1 and tc.disconnected_policy == "error":
        raise InputError(f"Overlap graph has {count} disconnected datums; no supported common reference exists")
    offsets = np.zeros((node_count, channels), dtype=float)
    worst = np.zeros(channels, dtype=float)
    for label in range(count):
        _check_cancel(cancel)
        members = np.flatnonzero(labels == label)
        if len(members) < 2:
            continue
        used = [e for e in edges if labels[e["a"]] == label]
        local = {int(node): i for i, node in enumerate(members)}
        # Fix the first node's gauge. The final reported datum is chosen from
        # actual retained points after correlated duplicate removal.
        rows, cols, values = [], [], []
        weights = np.sqrt(np.array([e["minimum_support"] for e in used], dtype=float))
        for row, edge in enumerate(used):
            for node, sign in ((edge["a"], 1.0), (edge["b"], -1.0)):
                column = local[node] - 1
                if column >= 0:
                    rows.append(row); cols.append(column); values.append(sign * weights[row])
        incidence = sparse.coo_matrix((values, (rows, cols)), shape=(len(used), len(members) - 1)).tocsr()
        targets = np.array([edge["offset"] for edge in used])
        for channel in range(channels):
            _check_cancel(cancel)
            solution = lsqr(incidence, targets[:, channel] * weights,
                            atol=1e-12, btol=1e-12, iter_lim=max(100, 4 * len(members)))
            if solution[1] not in {0, 1, 2, 4, 5}:
                raise InputError("Overlap datum solve did not converge within its bounded iteration limit")
            offsets[members[1:], channel] = solution[0]
        for edge in used:
            residual = np.abs(offsets[edge["a"]] - offsets[edge["b"]] - edge["offset"])
            worst = np.maximum(worst, residual)
            edge["closure_residual"] = residual
    t = (channels - 1) // 3
    if np.any(worst > _limits(tc, t, loop=True) + 1e-10):
        raise InputError("Inconsistent overlap loop: fitted datum offsets exceed configured closure residual limits")
    return labels, offsets, worst


def merge_tile_results(results, *, tile_config=None, reference_point_id=None,
                       max_geometry_model_error_rad=0.05, progress=None, cancel=None) -> Result:
    """Align existing tile Results or HDF5 paths using common selected IDs.

    This public operation is also useful for independent mosaic validation.
    HDF5 sources are read sequentially; their full time series are not all
    loaded at once. The output is in memory and has an explicit memory guard.
    All sources must represent the same acquisition stack and phase sign.
    """
    tc = tile_config or TileConfig()
    tc.validate()
    if not results or len(results) > tc.max_tiles:
        raise InputError("merge_tile_results requires 1..max_tiles tile results")
    if reference_point_id is not None and (isinstance(reference_point_id, bool)
            or not isinstance(reference_point_id, (int, np.integer))):
        raise InputError("reference_point_id must be an integer or null")
    if not np.isfinite(max_geometry_model_error_rad) or max_geometry_model_error_rad < 0:
        raise InputError("max_geometry_model_error_rad must be finite and nonnegative")
    sources, nodes, descriptor_bytes = [], [], 0
    for index, value in enumerate(results):
        _check_cancel(cancel)
        source = _Source(value, index, tc.max_merge_memory_mb * 1024 ** 2)
        sources.append(source)
        descriptor_bytes += source.n * 192
        _memory_check(descriptor_bytes, tc, "Tile descriptors")
        for local_label in source.node_labels:
            source.nodes[int(local_label)] = len(nodes)
            nodes.append((index, int(local_label)))
            if len(nodes) > tc.max_alignment_nodes:
                raise InputError("Tile components exceed max_alignment_nodes")
    first, t = sources[0], sources[0].t
    reference_epoch = first.metadata.get("reference_epoch")
    wavelength = first.metadata.get("wavelength_m")
    if (not isinstance(reference_epoch, int) or not 0 <= reference_epoch < t
            or not isinstance(wavelength, (int, float)) or not np.isfinite(wavelength) or wavelength <= 0
            or first.metadata.get("phase_convention") != "secondary_minus_reference"):
        raise InputError("Tile manifest needs a valid reference_epoch, wavelength_m and canonical phase_convention")
    semantic_fields = ("reference_date", "phase_convention", "wavelength_m", "los_positive",
                       "displacement_units", "velocity_units", "year_days", "coordinates_units",
                       "coordinate_frame", "coordinate_reference", "grid_id", "geometry_id")
    for source in sources[1:]:
        if (not np.array_equal(source.dates, first.dates)
                or source.metadata.get("reference_epoch") != reference_epoch
                or any(source.metadata.get(key) != first.metadata.get(key) for key in semantic_fields)):
            raise InputError("Tiles do not share date, reference, wavelength, unit, sign, coordinate and phase contracts")
    parent_hashes = []
    engine_hashes = []
    provenance_identity_fields = ("scene_ids", "acquisition_ids", "mission", "platform", "relative_orbit",
                                  "orbit_direction", "polarization", "swaths", "bursts", "crs",
                                  "coordinate_frame", "coordinate_reference", "dem_sha256")
    first_provenance = first.metadata.get("input_provenance")
    for source in sources:
        provenance = source.metadata.get("input_provenance", {})
        if not isinstance(provenance, dict):
            raise InputError("Tile input provenance must be an object")
        parent_hashes.append(provenance.get("tiled_parent_input_sha256"))
        engine_hashes.append(source.metadata.get("engine_sha256"))
        for key in provenance_identity_fields:
            present = [key in item for item in (first_provenance or {}, provenance)]
            if any(present) and (not all(present) or (first_provenance or {}).get(key) != provenance.get(key)):
                raise InputError(f"Tile provenance disagrees on observation or geometry identity: {key}")
    if any(value is not None for value in parent_hashes) and (
            any(value is None for value in parent_hashes) or len(set(parent_hashes)) != 1):
        raise InputError("Tile provenance is incomplete or identifies different parent input stacks")
    if any(value is not None for value in engine_hashes) and (
            any(value is None for value in engine_hashes) or len(set(engine_hashes)) != 1):
        raise InputError("Tiles do not share one complete engine source fingerprint")
    consensus_fields = sorted({key for source in sources for key in source.specs
                               if key.startswith("temporal_consensus_")})
    candidates = list(_POINT_FIELDS) + consensus_fields
    common_fields = [key for key in candidates if all(key in source.specs for source in sources)]
    omitted_fields = [key for key in candidates if any(key in source.specs for source in sources)
                      and key not in common_fields]
    shared_pairs = None
    has_link_mask = "temporal_consensus_rejected_link_mask" in common_fields
    if has_link_mask or all("temporal_link_pairs" in source.specs for source in sources):
        for source in sources:
            if "temporal_link_pairs" not in source.specs:
                raise InputError("Temporal consensus link masks require temporal_link_pairs in every tile")
            pairs = source.read("temporal_link_pairs")
            if (pairs.ndim != 2 or pairs.shape[1] != 2 or pairs.dtype.kind not in "iu"
                    or np.any(pairs < 0) or np.any(pairs >= t)
                    or np.any(pairs[:, 0] == pairs[:, 1])
                    or len(np.unique(np.sort(pairs, axis=1), axis=0)) != len(pairs)):
                raise InputError("Tile temporal_link_pairs must be unique non-self acquisition index pairs")
            if shared_pairs is None:
                shared_pairs = pairs.copy()
            elif not np.array_equal(pairs, shared_pairs):
                raise InputError("Tiles have different temporal_link_pairs; link-indexed diagnostics cannot share one mosaic axis")
            if has_link_mask and source.specs["temporal_consensus_rejected_link_mask"][0] != (source.n, len(pairs)):
                raise InputError("Temporal consensus rejected-link mask must be points x temporal links, not points x dates")
    for key in common_fields:
        shape, dtype = first.specs[key]
        if shape[:1] != (first.n,) or any(source.specs[key][0] != (source.n,) + shape[1:]
                                              for source in sources):
            raise InputError(f"Tile point field {key} has incompatible dimensions")
        if dtype.kind not in "biufc":
            raise InputError(f"Tile point field {key} must be numeric")
    ids = np.concatenate([source.ids for source in sources])
    source_numbers = np.concatenate([np.full(source.n, source.index, dtype=np.int64) for source in sources])
    source_rows = np.concatenate([np.arange(source.n) for source in sources])
    node_numbers = np.concatenate([np.array([source.nodes[int(label)] for label in source.labels]) for source in sources])
    # Deterministic quality ordering; no averaging of correlated duplicate
    # samples and no artificial 1/sqrt(number_of_tiles) uncertainty reduction.
    order = np.lexsort((source_rows, source_numbers, np.concatenate([s.rms for s in sources]),
                        -np.concatenate([s.selection for s in sources]),
                        -np.concatenate([s.coherence for s in sources]),
                        -np.concatenate([s.fit_ok.astype(int) for s in sources]), ids))
    unique_ids, start, duplicate_count = np.unique(ids[order], return_index=True, return_counts=True)
    # Enumerate only pairs that actually share an ID. Geographic proximity is
    # neither necessary evidence of identity nor sufficient datum support.
    # This also catches an incorrectly reused ID with disjoint coordinates.
    pair_candidates = set()
    for begin, count in zip(start[duplicate_count > 1], duplicate_count[duplicate_count > 1]):
        _check_cancel(cancel)
        sharing = np.sort(source_numbers[order[begin:begin + count]])
        if len(sharing) * (len(sharing) - 1) // 2 > tc.max_overlap_edges:
            raise InputError("Candidate overlap pairs exceed max_overlap_edges")
        for i, a in enumerate(sharing):
            for b in sharing[i + 1:]:
                pair_candidates.add((int(a), int(b)))
                if len(pair_candidates) > tc.max_overlap_edges:
                    raise InputError("Candidate overlap pairs exceed max_overlap_edges")
    chosen = order[start]
    chosen_sources, chosen_rows, chosen_nodes = source_numbers[chosen], source_rows[chosen], node_numbers[chosen]
    n = len(unique_ids)
    row_bytes = sum(int(np.prod(first.specs[key][0][1:], dtype=np.int64)) * first.specs[key][1].itemsize
                    for key in common_fields)
    largest_tile_bytes = max(source.n for source in sources) * (t * 8 * 9 + 256)
    # Includes temporary aligned channels, sort descriptors, output fields,
    # sparse graph vectors and one pair of time-series reads.
    base_memory = (descriptor_bytes + n * (row_bytes + t * 8 * 8 + 192) + 2 * largest_tile_bytes
                   + len(nodes) * (3 * t + 1) * 24 + len(pair_candidates) * 160)
    _memory_check(base_memory, tc, "Merged result working set")
    del ids, source_numbers, source_rows, node_numbers, order
    if reference_point_id is not None and not np.any(unique_ids == reference_point_id):
        raise InputError("Requested reference_point_id was not selected in any tile; datum will not be silently replaced")
    edges, rejected = [], []
    comparison_limits = _limits(tc, t)

    def reject(record):
        rejected.append(record)
        if len(edges) + len(rejected) > tc.max_overlap_edges:
            raise InputError("Accepted and rejected overlap candidates exceed max_overlap_edges")
        _memory_check(base_memory + (len(edges) + len(rejected)) * ((3 * t + 1) * 40 + 512),
                      tc, "Overlap graph working set")

    for ia, a in enumerate(sources):
        _check_cancel(cancel)
        for ib in sorted(b for left, b in pair_candidates if left == ia):
            b = sources[ib]
            _check_cancel(cancel)
            shared, ra, rb = np.intersect1d(a.ids, b.ids, assume_unique=True, return_indices=True)
            if not len(shared):
                continue
            if not np.allclose(a.read("xy_m", ra), b.read("xy_m", rb), atol=1e-6, rtol=0):
                raise InputError("A common point ID has different coordinates in different tiles")
            if not np.allclose(a.read("topo_phase_per_m", ra), b.read("topo_phase_per_m", rb), atol=1e-12, rtol=1e-10):
                raise InputError("A common point ID has different topographic sensitivity in different tiles")
            pairs = np.column_stack([a.labels[ra], b.labels[rb]])
            for pair in np.unique(pairs, axis=0):
                mask = np.all(pairs == pair, axis=1) & a.fit_ok[ra] & b.fit_ok[rb]
                na, nb = a.nodes[int(pair[0])], b.nodes[int(pair[1])]
                count = int(np.count_nonzero(mask))
                record = {"a": na, "b": nb, "shared_fit_points": count}
                if count < tc.min_shared_points:
                    reject({**record, "reason": "insufficient_shared_points"})
                    continue
                delta = a.channels(ra[mask]) - b.channels(rb[mask])
                estimate = _median_and_scatter(delta, tc.min_shared_points)
                if estimate is None:
                    reject({**record, "reason": "insufficient_common_epoch_support"})
                    continue
                offset, scatter, support = estimate
                if np.any(scatter > comparison_limits + 1e-10):
                    reject({**record, "reason": "inconsistent_shared_points",
                                     "max_displacement_residual_mm": float(np.max(scatter[:t])),
                                     "velocity_residual_mm_year": float(scatter[t]),
                                     "max_phase_residual_rad": float(np.max(scatter[t + 1:]))})
                    continue
                edges.append({**record, "offset": offset, "scatter": scatter,
                              "minimum_support": int(np.min(support))})
                if len(edges) + len(rejected) > tc.max_overlap_edges:
                    raise InputError("Overlap graph exceeds max_overlap_edges")
                _memory_check(base_memory + (len(edges) + len(rejected)) * ((3 * t + 1) * 40 + 512),
                              tc, "Overlap graph working set")
        if progress:
            progress("overlap_graph", (ia + 1) / len(sources))
    labels, offsets, closure = _solve_graph(len(nodes), edges, 3 * t + 1, tc, cancel)
    output_labels = labels[chosen_nodes]
    present = np.unique(output_labels)
    remap = {int(label): i for i, label in enumerate(present)}
    output_labels = np.array([remap[int(label)] for label in output_labels], dtype=np.int64)
    arrays = {key: np.empty((n,) + first.specs[key][0][1:], dtype=first.specs[key][1]) for key in common_fields}
    aligned = np.empty((n, 3 * t + 1), dtype=float)
    for source in sources:
        _check_cancel(cancel)
        destinations = np.flatnonzero(chosen_sources == source.index)
        rows = chosen_rows[destinations]
        for key in common_fields:
            arrays[key][destinations] = source.read(key, rows)
        aligned[destinations] = source.channels(rows) - offsets[chosen_nodes[destinations]]
    local_std_velocity = arrays["velocity_std_mm_year"].copy()
    local_std_height = arrays["dem_error_std_m"].copy()
    arrays["source_reference_point_ids"] = np.empty(n, dtype=np.int64)
    arrays["source_component_labels"] = np.empty(n, dtype=np.int64)
    for source in sources:
        positions = np.flatnonzero(chosen_sources == source.index)
        rows = chosen_rows[positions]
        arrays["source_reference_point_ids"][positions] = source.read("reference_point_ids", rows)
        arrays["source_component_labels"][positions] = source.labels[rows]
    references, final_reference_ids = {}, np.empty(n, dtype=np.int64)
    for label in range(len(present)):
        _check_cancel(cancel)
        members = np.flatnonzero(output_labels == label)
        requested = members[unique_ids[members] == reference_point_id] if reference_point_id is not None else []
        valid = arrays["fit_ok"][members].astype(bool) & np.all(np.isfinite(aligned[members]), axis=1)
        candidates = members[valid]
        if len(requested):
            anchor = int(requested[0])
            if anchor not in candidates:
                raise InputError("Requested reference_point_id has no complete valid time series for the merged datum")
        elif not len(candidates):
            raise InputError("A disconnected mosaic component has no complete valid time series to define its datum")
        else:
            ranking = np.lexsort((unique_ids[candidates], arrays["residual_rms_rad"][candidates],
                                  -arrays["selection_coherence"][candidates], -arrays["temporal_coherence"][candidates]))
            anchor = int(candidates[ranking[0]])
        aligned[members] -= aligned[anchor].copy()
        references[str(label)] = str(int(unique_ids[anchor]))
        final_reference_ids[members] = unique_ids[anchor]
    g = arrays["topo_phase_per_m"]
    dem_phase = aligned[:, t + 1:2 * t + 1]
    norms = np.sum(g * g, axis=1)
    height = np.divide(np.sum(g * dem_phase, axis=1), norms, out=np.zeros(n), where=norms > 1e-18)
    error = np.max(np.abs(dem_phase - g * height[:, None]), axis=1)
    if np.any(error > max_geometry_model_error_rad + 1e-10):
        raise InputError("Merged DEM reference geometry is not sufficiently proportional; a common scalar height cannot represent the aligned DEM phase")
    arrays.update(point_ids=unique_ids, dates=first.dates, component_labels=output_labels,
                  reference_point_ids=final_reference_ids, source_tile_index=chosen_sources,
                  duplicate_count=duplicate_count.astype(np.int64), dem_error_m=height,
                  dem_phase_rad=dem_phase.copy(), displacement_mm=aligned[:, :t].copy(),
                  velocity_mm_year=aligned[:, t].copy(), unwrapped_phase_rad=aligned[:, 2 * t + 1:].copy(),
                  source_velocity_std_mm_year=local_std_velocity, source_dem_error_std_m=local_std_height,
                  velocity_std_mm_year=np.full(n, np.nan), dem_error_std_m=np.full(n, np.nan),
                  alignment_node_tile_index=np.array([node[0] for node in nodes], dtype=np.int64),
                  alignment_node_component_label=np.array([node[1] for node in nodes], dtype=np.int64),
                  alignment_node_graph_component=labels,
                  alignment_node_displacement_offset_mm=offsets[:, :t].copy(),
                  alignment_node_velocity_offset_mm_year=offsets[:, t].copy(),
                  alignment_node_dem_phase_offset_rad=offsets[:, t + 1:2 * t + 1].copy(),
                  alignment_node_unwrapped_phase_offset_rad=offsets[:, 2 * t + 1:].copy())
    # These source-model quantities do not become common-datum products merely
    # because the motion time series was aligned.
    source_local_fields = sorted(_SOURCE_LOCAL_FIELDS | set(consensus_fields))
    for key in source_local_fields:
        if key in arrays:
            arrays["source_" + key] = arrays.pop(key)
    if shared_pairs is not None:
        arrays["source_temporal_link_pairs"] = shared_pairs
    local_metadata = []
    for source in sources:
        diagnostic = source.metadata.get("unwrapping", {})
        if not isinstance(diagnostic, dict):
            diagnostic = {}
        units = diagnostic.get("support_units", {})
        if not isinstance(units, dict):
            units = {}
        local_metadata.append({"source_tile_index": source.index,
            "algorithm": diagnostic.get("algorithm"), "temporal_cycle_policy": diagnostic.get("temporal_cycle_policy"),
            "support_units": {"source_" + name: units[name] for name in source_local_fields
                              if name in common_fields and name in units},
            "unresolved_reason_codes": diagnostic.get("unresolved_reason_codes", {}),
            "temporal_consensus_reason_codes": diagnostic.get("temporal_consensus_reason_codes", {})})
    edge_reports = [{"nodes": [edge["a"], edge["b"]],
                     "shared_fit_points": edge["shared_fit_points"],
                     "minimum_epoch_support": edge["minimum_support"],
                     "max_displacement_residual_mm": float(np.max(edge["scatter"][:t])),
                     "velocity_residual_mm_year": float(edge["scatter"][t]),
                     "max_phase_residual_rad": float(np.max(edge["scatter"][t + 1:])),
                     "max_closure_residual_mm": float(np.max(edge.get("closure_residual", np.zeros(3 * t + 1))[:t]))}
                    for edge in edges]
    metadata = {"engine": "psinsar", "engine_version": __version__, "processing_status": "COMPLETED",
        "scientific_status": "NOT_INDEPENDENTLY_VALIDATED", "stamps_parity": "NOT_ESTABLISHED",
        "quality_status": "REVIEW_REQUIRED", "selected_point_count": n, "epoch_count": t,
        "reference_epoch": reference_epoch, "reference_date": str(first.dates[reference_epoch]),
        "phase_convention": first.metadata["phase_convention"], "wavelength_m": wavelength,
        "los_positive": "towards_satellite", "displacement_units": "mm", "velocity_units": "mm/year",
        "year_days": 365.25, "coordinates_units": "m", "reference_point_ids": references,
        "reference_kind": "user_selected_in_its_component" if reference_point_id is not None else "internal_computational_datum_per_component",
        "reference_ground_stability_verified": False,
        "tiling": {"method": "shared_selected_ids_robust_offsets_sparse_graph_v1", "configuration": asdict(tc),
                   "tile_count": len(sources), "alignment_node_count": len(nodes), "accepted_overlap_count": len(edges),
                   "rejected_overlap_count": len(rejected), "graph_component_count": int(len(np.unique(labels))),
                   "output_component_count": len(present), "input_tile_observation_count": int(sum(s.n for s in sources)),
                   "graph_component_to_output_component": {str(label): remap.get(int(label)) for label in np.unique(labels)},
                   "duplicate_observation_count": int(np.sum(duplicate_count - 1)),
                   "overlap_edges": edge_reports, "rejected_overlaps": rejected,
                   "max_loop_displacement_residual_mm": float(np.max(closure[:t])),
                   "max_loop_velocity_residual_mm_year": float(closure[t]),
                   "max_loop_phase_residual_rad": float(np.max(closure[t + 1:])),
                   "max_dem_projection_error_rad": float(np.max(error)),
                   "estimated_merge_working_set_mb": int(np.ceil(base_memory / 1024 ** 2)),
                   "duplicate_rule": "fit_ok, temporal_coherence, selection_coherence, lowest residual, source tile index",
                   "overlap_is_independent_physical_validation": False,
                   "selection_fdr_scope": "individual tiles only; overlapping tile tests do not establish global FDR",
                   "quality_metrics_scope": "chosen source tile; coherence, residual and fit diagnostics are not recomputed after changing the datum",
                   "source_local_diagnostic_metadata": local_metadata,
                   "source_local_fields_omitted": {key: "not present in every tile" for key in omitted_fields},
                   "source_temporal_link_axis": "source_temporal_link_pairs rows, not acquisition dates" if shared_pairs is not None else None,
                   "uncertainty_scope": "source_*_std fields retain one tile's conditional formal uncertainty; common-datum uncertainty is not propagated and canonical std fields are NaN"},
        "limitations": ["Overlap alignment estimates a relative gauge, not independent physical or StaMPS validation.",
            "Disconnected overlap components retain separate datums, even when bounding boxes touch.",
            "Correlated duplicate estimates are selected, not averaged; mosaic uncertainty is not established.",
            "Spatial phase ambiguities and tile-specific atmosphere may survive apparently consistent overlap checks.",
            "Local selection p-values and FDR are not global mosaic discovery probabilities."]}
    if progress:
        progress("overlap_merge", 1.0)
    _check_cancel(cancel)
    result = Result(arrays=arrays, metadata=json_safe(metadata))
    validate_result(result)
    return result


_ARTIFACTS = {"result_h5": "result.h5", "csv": "points.csv", "geojson": "points.geojson", "quality_json": "quality.json"}


def _validate_artifacts(root, records):
    if (not isinstance(records, dict) or not {"result_h5", "csv", "quality_json"}.issubset(records)
            or set(records) - set(_ARTIFACTS)):
        raise InputError("Completed tiled artifact inventory is missing or modified")
    paths = {}
    for key, record in records.items():
        path = _pipeline._checked_record_path(root, record, _ARTIFACTS[key], f"Tiled artifact {key}")
        if not path.is_file() or _pipeline._sha_file(path) != record["sha256"]:
            raise InputError(f"Completed tiled artifact {key} is missing or modified")
        paths[key] = str(path.resolve())
    return paths


def _validate_tile_record(root, number, record):
    if not isinstance(record, dict) or record.get("directory") != f"tiles/tile_{number:05d}":
        raise InputError("Tiled run contains an invalid child directory record")
    directory = root / record["directory"]
    if not directory.resolve().is_relative_to(root.resolve()):
        raise InputError("Tile directory escapes the parent run")
    for key, filename in (("result", "result.h5"), ("state", "run_state.json")):
        path = _pipeline._checked_record_path(directory, record.get(key), filename, f"Tile {number} {key}")
        if not path.is_file() or _pipeline._sha_file(path) != record[key]["sha256"]:
            raise InputError(f"Tile {number} {key} is missing or modified")
    try:
        child_state = json.loads((directory / "run_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InputError(f"Tile {number} state is invalid") from exc
    if (not isinstance(child_state, dict) or child_state.get("schema") != "psinsar.job/1"
            or child_state.get("status") != "COMPLETED"
            or not isinstance(child_state.get("identity"), dict)
            or child_state.get("identity", {}).get("input_sha256") != record.get("input_sha256")):
        raise InputError(f"Tile {number} state does not describe its recorded completed input")
    _validate_artifacts(directory, child_state.get("artifacts"))


def run_tiled(stack: Stack, config: PipelineConfig | None = None, tile_config: TileConfig | None = None,
              *, output_dir=None, progress=None, cancel=None, resume=False, stable_control_mask=None) -> Result:
    """Run bounded spatial halos sequentially, then align supported overlaps.

    ``output_dir`` owns a parent state and ordinary child pipeline runs. Resume
    validates source/configuration hashes, every completed child and final
    artifact. Without an output directory, temporary tile files are removed
    before return. The returned merged Result itself is memory-budgeted.
    """
    cfg, tc = config or PipelineConfig(), tile_config or TileConfig()
    cfg.validate(); tc.validate()
    if not isinstance(resume, bool):
        raise InputError("resume must be boolean")
    if not isinstance(stack, Stack):
        raise InputError("run_tiled expects a validated Stack instance")
    stack.validate()
    if resume and output_dir is None:
        raise InputError("resume requires output_dir")
    if cfg.reference_point_id is not None and not np.any(stack.point_ids == cfg.reference_point_id):
        raise InputError("Requested reference_point_id is absent from the input stack")
    controls = None
    if stable_control_mask is not None:
        controls = np.asarray(stable_control_mask)
        if controls.dtype.kind != "b" or controls.shape != (stack.shape[0],):
            raise InputError("stable_control_mask must be a boolean array matching input points")
    if cfg.estimation.orbital_ramp != "none" and controls is None:
        raise InputError("Orbital ramp estimation needs explicit stable_control_mask")
    _check_cancel(cancel)
    plan = _plan_tiles(stack, cfg, tc, cancel)
    plan_json = json_safe([asdict(tile) for tile in plan])
    identity = {"input_sha256": stack.fingerprint(), "engine_sha256": _pipeline._engine_digest(),
                "config": asdict(cfg), "tile_config": asdict(tc),
                "controls_sha256": None if controls is None else hashlib.sha256(controls.tobytes()).hexdigest(),
                "plan_sha256": hashlib.sha256(json.dumps(plan_json, sort_keys=True).encode()).hexdigest()}
    if output_dir is None:
        with tempfile.TemporaryDirectory(prefix="psinsar_tiles_") as temporary:
            result = _run_tiled_persisted(stack, cfg, tc, Path(temporary), plan, plan_json, identity,
                                          progress, cancel, False, controls)
            result.artifacts = {}
            result.metadata["tiling"]["intermediate_files_retained"] = False
            return result
    return _run_tiled_persisted(stack, cfg, tc, Path(output_dir), plan, plan_json, identity,
                                progress, cancel, resume, controls)


def _run_tiled_persisted(stack, cfg, tc, root, plan, plan_json, identity, progress, cancel, resume, controls):
    root.mkdir(parents=True, exist_ok=True)
    state_path = root / "tiled_run_state.json"
    with _pipeline._job_lock(root):
        state = {"schema": "psinsar.tiled-job/1", "identity": identity, "status": "RUNNING",
                 "tiles": {}, "artifacts": {}, "plan": plan_json}
        if state_path.exists():
            if not resume:
                raise InputError("Output directory already contains a tiled run; use resume=True or a new directory")
            try:
                state = json.loads(state_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise InputError("Cannot resume: tiled_run_state.json is unreadable or invalid") from exc
            if (not isinstance(state, dict) or state.get("schema") != "psinsar.tiled-job/1"
                    or state.get("status") not in {"RUNNING", "CANCELLED", "FAILED", "COMPLETED", "INVALIDATED"}
                    or not isinstance(state.get("tiles"), dict) or not isinstance(state.get("artifacts"), dict)):
                raise InputError("Cannot resume: invalid tiled run state contract")
            if state["status"] == "INVALIDATED":
                raise InputError("Tiled run artifacts were invalidated; use a new output directory")
            if state.get("identity") != identity or state.get("plan") != plan_json:
                raise InputError("Cannot resume: input, configuration, controls, tile plan, or engine source changed")
        elif (any((root / filename).exists() for filename in _ARTIFACTS.values())
              or (root / "run_state.json").exists() or (root / "tiles").exists()):
            raise InputError("Output directory contains existing artifacts without this tiled run state; use a new directory")

        def status(value, **extra):
            state.update(status=value, **extra)
            write_json(state_path, state)

        try:
            for number, record in state["tiles"].items():
                if not number.isdigit() or str(int(number)) != number or not 0 <= int(number) < len(plan):
                    raise InputError("Tiled run contains an invalid tile number")
                _validate_tile_record(root, int(number), record)
            if state["status"] == "COMPLETED":
                if len(state["tiles"]) != len(plan):
                    raise InputError("Completed tiled run has an incomplete child inventory")
                paths = _validate_artifacts(root, state["artifacts"])
                _check_cancel(cancel)
                result = read_result(paths["result_h5"])
                result.artifacts = paths
                if progress:
                    progress("resumed_completed", 1.0)
                return result
        except InputError as exc:
            status("INVALIDATED", error=str(exc))
            raise
        start = time.perf_counter()
        try:
            status("RUNNING", phase="TILES", error=None)
            # The caller's reference is a final mosaic datum, not an arbitrary
            # point forced into tiles in which it does not occur.
            child_cfg = replace(cfg, reference_point_id=None)
            paths = []
            for number, tile in enumerate(plan):
                _check_cancel(cancel)
                indices = np.flatnonzero(_inside(stack.xy_m, tile.halo_bbox_m))
                child = stack.subset(indices)
                child.metadata.update(tiled_parent_input_sha256=identity["input_sha256"],
                                      spatial_tile_index=number, spatial_tile=asdict(tile))
                directory = root / "tiles" / f"tile_{number:05d}"
                if not directory.resolve().is_relative_to(root.resolve()):
                    raise InputError("Tile directory escapes the parent run")
                def child_progress(stage, fraction, number=number):
                    if progress:
                        progress(f"tile_{number:05d}/{stage}", (number + fraction) / (len(plan) + 1))
                child_result = _pipeline.run(child, child_cfg, output_dir=directory,
                    progress=child_progress, cancel=cancel,
                    resume=resume and (directory / "run_state.json").exists(),
                    stable_control_mask=None if controls is None else controls[indices])
                if child_result.metadata.get("engine_sha256") != identity["engine_sha256"]:
                    raise InputError("Engine source/runtime changed during the tiled run; mixed-build tiles cannot be merged")
                path = directory / "result.h5"
                state["tiles"][str(number)] = {"directory": f"tiles/tile_{number:05d}",
                    "input_sha256": child_result.metadata["input_sha256"],
                    "result": {"filename": "result.h5", "sha256": _pipeline._sha_file(path)},
                    "state": {"filename": "run_state.json", "sha256": _pipeline._sha_file(directory / "run_state.json")}}
                paths.append(path)
                del child_result, child
                status("RUNNING", completed_tiles=number + 1)
                if progress:
                    progress("tile_completed", (number + 1) / (len(plan) + 1))
                _check_cancel(cancel)
            status("RUNNING", phase="MERGING")
            if _pipeline._engine_digest() != identity["engine_sha256"]:
                raise InputError("Engine source/runtime changed during the tiled run; restart in a new directory")
            def merge_progress(stage, fraction):
                if progress:
                    progress(stage, (len(plan) + fraction) / (len(plan) + 1))
            result = merge_tile_results(paths, tile_config=tc, reference_point_id=cfg.reference_point_id,
                max_geometry_model_error_rad=cfg.max_geometry_model_error_rad, progress=merge_progress, cancel=cancel)
            sorted_input = np.argsort(stack.point_ids)
            locations = np.searchsorted(stack.point_ids[sorted_input], result.point_ids)
            if np.any(locations >= stack.shape[0]) or not np.array_equal(stack.point_ids[sorted_input[locations]], result.point_ids):
                raise InputError("A tile result contains IDs outside its parent input")
            result.arrays["input_indices"] = sorted_input[locations]
            result.metadata.update(input_sha256=identity["input_sha256"], engine_sha256=identity["engine_sha256"],
                                   configuration=asdict(cfg), input_provenance=stack.metadata,
                                   input_point_count=stack.shape[0], aps_enabled=cfg.estimation.aps_enabled,
                                   orbital_ramp=cfg.estimation.orbital_ramp)
            result.metadata["tiling"].update(plan=plan_json, plan_sha256=identity["plan_sha256"],
                intermediate_directories=[f"tiles/tile_{number:05d}" for number in range(len(plan))],
                intermediate_files_retained=True, source_results=[state["tiles"][str(i)] for i in range(len(plan))],
                total_orchestration_seconds=time.perf_counter() - start)
            _check_cancel(cancel)
            status("RUNNING", phase="EXPORTING")
            artifacts = export_result(root, result)
            _check_cancel(cancel)
            records = {key: {"filename": Path(path).name, "sha256": _pipeline._sha_file(path)}
                       for key, path in artifacts.items()}
            status("COMPLETED", phase="COMPLETED", artifacts=records)
            if progress:
                progress("complete", 1.0)
            return result
        except ProcessingCancelled:
            status("CANCELLED", error="processing cancelled")
            raise
        except Exception as exc:
            status("FAILED", error=f"{type(exc).__name__}: {exc}")
            raise
