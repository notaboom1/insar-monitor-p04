"""Replay the attributed real-data numerical regression, optionally via an EXE.

This is numerical reproducibility, not independent physical or release acceptance.
No network, synthetic radar arrays, MintPy installation, WSL or shell is used.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time

import h5py
import numpy as np

from insar_monitor.processing.native_sbas_workflow import NativeSBASConfig, verify_native_sbas_output
from insar_monitor.resources import fernandina_fixture_directory


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--executable", type=Path, help="Absolute bundled insar-native-sbas executable")
    args = parser.parse_args()
    fixture = fernandina_fixture_directory()
    manifest = json.loads((fixture / "manifest.json").read_text(encoding="utf-8"))
    for record in manifest["files"]:
        path = fixture / record["path"]
        if not path.resolve().is_relative_to(fixture.resolve()) or digest(path) != record["sha256"]:
            raise ValueError("Real-data fixture identity differs from its recorded provenance")
    target = args.output_dir.absolute()
    if target.exists() or target.is_symlink():
        raise ValueError("Regression output must be a new directory")
    target.mkdir(parents=True)
    unicode_path = target / "вхідні дані з пробілами"
    unicode_path.mkdir()
    source = unicode_path / "crop.h5"
    shutil.copyfile(fixture / "crop.h5", source)
    config = NativeSBASConfig(tuple(manifest["reference_pixel_yx"]), manifest["reference_epoch"],
        manifest["uncertainty_mode"], coherence_min=manifest["minimum_coherence"], tile_rows=8)
    params = target / "parameters.json"
    params.write_text(json.dumps(asdict(config), indent=2), encoding="utf-8")
    prefix = [str(args.executable.resolve(strict=True))] if args.executable else [sys.executable, "-m", "insar_monitor.processing.native_sbas_cli"]
    environment = os.environ.copy()
    environment.update({"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"})
    if args.executable:
        for name in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"):
            environment.pop(name, None)
        environment["PATH"] = (str(Path(os.environ["SystemRoot"]) / "System32")
                               if sys.platform == "win32" else "/usr/bin:/bin")
    run_dir = target / "run"
    commands = [prefix + ["run", str(source), "--parameters", str(params), "--output-dir", str(run_dir), "--progress-json"],
                prefix + ["verify", str(run_dir)],
                prefix + ["export-csv", str(run_dir), "--output", str(target / "trajectories.csv")],
                prefix + ["export-mintpy", str(run_dir), "--output-dir", str(target / "mintpy-profile")]]
    started = time.monotonic()
    for i, command in enumerate(commands):
        result = subprocess.run(command, cwd=target, env=environment, capture_output=True, timeout=900)
        (target / f"command-{i}-stdout.json").write_bytes(result.stdout)
        (target / f"command-{i}-stderr.jsonl").write_bytes(result.stderr)
        if result.returncode:
            message = f"Regression command {i} failed with {result.returncode}; inspect retained output"
            stderr_tail = result.stderr[-8192:].decode("utf-8", errors="replace").strip()
            if stderr_tail:
                message += chr(10) + "stderr tail:" + chr(10) + stderr_tail
            raise RuntimeError(message)
    verified = verify_native_sbas_output(run_dir)
    with np.load(fixture / "expected.npz", allow_pickle=False) as expected, h5py.File(run_dir / "native_sbas.h5", "r") as actual:
        values = actual["timeseries"][...]
        wanted = expected["timeseries_m"]
        np.testing.assert_allclose(values, wanted, atol=manifest["absolute_tolerance_m"], rtol=manifest["relative_tolerance"])
        maximum = float(np.max(np.abs(values - wanted)))
    if digest(source) != next(item["sha256"] for item in manifest["files"] if item["path"] == "crop.h5"):
        raise ValueError("Regression modified its input")
    report = {"status": "REAL_DATA_NUMERICAL_REGRESSION_PASSED", "platform": platform.platform(),
              "execution": "bundled_executable" if args.executable else "python_module",
              "executable": str(args.executable) if args.executable else sys.executable,
              "executable_sha256": digest(args.executable) if args.executable else None,
              "user_python_environment_removed_for_bundle": bool(args.executable),
              "elapsed_seconds": time.monotonic() - started,
              "maximum_absolute_difference_m": maximum, "compared_pixels": 32 * 32,
              "native_pixel_counts": verified["run"]["pixel_counts"],
              "absolute_tolerance_m": manifest["absolute_tolerance_m"], "relative_tolerance": manifest["relative_tolerance"],
              "input_sha256": digest(source), "expected_sha256": digest(fixture / "expected.npz"),
              "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
              "clean_machine_acceptance": False,
              "limitations": ["Same prepared real observations and pinned upstream numerical kernel, not independent ground truth.",
                              "Host execution is not a clean Windows installation acceptance."]}
    (target / "regression.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
