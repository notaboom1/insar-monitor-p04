"""Selected Jan-13 S1B two-burst control; own bounded inputs/offline assembly.

Requires explicit task authorization. No whole SLC or full-stack download.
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
from insar_monitor.controlled_pair import assemble_controlled_pair
from insar_monitor.download_config import DownloadSettings
from insar_monitor.multiburst import prepare_multiburst_pair_request
from insar_monitor.provenance import atomic_json
from insar_monitor.sample_equality import compare_assembled_to_burst_sources
from insar_monitor.transfer import _strong_etag


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--authorize-selected-bursts", action="store_true", required=True)
    args = parser.parse_args()
    if not args.authorize_selected_bursts:
        raise RuntimeError("Explicit selected input authorization required")
    root = repo / "work" / ("controlled-third-epoch-20261011-" + uuid4().hex)
    cache = repo / "work/controlled-local2safe-v2-20261010/inputs"
    if os.name == "nt":
        root = Path("\\\\?\\" + str(root.resolve()))
        cache = Path("\\\\?\\" + str(cache.resolve()))
    root.mkdir()
    settings = DownloadSettings(cache_dir=cache, max_transfer_bytes=768*1024**2,
        max_archive_bytes=192*1024**2, max_xml_bytes=16*1024**2,
        max_unpacked_bytes=2*1024**3, max_requests=32, deadline_s=900,
        retries=1, checkpoint_bytes=8*1024**2, reserve_free_bytes=512*1024**2)
    plan = json.loads((repo / "work/kyiv-pilot-2km-january-2021-2burst-subset.json").read_text(encoding="utf-8"))
    pair = prepare_multiburst_pair_request(plan, 0, 0, 2, root / "pair")
    expected = {"S1_185019_IW2_20210113T154525_VV_D6DB-BURST", "S1_185020_IW2_20210113T154528_VV_D6DB-BURST"}
    if set(pair.secondary.granule_ids) != expected:
        raise RuntimeError("Selection differs from authorized two-burst control")
    atomic_json(root / "selection.json", {"scope": "ONE_NEW_TWO_BURST_EPOCH_NOT_FULL_STACK", "reference": pair.reference.granule_ids, "secondary": pair.secondary.granule_ids, "maximum_response_body_bytes": settings.max_transfer_bytes, "maximum_requests": settings.max_requests, "deadline_seconds": settings.deadline_s, "scientific_readiness": "NOT_VALIDATED"})
    transport = BurstAssetDownloader(settings)
    diagnostics = {"tiff_interruption_injected": False, "ranged_tiff_206_observed": False}
    def interrupt_tiff_once(response):
        # Host redirects are already validated by the transport. Auth/XML
        # responses cannot qualify for this selected large TIFF body.
        try:
            length = int(response.headers.get("content-length", "0"))
        except ValueError:
            return
        if length < 100*1024**2 or not _strong_etag(response.headers.get("etag")):
            return
        if response.status_code == 206 and "range" in response.request.headers:
            diagnostics["ranged_tiff_206_observed"] = True
        if diagnostics["tiff_interruption_injected"] or response.status_code != 200:
            return
        original = response.stream
        class InterruptingStream(httpx.SyncByteStream):
            def __iter__(self):
                used = 0
                for block in original:
                    used += len(block)
                    yield block
                    if used >= settings.checkpoint_bytes:
                        diagnostics["tiff_interruption_injected"] = True
                        raise httpx.ReadError("Intentional selected TIFF resume control")
            def close(self):
                original.close()
        response.stream = InterruptingStream()
    transport.client.event_hooks["response"].append(interrupt_tiff_once)
    try:
        result = assemble_controlled_pair(plan, 0, 0, 2, root / "pair", root / "assembly.json",
            sar_python=Path(r"C:\Nick\envs\burst2safe\python.exe"), settings=settings, downloader=transport)
        tree = json.loads((root / "pair/secondary-inputs.json").read_text(encoding="utf-8"))
        by_id = {s["granule_id"]: s for s in plan["burst_products"]}
        paths = []
        resume_offsets = []
        for granule in pair.secondary.granule_ids:
            scene = by_id[granule]
            entry = tree[scene["parent_slc_id"]][scene["subswath"]][scene["polarization"]][str(scene["burst_index"])]
            paths.append(Path(entry["DATA"]))
            receipt = json.loads((paths[-1].parent / "receipt.json").read_text(encoding="utf-8"))
            resume_offsets.append(receipt.get("resumed_from_bytes", 0))
        measurement = list((root / "pair/secondary").glob("*.SAFE/measurement/*.tiff"))
        if len(measurement) != 1:
            raise RuntimeError("Expected one new-epoch SAFE measurement")
        equality = compare_assembled_to_burst_sources(measurement[0], paths)
        atomic_json(root / "sample-equality.json", equality)
        if equality["mismatching_complex_samples"]:
            raise RuntimeError("Assembly changed selected input samples")
        atomic_json(root / "result.json", {"status": "SELECTED_THIRD_EPOCH_STRUCTURALLY_VALIDATED_NOT_INSAR_READY", "scientific_readiness": "NOT_VALIDATED", "diagnostics": diagnostics, "resumed_tiff_offsets": resume_offsets, "live_tiff_resume_proven": diagnostics["tiff_interruption_injected"] and diagnostics["ranged_tiff_206_observed"] and any(v > 0 for v in resume_offsets), "response_body_budget": transport.response_budget.receipt(), "requests": transport.request_count, "complex_samples_compared": equality["complex_samples_compared"], "mismatching_complex_samples": equality["mismatching_complex_samples"], "inputs": result["inputs"], "limitation": "Selected third epoch only; no original parent-SLC equality, full-stack completeness, phase or independent ground accuracy acceptance"})
        print(json.dumps({"status": "SELECTED_THIRD_EPOCH_STRUCTURALLY_VALIDATED_NOT_INSAR_READY", "report": str(root / "result.json")}))
    except Exception as error:
        atomic_json(root / "result.json", {"status": "FAILED", "error_type": type(error).__name__, "diagnostics": diagnostics, "response_body_budget": transport.response_budget.receipt(), "requests": transport.request_count, "partial_cache_and_output_preserved": True, "scientific_readiness": "NOT_VALIDATED"})
        print(json.dumps({"status": "FAILED", "error_type": type(error).__name__, "report": str(root / "result.json")}))
        raise SystemExit(1) from None
    finally:
        transport.close()


if __name__ == "__main__":
    main()
