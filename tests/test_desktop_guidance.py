from types import SimpleNamespace

from insar_monitor.desktop_guidance import sbas_parameter_guidance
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
