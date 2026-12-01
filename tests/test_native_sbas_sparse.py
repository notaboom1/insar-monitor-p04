"""Explicit synthetic analytical acceptance tests, never production scenes."""
import numpy as np
import pytest

from insar_monitor.processing.native_sbas import (
    NativeSBASContractError, fundamental_cycle_closures, invert_pixel,
    fit_linear_velocity,
)
from insar_monitor.processing.native_sbas_sparse import (
    SparseSBASPolicy, build_sparse_design_matrix, clear_sparse_cache,
    fit_linear_velocity_sparse, invert_pixel_sparse, sparse_cache_info,
    sparse_cycle_closures, sparse_network_rank,
)


TRIANGLE = np.array([[0, 1], [1, 2], [0, 2]])


@pytest.fixture(autouse=True)
def isolated_cache():
    clear_sparse_cache()
    yield
    clear_sparse_cache()


def chain(n):
    return np.column_stack((np.arange(n - 1), np.arange(1, n)))


def local_network(n):
    return np.vstack((chain(n), np.column_stack((np.arange(n - 2), np.arange(2, n)))))


def test_sparse_triangle_matches_closed_form_and_dense_covariance():
    y = np.array([1., 1., 2.3])
    dense = invert_pixel(y, TRIANGLE, 3, backend="dense")
    sparse = invert_pixel_sparse(y, TRIANGLE, 3)
    assert sparse.status == "SOLVED"
    np.testing.assert_allclose(sparse.timeseries_m, [0, 1.1, 2.2], atol=3e-14)
    np.testing.assert_allclose(sparse.covariance_m2, dense.covariance_m2, atol=2e-15)
    np.testing.assert_allclose(sparse.variance_m2, np.diag(dense.covariance_m2), atol=2e-15)
    assert sparse.condition >= dense.condition
    assert sparse.condition_kind == "CONSERVATIVE_GRAPH_BOUND"
    assert sparse.variance_scale == pytest.approx(.03)


def test_large_network_is_sparse_and_recovers_analytic_nonlinear_trajectory(monkeypatch):
    from scipy.sparse import csr_matrix
    import insar_monitor.processing.native_sbas as dense_module
    monkeypatch.setattr(csr_matrix, "toarray", lambda *a, **k: pytest.fail("large diagonal path densified its design"))
    monkeypatch.setattr(dense_module, "_design", lambda *a, **k: pytest.fail("legacy dense design called"))
    n = 600
    pairs = local_network(n)
    truth = .025 * np.sin(np.arange(n) / 30) + np.arange(n) * .0001
    y = truth[pairs[:, 1]] - truth[pairs[:, 0]]
    c = 1e-6 * (1 + np.arange(len(pairs)) / len(pairs))
    result = invert_pixel(y, pairs, n, reference_index=237, covariance_m2=c,
                          uncertainty_mode="provided")
    assert len(pairs) > 512 and n > 256
    assert result.status == "SOLVED" and result.rank == n - 1
    np.testing.assert_allclose(result.timeseries_m, truth - truth[237], atol=2e-10, rtol=0)
    assert result.timeseries_m[237] == 0 and result.variance_m2[237] == 0
    assert result.covariance_m2 is None and np.all(result.variance_m2 >= 0)
    assert result.workspace_estimate_bytes <= SparseSBASPolicy().max_workspace_bytes
    assert result.chi_square < 1e-12


def test_large_tree_known_diagonal_variance_equals_exact_path_sum():
    n, ref = 700, 251
    pairs = chain(n)
    variances = np.linspace(1e-6, 3e-6, n - 1)
    y = np.linspace(-.001, .002, n - 1)
    cumulative_y = np.r_[0, np.cumsum(y)]
    cumulative_variance = np.r_[0, np.cumsum(variances)]
    result = invert_pixel(y, pairs, n, ref, covariance_m2=variances, uncertainty_mode="provided")
    assert result.status == "SOLVED" and result.dof == 0
    np.testing.assert_allclose(result.timeseries_m, cumulative_y - cumulative_y[ref], atol=1e-9)
    np.testing.assert_allclose(result.variance_m2,
        np.abs(cumulative_variance - cumulative_variance[ref]), rtol=2e-9, atol=2e-14)
    assert result.covariance_m2 is None
    unknown = invert_pixel(y, pairs, n, ref)
    assert unknown.status == "SOLVED"
    assert unknown.covariance_m2 is None and unknown.variance_m2 is None
    assert unknown.variance_scale is None


