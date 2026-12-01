"""Spatial unwrapping of time increments with redundant temporal integration.

Absolute spatial phase gradients can exceed pi while the *change* of those
gradients over a short time interval remains resolvable. This backend unwraps
the spatial field of phase changes on several bounded temporal links, then
integrates the recovered changes through a temporal graph anchored at the
original reference acquisition. It does not prescribe a linear velocity or
polynomial motion model and it never replaces missing phases by interpolation.

The operation is different from independently calling ``numpy.unwrap`` on
each point: every accepted temporal link needs a spatial path to the fixed
component reference; spatial bridges and unsafe arcs can be rejected; several
temporal paths must agree before an integer branch is accepted. Temporal graph
conflicts invalidate the affected point by default. An explicit optional policy
can retain a unique weighted-L1 integer consensus with a strict dual
certificate and published rejected links. Neither policy averages phase data.

Observability assumption: on each accepted interval, the true spatial
neighbour differences of the reference-relative phase CHANGE are normally
less than pi. ``max_gap_days`` limits how far that assumption is extrapolated.
Wrapped data cannot establish the assumption: a perfectly aliased linear
increment field can satisfy every graph cycle. Internal consistency is not a
physical validation, and this is not StaMPS/SNAPHU equivalence.

Background on multidimensional phase unwrapping, not an implementation claim:
Hooper and Zebker (2007), https://doi.org/10.1364/JOSAA.24.002737.
This module is an original, conservative graph construction.
"""
from __future__ import annotations

from dataclasses import dataclass
from numbers import Real
from typing import Callable

import numpy as np
from scipy.sparse.csgraph import connected_components, minimum_spanning_tree

from .model import InputError
from .network import (
    Network, UnwrapConfig, UnwrapResult, _adjacency, _check_cancel,
    _unwrap_connected, _validate_network, _wrap,
)
from .temporal_consensus import reconcile_temporal_cycles

_TAU = 2 * np.pi

# Stored in support['unresolved_reason']; zero always means an actual output.
RESOLVED = 0
MISSING_OBSERVATION = 1
MISSING_COMPONENT_REFERENCE = 2
NO_TEMPORAL_PATH = 3
TEMPORAL_CYCLE_CONFLICT = 4
NO_SPATIAL_SUPPORT = 5
MISSING_REFERENCE_EPOCH = 6

CONSENSUS_REASON_CODES = {
    0: "not_attempted",
    1: "certified_optimization_with_redundant_reference_support",
    2: "missing_original_reference",
    3: "insufficient_reference_component",
    4: "input_integer_congruence_failed",
    5: "unsupported_weight_dynamic_range",
    6: "integer_phase_precision_exceeded",
    7: "primal_optimization_failed",
    8: "primal_integrality_or_feasibility_failed",
    9: "rounded_primal_objective_changed",
    10: "excessive_inconsistent_constraints",
    11: "zero_residual_graph_not_connected",
    12: "optimization_uniqueness_not_certified",
    13: "insufficient_redundant_reference_support",
    14: "output_integer_phase_precision_exceeded",
    15: "unclassified_consensus_failure",
}
_CONSENSUS_REASON_LOOKUP = {reason: code for code, reason in CONSENSUS_REASON_CODES.items()}


