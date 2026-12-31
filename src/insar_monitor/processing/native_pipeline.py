"""In-process desktop jobs joining the bundled SAR, SBAS and PS components.

The versioned job contract uses explicit local paths and references. SAFE jobs
operate on one common reference grid and keep bursts as separate products.
PS is the bundled independent PS implementation, not a claim of StaMPS parity.
Completion records computational products; scientific acceptance stays false.
"""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import time
from typing import Any, Callable
import zipfile

import numpy as np

from ..artifact_helpers import new_json, protect_output
from ..desktop_jobs import sha256_file

SCHEMA_VERSION = "insar-native-job/1"
RESULT_SCHEMA_VERSION = "insar-native-job-result/1"
IMPLEMENTED = True
_PS_ARRAYS = ("phase_rad", "xy_m", "dates", "topo_phase_per_m", "amplitude",
              "amplitude_dispersion", "lonlat_deg", "point_ids")
_MAX_JSON_BYTES = 1024 * 1024


class NativePipelineError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def _fail(code, message):
    raise NativePipelineError(code, message)


def _json_copy(value):
    """Reject non-JSON Python objects and nonfinite values before doing work."""
    def check(item, depth=0):
        if depth > 32:
            _fail("JOB_INVALID", "JSON nesting exceeds 32 levels")
        if type(item) is dict:
            if any(type(key) is not str for key in item):
                _fail("JOB_INVALID", "JSON object keys must be strings")
            for key, child in item.items():
                if "\0" in key:
                    _fail("JOB_INVALID", "JSON keys cannot contain NUL")
                check(child, depth + 1)
        elif type(item) in (list, tuple):
            for child in item:
                check(child, depth + 1)
        elif type(item) is str:
            if "\0" in item:
                _fail("JOB_INVALID", "JSON text cannot contain NUL")
        elif type(item) is int:
            if not -(2**63) <= item < 2**63:
                _fail("JOB_INVALID", "integers must fit signed 64-bit storage")
        elif type(item) is float:
            if not math.isfinite(item):
                _fail("JOB_INVALID", "JSON numbers must be finite")
        elif item is not None and type(item) is not bool:
            _fail("JOB_INVALID", "use JSON values, not Python objects")
    check(value)
    payload = json.dumps(value, allow_nan=False, ensure_ascii=True)
    if len(payload.encode("ascii")) > _MAX_JSON_BYTES:
        _fail("JOB_TOO_LARGE", "job or manifest JSON exceeds 1 MiB")
    return json.loads(payload)


def _object(value, allowed, required=(), label="object"):
    if type(value) is not dict or set(value) - set(allowed) or set(required) - set(value):
        _fail("JOB_INVALID", f"{label} has missing or unsupported fields")


def _canonical_sha256(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                         allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _validation_profile(kind):
    return "PS_PRODUCT_NUMERICAL/1" if kind in ("ps", "safe_ps", "scene_ps") else "SBAS_PRODUCT_NUMERICAL/1"


def _validation_support_scope(plan, profile):
    """Return the exact predeclared observations and datum used by a protocol."""
    if profile.startswith("PS_"):
        fields = ("point_ids", "reference_point_id", "reference_date")
    else:
        fields = ("grid_id", "pixels", "reference_pixel", "reference_date")
    if not isinstance(plan, dict) or any(key not in plan for key in fields):
        _fail("VALIDATION_PROTOCOL_PLAN_INVALID", "observation plan is missing required support or reference fields")
    return {key: _json_copy(plan[key]) for key in fields}


def _validation_protocol_hashes(*, kind, candidate_sha256, inventory_sha256, policy, plan,
                                input_content_inventory_sha256=None):
    profile = _validation_profile(kind)
    support = _validation_support_scope(plan, profile)
    exclusions = plan.get("predeclared_exclusions", [])
    if exclusions != []:
        _fail("VALIDATION_PROTOCOL_PLAN_INVALID", "explicit exclusions are not supported; freeze the exact selected support instead")
    processing_scope = {"kind": kind, "candidate_specification_sha256": candidate_sha256,
                        "preflight_inventory_sha256": inventory_sha256,
                        "input_content_inventory_sha256": input_content_inventory_sha256}
    return {"support": support, "predeclared_exclusions": exclusions,
        "processing_scope": processing_scope,
        "policy_sha256": _canonical_sha256(policy), "plan_sha256": _canonical_sha256(plan),
        "support_sha256": _canonical_sha256(support),
        "exclusions_sha256": _canonical_sha256(exclusions),
        "processing_scope_sha256": _canonical_sha256(processing_scope)}


def _prepared_input_content_inventory(specification):
    """Hash prepared input bytes and referenced arrays for confirmatory binding only."""
    kind = specification.get("kind") if isinstance(specification, dict) else None
    if kind not in {"ps", "sbas"}:
        return None

    from ..comparison import MAX_PRODUCT_BYTES, _hash_file

    files = []

    def add(role, raw_path):
        path = Path(raw_path)
        if any(parent.is_symlink() for parent in (path, *path.parents)):
            _fail("INPUT_CONTENT_PATH_UNSAFE", f"{role} cannot traverse a symbolic link")
        try:
            resolved = path.resolve(strict=True)
            if not resolved.is_file():
                _fail("INPUT_CONTENT_PATH_INVALID", f"{role} must be a regular file")
            digest, size, _ = _hash_file(resolved, maximum=MAX_PRODUCT_BYTES)
        except NativePipelineError:
            raise
        except Exception as exc:
            raise NativePipelineError("INPUT_CONTENT_UNAVAILABLE", f"cannot bind {role}") from exc
        item = {"role": role, "path": str(resolved), "size_bytes": size, "sha256": digest}
        files.append(item)
        return item

    source = Path(specification["input"])
    add("input", source)
    if kind == "ps" and source.suffix.lower() == ".json":
        manifest = _read_json(source)
        arrays = manifest.get("arrays") if isinstance(manifest, dict) else None
        if type(arrays) is not dict or set(arrays) - set(_PS_ARRAYS):
            _fail("PS_INPUT_INVALID", "PS manifest requires canonical array path fields")
        for name, relative in sorted(arrays.items()):
            array_path = _owned(source.parent, relative)
            if array_path.suffix.lower() != ".npy":
                _fail("PS_INPUT_INVALID", "PS manifest arrays must be .npy files")
            add(f"ps_array:{name}", array_path)
    geometry_contract = _prepared_input_geometry_contract(specification)
    if geometry_contract is not None:
        geometry_entries = []
        single = geometry_contract.get("geometry_asset")
        if isinstance(single, dict):
            geometry_entries.append(single)
        multiple = geometry_contract.get("geometry_assets")
        if isinstance(multiple, list):
            geometry_entries.extend(multiple)
        for index, asset in enumerate(geometry_entries):
            if not isinstance(asset, dict):
                _fail("INPUT_CONTENT_ASSET_INVALID", "prepared geometry asset entries must be objects")
            expected_sha = asset.get("sha256")
            if type(expected_sha) is not str or not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
                _fail("INPUT_CONTENT_ASSET_INVALID", "prepared geometry assets require a SHA-256 identity")
            declared_bytes = asset.get("bytes", asset.get("size_bytes"))
            if declared_bytes is not None and (type(declared_bytes) is not int or declared_bytes < 1):
                _fail("INPUT_CONTENT_ASSET_INVALID", "prepared geometry asset byte sizes must be positive integers")
            candidates = []
            raw_path = asset.get("path") or asset.get("path_relative_to_input") or asset.get("path_relative_to_job")
            if isinstance(raw_path, str) and raw_path and "\0" not in raw_path:
                selected_path = Path(raw_path)
                if selected_path.is_absolute():
                    candidates.append(selected_path)
                else:
                    if any(part in {".", ".."} for part in selected_path.parts):
                        _fail("INPUT_CONTENT_ASSET_INVALID", "prepared geometry asset paths cannot traverse parent directories")
                    candidates.extend(parent / selected_path for parent in source.parents[:5])
                    candidates.append(source.parent / selected_path)
            name = asset.get("name")
            if (isinstance(name, str) and name and "\0" not in name
                    and not Path(name).is_absolute() and Path(name).name == name
                    and name not in {".", ".."}):
                candidates.append(source.parent / name)
            existing = next((candidate for candidate in candidates if candidate.exists()), None)
            if existing is None:
                _fail("INPUT_CONTENT_ASSET_UNAVAILABLE", "a prepared geometry asset declared by the input is unavailable")
            item = add(f"geometry_asset:{index}", existing)
            if item["sha256"] != expected_sha or (declared_bytes is not None and item["size_bytes"] != declared_bytes):
                _fail("INPUT_CONTENT_ASSET_CHANGED", "prepared geometry asset bytes disagree with the input contract")
    for index, path in enumerate(specification.get("parameters", {}).get("correction_files", [])):
        add(f"correction:{index}", path)
    files.sort(key=lambda item: (item["role"], item["path"]))
    return {"schema_version": "insar-prepared-input-content-inventory/1", "files": files}


def _prepared_input_geometry_contract(specification):
    """Read only the bounded geometry/time metadata that can name external assets."""
    source = Path(specification["input"])
    kind = specification.get("kind")
    if kind == "sbas":
        if source.suffix.lower() not in {".h5", ".hdf5"}:
            return None
        try:
            import h5py
            if not h5py.is_hdf5(source):
                return None
            with h5py.File(source, "r") as handle:
                raw = handle.attrs.get("NATIVE_GEOMETRY_TIME_CONTRACT_JSON")
            if raw is None:
                return None
            contract = _parse_json(raw)
        except NativePipelineError:
            raise
        except Exception as exc:
            raise NativePipelineError("INPUT_CONTENT_ASSET_INVALID", "prepared SBAS geometry/time metadata is unreadable") from exc
        return contract
    if kind != "ps":
        return None
    try:
        if source.suffix.lower() in {".h5", ".hdf5"}:
            import h5py
            if not h5py.is_hdf5(source):
                return None
            with h5py.File(source, "r") as handle:
                raw = handle.attrs.get("manifest_json")
            if raw is None:
                return None
            manifest = _parse_json(raw)
        elif source.suffix.lower() == ".npz":
            with np.load(source, allow_pickle=False) as handle:
                if "manifest_json" not in handle:
                    return None
                manifest = _parse_json(str(handle["manifest_json"]))
        else:
            manifest = _read_json(source)
    except NativePipelineError:
        raise
    except Exception as exc:
        raise NativePipelineError("INPUT_CONTENT_ASSET_INVALID", "prepared PS geometry/time metadata is unreadable") from exc
    metadata = manifest.get("metadata") if isinstance(manifest, dict) else None
    if not isinstance(metadata, dict):
        return None
    contract = metadata.get("geometry_time_contract")
    if contract is not None and not isinstance(contract, dict):
        _fail("INPUT_CONTENT_ASSET_INVALID", "prepared PS geometry/time contract must be an object")
    return contract


def _verify_current_prepared_input_content(specification):
    protocol = specification.get("validation_protocol")
    expected = protocol.get("input_content_inventory") if isinstance(protocol, dict) else None
    if expected is None:
        return None
    try:
        observed = _prepared_input_content_inventory(specification)
    except NativePipelineError as exc:
        _fail("VALIDATION_PROTOCOL_INPUT_CHANGED", str(exc))
    if observed != expected:
        _fail("VALIDATION_PROTOCOL_INPUT_CHANGED",
              "Prepared input, manifest arrays or correction bytes differ from the preregistered content inventory")
    return expected


def _verify_recorded_prepared_input_content(specification, records, job):
    expected = _verify_current_prepared_input_content(specification)
    if expected is None:
        return
    by_path = {str(Path(record["path"]).resolve(strict=True)): record for record in records}
    for entry in expected["files"]:
        record = by_path.get(entry["path"])
        if record is None:
            record = _record(entry["path"], job)
            records.append(record)
            by_path[entry["path"]] = record
        if record.get("sha256") != entry["sha256"] or record.get("bytes") != entry["size_bytes"]:
            _fail("VALIDATION_PROTOCOL_INPUT_CHANGED",
                  f"The processing input identity differs from the bound bytes for {entry['role']}")


def _verify_input_content_inventory_shape(value, kind):
    if kind not in {"ps", "sbas"}:
        if value is not None:
            _fail("VALIDATION_PROTOCOL_INVALID", "only prepared PS/SBAS protocols may declare input content")
        return None
    if (type(value) is not dict or set(value) != {"schema_version", "files"}
            or value.get("schema_version") != "insar-prepared-input-content-inventory/1"
            or type(value.get("files")) is not list or not value["files"]):
        _fail("VALIDATION_PROTOCOL_INVALID", "prepared PS/SBAS protocols require a content inventory")
    roles = []
    for entry in value["files"]:
        if (type(entry) is not dict or set(entry) != {"role", "path", "size_bytes", "sha256"}
                or type(entry.get("role")) is not str or not entry["role"]
                or type(entry.get("path")) is not str or not Path(entry["path"]).is_absolute()
                or type(entry.get("size_bytes")) is not int or entry["size_bytes"] < 1
                or type(entry.get("sha256")) is not str
                or not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])):
            _fail("VALIDATION_PROTOCOL_INVALID", "prepared input content entries need absolute paths, byte sizes and SHA-256")
        roles.append(entry["role"])
    ordered = sorted(value["files"], key=lambda item: (item["role"], item["path"]))
    if value["files"] != ordered or roles.count("input") != 1:
        _fail("VALIDATION_PROTOCOL_INVALID", "prepared input content entries must be sorted and contain one primary input")
    return _canonical_sha256(value)


def _canonical_utc(value, field):
    if type(value) is not str or len(value) > 40:
        _fail("VALIDATION_PROTOCOL_INVALID", f"{field} must be a canonical UTC instant")
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if instant.tzinfo is None or instant.utcoffset() != timezone.utc.utcoffset(instant):
            raise ValueError("UTC offset required")
        canonical = instant.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    except (ValueError, OverflowError) as exc:
        raise NativePipelineError("VALIDATION_PROTOCOL_INVALID", f"{field} must be a canonical UTC instant") from exc
    if value != canonical:
        _fail("VALIDATION_PROTOCOL_INVALID", f"{field} must use canonical microsecond UTC form")
    return instant.astimezone(timezone.utc)


def verify_validation_protocol(specification):
    """Verify a protocol's immutable binding to one normalized native request."""
    if type(specification) is not dict:
        _fail("VALIDATION_PROTOCOL_INVALID", "native specification must be an object")
    protocol = specification.get("validation_protocol")
    if protocol is None:
        return None
    fields = {"schema_version", "protocol_id", "profile", "bound_at_utc",
        "candidate_specification_sha256", "preflight_inventory_sha256",
        "input_content_inventory", "input_content_inventory_sha256", "policy", "plan",
        "policy_sha256", "plan_sha256", "support", "support_sha256",
        "predeclared_exclusions", "exclusions_sha256", "processing_scope",
        "processing_scope_sha256", "protocol_sha256"}
    if type(protocol) is not dict or set(protocol) != fields:
        _fail("VALIDATION_PROTOCOL_INVALID", "validation_protocol has missing or unsupported fields")
    kind = specification.get("kind")
    if protocol.get("schema_version") != "insar-validation-protocol/2":
        _fail("VALIDATION_PROTOCOL_INVALID", "schema_version must be insar-validation-protocol/2")
    if (type(protocol.get("protocol_id")) is not str or not protocol["protocol_id"].strip()
            or len(protocol["protocol_id"]) > 128 or "\0" in protocol["protocol_id"]):
        _fail("VALIDATION_PROTOCOL_INVALID", "protocol_id must be nonempty text of at most 128 characters")
    expected_profile = _validation_profile(kind)
    if protocol.get("profile") != expected_profile:
        _fail("VALIDATION_PROTOCOL_INVALID", "validation profile does not match the final product kind")
    _canonical_utc(protocol.get("bound_at_utc"), "bound_at_utc")
    policy = protocol.get("policy")
    if (type(policy) is not dict or set(policy) != {"schema_version", "velocity_tolerance_mm_year",
            "displacement_tolerance_mm", "min_common_points", "frozen_at_utc"}
            or policy.get("schema_version") != "insar-numerical-policy/1"):
        _fail("VALIDATION_PROTOCOL_INVALID", "protocol policy must use the exact insar-numerical-policy/1 fields")
    for field in ("velocity_tolerance_mm_year", "displacement_tolerance_mm"):
        value = policy.get(field)
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            _fail("VALIDATION_PROTOCOL_INVALID", f"policy.{field} must be finite and nonnegative")
    minimum = policy.get("min_common_points")
    if type(minimum) is not int or not 2 <= minimum <= 100_000:
        _fail("VALIDATION_PROTOCOL_INVALID", "policy.min_common_points is outside its bounded integer range")
    frozen_at = _canonical_utc(policy.get("frozen_at_utc"), "policy.frozen_at_utc")
    bound_at = _canonical_utc(protocol["bound_at_utc"], "bound_at_utc")
    if frozen_at > bound_at:
        _fail("VALIDATION_PROTOCOL_INVALID", "policy must be frozen no later than protocol binding")
    plan = protocol.get("plan")
    expected_plan = "insar-observation-plan/1" if expected_profile.startswith("PS_") else "insar-sbas-observation-plan/1"
    if type(plan) is not dict or plan.get("schema_version") != expected_plan:
        _fail("VALIDATION_PROTOCOL_INVALID", f"protocol plan must use {expected_plan}")
    body = dict(specification)
    body.pop("validation_protocol", None)
    body_hash = _canonical_sha256(body)
    if protocol.get("candidate_specification_sha256") != body_hash:
        _fail("VALIDATION_PROTOCOL_SCOPE_MISMATCH", "protocol no longer binds this exact normalized candidate specification")
    inventory_hash = protocol.get("preflight_inventory_sha256")
    if type(inventory_hash) is not str or not re.fullmatch(r"[0-9a-f]{64}", inventory_hash):
        _fail("VALIDATION_PROTOCOL_INVALID", "preflight_inventory_sha256 must be a SHA-256 digest")
    input_content_inventory = protocol.get("input_content_inventory")
    observed_content_inventory_sha256 = _verify_input_content_inventory_shape(input_content_inventory, kind)
    input_content_inventory_sha256 = protocol.get("input_content_inventory_sha256")
    if input_content_inventory_sha256 != observed_content_inventory_sha256:
        _fail("VALIDATION_PROTOCOL_HASH_MISMATCH", "prepared input content inventory changed after binding")
    # JavaScript JSON.stringify writes an integral number such as 1.0 as 1.
    # Canonicalize the numeric policy fields before hashing so an immutable
    # protocol survives the browser's JSON round trip without weakening value checks.
    hash_policy = dict(policy)
    hash_policy["velocity_tolerance_mm_year"] = float(policy["velocity_tolerance_mm_year"])
    hash_policy["displacement_tolerance_mm"] = float(policy["displacement_tolerance_mm"])
    hashes = _validation_protocol_hashes(kind=kind, candidate_sha256=body_hash,
        inventory_sha256=inventory_hash, policy=hash_policy, plan=plan,
        input_content_inventory_sha256=input_content_inventory_sha256)
    for name, expected in hashes.items():
        if protocol.get(name) != expected:
            _fail("VALIDATION_PROTOCOL_HASH_MISMATCH", f"validation protocol {name} changed after binding")
    protocol_body = {key: value for key, value in protocol.items() if key != "protocol_sha256"}
    protocol_body["policy"] = hash_policy
    if protocol.get("protocol_sha256") != _canonical_sha256(protocol_body):
        _fail("VALIDATION_PROTOCOL_HASH_MISMATCH", "protocol contents changed after binding")
    return _json_copy(protocol)


def _apply_validation_protocol(specification, normalized):
    if "validation_protocol" not in specification:
        return normalized
    normalized["validation_protocol"] = _json_copy(specification["validation_protocol"])
    verify_validation_protocol(normalized)
    return normalized


def _input_path(value, *, directory=False):
    if type(value) is not str or not value or "\0" in value:
        _fail("INPUT_PATH_INVALID", "input paths must be nonempty absolute strings")
    path = Path(value)
    try:
        if not path.is_absolute():
            _fail("INPUT_PATH_INVALID", "input paths must be absolute")
        resolved = path.resolve(strict=True)
        if not (resolved.is_dir() if directory else resolved.is_file()):
            _fail("INPUT_PATH_INVALID", "input has the wrong file/directory type")
        return str(resolved)
    except (OSError, ValueError) as exc:
        if isinstance(exc, NativePipelineError):
            raise
        raise NativePipelineError("INPUT_PATH_INVALID", f"cannot open input {path.name}") from exc


def _safe_path(value):
    if isinstance(value, str) and value.lower().endswith(".zip"):
        from isce2_s1.archive_safe_reader import SafeArchive
        try:
            path = _input_path(value)
            SafeArchive(value)
            return path
        except (OSError, ValueError) as exc:
            _fail("INPUT_PATH_INVALID", f"Cannot open SAFE ZIP: {exc}")
    return _input_path(value, directory=True)


def _archive_details(plan, acquisitions):
    from isce2_s1.archive_safe_reader import ArchiveMember
    archives = []
    deferred_layout = False
    for _, swath, *_ in acquisitions:
        if isinstance(swath.annotation, ArchiveMember):
            tiff = swath.bursts[0].measurement
            deferred_layout |= tiff.entry.method == 8 and tiff.cache is None
            archives.append({"source": tiff.source(), "access": tiff.access(),
                             "cache_bytes_if_selected": tiff.entry.size if tiff.entry.method else 0})
    if archives:
        # Runtime cache hits must not alter the frozen scientific inventory.
        plan["safe_archives"] = archives
        plan["resource_estimate"]["safe_cache_bytes_upper_bound"] = sum(
            item["cache_bytes_if_selected"] for item in archives)
        if deferred_layout:
            plan["warnings"].append({"code": "ZIP_TIFF_LAYOUT_DEFERRED", "message":
                "Compressed ZIP TIFF layout and strip bounds are fully verified by the worker before processing"})


def _point_id(value, label="point ID"):
    if type(value) is int:
        if abs(value) > 2**53 - 1:
            _fail("POINT_ID_UNSAFE_NUMBER", f"{label} above 2^53-1 must be supplied as a decimal string")
        parsed = value
    elif type(value) is str and re.fullmatch(r"-?(0|[1-9][0-9]*)", value, flags=re.ASCII):
        parsed = int(value, 10)
    else:
        _fail("POINT_ID_INVALID", f"{label} must be an exact decimal integer or string")
    if not -(2**63) <= parsed < 2**63:
        _fail("POINT_ID_RANGE", f"{label} must fit signed int64")
    return parsed


def _ids(values, label):
    if type(values) is not list:
        _fail("JOB_INVALID", f"{label} must contain unique signed int64 IDs")
    parsed = [_point_id(value, label) for value in values]
    if len(set(parsed)) != len(parsed):
        _fail("JOB_INVALID", f"{label} must contain unique signed int64 IDs")
    return [str(value) for value in parsed]


def _date(value):
    if type(value) is not str or len(value) != 8 or not value.isascii() or not value.isdigit():
        _fail("DATE_INVALID", "SAFE dates must use YYYYMMDD")
    try:
        datetime.strptime(value, "%Y%m%d")
    except ValueError as exc:
        raise NativePipelineError("DATE_INVALID", "invalid SAFE calendar date") from exc
    return value


def _parameters(value, kind):
    if type(value) is not dict:
        _fail("CONFIG_INVALID", "parameters must be a JSON object")
    try:
        if kind == "sbas":
            from .native_sbas_workflow import NativeSBASConfig
            value = dict(value)
            if "correction_files" in value:
                if type(value["correction_files"]) is not list:
                    _fail("CONFIG_INVALID", "correction_files must be an array")
                value["correction_files"] = [_input_path(p) for p in value["correction_files"]]
            result = NativeSBASConfig(**value)
        else:
            from psinsar.pipeline import PipelineConfig
            parameters = dict(value)
            if parameters.get("reference_point_id") is not None:
                parameters["reference_point_id"] = _point_id(parameters["reference_point_id"], "reference_point_id")
            result = PipelineConfig.from_dict(parameters)
        normalized = _json_copy(asdict(result))
        if kind == "ps" and normalized.get("reference_point_id") is not None:
            normalized["reference_point_id"] = str(normalized["reference_point_id"])
        return normalized
    except (TypeError, ValueError, OverflowError) as exc:
        if isinstance(exc, NativePipelineError):
            raise
        raise NativePipelineError("CONFIG_INVALID", str(exc)) from exc


def _ps_execution(value=None):
    """Normalize the host's standard or memory-bounded tiled PS execution."""
    from psinsar.tiling import TileConfig
    raw = {"mode": "standard"} if value is None else value
    _object(raw, {"mode", "tile_config"}, {"mode"}, "ps_execution")
    if raw["mode"] not in ("standard", "tiled"):
        _fail("PS_EXECUTION_INVALID", "ps_execution.mode must be standard or tiled")
    if raw["mode"] == "standard":
        if "tile_config" in raw:
            _fail("PS_EXECUTION_INVALID", "tile_config is supported only for tiled PS execution")
        return {"mode": "standard"}
    try:
        tile = TileConfig.from_dict(raw.get("tile_config", {}))
    except (TypeError, ValueError) as exc:
        raise NativePipelineError("PS_TILE_CONFIG_INVALID", str(exc)) from exc
    return {"mode": "tiled", "tile_config": _json_copy(asdict(tile))}


