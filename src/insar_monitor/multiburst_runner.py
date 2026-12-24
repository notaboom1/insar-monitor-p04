"""Bounded, explicit execution of upstream burst2safe for a prepared pair.

This CLI-side adapter is intentionally absent from HTTP handlers. Authentication
stays in the local environment consumed by burst2safe and is never copied to logs
or evidence.
"""
from __future__ import annotations

import shutil
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime
import re
import uuid
import math
from pathlib import Path
from typing import Any
from shapely.geometry import mapping, shape
from shapely.ops import unary_union

from .burst_assets import BurstAssetDownloader
from .aoi import area_m2, coverage_fraction, parse_aoi
from .download_config import DownloadSettings
from .ingestion import burst_asset_sources
from .multiburst import (MultiBurstPlanError, MultiBurstStackRequest,
                         prepare_multiburst_pair_request, prepare_multiburst_stack_request)
from .safe_support import inspect_multiburst_safe_aoi_support
from .safe_validation import validate_multiburst_pair, validate_multiburst_safe
from .models import Scene
from .transfer import Credentials
from .asf_runtime import (ASF_LICENSE_NOTICE, ASF_UPSTREAM_COMMIT,
                          ASF_UPSTREAM_LICENSE, ASF_UPSTREAM_REPOSITORY,
                          ASF_UPSTREAM_VERSION)
from .provenance import atomic_json
from .planning import canonical_hash
from .path_safety import is_junction


class MultiBurstExecutionError(RuntimeError):
    """A bounded acquisition or structural validation failed."""


def _safe_inventory(root: Path, deadline: float) -> dict[str, str]:
    """Stream hashes; reject linked files and keep verification time bounded."""
    inventory = {}
    if root.is_symlink() or is_junction(root) or not root.is_dir():
        raise MultiBurstExecutionError("Cached SAFE is missing or linked")
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or is_junction(path):
            raise MultiBurstExecutionError("Linked cache content is refused")
        if path.is_file():
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    if time.monotonic() >= deadline:
                        raise MultiBurstExecutionError("Cache verification exceeded deadline")
                    digest.update(chunk)
            inventory[path.relative_to(root).as_posix()] = digest.hexdigest()
    if not inventory:
        raise MultiBurstExecutionError("Cached SAFE is empty")
    return inventory


def _polygonal_parts(geometry):
    if geometry.is_empty:
        return []
    if geometry.geom_type == "Polygon":
        return [geometry]
    if geometry.geom_type in {"MultiPolygon", "GeometryCollection"}:
        return [part for item in geometry.geoms for part in _polygonal_parts(item)]
    return []


def _stack_aoi_sample_policy(plan: dict[str, Any], stack_index: int,
                             selected_epoch_indices: list[int] | tuple[int, ...] | None = None
                             ) -> tuple[dict[str, Any], float, dict[str, Any]]:
    query = plan.get("query") if isinstance(plan, dict) else None
    policy = query.get("stack_policy") if isinstance(query, dict) else None
    query_aoi = query.get("aoi") if isinstance(query, dict) else None
    threshold = policy.get("min_coverage_fraction") if isinstance(policy, dict) else None
    if (query_aoi is None or isinstance(threshold, bool) or type(threshold) not in (int, float)
            or not math.isfinite(threshold) or not 0 < threshold <= 1):
        raise MultiBurstExecutionError(
            "Prepared stack needs an AOI and its finite (0, 1] coverage threshold for post-assembly pixel checks")
    try:
        stacks = plan["stacks"]
        if isinstance(stack_index, bool) or type(stack_index) is not int or stack_index < 0:
            raise ValueError("invalid stack index")
        stack = stacks[stack_index]
        target = parse_aoi(query_aoi)
        products = [Scene.model_validate(item) for item in plan["burst_products"]]
        product_by_id = {scene.granule_id: scene for scene in products}
        if len(product_by_id) != len(products):
            raise ValueError("duplicate burst product identity")
        required_list = stack["required_full_burst_ids"]
        if not isinstance(required_list, list) or any(not isinstance(item, str) for item in required_list):
            raise ValueError("invalid required burst layout")
        required_ids = set(required_list)
        all_epochs = stack["epochs"]
        if not isinstance(all_epochs, list) or not all_epochs:
            raise ValueError("stack has no planned epochs")
        if selected_epoch_indices is None:
            common_epoch_indices = list(range(len(all_epochs)))
        else:
            if (not isinstance(selected_epoch_indices, (list, tuple)) or not selected_epoch_indices
                    or any(type(index) is not int or index < 0 or index >= len(all_epochs)
                           for index in selected_epoch_indices)
                    or len(selected_epoch_indices) != len(set(selected_epoch_indices))):
                raise ValueError("invalid selected epoch indices")
            common_epoch_indices = list(selected_epoch_indices)
        epochs = [all_epochs[index] for index in common_epoch_indices]
        if (not required_ids or len(required_ids) != len(required_list)
                or not epochs):
            raise ValueError("empty or duplicate stack burst layout")
        common = target
        for epoch in epochs:
            if epoch.get("complete_burst_set") is not True or epoch.get("missing_full_burst_ids"):
                raise ValueError("stack contains an incomplete acquisition epoch")
            granule_ids = epoch["granule_ids"]
            scenes = [product_by_id[granule_id] for granule_id in granule_ids]
            if (not scenes or len(set(granule_ids)) != len(granule_ids)
                    or {scene.full_burst_id for scene in scenes} != required_ids
                    or any(scene.stack_key != stack["stack_key"]
                           or scene.subswath != stack["subswath"]
                           or scene.acquisition_id != epoch["acquisition_id"]
                           for scene in scenes)):
                raise ValueError("epoch scenes do not match the selected stack")
            epoch_footprint = unary_union([shape(scene.footprint) for scene in scenes])
            common = common.intersection(epoch_footprint)
            parts = _polygonal_parts(common)
            if not parts:
                raise ValueError("stack epochs have no common polygonal footprint within the query AOI")
            common = unary_union(parts)
            if not common.is_valid or area_m2(common) <= 0:
                raise ValueError("stack common AOI is invalid or has no area")
        aoi = mapping(common)
        parse_aoi(aoi)
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        detail = str(exc)
        raise MultiBurstExecutionError(
            f"Prepared stack cannot define a stable swath-specific sampled AOI: {detail or type(exc).__name__}") from None
    details = {
        "scope": "QUERY_AOI_INTERSECTED_WITH_COMMON_SELECTED_SWATH_FOOTPRINT",
        "stack_index": stack_index,
        "stack_key": stack["stack_key"],
        "subswath": stack["subswath"],
        "common_epoch_count": len(epochs),
        "common_epoch_indices": common_epoch_indices,
        "query_aoi_common_footprint_fraction": coverage_fraction(common, target),
        "common_aoi_area_m2": area_m2(common),
        "common_aoi_sha256": canonical_hash(aoi),
    }
    return aoi, float(threshold), details


def _inspect_stack_epoch_aoi_support(safe_path: Path, scenes: list[Scene], plan: dict[str, Any],
                                     settings: DownloadSettings, *, stack_index: int = 0,
                                     selected_epoch_indices: list[int] | tuple[int, ...] | None = None
                                     ) -> tuple[dict[str, Any], list[bool]]:
    aoi, threshold, stack_aoi = _stack_aoi_sample_policy(
        plan, stack_index, selected_epoch_indices)
    try:
        report, support = inspect_multiburst_safe_aoi_support(
            safe_path, scenes, aoi, spacing_m=20, settings=settings)
    except Exception as exc:
        raise MultiBurstExecutionError(
            f"SAFE epoch sampled AOI support could not be verified: {exc}") from None
    fraction = report["aoi_support"]["valid_complex_sample_fraction"]
    if fraction + 1e-10 < threshold:
        raise MultiBurstExecutionError(
            f"SAFE epoch sampled complex-pixel support {fraction:.6g} is below the prepared AOI threshold {threshold:.6g}")
    return {**report, "stack_aoi": stack_aoi}, support


def _tree_bytes(root: Path, seen=None) -> int:
    if seen is None:
        seen = set()
    total = 0
    for path in root.rglob("*"):
        if path.is_symlink() or is_junction(path):
            raise MultiBurstExecutionError("Symlink appeared in acquisition output; stopping safely")
        if path.is_file():
            info = path.stat()
            identity = (info.st_dev, info.st_ino) if info.st_ino else str(path.resolve())
            if identity not in seen:
                seen.add(identity)
                total += info.st_size
    return total


