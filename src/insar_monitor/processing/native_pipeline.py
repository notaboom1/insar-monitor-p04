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
import time
from typing import Any, Callable
import zipfile

import numpy as np

from ..artifact_helpers import new_json, protect_output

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


def validate_native_job(spec: dict[str, Any], *, allow_missing_esd_prior: bool = False) -> dict[str, Any]:
    """Validate/normalize a local ``insar-native-job/1`` without processing data.

    ``sbas`` and ``ps`` take input + parameters. ``safe_sbas`` and ``safe_ps``
    take acquisitions (SAFE directories and optional orbit files), DEM,
    reference_date, pair_config and an explicit per-burst configuration map.
    SAFE PS also requires points={window: null|[y0,y1,x0,x1], stride:[dy,dx]}
    and reference_point_id, whose identity is row*full_grid_width+column.
    No network access, input sample reads, shell commands or output creation.
    """
    spec = _json_copy(spec)
    if type(spec) is not dict or spec.get("schema_version") != SCHEMA_VERSION:
        _fail("JOB_SCHEMA_INVALID", f"schema_version must be {SCHEMA_VERSION}")
    kind = spec.get("kind")
    if kind not in ("sbas", "ps", "safe_sbas", "safe_ps"):
        _fail("JOB_KIND_INVALID", "choose sbas, ps, safe_sbas or safe_ps")
    seconds = spec.get("timeout_seconds", 3600.0)
    if type(seconds) not in (int, float) or not 0 < seconds <= 7 * 86400:
        _fail("TIMEOUT_INVALID", "timeout_seconds must be positive and at most seven days")
    result = {"schema_version": SCHEMA_VERSION, "kind": kind, "timeout_seconds": float(seconds)}
    common = {"schema_version", "kind", "timeout_seconds"}
    if kind in ("sbas", "ps"):
        allowed = common | {"input", "parameters", "input_format" if kind == "sbas" else "stable_control_ids"}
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
            if Path(result["input"]).suffix.lower() not in (".h5", ".hdf5", ".npz", ".json"):
                _fail("INPUT_FORMAT_INVALID", "PS input must be canonical HDF5, NPZ or stack.json")
            if "stable_control_ids" in spec:
                result["stable_control_ids"] = _ids(spec["stable_control_ids"], "stable_control_ids")
            _prepared_ps_temporal_preflight(result["input"], result["parameters"])
        return result
    _object(spec, common | {"acquisitions", "dem", "reference_date", "pair_config", "bursts", "pairs", "connections", "qualification_policy", "qualification_request"},
            ("acquisitions", "dem", "reference_date", "pair_config", "bursts"), "SAFE job")
    acquisitions = spec["acquisitions"]
    if type(acquisitions) is not list or len(acquisitions) < (4 if kind == "safe_ps" else 2):
        _fail("ACQUISITIONS_INVALID", "SAFE SBAS needs at least two acquisitions; SAFE PS needs at least four")
    result["acquisitions"] = []
    for item in acquisitions:
        _object(item, ("safe", "orbit"), ("safe",), "acquisition")
        normalized = {"safe": _input_path(item["safe"], directory=True)}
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
    result["reference_date"] = _date(spec["reference_date"])
    try:
        from isce2_s1.pipeline import PairConfig
        if type(spec["pair_config"]) is not dict:
            _fail("CONFIG_INVALID", "pair_config must be a JSON object")
        pair = PairConfig(**spec["pair_config"])
        pair.validate()
        result["pair_config"] = _json_copy(asdict(pair))
    except (TypeError, ValueError, AttributeError) as exc:
        if isinstance(exc, NativePipelineError):
            raise
        if getattr(exc, "code", None):
            raise NativePipelineError(exc.code, str(exc)) from exc
        raise NativePipelineError("CONFIG_INVALID", str(exc)) from exc
    if kind == "safe_sbas" and not pair.unwrap:
        _fail("UNWRAPPING_REQUIRED", "SAFE SBAS requires pair_config.unwrap=true")
    if pair.coregistration == "esd" and pair.esd_prior is None and not allow_missing_esd_prior:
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
        method = kind.removeprefix("safe_")
        _object(settings, {"parameters"} | ({"points", "stable_control_ids"} if method == "ps" else set()),
                ("parameters", "points") if method == "ps" else ("parameters",), "burst settings")
        entry = {"parameters": _parameters(settings["parameters"], method)}
        if method == "ps":
            if entry["parameters"]["reference_point_id"] is None:
                _fail("REFERENCE_REQUIRED", "SAFE PS requires an explicit reference_point_id for each burst")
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
    return result


