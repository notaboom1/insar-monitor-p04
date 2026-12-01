"""Estimator support, robust covariance consistency and optional APS gaps."""
import numpy as np

from psinsar.estimation import EstimationConfig, _robust_lstsq, estimate_aps, estimate_timeseries


def test_irls_returns_exactly_the_model_described_by_final_weights():
    x = np.linspace(-2, 3, 31)
    design = np.column_stack([np.ones(len(x)), x])
    values = 4 + 1.7 * x + .03 * np.sin(np.arange(len(x)))
    values[[3, 17, 26]] += [10, -20, 15]
    for iterations in (1, 2, 5):
        coef, covariance, residual, weights = _robust_lstsq(design, values, iterations, 1.345)
        expected = np.linalg.lstsq(design * np.sqrt(weights)[:, None], values * np.sqrt(weights), rcond=None)[0]
        np.testing.assert_allclose(coef, expected, atol=1e-12)
        np.testing.assert_allclose(residual, values - design @ expected, atol=1e-12)
        dof = max(1, (weights > .1).sum() - design.shape[1])
        expected_covariance = np.linalg.pinv(design.T @ (weights[:, None] * design)) * np.sum(weights * residual**2) / dof
        np.testing.assert_allclose(covariance, expected_covariance, atol=1e-12)


def test_robust_outlier_support_excludes_master_and_missing_observations():
    t = np.linspace(0, 2, 40)
    phase = (2 + t)[None, :]
    phase[0, [6, 15]] += [20, -30]
    phase[0, 8] = np.nan
    phase[0, 0] = 0
    result = estimate_timeseries(phase, t, np.zeros(40), .056,
                                config=EstimationConfig(estimate_dem=False))
    weights = result.support["fit_weights"][0]
    assert np.isnan(weights[[0, 8]]).all()
    assert np.all(weights[[6, 15]] < .1)
    assert result.support["fit_outlier_fraction"][0] > 0
    assert result.support["fit_effective_observations"][0] < 38


def test_aps_does_not_create_supported_zero_from_temporally_isolated_data():
    xy = np.array([[0., 0.], [100., 0.], [0., 100.], [100., 100.]])
    phase = np.full((4, 10), np.nan)
    phase[:, 0] = 0
    phase[:, 4] = [0, 1, 2, 3]
    aps, support, diagnostic = estimate_aps(phase, xy, np.arange(10)*12., np.zeros(4, int), {0: 0}, return_support=True)
    assert np.isnan(aps[:, 4]).all()
    assert not support["aps_supported"].any()
    assert diagnostic["unsupported_observations"] == 4


def test_aps_does_not_spread_across_unbounded_spatial_distance():
    xy = np.array([[0., 0.], [100000., 0.], [0., 100000.], [100000., 100000.]])
    phase = np.arange(4)[:, None] * np.sin(np.arange(12))[None, :]
    aps, support, _ = estimate_aps(phase, xy, np.arange(12)*12., np.zeros(4, int), {0: 0}, return_support=True)
    assert not support["aps_supported"].any()
    assert np.isnan(aps[:, 1:]).all()
    np.testing.assert_array_equal(aps[:, 0], 0)


def test_aps_needs_supported_reference_before_claiming_relative_correction():
    xy = np.array([[100000., 0.], [0., 0.], [100., 0.], [0., 100.], [100., 100.]])
    phase = np.arange(5)[:, None] * np.sin(np.arange(12))[None, :]
    aps, support, _ = estimate_aps(phase, xy, np.arange(12)*12., np.zeros(5, int), {0: 0}, return_support=True)
    assert not support["aps_supported"].any()
    assert np.isnan(aps[:, 1:]).all()
