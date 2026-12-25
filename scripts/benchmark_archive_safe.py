"""Offline synthetic benchmark. Run from the repository root, no downloads."""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time
import tracemalloc
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED

import numpy as np
import tifffile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from isce2_s1.archive_safe_reader import ArchiveOptions, archive_session
from isce2_s1.safe import read_safe, read_burst
from vendor_helpers.isce_synthetic import make_safe


def run(path, project, mode, windows, repeats):
    opts = ArchiveOptions(mode=mode, project=project)
    def measure():
        start = time.perf_counter_ns()
        swath = read_safe(path, archive_options=opts)
        source = swath.bursts[0].measurement
        setup = time.perf_counter_ns()
        h = hashlib.sha256()
        for i, row in windows:
            samples, valid = read_burst(swath.bursts[i], row, row + 32)
            h.update(samples)
            h.update(valid)
        elapsed = time.perf_counter_ns() - start
        return {"open_ms": (setup - start) / 1e6, "windows_ms": (elapsed - (setup - start)) / 1e6,
                "total_ms": elapsed / 1e6, "sha256": h.hexdigest(),
                "cache_payload_bytes_written": 0 if isinstance(source, Path) else source.access()["written_bytes"]}

    gc.collect()
    with archive_session(opts):
        tracemalloc.start()
        try:
            first = measure()
            first["peak_python_bytes"] = tracemalloc.get_traced_memory()[1]
            again = []
            for _ in range(repeats):
                tracemalloc.reset_peak()
                item = measure()
                item["peak_python_bytes"] = tracemalloc.get_traced_memory()[1]
                assert first["sha256"] == item["sha256"]
                again.append(item)
        finally:
            tracemalloc.stop()
    return {"first": first, "repeated": again,
            "median_repeated_ms": statistics.median(x["total_ms"] for x in again),
            "retained_cache_bytes": sum(p.stat().st_size for p in project.rglob("*.tiff"))}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--work", type=Path, default=Path.cwd())
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("Use at least one repeated pass")
    windows = [(0, 0), (1, 400), (0, 200), (1, 16), (1, 480), (0, 120)]
    with tempfile.TemporaryDirectory(dir=args.work.resolve()) as scratch:
        tmp = Path(scratch)
        rng = np.random.default_rng(73)
        signal = rng.integers(-25000, 25000, (2, 512, 2048, 2), dtype=np.int16)
        safe = make_safe(tmp, data=signal[..., 0] + 1j * signal[..., 1], encoding="ci16", rows_per_strip=16)
        del signal
        for target, method in (("direct.zip", ZIP_STORED), ("compressed.zip", ZIP_DEFLATED)):
            with ZipFile(tmp / target, "w", method) as archive:
                for file in sorted(safe.rglob("*")):
                    if file.is_file():
                        archive.write(file, file.relative_to(tmp).as_posix())
        read_burst(read_safe(safe).bursts[0], 0, 1)  # Warm imports. Do not flush OS caches.
        results = {}
        for name, source, mode in (("directory", safe, "stream"),
                                   ("stored", tmp / "direct.zip", "stream"),
                                   ("deflate_stream", tmp / "compressed.zip", "stream"),
                                   ("deflate_cache", tmp / "compressed.zip", "auto")):
            project = tmp / name
            project.mkdir()
            results[name] = run(source, project, mode, windows, args.repeats)
        assert len({v["first"]["sha256"] for v in results.values()}) == 1
        print(json.dumps({"fixture": "synthetic CI16", "shape": [2, 512, 2048],
                          "tiff_bytes": next((safe / "measurement").iterdir()).stat().st_size,
                          "windows": windows, "rows_per_window": 32,
                          "python": platform.python_version(), "os": platform.platform(),
                          "numpy": np.__version__, "tifffile": tifffile.__version__,
                          "memory": "tracemalloc peak, not total RSS",
                          "disk": "logical TIFF cache payload, excludes fixtures and filesystem overhead",
                          "scope": "read_safe + six windows + output digest per pass, same job, warm OS caches",
                          "results": results}, indent=2))


if __name__ == "__main__":
    main()
