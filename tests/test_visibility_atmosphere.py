"""Analytic terrain and propagation cases, not real-acquisition validation."""
import json

import numpy as np
import pytest

from isce2_s1.atmosphere import (AtmosphericDelayGrid, AtmosphericWeatherVolume, correct_interferogram,
                                pair_atmospheric_phase)
from isce2_s1.errors import CancelledError, ProcessingError
from isce2_s1.geometry import A, ConstantDEM, RegularDEM, llh_to_ecef
from isce2_s1.orbit import Orbit
from isce2_s1.visibility import VisibilityReason, classify_visibility


def looking_west(height=0.):
    ground = llh_to_ecef(0., 0., height)
    times = np.array([-3., -1., 1., 3.])
    positions = ground+np.array([700000., -700000., 0.])+times[:, None]*[0., 0., 7500.]
    velocities = np.tile([0., 0., 7500.], (4, 1))
    return Orbit(times, positions, velocities, backend='python'), ground


def terrain_profile(x, z):
    degrees = x/(A*np.pi/180)
    return RegularDEM([-.01, .01], degrees, np.tile(z, (2, 1)))


def test_explicit_global_flat_surface_is_clear_without_fake_placeholder():
    orbit, ground = looking_west()
    result = classify_visibility(orbit, 0., ground, ConstantDEM(0.))
    assert result.usable and not result.shadow and not result.layover and not result.unknown
    np.testing.assert_allclose(result.local_incidence_angle, 45., atol=1e-6)
    assert result.metadata['terrain_ceiling_source'] == 'explicit global ConstantDEM'


@pytest.mark.parametrize('height, expected', [(2500., True), (100., False)])
def test_finite_ridge_occlusion_is_detected_independently_of_local_slope(height, expected):
    orbit, ground = looking_west()
    x = np.arange(-5000., 2001., 10.)
    z = height*np.maximum(0., 1-np.abs(x+1200.)/250.)
    result = classify_visibility(orbit, 0., ground, terrain_profile(x, z),
                                 terrain_ceiling_m=3000., ray_step_m=10.)
    assert bool(result.shadow) is expected
    assert not result.layover
    assert not result.unknown
    if expected:
        assert result.reason_codes & VisibilityReason.TERRAIN_OBSTRUCTION
    else:
        assert result.usable


@pytest.mark.parametrize('slope, layover, backface', [(2., True, False), (-2., False, True), (.2, False, False)])
def test_local_terrain_slope_has_correct_range_reversal_and_backface_sign(slope, layover, backface):
    orbit, ground = looking_west(1000.)
    x = np.arange(-2000., 2001., 10.)
    z = 1000.+slope*np.clip(x, -100., 100.)
    result = classify_visibility(orbit, 0., ground, terrain_profile(x, z), terrain_ceiling_m=1300.)
    assert bool(result.layover) is layover
    assert bool(result.shadow) is backface
    assert not result.unknown
    if layover:
        assert result.reason_codes & VisibilityReason.LOCAL_LAYOVER
    if backface:
        assert result.reason_codes & VisibilityReason.LOCAL_BACKFACE
        assert result.local_incidence_angle > 90.


def test_unobserved_terrain_without_asserted_ceiling_stays_unknown():
    orbit, ground = looking_west()
    x = np.arange(-100., 101., 10.)
    dem = terrain_profile(x, np.zeros(x.size))
    result = classify_visibility(orbit, 0., ground, dem)
    assert result.unknown and not result.usable
    assert result.reason_codes & VisibilityReason.RAY_OUTSIDE_DEM
    # A finite observed maximum cannot establish anything about an unseen ridge.
    assert result.metadata['terrain_ceiling_m'] is None
    bounded = classify_visibility(orbit, 0., ground, dem, terrain_ceiling_m=0.)
    assert bounded.usable


