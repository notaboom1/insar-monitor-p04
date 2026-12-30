"""Run-bound, capability-scoped qualification from verified numerical evidence.

The evaluator recomputes metrics from hashed arrays and independently supplied
policy limits. A report's ``passed`` field is never an admission criterion.
Qualification concerns the exact requested outputs and comparison criteria.
It does not authenticate a reference producer, establish physical accuracy or
claim compatibility with the whole ISCE2 framework.
"""
from __future__ import annotations

from datetime import datetime, timezone
from contextvars import ContextVar
from contextlib import contextmanager
import fnmatch
import hashlib
from importlib import metadata as import_metadata
import json
import math
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import platform
import re
import shutil
import struct
import sys
import tempfile
from xml.etree import ElementTree

import numpy as np

from .errors import ProcessingError
from .runtime import check_cancelled, sha256_file, write_json

PINNED_ISCE2 = "b7702cfbd571681a133ebc5c3b23a10c78d52706"
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_VERIFIED_FILES = ContextVar("isce2_s1_qualification_verified_files", default=None)
_COMMON_LIMITS = {"min_compared_samples", "min_overlap_fraction", "max_invalid_fraction", "max_extra_support_fraction"}
_QUANTITY_LIMITS = {
    "complex": {"max_phase_rmse_rad", "max_abs_phase_bias_rad", "min_complex_correlation", "max_relative_amplitude_rmse"},
    "ecef_metres": {"max_rmse", "max_error"},
    "radians": {"max_rmse", "max_abs_bias", "max_error"},
    "metres": {"max_rmse", "max_abs_bias", "max_error"},
    "seconds": {"max_rmse", "max_abs_bias", "max_error"},
    "linear_power": {"max_rmse", "max_abs_bias", "max_error"},
    "coherence": {"max_rmse", "max_abs_bias", "max_error"},
    "mask": {"max_mismatch_fraction"},
}
CAPABILITIES = {
    "raw_focusing": {"complex"},
    "internal_calibration_gain": {"complex"},
    "internal_calibration_replica": {"complex"},
    "internal_calibration_delay": {"seconds"},
    "antenna_illumination": {"mask"},
    "radiometry": {"linear_power"},
    "geometry": {"ecef_metres"},
    "coregistration": {"complex"},
    "interferogram": {"complex"},
    "coherence": {"coherence"},
    "unwrapping": {"radians"},
    "terrain_visibility": {"mask"},
    "atmosphere": {"radians", "metres"},
    "mosaic": {"complex", "radians"},
    "los_displacement": {"metres"},
    "temporal_closure": {"radians"},
}
_REFERENCE_MATRIX_POLICIES = {
    "slc_pair": {"capability": "interferogram", "stage": "flattened_ifg", "input": "SLC",
                 "output": "IFG", "minimum_acquisitions": 2,
                 "stages": ("coregistration", "flattened_ifg"),
                 "thresholds": {"min_overlap_fraction", "max_abs_phase_bias_rad",
                                "max_phase_rmse_rad", "min_complex_correlation"}},
    "three_swath_scene": {"capability": "mosaic", "stage": "mosaic", "input": "SLC",
                          "output": "SLC_MOSAIC", "minimum_acquisitions": 1,
                          "stages": ("coregistration", "mosaic"),
                          "thresholds": {"min_overlap_fraction", "max_abs_phase_bias_rad",
                                         "max_phase_rmse_rad", "min_complex_correlation",
                                         "max_geometry_rmse_m"}},
    "multidate_stack": {"capability": "coregistration", "stage": "common_reference_stack",
                        "input": "SLC", "output": "SLC_STACK", "minimum_acquisitions": 3,
                        "stages": ("coregistration", "common_reference_stack"),
                        "thresholds": {"min_overlap_fraction", "max_abs_phase_bias_rad",
                                       "max_phase_rmse_rad", "min_complex_correlation",
                                       "max_geometry_rmse_m"}},
    "raw_focusing": {"capability": "raw_focusing", "stage": "raw_focusing", "input": "RAW",
                     "output": "SLC", "minimum_acquisitions": 1, "stages": ("raw_focusing",),
                     "thresholds": {"min_overlap_fraction", "max_abs_phase_bias_rad",
                                    "max_phase_rmse_rad", "min_complex_correlation",
                                    "max_relative_complex_error_median"}},
}


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def _digest(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _require(condition, code, message):
    if not condition:
        raise ProcessingError(code, message)


def _is_sha(value):
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def validate_reference_comparison_scope(reference, candidate):
    """Bind a matrix row to typed acquisition, capability, stage and output scope.

    The tool comparison is intentionally narrower than full qualification. This
    policy prevents labels from claiming another mission/workflow and requires
    the compared output hash to be the output of the declared final stage.
    """
    _require(isinstance(reference, dict) and isinstance(candidate, dict),
             "REFERENCE_SCOPE_INVALID", "Reference and candidate scope must be objects")
    workflow = reference.get("workflow")
    policy = _REFERENCE_MATRIX_POLICIES.get(workflow)
    _require(policy is not None, "REFERENCE_SCOPE_INVALID", "Workflow has no complex/geometry comparison policy")
    shared_fields = ("mission", "platform", "workflow", "capability", "input_product_type",
                     "output_product_type", "scene_ids", "acquisition_ids", "acquisition_count",
                     "swath_coverage", "burst_ids", "processing_stage", "stage_sequence")
    for key in shared_fields:
        _require(reference.get(key) == candidate.get(key), "REFERENCE_SCOPE_MISMATCH",
                 f"Reference and candidate disagree on typed scope field {key}")
    mission = reference.get("mission")
    _require(mission in {"S1A", "S1B", "S1C", "S1D"} and reference.get("platform") == mission,
             "REFERENCE_MISSION_MISMATCH", "Mission must exactly match the declared platform")
    _require(reference.get("capability") == policy["capability"], "REFERENCE_CAPABILITY_MISMATCH",
             "Workflow does not match the declared processing capability")
    _require(reference.get("input_product_type") == policy["input"]
             and reference.get("output_product_type") == policy["output"],
             "REFERENCE_PRODUCT_TYPE_MISMATCH", "Workflow input/output product types do not match its capability")
    _require(reference.get("processing_stage") == policy["stage"], "REFERENCE_STAGE_MISMATCH",
             "Workflow does not match the declared processing stage")
    scene_ids = reference.get("scene_ids")
    acquisition_ids = reference.get("acquisition_ids")
    count = reference.get("acquisition_count")
    _require(isinstance(scene_ids, list) and scene_ids and all(isinstance(x, str) and x for x in scene_ids)
             and len(set(scene_ids)) == len(scene_ids), "REFERENCE_ACQUISITIONS_INVALID",
             "Scene identifiers must be nonempty and unique")
    _require(acquisition_ids == scene_ids and type(count) is int and count == len(scene_ids)
             and count >= policy["minimum_acquisitions"], "REFERENCE_ACQUISITIONS_INVALID",
             "Acquisition identities/count do not satisfy the workflow scope")
    swaths = reference.get("swath_coverage")
    _require(isinstance(swaths, list) and swaths and all(isinstance(item, str) for item in swaths)
             and len(set(swaths)) == len(swaths)
             and set(swaths) <= {"IW1", "IW2", "IW3"}, "REFERENCE_SWATH_SCOPE_INVALID",
             "Swath coverage must list unique IW swaths")
    if workflow == "three_swath_scene":
        _require(set(swaths) == {"IW1", "IW2", "IW3"}, "REFERENCE_SWATH_SCOPE_INVALID",
                 "Three-swath capability requires IW1, IW2 and IW3 evidence")
    bursts = reference.get("burst_ids")
    _require(isinstance(bursts, list) and bursts and len(set(map(str, bursts))) == len(bursts)
             and all((type(item) is int and item >= 0) or (isinstance(item, str) and item.strip())
                     for item in bursts), "REFERENCE_BURST_SCOPE_INVALID",
             "Burst coverage must list unique nonnegative IDs")
    stages = reference.get("stage_sequence")
    _require(isinstance(stages, list) and stages == list(policy["stages"]),
             "REFERENCE_STAGE_INVENTORY_INVALID", "Required processing stages are missing or out of order")
    for item in (reference, candidate):
        run_id = item.get("run_id")
        _require(isinstance(run_id, str) and run_id.strip(), "REFERENCE_RUN_BINDING_INVALID",
                 "Each side must identify its exact producing run")
        stage_hashes = item.get("stage_hashes")
        output_hashes = item.get("output_hashes")
        _require(isinstance(stage_hashes, dict) and set(stage_hashes) == set(stages)
                 and all(_is_sha(value) for value in stage_hashes.values()),
                 "REFERENCE_STAGE_BINDING_INVALID", "Every required stage must have a SHA-256 output binding")
        _require(isinstance(output_hashes, dict) and set(output_hashes) == {"complex_sha256", "mask_sha256"}
                 and all(_is_sha(value) for value in output_hashes.values()),
                 "REFERENCE_OUTPUT_BINDING_INVALID", "Compared complex/mask outputs must be hash-bound")
        _require(stage_hashes[stages[-1]] == output_hashes["complex_sha256"],
                 "REFERENCE_STAGE_BINDING_INVALID", "Final stage hash must bind the compared complex output")
    _require(reference["run_id"] != candidate["run_id"], "REFERENCE_RUN_BINDING_INVALID",
             "Reference and candidate must identify distinct producing runs")
    _require(reference.get("input_hashes") == candidate.get("input_hashes"),
             "REFERENCE_INPUT_IDENTITY_MISMATCH", "Reference and candidate must use the same acquisition inputs")
    return {"mission": mission, "platform": mission, "workflow": workflow,
            "capability": policy["capability"], "input_product_type": policy["input"],
            "output_product_type": policy["output"], "acquisition_count": count,
            "acquisition_ids": acquisition_ids, "swath_coverage": swaths,
            "burst_ids": bursts, "processing_stage": policy["stage"],
            "stage_sequence": stages, "required_thresholds": sorted(policy["thresholds"])}


def _time(value, label):
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError, TypeError) as exc:
        raise ProcessingError("QUALIFICATION_TIMESTAMP", f"{label} must be an ISO timestamp with timezone") from exc
    _require(result.tzinfo is not None, "QUALIFICATION_TIMESTAMP", f"{label} has no timezone")
    return result.astimezone(timezone.utc)


