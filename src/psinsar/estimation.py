"""Robust DEM/velocity estimation and explicitly optional nuisance models."""
from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import Mapping
from numbers import Real
import numpy as np
from scipy.spatial import cKDTree

from .model import InputError, ProcessingCancelled


@dataclass(frozen=True)
class EstimationConfig:
    estimate_dem: bool = True
    annual_motion: bool = False
    robust_iterations: int = 8
    huber_k: float = 1.345
    min_observations: int = 8
    max_condition_number: float = 1e6
    orbital_ramp: str = "none"
    aps_enabled: bool = False
    aps_spatial_sigma_m: float = 500.0
    aps_temporal_sigma_days: float = 90.0
    aps_neighbors: int = 32
    aps_min_temporal_neighbors: int = 2
    aps_min_spatial_neighbors: int = 2
    aps_max_sigma_distance: float = 3.0

    def validate(self):
        for name in ("estimate_dem", "annual_motion", "aps_enabled"):
            if not isinstance(getattr(self, name), (bool, np.bool_)):
                raise InputError(f"{name} must be boolean")
        for name, minimum in (("robust_iterations", 1), ("min_observations", 4), ("aps_neighbors", 2),
                              ("aps_min_temporal_neighbors", 1), ("aps_min_spatial_neighbors", 1)):
            _integer(getattr(self, name), name, minimum)
        for name in ("huber_k", "aps_spatial_sigma_m", "aps_temporal_sigma_days", "aps_max_sigma_distance"):
            _positive_real(getattr(self, name), name)
        if self.aps_min_spatial_neighbors > self.aps_neighbors:
            raise InputError("aps_min_spatial_neighbors cannot exceed aps_neighbors")
        _positive_real(self.max_condition_number, "max_condition_number", minimum=1)
        if self.orbital_ramp not in ("none", "plane"):
            raise InputError("orbital_ramp must be none or plane")


def _integer(value, name, minimum=0, maximum=None):
    if (isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer))
            or value < minimum or (maximum is not None and value > maximum)):
        limit = f" between {minimum} and {maximum}" if maximum is not None else f" >= {minimum}"
        raise InputError(f"{name} must be an integer{limit}")
    return int(value)


def _positive_real(value, name, minimum=0):
    if (isinstance(value, (bool, np.bool_)) or not isinstance(value, Real)
            or not np.isfinite(value) or value <= minimum):
        raise InputError(f"{name} must be finite and greater than {minimum}")
    return float(value)


def _real_array(value, name):
    array = np.asarray(value)
    if array.dtype.kind not in "fiu":
        raise InputError(f"{name} must contain real numbers")
    return array.astype(float, copy=False)


def _phase_array(value):
    phase = _real_array(value, "phase_rad")
    if phase.ndim != 2 or phase.shape[0] < 1 or phase.shape[1] < 2:
        raise InputError("phase_rad must be a nonempty (points, epochs) array with at least two epochs")
    if np.any(np.isinf(phase)):
        raise InputError("Use NaN for missing phase, not infinity")
    return phase


def _time_array(value, t, name):
    time = _real_array(value, name)
    if time.shape != (t,) or not np.all(np.isfinite(time)) or np.any(np.diff(time) <= 0):
        raise InputError(f"{name} must contain one finite, strictly increasing time per epoch")
    return time


def _spatial_inputs(phase_rad, xy_m, component_labels, reference_points, reference_epoch):
    phase = _phase_array(phase_rad)
    n, t = phase.shape
    reference_epoch = _integer(reference_epoch, "reference_epoch", maximum=t - 1)
    xy = _real_array(xy_m, "xy_m")
    if xy.shape != (n, 2) or not np.all(np.isfinite(xy)):
        raise InputError("xy_m must be finite metric coordinates with shape (points, 2)")
    if len(np.unique(xy, axis=0)) != n:
        raise InputError("xy_m contains duplicate coordinates")
    labels = np.asarray(component_labels)
    if (labels.shape != (n,) or labels.dtype.kind not in "iu"
            or np.any(labels < 0)):
        raise InputError("component_labels must contain one nonnegative integer per point")
    if not isinstance(reference_points, Mapping):
        raise InputError("reference_points must map every component label to a point index")
    references = {}
    for label, point in reference_points.items():
        # JSON objects use string keys. Accept only an unambiguous integer
        # representation; float labels and boolean indexes are not indexes.
        if isinstance(label, str) and label.isdecimal():
            label = int(label)
        label = _integer(label, "reference component label")
        point = _integer(point, "reference point", maximum=n - 1)
        if label in references or labels[point] != label:
            raise InputError("Each reference point must belong to its unique component label")
        references[label] = point
    if set(references) != set(np.unique(labels).tolist()):
        raise InputError("reference_points must include exactly every component label")
    return phase, xy, labels, references, reference_epoch


