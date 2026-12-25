"""Same-input ICU comparison and unique-pixel accounting for SWEPOS burst 0."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys
import time

import numpy as np


REPO = Path(r"E:\project_insar\workspace\insar_monitor_codex_handoff\insar-monitor-p04")
ENGINE = Path(r"E:\project_insar\SWEPOS_2024_10epochs_20261208\B2S\swepos-short-baseline-20240105-20240117-20261210\native-geometry-unwrap-20261210")
OUT = REPO / "reports" / "swepos-native-diagnostics-20261210"


def spatial_components(mask):
    from scipy.ndimage import label
    labels, count = label(mask, structure=np.array([[0, 1, 0], [1, 1, 1], [0, 1, 0]], dtype=np.uint8))
    sizes = np.bincount(labels.ravel())[1:]
    if not sizes.size:
        return {"count": 0, "largest": 0, "size_percentiles": {}}, labels
    q = np.quantile(sizes, [0.5, 0.9, 0.95, 0.99])
    return {
        "count": int(count),
        "largest": int(sizes.max()),
        "size_percentiles": {"p50": float(q[0]), "p90": float(q[1]), "p95": float(q[2]), "p99": float(q[3])},
        "size_sum": int(sizes.sum()),
    }, labels


def stats_of(values, mask):
    a = np.asarray(values, dtype=np.float64)
    selected = a[np.asarray(mask, dtype=bool) & np.isfinite(a)]
    if not selected.size:
        return {"count": 0}
    q = np.quantile(selected, [0.5, 0.95, 0.99])
    return {"count": int(selected.size), "median": float(q[0]), "p95": float(q[1]),
            "p99": float(q[2]), "maximum": float(selected.max()), "minimum": float(selected.min())}


def gauge_compare(a_phase, a_comp, b_phase, b_comp, common):
    """Align each common engine-component pair by its nearest integer-cycle gauge."""
    pairs = np.stack((a_comp[common], b_comp[common]), axis=1)
    unique, inverse, counts = np.unique(pairs, axis=0, return_inverse=True, return_counts=True)
    selected = np.flatnonzero(common)
    delta = (a_phase.ravel()[selected] - b_phase.ravel()[selected]).astype(np.float64)
    corrected = np.empty(delta.shape, dtype=np.float64)
    gauges = []
    for i, pair in enumerate(unique):
        take = inverse == i
        cycles = delta[take] / (2.0 * np.pi)
        offset = int(np.rint(np.median(cycles)))
        corrected[take] = delta[take] - offset * (2.0 * np.pi)
        if counts[i] >= 16:
            gauges.append({"a_component": int(pair[0]), "b_component": int(pair[1]),
                           "pixels": int(counts[i]), "integer_cycle_offset": offset})
    absolute = np.abs(corrected)
    q = np.quantile(absolute, [0.5, 0.95, 0.99]) if absolute.size else [None] * 3
    return {
        "common_pixels": int(common.sum()),
        "component_pairs": int(len(unique)),
        "component_pairs_ge_16_pixels": int(len(gauges)),
        "integer_gauge_histogram": {str(int(k)): int(v) for k, v in zip(*np.unique([g["integer_cycle_offset"] for g in gauges], return_counts=True))},
        "gauge_offsets_ge_16_pixels": gauges,
        "residual_after_pairwise_integer_gauge_rad": {
            "median_abs": float(q[0]), "p95_abs": float(q[1]), "p99_abs": float(q[2]),
            "maximum_abs": float(absolute.max()) if absolute.size else None,
        },
    }


def tiled_owned_masks(phase, coherence, valid, *, tile_shape, overlap, keep_halo=False):
    """Run the same native calls on ownership extents, retaining one core copy."""
    from isce2_s1.icu import icu_unwrap
    h, w = phase.shape
    core_shape = (tile_shape[0] - 2 * overlap, tile_shape[1] - 2 * overlap)
    rows, cols = math.ceil(h / core_shape[0]), math.ceil(w / core_shape[1])
    after_cuts = np.zeros((h, w), dtype=bool)
    after_minimum = np.zeros((h, w), dtype=bool)
    halo_supported_before_minimum = np.zeros((h, w), dtype=bool)
    halo_supported_after_minimum = np.zeros((h, w), dtype=bool)
    tile_stats = []
    options = dict(minimum_coherence=0.3, num_trees=7, max_branch_length=64,
                   pixel_spacing_ratio=1.0, seed=0, max_pixels=4_000_000,
                   memory_limit_mb=1024)
    for row in range(rows):
        for col in range(cols):
            y0, x0 = row * core_shape[0], col * core_shape[1]
            y1, x1 = min(h, y0 + core_shape[0]), min(w, x0 + core_shape[1])
            ey0, ey1 = max(0, y0 - overlap), min(h, y1 + overlap)
            ex0, ex1 = max(0, x0 - overlap), min(w, x1 + overlap)
            sl = np.s_[ey0:ey1, ex0:ex1]
            local_stats = {"index": len(tile_stats), "core": [y0, y1, x0, x1],
                           "extent": [ey0, ey1, ex0, ex1]}
            results = []
            for minimum_component in (1, 16):
                result = icu_unwrap(phase[sl], coherence[sl], valid=valid[sl],
                    minimum_component_pixels=minimum_component, **options)
                results.append(result)
                core = np.s_[y0 - ey0:y1 - ey0, x0 - ex0:x1 - ex0]
                owned = np.isfinite(result.phase[core]) & (result.components[core] != 0)
                if minimum_component == 1:
                    after_cuts[y0:y1, x0:x1] = owned
                    hmask = np.isfinite(result.phase) & (result.components != 0)
                    outside_core = np.ones(hmask.shape, dtype=bool)
                    outside_core[core] = False
                    halo_supported_before_minimum[ey0:ey1, ex0:ex1] |= hmask & outside_core
                    local_stats["owned_after_cuts"] = int(owned.sum())
                    local_stats["owned_branch_cut_pixels"] = int(np.count_nonzero(result.branch_cuts[core]))
                    local_stats["algorithm_residues"] = int(result.diagnostics.get("algorithm_residue_count", 0))
                    local_stats["branch_cut_sum_with_halo"] = int(result.diagnostics.get("branch_cut_pixels", 0))
                else:
                    after_minimum[y0:y1, x0:x1] = owned
                    hmask = np.isfinite(result.phase) & (result.components != 0)
                    outside_core = np.ones(hmask.shape, dtype=bool)
                    outside_core[core] = False
                    halo_supported_after_minimum[ey0:ey1, ex0:ex1] |= hmask & outside_core
                    local_stats["owned_after_minimum_component"] = int(owned.sum())
                    local_stats["component_count_after_minimum"] = int(result.component_count)
                if hasattr(result, "close"):
                    result.close()
            tile_stats.append(local_stats)
    return after_cuts, after_minimum, halo_supported_before_minimum, halo_supported_after_minimum, tile_stats


def main():
    sys.path.insert(0, str(REPO / "src"))
    from isce2_s1._native import backend_info
    from isce2_s1.icu import icu_backend_info, icu_unwrap
    from isce2_s1.icu_tiled import icu_unwrap_tiled

    started = time.monotonic()
    burst = ENGINE / "burst_0000"
    full_valid = np.load(burst / "full" / "valid.npy", mmap_mode="r", allow_pickle=False).astype(bool)
    product_valid = np.load(burst / "products" / "valid.npy", mmap_mode="r", allow_pickle=False).astype(bool)
    wrapped = np.load(burst / "products" / "wrapped.npy", mmap_mode="r", allow_pickle=False)
    coherence = np.load(burst / "products" / "coherence.npy", mmap_mode="r", allow_pickle=False)
    tiled_phase = np.load(burst / "products" / "unwrapped.npy", mmap_mode="r", allow_pickle=False)
    tiled_components = np.load(burst / "products" / "connect_component.npy", mmap_mode="r", allow_pickle=False)
    tiled_cuts = np.load(burst / "products" / "branch_cuts.npy", mmap_mode="r", allow_pickle=False).astype(bool)
    phase = np.angle(wrapped).astype(np.float64)
    h, w = product_valid.shape
    ay, rx = 3, 7
    counts = full_valid[:h * ay, :w * rx].reshape(h, ay, w, rx).sum(axis=(1, 3))
    geometric = counts >= math.ceil(ay * rx * 0.5)
    finite_ifg = np.isfinite(wrapped.real) & np.isfinite(wrapped.imag) & (np.abs(wrapped) > 0)
    finite_coherence = np.isfinite(coherence)
    finite_ifg_coherence = finite_ifg & finite_coherence
    admitted = product_valid & finite_ifg_coherence & (coherence >= 0.3)
    tiled_mask = np.isfinite(tiled_phase) & (tiled_components != 0)
    pre_cut, pre_minimum, halo_before_minimum, halo_after_minimum, tile_stats = tiled_owned_masks(
        phase, coherence, admitted, tile_shape=(1024, 1024), overlap=64,
    )

    # Independent monolithic call on precisely the same looked arrays and mask.
    mono = icu_unwrap(phase, coherence, valid=product_valid,
        minimum_coherence=0.3, minimum_component_pixels=16, num_trees=7,
        max_branch_length=64, pixel_spacing_ratio=1.0, seed=0,
        max_pixels=4_000_000, memory_limit_mb=1024)
    mono_phase = np.asarray(mono.phase)
    mono_comp = np.asarray(mono.components)
    mono_mask = np.isfinite(mono_phase) & (mono_comp != 0)

    alt_dir = OUT / "icu_alternative_tile_512x768_overlap32_rerun3"
    alt = icu_unwrap_tiled(phase, coherence, alt_dir, valid=product_valid,
        minimum_coherence=0.3, tile_shape=(512, 768), overlap=32,
        minimum_overlap_samples=16, minimum_component_pixels=16,
        num_trees=7, max_branch_length=64, pixel_spacing_ratio=1.0,
        seed=0, max_pixels=4_000_000, memory_limit_mb=1024)
    alt_phase = np.asarray(alt.phase)
    alt_comp = np.asarray(alt.components)
    alt_mask = np.isfinite(alt_phase) & (alt_comp != 0)
    run_manifest = json.loads((ENGINE / "manifest.json").read_text(encoding="utf-8"))
    burst_record = run_manifest["bursts"][0]
    current_tiled_diagnostics = burst_record["products"]["unwrap"]["diagnostics"]

    def coverage(mask):
        return {"pixels": int(mask.sum()), "fraction_geometric": float(mask.sum() / max(1, geometric.sum())),
                "fraction_admitted": float(mask.sum() / max(1, admitted.sum()))}

    masks = {
        "geometric_available": geometric,
        "finite_ifg_and_coherence": finite_ifg_coherence,
        "product_valid": product_valid,
        "admitted_coherence_ge_0_3": admitted,
        "after_branch_cuts_before_min_component_owned_cores": pre_cut,
        "after_minimum_component_before_seam_assembly_owned_cores": pre_minimum,
        "current_tiled_final": tiled_mask,
        "monolithic_final": mono_mask,
        "alternative_tiled_final": alt_mask,
    }
    components = {}
    for key, mask in masks.items():
        components[key], _ = spatial_components(mask)
    results = {
        "schema_version": "swepos-icu-fixed-roi-comparison/1",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "pair": "2024-01-05 -> 2024-01-17",
        "roi": {"burst_index": 0, "grid": "native looked reference-radar grid",
                "shape": list(product_valid.shape), "looks": [3, 7],
                "phase": "angle(native wrapped ref*conj(sec), flattened once)",
                "coherence_window": [5, 5], "valid_mask": "unchanged product_valid"},
        "provenance": {
            "engine_products": str(ENGINE), "backend": backend_info(),
            "icu_backend": icu_backend_info(),
            "parameters": {"minimum_coherence": 0.3, "minimum_component_pixels": 16,
                           "num_trees": 7, "max_branch_length": 64,
                           "pixel_spacing_ratio": 1.0, "seed": 0,
                           "monolithic_max_pixels": 4_000_000, "memory_limit_mb": 1024},
            "current_tiled": {"tile_shape": [1024, 1024], "overlap": 64,
                              "core_shape": [896, 896], "components_are": "gauge-connected tile nodes"},
            "alternative_tiled": {"tile_shape": [512, 768], "overlap": 32,
                                  "core_shape": [448, 704], "components_are": "gauge-connected tile nodes"},
        },
        "stage_accounting": {
            "geometric_cell_min_full_pixels": 11,
            "counts": {key: int(mask.sum()) for key, mask in masks.items()},
            "coverage": {key: coverage(mask) for key, mask in masks.items()
                         if key not in {"geometric_available", "finite_ifg_and_coherence",
                                        "product_valid", "admitted_coherence_ge_0_3"}},
            "unique_spatial_components_4_connected": components,
            "current_tiled_stage_losses": {
                "admitted_pixels": int(admitted.sum()),
                "after_branch_cuts_before_component_minimum": int(pre_cut.sum()),
                "after_minimum_component_before_seams": int(pre_minimum.sum()),
                "final_after_seam_checks": int(tiled_mask.sum()),
                "lost_to_branch_cuts": int(admitted.sum() - pre_cut.sum()),
                "lost_to_minimum_component_size": int(pre_cut.sum() - pre_minimum.sum()),
                "lost_during_gauge_or_seam_assembly": int(pre_minimum.sum() - tiled_mask.sum()),
                "halo_prediction_upper_bound_after_branch_cuts": int((halo_before_minimum & ~pre_cut & admitted).sum()),
                "halo_prediction_upper_bound_after_minimum_component": int((halo_after_minimum & ~pre_minimum & admitted).sum()),
                "halo_upper_bound_scope": "mask-only; not a safe fill because neighboring component gauge connectivity and phase precision are not checked here",
                "tile_core_counts_are_unique": True,
                "tile_halo_sum_branch_cut_pixels": int(sum(x["branch_cut_sum_with_halo"] for x in tile_stats)),
                "unique_owned_core_branch_cut_pixels_min_component_1": int(sum(x["owned_branch_cut_pixels"] for x in tile_stats)),
                "tile_core_algorithm_residues_with_duplicate_halos": int(sum(x["algorithm_residues"] for x in tile_stats)),
                "tiles": tile_stats,
            },
        },
        "processor_comparison": {
            "current_tiled": {"coverage": coverage(tiled_mask), "diagnostics": current_tiled_diagnostics},
            "monolithic": {"coverage": coverage(mono_mask), "component_count": int(mono.component_count),
                           "residue_count": int(mono.residue_count), "diagnostics": mono.diagnostics},
            "alternative_tiled": {"coverage": coverage(alt_mask), "diagnostics": alt.diagnostics},
            "gauge_aligned_phase_differences": {
                "monolithic_vs_current_tiled": gauge_compare(mono_phase, mono_comp, tiled_phase, tiled_components, mono_mask & tiled_mask),
                "monolithic_vs_alternative_tiled": gauge_compare(mono_phase, mono_comp, alt_phase, alt_comp, mono_mask & alt_mask),
                "current_vs_alternative_tiled": gauge_compare(tiled_phase, tiled_components, alt_phase, alt_comp, tiled_mask & alt_mask),
            },
        },
        "limitations": [
            "This is a fixed-burst looked ROI comparison; no ESD correction was applied.",
            "Integer gauges are aligned only between matching component-label pairs; the gauge itself remains unvalidated.",
            "SNAP comparison is reported separately.",
            "No control-point coordinates are consumed in this script; point coverage needs the original coordinates.",
        ],
        "scientific_acceptance": False,
        "elapsed_seconds": time.monotonic() - started,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "icu_fixed_roi_comparison.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    np.savez_compressed(OUT / "icu_fixed_roi_arrays.npz",
        admitted=admitted, geometric=geometric, after_cuts=pre_cut,
        after_minimum=pre_minimum, current_tiled=tiled_mask,
        monolithic=mono_mask, alternative_tiled=alt_mask,
        monolithic_phase=mono_phase.astype(np.float32),
        current_phase=np.asarray(tiled_phase).astype(np.float32),
        alternative_phase=alt_phase.astype(np.float32))
    print(json.dumps({
        "elapsed_seconds": results["elapsed_seconds"],
        "admitted": int(admitted.sum()), "after_cuts": int(pre_cut.sum()),
        "after_minimum": int(pre_minimum.sum()), "current_final": int(tiled_mask.sum()),
        "monolithic": int(mono_mask.sum()), "alternative": int(alt_mask.sum()),
        "output": str(OUT / "icu_fixed_roi_comparison.json"),
    }, indent=2))


if __name__ == "__main__":
    main()
