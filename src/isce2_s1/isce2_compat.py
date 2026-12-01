"""Explicit ISCE2 reference primitives for a selectable compatibility profile.

The sinc coefficient/table/convolution arithmetic follows Joshua Cohen's 2017
GPUresampslc C++ implementation. The coherence expression follows Cunren
Liang's 2018 TopsProc/runIon.cal_coherence. Both are from ISCE2 commit
b7702cfbd571681a133ebc5c3b23a10c78d52706, Apache-2.0, Caltech; retain the package
NOTICE and third_party/ISCE2_LICENSE.txt. See docs/UPSTREAM_SUBSET_VALIDATION.md.

This portable array adapter adds bounded memory, cancellation, explicit masks
and NaN invalid outputs. It is not the CPU Fortran resamp_slc pipeline, CUDA
execution, the ICU phsig estimator, or a claim of complete ISCE2 equivalence.
"""
from __future__ import annotations

from functools import lru_cache
import math

import numpy as np
from scipy.signal import convolve2d

from .errors import ProcessingError
from .runtime import check_cancelled

UPSTREAM_COMMIT = "b7702cfbd571681a133ebc5c3b23a10c78d52706"
SINC_PROFILE = "isce2_gpu_cpp_8tap_8192_cosine"
COHERENCE_PROFILE = "isce2_runion_phase_only"
_PHASES = 8192
_TAPS = 8


def _budget(value):
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)) or value < 2:
        raise ProcessingError("COMPAT_MEMORY_CONFIG", "memory_limit_mb must be an integer of at least 2 MiB")
    return int(value)*1024**2


def _mask(valid, shape):
    if valid is None:
        return None
    result = np.asarray(valid)
    if result.shape != shape:
        raise ProcessingError("MASK_SHAPE", "Explicit source mask must match the source shape")
    if result.dtype.kind not in "biu":
        raise ProcessingError("MASK_TYPE", "Compatibility masks must be Boolean or integer arrays")
    return result


