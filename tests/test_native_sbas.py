"""Explicitly synthetic analytical tests; no generated production InSAR products."""
import numpy as np
import pytest

from insar_monitor.processing.native_sbas import (
    NativeSBASContractError,
    build_design_matrix,
    fit_linear_velocity,
    fundamental_cycle_closures,
    fundamental_cycle_matrix,
    invert_pixel,
)


PAIRS = np.array([[0, 1], [1, 2], [0, 2]])


def test_triangle_ols_has_analytic_solution_and_residual_variance():
    result = invert_pixel([1.0, 1.0, 2.3], PAIRS, 3)
    assert result.status == "SOLVED"
    np.testing.assert_allclose(result.timeseries_m, [0, 1.1, 2.2], atol=2e-15)
    np.testing.assert_allclose(result.residual_m, [-0.1, -0.1, 0.1], atol=2e-15)
    np.testing.assert_allclose(result.covariance_m2, [[0, 0, 0], [0, .02, .01], [0, .01, .02]], atol=1e-15)
    assert result.variance_scale == pytest.approx(.03)
    assert result.residual_rms_m == pytest.approx(.1)
    assert result.rank == 2 and result.dof == 1
    assert result.chi_square is None


def test_correlated_gls_matches_independent_single_closure_projection():
    c = np.array([[4, 1, .5], [1, 9, 2], [.5, 2, 16]], dtype=float) * 1e-4
    y = np.array([.01, .02, .035])
    cycle = np.array([1, 1, -1.0])
    denominator = cycle @ c @ cycle
    expected_residual = (c @ cycle) * (cycle @ y) / denominator
    projection = np.eye(3) - np.outer(c @ cycle, cycle) / denominator
    transform = projection[[0, 2], :]
    expected_covariance = transform @ c @ transform.T
    result = invert_pixel(y, PAIRS, 3, covariance_m2=c, uncertainty_mode="provided")
    assert result.status == "SOLVED"
    np.testing.assert_allclose(result.timeseries_m[1:], (y-expected_residual)[[0, 2]], atol=1e-16)
    np.testing.assert_allclose(result.residual_m, expected_residual, atol=1e-16)
    np.testing.assert_allclose(result.covariance_m2[1:, 1:], expected_covariance, rtol=1e-13)
    assert result.chi_square == pytest.approx((cycle @ y)**2 / denominator)
    assert result.variance_scale == 1
    diagonal = invert_pixel(y, PAIRS, 3, covariance_m2=np.diag(c), uncertainty_mode="provided")
    assert not np.allclose(result.covariance_m2, diagonal.covariance_m2, rtol=1e-3, atol=0)


def test_mask_selects_covariance_rows_and_columns_without_imputation():
    pairs = np.array([[0, 1], [1, 2], [2, 3], [0, 3]])
    covariance = np.diag([1., 2., 3., 4.]) + .5*np.ones((4, 4))
    used = np.array([True, False, True, True])
    result = invert_pixel([1, np.nan, 3, 6], pairs, 4, valid=used,
                          covariance_m2=covariance, uncertainty_mode="provided")
    transform = np.array([[1, 0, 0], [0, -1, 1], [0, 0, 1]])
    expected = transform @ covariance[np.ix_(used, used)] @ transform.T
    assert result.status == "SOLVED" and result.dof == 0
    np.testing.assert_allclose(result.timeseries_m, [0, 1, 3, 6], atol=3e-15)
    np.testing.assert_allclose(result.covariance_m2[1:, 1:], expected, atol=1e-14)
    assert np.isnan(result.residual_m[1])
    np.testing.assert_array_equal(result.used_mask, used)


def test_pair_permutation_preserves_solution_and_covariance():
    y = np.array([1, 1, 2.3])
    c = np.array([[4, 1, .5], [1, 9, 2], [.5, 2, 16]])
    permutation = [2, 0, 1]
    first = invert_pixel(y, PAIRS, 3, covariance_m2=c, uncertainty_mode="provided")
    second = invert_pixel(y[permutation], PAIRS[permutation], 3,
                          covariance_m2=c[np.ix_(permutation, permutation)], uncertainty_mode="provided")
    np.testing.assert_allclose(first.timeseries_m, second.timeseries_m, atol=1e-14)
    np.testing.assert_allclose(first.covariance_m2, second.covariance_m2, atol=1e-14)
    np.testing.assert_allclose(first.residual_m[permutation], second.residual_m, atol=1e-14)


def test_reference_change_transforms_the_entire_covariance():
    original = invert_pixel([1, 1, 2.3], PAIRS, 3, covariance_m2=[1, 2, 3], uncertainty_mode="provided")
    rereferenced = invert_pixel([1, 1, 2.3], PAIRS, 3, 1,
                                covariance_m2=[1, 2, 3], uncertainty_mode="provided")
    contrast = np.eye(3) - np.ones((3, 1)) @ np.array([[0, 1, 0]])
    np.testing.assert_allclose(rereferenced.timeseries_m, contrast @ original.timeseries_m, atol=1e-14)
    np.testing.assert_allclose(rereferenced.covariance_m2,
                               contrast @ original.covariance_m2 @ contrast.T, atol=1e-14)
    np.testing.assert_array_equal(rereferenced.covariance_m2[1], [0, 0, 0])


