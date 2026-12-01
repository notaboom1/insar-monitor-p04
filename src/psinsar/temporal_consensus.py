"""Certified weighted-L1 reconciliation of integer temporal cycle labels.

This optional solver changes integer branches, never the measured wrapped
phase or the temporal datum. A strict subgradient certificate establishes a
unique optimum of the supplied weighted-L1 graph problem. It does not prove
that the graph's integer observations represent physical deformation.

The LP uses SciPy's bundled HiGHS dual-simplex implementation. Its equality
matrix consists of an oriented incidence matrix and signed identity columns;
integer observations therefore admit integral vertices. Integrality and all
numerical certificate conditions are nevertheless checked explicitly.

Primary API documentation consulted: installed scipy.optimize.linprog,
SciPy 1.17.0, and https://docs.scipy.org/doc/scipy/reference/optimize.linprog-highs-ds.html .
"""
from __future__ import annotations

from dataclasses import dataclass
import heapq
import math
from numbers import Real
import time

import numpy as np
from scipy import sparse
from scipy.optimize import linprog

from .model import InputError, ProcessingCancelled

_TAU = 2 * np.pi
_INTEGER_TOLERANCE = 1e-7
_ABSOLUTE_CERTIFICATE_GUARD = 1e-10
_LP_OPTIONS = {"presolve": True, "primal_feasibility_tolerance": 1e-9,
               "dual_feasibility_tolerance": 1e-9, "time_limit": 10.0}


@dataclass
class TemporalConsensusResult:
    phase_rad: np.ndarray
    integer_labels: np.ndarray
    accepted_vertices: np.ndarray
    accepted_edges: np.ndarray
    rejected_edge_ids: np.ndarray
    edge_reasons: np.ndarray
    support_count: np.ndarray
    residual_cycles_before: np.ndarray
    residual_cycles_after: np.ndarray
    diagnostics: dict


def _cancel(cancel):
    if cancel is not None and cancel():
        raise ProcessingCancelled("processing cancelled")


def _real_vector(value, name):
    if np.iscomplexobj(value):
        raise InputError(f"{name} must be real-valued")
    try:
        result = np.asarray(value, dtype=float)
    except (TypeError, ValueError) as exc:
        raise InputError(f"{name} must be a real vector") from exc
    if result.ndim != 1 or np.any(np.isinf(result)):
        raise InputError(f"{name} must be a one-dimensional vector without infinities")
    return result


def _adjacency_lists(n, pairs):
    adjacency = [[] for _ in range(n)]
    for edge, (a, b) in enumerate(pairs):
        adjacency[int(a)].append((int(b), edge))
        adjacency[int(b)].append((int(a), edge))
    return adjacency


def _reachable(n, pairs, anchor):
    adjacency = _adjacency_lists(n, pairs)
    reached = np.zeros(n, dtype=bool)
    reached[anchor] = True
    queue = [anchor]
    while queue:
        vertex = queue.pop()
        for other, _ in adjacency[vertex]:
            if not reached[other]:
                reached[other] = True
                queue.append(other)
    return reached


def _bridges(n, pairs):
    """Iterative bridge search, avoiding recursion limits and parallel edges."""
    adjacency = _adjacency_lists(n, pairs)
    discovered, low = np.full(n, -1, dtype=int), np.full(n, -1, dtype=int)
    parent, parent_edge = np.full(n, -1, dtype=int), np.full(n, -1, dtype=int)
    bridge = np.zeros(len(pairs), dtype=bool)
    clock = 0
    for root in range(n):
        if discovered[root] >= 0:
            continue
        discovered[root] = low[root] = clock
        clock += 1
        stack = [(root, 0)]
        while stack:
            vertex, position = stack[-1]
            if position == len(adjacency[vertex]):
                stack.pop()
                if parent[vertex] >= 0:
                    previous = parent[vertex]
                    low[previous] = min(low[previous], low[vertex])
                    bridge[parent_edge[vertex]] = low[vertex] > discovered[previous]
                continue
            other, edge = adjacency[vertex][position]
            stack[-1] = (vertex, position + 1)
            if edge == parent_edge[vertex]:
                continue
            if discovered[other] < 0:
                parent[other], parent_edge[other] = vertex, edge
                discovered[other] = low[other] = clock
                clock += 1
                stack.append((other, 0))
            else:
                low[vertex] = min(low[vertex], discovered[other])
    return bridge


