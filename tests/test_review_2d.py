"""Synthetic fault contracts for review step 2D; no SAR or network access."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from insar_monitor.download_config import DownloadSettings
from insar_monitor.multiburst_runner import _run_burst2safe
from insar_monitor.multiburst_runner import MultiBurstExecutionError


def test_successful_parent_cannot_leave_descendant_writing(tmp_path):
    marker = tmp_path / "late-child-write.txt"
    child = (
        "import pathlib,time; time.sleep(0.7); "
        f"pathlib.Path({str(marker)!r}).write_text('leaked')"
    )
    parent = "import subprocess,sys; subprocess.Popen([sys.executable,'-c',sys.argv[1]])"
    result = _run_burst2safe(
        [sys.executable, "-c", parent, child], tmp_path,
        DownloadSettings(max_unpacked_bytes=1024 * 1024, reserve_free_bytes=0,
                         deadline_s=5, poll_interval_s=0.01),
        time.monotonic() + 5,
    )
    assert result["exit_code"] == 0
    time.sleep(1.0)
    assert not marker.exists()


def test_deadline_cancels_descendant_before_late_write(tmp_path):
    marker = tmp_path / "cancelled-child-write.txt"
    child = ("import pathlib,time; time.sleep(1.0); "
             f"pathlib.Path({str(marker)!r}).write_text('leaked')")
    parent = ("import subprocess,sys,time; "
              "subprocess.Popen([sys.executable,'-c',sys.argv[1]]); time.sleep(30)")
    with pytest.raises(MultiBurstExecutionError, match="deadline"):
        _run_burst2safe(
            [sys.executable, "-c", parent, child], tmp_path,
            DownloadSettings(max_unpacked_bytes=1024 * 1024, reserve_free_bytes=0,
                             deadline_s=1, poll_interval_s=0.01),
            time.monotonic() + 0.2,
        )
    time.sleep(1.2)
    assert not marker.exists()


def test_esd_runner_uses_attempt_owned_home_and_fresh_sidecars():
    script = (Path(__file__).parents[1] / "scripts" / "run_calern_three_burst_esd_control.py").read_text(encoding="utf-8")
    assert 'HOME=OUT/"snap-home"' in script
    assert "st_mtime_ns < started_ns" in script
    assert 'graph_sha256=report["graph_sha256"]' in script
