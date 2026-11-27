"""Explicitly authorized live XML-only transport check, at most 16 MiB bodies.

No TIFF/SLC requests. A strong-ETag response may be interrupted once after
1 MiB to test existing range-resume logic. Credentials remain local/in memory.
"""
import argparse
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

import httpx

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / "src"))
from insar_monitor.burst_assets import BurstAssetDownloader
from insar_monitor.download_config import DownloadSettings
from insar_monitor.models import Scene
from insar_monitor.provenance import atomic_json
from insar_monitor.transfer import AuthenticationRequired, file_sha256, _strong_etag


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--authorize-live-metadata", action="store_true", required=True)
    parser.add_argument("--remaining-bytes", type=int, default=16*1024**2)
    parser.add_argument("--remaining-requests", type=int, default=16)
    args = parser.parse_args()
    if not args.authorize_live_metadata:
        raise RuntimeError("Explicit bounded metadata authorization required")
    if not 0 < args.remaining_bytes <= 16*1024**2 or not 0 < args.remaining_requests <= 16:
        raise RuntimeError("Remaining authorization limits must stay within original bounds")
    root = repo / "work" / ("xml-live-resume-" + uuid4().hex)
    if os.name == "nt":
        root = Path("\\\\?\\" + str(root.resolve()))
    root.mkdir()
    settings = DownloadSettings(cache_dir=root / "cache", max_transfer_bytes=args.remaining_bytes,
        max_archive_bytes=8*1024**2, max_xml_bytes=8*1024**2, max_requests=args.remaining_requests,
        max_unpacked_bytes=16*1024**2, deadline_s=180, retries=1,
        checkpoint_bytes=1024**2, reserve_free_bytes=512*1024**2)
    plan = json.loads((repo / "work/kyiv-pilot-2km-january-2021-2burst-subset.json").read_text(encoding="utf-8"))
    selected = [item for item in plan["burst_products"] if item["granule_id"] == "S1_185019_IW2_20210101T154526_VV_E6F9-BURST"]
    if len(selected) != 1:
        raise RuntimeError("Exact selected metadata identity missing")
    scene = Scene.model_validate(selected[0])
    reference = repo / "work/kyiv-pilot-2km-ascending-keepfiles-20261010/reference" / (scene.parent_slc_id + "_VV.xml")
    expected_hash = file_sha256(reference)
    diagnostics = {"interruption_injected": False, "responses": []}
    transport = BurstAssetDownloader(settings)
    def interrupt_once(response):
        # The transport already validates every redirect host. The final XML
        # may be on object storage rather than the canonical extractor path.
        content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if response.status_code not in (200, 206) or content_type not in ("application/xml", "text/xml", "application/octet-stream", "binary/octet-stream"):
            return
        diagnostics["responses"].append({"status": response.status_code,
            "range_requested": "range" in response.request.headers,
            "strong_etag": bool(_strong_etag(response.headers.get("etag")))})
        if diagnostics["interruption_injected"] or response.status_code != 200 or not _strong_etag(response.headers.get("etag")):
            return
        original = response.stream
        class InterruptingStream(httpx.SyncByteStream):
            def __iter__(self):
                count = 0
                for block in original:
                    count += len(block)
                    yield block
                    if count >= 1024**2:
                        diagnostics["interruption_injected"] = True
                        raise httpx.ReadError("Intentional bounded metadata resume check")
            def close(self):
                original.close()
        response.stream = InterruptingStream()
    transport.client.event_hooks["response"].append(interrupt_once)
    try:
        receipt = transport.fetch_asset(scene, "xml")
        equal = receipt["sha256"] == expected_hash
        resume_proven = diagnostics["interruption_injected"] and receipt.get("resumed_from_bytes", 0) > 0
        result = {"status": "PASSED" if equal and resume_proven else "INCOMPLETE_LIVE_RESUME_EVIDENCE",
            "scope": "ONE_XML_METADATA_ONLY_NOT_SCIENTIFIC_VALIDATION", "granule_id": scene.granule_id,
            "metadata_sha256_matches_retained": equal, "range_resume_proven": resume_proven,
            "diagnostics": diagnostics, "response_body_budget": transport.response_budget.receipt(),
            "request_count": transport.request_count, "tiff_or_slc_downloads": 0,
            "scientific_readiness": "NOT_VALIDATED"}
        atomic_json(root / "result.json", result)
        print(json.dumps({"status": result["status"], "report": str(root / "result.json")}))
    except Exception as error:
        atomic_json(root / "result.json", {"status": "FAILED", "error_type": type(error).__name__,
            "credential_mode": transport.credentials.mode,
            "auth_details": error.safe_details() if isinstance(error, AuthenticationRequired) else None,
            "error": "Bounded metadata check failed; inspect local configuration/provider access without sharing secrets",
            "response_body_budget": transport.response_budget.receipt(), "diagnostics": diagnostics,
            "tiff_or_slc_downloads": 0, "scientific_readiness": "NOT_VALIDATED"})
        print(json.dumps({"status": "FAILED", "report": str(root / "result.json"), "error_type": type(error).__name__}))
        raise SystemExit(1) from None
    finally:
        transport.close()
    if result["status"] != "PASSED":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
