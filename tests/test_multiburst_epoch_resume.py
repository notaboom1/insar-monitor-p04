"""Synthetic stack checkpoint/resume tests; provider and ASF runtime are mocked."""
from pathlib import Path
import json
import shutil

import pytest

from insar_monitor import multiburst_runner as runner
from insar_monitor.download_config import DownloadSettings
from test_multiburst import two_epoch_two_burst_plan
from asf_stack_runner_fakes import install_stack_fakes


def _assemble(plan, root, settings, *, report, **kwargs):
    return runner.assemble_multiburst_pair(
        plan, 0, 0, 1, root / "pair", root / report, settings=settings, **kwargs)


def test_completed_stack_reuse_local_registration_and_corruption_rejection(monkeypatch, tmp_path):
    root = tmp_path / "resume-contract"
    root.mkdir()
    state = install_stack_fakes(monkeypatch, tmp_path)
    settings = DownloadSettings(cache_dir=root / "burst-cache", reserve_free_bytes=0)
    plan = two_epoch_two_burst_plan()

    first = _assemble(plan, root, settings, report="first.json", confirm_download=True)
    assert first["acquisition_status"] == "MULTIBURST_PAIR_RECEIVED_AND_STRUCTURALLY_VALIDATED"
    assert len(state["worker_calls"]) == 2
    checkpoint_path = root / "pair" / "completed-stack.json"
    checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    assert checkpoint["schema_version"] == "asf-stack-checkpoint/3"
    assert set(checkpoint["epochs"]) == {"0", "1"}

    resumed = _assemble(plan, root, settings, report="offline-resume.json", resume=True, offline=True)
    assert resumed["acquisition_status"] == "MULTIBURST_PAIR_RECEIVED_AND_STRUCTURALLY_VALIDATED"
    assert len(state["worker_calls"]) == 2
    stack_manifest = json.loads((root / "pair" / "stack-manifest.json").read_text(encoding="utf-8"))
    assert all(epoch["cache_hit"] for epoch in stack_manifest["epochs"])

    checkpoint_path.unlink()
    for epoch, local_name in zip(stack_manifest["epochs"], ("reference", "secondary")):
        local_dir = root / "pair" / local_name
        local_dir.mkdir()
        shutil.copytree(epoch["safe_path"], local_dir / Path(epoch["safe_path"]).name)
    registered = runner.checkpoint_local_multiburst_pair(
        plan, 0, 0, 1, root / "pair", settings=settings)
    assert registered["status"] == "LOCAL_PAIR_CHECKPOINTED"
    assert registered["downloads"] == 0
    _assemble(plan, root, settings, report="registered-resume.json", resume=True, offline=True)
    assert len(state["worker_calls"]) == 2

    checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    reference = checkpoint["epochs"]["0"]
    corrupt_safe = root / "pair" / reference["epoch_directory"] / reference["safe_name"]
    (corrupt_safe / "measurement.tiff").write_bytes(b"changed after checkpoint")
    with pytest.raises(runner.MultiBurstExecutionError, match="SAFE integrity mismatch"):
        _assemble(plan, root, settings, report="corrupt-resume.json", resume=True, offline=True)
    assert len(state["worker_calls"]) == 2
