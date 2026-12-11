"""Replay comparison regression tests; set P0820_REPLAY_BUNDLE_DIR for the real fixture."""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "validation" / "p0820_aug2024_esd_replay"))
from replay_p0820_controlled_esd_2x2_from_npz import compare_fit, replay  # noqa: E402


class PortableReplayComparisonTests(unittest.TestCase):
    def setUp(self):
        self.recorded = {"status": "fit", "correction_pixels": -0.002, "resultant_at_fit": 0.07}

    def test_accepts_observed_float64_optimizer_variation(self):
        actual = dict(self.recorded, correction_pixels=-0.002 + 5.7e-10, resultant_at_fit=0.07 + 1.5e-11)
        differences = compare_fit("fixture", "periodogram_MAX_REAL", actual, self.recorded)
        self.assertGreater(differences["correction_pixels"], 1e-11)
        self.assertLess(differences["correction_pixels"], 1e-8)

    def test_rejects_material_shift_change(self):
        actual = dict(self.recorded, correction_pixels=-0.002 + 1e-6)
        with self.assertRaisesRegex(RuntimeError, "correction_pixels changed"):
            compare_fit("fixture", "periodogram_MAX_REAL", actual, self.recorded)

    def test_rejects_changed_resultant(self):
        actual = dict(self.recorded, resultant_at_fit=0.07 + 1e-6)
        with self.assertRaisesRegex(RuntimeError, "resultant_at_fit changed"):
            compare_fit("fixture", "periodogram_MAX_REAL", actual, self.recorded)

    def test_rejects_changed_status(self):
        actual = dict(self.recorded, status="ESD_INCOHERENT")
        with self.assertRaisesRegex(RuntimeError, "status changed"):
            compare_fit("fixture", "periodogram_MAX_REAL", actual, self.recorded)

    def test_rejects_nonfinite_values(self):
        for field in ("correction_pixels", "resultant_at_fit"):
            for value in (float("nan"), float("inf"), float("-inf")):
                with self.subTest(field=field, value=value):
                    with self.assertRaisesRegex(RuntimeError, "not finite"):
                        compare_fit("fixture", "periodogram_MAX_REAL", dict(self.recorded, **{field: value}), self.recorded)

    @unittest.skipUnless(os.environ.get("P0820_REPLAY_BUNDLE_DIR"), "Set P0820_REPLAY_BUNDLE_DIR to the supplied input bundle")
    def test_real_fixture_preserves_all_statuses_and_support(self):
        result = replay(Path(os.environ["P0820_REPLAY_BUNDLE_DIR"]))
        self.assertTrue(result["matches_saved_results"])
        self.assertEqual(result["common_support_samples"], 2330)
        self.assertEqual(len(result["fits"]), 4)
        for fit in result["fits"].values():
            self.assertEqual(fit["periodogram_MAX_REAL"]["status"], "fit")
            self.assertEqual(fit["native_Huber"]["status"], "ESD_INCOHERENT")
        self.assertLess(result["maximum_absolute_differences"]["correction_pixels"], 1e-8)
        self.assertLess(result["maximum_absolute_differences"]["resultant_at_fit"], 1e-9)
        self.assertEqual(result["match_mode"], "exact_status_and_explicit_numeric_tolerances")
        self.assertEqual(result["numeric_comparison_tolerances"], {"correction_pixels": 1e-8, "resultant_at_fit": 1e-9})
        for key, estimators in result["absolute_differences"].items():
            for name, fields in estimators.items():
                for field, difference in fields.items():
                    self.assertLessEqual(difference, result["numeric_comparison_tolerances"][field], (key, name, field))


if __name__ == "__main__":
    unittest.main()
