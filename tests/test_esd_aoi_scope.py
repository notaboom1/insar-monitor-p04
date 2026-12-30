from types import SimpleNamespace
import numpy as np
from isce2_s1.coregistration import _esd_roi_mask


def test_radar_overlap_requires_both_bursts_inside():
    m = SimpleNamespace(rows=np.array([1, 2, 3, 4]), columns=np.array([1, 2, 3, 4]))
    mask = _esd_roi_mask({"space": "radar", "window": [1, 4, 1, 4]}, m,
                         np.array([1, 4, 3, 4]), np.array([1, 2, 3, 4]))
    np.testing.assert_array_equal(mask, [True, False, True, False])
