"""Fail early when the checked-out native Windows release contract is incomplete."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

from native_release_contract import (
    FORBIDDEN_STALE_PATHS, PS_KERNEL_SOURCE, PS_NATIVE_ROOT, PS_NATIVE_TEST,
    REQUIRED_NATIVE_RELEASE_INPUTS,
)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "src"))
    missing = [name.as_posix() for name in REQUIRED_NATIVE_RELEASE_INPUTS
               if not (root / name).is_file() or (root / name).is_symlink()]
    stale = []
    workflow = (root / ".github/workflows/native-desktop.yml").read_text(encoding="utf-8")
    sbas_workflow = (root / ".github/workflows/native-sbas.yml").read_text(encoding="utf-8")
    builder = (root / "scripts/build_native_desktop_windows.py").read_text(encoding="utf-8")
    for forbidden in FORBIDDEN_STALE_PATHS:
        candidates = (workflow, sbas_workflow, builder)
        if any(forbidden in content for content in candidates):
            stale.append(forbidden)
    if PS_NATIVE_ROOT.as_posix() not in workflow or PS_NATIVE_TEST.parent.as_posix() not in workflow:
        stale.append("native-desktop workflow does not reference the canonical PS source/test paths")
    if "src/insar_monitor/desktop_examples/fernandina/**" not in sbas_workflow:
        stale.append("native-sbas workflow path filter omits the packaged Fernandina fixture")
    try:
        from insar_monitor.resources import FERNANDINA_MANIFEST_SHA256, fernandina_fixture_directory
        fixture = fernandina_fixture_directory()
        manifest_sha256 = __import__("hashlib").sha256((fixture / "manifest.json").read_bytes()).hexdigest()
        if manifest_sha256 != FERNANDINA_MANIFEST_SHA256:
            stale.append("Fernandina manifest identity changed")
    except Exception as exc:
        fixture, manifest_sha256 = None, None
        missing.append(f"packaged Fernandina fixture validation failed: {type(exc).__name__}: {exc}")
    try:
        revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True,
                                  capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        revision = None
        missing.append("git HEAD is unavailable; release inputs cannot be tied to a source revision")
    report = {"status": "PASSED" if not missing and not stale else "FAILED",
              "scope": "native_windows_release_source_preflight",
              "repository": str(root), "revision": revision,
              "ps_native_source": PS_KERNEL_SOURCE.as_posix(),
              "ps_native_test": PS_NATIVE_TEST.as_posix(),
              "fernandina_fixture": str(fixture) if fixture else None,
              "fernandina_manifest_sha256": manifest_sha256,
              "required_inputs_checked": len(REQUIRED_NATIVE_RELEASE_INPUTS),
              "missing_or_unreadable": missing, "stale_contract_references": stale}
    if args.report:
        path = args.report.absolute()
        if path.exists() or path.is_symlink():
            raise ValueError("Preflight report path must be new")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["status"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