def test_selected_exact_variances_fit_budget_smaller_than_any_dense_design(monkeypatch):
    from scipy.sparse import csr_matrix
    from scipy.sparse import linalg
    monkeypatch.setattr(csr_matrix, "toarray", lambda *a, **k: pytest.fail("dense allocation"))
    monkeypatch.setattr(linalg, "splu", lambda *a, **k: pytest.fail("factor fill exceeds selected budget"))
    n = 600
    policy = SparseSBASPolicy(max_workspace_bytes=768 * 1024, covariance_output="diagonal",
                             covariance_indices=(200, 599))
    result = invert_pixel_sparse(np.ones(n - 1) * .001, chain(n), n,
        covariance_m2=np.ones(n - 1) * 4e-6, uncertainty_mode="provided", policy=policy)
    assert result.status == "SOLVED"
    assert (n - 1)**2 * 8 > policy.max_workspace_bytes
    assert result.covariance_m2 is None
    assert result.covariance_method == "TRANSPOSE_LSMR_UNIT_SOLVES"
    np.testing.assert_allclose(result.variance_m2[[0, 200, 599]], [0, .0008, .002396], rtol=1e-8)
    assert np.isnan(result.variance_m2[1:200]).all()
    assert result.workspace_estimate_bytes <= policy.max_workspace_bytes


def test_explicit_full_output_is_memory_budgeted_not_epoch_count_capped():
    n = 300
    result = invert_pixel_sparse(np.zeros(n - 1), chain(n), n,
        covariance_m2=np.ones(n - 1) * 2e-6, uncertainty_mode="provided",
        policy=SparseSBASPolicy(covariance_output="full"))
    assert result.status == "SOLVED" and result.covariance_m2.shape == (n, n)
    # For a rooted chain, shared path length gives every off-diagonal entry.
    expected = np.minimum.outer(np.arange(n), np.arange(n)) * 2e-6
    np.testing.assert_allclose(result.covariance_m2, expected, rtol=3e-10, atol=1e-14)
    with pytest.raises(NativeSBASContractError, match="COVARIANCE_RESOURCE_LIMIT"):
        invert_pixel_sparse(np.zeros(n - 1), chain(n), n,
            covariance_m2=np.ones(n - 1), uncertainty_mode="provided",
            policy=SparseSBASPolicy(covariance_output="full", max_workspace_bytes=600_000))


def test_correlated_covariance_preserves_cross_terms_and_masking():
    pairs = np.array([[0, 1], [1, 2], [2, 3], [0, 3]])
    covariance = np.diag([1., 2., 3., 4.]) + .5 * np.ones((4, 4))
    used = np.array([True, False, True, True])
    y = np.array([1, np.nan, 3, 6])
    dense = invert_pixel(y, pairs, 4, valid=used, covariance_m2=covariance,
                         uncertainty_mode="provided", backend="dense")
    sparse = invert_pixel_sparse(y, pairs, 4, valid=used, covariance_m2=covariance,
                                uncertainty_mode="provided")
    assert sparse.status == "SOLVED" and sparse.condition_kind == "EXACT_DENSE_SVD"
    np.testing.assert_allclose(sparse.timeseries_m, dense.timeseries_m, atol=2e-14)
    np.testing.assert_allclose(sparse.covariance_m2, dense.covariance_m2, atol=2e-14)
    assert np.isnan(sparse.residual_m[1])
    bad = covariance.copy()
    bad[1, 1] = -1
    with pytest.raises(NativeSBASContractError, match="COVARIANCE_NOT_PD"):
        invert_pixel_sparse(y, pairs, 4, valid=used, covariance_m2=bad, uncertainty_mode="provided")


def test_full_correlated_input_above_512_is_allowed_only_with_explicit_budget():
    pairs = np.asarray([(i, j) for i in range(34) for j in range(i + 1, 34)])
    m = len(pairs)
    covariance = 2e-6 * np.eye(m) + 1e-7 * np.ones((m, m))
    truth = .001 * np.arange(34)**2
    y = truth[pairs[:, 1]] - truth[pairs[:, 0]]
    assert m > 512
    result = invert_pixel(y, pairs, 34, covariance_m2=covariance, uncertainty_mode="provided",
                          sparse_policy=SparseSBASPolicy(max_workspace_bytes=32 * 1024**2))
    assert result.status == "SOLVED"
    np.testing.assert_allclose(result.timeseries_m, truth, atol=1e-12)
    with pytest.raises(NativeSBASContractError, match="COVARIANCE_RESOURCE_LIMIT"):
        invert_pixel_sparse(y, pairs, 34, covariance_m2=covariance, uncertainty_mode="provided",
                            policy=SparseSBASPolicy(max_workspace_bytes=4 * 1024**2))


