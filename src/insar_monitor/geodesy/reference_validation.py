"""Scoped reference sensitivity and independent-control validation.

The caller supplies frozen membership, predeclared policies, common-datum
observations and total covariances. This module does not select a reference,
estimate missing uncertainty, run a SAR engine or promote a whole product.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import wraps
from numbers import Real
from typing import Any, Mapping, Sequence

import numpy as np
from numpy.typing import ArrayLike

from ._validation import (
    GeodeticContractError, canonical_hash, covariance_matrix, finite_array,
    nonempty_text, utc_datetime,
)

IMPLEMENTED = True
TODO_ID = "P2.2"
MAX_REFERENCE_POINTS = 200  # Bounded deletion work; not an accuracy criterion.
MAX_ALTERNATIVE_REGIONS = 32


def _norm(values: np.ndarray) -> float:
    """Scaled Euclidean norm, including subnormal nonzero residuals."""
    scale = float(np.max(np.abs(values))) if values.size else 0.
    return float(scale * np.sqrt(np.sum((values / scale) ** 2))) if scale else 0.


def _residual_statistics(residuals: ArrayLike, total_covariance: ArrayLike) -> dict[str, Any]:
    """Evaluate residuals against zero without fitting or removing their bias.

    All cross-correlations in the supplied positive-semidefinite covariance are
    retained. Its rank is the chi-square degrees of freedom. A nonzero residual
    in a zero-variance subspace is inconsistent, not discarded by a pseudoinverse.
    The separately reported GLS constant bias is diagnostic only and does not
    reduce the test degrees of freedom or alter the residual vector.
    """
    r = finite_array(residuals, "residuals", ndim=1)
    if not len(r):
        raise GeodeticContractError("NO_OBSERVATIONS", "Residual vector is empty.")
    c = covariance_matrix(total_covariance, len(r), "total_covariance")
    eig, vectors = np.linalg.eigh(c)
    scale = max(float(np.max(np.abs(eig))), np.finfo(float).tiny)
    rank_tol = np.finfo(float).eps * max(1, len(r)) * scale * 16
    supported = eig > rank_tol
    rank = int(supported.sum())
    vr = vectors[:, supported]
    vn = vectors[:, ~supported]
    projected = vr.T @ r
    null_r = vn.T @ r
    residual_scale = max(_norm(r), np.finfo(float).tiny)
    # Relative roundoff tolerance, not a user accuracy/variance allowance.
    null_tol = np.finfo(float).eps * max(1, len(r)) * residual_scale * 64
    null_norm = _norm(null_r)
    consistent = bool(null_norm <= null_tol)
    statistic = float(np.sum((projected / np.sqrt(eig[supported])) ** 2)) if rank else 0.0
    if consistent:
        if rank:
            from scipy.stats import chi2
            p_value = float(chi2.sf(statistic, rank))
        else:
            p_value = 1.0
    else:
        p_value = 0.0
    ones = np.ones(len(r))
    null_one = vn.T @ ones
    exact_information = float(null_one @ null_one)
    exact_tol = np.finfo(float).eps ** 2 * max(1, len(r)) ** 2 * 4096
    gls_fit_consistent = True
    if exact_information > exact_tol:
        bias = float(null_one @ null_r / exact_information)
        bias_std = 0.0
        remaining = null_r - null_one * bias
        fit_scale = max(residual_scale, abs(bias) * _norm(ones))
        gls_fit_consistent = bool(_norm(remaining) <= (
            np.finfo(float).eps * max(1, len(r)) * fit_scale * 64))
    else:
        range_one = vr.T @ ones
        information = float(np.sum(range_one ** 2 / eig[supported])) if rank else 0.0
        if information > 0:
            bias = float(np.sum(range_one * projected / eig[supported]) / information)
            bias_std = float(np.sqrt(1 / information))
            gls_fit_consistent = consistent
        else:
            bias = bias_std = None
            gls_fit_consistent = False
    if not gls_fit_consistent:
        bias = bias_std = None
    return {
        "observations": len(r), "mean_residual": float(np.mean(r)),
        "gls_bias": bias, "gls_bias_std": bias_std,
        "rmse": float(_norm(r) / np.sqrt(len(r))), "max_abs": float(np.max(np.abs(r))),
        "generalized_chi_square": statistic if consistent else None,
        "covariance_rank": rank, "degrees_of_freedom": rank,
        "chi_square_p_value": p_value, "null_space_residual_norm": null_norm,
        "covariance_consistent": consistent, "gls_fit_consistent": gls_fit_consistent,
        "validation_fitted_parameters": 0,
        "statistical_assumption": "Zero-mean Gaussian residuals with externally fixed, complete covariance.",
    }


def residual_statistics(residuals: ArrayLike, total_covariance: ArrayLike) -> dict[str, Any]:
    """Full-covariance, unfitted residual metrics; reject unstable arithmetic.

    See the module contract for singular covariance and zero-variance cases.
    Values retain the input units. No unknown uncertainty is set to zero.
    """
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            result = _residual_statistics(residuals, total_covariance)
        canonical_hash(result)  # Verifies finite, JSON-safe scalar outputs.
        return result
    except (FloatingPointError, OverflowError, np.linalg.LinAlgError) as exc:
        raise GeodeticContractError("NUMERICAL_RANGE", "Residual statistics exceed stable numeric range.") from exc


@dataclass(frozen=True)
class ReferenceSensitivityPolicy:
    """All scientific thresholds are supplied and versioned by the caller."""
    policy_id: str
    predeclared_at_utc: str
    min_points: int
    min_clusters: int
    max_weight_share: float
    min_heldout_epochs: int
    max_point_change_m: float
    max_cluster_change_m: float
    max_alternative_difference_m: float
    max_reference_std_m: float
    confidence_multiplier: float
    require_alternatives: bool


@dataclass(frozen=True)
class ExternalReferencePolicy:
    """Acceptance tolerance for one explicitly declared reference observable."""
    policy_id: str
    predeclared_at_utc: str
    min_observations: int
    min_control_clusters: int
    min_covariance_rank: int
    max_gls_bias_m: float
    max_rmse_m: float
    max_reference_movement_m: float
    max_reference_std_m: float
    max_residual_std_m: float
    min_chi_square_p_value: float
    confidence_multiplier: float


def _ids(values: Sequence[str], name: str, *, unique: bool = True) -> list[str]:
    if not isinstance(values, (list, tuple)):
        raise GeodeticContractError("INVALID_IDS", f"{name} must be an explicit list of IDs.")
    result = [nonempty_text(value, name) for value in values]
    if unique and len(set(result)) != len(result):
        raise GeodeticContractError("DUPLICATE_IDS", f"{name} contains duplicate IDs.")
    return result


def _positive(value: Any, name: str) -> float:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, Real):
        raise GeodeticContractError("INVALID_POLICY", f"{name} must be numeric.")
    try:
        value = float(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise GeodeticContractError("INVALID_POLICY", f"{name} exceeds the supported numeric range.") from exc
    if not np.isfinite(value) or value <= 0:
        raise GeodeticContractError("INVALID_POLICY", f"{name} must be finite and positive.")
    return value


def _count(value: Any, name: str, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise GeodeticContractError("INVALID_POLICY", f"{name} must be an integer >= {minimum}.")
    return value


def _policy_identity(policy: Any, validation_opened_at_utc: str) -> dict[str, Any]:
    result = asdict(policy)
    nonempty_text(result["policy_id"], "policy_id")
    if utc_datetime(result["predeclared_at_utc"], "predeclared_at_utc") > utc_datetime(
            validation_opened_at_utc, "validation_opened_at_utc"):
        raise GeodeticContractError("POLICY_NOT_PREDECLARED", "Policy postdates validation access.")
    return result


def _scope(scope: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(scope, Mapping):
        raise GeodeticContractError("INVALID_SCOPE", "An explicit observable scope is required.")
    required = ("reference_version", "observable", "positive_direction", "datum",
                "spatial_support_id", "temporal_contrast", "reference_epoch_utc")
    result = {key: nonempty_text(scope.get(key), key) for key in required}
    result["reference_epoch_utc"] = utc_datetime(
        result["reference_epoch_utc"], "reference_epoch_utc").isoformat().replace("+00:00", "Z")
    if scope.get("units") != "m":
        raise GeodeticContractError("INVALID_UNITS", "Reference validation requires metres.")
    result["units"] = "m"
    return result


def _report(status: str, scope: Mapping[str, Any] | None, reasons: list[str], **fields: Any) -> dict[str, Any]:
    safe_scope = {key: value for key, value in scope.items() if isinstance(key, str) and isinstance(value, str)} if isinstance(scope, Mapping) else {}
    result = {"schema_version": 1, "scientific_decision": status,
              "scope": safe_scope, "reason_codes": reasons,
              "scientific_readiness": "NOT_VALIDATED", "product_promotion": False, **fields}
    canonical_hash(result)
    return result


def _bounded_numerics(function):
    @wraps(function)
    def call(*args, **kwargs):
        try:
            with np.errstate(over="raise", invalid="raise", divide="raise"):
                return function(*args, **kwargs)
        except (FloatingPointError, OverflowError, np.linalg.LinAlgError) as exc:
            return _report("BLOCKED", kwargs.get("scope"), ["NUMERICAL_RANGE"], message=str(exc),
                           datum_status="UNRESOLVED", external_stability_verified=False)
        except ImportError as exc:
            return _report("BLOCKED", kwargs.get("scope"), ["GEODESY_DEPENDENCY_MISSING"], message=str(exc),
                           datum_status="UNRESOLVED", external_stability_verified=False)
    return call


def reference_membership_hash(point_ids: Sequence[str], physical_cluster_ids: Sequence[str],
                              weights: ArrayLike) -> str:
    """Identity to freeze with the reference version before validation access."""
    ids = _ids(point_ids, "point_ids")
    clusters = _ids(physical_cluster_ids, "physical_cluster_ids", unique=False)
    w = finite_array(weights, "weights", shape=(len(ids),))
    if len(clusters) != len(ids) or not len(ids) or np.any(w <= 0):
        raise GeodeticContractError("INVALID_MEMBERSHIP", "Membership requires matching IDs and positive weights.")
    return canonical_hash({"point_ids": ids, "physical_cluster_ids": clusters, "weights": w.tolist()})


@_bounded_numerics
def reference_sensitivity(
    displacement_m: ArrayLike, weights: ArrayLike, *, point_ids: Sequence[str],
    physical_cluster_ids: Sequence[str], epoch_ids: Sequence[str], membership_sha256: str,
    selection_epoch_ids: Sequence[str], fitting_epoch_ids: Sequence[str],
    heldout_epoch_ids: Sequence[str], reference_covariance_m2: ArrayLike,
    uncertainty_scope: str, scope: Mapping[str, Any], policy: ReferenceSensitivityPolicy,
    validation_opened_at_utc: str, alternatives: Sequence[Mapping[str, Any]],
    values_in_original_common_datum: bool,
) -> dict[str, Any]:
    """Check fixed reference membership and explicit deletion diagnostics.

    No missing epoch is filled and no point is dropped from the main estimator.
    Leave-out estimates are separately labelled diagnostics with the same weight
    cap and minimum-support policy. Alternatives must already be in the original
    shared datum, with supplied total covariance of their difference to this
    reference. No alternative is individually re-zeroed.
    """
    try:
        if not isinstance(policy, ReferenceSensitivityPolicy):
            raise GeodeticContractError("INVALID_POLICY", "ReferenceSensitivityPolicy is required.")
        scope_checked = _scope(scope)
        policy_record = _policy_identity(policy, validation_opened_at_utc)
        nonempty_text(uncertainty_scope, "uncertainty_scope")
        if values_in_original_common_datum is not True:
            raise GeodeticContractError("COMMON_DATUM_REQUIRED", "Separately zeroed references are not comparable.")
        ids = _ids(point_ids, "point_ids")
        if len(ids) > MAX_REFERENCE_POINTS:
            raise GeodeticContractError("REFERENCE_WORK_LIMIT", "Reference sensitivity exceeds the 200-point work limit.")
        clusters = _ids(physical_cluster_ids, "physical_cluster_ids", unique=False)
        epochs = _ids(epoch_ids, "epoch_ids")
        selected = set(_ids(selection_epoch_ids, "selection_epoch_ids"))
        fitted = set(_ids(fitting_epoch_ids, "fitting_epoch_ids"))
        heldout = _ids(heldout_epoch_ids, "heldout_epoch_ids")
        if set(heldout) & (selected | fitted):
            raise GeodeticContractError("HELDOUT_LEAKAGE", "Held-out epochs were used in selection or fitting.")
        if not set(heldout) <= set(epochs):
            raise GeodeticContractError("UNKNOWN_HELDOUT_EPOCH", "Held-out epoch is absent from the observations.")
        d = finite_array(displacement_m, "displacement_m", shape=(len(ids), len(epochs)))
        w = finite_array(weights, "weights", shape=(len(ids),))
        frozen_hash = reference_membership_hash(ids, clusters, w)
        if membership_sha256 != frozen_hash:
            raise GeodeticContractError("MEMBERSHIP_CHANGED", "Membership or weights differ from the frozen reference version.")
        covariance = covariance_matrix(reference_covariance_m2, len(epochs), "reference_covariance_m2")
        min_points = _count(policy.min_points, "min_points", 2)
        min_clusters = _count(policy.min_clusters, "min_clusters", 2)
        min_heldout = _count(policy.min_heldout_epochs, "min_heldout_epochs", 0)
        cap = _positive(policy.max_weight_share, "max_weight_share")
        if cap > .5:
            raise GeodeticContractError("INVALID_POLICY", "max_weight_share must be <= 0.5.")
        for name in ("max_point_change_m", "max_cluster_change_m", "max_alternative_difference_m",
                     "max_reference_std_m", "confidence_multiplier"):
            _positive(getattr(policy, name), name)
        if not isinstance(policy.require_alternatives, bool):
            raise GeodeticContractError("INVALID_POLICY", "require_alternatives must be boolean.")
        if not isinstance(alternatives, (list, tuple)):
            raise GeodeticContractError("INVALID_ALTERNATIVES", "Alternatives must be an explicit list.")
        if len(alternatives) > MAX_ALTERNATIVE_REGIONS:
            raise GeodeticContractError("REFERENCE_WORK_LIMIT", "Reference sensitivity exceeds the 32-region work limit.")
        if (len(ids) < min_points or len(set(clusters)) < min_clusters or
                len(epochs) == 0 or len(ids) * cap < 1 - 1e-12):
            return _report("INCONCLUSIVE", scope_checked, ["INSUFFICIENT_REFERENCE_SUPPORT"],
                           datum_status="INTERNAL_CONSENSUS_ONLY", external_stability_verified=False)
        from ..reference import capped_weights, weighted_median
        normalized = capped_weights(w, cap)

        def estimate(keep: np.ndarray) -> np.ndarray:
            kept_weights = capped_weights(w[keep], cap)
            return finite_array([weighted_median(d[keep, column], kept_weights) for column in range(len(epochs))],
                                "reference_estimate", ndim=1)

        baseline = estimate(np.ones(len(ids), dtype=bool))
        failures: list[str] = []
        inconclusive: list[str] = []
        if len(heldout) < min_heldout:
            inconclusive.append("INSUFFICIENT_HELDOUT_EPOCHS")
        reference_std = np.sqrt(np.maximum(np.diag(covariance), 0))
        if float(np.max(reference_std)) > policy.max_reference_std_m:
            inconclusive.append("REFERENCE_UNCERTAINTY_TOO_LARGE")

        def deletion_rows(groups: list[tuple[str, np.ndarray]], threshold: float) -> list[dict[str, Any]]:
            rows = []
            for omitted, omit in groups:
                keep = ~omit
                retained_clusters = {clusters[i] for i in np.flatnonzero(keep)}
                if (int(keep.sum()) < min_points or len(retained_clusters) < min_clusters or
                        int(keep.sum()) * cap < 1 - 1e-12):
                    rows.append({"omitted_id": omitted, "scientific_decision": "INCONCLUSIVE",
                                 "reason_codes": ["INSUFFICIENT_RETAINED_SUPPORT"]})
                    continue
                series = estimate(keep)
                difference = series - baseline
                largest = float(np.max(np.abs(difference)))
                rows.append({"omitted_id": omitted, "scientific_decision": "PASS" if largest <= threshold else "FAIL",
                             "reference_m": series.tolist(), "difference_m": difference.tolist(),
                             "max_abs_difference_m": largest})
            return rows

        point_rows = deletion_rows([(point, np.arange(len(ids)) == i) for i, point in enumerate(ids)],
                                   policy.max_point_change_m)
        cluster_rows = deletion_rows([(cluster, np.array(clusters) == cluster) for cluster in sorted(set(clusters))],
                                     policy.max_cluster_change_m)
        for name, rows in (("POINT", point_rows), ("CLUSTER", cluster_rows)):
            if any(row["scientific_decision"] == "FAIL" for row in rows):
                failures.append(f"LEAVE_{name}_OUT_SENSITIVE")
            if any(row["scientific_decision"] == "INCONCLUSIVE" for row in rows):
                inconclusive.append(f"LEAVE_{name}_OUT_INSUFFICIENT_SUPPORT")
        alternative_rows = []
        alternative_ids: set[str] = set()
        for alternative in alternatives:
            if not isinstance(alternative, Mapping):
                raise GeodeticContractError("INVALID_ALTERNATIVE", "Each alternative must be an object.")
            alternative_id = nonempty_text(alternative.get("id"), "alternative id")
            if alternative_id in alternative_ids:
                raise GeodeticContractError("DUPLICATE_ALTERNATIVE", "Alternative IDs must be unique.")
            alternative_ids.add(alternative_id)
            alternative_scope = _scope(alternative.get("scope"))
            shared_fields = ("observable", "positive_direction", "datum", "temporal_contrast",
                             "reference_epoch_utc", "units")
            if (any(alternative_scope[field] != scope_checked[field] for field in shared_fields) or
                    alternative.get("epoch_ids") != epochs or
                    alternative.get("values_in_original_common_datum") is not True):
                raise GeodeticContractError("ALTERNATIVE_DATUM_MISMATCH", "Alternative must share the original datum and epoch order.")
            alt = finite_array(alternative.get("reference_m"), "alternative reference_m", shape=baseline.shape)
            difference_cov = covariance_matrix(alternative.get("difference_covariance_m2"),
                                               len(epochs), "difference_covariance_m2")
            difference = baseline - alt
            bound = np.abs(difference) + policy.confidence_multiplier * np.sqrt(np.maximum(np.diag(difference_cov), 0))
            largest, upper = float(np.max(np.abs(difference))), float(np.max(bound))
            if largest > policy.max_alternative_difference_m:
                failures.append("ALTERNATIVE_REFERENCE_DISAGREEMENT")
            elif upper > policy.max_alternative_difference_m:
                inconclusive.append("ALTERNATIVE_DIFFERENCE_UNCERTAIN")
            alternative_rows.append({"id": alternative_id, "scope": alternative_scope,
                                     "difference_m": difference.tolist(),
                                     "max_abs_difference_m": largest, "max_marginal_upper_bound_m": upper,
                                     "difference_covariance_m2": difference_cov.tolist()})
        if policy.require_alternatives and not alternatives:
            inconclusive.append("ALTERNATIVE_REFERENCE_MISSING")
        status = "FAIL" if failures else "INCONCLUSIVE" if inconclusive else "PASS"
        return _report(status, scope_checked, sorted(set(failures + inconclusive)),
                       check="INTERNAL_REFERENCE_SENSITIVITY", datum_status="INTERNAL_CONSENSUS_ONLY",
                       external_stability_verified=False, reference_m=baseline.tolist(),
                       membership_sha256=frozen_hash, point_ids=ids, physical_cluster_ids=clusters,
                       input_weights=w.tolist(), estimator_weights=normalized.tolist(), epoch_ids=epochs,
                       heldout_epoch_ids=heldout, selection_epoch_ids=sorted(selected), fitting_epoch_ids=sorted(fitted),
                       policy=policy_record, policy_sha256=canonical_hash(policy_record),
                       reference_covariance_m2=covariance.tolist(), uncertainty_scope=uncertainty_scope,
                       leave_one_point_out=point_rows, leave_one_cluster_out=cluster_rows,
                       alternative_references=alternative_rows,
                       limitations=["Internal hold-out and sensitivity cannot detect shared physical motion.",
                                    "Deletion diagnostics are not independent observations or uncertainty estimates.",
                                    "Supplied covariance is not estimated from within-network scatter.",
                                    "Confidence bounds are marginal; no simultaneous-coverage claim is made."])
    except GeodeticContractError as exc:
        return _report("BLOCKED", scope, [exc.code], message=str(exc),
                       datum_status="UNRESOLVED", external_stability_verified=False)


@_bounded_numerics
def validate_external_reference(
    estimated_reference_m: ArrayLike, external_reference_movement_m: ArrayLike,
    total_residual_covariance_m2: ArrayLike, *, reference_movement_covariance_m2: ArrayLike,
    observation_ids: Sequence[str], physical_control_cluster_ids: Sequence[str],
    observation_epochs_utc: Sequence[str], selection_observation_ids: Sequence[str],
    fitting_observation_ids: Sequence[str], validation_lineage_ids: Sequence[Sequence[str]],
    selection_physical_cluster_ids: Sequence[str], fitting_physical_cluster_ids: Sequence[str],
    scope: Mapping[str, Any], uncertainty_scope: str,
    policy: ExternalReferencePolicy, validation_opened_at_utc: str,
    values_in_original_common_datum: bool, control_role: str,
) -> dict[str, Any]:
    """Assess agreement and bounded physical motion against unused controls.

    External movements must represent the physical reference's declared spatial
    support and temporal contrast, already expressed in the same scalar
    observable, units, sign and datum as the estimate. A total residual covariance
    and a separate covariance for physical reference movement are required;
    neither is inferred from the other, from scatter, or from a point count.
    """
    try:
        if not isinstance(policy, ExternalReferencePolicy):
            raise GeodeticContractError("INVALID_POLICY", "ExternalReferencePolicy is required.")
        scope_checked = _scope(scope)
        policy_record = _policy_identity(policy, validation_opened_at_utc)
        nonempty_text(uncertainty_scope, "uncertainty_scope")
        if values_in_original_common_datum is not True:
            raise GeodeticContractError("COMMON_DATUM_REQUIRED", "A re-referenced zero is not a physical observation.")
        if control_role != "independent_validation":
            raise GeodeticContractError("EXTERNAL_CONTROLS_REQUIRED", "Internal screening is not independent external evidence.")
        ids = _ids(observation_ids, "observation_ids")
        clusters = _ids(physical_control_cluster_ids, "physical_control_cluster_ids", unique=False)
        selected = set(_ids(selection_observation_ids, "selection_observation_ids"))
        fitted = set(_ids(fitting_observation_ids, "fitting_observation_ids"))
        selection_clusters = set(_ids(selection_physical_cluster_ids, "selection_physical_cluster_ids"))
        fitting_clusters = set(_ids(fitting_physical_cluster_ids, "fitting_physical_cluster_ids"))
        if not isinstance(validation_lineage_ids, (list, tuple)) or len(validation_lineage_ids) != len(ids):
            raise GeodeticContractError("VALIDATION_LINEAGE_REQUIRED", "Every validation observation needs its original raw lineage.")
        lineage = [_ids(values, "validation_lineage_ids") for values in validation_lineage_ids]
        if any(not values for values in lineage):
            raise GeodeticContractError("VALIDATION_LINEAGE_REQUIRED", "Validation raw lineage cannot be empty.")
        raw_ids = {value for values in lineage for value in values}
        if (set(ids) | raw_ids) & (selected | fitted):
            raise GeodeticContractError("VALIDATION_LEAKAGE", "Validation controls were used for selection or fitting.")
        if set(clusters) & (selection_clusters | fitting_clusters):
            raise GeodeticContractError("VALIDATION_CLUSTER_LEAKAGE", "Validation physical clusters were used for selection or fitting.")
        if not isinstance(observation_epochs_utc, (list, tuple)) or len(observation_epochs_utc) != len(ids):
            raise GeodeticContractError("EPOCH_COUNT_MISMATCH", "Every observation requires its actual UTC epoch.")
        actual_epochs = [utc_datetime(epoch, "observation_epochs_utc").isoformat().replace("+00:00", "Z")
                         for epoch in observation_epochs_utc]
        if len(clusters) != len(ids):
            raise GeodeticContractError("CLUSTER_COUNT_MISMATCH", "Every observation requires a physical control cluster.")
        if not len(ids):
            return _report("INCONCLUSIVE", scope_checked, ["NO_EXTERNAL_CONTROLS"],
                           datum_status="UNRESOLVED", external_stability_verified=False)
        prediction = finite_array(estimated_reference_m, "estimated_reference_m", shape=(len(ids),))
        movement = finite_array(external_reference_movement_m, "external_reference_movement_m", shape=prediction.shape)
        residual_cov = covariance_matrix(total_residual_covariance_m2, len(ids), "total_residual_covariance_m2")
        movement_cov = covariance_matrix(reference_movement_covariance_m2, len(ids), "reference_movement_covariance_m2")
        for name in ("min_observations", "min_control_clusters", "min_covariance_rank"):
            _count(getattr(policy, name), name)
        for name in ("max_gls_bias_m", "max_rmse_m", "max_reference_movement_m",
                     "max_reference_std_m", "max_residual_std_m", "confidence_multiplier"):
            _positive(getattr(policy, name), name)
        alpha = _positive(policy.min_chi_square_p_value, "min_chi_square_p_value")
        if alpha >= 1:
            raise GeodeticContractError("INVALID_POLICY", "min_chi_square_p_value must lie strictly between 0 and 1.")
        residual = prediction - movement
        statistics = residual_statistics(residual, residual_cov)
        failures: list[str] = []
        inconclusive: list[str] = []
        if len(ids) < policy.min_observations:
            inconclusive.append("INSUFFICIENT_CONTROL_OBSERVATIONS")
        if len(set(clusters)) < policy.min_control_clusters:
            inconclusive.append("INSUFFICIENT_PHYSICAL_CONTROL_CLUSTERS")
        if statistics["covariance_rank"] < policy.min_covariance_rank:
            inconclusive.append("INSUFFICIENT_COVARIANCE_RANK")
        if not statistics["covariance_consistent"]:
            failures.append("ZERO_VARIANCE_RESIDUAL_CONTRADICTION")
        elif statistics["chi_square_p_value"] < alpha:
            failures.append("RESIDUAL_COVARIANCE_DISAGREEMENT")
        if statistics["rmse"] > policy.max_rmse_m:
            failures.append("RESIDUAL_RMSE_EXCEEDED")
        residual_std_max = float(np.max(np.sqrt(np.maximum(np.diag(residual_cov), 0))))
        if residual_std_max > policy.max_residual_std_m:
            inconclusive.append("RESIDUAL_UNCERTAINTY_TOO_LARGE")
        bias, bias_std = statistics["gls_bias"], statistics["gls_bias_std"]
        if bias is None:
            inconclusive.append("GLS_BIAS_UNRESOLVED")
            bias_bound = None
        else:
            bias_bound = abs(bias) + policy.confidence_multiplier * bias_std
            if abs(bias) > policy.max_gls_bias_m:
                failures.append("RESIDUAL_BIAS_EXCEEDED")
            elif bias_bound > policy.max_gls_bias_m:
                inconclusive.append("RESIDUAL_BIAS_UNCERTAIN")
        movement_std = np.sqrt(np.maximum(np.diag(movement_cov), 0))
        movement_max = float(np.max(np.abs(movement)))
        movement_bound = float(np.max(np.abs(movement) + policy.confidence_multiplier * movement_std))
        if movement_max > policy.max_reference_movement_m:
            failures.append("REFERENCE_MOVEMENT_EXCEEDED")
        elif movement_bound > policy.max_reference_movement_m:
            inconclusive.append("REFERENCE_MOVEMENT_UNCERTAIN")
        if float(np.max(movement_std)) > policy.max_reference_std_m:
            inconclusive.append("REFERENCE_UNCERTAINTY_TOO_LARGE")
        status = "FAIL" if failures else "INCONCLUSIVE" if inconclusive else "PASS"
        return _report(status, scope_checked, sorted(set(failures + inconclusive)),
                       check="EXTERNAL_REFERENCE_VALIDATION",
                       datum_status="EXTERNALLY_TIED" if status == "PASS" else "UNRESOLVED",
                       external_stability_verified=status == "PASS",
                       observation_ids=ids, physical_control_cluster_ids=clusters,
                       observation_epochs_utc=actual_epochs,
                       validation_lineage_ids=lineage, selection_observation_ids=sorted(selected),
                       fitting_observation_ids=sorted(fitted), selection_physical_cluster_ids=sorted(selection_clusters),
                       fitting_physical_cluster_ids=sorted(fitting_clusters),
                       residual_m=residual.tolist(), residual_statistics=statistics,
                       max_residual_std_m=residual_std_max,
                       residual_bias_upper_bound_m=bias_bound,
                       max_reference_movement_m=movement_max, max_movement_marginal_upper_bound_m=movement_bound,
                       total_residual_covariance_m2=residual_cov.tolist(),
                       reference_movement_covariance_m2=movement_cov.tolist(), uncertainty_scope=uncertainty_scope,
                       policy=policy_record, policy_sha256=canonical_hash(policy_record),
                       limitations=["PASS applies only to the stated reference observable, support, epochs and tolerance.",
                                    "Control provenance and uncertainty completeness require independently verified inputs.",
                                    "Marginal movement bounds are not simultaneous confidence bands.",
                                    "No datum correction, reference selection or whole-product promotion is performed."])
    except GeodeticContractError as exc:
        return _report("BLOCKED", scope, [exc.code], message=str(exc),
                       datum_status="UNRESOLVED", external_stability_verified=False)