def _read_json(path, *, maximum_bytes=8 * 1024**2):
    path = Path(path)
    _require(path.stat().st_size <= maximum_bytes, "QUALIFICATION_RESOURCE_LIMIT", "JSON evidence exceeds the size limit")
    def unique_pairs(pairs):
        output = {}
        for key, value in pairs:
            _require(key not in output, "QUALIFICATION_JSON", f"Duplicate JSON key: {key}")
            output[key] = value
        return output
    with path.open(encoding="utf-8") as stream:
        value = json.load(stream, object_pairs_hook=unique_pairs,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"Nonfinite JSON {value}")))
    _require(isinstance(value, dict), "QUALIFICATION_JSON", "Expected a JSON object")
    return value


_PROCESSING_ENGINE = ContextVar('isce2_s1_processing_engine', default=None)


@contextmanager
def processing_engine_session():
    """Reuse the processor identity within one run; recheck it before returning."""
    if _PROCESSING_ENGINE.get() is not None:
        yield
        return
    state = {}
    token = _PROCESSING_ENGINE.set(state)
    try:
        yield
        if state and engine_fingerprint()['sha256'] != state['identity']['sha256']:
            raise ProcessingError('ENGINE_CHANGED', 'Processor code or native runtime changed during processing')
    finally:
        _PROCESSING_ENGINE.reset(token)


def processing_engine_fingerprint():
    state = _PROCESSING_ENGINE.get()
    if state is None:
        return engine_fingerprint()
    if 'identity' not in state:
        state['identity'] = engine_fingerprint()
    return state['identity']


def engine_fingerprint(package_directory=None):
    """Hash installed processor code/native bytes and numerical runtime versions.

    This identifies actual artifacts, not a self-asserted version string. It
    performs no compilation, network operation or dependency installation.
    """
    directory = Path(package_directory or Path(__file__).resolve().parent).resolve(strict=True)
    files = {}
    for path in sorted(directory.rglob("*.py")):
        _require(directory in path.resolve().parents, "ENGINE_FINGERPRINT_PATH", "Processor source escapes its package directory")
        files[path.relative_to(directory).as_posix()] = sha256_file(path)
    native = directory / "lib"
    if native.is_dir():
        for path in sorted(native.iterdir()):
            if path.is_file() and path.suffix.lower() in {".dll", ".so", ".dylib"}:
                _require(directory in path.resolve().parents, "ENGINE_FINGERPRINT_PATH", "Native library escapes its package directory")
                files[path.relative_to(directory).as_posix()] = sha256_file(path)
    frozen = None
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).resolve(strict=True)
        files["@frozen/executable"] = sha256_file(executable)
        frozen_root = Path(getattr(sys, "_MEIPASS", executable.parent)).resolve(strict=True)
        archives = []
        for archive in sorted(frozen_root.rglob("*")):
            if archive.is_file() and archive.suffix.lower() == ".pyz":
                _require(frozen_root in archive.resolve().parents, "ENGINE_FINGERPRINT_PATH", "Frozen archive escapes its runtime directory")
                name = archive.relative_to(frozen_root).as_posix()
                files["@frozen/pyz/"+name] = sha256_file(archive)
                archives.append(name)
        frozen = {"executable_name": executable.name, "external_pyz_archives": archives,
                  "source_binding": "actual_executable_and_external_pyz_bytes"}
    _require(files, "ENGINE_FINGERPRINT_EMPTY", "No processor source/native/container artifacts were found")
    versions = {"python": platform.python_version()}
    for name in ("numpy", "scipy", "tifffile", "h5py", "bpack", "bitstruct", "pyerfa"):
        try:
            versions[name] = import_metadata.version(name)
        except import_metadata.PackageNotFoundError:
            versions[name] = "NOT_INSTALLED"
    body = {"schema_version": "1.0", "algorithm": "sha256-canonical-json-v1",
            "files": files, "runtime": versions, "platform": sys.platform, "machine": platform.machine(),
            "frozen_container": frozen}
    return {**body, "sha256": _digest(body)}


def _validate_engine(value):
    _require(isinstance(value, dict) and value.get("algorithm") == "sha256-canonical-json-v1",
             "ENGINE_FINGERPRINT_MISSING", "Run has no supported actual engine fingerprint")
    payload = {key: item for key, item in value.items() if key != "sha256"}
    _require(_is_sha(value.get("sha256")) and _digest(payload) == value["sha256"],
             "ENGINE_FINGERPRINT_INVALID", "Engine fingerprint digest does not match its contents")
    _require(isinstance(value.get("files"), dict) and value["files"] and
             all(_is_sha(item) for item in value["files"].values()),
             "ENGINE_FINGERPRINT_INVALID", "Engine fingerprint must contain file hashes")
    return value["sha256"]


def input_fingerprint(record):
    """Content identity of all actual input records, independent of mount paths."""
    inputs = record.get("inputs")
    _require(isinstance(inputs, list) and inputs, "INPUT_FINGERPRINTS_MISSING", "Run must list its actual hashed inputs")
    entries = []
    for item in inputs:
        _require(isinstance(item, dict) and _is_sha(item.get("sha256")),
                 "INPUT_FINGERPRINTS_INVALID", "Each input needs an actual SHA-256")
        size = item.get("size", item.get("bytes", item.get("size_bytes")))
        _require(type(size) is int and size >= 0, "INPUT_FINGERPRINTS_INVALID", "Each input needs a nonnegative byte count")
        entries.append((item["sha256"], size))
    return _digest(sorted(entries))


def run_fingerprint(record):
    """Stable identity before/after attaching qualification to the same run.

    Mutable status/presentation fields are excluded. Configuration, content-
    identified inputs, actual artifact inventory and all processing metadata
    remain bound. The evaluator separately requires COMPLETED status.
    """
    excluded = {"qualification", "scientific_acceptance", "scientific_readiness", "acceptance",
                "manifest_path", "elapsed_seconds", "started_utc", "completed_utc", "status", "kind", "error"}
    body = {key: value for key, value in record.items() if key not in excluded and key != "inputs"}
    body["input_fingerprint"] = input_fingerprint(record)
    return _digest(body)


