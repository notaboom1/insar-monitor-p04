"""Analytic recovery checks for the independent geodetic estimation stage."""
import numpy as np
import pytest

from psinsar.estimation import (
    EstimationConfig,
    estimate_aps,
    estimate_orbital_ramp,
    estimate_timeseries,
)
from psinsar.model import InputError


WAVELENGTH = 0.056
MM_PER_RAD = WAVELENGTH * 1000 / (4 * np.pi)


def geometry(count=49, reference_epoch=0):
    # Irregular baseline sampling is intentionally independent of elapsed
    # time so residual height and a deformation trend are identifiable.
    years = np.linspace(0, 3, count)
    years -= years[reference_epoch]
    g = .11 * np.sin(np.arange(count) * 2.39) + .08 * np.cos(np.arange(count) * .91)
    g -= g[reference_epoch]
    return years, g


def test_analytic_linear_velocity_and_residual_height_recovery():
    years, g = geometry()
    velocity = np.array([-12.0, 0.0, 8.5, 27.0])
    height = np.array([0.0, -23.0, 41.0, 6.0])
    phase = velocity[:, None] / MM_PER_RAD * years + height[:, None] * g
    result = estimate_timeseries(phase, years, g, WAVELENGTH)
    assert result.fit_ok.all()
    np.testing.assert_allclose(result.velocity_mm_year, velocity, atol=1e-10)
    np.testing.assert_allclose(result.dem_error_m, height, atol=1e-10)
    np.testing.assert_allclose(result.displacement_mm, velocity[:, None] * years, atol=1e-10)
    np.testing.assert_allclose(result.temporal_coherence, 1, atol=1e-12)
    assert np.all(result.valid_observations == len(years) - 1)


def test_annual_motion_retained_in_displacement_and_separated_from_velocity():
    years, g = geometry(count=73)
    velocity, height = -6.75, 18.4
    seasonal = 7 * np.sin(2 * np.pi * years) + 2 * (np.cos(2 * np.pi * years) - 1)
    true_displacement = velocity * years + seasonal
    phase = (true_displacement / MM_PER_RAD + height * g)[None, :]
    result = estimate_timeseries(phase, years, g, WAVELENGTH, config=EstimationConfig(annual_motion=True))
    np.testing.assert_allclose(result.velocity_mm_year, [velocity], atol=1e-9)
    np.testing.assert_allclose(result.dem_error_m, [height], atol=1e-9)
    np.testing.assert_allclose(result.displacement_mm[0], true_displacement, atol=1e-9)
    assert np.ptp(result.displacement_mm[0] - velocity * years) > 10


def test_nonlinear_motion_is_not_replaced_with_fitted_linear_trend():
    years, g = geometry()
    # DEM is disabled because a general non-linear signal need not be
    # orthogonal to the baseline sequence. The output must preserve it.
    deformation = -3 * years + 2.5 * years ** 2 + 6 * (years >= 1.5)
    phase = (deformation / MM_PER_RAD)[None, :]
    result = estimate_timeseries(phase, years, np.zeros_like(g), WAVELENGTH, config=EstimationConfig(estimate_dem=False))
    assert result.fit_ok[0]
    np.testing.assert_allclose(result.displacement_mm[0], deformation, atol=1e-12)
    assert not np.allclose(result.displacement_mm[0], result.velocity_mm_year[0] * years)
    assert np.isnan(result.dem_error_std_m[0])


def test_missing_observations_are_not_interpolated_or_counted():
    years, g = geometry()
    phase = (9 / MM_PER_RAD * years + 12 * g)[None, :]
    missing = [3, 5, 19, 20, 41]
    phase[0, missing] = np.nan
    result = estimate_timeseries(phase, years, g, WAVELENGTH)
    assert result.fit_ok[0]
    assert result.valid_observations[0] == len(years) - len(missing) - 1
    assert np.isnan(result.displacement_mm[0, missing]).all()
    np.testing.assert_allclose(result.velocity_mm_year, [9], atol=1e-9)
    np.testing.assert_allclose(result.dem_error_m, [12], atol=1e-9)


