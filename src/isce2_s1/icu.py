"""Embedded ISCE3 ICU branch-cut unwrapping, with a bounded in-process C ABI.

This is the ported ICU residue/tree/grass algorithm, not the quality-guided
forest in :mod:`isce2_s1.unwrap`. It requires the packaged native library and
never launches a processor, downloads code, or changes algorithms silently.
Components have independent integer-cycle gauges. Producing an array does not
establish scientific accuracy; real Sentinel-1 validation remains separate.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass, field

import numpy as np

from . import _native
from .errors import CancelledError, ProcessingError
from .unwrap import UnwrapResult

UPSTREAM_COMMIT = "edc76bfdc03259b69c265997fe24d5f2250c516d"
_F = ctypes.POINTER(ctypes.c_float)
_B = ctypes.POINTER(ctypes.c_uint8)
_U = ctypes.POINTER(ctypes.c_uint32)
_Cancel = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)


class _Config(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32), ("abi_version", ctypes.c_uint32),
        ("num_trees", ctypes.c_int32), ("max_branch_length", ctypes.c_int32),
        ("pixel_spacing_ratio", ctypes.c_float), ("minimum_coherence", ctypes.c_float),
        ("minimum_component_pixels", ctypes.c_uint32), ("seed", ctypes.c_uint32),
        ("memory_limit_bytes", ctypes.c_uint64),
    ]


class _Stats(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in (
        "input_valid_pixels", "residue_count", "algorithm_residue_count",
        "branch_cut_pixels", "output_valid_pixels", "component_count", "inconsistent_edges",
    )]


@dataclass(frozen=True)
class ICUResult(UnwrapResult):
    method: str = "icu_isce3_branch_cut"
    branch_cuts: np.ndarray | None = None
    diagnostics: dict = field(default_factory=dict)


def _library():
    lib = _native._load()
    if lib is None:
        raise ProcessingError("ICU_NOT_BUILT", "The packaged ICU native library is required; build it on the developer machine with tools/build_native.py")
    try:
        version = lib.s1_icu_version
        unwrap = lib.s1_icu_unwrap
    except AttributeError as exc:
        raise ProcessingError("ICU_NOT_BUILT", "This native binary predates the ICU port; rebuild the package native library") from exc
    version.argtypes = []
    version.restype = ctypes.c_char_p
    descriptor = version().decode("ascii")
    if f"commit={UPSTREAM_COMMIT};abi=1;" not in descriptor:
        raise ProcessingError("ICU_ABI_MISMATCH", "Packaged ICU native implementation does not match this Python API")
    unwrap.argtypes = [ctypes.c_int64, ctypes.c_int64, _F, _F, _B,
        ctypes.POINTER(_Config), _F, _U, _B, ctypes.POINTER(_Stats),
        _Cancel, ctypes.c_void_p, ctypes.POINTER(ctypes.c_char), ctypes.c_uint64]
    unwrap.restype = ctypes.c_int
    return lib, descriptor


def icu_backend_info():
    """Report this explicit backend's version; do not trigger a build/fallback."""
    _, version = _library()
    return {"available": True, "backend": "icu_isce3_branch_cut", "version": version,
            "upstream_commit": UPSTREAM_COMMIT, "scientific_acceptance": False}


def _integer(name, value, low, high):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)) or not low <= value <= high:
        raise ProcessingError("UNWRAP_CONFIG", f"{name} must be an integer in [{low}, {high}]")
    return int(value)


def _number(name, value, low, high):
    if isinstance(value, (bool, np.bool_)) or not np.isscalar(value):
        raise ProcessingError("UNWRAP_CONFIG", f"{name} must be a finite number in [{low}, {high}]")
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ProcessingError("UNWRAP_CONFIG", f"{name} must be numeric") from exc
    if not np.isfinite(value) or not low <= value <= high:
        raise ProcessingError("UNWRAP_CONFIG", f"{name} must be in [{low}, {high}]")
    return value


