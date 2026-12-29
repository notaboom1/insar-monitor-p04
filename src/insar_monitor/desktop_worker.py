"""Isolated desktop worker; no HTTP and no shell commands inside computation."""
from __future__ import annotations

import argparse
import hashlib
import math
import os
from pathlib import Path
import re
import sys
import threading
import time
import traceback

from .desktop_jobs import FileLease, atomic_json, read_json, utc_now
from .desktop_progress import DesktopProgress
from .path_safety import is_junction


def _wait_for_parent_pipe(finished):
    """Wait for EOF without holding Windows' CRT stdin lock during DLL imports."""
    fd = sys.stdin.fileno()
    if os.name != "nt":
        while not finished.is_set() and os.read(fd, 1):
            pass
        return

    import ctypes
    from ctypes import wintypes
    import msvcrt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    peek = kernel.PeekNamedPipe
    peek.argtypes = (wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                     wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPDWORD)
    peek.restype = wintypes.BOOL
    handle = wintypes.HANDLE(msvcrt.get_osfhandle(fd))
    available = wintypes.DWORD()
    while not finished.is_set():
        if not peek(handle, None, 0, None, ctypes.byref(available), None):
            error = ctypes.get_last_error()
            if error in (109, 232, 233):  # Broken/disconnected pipe
                return
            raise ctypes.WinError(error)
        if available.value:
            if not os.read(fd, min(available.value, 4096)):
                return
        else:
            finished.wait(0.1)


