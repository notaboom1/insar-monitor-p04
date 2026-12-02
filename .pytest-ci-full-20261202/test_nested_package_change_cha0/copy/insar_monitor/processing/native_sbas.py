"""Bounded SBAS mathematics for already normalized LOS interferograms in metres.

Each observation is x[secondary] - x[reference], positive towards the satellite.
Spatial referencing, phase conversion, component association and physical data QA
belong to the caller. This module performs no unwrapping or atmospheric correction.
SOLVED means an identifiable numerical estimate, never scientific acceptance.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import math
from typing import Any

import numpy as np


MAX_EPOCHS = 512
MAX_IFGS = 4096
MAX_DENSE_COVARIANCE_DIM = 512
MAX_CYCLE_MATRIX_ELEMENTS = 1_000_000
MAX_CACHED_DESIGN_ELEMENTS = 65_536


class NativeSBASContractError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class PixelInversion:
    timeseries_m: np.ndarray
    covariance_m2: np.ndarray | None
    residual_m: np.ndarray
    used_mask: np.ndarray
    status: str
    rank: int
    dof: int
    condition: float
    residual_rms_m: float
    chi_square: float | None
    variance_scale: float | None
    variance_m2: np.ndarray | None = None


@dataclass(frozen=True)
class LinearVelocityFit:
    estimate_m_per_year: float
    variance_m2_per_year2: float | None
    residual_m: np.ndarray
    used_mask: np.ndarray
    status: str
    rank: int
    dof: int
    condition: float
    residual_rms_m: float
    chi_square: float | None
    variance_scale: float | None


@dataclass(frozen=True)
class CycleClosures:
    basis: np.ndarray
    closures_m: np.ndarray
    used_mask: np.ndarray
    cycle_count: int
    network_rank: int


def _readonly(value: Any) -> np.ndarray:
    result = np.array(value, copy=True)
    result.setflags(write=False)
    return result


def _no_booleans(value: Any) -> None:
    if isinstance(value, (bool, np.bool_)):
        raise NativeSBASContractError("NUMERIC_TYPE", "booleans are not numeric observations or indices")
    if isinstance(value, (list, tuple)):
        for item in value:
            _no_booleans(item)


def _array(value: Any, name: str) -> np.ndarray:
    _no_booleans(value)
    try:
        result = np.asarray(value)
    except (ValueError, TypeError) as exc:
        raise NativeSBASContractError("ARRAY_INVALID", f"{name} must be a rectangular numeric array") from exc
    if result.dtype.kind not in "fiu":
        raise NativeSBASContractError("NUMERIC_TYPE", f"{name} must contain real numbers")
    return result


def _pairs(pairs: Any, n_epochs: int, reference_index: int = 0) -> tuple[np.ndarray, int, int]:
    if (isinstance(n_epochs, (bool, np.bool_)) or not isinstance(n_epochs, (int, np.integer))
            or not 2 <= n_epochs <= MAX_EPOCHS):
        raise NativeSBASContractError("EPOCH_COUNT", f"n_epochs must be an integer in [2, {MAX_EPOCHS}]")
    if (isinstance(reference_index, (bool, np.bool_))
            or not isinstance(reference_index, (int, np.integer)) or not 0 <= reference_index < n_epochs):
        raise NativeSBASContractError("REFERENCE_INDEX", "reference_index must identify an existing epoch")
    source = _array(pairs, "pairs")
    if source.size == 0 and source.shape == (0,):
        source = np.empty((0, 2), dtype=np.int64)
    if source.ndim != 2 or source.shape[1] != 2 or len(source) > MAX_IFGS:
        raise NativeSBASContractError("PAIR_SHAPE", f"pairs must have shape [M,2], M <= {MAX_IFGS}")
    if source.dtype.kind not in "iu":
        raise NativeSBASContractError("PAIR_TYPE", "pair indices must be integers")
    if np.any(source < 0) or np.any(source >= n_epochs) or np.any(source[:, 0] >= source[:, 1]):
        raise NativeSBASContractError("PAIR_ORDER", "each pair must satisfy 0 <= first < second < n_epochs")
    if len({tuple(row) for row in source.tolist()}) != len(source):
        raise NativeSBASContractError("DUPLICATE_PAIR", "duplicate interferogram pairs are not independent observations")
    return np.array(source, dtype=np.int64, copy=True), int(n_epochs), int(reference_index)


def _design(pairs: np.ndarray, n_epochs: int, reference_index: int) -> np.ndarray:
    full = np.zeros((len(pairs), n_epochs), dtype=float)
    full[np.arange(len(pairs)), pairs[:, 0]] = -1.0
    full[np.arange(len(pairs)), pairs[:, 1]] = 1.0
    return np.delete(full, reference_index, axis=1)


def build_design_matrix(pairs: Any, n_epochs: int, reference_index: int = 0) -> np.ndarray:
    """Return A[M,N-1], columns in epoch order excluding the fixed reference epoch."""
    indices, n_epochs, reference_index = _pairs(pairs, n_epochs, reference_index)
    return _readonly(_design(indices, n_epochs, reference_index))


def _mask(valid: Any, count: int) -> np.ndarray:
    if valid is None:
        return np.ones(count, dtype=bool)
    try:
        source = np.asarray(valid)
    except (ValueError, TypeError) as exc:
        raise NativeSBASContractError("MASK_INVALID", "valid must be a boolean vector matching observations") from exc
    if source.dtype.kind != "b" or source.shape != (count,):
        raise NativeSBASContractError("MASK_INVALID", "valid must be a boolean vector matching observations")
    return np.array(source, copy=True)


def _observations(value: Any, count: int, valid: Any) -> tuple[np.ndarray, np.ndarray]:
    source = _array(value, "observations_m")
    if source.shape != (count,):
        raise NativeSBASContractError("OBSERVATION_SHAPE", "observations_m must have one value per pair")
    used = _mask(valid, count)
    result = np.array(source, dtype=float, copy=True)
    if not np.isfinite(result[used]).all():
        raise NativeSBASContractError("OBSERVATION_NONFINITE", "nonfinite observations require an explicit false validity mask")
    return result, used


def _network_rank(pairs: np.ndarray, n_epochs: int) -> int:
    return _cached_network_rank(n_epochs, pairs.astype(np.int64, copy=False).tobytes())


@lru_cache(maxsize=32)
def _cached_network_rank(n_epochs: int, pair_bytes: bytes) -> int:
    pairs = np.frombuffer(pair_bytes, dtype=np.int64).reshape((-1, 2))
    parent = list(range(n_epochs))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    rank = 0
    for a, b in pairs:
        ra, rb = root(int(a)), root(int(b))
        if ra != rb:
            parent[rb] = ra
            rank += 1
    return rank


def _condition_limit(value: Any) -> float:
    if (isinstance(value, (bool, np.bool_))
            or not isinstance(value, (int, float, np.integer, np.floating))):
        raise NativeSBASContractError("CONDITION_LIMIT", "max_condition must be finite and greater than one")
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise NativeSBASContractError("CONDITION_LIMIT", "max_condition must be finite and greater than one") from exc
    if not math.isfinite(result) or result <= 1:
        raise NativeSBASContractError("CONDITION_LIMIT", "max_condition must be finite and greater than one")
    return result


def _noise_factor(covariance: Any, used: np.ndarray, mode: str) -> np.ndarray | None:
    if mode not in ("provided", "residual_iid", "none"):
        raise NativeSBASContractError("UNCERTAINTY_MODE", "mode must be provided, residual_iid or none")
    if mode != "provided":
        if covariance is not None:
            raise NativeSBASContractError("COVARIANCE_MODE", "supplied covariance requires mode='provided'")
        return None
    if covariance is None:
        raise NativeSBASContractError("COVARIANCE_REQUIRED", "provided mode requires covariance in metres squared")
    source = _array(covariance, "covariance_m2")
    m = len(used)
    if source.shape not in ((m,), (m, m)):
        raise NativeSBASContractError("COVARIANCE_SHAPE", "covariance must be a variance vector [M] or full matrix [M,M]")
    if source.ndim == 2 and m > MAX_DENSE_COVARIANCE_DIM:
        raise NativeSBASContractError("COVARIANCE_LIMIT", f"dense covariance supports at most {MAX_DENSE_COVARIANCE_DIM} observations")
    c = np.array(source, dtype=float, copy=True)
    if not np.isfinite(c).all():
        raise NativeSBASContractError("COVARIANCE_NONFINITE", "the supplied covariance must be finite, including masked rows")
    if c.ndim == 1:
        if np.any(c <= 0):
            raise NativeSBASContractError("COVARIANCE_NOT_PD", "every supplied variance must be strictly positive")
        return np.sqrt(c[used])
    if not m:
        return c
    tolerance = 64 * np.finfo(float).eps * m * float(np.max(np.abs(c)))
    if np.max(np.abs(c-c.T)) > tolerance:
        raise NativeSBASContractError("COVARIANCE_ASYMMETRIC", "covariance must be symmetric")
    c = c * 0.5 + c.T * 0.5
    try:
        full_factor = np.linalg.cholesky(c)
        return full_factor if used.all() else np.linalg.cholesky(c[np.ix_(used, used)])
    except np.linalg.LinAlgError as exc:
        raise NativeSBASContractError("COVARIANCE_NOT_PD", "full covariance must be positive definite; no jitter is added") from exc


@lru_cache(maxsize=8)
def _cached_svd(shape: tuple[int, int], data: bytes) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Reuse only small, exact unweighted designs; immutable bytes/factors own the cache."""
    a = np.frombuffer(data, dtype=np.float64).reshape(shape)
    return tuple(_readonly(item) for item in np.linalg.svd(a, full_matrices=False))