def _tree_potentials(n, pairs, observation, weights, reference):
    adjacency = _adjacency_lists(n, pairs)
    value = np.full(n, np.nan)
    value[reference] = 0.
    queue = []

    def extend(vertex):
        for other, edge in adjacency[vertex]:
            if not np.isfinite(value[other]):
                sign = 1 if pairs[edge, 0] == vertex else -1
                heapq.heappush(queue, (-float(weights[edge]), other, vertex, sign * observation[edge]))

    extend(reference)
    while queue:
        _, target, source, increment = heapq.heappop(queue)
        if np.isfinite(value[target]):
            continue
        value[target] = value[source] + increment
        extend(target)
    return value


def _incidence(n, pairs, reference):
    free = np.flatnonzero(np.arange(n) != reference)
    columns = np.full(n, -1, dtype=int)
    columns[free] = np.arange(len(free))
    rows = np.repeat(np.arange(len(pairs)), 2)
    columns = columns[pairs.ravel()]
    values = np.tile([-1., 1.], len(pairs))
    keep = columns >= 0
    return sparse.coo_matrix((values[keep], (rows[keep], columns[keep])), shape=(len(pairs), len(free))).tocsr(), free


def _summary(residual, weights):
    return {"inconsistent_edge_count": int(np.count_nonzero(residual)),
            "weighted_l1_cycles": float(np.dot(weights, np.abs(residual))),
            "maximum_absolute_cycles": float(np.max(np.abs(residual), initial=0.))}


