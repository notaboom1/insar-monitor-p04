"""Known-truth and failure-support checks for the time-increment graph."""
import numpy as np
import pytest

from psinsar.network import UnwrapConfig, build_network, unwrap_phase
from psinsar.temporal_unwrap import (
    MISSING_COMPONENT_REFERENCE, MISSING_OBSERVATION, NO_SPATIAL_SUPPORT,
    NO_TEMPORAL_PATH, TEMPORAL_CYCLE_CONFLICT, SpaceTimeUnwrapConfig,
    _bridge_mask, unwrap_space_time,
)


def wrap(value):
    return np.arctan2(np.sin(value), np.cos(value))


def nonlinear_case(size=7, epochs=61, reference_epoch=0):
    yy, xx = np.mgrid[:size, :size]
    xy = np.column_stack([xx.ravel(), yy.ravel()]) * 30.
    time = np.linspace(0, 1, epochs)
    # At late epochs a single x-neighbour difference exceeds pi. Nonlinear
    # temporal sampling nevertheless resolves the change of that gradient.
    shape = xx.ravel() + .18 * yy.ravel()
    evolution = 3.6 * np.sin(np.pi * time) + 4 * time
    truth = shape[:, None] * evolution
    truth -= truth[:, [reference_epoch]]
    phase = wrap(truth)
    network = build_network(xy, neighbors=4, max_edge_length_m=43)
    return phase, truth, network, np.arange(epochs) * 12.


def test_temporal_assistance_recovers_large_spatial_gradient_and_nonlinear_motion():
    phase, truth, network, days = nonlinear_case()
    assert np.max(np.abs(np.diff(truth, axis=1))) < np.pi
    spatial_difference = truth[network.edges[:, 1]] - truth[network.edges[:, 0]]
    assert np.max(np.abs(spatial_difference)) > np.pi
    result = unwrap_space_time(phase, network, days=days)
    np.testing.assert_allclose(result.phase_rad, truth - truth[0], atol=1e-9)
    assert result.diagnostics["quality_status"] == "INTERNAL_CONSISTENCY_ONLY"
    assert result.diagnostics["temporal_cycle_conflict_points"] == 0
    assert np.min(result.support["temporal_support_count"]) >= 2
    # The original spatial backend is retained but cannot determine these
    # large spatial integer branches from individual dates alone.
    spatial = unwrap_phase(phase, network)
    assert np.max(np.abs(spatial.phase_rad - truth)) > 2 * np.pi - 1e-8


def test_middle_reference_epoch_integrates_in_both_temporal_directions():
    phase, truth, network, days = nonlinear_case(reference_epoch=25)
    result = unwrap_space_time(phase, network, days=days, reference_epoch=25, reference_point=10)
    np.testing.assert_allclose(result.phase_rad, truth - truth[10], atol=1e-9)
    np.testing.assert_allclose(result.phase_rad[:, 25], 0)
    assert np.isfinite(result.phase_rad[:, :25]).all()


def test_irregular_dates_keep_resolvable_redundant_paths():
    phase, truth, network, _ = nonlinear_case(epochs=41, reference_epoch=18)
    intervals = np.full(40, 12.)
    intervals[[5, 10, 19, 27, 34]] = 24
    intervals[[14, 30]] = 36
    days = np.r_[0, np.cumsum(intervals)]
    result = unwrap_space_time(phase, network, days=days, reference_epoch=18)
    np.testing.assert_allclose(result.phase_rad, truth, atol=1e-9)
    assert np.min(result.support["temporal_support_count"]) >= 2


def test_single_allowed_link_across_gap_is_not_mistaken_for_redundancy():
    phase, truth, network, days = nonlinear_case(epochs=31)
    # The crossing interval is exactly the configured 48 days, but every
    # alternative crossing path would need a >48-day link. It is a bridge.
    days[15:] += 36
    result = unwrap_space_time(phase, network, days=days)
    np.testing.assert_allclose(result.phase_rad[:, :15], truth[:, :15], atol=1e-9)
    assert np.isnan(result.phase_rad[:, 15:]).all()
    assert result.diagnostics["quality_status"] == "REVIEW_REQUIRED"


def test_noisy_measurements_are_preserved_without_linear_smoothing():
    phase, truth, network, days = nonlinear_case()
    noise = np.random.default_rng(8).normal(0, .025, truth.shape)
    noise[:, 0] = 0
    measured = truth + noise
    result = unwrap_space_time(wrap(measured), network, days=days)
    np.testing.assert_allclose(result.phase_rad, measured - measured[0], atol=1e-9)
    assert np.max(np.abs(result.phase_rad - (truth - truth[0]))) > .05
    np.testing.assert_allclose(wrap(result.phase_rad - phase + phase[0]), wrap(noise - noise[0]), atol=1e-9)


def test_isolated_missing_dates_can_be_bridged_without_interpolation():
    phase, truth, network, days = nonlinear_case()
    phase[17, 22] = np.nan
    phase[33, 37] = np.nan
    result = unwrap_space_time(phase, network, days=days)
    finite = np.isfinite(phase)
    np.testing.assert_allclose(result.phase_rad[finite], truth[finite], atol=1e-9)
    assert np.isnan(result.phase_rad[17, 22]) and np.isnan(result.phase_rad[33, 37])
    assert result.support["unresolved_reason"][17, 22] == MISSING_OBSERVATION
    assert np.isfinite(result.phase_rad[17, 23:]).all()


