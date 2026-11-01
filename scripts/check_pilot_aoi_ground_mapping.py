"""Nine interior AOI control locations for read-only image correspondence.

Model-derived locations, not surveyed controls or a complete coverage test.
"""
import json
import sys
from pathlib import Path

import numpy as np
from scipy.optimize import brentq
from shapely.geometry import Point, shape

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / "src"))
from insar_monitor.provenance import atomic_json
from insar_monitor.transfer import file_sha256

base = repo / "work/snap-windows-pair-20261009"
source = base / "audit_cross_epoch_official_eof_20261010.py"
plan_path = repo / "work/kyiv-pilot-2km-january-2021-2burst-subset.json"


def inverse(context, side, model, longitude, latitude, height):
    times, states, label, epoch = context["get_orbit"](side)
    ground = np.asarray(context["transform"].transform(longitude, latitude, height))
    beginning = (model["burst_time"]-epoch).total_seconds()
    def residual(t):
        pv = context["lagrange"](times, states, t)
        return float(np.dot(ground-pv[:3], pv[3:]) / np.linalg.norm(pv[3:]))
    lo, hi = beginning-1, beginning+model["lines_per_burst"]*model["dt"]+1
    if residual(lo)*residual(hi) > 0:
        return None
    t = brentq(residual, lo, hi, xtol=1e-10)
    pv = context["lagrange"](times, states, t)
    col = (np.linalg.norm(ground-pv[:3])-model["range0_m"])/model["range_spacing_m"]
    if not model["range_pixels"][0] <= col <= model["range_pixels"][-1]:
        return None
    correction = np.interp(col, model["range_pixels"], model["time_corrections"])
    row = (t-beginning-correction)/model["dt"]
    if not 0 <= row < model["lines_per_burst"]:
        return None
    return float(row), float(col)


def main(*, geometry_source=None, output_path=None, secondary_burst_indices=(8, 0)):
    selected_source = geometry_source or source
    code = selected_source.read_text(encoding="utf-8")
    context = {"__file__": str(selected_source), "__name__": "retained_geometry_model"}
    exec(compile(code[:code.index("burst_models = {")], str(selected_source), "exec"), context)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    aoi = shape(plan["query"]["aoi"])
    models = {"reference": [context["open_parent_burst"](context["ref_parent"], i) for i in (2, 3)], "secondary": [context["open_parent_burst"](context["sec_parent_a"], secondary_burst_indices[0]), context["open_parent_burst"](context["sec_parent_b"], secondary_burst_indices[1])]}
    low_x, low_y, high_x, high_y = aoi.bounds
    samples = []
    for fy in (.25, .5, .75):
        for fx in (.25, .5, .75):
            lon, lat = low_x+fx*(high_x-low_x), low_y+fy*(high_y-low_y)
            if not aoi.contains(Point(lon, lat)):
                raise ValueError("Selected control location outside AOI")
            _, _, height = context["elevation"](lon, lat)
            found = False
            for index, model in enumerate(models["reference"]):
                reference = inverse(context, "reference", model, lon, lat, height)
                if reference is None:
                    continue
                rr, rc = [round(v) for v in reference]
                if not 0 <= rr < model["lines_per_burst"]:
                    continue
                point = context["solve_ground"]("reference", model, rr, rc)
                if not aoi.contains(Point(point["longitude"], point["latitude"])):
                    raise ValueError("Rounded reference sample ground outside AOI")
                secondary = inverse(context, "secondary", models["secondary"][index], point["longitude"], point["latitude"], point["ellipsoidal_height_m"])
                if secondary is None:
                    continue
                sr, sc = secondary
                samples.append({"overlap_side": "first_burst" if index == 0 else "second_burst", "requested_control_longitude_latitude": [lon, lat], "reference_row": rr, "reference_column": rc, "secondary_row_float": sr, "secondary_column_float": sc, "ground_longitude": point["longitude"], "ground_latitude": point["latitude"], "ground_ellipsoidal_height_m": point["ellipsoidal_height_m"], "row_offset_from_same_index": sr-rr, "column_offset_from_same_index": sc-rc})
                found = True
                break
            if not found:
                raise ValueError("No selected burst pair contains AOI control location")
    output = output_path or repo / "work/pilot-aoi-ground-mapping-20261010.json"
    if output_path is not None and output.exists():
        raise ValueError("New mapping report required")
    atomic_json(output, {"status": "PILOT_AOI_MODEL_GROUND_MAPPING_NOT_VALIDATED_COVERAGE", "point_scope": "REQUESTED_AOI_INTERIOR_CONTROLS", "scientific_readiness": "NOT_VALIDATED", "sample_count": len(samples), "samples": samples, "aoi": plan["query"]["aoi"], "evidence_sha256": {str(p):file_sha256(p) for p in (selected_source, plan_path, Path(__file__))}, "limitations": ["Nine interior control locations only; not complete AOI coverage or surveyed ground truth.", "Reference centres rounded to stored samples; their model ground locations are mapped into the other date.", "Parent metadata support and observed amplitude must be checked separately; no phase or displacement inferred."]})
    print(json.dumps({"status": "PILOT_AOI_MODEL_GROUND_MAPPING_NOT_VALIDATED_COVERAGE", "sample_count": len(samples), "report": str(output)}))


if __name__ == "__main__":
    main()
