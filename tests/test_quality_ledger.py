import hashlib
import json

import pytest

from insar_monitor.quality_ledger import assess_ledger, load_and_assess_ledger


@pytest.fixture
def ledger(tmp_path):
    folder = tmp_path / "evidence"
    folder.mkdir()
    source = folder / "observation.json"
    source.write_text('{"kind":"synthetic"}', encoding="utf-8")
    payload = source.read_bytes()
    entry = {"path": "evidence/observation.json", "bytes": len(payload),
             "sha256": hashlib.sha256(payload).hexdigest()}
    doc = {"schema_version": 1, "scope": "synthetic unit fixture", "gates": [{
        "id": "coverage", "status": "PASS", "observation": "12 of 12 test windows",
        "uncertainty": "Synthetic software behavior only; no geodetic uncertainty assessed.",
        "limitations": ["Not scientific validation."], "evidence": [entry],
    }]}
    return tmp_path, doc


def test_verified_evidence_gate_pass_never_promotes_scientific_readiness(ledger):
    root, doc = ledger
    result = assess_ledger(doc, root)
    assert result["gate_status"] == "PASS"
    assert result["scientific_readiness"] == "NOT_VALIDATED"
    assert result["gates"][0]["evidence_count"] == 1


def test_changed_evidence_downgrades_declared_pass_to_blocked(ledger):
    root, doc = ledger
    byte_count = doc["gates"][0]["evidence"][0]["bytes"]
    (root / "evidence" / "observation.json").write_text("x" * byte_count, encoding="utf-8")
    result = assess_ledger(doc, root)
    assert result["gate_status"] == "BLOCKED"
    assert result["gates"][0]["declared_status"] == "PASS"
    assert "SHA-256" in result["gates"][0]["reasons"][0]


@pytest.mark.parametrize("entry_path", ["../outside.json", "C:/outside.json", "evidence\\observation.json"])
def test_unsafe_evidence_path_blocks_gate(ledger, entry_path):
    root, doc = ledger
    doc["gates"][0]["evidence"][0]["path"] = entry_path
    result = assess_ledger(doc, root)
    assert result["gate_status"] == "BLOCKED"


def test_required_holdout_is_mandatory_for_gate(ledger):
    root, doc = ledger
    doc["gates"][0]["requires_holdout"] = True
    assert assess_ledger(doc, root)["gate_status"] == "BLOCKED"
    payload = b'{"kind":"synthetic","role":"heldout"}'
    (root / "evidence" / "heldout.json").write_bytes(payload)
    doc["gates"][0]["heldout_evidence"] = [{
        "path": "evidence/heldout.json", "bytes": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
    }]
    result = assess_ledger(doc, root)
    assert result["gate_status"] == "PASS"
    assert result["scientific_readiness"] == "NOT_VALIDATED"


@pytest.mark.parametrize("heldout_path", [
    "evidence/observation.json", "./evidence/observation.json", "evidence/copied.json",
])
def test_required_holdout_cannot_reuse_source_content(ledger, heldout_path):
    root, doc = ledger
    gate = doc["gates"][0]
    source = gate["evidence"][0]
    (root / "evidence" / "copied.json").write_bytes(
        (root / source["path"]).read_bytes())
    gate["requires_holdout"] = True
    gate["heldout_evidence"] = [dict(source, path=heldout_path)]

    result = assess_ledger(doc, root)
    assert result["gate_status"] == "BLOCKED"
    assert result["gates"][0]["declared_status"] == "PASS"
    assert any("reuses source evidence" in reason for reason in result["gates"][0]["reasons"])


@pytest.mark.parametrize("requirement", ["true", "false", 1, 0, None, [], {}])
def test_malformed_holdout_requirement_cannot_bypass_check(ledger, requirement):
    root, doc = ledger
    doc["gates"][0]["requires_holdout"] = requirement
    result = assess_ledger(doc, root)
    assert result["gate_status"] == "BLOCKED"
    assert "requires_holdout must be a boolean." in result["gates"][0]["reasons"]


def test_not_applicable_requires_explicit_reason(ledger):
    root, doc = ledger
    doc["gates"][0].update(status="NOT_APPLICABLE", evidence=[], limitations=[])
    assert assess_ledger(doc, root)["gate_status"] == "BLOCKED"
    doc["gates"][0]["limitations"] = ["No external validation is in scope for this unit check."]
    assert assess_ledger(doc, root)["gate_status"] == "NOT_APPLICABLE"


@pytest.mark.parametrize("reason", ["", "  ", "\n\t"])
def test_not_applicable_rejects_blank_reason(ledger, reason):
    root, doc = ledger
    doc["gates"][0].update(status="NOT_APPLICABLE", evidence=[], limitations=[reason])
    assert assess_ledger(doc, root)["gate_status"] == "BLOCKED"


def test_missing_uncertainty_blocks_a_pass(ledger):
    root, doc = ledger
    doc["gates"][0]["uncertainty"] = ""
    assert assess_ledger(doc, root)["gate_status"] == "BLOCKED"


def test_loader_bounds_and_parses_json(ledger):
    root, doc = ledger
    path = root / "ledger.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert load_and_assess_ledger(path)["gate_status"] == "PASS"


def test_duplicate_gate_ids_and_unknown_states_are_rejected(ledger):
    root, doc = ledger
    doc["gates"].append(dict(doc["gates"][0]))
    with pytest.raises(ValueError, match="unique"):
        assess_ledger(doc, root)
    doc["gates"] = [dict(doc["gates"][0], id="other", status=[])]
    with pytest.raises(ValueError, match="Unsupported status"):
        assess_ledger(doc, root)