def validate_native_job(spec: dict[str, Any], *, allow_missing_esd_prior: bool = False) -> dict[str, Any]:
    """Validate/normalize a local ``insar-native-job/1`` without processing data.

    ``sbas`` and ``ps`` take input + parameters. ``safe_sbas`` and ``safe_ps``
    take acquisitions (SAFE directories and optional orbit files), DEM,
    reference_date, pair_config and an explicit per-burst configuration map.
    Both SAFE methods optionally accept pixel_roi on the common reference grid.
    SAFE PS also requires points={window: null|[y0,y1,x0,x1], stride:[dy,dx]}
    and reference_point_id, whose identity is row*full_grid_width+column.
    No network access, input sample reads, shell commands or output creation.
    """
    spec = _json_copy(spec)
    if type(spec) is not dict or spec.get("schema_version") != SCHEMA_VERSION:
        _fail("JOB_SCHEMA_INVALID", f"schema_version must be {SCHEMA_VERSION}")
    kind = spec.get("kind")
    if kind not in ("sbas", "ps", "safe_sbas", "safe_ps", "scene_sbas", "scene_ps", "safe_coreg"):
        _fail("JOB_KIND_INVALID", "choose sbas, ps, safe_sbas, safe_ps, safe_coreg, scene_sbas or scene_ps")
    seconds = spec.get("timeout_seconds", 3600.0)
    if type(seconds) not in (int, float) or not 0 < seconds <= 7 * 86400:
        _fail("TIMEOUT_INVALID", "timeout_seconds must be positive and at most seven days")
    result = {"schema_version": SCHEMA_VERSION, "kind": kind, "timeout_seconds": float(seconds)}
    common = {"schema_version", "kind", "timeout_seconds", "validation_protocol"}
    if kind in ("scene_sbas", "scene_ps"):
        allowed = common | {"preparation_manifests", "acquisition_paths", "asset_root", "dem",
            "pair_config", "grid", "mosaic_config", "pairs", "connections", "atmospheric_files",
            "qualification_policy", "qualification_evidence", "parameters", "ps_execution", "ps_points",
            "stable_control_ids", "scene_request", "scene_build_digest"}
        _object(spec, allowed, ("preparation_manifests", "acquisition_paths", "asset_root", "dem",
            "pair_config", "grid", "mosaic_config", "parameters"), "scene job")
        preparations = spec["preparation_manifests"]
        if (type(preparations) is not dict or not preparations
                or any(name not in {"IW1", "IW2", "IW3"} for name in preparations)):
            _fail("SCENE_PREPARATIONS", "preparation_manifests must map selected IW names to verified manifest paths")
        result["preparation_manifests"] = {name: _input_path(path) for name, path in sorted(preparations.items())}
        acquisition_paths = spec["acquisition_paths"]
        if type(acquisition_paths) is not dict or set(acquisition_paths) != set(preparations):
            _fail("SCENE_ACQUISITION_PATHS", "acquisition_paths must map exactly the prepared subswaths")
        result["acquisition_paths"] = {}
        for swath, acquisitions in sorted(acquisition_paths.items()):
            if type(acquisitions) is not dict or not acquisitions:
                _fail("SCENE_ACQUISITION_PATHS", "Each prepared subswath needs acquisition paths")
            result["acquisition_paths"][swath] = {}
            for acquisition_id, paths in sorted(acquisitions.items()):
                _object(paths, {"safe", "orbit"}, ("safe",), "scene acquisition path")
                normalized_paths = {"safe": _safe_path(paths["safe"])}
                if "orbit" in paths:
                    normalized_paths["orbit"] = _input_path(paths["orbit"])
                result["acquisition_paths"][swath][acquisition_id] = normalized_paths
        roots = spec["asset_root"]
        if isinstance(roots, str):
            result["asset_root"] = _input_path(roots, directory=True)
        elif type(roots) is dict and set(roots) == set(preparations):
            result["asset_root"] = {name: _input_path(path, directory=True) for name, path in sorted(roots.items())}
        else:
            _fail("ASSET_ROOT_INVALID", "asset_root must be one directory or an exact mapping of prepared subswaths")
        result["dem"] = _input_path(spec["dem"])
        try:
            from isce2_s1.mosaic import GeoGrid, MosaicConfig
            from isce2_s1.pipeline import PairConfig
            if type(spec["pair_config"]) is not dict:
                _fail("CONFIG_INVALID", "pair_config must be a JSON object")
            pair = PairConfig(**({"retain_ecef": False} | spec["pair_config"]))
            pair.validate()
            if pair.selected_bursts is not None:
                _fail("PREPARED_SCOPE_MISMATCH", "Scene jobs require complete prepared burst layouts")
            if not pair.unwrap:
                _fail("UNWRAPPING_REQUIRED", "Scene SBAS and PS exports require unwrap=true")
            result["pair_config"] = _json_copy(asdict(pair))
            if pair.esd_prior is not None:
                from isce2_s1.esd_prior import normalize_esd_prior
                result["pair_config"]["esd_prior"] = normalize_esd_prior(pair.esd_prior)
                evidence_path = result["pair_config"]["esd_prior"].get("source", {}).get("evidence_path")
                if evidence_path:
                    result["pair_config"]["esd_prior"]["source"]["evidence_path"] = _input_path(evidence_path)
            if type(spec["grid"]) is not dict:
                _fail("SCENE_GRID_INVALID", "grid must be an explicit WGS84 GeoGrid object")
            grid = GeoGrid(**spec["grid"])
            grid.validate()
            result["grid"] = _json_copy(asdict(grid))
            if kind == "scene_ps":
                from .isce2_scene_embedded import _scene_ps_points
                result["ps_points"] = _scene_ps_points(spec.get("ps_points"), grid)
            elif "ps_points" in spec:
                _fail("PS_POINT_SELECTION", "ps_points is supported only for scene_ps jobs")
            if type(spec["mosaic_config"]) is not dict:
                _fail("SCENE_CONFIG", "mosaic_config must be a JSON object")
            mosaic = MosaicConfig(**spec["mosaic_config"])
            mosaic.validate(grid)
            result["mosaic_config"] = _json_copy(asdict(mosaic))
        except (TypeError, ValueError, AttributeError) as exc:
            if isinstance(exc, NativePipelineError):
                raise
            raise NativePipelineError(getattr(exc, "code", "SCENE_CONFIG"), str(exc)) from exc
        kind_method = "sbas" if kind == "scene_sbas" else "ps"
        result["parameters"] = _parameters(spec["parameters"], kind_method)
        if kind == "scene_ps":
            if result["parameters"].get("reference_point_id") is None:
                _fail("REFERENCE_REQUIRED", "Scene PS requires an explicit reference_point_id in the common grid")
            result["ps_execution"] = _ps_execution(spec.get("ps_execution"))
            if "stable_control_ids" in spec:
                result["stable_control_ids"] = _ids(spec["stable_control_ids"], "stable_control_ids")
            if "connections" in spec or "pairs" in spec:
                _fail("NETWORK_INVALID", "scene_ps always builds its measured reference-star network; omit pairs and connections")
        elif "ps_execution" in spec or "stable_control_ids" in spec:
            _fail("PS_CONFIG_INVALID", "ps_execution and stable_control_ids are supported only for scene_ps")
        if "pairs" in spec:
            if "connections" in spec or type(spec["pairs"]) is not list or not spec["pairs"]:
                _fail("NETWORK_INVALID", "Supply a nonempty pairs list or connections, not both")
            pairs = []
            for edge in spec["pairs"]:
                if type(edge) is not list or len(edge) != 2:
                    _fail("NETWORK_INVALID", "Every scene pair needs two YYYYMMDD dates")
                edge = [_date(value) for value in edge]
                if edge[0] >= edge[1] or edge in pairs:
                    _fail("NETWORK_INVALID", "Scene pairs must be unique and chronological")
                pairs.append(edge)
            result["pairs"] = pairs
        elif kind == "scene_sbas" and "connections" in spec:
            connections = spec["connections"]
            if type(connections) is not int or connections < 1:
                _fail("NETWORK_INVALID", "connections must be a positive integer")
            result["connections"] = connections
        if "atmospheric_files" in spec:
            if type(spec["atmospheric_files"]) is not dict:
                _fail("SCENE_ATMOSPHERE_SCOPE", "atmospheric_files must map dates to local files")
            result["atmospheric_files"] = {date: _input_path(path) for date, path in sorted(spec["atmospheric_files"].items())}
        for name in ("qualification_policy", "qualification_evidence"):
            if name in spec:
                result[name] = _input_path(spec[name])
        if "scene_request" in spec:
            if type(spec["scene_request"]) is not dict:
                _fail("SCENE_PREPARATION_INVALID", "scene_request must be a JSON object generated by this installed host")
            result["scene_request"] = _json_copy(spec["scene_request"])
        if "scene_build_digest" in spec:
            if type(spec["scene_build_digest"]) is not str or not re.fullmatch(r"[0-9a-f]{64}", spec["scene_build_digest"]):
                _fail("ENGINE_BUILD_MISMATCH", "scene_build_digest must be a SHA-256 string")
            result["scene_build_digest"] = spec["scene_build_digest"]
        return _apply_validation_protocol(spec, result)
    if kind in ("sbas", "ps"):
        allowed = common | {"input", "parameters", "input_format" if kind == "sbas" else "stable_control_ids"}
        if kind == "ps":
            allowed.add("ps_execution")
        _object(spec, allowed, ("input", "parameters"), "prepared job")
        input_value = spec["input"]
        # A canonical PS directory is represented by its explicit manifest.
        if kind == "ps" and isinstance(input_value, str) and Path(input_value).is_dir():
            input_value = str(Path(input_value) / "stack.json")
        result["input"] = _input_path(input_value)
        result["parameters"] = _parameters(spec["parameters"], kind)
        if kind == "sbas":
            fmt = spec.get("input_format", "native")
            if fmt not in ("native", "mintpy"):
                _fail("INPUT_FORMAT_INVALID", "choose native or mintpy")
            result["input_format"] = fmt
        else:
            result["ps_execution"] = _ps_execution(spec.get("ps_execution"))
            if Path(result["input"]).suffix.lower() not in (".h5", ".hdf5", ".npz", ".json"):
                _fail("INPUT_FORMAT_INVALID", "PS input must be canonical HDF5, NPZ or stack.json")
            if "stable_control_ids" in spec:
                result["stable_control_ids"] = _ids(spec["stable_control_ids"], "stable_control_ids")
            _prepared_ps_temporal_preflight(result["input"], result["parameters"], result["ps_execution"])
        return _apply_validation_protocol(spec, result)
    allowed_safe = common | {"pixel_roi", "acquisitions", "dem", "reference_date", "pair_config", "bursts", "pairs", "connections", "qualification_policy", "qualification_request", "auto_fetch_precise_orbits"}
    if kind == "safe_coreg":
        allowed_safe -= {"pairs", "connections", "validation_protocol"}
    elif "coreg_source" in spec:
        allowed_safe.add("coreg_source")
        link = spec["coreg_source"]
        if (type(link) is not dict or set(link) != {"job_id", "manifest_sha256"}
                or not all(isinstance(link[k], str) and re.fullmatch(f"[a-f0-9]{{{n}}}", link[k])
                           for k, n in (("job_id", 32), ("manifest_sha256", 64)))):
            _fail("COREG_SOURCE_INVALID", "Expected a confirmed preparation ID and manifest digest")
        result["coreg_source"] = link
    auto_fetch_precise_orbits = spec.get("auto_fetch_precise_orbits", False)
    if type(auto_fetch_precise_orbits) is not bool:
        _fail("AUTO_ORBIT_CONFIG", "auto_fetch_precise_orbits must be boolean")
    if auto_fetch_precise_orbits and spec.get("validation_protocol") is not None:
        _fail("AUTO_ORBIT_PROTOCOL_CONFLICT",
              "Fetch and freeze exact POEORB inputs before binding a validation protocol")
    if kind == "safe_ps":
        allowed_safe.add("ps_execution")
    _object(spec, allowed_safe,
            ("acquisitions", "dem", "reference_date", "pair_config", "bursts"), "SAFE job")
    if kind == "safe_ps":
        result["ps_execution"] = _ps_execution(spec.get("ps_execution"))
    if "pixel_roi" in spec:
        from isce2_s1.pixel_roi import normalize_roi
        from isce2_s1.errors import ProcessingError
        try:
            result["pixel_roi"] = normalize_roi(spec["pixel_roi"])
        except ProcessingError as exc:
            _fail(exc.code, str(exc))
    acquisitions = spec["acquisitions"]
    if type(acquisitions) is not list or len(acquisitions) < (4 if kind == "safe_ps" else 2):
        _fail("ACQUISITIONS_INVALID", "SAFE SBAS and coregistration require two or more acquisitions; SAFE PS needs at least four")
    result["acquisitions"] = []
    for item in acquisitions:
        _object(item, ("safe", "orbit"), ("safe",), "acquisition")
        normalized = {"safe": _safe_path(item["safe"])}
        if "orbit" in item:
            normalized["orbit"] = _input_path(item["orbit"])
        result["acquisitions"].append(normalized)
    if len({x["safe"] for x in result["acquisitions"]}) != len(acquisitions):
        _fail("ACQUISITIONS_INVALID", "SAFE input directories must be distinct")
    acquisition_dates = []
    if kind == "safe_ps":
        acquisition_dates = [_safe_epoch_date(item["safe"]) for item in result["acquisitions"]]
    if kind == "safe_ps" and len(set(acquisition_dates)) != len(acquisition_dates):
        _fail("ACQUISITION_EPOCH_DUPLICATE",
              "SAFE inputs contain duplicate YYYYMMDD acquisition epochs; slices of one date are not independent observations")
    result["dem"] = _input_path(spec["dem"])
    if auto_fetch_precise_orbits:
        result["auto_fetch_precise_orbits"] = True
    result["reference_date"] = _date(spec["reference_date"])
    try:
        from isce2_s1.pipeline import PairConfig
        if type(spec["pair_config"]) is not dict:
            _fail("CONFIG_INVALID", "pair_config must be a JSON object")
        pair = PairConfig(**({"retain_ecef": False} | spec["pair_config"]))
        pair.validate()
        result["pair_config"] = _json_copy(asdict(pair))
    except (TypeError, ValueError, AttributeError) as exc:
        if isinstance(exc, NativePipelineError):
            raise
        if getattr(exc, "code", None):
            raise NativePipelineError(exc.code, str(exc)) from exc
        raise NativePipelineError("CONFIG_INVALID", str(exc)) from exc
    if kind == "safe_coreg" and pair.unwrap:
        _fail("COREG_ONLY", "Unwrapping belongs to the later analysis")
    if kind == "safe_sbas" and not pair.unwrap:
        _fail("UNWRAPPING_REQUIRED", "SAFE SBAS requires pair_config.unwrap=true")
    if pair.coregistration == "esd" and pair.esd_prior is None and pair.esd_prior_mode != "auto" and not allow_missing_esd_prior:
        _fail("ESD_PRIOR_MISSING", "ESD jobs require a declared acquisition-bound prior; choose geometry to disable ESD explicitly")
    if pair.esd_prior is not None:
        from isce2_s1.esd_prior import normalize_esd_prior
        result["pair_config"]["esd_prior"] = normalize_esd_prior(pair.esd_prior)
        evidence_path = result["pair_config"]["esd_prior"]["source"].get("evidence_path")
        if evidence_path:
            result["pair_config"]["esd_prior"]["source"]["evidence_path"] = _input_path(evidence_path)
    if "qualification_policy" in spec:
        result["qualification_policy"] = _input_path(spec["qualification_policy"])
    if "qualification_request" in spec:
        if "qualification_policy" not in result:
            _fail("QUALIFICATION_POLICY_MISSING", "A frozen qualification_request requires qualification_policy")
        request = spec["qualification_request"]
        _object(request, {"schema_version", "policy_id", "policy_sha256", "required_capabilities", "prepared_utc", "scope"},
                {"schema_version", "policy_id", "policy_sha256", "required_capabilities", "prepared_utc", "scope"},
                "qualification_request")
        if (request["schema_version"] != "1.0" or type(request["policy_id"]) is not str
                or type(request["policy_sha256"]) is not str
                or not re.fullmatch(r"[0-9a-f]{64}", request["policy_sha256"])
                or type(request["required_capabilities"]) is not list
                or not all(type(value) is str for value in request["required_capabilities"])
                or type(request["prepared_utc"]) is not str or type(request["scope"]) is not dict):
            _fail("QUALIFICATION_REQUEST_INVALID", "Frozen qualification request has invalid fields")
        result["qualification_request"] = _json_copy(request)
    selected = result["pair_config"]["selected_bursts"]
    if selected is not None and (not selected or any(type(v) is not int or v < 0 for v in selected)
                                 or len(set(selected)) != len(selected)):
        _fail("BURSTS_INVALID", "selected_bursts must be unique nonnegative indices")
    bursts = spec["bursts"]
    if type(bursts) is not dict or not bursts:
        _fail("BURSTS_INVALID", "provide a configuration for every selected burst")
    result["bursts"] = {}
    for key, settings in bursts.items():
        if not key.isascii() or not key.isdigit() or str(int(key)) != key or int(key) >= 2**31:
            _fail("BURSTS_INVALID", "burst keys must be canonical nonnegative integer strings")
        if kind == "safe_coreg":
            if settings != {}:
                _fail("COREG_ONLY", "Preparation only takes burst indices")
            result["bursts"][key] = {}
            continue
        method = kind.removeprefix("safe_")
        _object(settings, {"parameters"} | ({"points", "stable_control_ids"} if method == "ps" else set()),
                ("parameters", "points") if method == "ps" else ("parameters",), "burst settings")
        entry = {"parameters": _parameters(settings["parameters"], method)}
        if method == "ps":
            points = settings["points"]
            _object(points, ("window", "stride"), ("window", "stride"), "points")
            window, stride = points["window"], points["stride"]
            if window is not None and (type(window) is not list or len(window) != 4
                    or any(type(v) is not int or v < 0 for v in window)
                    or window[0] >= window[1] or window[2] >= window[3]):
                _fail("POINT_WINDOW_INVALID", "window must be null or [y0,y1,x0,x1] with increasing bounds")
            if type(stride) is not list or len(stride) != 2 or any(type(v) is not int or v < 1 for v in stride):
                _fail("POINT_STRIDE_INVALID", "stride must contain two positive integers")
            entry["points"] = points
            if "stable_control_ids" in settings:
                entry["stable_control_ids"] = _ids(settings["stable_control_ids"], "stable_control_ids")
        result["bursts"][key] = entry
    if selected is not None and set(map(str, selected)) != set(bursts):
        _fail("BURSTS_INVALID", "selected_bursts and per-burst configurations must match exactly")
    if selected is None:
        # The exact settings map is the user's selection. Freeze it into the
        # normalized request so preflight and processing consume one contract.
        result["pair_config"]["selected_bursts"] = sorted(int(key) for key in result["bursts"])
    if kind == "safe_coreg":
        return result
    if kind == "safe_ps":
        for burst, entry in result["bursts"].items():
            _ps_temporal_support(acquisition_dates, result["reference_date"], entry["parameters"],
                                source=f"safe_ps burst {burst}")
    if "pairs" in spec:
        if "connections" in spec:
            _fail("NETWORK_INVALID", "supply pairs or connections, not both")
        if type(spec["pairs"]) is not list or not spec["pairs"]:
            _fail("NETWORK_INVALID", "pairs must contain chronological date pairs")
        pairs = []
        for edge in spec["pairs"]:
            if type(edge) is not list or len(edge) != 2:
                _fail("NETWORK_INVALID", "every pair needs two dates")
            edge = [_date(v) for v in edge]
            if edge[0] >= edge[1] or edge in pairs:
                _fail("NETWORK_INVALID", "pairs must be unique and chronological")
            pairs.append(edge)
        result["pairs"] = pairs
    else:
        connections = spec.get("connections", 2)
        if type(connections) is not int or connections < 1:
            _fail("NETWORK_INVALID", "connections must be a positive integer")
        result["connections"] = connections
    return _apply_validation_protocol(spec, result)


def bind_validation_protocol(specification, *, protocol_id, policy, plan):
    """Normalize a candidate and bind its exact request, thresholds and support before submission."""
    if not isinstance(specification, dict) or "validation_protocol" in specification:
        _fail("VALIDATION_PROTOCOL_INVALID", "bind an unbound native specification exactly once")
    if type(protocol_id) is not str or not protocol_id.strip() or len(protocol_id) > 128 or "\0" in protocol_id:
        _fail("VALIDATION_PROTOCOL_INVALID", "protocol_id must be nonempty text of at most 128 characters")
    preflight = preflight_native_job(specification)
    if not preflight.get("ready"):
        codes = ", ".join(issue.get("code", "UNKNOWN") for issue in preflight.get("blocking_issues", []))
        _fail("JOB_PREFLIGHT_BLOCKED", f"candidate preflight must pass before protocol binding: {codes}")
    normalized = preflight["normalized_specification"]
    try:
        from ..comparison import _numeric_policy
        normalized_policy = _numeric_policy(_json_copy(policy))
    except Exception as exc:
        raise NativePipelineError("VALIDATION_PROTOCOL_POLICY_INVALID", str(exc)) from exc
    normalized_plan = _json_copy(plan)
    expected_profile = _validation_profile(normalized["kind"])
    expected_plan = "insar-observation-plan/1" if expected_profile.startswith("PS_") else "insar-sbas-observation-plan/1"
    if type(normalized_plan) is not dict or normalized_plan.get("schema_version") != expected_plan:
        _fail("VALIDATION_PROTOCOL_PLAN_INVALID", f"plan must use {expected_plan}")
    input_content_inventory = _prepared_input_content_inventory(normalized)
    input_content_inventory_sha256 = (_canonical_sha256(input_content_inventory)
        if input_content_inventory is not None else None)
    if input_content_inventory is not None:
        preflight["inventory"] = {**preflight["inventory"],
            "input_content_inventory": input_content_inventory}
    bound_at = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    candidate_sha256 = _canonical_sha256(normalized)
    inventory_sha256 = _canonical_sha256(preflight["inventory"])
    hashes = _validation_protocol_hashes(kind=normalized["kind"], candidate_sha256=candidate_sha256,
        inventory_sha256=inventory_sha256, policy=normalized_policy, plan=normalized_plan,
        input_content_inventory_sha256=input_content_inventory_sha256)
    core = {"schema_version": "insar-validation-protocol/2", "protocol_id": protocol_id.strip(),
        "profile": expected_profile, "bound_at_utc": bound_at,
        "candidate_specification_sha256": candidate_sha256,
        "preflight_inventory_sha256": inventory_sha256,
        "input_content_inventory": input_content_inventory,
        "input_content_inventory_sha256": input_content_inventory_sha256,
        "policy": normalized_policy, "plan": normalized_plan, **hashes}
    protocol = {**core, "protocol_sha256": _canonical_sha256(core)}
    bound = {**normalized, "validation_protocol": protocol}
    validated = validate_native_job(bound)
    summary = {key: preflight[key] for key in ("ready", "inventory", "resource_estimate", "warnings")
        if key in preflight}
    return {"normalized_specification": validated, "validation_protocol": protocol,
        "preflight_summary": summary}


def _scene_reference_instant(scene_request, requested):
    dates = scene_request["dates"]
    instants = scene_request["acquisition_instants_utc"]
    if not isinstance(instants, list) or len(instants) != len(dates):
        _fail("SCENE_TIME_CONTRACT_INVALID", "Scene request has no exact UTC instant for every epoch")
    by_date = dict(zip(dates, instants))
    if type(requested) is int:
        if not 0 <= requested < len(instants):
            _fail("REFERENCE_EPOCH_UNKNOWN", "SBAS reference epoch index is outside the scene date axis")
        return instants[requested]
    if isinstance(requested, str):
        label = requested.strip()
        date_label = label.replace("-", "")
        if date_label in by_date:
            return by_date[date_label]
        try:
            parsed = datetime.fromisoformat(label.replace("Z", "+00:00"))
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError("UTC offset required")
            canonical = parsed.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
        except (ValueError, OverflowError):
            canonical = None
        if canonical in instants:
            return canonical
    _fail("REFERENCE_EPOCH_UNKNOWN", "SBAS reference epoch must identify a scene date or its exact UTC instant")


def _esd_overlap_topology(matches):
    """Return metadata-proven adjacent burst overlaps usable by the ESD path."""
    overlaps = []
    for (reference_top, secondary_top), (reference_bottom, secondary_bottom) in zip(matches, matches[1:]):
        if (reference_bottom.index != reference_top.index + 1
                or secondary_bottom.index != secondary_top.index + 1):
            continue
        reference_start = max(reference_top.sensing_start, reference_bottom.sensing_start)
        reference_stop = min(reference_top.sensing_stop, reference_bottom.sensing_stop)
        secondary_start = max(secondary_top.sensing_start, secondary_bottom.sensing_start)
        secondary_stop = min(secondary_top.sensing_stop, secondary_bottom.sensing_stop)
        common_overlap = min(reference_stop - reference_start, secondary_stop - secondary_start)
        if common_overlap > 0:
            overlaps.append({"reference_bursts": [reference_top.index, reference_bottom.index],
                "secondary_bursts": [secondary_top.index, secondary_bottom.index],
                "reference_overlap_seconds": float(reference_stop - reference_start),
                "secondary_overlap_seconds": float(secondary_stop - secondary_start),
                "common_overlap_seconds": float(common_overlap)})
    return overlaps



