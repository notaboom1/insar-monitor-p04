"""A successful native exit without an output must not become a successful control."""
import importlib.util
import json
from pathlib import Path
import sys

import pytest


def test_missing_output_after_zero_exit_is_failed(tmp_path,monkeypatch):
    scripts=Path(__file__).resolve().parents[1]/"scripts"
    monkeypatch.syspath_prepend(str(scripts))
    spec=importlib.util.spec_from_file_location("esd_runner_test",scripts/"run_same_platform_esd_control.py")
    runner=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    monkeypatch.setattr(runner.control,"control",tmp_path)
    monkeypatch.setattr(runner.control,"root",tmp_path)
    prior=tmp_path/"snap-v9-both-original-eof-relative-paths"
    prior.mkdir()
    (prior/"execution.json").write_text(json.dumps({"status":"GEOMETRIC_PHASE_CONTROL_COMPLETED_NOT_PHASE_ACCEPTED","input_sha256":{}}),encoding="utf-8")
    runner.control.graph(prior/"geometric-phase.xml",[
        ("Reference","Read",[],{}),("Secondary","Read",[],{}),
        ("BackGeocoding","Back-Geocoding",["Reference","Secondary"],{})])
    monkeypatch.setattr(runner.control,"run",lambda *a:{"exit_code":0,"elapsed_seconds":1.})
    monkeypatch.setattr(sys,"argv",["runner"])
    with pytest.raises(SystemExit) as error:runner.main()
    assert error.value.code==1
    report=json.loads((tmp_path/"snap-v10-esd-control/execution.json").read_text(encoding="utf-8"))
    assert report["execution"]["exit_code"]==0
    assert report["status"]=="FAILED"
    assert "error" in report
