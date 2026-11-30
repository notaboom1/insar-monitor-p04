"""Analytical/synthetic contract tests, never physical validation evidence."""
from copy import deepcopy
from dataclasses import replace
import json
import math

import numpy as np
import pytest

from insar_monitor.geodesy._validation import GeodeticContractError
from insar_monitor.geodesy.reference_validation import (
    ExternalReferencePolicy, ReferenceSensitivityPolicy, reference_membership_hash,
    reference_sensitivity, residual_statistics, validate_external_reference,
)


def scope():
    return {
        "reference_version": "synthetic-reference-v1", "observable": "LOS displacement",
        "positive_direction": "towards_sensor", "datum": "synthetic-common-datum",
        "spatial_support_id": "synthetic-region-A", "temporal_contrast": "epoch minus reference epoch",
        "reference_epoch_utc": "2025-01-01T00:00:00Z", "units": "m",
    }


def sensitivity_inputs():
    ids = [f"synthetic-p{i}" for i in range(6)]
    clusters = ["roof-A", "roof-A", "roof-B", "roof-B", "roof-C", "roof-C"]
    weights = np.ones(6)
    return dict(
        displacement_m=np.zeros((6, 3)), weights=weights, point_ids=ids,
        physical_cluster_ids=clusters, epoch_ids=["synthetic-t0", "synthetic-t1", "synthetic-t2"],
        membership_sha256=reference_membership_hash(ids, clusters, weights),
        selection_epoch_ids=["synthetic-t0"], fitting_epoch_ids=["synthetic-t1"],
        heldout_epoch_ids=["synthetic-t2"], reference_covariance_m2=np.eye(3) * 1e-8,
        uncertainty_scope="Synthetic total reference covariance; no physical accuracy claim.",
        scope=scope(), validation_opened_at_utc="2025-03-01T00:00:00Z",
        alternatives=[], values_in_original_common_datum=True,
        policy=ReferenceSensitivityPolicy(
            policy_id="synthetic-sensitivity-v1", predeclared_at_utc="2025-02-01T00:00:00Z",
            min_points=2, min_clusters=2, max_weight_share=.5, min_heldout_epochs=1,
            max_point_change_m=.002, max_cluster_change_m=.002,
            max_alternative_difference_m=.002, max_reference_std_m=.001,
            confidence_multiplier=2., require_alternatives=False,
        ),
    )


def external_inputs():
    return dict(
        estimated_reference_m=np.array([.0001, -.0001, .0001]),
        external_reference_movement_m=np.zeros(3), total_residual_covariance_m2=np.eye(3) * 1e-6,
        reference_movement_covariance_m2=np.eye(3) * 1e-8,
        observation_ids=["synthetic-c0", "synthetic-c1", "synthetic-c2"],
        physical_control_cluster_ids=["station-A", "station-B", "station-C"],
        observation_epochs_utc=["2025-01-02T00:00:00Z", "2025-01-03T00:00:00Z", "2025-01-04T00:00:00Z"],
        selection_observation_ids=["synthetic-selection-c9"], fitting_observation_ids=[],
        validation_lineage_ids=[["synthetic-c0"], ["synthetic-c1"], ["synthetic-c2"]],
        selection_physical_cluster_ids=[], fitting_physical_cluster_ids=[],
        scope=scope(), uncertainty_scope="Explicit synthetic full residual and movement covariances.",
        validation_opened_at_utc="2025-03-01T00:00:00Z", values_in_original_common_datum=True,
        control_role="independent_validation",
        policy=ExternalReferencePolicy(
            policy_id="synthetic-external-v1", predeclared_at_utc="2025-02-01T00:00:00Z",
            min_observations=3, min_control_clusters=2, min_covariance_rank=2,
            max_gls_bias_m=.003, max_rmse_m=.003, max_reference_movement_m=.003,
            max_reference_std_m=.001, max_residual_std_m=.002,
            min_chi_square_p_value=.01, confidence_multiplier=2.,
        ),
    )


