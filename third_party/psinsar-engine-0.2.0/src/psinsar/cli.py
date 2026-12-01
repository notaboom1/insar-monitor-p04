"""CLI and newline-delimited JSON worker protocol for desktop integration."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import platform
import sys

import numpy as np

from . import __version__
from .model import InputError, ProcessingCancelled
from .io import read_stack, write_stack, read_result, write_json, json_safe
from .pipeline import PipelineConfig, run


def _configure_text_io():
    # Windows redirected streams can inherit a legacy code page. The worker
    # protocol is UTF-8 irrespective of the parent's terminal locale.
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="strict")


def _json(value):
    print(json.dumps(json_safe(value), ensure_ascii=False, allow_nan=False), flush=True)


def _strict_json(value):
    def constant(token):
        raise InputError(f"Non-finite JSON constant {token!r} is not allowed")
    def unique_pairs(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise InputError(f"Duplicate JSON key {key!r}")
            result[key] = item
        return result
    return json.loads(value, parse_constant=constant, object_pairs_hook=unique_pairs)


def _config(path):
    return PipelineConfig() if path is None else PipelineConfig.from_dict(_strict_json(Path(path).read_text(encoding="utf-8")))


def _tile_config(path):
    from .tiling import TileConfig
    return TileConfig() if path is None else TileConfig.from_dict(_strict_json(Path(path).read_text(encoding="utf-8")))


def _job_stack(path, *, output=None, tiled=False, cache=None, max_memory_mb=4096,
               progress=None, cancel=None):
    if cancel is not None and cancel():
        raise ProcessingCancelled("processing cancelled")
    if tiled and cache is None:
        root = Path(output).resolve()
        cache = root.with_name(root.name + "_input_cache")
    if cache is not None and output is not None:
        cache_path, output_path = Path(cache).resolve(), Path(output).resolve()
        if cache_path == output_path or cache_path.is_relative_to(output_path):
            raise InputError("Input cache must be outside the run output directory")
    return read_stack(path, mmap_directory=cache, max_memory_mb=max_memory_mb,
                      progress=progress, cancel=cancel)


def _worker_request(line):
    request = _strict_json(line)
    if not isinstance(request, dict):
        raise InputError("Worker request must be an object")
    if set(request) - {"id", "method", "params"}:
        raise InputError("Worker request contains unknown fields")
    request_id, method, params = request.get("id"), request.get("method"), request.get("params", {})
    if request_id is not None and (isinstance(request_id, bool) or not isinstance(request_id, (str, int))
            or (isinstance(request_id, int) and abs(request_id) > 2**53 - 1)):
        raise InputError("Request id must be a string, an exactly representable JSON integer, or null")
    if method not in ("capabilities", "inspect", "run", "run_tiled"):
        raise InputError(f"Unknown worker method {method!r}")
    if not isinstance(params, dict):
        raise InputError("Worker params must be an object")
    allowed = set() if method == "capabilities" else {"stack_path", "input_cache_dir", "max_memory_mb", "cancel_file"}
    if method in ("run", "run_tiled"):
        allowed |= {"output_dir", "config", "resume", "stable_controls_npy"}
    if method == "run_tiled":
        allowed.add("tile_config")
    if set(params) - allowed:
        raise InputError("Unknown worker parameters: " + ", ".join(sorted(set(params) - allowed)))
    required = [] if method == "capabilities" else ["stack_path"]
    if method in ("run", "run_tiled"):
        required.append("output_dir")
    for key in required:
        if key not in params:
            raise InputError(f"Missing worker parameter {key}")
    for key in ("stack_path", "output_dir", "input_cache_dir", "cancel_file", "stable_controls_npy"):
        if key in params and (not isinstance(params[key], str) or not params[key].strip() or "\x00" in params[key]):
            raise InputError(f"{key} must be a nonempty filesystem path")
    if "resume" in params and not isinstance(params["resume"], bool):
        raise InputError("resume must be boolean")
    return request_id, method, params


def capabilities():
    return {"engine": "psinsar", "version": __version__, "protocol": "psinsar.worker/1",
        "system": platform.system(), "methods": ["capabilities", "run", "run_tiled", "inspect"],
        "inputs": ["canonical_hdf5", "canonical_npz", "canonical_npy_manifest", "stamps_stage1_import"],
        "external_executables_required": [], "scientific_acceptance": "dataset_specific_not_established",
        "raw_safe_processing": False, "stamps_numerical_parity": False,
        "unwrap_backends": ["spatial", "space_time"], "selection_filters": ["knn", "clap"],
        "disk_backed_input": True, "tiled_overlap_alignment": True,
        "id_encoding": "string recommended; GeoJSON point and reference IDs are decimal strings"}


def serve():
    """One request per line; sequential jobs; all responses are strict JSON.

    Cancellation is a file signal because a long running computation cannot
    also block waiting for the next stdin line. The parent app creates the
    request's cancel_file. A new job must use a new non-existing signal path.
    No shell commands or downloads are executed by the worker.
    """
    _configure_text_io()
    for line in sys.stdin:
        if not line.strip():
            continue
        request_id = None
        try:
            # Retain a well-formed request ID even when parameter validation
            # fails, so a host can correlate the terminal error.
            initial = _strict_json(line)
            if isinstance(initial, dict) and isinstance(initial.get("id"), (str, int)) and not isinstance(initial.get("id"), bool):
                request_id = initial["id"] if not isinstance(initial["id"], int) or abs(initial["id"]) <= 2**53 - 1 else None
            request_id, method, params = _worker_request(line)
            if method == "capabilities":
                _json({"id": request_id, "event": "completed", "result": capabilities()})
                continue
            if method == "inspect":
                signal = Path(params["cancel_file"]) if params.get("cancel_file") else None
                stack = _job_stack(params["stack_path"], cache=params.get("input_cache_dir"),
                    max_memory_mb=params.get("max_memory_mb", 4096),
                    cancel=None if signal is None else signal.exists)
                _json({"id": request_id, "event": "completed", "result": {
                    "points": stack.shape[0], "epochs": stack.shape[1], "dates": stack.dates.astype(str).tolist(),
                    "reference_epoch": stack.reference_epoch, "sha256": stack.fingerprint()}})
                continue
            cfg = PipelineConfig.from_dict(params.get("config", {}))
            cancel_path = Path(params["cancel_file"]) if params.get("cancel_file") else None
            cancel = None if cancel_path is None else cancel_path.exists
            progress = lambda stage, fraction: _json({"id": request_id, "event": "progress", "stage": stage, "fraction": fraction})
            stack = _job_stack(params["stack_path"], output=params["output_dir"], tiled=method == "run_tiled",
                cache=params.get("input_cache_dir"), max_memory_mb=params.get("max_memory_mb", 4096),
                progress=progress, cancel=cancel)
            controls = None
            if params.get("stable_controls_npy"):
                controls = np.load(params["stable_controls_npy"], allow_pickle=False)
            options = dict(output_dir=params["output_dir"], progress=progress, cancel=cancel,
                           resume=params.get("resume", False), stable_control_mask=controls)
            if method == "run_tiled":
                from .tiling import TileConfig, run_tiled
                result = run_tiled(stack, cfg, TileConfig.from_dict(params.get("tile_config", {})), **options)
            else:
                result = run(stack, cfg, **options)
            _json({"id": request_id, "event": "completed", "artifacts": result.artifacts,
                "scientific_status": result.metadata["scientific_status"], "quality_status": result.metadata["quality_status"]})
        except Exception as exc:
            cancelled = isinstance(exc, ProcessingCancelled)
            _json({"id": request_id, "event": "cancelled" if cancelled else "error",
                   "error": {"type": type(exc).__name__, "message": str(exc)}})


def main(argv=None):
    _configure_text_io()
    parser = argparse.ArgumentParser(prog="psinsar", description="Embeddable prepared-stack PS-InSAR engine")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("capabilities")
    sub.add_parser("worker")
    sub.add_parser("check-runtime")
    inspect = sub.add_parser("inspect")
    inspect.add_argument("stack")
    inspect.add_argument("--input-cache")
    inspect.add_argument("--max-memory-mb", type=float, default=4096)
    for name in ("run", "run-tiled"):
        process = sub.add_parser(name)
        process.add_argument("stack")
        process.add_argument("--output", required=True)
        process.add_argument("--config")
        process.add_argument("--resume", action="store_true")
        process.add_argument("--cancel-file")
        process.add_argument("--stable-controls-npy")
        process.add_argument("--input-cache")
        process.add_argument("--max-memory-mb", type=float, default=4096)
        if name == "run-tiled":
            process.add_argument("--tile-config")
    demo = sub.add_parser("demo")
    demo.add_argument("--output", required=True)
    demo.add_argument("--side", type=int, default=14)
    demo.add_argument("--epochs", type=int, default=42)
    convert = sub.add_parser("import-stamps")
    convert.add_argument("patch")
    convert.add_argument("--output", required=True)
    convert.add_argument("--phase-convention", required=True, choices=["secondary_minus_reference", "reference_minus_secondary"])
    convert.add_argument("--wavelength-m", type=float)
    convert.add_argument("--slant-range-m", type=float)
    convert.add_argument("--incidence-deg", type=float)
    convert.add_argument("--max-points", type=int)
    config = sub.add_parser("default-config")
    config.add_argument("--output")
    compare = sub.add_parser("compare")
    compare.add_argument("candidate")
    compare.add_argument("--reference", required=True)
    compare.add_argument("--reference-point-id", type=int, required=True)
    compare.add_argument("--reference-date", required=True)
    compare.add_argument("--velocity-tolerance-mm-year", type=float, default=.5)
    compare.add_argument("--displacement-tolerance-mm", type=float, default=1.)
    compare.add_argument("--min-common-points", type=int, default=10)
    compare.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "capabilities":
            _json(capabilities())
        elif args.command == "check-runtime":
            from .runtime_check import check_runtime
            _json(check_runtime())
        elif args.command == "worker":
            serve()
        elif args.command == "default-config":
            value = asdict(PipelineConfig())
            write_json(args.output, value) if args.output else _json(value)
        elif args.command == "inspect":
            stack = read_stack(args.stack, mmap_directory=args.input_cache, max_memory_mb=args.max_memory_mb)
            _json({"points": stack.shape[0], "epochs": stack.shape[1], "dates": stack.dates.astype(str).tolist(),
                   "reference_epoch": stack.reference_epoch, "wavelength_m": stack.wavelength_m,
                   "phase_convention": stack.phase_convention, "input_sha256": stack.fingerprint()})
        elif args.command in ("run", "run-tiled"):
            cancel = Path(args.cancel_file).exists if args.cancel_file else None
            progress = lambda stage, fraction: _json({"event": "progress", "stage": stage, "fraction": fraction})
            stack = _job_stack(args.stack, output=args.output, tiled=args.command == "run-tiled",
                cache=args.input_cache, max_memory_mb=args.max_memory_mb, progress=progress, cancel=cancel)
            controls = np.load(args.stable_controls_npy, allow_pickle=False) if args.stable_controls_npy else None
            options = dict(output_dir=args.output, resume=args.resume, cancel=cancel,
                           stable_control_mask=controls, progress=progress)
            if args.command == "run-tiled":
                from .tiling import run_tiled
                result = run_tiled(stack, _config(args.config), _tile_config(args.tile_config), **options)
            else:
                result = run(stack, _config(args.config), **options)
            _json({"event": "completed", "artifacts": result.artifacts,
                   "scientific_status": result.metadata["scientific_status"], "quality_status": result.metadata["quality_status"]})
        elif args.command == "import-stamps":
            from .stamps import read_stamps_patch
            stack = read_stamps_patch(args.patch, phase_convention=args.phase_convention,
                wavelength_m=args.wavelength_m, slant_range_m=args.slant_range_m,
                incidence_rad=None if args.incidence_deg is None else np.deg2rad(args.incidence_deg),
                max_points=args.max_points)
            write_stack(args.output, stack)
            _json({"event": "completed", "stack": str(Path(args.output).resolve()), "points": stack.shape[0], "epochs": stack.shape[1]})
        elif args.command == "demo":
            from .synthetic import make_stack, demo_config, assess_truth
            root = Path(args.output)
            root.mkdir(parents=True, exist_ok=True)
            stack, truth = make_stack(side=args.side, epochs=args.epochs)
            write_stack(root / "demo_stack.h5", stack)
            write_json(root / "demo_config.json", asdict(demo_config()))
            np.savez_compressed(root / "synthetic_truth.npz", **truth)
            result = run(stack, demo_config(), output_dir=root / "run",
                progress=lambda stage, fraction: _json({"event": "progress", "stage": stage, "fraction": fraction}))
            assessment = assess_truth(result, truth)
            write_json(root / "synthetic_validation.json", assessment)
            _json({"event": "completed", "artifacts": result.artifacts, "synthetic_validation": assessment})
            return 0 if assessment["status"] == "PASSED_SYNTHETIC_ONLY" else 3
        elif args.command == "compare":
            from .validation import compare_results, load_reference_mat
            reference = load_reference_mat(args.reference) if Path(args.reference).suffix.lower() == ".mat" else read_result(args.reference)
            report = compare_results(read_result(args.candidate), reference,
                reference_point_id=args.reference_point_id, reference_date=args.reference_date,
                velocity_tolerance_mm_year=args.velocity_tolerance_mm_year,
                displacement_tolerance_mm=args.displacement_tolerance_mm,
                min_common_points=args.min_common_points)
            write_json(args.output, report)
            _json(report)
            return 0 if report["status"] == "NUMERICAL_PASS" else 4
        return 0
    except Exception as exc:
        _json({"event": "cancelled" if isinstance(exc, ProcessingCancelled) else "error",
               "error": {"type": type(exc).__name__, "message": str(exc)}})
        return 130 if isinstance(exc, ProcessingCancelled) else 2


if __name__ == "__main__":
    raise SystemExit(main())