def _combined_tree_bytes(*roots: Path) -> int:
    """Count hard-linked input assets once across cache and output."""
    seen = set()
    return sum(_tree_bytes(root, seen) for root in roots)


def _fetch_stack_asset(downloader: BurstAssetDownloader, scene: Scene, kind: str, *,
                       offline: bool, output_root: Path, settings: DownloadSettings) -> dict[str, Any]:
    cache_root = settings.cache_dir.expanduser().resolve()
    remaining = settings.max_unpacked_bytes - _combined_tree_bytes(cache_root, output_root)
    if remaining < 1024:
        raise MultiBurstExecutionError("Input cache plus stack output leaves no transfer quota")
    previous = downloader.settings
    downloader.settings = previous.model_copy(update={
        "max_archive_bytes": min(previous.max_archive_bytes, remaining),
    })
    try:
        result = downloader.fetch_asset(scene, kind, offline=offline)
    finally:
        downloader.settings = previous
    if _combined_tree_bytes(cache_root, output_root) > settings.max_unpacked_bytes:
        raise MultiBurstExecutionError("Input cache plus stack output exceeded max_unpacked_bytes")
    return result


def _retain_stack_asset(receipt: dict[str, Any], epoch_dir: Path) -> Path:
    """Expose one verified cached input in the epoch output without copying it."""
    source = Path(receipt["path"])
    filename = receipt.get("filename")
    digest = receipt.get("sha256")
    if (not isinstance(filename, str) or Path(filename).name != filename
            or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or source.is_symlink() or is_junction(source) or not source.is_file()):
        raise MultiBurstExecutionError("Verified stack input cannot be retained safely")
    root = epoch_dir / "input-assets"
    root.mkdir(exist_ok=True)
    target = root / f"{digest[:16]}-{filename}"
    if target.exists() or target.is_symlink() or is_junction(target):
        raise MultiBurstExecutionError("Retained ASF input target already exists")
    try:
        os.link(source, target)
    except OSError as exc:
        raise MultiBurstExecutionError(
            "Cannot link the cached ASF input into the stack output; no duplicate was copied"
        ) from exc
    from .transfer import file_sha256
    if target.stat().st_size != receipt.get("bytes") or file_sha256(target) != digest:
        target.unlink()
        raise MultiBurstExecutionError("ASF input changed while being retained")
    return target


def _resolve_private_asf_runtime() -> tuple[Path, Path, dict[str, Any]]:
    """Find the product-owned ASF Python and verify its pinned runtime record."""
    product_root = Path(__file__).resolve().parents[2]
    runtime = product_root / "asf_runtime"
    python = runtime / "python.exe"
    manifest_path = runtime / "asf-runtime-manifest.json"
    if (runtime.is_symlink() or is_junction(runtime)
            or not python.is_file() or python.is_symlink() or is_junction(python)
            or not manifest_path.is_file() or manifest_path.is_symlink() or is_junction(manifest_path)):
        raise MultiBurstExecutionError("The private ASF runtime is missing from this product build")
    for relative in ("Library/bin", "Library/share/gdal", "Library/share/proj"):
        directory = runtime / relative
        if directory.is_symlink() or is_junction(directory) or not directory.is_dir():
            raise MultiBurstExecutionError(f"The private ASF runtime lacks {relative}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise MultiBurstExecutionError("The private ASF runtime manifest is invalid") from None
    if (not isinstance(manifest, dict)
            or manifest.get("schema_version") != "insar-monitor-asf-runtime/1"
            or manifest.get("upstream_version") != ASF_UPSTREAM_VERSION
            or manifest.get("upstream_commit") != ASF_UPSTREAM_COMMIT
            or manifest.get("platform") != "windows-x86_64"
            or not isinstance(manifest.get("python_version"), str)
            or not isinstance(manifest.get("gdal_version"), str)
            or not isinstance(manifest.get("proj_version"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", str(manifest.get("upstream_source_sha256", "")))
            or manifest.get("license_file_git_blobs") != {
                "LICENSE": "48c47bb0f19ff0269069b637d670470dc6c5df1b",
                "CITATION.cff": "753c1039baf0677f69dd6873b7f3c84221360770"}):
        raise MultiBurstExecutionError("The private ASF runtime does not match the pinned upstream component")
    return runtime, python, {"schema_version": manifest["schema_version"],
        "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        "upstream_version": manifest["upstream_version"],
        "upstream_commit": manifest["upstream_commit"], "platform": manifest["platform"],
        "python_version": manifest["python_version"], "gdal_version": manifest["gdal_version"],
        "proj_version": manifest["proj_version"],
        "upstream_source_sha256": manifest["upstream_source_sha256"],
        "license_file_git_blobs": manifest["license_file_git_blobs"]}


def asf_runtime_status() -> dict[str, Any]:
    """Public, non-secret capability summary for CLI/Desktop preflight."""
    try:
        _runtime, _python, manifest = _resolve_private_asf_runtime()
    except MultiBurstExecutionError as exc:
        return {"available": False, "status": "PRIVATE_ASF_RUNTIME_MISSING_OR_INVALID",
                "reason": str(exc), "upstream_version": ASF_UPSTREAM_VERSION,
                "upstream_commit": ASF_UPSTREAM_COMMIT}
    return {"available": True, "status": "PRIVATE_ASF_RUNTIME_PINNED",
            "upstream_version": manifest["upstream_version"],
            "upstream_commit": manifest["upstream_commit"],
            "platform": manifest["platform"]}


def _asf_worker_environment(runtime: Path) -> dict[str, str]:
    environment = os.environ.copy()
    library_bin = runtime / "Library" / "bin"
    gdal_data = runtime / "Library" / "share" / "gdal"
    proj_data = runtime / "Library" / "share" / "proj"
    for name in tuple(environment):
        if (name.upper().startswith(("PYTHON", "CONDA"))
                or name.upper() in {"VIRTUAL_ENV", "VIRTUAL_ENV_PROMPT", "EARTHDATA_TOKEN",
                                    "EARTHDATA_USERNAME", "EARTHDATA_PASSWORD"}):
            environment.pop(name, None)
    system_root = Path(environment.get("SystemRoot", r"C:\Windows"))
    system_bin = system_root / "System32"
    environment["PATH"] = os.pathsep.join(
        [str(path) for path in (library_bin, system_bin) if path.is_dir()])
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["PYTHONNOUSERSITE"] = "1"
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["GDAL_DATA"] = str(gdal_data)
    environment["PROJ_DATA"] = str(proj_data)
    environment["PROJ_LIB"] = str(proj_data)
    gdal_plugins = runtime / "Library" / "lib" / "gdalplugins"
    if gdal_plugins.is_dir():
        environment["GDAL_DRIVER_PATH"] = str(gdal_plugins)
    else:
        environment.pop("GDAL_DRIVER_PATH", None)
    return environment


class _ProcessTree:
    """Own one native process tree without matching unrelated processes."""

    def __init__(self, process: subprocess.Popen):
        self.process = process
        self.job = None
        self.target_pid: int | None = None
        if os.name == "nt" and hasattr(process, "_handle"):
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
            kernel32.CreateJobObjectW.restype = wintypes.HANDLE
            kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                          ctypes.c_void_p, wintypes.DWORD]
            kernel32.SetInformationJobObject.restype = wintypes.BOOL
            kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            job = kernel32.CreateJobObjectW(None, None)
            if not job:
                raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
            class BasicLimit(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                            ("PerJobUserTimeLimit", ctypes.c_int64),
                            ("LimitFlags", wintypes.DWORD),
                            ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t),
                            ("ActiveProcessLimit", wintypes.DWORD),
                            ("Affinity", ctypes.c_size_t),
                            ("PriorityClass", wintypes.DWORD),
                            ("SchedulingClass", wintypes.DWORD)]
            class IoCounters(ctypes.Structure):
                _fields_ = [(name, ctypes.c_uint64) for name in
                            ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                             "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]
            class ExtendedLimit(ctypes.Structure):
                _fields_ = [("BasicLimitInformation", BasicLimit), ("IoInfo", IoCounters),
                            ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
            info = ExtendedLimit()
            info.BasicLimitInformation.LimitFlags = 0x00002000  # KILL_ON_JOB_CLOSE
            if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
                kernel32.CloseHandle(job)
                raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
            if not kernel32.AssignProcessToJobObject(job, wintypes.HANDLE(process._handle)):
                kernel32.CloseHandle(job)
                raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject failed")
            self.job = job

    def stop(self, grace: float = 5.0) -> None:
        process = self.process
        if os.name == "nt" and self.job is not None:
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
            kernel32.TerminateJobObject.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            # Exact PID tree fallback is needed in hosts whose outer Job uses
            # SILENT_BREAKAWAY_OK.  The gate wrapper remains alive, so taskkill
            # can still identify its descendants; no name/port matching occurs.
            subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                           shell=False, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=grace, check=False)
            if self.target_pid is not None:
                _terminate_windows_descendants(self.target_pid)
            if not kernel32.TerminateJobObject(self.job, 1):
                raise OSError(ctypes.get_last_error(), "TerminateJobObject failed")
            if process.poll() is None:
                try:
                    process.wait(timeout=grace)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=grace)
            self.close()
            return
        if os.name != "nt" and hasattr(process, "pid"):
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=grace)
            return
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=grace)

    def close(self) -> None:
        if self.job is not None:
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
            kernel32.TerminateJobObject.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            if not kernel32.TerminateJobObject(self.job, 0):
                raise OSError(ctypes.get_last_error(), "TerminateJobObject failed")
            kernel32.CloseHandle(self.job)
            self.job = None
        elif os.name != "nt" and hasattr(self.process, "pid"):
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def _stop(process: subprocess.Popen, tree: _ProcessTree | None = None) -> None:
    (tree or _ProcessTree(process)).stop()