def _solve(a: np.ndarray, y: np.ndarray, factor: np.ndarray | None, mode: str,
           max_condition: float) -> tuple:
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        if factor is None:
            aw, yw = a, y
        elif factor.ndim == 1:
            aw, yw = a / factor[:, None], y / factor
        else:
            aw, yw = np.linalg.solve(factor, a), np.linalg.solve(factor, y)
    if not np.isfinite(aw).all() or not np.isfinite(yw).all():
        raise NativeSBASContractError("NUMERICAL_RANGE", "whitening exceeds the supported floating-point range")
    try:
        if factor is None and aw.size <= MAX_CACHED_DESIGN_ELEMENTS:
            u, singular, vt = _cached_svd(aw.shape, aw.astype(np.float64, copy=False).tobytes())
        else:
            u, singular, vt = np.linalg.svd(aw, full_matrices=False)
    except np.linalg.LinAlgError:
        return None, None, None, 0, len(y), math.inf, math.nan, None, None
    tolerance = np.finfo(float).eps * max(aw.shape) * singular[0]
    rank = int(np.count_nonzero(singular > tolerance))
    condition = float(singular[0] / singular[-1]) if singular[-1] > 0 else math.inf
    dof = len(y) - rank
    if rank < a.shape[1] or condition > max_condition:
        return None, None, None, rank, dof, condition, math.nan, None, None
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        v_scaled = vt.T / singular
        estimate = v_scaled @ (u.T @ yw)
        residual = y - a @ estimate
        peak = float(np.max(np.abs(residual)))
        rms = peak * float(np.sqrt(np.mean((residual / peak)**2))) if peak else 0.0
        covariance = None
        chi_square = None
        scale = None
        if mode == "provided":
            whitened_residual = yw - aw @ estimate
            chi_square = float(whitened_residual @ whitened_residual)
            scale = 1.0
        elif mode == "residual_iid" and dof > 0:
            scale = float((residual @ residual) / dof)
        if scale is not None:
            covariance = (v_scaled @ v_scaled.T) * scale
    if (not np.isfinite(estimate).all() or not np.isfinite(residual).all() or not math.isfinite(rms)
            or (covariance is not None and not np.isfinite(covariance).all())
            or (chi_square is not None and not math.isfinite(chi_square))
            or (scale is not None and not math.isfinite(scale))):
        raise NativeSBASContractError("NUMERICAL_RANGE", "the estimate exceeds the supported floating-point range")
    return estimate, covariance, residual, rank, dof, condition, rms, chi_square, scale


