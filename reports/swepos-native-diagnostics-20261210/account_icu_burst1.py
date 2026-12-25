from __future__ import annotations
import importlib.util, json, math, sys, time
from datetime import datetime, timezone
from pathlib import Path
import numpy as np

REPO = Path(r"E:\project_insar\workspace\insar_monitor_codex_handoff\insar-monitor-p04")
ENGINE = Path(r"E:\project_insar\SWEPOS_2024_10epochs_20261208\B2S\swepos-short-baseline-20240105-20240117-20261210\native-geometry-unwrap-20261210")
OUT = REPO / "reports" / "swepos-native-diagnostics-20261210"
spec = importlib.util.spec_from_file_location("icu_compare", OUT / "compare_icu_fixed_roi.py")
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)

started = time.monotonic()
burst = ENGINE / "burst_0001"
full_valid = np.load(burst / "full" / "valid.npy", mmap_mode="r", allow_pickle=False).astype(bool)
product_valid = np.load(burst / "products" / "valid.npy", mmap_mode="r", allow_pickle=False).astype(bool)
wrapped = np.load(burst / "products" / "wrapped.npy", mmap_mode="r", allow_pickle=False)
coherence = np.load(burst / "products" / "coherence.npy", mmap_mode="r", allow_pickle=False)
tiled_phase = np.load(burst / "products" / "unwrapped.npy", mmap_mode="r", allow_pickle=False)
tiled_components = np.load(burst / "products" / "connect_component.npy", mmap_mode="r", allow_pickle=False)
phase = np.angle(wrapped).astype(np.float64)
h, w = product_valid.shape
ay, rx = 3, 7
counts = full_valid[:h * ay, :w * rx].reshape(h, ay, w, rx).sum(axis=(1, 3))
geometric = counts >= math.ceil(ay * rx * 0.5)
finite_ifg = np.isfinite(wrapped.real) & np.isfinite(wrapped.imag) & (np.abs(wrapped) > 0)
finite_coherence = np.isfinite(coherence)
finite = finite_ifg & finite_coherence
admitted = product_valid & finite & (coherence >= 0.3)
pre_cut, pre_min, halo_before, halo_after, tiles = mod.tiled_owned_masks(
    phase, coherence, admitted, tile_shape=(1024, 1024), overlap=64)
current = np.isfinite(tiled_phase) & (tiled_components != 0)
masks = {
    "geometric_available": geometric,
    "finite_ifg_and_coherence": finite,
    "product_valid": product_valid,
    "admitted_coherence_ge_0_3": admitted,
    "after_branch_cuts_before_min_component_owned_cores": pre_cut,
    "after_minimum_component_before_seam_assembly_owned_cores": pre_min,
    "current_tiled_final": current,
}
components = {k: mod.spatial_components(m)[0] for k, m in masks.items()}
manifest = json.loads((ENGINE / "manifest.json").read_text(encoding="utf-8"))
diag = manifest["bursts"][1]["products"]["unwrap"]["diagnostics"]
def coverage(mask):
    n = int(mask.sum())
    return {"pixels": n, "fraction_geometric": float(n/max(1, geometric.sum())),
            "fraction_admitted": float(n/max(1, admitted.sum()))}
result = {
    "schema_version": "swepos-icu-burst-stage-accounting/1",
    "created_utc": datetime.now(timezone.utc).isoformat(),
    "pair": "2024-01-05 -> 2024-01-17",
    "burst_index": 1,
    "grid": "native looked reference-radar grid",
    "shape": [h, w],
    "looks": [3, 7],
    "coherence_window": [5, 5],
    "geometric_cell_min_full_pixels": 11,
    "parameters": {"minimum_coherence": 0.3, "minimum_component_pixels": 16,
      "tile_shape": [1024,1024], "overlap": 64, "core_shape": [896,896],
      "num_trees": 7, "max_branch_length": 64, "seed": 0,
      "minimum_overlap_samples": 16, "memory_limit_mb": 1024},
    "counts": {k:int(v.sum()) for k,v in masks.items()},
    "coverage": {k:coverage(v) for k,v in masks.items() if k not in
      {"geometric_available","finite_ifg_and_coherence","product_valid","admitted_coherence_ge_0_3"}},
    "unique_spatial_components_4_connected": components,
    "stage_losses": {
      "admitted_pixels": int(admitted.sum()), "after_branch_cuts": int(pre_cut.sum()),
      "after_minimum_component_before_seams": int(pre_min.sum()), "final_after_seams": int(current.sum()),
      "lost_to_branch_cuts": int(admitted.sum()-pre_cut.sum()),
      "lost_to_minimum_component_size": int(pre_cut.sum()-pre_min.sum()),
      "lost_during_gauge_or_seam_assembly": int(pre_min.sum()-current.sum()),
      "halo_prediction_upper_bound_after_branch_cuts": int((halo_before & ~pre_cut & admitted).sum()),
      "halo_prediction_upper_bound_after_minimum_component": int((halo_after & ~pre_min & admitted).sum()),
      "halo_upper_bound_scope": "mask-only; not a safe fill without gauge-connectivity and phase checks",
      "tile_core_counts_are_unique": True,
      "tile_halo_sum_branch_cut_pixels": int(sum(t["branch_cut_sum_with_halo"] for t in tiles)),
      "unique_owned_core_branch_cut_pixels_min_component_1": int(sum(t["owned_branch_cut_pixels"] for t in tiles)),
      "tile_core_algorithm_residues_with_duplicate_halos": int(sum(t["algorithm_residues"] for t in tiles)),
      "tiles": tiles,
    },
    "production_tiled_diagnostics": diag,
    "limitations": ["ESD correction was not applied.", "No control-point coordinates are used.",
      "Gauge-connected tile component count is not a spatial connected-component count."],
    "scientific_acceptance": False,
    "elapsed_seconds": time.monotonic()-started,
}
(OUT/"icu_burst1_stage_accounting.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
np.savez_compressed(OUT/"icu_burst1_stage_masks.npz", **masks)
print(json.dumps({"shape":[h,w],"counts":result["counts"],"losses":result["stage_losses"]|{"tiles":None},"components":{k:{x:v for x,v in vv.items() if x!="size_percentiles"} for k,vv in components.items()},"output":str(OUT/"icu_burst1_stage_accounting.json"),"elapsed":result["elapsed_seconds"]},indent=2))
