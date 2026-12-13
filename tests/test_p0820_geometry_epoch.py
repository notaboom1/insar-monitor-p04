"""Regression checks for SNAP MJD2000 coordinates, without any SNAP/JAR run."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
EXPORTER = Path(os.environ.get(
    "DENSE_EXPORTER_UNDER_TEST",
    str(HERE.parent / "validation/p0820_aug2024_esd_replay/prepare_dense_overlap_block4.py"),
))
BUNDLE = Path(os.environ.get("P0820_DENSE_BUNDLE_DIR", str(HERE.parent / "baseline")))
PROBE_JSON = Path(os.environ.get(
    "P0820_ORBIT_VELOCITY_PROBE",
    str(HERE.parent / "validation/p0820_aug2024_esd_replay/diagnostics/dense_block4_20261212/orbit_velocity_source_probe.json"),
))
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("dense_geometry_exporter", EXPORTER)
exporter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exporter)


class SnapEpochTests(unittest.TestCase):
    def test_utc_epoch_matches_actual_saved_snap_mjd_value(self):
        runtime = json.loads(PROBE_JSON.read_text(encoding="utf-8"))
        observed = runtime["preregistered_roi_reference_time"]
        self.assertEqual(observed["time"], "2024-08-08T05:14:44.434829")
        self.assertEqual(exporter.snap_time_seconds(observed["time"]), observed["time_mjd"] * 86400.0)
        self.assertEqual(exporter.snap_time_seconds("2000-01-01T00:00:00Z"), 0.0)

    @unittest.skipUnless(
        (BUNDLE / "input_metadata/snap_esd_overlap_iq_pre_esd_20261211.dim").is_file()
        and (BUNDLE / "input_metadata/snap_esd_overlap_iq_pre_esd_with_source_metadata_20261211.dim").is_file(),
        "SNAP .dim bundle is not available; set P0820_DENSE_BUNDLE_DIR to its extracted directory",
    )
    def test_fixture_rectangles_remain_unchanged_with_snap_epoch(self):
        geo = exporter.metadata(
            BUNDLE / "input_metadata/snap_esd_overlap_iq_pre_esd_20261211.dim",
            BUNDLE / "input_metadata/snap_esd_overlap_iq_pre_esd_with_source_metadata_20261211.dim",
        )
        self.assertEqual(geo["raw_overlap_lines"], 175)
        self.assertEqual(geo["trimmed_invalid_lines"], [24, 26])
        self.assertEqual(geo["overlap_height"], 125)
        self.assertEqual(geo["range_x_half_open"], [1542, 25796])
        self.assertEqual(geo["top_y_global"], [1370, 1495])
        self.assertEqual(geo["bottom_y_global"], [1545, 1670])
        self.assertEqual(geo["top_y_crop_local"], [140, 265])
        self.assertEqual(geo["bottom_y_crop_local"], [315, 440])
        self.assertEqual(geo["block_width_floor"] * geo["overlap_height"], 303125)
        self.assertEqual(geo["unused_trailing_samples"], 4)


if __name__ == "__main__":
    unittest.main()
