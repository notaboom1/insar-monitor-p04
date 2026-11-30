"""Adverse analytical synthetic cases for the complete normalized-data evaluator."""
from copy import deepcopy
import json
import math

import numpy as np
import pytest

from insar_monitor.quality import load_and_assess_quality
from test_quality_scientific import quality_documents, reseal, write_quality_case


def two_target_documents():
    """Two independent target monuments share one explicitly correlated reference."""
    docs, artifacts = quality_documents()
    controls = docs["controls"]
    second_segment = deepcopy(controls["segments"][0])
    second_segment.update(segment_id="second-segment", station_id="second", support_id="second-support")
    controls["segments"].append(second_segment)
    for index, original in enumerate(controls["observations"][:2]):
        row = deepcopy(original)
        identifier = "second-" + ("start" if index == 0 else "end")
        row.update(observation_id=identifier, station_id="second", support_id="second-support",
                   physical_cluster_id="second-cluster", segment_id="second-segment", lineage_ids=[identifier])
        row["support_location"]["longitude_deg"] += .02
        row["values"] = [0., 0., 0.] if index == 0 else [6., 8., 10.]
        controls["observations"].append(row)
    controls["covariance"] = (3.5 * np.eye(18) + .5 * np.kron(np.ones((6, 6)), np.eye(3))).tolist()
    sar = docs["sar"]
    sar["observations"].append(dict(sar["observations"][0], observation_id="sar-2",
                                    target_support_id="sar-second", value_m=.0082))
    sar_covariance = np.array([[4., 1.], [1., 9.]]) * 1e-6
    # Each target-minus-reference temporal contrast has variance 14 mm^2.
    # The two shared reference epochs contribute 7 mm^2 cross-covariance.
    control_covariance = np.array([[14., 7.], [7., 14.]]) * 1e-6
    model_covariance = np.array([[1., .25], [.25, 2.]]) * 1e-6
    joint = np.zeros((6, 6))
    joint[:2, :2] = sar_covariance
    joint[2:4, 2:4] = control_covariance
    joint[4:, 4:] = model_covariance
    sar["covariance_m2"] = sar_covariance.tolist()
    plan = docs["comparison"]["plan"]
    association = deepcopy(plan["associations"][0])
    association.update(association_id="second-tie", control_support_id="second-support",
                       sar_support_id="sar-second", physical_cluster_id="second-cluster")
    plan["associations"].append(association)
    sample = deepcopy(plan["samples"][0])
    sample.update(comparison_id="comparison-2", sar_observation_id="sar-2", target_association_id="second-tie")
    for role in ("target_start", "target_end"):
        sample["endpoints"][role]["control_observation_id"] = role.replace("target_", "second-")
    plan["samples"].append(sample)
    plan["model_correction_m"] = [0., 0.]
    docs["comparison"]["joint_covariance_m2"] = joint.tolist()
    docs["protocol"]["thresholds"].update(min_observations=2, min_target_clusters=2, min_covariance_rank=2)
    reseal(docs)
    return docs, artifacts


def assess(tmp_path, docs, artifacts):
    reseal(docs)
    result = load_and_assess_quality(write_quality_case(tmp_path, docs, artifacts))
    json.dumps(result, allow_nan=False)
    return result


def test_shared_reference_covariance_and_gls_are_analytic(tmp_path):
    docs, artifacts = two_target_documents()
    result = assess(tmp_path, docs, artifacts)
    assert result["scientific_decision"] == "PASS", result
    np.testing.assert_allclose(result["control_los_change_m"], [.0044, .0102], atol=1e-16)
    np.testing.assert_allclose(result["residual_m"], [.001, -.002], atol=1e-16)
    np.testing.assert_allclose(result["total_covariance_m2"], np.array([[19., 8.25], [8.25, 25.]]) * 1e-6)
    determinant = 19 * 25 - 8.25 ** 2
    q = (25 + 19 * 4 + 2 * 8.25 * 2) / determinant
    assert result["statistics"]["generalized_chi_square"] == pytest.approx(q)
    assert result["statistics"]["gls_bias"] == pytest.approx(-4.75 / 27.5 * .001)
    assert result["statistics"]["gls_bias_std"] == pytest.approx(math.sqrt(determinant / 27.5) * .001)
    assert result["statistics"]["degrees_of_freedom"] == 2
    assert result["statistics"]["chi_square_p_value"] == pytest.approx(math.exp(-q / 2))