def test_rank_deficient_height_velocity_model_is_rejected():
    years, _ = geometry()
    g = .05 * years  # Height and linear motion cannot be distinguished.
    phase = (11 * years / MM_PER_RAD + 30 * g)[None, :]
    result = estimate_timeseries(phase, years, g, WAVELENGTH)
    assert not result.fit_ok[0]
    assert np.isnan(result.velocity_mm_year[0])
    assert np.isnan(result.displacement_mm).all()
    assert result.diagnostics["rank_or_condition_failures"] == 1


def test_zero_topographic_sensitivity_requires_dem_disabled():
    years, _ = geometry()
    g = np.zeros_like(years)
    phase = (2 * years / MM_PER_RAD)[None, :]
    rejected = estimate_timeseries(phase, years, g, WAVELENGTH)
    accepted = estimate_timeseries(phase, years, g, WAVELENGTH, config=EstimationConfig(estimate_dem=False))
    assert not rejected.fit_ok[0]
    assert accepted.fit_ok[0]
    np.testing.assert_allclose(accepted.velocity_mm_year, [2], atol=1e-10)


def test_robust_fit_limits_isolated_large_phase_outlier_effect():
    years, g = geometry(count=81)
    velocity, height = 5.2, -17.0
    clean = velocity / MM_PER_RAD * years + height * g
    phase = clean + .015 * np.sin(np.arange(len(years)) * 1.73)
    phase[[9, 21, 34, 62]] += np.array([15.0, -20.0, 25.0, -30.0])
    phase[0] = 0
    robust = estimate_timeseries(phase[None, :], years, g, WAVELENGTH)
    ordinary = estimate_timeseries(phase[None, :], years, g, WAVELENGTH, config=EstimationConfig(robust_iterations=1))
    assert abs(robust.velocity_mm_year[0] - velocity) < .02
    assert abs(robust.dem_error_m[0] - height) < .04
    assert abs(ordinary.velocity_mm_year[0] - velocity) > .2
    # A robust parameter estimate must not erase the original noisy dates.
    assert abs(robust.displacement_mm[0, 34] - velocity * years[34]) > 100
    assert robust.residual_rms_rad[0] > 1


def test_positive_phase_has_positive_towards_satellite_displacement():
    years, g = geometry()
    phase = (3 * years)[None, :]
    result = estimate_timeseries(phase, years, g, WAVELENGTH, config=EstimationConfig(estimate_dem=False))
    np.testing.assert_allclose(result.velocity_mm_year, [3 * MM_PER_RAD], atol=1e-10)
    assert result.displacement_mm[0, -1] > 0
    assert result.diagnostics["los_positive"] == "towards_satellite"


def test_middle_reference_epoch_preserves_analytic_datum():
    ref = 19
    years, g = geometry(reference_epoch=ref)
    phase = (-8 * years / MM_PER_RAD + 14 * g)[None, :]
    result = estimate_timeseries(phase, years, g, WAVELENGTH, reference_epoch=ref)
    np.testing.assert_allclose(result.velocity_mm_year, [-8], atol=1e-10)
    np.testing.assert_allclose(result.dem_error_m, [14], atol=1e-10)
    np.testing.assert_allclose(result.displacement_mm[0], -8 * years, atol=1e-10)
    assert result.displacement_mm[0, ref] == 0


def test_proportional_geometry_has_effective_scaled_relative_height():
    years, baseline = geometry()
    spatial_scale = np.array([.8, 1.0, 1.3])
    g = spatial_scale[:, None] * baseline
    true_height = np.array([10., 20., -5.])
    true_velocity = np.array([2., 4., -3.])
    phase = true_velocity[:, None] / MM_PER_RAD * years + true_height[:, None] * g
    reference = 1
    phase -= phase[reference]
    result = estimate_timeseries(phase, years, g, WAVELENGTH)
    effective_height = true_height - spatial_scale[reference] / spatial_scale * true_height[reference]
    np.testing.assert_allclose(result.dem_error_m, effective_height, atol=1e-9)
    np.testing.assert_allclose(result.velocity_mm_year, true_velocity - true_velocity[reference], atol=1e-9)
    # This is deliberately not simply h_p - h_reference when geometry differs.
    assert not np.allclose(effective_height, true_height - true_height[reference])