def test_known_zero_observations_retain_uncertainty_and_reject_bad_condition():
    result = invert_pixel_sparse(np.zeros(3), TRIANGLE, 3,
                                 covariance_m2=[1, 1, 1], uncertainty_mode="provided")
    np.testing.assert_array_equal(result.timeseries_m, [0, 0, 0])
    np.testing.assert_allclose(result.variance_m2, [0, 2/3, 2/3])
    bad = invert_pixel_sparse(np.zeros(3), TRIANGLE, 3,
        covariance_m2=[1e-24, 1, 1e24], uncertainty_mode="provided")
    assert bad.status == "ILL_CONDITIONED" and bad.condition > 1e8
    assert np.isnan(bad.timeseries_m).all() and bad.variance_m2 is None


def test_iteration_limit_does_not_publish_a_partial_trajectory():
    pairs = local_network(300)
    truth = np.sin(np.arange(300) / 17)
    y = truth[pairs[:, 1]] - truth[pairs[:, 0]]
    result = invert_pixel_sparse(y, pairs, 300, uncertainty_mode="none",
                                 policy=SparseSBASPolicy(max_iterations=1))
    assert result.status == "ILL_CONDITIONED" and result.solver_stop_code == 7
    assert np.isnan(result.timeseries_m).all() and np.isnan(result.residual_m).all()


def test_sparse_mask_disconnects_all_epochs_without_imputation():
    n = 600
    used = np.ones(n - 1, dtype=bool)
    used[280] = False
    observations = np.zeros(n - 1)
    observations[280] = np.nan
    result = invert_pixel_sparse(observations, chain(n), n, valid=used)
    assert result.status == "DISCONNECTED" and result.rank == n - 2
    assert np.isnan(result.timeseries_m).all()
    assert result.variance_m2 is None and result.covariance_m2 is None
    assert sparse_network_rank(chain(n), n, used) == n - 2


def test_sparse_velocity_is_direct_ifg_gls_with_its_own_degrees_of_freedom():
    n = 700
    pairs = local_network(n)
    times = np.arange(n) * 12 / 365.25
    h = times[pairs[:, 1]] - times[pairs[:, 0]]
    variances = 1e-6 * (1 + np.arange(len(pairs)) / len(pairs))
    observations = h * .012 + np.sin(np.arange(len(pairs))) * .0001
    expected = np.sum(h * observations / variances) / np.sum(h*h / variances)
    expected_var = 1 / np.sum(h*h / variances)
    result = fit_linear_velocity(observations, pairs, times, covariance_m2=variances,
                                 uncertainty_mode="provided")
    assert result.status == "SOLVED" and result.dof == len(pairs) - 1
    assert result.estimate_m_per_year == pytest.approx(expected, rel=1e-12)
    assert result.variance_m2_per_year2 == pytest.approx(expected_var, rel=1e-12)
    tree = fit_linear_velocity_sparse(observations[:n-1], chain(n), times)
    assert tree.dof == n - 2 and tree.variance_m2_per_year2 is not None


def test_shared_model_covariance_solves_are_cached_and_outputs_are_immutable(monkeypatch):
    from scipy.sparse import linalg
    original = linalg.splu
    calls = []
    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)
    monkeypatch.setattr(linalg, "splu", counted)
    pairs = local_network(80)
    variance = np.linspace(1e-6, 2e-6, len(pairs))
    before = pairs.copy(), variance.copy()
    policy = SparseSBASPolicy(covariance_output="diagonal")
    first = invert_pixel_sparse(np.zeros(len(pairs)), pairs, 80, covariance_m2=variance,
                                 uncertainty_mode="provided", policy=policy)
    second = invert_pixel_sparse(np.ones(len(pairs)) * .001, pairs, 80, covariance_m2=variance,
                                  uncertainty_mode="provided", policy=policy)
    assert len(calls) == 1 and sparse_cache_info()["hits"] == 1
    np.testing.assert_array_equal(first.variance_m2, second.variance_m2)
    np.testing.assert_array_equal(pairs, before[0])
    np.testing.assert_array_equal(variance, before[1])
    for array in (first.timeseries_m, first.variance_m2, first.residual_m, first.used_mask):
        assert not array.flags.writeable
    info = sparse_cache_info()
    assert info["bytes"] <= info["max_bytes"] and info["topology_bytes"] <= info["topology_max_bytes"]