def test_complete_wide_dem_can_prove_a_clear_los_without_global_ceiling():
    orbit, ground = looking_west()
    dem = RegularDEM(np.linspace(-10., 10., 21), np.linspace(-10., 10., 21), np.zeros((21, 21)))
    result = classify_visibility(orbit, 0., ground, dem)
    assert result.usable
    assert result.metadata['terrain_ceiling_m'] is None
    assert result.metadata['bounded_clear_segment_skips'] == 1
    assert result.samples_per_ray == 1


def test_missing_ground_or_intervening_dem_never_returns_clear():
    orbit, ground = looking_west()
    x = np.arange(-2000., 2001., 10.)
    for at in (0., -500.):
        z = np.zeros(x.size)
        z[x == at] = np.nan
        result = classify_visibility(orbit, 0., ground, terrain_profile(x, z), terrain_ceiling_m=1000.)
        assert result.unknown and not result.usable
        assert result.reason_codes & VisibilityReason.DEM_MISSING


def test_sample_limit_and_surface_mismatch_are_explicit_unknown():
    orbit, ground = looking_west()
    x = np.arange(-3000., 3001., 10.)
    dem = terrain_profile(x, np.zeros(x.size))
    result = classify_visibility(orbit, 0., ground, dem, terrain_ceiling_m=1000., max_samples_per_ray=2)
    assert result.unknown and result.samples_per_ray == 2
    assert result.reason_codes & VisibilityReason.RAY_SAMPLE_LIMIT
    result = classify_visibility(orbit, 0., ground+np.array([20., 0., 0.]), dem, terrain_ceiling_m=1000.)
    assert result.unknown
    assert result.reason_codes & VisibilityReason.GROUND_DEM_MISMATCH
    with pytest.raises(ProcessingError, match='TERRAIN_CEILING'):
        classify_visibility(orbit, 0., ground, ConstantDEM(0.), terrain_ceiling_m=-1.)


def test_visibility_bad_orbit_query_masks_and_chunk_independence():
    orbit, ground = looking_west()
    xyz = np.broadcast_to(ground, (2, 3, 3)).copy()
    time = np.array([[0.], [100.]])
    one = classify_visibility(orbit, time, xyz, ConstantDEM(0.), chunk_size=1)
    all_at_once = classify_visibility(orbit, time, xyz, ConstantDEM(0.), chunk_size=99)
    np.testing.assert_array_equal(one.reason_codes, all_at_once.reason_codes)
    assert one.usable[0].all() and one.unknown[1].all()


def test_visibility_cancellation_is_checked_during_long_ray():
    orbit, ground = looking_west()
    x = np.arange(-3000., 3001., 10.)
    calls = 0
    def stop():
        nonlocal calls
        calls += 1
        return calls > 20
    with pytest.raises(CancelledError):
        classify_visibility(orbit, 0., ground, terrain_profile(x, np.zeros(x.size)),
                             terrain_ceiling_m=1000., cancelled=stop)


def delay_grid(value, *, epoch='20240101', start=0., units='m', geometry='zenith', **kwargs):
    array = np.full((3, 3), value) if np.ndim(value) == 0 else value
    return AtmosphericDelayGrid([-1., 0., 1.], [-1., 0., 1.], array,
        epoch_id=epoch, measurement_time=start, valid_from=start-100., valid_to=start+100.,
        units=units, geometry=geometry, **kwargs)


def test_zenith_mapping_units_and_bilinear_spatial_variation():
    lat, lon = np.meshgrid([-1., 0., 1.], [-1., 0., 1.], indexing='ij')
    grid = delay_grid(2300.+20*lat+30*lon, units='mm')
    qlat, qlon = np.array([-.4, .25]), np.array([.7, -.2])
    actual = grid.sample_slant(qlat, qlon, times=0., incidence_angle=60.)
    expected = 2*(2.3+.02*qlat+.03*qlon)
    assert actual.valid.all()
    np.testing.assert_allclose(actual.delay_m, expected, atol=1e-15)


