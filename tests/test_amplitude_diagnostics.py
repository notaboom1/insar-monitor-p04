import numpy as np
import pytest

from insar_monitor.amplitude_diagnostics import normalized_window_search


def test_shift_sign_and_gain_offset_invariance():
    rng = np.random.default_rng(41)
    template = rng.normal(size=(7, 9))
    search = rng.normal(size=(17, 19))
    # Centre residual +2 rows / -3 columns means top-left (7, 2).
    search[7:14, 2:11] = 5*template + 10
    result = normalized_window_search(template, search, np.ones(template.shape, bool), np.ones(search.shape, bool))
    assert result["best_residual_rows"] == 2
    assert result["best_residual_columns"] == -3
    assert result["best_ncc"] == pytest.approx(1)
    assert not result["best_at_search_boundary"]


def test_annotation_invalid_perfect_peak_excluded():
    rng = np.random.default_rng(42)
    a = rng.normal(size=(5, 5))
    b = rng.normal(size=(15, 15))
    b[:5, :5] = a
    mask = np.ones(b.shape, bool)
    mask[0, 0] = False
    result = normalized_window_search(a, b, np.ones(a.shape, bool), mask)
    assert (result["best_residual_rows"], result["best_residual_columns"]) != (-5, -5)
    assert result["eligible_candidates"] < 121


def test_flat_reference_is_not_a_match():
    r = normalized_window_search(np.ones((3, 3)), np.ones((7, 7)), np.ones((3, 3), bool), np.ones((7, 7), bool))
    assert r["status"] == "FLAT_REFERENCE"


def test_valid_zero_amplitude_is_not_nodata():
    a = np.arange(9, dtype=float).reshape(3, 3)
    result = normalized_window_search(a, a, np.ones(a.shape, bool), np.ones(a.shape, bool))
    assert result["eligible_candidates"] == 1
    assert result["best_ncc"] == pytest.approx(1)


def test_missing_support_and_nonfinite_windows_fail_explicitly():
    a = np.arange(9).reshape(3, 3)
    r = normalized_window_search(a, np.full((7, 7), np.nan), np.ones((3, 3), bool), np.ones((7, 7), bool))
    assert r["status"] == "NO_VALID_SECONDARY_WINDOW"
    mask = np.ones((3, 3), bool)
    mask[1, 1] = False
    assert normalized_window_search(a, a, mask, np.ones((3, 3), bool))["status"] == "INVALID_REFERENCE_SUPPORT"


def test_boundary_peak_is_marked():
    rng = np.random.default_rng(43)
    a = rng.normal(size=(3, 3))
    b = rng.normal(size=(7, 7))
    b[:3, 4:7] = a
    r = normalized_window_search(a, b, np.ones(a.shape, bool), np.ones(b.shape, bool))
    assert r["best_at_search_boundary"]


def test_oversized_even_and_nonboolean_inputs_refused():
    for a, b, am, bm in (
        (np.ones((3, 3)), np.ones((4, 4)), np.ones((3, 3), bool), np.ones((4, 4), bool)),
        (np.ones((3, 3)), np.ones((7, 7)), np.ones((3, 3)), np.ones((7, 7), bool)),
        (np.ones((257, 257)), np.ones((257, 257)), np.ones((257, 257), bool), np.ones((257, 257), bool)),
    ):
        with pytest.raises(ValueError):
            normalized_window_search(a, b, am, bm)


def test_large_finite_amplitude_does_not_overflow_correlation():
    a = np.arange(9, dtype=float).reshape(3, 3) * 1e300
    result = normalized_window_search(a, a, np.ones(a.shape, bool), np.ones(a.shape, bool))
    assert result["best_ncc"] == pytest.approx(1)


def test_complex_signal_is_refused_instead_of_discarding_phase():
    with pytest.raises(ValueError):
        normalized_window_search(np.ones((3, 3), complex), np.ones((3, 3)), np.ones((3, 3), bool), np.ones((3, 3), bool))


def test_work_budget_refuses_before_scanning_candidates():
    a = np.arange(9).reshape(3, 3)
    result = normalized_window_search(a, np.ones((7, 7)), np.ones((3, 3), bool),
                                      np.ones((7, 7), bool), max_element_visits=100)
    assert result["status"] == "WORK_BUDGET_EXCEEDED"
    assert result["estimated_element_visits"] == 225
    assert result["candidate_windows_evaluated"] == 0
    assert result["elapsed_seconds"] >= 0
    assert "sampled_peak_rss_bytes" in result


def test_expired_deadline_stops_search():
    import time
    a = np.arange(9).reshape(3, 3)
    result = normalized_window_search(a, np.ones((7, 7)), np.ones((3, 3), bool),
                                      np.ones((7, 7), bool), deadline=time.monotonic() - 1)
    assert result["status"] == "DEADLINE_EXCEEDED"


def test_largest_allowed_search_is_rejected_by_work_budget_before_scan():
    a = np.arange(255 * 255, dtype=float).reshape(255, 255)
    b = np.zeros((511, 511))
    result = normalized_window_search(a, b, np.ones(a.shape, bool), np.ones(b.shape, bool))
    assert result["status"] == "WORK_BUDGET_EXCEEDED"
    assert result["estimated_element_visits"] == 257 * 257 * 255 * 255
    assert result["candidate_windows_evaluated"] == 0