def test_tree_has_no_residual_derived_uncertainty():
    tree = PAIRS[:2]
    result = invert_pixel([1, 2], tree, 3)
    assert result.status == "SOLVED" and result.dof == 0
    np.testing.assert_allclose(result.timeseries_m, [0, 1, 3], atol=2e-15)
    assert result.covariance_m2 is None and result.variance_scale is None
    provided = invert_pixel([1, 2], tree, 3, covariance_m2=[4, 9], uncertainty_mode="provided")
    np.testing.assert_allclose(provided.covariance_m2, [[0, 0, 0], [0, 4, 4], [0, 4, 13]], atol=1e-14)


def test_zero_is_valid_data_and_does_not_erase_known_uncertainty():
    result = invert_pixel([0, 0, 0], PAIRS, 3, covariance_m2=[1, 1, 1], uncertainty_mode="provided")
    assert result.status == "SOLVED" and result.used_mask.all()
    np.testing.assert_array_equal(result.timeseries_m, [0, 0, 0])
    assert result.covariance_m2[1, 1] == pytest.approx(2/3)


@pytest.mark.parametrize("used,status,rank", [
    ([True, False, False], "DISCONNECTED", 1),
    ([False, False, False], "NO_DATA", 0),
])
def test_per_pixel_graph_failure_produces_nodata(used, status, rank):
    result = invert_pixel([1, np.nan, np.nan], PAIRS, 3, valid=used)
    assert result.status == status and result.rank == rank
    assert np.isnan(result.timeseries_m).all()
    assert np.isnan(result.residual_m).all()
    assert result.covariance_m2 is None


def test_empty_stack_is_nodata_and_design_is_well_shaped():
    assert build_design_matrix([], 3).shape == (0, 2)
    assert invert_pixel([], [], 3).status == "NO_DATA"


def test_ill_conditioned_weighted_design_is_not_regularized():
    result = invert_pixel([1, 1, 2], PAIRS, 3, covariance_m2=[1e-24, 1, 1e24],
                          uncertainty_mode="provided")
    assert result.status == "ILL_CONDITIONED"
    assert result.condition > 1e8
    assert np.isnan(result.timeseries_m).all()
    assert result.covariance_m2 is None


def test_no_uncertainty_mode_does_not_invent_covariance():
    result = invert_pixel([1, 1, 2.3], PAIRS, 3, uncertainty_mode="none")
    assert result.status == "SOLVED"
    assert result.covariance_m2 is None and result.variance_scale is None
    assert result.chi_square is None


@pytest.mark.parametrize("pairs", [
    [[1, 0]], [[0, 0]], [[0, 3]], [[0, 1], [0, 1]], [[0., 1.]], [[0, True]], [[0, None]],
])
def test_pair_identity_is_strict(pairs):
    with pytest.raises(NativeSBASContractError):
        build_design_matrix(pairs, 3)


@pytest.mark.parametrize("covariance", [
    [1, 0, 1], [1, -1, 1], [1, np.nan, 1],
    [[1, 2, 0], [2, 1, 0], [0, 0, 1]],
    [[1, 0, 0], [0, 0, 0], [0, 0, 1]],
    [[1, .1, 0], [0, 1, 0], [0, 0, 1]],
])
def test_invalid_covariance_is_not_repaired(covariance):
    with pytest.raises(NativeSBASContractError):
        invert_pixel([1, 1, 2], PAIRS, 3, covariance_m2=covariance, uncertainty_mode="provided")


def test_unknown_or_ambiguous_uncertainty_is_rejected():
    with pytest.raises(NativeSBASContractError, match="COVARIANCE_REQUIRED"):
        invert_pixel([1, 1, 2], PAIRS, 3, uncertainty_mode="provided")
    with pytest.raises(NativeSBASContractError, match="COVARIANCE_MODE"):
        invert_pixel([1, 1, 2], PAIRS, 3, covariance_m2=[1, 1, 1])
    with pytest.raises(NativeSBASContractError, match="UNCERTAINTY_MODE"):
        invert_pixel([1, 1, 2], PAIRS, 3, uncertainty_mode="automatic")


def test_nonfinite_unmasked_observation_and_numeric_masks_are_rejected():
    with pytest.raises(NativeSBASContractError, match="OBSERVATION_NONFINITE"):
        invert_pixel([1, np.nan, 2], PAIRS, 3)
    with pytest.raises(NativeSBASContractError, match="MASK_INVALID"):
        invert_pixel([1, 1, 2], PAIRS, 3, valid=[1, 1, 1])
    with pytest.raises(NativeSBASContractError, match="MASK_INVALID"):
        invert_pixel([1, 1, 2], PAIRS, 3, valid=[[True], [True, False]])