def icu_unwrap(phase, coherence, *, valid=None, minimum_coherence=0.3,
               minimum_component_pixels=16, num_trees=7, max_branch_length=64,
               pixel_spacing_ratio=1.0, seed=0, max_pixels=4_000_000,
               memory_limit_mb=1024, cancelled=None):
    """Unwrap phase with the embedded ICU residue and branch-cut solver.

    Parameters
    ----------
    phase, coherence : matching real 2-D arrays
        Radians and coherence in [0, 1]. Phase is normalized modulo 2*pi. NaN
        samples and a false ``valid`` mask are excluded. Finite coherence
        outside [0,1] at an otherwise valid pixel is an error. Exactly zero
        phase is a measurement, not a NoData sentinel.
    minimum_coherence : float, default 0.3
        Explicit support threshold. Lower-coherence pixels are excluded; the
        implementation does not bridge through them or change this threshold.
    minimum_component_pixels : int, default 16
        Components smaller than this AFTER removing cuts are excluded.
    num_trees, max_branch_length, pixel_spacing_ratio, seed
        ICU branch-tree parameters. x:y pixel spacing affects search distance.
        Unbalanced twigs remaining after the bounded search are connected to
        the nearest raster boundary. Seeded execution is serial and repeatable
        for the same build; numerical identity across toolchains is not claimed.
    max_pixels, memory_limit_mb
        Engineering limits checked before native work. The memory estimate
        includes adapter/native buffers, but is not a process RSS limit.
        This API processes one bounded raster, with no implicit tile stitching.
    cancelled : callable returning bool, optional
        Polled before allocation and within native residue/tree/component loops.
        Cancellation unwinds native RAII buffers and raises ``CancelledError``.

    Returns
    -------
    ICUResult
        Float32 phase, uint32 connected components and a Boolean cut mask.
        Excluded/cut pixels have NaN phase and component 0. Each component's
        highest-coherence pixel fixes its independent integer-cycle gauge.
        Nonzero unresolved within-component cycle defects fail closed.
        ``algorithm_residue_count`` also counts charges induced by the masked
        phase extension; ``residue_count`` counts fully valid four-pixel cells.
    """
    try:
        raw_phase, raw_coherence = np.asarray(phase), np.asarray(coherence)
    except (ValueError, TypeError) as exc:
        raise ProcessingError("UNWRAP_SHAPE", "Phase and coherence must be real rectangular arrays") from exc
    if (raw_phase.ndim != 2 or raw_coherence.shape != raw_phase.shape or
            min(raw_phase.shape, default=0) < 2 or
            np.iscomplexobj(raw_phase) or np.iscomplexobj(raw_coherence)):
        raise ProcessingError("UNWRAP_SHAPE", "Phase and coherence must be matching real 2D arrays, at least 2 by 2")
    if raw_phase.dtype.kind not in "fiu" or raw_coherence.dtype.kind not in "fiu":
        raise ProcessingError("UNWRAP_DATA", "Phase and coherence must have real numeric dtypes")
    mask = None if valid is None else np.asarray(valid, dtype=bool)
    if mask is not None and mask.shape != raw_phase.shape:
        raise ProcessingError("MASK_SHAPE", "Validity mask differs from phase shape")
    minimum_coherence = _number("minimum_coherence", minimum_coherence, 0., 1.)
    pixel_spacing_ratio = _number("pixel_spacing_ratio", pixel_spacing_ratio, 1./64., 64.)
    memory_limit_mb = _number("memory_limit_mb", memory_limit_mb, 1./1024., 8_388_608.)
    num_trees = _integer("num_trees", num_trees, 1, 64)
    max_branch_length = _integer("max_branch_length", max_branch_length, 1, 256)
    minimum_component_pixels = _integer("minimum_component_pixels", minimum_component_pixels, 1, 2**32 - 1)
    seed = _integer("seed", seed, 0, 2**32 - 1)
    max_pixels = _integer("max_pixels", max_pixels, 1, 2**31 - 1)
    if raw_phase.size > max_pixels:
        raise ProcessingError("UNWRAP_RESOURCE_LIMIT", "Raster exceeds the explicit ICU pixel budget")
    memory_bytes = int(memory_limit_mb * 1024**2)
    required_bytes = 256 * raw_phase.size + 32 * (2 * max_branch_length + 1)**2 + 1024**2
    if required_bytes > memory_bytes:
        raise ProcessingError("UNWRAP_RESOURCE_LIMIT", f"ICU working-memory estimate {required_bytes} bytes exceeds {memory_bytes} bytes")
    if cancelled is not None and not callable(cancelled):
        raise ProcessingError("UNWRAP_CONFIG", "cancelled must be callable")
    if cancelled is not None and cancelled():
        raise CancelledError()
    lib, version = _library()

    shape = raw_phase.shape
    wrapped = np.empty(shape, np.float32)
    quality = np.empty(shape, np.float32)
    support = np.empty(shape, np.uint8)
    for row in range(0, shape[0], 256):
        if cancelled is not None and cancelled():
            raise CancelledError()
        sl = np.s_[row:row + 256, :]
        p = np.asarray(raw_phase[sl], dtype=np.float64)
        q = np.asarray(raw_coherence[sl], dtype=np.float64)
        good = np.isfinite(p) & np.isfinite(q)
        if mask is not None:
            good &= mask[sl]
        if np.any(good & ((q < 0.) | (q > 1.))):
            raise ProcessingError("UNWRAP_COHERENCE", "Coherence at valid finite pixels must be in [0,1]")
        wrapped[sl] = np.remainder(np.where(good, p, 0.) + np.pi, 2. * np.pi) - np.pi
        quality[sl] = np.where(good, q, 0.)
        support[sl] = good
    output = np.empty(shape, np.float32)
    components = np.empty(shape, np.uint32)
    cuts = np.empty(shape, np.uint8)
    stats = _Stats()
    config = _Config(ctypes.sizeof(_Config), 1, num_trees, max_branch_length,
                     pixel_spacing_ratio, minimum_coherence, minimum_component_pixels,
                     seed, memory_bytes)
    callback_errors = []
    def check_cancel(_):
        try:
            return int(bool(cancelled()))
        except BaseException as exc:
            callback_errors.append(exc)
            return 1
    callback = _Cancel() if cancelled is None else _Cancel(check_cancel)
    error = ctypes.create_string_buffer(1024)
    status = lib.s1_icu_unwrap(*shape, wrapped.ctypes.data_as(_F), quality.ctypes.data_as(_F),
        support.ctypes.data_as(_B), ctypes.byref(config), output.ctypes.data_as(_F),
        components.ctypes.data_as(_U), cuts.ctypes.data_as(_B), ctypes.byref(stats),
        callback, None, error, len(error))
    if callback_errors:
        raise callback_errors[0]
    if status == 2:
        raise CancelledError()
    if status:
        codes = {1: "UNWRAP_CONFIG", 3: "UNWRAP_RESOURCE_LIMIT",
                 4: "ICU_UNRESOLVED_LOOPS", 5: "UNWRAP_EMPTY"}
        raise ProcessingError(codes.get(status, "ICU_NATIVE_ERROR"),
                              error.value.decode("utf-8", errors="replace") or f"ICU status {status}")
    if cancelled is not None and cancelled():
        raise CancelledError()
    diagnostics = {name: int(getattr(stats, name)) for name, _ in _Stats._fields_}
    diagnostics.update({"native_version": version, "upstream_commit": UPSTREAM_COMMIT,
        "scientific_acceptance": False, "working_memory_estimate_bytes": required_bytes,
        "gauge": "highest_coherence_pixel_per_component_fixed_to_wrapped_phase",
        "masked_phase_extension": "zero_phase_with_negative_coherence_no_propagation",
        "branch_cuts_excluded": True, "unbalanced_twigs_grounded": True,
        "parameters": {"minimum_coherence": minimum_coherence,
            "minimum_component_pixels": minimum_component_pixels, "num_trees": num_trees,
            "max_branch_length": max_branch_length, "pixel_spacing_ratio": pixel_spacing_ratio,
            "seed": seed}})
    return ICUResult(output, components, int(stats.residue_count), int(stats.inconsistent_edges),
                     int(stats.component_count), branch_cuts=cuts.astype(bool), diagnostics=diagnostics)


__all__ = ["ICUResult", "icu_unwrap", "icu_backend_info", "UPSTREAM_COMMIT"]
