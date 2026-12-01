from datetime import date
from pathlib import Path

import h5py
import numpy as np
import pytest
from scipy.io import savemat

from psinsar.model import InputError, topo_sensitivity
from psinsar.stamps import read_stamps_patch


def _matnum(day):
    return date.fromisoformat(day).toordinal() + 366


def _write_mat(path, values, version):
    if version == "v5":
        savemat(path, values, do_compression=True, oned_as="column")
        return
    with h5py.File(path, "w", userblock_size=512) as f:
        for key, value in values.items():
            a = np.asarray(value)
            if a.ndim == 0:
                a = a.reshape(1, 1)
            elif a.ndim == 1:
                a = a.reshape(-1, 1)
            if a.dtype.kind in "US":
                text = str(a.ravel()[0])
                a = np.array([ord(c) for c in text], dtype=np.uint16).reshape(1, -1)
                kind = "char"
            else:
                kind = "single" if a.dtype in (np.float32, np.complex64) else "double"
            if a.dtype.kind == "c":
                b = np.empty(a.shape, dtype=[("real", "<f8"), ("imag", "<f8")])
                b["real"], b["imag"] = a.real, a.imag
                a = b
            ds = f.create_dataset(key, data=a.T)
            ds.attrs["MATLAB_class"] = np.bytes_(kind)
    with open(path, "r+b") as file:
        header = b"MATLAB 7.3 MAT-file, Platform: test, Created by psinsar tests HDF5 schema 1.00 ."
        file.write(header.ljust(116, b" ") + bytes(8) + b"\x00\x02IM")


def _fixture(root: Path, version="v5", *, phase_reference=True, incidence=True,
             mean_incidence=False, processor="isce", stage=1, missing_reference_day=False):
    root.mkdir(exist_ok=True)
    n = 12
    source_days = np.array(["2024-02-18", "2024-01-13", "2024-03-01", "2024-01-01", "2024-02-06", "2024-01-25"])
    reference = 1
    bperp = np.array([35., 0., -47., 81., 15., -20.])
    x, y = np.meshgrid(np.arange(4) * 100., np.arange(3) * 100.)
    xy = np.column_stack([x.ravel(), y.ravel()])
    ids = np.arange(n) + 1000
    dates = np.array([_matnum(v) for v in source_days])
    lambda_m = 0.05546576
    ranges = np.repeat(820_000., n)
    inc = np.linspace(0.5, 0.55, n)
    baseline = np.broadcast_to(bperp, (n, len(bperp))).copy()
    sensitivity = topo_sensitivity(baseline, ranges, inc, lambda_m)
    truth_phase = 0.002 * xy[:, 0, None] * (dates - dates[reference])[None, :] / 12 + sensitivity * 3.
    ph = np.exp(1j * truth_phase)
    ps = dict(xy=np.column_stack([np.arange(n) + 1, xy]), ij=np.column_stack([ids, np.arange(n), np.arange(n) + 12]),
              lonlat=np.column_stack([11. + x.ravel()/1e5, 44. + y.ravel()/1e5]),
              day=dates[:, None], master_ix=reference+1, master_day=dates[reference],
              n_ps=n, mean_range=820_000., bperp=bperp[:, None])
    if mean_incidence:
        ps["mean_incidence"] = 0.525
    if missing_reference_day:
        ps["day"] = np.delete(dates, reference)[:, None]
    _write_mat(root / f"ps{stage}.mat", ps, version)
    _write_mat(root / f"ph{stage}.mat", {"ph": ph if phase_reference else np.delete(ph, reference, axis=1)}, version)
    _write_mat(root / f"bp{stage}.mat", {"bperp_mat": np.delete(baseline, reference, axis=1)}, version)
    _write_mat(root / f"da{stage}.mat", {"D_A": np.linspace(.1, .35, n)[:, None]}, version)
    _write_mat(root / "parms.mat", {"lambda": lambda_m, "insar_processor": processor}, version)
    if incidence:
        _write_mat(root / f"inc{stage}.mat", {"inc": inc[:, None]}, version)
    return {"xy": xy, "ids": ids, "dates": source_days, "ref": reference, "phase": np.angle(ph), "sensitivity": sensitivity, "incidence": inc, "version": version}


