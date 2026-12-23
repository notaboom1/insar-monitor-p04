"""Offline worker for pinned ASF burst SAFE assembly APIs.

This module is launched by the application with its private ASF runtime. It
accepts only local asset paths and deliberately rejects all network sockets.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from datetime import datetime
from typing import Any

if __package__:
    from .asf_burst2safe_compat import patch_duplicate_parent_metadata
    from .path_safety import is_junction
else:  # The frozen worker is also launched as a standalone file in private Python.
    _path_safety_path = Path(__file__).with_name("path_safety.py")
    if _path_safety_path.is_symlink() or not _path_safety_path.is_file():
        raise RuntimeError("Pinned path safety helper is missing or linked")
    _path_safety_spec = importlib.util.spec_from_file_location(
        "_insar_monitor_path_safety", _path_safety_path)
    if _path_safety_spec is None or _path_safety_spec.loader is None:
        raise RuntimeError("Pinned path safety helper cannot be loaded")
    _path_safety_module = importlib.util.module_from_spec(_path_safety_spec)
    _path_safety_spec.loader.exec_module(_path_safety_module)
    is_junction = _path_safety_module.is_junction

    _compat_path = Path(__file__).with_name("asf_burst2safe_compat.py")
    if (_compat_path.is_symlink() or is_junction(_compat_path)
            or not _compat_path.is_file()):
        raise RuntimeError("Pinned burst2safe compatibility adapter is missing or linked")
    _compat_spec = importlib.util.spec_from_file_location(
        "_insar_monitor_asf_burst2safe_compat", _compat_path)
    if _compat_spec is None or _compat_spec.loader is None:
        raise RuntimeError("Pinned burst2safe compatibility adapter cannot be loaded")
    _compat_module = importlib.util.module_from_spec(_compat_spec)
    _compat_spec.loader.exec_module(_compat_module)
    patch_duplicate_parent_metadata = _compat_module.patch_duplicate_parent_metadata


EXPECTED_UPSTREAM_VERSION = "2.0.3"
_DLL_DIRECTORIES = []


def to_local2safe_asset_path(value: str, *, runtime_os: str | None = None) -> str:
    """Translate Windows asset paths only when local2safe runs under Linux/WSL."""
    if not isinstance(value, str) or not value:
        raise ValueError("Local2safe asset path must be a non-empty string")
    runtime_os = os.name if runtime_os is None else runtime_os
    is_windows_drive_path = len(value) >= 3 and value[1:3] in (":\\", ":/")
    if not is_windows_drive_path or runtime_os == "nt":
        return value
    translated = subprocess.run(
        ["wslpath", "-a", value], check=True, capture_output=True,
        text=True, encoding="utf-8",
    ).stdout.strip()
    if not translated:
        raise RuntimeError("wslpath returned an empty local2safe asset path")
    return translated


def _deny_network(event: str, args: tuple[Any, ...]) -> None:
    if event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname"}:
        raise PermissionError("ASF SAFE assembly worker is offline")


def _select_native_data_path(path: Path, short_path: str | None) -> str:
    value = str(path)
    if value.isascii():
        return value
    if short_path and short_path.isascii():
        return short_path
    raise RuntimeError("Private geospatial data path has no ASCII Windows short path")


def _windows_short_path(path: Path) -> str:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_short_path = kernel32.GetShortPathNameW
    get_short_path.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    get_short_path.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    if not get_short_path(str(path), buffer, len(buffer)):
        return ""
    return buffer.value


def _native_data_path(path: Path) -> str:
    value = str(path)
    if os.name != "nt" or value.isascii():
        return value
    try:
        short_path = _windows_short_path(path)
    except (AttributeError, OSError):
        short_path = ""
    return _select_native_data_path(path, short_path)


def _configure_private_geospatial_runtime() -> None:
    if os.name != "nt":
        return
    runtime = Path(sys.executable).resolve().parent
    library_bin = runtime / "Library" / "bin"
    if library_bin.is_dir():
        os.environ["PATH"] = str(library_bin) + os.pathsep + os.environ.get("PATH", "")
        _DLL_DIRECTORIES.append(os.add_dll_directory(str(library_bin)))
    gdal_data = runtime / "Library" / "share" / "gdal"
    proj_data = runtime / "Library" / "share" / "proj"
    if gdal_data.is_dir():
        os.environ["GDAL_DATA"] = _native_data_path(gdal_data)
    if proj_data.is_dir():
        native_proj_data = _native_data_path(proj_data)
        os.environ["PROJ_DATA"] = native_proj_data
        os.environ["PROJ_LIB"] = native_proj_data


def _validate_tree(tree: Any) -> dict[str, Any]:
    if not isinstance(tree, dict) or not tree:
        raise ValueError("Local ASF tree is empty")
    normalized: dict[str, Any] = {}
    for slc_name, swaths in tree.items():
        if not isinstance(slc_name, str) or not isinstance(swaths, dict) or not swaths:
            raise ValueError("Local ASF tree has an invalid parent SLC")
        normalized_slc: dict[str, Any] = {}
        for swath, polarizations in swaths.items():
            if not isinstance(swath, str) or not isinstance(polarizations, dict) or not polarizations:
                raise ValueError("Local ASF tree has an invalid swath")
            normalized_pol: dict[str, Any] = {}
            for polarization, bursts in polarizations.items():
                if not isinstance(polarization, str) or not isinstance(bursts, dict) or not bursts:
                    raise ValueError("Local ASF tree has an invalid polarization")
                normalized_bursts: dict[str, Any] = {}
                for burst_index, assets in bursts.items():
                    if (not isinstance(burst_index, str) or not burst_index.isdecimal()
                            or not isinstance(assets, dict) or set(assets) != {"DATA", "METADATA"}):
                        raise ValueError("Local ASF tree has an invalid burst asset pair")
                    normalized_assets = {}
                    for key in ("DATA", "METADATA"):
                        path = Path(assets[key])
                        expected_suffix = ".tiff" if key == "DATA" else ".xml"
                        if (not path.is_absolute() or path.suffix.lower() != expected_suffix
                                or path.is_symlink() or not path.is_file() or path.stat().st_size <= 0):
                            raise ValueError("Local ASF tree references missing or linked data")
                        normalized_assets[key] = str(path.resolve())
                    normalized_bursts[burst_index] = normalized_assets
                normalized_pol[polarization] = normalized_bursts
            normalized_slc[swath] = normalized_pol
        normalized[slc_name] = normalized_slc
    return normalized


def run(tree_path: Path, work_dir: Path) -> dict[str, Any]:
    if tree_path.is_symlink() or not tree_path.is_file():
        raise ValueError("Local ASF tree file is missing or linked")
    if work_dir.is_symlink() or not work_dir.is_dir():
        raise ValueError("Local ASF work directory is missing or linked")
    tree = _validate_tree(json.loads(tree_path.read_text(encoding="utf-8")))
    _configure_private_geospatial_runtime()
    try:
        version = importlib.metadata.version("burst2safe")
    except importlib.metadata.PackageNotFoundError:
        raise RuntimeError("Bundled burst2safe package is missing") from None
    if version != EXPECTED_UPSTREAM_VERSION:
        raise RuntimeError("Bundled burst2safe version does not match the pinned API")
    patch_duplicate_parent_metadata(version)
    sys.addaudithook(_deny_network)
    try:
        from burst2safe.local2safe import local2safe
        safe_path = local2safe(tree, all_anns=True, keep_files=True, work_dir=work_dir)
    except Exception as exc:
        raise RuntimeError(f"ASF local SAFE assembly failed ({type(exc).__name__})") from None
    safe_path = Path(safe_path).resolve()
    if safe_path.parent != work_dir.resolve() or safe_path.suffix != ".SAFE" or not safe_path.is_dir():
        raise RuntimeError("ASF local2safe returned an unexpected output path")
    return {"status": "ASF_LOCAL2SAFE_COMPLETE", "safe_name": safe_path.name,
            "upstream_version": version, "all_annotations": True,
            "network_allowed": False, "source_cleanup": False}



def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    temporary = path.with_name(path.name + ".partial")
    if path.exists() or path.is_symlink() or temporary.exists() or temporary.is_symlink():
        raise ValueError("ASF worker evidence path already exists")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _load_stack_plan(plan_path: Path, work_dir: Path) -> dict[str, Any]:
    if plan_path.is_symlink() or is_junction(plan_path) or not plan_path.is_file():
        raise ValueError("ASF burst2stack plan is missing or linked")
    if work_dir.is_symlink() or is_junction(work_dir) or not work_dir.is_dir():
        raise ValueError("ASF burst2stack output root is missing or linked")
    if not plan_path.resolve().is_relative_to(work_dir.resolve()):
        raise ValueError("ASF burst2stack plan is outside its owned output root")
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    if not isinstance(plan, dict) or plan.get("schema_version") != "asf-burst2stack-input/1":
        raise ValueError("ASF burst2stack plan schema is unsupported")
    if (not isinstance(plan.get("plan_hash"), str) or len(plan["plan_hash"]) != 64
            or any(char not in "0123456789abcdef" for char in plan["plan_hash"])):
        raise ValueError("ASF burst2stack plan hash is invalid")
    root = work_dir.resolve()
    allowed_roots = plan.get("allowed_input_roots")
    if not isinstance(allowed_roots, list) or not allowed_roots:
        raise ValueError("ASF burst2stack input roots are missing")
    resolved_roots = []
    for value in allowed_roots:
        candidate = Path(value)
        if not candidate.is_absolute() or candidate.is_symlink() or is_junction(candidate) or not candidate.is_dir():
            raise ValueError("ASF burst2stack input root is missing or linked")
        resolved_roots.append(candidate.resolve())
    epochs = plan.get("epochs")
    if not isinstance(epochs, list) or not epochs:
        raise ValueError("ASF burst2stack plan has no epochs")
    stack = plan.get("stack")
    if not isinstance(stack, dict) or not isinstance(stack.get("required_full_burst_ids"), list):
        raise ValueError("ASF burst2stack stack identity is invalid")
    required_ids = stack["required_full_burst_ids"]
    relative_orbit = stack.get("relative_orbit")
    platform = stack.get("platform")
    subswath = stack.get("subswath")
    stack_polarization = stack.get("polarization")
    direction = stack.get("direction")
    if (type(relative_orbit) is not int or not 1 <= relative_orbit <= 175
            or (platform is not None and (not isinstance(platform, str)
                or not re.fullmatch(r"Sentinel-1[ABCD]", platform)))
            or not isinstance(subswath, str) or not isinstance(stack_polarization, str)
            or not isinstance(direction, str) or plan.get("mode") not in {"IW", "EW"}
            or len(required_ids) < 2 or not all(isinstance(item, str) for item in required_ids)
            or len(required_ids) != len(set(required_ids))):
        raise ValueError("ASF burst2stack layout is incomplete or duplicated")
    for full_burst_id in required_ids:
        parts = full_burst_id.split("_")
        if (len(parts) != 3 or not parts[0].isdecimal() or not 1 <= int(parts[0]) <= 175
                or not parts[1].isdecimal() or parts[2] != subswath):
            raise ValueError("ASF burst2stack required burst ID differs from the stack identity")
    seen_indices: set[int] = set()
    seen_orbits: set[int] = set()
    chronological: list[datetime] = []
    for epoch in epochs:
        if not isinstance(epoch, dict):
            raise ValueError("ASF burst2stack epoch record is invalid")
        epoch_index = epoch.get("epoch_index")
        absolute_orbit = epoch.get("absolute_orbit")
        if (type(epoch_index) is not int or epoch_index < 0 or epoch_index in seen_indices
                or type(absolute_orbit) is not int or absolute_orbit <= 0 or absolute_orbit in seen_orbits):
            raise ValueError("ASF burst2stack epoch indices/orbits are invalid or ambiguous")
        seen_indices.add(epoch_index)
        seen_orbits.add(absolute_orbit)
        output_dir = Path(epoch.get("output_dir", ""))
        if (not output_dir.is_absolute() or output_dir.is_symlink() or is_junction(output_dir)
                or output_dir.resolve().parent != root or not output_dir.is_dir()):
            raise ValueError("ASF burst2stack epoch output directory is outside its owned stack root")
        scenes = epoch.get("scenes")
        if not isinstance(scenes, list) or len(scenes) != len(required_ids):
            raise ValueError("ASF burst2stack epoch does not have the complete required burst set")
        scene_ids = []
        burst_ids = []
        burst_indexes = []
        epoch_assets: dict[str, dict[str, Any]] = {}
        epoch_time = None
        for scene in scenes:
            if not isinstance(scene, dict):
                raise ValueError("ASF burst2stack scene record is invalid")
            granule = scene.get("granule_id")
            parent = scene.get("parent_slc_id")
            swath = scene.get("subswath")
            polarization = scene.get("polarization")
            burst_index = scene.get("burst_index")
            full_burst_id = scene.get("full_burst_id")
            if (not all(isinstance(value, str) and value for value in
                        (granule, parent, swath, polarization, full_burst_id))
                    or type(burst_index) is not int or burst_index < 0
                    or scene.get("absolute_orbit") != absolute_orbit
                    or scene.get("relative_orbit") != relative_orbit
                    or (platform is not None and scene.get("platform") != platform)
                    or scene.get("direction") != direction
                    or swath != subswath or polarization != stack_polarization):
                raise ValueError("ASF burst2stack scene identity does not match the stack plan")
            full_parts = full_burst_id.split("_")
            if (full_burst_id not in required_ids or len(full_parts) != 3 or not full_parts[0].isdecimal()
                    or not 1 <= int(full_parts[0]) <= 175 or full_parts[2] != swath
                    or not full_parts[1].isdecimal()
                    or granule.split("_")[:3] != ["S1", full_parts[1], swath]):
                raise ValueError("ASF burst2stack full burst ID is invalid")
            scene_ids.append(granule)
            burst_ids.append(full_burst_id)
            burst_indexes.append(burst_index)
            try:
                granule_time = datetime.strptime(granule.split("_")[3], "%Y%m%dT%H%M%S")
                acquired_at = datetime.fromisoformat(scene["acquired_at"].replace("Z", "+00:00"))
            except (IndexError, KeyError, TypeError, ValueError):
                raise ValueError("ASF burst2stack acquisition timestamp is invalid") from None
            if granule_time.date() != acquired_at.date():
                raise ValueError("ASF burst2stack granule and acquisition dates disagree")
            epoch_time = acquired_at if epoch_time is None else min(epoch_time, acquired_at)
            base = f"https://sentinel1-burst.asf.alaska.edu/{parent}/{swath}/{polarization}/{burst_index}"
            for kind, suffix in (("tiff", ".tiff"), ("xml", ".xml")):
                asset_path = Path(scene.get(kind + "_path", ""))
                source_url = scene.get(kind + "_url")
                expected_name = granule + ".tiff" if kind == "tiff" else parent + "_" + polarization + ".xml"
                if (source_url != base + suffix or scene.get(kind + "_filename") != expected_name
                        or not asset_path.is_absolute() or asset_path.is_symlink() or is_junction(asset_path)
                        or not asset_path.is_file() or asset_path.stat().st_size <= 0
                        or type(scene.get(kind + "_bytes")) is not int
                        or asset_path.stat().st_size != scene[kind + "_bytes"]
                        or not any(asset_path.resolve().is_relative_to(root_dir) for root_dir in resolved_roots)
                        or _sha256_file(asset_path) != scene.get(kind + "_sha256")):
                    raise ValueError("ASF burst2stack input asset failed path/hash/source verification")
                epoch_assets[source_url] = {
                    "source_url": source_url, "filename": expected_name, "kind": kind,
                    "bytes": scene[kind + "_bytes"], "sha256": scene[kind + "_sha256"],
                }
        declared_assets = epoch.get("assets")
        if (len(scene_ids) != len(set(scene_ids)) or len(burst_ids) != len(set(burst_ids))
                or len(burst_indexes) != len(set(burst_indexes)) or set(burst_ids) != set(required_ids)
                or not isinstance(declared_assets, list)):
            raise ValueError("ASF burst2stack epoch layout differs from the prepared plan")
        declared_by_url = {}
        for asset in declared_assets:
            if not isinstance(asset, dict) or not isinstance(asset.get("source_url"), str):
                raise ValueError("ASF burst2stack declared asset inventory is invalid")
            if asset["source_url"] in declared_by_url:
                raise ValueError("ASF burst2stack declared asset URL is duplicated")
            declared_by_url[asset["source_url"]] = asset
        if set(declared_by_url) != set(epoch_assets):
            raise ValueError("ASF burst2stack declared assets differ from scene inputs")
        for source_url, expected_asset in epoch_assets.items():
            asset = declared_by_url[source_url]
            if any(asset.get(key) != value for key, value in expected_asset.items()):
                raise ValueError("ASF burst2stack declared asset metadata differs from scene inputs")
            if not isinstance(asset.get("path"), str) or not isinstance(asset.get("cache_hit"), bool):
                raise ValueError("ASF burst2stack declared asset provenance is incomplete")
            for path_value in (asset["path"], asset.get("retained_path")):
                if path_value is None:
                    continue
                asset_path = Path(path_value)
                if (not asset_path.is_absolute() or asset_path.is_symlink() or is_junction(asset_path)
                        or not asset_path.is_file()
                        or not any(asset_path.resolve().is_relative_to(root_dir) for root_dir in resolved_roots)
                        or asset_path.stat().st_size != expected_asset["bytes"]
                        or _sha256_file(asset_path) != expected_asset["sha256"]):
                    raise ValueError("ASF burst2stack declared asset path failed verification")
            path_field, url_field = (("tiff_path", "tiff_url") if expected_asset["kind"] == "tiff"
                                     else ("xml_path", "xml_url"))
            scene_path = next(Path(scene[path_field]) for scene in scenes if scene[url_field] == source_url)
            expected_paths = {Path(asset["path"]).resolve()}
            if asset.get("retained_path") is not None:
                expected_paths.add(Path(asset["retained_path"]).resolve())
            if scene_path.resolve() not in expected_paths:
                raise ValueError("ASF burst2stack scene path is not the declared cached asset")
        if epoch.get("acquired_at") != epoch_time.isoformat():
            raise ValueError("ASF burst2stack epoch timestamp differs from its prepared scenes")
        if epoch_time is None:
            raise ValueError("ASF burst2stack epoch has no timestamp")
        chronological.append(epoch_time)
    if list(epochs) != sorted(epochs, key=lambda item: item["epoch_index"]):
        raise ValueError("ASF burst2stack epochs are not in prepared order")
    if any(right <= left for left, right in zip(chronological, chronological[1:])):
        raise ValueError("ASF burst2stack epoch times are not strictly chronological")
    return plan


def _burst_byte_offsets_from_gdal_tiff(self) -> list[int]:
    """Locate each burst row in GDAL's uncompressed, multi-row-strip TIFF output."""
    from tifffile import TiffFile

    with TiffFile(self.path) as tif:
        if len(tif.pages) != 1:
            raise ValueError("Burst byte offsets require a single-page measurement TIFF")
        page = tif.pages[0]
        if page.compression._name_ != "NONE":
            raise ValueError("Burst byte offsets require uncompressed measurement strips")
        if page.samplesperpixel != 1 or not isinstance(page.bitspersample, int) or page.bitspersample % 8:
            raise ValueError("Burst byte offsets require a byte-addressable single-sample TIFF")
        rows_per_strip = int(page.rowsperstrip)
        if rows_per_strip < 1 or page.imagewidth < 1 or page.imagelength < 1:
            raise ValueError("Measurement TIFF has invalid strip dimensions")
        row_bytes = int(page.imagewidth) * (int(page.bitspersample) // 8)
        offsets = page.dataoffsets
        result = []
        for burst_index, _burst in enumerate(self.burst_infos):
            row = int(self.burst_length) * burst_index
            if row < 0 or row >= page.imagelength:
                raise ValueError("Burst row falls outside the measurement TIFF")
            strip_index, row_in_strip = divmod(row, rows_per_strip)
            if strip_index >= len(offsets):
                raise ValueError("Burst strip offset is absent from the measurement TIFF")
            result.append(int(offsets[strip_index]) + row_in_strip * row_bytes)
        return result

def run_stack(plan_path: Path, work_dir: Path) -> dict[str, Any]:
    """Run the pinned upstream burst2stack API against an exact, metered local plan.

    ASF catalogue search and its unbounded downloader are replaced only inside
    this isolated child process. Upstream burst grouping, validity checks, and
    SAFE construction remain in use.
    """
    plan = _load_stack_plan(plan_path, work_dir)
    _configure_private_geospatial_runtime()
    try:
        version = importlib.metadata.version("burst2safe")
    except importlib.metadata.PackageNotFoundError:
        raise RuntimeError("Bundled burst2safe package is missing") from None
    if version != EXPECTED_UPSTREAM_VERSION:
        raise RuntimeError("Bundled burst2safe version does not match the pinned API")
    patch_duplicate_parent_metadata(version)

    module = importlib.import_module("burst2safe.burst2stack")
    utils = module.utils
    upstream_safe = module.Safe
    try:
        measurement_module = importlib.import_module("burst2safe.measurement")
    except ModuleNotFoundError:
        measurement_module = None
    original_byte_offsets = (measurement_module.Measurement.get_burst_byte_offsets
        if measurement_module is not None else None)
    if measurement_module is not None:
        measurement_module.Measurement.get_burst_byte_offsets = _burst_byte_offsets_from_gdal_tiff
    epochs = {record["absolute_orbit"]: record for record in plan["epochs"]}
    expected_dates = [datetime.fromisoformat(scene["acquired_at"].replace("Z", "+00:00")).date()
                      for record in plan["epochs"] for scene in record["scenes"]]
    expected_start = min(expected_dates)
    expected_end = max(expected_dates)
    expected_tokens = [{"epoch_index": record["epoch_index"]} for record in plan["epochs"]]

    def find_group(rel_orbit, extent, polarizations=None, swaths=None, mode="IW", min_bursts=1,
                   start_date=None, end_date=None, use_relative_orbit=False):
        from shapely.geometry import shape
        wanted_extent = shape(plan["processing_aoi"])
        if (rel_orbit != plan["stack"]["relative_orbit"] or use_relative_orbit is not True
                or polarizations != [plan["stack"]["polarization"]]
                or swaths != [plan["stack"]["subswath"]]
                or mode != plan["mode"] or min_bursts != len(plan["stack"]["required_full_burst_ids"])
                or not hasattr(extent, "equals") or not extent.equals(wanted_extent)
                or start_date is None or end_date is None
                or start_date.date() != expected_start or end_date.date() != expected_end):
            raise ValueError("Upstream burst2stack query differs from the prepared plan")
        return expected_tokens

    def get_burst_infos(tokens, _work_dir):
        if tokens != expected_tokens:
            raise ValueError("Upstream burst2stack attempted to change the prepared epoch selection")
        infos = []
        for epoch in plan["epochs"]:
            for scene in epoch["scenes"]:
                granule_time = datetime.strptime(scene["granule_id"].split("_")[3], "%Y%m%dT%H%M%S")
                infos.append(utils.BurstInfo(
                    granule=scene["granule_id"], slc_granule=scene["parent_slc_id"],
                    swath=scene["subswath"], polarization=scene["polarization"],
                    burst_id=int(scene["full_burst_id"].split("_")[1]),
                    burst_index=scene["burst_index"], direction=scene["direction"],
                    absolute_orbit=scene["absolute_orbit"], relative_orbit=scene["relative_orbit"],
                    date=granule_time, data_url=scene["tiff_url"], data_path=Path(scene["tiff_path"]),
                    metadata_url=scene["xml_url"], metadata_path=Path(scene["xml_path"])))
        return infos

    def download_bursts(infos):
        expected = {(scene["tiff_path"], scene["xml_path"]): scene
                    for epoch in plan["epochs"] for scene in epoch["scenes"]}
        seen = set()
        if len(infos) != sum(len(epoch["scenes"]) for epoch in plan["epochs"]):
            raise ValueError("Upstream burst2stack changed the prepared scene count")
        for info in infos:
            key = (str(info.data_path.resolve()), str(info.metadata_path.resolve()))
            match = next((scene for scene in expected.values()
                          if str(Path(scene["tiff_path"]).resolve()) == key[0]
                          and str(Path(scene["xml_path"]).resolve()) == key[1]), None)
            if match is None:
                raise ValueError("Upstream burst2stack requested an unplanned asset")
            if (info.granule != match["granule_id"] or info.slc_granule != match["parent_slc_id"]
                    or info.swath != match["subswath"] or info.polarization != match["polarization"]
                    or info.burst_id != int(match["full_burst_id"].split("_")[1])
                    or info.burst_index != match["burst_index"]
                    or info.direction != match["direction"]
                    or info.absolute_orbit != match["absolute_orbit"]
                    or info.relative_orbit != match["relative_orbit"]
                    or info.data_url != match["tiff_url"]
                    or info.metadata_url != match["xml_url"]):
                raise ValueError("Upstream burst2stack changed a prepared scene identity")
            if (not info.data_path.is_file() or not info.metadata_path.is_file()
                    or _sha256_file(info.data_path) != match["tiff_sha256"]
                    or _sha256_file(info.metadata_path) != match["xml_sha256"]):
                raise ValueError("Upstream burst2stack inputs changed before assembly")
            if match["granule_id"] in seen:
                raise ValueError("Upstream burst2stack duplicated a prepared scene")
            seen.add(match["granule_id"])
        if seen != {scene["granule_id"] for epoch in plan["epochs"] for scene in epoch["scenes"]}:
            raise ValueError("Upstream burst2stack did not receive the complete selected input set")

    class RoutedSafe(upstream_safe):
        def __init__(self, burst_infos, all_anns=False, work_dir=None):
            if all_anns is not True:
                raise ValueError("Upstream SAFE assembly must retain all annotations")
            orbits = {info.absolute_orbit for info in burst_infos}
            if len(orbits) != 1 or next(iter(orbits)) not in epochs:
                raise ValueError("Upstream SAFE grouping does not identify exactly one planned epoch")
            self._planned_epoch = epochs[next(iter(orbits))]
            expected_granules = {scene["granule_id"] for scene in self._planned_epoch["scenes"]}
            actual_granules = [info.granule for info in burst_infos]
            if len(actual_granules) != len(set(actual_granules)) or set(actual_granules) != expected_granules:
                raise ValueError("Upstream SAFE grouping differs from the exact planned epoch granules")
            target = Path(self._planned_epoch["output_dir"])
            super().__init__(burst_infos, all_anns=all_anns, work_dir=target)

        def create_safe(self):
            raw_safe_path = Path(super().create_safe())
            if raw_safe_path.is_symlink() or is_junction(raw_safe_path):
                raise ValueError("Upstream SAFE assembly returned a linked product")
            safe_path = raw_safe_path.resolve()
            epoch = self._planned_epoch
            output_dir = Path(epoch["output_dir"]).resolve()
            if safe_path.parent != output_dir or safe_path.suffix != ".SAFE" or not safe_path.is_dir():
                raise ValueError("Upstream burst2stack SAFE escaped its planned epoch directory")
            marker = output_dir / "burst2stack-complete.json"
            _atomic_json(marker, {
                "schema_version": "asf-burst2stack-epoch/1", "status": "ASF_BURST2STACK_EPOCH_COMPLETE",
                "plan_hash": plan["plan_hash"], "stack_index": plan["stack_index"],
                "epoch_index": epoch["epoch_index"], "acquisition_id": epoch["acquisition_id"],
                "absolute_orbit": epoch["absolute_orbit"], "safe_name": safe_path.name,
                "runtime_manifest": plan["runtime_manifest"],
                "inputs": sorted(epoch["assets"], key=lambda item: item["source_url"]),
                "granule_ids": [scene["granule_id"] for scene in epoch["scenes"]],
            })
            return safe_path

    originals = (module.find_group, utils.get_burst_infos, module.download_bursts, module.Safe)
    module.find_group = find_group
    utils.get_burst_infos = get_burst_infos
    module.download_bursts = download_bursts
    module.Safe = RoutedSafe
    sys.addaudithook(_deny_network)
    try:
        from shapely.geometry import shape
        output_paths = module.burst2stack(
            extent=shape(plan["processing_aoi"]), rel_orbit=plan["stack"]["relative_orbit"],
            start_date=datetime.strptime(plan["start_date"], "%Y-%m-%d"),
            end_date=datetime.strptime(plan["end_date"], "%Y-%m-%d"),
            polarizations=[plan["stack"]["polarization"]], swaths=[plan["stack"]["subswath"]],
            mode=plan["mode"], min_bursts=len(plan["stack"]["required_full_burst_ids"]),
            all_anns=True, keep_files=True, work_dir=work_dir.resolve())
    finally:
        module.find_group, utils.get_burst_infos, module.download_bursts, module.Safe = originals
        if measurement_module is not None:
            measurement_module.Measurement.get_burst_byte_offsets = original_byte_offsets
    outputs = []
    for epoch in plan["epochs"]:
        marker = Path(epoch["output_dir"]) / "burst2stack-complete.json"
        if marker.is_symlink() or not marker.is_file():
            raise RuntimeError("Upstream burst2stack did not complete every planned epoch")
        record = json.loads(marker.read_text(encoding="utf-8"))
        if record.get("epoch_index") != epoch["epoch_index"] or record.get("plan_hash") != plan["plan_hash"]:
            raise RuntimeError("Upstream burst2stack completion evidence differs from the plan")
        output_dir = Path(epoch["output_dir"]).resolve()
        safe_name = record.get("safe_name")
        if not isinstance(safe_name, str) or not safe_name.endswith(".SAFE"):
            raise RuntimeError("Upstream burst2stack completion marker has an invalid SAFE name")
        safe_path = output_dir / safe_name
        if (safe_path.is_symlink() or is_junction(safe_path) or safe_path.parent != output_dir
                or safe_path.suffix != ".SAFE" or not safe_path.is_dir()):
            raise RuntimeError("Upstream burst2stack completion marker names an invalid SAFE")
        outputs.append({"epoch_index": epoch["epoch_index"], "safe_name": safe_path.name,
                        "safe_path": str(safe_path.resolve())})
    returned_paths = [Path(path).resolve() for path in output_paths]
    expected_paths = [Path(epoch["output_dir"], item["safe_name"]).resolve()
                       for epoch, item in zip(plan["epochs"], outputs, strict=True)]
    if returned_paths != expected_paths:
        raise RuntimeError("Upstream burst2stack returned SAFE paths that differ from the prepared epochs")
    return {"status": "ASF_BURST2STACK_COMPLETE", "upstream_version": version,
            "all_annotations": True, "network_allowed": False, "source_cleanup": False,
            "epoch_indices": [item["epoch_index"] for item in outputs], "outputs": outputs}

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--tree", type=Path)
    source.add_argument("--stack-plan", type=Path)
    parser.add_argument("--work-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = (run_stack(args.stack_plan, args.work_dir) if args.stack_plan is not None
                  else run(args.tree, args.work_dir))
    except Exception as exc:
        print(json.dumps({"status": "FAILED", "error_type": type(exc).__name__}), flush=True)
        return 2
    print(json.dumps(result, ensure_ascii=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
