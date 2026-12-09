"""Analytic/physical numerical tests, not fabricated production scenes."""
from pathlib import Path

import numpy as np
import pytest

from isce2_s1 import _native
from isce2_s1.errors import CancelledError, ProcessingError
from isce2_s1.geometry import (A, B, ConstantDEM, RegularDEM, ecef_to_llh,
    geo2rdr, incidence_angle, llh_to_ecef, rdr2geo)
from isce2_s1.orbit import Orbit


def linear_orbit(*, backend='auto', origin=0.):
    t = np.linspace(-120, 120, 9)
    positions = np.column_stack((np.full(t.size, A+700000), t*7500, np.zeros(t.size)))
    velocities = np.tile([0., 7500., 0.], (t.size, 1))
    return Orbit(t+origin, positions, velocities, backend=backend)


@pytest.mark.parametrize('backend', ['python', 'native'])
def test_hermite_reproduces_degree_seven_polynomial(backend):
    if backend == 'native' and not _native.native_available():
        pytest.skip('Native library is not built for this platform')
    t = np.arange(8, dtype=float)-3
    coefficients = np.array([[7000000, 2, -.4, .06, .001, -.0002, .00001, -.0000001],
                             [0, 7500, .02, -.0003, .00001, 0, 0, 0],
                             [100, 20, 0, 0, 0, 0, 0, 0]])
    p = np.stack([np.polynomial.polynomial.polyval(t, c) for c in coefficients], axis=-1)
    v = np.stack([np.polynomial.polynomial.polyval(t, np.polynomial.polynomial.polyder(c)) for c in coefficients], axis=-1)
    orbit = Orbit(t, p, v, backend=backend)
    q = np.linspace(-3, 4, 61).reshape(1, -1)
    actual_p, actual_v = orbit.interpolate(q)
    expected_p = np.stack([np.polynomial.polynomial.polyval(q, c) for c in coefficients], axis=-1)
    expected_v = np.stack([np.polynomial.polynomial.polyval(q, np.polynomial.polynomial.polyder(c)) for c in coefficients], axis=-1)
    np.testing.assert_allclose(actual_p, expected_p, atol=5e-9, rtol=1e-13)
    # Different native compilers may round this degree-seven evaluation by a
    # few ULP; 10 nm/s remains a strict interpolation oracle across platforms.
    np.testing.assert_allclose(actual_v, expected_v, atol=1e-8, rtol=1e-13)


def test_orbit_rejects_extrapolation_and_nonfinite():
    orbit = linear_orbit()
    for q in (-121, 121, np.nan, np.inf):
        with pytest.raises(ProcessingError, match='ORBIT_COVERAGE'):
            orbit.interpolate(q)


def test_orbit_rejects_duplicate_and_malformed_vectors():
    with pytest.raises(ProcessingError, match='ORBIT_TIME_ORDER'):
        Orbit([0, 1, 1, 2], np.zeros((4, 3)), np.ones((4, 3)))
    with pytest.raises(ProcessingError, match='ORBIT_SHAPE'):
        Orbit([0, 1, 2], np.zeros((3, 3)), np.ones((3, 3)))


def test_hermite_native_reference_parity_and_utc_origin():
    if not _native.native_available():
        pytest.skip('Native library is not built')
    native = linear_orbit(backend='native', origin=1735689600.)
    reference = linear_orbit(backend='python', origin=1735689600.)
    q = 1735689600.+np.linspace(-119.7, 119.2, 503)
    for actual, expected in zip(native.interpolate(q), reference.interpolate(q)):
        np.testing.assert_allclose(actual, expected, atol=2e-8, rtol=1e-12)
    np.testing.assert_allclose(native.interpolate(q)[0][:, 1], (q-1735689600.)*7500, atol=1e-8)


@pytest.mark.parametrize('backend', ['python', 'native'])
def test_sinc_preserves_high_frequency_with_doppler(backend):
    if backend == 'native' and not _native.native_available():
        pytest.skip('Native library is not built')
    y, x = np.mgrid[:40, :30]
    dc = 0.93*np.pi
    slc = np.exp(1j*dc*y)*np.ones_like(x)
    rows, cols = np.meshgrid(np.linspace(5.1, 32.6, 31), np.linspace(5.2, 24.6, 21), indexing='ij')
    data, valid = _native.resample_complex(slc, rows, cols, doppler=dc, backend=backend)
    assert valid.all()
    np.testing.assert_allclose(data, np.exp(1j*dc*rows), atol=1e-7)