@dataclass
class EstimationResult:
    displacement_mm: np.ndarray
    velocity_mm_year: np.ndarray
    velocity_std_mm_year: np.ndarray
    dem_error_m: np.ndarray
    dem_error_std_m: np.ndarray
    residual_rms_rad: np.ndarray
    temporal_coherence: np.ndarray
    valid_observations: np.ndarray
    fit_condition_number: np.ndarray
    fit_ok: np.ndarray
    model_phase_rad: np.ndarray
    diagnostics: dict
    support: dict[str, np.ndarray] = field(default_factory=dict)


def _robust_lstsq(design, values, iterations, huber_k):
    weights = np.ones(len(values))
    coefficients = np.zeros(design.shape[1])
    for iteration in range(iterations):
        w = np.sqrt(weights)
        new, _, rank, _ = np.linalg.lstsq(design * w[:, None], values * w, rcond=None)
        residual = values - design @ new
        scale = 1.4826 * np.median(np.abs(residual - np.median(residual)))
        if np.max(np.abs(new - coefficients)) < 1e-10 or scale < 1e-10:
            coefficients = new
            break
        coefficients = new
        # Update only when another fit will actually use the weights. This
        # preserves robust_iterations=1 as ordinary least squares, and keeps
        # the final coefficients, residual and covariance on the same model.
        if iteration + 1 < iterations:
            weights = np.minimum(1.0, huber_k * scale / np.maximum(np.abs(residual), 1e-15))
    residual = values - design @ coefficients
    dof = max(1, int(np.count_nonzero(weights > .1)) - design.shape[1])
    variance = float(np.sum(weights * residual ** 2) / dof)
    covariance = np.linalg.pinv(design.T @ (weights[:, None] * design)) * variance
    return coefficients, covariance, residual, weights


