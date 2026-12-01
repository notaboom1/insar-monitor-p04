"""Exercise an installed wheel outside the checkout, without source-path imports.

First install the wheel with ``python -m pip install --no-deps --target TARGET WHEEL``
in a Python environment containing requirements-runtime.txt. This runner records
the distribution identity, executes the actual runtime LP probe, and evaluates
the packaged synthetic scenario against its known truth.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installed-target", required=True, type=Path)
    parser.add_argument("--wheel", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    target = args.installed_target.resolve(strict=True)
    wheel = args.wheel.resolve(strict=True)
    env = os.environ.copy()
    env.pop("PYTHONHOME", None)
    env.pop("PSINSAR_NATIVE_LIBRARY", None)
    env.update(PYTHONPATH=str(target), PSINSAR_NATIVE="off",
               OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
    records = []
    with tempfile.TemporaryDirectory(prefix="psinsar-wheel-check-") as scratch:
        def execute(arguments: list[str]) -> dict:
            started = time.perf_counter()
            proc = subprocess.run([sys.executable, *arguments], cwd=scratch, env=env,
                                  text=True, encoding="utf-8", capture_output=True,
                                  timeout=300, check=False)
            if proc.returncode:
                raise RuntimeError(f"Wheel check exited {proc.returncode}: {proc.stderr[-4000:]}")
            events = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
            if not events:
                raise RuntimeError("Wheel check did not return a JSON event")
            records.append({"arguments": arguments, "exit_code": proc.returncode,
                            "seconds": time.perf_counter() - started,
                            "stderr": proc.stderr[-2000:]})
            return events[-1]

        identity = execute(["-c", (
            "import json, pathlib, importlib.metadata, psinsar; "
            "print(json.dumps({'module_path':str(pathlib.Path(psinsar.__file__).resolve()),"
            "'module_version':psinsar.__version__,"
            "'distribution_version':importlib.metadata.version('psinsar-engine'),"
            "'source_sha256':pathlib.Path(psinsar.__file__).with_name('source.sha256').read_text().strip()}))"
        )])
        if not Path(identity["module_path"]).is_relative_to(target):
            raise RuntimeError("The imported package is not the installed wheel target")
        if identity["module_version"] != identity["distribution_version"]:
            raise RuntimeError("Module and distribution versions disagree")
        runtime = execute(["-m", "psinsar", "check-runtime"])
        if runtime["status"] != "PASSED_RUNTIME_CHECK":
            raise RuntimeError("The packaged numerical runtime probe failed")
        demo = execute(["-m", "psinsar", "demo", "--output", str(Path(scratch) / "demo")])
        if demo["synthetic_validation"]["status"] != "PASSED_SYNTHETIC_ONLY":
            raise RuntimeError("The installed wheel failed the known-truth synthetic criteria")
    report = {
        "schema": "psinsar.wheel_acceptance/1",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "status": "PASSED_DISTRIBUTION_RUNTIME_AND_SYNTHETIC_ONLY",
        "platform": platform.platform(), "python": platform.python_version(),
        "wheel": {"name": wheel.name, "bytes": wheel.stat().st_size,
                  "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest()},
        "identity": identity, "imported_from_installed_target": True,
        "working_directory_outside_checkout": True,
        "runtime": runtime, "synthetic": demo["synthetic_validation"],
        "commands": records,
        "windows_execution": platform.system() == "Windows",
        "stamps_parity_established": False, "physical_accuracy_established": False,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "wheel": report["wheel"],
                      "identity": identity, "synthetic": report["synthetic"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
