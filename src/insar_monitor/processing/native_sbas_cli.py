"""Standalone native SBAS worker entry point, suitable for a bundled executable.

No application server, catalogue client, MintPy, ISCE executable or shell is
started. End-user installations can invoke this executable from a worker job.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .native_sbas_workflow import (
    ENGINE_ID, ENGINE_VERSION, load_native_sbas_config, run_native_sbas,
    verify_native_sbas_output,
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=f"{ENGINE_ID} {ENGINE_VERSION}")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Invert prepared unwrapped interferograms")
    run.add_argument("stack", type=Path)
    run.add_argument("--parameters", type=Path, required=True)
    run.add_argument("--output-dir", type=Path, required=True)
    run.add_argument("--input-format", choices=("native", "mintpy"), default="native")
    run.add_argument("--progress-json", action="store_true", help="Write progress JSON lines to stderr")
    verify = commands.add_parser("verify", help="Verify completed product integrity")
    verify.add_argument("run_dir", type=Path)
    correction = commands.add_parser("build-correction", help="Build a bound correction from a measured-data manifest")
    correction.add_argument("manifest", type=Path)
    correction.add_argument("output", type=Path)
    job = commands.add_parser("run-job", help="Run the integrated SBAS, PS or local Sentinel-1 pipeline")
    job.add_argument("specification", type=Path)
    job.add_argument("--output-dir", type=Path, required=True)
    job.add_argument("--progress-json", action="store_true")
    for name in ("export-csv", "export-mintpy"):
        export = commands.add_parser(name)
        export.add_argument("run_dir", type=Path)
        export.add_argument("--output" if name == "export-csv" else "--output-dir", type=Path, required=True)
        export.add_argument("--include-reference", action="store_true")
    imported = commands.add_parser("import-isce", help="Stream a full prepared ISCE grid or selected crop")
    imported.add_argument("source_root", type=Path)
    imported.add_argument("--output", type=Path, required=True)
    imported.add_argument("--crop", type=int, nargs=4, metavar=("Y0", "Y1", "X0", "X1"))
    imported.add_argument("--wavelength-m", type=float, required=True)
    imported.add_argument("--phase-convention", choices=("isce-reference-times-conjugate-secondary",), required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            progress = (lambda event: print(json.dumps(event, allow_nan=False), file=sys.stderr, flush=True)) if args.progress_json else None
            result = run_native_sbas(args.stack, args.output_dir, config=load_native_sbas_config(args.parameters),
                                     input_format=args.input_format, progress=progress)
        elif args.command == "verify":
            result = verify_native_sbas_output(args.run_dir)
        elif args.command == "build-correction":
            from .native_sbas_corrections_cli import build_correction_from_manifest
            result = build_correction_from_manifest(args.manifest, args.output)
        elif args.command == "run-job":
            from ..desktop_jobs import read_json
            from .native_pipeline import run_native_job
            progress = (lambda event: print(json.dumps(event, allow_nan=False), file=sys.stderr, flush=True)) if args.progress_json else None
            result = run_native_job(read_json(args.specification), args.output_dir, progress=progress)
        elif args.command == "import-isce":
            from .native_sbas_isce import import_isce_stack
            result = import_isce_stack(args.source_root, args.output, args.crop,
                wavelength_m=args.wavelength_m, phase_convention=args.phase_convention)
        else:
            from .native_sbas_export import export_native_sbas_csv, export_native_sbas_mintpy
            if args.command == "export-csv":
                result = export_native_sbas_csv(args.run_dir, args.output, include_reference=args.include_reference)
            else:
                result = export_native_sbas_mintpy(args.run_dir, args.output_dir, include_reference=args.include_reference)
        # ASCII-safe JSON also survives legacy Windows pipe encodings. Unicode
        # paths round-trip through JSON escapes without depending on a console.
        print(json.dumps(result, ensure_ascii=True, indent=2, allow_nan=False))
    except (ValueError, RuntimeError, OSError) as exc:
        print(json.dumps({"state": "FAILED", "reason": getattr(exc, "code", "INPUT_OR_RUNTIME_ERROR"),
                          "message": str(exc), "scientific_readiness": "NOT_VALIDATED"}, ensure_ascii=True), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(json.dumps({"state": "CANCELLED", "scientific_readiness": "NOT_VALIDATED"}), file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
