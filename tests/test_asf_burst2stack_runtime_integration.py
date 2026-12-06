"""Opt-in offline integration against the pinned ASF runtime interpreter."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


def test_real_pinned_burst2safe_builds_two_complete_offline_safes():
    asf_python = os.environ.get("INSAR_TEST_ASF_PYTHON")
    if not asf_python:
        pytest.skip("set INSAR_TEST_ASF_PYTHON to a pinned ASF Python interpreter")
    runtime_python = Path(asf_python).resolve(strict=True)
    repository = Path(__file__).resolve().parents[1]
    script = repository / "scripts" / "asf_burst2stack_runtime_integration.py"
    worker = repository / "src" / "insar_monitor" / "asf_local_worker.py"
    completed = subprocess.run(
        [sys.executable, "-I", "-B", str(script), "--asf-python", str(runtime_python),
         "--worker-script", str(worker)], cwd=repository, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        errors="replace", timeout=240, shell=False)
    assert completed.returncode == 0, completed.stdout[-3000:] + completed.stderr[-3000:]
    record = json.loads(completed.stdout.splitlines()[-1])
    assert record["status"] == "REAL_PINNED_BURST2SAFE_INTEGRATION_PASSED"
    assert record["upstream_version"] == "2.0.3"
    assert record["network_started"] is False
    assert record["scientific_acceptance"] is False
    assert [item["epoch_index"] for item in record["epochs"]] == [0, 1]
    assert all(item["safe_files"] >= 18 for item in record["epochs"])
