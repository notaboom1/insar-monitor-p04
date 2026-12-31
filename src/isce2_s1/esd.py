"""Enhanced spectral diversity estimation and connected acquisition networks.

These numerical operations implement a deliberately explicit sign convention.
``sensitivity_rad_per_pixel`` is the derivative of
``angle(top_ifg * conj(bottom_ifg))`` with respect to an offset ADDED to the
secondary sampling row. If the measured phase is phi and this derivative is k,
the linear residual after applying s is phi + k*s. The returned correction is
therefore -phi/k, not phi/k. A caller using the ISCE2 runPrepESD frequency factor
must convert its convention, or derive k by finite differences of its resampler.

All estimates are numerical diagnostics. A small fit residual does not certify
scientific validity, eliminate temporal decorrelation, or establish precision
when pixels are spatially correlated. No integer-cycle ambiguity is guessed.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Iterable, Sequence

import numpy as np

from .errors import ProcessingError

_TWO_PI = 2.0 * math.pi
_MIN_SENSITIVITY = 1.0e-8


@dataclass(frozen=True)
class ESDEstimate:
    """Correction to ADD to secondary sampling coordinates, in pixels.

    ``std_pixels`` is the weighted inlier scatter, not a certified accuracy.
    ``standard_error_pixels`` assumes independent samples and is usually
    optimistic for a spatially correlated radar image. ``samples`` counts
    retained inliers. ``resultant`` uses all eligible samples before robust
    rejection, preventing an arbitrarily small coherent subset from passing.
    The unambiguous half-interval is ``ambiguity_limit_pixels``.
    """

    offset_pixels: float
    std_pixels: float
    samples: int
    resultant: float
    ambiguity_limit_pixels: float
    standard_error_pixels: float = 0.0
    effective_samples: float = 0.0
    residual_rms_radians: float = 0.0


def _wrap(phase):
    return (phase + math.pi) % _TWO_PI - math.pi


def _field(value, shape, name, dtype=float):
    try:
        return np.broadcast_to(np.asarray(value, dtype=dtype), shape)
    except (TypeError, ValueError) as exc:
        raise ProcessingError("ESD_INPUT", f"{name} cannot broadcast to {shape}") from exc


def _eligible_samples(top_ifg, bottom_ifg, sensitivity_rad_per_pixel, valid, coherence,
                      minimum_coherence):
    """Apply the exact ESD admission mask and return bounded diagnostics."""
    if not math.isfinite(float(minimum_coherence)) or not 0 <= minimum_coherence <= 1:
        raise ProcessingError("ESD_INPUT", "minimum_coherence must be in [0, 1]")
    try:
        top, bottom = np.asarray(top_ifg), np.asarray(bottom_ifg)
    except (ValueError, TypeError) as exc:
        raise ProcessingError("ESD_INPUT", "Interferograms must be complex arrays") from exc
    if (top.shape != bottom.shape or top.ndim == 0 or not top.size or
            not np.iscomplexobj(top) or not np.iscomplexobj(bottom)):
        raise ProcessingError("ESD_INPUT", "Interferograms must be nonempty same-shaped complex arrays")
    top, bottom = top.astype(np.complex128, copy=False), bottom.astype(np.complex128, copy=False)
    sensitivity = _field(sensitivity_rad_per_pixel, top.shape, "sensitivity")
    supplied = np.ones(top.shape, dtype=bool) if valid is None else _field(valid, top.shape, "valid", bool).copy()
    support_count = int(np.count_nonzero(supplied))
    top_amp, bottom_amp = np.abs(top), np.abs(bottom)
    mask = supplied & np.isfinite(top) & np.isfinite(bottom) & (top_amp > 0) & (bottom_amp > 0)
    signal_count = int(np.count_nonzero(mask))
    mask &= np.isfinite(sensitivity) & (np.abs(sensitivity) > _MIN_SENSITIVITY)
    sensitivity_count = int(np.count_nonzero(mask))
    if coherence is None:
        weights = np.ones(top.shape)
    else:
        coh = _field(coherence, top.shape, "coherence")
        if np.any(mask & np.isfinite(coh) & ((coh < 0) | (coh > 1))):
            raise ProcessingError("ESD_INPUT", "Finite coherence must be in [0, 1]")
        mask &= np.isfinite(coh) & (coh >= minimum_coherence) & (coh > 0)
        weights = coh**2
    count = int(np.count_nonzero(mask))
    eligible_sensitivity = np.abs(sensitivity[mask]).astype(float, copy=False)
    ambiguity_limit = (float(math.pi / np.max(eligible_sensitivity)) if count else None)
    distribution = None
    if count:
        quantiles = np.quantile(eligible_sensitivity, [0.05, 0.5, 0.95, 0.99])
        distribution = {"minimum": float(np.min(eligible_sensitivity)), "p05": float(quantiles[0]),
                        "median": float(quantiles[1]), "p95": float(quantiles[2]),
                        "p99": float(quantiles[3]), "maximum": float(np.max(eligible_sensitivity))}
    summary = {"sampled_samples": int(top.size), "valid_support_samples": support_count,
               "nonzero_finite_interferogram_samples": signal_count,
               "sensitivity_supported_samples": sensitivity_count, "eligible_samples": count,
               "minimum_samples": None, "sensitivity_abs_rad_per_pixel": distribution,
               "ambiguity_limit_pixels": ambiguity_limit}
    return top, bottom, sensitivity, mask, weights, summary


def esd_preflight(top_ifg, bottom_ifg, sensitivity_rad_per_pixel, valid=None, coherence=None,
                  minimum_coherence=0.3, max_abs_shift=None, min_samples=32):
    """Return numerical support and alias diagnostics without fitting a shift."""
    if max_abs_shift is not None and (not math.isfinite(float(max_abs_shift)) or max_abs_shift <= 0):
        raise ProcessingError("ESD_INPUT", "max_abs_shift must be finite and positive")
    if isinstance(min_samples, bool) or int(min_samples) != min_samples or min_samples < 3:
        raise ProcessingError("ESD_INPUT", "min_samples must be an integer >= 3")
    *_, summary = _eligible_samples(top_ifg, bottom_ifg, sensitivity_rad_per_pixel, valid, coherence,
                                    minimum_coherence)
    summary["minimum_samples"] = int(min_samples)
    summary["support_sufficient"] = summary["eligible_samples"] >= min_samples
    if max_abs_shift is not None:
        summary["prior_half_width_pixels"] = float(max_abs_shift)
        limit = summary["ambiguity_limit_pixels"]
        summary["ambiguity_clearance_pixels"] = None if limit is None else float(limit - max_abs_shift)
        summary["prior_unambiguous"] = bool(limit is not None and max_abs_shift < limit * (1.0 - 1.0e-12))
    return summary


def _huber_cost(phase, sensitivity, weight, correction, delta=0.5):
    absolute = np.abs(_wrap(phase + sensitivity * correction))
    loss = np.where(absolute <= delta, 0.5 * absolute**2,
                    delta * (absolute - 0.5 * delta))
    return float(np.dot(weight, loss) / weight.sum())


def _golden_minimum(fn, left, right, iterations=48):
    ratio = (math.sqrt(5.0) - 1.0) / 2.0
    x1 = right - ratio * (right - left)
    x2 = left + ratio * (right - left)
    f1, f2 = fn(x1), fn(x2)
    for _ in range(iterations):
        if f1 < f2:
            right, x2, f2 = x2, x1, f1
            x1 = right - ratio * (right - left)
            f1 = fn(x1)
        else:
            left, x1, f1 = x1, x2, f2
            x2 = left + ratio * (right - left)
            f2 = fn(x2)
    return 0.5 * (left + right)


def estimate_esd(
    top_ifg,
    bottom_ifg,
    sensitivity_rad_per_pixel,
    valid=None,
    coherence=None,
    minimum_coherence=0.3,
    max_abs_shift=0.4,
    min_samples=32,
) -> ESDEstimate:
    """Fit an ESD correction to wrapped overlap phases, robustly.

    Parameters
    ----------
    top_ifg, bottom_ifg:
        Same-shaped complex arrays on exactly the same physical overlap grid.
        Zero or nonfinite samples are excluded, never treated as phase zero.
    sensitivity_rad_per_pixel:
        Scalar or broadcastable array. Its sign is the derivative with respect
        to an offset ADDED to secondary sampling coordinates. Values with
        absolute magnitude <= 1e-8 rad/pixel are excluded as uninformed.
    valid, coherence:
        Optional broadcastable mask and [0, 1] coherence. Eligible coherence
        weights are coherence squared; nonfinite coherence is excluded.
    max_abs_shift:
        Prior bound on the required correction. Must be strictly smaller than
        pi/max(abs(sensitivity)) for eligible samples. This API never searches
        an integer-cycle ambiguity. An estimate at a boundary is rejected.

    A bounded circular Huber fit is refined using all valid samples. The
    optimizer uses at most 65,536 deterministically spread samples only for
    initialization, then up to 20 all-sample robust refinements. Fits with an
    all-sample resultant below 0.5, fewer than the requested samples, a majority
    of inconsistent samples, or an unresolved bound are rejected. These are
    numerical admission checks, not a scientific-quality claim.
    """
    if not math.isfinite(float(max_abs_shift)) or max_abs_shift <= 0:
        raise ProcessingError("ESD_INPUT", "max_abs_shift must be finite and positive")
    if isinstance(min_samples, bool) or int(min_samples) != min_samples or min_samples < 3:
        raise ProcessingError("ESD_INPUT", "min_samples must be an integer >= 3")
    top, bottom, sensitivity, mask, weights, _ = _eligible_samples(
        top_ifg, bottom_ifg, sensitivity_rad_per_pixel, valid, coherence, minimum_coherence)
    top_amp, bottom_amp = np.abs(top), np.abs(bottom)
    count = int(np.count_nonzero(mask))
    if count < min_samples:
        raise ProcessingError("ESD_SAMPLES", f"Only {count} eligible samples; {min_samples} required")

    # Normalization before multiplication avoids overflow with large amplitudes.
    difference = (top[mask] / top_amp[mask]) * np.conj(bottom[mask] / bottom_amp[mask])
    phase = np.angle(difference)
    k = sensitivity[mask].astype(float, copy=False)
    w = weights[mask].astype(float, copy=False)
    limit = float(math.pi / np.max(np.abs(k)))
    if max_abs_shift >= limit * (1.0 - 1.0e-12):
        raise ProcessingError("ESD_AMBIGUITY", f"max_abs_shift must be < {limit:.9g} pixels for these sensitivities")

    selection = np.linspace(0, count - 1, min(count, 65536), dtype=np.int64)
    p0, k0, w0 = phase[selection], k[selection], w[selection]
    objective = lambda shift: _huber_cost(p0, k0, w0, shift)
    grid = np.linspace(-max_abs_shift, max_abs_shift, 65)
    losses = np.array([objective(shift) for shift in grid])
    best = int(np.argmin(losses))
    left, right = grid[max(0, best - 1)], grid[min(len(grid) - 1, best + 1)]
    correction = _golden_minimum(objective, float(left), float(right))

    # All-sample refinement, with the Huber scale estimated from residuals.
    for _ in range(20):
        residual = _wrap(phase + k * correction)
        median = np.median(residual)
        scale = 1.4826 * np.median(np.abs(_wrap(residual - median)))
        cutoff = min(0.75, max(0.05, 1.5 * float(scale)))
        robust = np.minimum(1.0, cutoff / np.maximum(np.abs(residual), 1.0e-15))
        rw = w * robust
        information = float(np.dot(rw, k * k))
        if not math.isfinite(information) or information <= 0:
            raise ProcessingError("ESD_SENSITIVITY", "No finite shift information")
        step = -float(np.dot(rw * k, residual)) / information
        trial = float(np.clip(correction + step, -max_abs_shift, max_abs_shift))
        change = abs(trial - correction)
        correction = trial
        if change < 1.0e-11:
            break

    residual = _wrap(phase + k * correction)
    resultant = float(abs(np.dot(w, np.exp(1j * residual)) / w.sum()))
    def reject_incoherent(message, stage, value, retained=None, initial=None):
        error = ProcessingError("ESD_INCOHERENT", message)
        error.esd_diagnostics = dict(stage=stage, resultant=value, initial_resultant=initial,
                                     eligible_samples=count, retained_samples=retained)
        return error
    initial_resultant = resultant
    if not math.isfinite(resultant) or resultant < 0.5:
        raise reject_incoherent(f"Residual resultant is only {resultant:.4f}",
                                "before_final_refinement", resultant)
    median = float(np.median(residual))
    scale = float(1.4826 * np.median(np.abs(_wrap(residual - median))))
    inliers = np.abs(residual) <= min(1.5, max(0.20, 3.0 * scale))
    retained = int(np.count_nonzero(inliers))
    if retained < min_samples or retained * 2 < count:
        raise reject_incoherent(f"Only {retained}/{count} consistent phase samples remain",
                                "inlier_selection", resultant, retained, initial_resultant)

    # Final quadratic fit on robustly retained samples avoids Huber outlier bias.
    wi, ki, pi = w[inliers], k[inliers], phase[inliers]
    information = float(np.dot(wi, ki * ki))
    for _ in range(4):
        ri = _wrap(pi + ki * correction)
        correction -= float(np.dot(wi * ki, ri)) / information
    ri = _wrap(pi + ki * correction)
    shift_errors = -ri / ki
    shift_weights = wi * ki * ki
    weight_sum = float(shift_weights.sum())
    effective_samples = weight_sum**2 / float(np.dot(shift_weights, shift_weights))
    mean_error = float(np.dot(shift_weights, shift_errors) / weight_sum)
    scatter = math.sqrt(max(0.0, float(np.dot(shift_weights, (shift_errors - mean_error)**2) / weight_sum)))
    if effective_samples > 1:
        scatter *= math.sqrt(effective_samples / (effective_samples - 1))
    standard_error = scatter / math.sqrt(effective_samples)
    if not all(map(math.isfinite, (correction, scatter, standard_error))):
        raise ProcessingError("ESD_NUMERICAL", "Nonfinite ESD estimate")
    margin = max_abs_shift - abs(correction)
    if margin <= max(1.0e-8, 3.0 * standard_error):
        raise ProcessingError("ESD_BOUND", "Correction or its nominal interval reaches max_abs_shift; coarse alignment is required")
    if effective_samples < 3 or standard_error > max_abs_shift / 4:
        raise ProcessingError("ESD_UNCERTAIN", "Too little independent numerical information for a bounded estimate")
    resultant = float(abs(np.dot(w, np.exp(1j * _wrap(phase + k * correction))) / w.sum()))
    if not math.isfinite(resultant) or resultant < 0.5:
        raise reject_incoherent(f"Final residual resultant is only {resultant:.4f}",
                                "after_final_refinement", resultant, retained, initial_resultant)
    return ESDEstimate(
        offset_pixels=float(correction), std_pixels=float(scatter), samples=retained,
        resultant=resultant, ambiguity_limit_pixels=limit,
        standard_error_pixels=float(standard_error), effective_samples=float(effective_samples),
        residual_rms_radians=float(math.sqrt(np.dot(wi, ri * ri) / wi.sum())),
    )


class ESDNetworkOffsets(dict):
    """Date-to-correction mapping with explicit formal uncertainty diagnostics.

    If weights are supplied, they mean inverse measurement variance in
    pixel**-2, and covariance is conditional on those independent uncertainties.
    Without weights, residual variance estimates the common measurement noise.
    A tree has no redundant observations, so its unknown free-node uncertainties
    are NaN. The fixed reference always has exact zero variance.
    """

    def __init__(self, mapping, standard_errors, covariance, dates, weighted_rms, degrees_of_freedom):
        super().__init__(mapping)
        self.standard_errors = standard_errors
        self.covariance = covariance
        self.dates = tuple(dates)
        self.weighted_rms = float(weighted_rms)
        self.degrees_of_freedom = int(degrees_of_freedom)


def solve_esd_network(
    dates: Sequence[str],
    pairs: Iterable[tuple[str, str]],
    offsets,
    weights=None,
    reference: str | None = None,
) -> tuple[ESDNetworkOffsets, np.ndarray]:
    """Solve ``correction[b] - correction[a] = offset[a,b]`` by weighted LS.

    Dates must be unique, every edge must use two known different dates, and
    the graph must be connected to the fixed reference (first date by default).
    Positive supplied weights are inverse measurement variances. The returned
    residual vector is ``predicted - observed`` in original pair order.
    Inconsistent cycles are retained and measured, never silently marked valid.
    """
    dates = tuple(dates)
    pairs = tuple(pairs)
    if not dates or any(not isinstance(d, str) or not d for d in dates) or len(set(dates)) != len(dates):
        raise ProcessingError("ESD_NETWORK_INPUT", "dates must be unique nonempty strings")
    reference = dates[0] if reference is None else reference
    if reference not in dates:
        raise ProcessingError("ESD_NETWORK_INPUT", "Reference date is absent from network")
    try:
        values = np.asarray(offsets, dtype=float)
        w = np.ones(len(pairs)) if weights is None else np.asarray(weights, dtype=float)
    except (TypeError, ValueError) as exc:
        raise ProcessingError("ESD_NETWORK_INPUT", "Offsets and weights must be numeric vectors") from exc
    if values.shape != (len(pairs),) or w.shape != values.shape:
        raise ProcessingError("ESD_NETWORK_INPUT", "One offset and weight are required per pair")
    if not np.isfinite(values).all() or not np.isfinite(w).all() or np.any(w <= 0):
        raise ProcessingError("ESD_NETWORK_INPUT", "Offsets must be finite; weights must be finite and positive")
    index = {date: i for i, date in enumerate(dates)}
    adjacency = {date: set() for date in dates}
    design = np.zeros((len(pairs), len(dates)), dtype=float)
    for row, pair in enumerate(pairs):
        if isinstance(pair, str) or len(pair) != 2:
            raise ProcessingError("ESD_NETWORK_INPUT", "Each pair must contain exactly two dates")
        a, b = pair
        if a not in index or b not in index or a == b:
            raise ProcessingError("ESD_NETWORK_INPUT", f"Invalid network pair {pair!r}")
        design[row, index[a]], design[row, index[b]] = -1.0, 1.0
        adjacency[a].add(b)
        adjacency[b].add(a)
    visited, queue = {reference}, [reference]
    while queue:
        current = queue.pop()
        for neighbor in adjacency[current] - visited:
            visited.add(neighbor)
            queue.append(neighbor)
    if len(visited) != len(dates):
        missing = sorted(set(dates) - visited)
        raise ProcessingError("ESD_NETWORK_DISCONNECTED", f"Dates are disconnected from {reference}: {missing}")
    if len(dates) == 1:
        return ESDNetworkOffsets({reference: 0.0}, {reference: 0.0},
                                 np.zeros((1, 1)), dates, 0.0, 0), values.copy()

    free = np.array([i for i, date in enumerate(dates) if date != reference])
    reduced = design[:, free]
    # Normalize weights for stable fitting while restoring their absolute scale
    # when calculating conditional covariance.
    w_scale = float(w.max())
    sqrt_w = np.sqrt(w / w_scale)
    weighted_design = reduced * sqrt_w[:, None]
    coefficients, _, rank, singular = np.linalg.lstsq(weighted_design, values * sqrt_w, rcond=None)
    if rank != len(free) or singular[-1] <= singular[0] * 1.0e-12:
        raise ProcessingError("ESD_NETWORK_RANK", "ESD network is numerically rank deficient")
    solution = np.zeros(len(dates))
    solution[free] = coefficients
    residuals = design @ solution - values
    dof = len(pairs) - len(free)
    inverse_normal = np.linalg.inv(weighted_design.T @ weighted_design)
    if weights is not None:
        free_covariance = inverse_normal / w_scale
    elif dof > 0:
        residual_variance = float(np.dot(residuals, residuals)) / dof
        free_covariance = inverse_normal * residual_variance
    else:
        free_covariance = np.full((len(free), len(free)), np.nan)
    covariance = np.zeros((len(dates), len(dates)))
    covariance[np.ix_(free, free)] = free_covariance
    standard_errors = {date: float(np.sqrt(max(0.0, covariance[i, i])))
                       if np.isfinite(covariance[i, i]) else float("nan")
                       for i, date in enumerate(dates)}
    rms = math.sqrt(float(np.dot(w / w_scale, residuals**2) / (w / w_scale).sum()))
    result = ESDNetworkOffsets(dict(zip(dates, solution.tolist())), standard_errors,
                               covariance, dates, rms, dof)
    return result, residuals
