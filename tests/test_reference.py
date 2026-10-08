"""Deterministic synthetic arrays test estimator behaviour, never presented as measurements."""
import numpy as np
import pytest
from insar_monitor.reference import capped_weights, weighted_median, reference_series, select_reference_network, ReferencePolicy


def test_weight_cap():
    weights = capped_weights([1000,1,1,1,1,1,1,1,1,1], .2)
    assert weights.max() <= .2+1e-12 and np.isclose(weights.sum(),1)


def test_impossible_weight_cap():
    with pytest.raises(ValueError): capped_weights([1,1], .2)


def test_equal_weight_median_even():
    assert weighted_median([1,2,3,4],[1,1,1,1]) == 2.5


def test_single_extreme_point_cannot_control_reference():
    d = np.zeros((10,12)); d[-1] = 1000
    r = reference_series(d, [1]*9+[1e9])
    assert r["reference_m"] == [0.0]*12


def test_missing_epoch_not_interpolated():
    d = np.zeros((10,12)); d[0,4] = np.nan
    r = reference_series(d, np.ones(10))
    assert r["reference_m"][4] is None and r["valid_point_count"][4] == 9


def data():
    t = np.linspace(0,3,24)
    common = .004*np.sin(t*2)
    d = np.tile(common,(12,1))
    xy = np.column_stack([np.arange(12)*10, np.zeros(12)])
    return d,t,xy,np.ones(12)*.9,np.ones(12)*.1


def test_candidate_screening_has_no_absolute_claim():
    result = select_reference_network(*data())
    assert result["status"] == "INTERNAL_REFERENCE_PROPOSED"
    assert result["external_stability_verified"] is False
    assert result["score_is_probability"] is False


def test_gauge_invariance_and_shared_subsidence_not_detectable():
    d,t,xy,c,da = data()
    a = select_reference_network(d,t,xy,c,da)
    shared_shift = -.03*t
    b = select_reference_network(d+shared_shift,t,xy,c,da)
    assert a["point_indices"] == b["point_indices"]
    assert a["internal_score"] == pytest.approx(b["internal_score"])
    assert np.allclose(np.array(b["reference_m"])-np.array(a["reference_m"]),shared_shift)
    assert b["datum_status"] == "INTERNAL_CONSENSUS_ONLY"


def test_outlier_point_excluded_not_force_zero():
    d,t,xy,c,da = data(); d[-1] += .1*t
    result = select_reference_network(d,t,xy,c,da)
    assert result["status"] == "INTERNAL_REFERENCE_PROPOSED"
    assert 11 not in result["point_indices"]


def test_no_candidates_unresolved():
    d,t,xy,c,da = data()
    result = select_reference_network(d,t,xy,np.zeros(12),da)
    assert result["status"] == "REFERENCE_UNRESOLVED"


def test_exclusion_mask_honoured():
    d,t,xy,c,da = data()
    mask = np.ones(12,bool); mask[-1] = False
    result = select_reference_network(d,t,xy,c,da,eligible_mask=mask)
    assert 11 not in result["point_indices"]


def test_displacement_inputs_not_mutated():
    d,t,xy,c,da = data(); before = d.copy()
    select_reference_network(d,t,xy,c,da)
    assert np.array_equal(d,before)


def test_holdout_failure_rejects_region():
    d,t,xy,c,da = data(); d[-1,18:] += np.arange(6)*.1
    result = select_reference_network(d,t,xy,c,da)
    assert result["status"] == "REFERENCE_UNRESOLVED"


def test_policy_invalid_weights_rejected():
    with pytest.raises(ValueError): ReferencePolicy(score_weights={"unsupported":1}).validate()


def test_time_order_validation():
    d,t,xy,c,da = data(); t[3] = t[2]
    with pytest.raises(ValueError): select_reference_network(d,t,xy,c,da)
