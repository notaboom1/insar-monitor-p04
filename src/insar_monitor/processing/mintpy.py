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
import os
import re
from pathlib import Path
import threading
import time
from typing import Any, Sequence

from .launch_contract import (LaunchContractError, canonical_sha256,
                              prepare_receipt, resolve_executable, verify_receipt)
from .supervisor import ProcessSupervisorError, run_supervised

IMPLEMENTED = True
TODO_ID = "P1.4"

_DATE_PAIR = re.compile(r"^20\d{6}_20\d{6}$")
# MintPy smallbaselineApp stores its loaded stack under inputs/, while derived
# time-series products live in the work directory. Preserve native relative paths.
_REQUIRED_PRODUCTS = ("inputs/ifgramStack.h5", "timeseries.h5", "velocity.h5",
                      "temporalCoherence.h5", "maskTempCoh.h5",
                      "inputs/geometryRadar.h5")
_MAX_NATIVE_LOG_BYTES = 4 * 1024 * 1024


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
    """Require and hash core MintPy products; semantic HDF5 validation is separate."""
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
            "hdf5_semantic_validation": "NOT_RUN"}


def _mintpy_contract(stack_root: Path, network_report: dict[str, Any],
                     network_report_path: Path, template_path: Path,
                     reference_lalo: Sequence[float], swath: str,
                     work_directory: Path, executable: str | Path) -> tuple[dict[str, Any], list[tuple[str, Path, str]]]:
    root = Path(stack_root).resolve(strict=True)
    _validate_network(root, network_report)
    inputs = _validate_stack_files(root, swath)
    pair_root = root / "merged" / "interferograms"
    pair_names = sorted(p.name for p in pair_root.iterdir()
                        if p.is_dir() and _DATE_PAIR.fullmatch(p.name))
    edges = network_report.get("network", {}).get("edges", [])
    edge_pairs = sorted(
        f"{network_report['acquisitions'][edge['i']]['date'][:10].replace('-', '')}_"
        f"{network_report['acquisitions'][edge['j']]['date'][:10].replace('-', '')}"
        for edge in edges)
    if pair_names != edge_pairs:
        raise MintPyAdapterError("NETWORK_PRODUCT_SET_MISMATCH", "SBAS graph edges differ from current ISCE2 IFG pair set")
    if len(reference_lalo) != 2:
        raise MintPyAdapterError("REFERENCE_POINT_INVALID", "reference_lalo must contain latitude and longitude")
    try:
        lalo = [float(reference_lalo[0]), float(reference_lalo[1])]
    except (TypeError, ValueError) as exc:
        raise MintPyAdapterError("REFERENCE_POINT_INVALID", "reference coordinates must be numeric") from exc
    if not all(math.isfinite(value) for value in lalo) or not (-90 <= lalo[0] <= 90 and -180 <= lalo[1] <= 180):
        raise MintPyAdapterError("REFERENCE_POINT_INVALID", "reference coordinates are outside geographic bounds")
    engine_path = resolve_executable(executable)
    template = Path(template_path).resolve(strict=True)
    work = Path(work_directory).resolve()
    contract = {"stack_root": str(root), "network_report_sha256": canonical_sha256(network_report),
                "network_report_path": str(Path(network_report_path).resolve(strict=True)),
                "template_path": str(template), "reference_lalo": lalo, "swath": swath,
                "work_directory": str(work), "executable": str(engine_path)}
    specs: list[tuple[str, Path, str]] = [("ISCE2_baseline_directory", Path(inputs["geometry_assets"]["baseline_directory"]), "tree")]
    for label, value in inputs["geometry_assets"].items():
        if label != "baseline_directory":
            specs.append((f"ISCE2_geometry_{label}", Path(value), "file"))
    required_pair_assets = ("filt_fine.unw", "filt_fine.cor", "filt_fine.unw.conncomp")
    for pair in pair_names:
        for name in required_pair_assets:
            specs.append((f"IFG_{pair}_{name}", pair_root / pair / name, "file"))
    return contract, specs


