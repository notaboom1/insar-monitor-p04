"""Offline synthetic restart tests; never invoke upstream or provider APIs."""
from pathlib import Path
from uuid import uuid4
import shutil

import pytest

from insar_monitor import multiburst_runner as runner
from insar_monitor.download_config import DownloadSettings
from test_multiburst import two_epoch_two_burst_plan


def test_completed_pair_reuse_and_corruption_rejection(monkeypatch):
    root = Path("work") / ("resume-contract-" + uuid4().hex)
    root.mkdir(parents=True)
    calls = []
    def fake_run(argv, output, settings, deadline):
        calls.append(argv)
        safe = Path(argv[argv.index("--output-dir") + 1]) / "synthetic.SAFE"
        safe.mkdir()
        (safe / "synthetic-test-only.bin").write_bytes(b"synthetic fixture")
        return {"exit_code": 0}
    monkeypatch.setattr(runner, "_run_burst2safe", fake_run)
    monkeypatch.setattr(runner.shutil, "which", lambda executable: "unused")
    monkeypatch.setattr(runner, "validate_multiburst_safe", lambda *a, **kw: {})
    monkeypatch.setattr(runner, "validate_multiburst_pair", lambda *a, **kw: {"scientific_readiness": "NOT_VALIDATED"})
    settings = DownloadSettings(reserve_free_bytes=0)
    plan = two_epoch_two_burst_plan()
    try:
        runner.assemble_multiburst_pair(plan, 0, 0, 1, root / "pair", root / "first.json", settings=settings)
        assert len(calls) == 2
        (root / "pair/completed-epochs.json").unlink()
        registered = runner.checkpoint_local_multiburst_pair(plan, 0, 0, 1, root / "pair", settings=settings)
        assert registered["epoch_file_counts"] == {"reference": 1, "secondary": 1}
        with pytest.raises(runner.MultiBurstExecutionError, match="already exists"):
            runner.checkpoint_local_multiburst_pair(plan, 0, 0, 1, root / "pair", settings=settings)
        monkeypatch.setattr(runner.shutil, "which", lambda executable: pytest.fail("cache hit must not need executable"))
        report = runner.assemble_multiburst_pair(plan, 0, 0, 1, root / "pair", root / "second.json", settings=settings, resume=True, offline=True)
        assert all(c["cache_hit"] for c in report["commands"])
        assert len(calls) == 2
        # A checkpointed first epoch remains reusable after the second is absent.
        import json
        checkpoint_path = root / "pair/completed-epochs.json"
        checkpoint = json.loads(checkpoint_path.read_text())
        del checkpoint["epochs"]["secondary"]
        checkpoint_path.write_text(json.dumps(checkpoint))
        shutil.rmtree(root / "pair/secondary")
        with pytest.raises(runner.MultiBurstExecutionError, match="Offline cache is incomplete"):
            runner.assemble_multiburst_pair(plan, 0, 0, 1, root / "pair", root / "offline-incomplete.json", settings=settings, resume=True, offline=True)
        monkeypatch.setattr(runner.shutil, "which", lambda executable: "unused")
        resumed = runner.assemble_multiburst_pair(plan, 0, 0, 1, root / "pair", root / "restart.json", settings=settings, resume=True)
        assert [c["cache_hit"] for c in resumed["commands"]] == [True, False]
        assert len(calls) == 3
        # Reverse ordering: reference is missing but the secondary is corrupt.
        # Preflight must reject secondary before any replacement download.
        original_reference = checkpoint["epochs"].pop("reference")
        checkpoint["epochs"]["secondary"] = {"safe_name": "synthetic.SAFE", "sha256": {"wrong": "hash"}}
        checkpoint_path.write_text(json.dumps(checkpoint))
        shutil.move(root / "pair/reference", root / "retained-reference")
        with pytest.raises(runner.MultiBurstExecutionError, match="integrity mismatch"):
            runner.assemble_multiburst_pair(plan, 0, 0, 1, root / "pair", root / "preflight.json", settings=settings, resume=True)
        assert len(calls) == 3
        shutil.move(root / "retained-reference", root / "pair/reference")
        checkpoint["epochs"]["reference"] = original_reference
        checkpoint_path.write_text(json.dumps(checkpoint))
        checkpoint = json.loads(checkpoint_path.read_text())
        del checkpoint["epochs"]["secondary"]
        checkpoint_path.write_text(json.dumps(checkpoint))
        with pytest.raises(runner.MultiBurstExecutionError, match="Uncheckpointed partial"):
            runner.assemble_multiburst_pair(plan, 0, 0, 1, root / "pair", root / "partial.json", settings=settings, resume=True)
        assert len(calls) == 3
        checkpoint["epochs"]["secondary"] = {"safe_name": "../escape.SAFE", "sha256": {}}
        checkpoint_path.write_text(json.dumps(checkpoint))
        with pytest.raises(runner.MultiBurstExecutionError, match="Invalid checkpoint SAFE path"):
            runner.assemble_multiburst_pair(plan, 0, 0, 1, root / "pair", root / "escape.json", settings=settings, resume=True)
        assert len(calls) == 3
        with pytest.raises(runner.MultiBurstExecutionError, match="does not match"):
            runner.assemble_multiburst_pair(plan, 0, 0, 1, root / "pair", root / "options.json", settings=settings, resume=True, keep_files=True)
        (root / "pair/reference/synthetic.SAFE/synthetic-test-only.bin").write_bytes(b"corrupt")
        with pytest.raises(runner.MultiBurstExecutionError, match="integrity mismatch"):
            runner.assemble_multiburst_pair(plan, 0, 0, 1, root / "pair", root / "corrupt.json", settings=settings, resume=True)
        assert len(calls) == 3
    finally:
        shutil.rmtree(root)
