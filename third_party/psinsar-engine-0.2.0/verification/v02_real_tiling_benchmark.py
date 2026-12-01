"""Reproducible real-stack tiled exercise; write aggregate evidence only.

The input fixture and private run directory are not redistributed. Example:

python verification/v02_real_tiling_benchmark.py --patch /private/PATCH_1 \
    --phase-convention secondary_minus_reference --output /private/tiled_run \
    --report verification/v02_real_tiling_report.json

Geometry and LOS sign are caller-declared as in the ordinary StaMPS importer.
This is an execution/internal-consistency exercise, not independent validation.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import platform
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import h5py
import numpy as np
import scipy

from psinsar.io import read_result, write_json
from psinsar.model import InputError, wrap_phase
from psinsar.native import native_status
from psinsar.pipeline import PipelineConfig, _engine_digest
from psinsar.stamps import read_stamps_patch
from psinsar.tiling import TileConfig, run_tiled


def _percentiles(values):
    values = np.asarray(values)
    values = values[np.isfinite(values)]
    if not len(values):
        return {"count": 0, "median": None, "p95": None, "maximum": None}
    return {"count": len(values), "median": float(np.median(values)),
            "p95": float(np.quantile(values, .95)), "maximum": float(np.max(values))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--patch", type=Path, required=True)
    parser.add_argument("--phase-convention", required=True,
                        choices=["secondary_minus_reference", "reference_minus_secondary"])
    parser.add_argument("--output", type=Path, required=True,
                        help="Private run directory; contains real derived time series and must not be bundled")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--max-points", type=int, default=4096)
    parser.add_argument("--bounds", nargs=4, type=float, default=[-16000, -6000, -13000, -3000])
    parser.add_argument("--tile-size-m", type=float, default=1500)
    parser.add_argument("--halo-m", type=float, default=400)
    parser.add_argument("--unwrap-backend", choices=["spatial", "space_time"], default="spatial")
    parser.add_argument("--cycle-policy", choices=["reject", "l1_consensus"], default="reject")
    parser.add_argument("--skip-resume", action="store_true")
    args = parser.parse_args()
    if args.cycle_policy != "reject" and args.unwrap_backend != "space_time":
        parser.error("--cycle-policy l1_consensus requires --unwrap-backend space_time")
    initial = PipelineConfig()
    cfg = replace(initial, unwrap_backend=args.unwrap_backend,
                  space_time=replace(initial.space_time, cycle_policy=args.cycle_policy))
    tc = TileConfig(tile_size_m=args.tile_size_m, halo_m=args.halo_m, max_tile_points=args.max_points)
    report = {
        "schema": "psinsar.real_tiling_exercise/1", "status": "STARTED",
        "scientific_status": "NOT_INDEPENDENTLY_VALIDATED", "stamps_parity": "NOT_ESTABLISHED",
        "independent_deformation_truth": False, "absolute_los_sign_independently_verified": False,
        "raw_or_pointwise_derived_data_redistributed": False,
        "runtime": {"python": platform.python_version(), "platform": platform.platform(),
                    "numpy": np.__version__, "scipy": scipy.__version__, "h5py": h5py.__version__,
                    "thread_environment": {key: os.environ.get(key) for key in
                                           ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")}},
        "native_backend": {key: value for key, value in native_status().items() if key != "path"},
        "pipeline_configuration": asdict(cfg), "tile_configuration": asdict(tc),
        "configuration_rationale": "1500 m metric cores produce four occupied tiles in the phase-independent 4096-point crop; 400 m halo and all algorithm/overlap thresholds are defaults; only the explicitly recorded unwrap backend and temporal cycle policy can differ; no threshold tuning to force agreement",
        "input": {"bounds_xy_m": args.bounds, "max_points": args.max_points,
                  "phase_convention_supplied": args.phase_convention},
        "resume": {"status": "NOT_ATTEMPTED"},
    }
    start = time.perf_counter()
    try:
        stack = read_stamps_patch(args.patch, phase_convention=args.phase_convention,
                                  max_points=args.max_points, bounds_xy_m=args.bounds)
        report["input"].update(points=stack.shape[0], epochs=stack.shape[1],
            input_sha256=stack.fingerprint(), first_date=str(stack.dates[0]), last_date=str(stack.dates[-1]),
            reference_date=str(stack.dates[stack.reference_epoch]), xy_min_m=stack.xy_m.min(axis=0).tolist(),
            xy_max_m=stack.xy_m.max(axis=0).tolist(), geometry=stack.metadata.get("geometry"))
        report["engine_sha256_at_start"] = _engine_digest()
        last = 0.0
        def progress(stage, fraction):
            nonlocal last
            now = time.perf_counter()
            if stage == "tile_completed" or now - last > 15:
                print(json.dumps({"event": "progress", "stage": stage, "fraction": fraction,
                                  "seconds": now - start}), flush=True)
                last = now
        result = run_tiled(stack, cfg, tc, output_dir=args.output, progress=progress)
        report["seconds_including_import_and_export"] = time.perf_counter() - start
        disk = read_result(args.output / "result.h5")
        for key in ("point_ids", "displacement_mm", "velocity_mm_year", "component_labels", "reference_point_ids"):
            np.testing.assert_equal(disk.arrays[key], result.arrays[key])
        fit_ok = result.arrays["fit_ok"].astype(bool)
        refs = np.searchsorted(result.point_ids, result.arrays["reference_point_ids"])
        measured = stack.phase_rad[result.arrays["input_indices"]]
        branch_error = wrap_phase(result.arrays["unwrapped_phase_rad"] - (measured - measured[refs]))
        usable = fit_ok[:, None] & np.isfinite(branch_error)
        usable[:, stack.reference_epoch] = False
        error = np.abs(branch_error[usable])
        labels, sizes = np.unique(result.arrays["component_labels"], return_counts=True)
        tiling = result.metadata["tiling"]
        report.update(status="PROCESSED_INTERNAL_CONSISTENCY_ONLY", engine_sha256=result.metadata["engine_sha256"],
            selected_points=len(result.point_ids), fit_ok_points=int(np.sum(fit_ok)), non_fit_rows=int(np.sum(~fit_ok)),
            nonfinite_displacement_cells=int(np.sum(~np.isfinite(result.displacement_mm))),
            output_component_count=len(labels), component_sizes=sizes.tolist(),
            component_fit_ok_counts=[int(np.sum(fit_ok[result.arrays["component_labels"] == label])) for label in labels],
            reference_point_ids=result.metadata["reference_point_ids"], export_reopen="PASSED",
            wrapped_branch_consistency={"usable_points": int(np.sum(np.any(usable, axis=1))),
                "absolute_error_rad": _percentiles(error), "above_1e_6_rad": int(np.sum(error > 1e-6)),
                "interpretation": "Necessary modulo-2pi consistency only; it does not certify the chosen integer branches or physical motion"},
            overlap_summary={"tiles": tiling["tile_count"], "node_count": tiling["alignment_node_count"],
                "accepted": tiling["accepted_overlap_count"], "rejected": tiling["rejected_overlap_count"],
                "rejection_reasons": dict(Counter(item["reason"] for item in tiling["rejected_overlaps"])),
                "graph_component_count": tiling["graph_component_count"],
                "duplicate_observation_count": tiling["duplicate_observation_count"],
                "max_loop_displacement_residual_mm": tiling["max_loop_displacement_residual_mm"],
                "max_loop_velocity_residual_mm_year": tiling["max_loop_velocity_residual_mm_year"],
                "max_loop_phase_residual_rad": tiling["max_loop_phase_residual_rad"],
                "max_dem_projection_error_rad": tiling["max_dem_projection_error_rad"],
                "accepted_edges": tiling["overlap_edges"], "rejected_edges": tiling["rejected_overlaps"]},
            tiles=tiling["plan"], source_results=tiling["source_results"],
            quality_status=result.metadata["quality_status"],
            uncertainty_scope=tiling["uncertainty_scope"], selection_fdr_scope=tiling["selection_fdr_scope"])
        if "source_temporal_consensus_attempted" in result.arrays:
            attempted = result.arrays["source_temporal_consensus_attempted"].astype(bool)
            certificate = result.arrays["source_temporal_consensus_certificate_valid"] == 1
            report["consensus_summary"] = {
                "scope": "chosen source-tile diagnostics for unique merged point records; optimization certificates are not physical validation",
                "attempted_source_rows": int(np.sum(attempted)),
                "optimization_certificate_source_rows": int(np.sum(certificate)),
                "fit_ok_among_attempted_source_rows": int(np.sum(fit_ok & attempted)),
                "fit_ok_among_certificate_source_rows": int(np.sum(fit_ok & certificate)),
                "reason_code_counts": {str(code): int(np.sum(result.arrays["source_temporal_consensus_reason"] == code))
                                       for code in np.unique(result.arrays["source_temporal_consensus_reason"])},
                "source_local_diagnostic_metadata": tiling["source_local_diagnostic_metadata"],
                "link_mask_shape": list(result.arrays["source_temporal_consensus_rejected_link_mask"].shape),
                "link_axis_length": len(result.arrays["source_temporal_link_pairs"]),
                "link_axis_is_dates": False,
            }
        if args.skip_resume:
            report["resume"] = {"status": "SKIPPED_BY_ARGUMENT"}
        elif _engine_digest() != result.metadata["engine_sha256"]:
            report["resume"] = {"status": "SKIPPED_ENGINE_CHANGED_AFTER_RUN",
                                "reason": "Do not reuse artifacts across a changed source/runtime fingerprint"}
        else:
            resume_start = time.perf_counter()
            events = []
            restored = run_tiled(stack, cfg, tc, output_dir=args.output, resume=True,
                progress=lambda stage, fraction: events.append(stage))
            np.testing.assert_equal(restored.displacement_mm, result.displacement_mm)
            np.testing.assert_equal(restored.velocity_mm_year, result.velocity_mm_year)
            report["resume"] = {"status": "PASSED_COMPLETED_CHECKSUM_REUSE",
                                "seconds": time.perf_counter() - resume_start, "events": events}
    except Exception as exc:
        report.update(status="FAILED_EXERCISE", error_type=type(exc).__name__, error=str(exc),
                      seconds_including_import_and_export=time.perf_counter() - start)
        state_path = args.output / "tiled_run_state.json"
        if state_path.exists():
            state = json.loads(state_path.read_text(encoding="utf-8"))
            report["parent_job_status"] = state.get("status")
            report["completed_tile_count"] = len(state.get("tiles", {}))
            report["tile_plan"] = state.get("plan")
        traceback.print_exc(file=sys.stderr)
    try:
        report["engine_sha256_at_end"] = _engine_digest()
    except Exception as exc:
        report["engine_fingerprint_end_error"] = f"{type(exc).__name__}: {exc}"
    write_json(args.report, report)
    print(json.dumps({"status": report["status"], "report": str(args.report),
                      "seconds": report.get("seconds_including_import_and_export")}), flush=True)
    return 0 if report["status"] == "PROCESSED_INTERNAL_CONSISTENCY_ONLY" else 1


if __name__ == "__main__":
    raise SystemExit(main())