def estimate_timeseries(phase_rad, years, topo_phase_per_m, wavelength_m, *,
                        reference_epoch=0, config=None, cancel=None):
    """Fit phase = offset + linear motion + residual height (+ annual motion).

    Displacement retains all observed non-linear motion after estimated height
    removal. The reported velocity is the linear component conditional on the
    selected nuisance model. Standard deviations are *formal residual-based*
    precision, not absolute geodetic accuracy or atmospheric-error budgets.
    """
    cfg = config or EstimationConfig()
    cfg.validate()
    phase = _phase_array(phase_rad)
    n, t = phase.shape
    years = _time_array(years, t, "years")
    g = _real_array(topo_phase_per_m, "topo_phase_per_m")
    if g.shape == (t,):
        g = np.broadcast_to(g, phase.shape)
    if g.shape != phase.shape or years.shape != (t,) or not np.all(np.isfinite(g)) or not np.all(np.isfinite(years)):
        raise InputError("Phase, dates and DEM sensitivity shapes do not agree")
    reference_epoch = _integer(reference_epoch, "reference_epoch", maximum=t - 1)
    wavelength_m = _positive_real(wavelength_m, "wavelength_m")
    factor = wavelength_m * 1000 / (4 * np.pi)
    velocity = np.full(n, np.nan)
    velocity_std = np.full(n, np.nan)
    height = np.full(n, np.nan)
    height_std = np.full(n, np.nan)
    rms = np.full(n, np.nan)
    coherence = np.full(n, np.nan)
    condition = np.full(n, np.nan)
    observations = np.zeros(n, dtype=np.int32)
    good = np.zeros(n, dtype=bool)
    displacement = np.full_like(phase, np.nan)
    model = np.full_like(phase, np.nan)
    fit_weights = np.full_like(phase, np.nan)
    outlier_fraction = np.full(n, np.nan)
    effective_observations = np.zeros(n, dtype=float)
    degenerate = 0
    for p in range(n):
        if p % 128 == 0 and cancel is not None and cancel():
            raise ProcessingCancelled("processing cancelled")
        mask = np.isfinite(phase[p])
        mask[reference_epoch] = False  # deterministic master must not inflate precision
        observations[p] = mask.sum()
        columns = [np.ones(t), years]
        use_dem = cfg.estimate_dem
        if use_dem:
            columns.append(g[p])
        if cfg.annual_motion:
            columns.extend([np.sin(2 * np.pi * years), np.cos(2 * np.pi * years)])
        a = np.column_stack(columns)
        if mask.sum() < max(cfg.min_observations, a.shape[1] + 2):
            continue
        scale = np.linalg.norm(a[mask], axis=0)
        if np.any(scale < 1e-12):
            degenerate += 1
            continue
        design = a[mask] / scale
        condition[p] = np.linalg.cond(design)
        if (condition[p] > cfg.max_condition_number
                or np.linalg.matrix_rank(design) < design.shape[1]):
            degenerate += 1
            continue
        coef_scaled, covariance, residual, weights = _robust_lstsq(
            design, phase[p, mask], cfg.robust_iterations, cfg.huber_k)
        coef = coef_scaled / scale
        std = np.sqrt(np.maximum(np.diag(covariance), 0)) / scale
        velocity[p] = coef[1] * factor
        velocity_std[p] = std[1] * factor
        height[p] = coef[2] if use_dem else 0.0
        height_std[p] = std[2] if use_dem else np.nan
        rms[p] = np.sqrt(np.mean(residual ** 2))
        coherence[p] = np.abs(np.mean(np.exp(1j * residual)))
        fit_weights[p, mask] = weights
        outlier_fraction[p] = np.mean(weights < .5)
        effective_observations[p] = np.sum(weights) ** 2 / np.sum(weights ** 2)
        displacement[p] = (phase[p] - g[p] * height[p]) * factor
        if np.isfinite(displacement[p, reference_epoch]):
            displacement[p] -= displacement[p, reference_epoch]
        model[p] = a @ coef
        good[p] = True
    return EstimationResult(
        displacement, velocity, velocity_std, height, height_std, rms, coherence,
        observations, condition, good, model,
        {"fit_ok_count": int(good.sum()), "rank_or_condition_failures": degenerate,
         "master_included_in_fit": False, "annual_motion": cfg.annual_motion,
         "height_datum": "relative to each spatial component reference and its phase sensitivity",
         "uncertainty_kind": "formal residual-based precision; excludes reference motion, systematic atmosphere and integer ambiguity",
         "los_positive": "towards_satellite", "outlier_weight_threshold": .5,
         "points_with_downweighted_outliers": int(np.sum(outlier_fraction > 0))},
        {"fit_weights": fit_weights, "fit_outlier_fraction": outlier_fraction,
         "fit_effective_observations": effective_observations})


def _reference(array, labels, references, reference_epoch):
    out = np.array(array, copy=True)
    for label, ref in references.items():
        members = labels == int(label)
        out[members] -= out[int(ref)]
    out -= out[:, [reference_epoch]]
    return out


def estimate_orbital_ramp(phase_rad, xy_m, component_labels, reference_points,
                          stable_control_mask, *, reference_epoch=0, cancel=None):
    """Fit per-epoch planes only to controls explicitly supplied by the caller.

    Controls must be physically justified stable points after accounting for
    residual height; broad deformation cannot be separated from an orbital
    plane using phase alone. No automatically chosen 'stable' control is used.
    """
    phase, xy, labels, reference_points, reference_epoch = _spatial_inputs(
        phase_rad, xy_m, component_labels, reference_points, reference_epoch)
    controls = np.asarray(stable_control_mask)
    if controls.shape != (len(phase),) or controls.dtype.kind != "b":
        raise InputError("A boolean stable_control_mask matching selected points is required for orbital ramps")
    result = np.zeros_like(phase)
    for label, ref in reference_points.items():
        if cancel is not None and cancel():
            raise ProcessingCancelled("processing cancelled")
        members = labels == int(label)
        points = np.flatnonzero(members)
        control = controls & members
        if control.sum() < 6:
            raise InputError(f"Component {label} needs at least 6 explicit stable controls for a plane")
        center = np.mean(xy[control], axis=0)
        scale = np.maximum(np.std(xy[control], axis=0), 1)
        a = np.column_stack([np.ones(len(xy)), (xy - center) / scale])
        for epoch in range(phase.shape[1]):
            valid = control & np.isfinite(phase[:, epoch])
            if valid.sum() < 6 or np.linalg.matrix_rank(a[valid]) < 3:
                raise InputError(f"Insufficient non-collinear controls at epoch {epoch}, component {label}")
            coef, *_ = _robust_lstsq(a[valid], phase[valid, epoch], 8, 1.345)
            result[points, epoch] = a[points] @ coef
    return _reference(result, labels, reference_points, reference_epoch)


