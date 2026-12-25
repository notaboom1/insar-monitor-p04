from __future__ import annotations
import csv, hashlib, json, math, time
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
from pyproj import Geod

REPO = Path(r"E:\project_insar\workspace\insar_monitor_codex_handoff\insar-monitor-p04")
DATA = Path(r"E:\project_insar\SWEPOS_2024_10epochs_20261208")
SOURCE = Path(r"E:\project_insar\workspace\SWEPOS_validation_Codex_2026-12-06_FULL (1)\SWEPOS_validation_Codex_2026-12-06_FULL")
ENGINE = DATA / "B2S" / "swepos-short-baseline-20240105-20240117-20261210" / "native-geometry-unwrap-20261210"
OUT = REPO / "reports" / "swepos-native-diagnostics-20261210"
POINTS = [
    {"point_index": 0, "site": "KRAM", "target_id": "KRAM-CR-0029",
     "csv": SOURCE / "catalog" / "originals" / "calibration_sites_export" / "KRAM-AT_targets.csv",
     "expected_swath": "IW2"},
    {"point_index": 1, "site": "UMEA", "target_id": "UMEA-CR-0013",
     "csv": SOURCE / "catalog" / "originals" / "calibration_sites_export" / "UMEA-AT_targets.csv",
     "expected_swath": "IW1"},
]
GEOD = Geod(ellps="WGS84")
BUFFER_M = 5000.0

def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()

def target_from_csv(meta):
    with meta["csv"].open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    matches = [r for r in rows if r.get("target_id") == meta["target_id"]]
    if len(matches) != 1:
        raise RuntimeError(f"Expected exactly one {meta['target_id']} in {meta['csv']}, got {len(matches)}")
    row = matches[0]
    return {**meta, "latitude_deg": float(row["approx_lat"]), "longitude_deg": float(row["approx_lon"]),
            "source_csv": str(meta["csv"]), "source_csv_sha256": sha256(meta["csv"])}

def inspect_burst(burst_index, point):
    burst = ENGINE / f"burst_{burst_index:04d}"
    full_valid = np.load(burst / "full" / "valid.npy", mmap_mode="r", allow_pickle=False).astype(bool)
    lat = np.load(burst / "products" / "latitude.npy", mmap_mode="r", allow_pickle=False)
    lon = np.load(burst / "products" / "longitude.npy", mmap_mode="r", allow_pickle=False)
    valid = np.load(burst / "products" / "valid.npy", mmap_mode="r", allow_pickle=False).astype(bool)
    coherence = np.load(burst / "products" / "coherence.npy", mmap_mode="r", allow_pickle=False)
    wrapped = np.load(burst / "products" / "wrapped.npy", mmap_mode="r", allow_pickle=False)
    unwrapped = np.load(burst / "products" / "unwrapped.npy", mmap_mode="r", allow_pickle=False)
    components = np.load(burst / "products" / "connect_component.npy", mmap_mode="r", allow_pickle=False)
    h, w = valid.shape
    if any(a.shape != (h, w) for a in (lat, lon, coherence, wrapped, unwrapped, components)):
        raise RuntimeError(f"Looked array shape mismatch in burst {burst_index}")
    ay, rx = 3, 7
    counts = full_valid[:h*ay, :w*rx].reshape(h, ay, w, rx).sum(axis=(1,3))
    geometric = counts >= math.ceil(ay*rx*0.5)
    finite_geo = np.isfinite(lat) & np.isfinite(lon)
    p_lat, p_lon = point["latitude_deg"], point["longitude_deg"]
    # Conservative geodetic bounding box around the 5 km disk before exact ellipsoidal distance.
    lat_pad = BUFFER_M / 110000.0 + 0.001
    lon_pad = BUFFER_M / (110000.0 * max(0.1, math.cos(math.radians(p_lat)))) + 0.001
    candidate = finite_geo & (np.abs(lat-p_lat) <= lat_pad) & (np.abs(lon-p_lon) <= lon_pad)
    rr, cc = np.nonzero(candidate)
    if rr.size:
        _, _, distance = GEOD.inv(np.full(rr.size, p_lon), np.full(rr.size, p_lat),
                                  np.asarray(lon[rr,cc], dtype=np.float64),
                                  np.asarray(lat[rr,cc], dtype=np.float64))
        inside = distance <= BUFFER_M
        rr, cc, distance = rr[inside], cc[inside], distance[inside]
    else:
        distance = np.empty(0, dtype=np.float64)
    # Use a local metric approximation to identify the closest geocoded output center on this burst.
    dlat_m = (lat.astype(np.float64) - p_lat) * 110574.0
    dlon_m = (lon.astype(np.float64) - p_lon) * (111320.0 * math.cos(math.radians(p_lat)))
    approx = dlat_m*dlat_m + dlon_m*dlon_m
    approx[~finite_geo] = np.inf
    flat = int(np.argmin(approx))
    nearest_row, nearest_col = np.unravel_index(flat, (h,w))
    _, _, nearest_distance = GEOD.inv(p_lon,p_lat,float(lon[nearest_row,nearest_col]),float(lat[nearest_row,nearest_col]))
    if rr.size:
        inside_mask = np.zeros((h,w), dtype=bool)
        inside_mask[rr,cc] = True
    else:
        inside_mask = np.zeros((h,w), dtype=bool)
    finite_ifg = np.isfinite(wrapped.real) & np.isfinite(wrapped.imag) & (np.abs(wrapped) > 0)
    finite_coh = np.isfinite(coherence)
    admitted = valid & finite_ifg & finite_coh & (coherence >= 0.3)
    output = np.isfinite(unwrapped) & (components != 0)
    stages = {
        "geocoded_grid_centers": finite_geo & inside_mask,
        "geometric_available": geometric & inside_mask,
        "product_valid": valid & inside_mask,
        "finite_ifg_and_coherence": finite_ifg & finite_coh & inside_mask,
        "admitted_coherence_ge_0_3": admitted & inside_mask,
        "final_unwrapped": output & inside_mask,
    }
    denominator = int(stages["geocoded_grid_centers"].sum())
    return {
        "burst_index": burst_index,
        "burst_id": ENGINE.joinpath("manifest.json").as_posix(),
        "shape": [h,w],
        "nearest_geocoded_pixel": {
            "row": int(nearest_row), "column": int(nearest_col),
            "latitude_deg": float(lat[nearest_row,nearest_col]),
            "longitude_deg": float(lon[nearest_row,nearest_col]),
            "distance_from_target_m": float(nearest_distance),
        },
        "within_5km_geocoded_centers": denominator,
        "counts_within_5km": {k:int(v.sum()) for k,v in stages.items()},
        "fractions_of_geocoded_centers_within_5km": {k:float(v.sum()/denominator) if denominator else None
            for k,v in stages.items() if k != "geocoded_grid_centers"},
        "within_5km_bounds": {
            "row_min": int(rr.min()) if rr.size else None, "row_max": int(rr.max()) if rr.size else None,
            "column_min": int(cc.min()) if cc.size else None, "column_max": int(cc.max()) if cc.size else None,
        },
    }