@pytest.mark.parametrize('backend', ['python', 'native'])
def test_sinc_identity_edges_nodata_and_outside(backend):
    if backend == 'native' and not _native.native_available():
        pytest.skip('Native library is not built')
    source = np.arange(99).reshape(9, 11).astype(np.complex64)+1j
    row, col = np.mgrid[:9, :11]
    actual, mask = _native.resample_complex(source, row, col, backend=backend)
    assert mask.all()
    np.testing.assert_array_equal(actual, source)
    valid = np.ones(source.shape, dtype=bool)
    valid[4, 4] = False
    actual, mask = _native.resample_complex(source, [4, 4.1, -1, np.nan], [5, 5.2, 4, 4], valid, backend=backend)
    np.testing.assert_array_equal(mask, [True, False, False, False])
    assert np.isnan(actual[1:]).all()


def test_sinc_native_reference_parity_on_complex_signal():
    if not _native.native_available():
        pytest.skip('Native library is not built')
    y, x = np.mgrid[:37, :43]
    source = ((1+.2*np.cos(x/5))*np.exp(1j*(.2*y+.4*x))).astype(np.complex64)
    r, c = np.meshgrid(np.linspace(2, 36, 50), np.linspace(2, 42, 51), indexing='ij')
    a, ma = _native.resample_complex(source, r, c, doppler=.2, backend='native')
    b, mb = _native.resample_complex(source, r, c, doppler=.2, backend='python')
    np.testing.assert_array_equal(ma, mb)
    np.testing.assert_allclose(a[ma], b[ma], atol=2e-7)


def test_sinc_validation():
    with pytest.raises(ProcessingError, match='INVALID_SLC'):
        _native.resample_complex(np.ones((4, 4)), 0, 0)
    with pytest.raises(ProcessingError, match='INVALID_SINC_WIDTH'):
        _native.resample_complex(np.ones((4, 4), dtype=complex), 0, 0, half_width=True)


def test_wgs84_roundtrip_and_poles():
    lat = np.array([-90, -70, -30, 0, 40, 70, 90])
    lon = np.array([0, 170, -120, 0, 30, -170, 90])
    height = np.array([0, 50, -100, 0, 1200, 5500, 100])
    xyz = llh_to_ecef(lat, lon, height)
    lat1, lon1, h1 = ecef_to_llh(xyz)
    np.testing.assert_allclose(lat1, lat, atol=1e-11)
    np.testing.assert_allclose(lon1, lon, atol=1e-11)
    np.testing.assert_allclose(h1, height, atol=3e-9)
    np.testing.assert_allclose(llh_to_ecef(90, 0, 0), [0, 0, B], atol=1e-9)


def test_dem_bilinear_gradient_orientation_and_holes():
    lat, lon = np.linspace(-8, 0, 9), np.linspace(-2, 2, 5)
    h = 100+5*lat[:, None]+3*lon[None, :]
    dem = RegularDEM(lat[::-1], lon[::-1], h[::-1, ::-1])
    value, dy, dx = dem.sample_with_gradient([-7.1, -0.5], [-1.2, 1.4])
    np.testing.assert_allclose(value, 100+5*np.array([-7.1, -.5])+3*np.array([-1.2, 1.4]))
    np.testing.assert_allclose(dy, 5)
    np.testing.assert_allclose(dx, 3)
    assert np.isnan(dem.sample(-9, 0))
    assert dem.sample(-8, -2) == h[0, 0]
    h[4, 2] = np.nan
    assert np.isnan(RegularDEM(lat, lon, h).sample(-4.1, .1))
    with pytest.raises(ProcessingError, match='DEM_VERTICAL_DATUM'):
        RegularDEM(lat, lon, h, height_reference='EGM96')
    with pytest.raises(ProcessingError, match='DEM_FORMAT'):
        RegularDEM(lat, lon, h.astype(complex)+1j)


