"""Synthetic geometry and circular phase tests, never a production oracle."""
from dataclasses import replace
import json
from pathlib import Path

import numpy as np
import pytest

from fixtures import make_safe
from isce2_s1.errors import ProcessingError
from isce2_s1.geometry import RegularDEM, ecef_to_llh, rdr2geo
import isce2_s1.mosaic as mosaic_module
from isce2_s1.mosaic import (GeoGrid, MosaicConfig, RadarLayer, _bilinear,
    measure_overlaps, mosaic_pair, solve_phase_offsets, solve_stack_phase_offsets)
from isce2_s1.safe import read_safe


def circular(value):
    return np.angle(np.exp(1j * value))


def observation(a, b, phase, pair=("20240101", "20240113"), **kwargs):
    return {"first": a, "second": b, "pair": list(pair), "samples": 1000,
        "effective_samples": 1000., "phase_difference_rad": float(circular(phase)),
        "resultant": .999, "formal_sigma_rad": .002, "accepted": True, **kwargs}


def measured(ids, observations, pair=("20240101", "20240113")):
    return {"pair": list(pair), "coverage_pixels": {key: 100 for key in ids}, "observations": observations}


def radar_layers(tmp_path, offsets=(0., .7), *, separated=False):
    swath = read_safe(make_safe(tmp_path / "safe", lines=100, samples=120))
    b = swath.bursts[0]
    dem = RegularDEM(np.linspace(-10, 10, 80), np.linspace(-10, 10, 80), np.zeros((80, 80)))
    layers, corners = [], []
    for i, offset in enumerate(offsets):
        dy, dx = (0, i * (150 if separated else 60))
        burst = replace(b, sensing_start=b.sensing_start + dy * b.azimuth_interval,
                        starting_range=b.starting_range + dx * b.range_pixel_spacing)
        y, x = np.mgrid[:burst.lines, :burst.samples]
        phase = .015 * (y + dy) + .02 * (x + dx) + offset
        directory = tmp_path / ("layer" + str(i))
        directory.mkdir()
        values = {"wrapped": np.exp(1j * phase).astype(np.complex64),
                  "coherence": np.full(phase.shape, .95, np.float32),
                  "valid": np.ones(phase.shape, np.uint8),
                  "bperp": np.full(phase.shape, 12.5, np.float32)}
        for key, value in values.items():
            np.save(directory / (key + ".npy"), value)
        layers.append(RadarLayer("layer" + str(i), burst, swath.orbit, (1, 1),
            {key: str(directory / (key + ".npy")) for key in values},
            ("20240101", "20240113"), "shared-test-reference"))
        t = burst.sensing_start + np.array([0, 0, 99, 99]) * burst.azimuth_interval
        r = burst.starting_range + np.array([0, 119, 0, 119]) * burst.range_pixel_spacing
        xyz, valid = rdr2geo(swath.orbit, t, r, dem)
        assert valid.all()
        lat, lon, _ = ecef_to_llh(xyz)
        corners.append((lat, lon))
    lat = np.concatenate([a for a, _ in corners])
    lon = np.concatenate([a for _, a in corners])
    grid = GeoGrid(float(lon.min()), float(lat.max()), float(np.ptp(lon) / 119),
                   -float(np.ptp(lat) / 99), 120, 100)
    return layers, dem, grid


def test_complex_interpolation_crosses_phase_cut_and_preserves_holes():
    data = np.exp(1j * np.deg2rad([[179., -179.], [179., -179.]]))
    values, valid = _bilinear(data, np.array([.5]), np.array([.5]), np.ones((2, 2), bool))
    assert valid[0] and abs(abs(np.angle(values[0])) - np.pi) < 1e-12
    mask = np.array([[True, False], [True, True]])
    _, valid = _bilinear(data, np.array([.5, 0., -1.]), np.array([.5, 0., 0.]), mask)
    assert valid.tolist() == [False, True, False]


def test_circular_graph_fit_handles_principal_angle_cycles():
    biases = {"a": 0., "b": 2.9, "c": -2.8, "d": 1.6}
    observations = [observation(a, b, biases[a] - biases[b]) for a, b in
                    [("a", "b"), ("b", "c"), ("c", "d"), ("d", "a"), ("a", "c")]]
    fit = solve_phase_offsets(measured(biases, observations))
    for key, bias in biases.items():
        assert abs(circular(fit["offsets_rad"][key] - bias)) < 1e-8
    assert fit["global_phase_connected"]
    assert max(abs(r["residual_rad"]) for r in fit["residuals"]) < 1e-8