def test_pair_permutation_and_temporal_gauge_transform_full_covariance():
    y, variance = np.array([1, 1, 2.3]), np.array([1, 2, 3])
    first = invert_pixel_sparse(y, TRIANGLE, 3, covariance_m2=variance, uncertainty_mode="provided")
    p = np.array([2, 0, 1])
    second = invert_pixel_sparse(y[p], TRIANGLE[p], 3, 1,
                                 covariance_m2=variance[p], uncertainty_mode="provided")
    transform = np.eye(3) - np.ones((3, 1)) @ np.array([[0, 1, 0]])
    np.testing.assert_allclose(second.timeseries_m, transform @ first.timeseries_m, atol=3e-14)
    np.testing.assert_allclose(second.covariance_m2,
        transform @ first.covariance_m2 @ transform.T, atol=3e-14)


def test_cycle_diagnostics_match_basis_and_cannot_see_cycle_consistent_integer_alias():
    pairs = local_network(8)
    y = np.sin(np.arange(len(pairs)))
    used = np.ones(len(pairs), dtype=bool)
    used[3] = False
    sparse = sparse_cycle_closures(y, pairs, 8, used)
    dense = fundamental_cycle_closures(y, pairs, 8, used)
    np.testing.assert_allclose(sparse.closures_m, dense.closures_m, atol=1e-14)
    assert sparse.cycle_count == len(pairs) - 1 - 7
    n = 600
    pairs = local_network(n)
    integer_epoch_alias = np.arange(n) % 7
    y = .028 * (integer_epoch_alias[pairs[:, 1]] - integer_epoch_alias[pairs[:, 0]])
    closure = sparse_cycle_closures(y, pairs, n)
    np.testing.assert_allclose(closure.closures_m, 0, atol=1e-14)
    assert closure.cycle_count == len(pairs) - n + 1


def test_sparse_design_storage_grows_with_edges_not_matrix_area():
    n = 20_000
    pairs = np.column_stack((np.zeros(n - 1, dtype=int), np.arange(1, n)))
    matrix = build_sparse_design_matrix(pairs, n)
    assert matrix.shape == (n - 1, n - 1) and matrix.nnz == n - 1
    assert matrix.data.nbytes + matrix.indices.nbytes + matrix.indptr.nbytes < 1_000_000
    assert not matrix.data.flags.writeable


@pytest.mark.parametrize("policy", [
    {"max_workspace_bytes": True}, {"max_iterations": 0}, {"max_iterations": 10**1000},
    {"atol": float("nan")}, {"atol": 10**1000}, {"covariance_output": "approximate"},
    {"covariance_indices": (1, 1)}, {"covariance_output": "full", "covariance_indices": (1,)},
])
def test_invalid_policies_fail_as_contract_errors(policy):
    with pytest.raises(NativeSBASContractError):
        SparseSBASPolicy(**policy)


def test_resource_and_selection_limits_are_explicit():
    with pytest.raises(NativeSBASContractError, match="SPARSE_RESOURCE_LIMIT"):
        invert_pixel_sparse([1, 1, 2], TRIANGLE, 3,
                             policy=SparseSBASPolicy(max_workspace_bytes=32))
    with pytest.raises(NativeSBASContractError, match="COVARIANCE_SELECTION_INVALID"):
        invert_pixel_sparse([1, 1, 2], TRIANGLE, 3,
                             policy=SparseSBASPolicy(covariance_indices=(3,)))
    with pytest.raises(NativeSBASContractError, match="COVARIANCE_WORK_LIMIT"):
        invert_pixel_sparse([1, 1, 2], TRIANGLE, 3,
                             policy=SparseSBASPolicy(max_covariance_solves=1))
    result = invert_pixel_sparse([], [], 300)
    assert result.status == "NO_DATA" and np.isnan(result.timeseries_m).all()


def test_backend_choice_is_explicit_and_legacy_small_contract_remains():
    result = invert_pixel([1, 1, 2], TRIANGLE, 3, backend="sparse")
    assert result.status == "SOLVED" and result.condition_kind == "CONSERVATIVE_GRAPH_BOUND"
    dense = invert_pixel([1, 1, 2], TRIANGLE, 3, backend="dense")
    np.testing.assert_allclose(dense.variance_m2, np.diag(dense.covariance_m2))
    with pytest.raises(NativeSBASContractError, match="BACKEND_INVALID"):
        invert_pixel([1, 1, 2], TRIANGLE, 3, backend="invalid")
    with pytest.raises(NativeSBASContractError, match="SPARSE_POLICY_INVALID"):
        invert_pixel([1, 1, 2], TRIANGLE, 3, backend="dense", sparse_policy=SparseSBASPolicy())
