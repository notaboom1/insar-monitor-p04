"""Acquire the approved missing ASF XML annotations and precise orbit inputs."""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
import zipfile
from collections import OrderedDict
from datetime import datetime
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

import httpx
from defusedxml import ElementTree as ET

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from insar_monitor.burst_assets import BurstAssetDownloader
from insar_monitor.download_config import load_download_settings
from insar_monitor.models import Scene
from insar_monitor.provenance import atomic_json
from insar_monitor.transfer import DownloadError, IntegrityError, ResponseBodyBudget

PLAN = REPO / "work/kyiv-pilot-2km-january-2021-2burst-subset.json"
PREFLIGHT = REPO / "work/p11-metadata-preflight-20261012.json"
SOURCE_XML_ROOT = REPO / "work/controlled-local2safe-v2-20261010/inputs"
OUT = REPO / "work/p11-metadata-acquisition-20261012"
REPORT = REPO / "work/p11-metadata-acquisition-20261012.json"
ESA_BASE = "https://step.esa.int/auxdata/orbits/Sentinel-1/POEORB/"
MAX_REQUESTS = 60
MAX_BODY = 408 * 1024**2
ORBIT_FILE_MAX = 8 * 1024**2
XML_FILE_MAX = 32 * 1024**2
DEADLINE_S = 600
ORBIT_RE = re.compile(r"(S1[AB])_OPER_AUX_POEORB_OPOD_\d{8}T\d{6}_V(\d{8}T\d{6})_(\d{8}T\d{6})\.EOF\.zip")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    orbit_dir = OUT / "orbits"
    orbit_dir.mkdir(exist_ok=True)
    started = time.monotonic()
    deadline = started + DEADLINE_S
    budget = ResponseBodyBudget(MAX_BODY)
    report = {
        "status": "ACQUISITION_STARTED",
        "authorization_scope": "10_MISSING_XML_AND_11_UNIQUE_PRECISE_ORBITS_ONLY",
        "limits": {"max_requests_including_auth": MAX_REQUESTS, "max_raw_response_body_bytes": MAX_BODY,
                   "max_each_xml_bytes": XML_FILE_MAX, "max_each_orbit_archive_bytes": ORBIT_FILE_MAX,
                   "deadline_seconds": DEADLINE_S},
        "local_xml_imports": [], "orbits": [], "xml_downloads": [], "errors": [],
    }
    client = httpx.Client(follow_redirects=False, trust_env=True,
                          headers={"Accept-Encoding": "identity"})
    settings = load_download_settings().model_copy(update={
        "cache_dir": OUT / "burst-cache", "max_requests": MAX_REQUESTS,
        "max_transfer_bytes": MAX_BODY, "max_archive_bytes": XML_FILE_MAX,
        "max_xml_bytes": XML_FILE_MAX, "deadline_s": DEADLINE_S,
        "connect_timeout_s": 10, "read_timeout_s": 60, "poll_interval_s": 2,
        "retries": 2, "reserve_free_bytes": 512 * 1024**2,
    })
    downloader = BurstAssetDownloader(settings, client=client, response_budget=budget)
    try:
        raw_plan = json.loads(PLAN.read_text(encoding="utf-8"))["burst_products"]
        parents = OrderedDict((s["parent_slc_id"], s) for s in raw_plan)
        scenes = {pid: Scene.model_validate(raw) for pid, raw in parents.items()}
        preflight = json.loads(PREFLIGHT.read_text(encoding="utf-8"))
        orbit_candidates = _orbit_targets(parents, preflight)
        if len(orbit_candidates) != 11:
            raise IntegrityError("Expected exactly eleven unique orbit products")

        # Fetch orbit products first so ASF's asynchronous 202 polling cannot use their request reserve.
        for item in orbit_candidates:
            if time.monotonic() >= deadline or downloader.request_count >= MAX_REQUESTS:
                report["errors"].append("REQUEST_OR_DEADLINE_LIMIT_BEFORE_ALL_ORBITS")
                break
            report["orbits"].append(_fetch_orbit(downloader, budget, item, orbit_dir, deadline))
            _save_report(report, downloader, budget, started)

        # Import the four already verified local annotations into the run cache.
        source_receipts = {}
        for receipt_path in SOURCE_XML_ROOT.glob("*/receipt.json"):
            try:
                rec = json.loads(receipt_path.read_text(encoding="utf-8"))
                if rec.get("status") == BurstAssetDownloader.completion_status and rec.get("filename", "").endswith(".xml"):
                    source_receipts.setdefault(rec["filename"], receipt_path.parent / "asset.xml")
            except (OSError, json.JSONDecodeError):
                continue
        missing = []
        for pid, scene in scenes.items():
            filename = f"{pid}_{scene.polarization}.xml"
            source = source_receipts.get(filename)
            if source and source.is_file():
                try:
                    result = downloader.import_local_asset(scene, "xml", source)
                    report["local_xml_imports"].append({"parent_slc_id": pid, "bytes": result["bytes"],
                                                        "sha256": result["sha256"], "source":"VERIFIED_LOCAL_RECEIPT"})
                except Exception as exc:
                    report["errors"].append(f"LOCAL_XML_IMPORT_FAILED:{pid}:{type(exc).__name__}")
                    missing.append((pid, scene))
            else:
                missing.append((pid, scene))

        # The user approved exactly ten live XML acquisitions; cached annotations are reused locally.
        if len(missing) != 10:
            report["errors"].append(f"EXPECTED_10_MISSING_XML_FOUND_{len(missing)}")
        if missing:
            downloader._deadline = deadline
            try:
                downloader.authenticate()
            except Exception as exc:
                report["errors"].append(f"ASF_AUTHENTICATION_FAILED:{type(exc).__name__}:{_safe_error(exc)}")
            else:
                for pid, scene in missing:
                    if time.monotonic() >= deadline or downloader.request_count >= MAX_REQUESTS:
                        report["errors"].append("REQUEST_OR_DEADLINE_LIMIT_BEFORE_ALL_XML")
                        break
                    item = {"parent_slc_id": pid, "date": scene.acquired_at.date().isoformat()}
                    try:
                        result = downloader.fetch_asset(scene, "xml", offline=False)
                        item.update({"status": result["status"], "bytes": result["bytes"],
                                     "sha256": result["sha256"], "cache_hit": result["cache_hit"]})
                    except Exception as exc:
                        item["status"] = "FAILED"
                        item["error_type"] = type(exc).__name__
                        item["error"] = _safe_error(exc)
                        if downloader.request_count >= MAX_REQUESTS or time.monotonic() >= deadline:
                            report["xml_downloads"].append(item)
                            _save_report(report, downloader, budget, started)
                            break
                    report["xml_downloads"].append(item)
                    _save_report(report, downloader, budget, started)

        xml_ok = len(report["local_xml_imports"]) + sum(x.get("status") == BurstAssetDownloader.completion_status for x in report["xml_downloads"])
        orbit_ok = sum(x.get("status") == "ORBIT_ARCHIVE_AND_EOF_VALIDATED" for x in report["orbits"])
        report["summary"] = {"planned_unique_xml": len(parents), "verified_xml_available": xml_ok,
                              "live_xml_downloads": sum(x.get("status") == BurstAssetDownloader.completion_status for x in report["xml_downloads"]),
                              "unique_precise_orbits_planned": 11, "validated_orbits": orbit_ok}
        report["scientific_readiness"] = "NOT_VALIDATED"
        report["status"] = "APPROVED_METADATA_PRODUCTS_ACQUIRED" if xml_ok == 14 and orbit_ok == 11 else "APPROVED_METADATA_ACQUISITION_PARTIAL"
    except Exception as exc:
        report["status"] = "APPROVED_METADATA_ACQUISITION_PARTIAL"
        report["errors"].append(f"{type(exc).__name__}:{_safe_error(exc)}")
    finally:
        report["request_count"] = downloader.request_count
        report["response_body_budget"] = budget.receipt()
        report["elapsed_seconds"] = round(time.monotonic() - started, 3)
        report["scientific_readiness"] = "NOT_VALIDATED"
        _save_report(report, downloader, budget, started)
        downloader.close()
    print(json.dumps({"status": report["status"], "requests": report.get("request_count"),
                      "body_bytes": report.get("response_body_budget", {}).get("consumed_bytes"),
                      "elapsed_seconds": report.get("elapsed_seconds"), "xml_verified": report.get("summary", {}).get("verified_xml_available"),
                      "orbits_validated": report.get("summary", {}).get("validated_orbits"), "report": str(REPORT)}, ensure_ascii=False))
    return 0 if report["status"] == "APPROVED_METADATA_PRODUCTS_ACQUIRED" else 1


