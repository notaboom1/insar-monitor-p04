"""Independent graph truths and deliberate ambiguity checks for cycle consensus."""
from itertools import combinations
from types import SimpleNamespace

import numpy as np
import pytest

from psinsar.model import InputError, ProcessingCancelled
from psinsar import temporal_consensus as consensus
from psinsar.temporal_consensus import reconcile_temporal_cycles


def fixture(n=5, reference=0):
    pairs = np.asarray(list(combinations(range(n), 2)), dtype=np.int64)
    # These are measured wrapped nonlinear phases, independent of the integer
    # graph. Labels include negative values and no linear-motion assumption.
    base = np.sin(np.arange(n) * 1.7) * 2.6
    labels = np.asarray([0, -2, 3, 1, -1, 4, -3, 2][:n], dtype=float)
    labels -= labels[reference]
    increments = base[pairs[:, 1]] - base[pairs[:, 0]]
    increments += 2 * np.pi * (labels[pairs[:, 1]] - labels[pairs[:, 0]])
    return base, pairs, increments, np.ones(len(pairs)), labels


def assert_unsupported(result, reference=0):
    assert result.diagnostics["status"] == "UNSUPPORTED"
    assert np.isnan(np.delete(result.phase_rad, reference)).all()
    assert not np.delete(result.accepted_vertices, reference).any()
    assert not result.accepted_edges.any()


def test_one_corrupted_k5_edge_recovers_integer_truth_and_preserves_measurement():
    base, pairs, increments, weights, labels = fixture()
    increments[0] += 2 * np.pi
    result = reconcile_temporal_cycles(base, pairs, increments, weights, 0)
    np.testing.assert_array_equal(result.integer_labels, labels)
    np.testing.assert_allclose(result.phase_rad, base - base[0] + 2 * np.pi * labels, atol=1e-12)
    np.testing.assert_allclose(np.angle(np.exp(1j * result.phase_rad)), base - base[0], atol=1e-12)
    assert result.diagnostics["status"] == "CERTIFIED_CONSENSUS"
    assert result.diagnostics["optimization_certificate_valid"]
    assert not result.diagnostics["physical_integer_ambiguity_certified"]
    np.testing.assert_array_equal(result.rejected_edge_ids, [0])
    assert result.edge_reasons[0] == "inconsistent_integer_cycle"
    assert result.residual_cycles_after[0] == -1
    assert result.diagnostics["after"]["weighted_l1_cycles"] < result.diagnostics["before"]["weighted_l1_cycles"]
    assert result.diagnostics["rejected_count_fraction"] == .1
    assert np.min(result.support_count) >= 3
    certificate = result.diagnostics["certificate"]
    assert certificate["achieved_relative_margin"] > .6
    assert certificate["minimum_accepted_edge_absolute_slack"] > certificate["dual_divergence_l1"] + 1e-10


def test_equal_weight_triangle_has_competing_integer_solutions():
    base, pairs, increments, weights, _ = fixture(n=3)
    increments[0] += 2 * np.pi
    result = reconcile_temporal_cycles(base, pairs, increments, weights, 0, max_rejected_fraction=.5)
    assert_unsupported(result)
    assert result.diagnostics["reason"] == "optimization_uniqueness_not_certified"
    assert not result.diagnostics["certificate"]["valid"]


def test_weighted_tie_rejected_even_with_connected_redundant_inlier_graph():
    # In K5 one unit-error edge of weight 3 competes exactly with the three
    # unit-weight links incident on its endpoint. Both branches cost 3.
    base, pairs, increments, weights, _ = fixture()
    increments[0] += 2 * np.pi
    weights[0] = 3.
    result = reconcile_temporal_cycles(base, pairs, increments, weights, 0, max_rejected_fraction=.5)
    assert_unsupported(result)
    assert result.diagnostics["reason"] == "optimization_uniqueness_not_certified"
    assert result.diagnostics["certificate"]["achieved_relative_margin"] <= 1e-9


def test_minority_clustered_errors_can_still_be_ambiguous():
    base, pairs, increments, weights, _ = fixture()
    # Two errors around vertex 1 compete with its other two links. A small
    # global corruption fraction does not establish vertex identifiability.
    increments[np.flatnonzero(np.all(pairs == [0, 1], axis=1))[0]] += 2 * np.pi
    increments[np.flatnonzero(np.all(pairs == [1, 2], axis=1))[0]] -= 2 * np.pi
    result = reconcile_temporal_cycles(base, pairs, increments, weights, 0, max_rejected_fraction=.5)
    assert_unsupported(result)
    assert result.diagnostics["reason"] == "optimization_uniqueness_not_certified"


