"""Adaptive spectral phase filtering and weighted irregular-point gridding.

The mathematical family is the combined low-pass/adaptive filter described by
Hooper, Segall and Zebker (2007), doi:10.1029/2006JB004763. This implementation
was written independently. It uses normalized weighted overlap-add, guarded
padding, periodic spectral smoothing, and cloud-in-cell gridding. These choices
differ from the pinned StaMPS implementation and are explicit in diagnostics.

Filtering training points at their own coordinates includes those points. The
selection module supplies disjoint training and target folds, including during
all background adaptation, when an independent point prediction is required.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
from scipy import sparse
from scipy.fft import fft2, ifft2, fftfreq, next_fast_len
from scipy.ndimage import gaussian_filter
from scipy.spatial import cKDTree

from .model import InputError, ProcessingCancelled


@dataclass
class GridFilterResult:
    values: np.ndarray
    valid: np.ndarray
    resultant: np.ndarray
    coverage: np.ndarray
    diagnostics: dict


@dataclass
class PointFilterResult:
    values: np.ndarray
    valid: np.ndarray
    resultant: np.ndarray
    diagnostics: dict


def _check_cancel(cancel):
    if cancel is not None and cancel():
        raise ProcessingCancelled("processing cancelled")


def _positive(value, name):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.integer, np.floating)) or not np.isfinite(value) or value <= 0:
        raise InputError(f"{name} must be finite and positive")
    return float(value)


def _origins(size, window, stride):
    positions = list(range(0, max(1, size - window + 1), stride))
    last = size - window
    if positions[-1] != last:
        positions.append(last)
    return positions


def _response(spectrum, cell_size_m, low_pass_wavelength_m, alpha, beta):
    """Bounded spectral response; its scalar normalization preserves phase."""
    power_amplitude = gaussian_filter(np.abs(spectrum), sigma=1.2, mode="wrap", truncate=2.5)
    maximum = float(np.max(power_amplitude))
    if maximum <= np.finfo(float).tiny:
        adaptive = np.zeros_like(power_amplitude)
    else:
        # A relative floor prevents an almost pure tone's roundoff-only median
        # from producing enormous gains. It is not an estimated noise variance.
        background = max(float(np.median(power_amplitude)), maximum * 1e-6)
        adaptive = np.maximum(np.power(power_amplitude / background, alpha) - 1., 0.)
    fy = fftfreq(spectrum.shape[0], d=cell_size_m) * low_pass_wavelength_m
    fx = fftfreq(spectrum.shape[1], d=cell_size_m) * low_pass_wavelength_m
    with np.errstate(over="ignore"):
        low_y = 1. / (1. + np.abs(fy) ** 10)
        low_x = 1. / (1. + np.abs(fx) ** 10)
    combined = low_y[:, None] * low_x[None, :] + beta * adaptive
    return combined / max(1., float(np.max(combined)))


def adaptive_spectral_filter(
    values,
    weights=None,
    *,
    cell_size_m=50.,
    low_pass_wavelength_m=800.,
    window_size=32,
    alpha=.5,
    beta=.1,
    cancel: Callable[[], bool] | None = None,
) -> GridFilterResult:
    """Filter a two-dimensional complex field, with explicit missing support.

    ``weights`` are nonnegative observation masses, not phase variances. Invalid
    complex values and zero weights are missing. Analysis and synthesis use a
    positive sine window, with quarter-window strides and half-window zero
    padding around each FFT frame. A filtered mass field normalizes amplitude
    without rotating phase. Nonpositive mass response is unsupported.

    ``resultant`` bounds the output by convolution with the absolute impulse
    response. It lies in [0, 1] for unit input phasors, and is a support measure,
    not an independently calibrated temporal coherence.
    """
    _check_cancel(cancel)
    cell_size_m = _positive(cell_size_m, "cell_size_m")
    low_pass_wavelength_m = _positive(low_pass_wavelength_m, "low_pass_wavelength_m")
    if isinstance(window_size, (bool, np.bool_)) or not isinstance(window_size, (int, np.integer)) or window_size < 8 or window_size > 512 or window_size % 4:
        raise InputError("window_size must be a multiple of four between 8 and 512")
    for value, name in ((alpha, "alpha"), (beta, "beta")):
        if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.integer, np.floating)) or not np.isfinite(value) or value < 0:
            raise InputError(f"{name} must be finite and nonnegative")
    if alpha > 1:
        raise InputError("alpha must not exceed one")
    field = np.asarray(values, dtype=np.complex128)
    if field.ndim != 2 or not all(field.shape) or field.size > 2_000_000:
        raise InputError("values must be a nonempty two-dimensional grid with at most 2,000,000 cells")
    if weights is not None and np.iscomplexobj(weights):
        raise InputError("weights must be real-valued")
    mass = np.ones(field.shape) if weights is None else np.asarray(weights, dtype=float)
    if mass.shape != field.shape or np.any(mass[np.isfinite(mass)] < 0):
        raise InputError("weights must match the grid and be nonnegative")
    observed = np.isfinite(field.real) & np.isfinite(field.imag) & np.isfinite(mass) & (mass > 0)
    mass = np.where(observed, mass, 0.)
    field = np.where(observed, field, 0.)
    halo = window_size // 2
    weighted = np.pad(field * mass, halo)
    padded_mass = np.pad(mass, halo)
    numerator = np.zeros(weighted.shape, dtype=np.complex128)
    denominator = np.zeros(weighted.shape, dtype=np.complex128)
    bound = np.zeros(weighted.shape)
    coverage = np.zeros(weighted.shape)
    wave = np.sin(np.pi * (np.arange(window_size) + .5) / window_size)
    window = wave[:, None] * wave[None, :]
    nfft = next_fast_len(window_size + 2 * halo)
    cut = (slice(halo, halo + window_size),) * 2
    windows = 0
    for y in _origins(weighted.shape[0], window_size, window_size // 4):
        for x in _origins(weighted.shape[1], window_size, window_size // 4):
            _check_cancel(cancel)
            block = (slice(y, y + window_size), slice(x, x + window_size))
            local_mass = padded_mass[block] * window
            if not np.any(local_mass > 0):
                continue
            signal = np.zeros((nfft, nfft), dtype=np.complex128)
            norm = np.zeros((nfft, nfft))
            signal[cut] = weighted[block] * window
            norm[cut] = local_mass
            spectrum = fft2(signal)
            transfer = _response(spectrum, cell_size_m, low_pass_wavelength_m, alpha, beta)
            norm_spectrum = fft2(norm)
            filtered = ifft2(spectrum * transfer)[cut]
            filtered_mass = ifft2(norm_spectrum * transfer)[cut]
            absolute_kernel = np.abs(ifft2(transfer))
            absolute_mass = ifft2(norm_spectrum * fft2(absolute_kernel)).real[cut]
            numerator[block] += filtered * window
            denominator[block] += filtered_mass * window
            bound[block] += np.maximum(absolute_mass, 0.) * window
            coverage[block] += window ** 2
            windows += 1
    crop = (slice(halo, -halo),) * 2
    numerator, denominator, bound, coverage = (a[crop] for a in (numerator, denominator, bound, coverage))
    floor = max(float(np.max(padded_mass)) * 1e-12, np.finfo(float).tiny)
    valid = (denominator.real > floor) & (bound > floor) & (coverage > 0)
    output = np.full(field.shape, complex(np.nan, np.nan))
    np.divide(numerator, denominator.real, out=output, where=valid)
    resultant = np.divide(np.abs(numerator), bound, out=np.zeros(field.shape), where=valid)
    return GridFilterResult(
        output, valid, np.clip(resultant, 0., 1.), coverage,
        {"algorithm": "normalized_combined_lowpass_adaptive_spectral_v1",
         "windows": windows, "window_size": int(window_size), "fft_size": int(nfft),
         "cell_size_m": cell_size_m, "low_pass_wavelength_m": low_pass_wavelength_m,
         "observed_cells": int(observed.sum()), "supported_cells": int(valid.sum()),
         "normalization": "filtered positive mass response with normalized overlap-add; phase is not divided by complex mass",
         "self_exclusion": "caller must provide disjoint training and target observations",
         "source_method_doi": "10.1029/2006JB004763",
         "stamps_numerical_parity": False},
    )


def _grid_layout(training_xy, target_xy, cell_size):
    all_xy = np.vstack((training_xy, target_xy))
    origin = np.floor(np.min(all_xy, axis=0) / cell_size) * cell_size - cell_size
    extent = np.ceil((np.max(all_xy, axis=0) - origin) / cell_size).astype(np.int64) + 2
    shape = (int(extent[1]), int(extent[0]))
    if shape[0] * shape[1] > 2_000_000:
        raise InputError("Spectral grid exceeds 2,000,000 cells; process a bounded spatial tile or increase filter_grid_size_m")

    def cloud(xy):
        fractional = (xy - origin) / cell_size
        lower = np.floor(fractional).astype(np.int64)
        fraction = fractional - lower
        indices, coefficients = [], []
        for dy, dx in ((0, 0), (0, 1), (1, 0), (1, 1)):
            indices.append((lower[:, 1] + dy) * shape[1] + lower[:, 0] + dx)
            coefficients.append((fraction[:, 0] if dx else 1 - fraction[:, 0]) * (fraction[:, 1] if dy else 1 - fraction[:, 1]))
        return np.asarray(indices), np.asarray(coefficients)

    return shape, origin, cloud(training_xy), cloud(target_xy)


def filter_irregular_phase(
    values,
    xy_m,
    *,
    weights=None,
    target_xy_m=None,
    cell_size_m=50.,
    low_pass_wavelength_m=800.,
    spatial_radius_m=1000.,
    min_neighbors=2,
    neighbors=12,
    cancel=None,
    progress=None,
) -> PointFilterResult:
    """Grid weighted training phasors and predict phase at target coordinates.

    This function never removes training samples implicitly. To exclude a
    target's phase from nonlinear spectral adaptation, omit it from ``values``
    and ``xy_m`` and supply its coordinate through ``target_xy_m``. The caller
    can therefore use independent point folds without one FFT per target.
    Local neighbor counts are an additional support gate; the physical radius
    is a gate, not a hard truncation of the spectral impulse response.
    """
    _check_cancel(cancel)
    cell_size_m = _positive(cell_size_m, "cell_size_m")
    spatial_radius_m = _positive(spatial_radius_m, "spatial_radius_m")
    low_pass_wavelength_m = _positive(low_pass_wavelength_m, "low_pass_wavelength_m")
    for value, name in ((min_neighbors, "min_neighbors"), (neighbors, "neighbors")):
        if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)) or value < 1:
            raise InputError(f"{name} must be a positive integer")
    if min_neighbors > neighbors:
        raise InputError("min_neighbors cannot exceed neighbors")
    phasors = np.asarray(values, dtype=np.complex128)
    if phasors.ndim == 1:
        phasors = phasors[:, None]
    if phasors.ndim != 2 or phasors.shape[1] == 0:
        raise InputError("values must have shape (points, epochs)")
    if np.iscomplexobj(xy_m) or (target_xy_m is not None and np.iscomplexobj(target_xy_m)):
        raise InputError("coordinates must be real-valued")
    xy = np.asarray(xy_m, dtype=float)
    target = xy.copy() if target_xy_m is None else np.asarray(target_xy_m, dtype=float)
    if xy.shape != (len(phasors), 2) or target.ndim != 2 or target.shape[1] != 2 or not np.isfinite(xy).all() or not np.isfinite(target).all():
        raise InputError("training and target coordinates must be finite metric coordinate pairs")
    if weights is None:
        mass = np.ones(phasors.shape)
    else:
        if np.iscomplexobj(weights):
            raise InputError("weights must be real-valued")
        mass = np.asarray(weights, dtype=float)
        if mass.shape == (len(phasors),):
            mass = np.broadcast_to(mass[:, None], phasors.shape)
        if mass.shape != phasors.shape or np.any(mass[np.isfinite(mass)] < 0):
            raise InputError("weights must have shape (points,) or (points, epochs) and be nonnegative")
    valid = np.isfinite(phasors.real) & np.isfinite(phasors.imag) & (np.abs(phasors) > 0) & np.isfinite(mass) & (mass > 0)
    output = np.full((len(target), phasors.shape[1]), complex(np.nan, np.nan))
    support = np.zeros(output.shape, dtype=bool)
    resultant = np.zeros(output.shape)
    if len(xy) < min_neighbors or not len(target):
        return PointFilterResult(output, support, resultant, {"supported_samples": 0, "reason": "insufficient_training_points"})
    shape, origin, training_cloud, target_cloud = _grid_layout(xy, target, cell_size_m)
    training_indices, training_coefficients = training_cloud
    target_indices, target_coefficients = target_cloud
    k = min(neighbors, len(xy))
    distance, index = cKDTree(xy).query(target, k=k, distance_upper_bound=spatial_radius_m)
    distance, index = np.asarray(distance).reshape(len(target), k), np.asarray(index).reshape(len(target), k)
    rows = np.repeat(np.arange(len(target)), k)
    good_edge = np.isfinite(distance.ravel()) & (index.ravel() < len(xy))
    incidence = sparse.csr_matrix((np.ones(int(good_edge.sum()), dtype=np.int32), (rows[good_edge], index.ravel()[good_edge])), shape=(len(target), len(xy)))
    neighbor_count = np.asarray(incidence @ valid.astype(np.int32))
    windows = 0
    occupied_max = 0
    for epoch in range(phasors.shape[1]):
        _check_cancel(cancel)
        if not np.any(valid[:, epoch]):
            continue
        point_weight = np.where(valid[:, epoch], mass[:, epoch], 0.)
        weighted_phase = np.where(valid[:, epoch], phasors[:, epoch], 0.) * point_weight
        flat_mass, flat_real, flat_imag = (np.zeros(shape[0] * shape[1]) for _ in range(3))
        for indices, coefficient in zip(training_indices, training_coefficients):
            flat_mass += np.bincount(indices, weights=coefficient * point_weight, minlength=flat_mass.size)
            flat_real += np.bincount(indices, weights=coefficient * weighted_phase.real, minlength=flat_mass.size)
            flat_imag += np.bincount(indices, weights=coefficient * weighted_phase.imag, minlength=flat_mass.size)
        occupied = flat_mass > 0
        gridded = np.divide(flat_real + 1j * flat_imag, flat_mass, out=np.zeros(flat_mass.size, dtype=complex), where=occupied)
        filtered = adaptive_spectral_filter(gridded.reshape(shape), flat_mass.reshape(shape), cell_size_m=cell_size_m,
                                           low_pass_wavelength_m=low_pass_wavelength_m, cancel=cancel)
        fv, fm, fr = filtered.values.ravel(), filtered.valid.ravel(), filtered.resultant.ravel()
        stencil_valid = fm[target_indices]
        stencil_weight = target_coefficients * stencil_valid
        mass_sample = stencil_weight.sum(axis=0)
        sampled = np.sum(stencil_weight * np.where(stencil_valid, fv[target_indices], 0.), axis=0)
        sample_resultant = np.sum(stencil_weight * fr[target_indices], axis=0)
        supported = (mass_sample >= 1. - 1e-9) & (neighbor_count[:, epoch] >= min_neighbors)
        output[:, epoch] = np.divide(sampled, mass_sample, out=np.full(len(target), complex(np.nan, np.nan)), where=supported)
        resultant[:, epoch] = np.divide(sample_resultant, mass_sample, out=np.zeros(len(target)), where=supported)
        support[:, epoch] = supported
        windows += filtered.diagnostics["windows"]
        occupied_max = max(occupied_max, int(occupied.sum()))
        if progress is not None:
            progress("selection_spectral_filter", (epoch + 1) / phasors.shape[1])
    return PointFilterResult(output, support, resultant, {
        "algorithm": "cloud_in_cell_normalized_adaptive_spectral_v1",
        "training_points": len(xy), "target_points": len(target),
        "grid_shape": list(shape), "grid_origin_m": origin.tolist(), "cell_size_m": cell_size_m,
        "low_pass_wavelength_m": low_pass_wavelength_m, "maximum_occupied_cells": occupied_max,
        "processed_fft_windows": windows, "supported_samples": int(support.sum()),
        "self_exclusion": "training/target separation is the caller's responsibility",
    })
