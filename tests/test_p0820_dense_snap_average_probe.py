"""Focused regression coverage for dense P0820 Average replay inputs."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PROBE_CANDIDATES = (
    ROOT / "probe" / "run_snap_average_probe.py",  # exported replay ZIP
    ROOT / "validation" / "p0820_aug2024_esd_replay" / "method_probe" / "run_snap_average_probe.py",  # checkout
)
PROBE = next((path for path in PROBE_CANDIDATES if path.is_file()), None)
if PROBE is None:
    raise FileNotFoundError("Average probe is absent from both bundle and checkout layouts")
SPEC = importlib.util.spec_from_file_location("p0820_snap_average_probe", PROBE)
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)


class DenseSnapAverageProbeTests(unittest.TestCase):
    def test_dense_loader_preserves_raw_zero_weights_and_full_n(self):
        with tempfile.TemporaryDirectory() as folder:
            fixture = Path(folder) / "dense.npz"
            np.savez(fixture,
                     dd_phase_rad=np.array([np.pi / 2, 0.4]),
                     raw_linear_weights=np.array([0.5, 0.0]),
                     spectral_separation_hz=np.array([2000.0, 3000.0]),
                     azimuth_time_interval_s=np.array(0.002))

            case, fingerprint = probe.make_dense_case(fixture)
            reference = probe.python_scalar_reference(case)

        self.assertEqual(reference["n"], 2)
        self.assertEqual(reference["nonzero_weight_count"], 1)
        self.assertEqual(reference["sum_raw_weights"], 0.5)
        self.assertAlmostEqual(reference["python_source_formula_block_offset_pixels"], 0.25)
        self.assertFalse(fingerprint["weights_normalized"])
        self.assertEqual(fingerprint["n_full"], 2)
        self.assertEqual(len(fingerprint["array_sha256_little_endian_float64"]["phase_rad"]), 64)

    def test_dense_only_mode_does_not_load_or_repeat_sparse_fixture(self):
        with tempfile.TemporaryDirectory() as folder:
            fixture = Path(folder) / "dense.npz"
            np.savez(fixture,
                     dd_phase_rad=np.array([0.2, 0.2]),
                     raw_linear_weights=np.array([1.0, 0.0]),
                     spectral_separation_hz=np.array([2500.0, 2500.0]),
                     azimuth_time_interval_s=np.array(0.002))

            cases, provenance = probe.make_cases(None, fixture, dense_only=True)

        self.assertEqual([case["name"] for case in cases], ["dense_overlap0_block4"])
        self.assertEqual(provenance["dense_input"]["n_full"], 2)


if __name__ == "__main__":
    unittest.main()
