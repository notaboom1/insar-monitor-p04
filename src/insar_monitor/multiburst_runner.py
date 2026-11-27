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
import re
import uuid
from pathlib import Path
from typing import Any

from .download_config import DownloadSettings
from .multiburst import MultiBurstPlanError, prepare_multiburst_pair_request
from .provenance import atomic_json
from .planning import canonical_hash
from .safe_validation import validate_multiburst_pair, validate_multiburst_safe


class MultiBurstExecutionError(RuntimeError):
    """A bounded acquisition or structural validation failed."""


def _safe_inventory(root: Path, deadline: float) -> dict[str, str]:
    """Stream hashes; reject linked files and keep verification time bounded."""
    inventory = {}
    if root.is_symlink() or root.is_junction() or not root.is_dir():
        raise MultiBurstExecutionError("Cached SAFE is missing or linked")
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or path.is_junction():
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


def _tree_bytes(root: Path) -> int:
    total = 0
    for path in root.rglob("*"):
        if path.is_symlink() or path.is_junction():
            raise MultiBurstExecutionError("Symlink appeared in acquisition output; stopping safely")
        if path.is_file():
            total += path.stat().st_size
    return total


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
                    deadline: float) -> dict[str, Any]:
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
            stdout=stdout, stderr=stderr, **creation,
        )
        tree = _ProcessTree(process)
        if os.name == "nt":
            gate.write_text("assigned", encoding="ascii")
        try:
            while True:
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
    plan: dict[str, Any],
    stack_index: int,
    reference_epoch_index: int,
    secondary_epoch_index: int,
    output_dir: Path,
    report_path: Path,
    *,
    executable: str = "burst2safe",
    keep_files: bool = False,
    resume: bool = False,
    offline: bool = False,
    retry_partial: bool = False,
    settings: DownloadSettings | None = None,
) -> dict[str, Any]:
    """Download/assemble one explicitly selected pair, then validate both SAFEs.

    Optionally preserve burst2safe's selected input TIFF/XML for audit.
    The output directory must be new unless explicit resume verifies a checkpoint.
    Resume reuses complete SAFE epochs, never partially downloaded files.
    The subprocess has no shell, no inherited
    stdin, and no retained console output. Total runtime and output size are
    bounded by local DownloadSettings; partial products are preserved on failure.
    """
    settings = settings or DownloadSettings()
    if offline and not resume:
        raise MultiBurstExecutionError("Offline reuse requires --resume")
    if retry_partial and (not resume or offline):
        raise MultiBurstExecutionError("Partial retry requires --resume and cannot be offline")
    if not isinstance(output_dir, Path) or not isinstance(report_path, Path):
        raise MultiBurstExecutionError("Output and report paths must be Path values")
    if output_dir.is_symlink() or output_dir.is_junction():
        raise MultiBurstExecutionError("Linked output directory is refused")
    if output_dir.exists() and not resume:
        raise MultiBurstExecutionError("Output directory already exists; choose a new path")
    if report_path.exists() or report_path.is_symlink():
        raise MultiBurstExecutionError("Report path already exists; choose a new path")
    resolved_output = output_dir.expanduser().resolve()
    resolved_report = report_path.expanduser().resolve()
    try:
        resolved_report.relative_to(resolved_output)
    except ValueError:
        pass
    else:
        raise MultiBurstExecutionError("Report must be outside the acquisition output directory")

    pair = prepare_multiburst_pair_request(
        plan, stack_index, reference_epoch_index, secondary_epoch_index, resolved_output,
        executable=executable,
    )
    estimated_bytes = pair.reference.catalogued_burst_bytes + pair.secondary.catalogued_burst_bytes
    if estimated_bytes > settings.max_transfer_bytes:
        raise MultiBurstExecutionError("Catalogue size estimate exceeds max_transfer_bytes")
    resolved_output.parent.mkdir(parents=True, exist_ok=True)
    if resume and not resolved_output.is_dir():
        raise MultiBurstExecutionError("Resume output directory is missing")
    resolved_output.mkdir(parents=False, exist_ok=resume)
    started = time.monotonic()
    deadline = started + settings.deadline_s
    checkpoint_path = resolved_output / "completed-epochs.json"
    identity = canonical_hash({"plan": plan, "stack": stack_index,
        "reference": reference_epoch_index, "secondary": secondary_epoch_index,
        "keep_files": keep_files})
    checkpoint = {"identity": identity, "epochs": {}}
    if resume:
        if checkpoint_path.is_symlink() or not checkpoint_path.is_file():
            raise MultiBurstExecutionError("Resume requires a completed-epoch checkpoint")
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if checkpoint.get("identity") != identity:
            raise MultiBurstExecutionError("Resume checkpoint does not match selected plan and options")
        if not isinstance(checkpoint.get("epochs"), dict) or set(checkpoint["epochs"]) - {"reference", "secondary"}:
            raise MultiBurstExecutionError("Invalid checkpoint epoch schema")
    else:
        # Bind an interrupted first epoch to its plan before starting upstream.
        atomic_json(checkpoint_path, checkpoint)
    commands: list[dict[str, Any]] = []
    try:
        # Verify every cached epoch and every missing-epoch condition before
        # allowing any upstream execution, irrespective of epoch order.
        verified = {}
        epoch_directories = {}
        missing_bytes = 0
        for name, request in (("reference", pair.reference), ("secondary", pair.secondary)):
            epoch_dir = resolved_output / name
            if epoch_dir.is_symlink() or epoch_dir.is_junction():
                raise MultiBurstExecutionError("Linked epoch directory is refused")
            cached = checkpoint["epochs"].get(name)
            if cached is not None:
                if not isinstance(cached, dict) or not isinstance(cached.get("safe_name"), str) or not isinstance(cached.get("sha256"), dict):
                    raise MultiBurstExecutionError("Invalid checkpoint SAFE schema")
                directory_name = cached.get("epoch_directory", name)
                if not isinstance(directory_name, str) or not re.fullmatch(re.escape(name) + r"(?:-attempt-[0-9a-f]{32})?", directory_name):
                    raise MultiBurstExecutionError("Invalid checkpoint epoch directory")
                epoch_dir = resolved_output / directory_name
                if epoch_dir.is_symlink() or epoch_dir.is_junction():
                    raise MultiBurstExecutionError("Linked epoch directory is refused")
                safe_path = epoch_dir / cached["safe_name"]
                if safe_path.parent != epoch_dir or not safe_path.name.endswith(".SAFE") or safe_path.is_junction():
                    raise MultiBurstExecutionError("Invalid checkpoint SAFE path")
                if _tree_bytes(resolved_output) > settings.max_unpacked_bytes:
                    raise MultiBurstExecutionError("Cached output exceeds max_unpacked_bytes")
                if shutil.disk_usage(resolved_output).free < settings.reserve_free_bytes:
                    raise MultiBurstExecutionError("Disk reserve would be breached")
                if _safe_inventory(safe_path, deadline) != cached["sha256"]:
                    raise MultiBurstExecutionError("Cached SAFE integrity mismatch; no download was started")
                validate_multiburst_safe(safe_path, _scenes_for_request(plan, request), settings=settings)
                verified[name] = safe_path
            else:
                if epoch_dir.exists():
                    if not retry_partial:
                        raise MultiBurstExecutionError("Uncheckpointed partial epoch is retained; use a fresh output directory or explicit partial retry")
                    # Preserve every byte of the failed attempt. Upstream gets
                    # an empty directory, so existence-based reuse is impossible.
                    epoch_dir = resolved_output / (name + "-attempt-" + uuid.uuid4().hex)
                if offline:
                    raise MultiBurstExecutionError("Offline cache is incomplete; no download was started")
                missing_bytes += request.catalogued_burst_bytes
            epoch_directories[name] = epoch_dir
        if _tree_bytes(resolved_output) > settings.max_unpacked_bytes:
            raise MultiBurstExecutionError("Retained output exceeds max_unpacked_bytes")
        if shutil.disk_usage(resolved_output).free < missing_bytes + settings.reserve_free_bytes:
            raise MultiBurstExecutionError("Insufficient free disk for missing epochs plus configured reserve")
        for name, request in (("reference", pair.reference), ("secondary", pair.secondary)):
            epoch_dir = epoch_directories[name]
            if name in verified:
                commands.append({"epoch": name, "granule_count": len(request.granule_ids),
                    "safe_path": str(verified[name]), "cache_hit": True})
                continue
            resolved_executable = shutil.which(executable)
            if resolved_executable is None:
                raise MultiBurstExecutionError("burst2safe executable was not found")
            epoch_dir.mkdir()
            argv = [resolved_executable]
            if keep_files:
                argv.append("--keep-files")
            argv.extend(["--output-dir", str(epoch_dir), *request.granule_ids])
            metrics = _run_burst2safe(argv, resolved_output, settings, deadline)
            safe_dirs = [p for p in epoch_dir.rglob("*.SAFE") if p.is_dir() and not p.is_symlink()]
            if len(safe_dirs) != 1:
                raise MultiBurstExecutionError(
                    f"burst2safe {name} epoch did not produce exactly one SAFE; output is retained"
                )
            validate_multiburst_safe(safe_dirs[0], _scenes_for_request(plan, request), settings=settings)
            checkpoint["epochs"][name] = {"safe_name": safe_dirs[0].name,
                "epoch_directory": epoch_dir.name,
                "sha256": _safe_inventory(safe_dirs[0], deadline)}
            atomic_json(checkpoint_path, checkpoint)
            commands.append({
                "epoch": name,
                "granule_count": len(request.granule_ids),
                "safe_path": str(safe_dirs[0]),
                "cache_hit": False,
                "epoch_directory": epoch_dir.name,
                **metrics,
            })

        report = validate_multiburst_pair(
            Path(commands[0]["safe_path"]), Path(commands[1]["safe_path"]),
            _scenes_for_request(plan, pair.reference), _scenes_for_request(plan, pair.secondary),
            settings=settings,
        )
        report.update({
            "acquisition_status": "MULTIBURST_PAIR_RECEIVED_AND_STRUCTURALLY_VALIDATED",
            "provider": "ASF",
            "estimated_catalogued_bytes": estimated_bytes,
            "actual_output_bytes": _tree_bytes(resolved_output),
            "intermediate_burst_files_retained": bool(keep_files),
            "commands": commands,
            "limitations": list(report.get("limitations", [])) + [
                "New epochs use upstream burst2safe with local credentials; completed cache hits use local SAFE files and do not invoke upstream.",
                "Cache reuse verifies completed SAFE files only; explicit partial retry uses a fresh epoch directory and retains failed attempts. Actual upstream HTTP bytes are not metered.",
                "Structural validation does not prove parent-SLC sample equality, spatial continuity, AOI valid-sample coverage or InSAR readiness.",
            ],
        })
        if report["actual_output_bytes"] > settings.max_unpacked_bytes:
            raise MultiBurstExecutionError("Completed pair exceeds max_unpacked_bytes; output was retained")
        if time.monotonic() >= deadline or shutil.disk_usage(resolved_output).free < settings.reserve_free_bytes:
            raise MultiBurstExecutionError("Pair validation exceeded deadline or disk reserve")
        atomic_json(resolved_report, report)
        return report
    except Exception as exc:
        try:
            actual_bytes = _tree_bytes(resolved_output)
        except Exception:
            actual_bytes = None
        failure = {
            "acquisition_status": "MULTIBURST_PAIR_FAILED",
            "scientific_readiness": "NOT_VALIDATED",
            "error": str(exc) if isinstance(exc, (MultiBurstExecutionError, MultiBurstPlanError)) else "Acquisition or SAFE validation failed; inspect local output without sharing credentials.",
            "output_dir": str(resolved_output),
            "partial_output_preserved": True,
            "estimated_catalogued_bytes": estimated_bytes,
            "actual_output_bytes": actual_bytes,
        }
        atomic_json(resolved_report, failure)
        if isinstance(exc, MultiBurstExecutionError):
            raise
        if isinstance(exc, MultiBurstPlanError):
            raise MultiBurstExecutionError(str(exc)) from None
        raise MultiBurstExecutionError(failure["error"]) from None


