"""Synthetic interrupted-stack recovery; provider and ASF runtime are mocked."""
import json

import pytest

from insar_monitor import multiburst_runner as runner
from insar_monitor.download_config import DownloadSettings
from test_multiburst import two_epoch_two_burst_plan
from asf_stack_runner_fakes import install_stack_fakes


@pytest.mark.parametrize(("failed_epoch", "failed_index"), [("reference", 0), ("secondary", 1)])
def test_retry_preserves_failed_epoch_and_reuses_completed_safe(
        monkeypatch, failed_epoch, failed_index, tmp_path):
    root = tmp_path / "partial-restart"
    root.mkdir()
    epoch_name = f"epoch-{failed_index:04d}"
    state = install_stack_fakes(monkeypatch, tmp_path, fail_epoch=epoch_name)
    settings = DownloadSettings(cache_dir=root / "burst-cache", reserve_free_bytes=0)
    plan = two_epoch_two_burst_plan()

    with pytest.raises(runner.MultiBurstExecutionError, match="synthetic interrupted burst2stack worker"):
        runner.assemble_multiburst_pair(
            plan, 0, 0, 1, root / "pair", root / "failed.json", settings=settings,
            confirm_download=True)
    checkpoint_path = root / "pair" / "completed-stack.json"
    checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    assert set(checkpoint["epochs"]) == ({"0"} if failed_index == 1 else set())
    partial_dir = root / "pair" / epoch_name
    assert (partial_dir / "partial-test-only.bin").read_bytes() == b"incomplete synthetic payload"
    before_calls = len(state["worker_calls"])

    with pytest.raises(runner.MultiBurstExecutionError, match="Uncheckpointed partial epoch"):
        runner.assemble_multiburst_pair(
            plan, 0, 0, 1, root / "pair", root / "refused.json", settings=settings,
            confirm_download=True, resume=True)
    assert len(state["worker_calls"]) == before_calls

    state["failure_enabled"] = False
    report = runner.assemble_multiburst_pair(
        plan, 0, 0, 1, root / "pair", root / "retry.json", settings=settings,
        confirm_download=True, resume=True, retry_partial=True)
    assert (partial_dir / "partial-test-only.bin").read_bytes() == b"incomplete synthetic payload"
    assert any(name.startswith(epoch_name + "-attempt-") for name in state["worker_calls"])
    if failed_index == 1:
        assert state["worker_calls"].count("epoch-0000") == 1
    after_calls = len(state["worker_calls"])

    offline = runner.assemble_multiburst_pair(
        plan, 0, 0, 1, root / "pair", root / "offline.json", settings=settings,
        resume=True, offline=True)
    assert offline["acquisition_status"] == "MULTIBURST_PAIR_RECEIVED_AND_STRUCTURALLY_VALIDATED"
    assert len(state["worker_calls"]) == after_calls
    final_stack = json.loads((root / "pair" / "stack-manifest.json").read_text(encoding="utf-8"))
    assert all(epoch["cache_hit"] for epoch in final_stack["epochs"])


@pytest.mark.parametrize("resume,offline", [(False, False), (True, True)])
def test_partial_retry_requires_explicit_online_resume(resume, offline):
    with pytest.raises(runner.MultiBurstExecutionError, match="Partial retry requires"):
        runner.assemble_multiburst_pair(
            {}, 0, 0, 1, __import__("pathlib").Path("unused"),
            __import__("pathlib").Path("unused-report"), resume=resume,
            offline=offline, retry_partial=True)
