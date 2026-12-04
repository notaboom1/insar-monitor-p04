"""V3 CLI wiring for the product-bound V2 comparison API."""
import json
from types import SimpleNamespace

import pytest

from insar_monitor import cli, comparison


def _report(decision):
    return {"report_sha256": "a" * 64, "decision": decision,
        "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False}


def test_compare_products_cli_runs_explicit_request_and_reports_persisted_identity(tmp_path, monkeypatch, capsys):
    request = tmp_path / "request.json"
    request.write_text("{}", encoding="utf-8")
    report_directory = tmp_path / "reports"
    calls = []
    monkeypatch.setattr(cli, "configure_logging", lambda level: None)
    monkeypatch.setattr(comparison, "run_comparison_request", lambda path, output: (
        calls.append((path, output)) or {"path": str(report_directory / "comparison.json"),
            "report": _report("NUMERICAL_PASS")}))

    result = cli.main(["compare-products", str(request), "--reports-dir", str(report_directory)])

    assert result == 0
    assert calls == [(request, report_directory)]
    summary = json.loads(capsys.readouterr().out)
    assert summary == {"report_path": str(report_directory / "comparison.json"),
        "report_sha256": "a" * 64, "decision": "NUMERICAL_PASS",
        "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False}


@pytest.mark.parametrize(("decision", "exit_code"), [
    ("NUMERICAL_FAIL", 2), ("FAIL", 2), ("INCONCLUSIVE", 3), ("BLOCKED", 4),
])
def test_compare_products_cli_preserves_nonpass_decision_and_exit_code(
        tmp_path, monkeypatch, capsys, decision, exit_code):
    request = tmp_path / "request.json"
    request.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(cli, "configure_logging", lambda level: None)
    monkeypatch.setattr(comparison, "run_comparison_request", lambda *_: {
        "path": str(tmp_path / "reports" / "comparison.json"), "report": _report(decision)})

    with pytest.raises(SystemExit) as error:
        cli.main(["compare-products", str(request), "--reports-dir", str(tmp_path / "reports")])

    assert error.value.code == exit_code
    assert json.loads(capsys.readouterr().out)["decision"] == decision