def _terminate_windows_descendants(root_pid: int) -> None:
    """Terminate the exact recorded PID ancestry, even after its parent exited."""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
    if snapshot == wintypes.HANDLE(-1).value:
        raise OSError(ctypes.get_last_error(), "CreateToolhelp32Snapshot failed")
    class ProcessEntry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    entry = ProcessEntry(); entry.dwSize = ctypes.sizeof(entry)
    parent: dict[int, int] = {}
    try:
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            parent[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    descendants = {root_pid}
    changed = True
    while changed:
        changed = False
        for pid, ppid in parent.items():
            if ppid in descendants and pid not in descendants:
                descendants.add(pid); changed = True
    for pid in sorted(descendants, reverse=True):
        handle = kernel32.OpenProcess(0x0001, False, pid)
        if handle:
            kernel32.TerminateProcess(handle, 1)
            kernel32.CloseHandle(handle)


def _run_burst2safe(argv: list[str], output_root: Path, settings: DownloadSettings,
                    deadline: float, *, environment: dict[str, str] | None = None,
                    cancelled=None) -> dict[str, Any]:
    started = time.monotonic()
    log_id = uuid.uuid4().hex
    stdout_path = output_root / f"native-{log_id}.stdout.log"
    stderr_path = output_root / f"native-{log_id}.stderr.log"
    creation = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    gate = output_root / f"native-{log_id}.start"
    status_path = output_root / f"native-{log_id}.exit"
    pid_path = output_root / f"native-{log_id}.pid"
    launch_argv = argv
    if os.name == "nt":
        # Popen returns after CreateProcess, so a fast parent could spawn before
        # AssignProcessToJobObject.  A tiny gate wrapper cannot spawn the real
        # command until assignment is complete.
        wrapper = ("import json,pathlib,subprocess,sys,time; g=pathlib.Path(sys.argv[1]); s=pathlib.Path(sys.argv[2]); p=pathlib.Path(sys.argv[3]); "
                   "deadline=time.monotonic()+30; "
                   "\nwhile not g.exists():\n"
                   "  time.sleep(.01)\n"
                   "  if time.monotonic()>deadline: raise SystemExit(124)\n"
                   "proc=subprocess.Popen(json.loads(sys.argv[4]), shell=False); p.write_text(str(proc.pid),encoding='ascii'); code=proc.wait(); "
                   "s.write_text(str(code),encoding='ascii'); "
                   "\nwhile True: time.sleep(60)")
        launch_argv = [sys.executable, "-c", wrapper, str(gate), str(status_path), str(pid_path), json.dumps(argv)]
    with stdout_path.open("xb") as stdout, stderr_path.open("xb") as stderr:
        process = subprocess.Popen(
            launch_argv, cwd=output_root, shell=False, stdin=subprocess.DEVNULL,
            stdout=stdout, stderr=stderr, env=environment, **creation,
        )
        tree = _ProcessTree(process)
        if os.name == "nt":
            gate.write_text("assigned", encoding="ascii")
        try:
            while True:
                if cancelled is not None and cancelled():
                    raise InterruptedError("ASF stack assembly was cancelled")
                if os.name == "nt" and tree.target_pid is None and pid_path.is_file():
                    pid_text = pid_path.read_text(encoding="ascii").strip()
                    if pid_text:
                        tree.target_pid = int(pid_text)
                if os.name == "nt" and status_path.is_file():
                    code = int(status_path.read_text(encoding="ascii"))
                else:
                    code = process.poll()
                if code is not None:
                    if code != 0:
                        if os.name == "nt":
                            _stop(process, tree)
                        raise MultiBurstExecutionError(
                            f"burst2safe failed with exit code {code}; bounded native logs were retained"
                        )

                if time.monotonic() >= deadline:
                    raise MultiBurstExecutionError("Multi-burst pair exceeded the configured deadline; partial output was retained")
                current_bytes = _tree_bytes(output_root)
                if current_bytes > settings.max_unpacked_bytes:
                    raise MultiBurstExecutionError("Acquisition output exceeded max_unpacked_bytes; partial output was retained")
                if shutil.disk_usage(output_root).free < settings.reserve_free_bytes:
                    raise MultiBurstExecutionError("Disk reserve would be breached; partial output was retained")
                if code is not None:
                    if os.name == "nt" and tree.job is not None:
                        _stop(process, tree)
                    else:
                        tree.close()  # Kills any descendant that survived a successful parent.
                    stdout.flush(); stderr.flush()
                    return {"exit_code": code, "elapsed_seconds": round(time.monotonic() - started, 3),
                            "stdout_log": stdout_path.name, "stderr_log": stderr_path.name,
                            "stdout_sha256": hashlib.sha256(stdout_path.read_bytes()).hexdigest(),
                            "stderr_sha256": hashlib.sha256(stderr_path.read_bytes()).hexdigest()}
                time.sleep(min(settings.poll_interval_s, max(0.01, deadline - time.monotonic())))
        except Exception:
            _stop(process, tree)
            raise
        finally:
            gate.unlink(missing_ok=True)
            status_path.unlink(missing_ok=True)
            pid_path.unlink(missing_ok=True)


def assemble_multiburst_pair(
    plan: dict[str, Any], stack_index: int, reference_epoch_index: int,
    secondary_epoch_index: int, output_dir: Path, report_path: Path, *,
    executable: str = "burst2safe", keep_files: bool = False,
    confirm_download: bool = False, resume: bool = False, offline: bool = False,
    retry_partial: bool = False, settings: DownloadSettings | None = None,
    downloader: BurstAssetDownloader | None = None, cancelled=None,
) -> dict[str, Any]:
    """Run a pair through the metered, offline burst2stack stack executor."""
    if executable != "burst2safe":
        raise MultiBurstExecutionError("Custom upstream executables are no longer supported")
    if type(keep_files) is not bool:
        raise MultiBurstExecutionError("keep_files must be a boolean")
    if type(resume) is not bool or type(offline) is not bool or type(retry_partial) is not bool:
        raise MultiBurstExecutionError("Resume, offline and partial-retry options must be booleans")
    if retry_partial and (not resume or offline):
        raise MultiBurstExecutionError("Partial retry requires --resume and cannot be offline")
    settings = settings or DownloadSettings()
    pair = prepare_multiburst_pair_request(
        plan, stack_index, reference_epoch_index, secondary_epoch_index, output_dir)
    requests = (pair.reference, pair.secondary)
    products = {item.get("granule_id"): Scene.model_validate(item) for item in plan["burst_products"]}
    unknown_sizes = sum(products[granule_id].size_bytes is None
                        for request in requests for granule_id in request.granule_ids)
    prepared = MultiBurstStackRequest(
        stack_key=pair.stack_key, platform=pair.reference.platform,
        direction=pair.direction, relative_orbit=pair.relative_orbit,
        subswath=pair.subswath, polarization=pair.polarization, epochs=requests,
        catalogued_burst_bytes=sum(request.catalogued_burst_bytes for request in requests),
        unknown_size_count=unknown_sizes,
    )
    result = assemble_multiburst_stack(
        plan, stack_index, output_dir, report_path, confirm_download=confirm_download,
        resume=resume, offline=offline, retry_partial=retry_partial,
        prepared_stack_request=prepared, keep_files=keep_files, settings=settings,
        downloader=downloader, cancelled=cancelled,
    )
    by_epoch = {record["epoch_index"]: record for record in result["epochs"]}
    try:
        pair_report = validate_multiburst_pair(
            Path(by_epoch[reference_epoch_index]["safe_path"]),
            Path(by_epoch[secondary_epoch_index]["safe_path"]),
            _scenes_for_request(plan, pair.reference), _scenes_for_request(plan, pair.secondary),
            settings=settings,
        )
    except Exception as exc:
        failure = {"status": "MULTIBURST_PAIR_FAILED", "acquisition_status": "MULTIBURST_PAIR_FAILED",
                   "scientific_readiness": "NOT_VALIDATED", "stack_status": result.get("status"),
                   "error": str(exc) if isinstance(exc, (MultiBurstExecutionError, MultiBurstPlanError))
                       else "Pair validation failed; assembled SAFE files were retained.",
                   "output_dir": str(output_dir), "partial_output_preserved": True}
        atomic_json(report_path, failure)
        raise MultiBurstExecutionError(failure["error"]) from None
    pair_report.update({
        "stack_status": result.get("status"),
        "acquisition_status": "MULTIBURST_PAIR_RECEIVED_AND_STRUCTURALLY_VALIDATED",
        "provider": "ASF", "stack_index": stack_index,
        "reference_epoch_index": reference_epoch_index,
        "secondary_epoch_index": secondary_epoch_index,
        "stack_report": str(Path(output_dir).resolve() / "stack-manifest.json"),
        "keep_files_in_output": keep_files, "input_cache_retained": True,
        "scientific_readiness": "NOT_VALIDATED",
    })
    atomic_json(report_path, pair_report)
    return pair_report

def _scenes_for_request(plan: dict[str, Any], request) -> list:
    from .models import Scene
    products = {item.get("granule_id"): Scene.model_validate(item) for item in plan["burst_products"]}
    return [products[granule_id] for granule_id in request.granule_ids]



def _checkpoint_burst2stack_epoch(
    plan: dict[str, Any], stack_index: int, request, epoch_dir: Path,
    epoch_assets: dict[str, dict[str, Any]], runtime_manifest: dict[str, Any],
    settings: DownloadSettings, deadline: float, checkpoint: dict[str, Any],
    checkpoint_path: Path, *, selected_epoch_indices: tuple[int, ...],
    metrics: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, str], list[bool], Path, dict[str, Any]]:
    marker_path = epoch_dir / "burst2stack-complete.json"
    if marker_path.is_symlink() or is_junction(marker_path) or not marker_path.is_file():
        raise MultiBurstExecutionError("Upstream burst2stack completion marker is missing or linked")
    try:
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise MultiBurstExecutionError("Upstream burst2stack completion marker is invalid") from None
    scenes = _scenes_for_request(plan, request)
    expected_assets = sorted(epoch_assets.values(), key=lambda item: item["source_url"])
    if (not isinstance(marker, dict) or marker.get("schema_version") != "asf-burst2stack-epoch/1"
            or marker.get("status") != "ASF_BURST2STACK_EPOCH_COMPLETE"
            or marker.get("plan_hash") != plan.get("manifest_hash")
            or marker.get("stack_index") != stack_index
            or marker.get("epoch_index") != request.epoch_index
            or marker.get("acquisition_id") != request.acquisition_id
            or marker.get("absolute_orbit") != scenes[0].absolute_orbit
            or marker.get("runtime_manifest") != runtime_manifest
            or marker.get("inputs") != expected_assets
            or marker.get("granule_ids") != list(request.granule_ids)
            or not isinstance(marker.get("safe_name"), str)):
        raise MultiBurstExecutionError("Upstream burst2stack completion evidence differs from the prepared epoch")
    safe_path = epoch_dir / marker["safe_name"]
    if (safe_path.is_symlink() or is_junction(safe_path) or safe_path.parent != epoch_dir
            or safe_path.suffix != ".SAFE" or not safe_path.is_dir()):
        raise MultiBurstExecutionError("Upstream burst2stack SAFE path is invalid")
    safe_dirs = [path for path in epoch_dir.glob("*.SAFE") if path.is_dir() and not path.is_symlink()]
    if len(safe_dirs) != 1 or safe_dirs[0] != safe_path:
        raise MultiBurstExecutionError("Upstream burst2stack did not produce exactly one SAFE for the epoch")
    inventory = _safe_inventory(safe_path, deadline)
    structural = validate_multiburst_safe(safe_path, scenes, settings=settings)
    validation, support_mask = _inspect_stack_epoch_aoi_support(
        safe_path, scenes, plan, settings, stack_index=stack_index,
        selected_epoch_indices=selected_epoch_indices)
    validation = {**validation, "safe_structure": structural}
    checkpoint["epochs"][str(request.epoch_index)] = {
        "safe_name": safe_path.name, "epoch_directory": epoch_dir.name,
        "sha256": inventory, "asset_sources": sorted(epoch_assets),
        "assets": expected_assets, "runtime_manifest": runtime_manifest,
        "validation_status": validation.get("status", "STRUCTURALLY_VALIDATED"),
        "aoi_sample_support_status": validation.get("status"),
        "assembly_api": "burst2safe.burst2stack.burst2stack",
    }
    atomic_json(checkpoint_path, checkpoint)
    completed = {"epoch_index": request.epoch_index, "acquisition_id": request.acquisition_id,
                 "acquired_at": min(scene.acquired_at for scene in scenes).isoformat(),
                 "safe_path": str(safe_path), "cache_hit": False,
                 "granule_count": len(request.granule_ids),
                 "safe_sha256": canonical_hash(inventory), "validation": validation,
                 "worker": marker, "runtime_manifest": runtime_manifest,
                 **(metrics or {})}
    return completed, inventory, support_mask, safe_path, validation

