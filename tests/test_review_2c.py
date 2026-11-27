"""Regression contracts for review step 2C (D08-D10, D23-D24, D27)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from insar_monitor.diagnostic_helpers import DiagnosticBlocked, require_tracked_helper
from insar_monitor.pair_review import load_pair_result


def _hash_from_isolated_package(root: Path) -> str:
    result = subprocess.run(
        [sys.executable, "-c", "from insar_monitor.provenance import code_hash; print(code_hash())"],
        env={"PYTHONPATH": str(root)}, capture_output=True, text=True, check=True,
    )
    return result.stdout.strip()


def test_nested_package_change_changes_code_identity(tmp_path):
    package_root = tmp_path / "copy"
    source = Path(__file__).parents[1] / "src" / "insar_monitor"
    shutil.copytree(source, package_root / "insar_monitor")
    before = _hash_from_isolated_package(package_root)
    nested = package_root / "insar_monitor" / "processing" / "identity_probe.py"
    nested.write_text("VALUE = 1\n", encoding="utf-8")
    after = _hash_from_isolated_package(package_root)
    assert before != after


def test_ignored_or_missing_helper_is_explicitly_blocked(tmp_path):
    hidden = tmp_path / "work" / "helper.py"
    hidden.parent.mkdir()
    hidden.write_text("raise RuntimeError('must not execute')", encoding="utf-8")
    with pytest.raises(DiagnosticBlocked, match="scripts/helpers"):
        require_tracked_helper(tmp_path, "work/helper.py")
    with pytest.raises(DiagnosticBlocked, match="BLOCKED"):
        require_tracked_helper(tmp_path, "scripts/helpers/missing.py")


def test_helper_must_be_tracked_and_existing_tracked_helper_is_allowed(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    helper = tmp_path / "scripts" / "helpers" / "safe.py"
    helper.parent.mkdir(parents=True)
    helper.write_text("VALUE = 1\n", encoding="utf-8")
    with pytest.raises(DiagnosticBlocked, match="not tracked"):
        require_tracked_helper(tmp_path, "scripts/helpers/safe.py")
    subprocess.run(["git", "-C", str(tmp_path), "add", "scripts/helpers/safe.py"], check=True)
    assert require_tracked_helper(tmp_path, "scripts/helpers/safe.py") == helper.resolve()


def test_calern_diagnostics_do_not_import_ignored_work_helper_at_module_load():
    root = Path(__file__).parents[1]
    names = [
        "assemble_calern_three_burst_control.py",
        "audit_calern_metadata_impact.py",
        "check_calern_canonical_provider_phase.py",
        "isolate_calern_phase_metadata.py",
        "run_calern_matched_geometry_control.py",
        "run_calern_three_burst_esd_control.py",
    ]
    for name in names:
        source = (root / "scripts" / name).read_text(encoding="utf-8")
        assert "import run_calern_tops_deramp as m" not in source
        assert "work/paris-validation/calern-metadata-search'))" not in source
        assert 'load_tracked_helper(REPO, "scripts/helpers/run_calern_tops_deramp.py")' in source


def _pair_document(tmp_path: Path) -> Path:
    evidence = tmp_path / "evidence" / "source.bin"
    evidence.parent.mkdir()
    evidence.write_bytes(b"source")
    digest = hashlib.sha256(evidence.read_bytes()).hexdigest()
    doc = {
        "schema_version": 1, "scientific_status": "NOT_VALIDATED",
        "physical_validation_complete": False, "GNSS_displacement_used_for_selection": False,
        "pair": {"units": "mm", "contrast": "target_minus_reference", "target": "T",
                 "reference": "R", "reference_date": "2026-01-01", "track": "TEST"},
        "cycle_mm": 10.0, "models": [{"id": "M1"}, {"id": "M2"}],
        "epochs": [
            {"date": "2026-01-01", "wrapped_los_mm": 0.0, "accepted_los_mm": None,
             "candidates": [{"cycle": 0, "los_mm": 0.0, "model_ids": ["M1", "M2"]}]},
            {"date": "2026-01-02", "wrapped_los_mm": 1.0, "accepted_los_mm": None,
             "candidates": [{"cycle": 0, "los_mm": 1.0, "model_ids": ["M1"]},
                            {"cycle": 1, "los_mm": 11.0, "model_ids": ["M2"]}]},
        ],
        "source_artifacts": [{"path": "evidence/source.bin", "bytes": 6, "sha256": digest}],
        "limitations": ["synthetic regression input"],
    }
    path = tmp_path / "result.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_pair_review_keeps_ambiguous_los_unaccepted(tmp_path):
    doc, _ = load_pair_result(_pair_document(tmp_path))
    assert doc["epochs"][1]["state"] == "AMBIGUOUS"
    assert doc["epochs"][1]["accepted_los_mm"] is None
    assert doc["source_integrity"] == "VERIFIED"


@pytest.mark.parametrize("field,value,match", [
    ("GNSS_displacement_used_for_selection", True, "exclude GNSS"),
    ("scientific_status", "VALIDATED", "cannot accept"),
])
def test_pair_review_rejects_scientific_promotion(tmp_path, field, value, match):
    path = _pair_document(tmp_path)
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc[field] = value
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match=match):
        load_pair_result(path)


def test_amplitude_summary_has_no_unbound_test_count():
    script = (Path(__file__).parents[1] / "scripts" / "summarize_amplitude_correspondence.py").read_text(encoding="utf-8")
    assert '"passed": 31' not in script
    assert '"status": "NOT_PROVIDED"' in script
