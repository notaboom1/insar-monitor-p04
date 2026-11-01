"""Fetch the six additionally approved, burst-specific ASF XML annotations."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from insar_monitor.burst_assets import BurstAssetDownloader
from insar_monitor.download_config import load_download_settings
from insar_monitor.models import Scene
from insar_monitor.provenance import atomic_json
from insar_monitor.transfer import ResponseBodyBudget

PLAN = REPO / "work/kyiv-pilot-2km-january-2021-2burst-subset.json"
INVENTORY = REPO / "work/p11-burst-xml-inventory-20261012.json"
OUT = REPO / "work/p11-metadata-acquisition-20261012"
REPORT = REPO / "work/p11-remaining-burst-xml-20261012.json"
MAX_REQUESTS = 25
MAX_BODY = 48 * 1024**2
MAX_FILE = 8 * 1024**2
DEADLINE_S = 600


def main() -> int:
    started = time.monotonic()
    deadline = started + DEADLINE_S
    budget = ResponseBodyBudget(MAX_BODY)
    report = {"status":"ACQUISITION_STARTED", "scope":"SIX_EXACT_MISSING_BURST_XML_ENDPOINTS",
              "limits":{"max_additional_requests":MAX_REQUESTS,"max_raw_response_body_bytes":MAX_BODY,
                        "max_each_xml_bytes":MAX_FILE,"deadline_seconds":DEADLINE_S},
              "downloads":[],"errors":[]}
    plan_rows = json.loads(PLAN.read_text(encoding="utf-8"))["burst_products"]
    by_granule = {x["granule_id"]: Scene.model_validate(x) for x in plan_rows}
    inv = json.loads(INVENTORY.read_text(encoding="utf-8"))
    missing = inv.get("missing_annotation_inputs", [])
    if len(missing) != 6 or len({by_granule[x["granule_id"]].additional_urls[0] for x in missing}) != 6:
        raise RuntimeError("The approved six-endpoint scope no longer matches the inventory")
    settings = load_download_settings().model_copy(update={
        "cache_dir": OUT / "burst-cache", "max_requests":MAX_REQUESTS,
        "max_transfer_bytes":MAX_BODY,"max_archive_bytes":MAX_FILE,"max_xml_bytes":MAX_FILE,
        "deadline_s":DEADLINE_S,"connect_timeout_s":10,"read_timeout_s":60,
        "poll_interval_s":2,"retries":2,"reserve_free_bytes":512*1024**2,
    })
    downloader = BurstAssetDownloader(settings, response_budget=budget)
    try:
        downloader._deadline = deadline
        for pending in missing:
            scene = by_granule[pending["granule_id"]]
            entry = {"granule_id":scene.granule_id,"burst_index":scene.burst_index,
                     "parent_slc_id":scene.parent_slc_id,"date":scene.acquired_at.date().isoformat()}
            try:
                result = downloader.fetch_asset(scene,"xml",offline=False)
                entry.update({"status":result["status"],"bytes":result["bytes"],
                              "sha256":result["sha256"],"cache_hit":result["cache_hit"]})
            except Exception as exc:
                entry.update({"status":"FAILED","error_type":type(exc).__name__,"error":_safe_error(exc)})
                report["downloads"].append(entry)
                _save(report,downloader,budget,started)
                if downloader.request_count >= MAX_REQUESTS or time.monotonic() >= deadline:
                    report["errors"].append("REQUEST_OR_DEADLINE_LIMIT_REACHED")
                    break
                continue
            report["downloads"].append(entry)
            _save(report,downloader,budget,started)
        success = sum(x.get("status")==BurstAssetDownloader.completion_status for x in report["downloads"])
        report["status"] = "SIX_BURST_XML_ACQUIRED" if success == 6 else "SIX_BURST_XML_PARTIAL"
        report["successful_xml_count"] = success
        report["scientific_readiness"] = "NOT_VALIDATED"
    except Exception as exc:
        report["status"]="SIX_BURST_XML_PARTIAL"
        report["errors"].append(f"{type(exc).__name__}:{_safe_error(exc)}")
    finally:
        _save(report,downloader,budget,started)
        downloader.close()
    print(json.dumps({"status":report["status"],"successful_xml_count":report.get("successful_xml_count",0),
                      "requests":report["request_count"],"body_bytes":report["response_body_budget"]["consumed_bytes"],
                      "elapsed_seconds":report["elapsed_seconds"],"report":str(REPORT)},ensure_ascii=False))
    return 0 if report["status"]=="SIX_BURST_XML_ACQUIRED" else 1


def _safe_error(exc):
    if type(exc).__name__ in {"DownloadError","IntegrityError"}:
        return str(exc).splitlines()[0][:180]
    return type(exc).__name__


def _save(report,downloader,budget,started):
    report["request_count"]=downloader.request_count
    report["response_body_budget"]=budget.receipt()
    report["elapsed_seconds"]=round(time.monotonic()-started,3)
    atomic_json(REPORT,report)


if __name__ == "__main__":
    raise SystemExit(main())