@pytest.mark.parametrize("version", ["v5", "v7.3"])
def test_imports_and_reorders_matlab_workspaces(tmp_path, version):
    fixture = _fixture(tmp_path, version)
    stack = read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference")
    order = np.argsort(fixture["dates"])
    np.testing.assert_array_equal(stack.point_ids, fixture["ids"])
    np.testing.assert_allclose(stack.phase_rad, fixture["phase"][:, order], atol=1e-7)
    np.testing.assert_allclose(stack.topo_phase_per_m, fixture["sensitivity"][:, order])
    np.testing.assert_array_equal(stack.dates.astype(str), fixture["dates"][order])
    assert stack.reference_epoch == int(np.where(order == fixture["ref"])[0][0])
    assert stack.metadata["source_dates_reordered"]
    assert stack.metadata["geometry"]["range"] == "ps.mean_range_scene_mean_approximation"
    assert stack.amplitude is None


@pytest.mark.parametrize("version", ["v5", "v7.3"])
def test_inserts_reference_phase_when_missing(tmp_path, version):
    fixture = _fixture(tmp_path, version, phase_reference=False)
    stack = read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference")
    np.testing.assert_allclose(stack.phase_rad, fixture["phase"][:, np.argsort(fixture["dates"])], atol=1e-7)
    assert stack.metadata["reference_phase_column_inserted"]
    assert np.all(stack.phase_rad[:, stack.reference_epoch] == 0)
    assert np.all(stack.topo_phase_per_m[:, stack.reference_epoch] == 0)


def test_inserts_reference_date_and_phase_together(tmp_path):
    fixture = _fixture(tmp_path, phase_reference=False, missing_reference_day=True)
    stack = read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference")
    np.testing.assert_array_equal(stack.dates.astype(str), np.sort(fixture["dates"]))
    assert stack.metadata["reference_date_inserted"]


def test_requires_phase_convention_and_normalizes_both_phase_and_geometry(tmp_path):
    _fixture(tmp_path)
    with pytest.raises(TypeError):
        read_stamps_patch(tmp_path)
    forward = read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference")
    backward = read_stamps_patch(tmp_path, phase_convention="reference_minus_secondary")
    np.testing.assert_allclose(backward.phase_rad, -forward.phase_rad)
    np.testing.assert_allclose(backward.topo_phase_per_m, -forward.topo_phase_per_m)


@pytest.mark.parametrize("version", ["v5", "v7.3"])
def test_deterministic_metric_crop_preserves_ids(tmp_path, version):
    fixture = _fixture(tmp_path, version)
    stack = read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference", bounds_xy_m=[50, 0, 300, 200], max_points=4)
    eligible = np.flatnonzero(fixture["xy"][:, 0] >= 50)
    center = np.array([175, 100])
    distances = np.sum((fixture["xy"][eligible] - center)**2, axis=1)
    selected = np.sort(eligible[np.argsort(distances, kind="stable")[:4]])
    np.testing.assert_array_equal(stack.point_ids, fixture["ids"][selected])
    np.testing.assert_allclose(stack.amplitude_dispersion, np.linspace(.1,.35,12)[selected])
    assert stack.shape == (4,6)


def test_look_angle_is_not_silently_incidence(tmp_path):
    fixture = _fixture(tmp_path, incidence=False)
    _write_mat(tmp_path / "la1.mat", {"la": fixture["incidence"][:, None]}, "v5")
    with pytest.raises(InputError, match="look angle"):
        read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference")
    stack = read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference", incidence_rad=fixture["incidence"])
    assert stack.metadata["geometry"]["incidence"] == "explicit_override"


@pytest.mark.parametrize("processor", ["gamma", "snap"])
@pytest.mark.parametrize("version", ["v5", "v7.3"])
def test_gamma_and_snap_la_field_has_proven_incidence_semantics(tmp_path, processor, version):
    fixture = _fixture(tmp_path, version, incidence=False, processor=processor)
    _write_mat(tmp_path / "la1.mat", {"la": fixture["incidence"][:, None]}, version)
    stack = read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference")
    np.testing.assert_allclose(stack.topo_phase_per_m, fixture["sensitivity"][:, np.argsort(fixture["dates"])])
    assert stack.metadata["geometry"]["incidence"] == "la.la_incidence_from_gamma_loader"