def test_pair_phase_sign_removes_known_slant_path_phase_and_preserves_deformation():
    a = delay_grid(2.3, geometry='slant')
    b = delay_grid(2.34, epoch='20240113', start=12*86400., geometry='slant')
    wavelength = .0555
    correction = pair_atmospheric_phase(a, b, [0., .3], [0., .2],
        reference_times=0., secondary_times=12*86400., wavelength_reference=wavelength,
        reference_epoch='20240101', secondary_epoch='20240113')
    expected = 4*np.pi*.04/wavelength
    np.testing.assert_allclose(correction.phase, expected, atol=2e-13)
    displacement = .003
    reference = np.exp(-4j*np.pi*2.3/wavelength)
    secondary = np.exp(-4j*np.pi*(2.34+displacement)/wavelength)
    observed = np.full(2, reference*np.conj(secondary))
    corrected, valid = correct_interferogram(observed, correction)
    assert valid.all()
    np.testing.assert_allclose(corrected, np.exp(4j*np.pi*displacement/wavelength), atol=2e-13)


def test_pair_unequal_wavelengths_and_component_provenance():
    a, b = delay_grid(.1, geometry='slant', component='wet'), delay_grid(.15, geometry='slant', component='wet')
    result = pair_atmospheric_phase(a, b, 0., 0., reference_times=0., secondary_times=0.,
                                    wavelength_reference=.05, wavelength_secondary=.06)
    np.testing.assert_allclose(result.phase, 4*np.pi*(.15/.06-.1/.05))
    assert result.metadata['component'] == 'wet'
    assert result.metadata['unmodelled_components'] == ['dry', 'ionosphere']


def test_atmospheric_coverage_does_not_fill_time_space_or_incidence_gaps():
    grid = delay_grid(2.3)
    sample = grid.sample_slant([0., 0., 3., 0., 0.], 0.,
        times=[0., 200., 0., 0., np.nan], incidence_angle=[45., 45., 45., 85., 45.])
    np.testing.assert_array_equal(sample.valid, [True, False, False, False, False])
    assert np.isnan(sample.delay_m[1:]).all()
    hole = np.full((3, 3), 2.3)
    hole[1, 1] = np.nan
    assert not delay_grid(hole).sample_slant(.1, .1, times=0., incidence_angle=30.).valid
    with pytest.raises(ProcessingError, match='ATMOSPHERE_EPOCH'):
        grid.sample_slant(0., 0., times=0., incidence_angle=30., expected_epoch='wrong')


@pytest.mark.parametrize('kwargs, code', [
    ({'units': 'seconds'}, 'ATMOSPHERE_UNITS'),
    ({'geometry': 'unknown'}, 'ATMOSPHERE_GEOMETRY'),
    ({'positive_delay': 'two_way'}, 'ATMOSPHERE_SIGN'),
    ({'reference': 'spatial_anomaly'}, 'ATMOSPHERE_REFERENCE'),
    ({'component': 'ionosphere'}, 'ATMOSPHERE_COMPONENT'),
])
def test_delay_metadata_ambiguities_are_rejected(kwargs, code):
    with pytest.raises(ProcessingError, match=code):
        delay_grid(2.3, **kwargs)


def test_pair_requires_matching_components_and_reference_gauges():
    for b in (delay_grid(.03, component='wet'),
              delay_grid(-.03, reference='spatial_anomaly', reference_id='point-A')):
        with pytest.raises(ProcessingError, match='ATMOSPHERE_PAIR'):
            pair_atmospheric_phase(delay_grid(2.3), b, 0., 0., reference_times=0.,
                secondary_times=0., reference_incidence=30., secondary_incidence=30., wavelength_reference=.055)
    with pytest.raises(ProcessingError, match='ATMOSPHERE_NEGATIVE'):
        delay_grid(-.01)
    with pytest.raises(ProcessingError, match='ATMOSPHERE_MISSING'):
        pair_atmospheric_phase(delay_grid(2.3), None, 0., 0., reference_times=0.,
            secondary_times=0., wavelength_reference=.055)


