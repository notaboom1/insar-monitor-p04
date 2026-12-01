"""Private C ABI loader and a vectorized reference resampler.

Libraries are resolved relative to this package, never from cwd or PATH.
``backend='native'`` is a hard requirement; ``'auto'`` reports its selection.
"""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
import sys

import numpy as np

from .errors import ProcessingError

_LIB = None
_DLL_DIRECTORY = None
_D = ctypes.POINTER(ctypes.c_double)
_F = ctypes.POINTER(ctypes.c_float)
_B = ctypes.POINTER(ctypes.c_uint8)


def _load():
    global _LIB, _DLL_DIRECTORY
    if _LIB is not None:
        return _LIB
    names = (['isce2_s1_native.dll'] if sys.platform == 'win32' else
             ['libisce2_s1_native.dylib'] if sys.platform == 'darwin' else
             ['libisce2_s1_native.so'])
    directory = Path(__file__).resolve().parent / 'lib'
    for name in names:
        path = directory / name
        if not path.is_file():
            continue
        try:
            if sys.platform == 'win32' and hasattr(os, 'add_dll_directory'):
                _DLL_DIRECTORY = os.add_dll_directory(str(directory))
            lib = ctypes.CDLL(str(path))
            lib.s1_native_version.argtypes = []
            lib.s1_native_version.restype = ctypes.c_char_p
            if b';abi=1' not in lib.s1_native_version():
                raise ProcessingError('NATIVE_ABI_MISMATCH', 'Expected native ABI version 1')
            lib.s1_orbit_interpolate.argtypes = [ctypes.c_int64, _D, _D, _D,
                                                ctypes.c_int64, _D, _D, _D]
            lib.s1_orbit_interpolate.restype = ctypes.c_int
            lib.s1_resample_complex.argtypes = [ctypes.c_int64, ctypes.c_int64,
                _F, _B, ctypes.c_int64, _D, _D, _D, ctypes.c_int32, _F, _B]
            lib.s1_resample_complex.restype = ctypes.c_int
            _LIB = lib
            return lib
        except (OSError, AttributeError) as exc:
            # An installed but broken binary must not silently change algorithms.
            raise ProcessingError('NATIVE_LOAD_FAILED', str(exc)) from exc
    return None


def backend_info():
    lib = _load()
    return {'available': lib is not None,
            'backend': 'native' if lib is not None else 'python',
            'version': lib.s1_native_version().decode('ascii') if lib else None}


def native_available():
    return _load() is not None


def select_backend(backend):
    if backend not in {'auto', 'native', 'python'}:
        raise ProcessingError('INVALID_BACKEND', 'backend must be auto, native or python')
    if backend == 'python':
        return None
    lib = _load()
    if lib is None and backend == 'native':
        raise ProcessingError('NATIVE_NOT_BUILT', 'Package does not contain the native library for this platform')
    return lib


def interpolate_orbit(times, positions, velocities, queries, *, backend='auto'):
    """Return flat native output, or None when explicitly choosing reference code."""
    lib = select_backend(backend)
    if lib is None:
        return None
    t = np.ascontiguousarray(times, dtype=np.float64)
    p = np.ascontiguousarray(positions, dtype=np.float64)
    v = np.ascontiguousarray(velocities, dtype=np.float64)
    q = np.ascontiguousarray(queries, dtype=np.float64).reshape(-1)
    if t.ndim != 1 or t.size < 4 or p.shape != (t.size, 3) or v.shape != p.shape:
        raise ProcessingError('ORBIT_SHAPE', 'Native orbit buffers must contain matching (N,3) state vectors')
    out_p = np.empty((q.size, 3), dtype=np.float64)
    out_v = np.empty_like(out_p)
    status = lib.s1_orbit_interpolate(t.size, t.ctypes.data_as(_D),
        p.ctypes.data_as(_D), v.ctypes.data_as(_D), q.size, q.ctypes.data_as(_D),
        out_p.ctypes.data_as(_D), out_v.ctypes.data_as(_D))
    if status:
        raise ProcessingError('NATIVE_ORBIT_ERROR', f'Native orbit interpolation returned {status}')
    return out_p, out_v