@pytest.mark.parametrize("scale", [1e-9, 1., 1e9])
def test_negative_labels_middle_reference_orientations_and_weight_scaling(scale):
    base, pairs, increments, weights, labels = fixture(reference=2)
    increments[0] += 2 * np.pi
    permutation = np.random.default_rng(7).permutation(len(pairs))
    pairs, increments = pairs[permutation], increments[permutation]
    flip = np.arange(len(pairs)) % 2 == 1
    pairs[flip] = pairs[flip, ::-1]
    increments[flip] *= -1
    result = reconcile_temporal_cycles(base, pairs, increments, weights * scale, 2)
    np.testing.assert_array_equal(result.integer_labels, labels)
    np.testing.assert_allclose(result.phase_rad, base - base[2] + 2 * np.pi * labels, atol=1e-12)
    assert result.diagnostics["optimization_certificate_valid"]
    assert len(result.rejected_edge_ids) == 1
    assert permutation[result.rejected_edge_ids[0]] == 0


def test_count_and_weight_rejection_fractions_are_separate_guards():
    base, pairs, increments, weights, _ = fixture()
    increments[0] += 2 * np.pi
    weights[1:] = .49
    result = reconcile_temporal_cycles(base, pairs, increments, weights, 0)
    assert_unsupported(result)
    assert result.diagnostics["reason"] == "excessive_inconsistent_constraints"
    assert result.diagnostics["rejected_count_fraction"] < .15
    assert result.diagnostics["rejected_weight_fraction"] > .15

    base, pairs, increments, weights, _ = fixture(n=6)
    increments[:3] += 2 * np.pi
    weights[:3] = .01
    result = reconcile_temporal_cycles(base, pairs, increments, weights, 0)
    assert_unsupported(result)
    assert result.diagnostics["rejected_count_fraction"] > .15
    assert result.diagnostics["rejected_weight_fraction"] < .15


def test_disconnected_dates_and_missing_original_datum_are_not_reset():
    base, _, _, _, labels = fixture(n=6)
    pairs = np.asarray([[0, 1], [0, 2], [1, 2], [3, 4], [3, 5], [4, 5]])
    increments = base[pairs[:, 1]] - base[pairs[:, 0]] + 2 * np.pi * (labels[pairs[:, 1]] - labels[pairs[:, 0]])
    result = reconcile_temporal_cycles(base, pairs, increments, np.ones(6), 0)
    assert result.accepted_vertices[:3].all()
    assert np.isnan(result.phase_rad[3:]).all()
    assert np.all(result.edge_reasons[3:] == "outside_original_reference_component")
    assert result.diagnostics["status"] == "PARTIAL_CERTIFIED_CONSENSUS"
    base[0] = np.nan
    result = reconcile_temporal_cycles(base, pairs, increments, np.ones(6), 0)
    assert np.isnan(result.phase_rad).all()
    assert not result.accepted_vertices.any()
    assert result.diagnostics["reason"] == "missing_original_reference"


def test_graph_bridge_and_far_cycle_do_not_create_redundant_reference_support():
    base, _, _, _, labels = fixture(n=6)
    pairs = np.asarray([[0, 1], [0, 2], [1, 2], [2, 3], [3, 4], [3, 5], [4, 5]])
    increments = base[pairs[:, 1]] - base[pairs[:, 0]] + 2 * np.pi * (labels[pairs[:, 1]] - labels[pairs[:, 0]])
    result = reconcile_temporal_cycles(base, pairs, increments, np.ones(7), 0)
    assert result.accepted_vertices[:3].all()
    assert np.isnan(result.phase_rad[3:]).all()
    assert result.edge_reasons[3] == "bridge_without_redundancy"
    assert np.all(result.edge_reasons[4:] == "outside_redundant_reference_component")
    np.testing.assert_array_equal(result.support_count, [2, 2, 2, 0, 0, 0])
    assert result.diagnostics["optimization_certificate_valid"]


def test_missing_endpoint_is_never_interpolated_and_its_arcs_are_excluded():
    base, pairs, increments, weights, labels = fixture()
    base[2] = np.nan
    result = reconcile_temporal_cycles(base, pairs, increments, weights, 0)
    assert np.isnan(result.phase_rad[2])
    assert not result.accepted_vertices[2]
    assert not result.accepted_edges[np.any(pairs == 2, axis=1)].any()
    np.testing.assert_array_equal(result.integer_labels[[0, 1, 3, 4]], labels[[0, 1, 3, 4]])


def test_tree_only_support_is_not_accepted_despite_unique_zero_cost_optimum():
    base, pairs, increments, weights, _ = fixture()
    take = np.all(pairs[:, :1] == 0, axis=1)
    result = reconcile_temporal_cycles(base, pairs[take], increments[take], weights[take], 0)
    assert_unsupported(result)
    assert result.diagnostics["optimization_certificate_valid"]
    assert result.diagnostics["reason"] == "insufficient_redundant_reference_support"


def test_congruence_error_rejected_before_integer_rounding():
    base, pairs, increments, weights, _ = fixture()
    increments[0] += 2 * np.pi * 2e-7
    result = reconcile_temporal_cycles(base, pairs, increments, weights, 0)
    assert_unsupported(result)
    assert result.diagnostics["reason"] == "input_integer_congruence_failed"
    assert "primal_solver" not in result.diagnostics


