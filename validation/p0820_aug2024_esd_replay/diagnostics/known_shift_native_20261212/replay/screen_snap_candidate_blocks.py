from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
from pathlib import Path

import numpy as np

from bounded_phase_screen import fit_bounded_phase_offset


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def weighted_average_shift(phase, weights, sensitivity):
    total = float(np.sum(weights, dtype=np.float64))
    if total <= 0:
        return None
    phasor = np.sum(weights * np.exp(1j * phase), dtype=np.complex128)
    mean_k = float(np.dot(weights, sensitivity) / total)
    if abs(mean_k) <= 1e-12:
        return None
    return float(-np.angle(phasor) / mean_k)


def corrected_resultant(phase, weights, sensitivity, shift):
    total = float(np.sum(weights, dtype=np.float64))
    if total <= 0:
        return 0.0
    return float(abs(np.sum(weights * np.exp(1j * (phase + sensitivity * shift)),
                       dtype=np.complex128)) / total)


def concentration_maximum(phase, weights, sensitivity, half_width):
    """Diagnostic max |phasor|; its argmax is not a shift estimate.

    A common rotation leaves this objective invariant for constant k.
    """
    grid = np.linspace(-half_width, half_width, 65)
    values = [corrected_resultant(phase, weights, sensitivity, float(s)) for s in grid]
    best = int(np.argmax(values))
    left = float(grid[max(0, best - 1)])
    right = float(grid[min(len(grid) - 1, best + 1)])
    ratio = (math.sqrt(5.0) - 1.0) / 2.0
    x1 = right - ratio * (right - left)
    x2 = left + ratio * (right - left)
    f1 = corrected_resultant(phase, weights, sensitivity, x1)
    f2 = corrected_resultant(phase, weights, sensitivity, x2)
    for _ in range(40):
        if f1 > f2:
            right, x2, f2 = x2, x1, f1
            x1 = right - ratio * (right - left)
            f1 = corrected_resultant(phase, weights, sensitivity, x1)
        else:
            left, x1, f1 = x1, x2, f2
            x2 = left + ratio * (right - left)
            f2 = corrected_resultant(phase, weights, sensitivity, x2)
    best_shift = 0.5 * (left + right)
    return best_shift, corrected_resultant(phase, weights, sensitivity, best_shift)