@pytest.mark.parametrize("limit", [1, True, "1e8", float("inf"), 10**1000])
def test_condition_limit_is_a_finite_numeric_contract(limit):
    with pytest.raises(NativeSBASContractError, match="CONDITION_LIMIT"):
        invert_pixel([1, 1, 2], PAIRS, 3, max_condition=limit)


def test_direct_velocity_has_analytic_weighted_solution_and_own_dof():
    result = fit_linear_velocity([2, 3.8, 6.3], PAIRS, [0, 1, 3],
                                 covariance_m2=[1, 4, 9], uncertainty_mode="provided")
    assert result.status == "SOLVED" and result.dof == 2
    assert result.estimate_m_per_year == pytest.approx(2)
    assert result.variance_m2_per_year2 == pytest.approx(1/3)
    assert result.chi_square == pytest.approx(.02)
    np.testing.assert_allclose(result.residual_m, [0, -.2, .3], atol=2e-15)


def test_velocity_equals_gls_using_full_implied_timeseries_covariance():
    c = np.array([[4, 1, .5], [1, 9, 2], [.5, 2, 16]], dtype=float)
    y = [.01, .02, .035]
    times = np.array([0., .5, 2.])
    inversion = invert_pixel(y, PAIRS, 3, covariance_m2=c, uncertainty_mode="provided")
    direction = np.linalg.solve(inversion.covariance_m2[1:, 1:], times[1:])
    expected_variance = 1 / (times[1:] @ direction)
    expected_velocity = expected_variance * direction @ inversion.timeseries_m[1:]
    result = fit_linear_velocity(y, PAIRS, times, covariance_m2=c, uncertainty_mode="provided")
    assert result.estimate_m_per_year == pytest.approx(expected_velocity)
    assert result.variance_m2_per_year2 == pytest.approx(expected_variance)
    assert result.dof != inversion.dof


def test_linear_model_variance_does_not_reuse_zero_network_residual_variance():
    y = [0., 1., 1.]
    inversion = invert_pixel(y, PAIRS, 3)
    result = fit_linear_velocity(y, PAIRS, [0, 1, 2])
    assert inversion.residual_rms_m < 1e-14
    assert result.residual_rms_m > .2
    assert result.variance_m2_per_year2 > .01


@pytest.mark.parametrize("times", [[0, 0, 1], [0, 2, 1], [0, np.nan, 2]])
def test_velocity_requires_actual_ordered_time_axis(times):
    with pytest.raises(NativeSBASContractError, match="TIME_ORDER"):
        fit_linear_velocity([1, 1, 2], PAIRS, times)


def test_velocity_does_not_expand_disconnected_scope():
    result = fit_linear_velocity([1, np.nan, np.nan], PAIRS, [0, 1, 2], valid=[True, False, False])
    assert result.status == "DISCONNECTED"
    assert np.isnan(result.estimate_m_per_year)
    assert result.variance_m2_per_year2 is None


def test_fundamental_cycles_detect_a_long_cycle_without_triangles():
    pairs = [[0, 1], [1, 2], [2, 3], [0, 3]]
    closure = fundamental_cycle_closures([1, 2, 3, 6.5], pairs, 4)
    assert closure.cycle_count == 1 and closure.network_rank == 3
    np.testing.assert_array_equal(closure.basis, [[-1, -1, -1, 1]])
    np.testing.assert_allclose(closure.closures_m, [.5])
    np.testing.assert_array_equal(closure.basis @ build_design_matrix(pairs, 4), [[0, 0, 0]])


def test_masked_cycle_columns_are_zero_and_tree_has_no_cycle_evidence():
    used = [True, False, True]
    basis = fundamental_cycle_matrix(PAIRS, 3, valid=used)
    assert basis.shape == (0, 3)
    closure = fundamental_cycle_closures([0, np.nan, 1], PAIRS, 3, valid=used)
    assert closure.cycle_count == 0
    assert closure.closures_m.size == 0


def test_cycle_consistent_integer_ambiguity_is_not_detected_as_physical_truth():
    ambiguity_m = np.array([0, .028, .084])
    y = build_design_matrix(PAIRS, 3) @ ambiguity_m[1:]
    closure = fundamental_cycle_closures(y, PAIRS, 3)
    np.testing.assert_allclose(closure.closures_m, [0], atol=1e-17)
    result = invert_pixel(y, PAIRS, 3, uncertainty_mode="none")
    assert result.status == "SOLVED"
    np.testing.assert_allclose(result.timeseries_m, ambiguity_m, atol=1e-16)
    assert np.linalg.norm(result.timeseries_m) > .08


def test_inputs_and_returned_arrays_are_not_mutated():
    y, pairs, covariance = np.array([1., 1., 2.3]), PAIRS.copy(), np.eye(3)
    originals = [item.copy() for item in (y, pairs, covariance)]
    result = invert_pixel(y, pairs, 3, covariance_m2=covariance, uncertainty_mode="provided")
    for value, original in zip((y, pairs, covariance), originals):
        np.testing.assert_array_equal(value, original)
    for array in (result.timeseries_m, result.covariance_m2, result.used_mask, result.residual_m):
        with pytest.raises(ValueError):
            array.flat[0] = 9
