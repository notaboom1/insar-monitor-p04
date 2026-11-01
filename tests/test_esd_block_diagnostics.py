import math

import pytest

from insar_monitor.esd_block_diagnostics import summarize_esd_blocks


def blocks(shifts,weights):
    return [{"overlapIndex":0,"blockIndex":i,"azimuthShift":s,"weight":w}
            for i,(s,w) in enumerate(zip(shifts,weights))]


def test_weighted_aggregation_and_deletion_preserve_signs():
    report=summarize_esd_blocks(blocks([-2.,4.],[3.,1.]))
    assert report["weighted_block_mean_pixels"] == pytest.approx(-.5)
    assert report["weighted_block_rms_spread_pixels"] == pytest.approx(math.sqrt(6.75))
    assert report["weight_concentration_equivalent_blocks"] == pytest.approx(1.6)
    assert report["leave_one_block_out_mean_range_pixels"] == [-2.,4.]


def test_zero_weight_outlier_does_not_enter_statistics():
    report=summarize_esd_blocks(blocks([1.,3.,900.],[1.,1.,0.]))
    assert report["zero_weight_blocks"] == 1
    assert report["weighted_block_mean_pixels"] == 2.
    assert report["positive_weight_shift_range_pixels"] == [1.,3.]
    assert len(report["leave_one_block_out"]) == 2


def test_no_positive_support_is_not_zero_success():
    report=summarize_esd_blocks(blocks([0.,0.],[0.,0.]))
    assert report["status"] == "NO_POSITIVE_WEIGHT_ESD_BLOCKS"
    assert report["weighted_block_mean_pixels"] is None
    assert report["leave_one_block_out_mean_range_pixels"] is None


def test_one_supported_block_has_no_deletion_range():
    report=summarize_esd_blocks(blocks([1.,2.],[0.,1.]))
    assert report["status"] == "ONLY_ONE_POSITIVE_WEIGHT_ESD_BLOCK"
    assert report["weighted_block_mean_pixels"] == 2.
    assert report["leave_one_block_out"] == []


def test_dominant_weight_deletion_retains_small_supported_block():
    report=summarize_esd_blocks(blocks([2.,-3.],[1e300,1e-300]))
    assert report["leave_one_block_out_mean_range_pixels"] == [-3.,2.]


@pytest.mark.parametrize("field,value",[("weight",-1.),("weight",float("nan")),
    ("azimuthShift",float("inf")),("azimuthShift",True),("blockIndex",True),
    ("overlapIndex",-1),("weight",None)])
def test_invalid_native_records_fail(field,value):
    record=blocks([1.],[1.])
    record[0][field]=value
    with pytest.raises(ValueError):summarize_esd_blocks(record)


def test_duplicate_identity_fails():
    record=blocks([1.],[1.])
    with pytest.raises(ValueError):summarize_esd_blocks(record+record)


def test_empty_support_fails():
    with pytest.raises(ValueError):summarize_esd_blocks([])
