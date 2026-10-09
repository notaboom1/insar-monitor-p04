"""Bounded, explicit execution of upstream burst2safe for a prepared pair.

This CLI-side adapter is intentionally absent from HTTP handlers. Authentication
stays in the local environment consumed by burst2safe and is never copied to logs
or evidence.
"""
from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from .download_config import DownloadSettings
from .multiburst import MultiBurstPlanError, prepare_multiburst_pair_request
from .provenance import atomic_json
from .safe_validation import validate_multiburst_pair, validate_multiburst_safe


class MultiBurstExecutionError(RuntimeError):
    """A bounded acquisition or structural validation failed."""


def _tree_bytes(root: Path) -> int:
    total = 0
    for path in root.rglob("*"):
        if path.is_symlink():
            raise MultiBurstExecutionError("Symlink appeared in acquisition output; stopping safely")
        if path.is_file():
            total += path.stat().st_size
    return total


def _stop(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _run_burst2safe(argv: list[str], output_root: Path, settings: DownloadSettings,
                    deadline: float) -> dict[str, Any]:
    started = time.monotonic()
    process = subprocess.Popen(
        argv, cwd=output_root, shell=False,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        while True:
            code = process.poll()
            if code is not None:
                if code != 0:
                    raise MultiBurstExecutionError(
                        f"burst2safe failed with exit code {code}; output is retained for inspection"
                    )
                return {"exit_code": code, "elapsed_seconds": round(time.monotonic() - started, 3)}

            if time.monotonic() >= deadline:
                raise MultiBurstExecutionError("Multi-burst pair exceeded the configured deadline; partial output was retained")
            current_bytes = _tree_bytes(output_root)
            if current_bytes > settings.max_unpacked_bytes:
                raise MultiBurstExecutionError("Acquisition output exceeded max_unpacked_bytes; partial output was retained")
            if shutil.disk_usage(output_root).free < settings.reserve_free_bytes:
                raise MultiBurstExecutionError("Disk reserve would be breached; partial output was retained")
            time.sleep(min(1.0, max(0.05, deadline - time.monotonic())))
    except Exception:
        _stop(process)
        raise


def assemble_multiburst_pair(
    plan: dict[str, Any],
    stack_index: int,
    reference_epoch_index: int,
    secondary_epoch_index: int,
    output_dir: Path,
    report_path: Path,
    *,
    executable: str = "burst2safe",
    settings: DownloadSettings | None = None,
) -> dict[str, Any]:
    """Download/assemble one explicitly selected pair, then validate both SAFEs.

    The output directory must be new. The subprocess has no shell, no inherited
    stdin, and no retained console output. Total runtime and output size are
    bounded by local DownloadSettings; partial products are preserved on failure.
    """
    settings = settings or DownloadSettings()
    if not isinstance(output_dir, Path) or not isinstance(report_path, Path):
        raise MultiBurstExecutionError("Output and report paths must be Path values")
    if output_dir.exists() or output_dir.is_symlink():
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
    if shutil.disk_usage(resolved_output.parent).free < estimated_bytes + settings.reserve_free_bytes:
        raise MultiBurstExecutionError("Insufficient free disk for catalogue estimate plus configured reserve")

    resolved_executable = shutil.which(executable)
    if resolved_executable is None:
        raise MultiBurstExecutionError(
            "burst2safe executable was not found; install it in a separate SAR environment "
            "or pass its path with --executable"
        )

    resolved_output.mkdir(parents=False, exist_ok=False)
    started = time.monotonic()
    deadline = started + settings.deadline_s
    commands: list[dict[str, Any]] = []
    try:
        for name, request in (("reference", pair.reference), ("secondary", pair.secondary)):
            epoch_dir = resolved_output / name
            epoch_dir.mkdir()
            argv = [resolved_executable, "--output-dir", str(epoch_dir), *request.granule_ids]
            metrics = _run_burst2safe(argv, resolved_output, settings, deadline)
            safe_dirs = [p for p in epoch_dir.rglob("*.SAFE") if p.is_dir() and not p.is_symlink()]
            if len(safe_dirs) != 1:
                raise MultiBurstExecutionError(
                    f"burst2safe {name} epoch did not produce exactly one SAFE; output is retained"
                )
            validate_multiburst_safe(safe_dirs[0], _scenes_for_request(plan, request), settings=settings)
            commands.append({
                "epoch": name,
                "granule_count": len(request.granule_ids),
                "safe_path": str(safe_dirs[0]),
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
            "commands": commands,
            "limitations": list(report.get("limitations", [])) + [
                "Provider data were retrieved by upstream burst2safe using local credentials; credentials and raw tool logs were not retained.",
                "Structural validation does not prove parent-SLC sample equality, spatial continuity, AOI valid-sample coverage or InSAR readiness.",
            ],
        })
        if report["actual_output_bytes"] > settings.max_unpacked_bytes:
            raise MultiBurstExecutionError("Completed pair exceeds max_unpacked_bytes; output was retained")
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