def test_orbital_plane_uses_only_explicit_stable_controls():
    yy, xx = np.mgrid[:4, :5]
    xy = np.column_stack([xx.ravel(), yy.ravel()]) * 100.0
    time = np.array([0., .5, 1., 1.4])
    ramp = (xy[:, 0, None] * .002 - xy[:, 1, None] * .001 + .4) * time
    controls = (xx.ravel() <= 1)
    deformation = (xx.ravel() > 2)[:, None] * time * 5
    phase = ramp + deformation
    estimated = estimate_orbital_ramp(phase, xy, np.zeros(len(xy), dtype=int), {0: 0}, controls)
    np.testing.assert_allclose(estimated, ramp - ramp[0], atol=1e-10)
    corrected = phase - phase[0] - estimated
    np.testing.assert_allclose(corrected, deformation, atol=1e-10)


def test_orbital_plane_rejects_insufficient_or_collinear_controls():
    xy = np.column_stack([np.arange(8) * 100., np.zeros(8)])
    phase = np.zeros((8, 3))
    with pytest.raises(InputError, match="non-collinear"):
        estimate_orbital_ramp(phase, xy, np.zeros(8, int), {0: 0}, np.ones(8, bool))
    with pytest.raises(InputError, match="at least 6"):
        estimate_orbital_ramp(phase, xy, np.zeros(8, int), {0: 0}, np.zeros(8, bool))


def test_aps_common_spatial_signal_cancels_under_relative_datum():
    yy, xx = np.mgrid[:4, :5]
    xy = np.column_stack([xx.ravel(), yy.ravel()]) * 100.
    time = np.arange(15) * 12.
    atmosphere = np.sin(np.arange(15) * 1.3)
    atmosphere -= atmosphere[0]
    phase = np.repeat(atmosphere[None, :], len(xy), axis=0)
    result = estimate_aps(phase, xy, time, np.zeros(len(xy), int), {0: 0})
    np.testing.assert_allclose(result, 0, atol=1e-12)


def test_aps_does_not_mix_disconnected_component_datums():
    xy = np.array([[0., 0.], [10., 0.], [0., 10.], [20., 0.], [30., 0.], [20., 10.]])
    labels = np.array([0, 0, 0, 1, 1, 1])
    phase = np.zeros((6, 12))
    phase[:3] = np.array([0, 1, 2])[:, None] * np.sin(np.arange(12) * 1.2)
    result = estimate_aps(phase, xy, np.arange(12) * 12., labels, {0: 0, 1: 3})
    np.testing.assert_allclose(result[3:], 0, atol=1e-12)
    assert np.max(np.abs(result[:3])) > .1
    np.testing.assert_allclose(result[:, 0], 0, atol=1e-12)


def test_insufficient_data_stays_invalid_instead_of_zero_velocity():
    years, g = geometry()
    phase = np.full((1, len(years)), np.nan)
    phase[0, :5] = 0
    result = estimate_timeseries(phase, years, g, WAVELENGTH)
    assert not result.fit_ok[0]
    assert np.isnan(result.velocity_mm_year[0])
    assert np.isnan(result.velocity_std_mm_year[0])


@pytest.mark.parametrize("kwargs", [
    {"robust_iterations": 1.5}, {"robust_iterations": True},
    {"min_observations": 3}, {"aps_neighbors": 2.5},
    {"huber_k": np.nan}, {"max_condition_number": np.inf},
    {"aps_spatial_sigma_m": np.nan}, {"aps_temporal_sigma_days": 0},
    {"annual_motion": "false"}, {"estimate_dem": 1}, {"aps_enabled": None},
])
def test_config_rejects_noninteger_nonfinite_or_nonboolean_values(kwargs):
    with pytest.raises(InputError):
        EstimationConfig(**kwargs).validate()


