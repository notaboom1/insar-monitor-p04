"""Install a produced PS wheel in a clean venv and run its native kernel."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


_CHECK = r'''
import hashlib, json, pathlib, sys
import numpy as np
import psinsar
from importlib.resources import files
from psinsar.native import grid_fit, native_status

prefix = pathlib.Path(sys.prefix).resolve()
module_path = pathlib.Path(psinsar.__file__).resolve()
assert module_path.is_relative_to(prefix), (module_path, prefix)
status = native_status()
assert status["available"] and status["abi_version"] == 1, status
assert pathlib.Path(status["path"]).name.casefold() == "pskernels.dll", status
heights = np.arange(-10.0, 12.0, 2.0)
sensitivity = np.array([[-0.11, -0.06, -0.02, 0.03, 0.08, 0.13, 0.19]], dtype=np.float64)
valid = np.ones_like(sensitivity, dtype=bool)
phase = np.angle(np.exp(1j * (4.0 * sensitivity + 0.27)))
fit = grid_fit(phase, sensitivity, valid, heights, 3)
assert fit is not None and fit.dem_error_m.tolist() == [4.0], fit
assert fit.observations.tolist() == [7] and fit.coherence[0] > 0.999999, fit
package = files("psinsar")
license_bytes = package.joinpath("LICENSE").read_bytes()
notice_bytes = package.joinpath("NOTICE.md").read_bytes()
assert b"MIT License" in license_bytes and b"third-party components" in notice_bytes.lower()
print(json.dumps({"psinsar_file": str(module_path), "prefix": str(prefix),
    "native_status": status, "numeric_operation": {"dem_error_m": fit.dem_error_m.tolist(),
    "observations": fit.observations.tolist(), "coherence": fit.coherence.tolist()},
    "license_sha256": hashlib.sha256(license_bytes).hexdigest(),
    "notice_sha256": hashlib.sha256(notice_bytes).hexdigest()}, indent=2))
'''


def _run(args, *, cwd, env, log):
    result = subprocess.run([str(value) for value in args], cwd=cwd, env=env,
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
    Path(log).write_text(result.stdout + result.stderr, encoding="utf-8")
    if result.returncode:
        raise RuntimeError(f"Command failed with code {result.returncode}: {args[0]}; see {log}")
    return result.stdout.strip()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    repo = Path(__file__).resolve().parents[1]
    wheels = sorted(path for path in args.wheel_dir.resolve(strict=True).glob("insar_monitor-*.whl"))
    if len(wheels) != 1:
        raise ValueError("Expected exactly one current insar_monitor wheel")
    wheel = wheels[0]
    output = args.output_dir.absolute()
    if output.exists() or output.is_symlink():
        raise ValueError("Installed-wheel output directory must be new")
    output.mkdir(parents=True)
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        wheel_info = next(name for name in names if name.endswith(".dist-info/WHEEL"))
        wheel_metadata = archive.read(wheel_info).decode("utf-8")
        native_path = "psinsar/_native/pskernels.dll"
        license_path, notice_path = "psinsar/LICENSE", "psinsar/NOTICE.md"
        for name in (native_path, license_path, notice_path):
            if name not in names:
                raise ValueError(f"The produced wheel is missing required payload: {name}")
        if "Root-Is-Purelib: false" not in wheel_metadata or "Tag: py3-none-win_amd64" not in wheel_metadata:
            raise ValueError("A Windows wheel carrying native libraries must use the py3-none-win_amd64 tag")
        expected = {
            "license": hashlib.sha256((repo / "third_party/psinsar-engine-0.2.0/LICENSE").read_bytes()).hexdigest(),
            "notice": hashlib.sha256((repo / "third_party/psinsar-engine-0.2.0/NOTICE.md").read_bytes()).hexdigest(),
        }
        actual = {"license": hashlib.sha256(archive.read(license_path)).hexdigest(),
                  "notice": hashlib.sha256(archive.read(notice_path)).hexdigest()}
        if actual != expected:
            raise ValueError("PS wheel license or NOTICE differs from the upstream component files")
        native_sha256 = hashlib.sha256(archive.read(native_path)).hexdigest()
    with tempfile.TemporaryDirectory(prefix="insar-ps-wheel-", dir=output) as temporary:
        clean = Path(temporary)
        venv = clean / "venv"
        _run([sys.executable, "-m", "venv", venv], cwd=clean, env=os.environ.copy(), log=output / "venv-create.log")
        python = venv / "Scripts/python.exe" if os.name == "nt" else venv / "bin/python"
        environment = dict(os.environ)
        for name in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "PSINSAR_NATIVE_LIBRARY"):
            environment.pop(name, None)
        environment.update({"PYTHONNOUSERSITE": "1", "PSINSAR_NATIVE": "require"})
        _run([python, "-m", "pip", "install", "--disable-pip-version-check", f"{wheel}[ps-engine]"],
             cwd=clean, env=environment, log=output / "wheel-install.log")
        numeric = _run([python, "-c", _CHECK], cwd=clean, env=environment, log=output / "installed-wheel-check.log")
    check = json.loads(numeric)
    report = {"status": "PASSED", "scope": "installed_wheel_private_venv_native_numerical_operation",
              "wheel": str(wheel), "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
              "wheel_tags": [line.split(": ", 1)[1] for line in wheel_metadata.splitlines() if line.startswith("Tag: ")],
              "native_dll_sha256": native_sha256, "packaged_notices": actual,
              "installed_check": check, "source_checkout_imported": False,
              "scientific_acceptance": False}
    (output / "wheel-install-report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
