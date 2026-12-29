"""Synthetic checks for bounded AOI storage and unchanged radar coordinates."""
from dataclasses import replace
import json

import numpy as np
import pytest

from isce2_s1.coregistration import sample_burst
from isce2_s1.phase import resample_tops
from isce2_s1.pipeline import PairConfig, prepare_swath
from isce2_s1.safe import read_burst
from isce2_s1.stack import process_stack
from test_native_pipeline import _safe_input


@pytest.mark.parametrize("kernel", ["lanczos", "isce2_table"])
def test_range_window_resampling_preserves_original_tops_carrier(tmp_path, kernel):
    spec = _safe_input(tmp_path, 2, 1)
    config = PairConfig(coregistration="geometry", backend="python")
    swath = prepare_swath(spec["acquisitions"][0]["safe"], None, config)
    burst = swath.bursts[0]
    data, valid = read_burst(burst)
    _, velocity = swath.orbit.interpolate(burst.sensing_mid)
    rows, cols = np.broadcast_arrays(np.arange(12, 22)[:, None] + .17,
                                     np.arange(17, 39)[None, :] + .23)
    expected, support = resample_tops(data, burst, float(np.linalg.norm(velocity)), rows, cols,
        valid_mask=valid, backend="python", resampling_kernel=kernel)
    actual, actual_support = sample_burst(swath, burst, rows, cols, backend="python",
                                          resampling_kernel=kernel)
    np.testing.assert_array_equal(actual_support, support)
    np.testing.assert_allclose(actual, expected, atol=2e-6, rtol=2e-6)
    part, mask = read_burst(burst, 5, 15, col_start=9, col_stop=31)
    np.testing.assert_array_equal(part, data[5:15, 9:31])
    np.testing.assert_array_equal(mask, valid[5:15, 9:31])


def test_cropped_stack_matches_full_inside_aoi(tmp_path):
    spec = _safe_input(tmp_path, 2, 1)
    cfg = PairConfig(coregistration="geometry", backend="python", looks=(2, 2), tile_rows=8)
    acquisitions = spec["acquisitions"]
    full, clipped = tmp_path / "full", tmp_path / "clipped"
    process_stack(acquisitions, spec["dem"], full, config=cfg)
    doc = process_stack(acquisitions, spec["dem"], clipped, config=cfg,
                        pixel_roi={"space": "radar", "window": [9, 31, 13, 42]})
    plan = doc["roi_windows"]["0"]
    assert plan["source_shape"] == [48, 60]
    assert plan["storage_window"] == [8, 32, 12, 42]
    y0, y1, x0, x1 = plan["storage_window"]
    mask = np.load(clipped / "reference/burst_0000/roi_mask.npy").astype(bool)
    assert mask.shape == (24, 30) and mask.sum() == 22 * 29
    for relative, names in [
        ("reference/burst_0000", ["slc", "latitude", "longitude", "height"]),
        ("coregistered/20240113/burst_0000/full",
         ["secondary", "geometric_phase", "bperp", "latitude", "longitude"]),
    ]:
        for name in names:
            a = np.load(full / relative / (name + ".npy"))[y0:y1, x0:x1]
            b = np.load(clipped / relative / (name + ".npy"))
            assert b.shape == mask.shape
            np.testing.assert_allclose(a[mask], b[mask], atol=1e-5, rtol=1e-6, equal_nan=True)
    valid = np.load(clipped / "coregistered/20240113/burst_0000/full/valid.npy")
    assert valid.any() and not valid[~mask].any()
    receipt = json.loads((clipped / "coregistered/20240113/manifest.json").read_text())
    assert receipt["bursts"][0]["parent_window"] == plan["storage_window"]


def test_prepared_crop_reuse_is_immutable_and_keeps_look_lattice(tmp_path):
    import hashlib
    spec = _safe_input(tmp_path, 2, 1)
    cfg = PairConfig(coregistration="geometry", backend="python", looks=(2, 3), tile_rows=8)
    roi = {"space": "radar", "window": [9, 31, 13, 42]}
    prep, output = tmp_path / "prep", tmp_path / "reuse"
    first = process_stack(spec["acquisitions"], spec["dem"], prep, config=cfg, pixel_roi=roi,
                          ps_only=True, retain_coreg_geometry=True)
    plan = first["roi_windows"]["0"]
    assert plan["looks"] == [2, 3] and plan["storage_window"] == [8, 32, 12, 42]
    digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    before = {p: digest(p) for p in prep.rglob("*.npy")}
    link = {"job_id": "synthetic", "manifest_sha256": digest(prep / "manifest.json")}
    result = process_stack(spec["acquisitions"], spec["dem"], output, config=cfg, pixel_roi=roi,
                           coreg_checkpoint=prep, coreg_source=link)
    assert result["roi_windows"]["0"] == plan
    assert result["status"] == "COMPLETED"
    assert all(digest(p) == value for p, value in before.items())
    assert np.load(output / "reference/burst_0000/roi_mask.npy").shape == (24, 30)