def prepare_mintpy_launch(stack_root: Path, network_report: dict[str, Any], *,
                          network_report_path: Path, template_path: Path,
                          launch_receipt: Path, work_directory: Path,
                          reference_lalo: Sequence[float], swath: str = "IW2",
                          executable: str = "smallbaselineApp.py",
                          engine_build_digest: str,
                          expires_in_seconds: int = 900) -> dict[str, Any]:
    """Create the MintPy template and a short-lived receipt without processing."""
    report_path = Path(network_report_path).resolve(strict=True)
    try:
        parsed = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MintPyAdapterError("NETWORK_REPORT_INVALID", "network report is unreadable JSON") from exc
    if canonical_sha256(parsed) != canonical_sha256(network_report):
        raise MintPyAdapterError("NETWORK_REPORT_MISMATCH", "network report object differs from supplied report file")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", engine_build_digest):
        raise MintPyAdapterError("ENGINE_BUILD_IDENTITY_INVALID", "engine_build_digest must be SHA-256 hex")
    if os.environ.get("INSAR_ENGINE_BUILD_DIGEST", "").casefold() != engine_build_digest.casefold():
        raise MintPyAdapterError("ENGINE_BUILD_IDENTITY_MISMATCH", "INSAR_ENGINE_BUILD_DIGEST must match --engine-build-digest")
    try:
        resolve_executable(executable)
    except LaunchContractError as exc:
        raise MintPyAdapterError("ENGINE_EXECUTABLE_MISSING", str(exc)) from exc
    work = Path(work_directory).resolve()
    template = Path(template_path).resolve()
    receipt = Path(launch_receipt).resolve()
    if receipt == work or work in receipt.parents:
        raise MintPyAdapterError("RECEIPT_IN_WORK_DIRECTORY", "launch receipt must be outside MintPy output directory")
    stack = Path(stack_root).resolve(strict=True)
    for output in (work, template, receipt):
        if output == stack or stack in output.parents or output in stack.parents:
            raise MintPyAdapterError("OUTPUT_SOURCE_OVERLAP", "MintPy template, receipt and work paths must be separate from the ISCE2 stack")
    if (template == work or template in work.parents or work in template.parents
            or receipt == template or template in receipt.parents or receipt in template.parents):
        raise MintPyAdapterError("OUTPUT_PATH_OVERLAP", "MintPy work, template and receipt paths must be separate")
    work.mkdir(parents=True, exist_ok=True)
    if any(work.iterdir()):
        raise MintPyAdapterError("WORK_DIRECTORY_NOT_EMPTY", "launch preparation requires an empty MintPy work directory")
    try:
        template_record = create_mintpy_template(stack_root, network_report, template,
                                                 reference_lalo=reference_lalo, swath=swath)
        contract, specs = _mintpy_contract(stack_root, network_report, report_path,
                                           template, reference_lalo, swath, work, executable)
        if work == Path(stack_root).resolve() or work in Path(stack_root).resolve().parents or Path(stack_root).resolve() in work.parents:
            raise MintPyAdapterError("WORK_SOURCE_OVERLAP", "MintPy work directory must be separate from the ISCE2 stack")
        receipt_body = prepare_receipt(
            receipt, adapter="mintpy", contract=contract, input_specs=specs,
            evidence_specs=[("SBAS_network_report", report_path), ("MintPy_template", template)],
            executable=executable, cwd=Path(stack_root), probe_directory=receipt.parent,
            declared_engine={"name": "mintpy-smallbaselineApp",
                             "build_digest": engine_build_digest})
        return {"launch_receipt": receipt_body, "template_record": template_record}
    except LaunchContractError as exc:
        raise MintPyAdapterError("LAUNCH_RECEIPT_PREPARATION_FAILED", str(exc)) from exc


