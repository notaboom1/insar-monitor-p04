"""Analytic branch-error recovery and persistence, with no parameter loosening."""
import numpy as np
import pytest

from psinsar.model import InputError
from psinsar.network import build_network
from psinsar.temporal_unwrap import (
    MISSING_COMPONENT_REFERENCE, MISSING_OBSERVATION, NO_TEMPORAL_PATH,
    SpaceTimeUnwrapConfig, unwrap_space_time,
)


def wrap(value):
    return np.arctan2(np.sin(value), np.cos(value))


def sparse_alias_case(reference=0, noise=0.0, anisotropic=False):
    yy, xx = np.mgrid[:5, :5]
    xy = np.column_stack([xx.ravel() * 30., yy.ravel() * (10. if anisotropic else 30.)])
    dates = np.arange(31)
    # One abrupt nonlinear change makes exactly three lag-3 links alias on
    # the spatial lattice. Lag-1 and lag-2 links preserve enough redundant
    # information to recover it; no smooth or linear motion prior applies.
    evolution = .8 * dates + 1.2 * (dates >= 15)
    truth = xx.ravel()[:, None] * (evolution - evolution[reference])
    measured = truth + np.random.default_rng(149).normal(0, noise, truth.shape)
    measured[:, reference] = 0
    network = build_network(xy, neighbors=4, max_edge_length_m=43)
    return wrap(measured), measured, xy, network, dates * 12.


@pytest.mark.parametrize("reference", [0, 15])
def test_sparse_temporal_aliases_recover_nonlinear_noisy_truth_with_original_datum(reference):
    phase, measured, _, network, days = sparse_alias_case(reference, noise=.004)
    strict = unwrap_space_time(phase, network, days=days, reference_epoch=reference)
    result = unwrap_space_time(phase, network, days=days, reference_epoch=reference,
        config=SpaceTimeUnwrapConfig(cycle_policy="l1_consensus"))
    expected = measured - measured[0]
    np.testing.assert_allclose(result.phase_rad, expected, atol=5e-13)
    np.testing.assert_allclose(wrap(result.phase_rad - phase + phase[0]), 0, atol=5e-13)
    np.testing.assert_allclose(result.phase_rad[:, reference], 0, atol=0)
    support = result.support
    attempted = support["temporal_consensus_attempted"]
    assert attempted.sum() == 20
    assert np.isnan(strict.phase_rad[attempted][:, np.arange(len(days)) != reference]).all()
    assert result.diagnostics["temporal_cycle_conflict_points"] == strict.diagnostics["temporal_cycle_conflict_points"] == 20
    np.testing.assert_equal(support["temporal_cycle_residual_rms_rad"], strict.support["temporal_cycle_residual_rms_rad"])
    assert result.diagnostics["temporal_consensus_repaired_points"] == 20
    assert result.diagnostics["temporal_consensus_unrepaired_points"] == 0
    assert result.diagnostics["quality_status"] == "REVIEW_REQUIRED"
    assert result.diagnostics["integer_cycle_uniqueness_certified"] is False
    assert np.all(support["temporal_consensus_certificate_valid"][attempted] == 1)
    assert np.all(support["temporal_consensus_solver_status"][attempted] == 0)
    assert np.all(support["temporal_consensus_dual_margin"][attempted] >= .02)
    assert np.all(support["temporal_consensus_strict_gap_bound"][attempted] > 1e-10)
    assert np.all(support["temporal_consensus_minimum_absolute_slack"][attempted]
                  > support["temporal_consensus_divergence_l1"][attempted]
                  + support["temporal_consensus_divergence_roundoff_bound"][attempted] + 1e-10)
    pairs = support["temporal_link_pairs"]
    aliased_links = (pairs[:, 1] - pairs[:, 0] == 3) & (pairs[:, 0] < 15) & (pairs[:, 1] >= 15)
    assert aliased_links.sum() == 3
    np.testing.assert_array_equal(support["temporal_consensus_rejected_link_mask"][attempted],
        np.broadcast_to(aliased_links.astype(np.int8), (20, len(pairs))))
    assert np.all(support["temporal_consensus_rejected_link_count"][attempted] == 3)
    assert np.all(support["temporal_consensus_inconsistent_link_count"][attempted] == 3)
    assert np.all(support["temporal_consensus_certificate_valid"][~attempted] == -1)
    assert np.all(support["temporal_consensus_rejected_link_mask"][~attempted] == -1)
    assert np.isnan(support["temporal_consensus_dual_margin"][~attempted]).all()
    assert len(result.diagnostics["temporal_consensus_reports"]) == 3
    assert all("reference_component_vertices" not in item for item in result.diagnostics["temporal_consensus_reports"])


