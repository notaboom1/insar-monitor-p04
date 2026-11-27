"""Completion must not bypass quotas when the first poll sees exit zero."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from insar_monitor import multiburst_runner as runner
from insar_monitor.download_config import DownloadSettings


@pytest.mark.parametrize("size,free,deadline,message", [
    (1025, 4096, 20.0, "max_unpacked_bytes"),
    (1024, 99, 20.0, "Disk reserve"),
    (1024, 4096, 10.0, "deadline"),
])
def test_completed_process_still_enforces_limits(monkeypatch, tmp_path, size, free, deadline, message):
    process = SimpleNamespace(poll=lambda: 0)
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a, **kw: process)
    monkeypatch.setattr(runner, "_tree_bytes", lambda root: size)
    monkeypatch.setattr(runner.shutil, "disk_usage", lambda root: SimpleNamespace(free=free))
    monkeypatch.setattr(runner.time, "monotonic", lambda: 10.0)
    with pytest.raises(runner.MultiBurstExecutionError, match=message):
        runner._run_burst2safe(["unused"], tmp_path,
            DownloadSettings(max_unpacked_bytes=1024, reserve_free_bytes=100), deadline)


def test_completed_process_accepts_exact_quota_boundary(monkeypatch, tmp_path):
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a, **kw: SimpleNamespace(poll=lambda: 0))
    monkeypatch.setattr(runner, "_tree_bytes", lambda root: 1024)
    monkeypatch.setattr(runner.shutil, "disk_usage", lambda root: SimpleNamespace(free=100))
    monkeypatch.setattr(runner.time, "monotonic", lambda: 10.0)
    result = runner._run_burst2safe(["unused"], tmp_path,
        DownloadSettings(max_unpacked_bytes=1024, reserve_free_bytes=100), 20.0)
    assert result["exit_code"] == 0
    assert result["elapsed_seconds"] == 0.0
    assert result["stdout_sha256"] == result["stderr_sha256"]
