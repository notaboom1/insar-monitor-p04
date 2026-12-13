from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sys
from types import ModuleType
from types import SimpleNamespace

import pytest

from insar_monitor import asf_local_worker
from insar_monitor.burst_assets import burst_asset_sources
from m02_helpers import scene


def test_local2safe_asset_path_preserves_native_windows_paths(monkeypatch):
    def unexpected_wslpath(*_args, **_kwargs):
        raise AssertionError("Windows asset paths must not invoke wslpath")

    monkeypatch.setattr(asf_local_worker.subprocess, "run", unexpected_wslpath)
    path = r"E:\validation\burst.tiff"
    assert asf_local_worker.to_local2safe_asset_path(path, runtime_os="nt") == path


def test_local2safe_asset_path_maps_windows_paths_in_wsl(monkeypatch):
    calls = []

    def fake_wslpath(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(stdout="/mnt/e/validation/burst.tiff\n")

    monkeypatch.setattr(asf_local_worker.subprocess, "run", fake_wslpath)
    assert asf_local_worker.to_local2safe_asset_path(
        r"E:\validation\burst.tiff", runtime_os="posix") == "/mnt/e/validation/burst.tiff"
    assert calls == [([
        "wslpath", "-a", r"E:\validation\burst.tiff",
    ], {"check": True, "capture_output": True, "text": True, "encoding": "utf-8"})]


def test_native_data_path_prefers_ascii_windows_short_path():
    path = Path(r"C:\Users\Юрченко Микола\runtime\Library\share\proj")
    short_path = r"C:\Users\B2B5~1\runtime\Library\share\proj"

    assert asf_local_worker._select_native_data_path(path, short_path) == short_path
    with pytest.raises(RuntimeError, match="ASCII Windows short path"):
        asf_local_worker._select_native_data_path(path, str(path))


def _fixture_plan(tmp_path: Path) -> tuple[Path, Path, dict]:
    cache = tmp_path / "asset-cache"
    output = tmp_path / "stack-output"
    epoch_dir = output / "epoch-0000"
    cache.mkdir()
    epoch_dir.mkdir(parents=True)
    first = scene()
    second = first.model_copy(update={
        "granule_id": "S1_123457_IW2_20200101T010104_VV_ABCD-BURST",
        "full_burst_id": "045_123457_IW2", "burst_index": 3,
        "acquired_at": first.acquired_at.replace(second=4, microsecond=500000),
        "url": first.url.replace("/2.tiff", "/3.tiff"),
        "additional_urls": [url.rsplit("/", 1)[0] + "/3.xml" for url in first.additional_urls],
    })
    asset_by_url = {}
    worker_scenes = []
    for index, item in enumerate((first, second)):
        sources = burst_asset_sources(item)
        tiff = cache / f"burst-{index}.tiff"
        tiff.write_bytes(f"test tiff {index}".encode())
        xml = cache / f"parent-{index}.xml"
        xml.write_bytes(f"synthetic ASF parent annotation {index}".encode())
        scene_record = {
            "granule_id": item.granule_id, "parent_slc_id": item.parent_slc_id,
            "subswath": item.subswath, "polarization": item.polarization,
            "burst_index": item.burst_index, "full_burst_id": item.full_burst_id,
            "platform": item.platform, "direction": item.direction,
            "relative_orbit": item.relative_orbit, "absolute_orbit": item.absolute_orbit,
            "acquired_at": item.acquired_at.isoformat(),
        }
        for kind, path, url, filename in (
            ("tiff", tiff, sources["tiff_url"], sources["tiff_filename"]),
            ("xml", xml, sources["xml_url"], sources["xml_filename"]),
        ):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            entry = {"source_url": url, "filename": filename, "kind": kind,
                     "bytes": path.stat().st_size, "sha256": digest,
                     "path": str(path.resolve()), "cache_hit": True}
            asset_by_url[url] = entry
            scene_record.update({kind + "_url": url, kind + "_filename": filename,
                                 kind + "_path": str(path.resolve()),
                                 kind + "_sha256": digest, kind + "_bytes": path.stat().st_size})
        worker_scenes.append(scene_record)
    runtime = {
        "schema_version": "insar-monitor-asf-runtime/1", "manifest_sha256": "a" * 64,
        "upstream_version": "2.0.3", "upstream_commit": "b5436cea79885bf95bc49114060b906392741917",
        "platform": "windows-x86_64", "python_version": "3.12.10",
        "gdal_version": "3.10.0", "proj_version": "9.5.1",
        "upstream_source_sha256": "b" * 64,
        "license_file_git_blobs": {"LICENSE": "48c47bb0f19ff0269069b637d670470dc6c5df1b",
                                    "CITATION.cff": "753c1039baf0677f69dd6873b7f3c84221360770"},
    }
    plan = {
        "schema_version": "asf-burst2stack-input/1", "plan_hash": "c" * 64,
        "stack_index": 0, "stack_key": "test-stack", "processing_aoi": first.footprint,
        "allowed_input_roots": [str(cache.resolve()), str(output.resolve())], "mode": "IW",
        "start_date": "2020-01-01", "end_date": "2020-01-01",
        "stack": {"direction": "DESCENDING", "relative_orbit": 45, "subswath": "IW2",
                  "polarization": "VV",
                  "required_full_burst_ids": [first.full_burst_id, second.full_burst_id]},
        "runtime_manifest": runtime,
        "epochs": [{"epoch_index": 0, "acquisition_id": first.acquisition_id,
                     "absolute_orbit": first.absolute_orbit, "platform": first.platform,
                     "acquired_at": first.acquired_at.isoformat(), "output_dir": str(epoch_dir.resolve()),
                     "scenes": worker_scenes,
                     "assets": sorted(asset_by_url.values(), key=lambda entry: entry["source_url"])}],
    }
    plan_path = output / "stack-plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    return plan_path, output, plan


def test_run_stack_invokes_pinned_burst2stack_with_plan_bound_assets(monkeypatch, tmp_path):
    plan_path, output, plan = _fixture_plan(tmp_path)
    calls = {"search": 0, "asset_gate": 0, "safe": 0}
    utils = ModuleType("burst2safe.utils")

    @dataclass
    class BurstInfo:
        granule: str
        slc_granule: str
        swath: str
        polarization: str
        burst_id: int
        burst_index: int
        direction: str
        absolute_orbit: int
        relative_orbit: int
        date: object
        data_url: str
        data_path: Path
        metadata_url: str
        metadata_path: Path
        def add_shape_info(self): pass
        def add_start_stop_utc(self): pass

    utils.BurstInfo = BurstInfo
    utils.set_text = lambda element, text: setattr(element, "text", str(text))
    utils.get_burst_infos = lambda *_args: (_ for _ in ()).throw(AssertionError("unpatched grouping adapter"))
    base = ModuleType("burst2safe.base")
    class ListOfListElements:
        def get_unique_elements(self):
            raise AssertionError("upstream metadata merge should not run in this worker fixture")
    base.ListOfListElements = ListOfListElements
    module = ModuleType("burst2safe.burst2stack")
    module.utils = utils

    class Safe:
        def __init__(self, infos, all_anns=False, work_dir=None):
            self.infos = infos
            self.work_dir = Path(work_dir)
            self.all_anns = all_anns
        @staticmethod
        def check_group_validity(infos):
            assert len({info.absolute_orbit for info in infos}) == 1
            assert len({info.swath for info in infos}) == 1
            assert len({info.polarization for info in infos}) == 1
        def create_safe(self):
            calls["safe"] += 1
            result = self.work_dir / "synthetic-upstream.SAFE"
            result.mkdir()
            (result / "measurement.tiff").write_bytes(b"upstream test safe")
            return result
        def cleanup(self): raise AssertionError("worker must retain prepared inputs")

    module.Safe = Safe
    module.find_group = lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("unpatched search"))
    module.download_bursts = lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("unpatched downloader"))

    def fake_burst2stack(*, extent, rel_orbit, start_date, end_date, polarizations, swaths,
                         mode, min_bursts, all_anns, keep_files, work_dir):
        assert all_anns is True and keep_files is True
        assert min_bursts == len(plan["stack"]["required_full_burst_ids"])
        calls["search"] += 1
        products = module.find_group(rel_orbit, extent, polarizations, swaths, mode, min_bursts,
                                     start_date=start_date, end_date=end_date, use_relative_orbit=True)
        infos = module.utils.get_burst_infos(products, work_dir)
        Safe.check_group_validity(infos)
        calls["asset_gate"] += 1
        module.download_bursts(infos)
        outputs = []
        for orbit in dict.fromkeys(info.absolute_orbit for info in infos):
            group = [info for info in infos if info.absolute_orbit == orbit]
            for info in group:
                info.add_shape_info()
                info.add_start_stop_utc()
            safe = module.Safe(group, all_anns, work_dir)
            outputs.append(safe.create_safe())
            if not keep_files:
                safe.cleanup()
        return outputs

    module.burst2stack = fake_burst2stack
    package = ModuleType("burst2safe")
    package.__path__ = []
    monkeypatch.setitem(sys.modules, "burst2safe", package)
    monkeypatch.setitem(sys.modules, "burst2safe.base", base)
    monkeypatch.setitem(sys.modules, "burst2safe.utils", utils)
    monkeypatch.setitem(sys.modules, "burst2safe.burst2stack", module)
    monkeypatch.setattr(asf_local_worker.importlib.metadata, "version", lambda _name: "2.0.3")
    monkeypatch.setattr(asf_local_worker.sys, "addaudithook", lambda _hook: None)

    result = asf_local_worker.run_stack(plan_path, output)

    assert result["status"] == "ASF_BURST2STACK_COMPLETE"
    assert result["epoch_indices"] == [0]
    assert result["outputs"] == [{
        "epoch_index": 0, "safe_name": "synthetic-upstream.SAFE",
        "safe_path": str((output / "epoch-0000" / "synthetic-upstream.SAFE").resolve()),
    }]
    assert calls == {"search": 1, "asset_gate": 1, "safe": 1}
    marker = json.loads((output / "epoch-0000" / "burst2stack-complete.json").read_text(encoding="utf-8"))
    assert marker["granule_ids"] == [scene().granule_id,
                                     "S1_123457_IW2_20200101T010104_VV_ABCD-BURST"]
    assert marker["inputs"] == plan["epochs"][0]["assets"]


def test_stack_worker_rejects_asset_mutation_before_upstream_call(tmp_path):
    plan_path, output, plan = _fixture_plan(tmp_path)
    scene_record = plan["epochs"][0]["scenes"][0]
    Path(scene_record["tiff_path"]).write_bytes(b"mutated")
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(ValueError, match="asset failed path/hash/source verification"):
        asf_local_worker._load_stack_plan(plan_path, output)


def test_stack_worker_rejects_burst_ids_from_another_relative_orbit(tmp_path):
    plan_path, output, plan = _fixture_plan(tmp_path)
    plan["epochs"][0]["scenes"][0]["full_burst_id"] = "046_123456_IW2"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(ValueError, match="full burst ID is invalid"):
        asf_local_worker._load_stack_plan(plan_path, output)


def test_stack_worker_rejects_declared_asset_inventory_mismatch(tmp_path):
    plan_path, output, plan = _fixture_plan(tmp_path)
    plan["epochs"][0]["assets"][0]["sha256"] = "0" * 64
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(ValueError, match="declared asset metadata differs"):
        asf_local_worker._load_stack_plan(plan_path, output)
