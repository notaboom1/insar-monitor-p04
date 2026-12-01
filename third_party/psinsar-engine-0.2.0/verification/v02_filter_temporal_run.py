"""Reproduce CLAP-selection + space-time-unwrapping integration evidence.

No reference truth is inferred for real data. No input crop, raw data, or
point-level results are copied into this package. Runs are in memory without
checkpoint reuse. The report records failures and source changes as evidence.

Example:
  python verification/v02_filter_temporal_run.py --real-patch /data/PATCH_1 --cycle-policy l1_consensus
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, replace
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np
import scipy
import psinsar.pipeline as pipeline
import psinsar.temporal_unwrap as temporal_unwrap
from psinsar import __version__
from psinsar.io import json_safe, write_json
from psinsar.native import native_status
from psinsar.stamps import read_stamps_patch
from psinsar.synthetic import make_stack, demo_config, assess_truth


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def source_snapshot():
    return {str(path.relative_to(ROOT)): sha256(path) for path in sorted((ROOT / "src" / "psinsar").glob("*.py"))}


def _verify_fixture(patch, manifest_path):
    root = patch.parent.resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    verified = []
    for item in manifest["files"]:
        source = (root / item["file"]).resolve()
        if not source.is_relative_to(root):
            raise ValueError("Fixture manifest path leaves its declared directory")
        actual = sha256(source)
        if actual != item["sha256"] or source.stat().st_size != item["size"]:
            raise ValueError(f"Fixture provenance mismatch: {item['file']}")
        verified.append({"file": item["file"], "sha256": actual, "size": source.stat().st_size})
    return {"dataset_url": manifest["url"], "dataset_revision": manifest["revision"],
            "manifest_sha256": sha256(manifest_path), "verified_files": verified}


def _distribution(values):
    values = np.asarray(values, dtype=float).ravel()
    finite = values[np.isfinite(values)]
    result = {"count": int(len(values)), "finite_count": int(len(finite)),
              "unavailable_count": int(len(values) - len(finite))}
    if len(finite):
        result.update(minimum=float(np.min(finite)), median=float(np.median(finite)),
                      mean=float(np.mean(finite)), p05=float(np.quantile(finite, .05)),
                      p95=float(np.quantile(finite, .95)), maximum=float(np.max(finite)))
    return result


def _numeric_diagnostics(value, prefix=""):
    """Collect scalar diagnostics only, without copying point or arc arrays."""
    output = {}
    for name, item in value.items():
        key = f"{prefix}.{name}" if prefix else name
        if isinstance(item, dict):
            output.update(_numeric_diagnostics(item, key))
        elif isinstance(item, (int, float, np.integer, np.floating)) and not isinstance(item, (bool, np.bool_)):
            output[key] = float(item)
    return output


def _consensus_aggregate(records, unwrapping, observed, reference_epoch):
    support = unwrapping.support
    selected = len(unwrapping.phase_rad)
    attempted = support["temporal_consensus_attempted"].astype(bool)
    observed = observed.copy()
    observed[:, reference_epoch] = False
    resolved = observed & np.isfinite(unwrapping.phase_rad)
    repaired = attempted & np.any(resolved, axis=1)
    certified = support["temporal_consensus_certificate_valid"] == 1
    recovered = int(resolved[attempted].sum())
    denominator = int(observed.sum())
    strict_resolved = int(resolved.sum()) - recovered
    result = {
        "selected_point_denominator": selected,
        "observed_nonreference_sample_denominator": denominator,
        "detected_conflict_points": unwrapping.diagnostics["temporal_cycle_conflict_points"],
        "detected_conflict_fraction_of_selected": unwrapping.diagnostics["temporal_cycle_conflict_points"] / selected,
        "attempted_points": int(attempted.sum()), "repaired_points": int(repaired.sum()),
        "unrepaired_points": int(np.count_nonzero(attempted & ~repaired)),
        "optimization_certified_points": int(certified.sum()),
        "attempted_fraction_of_selected": float(np.mean(attempted)),
        "repaired_fraction_of_selected": float(np.mean(repaired)),
        "unrepaired_fraction_of_selected": float(np.mean(attempted & ~repaired)),
        "optimization_certified_fraction_of_selected": float(np.mean(certified)),
        "same_arcs_comparison": {
            "strict_resolved_nonreference_samples": strict_resolved,
            "consensus_recovered_nonreference_samples": recovered,
            "final_resolved_nonreference_samples": int(resolved.sum()),
            "strict_fraction_of_all_observed_selected_samples": strict_resolved / denominator if denominator else None,
            "final_fraction_of_all_observed_selected_samples": float(resolved.sum() / denominator) if denominator else None,
            "strict_count_derivation": "Subtract recovered samples from final support; consensus is invoked only after a strict conflict invalidates all nonreference samples of that point.",
            "independent_second_pass_performed": False,
        },
        "reason_counts": unwrapping.diagnostics["temporal_consensus_reason_counts"],
        "solver_status_counts": {str(int(key)): int(count) for key, count in zip(
            *np.unique(support["temporal_consensus_solver_status"][attempted], return_counts=True))},
        "all_point_and_sample_rates_include_selected_denominator": True,
        "physical_integer_ambiguity_certified": False,
        "scalars_by_group": {},
        "diagnostic_classification_counts_by_group": {},
    }
    for group, chosen in (("all_attempts", records),
                          ("repaired", [record for record in records if record["repaired"]]),
                          ("unrepaired", [record for record in records if not record["repaired"]])):
        fields = sorted(set().union(*(record["scalars"] for record in chosen))) if chosen else []
        result["scalars_by_group"][group] = {
            field: _distribution([record["scalars"].get(field, np.nan) for record in chosen])
            for field in fields}
        result["diagnostic_classification_counts_by_group"][group] = {}
        for field in ("reason", "primal_solver", "certificate_kind", "certificate_reason", "certificate_valid"):
            counts = {}
            for record in chosen:
                value = str(record[field])
                counts[value] = counts.get(value, 0) + 1
            result["diagnostic_classification_counts_by_group"][group][field] = counts
    link_state = support["temporal_consensus_rejected_link_mask"]
    result["configured_link_state_counts"] = {
        "not_attempted": int(np.count_nonzero(link_state == -1)),
        "retained": int(np.count_nonzero(link_state == 0)),
        "excluded_including_unavailable_or_unsupported": int(np.count_nonzero(link_state == 1)),
    }
    # The rejected configured-link fraction includes unavailable and
    # disconnected links. It is distinct from the .15 inconsistent-link
    # gate, whose denominator is the usable original-reference component.
    for name in ("temporal_consensus_rejected_link_fraction",
                 "temporal_consensus_inconsistent_link_fraction",
                 "temporal_consensus_inconsistent_weight_fraction"):
        result[name] = {"attempted": _distribution(support[name][attempted]),
                        "repaired": _distribution(support[name][repaired])}
    result["instrumentation_consistency"] = {
        "recorded_call_count_matches_attempted": len(records) == int(attempted.sum()),
        "recorded_repaired_count_matches_support": sum(record["repaired"] for record in records) == int(repaired.sum()),
        "all_repaired_points_have_optimization_certificate": bool(np.all(certified[repaired])),
        "recovered_sample_count_matches_engine": recovered == unwrapping.diagnostics["temporal_consensus_recovered_nonreference_observations"],
    }
    return result


def _run_case(name, stack, config, truth=None):
    capture = {"consensus_calls": []}
    original_select, original_unwrap = pipeline.select_ps, pipeline.unwrap_space_time
    original_consensus = temporal_unwrap.reconcile_temporal_cycles

    def traced_select(*args, **kwargs):
        result = original_select(*args, **kwargs)
        capture["selection"] = result
        print(json.dumps({"case": name, "stage": "selection_counts", "candidates": len(result.candidate_indices),
                          "selected": len(result.indices)}), flush=True)
        return result

    def traced_unwrap(*args, **kwargs):
        result = original_unwrap(*args, **kwargs)
        capture["unwrapping"] = result
        return result

    def traced_consensus(*args, **kwargs):
        result = original_consensus(*args, **kwargs)
        details = result.diagnostics
        certificate = details.get("certificate", {})
        capture["consensus_calls"].append({
            "repaired": bool(np.count_nonzero(np.isfinite(result.phase_rad)) > 1),
            "scalars": _numeric_diagnostics(details),
            "reason": details.get("reason", "unavailable"),
            "primal_solver": details.get("primal_solver", "unavailable"),
            "certificate_kind": certificate.get("kind", "unavailable"),
            "certificate_reason": certificate.get("reason", "unavailable"),
            "certificate_valid": details["optimization_certificate_valid"],
        })
        return result

    previous = {"stage": None, "time": 0.}

    def progress(stage, fraction):
        now = time.perf_counter()
        if stage != previous["stage"] or now - previous["time"] > 15:
            print(json.dumps({"case": name, "stage": stage, "fraction": round(float(fraction), 3)}), flush=True)
            previous.update(stage=stage, time=now)

    report = {"input_points": stack.shape[0], "epochs": stack.shape[1],
              "first_date": str(stack.dates[0]), "last_date": str(stack.dates[-1]),
              "reference_date": str(stack.dates[stack.reference_epoch]),
              "input_sha256": stack.fingerprint(), "configuration": asdict(config),
              "data_kind": "synthetic_known_truth" if truth is not None else "real_prepared_SAR_stack",
              "resume_used": False, "raw_or_crop_data_written": False,
              "sources_at_start": source_snapshot()}
    started = time.perf_counter()
    pipeline.select_ps, pipeline.unwrap_space_time = traced_select, traced_unwrap
    temporal_unwrap.reconcile_temporal_cycles = traced_consensus
    try:
        result = pipeline.run(stack, config, progress=progress)
        ids = result.point_ids
        lookup = {int(point_id): index for index, point_id in enumerate(ids)}
        observed = result.arrays["wrapped_phase_rad"].astype(float)
        reference = np.stack([observed[lookup[int(point_id)]] for point_id in result.arrays["reference_point_ids"]])
        unwrapped = result.arrays["unwrapped_phase_rad"]
        support = np.isfinite(observed) & np.isfinite(reference)
        support[:, stack.reference_epoch] = False
        resolved = support & np.isfinite(unwrapped)
        error = np.angle(np.exp(1j * (unwrapped - (observed - reference))))
        finite_error = error[resolved]
        reason = result.arrays.get("unresolved_reason")
        reason_counts = {} if reason is None else {str(int(key)): int(count) for key, count in zip(*np.unique(reason, return_counts=True))}
        per_point_observed, per_point_resolved = support.sum(axis=1), resolved.sum(axis=1)
        any_resolved = per_point_resolved > 0
        full_resolved = (per_point_observed > 0) & (per_point_resolved == per_point_observed)
        report.update({
            "status": "COMPLETED", "selected_points": len(ids),
            "fit_ok_points": int(result.arrays["fit_ok"].sum()),
            "fit_ok_fraction_of_selected": float(np.mean(result.arrays["fit_ok"])),
            "points_with_any_resolved_nonreference_sample": int(any_resolved.sum()),
            "fraction_of_selected_with_any_resolved_nonreference_sample": float(np.mean(any_resolved)),
            "points_with_all_observed_nonreference_samples_resolved": int(full_resolved.sum()),
            "fraction_of_selected_with_all_observed_nonreference_samples_resolved": float(np.mean(full_resolved)),
            "resolved_sample_fraction_per_selected_point": _distribution(np.divide(
                per_point_resolved, per_point_observed, out=np.full(len(ids), np.nan), where=per_point_observed > 0)),
            "component_count": int(len(np.unique(result.arrays["component_labels"]))),
            "nonreference_observed_samples": int(support.sum()), "nonreference_resolved_samples": int(resolved.sum()),
            "nonreference_resolved_fraction": float(resolved.sum() / support.sum()) if support.sum() else None,
            "rewrap_max_absolute_error_rad": float(np.max(np.abs(finite_error))) if finite_error.size else None,
            "rewrap_rms_rad": float(np.sqrt(np.mean(finite_error ** 2))) if finite_error.size else None,
            "rewrap_arithmetic_dtype": "float64 (stored wrapped float32 observations promoted before subtraction)",
            "wrapped_preservation_is_only_internal_consistency": True,
            "quality_status": result.metadata["quality_status"], "scientific_status": result.metadata["scientific_status"],
            "geometry_approximation_bound_rad": result.metadata["geometry_approximation_bound_rad"],
            "unresolved_reason_counts": reason_counts,
            "unresolved_reason_codes": result.metadata["unwrapping"].get("unresolved_reason_codes", {}),
            "engine_sha256_recorded_by_run": result.metadata["engine_sha256"],
            "stage_timings": result.metadata["timings"],
        })
        if "unwrapping" in capture:
            report["temporal_consensus"] = _consensus_aggregate(
                capture["consensus_calls"], capture["unwrapping"], support, stack.reference_epoch)
        if truth is not None:
            report["known_synthetic_truth"] = assess_truth(result, truth)
        else:
            report.update(stamps_numerical_parity=False, independent_deformation_truth=False,
                          absolute_los_sign_independently_verified=False,
                          phase_convention_declared="secondary_minus_reference")
    except Exception as exc:
        report.update(status="FAILED", error_type=type(exc).__name__, error=str(exc))
    finally:
        pipeline.select_ps, pipeline.unwrap_space_time = original_select, original_unwrap
        temporal_unwrap.reconcile_temporal_cycles = original_consensus
    report["wall_seconds"] = time.perf_counter() - started
    selection = capture.get("selection")
    if selection is not None:
        report["selection"] = {
            "candidate_points": len(selection.candidate_indices), "selected_points": len(selection.indices),
            "median_coherence_selected": float(np.nanmedian(selection.coherence[selection.indices])) if len(selection.indices) else None,
            "dem_boundary_candidates": selection.diagnostics["dem_search_boundary_candidates"],
            "boundary_rejected_points": selection.diagnostics.get("otherwise_selected_points_rejected_at_dem_boundary", 0),
            "null_background_independent_of_tested_point": selection.diagnostics["null_background_independent_of_tested_point"],
            "height_gauge_alignment": selection.diagnostics.get("spectral_filter", {}).get("height_gauge_alignment"),
            "monte_carlo_profiles": selection.diagnostics.get("monte_carlo_profiles"),
            "analytical_fallback_points": selection.diagnostics.get("analytical_fallback_points"),
            "warnings": selection.diagnostics["warnings"],
        }
    unwrapping = capture.get("unwrapping")
    if unwrapping is not None:
        report["unwrapping"] = {key: unwrapping.diagnostics.get(key) for key in (
            "algorithm", "quality_status", "temporal_link_count", "rejected_spatial_arc_count",
            "temporal_cycle_conflict_points", "unresolved_observed_count", "failed_epochs",
            "solver_converged", "integer_cycle_uniqueness_certified", "require_spatial_redundancy",
            "require_temporal_redundancy", "component_count", "temporal_cycle_policy",
            "temporal_consensus_attempted_points", "temporal_consensus_repaired_points",
            "temporal_consensus_unrepaired_points", "temporal_consensus_optimization_certificate_points",
            "temporal_consensus_recovered_nonreference_observations", "temporal_consensus_max_rejected_link_fraction",
            "temporal_consensus_min_dual_margin", "temporal_consensus_reason_counts")}
    report["sources_at_end"] = source_snapshot()
    report["source_changed_during_run"] = report["sources_at_start"] != report["sources_at_end"]
    print(json.dumps({"case": name, "status": report["status"], "wall_seconds": report["wall_seconds"],
                      "selected_points": report.get("selected_points"), "fit_ok_points": report.get("fit_ok_points")}), flush=True)
    return json_safe(report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--real-patch", type=Path)
    parser.add_argument("--provenance", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--case", choices=("both", "synthetic", "real"), default="both")
    parser.add_argument("--cycle-policy", choices=("reject", "l1_consensus"), default="reject")
    args = parser.parse_args()
    if args.case == "real" and args.real_patch is None:
        parser.error("--case real requires --real-patch")
    if args.output is None:
        suffix = "_consensus" if args.cycle_policy == "l1_consensus" else ""
        args.output = ROOT / "verification" / f"v02_filter_temporal{suffix}_report.json"
    strict_report = ROOT / "verification" / "v02_filter_temporal_report.json"
    if args.cycle_policy == "l1_consensus" and args.output.resolve() == strict_report.resolve():
        parser.error("Consensus evidence must use a separate output; the prior strict report is preserved")
    native = native_status()
    if native["available"]:
        native["actual_path_sha256"] = sha256(native["path"])
        if native["actual_path_sha256"] != native["loaded_sha256"]:
            raise RuntimeError("Native loaded-image hash differs from the actual library path")
    report = {"schema": "psinsar.filter_temporal_verification/3", "created_utc": datetime.now(timezone.utc).isoformat(),
              "engine_version": __version__, "platform": platform.platform(), "python": platform.python_version(),
              "numpy": np.__version__, "scipy": scipy.__version__, "native_backend": native,
              "raw_or_crop_data_redistributed": False, "windows_execution": platform.system() == "Windows",
              "fixture_parameters_tuned_after_observing_results": False,
              "cycle_policy": args.cycle_policy,
              "runner_sha256": sha256(__file__),
              "thread_settings": {key: os.environ.get(key) for key in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")}}
    if args.cycle_policy == "l1_consensus" and strict_report.is_file():
        report["preserved_previous_strict_report"] = {
            "file": str(strict_report.relative_to(ROOT)), "sha256_before": sha256(strict_report)}
    if args.case in ("both", "synthetic"):
        stack, truth = make_stack()
        base = demo_config()
        config = replace(base, selection=replace(base.selection, filter_backend="clap"), unwrap_backend="space_time",
                         space_time=replace(base.space_time, cycle_policy=args.cycle_policy))
        report["synthetic"] = _run_case("synthetic", stack, config, truth)
        write_json(args.output, report)
    if args.real_patch is not None and args.case in ("both", "real"):
        manifest = args.provenance or args.real_patch.parent / "provenance.json"
        report["real_fixture_provenance"] = _verify_fixture(args.real_patch, manifest)
        started = time.perf_counter()
        real = read_stamps_patch(args.real_patch, phase_convention="secondary_minus_reference",
                                 bounds_xy_m=(-16000., -6000., -13000., -3000.), max_points=4096)
        report["real_input_read_seconds"] = time.perf_counter() - started
        base = pipeline.PipelineConfig()
        config = replace(base, selection=replace(base.selection, filter_backend="clap"), unwrap_backend="space_time",
                         space_time=replace(base.space_time, cycle_policy=args.cycle_policy))
        report["real"] = _run_case("real", real, config)
    if "preserved_previous_strict_report" in report:
        previous = report["preserved_previous_strict_report"]
        previous["sha256_after"] = sha256(strict_report)
        previous["unchanged"] = previous["sha256_before"] == previous["sha256_after"]
    write_json(args.output, report)
    print(json.dumps({"aggregate_report": str(args.output.resolve())}), flush=True)
    return 1 if any(report.get(case, {}).get("status") == "FAILED" for case in ("synthetic", "real")) else 0


if __name__ == "__main__":
    raise SystemExit(main())
