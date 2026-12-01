"""Resource-budgeted SBAS least squares, without dense large-network designs.

Diagonal-noise estimates use LSMR on a sparse weighted incidence matrix. Exact
selected variances are obtained from unit right-hand-side solves, never from a
stochastic diagonal approximation. ``exact`` here means the specified linear
model evaluated to checked numerical tolerances, not exact arithmetic or physical
validation. Dense correlated input covariance is an explicit, budgeted SVD path.
The workspace budget covers conservative algorithm allocations, not an OS RSS
limit on Python, SciPy or their native allocators. No I/O or SAR processing occurs.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import math
from threading import RLock
from typing import Any

import numpy as np

from .native_sbas import (
    NativeSBASContractError, PixelInversion, LinearVelocityFit,
    _array, _condition_limit, _mask, _observations, _readonly, _solve,
)


@dataclass(frozen=True)
class SparseSBASPolicy:
    max_workspace_bytes: int = 256 * 1024**2
    covariance_output: str = "auto"
    covariance_indices: tuple[int, ...] | None = None
    max_iterations: int = 10_000
    atol: float = 1e-12
    btol: float = 1e-12
    covariance_rtol: float = 1e-8
    max_covariance_solves: int = 4096

    def __post_init__(self):
        for name in ("max_workspace_bytes", "max_iterations", "max_covariance_solves"):
            value = getattr(self, name)
            if type(value) is not int or not 1 <= value <= 2**63 - 1:
                _fail("SPARSE_POLICY_INVALID", f"{name} must be a positive bounded integer")
        if self.covariance_output not in ("auto", "none", "diagonal", "full"):
            _fail("SPARSE_POLICY_INVALID", "covariance_output must be auto, none, diagonal or full")
        for name in ("atol", "btol", "covariance_rtol"):
            value = getattr(self, name)
            if type(value) not in (int, float) or not 0 < value <= 1e-2 or not math.isfinite(value):
                _fail("SPARSE_POLICY_INVALID", f"{name} must be finite and within (0, 0.01]")
        if self.covariance_indices is not None:
            selected = self.covariance_indices
            if (not isinstance(selected, (tuple, list)) or not selected
                    or any(type(item) is not int or item < 0 for item in selected)
                    or len(set(selected)) != len(selected)
                    or self.covariance_output in ("none", "full")):
                _fail("COVARIANCE_SELECTION_INVALID", "unique nonnegative indices require diagonal/auto output")
            object.__setattr__(self, "covariance_indices", tuple(selected))


@dataclass(frozen=True)
class SparsePixelInversion(PixelInversion):
    variance_m2: np.ndarray | None = None
    condition_kind: str = "CONSERVATIVE_GRAPH_BOUND"
    solver_iterations: int = 0
    solver_stop_code: int = 0
    workspace_estimate_bytes: int = 0
    covariance_method: str = "NOT_COMPUTED"


@dataclass(frozen=True)
class SparseCycleClosures:
    closures_m: np.ndarray
    used_mask: np.ndarray
    cycle_count: int
    network_rank: int


def _fail(code, message):
    raise NativeSBASContractError(code, message)


def _policy(value):
    if value is None:
        return SparseSBASPolicy()
    if not isinstance(value, SparseSBASPolicy):
        _fail("SPARSE_POLICY_INVALID", "policy must be a SparseSBASPolicy")
    return value


def _budget(required, policy, code="SPARSE_RESOURCE_LIMIT"):
    if required > policy.max_workspace_bytes:
        _fail(code, f"estimated workspace {required} exceeds budget {policy.max_workspace_bytes} bytes")


def _pairs(pairs, n_epochs, reference_index, policy):
    if (isinstance(n_epochs, (bool, np.bool_)) or not isinstance(n_epochs, (int, np.integer))
            or not 2 <= n_epochs <= np.iinfo(np.int64).max):
        _fail("EPOCH_COUNT", "n_epochs must be an integer >= 2 within index range")
    if (isinstance(reference_index, (bool, np.bool_))
            or not isinstance(reference_index, (int, np.integer)) or not 0 <= reference_index < n_epochs):
        _fail("REFERENCE_INDEX", "reference_index must identify an existing epoch")
    try:
        count = len(pairs)
    except TypeError:
        _fail("PAIR_SHAPE", "pairs must have shape [M,2]")
    # Includes array copies, sparse indices, graph traversal and solver vectors.
    base = 512 * (int(n_epochs) + count) + 4096
    _budget(base, policy)
    source = _array(pairs, "pairs")
    if source.size == 0 and source.shape == (0,):
        source = np.empty((0, 2), dtype=np.int64)
    if source.ndim != 2 or source.shape[1] != 2:
        _fail("PAIR_SHAPE", "pairs must have shape [M,2]")
    if source.dtype.kind not in "iu":
        _fail("PAIR_TYPE", "pair indices must be integers")
    if np.any(source < 0) or np.any(source >= n_epochs) or np.any(source[:, 0] >= source[:, 1]):
        _fail("PAIR_ORDER", "each pair must satisfy 0 <= first < second < n_epochs")
    order = np.lexsort((source[:, 1], source[:, 0]))
    if len(order) > 1 and np.any(np.all(source[order[1:]] == source[order[:-1]], axis=1)):
        _fail("DUPLICATE_PAIR", "duplicate interferogram pairs are not independent observations")
    return np.array(source, dtype=np.int64, copy=True), int(n_epochs), int(reference_index), base


_LOCK = RLock()
_CACHE = OrderedDict()
_TOPOLOGY_CACHE = OrderedDict()
_CACHE_BYTES = 64 * 1024**2
_TOPOLOGY_BYTES = 8 * 1024**2
_CACHE_USED = 0
_TOPOLOGY_USED = 0
_CACHE_HITS = 0
_CACHE_MISSES = 0


def clear_sparse_cache():
    """Release bounded process-local caches; useful for worker job boundaries."""
    global _CACHE_USED, _TOPOLOGY_USED, _CACHE_HITS, _CACHE_MISSES
    with _LOCK:
        _CACHE.clear()
        _TOPOLOGY_CACHE.clear()
        _CACHE_USED = _TOPOLOGY_USED = _CACHE_HITS = _CACHE_MISSES = 0


def sparse_cache_info():
    with _LOCK:
        return {"entries": len(_CACHE), "bytes": _CACHE_USED, "max_bytes": _CACHE_BYTES,
                "topology_entries": len(_TOPOLOGY_CACHE), "topology_bytes": _TOPOLOGY_USED,
                "topology_max_bytes": _TOPOLOGY_BYTES, "hits": _CACHE_HITS, "misses": _CACHE_MISSES}


def _topology(indices, n, used):
    """Cache a spanning forest, never a dense cycle-by-edge matrix."""
    global _TOPOLOGY_USED
    key = (n, indices.tobytes(), used.tobytes())
    with _LOCK:
        if key in _TOPOLOGY_CACHE:
            result, _ = _TOPOLOGY_CACHE.pop(key)
            _TOPOLOGY_CACHE[key] = (result, _)
            return result
        parent = np.arange(n)
        sizes = np.ones(n, dtype=np.int64)
        adjacency = [[] for _ in range(n)]
        chords = []
        rank = 0

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = int(parent[i])
            return i

        for edge in np.flatnonzero(used):
            first, second = map(int, indices[edge])
            a, b = find(first), find(second)
            if a == b:
                chords.append(edge)
                continue
            if sizes[a] < sizes[b]:
                a, b = b, a
            parent[b] = a
            sizes[a] += sizes[b]
            rank += 1
            adjacency[first].append((second, int(edge), 1))
            adjacency[second].append((first, int(edge), -1))
        seen = np.zeros(n, dtype=bool)
        traversal = []
        for root in range(n):
            if seen[root]:
                continue
            seen[root] = True
            queue = [root]
            for node in queue:
                for child, edge, sign in adjacency[node]:
                    if not seen[child]:
                        seen[child] = True
                        queue.append(child)
                        traversal.append((child, node, edge, sign))
        tree = _readonly(np.asarray(traversal, dtype=np.int64).reshape((-1, 4)))
        chord_array = _readonly(np.asarray(chords, dtype=np.int64))
        result = (rank, tree, chord_array)
        size = len(key[1]) + len(key[2]) + tree.nbytes + chord_array.nbytes + 1024
        if size <= _TOPOLOGY_BYTES:
            while _TOPOLOGY_CACHE and (_TOPOLOGY_USED + size > _TOPOLOGY_BYTES or len(_TOPOLOGY_CACHE) >= 32):
                _, (_, removed) = _TOPOLOGY_CACHE.popitem(last=False)
                _TOPOLOGY_USED -= removed
            _TOPOLOGY_CACHE[key] = (result, size)
            _TOPOLOGY_USED += size
        return result


def sparse_network_rank(pairs, n_epochs, valid=None, *, policy=None):
    policy = _policy(policy)
    indices, n, _, _ = _pairs(pairs, n_epochs, 0, policy)
    return _topology(indices, n, _mask(valid, len(indices)))[0]


def build_sparse_design_matrix(pairs, n_epochs, reference_index=0, *, policy=None):
    """Return CSR [M,N-1]; its at most 2M stored coefficients are read-only."""
    policy = _policy(policy)
    indices, n, ref, _ = _pairs(pairs, n_epochs, reference_index, policy)
    return _incidence(indices, n, ref)


def _incidence(indices, n, ref):
    from scipy.sparse import csr_matrix
    columns = indices.ravel()
    rows = np.repeat(np.arange(len(indices)), 2)
    signs = np.tile(np.array([-1., 1.]), len(indices))
    retained = columns != ref
    reduced = columns[retained] - (columns[retained] > ref)
    a = csr_matrix((signs[retained], (rows[retained], reduced)), shape=(len(indices), n - 1))
    for item in (a.data, a.indices, a.indptr):
        item.setflags(write=False)
    return a


def sparse_cycle_closures(observations_m, pairs, n_epochs, valid=None, *, policy=None):
    policy = _policy(policy)
    indices, n, _, _ = _pairs(pairs, n_epochs, 0, policy)
    y, used = _observations(observations_m, len(indices), valid)
    rank, tree, chords = _topology(indices, n, used)
    potential = np.zeros(n)
    with np.errstate(over="ignore", invalid="ignore"):
        for node, parent, edge, sign in tree:
            potential[node] = potential[parent] + sign * y[edge]
        closure = y[chords] - (potential[indices[chords, 1]] - potential[indices[chords, 0]])
    if not np.isfinite(closure).all():
        _fail("NUMERICAL_RANGE", "closure exceeds supported floating-point range")
    return SparseCycleClosures(_readonly(closure), _readonly(used), len(chords), rank)


def _noise_source(covariance, m, mode, base, policy):
    if mode not in ("provided", "residual_iid", "none"):
        _fail("UNCERTAINTY_MODE", "mode must be provided, residual_iid or none")
    if mode != "provided":
        if covariance is not None:
            _fail("COVARIANCE_MODE", "supplied covariance requires mode='provided'")
        return None
    if covariance is None:
        _fail("COVARIANCE_REQUIRED", "provided mode requires covariance in metres squared")
    source = _array(covariance, "covariance_m2")
    if source.shape not in ((m,), (m, m)):
        _fail("COVARIANCE_SHAPE", "covariance must be variance vector [M] or full matrix [M,M]")
    _budget(base + source.size * 16, policy, "COVARIANCE_RESOURCE_LIMIT")
    source = np.array(source, dtype=np.float64, copy=True)
    if not np.isfinite(source).all():
        _fail("COVARIANCE_NONFINITE", "all supplied covariance entries must be finite, including masked rows")
    if source.ndim == 1 and np.any(source <= 0):
        _fail("COVARIANCE_NOT_PD", "every supplied variance must be strictly positive")
    return source


def _full_factor(source):
    if not len(source):
        return source
    tolerance = 64 * np.finfo(float).eps * len(source) * float(np.max(np.abs(source)))
    if np.max(np.abs(source - source.T)) > tolerance:
        _fail("COVARIANCE_ASYMMETRIC", "covariance must be symmetric")
    try:
        return np.linalg.cholesky(source * .5 + source.T * .5)
    except np.linalg.LinAlgError:
        _fail("COVARIANCE_NOT_PD", "full covariance must be positive definite; no jitter is added")


def _output_selection(n, ref, mode, policy):
    selected = policy.covariance_indices
    if selected is not None and any(item >= n for item in selected):
        _fail("COVARIANCE_SELECTION_INVALID", "a selected epoch is outside the network")
    output = policy.covariance_output
    if output == "auto":
        output = "full" if n <= 256 and selected is None else "diagonal"
    if mode == "none" or output == "none":
        return "none", np.empty(0, dtype=int)
    epochs = np.arange(n) if selected is None else np.asarray(selected, dtype=int)
    epochs = epochs[epochs != ref]
    return output, epochs


@dataclass
class _Prepared:
    rank: int
    dof: int
    condition: float
    condition_kind: str
    workspace: int
    network_rank: int = 0
    a: Any = None
    row_scale: np.ndarray | None = None
    dense_transform: np.ndarray | None = None
    noise_factor: np.ndarray | None = None
    base_covariance: np.ndarray | None = None
    base_variance: np.ndarray | None = None
    covariance_method: str = "NOT_COMPUTED"


def _graph_bound(indices, n, ref, weights):
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import dijkstra
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        resistance = 1.0 / weights
    if not np.isfinite(resistance).all():
        return math.inf
    # Every reference-to-node path bounds its effective resistance. Thus
    # trace(L^-1) <= sum(shortest path resistance), and lambda_min >= 1/trace.
    graph = coo_matrix((np.tile(resistance, 2),
                       (np.r_[indices[:, 0], indices[:, 1]], np.r_[indices[:, 1], indices[:, 0]])),
                      shape=(n, n)).tocsr()
    distances = dijkstra(graph, directed=False, indices=ref)
    degree = (np.bincount(indices[:, 0], weights=weights, minlength=n)
              + np.bincount(indices[:, 1], weights=weights, minlength=n))
    to_ref = np.zeros(n)
    a = indices[:, 0] == ref
    b = indices[:, 1] == ref
    np.add.at(to_ref, indices[a, 1], weights[a])
    np.add.at(to_ref, indices[b, 0], weights[b])
    row_sums = 2 * degree - to_ref
    row_sums[ref] = 0
    with np.errstate(over="ignore", invalid="ignore"):
        bound2 = float(np.max(row_sums) * np.sum(distances))
    return math.sqrt(bound2) if math.isfinite(bound2) else math.inf


def _checked_lsmr(a, y, policy, condition, *, transpose_rhs=False):
    from scipy.sparse.linalg import lsmr
    # A variance column must solve the consistent transpose system much more
    # accurately than an ordinary noisy observation fit. LSMR's backward-error
    # tolerance includes ||A||*||z||; a loose atol can stop before the checked
    # absolute unit-RHS residual is small enough, even on an invertible tree.
    tol = (min(policy.atol, 4 * np.finfo(float).eps,
               policy.covariance_rtol / (32 * max(condition, 1)))
           if transpose_rhs else policy.atol)
    result = lsmr(a, y, atol=tol, btol=min(policy.btol, tol), conlim=0,
                  maxiter=policy.max_iterations, damp=0.0)
    x, stop, iterations = result[:3]
    if stop not in (0, 1, 2, 4, 5) or not np.isfinite(x).all():
        return None, int(stop), int(iterations)
    residual = y - a @ x
    normr = float(np.linalg.norm(residual))
    if transpose_rhs:
        # Full row rank makes this an exactly consistent minimum-norm problem.
        okay = math.isfinite(normr) and normr <= policy.covariance_rtol / (8 * max(condition, 1))
    else:
        norm_a = float(np.linalg.norm(a.data))
        norm_y, norm_x = float(np.linalg.norm(y)), float(np.linalg.norm(x))
        gradient = float(np.linalg.norm(a.T @ residual))
        tolerance = max(policy.atol, 64 * np.finfo(float).eps)
        okay = (math.isfinite(normr) and math.isfinite(gradient)
                and (normr <= 16 * (tolerance * norm_a * norm_x + policy.btol * norm_y)
                     or gradient <= 16 * tolerance * norm_a * normr))
    return (x if okay else None), int(stop), int(iterations)


def _sparse_covariance(model, n, ref, scale, output, epochs, policy):
    """Unit RHS solves retain all correlations in the underlying model."""
    if output == "none" or not len(epochs):
        if output != "none":
            diagonal = np.full(n, np.nan)
            diagonal[ref] = 0
            model.base_variance = _readonly(diagonal)
        return
    if len(epochs) > policy.max_covariance_solves:
        _fail("COVARIANCE_WORK_LIMIT", "requested exact variances exceed max_covariance_solves")
    from scipy.sparse.linalg import splu
    reduced = epochs - (epochs > ref)
    vector_bytes = n * 32
    output_bytes = (n * n * 24 if output == "full" else n * 32)
    _budget(model.workspace + vector_bytes + output_bytes, policy, "COVARIANCE_RESOURCE_LIMIT")
    # Conservative dense-fill bound for SuperLU, including sparse work arrays.
    factor_estimate = model.workspace + output_bytes + 96 * (n - 1)**2
    numerical_safe = np.finfo(float).eps * model.condition**2 <= policy.covariance_rtol / 8
    use_factor = factor_estimate <= policy.max_workspace_bytes and numerical_safe
    diagonal = np.full(n, np.nan)
    diagonal[ref] = 0
    covariance = np.zeros((n, n)) if output == "full" else None
    if use_factor:
        laplacian = (model.a.T @ model.a).tocsc()
        try:
            factor = splu(laplacian, permc_spec="MMD_AT_PLUS_A", options={"Equil": False})
        except RuntimeError:
            _fail("COVARIANCE_NUMERICAL_FAILURE", "weighted Laplacian could not be factored without regularization")
        model.workspace = max(model.workspace, factor_estimate)
        absolute_laplacian = np.abs(laplacian)
        for epoch, index in zip(epochs, reduced):
            rhs = np.zeros(n - 1)
            rhs[index] = 1
            column = factor.solve(rhs)
            discrepancy = laplacian @ column - rhs
            denominator = absolute_laplacian @ np.abs(column) + np.abs(rhs)
            backward = np.max(np.abs(discrepancy) / np.maximum(denominator, np.finfo(float).tiny))
            if (not np.isfinite(column).all() or backward > policy.covariance_rtol / 16
                    or column[index] <= 0):
                _fail("COVARIANCE_NUMERICAL_FAILURE", "inverse-column solve failed its backward-error check")
            diagonal[epoch] = column[index] * scale
            if covariance is not None:
                covariance[np.arange(n) != ref, epoch] = column * scale
        if covariance is not None:
            tolerance = policy.covariance_rtol * float(np.max(np.abs(covariance)))
            if np.max(np.abs(covariance - covariance.T)) > tolerance:
                _fail("COVARIANCE_NUMERICAL_FAILURE", "inverse-column covariance lost symmetry")
            covariance = .5 * covariance + .5 * covariance.T
        model.covariance_method = "SPARSE_LAPLACIAN_UNIT_SOLVES"
    else:
        # A^T z=e_j, z minimum-norm, gives Var_j=||z||^2. This avoids a
        # dense/fill-prone factorization and does not square the condition number.
        model.workspace += vector_bytes + output_bytes
        transpose = model.a.T.tocsr()
        for epoch, index in zip(epochs, reduced):
            rhs = np.zeros(n - 1)
            rhs[index] = 1
            z, _, _ = _checked_lsmr(transpose, rhs, policy, model.condition, transpose_rhs=True)
            if z is None:
                _fail("COVARIANCE_NOT_CONVERGED", "selected minimum-norm variance solve did not converge")
            diagonal[epoch] = float(z @ z) * scale
            if covariance is not None:
                column, _, _ = _checked_lsmr(model.a, z, policy, model.condition)
                if column is None:
                    _fail("COVARIANCE_NOT_CONVERGED", "full covariance column solve did not converge")
                covariance[np.arange(n) != ref, epoch] = column * scale
        if covariance is not None:
            tolerance = policy.covariance_rtol * float(np.max(np.abs(covariance)))
            if np.max(np.abs(covariance - covariance.T)) > tolerance:
                _fail("COVARIANCE_NUMERICAL_FAILURE", "iterative covariance lost symmetry")
            covariance = .5 * covariance + .5 * covariance.T
        model.covariance_method = "TRANSPOSE_LSMR_UNIT_SOLVES"
    if (not np.isfinite(diagonal[epochs]).all() or np.any(diagonal[epochs] <= 0)
            or covariance is not None and not np.isfinite(covariance).all()):
        _fail("NUMERICAL_RANGE", "computed uncertainty exceeds supported floating-point range")
    model.base_variance = _readonly(diagonal)
    model.base_covariance = _readonly(covariance) if covariance is not None else None


def _prepare(indices, n, ref, used, noise, mode, limit, policy, base):
    rank = _topology(indices, n, used)[0]
    count = int(np.count_nonzero(used))
    output, epochs = _output_selection(n, ref, mode, policy)
    model = _Prepared(rank, count - rank, math.inf, "CONSERVATIVE_GRAPH_BOUND", base)
    model.network_rank = rank
    full_factor = None
    if noise is not None and noise.ndim == 2:
        workspace = base + 8 * (4 * len(indices)**2 + 6 * count * n + 4 * n * n)
        _budget(workspace, policy, "COVARIANCE_RESOURCE_LIMIT")
        full_factor = _full_factor(noise)  # Validate even discarded rows.
        model.workspace = workspace
    if rank != n - 1:
        return model
    a = _incidence(indices[used], n, ref)
    if full_factor is not None:
        factor = full_factor if used.all() else _full_factor(noise[np.ix_(used, used)])
        from scipy.linalg import solve_triangular
        aw = solve_triangular(factor, a.toarray(), lower=True, check_finite=False)
        if not np.isfinite(aw).all():
            _fail("NUMERICAL_RANGE", "whitening exceeds supported floating-point range")
        try:
            u, singular, vt = np.linalg.svd(aw, full_matrices=False)
        except np.linalg.LinAlgError:
            return model
        model.condition_kind = "EXACT_DENSE_SVD"
        model.condition = float(singular[0] / singular[-1]) if singular[-1] > 0 else math.inf
        tolerance = np.finfo(float).eps * max(aw.shape) * singular[0]
        model.rank = int(np.count_nonzero(singular > tolerance))
        model.dof = count - model.rank
        if model.rank != n - 1 or model.condition > limit:
            return model
        vscaled = vt.T / singular
        transform = vscaled @ solve_triangular(factor.T, u, lower=False, check_finite=False).T
        if not np.isfinite(transform).all():
            _fail("NUMERICAL_RANGE", "GLS transform exceeds supported floating-point range")
        model.dense_transform = _readonly(transform)
        model.noise_factor = _readonly(factor)
        if output != "none":
            diagonal = np.full(n, np.nan)
            diagonal[ref] = 0
            selected = epochs - (epochs > ref)
            diagonal[epochs] = np.sum(vscaled[selected]**2, axis=1)
            model.base_variance = _readonly(diagonal)
            if output == "full":
                c = np.zeros((n, n))
                nonref = np.arange(n) != ref
                c[np.ix_(nonref, nonref)] = vscaled @ vscaled.T
                model.base_covariance = _readonly(c)
            model.covariance_method = "DENSE_CORRELATED_SVD"
        return model
    scale = float(np.min(noise[used])) if noise is not None else 1.0
    with np.errstate(under="ignore", divide="ignore", over="ignore", invalid="ignore"):
        weights = scale / noise[used] if noise is not None else np.ones(count)
    if not np.isfinite(weights).all() or np.any(weights <= 0):
        return model
    model.condition = _graph_bound(indices[used], n, ref, weights)
    if model.condition > limit:
        return model
    model.row_scale = _readonly(np.sqrt(weights))
    model.a = a.multiply(model.row_scale[:, None]).tocsr()
    for item in (model.a.data, model.a.indices, model.a.indptr):
        item.setflags(write=False)
    if mode == "provided" or mode == "residual_iid" and model.dof > 0:
        _sparse_covariance(model, n, ref, scale, output, epochs, policy)
    return model


def _prepared(indices, n, ref, used, noise, mode, limit, policy, base):
    global _CACHE_USED, _CACHE_HITS, _CACHE_MISSES
    key = (n, ref, indices.tobytes(), used.tobytes(), None if noise is None else noise.shape,
           None if noise is None else noise.tobytes(), mode, limit, policy)
    with _LOCK:
        if key in _CACHE:
            model, size = _CACHE.pop(key)
            _CACHE[key] = (model, size)
            _CACHE_HITS += 1
            return model
        _CACHE_MISSES += 1
        model = _prepare(indices, n, ref, used, noise, mode, limit, policy, base)
        size = sum(len(item) for item in key if isinstance(item, bytes)) + 4096
        for item in (model.row_scale, model.dense_transform, model.noise_factor,
                     model.base_covariance, model.base_variance):
            if item is not None:
                size += item.nbytes
        if model.a is not None:
            size += model.a.data.nbytes + model.a.indices.nbytes + model.a.indptr.nbytes
        if size <= _CACHE_BYTES:
            while _CACHE and (_CACHE_USED + size > _CACHE_BYTES or len(_CACHE) >= 8):
                _, (_, removed) = _CACHE.popitem(last=False)
                _CACHE_USED -= removed
            _CACHE[key] = (model, size)
            _CACHE_USED += size
        return model


def invert_pixel_sparse(observations_m, pairs, n_epochs, reference_index=0, valid=None,
                        covariance_m2=None, uncertainty_mode="residual_iid", max_condition=1e8,
                        *, policy=None):
    """Invert a connected network; large outputs default to exact diagonal C.

    Explicit selected diagonal epochs remain NaN elsewhere. Failed estimates
    contain no imputed zero gauge. A residual-IID tree has no estimated variance.
    A provided variance vector declares independent IFG errors, not pixel errors.
    """
    policy = _policy(policy)
    indices, n, ref, base = _pairs(pairs, n_epochs, reference_index, policy)
    y, used = _observations(observations_m, len(indices), valid)
    limit = _condition_limit(max_condition)
    noise = _noise_source(covariance_m2, len(indices), uncertainty_mode, base, policy)
    model = _prepared(indices, n, ref, used, noise, uncertainty_mode, limit, policy, base)
    timeseries = np.full(n, np.nan)
    residual = np.full(len(indices), np.nan)
    covariance = variance = None
    scale = chi = None
    rms = math.nan
    iterations = stop = 0
    status = "NO_DATA" if not used.any() else "DISCONNECTED"
    if model.network_rank == n - 1:
        estimate = None
        status = "ILL_CONDITIONED"
        if model.rank == n - 1 and model.condition <= limit:
            if model.dense_transform is not None:
                estimate = model.dense_transform @ y[used]
            elif model.a is not None:
                estimate, stop, iterations = _checked_lsmr(
                    model.a, y[used] * model.row_scale, policy, model.condition)
        if estimate is not None:
            timeseries[ref] = 0
            timeseries[np.arange(n) != ref] = estimate
            residual[used] = y[used] - (timeseries[indices[used, 1]] - timeseries[indices[used, 0]])
            r = residual[used]
            peak = float(np.max(np.abs(r)))
            rms = peak * float(np.sqrt(np.mean((r / peak)**2))) if peak else 0.0
            if uncertainty_mode == "provided":
                if noise.ndim == 1:
                    rw = r / np.sqrt(noise[used])
                else:
                    from scipy.linalg import solve_triangular
                    rw = solve_triangular(model.noise_factor, r, lower=True, check_finite=False)
                chi, scale = float(rw @ rw), 1.0
            elif uncertainty_mode == "residual_iid" and model.dof > 0:
                scale = float(r @ r) / model.dof
            if scale is not None and model.base_variance is not None:
                variance = _readonly(model.base_variance * scale)
                if model.base_covariance is not None:
                    covariance = _readonly(model.base_covariance * scale)
            if (not np.isfinite(timeseries).all() or not np.isfinite(r).all() or not math.isfinite(rms)
                    or chi is not None and not math.isfinite(chi)
                    or scale is not None and not math.isfinite(scale)
                    or variance is not None and np.isinf(variance).any()
                    or covariance is not None and not np.isfinite(covariance).all()):
                _fail("NUMERICAL_RANGE", "estimate or uncertainty exceeds supported floating-point range")
            status = "SOLVED"
    return SparsePixelInversion(_readonly(timeseries), covariance, _readonly(residual), _readonly(used),
        status, model.rank, model.dof, model.condition, rms, chi, scale, variance,
        model.condition_kind, iterations, stop, model.workspace, model.covariance_method)


def fit_linear_velocity_sparse(observations_m, pairs, times_years, valid=None,
                               covariance_m2=None, uncertainty_mode="residual_iid",
                               max_condition=1e8, *, policy=None):
    """Direct IFG-domain one-parameter GLS; no dense temporal covariance."""
    policy = _policy(policy)
    times = _array(times_years, "times_years")
    if times.ndim != 1:
        _fail("TIME_SHAPE", "times_years must be a one-dimensional chronological vector")
    indices, n, _, base = _pairs(pairs, len(times), 0, policy)
    times = np.asarray(times, dtype=float)
    with np.errstate(over="ignore", invalid="ignore"):
        dt = np.diff(times)
    if not np.isfinite(times).all() or not np.isfinite(dt).all() or np.any(dt <= 0):
        _fail("TIME_ORDER", "times_years must be finite and strictly increasing")
    y, used = _observations(observations_m, len(indices), valid)
    limit = _condition_limit(max_condition)
    noise = _noise_source(covariance_m2, len(indices), uncertainty_mode, base, policy)
    factor = None
    if noise is not None:
        if noise.ndim == 1:
            factor = np.sqrt(noise[used])
        else:
            _budget(base + 32 * len(indices)**2, policy, "COVARIANCE_RESOURCE_LIMIT")
            full = _full_factor(noise)
            factor = full if used.all() else _full_factor(noise[np.ix_(used, used)])
    network_rank = _topology(indices, n, used)[0]
    residual = np.full(len(indices), np.nan)
    estimate, variance, rank = math.nan, None, 0
    dof, condition, rms, chi, scale = int(used.sum()), math.inf, math.nan, None, None
    status = "NO_DATA" if not used.any() else "DISCONNECTED"
    if network_rank == n - 1:
        a = (times[indices[used, 1]] - times[indices[used, 0]])[:, None]
        x, c, r, rank, dof, condition, rms, chi, scale = _solve(a, y[used], factor, uncertainty_mode, limit)
        status = "ILL_CONDITIONED" if x is None else "SOLVED"
        if x is not None:
            estimate = float(x[0])
            variance = float(c[0, 0]) if c is not None else None
            residual[used] = r
    return LinearVelocityFit(estimate, variance, _readonly(residual), _readonly(used), status,
                             rank, dof, condition, rms, chi, scale)
