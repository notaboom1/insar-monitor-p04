"""Analytic ESD sign/ambiguity cases and independently solvable networks."""
import math
import unittest

import numpy as np

from isce2_s1.errors import ProcessingError
from isce2_s1.esd import estimate_esd, esd_preflight, solve_esd_network
from isce2_s1.esd_prior import prior_for_pair, validate_esd_prior_scope


class ESDTests(unittest.TestCase):
    def fields(self, correction=0.17, shape=(20, 24), noise=0.0, signed=False):
        rng = np.random.default_rng(1243)
        k = np.linspace(2.0, 6.0, math.prod(shape)).reshape(shape)
        if signed:
            k[::2] *= -1
        amplitude = rng.uniform(0.25, 3.0, shape)
        bottom_phase = rng.uniform(-math.pi, math.pi, shape)
        bottom = amplitude * np.exp(1j * bottom_phase)
        top = 1.8 * bottom * np.exp(1j * (-k * correction + rng.normal(0, noise, shape)))
        return top, bottom, k

    def assert_code(self, code, operation):
        with self.assertRaises(ProcessingError) as raised:
            operation()
        self.assertEqual(code, raised.exception.code)

    def test_correction_is_applied_offset_not_measured_error(self):
        top, bottom, k = self.fields(correction=0.17)
        result = estimate_esd(top, bottom, k)
        self.assertAlmostEqual(result.offset_pixels, 0.17, places=12)
        corrected_top = top * np.exp(1j * k * result.offset_pixels)
        self.assertLess(np.max(np.abs(np.angle(corrected_top * np.conj(bottom)))), 1e-12)
        self.assertAlmostEqual(result.resultant, 1.0, places=12)
        self.assertAlmostEqual(result.ambiguity_limit_pixels, math.pi / 6)

    def test_negative_correction_and_mixed_signed_sensitivity(self):
        result = estimate_esd(*self.fields(correction=-0.23, signed=True))
        self.assertAlmostEqual(result.offset_pixels, -0.23, places=12)

    def test_noisy_variable_sensitivity_reports_scatter(self):
        result = estimate_esd(*self.fields(noise=0.06))
        self.assertAlmostEqual(result.offset_pixels, 0.17, delta=0.003)
        self.assertGreater(result.std_pixels, 0.005)
        self.assertLess(result.standard_error_pixels, result.std_pixels)
        self.assertGreater(result.effective_samples, 300)

    def test_zero_correction(self):
        result = estimate_esd(*self.fields(correction=0.0))
        self.assertAlmostEqual(result.offset_pixels, 0.0, places=12)

    def test_scalar_sensitivity(self):
        top = np.full((10, 10), np.exp(-1j * 4 * 0.12), dtype=complex)
        result = estimate_esd(top, np.ones_like(top), 4.0)
        self.assertAlmostEqual(result.offset_pixels, 0.12, places=12)

    def test_nan_zero_masked_holes_are_excluded(self):
        top, bottom, k = self.fields()
        valid = np.ones(top.shape, dtype=bool)
        valid[3:8, 3:8] = False
        top[:2] = np.nan
        bottom[-1] = 0
        k[:, 0] = 0
        result = estimate_esd(top, bottom, k, valid=valid)
        self.assertAlmostEqual(result.offset_pixels, 0.17, places=12)
        self.assertLess(result.samples, top.size)

    def test_weak_coherence_is_removed(self):
        top, bottom, k = self.fields()
        coherence = np.full(top.shape, 0.9)
        coherence[:5] = 0.1
        top[:5] *= np.exp(1j * 2.2)
        result = estimate_esd(top, bottom, k, coherence=coherence)
        self.assertAlmostEqual(result.offset_pixels, 0.17, places=12)
        self.assertEqual(result.samples, top.size - 5 * top.shape[1])

    def test_preflight_reports_eligible_support_sensitivity_and_alias_margin(self):
        top, bottom, sensitivity = self.fields()
        summary = esd_preflight(top, bottom, sensitivity, max_abs_shift=0.6, min_samples=32)
        self.assertEqual(summary["sampled_samples"], top.size)
        self.assertEqual(summary["eligible_samples"], top.size)
        self.assertTrue(summary["support_sufficient"])
        self.assertFalse(summary["prior_unambiguous"])
        self.assertAlmostEqual(summary["ambiguity_limit_pixels"], math.pi / 6)
        self.assertGreater(summary["sensitivity_abs_rad_per_pixel"]["median"], 0)

    def test_esd_prior_scope_is_exact_and_bound_cannot_exceed_guard(self):
        prior = {"schema_version": "isce2-s1-esd-prior/1", "axis": "secondary_azimuth_sampling_row",
            "source": {"kind": "external_estimator", "method": "fixture", "reference": "fixture-only",
                       "created_utc": "2000-01-01T00:00:00+00:00"},
            "pairs": [{"reference_acquisition_id": "20250101T050000",
                       "secondary_acquisition_id": "20250113T050000", "center_pixels": 0,
                       "half_width_pixels": .02}]}
        self.assertEqual(len(validate_esd_prior_scope(prior, [("20250101T050000", "20250113T050000")])["pairs"]), 1)
        self.assertEqual(prior_for_pair(prior, "20250101T050000", "20250113T050000", .1)["center_pixels"], 0)
        self.assert_code("ESD_PRIOR_PAIR_UNUSED", lambda: validate_esd_prior_scope(prior, []))
        self.assert_code("ESD_PRIOR_EXCEEDS_CONFIG",
                         lambda: prior_for_pair(prior, "20250101T050000", "20250113T050000", .01))

    def test_outliers_do_not_bias_coherent_majority(self):
        top, bottom, k = self.fields(shape=(40, 40), noise=0.015)
        rng = np.random.default_rng(64)
        indices = rng.choice(top.size, size=250, replace=False)
        top.flat[indices] *= np.exp(1j * rng.uniform(-math.pi, math.pi, indices.size))
        result = estimate_esd(top, bottom, k)
        self.assertAlmostEqual(result.offset_pixels, 0.17, delta=0.002)
        self.assertGreater(result.resultant, 0.7)
        self.assertLess(result.samples, top.size - 100)

    def test_incoherent_overlap_fails(self):
        rng = np.random.default_rng(73)
        top = np.exp(1j * rng.uniform(-math.pi, math.pi, (30, 30)))
        self.assert_code("ESD_INCOHERENT", lambda: estimate_esd(top, np.ones_like(top), 4))

    def test_alias_search_is_not_silently_allowed(self):
        top, bottom, _ = self.fields()
        self.assert_code("ESD_AMBIGUITY", lambda: estimate_esd(top, bottom, 9.0))

    def test_exact_ambiguity_boundary_is_rejected(self):
        top, bottom, _ = self.fields()
        self.assert_code("ESD_AMBIGUITY", lambda: estimate_esd(top, bottom, 4, max_abs_shift=math.pi / 4))

    def test_out_of_prior_bound_fails_without_clipping_to_success(self):
        top, bottom, k = self.fields(correction=0.45)
        self.assert_code("ESD_BOUND", lambda: estimate_esd(top, bottom, k))

    def test_no_information_is_not_zero_correction(self):
        top, bottom, _ = self.fields()
        self.assert_code("ESD_SAMPLES", lambda: estimate_esd(top, bottom, 0))

    def test_too_few_valid_samples(self):
        top = np.ones((3, 3), dtype=complex)
        self.assert_code("ESD_SAMPLES", lambda: estimate_esd(top, top, 4))

    def test_real_arrays_are_not_interferograms(self):
        data = np.ones((10, 10))
        self.assert_code("ESD_INPUT", lambda: estimate_esd(data, data, 4))

    def test_bad_shapes_and_coherence_are_rejected(self):
        top, bottom, k = self.fields()
        self.assert_code("ESD_INPUT", lambda: estimate_esd(top, bottom[:2], k))
        self.assert_code("ESD_INPUT", lambda: estimate_esd(top, bottom, np.ones((2, 3))))
        self.assert_code("ESD_INPUT", lambda: estimate_esd(top, bottom, k, coherence=1.1))

    def test_large_complex_amplitude_does_not_overflow_difference(self):
        top, bottom, k = self.fields()
        result = estimate_esd(top * 1e200, bottom * 1e200, k)
        self.assertAlmostEqual(result.offset_pixels, 0.17, places=12)