def test_analytic_gls_bias_and_unfitted_chi_square():
    result = residual_statistics([1., 2.], [[1., 0.], [0., 4.]])
    assert result["mean_residual"] == 1.5
    assert result["gls_bias"] == pytest.approx(1.2)
    assert result["gls_bias_std"] == pytest.approx(math.sqrt(.8))
    assert result["rmse"] == pytest.approx(math.sqrt(2.5))
    assert result["generalized_chi_square"] == pytest.approx(2.)
    assert result["chi_square_p_value"] == pytest.approx(math.exp(-1))
    assert result["degrees_of_freedom"] == 2
    assert result["validation_fitted_parameters"] == 0


def test_off_diagonal_correlations_are_not_ignored():
    result = residual_statistics([1., 1.], [[1., .75], [.75, 1.]])
    assert result["generalized_chi_square"] == pytest.approx(8 / 7)
    assert result["gls_bias_std"] == pytest.approx(math.sqrt(.875))


def test_rank_deficient_covariance_preserves_common_mode_information():
    result = residual_statistics([.2, .2], [[1., 1.], [1., 1.]])
    assert result["covariance_rank"] == result["degrees_of_freedom"] == 1
    assert result["generalized_chi_square"] == pytest.approx(.04)
    assert result["gls_bias"] == pytest.approx(.2)
    assert result["gls_bias_std"] == pytest.approx(1.)


def test_rank_deficient_null_space_contradiction_is_not_hidden_by_pseudoinverse():
    result = residual_statistics([.2, -.2], [[1., 1.], [1., 1.]])
    assert result["covariance_consistent"] is False
    assert result["generalized_chi_square"] is None
    assert result["chi_square_p_value"] == 0
    assert result["gls_bias"] is None
    json.dumps(result, allow_nan=False)


def test_exact_covariance_constraints_can_determine_bias_without_fitting_it_away():
    result = residual_statistics([.2, .2], [[1., -1.], [-1., 1.]])
    assert result["gls_bias"] == pytest.approx(.2)
    assert result["gls_bias_std"] == 0
    assert result["covariance_consistent"] is False
    assert result["chi_square_p_value"] == 0


def test_zero_covariance_zero_and_nonzero_residuals_are_distinguished():
    exact = residual_statistics([0., 0.], np.zeros((2, 2)))
    wrong = residual_statistics([1e-12, 0.], np.zeros((2, 2)))
    assert exact["covariance_rank"] == 0
    assert exact["covariance_consistent"] is True
    assert exact["gls_bias_std"] == 0
    assert wrong["covariance_consistent"] is False
    json.dumps(exact, allow_nan=False)


def test_subnormal_nonzero_residual_is_not_treated_as_exact_zero():
    result = residual_statistics([1e-300, 0.], np.zeros((2, 2)))
    assert result["covariance_consistent"] is False


@pytest.mark.parametrize("residual,covariance", [
    ([1e308, 1e308], np.eye(2)),
])
def test_unstable_numeric_range_is_rejected_without_nonfinite_report(residual, covariance):
    with pytest.raises(GeodeticContractError, match="NUMERICAL_RANGE"):
        residual_statistics(residual, covariance)


def test_large_but_supported_covariance_has_finite_statistics():
    result = residual_statistics([1., 1.], np.eye(2) * 1e308)
    assert math.isfinite(result["gls_bias_std"])
    assert result["covariance_rank"] == 2
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("covariance", [None, [[1, 2], [2, 1]], [[1, 1], [0, 1]]])
def test_missing_indefinite_asymmetric_covariance_is_rejected(covariance):
    with pytest.raises(GeodeticContractError):
        residual_statistics([0., 0.], covariance)


def test_common_reference_drift_remains_visible_and_is_not_physical_validation():
    args = sensitivity_inputs()
    drift = np.array([0., -.01, -.02])
    args["displacement_m"][:] = drift
    result = reference_sensitivity(**args)
    assert result["scientific_decision"] == "PASS"
    assert result["reference_m"] == pytest.approx(drift)
    assert result["datum_status"] == "INTERNAL_CONSENSUS_ONLY"
    assert result["external_stability_verified"] is False
    assert result["scientific_readiness"] == "NOT_VALIDATED"