def test_npz_and_json_loading_records_hashes_and_dem_free_units(tmp_path):
    data = dict(latitudes=[-1., 1.], longitudes=[-1., 1.], delays=np.full((2, 2), 2300.),
        epoch_id='20240101', measurement_time='2024-01-01T00:00:00Z',
        valid_from='2023-12-31T23:00:00Z', valid_to='2024-01-01T01:00:00+00:00',
        units='mm', geometry='slant', component='total', positive_delay='increased_one_way_path')
    path = tmp_path/'delay.npz'
    np.savez(path, **data)
    grid = AtmosphericDelayGrid.load(path)
    np.testing.assert_allclose(grid.delays_m, 2.3)
    assert len(grid.metadata['source']['files'][0]['sha256']) == 64
    np.save(tmp_path/'delays.npy', data.pop('delays'))
    data['delays'] = 'delays.npy'
    header = tmp_path/'delay.json'
    header.write_text(json.dumps(data))
    loaded = AtmosphericDelayGrid.load(header)
    np.testing.assert_array_equal(loaded.delays_m, grid.delays_m)
    assert len(loaded.source['files']) == 2
    data['measurement_time'] = '2024-01-01T00:00:00'
    header.write_text(json.dumps(data))
    with pytest.raises(ProcessingError, match='ATMOSPHERE_TIME'):
        AtmosphericDelayGrid.load(header)


def test_delay_sampling_and_loading_cancellation(tmp_path):
    count = 0
    def stop():
        nonlocal count
        count += 1
        return count > 3
    grid = delay_grid(2.3)
    with pytest.raises(CancelledError):
        grid.sample_slant(np.zeros(20), 0., times=0., incidence_angle=30., chunk_size=2, cancelled=stop)
    with pytest.raises(CancelledError):
        AtmosphericDelayGrid.load(tmp_path/'missing.npz', cancelled=lambda: True)


def weather_volume(*, units='hPa', dry_tail=0., wet_tail=0., **kwargs):
    shape = (3, 3, 3)
    factor = 100. if units == 'Pa' else 1.
    return AtmosphericWeatherVolume([0., 5000., 10000.], [-1., 0., 1.], [-1., 0., 1.],
        np.full(shape, 1000.*factor), np.full(shape, 300.), np.full(shape, 10.*factor),
        epoch_id='epoch-a', measurement_time=0., valid_from=-100., valid_to=100.,
        pressure_units=units, temperature_units='K', vapour_pressure_units=units,
        height_reference='ELLIPSOIDAL_H', top_tail_dry_m=dry_tail, top_tail_wet_m=wet_tail, **kwargs)


@pytest.mark.parametrize('units', ['hPa', 'Pa'])
def test_weather_constant_refractivity_integrates_exact_curved_earth_path(units):
    orbit, ground = looking_west()
    sat = orbit.interpolate(0.)[0]
    model = weather_volume(units=units)
    sample = model.integrate_slant(ground, sat, times=0., step_m=89.)
    # Exact equatorial WGS84 surface-of-height intersection of a 45-degree ray.
    length = -A/np.sqrt(2)+np.sqrt(A*A/2+2*A*10000.+10000.**2)
    dry_n = 77.6*(1000.-10.)/300.
    wet_n = 72.*10./300.+375000.*10./300.**2
    assert sample.valid
    np.testing.assert_allclose(sample.dry_delay_m, dry_n*length*1e-6, atol=2e-9)
    np.testing.assert_allclose(sample.wet_delay_m, wet_n*length*1e-6, atol=2e-9)
    np.testing.assert_allclose(sample.delay_m, (dry_n+wet_n)*length*1e-6, atol=2e-9)
    assert sample.metadata['top_tail_zero_is_explicit_truncation']