def test_missing_geometry_requires_argument(tmp_path):
    fixture = _fixture(tmp_path, incidence=False)
    with pytest.raises(InputError, match="incidence"):
        read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference")
    (tmp_path / "parms.mat").unlink()
    with pytest.raises(InputError, match="wavelength_m"):
        read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference", incidence_rad=.52)
    stack = read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference", incidence_rad=.52, wavelength_m=.055)
    assert stack.wavelength_m == .055


def test_explicit_mean_incidence_is_recorded_as_approximation(tmp_path):
    _fixture(tmp_path, incidence=False, mean_incidence=True)
    stack = read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference")
    assert stack.metadata["geometry"]["incidence"] == "ps.mean_incidence_scene_mean_approximation"


@pytest.mark.parametrize("version", ["v5", "v7.3"])
def test_scalar_source_incidence_is_supported(tmp_path, version):
    _fixture(tmp_path, version)
    _write_mat(tmp_path / "inc1.mat", {"inc": .52}, version)
    stack = read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference", max_points=5)
    assert stack.shape == (5, 6)


def test_missing_amplitude_dispersion_is_not_ifg_magnitude(tmp_path):
    _fixture(tmp_path)
    (tmp_path / "da1.mat").unlink()
    with pytest.raises(InputError, match="IFG magnitude"):
        read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference")


def test_master_index_must_match_date(tmp_path):
    _fixture(tmp_path)
    from scipy.io import loadmat
    data = {key: value for key, value in loadmat(tmp_path / "ps1.mat").items() if not key.startswith("__")}
    data["master_ix"] = 3
    _write_mat(tmp_path / "ps1.mat", data, "v5")
    with pytest.raises(InputError, match="disagree"):
        read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference")


def test_nonzero_reference_phase_is_rejected(tmp_path):
    fixture = _fixture(tmp_path)
    phase = fixture["phase"].copy()
    phase[:, fixture["ref"]] = .3
    _write_mat(tmp_path / "ph1.mat", {"ph": np.exp(1j*phase)}, "v5")
    with pytest.raises(InputError, match="self-interferogram"):
        read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference")


def test_stage_is_explicit(tmp_path):
    _fixture(tmp_path, stage=2)
    with pytest.raises(InputError, match="ps1.mat"):
        read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference")
    stack = read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference", stage=2)
    assert stack.metadata["source_stage"] == 2


def test_stage2_joins_amplitude_dispersion_by_id(tmp_path):
    fixture = _fixture(tmp_path)
    from scipy.io import loadmat
    select = np.array([11, 2, 8, 5])
    for base in ["ps", "ph", "bp", "inc"]:
        data = {key: value for key, value in loadmat(tmp_path / f"{base}1.mat").items() if not key.startswith("__")}
        for key in list(data):
            if np.ndim(data[key]) >= 1 and np.shape(data[key])[0] == 12:
                data[key] = data[key][select]
        if base == "ps":
            data["n_ps"] = len(select)
        _write_mat(tmp_path / f"{base}2.mat", data, "v5")
    stack = read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference", stage=2)
    np.testing.assert_array_equal(stack.point_ids, fixture["ids"][select])
    np.testing.assert_allclose(stack.amplitude_dispersion, np.linspace(.1, .35, 12)[select])
    assert "joined_by" in stack.metadata["amplitude_dispersion_source"]


@pytest.mark.parametrize("options", [{"max_points": 2}, {"max_points": True}, {"stage": 0}, {"bounds_xy_m": [1,1,-1,-1]}])
def test_rejects_invalid_crop_and_stage_options(tmp_path, options):
    _fixture(tmp_path)
    with pytest.raises(InputError):
        read_stamps_patch(tmp_path, phase_convention="secondary_minus_reference", **options)