def test_physical_cluster_deletion_detects_dependence_hidden_by_point_deletion():
    args = sensitivity_inputs()
    args["point_ids"] = [f"synthetic-p{i}" for i in range(9)]
    args["physical_cluster_ids"] = ["roof-A"] * 5 + ["roof-B"] * 2 + ["roof-C"] * 2
    args["weights"] = np.ones(9)
    args["displacement_m"] = np.zeros((9, 3))
    args["displacement_m"][:5] = .01
    args["membership_sha256"] = reference_membership_hash(
        args["point_ids"], args["physical_cluster_ids"], args["weights"])
    args["policy"] = replace(args["policy"], max_point_change_m=.006, max_cluster_change_m=.006)
    result = reference_sensitivity(**args)
    assert all(row["scientific_decision"] == "PASS" for row in result["leave_one_point_out"])
    assert result["scientific_decision"] == "FAIL"
    assert "LEAVE_CLUSTER_OUT_SENSITIVE" in result["reason_codes"]


def test_single_dominant_point_is_capped_with_fixed_weights():
    args = sensitivity_inputs()
    args["weights"][-1] = 1e9
    args["displacement_m"][-1] = 1000
    args["policy"] = replace(args["policy"], max_weight_share=.25)
    args["membership_sha256"] = reference_membership_hash(
        args["point_ids"], args["physical_cluster_ids"], args["weights"])
    result = reference_sensitivity(**args)
    assert result["reference_m"] == [0., 0., 0.]
    assert max(result["estimator_weights"]) <= .25 + 1e-12


def test_insufficient_retained_physical_clusters_is_inconclusive():
    args = sensitivity_inputs()
    args["physical_cluster_ids"] = ["roof-A"] * 3 + ["roof-B"] * 3
    args["membership_sha256"] = reference_membership_hash(
        args["point_ids"], args["physical_cluster_ids"], args["weights"])
    result = reference_sensitivity(**args)
    assert result["scientific_decision"] == "INCONCLUSIVE"
    assert "LEAVE_CLUSTER_OUT_INSUFFICIENT_SUPPORT" in result["reason_codes"]


def test_alternative_region_offset_is_compared_before_any_zeroing():
    args = sensitivity_inputs()
    alternative_scope = dict(args["scope"], reference_version="synthetic-alt-v1", spatial_support_id="region-B")
    args["alternatives"] = [{
        "id": "alternative-B", "scope": alternative_scope, "epoch_ids": args["epoch_ids"],
        "values_in_original_common_datum": True, "reference_m": [.02, .02, .02],
        "difference_covariance_m2": np.eye(3) * 1e-8,
    }]
    result = reference_sensitivity(**args)
    assert result["scientific_decision"] == "FAIL"
    assert "ALTERNATIVE_REFERENCE_DISAGREEMENT" in result["reason_codes"]
    assert result["alternative_references"][0]["difference_m"] == pytest.approx([-.02] * 3)
    args["alternatives"][0]["values_in_original_common_datum"] = False
    assert reference_sensitivity(**args)["scientific_decision"] == "BLOCKED"


@pytest.mark.parametrize("field", ["selection_epoch_ids", "fitting_epoch_ids"])
def test_temporal_holdout_cannot_be_reused_for_selection_or_fit(field):
    args = sensitivity_inputs()
    args[field] = list(args["heldout_epoch_ids"])
    result = reference_sensitivity(**args)
    assert result["scientific_decision"] == "BLOCKED"
    assert result["reason_codes"] == ["HELDOUT_LEAKAGE"]


def test_missing_epoch_does_not_silently_change_reference_membership():
    args = sensitivity_inputs()
    args["displacement_m"][0, 1] = np.nan
    result = reference_sensitivity(**args)
    assert result["scientific_decision"] == "BLOCKED"
    assert result["reason_codes"] == ["ARRAY_NONFINITE"]


def test_changed_membership_or_weights_invalidates_frozen_identity():
    args = sensitivity_inputs()
    args["weights"][0] = 2
    result = reference_sensitivity(**args)
    assert result["scientific_decision"] == "BLOCKED"
    assert result["reason_codes"] == ["MEMBERSHIP_CHANGED"]


def test_reference_deletion_work_is_bounded_before_processing_points():
    args = sensitivity_inputs()
    args["point_ids"] = [f"synthetic-{i}" for i in range(201)]
    result = reference_sensitivity(**args)
    assert result["scientific_decision"] == "BLOCKED"
    assert result["reason_codes"] == ["REFERENCE_WORK_LIMIT"]


