import numpy as np
import pytest

from psinsar.network import Network, UnwrapConfig, build_network, unwrap_phase


def wrap(x):
    return (x + np.pi) % (2 * np.pi) - np.pi


def test_spatial_network_recovers_many_cycles_without_temporal_motion_model():
    yy, xx = np.mgrid[:8, :10]
    xy = np.column_stack([xx.ravel(), yy.ravel()]) * 20.0
    spatial = xx.ravel() * 0.9 + yy.ravel() * 0.6
    # Different temporal signs and nonlinear amplitudes. The largest total
    # span is several cycles, but every local spatial increment stays < pi.
    truth = spatial[:, None] * np.array([0.0, 0.4, 1.0, -1.0, 0.7])[None, :]
    net = build_network(xy, neighbors=4, max_edge_length_m=29)
    result = unwrap_phase(wrap(truth), net, reference_point=7)
    expected = truth - truth[7]
    np.testing.assert_allclose(result.phase_rad, expected, atol=1e-9)
    assert result.diagnostics["quality_status"] == "INTERNAL_CONSISTENCY_ONLY"
    assert result.diagnostics["inconsistent_edge_fraction"] == 0
    assert result.diagnostics["stamps_unwrapping_equivalent"] is False
    np.testing.assert_allclose(result.edge_residual_rms_rad, 0, atol=1e-9)


def test_components_have_explicit_independent_datums_and_no_long_bridge():
    xy = np.array([[0, 0], [10, 0], [0, 10], [10000, 0], [10010, 0], [10000, 10]])
    net = build_network(xy, neighbors=3, max_edge_length_m=20)
    assert len(np.unique(net.component_labels)) == 2
    assert np.all(net.distances_m <= 20)
    phase = np.column_stack([np.zeros(6), np.array([1.1, 1.4, 1.6, 2.1, 2.5, 2.7])])
    result = unwrap_phase(phase, net, reference_point=1, point_quality=np.array([.9, .8, .7, .1, .9, .8]))
    assert result.reference_points == {0: 1, 1: 4}
    np.testing.assert_allclose(result.phase_rad[:3], phase[:3] - phase[1])
    np.testing.assert_allclose(result.phase_rad[3:], phase[3:] - phase[4])
    assert result.diagnostics["independent_component_datums"] is True


def test_missing_bridge_points_do_not_get_new_arbitrary_reference():
    xy = np.column_stack([np.arange(8) * 10.0, np.zeros(8)])
    net = build_network(xy, neighbors=1, max_edge_length_m=10.1)
    phase = np.outer(np.arange(8) * 0.4, [0.0, 1.0, 1.5])
    phase[3, 1] = np.nan
    result = unwrap_phase(phase, net)
    np.testing.assert_allclose(result.phase_rad[:3, 1], [0, .4, .8])
    assert np.isnan(result.phase_rad[3:, 1]).all()
    assert result.diagnostics["quality_status"] == "REVIEW_REQUIRED"
    assert result.diagnostics["per_epoch"][1]["unresolved_observed_points"] == 4
    assert np.isfinite(result.phase_rad[:, 2]).all()


def test_missing_anchor_invalidates_component_for_that_epoch():
    xy = np.column_stack([np.arange(5) * 10.0, np.zeros(5)])
    net = build_network(xy, neighbors=2)
    phase = np.zeros((5, 3))
    phase[0, 1] = np.nan
    result = unwrap_phase(phase, net)
    assert np.isnan(result.phase_rad[:, 1]).all()
    assert result.diagnostics["per_epoch"][1]["missing_anchor_components"] == [0]


def test_triangle_residue_is_reported_and_observations_are_not_smoothed():
    xy = np.array([[0, 0], [10, 0], [5, 8]])
    net = build_network(xy, neighbors=2)
    phase = np.column_stack([np.zeros(3), [0.0, 2.1, -2.1]])
    result = unwrap_phase(phase, net, config=UnwrapConfig(max_ambiguous_fraction=0))
    assert result.diagnostics["inconsistent_edge_fraction"] > 0
    assert result.diagnostics["quality_status"] == "REVIEW_REQUIRED"
    np.testing.assert_allclose(wrap(result.phase_rad - phase), 0, atol=1e-10)
    assert np.max(result.edge_residual_rms_rad) > 4


