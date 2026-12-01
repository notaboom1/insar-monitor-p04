"""Sparse spatial networks and conservative phase unwrapping.

This is an independent, quality-guided graph algorithm. It is **not** a port of
StaMPS' three-dimensional statistical-cost/SNAPHU unwrapping. The resolved
nearest-neighbour phase difference must normally be smaller than pi radians.
No method using wrapped phases alone can certify that assumption. Diagnostics
describe internal branch consistency, never independent physical accuracy.

Every connected component has a fixed, explicit reference point. An epoch
which disconnects a point from that reference is left NaN rather than silently
assigning a new datum. Returned phases preserve the observations modulo 2*pi.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable
from numbers import Real

import numpy as np
from scipy.sparse import coo_matrix, csr_matrix
from scipy.sparse.csgraph import connected_components, minimum_spanning_tree
from scipy.sparse.linalg import lsqr
from scipy.spatial import Delaunay, QhullError, cKDTree

from .model import InputError, ProcessingCancelled

_TAU = 2.0 * np.pi


def _wrap(value: np.ndarray) -> np.ndarray:
    return (value + np.pi) % _TAU - np.pi


@dataclass
class Network:
    """An undirected graph with each edge stored once, as ``a < b``.

    ``component_labels`` are zero-based and contiguous. Distances and xy inputs
    are in metres, not geographic degrees. No edges are added across the
    configured maximum distance, even if this leaves disconnected islands.
    """

    edges: np.ndarray
    distances_m: np.ndarray
    component_labels: np.ndarray
    diagnostics: dict = field(default_factory=dict)

    @property
    def n_points(self) -> int:
        return len(self.component_labels)


@dataclass(frozen=True)
class UnwrapConfig:
    max_iterations: int = 8
    robust_scale_rad: float = 0.5
    closure_tolerance_rad: float = 0.8
    min_component_size: int = 3
    max_ambiguous_fraction: float = 0.2
    near_pi_margin_rad: float = 0.25
    solver_tolerance: float = 1e-9
    solver_max_iterations: int = 2000

    def validate(self) -> None:
        for name in ("max_iterations", "min_component_size", "solver_max_iterations"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, np.integer)) or value < 1:
                raise InputError(f"{name} must be a positive integer")
        for name in ("robust_scale_rad", "closure_tolerance_rad", "solver_tolerance"):
            value = getattr(self, name)
            if (isinstance(value, (bool, np.bool_)) or not isinstance(value, Real)
                    or not np.isfinite(value) or value <= 0):
                raise InputError(f"{name} must be finite and positive")
        if self.closure_tolerance_rad >= np.pi:
            raise InputError("closure_tolerance_rad must be smaller than pi so integer-cycle defects remain detectable")
        if (isinstance(self.max_ambiguous_fraction, (bool, np.bool_))
                or not isinstance(self.max_ambiguous_fraction, Real)
                or not np.isfinite(self.max_ambiguous_fraction)
                or not 0 <= self.max_ambiguous_fraction <= 1):
            raise InputError("max_ambiguous_fraction must be between 0 and 1")
        if (isinstance(self.near_pi_margin_rad, (bool, np.bool_))
                or not isinstance(self.near_pi_margin_rad, Real)
                or not np.isfinite(self.near_pi_margin_rad)
                or not 0 < self.near_pi_margin_rad < np.pi):
            raise InputError("near_pi_margin_rad must be between 0 and pi")


@dataclass
class UnwrapResult:
    phase_rad: np.ndarray
    component_labels: np.ndarray
    reference_points: dict[int, int]
    # One value per network edge, RMS over finite non-reference epochs of:
    # unwrapped[b] - unwrapped[a] - wrap(observed[b] - observed[a]).
    # This diagnoses integer branches. It is NOT an uncertainty or noise sigma.
    edge_residual_rms_rad: np.ndarray
    diagnostics: dict
    # Optional backend-specific, numerical support products. The spatial
    # backend leaves this empty. Names and units are described in diagnostics.
    support: dict[str, np.ndarray] = field(default_factory=dict)


def _check_cancel(cancel: Callable[[], bool] | None) -> None:
    if cancel is not None and cancel():
        raise ProcessingCancelled("processing cancelled")


def _adjacency(n: int, edges: np.ndarray, values: np.ndarray | None = None) -> csr_matrix:
    if values is None:
        values = np.ones(len(edges), dtype=float)
    return coo_matrix(
        (np.r_[values, values], (np.r_[edges[:, 0], edges[:, 1]], np.r_[edges[:, 1], edges[:, 0]])),
        shape=(n, n),
    ).tocsr()


def build_network(
    xy_m: np.ndarray, *, neighbors: int = 8, max_edge_length_m: float = 1000.0
) -> Network:
    """Build the union of a metric k-neighbour and a Delaunay network.

    Qhull is optional: collinear or very small point sets use the k-neighbour
    edges. Both sources are clipped to ``max_edge_length_m``. In particular,
    connecting the components afterward would invent spatial support and is
    intentionally not done.
    """
    raw_xy = np.asarray(xy_m)
    if raw_xy.dtype.kind not in "fiu":
        raise InputError("xy_m must contain real metric coordinates")
    xy = raw_xy.astype(float, copy=False)
    if xy.ndim != 2 or xy.shape[1] != 2 or len(xy) < 1 or not np.all(np.isfinite(xy)):
        raise InputError("xy_m must be a nonempty finite (points, 2) array in metres")
    if len(np.unique(xy, axis=0)) != len(xy):
        raise InputError("xy_m contains duplicate coordinates; merge duplicates before networking")
    if isinstance(neighbors, bool) or not isinstance(neighbors, (int, np.integer)) or neighbors < 1:
        raise InputError("neighbors must be a positive integer")
    if (isinstance(max_edge_length_m, (bool, np.bool_)) or not isinstance(max_edge_length_m, Real)
            or not np.isfinite(max_edge_length_m) or max_edge_length_m <= 0):
        raise InputError("max_edge_length_m must be finite and positive")
    n = len(xy)
    sources = []
    used_delaunay = False
    if n > 1:
        _, ids = cKDTree(xy).query(xy, k=min(neighbors + 1, n), workers=1)
        sources.append(np.column_stack((np.repeat(np.arange(n), ids.shape[1] - 1), ids[:, 1:].ravel())))
    if n >= 3:
        try:
            simplices = Delaunay(xy).simplices
            for a, b in ((0, 1), (0, 2), (1, 2)):
                sources.append(simplices[:, [a, b]])
            used_delaunay = True
        except QhullError:
            # A collinear set still has a perfectly useful k-neighbour graph.
            pass
    if sources:
        edges = np.unique(np.sort(np.concatenate(sources), axis=1), axis=0).astype(np.int64)
        distances = np.linalg.norm(xy[edges[:, 1]] - xy[edges[:, 0]], axis=1)
        keep = (distances > 0) & (distances <= max_edge_length_m)
        edges, distances = edges[keep], distances[keep]
    else:
        edges = np.empty((0, 2), dtype=np.int64)
        distances = np.empty(0, dtype=float)
    count, labels = connected_components(_adjacency(n, edges), directed=False)
    sizes = np.bincount(labels, minlength=count)
    return Network(
        edges, distances, labels,
        {"point_count": n, "edge_count": len(edges), "component_count": int(count),
         "component_sizes": sizes.tolist(), "delaunay_used": used_delaunay,
         "neighbors": int(neighbors), "max_edge_length_m": float(max_edge_length_m),
         "coordinates_unit": "m"},
    )


def _validate_network(network: Network, n: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    edges = np.asarray(network.edges)
    distance = np.asarray(network.distances_m, dtype=float)
    labels = np.asarray(network.component_labels)
    if edges.ndim != 2 or edges.shape[1] != 2 or not np.issubdtype(edges.dtype, np.integer):
        raise InputError("network edges must be an integer (edges, 2) array")
    if labels.shape != (n,) or not np.issubdtype(labels.dtype, np.integer):
        raise InputError("network component_labels must contain one integer per point")
    if distance.shape != (len(edges),) or not np.all(np.isfinite(distance)) or np.any(distance <= 0):
        raise InputError("network distances must be finite positive metres")
    if len(edges) and (np.any(edges < 0) or np.any(edges >= n) or np.any(edges[:, 0] >= edges[:, 1])):
        raise InputError("network edges must be unique, valid indexes oriented a < b")
    if len(np.unique(edges, axis=0)) != len(edges):
        raise InputError("network contains duplicate edges")
    _, actual = connected_components(_adjacency(n, edges), directed=False)
    # Exact labels as returned by scipy are part of the public network format.
    if not np.array_equal(actual, labels):
        raise InputError("network component labels do not match its connectivity")
    return edges.astype(np.int64, copy=False), distance, labels.astype(np.int64, copy=False)


def _huber_cost(residual: np.ndarray, weight: np.ndarray, scale: float) -> float:
    z = np.abs(residual)
    return float(np.sum(weight * np.where(z <= scale, 0.5 * z * z / scale, z - 0.5 * scale)))


def _unwrap_connected(
    phase: np.ndarray,
    edges: np.ndarray,
    distance: np.ndarray,
    quality: np.ndarray,
    anchor: int,
    config: UnwrapConfig,
    cancel: Callable[[], bool] | None,
) -> tuple[np.ndarray, np.ndarray, bool]:
    """Unwrap a connected, finite subgraph using an anchored integer projection."""
    n = len(phase)
    if n == 1:
        return np.zeros(1), np.empty(0), True
    delta = _wrap(phase[edges[:, 1]] - phase[edges[:, 0]])
    length_scale = max(float(np.median(distance)), np.finfo(float).eps)
    weight = np.sqrt(quality[edges[:, 0]] * quality[edges[:, 1]])
    weight /= 1.0 + (distance / length_scale) ** 2
    # Near-pi arcs are sensitive to small perturbations. Penalizing them does
    # not detect gradients hidden by an unobservable full integer cycle.
    proximity = np.maximum(0.05, 1.0 - (np.abs(delta) / np.pi) ** 4)
    weight *= proximity
    weight = np.maximum(weight, 1e-10)

    mst = minimum_spanning_tree(_adjacency(n, edges, 1.0 / weight)).tocoo()
    # Map a sparse-tree edge to its observed signed phase increment.
    edge_lookup = {(int(a), int(b)): i for i, (a, b) in enumerate(edges)}
    tree: list[list[tuple[int, float]]] = [[] for _ in range(n)]
    for a, b in zip(mst.row, mst.col):
        lo, hi = min(int(a), int(b)), max(int(a), int(b))
        d = delta[edge_lookup[(lo, hi)]]
        tree[lo].append((hi, d))
        tree[hi].append((lo, -d))
    current = np.full(n, np.nan)
    current[anchor] = 0.0
    pending = [anchor]
    while pending:
        a = pending.pop()
        for b, d in tree[a]:
            if not np.isfinite(current[b]):
                current[b] = current[a] + d
                pending.append(b)
    if not np.all(np.isfinite(current)):
        raise RuntimeError("internal error: spanning tree does not cover connected subgraph")

    # Reference-relative wrapped observations; all subsequent updates are
    # integer multiples of 2*pi so they cannot smooth away measured phase.
    base = _wrap(phase - phase[anchor])
    current = base + _TAU * np.rint((current - base) / _TAU)
    current[anchor] = 0.0
    columns = np.full(n, -1, dtype=np.int64)
    free = np.flatnonzero(np.arange(n) != anchor)
    columns[free] = np.arange(n - 1)
    rows = np.repeat(np.arange(len(edges)), 2)
    cols = columns[edges.ravel()]
    entries = np.tile([-1.0, 1.0], len(edges))
    keep = cols >= 0
    incidence = coo_matrix((entries[keep], (rows[keep], cols[keep])), shape=(len(edges), n - 1)).tocsr()
    residual = current[edges[:, 1]] - current[edges[:, 0]] - delta
    objective = _huber_cost(residual, weight, config.robust_scale_rad)
    converged = True
    # Reconcile inconsistent loops with robust sparse least squares, followed
    # by projection to the measured phase. This is a local integer solution,
    # not a claim to a global minimum statistical-cost unwrap.
    for _ in range(config.max_iterations):
        _check_cancel(cancel)
        if np.max(np.abs(residual), initial=0.0) < config.closure_tolerance_rad:
            break
        robust = np.minimum(1.0, config.robust_scale_rad / np.maximum(np.abs(residual), 1e-12))
        root_weight = np.sqrt(weight * robust)
        solution = lsqr(
            incidence.multiply(root_weight[:, None]), delta * root_weight,
            atol=config.solver_tolerance, btol=config.solver_tolerance,
            iter_lim=config.solver_max_iterations,
        )
        converged &= solution[1] in (0, 1, 2, 4, 5)
        trial = np.zeros(n)
        trial[free] = solution[0]
        trial = base + _TAU * np.rint((trial - base) / _TAU)
        trial[anchor] = 0.0
        trial_residual = trial[edges[:, 1]] - trial[edges[:, 0]] - delta
        trial_objective = _huber_cost(trial_residual, weight, config.robust_scale_rad)
        if trial_objective >= objective - 1e-10:
            break
        current, residual, objective = trial, trial_residual, trial_objective
    return current, residual, bool(converged)


def unwrap_phase(
    phase_rad: np.ndarray,
    network: Network,
    *,
    reference_epoch: int = 0,
    reference_point: int = 0,
    point_quality: np.ndarray | None = None,
    config: UnwrapConfig | None = None,
    progress: Callable[[str, float], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> UnwrapResult:
    """Unwrap corrected single-reference PS phases with fixed spatial datums.

    ``phase_rad`` has shape ``(points, epochs)``. NaNs are supported; infinity
    is rejected. The reference epoch must be zero wherever it is finite.
    ``reference_point`` is an index in this input, not an external point ID.

    The requested point anchors its connected component. Other components
    choose the most-observed, highest-quality point, breaking ties by index.
    Their offsets are independent and must not be compared as a single datum.
    Components smaller than ``min_component_size`` remain NaN.

    Ambiguity metrics only raise ``REVIEW_REQUIRED``; outputs are retained for
    inspection. An internally consistent result is not proof of correctness.
    In particular, a spatial gradient exceeding pi can alias without a flag.
    """
    cfg = config or UnwrapConfig()
    cfg.validate()
    raw_phase = np.asarray(phase_rad)
    if raw_phase.dtype.kind not in "fiu":
        raise InputError("phase_rad must contain real numbers")
    phase = raw_phase.astype(float, copy=False)
    if phase.ndim != 2 or not all(phase.shape) or np.any(np.isinf(phase)):
        raise InputError("phase_rad must be a nonempty (points, epochs) array without infinities")
    n, t = phase.shape
    for name, value, length in (("reference_epoch", reference_epoch, t), ("reference_point", reference_point, n)):
        if isinstance(value, bool) or not isinstance(value, (int, np.integer)) or not 0 <= value < length:
            raise InputError(f"{name} is outside the input")
    master = phase[:, reference_epoch]
    if np.any(np.abs(master[np.isfinite(master)]) > 1e-6):
        raise InputError("reference epoch phases must be zero")
    edges, distance, labels = _validate_network(network, n)
    if point_quality is None:
        quality = np.ones(n)
    else:
        quality = np.asarray(point_quality)
        if quality.dtype.kind not in "fiu":
            raise InputError("point_quality must contain real numbers")
        quality = quality.astype(float, copy=False)
        if quality.shape != (n,) or not np.all(np.isfinite(quality)) or np.any(quality < 0) or np.any(quality > 1):
            raise InputError("point_quality must contain finite values in [0, 1], one per point")
        quality = np.maximum(quality, 1e-8)
    _check_cancel(cancel)
    component_count = int(labels.max()) + 1
    references: dict[int, int] = {}
    members: dict[int, np.ndarray] = {}
    component_edges: dict[int, np.ndarray] = {}
    component_local_edges: dict[int, np.ndarray] = {}
    excluded_components = []
    availability = np.sum(np.isfinite(phase), axis=1)
    for comp in range(component_count):
        ids = np.flatnonzero(labels == comp)
        members[comp] = ids
        component_edges[comp] = np.flatnonzero(labels[edges[:, 0]] == comp)
        component_local_edges[comp] = np.searchsorted(ids, edges[component_edges[comp]])
        if labels[reference_point] == comp:
            anchor = int(reference_point)
        else:
            # Stable ordering makes otherwise identical runs reproducible.
            order = np.lexsort((ids, -quality[ids], -availability[ids]))
            anchor = int(ids[order[0]])
        references[comp] = anchor
        if len(ids) < cfg.min_component_size:
            excluded_components.append(comp)
    output = np.full_like(phase, np.nan)
    edge_squares = np.zeros(len(edges))
    edge_counts = np.zeros(len(edges), dtype=np.int64)
    epoch_reports = []
    total_near_pi = total_inconsistent = total_edges = 0
    all_converged = True
    for epoch in range(t):
        _check_cancel(cancel)
        finite = np.isfinite(phase[:, epoch])
        epoch_near_pi = epoch_inconsistent = epoch_edges = 0
        missing_anchors = []
        max_residual = 0.0
        for comp, ids in members.items():
            if comp in excluded_components:
                continue
            anchor = references[comp]
            if not finite[anchor]:
                missing_anchors.append(comp)
                continue
            comp_edges = component_local_edges[comp]
            finite_members = finite[ids]
            valid_edges = finite_members[comp_edges[:, 0]] & finite_members[comp_edges[:, 1]]
            eids = component_edges[comp][valid_edges]
            comp_edges = comp_edges[valid_edges]
            valid_local_ids = np.flatnonzero(finite_members)
            mapping = np.full(len(ids), -1, dtype=np.int64)
            mapping[valid_local_ids] = np.arange(len(valid_local_ids))
            local_edges = mapping[comp_edges]
            _, epoch_labels = connected_components(_adjacency(len(valid_local_ids), local_edges), directed=False)
            anchor_in_comp = int(np.searchsorted(ids, anchor))
            anchor_label = epoch_labels[mapping[anchor_in_comp]]
            reachable_local = valid_local_ids[epoch_labels == anchor_label]
            reachable = ids[reachable_local]
            if len(reachable) < cfg.min_component_size:
                # Even an observed anchor cannot establish an unwrap on a
                # fragment smaller than the supported network size.
                continue
            mapping.fill(-1)
            mapping[reachable_local] = np.arange(len(reachable))
            retained = (mapping[comp_edges[:, 0]] >= 0) & (mapping[comp_edges[:, 1]] >= 0)
            eids = eids[retained]
            local_edges = mapping[comp_edges[retained]]
            unwrapped, residual, solved = _unwrap_connected(
                phase[reachable, epoch], local_edges, distance[eids], quality[reachable],
                int(mapping[anchor_in_comp]), cfg, cancel,
            )
            output[reachable, epoch] = unwrapped
            if epoch != reference_epoch:
                edge_squares[eids] += residual ** 2
                edge_counts[eids] += 1
            delta = _wrap(phase[edges[eids, 1], epoch] - phase[edges[eids, 0], epoch])
            epoch_near_pi += int(np.sum(np.abs(delta) >= np.pi - cfg.near_pi_margin_rad))
            epoch_inconsistent += int(np.sum(np.abs(residual) > cfg.closure_tolerance_rad))
            epoch_edges += len(eids)
            max_residual = max(max_residual, float(np.max(np.abs(residual), initial=0)))
            all_converged &= solved
        observed = int(finite.sum())
        resolved = int(np.isfinite(output[:, epoch]).sum())
        epoch_reports.append({
            "epoch_index": epoch, "observed_points": observed, "resolved_points": resolved,
            "unresolved_observed_points": observed - resolved, "missing_anchor_components": missing_anchors,
            "edge_count": epoch_edges,
            "near_pi_fraction": epoch_near_pi / epoch_edges if epoch_edges else None,
            "inconsistent_edge_fraction": epoch_inconsistent / epoch_edges if epoch_edges else None,
            "maximum_branch_residual_rad": max_residual if epoch_edges else None,
        })
        # The identically-zero master provides no evidence of unwrap quality.
        if epoch != reference_epoch:
            total_edges += epoch_edges
            total_near_pi += epoch_near_pi
            total_inconsistent += epoch_inconsistent
        if progress is not None:
            progress("unwrap", (epoch + 1) / t)
    rms = np.full(len(edges), np.nan)
    available_edges = edge_counts > 0
    rms[available_edges] = np.sqrt(edge_squares[available_edges] / edge_counts[available_edges])
    near_fraction = total_near_pi / total_edges if total_edges else None
    inconsistent_fraction = total_inconsistent / total_edges if total_edges else None
    failed_epochs = [r["epoch_index"] for r in epoch_reports if r["resolved_points"] == 0]
    review = (
        not total_edges or not all_converged or bool(failed_epochs) or bool(excluded_components)
        or (near_fraction is not None and near_fraction > cfg.max_ambiguous_fraction)
        or (inconsistent_fraction is not None and inconsistent_fraction > cfg.max_ambiguous_fraction)
        or any((r["near_pi_fraction"] or 0) > cfg.max_ambiguous_fraction
               or (r["inconsistent_edge_fraction"] or 0) > cfg.max_ambiguous_fraction
               for r in epoch_reports if r["epoch_index"] != reference_epoch)
        or any(r["unresolved_observed_points"] > 0 for r in epoch_reports)
    )
    diagnostics = {
        "algorithm": "quality_guided_spatial_graph_integer_projection",
        "stamps_unwrapping_equivalent": False,
        "quality_status": "REVIEW_REQUIRED" if review else "INTERNAL_CONSISTENCY_ONLY",
        "component_count": component_count,
        "independent_component_datums": component_count > 1,
        "component_sizes": [len(members[i]) for i in range(component_count)],
        "reference_points": {str(k): v for k, v in references.items()},
        "excluded_small_components": excluded_components,
        "reference_epoch": int(reference_epoch),
        "failed_epochs": failed_epochs,
        "near_pi_fraction": near_fraction,
        "inconsistent_edge_fraction": inconsistent_fraction,
        "solver_converged": all_converged,
        "per_epoch": epoch_reports,
        "edge_residual_definition": "unwrapped spatial difference minus principal wrapped spatial difference; not noise uncertainty",
        "assumption": "Resolved spatial-neighbour phase increments are normally below pi; arbitrary integer-cycle aliasing cannot be certified from wrapped input.",
    }
    return UnwrapResult(output, labels.copy(), references, rms, diagnostics)
