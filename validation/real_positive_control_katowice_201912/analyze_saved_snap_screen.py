"""Analyze a saved Katowice SNAP overlap screen without rerunning SNAP.

The bounded MAX_REAL candidate is reported independently from physical-k
ambiguity qualification. Concentration-maximizing offsets are diagnostics only.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
from pathlib import Path

import numpy as np


REPO = Path(__file__).resolve().parents[2]
SAFE_PARSER = REPO / "src/isce2_s1/safe.py"
RANGE_MODEL = REPO / "src/isce2_s1/models.py"
HELPER_PATH = (REPO / "validation/p0820_aug2024_esd_replay/diagnostics/"
               "known_shift_native_20261212/replay/bounded_phase_screen.py")
SPEC = importlib.util.spec_from_file_location("bounded_phase_screen", HELPER_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"Cannot import screen helper: {HELPER_PATH}")
HELPER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HELPER)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def concentration_argmax(phase: np.ndarray, weights: np.ndarray,
                         sensitivity: np.ndarray, half_width: float) -> dict:
    """Find max resultant magnitude separately; it is not a shift estimator."""
    weights = np.asarray(weights, dtype=np.float64)
    phase = np.asarray(phase, dtype=np.float64)
    sensitivity = np.asarray(sensitivity, dtype=np.float64)
    weights = weights / float(np.max(weights))
    total = float(np.sum(weights, dtype=np.float64))

    def score(shift: float) -> float:
        z = np.sum(weights * np.exp(1j * (phase + sensitivity * shift)),
                   dtype=np.complex128) / total
        return float(abs(z))

    grid = np.linspace(-half_width, half_width, 65)
    values = np.array([score(float(x)) for x in grid])
    best = int(np.argmax(values))
    left = float(grid[max(0, best - 1)])
    right = float(grid[min(len(grid) - 1, best + 1)])
    ratio = (math.sqrt(5.0) - 1.0) / 2.0
    x1 = right - ratio * (right - left)
    x2 = left + ratio * (right - left)
    f1, f2 = score(x1), score(x2)
    for _ in range(40):
        if f1 > f2:
            right, x2, f2 = x2, x1, f1
            x1 = right - ratio * (right - left)
            f1 = score(x1)
        else:
            left, x1, f1 = x1, x2, f2
            x2 = left + ratio * (right - left)
            f2 = score(x2)
    candidate = 0.5 * (left + right)
    return {
        "argmax_px_not_a_shift_estimate": float(candidate),
        "resultant_at_argmax": score(candidate),
        "grid_resultant_range": [float(values.min()), float(values.max())],
        "objective_flat_to_1e-6": bool(float(values.max() - values.min()) <= 1e-6),
    }


def summarize_candidate(phase, weights, sensitivity, half_width, *,
                        minimum_samples, minimum_resultant, boundary_margin):
    active = (np.asarray(weights) > 0) & np.isfinite(phase) & np.isfinite(sensitivity)
    p = np.asarray(phase, dtype=np.float64)[active]
    w = np.asarray(weights, dtype=np.float64)[active]
    k = np.asarray(sensitivity, dtype=np.float64)[active]
    fit = HELPER.fit_bounded_phase_offset(
        p, w, k, half_width, minimum_samples=minimum_samples,
        minimum_resultant=minimum_resultant, boundary_margin_px=boundary_margin,
    )
    result = {
        "fit_status": fit.get("status"),
        "rejection_code": fit.get("error_code"),
        "eligible_samples": int(p.size),
        "bounded_max_real_candidate_px": fit.get("correction_px"),
        "resultant_at_max_real_candidate": fit.get("resultant_at_correction"),
        "score_max_real": fit.get("score_max_real"),
        "ambiguity_limit_px": fit.get("ambiguity_limit_px"),
        "physical_k_ambiguity_pass": fit.get("physical_k_ambiguity_pass"),
        "candidate_is_diagnostic_only": fit.get("numerical_candidate_only", False),
        "distance_to_prior_edge_px": fit.get("boundary_margin_px"),
    }
    if p.size:
        result["concentration_diagnostic"] = concentration_argmax(
            p, w, k, half_width)
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--inputs", required=True, type=Path)
    parser.add_argument("--base-report", required=True, type=Path)
    parser.add_argument("--source-validity", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    inputs_path = args.inputs.resolve()
    base_path = args.base_report.resolve()
    source_path = args.source_validity.resolve()
    base = json.loads(base_path.read_text(encoding="utf-8"))
    source = json.loads(source_path.read_text(encoding="utf-8"))
    half_width = float(base["bounded_max_real_screen"]["prior_half_width_px"])
    boundary = float(base["bounded_max_real_screen"]["boundary_margin_px"])
    min_samples = int(base["bounded_max_real_screen"]["minimum_samples"])
    min_resultant = float(base["bounded_max_real_screen"]["minimum_resultant"])

    with np.load(inputs_path, allow_pickle=False) as arrays:
        phase = arrays["phase"].astype(np.float64)
        weights = arrays["effective_weights"].astype(np.float64)
        sensitivity = arrays["k_eps"].astype(np.float64)
        active_mask = arrays["esd_active_mask"].astype(bool) & (weights > 0)
        edges = arrays["block_edges"].astype(int)
        if phase.shape != weights.shape or phase.shape != sensitivity.shape:
            raise RuntimeError("Saved phase, weights and k do not share the fixed ROI grid")

        global_result = summarize_candidate(
            phase[active_mask], weights[active_mask], sensitivity[active_mask],
            half_width, minimum_samples=min_samples,
            minimum_resultant=min_resultant, boundary_margin=boundary,
        )
        # Preserve the preregistered 10-block partition from the saved screen.
        if len(edges) != 11:
            raise RuntimeError(f"Expected ten saved blocks, got {len(edges) - 1}")
        block_results = []
        for index, (x0, x1) in enumerate(zip(edges[:-1], edges[1:])):
            block_mask = active_mask[:, x0 - edges[0]:x1 - edges[0]]
            block = summarize_candidate(
                phase[:, x0 - edges[0]:x1 - edges[0]][block_mask],
                weights[:, x0 - edges[0]:x1 - edges[0]][block_mask],
                sensitivity[:, x0 - edges[0]:x1 - edges[0]][block_mask],
                half_width, minimum_samples=1000,
                minimum_resultant=min_resultant, boundary_margin=boundary,
            )
            block["index_zero_based"] = index
            block["range_samples_half_open"] = [int(x0), int(x1)]
            block_results.append(block)

        # Descriptive spatial repeatability only; tiles are not independent
        # observations and do not form a calibrated confidence interval.
        tile_shifts, tile_counts = [], []
        tile_height, tile_width = 25, 242
        for y0 in range(0, phase.shape[0], tile_height):
            for x0 in range(0, phase.shape[1], tile_width):
                y1 = min(y0 + tile_height, phase.shape[0])
                x1 = min(x0 + tile_width, phase.shape[1])
                tile_mask = active_mask[y0:y1, x0:x1]
                count = int(np.count_nonzero(tile_mask))
                if count < 100:
                    continue
                tile = summarize_candidate(
                    phase[y0:y1, x0:x1][tile_mask],
                    weights[y0:y1, x0:x1][tile_mask],
                    sensitivity[y0:y1, x0:x1][tile_mask],
                    half_width, minimum_samples=100,
                    minimum_resultant=min_resultant, boundary_margin=boundary,
                )
                if tile["bounded_max_real_candidate_px"] is not None:
                    tile_shifts.append(float(tile["bounded_max_real_candidate_px"]))
                    tile_counts.append(count)

    shifts = np.asarray(tile_shifts, dtype=float)
    if shifts.size:
        spatial_median = float(np.median(shifts))
        spatial_mad = float(np.median(np.abs(shifts - spatial_median)))
        spatial_quantiles = np.quantile(shifts, [0.025, 0.5, 0.975]).tolist()
    else:
        spatial_median = spatial_mad = None
        spatial_quantiles = None
    block_shifts = [b["bounded_max_real_candidate_px"] for b in block_results
                    if b["bounded_max_real_candidate_px"] is not None]
    if block_shifts:
        block_median = float(np.median(block_shifts))
        block_mad = float(np.median(np.abs(np.asarray(block_shifts) - block_median)))
    else:
        block_median = block_mad = None

    selected_bursts = []
    for product in source["products"]:
        bursts = [b for b in product.get("selected_bursts", [])
                  if int(b.get("burst", -1)) in (6, 7)]
        sample_start, sample_end = map(int, product["range_sample_intersection_half_open"])
        range_time_start = float(product["range_time_at_first_valid_sample_s"])
        dr = float(product["range_sample_spacing_m"])
        time_per_sample = 2.0 * dr / 299792458.0
        for burst in bursts:
            physical_range_args = {}
            for key in ("FM", "DC"):
                record = burst[key]
                t0 = float(record["t0_s"])
                physical_range_args[key] = {
                    "t0_s": t0,
                    "polynomial_argument_range_seconds_at_support_edges": [
                        range_time_start - t0,
                        range_time_start + (sample_end - 1 - sample_start) * time_per_sample - t0,
                    ],
                    "range_support_samples_half_open": [sample_start, sample_end],
                }
            burst["range_polynomial_physical_binding"] = physical_range_args
        selected_bursts.append({
            "role": product["role"], "product_id": product["id"],
            "asf_md5": product.get("asf_md5"),
            "annotation_member": product.get("annotation_member"),
            "measurement_member": product.get("measurement_member"),
            "platform": product.get("platform"), "relative_orbit": product.get("relative_orbit"),
            "mode": product.get("mode"), "swath": product.get("swath"),
            "polarization": product.get("polarization"),
            "metadata": product.get("metadata"),
            "range_sample_intersection_half_open": product.get("range_sample_intersection_half_open"),
            "range_time_at_first_valid_sample_s": product.get("range_time_at_first_valid_sample_s"),
            "burst6_7_time_overlap": product.get("burst6_7_time_overlap"),
            "selected_FM_DC_records": bursts,
            "parser_record_selection_rule": "For each burst, choose the annotation FM/DC record whose azimuthTime is nearest to sensing_start + (linesPerBurst - 1) * azimuthTimeInterval / 2; evaluate RangePolynomial at 2 * slant_range_m / c - t0.",
        })

    ambiguity_pass = bool(global_result.get("physical_k_ambiguity_pass"))
    positive_screen = (
        global_result.get("fit_status") == "accepted"
        and ambiguity_pass
        and global_result.get("resultant_at_max_real_candidate", 0.0) >= min_resultant
        and sum(b.get("fit_status") == "accepted" for b in block_results) >= 8
        and block_mad is not None and block_mad <= 0.01
    )
    result = {
        "schema": "katowice-saved-snap-bounded-screen/2",
        "created_from_saved_arrays_without_snap_rerun": True,
        "scientific_acceptance": False,
        "inputs": {
            "saved_dense_npz": {"path": str(inputs_path), "sha256": sha256(inputs_path)},
            "base_independent_screen": {"path": str(base_path), "sha256": sha256(base_path)},
            "source_validity": {"path": str(source_path), "sha256": sha256(source_path)},
            "analysis_script": {"path": str(Path(__file__).resolve()),
                                "sha256": sha256(Path(__file__).resolve())},
            "screen_helper": {"path": str(HELPER_PATH), "sha256": sha256(HELPER_PATH)},
            "native_source_modules_inspected_not_executed": {
                "safe_parser": {"path": str(SAFE_PARSER), "sha256": sha256(SAFE_PARSER)},
                "range_polynomial": {"path": str(RANGE_MODEL), "sha256": sha256(RANGE_MODEL)},
            },
        },
        "pre_registered_gates": {
            "prior_half_width_px": half_width,
            "boundary_margin_px": boundary,
            "minimum_samples": min_samples,
            "minimum_resultant": min_resultant,
            "minimum_accepted_blocks": 8,
            "maximum_block_mad_px": 0.01,
        },
        "physical_pair_and_FM_DC_binding": {
            "source_validity_schema": source.get("schema"),
            "source_validity_created_utc": source.get("created_utc"),
            "mask_semantics": source.get("mask_semantics"),
            "data_validity_stage": source.get("data_validity_stage"),
            "selected_bursts": selected_bursts,
            "FM_DC_use_limit": "SAFE annotation records are bound to each selected burst midpoint; the sensitivity used for this screen is directly measured by symmetric SNAP supplied-shift resampling, not inferred from a single FM/DC record.",
        },
        "fixed_support": base["selected_roi"],
        "coherence_and_mask": base["coherence_definition"],
        "coverage": base["mask_semantics"],
        "physical_k_qualification": {
            "method": base["physical_k"]["method"],
            "signed_k_summary_eps": base["physical_k"]["signed_k_eps_rad_per_px"],
            "signed_k_summary_half_eps": base["physical_k"]["signed_k_half_eps_rad_per_px"],
            "eps_convergence_summary": base["physical_k"]["eps_vs_half_eps_abs_error_rad_per_px"],
            "ambiguity_limit_px": global_result.get("ambiguity_limit_px"),
            "prior_unambiguous": ambiguity_pass,
            "qualification": "FAIL_FOR_PREREGISTERED_PRIOR" if not ambiguity_pass else "PASS",
        },
        "global_bounded_max_real_screen": global_result,
        "block_bounded_max_real_screen": {
            "block_partition": "Saved ten equal range intervals from the fixed overlap support",
            "blocks": block_results,
            "numerical_candidate_median_px": block_median,
            "numerical_candidate_MAD_px": block_mad,
            "accepted_block_count": sum(b.get("fit_status") == "accepted" for b in block_results),
        },
        "spatial_repeatability": {
            "tile_shape_lines_samples": [tile_height, tile_width],
            "usable_tiles_with_numerical_candidate": int(shifts.size),
            "tile_sample_counts_range": ([int(min(tile_counts)), int(max(tile_counts))]
                                          if tile_counts else None),
            "median_candidate_px": spatial_median,
            "candidate_MAD_px": spatial_mad,
            "candidate_quantiles_2p5_50_97p5_px": spatial_quantiles,
            "interpretation": "Descriptive spatial repeatability only; not a calibrated confidence interval, and numerical candidates are not admitted when physical-k ambiguity fails.",
        },
        "decision": "PASS_FOR_NATIVE_FOLLOWUP" if positive_screen else "UNSUITABLE_CONTROL_FOR_NATIVE_POSITIVE_CONTROL",
        "engine_defect_observed": False,
        "reasons": [
            "Physical-k ambiguity clearance is evaluated independently of the numerical MAX_REAL candidate.",
            "Concentration argmax is stored as a separate diagnostic and is not treated as an offset estimate.",
            "A numerical bounded candidate on an ambiguous model is diagnostic only and cannot qualify the real-data control.",
        ],
        "positive_screen_gate_pass": bool(positive_screen),
    }
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({
        "output": str(output),
        "decision": result["decision"],
        "global": global_result,
        "blocks": [{"index": b["index_zero_based"], "N": b["eligible_samples"],
                    "shift": b["bounded_max_real_candidate_px"],
                    "R": b["resultant_at_max_real_candidate"],
                    "status": b["fit_status"], "ambiguity": b["ambiguity_limit_px"]}
                   for b in block_results],
        "block_median_px": block_median,
        "block_mad_px": block_mad,
        "spatial_median_px": spatial_median,
        "spatial_mad_px": spatial_mad,
        "positive_screen_gate_pass": positive_screen,
    }, indent=2))


if __name__ == "__main__":
    main()