def test_sar_storage_order_does_not_change_scientific_comparison(tmp_path):
    docs, artifacts = two_target_documents()
    docs["sar"]["observations"].reverse()
    docs["sar"]["covariance_m2"] = np.asarray(docs["sar"]["covariance_m2"])[::-1, ::-1].tolist()
    result = assess(tmp_path, docs, artifacts)
    assert result["scientific_decision"] == "PASS", result
    assert result["comparison_ids"] == ["comparison-1", "comparison-2"]
    np.testing.assert_allclose(result["residual_m"], [.001, -.002], atol=1e-16)
    np.testing.assert_allclose(result["total_covariance_m2"], np.array([[19., 8.25], [8.25, 25.]]) * 1e-6)


def test_permuting_comparisons_and_all_joint_blocks_preserves_scalar_statistics(tmp_path):
    docs, artifacts = two_target_documents()
    docs["comparison"]["plan"]["samples"].reverse()
    order = [1, 0, 3, 2, 5, 4]
    joint = np.asarray(docs["comparison"]["joint_covariance_m2"])
    docs["comparison"]["joint_covariance_m2"] = joint[np.ix_(order, order)].tolist()
    result = assess(tmp_path, docs, artifacts)
    assert result["scientific_decision"] == "PASS", result
    assert result["comparison_ids"] == ["comparison-2", "comparison-1"]
    np.testing.assert_allclose(result["residual_m"], [-.002, .001], atol=1e-16)
    assert result["statistics"]["gls_bias"] == pytest.approx(-4.75 / 27.5 * .001)


def test_row_reordering_without_covariance_reordering_is_blocked(tmp_path):
    docs, artifacts = two_target_documents()
    docs["sar"]["observations"].reverse()
    result = assess(tmp_path, docs, artifacts)
    assert result["scientific_decision"] == "BLOCKED"
    assert result["reason_codes"] == ["QUALITY_COVARIANCE_BLOCK_MISMATCH"]


def test_renamed_duplicate_physical_contrast_cannot_increase_sample_count(tmp_path):
    docs, artifacts = two_target_documents()
    plan = docs["comparison"]["plan"]
    second = deepcopy(plan["samples"][0])
    second.update(comparison_id="different-label", sar_observation_id="sar-2")
    plan["samples"][1] = second
    docs["sar"]["observations"][1]["target_support_id"] = "sar-target"
    result = assess(tmp_path, docs, artifacts)
    assert result["scientific_decision"] == "BLOCKED"
    assert result["reason_codes"] == ["QUALITY_DUPLICATE_CONTRAST"]


def test_different_target_labels_in_one_physical_cluster_do_not_create_independent_support(tmp_path):
    docs, artifacts = two_target_documents()
    for row in docs["controls"]["observations"]:
        if row["station_id"] == "second":
            row["physical_cluster_id"] = "target-cluster"
    docs["comparison"]["plan"]["associations"][-1]["physical_cluster_id"] = "target-cluster"
    result = assess(tmp_path, docs, artifacts)
    assert result["scientific_decision"] == "INCONCLUSIVE"
    assert result["target_physical_clusters"] == ["target-cluster"]
    assert "TARGET_CLUSTER_SUPPORT" in result["reason_codes"]


def test_zero_total_variance_with_nonzero_residual_fails(tmp_path):
    docs, artifacts = quality_documents()
    docs["controls"]["covariance"] = np.zeros((12, 12)).tolist()
    docs["sar"]["covariance_m2"] = [[0.]]
    docs["comparison"]["joint_covariance_m2"] = np.zeros((3, 3)).tolist()
    result = assess(tmp_path, docs, artifacts)
    assert result["scientific_decision"] == "FAIL"
    assert result["statistics"]["covariance_rank"] == 0
    assert "COVARIANCE_NULLSPACE_CONSISTENCY" in result["reason_codes"]


