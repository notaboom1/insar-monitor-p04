"""Numerical rectangle checks. Inputs are synthetic and are not accuracy evidence."""

import json

import numpy as np
import pytest
from test_native_pipeline import _safe_input

from insar_monitor.processing.native_pipeline import (
    NativePipelineError,
    preflight_native_job,
    run_native_job,
    validate_native_job,
)
from insar_monitor.processing.native_sbas_workflow import read_native_sbas_pixel
from isce2_s1.errors import ProcessingError
from isce2_s1.pixel_roi import local_reference, normalize_roi, prepare_window
from psinsar.io import read_result


@pytest.mark.parametrize(
    "value",
    [
        None,
        {},
        {"space": "wgs84", "bbox": [0, 0, float("nan"), 1]},
        {"space": "wgs84", "bbox": [179, 0, -179, 5]},
        {"space": "wgs84", "bbox": [-20, -91, 20, 0]},
        {"space": "radar", "window": [True, 2, 3, 4]},
        {"space": "radar", "window": [1, 1, 3, 4]},
        {"space": "radar", "window": [1, 2, 3, 4], "bbox": []},
        {"space": "radar", "window": [-1, 2, 3, 4]},
    ],
)
def test_bad_roi(value):
    with pytest.raises(ProcessingError, match="ROI_INVALID"):
        normalize_roi(value)


def test_irregular_geolocation_exact_centres_and_nodata(tmp_path):
    lat, lon = np.indices((7, 8), dtype=float)
    lon += lat * 0.5
    valid = np.ones(lat.shape, dtype="u1")
    valid[3, 2] = 0
    lat[4, 3] = np.nan
    for key, v in [("latitude", lat), ("longitude", lon), ("valid", valid)]:
        np.save(tmp_path / (key + ".npy"), v)
    roi = {"space": "wgs84", "bbox": [2, 1, 5, 5]}
    win = prepare_window(tmp_path, roi, [2, 2], 2)
    actual = np.load(tmp_path / "roi_mask.npy")
    expected = (lon >= 2) & (lon <= 5) & (lat >= 1) & (lat <= 5) & (valid != 0)
    np.testing.assert_array_equal(actual, expected)
    assert win["window"] == [1, 6, 0, 5]
    assert win["processing_window"] == [0, 6, 0, 6]
    assert win["valid_centres"] == expected.sum()
    assert actual[2, 1] and actual[2, 4] and actual[5, 0]
    assert not actual[4, 3] and not actual[3, 2]
    with pytest.raises(ProcessingError, match="ROI_REFERENCE_OUTSIDE"):
        local_reference([3, 0], win)
    with pytest.raises(ProcessingError, match="ROI_EMPTY"):
        prepare_window(
            tmp_path, {"space": "wgs84", "bbox": [10, 10, 20, 20]}, [1, 1], 2
        )
    with pytest.raises(ProcessingError, match="CANCELLED"):
        prepare_window(tmp_path, roi, [1, 1], 2, cancelled=lambda: True)


def test_radar_preflight_never_silently_truncates(tmp_path):
    spec = _safe_input(tmp_path, 3, 1)
    assert "pixel_roi" not in validate_native_job(spec)
    spec["pixel_roi"] = {"space": "radar", "window": [1, 49, 0, 60]}
    plan = preflight_native_job(spec)
    assert not plan["ready"]
    assert any(item["code"] == "ROI_OUTSIDE_GRID" for item in plan["blocking_issues"])
    spec["pixel_roi"] = {"space": "radar", "window": [1, 0, 0, 2]}
    with pytest.raises(NativePipelineError, match="ROI_INVALID"):
        validate_native_job(spec)


def test_sbas_pixel_window_preserves_parent_reference_and_sign(tmp_path):
    spec = _safe_input(tmp_path, 3, 1)
    spec["pixel_roi"] = {"space": "radar", "window": [9, 40, 11, 52]}
    out = tmp_path / "result"
    job = run_native_job(spec, out)
    root = out / "safe_stack"
    doc = json.loads((root / "manifest.json").read_text())
    win = doc["roi_windows"]["0"]
    assert win["processing_window"] == [8, 40, 10, 52]
    assert win["look_origin"] == [4, 5]
    assert local_reference([12, 15], win) == (8, 10)
    for source in [
        root / "reference/burst_0000/slc.npy",
        root / "coregistered/20240113/burst_0000/full/secondary.npy",
    ]:
        assert np.load(source).shape == (32, 42)
    assert win["source_shape"] == [48, 60]
    assert win["storage_window"] == [8, 40, 10, 52]
    edge = root / "bursts/burst_0000/pairs/20240101_20240113/full"
    valid = np.load(edge / "valid.npy")
    assert valid.shape == (32, 42) and valid.sum() > 0
    assert not valid[0, :].any() and not valid[:, 0].any()
    assert np.isnan(np.load(edge / "latitude.npy")[0]).all()
    path = out / job["products"][0]["directory"]
    pixel = read_native_sbas_pixel(path, 8, 15)
    np.testing.assert_allclose(
        pixel["timeseries_m"],
        -(299792458.0 / 5.405e9) / (4 * np.pi) * 0.0003 * 10 * np.arange(3),
        atol=3e-7,
    )
    assert not doc.get("scientific_acceptance")