def test_external_pass_is_scoped_and_does_not_promote_product():
    result = validate_external_reference(**external_inputs())
    assert result["scientific_decision"] == "PASS"
    assert result["datum_status"] == "EXTERNALLY_TIED"
    assert result["external_stability_verified"] is True
    assert result["product_promotion"] is False
    assert result["scientific_readiness"] == "NOT_VALIDATED"
    json.dumps(result, allow_nan=False)


def test_perfect_agreement_with_moving_external_reference_does_not_prove_stability():
    args = external_inputs()
    args["estimated_reference_m"][:] = [0., -.01, -.02]
    args["external_reference_movement_m"][:] = args["estimated_reference_m"]
    result = validate_external_reference(**args)
    assert result["residual_statistics"]["rmse"] == 0
    assert result["scientific_decision"] == "FAIL"
    assert "REFERENCE_MOVEMENT_EXCEEDED" in result["reason_codes"]
    assert result["external_stability_verified"] is False


@pytest.mark.parametrize("change,reason", [
    ({"values_in_original_common_datum": False}, "COMMON_DATUM_REQUIRED"),
    ({"control_role": "internal_screening"}, "EXTERNAL_CONTROLS_REQUIRED"),
    ({"selection_observation_ids": ["synthetic-c1"]}, "VALIDATION_LEAKAGE"),
    ({"fitting_observation_ids": ["synthetic-c0"]}, "VALIDATION_LEAKAGE"),
])
def test_external_evidence_rejects_internal_zero_or_leaked_controls(change, reason):
    args = external_inputs()
    args.update(change)
    result = validate_external_reference(**args)
    assert result["scientific_decision"] == "BLOCKED"
    assert result["reason_codes"] == [reason]


def test_many_pixels_on_one_physical_control_are_not_independent_controls():
    args = external_inputs()
    args["physical_control_cluster_ids"] = ["one-roof"] * 3
    result = validate_external_reference(**args)
    assert result["scientific_decision"] == "INCONCLUSIVE"
    assert "INSUFFICIENT_PHYSICAL_CONTROL_CLUSTERS" in result["reason_codes"]


def test_insufficient_control_count_is_explicit():
    args = external_inputs()
    args["policy"] = replace(args["policy"], min_observations=4)
    result = validate_external_reference(**args)
    assert result["scientific_decision"] == "INCONCLUSIVE"
    assert "INSUFFICIENT_CONTROL_OBSERVATIONS" in result["reason_codes"]


def test_no_external_controls_is_explicit_and_never_passes():
    args = external_inputs()
    args.update(observation_ids=[], physical_control_cluster_ids=[], observation_epochs_utc=[], validation_lineage_ids=[])
    result = validate_external_reference(**args)
    assert result["scientific_decision"] == "INCONCLUSIVE"
    assert result["reason_codes"] == ["NO_EXTERNAL_CONTROLS"]


def test_relabelled_derived_control_cannot_hide_raw_selection_lineage():
    args = external_inputs()
    args["validation_lineage_ids"][0] = ["synthetic-selection-c9"]
    result = validate_external_reference(**args)
    assert result["scientific_decision"] == "BLOCKED"
    assert result["reason_codes"] == ["VALIDATION_LEAKAGE"]


@pytest.mark.parametrize("field", ["selection_physical_cluster_ids", "fitting_physical_cluster_ids"])
def test_another_epoch_from_training_physical_cluster_is_not_independent(field):
    args = external_inputs()
    args[field] = ["station-A"]
    result = validate_external_reference(**args)
    assert result["scientific_decision"] == "BLOCKED"
    assert result["reason_codes"] == ["VALIDATION_CLUSTER_LEAKAGE"]


def test_missing_raw_lineage_is_not_replaced_by_output_observation_id():
    args = external_inputs()
    args["validation_lineage_ids"][0] = []
    result = validate_external_reference(**args)
    assert result["scientific_decision"] == "BLOCKED"
    assert result["reason_codes"] == ["VALIDATION_LINEAGE_REQUIRED"]


def test_zero_residual_and_zero_covariance_do_not_supply_stochastic_information():
    args = external_inputs()
    args["estimated_reference_m"][:] = 0
    args["total_residual_covariance_m2"][:] = 0
    result = validate_external_reference(**args)
    assert result["scientific_decision"] == "INCONCLUSIVE"
    assert "INSUFFICIENT_COVARIANCE_RANK" in result["reason_codes"]


