"""Fail-closed MintPy time-series adapter for a validated ISCE2 SBAS graph.

Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section B4, C.
Scope: Приймати валідовані unwrapped IFG/geometry, виконувати inversion/corrections, зберігати native artifacts; не приймати raw SLC як готовий input.

The adapter uses a caller-selected coherent reference point and writes native
MintPy artifacts. File presence is structural evidence, not scientific QA.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
from pathlib import Path
from typing import Any, Sequence

IMPLEMENTED = True
TODO_ID = "P1.4"

_DATE_PAIR = re.compile(r"^20\d{6}_20\d{6}$")
# MintPy smallbaselineApp stores its loaded stack under inputs/, while derived
# time-series products live in the work directory. Preserve native relative paths.
_REQUIRED_PRODUCTS = ("inputs/ifgramStack.h5", "timeseries.h5", "velocity.h5",
                      "temporalCoherence.h5", "maskTempCoh.h5")


class MintPyAdapterError(ValueError):
    """Stable fail-closed error from MintPy template/run/output handling."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def _validate_network(stack_root: Path, network_report: dict[str, Any]) -> None:
    if (network_report.get("kind") != "SBAS_NETWORK_PREFLIGHT_NOT_PROCESSED"
            or network_report.get("status") != "SBAS_GRAPH_READY_FOR_MINTPY"
            or network_report.get("processing_executed") is not False
            or network_report.get("scientific_readiness") != "NOT_VALIDATED"):
        raise MintPyAdapterError("NETWORK_NOT_READY", "expected an unprocessed accepted SBAS graph report")
    if Path(network_report.get("stack_root", "")).resolve() != stack_root.resolve():
        raise MintPyAdapterError("STACK_IDENTITY_MISMATCH", "SBAS report belongs to another ISCE2 stack")
    graph = network_report.get("network", {})
    if not graph.get("connected") or graph.get("cycle_count", 0) < 1:
        raise MintPyAdapterError("NETWORK_NOT_REDUNDANT", "MintPy requires a connected graph with at least one cycle")


def _validate_stack_files(stack_root: Path, swath: str) -> dict[str, Any]:
    from .isce2 import verify_stack_outputs
    try:
        output_check = verify_stack_outputs(stack_root, workflow="interferogram", coregistration="geometry")
    except (OSError, ValueError) as exc:
        raise MintPyAdapterError("ISCE2_STACK_INVALID", str(exc)) from exc
    if swath not in {"IW1", "IW2", "IW3"}:
        raise MintPyAdapterError("SWATH_INVALID", "swath must be IW1, IW2 or IW3")
    required = {
        "metadata": stack_root / "reference" / f"{swath}.xml",
        "baseline_directory": stack_root / "baselines",
        "dem": stack_root / "merged" / "geom_reference" / "hgt.rdr",
        "latitude_lookup": stack_root / "merged" / "geom_reference" / "lat.rdr",
        "longitude_lookup": stack_root / "merged" / "geom_reference" / "lon.rdr",
        "los_geometry": stack_root / "merged" / "geom_reference" / "los.rdr",
        "shadow_mask": stack_root / "merged" / "geom_reference" / "shadowMask.rdr",
    }
    for label, path in required.items():
        if label == "baseline_directory":
            if not path.is_dir() or not any(path.rglob("*.txt")):
                raise MintPyAdapterError("MINTPY_BASELINES_MISSING", "ISCE2 baseline directory is missing or empty")
        elif not path.is_file() or path.stat().st_size <= 0:
            raise MintPyAdapterError("MINTPY_GEOMETRY_MISSING", f"required ISCE2 {label} asset is missing")
    return {"isce2_output_check": output_check,
            "geometry_assets": {key: str(value) for key, value in required.items()}}