@pytest.mark.parametrize(
    "roi",
    [
        {"space": "radar", "window": [17, 32, 22, 41]},
        {"space": "wgs84", "bbox": [4.078, 0.578, 4.085, 0.5813]},
    ],
)
def test_ps_rectangle_filters_measured_points_and_keeps_ids(tmp_path, roi):
    spec = _safe_input(tmp_path, 5, 1, method="ps")
    spec["pixel_roi"] = roi
    out = tmp_path / "out"
    result = run_native_job(spec, out)
    entry = result["products"][0]
    ref = out / "safe_stack/reference/burst_0000"
    rows, cols = np.mgrid[16:33:4, 18:43:6]
    if roi["space"] == "radar":
        keep = (rows >= 17) & (rows < 32) & (cols >= 22) & (cols < 41)
    else:
        win = json.loads((out / "safe_stack/manifest.json").read_text())["roi_windows"]["0"]
        y0,y1,x0,x1 = win["storage_window"]
        lat = np.load(ref / "latitude.npy")
        lon = np.load(ref / "longitude.npy")
        keep = np.zeros(rows.shape, dtype=bool)
        within = (rows >= y0) & (rows < y1) & (cols >= x0) & (cols < x1)
        r,c = rows[within]-y0, cols[within]-x0
        keep[within] = ((lon[r,c] >= 4.078) & (lon[r,c] <= 4.085)
                        & (lat[r,c] >= 0.578) & (lat[r,c] <= 0.5813))
    ids = read_result(out / entry["directory"] / "result.h5").arrays["point_ids"]
    np.testing.assert_array_equal(ids, (rows * 60 + cols)[keep])
    assert 24 * 60 + 30 in ids and len(ids) < 25


def test_missing_ps_reference_fails_closed(tmp_path):
    spec = _safe_input(tmp_path, 5, 1, method="ps")
    spec["pixel_roi"] = {"space": "radar", "window": [10, 20, 10, 40]}
    with pytest.raises(NativePipelineError, match="ROI_REFERENCE_OUTSIDE"):
        run_native_job(spec, tmp_path / "out")


def test_geo_sbas_clips_each_edge_using_master_centres(tmp_path):
    spec = _safe_input(tmp_path, 3, 1)
    spec["pixel_roi"] = {"space": "wgs84", "bbox": [4.076, 0.577, 4.087, 0.582]}
    out = tmp_path / "output"
    result = run_native_job(spec, out)
    grid = json.loads(
        (
            out / result["products"][0]["directory"] / "geometry_time_contract.json"
        ).read_text()
    )["grid"]
    assert grid["pixel_roi"] == spec["pixel_roi"]
    root = out / "safe_stack"
    ref = root / "reference/burst_0000"
    lat = np.load(ref / "latitude.npy")
    lon = np.load(ref / "longitude.npy")
    mask = (
        (lon >= 4.076)
        & (lon <= 4.087)
        & (lat >= 0.577)
        & (lat <= 0.582)
        & (np.load(ref / "valid.npy") != 0)
    )
    y0, y1, x0, x1 = grid["roi_window"]["processing_window"]
    assert mask.shape == (y1-y0, x1-x0) and not mask.all()
    for pair in (root / "bursts/burst_0000/pairs").iterdir():
        valid = np.load(pair / "full/valid.npy") != 0
        assert valid.any() and not np.any(valid & ~mask)


def test_roi_preserves_esd_overlap_and_reports_actual_shift(tmp_path):
    from dataclasses import replace

    from test_end_to_end import configuration, esd_prior, scenes

    from insar_monitor.desktop_coreg import _assets
    from isce2_s1.stack import process_stack

    safe, dem = scenes(tmp_path, offsets=(0.0, 0.0), metadata_shift=0.04)
    cfg = replace(
        configuration(),
        coregistration="esd",
        esd_range_step=2,
        esd_azimuth_step=1,
        esd_minimum_samples=32,
        esd_residual_tolerance_pixels=0.003,
        esd_prior=esd_prior(safe[0], safe[1]),
    )
    out = tmp_path / "stack"
    # Both burst-coordinate representations of the overlap must be in the ROI.
    roi = {"space": "radar", "window": [0, 65, 15, 84]}
    doc = process_stack(
        [{"safe": s} for s in safe],
        dem,
        out,
        config=cfg,
        pixel_roi=roi,
        publish_coreg=True,
    )
    for burst in (0, 1):
        _, info = _assets(out, doc, "20240113", burst)
        assert info["esd_applied"] is True
        assert info["applied_shift_px"] == pytest.approx(0.04, abs=0.005)
        assert abs(info["esd_residual_px"]) < cfg.esd_residual_tolerance_pixels
        assert info["window"] == roi["window"]
        assert info["shape"] == (80, 96)
        assert info["storage_window"] == (0, 66, 15, 84)



def test_roi_without_burst_overlap_rejects_esd(tmp_path):
    from dataclasses import replace
    from test_end_to_end import configuration, esd_prior, scenes
    from isce2_s1.stack import process_stack

    safe, dem = scenes(tmp_path, offsets=(0.0, 0.0), metadata_shift=0.04)
    cfg = replace(configuration(), coregistration="esd", esd_range_step=2,
                  esd_azimuth_step=1, esd_minimum_samples=32,
                  esd_residual_tolerance_pixels=0.003,
                  esd_prior=esd_prior(safe[0], safe[1]))
    # This crop excludes the shared overlap. ESD must not use distant pixels.
    roi = {"space": "radar", "window": [30, 52, 15, 84]}
    with pytest.raises(ProcessingError, match="ESD_SAMPLES"):
        process_stack([{"safe": s} for s in safe], dem, tmp_path / "blocked",
                      config=cfg, pixel_roi=roi, publish_coreg=True)
