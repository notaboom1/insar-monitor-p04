import json

import pytest

from isce2_s1.esd_auto_prior import _envelope
from isce2_s1.errors import ProcessingError


def test_range_screen_records_reason_without_relaxing_gate():
    observations = [dict(secondary_shift=0.1, interpolation_error=0.001,
                         reference_range_shift=0.2, range_interpolation_error=0.001)
                    for _ in range(12)]
    with pytest.raises(ProcessingError) as error:
        _envelope(observations, 0.5, 0.01)
    assert error.value.code == "ESD_AUTO_PRIOR_UNRELIABLE"
    screen = error.value.esd_diagnostics["range_screen"]
    assert "nonzero_offset" in screen["reasons"]
    assert screen["center_pixels"] == pytest.approx(0.2)
    assert screen["absolute_limit_pixels"] == 0.5
    json.dumps(error.value.esd_diagnostics, allow_nan=False)


def test_range_holdout_and_half_pixel_limit_remain_blocking():
    observations = [dict(secondary_shift=0.1, interpolation_error=0.001,
                         reference_range_shift=(-1 if i % 2 else 1) * 0.49,
                         range_interpolation_error=0.001) for i in range(12)]
    with pytest.raises(ProcessingError) as error:
        _envelope(observations, 0.5, 0.01)
    reasons = error.value.esd_diagnostics["range_screen"]["reasons"]
    assert "half_pixel_limit" in reasons
    assert "holdout_disagreement" in reasons


def test_rejected_screen_retains_bounded_json_safe_patch_evidence():
    observations = [dict(burst=1, row=i, column=20, correlation=0.2,
                         secondary_shift=0.1, interpolation_error=0.001,
                         reference_range_shift=(-1 if i % 2 else 1) * 0.49,
                         range_interpolation_error=float('nan') if i == 0 else 0.001)
                    for i in range(12)]
    with pytest.raises(ProcessingError) as error:
        _envelope(observations, 0.5, 0.01)
    patches = error.value.esd_diagnostics['patches']
    assert len(patches) == 12
    assert patches[0]['range_interpolation_error'] is None
    assert patches[1]['reference_range_shift'] == -0.49
    json.dumps(error.value.esd_diagnostics, allow_nan=False)


def test_too_few_patches_retains_evidence():
    with pytest.raises(ProcessingError) as error:
        _envelope([dict(burst=1, row=3, correlation=0.4)], 0.5, 0.01)
    assert error.value.esd_diagnostics['patches'][0]['row'] == 3
