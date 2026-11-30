"""Negative file/serialization contracts for the offline quality evaluator."""
import json
from pathlib import Path
import sys

import pytest

from insar_monitor import cli, quality
from insar_monitor.geodesy._validation import GeodeticContractError, canonical_hash
from test_quality_scientific import write_quality_case


def assert_blocked_serializable(result, reason):
    assert result["scientific_decision"] == "BLOCKED"
    assert result["reason_codes"] == [reason]
    assert result["report_id"] == canonical_hash({k: v for k, v in result.items() if k != "report_id"})
    json.dumps(result, allow_nan=False)


def run_cli(monkeypatch, manifest, output):
    monkeypatch.setattr(sys, "argv", ["insar-monitor", "validate-science", str(manifest), "--output", str(output)])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    return exc.value.code


def test_nul_manifest_path_produces_blocked_report():
    result = quality.load_and_assess_quality("invalid\x00manifest.json")
    assert_blocked_serializable(result, "QUALITY_UNSAFE_PATH")


@pytest.mark.parametrize("bad, reason", [("invalid\x00control.json", "QUALITY_UNSAFE_PATH"),
                                         ("invalid\ud800control.json", "QUALITY_JSON_INVALID")])
def test_nul_and_non_utf8_evidence_paths_are_blocked(tmp_path, bad, reason):
    path = write_quality_case(tmp_path)
    manifest = json.loads(path.read_text())
    manifest["documents"]["controls"]["path"] = bad
    path.write_text(json.dumps(manifest), encoding="utf-8")
    assert_blocked_serializable(quality.load_and_assess_quality(path), reason)


def test_non_utf8_artifact_identifier_cannot_contaminate_blocked_report(tmp_path):
    path = write_quality_case(tmp_path)
    manifest = json.loads(path.read_text())
    manifest["artifacts"][0]["source_id"] = "\ud800"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    assert_blocked_serializable(quality.load_and_assess_quality(path), "QUALITY_JSON_INVALID")


def test_integer_beyond_json_parser_digit_limit_is_blocked(tmp_path):
    path = tmp_path / "manifest.json"
    path.write_bytes(b'{"schema_version":' + b"9" * 5000 + b"}")
    result = quality.load_and_assess_quality(path)
    expected = "QUALITY_JSON_INVALID" if sys.get_int_max_str_digits() else "QUALITY_SCHEMA_INVALID"
    assert_blocked_serializable(result, expected)


def test_deeply_nested_json_produces_blocked_report(tmp_path):
    path = tmp_path / "manifest.json"
    path.write_bytes(b'{"x":' + b"[" * 2000 + b"0" + b"]" * 2000 + b"}")
    result = quality.load_and_assess_quality(path)
    assert result["reason_codes"][0] in {"QUALITY_JSON_INVALID", "QUALITY_SCHEMA_INVALID"}
    assert_blocked_serializable(result, result["reason_codes"][0])


@pytest.mark.parametrize("value", [float("inf"), float("nan"), Path("not-json")])
def test_nonserializable_derived_report_never_keeps_pass(tmp_path, monkeypatch, value):
    path = write_quality_case(tmp_path)
    monkeypatch.setattr(quality, "_evaluate", lambda *_: {"scientific_decision": "PASS", "bad": value})
    result = quality.load_and_assess_quality(path)
    assert_blocked_serializable(result, "JSON_CONTRACT")
    assert "bad" not in result
    assert result["product_promotion"] is False


def test_input_inventory_includes_missing_documents_and_artifacts(tmp_path):
    path = write_quality_case(tmp_path)
    control = tmp_path / "controls.json"
    source = tmp_path / "synthetic-controls.txt"
    control.unlink()
    source.unlink()
    paths = quality.quality_manifest_input_paths(path)
    assert path in paths and control in paths and source in paths
    assert not control.exists() and not source.exists()


@pytest.mark.parametrize("missing_name", ["controls.json", "synthetic-controls.txt"])
def test_cli_will_not_write_report_into_missing_declared_input(tmp_path, monkeypatch, missing_name):
    path = write_quality_case(tmp_path)
    missing = tmp_path / missing_name
    missing.unlink()
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert run_cli(monkeypatch, path, missing) == 1
    assert not missing.exists()
    assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}


def test_valid_manifest_missing_evidence_still_saves_blocked_report(tmp_path, monkeypatch):
    path = write_quality_case(tmp_path)
    (tmp_path / "controls.json").unlink()
    output = tmp_path / "blocked-report.json"
    assert run_cli(monkeypatch, path, output) == 2
    assert_blocked_serializable(json.loads(output.read_text()), "QUALITY_INPUT_UNAVAILABLE")
    assert not (tmp_path / "controls.json").exists()


def test_cli_refuses_publication_after_manifest_changes(tmp_path, monkeypatch):
    path = write_quality_case(tmp_path)
    output = tmp_path / "later-declared-input.json"
    original = quality.load_and_assess_quality

    def assessment_then_change(manifest_path):
        report = original(manifest_path)
        manifest = json.loads(path.read_text())
        manifest["documents"]["controls"]["path"] = output.name
        path.write_text(json.dumps(manifest), encoding="utf-8")
        return report

    monkeypatch.setattr(quality, "load_and_assess_quality", assessment_then_change)
    assert run_cli(monkeypatch, path, output) == 1
    assert not output.exists()


def test_inventory_requires_exact_evaluated_manifest_digest(tmp_path):
    path = write_quality_case(tmp_path)
    result = quality.load_and_assess_quality(path)
    path.write_text(path.read_text() + "\n", encoding="utf-8")
    with pytest.raises(GeodeticContractError, match="QUALITY_MANIFEST_CHANGED"):
        quality.quality_manifest_input_paths(path, expected_sha256=result["manifest_sha256"])


def test_unparseable_manifest_cannot_publish_into_unknown_input_set(tmp_path, monkeypatch):
    path = tmp_path / "manifest.json"
    path.write_text('{"documents":', encoding="utf-8")
    output = tmp_path / "uncertain-input.json"
    assert_blocked_serializable(quality.load_and_assess_quality(path), "QUALITY_JSON_INVALID")
    assert run_cli(monkeypatch, path, output) == 1
    assert not output.exists()