def test_dem_npz_requires_vertical_datum(tmp_path):
    path = tmp_path/'dem.npz'
    np.savez(path, latitudes=[-2., -1], longitudes=[0., 1], heights=np.zeros((2, 2)),
             height_reference='ELLIPSOIDAL_H')
    assert RegularDEM.load(path).sample(-1.5, .5) == 0
    np.savez(path, latitudes=[-2., -1], longitudes=[0., 1], heights=np.zeros((2, 2)))
    with pytest.raises(ProcessingError, match='DEM_METADATA'):
        RegularDEM.load(path)


@pytest.mark.parametrize('origin', [0., 1735689600.])
def test_range_doppler_analytic_roundtrip(origin):
    orbit = linear_orbit(origin=origin)
    lat, lon = np.meshgrid(np.linspace(-7, -2, 8), np.linspace(-.6, .6, 7), indexing='ij')
    xyz = llh_to_ecef(lat, lon, 100.)
    expected_time = xyz[..., 1]/7500+origin
    times, ranges, mask = geo2rdr(orbit, xyz)
    assert mask.all()
    np.testing.assert_allclose(times, expected_time, atol=3e-7, rtol=0)
    actual, valid = rdr2geo(orbit, times, ranges, ConstantDEM(100))
    assert valid.all()
    np.testing.assert_allclose(actual, xyz, atol=.002)
    incidence = incidence_angle(orbit, times, actual)
    assert np.all((incidence > 15) & (incidence < 65))


def test_geo2rdr_time_bounds_select_one_pass_from_a_long_precise_orbit():
    period = 6000.0
    times = np.linspace(0.1, 2 * period + 0.1, 1201)
    omega = 2 * np.pi / period
    radius = A + 700_000.0
    angle = omega * times
    positions = np.column_stack((radius * np.cos(angle), radius * np.sin(angle), np.zeros_like(angle)))
    velocities = np.column_stack((-radius * omega * np.sin(angle), radius * omega * np.cos(angle), np.zeros_like(angle)))
    orbit = Orbit(times, positions, velocities, backend='python')
    point = np.array([A, 0.0, 0.0])

    # The two ends span two complete revolutions and have the same Doppler sign.
    _, _, unbounded = geo2rdr(orbit, point)
    assert not unbounded

    solved_time, solved_range, bounded = geo2rdr(
        orbit, point, initial_time=period, time_bounds=(period - 15.0, period + 15.0))
    assert bounded
    assert abs(float(solved_time) - period) < 0.002
    assert float(solved_range) > 0


def test_inverse_geometry_solvers_check_cancellation_during_iterations():
    orbit = linear_orbit()
    point = llh_to_ecef(-5., 0., 100.)

    class CancelAfterEntry:
        calls = 0

        def __call__(self):
            self.calls += 1
            return self.calls >= 3

    for solve in (
        lambda cancelled: geo2rdr(orbit, point, initial_time=40., cancelled=cancelled),
        lambda cancelled: rdr2geo(orbit, 0., 900000., ConstantDEM(100), cancelled=cancelled),
    ):
        cancelled = CancelAfterEntry()
        with pytest.raises(CancelledError):
            solve(cancelled)
        assert cancelled.calls == 3


def test_terrain_surface_newton_and_out_of_dem():
    orbit = linear_orbit()
    latitudes, longitudes = np.linspace(-8, -1, 30), np.linspace(-1, 1, 21)
    heights = 100+1000*latitudes[:, None]+2000*longitudes[None, :]
    dem = RegularDEM(latitudes, longitudes, heights)
    lat, lon = np.meshgrid(np.linspace(-7, -2, 5), np.linspace(-.5, .5, 6), indexing='ij')
    xyz = llh_to_ecef(lat, lon, dem.sample(lat, lon))
    times, ranges, mask = geo2rdr(orbit, xyz)
    assert mask.all()
    result, mask = rdr2geo(orbit, times, ranges, dem)
    assert mask.all()
    np.testing.assert_allclose(result, xyz, atol=.002)
    impossible_dem = RegularDEM([40., 41], [20., 21], np.zeros((2, 2)))
    result, mask = rdr2geo(orbit, times, ranges, impossible_dem)
    assert not mask.any() and np.isnan(result).all()