def test_null_space_residual_contradiction_fails_external_validation():
    args = external_inputs()
    args["estimated_reference_m"][:] = [.001, -.001, 0.]
    args["total_residual_covariance_m2"] = np.ones((3, 3)) * 1e-6
    result = validate_external_reference(**args)
    assert result["scientific_decision"] == "FAIL"
    assert "ZERO_VARIANCE_RESIDUAL_CONTRADICTION" in result["reason_codes"]


def test_large_uncertainty_cannot_turn_small_residual_into_accuracy_pass():
    args = external_inputs()
    args["total_residual_covariance_m2"] = np.eye(3) * .01
    result = validate_external_reference(**args)
    assert result["residual_statistics"]["chi_square_p_value"] > .99
    assert result["scientific_decision"] == "INCONCLUSIVE"
    assert "RESIDUAL_BIAS_UNCERTAIN" in result["reason_codes"]


def test_anticorrelation_cannot_hide_large_per_observation_residual_uncertainty():
    args = external_inputs()
    args["estimated_reference_m"][:] = 0
    args["total_residual_covariance_m2"] = .01 * (np.eye(3) - np.ones((3, 3)) / 3) + 1e-10 * np.ones((3, 3))
    result = validate_external_reference(**args)
    assert result["residual_statistics"]["gls_bias_std"] == pytest.approx(1e-5, rel=1e-7)
    assert result["max_residual_std_m"] > .08
    assert result["scientific_decision"] == "INCONCLUSIVE"
    assert "RESIDUAL_UNCERTAINTY_TOO_LARGE" in result["reason_codes"]


def test_reference_movement_uncertainty_is_not_replaced_by_residual_covariance():
    args = external_inputs()
    args["reference_movement_covariance_m2"] = np.eye(3) * .01
    result = validate_external_reference(**args)
    assert result["scientific_decision"] == "INCONCLUSIVE"
    assert "REFERENCE_MOVEMENT_UNCERTAIN" in result["reason_codes"]


def test_missing_movement_covariance_is_blocked_not_zero():
    args = external_inputs()
    args["reference_movement_covariance_m2"] = None
    result = validate_external_reference(**args)
    assert result["scientific_decision"] == "BLOCKED"
    assert result["reason_codes"] == ["ARRAY_REQUIRED"]


def test_policy_must_predate_access_to_validation_values():
    args = external_inputs()
    args["policy"] = replace(args["policy"], predeclared_at_utc="2025-04-01T00:00:00Z")
    result = validate_external_reference(**args)
    assert result["scientific_decision"] == "BLOCKED"
    assert result["reason_codes"] == ["POLICY_NOT_PREDECLARED"]


@pytest.mark.parametrize("malformed", [True, ".01", [], {}, 1+2j, 10**400])
def test_malformed_numeric_policy_is_structurally_blocked(malformed):
    args = external_inputs()
    args["policy"] = replace(args["policy"], max_gls_bias_m=malformed)
    result = validate_external_reference(**args)
    assert result["scientific_decision"] == "BLOCKED"
    assert result["reason_codes"] == ["INVALID_POLICY"]


def test_public_reference_validation_blocks_overflow_with_json_safe_report():
    args = external_inputs()
    args["estimated_reference_m"][:] = 1e308
    result = validate_external_reference(**args)
    assert result["scientific_decision"] == "BLOCKED"
    assert result["reason_codes"] == ["NUMERICAL_RANGE"]
    json.dumps(result, allow_nan=False)


def test_reference_and_control_inputs_remain_unchanged_and_writable():
    sensitivity = sensitivity_inputs()
    external = external_inputs()
    before_sensitivity = deepcopy(sensitivity)
    before_external = deepcopy(external)
    reference_sensitivity(**sensitivity)
    validate_external_reference(**external)
    for actual, before in ((sensitivity, before_sensitivity), (external, before_external)):
        for name, value in actual.items():
            if isinstance(value, np.ndarray):
                np.testing.assert_array_equal(value, before[name])
                assert value.flags.writeable
            else:
                assert value == before[name]
