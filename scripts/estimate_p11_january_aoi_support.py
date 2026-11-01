"""Estimate sampled AOI annotation support for all locally assembled January epochs."""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from insar_monitor.download_config import DownloadSettings
from insar_monitor.provenance import atomic_json
from insar_monitor.safe_support import _annotation_support, _sample_aoi
from insar_monitor.safe_validation import _xml
from insar_monitor.transfer import file_sha256

PLAN = REPO / "work/kyiv-pilot-2km-january-2021-2burst-subset.json"
SAFE_ROOT = REPO / "work/p11-january-epoch-safes-20261012-rerun3"
REPORT = REPO / "work/p11-aoi-support-5m-all-january-20261012.json"
SPACING_M = 5.0


def main() -> int:
    if REPORT.exists():
        raise RuntimeError("Fresh evidence report required; existing evidence is preserved")
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    samples, projector, sampling = _sample_aoi(plan["query"]["aoi"], SPACING_M)
    settings = DownloadSettings(max_requests=1, max_transfer_bytes=1024,
                                max_xml_bytes=32 * 1024**2, reserve_free_bytes=0)
    epoch_masks = {}
    entries = []
    safe_root = Path("\\\\?\\" + str(SAFE_ROOT.resolve())) if os.name == "nt" else SAFE_ROOT
    for safe in sorted(safe_root.glob("*/*.SAFE")):
        annotations = list((safe / "annotation").glob("*.xml"))
        if len(annotations) != 1:
            raise RuntimeError(f"{safe.name}: expected one multi-burst annotation")
        annotation = annotations[0]
        report, mask = _annotation_support(_xml(annotation, settings.max_xml_bytes), samples, projector)
        epoch_masks[safe.name] = mask
        entries.append({"safe_name": safe.name, "annotation_sha256": file_sha256(annotation),
                        "valid_support": report})
    if len(entries) != 11:
        raise RuntimeError(f"Expected eleven epoch SAFEs, found {len(entries)}")
    baseline = epoch_masks[entries[0]["safe_name"]]
    for entry in entries:
        common = baseline & epoch_masks[entry["safe_name"]]
        entry["common_with_baseline"] = {"valid_centres": int(common.sum()),
                                         "sample_fraction": float(common.mean())}
    result = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "ALL_JANUARY_EPOCHS_ANNOTATION_AOI_SUPPORT_ESTIMATED",
        "scientific_readiness": "NOT_VALIDATED",
        "inputs": {"plan_sha256": file_sha256(PLAN), "baseline_safe": entries[0]["safe_name"],
                   "safe_count": len(entries)},
        "sampling": sampling,
        "epochs": entries,
        "execution_boundary": {"annotation_xml_files_read": len(entries), "measurement_tiffs_opened": False,
                               "sar_pixel_samples_read": 0, "network_requests": 0,
                               "full_stack_executed": False},
        "limitations": ["Five-metre regular-grid sampling is an annotation-geolocation estimate, not exact area coverage.",
                        "Sparse tie-point interpolation, terrain effects, and valid-sample projection accuracy are not independently validated.",
                        "No measurement samples, cross-epoch registration, phase, ESD or deformation were evaluated."],
    }
    atomic_json(REPORT, result)
    print(json.dumps({"status": result["status"], "epochs": len(entries),
                      "sampled_centres": sampling["sampled_aoi_centres"],
                      "baseline_common_min_fraction": min(x["common_with_baseline"]["sample_fraction"] for x in entries),
                      "report": str(REPORT)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