def test_geometry_invalid_ranges_and_time_coverage():
    orbit = linear_orbit()
    xyz, valid = rdr2geo(orbit, [0, 0, 121, np.nan], [10, -1, 800000, 800000], ConstantDEM(0))
    assert not valid.any()
    assert np.isnan(xyz).all()
    far = llh_to_ecef(-5, 20, 0)
    times, ranges, valid = geo2rdr(orbit, far)
    assert not valid and np.isnan(times) and np.isnan(ranges)


def test_left_right_branch_and_range_closure():
    orbit = linear_orbit()
    points, valid = rdr2geo(orbit, 0, 900000, ConstantDEM(0), look_side='right')
    left, lv = rdr2geo(orbit, 0, 900000, ConstantDEM(0), look_side='left')
    assert valid and lv
    assert points[2] < 0 and left[2] > 0
    np.testing.assert_allclose(points[:2], left[:2], atol=1e-8)
    times, ranges, mask = geo2rdr(orbit, points)
    assert mask
    assert abs(float(times)) < 1e-8
    assert abs(float(ranges)-900000) < .002


def test_spherical_seed_outside_tight_dem_can_converge_inside():
    orbit = linear_orbit()
    expected = llh_to_ecef(-5., 0., 800.)
    times, ranges, ok = geo2rdr(orbit, expected)
    assert ok
    dem = RegularDEM([-5.0001, -4.9999], [-.0001, .0001], np.full((2, 2), 800.))
    actual, valid = rdr2geo(orbit, times, ranges, dem)
    assert valid
    np.testing.assert_allclose(actual, expected, atol=.002)
    # Iterative edge extension must not leak into final validity.
    outside = RegularDEM([-4.9, -4.8], [-.0001, .0001], np.full((2, 2), 800.))
    actual, valid = rdr2geo(orbit, times, ranges, outside)
    assert not valid and np.isnan(actual).all()


def test_geometry_rejects_holes_nonconvergence_and_nan_input():
    orbit = linear_orbit()
    expected = llh_to_ecef(-5., 0., 800.)
    times, ranges, ok = geo2rdr(orbit, expected)
    assert ok
    heights = np.full((3, 3), 800.)
    heights[1, 1] = np.nan
    dem = RegularDEM([-6., -5, -4], [-1., 0, 1], heights)
    actual, valid = rdr2geo(orbit, times, ranges, dem)
    assert not valid and np.isnan(actual).all()
    actual, valid = rdr2geo(orbit, times, ranges, ConstantDEM(800), max_iterations=1, tolerance_m=1e-9)
    assert not valid and np.isnan(actual).all()
    result_t, result_r, mask = geo2rdr(orbit, [[np.nan, 0, 0], expected])
    np.testing.assert_array_equal(mask, [False, True])
    assert np.isnan(result_t[0]) and np.isnan(result_r[0])


@pytest.mark.parametrize('decoder_error,code',[
    (ValueError("LZW requires the 'imagecodecs' package"),'DEM_CODEC_UNAVAILABLE'),
    (ValueError('truncated TIFF sample data'),'DEM_TIFF_DECODE'),
])
def test_dem_geotiff_decoder_failure_is_explicit(tmp_path,monkeypatch,decoder_error,code):
    import tifffile
    path = tmp_path/'dem.tif'
    keys = (1,1,0,3,1024,0,1,2,1025,0,1,1,2048,0,1,4326)
    tifffile.imwrite(path,np.arange(12,dtype=np.float32).reshape(3,4),
        photometric='minisblack',metadata=None,extratags=[
            (33550,'d',3,(1.,1.,0.),False),
            (33922,'d',6,(0.,0.,0.,20.,46.,0.),False),
            (34735,'H',len(keys),keys,False)])
    actual = RegularDEM.load(path,height_reference='ELLIPSOIDAL_H')
    assert actual.sample(44.5,21.5) == 5.
    def failed_decode(*args,**kwargs):
        raise decoder_error
    monkeypatch.setattr(tifffile.TiffPage,'asarray',failed_decode)
    with pytest.raises(ProcessingError,match=code):
        RegularDEM.load(path,height_reference='ELLIPSOIDAL_H')
