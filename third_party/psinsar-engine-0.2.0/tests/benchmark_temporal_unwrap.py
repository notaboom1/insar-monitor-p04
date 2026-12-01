"""Reproduce the bounded space-time numerical benchmark, separate from pytest.

Run from the project directory:
    PYTHONPATH=src python tests/benchmark_temporal_unwrap.py
Windows after installing the wheel:
    python tests/benchmark_temporal_unwrap.py

The default contains 4,096 points and 76 acquisitions. It includes nonlinear
motion, absolute spatial gradients above pi, and per-point temporal increments
above 2*pi while the spatial gradients of interval changes stay resolvable.
No benchmark result is a claim of independent physical validation.
"""
import argparse
import json
import platform
import time

import numpy as np

from psinsar.network import build_network
from psinsar.temporal_unwrap import unwrap_space_time


def benchmark(side=64, epochs=76):
    if side < 3 or epochs < 20:
        raise ValueError("Benchmark needs side >= 3 and epochs >= 20")
    yy, xx = np.mgrid[:side, :side]
    xy = np.column_stack((xx.ravel(), yy.ravel())) * 30.
    time_fraction = np.linspace(0, 1, epochs)
    evolution = 3.6 * np.sin(np.pi * time_fraction) + 4 * time_fraction
    truth = (xx.ravel() + .18 * yy.ravel())[:, None] * evolution
    phase = np.arctan2(np.sin(truth), np.cos(truth))
    network = build_network(xy, neighbors=4, max_edge_length_m=43)
    started = time.perf_counter()
    result = unwrap_space_time(phase, network, days=np.arange(epochs) * 12.)
    elapsed = time.perf_counter() - started
    peak_rss_mib = None
    if platform.system() == "Linux":
        import resource
        peak_rss_mib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    finite_fraction = float(np.isfinite(result.phase_rad).mean())
    error = float(np.nanmax(np.abs(result.phase_rad - truth)))
    return {
        "fixture": "analytic_nonlinear_large_spatial_and_temporal_cycles",
        "points": len(xy), "epochs": epochs, "elapsed_seconds": elapsed,
        "finite_fraction": finite_fraction, "max_absolute_error_rad": error,
        "temporal_links": result.diagnostics["temporal_link_count"],
        "peak_rss_linux_mib": peak_rss_mib,
        "max_true_temporal_increment_rad": float(np.max(np.abs(np.diff(truth, axis=1)))),
        "quality_status": result.diagnostics["quality_status"],
        "analytic_recovery_pass": finite_fraction == 1 and error < 1e-8,
        "platform": platform.system(), "scientific_status": "NOT_INDEPENDENTLY_VALIDATED",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--side", type=int, default=64)
    parser.add_argument("--epochs", type=int, default=76)
    args = parser.parse_args()
    report = benchmark(args.side, args.epochs)
    print(json.dumps(report, indent=2, allow_nan=False))
    raise SystemExit(0 if report["analytic_recovery_pass"] else 1)