def assemble_multiburst_stack(
    plan: dict[str, Any],
    stack_index: int,
    output_dir: Path,
    report_path: Path,
    *,
    confirm_download: bool = False,
    resume: bool = False,
    offline: bool = False,
    retry_partial: bool = False,
    epoch_indices: list[int] | tuple[int, ...] | None = None,
    prepared_stack_request: MultiBurstStackRequest | None = None,
    keep_files: bool = False,
    settings: DownloadSettings | None = None,
    downloader: BurstAssetDownloader | None = None,
    cancelled=None,
) -> dict[str, Any]:
    """Download exact planned ASF burst assets and assemble every epoch with burst2stack.

    ASF transfer is performed by the existing bounded transport. The pinned
    upstream burst2stack API runs in an isolated worker with prepared catalogue
    and download adapters. Each completed SAFE is structurally checked and
    checkpointed before the next epoch.
    """
    settings = settings or DownloadSettings()
    if type(confirm_download) is not bool or type(offline) is not bool:
        raise MultiBurstExecutionError("Download confirmation and offline mode must be booleans")
    if type(keep_files) is not bool:
        raise MultiBurstExecutionError("keep_files must be a boolean")
    if not offline and not confirm_download:
        raise MultiBurstExecutionError("Review the prepared stack and pass explicit download confirmation")
    if offline and confirm_download:
        raise MultiBurstExecutionError("Offline assembly cannot request a download confirmation")
    if retry_partial and (not resume or offline):
        raise MultiBurstExecutionError("Partial retry requires --resume and cannot be offline")
    if not isinstance(output_dir, Path) or not isinstance(report_path, Path):
        raise MultiBurstExecutionError("Output and report paths must be Path values")
    if output_dir.is_symlink() or is_junction(output_dir):
        raise MultiBurstExecutionError("Linked output directory is refused")
    if report_path.exists() or report_path.is_symlink() or is_junction(report_path):
        raise MultiBurstExecutionError("Report path already exists; choose a new path")
    resolved_output = output_dir.expanduser().resolve()
    resolved_report = report_path.expanduser().resolve()
    cache_root = settings.cache_dir.expanduser().resolve()
    if cache_root.is_relative_to(resolved_output) or resolved_output.is_relative_to(cache_root):
        raise MultiBurstExecutionError("Input cache and stack output must be separate directories")
    try:
        resolved_report.relative_to(resolved_output)
    except ValueError:
        pass
    else:
        raise MultiBurstExecutionError("Report must be outside the acquisition output directory")

    if prepared_stack_request is None:
        full_stack = prepare_multiburst_stack_request(plan, stack_index, resolved_output)
    else:
        expected_stack_key = plan.get("stacks", [])[stack_index].get("stack_key")
        if (prepared_stack_request.stack_key != expected_stack_key
                or any(request.stack_index != stack_index or request.stack_key != expected_stack_key
                       for request in prepared_stack_request.epochs)
                or epoch_indices is not None):
            raise MultiBurstExecutionError("Prepared stack request does not match this plan/stack selection")
        full_stack = prepared_stack_request
    if epoch_indices is None:
        selected_epochs = full_stack.epochs
    else:
        if (not isinstance(epoch_indices, (list, tuple)) or len(epoch_indices) < 2
                or any(type(index) is not int or index < 0 for index in epoch_indices)
                or len(epoch_indices) != len(set(epoch_indices))
                or any(index >= len(full_stack.epochs) for index in epoch_indices)):
            raise MultiBurstExecutionError("At least two distinct, valid epoch indices are required")
        if list(epoch_indices) != sorted(epoch_indices):
            raise MultiBurstExecutionError("Selected stack epochs must remain chronological")
        selected_epochs = tuple(full_stack.epochs[index] for index in epoch_indices)
    stack = MultiBurstStackRequest(
        stack_key=full_stack.stack_key, platform=full_stack.platform, direction=full_stack.direction,
        relative_orbit=full_stack.relative_orbit, subswath=full_stack.subswath,
        polarization=full_stack.polarization, epochs=tuple(selected_epochs),
        catalogued_burst_bytes=sum(epoch.catalogued_burst_bytes for epoch in selected_epochs),
        unknown_size_count=sum(scene.size_bytes is None for epoch in selected_epochs
                               for scene in _scenes_for_request(plan, epoch)),
    )
    selected_epoch_indices = tuple(request.epoch_index for request in stack.epochs)
    _stack_aoi_sample_policy(plan, stack_index, selected_epoch_indices)
    if stack.catalogued_burst_bytes > settings.max_transfer_bytes:
        raise MultiBurstExecutionError("Catalogue size hints exceed max_transfer_bytes")
    resolved_output.parent.mkdir(parents=True, exist_ok=True)
    if resolved_output.exists() and not resume:
        raise MultiBurstExecutionError("Output directory already exists; choose a new path")
    if resume and not resolved_output.is_dir():
        raise MultiBurstExecutionError("Resume output directory is missing")
    resolved_output.mkdir(parents=False, exist_ok=resume)

    started = time.monotonic()
    deadline = started + settings.deadline_s
    checkpoint_path = resolved_output / "completed-stack.json"
    identity = canonical_hash({"plan": plan, "stack": stack_index,
                               "epochs": [request.epoch_index for request in stack.epochs],
                               "keep_files": keep_files,
                               "aoi_sample_support_contract": "selected-epochs-common-swath-footprint-complex-read/1",
                               "aoi_sample_spacing_m": 20})
    checkpoint = {"schema_version": "asf-stack-checkpoint/3", "identity": identity, "epochs": {}}
    if resume:
        if checkpoint_path.is_symlink() or is_junction(checkpoint_path) or not checkpoint_path.is_file():
            raise MultiBurstExecutionError("Resume requires a completed-epoch stack checkpoint")
        try:
            checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise MultiBurstExecutionError("Stack resume checkpoint is invalid") from None
        if (checkpoint.get("schema_version") != "asf-stack-checkpoint/3"
                or checkpoint.get("identity") != identity or not isinstance(checkpoint.get("epochs"), dict)):
            raise MultiBurstExecutionError("Stack checkpoint does not match the selected plan or AOI pixel-check contract")
        allowed_epoch_keys = {str(epoch.epoch_index) for epoch in stack.epochs}
        if set(checkpoint["epochs"]) - allowed_epoch_keys:
            raise MultiBurstExecutionError("Stack checkpoint contains an unknown epoch")
    else:
        atomic_json(checkpoint_path, checkpoint)

    own_downloader = downloader is None
    downloader = downloader or BurstAssetDownloader(
        settings, credentials=Credentials() if offline else None)
    downloader._deadline = deadline if downloader._deadline <= 0 else min(downloader._deadline, deadline)
    try:
        # Verify all completed SAFE checkpoints before allowing another request.
        verified: dict[int, tuple[Path, dict[str, str], str, dict[str, Any] | None,
                                  dict[str, Any], list[bool]]] = {}
        support_masks: dict[int, list[bool]] = {}
        epoch_directories: dict[int, Path] = {}
        asset_inventory: dict[str, dict[str, Any]] = {}
        for request in stack.epochs:
            if cancelled is not None and cancelled():
                raise InterruptedError("ASF stack assembly was cancelled")
            epoch_index = request.epoch_index
            key = str(epoch_index)
            epoch_dir = resolved_output / f"epoch-{epoch_index:04d}"
            cached = checkpoint["epochs"].get(key)
            if cached is not None:
                if (not isinstance(cached, dict) or not isinstance(cached.get("safe_name"), str)
                        or not isinstance(cached.get("sha256"), dict)):
                    raise MultiBurstExecutionError("Invalid cached stack epoch schema")
                directory_name = cached.get("epoch_directory", epoch_dir.name)
                local_origin = cached.get("origin") == "EXPLICIT_LOCAL_PAIR_REGISTRATION"
                allowed_local_directories = {"reference", "secondary"}
                if (not isinstance(directory_name, str)
                        or (local_origin and directory_name not in allowed_local_directories)
                        or (not local_origin and not re.fullmatch(
                            rf"epoch-{epoch_index:04d}(?:-attempt-[0-9a-f]{{32}})?", directory_name))):
                    raise MultiBurstExecutionError("Invalid cached stack epoch directory")
                epoch_dir = resolved_output / directory_name
                safe_path = epoch_dir / cached["safe_name"]
                if (epoch_dir.is_symlink() or is_junction(epoch_dir) or safe_path.is_symlink()
                        or is_junction(safe_path) or safe_path.parent != epoch_dir
                        or safe_path.suffix != ".SAFE"):
                    raise MultiBurstExecutionError("Invalid cached stack SAFE path")
                if _tree_bytes(resolved_output) > settings.max_unpacked_bytes:
                    raise MultiBurstExecutionError("Cached stack output exceeds max_unpacked_bytes")
                if _safe_inventory(safe_path, deadline) != cached["sha256"]:
                    raise MultiBurstExecutionError("Cached stack SAFE integrity mismatch; no download was started")
                scenes = _scenes_for_request(plan, request)
                validation, support_mask = _inspect_stack_epoch_aoi_support(
                    safe_path, scenes, plan, settings, stack_index=stack_index,
                    selected_epoch_indices=selected_epoch_indices)
                cache_origin = cached.get("origin", "CONTROLLED_STACK_RUN")
                cached_assets = cached.get("assets")
                if not isinstance(cached_assets, list):
                    raise MultiBurstExecutionError("Cached stack epoch has no asset provenance")
                if local_origin:
                    if cached_assets or cached.get("runtime_manifest") is not None:
                        raise MultiBurstExecutionError("Locally registered SAFE must not claim cached burst inputs")
                    verified[epoch_index] = (safe_path, cached["sha256"], cache_origin, None,
                                             validation, support_mask)
                    epoch_directories[epoch_index] = epoch_dir
                    continue
                cached_runtime = cached.get("runtime_manifest")
                if (not isinstance(cached_runtime, dict)
                        or cached_runtime.get("upstream_version") != ASF_UPSTREAM_VERSION
                        or cached_runtime.get("upstream_commit") != ASF_UPSTREAM_COMMIT
                        or cached_runtime.get("platform") != "windows-x86_64"
                        or not re.fullmatch(r"[0-9a-f]{64}", str(cached_runtime.get("manifest_sha256", "")))):
                    raise MultiBurstExecutionError("Cached stack epoch lacks pinned ASF runtime provenance")
                expected_assets = {}
                for scene in _scenes_for_request(plan, request):
                    sources = burst_asset_sources(scene)
                    expected_assets[sources["tiff_url"]] = (sources["tiff_filename"], "tiff", scene)
                    expected_assets[sources["xml_url"]] = (sources["xml_filename"], "xml", scene)
                cached_urls = [record.get("source_url") for record in cached_assets if isinstance(record, dict)]
                if len(cached_urls) != len(set(cached_urls)) or set(cached_urls) != set(expected_assets):
                    raise MultiBurstExecutionError("Cached stack assets do not match the prepared epoch selection")
                for record in cached_assets:
                    if not isinstance(record, dict) or not all(
                            isinstance(record.get(field), str) for field in ("source_url", "filename", "kind")):
                        raise MultiBurstExecutionError("Cached stack asset provenance is invalid")
                    expected_filename, expected_kind, source_scene = expected_assets[record["source_url"]]
                    if (record["filename"], record["kind"]) != (expected_filename, expected_kind):
                        raise MultiBurstExecutionError("Cached stack asset filename/kind does not match the plan")
                    receipt = _fetch_stack_asset(
                        downloader, source_scene, expected_kind, offline=True,
                        output_root=resolved_output, settings=settings)
                    if (receipt.get("sha256") != record.get("sha256")
                            or receipt.get("bytes") != record.get("bytes")):
                        raise MultiBurstExecutionError("Cached stack source asset integrity mismatch")
                    asset_inventory[record["source_url"]] = {**record, "path": receipt["path"],
                                                               "cache_hit": True}
                verified[epoch_index] = (safe_path, cached["sha256"], cache_origin,
                                         cached_runtime, validation, support_mask)
            else:
                marker_path = epoch_dir / "burst2stack-complete.json"
                if epoch_dir.exists() and marker_path.is_file() and not retry_partial:
                    try:
                        marker = json.loads(marker_path.read_text(encoding="utf-8"))
                        runtime, asf_python, recovered_runtime = _resolve_private_asf_runtime()
                        scenes = _scenes_for_request(plan, request)
                        expected_assets = {}
                        for scene in scenes:
                            sources = burst_asset_sources(scene)
                            expected_assets[sources["tiff_url"]] = (sources["tiff_filename"], "tiff", scene)
                            expected_assets[sources["xml_url"]] = (sources["xml_filename"], "xml", scene)
                        marker_assets = marker.get("inputs")
                        if not isinstance(marker_assets, list):
                            raise MultiBurstExecutionError("Burst2stack recovery marker has no asset provenance")
                        recovered_assets = {}
                        for record in marker_assets:
                            if not isinstance(record, dict) or not isinstance(record.get("source_url"), str):
                                raise MultiBurstExecutionError("Burst2stack recovery asset record is invalid")
                            expected = expected_assets.get(record["source_url"])
                            if expected is None or (record.get("filename"), record.get("kind")) != expected[:2]:
                                raise MultiBurstExecutionError("Burst2stack recovery assets differ from the prepared epoch")
                            receipt = _fetch_stack_asset(
                                downloader, expected[2], expected[1], offline=True,
                                output_root=resolved_output, settings=settings)
                            if (receipt.get("sha256") != record.get("sha256")
                                    or receipt.get("bytes") != record.get("bytes")):
                                raise MultiBurstExecutionError("Burst2stack recovery input cache integrity mismatch")
                            recovered_assets[record["source_url"]] = record
                            asset_inventory[record["source_url"]] = {**record, "path": receipt["path"], "cache_hit": True}
                        if set(recovered_assets) != set(expected_assets):
                            raise MultiBurstExecutionError("Burst2stack recovery marker omits selected inputs")
                        _, inventory, support_mask, safe_path, validation = _checkpoint_burst2stack_epoch(
                            plan, stack_index, request, epoch_dir, recovered_assets, recovered_runtime,
                            settings, deadline, checkpoint, checkpoint_path,
                            selected_epoch_indices=selected_epoch_indices)
                        verified[epoch_index] = (safe_path, inventory, "RECOVERED_BURST2STACK_COMPLETION_MARKER",
                                                 recovered_runtime, validation, support_mask)
                        epoch_directories[epoch_index] = epoch_dir
                        continue
                    except Exception:
                        raise MultiBurstExecutionError(
                            "Uncheckpointed burst2stack output could not be safely recovered; original output was retained") from None
                if epoch_dir.exists():
                    if not retry_partial:
                        raise MultiBurstExecutionError(
                            "Uncheckpointed partial epoch is retained; use a fresh output or explicit partial retry")
                    epoch_dir = resolved_output / (epoch_dir.name + "-attempt-" + uuid.uuid4().hex)
                epoch_directories[epoch_index] = epoch_dir

        if sum(item["bytes"] for item in asset_inventory.values()) > settings.max_transfer_bytes:
            raise MultiBurstExecutionError("Cached selected ASF assets exceed max_transfer_bytes")

        if _tree_bytes(resolved_output) > settings.max_unpacked_bytes:
            raise MultiBurstExecutionError("Retained stack output exceeds max_unpacked_bytes")
        if _combined_tree_bytes(cache_root, resolved_output) > settings.max_unpacked_bytes:
            raise MultiBurstExecutionError("Input cache plus retained stack output exceeds max_unpacked_bytes")
        if shutil.disk_usage(resolved_output).free < settings.max_unpacked_bytes + settings.reserve_free_bytes:
            raise MultiBurstExecutionError("Insufficient disk space for max_unpacked_bytes plus reserve")

        missing_requests = [request for request in stack.epochs if request.epoch_index not in verified]
        completed_by_index: dict[int, dict[str, Any]] = {}
        for request in stack.epochs:
            if request.epoch_index not in verified:
                continue
            (safe_path, inventory, cache_origin, epoch_runtime_manifest,
             validation, support_mask) = verified[request.epoch_index]
            support_masks[request.epoch_index] = support_mask
            scenes = _scenes_for_request(plan, request)
            completed_by_index[request.epoch_index] = {
                "epoch_index": request.epoch_index, "acquisition_id": request.acquisition_id,
                "acquired_at": min(scene.acquired_at for scene in scenes).isoformat(),
                "safe_path": str(safe_path), "cache_hit": True, "cache_origin": cache_origin,
                "granule_count": len(request.granule_ids), "safe_sha256": canonical_hash(inventory),
                "validation": validation, "runtime_manifest": epoch_runtime_manifest}

        if missing_requests:
            runtime, asf_python, runtime_manifest = _resolve_private_asf_runtime()
            worker = Path(__file__).with_name("asf_local_worker.py").resolve(strict=True)
            if worker.is_symlink() or is_junction(worker):
                raise MultiBurstExecutionError("Bundled ASF worker is linked")
            worker_environment = _asf_worker_environment(runtime)
            worker_epochs = []
            epoch_assets_by_index: dict[int, dict[str, dict[str, Any]]] = {}
            for request in missing_requests:
                if cancelled is not None and cancelled():
                    raise InterruptedError("ASF stack assembly was cancelled")
                epoch_index = request.epoch_index
                epoch_dir = epoch_directories[epoch_index]
                epoch_dir.mkdir()
                scenes = _scenes_for_request(plan, request)
                epoch_assets: dict[str, dict[str, Any]] = {}
                retained_by_url: dict[str, Path] = {}
                worker_scenes = []
                for scene in scenes:
                    if cancelled is not None and cancelled():
                        raise InterruptedError("ASF stack assembly was cancelled")
                    sources = burst_asset_sources(scene)
                    tiff = _fetch_stack_asset(downloader, scene, "tiff", offline=offline,
                                              output_root=resolved_output, settings=settings)
                    xml = _fetch_stack_asset(downloader, scene, "xml", offline=offline,
                                             output_root=resolved_output, settings=settings)
                    local_inputs = {"tiff": Path(tiff["path"]), "xml": Path(xml["path"])}
                    for kind, receipt in (("tiff", tiff), ("xml", xml)):
                        asset_path = Path(receipt["path"])
                        if (asset_path.is_symlink() or is_junction(asset_path) or not asset_path.is_file()
                                or not asset_path.resolve().is_relative_to(cache_root)):
                            raise MultiBurstExecutionError("ASF asset cache returned a missing or out-of-cache path")
                        asset_key = receipt["source_url"]
                        existing = asset_inventory.get(asset_key)
                        record = {"kind": kind, "filename": receipt["filename"], "bytes": receipt["bytes"],
                                  "sha256": receipt["sha256"], "cache_hit": receipt["cache_hit"],
                                  "path": str(asset_path.resolve()), "source_url": receipt["source_url"]}
                        if existing is not None and existing["path"] != record["path"]:
                            raise MultiBurstExecutionError("Duplicate ASF asset digest maps to different cache paths")
                        if keep_files:
                            retained = retained_by_url.get(asset_key)
                            if retained is None:
                                retained = _retain_stack_asset(receipt, epoch_dir)
                                retained_by_url[asset_key] = retained
                            record["retained_path"] = str(retained.resolve())
                            local_inputs[kind] = retained
                        asset_inventory[asset_key] = record
                        epoch_assets[asset_key] = record
                        if _combined_tree_bytes(cache_root, resolved_output) > settings.max_unpacked_bytes:
                            raise MultiBurstExecutionError("Input cache plus stack output exceeded max_unpacked_bytes")
                    worker_scenes.append({
                        "granule_id": scene.granule_id, "parent_slc_id": scene.parent_slc_id,
                        "subswath": scene.subswath, "polarization": scene.polarization,
                        "burst_index": scene.burst_index, "full_burst_id": scene.full_burst_id,
                        "platform": scene.platform, "direction": scene.direction,
                        "relative_orbit": scene.relative_orbit, "absolute_orbit": scene.absolute_orbit,
                        "acquired_at": scene.acquired_at.isoformat(),
                        "tiff_url": sources["tiff_url"], "tiff_filename": sources["tiff_filename"],
                        "tiff_path": str(local_inputs["tiff"].resolve()),
                        "tiff_sha256": tiff["sha256"], "tiff_bytes": tiff["bytes"],
                        "xml_url": sources["xml_url"], "xml_filename": sources["xml_filename"],
                        "xml_path": str(local_inputs["xml"].resolve()),
                        "xml_sha256": xml["sha256"], "xml_bytes": xml["bytes"],
                    })
                epoch_assets_by_index[epoch_index] = epoch_assets
                worker_epochs.append({
                    "epoch_index": epoch_index, "acquisition_id": request.acquisition_id,
                    "absolute_orbit": scenes[0].absolute_orbit, "platform": scenes[0].platform,
                    "acquired_at": min(scene.acquired_at for scene in scenes).isoformat(),
                    "output_dir": str(epoch_dir.resolve()), "scenes": worker_scenes,
                    "assets": sorted(epoch_assets.values(), key=lambda item: item["source_url"]),
                })
            selected_asset_bytes = sum(item["bytes"] for item in asset_inventory.values())
            if selected_asset_bytes > settings.max_transfer_bytes:
                raise MultiBurstExecutionError("Selected cached ASF assets exceed max_transfer_bytes")
            if (_combined_tree_bytes(cache_root, resolved_output) > settings.max_unpacked_bytes
                    or shutil.disk_usage(resolved_output).free < settings.max_unpacked_bytes + settings.reserve_free_bytes):
                raise MultiBurstExecutionError("Stack inputs exceed unpacked/disk reserve limits")
            acquired_dates = [datetime.fromisoformat(epoch["acquired_at"]).date() for epoch in worker_epochs]
            worker_plan = {
                "schema_version": "asf-burst2stack-input/1", "plan_hash": plan["manifest_hash"],
                "stack_index": stack_index, "stack_key": stack.stack_key,
                "processing_aoi": plan.get("processing_aoi") or plan["query"]["aoi"],
                "allowed_input_roots": [str(cache_root), str(resolved_output)],
                "mode": stack.subswath[:2],
                "start_date": min(acquired_dates).isoformat(), "end_date": max(acquired_dates).isoformat(),
                "stack": {"direction": stack.direction, "relative_orbit": stack.relative_orbit,
                          "platform": stack.platform,
                          "subswath": stack.subswath, "polarization": stack.polarization,
                          "required_full_burst_ids": list(plan["stacks"][stack_index]["required_full_burst_ids"])},
                "runtime_manifest": runtime_manifest, "epochs": worker_epochs,
            }
            worker_plan_path = resolved_output / f"burst2stack-plan-{uuid.uuid4().hex}.json"
            atomic_json(worker_plan_path, worker_plan)
            argv = [str(asf_python), "-I", "-B", str(worker), "--stack-plan", str(worker_plan_path),
                    "--work-dir", str(resolved_output)]
            try:
                metrics = _run_burst2safe(argv, resolved_output, settings, deadline,
                                          environment=worker_environment, cancelled=cancelled)
                try:
                    worker_lines = Path(resolved_output / metrics["stdout_log"]).read_text(encoding="utf-8").splitlines()
                    worker_result = next(json.loads(line) for line in reversed(worker_lines)
                                         if line.startswith("{") and line.endswith("}"))
                except (OSError, json.JSONDecodeError, StopIteration):
                    raise MultiBurstExecutionError("Bundled ASF burst2stack worker returned no completion record") from None
                if (worker_result.get("status") != "ASF_BURST2STACK_COMPLETE"
                        or worker_result.get("upstream_version") != ASF_UPSTREAM_VERSION
                        or worker_result.get("all_annotations") is not True
                        or worker_result.get("network_allowed") is not False
                        or worker_result.get("source_cleanup") is not False
                        or worker_result.get("epoch_indices") != [request.epoch_index for request in missing_requests]):
                    raise MultiBurstExecutionError("Bundled ASF burst2stack result differs from the prepared stack")
            except Exception:
                for request in missing_requests:
                    epoch_assets = epoch_assets_by_index[request.epoch_index]
                    epoch_dir = epoch_directories[request.epoch_index]
                    marker_path = epoch_dir / "burst2stack-complete.json"
                    if not marker_path.is_file() or marker_path.is_symlink():
                        continue
                    try:
                        item, inventory, support_mask, _safe_path, _validation = _checkpoint_burst2stack_epoch(
                            plan, stack_index, request, epoch_dir, epoch_assets, runtime_manifest,
                            settings, deadline, checkpoint, checkpoint_path,
                            selected_epoch_indices=selected_epoch_indices)
                    except Exception:
                        continue
                    support_masks[request.epoch_index] = support_mask
                    completed_by_index[request.epoch_index] = item
                raise
            for request in missing_requests:
                item, inventory, support_mask, _safe_path, _validation = _checkpoint_burst2stack_epoch(
                    plan, stack_index, request, epoch_directories[request.epoch_index],
                    epoch_assets_by_index[request.epoch_index], runtime_manifest, settings,
                    deadline, checkpoint, checkpoint_path,
                    selected_epoch_indices=selected_epoch_indices, metrics=metrics)
                support_masks[request.epoch_index] = support_mask
                completed_by_index[request.epoch_index] = item
        completed = [completed_by_index[request.epoch_index] for request in stack.epochs]

        actual_bytes = _tree_bytes(resolved_output)
        if time.monotonic() >= deadline or shutil.disk_usage(resolved_output).free < settings.reserve_free_bytes:
            raise MultiBurstExecutionError("Stack validation exceeded deadline or disk reserve")
        ordered_support_masks = [support_masks[request.epoch_index] for request in stack.epochs]
        if len({len(mask) for mask in ordered_support_masks}) != 1:
            raise MultiBurstExecutionError("AOI sample grid changed across SAFE epochs")
        common_support = [all(mask[index] for mask in ordered_support_masks)
                          for index in range(len(ordered_support_masks[0]))]
        common_fraction = sum(common_support) / len(common_support)
        _, support_threshold, stack_aoi = _stack_aoi_sample_policy(
            plan, stack_index, selected_epoch_indices)
        if common_fraction + 1e-10 < support_threshold:
            raise MultiBurstExecutionError(
                f"Stack common sampled complex-pixel support {common_fraction:.6g} is below the prepared AOI threshold {support_threshold:.6g}")
        aoi_sample_support = {
            "status": "SAMPLED_COMPLEX_PIXEL_SUPPORT_PASSED",
            "scope": "SAMPLED_ACTUAL_COMPLEX_IQ_PIXELS_WITHIN_ANNOTATED_VALID_SUPPORT",
            "threshold": support_threshold,
            "stack_aoi": stack_aoi,
            "sampled_centres": len(common_support),
            "common_valid_support_centres": sum(common_support),
            "common_valid_support_sample_fraction": common_fraction,
            "per_epoch": [{"epoch_index": request.epoch_index,
                "valid_support_centres": sum(support_masks[request.epoch_index]),
                "valid_support_sample_fraction": sum(support_masks[request.epoch_index]) /
                    len(support_masks[request.epoch_index])}
                for request in stack.epochs],
            "sampling": completed[0]["validation"]["aoi_support"]["sampling"],
            "limitations": [
                "This sampled threshold checks local SAFE geolocation, annotated valid ranges and finite complex TIFF values; it is not exact area coverage.",
                "It does not establish parent-SLC equality, phase continuity, ESD, coregistration or geodetic accuracy.",
            ],
        }
        runtime_manifests_by_hash = {
            canonical_hash(item["runtime_manifest"]): item["runtime_manifest"]
            for item in completed if isinstance(item.get("runtime_manifest"), dict)
        }
        runtime_manifests = [runtime_manifests_by_hash[key] for key in sorted(runtime_manifests_by_hash)]
        stack_manifest = {
            "schema_version": "asf-assembled-stack/1",
            "status": "MULTIBURST_STACK_ASSEMBLED_STRUCTURALLY_VALIDATED",
            "provider": "ASF", "plan_hash": plan["manifest_hash"],
            "stack_index": stack_index, "stack_key": stack.stack_key,
            "direction": stack.direction, "relative_orbit": stack.relative_orbit,
            "subswath": stack.subswath, "polarization": stack.polarization,
            "epoch_count": len(stack.epochs), "epochs": completed,
            "selected_asset_count": len(asset_inventory), "selected_asset_bytes": sum(
                item["bytes"] for item in asset_inventory.values()),
            "selected_assets": sorted(asset_inventory.values(), key=lambda item: (item["kind"], item["filename"])),
            "transfer_response_body_budget": downloader.response_budget.receipt(),
            "catalogued_burst_bytes_hint": stack.catalogued_burst_bytes,
            "catalogue_unknown_size_count": stack.unknown_size_count,
            "aoi_sample_support": aoi_sample_support,
            "actual_output_bytes": actual_bytes,
            "input_cache_bytes": _tree_bytes(cache_root),
            "combined_retained_bytes": _combined_tree_bytes(cache_root, resolved_output),
            "limits": settings.model_dump(mode="json"),
            "upstream": {"repository": ASF_UPSTREAM_REPOSITORY, "version": ASF_UPSTREAM_VERSION,
                         "commit": ASF_UPSTREAM_COMMIT, "license": ASF_UPSTREAM_LICENSE,
                         "license_notice": ASF_LICENSE_NOTICE,
                         "assembly_api": "burst2safe.burst2stack.burst2stack",
                         "runtime_manifest": runtime_manifests[0] if len(runtime_manifests) == 1 else None,
                         "runtime_manifests": runtime_manifests},
            "assembly_policy": {"exact_plan_granules_only": True, "network_enabled_in_assembler": False,
                                "all_annotations": True, "upstream_source_cleanup": False,
                                "selected_inputs_copied_to_output": keep_files,
                                "sampled_aoi_policy": "query AOI intersected with the selected-swath burst footprints for every selected stack epoch"},
            "scientific_readiness": "NOT_VALIDATED",
            "limitations": [
                "SAFE structure, sampled AOI support and finite complex TIFF pixels were checked; parent-SLC I/Q equality was not established.",
                "AOI support is estimated from regular ground sample centres and SAFE geolocation/valid-sample masks, not exact area coverage.",
                "SAFE assembly is not TOPS debursting, coregistration, interferogram formation, PS/SBAS, or geodetic validation.",
                "POEORB/DEM preparation and frozen scientific support policy are separate downstream gates.",
            ],
        }
        atomic_json(resolved_output / "stack-manifest.json", stack_manifest)
        atomic_json(resolved_report, stack_manifest)
        return stack_manifest
    except Exception as exc:
        try:
            actual_bytes = _tree_bytes(resolved_output)
        except Exception:
            actual_bytes = None
        error = (str(exc) if isinstance(exc, (MultiBurstExecutionError, MultiBurstPlanError))
                 else "ASF stack acquisition or structural validation failed; inspect local evidence without sharing credentials.")
        failure = {"status": "MULTIBURST_STACK_FAILED", "scientific_readiness": "NOT_VALIDATED",
                   "error": error, "output_dir": str(resolved_output), "partial_output_preserved": True,
                       "error_type": type(exc).__name__,
                   "plan_hash": plan.get("manifest_hash"), "stack_index": stack_index,
                   "actual_output_bytes": actual_bytes,
                   "transfer_response_body_budget": downloader.response_budget.receipt()}
        atomic_json(resolved_report, failure)
        if isinstance(exc, MultiBurstExecutionError):
            raise
        if isinstance(exc, MultiBurstPlanError):
            raise MultiBurstExecutionError(str(exc)) from None
        raise MultiBurstExecutionError(error) from None
    finally:
        if own_downloader:
            downloader.close()


