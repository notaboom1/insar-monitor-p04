"""Synthetic annotation support checks; no radar phase validation."""
from datetime import datetime, timedelta, timezone

import pytest

from insar_monitor.safe_validation import _burst_overlap_diagnostics


def overlap(left, right, offset, interval=1):
    start = datetime(2021, 1, 1, tzinfo=timezone.utc)
    return _burst_overlap_diagnostics(
        [start, start + timedelta(seconds=offset)], [left, right], interval,
    )


def test_common_time_and_range_support_with_fractional_row_offset():
    report = overlap(([0, 0, 0], [7, 7, 7]), ([4, 4], [7, 7]), 1.5)
    pair = report['pairs'][0]
    assert report['status'] == 'COMMON_VALID_SUPPORT_PRESENT'
    assert pair['common_azimuth_seconds'] == 1.5
    assert pair['equivalent_azimuth_lines'] == 1.5
    assert pair['max_common_range_samples'] == 4
    assert pair['common_support_sample_seconds'] == 6


@pytest.mark.parametrize('offset', [3, 4])
def test_touching_edges_and_temporal_gaps_have_no_common_support(offset):
    report = overlap(([0] * 3, [7] * 3), ([0] * 3, [7] * 3), offset)
    assert report['status'] == 'COMMON_VALID_SUPPORT_MISSING'
    assert report['pairs'][0]['common_support_sample_seconds'] == 0


def test_same_time_but_disjoint_range_samples_are_not_overlap():
    report = overlap(([0] * 3, [3] * 3), ([4] * 3, [7] * 3), 1)
    assert report['all_adjacent_pairs_have_common_valid_support'] is False
    assert report['pairs'][0]['common_azimuth_seconds'] == 0


def test_internal_invalid_rows_are_excluded_from_support():
    report = overlap(([0, -1, 0, -1], [7, -1, 7, -1]),
                     ([-1, 0, -1, 0], [-1, 7, -1, 7]), 0)
    assert report['status'] == 'COMMON_VALID_SUPPORT_MISSING'


def test_decimal_interval_does_not_create_false_overlap_at_touching_edges():
    report = overlap(([0] * 3, [7] * 3), ([0] * 3, [7] * 3), 0.3, interval=0.1)
    assert report['pairs'][0]['common_support_sample_seconds'] == 0


def test_every_adjacent_pair_must_have_support_and_single_burst_is_not_applicable():
    start = datetime(2021, 1, 1, tzinfo=timezone.utc)
    mask = ([0, 0], [7, 7])
    report = _burst_overlap_diagnostics(
        [start, start + timedelta(seconds=1), start + timedelta(seconds=5)],
        [mask, mask, mask], 1,
    )
    assert [pair['has_common_valid_support'] for pair in report['pairs']] == [True, False]
    assert report['all_adjacent_pairs_have_common_valid_support'] is False
    single = _burst_overlap_diagnostics([start], [mask], 1)
    assert single['status'] == 'NOT_APPLICABLE_SINGLE_BURST'
    assert single['all_adjacent_pairs_have_common_valid_support'] is None
    assert single['pairs'] == []
