"""Native ICU topology, gauges, containment and resource tests using synthetic data."""
from __future__ import annotations

import ctypes
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest import mock

import numpy as np
from numpy.testing import assert_allclose, assert_array_equal

from isce2_s1.errors import CancelledError, ProcessingError
from isce2_s1.icu import icu_unwrap, _library, _Config, _Stats, _Cancel, _F, _B, _U
from isce2_s1.phase import wrap_phase


def native_icu_available():
    try:
        _library()
        return True
    except ProcessingError as exc:
        if exc.code == "ICU_NOT_BUILT":
            return False
        raise


class ICUInputTests(unittest.TestCase):
    def setUp(self):
        self.phase = np.zeros((32, 40))
        self.quality = np.ones_like(self.phase)

    def assert_code(self, code, *args, **kwargs):
        with self.assertRaises(ProcessingError) as ctx:
            icu_unwrap(*args, **kwargs)
        self.assertEqual(ctx.exception.code, code)

    def test_shapes_and_dtypes_rejected(self):
        self.assert_code("UNWRAP_SHAPE", [1, 2], [1, 1])
        self.assert_code("UNWRAP_SHAPE", np.zeros((1, 6)), np.ones((1, 6)))
        self.assert_code("UNWRAP_SHAPE", self.phase.astype(complex), self.quality)
        self.assert_code("UNWRAP_SHAPE", self.phase, np.ones((2, 3)))
        self.assert_code("UNWRAP_DATA", self.phase.astype(object), self.quality)
        self.assert_code("MASK_SHAPE", self.phase, self.quality, valid=np.ones((3, 4)))

    def test_configuration_has_bounded_finite_parameters(self):
        for options in [dict(num_trees=True), dict(num_trees=0), dict(num_trees=65),
                        dict(max_branch_length=257), dict(max_branch_length=1.5),
                        dict(pixel_spacing_ratio=0), dict(pixel_spacing_ratio=np.nan),
                        dict(minimum_coherence=1.1), dict(minimum_coherence=-.1),
                        dict(minimum_component_pixels=0), dict(seed=-1),
                        dict(seed=2**32), dict(memory_limit_mb=np.inf),
                        dict(max_pixels=0), dict(cancelled=True)]:
            with self.subTest(options=options):
                self.assert_code("UNWRAP_CONFIG", self.phase, self.quality, **options)

    def test_resource_guard_precedes_native_loading(self):
        with mock.patch("isce2_s1.icu._library") as load:
            self.assert_code("UNWRAP_RESOURCE_LIMIT", self.phase, self.quality, max_pixels=100)
            self.assert_code("UNWRAP_RESOURCE_LIMIT", self.phase, self.quality, memory_limit_mb=.001)
            load.assert_not_called()

    def test_cancelled_before_native_loading(self):
        with mock.patch("isce2_s1.icu._library") as load:
            self.assert_code("CANCELLED", self.phase, self.quality, cancelled=lambda: True)
            load.assert_not_called()

    def test_native_missing_does_not_change_algorithms(self):
        with mock.patch("isce2_s1.icu._native._load", return_value=None):
            self.assert_code("ICU_NOT_BUILT", self.phase, self.quality)


