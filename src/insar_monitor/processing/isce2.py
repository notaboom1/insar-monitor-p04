"""TODO [P1.3]: ISCE2 topsStack adapter.

Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section B2, C.
Scope: Окремий pinned image, SLC/IFG workflows, ESD/overlap diagnostics, commands/logs/resources; адаптер не виконується в HTTP.

The adapter runs locally outside the HTTP/API path. It does not download data,
fabricate processor outputs, or promote scientific readiness.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

IMPLEMENTED = True
TODO_ID = "P1.3"

_RUN_FILE = re.compile(r"^run_(\d+)_")


class ISCE2AdapterError(ValueError):
    """Stable fail-closed error raised by the topsStack adapter."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def validate_preparation_manifest(manifest: dict[str, Any]) -> None:
    """Check that the P1.2 manifest is eligible for topsStack handoff."""
    if (manifest.get("kind") != "SAR_INPUT_PREPARATION_MANIFEST_NOT_PROCESSED"
            or manifest.get("status") != "INPUTS_VERIFIED"
            or manifest.get("processing_executed") is not False):
        raise ISCE2AdapterError("PREPARATION_NOT_VERIFIED", "expected an unprocessed INPUTS_VERIFIED manifest")
    if manifest.get("scientific_readiness") != "NOT_VALIDATED":
        raise ISCE2AdapterError("INVALID_READINESS_STATE", "adapter cannot promote scientific readiness")
    engine = manifest.get("engine")
    if (not isinstance(engine, dict)
            or str(engine.get("name", "")).casefold() not in {"isce2", "isce2-topsstack", "topsstack"}
            or not engine.get("version")
            or not re.fullmatch(r"[0-9a-fA-F]{64}", str(engine.get("build_digest", "")))):
        raise ISCE2AdapterError("ENGINE_IDENTITY_INVALID", "manifest must declare ISCE2/topsStack version and SHA-256 build digest")
    acquisitions = manifest.get("acquisitions")
    if not isinstance(acquisitions, list) or len(acquisitions) < 2:
        raise ISCE2AdapterError("STACK_TOO_SMALL", "topsStack requires at least two acquisitions")
    signatures = set()
    for acquisition in acquisitions:
        try:
            datetime.fromisoformat(acquisition["start_utc"].replace("Z", "+00:00"))
            signatures.add((acquisition["platform"], acquisition["mode"], acquisition["direction"],
                            acquisition["relative_orbit"], acquisition["swath"],
                            acquisition["polarization"], tuple(acquisition["burst_layout"])))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise ISCE2AdapterError("INVALID_ACQUISITION", "acquisition lacks valid Sentinel-1 stack metadata") from exc
        if not acquisition.get("assets"):
            raise ISCE2AdapterError("INVALID_ACQUISITION", "acquisition has no verified assets")
    if len(signatures) != 1:
        raise ISCE2AdapterError("MIXED_STACK", "acquisitions differ in platform/mode/orbit/swath/polarization/burst layout")
    master = manifest.get("master_selection", {}).get("master_acquisition_id")
    if master not in {a.get("acquisition_id") for a in acquisitions}:
        raise ISCE2AdapterError("MASTER_NOT_IN_STACK", "selected master is not a stack acquisition")
    if not manifest.get("orbits") or not manifest.get("dem", {}).get("asset"):
        raise ISCE2AdapterError("STACK_INPUTS_INCOMPLETE", "precise orbits and DEM are required")


def _existing(path: Path, label: str, *, directory: bool) -> Path:
    try:
        resolved = Path(path).resolve(strict=True)
    except OSError as exc:
        raise ISCE2AdapterError("INPUT_MISSING", f"{label} does not exist") from exc
    if directory and not resolved.is_dir():
        raise ISCE2AdapterError("INPUT_NOT_DIRECTORY", f"{label} must be a directory")
    if not directory and not resolved.is_file():
        raise ISCE2AdapterError("INPUT_NOT_FILE", f"{label} must be a regular file")
    return resolved


