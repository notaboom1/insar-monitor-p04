"""Receipt and bounded-process supervision regressions for native adapters."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import time

import pytest

from insar_monitor.processing import launch_contract
from insar_monitor.processing.launch_contract import (
    LaunchContractError,
    fingerprint,
    prepare_receipt,
    verify_receipt,
)
from insar_monitor.processing.supervisor import run_supervised


def test_tree_fingerprint_binds_bytes_even_when_names_stay_the_same(tmp_path):
    source = tmp_path / "SAFE"
    source.mkdir()
    (source / "manifest.safe").write_bytes(b"same-date-original")
    before = fingerprint(source, label="SAFE", kind="tree")
    (source / "manifest.safe").write_bytes(b"same-date-replaced")
    after = fingerprint(source, label="SAFE", kind="tree")
    assert before["path"] == after["path"]
    assert before["sha256"] != after["sha256"]


def test_tree_fingerprint_rejects_nested_symlink(tmp_path):
    source = tmp_path / "SAFE"
    source.mkdir()
    outside = tmp_path / "outside.dat"
    outside.write_bytes(b"outside")
    try:
        (source / "linked.dat").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation is unavailable in this environment")
    with pytest.raises(LaunchContractError, match="nested file symlink"):
        fingerprint(source, label="SAFE", kind="tree")


def test_receipt_rejects_wrong_executable_and_stale_expiry(tmp_path, monkeypatch):
    tool = tmp_path / "tool-a"
    wrong = tmp_path / "tool-b"
    tool.write_text("a")
    wrong.write_text("b")

    def observed(executable, **kwargs):
        resolved = Path(executable).resolve()
        digest = hashlib.sha256(resolved.read_bytes()).hexdigest()
        return {"path": str(resolved), "sha256": digest,
                "fingerprint": hashlib.sha256((str(resolved) + digest).encode()).hexdigest()}

    monkeypatch.setattr(launch_contract, "observe_engine", observed)
    receipt_path = tmp_path / "receipt.json"
    contract = {"workflow": "test"}
    prepare_receipt(receipt_path, adapter="test", contract=contract, input_specs=[],
                    evidence_specs=[], executable=tool, cwd=tmp_path)
    with pytest.raises(LaunchContractError, match="engine executable or observed version probe changed"):
        verify_receipt(receipt_path, adapter="test", contract=contract,
                       executable=wrong, cwd=tmp_path)

    now = datetime.now(timezone.utc)
    monkeypatch.setattr(launch_contract, "_utc_now", lambda: now + timedelta(hours=2))
    with pytest.raises(LaunchContractError, match="stale"):
        verify_receipt(receipt_path, adapter="test", contract=contract,
                       executable=tool, cwd=tmp_path)


def test_declared_engine_build_must_match_runtime_environment(tmp_path, monkeypatch):
    tool = tmp_path / "tool"
    tool.write_text("engine")
    digest = "a" * 64

    def observed(executable, **kwargs):
        resolved = Path(executable).resolve()
        content = hashlib.sha256(resolved.read_bytes()).hexdigest()
        return {"path": str(resolved), "sha256": content, "fingerprint": content}

    monkeypatch.setattr(launch_contract, "observe_engine", observed)
    monkeypatch.setenv("INSAR_ENGINE_BUILD_DIGEST", digest)
    receipt_path = tmp_path / "receipt.json"
    declared = {"name": "test-engine", "build_digest": digest}
    prepare_receipt(receipt_path, adapter="test", contract={}, input_specs=[],
                    evidence_specs=[], executable=tool, cwd=tmp_path,
                    declared_engine=declared)
    monkeypatch.setenv("INSAR_ENGINE_BUILD_DIGEST", "b" * 64)
    with pytest.raises(LaunchContractError, match="INSAR_ENGINE_BUILD_DIGEST is missing or differs"):
        verify_receipt(receipt_path, adapter="test", contract={}, executable=tool,
                       cwd=tmp_path, declared_engine=declared)


def test_supervisor_caps_retained_log_and_hashes_full_stream(tmp_path):
    output = tmp_path / "bounded.log"
    code = "import sys; sys.stdout.write('x' * 10000); sys.stdout.flush()"
    result = run_supervised([sys.executable, "-c", code], cwd=tmp_path,
                            log_path=output, timeout_seconds=10, max_log_bytes=97)
    assert result.returncode == 0
    assert result.log_bytes_total == 10000
    assert result.log_bytes_retained == 97
    assert result.log_truncated is True
    assert output.stat().st_size == 97
    assert result.log_sha256 == hashlib.sha256(b"x" * 10000).hexdigest()
    assert result.process_tree_stopped is True


def test_supervisor_starts_worker_when_attempt_log_path_is_deep(tmp_path):
    attempt_directory = tmp_path
    while len(str((attempt_directory / "worker.log").resolve())) < 235:
        attempt_directory = attempt_directory / "nested-run-0123456789"
    output = attempt_directory / "worker.log"
    assert len(str(output.resolve())) < 260

    result = run_supervised([sys.executable, "-c", "print('worker-ok')"],
                            cwd=tmp_path, log_path=output, timeout_seconds=10)

    assert result.returncode == 0
    assert output.read_text(encoding="utf-8").strip() == "worker-ok"
    assert result.process_tree_stopped is True


def test_supervisor_terminates_process_on_timeout_on_supported_platforms(tmp_path):
    result = run_supervised([sys.executable, "-c", "import time; time.sleep(30)"],
                            cwd=tmp_path, log_path=tmp_path / "single-timeout.log",
                            timeout_seconds=0.5)
    assert result.timed_out is True
    assert result.process_tree_stopped is True
    assert result.returncode is not None


def test_supervisor_stops_owned_process_group_on_timeout(tmp_path):
    if not Path("/proc").is_dir():
        pytest.skip("descendant liveness assertion requires Linux /proc")
    pid_file = tmp_path / "child.pid"
    child_code = "import time; time.sleep(30)"
    parent_code = (
        "import pathlib,subprocess,sys,time; "
        f"child=subprocess.Popen([sys.executable,'-c',{child_code!r}]); "
        f"pathlib.Path({str(pid_file)!r}).write_text(str(child.pid)); "
        "time.sleep(30)"
    )
    result = run_supervised([sys.executable, "-c", parent_code], cwd=tmp_path,
                            log_path=tmp_path / "timeout.log", timeout_seconds=0.5)
    assert result.timed_out is True
    assert result.process_tree_stopped is True
    child_pid = int(pid_file.read_text())
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        stat_path = Path(f"/proc/{child_pid}/stat")
        if not stat_path.exists():
            break
        stat_fields = stat_path.read_text().split()
        if len(stat_fields) > 2 and stat_fields[2] == "Z":
            break
        time.sleep(0.025)
    else:
        pytest.fail("timed out process retained a live descendant")
