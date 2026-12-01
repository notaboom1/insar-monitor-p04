"""Run the actual prepared Fernandina grid and compare its frozen upstream crop.

This is numerical/performance evidence on real prepared data, not independent
physical validation. No network access, synthetic scenes or MintPy import occurs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
from pathlib import Path
import sys
import time

import h5py
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from insar_monitor.processing.native_sbas_workflow import (
    NativeSBASConfig, run_native_sbas, verify_native_sbas_output,
)


def _hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024**2), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--fixture", type=Path,
                        default=Path(__file__).resolve().parents[1] / "tests/data/native_sbas_fernandina")
    args = parser.parse_args(argv)
    if args.report.exists() or args.output_dir.exists():
        parser.error("benchmark output directory and report must be new")
    manifest_path = args.fixture / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for record in manifest["files"]:
        path = args.fixture / record["path"]
        if path.stat().st_size != record["bytes"] or _hash(path) != record["sha256"]:
            raise RuntimeError("frozen upstream fixture integrity mismatch")
    y0, y1, x0, x1 = manifest["source_crop_y0_y1_x0_x1"]
    reference = tuple(manifest["reference_pixel_yx"])
    reference = (reference[0] + y0, reference[1] + x0)
    with h5py.File(args.input, "r") as source:
        input_shape = list(source["displacement"].shape)
    if input_shape != [102, 450, 600]:
        raise RuntimeError("this benchmark requires the full 102 x 450 x 600 Fernandina grid")
    config = NativeSBASConfig(reference_pixel=reference,
        reference_epoch=manifest["reference_epoch"], uncertainty_mode="residual_iid",
        coherence_min=manifest["minimum_coherence"], store_residuals=False,
        tile_rows=8, tile_columns=128, timeout_seconds=1800)
    start = time.perf_counter()
    last_progress = [start - 60]

    def progress(event):
        now = time.perf_counter()
        if now - last_progress[0] >= 10 or event["stage"] != "INVERTING":
            print(json.dumps({"elapsed_seconds": round(now-start, 3), **event}), flush=True)
            last_progress[0] = now

    run = run_native_sbas(args.input, args.output_dir, config=config, progress=progress)
    run_seconds = time.perf_counter() - start
    integrity = verify_native_sbas_output(args.output_dir)["status"]
    with np.load(args.fixture / "expected.npz", allow_pickle=False) as frozen:
        expected = frozen["timeseries_m"].copy()
        expected_used = frozen["used_mask"].copy()
        compared = frozen["compared_mask"].copy()
    with h5py.File(args.output_dir / "native_sbas.h5", "r") as product:
        actual = product["timeseries"][:, y0:y1, x0:x1]
        statuses = product["status"][y0:y1, x0:x1]
        counts = product["numInvIfgram"][y0:y1, x0:x1]
    with h5py.File(args.input, "r") as source:
        values = source["displacement"][:, y0:y1, x0:x1]
        components = source["components"][:, y0:y1, x0:x1]
        anchor_components = source["components"][:, reference[0], reference[1]]
        coherence = source["coherence"][:, y0:y1, x0:x1]
        actual_used = source["valid"][:, y0:y1, x0:x1] & np.isfinite(values)
        actual_used &= (components > 0) & (components == anchor_components[:, None, None])
        actual_used &= np.isfinite(coherence) & (coherence >= manifest["minimum_coherence"])
        if "keep" in source:
            actual_used &= source["keep"][:][:, None, None]
    solved = (statuses == 1) | (statuses == 2)
    support_complete = bool(np.all(solved[compared]))
    masks_equal = bool(np.array_equal(actual_used, expected_used))
    counts_equal = bool(np.array_equal(counts[statuses == 1], expected_used.sum(axis=0)[statuses == 1]))
    difference = actual[:, compared] - expected[:, compared]
    finite = bool(np.isfinite(difference).all())
    matched = bool(finite and np.allclose(actual[:, compared], expected[:, compared],
        rtol=manifest["relative_tolerance"], atol=manifest["absolute_tolerance_m"]))
    peak_rss_bytes = None
    rss_method = "UNAVAILABLE"
    try:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        peak_rss_bytes = int(peak if sys.platform == "darwin" else peak * 1024)
        rss_method = "resource.getrusage(RUSAGE_SELF).ru_maxrss"
    except ImportError:
        pass
    report = {
        "schema_version": "insar-native-sbas-full-grid-benchmark/1",
        "status": "NUMERICAL_REFERENCE_MATCH" if matched and support_complete and masks_equal and counts_equal else "MISMATCH",
        "input": run["input"], "product": run["product"],
        "run_json_sha256": _hash(args.output_dir / "run.json"),
        "input_shape": input_shape, "output_shape": run["shape"],
        "elapsed_run_seconds": run_seconds, "elapsed_total_seconds": time.perf_counter() - start,
        "peak_rss_bytes": peak_rss_bytes, "rss_measurement": rss_method,
        "pixel_counts": run["pixel_counts"], "resources": run["resources"],
        "integrity_verification": integrity, "software": run["software"],
        "benchmark_platform": platform.platform(),
        "comparison": {
            "scope": "only the corresponding frozen 32x32 crop has an upstream numerical oracle",
            "source_crop_y0_y1_x0_x1": [y0, y1, x0, x1], "reference_pixel_yx": list(reference),
            "compared_pixels": int(compared.sum()), "all_compared_pixels_solved": support_complete,
            "retained_masks_identical": masks_equal, "retained_counts_identical": counts_equal,
            "all_compared_values_finite": finite, "timeseries_allclose": matched,
            "maximum_absolute_difference_m": float(np.max(np.abs(difference))) if finite else None,
            "absolute_tolerance_m": manifest["absolute_tolerance_m"],
            "relative_tolerance": manifest["relative_tolerance"],
            "fixture_manifest_sha256": _hash(manifest_path),
            "upstream_commit": manifest["upstream_commit"],
            "upstream_source_sha256": manifest["upstream_source_sha256"],
        },
        "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
        "physical_accuracy_established": False, "raw_slc_processing_executed": False,
        "mintpy_imported": False, "network_access_requested": False,
        "limitations": ["The full raster was processed; frozen upstream equality covers only its 32x32 regression crop.",
                        "Residual-IID uncertainty is conditional on the supplied observations and model.",
                        "Peak RSS is an observed process measurement, not a portable memory guarantee.",
                        "Linux execution does not validate a Windows installer or the complete acquisition pipeline."],
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with args.report.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), flush=True)
    return 0 if report["status"] == "NUMERICAL_REFERENCE_MATCH" else 1


if __name__ == "__main__":
    raise SystemExit(main())