def build_stack_command(manifest: dict[str, Any], *, slc_directory: Path, orbit_directory: Path,
                        aux_directory: Path, dem_file: Path, work_directory: Path,
                        bbox: Sequence[float], workflow: str = "slc", coregistration: str = "NESD",
                        connections: int = 1, executable: str = "stackSentinel.py") -> list[str]:
    """Build a topsStack command from verified metadata and explicitly staged SAFE inputs.

    ``bbox`` uses south, north, west, east degrees. The supplied DEM must already
    have been prepared in the vertical reference expected by the pinned ISCE2 runtime.
    No reprojection, height conversion, download, or scientific acceptance occurs here.
    """
    validate_preparation_manifest(manifest)
    if workflow not in {"slc", "interferogram"}:
        raise ISCE2AdapterError("WORKFLOW_UNSUPPORTED", "this adapter validates only SLC and interferogram workflows")
    if coregistration not in {"NESD", "geometry"}:
        raise ISCE2AdapterError("COREGISTRATION_UNSUPPORTED", "coregistration must be NESD or geometry")
    if isinstance(connections, bool) or not isinstance(connections, int) or connections < 1:
        raise ISCE2AdapterError("INVALID_CONNECTIONS", "connections must be a positive integer")
    if len(bbox) != 4:
        raise ISCE2AdapterError("INVALID_BBOX", "bbox must be south,north,west,east")
    try:
        south, north, west, east = map(float, bbox)
    except (TypeError, ValueError) as exc:
        raise ISCE2AdapterError("INVALID_BBOX", "bbox values must be numeric") from exc
    if not all(math.isfinite(v) for v in (south, north, west, east)) or not (-90 <= south < north <= 90 and -180 <= west < east <= 180):
        raise ISCE2AdapterError("INVALID_BBOX", "bbox bounds are invalid")
    slcs = _existing(slc_directory, "SLC directory", directory=True)
    orbits = _existing(orbit_directory, "orbit directory", directory=True)
    aux = _existing(aux_directory, "auxiliary directory", directory=True)
    dem = _existing(dem_file, "ISCE2 DEM", directory=False)
    if not Path(str(dem) + ".xml").is_file():
        raise ISCE2AdapterError("ISCE_DEM_METADATA_MISSING", "ISCE2 DEM requires its XML sidecar")
    work = Path(work_directory).resolve()
    work.mkdir(parents=True, exist_ok=True)
    safe_products = [p for p in slcs.iterdir() if p.is_dir() and p.name.upper().endswith(".SAFE")]
    if len(safe_products) != len(manifest["acquisitions"]):
        raise ISCE2AdapterError("SAFE_COUNT_MISMATCH", "SLC directory must contain one assembled SAFE per verified acquisition")
    if any(not (p / "manifest.safe").is_file() for p in safe_products):
        raise ISCE2AdapterError("SAFE_INVALID", "each assembled SAFE must contain manifest.safe")
    date_pattern = re.compile(r"_(20\d{6})T")
    safe_dates = set()
    for safe in safe_products:
        match = date_pattern.search(safe.name)
        if not match:
            raise ISCE2AdapterError("SAFE_DATE_INVALID", f"cannot read acquisition date from {safe.name}")
        safe_dates.add(f"{match.group(1)[:4]}-{match.group(1)[4:6]}-{match.group(1)[6:]}")
    acquisition_dates = {
        datetime.fromisoformat(a["start_utc"].replace("Z", "+00:00")).date().isoformat()
        for a in manifest["acquisitions"]
    }
    if safe_dates != acquisition_dates:
        raise ISCE2AdapterError("SAFE_DATE_MISMATCH", "assembled SAFE dates differ from the verified acquisition dates")
    if manifest.get("dem", {}).get("height_reference") != "ELLIPSOIDAL_H":
        raise ISCE2AdapterError("DEM_VERTICAL_DATUM_UNSUPPORTED", "prepare an ellipsoidal-height DEM explicitly before topsStack")

    first = manifest["acquisitions"][0]
    master_acq = next(a for a in manifest["acquisitions"]
                      if a["acquisition_id"] == manifest["master_selection"]["master_acquisition_id"])
    # topsStack indexes SAFE acquisitions by YYYYMMDD, and removes the supplied
    # reference key from that list without normalizing an ISO date.
    master_date = datetime.fromisoformat(master_acq["start_utc"].replace("Z", "+00:00")).strftime("%Y%m%d")
    command = [executable, "-s", str(slcs), "-o", str(orbits), "-a", str(aux), "-d", str(dem),
               "-w", str(work), "-W", workflow, "-C", coregistration, "-m", master_date,
               "-n", first["swath"].removeprefix("IW"), "-p", first["polarization"].lower(),
               "-b", f"{south:.10g} {north:.10g} {west:.10g} {east:.10g}"]
    if workflow == "interferogram":
        command.extend(["-c", str(connections)])
    return command