def preflight_native_job(spec: dict[str, Any]) -> dict[str, Any]:
    """Inventory a local job before queueing; SAFE mode reads metadata, never SLC pixels."""
    normalized = validate_native_job(spec, allow_missing_esd_prior=True)
    plan = {"schema_version": "insar-native-preflight/1", "kind": normalized["kind"],
            "ready": True, "blocking_issues": [], "warnings": [],
            "normalized_specification": normalized}
    if not normalized["kind"].startswith("safe_"):
        plan["inventory"] = {"input": normalized["input"], "mode": "prepared_product_header"}
        return plan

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
            swath = read_safe(item["safe"], pair.swath, pair.polarization, item.get("orbit"))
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
        for date, (_, swath) in by_date.items():
            if date == reference_date:
                common_mapping[date] = [{"reference_burst": index, "secondary_burst": index,
                                         "shape": [reference_bursts[index].lines, reference_bursts[index].samples]}
                                        for index in selected]
                continue
            validate_pair(reference, swath)
            matches = match_bursts(reference, swath, terrain, selected=selected)
            common_mapping[date] = [{"reference_burst": rb.index, "secondary_burst": sb.index,
                                     "reference_shape": [rb.lines, rb.samples],
                                     "secondary_shape": [sb.lines, sb.samples]}
                                    for rb, sb in matches]
    except (OSError, ValueError) as exc:
        plan["ready"] = False
        plan["blocking_issues"].append({"code": getattr(exc, "code", "SAFE_GEOMETRY_PREFLIGHT_FAILED"), "message": str(exc)})
        return plan

    if pair.coregistration == "esd":
        if pair.esd_prior is None:
            plan["ready"] = False
            plan["blocking_issues"].append({"code": "ESD_PRIOR_MISSING", "message": "Supply an acquisition-bound ESD prior or explicitly select geometry coregistration"})
        else:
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

    try:
        edges = _network(sorted(dates), normalized.get("pairs"), normalized.get("connections", 2))
    except ValueError as exc:
        plan["ready"] = False
        plan["blocking_issues"].append({"code": getattr(exc, "code", "NETWORK_INVALID"), "message": str(exc)})
        edges = []

    try:
        capabilities = processing_capabilities(pair, None, cycle_count=max(0, len(edges)-len(dates)+1))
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
    estimated_bytes = (burst_pixels * (102 + 118 * (len(dates)-1 + len(edges))) +
                       looked_pixels * (66 * (len(dates)-1) + product_bytes * len(edges) +
                                        9 * max(0, len(edges)-len(dates)+1)))
    estimated_bytes += max((_unwrap_work_disk_bytes(pair,
        (reference_bursts[index].lines // pair.looks[0], reference_bursts[index].samples // pair.looks[1]))
        for index in selected), default=0)
    if normalized["kind"] == "safe_sbas":
        estimated_bytes += looked_pixels * (16 * len(edges) + 64)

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
        "network_pairs": [list(edge) for edge in edges],
        "looks": list(pair.looks), "temporal_support": {"epoch_dates": sorted(dates),
            "ps_support_by_burst": temporal_support} if normalized["kind"] == "safe_ps" else None}
    plan["resource_estimate"] = {"method": "current process_stack conservative disk formula",
        "estimated_stack_bytes": int(estimated_bytes), "estimated_stack_gib": float(estimated_bytes / 1024**3),
        "memory_limit_mb": pair.memory_limit_mb, "esd_maximum_samples": pair.esd_maximum_samples}
    plan["ready"] = not plan["blocking_issues"]
    return plan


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


def _unchanged(records):
    for record in records:
        value = Path(record["path"]).stat()
        if list((value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)) != record["identity"]:
            _fail("INPUT_CHANGED", "an input changed during processing")


def _owned(root, value):
    if type(value) is not str or not value or "\0" in value or Path(value).is_absolute():
        _fail("ARTIFACT_PATH_INVALID", "artifact paths must be relative")
    path = (root / value).resolve(strict=True)
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        _fail("ARTIFACT_PATH_INVALID", "artifact escapes its owning directory")
    return path


def _ps_budget(n, t, config, extra_bytes=0):
    # Mirrors the solver's estimate, with explicit input buffers as well.
    estimate = n * t * 8 * 14 + n * config.network_neighbors * 128 + extra_bytes
    if estimate > config.max_working_memory_mb * 1024**2:
        _fail("PS_MEMORY_LIMIT", "PS working set exceeds max_working_memory_mb; select an explicit window/stride or raise the budget")
    return estimate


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
    annotations = sorted((Path(directory) / "annotation").glob("*.xml"))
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


def _prepared_ps_temporal_preflight(path, parameters):
    """Inspect bounded array headers and the small date axis, not phase samples."""
    source = Path(path)
    config = _pipeline_config(parameters)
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
            _ps_headers(headers, config)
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
                    or sum(entry.file_size for entry in entries) > config.max_working_memory_mb * 1024**2):
                _fail("PS_INPUT_INVALID", "NPZ fields, duplicate entries or uncompressed byte budget are invalid")
            for name in _PS_ARRAYS:
                if name + ".npy" in names:
                    with archive.open(name + ".npy") as stream:
                        shape, _, dtype = _npy_header(stream)
                    headers[name] = (tuple(shape), dtype)
            _ps_headers(headers, config)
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
        _ps_headers(headers, config)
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


