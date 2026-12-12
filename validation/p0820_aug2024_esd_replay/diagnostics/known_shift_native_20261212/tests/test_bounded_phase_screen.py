"""Independent known-truth tests for the external screen only."""
import importlib.util
import math
from pathlib import Path
import unittest

import numpy as np

PATH = Path(__file__).resolve().parents[1] / "replay/bounded_phase_screen.py"
SPEC = importlib.util.spec_from_file_location("bounded_phase_screen", PATH)
screen = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(screen)


class BoundedPhaseScreenTests(unittest.TestCase):
    def test_constant_k_modulus_cannot_identify_shift_but_max_real_can(self):
        k = np.full(2048, -52.0)
        weights = np.linspace(0.3, 1.0, k.size)
        for truth in (0.0, -0.005, 0.005):
            phase = -k * truth
            concentrations = [abs(np.dot(weights, np.exp(1j*(phase+k*s))) / weights.sum())
                              for s in (-0.022, 0.0, 0.022)]
            np.testing.assert_allclose(concentrations, 1.0, atol=1e-14)
            result = screen.fit_bounded_phase_offset(phase, weights, k, 0.022)
            self.assertEqual(result["status"], "accepted")
            self.assertAlmostEqual(result["correction_px"], truth, delta=1e-8)
            self.assertLess(abs(result["mean_residual_phase_rad"]), 1e-6)

    def test_coherent_truth_outside_prior_is_not_admitted(self):
        k = np.full(2048, -52.0)
        for truth in (-0.04, 0.04):
            result = screen.fit_bounded_phase_offset(-k*truth, np.ones(k.size), k, 0.022)
            self.assertEqual(result["error_code"], "SCREEN_BOUND")
            self.assertAlmostEqual(abs(result["correction_px"]), 0.022)
            self.assertAlmostEqual(result["resultant_at_correction"], 1.0)

    def test_no_support_and_nonfinite_inputs_are_explicit(self):
        self.assertEqual(screen.fit_bounded_phase_offset([], [], [], 0.022)["error_code"],
                         "SCREEN_NO_SUPPORT")
        self.assertEqual(screen.fit_bounded_phase_offset([0], [0], [-52], 0.022)["error_code"],
                         "SCREEN_NO_SUPPORT")
        self.assertEqual(screen.fit_bounded_phase_offset([math.nan], [1], [-52], 0.022)["error_code"],
                         "SCREEN_INPUT")
        self.assertEqual(screen.fit_bounded_phase_offset([0], [1], [math.inf], 0.022)["error_code"],
                         "SCREEN_INPUT")

    def test_unambiguous_prior_is_required(self):
        k = np.full(2048, -200.0)
        result = screen.fit_bounded_phase_offset(np.zeros(k.size), np.ones(k.size), k, 0.022)
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["error_code"], "SCREEN_AMBIGUITY")
        self.assertAlmostEqual(result["correction_px"], 0.0, delta=1e-8)
        self.assertAlmostEqual(result["resultant_at_correction"], 1.0, delta=1e-12)
        self.assertFalse(result["physical_k_ambiguity_pass"])
        self.assertTrue(result["numerical_candidate_only"])


if __name__ == "__main__":
    unittest.main()
