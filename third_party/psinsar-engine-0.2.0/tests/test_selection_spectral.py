from dataclasses import replace

import numpy as np

from psinsar.selection import SelectionConfig, select_ps, _crossfit_spectral_estimation
from test_selection import scene


def test_spectral_selection_preserves_nonlinear_motion_and_dem_contrasts():
    _, xy, g, truth, phase, amp = scene(side=7, epochs=32)
    config = SelectionConfig(filter_backend="clap", null_samples=256, max_iterations=3)
    result = select_ps(phase, amp, xy, g, config=config)
    assert len(result.indices) >= .95 * len(xy)
    error = result.dem_error_m[result.indices] - truth[result.indices]
    error -= np.median(error)
    assert np.sqrt(np.mean(error ** 2)) < 2
    assert np.nanmedian(result.coherence) > .99
    assert result.diagnostics["null_background_independent_of_tested_point"] is True
    assert result.diagnostics["spectral_filter"]["height_gauge_alignment"]["resolved"]


def test_held_out_phase_cannot_affect_its_background_through_adaptation():
    rng, xy, g, _, phase, _ = scene(side=5, epochs=24)
    g = np.broadcast_to(g, phase.shape)
    valid = np.isfinite(phase)
    valid[:, 0] = False
    config = SelectionConfig(filter_backend="clap", max_iterations=3, null_samples=128)
    first = _crossfit_spectral_estimation(phase, g, xy, np.full(len(xy), .1), valid, config, 0)
    changed = phase.copy()
    changed[0, 1:] = rng.uniform(-np.pi, np.pi, phase.shape[1] - 1)
    second = _crossfit_spectral_estimation(changed, g, xy, np.full(len(xy), .1), valid, config, 0)
    background_first = np.exp(1j * (phase[0, 1:] - first[3][0, 1:]))
    background_second = np.exp(1j * (changed[0, 1:] - second[3][0, 1:]))
    np.testing.assert_allclose(background_first, background_second, atol=2e-14)


def test_random_phase_null_is_not_optimistically_selected_by_spectral_fit():
    for seed in (10, 20, 30):
        rng, xy, g, _, phase, amp = scene(seed=seed, side=6, epochs=32)
        phase[:, 1:] = rng.uniform(-np.pi, np.pi, phase[:, 1:].shape)
        result = select_ps(phase, amp, xy, g,
                           config=SelectionConfig(filter_backend="clap", max_iterations=2, null_samples=256))
        assert len(result.indices) <= 1


def test_spectral_selection_rejects_incoherent_points_and_missing_support():
    rng, xy, g, _, phase, amp = scene(side=7, epochs=40)
    noise = np.arange(0, len(xy), 4)
    phase[noise, 1:] = rng.uniform(-np.pi, np.pi, phase[noise, 1:].shape)
    phase[1, 3:] = np.nan
    xy[2] = [1500, 1500]
    result = select_ps(phase, amp, xy, g,
                       config=SelectionConfig(filter_backend="clap", max_iterations=3, null_samples=256, spatial_radius_m=600))
    assert not set(result.indices).intersection(noise)
    assert 1 not in result.indices and 2 not in result.indices
    stable = np.setdiff1d(np.arange(len(xy)), np.r_[noise, 1, 2])
    assert len(set(result.indices).intersection(stable)) >= .85 * len(stable)


def test_zero_baseline_allows_phase_selection_without_fabricated_height():
    _, xy, g, _, phase, amp = scene(side=5, epochs=24)
    phase[:] = np.sin(np.arange(24) / 3.)[None]
    phase[:, 0] = 0
    result = select_ps(phase, amp, xy, np.zeros_like(g),
                       config=SelectionConfig(filter_backend="clap", max_iterations=2, null_samples=128))
    assert len(result.indices) == len(xy)
    np.testing.assert_array_equal(result.dem_error_m, 0)
    assert result.diagnostics["dem_identifiable_candidates"] == 0


def test_constrained_dem_boundary_is_not_selected_as_a_confirmed_optimum():
    rng, xy, g, _, phase, amp = scene(side=5, epochs=32)
    phase[:] = np.sin(np.arange(32) / 4.)[None]
    phase[0] += 100 * g
    phase[:, 0] = 0
    result = select_ps(phase, amp, xy, g,
                       config=SelectionConfig(filter_backend="clap", max_iterations=2, null_samples=256))
    assert 0 not in result.indices
    assert result.diagnostics["dem_search_boundary_candidates"] >= 1
    assert result.diagnostics["otherwise_selected_points_rejected_at_dem_boundary"] >= 1
