"""Bounded metadata-only preflight for missing ASF XML and ESA orbit indexes."""
from __future__ import annotations

import json
import re
import sys
import time
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from insar_monitor.burst_assets import BurstAssetDownloader
from insar_monitor.download_config import load_download_settings
from insar_monitor.models import Scene
from insar_monitor.provenance import atomic_json
from insar_monitor.transfer import ResponseBodyBudget

PLAN = REPO / "work/kyiv-pilot-2km-january-2021-2burst-subset.json"
MAX_REQUESTS = 32
MAX_BYTES = 1024**2
DEADLINE_S = 120
ESA_BASE = "https://step.esa.int/auxdata/orbits/Sentinel-1/POEORB/"
ORBIT_RE = re.compile(r"(S1[AB])_OPER_AUX_POEORB_OPOD_(\d{8}T\d{6})_V(\d{8}T\d{6})_(\d{8}T\d{6})\.EOF\.zip")


def main() -> int:
    started = time.monotonic()
    deadline = started + DEADLINE_S
    data = json.loads(PLAN.read_text(encoding="utf-8"))
    parents = OrderedDict()
    for raw in data["burst_products"]:
        parents.setdefault(raw["parent_slc_id"], raw)

    settings = load_download_settings().model_copy(update={
        "max_requests": MAX_REQUESTS,
        "max_transfer_bytes": MAX_BYTES,
        "deadline_s": DEADLINE_S,
        "connect_timeout_s": 10,
        "read_timeout_s": 30,
        "retries": 0,
    })
    budget = ResponseBodyBudget(MAX_BYTES)
    client = httpx.Client(follow_redirects=False, trust_env=True, headers={"Accept-Encoding": "identity"})
    downloader = BurstAssetDownloader(settings, client=client, response_budget=budget)
    report = {
        "status": "PREFLIGHT_STARTED",
        "scope": "METADATA_ONLY_NO_FULL_XML_ORBIT_TIFF_OR_SLC_DOWNLOAD",
        "bounds": {"max_requests": MAX_REQUESTS, "max_raw_response_body_bytes": MAX_BYTES,
                   "deadline_seconds": DEADLINE_S},
        "missing_xml_probes": [], "esa_directory_listings": [],
        "errors": [],
    }
    try:
        cache_names = set()
        cache_root = REPO / "work/controlled-local2safe-v2-20261010/inputs"
        if cache_root.exists():
            for receipt_path in cache_root.glob("*/receipt.json"):
                try:
                    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
                    if (receipt.get("status") == BurstAssetDownloader.completion_status
                            and receipt.get("filename", "").endswith(".xml")):
                        cache_names.add(receipt.get("filename"))
                except (OSError, json.JSONDecodeError):
                    continue
        report["cache_inventory"] = {"xml_receipts_found": sum(str(n).endswith(".xml") for n in cache_names),
                                      "cache_root_is_configured": cache_root.exists()}
        scenes = {pid: Scene.model_validate(raw) for pid, raw in parents.items()}
        missing = [(pid, s) for pid, s in scenes.items()
                   if f"{pid}_{s.polarization}.xml" not in cache_names]
        report["planned_parent_products"] = len(parents)
        report["missing_xml_parent_products"] = len(missing)

        if missing:
            downloader._deadline = deadline
            downloader.authenticate()
        for pid, scene in missing:
            if time.monotonic() >= deadline or downloader.request_count >= MAX_REQUESTS:
                report["errors"].append("BOUNDED_PREFLIGHT_STOPPED_AT_REQUEST_OR_TIME_LIMIT")
                break
            item = {"parent_slc_id": pid, "date": scene.acquired_at.date().isoformat()}
            try:
                url, _, _ = downloader._spec(scene, "xml")
                with downloader._request(url, headers={"Range": "bytes=0-0"}) as response:
                    item.update({"http_status": response.status_code,
                                 "declared_response_content_length": _int_header(response.headers.get("content-length")),
                                 "content_range": _safe_range(response.headers.get("content-range")),
                                 "content_type": response.headers.get("content-type", "").split(";", 1)[0][:80],
                                 "range_honored": response.status_code == 206})
                    if response.status_code == 206:
                        next(iter(response.iter_raw()), b"")
            except Exception as exc:
                item["error_type"] = type(exc).__name__
                item["error"] = _safe_error(exc)
            report["missing_xml_probes"].append(item)

        report["asf_requests_including_auth"] = downloader.request_count
        report["response_body_budget_after_asf"] = budget.receipt()

        orbit_dirs = [("S1B", "2020/12"), ("S1A", "2021/01"), ("S1B", "2021/01")]
        client.event_hooks["response"].append(lambda response: budget.observe(response))
        for platform, month in orbit_dirs:
            if time.monotonic() >= deadline or downloader.request_count >= MAX_REQUESTS:
                report["errors"].append("BOUNDED_PREFLIGHT_STOPPED_AT_REQUEST_OR_TIME_LIMIT")
                break
            entry = {"platform": platform, "month": month}
            url = f"{ESA_BASE}{platform}/{month}/"
            try:
                downloader.request_count += 1
                if downloader.request_count > MAX_REQUESTS:
                    raise RuntimeError("REQUEST_LIMIT")
                with client.stream("GET", url, timeout=httpx.Timeout(30, connect=10), follow_redirects=False) as response:
                    entry["http_status"] = response.status_code
                    entry["content_type"] = response.headers.get("content-type", "").split(";", 1)[0][:80]
                    body = bytearray()
                    if response.status_code == 200:
                        for block in response.iter_raw():
                            if time.monotonic() >= deadline:
                                raise TimeoutError("DEADLINE")
                            body.extend(block)
                        html = bytes(body).decode("utf-8", errors="replace")
                        candidates = []
                        for name in re.findall(r'href="([^"/?#]+\.EOF\.zip)', html):
                            match = ORBIT_RE.fullmatch(name)
                            if match and match.group(1) == platform:
                                candidates.append({"filename": name, "valid_start": match.group(3),
                                                   "valid_stop": match.group(4)})
                        entry["candidate_orbit_count"] = len(candidates)
                        entry["candidates"] = candidates
                    entry["declared_content_length"] = _int_header(response.headers.get("content-length"))
            except Exception as exc:
                entry["error_type"] = type(exc).__name__
                entry["error"] = _safe_error(exc)
                report["errors"].append(f"ESA_LISTING_{platform}_{month.replace('/', '_')}_FAILED")
            report["esa_directory_listings"].append(entry)
            if budget.consumed >= MAX_BYTES:
                report["errors"].append("RAW_RESPONSE_BODY_LIMIT_REACHED")
                break

        report["total_requests_including_auth"] = downloader.request_count
        report["response_body_budget"] = budget.receipt()
        report["orbit_coverage_checks"] = _orbit_coverage(parents, report["esa_directory_listings"])
        report["elapsed_seconds"] = round(time.monotonic() - started, 3)
        report["scientific_readiness"] = "NOT_VALIDATED"
        report["status"] = "METADATA_PREFLIGHT_COMPLETE" if not report["errors"] else "METADATA_PREFLIGHT_PARTIAL"
    except Exception as exc:
        report["status"] = "METADATA_PREFLIGHT_PARTIAL"
        report["errors"].append(f"{type(exc).__name__}: {_safe_error(exc)}")
        report["total_requests_including_auth"] = downloader.request_count
        report["response_body_budget"] = budget.receipt()
        report["elapsed_seconds"] = round(time.monotonic() - started, 3)
    finally:
        downloader.close()
    out = REPO / "work/p11-metadata-preflight-20261012.json"
    atomic_json(out, report)
    print(json.dumps({"status": report["status"], "requests": report.get("total_requests_including_auth", 0),
                      "body_bytes": report.get("response_body_budget", {}).get("consumed_bytes", 0),
                      "elapsed_seconds": report.get("elapsed_seconds"), "report": str(out)}, ensure_ascii=False))
    return 0 if report["status"] == "METADATA_PREFLIGHT_COMPLETE" else 2