def _ps_headers(headers, config):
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
    _ps_budget(n, t, config, total)


def _load_ps(path, config, job):
    """Bounded canonical loader. HDF5 external/VDS/filter access is rejected."""
    from psinsar.model import Stack
    source = Path(path)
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
            _ps_headers(headers, config)
            for name in headers:
                job.check()
                arrays[name] = handle[name][...]
    elif source.suffix.lower() == ".npz":
        with zipfile.ZipFile(source) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            if (len(set(names)) != len(names) or set(names) - {f"{name}.npy" for name in (*_PS_ARRAYS, "manifest_json")}
                    or "manifest_json.npy" not in names or sum(entry.file_size for entry in entries) > config.max_working_memory_mb * 1024**2):
                _fail("PS_INPUT_INVALID", "NPZ fields, duplicate entries or uncompressed byte budget are invalid")
            for name in _PS_ARRAYS:
                if name + ".npy" in names:
                    with archive.open(name + ".npy") as stream:
                        shape, _, dtype = _npy_header(stream)
                    headers[name] = (tuple(shape), dtype)
            if archive.getinfo("manifest_json.npy").file_size > _MAX_JSON_BYTES:
                _fail("PS_INPUT_INVALID", "manifest_json exceeds its byte budget")
            _ps_headers(headers, config)
        with np.load(source, allow_pickle=False) as handle:
            attrs = _parse_json(str(handle["manifest_json"]))
            for name in headers:
                job.check()
                arrays[name] = handle[name]
    else:
        attrs = _read_json(source)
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
        _ps_headers(headers, config)
        for name, path in mapped.items():
            records.append(_record(path, job))
            arrays[name] = np.load(path, allow_pickle=False)
    _object(attrs, ("schema", "wavelength_m", "reference_epoch", "phase_convention", "metadata"),
            ("schema", "wavelength_m", "reference_epoch", "phase_convention"), "PS manifest")
    if attrs["schema"] != "psinsar.stack/1":
        _fail("PS_INPUT_INVALID", "unsupported PS input schema")
    for value in arrays["dates"]:
        value = value.decode("ascii") if isinstance(value, bytes) else str(value)
        compact = value.replace("-", "") if len(value) == 10 and value[4] == value[7] == "-" else value
        _date(compact)
    _unchanged(records)
    stack = Stack(**arrays, wavelength_m=attrs["wavelength_m"], reference_epoch=attrs["reference_epoch"],
                  phase_convention=attrs["phase_convention"], metadata=attrs.get("metadata", {}))
    return stack, records


