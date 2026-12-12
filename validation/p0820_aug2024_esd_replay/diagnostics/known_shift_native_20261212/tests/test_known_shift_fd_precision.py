"""Analytic regression for phase-derivative invariance under amplitude scale.

Imports only the validation runner; does not load engine modules or a DLL.
"""
import importlib.util
import os
from pathlib import Path
import unittest

import numpy as np


ROOT = Path(__file__).resolve().parents[1]
RUNNER = Path(os.environ.get("KNOWN_SHIFT_RUNNER_UNDER_TEST",
                            str(ROOT / "replay/run_native_known_shift.py")))
SPEC = importlib.util.spec_from_file_location("known_shift_fd_runner", RUNNER)
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


class FiniteDifferencePrecisionTests(unittest.TestCase):
    def test_phase_derivative_is_invariant_to_small_nonzero_amplitude(self):
        # An independent linear phase law has an exact central derivative k.
        # All endpoint DD values are representable in complex64. Their product
        # at amplitude 1e-30 underflows in complex64 but is safe in complex128.
        epsilon = 0.002
        k = np.array([-52.0, -7.651598245281508, 19.3])
        initial_phase = np.array([-0.2, 1.2, -2.0])
        amplitude = np.array([1.0, 1e-20, 1e-30])[:, None]
        minus = (amplitude * np.exp(1j * (initial_phase - k * epsilon))).astype(np.complex64)
        plus = (amplitude * np.exp(1j * (initial_phase + k * epsilon))).astype(np.complex64)

        actual = runner.finite_difference_sensitivity(minus, plus, epsilon)

        # The tolerance accounts for quantizing the independent endpoint phase
        # to complex64 before differencing across 0.004 px.
        expected = np.broadcast_to(k, actual.shape)
        np.testing.assert_allclose(actual, expected, rtol=0, atol=5e-5)
        np.testing.assert_allclose(actual, np.broadcast_to(actual[0], actual.shape),
                                   rtol=0, atol=5e-5)


if __name__ == "__main__":
    unittest.main()