def test_weather_top_tail_is_explicit_and_uses_model_top_incidence():
    orbit, ground = looking_west()
    sat = orbit.interpolate(0.)[0]
    baseline = weather_volume().integrate_slant(ground, sat, times=0.)
    actual = weather_volume(dry_tail=.05, wet_tail=.001).integrate_slant(ground, sat, times=0.)
    length = -A/np.sqrt(2)+np.sqrt(A*A/2+2*A*10000.+10000.**2)
    ray = np.array([1., -1., 0.])/np.sqrt(2)
    top = ground+length*ray
    cosine = np.dot(top/np.linalg.norm(top), ray)
    np.testing.assert_allclose(actual.delay_m-baseline.delay_m, .051/cosine, atol=1e-12)
    with pytest.raises(ProcessingError, match='WEATHER_TOP_TAIL'):
        weather_volume(dry_tail=None)


def test_weather_height_linear_refractivity_converges_with_step():
    orbit, ground = looking_west()
    sat = orbit.interpolate(0.)[0]
    levels = np.array([0., 5000., 10000.])
    pressure = np.broadcast_to((1000.-.08*levels)[:, None, None], (3, 2, 2))
    model = AtmosphericWeatherVolume(levels, [-1., 1.], [-1., 1.], pressure,
        np.full((3, 2, 2), 300.), np.zeros((3, 2, 2)),
        epoch_id='x', measurement_time=0., valid_from=-1., valid_to=1.,
        pressure_units='hPa', temperature_units='K', vapour_pressure_units='hPa',
        height_reference='ELLIPSOIDAL_H', top_tail_dry_m=0., top_tail_wet_m=0.)
    coarse = model.integrate_slant(ground, sat, times=0., step_m=400.)
    fine = model.integrate_slant(ground, sat, times=0., step_m=50.)
    length = -A/np.sqrt(2)+np.sqrt(A*A/2+2*A*10000.+10000.**2)
    q = np.linspace(0., length, 100001)
    height = np.sqrt(A*A+np.sqrt(2)*A*q+q*q)-A
    expected = np.trapezoid(77.6*(1000.-.08*height)/300.*1e-6, q)
    assert fine.valid and coarse.valid
    assert abs(fine.delay_m-expected) < abs(coarse.delay_m-expected)/30
    np.testing.assert_allclose(fine.delay_m, expected, atol=1e-8)


def test_weather_time_coverage_sample_budget_and_cancellation_are_not_zero_delays():
    orbit, ground = looking_west()
    sat = orbit.interpolate(0.)[0]
    model = weather_volume()
    late = model.integrate_slant(ground, sat, times=200.)
    limited = model.integrate_slant(ground, sat, times=0., max_samples_per_ray=2)
    assert not late.valid and np.isnan(late.delay_m)
    assert not limited.valid and np.isnan(limited.delay_m)
    assert limited.metadata['coverage']['sample_limit'] == 1
    calls = 0
    def stop():
        nonlocal calls
        calls += 1
        return calls > 50
    with pytest.raises(CancelledError):
        model.integrate_slant(ground, sat, times=0., cancelled=stop)


def test_weather_model_holes_and_outside_horizontal_coverage_are_explicit():
    orbit, ground = looking_west()
    sat = orbit.interpolate(0.)[0]
    p = np.full((3, 2, 2), 1000.)
    p[1, 0, 0] = np.nan
    model = AtmosphericWeatherVolume([0., 5000., 10000.], [-1., 1.], [-1., 1.], p,
        np.full((3, 2, 2), 300.), np.full((3, 2, 2), 10.), epoch_id='x', measurement_time=0.,
        valid_from=-1., valid_to=1., pressure_units='hPa', temperature_units='K',
        vapour_pressure_units='hPa', height_reference='ELLIPSOIDAL_H', top_tail_dry_m=0., top_tail_wet_m=0.)
    sample = model.integrate_slant(ground, sat, times=0.)
    assert not sample.valid and np.isnan(sample.delay_m)
    assert sample.metadata['coverage']['missing_model'] == 1
    missing = weather_volume().integrate_slant(llh_to_ecef(3., 0., 0.), sat, times=0.)
    assert not missing.valid
