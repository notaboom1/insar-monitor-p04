"""Map retained model-derived reference ground points into secondary radar.

Sparse geometric diagnostic only: no observed registration or phase acceptance.
"""
import hashlib
import json
from pathlib import Path

import numpy as np
from scipy.optimize import brentq

repo = Path(__file__).resolve().parents[1]
base = repo / "work/snap-windows-pair-20261009"
source = base / "audit_cross_epoch_official_eof_20261010.py"
report_path = base / "cross-epoch-official-eof-20261010.json"
output = repo / "work/common-ground-radar-mapping-v2-20261010.json"


def main():
    code = source.read_text(encoding="utf-8")
    # Reuse the retained diagnostic model without running its report-writing
    # section. The original inputs, report and rasters remain unchanged.
    context = {"__file__": str(source), "__name__": "retained_geometry_model"}
    exec(compile(code[:code.index("burst_models = {")], str(source), "exec"), context)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    models = [context["open_parent_burst"](context["sec_parent_a"], 8), context["open_parent_burst"](context["sec_parent_b"], 0)]
    times, states, label, epoch = context["get_orbit"]("secondary")
    rows = []
    for sample in report["samples"]:
        index = 0 if sample["overlap_side"] == "first_burst" else 1
        model = models[index]
        point = sample["reference"]
        ground = np.asarray(context["transform"].transform(point["longitude"], point["latitude"], point["ellipsoidal_height_m"]))
        beginning = (model["burst_time"] - epoch).total_seconds()
        def doppler(t):
            pv = context["lagrange"](times, states, t)
            return float(np.dot(ground - pv[:3], pv[3:]) / np.linalg.norm(pv[3:]))
        lo = beginning - 1
        hi = beginning + model["lines_per_burst"] * model["dt"] + 1
        if doppler(lo) * doppler(hi) > 0:
            raise ValueError("Common ground zero-Doppler root outside selected burst interval")
        t = brentq(doppler, lo, hi, xtol=1e-10)
        pv = context["lagrange"](times, states, t)
        slant = float(np.linalg.norm(ground - pv[:3]))
        col = (slant - model["range0_m"]) / model["range_spacing_m"]
        if not model["range_pixels"][0] <= col <= model["range_pixels"][-1]:
            raise ValueError("Mapped range would extrapolate annotation correction")
        correction = float(np.interp(col, model["range_pixels"], model["time_corrections"]))
        row = (t - beginning - correction) / model["dt"]
        # Numerical forward/inverse closure is distinct from physical accuracy.
        if 0 <= row < model["lines_per_burst"]:
            forward = context["solve_ground"]("secondary", model, row, col)
            _, _, distance = context["geod"].inv(point["longitude"], point["latitude"], forward["longitude"], forward["latitude"])
            roundtrip = abs(float(distance))
        else:
            roundtrip = None
        wrapper = context["_xml"](model["path"], 16*1024**2)
        product = next(n for n in wrapper.iter() if context["local"](n.tag) == "product" and n.attrib.get("source_filename") == model["product"])
        content = context["child"](product, "content")
        bursts = context["at"](content, "swathTiming/burstList")
        burst = list(bursts)[model["burst_index"]]
        first = [int(x) for x in context["value"](burst, "firstValidSample").split()]
        last = [int(x) for x in context["value"](burst, "lastValidSample").split()]
        neighbors = sorted({int(np.floor(row)), int(np.ceil(row))})
        valid = all(0 <= r < len(first) and first[r] >= 0 and first[r] <= np.floor(col) and np.ceil(col) <= last[r] for r in neighbors)
        rows.append({"overlap_side": sample["overlap_side"], "reference_row": sample["reference_local_row"], "reference_column": sample["range_column"], "secondary_row_float": row, "secondary_column_float": col, "row_offset_from_same_index": row - sample["reference_local_row"], "column_offset_from_same_index": col - sample["range_column"], "secondary_neighbor_samples_valid": bool(valid), "forward_inverse_horizontal_closure_m": roundtrip, "zero_doppler_distance_residual_m": abs(doppler(t)), "ground_longitude": point["longitude"], "ground_latitude": point["latitude"], "ground_ellipsoidal_height_m": point["ellipsoidal_height_m"]})
    result = {"status": "COMMON_MODEL_GROUND_RADAR_MAPPING_NOT_OBSERVED_REGISTRATION", "scientific_readiness": "NOT_VALIDATED", "sample_count": len(rows), "secondary_valid_neighbor_count": sum(x["secondary_neighbor_samples_valid"] for x in rows), "secondary_orbit": label, "median_row_offset": float(np.median([x["row_offset_from_same_index"] for x in rows])), "median_column_offset": float(np.median([x["column_offset_from_same_index"] for x in rows])), "maximum_zero_doppler_residual_m": max(x["zero_doppler_distance_residual_m"] for x in rows), "samples": rows, "evidence_sha256": {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in (source, report_path, Path(__file__))}, "limitations": ["Reference ground points are model-derived, not surveyed control points.", "Same terrain and annotation timing assumptions as retained EOF diagnostic; no independent accuracy acceptance.", "Sparse 30-point mapping only; no interpolation of complex signal, observed feature matching, phase comparison or full AOI coverage.", "Fractional radar-index differences describe acquisition grids, not displacement."]}
    result["maximum_forward_inverse_horizontal_closure_m"] = max(x["forward_inverse_horizontal_closure_m"] for x in rows if x["forward_inverse_horizontal_closure_m"] is not None)
    context["atomic_json"](output, result)
    print(json.dumps({k: v for k, v in result.items() if k not in ("samples", "evidence_sha256", "limitations")}))


if __name__ == "__main__":
    main()