def execute_mintpy(template_path: Path, work_directory: Path, *, stack_root: Path,
                   network_report: dict[str, Any], network_report_path: Path,
                   reference_lalo: Sequence[float], swath: str = "IW2",
                   launch_receipt: Path, executable: str = "smallbaselineApp.py",
                   engine_build_digest: str,
                   timeout_seconds: float = 86400,
                   cancel_event: threading.Event | None = None) -> dict[str, Any]:
    """Run MintPy after revalidating its exact inputs, template and entrypoint."""
    template = Path(template_path).resolve(strict=True)
    if not template.is_file():
        raise MintPyAdapterError("TEMPLATE_INVALID", "MintPy template must be a regular file")
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise MintPyAdapterError("INVALID_TIMEOUT", "timeout_seconds must be finite and positive")
    report_path = Path(network_report_path).resolve(strict=True)
    try:
        report_on_disk = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MintPyAdapterError("NETWORK_REPORT_INVALID", "network report became unavailable before launch") from exc
    if canonical_sha256(report_on_disk) != canonical_sha256(network_report):
        raise MintPyAdapterError("NETWORK_REPORT_MISMATCH", "network report changed after it was loaded")
    work = Path(work_directory).resolve()
    if work.exists() and any(work.iterdir()):
        raise MintPyAdapterError("WORK_DIRECTORY_NOT_EMPTY", "MintPy output directory must be empty; existing artifacts are never overwritten")
    receipt_path = Path(launch_receipt).resolve(strict=True)
    stack = Path(stack_root).resolve(strict=True)
    for output in (work, template, receipt_path):
        if output == stack or stack in output.parents or output in stack.parents:
            raise MintPyAdapterError("OUTPUT_SOURCE_OVERLAP", "MintPy template, receipt and work paths must be separate from the ISCE2 stack")
    try:
        contract, specs = _mintpy_contract(stack, network_report, report_path, template,
                                           reference_lalo, swath, work, executable)
        receipt = verify_receipt(launch_receipt, adapter="mintpy", contract=contract,
                                 executable=executable, cwd=stack,
                                 probe_directory=receipt_path.parent,
                                 declared_engine={"name": "mintpy-smallbaselineApp",
                                                  "build_digest": engine_build_digest})
    except LaunchContractError as exc:
        raise MintPyAdapterError("LAUNCH_RECEIPT_INVALID", str(exc)) from exc
    work.mkdir(parents=True, exist_ok=True)
    logs = work / "logs"
    logs.mkdir()
    command = [contract["executable"], str(template), "--dir", str(work)]
    result_record: dict[str, Any] | None = None
    execution_status = "FAILED"
    failure_code: str | None = None
    outputs: dict[str, Any] | None = None
    try:
        result = run_supervised(command, cwd=work, log_path=logs / "0000-smallbaselineApp.log",
                                timeout_seconds=timeout_seconds, cancel_event=cancel_event,
                                max_log_bytes=_MAX_NATIVE_LOG_BYTES,
                                env=receipt["engine"]["observed_entrypoint"]["runtime_environment"])
        result_record = {"argv": command, "returncode": result.returncode,
                         "timed_out": result.timed_out, "cancelled": result.cancelled,
                         "process_tree_stopped": result.process_tree_stopped,
                         "log_path": result.log_path, "log_sha256": result.log_sha256,
                         "log_bytes_total": result.log_bytes_total,
                         "log_bytes_retained": result.log_bytes_retained,
                         "log_truncated": result.log_truncated}
        if result.timed_out:
            raise MintPyAdapterError("MINTPY_DEADLINE_EXCEEDED", "MintPy exceeded its deadline; partial files and bounded log are retained")
        if result.cancelled:
            execution_status = "CANCELLED"
            raise MintPyAdapterError("MINTPY_CANCELLED", "MintPy execution was cancelled")
        if result.returncode != 0:
            raise MintPyAdapterError("MINTPY_RUN_FAILED", f"smallbaselineApp.py exited {result.returncode}; inspect the retained log")
        outputs = verify_mintpy_outputs(work)
        execution_status = "SUCCEEDED"
    except MintPyAdapterError as exc:
        failure_code = exc.code
        if exc.code == "MINTPY_CANCELLED":
            execution_status = "CANCELLED"
        raise
    except (ProcessSupervisorError, OSError) as exc:
        failure_code = "MINTPY_EXECUTION_ERROR"
        raise MintPyAdapterError(failure_code, "MintPy process supervision or launch failed; inspect the execution record") from exc
    finally:
        record = {"schema_version": "1.1", "kind": "MINTPY_EXECUTION_RECORD_NOT_SCIENCE_ACCEPTED",
                  "status": execution_status, "failure_code": failure_code,
                  "command": command, "template_path": str(template),
                  "launch_receipt": str(receipt_path), "launch_receipt_sha256": receipt["receipt_sha256"],
                  "process": result_record, "outputs": outputs,
                  "native_log_retention_limit_bytes": _MAX_NATIVE_LOG_BYTES,
                  "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False}
        try:
            with (work / "mintpy-execution-record.json").open("x", encoding="utf-8", newline="\n") as stream:
                json.dump(record, stream, sort_keys=True, indent=2, ensure_ascii=False)
                stream.write("\n")
        except FileExistsError as exc:
            raise MintPyAdapterError("EXECUTION_RECORD_EXISTS", "refusing to overwrite an existing execution record") from exc
    return record