class ESDNetworkTests(unittest.TestCase):
    def test_exact_connected_network_and_edge_sign(self):
        values, residuals = solve_esd_network(
            ["a", "b", "c"], [("a", "b"), ("b", "c"), ("a", "c")],
            [0.1, -0.3, -0.2])
        self.assertAlmostEqual(values["a"], 0.0)
        self.assertAlmostEqual(values["b"], 0.1)
        self.assertAlmostEqual(values["c"], -0.2)
        np.testing.assert_allclose(residuals, 0, atol=1e-15)
        self.assertEqual(values.degrees_of_freedom, 1)

    def test_reference_change_changes_only_common_constant(self):
        values, _ = solve_esd_network(["a", "b", "c"], [("a", "b"), ("b", "c")],
                                      [0.1, 0.2], reference="b")
        np.testing.assert_allclose(list(values.values()), [-0.1, 0, 0.2], atol=1e-15)
        self.assertTrue(np.isnan(values.standard_errors["a"]))
        self.assertEqual(values.standard_errors["b"], 0)

    def test_known_weights_produce_analytic_formal_variances(self):
        values, residuals = solve_esd_network(
            ["a", "b", "c"], [("a", "b"), ("b", "c")],
            [0.1, 0.2], weights=[100, 25])
        self.assertAlmostEqual(values.standard_errors["b"], 0.1)
        self.assertAlmostEqual(values.standard_errors["c"], math.sqrt(0.01 + 0.04))
        np.testing.assert_allclose(residuals, 0, atol=1e-15)

    def test_weighted_duplicate_measurements_match_weighted_mean(self):
        values, residuals = solve_esd_network(["a", "b"], [("a", "b"), ("a", "b")],
                                             [0.1, 0.3], weights=[3, 1])
        self.assertAlmostEqual(values["b"], 0.15)
        np.testing.assert_allclose(residuals, [0.05, -0.15], atol=1e-15)

    def test_cycle_inconsistency_is_reported(self):
        values, residuals = solve_esd_network(["a", "b", "c"],
                                             [("a", "b"), ("b", "c"), ("a", "c")],
                                             [1.0, 1.0, 3.0])
        np.testing.assert_allclose(residuals, [1 / 3, 1 / 3, -1 / 3], atol=1e-14)
        self.assertGreater(values.weighted_rms, 0.3)
        self.assertGreater(values.standard_errors["b"], 0)

    def test_disconnected_component_never_gets_arbitrary_reference(self):
        with self.assertRaises(ProcessingError) as raised:
            solve_esd_network(["a", "b", "c", "d"], [("a", "b"), ("c", "d")], [0.1, 0.2])
        self.assertEqual(raised.exception.code, "ESD_NETWORK_DISCONNECTED")

    def test_single_reference_is_well_defined(self):
        values, residuals = solve_esd_network(["a"], [], [])
        self.assertEqual(values, {"a": 0})
        self.assertEqual(residuals.size, 0)
        self.assertEqual(values.standard_errors, {"a": 0})

    def test_invalid_network_inputs(self):
        cases = [
            ([], [], [], None),
            (["a", "a"], [], [], None),
            (["a", "b"], [("a", "a")], [0.1], None),
            (["a", "b"], [("a", "c")], [0.1], None),
            (["a", "b"], [("a", "b")], [np.nan], None),
            (["a", "b"], [("a", "b")], [0.1], [0]),
            (["a", "b"], [("a", "b")], [0.1], [-1]),
            (["a", "b"], [("a", "b")], [0.1, 0.2], None),
        ]
        for dates, pairs, offsets, weights in cases:
            with self.subTest(dates=dates, pairs=pairs, offsets=offsets, weights=weights):
                with self.assertRaises(ProcessingError):
                    solve_esd_network(dates, pairs, offsets, weights)


if __name__ == "__main__":
    unittest.main()
