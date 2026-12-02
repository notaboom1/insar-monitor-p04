"""Analytic correction contracts. Synthetic values exist only in these tests."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import socket

import numpy as np
import pytest

from insar_monitor.processing import native_sbas_corrections as c

h5py = pytest.importorskip("h5py")
DATES = ("2020-01-01", "2020-01-02", "2020-01-03")
PAIRS = np.array([[0, 1], [0, 2], [1, 2]])
INCIDENCE = np.array([[-1., 1., 0.], [-1., 0., 1.], [0., -1., 1.]])
TARGET = "a" * 64
SOURCE = "b" * 64


def make_stack(tmp_path, *, values=None, valid=None, variance=None, uncertainty="unknown",
               domain="epoch", reference=None, filename="correction.h5", effect_id="troposphere-total", **kw):
    if values is None:
        values = np.arange(18, dtype=float).reshape(3, 2, 3) ** 2 / 100
    if valid is None:
        valid = np.ones(values.shape, dtype=bool)
    grid = c.correction_grid_id(TARGET, (3, *values.shape[1:]))
    path = c.create_correction_stack(tmp_path / filename, values, valid, dates=DATES,
        domain=domain, pairs=PAIRS, target_stack_sha256=TARGET, kind="troposphere",
        effect_id=effect_id, source_sha256=SOURCE, model="explicit_test_only_model", grid_id=grid,
        uncertainty=uncertainty, variance_m2=variance, time_basis="UTC_DATE",
        spatial_reference_pixel=reference, **kw)
    return path, values, valid


def reader(path, **kwargs):
    args = dict(dates=DATES, pairs=PAIRS, shape=(3, 2, 3), target_stack_sha256=TARGET,
                grid_id=c.correction_grid_id(TARGET, (3, 2, 3)))
    args.update(kwargs)
    return c.CorrectionReader(path, **args)


def test_epoch_corrections_apply_one_spatial_and_one_temporal_contrast(tmp_path):
    path, values, _ = make_stack(tmp_path)
    source = values.copy()
    expected = np.einsum("mn,nyx->myx", INCIDENCE, values - values[:, :1, :1])
    with reader(path) as r:
        whole = r.read_tile(0, 2, (0, 0))
        left = r.read_window(0, 2, 0, 1, (0, 0))
        right = r.read_window(0, 2, 1, 3, (0, 0))
        assert r.metadata["source_sha256"] == SOURCE
        assert r.metadata["correction_id"] == hashlib.sha256(path.read_bytes()).hexdigest()
    np.testing.assert_allclose(whole["correction_ifg_m"], expected)
    np.testing.assert_allclose(np.concatenate((left["correction_ifg_m"], right["correction_ifg_m"]), axis=2), expected)
    assert whole["covariance_m2"] is None
    assert whole["valid"].all()
    assert not whole["correction_ifg_m"].flags.writeable
    np.testing.assert_array_equal(values, source)


def test_shared_epoch_and_reference_covariance_retains_off_diagonal(tmp_path):
    variance = (np.arange(18).reshape(3, 2, 3) + 1) * 1e-6
    path, _, _ = make_stack(tmp_path, variance=variance, uncertainty="independent_external_variance")
    with reader(path) as r:
        tile = r.read_window(0, 2, 0, 3, (0, 0))
    cov = tile["covariance_m2"]
    for y in range(2):
        for x in range(3):
            epoch_var = variance[:, y, x] + variance[:, 0, 0] if (y, x) != (0, 0) else np.zeros(3)
            expected = INCIDENCE @ np.diag(epoch_var) @ INCIDENCE.T
            np.testing.assert_allclose(cov[y, x], expected, atol=1e-20)
    assert cov[1, 1, 0, 1] > 0
    assert cov[1, 1, 0, 2] < 0
    assert np.linalg.matrix_rank(cov[1, 1]) == 2
    np.testing.assert_array_equal(cov[0, 0], 0)
    assert "cross_pixel" in tile["covariance_scope"]


def test_ifgram_correction_and_pre_referenced_field_are_not_zeroed_twice(tmp_path):
    raw = np.arange(18, dtype=float).reshape(3, 2, 3) / 10
    pre = raw - raw[:, 1:2, 2:3]
    variance = np.ones_like(pre) * 0.02
    variance[:, 1, 2] = 0
    path, _, _ = make_stack(tmp_path, values=pre, variance=variance,
        domain="ifgram", reference=(1, 2), uncertainty="independent_external_variance")
    with reader(path) as r:
        tile = r.read_tile(0, 2, (1, 2))
        with pytest.raises(c.CorrectionError, match="CORRECTION_REFERENCE_MISMATCH"):
            r.read_tile(0, 2, (0, 0))
    np.testing.assert_array_equal(tile["correction_ifg_m"], pre)
    np.testing.assert_allclose(tile["covariance_m2"][0, 0], np.eye(3) * 0.02)
    np.testing.assert_array_equal(tile["covariance_m2"][1, 2], 0)


def test_missing_reference_epoch_invalidates_only_incident_edges(tmp_path):
    mask = np.ones((3, 2, 3), dtype=bool)
    mask[1, 0, 0] = False
    path, _, _ = make_stack(tmp_path, valid=mask)
    with reader(path) as r:
        tile = r.read_tile(0, 2, (0, 0))
    assert not tile["valid"][[0, 2]].any()
    assert tile["valid"][1].all()
    assert np.isnan(tile["correction_ifg_m"][[0, 2]]).all()


def test_temporal_gauge_cancels_in_edges_but_cannot_fake_independent_epoch_errors(tmp_path):
    absolute = np.arange(18,dtype=float).reshape(3,2,3)**2/100
    referenced = absolute-absolute[:1]
    path,_,_ = make_stack(tmp_path,values=referenced,temporal_reference_epoch=DATES[0])
    with reader(path) as r:
        actual = r.read_tile(0,2,(0,0))["correction_ifg_m"]
        assert r.metadata["temporal_reference_epoch"] == DATES[0]
    expected = np.einsum("mn,nyx->myx",INCIDENCE,absolute-absolute[:,:1,:1])
    np.testing.assert_allclose(actual,expected,atol=1e-15)
    with pytest.raises(c.CorrectionError,match="CORRECTION_TEMPORAL_COVARIANCE_REQUIRED"):
        make_stack(tmp_path,values=referenced,filename="bad.h5",temporal_reference_epoch=DATES[0],
            uncertainty="independent_external_variance",variance=np.ones_like(referenced))


def test_total_weather_correction_overlaps_wet_or_a_second_named_model():
    c.validate_correction_effects([{"kind":"troposphere","effect_id":"troposphere-dry"},
                                  {"kind":"troposphere","effect_id":"troposphere-wet"}])
    for extra in ("troposphere-wet","another_ERA5_model"):
        with pytest.raises(c.CorrectionError,match="CORRECTION_EFFECT_OVERLAP"):
            c.validate_correction_effects([{"kind":"troposphere","effect_id":"troposphere-total"},
                                          {"kind":"troposphere","effect_id":extra}])


@pytest.mark.parametrize("replacement", [{"target_stack_sha256": "c" * 64},
    {"grid_id": "wrong-grid"}, {"dates": ("2019-01-01", *DATES[1:])},
    {"pairs": PAIRS[[2, 1, 0]]}, {"shape": (3, 2, 4)}])
def test_mismatched_target_cannot_reuse_correction(tmp_path, replacement):
    path, _, _ = make_stack(tmp_path)
    with pytest.raises(c.CorrectionError):
        with reader(path, **replacement):
            pass


def test_correction_application_preserves_input_and_rejects_duplicate_effect(tmp_path):
    path, _, _ = make_stack(tmp_path)
    other, _, _ = make_stack(tmp_path, filename="other.h5", provenance={"different_model": True})
    original = np.ones((3, 2, 3))
    mask = np.ones(original.shape, dtype=bool)
    with reader(path) as r, reader(other) as q:
        a, b = r.read_tile(0, 2, (0, 0)), q.read_tile(0, 2, (0, 0))
    result, valid, ledger = c.apply_corrections_tile(original, mask, [a], applied_ids={})
    np.testing.assert_allclose(result, original - a["correction_ifg_m"])
    np.testing.assert_array_equal(original, 1)
    assert valid.all()
    assert ledger == {a["correction_id"]: a["effect_id"]}
    for fields, previous in (([a, a], {}), ([a, b], {}), ([a], ledger)):
        with pytest.raises(c.CorrectionError, match="CORRECTION_ALREADY_APPLIED"):
            c.apply_corrections_tile(original, mask, fields, applied_ids=previous)


def test_changed_file_and_unsafe_hdf5_links_are_rejected(tmp_path):
    path, _, _ = make_stack(tmp_path)
    with reader(path) as r:
        # Change the file identity portably while the HDF5 reader is open.
        # Windows does not permit replacing an open HDF5 file.
        identity = path.stat()
        os.utime(path, ns=(identity.st_atime_ns, identity.st_mtime_ns + 2_000_000_000))
        with pytest.raises(c._io.NativeSBASIOError, match="INPUT_CHANGED"):
            r.read_tile(0, 1, (0, 0))
    with h5py.File(path, "r+") as out:
        del out["correction"]
        out["correction"] = h5py.ExternalLink("outside.h5", "/values")
    with pytest.raises(c._io.NativeSBASIOError, match="UNSAFE_HDF5_LINK"):
        with reader(path):
            pass


def test_window_budget_fails_before_dense_covariance_allocation(tmp_path):
    path, _, _ = make_stack(tmp_path)
    with pytest.raises(c._io.NativeSBASIOError, match="(?:CHUNK|TILE)_BYTE_LIMIT"):
        with reader(path, max_tile_bytes=1) as r:
            r.read_window(0, 1, 0, 1, (0, 0))


@pytest.mark.parametrize("overrides", [{"kind": []}, {"uncertainty": []}, {"source_sha256": "wrong"},
    {"variance_m2": np.ones((3, 1, 1))}, {"spatial_reference_pixel": (0, 0)}, {"valid": None}])
def test_writer_rejects_invalid_declarations_without_raw_typeerror(tmp_path, overrides):
    arguments = dict(path=tmp_path / "x.h5", values_m=np.ones((3, 1, 1)), valid=np.ones((3, 1, 1), bool),
        dates=DATES, domain="epoch", pairs=PAIRS, target_stack_sha256=TARGET, kind="troposphere",
        effect_id="troposphere-total", source_sha256=SOURCE, model="test", grid_id="test-grid",
        uncertainty="unknown", time_basis="UTC_DATE")
    arguments.update(overrides)
    with pytest.raises(c._io.NativeSBASIOError):
        c.create_correction_stack(**arguments)


def test_zenith_sign_secant_and_variance_are_physical():
    z = np.array([2., 3., np.nan])
    r = c.zenith_delay_to_los(z, np.array([0., np.pi/3, 0.]), valid=np.array([True, True, False]),
                             variance_m2=np.array([.04, .09, .1]))
    np.testing.assert_allclose(r.values_m[:2], [-2., -6.])
    np.testing.assert_allclose(r.variance_m2[:2], [.04, .36])
    assert np.isnan(r.values_m[2])
    assert r.diagnostics["weather_field_generated"] is False
    with pytest.raises(c.CorrectionError, match="CORRECTION_GEOMETRY_INVALID"):
        c.zenith_delay_to_los([2.], [np.pi/2], valid=np.array([True]))


def test_split_spectrum_removes_dispersive_term_with_correlated_noise():
    fl, fh, f0 = 1.2e9, 1.3e9, 1.25e9
    nondispersive = np.array([2e-9, -3e-9])
    dispersive = np.array([4e9, -2e9])
    low = nondispersive * fl + dispersive / fl
    high = nondispersive * fh + dispersive / fh
    cov = np.array([[.04, .01], [.01, .09]])
    r = c.split_spectrum_ionosphere(low, high, low_frequency_hz=fl, high_frequency_hz=fh,
        center_frequency_hz=f0, valid=np.ones(2, bool), phase_convention="isce-reference-times-conjugate-secondary",
        ambiguity_status="common_unwrapped_cycles_verified", max_amplification=100, phase_covariance_rad2=cov)
    expected = -299792458 / (4*np.pi*f0) * dispersive / f0
    np.testing.assert_allclose(r.values_m, expected, atol=1e-14)
    # Independent algebra in physical frequencies, including C_low,high.
    coeff = np.array([fl*fh*fh, -fl*fh*fl]) / (f0*(fh*fh-fl*fl)) * -299792458/(4*np.pi*f0)
    np.testing.assert_allclose(r.variance_m2, coeff @ cov @ coeff)
    assert r.diagnostics["uncertainty"] == "estimated_from_observations"


@pytest.mark.parametrize("change", [{"low_frequency_hz":1.25e9}, {"max_amplification":1.},
    {"ambiguity_status":"unverified"}, {"phase_convention":"unknown"},
    {"phase_covariance_rad2": [[1, 2], [2, 1]]}, {"low_frequency_hz": True}])
def test_split_spectrum_cannot_bypass_frequency_cycle_or_covariance_checks(change):
    kw = dict(low_frequency_hz=1.2e9, high_frequency_hz=1.3e9, center_frequency_hz=1.25e9,
        valid=np.ones(1, bool), phase_convention="isce-reference-times-conjugate-secondary",
        ambiguity_status="common_unwrapped_cycles_verified", max_amplification=100)
    kw.update(change)
    with pytest.raises(c.CorrectionError):
        c.split_spectrum_ionosphere([1.], [2.], **kw)


def dem_problem():
    pairs = np.array([[0, 1], [0, 2], [0, 3], [0, 4], [0, 5], [1, 3], [2, 4], [3, 5], [1, 4], [2, 5]])
    baseline = np.array([-50., 20., 10., -20., 45., 5.])
    time = np.array([0., .5, 1., 2., 3., 5.])
    geometric = (baseline[pairs[:, 1]] - baseline[pairs[:, 0]]) / 800_000 / np.sin(.6)
    dt = time[pairs[:, 1]] - time[pairs[:, 0]]
    design = np.column_stack((geometric, dt))
    data = design @ np.array([15., .003])
    cov = .0001**2 * (np.eye(len(data)) + .2*np.ones((len(data),len(data))))
    return pairs, baseline, time, design, data, cov


def test_dem_joint_fit_preserves_deformation_and_propagates_same_data_dependence():
    pairs, baseline, time, design, data, cov = dem_problem()
    result = c.estimate_dem_error_ifgrams(data, pairs, baseline, 800_000., .6, time[:, None],
        baseline_convention="g_equals_positive_bperp_over_range_sin_incidence", covariance_m2=cov)
    np.testing.assert_allclose(result.coefficients, [15., .003], atol=1e-12)
    np.testing.assert_allclose(result.corrected_m, design[:, 1]*.003, atol=1e-16)
    inv = np.linalg.inv(cov)
    parameter_cov = np.linalg.inv(design.T @ inv @ design)
    gain = parameter_cov @ design.T @ inv
    transform = np.eye(len(data)) - np.outer(design[:, 0], gain[0])
    expected = transform @ cov @ transform.T
    np.testing.assert_allclose(result.parameter_covariance, parameter_cov, rtol=1e-12, atol=1e-20)
    np.testing.assert_allclose(result.corrected_covariance_m2, expected, rtol=1e-12, atol=1e-22)
    assert result.diagnostics["scientific_validation"] is False
    assert result.diagnostics["baseline_correlated_deformation_can_bias_estimate"] is True
    assert not result.corrected_m.flags.writeable


def test_dem_diagonal_and_full_covariance_are_equivalent():
    pairs, baseline, time, _, data, _ = dem_problem()
    variance = np.linspace(1e-8, 2e-8, len(data))
    args = (data, pairs, baseline, 800_000., .6, time[:, None])
    kw = dict(baseline_convention="g_equals_positive_bperp_over_range_sin_incidence")
    a = c.estimate_dem_error_ifgrams(*args, **kw, covariance_m2=variance)
    b = c.estimate_dem_error_ifgrams(*args, **kw, covariance_m2=np.diag(variance))
    np.testing.assert_allclose(a.parameter_covariance, b.parameter_covariance)
    np.testing.assert_allclose(a.corrected_covariance_m2, b.corrected_covariance_m2, atol=1e-22)


def test_dem_cannot_separate_baseline_that_is_collinear_with_deformation():
    pairs, _, time, _, data, _ = dem_problem()
    with pytest.raises(c.CorrectionError, match="CORRECTION_FIT_RANK_DEFICIENT"):
        c.estimate_dem_error_ifgrams(data, pairs, time*100, 800_000., .6, time[:, None],
            baseline_convention="g_equals_positive_bperp_over_range_sin_incidence")


def test_dem_masked_missing_data_does_not_become_zero():
    pairs, baseline, time, _, data, _ = dem_problem()
    valid = np.ones(len(data), bool)
    valid[0] = False
    data[0] = np.nan
    result = c.estimate_dem_error_ifgrams(data, pairs, baseline, 800_000., .6, time[:, None], valid=valid,
        baseline_convention="g_equals_positive_bperp_over_range_sin_incidence")
    np.testing.assert_allclose(result.coefficients, [15., .003], atol=1e-12)
    assert np.isnan(result.corrected_m[0])
    assert result.parameter_covariance is None


def test_orbital_fit_uses_only_predeclared_stable_controls_and_preserves_datum():
    yy, xx = np.mgrid[0:5, 0:6]
    x, y = xx*100., yy*150.
    plane = .01*x-.03*y+2.
    source = plane.copy()
    source[2, 3] += .12
    stable = np.ones(plane.shape, bool)
    stable[2, 3] = False
    r = c.estimate_orbital_ramp(source, x, y, stable_mask=stable,
        stable_mask_source_sha256=SOURCE, reference_pixel=(0, 0))
    expected = np.full(plane.shape, 2.)
    expected[2, 3] += .12
    np.testing.assert_allclose(r.corrected_m, expected, atol=1e-13)
    assert r.corrected_m[0, 0] == source[0, 0]
    assert r.parameter_covariance is None
    assert r.diagnostics["physical_orbit_error_identified"] is False


def test_orbital_rank_deficient_stable_mask_fails():
    y, x = np.mgrid[0:5, 0:5]
    stable = np.eye(5, dtype=bool)
    with pytest.raises(c.CorrectionError, match="CORRECTION_FIT_RANK_DEFICIENT"):
        c.estimate_orbital_ramp(np.ones((5,5)), x, y, stable_mask=stable,
            stable_mask_source_sha256=SOURCE, reference_pixel=(0,0))


def test_orbital_cannot_pick_reference_outside_declared_stable_support():
    y, x = np.mgrid[0:5, 0:5]
    stable = np.ones((5,5), bool)
    stable[0,0] = False
    with pytest.raises(c.CorrectionError, match="CORRECTION_RAMP_REFERENCE"):
        c.estimate_orbital_ramp(np.ones((5,5)), x, y, stable_mask=stable,
            stable_mask_source_sha256=SOURCE, reference_pixel=(0,0))


def test_dense_gls_budget_is_checked_before_covariance_copy_or_factor(monkeypatch):
    y,x = np.mgrid[0:40,0:50]
    source = np.broadcast_to(np.array(1.),(2000,2000))
    def no_factor(*args,**kwargs):
        raise AssertionError("covariance validation must not run after failed aggregate preflight")
    monkeypatch.setattr(c._io,"_covariance",no_factor)
    with pytest.raises(c.CorrectionError,match="CORRECTION_FIT_BYTE_LIMIT"):
        c.estimate_orbital_ramp(np.zeros(x.shape),x,y,stable_mask=np.ones(x.shape,bool),
            stable_mask_source_sha256=SOURCE,reference_pixel=(0,0),control_covariance_m2=source)


def test_tide_backend_is_offline_uses_horizontal_components_and_true_instants(monkeypatch):
    pytest.importorskip("pyTMD")
    import timescale.time
    def network_forbidden(*args, **kwargs):
        raise AssertionError("tide adapter must not download or refresh time data")
    monkeypatch.setattr(socket, "create_connection", network_forbidden)
    for name in ("get_leap_seconds", "update_leap_seconds", "interpolate_delta_time"):
        monkeypatch.setattr(timescale.time, name, network_forbidden)
    dates = ("2015-01-01T00:00:00Z", "2015-01-01T12:00:00Z")
    # At a common station, three pixels request E, N and U separately.
    lon = np.full((1,3), 10.)
    lat = np.full((1,3), 45.)
    height = np.full((1,3), 100.)
    los = np.eye(3)[None, :, :]
    r = c.solid_earth_tide_los(dates, lon, lat, height, los,
        tt_minus_ut1_seconds=[67.64,67.64], ut1_minus_utc_seconds=[0.,0.], time_source_sha256=SOURCE, tide_system="tide_free",
        sun_ecef_m=np.tile([137859926952.015,54228127881.435,23509422341.696], (2,1)),
        moon_ecef_m=np.tile([-179996231.920342,-312468450.131567,-169288918.592160], (2,1)),
        ephemeris_source_sha256=SOURCE)
    assert r.values_m.shape == (2,1,3)
    assert np.isfinite(r.values_m).all()
    assert np.all(np.abs(r.values_m) < 1)
    assert np.max(np.abs(r.values_m[:,0,:2])) > .005
    assert np.max(np.abs(r.values_m[0]-r.values_m[1])) > 1e-5
    assert r.variance_m2 is None
    assert r.diagnostics["backend_version"] == "3.1.0"
    assert r.diagnostics["scientific_validation"] is False


@pytest.mark.parametrize("dates", [DATES[:2], ["2015-01-01T00:00:00", "2015-01-02T00:00:00"],
    ["2015-01-01T00:00:00+02:00", "2015-01-02T00:00:00+02:00"]])
def test_tide_model_never_invents_acquisition_time_from_calendar_date(dates):
    with pytest.raises(c._io.NativeSBASIOError):
        c.solid_earth_tide_los(dates, np.array([10.]), np.array([45.]), np.array([100.]),
            np.array([[0.,0.,1.]]), tt_minus_ut1_seconds=[67.64,67.64], ut1_minus_utc_seconds=[0.,0.],
            time_source_sha256=SOURCE, tide_system="tide_free")


def test_tide_adapter_against_published_iers_ecef_reference_case():
    """One independent numerical reference, not a global tide accuracy claim.

    IERS DEHANTTIDEINEL.F reference case, reproduced by CNES:
    https://patrius.cnes.fr/index.php/User_Manual_4.0_Environment_Models
    The pyTMD formulation has a ~0.035 mm difference from this older IERS vector.
    """
    pytest.importorskip("pyTMD")
    pyproj = pytest.importorskip("pyproj")
    station = np.array([4075578.385, 931852.890, 4801570.154])
    sun = np.array([137859926952.015, 54228127881.4350, 23509422341.6960])
    moon = np.array([-179996231.920342, -312468450.131567, -169288918.592160])
    expected = np.array([.07700420357108125891, .06304056321824967613, .05516568152597246810])
    lon, lat, height = pyproj.Transformer.from_crs(4978, 4979, always_xy=True).transform(*station)
    lam, phi = np.deg2rad([lon,lat])
    east = np.array([-np.sin(lam), np.cos(lam), 0])
    north = np.array([-np.sin(phi)*np.cos(lam), -np.sin(phi)*np.sin(lam), np.cos(phi)])
    up = np.array([np.cos(phi)*np.cos(lam), np.cos(phi)*np.sin(lam), np.sin(phi)])
    # Three co-located test pixels project onto the three original ECEF axes.
    enu_axes = np.column_stack((east,north,up))[None,:,:]
    dates = ("2009-04-13T00:00:00Z", "2009-04-13T00:00:00.000001Z")
    result = c.solid_earth_tide_los(dates, np.full((1,3),lon), np.full((1,3),lat),
        np.full((1,3),height), enu_axes, tt_minus_ut1_seconds=[66.184,66.184], ut1_minus_utc_seconds=[0.,0.],
        time_source_sha256=SOURCE, tide_system="tide_free", ephemerides="supplied_ecef",
        sun_ecef_m=np.stack((sun,sun)), moon_ecef_m=np.stack((moon,moon)), ephemeris_source_sha256=SOURCE)
    np.testing.assert_allclose(result.values_m[0,0], expected, rtol=0, atol=1e-4)
    assert result.diagnostics["ephemerides"] == "supplied_ecef"


@pytest.mark.skipif(
    not (Path(__file__).parent/'data/native_sbas_corrections/manifest.json').is_file(),
    reason='Optional archived ERA5 correction fixture is not included in this checkout',
)
def test_real_archived_era5_field_uses_frozen_crop_and_exact_reference_arithmetic():
    """Actual precomputed weather correction, not a physical validation claim."""
    directory = Path(__file__).parent / "data" / "native_sbas_corrections"
    manifest_path = directory / "manifest.json"
    assert hashlib.sha256(manifest_path.read_bytes()).hexdigest() == "3ec33d8cd92ecf21ba4125caabc59d99737cb9feb58ea3ca64d240be0d8f4d6a"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    path = directory / manifest["artifact"]
    target_path = (directory / manifest["target_stack"]).resolve()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == manifest["artifact_sha256"]
    assert hashlib.sha256(target_path.read_bytes()).hexdigest() == manifest["target_stack_sha256"]
    with c._io.StackReader(target_path) as target, h5py.File(path) as raw:
        values = raw["correction"][:]
        assert values.shape == (36,32,32)
        assert np.all(values < -3.)
        with c.CorrectionReader(path, dates=target.dates, pairs=target.pairs, shape=target.shape,
                target_stack_sha256=manifest["target_stack_sha256"],
                grid_id=c.correction_grid_id(manifest["target_stack_sha256"], target.shape)) as corrections:
            for y0, y1, x0, x1 in ((0,8,0,17), (8,24,17,32), (24,32,0,32)):
                tile = corrections.read_window(y0,y1,x0,x1,(16,16))
                # An independent four-endpoint expression, preserving the raw values.
                expected = np.stack([(values[j,y0:y1,x0:x1] - values[i,y0:y1,x0:x1])
                    - (values[j,16,16] - values[i,16,16]) for i,j in target.pairs])
                np.testing.assert_array_equal(tile["correction_ifg_m"], expected)
                observations = target.read_window(y0,y1,x0,x1)
                corrected, valid, ledger = c.apply_corrections_tile(observations["displacement_m"],
                    observations["valid"], [tile], applied_ids={})
                np.testing.assert_allclose(corrected, observations["displacement_m"] - expected, atol=0)
                assert valid.all()
                assert tile["covariance_m2"] is None
                assert list(ledger.values()) == ["troposphere-total"]
    assert manifest["scientific_validation"] is False