@lru_cache(maxsize=1)
def _sinc_table():
    """Unnormalized original cosine-window table, with float32 stored weights.

    Scalar libm operations preserve the original operation ordering before
    conversion to float32. ResampMethods.cpp does not normalize fractional
    table rows. Adding such normalization would select a different algorithm.
    """
    table = np.empty((_PHASES, _TAPS), np.float32)
    count = _PHASES*_TAPS
    offset = count/2.
    for index in range(count):
        weight = .5 + .5*math.cos(math.pi*(index-offset)/offset)
        argument = (index-offset)/float(_PHASES)
        value = math.sin(math.pi*argument)/(math.pi*argument) if argument else 1.
        table[index % _PHASES, index//_PHASES] = value*weight
    table.setflags(write=False)
    return table


def resample_complex_isce2(source, rows, cols, valid=None, doppler=0., *,
                           memory_limit_mb=256, cancelled=None):
    """Reference-table sinc at zero-based source pixel centres.

    Returns ``(complex64_values, bool_valid)`` with the broadcast query shape.
    ``doppler`` is radians per azimuth line at each query. The caller removes
    and restores the quadratic TOPS carrier separately. The operation removes
    Doppler around floor(row), convolves the original 8-tap table and restores
    the fractional-row Doppler phase, in the upstream float32 order.

    Original GPUresampslc bounds require 4 <= floor(row) < height-4 and the
    analogous range condition. All 64 consumed taps must be finite and valid;
    the unused outer chip row/column do not become measured samples. Unlike
    legacy zero-filled outputs, unsupported queries return NaN and False.

    The original table's fractional constant-image gain is retained. There is
    no adaptive renormalization, fallback or replacement of missing samples.
    Existing source/mask arrays are read without whole-image copies. The
    memory budget covers output arrays, the table and bounded working chunks.
    """
    check_cancelled(cancelled)
    budget = _budget(memory_limit_mb)
    source = np.asarray(source)
    if source.ndim != 2 or not np.iscomplexobj(source) or 0 in source.shape:
        raise ProcessingError("INVALID_SLC", "Expected a nonempty 2D complex source")
    validity = _mask(valid, source.shape)
    try:
        raw = [np.asarray(value) for value in (rows, cols, doppler)]
        if any(value.dtype.kind not in "fiu" for value in raw):
            raise ValueError("Query coordinates and Doppler must be real numeric values")
        row, col, dc = np.broadcast_arrays(*raw)
    except (TypeError, ValueError) as exc:
        raise ProcessingError("COORDINATE_SHAPE", "Rows, columns and Doppler must be real broadcastable arrays") from exc
    shape, size = row.shape, row.size
    fixed = size*9 + 1024**2
    available = budget-fixed
    if available < 512:
        raise ProcessingError("COMPAT_MEMORY", "Sinc outputs exceed the declared memory budget")
    chunk = min(65536, available//512)
    output = np.full(size, complex(np.nan, np.nan), np.complex64)
    supported = np.zeros(size, bool)
    if not size:
        return output.reshape(shape), supported.reshape(shape)
    table = _sinc_table()
    height, width = source.shape
    with np.errstate(over="ignore", invalid="ignore"):
        for start in range(0, size, chunk):
            check_cancelled(cancelled)
            stop = min(start+chunk, size)
            # flat slices are bounded copies even for broadcast/strided views.
            ry = np.asarray(row.flat[start:stop], np.float64)
            cx = np.asarray(col.flat[start:stop], np.float64)
            dop = np.asarray(dc.flat[start:stop], np.float64)
            good = (np.isfinite(ry) & np.isfinite(cx) & np.isfinite(dop) &
                    (ry >= 4.) & (ry < height-4.) & (cx >= 4.) & (cx < width-4.))
            if not good.any():
                continue
            ry = np.where(good, ry, 4.)
            cx = np.where(good, cx, 4.)
            dop = np.where(good, dop, 0.)
            iy, ix = np.floor(ry).astype(np.int64), np.floor(cx).astype(np.int64)
            fy, fx = ry-iy, cx-ix
            py = np.minimum((fy*_PHASES).astype(np.int64), _PHASES-1)
            px = np.minimum((fx*_PHASES).astype(np.int64), _PHASES-1)
            wy, wx = table[py], table[px]
            value = np.zeros(stop-start, np.complex64)
            for tap_y in range(_TAPS):
                sy = iy+4-tap_y
                phase = (4.-tap_y)*dop
                remove = np.empty(stop-start, np.complex64)
                remove.real, remove.imag = np.cos(phase), -np.sin(phase)
                for tap_x in range(_TAPS):
                    sx = ix+4-tap_x
                    samples = source[sy, sx].astype(np.complex64)
                    tap_valid = np.isfinite(samples)
                    if validity is not None:
                        tap_valid &= validity[sy, sx] != 0
                    good &= tap_valid
                    samples = np.where(tap_valid, samples, np.complex64(0.))
                    # Keep the original float32 multiply/add sequence; a
                    # vectorized double-precision reduction is not equivalent.
                    term = samples*remove
                    term = term*wy[:, tap_y]
                    term = term*wx[:, tap_x]
                    value += term
            phase = dop*fy
            restore = np.empty(stop-start, np.complex64)
            restore.real, restore.imag = np.cos(phase), np.sin(phase)
            value *= restore
            good &= np.isfinite(value)
            output[start:stop][good] = value[good]
            supported[start:stop] = good
    check_cancelled(cancelled)
    return output.reshape(shape), supported.reshape(shape)


def phase_only_coherence(interferogram, *, valid=None, window=5, edge=0,
                         min_samples=None, memory_limit_mb=256, cancelled=None):
    """ISCE2 runIon phase-only local coherence with explicit support.

    Each supported phasor is divided by its amplitude before convolution.
    This is different from SLC cross-power coherence and ICU phase sigma.
    Output is ``(float32_coherence, bool_valid)``; invalid values are NaN.
    Only floating roundoff outside the physical [0,1] interval is clipped.

    Original ``edge`` modes are retained: 0 requires a complete window;
    1 requires window*(half+1) samples; 2 requires (half+1)**2 samples;
    3 removes the outer image half-window; 4 retains all supported centres.
    ``min_samples`` can impose an explicitly stricter count gate. Zero-valued,
    nonfinite and caller-masked input samples are excluded. For edge=3 and
    window=1 the original routine excludes every pixel; this is retained.

    Convolution uses at most 256 output rows plus halos, with additional
    memory/operation guards. It never reads an entire memmap into a copy.
    """
    check_cancelled(cancelled)
    budget = _budget(memory_limit_mb)
    data = np.asarray(interferogram)
    if data.ndim != 2 or not np.iscomplexobj(data) or 0 in data.shape:
        raise ProcessingError("INVALID_INTERFEROGRAM", "Expected a nonempty 2D complex interferogram")
    if (isinstance(window, bool) or not isinstance(window, (int, np.integer)) or
            window < 1 or window % 2 != 1 or window > 127):
        raise ProcessingError("COMPAT_WINDOW", "Phase-only coherence window must be odd and between 1 and 127")
    if isinstance(edge, bool) or not isinstance(edge, (int, np.integer)) or edge not in range(5):
        raise ProcessingError("COMPAT_EDGE", "Phase-only coherence edge must be one of 0,1,2,3,4")
    window, edge = int(window), int(edge)
    if min_samples is None:
        min_samples = 1
    if isinstance(min_samples, bool) or not isinstance(min_samples, (int, np.integer)) or not 1 <= min_samples <= window**2:
        raise ProcessingError("COMPAT_SAMPLE_COUNT", "min_samples must be a positive count within the window")
    validity = _mask(valid, data.shape)
    height, width = data.shape
    radius = window//2
    available = budget-data.size*5-1024**2
    # Count promoted complex arrays, masks and both convolution outputs.
    rows_by_memory = available//(192*width)-2*radius
    rows_by_operations = 32_000_000//(width*window*window)-2*radius
    rows_per_chunk = min(256, rows_by_memory, rows_by_operations)
    if rows_per_chunk < 1:
        raise ProcessingError("COMPAT_MEMORY", "Coherence row/halo exceeds the declared memory or per-chunk operation budget")
    output = np.full(data.shape, np.nan, np.float32)
    supported = np.zeros(data.shape, bool)
    kernel = np.ones((window, window))
    threshold = max(int(min_samples), {0: window**2, 1: window*(radius+1), 2: (radius+1)**2}.get(edge, 1))
    for start in range(0, height, rows_per_chunk):
        check_cancelled(cancelled)
        stop = min(start+rows_per_chunk, height)
        lo, hi = max(0, start-radius), min(height, stop+radius)
        tile = data[lo:hi]
        amplitude = np.abs(tile)
        mask = np.isfinite(tile) & np.isfinite(amplitude) & (amplitude != 0)
        if validity is not None:
            mask &= validity[lo:hi] != 0
        phasors = np.zeros(tile.shape, tile.dtype)
        np.divide(tile, amplitude, out=phasors, where=mask)
        count = convolve2d(mask, kernel, mode="same")
        cross = convolve2d(phasors, kernel, mode="same")
        section = slice(start-lo, stop-lo)
        count, cross = count[section], cross[section]
        good = mask[section] & (count >= threshold)
        if edge == 3:
            if radius == 0:
                good[:] = False
            else:
                row_indices = np.arange(start, stop)
                good &= ((row_indices >= radius) & (row_indices < height-radius))[:, None]
                good[:, :radius] = False
                good[:, -radius:] = False
        values = np.zeros(good.shape, np.float64)
        np.divide(np.abs(cross), count, out=values, where=count > 0)
        good &= np.isfinite(values)
        output[start:stop][good] = np.clip(values[good], 0., 1.)
        supported[start:stop] = good
    check_cancelled(cancelled)
    return output, supported


__all__ = ["resample_complex_isce2", "phase_only_coherence", "SINC_PROFILE", "COHERENCE_PROFILE"]
