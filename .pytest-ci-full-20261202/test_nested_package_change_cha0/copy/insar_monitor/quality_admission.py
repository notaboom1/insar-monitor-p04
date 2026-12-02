"""Scoped scientific admission gate composed over verified local evidence.

This is a narrow P2.2 integration boundary, not the complete geodetic quality
product. Execution, software capability, product structure and scientific
decision stay separate. Ledger PASS and HDF5 structural PASS never promote
scientific readiness by themselves.

TODO [P2.2]: full geodetic quality estimation and controlled-product models
remain deferred; only scoped admission composition is implemented here.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Mapping

from .quality_ledger import assess_ledger
from .processing.launch_contract import canonical_sha256

IMPLEMENTED = True  # This narrow admission composition is implemented; full P2.2 remains deferred.
SCOPED_ADMISSION_IMPLEMENTED = True
TODO_ID = "P2.2"

_EVALUATOR_KIND = "SCOPED_GEODETIC_EVALUATION_RECEIPT"
_SCIENCE_STATES = {"PASS", "FAIL", "INCONCLUSIVE", "BLOCKED"}
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_EXPECTED_H5PY_VERSION = "3.15.1"
_REQUIRED_UNCERTAINTY = {
    "SAR", "GNSS", "ARP_REFLECTOR_TIE", "LOS_GEOMETRY", "ATMOSPHERE",
    "TEMPORAL_REPRESENTATIVENESS", "REFERENCE",
}


def _sha256_file(path: str | Path | None) -> str | None:
    if path is None:
        return None
    file = Path(path)
    if not file.is_file() or file.is_symlink():
        return None
    digest = hashlib.sha256()
    with file.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json_file_matches(path: str | Path | None, value: Mapping[str, Any] | None) -> bool:
    if path is None or not isinstance(value, Mapping):
        return False
    try:
        parsed = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return isinstance(parsed, Mapping) and canonical_sha256(parsed) == canonical_sha256(value)


def _hashes(items: Any) -> set[str]:
    if not isinstance(items, list):
        return set()
    return {item.get("sha256") for item in items if isinstance(item, dict)
            and isinstance(item.get("sha256"), str) and _SHA256.fullmatch(item["sha256"])}


def _ids(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        return ()
    if len(set(value)) != len(value):
        return ()
    return tuple(value)


def _valid_hash_set(value: Any) -> set[str]:
    if not isinstance(value, list):
        return set()
    if any(not isinstance(item, str) or not _SHA256.fullmatch(item) for item in value):
        return set()
    return set(value)


def assess_scoped_science_admission(
    *,
    expected_scope: Mapping[str, Any] | None,
    expected_scope_path: str | Path | None,
    execution_record: Mapping[str, Any] | None,
    execution_record_path: str | Path | None,
    hdf5_report: Mapping[str, Any] | None,
    quality_ledger: Mapping[str, Any] | None,
    evidence_root: str | Path | None,
    evaluator_report: Mapping[str, Any] | None,
    evaluator_report_path: str | Path | None,
) -> dict[str, Any]:
    """Admit only a current, independently validated evaluation for one scope.

    The evaluator receipt must provide residual metrics, approved thresholds,
    independent IDs, uncertainty coverage and exact source bindings. Evidence
    hashes are checked through the evidence ledger. This function does not run
    SAR processing or infer a scientific outcome from process success.
    """
    blockers: list[str] = []
    execution_state = "NOT_AVAILABLE"
    software_state = "NOT_AVAILABLE"
    product_state = "NOT_AVAILABLE"
    quality_state = "NOT_AVAILABLE"
    science_decision = "BLOCKED"

    if not isinstance(expected_scope, Mapping):
        blockers.append("FROZEN_SCOPE_MISSING")
        scope_hash = None
    else:
        scope_hash = canonical_sha256(expected_scope)
    scope_file_hash = _sha256_file(expected_scope_path)
    if not scope_file_hash or not _json_file_matches(expected_scope_path, expected_scope):
        blockers.append("CURRENT_FROZEN_SCOPE_BYTES_UNAVAILABLE")

    execution = dict(execution_record) if isinstance(execution_record, Mapping) else {}
    process = execution.get("process") if isinstance(execution.get("process"), Mapping) else {}
    if not execution:
        blockers.append("EXECUTION_RECORD_MISSING")
    elif (execution.get("status") == "SUCCEEDED" and process.get("returncode") == 0
          and process.get("timed_out") is False and process.get("cancelled") is False
          and process.get("process_tree_stopped") is True):
        execution_state = "SUCCEEDED"
    else:
        execution_state = "FAILED_OR_INCOMPLETE"
        blockers.append("EXECUTION_NOT_CLEANLY_SUCCEEDED")
    record_hash = _sha256_file(execution_record_path)
    if not record_hash or not _json_file_matches(execution_record_path, execution):
        blockers.append("CURRENT_EXECUTION_RECORD_BYTES_UNAVAILABLE")

    hdf5 = dict(hdf5_report) if isinstance(hdf5_report, Mapping) else {}
    checks = hdf5.get("checks") if isinstance(hdf5.get("checks"), Mapping) else {}
    lineage = hdf5.get("lineage") if isinstance(hdf5.get("lineage"), Mapping) else {}
    hdf5_issues = hdf5.get("issues") if isinstance(hdf5.get("issues"), list) else []
    artifacts = (execution.get("outputs", {}).get("artifacts", {})
                 if isinstance(execution.get("outputs"), Mapping) else {})
    timeseries_hash = (hdf5.get("product_sha256", {}).get("timeseries.h5")
                       if isinstance(hdf5.get("product_sha256"), Mapping) else None)
    if not hdf5:
        blockers.append("HDF5_VALIDATION_REPORT_MISSING")
    elif (hdf5.get("structural_check_status") == "PASS"
          and hdf5.get("status") == "STRUCTURAL_VALIDATION_COMPLETE"
          and hdf5.get("scientific_readiness") == "NOT_VALIDATED"
          and lineage.get("status") == "VERIFIED"
          and lineage.get("output_hashes_verified") is True):
        product_state = "STRUCTURALLY_VALIDATED"
    else:
        product_state = "BLOCKED_OR_FAILED"
        blockers.append("HDF5_STRUCTURE_OR_LINEAGE_NOT_VERIFIED")
    for issue in hdf5_issues:
        if isinstance(issue, Mapping) and isinstance(issue.get("code"), str):
            blockers.append(f"HDF5:{issue['code']}")
    if scope_hash is not None and checks.get("expected_scope_sha256") != scope_hash:
        blockers.append("HDF5_REPORT_SCOPE_HASH_MISMATCH")
    if not record_hash or lineage.get("execution_record_sha256") != record_hash:
        blockers.append("HDF5_EXECUTION_RECORD_HASH_MISMATCH")
    if execution.get("launch_receipt_sha256") != lineage.get("launch_receipt_sha256"):
        blockers.append("LAUNCH_RECEIPT_HASH_CHAIN_MISMATCH")
    if not isinstance(timeseries_hash, str) or artifacts.get("timeseries.h5") != timeseries_hash:
        blockers.append("TIMESERIES_OUTPUT_HASH_MISMATCH")

    build_digest = lineage.get("engine_build_digest")
    h5py_version = hdf5.get("h5py_version")
    if (isinstance(build_digest, str) and _SHA256.fullmatch(build_digest)
            and h5py_version == _EXPECTED_H5PY_VERSION):
        software_state = "IDENTIFIED_AT_VALIDATION"
    else:
        blockers.append("SOFTWARE_CAPABILITY_IDENTITY_MISSING")
        if h5py_version is not None and h5py_version != _EXPECTED_H5PY_VERSION:
            blockers.append("H5PY_VERSION_MISMATCH")

    ledger_result = None
    if isinstance(quality_ledger, Mapping) and evidence_root is not None:
        try:
            ledger_result = assess_ledger(quality_ledger, evidence_root)
        except (OSError, ValueError) as exc:
            blockers.append(f"QUALITY_LEDGER_INVALID:{type(exc).__name__}")
    else:
        blockers.append("QUALITY_LEDGER_OR_EVIDENCE_ROOT_MISSING")
    if ledger_result is not None:
        quality_state = ledger_result["gate_status"]
        if quality_state != "PASS":
            blockers.append("QUALITY_EVIDENCE_GATE_NOT_PASS")

    source_hashes: set[str] = set()
    holdout_hashes: set[str] = set()
    if isinstance(quality_ledger, Mapping):
        for gate in quality_ledger.get("gates", []):
            if not isinstance(gate, Mapping):
                continue
            source_hashes.update(_hashes(gate.get("evidence")))
            holdout_hashes.update(_hashes(gate.get("heldout_evidence")))
    if scope_file_hash and scope_file_hash not in source_hashes:
        blockers.append("FROZEN_SCOPE_NOT_HASHED_AS_SOURCE")
    if source_hashes & holdout_hashes:
        blockers.append("LEDGER_SOURCE_HOLDOUT_REUSED_ACROSS_GATES")
    evaluator_hash = _sha256_file(evaluator_report_path)
    evaluator = dict(evaluator_report) if isinstance(evaluator_report, Mapping) else {}
    if not evaluator:
        blockers.append("SCOPED_EVALUATOR_REPORT_MISSING")
    if (not evaluator_hash or evaluator_hash not in source_hashes
            or not _json_file_matches(evaluator_report_path, evaluator)):
        blockers.append("CURRENT_EVALUATOR_REPORT_NOT_HASHED_IN_LEDGER")
    if evaluator.get("kind") != _EVALUATOR_KIND:
        blockers.append("SCOPED_EVALUATOR_KIND_INVALID")
    if evaluator.get("schema_version") != "1.0":
        blockers.append("SCOPED_EVALUATOR_SCHEMA_UNSUPPORTED")
    if scope_hash is not None and evaluator.get("scope_sha256") != scope_hash:
        blockers.append("EVALUATOR_SCOPE_HASH_MISMATCH")

    validation = evaluator.get("independent_validation")
    validation = validation if isinstance(validation, Mapping) else {}
    fit_obs = _ids(validation.get("fit_observation_ids"))
    holdout_obs = _ids(validation.get("validation_observation_ids"))
    fit_controls = _ids(validation.get("fit_control_ids"))
    holdout_controls = _ids(validation.get("validation_control_ids"))
    if not fit_obs or not holdout_obs or set(fit_obs) & set(holdout_obs):
        blockers.append("OBSERVATION_SPLIT_MISSING_OR_OVERLAPPING")
    if not fit_controls or not holdout_controls or set(fit_controls) & set(holdout_controls):
        blockers.append("CONTROL_SPLIT_MISSING_OR_OVERLAPPING")
    if (validation.get("prior_use_audit_status") != "PASSED"
            or validation.get("freeze_completed_before_controls_accessed") is not True):
        blockers.append("INDEPENDENT_PRIOR_USE_OR_FREEZE_AUDIT_MISSING")
    expected_validation = (expected_scope.get("independent_validation")
                          if isinstance(expected_scope, Mapping) else None)
    if not isinstance(expected_validation, Mapping):
        blockers.append("FROZEN_INDEPENDENT_VALIDATION_IDS_MISSING_FROM_SCOPE")
    else:
        expected_obs = _ids(expected_validation.get("observation_ids"))
        expected_controls = _ids(expected_validation.get("control_ids"))
        if not expected_obs or set(expected_obs) != set(holdout_obs):
            blockers.append("EVALUATOR_OBSERVATION_IDS_DIFFER_FROM_FROZEN_SCOPE")
        if not expected_controls or set(expected_controls) != set(holdout_controls):
            blockers.append("EVALUATOR_CONTROL_IDS_DIFFER_FROM_FROZEN_SCOPE")

    fit_evidence = _valid_hash_set(evaluator.get("fit_evidence_sha256"))
    validation_evidence = _valid_hash_set(evaluator.get("validation_evidence_sha256"))
    threshold_hash = evaluator.get("threshold_policy_sha256")
    if not fit_evidence or not fit_evidence.issubset(source_hashes):
        blockers.append("FIT_EVIDENCE_NOT_VERIFIED_AS_SOURCE")
    if (not validation_evidence or not validation_evidence.issubset(holdout_hashes)
            or validation_evidence & source_hashes):
        blockers.append("VALIDATION_EVIDENCE_NOT_VERIFIED_AS_HOLDOUT")
    if not isinstance(threshold_hash, str) or threshold_hash not in source_hashes:
        blockers.append("APPROVED_THRESHOLD_POLICY_NOT_HASHED_AS_SOURCE")
    if not evaluator_hash or evaluator_hash not in source_hashes:
        blockers.append("EVALUATOR_RECEIPT_NOT_HASHED_AS_SOURCE")
    evaluator_code_hash = evaluator.get("evaluator_code_sha256")
    if not isinstance(evaluator_code_hash, str) or evaluator_code_hash not in source_hashes:
        blockers.append("EVALUATOR_CODE_REVISION_NOT_HASHED_AS_SOURCE")

    bindings = evaluator.get("source_bindings")
    bindings = bindings if isinstance(bindings, Mapping) else {}
    expected_bindings = {
        "timeseries_h5_sha256": timeseries_hash,
        "execution_record_sha256": record_hash,
        "launch_receipt_sha256": lineage.get("launch_receipt_sha256"),
        "engine_build_digest": build_digest,
    }
    for key, value in expected_bindings.items():
        if not value or bindings.get(key) != value:
            blockers.append(f"EVALUATOR_SOURCE_BINDING_MISMATCH:{key}")

    raw_uncertainty = evaluator.get("uncertainty_components")
    uncertainty = {item for item in raw_uncertainty if isinstance(item, str)} if isinstance(raw_uncertainty, list) else set()
    if not _REQUIRED_UNCERTAINTY.issubset(uncertainty):
        blockers.append("UNCERTAINTY_COMPONENTS_INCOMPLETE")

    branch_status = evaluator.get("phase_branch_status")
    if branch_status not in {"resolved", "ambiguous"}:
        blockers.append("PHASE_BRANCH_STATUS_MISSING")
    if not evaluator.get("phase_branch_evidence_sha256") or evaluator.get("phase_branch_evidence_sha256") not in source_hashes:
        blockers.append("PHASE_BRANCH_EVIDENCE_NOT_VERIFIED")

    metrics = evaluator.get("metrics") if isinstance(evaluator.get("metrics"), Mapping) else {}
    thresholds = evaluator.get("approved_thresholds") if isinstance(evaluator.get("approved_thresholds"), Mapping) else {}
    max_abs = metrics.get("max_abs_residual_m")
    max_standardized = metrics.get("max_standardized_residual")
    limit_abs = thresholds.get("max_abs_residual_m")
    limit_standardized = thresholds.get("max_standardized_residual")
    minimum = thresholds.get("minimum_validation_observations")
    observation_count = metrics.get("validation_observation_count")
    numeric_values = (max_abs, max_standardized, limit_abs, limit_standardized)
    if (any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
            for value in numeric_values)
            or any(value < 0 for value in numeric_values)):
        blockers.append("EVALUATOR_METRICS_OR_THRESHOLDS_INVALID")
    if (isinstance(minimum, bool) or not isinstance(minimum, int) or minimum <= 0
            or isinstance(observation_count, bool) or not isinstance(observation_count, int)
            or observation_count < minimum or observation_count != len(holdout_obs)):
        blockers.append("VALIDATION_SAMPLE_COUNT_BELOW_APPROVED_MINIMUM")
    if thresholds.get("approval_status") != "APPROVED" or not thresholds.get("approval_id"):
        blockers.append("THRESHOLD_POLICY_NOT_INDEPENDENTLY_APPROVED")

    reported_decision = evaluator.get("decision")
    if reported_decision not in _SCIENCE_STATES:
        blockers.append("EVALUATOR_DECISION_INVALID")
    if blockers:
        science_decision = "BLOCKED"
    elif branch_status == "ambiguous" or reported_decision == "INCONCLUSIVE":
        science_decision = "INCONCLUSIVE"
    elif reported_decision == "FAIL" or max_abs > limit_abs or max_standardized > limit_standardized:
        science_decision = "FAIL"
    elif reported_decision == "PASS":
        science_decision = "PASS"
    else:
        science_decision = "BLOCKED"

    readiness = "VALIDATED_PASS" if science_decision == "PASS" else (
        "VALIDATED_FAIL" if science_decision == "FAIL" else "NOT_VALIDATED")
    return {
        "schema_version": "1.0",
        "kind": "SCOPED_SCIENCE_ADMISSION_DIAGNOSTIC",
        "status": science_decision,
        "scope_sha256": scope_hash,
        "execution": {"status": execution_state},
        "software_capability": {"status": software_state, "engine_build_digest": build_digest,
                                "h5py_version": h5py_version},
        "product_validation": {"status": product_state,
                               "structural_check_status": hdf5.get("structural_check_status"),
                               "issues": hdf5_issues},
        "quality_evidence": {"status": quality_state,
                             "scientific_readiness": "NOT_VALIDATED"},
        "scientific_decision": science_decision,
        "scientific_readiness": readiness,
        "scientific_acceptance": science_decision == "PASS",
        "blockers": sorted(set(blockers)),
        "limitations": [
            "Execution success, software capability, structural HDF5 PASS and ledger PASS are separate from science decision.",
            "Evidence hashes and disjoint IDs do not, by themselves, prove independent observations; the evaluator receipt must document prior-use review.",
            "A PASS applies only to the exact scope and source hashes bound in this receipt.",
        ],
    }