def test_long_global_gap_does_not_receive_an_invented_datum():
    phase, truth, network, days = nonlinear_case(epochs=31)
    days[15:] += 100
    result = unwrap_space_time(phase, network, days=days)
    np.testing.assert_allclose(result.phase_rad[:, :15], truth[:, :15], atol=1e-9)
    assert np.isnan(result.phase_rad[:, 15:]).all()
    assert np.all(result.support["unresolved_reason"][:, 15:] == NO_TEMPORAL_PATH)
    assert result.diagnostics["quality_status"] == "REVIEW_REQUIRED"
    assert result.diagnostics["failed_epochs"] == list(range(15, 31))


def test_point_with_long_observation_break_remains_unresolved_after_break():
    phase, truth, network, days = nonlinear_case()
    phase[17, 20:25] = np.nan
    result = unwrap_space_time(phase, network, days=days)
    np.testing.assert_allclose(result.phase_rad[17, :20], truth[17, :20], atol=1e-9)
    assert np.isnan(result.phase_rad[17, 20:]).all()
    assert np.all(result.support["unresolved_reason"][17, 25:] == NO_TEMPORAL_PATH)
    assert np.isfinite(result.phase_rad[18]).all()


def test_missing_component_anchor_invalidates_only_that_epoch_when_skip_supported():
    phase, truth, network, days = nonlinear_case()
    phase[0, 30] = np.nan
    result = unwrap_space_time(phase, network, days=days)
    assert np.isnan(result.phase_rad[:, 30]).all()
    assert np.all(result.support["unresolved_reason"][1:, 30] == MISSING_COMPONENT_REFERENCE)
    keep = np.arange(len(days)) != 30
    np.testing.assert_allclose(result.phase_rad[:, keep], truth[:, keep], atol=1e-9)
    assert result.diagnostics["quality_status"] == "REVIEW_REQUIRED"


def test_temporal_cycle_disagreement_is_not_hidden_by_fitting_a_trend():
    yy, xx = np.mgrid[:5, :6]
    xy = np.column_stack([xx.ravel(), yy.ravel()]) * 30.
    network = build_network(xy, neighbors=4, max_edge_length_m=43)
    # Nearest-date increment gradients are 2 rad, but a two-date increment is
    # 4 rad and aliases on the spatial lattice. Redundant temporal paths expose
    # the disagreement, so those point histories must not be published.
    truth = xx.ravel()[:, None] * (2 * np.arange(8))[None, :]
    result = unwrap_space_time(wrap(truth), network, days=np.arange(8) * 12.)
    assert result.diagnostics["temporal_cycle_conflict_points"] > 0
    conflict = np.any(result.support["unresolved_reason"] == TEMPORAL_CYCLE_CONFLICT, axis=1)
    assert np.isnan(result.phase_rad[conflict, 1:]).all()
    assert result.diagnostics["quality_status"] == "REVIEW_REQUIRED"


def test_spatial_bridge_is_insufficient_for_default_redundant_support():
    xy = np.column_stack([np.arange(6) * 30., np.zeros(6)])
    network = build_network(xy, neighbors=1, max_edge_length_m=31)
    truth = np.outer(np.arange(6), np.linspace(0, 2, 15))
    result = unwrap_space_time(wrap(truth), network, days=np.arange(15) * 12.)
    assert np.isnan(result.phase_rad[:, 1:]).all()
    assert np.all(result.support["unresolved_reason"][:, 1:] == NO_SPATIAL_SUPPORT)
    permissive = unwrap_space_time(
        wrap(truth), network, days=np.arange(15) * 12.,
        config=SpaceTimeUnwrapConfig(require_spatial_redundancy=False),
    )
    np.testing.assert_allclose(permissive.phase_rad, truth, atol=1e-9)
    assert permissive.diagnostics["quality_status"] == "REVIEW_REQUIRED"


def test_independent_islands_do_not_share_absolute_offsets():
    yy, xx = np.mgrid[:4, :4]
    xy = np.column_stack([xx.ravel(), yy.ravel()]) * 30.
    xy = np.concatenate([xy, xy + [20000, 0]])
    network = build_network(xy, neighbors=4, max_edge_length_m=43)
    time = np.linspace(0, 1, 30)
    shape = np.r_[xx.ravel(), xx.ravel() + 100.]
    truth = shape[:, None] * (4.1 * time + np.sin(np.pi * time))
    result = unwrap_space_time(wrap(truth), network, days=np.arange(30) * 12.)
    for component, reference in result.reference_points.items():
        keep = result.component_labels == component
        np.testing.assert_allclose(result.phase_rad[keep], truth[keep] - truth[reference], atol=1e-9)
    assert result.diagnostics["independent_component_datums"]


