"""Optional C-ABI accelerator, with a complete NumPy fallback.

A release may bundle ``psinsar/_native/pskernels.dll``. Set PSINSAR_NATIVE to
``off`` for NumPy or ``require`` to reject an unavailable native kernel.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import sys
import threading

import numpy as np
from numpy.typing import NDArray

from .model import InputError

ABI_VERSION = 1
_LOCK = threading.RLock()
_CACHE: dict[tuple[str, str], tuple[ctypes.CDLL | None, str | None, str | None]] = {}
_LOADED_IMAGES: dict[str, tuple[str, tuple]] = {}
_TAINTED_IMAGES: set[str] = set()


@dataclass
class NativeFit:
    dem_error_m: NDArray[np.float64]
    coherence: NDArray[np.float64]
    phase_offset_rad: NDArray[np.float64]
    observations: NDArray[np.int64]
    identifiable: NDArray[np.bool_]
    at_search_boundary: NDArray[np.bool_]


def _mode() -> str:
    mode = os.environ.get("PSINSAR_NATIVE", "auto").strip().lower()
    mode = {"0": "off", "false": "off", "disabled": "off", "1": "auto", "true": "auto", "on": "auto"}.get(mode, mode)
    if mode not in {"auto", "off", "require"}:
        raise InputError("PSINSAR_NATIVE must be auto, off, or require")
    return mode


def _candidates() -> list[Path]:
    explicit = os.environ.get("PSINSAR_NATIVE_LIBRARY", "").strip()
    if explicit:
        return [Path(explicit).expanduser().resolve()]
    filename = "pskernels.dll" if sys.platform == "win32" else ("libpskernels.dylib" if sys.platform == "darwin" else "libpskernels.so")
    package = Path(__file__).resolve().parent
    paths = [package / "_native" / filename]
    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        paths.append(Path(frozen_root) / "psinsar" / "_native" / filename)
    # Search fixed project-relative build directories, never PATH or cwd.
    project = package.parent.parent
    paths += [project / "native" / "build" / filename, project / "native" / "build" / "Release" / filename]
    return paths


def _file_state(path: Path) -> tuple:
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _binary_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _verify_loaded_image(path: str) -> str:
    """Avoid hashing new on-disk bytes while executing an old dlopen image."""
    expected, previous_state = _LOADED_IMAGES[path]
    location = Path(path)
    try:
        current_state = _file_state(location)
        if current_state != previous_state:
            if _binary_sha256(location) != expected:
                raise RuntimeError("native library changed after loading; restart the worker before using the replacement")
            _LOADED_IMAGES[path] = (expected, current_state)
    except OSError as exc:
        raise RuntimeError("loaded native library is no longer accessible; restart the worker after repairing its installation") from exc
    return expected


def _load() -> tuple[ctypes.CDLL | None, str | None, str | None]:
    mode = _mode()
    if mode == "off":
        return None, None, None
    key = (mode, os.environ.get("PSINSAR_NATIVE_LIBRARY", ""))
    with _LOCK:
        if key not in _CACHE:
            loaded, path_used, errors = None, None, []
            for path in _candidates():
                if not path.is_file():
                    continue
                absolute_path = str(path.resolve())
                if absolute_path in _TAINTED_IMAGES:
                    raise RuntimeError("native library changed during an earlier load; restart the worker")
                if absolute_path in _LOADED_IMAGES:
                    # dlopen/LoadLibrary can reuse a previously loaded image
                    # even after the Python cache is cleared. Never pretend a
                    # replacement file changed that already loaded machine code.
                    _verify_loaded_image(absolute_path)
                try:
                    before_hash = _binary_sha256(path)
                    before_state = _file_state(path)
                    library = ctypes.CDLL(absolute_path)
                    version = library.pskernels_abi_version
                    version.argtypes, version.restype = [], ctypes.c_uint32
                    if version() != ABI_VERSION:
                        raise RuntimeError("native kernel ABI version mismatch")
                    dp = ctypes.POINTER(ctypes.c_double)
                    bp = ctypes.POINTER(ctypes.c_uint8)
                    library.pskernels_grid_fit.argtypes = [
                        dp, dp, bp, ctypes.c_int64, ctypes.c_int64, dp,
                        ctypes.c_int64, ctypes.c_int64, dp, dp, dp,
                        ctypes.POINTER(ctypes.c_int64), bp, bp,
                    ]
                    library.pskernels_grid_fit.restype = ctypes.c_int32
                    if _file_state(path) != before_state or _binary_sha256(path) != before_hash:
                        _TAINTED_IMAGES.add(absolute_path)
                        raise RuntimeError("native library changed while loading; restart the worker")
                    _LOADED_IMAGES[absolute_path] = (before_hash, before_state)
                    loaded, path_used = library, absolute_path
                    break
                except (OSError, AttributeError, RuntimeError) as exc:
                    if absolute_path in _TAINTED_IMAGES:
                        raise
                    errors.append(f"{path.name}: {exc}")
            error = "; ".join(errors) if errors else (None if loaded else "native library not bundled")
            _CACHE[key] = (loaded, path_used, error)
        result = _CACHE[key]
        if result[0] is not None:
            _verify_loaded_image(result[1])
    if mode == "require" and result[0] is None:
        raise RuntimeError(f"native kernel required but unavailable: {result[2]}")
    return result


def native_status() -> dict:
    """Backend availability, not scientific or Windows validation."""
    library, path, error = _load()
    return {"mode": _mode(), "available": library is not None, "abi_version": ABI_VERSION,
            "path": path, "loaded_sha256": _LOADED_IMAGES[path][0] if path else None, "load_error": error}


def clear_native_cache() -> None:
    """Reprobe configuration; replacing loaded machine code requires restart."""
    with _LOCK:
        _CACHE.clear()


def grid_fit(
    phase: NDArray[np.float64], sensitivity: NDArray[np.float64],
    valid: NDArray[np.bool_], heights: NDArray[np.float64], min_observations: int,
) -> NativeFit | None:
    """Run one batch or return None for NumPy. The C library retains no buffers."""
    library, _, _ = _load()
    if library is None:
        return None
    phase = np.ascontiguousarray(phase, dtype=np.float64)
    sensitivity = np.ascontiguousarray(sensitivity, dtype=np.float64)
    valid = np.ascontiguousarray(valid, dtype=np.uint8)
    heights = np.ascontiguousarray(heights, dtype=np.float64)
    if phase.ndim != 2 or sensitivity.shape != phase.shape or valid.shape != phase.shape:
        raise InputError("native phase, sensitivity and validity must have identical two-dimensional shapes")
    if heights.ndim != 1 or len(heights) < 1 or not np.isfinite(heights).all():
        raise InputError("native heights must be a nonempty finite vector")
    if len(heights) % 2 != 1 or heights[len(heights) // 2] != 0 or np.any(np.diff(heights) <= 0) or not np.allclose(heights, -heights[::-1], rtol=1e-12, atol=1e-12):
        raise InputError("native heights must be an ordered symmetric grid with zero at its centre")
    if not isinstance(min_observations, (int, np.integer)) or isinstance(min_observations, (bool, np.bool_)) or min_observations < 3:
        raise InputError("native min_observations must be an integer of at least three")
    n, epochs = phase.shape
    output_height = np.empty(n, dtype=np.float64)
    gamma, offset = np.empty(n, dtype=np.float64), np.empty(n, dtype=np.float64)
    counts = np.empty(n, dtype=np.int64)
    identifiable, boundary = np.empty(n, dtype=np.uint8), np.empty(n, dtype=np.uint8)
    dp, bp = ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_uint8)
    result = library.pskernels_grid_fit(
        phase.ctypes.data_as(dp), sensitivity.ctypes.data_as(dp), valid.ctypes.data_as(bp),
        n, epochs, heights.ctypes.data_as(dp), len(heights), min_observations,
        output_height.ctypes.data_as(dp), gamma.ctypes.data_as(dp), offset.ctypes.data_as(dp),
        counts.ctypes.data_as(ctypes.POINTER(ctypes.c_int64)), identifiable.ctypes.data_as(bp), boundary.ctypes.data_as(bp),
    )
    if result != 0:
        raise RuntimeError(f"native grid kernel rejected the call (status {result})")
    return NativeFit(output_height, gamma, offset, counts, identifiable.astype(bool), boundary.astype(bool))
