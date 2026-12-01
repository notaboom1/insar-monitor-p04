"""Explicit ICU/tiled-ICU dispatch and a restricted quality-guided algorithm."""
from __future__ import annotations

from dataclasses import dataclass
import heapq

import numpy as np

from .errors import ProcessingError, CancelledError
from .phase import wrap_phase


def unwrap_phase(phase, quality, *, valid=None, method='icu', minimum_quality=.3,
                 max_pixels=4_000_000, memory_limit_mb=1024, cancelled=None,
                 icu_options=None, output_directory=None, tile_shape=(1024,1024),
                 overlap=64, minimum_overlap_samples=16):
    """Dispatch an explicit unwrapping algorithm without a hidden fallback."""
    if method == 'icu_tiled':
        if output_directory is None:
            raise ProcessingError('UNWRAP_OUTPUT_REQUIRED','Tiled ICU needs an explicit new output directory')
        from .icu_tiled import icu_unwrap_tiled
        return icu_unwrap_tiled(phase,quality,output_directory,valid=valid,
            minimum_coherence=minimum_quality,tile_shape=tile_shape,overlap=overlap,
            minimum_overlap_samples=minimum_overlap_samples,max_pixels=max_pixels,
            memory_limit_mb=memory_limit_mb,cancelled=cancelled,
            **({} if icu_options is None else icu_options))
    if method == 'icu':
        from .icu import icu_unwrap
        return icu_unwrap(phase, quality, valid=valid, minimum_coherence=minimum_quality,
                          max_pixels=max_pixels, memory_limit_mb=memory_limit_mb,
                          cancelled=cancelled, **({} if icu_options is None else icu_options))
    if method == 'quality_guided':
        if icu_options:
            raise ProcessingError('UNWRAP_CONFIG','ICU options cannot be used with quality_guided')
        return quality_guided_unwrap(phase, quality, valid=valid, minimum_quality=minimum_quality,
                                    reject_residues=True, max_pixels=max_pixels,cancelled=cancelled)
    raise ProcessingError('UNWRAP_METHOD','Choose icu, icu_tiled or quality_guided explicitly')


@dataclass(frozen=True)
class UnwrapResult:
    phase: np.ndarray
    components: np.ndarray
    residue_count: int
    inconsistent_edges: int
    component_count: int
    method: str = "quality_guided_spanning_forest"


def phase_residues(phase, valid=None):
    phase = np.asarray(phase, float)
    if phase.ndim != 2:
        raise ProcessingError("PHASE_SHAPE", "Phase must be two-dimensional")
    good = np.isfinite(phase)
    if valid is not None:
        good &= np.broadcast_to(np.asarray(valid, bool), phase.shape)
    cycle = (wrap_phase(phase[:-1, 1:] - phase[:-1, :-1]) +
             wrap_phase(phase[1:, 1:] - phase[:-1, 1:]) +
             wrap_phase(phase[1:, :-1] - phase[1:, 1:]) +
             wrap_phase(phase[:-1, :-1] - phase[1:, :-1]))
    cells = good[:-1, :-1] & good[:-1, 1:] & good[1:, :-1] & good[1:, 1:]
    out = np.zeros(cycle.shape, np.int8)
    out[cells] = np.rint(cycle[cells] / (2 * np.pi)).astype(np.int8)
    return out, cells


def quality_guided_unwrap(phase, quality, *, valid=None, minimum_quality=0.3,
                         reject_residues=True, max_pixels=4_000_000, cancelled=None):
    """Unwrap each four-connected component, fixing its best pixel to raw phase.

    Low-quality pixels are excluded. Component IDs must accompany outputs to a
    time-series engine: separate component offsets are undetermined multiples of
    2*pi. A boolean cancellation callback is checked during traversal.
    """
    phase, quality = np.asarray(phase, float), np.asarray(quality, float)
    if phase.ndim != 2 or quality.shape != phase.shape:
        raise ProcessingError("UNWRAP_SHAPE", "Phase and quality must be matching 2D arrays")
    if not np.isfinite(minimum_quality) or not 0 <= minimum_quality <= 1:
        raise ProcessingError("UNWRAP_CONFIG", "Minimum quality must be in [0,1]")
    if isinstance(max_pixels, bool) or not isinstance(max_pixels, int) or max_pixels < 1:
        raise ProcessingError("UNWRAP_CONFIG", "max_pixels must be a positive integer")
    if phase.size > max_pixels:
        raise ProcessingError("UNWRAP_RESOURCE_LIMIT", "Raster exceeds the explicit unwrapping pixel budget")
    mask = np.isfinite(phase) & np.isfinite(quality) & (quality >= minimum_quality) & (quality <= 1)
    if valid is not None:
        if np.shape(valid) != phase.shape:
            raise ProcessingError("MASK_SHAPE", "Validity mask shape differs")
        mask &= np.asarray(valid, bool)
    residues, _ = phase_residues(phase, mask)
    nres = int(np.count_nonzero(residues))
    if reject_residues and nres:
        raise ProcessingError("UNWRAP_RESIDUES", f"{nres} phase residues require a validated branch-cut or network-flow solver")
    out = np.full(phase.shape, np.nan, np.float64)
    labels = np.zeros(phase.shape, np.uint32)
    height, width = phase.shape
    seeds = np.flatnonzero(mask)
    seeds = seeds[np.argsort(-quality.ravel()[seeds], kind="stable")]
    component = 0
    visited = 0
    def neighbours(y, x):
        if y > 0: yield y - 1, x
        if x > 0: yield y, x - 1
        if y + 1 < height: yield y + 1, x
        if x + 1 < width: yield y, x + 1
    def push_edges(heap, y, x):
        for yy, xx in neighbours(y, x):
            if mask[yy, xx] and labels[yy, xx] == 0:
                weight = min(quality[y, x], quality[yy, xx])
                heapq.heappush(heap, (-weight, yy * width + xx, y * width + x))
    for seed in seeds:
        y, x = divmod(int(seed), width)
        if labels[y, x]:
            continue
        if cancelled is not None and cancelled():
            raise CancelledError()
        component += 1
        labels[y, x] = component
        out[y, x] = phase[y, x]
        heap = []
        push_edges(heap, y, x)
        while heap:
            _, dest, src = heapq.heappop(heap)
            yy, xx = divmod(dest, width)
            if labels[yy, xx]:
                continue
            y, x = divmod(src, width)
            out[yy, xx] = out[y, x] + wrap_phase(phase[yy, xx] - phase[y, x])
            labels[yy, xx] = component
            visited += 1
            if visited % 4096 == 0 and cancelled is not None and cancelled():
                raise CancelledError()
            push_edges(heap, yy, xx)
    # Holes can contain a nonzero loop even with no fully valid residue cell.
    inconsistent = 0
    for a, b in [((slice(None, -1), slice(None)), (slice(1, None), slice(None))),
                 ((slice(None), slice(None, -1)), (slice(None), slice(1, None)))]:
        edges = (labels[a] != 0) & (labels[a] == labels[b])
        err = out[b] - out[a] - wrap_phase(phase[b] - phase[a])
        inconsistent += int(np.count_nonzero(edges & (np.abs(err) > 1e-5)))
    if reject_residues and inconsistent:
        raise ProcessingError("UNWRAP_INCONSISTENT_LOOPS", "Phase loops around masked holes need a validated branch-cut solver")
    if component == 0:
        raise ProcessingError("UNWRAP_EMPTY", "No valid pixels meet the requested quality threshold")
    return UnwrapResult(out.astype(np.float32), labels, nres, inconsistent, component)
