from types import SimpleNamespace

import insar_monitor.processing.native_pipeline as native_pipeline
from insar_monitor.desktop_guidance import (
    GUIDANCE_POLICY_VERSION, ps_parameter_guidance, safe_stack_parameter_guidance,
    sbas_parameter_guidance,
)
from insar_monitor.desktop_jobs import validate_decision_provenance


def _reader(**updates):
    values = {
        "dates": ("2025-01-01", "2025-01-13"),
        "uncertainty_type": "NONE",
        "uncertainty_reference_pixel": None,
        "has_components": True,
        "has_valid_mask": True,
        "has_coherence": True,
    }
    values.update(updates)
    return SimpleNamespace(**values)


def test_guidance_only_recommends_values_supported_by_header_facts():
    guidance = sbas_parameter_guidance(_reader(
        uncertainty_type="COVARIANCE", uncertainty_reference_pixel=(2, 3)))

    assert guidance["schema_version"] == "sarvex-sbas-guidance/1"
    assert guidance["analysis_scope"] == "bounded_header_metadata_only"
    assert guidance["facts"]["dates"] == ["2025-01-01", "2025-01-13"]
    by_parameter = {item["parameter"]: item for item in guidance["recommendations"]}
    assert by_parameter["reference_epoch"]["value"] == "2025-01-01"
    assert by_parameter["uncertainty_mode"]["value"] == "provided"
    assert by_parameter["uncertainty_mode"]["evidence"]["reference_pixel"] == [2, 3]
    assert by_parameter["component_policy"]["value"] == "same_reference"
    assert {item["parameter"] for item in guidance["manual_decisions"]} >= {
        "reference_pixel", "coherence_min"}
    assert guidance["scientific_readiness"] == "NOT_VALIDATED"


def test_guidance_keeps_missing_uncertainty_and_validity_as_explicit_choices():
    guidance = sbas_parameter_guidance(_reader(
        uncertainty_type="NONE", has_components=False, has_valid_mask=False,
        has_coherence=False))

    assert all(item["parameter"] != "uncertainty_mode" for item in guidance["recommendations"])
    assert all(item["parameter"] != "component_policy" for item in guidance["recommendations"])
    decisions = {item["parameter"]: item["reason_code"] for item in guidance["manual_decisions"]}
    assert decisions["uncertainty_mode"] == "INPUT_HAS_NO_UNCERTAINTY_PRODUCT"
    assert decisions["mask_policy"] == "VALIDITY_SUPPORT_NOT_DECLARED"
    assert decisions["coherence_min"] == "COHERENCE_LAYER_ABSENT"


def test_decision_provenance_accepts_safe_codes_and_rejects_paths():
    record = {
        "schema_version": "sarvex-parameter-decisions/1",
        "mode": "user",
        "entries": [{"parameter": "reference_pixel", "selected_value": [12, 8],
                     "source": "manual_input", "basis_code": "USER_INPUT"}],
    }
    assert validate_decision_provenance(record) == record
    unsafe = {**record, "entries": [{**record["entries"][0], "selected_value": "C:\\data\\token"}]}
    try:
        validate_decision_provenance(unsafe)
    except ValueError as error:
        assert "JOB_DECISION_PROVENANCE_INVALID" in str(error)
    else:
        raise AssertionError("file paths must not be stored as decision values")


def test_ps_guidance_uses_only_declared_resource_facts(monkeypatch):
    monkeypatch.setattr(native_pipeline, "_pipeline_config", lambda _: SimpleNamespace(
        network_neighbors=8, max_working_memory_mb=4096))
    monkeypatch.setattr(native_pipeline, "_prepared_ps_temporal_preflight",
        lambda path, parameters, execution: {
            "point_count": 100, "epoch_count": 20,
            "input_array_bytes": 100 * 20 * 8,
        })
    standard = ps_parameter_guidance("synthetic-stack.h5")
    assert standard["policy_version"] == GUIDANCE_POLICY_VERSION
    assert standard["recommendations"][0]["parameter"] == "ps_execution_mode"
    assert standard["recommendations"][0]["value"] == "standard"
    assert standard["manual_decisions"][0]["parameter"] == "reference_point_id"
    assert standard["scientific_readiness"] == "NOT_VALIDATED"

    monkeypatch.setattr(native_pipeline, "_prepared_ps_temporal_preflight",
        lambda path, parameters, execution: {
            "point_count": 2_000_000, "epoch_count": 500,
            "input_array_bytes": 2_000_000 * 500 * 8,
        })
    tiled = ps_parameter_guidance("synthetic-stack.h5")
    assert tiled["recommendations"][0]["value"] == "tiled"
    assert tiled["recommendations"][0]["backend_tile_config"] == {}
    assert tiled["recommendations"][0]["basis_code"] == "ESTIMATED_WORKING_SET_EXCEEDS_DEFAULT_BUDGET"
    assert tiled["facts"]["estimated_standard_working_bytes"] > tiled["facts"]["standard_budget_bytes"]


def _safe_report(epoch_count=5):
    return {
        "status": "MULTIBURST_STACK_ASSEMBLED_STRUCTURALLY_VALIDATED",
        "epoch_count": epoch_count,
        "subswath": "IW2",
        "polarization": "VV",
        "selected_asset_bytes": 123456,
        "epochs": [{
            "epoch_index": index,
            "acquisition_id": f"202501{index + 1:02d}T050000",
            "acquired_at": f"2025-01-{index + 1:02d}T05:00:00Z",
        } for index in range(epoch_count)],
    }


def test_safe_guidance_is_versioned_and_leaves_physical_choices_manual():
    guidance = safe_stack_parameter_guidance(_safe_report(), "safe_sbas")
    by_parameter = {item["parameter"]: item for item in guidance["recommendations"]}
    assert guidance["policy_version"] == GUIDANCE_POLICY_VERSION
    assert by_parameter["swath"]["value"] == "IW2"
    assert by_parameter["polarization"]["value"] == "VV"
    assert by_parameter["reference_date"]["value"] == "20250101"
    assert by_parameter["reference_date"]["scope"] == "relative_temporal_datum_only"
    assert by_parameter["connections"]["value"] == 2
    assert {item["parameter"] for item in guidance["manual_decisions"]} >= {
        "dem", "orbit_inputs", "selected_bursts", "per_burst_reference", "esd_prior"}
    assert guidance["scientific_readiness"] == "NOT_VALIDATED"

    insufficient = safe_stack_parameter_guidance(_safe_report(3), "safe_ps")
    assert insufficient["blocking_issues"] == [{
        "code": "SAFE_STACK_EPOCHS_BELOW_METHOD_MINIMUM", "required": 4, "observed": 3}]
    assert {item["parameter"] for item in insufficient["manual_decisions"]} >= {
        "reference_point_id", "points"}


def test_decision_provenance_v2_persists_policy_version():
    record = {
        "schema_version": "sarvex-parameter-decisions/2",
        "policy_version": GUIDANCE_POLICY_VERSION,
        "mode": "user",
        "entries": [{"parameter": "reference_date", "selected_value": "20250101",
                     "source": "accepted_recommendation", "basis_code": "FIRST_STACK_EPOCH_TEMPORAL_DATUM"}],
    }
    assert validate_decision_provenance(record) == record
    invalid = {**record, "policy_version": "sarvex-user-guidance/latest"}
    try:
        validate_decision_provenance(invalid)
    except ValueError as error:
        assert "JOB_DECISION_PROVENANCE_INVALID" in str(error)
    else:
        raise AssertionError("unversioned parameter policies must be rejected")