def _dual_certificate(incidence, observation, labels, residual, weights, min_margin, cancel):
    good, bad = residual == 0, residual != 0
    bad_dual = weights[bad] * np.sign(residual[bad])
    if not np.any(good):
        return {"valid": False, "reason": "no_zero_residual_constraints"}
    _cancel(cancel)
    identity = sparse.eye(int(good.sum()), format="csr")
    weighted_margin = sparse.csr_matrix(weights[good, None])
    inequalities = sparse.vstack((sparse.hstack((identity, weighted_margin)),
                                  sparse.hstack((-identity, weighted_margin))), format="csr")
    equality = sparse.hstack((incidence[good].T, sparse.csr_matrix((incidence.shape[1], 1))), format="csr")
    rhs = -np.asarray(incidence[bad].T @ bad_dual).ravel()
    objective = np.zeros(int(good.sum()) + 1)
    objective[-1] = -1.
    try:
        solution = linprog(objective, A_ub=inequalities, b_ub=np.r_[weights[good], weights[good]],
                           A_eq=equality, b_eq=rhs,
                           bounds=[(None, None)] * int(good.sum()) + [(0., 1.)],
                           method="highs-ds", options=_LP_OPTIONS)
    except (RuntimeError, ValueError) as exc:
        _cancel(cancel)
        return {"valid": False, "reason": "dual_margin_lp_error", "solver_message": str(exc)}
    _cancel(cancel)
    if not solution.success or solution.status != 0 or not np.isfinite(solution.x).all():
        return {"valid": False, "reason": "dual_margin_lp_failed", "solver_status": int(solution.status),
                "solver_message": str(solution.message)}
    dual = np.empty(len(weights))
    dual[bad], dual[good] = bad_dual, solution.x[:-1]
    slack = weights[good] - np.abs(dual[good])
    achieved_margin = float(np.min(slack / weights[good]))
    # Accurate column sums prevent long high-degree graphs from hiding a
    # stationarity error through ordinary floating-point accumulation. The
    # additional size-dependent allowance covers final fsum rounding (and
    # possible one-bit double rounding) conservatively in normalized units.
    columns = incidence.tocsc()
    divergence = np.asarray([
        math.fsum(float(columns.data[j] * dual[columns.indices[j]])
                  for j in range(columns.indptr[i], columns.indptr[i + 1]))
        for i in range(columns.shape[1])
    ])
    divergence_l1 = math.fsum(float(abs(value)) for value in divergence)
    accumulation_bound = (16 * np.finfo(float).eps * len(dual)
                          * max(1., float(np.max(np.abs(dual), initial=0.))))
    minimum_slack = float(np.min(slack))
    gap_bound = minimum_slack - divergence_l1 - accumulation_bound
    duality_gap = abs(float(np.dot(weights, np.abs(residual)) + np.dot(dual, observation)))
    labels_bound = float(np.max(np.abs(labels), initial=0.))
    objective_tolerance = 1e-8 * max(1., float(np.dot(weights, np.abs(residual)))) + labels_bound * divergence_l1
    valid = (achieved_margin >= min_margin - 1e-9 and achieved_margin > 0
             and gap_bound > _ABSOLUTE_CERTIFICATE_GUARD and duality_gap <= objective_tolerance)
    return {
        "valid": bool(valid), "reason": "certified" if valid else "insufficient_strict_dual_margin",
        "requested_minimum_relative_margin": float(min_margin),
        "solver_margin": float(solution.x[-1]), "achieved_relative_margin": achieved_margin,
        "minimum_accepted_edge_absolute_slack": minimum_slack,
        "dual_divergence_l1": divergence_l1,
        "dual_divergence_roundoff_bound": float(accumulation_bound),
        "strict_gap_lower_bound_per_total_accepted_edge_change": gap_bound,
        "absolute_certificate_guard": _ABSOLUTE_CERTIFICATE_GUARD,
        "primal_duality_gap": duality_gap, "duality_gap_tolerance": objective_tolerance,
        "kind": "strict_subgradient_margin_with_divergence_bound",
        "interpretation": "unique optimum of the supplied weighted-L1 graph problem only",
    }


