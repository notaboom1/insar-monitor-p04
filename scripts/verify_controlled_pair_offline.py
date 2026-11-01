"""Import retained real TIFF/XML, then assemble through offline upstream local2safe."""
import json
import os
import sys
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / "src"))
from insar_monitor.burst_assets import BurstAssetDownloader
from insar_monitor.controlled_pair import assemble_controlled_pair
from insar_monitor.download_config import DownloadSettings
from insar_monitor.models import Scene
from insar_monitor.provenance import atomic_json
from insar_monitor.transfer import Credentials
from insar_monitor.multiburst import prepare_multiburst_pair_request


base = repo / "work/controlled-local2safe-v2-20261010"
if os.name == "nt":
    base = Path("\\\\?\\" + str(base.resolve()))
if base.exists():
    raise RuntimeError("Fresh evidence root required; existing results preserved")
base.mkdir()
settings = DownloadSettings(cache_dir=base / "inputs", max_unpacked_bytes=2*1024**3,
    max_transfer_bytes=1024**3, max_archive_bytes=512*1024**2,
    reserve_free_bytes=512*1024**2, deadline_s=900)
plan = json.loads((repo / "work/kyiv-pilot-2km-january-2021-2burst-subset.json").read_text(encoding="utf-8"))
first = repo / "work/kyiv-pilot-2km-ascending-keepfiles-20261010/reference"
second = Path(r"C:\Nick\insar\kyiv-secondary-keepfiles-20261010-r1")
transport = BurstAssetDownloader(settings, credentials=Credentials())
imports = []
pair = prepare_multiburst_pair_request(plan, 0, 0, 1, base / "pair")
selected = set(pair.reference.granule_ids) | set(pair.secondary.granule_ids)
try:
    for item in plan["burst_products"]:
        if item["granule_id"] not in selected:
            continue
        scene = Scene.model_validate(item)
        source = first if scene.granule_id.split("_")[3].startswith("20210101") else second
        for kind in ("tiff", "xml"):
            filename = scene.granule_id + ".tiff" if kind == "tiff" else scene.parent_slc_id + "_" + scene.polarization + ".xml"
            receipt = transport.import_local_asset(scene, kind, source / filename)
            imports.append({"granule": scene.granule_id, "kind": kind, "sha256": receipt["sha256"], "bytes": receipt["bytes"]})
    atomic_json(repo / "work/p11-controlled-input-import-20261010.json", {
        "status": "PASSED", "origin": "EXPLICIT_LOCAL_INPUT_COPY_NOT_LIVE_DOWNLOAD",
        "inputs": imports, "http_body_bytes": transport.response_budget.consumed})
    result = assemble_controlled_pair(plan, 0, 0, 1, base / "pair",
        repo / "work/p11-controlled-offline-pair-20261010.json",
        sar_python=Path(r"C:\Nick\envs\burst2safe\python.exe"),
        settings=settings, offline=True, downloader=transport)
    print(json.dumps({"status": result["status"], "body_bytes": result["response_body_budget"]["consumed_bytes"],
                      "input_bytes": result["input_cache_bytes"], "output_bytes": result["output_bytes"]}))
finally:
    transport.close()