@dataclass(frozen=True)
class SpaceTimeUnwrapConfig:
    """Explicit support and resource limits for the time-increment network.

    ``temporal_neighbors`` counts acquisition indexes, not valid observations
    of an individual point. Three links forward allow a single missing date
    to retain redundant paths; longer observation holes may remain unresolved.

    Redundancy means two edge-disjoint graph paths to the anchor, obtained by
    removing graph bridges. It protects against one unsupported connector,
    but is not independent physical evidence. Setting a redundancy flag False
    permits tree-supported estimates and marks the product REVIEW_REQUIRED.

    ``cycle_policy='reject'`` preserves strict rejection. ``'l1_consensus'``
    attempts an anchored weighted-L1 integer consensus only when the strict
    temporal graph detects contradictory cycles. A certificate proves unique
    optimization of the supplied link observations, not physical truth. The
    original conflict remains a REVIEW_REQUIRED condition after recovery.
    """

    max_gap_days: float = 48.0
    temporal_neighbors: int = 3
    require_spatial_redundancy: bool = True
    require_temporal_redundancy: bool = True
    max_spatial_refinements: int = 2
    temporal_cycle_tolerance_rad: float = 0.1
    max_temporal_links: int = 4096
    max_working_memory_mb: float = 1024.0
    cycle_policy: str = "reject"
    max_rejected_link_fraction: float = 0.15
    min_consensus_dual_margin: float = 0.02

    def validate(self) -> None:
        for name in ("max_gap_days", "temporal_cycle_tolerance_rad", "max_working_memory_mb"):
            value = getattr(self, name)
            if (isinstance(value, (bool, np.bool_)) or not isinstance(value, Real)
                    or not np.isfinite(value) or value <= 0):
                raise InputError(f"{name} must be finite and positive")
        if self.temporal_cycle_tolerance_rad >= np.pi:
            raise InputError("temporal_cycle_tolerance_rad must be smaller than pi")
        for name in ("temporal_neighbors", "max_spatial_refinements", "max_temporal_links"):
            value = getattr(self, name)
            if (isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer))
                    or value < 1):
                raise InputError(f"{name} must be a positive integer")
        for name in ("require_spatial_redundancy", "require_temporal_redundancy"):
            if not isinstance(getattr(self, name), (bool, np.bool_)):
                raise InputError(f"{name} must be boolean")
        if self.require_temporal_redundancy and self.temporal_neighbors < 2:
            raise InputError("Temporal redundancy needs at least two temporal neighbours")
        if not isinstance(self.cycle_policy, str) or self.cycle_policy not in ("reject", "l1_consensus"):
            raise InputError("cycle_policy must be reject or l1_consensus")
        for name, lower_closed, upper_closed in (("max_rejected_link_fraction", True, False),
                                                 ("min_consensus_dual_margin", False, True)):
            value = getattr(self, name)
            if (isinstance(value, (bool, np.bool_)) or not isinstance(value, Real) or not np.isfinite(value)
                    or (value < 0 if lower_closed else value <= 0)
                    or (value > 1 if upper_closed else value >= 1)):
                raise InputError(f"{name} is outside its supported unit interval")


def _bridge_mask(n: int, edges: np.ndarray) -> np.ndarray:
    """Return graph bridges using an iterative Tarjan traversal.

    The iterative form avoids Python recursion depth limits on long temporal
    or spatial chains. Edges must be unique, undirected, and non-self edges.
    """
    adjacency: list[list[tuple[int, int]]] = [[] for _ in range(n)]
    for index, (a, b) in enumerate(edges):
        a, b = int(a), int(b)
        adjacency[a].append((b, index))
        adjacency[b].append((a, index))
    discovery = np.full(n, -1, dtype=np.int64)
    low = np.full(n, -1, dtype=np.int64)
    parent = np.full(n, -1, dtype=np.int64)
    parent_edge = np.full(n, -1, dtype=np.int64)
    bridges = np.zeros(len(edges), dtype=bool)
    clock = 0
    for root in range(n):
        if discovery[root] >= 0:
            continue
        discovery[root] = low[root] = clock
        clock += 1
        stack = [(root, 0)]
        while stack:
            vertex, position = stack[-1]
            if position == len(adjacency[vertex]):
                stack.pop()
                previous = parent[vertex]
                if previous >= 0:
                    low[previous] = min(low[previous], low[vertex])
                    if low[vertex] > discovery[previous]:
                        bridges[parent_edge[vertex]] = True
                continue
            neighbor, edge_id = adjacency[vertex][position]
            stack[-1] = (vertex, position + 1)
            if edge_id == parent_edge[vertex]:
                continue
            if discovery[neighbor] < 0:
                parent[neighbor] = vertex
                parent_edge[neighbor] = edge_id
                discovery[neighbor] = low[neighbor] = clock
                clock += 1
                stack.append((neighbor, 0))
            else:
                low[vertex] = min(low[vertex], discovery[neighbor])
    return bridges


def _anchor_subgraph(n, edges, anchor, require_redundancy):
    retained = np.arange(len(edges), dtype=np.int64)
    if require_redundancy and len(edges):
        retained = retained[~_bridge_mask(n, edges)]
    usable = edges[retained]
    _, labels = connected_components(_adjacency(n, usable), directed=False)
    members = np.flatnonzero(labels == labels[anchor])
    selected = (labels[usable[:, 0]] == labels[anchor]) & (labels[usable[:, 1]] == labels[anchor])
    return members, retained[selected]


