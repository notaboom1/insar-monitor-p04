"""Bounded comparison with two functions from an external pinned MintPy source.

This compares the displacement least-squares kernel, not a full MintPy workflow,
unwrapping, corrections, geodesy or accuracy against independent measurements.
Upstream GPL source is supplied separately with its original LICENSE; it is not
copied into the application. Only its exact pinned hash may be evaluated.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import platform
import tempfile
import time

import numpy as np
from scipy import linalg

from insar_monitor.artifact_helpers import new_json, protect_output
from insar_monitor.processing.native_sbas import invert_pixel
from insar_monitor.processing.native_sbas_io import StackReader


UPSTREAM_COMMIT = "054c6010b5e40e98fe16e283121fdd1ae4bc1732"
UPSTREAM_SHA256 = "1f4337ca4a67b85324a070d4f8ff7238100656c8ac2392ce9b4e2f2a2b31ada6"
UPSTREAM_LICENSE_SHA256 = "2c786535db9cc27ea36a2a569498023ff087e724ace1ade9682382a2d9b12290"


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_pinned_upstream(path: Path):
    """Load only reviewed functions from hash-pinned externally retained source."""
    if not path.is_file() or path.stat().st_size > 1024 * 1024:
        raise ValueError("Upstream source must be an existing bounded file")
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != UPSTREAM_SHA256:
        raise ValueError("Upstream source is not the reviewed pinned revision")
    license_path = path.parent / "LICENSE"
    if not license_path.is_file() or _sha256(license_path) != UPSTREAM_LICENSE_SHA256:
        raise ValueError("Retain the exact upstream LICENSE beside its source")
    tree = ast.parse(payload, filename=str(path))
    names = {"estimate_timeseries", "skip_invalid_obs"}
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    if {node.name for node in functions} != names or len(functions) != len(names):
        raise ValueError("Pinned source lacks the expected independent functions")
    scope = {"np": np, "linalg": linalg}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(path), "exec"), scope)
    return scope["estimate_timeseries"]


def compare(stack_path: Path, upstream_source: Path, output: Path, *, reference_pixel,
            input_format="native", min_coherence=0.0, max_pixels=1024,
            weighting="none", atol_m=1e-7, rtol=1e-6, reference_npz: Path | None = None):
    """Compare the same referenced/masked observations on predetermined pixels."""
    if (isinstance(max_pixels, bool) or not isinstance(max_pixels, int) or not 1 <= max_pixels <= 4096):
        raise ValueError("max_pixels must lie in [1,4096]")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or
           not math.isfinite(v) or v < 0 for v in (min_coherence, atol_m, rtol)) or min_coherence > 1:
        raise ValueError("Explicit coherence/tolerance values must be finite and nonnegative")
    if weighting not in ("none", "input_variance"):
        raise ValueError("Only unweighted or explicit diagonal-variance comparison is supported")
    protect_output(output, [stack_path, upstream_source, upstream_source.parent / "LICENSE"], new_file=True)
    if reference_npz is not None:
        protect_output(reference_npz, [stack_path, upstream_source, upstream_source.parent / "LICENSE", output], new_file=True)
    source_before = _sha256(stack_path)
    upstream = load_pinned_upstream(upstream_source)
    start = time.monotonic()
    counts = {}
    records = []
    compared = 0
    max_error = 0.0
    total_squared_error = 0.0
    total_samples = 0
    with StackReader(stack_path, input_format=input_format) as reader:
        m, height, width = reader.shape
        n = len(reader.dates)
        frozen_values = frozen_used = frozen_compared = None
        if reference_npz is not None:
            if height * width > 4096:
                raise ValueError("Frozen reference export requires a bounded crop of at most 4096 pixels")
            frozen_values = np.full((n, height, width), np.nan, dtype=np.float32)
            frozen_used = np.zeros((m, height, width), dtype=bool)
            frozen_compared = np.zeros((height, width), dtype=bool)
        ry, rx = reference_pixel
        if not 0 <= ry < height or not 0 <= rx < width:
            raise ValueError("Reference pixel lies outside the stack")
        if min_coherence > 0 and not reader.has_coherence:
            raise ValueError("Requested coherence mask is unavailable")
        if weighting == "input_variance" and reader.uncertainty_type != "VARIANCE":
            raise ValueError("Diagonal-variance benchmark requires an actual input variance dataset")
        if (weighting == "input_variance" and
                tuple(reference_pixel) != reader.uncertainty_reference_pixel):
            raise ValueError("Input variance belongs to another spatial reference pixel")
        # Construct the comparison operator independently of our engine helper.
        full = np.zeros((m, n))
        for row, (first, second) in enumerate(reader.pairs):
            full[row, first] = -1
            full[row, second] = 1
        design = full[:, 1:]
        reference = reader.read_tile(int(ry), int(ry) + 1)
        reference_value = reference["displacement_m"][:, 0, rx]
        reference_valid = reference["valid"][:, 0, rx] & reader.keep
        if reader.has_components:
            reference_components = reference["components"][:, 0, rx]
            reference_valid &= reference_components > 0
        if reader.has_coherence:
            reference_valid &= reference["coherence"][:, 0, rx] >= min_coherence
        limit = min(max_pixels, height * width)
        for row in range((limit + width - 1) // width):
            tile = reader.read_tile(row, row + 1)
            for column in range(min(width, limit - row * width)):
                observations = tile["displacement_m"][:, 0, column] - reference_value
                used = tile["valid"][:, 0, column] & reference_valid
                if reader.has_components:
                    labels = tile["components"][:, 0, column]
                    used &= (labels > 0) & (labels == reference_components)
                if reader.has_coherence:
                    used &= tile["coherence"][:, 0, column] >= min_coherence
                variance = None
                weight_sqrt = None
                mode = "none"
                # At the reference pixel the contrast is identically zero.
                # A declared zero variance there must not be inverted as noise.
                if weighting == "input_variance" and (row, column) != (ry, rx):
                    candidate = tile["variance_m2"]
                    variance = candidate if candidate.ndim == 1 else candidate[:, 0, column]
                    weight_sqrt = (1 / np.sqrt(variance))[:, None]
                    mode = "provided"
                native = invert_pixel(observations, reader.pairs, n, valid=used,
                                      covariance_m2=variance, uncertainty_mode=mode)
                if frozen_used is not None:
                    frozen_used[:, row, column] = used
                counts[native.status] = counts.get(native.status, 0) + 1
                if native.status != "SOLVED":
                    records.append({"pixel_yx": [row, column], "native_status": native.status,
                                    "compared": False, "valid_ifgrams": int(used.sum())})
                    continue
                upstream_y = np.where(used, observations, np.nan)[:, None]
                expected, _, count = upstream(
                    design, None, upstream_y, None, weight_sqrt=weight_sqrt,
                    min_norm_velocity=False, rcond=1e-12, min_redundancy=1.0,
                    inv_quality_name="no", print_msg=False,
                )
                expected = np.asarray(expected[:, 0], dtype=np.float64)
                if count != int(used.sum()) or not np.isfinite(expected).all():
                    raise ValueError("Upstream did not invert the same finite observation set")
                errors = native.timeseries_m - expected
                error = float(np.max(np.abs(errors)))
                tolerance = atol_m + rtol * np.abs(expected)
                agrees = bool(np.all(np.abs(errors) <= tolerance))
                if frozen_values is not None:
                    frozen_values[:, row, column] = expected
                    frozen_compared[row, column] = True
                compared += 1
                max_error = max(max_error, error)
                total_squared_error += float(errors @ errors)
                total_samples += n
                records.append({"pixel_yx": [row, column], "native_status": native.status,
                                "compared": True, "valid_ifgrams": int(used.sum()),
                                "max_absolute_difference_m": error, "within_predeclared_tolerance": agrees})
        metadata = {"dates": list(reader.dates), "shape": list(reader.shape),
                    "time_basis": reader.time_basis, "input_metadata": reader.metadata,
                    "input_components_used": reader.has_components,
                    "input_coherence_used": reader.has_coherence,
                    "input_uncertainty_type": reader.uncertainty_type}
    if _sha256(stack_path) != source_before:
        raise ValueError("Input stack changed during the comparison")
    mismatches = sum(item.get("within_predeclared_tolerance") is False for item in records)
    status = ("NO_COMPARABLE_PIXELS" if compared == 0 else
              "NUMERICAL_KERNEL_MISMATCH" if mismatches else "NUMERICAL_KERNEL_AGREEMENT_OBSERVED")
    report = {
        "kind": "NATIVE_SBAS_PINNED_MINTPY_KERNEL_COMPARISON", "status": status,
        "input": {"path": str(stack_path), "sha256": source_before, **metadata},
        "upstream": {"repository": "https://github.com/insarlab/MintPy", "commit": UPSTREAM_COMMIT,
                     "source_sha256": UPSTREAM_SHA256, "license_sha256": UPSTREAM_LICENSE_SHA256,
                     "functions": ["estimate_timeseries", "skip_invalid_obs"], "full_mintpy_imported": False,
                     "mode": "min_norm_velocity=False", "rcond": 1e-12, "output_dtype": "float32"},
        "comparison_protocol": {"reference_pixel_yx": list(reference_pixel), "temporal_reference_index": 0,
                                "pixel_selection": "first bounded row-major pixels; independent of comparison results",
                                "maximum_pixels": max_pixels, "minimum_coherence": min_coherence,
                                "weighting": weighting, "absolute_tolerance_m": atol_m, "relative_tolerance": rtol},
        "native_status_counts": counts, "compared_pixels": compared, "mismatched_pixels": mismatches,
        "maximum_absolute_difference_m": max_error if compared else None,
        "root_mean_square_difference_m": math.sqrt(total_squared_error / total_samples) if total_samples else None,
        "elapsed_seconds": time.monotonic() - start, "pixels": records,
        "software": {"python": platform.python_version(), **{name: importlib.metadata.version(name)
                     for name in ("numpy", "scipy", "h5py")}},
        "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
        "limitations": ["This is an upstream numerical kernel comparison, not a full MintPy execution.",
                        "The two solvers consume the same normalized phase-derived measurements and masks.",
                        "No independent ground displacement, phase ambiguity or atmospheric accuracy is validated.",
                        "The selected spatial reference is a numerical gauge, not a certified stable control.",
                        "These numerical tolerances are not physical displacement accuracy limits.",
                        "Velocity/covariance correctness is tested separately against analytic fixtures."],
    }
    if reference_npz is not None:
        reference_npz.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=".frozen-upstream-", suffix=".npz", dir=reference_npz.parent)
        staging = Path(temporary)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                np.savez_compressed(
                    stream, timeseries_m=frozen_values, used_mask=frozen_used, compared_mask=frozen_compared,
                    dates=np.asarray(metadata["dates"]), reference_pixel_yx=np.asarray(reference_pixel, dtype=np.int64),
                    input_sha256=np.asarray(source_before), upstream_source_sha256=np.asarray(UPSTREAM_SHA256),
                    upstream_commit=np.asarray(UPSTREAM_COMMIT),
                    minimum_coherence=np.asarray(min_coherence), absolute_tolerance_m=np.asarray(atol_m),
                    relative_tolerance=np.asarray(rtol), temporal_reference_index=np.asarray(0, dtype=np.int64),
                )
                stream.flush()
                os.fsync(stream.fileno())
            os.link(staging, reference_npz)
        finally:
            staging.unlink(missing_ok=True)
        report["frozen_reference"] = {"path": str(reference_npz), "sha256": _sha256(reference_npz),
                                      "bytes": reference_npz.stat().st_size,
                                      "purpose": "Offline numerical regression; not independent physical truth"}
    new_json(output, report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stack", type=Path)
    parser.add_argument("--upstream-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--reference-pixel", type=int, nargs=2, required=True, metavar=("Y", "X"))
    parser.add_argument("--input-format", choices=("native", "mintpy"), default="native")
    parser.add_argument("--min-coherence", type=float, default=0.0)
    parser.add_argument("--max-pixels", type=int, default=1024)
    parser.add_argument("--weighting", choices=("none", "input_variance"), default="none")
    parser.add_argument("--atol-m", type=float, default=1e-7)
    parser.add_argument("--rtol", type=float, default=1e-6)
    parser.add_argument("--reference-npz", type=Path, help="New bounded frozen upstream arrays for offline CI regression")
    args = parser.parse_args(argv)
    try:
        report = compare(args.stack, args.upstream_source, args.output, reference_pixel=args.reference_pixel,
                         input_format=args.input_format, min_coherence=args.min_coherence,
                         max_pixels=args.max_pixels, weighting=args.weighting, atol_m=args.atol_m, rtol=args.rtol,
                         reference_npz=args.reference_npz)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Numerical benchmark failed: {exc}\n")
    print(json.dumps({key: report[key] for key in ("status", "compared_pixels", "mismatched_pixels",
                                                  "maximum_absolute_difference_m", "elapsed_seconds")}, indent=2))
    return 0 if report["status"] == "NUMERICAL_KERNEL_AGREEMENT_OBSERVED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