def test_zero_and_nan_weights_are_not_constraints():
    base, pairs, increments, weights, labels = fixture()
    increments[:2] += 2 * np.pi
    weights[:2] = [0., np.nan]
    result = reconcile_temporal_cycles(base, pairs, increments, weights, 0)
    np.testing.assert_array_equal(result.integer_labels, labels)
    np.testing.assert_array_equal(result.rejected_edge_ids, [0, 1])
    assert np.all(result.edge_reasons[:2] == "missing_observation_or_weight")


def test_consistent_adversarial_alias_is_only_an_optimization_certificate():
    base, pairs, increments, weights, labels = fixture()
    alias = np.array([0, 2, -3, 0, 4])
    increments += 2 * np.pi * (alias[pairs[:, 1]] - alias[pairs[:, 0]])
    result = reconcile_temporal_cycles(base, pairs, increments, weights, 0)
    np.testing.assert_array_equal(result.integer_labels, labels + alias)
    assert result.diagnostics["optimization_certificate_valid"]
    assert not result.diagnostics["physical_integer_ambiguity_certified"]
    assert "consistently aliased" in result.diagnostics["limitation"]


@pytest.mark.parametrize("keyword,value", [("max_rejected_fraction", True),
                                           ("min_dual_margin", False),
                                           ("min_dual_margin", "x"),
                                           ("max_rejected_fraction", 1.),
                                           ("min_dual_margin", 0.)])
def test_invalid_scalar_configuration(keyword, value):
    base, pairs, increments, weights, _ = fixture()
    with pytest.raises(InputError):
        reconcile_temporal_cycles(base, pairs, increments, weights, 0, **{keyword: value})


def test_invalid_pairs_complex_weights_and_non_original_reference_rejected():
    base, pairs, increments, weights, _ = fixture()
    with pytest.raises(InputError):
        reconcile_temporal_cycles(base, pairs.astype(float), increments, weights, 0)
    with pytest.raises(InputError):
        reconcile_temporal_cycles(base, pairs, increments, weights.astype(complex), 0)
    duplicate = pairs.copy()
    duplicate[-1] = duplicate[0, ::-1]
    with pytest.raises(InputError):
        reconcile_temporal_cycles(base, duplicate, increments, weights, 0)
    with pytest.raises(InputError):
        reconcile_temporal_cycles(base, pairs, increments, weights, True)
    with pytest.raises(InputError):
        reconcile_temporal_cycles(base + 1e300, pairs, increments, weights, 0)


def test_cancellation_checked_before_and_after_lp(monkeypatch):
    base, pairs, increments, weights, _ = fixture()
    with pytest.raises(ProcessingCancelled):
        reconcile_temporal_cycles(base, pairs, increments, weights, 0, cancel=lambda: True)
    increments[0] += 2 * np.pi
    original = consensus.linprog
    state = {"cancelled": False}

    def cancelling_solver(*args, **kwargs):
        result = original(*args, **kwargs)
        state["cancelled"] = True
        return result

    monkeypatch.setattr(consensus, "linprog", cancelling_solver)
    with pytest.raises(ProcessingCancelled):
        reconcile_temporal_cycles(base, pairs, increments, weights, 0, cancel=lambda: state["cancelled"])


def test_failed_primal_or_dual_solver_never_returns_supported_branches(monkeypatch):
    base, pairs, increments, weights, _ = fixture()
    increments[0] += 2 * np.pi
    original = consensus.linprog
    calls = []

    def failing_solver(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            return original(*args, **kwargs)
        return SimpleNamespace(success=False, status=1, message="time limit", x=None)

    monkeypatch.setattr(consensus, "linprog", failing_solver)
    result = reconcile_temporal_cycles(base, pairs, increments, weights, 0)
    assert_unsupported(result)
    assert result.diagnostics["certificate"]["reason"] == "dual_margin_lp_failed"

    def raising_solver(*args, **kwargs):
        raise RuntimeError("solver unavailable")

    monkeypatch.setattr(consensus, "linprog", raising_solver)
    result = reconcile_temporal_cycles(base, pairs, increments, weights, 0)
    assert_unsupported(result)
    assert result.diagnostics["reason"] == "primal_optimization_failed"


def test_numerical_dual_divergence_cannot_masquerade_as_strict_margin(monkeypatch):
    # A mocked optimizer supplies apparently positive relative margin but a
    # nonstationary dual. The independent numerical certificate rejects it.
    pairs = np.asarray(list(combinations(range(5), 2)), dtype=int)
    incidence, free = consensus._incidence(5, pairs, 0)
    observations = np.zeros(10)
    observations[0] = 1.
    residual = -observations

    def invalid_certificate(*args, **kwargs):
        return SimpleNamespace(success=True, status=0, message="mock", x=np.r_[np.zeros(9), .5])

    monkeypatch.setattr(consensus, "linprog", invalid_certificate)
    certificate = consensus._dual_certificate(incidence, observations, np.zeros(len(free)), residual,
                                               np.ones(10), .02, None)
    assert not certificate["valid"]
    assert certificate["minimum_accepted_edge_absolute_slack"] <= certificate["dual_divergence_l1"]