def _policy(path):
    path = Path(path).resolve(strict=True)
    body = _read_json(path)
    _require(body.get("schema_version") == "1.0" and body.get("kind") == "ISCE2_S1_QUALIFICATION_POLICY",
             "QUALIFICATION_POLICY_SCHEMA", "Unsupported qualification policy schema")
    _require(isinstance(body.get("policy_id"), str) and body["policy_id"].strip(),
             "QUALIFICATION_POLICY_SCHEMA", "Policy must have a nonempty policy_id")
    _time(body.get("created_utc"), "Policy created_utc")
    scope = body.get("scope", {})
    _require(isinstance(scope, dict) and scope.get("sensor") == "Sentinel-1" and scope.get("product_type") in {"SLC", "RAW"},
             "QUALIFICATION_SCOPE", "Policy must explicitly scope Sentinel-1 SLC or RAW processing")
    if scope["product_type"] == "SLC":
        _require(scope.get("mode") == "IW", "QUALIFICATION_SCOPE", "This SLC processor's declared mode is IW")
        for name, supported in (("swaths", {"IW1", "IW2", "IW3"}), ("polarizations", {"VV", "VH", "HH", "HV"})):
            values = scope.get(name)
            _require(isinstance(values, list) and values and all(isinstance(value, str) for value in values) and
                     len(set(values)) == len(values) and all(value in supported for value in values),
                     "QUALIFICATION_SCOPE", f"Invalid or missing policy {name}")
    else:
        _require(scope.get("mode") == "RAW_PULSES" and isinstance(scope.get("selection"), dict) and
                 isinstance(scope.get("platforms"), list) and scope["platforms"],
                 "QUALIFICATION_SCOPE", "RAW scope needs explicit RAW_PULSES mode, platforms and instrument selection")
    oracle = body.get("reference_engine")
    _require(isinstance(oracle, dict) and oracle.get("name") in {"ISCE2", "ISCE3", "ESA_IPF"} and
             isinstance(oracle.get("revision"), str) and oracle["revision"].strip(),
             "QUALIFICATION_REFERENCE", "Policy needs an explicit reference engine and pinned revision")
    if oracle["name"] == "ISCE2":
        _require(oracle["revision"] == PINNED_ISCE2, "QUALIFICATION_REFERENCE", "ISCE2 reference must use the audited pinned commit")
    gates = body.get("capabilities")
    _require(isinstance(gates, dict) and gates, "QUALIFICATION_POLICY_SCHEMA", "Policy needs explicit capability gates")
    for name, gate in gates.items():
        _require(name in CAPABILITIES and isinstance(gate, dict) and gate.get("quantity") in CAPABILITIES[name],
                 "QUALIFICATION_CAPABILITY", f"Unsupported capability/quantity: {name}")
        _require(isinstance(gate.get("processing_stage"), str) and gate["processing_stage"].strip(),
                 "QUALIFICATION_POLICY_SCHEMA", f"Missing processing stage for {name}")
        patterns = gate.get("artifact_patterns", [])
        datasets = gate.get("hdf5_datasets", [])
        _require(isinstance(patterns, list) and isinstance(datasets, list) and (patterns or datasets) and
                 all(isinstance(p, str) and p for p in patterns),
                 "QUALIFICATION_POLICY_SCHEMA", f"{name} needs explicit artifact_patterns or hdf5_datasets")
        for pattern in patterns:
            _safe_relative(pattern)
            _require(pattern.endswith(".npy"), "QUALIFICATION_POLICY_SCHEMA", "Numerical gates must select actual .npy outputs")
        for dataset in datasets:
            _require(isinstance(dataset, dict), "QUALIFICATION_POLICY_SCHEMA", "HDF5 scope needs a dataset descriptor")
            _safe_relative(dataset.get("artifact_pattern"))
            _require(dataset["artifact_pattern"].endswith((".h5", ".hdf5")), "QUALIFICATION_POLICY_SCHEMA", "HDF5 scope must select HDF5 artifacts")
            _safe_relative(dataset.get("dataset"))
            indices = dataset.get("indices")
            _require(indices is None or indices == "all" or
                     (isinstance(indices, list) and indices and all(type(i) is int and i >= 0 for i in indices) and len(set(indices)) == len(indices)),
                     "QUALIFICATION_POLICY_SCHEMA", "HDF5 indices must be omitted, 'all', or an explicit unique nonnegative integer list")
        limits = gate.get("limits")
        expected = _COMMON_LIMITS | _QUANTITY_LIMITS[gate["quantity"]]
        _require(isinstance(limits, dict) and set(limits) == expected,
                 "QUALIFICATION_POLICY_LIMITS", f"{name} requires exactly these predefined limits: {sorted(expected)}")
        for key, value in limits.items():
            _require(type(value) in {int, float} and math.isfinite(value) and value >= 0,
                     "QUALIFICATION_POLICY_LIMITS", f"Invalid limit {name}.{key}")
            if "fraction" in key or key == "min_complex_correlation":
                _require(value <= 1, "QUALIFICATION_POLICY_LIMITS", f"Fraction/correlation limit {key} exceeds 1")
            if key == "min_compared_samples":
                _require(type(value) is int and value >= 1, "QUALIFICATION_POLICY_LIMITS", "At least one sample must be required")
        if gate["quantity"] in {"radians", "metres"}:
            _require(isinstance(gate.get("phase_or_displacement_datum"), str) and gate["phase_or_displacement_datum"].strip(),
                     "QUALIFICATION_POLICY_SCHEMA", "Scalar phase/displacement comparison requires a declared common datum")
    tests = body.get("windows_required_tests", [])
    _require(isinstance(tests, list) and all(isinstance(x, str) and x for x in tests),
             "QUALIFICATION_POLICY_SCHEMA", "windows_required_tests must contain complete JUnit case IDs")
    return body, sha256_file(path)


def prepare_qualification(policy_path, required_capabilities):
    """Create the request to record before processing; no evidence is approved."""
    policy, digest = _policy(policy_path)
    capabilities = _requested(required_capabilities, policy)
    return {"schema_version": "1.0", "policy_id": policy["policy_id"], "policy_sha256": digest,
            "required_capabilities": capabilities, "prepared_utc": datetime.now(timezone.utc).isoformat(),
            "scope": policy["scope"]}


def _requested(values, policy):
    _require(isinstance(values, (list, tuple)) and values and all(isinstance(x, str) for x in values),
             "QUALIFICATION_CAPABILITY", "Explicit requested capability names are required")
    _require(len(set(values)) == len(values), "QUALIFICATION_CAPABILITY", "Duplicate requested capabilities")
    _require(all(x in policy["capabilities"] for x in values),
             "QUALIFICATION_CAPABILITY", "Every requested capability needs its own predefined policy gate")
    return sorted(values)


def _safe_relative(value):
    _require(isinstance(value, str) and value and "\\" not in value,
             "QUALIFICATION_PATH", "Evidence paths must be nonempty relative POSIX paths")
    path = PurePosixPath(value)
    _require(not path.is_absolute() and all(part not in {"", ".", ".."} and ":" not in part for part in path.parts),
             "QUALIFICATION_PATH", "Evidence path escapes its declared directory")
    return path


