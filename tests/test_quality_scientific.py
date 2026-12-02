"""Explicit synthetic end-to-end validation fixtures, never physical evidence."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

from insar_monitor.geodesy._validation import canonical_hash
from insar_monitor.quality import load_and_assess_quality
from test_controls_scientific import control_document, geometry_source, seal_control_document


def quality_documents():
    """One analytically known synthetic target/reference interval for tests only."""
    artifacts = {
        "synthetic-controls": b"explicit synthetic control source",
        "synthetic-geometry": b"explicit synthetic LOS vectors",
        "synthetic-sar": b"explicit synthetic relative SAR input - test only",
        "synthetic-phase": b"synthetic unique phase branch - test only",
        "synthetic-tie": b"synthetic physical local tie model - test only",
        "synthetic-uncertainty": b"synthetic externally fixed uncertainty model - test only",
        "synthetic-processing": b"synthetic frozen processing configuration - test only",
    }
    digest = lambda key: hashlib.sha256(artifacts[key]).hexdigest()
    controls = control_document()
    controls["uncertainty_exclusions"] = []
    controls["covariance_scope"] = "Synthetic measurement terms; local tie and vector errors represented by the separate joint model block"
    seal_control_document(controls)
    sar = {"schema_version": "insar-relative-los/1", "product_id": "synthetic-product",
        "claim": "RELATIVE_LOS_DISPLACEMENT_CHANGE", "units": "m", "positive_direction": "TOWARD_SATELLITE_POSITIVE",
        "frame_id": "ITRF2020", "coordinate_epoch_utc": "2020-01-01T00:00:00Z",
        "interval_start_utc": "2025-01-01T00:00:00Z", "interval_end_utc": "2025-01-13T00:00:00Z",
        "reference_id": "synthetic-reference", "processing_snapshot_sha256": digest("synthetic-processing"),
        "source_id": "synthetic-sar", "processor": {"name": "synthetic-test-engine", "version": "test-v1", "branch": "SBAS"},
        "phase_ambiguity_status": "UNIQUE", "phase_evidence_source_id": "synthetic-phase",
        "selection_lineage_ids": [], "fitting_control_lineage_ids": [], "estimation_physical_cluster_ids": [],
        "observations": [{"observation_id": "sar-1", "target_support_id": "sar-target", "reference_support_id": "sar-reference",
                          "value_m": 0.0054, "quality_status": "ACCEPTED", "observation_mode": "OBSERVED"}],
        "covariance_m2": [[4e-6]], "covariance_scope": {"included_components": ["SAR_MEASUREMENT", "SPATIAL_REFERENCE",
            "TEMPORAL_REFERENCE", "ATMOSPHERE", "ORBIT", "UNWRAPPING", "RESAMPLING"], "excluded_components": [],
            "description": "Explicit synthetic independent error model for algebra tests"}}
    # Analytic GNSS contrast: .6*(.003-.001)+.8*(.005-.001)=.0044 m.
    # C_ENU=(3.5 I + .5 shared component correlation) mm^2, so contrast variance is 14 mm^2.
    joint = np.diag([4e-6, 14e-6, 1e-6]).tolist()
    plan = {"plan_id": "synthetic-plan", "frame_id": "ITRF2020", "coordinate_epoch_utc": sar["coordinate_epoch_utc"],
        "control_reference_epoch_utc": controls["reference_epoch_utc"], "interval_start_utc": sar["interval_start_utc"],
        "interval_end_utc": sar["interval_end_utc"], "sar_reference_id": sar["reference_id"], "geometry_source": geometry_source(),
        "associations": [{"association_id": side+"-tie", "control_support_id": side+"-support", "sar_support_id": "sar-"+side,
            "physical_cluster_id": side+"-cluster", "model": "EXPLICIT_LOCAL_TIE", "description": "Synthetic tie with uncertainty in model block",
            "evidence_source_id": "synthetic-tie", "evidence_sha256": digest("synthetic-tie")} for side in ("target", "reference")],
        "samples": [{"comparison_id": "comparison-1", "sar_observation_id": "sar-1", "target_association_id": "target-tie",
            "reference_association_id": "reference-tie", "endpoints": {key: {"control_observation_id": key.replace("_", "-"),
                "los_enu": [0.6, 0.0, 0.8]} for key in ("target_start", "target_end", "reference_start", "reference_end")}}],
        "model_correction_m": [0.0], "model_error_components": ["SPATIAL_COLLOCATION", "TEMPORAL_ALIGNMENT", "LOS_GEOMETRY", "DATUM_TRANSFER"],
        "uncertainty_source_id": "synthetic-uncertainty", "uncertainty_source_sha256": digest("synthetic-uncertainty"),
        "joint_covariance_sha256": canonical_hash(joint), "uncertainty_assumptions": "Explicit zero cross blocks in this synthetic example only"}
    comparison = {"schema_version": "insar-los-comparison/1", "plan": plan, "joint_covariance_m2": joint,
        "covariance_scope": "Complete stacked [SAR, GNSS contrast, correction] covariance in comparison order",
        "residual_distribution": "ZERO_MEAN_GAUSSIAN_FIXED_COVARIANCE", "uncertainty_model_role": "PREDECLARED_EXTERNAL"}
    protocol = {"schema_version": "insar-quality-protocol/1", "protocol_id": "synthetic-policy",
        "claim": sar["claim"], "units": "m", "positive_direction": sar["positive_direction"],
        "frozen_at_utc": "2024-12-01T00:00:00Z", "validation_opened_at_utc": "2025-02-01T00:00:00Z",
        "processing_snapshot_sha256": sar["processing_snapshot_sha256"], "comparison_plan_sha256": canonical_hash(plan),
        "thresholds": {"min_observations": 1, "min_target_clusters": 1, "min_covariance_rank": 1,
                       "max_abs_bias_m": 0.02, "max_rmse_m": 0.01, "max_abs_residual_m": 0.02,
                       "max_residual_std_m": 0.01, "confidence_multiplier": 2.0, "chi_square_alpha": 0.01},
        "independence_statement": "Synthetic validation observations unused for any fitting or selection",
        "covariance_assumptions": "Synthetic fixed known covariance; thresholds are test values, not scientific defaults"}
    sar["comparison_plan_sha256"] = protocol["comparison_plan_sha256"]
    return {"protocol": protocol, "controls": controls, "sar": sar, "comparison": comparison}, artifacts


def reseal(documents):
    seal_control_document(documents["controls"])
    comparison = documents["comparison"]
    comparison["plan"]["joint_covariance_sha256"] = canonical_hash(comparison["joint_covariance_m2"])
    documents["protocol"]["comparison_plan_sha256"] = canonical_hash(comparison["plan"])
    documents["sar"]["comparison_plan_sha256"] = documents["protocol"]["comparison_plan_sha256"]


def write_quality_case(root: Path, documents=None, artifacts=None):
    """Write only explicit test data, with actual manifest file hashes."""
    if documents is None:
        documents, artifacts = quality_documents()
    root.mkdir(parents=True, exist_ok=True)
    manifest = {"schema_version": "insar-quality-manifest/1", "documents": {}, "artifacts": []}
    for name, document in documents.items():
        payload = json.dumps(document, sort_keys=True, allow_nan=False).encode()
        relative = name+".json"
        (root/relative).write_bytes(payload)
        manifest["documents"][name] = {"path": relative, "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
    for name, payload in artifacts.items():
        relative = name+".txt"
        (root/relative).write_bytes(payload)
        manifest["artifacts"].append({"source_id": name, "path": relative, "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()})
    path = root/"manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def test_actual_computation_with_full_reference_and_temporal_contrast(tmp_path):
    path = write_quality_case(tmp_path)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    result = load_and_assess_quality(path)
    assert result["scientific_decision"] == "PASS", result
    assert result["control_los_change_m"] == pytest.approx([0.0044])
    assert result["residual_m"] == pytest.approx([0.001])
    assert result["total_covariance_m2"][0] == pytest.approx([19e-6])
    assert result["statistics"]["generalized_chi_square"] == pytest.approx(1/19)
    assert result["statistics"]["validation_fitted_parameters"] == 0
    assert result["scientific_readiness"] == "NOT_VALIDATED"
    assert result["product_promotion"] is False
    assert result["evidence_verification"] == "VERIFIED_BYTES"
    assert result["report_id"] == canonical_hash({k: v for k, v in result.items() if k != "report_id"})
    assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}


def test_explicitly_blocked_draft_protocol_is_not_reported_as_schema_error(tmp_path):
    docs, artifacts = quality_documents()
    docs["protocol"] = {
        "schema_version": "insar-quality-protocol-draft/1",
        "status": "DRAFT_BLOCKED",
        "scope": "S1A DESC37 IW3 VV ZEGV-minus-STWK PS network LOS diagnostic",
        "reason_codes": ["QUALITY_POLICY_NOT_FROZEN"],
        "note": "No synthetic thresholds or acceptance policy are substituted.",
    }
    result = load_and_assess_quality(write_quality_case(tmp_path, docs, artifacts))
    assert result["scientific_decision"] == "BLOCKED", result
    assert result["reason_codes"] == ["QUALITY_POLICY_NOT_FROZEN"]
    assert result["scientific_readiness"] == "NOT_VALIDATED"
    assert result["product_promotion"] is False


def test_schema_error_reports_missing_and_unexpected_keys(tmp_path):
    docs, artifacts = quality_documents()
    docs["protocol"]["unexpected_review_status"] = "not part of protocol v1"
    del docs["protocol"]["covariance_assumptions"]
    result = load_and_assess_quality(write_quality_case(tmp_path, docs, artifacts))
    assert result["reason_codes"] == ["QUALITY_SCHEMA_INVALID"]
    assert "missing=['covariance_assumptions']" in result["error"]
    assert "unexpected=['unexpected_review_status']" in result["error"]


def test_full_sar_control_cross_covariance_is_subtracted(tmp_path):
    docs, artifacts = quality_documents()
    c = docs["comparison"]["joint_covariance_m2"]
    c[0][1] = c[1][0] = 2e-6
    c[0][2] = c[2][0] = 0.2e-6
    c[1][2] = c[2][1] = 0.3e-6
    reseal(docs)
    result = load_and_assess_quality(write_quality_case(tmp_path, docs, artifacts))
    assert result["scientific_decision"] == "PASS", result
    assert result["total_covariance_m2"][0] == pytest.approx([15.2e-6])


@pytest.mark.parametrize("value", [0.1, -0.1])
def test_signed_large_residual_fails(tmp_path, value):
    docs, artifacts = quality_documents()
    docs["sar"]["observations"][0]["value_m"] = value
    result = load_and_assess_quality(write_quality_case(tmp_path, docs, artifacts))
    assert result["scientific_decision"] == "FAIL"
    assert "ABSOLUTE_RMSE" in result["reason_codes"]
    assert np.sign(result["residual_m"][0]) == np.sign(value)


@pytest.mark.parametrize("change, reason", [
    (lambda d: d["sar"].update(phase_ambiguity_status="UNRESOLVED"), "PHASE_BRANCH_UNIQUE"),
    (lambda d: d["protocol"]["thresholds"].update(min_observations=2), "OBSERVATION_SUPPORT"),
    (lambda d: d["protocol"]["thresholds"].update(min_target_clusters=2), "TARGET_CLUSTER_SUPPORT"),
    (lambda d: d["protocol"]["thresholds"].update(max_abs_bias_m=0.002), "BIAS_EQUIVALENCE"),
    (lambda d: d["protocol"]["thresholds"].update(max_residual_std_m=0.001), "UNCERTAINTY_PRECISION"),
])
def test_missing_information_is_inconclusive_not_pass(tmp_path, change, reason):
    docs, artifacts = quality_documents()
    change(docs)
    result = load_and_assess_quality(write_quality_case(tmp_path, docs, artifacts))
    assert result["scientific_decision"] == "INCONCLUSIVE", result
    assert reason in result["reason_codes"]


@pytest.mark.parametrize("change, reason", [
    (lambda d: d["protocol"].update(frozen_at_utc="2025-03-01T00:00:00Z"), "QUALITY_POLICY_NOT_FROZEN"),
    (lambda d: d["protocol"]["thresholds"].update(min_observations=True), "QUALITY_POLICY_INVALID"),
    (lambda d: d["protocol"]["thresholds"].update(chi_square_alpha=1), "QUALITY_POLICY_INVALID"),
    (lambda d: d["protocol"].update(claim="VERTICAL"), "QUALITY_CLAIM_UNSUPPORTED"),
    (lambda d: d["sar"].update(units="mm"), "QUALITY_OBSERVABLE_MISMATCH"),
    (lambda d: d["sar"].update(positive_direction="AWAY_FROM_SATELLITE"), "QUALITY_OBSERVABLE_MISMATCH"),
    (lambda d: d["sar"].update(frame_id="ETRF2000"), "QUALITY_DATUM_MISMATCH"),
    (lambda d: d["sar"].update(interval_end_utc="2025-01-14T00:00:00Z"), "QUALITY_DATUM_MISMATCH"),
    (lambda d: d["sar"].update(processing_snapshot_sha256="0"*64), "QUALITY_PROCESSING_CHANGED"),
    (lambda d: d["sar"].update(source_id="synthetic-controls"), "QUALITY_CIRCULAR_EVIDENCE"),
    (lambda d: d["sar"].update(selection_lineage_ids=["target-end"]), "QUALITY_HOLDOUT_LEAKAGE"),
    (lambda d: d["sar"].update(fitting_control_lineage_ids=["reference-start"]), "QUALITY_HOLDOUT_LEAKAGE"),
    (lambda d: d["sar"].update(estimation_physical_cluster_ids=["target-cluster"]), "QUALITY_HOLDOUT_LEAKAGE"),
    (lambda d: d["sar"]["covariance_scope"].update(excluded_components=["ATMOSPHERE"]), "QUALITY_UNCERTAINTY_INCOMPLETE"),
    (lambda d: d["controls"].update(uncertainty_exclusions=["unknown reference"]), "QUALITY_UNCERTAINTY_INCOMPLETE"),
    (lambda d: d["controls"]["observations"][0].update(role="ESTIMATION"), "CONTROL_ROLE_MISMATCH"),
    (lambda d: d["controls"]["observations"][0].update(quality_status="REJECTED"), "CONTROL_QUALITY_NOT_ACCEPTED"),
    (lambda d: d["comparison"]["plan"]["associations"][0].update(model="NEAREST_PIXEL"), "QUALITY_COLLOCATION_UNSUPPORTED"),
    (lambda d: d["comparison"]["plan"]["associations"][0].update(physical_cluster_id="wrong"), "QUALITY_PHYSICAL_SUPPORT_MISMATCH"),
    (lambda d: d["comparison"]["plan"]["samples"][0]["endpoints"]["target_start"].update(los_enu=[0, 0, 2]), "CONTROL_LOS_NOT_UNIT"),
    (lambda d: d["comparison"]["plan"]["samples"][0]["endpoints"]["target_end"].update(control_observation_id="missing"), "QUALITY_CONTROL_MISSING"),
    (lambda d: d["comparison"]["plan"].update(model_error_components=["LOS_GEOMETRY"]), "QUALITY_UNCERTAINTY_INCOMPLETE"),
    (lambda d: d["comparison"].update(uncertainty_model_role="FITTED_ON_VALIDATION"), "QUALITY_STATISTICAL_MODEL_UNSUPPORTED"),
    (lambda d: d["comparison"].update(joint_covariance_m2=[[4e-6, 0, 0], [0, 1e-6, 0], [0, 0, 1e-6]]), "QUALITY_COVARIANCE_BLOCK_MISMATCH"),
    (lambda d: d["comparison"].update(joint_covariance_m2=[[4e-6, 9e-6, 0], [9e-6, 14e-6, 0], [0, 0, 1e-6]]), "COVARIANCE_INDEFINITE"),
])
def test_broken_scientific_contract_is_blocked(tmp_path, change, reason):
    docs, artifacts = quality_documents()
    change(docs)
    reseal(docs)
    result = load_and_assess_quality(write_quality_case(tmp_path, docs, artifacts))
    assert result["scientific_decision"] == "BLOCKED", result
    assert result["reason_codes"] == [reason], result


def test_interpolated_lineage_cannot_be_relabelled_as_holdout(tmp_path):
    docs, artifacts = quality_documents()
    docs["controls"]["observations"][0].update(observation_mode="MODEL_EVALUATED", lineage_ids=["training-observation"])
    docs["controls"]["parent_bundle_ids"] = [docs["controls"]["content_sha256"]]
    docs["sar"]["selection_lineage_ids"] = ["training-observation"]
    reseal(docs)
    result = load_and_assess_quality(write_quality_case(tmp_path, docs, artifacts))
    assert result["reason_codes"] == ["QUALITY_HOLDOUT_LEAKAGE"]


def test_daily_mean_is_not_an_instant(tmp_path):
    docs, artifacts = quality_documents()
    docs["controls"]["observations"][0]["time_support"].update(kind="INTERVAL_MEAN", end_utc="2025-01-02T00:00:00Z")
    reseal(docs)
    result = load_and_assess_quality(write_quality_case(tmp_path, docs, artifacts))
    assert result["reason_codes"] == ["QUALITY_TEMPORAL_MISMATCH"], result


@pytest.mark.parametrize("change, reason", [
    (lambda d: d["comparison"]["plan"]["model_correction_m"].__setitem__(0, 0.001), "QUALITY_PLAN_CHANGED"),
    (lambda d: d["comparison"]["joint_covariance_m2"][2].__setitem__(2, 0.1), "QUALITY_COVARIANCE_CHANGED"),
])
def test_frozen_plan_and_uncertainty_cannot_be_changed(tmp_path, change, reason):
    docs, artifacts = quality_documents()
    change(docs)
    result = load_and_assess_quality(write_quality_case(tmp_path, docs, artifacts))
    assert result["reason_codes"] == [reason], result


def test_unknown_control_uncertainty_is_not_zero(tmp_path):
    docs, artifacts = quality_documents()
    docs["controls"]["covariance"] = None
    reseal(docs)
    result = load_and_assess_quality(write_quality_case(tmp_path, docs, artifacts))
    assert result["scientific_decision"] == "BLOCKED"


def test_tampered_and_missing_source_bytes_block(tmp_path):
    path = write_quality_case(tmp_path)
    (tmp_path/"synthetic-controls.txt").write_bytes(b"modified")
    result = load_and_assess_quality(path)
    assert result["reason_codes"] == ["QUALITY_EVIDENCE_CHANGED"]
    (tmp_path/"synthetic-controls.txt").unlink()
    result = load_and_assess_quality(path)
    assert result["reason_codes"] == ["QUALITY_INPUT_UNAVAILABLE"]


@pytest.mark.parametrize("bad_path", ["../escape", "/etc/passwd", "C:/secret", "foo\\bar", "./controls.json", "folder//file"])
def test_evidence_path_escape_is_blocked(tmp_path, bad_path):
    path = write_quality_case(tmp_path)
    manifest = json.loads(path.read_text())
    manifest["documents"]["controls"]["path"] = bad_path
    path.write_text(json.dumps(manifest))
    assert load_and_assess_quality(path)["reason_codes"] == ["QUALITY_UNSAFE_PATH"]


def test_symlink_and_duplicate_json_are_blocked(tmp_path):
    path = write_quality_case(tmp_path)
    source = tmp_path/"controls.json"
    alias = tmp_path/"controls-original.json"
    source.rename(alias)
    try:
        source.symlink_to(alias)
    except OSError:
        pytest.skip("symlink creation is unavailable on this platform")
    assert load_and_assess_quality(path)["reason_codes"] == ["QUALITY_UNSAFE_PATH"]
    path.write_text('{"schema_version":"a","schema_version":"b"}')
    assert load_and_assess_quality(path)["reason_codes"] == ["QUALITY_JSON_DUPLICATE_KEY"]


def test_missing_manifest_returns_serializable_blocked_report(tmp_path):
    result = load_and_assess_quality(tmp_path/"missing.json")
    assert result["scientific_decision"] == "BLOCKED"
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("value, expected_exit, expected_decision", [(0.0054, 0, "PASS"), (0.1, 2, "FAIL")])
def test_cli_has_real_scientific_exit_status_and_preserves_output(tmp_path, value, expected_exit, expected_decision):
    docs, artifacts = quality_documents()
    docs["sar"]["observations"][0]["value_m"] = value
    path = write_quality_case(tmp_path/"inputs", docs, artifacts)
    output = tmp_path/"report.json"
    command = [sys.executable, "-m", "insar_monitor.cli", "validate-science", str(path), "--output", str(output)]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == expected_exit, result.stderr
    assert json.loads(output.read_text())["scientific_decision"] == expected_decision
    before = output.read_bytes()
    again = subprocess.run(command, capture_output=True, text=True)
    assert again.returncode == 1
    assert output.read_bytes() == before