def _archive_options(directory, record, specification, cancelled, *, verify_source=None):
    from isce2_s1.archive_safe_reader import ArchiveMember, ArchiveOptions, check_cache_space
    from isce2_s1.runtime import sha256_file

    if not any(item["safe"].lower().endswith(".zip") for item in specification.get("acquisitions", [])):
        return ArchiveOptions(cancelled=cancelled)
    path = directory / "preflight.json"
    if sha256_file(path, cancelled=cancelled) != record["preflight_sha256"]:
        raise ValueError("SAFE archive preflight changed")
    plan = read_json(path, limit=32 * 1024**2)
    project = plan.get("safe_cache_project")
    pending = {item["safe"] for item in specification["acquisitions"] if item["safe"].lower().endswith(".zip")}
    members = []
    for item in plan.get("safe_archives", []):
        member = ArchiveMember.restore(item["source"])
        members.append(member)
        pending.remove(str(member.archive.path))
        expected = item.get("expected_sha256")
        if expected and (verify_source or sha256_file)(member.archive.path, cancelled=cancelled) != expected:
            raise ValueError("ASF SAFE ZIP checksum changed")
        member.archive.check()
    if pending:
        raise ValueError("Missing SAFE archive source in preflight")
    options = ArchiveOptions(mode="auto" if project else "stream",
                             project=Path(project) if project else None, cancelled=cancelled,
                             expected_identities=tuple((m.archive.path, m.archive.identity) for m in members))
    check_cache_space(members, options)
    return options


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-directory", type=Path, required=True)
    parser.add_argument("--launch-token", required=True)
    parser.add_argument("--orphan-grace-seconds", type=float, default=10)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    if (not re.fullmatch(r"[0-9a-f]{32}", args.launch_token)
            or not math.isfinite(args.orphan_grace_seconds) or args.orphan_grace_seconds <= 0):
        parser.error("invalid worker handshake/deadline")
    directory = args.job_directory.resolve(strict=True)
    last_write = [0.0]
    tracker = None
    attempt_identity = {}
    parent_lost, finished = threading.Event(), threading.Event()
    lease = FileLease(directory / "worker.lock")
    try:
        lease.acquire()
    except (OSError, ValueError, RuntimeError):
        # A duplicate invocation must not write into the active owner's job.
        traceback.print_exc()
        return 1

    def watch_parent():
        try:
            _wait_for_parent_pipe(finished)
        except OSError:
            pass
        if finished.is_set():
            return
        parent_lost.set()
        try:
            with (directory / "cancel.request").open("xb"):
                pass
        except FileExistsError:
            pass
        try:
            atomic_json(directory / "owner_lost.json", {"code": "PARENT_LOST", "updated_utc": utc_now()})
        except OSError:
            pass
        if not finished.wait(args.orphan_grace_seconds):
            # A dead desktop cannot keep supervising an unresponsive native
            # operation. Exit this worker only; OS file leases then release.
            os._exit(130)

    def cancelled():
        return parent_lost.is_set() or (directory / "cancel.request").exists()

    last_transfer_update = [0.0]

    def transfer_progress(done, total):
        now = time.monotonic()
        if done == 0 or done == total or now - last_transfer_update[0] >= 0.5:
            if cancelled():
                raise InterruptedError("Завантаження скасовано")
            last_transfer_update[0] = now
            progress({"stage": "ASF_TRANSFER_BYTES", "workflow_step": "transfer",
                      "completed_bytes": done, "total_bytes": total})

    def progress(event):
        if not isinstance(event, dict):
            raise ValueError("Progress event must be a JSON object")
        now = time.monotonic()
        workflow = tracker.update(event) if tracker is not None else None
        if now-last_write[0] >= 0.1 or event.get("stage") not in ("INVERTING", "INITIAL_DEM", "roi_plan", "reference_tile", "resampling"):
            snapshot = {**event, **attempt_identity, "workflow": workflow, "updated_utc": utc_now()}
            if attempt_identity:
                attempt_dir = directory / "attempts" / f"{attempt_identity['attempt']:04d}"
                atomic_json(attempt_dir / "progress.json", snapshot)
            atomic_json(directory / "progress.json", snapshot)
            last_write[0] = now
    try:
        record = read_json(directory / "job.json")
        attempt_identity.update(job_id=record["id"], attempt=record["attempt"])
        if record.get("launch_token") != args.launch_token or record.get("state") not in ("RUNNING", "CANCELLING"):
            raise ValueError("Worker does not match its queue launch record")
        atomic_json(directory / "worker.json", {"pid": os.getpid(), "parent_pid": os.getppid(),
            "state": "READY", "launch_token": args.launch_token, "created_utc": utc_now()})
        handshake = bytearray()
        while len(handshake) < 128:
            part = os.read(sys.stdin.fileno(), 1)
            if not part or part == b"\n":
                break
            handshake.extend(part)
        if bytes(handshake) != args.launch_token.encode("ascii"):
            raise RuntimeError("Parent disappeared before granting the worker lease")
        print("Worker handshake accepted", flush=True)
        if cancelled():
            raise InterruptedError("Processing cancelled before launch")
        specification = read_json(directory / "request.json")
        tracker = DesktopProgress(specification)
        progress({"stage": "WORKFLOW_STEP", "workflow_step": "prepare"})
        kind = specification["kind"]
        from .asf_storage import job_output
        asf_output = job_output(directory, record)
        if kind == "asf_stack":
            if (specification.get("schema_version") != "insar-desktop-asf-stack-job/1"
                    or specification.get("confirm_download") is not True
                    or type(specification.get("keep_files")) is not bool):
                raise ValueError("Desktop ASF stack request is invalid or lacks download confirmation")
            from .download_config import DownloadSettings
            from .multiburst import prepare_multiburst_stack_request
            from .multiburst_runner import assemble_multiburst_stack, asf_runtime_status
            settings = DownloadSettings.model_validate(specification.get("settings"))
            output_root = asf_output
            stack_output = output_root / "asf-stack"
            report_path = output_root / "asf-stack-report.json"
            prepared = prepare_multiburst_stack_request(
                specification["plan"], specification["stack_index"], stack_output)
            if prepared.catalogued_burst_bytes > settings.max_transfer_bytes:
                raise ValueError("Catalogue size estimate exceeds the configured ASF transfer limit")
            runtime = asf_runtime_status()
            if not runtime.get("available"):
                raise RuntimeError("The private ASF runtime is unavailable; no data request was started")
            output_root.mkdir(mode=0o700, parents=True, exist_ok=True)
            if args.resume and report_path.exists():
                if report_path.is_symlink() or is_junction(report_path) or not report_path.is_file():
                    raise ValueError("Previous ASF stack report is linked or invalid")
                previous = read_json(report_path, limit=32 * 1024**2)
                if (previous.get("plan_hash") != specification["plan"].get("manifest_hash")
                        or previous.get("stack_index") != specification["stack_index"]
                        or previous.get("status") not in {
                            "MULTIBURST_STACK_FAILED", "MULTIBURST_STACK_ASSEMBLED_STRUCTURALLY_VALIDATED"}):
                    raise ValueError("Previous ASF report does not match this stack request")
                attempt_directory = directory / "attempts" / f"{record.get('attempt', 0):04d}"
                attempt_directory.mkdir(mode=0o700, exist_ok=True)
                archived_report = attempt_directory / "previous-asf-stack-report.json"
                if archived_report.exists() or archived_report.is_symlink():
                    raise ValueError("Previous ASF report archive path already exists")
                os.replace(report_path, archived_report)
            progress({"stage": "ASF_STACK_READY", "fraction": 0.05,
                      "epoch_count": len(prepared.epochs), "network_started": False})
            threading.Thread(target=watch_parent, name="desktop-parent-watch", daemon=True).start()
            if cancelled():
                raise InterruptedError("ASF stack cancelled before the first request")
            progress({"stage": "ASF_ASSET_TRANSFER_AND_OFFLINE_SAFE_ASSEMBLY",
                      "workflow_step": "transfer", "fraction": None, "epoch_count": len(prepared.epochs)})
            report = assemble_multiburst_stack(
                specification["plan"], specification["stack_index"], stack_output, report_path,
                confirm_download=True, resume=args.resume, retry_partial=args.resume,
                keep_files=specification["keep_files"], settings=settings, cancelled=cancelled)
            if cancelled():
                raise InterruptedError("ASF stack cancelled before completion publication")
            progress({"stage": "WORKFLOW_STEP", "workflow_step": "publish"})
            descriptor = {"filename": report_path.name,
                "report_sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
                "status": report["status"], "epoch_count": report["epoch_count"]}
            result = {"schema_version": "insar-native-job-result/1", "state": "COMPLETED",
                "kind": "asf_stack", "scientific_readiness": "NOT_VALIDATED",
                "scientific_acceptance": False, "products": [], "asf_stack_report": descriptor}
            atomic_json(output_root / "job.json", result)
            atomic_json(directory / "result.json", result)
            print(f"ASF stack report {descriptor['report_sha256']} persisted; scientific readiness NOT_VALIDATED",
                  flush=True)
            return 0
        if kind == "asf_safe":
            from .asf_cart import SafeArchiveSettings, download_safe, safe_url
            parent = specification.get("parent_slc_id")
            if (specification.get("schema_version") != "insar-desktop-asf-safe-job/1"
                    or specification.get("confirm_download") is not True
                    or specification.get("source_url") != safe_url(parent)):
                raise ValueError("Invalid confirmed ASF SAFE request")
            settings = SafeArchiveSettings.model_validate(specification.get("settings"))
            output_root = asf_output
            output_root.mkdir(mode=0o700, parents=True, exist_ok=True)
            threading.Thread(target=watch_parent, name="desktop-parent-watch", daemon=True).start()
            if cancelled():
                raise InterruptedError("SAFE download cancelled before transfer")
            progress({"stage": "ASF_SAFE_DOWNLOAD", "workflow_step": "transfer", "fraction": None})
            report = download_safe(parent, output_root / "safe-download", settings, cancelled, transfer_progress)
            if cancelled():
                raise InterruptedError("SAFE download cancelled before publication")
            report_path = output_root / "asf-safe-report.json"
            atomic_json(report_path, report)
            descriptor = {"filename": report_path.name, "report_sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
                          "parent_slc_id": parent, "status": report["status"]}
            result = {"schema_version": "insar-native-job-result/1", "state": "COMPLETED",
                      "kind": "asf_safe", "scientific_readiness": "NOT_VALIDATED",
                      "scientific_acceptance": False, "products": [], "asf_safe_report": descriptor}
            atomic_json(output_root / "job.json", result)
            atomic_json(directory / "result.json", result)
            return 0
        if kind == "asf_burst":
            if (specification.get("schema_version") != "insar-desktop-asf-burst-job/1"
                    or specification.get("confirm_download") is not True
                    or any(type(specification.get(key)) is not int or specification[key] < 0
                           for key in ("stack_index", "epoch_index", "burst_index"))):
                raise ValueError("Desktop ASF burst request is invalid or lacks download confirmation")
            from .download_config import DownloadSettings
            from .ingestion import download_burst
            from .safe_validation import require_io_dependencies
            settings = DownloadSettings.model_validate(specification.get("settings"))
            require_io_dependencies()
            output_root = asf_output
            output_root.mkdir(mode=0o700, parents=True, exist_ok=True)
            report_path = output_root / "asf-burst-report.json"
            progress({"stage": "ASF_SINGLE_BURST_READY", "fraction": 0.05,
                      "scope": "ONE_BURST_ONLY_NOT_COMPLETE_EPOCH_OR_STACK", "network_started": False})
            threading.Thread(target=watch_parent, name="desktop-parent-watch", daemon=True).start()
            if cancelled():
                raise InterruptedError("ASF burst download cancelled before the first request")
            progress({"stage": "ASF_SINGLE_BURST_DOWNLOAD_AND_SAFE_VALIDATION", "fraction": None,
                      "workflow_step": "transfer",
                      "scope": "ONE_BURST_ONLY_NOT_COMPLETE_EPOCH_OR_STACK"})
            from .transfer import BurstDownloader
            downloader = BurstDownloader(settings, progress=transfer_progress, cancelled=cancelled)
            try:
                report = download_burst(
                    specification["plan"], specification["stack_index"], specification["epoch_index"],
                    specification["burst_index"], output_root / "burst-download", settings=settings, downloader=downloader)
            finally:
                downloader.close()
            if cancelled():
                raise InterruptedError("ASF burst download cancelled before completion publication")
            progress({"stage": "WORKFLOW_STEP", "workflow_step": "publish"})
            atomic_json(report_path, report)
            descriptor = {"filename": report_path.name,
                "report_sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
                "status": report["status"], "granule_id": report["granule_id"],
                "scope": report["scope"]}
            result = {"schema_version": "insar-native-job-result/1", "state": "COMPLETED",
                "kind": "asf_burst", "scientific_readiness": "NOT_VALIDATED",
                "scientific_acceptance": False, "products": [], "asf_burst_report": descriptor}
            atomic_json(output_root / "job.json", result)
            atomic_json(directory / "result.json", result)
            print(f"ASF one-burst report {descriptor['report_sha256']} persisted; not an InSAR product",
                  flush=True)
            return 0
        if kind == "asf_unpack":
            from .project_sar_inputs import parent_info, unpack_archive, owned_path
            parent = specification.get("parent_slc_id")
            parent_info(parent)
            source_id = specification.get("source_job_id")
            if (specification.get("schema_version") != "insar-desktop-asf-unpack/1"
                    or not isinstance(source_id, str) or not re.fullmatch(r"[0-9a-f]{32}", source_id)
                    or not re.fullmatch(r"[0-9a-f]{64}", specification.get("archive_sha256", ""))):
                raise ValueError("Invalid local SAFE unpack request")
            source_record = read_json(directory.parent / source_id / "job.json")
            source = job_output(directory.parent / source_id, source_record)
            if specification.get("source_output_directory", str(source)) != str(source):
                raise ValueError("SAFE source output changed")
            archive = owned_path(source, source / "safe-download" / (parent + ".zip"), ".ZIP")
            output = asf_output
            output.mkdir(mode=0o700, parents=True, exist_ok=True)
            threading.Thread(target=watch_parent, name="desktop-parent-watch", daemon=True).start()
            progress({"stage": "ASF_SAFE_UNPACK", "workflow_step": "transfer", "fraction": None})
            report = unpack_archive(archive, parent, specification["archive_sha256"], output, cancelled, progress)
            if cancelled():
                raise InterruptedError("SAFE preparation cancelled")
            progress({"stage": "WORKFLOW_STEP", "workflow_step": "publish"})
            report_path = output / "asf-unpack-report.json"
            atomic_json(report_path, report)
            descriptor = {"filename": report_path.name, "report_sha256": hashlib.sha256(report_path.read_bytes()).hexdigest()}
            result = {"schema_version": "insar-native-job-result/1", "state": "COMPLETED", "kind": "asf_unpack",
                "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False, "products": [],
                "asf_unpack_report": descriptor}
            atomic_json(output / "job.json", result)
            atomic_json(directory / "result.json", result)
            return 0
        if record.get("iw_scene"):
            from .desktop_joint import run_joint
            from .desktop_jobs import sha256_file
            if (kind not in ("scene_ps", "scene_sbas") or record["kind"] != kind
                    or sha256_file(directory / "request.json") != record["request_sha256"]
                    or specification["project_id"] != record.get("project_id")):
                raise ValueError("AOI scene request changed")
            threading.Thread(target=watch_parent, name="desktop-parent-watch", daemon=True).start()
            result = run_joint(directory, specification, progress, cancelled)
            if cancelled():
                raise InterruptedError("Cancelled before publication")
            atomic_json(directory / "result.json", result)
            return 0
        if kind in ("initial_dem", "iw_ties"):
            from .initial_dem import build_dem
            from .desktop_multi_iw import run_ties
            from .desktop_jobs import sha256_file
            if sha256_file(directory / "request.json") != record["request_sha256"] or kind != record["kind"]:
                raise ValueError("AOI request changed")
            (directory / "output").mkdir(exist_ok=True)
            threading.Thread(target=watch_parent, name="desktop-parent-watch", daemon=True).start()
            if kind == "initial_dem":
                progress({"stage": "INITIAL_DEM", "workflow_step": "build_dem"})
                report = build_dem(specification, progress, cancelled)
            else:
                progress({"stage": "IW_TIES", "workflow_step": "scene"})
                report = run_ties(directory, specification, progress, cancelled)
            if cancelled():
                raise InterruptedError("Cancelled before publication")
            progress({"stage": "WORKFLOW_STEP", "workflow_step": "publish"})
            result = {"schema_version": "insar-native-job-result/1", "state": "COMPLETED",
                      "kind": kind, "scientific_readiness": "NOT_VALIDATED",
                      "scientific_acceptance": False, "products": [], "report": report}
            atomic_json(directory / "output" / "job.json", result)
            atomic_json(directory / "result.json", result)
            return 0
        if kind == "ps_dem":
            from .desktop_dem import run_dem
            # Load numerical extensions before the Windows stdin watchdog.
            import rasterio as _rasterio
            import scipy as _scipy
            from sarvex_ps_dem import build_dem_from_ps as _build_dem
            threading.Thread(target=watch_parent, name="desktop-parent-watch", daemon=True).start()
            progress({"stage": "PS_DEM", "workflow_step": "build_dem"})
            descriptor = run_dem(directory, specification, progress, cancelled)
            if cancelled():
                raise InterruptedError("DEM cancelled before publication")
            progress({"stage": "WORKFLOW_STEP", "workflow_step": "publish"})
            result = {"schema_version": "insar-native-job-result/1", "state": "COMPLETED",
                "kind": "ps_dem", "scientific_readiness": "NOT_VALIDATED",
                "scientific_acceptance": False, "products": [], "dem_report": descriptor}
            atomic_json(directory / "output" / "job.json", result)
            atomic_json(directory / "result.json", result)
            print("PS DEM report persisted", flush=True)
            return 0
        if kind == "comparison":
            print("Building hash-bound product descriptors", flush=True)
            # Complete scientific C-extension imports before starting the raw
            # stdin watchdog, matching the native pipeline's Windows startup
            # ordering. Numerical comparison itself remains in this worker.
            import h5py as _h5py
            import numpy as _numpy
            from scipy.linalg import solve_triangular as _solve_triangular
            from scipy.sparse.csgraph import dijkstra as _dijkstra
            from scipy.sparse.linalg import lsmr as _lsmr, splu as _splu
            from psinsar.io import read_result as _read_ps_result
            from psinsar.validation import compare_results as _compare_ps_results
            from .processing.native_sbas_workflow import verify_native_sbas_output as _verify_sbas
            progress({"stage": "WORKFLOW_STEP", "workflow_step": "compare"})
            from .desktop_comparison import run_desktop_comparison
            threading.Thread(target=watch_parent, name="desktop-parent-watch", daemon=True).start()
            if cancelled():
                raise InterruptedError("Comparison cancelled before launch")
            comparison = run_desktop_comparison(directory, specification)
            if cancelled():
                raise InterruptedError("Comparison cancelled before report publication")
            progress({"stage": "WORKFLOW_STEP", "workflow_step": "publish"})
            result = {"schema_version": "insar-native-job-result/1", "state": "COMPLETED",
                "kind": "comparison", "scientific_readiness": "NOT_VALIDATED",
                "scientific_acceptance": False, "products": [], "comparison_report": comparison}
            (directory / "output").mkdir(mode=0o700, exist_ok=True)
            atomic_json(directory / "output" / "job.json", result)
            atomic_json(directory / "result.json", result)
            print(f"Comparison report {comparison['report_sha256']} persisted", flush=True)
            return 0
        print("Loading native processing pipeline", flush=True)
        from .processing.native_pipeline import run_native_job
        # Warm native/scientific imports before starting the stdin watchdog. On
        # Windows, a blocked stdin reader can deadlock NumPy's C-extension init.
        import h5py
        from scipy.linalg import solve_triangular as _solve_triangular
        from scipy.sparse.csgraph import dijkstra as _dijkstra
        from scipy.sparse.linalg import lsmr as _lsmr, splu as _splu
        if kind == "sbas":
            from .processing.native_sbas_workflow import run_native_sbas as _run_native_sbas
        elif kind == "ps":
            from psinsar.pipeline import run as _run_ps_pipeline
        elif kind in ("safe_sbas", "safe_ps", "scene_sbas", "scene_ps", "safe_coreg"):
            from isce2_s1.pipeline import PairConfig as _PairConfig
            from isce2_s1.stack import process_stack as _process_stack
            if kind in ("safe_sbas", "scene_sbas"):
                from .processing.native_sbas_workflow import run_native_sbas as _run_native_sbas
            elif kind != "safe_coreg":
                from psinsar.pipeline import run as _run_ps_pipeline
        print("Native processing pipeline loaded", flush=True)
        print("Native job request loaded", flush=True)
        threading.Thread(target=watch_parent, name="desktop-parent-watch", daemon=True).start()
        if cancelled():
            raise InterruptedError("Processing cancelled before launch")
        print("Native processing started", flush=True)
        if record.get("initial_dem_sha256"):
            from isce2_s1.runtime import sha256_file as digest
            preflight = directory / "preflight.json"
            if (digest(preflight, cancelled=cancelled) != record["preflight_sha256"]
                    or read_json(preflight, limit=32*1024**2).get("initial_dem_sha256") != record["initial_dem_sha256"]
                    or digest(specification["dem"], cancelled=cancelled) != record["initial_dem_sha256"]):
                raise ValueError("Initial DEM changed after AOI admission")
        options = _archive_options(directory, record, specification, cancelled)
        checkpoint = None
        if "coreg_source" in specification:
            from .desktop_preparation import approved_source
            checkpoint, original, parent_job = approved_source(directory.parent, specification, record.get("project_id"))
            if specification.pop("auto_fetch_precise_orbits", False):
                from .automatic_inputs import verify_auto_orbit_manifest
                verified = verify_auto_orbit_manifest(original, checkpoint.parent.parent / "auxiliary" / "poeorb-manifest.json",
                    expected_sha256=parent_job["completion"]["automatic_inputs"]["manifest_sha256"])
                for entry in verified["manifest"]["entries"]:
                    specification["acquisitions"][entry["acquisition_index"]]["orbit"] = entry["eof_path"]
                progress({"stage":"WORKFLOW_STEP","workflow_reused":["orbits"]})
        elif specification.get("auto_fetch_precise_orbits") is True:
            from .automatic_inputs import prepare_native_job_inputs
            print("Resolving explicitly requested ESA POEORB inputs", flush=True)
            progress({"stage": "WORKFLOW_STEP", "workflow_step": "orbits"})
            specification, orbit_manifest = prepare_native_job_inputs(
                specification, directory / "auxiliary", confirmed=True,
                progress=progress, cancelled=cancelled)
            print("POEORB manifest " + orbit_manifest["manifest_sha256"] + " verified", flush=True)
        from isce2_s1.archive_safe_reader import archive_session
        with archive_session(options):
            result = run_native_job(specification, directory / "output", progress=progress,
                                    cancel=cancelled, resume=args.resume, coreg_checkpoint=checkpoint)
        if result.get("state") != "COMPLETED":
            raise RuntimeError("Pipeline did not return a completed receipt")
        print("Native processing completed", flush=True)
        if cancelled():
            raise InterruptedError("Processing cancelled before completion publication")
        atomic_json(directory / "result.json", result)
        return 0
    except BaseException as exc:
        was_cancelled = cancelled() or isinstance(exc, KeyboardInterrupt)
        atomic_json(directory / "error.json", {"code": getattr(exc, "code", type(exc).__name__),
            "message": str(exc), "state": "CANCELLED" if was_cancelled else "FAILED",
            "scientific_readiness": "NOT_VALIDATED"})
        traceback.print_exc()
        return 130 if was_cancelled else 1
    finally:
        finished.set()
        lease.close()


if __name__ == "__main__":
    raise SystemExit(main())