def discover_run_files(work_directory: Path) -> list[Path]:
    """Find ordered topsStack run scripts and reject incomplete sequences."""
    run_dir = Path(work_directory) / "run_files"
    if not run_dir.is_dir():
        raise ISCE2AdapterError("RUN_FILES_MISSING", "stackSentinel.py did not create run_files/")
    indexed = []
    for path in run_dir.iterdir():
        match = _RUN_FILE.match(path.name)
        if match and path.is_file() and not path.suffix:
            if path.stat().st_size == 0:
                raise ISCE2AdapterError("RUN_FILE_EMPTY", f"empty run file {path.name}")
            indexed.append((int(match.group(1)), path))
    indexed.sort(key=lambda item: (item[0], item[1].name))
    numbers = [number for number, _ in indexed]
    if not numbers or numbers != list(range(1, len(numbers) + 1)):
        raise ISCE2AdapterError("RUN_FILE_SEQUENCE_INVALID", "run files must be numbered contiguously from 1")
    return [path for _, path in indexed]


def verify_stack_outputs(work_directory: Path, *, workflow: str,
                         coregistration: str = "NESD") -> dict[str, Any]:
    """Verify the minimum native artifact contract; this is structural, not science QA."""
    root = Path(work_directory)
    if workflow == "slc":
        stack = root / "stack"
        products = [p for p in stack.rglob("*") if p.is_file() and p.stat().st_size > 0
                    and (p.name.endswith(".slc") or p.name.endswith(".slc.full"))] if stack.is_dir() else []
        if not products:
            raise ISCE2AdapterError("SLC_OUTPUTS_MISSING", "topsStack did not produce non-empty coregistered SLC rasters")
        return {"workflow": workflow, "verified_products": len(products), "relative_paths": [str(p.relative_to(root)) for p in products]}
    if workflow != "interferogram":
        raise ISCE2AdapterError("OUTPUT_CONTRACT_UNDEFINED", "structural output acceptance is defined for slc and interferogram workflows only")
    pair_root = root / "merged" / "interferograms"
    pair_pattern = re.compile(r"^20\d{6}_20\d{6}$")
    pairs = sorted(p for p in pair_root.iterdir() if p.is_dir() and pair_pattern.fullmatch(p.name)) if pair_root.is_dir() else []
    if not pairs:
        raise ISCE2AdapterError("IFG_PAIRS_MISSING", "topsStack produced no merged interferogram pairs")
    required = ("filt_fine.int", "filt_fine.cor", "filt_fine.unw", "filt_fine.unw.conncomp")
    missing = [(pair.name, name) for pair in pairs for name in required
               if not (pair / name).is_file() or (pair / name).stat().st_size <= 0]
    if missing:
        raise ISCE2AdapterError("IFG_OUTPUTS_INCOMPLETE", f"missing or empty output for {missing[0][0]}: {missing[0][1]}")
    stages = [path.name for path in (root / "run_files").iterdir()] if (root / "run_files").is_dir() else []
    if coregistration == "NESD" and not (any("overlap" in name for name in stages)
                                          and any("misreg" in name for name in stages)):
        raise ISCE2AdapterError("NESD_DIAGNOSTICS_MISSING", "NESD run plan lacks overlap or misregistration stages")
    esd_root = root / "ESD"
    if coregistration == "NESD" and (not esd_root.is_dir() or not any(p.is_file() and p.stat().st_size > 0 for p in esd_root.rglob("*"))):
        raise ISCE2AdapterError("ESD_OUTPUTS_MISSING", "NESD run produced no non-empty ESD diagnostics")
    return {"workflow": workflow, "pair_count": len(pairs),
            "required_artifacts_per_pair": list(required),
            "verified_artifact_count": len(pairs) * len(required),
            "nesd_stages_present": ("overlap" in " ".join(stages).lower() and "misreg" in " ".join(stages).lower()) if coregistration == "NESD" else None,
            "esd_files": sum(1 for p in esd_root.rglob("*") if p.is_file() and p.stat().st_size > 0) if esd_root.is_dir() else 0,
            "scientific_quality_checked": False}


