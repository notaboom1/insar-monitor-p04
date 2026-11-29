#!/usr/bin/env python3
"""Create a portable, hash-linked inventory of an existing ISCE2 ZEGV stack.

This is an evidence inventory only. It does not run SAR processing or change
scientific readiness. Large native inputs stay at their original locators.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

_REQUIRED_IFG = (
    "filt_fine.int",
    "filt_fine.cor",
    "filt_fine.unw",
    "filt_fine.unw.conncomp",
)
_PAIR = re.compile(r"^20\d{6}_20\d{6}$")
_SAFE_DATE = re.compile(r"_(20\d{6})T")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _lxsymlink_target(path: Path) -> str | None:
    """Read a WSL LxSymlink target on Windows without following it."""
    if os.name != "nt":
        try:
            return os.readlink(path) if path.is_symlink() else None
        except OSError:
            return None
    try:
        result = subprocess.run(
            ["fsutil.exe", "reparsepoint", "query", str(path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if "0xa000001d" not in result.stdout.lower():
        return None
    data = bytearray()
    started = False
    for line in result.stdout.splitlines():
        if "Reparse Data:" in line:
            started = True
            continue
        if not started:
            continue
        match = re.match(r"\s*[0-9a-fA-F]{4}:\s+((?:[0-9a-fA-F]{2}\s+)+)", line)
        if match:
            data.extend(int(pair, 16) for pair in match.group(1).split())
        elif data:
            break
    if len(data) < 5:
        return None
    return bytes(data[4:]).decode("utf-8", errors="replace").rstrip("\x00")


def _windows_path_for_wsl(target: str) -> Path | None:
    parts = PurePosixPath(target).parts
    if len(parts) >= 4 and parts[1] == "mnt" and len(parts[2]) == 1:
        tail = "\\".join(parts[3:])
        return Path(f"{parts[2].upper()}:\\{tail}")
    return None


def _path_record(path: Path, *, hash_content: bool = True) -> dict[str, Any]:
    record: dict[str, Any] = {"locator": str(path)}
    try:
        stat = path.stat()
    except OSError as exc:
        target = _lxsymlink_target(path)
        record.update({"status": "UNAVAILABLE", "size_bytes": None,
                       "sha256": None, "error": type(exc).__name__})
        if target is not None:
            record["link_target"] = target
            mapped = _windows_path_for_wsl(target)
            if mapped is not None:
                record["mapped_locator"] = str(mapped)
                try:
                    mapped_stat = mapped.stat()
                except OSError:
                    record["mapped_status"] = "UNAVAILABLE"
                else:
                    if mapped.is_file():
                        record["mapped_status"] = "AVAILABLE"
                        record["staged_locator_status"] = "UNAVAILABLE"
                        record["status"] = "EXTERNAL_SOURCE_HASHED"
                        record["size_bytes"] = mapped_stat.st_size
                        if hash_content:
                            record["sha256"] = _sha256(mapped)
            return record
        return record
    if not path.is_file():
        target = _lxsymlink_target(path)
        record.update({"status": "NOT_A_REGULAR_FILE", "size_bytes": stat.st_size,
                       "sha256": None})
        if target is not None:
            record["link_target"] = target
            mapped = _windows_path_for_wsl(target)
            if mapped is not None:
                record["mapped_locator"] = str(mapped)
                if mapped.is_file():
                    record["mapped_status"] = "AVAILABLE"
                    record["staged_locator_status"] = "UNAVAILABLE"
                    record["status"] = "EXTERNAL_SOURCE_HASHED"
                    record["size_bytes"] = mapped.stat().st_size
                    if hash_content:
                        record["sha256"] = _sha256(mapped)
                else:
                    record["mapped_status"] = "UNAVAILABLE"
        return record
    record.update({"status": "AVAILABLE", "size_bytes": stat.st_size,
                   "sha256": _sha256(path) if hash_content else None})
    return record


def _file_tree(root: Path) -> dict[str, Any]:
    """Hash an accessible directory without following linked content."""
    files: list[dict[str, Any]] = []
    blocked: list[str] = []
    try:
        paths = sorted(root.rglob("*"))
    except OSError as exc:
        return {"locator": str(root), "status": "UNAVAILABLE",
                "error": type(exc).__name__, "files": [], "blocked": [str(root)]}
    for path in paths:
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            blocked.append(str(path))
            continue
        try:
            if path.is_file():
                item = _path_record(path)
                item["relative_path"] = path.relative_to(root).as_posix()
                files.append(item)
        except OSError:
            blocked.append(str(path))
    digest = hashlib.sha256()
    for item in files:
        digest.update(item["relative_path"].encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(item["size_bytes"]).encode("ascii"))
        digest.update(b"\0")
        digest.update(item["sha256"].encode("ascii"))
        digest.update(b"\n")
    return {"locator": str(root), "status": "AVAILABLE" if files and not blocked else "PARTIAL",
            "file_count": len(files),
            "total_bytes": sum(int(item["size_bytes"] or 0) for item in files),
            "manifest_sha256": digest.hexdigest() if files else None,
            "files": files, "blocked_paths": blocked}


def _git_identity(project_root: Path) -> dict[str, Any]:
    def git(*args: str) -> str | None:
        try:
            result = subprocess.run(["git", "-C", str(project_root), *args],
                                    capture_output=True, text=True, encoding="utf-8",
                                    errors="replace", timeout=10, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return result.stdout.strip() if result.returncode == 0 else None
    return {"root": str(project_root), "head": git("rev-parse", "HEAD"),
            "branch": git("branch", "--show-current"),
            "status_porcelain": git("status", "--porcelain")}


def _vrt_audit(root: Path, initial_paths: list[Path] | None = None) -> dict[str, Any]:
    queue = list(initial_paths) if initial_paths is not None else list(root.rglob("*.vrt"))
    seen: set[Path] = set()
    missing: list[dict[str, str]] = []
    external: list[dict[str, str]] = []
    references = 0
    invalid_xml: list[str] = []
    while queue:
        vrt = queue.pop()
        try:
            vrt = vrt.resolve(strict=True)
        except OSError:
            continue
        if vrt in seen:
            continue
        seen.add(vrt)
        try:
            document = ET.parse(vrt)
        except (OSError, ET.ParseError):
            invalid_xml.append(str(vrt))
            continue
        for node in document.iter():
            if node.tag.rsplit("}", 1)[-1] != "SourceFilename" or not (node.text or "").strip():
                continue
            references += 1
            value = node.text.strip()
            candidate = Path(value)
            if not candidate.is_absolute():
                candidate = vrt.parent / candidate
            try:
                target = candidate.resolve(strict=True)
            except OSError:
                missing.append({"vrt": str(vrt), "source": value})
                continue
            try:
                target.relative_to(root.resolve())
            except ValueError:
                external.append({"vrt": str(vrt), "target": str(target)})
            if target.suffix.casefold() == ".vrt" and target not in seen:
                queue.append(target)
    return {"vrt_count": len(seen), "source_reference_count": references,
            "missing_targets": missing, "external_targets": external,
            "invalid_xml": invalid_xml,
            "all_targets_present": not (missing or invalid_xml)}


def build_inventory(stack_root: Path, evidence_root: Path,
                    project_root: Path) -> dict[str, Any]:
    root = stack_root.resolve(strict=True)
    input_root = root.parent
    safe_list = root / "SAFE_files.txt"
    safe_names = []
    if safe_list.is_file():
        for line in safe_list.read_text(encoding="utf-8", errors="replace").splitlines():
            value = line.strip()
            if value:
                safe_names.append(PurePosixPath(value.replace("\\", "/")).name)
    safes = []
    for name in safe_names:
        safe = input_root / "SLC" / name
        item = _path_record(safe, hash_content=False)
        item["kind"] = "STAGED_SAFE"
        item["date"] = (_SAFE_DATE.search(name).group(1) if _SAFE_DATE.search(name) else None)
        if item.get("link_target", "").startswith("/home/"):
            item["blocker"] = "WSL home target is not reachable from this Windows runner"
        safes.append(item)

    orbit_dir = input_root / "orbits"
    orbit_files = [_path_record(path) for path in sorted(orbit_dir.iterdir())
                   if path.name.upper().endswith(".EOF")] if orbit_dir.is_dir() else []
    dem_candidates = sorted(root.glob("*.dem"))
    dem_assets = []
    for dem in dem_candidates:
        dem_assets.append({"data": _path_record(dem),
                           "xml": _path_record(Path(str(dem) + ".xml")),
                           "vrt": _path_record(Path(str(dem) + ".vrt")),
                           "aux_xml": _path_record(Path(str(dem) + ".aux.xml"))})

    pair_root = root / "merged" / "interferograms"
    pair_dirs = sorted(p for p in pair_root.iterdir() if p.is_dir() and _PAIR.fullmatch(p.name)) if pair_root.is_dir() else []
    pair_products = []
    for pair in pair_dirs:
        pair_products.append({"pair": pair.name,
                              "products": [_path_record(pair / name) for name in _REQUIRED_IFG]})
    required_records = [entry for pair in pair_products for entry in pair["products"]]
    good_required = [entry for entry in required_records if entry["status"] == "AVAILABLE" and entry["size_bytes"] > 0]

    config_dir = root / "configs"
    run_files_dir = root / "run_files"
    configs = [_path_record(p) for p in sorted(config_dir.iterdir()) if p.is_file()] if config_dir.is_dir() else []
    run_files = [_path_record(p) for p in sorted(run_files_dir.iterdir()) if p.is_file()] if run_files_dir.is_dir() else []
    baseline_dir = root / "baselines"
    baselines = [_path_record(p) for p in sorted(baseline_dir.rglob("*.txt")) if p.is_file()] if baseline_dir.is_dir() else []

    geometry_dir = root / "merged" / "geom_reference"
    geometry_names = ("hgt.rdr", "lat.rdr", "lon.rdr", "los.rdr", "shadowMask.rdr")
    geometry = [_path_record(geometry_dir / name) for name in geometry_names]
    esd_dir = root / "ESD"
    esd_files = [p for p in esd_dir.rglob("*") if p.is_file()] if esd_dir.is_dir() else []
    esd_bytes = sum(p.stat().st_size for p in esd_files)
    vrt_audit = _vrt_audit(root)
    slc_merged = sorted((root / "merged" / "SLC").glob("*/")) if (root / "merged" / "SLC").is_dir() else []
    slc_vrts = [_path_record(vrt) for directory in slc_merged
                for vrt in sorted(directory.glob("*.slc.full.vrt"))]
    slc_vrt_audit = _vrt_audit(root, [Path(item["locator"]) for item in slc_vrts])
    ifg_vrt_paths = [pair / f"{name}.vrt" for pair in pair_dirs for name in _REQUIRED_IFG
                    if (pair / f"{name}.vrt").is_file()]
    ifg_vrt_audit = _vrt_audit(root, ifg_vrt_paths)

    evidence_names = (
        "p13-existing-stack-structural-audit.json",
        "p13-isce2-adapter-offline.json",
        "p14-sbas-mintpy-offline.json",
        "p14-zegv-real-stack/acquisitions.json",
        "p14-zegv-real-stack/pair-baselines.json",
        "p14-zegv-real-stack/sbas-network.json",
        "p14-zegv-real-stack/sbas-network-cli.json",
    )
    evidence = [_path_record(evidence_root / name) for name in evidence_names]
    evidence_by_name = {Path(item["locator"]).name: item for item in evidence}

    source_names = ("scripts/inventory_zegv_stack.py",
                    "src/insar_monitor/processing/isce2.py",
                    "src/insar_monitor/processing/mintpy.py",
                    "src/insar_monitor/processing/sbas.py",
                    "src/insar_monitor/quality_ledger.py")
    source_files = [_path_record(project_root / name) for name in source_names]

    engine_commands = {}
    for command in ("stackSentinel.py", "smallbaselineApp.py", "bash"):
        located = shutil.which(command)
        engine_commands[command] = _path_record(Path(located)) if located else {"status": "NOT_FOUND"}
    try:
        wsl = subprocess.run(["wsl.exe", "--list", "--quiet"], capture_output=True,
                             timeout=5, check=False)
        wsl_message = (wsl.stderr + wsl.stdout).decode("utf-8", errors="replace").strip()[:400]
        wsl_state = {"status": "AVAILABLE" if wsl.returncode == 0 else "BLOCKED",
                     "returncode": wsl.returncode, "message": wsl_message}
    except (OSError, subprocess.TimeoutExpired) as exc:
        wsl_state = {"status": "UNAVAILABLE", "error": type(exc).__name__}

    historical_version = None
    xml_candidates = sorted((root / "merged" / "SLC").glob("*/*.slc.full.xml"))
    if xml_candidates:
        try:
            document = ET.parse(xml_candidates[0])
            for prop in document.findall(".//property"):
                if prop.get("name") == "ISCE_VERSION":
                    historical_version = prop.findtext("value")
                    break
        except (OSError, ET.ParseError):
            pass

    preparation_candidates = [input_root / "preparation-manifest.json",
                              evidence_root / "preparation-manifest.json",
                              input_root / "request.json", input_root / "selected-plan.json"]
    missing_contracts = [str(path) for path in preparation_candidates if not path.exists()]
    manifest_spec = importlib.util.find_spec("isce")
    mintpy_spec = importlib.util.find_spec("mintpy")
    return {
        "schema_version": "1.0",
        "kind": "ZEGV_EXISTING_STACK_PORTABLE_INVENTORY",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "assessment_boundary": "Structural inventory and provenance only; no phase, coherence, closure, HDF5 semantics, geodetic accuracy, or independent science acceptance was evaluated.",
        "source": {"git": _git_identity(project_root), "files": source_files},
        "stack": {"run_root": str(root), "input_root": str(input_root),
                  "safe_count_from_run_list": len(safes),
                  "safe_dates": [item["date"] for item in safes],
                  "ifg_pair_count": len(pair_dirs),
                  "workflow": "historical ISCE2 interferogram stack",
                  "scientific_readiness": "NOT_VALIDATED"},
        "inputs": {"safes": safes, "orbits": orbit_files, "dem": dem_assets,
                   "auxiliary_directory": _file_tree(input_root / "aux"),
                   "available_request_plan_receipts": evidence,
                   "missing_request_plan_candidates": missing_contracts},
        "outputs": {
            "ifg_required_products": {"pair_count": len(pair_dirs),
                                      "required_per_pair": list(_REQUIRED_IFG),
                                      "total_required": len(required_records),
                                      "verified_nonempty": len(good_required),
                                      "total_bytes": sum(int(item.get("size_bytes") or 0) for item in good_required),
                                      "pairs": pair_products},
            "merged_slc": {"date_directory_count": len(slc_merged),
                           "full_slc_vrts": slc_vrts,
                           "vrt_target_audit": slc_vrt_audit},
            "ifg_vrt_target_audit": ifg_vrt_audit,
            "geometry": geometry,
            "baselines": baselines,
            "configs": {"count": len(configs), "files": configs},
            "run_files": {"count": len(run_files), "files": run_files},
            "esd": {"file_count": len(esd_files), "total_bytes": esd_bytes,
                    "per_file_content_hashes": "not computed in this bounded inventory"},
        },
        "vrt_audit": vrt_audit,
        "engines": {"current_commands": engine_commands,
                    "isce_python_module": "available" if manifest_spec else "NOT_FOUND",
                    "mintpy_python_module": "available" if mintpy_spec else "NOT_FOUND",
                    "wsl": wsl_state,
                    "historical_isce_product_metadata": historical_version,
                    "historical_metadata_is_not_current_runtime_identity": True,
                    "mintpy_processing": "NOT_RUN"},
        "existing_evidence_sha256": evidence_by_name,
        "limits": [
            "The 17 SAFE reparse points target /home/not_a_boom/insar-data-e/... and are unreadable from this Windows runner; input bytes therefore have no verified SHA-256 here.",
            "The staged DEM reparse point targets /home/not_a_boom/insar-zegv-2025-01/... and is unreadable from this Windows runner.",
            "The source request, selected plan, P1.2 preparation manifest, and execution launch receipt were not found at the listed candidate paths.",
            "The available EOF links were hashed from their mapped Windows source files where accessible; this does not establish the full staged-input lineage.",
            "Historical ISCE2 version comes from product XML metadata and is not proof of the current installed engine.",
        ],
        "scientific_readiness": "NOT_VALIDATED",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stack-root", type=Path, required=True,
                        help="Existing ISCE2 run directory containing merged/ and run_files/")
    parser.add_argument("--evidence-root", type=Path, required=True,
                        help="Directory containing p13/p14 audit receipts")
    parser.add_argument("--project-root", type=Path, required=True,
                        help="Git checkout whose source identity is recorded")
    parser.add_argument("--output", type=Path, required=True,
                        help="New JSON report path; existing files are refused")
    args = parser.parse_args()
    report = build_inventory(args.stack_root, args.evidence_root, args.project_root)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write("\n")
    print(json.dumps({"report": str(args.output),
                      "safe_count": report["stack"]["safe_count_from_run_list"],
                      "ifg_pair_count": report["stack"]["ifg_pair_count"],
                      "verified_ifg_products": report["outputs"]["ifg_required_products"]["verified_nonempty"],
                      "vrt_all_targets_present": report["vrt_audit"]["all_targets_present"],
                      "scientific_readiness": report["scientific_readiness"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
