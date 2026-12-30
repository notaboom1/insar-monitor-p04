import numpy as np
from isce2_s1 import esd_auto_prior as auto


def test_sarproz_amplitude_threshold_and_raw_correlation():
    assert auto.MIN_AMPLITUDE_CORRELATION == 0.3
    rng = np.random.default_rng(9)
    py, px = auto.AZ_SEARCH + 2, auto.RANGE_SEARCH + 2
    ref = rng.uniform(0.1, 3, (48, 64))
    secondary = rng.uniform(0.1, 3, (48+2*py, 64+2*px))
    secondary[py:py+48, px:px+64] = ref
    result = auto._patch_shift(ref, secondary, np.ones_like(secondary, bool), min_samples=256)
    assert result is not None
    assert result['amplitude_correlation'] > 0.99