def _use_sparse_backend(pairs: Any, n_epochs: Any, backend: str, policy: Any) -> bool:
    if backend not in ("auto", "dense", "sparse"):
        raise NativeSBASContractError("BACKEND_INVALID", "backend must be auto, dense or sparse")
    if backend == "dense":
        if policy is not None:
            raise NativeSBASContractError("SPARSE_POLICY_INVALID", "a sparse policy cannot be ignored by backend='dense'")
        return False
    if backend == "sparse" or policy is not None:
        return True
    try:
        count = len(pairs)
    except TypeError:
        count = 0
    return (isinstance(n_epochs, (int, np.integer)) and not isinstance(n_epochs, (bool, np.bool_))
            and n_epochs > 256) or count > 512


def invert_pixel(observations_m: Any, pairs: Any, n_epochs: int, reference_index: int = 0,
                 valid: Any = None, covariance_m2: Any = None, uncertainty_mode: str = "residual_iid",
                 max_condition: float = 1e8, *, backend: str = "auto", sparse_policy: Any = None) -> PixelInversion:
    """Estimate all N epochs with one fixed temporal gauge and explicit masks.

    provided: known full SPD covariance, or a vector declaring independent errors.
    residual_iid: unweighted OLS and conditional residual-derived noise variance.
    none: unweighted OLS without uncertainty. A tree has no residual variance
    estimate; known provided covariance can still be propagated on a tree.
    auto uses the budgeted sparse backend for >256 epochs or >512 IFGs. Large
    networks default to exact diagonal temporal uncertainty, not dense NxN C.
    """
    if _use_sparse_backend(pairs, n_epochs, backend, sparse_policy):
        from .native_sbas_sparse import invert_pixel_sparse
        return invert_pixel_sparse(observations_m, pairs, n_epochs, reference_index, valid,
                                   covariance_m2, uncertainty_mode, max_condition, policy=sparse_policy)
    indices, n_epochs, reference_index = _pairs(pairs, n_epochs, reference_index)
    y, used = _observations(observations_m, len(indices), valid)
    limit = _condition_limit(max_condition)
    factor = _noise_factor(covariance_m2, used, uncertainty_mode)
    rank = _network_rank(indices[used], n_epochs)
    dof = int(used.sum()) - rank
    ts = np.full(n_epochs, np.nan)
    residual = np.full(len(y), np.nan)
    covariance = None
    condition, rms, chi, scale = math.inf, math.nan, None, None
    status = "NO_DATA" if not used.any() else "DISCONNECTED"
    if rank == n_epochs - 1:
        a = _design(indices[used], n_epochs, reference_index)
        estimate, c, r, rank, dof, condition, rms, chi, scale = _solve(a, y[used], factor, uncertainty_mode, limit)
        status = "ILL_CONDITIONED" if estimate is None else "SOLVED"
        if estimate is not None:
            nonref = np.arange(n_epochs) != reference_index
            ts[reference_index] = 0.0
            ts[nonref] = estimate
            residual[used] = r
            if c is not None:
                covariance = np.zeros((n_epochs, n_epochs))
                covariance[np.ix_(nonref, nonref)] = c
                covariance = _readonly(covariance)
    return PixelInversion(_readonly(ts), covariance, _readonly(residual), _readonly(used),
                          status, rank, dof, condition, rms, chi, scale,
                          _readonly(np.diag(covariance)) if covariance is not None else None)


