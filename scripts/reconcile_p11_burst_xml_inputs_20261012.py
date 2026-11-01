"""Build an offline, exact-URL inventory of XML annotations for all planned bursts."""
from __future__ import annotations

import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from insar_monitor.burst_assets import BurstAssetDownloader
from insar_monitor.download_config import load_download_settings
from insar_monitor.models import Scene
from insar_monitor.provenance import atomic_json
from insar_monitor.transfer import Credentials, ResponseBodyBudget

PLAN = REPO / "work/kyiv-pilot-2km-january-2021-2burst-subset.json"
SOURCE_ROOTS = [
    REPO / "work/controlled-local2safe-v2-20261010/inputs",
    REPO / "work/p11-metadata-acquisition-20261012/burst-cache",
]
OUTPUT_CACHE = REPO / "work/p11-verified-xml-inputs-20261012/cache"
REPORT = REPO / "work/p11-burst-xml-inventory-20261012.json"
MAX_XML = 32 * 1024**2


def main() -> int:
    plan = json.loads(PLAN.read_text(encoding="utf-8"))["burst_products"]
    scenes = [Scene.model_validate(row) for row in plan]
    sources: dict[str, list[tuple[Path, dict]]] = defaultdict(list)
    for root in SOURCE_ROOTS:
        for receipt_path in root.glob("*/receipt.json"):
            try:
                receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
                if receipt.get("status") != BurstAssetDownloader.completion_status or not receipt.get("filename", "").endswith(".xml"):
                    continue
                source = receipt_path.parent / "asset.xml"
                if (source.is_symlink() or not source.is_file() or source.stat().st_size != receipt.get("bytes")
                        or source.stat().st_size > MAX_XML or _sha256(source) != receipt.get("sha256")):
                    continue
                sources[receipt.get("source_url", "")].append((source, receipt))
            except (OSError, json.JSONDecodeError):
                continue

    settings = load_download_settings().model_copy(update={
        "cache_dir": OUTPUT_CACHE, "max_archive_bytes": MAX_XML, "max_xml_bytes": MAX_XML,
        "max_requests": 1, "max_transfer_bytes": 1024**2,
    })
    downloader = BurstAssetDownloader(settings, credentials=Credentials(), response_budget=ResponseBodyBudget(1024**2))
    expected_urls = {scene.additional_urls[0]: scene for scene in scenes}
    available, missing = [], []
    try:
        for url, scene in expected_urls.items():
            copies = sources.get(url, [])
            if not copies:
                missing.append({"granule_id": scene.granule_id, "burst_index": scene.burst_index,
                                "parent_slc_id": scene.parent_slc_id, "date": scene.acquired_at.date().isoformat()})
                continue
            hashes = {receipt.get("sha256") for _, receipt in copies}
            if len(hashes) != 1:
                raise RuntimeError("Verified source receipts disagree for a planned XML endpoint")
            source, receipt = copies[0]
            imported = downloader.import_local_asset(scene, "xml", source)
            if imported["sha256"] != receipt["sha256"]:
                raise RuntimeError("XML hash changed during local import")
            checked = downloader.fetch_asset(scene, "xml", offline=True)
            available.append({"granule_id": scene.granule_id, "burst_index": scene.burst_index,
                              "parent_slc_id": scene.parent_slc_id, "date": scene.acquired_at.date().isoformat(),
                              "bytes": checked["bytes"], "sha256": checked["sha256"],
                              "provenance": "VERIFIED_LOCAL_RECEIPT_EXACT_BURST_URL"})
    finally:
        downloader.close()
    report = {
        "status": "OFFLINE_XML_INVENTORY_COMPLETE" if not missing else "OFFLINE_XML_INVENTORY_PARTIAL",
        "planned_burst_annotation_endpoints": len(expected_urls),
        "verified_exact_burst_annotations": len(available),
        "missing_exact_burst_annotations": len(missing),
        "verified_parent_products_with_available_annotation": len({x["parent_slc_id"] for x in available}),
        "verified_annotation_inputs": available,
        "missing_annotation_inputs": missing,
        "network_requests": 0,
        "scientific_readiness": "NOT_VALIDATED",
        "limitation": "Availability and XML integrity do not validate SAFE assembly, burst continuity, phase/ESD, or InSAR science.",
    }
    atomic_json(REPORT, report)
    print(json.dumps({"status": report["status"], "verified": len(available),
                      "missing": len(missing), "network_requests": 0, "report": str(REPORT)}, ensure_ascii=False))
    return 0 if not missing else 2


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024**2), b""):
            digest.update(block)
    return digest.hexdigest()


if __name__ == "__main__":
    raise SystemExit(main())