def test_disconnected_and_inconsistent_ties_fail_with_explicit_components():
    m = measured(["a", "b", "c"], [observation("a", "b", .4)])
    with pytest.raises(ProcessingError, match="MOSAIC_PHASE_DISCONNECTED"):
        solve_phase_offsets(m)
    result = solve_phase_offsets(m, MosaicConfig(require_connected=False))
    assert result["components"] == [["a", "b"], ["c"]]
    assert result["global_phase_connected"] is False
    bad = measured(["a", "b", "c"], [observation("a", "b", 0),
        observation("b", "c", 0), observation("a", "c", 2.)])
    with pytest.raises(ProcessingError, match="MOSAIC_PHASE_INCONSISTENT"):
        solve_phase_offsets(bad)


def test_joint_epoch_layer_ties_preserve_temporal_closure():
    dates = ["20240101", "20240113", "20240125"]
    gauges = {dates[0]: {"a": 0., "b": 0., "c": 0.},
              dates[1]: {"a": 0., "b": .4, "c": -.8},
              dates[2]: {"a": 0., "b": 1.1, "c": -.2}}
    edges = [(dates[0], dates[1]), (dates[0], dates[2]), (dates[1], dates[2])]
    measurements = []
    for first, second in edges:
        biases = {key: gauges[first][key] - gauges[second][key] for key in ("a", "b", "c")}
        observations = [observation(a, b, biases[a] - biases[b], (first, second))
                        for a, b in [("a", "b"), ("b", "c")]]
        measurements.append(measured(biases, observations, (first, second)))
    result = solve_stack_phase_offsets(measurements, dates)
    for date in dates:
        for key in ("a", "b", "c"):
            assert abs(circular(result["epoch_offsets_rad"][date][key] - gauges[date][key])) < 1e-9
    corrections = result["pair_calibrations"]
    for layer in ("a", "b", "c"):
        closure = (corrections["20240101_20240113"]["offsets_rad"][layer]
                   + corrections["20240113_20240125"]["offsets_rad"][layer]
                   - corrections["20240101_20240125"]["offsets_rad"][layer])
        assert abs(circular(closure)) < 1e-12
    with pytest.raises(ProcessingError, match="MOSAIC_PHASE_UNOBSERVABLE"):
        solve_stack_phase_offsets(measurements[:1], dates)


def test_calibration_budget_checked_before_allocating_dense_system():
    dates = [f"202401{i:02d}" for i in range(1, 10)]
    observations = [observation("a", "b", .1, (dates[0], date)) for date in dates[1:]]
    measurements = [measured(["a", "b"], [obs], obs["pair"]) for obs in observations]
    with pytest.raises(ProcessingError, match="MOSAIC_CALIBRATION_LIMIT"):
        solve_stack_phase_offsets(measurements, dates, MosaicConfig(max_calibration_unknowns=2))


def test_actual_orbit_dem_geocode_overlap_calibration_and_mosaic(tmp_path, monkeypatch):
    layers, dem, grid = radar_layers(tmp_path)
    cfg = MosaicConfig(tile_rows=11, minimum_overlap_samples=32)
    measurement = measure_overlaps(layers, dem, grid, cfg)
    tie = measurement["observations"][0]
    assert tie["accepted"] and tie["samples"] > 500
    assert abs(circular(tie["phase_difference_rad"] + .7)) < 2e-5
    scene_bounds = (min(layer.burst.sensing_start for layer in layers),
                    max(layer.burst.sensing_stop for layer in layers))
    common_bounds = []
    original_common_geometry = mosaic_module.common_geometry

    def capture_common_geometry(*args, **kwargs):
        common_bounds.append(kwargs.get("time_bounds"))
        return original_common_geometry(*args, **kwargs)

    monkeypatch.setattr(mosaic_module, "common_geometry", capture_common_geometry)
    result = mosaic_pair(layers, dem, grid, tmp_path / "combined", config=cfg)
    assert result["status"] == "COMPLETED" and result["scientific_acceptance"] is False
    assert common_bounds and all(bounds == scene_bounds for bounds in common_bounds)
    valid = np.load(result["paths"]["valid"]).astype(bool)
    assert valid.mean() > .5
    assert np.count_nonzero(np.load(result["paths"]["source_count"]) == 2) > 500
    assert abs(result["calibration"]["offsets_rad"]["layer1"] - .7) < 2e-5
    np.testing.assert_allclose(np.load(result["paths"]["bperp"])[valid], 12.5, atol=1e-6)
    assert np.min(np.load(result["paths"]["blend_resultant"])[valid]) > .9999
    assert np.isfinite(np.load(result["paths"]["incidenceAngle"])[valid]).all()
    assert not (tmp_path / "combined" / "run.lock").exists()


