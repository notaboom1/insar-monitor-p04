"""Aggregate final zero-preserving amplitude diagnostics without acceptance."""
import json
import sys
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / "src"))
from insar_monitor.provenance import atomic_json
from insar_monitor.transfer import file_sha256

names = {
    "pilot_aoi_33x65": "observed-amplitude-correspondence-77ecde77193142919993075a73c55f34.json",
    "pilot_aoi_49x97": "observed-amplitude-correspondence-67e66bb89a1445b7a8c14b91c7cfbcd2.json",
    "diagnostic_overlap_33x65": "observed-amplitude-correspondence-7903b54900a94f9abdf369de42293815.json",
}
summary = {}
evidence = {}
for label, name in names.items():
    path = repo / "work" / name
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["scientific_readiness"] != "NOT_VALIDATED":
        raise ValueError("Unexpected scientific acceptance in diagnostic evidence")
    source = repo / "src/insar_monitor/amplitude_diagnostics.py"
    if data["evidence_sha256"].get(str(source)) != file_sha256(source):
        raise ValueError("Amplitude implementation differs from evidence")
    rows = [s for s in data["samples"] if "best_ncc" in s]
    summary[label] = {k:data[k] for k in ("point_scope", "sample_count", "searchable_windows", "boundary_peak_windows", "median_residual_rows_columns", "reverse_searches", "reverse_peaks_returning_to_original_integer_centre", "same_support_control_comparison")}
    summary[label]["maximum_integer_residual_rows_columns"] = [max(abs(r[k]) for r in rows) for k in ("best_residual_rows", "best_residual_columns")]
    summary[label]["zero_residual_peak_count"] = sum((r["best_residual_rows"], r["best_residual_columns"]) == (0, 0) for r in rows)
    if data["within_epoch_amplitude_overlap"]:
        summary[label]["within_epoch_searches"] = {}
        for side in ("reference", "secondary"):
            selected = [r for r in data["within_epoch_amplitude_overlap"] if r["epoch"] == side and "best_ncc" in r]
            summary[label]["within_epoch_searches"][side] = {"windows": len(selected), "zero_residual_peaks": sum((r["best_residual_rows"], r["best_residual_columns"]) == (0, 0) for r in selected), "maximum_absolute_residual_rows_columns": [max(abs(r[k]) for r in selected) for k in ("best_residual_rows", "best_residual_columns")]}
    evidence[name] = file_sha256(path)
atomic_json(repo / "work/p11-observed-amplitude-summary-final-20261011.json", {"status": "SPARSE_OBSERVED_AMPLITUDE_DIAGNOSTICS_NOT_SCIENTIFIC_ACCEPTANCE", "scientific_readiness": "NOT_VALIDATED", "checks": summary, "evidence_sha256": evidence, "test_evidence": {"status": "NOT_PROVIDED", "reason": "No immutable test receipt bound to this source snapshot was supplied."}, "limitations": ["No independent geolocation accuracy or subpixel TOPS phase criterion is accepted.", "Window counts are diagnostic and overlapping; they are not an AOI coverage fraction.", "Within-epoch cross-burst matches are weaker and have varying residuals; continuity and phase gates remain open.", "Early nonzero-only amplitude reports are preserved but superseded by the final annotation-mask reports listed here."]})
print(json.dumps(summary))
