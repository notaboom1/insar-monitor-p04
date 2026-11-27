import hashlib
import json

import pytest

from insar_monitor.pair_review import load_pair_result


@pytest.fixture
def pair_document(tmp_path):
    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir()
    artifact = evidence_dir / "source.json"
    artifact.write_text('{"source":"synthetic"}', encoding="utf-8")
    content = artifact.read_bytes()
    doc = {
        "schema_version": 1,
        "scientific_status": "NOT_VALIDATED",
        "physical_validation_complete": False,
        "GNSS_displacement_used_for_selection": False,
        "pair": {"target": "T", "reference": "R", "units": "mm",
                 "contrast": "target_minus_reference", "reference_date": "2024-01-01",
                 "track": "synthetic"},
        "cycle_mm": 28.0,
        "models": [{"id": "M1"}],
        "epochs": [
            {"date": "2024-01-01", "wrapped_los_mm": 0.0,
             "candidates": [{"cycle": 0, "los_mm": 0.0, "model_ids": ["M1"]}]},
            {"date": "2024-01-13", "wrapped_los_mm": 2.0,
             "candidates": [{"cycle": 0, "los_mm": 2.0, "model_ids": ["M1"]}]},
        ],
        "source_artifacts": [{"path": "evidence/source.json", "bytes": len(content),
                              "sha256": hashlib.sha256(content).hexdigest()}],
    }
    source = tmp_path / "result.json"
    source.write_text(json.dumps(doc), encoding="utf-8")
    return source, doc


def test_pair_review_recomputes_states_and_never_accepts_los(pair_document):
    source, _ = pair_document
    doc, _ = load_pair_result(source)
    assert [epoch["state"] for epoch in doc["epochs"]] == ["REFERENCE_ONLY", "COMMON_CANDIDATE"]
    assert all(epoch["accepted_los_mm"] is None for epoch in doc["epochs"])
    assert doc["source_integrity"] == "VERIFIED"


@pytest.mark.parametrize("field,value", [
    ("GNSS_displacement_used_for_selection", True),
    ("scientific_status", "VALIDATED"),
    ("physical_validation_complete", True),
])
def test_pair_review_rejects_promoted_or_gnss_selected_input(pair_document, field, value):
    source, doc = pair_document
    doc[field] = value
    source.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError):
        load_pair_result(source)


def test_pair_review_rejects_unvalidated_accepted_displacement(pair_document):
    source, doc = pair_document
    doc["epochs"][1]["accepted_los_mm"] = 2.0
    source.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match="cannot contain an accepted LOS"):
        load_pair_result(source)


def test_pair_review_rejects_changed_evidence(pair_document):
    source, _ = pair_document
    (source.parent / "evidence" / "source.json").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="integrity"):
        load_pair_result(source)
