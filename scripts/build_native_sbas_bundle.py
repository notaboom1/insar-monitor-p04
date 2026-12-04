"""Build the native SBAS component for the current OS, never cross-compile.

Developer/CI command. A Windows bundle must be built and tested on Windows.
The resulting onedir component is intended to be included in the app installer.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True, help="New owned build directory")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    output = args.output_dir.absolute()
    if output.exists() or output.is_symlink():
        parser.error("output directory already exists; select a new path")
    if importlib.metadata.version("pyinstaller") != "6.22.3":
        parser.error("build requires PyInstaller 6.22.3; install it in the developer build environment")
    output.mkdir(parents=True)
    engine_sources = tuple(root / "src" / "insar_monitor" / "processing" / name for name in (
        "native_sbas_workflow.py", "native_sbas_io.py", "native_sbas.py",
        "native_sbas_sparse.py", "native_sbas_corrections.py"))
    command = [sys.executable, "-m", "PyInstaller", "--onedir", "--name", "insar-native-sbas",
               "--distpath", str(output / "dist"), "--workpath", str(output / "build"),
               "--specpath", str(output), "--paths", str(root / "src"),
               "--copy-metadata", "numpy", "--copy-metadata", "scipy", "--copy-metadata", "h5py",
               str(root / "scripts" / "native_sbas_worker.py")]
    for source in engine_sources:
        command.extend(["--add-data", f"{source}{os.pathsep}insar_monitor/processing"])
    subprocess.run(command, cwd=root, check=True, timeout=1800)
    bundle = output / "dist" / "insar-native-sbas"
    executable = bundle / ("insar-native-sbas.exe" if sys.platform == "win32" else "insar-native-sbas")
    subprocess.run([str(executable), "--version"], check=True, timeout=60)
    embedded_source_dir = bundle / "_internal" / "insar_monitor" / "processing"
    for source in engine_sources:
        packaged = embedded_source_dir / source.name
        if (packaged.is_symlink() or not packaged.is_file()
                or packaged.read_bytes() != source.read_bytes()):
            raise RuntimeError(f"PyInstaller bundle omitted or changed engine fingerprint source: {source.name}")
    records = []
    for path in sorted(bundle.rglob("*")):
        if path.is_file():
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            records.append({"path": path.relative_to(bundle).as_posix(), "bytes": path.stat().st_size, "sha256": digest})
    report = {"state": "BUILT_VERSION_COMMAND_PASSED", "platform": platform.platform(),
              "machine": platform.machine(), "python": platform.python_version(),
              "pyinstaller": "6.22.3", "files": records,
              "scientific_readiness": "NOT_VALIDATED", "clean_machine_acceptance": False,
              "note": "Run the real-data regression through this executable; build success is not release acceptance."}
    (output / "bundle-manifest.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