@pytest.mark.parametrize("case", ["infinity", "complex", "empty", "time_shape", "time_duplicate", "time_nan", "topo_nan", "reference_float", "reference_bool", "wavelength_bool"])
def test_timeseries_rejects_physically_invalid_or_ambiguous_inputs(case):
    years, g = geometry()
    phase = np.zeros((2, len(years)))
    kwargs = {}
    wavelength = WAVELENGTH
    if case == "infinity":
        phase[0, 1] = np.inf
    elif case == "complex":
        phase = phase.astype(complex) + 1j
    elif case == "empty":
        phase = np.empty((0, len(years)))
    elif case == "time_shape":
        years = years[:-1]
    elif case == "time_duplicate":
        years[3] = years[2]
    elif case == "time_nan":
        years[3] = np.nan
    elif case == "topo_nan":
        g[3] = np.nan
    elif case == "reference_float":
        kwargs["reference_epoch"] = 1.0
    elif case == "reference_bool":
        kwargs["reference_epoch"] = False
    elif case == "wavelength_bool":
        wavelength = True
    with pytest.raises(InputError):
        estimate_timeseries(phase, years, g, wavelength, **kwargs)


@pytest.mark.parametrize("case", ["xy_shape", "xy_nan", "xy_duplicate", "label_shape", "label_float", "label_negative", "missing_reference", "wrong_reference_component", "reference_bool", "reference_epoch", "phase_inf"])
def test_spatial_estimators_reject_invalid_geometry_or_datum(case):
    yy, xx = np.mgrid[:3, :3]
    xy = np.column_stack([xx.ravel(), yy.ravel()]).astype(float)
    phase = np.zeros((len(xy), 12))
    labels = np.zeros(len(xy), dtype=int)
    references = {0: 0}
    kwargs = {}
    if case == "xy_shape":
        xy = xy[:, :1]
    elif case == "xy_nan":
        xy[1, 0] = np.nan
    elif case == "xy_duplicate":
        xy[1] = xy[0]
    elif case == "label_shape":
        labels = labels[:-1]
    elif case == "label_float":
        labels = labels.astype(float)
    elif case == "label_negative":
        labels[1] = -1
    elif case == "missing_reference":
        labels[4:] = 1
    elif case == "wrong_reference_component":
        labels[4:] = 1
        references = {0: 5, 1: 0}
    elif case == "reference_bool":
        references = {0: False}
    elif case == "reference_epoch":
        kwargs["reference_epoch"] = 12
    elif case == "phase_inf":
        phase[1, 3] = np.inf
    with pytest.raises(InputError):
        estimate_aps(phase, xy, np.arange(12), labels, references, **kwargs)
    with pytest.raises(InputError):
        estimate_orbital_ramp(phase, xy, labels, references, np.ones(9, bool), **kwargs)


def test_ramp_rejects_nonboolean_control_mask_instead_of_treating_nan_as_stable():
    yy, xx = np.mgrid[:3, :3]
    xy = np.column_stack([xx.ravel(), yy.ravel()]).astype(float)
    phase = np.zeros((len(xy), 12))
    control = np.ones(len(xy))
    control[0] = np.nan
    with pytest.raises(InputError, match="boolean stable_control"):
        estimate_orbital_ramp(phase, xy, np.zeros(len(xy), int), {0: 0}, control)


def test_json_reference_keys_supported_and_time_order_is_checked():
    yy, xx = np.mgrid[:3, :3]
    xy = np.column_stack([xx.ravel(), yy.ravel()]).astype(float)
    phase = np.zeros((len(xy), 12))
    result = estimate_aps(phase, xy, np.arange(12), np.zeros(len(xy), int), {"0": 0})
    np.testing.assert_allclose(result, 0)
    with pytest.raises(InputError, match="strictly increasing"):
        estimate_aps(phase, xy, -np.arange(12), np.zeros(len(xy), int), {"0": 0})
