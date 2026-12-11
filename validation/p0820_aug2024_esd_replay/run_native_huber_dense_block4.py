"""Run the production Native Huber estimator on one fixed-weight dense SNAP DD."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

import numpy as np


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-npz", type=Path, required=True)
    parser.add_argument("--config-json", type=Path, required=True)
    parser.add_argument("--repo", type=Path, required=True, help="Checkout containing src/isce2_s1")
    parser.add_argument("--output-json", type=Path, required=True)
    args = parser.parse_args()
    for path in (args.input_npz, args.config_json, args.repo / "src" / "isce2_s1" / "esd.py"):
        if not path.is_file():
            raise FileNotFoundError(path)
    sys.path.insert(0, str(args.repo.resolve() / "src"))
    from isce2_s1.errors import ProcessingError
    from isce2_s1.esd import estimate_esd

    config = json.loads(args.config_json.read_text(encoding="utf-8"))
    interval = config.get("phase_and_sensitivity", {}).get("common_search_interval_pixels")
    if interval is None:
        raise ValueError("Config has no preregistered common_search_interval_pixels")
    prior = float(max(abs(float(interval[0])), abs(float(interval[1]))))
    with np.load(args.input_npz, allow_pickle=False) as arrays:
        phase = np.asarray(arrays["dd_phase_rad"], dtype=np.float64)
        raw_weight = np.asarray(arrays["raw_linear_weights"], dtype=np.float64)
        df = np.asarray(arrays["spectral_separation_hz"], dtype=np.float64)
        dt = float(np.asarray(arrays["azimuth_time_interval_s"]).item())
        valid = np.asarray(arrays["common_valid_mask"], dtype=bool).reshape(-1)
    if not (phase.ndim == raw_weight.ndim == df.ndim == valid.ndim == 1 and
            phase.size == raw_weight.size == df.size == valid.size and phase.size > 0):
        raise ValueError("Dense input arrays must share one flat, complete support")
    if not all(np.all(np.isfinite(array)) for array in (phase, raw_weight, df)):
        raise ValueError("Dense input contains nonfinite values")
    if np.any(raw_weight < 0) or np.any(raw_weight > 1):
        raise ValueError("SNAP Linear weights must remain in [0, 1]")

    # estimate_esd squares its supplied coherence. sqrt(w) therefore passes
    # SNAP's raw Linear w through exactly on every positive-weight sample.
    supplied_coherence = np.sqrt(raw_weight)
    sensitivity = -2.0 * math.pi * df * dt
    top_ifg = np.exp(1j * phase)
    bottom_ifg = np.ones(phase.shape, dtype=np.complex128)
    eligible = valid & (raw_weight > 0)
    raw_real = float(np.sum(raw_weight[eligible] * np.cos(phase[eligible]), dtype=np.float64))
    raw_imag = float(np.sum(raw_weight[eligible] * np.sin(phase[eligible]), dtype=np.float64))
    weight_sum = float(np.sum(raw_weight[eligible], dtype=np.float64))
    resultant_zero = math.hypot(raw_real, raw_imag) / weight_sum if weight_sum else 0.0
    report = {
        "mode": "dense_array_replay", "live_operator_capture": False,
        "scientific_acceptance": False, "input_npz": str(args.input_npz.resolve()),
        "input_npz_sha256": sha256(args.input_npz), "config_json": str(args.config_json.resolve()),
        "config_sha256": sha256(args.config_json),
        "source_esd_py": str((args.repo / "src" / "isce2_s1" / "esd.py").resolve()),
        "source_esd_py_sha256": sha256(args.repo / "src" / "isce2_s1" / "esd.py"),
        "N_full": int(phase.size), "common_valid_count": int(valid.sum()),
        "nonzero_raw_linear_weight_count": int(np.count_nonzero(eligible)),
        "zero_raw_weight_count": int(np.count_nonzero(raw_weight == 0)),
        "sum_fixed_raw_linear_weights": weight_sum,
        "native_weight_mapping": "coherence=sqrt(raw SNAP Linear w); estimate_esd internal w=coherence**2; minimum_coherence=0; zero weights are omitted by the API and have zero contribution in SNAP Average",
        "phase_input_mapping": "top_ifg=exp(i*saved SNAP DD phase), bottom_ifg=1; phase is preserved exactly after normalization, while original I/Q amplitudes are not passed to this estimator-only call",
        "sensitivity_mapping": "signed SNAP reference k=-2*pi*spectralSeparationHz*azimuthTimeInterval; SNAP-derived/reference-assisted, not native finite-difference geometry sensitivity",
        "sensitivity_rad_per_pixel_minmax": [float(sensitivity.min()), float(sensitivity.max())],
        "minimum_coherence": 0.0, "max_abs_shift_preregistered_pixels": prior,
        "weighted_resultant_at_zero": resultant_zero,
        "engine_estimator": "isce2_s1.esd.estimate_esd",
    }
    try:
        estimate = estimate_esd(top_ifg, bottom_ifg, sensitivity, valid=valid,
                                coherence=supplied_coherence, minimum_coherence=0.0,
                                max_abs_shift=prior)
        report.update({"status": "accepted", "estimate": estimate.__dict__})
    except ProcessingError as error:
        report.update({"status": "rejected", "error_code": error.code, "error": str(error)})
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "error_code": report.get("error_code"),
                      "N_full": report["N_full"], "weights_sum": report["sum_fixed_raw_linear_weights"],
                      "resultant_at_zero": report["weighted_resultant_at_zero"],
                      "prior_halfwidth": prior, "output": str(args.output_json)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
