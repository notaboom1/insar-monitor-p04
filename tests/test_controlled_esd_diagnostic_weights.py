"""Regression tests for weighted August ESD diagnostic summaries."""

import math
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "validation" / "p0820_aug2024_esd_replay"))
from run_p0820_controlled_esd_2x2_20261211 import complex_comparison, weight_summary  # noqa: E402


class ControlledEsdDiagnosticWeightTests(unittest.TestCase):
    def test_weight_summary_reports_actual_sum_and_effective_sample_size(self):
        result = weight_summary(np.array([0.25, 0.5, 1.0]))

        self.assertEqual(result["n"], 3)
        self.assertTrue(math.isclose(result["sum_weights"], 1.75))
        self.assertTrue(math.isclose(result["effective_sample_size"], 1.75**2 / (0.25**2 + 0.5**2 + 1.0**2)))
        self.assertTrue(math.isclose(result["mean_weight"], 1.75 / 3))

    def test_complex_comparison_uses_fixed_effective_weights(self):
        reference = np.array([1 + 0j, 1 + 0j])
        comparison = np.array([1 + 0j, -1 + 0j])
        weights = np.array([9.0, 1.0])

        result = complex_comparison(reference, comparison, weights)

        self.assertTrue(math.isclose(result["complex_correlation"], 0.8))
        self.assertTrue(math.isclose(result["fitted_complex_scale"][0], 0.8))
        self.assertTrue(math.isclose(result["weighted_phase_resultant"], 0.8))
        self.assertTrue(math.isclose(result["weighted_relative_rmse_after_complex_scale"], 0.6))
        self.assertEqual(result["weight_sum"], 10.0)
        self.assertTrue(math.isclose(result["weight_effective_sample_size"], 1.0 / (0.9**2 + 0.1**2)))
