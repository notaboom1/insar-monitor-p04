"""Executable, bounded independent validation of a declared relative LOS change.

The v1 contract compares the same spatial and temporal contrast in InSAR and
GNSS, propagates full joint covariance and applies a frozen acceptance policy.
It is an offline normalized-data evaluator, not a native SAR processor or a
whole-product release authority. File hashes establish integrity, not truth.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat
from typing import Any, Mapping

import numpy as np

from .controls import parse_control_bundle, project_gnss_to_los
from .geodesy._validation import (
    GeodeticContractError, canonical_hash, covariance_matrix, finite_array,
    nonempty_text, utc_datetime,
)
from .geodesy.datum import linear_reference
from .geodesy.reference_validation import residual_statistics

IMPLEMENTED = True
TODO_ID = "P2.2"
SCOPE = "Independent relative LOS displacement-change validation on normalized inputs"
FULL_PIPELINE_IMPLEMENTED = False
MANIFEST_SCHEMA = "insar-quality-manifest/1"
REPORT_SCHEMA = "insar-quality-report/1"
CLAIM = "RELATIVE_LOS_DISPLACEMENT_CHANGE"
MAX_COMPARISONS = 64
MAX_JSON_BYTES = 16 * 1024 * 1024
MAX_ARTIFACT_BYTES = 256 * 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024
MAX_ARTIFACTS = 64
_SHA = re.compile(r"[0-9a-f]{64}")
_ROLES = ("target_start", "target_end", "reference_start", "reference_end")
_COEFFICIENTS = (-1.0, 1.0, 1.0, -1.0)
_MODEL_COMPONENTS = {"SPATIAL_COLLOCATION", "TEMPORAL_ALIGNMENT", "LOS_GEOMETRY", "DATUM_TRANSFER"}
_SAR_COMPONENTS = {"SAR_MEASUREMENT", "SPATIAL_REFERENCE", "TEMPORAL_REFERENCE", "ATMOSPHERE",
                   "ORBIT", "UNWRAPPING", "RESAMPLING"}


def _fail(code: str, message: str) -> None:
    raise GeodeticContractError(code, message)


def _safe_error_text(exc: BaseException) -> str:
    """Keep exception details stable through locale-dependent Windows readers."""
    return str(exc).encode("ascii", "backslashreplace").decode("ascii")


def _keys(value: Any, expected: set[str], name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        _fail("QUALITY_SCHEMA_INVALID", f"{name} must be an object with exactly {sorted(expected)}")
    missing = sorted(key for key in expected if key not in value)
    unexpected = sorted(
        key if isinstance(key, str) else f"<{type(key).__name__}>"
        for key in value
        if key not in expected
    )
    if missing or unexpected:
        _fail(
            "QUALITY_SCHEMA_INVALID",
            f"{name} requires exactly {sorted(expected)}; missing={missing}; unexpected={unexpected}",
        )
    return value


def _text(value: Any, name: str) -> str:
    text = nonempty_text(value, name)
    if len(text) > 4096:
        _fail("QUALITY_TEXT_LIMIT", f"{name} exceeds 4096 characters")
    return text


def _ids(value: Any, name: str, *, maximum: int = 512, nonempty: bool = False) -> list[str]:
    if not isinstance(value, list) or len(value) > maximum or (nonempty and not value):
        _fail("QUALITY_LIST_INVALID", f"{name} requires an explicit bounded list")
    result = [_text(x, name) for x in value]
    if len(set(result)) != len(result):
        _fail("QUALITY_DUPLICATE_ID", f"{name} contains duplicates")
    return result


def _hash(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        _fail("QUALITY_HASH_INVALID", f"{name} requires lowercase SHA-256")
    return value


def _number(value: Any, name: str, *, positive: bool = True) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        _fail("QUALITY_POLICY_INVALID", f"{name} requires a finite number")
    value = float(value)
    if positive and value <= 0:
        _fail("QUALITY_POLICY_INVALID", f"{name} must be positive")
    return value


def _count(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_COMPARISONS:
        _fail("QUALITY_POLICY_INVALID", f"{name} must be an integer in 1..{MAX_COMPARISONS}")
    return value


def _json_loads(payload: bytes) -> dict[str, Any]:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                _fail("QUALITY_JSON_DUPLICATE_KEY", f"duplicate JSON key: {key}")
            result[key] = value
        return result

    def constant(value):
        _fail("QUALITY_JSON_NONFINITE", f"JSON constant {value} is forbidden")

    try:
        value = json.loads(payload.decode("utf-8"), object_pairs_hook=pairs, parse_constant=constant)
        # JSON escapes can decode to lone surrogates even when the original
        # bytes are UTF-8. Reject them before identifiers enter report receipts.
        pending = [value]
        while pending:
            item = pending.pop()
            if isinstance(item, str):
                item.encode("utf-8")
            elif isinstance(item, dict):
                pending.extend(item)
                pending.extend(item.values())
            elif isinstance(item, list):
                pending.extend(item)
    except GeodeticContractError:
        raise
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise GeodeticContractError("QUALITY_JSON_INVALID", "expected bounded UTF-8 JSON") from exc
    if not isinstance(value, dict):
        _fail("QUALITY_JSON_INVALID", "document root must be an object")
    return value


def _regular_bytes(path: Path, *, maximum: int, keep: bool) -> tuple[bytes | None, str, int]:
    """Hash a bounded regular file, rejecting link aliases and concurrent mutation."""
    if path.is_symlink() or not stat.S_ISREG(path.lstat().st_mode):
        _fail("QUALITY_UNSAFE_FILE", "inputs must be regular files without symlinks")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > maximum or before.st_size <= 0:
            _fail("QUALITY_FILE_SIZE", f"input size must be 1..{maximum} bytes")
        digest, chunks, count = hashlib.sha256(), [], 0
        while chunk := stream.read(min(1024 * 1024, maximum + 1 - count)):
            count += len(chunk)
            if count > maximum:
                _fail("QUALITY_FILE_SIZE", "input grew beyond the bounded limit")
            digest.update(chunk)
            if keep:
                chunks.append(chunk)
        after = os.fstat(stream.fileno())
    signature = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    # On Windows, stat(path).st_ctime_ns is the creation time while fstat(fd)
    # reports the change time. Compare ctime across descriptor snapshots, but
    # use stable identity/size/mtime when checking that the path still names it.
    path_signature = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)
    if (count != before.st_size or signature(before) != signature(after) or
            path_signature(after) != path_signature(path.stat())):
        _fail("QUALITY_INPUT_CHANGED", "input changed while being verified")
    return b"".join(chunks) if keep else None, digest.hexdigest(), count


def _relative_file(root: Path, relative: Any) -> Path:
    relative = _text(relative, "evidence.path")
    try:
        relative.encode("utf-8")
    except UnicodeError as exc:
        raise GeodeticContractError("QUALITY_UNSAFE_PATH", "evidence paths must be valid UTF-8 text") from exc
    part = PurePosixPath(relative)
    if (part.is_absolute() or "\x00" in relative or "\\" in relative or ":" in relative or
            any(x in {"", ".", ".."} for x in relative.split("/"))):
        _fail("QUALITY_UNSAFE_PATH", "evidence paths must be clean relative POSIX paths")
    candidate = root.joinpath(*part.parts)
    if any(p.is_symlink() for p in (candidate, *candidate.parents) if p == root or root in p.parents):
        _fail("QUALITY_UNSAFE_PATH", "evidence paths must not traverse symlinks")
    if not candidate.resolve().is_relative_to(root):
        _fail("QUALITY_UNSAFE_PATH", "evidence path escapes its input directory")
    return candidate


def _manifest_path(value: str | Path) -> Path:
    try:
        path = Path(value).absolute()
    except (TypeError, ValueError) as exc:
        raise GeodeticContractError("QUALITY_UNSAFE_PATH", "manifest path must be a valid filesystem path") from exc
    if "\x00" in str(path):
        _fail("QUALITY_UNSAFE_PATH", "manifest path must not contain NUL")
    if any(parent.is_symlink() for parent in (path, *path.parents)):
        _fail("QUALITY_UNSAFE_PATH", "manifest path must not traverse symlinks")
    return path


def quality_manifest_input_paths(manifest_path: str | Path, *, expected_sha256: str | None = None) -> tuple[Path, ...]:
    """Inventory declared inputs, including missing files, before report creation.

    The checksum can bind this inventory to the exact manifest evaluated earlier.
    An unsafe or unparseable inventory is rejected; callers must not publish into
    an input set they could not establish. Evidence existence/hash checks belong
    to :func:`load_and_assess_quality`, not this read/write protection helper.
    """
    path = _manifest_path(manifest_path)
    payload, digest, _ = _regular_bytes(path, maximum=MAX_JSON_BYTES, keep=True)
    if expected_sha256 is not None and digest != _hash(expected_sha256, "evaluated manifest SHA-256"):
        _fail("QUALITY_MANIFEST_CHANGED", "manifest changed between assessment and output-path validation")
    manifest = _keys(_json_loads(payload), {"schema_version", "documents", "artifacts"}, "manifest")
    refs = _keys(manifest["documents"], {"protocol", "controls", "sar", "comparison"}, "documents")
    entries = manifest["artifacts"]
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_ARTIFACTS:
        _fail("QUALITY_ARTIFACT_COUNT", "cannot inventory an unbounded or absent artifact list")
    root, paths = path.parent.resolve(), [path]
    for ref in refs.values():
        ref = _keys(ref, {"path", "bytes", "sha256"}, "file reference")
        paths.append(_relative_file(root, ref["path"]))
    for entry in entries:
        entry = _keys(entry, {"source_id", "path", "bytes", "sha256"}, "artifact")
        paths.append(_relative_file(root, entry["path"]))
    return tuple(paths)


def _verify_reference(root: Path, record: Any, *, document: bool) -> tuple[dict, dict | None]:
    ref = _keys(record, {"path", "bytes", "sha256"}, "file reference")
    expected = _hash(ref["sha256"], "file.sha256")
    size = ref["bytes"]
    limit = MAX_JSON_BYTES if document else MAX_ARTIFACT_BYTES
    if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= limit:
        _fail("QUALITY_FILE_SIZE", "declared byte count is outside the bounded limit")
    path = _relative_file(root, ref["path"])
    payload, actual, count = _regular_bytes(path, maximum=limit, keep=document)
    if actual != expected or count != size:
        _fail("QUALITY_EVIDENCE_CHANGED", f"hash or byte count disagrees for {ref['path']}")
    receipt = {"path": ref["path"], "sha256": actual, "bytes": count}
    return receipt, _json_loads(payload) if document else None


def _source(identifier: Any, artifacts: dict[str, dict], *, digest: str | None = None) -> dict:
    identifier = _text(identifier, "source_id")
    if identifier not in artifacts:
        _fail("QUALITY_SOURCE_UNVERIFIED", f"source {identifier} has no verified file")
    source = artifacts[identifier]
    if digest is not None and source["sha256"] != digest:
        _fail("QUALITY_SOURCE_HASH_MISMATCH", f"source {identifier} disagrees with its declared provenance")
    return source


def _protocol(document: dict) -> dict:
    if isinstance(document, Mapping) and (
        document.get("schema_version") == "insar-quality-protocol-draft/1"
        or document.get("status") == "DRAFT_BLOCKED"
    ):
        _fail(
            "QUALITY_POLICY_NOT_FROZEN",
            "draft protocol is not an approved, frozen quality policy and cannot be evaluated",
        )
    item = _keys(document, {"schema_version", "protocol_id", "claim", "units", "positive_direction",
                           "frozen_at_utc", "validation_opened_at_utc", "processing_snapshot_sha256",
                           "comparison_plan_sha256", "thresholds", "independence_statement",
                           "covariance_assumptions"}, "protocol")
    if (item["schema_version"] != "insar-quality-protocol/1" or item["claim"] != CLAIM or
            item["units"] != "m" or item["positive_direction"] != "TOWARD_SATELLITE_POSITIVE"):
        _fail("QUALITY_CLAIM_UNSUPPORTED", "v1 supports signed relative LOS displacement change in metres")
    for name in ("protocol_id", "independence_statement", "covariance_assumptions"):
        _text(item[name], name)
    if utc_datetime(item["frozen_at_utc"], "frozen_at_utc") > utc_datetime(item["validation_opened_at_utc"], "validation_opened_at_utc"):
        _fail("QUALITY_POLICY_NOT_FROZEN", "protocol postdates access to validation controls")
    for name in ("processing_snapshot_sha256", "comparison_plan_sha256"):
        _hash(item[name], name)
    counts = {"min_observations", "min_target_clusters", "min_covariance_rank"}
    measures = {"max_abs_bias_m", "max_rmse_m", "max_abs_residual_m", "max_residual_std_m", "confidence_multiplier", "chi_square_alpha"}
    thresholds = _keys(item["thresholds"], counts | measures, "thresholds")
    for name in counts:
        _count(thresholds[name], name)
    for name in measures:
        _number(thresholds[name], name)
    if not 0 < thresholds["chi_square_alpha"] < 1:
        _fail("QUALITY_POLICY_INVALID", "chi_square_alpha must lie strictly between 0 and 1")
    return dict(item)


def _evaluate(documents: dict[str, dict], artifacts: dict[str, dict]) -> dict[str, Any]:
    protocol = _protocol(documents["protocol"])
    if protocol["processing_snapshot_sha256"] not in {item["sha256"] for item in artifacts.values()}:
        _fail("QUALITY_PROCESSING_SNAPSHOT_UNVERIFIED", "frozen processing snapshot bytes must be present among verified artifacts")
    control = parse_control_bundle(documents["controls"])
    if control.kind != "GNSS_ENU":
        _fail("QUALITY_OBSERVABLE_MISMATCH", "leveling UP requires a separate vertical claim; it is not LOS")
    if control.uncertainty_exclusions:
        _fail("QUALITY_UNCERTAINTY_INCOMPLETE", "control uncertainty exclusions must be resolved before validation")
    for source in control.sources:
        _source(source.source_id, artifacts, digest=source.sha256)

    sar_document = documents["sar"]
    sar_schema = sar_document.get("schema_version") if isinstance(sar_document, Mapping) else None
    sar = _keys(sar_document, {"schema_version", "product_id", "claim", "units", "positive_direction",
        "frame_id", "coordinate_epoch_utc", "interval_start_utc", "interval_end_utc", "reference_id",
        "processing_snapshot_sha256", "comparison_plan_sha256", "source_id", "processor", "phase_ambiguity_status", "phase_evidence_source_id",
        "selection_lineage_ids", "fitting_control_lineage_ids", "estimation_physical_cluster_ids",
        "observations", "covariance_m2", "covariance_scope"}, "SAR product")
    if (sar_schema not in {"insar-relative-los/1", "insar-relative-los/2"}
            or sar["schema_version"] != sar_schema or sar["claim"] != CLAIM or sar["units"] != "m" or
            sar["positive_direction"] != "TOWARD_SATELLITE_POSITIVE"):
        _fail("QUALITY_OBSERVABLE_MISMATCH", "SAR quantity, sign and units must match the declared contrast")
    for name in ("product_id", "frame_id", "reference_id"):
        _text(sar[name], name)
    native = _source(sar["source_id"], artifacts)
    _source(sar["phase_evidence_source_id"], artifacts)
    if native["sha256"] in {x.sha256 for x in control.sources}:
        _fail("QUALITY_CIRCULAR_EVIDENCE", "SAR and control source artifacts must be distinct")
    processor_fields = {"name", "version", "branch"}
    if sar_schema == "insar-relative-los/2":
        processor_fields |= {"engine_sha256", "engine_source_id"}
    processor = _keys(sar["processor"], processor_fields, "processor")
    for name, value in processor.items():
        _text(value, f"processor.{name}")
    if processor["branch"] not in {"SBAS", "PS"}:
        _fail("QUALITY_PROCESSOR_SCOPE", "processor branch must explicitly identify SBAS or PS")
    if sar_schema == "insar-relative-los/2":
        engine_sha256 = _hash(processor["engine_sha256"], "processor.engine_sha256")
        _source(processor["engine_source_id"], artifacts, digest=engine_sha256)
    if sar["processing_snapshot_sha256"] != protocol["processing_snapshot_sha256"]:
        _fail("QUALITY_PROCESSING_CHANGED", "SAR processing configuration differs from the frozen protocol")
    if sar["comparison_plan_sha256"] != protocol["comparison_plan_sha256"]:
        _fail("QUALITY_OBSERVATION_OPERATOR_MISMATCH", "SAR extraction must declare the exact frozen spatial/temporal observation plan")
    if _text(sar["phase_ambiguity_status"], "phase_ambiguity_status") not in {"UNIQUE", "UNRESOLVED"}:
        _fail("QUALITY_PHASE_STATUS_INVALID", "phase ambiguity must be UNIQUE or UNRESOLVED")
    excluded_lineage = set(_ids(sar["selection_lineage_ids"], "selection_lineage_ids")) | set(
        _ids(sar["fitting_control_lineage_ids"], "fitting_control_lineage_ids"))
    excluded_clusters = set(_ids(sar["estimation_physical_cluster_ids"], "estimation_physical_cluster_ids"))
    scope = _keys(sar["covariance_scope"], {"included_components", "excluded_components", "description"}, "SAR covariance scope")
    if not _SAR_COMPONENTS <= set(_ids(scope["included_components"], "SAR covariance components", nonempty=True)) or _ids(scope["excluded_components"], "SAR exclusions"):
        _fail("QUALITY_UNCERTAINTY_INCOMPLETE", "SAR covariance must explicitly cover all required uncertainty components")
    _text(scope["description"], "SAR covariance description")

    comparison = _keys(documents["comparison"], {"schema_version", "plan", "joint_covariance_m2", "covariance_scope",
        "residual_distribution", "uncertainty_model_role"}, "comparison")
    if comparison["schema_version"] != "insar-los-comparison/1":
        _fail("QUALITY_SCHEMA_UNSUPPORTED", "unsupported comparison schema")
    if (comparison["residual_distribution"] != "ZERO_MEAN_GAUSSIAN_FIXED_COVARIANCE" or
            comparison["uncertainty_model_role"] != "PREDECLARED_EXTERNAL"):
        _fail("QUALITY_STATISTICAL_MODEL_UNSUPPORTED", "chi-square requires declared Gaussian errors and externally fixed covariance model")
    _text(comparison["covariance_scope"], "comparison covariance scope")
    plan = _keys(comparison["plan"], {"plan_id", "frame_id", "coordinate_epoch_utc", "control_reference_epoch_utc",
        "interval_start_utc", "interval_end_utc", "sar_reference_id", "geometry_source", "associations", "samples",
        "model_correction_m", "model_error_components", "uncertainty_source_id", "uncertainty_source_sha256",
        "joint_covariance_sha256", "uncertainty_assumptions"}, "comparison plan")
    if canonical_hash(plan) != protocol["comparison_plan_sha256"]:
        _fail("QUALITY_PLAN_CHANGED", "comparison selection, geometry or corrections changed after protocol freeze")
    _text(plan["plan_id"], "plan_id")
    _text(plan["uncertainty_assumptions"], "uncertainty_assumptions")
    _source(plan["uncertainty_source_id"], artifacts, digest=_hash(plan["uncertainty_source_sha256"], "uncertainty source hash"))
    if _hash(plan["joint_covariance_sha256"], "joint covariance hash") != canonical_hash(comparison["joint_covariance_m2"]):
        _fail("QUALITY_COVARIANCE_CHANGED", "joint covariance differs from its frozen comparison plan")
    if not _MODEL_COMPONENTS <= set(_ids(plan["model_error_components"], "model_error_components", nonempty=True)):
        _fail("QUALITY_UNCERTAINTY_INCOMPLETE", "model uncertainty must include support, temporal, LOS and datum terms")
    start, end = (utc_datetime(plan[x], x) for x in ("interval_start_utc", "interval_end_utc"))
    if start >= end:
        _fail("QUALITY_INTERVAL_INVALID", "comparison start must precede end")
    if (start != utc_datetime(sar["interval_start_utc"], "SAR start") or end != utc_datetime(sar["interval_end_utc"], "SAR end") or
            sar["frame_id"] != plan["frame_id"] or sar["reference_id"] != plan["sar_reference_id"] or
            utc_datetime(sar["coordinate_epoch_utc"], "SAR coordinate epoch") != utc_datetime(plan["coordinate_epoch_utc"], "plan coordinate epoch")):
        _fail("QUALITY_DATUM_MISMATCH", "SAR and comparison need the same frame, coordinate epoch, interval and reference")
    geometry = _keys(plan["geometry_source"], {"source_id", "uri", "sha256", "processing_version"}, "geometry source")
    _source(geometry["source_id"], artifacts, digest=_hash(geometry["sha256"], "geometry hash"))
    associations = {}
    if not isinstance(plan["associations"], list) or not 1 <= len(plan["associations"]) <= 2 * MAX_COMPARISONS:
        _fail("QUALITY_ASSOCIATIONS_INVALID", "bounded explicit physical associations are required")
    for raw in plan["associations"]:
        item = _keys(raw, {"association_id", "control_support_id", "sar_support_id", "physical_cluster_id", "model", "description", "evidence_source_id", "evidence_sha256"}, "association")
        for key, value in item.items():
            _text(value, f"association.{key}")
        if item["model"] not in {"COMMON_RIGID_MONUMENT", "EXPLICIT_LOCAL_TIE"}:
            _fail("QUALITY_COLLOCATION_UNSUPPORTED", "nearest pixel or proximity alone is not a physical association")
        _source(item["evidence_source_id"], artifacts, digest=_hash(item["evidence_sha256"], "association evidence hash"))
        if item["association_id"] in associations:
            _fail("QUALITY_DUPLICATE_ID", "duplicate association ID")
        associations[item["association_id"]] = item

    rows = sar["observations"]
    samples = plan["samples"]
    if (not isinstance(rows, list) or not 1 <= len(rows) <= MAX_COMPARISONS or
            not isinstance(samples, list) or len(samples) != len(rows)):
        _fail("QUALITY_SAMPLE_COUNT", "each bounded SAR observation needs exactly one frozen comparison")
    n = len(rows)
    sar_rows = {}
    for raw in rows:
        item = _keys(raw, {"observation_id", "target_support_id", "reference_support_id", "value_m", "quality_status", "observation_mode"}, "SAR observation")
        for name in ("observation_id", "target_support_id", "reference_support_id"):
            _text(item[name], name)
        if item["observation_id"] in sar_rows:
            _fail("QUALITY_DUPLICATE_ID", "duplicate SAR observation ID")
        if item["quality_status"] != "ACCEPTED" or _text(item["observation_mode"], "observation_mode") not in {"OBSERVED", "MODEL_EVALUATED"}:
            _fail("QUALITY_SAR_NOT_ACCEPTED", "only accepted, explicitly observed or modeled values may be compared")
        _number(item["value_m"], "SAR value", positive=False)
        sar_rows[item["observation_id"]] = item
    input_cov = covariance_matrix(sar["covariance_m2"], n, "SAR covariance_m2")
    lookup = {x.observation_id: x for x in control.observations}
    selected, vectors, matched, contrasts, output_ids, identities, target_clusters = [], [], [], [], [], set(), set()
    for raw in samples:
        sample = _keys(raw, {"comparison_id", "sar_observation_id", "target_association_id", "reference_association_id", "endpoints"}, "sample")
        comparison_id = _text(sample["comparison_id"], "comparison_id")
        sar_id = _text(sample["sar_observation_id"], "sar_observation_id")
        if comparison_id in output_ids or sar_id not in sar_rows or sar_id in matched:
            _fail("QUALITY_DUPLICATE_ID", "comparisons and SAR matches must be one-to-one")
        output_ids.append(comparison_id)
        matched.append(sar_id)
        observation = sar_rows[sar_id]
        endpoints = _keys(sample["endpoints"], set(_ROLES), "endpoints")
        contrast, endpoint_ids, cluster_pair = {}, [], []
        for role, coefficient in zip(_ROLES, _COEFFICIENTS):
            endpoint = _keys(endpoints[role], {"control_observation_id", "los_enu"}, "endpoint")
            identifier = _text(endpoint["control_observation_id"], "control_observation_id")
            if identifier not in lookup:
                _fail("QUALITY_CONTROL_MISSING", "every endpoint must name an existing control observation")
            observed = lookup[identifier]
            endpoint_ids.append(identifier)
            if observed.epoch_utc != (start if role.endswith("start") else end) or observed.temporal_support != "INSTANT":
                _fail("QUALITY_TEMPORAL_MISMATCH", "control endpoints require exact instants; interval means need an upstream temporal model")
            if (set(observed.lineage_ids) | {identifier}) & excluded_lineage or observed.physical_cluster_id in excluded_clusters:
                _fail("QUALITY_HOLDOUT_LEAKAGE", "validation controls overlap selection or estimation lineage/clusters")
            side = "target" if role.startswith("target") else "reference"
            association_id = _text(sample[side + "_association_id"], side + "_association_id")
            if association_id not in associations:
                _fail("QUALITY_ASSOCIATION_MISSING", "each endpoint requires a verified physical association")
            association = associations[association_id]
            if (association["control_support_id"] != observed.support_id or association["sar_support_id"] != observation[side + "_support_id"] or
                    association["physical_cluster_id"] != observed.physical_cluster_id):
                _fail("QUALITY_PHYSICAL_SUPPORT_MISMATCH", "GNSS, local tie and SAR support identities disagree")
            if role.endswith("start"):
                cluster_pair.append(observed.physical_cluster_id)
            vector = finite_array(endpoint["los_enu"], "LOS vector", shape=(3,))
            if identifier in selected:
                index = selected.index(identifier)
                if not np.array_equal(vectors[index], vector):
                    _fail("QUALITY_GEOMETRY_CONFLICT", "a reused control observation has inconsistent LOS geometry")
            else:
                index = len(selected)
                selected.append(identifier)
                vectors.append(vector)
            contrast[index] = contrast.get(index, 0.0) + coefficient
        if len(set(endpoint_ids)) != 4 or cluster_pair[0] == cluster_pair[1] or observation["target_support_id"] == observation["reference_support_id"]:
            _fail("QUALITY_TAUTOLOGICAL_CONTRAST", "target and reference must be distinct physical control supports")
        for a, b in ((endpoint_ids[0], endpoint_ids[1]), (endpoint_ids[2], endpoint_ids[3])):
            if lookup[a].segment_id != lookup[b].segment_id:
                _fail("QUALITY_CONTROL_SEGMENT_CHANGED", "comparison cannot cross unmodeled antenna/reference changes")
        identity = tuple(endpoint_ids)
        if identity in identities:
            _fail("QUALITY_DUPLICATE_CONTRAST", "duplicate physical comparisons do not create independent observations")
        identities.add(identity)
        target_clusters.add(cluster_pair[0])
        contrasts.append(contrast)

    projected = project_gnss_to_los(control, selected, vectors, frame_id=plan["frame_id"],
        coordinate_epoch_utc=plan["coordinate_epoch_utc"], reference_epoch_utc=plan["control_reference_epoch_utc"],
        geometry_epochs_utc=[lookup[x].epoch_utc.isoformat() for x in selected],
        support_ids=[lookup[x].support_id for x in selected], geometry_provenance=geometry, required_role="VALIDATION")
    design = np.zeros((n, len(selected)))
    for row, coefficients in enumerate(contrasts):
        for column, coefficient in coefficients.items():
            design[row, column] = coefficient
    expected = linear_reference(projected.values_m, projected.covariance_m2, design,
        source_id=control.bundle_id, observation_ids=selected, output_ids=output_ids,
        frame_id=plan["frame_id"], coordinate_epoch_utc=plan["coordinate_epoch_utc"],
        reference_id=plan["sar_reference_id"], quantity="LOS", units="m",
        covariance_scope=control.covariance_scope, reference_description="Target end-start minus reference end-start",
        interval=[plan["interval_start_utc"], plan["interval_end_utc"]])
    order = [list(sar_rows).index(x) for x in matched]
    sar_cov = input_cov[np.ix_(order, order)]
    corrections = finite_array(plan["model_correction_m"], "model_correction_m", shape=(n,))
    # Block order is [SAR in comparison order, projected GNSS contrast, model correction].
    joint = covariance_matrix(comparison["joint_covariance_m2"], 3 * n, "joint residual input covariance")
    for actual, required in ((joint[:n, :n], sar_cov), (joint[n:2*n, n:2*n], expected.covariance)):
        scale = max(float(np.max(np.abs(required))), np.finfo(float).tiny)
        if not np.allclose(actual, required, rtol=1e-10, atol=scale * 1e-12):
            _fail("QUALITY_COVARIANCE_BLOCK_MISMATCH", "joint covariance disagrees with supplied SAR or computed control covariance")
    residual_transform = np.concatenate((np.eye(n), -np.eye(n), -np.eye(n)), axis=1)
    total_cov = covariance_matrix(residual_transform @ joint @ residual_transform.T, n, "total residual covariance")
    observed = finite_array([sar_rows[x]["value_m"] for x in matched], "observed LOS", shape=(n,))
    residual = finite_array(observed - expected.values - corrections, "residual", shape=(n,))
    statistics = residual_statistics(residual, total_cov)
    threshold = protocol["thresholds"]
    gates = []

    def gate(code, passed, *, state="FAIL", value=None, limit=None):
        gates.append({"code": code, "status": "PASS" if passed else state, "value": value, "limit": limit})

    gate("PHASE_BRANCH_UNIQUE", sar["phase_ambiguity_status"] == "UNIQUE", state="INCONCLUSIVE", value=sar["phase_ambiguity_status"])
    gate("OBSERVATION_SUPPORT", n >= threshold["min_observations"], state="INCONCLUSIVE", value=n, limit=threshold["min_observations"])
    gate("TARGET_CLUSTER_SUPPORT", len(target_clusters) >= threshold["min_target_clusters"], state="INCONCLUSIVE", value=len(target_clusters), limit=threshold["min_target_clusters"])
    gate("COVARIANCE_INFORMATION", statistics["covariance_rank"] >= threshold["min_covariance_rank"], state="INCONCLUSIVE", value=statistics["covariance_rank"], limit=threshold["min_covariance_rank"])
    gate("COVARIANCE_NULLSPACE_CONSISTENCY", statistics["covariance_consistent"])
    gate("ABSOLUTE_RMSE", statistics["rmse"] <= threshold["max_rmse_m"], value=statistics["rmse"], limit=threshold["max_rmse_m"])
    gate("MAX_ABSOLUTE_RESIDUAL", statistics["max_abs"] <= threshold["max_abs_residual_m"], value=statistics["max_abs"], limit=threshold["max_abs_residual_m"])
    gate("CHI_SQUARE_COMPATIBILITY", statistics["chi_square_p_value"] >= threshold["chi_square_alpha"], value=statistics["chi_square_p_value"], limit=threshold["chi_square_alpha"])
    bias, sigma = statistics["gls_bias"], statistics["gls_bias_std"]
    bias_bound = None if bias is None or sigma is None else abs(bias) + threshold["confidence_multiplier"] * sigma
    if bias_bound is not None and not math.isfinite(bias_bound):
        _fail("QUALITY_NUMERICAL_INSTABILITY", "bias confidence bound exceeds finite numeric range")
    gate("BIAS_EQUIVALENCE", bias_bound is not None and bias_bound <= threshold["max_abs_bias_m"],
         state="FAIL" if bias is not None and abs(bias) > threshold["max_abs_bias_m"] else "INCONCLUSIVE", value=bias_bound, limit=threshold["max_abs_bias_m"])
    max_std = float(np.sqrt(max(0.0, float(np.max(np.diag(total_cov))))))
    gate("UNCERTAINTY_PRECISION", max_std <= threshold["max_residual_std_m"], state="INCONCLUSIVE", value=max_std, limit=threshold["max_residual_std_m"])
    decision = "FAIL" if any(g["status"] == "FAIL" for g in gates) else "INCONCLUSIVE" if any(g["status"] == "INCONCLUSIVE" for g in gates) else "PASS"
    return {"scientific_decision": decision, "scope": {"claim": CLAIM, "units": "m", "positive_direction": "TOWARD_SATELLITE_POSITIVE",
            "frame_id": plan["frame_id"], "coordinate_epoch_utc": plan["coordinate_epoch_utc"], "reference_id": plan["sar_reference_id"],
            "interval_start_utc": plan["interval_start_utc"], "interval_end_utc": plan["interval_end_utc"],
            "processing_snapshot_sha256": sar["processing_snapshot_sha256"],
            "comparison_plan_sha256": sar["comparison_plan_sha256"], "processor": dict(processor)},
        "protocol_id": protocol["protocol_id"], "protocol_sha256": canonical_hash(protocol), "product_id": sar["product_id"],
        "comparison_ids": output_ids, "control_observation_ids": selected, "target_physical_clusters": sorted(target_clusters),
        "observed_los_change_m": observed.tolist(), "control_los_change_m": expected.values.tolist(),
        "model_correction_m": corrections.tolist(), "residual_m": residual.tolist(), "total_covariance_m2": total_cov.tolist(),
        "statistics": statistics, "bias_confidence_bound_m": bias_bound, "max_residual_std_m": max_std,
        "gates": gates, "reason_codes": [g["code"] for g in gates if g["status"] != "PASS"],
        "control_contrast_version": expected.version_id, "thresholds": dict(threshold)}


def load_and_assess_quality(manifest_path: str | Path) -> dict[str, Any]:
    """Verify local evidence and return PASS/FAIL/INCONCLUSIVE/BLOCKED for v1 scope.

    No input is modified, no URL is fetched and no native processor is invoked.
    Missing, malformed or unverifiable evidence produces a structured BLOCKED
    report. A numerical PASS does not certify whole-product scientific readiness.
    """
    report = {"schema_version": REPORT_SCHEMA, "evaluator_scope": SCOPE,
              "scientific_readiness": "NOT_VALIDATED", "product_promotion": False,
              "evidence_verification": "INCOMPLETE", "verified_documents": {}, "verified_artifacts": {},
              "limitations": [
                  "Decision applies only to the declared normalized relative LOS comparison and supplied uncertainty model.",
                  "Hash verification checks bytes; source authenticity, physical associations and pre-registration chronology require independent audit.",
                  "Native phase integrity and ambiguity claims are supplied evidence; this evaluator does not reprocess SAR samples.",
                  "No claim about untested locations, dates, vertical displacement, annual accuracy or full product release is made.",
                  "Chi-square non-rejection alone is not accuracy proof; absolute tolerances, bias confidence bound and precision also apply."]}
    try:
        path = _manifest_path(manifest_path)
        payload, digest, size = _regular_bytes(path, maximum=MAX_JSON_BYTES, keep=True)
        report["manifest_sha256"] = digest
        manifest = _keys(_json_loads(payload), {"schema_version", "documents", "artifacts"}, "manifest")
        if manifest["schema_version"] != MANIFEST_SCHEMA:
            _fail("QUALITY_SCHEMA_UNSUPPORTED", "unsupported quality manifest version")
        refs = _keys(manifest["documents"], {"protocol", "controls", "sar", "comparison"}, "documents")
        entries = manifest["artifacts"]
        if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_ARTIFACTS:
            _fail("QUALITY_ARTIFACT_COUNT", "manifest requires a bounded nonempty artifact list")
        total = size
        for ref in [*refs.values(), *entries]:
            if (not isinstance(ref, dict) or isinstance(ref.get("bytes"), bool) or
                    not isinstance(ref.get("bytes"), int) or ref["bytes"] <= 0):
                _fail("QUALITY_FILE_SIZE", "every file needs a positive integer byte count")
            total += ref["bytes"]
        if total > MAX_TOTAL_BYTES:
            _fail("QUALITY_TOTAL_SIZE", "manifest exceeds total bounded input size")
        documents, root = {}, path.parent.resolve()
        for name, ref in refs.items():
            receipt, document = _verify_reference(root, ref, document=True)
            report["verified_documents"][name], documents[name] = receipt, document
        for entry in entries:
            _keys(entry, {"source_id", "path", "bytes", "sha256"}, "artifact")
            identifier = _text(entry["source_id"], "artifact.source_id")
            if identifier in report["verified_artifacts"]:
                _fail("QUALITY_DUPLICATE_ID", "artifact source IDs must be unique")
            receipt, _ = _verify_reference(root, {k: v for k, v in entry.items() if k != "source_id"}, document=False)
            report["verified_artifacts"][identifier] = receipt
        report["evidence_verification"] = "VERIFIED_BYTES"
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            # Validate serialization before accepting derived fields into the
            # base report, so a nonfinite result can still become safe BLOCKED.
            candidate = {**report, **_evaluate(documents, report["verified_artifacts"])}
            candidate["report_id"] = canonical_hash(candidate)
        return candidate
    except GeodeticContractError as exc:
        report.update(scientific_decision="BLOCKED", reason_codes=[exc.code], error=_safe_error_text(exc))
    except (OSError, UnicodeError) as exc:
        report.update(scientific_decision="BLOCKED", reason_codes=["QUALITY_INPUT_UNAVAILABLE"], error=_safe_error_text(exc))
    except (FloatingPointError, np.linalg.LinAlgError, OverflowError) as exc:
        report.update(scientific_decision="BLOCKED", reason_codes=["QUALITY_NUMERICAL_INSTABILITY"], error=_safe_error_text(exc))
    except ImportError as exc:
        report.update(scientific_decision="BLOCKED", reason_codes=["QUALITY_GEODESY_DEPENDENCY_MISSING"], error=_safe_error_text(exc))
    report["report_id"] = canonical_hash(report)
    return report
