"""Rebuild the bounded phase-only replay from the supplied original dense NPZ.

This script does not run SNAP, native geometry, or change the original bundle.
It preserves all raw weights, spectral separation, N and the legacy mask.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import sys

import numpy as np

ORIGINAL_NPZ_SHA256 = "93e5cdfb3e772d64e850a1e6edc183bd8a198cf1fcfca34c23d17aa4185bfca6"
HALF_WIDTH_PX = 0.03818315983488079


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def array_sha256(value):
    array = np.ascontiguousarray(value, dtype="<f8")
    return hashlib.sha256(array.tobytes()).hexdigest()


def scalar_average(phase, weight, separation, interval):
    real = imag = frequency_sum = weight_sum = 0.0
    for phi, w, df in zip(phase, weight, separation):
        phi, w, df = float(phi), float(w), float(df)
        real += math.cos(phi) * w
        imag += math.sin(phi) * w
        frequency_sum += df * w
        weight_sum += w
    n = len(phase)
    angle = math.atan2(imag / n, real / n)
    return {
        "shift_pixels": angle / (2 * math.pi * (frequency_sum / n) * interval),
        "resultant": math.hypot(real, imag) / weight_sum,
        "sum_weights_scalar": weight_sum,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle-dir", type=Path, required=True,
                        help="Original extracted p0820_dense_block4_replay_20261212 directory")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    bundle, output = args.bundle_dir.resolve(), args.output_dir.resolve()
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        parser.error("Use a new or empty output directory")
    original = bundle / "replay/dense_overlap0_block4_arrays_20261212.npz"
    if sha256(original) != ORIGINAL_NPZ_SHA256:
        raise ValueError("The input is not the archived original dense NPZ")
    module_path = Path(__file__).with_name("prepare_dense_overlap_block4.py")
    spec = importlib.util.spec_from_file_location("fixed_dense_exporter", module_path)
    exporter = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(exporter)
    with np.load(original, allow_pickle=False) as data:
        top = exporter.ifg(data["reference_i_top"], data["reference_q_top"],
                           data["secondary_i_top"], data["secondary_q_top"])
        bottom = exporter.ifg(data["reference_i_bottom"], data["reference_q_bottom"],
                              data["secondary_i_bottom"], data["secondary_q_bottom"])
        dd = exporter.ifg(top.real, top.imag, bottom.real, bottom.imag)
        corrected = np.angle(dd).astype(np.float64).ravel(order="C")
        saved = data["dd_phase_rad"].copy()
        weight = data["raw_linear_weights"].copy()
        separation = data["spectral_separation_hz"].copy()
        interval = float(data["azimuth_time_interval_s"])
        legacy_mask = data["common_valid_mask"].copy()
    assert corrected.size == saved.size == weight.size == separation.size == 303125
    zero_dd = (dd.real.ravel() == 0) & (dd.imag.ravel() == 0)
    delta = np.abs(np.angle(np.exp(1j * (corrected - saved))))
    changed = delta > 1e-8
    before = scalar_average(saved, weight, separation, interval)
    after = scalar_average(corrected, weight, separation, interval)
    k = -2 * np.pi * separation * interval
    center = (float(k.min()) + float(k.max())) / 2
    lipschitz = float(np.sum(weight * np.abs(k - center)) / np.sum(weight))
    r0 = float(abs(np.sum(weight * np.exp(1j * corrected))) / np.sum(weight))
    # Explicit numerical margin; this is not interval-arithmetic certification.
    upper = r0 + HALF_WIDTH_PX * lipschitz + 1e-12
    historical = -0.023338
    assert int(changed.sum()) == 218
    assert int(np.count_nonzero(changed & (weight > 0))) == 108
    assert not np.any(changed & ~zero_dd)
    assert f"{after['shift_pixels']:.6f}" == f"{historical:.6f}"
    assert upper < 0.04826
    output.mkdir(parents=True, exist_ok=True)
    result_npz = output / "corrected_dense_estimator_inputs.npz"
    np.savez_compressed(result_npz, dd_phase_rad=corrected, raw_linear_weights=weight,
                        spectral_separation_hz=separation, azimuth_time_interval_s=interval,
                        common_valid_mask=legacy_mask)
    result = {
        "mode": "source_faithful_phase_reconstruction_from_archived_iq",
        "actual_installed_snap_executed": False,
        "native_geometry_executed": False,
        "scientific_acceptance": False,
        "original_npz_sha256": ORIGINAL_NPZ_SHA256,
        "patched_exporter_sha256": sha256(module_path),
        "N": len(corrected), "zero_dd_count": int(zero_dd.sum()),
        "positive_weights": int(np.count_nonzero(weight)),
        "sum_weights": float(weight.sum()),
        "pi_phase_changes": int(changed.sum()),
        "pi_phase_changes_with_positive_weight": int(np.count_nonzero(changed & (weight > 0))),
        "changed_nonzero_dd_count": int(np.count_nonzero(changed & ~zero_dd)),
        "saved_phase_scalar_average": before,
        "corrected_phase_scalar_average": after,
        "historical_logged_pixels": historical,
        "corrected_rounds_to_historical_precision": True,
        "historical_input_identity_proven": False,
        "whole_interval_resultant_upper_bound": {
            "phase": "corrected", "model": "fixed SNAP-derived k and unchanged raw weights",
            "half_width_pixels": HALF_WIDTH_PX,
            "k_center": center, "lipschitz_per_pixel": lipschitz,
            "resultant_at_zero": r0, "upper_bound_with_1e_12_margin": upper,
            "formula": "R(s)<=R(0)+abs(s)*sum(w*abs(k-k_center))/sum(w)",
            "different_native_k_or_ground_mapping_covered": False,
        },
        "corrected_input_npz_sha256": sha256(result_npz),
        "array_sha256_le_float64": {
            "dd_phase_rad": array_sha256(corrected),
            "raw_linear_weights": array_sha256(weight),
            "spectral_separation_hz": array_sha256(separation),
        },
        "support_scope": "Legacy common_valid_mask is copied unchanged and describes reference annotation support only; no new secondary interpolation validity is asserted.",
        "changes": "Only DD phase preparation changed for the estimator fixture; full N, weights, spectral separation, dt and legacy mask are unchanged. Full timestamp/provenance re-export remains separate.",
    }
    (output / "verification.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