def annotation_mask(burst, line_ids, global_x):
    first = np.asarray(burst["first_valid_sample"], dtype=np.int32)[line_ids, None]
    last = np.asarray(burst["last_valid_sample"], dtype=np.int32)[line_ids, None]
    return (global_x[None, :] >= first) & (global_x[None, :] <= last)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--crop-dim", required=True, type=Path)
    parser.add_argument("--metadata-dim", required=True, type=Path)
    parser.add_argument("--crop-data", required=True, type=Path)
    parser.add_argument("--historical-block-log", required=True, type=Path)
    parser.add_argument("--source-snapshot", required=True, type=Path)
    parser.add_argument("--exporter", required=True, type=Path)
    parser.add_argument("--speed-evidence", required=True, type=Path)
    parser.add_argument("--candidate-preregistration", required=True, type=Path)
    parser.add_argument("--p0820-manifest", required=True, type=Path)
    parser.add_argument("--output-json", required=True, type=Path)
    args = parser.parse_args()

    prereg_bytes = args.candidate_preregistration.read_bytes()
    prereg = json.loads(prereg_bytes)
    exporter_path = args.exporter.resolve()
    spec = importlib.util.spec_from_file_location("p0820_fixed_snap_exporter", exporter_path)
    if spec is None or spec.loader is None:
        parser.error("Could not locate patched exporter from the supplied source snapshot")
    exporter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(exporter)

    crop_dim = args.crop_dim.resolve()
    metadata_dim = args.metadata_dim.resolve()
    data_dir = args.crop_data.resolve()
    historical_log = args.historical_block_log.resolve()
    source_dir = args.source_snapshot.resolve()
    geo = exporter.metadata(crop_dim, metadata_dim)
    crop = geo["crop_source_region"]
    height = crop["height"]
    width = crop["width"]
    if (height, width) != (648, 26547):
        raise RuntimeError(f"Unexpected crop bounds: lines={height}, samples={width}")

    top_global = geo["top_y_global"]
    burst_start_delta = geo["burst_start_delta_lines_float"]
    bottom_local_start_float = (top_global[0] - burst_start_delta)
    bottom_local_start = int(round(bottom_local_start_float))
    if abs(bottom_local_start_float - bottom_local_start) > 0.001:
        raise RuntimeError("UTC-derived physical bottom coordinate is not near an integer row")
    bottom_global_start = geo["lines_per_burst"] + bottom_local_start
    top_crop = [top_global[0] - crop["y"], top_global[1] - crop["y"]]
    bottom_crop = [bottom_global_start - crop["y"],
                   bottom_global_start + geo["overlap_height"] - crop["y"]]
    if top_crop != [140, 265] or bottom_crop != [317, 442]:
        raise RuntimeError(f"Physical crop windows differ from preregistration: {top_crop}, {bottom_crop}")
    if list(prereg["fixed_physical_support"]["bottom_burst_local_rows_half_open"]) != [
            bottom_local_start, bottom_local_start + geo["overlap_height"]]:
        raise RuntimeError("Physical bottom coordinates differ from saved preregistration")

    blocks = int(prereg["fixed_physical_support"]["block_width"])
    x0, x1 = geo["range_x_half_open"]
    if blocks * 10 + 4 != x1 - x0:
        raise RuntimeError("Block split does not preserve the actual overlap rectangle")
    top_rows_local = np.arange(*top_crop, dtype=np.int32)
    bottom_rows_local = np.arange(*bottom_crop, dtype=np.int32)
    top_annotation_rows = np.arange(*top_global, dtype=np.int32)
    bottom_annotation_rows = np.arange(bottom_local_start,
                                       bottom_local_start + geo["overlap_height"], dtype=np.int32)

    specs = {
        "ri": ("i_IW2_VV_mst_08Aug2024", ">i2", 2),
        "rq": ("q_IW2_VV_mst_08Aug2024", ">i2", 2),
        "si": ("i_IW2_VV_slv1_20Aug2024", ">f4", 4),
        "sq": ("q_IW2_VV_slv1_20Aug2024", ">f4", 4),
    }
    rasters = {}
    band_provenance = {}
    for key, (band, dtype, snap_type) in specs.items():
        img, hdr = data_dir / f"{band}.img", data_dir / f"{band}.hdr"
        if not img.is_file() or not hdr.is_file():
            raise FileNotFoundError(f"Missing original SNAP I/Q band/header for {band}")
        header = hdr.read_text(encoding="ascii", errors="strict").lower()
        required = ["samples = 26547", "lines = 648", "bands = 1",
                    f"data type = {snap_type}", "interleave = bsq",
                    "byte order = 1", "header offset = 0"]
        if any(item not in header for item in required):
            raise RuntimeError(f"Unexpected binary layout in {hdr}")
        expected_bytes = width * height * (2 if snap_type == 2 else 4)
        if img.stat().st_size != expected_bytes:
            raise RuntimeError(f"Unexpected size for {img}: {img.stat().st_size}")
        rasters[key] = np.memmap(img, mode="r", dtype=dtype, shape=(height, width))
        band_provenance[key] = {
            "name": band, "img": str(img), "img_bytes": img.stat().st_size,
            "img_sha256": sha256(img), "header": str(hdr), "header_sha256": sha256(hdr),
            "dtype": "signed int16" if snap_type == 2 else "float32",
            "byte_order": "big-endian", "interleave": "BSQ",
        }

    log_values = [float(value) for value in historical_log.read_text(encoding="utf-8").splitlines()[0].split()]
    if len(log_values) != 10:
        raise RuntimeError("Historical SNAP log must contain ten original values")

    dt = float(geo["azimuth_time_interval_s"])
    parameters = geo["band_parameters"]
    c_mps = 299792458.0
    wavelength = c_mps / parameters["radar_frequency_hz"]
    speed_evidence_path = args.speed_evidence.resolve()
    if not speed_evidence_path.is_file():
        raise FileNotFoundError("Original SNAP OrbitStateVectors speed probe is required")
    speed_evidence = json.loads(speed_evidence_path.read_text(encoding="utf-8"))
    speed = float(speed_evidence["source_orbit_velocity"]["speed_mps"])
    krot = 2.0 * speed * math.radians(parameters["azimuth_steering_rate_deg_s"]) / wavelength
    fm = geo["band_parameters"]["fm_record_used_for_overlap_zero"]
    c0, c1, c2 = (float(value) for value in fm["coefficients"])
    t_cycle = (geo["lines_per_burst"] - geo["raw_overlap_lines"]) * dt
    candidate_pool = list(prereg["candidate_pool_fixed_before_external_screen"]["remaining_pool"])
    candidate_results = []
    all_block_results = []

    # The SNAP product is mapped read-only. Use exact independent time mapping
    # for the bottom physical overlap; never search a row offset by resultant.
    row_indices0 = top_annotation_rows
    row_indices1 = bottom_annotation_rows
    global_x_all = np.arange(x0, x1 - 4, dtype=np.int32)
    first_top = np.asarray(geo["burst_metadata"][0]["first_valid_sample"], dtype=np.int32)[row_indices0, None]
    last_top = np.asarray(geo["burst_metadata"][0]["last_valid_sample"], dtype=np.int32)[row_indices0, None]
    first_bottom = np.asarray(geo["burst_metadata"][1]["first_valid_sample"], dtype=np.int32)[row_indices1, None]
    last_bottom = np.asarray(geo["burst_metadata"][1]["last_valid_sample"], dtype=np.int32)[row_indices1, None]

    for block_index in range(10):
        block_x0 = x0 + block_index * blocks
        block_x = np.arange(block_x0, block_x0 + blocks, dtype=np.int32)
        local_x0 = block_x0 - crop["x"]
        local_x1 = local_x0 + blocks
        selected = {}
        for key, raster in rasters.items():
            selected[f"{key}_top"] = np.asarray(
                raster[top_rows_local[0]:top_rows_local[-1] + 1, local_x0:local_x1]).copy()
            selected[f"{key}_bottom"] = np.asarray(
                raster[bottom_rows_local[0]:bottom_rows_local[-1] + 1, local_x0:local_x1]).copy()
        common = np.ones((geo["overlap_height"], blocks), dtype=bool)
        common &= (block_x[None, :] >= first_top) & (block_x[None, :] <= last_top)
        common &= (block_x[None, :] >= first_bottom) & (block_x[None, :] <= last_bottom)
        top_z = selected["ri_top"].astype(np.float64) + 1j * selected["rq_top"].astype(np.float64)
        bottom_z = selected["ri_bottom"].astype(np.float64) + 1j * selected["rq_bottom"].astype(np.float64)
        top_sec = selected["si_top"].astype(np.float64) + 1j * selected["sq_top"].astype(np.float64)
        bottom_sec = selected["si_bottom"].astype(np.float64) + 1j * selected["sq_bottom"].astype(np.float64)
        finite = (np.isfinite(top_z) & np.isfinite(bottom_z) &
                  np.isfinite(top_sec) & np.isfinite(bottom_sec))
        nonzero = ((np.abs(top_z) > 0) & (np.abs(bottom_z) > 0) &
                   (np.abs(top_sec) > 0) & (np.abs(bottom_sec) > 0))
        physical_support = common & finite & nonzero

        top_ifg = exporter.ifg(selected["ri_top"], selected["rq_top"],
                               selected["si_top"], selected["sq_top"])
        bottom_ifg = exporter.ifg(selected["ri_bottom"], selected["rq_bottom"],
                                  selected["si_bottom"], selected["sq_bottom"])
        dd = exporter.ifg(top_ifg.real, top_ifg.imag, bottom_ifg.real, bottom_ifg.imag)
        phase = np.angle(dd).astype(np.float64)
        gamma = exporter.snap_coherence(selected["ri_top"], selected["rq_top"],
                                        selected["si_top"], selected["sq_top"])
        raw_weights = np.where(gamma > 0.3, gamma, 0.0)

        # Physical range coordinates are used, correcting the known omission
        # of overlap.x in the pinned source's block-relative spectral index.
        slrt = (parameters["slant_range_time_first_pixel_s"] +
                2.0 * block_x.astype(np.float64) * parameters["range_pixel_spacing_m"] / c_mps)
        delta_range_time = slrt - float(fm["t0_s"])
        ka = c0 + c1 * delta_range_time + c2 * delta_range_time**2
        spectral = (ka * krot / (ka - krot)) * t_cycle
        sensitivity = np.broadcast_to(-2.0 * np.pi * spectral * dt,
                                      physical_support.shape).copy()
        weights = raw_weights * physical_support
        eligible = (weights > 0) & np.isfinite(phase) & np.isfinite(sensitivity) & (np.abs(sensitivity) > 1e-8)
        phase_values = phase[eligible]
        weight_values = weights[eligible]
        sensitivity_values = sensitivity[eligible]
        criteria = prereg["external_screen"]["admission"]
        half_width = float(criteria["prior_half_width_px"])
        phase_fit = fit_bounded_phase_offset(
            phase_values, weight_values, sensitivity_values, half_width,
            minimum_samples=int(criteria["minimum_eligible_samples"]),
            minimum_resultant=float(criteria["minimum_corrected_resultant"]))
        # Retained as a separate normalized circular-mean diagnostic. This is
        # not the source-faithful installed SNAP Average normalization.
        average_shift = weighted_average_shift(phase_values, weight_values, sensitivity_values)
        total_weight = float(np.sum(weight_values, dtype=np.float64))
        if phase_values.size and total_weight > 0:
            shift_max, resultant_max = concentration_maximum(
                phase_values, weight_values, sensitivity_values, half_width)
            resultant_at_average = corrected_resultant(
                phase_values, weight_values, sensitivity_values, average_shift
            ) if average_shift is not None else None
            ambiguity_limit = float(np.pi / np.max(np.abs(sensitivity_values)))
        else:
            shift_max, resultant_max, resultant_at_average, ambiguity_limit = None, 0.0, None, None
        candidate_shift = phase_fit.get("correction_px")
        candidate_resultant = phase_fit.get("resultant_at_correction")

        tile_values, tile_weights = [], []
        tile_height, tile_width = 25, 242
        for y0 in range(0, physical_support.shape[0], tile_height):
            for xoff in range(0, blocks, tile_width):
                y1, x1t = min(y0 + tile_height, physical_support.shape[0]), min(xoff + tile_width, blocks)
                tile_eligible = eligible[y0:y1, xoff:x1t]
                if np.count_nonzero(tile_eligible) < 100:
                    continue
                tw = weights[y0:y1, xoff:x1t][tile_eligible]
                tp = phase[y0:y1, xoff:x1t][tile_eligible]
                tk = sensitivity[y0:y1, xoff:x1t][tile_eligible]
                tile_shift = weighted_average_shift(tp, tw, tk)
                if tile_shift is not None and np.isfinite(tile_shift):
                    tile_values.append(tile_shift)
                    tile_weights.append(float(np.sum(tw, dtype=np.float64)))
        tile_values = np.asarray(tile_values, dtype=np.float64)
        tile_weights = np.asarray(tile_weights, dtype=np.float64)
        if tile_values.size:
            tile_median = float(np.median(tile_values))
            tile_mad = (float(np.median(np.abs(tile_values - candidate_shift)))
                        if candidate_shift is not None else None)
            rng = np.random.default_rng(20261212 + block_index)
            boot = np.empty(2000, dtype=np.float64)
            for b in range(boot.size):
                ids = rng.integers(0, tile_values.size, tile_values.size)
                boot[b] = np.average(tile_values[ids], weights=tile_weights[ids])
            interval = np.quantile(boot, [0.025, 0.975]).tolist()
        else:
            tile_median, tile_mad, interval = None, None, None
        record = {
            "block_index_zero_based": block_index,
            "block_index_one_based": block_index + 1,
            "range_x_half_open": [int(block_x0), int(block_x0 + blocks)],
            "N_full": int(physical_support.size),
            "annotation_common_support": int(np.count_nonzero(common)),
            "four_band_finite_nonzero_support": int(np.count_nonzero(finite & nonzero)),
            "common_physical_support": int(np.count_nonzero(physical_support)),
            "SNAP_top_5x5_gamma_gt_0_3_positive_weight_count_full_N": int(np.count_nonzero(raw_weights > 0)),
            "eligible_weighted_physical_samples": int(np.count_nonzero(eligible)),
            "sum_raw_linear_weights_on_physical_support": total_weight,
            "raw_weights_normalized": False,
            "normalized_circular_average_diagnostic_px": average_shift,
            "candidate_phase_fit": phase_fit,
            "candidate_correction_px": candidate_shift,
            "candidate_corrected_resultant": candidate_resultant,
            "concentration_scan_argmax_px_not_offset_estimate": shift_max,
            "maximum_resultant_within_prior": resultant_max,
            "resultant_at_normalized_circular_average_diagnostic": resultant_at_average,
            "ambiguity_limit_px": ambiguity_limit,
            "preregistered_prior_half_width_px": 0.022,
            "historical_logged_shift_px_same_old_rectangle": log_values[block_index],
            "tile_uncertainty": {
                "tile_shape_lines_samples": [tile_height, tile_width],
                "used_macrotiles": int(tile_values.size),
                "median_tile_correction_px": tile_median,
                "median_absolute_tile_deviation_about_candidate_px": tile_mad,
                "spatial_tile_bootstrap_95_interval_px": interval,
                "interpretation": "exploratory spatial repeatability; not calibrated independent-sample confidence interval",
            },
            "admission": {
                "in_preregistered_pool": block_index in candidate_pool,
                "minimum_samples": int(np.count_nonzero(eligible)) >= int(criteria["minimum_eligible_samples"]),
                "bounded_phase_fit_accepted": phase_fit["status"] == "accepted",
                "ambiguity_clearance_positive": ambiguity_limit is not None and ambiguity_limit > half_width,
                "minimum_macrotiles": int(tile_values.size) >= 8,
                "tile_mad_le_0_01_px": tile_mad is not None and tile_mad <= 0.01,
            },
        }
        record["admission"]["admitted"] = bool(
            record["admission"]["in_preregistered_pool"] and
            record["admission"]["minimum_samples"] and
            record["admission"]["bounded_phase_fit_accepted"] and
            record["admission"]["ambiguity_clearance_positive"] and
            record["admission"]["minimum_macrotiles"] and
            record["admission"]["tile_mad_le_0_01_px"])
        all_block_results.append(record)
        if block_index in candidate_pool:
            candidate_results.append(record)

    candidate_results.sort(key=lambda r: (
        not r["admission"]["admitted"],
        -(r["candidate_corrected_resultant"] or 0.0),
        -r["eligible_weighted_physical_samples"],
        r["block_index_zero_based"],
    ))
    selected_candidates = [r for r in candidate_results if r["admission"]["admitted"]][:3]
    manifest = json.loads(args.p0820_manifest.read_text(encoding="utf-8"))
    input_verification = []
    for entry in manifest.get("inputs", []):
        path = Path(entry["path"])
        exists = path.is_file()
        actual = {"path": str(path), "exists": exists}
        if exists:
            actual.update({"bytes": path.stat().st_size, "sha256": sha256(path),
                           "matches_saved_manifest": path.stat().st_size == entry.get("size") and
                           sha256(path) == entry.get("sha256")})
        input_verification.append(actual)
    result = {
        "schema": "p0820-snap-external-candidate-screen/1",
        "candidate_preregistration": {
            "path": str(args.candidate_preregistration.resolve()),
            "sha256": hashlib.sha256(prereg_bytes).hexdigest(),
            "criteria_were_loaded_before_screen": True,
        },
        "mode": "read_only_saved_snap_pre_esd_iq_replay",
        "installed_snap_or_java_run": False,
        "native_fit_run": False,
        "native_geometry_run": False,
        "physical_coordinates": {
            "top_burst_local_y_half_open": [int(top_global[0]), int(top_global[1])],
            "bottom_burst_local_y_half_open": [int(bottom_local_start), int(bottom_local_start + geo["overlap_height"])],
            "bottom_row_float_from_utc": float(bottom_local_start_float),
            "bottom_row_chosen_by_nearest_integer_time_only": True,
            "top_crop_y_half_open": top_crop,
            "bottom_crop_y_half_open": bottom_crop,
            "range_overlap_x_half_open": [int(x0), int(x1)],
            "block_width": int(blocks),
            "unused_trailing_range_samples": 4,
        },
        "independent_snap_product": {
            "crop_dim": {"path": str(crop_dim), "sha256": sha256(crop_dim)},
            "metadata_dim": {"path": str(metadata_dim), "sha256": sha256(metadata_dim)},
            "bands": band_provenance,
            "historical_block_log": {"path": str(historical_log), "sha256": sha256(historical_log),
                                      "logged_shifts_px": log_values},
            "snap_source_snapshot": {str(p.name): sha256(p) for p in source_dir.glob("*.java")},
            "snap_speed_probe": {"path": str(speed_evidence_path.resolve()),
                                 "sha256": sha256(speed_evidence_path),
                                 "speed_mps": speed},
            "source_replay_exporter": {"path": str(exporter_path), "sha256": sha256(exporter_path)},
            "candidate_screen_script": {"path": str(Path(__file__).resolve()), "sha256": sha256(Path(__file__).resolve())},
            "source_to_installed_jar_cryptographic_mapping": False,
        },
        "processing": {
            "coherence_window": [5, 5],
            "coherence_weights": "top IFG 5x5; strict gamma>0.3; raw Linear gamma, no normalization",
            "support": "reference annotation masks AND all four finite nonzero I/Q values; this excludes source zeros but is not a separately exported SNAP secondary interpolation mask",
            "sensitivity": "Range-origin-corrected SNAP-source model; physical FM/time binding is not independently qualified",
            "sensitivity_provenance": {
                "fm_record": fm,
                "cycle_seconds_used": t_cycle,
                "reference_burst_start_delta_seconds": (geo["burst_metadata"][1]["time_seconds_mjd_double"] -
                                                        geo["burst_metadata"][0]["time_seconds_mjd_double"]),
                "physical_fm_time_binding_qualified": False,
                "required_before_native_followup": "Validate selected-burst FM records and burst-cycle/Doppler model against actual timing; do not equate source replay to a physical reference",
            },
            "prior_half_width_px": 0.022,
            "candidate_blocks_before_fit": candidate_pool,
            "max_candidates": 3,
        },
        "saved_native_manifest_inputs": {
            "manifest_path": str(args.p0820_manifest.resolve()),
            "manifest_sha256": sha256(args.p0820_manifest),
            "all_inputs_present_and_hash_match": bool(input_verification) and
                all(item.get("matches_saved_manifest", False) for item in input_verification),
            "inputs": input_verification,
        },
        "all_blocks": all_block_results,
        "selected_candidates": selected_candidates,
        "decision": "NUMERICAL_CANDIDATE_REQUIRES_PHYSICAL_K_VALIDATION" if selected_candidates else "DATA_BLOCKED",
        "scientific_acceptance": False,
        "limits": [
            "Read-only external product screening, not a new SNAP operator execution.",
            "MAX_REAL is the bounded offset objective; max absolute resultant is only a concentration diagnostic and its argmax is not an offset estimate.",
            "The inherited FM record selection and cycle formula remain unqualified as physical sensitivity; numerical admission alone is not permission for native follow-up.",
            "The pre-ESD product's nonzero source samples do not provide the absent explicit secondary interpolation-validity mask.",
            "The installed SNAP JAR is not cryptographically mapped to the pinned source snapshot.",
            "Tile bootstrap intervals summarize spatial repeatability and are not calibrated independent-pixel uncertainty.",
        ],
    }
    out = args.output_json.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({
        "output": str(out),
        "decision": result["decision"],
        "selected_candidates": [
            {"block": r["block_index_zero_based"], "x": r["range_x_half_open"],
             "shift": r["candidate_correction_px"],
             "R": r["candidate_corrected_resultant"],
             "concentration_scan_max_R_diagnostic": r["maximum_resultant_within_prior"],
             "N": r["eligible_weighted_physical_samples"],
             "ambiguity": r["ambiguity_limit_px"],
             "tile_mad": r["tile_uncertainty"]["median_absolute_tile_deviation_about_candidate_px"]}
            for r in selected_candidates],
        "candidate_screen": [
            {"block": r["block_index_zero_based"], "shift": r["candidate_correction_px"],
             "R": r["candidate_corrected_resultant"],
             "concentration_scan_max_R_diagnostic": r["maximum_resultant_within_prior"], "average_R": r["resultant_at_normalized_circular_average_diagnostic"],
             "N": r["eligible_weighted_physical_samples"], "tile_mad": r["tile_uncertainty"]["median_absolute_tile_deviation_about_candidate_px"],
             "admitted": r["admission"]["admitted"]}
            for r in candidate_results],
        "all_inputs_present_and_hash_match": result["saved_native_manifest_inputs"]["all_inputs_present_and_hash_match"],
    }, indent=2))


if __name__ == "__main__":
    main()