def checkpoint_local_multiburst_pair(
    plan: dict[str, Any], stack_index: int, reference_epoch_index: int,
    secondary_epoch_index: int, output_dir: Path, *, keep_files: bool = False,
    settings: DownloadSettings | None = None,
) -> dict[str, Any]:
    """Explicit offline registration of an existing pair; never invoke upstream.

    Existing SAFE contents are read only. A new checkpoint is published only
    after both epochs pass structural checks and a stable two-pass inventory.
    """
    settings = settings or DownloadSettings()
    if output_dir.is_symlink() or is_junction(output_dir) or not output_dir.is_dir():
        raise MultiBurstExecutionError("Local pair root is missing or linked")
    root = output_dir.resolve()
    target = root / "completed-stack.json"
    if target.exists() or target.is_symlink():
        raise MultiBurstExecutionError("Checkpoint already exists; existing evidence is preserved")
    deadline = time.monotonic() + settings.deadline_s
    pair = prepare_multiburst_pair_request(plan, stack_index, reference_epoch_index,
        secondary_epoch_index, root)
    if _tree_bytes(root) > settings.max_unpacked_bytes:
        raise MultiBurstExecutionError("Local pair exceeds max_unpacked_bytes")
    if shutil.disk_usage(root).free < settings.reserve_free_bytes:
        raise MultiBurstExecutionError("Disk reserve would be breached")
    pair_epochs = {}
    safes = []
    for name, request in (("reference", pair.reference), ("secondary", pair.secondary)):
        directory = root / name
        if directory.is_symlink() or is_junction(directory):
            raise MultiBurstExecutionError("Linked epoch directory is refused")
        candidates = list(directory.glob("*.SAFE"))
        if len(candidates) != 1:
            raise MultiBurstExecutionError("Each local epoch must contain exactly one direct SAFE")
        safe = candidates[0]
        inventory = _safe_inventory(safe, deadline)
        validate_multiburst_safe(safe, _scenes_for_request(plan, request), settings=settings)
        pair_epochs[str(request.epoch_index)] = {
            "safe_name": safe.name, "epoch_directory": name, "sha256": inventory,
            "assets": [], "origin": "EXPLICIT_LOCAL_PAIR_REGISTRATION",
            "runtime_manifest": None,
            "validation_status": "STRUCTURALLY_VALIDATED"}
        safes.append(safe)
    validate_multiburst_pair(safes[0], safes[1], _scenes_for_request(plan, pair.reference),
        _scenes_for_request(plan, pair.secondary), settings=settings)
    for name, safe, request in zip(("reference", "secondary"), safes,
                                   (pair.reference, pair.secondary)):
        if _safe_inventory(safe, deadline) != pair_epochs[str(request.epoch_index)]["sha256"]:
            raise MultiBurstExecutionError("SAFE changed during local registration")
    if time.monotonic() >= deadline:
        raise MultiBurstExecutionError("Local registration exceeded deadline")
    checkpoint = {"schema_version": "asf-stack-checkpoint/3",
        "identity": canonical_hash({"plan": plan, "stack": stack_index,
            "epochs": [pair.reference.epoch_index, pair.secondary.epoch_index],
            "keep_files": keep_files,
            "aoi_sample_support_contract": "selected-epochs-common-swath-footprint-complex-read/1",
            "aoi_sample_spacing_m": 20}),
        "epochs": pair_epochs, "origin": "EXPLICIT_OFFLINE_LOCAL_REGISTRATION"}
    atomic_json(target, checkpoint)
    return {"status": "LOCAL_PAIR_CHECKPOINTED", "checkpoint_path": str(target),
        "epoch_file_counts": {name: len(pair_epochs[str(request.epoch_index)]["sha256"])
            for name, request in (("reference", pair.reference), ("secondary", pair.secondary))},
        "scientific_readiness": "NOT_VALIDATED", "downloads": 0}