def _orbit_targets(parents, preflight):
    coverage = {x["parent_slc_id"]: x for x in preflight.get("orbit_coverage_checks", [])}
    grouped = OrderedDict()
    for pid, raw in parents.items():
        key = (raw["platform"], raw["absolute_orbit"])
        grouped.setdefault(key, (pid, raw))
    output = []
    for (_, _), (pid, raw) in grouped.items():
        files = coverage.get(pid, {}).get("candidate_filenames", [])
        if len(files) != 1:
            raise IntegrityError(f"Orbit candidate count is not one for {pid}")
        filename = files[0]
        match = ORBIT_RE.fullmatch(filename)
        platform = "S1" + raw["platform"][-1]
        if not match or match.group(1) != platform:
            raise IntegrityError("Orbit candidate identity mismatch")
        valid_start = datetime.strptime(match.group(2), "%Y%m%dT%H%M%S")
        valid_stop = datetime.strptime(match.group(3), "%Y%m%dT%H%M%S")
        acquired = datetime.fromisoformat(raw["acquired_at"].replace("Z", "+00:00")).replace(tzinfo=None)
        if not valid_start <= acquired <= valid_stop:
            raise IntegrityError("Orbit candidate does not cover acquisition")
        month = valid_start.strftime("%Y/%m")
        output.append({"parent_slc_id": pid, "platform": platform, "absolute_orbit": raw["absolute_orbit"],
                       "acquired_at": raw["acquired_at"], "filename": filename,
                       "url": f"{ESA_BASE}{platform}/{month}/{filename}"})
    return output