def test_consensus_keeps_missing_anchor_dates_and_unconnected_intervals_unresolved():
    phase, measured, _, network, days = sparse_alias_case()
    phase[0, 20] = np.nan  # This component has no spatial datum on this date.
    phase[6, 11] = np.nan
    days[25:] += 120      # No link is allowed across this acquisition break.
    result = unwrap_space_time(phase, network, days=days,
        config=SpaceTimeUnwrapConfig(cycle_policy="l1_consensus"))
    assert result.diagnostics["temporal_consensus_repaired_points"] > 0
    assert np.isnan(result.phase_rad[:, 20]).all()
    assert np.isnan(result.phase_rad[6, 11])
    assert np.isnan(result.phase_rad[:, 25:]).all()
    supported = np.isfinite(result.phase_rad)
    np.testing.assert_allclose(result.phase_rad[supported], (measured - measured[0])[supported], atol=2e-13)
    assert np.all(result.support["unresolved_reason"][1:, 20] == MISSING_COMPONENT_REFERENCE)
    assert result.support["unresolved_reason"][6, 11] == MISSING_OBSERVATION
    # A recovered component still retains the ordinary unsupported gap code.
    assert np.all(result.support["unresolved_reason"][:, 25:] == NO_TEMPORAL_PATH)
    assert result.diagnostics["quality_status"] == "REVIEW_REQUIRED"
    assert all(p[1] < 25 or p[0] >= 25 for p in result.support["temporal_link_pairs"])


def test_default_consensus_gates_refuse_widespread_temporal_aliases():
    yy, xx = np.mgrid[:5, :6]
    xy = np.column_stack([xx.ravel(), yy.ravel()]) * 30.
    network = build_network(xy, neighbors=4, max_edge_length_m=43)
    # Every two-date increment aliases. This violates the sparse branch-error
    # premise and cannot be rescued by silently weakening the configured gate.
    truth = xx.ravel()[:, None] * (2 * np.arange(8))[None, :]
    strict = unwrap_space_time(wrap(truth), network, days=np.arange(8) * 12.)
    result = unwrap_space_time(wrap(truth), network, days=np.arange(8) * 12.,
        config=SpaceTimeUnwrapConfig(cycle_policy="l1_consensus"))
    attempted = result.support["temporal_consensus_attempted"]
    assert attempted.any()
    np.testing.assert_equal(result.phase_rad, strict.phase_rad)
    assert np.isnan(result.phase_rad[attempted, 1:]).all()
    assert np.all(result.support["temporal_consensus_certificate_valid"][attempted] == 0)
    assert result.diagnostics["temporal_consensus_repaired_points"] == 0
    assert result.diagnostics["temporal_consensus_reason_counts"]["excessive_inconsistent_constraints"] == int(attempted.sum())


@pytest.mark.parametrize("kwargs", [
    {"cycle_policy": "accept_any"}, {"cycle_policy": True},
    {"max_rejected_link_fraction": 1}, {"max_rejected_link_fraction": -.1},
    {"max_rejected_link_fraction": np.nan}, {"max_rejected_link_fraction": True},
    {"min_consensus_dual_margin": 0}, {"min_consensus_dual_margin": 1.1},
])
def test_consensus_configuration_has_explicit_validated_limits(kwargs):
    with pytest.raises(InputError):
        SpaceTimeUnwrapConfig(**kwargs).validate()


def test_pipeline_checkpoint_and_hdf5_preserve_attempted_consensus_evidence(tmp_path, monkeypatch):
    from psinsar.io import read_result
    from psinsar.model import ProcessingCancelled, Stack
    from psinsar.pipeline import PipelineConfig, run
    from psinsar.selection import SelectionConfig
    import psinsar.pipeline as pipeline

    monkeypatch.setattr(pipeline, "_engine_digest", lambda: "c" * 64)
    phase, measured, xy, _, days = sparse_alias_case(anisotropic=True)
    dates = np.datetime64("2024-01-01") + days.astype(int) * np.timedelta64(1, "D")
    g = .07 * np.sin(np.arange(len(days)) * 1.73)
    stack = Stack(phase, xy, dates, g, .056, 0, "secondary_minus_reference",
                  amplitude=np.ones_like(phase), point_ids=np.arange(len(xy)) + 1000)
    # Same-motion vertical neighbours select this analytic stack without a
    # DEM bias. Horizontal graph links then exercise actual spatial aliases.
    config = PipelineConfig(unwrap_backend="space_time", reference_point_id=1000,
        space_time=SpaceTimeUnwrapConfig(cycle_policy="l1_consensus"),
        network_neighbors=4, max_edge_length_m=43,
        selection=SelectionConfig(null_samples=256, fdr=.1, dem_error_max_m=20,
            dem_grid_step_m=1, neighbors=8, spatial_radius_m=25, spatial_sigma_m=15))
    baseline = run(stack, config)
    assert baseline.arrays["temporal_consensus_attempted"].sum() == 20
    np.testing.assert_allclose(baseline.arrays["unwrapped_phase_rad"], measured, atol=2e-13)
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
    keys = [key for key in baseline.arrays if key.startswith("temporal_consensus_")]
    assert len(keys) >= 15
    for key in keys + ["temporal_cycle_residual_rms_rad", "temporal_link_pairs", "unresolved_reason"]:
        np.testing.assert_equal(resumed.arrays[key], baseline.arrays[key])
        np.testing.assert_equal(disk.arrays[key], baseline.arrays[key])
    assert disk.arrays["temporal_consensus_rejected_link_mask"].shape == (25, 87)
    assert len(disk.arrays["dates"]) == 31  # K is not a date dimension.
