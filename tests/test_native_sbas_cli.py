"""Native engine CLI integration on explicitly synthetic prepared observations."""
from dataclasses import asdict
import json
import sys

import pytest

from insar_monitor import cli
from test_native_sbas_workflow import config, input_stack


def invoke(monkeypatch, *arguments):
    monkeypatch.setattr(sys, "argv", ["insar-monitor", *map(str, arguments)])
    monkeypatch.setattr(cli, "configure_logging", lambda level: None)
    cli.main()


def parameters(tmp_path):
    path = tmp_path / "parameters.json"
    path.write_text(json.dumps(asdict(config())), encoding="utf-8")
    return path


def test_cli_runs_verifies_and_exports_actual_numerical_product(tmp_path, monkeypatch, capsys):
    source = input_stack(tmp_path)
    out = tmp_path / "native result"
    invoke(monkeypatch, "run-native-sbas", source, "--parameters", parameters(tmp_path), "--output-dir", out)
    report = json.loads(capsys.readouterr().out)
    assert report["pixel_counts"]["SOLVED"] == 3
    assert report["scientific_readiness"] == "NOT_VALIDATED"
    invoke(monkeypatch, "verify-native-sbas", out)
    assert json.loads(capsys.readouterr().out)["status"] == "INTEGRITY_VERIFIED"
    csv = tmp_path / "trajectories.csv"
    invoke(monkeypatch, "export-native-sbas-csv", out, "--output", csv)
    assert json.loads(capsys.readouterr().out)["scientific_readiness"] == "NOT_VALIDATED"
    assert csv.is_file() and "los_m" in csv.read_text(encoding="utf-8").splitlines()[0]
    exported = tmp_path / "interoperable data"
    invoke(monkeypatch, "export-native-sbas-mintpy", out, "--output-dir", exported)
    assert json.loads(capsys.readouterr().out)["scientific_acceptance"] is False
    assert (exported / "timeseries.h5").is_file()
    assert (exported / "velocity.h5").is_file()


def test_cli_rejects_existing_output_and_does_not_touch_input(tmp_path, monkeypatch):
    source = input_stack(tmp_path)
    before = source.read_bytes()
    with pytest.raises(SystemExit) as failure:
        invoke(monkeypatch, "run-native-sbas", source, "--parameters", parameters(tmp_path),
               "--output-dir", tmp_path)
    assert failure.value.code == 1
    assert source.read_bytes() == before


def test_cli_invalid_configuration_fails_without_a_product(tmp_path, monkeypatch):
    source = input_stack(tmp_path)
    params = tmp_path / "bad.json"
    params.write_text('{"invented_setting":true}', encoding="utf-8")
    target = tmp_path / "missing"
    with pytest.raises(SystemExit) as failure:
        invoke(monkeypatch, "run-native-sbas", source, "--parameters", params, "--output-dir", target)
    assert failure.value.code == 1 and not target.exists()


def test_cli_incomplete_run_is_not_verified(tmp_path, monkeypatch):
    with pytest.raises(SystemExit) as failure:
        invoke(monkeypatch, "verify-native-sbas", tmp_path)
    assert failure.value.code == 1


def test_standalone_worker_separates_progress_from_json_result(tmp_path, capsys):
    from insar_monitor.processing.native_sbas_cli import main
    source = input_stack(tmp_path)
    out = tmp_path / "worker output"
    assert main(["run", str(source), "--parameters", str(parameters(tmp_path)),
                 "--output-dir", str(out), "--progress-json"]) == 0
    result = capsys.readouterr()
    assert json.loads(result.out)["state"] == "COMPLETED"
    assert all("stage" in json.loads(line) for line in result.err.splitlines())
    assert main(["verify", str(tmp_path / "missing")]) == 1
    assert json.loads(capsys.readouterr().err)["scientific_readiness"] == "NOT_VALIDATED"


def test_worker_json_handles_unicode_paths_through_legacy_ascii_pipe(tmp_path, monkeypatch):
    import io
    from insar_monitor.processing.native_sbas_cli import main
    source = input_stack(tmp_path)
    destination = tmp_path / "українські результати"
    stream = io.BytesIO()
    pipe = io.TextIOWrapper(stream, encoding="ascii")
    monkeypatch.setattr(sys, "stdout", pipe)
    assert main(["run", str(source), "--parameters", str(parameters(tmp_path)),
                 "--output-dir", str(destination)]) == 0
    pipe.flush()
    assert json.loads(stream.getvalue().decode("ascii"))["state"] == "COMPLETED"