def execute_stack(manifest: dict[str, Any], *, slc_directory: Path, orbit_directory: Path,
                  aux_directory: Path, dem_file: Path, work_directory: Path,
                  bbox: Sequence[float], workflow: str = "slc", coregistration: str = "NESD",
                  connections: int = 1, executable: str = "stackSentinel.py", runner: str = "bash",
                  timeout_seconds: float = 86400) -> dict[str, Any]:
    """Run stackSentinel then its numbered run scripts, recording logs and outcomes."""
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ISCE2AdapterError("INVALID_TIMEOUT", "timeout_seconds must be finite and positive")
    work = Path(work_directory).resolve()
    if work.exists() and any(work.iterdir()):
        raise ISCE2AdapterError("WORK_DIRECTORY_NOT_EMPTY", "use a dedicated empty work directory; existing outputs are never overwritten")
    for source in (Path(slc_directory).resolve(), Path(orbit_directory).resolve(), Path(aux_directory).resolve()):
        if work == source or work in source.parents or source in work.parents:
            raise ISCE2AdapterError("WORK_SOURCE_OVERLAP", "work directory must be separate from every input directory")
    command = build_stack_command(manifest, slc_directory=slc_directory, orbit_directory=orbit_directory,
                                  aux_directory=aux_directory, dem_file=dem_file, work_directory=work,
                                  bbox=bbox, workflow=workflow, coregistration=coregistration,
                                  connections=connections, executable=executable)
    work.mkdir(parents=True, exist_ok=True)
    log_path = work / "insar-monitor-isce2.log"
    records: list[dict[str, Any]] = []
    deadline = time.monotonic() + timeout_seconds
    try:
        with log_path.open("ab") as log:
            result = subprocess.run(command, cwd=work, stdout=log, stderr=subprocess.STDOUT,
                                    timeout=max(0.001, deadline-time.monotonic()), check=False, shell=False)
            records.append({"argv": command, "returncode": result.returncode})
            if result.returncode:
                raise ISCE2AdapterError("STACK_SENTINEL_FAILED", f"stackSentinel.py exited {result.returncode}")
            for run_file in discover_run_files(work):
                argv = [runner, str(run_file)]
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(argv, timeout_seconds)
                result = subprocess.run(argv, cwd=work, stdout=log, stderr=subprocess.STDOUT,
                                        timeout=remaining, check=False, shell=False)
                records.append({"argv": argv, "returncode": result.returncode})
                if result.returncode:
                    raise ISCE2AdapterError("RUN_FILE_FAILED", f"{run_file.name} exited {result.returncode}")
    except subprocess.TimeoutExpired as exc:
        raise ISCE2AdapterError("EXECUTION_DEADLINE_EXCEEDED", "stack exceeded its deadline; log and intermediate state are preserved") from exc
    except OSError as exc:
        raise ISCE2AdapterError("ENGINE_EXECUTION_ERROR", "could not launch the pinned ISCE2 runtime command") from exc
    output_verification = verify_stack_outputs(work, workflow=workflow, coregistration=coregistration)
    body = {"schema_version": "1.0", "kind": "ISCE2_EXECUTION_RECORD_NOT_SCIENCE_ACCEPTED",
            "status": "ENGINE_RUN_FILES_COMPLETED_OUTPUTS_STRUCTURALLY_VERIFIED", "preparation_id": manifest.get("preparation_id"),
            "engine": manifest["engine"],
            "workflow": workflow, "commands": records, "log_path": str(log_path),
            "output_verification": output_verification,
            "log_sha256": hashlib.sha256(log_path.read_bytes()).hexdigest(),
            "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False}
    (work / "isce2-execution-record.json").write_text(json.dumps(body, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return body