def reconcile_temporal_cycles(
    base, pairs, increments, weights, reference, *,
    max_rejected_fraction=.15, min_dual_margin=.02, cancel=None,
) -> TemporalConsensusResult:
    """Recover a certified integer temporal consensus without changing data.

    ``base`` contains measured phase in [-pi, pi] at each date. Each oriented pair
    ``(a,b)`` has a spatially resolved phase increment and positive reliability.
    The original ``reference`` date remains the sole temporal datum. Missing
    dates are never interpolated. Accepted outputs retain two edge-disjoint
    paths to the reference after inconsistent edges and graph bridges are
    removed. No linear or polynomial temporal motion prior is introduced.

    Both count and reliability-weight fractions of inconsistent constraints
    must stay below the explicit limit. A failed certificate produces no
    supported non-reference output. The reference itself is zero when observed.
    """
    _cancel(cancel)
    started = time.perf_counter()
    phase = _real_vector(base, "base")
    if np.any(np.abs(phase[np.isfinite(phase)]) > np.pi + 1e-7):
        raise InputError("base must contain wrapped phase in [-pi, pi]; use NaN for missing dates")
    changes, reliability = _real_vector(increments, "increments"), _real_vector(weights, "weights")
    n = len(phase)
    raw_pairs = np.asarray(pairs)
    if raw_pairs.ndim != 2 or raw_pairs.shape[1] != 2 or raw_pairs.dtype.kind not in "iu":
        raise InputError("pairs must be an integer array with shape (edges, 2)")
    if n < 1 or n > 4096 or len(raw_pairs) > 65536:
        raise InputError("Temporal consensus supports 1..4096 vertices and at most 65536 edges")
    if np.any(raw_pairs < 0) or np.any(raw_pairs >= n):
        raise InputError("Temporal pair indexes are outside the acquisition list")
    edges = raw_pairs.astype(np.int64)
    if np.any(edges[:, 0] == edges[:, 1]) or len(np.unique(np.sort(edges, axis=1), axis=0)) != len(edges):
        raise InputError("Temporal pairs must be distinct non-self edges, including reversed duplicates")
    if changes.shape != (len(edges),) or reliability.shape != (len(edges),) or np.any(reliability[np.isfinite(reliability)] < 0):
        raise InputError("increments and nonnegative weights must match the temporal edge count")
    if isinstance(reference, (bool, np.bool_)) or not isinstance(reference, (int, np.integer)) or not 0 <= reference < n:
        raise InputError("reference must be an original acquisition index")
    for value, name, lower_closed, upper_closed in ((max_rejected_fraction, "max_rejected_fraction", True, False),
                                                   (min_dual_margin, "min_dual_margin", False, True)):
        if (isinstance(value, (bool, np.bool_)) or not isinstance(value, Real) or not np.isfinite(value)
                or (value < 0 if lower_closed else value <= 0) or (value > 1 if upper_closed else value >= 1)):
            raise InputError(f"{name} is outside its supported unit interval")
    output, labels = np.full(n, np.nan), np.full(n, np.nan)
    accepted_vertices, accepted_edges = np.zeros(n, dtype=bool), np.zeros(len(edges), dtype=bool)
    support = np.zeros(n, dtype=np.int32)
    before, after = np.full(len(edges), np.nan), np.full(len(edges), np.nan)
    reasons = np.full(len(edges), "missing_observation_or_weight", dtype="U64")
    diagnostics = {"algorithm": "certified_weighted_l1_integer_temporal_consensus_v1",
                   "status": "UNSUPPORTED", "reference": int(reference),
                   "optimization_certificate_valid": False, "physical_integer_ambiguity_certified": False,
                   "max_rejected_fraction": float(max_rejected_fraction), "min_dual_margin": float(min_dual_margin),
                   "integer_congruence_tolerance_cycles": _INTEGER_TOLERANCE,
                   "input_vertices": n, "input_edges": len(edges),
                   "limitation": "A consistently aliased graph can have a unique certified optimization solution; no physical ground truth is inferred."}

    def finish(reason):
        diagnostics.update(reason=reason, accepted_vertex_count=int(accepted_vertices.sum()),
                           accepted_edge_count=int(accepted_edges.sum()), wall_seconds=time.perf_counter() - started)
        return TemporalConsensusResult(output, labels, accepted_vertices, accepted_edges,
                                       np.flatnonzero(~accepted_edges), reasons, support, before, after, diagnostics)

    if not np.isfinite(phase[reference]):
        return finish("missing_original_reference")
    output[reference], labels[reference], accepted_vertices[reference] = 0., 0., True
    usable = (np.isfinite(changes) & np.isfinite(reliability) & (reliability > 0)
              & np.isfinite(phase[edges[:, 0]]) & np.isfinite(phase[edges[:, 1]]))
    reachable = _reachable(n, edges[usable], reference)
    component_edges = usable & reachable[edges[:, 0]] & reachable[edges[:, 1]]
    reasons[usable & ~component_edges] = "outside_original_reference_component"
    ids = np.flatnonzero(component_edges)
    vertices = np.flatnonzero(reachable)
    diagnostics.update(reference_component_vertices=vertices.tolist(), reference_component_edge_count=len(ids),
                       unavailable_edge_count=int((~usable).sum()), outside_reference_vertex_count=int((~reachable).sum()))
    if len(vertices) < 3 or len(ids) < 3:
        reasons[ids] = "insufficient_reference_component"
        return finish("insufficient_reference_component")
    observation = (changes[ids] - (phase[edges[ids, 1]] - phase[edges[ids, 0]])) / _TAU
    integer_observation = np.rint(observation)
    congruence = np.abs(observation - integer_observation)
    diagnostics["maximum_input_integer_congruence_error_cycles"] = float(np.max(congruence))
    if not np.isfinite(integer_observation).all() or np.any(np.abs(integer_observation) > 2 ** 52) or np.any(congruence > _INTEGER_TOLERANCE):
        reasons[ids] = "increment_not_congruent_with_wrapped_phase"
        return finish("input_integer_congruence_failed")
    local_index = np.full(n, -1, dtype=int)
    local_index[vertices] = np.arange(len(vertices))
    local_edges, anchor = local_index[edges[ids]], int(local_index[reference])
    normalized_weight = reliability[ids] / np.max(reliability[ids])
    diagnostics["weight_normalization_factor"] = float(np.max(reliability[ids]))
    if np.any(normalized_weight < 1e-12):
        reasons[ids] = "unsupported_weight_dynamic_range"
        return finish("unsupported_weight_dynamic_range")
    initial = _tree_potentials(len(vertices), local_edges, integer_observation, normalized_weight, anchor)
    if not np.isfinite(initial).all() or np.any(np.abs(initial) > 2 ** 52):
        reasons[ids] = "integer_phase_precision_exceeded"
        return finish("integer_phase_precision_exceeded")
    before_local = initial[local_edges[:, 1]] - initial[local_edges[:, 0]] - integer_observation
    before[ids] = before_local
    diagnostics["before"] = _summary(before_local, normalized_weight)
    incidence, free = _incidence(len(vertices), local_edges, anchor)
    if not np.any(before_local):
        candidate = initial
        diagnostics["primal_solver"] = "exact_consistent_graph"
        diagnostics["maximum_primal_rounding_error_cycles"] = 0.
    else:
        _cancel(cancel)
        count = len(ids)
        equality = sparse.hstack((incidence, -sparse.eye(count), sparse.eye(count)), format="csr")
        objective = np.r_[np.zeros(len(free)), normalized_weight, normalized_weight]
        try:
            solution = linprog(objective, A_eq=equality, b_eq=integer_observation,
                               bounds=[(None, None)] * len(free) + [(0., None)] * (2 * count),
                               method="highs-ds", options=_LP_OPTIONS)
        except (RuntimeError, ValueError) as exc:
            _cancel(cancel)
            diagnostics.update(primal_solver="scipy_highs_dual_simplex", primal_solver_message=str(exc))
            reasons[ids] = "primal_optimization_failed"
            return finish("primal_optimization_failed")
        _cancel(cancel)
        diagnostics.update(primal_solver="scipy_highs_dual_simplex", primal_solver_status=int(solution.status),
                           primal_solver_message=str(solution.message))
        if not solution.success or solution.status != 0 or not np.isfinite(solution.x).all():
            reasons[ids] = "primal_optimization_failed"
            return finish("primal_optimization_failed")
        potential = solution.x[:len(free)]
        rounding_error = float(np.max(np.abs(potential - np.rint(potential)), initial=0.))
        equality_error = float(np.max(np.abs(equality @ solution.x - integer_observation), initial=0.))
        diagnostics.update(maximum_primal_rounding_error_cycles=rounding_error, maximum_primal_equality_error_cycles=equality_error)
        if rounding_error > _INTEGER_TOLERANCE or equality_error > _INTEGER_TOLERANCE or np.any(np.abs(potential) > 2 ** 52):
            reasons[ids] = "primal_integrality_or_feasibility_failed"
            return finish("primal_integrality_or_feasibility_failed")
        candidate = np.zeros(len(vertices))
        candidate[free] = np.rint(potential)
        rounded_objective = float(np.dot(normalized_weight, np.abs(incidence @ candidate[free] - integer_observation)))
        if abs(rounded_objective - solution.fun) > 1e-7 * max(1., abs(solution.fun)):
            reasons[ids] = "rounded_primal_objective_changed"
            return finish("rounded_primal_objective_changed")
    residual = candidate[local_edges[:, 1]] - candidate[local_edges[:, 0]] - integer_observation
    after[ids] = residual
    good = residual == 0
    rejected_count_fraction = float(np.mean(~good))
    rejected_weight_fraction = float(np.sum(normalized_weight[~good]) / np.sum(normalized_weight))
    diagnostics.update(after=_summary(residual, normalized_weight),
                       inconsistent_edge_ids=ids[~good].tolist(),
                       rejected_count_fraction=rejected_count_fraction, rejected_weight_fraction=rejected_weight_fraction)
    reasons[ids[~good]], reasons[ids[good]] = "inconsistent_integer_cycle", "optimization_not_certified"
    if rejected_count_fraction > max_rejected_fraction + 1e-12 or rejected_weight_fraction > max_rejected_fraction + 1e-12:
        return finish("excessive_inconsistent_constraints")
    if not _reachable(len(vertices), local_edges[good], anchor).all():
        return finish("zero_residual_graph_not_connected")
    if not np.any(~good):
        certificate = {"valid": True, "kind": "exact_zero_residual_connected_graph",
                       "achieved_relative_margin": 1., "minimum_accepted_edge_absolute_slack": float(np.min(normalized_weight)),
                       "dual_divergence_l1": 0., "strict_gap_lower_bound_per_total_accepted_edge_change": float(np.min(normalized_weight)),
                       "primal_duality_gap": 0., "interpretation": "unique optimum of the supplied weighted-L1 graph problem only"}
    else:
        certificate = _dual_certificate(incidence, integer_observation, candidate[free], residual, normalized_weight, min_dual_margin, cancel)
    diagnostics["certificate"] = certificate
    if not certificate["valid"]:
        return finish("optimization_uniqueness_not_certified")
    diagnostics["optimization_certificate_valid"] = True
    good_ids = np.flatnonzero(good)
    bridge = _bridges(len(vertices), local_edges[good])
    non_bridge_good = good_ids[~bridge]
    supported_component = _reachable(len(vertices), local_edges[non_bridge_good], anchor)
    diagnostics["redundancy_removed_edge_ids"] = ids[good_ids[bridge]].tolist()
    reasons[ids[good_ids[bridge]]] = "bridge_without_redundancy"
    if supported_component.sum() < 3:
        reasons[ids[good]] = "insufficient_redundant_reference_support"
        return finish("insufficient_redundant_reference_support")
    retained = non_bridge_good[supported_component[local_edges[non_bridge_good, 0]] & supported_component[local_edges[non_bridge_good, 1]]]
    accepted_local_vertices = np.flatnonzero(supported_component)
    accepted_global_vertices = vertices[accepted_local_vertices]
    values = phase[accepted_global_vertices] - phase[reference] + _TAU * candidate[accepted_local_vertices]
    preservation_error = np.abs(np.angle(np.exp(1j * (values - (phase[accepted_global_vertices] - phase[reference])))))
    diagnostics["maximum_output_rewrap_error_rad"] = float(np.max(preservation_error, initial=0.))
    if np.any(preservation_error > 1e-6):
        return finish("output_integer_phase_precision_exceeded")
    output[accepted_global_vertices], labels[accepted_global_vertices] = values, candidate[accepted_local_vertices]
    accepted_vertices[accepted_global_vertices] = True
    accepted_edges[ids[retained]] = True
    reasons[ids[retained]] = "accepted"
    excluded_good = ids[good & ~accepted_edges[ids]]
    still_pending = reasons[excluded_good] == "optimization_not_certified"
    reasons[excluded_good[still_pending]] = "outside_redundant_reference_component"
    support[:] = np.bincount(edges[accepted_edges].ravel(), minlength=n)
    diagnostics["status"] = "CERTIFIED_CONSENSUS" if np.all(accepted_vertices[np.isfinite(phase)]) else "PARTIAL_CERTIFIED_CONSENSUS"
    return finish("certified_optimization_with_redundant_reference_support")
