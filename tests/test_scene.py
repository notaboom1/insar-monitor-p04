"""Actual synthetic multi-IW processing and geographic stack exchange tests."""
from dataclasses import replace
import json
from pathlib import Path
import shutil

import h5py
import numpy as np
import pytest

from fixtures import DEFAULT_TIME, make_safe, synthetic_orbit
from insar_monitor.processing.ps import build_ps_stack_from_scene_export
from isce2_s1.errors import ProcessingError
from isce2_s1.export import inspect_mintpy_inputs
from isce2_s1.filtering import goldstein_filter
from isce2_s1.geometry import RegularDEM, ecef_to_llh, rdr2geo
from isce2_s1.mosaic import GeoGrid, MosaicConfig
from isce2_s1.pipeline import PairConfig
from isce2_s1.safe import read_safe
from isce2_s1.scene import _filter_mosaic, _unwrap_mosaic, process_scene_pair, process_scene_stack
from psinsar import read_stack


def multi_scenes(tmp_path, phases=(0., .4), *, bursts=2, swaths=("IW1", "IW2", "IW3")):
    """Explicit TEST-ONLY SAFE layout with repeat orbit and controlled biases."""
    products = []
    lines, samples, overlap = 80, 120, 28
    y, x = np.mgrid[:lines, :samples]
    wavelength = 299792458. / 5.405e9
    speed = 7078137. * 2 * np.pi / 6000.
    ks = 2 * speed * np.deg2rad(.979) / wavelength
    kt = ks / (1 - ks / -2300.)
    carrier = np.pi * kt * ((y - lines // 2) * .002)**2
    for epoch, phase in enumerate(phases):
        time = DEFAULT_TIME + epoch * 12 * 86400
        combined = None
        for i, name in enumerate(swaths):
            values = np.asarray([np.exp(1j * (carrier + .04 * (y + b * (lines - overlap))
                + .06 * (x + i * 60) - phase - epoch * (i * .21 + b * .07)))
                for b in range(bursts)], np.complex64)
            safe = make_safe(tmp_path / f"epoch{epoch}-{name}", values, start_time=time,
                swath=name, orbit=synthetic_orbit(time), starting_range=850000. + i * 1200., burst_overlap=overlap)
            if combined is None:
                combined = safe
            else:
                for subdir in ("annotation", "measurement"):
                    shutil.copytree(safe / subdir, combined / subdir, dirs_exist_ok=True)
        products.append(combined)
    dem = RegularDEM(np.linspace(-10, 10, 80), np.linspace(-10, 10, 80), np.zeros((80, 80)))
    corners = []
    for name in swaths:
        swath = read_safe(products[0], swath=name)
        for burst in swath.bursts:
            t = burst.sensing_start + np.array([0, 0, lines - 1, lines - 1]) * burst.azimuth_interval
            r = burst.starting_range + np.array([0, samples - 1, 0, samples - 1]) * burst.range_pixel_spacing
            xyz, valid = rdr2geo(swath.orbit, t, r, dem)
            assert valid.all()
            lat, lon, _ = ecef_to_llh(xyz)
            corners.append((lat, lon))
    lat, lon = np.concatenate([x for x, _ in corners]), np.concatenate([x for _, x in corners])
    grid = GeoGrid(float(lon.min()), float(lat.max()), float(np.ptp(lon) / 139),
                   -float(np.ptp(lat) / 99), 140, 100)
    return products, dem, grid


def config(**kwargs):
    return PairConfig(coregistration="geometry", looks=(2, 3), tile_rows=13,
                      unwrap=True, unwrap_method="quality_guided", **kwargs)


def test_filter_strips_equal_whole_grid_filter_and_do_not_mix_gauges(tmp_path):
    y, x = np.mgrid[:85, :65]
    signal = np.exp(1j * (.07 * x + .09 * y + .25 * np.sin(x))).astype(np.complex64)
    valid = np.ones(signal.shape, np.uint8)
    valid[20:25, 18:21] = 0
    values = {"wrapped": signal, "valid": valid, "phase_component": np.ones(signal.shape, np.uint32)}
    paths = {}
    for name, value in values.items():
        path = tmp_path / (name + ".npy")
        np.save(path, value)
        paths[name] = str(path)
    cfg = PairConfig(filter_alpha=.4, filter_block_size=16, tile_rows=19)
    actual = _filter_mosaic(paths, cfg)
    expected, good = goldstein_filter(signal, valid=valid, alpha=.4, block_size=16)
    np.testing.assert_allclose(np.load(actual["filtered"]), expected, atol=2e-6)
    np.testing.assert_array_equal(np.load(actual["filtered_valid"]), good)
    # Adjacent spatial groups intentionally have unrelated phase gauges. The
    # output for group one must not change if group two's phase is rotated.
    groups = np.ones(signal.shape, np.uint32)
    groups[:, 32:] = 2
    np.save(paths["phase_component"], groups)
    before = np.load(_filter_mosaic(paths, cfg)["filtered"])
    signal[:, 32:] *= np.exp(2.4j)
    np.save(paths["wrapped"], signal)
    after = np.load(_filter_mosaic(paths, cfg)["filtered"])
    np.testing.assert_allclose(before[:, :32], after[:, :32], atol=1e-6)


def test_unwrap_never_connects_adjacent_unknown_spatial_gauges(tmp_path):
    shape = (20, 30)
    phase = np.zeros(shape, np.float32)
    phase[:, 15:] = 2.4
    groups = np.ones(shape, np.uint32)
    groups[:, 15:] = 2
    values = {"wrapped": np.exp(1j * phase), "valid": np.ones(shape, np.uint8),
              "coherence": np.ones(shape, np.float32), "phase_component": groups}
    paths = {}
    for key, value in values.items():
        paths[key] = str(tmp_path / (key + ".npy"))
        np.save(paths[key], value)
    output, record = _unwrap_mosaic(paths, config())
    components = np.load(output["connect_component"])
    assert set(np.unique(components)) == {1, 2}
    assert record["component_count"] == 2
    assert len(record["spatial_components"]) == 2


def test_native_icu_branch_cuts_are_preserved_as_scene_diagnostic(tmp_path):
    from test_icu import native_icu_available
    if not native_icu_available():
        pytest.skip("Build the packaged native ICU before native scene verification")
    y, x = np.mgrid[:64, :72]
    phase = np.arctan2(y - 30.5, x - 34.5)
    values = {"wrapped": np.exp(1j * phase).astype(np.complex64),
              "valid": np.ones(phase.shape, np.uint8), "coherence": np.ones(phase.shape, np.float32),
              "phase_component": np.ones(phase.shape, np.uint32)}
    paths = {}
    for key, value in values.items():
        paths[key] = str(tmp_path / (key + ".npy"))
        np.save(paths[key], value)
    output, record = _unwrap_mosaic(paths, PairConfig(unwrap=True, unwrap_method="icu"))
    cuts = np.load(output["branch_cuts"]).astype(bool)
    components = np.load(output["connect_component"])
    assert cuts.any() and record["residue_count"] == 1
    assert not np.any(cuts & (components > 0))


def test_tiled_scene_unwrap_exceeds_single_tile_limit_and_cleans_temporary_files(tmp_path):
    from test_icu import native_icu_available
    if not native_icu_available():
        pytest.skip("Build the packaged native ICU before native scene verification")
    y, x = np.mgrid[:120, :144]
    truth = .07 * y + .12 * x
    groups = np.ones(truth.shape, np.uint32)
    groups[:, 72:] = 2
    truth[:, 72:] += 2.2
    values = {"wrapped": np.exp(1j * truth).astype(np.complex64),
              "valid": np.ones(truth.shape, np.uint8), "coherence": np.ones(truth.shape, np.float32),
              "phase_component": groups}
    paths = {}
    for key, value in values.items():
        paths[key] = str(tmp_path / (key + ".npy"))
        np.save(paths[key], value)
    options = PairConfig(unwrap=True, unwrap_method="icu_tiled", max_unwrap_pixels=4096,
                        unwrap_tile_shape=(64, 64), unwrap_overlap=8, unwrap_minimum_overlap_samples=16)
    output, record = _unwrap_mosaic(paths, options)
    phase = np.load(output["unwrapped"])
    labels = np.load(output["connect_component"])
    assert phase.dtype == np.float64 and record["component_count"] == 2
    for group in (1, 2):
        good = (groups == group) & (labels > 0)
        assert good.sum() > 4000
        error = phase[good] - truth[good]
        error -= np.median(error)
        assert np.max(np.abs(error)) < 2e-5
    assert not np.any(np.load(output["branch_cuts"]).astype(bool) & (labels > 0))
    assert not list(tmp_path.glob("_unwrap_input_*"))
    assert not list(tmp_path.glob("_icu_group_*"))


def test_three_swath_two_burst_scene_is_one_real_geographic_product(tmp_path):
    safes, dem, grid = multi_scenes(tmp_path)
    result = process_scene_pair(safes[0], safes[1], dem, tmp_path / "scene", grid=grid,
        config=config(filter_alpha=.2, filter_block_size=16), mosaic_config=MosaicConfig(minimum_overlap_samples=24))
    assert result["status"] == "COMPLETED" and result["scientific_acceptance"] is False
    assert set(result["subswaths"]) == {"IW1", "IW2", "IW3"}
    assert all(s["burst_count"] == 2 for s in result["subswaths"].values())
    combined = result["mosaic"]
    assert len(combined["layers"]) == 6 and combined["calibration"]["global_phase_connected"]
    phase = np.load(combined["paths"]["unwrapped"])
    components = np.load(combined["paths"]["connect_component"])
    good = components > 0
    assert good.mean() > .3
    assert np.quantile(np.abs(phase[good] - .4), .95) < .006
    assert np.count_nonzero(np.load(combined["paths"]["source_count"]) >= 2) > 1000
    assert all(len(v["sha256"]) == 64 for v in result["artifacts"].values())
    for name in result["subswaths"]:
        child = json.loads((tmp_path / "scene" / "subswaths" / name / "manifest.json").read_text())
        assert child["config"]["unwrap"] is False and child["config"]["filter_alpha"] is None


@pytest.mark.parametrize("mapped", [False, True])
def test_scene_stack_joint_ties_and_single_hdf5_with_geographic_attributes(tmp_path, mapped):
    safes, dem, grid = multi_scenes(tmp_path, phases=(0., .4, .9), bursts=1)
    acquisitions = ({name: [{"safe": tmp_path / f"epoch{i}-{name}" / safes[i].name} for i in range(len(safes))]
                     for name in ("IW1", "IW2", "IW3")} if mapped else [{"safe": path} for path in safes])
    result = process_scene_stack(acquisitions, dem, tmp_path / "stack", grid=grid,
        reference_date="20240113", config=config(),
        mosaic_config=MosaicConfig(minimum_overlap_samples=24), export_mintpy=True)
    assert result["status"] == "COMPLETED"
    assert len(result["mosaics"]) == 3
    assert result["phase_calibration"]["global_phase_connected"]
    assert len(result["temporal_closure"]["cycles"]) == 1
    closure_paths = result["temporal_closure"]["cycles"][0]["paths"]
    closure_valid = np.load(closure_paths["valid"]).astype(bool)
    assert closure_valid.any()
    assert np.quantile(np.abs(np.load(closure_paths["closure"])[closure_valid]), .95) < .003
    bundle = tmp_path / "stack" / "inputs"
    assert inspect_mintpy_inputs(bundle)["schema_valid"]
    with h5py.File(bundle / "ifgramStack.h5", "r") as handle:
        phase = handle["unwrapPhase"][:]
        labels = handle["connectComponent"][:]
        means = [float(np.median(p[c > 0])) for p, c in zip(phase, labels)]
        np.testing.assert_allclose(means, [.4, .9, .5], atol=.006)
        valid = (labels > 0).all(axis=0)
        closure = phase[0] + phase[2] - phase[1]
        assert np.quantile(np.abs(closure[valid]), .95) < .003
        assert handle.attrs["CRS"] == "EPSG:4326"
        assert handle.attrs["X_FIRST"] == grid.west
        assert handle.attrs["Y_STEP"] == grid.y_step
        assert handle.attrs["REFERENCE_DATE"] == "20240113"
    assert result["exports"]["ifgramStack"] == str(bundle / "ifgramStack.h5")
    with h5py.File(bundle / "geometryRadar.h5", "r") as handle:
        assert handle["shadowMask"].dtype.kind == "b"
        assert handle["layoverMask"].dtype.kind == "b"
        assert "visibilityUnknown" in handle
    report = json.loads((tmp_path / "stack" / "acceptance.json").read_text())
    assert report["scientific_acceptance"] is False
    assert any(reason["code"] == "QUALIFICATION_POLICY_MISSING" for reason in report["reasons"])


def test_four_epoch_scene_exports_a_validated_ps_stack_input_from_real_slcs(tmp_path):
    safes, dem, grid = multi_scenes(tmp_path, phases=(0., .1, .2, .3), bursts=1, swaths=("IW1",))
    dates = ["20240101", "20240113", "20240125", "20240206"]
    reference = dates[1]
    pairs = [(min(reference, date), max(reference, date)) for date in dates if date != reference]
    result = process_scene_stack([{"safe": path} for path in safes], dem, tmp_path / "ps-scene",
        grid=grid, swaths=("IW1",), reference_date=reference, pairs=pairs, config=config(),
        mosaic_config=MosaicConfig(minimum_overlap_samples=24), export_mintpy=True,
        export_ps_candidates=True)
    assert result["status"] == "COMPLETED"
    assert result["scientific_acceptance"] is False
    assert {tuple(pair) for pair in result["pairs"]} == set(pairs)
    prepared = build_ps_stack_from_scene_export(result["exports"], tmp_path / "ps-stack")
    stack = read_stack(prepared["stack_path"])
    assert prepared["status"] == "PREPARED"
    assert stack.shape[1] == 4 and stack.shape[0] >= 3
    assert stack.reference_epoch == 1
    assert stack.metadata["scientific_status"] == "NOT_INDEPENDENTLY_VALIDATED"
    np.testing.assert_allclose(stack.amplitude_dispersion, 0.0, atol=1e-6)


def test_missing_requested_subswath_and_reverse_pair_rejected_before_processing(tmp_path):
    safes, dem, grid = multi_scenes(tmp_path, swaths=("IW1",), bursts=1)
    with pytest.raises(ProcessingError, match="ANNOTATION_SELECTION"):
        process_scene_pair(safes[0], safes[1], dem, tmp_path / "missing", grid=grid, config=config())
    assert not (tmp_path / "missing").exists()
    with pytest.raises(ProcessingError, match="SCENE_PAIR_ORDER"):
        process_scene_pair(safes[1], safes[0], dem, tmp_path / "reverse", grid=grid,
                           swaths=("IW1",), config=config())
    assert not (tmp_path / "reverse").exists()


def test_hdf5_requires_unwrapping_before_expensive_processing(tmp_path):
    with pytest.raises(ProcessingError, match="UNWRAPPING_REQUIRED"):
        process_scene_stack([{"safe": "a"}, {"safe": "b"}], None, tmp_path / "no-output",
            grid=GeoGrid(0., 1., .1, -.1, 10, 10), config=PairConfig(unwrap=False), export_mintpy=True)
    assert not (tmp_path / "no-output").exists()
