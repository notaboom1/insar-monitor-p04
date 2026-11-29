"""Synthetic admission fixtures; a test PASS is never science evidence."""
import hashlib
import json
import sys

from insar_monitor.processing.launch_contract import canonical_sha256
from insar_monitor.quality_admission import assess_scoped_science_admission
from insar_monitor import cli


def _write(root, relative, data):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {"path": relative.replace("\\", "/"), "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}


def _json_file(root, relative, value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    entry = _write(root, relative, raw)
    return root / relative, entry


def _fixture(tmp_path, *, decision="PASS", max_abs=.001, branch="resolved",
             mismatch_scope=False, h5py_version="3.15.1"):
    evidence_root = tmp_path / "evidence"
    evidence_root.mkdir()
    work = tmp_path / "mintpy"
    work.mkdir()
    timeseries_bytes = b"synthetic-timeseries-product"
    timeseries_hash = hashlib.sha256(timeseries_bytes).hexdigest()
    _write(work, "timeseries.h5", timeseries_bytes)
    scope = {
        "dates": ["2025-01-01", "2025-01-13"],
        "independent_validation": {
            "observation_ids": ["CBW1:2025-01-13:sol1:aa"],
            "control_ids": ["CBW1"],
        },
    }
    scope_path, scope_entry = _json_file(evidence_root, "scope.json", scope)
    fit_entry = _write(evidence_root, "fit.json", b"fit source")
    holdout_entry = _write(evidence_root, "holdout.json", b"independent validation source")
    threshold_entry = _write(evidence_root, "threshold.json", b"reviewed threshold policy")
    branch_entry = _write(evidence_root, "branch.json", b"resolved branch review")
    evaluator_code_entry = _write(evidence_root, "evaluator.py", b"versioned evaluator source")
    launch_hash = "d" * 64
    build_hash = "e" * 64
    record = {
        "status": "SUCCEEDED",
        "launch_receipt_sha256": launch_hash,
        "process": {"returncode": 0, "timed_out": False, "cancelled": False,
                    "process_tree_stopped": True},
        "outputs": {"artifacts": {"timeseries.h5": timeseries_hash}},
    }
    record_path, _ = _json_file(work, "mintpy-execution-record.json", record)
    record_hash = hashlib.sha256(record_path.read_bytes()).hexdigest()
    scope_hash = canonical_sha256(scope)
    evaluator = {
        "schema_version": "1.0",
        "kind": "SCOPED_GEODETIC_EVALUATION_RECEIPT",
        "decision": decision,
        "scope_sha256": "f" * 64 if mismatch_scope else scope_hash,
        "independent_validation": {
            "fit_observation_ids": ["TENV3:2025-01-01:sol1:bb"],
            "validation_observation_ids": ["CBW1:2025-01-13:sol1:aa"],
            "fit_control_ids": ["TENV3"],
            "validation_control_ids": ["CBW1"],
            "prior_use_audit_status": "PASSED",
            "freeze_completed_before_controls_accessed": True,
        },
        "fit_evidence_sha256": [fit_entry["sha256"]],
        "validation_evidence_sha256": [holdout_entry["sha256"]],
        "threshold_policy_sha256": threshold_entry["sha256"],
        "evaluator_code_sha256": evaluator_code_entry["sha256"],
        "phase_branch_status": branch,
        "phase_branch_evidence_sha256": branch_entry["sha256"],
        "uncertainty_components": ["SAR", "GNSS", "ARP_REFLECTOR_TIE", "LOS_GEOMETRY",
                                    "ATMOSPHERE", "TEMPORAL_REPRESENTATIVENESS", "REFERENCE"],
        "source_bindings": {
            "timeseries_h5_sha256": timeseries_hash,
            "execution_record_sha256": record_hash,
            "launch_receipt_sha256": launch_hash,
            "engine_build_digest": build_hash,
        },
        "metrics": {"max_abs_residual_m": max_abs,
                    "max_standardized_residual": 1.0,
                    "validation_observation_count": 1},
        "approved_thresholds": {
            "max_abs_residual_m": .002,
            "max_standardized_residual": 2.0,
            "minimum_validation_observations": 1,
            "approval_status": "APPROVED",
            "approval_id": "independent-review-1",
        },
    }
    evaluation_path, evaluation_entry = _json_file(evidence_root, "evaluation.json", evaluator)
    ledger = {"schema_version": 1, "scope": "synthetic unit fixture", "gates": [{
        "id": "scope-and-controls", "status": "PASS",
        "observation": "Synthetic test data only.",
        "uncertainty": "No actual geodetic uncertainty is represented.",
        "limitations": ["A unit-test fixture cannot validate a scientific product."],
        "requires_holdout": True,
        "evidence": [scope_entry, fit_entry, threshold_entry, branch_entry,
                     evaluator_code_entry, evaluation_entry],
        "heldout_evidence": [holdout_entry],
    }]}
    hdf5_report = {
        "status": "STRUCTURAL_VALIDATION_COMPLETE",
        "structural_check_status": "PASS",
        "scientific_readiness": "NOT_VALIDATED",
        "h5py_version": h5py_version,
        "product_sha256": {"timeseries.h5": timeseries_hash},
        "checks": {"expected_scope_sha256": scope_hash},
        "lineage": {"status": "VERIFIED", "output_hashes_verified": True,
                    "execution_record_sha256": record_hash,
                    "launch_receipt_sha256": launch_hash,
                    "engine_build_digest": build_hash},
    }
    result = assess_scoped_science_admission(
        expected_scope=scope, expected_scope_path=scope_path,
        execution_record=record, execution_record_path=record_path,
        hdf5_report=hdf5_report, quality_ledger=ledger, evidence_root=evidence_root,
        evaluator_report=evaluator, evaluator_report_path=evaluation_path,
    )
    return result


def test_current_scoped_independent_pass_is_the_only_promotion_path(tmp_path):
    result = _fixture(tmp_path)
    assert result["scientific_decision"] == "PASS"
    assert result["scientific_readiness"] == "VALIDATED_PASS"
    assert result["scientific_acceptance"] is True
    assert result["execution"]["status"] == "SUCCEEDED"
    assert result["product_validation"]["status"] == "STRUCTURALLY_VALIDATED"
    assert result["quality_evidence"]["status"] == "PASS"


def test_diagnostic_success_without_evaluator_stays_not_validated():
    result = assess_scoped_science_admission(
        expected_scope=None, expected_scope_path=None,
        execution_record={"status": "SUCCEEDED"}, execution_record_path=None,
        hdf5_report={"structural_check_status": "PASS"}, quality_ledger=None,
        evidence_root=None, evaluator_report=None, evaluator_report_path=None,
    )
    assert result["scientific_readiness"] == "NOT_VALIDATED"
    assert result["scientific_acceptance"] is False


def test_threshold_exceedance_is_fail_even_if_receipt_claims_pass(tmp_path):
    result = _fixture(tmp_path, decision="PASS", max_abs=.003)
    assert result["scientific_decision"] == "FAIL"
    assert result["scientific_readiness"] == "VALIDATED_FAIL"
    assert result["scientific_acceptance"] is False


def test_ambiguous_phase_branch_is_inconclusive(tmp_path):
    result = _fixture(tmp_path, branch="ambiguous")
    assert result["scientific_decision"] == "INCONCLUSIVE"
    assert result["scientific_readiness"] == "NOT_VALIDATED"


def test_scope_mismatch_blocks_claimed_pass(tmp_path):
    result = _fixture(tmp_path, mismatch_scope=True)
    assert result["scientific_decision"] == "BLOCKED"
    assert result["scientific_acceptance"] is False
    assert "EVALUATOR_SCOPE_HASH_MISMATCH" in result["blockers"]


def test_unpinned_hdf5_validator_runtime_blocks_admission(tmp_path):
    result = _fixture(tmp_path, h5py_version="3.14.0")
    assert result["scientific_decision"] == "BLOCKED"
    assert "H5PY_VERSION_MISMATCH" in result["blockers"]


def test_cli_without_inputs_writes_blocked_diagnostic_not_science_pass(tmp_path, monkeypatch, capsys):
    output = tmp_path / "admission.json"
    work = tmp_path / "absent-mintpy-work"
    monkeypatch.setattr(sys, "argv", [
        "insar-monitor", "assess-science-readiness",
        str(tmp_path / "missing-scope.json"), str(work),
        str(tmp_path / "missing-ledger.json"), str(tmp_path / "missing-evaluation.json"),
        "--launch-receipt", str(tmp_path / "missing-receipt.json"),
        "--output", str(output),
    ])
    monkeypatch.setattr(cli, "configure_logging", lambda _level: None)
    cli.main()
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["status"] == "BLOCKED"
    assert result["scientific_readiness"] == "NOT_VALIDATED"
    assert result["scientific_acceptance"] is False
    assert "FROZEN_SCOPE_MISSING" in result["blockers"]
    assert "SCOPED_SCIENCE_ADMISSION_DIAGNOSTIC" in capsys.readouterr().out
