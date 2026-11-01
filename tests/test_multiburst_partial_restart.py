"""Synthetic interrupted-epoch recovery; provider requests are never sent."""
from pathlib import Path
from uuid import uuid4
import json
import shutil

import pytest

from insar_monitor import multiburst_runner as runner
from insar_monitor.download_config import DownloadSettings
from test_multiburst import two_epoch_two_burst_plan


@pytest.mark.parametrize("failed_epoch", ["reference", "secondary"])
def test_retry_preserves_failed_epoch_and_reuses_complete_safe(monkeypatch, failed_epoch):
    root = Path("work") / ("partial-restart-" + uuid4().hex)
    root.mkdir(parents=True)
    calls = []
    fail = True
    def fake_run(argv, output, settings, deadline):
        epoch = Path(argv[argv.index("--output-dir") + 1])
        calls.append(epoch.name)
        if fail and epoch.name == failed_epoch:
            (epoch / "partial-test-only.bin").write_bytes(b"incomplete synthetic payload")
            raise runner.MultiBurstExecutionError("synthetic interrupted transfer")
        assert not list(epoch.iterdir()), "upstream must receive an empty retry directory"
        safe = epoch / "synthetic.SAFE"
        safe.mkdir()
        (safe / "synthetic-test-only.bin").write_bytes(b"complete synthetic payload")
        return {"exit_code": 0}
    monkeypatch.setattr(runner, "_run_burst2safe", fake_run)
    monkeypatch.setattr(runner.shutil, "which", lambda name: "unused")
    monkeypatch.setattr(runner, "validate_multiburst_safe", lambda *a, **kw: {})
    monkeypatch.setattr(runner, "validate_multiburst_pair", lambda *a, **kw: {"scientific_readiness": "NOT_VALIDATED"})
    plan = two_epoch_two_burst_plan()
    settings = DownloadSettings(reserve_free_bytes=0)
    try:
        with pytest.raises(runner.MultiBurstExecutionError, match="synthetic interrupted"):
            runner.assemble_multiburst_pair(plan, 0, 0, 1, root / "pair", root / "failed.json", settings=settings)
        checkpoint = json.loads((root / "pair/completed-epochs.json").read_text(encoding="utf-8"))
        assert checkpoint["epochs"].keys() == ({"reference"} if failed_epoch == "secondary" else set())
        before_calls = len(calls)
        with pytest.raises(runner.MultiBurstExecutionError, match="Uncheckpointed partial"):
            runner.assemble_multiburst_pair(plan, 0, 0, 1, root / "pair", root / "refused.json", settings=settings, resume=True)
        assert len(calls) == before_calls
        quota_probe = root / "pair" / failed_epoch / "quota-test-only.bin"
        quota_probe.write_bytes(b"x" * 1025)
        with pytest.raises(runner.MultiBurstExecutionError, match="max_unpacked_bytes"):
            runner.assemble_multiburst_pair(plan, 0, 0, 1, root / "pair", root / "quota.json",
                settings=DownloadSettings(reserve_free_bytes=0, max_unpacked_bytes=1024),
                resume=True, retry_partial=True)
        assert len(calls) == before_calls
        quota_probe.unlink()
        fail = False
        report = runner.assemble_multiburst_pair(plan, 0, 0, 1, root / "pair", root / "retry.json", settings=settings, resume=True, retry_partial=True)
        assert (root / "pair" / failed_epoch / "partial-test-only.bin").read_bytes() == b"incomplete synthetic payload"
        assert any(name.startswith(failed_epoch + "-attempt-") for name in calls)
        if failed_epoch == "secondary":
            assert calls.count("reference") == 1
            assert report["commands"][0]["cache_hit"] is True
        after_calls = len(calls)
        reused = runner.assemble_multiburst_pair(plan, 0, 0, 1, root / "pair", root / "offline.json", settings=settings, resume=True, offline=True)
        assert all(c["cache_hit"] for c in reused["commands"])
        assert len(calls) == after_calls
    finally:
        shutil.rmtree(root)


@pytest.mark.parametrize("resume,offline", [(False, False), (True, True)])
def test_partial_retry_requires_explicit_online_resume(resume, offline):
    with pytest.raises(runner.MultiBurstExecutionError, match="Partial retry requires"):
        runner.assemble_multiburst_pair({}, 0, 0, 1, Path("unused"), Path("unused-report"),
            resume=resume, offline=offline, retry_partial=True)