def resample_complex(slc, rows, cols, valid_mask=None, half_width=4, *,
                     doppler=None, backend='auto'):
    """Sample a complex image at zero-based pixel centres.

    Lanczos sinc is normalized per output pixel. Any nonzero support on NoData
    or outside the source invalidates that pixel. ``doppler`` is radians per
    azimuth line at each output and applies exp(i*doppler*(row-source_row)) to
    each source sample. This de-rotates the residual DC during interpolation.
    The caller removes and re-adds the TOPS quadratic azimuth carrier.
    """
    source = np.asarray(slc)
    if source.ndim != 2 or not np.iscomplexobj(source) or 0 in source.shape:
        raise ProcessingError('INVALID_SLC', 'Expected a nonempty 2-D complex array')
    if isinstance(half_width, bool) or not isinstance(half_width, (int, np.integer)) or not 2 <= half_width <= 32:
        raise ProcessingError('INVALID_SINC_WIDTH', 'half_width must be an integer from 2 to 32')
    source = np.ascontiguousarray(source, dtype=np.complex64)
    if valid_mask is None:
        valid = np.isfinite(source)
    else:
        valid = np.asarray(valid_mask, dtype=bool)
        if valid.shape != source.shape:
            raise ProcessingError('MASK_SHAPE', 'Source mask must match source shape')
        valid = valid & np.isfinite(source)
    valid = np.ascontiguousarray(valid, dtype=np.uint8)
    try:
        row, col = np.broadcast_arrays(np.asarray(rows, dtype=np.float64),
                                      np.asarray(cols, dtype=np.float64))
        dc = np.broadcast_to(0.0 if doppler is None else np.asarray(doppler, dtype=np.float64), row.shape)
    except (ValueError, TypeError) as exc:
        raise ProcessingError('COORDINATE_SHAPE', 'Rows, columns and Doppler must broadcast') from exc
    shape = row.shape
    row = np.ascontiguousarray(row).reshape(-1)
    col = np.ascontiguousarray(col).reshape(-1)
    dc = np.ascontiguousarray(dc).reshape(-1)
    lib = select_backend(backend)
    if lib is not None:
        output = np.empty(row.size, dtype=np.complex64)
        mask = np.empty(row.size, dtype=np.uint8)
        status = lib.s1_resample_complex(*source.shape, source.ctypes.data_as(_F),
            valid.ctypes.data_as(_B), row.size, row.ctypes.data_as(_D),
            col.ctypes.data_as(_D), dc.ctypes.data_as(_D), half_width,
            output.ctypes.data_as(_F), mask.ctypes.data_as(_B))
        if status:
            raise ProcessingError('NATIVE_RESAMPLE_ERROR', f'Native resampler returned {status}')
        return output.reshape(shape), mask.reshape(shape).astype(bool)
    return _resample_reference(source, valid, row, col, dc, half_width, shape)


def _resample_reference(source, valid, row, col, dc, width, shape):
    height, ncols = source.shape
    good = (np.isfinite(row) & np.isfinite(col) & np.isfinite(dc) &
            (row >= 0) & (col >= 0) & (row <= height-1) & (col <= ncols-1))
    rr = np.where(good, row, 0.0)
    cc = np.where(good, col, 0.0)
    dc = np.where(good, dc, 0.0)
    iy, ix = np.floor(rr).astype(np.int64), np.floor(cc).astype(np.int64)
    out = np.zeros(row.size, dtype=np.complex128)
    norm = np.zeros(row.size, dtype=np.float64)
    for jy in range(1-width, width+1):
        sy = iy+jy
        dy = rr-sy
        wy = np.where(np.abs(dy) < width, np.sinc(dy)*np.sinc(dy/width), 0.0)
        wy[np.abs(wy) < 1e-14] = 0.0
        phase = np.exp(1j*dc*dy)
        sy_safe = np.clip(sy, 0, height-1)
        for jx in range(1-width, width+1):
            sx = ix+jx
            dx = cc-sx
            weight = wy*np.where(np.abs(dx) < width, np.sinc(dx)*np.sinc(dx/width), 0.0)
            used = np.abs(weight) >= 1e-14
            weight = np.where(used, weight, 0.0)
            sx_safe = np.clip(sx, 0, ncols-1)
            supported = ((sy >= 0) & (sy < height) & (sx >= 0) & (sx < ncols) &
                         (valid[sy_safe, sx_safe] != 0))
            good &= ~used | supported
            samples = np.where(supported, source[sy_safe, sx_safe], 0.0)
            out += weight*samples*phase
            norm += weight
    good &= np.isfinite(out) & (np.abs(norm) > 1e-12)
    result = np.full(row.size, complex(np.nan, np.nan), dtype=np.complex64)
    result[good] = out[good]/norm[good]
    return result.reshape(shape), good.reshape(shape)