def _temporal_links(days, config):
    pairs = []
    for first in range(len(days)):
        for second in range(first + 1, min(len(days), first + 1 + config.temporal_neighbors)):
            if days[second] - days[first] > config.max_gap_days:
                break
            pairs.append((first, second))
            if len(pairs) > config.max_temporal_links:
                raise InputError("Requested temporal network exceeds max_temporal_links")
    return np.asarray(pairs, dtype=np.int64).reshape(-1, 2)


def _integrate_temporal_graph(base, pairs, increments, weights, reference, config):
    """Integrate measured continuous increments, without fitting a motion model.

    If all cycles close, any spanning tree produces the same integer labels.
    If they do not, there is no exact simultaneous solution; report a conflict
    rather than choosing a convenient subset of contradictory temporal arcs.
    """
    t = len(base)
    valid = np.isfinite(increments) & np.isfinite(weights) & (weights > 0)
    link_ids = np.flatnonzero(valid)
    local_pairs = pairs[link_ids]
    output = np.full(t, np.nan)
    support_count = np.zeros(t, dtype=np.int32)
    if not np.isfinite(base[reference]):
        return output, support_count, np.nan, False
    members, retained = _anchor_subgraph(t, local_pairs, reference, config.require_temporal_redundancy)
    link_ids = link_ids[retained]
    local_pairs = pairs[link_ids]
    output[reference] = 0.0
    if len(members) < 2 or not len(link_ids):
        return output, support_count, np.nan, False
    row = np.full(t, -1, dtype=np.int64)
    row[members] = np.arange(len(members))
    compact_pairs = row[local_pairs]
    tree = minimum_spanning_tree(_adjacency(len(members), compact_pairs, 1 / weights[link_ids])).tocoo()
    lookup = {(int(a), int(b)): int(k) for (a, b), k in zip(compact_pairs, link_ids)}
    adjacency: list[list[tuple[int, float]]] = [[] for _ in members]
    for a, b in zip(tree.row, tree.col):
        low, high = min(int(a), int(b)), max(int(a), int(b))
        value = float(increments[lookup[(low, high)]])
        adjacency[low].append((high, value))
        adjacency[high].append((low, -value))
    values = np.full(len(members), np.nan)
    values[row[reference]] = 0
    pending = [int(row[reference])]
    while pending:
        point = pending.pop()
        for neighbor, value in adjacency[point]:
            if not np.isfinite(values[neighbor]):
                values[neighbor] = values[point] + value
                pending.append(neighbor)
    # Continuous increments are themselves congruent to endpoint phases.
    # Remove accumulation roundoff while preserving every observation exactly.
    values = base[members] + _TAU * np.rint((values - base[members]) / _TAU)
    values[row[reference]] = 0
    residual = values[compact_pairs[:, 1]] - values[compact_pairs[:, 0]] - increments[link_ids]
    rms = float(np.sqrt(np.mean(residual ** 2)))
    if np.any(np.abs(residual) > config.temporal_cycle_tolerance_rad):
        # Keep only the mathematical datum. No velocity is inferred from it.
        return output, support_count, rms, True
    output[members] = values
    np.add.at(support_count, local_pairs[:, 0], 1)
    np.add.at(support_count, local_pairs[:, 1], 1)
    return output, support_count, rms, False


