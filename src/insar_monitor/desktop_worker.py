"""Isolated desktop worker; no HTTP and no shell commands inside computation."""
from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
import re
import sys
import threading
import time
import traceback

from .desktop_jobs import FileLease, atomic_json, read_json, utc_now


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
            # Raw OS reads avoid a daemon BufferedReader lock during Python
            # shutdown. The parent keeps this pipe open for the entire job.
            while os.read(sys.stdin.fileno(), 1):
                pass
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

    def progress(event):
        if not isinstance(event, dict):
            raise ValueError("Progress event must be a JSON object")
        now = time.monotonic()
        if now-last_write[0] >= 0.1 or event.get("stage") != "INVERTING":
            atomic_json(directory / "progress.json", {**event, "updated_utc": utc_now()})
            last_write[0] = now
    try:
        record = read_json(directory / "job.json")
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
        kind = specification["kind"]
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
            progress({"stage": "VERIFYING_SELECTED_PRODUCTS", "fraction": 0.1})
            from .desktop_comparison import run_desktop_comparison
            threading.Thread(target=watch_parent, name="desktop-parent-watch", daemon=True).start()
            if cancelled():
                raise InterruptedError("Comparison cancelled before launch")
            comparison = run_desktop_comparison(directory, specification)
            if cancelled():
                raise InterruptedError("Comparison cancelled before report publication")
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
        elif kind in ("safe_sbas", "safe_ps", "scene_sbas", "scene_ps"):
            from isce2_s1.pipeline import PairConfig as _PairConfig
            from isce2_s1.stack import process_stack as _process_stack
            if kind in ("safe_sbas", "scene_sbas"):
                from .processing.native_sbas_workflow import run_native_sbas as _run_native_sbas
            else:
                from psinsar.pipeline import run as _run_ps_pipeline
        print("Native processing pipeline loaded", flush=True)
        print("Native job request loaded", flush=True)
        threading.Thread(target=watch_parent, name="desktop-parent-watch", daemon=True).start()
        if cancelled():
            raise InterruptedError("Processing cancelled before launch")
        print("Native processing started", flush=True)
        result = run_native_job(specification, directory / "output", progress=progress,
                                cancel=cancelled, resume=args.resume)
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