@unittest.skipUnless(native_icu_available(), "Build the packaged ICU native library first")
class ICUNativeTests(unittest.TestCase):
    def unwrap(self, phase, coherence=None, **options):
        if coherence is None:
            coherence = np.full(np.shape(phase), .9)
        return icu_unwrap(phase, coherence, **options)

    def check_solution(self, result, phase, input_mask=None):
        good = result.components > 0
        self.assertTrue(np.any(good))
        self.assertEqual(result.phase.dtype, np.float32)
        self.assertEqual(result.components.dtype, np.uint32)
        self.assertEqual(result.branch_cuts.dtype, bool)
        self.assertTrue(np.all(np.isnan(result.phase[~good])))
        self.assertFalse(np.any(good & result.branch_cuts))
        if input_mask is not None:
            self.assertFalse(np.any(good & ~input_mask))
        self.assertEqual(result.inconsistent_edges, 0)
        tolerance = 5e-6 + np.max(np.abs(result.phase[good])) * 2e-7
        self.assertLess(np.max(np.abs(wrap_phase(result.phase[good] - phase[good]))), tolerance)
        # Check loop-free, integer-consistent edges on exactly the published support.
        for a, b in [((slice(None, -1), slice(None)), (slice(1, None), slice(None))),
                     ((slice(None), slice(None, -1)), (slice(None), slice(1, None)))]:
            edges = (result.components[a] > 0) & (result.components[a] == result.components[b])
            error = result.phase[b] - result.phase[a] - wrap_phase(phase[b] - phase[a])
            self.assertTrue(np.all(np.abs(error[edges]) < tolerance))
        self.assertFalse(result.diagnostics["scientific_acceptance"])

    def test_multifringe_ramp_recovers_known_phase(self):
        y, x = np.mgrid[:72, :96]
        truth = .3 + .12*x + .18*y
        result = self.unwrap(truth)
        self.check_solution(result, truth)
        assert_allclose(result.phase, truth, atol=3e-6)
        self.assertEqual(result.component_count, 1)
        self.assertEqual(result.residue_count, 0)
        self.assertFalse(result.branch_cuts.any())

    def test_residue_dipole_is_unwrapped_with_explicit_cuts(self):
        y, x = np.mgrid[:96, :128]
        phase = np.arctan2(y-40.5, x-43.5) - np.arctan2(y-55.5, x-77.5)
        result = self.unwrap(phase, max_branch_length=64, num_trees=3)
        self.assertGreaterEqual(result.residue_count, 2)
        self.assertGreater(np.count_nonzero(result.branch_cuts), 0)
        self.check_solution(result, phase)
        self.assertGreater(np.count_nonzero(result.components), phase.size*.9)

    def test_unbalanced_interior_residue_is_grounded_after_bounded_search(self):
        y, x = np.mgrid[:96, :128]
        phase = np.arctan2(y-47.5, x-63.5)
        result = self.unwrap(phase, max_branch_length=3, num_trees=1)
        self.assertEqual(result.residue_count, 1)
        self.check_solution(result, phase)
        boundary = np.r_[result.branch_cuts[0], result.branch_cuts[-1],
                         result.branch_cuts[:, 0], result.branch_cuts[:, -1]]
        self.assertTrue(boundary.any())

    def test_winding_around_masked_hole_requires_cuts_even_without_valid_cell_residue(self):
        y, x = np.mgrid[:96, :128]
        phase = np.arctan2(y-47.5, x-63.5)
        mask = (x-63.5)**2 + (y-47.5)**2 > 100
        result = self.unwrap(phase, valid=mask, max_branch_length=8)
        self.assertEqual(result.residue_count, 0)
        self.assertGreater(result.diagnostics["algorithm_residue_count"], 0)
        self.check_solution(result, phase, mask)

    def test_masks_thresholds_and_zero_phase_keep_their_meaning(self):
        phase = np.zeros((32, 48))
        quality = np.ones_like(phase)
        quality[:, 20:24] = .1
        quality[3:8, 3:8] = np.nan
        mask = np.isfinite(quality) & (quality >= .3)
        result = self.unwrap(phase, quality, minimum_component_pixels=1)
        self.check_solution(result, phase, mask)
        self.assertEqual(result.component_count, 2)
        self.assertTrue(np.all(result.phase[result.components > 0] == 0))
        self.assertEqual(np.count_nonzero(result.components), np.count_nonzero(mask))

    def test_zero_threshold_does_not_cross_invalid_pixels(self):
        phase = np.zeros((20, 40)); quality = np.zeros_like(phase)
        valid = np.ones_like(phase, bool); valid[:, 19:21] = False
        result = self.unwrap(phase, quality, valid=valid, minimum_coherence=0, minimum_component_pixels=1)
        self.check_solution(result, phase, valid)
        self.assertEqual(result.component_count, 2)
        self.assertEqual(np.count_nonzero(result.components), np.count_nonzero(valid))

    def test_more_than_255_independent_components(self):
        phase = np.zeros((64, 64)); mask = np.zeros_like(phase, bool)
        mask[::2, ::2] = True
        result = self.unwrap(phase, valid=mask, minimum_component_pixels=1)
        self.assertEqual(result.component_count, 1024)
        self.assertEqual(result.components.max(), 1024)
        self.check_solution(result, phase, mask)

    def test_component_size_filter_is_applied_after_topology(self):
        phase = np.zeros((30, 40)); mask = np.zeros_like(phase, bool)
        mask[2:6, 2:6] = True
        mask[14:16, 20:22] = True
        result = self.unwrap(phase, valid=mask, minimum_component_pixels=8)
        self.assertEqual(result.component_count, 1)
        self.assertEqual(np.count_nonzero(result.components), 16)
        self.assertTrue(np.all(result.components[14:16, 20:22] == 0))

    def test_independent_gauges_are_anchored_to_highest_coherence_pixel(self):
        y, x = np.mgrid[:30, :48]
        phase = .27*y+.35*x
        mask = np.ones_like(phase, bool); mask[:, 22:26] = False
        quality = np.full_like(phase, .8)
        quality[25, 18] = .99; quality[21, 42] = .98
        result = self.unwrap(phase, quality, valid=mask)
        self.assertEqual(result.component_count, 2)
        for point in [(25, 18), (21, 42)]:
            self.assertAlmostEqual(float(result.phase[point]), float(wrap_phase(phase[point])), places=5)
        self.check_solution(result, phase, mask)

    def test_cancellation_during_native_work_does_not_poison_next_call(self):
        count = 0
        def cancelled():
            nonlocal count
            count += 1
            return count >= 9
        phase = np.zeros((64, 96))
        with self.assertRaises(CancelledError):
            self.unwrap(phase, cancelled=cancelled)
        self.assertGreaterEqual(count, 9)
        self.assertEqual(self.unwrap(phase).component_count, 1)

    def test_callback_exception_is_not_swallowed_by_ctypes(self):
        count = 0
        def cancelled():
            nonlocal count
            count += 1
            if count >= 9:
                raise RuntimeError("host callback failed")
            return False
        with self.assertRaisesRegex(RuntimeError, "host callback failed"):
            self.unwrap(np.zeros((64, 96)), cancelled=cancelled)
        self.assertEqual(self.unwrap(np.zeros((16, 16))).component_count, 1)

    def test_concurrent_calls_have_independent_native_state(self):
        y, x = np.mgrid[:40, :50]
        phase = .11*y+.19*x
        def operation(offset):
            return self.unwrap(phase+offset).phase
        expected = [operation(value) for value in (0., .2, .4)]
        with ThreadPoolExecutor(max_workers=3) as executor:
            results = list(executor.map(operation, (0., .2, .4)))
        for a, b in zip(expected, results):
            assert_array_equal(a, b)

    def test_empty_and_invalid_coherence_fail_explicitly(self):
        phase = np.zeros((16, 16)); quality = np.zeros_like(phase)
        with self.assertRaises(ProcessingError) as ctx:
            self.unwrap(phase, quality)
        self.assertEqual(ctx.exception.code, "UNWRAP_EMPTY")
        quality[:] = 1.1
        with self.assertRaises(ProcessingError) as ctx:
            self.unwrap(phase, quality)
        self.assertEqual(ctx.exception.code, "UNWRAP_COHERENCE")

    def test_native_bad_abi_returns_error_instead_of_terminating_process(self):
        lib, _ = _library()
        shape = (8, 8)
        phase = np.zeros(shape, np.float32); quality = np.ones(shape, np.float32)
        valid = np.ones(shape, np.uint8); out = np.empty(shape, np.float32)
        labels = np.empty(shape, np.uint32); cuts = np.empty(shape, np.uint8)
        cfg = _Config(ctypes.sizeof(_Config), 999, 1, 8, 1., .3, 1, 0, 64*1024**2)
        stats = _Stats(); error = ctypes.create_string_buffer(512)
        status = lib.s1_icu_unwrap(*shape, phase.ctypes.data_as(_F), quality.ctypes.data_as(_F),
            valid.ctypes.data_as(_B), ctypes.byref(cfg), out.ctypes.data_as(_F),
            labels.ctypes.data_as(_U), cuts.ctypes.data_as(_B), ctypes.byref(stats),
            _Cancel(), None, error, len(error))
        self.assertEqual(status, 1)
        self.assertIn(b"ABI", error.value)
        self.assertEqual(self.unwrap(np.zeros(shape)).component_count, 1)


if __name__ == "__main__":
    unittest.main()