def unwrap_space_time(
    phase_rad: np.ndarray,
    network: Network,
    *,
    days: np.ndarray,
    reference_epoch: int = 0,
    reference_point: int = 0,
    point_quality: np.ndarray | None = None,
    config: SpaceTimeUnwrapConfig | None = None,
    spatial_config: UnwrapConfig | None = None,
    progress: Callable[[str, float], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> UnwrapResult:
    """Resolve time increments spatially and integrate only supported paths.

    ``phase_rad`` is points x acquisitions, after any initial DEM correction.
    ``days`` are strictly increasing acquisition times in days, with arbitrary
    origin. The input reference epoch must contain zero wherever observed.
    No date is silently dropped and no later interval receives a new datum.

    The returned edge residual is RMS of spatial *increment-field* branch
    residuals over accepted temporal links, not of the absolute phase field.
    ``support`` contains temporal graph counts, original strict cycle residuals,
    reason codes, temporal links, and optional-consensus certificates/rejections.
    Consensus integer flags use -1 when not attempted, and scalar diagnostics
    use NaN when unavailable. The rejected-link mask has -1 for an unattempted
    point, 0 for a retained link, and 1 for every link excluded by consensus.
    """
    cfg = config or SpaceTimeUnwrapConfig()
    scfg = spatial_config or UnwrapConfig()
    cfg.validate()
    scfg.validate()
    raw = np.asarray(phase_rad)
    if raw.dtype.kind not in "fiu":
        raise InputError("phase_rad must contain real numbers")
    phase = raw.astype(float, copy=False)
    if phase.ndim != 2 or phase.shape[0] < 1 or phase.shape[1] < 3 or np.any(np.isinf(phase)):
        raise InputError("phase_rad must be a nonempty points x epochs array with at least three epochs; missing values use NaN")
    n, t = phase.shape
    for name, value, size in (("reference_epoch", reference_epoch, t), ("reference_point", reference_point, n)):
        if (isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer))
                or not 0 <= value < size):
            raise InputError(f"Invalid {name}")
    master = phase[:, reference_epoch]
    if np.any(np.abs(master[np.isfinite(master)]) > 1e-6):
        raise InputError("Reference epoch phases must be zero")
    raw_days = np.asarray(days)
    if raw_days.dtype.kind not in "fiu":
        raise InputError("days must contain numeric acquisition times")
    days = raw_days.astype(float, copy=False)
    if days.shape != (t,) or not np.all(np.isfinite(days)) or np.any(np.diff(days) <= 0):
        raise InputError("days must be finite, strictly increasing, and match acquisitions")
    edges, distance, labels = _validate_network(network, n)
    if point_quality is None:
        quality = np.ones(n)
    else:
        quality = np.asarray(point_quality)
        if quality.dtype.kind not in "fiu":
            raise InputError("point_quality must contain real numbers")
        quality = quality.astype(float, copy=False)
        if quality.shape != (n,) or not np.all(np.isfinite(quality)) or np.any(quality < 0) or np.any(quality > 1):
            raise InputError("point_quality must contain one finite [0, 1] value per point")
        quality = np.maximum(quality, 1e-8)
    _check_cancel(cancel)
    pairs = _temporal_links(days, cfg)
    link_days = days[pairs[:, 1]] - days[pairs[:, 0]]
    # Include the persisted consensus rejection state for every point/link,
    # certificate arrays, and a conservative allowance for per-point reports.
    consensus_overhead = n * 96
    if cfg.cycle_policy == "l1_consensus":
        consensus_overhead += min(n, 20) * 4096 + (len(pairs) + t) * 256
    estimated_mb = (n * len(pairs) * 13 + n * t * 30 + len(edges) * 80 + consensus_overhead) / 1024 ** 2
    if estimated_mb > cfg.max_working_memory_mb:
        raise InputError(f"Estimated space-time working set {estimated_mb:.1f} MiB exceeds max_working_memory_mb")

    references = {}
    members = {}
    edge_ids = {}
    local_edges = {}
    observations = np.isfinite(phase)
    availability = observations.sum(axis=1)
    relative = np.full_like(phase, np.nan)
    reasons = np.full((n, t), NO_TEMPORAL_PATH, dtype=np.uint8)
    reasons[~observations] = MISSING_OBSERVATION
    for component in range(int(labels.max()) + 1):
        points = np.flatnonzero(labels == component)
        members[component] = points
        ids = np.flatnonzero(labels[edges[:, 0]] == component)
        edge_ids[component] = ids
        local_edges[component] = np.searchsorted(points, edges[ids])
        if labels[reference_point] == component:
            anchor = int(reference_point)
        else:
            order = np.lexsort((points, -quality[points], -availability[points]))
            anchor = int(points[order[0]])
        references[component] = anchor
        relative[points] = _wrap(phase[points] - phase[anchor])
        missing_reference = ~observations[anchor]
        if np.any(missing_reference):
            sub = reasons[points]
            sub[:, missing_reference] = MISSING_COMPONENT_REFERENCE
            sub[~observations[points]] = MISSING_OBSERVATION
            reasons[points] = sub
    increments = np.full((n, len(pairs)), np.nan)
    link_weight = np.zeros((n, len(pairs)), dtype=np.float32)
    spatial_support = np.zeros((n, t), dtype=np.int32)
    edge_square = np.zeros(len(edges))
    edge_count = np.zeros(len(edges), dtype=np.int32)
    link_reports = []
    rejected_arc_count = 0
    solver_converged = True
    typical_gap = max(float(np.median(np.diff(days))), np.finfo(float).eps)

    for link, (first, second) in enumerate(pairs):
        _check_cancel(cancel)
        report = {"first_epoch": int(first), "second_epoch": int(second),
                  "gap_days": float(link_days[link]), "resolved_points": 0,
                  "rejected_spatial_arcs": 0, "missing_anchor_components": []}
        for component, points in members.items():
            if len(points) < scfg.min_component_size:
                continue
            anchor = references[component]
            if not (observations[anchor, first] and observations[anchor, second]):
                report["missing_anchor_components"].append(component)
                continue
            finite = np.isfinite(relative[points, first]) & np.isfinite(relative[points, second])
            valid_points = np.flatnonzero(finite)
            mapping = np.full(len(points), -1, dtype=np.int64)
            mapping[valid_points] = np.arange(len(valid_points))
            component_edges = local_edges[component]
            valid_edges = finite[component_edges[:, 0]] & finite[component_edges[:, 1]]
            ids = edge_ids[component][valid_edges]
            candidate_edges = mapping[component_edges[valid_edges]]
            candidate_points = points[valid_points]
            anchor_index = int(mapping[np.searchsorted(points, anchor)])
            # Each refinement removes unsupported arcs, never invents a long
            # spatial connection or promotes a disconnected fragment's datum.
            accepted = None
            for refinement in range(cfg.max_spatial_refinements + 1):
                keep_points, keep_edges = _anchor_subgraph(
                    len(candidate_points), candidate_edges, anchor_index, cfg.require_spatial_redundancy)
                if len(keep_points) < scfg.min_component_size:
                    break
                compact = np.full(len(candidate_points), -1, dtype=np.int64)
                compact[keep_points] = np.arange(len(keep_points))
                ids = ids[keep_edges]
                candidate_edges = compact[candidate_edges[keep_edges]]
                candidate_points = candidate_points[keep_points]
                anchor_index = int(compact[anchor_index])
                change = _wrap(relative[candidate_points, second] - relative[candidate_points, first])
                values, residual, converged = _unwrap_connected(
                    change, candidate_edges, distance[ids], quality[candidate_points],
                    anchor_index, scfg, cancel)
                solver_converged &= converged
                delta = _wrap(change[candidate_edges[:, 1]] - change[candidate_edges[:, 0]])
                unsafe = ((np.abs(residual) > scfg.closure_tolerance_rad)
                          | (np.abs(delta) >= np.pi - scfg.near_pi_margin_rad))
                if not np.any(unsafe) and converged:
                    accepted = values, residual
                    break
                removed = int(np.count_nonzero(unsafe))
                report["rejected_spatial_arcs"] += removed
                if refinement == cfg.max_spatial_refinements or not removed:
                    break
                ids = ids[~unsafe]
                candidate_edges = candidate_edges[~unsafe]
            if accepted is None:
                continue
            values, residual = accepted
            increments[candidate_points, link] = values
            degree = np.bincount(candidate_edges.ravel(), minlength=len(candidate_points))
            weight = quality[candidate_points] * np.minimum(1.0, degree / 4)
            weight /= 1 + (link_days[link] / typical_gap) ** 2
            link_weight[candidate_points, link] = np.maximum(weight, 1e-8)
            spatial_support[candidate_points, first] += 1
            spatial_support[candidate_points, second] += 1
            edge_square[ids] += residual ** 2
            edge_count[ids] += 1
            report["resolved_points"] += len(candidate_points)
        rejected_arc_count += report["rejected_spatial_arcs"]
        link_reports.append(report)
        if progress is not None:
            progress("unwrap_spacetime_links", (link + 1) / max(1, len(pairs)))

    output = np.full_like(phase, np.nan)
    temporal_support = np.zeros((n, t), dtype=np.int32)
    temporal_rms = np.full(n, np.nan)
    conflicts = np.zeros(n, dtype=bool)
    consensus_attempted = np.zeros(n, dtype=bool)
    consensus_certificate = np.full(n, -1, dtype=np.int8)
    consensus_reason = np.zeros(n, dtype=np.uint8)
    consensus_solver_status = np.full(n, -2, dtype=np.int8)
    consensus_rejected = np.full((n, len(pairs)), -1, dtype=np.int8)
    consensus_rejected_count = np.full(n, -1, dtype=np.int32)
    consensus_rejected_fraction = np.full(n, np.nan)
    consensus_inconsistent_count = np.full(n, -1, dtype=np.int32)
    consensus_inconsistent_fraction = np.full(n, np.nan)
    consensus_inconsistent_weight_fraction = np.full(n, np.nan)
    consensus_margin = np.full(n, np.nan)
    consensus_slack = np.full(n, np.nan)
    consensus_divergence = np.full(n, np.nan)
    consensus_roundoff = np.full(n, np.nan)
    consensus_gap = np.full(n, np.nan)
    consensus_repaired = np.zeros(n, dtype=bool)
    consensus_reports = []
    consensus_reason_counts = {}
    available_link_ends = np.zeros(t, dtype=np.int32)
    if len(pairs):
        np.add.at(available_link_ends, pairs[:, 0], 1)
        np.add.at(available_link_ends, pairs[:, 1], 1)
    for point in range(n):
        if point % 128 == 0:
            _check_cancel(cancel)
        if not np.isfinite(relative[point, reference_epoch]):
            reasons[point, np.isfinite(relative[point])] = MISSING_REFERENCE_EPOCH
            continue
        values, counts, cycle_rms, conflict = _integrate_temporal_graph(
            relative[point], pairs, increments[point], link_weight[point], reference_epoch, cfg)
        # The strict graph remains the conflict detector. Its RMS and conflict
        # flag are retained even if the optional consensus recovers support.
        if conflict and cfg.cycle_policy == "l1_consensus":
            consensus_attempted[point] = True
            repaired = reconcile_temporal_cycles(
                relative[point], pairs, increments[point], link_weight[point], reference_epoch,
                max_rejected_fraction=cfg.max_rejected_link_fraction,
                min_dual_margin=cfg.min_consensus_dual_margin, cancel=cancel)
            details = repaired.diagnostics
            values, counts = repaired.phase_rad, repaired.support_count
            consensus_certificate[point] = int(details["optimization_certificate_valid"])
            reason = details["reason"]
            consensus_reason[point] = _CONSENSUS_REASON_LOOKUP.get(reason, 15)
            consensus_solver_status[point] = details.get("primal_solver_status", -1)
            consensus_reason_counts[reason] = consensus_reason_counts.get(reason, 0) + 1
            consensus_rejected[point] = (~repaired.accepted_edges).astype(np.int8)
            consensus_rejected_count[point] = int(np.count_nonzero(~repaired.accepted_edges))
            consensus_rejected_fraction[point] = float(np.mean(~repaired.accepted_edges))
            inconsistent_ids = details.get("inconsistent_edge_ids")
            if inconsistent_ids is not None:
                consensus_inconsistent_count[point] = len(inconsistent_ids)
            consensus_inconsistent_fraction[point] = details.get("rejected_count_fraction", np.nan)
            consensus_inconsistent_weight_fraction[point] = details.get("rejected_weight_fraction", np.nan)
            certificate = details.get("certificate", {})
            consensus_margin[point] = certificate.get("achieved_relative_margin", np.nan)
            consensus_slack[point] = certificate.get("minimum_accepted_edge_absolute_slack", np.nan)
            consensus_divergence[point] = certificate.get("dual_divergence_l1", np.nan)
            consensus_roundoff[point] = certificate.get("dual_divergence_roundoff_bound", np.nan)
            consensus_gap[point] = certificate.get("strict_gap_lower_bound_per_total_accepted_edge_change", np.nan)
            consensus_repaired[point] = np.count_nonzero(np.isfinite(values)) > 1
            if len(consensus_reports) < 20 and consensus_reason_counts[reason] <= 3:
                # Complete per-point evidence belongs in numeric support
                # arrays. Keep bounded examples without repeated date/link
                # inventories or unbounded native solver messages in metadata.
                example = {"point_index": int(point)}
                for name, value in details.items():
                    if name in ("reference_component_vertices", "inconsistent_edge_ids", "redundancy_removed_edge_ids"):
                        example[name + "_count"] = len(value)
                    elif isinstance(value, str):
                        example[name] = value[:512]
                    else:
                        example[name] = value
                consensus_reports.append(example)
        output[point], temporal_support[point], temporal_rms[point], conflicts[point] = values, counts, cycle_rms, conflict
        supported_observation = np.isfinite(relative[point])
        absent_spatial = (spatial_support[point] == 0) & (available_link_ends > 0)
        reasons[point, supported_observation & absent_spatial] = NO_SPATIAL_SUPPORT
        if conflict and not consensus_repaired[point]:
            reasons[point, supported_observation] = TEMPORAL_CYCLE_CONFLICT
        reasons[point, np.isfinite(values)] = RESOLVED
        if progress is not None and (point % 128 == 0 or point + 1 == n):
            progress("unwrap_spacetime_integrate", (point + 1) / n)
    edge_rms = np.full(len(edges), np.nan)
    valid_edge = edge_count > 0
    edge_rms[valid_edge] = np.sqrt(edge_square[valid_edge] / edge_count[valid_edge])
    observed_relative = np.isfinite(relative)
    unresolved = observed_relative & ~np.isfinite(output)
    unresolved[:, reference_epoch] = False
    per_epoch = []
    for epoch in range(t):
        per_epoch.append({"epoch_index": epoch, "observed_points": int(observations[:, epoch].sum()),
                          "resolved_points": int(np.isfinite(output[:, epoch]).sum()),
                          "unresolved_observed_points": int((observations[:, epoch] & ~np.isfinite(output[:, epoch])).sum())})
    rejected = int(unresolved.sum())
    weak_graph = not cfg.require_spatial_redundancy or not cfg.require_temporal_redundancy
    quality_status = ("REVIEW_REQUIRED" if rejected or rejected_arc_count or conflicts.any()
                      or not solver_converged or weak_graph or not len(pairs)
                      or np.any(observations & ~np.isfinite(output))
                      else "INTERNAL_CONSISTENCY_ONLY")
    diagnostics = {
        "algorithm": "spatial_increment_unwrap_with_redundant_temporal_graph",
        "stamps_unwrapping_equivalent": False,
        "integer_cycle_uniqueness_certified": False,
        "scientific_status": "NOT_INDEPENDENTLY_VALIDATED",
        "quality_status": quality_status,
        "component_count": len(members), "component_sizes": [len(members[k]) for k in members],
        "independent_component_datums": len(members) > 1,
        "reference_points": {str(k): v for k, v in references.items()},
        "reference_epoch": int(reference_epoch),
        "temporal_link_count": len(pairs), "max_gap_days": float(cfg.max_gap_days),
        "temporal_neighbors": int(cfg.temporal_neighbors),
        "require_spatial_redundancy": bool(cfg.require_spatial_redundancy),
        "require_temporal_redundancy": bool(cfg.require_temporal_redundancy),
        "rejected_spatial_arc_count": rejected_arc_count,
        "temporal_cycle_conflict_points": int(conflicts.sum()),
        "temporal_cycle_policy": cfg.cycle_policy,
        "temporal_consensus_attempted_points": int(consensus_attempted.sum()),
        "temporal_consensus_repaired_points": int(consensus_repaired.sum()),
        "temporal_consensus_unrepaired_points": int(np.count_nonzero(consensus_attempted & ~consensus_repaired)),
        "temporal_consensus_optimization_certificate_points": int(np.count_nonzero(consensus_certificate == 1)),
        "temporal_consensus_recovered_nonreference_observations": int(np.count_nonzero(np.isfinite(output[consensus_repaired]))) - int(consensus_repaired.sum()),
        "temporal_consensus_max_rejected_link_fraction": float(cfg.max_rejected_link_fraction),
        "temporal_consensus_min_dual_margin": float(cfg.min_consensus_dual_margin),
        "temporal_consensus_reports": consensus_reports,
        "temporal_consensus_report_limit": {"per_reason": 3, "total": 20},
        "temporal_consensus_reason_counts": consensus_reason_counts,
        "temporal_consensus_reason_codes": {str(code): reason for code, reason in CONSENSUS_REASON_CODES.items()},
        "unresolved_observed_count": int(np.count_nonzero(observations & ~np.isfinite(output))),
        "failed_epochs": [report["epoch_index"] for report in per_epoch if report["resolved_points"] == 0],
        "solver_converged": bool(solver_converged),
        "per_epoch": per_epoch, "temporal_links": link_reports,
        "estimated_working_set_mb": float(estimated_mb),
        "edge_residual_definition": "spatial difference of unwrapped time increments minus its principal wrapped difference; RMS over accepted temporal links; not noise uncertainty",
        "support_units": {"temporal_support_count": "accepted incident temporal arcs", "spatial_support_count": "spatially supported incident temporal arcs",
                          "temporal_cycle_residual_rms_rad": "radians", "temporal_link_pairs": "zero-based acquisition indexes",
                          "temporal_consensus_attempted": "boolean per point",
                          "temporal_consensus_certificate_valid": "-1 not attempted, 0 failed, 1 unique weighted-L1 optimization certificate; not physical truth",
                          "temporal_consensus_reason": "per-point integer enum in temporal_consensus_reason_codes; 0 not attempted",
                          "temporal_consensus_solver_status": "SciPy primal LP status; -2 not attempted, -1 LP not run or no solver status",
                          "temporal_consensus_rejected_link_mask": "per point/link: -1 not attempted, 0 retained, 1 excluded including unavailable or unsupported links",
                          "temporal_consensus_rejected_link_count": "excluded links among all temporal_link_pairs; -1 not attempted",
                          "temporal_consensus_rejected_link_fraction": "excluded links divided by all configured temporal_link_pairs; NaN not attempted",
                          "temporal_consensus_inconsistent_link_count": "nonzero integer residual links in original-reference component; -1 unavailable",
                          "temporal_consensus_inconsistent_link_fraction": "inconsistent links divided by usable original-reference-component links; NaN unavailable",
                          "temporal_consensus_inconsistent_weight_fraction": "inconsistent weight divided by usable original-reference-component weight; NaN unavailable",
                          "temporal_consensus_dual_margin": "relative zero-residual edge subgradient slack; NaN unavailable",
                          "temporal_consensus_minimum_absolute_slack": "normalized-weight slack; NaN unavailable",
                          "temporal_consensus_divergence_l1": "computed L1 free-node dual divergence; NaN unavailable",
                          "temporal_consensus_divergence_roundoff_bound": "conservative floating-point accumulation allowance; NaN unavailable",
                          "temporal_consensus_strict_gap_bound": "objective gap bound per total zero-residual edge change; NaN unavailable",
                          "unresolved_reason": "integer enum"},
        "unresolved_reason_codes": {"0": "resolved", "1": "missing_observation", "2": "missing_component_reference",
                                    "3": "no_supported_temporal_path_to_original_reference", "4": "contradictory_temporal_cycle",
                                    "5": "no_supported_spatial_increment_network", "6": "missing_reference_epoch_observation"},
        "assumption": "Spatial neighbour differences of reference-relative phase CHANGE over each accepted temporal link are resolvable below pi; bounded time gaps and redundant graph paths do not prove this physical assumption.",
        "limitations": ["Absolute spatial gradients may exceed pi; interval spatial gradients must remain resolvable.",
                        "A spatially and temporally consistent integer alias can remain undetected.",
                        "No interpolation, linear velocity model, or replacement datum is used.",
                        "Strict mode rejects contradictory cycles. Explicit L1 consensus can retain a certified optimization solution while publishing excluded constraints and preserving REVIEW_REQUIRED.",
                        "An optimization uniqueness certificate is conditional on supplied temporal link integers and reliability weights; it does not establish physical deformation truth."],
    }
    return UnwrapResult(
        output, labels.copy(), references, edge_rms, diagnostics,
        support={"temporal_support_count": temporal_support, "spatial_support_count": spatial_support,
                 "temporal_cycle_residual_rms_rad": temporal_rms, "temporal_link_pairs": pairs,
                 "temporal_consensus_attempted": consensus_attempted,
                 "temporal_consensus_certificate_valid": consensus_certificate,
                 "temporal_consensus_reason": consensus_reason,
                 "temporal_consensus_solver_status": consensus_solver_status,
                 "temporal_consensus_rejected_link_mask": consensus_rejected,
                 "temporal_consensus_rejected_link_count": consensus_rejected_count,
                 "temporal_consensus_rejected_link_fraction": consensus_rejected_fraction,
                 "temporal_consensus_inconsistent_link_count": consensus_inconsistent_count,
                 "temporal_consensus_inconsistent_link_fraction": consensus_inconsistent_fraction,
                 "temporal_consensus_inconsistent_weight_fraction": consensus_inconsistent_weight_fraction,
                 "temporal_consensus_dual_margin": consensus_margin,
                 "temporal_consensus_minimum_absolute_slack": consensus_slack,
                 "temporal_consensus_divergence_l1": consensus_divergence,
                 "temporal_consensus_divergence_roundoff_bound": consensus_roundoff,
                 "temporal_consensus_strict_gap_bound": consensus_gap,
                 "unresolved_reason": reasons},
    )
