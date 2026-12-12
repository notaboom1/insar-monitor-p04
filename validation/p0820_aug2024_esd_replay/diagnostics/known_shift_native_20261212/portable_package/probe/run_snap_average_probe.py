"""Invoke the actual installed SNAP Average method without a raster/GPF run.

Three analytical controls and the existing sparse 2330-sample SNAP fixture
are exported with raw weights. A full JDK with source-file launch is needed.
No SNAP download, installation, descriptor patch, or product initialization.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import platform
import struct
import subprocess
import sys

import numpy as np

OPERATOR_HASH = "b8d705e941840d96ef9a9bda798909acbabbc51ac6e51f8229ba888a6684ee2b"
NPZ_HASH = "968aabf5b43218c07c84b4d78e69e42481a4504d060f22a95c93a6df5b2b3703"
NUMERIC_TOLERANCE_PX = 1e-10


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _float64_fingerprint(values) -> str:
    array = np.ascontiguousarray(np.asarray(values, dtype="<f8"))
    return hashlib.sha256(array.view(np.uint8)).hexdigest()


def make_dense_case(npz_path: Path):
    """Load one separately fingerprinted dense block without thinning or reweighting."""
    required = ("dd_phase_rad", "raw_linear_weights", "spectral_separation_hz", "azimuth_time_interval_s")
    with np.load(npz_path, allow_pickle=False) as data:
        missing = [key for key in required if key not in data]
        if missing:
            raise ValueError(f"Dense NPZ is missing fields: {missing}")
        phase = np.asarray(data["dd_phase_rad"], dtype=np.float64)
        weight = np.asarray(data["raw_linear_weights"], dtype=np.float64)
        separation = np.asarray(data["spectral_separation_hz"], dtype=np.float64)
        dt = float(np.asarray(data["azimuth_time_interval_s"]).item())
    if any(array.ndim != 1 for array in (phase, weight, separation)):
        raise ValueError("Dense phase, raw weights, and separation must be flat arrays")
    if not phase.size or phase.size != weight.size or phase.size != separation.size:
        raise ValueError("Dense phase, raw weights, and separation must have one identical full N")
    if not all(np.all(np.isfinite(array)) for array in (phase, weight, separation)):
        raise ValueError("Dense arrays must be finite")
    if np.any(weight < 0) or not np.any(weight > 0) or not math.isfinite(dt) or dt <= 0:
        raise ValueError("Dense raw Linear weights or azimuth interval are invalid")
    case = dict(name="dense_overlap0_block4", phase=phase, weight=weight,
                separation=separation, dt=dt, scalar_replay=True)
    provenance = {
        "npz_path": str(npz_path.resolve()), "npz_sha256": sha256(npz_path),
        "n_full": int(phase.size), "zero_weight_count": int(np.count_nonzero(weight == 0)),
        "sum_raw_weights": float(weight.sum(dtype=np.float64)), "weights_normalized": False,
        "array_sha256_little_endian_float64": {
            "phase_rad": _float64_fingerprint(phase),
            "raw_linear_weights": _float64_fingerprint(weight),
            "spectral_separation_hz": _float64_fingerprint(separation),
        },
    }
    return case, provenance


def make_cases(bundle: Path | None, dense_input: Path | None = None, dense_only: bool = False):
    cases, provenance = [], {}
    if dense_only and dense_input is None:
        raise ValueError("--dense-only requires --dense-input")
    if not dense_only:
        if bundle is None:
            raise ValueError("--bundle-dir is required for the original four method-probe cases")
        folder = bundle / "diagnostics"
        sample_path = folder / "p0820_controlled_esd_2x2_samples_20261211.npz"
        config_path = folder / "p0820_controlled_esd_2x2_config_20261211.json"
        if sha256(sample_path) != NPZ_HASH:
            raise ValueError("NPZ does not match the bounded August replay fixture")
        config = json.loads(config_path.read_text(encoding="utf-8"))
        dt = float(config["phase_and_sensitivity"]["snap_k"]["azimuth_time_interval_s"])
        for name, size, scale in (("analytic_unit_weights", 16, 1.0), ("analytic_half_weights", 16, 0.5), ("analytic_zero_padding", 17, 1.0)):
            weights = np.full(size, scale)
            if size == 17:
                weights[-1] = 0.0
            cases.append(dict(name=name, phase=np.full(size, 0.2), weight=weights,
                              separation=np.full(size, 2500.0), dt=0.002))
        with np.load(sample_path, allow_pickle=False) as data:
            support = data["common_support_mask"].astype(bool)
            if int(support.sum()) != 2330:
                raise ValueError("Unexpected sparse common-support count")
            cases.append(dict(
                name="saved_sparse_snap_common_support",
                phase=np.angle(data["snap_double_difference"][support]).astype(np.float64),
                weight=data["effective_weights"][support].astype(np.float64),
                separation=data["snap_spectral_separation_hz"][support].astype(np.float64), dt=dt,
            ))
        provenance.update({"npz_sha256": sha256(sample_path), "config_sha256": sha256(config_path)})
    if dense_input is not None:
        dense, dense_provenance = make_dense_case(dense_input)
        cases.append(dense)
        provenance["dense_input"] = dense_provenance
    if not cases:
        raise ValueError("No Average method-probe cases were selected")
    return cases, provenance


def python_reference(case):
    phase, weights, separation = (case[key] for key in ("phase", "weight", "separation"))
    for array in (phase, weights, separation):
        if array.ndim != 1 or array.size != phase.size or not np.all(np.isfinite(array)):
            raise ValueError("Expected finite, equally sized 1D arrays")
    if np.any(weights < 0) or weights.sum() <= 0 or not math.isfinite(case["dt"]) or case["dt"] <= 0:
        raise ValueError("Invalid raw weights or dt")
    real = float(np.dot(weights, np.cos(phase)))
    imaginary = float(np.dot(weights, np.sin(phase)))
    denominator = 2 * math.pi * float(np.sum(weights * separation) / phase.size) * case["dt"]
    if denominator == 0:
        raise ValueError("Zero weighted spectral denominator")
    return {"name": case["name"], "n": int(phase.size), "dt_seconds": case["dt"],
            "sum_raw_weights": float(weights.sum()), "nonzero_weight_count": int(np.count_nonzero(weights)),
            "python_source_formula_block_offset_pixels": math.atan2(imaginary, real) / denominator,
            "normalized_resultant": math.hypot(real, imaginary) / float(weights.sum())}


def python_scalar_reference(case):
    """Pinned Average sum order: scalar double accumulation, full N, raw weights."""
    phase, weights, separation = (case[key] for key in ("phase", "weight", "separation"))
    if any(array.ndim != 1 or array.size != phase.size or not np.all(np.isfinite(array))
           for array in (phase, weights, separation)):
        raise ValueError("Expected finite, equally sized 1D arrays")
    if np.any(weights < 0) or not math.isfinite(case["dt"]) or case["dt"] <= 0:
        raise ValueError("Invalid raw weights or dt")
    real = imaginary = spectral_sum = weight_sum = 0.0
    for angle, weight, df in zip(phase, weights, separation):
        angle, weight, df = float(angle), float(weight), float(df)
        real += weight * math.cos(angle)
        imaginary += weight * math.sin(angle)
        spectral_sum += weight * df
        weight_sum += weight
    if weight_sum <= 0 or spectral_sum == 0:
        raise ValueError("Zero raw weight or weighted spectral sum")
    n = int(phase.size)
    average_df = spectral_sum / n
    shift = math.atan2(imaginary / n, real / n) / (2.0 * math.pi * average_df * case["dt"])
    return {"name": case["name"], "n": n, "dt_seconds": case["dt"],
            "sum_raw_weights": weight_sum, "nonzero_weight_count": int(np.count_nonzero(weights)),
            "python_source_formula_block_offset_pixels": shift,
            "normalized_resultant": math.hypot(real, imaginary) / weight_sum,
            "accumulation": "scalar row-major Java-compatible double sums; zero weights retained in full N"}


def read_historical_block4(path: Path):
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    shifts = [float(value) for value in lines[0].split()]
    if len(shifts) != 10:
        raise ValueError("Historical SNAP log must contain exactly ten block shifts")
    mean = next((line for line in lines if line.startswith("Mean azimuth shift") and "=" in line), None)
    if mean is None:
        raise ValueError("Historical SNAP log is missing its overall mean shift")
    return {"path": str(path.resolve()), "sha256": sha256(path),
            "block4_shift_pixels": shifts[4], "overall_applied_shift_pixels": float(mean.split("=", 1)[1].strip()),
            "historical_input_identity_proven": False}


def export_binary(cases, path: Path):
    with path.open("wb") as stream:
        stream.write(b"P0820AVG")
        stream.write(struct.pack(">ii", 1, len(cases)))
        for case in cases:
            python_reference(case)  # Validate before exporting raw values.
            name = case["name"].encode("utf-8")
            stream.write(struct.pack(">i", len(name))); stream.write(name)
            stream.write(struct.pack(">di", case["dt"], len(case["phase"])))
            for field in ("phase", "weight", "separation"):
                stream.write(np.asarray(case[field], dtype=">f8").tobytes())


def decoded(value):
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else (value or "")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle-dir", type=Path)
    parser.add_argument("--dense-input", type=Path, help="Separate dense block NPZ; never resampled or thinned")
    parser.add_argument("--dense-only", action="store_true", help="Run only the dense array case; skip all original cases")
    parser.add_argument("--historical-block-log", type=Path, help="Optional ten-block SNAP log for a labelled block-4 comparison")
    parser.add_argument("--snap-home", type=Path, required=True)
    parser.add_argument("--operator-jar", type=Path, required=True)
    parser.add_argument("--java", type=Path, required=True, help="Compatible JDK java.exe, with jdk.compiler")
    parser.add_argument("--compiled-class-dir", type=Path,
                        help="Use a precompiled SnapAverageProbe.class with a JRE lacking jdk.compiler")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--timeout-seconds", type=int, default=90, choices=range(1, 91), metavar="1..90")
    args = parser.parse_args()
    mode = "dense_array_replay" if args.dense_only else "method_only_sparse_replay"
    output = args.output_dir.resolve()
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        parser.error("--output-dir must be a new or empty directory; historical probe outputs are not overwritten")
    output.mkdir(parents=True, exist_ok=True)
    manifest = {"mode": mode, "dense_block_capture": False, "live_operator_capture": False,
                "scientific_acceptance": False, "actual_installed_method_completed": False,
                "runtime": {"python": platform.python_version(), "numpy": np.__version__},
                "numeric_comparison_absolute_tolerance_pixels": NUMERIC_TOLERANCE_PX,
                "timeout_seconds": args.timeout_seconds}
    code = 2
    try:
        java, snap, jar = args.java.resolve(), args.snap_home.resolve(), args.operator_jar.resolve()
        for item in (java, jar):
            if not item.is_file():
                raise FileNotFoundError(item)
        if not snap.is_dir():
            raise NotADirectoryError(snap)
        if sha256(jar) != OPERATOR_HASH:
            raise ValueError("Operator JAR hash does not match the recorded SNAP 13.0.0 JAR")
        cases, provenance = make_cases(args.bundle_dir.resolve() if args.bundle_dir else None,
                                       args.dense_input.resolve() if args.dense_input else None,
                                       dense_only=args.dense_only)
        manifest.update(provenance)
        references = [python_scalar_reference(case) if case.get("scalar_replay") else python_reference(case)
                      for case in cases]
        manifest["python_references"] = references
        if args.historical_block_log:
            manifest["historical_block4"] = read_historical_block4(args.historical_block_log.resolve())
        binary = output / "average_method_inputs.bin"
        export_binary(cases, binary)
        manifest["binary_input_sha256"] = sha256(binary)
        jars = [jar] + [p.resolve() for p in sorted(snap.rglob("*.jar")) if p.resolve() != jar]
        # Stable first occurrence; the requested operator JAR has precedence.
        jars = list(dict.fromkeys(jars))
        (output / "classpath_jars.json").write_text(json.dumps([str(p) for p in jars], indent=2), encoding="utf-8")
        jar_list = output / "classpath_jars.txt"
        jar_list.write_text("\n".join(p.as_posix() for p in jars) + "\n", encoding="utf-8")
        source = Path(__file__).with_name("SnapAverageProbe.java").resolve()
        # Only a handful of paths appear in argv. The Java helper explicitly
        # reads the potentially long dependency list as UTF-8 and constructs
        # its own class loader, avoiding Windows classpath/argfile ambiguity.
        if args.compiled_class_dir:
            class_dir = args.compiled_class_dir.resolve()
            helper_class = class_dir / "SnapAverageProbe.class"
            if not helper_class.is_file():
                raise FileNotFoundError(f"Precompiled Java helper not found: {helper_class}")
            arguments = [str(java), "-cp", str(class_dir), "SnapAverageProbe"]
            launch_mode = "precompiled_helper"
            helper_hash = sha256(helper_class)
        else:
            arguments = [str(java), str(source)]
            launch_mode = "java_source_file"
            helper_hash = sha256(source)
        arguments += ["--mode", mode, "--operator-jar", str(jar), "--expected-sha256", OPERATOR_HASH,
                      "--jar-list", str(jar_list), "--input", binary.as_posix(),
                      "--output", (output / "java_method_result.json").as_posix()]
        (output / "java_command.json").write_text(json.dumps(arguments, indent=2, ensure_ascii=False), encoding="utf-8")
        manifest.update({"java_executable": str(java), "operator_jar": str(jar), "operator_jar_sha256": sha256(jar),
                         "java_source_sha256": sha256(source), "java_helper_sha256": helper_hash,
                         "java_launch_mode": launch_mode, "classpath_jar_count": len(jars)})
        try:
            process = subprocess.run(arguments, cwd=output, capture_output=True,
                                     timeout=args.timeout_seconds)
        except subprocess.TimeoutExpired as failure:
            (output / "java_stdout.log").write_text(decoded(failure.stdout), encoding="utf-8")
            (output / "java_stderr.log").write_text(decoded(failure.stderr), encoding="utf-8")
            manifest["status"] = "java_process_timeout"
            raise RuntimeError(f"Java process exceeded {args.timeout_seconds}s; inspect the last PROBE_STAGE") from failure
        stdout, stderr = decoded(process.stdout), decoded(process.stderr)
        (output / "java_stdout.log").write_text(stdout, encoding="utf-8")
        (output / "java_stderr.log").write_text(stderr, encoding="utf-8")
        manifest["java_exit_code"] = process.returncode
        result_path = output / "java_method_result.json"
        if process.returncode or not result_path.is_file():
            raise RuntimeError(f"Java probe did not complete; exit={process.returncode}; inspect Java logs")
        java_result = json.loads(result_path.read_text(encoding="utf-8"))
        manifest["java_result"] = java_result
        if java_result["status"] != "method_calls_completed" or len(java_result["cases"]) != len(references):
            raise RuntimeError("Incomplete installed-method result")
        comparisons = []
        for expected, observed in zip(references, java_result["cases"]):
            if (expected["name"], expected["n"], expected["dt_seconds"]) != (observed["name"], observed["n"], observed["dt_seconds"]):
                raise RuntimeError("Method result case identity mismatch")
            delta = abs(float(observed["java_block_offset_pixels"]) - expected["python_source_formula_block_offset_pixels"])
            comparisons.append({"name": expected["name"], "absolute_difference_pixels": delta,
                                "within_numerical_tolerance": bool(math.isfinite(delta) and delta <= NUMERIC_TOLERANCE_PX)})
        manifest["comparisons"] = comparisons
        if args.historical_block_log:
            block4 = manifest["historical_block4"]["block4_shift_pixels"]
            dense_comparison = next((row for row in comparisons if row["name"] == "dense_overlap0_block4"), None)
            if dense_comparison:
                dense_expected = next(row for row in references if row["name"] == "dense_overlap0_block4")
                dense_observed = next(row for row in java_result["cases"] if row["name"] == "dense_overlap0_block4")
                manifest["historical_block4"].update({
                    "python_scalar_shift_pixels": dense_expected["python_source_formula_block_offset_pixels"],
                    "java_installed_average_shift_pixels": dense_observed["java_block_offset_pixels"],
                    "python_minus_historical_pixels": dense_expected["python_source_formula_block_offset_pixels"] - block4,
                    "java_minus_historical_pixels": dense_observed["java_block_offset_pixels"] - block4,
                    "comparison_scope": "numeric comparison only; historical input identity is not established",
                })
        manifest["actual_installed_method_completed"] = True
        manifest["all_numerical_comparisons_match"] = all(row["within_numerical_tolerance"] for row in comparisons)
        manifest["status"] = "completed" if manifest["all_numerical_comparisons_match"] else "numerical_difference"
        code = 0 if manifest["all_numerical_comparisons_match"] else 3
    except Exception as failure:
        manifest.setdefault("status", "probe_failed")
        manifest["error_class"] = type(failure).__name__
        manifest["error"] = str(failure)
    finally:
        (output / "probe_result.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"status": manifest["status"], "result": str(output / "probe_result.json"),
                      "actual_installed_method_completed": manifest["actual_installed_method_completed"],
                      "scientific_acceptance": False}, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