def _int_header(value):
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _safe_range(value):
    return value[:120] if value and re.fullmatch(r"bytes \d+-\d+/(?:\d+|\*)", value) else None


def _safe_error(exc):
    if type(exc).__name__ in {"AuthenticationRequired", "DownloadError", "IntegrityError"}:
        return str(exc).splitlines()[0][:180]
    return type(exc).__name__


def _orbit_coverage(parents, listings):
    indexes = {}
    for entry in listings:
        records = []
        for candidate in entry.get("candidates", []):
            records.append((datetime.strptime(candidate["valid_start"], "%Y%m%dT%H%M%S"),
                            datetime.strptime(candidate["valid_stop"], "%Y%m%dT%H%M%S"),
                            candidate["filename"]))
        indexes[(entry.get("platform"), entry.get("month"))] = records
    coverage = []
    for pid, raw in parents.items():
        platform = "S1" + raw["platform"][-1]
        when = datetime.fromisoformat(raw["acquired_at"].replace("Z", "+00:00")).replace(tzinfo=None)
        listing_month = when.strftime("%Y/%m")
        if when.day <= 2 and when.month == 1:
            listing_month = f"{when.year - 1}/12"
        matches = [name for start, stop, name in indexes.get((platform, listing_month), [])
                   if start <= when <= stop]
        coverage.append({"parent_slc_id": pid, "platform": platform,
                         "acquired_at": raw["acquired_at"], "candidate_count": len(matches),
                         "candidate_filenames": matches})
    return coverage


if __name__ == "__main__":
    raise SystemExit(main())