def _verified_file(root, descriptor, *, suffix=None, cancelled=None):
    _require(isinstance(descriptor, dict) and _is_sha(descriptor.get("sha256")),
             "EVIDENCE_DESCRIPTOR", "File evidence needs its exact SHA-256")
    relative = _safe_relative(descriptor.get("path"))
    root = Path(root).resolve(strict=True)
    path = root.joinpath(*relative.parts).resolve(strict=True)
    _require(root in path.parents and path.is_file() and (suffix is None or path.suffix == suffix),
             "QUALIFICATION_PATH", "Evidence file must remain beneath its directory with the required format")
    before = path.stat()
    identity = (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
    cache = _VERIFIED_FILES.get()
    entry = None if cache is None else cache.get(str(path))
    actual = entry[1] if entry is not None and entry[0] == identity else sha256_file(path, cancelled=cancelled)
    after = path.stat()
    _require(identity == (after.st_size, after.st_mtime_ns, after.st_ctime_ns), "EVIDENCE_CHANGED", "An evidence file changed while its checksum was read")
    if cache is not None:
        cache[str(path)] = (identity, actual)
    _require(actual == descriptor["sha256"],
             "EVIDENCE_HASH_MISMATCH", f"Evidence changed: {relative}")
    return path


def _artifact(root, descriptor, inventory, *, cancelled=None):
    _require(isinstance(descriptor, dict), "EVIDENCE_DESCRIPTOR", "Candidate artifact descriptor is required")
    name = descriptor.get("run_artifact")
    _safe_relative(name)
    _require(name in inventory and isinstance(inventory[name], dict) and
             inventory[name].get("sha256") == descriptor.get("sha256") and _is_sha(descriptor.get("sha256")),
             "CANDIDATE_NOT_RUN_BOUND", f"Candidate is not the exact inventoried run output: {name}")
    path = _verified_file(root, {"path": name, "sha256": descriptor["sha256"]}, cancelled=cancelled)
    _require(path.suffix in {".npy", ".h5", ".hdf5"}, "EVIDENCE_ARRAY_TYPE", "Numerical artifacts must be NPY or HDF5")
    expected_size = inventory[name].get("bytes", inventory[name].get("size"))
    _require(type(expected_size) is int and expected_size == path.stat().st_size,
             "CANDIDATE_NOT_RUN_BOUND", "Candidate byte count differs from the final run inventory")
    return path


class _H5Slice:
    def __init__(self, dataset, index):
        self.dataset, self.index = dataset, index
        self.shape, self.dtype = dataset.shape[1:], dataset.dtype
        self.ndim = len(self.shape)
    def __getitem__(self, item):
        return self.dataset[(self.index,) + (item if isinstance(item, tuple) else (item,))]


def _array(path, owned, descriptor=None):
    path = Path(path)
    descriptor = descriptor or {}
    if path.suffix == ".npy":
        _require("dataset" not in descriptor and "index" not in descriptor, "EVIDENCE_ARRAY_TYPE", "NPY descriptors cannot hide a dataset/index selection")
        value = np.load(path, mmap_mode="r", allow_pickle=False)
        owned.append(value)
    else:
        import h5py
        _require(path.suffix in {".h5", ".hdf5"}, "EVIDENCE_ARRAY_TYPE", "Expected NPY or HDF5 numerical evidence")
        dataset_name = _safe_relative(descriptor.get("dataset")).as_posix()
        file = h5py.File(path, "r"); owned.append(file)
        target = file
        for part in dataset_name.split("/"):
            _require(isinstance(target, h5py.Group) and isinstance(target.get(part, getlink=True), h5py.HardLink),
                     "EVIDENCE_HDF5_LINK", "External/soft HDF5 links are not hash-bound evidence")
            target = target[part]
        _require(isinstance(target, h5py.Dataset) and not target.is_virtual and not target.external,
                 "EVIDENCE_HDF5_LINK", "HDF5 evidence must be an internal, nonvirtual numerical dataset")
        index = descriptor.get("index")
        if index is not None:
            _require(type(index) is int and target.ndim >= 3 and 0 <= index < target.shape[0],
                     "EVIDENCE_HDF5_INDEX", "HDF5 first-axis index is outside the actual dataset")
            value = _H5Slice(target, index)
        else:
            value = target
    _require(value.dtype.kind in "bfuic", "EVIDENCE_ARRAY_TYPE", "Evidence must contain numerical arrays, never objects")
    return value


def _close_arrays(values):
    for value in values:
        if isinstance(value, np.memmap) and not value._mmap.closed:
            value._mmap.close()
        elif hasattr(value, "close"):
            value.close()


def _artifact_key(descriptor):
    _require(isinstance(descriptor, dict), "EVIDENCE_DESCRIPTOR", "Candidate descriptor is required")
    name = descriptor.get("run_artifact")
    _safe_relative(name)
    if "dataset" in descriptor:
        dataset = _safe_relative(descriptor["dataset"]).as_posix()
        name += "::"+dataset
        if "index" in descriptor:
            _require(type(descriptor["index"]) is int and descriptor["index"] >= 0,
                     "EVIDENCE_HDF5_INDEX", "HDF5 index must be a nonnegative integer")
            name += "["+str(descriptor["index"])+"]"
    else:
        _require("index" not in descriptor, "EVIDENCE_HDF5_INDEX", "An index requires an explicit HDF5 dataset")
    return name


def _selected_outputs(gate, inventory, root, cancelled):
    selected = set()
    for pattern in gate.get("artifact_patterns", []):
        matches = {name for name in inventory if fnmatch.fnmatchcase(name, pattern)}
        _require(matches, "QUALIFICATION_ARTIFACT_SCOPE_EMPTY", f"Policy pattern matches no actual run output: {pattern}")
        selected |= matches
    for specification in gate.get("hdf5_datasets", []):
        matches = {name for name in inventory if fnmatch.fnmatchcase(name, specification["artifact_pattern"])}
        _require(matches, "QUALIFICATION_ARTIFACT_SCOPE_EMPTY", "Policy HDF5 pattern matches no actual output")
        for name in matches:
            descriptor = {"run_artifact": name, "sha256": inventory[name]["sha256"], "dataset": specification["dataset"]}
            owned = []
            try:
                value = _array(_artifact(root, descriptor, inventory, cancelled=cancelled), owned, descriptor)
                indices = specification.get("indices")
                if indices is None:
                    selected.add(_artifact_key(descriptor))
                else:
                    _require(value.ndim == 3, "EVIDENCE_HDF5_INDEX", "Indexed HDF5 scope requires a (pairs, rows, cols) dataset")
                    indices = range(value.shape[0]) if indices == "all" else indices
                    for index in indices:
                        _require(index < value.shape[0], "EVIDENCE_HDF5_INDEX", "Policy index exceeds the actual output dataset")
                        selected.add(_artifact_key({**descriptor, "index": index}))
            finally:
                _close_arrays(owned)
    _require(selected, "QUALIFICATION_ARTIFACT_SCOPE_EMPTY", "Policy selects no numerical output planes")
    return selected


def _metrics(reference, candidate, reference_mask, candidate_mask, quantity, *, cancelled=None):
    spatial = reference.shape[:2]
    _require(len(reference.shape) in {2, 3} and reference.shape == candidate.shape and
             reference_mask.shape == candidate_mask.shape == spatial and min(spatial) > 0,
             "EVIDENCE_ARRAY_SHAPE", "Comparison arrays and support masks must use one matching grid")
    _require(reference_mask.dtype.kind in "bu" and candidate_mask.dtype.kind in "bu",
             "EVIDENCE_MASK_TYPE", "Support masks must be Boolean or unsigned component labels")
    if quantity == "complex":
        _require(reference.ndim == 2 and reference.dtype.kind == candidate.dtype.kind == "c",
                 "EVIDENCE_ARRAY_TYPE", "Complex comparison requires complex 2D arrays")
    elif quantity == "ecef_metres":
        _require(reference.ndim == 3 and reference.shape[2] == 3 and reference.dtype.kind == candidate.dtype.kind == "f",
                 "EVIDENCE_ARRAY_TYPE", "Geometry must be float (rows, cols, 3) ECEF metres")
    else:
        _require(reference.ndim == 2 and reference.dtype.kind != "c" and candidate.dtype.kind != "c",
                 "EVIDENCE_ARRAY_TYPE", "Scalar/mask comparison requires real 2D arrays")
    n = nr = nc = common = invalid = extra = 0
    squared = total = maximum = sin_sum = cos_sum = amplitude_squared = mismatch = 0.
    aa = bb = 0.; ab = 0j; scale_a = scale_b = 0.
    # Large radar rasters may have tens of thousands of range samples. Bound
    # temporary masks, promoted values and reductions as well as input reads.
    # The conservative per-pixel estimate includes simultaneous NumPy copies.
    bytes_per_pixel = 256 if quantity == "complex" else 192 if quantity == "ecef_metres" else 128
    rows_per_chunk = min(256, (64*1024**2)//(spatial[1]*bytes_per_pixel))
    _require(rows_per_chunk >= 1, "EVIDENCE_ROW_TOO_WIDE", "One comparison row exceeds the 64 MiB working memory bound")
    for row in range(0, spatial[0], rows_per_chunk):
        check_cancelled(cancelled)
        sl = np.s_[row:row+rows_per_chunk]
        rm, cm = np.asarray(reference_mask[sl]) > 0, np.asarray(candidate_mask[sl]) > 0
        a, b = np.asarray(reference[sl]), np.asarray(candidate[sl])
        nr += int(rm.sum()); nc += int(cm.sum()); common += int((rm & cm).sum()); extra += int((cm & ~rm).sum())
        finite = np.isfinite(a) & np.isfinite(b)
        if quantity == "ecef_metres":
            finite = finite.all(axis=-1)
        if quantity == "complex":
            finite &= (np.abs(a) > 0) & (np.abs(b) > 0)
        invalid += int(((rm & cm) & ~finite).sum())
        good = rm & cm & finite
        count = int(good.sum())
        if not count:
            continue
        n += count
        a, b = a[good], b[good]
        if quantity == "complex":
            a, b = a.astype(np.complex128), b.astype(np.complex128)
            delta = (np.angle(b) - np.angle(a) + np.pi) % (2*np.pi) - np.pi
            squared += float(np.dot(delta, delta)); sin_sum += float(np.sin(delta).sum()); cos_sum += float(np.cos(delta).sum())
            am, bm = np.abs(a), np.abs(b)
            sa, sb = max(scale_a, float(am.max())), max(scale_b, float(bm.max()))
            if scale_a and scale_b:
                aa *= (scale_a/sa)**2; bb *= (scale_b/sb)**2; ab *= (scale_a/sa)*(scale_b/sb)
            scale_a, scale_b = sa, sb
            av, bv = a/sa, b/sb
            aa += float(np.vdot(av, av).real); bb += float(np.vdot(bv, bv).real); ab += np.vdot(av, bv)
            with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
                relative = (bm-am)/am
                amplitude_squared += float(np.dot(relative, relative))
        elif quantity == "mask":
            _require(np.all((a == 0) | (a == 1)) and np.all((b == 0) | (b == 1)),
                     "EVIDENCE_MASK_VALUE", "Visibility mask values must be 0/1")
            mismatch += int(np.count_nonzero(a != b))
        else:
            a, b = a.astype(np.float64), b.astype(np.float64)
            if quantity == "coherence":
                _require(np.all((a >= 0) & (a <= 1)) and np.all((b >= 0) & (b <= 1)),
                         "EVIDENCE_COHERENCE", "Compared coherence must lie in [0,1]")
            delta = b-a
            if quantity == "ecef_metres":
                delta = np.linalg.norm(delta, axis=-1)
            squared += float(np.dot(delta, delta)); total += float(delta.sum()); maximum = max(maximum, float(np.abs(delta).max()))
    _require(n > 0 and nr > 0, "EVIDENCE_EMPTY_SUPPORT", "No common finite samples are available")
    result = {"compared_samples": n, "reference_valid_samples": nr, "candidate_valid_samples": nc,
              "overlap_fraction": n/nr, "invalid_fraction": invalid/max(common, 1),
              "extra_support_fraction": extra/nr, "shape": list(reference.shape)}
    if quantity == "complex":
        result.update(phase_rmse_rad=math.sqrt(squared/n), abs_phase_bias_rad=abs(math.atan2(sin_sum, cos_sum)),
                      complex_correlation=min(1., float(abs(ab)/(math.sqrt(aa)*math.sqrt(bb)))),
                      relative_amplitude_rmse=math.sqrt(amplitude_squared/n))
    elif quantity == "mask":
        result["mismatch_fraction"] = mismatch/n
    else:
        result.update(rmse=math.sqrt(squared/n), max_error=maximum)
        if quantity != "ecef_metres":
            result["abs_bias"] = abs(total/n)
    _require(all(math.isfinite(value) for value in result.values() if isinstance(value, (int, float))),
             "EVIDENCE_NUMERICAL_RANGE", "Numerical evidence produced nonfinite comparison metrics")
    return result


def _limits(metrics, limits):
    result = {}
    for key, limit in limits.items():
        # 'max_error' is both the metric's name and the policy key.
        metric = "max_error" if key == "max_error" else key[4:]
        value = metrics[metric]
        admitted = value >= limit if key.startswith("min_") else value <= limit
        result[key] = {"value": value, "limit": limit, "satisfied": bool(admitted)}
    return result


def _compare_case(case, gate, evidence_root, run_root, inventory, cancelled):
    _require(case.get("processing_stage") == gate["processing_stage"] and case.get("quantity") == gate["quantity"] and
             isinstance(case.get("grid_id"), str) and case["grid_id"].strip(),
             "EVIDENCE_GRID_STAGE", "Comparison needs the exact declared quantity, processing stage and common grid ID")
    if gate["quantity"] in {"radians", "metres"}:
        _require(case.get("phase_or_displacement_datum") == gate["phase_or_displacement_datum"],
                 "EVIDENCE_DATUM", "Scalar reference/candidate datum does not match the predefined policy")
    arrays = []
    try:
        ref = _array(_verified_file(evidence_root, case.get("reference"), cancelled=cancelled), arrays, case["reference"])
        cand = _array(_artifact(run_root, case.get("candidate"), inventory, cancelled=cancelled), arrays, case["candidate"])
        rm = _array(_verified_file(evidence_root, case.get("reference_mask"), cancelled=cancelled), arrays, case["reference_mask"])
        cm = _array(_artifact(run_root, case.get("candidate_mask"), inventory, cancelled=cancelled), arrays, case["candidate_mask"])
        metrics = _metrics(ref, cand, rm, cm, gate["quantity"], cancelled=cancelled)
        checks = _limits(metrics, gate["limits"])
        return {"candidate_artifact": _artifact_key(case["candidate"]), "grid_id": case["grid_id"],
                "processing_stage": gate["processing_stage"], "quantity": gate["quantity"],
                "metrics": metrics, "checks": checks, "qualified": all(x["satisfied"] for x in checks.values())}
    finally:
        _close_arrays(arrays)


def _scope_matches_run(record, scope):
    if scope["product_type"] == "RAW":
        _require(record.get("platform") in scope["platforms"] and isinstance(record.get("selection"), dict),
                 "QUALIFICATION_SCOPE_MISMATCH", "RAW platform/selection does not match the policy")
        for key, value in scope["selection"].items():
            _require(key in record["selection"] and record["selection"][key] == value,
                     "QUALIFICATION_SCOPE_MISMATCH", f"RAW selection differs: {key}")
        return
    config = record.get("config", {})
    swaths = record.get("swaths") or config.get("swaths") or [record.get("swath") or config.get("swath")]
    if isinstance(swaths, str):
        swaths = [swaths]
    polarization = record.get("polarization") or config.get("polarization")
    _require(isinstance(swaths, (list, tuple)) and swaths and all(x in scope["swaths"] for x in swaths) and
             polarization in scope["polarizations"], "QUALIFICATION_SCOPE_MISMATCH", "Run swaths/polarization differ from the predefined scope")


def _pe_exports(path):
    _require(Path(path).stat().st_size <= 128*1024**2, "WINDOWS_BINARY_INVALID", "Native DLL exceeds the inspection memory bound")
    raw = Path(path).read_bytes()
    _require(len(raw) >= 64 and raw[:2] == b"MZ", "WINDOWS_BINARY_INVALID", "Native evidence is not a Windows PE DLL")
    pe = struct.unpack_from("<I", raw, 0x3c)[0]
    _require(pe + 24 <= len(raw) and raw[pe:pe+4] == b"PE\0\0", "WINDOWS_BINARY_INVALID", "Invalid PE signature")
    machine, count, _, _, _, optional_size, flags = struct.unpack_from("<HHIIIHH", raw, pe+4)
    optional = pe+24
    _require(machine == 0x8664 and flags & 0x2000 and optional_size >= 120 and
             optional+optional_size+count*40 <= len(raw) and struct.unpack_from("<H", raw, optional)[0] == 0x20b,
             "WINDOWS_BINARY_INVALID", "Windows evidence must be an AMD64 PE32+ DLL")
    sections = []
    for i in range(count):
        size, rva, raw_size, pointer = struct.unpack_from("<IIII", raw, optional+optional_size+i*40+8)
        sections.append((rva, max(size, raw_size), pointer, raw_size))
    def address(rva):
        for base, length, offset, size in sections:
            if base <= rva < base+length and rva-base < size and offset+rva-base < len(raw):
                return offset+rva-base
        raise ProcessingError("WINDOWS_BINARY_INVALID", "PE export RVA is out of range")
    export_rva = struct.unpack_from("<I", raw, optional+112)[0]
    table = address(export_rva)
    names_count = struct.unpack_from("<I", raw, table+24)[0]
    _require(names_count <= 10000, "WINDOWS_BINARY_INVALID", "Unexpected PE export count")
    names = address(struct.unpack_from("<I", raw, table+32)[0])
    exports = set()
    for i in range(names_count):
        offset = address(struct.unpack_from("<I", raw, names+4*i)[0])
        end = raw.find(b"\0", offset, min(offset+256, len(raw)))
        _require(end >= 0, "WINDOWS_BINARY_INVALID", "Unterminated PE export name")
        exports.add(raw[offset:end].decode("ascii"))
    required = {"s1_native_version", "s1_orbit_interpolate", "s1_resample_complex", "s1_icu_version", "s1_icu_unwrap",
                "s1_huffman_decode", "s1_backproject", "s1_backproject_calibrated"}
    _require(required <= exports, "WINDOWS_BINARY_INVALID", "Windows DLL does not export this processor's actual native APIs")
    return sorted(exports)


def _junit(path, required_tests):
    raw = Path(path).read_bytes()
    _require(len(raw) <= 32*1024**2 and b"<!DOCTYPE" not in raw.upper() and b"<!ENTITY" not in raw.upper(),
             "WINDOWS_JUNIT_INVALID", "JUnit contains prohibited XML declarations or exceeds its size limit")
    root = ElementTree.fromstring(raw)
    cases = list(root.iter("testcase"))
    _require(cases, "WINDOWS_JUNIT_EMPTY", "Windows execution needs actual JUnit test cases")
    identifiers = set()
    skipped = set()
    for case in cases:
        name = case.get("name", "")
        _require(name and not any(child.tag in {"failure", "error"} for child in case),
                 "WINDOWS_TESTS_FAILED", "Windows JUnit includes a failed or unnamed test case")
        identifier = case.get("classname", "") + "." + name
        if any(child.tag == "skipped" for child in case):
            skipped.add(identifier)
        else:
            identifiers.add(identifier)
    _require(identifiers, "WINDOWS_JUNIT_EMPTY", "Windows JUnit contains no executed test cases")
    _require(not set(required_tests) & skipped, "WINDOWS_TESTS_SKIPPED", "A policy-required Windows test was skipped")
    _require(set(required_tests) <= identifiers, "WINDOWS_TESTS_MISSING", "Windows JUnit does not include every policy-required test")
    return len(identifiers)


def _check_windows_probe(arrays):
    """Recompute fixed engineering identities from actual persisted outputs."""
    required = {"orbit_positions", "orbit_velocities", "sinc_samples", "sinc_valid",
                "icu_phase", "icu_components", "icu_cuts", "huffman_samples", "huffman_used_bits",
                "backprojection_samples", "backprojection_valid", "backprojection_pulse_count",
                "antenna_backprojection_samples", "antenna_backprojection_valid", "antenna_backprojection_pulse_count",
                "antenna_backprojection_normalization"}
    _require(required == set(arrays), "WINDOWS_PROBE_MISSING", "Windows native probe arrays are incomplete")
    for name in ("orbit_positions", "orbit_velocities"):
        _require(arrays[name].shape == (2, 3) and arrays[name].dtype.kind == "f" and np.isfinite(arrays[name]).all(),
                 "WINDOWS_PROBE_INVALID", f"Malformed {name} probe")
    position_error = float(np.max(np.abs(arrays["orbit_positions"] - [[7000002.5, 9375., 25.], [7000005., 18750., 50.]])))
    velocity_error = float(np.max(np.abs(arrays["orbit_velocities"] - [[2., 7500., 20.]]*2)))
    _require(arrays["sinc_samples"].shape == arrays["sinc_valid"].shape == (2,) and
             arrays["sinc_samples"].dtype.kind == "c" and arrays["sinc_valid"].dtype.kind == "b" and
             arrays["sinc_valid"].all() and np.isfinite(arrays["sinc_samples"]).all(),
             "WINDOWS_PROBE_INVALID", "Malformed native sinc probe")
    expected = np.exp(1j*(2.5*np.array([9.3, 18.2])+.03*np.array([11.4, 17.1])))
    phase_error = float(np.max(np.abs(np.angle(arrays["sinc_samples"]*np.conj(expected)))))
    y, x = np.mgrid[:32, :40]
    truth = .17*y + .13*x + .2
    _require(arrays["icu_phase"].shape == arrays["icu_components"].shape == arrays["icu_cuts"].shape == truth.shape and
             arrays["icu_phase"].dtype.kind == "f" and arrays["icu_components"].dtype.kind == "u" and
             arrays["icu_cuts"].dtype.kind == "b" and np.all(arrays["icu_components"] > 0) and
             not np.any(arrays["icu_cuts"]) and np.isfinite(arrays["icu_phase"]).all(),
             "WINDOWS_PROBE_INVALID", "Malformed native ICU ramp probe")
    icu_error = float(np.max(np.abs(arrays["icu_phase"] - truth)))
    _require(arrays["huffman_samples"].shape == (8,) and arrays["huffman_samples"].dtype == np.dtype("uint8") and
             arrays["huffman_used_bits"].shape == (1,) and arrays["huffman_used_bits"].dtype.kind == "u",
             "WINDOWS_PROBE_INVALID", "Malformed native RAW Huffman probe")
    huffman_errors = int(np.count_nonzero(arrays["huffman_samples"] != np.arange(8, dtype=np.uint8)))
    _require(arrays["backprojection_samples"].shape == arrays["backprojection_valid"].shape ==
             arrays["backprojection_pulse_count"].shape == (1,) and
             arrays["backprojection_samples"].dtype.kind == "c" and
             arrays["backprojection_valid"].dtype.kind == "b" and arrays["backprojection_valid"].all() and
             arrays["backprojection_pulse_count"].dtype.kind == "u" and np.isfinite(arrays["backprojection_samples"]).all(),
             "WINDOWS_PROBE_INVALID", "Malformed native RAW backprojection probe")
    backprojection_error = float(np.max(np.abs(arrays["backprojection_samples"] - np.exp(.37j))))
    _require(all(arrays[name].shape==(1,) for name in ('antenna_backprojection_samples','antenna_backprojection_valid',
                 'antenna_backprojection_pulse_count','antenna_backprojection_normalization')) and
             arrays['antenna_backprojection_samples'].dtype.kind=='c' and
             arrays['antenna_backprojection_valid'].dtype.kind=='b' and arrays['antenna_backprojection_valid'].all() and
             arrays['antenna_backprojection_pulse_count'].dtype.kind=='u' and
             arrays['antenna_backprojection_normalization'].dtype.kind=='f' and
             np.isfinite(arrays['antenna_backprojection_samples']).all() and
             np.isfinite(arrays['antenna_backprojection_normalization']).all(),
             'WINDOWS_PROBE_INVALID','Malformed calibrated backprojection probe')
    calibrated_error=float(np.max(np.abs(arrays['antenna_backprojection_samples']-np.exp(.37j))))
    normalization_error=float(np.max(np.abs(arrays['antenna_backprojection_normalization']-5.98)))
    _require(position_error <= 1e-7 and velocity_error <= 1e-7 and phase_error < .003 and icu_error < 5e-6 and
             huffman_errors == 0 and int(arrays["huffman_used_bits"][0]) == 26 and
             backprojection_error <= 2e-6 and int(arrays["backprojection_pulse_count"][0]) == 3 and
             calibrated_error <=2e-6 and normalization_error<=2e-6 and
             int(arrays['antenna_backprojection_pulse_count'][0])==3,
             "WINDOWS_NUMERICAL_PROBE_FAILED", "Persisted Windows native probe outputs fail their analytic identities")
    return {"orbit_position_max_error_m": position_error, "orbit_velocity_max_error_m_per_s": velocity_error,
            "sinc_phase_max_error_rad": phase_error, "icu_phase_max_error_rad": icu_error,
            "huffman_symbol_errors": huffman_errors, "backprojection_max_complex_error": backprojection_error,
            "antenna_backprojection_max_complex_error":calibrated_error,
            "antenna_normalization_max_error":normalization_error}


def _execute_raw_runtime_probe(*, cancelled=None):
    """Run small native RAW C ABI identities, without asserting a platform.

    The constant range lines have one known geometric phase. Removing that
    phase at the specified target must yield exp(0.37j) with three pulses. This
    is a numerical runtime probe, not a physical echo or a focusing validation.
    """
    from ._vendor.s1isp._huffman import decode
    from .focus import FocusConfig, backproject
    check_cancelled(cancelled)
    # Full signed BRC0 codebook, including both signed zero symbols.
    bits = np.array(list("".join(("00", "010", "0110", "0111", "10", "110", "1110", "1111"))), np.uint8)
    decoded, used = decode(bits, 8, 0, count=True)
    frequency = 5.405e9
    positions = np.array([[7000000., 0., 0.], [7000100., 0., 0.], [7000200., 0., 0.]])
    points = np.array([[6378137., 0., 0.]])
    travel_time = 2*(positions[:, 0]-points[0, 0])/299792458.
    sample_rate = np.full(3, 40e6)
    delay_start = travel_time - 10.25/sample_rate
    samples = np.broadcast_to(np.exp(1j*(.37-2*np.pi*frequency*travel_time))[:, None], (3, 32)).astype(np.complex64).copy()
    focused, valid, count = backproject(samples, np.ones(samples.shape, bool), positions,
        np.zeros_like(positions), np.zeros_like(positions), delay_start, sample_rate, points,
        carrier_frequency_hz=frequency,
        config=FocusConfig(bistatic_motion=False, half_width=4, minimum_pulses=1, pulse_tile=2, point_tile=4),
        cancelled=cancelled)
    from types import SimpleNamespace
    response=np.array([.3+.4j,1+.8j,2-.3j],np.complex64)
    class ProbeAntenna:
        def evaluate(self,pulse_slice,points):
            return SimpleNamespace(response=np.broadcast_to(response[pulse_slice,None],(len(response[pulse_slice]),len(points))),
                                   valid=np.ones((len(response[pulse_slice]),len(points)),bool))
    antenna_values,antenna_valid,antenna_count,diagnostics=backproject(samples*response[:,None],
        np.ones(samples.shape,bool),positions,np.zeros_like(positions),np.zeros_like(positions),
        delay_start,sample_rate,points,carrier_frequency_hz=frequency,
        config=FocusConfig(bistatic_motion=False,half_width=4,minimum_pulses=1,pulse_tile=2,point_tile=4),
        antenna=ProbeAntenna(),return_diagnostics=True,cancelled=cancelled)
    return {"huffman_samples": decoded, "huffman_used_bits": np.array([used], np.uint32),
            "backprojection_samples": focused, "backprojection_valid": valid, "backprojection_pulse_count": count,
            "antenna_backprojection_samples":antenna_values,"antenna_backprojection_valid":antenna_valid,
            "antenna_backprojection_pulse_count":antenna_count,
            "antenna_backprojection_normalization":diagnostics['normalization']}


def _windows_evidence(descriptor, evidence_root, engine, required_tests, cancelled):
    _require(descriptor is not None, "WINDOWS_EXECUTION_MISSING", "No hash-bound native Windows execution receipt was supplied")
    receipt_path = _verified_file(evidence_root, descriptor, suffix=".json", cancelled=cancelled)
    receipt = _read_json(receipt_path)
    _require(receipt.get("schema_version") == "1.0" and receipt.get("kind") == "ISCE2_S1_WINDOWS_NATIVE_EXECUTION",
             "WINDOWS_RECEIPT_SCHEMA", "A self-asserted passed report is not Windows execution evidence")
    _require(_validate_engine(receipt.get("engine_fingerprint")) == engine["sha256"],
             "WINDOWS_ENGINE_MISMATCH", "Windows execution used a different actual engine/runtime")
    environment = receipt.get("environment", {})
    _require(isinstance(environment, dict) and environment.get("system") == "Windows" and environment.get("sys_platform") == "win32" and
             environment.get("machine", "").lower() in {"amd64", "x86_64"} and engine.get("platform") == "win32",
             "WINDOWS_PLATFORM_MISMATCH", "Windows qualification needs a run/probe on native Windows x64")
    library = _verified_file(receipt_path.parent, receipt.get("native_library"), suffix=".dll", cancelled=cancelled)
    expected_library = engine["files"].get("lib/isce2_s1_native.dll")
    loaded = receipt.get("loaded_module", {})
    _require(isinstance(loaded, dict) and expected_library == receipt["native_library"]["sha256"] == loaded.get("sha256") and
             PureWindowsPath(loaded.get("path", "")).name == "isce2_s1_native.dll" and
             isinstance(loaded.get("native_version"), str) and ";abi=1" in loaded["native_version"] and
             isinstance(loaded.get("icu_version"), str) and ";abi=1;" in loaded["icu_version"],
             "WINDOWS_LOADED_MODULE_MISMATCH", "Execution logs do not bind the loaded packaged DLL")
    exports = _pe_exports(library)
    log = _verified_file(receipt_path.parent, receipt.get("execution_log"), suffix=".jsonl", cancelled=cancelled)
    _require(log.stat().st_size <= 1024**2, "WINDOWS_LOG_INVALID", "Execution log exceeds the size bound")
    entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    _require(len(entries) == 8 and all(isinstance(entry, dict) for entry in entries) and
             [x.get("event") for x in entries] == ["native_loaded", "orbit_probe", "sinc_probe", "icu_probe", "huffman_probe", "backprojection_probe", "antenna_backprojection_probe", "completed"] and
             entries[0].get("module_sha256") == expected_library and entries[-1].get("exit_code") == 0,
             "WINDOWS_LOG_INVALID", "Native execution log does not contain the required bound probe events")
    files = receipt.get("probe_arrays")
    _require(isinstance(files, dict) and all(isinstance(value, dict) for value in files.values()),
             "WINDOWS_PROBE_MISSING", "Native probe output files are required")
    _require(entries[-1].get("probe_file_hashes") == {key: value.get("sha256") for key, value in files.items()},
             "WINDOWS_LOG_INVALID", "Execution log and persisted numeric probe files differ")
    arrays = []
    try:
        values = {name: _array(_verified_file(receipt_path.parent, desc, suffix=".npy", cancelled=cancelled), arrays)
                  for name, desc in files.items()}
        metrics = _check_windows_probe(values)
    finally:
        _close_arrays(arrays)
    junit = _verified_file(receipt_path.parent, receipt.get("junit"), suffix=".xml", cancelled=cancelled)
    count = _junit(junit, required_tests)
    return {"qualified": True, "receipt_sha256": descriptor["sha256"], "test_case_count": count,
            "native_sha256": expected_library, "exports": exports, "probe_metrics": metrics,
            "provenance": "hash_verified_execution_logs_and_numeric_outputs_not_remote_attestation"}


def record_windows_execution(output_directory, junit_report, *, cancelled=None):
    """Collect real native Windows outputs and logs on the machine executing them.

    This is an explicit developer/test action. It refuses to run on Linux/macOS,
    requires the packaged native DLL, executes its orbit/sinc/ICU/RAW kernels, saves
    their actual numerical outputs and binds a real JUnit report. It does not
    perform scientific validation or claim a signed/remote platform attestation.
    """
    _require(sys.platform == "win32" and platform.system() == "Windows" and platform.machine().lower() in {"amd64", "x86_64"},
             "WINDOWS_RUNTIME_REQUIRED", "Windows execution evidence can only be collected on native Windows x64")
    from . import _native
    from .icu import icu_unwrap, icu_backend_info
    from .orbit import Orbit
    output = Path(output_directory).resolve()
    _require(not output.exists(), "EVIDENCE_OUTPUT_EXISTS", "Use a new Windows evidence directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".windows-evidence-", dir=output.parent))
    try:
        check_cancelled(cancelled)
        engine = engine_fingerprint()
        lib = _native.select_backend("native")
        binary = Path(lib._name).resolve(strict=True)
        _pe_exports(binary)
        binary_sha = sha256_file(binary, cancelled=cancelled)
        _require(binary_sha == engine["files"].get("lib/isce2_s1_native.dll"), "WINDOWS_LOADED_MODULE_MISMATCH", "Loaded DLL differs from engine fingerprint")
        shutil.copyfile(binary, stage/"isce2_s1_native.dll")
        native_version = lib.s1_native_version().decode("ascii")
        icu_version = icu_backend_info()["version"]
        entries = [{"event": "native_loaded", "module_sha256": binary_sha,
                    "utc": datetime.now(timezone.utc).isoformat(), "pid": os.getpid()}]
        files = {}
        arrays = {}
        def save(name, value):
            value = np.asarray(value)
            path = stage/(name+".npy")
            np.save(path, value, allow_pickle=False)
            arrays[name] = value
            files[name] = {"path": path.name, "sha256": sha256_file(path, cancelled=cancelled)}
        t = np.arange(5, dtype=float)
        p = np.column_stack((7e6+2*t, 7500*t, 20*t)); v = np.tile((2., 7500., 20.), (5, 1))
        pos, vel = Orbit(t, p, v, backend="native").interpolate(np.array([1.25, 2.5]))
        save("orbit_positions", pos); save("orbit_velocities", vel)
        entries.append({"event": "orbit_probe", "utc": datetime.now(timezone.utc).isoformat()})
        y, x = np.mgrid[:32, :32]
        source = np.exp(1j*(2.5*y+.03*x)).astype(np.complex64)
        sampled, valid = _native.resample_complex(source, np.array([9.3, 18.2]), np.array([11.4, 17.1]), doppler=2.5, backend="native")
        save("sinc_samples", sampled); save("sinc_valid", valid)
        entries.append({"event": "sinc_probe", "utc": datetime.now(timezone.utc).isoformat()})
        y, x = np.mgrid[:32, :40]
        result = icu_unwrap(.17*y+.13*x+.2, np.full(y.shape, .9), cancelled=cancelled)
        save("icu_phase", result.phase); save("icu_components", result.components); save("icu_cuts", result.branch_cuts)
        entries.append({"event": "icu_probe", "utc": datetime.now(timezone.utc).isoformat()})
        for name, value in _execute_raw_runtime_probe(cancelled=cancelled).items():
            save(name, value)
        entries.extend({"event": name, "utc": datetime.now(timezone.utc).isoformat()}
                       for name in ("huffman_probe", "backprojection_probe", "antenna_backprojection_probe"))
        _check_windows_probe(arrays)
        entries.append({"event": "completed", "exit_code": 0, "utc": datetime.now(timezone.utc).isoformat(),
                        "probe_file_hashes": {key: value["sha256"] for key, value in files.items()}})
        log = stage/"execution.jsonl"
        log.write_text("".join(json.dumps(event, sort_keys=True)+"\n" for event in entries), encoding="utf-8")
        junit_report = Path(junit_report).resolve(strict=True)
        _junit(junit_report, [])
        shutil.copyfile(junit_report, stage/"tests.xml")
        receipt = {"schema_version": "1.0", "kind": "ISCE2_S1_WINDOWS_NATIVE_EXECUTION",
            "created_utc": datetime.now(timezone.utc).isoformat(), "engine_fingerprint": engine,
            "environment": {"system": platform.system(), "sys_platform": sys.platform, "machine": platform.machine(), "python": platform.python_version()},
            "loaded_module": {"path": str(binary), "sha256": binary_sha, "native_version": native_version, "icu_version": icu_version},
            "native_library": {"path": "isce2_s1_native.dll", "sha256": binary_sha}, "probe_arrays": files,
            "execution_log": {"path": log.name, "sha256": sha256_file(log)},
            "junit": {"path": "tests.xml", "sha256": sha256_file(stage/"tests.xml")},
            "synthetic_runtime_probes": True, "scientific_acceptance": False}
        _require(engine_fingerprint()["sha256"] == engine["sha256"], "ENGINE_CHANGED", "Processor code/binary changed while collecting execution evidence")
        write_json(stage/"receipt.json", receipt)
        check_cancelled(cancelled)
        stage.rename(output)
        return output/"receipt.json"
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def _reason(exc, *, capability=None):
    if getattr(exc, "code", None) in {"CANCELLED", "DEADLINE_EXCEEDED"}:
        raise exc
    result = {"code": getattr(exc, "code", "EVIDENCE_INVALID"), "message": str(exc)}
    if capability is not None:
        result["capability"] = capability
    return result


def _evaluate_acceptance(record, evidence_path=None, *, policy_path=None, run_directory,
                        required_capabilities=None, require_windows_execution=True, cancelled=None):
    """Evaluate exact-run, predefined numerical gates and separate Windows evidence.

    The policy is an independent argument and must match the request recorded
    before processing. Candidate files must be inventoried output artifacts.
    Every policy-selected artifact must have an actual reference comparison.
    Failure/missing evidence returns concrete reasons; cancellation propagates.
    """
    report = {"schema_version": "1.0", "kind": "ISCE2_S1_BOUNDED_QUALIFICATION",
        "created_utc": datetime.now(timezone.utc).isoformat(), "scientific_acceptance": False,
        "scientific_readiness": "NOT_QUALIFIED", "claim": "bounded_reference_comparison_for_exact_run_and_declared_outputs",
        "full_isce2_equivalence": False, "reference_authenticity": "declared_not_independently_attested",
        "physical_accuracy_independently_established": False, "capabilities": {}, "qualified_scope": None,
        "windows_execution": {"required": bool(require_windows_execution), "qualified": False}, "reasons": []}
    try:
        check_cancelled(cancelled)
        _require(isinstance(record, dict) and record.get("status") == "COMPLETED", "RUN_NOT_COMPLETED", "Only completed processing runs can be qualified")
        _require(policy_path is not None, "QUALIFICATION_POLICY_MISSING", "No predefined qualification policy was supplied")
        policy, policy_sha = _policy(policy_path)
        request = record.get("qualification_request")
        _require(isinstance(request, dict) and request.get("policy_sha256") == policy_sha,
                 "QUALIFICATION_POLICY_NOT_PRERECORDED", "Policy hash was not recorded before this run or the policy has changed")
        requested = _requested(required_capabilities if required_capabilities is not None else request.get("required_capabilities"), policy)
        _require(requested == sorted(request.get("required_capabilities", [])) and request.get("scope") == policy["scope"],
                 "QUALIFICATION_REQUEST_CHANGED", "Requested capabilities/scope differ from the pre-run request")
        policy_time = _time(policy["created_utc"], "Policy created_utc")
        preparation = _time(request.get("prepared_utc"), "Request prepared_utc")
        _require(policy_time <= preparation, "QUALIFICATION_POLICY_POSTDATED", "Policy was created after the recorded request")
        if record.get("started_utc"):
            _require(policy_time <= _time(record["started_utc"], "Run started_utc"),
                     "QUALIFICATION_POLICY_POSTDATED", "Numerical limits must predate processing")
        _scope_matches_run(record, policy["scope"])
        engine = record.get("engine_fingerprint")
        engine_sha = _validate_engine(engine)
        _require(engine_fingerprint()["sha256"] == engine_sha, "ENGINE_FINGERPRINT_MISMATCH", "Installed code/native/runtime differ from the processing run")
        run_sha = run_fingerprint(record)
        inputs_sha = input_fingerprint(record)
        report.update(run_sha256=run_sha, engine_sha256=engine_sha, input_sha256=inputs_sha, policy_sha256=policy_sha)
        _require(evidence_path is not None, "QUALIFICATION_EVIDENCE_MISSING", "No run-bound numerical evidence was supplied")
        evidence_path = Path(evidence_path).resolve(strict=True)
        evidence = _read_json(evidence_path)
        report["evidence_sha256"] = sha256_file(evidence_path, cancelled=cancelled)
        _require(evidence.get("schema_version") == "1.0" and evidence.get("kind") == "ISCE2_S1_QUALIFICATION_EVIDENCE",
                 "QUALIFICATION_EVIDENCE_SCHEMA", "A passed flag or test summary is not numerical qualification evidence")
        _require(evidence.get("data_kind") == "real_scene", "SYNTHETIC_EVIDENCE_NOT_SCIENCE", "Synthetic fixtures cannot qualify real-scene scientific scope")
        _require(evidence.get("reference_engine") == policy["reference_engine"], "QUALIFICATION_REFERENCE_MISMATCH", "Reference engine/revision differs from policy")
        for name, expected in (("run_sha256", run_sha), ("engine_sha256", engine_sha), ("input_sha256", inputs_sha), ("policy_sha256", policy_sha)):
            _require(evidence.get(name) == expected, "QUALIFICATION_BINDING_MISMATCH", f"Evidence is not bound to the actual {name}")
        _require(_time(evidence.get("created_utc"), "Evidence created_utc") >= preparation,
                 "QUALIFICATION_TIMESTAMP", "Evidence predates this run's qualification request")
        provenance_path = _verified_file(evidence_path.parent, evidence.get("reference_provenance"), suffix=".json", cancelled=cancelled)
        provenance = _read_json(provenance_path)
        _require(provenance.get("reference_engine") == policy["reference_engine"] and provenance.get("input_sha256") == inputs_sha and
                 provenance.get("data_kind") == "real_scene" and isinstance(provenance.get("producer"), str) and provenance["producer"].strip() and
                 isinstance(provenance.get("command_or_workflow"), (str, list)) and provenance["command_or_workflow"],
                 "REFERENCE_PROVENANCE_INVALID", "Reference needs its hash-bound producer/workflow and matching actual input identity")
        report["reference_provenance_sha256"] = evidence["reference_provenance"]["sha256"]
        inventory = record.get("artifacts")
        _require(isinstance(inventory, dict) and inventory, "RUN_ARTIFACTS_MISSING", "Run has no final artifact hash inventory")
        comparisons = evidence.get("comparisons")
        _require(isinstance(comparisons, list) and comparisons and all(isinstance(case, dict) for case in comparisons),
                 "QUALIFICATION_COMPARISONS_MISSING", "Actual per-artifact comparisons are required")
        root = Path(run_directory).resolve(strict=True)
        for capability in requested:
            gate = policy["capabilities"][capability]
            result = {"qualified": False, "cases": [], "reasons": []}
            report["capabilities"][capability] = result
            try:
                selected = _selected_outputs(gate, inventory, root, cancelled)
                cases = [case for case in comparisons if case.get("capability") == capability]
                names = [_artifact_key(case.get("candidate")) for case in cases]
                _require(len(set(names)) == len(names) and set(names) == selected,
                         "QUALIFICATION_SCOPE_INCOMPLETE", f"{capability} needs one reference comparison for every selected output: {sorted(selected)}")
                for case in cases:
                    result["cases"].append(_compare_case(case, gate, evidence_path.parent, root, inventory, cancelled))
                failed = [case["candidate_artifact"] for case in result["cases"] if not case["qualified"]]
                _require(not failed, "QUALIFICATION_NUMERICAL_LIMIT_FAILED", f"Predefined numerical limits failed: {failed}")
                result["qualified"] = True
                result["selected_artifacts"] = sorted(selected)
            except (ProcessingError, OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError, EOFError, IndexError) as exc:
                result["reasons"].append(_reason(exc, capability=capability))
                report["reasons"].extend(result["reasons"])
        try:
            windows = _windows_evidence(evidence.get("windows_execution"), evidence_path.parent, engine,
                                        policy.get("windows_required_tests", []), cancelled)
            report["windows_execution"] = {"required": bool(require_windows_execution), **windows}
        except (ProcessingError, OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError, EOFError, IndexError, struct.error, ElementTree.ParseError) as exc:
            reason = _reason(exc)
            report["windows_execution"]["reasons"] = [reason]
            if require_windows_execution:
                report["reasons"].append(reason)
        for filename, (identity, _) in (_VERIFIED_FILES.get() or {}).items():
            stat = Path(filename).stat()
            _require(identity == (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns), "EVIDENCE_CHANGED", "An evidence artifact changed during qualification")
        qualified = all(value["qualified"] for value in report["capabilities"].values()) and (not require_windows_execution or report["windows_execution"]["qualified"])
        report["scientific_acceptance"] = bool(qualified)
        if qualified:
            report["scientific_readiness"] = "QUALIFIED_DECLARED_SCOPE"
            report["qualified_scope"] = {"run_sha256": run_sha, "engine_sha256": engine_sha,
                "sensor_scope": policy["scope"], "capabilities": requested,
                "outputs": {name: value["selected_artifacts"] for name, value in report["capabilities"].items()},
                "native_windows_execution": bool(report["windows_execution"]["qualified"])}
        return report
    except (ProcessingError, OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError, EOFError, IndexError) as exc:
        report["reasons"].append(_reason(exc))
        return report


def evaluate_acceptance(record, evidence_path=None, *, policy_path=None, run_directory,
                        required_capabilities=None, require_windows_execution=True, cancelled=None):
    """Evaluate hash-bound exact-run evidence; see module and policy documentation."""
    token = _VERIFIED_FILES.set({})
    try:
        return _evaluate_acceptance(record, evidence_path, policy_path=policy_path, run_directory=run_directory,
            required_capabilities=required_capabilities, require_windows_execution=require_windows_execution, cancelled=cancelled)
    finally:
        _VERIFIED_FILES.reset(token)


def finalize_qualification(record, run_directory, *, policy_path=None, evidence_path=None,
                           required_capabilities=None, require_windows_execution=True, cancelled=None):
    """Write acceptance.json and attach its reference without changing run identity.

    Call after completing output fingerprints. The caller then writes its normal
    manifest. No child run, unrequested capability or external application is
    promoted by this operation.
    """
    report = evaluate_acceptance(record, evidence_path, policy_path=policy_path, run_directory=run_directory,
        required_capabilities=required_capabilities, require_windows_execution=require_windows_execution, cancelled=cancelled)
    path = Path(run_directory)/"acceptance.json"
    write_json(path, report)
    record["qualification"] = {"report": path.name, "sha256": sha256_file(path, cancelled=cancelled),
                               "run_sha256": report.get("run_sha256"), "scope": report["qualified_scope"]}
    record["scientific_acceptance"] = report["scientific_acceptance"]
    record["scientific_readiness"] = report["scientific_readiness"]
    return report


def apply_qualification(run_directory, *, policy_path, evidence_path, sidecar_directory=None,
                        source_receipt_path=None, required_capabilities=None,
                        require_windows_execution=True, cancelled=None):
    """Qualify an existing run into a sidecar and return its report object."""
    result = apply_qualification_sidecar(run_directory, policy_path=policy_path, evidence_path=evidence_path,
        sidecar_directory=sidecar_directory, source_receipt_path=source_receipt_path,
        required_capabilities=required_capabilities, require_windows_execution=require_windows_execution,
        cancelled=cancelled)
    return result["report"]


def apply_qualification_sidecar(run_directory, *, policy_path, evidence_path, sidecar_directory=None,
                                source_receipt_path=None, required_capabilities=None,
                                require_windows_execution=True, cancelled=None):
    """Write a versioned qualification report without changing a completed run.

    The report binds the source manifest and, when supplied by a host job,
    the immutable outer receipt. It is stored beside the source run so the
    normal manifest and host receipt hashes remain stable.
    """
    root = Path(run_directory).resolve(strict=True)
    manifest_path = root / "manifest.json"
    manifest_before = sha256_file(manifest_path, cancelled=cancelled)
    receipt_path = Path(source_receipt_path).resolve(strict=True) if source_receipt_path is not None else None
    receipt_before = sha256_file(receipt_path, cancelled=cancelled) if receipt_path else None
    record = _read_json(manifest_path, maximum_bytes=64*1024**2)
    report = evaluate_acceptance(record, evidence_path, policy_path=policy_path, run_directory=root,
        required_capabilities=required_capabilities, require_windows_execution=require_windows_execution,
        cancelled=cancelled)
    report["lineage"] = {"source_manifest": manifest_path.name,
                         "source_manifest_sha256": manifest_before,
                         "source_job_receipt_sha256": receipt_before}
    if sha256_file(manifest_path, cancelled=cancelled) != manifest_before:
        raise ProcessingError("QUALIFICATION_SOURCE_CHANGED", "Source manifest changed while qualification was running")
    if receipt_path and sha256_file(receipt_path, cancelled=cancelled) != receipt_before:
        raise ProcessingError("QUALIFICATION_SOURCE_CHANGED", "Source job receipt changed while qualification was running")
    destination = (Path(sidecar_directory) if sidecar_directory is not None
                   else root.parent / "qualification-reports")
    destination = destination.absolute()
    if destination.is_symlink():
        raise ProcessingError("QUALIFICATION_SIDECAR_PATH", "Qualification sidecar directory cannot be a symbolic link")
    destination.mkdir(parents=True, exist_ok=True)
    resolved_destination = destination.resolve(strict=True)
    if resolved_destination == root or resolved_destination.is_relative_to(root):
        raise ProcessingError("QUALIFICATION_SIDECAR_PATH", "Qualification reports must remain outside the immutable source run")
    path = resolved_destination / f"report-{_digest(report)}.json"
    if path.exists() or path.is_symlink():
        if path.is_symlink() or _read_json(path) != report:
            raise ProcessingError("QUALIFICATION_SIDECAR_COLLISION", "An existing sidecar report has different content")
    else:
        write_json(path, report)
    return {"report": report, "sidecar_path": str(path), "sidecar_sha256": sha256_file(path, cancelled=cancelled)}


__all__ = ["engine_fingerprint", "input_fingerprint", "run_fingerprint", "prepare_qualification",
           "evaluate_acceptance", "finalize_qualification", "apply_qualification", "apply_qualification_sidecar",
           "record_windows_execution", "CAPABILITIES"]
