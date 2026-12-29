"""TOPS phase operations ported from the pinned ISCE2 mathematical conventions.

The carrier expression is adapted from TOPSSwathSLCProduct.computeAzimuthCarrier
in ISCE2 (Caltech, Apache-2.0); see NOTICE and docs/SOURCE_AUDIT.md. The resampler
supports a portable Lanczos window and an explicit upstream fractional table.
No subprocess, MATLAB, GDAL executable, FFTW runtime or shell is used.
"""
from __future__ import annotations

import numpy as np

from .errors import ProcessingError
from .models import Burst


def wrap_phase(phase):
    """Map radians to [-pi, pi), preserving NaN."""
    return (np.asarray(phase) + np.pi) % (2 * np.pi) - np.pi


def carrier_phase(burst: Burst, speed: float, rows, columns):
    """ISCE2 TOPS azimuth carrier, zero based pixel coordinates, radians.

    ``speed`` is the magnitude of the ECEF orbit velocity at burst mid time.
    rows and columns may be fractional and are broadcast together.
    """
    if not np.isfinite(speed) or speed <= 0:
        raise ProcessingError("INVALID_SPEED", "Orbit velocity magnitude must be positive")
    rows, columns = np.broadcast_arrays(np.asarray(rows, float), np.asarray(columns, float))
    ranges = burst.starting_range + columns * burst.range_pixel_spacing
    fm = burst.fm_rate(ranges)
    dc = burst.doppler(ranges)
    fm0 = float(burst.fm_rate(burst.starting_range))
    dc0 = float(burst.doppler(burst.starting_range))
    ks = 2.0 * speed * burst.steering_rate / burst.wavelength
    if (not np.isfinite(fm0) or abs(fm0) < 1e-12 or
            np.any(np.isfinite(fm) & (np.abs(fm) < 1e-12))):
        raise ProcessingError("FM_RATE_SINGULAR", "Azimuth FM rate is zero or invalid")
    with np.errstate(invalid="ignore", divide="ignore"):
        denominator = 1.0 - ks / fm
        if np.any(np.isfinite(denominator) & (np.abs(denominator) < 1e-12)):
            raise ProcessingError("TOPS_RATE_SINGULAR", "Steering and FM rates are degenerate")
        kt = ks / denominator
        eta = (rows - burst.lines // 2) * burst.azimuth_interval
        eta_ref = dc0 / fm0 - dc / fm
        return np.pi * kt * np.square(eta - eta_ref)


def deramp(data, burst: Burst, speed: float, *, row_offset: int = 0, column_offset: int = 0):
    data = np.asarray(data)
    if data.ndim != 2 or not 0 <= column_offset <= column_offset+data.shape[1] <= burst.samples:
        raise ProcessingError("SLC_SHAPE", "SLC tile must lie within the original range width")
    rows = np.arange(data.shape[0], dtype=float)[:, None] + row_offset
    cols = np.arange(data.shape[1], dtype=float)[None, :] + column_offset
    return (data * np.exp(-1j * carrier_phase(burst, speed, rows, cols))).astype(np.complex64)


def resample_tops(data, burst: Burst, speed: float, rows, columns, *,
                  valid_mask=None, row_offset: int = 0, column_offset: int = 0, half_width: int = 4,
                  backend: str = "auto", resampling_kernel: str = 'lanczos',
                  memory_limit_mb: int = 256, cancelled=None):
    """Deramp, Doppler-aware sinc resample, then restore the secondary carrier.

    Query coordinates are in the original secondary burst, not the tile. Input
    data may contain only the source rows needed by the current output tile.
    Positive mapping offsets sample later secondary rows / farther columns.
    Geometry flattening is deliberately a separate, exactly-once operation.
    """
    from ._native import resample_complex
    from .runtime import check_cancelled

    check_cancelled(cancelled)
    rows, columns = np.broadcast_arrays(np.asarray(rows, float), np.asarray(columns, float))
    baseband = deramp(data, burst, speed, row_offset=row_offset, column_offset=column_offset)
    ranges = burst.starting_range + columns * burst.range_pixel_spacing
    doppler = 2 * np.pi * burst.doppler(ranges) * burst.azimuth_interval
    if resampling_kernel=='isce2_table':
        if half_width!=4:
            raise ProcessingError('INVALID_SINC_WIDTH','The ISCE2 table uses eight taps')
        from .isce2_compat import resample_complex_isce2
        interpolated,valid=resample_complex_isce2(baseband,rows-row_offset,columns-column_offset,
            valid=valid_mask,doppler=doppler,memory_limit_mb=memory_limit_mb,
            cancelled=cancelled)
    elif resampling_kernel=='lanczos':
        interpolated, valid = resample_complex(
            baseband, rows - row_offset, columns - column_offset, valid_mask=valid_mask,
            half_width=half_width, backend=backend, doppler=doppler)
    else:
        raise ProcessingError('RESAMPLING_KERNEL','Unknown TOPS resampling kernel')
    check_cancelled(cancelled)
    phase = carrier_phase(burst, speed, rows, columns)
    valid = valid & np.isfinite(phase)
    result = np.zeros(interpolated.shape, dtype=np.complex64)
    result[valid] = (interpolated[valid] * np.exp(1j * phase[valid])).astype(np.complex64)
    return result, valid


def geometric_phase(reference_range, secondary_range, reference_wavelength,
                    secondary_wavelength=None):
    """Phase of ref*conj(sec) caused by two-way slant range, radians.

    SLC propagation phase is -4*pi*R/lambda. Use range differences before
    multiplication for equal wavelengths to preserve precision.
    """
    if secondary_wavelength is None:
        secondary_wavelength = reference_wavelength
    if not all(np.isfinite(v) and v > 0 for v in
               (reference_wavelength, secondary_wavelength)):
        raise ProcessingError("INVALID_WAVELENGTH", "Wavelength must be positive metres")
    ref, sec = np.broadcast_arrays(np.asarray(reference_range, float), np.asarray(secondary_range, float))
    return 4 * np.pi * ((sec - ref) / secondary_wavelength +
                        ref * (1.0 / secondary_wavelength - 1.0 / reference_wavelength))


def interferogram(reference, secondary, *, valid=None, flatten_phase=None):
    """Form ref*conj(sec); subtract a supplied geometric phase exactly once."""
    reference, secondary = np.asarray(reference), np.asarray(secondary)
    if reference.shape != secondary.shape or reference.ndim != 2:
        raise ProcessingError("SLC_SHAPE", "Paired SLC arrays must have matching 2D shapes")
    mask = np.isfinite(reference) & np.isfinite(secondary)
    if valid is not None:
        mask &= np.broadcast_to(np.asarray(valid, bool), reference.shape)
    phase = 0.0 if flatten_phase is None else np.broadcast_to(np.asarray(flatten_phase, float), reference.shape)
    mask &= np.isfinite(phase)
    out = np.zeros(reference.shape, np.complex64)
    values = reference * np.conj(secondary) * np.exp(-1j * phase)
    out[mask] = values[mask]
    return out, mask


def phase_to_los(phase, wavelength):
    """Later-away LOS = +phase*lambda/(4*pi) for earlier*conj(later) IFG.

    This is a relative LOS distance, never an automatic vertical displacement.
    A reference epoch, spatial datum and unwrapping validation remain necessary.
    """
    if not np.isfinite(wavelength) or wavelength <= 0:
        raise ProcessingError("INVALID_WAVELENGTH", "Wavelength must be positive metres")
    return np.asarray(phase) * (wavelength / (4 * np.pi))