def _fetch_orbit(downloader, budget, item, outdir, deadline):
    filename = item["filename"]
    final = outdir / filename
    eof_final = outdir / filename.removesuffix(".zip")
    result = {k: item[k] for k in ("parent_slc_id", "platform", "absolute_orbit", "acquired_at", "filename")}
    if final.is_file() and eof_final.is_file():
        archive_bytes = final.stat().st_size
        if archive_bytes <= ORBIT_FILE_MAX:
            try:
                digest = _sha256(final)
                eof_bytes, vector_count = _validate_orbit(final, item)
                result.update({"status":"ORBIT_ARCHIVE_AND_EOF_VALIDATED", "bytes":archive_bytes,
                               "sha256":digest, "eof_bytes":eof_bytes, "vector_count":vector_count, "cache_hit":True})
                return result
            except Exception:
                pass
    parsed = urlsplit(item["url"])
    if parsed.scheme != "https" or parsed.hostname != "step.esa.int" or parsed.query or parsed.fragment:
        raise IntegrityError("Invalid official ESA orbit URL")
    downloader.request_count += 1
    if downloader.request_count > MAX_REQUESTS:
        raise DownloadError("Approved request cap reached")
    temp = final.with_suffix(final.suffix + ".part")
    temp.unlink(missing_ok=True)
    total = 0
    digest = hashlib.sha256()
    try:
        with downloader.client.stream("GET", item["url"], timeout=httpx.Timeout(60, connect=10), follow_redirects=False) as response:
            result["http_status"] = response.status_code
            if response.status_code != 200:
                raise DownloadError(f"ESA returned HTTP {response.status_code}")
            declared = _int_header(response.headers.get("content-length"))
            result["declared_content_length"] = declared
            if declared is not None and declared > ORBIT_FILE_MAX:
                raise DownloadError("Orbit archive exceeds per-file 8 MiB cap")
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise DownloadError("Compressed transfer encoding refused")
            with temp.open("xb") as f:
                for block in response.iter_raw():
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Deadline")
                    total += len(block)
                    if total > ORBIT_FILE_MAX or budget.consumed > MAX_BODY:
                        raise DownloadError("Orbit or total response-body cap reached")
                    f.write(block); digest.update(block)
            if declared is not None and total != declared:
                raise IntegrityError("Orbit response length differs from Content-Length")
        eof_bytes, vector_count = _validate_orbit(temp, item)
        final.parent.mkdir(parents=True, exist_ok=True)
        temp.replace(final)
        # The extracted EOF is retained as a convenience and has its own digest.
        with zipfile.ZipFile(final) as archive:
            members = [m for m in archive.infolist() if not m.is_dir()]
            first = members[0]
            eof_final.write_bytes(archive.read(first))
        result.update({"status":"ORBIT_ARCHIVE_AND_EOF_VALIDATED", "bytes":total,
                       "sha256":digest.hexdigest(), "eof_bytes":eof_bytes,
                       "vector_count":vector_count, "cache_hit":False})
        downloader.body_bytes += total
        return result
    except Exception as exc:
        temp.unlink(missing_ok=True)
        result.update({"status":"FAILED", "error_type":type(exc).__name__, "error":_safe_error(exc),
                       "bytes_received":total})
        return result


