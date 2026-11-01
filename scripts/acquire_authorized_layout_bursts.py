"""Acquire the 16 explicitly authorized January burst TIFFs under a hard byte cap."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

repo = Path("\\\\?\\" + os.environ["INSAR_REPO_ROOT"])
sys.path.insert(0, str(repo / "src"))
from insar_monitor.burst_assets import BurstAssetDownloader
from insar_monitor.download_config import DownloadSettings
from insar_monitor.models import Scene
from insar_monitor.provenance import atomic_json
from insar_monitor.transfer import DownloadError, IntegrityError

PLAN = "work/kyiv-pilot-2km-january-2021-2burst-subset.json"
KNOWN = (
    "work/p11-controlled-input-import-20261010.json",
    "work/controlled-third-epoch-20261011-73aad3b91d4348a4b71abd94f32aca54/result.json",
)
OUTPUT = "work/p11-authorized-layout-tiff-acquisition-20261012-retry10.json"
PREFLIGHT_HISTORY = "work/p11-authorized-layout-tiff-acquisition-20261012-retry6.json"
PRIOR_ATTEMPT_REPORTS = (
    "work/p11-authorized-layout-tiff-acquisition-20261012-retry2.json",
    "work/p11-authorized-layout-tiff-acquisition-20261012-retry3.json",
    "work/p11-authorized-layout-tiff-acquisition-20261012-retry4.json",
    "work/p11-authorized-layout-tiff-acquisition-20261012-retry5.json",
    PREFLIGHT_HISTORY,
    "work/p11-authorized-layout-tiff-acquisition-20261012-retry7.json",
    "work/p11-authorized-layout-tiff-acquisition-20261012-retry8.json",
    "work/p11-authorized-layout-tiff-acquisition-20261012-retry9.json",
)
CACHE = "work/controlled-local2safe-v2-20261010/inputs"
AUTHORIZED_RESPONSE_BODY_CAP = 2_406_000_000
MAX_TIFF_BYTES = 200 * 1024**2
RESERVE_BYTES = 512 * 1024**2


def read_json(path: str) -> dict:
    return json.loads((repo / path).read_text(encoding="utf-8"))


def write_report(report: dict) -> None:
    atomic_json(repo / OUTPUT, report)


def pause_for_provider(response, downloader: BurstAssetDownloader) -> None:
    delay = downloader.settings.poll_interval_s
    try:
        retry_after = float(response.headers.get("retry-after", "0") or "0")
        delay = max(delay, min(30, max(0, retry_after)))
    except (TypeError, ValueError):
        pass
    if delay >= downloader._remaining():
        raise DownloadError("Size preflight retry would exceed the deadline")
    time.sleep(delay)


def main() -> int:
    output_path = repo / OUTPUT
    if output_path.exists():
        raise RuntimeError("Acquisition report already exists; refusing overwrite")

    plan = read_json(PLAN)
    known = set()
    for evidence_path in KNOWN:
        evidence = read_json(evidence_path)
        inputs = evidence.get("inputs", [])
        if evidence_path.endswith("p11-controlled-input-import-20261010.json"):
            inputs = evidence.get("inputs", [])
        known.update(item["granule"] for item in inputs if item.get("kind") == "tiff")

    products = plan.get("burst_products")
    if not isinstance(products, list) or len(products) != 22:
        raise RuntimeError("January subset plan no longer has the authorized 22-burst layout")
    if len(known) != 6:
        raise RuntimeError("Retained-input evidence differs from the authorized six existing TIFFs")

    prior_body_bytes = 0
    for evidence_path in PRIOR_ATTEMPT_REPORTS:
        previous = read_json(evidence_path)
        prior_body_bytes += previous.get(
            "current_preflight_and_auth_response_body_bytes",
            (previous.get("response_body_budget") or {}).get("consumed_bytes", 0),
        )
    remaining_authorized_bytes = AUTHORIZED_RESPONSE_BODY_CAP - prior_body_bytes
    if remaining_authorized_bytes <= 0:
        raise RuntimeError("Previously consumed response bodies exhaust the authorized cap")

    settings = DownloadSettings(
        cache_dir=repo / CACHE,
        deadline_s=7200,
        retries=1,
        max_requests=500,
        max_archive_bytes=MAX_TIFF_BYTES,
        max_transfer_bytes=remaining_authorized_bytes,
        max_unpacked_bytes=4 * 1024**3,
        reserve_free_bytes=RESERVE_BYTES,
        checkpoint_bytes=8 * 1024**2,
    )
    products_by_id = {item["granule_id"]: item for item in products}
    if len(products_by_id) != 22:
        raise RuntimeError("Duplicate burst identity in January subset plan")
    selected_records = [products_by_id[key] for key in sorted(set(products_by_id) - known)]
    if len(selected_records) != 16:
        raise RuntimeError("Selected TIFF scope differs from the 16 authorized products")
    selected = [Scene.model_validate(item) for item in selected_records]

    free_bytes = shutil.disk_usage(repo).free
    if free_bytes < AUTHORIZED_RESPONSE_BODY_CAP + RESERVE_BYTES:
        write_report({
            "status": "STOPPED_INSUFFICIENT_DISK_SPACE",
            "scientific_readiness": "NOT_VALIDATED",
            "authorized_response_body_cap_bytes": AUTHORIZED_RESPONSE_BODY_CAP,
            "free_disk_bytes_before_transfer": free_bytes,
            "reserve_bytes": RESERVE_BYTES,
            "network_requests": 0,
            "tiff_downloads": 0,
        })
        return 2

    downloader = BurstAssetDownloader(settings)
    results = []
    probe_responses = []
    try:
        downloader._deadline = time.monotonic() + settings.deadline_s
        pending = []
        # Validate any newly completed cache entries offline before making requests.
        for item in selected:
            try:
                cached = downloader.fetch_asset(item, "tiff", offline=True)
            except IntegrityError:
                raise
            except DownloadError:
                pending.append(item)
            else:
                results.append({
                    "granule": item.granule_id, "date": item.acquired_at.date().isoformat(),
                    "bytes": cached["bytes"], "sha256": cached["sha256"],
                    "cache_hit": True,
                })

        if pending:
            auth = downloader.check_authentication()
            auth_summary = {"status": auth["status"], "credential_mode": auth["credential_mode"],
                            "request_count": auth["request_count"], "download_performed": False}
        else:
            auth_summary = {"status": "NOT_NEEDED_ALL_SELECTED_INPUTS_CACHED",
                            "credential_mode": downloader.credentials.mode,
                            "request_count": 0, "download_performed": False}

        sizes = {}
        previous = read_json(PREFLIGHT_HISTORY)
        probe_responses.extend(previous.get("probe_responses", []))
        for probe in previous.get("probe_responses", []):
            match = re.fullmatch(r"bytes 0-0/(\d+)", probe.get("content_range") or "")
            if probe.get("http_status") == 206 and probe.get("content_length") == "1" and match:
                sizes[probe["granule"]] = int(match.group(1))
        for item in pending:
            if item.granule_id in sizes:
                continue
            url, _filename, _root = downloader._spec(item, "tiff")
            for attempt in range(32):
                with downloader._request(url, headers={"Range": "bytes=0-0"}) as response:
                    probe_responses.append({
                        "granule": item.granule_id,
                        "http_status": response.status_code,
                        "content_length": response.headers.get("content-length"),
                        "content_range": response.headers.get("content-range"),
                        "content_type": response.headers.get("content-type"),
                    })
                    if response.status_code == 202 or response.status_code in {429, 500, 502, 503, 504}:
                        if attempt == 31:
                            raise DownloadError("Bounded size probe retry budget exhausted")
                        pause_for_provider(response, downloader)
                        continue
                    if response.status_code != 206:
                        if (response.status_code == 200
                                and response.headers.get("content-type", "").split(";", 1)[0].strip().lower() in {"image/tiff", "image/geotiff", "application/octet-stream", "binary/octet-stream"}
                                and response.headers.get("content-length", "").isdigit()):
                            # Some origins ignore Range. Trust only the declared TIFF size,
                            # close without reading the representation body, then decide cap.
                            sizes[item.granule_id] = int(response.headers["content-length"])
                            break
                        raise DownloadError(f"Bounded size probe returned HTTP {response.status_code}, expected 206 or a typed 200")
                    match = re.fullmatch(r"bytes 0-0/(\d+)", response.headers.get("content-range", ""))
                    if not match or response.headers.get("content-length") != "1":
                        raise DownloadError("Bounded size probe returned no exact one-byte Content-Range")
                    # Read only the requested byte; do not continue if the service ignored Range.
                    iterator = response.iter_raw()
                    first = next(iterator, b"")
                    if len(first) != 1:
                        raise DownloadError("Bounded size probe body did not contain exactly one byte")
                    sizes[item.granule_id] = int(match.group(1))
                    break

        measured_payload_sum = sum(sizes.values())
        resume_offsets = {}
        remaining_payload_sum = 0
        for item in pending:
            if item.granule_id not in sizes:
                raise DownloadError("No measured TIFF size for a pending asset")
            url, _filename, root = downloader._spec(item, "tiff")
            state, offset = downloader._load_partial(
                url, root / "asset.part", root / "partial.json")
            if state and state.get("total_bytes") != sizes[item.granule_id]:
                raise IntegrityError("Partial TIFF size differs from its preflight Content-Range")
            resume_offsets[item.granule_id] = offset
            remaining_payload_sum += sizes[item.granule_id] - offset
        total_preflight_body_bytes = prior_body_bytes + downloader.response_budget.consumed
        remaining_budget = AUTHORIZED_RESPONSE_BODY_CAP - total_preflight_body_bytes
        if remaining_payload_sum > remaining_budget:
            write_report({
                "status": "STOPPED_MEASURED_PAYLOAD_EXCEEDS_AUTHORIZED_CAP",
                "scientific_readiness": "NOT_VALIDATED",
                "scope": "Sixteen selected January burst TIFFs; no TIFF payload transfer started",
                "authorized_response_body_cap_bytes": AUTHORIZED_RESPONSE_BODY_CAP,
                "measured_tiff_payload_bytes": measured_payload_sum,
                "remaining_tiff_payload_lower_bound_bytes": remaining_payload_sum,
                "resume_offsets_bytes": resume_offsets,
                "prior_attempt_response_body_bytes": prior_body_bytes,
                "current_preflight_and_auth_response_body_bytes": downloader.response_budget.consumed,
                "required_response_body_bytes_lower_bound": remaining_payload_sum + total_preflight_body_bytes,
                "content_lengths": sizes,
                "authentication": auth_summary,
                "network_requests": downloader.request_count,
                "probe_responses": probe_responses,
                "tiff_downloads": 0,
                "limitation": "Only bounded one-byte range probes and authentication bodies were read; no burst TIFF payload was downloaded",
            })
            return 3

        for item in pending:
            asset = downloader.fetch_asset(item, "tiff")
            if asset["bytes"] != sizes[item.granule_id]:
                raise IntegrityError("Completed TIFF size differs from its preflight Content-Range")
            results.append({
                "granule": item.granule_id, "date": item.acquired_at.date().isoformat(),
                "bytes": asset["bytes"], "sha256": asset["sha256"],
                "cache_hit": asset["cache_hit"],
            })

        write_report({
            "status": "AUTHORIZED_BURST_TIFF_INPUTS_CACHED_NOT_ASSEMBLED",
            "scientific_readiness": "NOT_VALIDATED",
            "scope": "Only the sixteen previously missing January burst TIFFs; no parent SLCs",
            "authorized_response_body_cap_bytes": AUTHORIZED_RESPONSE_BODY_CAP,
            "planned_tiff_payload_bytes": sum(sizes.get(item.granule_id, 0) for item in selected),
            "measured_tiff_payload_bytes": sum(item["bytes"] for item in results),
            "response_body_budget": downloader.response_budget.receipt(),
            "prior_attempt_response_body_bytes": prior_body_bytes,
            "authentication": auth_summary,
            "network_requests": downloader.request_count,
            "inputs": sorted(results, key=lambda item: (item["date"], item["granule"])),
            "limitation": "TIFF cache inputs only; annotations/orbits, SAFE validation, phase, continuity and scientific acceptance are not implied",
        })
        return 0
    except Exception as error:
        # Retain cache checkpoints, but never write request URLs, headers or credentials.
        write_report({
            "status": "ACQUISITION_FAILED_OR_INCOMPLETE",
            "scientific_readiness": "NOT_VALIDATED",
            "error_type": type(error).__name__,
            "authorized_response_body_cap_bytes": AUTHORIZED_RESPONSE_BODY_CAP,
            "response_body_budget": downloader.response_budget.receipt(),
            "network_requests": downloader.request_count,
            "completed_tiff_inputs": results,
            "probe_responses": probe_responses,
            "error_summary": str(error) if isinstance(error, DownloadError) else type(error).__name__,
            "partial_cache_preserved": True,
        })
        return 1
    finally:
        downloader.close()


if __name__ == "__main__":
    raise SystemExit(main())