def test_perfect_integer_alias_is_never_labelled_physical_validation():
    phase, truth, network, days = nonlinear_case()
    phase[:] = 0
    result = unwrap_space_time(phase, network, days=days)
    np.testing.assert_allclose(result.phase_rad, 0)
    assert result.diagnostics["quality_status"] == "INTERNAL_CONSISTENCY_ONLY"
    assert result.diagnostics["stamps_unwrapping_equivalent"] is False
    assert any("integer alias" in text for text in result.diagnostics["limitations"])
    assert "do not prove" in result.diagnostics["assumption"]


def test_bridge_detection_handles_loops_joined_by_one_bridge_and_long_chains():
    edges = np.array([[0, 1], [1, 2], [0, 2], [2, 3], [3, 4], [4, 5], [3, 5]])
    np.testing.assert_array_equal(_bridge_mask(6, edges), [False, False, False, True, False, False, False])
    edges = np.column_stack([np.arange(2999), np.arange(1, 3000)])
    assert _bridge_mask(3000, edges).all()


@pytest.mark.parametrize("kwargs", [
    {"max_gap_days": 0}, {"max_gap_days": np.nan}, {"temporal_neighbors": 1},
    {"temporal_neighbors": 2.5}, {"require_spatial_redundancy": 1},
    {"temporal_cycle_tolerance_rad": np.pi}, {"max_temporal_links": True},
])
def test_invalid_configuration_is_rejected(kwargs):
    with pytest.raises(ValueError):
        SpaceTimeUnwrapConfig(**kwargs).validate()


def test_bad_dates_and_cancel_are_rejected_and_progress_completes():
    phase, _, network, days = nonlinear_case(size=4, epochs=10)
    with pytest.raises(ValueError, match="strictly increasing"):
        unwrap_space_time(phase, network, days=-days)
    with pytest.raises(RuntimeError, match="cancelled"):
        unwrap_space_time(phase, network, days=days, cancel=lambda: True)
    with pytest.raises(ValueError, match="max_temporal_links"):
        unwrap_space_time(phase, network, days=days, config=SpaceTimeUnwrapConfig(max_temporal_links=2))
    with pytest.raises(ValueError, match="working set"):
        unwrap_space_time(phase, network, days=days, config=SpaceTimeUnwrapConfig(max_working_memory_mb=.0001))
    with pytest.raises(ValueError, match="smaller than pi"):
        unwrap_space_time(phase, network, days=days, spatial_config=UnwrapConfig(closure_tolerance_rad=7))
    events = []
    unwrap_space_time(phase, network, days=days, progress=lambda stage, f: events.append((stage, f)))
    assert events[-1] == ("unwrap_spacetime_integrate", 1)


def test_pipeline_checkpoints_and_results_preserve_space_time_support(tmp_path, monkeypatch):
    from psinsar.model import Stack, ProcessingCancelled
    from psinsar.pipeline import PipelineConfig, run
    from psinsar.selection import SelectionConfig
    from psinsar.io import read_result
    import psinsar.pipeline as pipeline
    monkeypatch.setattr(pipeline, "_engine_digest", lambda: "9" * 64)
    yy, xx = np.mgrid[:5, :5]
    xy = np.column_stack([xx.ravel(), yy.ravel()]) * 30.
    dates = np.datetime64("2024-01-01") + np.arange(25) * np.timedelta64(12, "D")
    years = (dates - dates[0]).astype(float) / 365.25
    g = .07 * np.sin(np.arange(25) * 1.73)
    velocity = xx.ravel() * 5 + yy.ravel() * 4
    phase = velocity[:, None] * years / (.056 * 1000 / (4 * np.pi))
    stack = Stack(wrap(phase), xy, dates, g, .056, 0, "secondary_minus_reference",
                  amplitude=np.ones_like(phase), point_ids=np.arange(len(xy)) + 1000)
    config = PipelineConfig(
        unwrap_backend="space_time", reference_point_id=1000,
        network_neighbors=4, max_edge_length_m=43,
        selection=SelectionConfig(null_samples=256, fdr=.1, dem_error_max_m=20,
            dem_grid_step_m=1, neighbors=8, spatial_radius_m=90, spatial_sigma_m=60),
    )
    baseline = run(stack, config)
    cancelled = False
    def progress(stage, fraction):
        nonlocal cancelled
        if stage == "unwrap_spacetime_integrate" and fraction == 1:
            cancelled = True
    with pytest.raises(ProcessingCancelled):
        run(stack, config, output_dir=tmp_path, progress=progress, cancel=lambda: cancelled)
    events = []
    resumed = run(stack, config, output_dir=tmp_path, resume=True,
                  progress=lambda stage, fraction: events.append(stage))
    assert "unwrap_resumed" in events
    disk = read_result(tmp_path / "result.h5")
    for key in ("temporal_support_count", "spatial_support_count", "temporal_cycle_residual_rms_rad",
                "temporal_link_pairs", "unresolved_reason", "component_labels"):
        np.testing.assert_equal(resumed.arrays[key], baseline.arrays[key])
        np.testing.assert_equal(disk.arrays[key], baseline.arrays[key])
    np.testing.assert_allclose(resumed.velocity_mm_year, velocity[resumed.arrays["input_indices"]], atol=1e-9)