def _validate_orbit(path, item):
    try:
        with zipfile.ZipFile(path) as archive:
            files = [m for m in archive.infolist() if not m.is_dir()]
            wanted = item["filename"].removesuffix(".zip")
            if not 1 <= len(files) <= 2 or any(PurePosixPath(m.filename).name != wanted or m.file_size > 32 * 1024**2 for m in files):
                raise IntegrityError("Unexpected precise-orbit archive contents")
            eof = archive.read(files[0])
            if any(archive.read(m) != eof for m in files[1:]):
                raise IntegrityError("Orbit archive has conflicting duplicate EOF entries")
    except (OSError, zipfile.BadZipFile, KeyError):
        raise IntegrityError("Invalid precise-orbit ZIP") from None
    root = ET.fromstring(eof)
    if root.findtext("Earth_Explorer_Header/Fixed_Header/File_Type") != "AUX_POEORB":
        raise IntegrityError("Archive is not a precise orbit")
    vectors = root.findall("Data_Block/List_of_OSVs/OSV")
    if not vectors:
        raise IntegrityError("Precise-orbit file contains no state vectors")
    stamps = [datetime.fromisoformat(v.findtext("UTC").removeprefix("UTC=")) for v in vectors]
    if any(a >= b for a, b in zip(stamps, stamps[1:])):
        raise IntegrityError("Orbit vectors are not strictly time ordered")
    target = datetime.fromisoformat(item["acquired_at"].replace("Z", "+00:00")).replace(tzinfo=None)
    if not stamps[0] <= target <= stamps[-1]:
        raise IntegrityError("Precise-orbit vectors do not span acquisition timestamp")
    return len(eof), len(vectors)


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024**2), b""):
            digest.update(block)
    return digest.hexdigest()


def _int_header(value):
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _safe_error(exc):
    if type(exc).__name__ in {"DownloadError", "IntegrityError"}:
        return str(exc).splitlines()[0][:180]
    return type(exc).__name__


def _save_report(report, downloader, budget, started):
    report["request_count"] = downloader.request_count
    report["response_body_budget"] = budget.receipt()
    report["elapsed_seconds"] = round(time.monotonic() - started, 3)
    atomic_json(REPORT, report)


if __name__ == "__main__":
    raise SystemExit(main())