def _stable_controls(stack, settings):
    ids = settings.get("stable_control_ids")
    if ids is None:
        return None
    numeric_ids = [int(value) for value in ids]
    if not set(numeric_ids).issubset(set(stack.point_ids.tolist())):
        _fail("CONTROL_IDS_INVALID", "stable_control_ids include absent or excluded point IDs")
    return np.isin(stack.point_ids, numeric_ids)


def _pipeline_config(parameters):
    from psinsar.pipeline import PipelineConfig
    values = dict(parameters)
    if values.get("reference_point_id") is not None:
        values["reference_point_id"] = int(values["reference_point_id"], 10) if isinstance(values["reference_point_id"], str) else values["reference_point_id"]
    return PipelineConfig.from_dict(values)


def _run_ps(stack, settings, directory, job, burst=None):
    from psinsar.pipeline import run
    if directory.exists() or directory.is_symlink():
        _fail("OUTPUT_NOT_NEW", "PS product directory already exists")
    config = _pipeline_config(settings["parameters"])
    result = run(stack, config, output_dir=directory, resume=False,
                 stable_control_mask=_stable_controls(stack, settings), cancel=job.cancelled,
                 progress=lambda stage, fraction: job.emit({"stage": stage, "fraction": float(fraction)}, component="ps", burst=burst))
    records = [_record(Path(path), job) for path in result.artifacts.values()]
    return {"kind": "ps", "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
            "stamps_parity": "NOT_ESTABLISHED", "input_points": stack.shape[0], "epochs": stack.shape[1],
            "artifacts": [{"filename": Path(item["path"]).name, "sha256": item["sha256"], "bytes": item["bytes"]} for item in records]}


def _safe_ps_stack(root, manifest, burst, settings, job):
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
        metadata = {"source_kind": "actual_common_reference_safe_stack", "reference_date": ref_date,
            "burst": burst, "full_grid_shape": [h, w], "point_id_formula": "row * full_grid_width + column",
            "point_selection": settings["points"], "requested_points": count, "admitted_points": int(admitted.sum()),
            "excluded_points_missing_common_geometry": int((~admitted).sum()),
            "geometry_admission": "finite measured geometry in every epoch and valid reference signal",
            "phase_formula": "wrap(angle(secondary * conj(reference)) + geometric_phase)",
            "topo_formula": "-4*pi*signed_bperp/(wavelength*reference_slant_range*sin(reference_incidence))",
            "look_side": "right", "coordinates": "local WGS84 ENU, east/north metres",
            "enu_origin_lat_lon_ellipsoidal_height": origin,
            "time_basis": "UTC_DATE", "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
            "sources": [{key: item[key] for key in ("path", "bytes", "sha256")} for item in records]}
        stack = Stack(phase_rad=phase[admitted], xy_m=xy, dates=dates,
            topo_phase_per_m=sensitivity[admitted], wavelength_m=wavelength, reference_epoch=ref_index,
            phase_convention="secondary_minus_reference", amplitude=amplitude[admitted],
            lonlat_deg=np.column_stack((lon[admitted], lat[admitted])), point_ids=ids[admitted], metadata=metadata)
    _unchanged(records)
    return stack, records


def _input_paths(spec):
    if spec["kind"].startswith("safe_"):
        paths = [Path(spec["dem"])]
        for item in spec["acquisitions"]:
            paths.extend(Path(value) for value in item.values())
        parameters = [entry["parameters"] for entry in spec["bursts"].values()]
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