def estimate_aps(residual_phase_rad, xy_m, days, component_labels,
                 reference_points, *, reference_epoch=0, config=None, cancel=None,
                 return_support=False):
    """Spatial-low-pass / temporal-high-pass atmospheric estimate.

    This is an optional modelling assumption, disabled by default: spatially
    smooth rapid deformation is not identifiable separately from atmosphere.
    Never use this operation as independent evidence of atmospheric correction.
    Unsupported estimates are NaN, not a synthetic zero correction. When
    return_support=True, return (phase, support_arrays, diagnostics).
    """
    cfg = config or EstimationConfig()
    cfg.validate()
    if not isinstance(return_support, (bool, np.bool_)):
        raise InputError("return_support must be boolean")
    residual, xy, labels, reference_points, reference_epoch = _spatial_inputs(
        residual_phase_rad, xy_m, component_labels, reference_points, reference_epoch)
    n, t = residual.shape
    days = _time_array(days, t, "days")
    temporal_distance = np.abs(days[:, None] - days[None, :]) / cfg.aps_temporal_sigma_days
    temporal_weights = np.exp(-.5 * temporal_distance ** 2)
    temporal_weights[temporal_distance > cfg.aps_max_sigma_distance] = 0
    temporal_weights[:, reference_epoch] = 0
    np.fill_diagonal(temporal_weights, 0)  # leave each target epoch out
    valid = np.isfinite(residual)
    valid[:, reference_epoch] = False
    values = np.nan_to_num(residual, nan=0)
    denominator = valid.astype(float) @ temporal_weights.T
    temporal_count = (valid.astype(np.int32) @ (temporal_weights > 0).T.astype(np.int32))
    temporal = np.divide(values @ temporal_weights.T, denominator,
                         out=np.full_like(values, np.nan),
                         where=(denominator > 0) & (temporal_count >= cfg.aps_min_temporal_neighbors))
    highpass = np.where(valid, residual - temporal, np.nan)
    aps = np.full_like(residual, np.nan)
    spatial_count = np.zeros(residual.shape, dtype=np.int32)
    for label in np.unique(labels):
        if cancel is not None and cancel():
            raise ProcessingCancelled("processing cancelled")
        points = np.flatnonzero(labels == label)
        if len(points) < cfg.aps_min_spatial_neighbors + 1:
            continue
        tree = cKDTree(xy[points])
        distance, neighbors = tree.query(xy[points], k=min(len(points), cfg.aps_neighbors + 1))
        distance, neighbors = distance[:, 1:], neighbors[:, 1:]
        weight = np.exp(-.5 * (distance / cfg.aps_spatial_sigma_m) ** 2)
        weight[distance > cfg.aps_max_sigma_distance * cfg.aps_spatial_sigma_m] = 0
        for start in range(0, len(points), 2048):
            sl = slice(start, start + 2048)
            nearby = highpass[points[neighbors[sl]]]
            w = weight[sl, :, None] * np.isfinite(nearby)
            total = w.sum(axis=1)
            count = np.sum(w > 0, axis=1)
            spatial_count[points[sl]] = count
            aps[points[sl]] = np.divide((np.nan_to_num(nearby) * w).sum(axis=1), total,
                                        out=np.full_like(total, np.nan),
                                        where=(total > 0) & (count >= cfg.aps_min_spatial_neighbors))
    aps[:, reference_epoch] = 0
    aps = _reference(aps, labels, reference_points, reference_epoch)
    aps[~np.isfinite(residual)] = np.nan
    supported = np.isfinite(aps)
    supported[:, reference_epoch] = False  # zero master is a datum, not data
    if return_support:
        return aps, {"aps_supported": supported, "aps_temporal_support_count": temporal_count,
                     "aps_spatial_support_count": spatial_count}, {
            "supported_observations": int(supported.sum()),
            "unsupported_observations": int((np.isfinite(residual) & ~supported).sum() - np.isfinite(residual[:, reference_epoch]).sum()),
            "unsupported_policy": "preserve the input phase; do not manufacture a correction",
            "max_sigma_distance": cfg.aps_max_sigma_distance,
            "interpretation": "conditional low-pass spatial/high-pass temporal nuisance model, not independently identified atmosphere"}
    return aps