def test_near_pi_edges_trigger_review_but_do_not_assert_correct_cycles():
    xy = np.column_stack([np.arange(4) * 10.0, np.zeros(4)])
    net = build_network(xy, neighbors=1, max_edge_length_m=10.1)
    truth = np.outer(np.arange(4) * (np.pi - .05), [0.0, 1.0])
    result = unwrap_phase(wrap(truth), net)
    assert result.diagnostics["near_pi_fraction"] == 1
    assert result.diagnostics["quality_status"] == "REVIEW_REQUIRED"
    assert "cannot be certified" in result.diagnostics["assumption"]


def test_temporal_alias_cannot_be_inferred_from_wrapped_phase():
    # A whole extra cycle in a spatial region is literally unobservable here.
    # This test ensures the output stays explicitly internally validated only.
    xy = np.column_stack([np.arange(4) * 10.0, np.zeros(4)])
    net = build_network(xy, neighbors=1, max_edge_length_m=10.1)
    phase = np.outer(np.arange(4) * .1, [0., 1.])
    a = unwrap_phase(phase, net)
    b = unwrap_phase(phase + np.array([[0, 0], [0, 0], [0, 2 * np.pi], [0, 2 * np.pi]]), net)
    np.testing.assert_allclose(a.phase_rad, b.phase_rad, atol=1e-12)
    assert a.diagnostics["quality_status"] == "INTERNAL_CONSISTENCY_ONLY"


def test_bad_epoch_is_not_hidden_by_many_good_dates():
    xy = np.column_stack([np.arange(4) * 10.0, np.zeros(4)])
    net = build_network(xy, neighbors=1, max_edge_length_m=10.1)
    phase = np.zeros((4, 20))
    phase[:, 7] = wrap(np.arange(4) * (np.pi - .05))
    result = unwrap_phase(phase, net)
    assert result.diagnostics["near_pi_fraction"] < .2
    assert result.diagnostics["quality_status"] == "REVIEW_REQUIRED"


def test_small_islands_are_explicitly_excluded():
    net = build_network(np.array([[0, 0], [10, 0], [1000, 1000]]), max_edge_length_m=20)
    result = unwrap_phase(np.zeros((3, 2)), net)
    assert np.isnan(result.phase_rad).all()
    assert result.diagnostics["excluded_small_components"] == [0, 1]
    assert result.diagnostics["quality_status"] == "REVIEW_REQUIRED"


def test_master_may_be_middle_epoch_and_stays_zero():
    xy = np.column_stack([np.arange(6) * 10.0, np.zeros(6)])
    net = build_network(xy, neighbors=1)
    phase = wrap(np.outer(np.arange(6) * .7, [-1., 0., 2.]))
    result = unwrap_phase(phase, net, reference_epoch=1)
    np.testing.assert_allclose(result.phase_rad[:, 1], 0)


def test_deterministic_progress_and_cancellation():
    xy = np.column_stack([np.arange(4), np.zeros(4)])
    net = build_network(xy)
    events = []
    result = unwrap_phase(np.zeros((4, 3)), net, progress=lambda stage, fraction: events.append((stage, fraction)))
    assert events[-1] == ("unwrap", 1)
    np.testing.assert_allclose(result.phase_rad, 0)
    with pytest.raises(RuntimeError, match="cancelled"):
        unwrap_phase(np.zeros((4, 3)), net, cancel=lambda: True)


@pytest.mark.parametrize("xy", [np.array([[0, 0], [0, 0]]), np.array([[np.nan, 0]]), np.ones((3, 3)), np.empty((0, 2))])
def test_invalid_coordinates_rejected(xy):
    with pytest.raises(ValueError):
        build_network(xy)


def test_inconsistent_network_rejected():
    net = Network(np.array([[0, 1], [1, 2]]), np.ones(2), np.array([0, 0, 1]))
    with pytest.raises(ValueError, match="connectivity"):
        unwrap_phase(np.zeros((3, 2)), net)


@pytest.mark.parametrize("kwargs", [{"reference_epoch": 3}, {"reference_point": -1}, {"point_quality": np.array([1., np.nan, 1.])}, {"config": UnwrapConfig(min_component_size=0)}])
def test_invalid_unwrap_parameters_rejected(kwargs):
    net = build_network(np.array([[0, 0], [1, 0], [0, 1]]))
    with pytest.raises(ValueError):
        unwrap_phase(np.zeros((3, 2)), net, **kwargs)


def test_nonzero_reference_epoch_rejected():
    net = build_network(np.array([[0, 0], [1, 0], [0, 1]]))
    phase = np.zeros((3, 2))
    phase[1, 0] = .01
    with pytest.raises(ValueError, match="reference epoch"):
        unwrap_phase(phase, net)
