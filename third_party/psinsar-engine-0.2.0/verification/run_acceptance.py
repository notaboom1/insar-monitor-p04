"""Developer acceptance runner; no downloads and no fabricated reference data.

Usage: python verification/run_acceptance.py --output verification-run
Optional real input: --real-patch /path/to/PATCH_1 --phase-convention ...
The real-data output is a smoke/internal-consistency result, not physical truth.
"""
from pathlib import Path
import argparse
import json
import platform
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np
import scipy
import h5py
from psinsar import run, PipelineConfig
from psinsar.synthetic import make_stack, demo_config, assess_truth
from psinsar.io import write_stack, write_json, read_result
from psinsar.native import native_status


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--real-patch")
    parser.add_argument("--phase-convention", choices=["secondary_minus_reference", "reference_minus_secondary"])
    parser.add_argument("--max-real-points", type=int, default=4096)
    parser.add_argument("--bounds", nargs=4, type=float)
    args = parser.parse_args()
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    stack, truth = make_stack()
    write_stack(output / "synthetic_input.h5", stack)
    result = run(stack, demo_config(), output_dir=output / "synthetic_result")
    reopened = read_result(output / "synthetic_result" / "result.h5")
    np.testing.assert_allclose(reopened.displacement_mm, result.displacement_mm, equal_nan=True)
    report = {"schema": "psinsar.acceptance/1", "runtime": {
        "platform": platform.platform(), "python": platform.python_version(),
        "numpy": np.__version__, "scipy": scipy.__version__, "h5py": h5py.__version__},
        "native_backend": native_status(), "synthetic": assess_truth(result, truth),
        "synthetic_source_sha256": stack.fingerprint(), "engine_sha256": result.metadata["engine_sha256"],
        "export_reopen": "PASSED", "real_input": {"status": "NOT_RUN"},
        "windows_execution": "NOT_RUN_BY_THIS_SCRIPT" if platform.system() != "Windows" else "SOURCE_RUN_ONLY",
        "stamps_equivalence": "NOT_ESTABLISHED", "independent_geodetic_accuracy": "NOT_ESTABLISHED"}
    if args.real_patch:
        if not args.phase_convention:
            parser.error("--phase-convention is required with a real input; never infer it from a velocity map")
        from psinsar.stamps import read_stamps_patch
        real = read_stamps_patch(args.real_patch, phase_convention=args.phase_convention,
            max_points=args.max_real_points, bounds_xy_m=args.bounds)
        t0 = time.perf_counter()
        real_result = run(real, PipelineConfig(), output_dir=output / "real_result")
        reopened_real = read_result(output / "real_result" / "result.h5")
        np.testing.assert_allclose(real_result.displacement_mm, reopened_real.displacement_mm, equal_nan=True)
        nonmaster = np.arange(real.shape[1]) != real.reference_epoch
        labels = real_result.arrays["component_labels"]
        ids = real_result.point_ids
        lookup = {int(pid): i for i, pid in enumerate(ids)}
        measured = real_result.arrays["wrapped_phase_rad"]
        reference = np.stack([measured[lookup[int(pid)]] for pid in real_result.arrays["reference_point_ids"]])
        reconstructed = real_result.arrays["unwrapped_phase_rad"]
        closure = np.angle(np.exp(1j * (reconstructed - (measured - reference))))
        report["real_input"] = {
            "status": "PROCESSED_INTERNAL_CONSISTENCY_ONLY", "input_points": real.shape[0],
            "epochs": real.shape[1], "first_date": str(real.dates[0]), "last_date": str(real.dates[-1]),
            "master_date": str(real.dates[real.reference_epoch]), "selected_points": len(ids),
            "fit_ok_points": int(real_result.arrays["fit_ok"].sum()),
            "component_count": int(len(np.unique(labels))),
            "rewrap_max_abs_error_rad": float(np.nanmax(np.abs(closure[:, nonmaster]))),
            "quality_status": real_result.metadata["quality_status"],
            "geometry_approximation_bound_rad": real_result.metadata["geometry_approximation_bound_rad"],
            "geometry_provenance": real.metadata.get("geometry", real.metadata),
            "input_sha256": real.fingerprint(), "seconds_including_export": time.perf_counter() - t0,
            "phase_convention_supplied": args.phase_convention, "absolute_los_sign_independently_verified": False,
            "stamps_numerical_parity": False, "independent_deformation_truth": False,
            "data_redistributed": False, "export_reopen": "PASSED"}
    write_json(output / "acceptance.json", report)
    print(json.dumps(report, indent=2, default=str))
    return 0 if report["synthetic"]["status"] == "PASSED_SYNTHETIC_ONLY" else 1


if __name__ == "__main__":
    raise SystemExit(main())
