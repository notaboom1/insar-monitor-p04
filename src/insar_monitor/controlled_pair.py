"""Selected ASF inputs through project transport, upstream offline SAFE assembly."""
from pathlib import Path
import time

from .burst_assets import BurstAssetDownloader
from .download_config import DownloadSettings
from .multiburst import prepare_multiburst_pair_request
from .multiburst_runner import (MultiBurstExecutionError, _run_burst2safe,
    _scenes_for_request, _tree_bytes)
from .path_safety import is_junction
from .provenance import atomic_json
from .safe_validation import validate_multiburst_pair, validate_multiburst_safe
from .transfer import Credentials


def assemble_controlled_pair(plan, stack, reference, secondary, output_dir: Path,
                            report_path: Path, *, sar_python: Path,
                            settings: DownloadSettings, offline=False, downloader=None):
    root = output_dir.resolve()
    report = report_path.resolve()
    if output_dir.exists() or output_dir.is_symlink() or is_junction(output_dir):
        raise MultiBurstExecutionError("Controlled output must be new")
    if report_path.exists() or report_path.is_symlink() or report.is_relative_to(root):
        raise MultiBurstExecutionError("Report must be new and outside output")
    cache = settings.cache_dir.resolve()
    if cache.is_relative_to(root) or root.is_relative_to(cache):
        raise MultiBurstExecutionError("Input cache and output must be separate")
    pair = prepare_multiburst_pair_request(plan, stack, reference, secondary, root)
    if pair.reference.catalogued_burst_bytes + pair.secondary.catalogued_burst_bytes > settings.max_transfer_bytes and not offline:
        raise MultiBurstExecutionError("Selected catalogue estimate exceeds transfer cap")
    script = Path(__file__).resolve().parents[2] / "scripts/run_local2safe_offline.py"
    if not sar_python.is_file() or not script.is_file():
        raise MultiBurstExecutionError("Isolated SAR Python/offline local2safe script is missing")
    root.mkdir(parents=True)
    own = downloader is None
    transport = downloader or BurstAssetDownloader(settings, credentials=Credentials() if offline else None)
    deadline = time.monotonic() + settings.deadline_s
    transport._deadline = deadline
    inputs, safes = [], []
    try:
        for name, request in (("reference", pair.reference), ("secondary", pair.secondary)):
            tree = {}
            parent_metadata = {}
            scenes = _scenes_for_request(plan, request)
            for scene in scenes:
                asset = {}
                for kind, field in (("tiff", "DATA"), ("xml", "METADATA")):
                    remaining_input = settings.max_unpacked_bytes - _tree_bytes(cache) - _tree_bytes(root)
                    if remaining_input < 1024:
                        raise MultiBurstExecutionError("Input cache plus output exceeded size quota")
                    previous_settings = transport.settings
                    transport.settings = transport.settings.model_copy(update={"max_archive_bytes": min(remaining_input, transport.settings.max_archive_bytes)})
                    try:
                        receipt = transport.fetch_asset(scene, kind, offline=offline)
                    finally:
                        transport.settings = previous_settings
                    asset[field] = receipt["path"]
                    inputs.append({"epoch": name, "granule": scene.granule_id, "kind": kind,
                                   "sha256": receipt["sha256"], "bytes": receipt["bytes"],
                                   "cache_hit": receipt["cache_hit"]})
                    if kind == "xml":
                        metadata_key = (scene.parent_slc_id, scene.polarization)
                        previous = parent_metadata.get(metadata_key)
                        if previous is not None:
                            if previous["sha256"] != receipt["sha256"]:
                                raise MultiBurstExecutionError("Same-parent metadata inputs disagree")
                            asset[field] = previous["path"]
                        else:
                            parent_metadata[metadata_key] = receipt
                    if _tree_bytes(cache) + _tree_bytes(root) > settings.max_unpacked_bytes:
                        raise MultiBurstExecutionError("Input cache plus output exceeded size quota")
                bursts = tree.setdefault(scene.parent_slc_id, {}).setdefault(scene.subswath, {}).setdefault(scene.polarization, {})
                if str(scene.burst_index) in bursts:
                    raise MultiBurstExecutionError("Duplicate parent burst input")
                bursts[str(scene.burst_index)] = asset
            tree_path = root / (name + "-inputs.json")
            atomic_json(tree_path, tree)
            epoch = root / name
            epoch.mkdir()
            cache_bytes = _tree_bytes(cache)
            remaining = settings.max_unpacked_bytes - cache_bytes
            if remaining < 1024:
                raise MultiBurstExecutionError("Input cache leaves no assembly quota")
            assembly_settings = settings.model_copy(update={"max_unpacked_bytes": remaining})
            _run_burst2safe([str(sar_python.resolve()), str(script), str(tree_path), str(epoch)], root,
                           assembly_settings, deadline)
            candidates = list(epoch.glob("*.SAFE"))
            if len(candidates) != 1:
                raise MultiBurstExecutionError("Offline assembly must produce exactly one SAFE per epoch")
            validate_multiburst_safe(candidates[0], scenes, settings=settings)
            safes.append(candidates[0])
        result = validate_multiburst_pair(safes[0], safes[1], _scenes_for_request(plan, pair.reference),
                                         _scenes_for_request(plan, pair.secondary), settings=settings)
        if _tree_bytes(cache) + _tree_bytes(root) > settings.max_unpacked_bytes or time.monotonic() >= deadline:
            raise MultiBurstExecutionError("Controlled pair exceeded output quota/deadline")
        result.update({"acquisition_mode": "PROJECT_TRANSPORT_THEN_UPSTREAM_OFFLINE_LOCAL2SAFE",
            "offline": offline, "inputs": inputs, "response_body_budget": transport.response_budget.receipt(),
            "input_cache_bytes": _tree_bytes(cache), "output_bytes": _tree_bytes(root),
            "scientific_readiness": "NOT_VALIDATED"})
        atomic_json(report, result)
        return result
    except Exception:
        atomic_json(report, {"status": "CONTROLLED_PAIR_FAILED", "scientific_readiness": "NOT_VALIDATED",
            "partial_output_preserved": True, "response_body_budget": transport.response_budget.receipt(),
            "inputs": inputs, "error": "Controlled acquisition/assembly failed; inspect local evidence without sharing credentials"})
        raise
    finally:
        if own:
            transport.close()
