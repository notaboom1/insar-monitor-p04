from dataclasses import replace

import numpy as np
import pytest

from psinsar.selection import (
    SelectionConfig,
    _analytic_null_bound,
    _fdr_mask,
    _neighbor_matrix,
    amplitude_dispersion,
    estimate_topographic_error,
    select_ps,
)
from psinsar.model import InputError, ProcessingCancelled


def scene(seed=123, side=7, epochs=32):
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[:side, :side]
    xy = np.column_stack((xx.ravel(), yy.ravel())) * 35.0
    n = len(xy)
    g = rng.normal(0, 0.027, epochs)
    g[0] = 0
    height = rng.integers(-15, 16, n).astype(float) * 2
    height -= np.median(height)
    time = np.linspace(0, 5 * np.pi, epochs)
    # Nonlinear common motion with more than one full phase cycle.
    common = 4.5 * np.sin(time) + 0.03 * time ** 2
    common -= common[0]
    phi = common[None, :] + height[:, None] * g + rng.normal(0, 0.035, (n, epochs))
    phi[:, 0] = 0
    amplitude = 100 * (1 + rng.normal(0, 0.035, (n, epochs)))
    return rng, xy, g, height, np.angle(np.exp(1j * phi)), amplitude


def test_wrapped_dem_grid_recovers_height_offset_and_excludes_master():
    rng = np.random.default_rng(2)
    g = rng.uniform(-0.09, 0.09, 50)
    g[0] = 0
    h = np.array([-82., -16., 0., 44., 92.])
    offsets = np.array([0.1, -1.2, 0.5, -0.8, 1.7])
    phase = h[:, None] * g + offsets[:, None] + rng.normal(0, 0.01, (len(h), len(g)))
    phase[:, 0] = 1e30  # Must not contribute to phase coherence or height fit.
    fit = estimate_topographic_error(np.angle(np.exp(1j * phase)), g, min_observations=8)
    np.testing.assert_array_equal(fit.dem_error_m, h)
    assert np.min(fit.coherence) > 0.999
    np.testing.assert_allclose(np.angle(np.exp(1j * (fit.phase_offset_rad - offsets))), 0, atol=0.006)
    np.testing.assert_array_equal(fit.observations, 49)


def test_missing_values_and_zero_baseline_do_not_manufacture_height():
    p = np.full((3, 15), 0.2)
    p[1, 1:8] = np.nan
    p[2, 1:] = np.nan
    g = np.zeros(15)
    fit = estimate_topographic_error(p, g)
    assert fit.dem_error_m[0] == 0
    assert fit.coherence[0] == pytest.approx(1)
    assert not fit.identifiable.any()
    assert np.isnan(fit.dem_error_m[1:]).all()
    assert not fit.at_search_boundary.any()


def test_amplitude_dispersion_population_statistics_and_missing_values():
    a = np.array([[1., 2., 3., 4.], [0., np.nan, 2., 2.], [1., 0., 0., 0.]])
    da = amplitude_dispersion(a)
    assert da[0] == pytest.approx(np.std(a[0]) / np.mean(a[0]))
    assert da[1] == 0
    assert np.isnan(da[2])
    with pytest.raises(ValueError):
        amplitude_dispersion([[-1, 1]])


def test_no_self_in_spatial_filter_even_at_duplicate_coordinate():
    xy = np.array([[0., 0.], [0., 0.], [1., 0.], [2., 0.]])
    matrix = _neighbor_matrix(xy, np.full(4, 0.1), SelectionConfig(neighbors=3))
    np.testing.assert_array_equal(matrix.diagonal(), 0)
    assert matrix[0, 1] > 0


def test_smooth_nonlinear_common_motion_selected_with_relative_dem_recovery():
    _, xy, g, truth, phase, amp = scene()
    cfg = SelectionConfig(null_samples=256, null_profile_limit=8)
    result = select_ps(phase, amp, xy, g, config=cfg)
    assert len(result.indices) >= len(xy) * 0.9
    error = result.dem_error_m[result.indices] - truth[result.indices]
    error -= np.median(error)
    assert np.sqrt(np.mean(error ** 2)) < 3
    assert np.median(result.coherence[result.indices]) > 0.97
    assert result.diagnostics["field_fdr_validated"] is False
    assert result.diagnostics["stamps_numerical_parity"] is False


