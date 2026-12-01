"""Masked multilooking, local complex coherence and optional spectral filtering."""
from __future__ import annotations

import numpy as np
from scipy.ndimage import uniform_filter

from .errors import ProcessingError


def _looks(looks):
    if (len(looks) != 2 or any(isinstance(x, bool) or not isinstance(x, (int, np.integer))
                             or x < 1 for x in looks)):
        raise ProcessingError("INVALID_LOOKS", "Looks must be two positive integer factors")
    return int(looks[0]), int(looks[1])


def multilook(data, looks=(1, 1), *, valid=None, min_valid_fraction=0.5):
    """Mean valid samples in complete blocks; discard incomplete bottom/right blocks.

    Return values, validity mask and valid sample count. Missing pixels are
    never treated as measured zeros. Fraction threshold is an engineering
    setting, not an assertion of scientific quality.
    """
    data = np.asarray(data)
    if data.ndim != 2:
        raise ProcessingError("RASTER_SHAPE", "Expected a two-dimensional raster")
    ay, rx = _looks(looks)
    if not 0 < min_valid_fraction <= 1:
        raise ProcessingError("INVALID_VALID_FRACTION", "Valid fraction must be in (0, 1]")
    mask = np.isfinite(data)
    if valid is not None:
        if np.shape(valid) != data.shape:
            raise ProcessingError("MASK_SHAPE", "Validity mask shape differs")
        mask &= np.asarray(valid, bool)
    height, width = data.shape[0] // ay, data.shape[1] // rx
    if not height or not width:
        raise ProcessingError("LOOKS_TOO_LARGE", "Looks exceed input raster size")
    cropped = np.where(mask, data, 0)[:height * ay, :width * rx]
    count = mask[:height * ay, :width * rx].reshape(height, ay, width, rx).sum((1, 3))
    total = cropped.reshape(height, ay, width, rx).sum((1, 3), dtype=np.complex128 if np.iscomplexobj(data) else np.float64)
    good = count >= np.ceil(ay * rx * min_valid_fraction)
    # Preserve float64 geographic coordinates; casting longitude to float32
    # before writing a float64 file would already lose sub-metre information.
    out = np.full(total.shape, np.nan, dtype=np.result_type(data.dtype,np.float32))
    np.divide(total, count, out=out, where=good)
    return out, good, count.astype(np.uint32)


def coherence(reference, secondary, *, valid=None, window=(5, 5), min_samples=4,
              flatten_phase=None):
    """Magnitude of summed complex cross-products / geometric mean powers.

    A supplied flatten_phase is removed from the cross-products BEFORE spatial
    averaging, so topographic fringes do not artificially depress coherence.
    Edge windows use only actual valid pixels; NaN denotes insufficient support.
    """
    ref, sec = np.asarray(reference), np.asarray(secondary)
    if ref.shape != sec.shape or ref.ndim != 2:
        raise ProcessingError("SLC_SHAPE", "Coherence needs paired two-dimensional arrays")
    wy, wx = _looks(window)
    if wy % 2 == 0 or wx % 2 == 0:
        raise ProcessingError("INVALID_WINDOW", "Coherence windows must be odd")
    if isinstance(min_samples, bool) or not isinstance(min_samples, int) or not 1 <= min_samples <= wy * wx:
        raise ProcessingError("INVALID_SAMPLE_COUNT", "min_samples must fit the coherence window")
    mask = np.isfinite(ref) & np.isfinite(sec)
    if valid is not None:
        if np.shape(valid) != ref.shape:
            raise ProcessingError("MASK_SHAPE", "Validity mask shape differs")
        mask &= np.asarray(valid, bool)
    cross = ref.astype(np.complex128) * np.conj(sec)
    if flatten_phase is not None:
        phase = np.broadcast_to(np.asarray(flatten_phase, float), ref.shape)
        mask &= np.isfinite(phase)
        cross *= np.exp(-1j * phase)
    def sums(a):
        return uniform_filter(np.where(mask, a, 0).astype(float), size=(wy, wx),
                              mode="constant", cval=0) * wy * wx
    count = sums(np.ones(ref.shape))
    z = sums(cross.real) + 1j * sums(cross.imag)
    power = sums(np.abs(ref.astype(np.complex128)) ** 2) * sums(np.abs(sec.astype(np.complex128)) ** 2)
    good = mask & (count >= min_samples - 1e-8) & (power > 0)
    out = np.full(ref.shape, np.nan, np.float32)
    out[good] = np.clip(np.abs(z[good]) / np.sqrt(power[good]), 0, 1)
    return out, good


def goldstein_filter(ifg, *, valid=None, alpha=0.5, block_size=32):
    """Optional Goldstein-style FFT power weighting with overlap-add.

    This independent implementation is not bitwise identical to ISCE2's filter.
    The validity mask is preserved and unfiltered input amplitude retained.
    ``alpha=0`` is exactly the identity. The filter never unwraps a phase.
    """
    data = np.asarray(ifg, np.complex64)
    if data.ndim != 2 or not 0 <= alpha <= 1 or not np.isfinite(alpha):
        raise ProcessingError("FILTER_CONFIG", "Expected a 2D IFG and alpha in [0,1]")
    if isinstance(block_size, bool) or not isinstance(block_size, int) or block_size < 8 or block_size % 2:
        raise ProcessingError("FILTER_CONFIG", "Block size must be an even integer >=8")
    mask = np.isfinite(data)
    if valid is not None:
        if np.shape(valid) != data.shape:
            raise ProcessingError("MASK_SHAPE", "Validity mask shape differs")
        mask &= np.asarray(valid, bool)
    if alpha == 0:
        return np.where(mask, data, 0).astype(np.complex64), mask
    n, step = block_size, block_size // 2
    pad = ((step, step + n), (step, step + n))
    padded = np.pad(np.where(mask, data, 0), pad, mode="constant")
    out = np.zeros(padded.shape, np.complex128)
    weight = np.zeros(padded.shape, float)
    one = np.hanning(n + 2)[1:-1]
    win = np.sqrt(np.outer(one, one))
    for y in range(0, padded.shape[0] - n + 1, step):
        for x in range(0, padded.shape[1] - n + 1, step):
            tile = padded[y:y+n, x:x+n]
            spectrum = np.fft.fft2(tile * win)
            power = np.abs(spectrum)
            peak = power.max()
            if peak > 0:
                spectrum *= np.power(power / peak, alpha)
            filtered = np.fft.ifft2(spectrum) * win
            out[y:y+n, x:x+n] += filtered
            weight[y:y+n, x:x+n] += win * win
    sl = (slice(step, step+data.shape[0]), slice(step, step+data.shape[1]))
    z = out[sl] / np.maximum(weight[sl], 1e-15)
    mask &= np.abs(z) > 0
    result = np.zeros(data.shape, np.complex64)
    result[mask] = np.abs(data[mask]) * np.exp(1j * np.angle(z[mask]))
    return result, mask