def test_exact_zero_residual_with_zero_variance_is_insufficient_information(tmp_path):
    docs, artifacts = quality_documents()
    for row in docs["controls"]["observations"]:
        row["values"] = [0., 0., 0.]
    docs["controls"]["covariance"] = np.zeros((12, 12)).tolist()
    docs["sar"]["observations"][0]["value_m"] = 0.
    docs["sar"]["covariance_m2"] = [[0.]]
    docs["comparison"]["joint_covariance_m2"] = np.zeros((3, 3)).tolist()
    result = assess(tmp_path, docs, artifacts)
    assert result["scientific_decision"] == "INCONCLUSIVE"
    assert result["reason_codes"] == ["COVARIANCE_INFORMATION"]


def test_singular_covariance_null_space_contradiction_fails_end_to_end(tmp_path):
    docs, artifacts = two_target_documents()
    docs["controls"]["covariance"] = np.zeros((18, 18)).tolist()
    docs["sar"]["observations"][1]["value_m"] = .0092
    docs["sar"]["covariance_m2"] = (np.ones((2, 2)) * 1e-6).tolist()
    joint = np.zeros((6, 6))
    joint[:2, :2] = docs["sar"]["covariance_m2"]
    docs["comparison"]["joint_covariance_m2"] = joint.tolist()
    result = assess(tmp_path, docs, artifacts)
    assert result["scientific_decision"] == "FAIL"
    assert result["statistics"]["covariance_rank"] == 1
    assert result["statistics"]["generalized_chi_square"] is None
    assert "COVARIANCE_NULLSPACE_CONSISTENCY" in result["reason_codes"]


def test_frozen_large_covariance_does_not_make_accuracy_pass(tmp_path):
    docs, artifacts = quality_documents()
    docs["comparison"]["joint_covariance_m2"][2][2] = .1
    result = assess(tmp_path, docs, artifacts)
    assert result["statistics"]["chi_square_p_value"] > .99
    assert result["scientific_decision"] == "INCONCLUSIVE"
    assert "UNCERTAINTY_PRECISION" in result["reason_codes"]


def test_anticorrelation_with_precise_mean_cannot_hide_imprecise_observations(tmp_path):
    docs, artifacts = two_target_documents()
    docs["controls"]["covariance"] = np.zeros((18, 18)).tolist()
    covariance = .01 * (np.eye(2) - np.ones((2, 2)) / 2) + 1e-10 * np.ones((2, 2))
    docs["sar"]["covariance_m2"] = covariance.tolist()
    docs["sar"]["observations"][0]["value_m"] = .0044
    docs["sar"]["observations"][1]["value_m"] = .0102
    joint = np.zeros((6, 6))
    joint[:2, :2] = covariance
    docs["comparison"]["joint_covariance_m2"] = joint.tolist()
    result = assess(tmp_path, docs, artifacts)
    assert result["statistics"]["gls_bias_std"] < .00002
    assert result["max_residual_std_m"] > .07
    assert result["scientific_decision"] == "INCONCLUSIVE"
    assert result["reason_codes"] == ["UNCERTAINTY_PRECISION"]


@pytest.mark.parametrize("field, malformed", [("phase_ambiguity_status", []), ("phase_ambiguity_status", {})])
def test_unhashable_phase_metadata_returns_structured_blocked(tmp_path, field, malformed):
    docs, artifacts = quality_documents()
    docs["sar"][field] = malformed
    result = assess(tmp_path, docs, artifacts)
    assert result["scientific_decision"] == "BLOCKED"


def test_unhashable_observation_mode_returns_structured_blocked(tmp_path):
    docs, artifacts = quality_documents()
    docs["sar"]["observations"][0]["observation_mode"] = []
    result = assess(tmp_path, docs, artifacts)
    assert result["scientific_decision"] == "BLOCKED"