def _scene_esd_overlap_topology(normalized, scene_request):
    """Check each scene reference/secondary pair before queueing ESD work.

    Only SAFE annotation/orbit metadata and the DEM are used to match burst
    footprints; no SLC samples are read during this admission check.
    """
    from isce2_s1.coregistration import match_bursts
    from isce2_s1.geometry import RegularDEM
    from isce2_s1.pipeline import PairConfig
    from isce2_s1.safe import read_safe

    pair = PairConfig(**normalized["pair_config"])
    terrain = RegularDEM.load(normalized["dem"], height_reference="ELLIPSOIDAL_H")
    inventory, missing = {}, []
    for swath in scene_request["swaths"]:
        acquisition_dates = scene_request["acquisition_dates"][swath]
        acquisition_by_date = {date: acquisition_id
            for acquisition_id, date in acquisition_dates.items()}
        reference_id = scene_request["master_acquisition_ids"][swath]
        reference_date = scene_request["reference_date"]
        if acquisition_by_date.get(reference_date) != reference_id:
            _fail("SCENE_REFERENCE_MISMATCH", f"{swath} reference acquisition does not match its prepared date")
        paths = normalized["acquisition_paths"][swath]

        def load_acquisition(acquisition_id):
            item = paths.get(acquisition_id)
            if not isinstance(item, dict) or "safe" not in item:
                _fail("SCENE_ACQUISITION_PATHS", f"{swath} has no SAFE path for acquisition {acquisition_id}")
            swath_data = read_safe(item["safe"], swath, pair.polarization, item.get("orbit"), verify_tiff_layout=False)
            if swath_data.acquisition_id != acquisition_id:
                _fail("SCENE_ACQUISITION_MISMATCH", f"{swath} SAFE path does not match acquisition {acquisition_id}")
            return swath_data

        reference = load_acquisition(reference_id)
        for date in scene_request["dates"]:
            if date == reference_date:
                continue
            secondary_id = acquisition_by_date.get(date)
            if secondary_id is None:
                _fail("SCENE_ACQUISITION_MISMATCH", f"{swath} has no acquisition bound to date {date}")
            secondary = load_acquisition(secondary_id)
            matches = match_bursts(reference, secondary, terrain)
            overlaps = _esd_overlap_topology(matches)
            scope = f"{swath}/{secondary_id}"
            inventory[scope] = {"reference_acquisition_id": reference_id,
                "secondary_acquisition_id": secondary_id,
                "matched_burst_pairs": [[rb.index, sb.index] for rb, sb in matches],
                "adjacent_overlaps": overlaps}
            if not overlaps:
                missing.append({"code": "ESD_OVERLAP_REQUIRED",
                    "message": (f"ESD scene scope {swath}/{secondary_id} needs at least two matching adjacent bursts "
                                "with positive common sensing-time overlap; explicitly choose geometry for single-burst work")})
    return inventory, missing