def create_mintpy_template(stack_root: Path, network_report: dict[str, Any],
                           template_path: Path, *, reference_lalo: Sequence[float],
                           swath: str = "IW2") -> dict[str, Any]:
    """Write a minimal ISCE2-to-MintPy template with explicit input paths/reference."""
    root = Path(stack_root).resolve(strict=True)
    _validate_network(root, network_report)
    inputs = _validate_stack_files(root, swath)
    if len(reference_lalo) != 2:
        raise MintPyAdapterError("REFERENCE_POINT_INVALID", "reference_lalo must be latitude,longitude")
    try:
        lat, lon = map(float, reference_lalo)
    except (TypeError, ValueError) as exc:
        raise MintPyAdapterError("REFERENCE_POINT_INVALID", "reference coordinates must be numeric") from exc
    if not math.isfinite(lat) or not math.isfinite(lon) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise MintPyAdapterError("REFERENCE_POINT_INVALID", "reference coordinates are outside geographic bounds")
    pair_root = root / "merged" / "interferograms"
    pairs = sorted(p for p in pair_root.iterdir() if p.is_dir() and _DATE_PAIR.fullmatch(p.name))
    expected_pairs = {
        f"{network_report['acquisitions'][edge['i']]['date'][:10].replace('-', '')}_"
        f"{network_report['acquisitions'][edge['j']]['date'][:10].replace('-', '')}"
        for edge in network_report["network"].get("edges", [])
    }
    actual_pairs = {pair.name for pair in pairs}
    if actual_pairs != expected_pairs:
        raise MintPyAdapterError("NETWORK_PRODUCT_SET_MISMATCH", "SBAS graph edges must exactly match ISCE2 IFG product dates")
    lines = [
        "# Generated by insar-monitor P1.4 MintPy adapter; edit only through a reviewed template.",
        "mintpy.load.processor = isce",
        f"mintpy.load.metaFile = {inputs['geometry_assets']['metadata']}",
        f"mintpy.load.baselineDir = {inputs['geometry_assets']['baseline_directory']}",
        f"mintpy.load.unwFile = {pair_root}/*/filt_fine.unw",
        f"mintpy.load.corFile = {pair_root}/*/filt_fine.cor",
        f"mintpy.load.connCompFile = {pair_root}/*/filt_fine.unw.conncomp",
        f"mintpy.load.demFile = {inputs['geometry_assets']['dem']}",
        f"mintpy.load.lookupYFile = {inputs['geometry_assets']['latitude_lookup']}",
        f"mintpy.load.lookupXFile = {inputs['geometry_assets']['longitude_lookup']}",
        f"mintpy.load.incAngleFile = {inputs['geometry_assets']['los_geometry']}",
        f"mintpy.load.azAngleFile = {inputs['geometry_assets']['los_geometry']}",
        f"mintpy.load.shadowMaskFile = {inputs['geometry_assets']['shadow_mask']}",
        f"mintpy.reference.lalo = {lat:.10g}, {lon:.10g}",
        "mintpy.plot = no",
    ]
    target = Path(template_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write("\n".join(lines) + "\n")
    except FileExistsError as exc:
        raise MintPyAdapterError("TEMPLATE_ALREADY_EXISTS", "refusing to overwrite an existing MintPy template") from exc
    return {"kind": "MINTPY_TEMPLATE_NOT_PROCESSED", "status": "TEMPLATE_READY",
            "stack_root": str(root), "template_path": str(target.resolve()),
            "network_report_id": network_report.get("network_report_id"),
            "pair_count": len(pairs), "reference_lalo": [lat, lon],
            "scientific_readiness": "NOT_VALIDATED", "processing_executed": False,
            **inputs}


def verify_mintpy_outputs(work_directory: Path) -> dict[str, Any]:
    """Require non-empty core MintPy HDF5 products; HDF5 datasets are not inspected here."""
    root = Path(work_directory)
    missing = [name for name in _REQUIRED_PRODUCTS
               if not (root / name).is_file() or (root / name).stat().st_size <= 0]
    if missing:
        raise MintPyAdapterError("MINTPY_OUTPUTS_INCOMPLETE", f"missing or empty MintPy artifacts: {', '.join(missing)}")
    hashes = {}
    for name in _REQUIRED_PRODUCTS:
        digest = hashlib.sha256()
        with (root / name).open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        hashes[name] = digest.hexdigest()
    return {"artifact_count": len(hashes), "artifacts": hashes,
            "hdf5_dataset_structure_checked": False}


def execute_mintpy(template_path: Path, work_directory: Path, *, executable: str = "smallbaselineApp.py",
                   timeout_seconds: float = 86400) -> dict[str, Any]:
    """Run the official MintPy smallbaselineApp workflow and record native outputs."""
    template = Path(template_path).resolve(strict=True)
    if not template.is_file():
        raise MintPyAdapterError("TEMPLATE_INVALID", "MintPy template must be a regular file")
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise MintPyAdapterError("INVALID_TIMEOUT", "timeout_seconds must be finite and positive")
    work = Path(work_directory).resolve()
    if work.exists() and any(work.iterdir()):
        raise MintPyAdapterError("WORK_DIRECTORY_NOT_EMPTY", "MintPy output directory must be empty; existing artifacts are never overwritten")
    work.mkdir(parents=True, exist_ok=True)
    log_path = work / "insar-monitor-mintpy.log"
    command = [executable, str(template), "--dir", str(work)]
    try:
        with log_path.open("xb") as log:
            result = subprocess.run(command, cwd=work, stdout=log, stderr=subprocess.STDOUT,
                                    timeout=timeout_seconds, check=False, shell=False)
    except subprocess.TimeoutExpired as exc:
        raise MintPyAdapterError("MINTPY_DEADLINE_EXCEEDED", "MintPy exceeded its deadline; log and intermediate files are preserved") from exc
    except OSError as exc:
        raise MintPyAdapterError("MINTPY_EXECUTION_ERROR", "could not launch smallbaselineApp.py in the configured MintPy environment") from exc
    if result.returncode != 0:
        raise MintPyAdapterError("MINTPY_RUN_FAILED", f"smallbaselineApp.py exited {result.returncode}; inspect retained log")
    outputs = verify_mintpy_outputs(work)
    body = {"schema_version": "1.0", "kind": "MINTPY_EXECUTION_RECORD_NOT_SCIENCE_ACCEPTED",
            "status": "MINTPY_CORE_OUTPUTS_PRESENT", "command": command,
            "template_path": str(template), "log_path": str(log_path),
            "log_sha256": hashlib.sha256(log_path.read_bytes()).hexdigest(),
            "outputs": outputs, "scientific_readiness": "NOT_VALIDATED",
            "scientific_acceptance": False}
    (work / "mintpy-execution-record.json").write_text(json.dumps(body, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return body
