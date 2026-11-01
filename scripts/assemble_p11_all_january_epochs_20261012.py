"""Assemble and structurally validate the eleven offline January burst SAFEs."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from collections import OrderedDict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from insar_monitor.download_config import DownloadSettings
from insar_monitor.models import Scene
from insar_monitor.multiburst_runner import _run_burst2safe, _tree_bytes
from insar_monitor.provenance import atomic_json
from insar_monitor.safe_validation import validate_multiburst_safe
from insar_monitor.transfer import IntegrityError, file_sha256

PLAN = REPO / "work/kyiv-pilot-2km-january-2021-2burst-subset.json"
TIFF_CACHE = REPO / "work/controlled-local2safe-v2-20261010/inputs"
XML_INVENTORY = REPO / "work/p11-burst-xml-inventory-20261012.json"
XML_CACHE = REPO / "work/p11-verified-xml-inputs-20261012/cache"
SAR_PYTHON = Path(r"C:\Nick\envs\burst2safe\python.exe")
RUN_SCRIPT = REPO / "scripts/run_local2safe_offline.py"
OUT = REPO / "work/p11-january-epoch-safes-20261012-rerun3"
REPORT = REPO / "work/p11-january-epoch-safes-20261012-rerun3.json"
MAX_OUTPUT = 8 * 1024**3
DEADLINE_S = 7200
RESERVE = 512 * 1024**2


def main() -> int:
    if OUT.exists() or OUT.is_symlink() or OUT.is_junction():
        raise RuntimeError("Fresh assembly output path required; existing results preserved")
    if not SAR_PYTHON.is_file() or not RUN_SCRIPT.is_file():
        raise RuntimeError("Isolated burst2safe runtime is unavailable")
    plan_rows = json.loads(PLAN.read_text(encoding="utf-8"))["burst_products"]
    scenes = [Scene.model_validate(row) for row in plan_rows]
    if len(scenes) != 22 or len({x.granule_id for x in scenes}) != 22:
        raise IntegrityError("Planned burst layout must contain exactly 22 unique bursts")
    xml_inventory = json.loads(XML_INVENTORY.read_text(encoding="utf-8"))
    if xml_inventory.get("status") != "OFFLINE_XML_INVENTORY_COMPLETE" or xml_inventory.get("verified_exact_burst_annotations") != 22:
        raise IntegrityError("Every planned burst requires its exact verified XML annotation")

    tiff_paths = _verified_tiff_paths(scenes)
    xml_paths = _verified_xml_paths(scenes, xml_inventory)
    grouped = OrderedDict()
    for scene in scenes:
        grouped.setdefault((scene.platform, scene.absolute_orbit), []).append(scene)
    if len(grouped) != 11 or any(len(items) != 2 for items in grouped.values()):
        raise IntegrityError("Expected eleven two-burst epochs")

    free = __import__("shutil").disk_usage(REPO).free
    if free < 2 * 1024**3 + RESERVE:
        raise RuntimeError("Insufficient free space for SAFE assembly reserve")
    OUT.mkdir()
    output_root = Path("\\\\?\\" + str(OUT.resolve())) if os.name == "nt" else OUT.resolve()
    settings = DownloadSettings(cache_dir=TIFF_CACHE, max_requests=1, max_transfer_bytes=1024,
                                max_archive_bytes=512*1024**2, max_unpacked_bytes=MAX_OUTPUT,
                                reserve_free_bytes=RESERVE, deadline_s=DEADLINE_S)
    deadline = time.monotonic() + DEADLINE_S
    report = {"status":"ASSEMBLY_STARTED", "epoch_count_planned":len(grouped),
              "burst_count_planned":len(scenes), "network_requests":0,
              "execution_boundary":"LOCAL_OFFLINE_LOCAL2SAFE_ONLY",
              "max_output_bytes":MAX_OUTPUT, "epochs":[], "errors":[],
              "scientific_readiness":"NOT_VALIDATED"}
    atomic_json(REPORT, report)
    try:
        for index, ((platform, orbit), epoch_scenes) in enumerate(grouped.items(), 1):
            if time.monotonic() >= deadline:
                raise TimeoutError("Assembly deadline exceeded")
            epoch_scenes = sorted(epoch_scenes, key=lambda s: (s.subswath, s.parent_slc_id, s.burst_index))
            key = f"{platform}_{orbit}_{epoch_scenes[0].acquired_at:%Y%m%dT%H%M%S}"
            epoch_dir = output_root / key
            epoch_dir.mkdir()
            tree = {}
            parent_metadata = {}
            for scene in epoch_scenes:
                metadata_key = (scene.parent_slc_id, scene.polarization)
                metadata_path = xml_paths[scene.granule_id]
                previous = parent_metadata.get(metadata_key)
                if previous is not None:
                    if file_sha256(previous) != file_sha256(metadata_path):
                        raise IntegrityError("Sibling burst annotations for one parent do not have identical bytes")
                    metadata_path = previous
                else:
                    parent_metadata[metadata_key] = metadata_path
                tree.setdefault(scene.parent_slc_id, {}).setdefault(scene.subswath, {}).setdefault(scene.polarization, {})[str(scene.burst_index)] = {
                    "DATA": _long_path(tiff_paths[scene.granule_id]),
                    "METADATA": _long_path(metadata_path),
                }
            tree_path = OUT / (key + "-inputs.json")
            atomic_json(tree_path, tree)
            run = _run_burst2safe([str(SAR_PYTHON), str(RUN_SCRIPT), str(tree_path), str(epoch_dir)],
                                  output_root, settings, deadline)
            safes = list(epoch_dir.glob("*.SAFE"))
            if len(safes) != 1:
                raise IntegrityError(f"{key}: expected one SAFE, found {len(safes)}")
            checked = validate_multiburst_safe(safes[0], epoch_scenes, settings=settings)
            entry = {"epoch_key":key,"platform":platform,"absolute_orbit":orbit,
                     "acquired_dates":sorted({s.acquired_at.date().isoformat() for s in epoch_scenes}),
                     "granules":[s.granule_id for s in epoch_scenes],"safe_path":str(safes[0]),
                     "safe_bytes":_tree_bytes(safes[0]),"safe_sha256":_tree_hash(safes[0]),
                     "assembly_seconds":run["elapsed_seconds"],"structural_validation":checked}
            report["epochs"].append(entry)
            report["total_output_bytes"] = _tree_bytes(output_root)
            report["elapsed_seconds"] = round(time.monotonic() - (deadline - DEADLINE_S), 3)
            atomic_json(REPORT, report)
        report["status"] = "ALL_JANUARY_EPOCH_SAFES_STRUCTURALLY_VALIDATED"
    except Exception as exc:
        report["status"]="JANUARY_EPOCH_ASSEMBLY_PARTIAL"
        report["errors"].append({"error_type":type(exc).__name__,"error":_safe_error(exc),
                                 "partial_output_preserved":True})
    finally:
        output_root = Path("\\\\?\\" + str(OUT.resolve())) if os.name == "nt" else OUT.resolve()
        report["total_output_bytes"] = _tree_bytes(output_root)
        report["elapsed_seconds"] = round(time.monotonic() - (deadline - DEADLINE_S), 3)
        report["completed_epochs"] = len(report["epochs"])
        report["completed_bursts"] = sum(len(x["granules"]) for x in report["epochs"])
        report["network_requests"] = 0
        report["scientific_readiness"] = "NOT_VALIDATED"
        atomic_json(REPORT, report)
    print(json.dumps({"status":report["status"],"epochs":report["completed_epochs"],
                      "bursts":report["completed_bursts"],"output_bytes":report["total_output_bytes"],
                      "elapsed_seconds":report["elapsed_seconds"],"report":str(REPORT)},ensure_ascii=False))
    return 0 if report["status"]=="ALL_JANUARY_EPOCH_SAFES_STRUCTURALLY_VALIDATED" else 1


def _verified_tiff_paths(scenes):
    files = {}
    for rp in TIFF_CACHE.glob("*/receipt.json"):
        try:
            receipt=json.loads(rp.read_text(encoding="utf-8"))
            if receipt.get("status") != "BURST_ASSET_COMPLETE_UNVALIDATED" or not receipt.get("filename", "").endswith(".tiff"):
                continue
            scene=next((s for s in scenes if receipt.get("filename")==s.granule_id+".tiff" and receipt.get("source_url")==s.url),None)
            payload=rp.parent/"asset.tiff"
            if scene and payload.is_file() and not payload.is_symlink() and payload.stat().st_size==receipt.get("bytes") and file_sha256(payload)==receipt.get("sha256"):
                files[scene.granule_id]=payload
        except (OSError,json.JSONDecodeError):
            continue
    if len(files)!=22:
        raise IntegrityError(f"Only {len(files)}/22 TIFF inputs have exact validated receipts")
    return files


def _verified_xml_paths(scenes, inventory):
    by_id={x["granule_id"]:x for x in inventory["verified_annotation_inputs"]}
    files={}
    for scene in scenes:
        item=by_id.get(scene.granule_id)
        if not item:
            continue
        candidate=None
        for rp in XML_CACHE.glob("*/receipt.json"):
            try:
                rec=json.loads(rp.read_text(encoding="utf-8"))
                if rec.get("source_url")==scene.additional_urls[0] and rec.get("sha256")==item["sha256"]:
                    candidate=rp.parent/"asset.xml"; break
            except (OSError,json.JSONDecodeError):
                continue
        if candidate and candidate.is_file() and not candidate.is_symlink() and candidate.stat().st_size==item["bytes"] and file_sha256(candidate)==item["sha256"]:
            files[scene.granule_id]=candidate
    if len(files)!=22:
        raise IntegrityError(f"Only {len(files)}/22 XML inputs have exact validated receipts")
    return files


def _long_path(path: Path) -> str:
    text=str(path.resolve())
    if os.name=="nt" and not text.startswith("\\\\?\\"):
        return "\\\\?\\"+text
    return text


def _tree_hash(root: Path) -> str:
    digest=hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        digest.update(path.relative_to(root).as_posix().encode("utf-8")); digest.update(b"\0")
        digest.update(bytes.fromhex(file_sha256(path)))
    return digest.hexdigest()


def _safe_error(exc):
    return str(exc).splitlines()[0][:220]


if __name__=="__main__":
    raise SystemExit(main())