def run_native_job(spec: dict[str, Any], output_directory: Path | str, *,
                   progress: Callable[[dict[str, Any]], None] | None = None,
                   cancel: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Execute one validated job in a new directory, without shells or servers.

    All callbacks are cooperative and run in the caller's worker. A deadline
    is checked at I/O and numerical stage boundaries. Partial files after a
    failure are retained with failure.json; only job.json publishes completion.
    """
    preflight = preflight_native_job(spec)
    if not preflight["ready"]:
        reasons = "; ".join(f"{item['code']}: {item['message']}" for item in preflight["blocking_issues"])
        _fail("JOB_PREFLIGHT_BLOCKED", reasons)
    spec = preflight["normalized_specification"]
    job = _Job(spec["timeout_seconds"], progress, cancel)
    job.check()
    target = Path(output_directory).absolute()
    sources = _input_paths(spec)
    protect_output(target, sources, new_file=False)
    if (target.exists() or target.is_symlink()
            or any(target.resolve() in source.resolve().parents for source in sources)):
        _fail("OUTPUT_NOT_NEW", "use a new output directory outside every input")
    target.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    records, products = [], []
    new_json(target / "request.json", spec)
    try:
        kind = spec["kind"]
        job.emit({"stage": "STARTING", "kind": kind})
        if kind == "sbas":
            from .native_sbas_workflow import NativeSBASConfig, run_native_sbas
            directory = target / "sbas"
            run_native_sbas(spec["input"], directory, config=NativeSBASConfig(**spec["parameters"]),
                input_format=spec["input_format"], progress=lambda event: job.emit(event, component="sbas"), cancel=job.cancelled)
            products.append({"kind": "sbas", "directory": "sbas", "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False})
        elif kind == "ps":
            stack, records = _load_ps(spec["input"], _pipeline_config(spec["parameters"]), job)
            product = _run_ps(stack, spec, target / "ps", job)
            products.append({**product, "directory": "ps"})
        else:
            from isce2_s1.pipeline import PairConfig
            from isce2_s1.stack import process_stack
            safe_root = target / "safe_stack"
            manifest = process_stack(spec["acquisitions"], spec["dem"], safe_root,
                reference_date=spec["reference_date"], pairs=spec.get("pairs"), connections=spec.get("connections", 2),
                config=PairConfig(**spec["pair_config"]), export_mintpy=(kind == "safe_sbas"),
                qualification_policy=spec.get("qualification_policy"),
                qualification_request=spec.get("qualification_request"),
                progress=lambda event: job.emit(event, component="safe"), cancelled=job.cancelled)
            if manifest.get("status") != "COMPLETED" or set(manifest["bursts"]) != set(spec["bursts"]):
                _fail("BURSTS_MISMATCH", "every processed burst must have exactly one explicit configuration")
            records.append(_record(safe_root / "manifest.json", job))
            for key, settings in sorted(spec["bursts"].items(), key=lambda item: int(item[0])):
                burst = int(key)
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
                    run_native_sbas(exchange, directory, config=NativeSBASConfig(**settings["parameters"]),
                        input_format="mintpy", progress=lambda event, b=burst: job.emit(event, component="sbas", burst=b), cancel=job.cancelled)
                    products.append({"kind": "sbas", "directory": str(directory.relative_to(target)), "burst": burst,
                                     "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False})
                else:
                    from psinsar.io import write_stack
                    stack, used = _safe_ps_stack(safe_root, manifest, burst, settings, job)
                    records.extend(used)
                    prepared = target / "ps_inputs" / f"burst_{burst:04d}.h5"
                    # The parent directory is exclusively owned by this new
                    # job, so the peer writer cannot replace an input product.
                    if prepared.exists() or prepared.is_symlink():
                        _fail("OUTPUT_NOT_NEW", "prepared PS output already exists")
                    write_stack(prepared, stack)
                    product = _run_ps(stack, settings, target / "ps" / f"burst_{burst:04d}", job, burst)
                    products.append({**product, "directory": f"ps/burst_{burst:04d}", "burst": burst,
                                     "prepared_stack": str(prepared.relative_to(target))})
        _unchanged(records)
        job.emit({"stage": "FINALIZING", "products": len(products)})
        receipt = {"schema_version": RESULT_SCHEMA_VERSION, "state": "COMPLETED", "kind": kind,
            "products": products, "elapsed_seconds": time.monotonic() - started,
            "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
            "sources": [{key: item[key] for key in ("path", "bytes", "sha256")} for item in records]}
        new_json(target / "job.json", receipt)
        return receipt
    except BaseException as exc:
        state = "CANCELLED" if isinstance(exc, KeyboardInterrupt) or getattr(exc, "code", None) == "CANCELLED" else "FAILED"
        try:
            new_json(target / "failure.json", {"schema_version": RESULT_SCHEMA_VERSION, "state": state,
                "kind": spec["kind"], "elapsed_seconds": time.monotonic() - started, "products": products,
                "error": {"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)},
                "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False})
        except OSError:
            pass
        raise
