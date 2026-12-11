"""Replay the saved August 2x2 ESD fits without changing the input bundle.

The comparison tolerances below cover float64 optimizer/reduction variation.
They do not change estimator parameters or scientific acceptance thresholds.
Use --bundle-dir when this wrapper is stored separately from the input files.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import sys
from pathlib import Path

import numpy as np


ROOT = Path(__file__).resolve().parent
NUMERIC_COMPARISON_TOLERANCES = {
    "correction_pixels": 1e-8,
    "resultant_at_fit": 1e-9,
}


def load_estimators(bundle_dir: Path):
    """Load the supplied fit implementations without writing an input __pycache__."""
    path = bundle_dir / "run_p0820_controlled_esd_2x2_20261211.py"
    spec = importlib.util.spec_from_file_location("p0820_replay_fit_implementations", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load fit implementations from {path}")
    module = importlib.util.module_from_spec(spec)
    previous_setting = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous_setting
    return module.huber_replay, module.periodogram_max_real


def compare_fit(key: str, estimator_name: str, actual: dict, recorded: dict) -> dict:
    """Check status exactly and continuous fit values with explicit numeric tolerances."""
    label = f"{key}/{estimator_name}"
    if actual["status"] != recorded["status"]:
        raise RuntimeError(f"{label}: status changed: {recorded['status']} -> {actual['status']}")
    differences = {}
    for field, tolerance in NUMERIC_COMPARISON_TOLERANCES.items():
        observed, expected = float(actual[field]), float(recorded[field])
        if not (math.isfinite(observed) and math.isfinite(expected)):
            raise RuntimeError(f"{label}: {field} is not finite")
        difference = abs(observed - expected)
        if difference > tolerance:
            raise RuntimeError(
                f"{label}: {field} changed by {difference:.17g}; "
                f"numeric comparison tolerance is {tolerance:.17g}"
            )
        differences[field] = difference
    return differences


def replay(bundle_dir: Path) -> dict:
    bundle_dir = Path(bundle_dir).resolve()
    diagnostics = bundle_dir / "diagnostics"
    config = json.loads((diagnostics / "p0820_controlled_esd_2x2_config_20261211.json").read_text(encoding="utf-8"))
    expected = json.loads((diagnostics / "p0820_controlled_esd_2x2_results_20261211.json").read_text(encoding="utf-8"))
    huber_replay, periodogram_max_real = load_estimators(bundle_dir)
    with np.load(diagnostics / "p0820_controlled_esd_2x2_samples_20261211.npz", allow_pickle=False) as samples:
        support = samples["common_support_mask"].astype(bool)
        weights = samples["effective_weights"][support].astype(np.float64)
        phases = {
            "SNAP_overlap_double_difference": np.angle(samples["snap_double_difference"][support]),
            "native_overlap_double_difference": np.angle(samples["native_double_difference"][support]),
        }
        sensitivities = {
            "SNAP_source_k": samples["snap_sensitivity_rad_per_pixel"][support].astype(np.float64),
            "native_finite_difference_k": samples["native_sensitivity_rad_per_pixel"][support].astype(np.float64),
        }

    low, high = map(float, config["phase_and_sensitivity"]["common_search_interval_pixels"])
    if not (math.isfinite(low) and math.isfinite(high) and low < 0 < high and math.isclose(-low, high, rel_tol=0.0, abs_tol=1e-15)):
        raise RuntimeError("This replay requires a finite, symmetric search interval around zero")
    half_width = high
    fits = {}
    differences = {}
    maximum_differences = {field: 0.0 for field in NUMERIC_COMPARISON_TOLERANCES}
    expected_fits = expected["fits_2x2_with_snap_reference_k_then_native_k"]
    for phase_name, phase in phases.items():
        for sensitivity_name, sensitivity in sensitivities.items():
            key = f"{phase_name}__{sensitivity_name}"
            periodogram = periodogram_max_real(phase, sensitivity, weights, half_width)
            huber = huber_replay(phase, sensitivity, weights, half_width)
            fits[key] = {"periodogram_MAX_REAL": periodogram, "native_Huber": huber}
            differences[key] = {}
            for estimator_name, actual in fits[key].items():
                delta = compare_fit(key, estimator_name, actual, expected_fits[key][estimator_name])
                differences[key][estimator_name] = delta
                for field, value in delta.items():
                    maximum_differences[field] = max(maximum_differences[field], value)

    return {
        "pair": config["pair"],
        "roi": config["preregistered_roi"],
        "common_support_samples": int(support.sum()),
        "sum_weights": float(weights.sum()),
        "effective_sample_size": float(weights.sum() ** 2 / np.dot(weights, weights)),
        "search_interval_pixels": [low, high],
        "fits": fits,
        "matches_saved_results": True,
        "match_mode": "exact_status_and_explicit_numeric_tolerances",
        "numeric_comparison_tolerances": NUMERIC_COMPARISON_TOLERANCES.copy(),
        "maximum_absolute_differences": maximum_differences,
        "absolute_differences": differences,
        "comparison_scope": "Saved NPZ estimator fits only; this is not scientific acceptance or a SNAP JAR execution.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle-dir", type=Path, default=ROOT, help="Directory containing diagnostics/ and the supplied fit implementation script")
    args = parser.parse_args()
    print(json.dumps(replay(args.bundle_dir), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
