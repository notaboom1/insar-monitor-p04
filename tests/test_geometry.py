"""Analytical test cases, not actual observed deformation values."""
import numpy as np
import pytest
from insar_monitor.geometry import los_unit_vector, invert_los, referenced_covariance


def geometries():
    return np.array([los_unit_vector(38, 347), los_unit_vector(38, 193)])


def test_heading_signs_and_unit_norm():
    a, d = geometries()
    assert a[0] < 0 < d[0] and a[1] < 0 and d[1] < 0
    assert np.allclose(np.linalg.norm([a,d], axis=1), 1)


def test_left_look_flips_horizontal_only():
    right = los_unit_vector(40, 350, "right")
    left = los_unit_vector(40, 350, "left")
    assert np.allclose(right[:2], -left[:2]) and right[2] == left[2]


@pytest.mark.parametrize("eu", [[0, .02], [0, -.037], [.015, -.037], [-.02, .01]])
def test_recovers_east_up_without_sign_clipping(eu):
    vectors = geometries()
    y = vectors[:, [0,2]] @ np.asarray(eu)
    result = invert_los(y, vectors, np.eye(2)*1e-6)
    assert np.allclose([result.east_m, result.up_m], eu, atol=1e-12)
    assert result.degrees_of_freedom == 0


def test_conditional_covariance_closed_form():
    v = geometries(); c = np.array([[4e-6, 1e-6], [1e-6, 9e-6]])
    out = invert_los([.01,.02], v, c)
    ai = np.linalg.inv(v[:, [0,2]])
    assert np.allclose(out.conditional_covariance_eu_m2, ai@c@ai.T)


def test_north_component_leakage_is_exposed():
    v = geometries()
    truth = np.array([.015,.02,-.04])
    out = invert_los(v@truth, v, np.eye(2)*1e-6)
    assert np.allclose(np.array([out.east_m,out.up_m])-truth[[0,2]], out.north_sensitivity*truth[1])
    assert "Conditional" in out.uncertainty_scope


def test_external_north_correction_and_uncertainty():
    v = geometries(); truth = np.array([.015,.02,-.04])
    out = invert_los(v@truth, v, np.eye(2)*1e-6, north_m=.02, north_sigma_m=.004)
    assert np.allclose([out.east_m,out.up_m],truth[[0,2]])
    assert np.trace(out.covariance_eu_m2) > np.trace(out.conditional_covariance_eu_m2)


def test_duplicate_geometry_rejected():
    v = np.array([los_unit_vector(38,347)]*2)
    with pytest.raises(ValueError, match="Rank-deficient"): invert_los([0,0],v,np.eye(2))


def test_ill_conditioned_geometry_rejected():
    v = np.array([los_unit_vector(38,347),los_unit_vector(38,346.99)])
    with pytest.raises(ValueError): invert_los([0,0],v,np.eye(2),max_condition=100)


@pytest.mark.parametrize("cov", [np.zeros((2,2)), [[1,2],[2,1]], [[1,.5],[0,1]]])
def test_invalid_covariance_rejected(cov):
    with pytest.raises(ValueError): invert_los([0,0],geometries(),cov)


def test_missing_data_not_filled():
    with pytest.raises(ValueError): invert_los([np.nan,0],geometries(),np.eye(2))


def test_unit_vector_validation():
    with pytest.raises(ValueError): invert_los([0,0],geometries()*2,np.eye(2))


def test_incidence_validation():
    with pytest.raises(ValueError): los_unit_vector(0, 347)


def test_referencing_preserves_cross_covariance():
    p = np.eye(3)*4; r = np.eye(3)*2; cross = np.eye(3)
    assert np.allclose(referenced_covariance(p,r,cross),np.eye(3)*4)


def test_impossible_joint_covariance_rejected():
    with pytest.raises(ValueError): referenced_covariance(np.eye(2),np.eye(2),np.eye(2)*3)