def fit_linear_velocity(observations_m: Any, pairs: Any, times_years: Any, valid: Any = None,
                        covariance_m2: Any = None, uncertainty_mode: str = "residual_iid",
                        max_condition: float = 1e8, *, backend: str = "auto", sparse_policy: Any = None) -> LinearVelocityFit:
    """Fit y_ij = velocity * (t_j-t_i) directly, preserving IFG covariance.

    Requires the same connected acquisition scope as invert_pixel. The linear
    model has its own M-1 residual degrees of freedom, including for a tree.
    It is a model-conditioned trend, not MintPy's default OLS time-series fit.
    """
    times = _array(times_years, "times_years")
    if times.ndim != 1:
        raise NativeSBASContractError("TIME_SHAPE", "times_years must be a one-dimensional chronological vector")
    if _use_sparse_backend(pairs, len(times), backend, sparse_policy):
        from .native_sbas_sparse import fit_linear_velocity_sparse
        return fit_linear_velocity_sparse(observations_m, pairs, times_years, valid,
            covariance_m2, uncertainty_mode, max_condition, policy=sparse_policy)
    indices, n_epochs, _ = _pairs(pairs, len(times))
    times = np.array(times, dtype=float, copy=True)
    with np.errstate(over="ignore", invalid="ignore"):
        dt = np.diff(times)
    if not np.isfinite(times).all() or not np.isfinite(dt).all() or np.any(dt <= 0):
        raise NativeSBASContractError("TIME_ORDER", "times_years must be finite and strictly increasing")
    y, used = _observations(observations_m, len(indices), valid)
    limit = _condition_limit(max_condition)
    factor = _noise_factor(covariance_m2, used, uncertainty_mode)
    network_rank = _network_rank(indices[used], n_epochs)
    residual = np.full(len(y), np.nan)
    estimate, variance, rank = math.nan, None, 0
    dof, condition, rms, chi, scale = int(used.sum()), math.inf, math.nan, None, None
    status = "NO_DATA" if not used.any() else "DISCONNECTED"
    if network_rank == n_epochs - 1:
        a = (times[indices[used, 1]] - times[indices[used, 0]])[:, None]
        x, c, r, rank, dof, condition, rms, chi, scale = _solve(a, y[used], factor, uncertainty_mode, limit)
        status = "ILL_CONDITIONED" if x is None else "SOLVED"
        if x is not None:
            estimate = float(x[0])
            variance = float(c[0, 0]) if c is not None else None
            residual[used] = r
    return LinearVelocityFit(estimate, variance, _readonly(residual), _readonly(used), status,
                             rank, dof, condition, rms, chi, scale)