def _scenes_for_request(plan: dict[str, Any], request) -> list:
    from .models import Scene
    products = {item.get("granule_id"): Scene.model_validate(item) for item in plan["burst_products"]}
    return [products[granule_id] for granule_id in request.granule_ids]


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
    if output_dir.is_symlink() or output_dir.is_junction() or not output_dir.is_dir():
        raise MultiBurstExecutionError("Local pair root is missing or linked")
    root = output_dir.resolve()
    target = root / "completed-epochs.json"
    if target.exists() or target.is_symlink():
        raise MultiBurstExecutionError("Checkpoint already exists; existing evidence is preserved")
    deadline = time.monotonic() + settings.deadline_s
    pair = prepare_multiburst_pair_request(plan, stack_index, reference_epoch_index,
        secondary_epoch_index, root)
    if _tree_bytes(root) > settings.max_unpacked_bytes:
        raise MultiBurstExecutionError("Local pair exceeds max_unpacked_bytes")
    if shutil.disk_usage(root).free < settings.reserve_free_bytes:
        raise MultiBurstExecutionError("Disk reserve would be breached")
    epochs = {}
    safes = []
    for name, request in (("reference", pair.reference), ("secondary", pair.secondary)):
        directory = root / name
        if directory.is_symlink() or directory.is_junction():
            raise MultiBurstExecutionError("Linked epoch directory is refused")
        candidates = list(directory.glob("*.SAFE"))
        if len(candidates) != 1:
            raise MultiBurstExecutionError("Each local epoch must contain exactly one direct SAFE")
        safe = candidates[0]
        inventory = _safe_inventory(safe, deadline)
        validate_multiburst_safe(safe, _scenes_for_request(plan, request), settings=settings)
        epochs[name] = {"safe_name": safe.name, "sha256": inventory}
        safes.append(safe)
    validate_multiburst_pair(safes[0], safes[1], _scenes_for_request(plan, pair.reference),
        _scenes_for_request(plan, pair.secondary), settings=settings)
    for name, safe in zip(("reference", "secondary"), safes):
        if _safe_inventory(safe, deadline) != epochs[name]["sha256"]:
            raise MultiBurstExecutionError("SAFE changed during local registration")
    if time.monotonic() >= deadline:
        raise MultiBurstExecutionError("Local registration exceeded deadline")
    checkpoint = {"identity": canonical_hash({"plan": plan, "stack": stack_index,
        "reference": reference_epoch_index, "secondary": secondary_epoch_index,
        "keep_files": keep_files}), "epochs": epochs,
        "origin": "EXPLICIT_OFFLINE_LOCAL_REGISTRATION"}
    atomic_json(target, checkpoint)
    return {"status": "LOCAL_PAIR_CHECKPOINTED", "checkpoint_path": str(target),
        "epoch_file_counts": {name: len(value["sha256"]) for name, value in epochs.items()},
        "scientific_readiness": "NOT_VALIDATED", "downloads": 0}