def test_geographic_mapper_rejects_mirrored_left_looking_scene(tmp_path):
    layers, dem, _ = radar_layers(tmp_path, offsets=(0.,))
    burst = layers[0].burst
    times = burst.sensing_start + np.array([5, 5, 95, 95]) * burst.azimuth_interval
    ranges = burst.starting_range + np.array([5, 115, 5, 115]) * burst.range_pixel_spacing
    xyz, ok = rdr2geo(layers[0].orbit, times, ranges, dem, look_side="left")
    assert ok.all()
    lat, lon, _ = ecef_to_llh(xyz)
    grid = GeoGrid(float(lon.min()), float(lat.max()), float(np.ptp(lon) / 40), -float(np.ptp(lat) / 30), 41, 31)
    with pytest.raises(ProcessingError, match="MOSAIC_EMPTY"):
        mosaic_pair(layers, dem, grid, tmp_path / "mirrored")


def test_disjoint_layers_can_export_explicit_unknown_gauges(tmp_path):
    layers, dem, grid = radar_layers(tmp_path, separated=True)
    with pytest.raises(ProcessingError, match="MOSAIC_PHASE_DISCONNECTED"):
        mosaic_pair(layers, dem, grid, tmp_path / "connected-required")
    result = mosaic_pair(layers, dem, grid, tmp_path / "separate", config=MosaicConfig(require_connected=False))
    assert result["calibration"]["global_phase_connected"] is False
    assert set(np.unique(np.load(result["paths"]["phase_component"]))) == {0, 1, 2}


def test_cancellation_and_grid_limit_leave_failed_journal_without_lock(tmp_path):
    layers, dem, grid = radar_layers(tmp_path)
    with pytest.raises(ProcessingError, match="MOSAIC_RESOURCE_LIMIT"):
        mosaic_pair(layers, dem, grid, tmp_path / "too-large", config=MosaicConfig(max_output_pixels=10))
    assert not (tmp_path / "too-large").exists()
    with pytest.raises(ProcessingError, match="CANCELLED"):
        mosaic_pair(layers, dem, grid, tmp_path / "cancelled", cancelled=lambda: True)
    journal = json.loads((tmp_path / "cancelled" / "manifest.json").read_text())
    assert journal["status"] == "CANCELLED"
    assert not (tmp_path / "cancelled" / "run.lock").exists()


def test_visibility_exclusions_reason_bits_and_atmosphere_are_propagated(tmp_path):
    layers, dem, grid = radar_layers(tmp_path, offsets=(0.,))
    layer = layers[0]
    shape = (layer.burst.lines, layer.burst.samples)
    shadow = np.zeros(shape, np.uint8)
    shadow[20:60, 30:45] = 1
    unknown = np.zeros(shape, np.uint8)
    unknown[55:75, 70:85] = 1
    reason = (shadow.astype(np.uint16) * 8) | (unknown.astype(np.uint16) * 32)
    values = {"shadowMask": shadow, "layoverMask": np.zeros(shape, np.uint8),
              "visibilityUnknown": unknown, "visibilityReason": reason,
              "localIncidenceAngle": np.full(shape, 38., np.float32),
              "atmospheric_phase": np.full(shape, .25, np.float32)}
    products = dict(layer.products)
    for key, value in values.items():
        path = tmp_path / (key + ".npy")
        np.save(path, value)
        products[key] = str(path)
    result = mosaic_pair([replace(layer, products=products)], dem, grid, tmp_path / "diagnostics")
    actual = {key: np.load(path) for key, path in result["paths"].items()}
    assert actual["shadowMask"].any() and actual["visibilityUnknown"].any()
    assert not np.any(actual["valid"].astype(bool) & actual["shadowMask"].astype(bool))
    assert not np.any(actual["valid"].astype(bool) & actual["visibilityUnknown"].astype(bool))
    assert np.any(actual["visibilityReason"] & 8) and np.any(actual["visibilityReason"] & 32)
    valid = actual["valid"].astype(bool)
    np.testing.assert_allclose(actual["localIncidenceAngle"][valid], 38.)
    np.testing.assert_allclose(actual["atmospheric_phase"][valid], .25)


def test_reusing_ties_with_changed_source_or_grid_is_rejected(tmp_path):
    layers, dem, grid = radar_layers(tmp_path)
    measured = measure_overlaps(layers, dem, grid)
    with pytest.raises(ProcessingError, match="MOSAIC_MEASUREMENT_BINDING"):
        mosaic_pair(layers, dem, replace(grid, north=grid.north - .00001), tmp_path / "wrong-grid", measurement=measured)
    path = Path(layers[0].products["wrapped"])
    data = np.load(path)
    np.save(path, data * np.exp(.1j))
    with pytest.raises(ProcessingError, match="MOSAIC_MEASUREMENT_BINDING"):
        mosaic_pair(layers, dem, grid, tmp_path / "changed-source", measurement=measured)