def fundamental_cycle_matrix(pairs: Any, n_epochs: int, valid: Any = None) -> np.ndarray:
    """Return a deterministic spanning-forest cycle basis C with C @ A = 0.

    Coefficients refer to the original IFG order, including zero masked columns.
    Individual closures depend on the chosen spanning tree; no ambiguity repair
    or accuracy decision is inferred from zero closure.
    """
    indices, n_epochs, _ = _pairs(pairs, n_epochs)
    used = _mask(valid, len(indices))
    rank = _network_rank(indices[used], n_epochs)
    count = int(used.sum()) - rank
    if count * len(indices) > MAX_CYCLE_MATRIX_ELEMENTS:
        raise NativeSBASContractError("CYCLE_LIMIT", "the requested explicit cycle matrix exceeds its bounded size")
    return _cached_cycle_matrix(n_epochs, indices.tobytes(), used.tobytes(), count)


@lru_cache(maxsize=8)
def _cached_cycle_matrix(n_epochs: int, pair_bytes: bytes, mask_bytes: bytes, count: int) -> np.ndarray:
    indices = np.frombuffer(pair_bytes, dtype=np.int64).reshape((-1, 2))
    used = np.frombuffer(mask_bytes, dtype=bool)
    basis = np.zeros((count, len(indices)), dtype=np.int8)
    adjacency: list[list[tuple[int, int, int]]] = [[] for _ in range(n_epochs)]
    row = 0
    for edge in np.flatnonzero(used):
        start, end = map(int, indices[edge])
        # Existing forest path start -> end; coefficients follow IFG directions.
        previous = {start: None}
        queue = [start]
        for node in queue:
            if end in previous:
                break
            for neighbor, tree_edge, sign in adjacency[node]:
                if neighbor not in previous:
                    previous[neighbor] = (node, tree_edge, sign)
                    queue.append(neighbor)
        if end not in previous:
            adjacency[start].append((end, int(edge), 1))
            adjacency[end].append((start, int(edge), -1))
            continue
        basis[row, edge] = 1
        node = end
        while node != start:
            parent, tree_edge, sign = previous[node]
            basis[row, tree_edge] = -sign
            node = parent
        row += 1
    return _readonly(basis)


def fundamental_cycle_closures(observations_m: Any, pairs: Any, n_epochs: int,
                               valid: Any = None) -> CycleClosures:
    """Evaluate unwrapped metric closures, retaining explicit masked-edge identity."""
    indices, n_epochs, _ = _pairs(pairs, n_epochs)
    y, used = _observations(observations_m, len(indices), valid)
    basis = fundamental_cycle_matrix(indices, n_epochs, used)
    closures = basis[:, used] @ y[used]
    if not np.isfinite(closures).all():
        raise NativeSBASContractError("NUMERICAL_RANGE", "closure exceeds the supported floating-point range")
    return CycleClosures(basis, _readonly(closures), _readonly(used), len(basis),
                         _network_rank(indices[used], n_epochs))