def test_random_phase_contamination_rejected_without_velocity_selection():
    rng, xy, g, _, phase, amp = scene(side=8, epochs=40)
    random_indices = np.arange(0, len(xy), 3)
    phase[random_indices, 1:] = rng.uniform(-np.pi, np.pi, (len(random_indices), phase.shape[1] - 1))
    cfg = SelectionConfig(null_samples=256, null_profile_limit=8, coherence_min=0.7)
    result = select_ps(phase, amp, xy, g, config=cfg)
    selected = set(result.indices)
    assert len(selected.intersection(random_indices)) <= 1
    stable = np.setdiff1d(np.arange(len(xy)), random_indices)
    assert len(selected.intersection(stable)) >= 0.8 * len(stable)


def test_random_phase_only_scene_does_not_self_select():
    rng, xy, g, _, phase, amp = scene(side=6, epochs=32)
    phase[:, 1:] = rng.uniform(-np.pi, np.pi, phase[:, 1:].shape)
    result = select_ps(phase, amp, xy, g, config=SelectionConfig(null_samples=256, null_profile_limit=8))
    assert len(result.indices) <= 1


def test_precomputed_dispersion_is_deterministic_and_nan_aware():
    _, xy, g, _, phase, amp = scene(side=5)
    phase[0, 1:25] = np.nan
    da = amplitude_dispersion(amp)
    cfg = SelectionConfig(null_samples=128, null_profile_limit=8)
    first = select_ps(phase, None, xy, g, amplitude_dispersion=da, config=cfg)
    second = select_ps(phase, None, xy, g, amplitude_dispersion=da, config=cfg)
    np.testing.assert_array_equal(first.indices, second.indices)
    np.testing.assert_array_equal(first.p_values, second.p_values)
    assert 0 not in first.candidate_indices
    assert np.isnan(first.coherence[0])


def test_isolated_point_and_insufficient_observations_are_not_selected():
    _, xy, g, _, phase, amp = scene(side=4)
    xy[0] = [100000, 100000]
    phase[1, 2:] = np.nan
    result = select_ps(phase, amp, xy, g, config=SelectionConfig(null_samples=128))
    assert 0 not in result.indices
    assert 1 not in result.candidate_indices
    assert result.diagnostics["candidates_without_local_support"] >= 1


def test_grid_memory_guard_and_config_validation():
    with pytest.raises(ValueError, match="max_grid_points"):
        SelectionConfig(dem_grid_step_m=1e-8).validate()
    for kwargs in ({"neighbors": 0}, {"fdr": 1}, {"null_samples": 2}, {"min_observations": True}, {"seed": -1}):
        with pytest.raises(ValueError):
            SelectionConfig(**kwargs).validate()
    for kwargs in ({"amplitude_dispersion_max": True}, {"dem_error_max_m": False},
                   {"coherence_min": True}, {"filter_grid_size_m": "x"},
                   {"fdr": True}, {"fdr_method": {}}, {"filter_backend": []}):
        with pytest.raises(InputError):
            SelectionConfig(**kwargs).validate()


def test_cancel_and_progress_hooks():
    _, xy, g, _, phase, amp = scene(side=3)
    with pytest.raises(ProcessingCancelled, match="processing cancelled"):
        select_ps(phase, amp, xy, g, cancel=lambda: True)
    calls = []
    select_ps(phase, amp, xy, g, config=SelectionConfig(null_samples=128), progress=lambda s, f: calls.append((s, f)))
    assert calls[-1] == ("selection", 1.0)
    assert all(0 <= f <= 1 for _, f in calls)


def test_analytical_bound_is_conservative_against_direct_null():
    rng = np.random.default_rng(102)
    n = 32
    simulated = np.abs(np.exp(1j * rng.uniform(-np.pi, np.pi, (30000, n))).mean(axis=1))
    for gamma in (0.2, 0.3, 0.4, 0.5):
        empirical = np.mean(simulated >= gamma)
        assert empirical <= _analytic_null_bound(gamma, n, 1) + 0.002


def test_fdr_step_up_monotonic_and_spatial_weeding():
    p = np.array([0.001, 0.002, 0.8, 1.0])
    accepted, cutoff = _fdr_mask(p, 0.05, "by")
    np.testing.assert_array_equal(accepted, [True, True, False, False])
    assert cutoff == 0.002
    _, xy, g, _, phase, amp = scene(side=5)
    cfg = SelectionConfig(null_samples=128, min_separation_m=40)
    result = select_ps(phase, amp, xy, g, config=cfg)
    selected_xy = xy[result.indices]
    distances = np.linalg.norm(selected_xy[:, None] - selected_xy[None], axis=-1)
    np.fill_diagonal(distances, np.inf)
    assert np.min(distances) > 40