started = time.monotonic()
manifest = json.loads((ENGINE/"manifest.json").read_text(encoding="utf-8"))
results = []
for point_meta in POINTS:
    point = target_from_csv(point_meta)
    point.pop("csv")
    per_burst = [inspect_burst(i, point) for i in range(len(manifest["bursts"]))]
    results.append({
        "point_index": point["point_index"], "site": point["site"], "target_id": point["target_id"],
        "expected_swath": point["expected_swath"], "latitude_deg": point["latitude_deg"],
        "longitude_deg": point["longitude_deg"], "buffer_radius_m": BUFFER_M,
        "coordinate_source": point["source_csv"], "coordinate_source_sha256": point["source_csv_sha256"],
        "per_burst": per_burst,
    })
report = {
    "schema_version":"swepos-native-control-point-support/1",
    "created_utc":datetime.now(timezone.utc).isoformat(),
    "pair":"2024-01-05 -> 2024-01-17",
    "processor_swath":manifest.get("swath"),
    "processor_polarization":manifest.get("polarization"),
    "geometry_grid":manifest.get("geometry_grid"),
    "buffer_scope":"5 km geodesic radius around the selected catalogued target; pixel centers evaluated on native looked radar geolocation arrays.",
    "distance_model":"WGS84 ellipsoidal inverse geodesic (pyproj.Geod); nearest-center search used a local metric approximation only to select the nearest candidate.",
    "points":results,
    "limitations":[
        "This is raster valid-pixel and unwrap support around the catalogued targets, not a GNSS displacement comparison.",
        "The point catalogue coordinate is target/reference location and is not proof of the installed reflector state on each acquisition.",
        "A point assigned to IW1 is outside the configured IW2 processing scope; its absence is not an IW2 engine failure.",
        "No ESD correction was applied; scientific acceptance remains false."
    ],
    "scientific_acceptance":False,
    "elapsed_seconds":time.monotonic()-started,
}
(OUT/"control_point_support_jan05_jan17.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
print(json.dumps({"elapsed_seconds":report["elapsed_seconds"],"points":[{"site":p["site"],"expected_swath":p["expected_swath"],"per_burst":[{"burst":b["burst_index"],"nearest_m":round(b["nearest_geocoded_pixel"]["distance_from_target_m"],1),"buffer_centers":b["within_5km_geocoded_centers"],"geometric":b["counts_within_5km"]["geometric_available"],"valid":b["counts_within_5km"]["product_valid"],"coh03":b["counts_within_5km"]["admitted_coherence_ge_0_3"],"unwrapped":b["counts_within_5km"]["final_unwrapped"]} for b in p["per_burst"]]} for p in results],"output":str(OUT/"control_point_support_jan05_jan17.json")},indent=2))

