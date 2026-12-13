"""Regression for the primitive Java DD phase convention at zero amplitude."""
from pathlib import Path
import importlib.util
import math
import os
import sys
import unittest

import numpy as np

sys.dont_write_bytecode = True
path=Path(os.environ.get(
    "DENSE_EXPORTER_UNDER_TEST",
    str(Path(__file__).resolve().parents[1]/"validation/p0820_aug2024_esd_replay/prepare_dense_overlap_block4.py"),
))
spec=importlib.util.spec_from_file_location("dense_exporter",path)
module=importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class PrimitiveSignedZeroTests(unittest.TestCase):
    def test_ifg_preserves_negative_real_zero(self):
        value=module.ifg(np.array([0]),np.array([0]),np.array([-1.0]),np.array([-1.0]))
        self.assertTrue(np.signbit(value.real[0]))
        self.assertFalse(np.signbit(value.imag[0]))

    def test_two_primitive_products_keep_pi_phase_at_zero_dd(self):
        top=module.ifg(np.array([1]),np.array([-1]),np.array([1.0]),np.array([0.0]))
        bottom=module.ifg(np.array([0]),np.array([0]),np.array([-1.0]),np.array([-1.0]))
        dd=module.ifg(top.real,top.imag,bottom.real,bottom.imag)
        # These are the outcomes of Java's component operations, not a
        # scientific definition of phase for a zero-amplitude sample.
        self.assertTrue(np.signbit(dd.real[0]))
        self.assertFalse(np.signbit(dd.imag[0]))
        self.assertEqual(float(np.angle(dd)[0]),math.pi)

    def test_nonzero_complex_product_stays_unchanged(self):
        first=np.array([1-1j,3+4j,-2+5j])
        second=np.array([2+3j,4-2j,1+2j])
        actual=module.ifg(first.real,first.imag,second.real,second.imag)
        expected=np.array([-1-5j,4+22j,8+9j])
        np.testing.assert_array_equal(actual,expected)


if __name__ == "__main__":
    unittest.main()
