"""Persistent-scatterer selection without MATLAB or external executables.

This is an independent spatial circular-estimator implementation. It is not a
translation of the StaMPS CLAP filter, and its output is not numerically
interchangeable with StaMPS. All phase statistics exclude the reference epoch.

The estimator removes a locally estimated spatially correlated phase, searches
the wrapped residual for a baseline-dependent height error, and assesses the
remaining coherence against an optimized random-phase null. No temporal
velocity model is used in selection. Spatially smooth nonlinear deformation
can therefore pass the selection without being forced into a linear model.

DEM errors have the spatial-background datum; they are not absolute heights.
Empirical null p-values describe an independent-uniform-phase noise model.
Adaptive spatial filtering and real SAR noise need external calibration before
the configured false-discovery rate can be interpreted as a field guarantee.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from numbers import Real
from typing import Callable

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy import sparse
from scipy.spatial import cKDTree

from .native import grid_fit as _native_grid_fit, native_status
from .filtering import filter_irregular_phase
from .model import InputError, ProcessingCancelled


Progress = Callable[[str, float], None]
Cancel = Callable[[], bool]


@dataclass(frozen=True)
class SelectionConfig:
    """Explicit processing parameters; lengths are metres, phases radians.

    ``min_observations`` counts non-reference phase observations. Amplitude
    dispersion uses every finite positive amplitude, including the reference
    SLC because that amplitude is a genuine observation.

    Null profiles are quantized only to reuse Monte Carlo simulations. A
    Lipschitz bound on the quantization error is subtracted from the observed
    coherence, making that reuse conservative under the stated null. When the
    profile budget is exhausted an analytical, conservative circular-sum bound
    is used, rather than reusing an unrelated null distribution.
    """

    amplitude_dispersion_max: float = 0.4
    min_observations: int = 8
    neighbors: int = 12
    spatial_radius_m: float = 1000.0
    spatial_sigma_m: float = 300.0
    max_iterations: int = 4
    dem_error_max_m: float = 100.0
    dem_grid_step_m: float = 2.0
    coherence_min: float = 0.6
    null_samples: int = 1024
    fdr: float = 0.05
    min_separation_m: float = 0.0
    seed: int = 42
    min_support_neighbors: int = 2
    min_neighbor_resultant: float = 0.05
    convergence_tolerance: float = 1e-3
    null_profile_quantization_rad_per_m: float = 0.0005
    null_profile_limit: int = 64
    fdr_method: str = "by"
    fit_batch_points: int = 128
    max_grid_points: int = 2001
    filter_backend: str = "knn"
    filter_grid_size_m: float = 50.0
    filter_low_pass_wavelength_m: float = 800.0

    def validate(self) -> None:
        positive = (
            "amplitude_dispersion_max", "spatial_radius_m", "spatial_sigma_m",
            "dem_grid_step_m", "convergence_tolerance",
            "null_profile_quantization_rad_per_m",
            "filter_grid_size_m", "filter_low_pass_wavelength_m",
        )
        for name in positive:
            value = getattr(self, name)
            if isinstance(value, (bool, np.bool_)) or not isinstance(value, Real) or not np.isfinite(value) or value <= 0:
                raise InputError(f"{name} must be finite and positive")
        for name in ("dem_error_max_m", "min_separation_m"):
            value = getattr(self, name)
            if isinstance(value, (bool, np.bool_)) or not isinstance(value, Real) or not np.isfinite(value) or value < 0:
                raise InputError(f"{name} must be finite and nonnegative")
        for name in ("min_observations", "neighbors", "max_iterations",
                     "null_samples", "min_support_neighbors",
                     "null_profile_limit", "fit_batch_points", "max_grid_points"):
            value = getattr(self, name)
            if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)) or value < 1:
                raise InputError(f"{name} must be a positive integer")
        if self.min_observations < 3:
            raise InputError("at least three non-reference observations are required")
        if self.min_support_neighbors > self.neighbors:
            raise InputError("min_support_neighbors must not exceed neighbors")
        if self.null_samples < 32:
            raise InputError("null_samples must be at least 32")
        for name in ("coherence_min", "min_neighbor_resultant"):
            value = getattr(self, name)
            if isinstance(value, (bool, np.bool_)) or not isinstance(value, Real) or not np.isfinite(value) or not 0 <= value <= 1:
                raise InputError(f"{name} must be between zero and one")
        if isinstance(self.fdr, (bool, np.bool_)) or not isinstance(self.fdr, Real) or not np.isfinite(self.fdr) or not 0 < self.fdr < 1:
            raise InputError("fdr must be between zero and one")
        if not isinstance(self.fdr_method, str) or self.fdr_method not in {"bh", "by"}:
            raise InputError("fdr_method must be 'bh' or 'by'")
        if not isinstance(self.filter_backend, str) or self.filter_backend not in {"knn", "clap"}:
            raise InputError("filter_backend must be 'knn' or 'clap'")
        if self.filter_low_pass_wavelength_m < 2 * self.filter_grid_size_m:
            raise InputError("filter_low_pass_wavelength_m must span at least two grid cells")
        if isinstance(self.seed, (bool, np.bool_)) or not isinstance(self.seed, (int, np.integer)) or self.seed < 0:
            raise InputError("seed must be a nonnegative integer")
        if self.max_grid_points < 3:
            raise InputError("max_grid_points must be at least three")
        _height_grid(self.dem_error_max_m, self.dem_grid_step_m, self.max_grid_points)


@dataclass
class TopographicFit:
    dem_error_m: NDArray[np.float64]
    coherence: NDArray[np.float64]
    phase_offset_rad: NDArray[np.float64]
    observations: NDArray[np.int64]
    identifiable: NDArray[np.bool_]
    at_search_boundary: NDArray[np.bool_]


@dataclass
class SelectionResult:
    indices: NDArray[np.int64]
    candidate_indices: NDArray[np.int64]
    amplitude_dispersion: NDArray[np.float64]
    coherence: NDArray[np.float64]
    dem_error_m: NDArray[np.float64]
    phase_offset_rad: NDArray[np.float64]
    diagnostics: dict
    p_values: NDArray[np.float64]


def _cancelled(cancel: Cancel | None) -> None:
    if cancel is not None and cancel():
        raise ProcessingCancelled("processing cancelled")


def _emit(progress: Progress | None, name: str, fraction: float) -> None:
    if progress is not None:
        progress(name, float(np.clip(fraction, 0.0, 1.0)))


def _height_grid(maximum: float, step: float, max_points: int) -> NDArray[np.float64]:
    if (isinstance(maximum, (bool, np.bool_)) or not isinstance(maximum, Real)
            or isinstance(step, (bool, np.bool_)) or not isinstance(step, Real)
            or not np.isfinite(maximum) or maximum < 0 or not np.isfinite(step) or step <= 0):
        raise InputError("DEM search maximum must be nonnegative and step positive")
    if isinstance(max_points, (bool, np.bool_)) or not isinstance(max_points, (int, np.integer)) or max_points < 3:
        raise InputError("max_grid_points must be an integer of at least three")
    if maximum == 0:
        return np.array([0.0])
    half = int(np.ceil(maximum / step))
    if 2 * half + 1 > max_points:
        raise InputError("DEM search exceeds max_grid_points; increase the step or reduce the bound")
    # Both endpoints and zero are exact, with spacing no larger than requested.
    return np.linspace(-maximum, maximum, 2 * half + 1)


def _broadcast_sensitivity(value: ArrayLike, shape: tuple[int, int]) -> NDArray[np.float64]:
    if np.iscomplexobj(value):
        raise InputError("topo_phase_per_m must be real-valued")
    g = np.asarray(value, dtype=np.float64)
    if g.shape == (shape[1],):
        return np.broadcast_to(g, shape)
    if g.shape != shape:
        raise InputError("topo_phase_per_m must have shape (epochs,) or (points, epochs)")
    return g


def compute_amplitude_dispersion(amplitude: ArrayLike) -> NDArray[np.float64]:
    """Population standard deviation / mean of positive finite amplitudes.

    Inputs are amplitude, not intensity. Zero is treated as missing. A row
    needs at least two valid amplitudes; invalid rows produce NaN.
    """
    if np.iscomplexobj(amplitude):
        raise InputError("amplitude must contain real amplitudes, not complex SLC samples")
    a = np.asarray(amplitude, dtype=np.float64)
    if a.ndim != 2:
        raise InputError("amplitude must have shape (points, epochs)")
    if np.any(a[np.isfinite(a)] < 0):
        raise InputError("amplitudes must be nonnegative")
    valid = np.isfinite(a) & (a > 0)
    count = valid.sum(axis=1)
    total = np.where(valid, a, 0.0).sum(axis=1)
    mean = np.divide(total, count, out=np.zeros_like(total), where=count > 0)
    variance = np.divide(
        np.where(valid, (np.where(valid, a, 0.0) - mean[:, None]) ** 2, 0.0).sum(axis=1),
        count, out=np.zeros_like(total), where=count > 0,
    )
    return np.divide(np.sqrt(variance), mean, out=np.full_like(mean, np.nan), where=(count >= 2) & (mean > 0))


amplitude_dispersion = compute_amplitude_dispersion


def estimate_topographic_error(
    residual_phase_rad: ArrayLike,
    topo_phase_per_m: ArrayLike,
    *,
    dem_error_max_m: float = 100.0,
    dem_grid_step_m: float = 2.0,
    min_observations: int = 8,
    reference_epoch: int | None = 0,
    batch_points: int = 128,
    max_grid_points: int = 2001,
    cancel: Cancel | None = None,
) -> TopographicFit:
    """Fit ``phase = height * sensitivity + constant + wrapped noise``.

    The height is the maximizer of circular coherence on an explicit grid.
    The phase offset is a nuisance parameter, eliminated by taking the
    magnitude of the circular mean. No temporal unwrapping is performed.
    Nonfinite phases/sensitivities are omitted together.
    """
    if np.iscomplexobj(residual_phase_rad):
        raise InputError("residual_phase_rad must contain real radians")
    phase = np.asarray(residual_phase_rad, dtype=np.float64)
    if phase.ndim == 1:
        phase = phase[None, :]
    if phase.ndim != 2 or phase.shape[1] == 0:
        raise InputError("residual_phase_rad must have shape (points, epochs)")
    if isinstance(min_observations, bool) or not isinstance(min_observations, (int, np.integer)) or min_observations < 3:
        raise InputError("min_observations must be an integer of at least three")
    if isinstance(batch_points, bool) or not isinstance(batch_points, (int, np.integer)) or batch_points < 1:
        raise InputError("batch_points must be a positive integer")
    g = _broadcast_sensitivity(topo_phase_per_m, phase.shape)
    valid = np.isfinite(phase) & np.isfinite(g)
    if reference_epoch is not None:
        if isinstance(reference_epoch, bool) or not isinstance(reference_epoch, (int, np.integer)) or not 0 <= reference_epoch < phase.shape[1]:
            raise InputError("reference_epoch is outside the phase stack")
        valid[:, reference_epoch] = False
    heights = _height_grid(dem_error_max_m, dem_grid_step_m, max_grid_points)
    n = len(phase)
    height = np.full(n, np.nan)
    gamma = np.full(n, np.nan)
    offset = np.full(n, np.nan)
    counts = valid.sum(axis=1).astype(np.int64)
    identifiable = np.zeros(n, dtype=bool)
    boundary = np.zeros(n, dtype=bool)
    for start in range(0, n, batch_points):
        _cancelled(cancel)
        stop = min(n, start + batch_points)
        mask = valid[start:stop]
        accelerated = _native_grid_fit(phase[start:stop], g[start:stop], mask, heights, min_observations)
        if accelerated is not None:
            height[start:stop] = accelerated.dem_error_m
            gamma[start:stop] = accelerated.coherence
            offset[start:stop] = accelerated.phase_offset_rad
            identifiable[start:stop] = accelerated.identifiable
            boundary[start:stop] = accelerated.at_search_boundary
            continue
        # Invalid sensitivities are replaced before exponentiation, so NaNs
        # cannot contaminate a valid epoch through multiplication by zero.
        sensitivity = np.where(mask, g[start:stop], 0.0)
        z = np.where(mask, np.exp(1j * np.where(mask, phase[start:stop], 0.0)), 0.0)
        scores_complex = np.sum(
            z[:, :, None] * np.exp(-1j * sensitivity[:, :, None] * heights[None, None, :]),
            axis=1,
        )
        scores = np.abs(scores_complex)
        idx = np.argmax(scores, axis=1)
        rows = np.arange(stop - start)
        eligible = counts[start:stop] >= min_observations
        gmean = np.divide(sensitivity.sum(axis=1), counts[start:stop], out=np.zeros(stop - start), where=counts[start:stop] > 0)
        spread = np.sqrt(np.divide(
            np.where(mask, (sensitivity - gmean[:, None]) ** 2, 0.0).sum(axis=1),
            counts[start:stop], out=np.zeros(stop - start), where=counts[start:stop] > 0,
        ))
        has_slope = eligible & (spread > 1e-12) & (dem_error_max_m > 0)
        # With no baseline diversity, choosing an arbitrary endpoint would
        # manufacture a DEM estimate. Return zero and flag unidentifiability.
        idx = np.where(has_slope, idx, len(heights) // 2)
        height[start:stop] = np.where(eligible, heights[idx], np.nan)
        gamma[start:stop] = np.divide(
            np.abs(scores_complex[rows, idx]), counts[start:stop],
            out=np.full(stop - start, np.nan), where=eligible,
        )
        offset[start:stop] = np.where(eligible, np.angle(scores_complex[rows, idx]), np.nan)
        identifiable[start:stop] = has_slope
        boundary[start:stop] = has_slope & ((idx == 0) | (idx == len(heights) - 1))
    return TopographicFit(height, np.clip(gamma, 0.0, 1.0), offset, counts, identifiable, boundary)


def _neighbor_matrix(xy: NDArray[np.float64], dispersion: NDArray[np.float64], config: SelectionConfig) -> sparse.csr_matrix:
    n = len(xy)
    if n <= 1:
        return sparse.csr_matrix((n, n), dtype=np.float64)
    tree = cKDTree(xy)
    k = min(n, config.neighbors + 1)
    distances, indices = tree.query(xy, k=k, distance_upper_bound=config.spatial_radius_m)
    if k == 1:
        distances, indices = distances[:, None], indices[:, None]
    rows = np.repeat(np.arange(n), k)
    columns = indices.ravel()
    distance = distances.ravel()
    valid = (columns < n) & (columns != rows) & np.isfinite(distance)
    rows, columns, distance = rows[valid], columns[valid], distance[valid]
    values = np.exp(-0.5 * (distance / config.spatial_sigma_m) ** 2)
    values *= 1.0 / np.maximum(dispersion[columns], 0.05) ** 2
    # The diagonal is structurally absent even when coordinates coincide.
    matrix = sparse.csr_matrix((values, (rows, columns)), shape=(n, n))
    matrix.setdiag(0)
    matrix.eliminate_zeros()
    return matrix


def _filter_phase(
    phase: NDArray[np.float64],
    sensitivity: NDArray[np.float64],
    heights: NDArray[np.float64],
    offsets: NDArray[np.float64],
    valid: NDArray[np.bool_],
    matrix: sparse.csr_matrix,
    reliability: NDArray[np.float64],
    config: SelectionConfig,
) -> tuple[NDArray[np.float64], NDArray[np.bool_]]:
    corrected = np.where(valid, phase, 0.0) - np.where(valid, sensitivity, 0.0) * heights[:, None] - offsets[:, None]
    z = np.where(valid, np.exp(1j * corrected), 0.0)
    weighted = matrix.multiply(reliability[None, :]).tocsr()
    total = np.asarray(weighted @ z)
    denominator = np.asarray(weighted @ valid.astype(np.float64))
    support = np.asarray((matrix != 0).astype(np.int32) @ valid.astype(np.int32))
    resultant = np.divide(np.abs(total), denominator, out=np.zeros_like(denominator), where=denominator > 0)
    ok = (support >= config.min_support_neighbors) & (resultant >= config.min_neighbor_resultant) & (denominator > 0)
    return np.where(ok, np.angle(total), np.nan), ok


def _fold_height_offsets(training_heights, training_quality, minimum_quality):
    """Align training-fold height gauges using only their common training PS."""
    nfold = len(training_heights)
    design, difference, counts = [], [], []
    for a in range(nfold):
        for b in range(a + 1, nfold):
            good = (np.isfinite(training_heights[a]) & np.isfinite(training_heights[b])
                    & (training_quality[a] >= minimum_quality) & (training_quality[b] >= minimum_quality))
            if good.sum() < 3:
                continue
            row = np.zeros(nfold)
            row[a], row[b] = -1., 1.
            design.append(row)
            difference.append(float(np.median(training_heights[a][good] - training_heights[b][good])))
            counts.append(int(good.sum()))
    offsets = np.zeros(nfold)
    rank = 0
    if design:
        weight = np.sqrt(np.asarray(counts, dtype=float))
        matrix = np.asarray(design)[:, 1:] * weight[:, None]
        offsets[1:], _, rank, _ = np.linalg.lstsq(matrix, np.asarray(difference) * weight, rcond=None)
    return offsets, {"training_overlap_edges": len(design), "rank": int(rank),
                     "resolved": bool(rank == nfold - 1), "offsets_m": offsets.tolist()}


def _crossfit_spectral_estimation(phase, sensitivity, xy, dispersion, valid, config, reference_epoch, progress=None, cancel=None):
    """Fit each point against a background adapted without its entire fold.

    Held-out phase samples do not enter spectral responses, iterative training
    height/offset fits, or training reliability weights. Conditioning on the
    other folds therefore leaves an iid-uniform held-out phase null uniform.
    Final height-gauge alignment does not change the selection coherences.
    """
    n, epochs = phase.shape
    nfold = min(4, n)
    order = np.lexsort((np.arange(n), xy[:, 0], xy[:, 1]))
    folds = np.empty(n, dtype=int)
    folds[order] = np.arange(n) % nfold
    height, offset, gamma = (np.full(n, np.nan) for _ in range(3))
    observations = np.zeros(n, dtype=np.int64)
    identifiable, boundary = np.zeros(n, dtype=bool), np.zeros(n, dtype=bool)
    residual = np.full(phase.shape, np.nan)
    training_heights = np.full((nfold, n), np.nan)
    training_quality = np.zeros((nfold, n))
    fold_reports = []
    filtering_options = dict(cell_size_m=config.filter_grid_size_m,
                             low_pass_wavelength_m=config.filter_low_pass_wavelength_m,
                             spatial_radius_m=config.spatial_radius_m,
                             min_neighbors=config.min_support_neighbors,
                             neighbors=config.neighbors, cancel=cancel)
    fitting_options = dict(dem_error_max_m=config.dem_error_max_m,
                           dem_grid_step_m=config.dem_grid_step_m,
                           min_observations=config.min_observations,
                           reference_epoch=reference_epoch, batch_points=config.fit_batch_points,
                           max_grid_points=config.max_grid_points, cancel=cancel)
    for fold in range(nfold):
        _cancelled(cancel)
        training, held = np.flatnonzero(folds != fold), np.flatnonzero(folds == fold)
        if len(training) < config.min_support_neighbors:
            fold_reports.append({"fold": fold, "training_points": len(training), "held_out_points": len(held),
                                 "reason": "insufficient_disjoint_training_support"})
            continue
        training_height = np.zeros(len(training))
        training_offset = np.zeros(len(training))
        quality = np.ones(len(training))
        previous_gamma = np.zeros(len(training))
        amplitude_weight = 1. / np.maximum(dispersion[training], .05) ** 2
        history = []
        for iteration in range(config.max_iterations):
            _cancelled(cancel)
            corrected = phase[training] - sensitivity[training] * training_height[:, None] - training_offset[:, None]
            training_values = np.where(valid[training], np.exp(1j * np.where(valid[training], corrected, 0.)), complex(np.nan, np.nan))
            prediction = filter_irregular_phase(training_values, xy[training], weights=amplitude_weight * quality,
                                                target_xy_m=xy[training], **filtering_options)
            supported = valid[training] & prediction.valid & (prediction.resultant >= config.min_neighbor_resultant)
            local_residual = np.where(supported, np.angle(np.exp(1j * np.where(valid[training], phase[training], 0.)) * np.conjugate(prediction.values)), np.nan)
            fitted = estimate_topographic_error(local_residual, sensitivity[training], **fitting_options)
            updated_height = np.nan_to_num(fitted.dem_error_m, nan=0.)
            updated_offset = np.nan_to_num(fitted.phase_offset_rad, nan=0.)
            good = np.isfinite(fitted.coherence) & (fitted.coherence >= config.coherence_min)
            if np.any(good):
                updated_height -= np.median(updated_height[good])
                updated_offset = np.angle(np.exp(1j * (updated_offset - np.angle(np.mean(np.exp(1j * updated_offset[good]))))))
            new_gamma = np.nan_to_num(fitted.coherence, nan=0.)
            gamma_change = float(np.mean(np.abs(new_gamma - previous_gamma)))
            height_change = float(np.mean(np.abs(updated_height - training_height))) if len(training) else 0.
            offset_change = float(np.mean(np.abs(np.angle(np.exp(1j * (updated_offset - training_offset)))))) if len(training) else 0.
            training_height, training_offset = updated_height, updated_offset
            quality = np.maximum(new_gamma, .02) ** 2
            previous_gamma = new_gamma
            history.append({"iteration": iteration + 1, "mean_training_coherence": float(np.mean(new_gamma)),
                            "mean_coherence_change": gamma_change, "mean_height_change_m": height_change})
            if iteration > 0 and gamma_change < config.convergence_tolerance and height_change <= config.dem_grid_step_m / 2 and offset_change < config.convergence_tolerance:
                break
        training_heights[fold, training] = training_height
        training_quality[fold, training] = previous_gamma
        corrected = phase[training] - sensitivity[training] * training_height[:, None] - training_offset[:, None]
        training_values = np.where(valid[training], np.exp(1j * np.where(valid[training], corrected, 0.)), complex(np.nan, np.nan))
        prediction = filter_irregular_phase(training_values, xy[training], weights=amplitude_weight * quality,
                                            target_xy_m=xy[held], **filtering_options)
        supported = valid[held] & prediction.valid & (prediction.resultant >= config.min_neighbor_resultant)
        residual[held] = np.where(supported, np.angle(np.exp(1j * np.where(valid[held], phase[held], 0.)) * np.conjugate(prediction.values)), np.nan)
        held_fit = estimate_topographic_error(residual[held], sensitivity[held], **fitting_options)
        height[held], offset[held], gamma[held] = held_fit.dem_error_m, held_fit.phase_offset_rad, held_fit.coherence
        observations[held], identifiable[held], boundary[held] = held_fit.observations, held_fit.identifiable, held_fit.at_search_boundary
        fold_reports.append({"fold": fold, "training_points": len(training), "held_out_points": len(held),
                             "iterations": history, "prediction": prediction.diagnostics})
        _emit(progress, "selection_crossfit", (fold + 1) / nfold)
    fold_offsets, gauge_report = _fold_height_offsets(training_heights, training_quality, config.coherence_min)
    height += fold_offsets[folds]
    good = np.isfinite(gamma) & (gamma >= config.coherence_min)
    if np.any(good):
        height -= np.median(height[good])
        offset = np.angle(np.exp(1j * (offset - np.angle(np.mean(np.exp(1j * offset[good]))))))
    return TopographicFit(height, gamma, offset, observations, identifiable, boundary), height, offset, residual, {
        "backend": "cross_fitted_combined_lowpass_adaptive_spectral",
        "fold_count": nfold, "fold_assignment": "phase-independent spatial lexicographic interleave",
        "own_phase_excluded_from_all_background_adaptation": True,
        "training_fold_self_prediction_used_only_for_training": True,
        "height_gauge_alignment": gauge_report, "folds": fold_reports,
    }


def _null_maxima(g: NDArray[np.float64], heights: NDArray[np.float64], samples: int, rng: np.random.Generator, cancel: Cancel | None) -> NDArray[np.float64]:
    if np.ptp(g) <= 1e-12:
        heights = np.array([0.0])
    templates = np.exp(-1j * g[:, None] * heights[None, :])
    maxima = np.empty(samples, dtype=np.float64)
    for start in range(0, samples, 64):
        _cancelled(cancel)
        stop = min(samples, start + 64)
        z = np.exp(1j * rng.uniform(-np.pi, np.pi, (stop - start, len(g))))
        maxima[start:stop] = np.max(np.abs(z @ templates), axis=1) / len(g)
    return np.sort(maxima)


def _analytic_null_bound(coherence: float, observations: int, grid_count: int) -> float:
    """Conservative union bound for optimized iid uniform circular phases.

    For any direction, E exp(t*cos(U)) = I0(t) <= exp(t*t/4).
    Chernoff and 32 covering directions bound a resultant magnitude; a union
    bound then covers every tested height. It is intentionally conservative.
    """
    directions = 32
    log_bound = np.log(directions * grid_count) - observations * coherence ** 2 * np.cos(np.pi / directions) ** 2
    return float(min(1.0, np.exp(max(log_bound, -745.0))))


def _calibrate(
    coherence: NDArray[np.float64],
    sensitivity: NDArray[np.float64],
    valid: NDArray[np.bool_],
    config: SelectionConfig,
    progress: Progress | None,
    cancel: Cancel | None,
) -> tuple[NDArray[np.float64], dict]:
    heights = _height_grid(config.dem_error_max_m, config.dem_grid_step_m, config.max_grid_points)
    rng = np.random.default_rng(config.seed)
    cache: dict[bytes, NDArray[np.float64]] = {}
    pvalues = np.ones(len(coherence))
    analytical = 0
    max_adjustment = 0.0
    finite = np.flatnonzero(np.isfinite(coherence) & (valid.sum(axis=1) >= config.min_observations))
    for j, point in enumerate(finite):
        _cancelled(cancel)
        g = sensitivity[point, valid[point]]
        g = g - np.mean(g)
        q = config.null_profile_quantization_rad_per_m
        quantized = np.rint(g / q).astype(np.int64)
        # Under an iid phase null, permutation of dates changes no distribution.
        quantized.sort()
        key = quantized.tobytes()
        representative = quantized.astype(np.float64) * q
        representative -= np.mean(representative)
        adjustment = config.dem_error_max_m * np.mean(np.abs(np.sort(g) - representative))
        max_adjustment = max(max_adjustment, float(adjustment))
        if key not in cache and len(cache) < config.null_profile_limit:
            cache[key] = _null_maxima(representative, heights, config.null_samples, rng, cancel)
        if key in cache:
            threshold = max(0.0, float(coherence[point] - adjustment))
            null = cache[key]
            exceedances = len(null) - np.searchsorted(null, threshold, side="left")
            pvalues[point] = (1.0 + exceedances) / (len(null) + 1.0)
        else:
            analytical += 1
            grid_count = len(heights) if np.ptp(g) > 1e-12 else 1
            pvalues[point] = _analytic_null_bound(float(coherence[point]), len(g), grid_count)
        if j % 32 == 0 or j + 1 == len(finite):
            _emit(progress, "selection_null", (j + 1) / max(1, len(finite)))
    return pvalues, {
        "monte_carlo_profiles": len(cache),
        "analytical_fallback_points": analytical,
        "null_samples_per_profile": config.null_samples,
        "minimum_monte_carlo_p_value": 1.0 / (config.null_samples + 1.0),
        "maximum_null_quantization_coherence_adjustment": max_adjustment,
        "null_model": "independent uniform non-reference phase; identical discrete DEM search",
        "field_fdr_validated": False,
    }


def _fdr_mask(pvalues: NDArray[np.float64], q: float, method: str) -> tuple[NDArray[np.bool_], float]:
    n = len(pvalues)
    if n == 0:
        return np.zeros(0, dtype=bool), 0.0
    order = np.argsort(pvalues, kind="stable")
    correction = np.sum(1.0 / np.arange(1, n + 1)) if method == "by" else 1.0
    thresholds = q * np.arange(1, n + 1) / (n * correction)
    accepted = np.flatnonzero(pvalues[order] <= thresholds)
    if not len(accepted):
        return np.zeros(n, dtype=bool), 0.0
    cutoff = float(pvalues[order[accepted[-1]]])
    return pvalues <= cutoff, cutoff


def _weed_spatial(indices: NDArray[np.int64], xy: NDArray[np.float64], quality: NDArray[np.float64], distance: float) -> NDArray[np.int64]:
    if distance <= 0 or len(indices) < 2:
        return indices
    tree = cKDTree(xy[indices])
    order = np.lexsort((indices, -quality[indices]))
    suppressed = np.zeros(len(indices), dtype=bool)
    chosen = []
    for local_index in order:
        if suppressed[local_index]:
            continue
        chosen.append(int(indices[local_index]))
        neighbors = tree.query_ball_point(xy[indices[local_index]], distance)
        suppressed[neighbors] = True
    return np.array(sorted(chosen), dtype=np.int64)


def select_ps(
    phase_rad: ArrayLike,
    amplitude: ArrayLike | None,
    xy_m: ArrayLike,
    topo_phase_per_m: ArrayLike,
    *,
    reference_epoch: int = 0,
    config: SelectionConfig | None = None,
    amplitude_dispersion: ArrayLike | None = None,
    progress: Progress | None = None,
    cancel: Cancel | None = None,
) -> SelectionResult:
    """Select point indices and return auditable arrays in the original order.

    ``phase_rad`` must use one common phase convention and reference epoch.
    ``xy_m`` must contain metric coordinates. ``topo_phase_per_m`` is the
    signed phase change per metre of residual height, not a raw baseline.
    Precomputed amplitude dispersion can be used for StaMPS ``mt_prep`` inputs.
    Missing phases, sensitivity, and amplitudes are omitted together.
    """
    cfg = config or SelectionConfig()
    cfg.validate()
    _cancelled(cancel)
    if np.iscomplexobj(phase_rad) or np.iscomplexobj(xy_m):
        raise InputError("phase_rad and xy_m must be real-valued")
    phase = np.asarray(phase_rad, dtype=np.float64)
    if phase.ndim != 2 or phase.shape[1] < 2:
        raise InputError("phase_rad must have shape (points, epochs), with at least two epochs")
    n, epochs = phase.shape
    xy = np.asarray(xy_m, dtype=np.float64)
    if xy.shape != (n, 2) or not np.isfinite(xy).all():
        raise InputError("xy_m must be finite with shape (points, 2)")
    if isinstance(reference_epoch, bool) or not isinstance(reference_epoch, (int, np.integer)) or not 0 <= reference_epoch < epochs:
        raise InputError("reference_epoch is outside the phase stack")
    sensitivity = _broadcast_sensitivity(topo_phase_per_m, phase.shape)
    valid = np.isfinite(phase) & np.isfinite(sensitivity)
    valid[:, reference_epoch] = False
    if amplitude is not None:
        if np.iscomplexobj(amplitude):
            raise InputError("amplitude must contain real amplitudes, not complex SLC samples")
        a = np.asarray(amplitude, dtype=np.float64)
        if a.shape != phase.shape:
            raise InputError("amplitude must match phase_rad shape")
        if np.any(a[np.isfinite(a)] < 0):
            raise InputError("amplitudes must be nonnegative")
        valid &= np.isfinite(a) & (a > 0)
    elif amplitude_dispersion is None:
        raise InputError("amplitude or precomputed amplitude_dispersion is required")
    if amplitude_dispersion is None:
        dispersion = compute_amplitude_dispersion(a)
    else:
        dispersion = np.asarray(amplitude_dispersion, dtype=np.float64)
        if dispersion.shape != (n,):
            raise InputError("amplitude_dispersion must have shape (points,)")
        if np.any(dispersion[np.isfinite(dispersion)] < 0):
            raise InputError("amplitude dispersion must be nonnegative")
        dispersion = dispersion.copy()
    candidate = np.flatnonzero(
        np.isfinite(dispersion) & (dispersion <= cfg.amplitude_dispersion_max)
        & (valid.sum(axis=1) >= cfg.min_observations)
    ).astype(np.int64)
    full_gamma = np.full(n, np.nan)
    full_height = np.full(n, np.nan)
    full_offset = np.full(n, np.nan)
    full_p = np.ones(n)
    diagnostics = {
        "algorithm": "independent_spatial_circular_ps_v1",
        "stamps_numerical_parity": False,
        "input_points": n,
        "candidate_points": len(candidate),
        "reference_epoch_excluded_from_phase_statistics": int(reference_epoch),
        "height_datum": "median high-coherence candidate relative to spatial background",
        "phase_offset_datum": "circular mean high-coherence candidate",
        "config": asdict(cfg),
        "native_kernel": native_status(),
        "iterations": [],
        "warnings": [],
    }
    if not len(candidate):
        diagnostics.update({"selected_points": 0, "reason": "no_amplitude_and_observation_candidates"})
        _emit(progress, "selection", 1.0)
        return SelectionResult(candidate.copy(), candidate, dispersion, full_gamma, full_height, full_offset, diagnostics, full_p)
    p = phase[candidate]
    g = sensitivity[candidate]
    v = valid[candidate]
    matrix = _neighbor_matrix(xy[candidate], dispersion[candidate], cfg) if cfg.filter_backend == "knn" else None
    heights = np.zeros(len(candidate))
    offsets = np.zeros(len(candidate))
    reliability = np.ones(len(candidate))
    previous_gamma = np.zeros(len(candidate))
    residual = np.full(p.shape, np.nan)
    fit = None
    if cfg.filter_backend == "clap":
        fit, heights, offsets, residual, spectral_report = _crossfit_spectral_estimation(
            p, g, xy[candidate], dispersion[candidate], v, cfg, reference_epoch, progress, cancel)
        diagnostics["algorithm"] = "independent_crossfit_spectral_ps_v2"
        diagnostics["spectral_filter"] = spectral_report
        diagnostics["null_background_independent_of_tested_point"] = True
    else:
        diagnostics["null_background_independent_of_tested_point"] = False
    for iteration in range(cfg.max_iterations if cfg.filter_backend == "knn" else 0):
        _cancelled(cancel)
        common_phase, supported = _filter_phase(p, g, heights, offsets, v, matrix, reliability, cfg)
        residual = np.where(v & supported, np.angle(np.exp(1j * (np.where(v, p, 0.0) - np.where(supported, common_phase, 0.0)))), np.nan)
        fit = estimate_topographic_error(
            residual, g, dem_error_max_m=cfg.dem_error_max_m,
            dem_grid_step_m=cfg.dem_grid_step_m, min_observations=cfg.min_observations,
            reference_epoch=reference_epoch, batch_points=cfg.fit_batch_points,
            max_grid_points=cfg.max_grid_points, cancel=cancel,
        )
        gamma = np.nan_to_num(fit.coherence, nan=0.0)
        height_update = np.nan_to_num(fit.dem_error_m, nan=0.0)
        offset_update = np.nan_to_num(fit.phase_offset_rad, nan=0.0)
        reference_candidates = np.isfinite(fit.coherence) & (fit.coherence >= cfg.coherence_min)
        if np.any(reference_candidates):
            # Choose an explicit gauge; a spatially common height is absorbed
            # into the spatial phase and cannot be determined at this stage.
            height_datum = float(np.median(height_update[reference_candidates]))
            offset_datum = float(np.angle(np.mean(np.exp(1j * offset_update[reference_candidates]))))
        else:
            height_datum, offset_datum = 0.0, 0.0
        height_update -= height_datum
        offset_update = np.angle(np.exp(1j * (offset_update - offset_datum)))
        change = float(np.mean(np.abs(gamma - previous_gamma)))
        height_change = float(np.mean(np.abs(height_update - heights)))
        offset_change = float(np.mean(np.abs(np.angle(np.exp(1j * (offset_update - offsets))))))
        diagnostics["iterations"].append({
            "iteration": iteration + 1,
            "mean_coherence": float(np.mean(gamma)),
            "mean_coherence_change": change,
            "mean_height_change_m": height_change,
            "sufficient_local_observations": int(np.sum(fit.observations >= cfg.min_observations)),
            "removed_height_datum_m": height_datum,
        })
        heights, offsets = height_update, offset_update
        reliability = np.maximum(gamma, 0.02) ** 2
        previous_gamma = gamma
        _emit(progress, "selection_iteration", (iteration + 1) / cfg.max_iterations)
        if iteration > 0 and change < cfg.convergence_tolerance and height_change <= cfg.dem_grid_step_m / 2 and offset_change < cfg.convergence_tolerance:
            break
    assert fit is not None
    calibration_valid = np.isfinite(residual) & np.isfinite(g)
    calibration_valid[:, reference_epoch] = False
    pvalues, null_report = _calibrate(fit.coherence, g, calibration_valid, cfg, progress, cancel)
    accepted, pcut = _fdr_mask(pvalues, cfg.fdr, cfg.fdr_method)
    accepted &= np.isfinite(fit.coherence) & (fit.coherence >= cfg.coherence_min)
    # A constrained maximum at an endpoint does not establish a bounded height
    # optimum. Do not silently promote those estimates into the PS product.
    boundary_rejected = int(np.sum(accepted & fit.at_search_boundary))
    accepted &= ~fit.at_search_boundary
    full_gamma[candidate] = fit.coherence
    full_height[candidate] = np.where(np.isfinite(fit.coherence), heights, np.nan)
    full_offset[candidate] = np.where(np.isfinite(fit.coherence), offsets, np.nan)
    full_p[candidate] = pvalues
    before_weeding = candidate[accepted]
    selected = _weed_spatial(before_weeding, xy, full_gamma, cfg.min_separation_m)
    diagnostics.update(null_report)
    diagnostics.update({
        "selected_points": len(selected),
        "spatially_weeded_points": len(before_weeding) - len(selected),
        "fdr_method": cfg.fdr_method,
        "p_value_cutoff": pcut,
        "dem_identifiable_candidates": int(fit.identifiable.sum()),
        "dem_search_boundary_candidates": int(fit.at_search_boundary.sum()),
        "otherwise_selected_points_rejected_at_dem_boundary": boundary_rejected,
        "candidates_without_local_support": int(np.sum(fit.observations < cfg.min_observations)),
    })
    if not len(selected):
        diagnostics["warnings"].append("No PS points passed the stated support, coherence and null-selection conditions.")
    if np.any(fit.at_search_boundary):
        diagnostics["warnings"].append("DEM solutions reaching the configured search boundary were excluded from selection; inspect or enlarge the physical search interval.")
    if np.any(~fit.identifiable & np.isfinite(fit.coherence)):
        diagnostics["warnings"].append("Some height errors are unidentifiable because the phase sensitivity has no baseline diversity.")
    correction = float(np.sum(1 / np.arange(1, len(candidate) + 1))) if cfg.fdr_method == "by" else 1.0
    if 1 / (cfg.null_samples + 1) > cfg.fdr / correction:
        diagnostics["warnings"].append("Monte Carlo resolution is too low for any empirical p-value to pass this multiple-testing setting; increase null_samples.")
    _emit(progress, "selection", 1.0)
    return SelectionResult(selected, candidate, dispersion, full_gamma, full_height, full_offset, diagnostics, full_p)
