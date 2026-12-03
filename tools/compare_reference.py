#!/usr/bin/env python3
"""Compare existing arrays with a pinned, independently produced ISCE2 reference.

No reference data are generated here. Input provenance, hashes, grid identity,
phase convention and processing stage must be supplied and must agree. Metrics
do not become a scientific acceptance decision by themselves.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import re
import sys

import numpy as np
from isce2_s1.acceptance import validate_reference_comparison_scope
from isce2_s1.errors import ProcessingError

PINNED_ISCE2 = "b7702cfbd571681a133ebc5c3b23a10c78d52706"
PHASE_CONVENTION = "reference_times_conjugate_secondary"


class ComparisonError(ValueError):
    pass


def _hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as file:
        for block in iter(lambda: file.read(1024**2), b""):
            digest.update(block)
    return digest.hexdigest()


def complex_metrics(reference, candidate, reference_mask, candidate_mask) -> dict:
    ref, cand = np.asarray(reference), np.asarray(candidate)
    rm, cm = np.asarray(reference_mask), np.asarray(candidate_mask)
    if ref.ndim not in (2, 3) or ref.shape != cand.shape or rm.shape != ref.shape or cm.shape != ref.shape:
        raise ComparisonError("Complex rasters and masks must share one 2-D image or 3-D epoch stack shape")
    if not np.iscomplexobj(ref) or not np.iscomplexobj(cand) or rm.dtype != bool or cm.dtype != bool:
        raise ComparisonError("Expected complex rasters and Boolean masks")
    support = rm & cm
    finite = np.isfinite(ref) & np.isfinite(cand)
    nonzero = (np.abs(ref) > 0) & (np.abs(cand) > 0)
    valid = support & finite & nonzero
    n = int(valid.sum())
    if n == 0:
        raise ComparisonError("No common finite, nonzero complex samples")
    a, b = ref[valid].astype(np.complex128), cand[valid].astype(np.complex128)
    phase = np.angle(b * np.conj(a))
    phasor = np.mean(np.exp(1j * phase))
    bias = float(np.angle(phasor))
    centered = np.angle(np.exp(1j * (phase - bias)))
    # Scaling both images protects normalized correlation against overflow.
    a_scaled, b_scaled = a / np.max(np.abs(a)), b / np.max(np.abs(b))
    denominator = math.sqrt(float(np.vdot(a_scaled, a_scaled).real) * float(np.vdot(b_scaled, b_scaled).real))
    correlation = float(abs(np.vdot(a_scaled, b_scaled)) / denominator)
    relative_error = np.abs(b - a) / np.maximum(np.abs(a), np.finfo(float).tiny)
    return {"shape": list(ref.shape), "reference_valid_count": int(rm.sum()),
            "candidate_valid_count": int(cm.sum()), "common_mask_count": int(support.sum()),
            "compared_samples": n, "excluded_nonfinite_or_zero": int(support.sum()) - n,
            "overlap_fraction": n / max(1, int(rm.sum())),
            "phase_bias_rad": bias, "phase_rmse_rad": float(np.sqrt(np.mean(phase**2))),
            "phase_rmse_after_constant_bias_rad": float(np.sqrt(np.mean(centered**2))),
            "phase_abs_p95_rad": float(np.quantile(np.abs(phase), .95)),
            "phase_resultant_length": float(abs(phasor)),
            "complex_correlation": min(1., correlation),
            "relative_complex_error_median": float(np.median(relative_error))}


def geometry_metrics(reference_xyz, candidate_xyz, valid_mask) -> dict:
    ref, cand = np.asarray(reference_xyz), np.asarray(candidate_xyz)
    valid = np.asarray(valid_mask)
    if (ref.ndim not in (3, 4) or ref.shape[-1] != 3 or ref.shape != cand.shape
            or valid.shape != ref.shape[:-1] or valid.dtype != bool):
        raise ComparisonError("Geometry must be matching image/epoch ECEF arrays and a Boolean mask")
    finite = np.isfinite(ref).all(axis=-1) & np.isfinite(cand).all(axis=-1)
    support = finite & valid
    if not support.any():
        raise ComparisonError("No common finite geometry samples")
    norms = np.linalg.norm(cand[support] - ref[support], axis=-1)
    return {"compared_samples": int(support.sum()), "excluded_nonfinite": int((valid & ~finite).sum()),
            "rmse_m": float(np.sqrt(np.mean(norms**2))),
            "p95_m": float(np.quantile(norms, .95)), "max_m": float(norms.max())}


def _load_array(directory: Path, descriptor: dict, label: str):
    if not isinstance(descriptor, dict) or not isinstance(descriptor.get("path"), str):
        raise ComparisonError(f"Missing file descriptor for {label}")
    relative = PurePosixPath(descriptor["path"])
    if relative.is_absolute() or any(p in {".", ".."} or ":" in p for p in relative.parts) or "\\" in descriptor["path"]:
        raise ComparisonError(f"Unsafe relative array path: {label}")
    path = directory.joinpath(*relative.parts).resolve(strict=True)
    if directory not in path.parents or path.suffix != ".npy":
        raise ComparisonError(f"Array must be an .npy file beneath the manifest directory: {label}")
    expected = descriptor.get("sha256", "")
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected) or _hash(path) != expected:
        raise ComparisonError(f"Array checksum does not match: {label}")
    try:
        return np.load(path, mmap_mode="r", allow_pickle=False)
    except (OSError, ValueError) as exc:
        raise ComparisonError(f"Cannot read numerical .npy array: {label}") from exc


def _validate_provenance(body):
    if body.get("schema_version") != "1.0":
        raise ComparisonError("Comparison manifest schema_version must be 1.0")
    kind = body.get("data_kind")
    if kind not in {"real_scene", "synthetic_test_only"}:
        raise ComparisonError("Declare data_kind: real_scene or synthetic_test_only")
    ref, candidate = body.get("reference"), body.get("candidate")
    if not isinstance(ref, dict) or not isinstance(candidate, dict):
        raise ComparisonError("Reference and candidate provenance are required")
    if kind == "real_scene":
        if ref.get("engine") != "ISCE2" or ref.get("commit") != PINNED_ISCE2 or ref.get("reference_tag") != "ISCE2_PINNED_REAL_OUTPUT":
            raise ComparisonError("Real reference must identify the pinned ISCE2 commit and reference tag")
    elif ref.get("reference_tag") != "SYNTHETIC_TEST_ONLY":
        raise ComparisonError("Synthetic references must carry the SYNTHETIC_TEST_ONLY tag")
    if candidate.get("engine") != "isce2-s1" or not candidate.get("version"):
        raise ComparisonError("Candidate engine and version are required")
    for key in ("scene_ids", "input_hashes", "grid_id", "phase_convention", "processing_stage", "height_datum"):
        if not ref.get(key) or ref[key] != candidate.get(key):
            raise ComparisonError(f"Provenance mismatch or absence: {key}")
    if (not isinstance(ref["scene_ids"], list) or not ref["scene_ids"]
            or not all(isinstance(x, str) and x for x in ref["scene_ids"])):
        raise ComparisonError("Scene identifiers are required")
    if not isinstance(ref["input_hashes"], dict) or not ref["input_hashes"] or not all(
            isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) for value in ref["input_hashes"].values()):
        raise ComparisonError("Input hashes must be SHA-256 digests")
    if ref["phase_convention"] != PHASE_CONVENTION or ref["height_datum"] != "ELLIPSOIDAL_H":
        raise ComparisonError("Use explicit matching interferogram phase and ellipsoidal-height conventions")
    scope = None
    if kind == "real_scene":
        try:
            scope = validate_reference_comparison_scope(ref, candidate)
        except ProcessingError as exc:
            raise ComparisonError(str(exc)) from exc
    elif len(ref["scene_ids"]) < 2:
        raise ComparisonError("Synthetic image comparison needs at least two scene identifiers")
    return scope


def evaluate_thresholds(metrics, geometry, thresholds):
    """Evaluate only explicitly supplied numerical thresholds, never science status."""
    if not isinstance(thresholds, dict) or not thresholds:
        raise ComparisonError("Supply a nonempty threshold object to request a numerical gate")
    mapping = {
        "min_overlap_fraction": (metrics["overlap_fraction"], "min"),
        "max_abs_phase_bias_rad": (abs(metrics["phase_bias_rad"]), "max"),
        "max_phase_rmse_rad": (metrics["phase_rmse_rad"], "max"),
        "min_complex_correlation": (metrics["complex_correlation"], "min"),
        "max_relative_complex_error_median": (metrics["relative_complex_error_median"], "max"),
        "max_geometry_rmse_m": (None if geometry is None else geometry["rmse_m"], "max"),
    }
    evaluations = {}
    for key, limit in thresholds.items():
        if key not in mapping or type(limit) not in {int, float} or not math.isfinite(limit) or limit < 0:
            raise ComparisonError(f"Unsupported or invalid threshold: {key}")
        actual, direction = mapping[key]
        if actual is None:
            raise ComparisonError("A geometry threshold requires geometry arrays")
        if key.startswith("min_") and limit > 1:
            raise ComparisonError("Fraction/correlation thresholds must lie in [0, 1]")
        passed = actual >= limit if direction == "min" else actual <= limit
        evaluations[key] = {"value": actual, "limit": limit, "passed": bool(passed)}
    return evaluations


def compare(manifest_path: str | Path, thresholds=None) -> dict:
    manifest_path = Path(manifest_path).resolve(strict=True)
    body = json.loads(manifest_path.read_text(encoding="utf-8"))
    scope = _validate_provenance(body)
    files = body.get("files", {})
    needed = ["reference_complex", "candidate_complex", "reference_mask", "candidate_mask"]
    arrays = {name: _load_array(manifest_path.parent, files.get(name), name) for name in needed}
    if scope is not None:
        for side in ("reference", "candidate"):
            provenance = body[side]
            expected = provenance["output_hashes"]
            for label, file_key in (("complex_sha256", f"{side}_complex"),
                                    ("mask_sha256", f"{side}_mask")):
                descriptor = files[file_key]
                if expected[label] != descriptor.get("sha256"):
                    raise ComparisonError(f"{side} output hash does not bind the compared {file_key} artifact")
        if scope["workflow"] == "multidate_stack":
            if arrays["reference_complex"].ndim != 3 or arrays["reference_complex"].shape[0] != scope["acquisition_count"]:
                raise ComparisonError("Multidate evidence must contain one common-reference plane per acquisition")
        elif arrays["reference_complex"].ndim != 2:
            raise ComparisonError("This workflow comparison requires a single declared image plane")
    metrics = complex_metrics(*(arrays[name] for name in needed))
    geometry = None
    if "reference_xyz" in files or "candidate_xyz" in files:
        if body.get("geometry_coordinates") != "ECEF_METRES":
            raise ComparisonError("Geometry comparison requires geometry_coordinates=ECEF_METRES")
        xyz = [_load_array(manifest_path.parent, files.get(name), name) for name in ("reference_xyz", "candidate_xyz")]
        geometry = geometry_metrics(*xyz, arrays["reference_mask"] & arrays["candidate_mask"])
    checks = None if thresholds is None else evaluate_thresholds(metrics, geometry, thresholds)
    if scope is not None and thresholds is not None:
        missing_thresholds = set(scope["required_thresholds"]) - set(thresholds)
        if missing_thresholds:
            raise ComparisonError("Capability scope is missing required numerical metrics: "
                                  + ", ".join(sorted(missing_thresholds)))
        if scope["workflow"] in {"three_swath_scene", "multidate_stack"} and geometry is None:
            raise ComparisonError("This workflow requires an ECEF geometry comparison")
    return {"schema_version": "1.0", "kind": "DECLARED_REFERENCE_NUMERICAL_COMPARISON",
            "manifest_sha256": _hash(manifest_path), "data_kind": body["data_kind"],
            "reference": body["reference"], "candidate": body["candidate"],
            "complex": metrics, "geometry": geometry, "scope": scope, "threshold_evaluations": checks,
            "numerical_gate_passed": None if checks is None else all(x["passed"] for x in checks.values()),
            "scientific_acceptance": False,
            "provenance_verification": "FILE_HASHES_AND_DECLARED_METADATA_ONLY",
            "reference_authenticity_independently_verified": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--thresholds", help="JSON object with explicit numerical limits")
    args = parser.parse_args(argv)
    try:
        thresholds = None if args.thresholds is None else json.loads(Path(args.thresholds).read_text(encoding="utf-8"))
        report = compare(args.manifest, thresholds)
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2, allow_nan=False)
            stream.write("\n")
        print(json.dumps({"output": str(output), "numerical_gate_passed": report["numerical_gate_passed"],
                          "scientific_acceptance": False}))
        return 1 if report["numerical_gate_passed"] is False else 0
    except (ComparisonError, OSError, ValueError, TypeError) as exc:
        parser.exit(2, f"Reference comparison failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