def _preflight_scene_job(normalized, plan):
    try:
        from isce2_s1.mosaic import GeoGrid, MosaicConfig
        from isce2_s1.pipeline import PairConfig
        from isce2_s1.safe import read_safe
        from isce2_s1.scene import _scene_esd_prior_scopes
        from isce2_s1.esd_prior import esd_prior_sha256, prior_for_pair
        from .isce2_scene_embedded import installed_scene_build_digest, prepare_scene_request

        manifests = {name: _read_json(path) for name, path in normalized["preparation_manifests"].items()}
        build_digest = installed_scene_build_digest()
        if normalized.get("scene_build_digest") not in (None, build_digest):
            _fail("ENGINE_BUILD_MISMATCH", "Scene request was prepared for a different installed processor/runtime")
        scene_request = prepare_scene_request(manifests, config=PairConfig(**normalized["pair_config"]),
            grid=GeoGrid(**normalized["grid"]), mosaic_config=MosaicConfig(**normalized["mosaic_config"]),
            expected_build_digest=build_digest, export_mintpy=True,
            export_ps_candidates=normalized["kind"] == "scene_ps", pairs=normalized.get("pairs"),
            ps_points=normalized.get("ps_points"),
            atmospheric_files=normalized.get("atmospheric_files"),
            qualification_policy=normalized.get("qualification_policy"))
        if (normalized["kind"] == "scene_sbas" and "connections" in normalized
                and normalized["connections"] != scene_request["parameters"]["connections"]):
            _fail("SCENE_NETWORK_MISMATCH", "Requested connections differ from the verified per-swath preparations")
        if normalized.get("scene_request") not in (None, scene_request):
            _fail("SCENE_PARAMETERS_MISMATCH", "Submitted scene request differs from the installed host's canonical parameters")
        normalized["scene_request"] = scene_request
        normalized["scene_build_digest"] = build_digest
        overlap_inventory = None
        esd_prior_scope = None
        pair_config = PairConfig(**normalized["pair_config"])
        if pair_config.coregistration == "esd":
            overlap_inventory, overlap_issues = _scene_esd_overlap_topology(normalized, scene_request)
            if overlap_issues:
                plan["ready"] = False
                plan["blocking_issues"].extend(overlap_issues)
            by_swath = {}
            for swath in scene_request["swaths"]:
                by_swath[swath] = {}
                for acquisition in normalized["acquisition_paths"][swath].values():
                    observed = read_safe(acquisition["safe"], swath=swath,
                        polarization=pair_config.polarization, orbit_file=acquisition.get("orbit"), verify_tiff_layout=False)
                    date = observed.acquisition_id[:8]
                    if date in by_swath[swath]:
                        _fail("ACQUISITION_EPOCH_DUPLICATE", f"Scene {swath} has more than one SAFE for {date}")
                    by_swath[swath][date] = (acquisition, observed)
            if pair_config.esd_prior_mode == "auto" and pair_config.esd_prior is None:
                _fail("ESD_AUTO_REQUIRES_PREPARATION", "Automatic scene priors require verified IW preparations")
            else:
                parent_prior, pairs_by_swath, all_pairs = _scene_esd_prior_scopes(
                    by_swath, scene_request["swaths"], scene_request["reference_date"], pair_config.esd_prior)
                for reference_id, secondary_id in all_pairs:
                    prior_for_pair(parent_prior, reference_id, secondary_id, pair_config.esd_maximum_shift)
                esd_prior_scope = {"sha256": esd_prior_sha256(parent_prior),
                    "pairs_by_swath": {name: [list(pair) for pair in values]
                        for name, values in pairs_by_swath.items()},
                    "all_pairs": [list(pair) for pair in all_pairs]}
        if normalized["kind"] == "scene_sbas":
            normalized["parameters"]["reference_epoch"] = _scene_reference_instant(
                scene_request, normalized["parameters"]["reference_epoch"])
        plan["inventory"] = {"mode": "one_geographic_scene_job", "swaths": scene_request["swaths"],
            "acquisition_dates": scene_request["dates"], "reference_date": scene_request["reference_date"],
            "acquisition_instants_utc": scene_request["acquisition_instants_utc"],
            "grid": scene_request["parameters"]["grid"], "scene_preparation_id": scene_request["scene_preparation_id"],
            "export": "geographic_mintpy_inputs" if normalized["kind"] == "scene_sbas" else "geographic_ps_candidates"}
        if overlap_inventory is not None:
            plan["inventory"]["esd_adjacent_overlap_by_swath_acquisition"] = overlap_inventory
        if esd_prior_scope is not None:
            plan["inventory"]["esd_prior_scope"] = esd_prior_scope
        pixels = normalized["grid"]["width"] * normalized["grid"]["height"]
        plan["resource_estimate"] = {"method": "common_geographic_scene_grid_upper_bound",
            "grid_pixels": pixels, "grid_shape": [normalized["grid"]["height"], normalized["grid"]["width"]],
            "memory_limit_mb": normalized["mosaic_config"]["memory_limit_mb"],
            "max_output_pixels": normalized["mosaic_config"]["max_output_pixels"]}
        if normalized["kind"] == "scene_ps":
            dates = scene_request["dates"]
            points = normalized["ps_points"]
            y0, y1, x0, x1 = points["window"] or [0, normalized["grid"]["height"], 0, normalized["grid"]["width"]]
            dy, dx = points["stride"]
            candidate_upper_bound = len(range(y0, y1, dy)) * len(range(x0, x1, dx))
            reference_point = int(normalized["parameters"]["reference_point_id"])
            if reference_point < 0 or reference_point >= pixels:
                _fail("REFERENCE_ID_RANGE", "Scene PS reference_point_id must be a zero-based cell ID in the common geographic grid")
            reference_row, reference_column = divmod(reference_point, normalized["grid"]["width"])
            if (not y0 <= reference_row < y1 or not x0 <= reference_column < x1
                    or (reference_row - y0) % dy or (reference_column - x0) % dx):
                _fail("REFERENCE_NOT_SAMPLED", "Scene PS reference point must fall inside the selected window and stride")
            model = _pipeline_config(normalized["parameters"])
            support = _ps_temporal_support(dates, scene_request["reference_date"], normalized["parameters"],
                                           source="scene_ps common geographic grid")
            execution = normalized["ps_execution"]
            if execution["mode"] == "standard":
                _ps_budget(candidate_upper_bound, len(dates), model,
                           candidate_upper_bound * (len(dates) * 32 + 256))
                estimated_result = candidate_upper_bound * (512 + 64 * len(dates))
                plan["resource_estimate"].update(ps_execution=execution, candidate_upper_bound=candidate_upper_bound,
                    estimated_ps_result_bytes=estimated_result, temporal_support=support)
            else:
                tile = execution["tile_config"]
                bytes_per_point = len(dates) * 8 * 18 + model.network_neighbors * 128
                capacity = min(tile["max_tile_points"], model.max_working_memory_mb * 1024**2 // max(1, bytes_per_point))
                if capacity < model.min_selected_points:
                    _fail("PS_TILE_MEMORY_LIMIT", "Configured memory cannot hold the minimum scene PS tile")
                merge_minimum = (candidate_upper_bound * (len(dates) * 8 * 8 + 192)
                    + 2 * min(tile["max_tile_points"], candidate_upper_bound) * (len(dates) * 8 * 9 + 256))
                if merge_minimum > tile["max_merge_memory_mb"] * 1024**2:
                    _fail("PS_TILE_MERGE_MEMORY_LIMIT", "Upper-bound scene PS merge exceeds max_merge_memory_mb; reduce AOI/grid or increase the explicit merge budget")
                plan["resource_estimate"].update(ps_execution=execution, candidate_upper_bound=candidate_upper_bound,
                    tile_point_capacity=int(capacity), estimated_minimum_merge_bytes=int(merge_minimum),
                    estimated_ps_result_bytes=candidate_upper_bound * (512 + 64 * len(dates)), temporal_support=support)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        plan["ready"] = False
        plan["blocking_issues"].append({"code": getattr(exc, "code", "SCENE_PREFLIGHT_FAILED"), "message": str(exc)})
    return plan


def _verify_preflight_protocol_inventory(plan):
    """Ensure queue-time and worker-time inventories match the preregistration."""
    protocol = plan.get("normalized_specification", {}).get("validation_protocol")
    if plan.get("ready") and protocol is not None:
        expected_content = protocol.get("input_content_inventory")
        if expected_content is not None:
            try:
                observed_content = _prepared_input_content_inventory(plan["normalized_specification"])
            except NativePipelineError as exc:
                plan["ready"] = False
                plan.setdefault("blocking_issues", []).append({"code": "VALIDATION_PROTOCOL_INPUT_CHANGED",
                    "message": f"Bound prepared input content is unavailable or changed: {exc}"})
                return plan
            if observed_content != expected_content:
                plan["ready"] = False
                plan.setdefault("blocking_issues", []).append({"code": "VALIDATION_PROTOCOL_INPUT_CHANGED",
                    "message": "Prepared input, manifest arrays or correction bytes differ from the preregistered content inventory"})
                return plan
            plan["inventory"] = {**plan["inventory"], "input_content_inventory": observed_content}
        inventory = plan.get("inventory")
        observed = _canonical_sha256(inventory) if isinstance(inventory, dict) else None
        if observed != protocol.get("preflight_inventory_sha256"):
            plan["ready"] = False
            plan.setdefault("blocking_issues", []).append({"code": "VALIDATION_PROTOCOL_SCOPE_MISMATCH",
                "message": "Input inventory differs from the inventory frozen before candidate submission"})
    return plan


def _preflight_auto_orbit_safe_job(normalized, plan):
    """Validate local metadata before queueing an explicitly online POEORB job.

    Exact orbit coverage, burst matching, ESD overlap and resource estimation
    are deferred to the worker, which repeats full preflight after resolution.
    """
    from isce2_s1.geometry import RegularDEM
    from isce2_s1.pipeline import PairConfig, processing_capabilities
    from isce2_s1.safe import read_safe
    from isce2_s1.stack import _network
    from isce2_s1.acceptance import prepare_qualification

    try:
        pair = PairConfig(**normalized["pair_config"])
        acquisitions = []
        for item in normalized["acquisitions"]:
            has_orbit = "orbit" in item
            swath = read_safe(item["safe"], pair.swath, pair.polarization,
                item.get("orbit"), require_orbit_coverage=has_orbit, verify_tiff_layout=False)
            acquisitions.append((item, swath, has_orbit))
        dates = [swath.acquisition_id[:8] for _, swath, _ in acquisitions]
        if len(set(dates)) != len(dates):
            _fail("ACQUISITION_EPOCH_DUPLICATE", "SAFE inputs must represent distinct YYYYMMDD epochs")
        reference_date = normalized["reference_date"]
        by_date = {swath.acquisition_id[:8]: (item, swath, has_orbit)
                   for item, swath, has_orbit in acquisitions}
        if reference_date not in by_date:
            _fail("REFERENCE_DATE", "Reference date is absent from the SAFE inventory")
        reference = by_date[reference_date][1]
        selected = normalized["pair_config"]["selected_bursts"]
        selected_configs = set(normalized["bursts"])
        reference_bursts = {burst.index: burst for burst in reference.bursts}
        absent = sorted(int(value) for value in selected_configs - {str(index) for index in reference_bursts})
        if absent or not selected or any(index not in reference_bursts for index in selected):
            _fail("BURSTS_INVALID", "Per-burst settings must select existing reference SAFE bursts")
        for _, swath, _ in acquisitions:
            if (swath.platform != reference.platform or swath.relative_orbit != reference.relative_orbit
                    or swath.direction != reference.direction or swath.swath != reference.swath
                    or swath.polarization != reference.polarization):
                _fail("MIXED_STACK", "Acquisitions differ in platform, relative orbit, direction or polarization")
        RegularDEM.load(normalized["dem"])
        if pair.coregistration == "esd":
            if pair.esd_prior is None and pair.esd_prior_mode != "auto":
                _fail("ESD_PRIOR_MISSING", "Supply an acquisition-bound ESD prior or enable automatic estimation")
            if pair.esd_prior is not None:
                from isce2_s1.esd_prior import validate_esd_prior_scope
                validate_esd_prior_scope(pair.esd_prior, [(reference.acquisition_id, swath.acquisition_id)
                    for _, swath, _ in acquisitions if swath.acquisition_id != reference.acquisition_id])
        edges = _network(sorted(dates), normalized.get("pairs"), normalized.get("connections", 2))
        capabilities = processing_capabilities(pair, None, cycle_count=0 if normalized["kind"] == "safe_coreg" else max(0, len(edges) - len(dates) + 1))
        if normalized.get("qualification_policy"):
            prepared = prepare_qualification(normalized["qualification_policy"], capabilities)
            frozen = normalized.get("qualification_request")
            identity = ("schema_version", "policy_id", "policy_sha256", "required_capabilities", "scope")
            if frozen is not None and any(frozen.get(key) != prepared.get(key) for key in identity):
                _fail("QUALIFICATION_POLICY_CHANGED", "The policy or required capabilities changed after preflight")
            normalized["qualification_request"] = frozen or prepared
            plan["qualification_request"] = normalized["qualification_request"]
        else:
            plan["warnings"].append({"code": "QUALIFICATION_POLICY_MISSING",
                "message": "Processing can run, but no frozen numerical qualification policy is bound"})
        pending = [swath.acquisition_id for _, swath, has_orbit in acquisitions if not has_orbit]
        plan["inventory"] = {"acquisitions": [{"acquisition_id": swath.acquisition_id,
            "date": swath.acquisition_id[:8], "platform": swath.platform,
            "absolute_orbit": swath.absolute_orbit, "relative_orbit": swath.relative_orbit,
            "direction": swath.direction, "swath": swath.swath, "polarization": swath.polarization,
            "orbit_source": swath.orbit_source if hasattr(swath, "orbit_source") else swath.orbit_source,
            "precise_orbit_status": "EXPLICIT" if has_orbit else "PENDING_ESA_POEORB",
            "burst_grids": [{"index": burst.index, "lines": burst.lines, "samples": burst.samples,
                "azimuth_interval_seconds": burst.azimuth_interval,
                "range_pixel_spacing_m": burst.range_pixel_spacing,
                "sensing_start_utc_seconds": burst.sensing_start} for burst in swath.bursts]}
            for _, swath, has_orbit in acquisitions], "reference_date": reference_date,
            "selected_reference_bursts": selected,
            "network_pairs": [] if normalized["kind"] in ("safe_ps", "safe_coreg") else [list(edge) for edge in edges],
            "geometry_preflight": "DEFERRED_UNTIL_PRECISE_ORBIT",
            "pending_precise_orbit_acquisitions": pending}
        plan["resource_estimate"] = {"method": "deferred_until_precise_orbit_geometry",
            "estimated_stack_bytes": None, "awaiting_worker_preflight": bool(pending)}
        _archive_details(plan, acquisitions)
        plan["warnings"].append({"code": "PRECISE_ORBIT_PREFLIGHT_DEFERRED",
            "message": "Worker will resolve confirmed ESA POEORB inputs and repeat full geometry, ESD and resource preflight before processing"})
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        plan["ready"] = False
        plan["blocking_issues"].append({"code": getattr(exc, "code", "AUTO_ORBIT_PREFLIGHT_FAILED"),
            "message": str(exc)})
    return plan


def _prepared_sbas_preflight(normalized: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate a prepared SBAS stack with bounded header and reference-pixel reads."""
    from contextlib import ExitStack
    from .native_sbas_io import StackReader
    from .native_sbas_workflow import (NativeSBASConfig, NativeSBASWorkflowError,
        _check_policies, _connected, _hash_file, _tile_mask, _window_layout)

    config = NativeSBASConfig(**normalized["parameters"])
    source = Path(normalized["input"])
    input_format = normalized["input_format"]
    correction_paths = [Path(path).resolve(strict=True) for path in config.correction_files]
    deadline = time.monotonic() + config.timeout_seconds

    def checkpoint():
        if time.monotonic() >= deadline:
            raise NativeSBASWorkflowError("DEADLINE_EXCEEDED", "prepared SBAS preflight exceeded its deadline")

    correction_records = []
    with ExitStack() as contexts:
        reader = contexts.enter_context(StackReader(source, input_format=input_format,
            max_input_bytes=config.max_input_bytes, max_header_bytes=config.max_header_bytes,
            max_tile_bytes=config.max_tile_bytes, max_covariance_bytes=config.max_covariance_bytes))
        _check_policies(reader, config)
        m, height, width = reader.shape
        n = len(reader.dates)
        ry, rx = config.reference_pixel
        if ry >= height or rx >= width:
            raise NativeSBASWorkflowError("REFERENCE_PIXEL_OUTSIDE", "reference pixel is outside the raster")
        if (config.uncertainty_mode == "provided"
                and reader.uncertainty_reference_pixel != config.reference_pixel):
            raise NativeSBASWorkflowError("UNCERTAINTY_REFERENCE_MISMATCH",
                "supplied covariance belongs to another spatial reference")
        try:
            if type(config.reference_epoch) is int:
                reference_index = config.reference_epoch
            else:
                try:
                    reference_index = reader.dates.index(config.reference_epoch)
                except ValueError:
                    requested = datetime.fromisoformat(config.reference_epoch.replace("Z", "+00:00"))
                    if requested.tzinfo is None or requested.utcoffset() is None:
                        raise ValueError("UTC offset required")
                    canonical = requested.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
                    reference_index = reader.dates.index(canonical)
            if reference_index >= n:
                raise ValueError("index")
        except (ValueError, IndexError) as exc:
            raise NativeSBASWorkflowError("REFERENCE_EPOCH_UNKNOWN", "reference epoch is absent from the input") from exc
        if not _connected(reader.pairs, reader.keep, n):
            raise NativeSBASWorkflowError("GLOBAL_NETWORK_DISCONNECTED",
                "retained IFGs do not connect every input epoch")

        corrections = []
        input_hash = None
        if correction_paths:
            from .native_sbas_corrections import (CorrectionReader, correction_grid_id,
                validate_correction_effects)
            input_hash = _hash_file(source, checkpoint)
            grid_id = correction_grid_id(input_hash, reader.shape)
            for path in correction_paths:
                checkpoint()
                correction = contexts.enter_context(CorrectionReader(path,
                    dates=reader.dates, pairs=reader.pairs, shape=reader.shape,
                    target_stack_sha256=input_hash, grid_id=grid_id,
                    max_input_bytes=config.max_input_bytes, max_tile_bytes=config.max_tile_bytes,
                    max_covariance_bytes=config.max_covariance_bytes))
                corrections.append(correction)
            validate_correction_effects(corrections)
        effects = [item.effect_id for item in corrections]
        if len(effects) != len(set(effects)):
            raise NativeSBASWorkflowError("CORRECTION_DUPLICATE_EFFECT",
                "the same physical effect cannot be subtracted twice")
        prior_corrections = reader.metadata.get("corrections_applied_by_engine", {})
        if not isinstance(prior_corrections, dict):
            raise NativeSBASWorkflowError("CORRECTION_LEDGER_INVALID",
                "input corrections must map hashes to physical effects")
        if any(item.correction_id in prior_corrections or item.effect_id in prior_corrections.values()
               for item in corrections):
            raise NativeSBASWorkflowError("CORRECTION_ALREADY_APPLIED",
                "input already contains a requested correction")
        correction_records = [dict(sha256=item.correction_id, kind=item.kind,
            effect_id=item.effect_id, uncertainty=item.uncertainty) for item in corrections]

        rows, columns, tile_estimate = _window_layout(reader, config, corrections)
        output_estimate = (height * width * (n * 16 + 192
            + (m * 8 if config.store_residuals else 0)
            + (n * n * 8 if config.store_covariance else 0)) + 1024**2)
        if output_estimate > config.max_output_bytes:
            raise NativeSBASWorkflowError("OUTPUT_SIZE_LIMIT",
                "estimated output exceeds the declared disk budget")
        dense_estimate = m * (n - 1) * 32 + n * n * 32 + m * 64
        if (reader.covariance_m2 is not None
                or any(item.uncertainty == "independent_external_variance" for item in corrections)):
            dense_estimate += m * m * 32
        use_sparse = (config.solver_backend == "sparse" or (config.solver_backend == "auto"
            and (n > 256 or m > 512 or dense_estimate > config.max_solver_bytes)))
        if config.solver_backend == "dense" and dense_estimate > config.max_solver_bytes:
            raise NativeSBASWorkflowError("SOLVER_MEMORY_LIMIT",
                "dense solver estimate exceeds its declared allocation budget")

        ref_tile = reader.read_window(ry, ry + 1, rx, rx + 1)
        reference_valid = _tile_mask(ref_tile, reader, config)[:, 0, 0]
        if not np.all(reference_valid[reader.keep]):
            raise NativeSBASWorkflowError("REFERENCE_INVALID",
                "reference must be valid in every retained IFG")
        for correction in corrections:
            anchor = correction.read_window(ry, ry + 1, rx, rx + 1, (ry, rx))
            if not np.all(anchor["valid"][:, 0, 0][reader.keep]):
                raise NativeSBASWorkflowError("CORRECTION_REFERENCE_INVALID",
                    "correction reference is missing at a retained observation")

        inventory = {
            "input": normalized["input"], "mode": "prepared_product_validated",
            "input_format": input_format, "input_file_bytes": source.stat().st_size,
            "logical_input_bytes": int(reader.logical_input_bytes), "shape": list(reader.shape),
            "dates": list(reader.dates), "time_basis": reader.time_basis,
            "pair_count": len(reader.pairs), "retained_pair_count": int(np.count_nonzero(reader.keep)),
            "network_connected": True, "valid_mask_present": reader.has_valid_mask,
            "components_present": reader.has_components, "coherence_present": reader.has_coherence,
            "mask_policy": config.mask_policy, "component_policy": config.component_policy,
            "uncertainty_type": reader.uncertainty_type,
            "reference": {"pixel_row_column": [ry, rx], "epoch_index": int(reference_index),
                "epoch": reader.dates[reference_index], "valid_for_all_retained_pairs": True},
            "corrections": correction_records,
            "reference_pixel_read_only": True,
            "scientific_readiness": "NOT_VALIDATED",
            "geometry_time_contract_present": isinstance(reader.metadata.get("geometry_time_contract"), dict),
        }
        resources = {
            "method": "bounded_native_sbas_preflight", "estimated_output_bytes": int(output_estimate),
            "max_output_bytes": config.max_output_bytes,
            "tile_shape": [rows, columns], "tile_buffer_estimate_bytes": int(tile_estimate),
            "max_tile_bytes": config.max_tile_bytes,
            "estimated_dense_solver_bytes": int(dense_estimate),
            "selected_solver_backend": "sparse" if use_sparse else "dense",
            "max_solver_bytes": config.max_solver_bytes,
            "max_input_bytes": config.max_input_bytes,
            "awaiting_worker_disk_check": True,
        }
    return inventory, resources

def preflight_native_job(spec: dict[str, Any]) -> dict[str, Any]:
    """Inventory a local job before queueing; SAFE mode reads metadata, never SLC pixels."""
    normalized = validate_native_job(spec, allow_missing_esd_prior=True)
    plan = {"schema_version": "insar-native-preflight/1", "kind": normalized["kind"],
            "ready": True, "blocking_issues": [], "warnings": [],
            "normalized_specification": normalized}
    if normalized["kind"] in ("scene_sbas", "scene_ps"):
        return _verify_preflight_protocol_inventory(_preflight_scene_job(normalized, plan))
    if (normalized["kind"].startswith("safe_") and normalized.get("auto_fetch_precise_orbits")
            and any("orbit" not in item for item in normalized["acquisitions"])):
        return _preflight_auto_orbit_safe_job(normalized, plan)
    if not normalized["kind"].startswith("safe_"):
        plan["inventory"] = {"input": normalized["input"], "mode": "prepared_product_header"}
        if normalized["kind"] == "sbas":
            try:
                _verify_current_prepared_input_content(normalized)
                inventory, resources = _prepared_sbas_preflight(normalized)
                plan["inventory"] = inventory
                plan["resource_estimate"] = resources
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                plan["ready"] = False
                plan["blocking_issues"].append({"code": getattr(exc, "code", "SBAS_PREFLIGHT_FAILED"),
                    "message": str(exc)})
            return _verify_preflight_protocol_inventory(plan)
        if normalized["kind"] == "ps":
            summary = _prepared_ps_temporal_preflight(normalized["input"], normalized["parameters"],
                                                       normalized["ps_execution"])
            execution = normalized["ps_execution"]
            cache_bytes = summary["input_array_bytes"] if (execution["mode"] == "tiled"
                and Path(normalized["input"]).suffix.lower() in (".h5", ".hdf5", ".npz")) else 0
            output_bytes = summary["point_count"] * (512 + summary["epoch_count"] * 64)
            merge_bytes = 0
            if execution["mode"] == "tiled":
                tile = execution["tile_config"]
                epochs = summary["epoch_count"]
                merge_bytes = (summary["point_count"] * (epochs * 8 * 8 + 192)
                    + 2 * min(tile["max_tile_points"], summary["point_count"]) * (epochs * 8 * 9 + 256))
                if merge_bytes > tile["max_merge_memory_mb"] * 1024**2:
                    _fail("PS_TILE_MERGE_MEMORY_LIMIT", "minimum merged-result memory exceeds max_merge_memory_mb")
            plan["inventory"].update(summary, ps_execution=execution)
            plan["resource_estimate"] = {"method": "bounded_tile_execution" if execution["mode"] == "tiled"
                    else "standard_ps_working_set",
                "estimated_cache_bytes": int(cache_bytes), "estimated_result_bytes": int(output_bytes),
                "estimated_minimum_merge_bytes": int(merge_bytes),
                "max_working_memory_mb": normalized["parameters"]["max_working_memory_mb"],
                "max_tile_points": execution.get("tile_config", {}).get("max_tile_points"),
                "max_merge_memory_mb": execution.get("tile_config", {}).get("max_merge_memory_mb")}
        return _verify_preflight_protocol_inventory(plan)

    from isce2_s1.coregistration import match_bursts, validate_pair
    from isce2_s1.esd_prior import prior_for_pair
    from isce2_s1.geometry import RegularDEM
    from isce2_s1.pipeline import (PairConfig, _product_disk_bytes, _unwrap_work_disk_bytes,
                                   processing_capabilities)
    from isce2_s1.safe import read_safe
    from isce2_s1.stack import _network
    from isce2_s1.acceptance import prepare_qualification

    pair = PairConfig(**normalized["pair_config"])
    acquisitions = []
    try:
        for item in normalized["acquisitions"]:
            swath = read_safe(item["safe"], pair.swath, pair.polarization, item.get("orbit"), verify_tiff_layout=False)
            acquisitions.append((item, swath))
    except (OSError, ValueError) as exc:
        plan["ready"] = False
        plan["blocking_issues"].append({"code": getattr(exc, "code", "SAFE_PREFLIGHT_FAILED"), "message": str(exc)})
        return plan

    dates = [swath.acquisition_id[:8] for _, swath in acquisitions]
    if len(set(dates)) != len(dates):
        plan["ready"] = False
        plan["blocking_issues"].append({"code": "ACQUISITION_EPOCH_DUPLICATE", "message": "SAFE inputs must represent distinct YYYYMMDD epochs"})
        return plan
    reference_date = normalized["reference_date"]
    by_date = {swath.acquisition_id[:8]: (item, swath) for item, swath in acquisitions}
    if reference_date not in by_date:
        plan["ready"] = False
        plan["blocking_issues"].append({"code": "REFERENCE_DATE", "message": "Reference date is absent from the SAFE inventory"})
        return plan
    reference = by_date[reference_date][1]
    selected = normalized["pair_config"]["selected_bursts"]
    settings = set(normalized["bursts"])
    reference_bursts = {burst.index: burst for burst in reference.bursts}
    absent = sorted(int(value) for value in settings - {str(index) for index in reference_bursts})
    if absent or not selected or any(index not in reference_bursts for index in selected):
        plan["ready"] = False
        plan["blocking_issues"].append({"code": "BURSTS_INVALID", "message": "Per-burst settings must select existing reference SAFE bursts"})
        return plan

    try:
        terrain = RegularDEM.load(normalized["dem"])
        common_mapping = {}
        matched_bursts_by_date = {}
        for date, (_, swath) in by_date.items():
            if date == reference_date:
                common_mapping[date] = [{"reference_burst": index, "secondary_burst": index,
                                         "shape": [reference_bursts[index].lines, reference_bursts[index].samples]}
                                        for index in selected]
                continue
            validate_pair(reference, swath)
            matches = match_bursts(reference, swath, terrain, selected=selected)
            matched_bursts_by_date[date] = matches
            common_mapping[date] = [{"reference_burst": rb.index, "secondary_burst": sb.index,
                                     "reference_shape": [rb.lines, rb.samples],
                                     "secondary_shape": [sb.lines, sb.samples]}
                                    for rb, sb in matches]
    except (OSError, ValueError) as exc:
        plan["ready"] = False
        plan["blocking_issues"].append({"code": getattr(exc, "code", "SAFE_GEOMETRY_PREFLIGHT_FAILED"), "message": str(exc)})
        return plan

    esd_overlap_inventory = {}
    if pair.coregistration == "esd":
        if pair.esd_prior is None and pair.esd_prior_mode != "auto":
            plan["ready"] = False
            plan["blocking_issues"].append({"code": "ESD_PRIOR_MISSING", "message": "Supply an acquisition-bound ESD prior or enable automatic estimation"})
        elif pair.esd_prior is not None:
            from isce2_s1.esd_prior import validate_esd_prior_scope
            expected_pairs=[(reference.acquisition_id,swath.acquisition_id)
                            for date,(_,swath) in by_date.items() if date!=reference_date]
            try:
                validate_esd_prior_scope(pair.esd_prior,expected_pairs)
                for date, (_, swath) in by_date.items():
                    if date == reference_date:
                        continue
                    prior_for_pair(pair.esd_prior, reference.acquisition_id, swath.acquisition_id,
                                   pair.esd_maximum_shift)
            except ValueError as exc:
                plan["ready"] = False
                plan["blocking_issues"].append({"code": getattr(exc, "code", "ESD_PRIOR_INVALID"), "message": str(exc)})
        for date, (_, swath) in by_date.items():
            if date == reference_date:
                continue
            overlaps = _esd_overlap_topology(matched_bursts_by_date.get(date, []))
            esd_overlap_inventory[date] = overlaps
            if not overlaps:
                plan["ready"] = False
                plan["blocking_issues"].append({"code": "ESD_OVERLAP_REQUIRED",
                    "message": (f"ESD acquisition {swath.acquisition_id} needs at least two matching adjacent selected bursts "
                                "with positive common sensing-time overlap; explicitly choose geometry coregistration for single-burst work")})

    try:
        edges = _network(sorted(dates), normalized.get("pairs"), normalized.get("connections", 2))
    except ValueError as exc:
        plan["ready"] = False
        plan["blocking_issues"].append({"code": getattr(exc, "code", "NETWORK_INVALID"), "message": str(exc)})
        edges = []

    try:
        capabilities = processing_capabilities(pair, None, cycle_count=0 if normalized["kind"] == "safe_coreg" else max(0, len(edges)-len(dates)+1))
        if normalized.get("qualification_policy"):
            prepared = prepare_qualification(normalized["qualification_policy"], capabilities)
            frozen = normalized.get("qualification_request")
            if frozen is not None:
                identity = ("schema_version", "policy_id", "policy_sha256", "required_capabilities", "scope")
                if any(frozen.get(key) != prepared.get(key) for key in identity):
                    plan["ready"] = False
                    plan["blocking_issues"].append({"code": "QUALIFICATION_POLICY_CHANGED",
                        "message": "The policy or required capabilities changed after preflight"})
                else:
                    plan["qualification_request"] = frozen
            else:
                normalized["qualification_request"] = prepared
                plan["qualification_request"] = prepared
        else:
            plan["warnings"].append({"code": "QUALIFICATION_POLICY_MISSING", "message": "Processing can run, but no frozen numerical qualification policy is bound"})
    except (OSError, ValueError) as exc:
        plan["ready"] = False
        plan["blocking_issues"].append({"code": getattr(exc, "code", "QUALIFICATION_POLICY_INVALID"), "message": str(exc)})

    burst_pixels = sum(reference_bursts[index].lines * reference_bursts[index].samples for index in selected)
    looked_pixels = sum((reference_bursts[index].lines // pair.looks[0]) *
                        (reference_bursts[index].samples // pair.looks[1]) for index in selected)
    product_bytes = _product_disk_bytes(pair)
    ps_result_bytes = 0
    if normalized["kind"] == "safe_coreg":
        estimated_bytes = burst_pixels * (110 + 80 * (len(dates) - 1))
        method = "coregistration_only_with_geometry"
    elif normalized["kind"] == "safe_ps":
        sparse_points = 0
        execution = normalized["ps_execution"]
        ps_windows = {}
        for key, entry in normalized["bursts"].items():
            grid = reference_bursts[int(key)]
            y0, y1, x0, x1 = entry["points"]["window"] or [0, grid.lines, 0, grid.samples]
            dy, dx = entry["points"]["stride"]
            roi = normalized.get("pixel_roi")
            bounds = None
            if roi and roi["space"] == "wgs84":
                # Use the same bounded geometry scan as the stack worker. The
                # resulting bounding window is the worker's candidate lattice.
                from isce2_s1.crop import plan_window
                from isce2_s1.pipeline import _tile_rows
                try:
                    bounds = plan_window(reference, grid, terrain, roi, (1, 1),
                                       _tile_rows(pair, grid.samples))["window"]
                except (OSError, ValueError) as exc:
                    plan["ready"] = False
                    plan["blocking_issues"].append({"code": getattr(exc, "code", "ROI_GEOMETRY_FAILED"),
                                                    "message": str(exc)})
                    continue
            elif roi and roi["space"] == "radar":
                bounds = roi["window"]
            if bounds is not None:
                from isce2_s1.pixel_roi import sample_window
                y0, y1, x0, x1 = sample_window((y0, y1, x0, x1), (dy, dx),
                                                bounds)
            ps_windows[key] = {"roi_window": bounds, "sample_window": [y0, y1, x0, x1],
                               "stride": [dy, dx]}
            selected_count = len(range(y0, y1, dy)) * len(range(x0, x1, dx))
            ps_windows[key]["candidate_count"] = selected_count
            if selected_count < 3:
                plan["ready"] = False
                plan["blocking_issues"].append({"code": "PS_SUPPORT_INSUFFICIENT",
                    "message": f"Burst {key} has fewer than three candidate points"})
                continue
            sparse_points += selected_count
            ps_result_bytes += selected_count * (512 + 64 * len(dates))
            model = _pipeline_config(entry["parameters"])
            if execution["mode"] == "standard":
                try:
                    _ps_budget(selected_count, len(dates), model,
                               selected_count * (len(dates) * 32 + 256))
                except NativePipelineError as exc:
                    plan["ready"] = False
                    plan["blocking_issues"].append({"code": exc.code, "message": str(exc)})
            else:
                tile = execution["tile_config"]
                bytes_per_point = len(dates) * 8 * 18 + model.network_neighbors * 128
                tile_capacity = min(tile["max_tile_points"],
                    model.max_working_memory_mb * 1024**2 // max(1, bytes_per_point))
                if tile_capacity < model.min_selected_points:
                    plan["ready"] = False
                    plan["blocking_issues"].append({"code": "PS_TILE_MEMORY_LIMIT",
                        "message": f"Burst {key} cannot hold the minimum three-point tile in max_working_memory_mb"})
                merge_minimum = _ps_merge_bytes(selected_count, len(dates), tile)
                if merge_minimum > tile["max_merge_memory_mb"] * 1024**2:
                    plan["ready"] = False
                    plan["blocking_issues"].append({"code": "PS_TILE_MERGE_MEMORY_LIMIT",
                        "message": f"Burst {key} minimum merge estimate exceeds max_merge_memory_mb"})
        # Common-reference coregistration plus the admitted disk-backed PS
        # arrays. There are no pair IFGs, looked network products or closure.
        estimated_bytes = burst_pixels * (100 + 49 * (len(dates)-1))
        estimated_bytes += sparse_points * (1 + 40 + 24 * len(dates))
        estimated_bytes += ps_result_bytes
        method = "common_reference_coregistration_plus_disk_backed_ps_stack"
    else:
        estimated_bytes = (burst_pixels * (102 + 118 * (len(dates)-1 + len(edges))) +
                           looked_pixels * (66 * (len(dates)-1) + product_bytes * len(edges) +
                                            9 * max(0, len(edges)-len(dates)+1)))
        estimated_bytes += max((_unwrap_work_disk_bytes(pair,
            (reference_bursts[index].lines // pair.looks[0], reference_bursts[index].samples // pair.looks[1]))
            for index in selected), default=0)
        method = "current_process_stack_conservative_disk_formula"
    if normalized["kind"] == "safe_sbas":
        estimated_bytes += looked_pixels * (16 * len(edges) + 64)
        method = "current_process_stack_conservative_disk_formula_plus_mintpy_export"

    if "pixel_roi" in normalized:
        estimated_bytes += burst_pixels + 512 * len(selected)
        plan["pixel_roi"] = normalized["pixel_roi"]
        plan["roi_check"] = "Master pixel membership checked after rdr2geo in the worker"
        if normalized["pixel_roi"]["space"] == "radar":
            y0, y1, x0, x1 = normalized["pixel_roi"]["window"]
            for i in selected:
                grid = reference_bursts[i]
                if y1 > grid.lines or x1 > grid.samples:
                    plan["blocking_issues"].append({"code": "ROI_OUTSIDE_GRID",
                        "message": f"Radar rectangle exceeds reference burst {i}"})
                    continue
                if normalized["kind"] == "safe_coreg":
                    continue
                params = normalized["bursts"][str(i)]["parameters"]
                if normalized["kind"] == "safe_ps":
                    if params["reference_point_id"] is None:
                        continue
                    row, col = divmod(int(params["reference_point_id"]), grid.samples)
                    supported = y0 <= row < y1 and x0 <= col < x1
                else:
                    row, col = params["reference_pixel"]
                    ay, rx = pair.looks
                    supported = y0 // ay <= row <= (y1 - 1) // ay and x0 // rx <= col <= (x1 - 1) // rx
                if not supported:
                    plan["blocking_issues"].append({"code": "ROI_REFERENCE_OUTSIDE",
                        "message": f"Chosen reference outside the radar rectangle in burst {i}"})
    temporal_support = None
    if normalized["kind"] == "safe_ps":
        per_burst = {}
        for key, settings in normalized["bursts"].items():
            model = _pipeline_config(settings["parameters"])
            selection_min = model.selection.min_observations
            estimation_min = model.estimation.min_observations
            design_columns = (2 + int(model.estimation.estimate_dem) +
                              2 * int(model.estimation.annual_motion))
            required = max(selection_min, estimation_min, design_columns + 2)
            per_burst[key] = {"available_nonreference_observations": len(dates)-1,
                "required_nonreference_observations": required,
                "unique_dates": len(dates), "annual_motion": model.estimation.annual_motion,
                "dem_error_estimation": model.estimation.estimate_dem,
                "temporal_rank_preflight": "PASSED"}
        temporal_support = per_burst
    plan["inventory"] = {"acquisitions": [{"acquisition_id": swath.acquisition_id,
        "date": swath.acquisition_id[:8], "platform": swath.platform, "absolute_orbit": swath.absolute_orbit,
        "relative_orbit": swath.relative_orbit, "direction": swath.direction, "swath": swath.swath,
        "polarization": swath.polarization, "burst_count": len(swath.bursts),
        "burst_grids": [{"index": burst.index, "lines": burst.lines, "samples": burst.samples,
                         "azimuth_interval_seconds": burst.azimuth_interval,
                         "range_pixel_spacing_m": burst.range_pixel_spacing,
                         "sensing_start_utc_seconds": burst.sensing_start} for burst in swath.bursts]}
        for _, swath in acquisitions], "reference_date": reference_date,
        "selected_reference_bursts": selected, "burst_mapping": common_mapping,
        "esd_adjacent_overlap_by_acquisition": esd_overlap_inventory if pair.coregistration == "esd" else None,
        "network_pairs": [] if normalized["kind"] in ("safe_ps", "safe_coreg") else [list(edge) for edge in edges],
        "looks": list(pair.looks), "temporal_support": {"epoch_dates": sorted(dates),
            "ps_support_by_burst": temporal_support} if normalized["kind"] == "safe_ps" else None}
    plan["resource_estimate"] = {"method": method,
        "estimated_stack_bytes": int(estimated_bytes), "estimated_stack_gib": float(estimated_bytes / 1024**3),
        "memory_limit_mb": pair.memory_limit_mb, "esd_maximum_samples": pair.esd_maximum_samples}
    if normalized["kind"] == "safe_ps":
        execution = normalized["ps_execution"]
        plan["resource_estimate"].update(ps_execution=execution,
            ps_candidate_windows=ps_windows,
            estimated_ps_result_bytes=int(ps_result_bytes),
            max_working_memory_mb=max(settings["parameters"]["max_working_memory_mb"]
                for settings in normalized["bursts"].values()),
            max_tile_points=execution.get("tile_config", {}).get("max_tile_points"),
            max_merge_memory_mb=execution.get("tile_config", {}).get("max_merge_memory_mb"))
    _archive_details(plan, acquisitions)
    plan["ready"] = not plan["blocking_issues"]
    return _verify_preflight_protocol_inventory(plan)


class _Job:
    def __init__(self, seconds, progress, cancel):
        self.end = time.monotonic() + seconds
        self.progress = progress
        self.cancel = cancel

    def check(self):
        if self.cancel is not None and self.cancel():
            _fail("CANCELLED", "processing cancelled by the caller")
        if time.monotonic() > self.end:
            _fail("DEADLINE_EXCEEDED", "job exceeded timeout_seconds")

    def cancelled(self):
        self.check()
        return False

    def emit(self, event, **context):
        self.check()
        if self.progress:
            self.progress({**event, **context})

    def step(self, name):
        self.emit({"stage": "WORKFLOW_STEP", "workflow_step": name})


def _parse_json(payload):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                _fail("MANIFEST_INVALID", "duplicate JSON object key")
            value[key] = item
        return value
    if len(payload) > _MAX_JSON_BYTES:
        _fail("MANIFEST_INVALID", "manifest exceeds 1 MiB")
    return _json_copy(json.loads(payload, object_pairs_hook=unique))


def _read_json(path):
    if Path(path).stat().st_size > _MAX_JSON_BYTES:
        _fail("MANIFEST_INVALID", "manifest exceeds 1 MiB")
    return _parse_json(Path(path).read_text(encoding="utf-8"))


def _record(path, job):
    path = Path(path).resolve(strict=True)
    before = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(4 * 1024 * 1024):
            job.check()
            digest.update(chunk)
    after = path.stat()
    identity = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
    if identity(before) != identity(after):
        _fail("INPUT_CHANGED", "input changed during hashing")
    return {"path": str(path), "bytes": after.st_size, "sha256": digest.hexdigest(),
            "identity": list(identity(after))}


def _verify_sbas_resume_inputs(report, input_path, input_format, correction_paths, job):
    current_input = _record(input_path, job)
    recorded_input = report.get("input", {})
    if (recorded_input.get("path") != current_input["path"]
            or recorded_input.get("sha256") != current_input["sha256"]
            or recorded_input.get("format") != input_format):
        _fail("RESUME_INPUT_CHANGED", "SBAS checkpoint was produced from a different input stack")
    requested = {}
    for path in correction_paths:
        item = _record(path, job)
        requested[item["path"]] = item["sha256"]
    recorded = {str(Path(item.get("path", "")).resolve()): item.get("sha256")
                for item in report.get("corrections_applied_by_engine", [])}
    if recorded != requested:
        _fail("RESUME_INPUT_CHANGED", "SBAS correction inputs differ from the committed checkpoint")


def _persist_geometry_time_contract(product_directory, contract, job, *, resume=False):
    if contract is None:
        return None
    if not isinstance(contract, dict) or contract.get("schema_version") != "insar-geometry-time-contract/1":
        _fail("GEOMETRY_TIME_CONTRACT_INVALID", "native product has an unsupported geometry/time contract")
    path = Path(product_directory) / "geometry_time_contract.json"
    if path.exists() or path.is_symlink():
        if not resume or path.is_symlink() or not path.is_file() or _read_json(path) != contract:
            _fail("GEOMETRY_TIME_CONTRACT_CHANGED", "retained geometry/time contract does not match this run")
    else:
        new_json(path, contract)
    record = _record(path, job)
    return {"file": path.name, "bytes": record["bytes"], "sha256": record["sha256"]}


def _ps_output_geometry_time_contract(metadata):
    """Make the product contract describe final PS arrays, retaining input units in lineage."""
    contract = metadata.get("geometry_time_contract") if isinstance(metadata, dict) else None
    if contract is None:
        return None
    if not isinstance(contract, dict) or contract.get("schema_version") != "insar-geometry-time-contract/1":
        _fail("GEOMETRY_TIME_CONTRACT_INVALID", "PS input has an unsupported geometry/time contract")
    source = _json_copy(contract)
    units = source.get("units")
    if not isinstance(units, dict) or not isinstance(units.get("displacement"), str) or not isinstance(units.get("velocity"), str):
        _fail("GEOMETRY_TIME_CONTRACT_INVALID", "PS input contract must identify its displacement and velocity units")
    final = _json_copy(source)
    if units.get("displacement") != "mm" or units.get("velocity") != "mm/year":
        source_bytes = json.dumps(source, sort_keys=True, ensure_ascii=True,
            separators=(",", ":"), allow_nan=False).encode("ascii")
        metadata["source_geometry_time_contract"] = source
        final["processing_lineage"] = {"input_geometry_time_contract_sha256": hashlib.sha256(source_bytes).hexdigest(),
            "input_units": {"displacement": units["displacement"], "velocity": units["velocity"]},
            "output_units": {"displacement": "mm", "velocity": "mm/year"},
            "conversion": "The PS engine writes result.h5 displacement_mm and velocity_mm_year arrays in canonical millimetres and millimetres per year."}
    final["units"] = {**units, "displacement": "mm", "velocity": "mm/year"}
    final["output_product"] = {"kind": "ps", "file": "result.h5",
        "displacement_dataset": "displacement_mm", "velocity_dataset": "velocity_mm_year",
        "displacement_units": "mm", "velocity_units": "mm/year"}
    metadata["geometry_time_contract"] = final
    return final


def _unchanged(records):
    for record in records:
        value = Path(record["path"]).stat()
        if list((value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)) != record["identity"]:
            _fail("INPUT_CHANGED", "an input changed during processing")


def _owned(root, value):
    if type(value) is not str or not value or "\0" in value or Path(value).is_absolute():
        _fail("ARTIFACT_PATH_INVALID", "artifact paths must be relative")
    parts = Path(value).parts
    if not parts or any(part in {".", ".."} for part in parts):
        _fail("ARTIFACT_PATH_INVALID", "artifact path contains an unsafe component")
    candidate = Path(root)
    for part in parts:
        candidate /= part
        if candidate.is_symlink():
            _fail("ARTIFACT_PATH_INVALID", "artifact path cannot follow symbolic links")
    path = candidate.resolve(strict=True)
    if not path.is_relative_to(Path(root).resolve()) or not path.is_file():
        _fail("ARTIFACT_PATH_INVALID", "artifact escapes its owning directory")
    return path


def _ps_budget(n, t, config, extra_bytes=0):
    # Mirrors the solver's estimate, with explicit input buffers as well.
    estimate = n * t * 8 * 14 + n * config.network_neighbors * 128 + extra_bytes
    if estimate > config.max_working_memory_mb * 1024**2:
        _fail("PS_MEMORY_LIMIT", "PS working set exceeds max_working_memory_mb; select an explicit window/stride or raise the budget")
    return estimate


def _ps_merge_bytes(n, t, tile):
    """Conservative merge estimate for the same candidate lattice used by the worker."""
    return n * (t * 8 * 8 + 192) + 2 * min(tile["max_tile_points"], n) * (t * 8 * 9 + 256)


def _require_free_space(path, required_bytes, code, message):
    parent = Path(path)
    while not parent.exists():
        parent = parent.parent
    try:
        available = shutil.disk_usage(parent).free
    except OSError as exc:
        raise NativePipelineError(code, message) from exc
    if available < required_bytes:
        _fail(code, message)


def _npy_header(stream):
    version = np.lib.format.read_magic(stream)
    if version == (1, 0):
        return np.lib.format.read_array_header_1_0(stream)
    if version == (2, 0):
        return np.lib.format.read_array_header_2_0(stream)
    _fail("PS_INPUT_INVALID", "supported numeric NPY headers are versions 1 and 2")


def _epoch_axis(values):
    values = np.asarray(values)
    if values.ndim != 1 or values.dtype.kind not in "SU" or values.dtype.hasobject:
        _fail("PS_INPUT_INVALID", "PS dates must be a one-dimensional string array")
    dates = []
    for value in values:
        try:
            value = value.decode("ascii") if isinstance(value, bytes) else str(value)
        except UnicodeDecodeError as exc:
            raise NativePipelineError("DATE_INVALID", "PS dates must use ASCII YYYYMMDD or YYYY-MM-DD") from exc
        compact = value.replace("-", "") if len(value) == 10 and value[4] == value[7] == "-" else value
        dates.append(_date(compact))
    if len(set(dates)) != len(dates):
        _fail("ACQUISITION_EPOCH_DUPLICATE", "PS input has duplicate calendar-date epochs")
    if dates != sorted(dates):
        _fail("DATE_INVALID", "PS epochs must be in strictly increasing date order")
    return dates


def _ps_temporal_support(dates, reference_date, parameters, *, source):
    """Reject impossible temporal fits before SLC or PS sample processing."""
    config = _pipeline_config(parameters)
    selection_min = config.selection.min_observations
    estimation_min = config.estimation.min_observations
    design_columns = (2 + int(config.estimation.estimate_dem)
                      + 2 * int(config.estimation.annual_motion))
    required_nonreference = max(selection_min, estimation_min, design_columns + 2)
    reference_date = _date(reference_date)
    if reference_date not in dates:
        _fail("REFERENCE_DATE", f"PS reference date {reference_date} is not present in {source}")
    available_nonreference = len(dates) - 1
    if available_nonreference < required_nonreference:
        _fail("PS_TEMPORAL_SUPPORT_INSUFFICIENT",
              f"{source} requires {required_nonreference + 1} unique dates for this model "
              f"({required_nonreference} non-reference observations; selection minimum={selection_min}, "
              f"estimator minimum={estimation_min}, design columns={design_columns}); "
              f"{len(dates)} supplied ({available_nonreference} non-reference available). "
              "Missing/nonfinite samples or per-point rank checks can require more; the reference phase is not an observation.")
    if config.estimation.annual_motion:
        day_numbers = np.asarray([(datetime.strptime(date, "%Y%m%d")
                                   - datetime.strptime(reference_date, "%Y%m%d")).days
                                  for date in dates], dtype=float)
        years = day_numbers / 365.25
        nonreference = np.asarray(dates) != reference_date
        columns = [np.ones(np.count_nonzero(nonreference)), years[nonreference]]
        columns.extend((np.sin(2 * np.pi * years[nonreference]),
                        np.cos(2 * np.pi * years[nonreference])))
        temporal_design = np.column_stack(columns)
        if np.linalg.matrix_rank(temporal_design) < temporal_design.shape[1]:
            _fail("PS_TEMPORAL_RANK_DEFICIENT",
                  f"{source} annual-motion dates do not provide full rank for intercept, velocity and annual terms")


def _safe_epoch_date(directory):
    """Read only one bounded SAFE annotation timestamp; never open measurement samples."""
    from isce2_s1.archive_safe_reader import SafeArchive
    annotations = (SafeArchive(directory).annotations if Path(directory).is_file()
                   else sorted((Path(directory) / "annotation").glob("*.xml")))
    if not annotations:
        _fail("ACQUISITION_IDENTITY_UNAVAILABLE", f"SAFE has no annotation XML: {Path(directory).name}")
    try:
        from isce2_s1.safe import _text, _utc, _xml
        root = _xml(annotations[0])
        timestamp = _utc(_text(root, "adsHeader/startTime"))
        return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y%m%d")
    except Exception as exc:
        if isinstance(exc, NativePipelineError):
            raise
        _fail("ACQUISITION_IDENTITY_INVALID",
              f"Cannot read the SAFE acquisition date from {Path(directory).name}: {exc}")


def _prepared_ps_temporal_preflight(path, parameters, execution=None):
    """Inspect bounded array headers and the small date axis, not phase samples."""
    source = Path(path)
    config = _pipeline_config(parameters)
    execution = _ps_execution(execution)
    headers, attrs, dates = {}, None, None
    if source.suffix.lower() in (".h5", ".hdf5"):
        import h5py
        with h5py.File(source, "r") as handle:
            raw = handle.attrs.get("manifest_json")
            if not isinstance(raw, (str, bytes)) or len(raw) > _MAX_JSON_BYTES:
                _fail("PS_INPUT_INVALID", "bounded manifest_json is required")
            attrs = _parse_json(raw)
            for name in _PS_ARRAYS:
                if name not in handle:
                    continue
                if not isinstance(handle.get(name, getlink=True), h5py.HardLink):
                    _fail("PS_INPUT_UNSAFE", "PS datasets must be local hard links")
                ds = handle[name]
                if not isinstance(ds, h5py.Dataset) or ds.is_virtual or ds.external:
                    _fail("PS_INPUT_UNSAFE", "virtual/external PS datasets are unsupported")
                headers[name] = (tuple(ds.shape), ds.dtype)
            _ps_headers(headers, config, execution)
            date_ds = handle["dates"]
            if math.prod(date_ds.shape) * date_ds.dtype.itemsize > _MAX_JSON_BYTES:
                _fail("PS_INPUT_INVALID", "PS date axis exceeds its 1 MiB metadata budget")
            properties = date_ds.id.get_create_plist()
            if any(properties.get_filter(i)[0] not in (1, 2, 3, 32000)
                   for i in range(properties.get_nfilters())):
                _fail("PS_INPUT_UNSAFE", "unsupported or lossy HDF5 date-axis filter")
            dates = date_ds[...]
    elif source.suffix.lower() == ".npz":
        with zipfile.ZipFile(source) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            if (len(set(names)) != len(names)
                    or set(names) - {f"{name}.npy" for name in (*_PS_ARRAYS, "manifest_json")}
                    or "manifest_json.npy" not in names
                    or (execution["mode"] == "standard" and
                        sum(entry.file_size for entry in entries) > config.max_working_memory_mb * 1024**2)):
                _fail("PS_INPUT_INVALID", "NPZ fields, duplicate entries or uncompressed byte budget are invalid")
            for name in _PS_ARRAYS:
                if name + ".npy" in names:
                    with archive.open(name + ".npy") as stream:
                        shape, _, dtype = _npy_header(stream)
                    headers[name] = (tuple(shape), dtype)
            _ps_headers(headers, config, execution)
            if archive.getinfo("dates.npy").file_size > _MAX_JSON_BYTES + 1024:
                _fail("PS_INPUT_INVALID", "PS date axis exceeds its 1 MiB metadata budget")
        with np.load(source, allow_pickle=False) as handle:
            attrs = _parse_json(str(handle["manifest_json"]))
            dates = handle["dates"]
    else:
        attrs = _read_json(source)
        paths = attrs.get("arrays")
        if type(paths) is not dict or set(paths) - set(_PS_ARRAYS):
            _fail("PS_INPUT_INVALID", "PS manifest requires canonical array path fields")
        mapped = {}
        for name, relative in paths.items():
            array_path = _owned(source.parent, relative)
            if array_path.suffix.lower() != ".npy":
                _fail("PS_INPUT_INVALID", "PS array files must be .npy")
            with array_path.open("rb") as stream:
                shape, _, dtype = _npy_header(stream)
            headers[name] = (tuple(shape), dtype)
            mapped[name] = array_path
        _ps_headers(headers, config, execution)
        date_path = mapped["dates"]
        if date_path.stat().st_size > _MAX_JSON_BYTES:
            _fail("PS_INPUT_INVALID", "PS date axis exceeds its 1 MiB metadata budget")
        dates = np.load(date_path, mmap_mode="r", allow_pickle=False)
    _object(attrs, ("schema", "wavelength_m", "reference_epoch", "phase_convention", "metadata", "arrays"),
            ("schema", "wavelength_m", "reference_epoch", "phase_convention"), "PS manifest")
    if attrs["schema"] != "psinsar.stack/1":
        _fail("PS_INPUT_INVALID", "unsupported PS input schema")
    reference_epoch = attrs["reference_epoch"]
    if type(reference_epoch) is not int or not 0 <= reference_epoch < len(dates):
        _fail("PS_INPUT_INVALID", "PS reference_epoch is outside the date axis")
    epoch_dates = _epoch_axis(dates)
    reference_date = epoch_dates[reference_epoch]
    _ps_temporal_support(epoch_dates, reference_date, parameters, source="prepared PS stack")
    n, t = headers["phase_rad"][0]
    input_bytes = sum(math.prod(shape) * dtype.itemsize for shape, dtype in headers.values())
    return {"point_count": int(n), "epoch_count": int(t), "input_array_bytes": int(input_bytes)}


def _ps_headers(headers, config, execution=None):
    if any(name not in headers for name in ("phase_rad", "xy_m", "dates", "topo_phase_per_m")):
        _fail("PS_INPUT_INVALID", "required canonical PS arrays are missing")
    shape = headers["phase_rad"][0]
    if len(shape) != 2 or shape[0] < 3 or shape[1] < 4:
        _fail("PS_INPUT_INVALID", "PS phase_rad requires at least three points and four epochs")
    n, t = shape
    shapes = {"phase_rad": {(n, t)}, "xy_m": {(n, 2)}, "dates": {(t,)},
              "topo_phase_per_m": {(n, t), (1, t), (t,)}, "amplitude": {(n, t)},
              "amplitude_dispersion": {(n,)}, "lonlat_deg": {(n, 2)}, "point_ids": {(n,)}}
    total = 0
    for name, (dimensions, dtype) in headers.items():
        allowed = "SU" if name == "dates" else "iu" if name == "point_ids" else "fiu"
        if dimensions not in shapes[name] or dtype.kind not in allowed or dtype.hasobject or dtype.itemsize > 256:
            _fail("PS_INPUT_INVALID", f"invalid shape or dtype for {name}")
        total += math.prod(dimensions) * dtype.itemsize
    execution = _ps_execution(execution)
    if execution["mode"] == "standard":
        _ps_budget(n, t, config, total)
    else:
        tile = execution["tile_config"]
        bytes_per_point = t * 8 * 18 + config.network_neighbors * 128
        tile_capacity = min(tile["max_tile_points"],
                            config.max_working_memory_mb * 1024**2 // max(1, bytes_per_point))
        if tile_capacity < config.min_selected_points:
            _fail("PS_TILE_MEMORY_LIMIT", "the memory budget cannot hold min_selected_points in one tile")


def _load_ps(path, config, job, execution=None, cache_directory=None):
    """Bounded canonical loader. HDF5 external/VDS/filter access is rejected."""
    from psinsar.model import Stack
    source = Path(path)
    execution = _ps_execution(execution)
    records = [_record(source, job)]
    arrays, headers = {}, {}
    if source.suffix.lower() in (".h5", ".hdf5"):
        import h5py
        with h5py.File(source, "r") as handle:
            raw = handle.attrs.get("manifest_json")
            if not isinstance(raw, (str, bytes)) or len(raw) > _MAX_JSON_BYTES:
                _fail("PS_INPUT_INVALID", "bounded manifest_json is required")
            attrs = _parse_json(raw)
            for name in _PS_ARRAYS:
                if name not in handle:
                    continue
                if not isinstance(handle.get(name, getlink=True), h5py.HardLink):
                    _fail("PS_INPUT_UNSAFE", "PS datasets must be local hard links")
                ds = handle[name]
                if not isinstance(ds, h5py.Dataset) or ds.is_virtual or ds.external:
                    _fail("PS_INPUT_UNSAFE", "virtual/external PS datasets are unsupported")
                props = ds.id.get_create_plist()
                if any(props.get_filter(i)[0] not in (1, 2, 3, 32000) for i in range(props.get_nfilters())):
                    _fail("PS_INPUT_UNSAFE", "unsupported or lossy HDF5 filter")
                headers[name] = (tuple(ds.shape), ds.dtype)
            _ps_headers(headers, config, execution)
            if execution["mode"] == "tiled":
                arrays["dates"] = handle["dates"][...]
            else:
                for name in headers:
                    job.check()
                    arrays[name] = handle[name][...]
    elif source.suffix.lower() == ".npz":
        with zipfile.ZipFile(source) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            if (len(set(names)) != len(names) or set(names) - {f"{name}.npy" for name in (*_PS_ARRAYS, "manifest_json")}
                    or "manifest_json.npy" not in names
                    or (execution["mode"] == "standard" and
                        sum(entry.file_size for entry in entries) > config.max_working_memory_mb * 1024**2)):
                _fail("PS_INPUT_INVALID", "NPZ fields, duplicate entries or uncompressed byte budget are invalid")
            for name in _PS_ARRAYS:
                if name + ".npy" in names:
                    with archive.open(name + ".npy") as stream:
                        shape, _, dtype = _npy_header(stream)
                    headers[name] = (tuple(shape), dtype)
            if archive.getinfo("manifest_json.npy").file_size > _MAX_JSON_BYTES:
                _fail("PS_INPUT_INVALID", "manifest_json exceeds its byte budget")
            _ps_headers(headers, config, execution)
        with np.load(source, allow_pickle=False) as handle:
            attrs = _parse_json(str(handle["manifest_json"]))
            if execution["mode"] == "tiled":
                arrays["dates"] = handle["dates"]
            else:
                for name in headers:
                    job.check()
                    arrays[name] = handle[name]
    else:
        attrs = _read_json(source)
        declared_dates = attrs.pop("dates", None)
        paths = attrs.pop("arrays", None)
        if type(paths) is not dict or set(paths) - set(_PS_ARRAYS):
            _fail("PS_INPUT_INVALID", "PS manifest requires canonical array path fields")
        mapped = {}
        for name, relative in paths.items():
            path = _owned(source.parent, relative)
            if path.suffix.lower() != ".npy":
                _fail("PS_INPUT_INVALID", "PS array files must be .npy")
            with path.open("rb") as stream:
                shape, _, dtype = _npy_header(stream)
            headers[name] = (tuple(shape), dtype)
            mapped[name] = path
        _ps_headers(headers, config, execution)
        for name, path in mapped.items():
            records.append(_record(path, job))
            arrays[name] = np.load(path, mmap_mode="r", allow_pickle=False)
        if declared_dates is not None:
            if not isinstance(declared_dates, list):
                _fail("PS_INPUT_INVALID", "PS manifest dates must be an array when declared")
            observed_dates = [value.decode("ascii") if isinstance(value, bytes) else str(value)
                              for value in arrays["dates"]]
            if observed_dates != declared_dates:
                _fail("PS_INPUT_INVALID", "PS manifest date summary differs from its canonical dates array")
    _object(attrs, ("schema", "wavelength_m", "reference_epoch", "phase_convention", "metadata"),
            ("schema", "wavelength_m", "reference_epoch", "phase_convention"), "PS manifest")
    if attrs["schema"] != "psinsar.stack/1":
        _fail("PS_INPUT_INVALID", "unsupported PS input schema")
    for value in arrays["dates"]:
        value = value.decode("ascii") if isinstance(value, bytes) else str(value)
        compact = value.replace("-", "") if len(value) == 10 and value[4] == value[7] == "-" else value
        _date(compact)
    _unchanged(records)
    if execution["mode"] == "tiled" and source.suffix.lower() in (".h5", ".hdf5", ".npz"):
        if cache_directory is None:
            _fail("PS_CACHE_REQUIRED", "tiled HDF5/NPZ input requires an owned memory-mapped cache directory")
        from psinsar.io import read_stack
        stack = read_stack(source, mmap_directory=cache_directory,
                           max_memory_mb=config.max_working_memory_mb,
                           progress=lambda stage, fraction: job.emit({"stage": stage, "fraction": fraction}, component="ps"),
                           cancel=job.cancelled)
        _unchanged(records)
    else:
        stack = Stack(**arrays, wavelength_m=attrs["wavelength_m"], reference_epoch=attrs["reference_epoch"],
                      phase_convention=attrs["phase_convention"], metadata=attrs.get("metadata", {}))
    return stack, records


def _stable_controls(stack, settings):
    ids = settings.get("stable_control_ids")
    if ids is None:
        return None
    numeric_ids = [int(value) for value in ids]
    requested = np.asarray(numeric_ids, dtype=np.int64)
    if len(requested) and not np.all(np.isin(requested, stack.point_ids)):
        _fail("CONTROL_IDS_INVALID", "stable_control_ids include absent or excluded point IDs")
    return np.isin(stack.point_ids, requested)


def _pipeline_config(parameters):
    from psinsar.pipeline import PipelineConfig
    values = dict(parameters)
    if values.get("reference_point_id") is not None:
        values["reference_point_id"] = int(values["reference_point_id"], 10) if isinstance(values["reference_point_id"], str) else values["reference_point_id"]
    return PipelineConfig.from_dict(values)


def _run_ps(stack, settings, directory, job, burst=None, *, execution=None, resume=False):
    execution = _ps_execution(execution)
    _ps_output_geometry_time_contract(stack.metadata)
    if directory.is_symlink() or (directory.exists() and not resume):
        _fail("OUTPUT_NOT_NEW", "PS product directory already exists")
    state_name = "tiled_run_state.json" if execution["mode"] == "tiled" else "run_state.json"
    if resume and directory.exists():
        state_path = directory / state_name
        if state_path.is_symlink() or (not state_path.is_file() and any(directory.iterdir())):
            _fail("RESUME_RESTART_REQUIRED", "PS stage has no valid native run-state checkpoint")
    config = _pipeline_config(settings["parameters"])
    if not directory.exists():
        output_points = stack.shape[0]
        if execution["mode"] == "tiled":
            from psinsar.tiling import TileConfig, _plan_tiles
            tile_config = TileConfig.from_dict(execution["tile_config"])
            tile_plan = _plan_tiles(stack, config, tile_config, job.cancelled)
            output_points += sum(tile.input_point_count for tile in tile_plan)
        estimated_output = output_points * (512 + 64 * stack.shape[1]) + 64 * 1024**2
        _require_free_space(directory.parent, estimated_output, "PS_DISK_LIMIT",
                            "insufficient disk for PS tile intermediates and merged result")
    progress = lambda stage, fraction: job.emit({"stage": stage, "fraction": float(fraction)}, component="ps", burst=burst)
    controls = _stable_controls(stack, settings)
    if execution["mode"] == "tiled":
        from psinsar.tiling import TileConfig, run_tiled
        result = run_tiled(stack, config, TileConfig.from_dict(execution["tile_config"]),
            output_dir=directory, resume=resume, stable_control_mask=controls,
            cancel=job.cancelled, progress=progress)
    else:
        from psinsar.pipeline import run
        result = run(stack, config, output_dir=directory, resume=resume,
                     stable_control_mask=controls, cancel=job.cancelled, progress=progress)
    contract = stack.metadata.get("geometry_time_contract")
    if contract is not None and config.reference_point_id is None:
        # The solver selects actual PS points after quality selection. Preserve
        # separate datums for disconnected components in the published contract.
        import h5py
        with h5py.File(directory / "result.h5", "r") as handle:
            manifest = json.loads(handle.attrs["manifest_json"])
        refs = manifest.get("reference_point_ids")
        if not isinstance(refs, dict) or not refs:
            _fail("REFERENCE_RESULT_INVALID", "PS solver did not report its reference points")
        refs = {str(label): str(_point_id(value, "solver reference ID")) for label, value in refs.items()}
        unique = set(refs.values())
        # Geographic scene exports carry the grid and time axis without a
        # preselected spatial datum. Record the actual solver-selected datum.
        reference = contract.setdefault("spatial_reference", {
            "point_id": None, "epoch_index": int(stack.reference_epoch),
            "epoch_date": str(stack.dates[stack.reference_epoch]).replace("-", ""),
            "physically_stable": "NOT_ESTABLISHED",
            "selection": "automatic_pending_ps_selection",
        })
        reference.update(point_id=int(next(iter(unique))) if len(unique) == 1 else None,
                         selection="internal_computational_datum",
                         reference_point_ids_by_component=refs,
                         datum_scope="single" if len(unique) == 1 else "independent_components")
    records = [_record(Path(path), job) for path in result.artifacts.values()]
    return {"kind": "ps", "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
            "stamps_parity": "NOT_ESTABLISHED", "input_points": stack.shape[0], "epochs": stack.shape[1],
            "execution": execution,
            "artifacts": [{"filename": Path(item["path"]).name, "sha256": item["sha256"], "bytes": item["bytes"]} for item in records]}


def _safe_ps_stack_legacy(root, manifest, burst, settings, job):
    """Use actual common-grid SLC, flatten phase, signed baseline and WGS84 geometry.

    The right-looking Sentinel-1 signed baseline has height sensitivity
    -4*pi*bperp/(lambda*range*sin(incidence)) for sec*conj(ref). The upstream
    ref*conj(sec) geometric phase therefore enters with a PLUS sign here.
    No constant baseline, fabricated coordinates, or unsigned baseline length.
    """
    from isce2_s1.geometry import llh_to_ecef
    from psinsar.model import Stack, wrap_phase
    config = _pipeline_config(settings["parameters"])
    dates, ref_date = manifest["dates"], manifest["reference_date"]
    sources, records, geometry_info = {}, [], None
    reference = root / "reference" / f"burst_{burst:04d}"
    sources[ref_date] = {key: reference / (key + ".npy") for key in ("slc", "valid", "geometric_phase", "bperp")}
    for epoch in dates:
        if epoch == ref_date:
            continue
        path = _owned(root, manifest["coregistered"][epoch]["manifest"])
        records.append(_record(path, job))
        receipt = _read_json(path)
        if receipt.get("status") != "COMPLETED":
            _fail("SAFE_STACK_INVALID", "coregistration receipt is not completed")
        entries = [item for item in receipt["bursts"] if item["reference_burst"] == burst]
        if len(entries) != 1:
            _fail("SAFE_STACK_INVALID", "common-reference burst is absent or duplicated")
        entry = entries[0]
        geometry = {key: entry[key] for key in ("full_shape", "wavelength", "starting_range", "range_pixel_spacing")}
        if geometry_info is None:
            geometry_info = geometry
        elif geometry != geometry_info:
            _fail("SAFE_STACK_INVALID", "epoch reference-grid metadata disagrees")
        directory = path.parent / entry["full_directory"]
        sources[epoch] = {}
        for key, filename in (("slc", "secondary"), ("valid", "valid"), ("geometric_phase", "geometric_phase"), ("bperp", "bperp")):
            relative = (directory / (filename + ".npy")).relative_to(path.parent).as_posix()
            item = _owned(path.parent, relative)
            fingerprint = _record(item, job)
            declared = receipt["artifacts"].get(relative)
            if not isinstance(declared, dict) or declared.get("sha256") != fingerprint["sha256"] or declared.get("bytes") != fingerprint["bytes"]:
                _fail("SAFE_STACK_INVALID", "coregistered array hash does not match its receipt")
            records.append(fingerprint)
            sources[epoch][key] = item
    if geometry_info is None:
        _fail("SAFE_STACK_INVALID", "secondary acquisition geometry is missing")
    h, w = geometry_info["full_shape"]
    bounds = settings["points"]["window"] or [0, h, 0, w]
    y0, y1, x0, x1 = bounds
    dy, dx = settings["points"]["stride"]
    if y1 > h or x1 > w or h * w >= 2**63:
        _fail("POINT_WINDOW_INVALID", "point window exceeds the actual reference grid")
    count = len(range(y0, y1, dy)) * len(range(x0, x1, dx))
    _ps_budget(count, len(dates), config, count * (len(dates) * 32 + 256))
    rows, cols = np.meshgrid(np.arange(y0, y1, dy), np.arange(x0, x1, dx), indexing="ij")
    rows, cols = rows.ravel(), cols.ravel()
    ids = rows * w + cols
    if config.reference_point_id not in ids:
        _fail("REFERENCE_NOT_SAMPLED", "reference_point_id is outside the requested point window/stride")
    phase = np.full((count, len(dates)), np.nan)
    amplitude = np.full_like(phase, np.nan)
    sensitivity = np.full_like(phase, np.nan)
    geometry_paths = {name: reference / (name + ".npy") for name in ("latitude", "longitude", "height", "incidenceAngle")}
    for path in (*sources[ref_date].values(), *geometry_paths.values()):
        records.append(_record(path, job))
    with np.errstate(invalid="ignore", divide="ignore"):
        def sample(path, kinds):
            array = np.load(path, mmap_mode="r", allow_pickle=False)
            try:
                if array.shape != (h, w) or array.dtype.kind not in kinds:
                    _fail("SAFE_STACK_INVALID", "array shape/dtype disagrees with reference-grid metadata")
                # Advanced indexing owns this bounded candidate vector. Close
                # each full raster mapping immediately, including on Windows.
                return np.asarray(array[rows, cols])
            finally:
                array._mmap.close()
        lat, lon, height, inc = [sample(geometry_paths[name], "f") for name in ("latitude", "longitude", "height", "incidenceAngle")]
        ref = sample(sources[ref_date]["slc"], "c").astype(np.complex128)
        ref_valid = sample(sources[ref_date]["valid"], "bui").astype(bool)
        admitted = (ref_valid & np.isfinite(ref) & (np.abs(ref) > 0) & np.isfinite(lat) & (np.abs(lat) <= 90)
                    & np.isfinite(lon) & (np.abs(lon) <= 180) & np.isfinite(height)
                    & np.isfinite(inc) & (inc > 0) & (inc < 90))
        wavelength = geometry_info["wavelength"]
        distance = geometry_info["starting_range"] + cols * geometry_info["range_pixel_spacing"]
        if (type(wavelength) not in (float, int) or not 0 < wavelength < 10
                or not np.all(np.isfinite(distance)) or np.any(distance <= 0)):
            _fail("SAFE_STACK_INVALID", "actual wavelength/range geometry is invalid")
        scale = -4 * np.pi / (wavelength * distance * np.sin(np.deg2rad(inc)))
        for index, epoch in enumerate(dates):
            job.emit({"stage": "PS_STACK_ADAPTER", "epoch": epoch, "completed_epochs": index, "total_epochs": len(dates)}, component="safe_ps", burst=burst)
            slc = sample(sources[epoch]["slc"], "c").astype(np.complex128)
            valid = sample(sources[epoch]["valid"], "bui").astype(bool)
            flatten = sample(sources[epoch]["geometric_phase"], "f")
            baseline = sample(sources[epoch]["bperp"], "f")
            # Geometry must be measured on this epoch. Do not replace a
            # missing baseline with zero, even when phase is also missing.
            admitted &= np.isfinite(flatten) & np.isfinite(baseline)
            signal_ok = ref_valid & valid & np.isfinite(slc) & (np.abs(slc) > 0) & np.isfinite(flatten)
            phase[:, index] = np.where(signal_ok, wrap_phase(np.angle(slc * ref.conj()) + flatten), np.nan)
            amplitude[:, index] = np.where(signal_ok, np.abs(slc), np.nan)
            sensitivity[:, index] = baseline * scale
        ref_index = dates.index(ref_date)
        if (np.any(np.abs(phase[admitted, ref_index]) > 1e-8)
                or np.any(np.abs(sensitivity[admitted, ref_index]) > 1e-10)):
            _fail("SAFE_STACK_INVALID", "self-reference phase/baseline is not zero")
        admitted &= np.all(np.isfinite(sensitivity), axis=1)
        anchor = np.flatnonzero((ids == config.reference_point_id) & admitted)
        if len(anchor) != 1:
            _fail("REFERENCE_GEOMETRY_INVALID", "chosen reference point lacks valid actual geometry in every epoch")
        if np.count_nonzero(admitted) < 3:
            _fail("PS_SUPPORT_INSUFFICIENT", "fewer than three points have common valid geometry")
        anchor = int(anchor[0])
        origin = [float(lat[anchor]), float(lon[anchor]), float(height[anchor])]
        xyz = llh_to_ecef(lat[admitted], lon[admitted], height[admitted])
        delta = xyz - llh_to_ecef(*origin)
        phi, lam = np.deg2rad(origin[:2])
        east = np.array([-np.sin(lam), np.cos(lam), 0.0])
        north = np.array([-np.sin(phi)*np.cos(lam), -np.sin(phi)*np.sin(lam), np.cos(phi)])
        xy = np.column_stack((delta @ east, delta @ north))
        geometry_record_by_path = {Path(item["path"]): item for item in records}
        geometry_assets = []
        for name, path in geometry_paths.items():
            identity = geometry_record_by_path.get(path.resolve())
            if identity is None:
                _fail("SAFE_STACK_INVALID", f"measured geometry asset {name} was not fingerprinted")
            geometry_assets.append({"role": name, "path_relative_to_job": path.resolve().relative_to(root.parent.resolve()).as_posix(),
                "sha256": identity["sha256"], "bytes": identity["bytes"]})
        instant_map = manifest.get("acquisition_instants_utc", {})
        acquisition_instants = [instant_map.get(date) for date in dates]
        if any(value is None for value in acquisition_instants):
            _fail("TIME_CONTRACT_MISSING", "SAFE stack manifest has no exact acquisition instant for every date")
        geometry_time_contract = {"schema_version": "insar-geometry-time-contract/1",
            "grid_id": hashlib.sha256(json.dumps({"shape": [h, w], "burst": burst,
                "geometry_assets": geometry_assets}, sort_keys=True, separators=(",", ":"),
                allow_nan=False).encode("utf-8")).hexdigest(),
            "grid": {"kind": "radar_sparse_points", "reference_burst": burst,
                "reference_date": ref_date, "full_resolution_shape": [h, w],
                "point_count": int(admitted.sum()), "looks": [1, 1],
                "point_id_formula": "row * full_grid_width + column",
                "point_selection": settings["points"],
                "coordinate_reference": "measured WGS84 geodetic lon/lat plus local ENU metres; not a map affine"},
            "geometry_assets": geometry_assets,
            "geometry_fields": {name: {"path_relative_to_job": item["path_relative_to_job"],
                "sha256": item["sha256"], "unit": "degree" if name in {"latitude", "longitude", "incidenceAngle"} else "m"}
                for name, item in ((entry["role"], entry) for entry in geometry_assets)},
            "time": {"date_labels": dates, "axis_time_basis": "UTC_INSTANT",
                "acquisition_time_basis": "UTC_INSTANT", "acquisition_instants_utc": acquisition_instants,
                "source": "SAFE adsHeader/startTime"},
            "los": {"positive": "toward_satellite", "incidence_deg": "measured per-point reference geometry",
                "phase_convention": "secondary_minus_reference", "vertical_conversion": "not_applied"},
            "spatial_reference": {"point_id": int(config.reference_point_id), "epoch_index": int(ref_index),
                "epoch_date": ref_date, "physically_stable": "NOT_ESTABLISHED"},
            "mask_semantics": {"support": "common finite measured geometry and valid reference signal at every epoch",
                "component_datum": "PS engine output is relative to the selected reference point; independent phase components are not merged"},
            "units": {"coordinates": "degree and local ENU metre", "displacement": "mm in result.h5",
                "velocity": "mm/year in result.h5"}}
        metadata = {"source_kind": "actual_common_reference_safe_stack", "reference_date": ref_date,
            "burst": burst, "full_grid_shape": [h, w], "point_id_formula": "row * full_grid_width + column",
            "point_selection": settings["points"], "requested_points": count, "admitted_points": int(admitted.sum()),
            "excluded_points_missing_common_geometry": int((~admitted).sum()),
            "geometry_admission": "finite measured geometry in every epoch and valid reference signal",
            "phase_formula": "wrap(angle(secondary * conj(reference)) + geometric_phase)",
            "topo_formula": "-4*pi*signed_bperp/(wavelength*reference_slant_range*sin(reference_incidence))",
            "look_side": "right", "coordinates": "local WGS84 ENU, east/north metres",
            "enu_origin_lat_lon_ellipsoidal_height": origin,
            "time_basis": "UTC_INSTANT", "acquisition_instants_utc": acquisition_instants,
            "geometry_time_contract": geometry_time_contract,
            "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
            "sources": [{key: item[key] for key in ("path", "bytes", "sha256")} for item in records]}
        stack = Stack(phase_rad=phase[admitted], xy_m=xy, dates=dates,
            topo_phase_per_m=sensitivity[admitted], wavelength_m=wavelength, reference_epoch=ref_index,
            phase_convention="secondary_minus_reference", amplitude=amplitude[admitted],
            lonlat_deg=np.column_stack((lon[admitted], lat[admitted])), point_ids=ids[admitted], metadata=metadata)
    _unchanged(records)
    return stack, records


def _safe_ps_stack(root, manifest, burst, settings, job, *, working_directory,
                   host_request_sha256=None, execution=None):
    """Create the canonical common-reference PS stack in bounded mmap blocks."""
    from isce2_s1.geometry import llh_to_ecef
    from psinsar.model import Stack, wrap_phase
    config = _pipeline_config(settings["parameters"])
    execution = _ps_execution(execution)
    dates, ref_date = manifest["dates"], manifest["reference_date"]
    reference = root / "reference" / f"burst_{burst:04d}"
    geometry_paths = {name: reference / (name + ".npy") for name in
                      ("latitude", "longitude", "height", "incidenceAngle", "azimuthAngle")}
    sources = {ref_date: {key: reference / (key + ".npy")
                          for key in ("slc", "valid", "geometric_phase", "bperp")}}
    records, record_by_path = [], {}
    root_manifest = root / "manifest.json"
    if _read_json(root_manifest) != manifest:
        _fail("SAFE_STACK_INVALID", "in-memory SAFE manifest differs from its committed file")
    def track(path):
        candidate = Path(path)
        try:
            # Resolve both sides before containment checks. Windows may spell
            # one temp directory through an 8.3 alias in ``root`` and its long
            # user name in paths read back from the SAFE manifest.
            resolved_root = Path(root).resolve(strict=True)
            resolved_candidate = candidate.resolve(strict=True)
            relative = resolved_candidate.relative_to(resolved_root).as_posix()
        except ValueError as exc:
            raise NativePipelineError("SAFE_STACK_INVALID", "a SAFE stack source escaped its root") from exc
        path = _owned(root, relative)
        key = str(path)
        if key not in record_by_path:
            record_by_path[key] = _record(path, job)
            if path != root_manifest.resolve():
                try:
                    relative = path.relative_to(root.resolve()).as_posix()
                except ValueError as exc:
                    raise NativePipelineError("SAFE_STACK_INVALID", "a SAFE stack source escaped its root") from exc
                declared = manifest.get("artifacts", {}).get(relative)
                if (not isinstance(declared, dict)
                        or declared.get("sha256") != record_by_path[key]["sha256"]
                        or declared.get("bytes") != record_by_path[key]["bytes"]):
                    _fail("SAFE_STACK_INVALID", "SAFE stack source does not match its committed artifact inventory")
        return record_by_path[key]
    track(root_manifest)
    geometry_info = None
    for epoch in dates:
        if epoch == ref_date:
            continue
        pair_manifest = _owned(root, manifest["coregistered"][epoch]["manifest"])
        track(pair_manifest)
        receipt = _read_json(pair_manifest)
        if receipt.get("status") != "COMPLETED":
            _fail("SAFE_STACK_INVALID", "coregistration receipt is not completed")
        entries = [item for item in receipt.get("bursts", []) if item.get("reference_burst") == burst]
        if len(entries) != 1:
            _fail("SAFE_STACK_INVALID", "common-reference burst is absent or duplicated")
        entry = entries[0]
        current = {key: entry[key] for key in ("full_shape", "wavelength", "starting_range", "range_pixel_spacing")}
        if geometry_info is None:
            geometry_info = current
        elif current != geometry_info:
            _fail("SAFE_STACK_INVALID", "epoch reference-grid metadata disagrees")
        full = pair_manifest.parent / entry["full_directory"]
        sources[epoch] = {}
        for key, filename in (("slc", "secondary"), ("valid", "valid"),
                              ("geometric_phase", "geometric_phase"), ("bperp", "bperp")):
            relative = (full / (filename + ".npy")).relative_to(pair_manifest.parent).as_posix()
            path = _owned(pair_manifest.parent, relative)
            fingerprint = track(path)
            declared = receipt.get("artifacts", {}).get(relative)
            if (not isinstance(declared, dict) or declared.get("sha256") != fingerprint["sha256"]
                    or declared.get("bytes") != fingerprint["bytes"]):
                _fail("SAFE_STACK_INVALID", "coregistered array hash does not match its receipt")
            sources[epoch][key] = path
    if geometry_info is None:
        _fail("SAFE_STACK_INVALID", "secondary acquisition geometry is missing")
    stored_shape = tuple(geometry_info["full_shape"])
    crop = manifest.get("roi_windows", {}).get(str(burst), {})
    if "storage_window" in crop:
        h, w = crop["source_shape"]
        sy, ey, sx, ex = crop["storage_window"]
        if stored_shape != (ey-sy, ex-sx):
            _fail("SAFE_STACK_INVALID", "cropped storage shape disagrees with parent window")
    else:
        h, w = stored_shape
        sy = sx = 0
    y0, y1, x0, x1 = settings["points"]["window"] or [0, h, 0, w]
    dy, dx = settings["points"]["stride"]
    if y1 > h or x1 > w or h * w >= 2**63:
        _fail("POINT_WINDOW_INVALID", "point window exceeds the actual reference grid")
    roi = manifest.get("pixel_roi")
    requested = len(range(y0, y1, dy)) * len(range(x0, x1, dx))
    if roi is not None:
        from isce2_s1.pixel_roi import inside, sample_window
        bounds = manifest["roi_windows"][str(burst)]["window"]
        if config.reference_point_id is not None:
            r, c = divmod(config.reference_point_id, w)
            if not (bounds[0] <= r < bounds[1] and bounds[2] <= c < bounds[3]):
                _fail("ROI_REFERENCE_OUTSIDE", "PS reference point outside the selected rectangle")
        y0, y1, x0, x1 = sample_window((y0, y1, x0, x1), (dy, dx), bounds)
    row_count, column_count = len(range(y0, y1, dy)), len(range(x0, x1, dx))
    count = row_count * column_count
    if count < 3:
        _fail("PS_SUPPORT_INSUFFICIENT", "point window and stride select fewer than three candidate points")
    if execution["mode"] == "standard":
        _ps_budget(count, len(dates), config, count * (len(dates) * 32 + 256))
    else:
        tile = execution["tile_config"]
        if _ps_merge_bytes(count, len(dates), tile) > tile["max_merge_memory_mb"] * 1024**2:
            _fail("PS_TILE_MERGE_MEMORY_LIMIT", "minimum merged-result memory exceeds max_merge_memory_mb")
    candidate_capacity = min(count, 16384,
        max(3, int(config.max_working_memory_mb * 1024**2 // max(1, len(dates) * 96))))
    reference_id = config.reference_point_id
    anchor_candidate = None
    if reference_id is not None:
        if not 0 <= reference_id < h * w:
            _fail("REFERENCE_NOT_SAMPLED", "reference_point_id is outside the common reference grid")
        anchor_row, anchor_col = divmod(reference_id, w)
        if (anchor_row < y0 or anchor_row >= y1 or anchor_col < x0 or anchor_col >= x1
                or (anchor_row-y0) % dy or (anchor_col-x0) % dx):
            _fail("REFERENCE_NOT_SAMPLED", "reference_point_id is outside the requested point window/stride")
        anchor_candidate = ((anchor_row-y0)//dy)*column_count + (anchor_col-x0)//dx
    work = Path(working_directory).absolute()
    if work.is_symlink() or work.exists():
        _fail("OUTPUT_NOT_NEW", "prepared SAFE PS stack directory already exists")
    _require_free_space(work.parent, count * (1 + 40 + 24 * len(dates)) + 64 * 1024**2,
                        "PS_DISK_LIMIT", "insufficient disk for the disk-backed SAFE PS stack")
    work.mkdir(parents=True)
    opened, maps = [], {}
    out = {}
    for epoch, items in sources.items():
        maps[epoch] = {}
        for key, path in items.items():
            track(path)
            array = np.load(path, mmap_mode="r", allow_pickle=False)
            opened.append(array)
            if array.shape != stored_shape:
                _fail("SAFE_STACK_INVALID", "coregistered array shape disagrees with reference-grid metadata")
            maps[epoch][key] = array
    maps["geometry"] = {}
    for name, path in geometry_paths.items():
        track(path)
        array = np.load(path, mmap_mode="r", allow_pickle=False)
        opened.append(array)
        if array.shape != stored_shape or array.dtype.kind != "f":
            _fail("SAFE_STACK_INVALID", "measured geometry shape/dtype disagrees with reference-grid metadata")
        maps["geometry"][name] = array
    for epoch, items in maps.items():
        for key, array in items.items():
            expected = "f" if key in ("geometric_phase", "bperp") else "c" if key == "slc" else "bui"
            if key in ("latitude", "longitude", "height", "incidenceAngle", "azimuthAngle"):
                continue
            if array.dtype.kind not in expected:
                _fail("SAFE_STACK_INVALID", "coregistered array dtype is invalid")

    def sample(array, rows, cols, kinds):
        if array.dtype.kind not in kinds:
            _fail("SAFE_STACK_INVALID", "sampled array dtype is invalid")
        return np.asarray(array[rows-sy, cols-sx])

    excluded_by_roi = requested - count
    admission_path = work / "admitted.npy"
    admitted = np.lib.format.open_memmap(admission_path, mode="w+", dtype="|u1", shape=(count,))
    admitted[:] = 0
    origin = None
    try:
        for start in range(0, count, candidate_capacity):
            job.check()
            stop = min(count, start + candidate_capacity)
            index = np.arange(start, stop, dtype=np.int64)
            rows = y0 + (index // column_count) * dy
            cols = x0 + (index % column_count) * dx
            lat = sample(maps["geometry"]["latitude"], rows, cols, "f")
            lon = sample(maps["geometry"]["longitude"], rows, cols, "f")
            height = sample(maps["geometry"]["height"], rows, cols, "f")
            inc = sample(maps["geometry"]["incidenceAngle"], rows, cols, "f")
            azi = sample(maps["geometry"]["azimuthAngle"], rows, cols, "f")
            ref = sample(maps[ref_date]["slc"], rows, cols, "c")
            ref_valid = sample(maps[ref_date]["valid"], rows, cols, "bui").astype(bool)
            good = (ref_valid & np.isfinite(ref) & (np.abs(ref) > 0) & np.isfinite(lat) & (np.abs(lat) <= 90)
                & np.isfinite(lon) & (np.abs(lon) <= 180) & np.isfinite(height)
                & np.isfinite(inc) & (inc > 0) & (inc < 90) & np.isfinite(azi))
            for epoch in dates:
                flatten = sample(maps[epoch]["geometric_phase"], rows, cols, "f")
                baseline = sample(maps[epoch]["bperp"], rows, cols, "f")
                good &= np.isfinite(flatten) & np.isfinite(baseline)
            if roi is not None:
                keep = inside(roi, rows, cols, lat, lon)
                excluded_by_roi += len(keep) - int(keep.sum())
                if anchor_candidate is not None and start <= anchor_candidate < stop and not keep[anchor_candidate-start]:
                    _fail("ROI_REFERENCE_OUTSIDE", "PS reference point outside the selected rectangle")
                good &= keep
            admitted[start:stop] = good
            if anchor_candidate is None:
                # The ENU coordinate origin is independent of the PS datum.
                if origin is None and np.any(good):
                    idx = int(np.flatnonzero(good)[0])
                    origin = [float(lat[idx]), float(lon[idx]), float(height[idx])]
            elif start <= anchor_candidate < stop and good[anchor_candidate-start]:
                idx = anchor_candidate-start
                origin = [float(lat[idx]), float(lon[idx]), float(height[idx])]
        admitted.flush()
        point_count = int(np.count_nonzero(admitted))
        if origin is None:
            _fail("REFERENCE_GEOMETRY_INVALID", "chosen reference point lacks valid actual geometry in every epoch")
        if point_count < 3:
            _fail("PS_SUPPORT_INSUFFICIENT", "fewer than three points have common valid geometry")
        wavelength = geometry_info["wavelength"]
        if type(wavelength) not in (float, int) or not 0 < wavelength < 10:
            _fail("SAFE_STACK_INVALID", "actual radar wavelength is invalid")
        ref_index = dates.index(ref_date)
        out = {
            "phase_rad": np.lib.format.open_memmap(work/"phase_rad.npy", mode="w+", dtype="<f8", shape=(point_count,len(dates))),
            "amplitude": np.lib.format.open_memmap(work/"amplitude.npy", mode="w+", dtype="<f8", shape=(point_count,len(dates))),
            "topo_phase_per_m": np.lib.format.open_memmap(work/"topo_phase_per_m.npy", mode="w+", dtype="<f8", shape=(point_count,len(dates))),
            "xy_m": np.lib.format.open_memmap(work/"xy_m.npy", mode="w+", dtype="<f8", shape=(point_count,2)),
            "lonlat_deg": np.lib.format.open_memmap(work/"lonlat_deg.npy", mode="w+", dtype="<f8", shape=(point_count,2)),
            "point_ids": np.lib.format.open_memmap(work/"point_ids.npy", mode="w+", dtype="<i8", shape=(point_count,)),
        }
        xyz0 = llh_to_ecef(*origin)
        phi, lam = np.deg2rad(origin[:2])
        east = np.array([-np.sin(lam), np.cos(lam), 0.0])
        north = np.array([-np.sin(phi)*np.cos(lam), -np.sin(phi)*np.sin(lam), np.cos(phi)])
        offset = 0
        with np.errstate(invalid="ignore", divide="ignore"):
            for start in range(0, count, candidate_capacity):
                job.check()
                stop = min(count, start + candidate_capacity)
                keep = np.flatnonzero(admitted[start:stop])
                if not len(keep):
                    continue
                index = start + keep
                rows = y0 + (index // column_count) * dy
                cols = x0 + (index % column_count) * dx
                lat = sample(maps["geometry"]["latitude"], rows, cols, "f")
                lon = sample(maps["geometry"]["longitude"], rows, cols, "f")
                height = sample(maps["geometry"]["height"], rows, cols, "f")
                inc = sample(maps["geometry"]["incidenceAngle"], rows, cols, "f")
                distance = geometry_info["starting_range"] + (cols-sx)*geometry_info["range_pixel_spacing"]
                if not np.all(np.isfinite(distance)) or np.any(distance <= 0):
                    _fail("SAFE_STACK_INVALID", "actual slant-range geometry is invalid")
                scale = -4*np.pi/(wavelength*distance*np.sin(np.deg2rad(inc)))
                delta = llh_to_ecef(lat, lon, height)-xyz0
                dest = slice(offset, offset+len(keep))
                out["xy_m"][dest] = np.column_stack((delta@east, delta@north))
                out["lonlat_deg"][dest] = np.column_stack((lon, lat))
                out["point_ids"][dest] = rows*w+cols
                ref = sample(maps[ref_date]["slc"], rows, cols, "c").astype(np.complex128)
                ref_valid = sample(maps[ref_date]["valid"], rows, cols, "bui").astype(bool)
                for epoch_index, epoch in enumerate(dates):
                    job.emit({"stage":"PS_STACK_ADAPTER","epoch":epoch,"completed_epochs":epoch_index,
                        "total":len(dates),"completed_points":offset,"total_points":point_count},
                        component="safe_ps",burst=burst)
                    slc = sample(maps[epoch]["slc"], rows, cols, "c").astype(np.complex128)
                    valid = sample(maps[epoch]["valid"], rows, cols, "bui").astype(bool)
                    flatten = sample(maps[epoch]["geometric_phase"], rows, cols, "f")
                    baseline = sample(maps[epoch]["bperp"], rows, cols, "f")
                    signal = ref_valid & valid & np.isfinite(slc) & (np.abs(slc)>0) & np.isfinite(flatten)
                    out["phase_rad"][dest,epoch_index] = np.where(signal,wrap_phase(np.angle(slc*ref.conj())+flatten),np.nan)
                    out["amplitude"][dest,epoch_index] = np.where(signal,np.abs(slc),np.nan)
                    out["topo_phase_per_m"][dest,epoch_index] = baseline*scale
                offset += len(keep)
        if offset != point_count or np.any(np.abs(out["phase_rad"][:,ref_index])>1e-8) or np.any(np.abs(out["topo_phase_per_m"][:,ref_index])>1e-10):
            _fail("SAFE_STACK_INVALID", "self-reference phase/baseline or point compaction is invalid")
        for array in out.values():
            array.flush()
        dates_path = work / "dates.npy"
        np.save(dates_path, np.asarray(dates, dtype="S10"), allow_pickle=False)
        prepared_artifacts = {}
        for path in [*(work / (name + ".npy") for name in out), dates_path]:
            item = _record(path, job)
            prepared_artifacts[path.name] = {"sha256": item["sha256"], "bytes": item["bytes"]}
        geometry_assets=[]
        for name,path in geometry_paths.items():
            identity=record_by_path[str(path.resolve())]
            geometry_assets.append({"role":name,"path_relative_to_job":path.resolve().relative_to(root.parent.resolve()).as_posix(),
                "sha256":identity["sha256"],"bytes":identity["bytes"]})
        instants=[manifest.get("acquisition_instants_utc",{}).get(date) for date in dates]
        if any(value is None for value in instants):
            _fail("TIME_CONTRACT_MISSING", "SAFE stack manifest has no exact acquisition instant for every date")
        contract={"schema_version":"insar-geometry-time-contract/1",
            "grid_id":hashlib.sha256(json.dumps({"shape":[h,w],"burst":burst,"geometry_assets":geometry_assets},
                sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest(),
            "grid":{"kind":"radar_sparse_points","reference_burst":burst,"reference_date":ref_date,
                "full_resolution_shape":[h,w],"point_count":point_count,"looks":[1,1],
                "point_id_formula":"row * full_grid_width + column","point_selection":settings["points"],
                "coordinate_reference":"measured WGS84 lon/lat and local ENU metres; not a map affine"},
            "geometry_assets":geometry_assets,
            "geometry_fields":{item["role"]:{"path_relative_to_job":item["path_relative_to_job"],
                "sha256":item["sha256"],"unit":"degree" if item["role"] in {"latitude","longitude","incidenceAngle","azimuthAngle"} else "m"}
                for item in geometry_assets},
            "time":{"date_labels":dates,"axis_time_basis":"UTC_INSTANT","acquisition_time_basis":"UTC_INSTANT",
                "acquisition_instants_utc":instants,"source":"SAFE adsHeader/startTime"},
            "los":{"positive":"toward_satellite","incidence_deg":"measured per-point reference geometry",
                "azimuth_deg":"measured per-point reference geometry","phase_convention":"secondary_minus_reference",
                "vertical_conversion":"not_applied"},
            "spatial_reference":{"point_id":int(reference_id) if reference_id is not None else None,
                "epoch_index":int(ref_index),"epoch_date":ref_date,"physically_stable":"NOT_ESTABLISHED",
                "selection":"user_selected" if reference_id is not None else "automatic_pending_ps_selection"},
            "mask_semantics":{"support":"finite measured geometry in every epoch and valid reference signal",
                "component_datum":"PS output relative to selected reference point; independent components not merged"},
            "units":{"coordinates":"degree and local ENU metre","displacement":"mm","velocity":"mm/year"}}
        if roi is not None:
            contract["grid"].update(pixel_roi=roi,roi_window=manifest["roi_windows"][str(burst)])
        metadata={"source_kind":"actual_common_reference_safe_stack","reference_date":ref_date,"burst":burst,
            "full_grid_shape":[h,w],"point_id_formula":"row * full_grid_width + column","point_selection":settings["points"],
            "requested_points":requested, "admitted_points":point_count,
            **({"excluded_points_outside_roi":excluded_by_roi} if roi is not None else {}),
            "excluded_points_missing_common_geometry":requested-excluded_by_roi-point_count,
            "phase_formula":"wrap(angle(secondary * conj(reference)) + geometric_phase)",
            "topo_formula":"-4*pi*signed_bperp/(wavelength*reference_slant_range*sin(reference_incidence))",
            "look_side":"right","coordinates":"local WGS84 ENU, east/north metres","enu_origin_lat_lon_ellipsoidal_height":origin,
            "time_basis":"UTC_INSTANT","acquisition_instants_utc":instants,"geometry_time_contract":contract,
            "prepared_stack_artifacts":prepared_artifacts,
            "safe_stack_manifest_sha256":hashlib.sha256(root_manifest.read_bytes()).hexdigest(),
            "host_request_sha256":host_request_sha256,"scientific_readiness":"NOT_VALIDATED","scientific_acceptance":False,
            "sources":[{key:value[key] for key in ("path","bytes","sha256")} for value in record_by_path.values()]}
        attrs={"schema":"psinsar.stack/1","wavelength_m":wavelength,"reference_epoch":int(ref_index),
            "phase_convention":"secondary_minus_reference","metadata":metadata,
            "arrays":{name:name+".npy" for name in (*out.keys(),"dates")}}
        new_json(work/"stack.json",attrs)
        stack=Stack(phase_rad=out["phase_rad"],xy_m=out["xy_m"],dates=np.load(work/"dates.npy",mmap_mode="r",allow_pickle=False),
            topo_phase_per_m=out["topo_phase_per_m"],wavelength_m=wavelength,reference_epoch=ref_index,
            phase_convention="secondary_minus_reference",amplitude=out["amplitude"],lonlat_deg=out["lonlat_deg"],
            point_ids=out["point_ids"],metadata=metadata)
        admitted._mmap.close()
        admission_path.unlink(missing_ok=True)
        _unchanged(list(record_by_path.values()))
        for array in opened:
            if isinstance(array,np.memmap) and getattr(array,"_mmap",None) is not None:
                array._mmap.close()
        return stack, list(record_by_path.values())
    except BaseException:
        for array in out.values():
            if isinstance(array, np.memmap) and getattr(array, "_mmap", None) is not None:
                array._mmap.close()
        if getattr(admitted, "_mmap", None) is not None:
            admitted._mmap.close()
        for array in opened:
            if isinstance(array,np.memmap) and getattr(array,"_mmap",None) is not None:
                array._mmap.close()
        raise


def _input_paths(spec):
    if spec["kind"].startswith("scene_"):
        paths = [Path(spec["dem"]), *[Path(value) for value in spec["preparation_manifests"].values()]]
        if isinstance(spec["asset_root"], dict):
            paths.extend(Path(path) for path in spec["asset_root"].values())
        else:
            paths.append(Path(spec["asset_root"]))
        for acquisitions in spec["acquisition_paths"].values():
            for item in acquisitions.values():
                paths.extend(Path(value) for value in item.values())
        paths.extend(Path(value) for value in spec.get("atmospheric_files", {}).values())
        for name in ("qualification_policy", "qualification_evidence"):
            if spec.get(name):
                paths.append(Path(spec[name]))
        prior = spec.get("pair_config", {}).get("esd_prior")
        if prior and prior.get("source", {}).get("evidence_path"):
            paths.append(Path(prior["source"]["evidence_path"]))
        parameters = [spec["parameters"]]
    elif spec["kind"].startswith("safe_"):
        paths = [Path(spec["dem"])]
        for item in spec["acquisitions"]:
            paths.extend(Path(value) for value in item.values())
        parameters = [entry["parameters"] for entry in spec["bursts"].values() if "parameters" in entry]
        if spec.get("qualification_policy"):
            paths.append(Path(spec["qualification_policy"]))
        prior = spec.get("pair_config", {}).get("esd_prior")
        if prior and prior.get("source", {}).get("evidence_path"):
            paths.append(Path(prior["source"]["evidence_path"]))
    else:
        paths = [Path(spec["input"])]
        parameters = [spec["parameters"]]
        # Array references are immutable too, including outputs proposed
        # below the directory that owns a canonical PS manifest.
        if spec["kind"] == "ps" and paths[0].suffix.lower() == ".json":
            paths.append(paths[0].parent)
    for config in parameters:
        paths.extend(Path(value) for value in config.get("correction_files", []))
    return paths


def _native_resume_engine_fingerprint(spec):
    digest = hashlib.sha256()
    roots = [Path(__file__).parent, Path(__file__).parents[1]]
    if spec["kind"].startswith(("safe_", "scene_")):
        import isce2_s1
        roots.append(Path(isce2_s1.__file__).parent)
    if spec["kind"] in ("ps", "safe_ps", "scene_ps"):
        import psinsar
        roots.append(Path(psinsar.__file__).parent)
    for root in roots:
        digest.update(str(root.name).encode("utf-8"))
        for path in sorted(root.glob("*.py")):
            digest.update(path.name.encode("utf-8"))
            with path.open("rb") as stream:
                while block := stream.read(1024 * 1024):
                    digest.update(block)
    if spec["kind"] in ("ps", "safe_ps", "scene_ps"):
        from psinsar.pipeline import _engine_digest
        digest.update(_engine_digest().encode("ascii"))
    if spec["kind"].startswith(("safe_", "scene_")):
        from isce2_s1.acceptance import engine_fingerprint
        digest.update(engine_fingerprint()["sha256"].encode("ascii"))
    return digest.hexdigest()


def _verify_safe_stack_checkpoint(safe_root, spec, job):
    """Verify a completed shared SAFE stack before a host job reuses it."""
    safe_root = Path(safe_root)
    if safe_root.is_symlink() or not safe_root.is_dir():
        _fail("RESUME_RESTART_REQUIRED", "SAFE preprocessing has no committed stack to resume")
    manifest_path = safe_root / "manifest.json"
    try:
        manifest = _read_json(manifest_path)
    except (OSError, ValueError) as exc:
        raise NativePipelineError("RESUME_RESTART_REQUIRED", "SAFE preprocessing stopped before its manifest was committed") from exc
    if manifest.get("status") != "COMPLETED":
        _fail("RESUME_RESTART_REQUIRED", "SAFE preprocessing was interrupted before a committed stage; start a new job")
    expected_dates = sorted(_safe_epoch_date(item["safe"]) for item in spec["acquisitions"])
    from isce2_s1.pipeline import PairConfig
    pair = PairConfig(**spec["pair_config"])
    expected_kind = "common_reference_only" if spec["kind"] in ("safe_ps", "safe_coreg") else None
    if (manifest.get("dates") != expected_dates or manifest.get("reference_date") != spec["reference_date"]
            or manifest.get("pixel_roi") != spec.get("pixel_roi")
            or manifest.get("config") != asdict(pair)
            or (expected_kind is not None and manifest.get("network", {}).get("mode") != expected_kind)):
        _fail("RESUME_IDENTITY_CHANGED", "SAFE checkpoint does not match this request/configuration")
    inputs = manifest.get("inputs")
    artifacts = manifest.get("artifacts")
    if not isinstance(inputs, list) or not isinstance(artifacts, dict) or not artifacts:
        _fail("RESUME_CHECKPOINT_INVALID", "SAFE checkpoint lacks its input or artifact hash inventory")
    for item in inputs:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            _fail("RESUME_CHECKPOINT_INVALID", "SAFE input hash inventory is invalid")
        current = _record(item["path"], job)
        if current["sha256"] != item.get("sha256") or current["bytes"] != item.get("size"):
            _fail("RESUME_INPUT_CHANGED", "A SAFE, orbit, DEM, or policy input changed since the committed stage")
    for relative, expected in artifacts.items():
        if (not isinstance(relative, str) or Path(relative).is_absolute() or ".." in Path(relative).parts
                or not isinstance(expected, dict)):
            _fail("RESUME_CHECKPOINT_INVALID", "SAFE artifact inventory contains an unsafe path")
        path = _owned(safe_root, relative)
        current = _record(path, job)
        if current["sha256"] != expected.get("sha256") or current["bytes"] != expected.get("bytes"):
            _fail("RESUME_CHECKPOINT_CORRUPT", f"Committed SAFE artifact changed: {relative}")
    from isce2_s1.acceptance import engine_fingerprint
    if manifest.get("engine_fingerprint") != engine_fingerprint():
        _fail("RESUME_ENGINE_CHANGED", "SAFE engine source/runtime changed since the committed stage")
    return manifest, sha256_file(manifest_path)


def _verify_scene_checkpoint(scene_root, spec, job):
    """Reuse only a fully committed geographic scene with intact source/artifact hashes."""
    scene_root = Path(scene_root)
    execution_path = scene_root / "embedded-scene-host-execution.json"
    manifest_path = scene_root / "manifest.json"
    try:
        execution = _read_json(execution_path)
        manifest = _read_json(manifest_path)
    except (OSError, ValueError) as exc:
        raise NativePipelineError("RESUME_RESTART_REQUIRED", "Scene processing stopped before a committed manifest") from exc
    if (execution.get("status") != "COMPLETED"
            or execution.get("scene_preparation_id") != spec["scene_request"]["scene_preparation_id"]
            or execution.get("scene_request") != spec["scene_request"]
            or type(execution.get("scientific_acceptance")) is not bool
            or manifest.get("status") != "COMPLETED"
            or manifest.get("kind") != "ISCE2_S1_GEOGRAPHIC_SCENE_STACK"
            or execution.get("embedded_result") != manifest):
        _fail("RESUME_IDENTITY_CHANGED", "Retained scene output does not match the immutable scene request")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict) or not artifacts:
        _fail("RESUME_CHECKPOINT_INVALID", "Completed scene has no hash-bound artifact inventory")
    for relative, expected in artifacts.items():
        if not isinstance(relative, str) or Path(relative).is_absolute() or ".." in Path(relative).parts:
            _fail("RESUME_CHECKPOINT_INVALID", "Scene artifact inventory contains an unsafe path")
        path = _owned(scene_root, relative)
        current = _record(path, job)
        if current["sha256"] != expected.get("sha256") or current["bytes"] != expected.get("bytes"):
            _fail("RESUME_CHECKPOINT_CORRUPT", f"Committed scene artifact changed: {relative}")
    for source in execution.get("source_fingerprints", []):
        if not isinstance(source, dict) or not isinstance(source.get("path"), str):
            _fail("RESUME_CHECKPOINT_INVALID", "Scene source fingerprint inventory is invalid")
        current = _record(source["path"], job)
        if current["sha256"] != source.get("sha256") or current["bytes"] != source.get("size_bytes"):
            _fail("RESUME_INPUT_CHANGED", "A SAFE, orbit, DEM, mask, atmosphere or evidence source changed")
    exports = execution.get("exports")
    if not isinstance(exports, dict) or not exports:
        _fail("RESUME_CHECKPOINT_INVALID", "Completed scene has no geographic export")
    from isce2_s1.export import inspect_mintpy_inputs
    inspected = inspect_mintpy_inputs(exports, cancelled=job.cancelled)
    if inspected.get("schema_valid") is not True:
        _fail("RESUME_CHECKPOINT_CORRUPT", "Retained geographic scene export no longer passes schema/hash inspection")
    if spec["kind"] == "scene_ps":
        _verify_scene_ps_stack(scene_root, execution.get("ps_stack_input"), job)
    return execution, sha256_file(manifest_path), sha256_file(execution_path)


def _verify_scene_ps_stack(scene_root, prepared, job):
    if (not isinstance(prepared, dict) or not isinstance(prepared.get("stack_path"), str)
            or not isinstance(prepared.get("artifacts"), dict)):
        _fail("SCENE_PS_INPUT_MISSING", "Scene PS checkpoint has no hash-bound canonical stack")
    scene_root = Path(scene_root)
    stack_path = Path(prepared["stack_path"])
    if scene_root.is_symlink() or stack_path.is_symlink():
        _fail("SCENE_PS_INPUT_INVALID", "Scene and prepared PS stack directories must not be symlinks")
    try:
        scene_root = scene_root.resolve(strict=True)
        stack_root = stack_path.resolve(strict=True)
    except OSError as exc:
        raise NativePipelineError("SCENE_PS_INPUT_INVALID", "Scene or prepared PS stack directory is missing") from exc
    try:
        relative = stack_root.relative_to(scene_root).as_posix()
    except ValueError as exc:
        raise NativePipelineError("SCENE_PS_INPUT_INVALID", "Prepared PS stack is outside its scene checkpoint") from exc
    if relative != "psinsar-input" or not stack_root.is_dir():
        _fail("SCENE_PS_INPUT_INVALID", "Prepared PS stack path is not the owned scene input directory")
    try:
        entries = list(stack_root.iterdir())
    except OSError as exc:
        raise NativePipelineError("SCENE_PS_INPUT_INVALID", "Prepared PS stack directory cannot be read") from exc
    expected = prepared["artifacts"]
    if (not expected or set(expected) != {path.name for path in entries}
            or any(path.is_symlink() or not path.is_file() for path in entries)
            or "stack.json" not in expected):
        _fail("RESUME_CHECKPOINT_CORRUPT", "Prepared PS stack artifact inventory changed")
    for path in entries:
        descriptor = expected.get(path.name)
        if not isinstance(descriptor, dict):
            _fail("RESUME_CHECKPOINT_CORRUPT", "Prepared PS stack artifact receipt is invalid")
        current = _record(path, job)
        if current["sha256"] != descriptor.get("sha256") or current["bytes"] != descriptor.get("bytes"):
            _fail("RESUME_CHECKPOINT_CORRUPT", f"Prepared PS stack artifact changed: {path.name}")


def _track_scene_record(records, path, job):
    current = _record(path, job)
    for item in records:
        if item.get("path") == current["path"]:
            if item.get("sha256") != current["sha256"] or item.get("bytes") != current["bytes"]:
                _fail("INPUT_CHANGED", "A scene processing input changed between stages")
            return current
    records.append(current)
    return current


def _run_scene_job(spec, target, job, *, resume, state, commit_stage, records, products):
    from .isce2_scene_embedded import execute_embedded_scene_stack

    scene_root = target / "scene"
    for path in spec["preparation_manifests"].values():
        _track_scene_record(records, path, job)
    preparation_manifests = {name: _read_json(path) for name, path in spec["preparation_manifests"].items()}
    for path in spec["preparation_manifests"].values():
        _track_scene_record(records, path, job)
    if scene_root.exists():
        stage = state["completed_stages"].get("scene")
        if not resume or stage is None:
            _fail("RESUME_RESTART_REQUIRED", "Geographic scene processing has no committed resumable checkpoint; start a new job")
        execution, manifest_hash, execution_hash = _verify_scene_checkpoint(scene_root, spec, job)
        if (stage.get("manifest_sha256") != manifest_hash
                or stage.get("execution_sha256") != execution_hash):
            _fail("RESUME_CHECKPOINT_CORRUPT", "Committed scene receipt changed")
        job.emit({"stage": "WORKFLOW_STEP", "workflow_reused": ["scene"]})
    else:
        if resume and "scene" in state["completed_stages"]:
            _fail("RESUME_CHECKPOINT_CORRUPT", "Committed scene directory is missing")
        execution = execute_embedded_scene_stack(spec["scene_request"],
            preparation_manifests=preparation_manifests, acquisition_paths=spec["acquisition_paths"],
            asset_root=spec["asset_root"], dem_file=spec["dem"], work_directory=scene_root,
            expected_build_digest=spec["scene_build_digest"],
            atmospheric_files=spec.get("atmospheric_files"),
            qualification_policy=spec.get("qualification_policy"),
            qualification_evidence=spec.get("qualification_evidence"),
            progress=lambda event: job.emit(event, component="scene"), cancelled=job.cancelled)
        if execution.get("status") != "COMPLETED":
            _fail("SCENE_RESULT_INVALID", "Embedded scene worker did not return a completed execution record")
        if spec["kind"] == "scene_ps":
            _verify_scene_ps_stack(scene_root, execution.get("ps_stack_input"), job)
        manifest_hash = sha256_file(scene_root / "manifest.json")
        execution_hash = sha256_file(scene_root / "embedded-scene-host-execution.json")
        commit_stage("scene", manifest_sha256=manifest_hash, execution_sha256=execution_hash)
    for source in execution.get("source_fingerprints", []):
        current = _track_scene_record(records, source["path"], job)
        if current["sha256"] != source.get("sha256") or current["bytes"] != source.get("size_bytes"):
            _fail("INPUT_CHANGED", "A scene source changed after its verified mosaic stage")

    _solve_scene_products(spec, target, job, execution, resume=resume, state=state,
                          commit_stage=commit_stage, records=records, products=products)


def _solve_scene_products(spec, target, job, execution, *, resume, state, commit_stage, records, products):
    """Invert a verified geographic stack through the same solver and contract for both entry points."""
    scene_root = target / "scene"
    if spec["kind"] == "scene_sbas":
        from .native_sbas_workflow import NativeSBASConfig, run_native_sbas
        job.step("input")
        exports = execution.get("exports", {})
        from isce2_s1.export import inspect_mintpy_inputs
        if inspect_mintpy_inputs(exports, cancelled=job.cancelled).get("schema_valid") is not True:
            _fail("SCENE_EXPORT_INVALID", "Geographic scene export did not pass its schema/hash checks")
        exchange = Path(exports["ifgramStack"]).resolve(strict=True)
        geometry = Path(exports["geometryRadar"]).resolve(strict=True)
        for path in (exchange, geometry, Path(exports["manifest"]).resolve(strict=True)):
            _track_scene_record(records, path, job)
        directory = target / "sbas" / "geographic_scene"
        job.step("solve")
        if resume and directory.exists():
            stage = state["completed_stages"].get("sbas")
            if stage is None:
                _fail("RESUME_RESTART_REQUIRED", "Native scene SBAS solver has no committed checkpoint")
            from .native_sbas_workflow import verify_native_sbas_output
            sbas_report = verify_native_sbas_output(directory)["run"]
            if (sha256_file(directory / "run.json") != stage.get("receipt_sha256")
                    or sha256_file(directory / "native_sbas.h5") != stage.get("data_sha256")):
                _fail("RESUME_CHECKPOINT_CORRUPT", "Committed geographic scene SBAS product changed")
            _verify_sbas_resume_inputs(sbas_report, exchange, "mintpy",
                spec["parameters"].get("correction_files", []), job)
            job.emit({"stage": "WORKFLOW_STEP", "workflow_step": "verify",
                      "workflow_reused": ["invert", "verify"]})
            contract_record = stage.get("contract_descriptor")
            if contract_record is not None:
                item = _record(directory / contract_record["file"], job)
                if item["sha256"] != contract_record.get("sha256") or item["bytes"] != contract_record.get("bytes"):
                    _fail("RESUME_CHECKPOINT_CORRUPT", "Committed scene geometry/time contract changed")
        else:
            sbas_report = run_native_sbas(exchange, directory, config=NativeSBASConfig(**spec["parameters"]),
                input_format="mintpy", progress=lambda event: job.emit(event, component="sbas", grid="geographic"),
                cancel=job.cancelled)
            contract_record = None
            contract = sbas_report.get("geometry_time_contract")
            if contract is not None:
                contract = json.loads(json.dumps(contract, allow_nan=False))
                asset = contract.get("geometry_asset")
                if not isinstance(asset, dict) or asset.get("sha256") != sha256_file(geometry):
                    _fail("GEOMETRY_ASSET_HASH_MISMATCH", "Scene geometry asset differs from the SBAS input contract")
                asset["path_relative_to_job"] = geometry.relative_to(target.resolve()).as_posix()
                contract_record = _persist_geometry_time_contract(directory, contract, job, resume=resume)
            commit_stage("sbas", receipt_sha256=sha256_file(directory / "run.json"),
                data_sha256=sha256_file(directory / "native_sbas.h5"), contract_descriptor=contract_record)
        job.emit({"stage": "WORKFLOW_CHECK",
                  "workflow_check": {"step": "verify", "code": "PRODUCT_RECEIPT_HASHED"}})
        product = {"kind": "sbas", "directory": "sbas/geographic_scene",
            "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False}
        if contract_record is not None:
            product["geometry_time_contract"] = contract_record
        products.append(product)
    else:
        prepared = execution.get("ps_stack_input")
        if not isinstance(prepared, dict) or not isinstance(prepared.get("stack_path"), str):
            _fail("SCENE_PS_INPUT_MISSING", "Scene did not return a verified geographic PS stack")
        stack_manifest = Path(prepared["stack_path"]) / "stack.json"
        job.step("input")
        stack, used = _load_ps(stack_manifest, _pipeline_config(spec["parameters"]), job,
            spec["ps_execution"], target / "ps_inputs" / "input_cache")
        records.extend(used)
        contract = stack.metadata.get("geometry_time_contract")
        if contract is not None:
            contract = json.loads(json.dumps(contract, allow_nan=False))
            asset = contract.get("geometry_asset")
            if isinstance(asset, dict) and isinstance(asset.get("name"), str):
                geometry = scene_root / "inputs" / asset["name"]
                if not geometry.is_file() or sha256_file(geometry) != asset.get("sha256"):
                    _fail("GEOMETRY_ASSET_HASH_MISMATCH", "Scene PS stack geometry differs from its exported grid")
                asset["path_relative_to_job"] = geometry.resolve().relative_to(target.resolve()).as_posix()
                stack.metadata["geometry_time_contract"] = contract
        job.step("solve")
        product = _run_ps(stack, spec, target / "ps", job,
            execution=spec["ps_execution"], resume=resume)
        contract = stack.metadata.get("geometry_time_contract")
        contract_record = _persist_geometry_time_contract(target / "ps", contract, job, resume=resume)
        commit_stage("ps", receipt_sha256=sha256_file(target / "ps" / (
            "tiled_run_state.json" if spec["ps_execution"]["mode"] == "tiled" else "run_state.json")),
            data_sha256=sha256_file(target / "ps" / "result.h5"), contract_descriptor=contract_record)
        if contract_record is not None:
            product["geometry_time_contract"] = contract_record
        products.append({**product, "directory": "ps"})


def run_native_job(spec: dict[str, Any], output_directory: Path | str, *,
                   progress: Callable[[dict[str, Any]], None] | None = None,
                   cancel: Callable[[], bool] | None = None,
                   resume: bool = False, coreg_checkpoint: Path | None = None) -> dict[str, Any]:
    """Execute or safely resume one local job, without shells or servers.

    All callbacks are cooperative and run in the caller's worker. A deadline
    is checked at I/O and numerical stage boundaries. Failed attempt records
    are retained; only job.json publishes completion.
    """
    preflight = preflight_native_job(spec)
    if not preflight["ready"]:
        reasons = "; ".join(f"{item['code']}: {item['message']}" for item in preflight["blocking_issues"])
        _fail("JOB_PREFLIGHT_BLOCKED", reasons)
    spec = preflight["normalized_specification"]
    if ("coreg_source" in spec) != (coreg_checkpoint is not None):
        _fail("COREG_SOURCE_REQUIRED", "A confirmed stack must be resolved by its owning local queue")
    bound_input_content = ((spec.get("validation_protocol") or {}).get("input_content_inventory")
        if isinstance(spec.get("validation_protocol"), dict) else None)
    if type(resume) is not bool:
        _fail("RESUME_INVALID", "resume must be boolean")
    job = _Job(spec["timeout_seconds"], progress, cancel)
    job.check()
    target = Path(output_directory).absolute()
    sources = _input_paths(spec)
    if bound_input_content is not None:
        sources.extend(Path(entry["path"]) for entry in bound_input_content["files"])
    protect_output(target, sources, new_file=False)
    if target.is_symlink() or any(target.resolve() in source.resolve().parents for source in sources):
        _fail("OUTPUT_NOT_NEW", "output directory cannot be a link or inside an input")
    if spec["kind"] == "safe_ps" and not resume and not target.exists():
        _require_free_space(target.parent, preflight["resource_estimate"]["estimated_stack_bytes"] + 64 * 1024**2,
                            "PS_DISK_LIMIT", "insufficient disk for SAFE common-reference and PS outputs")
    from ..provenance import atomic_json
    state_path = target / "native_resume.json"
    request_path = target / "request.json"
    engine_identity = _native_resume_engine_fingerprint(spec)
    if target.exists():
        if not resume:
            _fail("OUTPUT_NOT_NEW", "use resume=True only for a matching retained native job")
        if not request_path.is_file() or request_path.is_symlink():
            _fail("RESUME_RESTART_REQUIRED", "retained output has no immutable native request")
        request_hash = sha256_file(request_path)
        if request_hash != hashlib.sha256(json.dumps(spec, sort_keys=True, ensure_ascii=True,
                separators=(",", ":"), allow_nan=False).encode("ascii")).hexdigest():
            # The request writer uses deterministic sorted JSON with indentation;
            # compare parsed content as well as its retained byte hash below.
            if _read_json(request_path) != spec:
                _fail("RESUME_IDENTITY_CHANGED", "retained output belongs to a different normalized request")
        if not state_path.is_file() or state_path.is_symlink():
            _fail("RESUME_RESTART_REQUIRED", "retained output predates durable resume lineage; use a new job")
        try:
            state = _read_json(state_path)
        except (OSError, ValueError) as exc:
            raise NativePipelineError("RESUME_CHECKPOINT_INVALID", "native resume state is unreadable") from exc
        if (state.get("schema") != "insar-native-resume/1"
                or state.get("request_sha256") != request_hash
                or state.get("engine_fingerprint") != engine_identity
                or not isinstance(state.get("completed_stages"), dict)
                or not isinstance(state.get("attempts"), list)):
            _fail("RESUME_IDENTITY_CHANGED", "request, configuration, or processing engine changed")
        if resume and state.get("status") == "RUNNING":
            active_number = state.get("active_attempt")
            for previous in reversed(state["attempts"]):
                if previous.get("number") == active_number and previous.get("state") == "RUNNING":
                    previous.update(state="INTERRUPTED", finished_utc=datetime.now(timezone.utc).isoformat(),
                        error={"code": "WORKER_INTERRUPTED", "message": "Previous native worker ended before recording its attempt result"})
                    break
    else:
        target.mkdir(parents=True, exist_ok=False)
        new_json(request_path, spec)
        request_hash = sha256_file(request_path)
        state = {"schema": "insar-native-resume/1", "status": "READY",
            "request_sha256": request_hash, "engine_fingerprint": engine_identity,
            "completed_stages": {}, "attempts": []}
    started = time.monotonic()
    records, products = [], []
    attempt = {"number": len(state["attempts"])+1, "started_utc": datetime.now(timezone.utc).isoformat(),
        "resume": bool(resume), "state": "RUNNING"}
    state["attempts"].append(attempt)
    state.update(status="RUNNING", active_attempt=attempt["number"], updated_utc=datetime.now(timezone.utc).isoformat())
    atomic_json(state_path, state)

    def commit_stage(name, **details):
        state["completed_stages"][name] = {"committed_utc": datetime.now(timezone.utc).isoformat(), **details}
        state["updated_utc"] = datetime.now(timezone.utc).isoformat()
        atomic_json(state_path, state)
    try:
        kind = spec["kind"]
        job.emit({"stage": "STARTING", "kind": kind})
        if kind == "sbas":
            from .native_sbas_workflow import NativeSBASConfig, run_native_sbas
            job.step("input")
            directory = target / "sbas"
            expected_input = None
            expected_corrections = None
            if bound_input_content is not None:
                _verify_current_prepared_input_content(spec)
                expected_input = next(item for item in bound_input_content["files"] if item["role"] == "input")
                expected_corrections = {item["path"]: item for item in bound_input_content["files"]
                    if item["role"].startswith("correction:")}
                records.extend(_record(item["path"], job) for item in bound_input_content["files"])
                _verify_recorded_prepared_input_content(spec, records, job)
            if resume and directory.exists():
                if "sbas" not in state["completed_stages"]:
                    _fail("RESUME_RESTART_REQUIRED", "native SBAS solver has no resumable checkpoint for this partial attempt")
                from .native_sbas_workflow import verify_native_sbas_output
                verified = verify_native_sbas_output(directory)
                stage = state["completed_stages"]["sbas"]
                receipt_path = directory / "run.json"
                data_path = directory / "native_sbas.h5"
                if (sha256_file(receipt_path) != stage.get("receipt_sha256")
                        or sha256_file(data_path) != stage.get("data_sha256")):
                    _fail("RESUME_CHECKPOINT_CORRUPT", "committed SBAS product changed")
                sbas_report = verified["run"]
                _verify_sbas_resume_inputs(sbas_report, spec["input"], spec["input_format"],
                    spec["parameters"].get("correction_files", []), job)
                job.emit({"stage": "WORKFLOW_STEP", "workflow_reused": ["invert", "verify"]})
            else:
                sbas_report = run_native_sbas(spec["input"], directory, config=NativeSBASConfig(**spec["parameters"]),
                    input_format=spec["input_format"], progress=lambda event: job.emit(event, component="sbas"),
                    cancel=job.cancelled,
                    expected_input_sha256=expected_input["sha256"] if expected_input is not None else None,
                    expected_correction_identities=expected_corrections)
            if expected_input is not None:
                input_receipt = sbas_report.get("input", {})
                if (input_receipt.get("sha256") != expected_input["sha256"]
                        or input_receipt.get("bytes") != expected_input["size_bytes"]):
                    _fail("VALIDATION_PROTOCOL_INPUT_CHANGED",
                          "SBAS processing receipt does not match the preregistered input bytes")
                correction_receipts = sbas_report.get("corrections_applied_by_engine", [])
                actual_corrections = {item.get("path"): item.get("sha256") for item in correction_receipts
                    if isinstance(item, dict)}
                if actual_corrections != {path: item["sha256"] for path, item in expected_corrections.items()}:
                    _fail("VALIDATION_PROTOCOL_INPUT_CHANGED",
                          "SBAS processing receipt does not match the preregistered correction inputs")
            contract_record = _persist_geometry_time_contract(directory,
                sbas_report.get("geometry_time_contract"), job, resume=resume)
            commit_stage("sbas", receipt_sha256=sha256_file(directory / "run.json"),
                         data_sha256=sha256_file(directory / "native_sbas.h5"))
            job.emit({"stage": "WORKFLOW_CHECK",
                      "workflow_check": {"step": "verify", "code": "PRODUCT_RECEIPT_HASHED"}})
            product = {"kind": "sbas", "directory": "sbas", "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False}
            if contract_record is not None:
                product["geometry_time_contract"] = contract_record
            products.append(product)
        elif kind == "ps":
            job.step("input")
            if bound_input_content is not None:
                _verify_current_prepared_input_content(spec)
            stack, records = _load_ps(spec["input"], _pipeline_config(spec["parameters"]), job,
                spec["ps_execution"], target / "ps_inputs" / "input_cache")
            if bound_input_content is not None:
                _verify_recorded_prepared_input_content(spec, records, job)
            job.step("solve" if spec["ps_execution"]["mode"] == "tiled" else "select")
            product = _run_ps(stack, spec, target / "ps", job,
                execution=spec["ps_execution"], resume=resume)
            contract_record = _persist_geometry_time_contract(target / "ps",
                stack.metadata.get("geometry_time_contract"), job, resume=resume)
            commit_stage("ps", receipt_sha256=sha256_file(target / "ps" / ("tiled_run_state.json"
                         if spec["ps_execution"]["mode"] == "tiled" else "run_state.json")),
                         data_sha256=sha256_file(target / "ps" / "result.h5"))
            job.emit({"stage": "WORKFLOW_CHECK",
                      "workflow_check": {"step": "solve" if spec["ps_execution"]["mode"] == "tiled" else "write",
                                         "code": "PRODUCT_RECEIPT_HASHED"}})
            if contract_record is not None:
                product["geometry_time_contract"] = contract_record
            products.append({**product, "directory": "ps"})
        elif kind in ("scene_sbas", "scene_ps"):
            job.step("scene")
            _run_scene_job(spec, target, job, resume=resume, state=state, commit_stage=commit_stage,
                           records=records, products=products)
        else:
            from isce2_s1.pipeline import PairConfig
            from isce2_s1.stack import process_stack
            job.step("safe")
            safe_root = target / "safe_stack"
            if resume and safe_root.exists():
                manifest, safe_manifest_hash = _verify_safe_stack_checkpoint(safe_root, spec, job)
                committed = state["completed_stages"].get("safe_stack")
                if committed is not None and committed.get("manifest_sha256") != safe_manifest_hash:
                    _fail("RESUME_CHECKPOINT_CORRUPT", "committed SAFE stack manifest changed")
                commit_stage("safe_stack", manifest_sha256=safe_manifest_hash)
                job.emit({"stage": "WORKFLOW_STEP",
                    "workflow_reused": ["safe", "dem", "reference", "coreg", "sar_products"]})
            else:
                manifest = process_stack(spec["acquisitions"], spec["dem"], safe_root,
                    reference_date=spec["reference_date"], pairs=spec.get("pairs"), connections=spec.get("connections", 2),
                    config=PairConfig(**spec["pair_config"]), export_mintpy=(kind == "safe_sbas"),
                    ps_only=(kind in ("safe_ps", "safe_coreg")), pixel_roi=spec.get("pixel_roi"), publish_coreg=True,
                    retain_coreg_geometry=(kind == "safe_coreg"), coreg_checkpoint=coreg_checkpoint,
                    coreg_source=spec.get("coreg_source"),
                    qualification_policy=spec.get("qualification_policy"),
                    qualification_request=spec.get("qualification_request"),
                    progress=lambda event: job.emit(event, component="safe"), cancelled=job.cancelled)
                safe_manifest_hash = sha256_file(safe_root / "manifest.json")
                commit_stage("safe_stack", manifest_sha256=safe_manifest_hash)
            job.step("stack_verify")
            if manifest.get("status") != "COMPLETED" or set(manifest["bursts"]) != set(spec["bursts"]):
                _fail("BURSTS_MISMATCH", "every processed burst must have exactly one explicit configuration")
            records.append(_record(safe_root / "manifest.json", job))
            job.emit({"stage": "WORKFLOW_CHECK",
                      "workflow_check": {"step": "stack_verify", "code": "STACK_BURSTS_MATCH"}})
            if coreg_checkpoint is not None:
                job.emit({"stage": "WORKFLOW_STEP", "workflow_reused": ["reference", "coreg"]})
            analysis_bursts = {} if kind == "safe_coreg" else spec["bursts"]
            for key, settings in sorted(analysis_bursts.items(), key=lambda item: int(item[0])):
                burst = int(key)
                job.step(f"input:{burst}")
                job.check()
                if kind == "safe_sbas":
                    from isce2_s1.export import inspect_mintpy_inputs
                    from .native_sbas_workflow import NativeSBASConfig, run_native_sbas
                    bundle = manifest["exports"].get(key)
                    if not isinstance(bundle, dict):
                        _fail("SAFE_EXPORT_MISSING", "an unwrapped burst export is missing")
                    exchange = _owned(safe_root, bundle["ifgramStack"])
                    inspection = inspect_mintpy_inputs(exchange.parent, cancelled=job.cancelled)
                    if not inspection.get("schema_valid"):
                        _fail("SAFE_EXPORT_INVALID", "export did not pass its structural/hash checks")
                    directory = target / "sbas" / f"burst_{burst:04d}"
                    sbas_parameters = settings["parameters"]
                    if spec.get("pixel_roi") is not None:
                        from isce2_s1.pixel_roi import local_reference
                        roi_window = manifest["roi_windows"][key]
                        sbas_parameters = {**sbas_parameters, "reference_pixel": local_reference(
                            sbas_parameters["reference_pixel"],roi_window)}
                    stage_key = f"sbas:{burst}"
                    job.step(f"solve:{burst}")
                    if resume and directory.exists():
                        stage = state["completed_stages"].get(stage_key)
                        if stage is None:
                            _fail("RESUME_RESTART_REQUIRED", "native SBAS burst solver has no resumable checkpoint for this partial attempt")
                        from .native_sbas_workflow import verify_native_sbas_output
                        sbas_report = verify_native_sbas_output(directory)["run"]
                        if (sha256_file(directory/"run.json") != stage.get("receipt_sha256")
                                or sha256_file(directory/"native_sbas.h5") != stage.get("data_sha256")):
                            _fail("RESUME_CHECKPOINT_CORRUPT", "committed native SBAS burst changed")
                        _verify_sbas_resume_inputs(sbas_report, exchange, "mintpy",
                            settings["parameters"].get("correction_files", []), job)
                        job.emit({"stage": "WORKFLOW_STEP",
                            "workflow_reused": [f"invert:{burst}", f"verify:{burst}"]})
                        contract_path = directory / "geometry_time_contract.json"
                        contract_record = stage.get("contract_descriptor")
                        if contract_record is not None:
                            item = _record(contract_path, job)
                            if item["sha256"] != contract_record.get("sha256") or item["bytes"] != contract_record.get("bytes"):
                                _fail("RESUME_CHECKPOINT_CORRUPT", "committed geometry/time contract changed")
                    else:
                        sbas_report = run_native_sbas(exchange, directory, config=NativeSBASConfig(**sbas_parameters),
                            input_format="mintpy", progress=lambda event, b=burst: job.emit(event, component="sbas", burst=b), cancel=job.cancelled)
                        contract = sbas_report.get("geometry_time_contract")
                        if contract is not None:
                            geometry_asset = _owned(safe_root, bundle["geometryRadar"])
                            geometry_record = _record(geometry_asset, job)
                            if geometry_record["sha256"] != contract.get("geometry_asset", {}).get("sha256"):
                                _fail("GEOMETRY_ASSET_HASH_MISMATCH", "SAFE geometry asset changed after export")
                            # Preserve the manifest's root-relative path rather than deriving it
                            # from resolved absolute paths. On Windows, the same temp directory
                            # can resolve once through its long user name and once through its
                            # 8.3 alias, making pathlib.relative_to reject equivalent locations.
                            contract = {**contract, "geometry_asset": {**contract["geometry_asset"],
                                "path_relative_to_job": (Path("safe_stack") / bundle["geometryRadar"]).as_posix()}}
                        contract_record = _persist_geometry_time_contract(directory, contract, job, resume=resume)
                        commit_stage(stage_key, receipt_sha256=sha256_file(directory / "run.json"),
                            data_sha256=sha256_file(directory / "native_sbas.h5"), contract_descriptor=contract_record)
                    job.emit({"stage": "WORKFLOW_CHECK",
                        "workflow_check": {"step": f"verify:{burst}", "code": "PRODUCT_RECEIPT_HASHED"}})
                    product = {"kind": "sbas", "directory": str(directory.relative_to(target)), "burst": burst,
                        "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False}
                    if contract_record is not None:
                        product["geometry_time_contract"] = contract_record
                    products.append(product)
                else:
                    prepared = target / "ps_inputs" / f"burst_{burst:04d}"
                    if resume and prepared.exists():
                        if (prepared.is_symlink() or not prepared.is_dir()
                                or (prepared / "stack.json").is_symlink()
                                or not (prepared / "stack.json").is_file()):
                            _fail("RESUME_RESTART_REQUIRED", "prepared SAFE PS stack was interrupted before its manifest commit")
                        stack, _ = _load_ps(prepared / "stack.json", _pipeline_config(settings["parameters"]), job,
                            spec["ps_execution"], target / "ps_inputs" / "input_cache" / f"burst_{burst:04d}")
                    elif prepared.exists() or prepared.is_symlink():
                        _fail("OUTPUT_NOT_NEW", "prepared PS stack already exists")
                    else:
                        stack, _ = _safe_ps_stack(safe_root, manifest, burst, settings, job,
                            working_directory=prepared, host_request_sha256=request_hash,
                            execution=spec["ps_execution"])
                    prepared_metadata = stack.metadata
                    if (prepared_metadata.get("host_request_sha256") != request_hash
                            or prepared_metadata.get("safe_stack_manifest_sha256") != safe_manifest_hash):
                        _fail("RESUME_IDENTITY_CHANGED", "prepared PS stack belongs to a different request or SAFE stack")
                    prepared_artifacts = prepared_metadata.get("prepared_stack_artifacts")
                    if not isinstance(prepared_artifacts, dict) or set(prepared_artifacts) != {
                            "phase_rad.npy", "amplitude.npy", "topo_phase_per_m.npy", "xy_m.npy",
                            "lonlat_deg.npy", "point_ids.npy", "dates.npy"}:
                        _fail("RESUME_CHECKPOINT_INVALID", "prepared PS stack has no complete artifact hash inventory")
                    for filename, expected in prepared_artifacts.items():
                        artifact_path = prepared / filename
                        if artifact_path.is_symlink() or not artifact_path.is_file():
                            _fail("RESUME_CHECKPOINT_CORRUPT", f"prepared PS artifact is missing or linked: {filename}")
                        current = _record(artifact_path, job)
                        if current["sha256"] != expected.get("sha256") or current["bytes"] != expected.get("bytes"):
                            _fail("RESUME_CHECKPOINT_CORRUPT", f"prepared PS artifact changed: {filename}")
                    used = []
                    for source_record in prepared_metadata.get("sources", []):
                        current = _record(source_record.get("path", ""), job)
                        if current["sha256"] != source_record.get("sha256") or current["bytes"] != source_record.get("bytes"):
                            _fail("RESUME_INPUT_CHANGED", "a source of the prepared PS stack changed")
                        used.append(current)
                    used.append(_record(prepared / "stack.json", job))
                    used.extend(_record(prepared / filename, job) for filename in sorted(prepared_artifacts))
                    stack_manifest_sha256 = sha256_file(prepared / "stack.json")
                    prepared_stage = state["completed_stages"].get(f"ps_inputs:{burst}")
                    if (prepared_stage is not None
                            and prepared_stage.get("stack_manifest_sha256") != stack_manifest_sha256):
                        _fail("RESUME_CHECKPOINT_CORRUPT", "prepared PS stack manifest changed")
                    commit_stage(f"ps_inputs:{burst}", stack_manifest_sha256=stack_manifest_sha256,
                        artifacts=prepared_metadata.get("prepared_stack_artifacts", {}))
                    records.extend(used)
                    product_directory = target / "ps" / f"burst_{burst:04d}"
                    ps_step = "solve" if spec["ps_execution"]["mode"] == "tiled" else "select"
                    job.step(f"{ps_step}:{burst}")
                    product = _run_ps(stack, settings, product_directory, job, burst,
                        execution=spec["ps_execution"], resume=resume)
                    contract_record = _persist_geometry_time_contract(target / "ps" / f"burst_{burst:04d}",
                        stack.metadata.get("geometry_time_contract"), job, resume=resume)
                    commit_stage(f"ps:{burst}", receipt_sha256=sha256_file(product_directory / ("tiled_run_state.json"
                        if spec["ps_execution"]["mode"] == "tiled" else "run_state.json")),
                        data_sha256=sha256_file(product_directory / "result.h5"))
                    if contract_record is not None:
                        product["geometry_time_contract"] = contract_record
                    job.emit({"stage": "WORKFLOW_CHECK",
                        "workflow_check": {"step": f"{('solve' if ps_step == 'solve' else 'write')}:{burst}", "code": "PRODUCT_RECEIPT_HASHED"}})
                    products.append({**product, "directory": f"ps/burst_{burst:04d}", "burst": burst,
                                     "prepared_stack": str((prepared / "stack.json").relative_to(target))})
        for product in products:
            descriptor = product.get("geometry_time_contract")
            if descriptor is not None:
                contract_path = _owned(target, str(Path(product["directory"]) / descriptor["file"]))
                contract_record = _record(contract_path, job)
                if contract_record["sha256"] != descriptor["sha256"] or contract_record["bytes"] != descriptor["bytes"]:
                    _fail("GEOMETRY_TIME_CONTRACT_CHANGED", "product geometry/time contract changed before publication")
        if bound_input_content is not None:
            _verify_recorded_prepared_input_content(spec, records, job)
        _unchanged(records)
        job.emit({"stage": "WORKFLOW_CHECK",
                  "workflow_check": {"step": "publish", "code": "INPUTS_UNCHANGED"}})
        job.emit({"stage": "FINALIZING", "products": len(products)})
        receipt = {"schema_version": RESULT_SCHEMA_VERSION, "state": "COMPLETED", "kind": kind,
            "products": products, "elapsed_seconds": time.monotonic() - started,
            "validation_protocol": spec.get("validation_protocol"),
            "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
            "sources": [{key: item[key] for key in ("path", "bytes", "sha256")} for item in records]}
        if "coreg_source" in spec:
            receipt["coreg_source"] = spec["coreg_source"]
        receipt_path = target / "job.json"
        if receipt_path.exists() or receipt_path.is_symlink():
            if not resume or receipt_path.is_symlink() or not receipt_path.is_file():
                _fail("RESUME_CHECKPOINT_CORRUPT", "retained native job receipt conflicts with this attempt")
            retained_receipt = _read_json(receipt_path)
            if not isinstance(retained_receipt, dict):
                _fail("RESUME_CHECKPOINT_CORRUPT", "retained native job receipt is invalid")
            def resume_identity(value):
                identity = dict(value)
                identity.pop("elapsed_seconds", None)
                products = identity.get("products")
                if isinstance(products, list):
                    normalized_products = []
                    for product in products:
                        if isinstance(product, dict) and isinstance(product.get("artifacts"), list):
                            artifacts = sorted(product["artifacts"], key=lambda item: (
                                str(item.get("filename", "")), str(item.get("sha256", "")),
                                str(item.get("bytes", ""))) if isinstance(item, dict) else ("", "", ""))
                            product = {**product, "artifacts": artifacts}
                        normalized_products.append(product)
                    identity["products"] = normalized_products
                return identity

            expected_identity = resume_identity(receipt)
            retained_identity = resume_identity(retained_receipt)
            if retained_identity != expected_identity:
                _fail("RESUME_CHECKPOINT_CORRUPT", "retained native job receipt conflicts with this attempt")
            receipt = retained_receipt
        else:
            new_json(receipt_path, receipt)
        attempt.update(state="COMPLETED", finished_utc=datetime.now(timezone.utc).isoformat())
        state.update(status="COMPLETED", active_attempt=None, receipt_sha256=sha256_file(receipt_path),
                     updated_utc=datetime.now(timezone.utc).isoformat())
        atomic_json(state_path, state)
        return receipt
    except BaseException as exc:
        state_name = "CANCELLED" if isinstance(exc, KeyboardInterrupt) or getattr(exc, "code", None) == "CANCELLED" else "FAILED"
        attempt.update(state=state_name, finished_utc=datetime.now(timezone.utc).isoformat(),
            error={"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)})
        # Keep a compact lineage for every native attempt, including failures.
        try:
            durable = _read_json(state_path)
            durable["attempts"][-1] = attempt
            durable.update(status=state_name, active_attempt=None, updated_utc=datetime.now(timezone.utc).isoformat(),
                           last_error=attempt["error"])
            atomic_json(state_path, durable)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        failure_record = {"schema_version": RESULT_SCHEMA_VERSION, "state": state_name,
            "kind": spec["kind"], "attempt": attempt["number"],
            "elapsed_seconds": time.monotonic() - started, "products": products,
            "error": {"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)},
            "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False}
        try:
            new_json(target / f"failure.attempt-{attempt['number']:04d}.json", failure_record)
        except (OSError, ValueError):
            pass
        try:
            if not (target / "failure.json").exists():
                new_json(target / "failure.json", failure_record)
        except (OSError, ValueError):
            pass
        raise
