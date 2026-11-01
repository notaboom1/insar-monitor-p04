"""Control-plane contracts with synthetic inputs and no upstream execution."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from insar_monitor import controlled_pair as controlled
from insar_monitor.download_config import DownloadSettings
from insar_monitor.transfer import ResponseBodyBudget
from test_multiburst import two_epoch_two_burst_plan


@pytest.mark.parametrize("metadata_disagrees", [False, True])
def test_offline_assembly_deduplicates_same_parent_metadata(tmp_path, monkeypatch, metadata_disagrees):
    plan = two_epoch_two_burst_plan()
    settings = DownloadSettings(cache_dir=tmp_path / "inputs", reserve_free_bytes=0)
    sar = tmp_path / "sar-python"
    sar.write_bytes(b"synthetic placeholder")
    calls, fetches = [], []
    def fetch(scene, kind, offline):
        assert offline is True
        fetches.append((scene.granule_id, kind))
        digest = "different" if metadata_disagrees and kind == "xml" and len(fetches) == 4 else "same"
        return {"path": str(tmp_path / (scene.granule_id + "." + kind)), "sha256": digest,
                "bytes": 16, "cache_hit": True}
    transport = SimpleNamespace(settings=settings, response_budget=ResponseBodyBudget(1024), fetch_asset=fetch)
    def assemble(argv, root, limits, deadline):
        import json
        tree = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
        for parent in tree.values():
            for swath in parent.values():
                for bursts in swath.values():
                    assert len({v["METADATA"] for v in bursts.values()}) == 1
        calls.append(argv)
        (Path(argv[3]) / "synthetic.SAFE").mkdir()
    monkeypatch.setattr(controlled, "_run_burst2safe", assemble)
    monkeypatch.setattr(controlled, "validate_multiburst_safe", lambda *a, **kw: {})
    monkeypatch.setattr(controlled, "validate_multiburst_pair", lambda *a, **kw: {"status": "SYNTHETIC_TEST_ONLY"})
    if metadata_disagrees:
        with pytest.raises(controlled.MultiBurstExecutionError, match="metadata inputs disagree"):
            controlled.assemble_controlled_pair(plan, 0, 0, 1, tmp_path / "pair", tmp_path / "report.json",
                sar_python=sar, settings=settings, offline=True, downloader=transport)
        assert not calls
    else:
        result = controlled.assemble_controlled_pair(plan, 0, 0, 1, tmp_path / "pair", tmp_path / "report.json",
            sar_python=sar, settings=settings, offline=True, downloader=transport)
        assert len(calls) == 2 and len(result["inputs"]) == 8
        assert result["response_body_budget"]["consumed_bytes"] == 0
