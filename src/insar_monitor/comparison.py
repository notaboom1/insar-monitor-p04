"""Product-bound numerical and geodetic comparison reports.

The runner reuses the established PS and GNSS evaluators. Reports are
content-addressed, create-only artifacts; they never modify source products.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import Any


REQUEST_SCHEMA = "insar-comparison-request/1"
REPORT_SCHEMA = "insar-comparison-report/1"
MAX_REQUEST_BYTES = 1024 * 1024
MAX_REPORT_BYTES = 16 * 1024 * 1024
MAX_PRODUCT_BYTES = 8 * 1024**3
MAX_SELECTED_POINTS = 100_000
MAX_SBAS_COMPARISON_VALUES = 5_000_000
_SHA = re.compile(r"[0-9a-f]{64}")
_INT64 = re.compile(r"-?(0|[1-9][0-9]*)")


class _Blocked(ValueError):
    def __init__(self, code: str, message: str, *, details: dict | None = None):
        super().__init__(message)
        self.code, self.details = code, details or {}


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _constant(value):
    raise ValueError(f"non-finite JSON number: {value}")


def _json_bytes(payload: bytes) -> dict:
    value = json.loads(payload.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant)
    if not isinstance(value, dict):
        raise ValueError("JSON document root must be an object")
    return value


def _digest(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        raise _Blocked("COMPARISON_HASH_INVALID", f"{name} must be a lowercase SHA-256")
    return value


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        raise _Blocked("COMPARISON_CONTRACT_INVALID", f"{name} must be non-empty bounded text")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise _Blocked("COMPARISON_CONTRACT_INVALID", f"{name} must be valid UTF-8") from exc
    return value


def _path(value: Any, base: Path, name: str, *, directory: bool = False) -> Path:
    raw = _text(value, name)
    if "\x00" in raw:
        raise _Blocked("COMPARISON_PATH_INVALID", f"{name} contains NUL")
    path = Path(raw)
    if not path.is_absolute():
        path = base / path
    path = path.absolute()
    if any(parent.is_symlink() for parent in (path, *path.parents)):
        raise _Blocked("COMPARISON_PATH_UNSAFE", f"{name} cannot traverse a symbolic link")
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise _Blocked("COMPARISON_INPUT_UNAVAILABLE", f"{name} is unavailable") from exc
    if directory:
        if not resolved.is_dir():
            raise _Blocked("COMPARISON_PATH_INVALID", f"{name} must identify a directory")
    elif not resolved.is_file():
        raise _Blocked("COMPARISON_PATH_INVALID", f"{name} must identify a regular file")
    return resolved


def _file_signature(value):
    return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)


def _path_signature(value):
    # Windows path.stat() exposes creation time as ctime while fstat(fd)
    # exposes change time; compare stable identity/size/mtime across them.
    return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)


def _hash_file(path: Path, *, maximum: int) -> tuple[str, int, tuple]:
    if path.is_symlink():
        raise _Blocked("COMPARISON_PATH_UNSAFE", "comparison inputs cannot be symbolic links")
    try:
        before_path = path.stat()
        if not stat.S_ISREG(before_path.st_mode) or before_path.st_size <= 0 or before_path.st_size > maximum:
            raise _Blocked("COMPARISON_FILE_SIZE", "comparison input is empty or exceeds its bounded byte limit")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
        digest, count = hashlib.sha256(), 0
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise _Blocked("COMPARISON_PATH_UNSAFE", "comparison input must be a regular file")
            while chunk := stream.read(1024 * 1024):
                count += len(chunk)
                if count > maximum:
                    raise _Blocked("COMPARISON_FILE_SIZE", "comparison input grew beyond its byte limit")
                digest.update(chunk)
            after = os.fstat(stream.fileno())
        current = path.stat()
    except _Blocked:
        raise
    except OSError as exc:
        raise _Blocked("COMPARISON_INPUT_UNAVAILABLE", "comparison input could not be read") from exc
    if (count != before.st_size or _file_signature(before) != _file_signature(after)
            or _path_signature(after) != _path_signature(current)):
        raise _Blocked("COMPARISON_INPUT_CHANGED", "comparison input changed while its hash was calculated")
    return digest.hexdigest(), count, _file_signature(after)


def _read_bounded_json(path: Path, *, maximum: int) -> tuple[dict, str, int]:
    actual, size, signature = _hash_file(path, maximum=maximum)
    try:
        with path.open("rb") as stream:
            payload = stream.read(maximum + 1)
        if len(payload) > maximum:
            raise _Blocked("COMPARISON_FILE_SIZE", "comparison JSON exceeds its byte budget")
        current_hash, current_size, current_signature = _hash_file(path, maximum=maximum)
        value = _json_bytes(payload)
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        if isinstance(exc, _Blocked):
            raise
        raise _Blocked("COMPARISON_JSON_INVALID", "comparison JSON is invalid or unreadable") from exc
    if actual != current_hash or size != current_size or signature != current_signature:
        raise _Blocked("COMPARISON_INPUT_CHANGED", "comparison JSON changed while it was read")
    return value, actual, size


def _utc_instant(value: Any, name: str) -> tuple[datetime, str]:
    if not isinstance(value, str) or not 1 <= len(value) <= 40:
        raise _Blocked("COMPARISON_TIME_INVALID", f"{name} must be an ISO-8601 UTC instant")
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if instant.tzinfo is None or instant.utcoffset() != timezone.utc.utcoffset(instant):
            raise ValueError("UTC offset required")
        instant = instant.astimezone(timezone.utc)
    except (ValueError, OverflowError) as exc:
        raise _Blocked("COMPARISON_TIME_INVALID", f"{name} must be an ISO-8601 UTC instant") from exc
    canonical = instant.isoformat(timespec="microseconds").replace("+00:00", "Z")
    return instant, canonical


def _date_label(value: Any, name: str) -> str:
    text = str(value)
    if re.fullmatch(r"\d{8}", text):
        text = f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    if "T" in text:
        return _utc_instant(text, name)[0].date().isoformat()
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError as exc:
        raise _Blocked("COMPARISON_TIME_INVALID", f"{name} has an invalid calendar date") from exc


def _check_geometry_assets(descriptor: dict, contract: dict, base: Path) -> list[dict]:
    declared = []
    one = contract.get("geometry_asset")
    if isinstance(one, dict):
        declared.append(one)
    many = contract.get("geometry_assets", [])
    if not isinstance(many, list):
        raise _Blocked("COMPARISON_GEOMETRY_INVALID", "geometry asset inventory must be a list")
    declared.extend(many)
    entries = descriptor.get("geometry_assets")
    if not declared or not isinstance(entries, list) or len(entries) != len(declared):
        raise _Blocked("COMPARISON_GEOMETRY_INVALID", "every contract geometry asset needs an explicit path and hash")
    expected = sorted(_digest(item.get("sha256"), "geometry contract asset hash")
                      for item in declared if isinstance(item, dict))
    if len(expected) != len(declared):
        raise _Blocked("COMPARISON_GEOMETRY_INVALID", "geometry contract asset entry is malformed")
    observed = []
    for index, item in enumerate(entries):
        if not isinstance(item, dict):
            raise _Blocked("COMPARISON_GEOMETRY_INVALID", "geometry asset descriptor must be an object")
        path = _path(item.get("path"), base, f"geometry_assets[{index}].path")
        expected_hash = _digest(item.get("sha256"), f"geometry_assets[{index}].sha256")
        actual, _, _ = _hash_file(path, maximum=MAX_PRODUCT_BYTES)
        if actual != expected_hash:
            raise _Blocked("COMPARISON_HASH_MISMATCH", f"geometry asset {index} changed after product completion",
                           details={"expected_sha256": expected_hash, "observed_sha256": actual})
        observed.append({"sha256": actual, "bytes": path.stat().st_size})
    if sorted(item["sha256"] for item in observed) != expected:
        raise _Blocked("COMPARISON_GEOMETRY_INVALID", "geometry asset paths do not match the hash-bound contract")
    return sorted(observed, key=lambda item: item["sha256"])


def _geometry_contract_without_local_paths(contract: dict) -> dict:
    """Remove host-local asset paths while preserving geometry identity/content."""
    normalized = json.loads(_canonical(contract).decode("utf-8"))
    single = normalized.get("geometry_asset")
    if isinstance(single, dict):
        single.pop("path_relative_to_job", None)
    many = normalized.get("geometry_assets")
    if isinstance(many, list):
        for item in many:
            if isinstance(item, dict):
                item.pop("path_relative_to_job", None)
    return normalized


def _job_validation_protocol(job_directory: Path, record: dict, job_result: dict,
                            descriptor: dict, name: str) -> dict | None:
    specification, request_hash, _ = _read_bounded_json(job_directory / "request.json", maximum=MAX_REQUEST_BYTES)
    if request_hash != record.get("request_sha256"):
        raise _Blocked("COMPARISON_COMPLETION_INVALID", f"{name} candidate request hash changed")
    protocol = specification.get("validation_protocol")
    if (protocol != descriptor.get("validation_protocol") or protocol != job_result.get("validation_protocol")
            or protocol != record.get("validation_protocol")
            or record.get("validation_protocol_sha256") != (protocol.get("protocol_sha256") if protocol else None)
            or record.get("candidate_specification_sha256") != (protocol.get("candidate_specification_sha256") if protocol else None)):
        raise _Blocked("COMPARISON_PROTOCOL_MISMATCH", f"{name} job, worker receipt and descriptor disagree on validation protocol")
    if protocol is None:
        return None
    try:
        from .processing.native_pipeline import verify_validation_protocol
        verified = verify_validation_protocol(specification)
        preflight, preflight_hash, _ = _read_bounded_json(job_directory / "preflight.json", maximum=MAX_REQUEST_BYTES)
        if preflight_hash != record.get("preflight_sha256"):
            raise ValueError("preflight file hash changed")
        if preflight.get("normalized_specification", {}).get("validation_protocol") != verified:
            raise ValueError("preflight does not retain the bound protocol")
        from .processing.native_pipeline import _canonical_sha256
        if _canonical_sha256(preflight.get("inventory")) != verified["preflight_inventory_sha256"]:
            raise ValueError("preflight inventory differs from the bound protocol scope")
        bound_at = _utc_instant(verified["bound_at_utc"], f"{name}.validation_protocol.bound_at_utc")[0]
        created_at = _utc_instant(record.get("created_utc"), f"{name}.job.created_utc")[0]
    except Exception as exc:
        raise _Blocked("COMPARISON_PROTOCOL_INVALID", f"{name} validation protocol failed verification: {exc}") from exc
    if bound_at > created_at:
        raise _Blocked("COMPARISON_PROTOCOL_NOT_PREREGISTERED", f"{name} protocol was bound after candidate submission")
    return verified


def _protocol_report_summary(protocol):
    if protocol is None:
        return {"status": "UNBOUND_EXPLORATORY"}
    return {"status": "BOUND_BEFORE_CANDIDATE", "protocol_id": protocol["protocol_id"],
        "protocol_sha256": protocol["protocol_sha256"],
        "candidate_specification_sha256": protocol["candidate_specification_sha256"],
        "preflight_inventory_sha256": protocol["preflight_inventory_sha256"],
        "policy_sha256": protocol["policy_sha256"], "plan_sha256": protocol["plan_sha256"],
        "support": protocol["support"], "support_sha256": protocol["support_sha256"],
        "predeclared_exclusions": protocol["predeclared_exclusions"],
        "exclusions_sha256": protocol["exclusions_sha256"],
        "processing_scope": protocol["processing_scope"],
        "processing_scope_sha256": protocol["processing_scope_sha256"]}


def _load_ps_product(descriptor: Any, name: str, base: Path) -> dict:
    if not isinstance(descriptor, dict):
        raise _Blocked("COMPARISON_PRODUCT_INVALID", f"{name} product descriptor must be an object")
    source_kind = descriptor.get("source_kind", "insar_monitor_job")
    if source_kind == "independent_ps_reference":
        if name != "reference":
            raise _Blocked("COMPARISON_PRODUCT_INVALID", "an independent PS reference can only fill the reference role")
        return _load_independent_ps_reference(descriptor, base)
    if source_kind != "insar_monitor_job":
        raise _Blocked("COMPARISON_PRODUCT_INVALID", f"{name} source_kind is unsupported")
    job_id = _text(descriptor.get("job_id"), f"{name}.job_id")
    job_directory = _path(descriptor.get("job_directory"), base,
                          f"{name}.job_directory", directory=True)
    product_index = descriptor.get("product_index")
    if isinstance(product_index, bool) or not isinstance(product_index, int) or not 0 <= product_index < 16:
        raise _Blocked("COMPARISON_PRODUCT_INVALID", f"{name}.product_index is outside its bounded range")
    record_path, result_path = job_directory / "job.json", job_directory / "result.json"
    record, record_hash, _ = _read_bounded_json(record_path, maximum=MAX_REQUEST_BYTES)
    job_result, job_result_hash, _ = _read_bounded_json(result_path, maximum=MAX_REQUEST_BYTES)
    if (record.get("id") != job_id or record.get("kind") not in {"ps", "safe_ps", "scene_ps"}
            or record.get("state") != "COMPLETED"):
        raise _Blocked("COMPARISON_JOB_INVALID", f"{name} job record is not the declared completed PS job")
    try:
        from .desktop_jobs import _completion_inventory
        completion = _completion_inventory(job_directory, record, job_result)
    except Exception as exc:
        raise _Blocked("COMPARISON_COMPLETION_INVALID", f"{name} completed job inventory failed verification: {exc}") from exc
    validation_protocol = _job_validation_protocol(job_directory, record, job_result, descriptor, name)
    products = job_result.get("products", [])
    if not isinstance(products, list) or not 0 <= product_index < len(products):
        raise _Blocked("COMPARISON_PRODUCT_INVALID", f"{name} job has no product at the requested index")
    product_item = products[product_index]
    product_inventory = completion["products"][product_index]
    if (product_item.get("kind") != "ps" or product_inventory.get("kind") != "ps"
            or descriptor.get("parent_job_kind", record["kind"]) != record["kind"]
            or descriptor.get("product_kind", "ps") != "ps"):
        raise _Blocked("COMPARISON_PROFILE_UNSUPPORTED", f"{name} final-product comparison supports verified PS products only")
    # Queue records derive this path from their owned job directory at read
    # time; older persisted records do not duplicate it into job.json.
    output_directory = _path(record.get("output_directory", str(job_directory / "output")), base,
                             f"{name}.output_directory", directory=True)
    product_directory = _path(product_item.get("directory"), output_directory,
                              f"{name}.product_directory", directory=True)
    if not product_directory.is_relative_to(output_directory):
        raise _Blocked("COMPARISON_PATH_UNSAFE", f"{name} product escapes its completed job output")
    data_path = product_directory / "result.h5"
    receipt_name = product_inventory.get("receipt")
    if receipt_name not in {"run_state.json", "tiled_run_state.json"}:
        raise _Blocked("COMPARISON_PRODUCT_INVALID", f"{name} completed product has an invalid engine receipt")
    receipt_path = product_directory / receipt_name
    contract_path = product_directory / "geometry_time_contract.json"
    data_expected = _digest(product_inventory.get("data_sha256"), f"{name}.completed_product.data_sha256")
    receipt_expected = _digest(product_inventory.get("receipt_sha256"), f"{name}.completed_product.receipt_sha256")
    contract_descriptor = product_inventory.get("geometry_time_contract")
    if not isinstance(contract_descriptor, dict) or contract_descriptor.get("file") != "geometry_time_contract.json":
        raise _Blocked("COMPARISON_GEOMETRY_INVALID", f"{name} completion inventory has no geometry/time contract")
    contract_expected = _digest(contract_descriptor.get("sha256"), f"{name}.completed_product.geometry_time_contract.sha256")
    bound_hashes = {"job_record_sha256": record_hash, "job_result_sha256": job_result_hash,
        "pipeline_receipt_sha256": completion["pipeline_receipt_sha256"], "data_sha256": data_expected,
        "receipt_sha256": receipt_expected, "geometry_time_contract_sha256": contract_expected}
    for field, actual in bound_hashes.items():
        declared = _digest(descriptor.get(field), f"{name}.{field}")
        if declared != actual:
            raise _Blocked("COMPARISON_HASH_MISMATCH", f"{name} request {field} disagrees with its completed job")
    data_actual, _, data_signature = _hash_file(data_path, maximum=MAX_PRODUCT_BYTES)
    if data_actual != data_expected:
        raise _Blocked("COMPARISON_HASH_MISMATCH", f"{name} final PS product hash changed",
                       details={"expected_sha256": data_expected, "observed_sha256": data_actual})
    receipt, receipt_hash, _ = _read_bounded_json(receipt_path, maximum=MAX_REQUEST_BYTES)
    if receipt_hash != receipt_expected:
        raise _Blocked("COMPARISON_HASH_MISMATCH", f"{name} engine receipt changed after completion inventory")
    artifact = receipt.get("artifacts", {}).get("result_h5", {}) if isinstance(receipt.get("artifacts"), dict) else {}
    if (receipt.get("status") != "COMPLETED" or artifact.get("filename") != "result.h5"
            or artifact.get("sha256") != data_actual):
        raise _Blocked("COMPARISON_RECEIPT_MISMATCH", f"{name} PS engine receipt does not bind the final HDF5")
    contract, contract_hash, _ = _read_bounded_json(contract_path, maximum=65536)
    if contract_hash != contract_expected:
        raise _Blocked("COMPARISON_HASH_MISMATCH", f"{name} geometry/time contract hash changed",
                       details={"expected_sha256": contract_expected, "observed_sha256": contract_hash})
    if (contract.get("schema_version") != "insar-geometry-time-contract/1"
            or not isinstance(contract.get("grid_id"), str) or not _SHA.fullmatch(contract["grid_id"])
            or not isinstance(contract.get("grid"), dict)):
        raise _Blocked("COMPARISON_GEOMETRY_INVALID", f"{name} geometry/time contract is unsupported")
    assets = _check_geometry_assets(descriptor, contract, base)
    engine = descriptor.get("engine")
    if not isinstance(engine, dict):
        raise _Blocked("COMPARISON_ENGINE_INVALID", f"{name} engine identity is required")
    engine_identity = {"name": _text(engine.get("name"), f"{name}.engine.name"),
                       "version": _text(engine.get("version"), f"{name}.engine.version"),
                       "sha256": _digest(engine.get("sha256"), f"{name}.engine.sha256"),
                       "binding": "PRODUCT_METADATA"}
    # Reuse the final-product integrity verifier used by the desktop route.
    try:
        from .desktop import _verify_ps_product
        metadata = _verify_ps_product(product_directory, data_actual, receipt_name)
        from psinsar.io import read_result
        result = read_result(data_path)
    except Exception as exc:
        raise _Blocked("COMPARISON_PRODUCT_INVALID", f"{name} PS integrity verification failed: {exc}") from exc
    if metadata.get("engine_sha256") != engine_identity["sha256"]:
        raise _Blocked("COMPARISON_ENGINE_MISMATCH", f"{name} engine hash disagrees with the product metadata")
    if result.metadata.get("engine_sha256") != engine_identity["sha256"]:
        raise _Blocked("COMPARISON_ENGINE_MISMATCH", f"{name} engine hash changed while reading the result")
    embedded = result.metadata.get("geometry_time_contract")
    if isinstance(embedded, dict) and (embedded.get("grid_id") != contract.get("grid_id")
            or embedded.get("grid") != contract.get("grid") or embedded.get("time") != contract.get("time")):
        raise _Blocked("COMPARISON_CONTRACT_MISMATCH", f"{name} HDF5 and sidecar grid/time contracts differ")
    data_after, _, signature_after = _hash_file(data_path, maximum=MAX_PRODUCT_BYTES)
    if data_signature != signature_after or data_after != data_expected:
        raise _Blocked("COMPARISON_INPUT_CHANGED", f"{name} final product changed while it was read")
    record_after, _, _ = _hash_file(record_path, maximum=MAX_REQUEST_BYTES)
    result_after, _, _ = _hash_file(result_path, maximum=MAX_REQUEST_BYTES)
    pipeline_after, _, _ = _hash_file(output_directory / "job.json", maximum=MAX_REQUEST_BYTES)
    if (record_after != record_hash or result_after != job_result_hash
            or pipeline_after != completion["pipeline_receipt_sha256"]):
        raise _Blocked("COMPARISON_INPUT_CHANGED", f"{name} completion inventory changed during comparison")
    source_hash = result.metadata.get("input_sha256")
    if not isinstance(source_hash, str) or not _SHA.fullmatch(source_hash):
        raise _Blocked("COMPARISON_SOURCE_IDENTITY_MISSING", f"{name} result has no exact source input hash")
    identity = {"job_id": job_id, "parent_job_kind": record["kind"],
                "product_directory": product_directory.name, "product_index": product_index,
                "job_record_sha256": record_hash, "job_result_sha256": job_result_hash,
                "pipeline_receipt_sha256": completion["pipeline_receipt_sha256"], "kind": "ps",
                "data_sha256": data_actual, "receipt_sha256": receipt_hash,
                "geometry_time_contract_sha256": contract_hash, "geometry_assets": assets,
                "source_sha256": source_hash, "created_utc": _utc_instant(record.get("created_utc"),
                    f"{name}.job.created_utc")[1], "engine": engine_identity,
                "validation_protocol_sha256": validation_protocol.get("protocol_sha256") if validation_protocol else None}
    return {"identity": identity, "contract": contract, "result": result,
        "validation_protocol": validation_protocol, "root": product_directory}


def _load_independent_ps_reference(descriptor: dict, base: Path) -> dict:
    """Verify an independent canonical PS result through its explicit receipt."""
    reference_id = _text(descriptor.get("reference_id"), "reference.reference_id")
    product_directory = _path(descriptor.get("product_directory"), base,
                              "reference.product_directory", directory=True)
    data_path = product_directory / "result.h5"
    receipt_path = product_directory / "reference_receipt.json"
    contract_path = product_directory / "geometry_time_contract.json"
    data_expected = _digest(descriptor.get("data_sha256"), "reference.data_sha256")
    receipt_expected = _digest(descriptor.get("receipt_sha256"), "reference.receipt_sha256")
    contract_expected = _digest(descriptor.get("geometry_time_contract_sha256"),
                                "reference.geometry_time_contract_sha256")
    data_actual, _, data_signature = _hash_file(data_path, maximum=MAX_PRODUCT_BYTES)
    if data_actual != data_expected:
        raise _Blocked("COMPARISON_HASH_MISMATCH", "independent reference result hash changed")
    receipt, receipt_hash, _ = _read_bounded_json(receipt_path, maximum=MAX_REQUEST_BYTES)
    if receipt_hash != receipt_expected:
        raise _Blocked("COMPARISON_HASH_MISMATCH", "independent reference receipt hash changed")
    contract, contract_hash, _ = _read_bounded_json(contract_path, maximum=65536)
    if contract_hash != contract_expected:
        raise _Blocked("COMPARISON_HASH_MISMATCH", "independent reference geometry/time contract hash changed")
    if (receipt.get("schema_version") != "insar-independent-ps-reference/1"
            or receipt.get("reference_id") != reference_id
            or receipt.get("result_h5_sha256") != data_actual
            or receipt.get("geometry_time_contract_sha256") != contract_hash):
        raise _Blocked("COMPARISON_RECEIPT_MISMATCH", "independent reference receipt does not bind its result and contract")
    if (contract.get("schema_version") != "insar-geometry-time-contract/1"
            or not isinstance(contract.get("grid_id"), str) or not _SHA.fullmatch(contract["grid_id"])
            or not isinstance(contract.get("grid"), dict)):
        raise _Blocked("COMPARISON_GEOMETRY_INVALID", "independent reference geometry/time contract is unsupported")
    assets = _check_geometry_assets(descriptor, contract, base)
    declared_asset_hashes = sorted(item["sha256"] for item in assets)
    receipt_asset_hashes = receipt.get("geometry_asset_sha256")
    if receipt_asset_hashes != declared_asset_hashes:
        raise _Blocked("COMPARISON_RECEIPT_MISMATCH", "independent reference receipt does not bind all geometry assets")
    engine = descriptor.get("engine")
    if not isinstance(engine, dict):
        raise _Blocked("COMPARISON_ENGINE_INVALID", "independent reference engine identity is required")
    expected_engine = {"name": _text(engine.get("name"), "reference.engine.name"),
                       "version": _text(engine.get("version"), "reference.engine.version"),
                       "sha256": _digest(engine.get("sha256"), "reference.engine.sha256")}
    if receipt.get("engine") != expected_engine:
        raise _Blocked("COMPARISON_RECEIPT_MISMATCH", "independent reference receipt engine identity differs")
    engine_identity = {**expected_engine, "binding": "INDEPENDENT_REFERENCE_RECEIPT"}
    try:
        from psinsar.io import read_result
        result = read_result(data_path)
    except Exception as exc:
        raise _Blocked("COMPARISON_PRODUCT_INVALID", f"independent PS reference failed result validation: {exc}") from exc
    metadata = result.metadata
    if metadata.get("engine_sha256") != engine_identity["sha256"]:
        raise _Blocked("COMPARISON_ENGINE_MISMATCH", "independent reference engine hash disagrees with its result")
    source_hash = metadata.get("source_input_sha256")
    if not isinstance(source_hash, str) or not _SHA.fullmatch(source_hash) or receipt.get("source_input_sha256") != source_hash:
        raise _Blocked("COMPARISON_SOURCE_IDENTITY_MISSING", "independent reference receipt does not bind its source input hash")
    validation_source = metadata.get("validation_source")
    upstream_repository = metadata.get("upstream_repository")
    upstream_commit = metadata.get("upstream_commit")
    if (validation_source not in {"StaMPS", "independent_control"}
            or receipt.get("validation_source") != validation_source
            or not isinstance(upstream_repository, str) or not upstream_repository.strip()
            or receipt.get("upstream_repository") != upstream_repository
            or not isinstance(upstream_commit, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", upstream_commit)
            or receipt.get("upstream_commit") != upstream_commit):
        raise _Blocked("COMPARISON_PROVENANCE_MISMATCH", "independent reference provenance is missing or not receipt-bound")
    embedded = metadata.get("geometry_time_contract")
    if isinstance(embedded, dict) and (embedded.get("grid_id") != contract.get("grid_id")
            or embedded.get("grid") != contract.get("grid") or embedded.get("time") != contract.get("time")):
        raise _Blocked("COMPARISON_CONTRACT_MISMATCH", "independent reference HDF5 and sidecar grid/time contracts differ")
    data_after, _, signature_after = _hash_file(data_path, maximum=MAX_PRODUCT_BYTES)
    if data_signature != signature_after or data_after != data_expected:
        raise _Blocked("COMPARISON_INPUT_CHANGED", "independent reference result changed while it was read")
    identity = {"reference_id": reference_id, "product_directory": product_directory.name,
        "kind": "independent_ps_reference", "data_sha256": data_actual,
        "receipt_sha256": receipt_hash, "geometry_time_contract_sha256": contract_hash,
        "geometry_assets": assets, "source_sha256": source_hash,
        "validation_source": validation_source, "upstream_repository": upstream_repository,
        "upstream_commit": upstream_commit.lower(), "engine": engine_identity}
    return {"identity": identity, "contract": contract, "result": result, "root": product_directory}


def _load_sbas_job_product(descriptor: Any, name: str, base: Path) -> dict:
    """Verify one completed native SBAS product and its exact engine/grid identity."""
    if not isinstance(descriptor, dict) or descriptor.get("source_kind", "insar_monitor_job") != "insar_monitor_job":
        raise _Blocked("COMPARISON_PRODUCT_INVALID", f"{name} SBAS product must be a completed local job")
    job_id = _text(descriptor.get("job_id"), f"{name}.job_id")
    job_directory = _path(descriptor.get("job_directory"), base,
                          f"{name}.job_directory", directory=True)
    product_index = descriptor.get("product_index")
    if isinstance(product_index, bool) or not isinstance(product_index, int) or not 0 <= product_index < 16:
        raise _Blocked("COMPARISON_PRODUCT_INVALID", f"{name}.product_index is outside its bounded range")
    record_path, result_path = job_directory / "job.json", job_directory / "result.json"
    record, record_hash, _ = _read_bounded_json(record_path, maximum=MAX_REQUEST_BYTES)
    job_result, result_hash, _ = _read_bounded_json(result_path, maximum=MAX_REQUEST_BYTES)
    if (record.get("id") != job_id or record.get("kind") not in {"sbas", "safe_sbas", "scene_sbas"}
            or record.get("state") != "COMPLETED"):
        raise _Blocked("COMPARISON_JOB_INVALID", f"{name} job record is not the declared completed SBAS job")
    try:
        from .desktop_jobs import _completion_inventory
        completion = _completion_inventory(job_directory, record, job_result)
    except Exception as exc:
        raise _Blocked("COMPARISON_COMPLETION_INVALID", f"{name} completed SBAS inventory failed verification: {exc}") from exc
    validation_protocol = _job_validation_protocol(job_directory, record, job_result, descriptor, name)
    products = job_result.get("products", [])
    if not isinstance(products, list) or not 0 <= product_index < len(products):
        raise _Blocked("COMPARISON_PRODUCT_INVALID", f"{name} job has no product at the requested index")
    item, inventory = products[product_index], completion["products"][product_index]
    if (item.get("kind") != "sbas" or inventory.get("kind") != "sbas"
            or descriptor.get("parent_job_kind", record["kind"]) != record["kind"]
            or descriptor.get("product_kind", "sbas") != "sbas"):
        raise _Blocked("COMPARISON_PROFILE_UNSUPPORTED", f"{name} requested product is not a verified final SBAS product")
    # Queue records derive this path from their owned job directory at read
    # time; older persisted records do not duplicate it into job.json.
    output_directory = _path(record.get("output_directory", str(job_directory / "output")), base,
                             f"{name}.output_directory", directory=True)
    product_directory = _path(item.get("directory"), output_directory,
                              f"{name}.product_directory", directory=True)
    if not product_directory.is_relative_to(output_directory):
        raise _Blocked("COMPARISON_PATH_UNSAFE", f"{name} SBAS product escapes its completed job output")
    data_name, receipt_name = inventory.get("data"), inventory.get("receipt")
    if data_name != "native_sbas.h5" or receipt_name != "run.json":
        raise _Blocked("COMPARISON_PRODUCT_INVALID", f"{name} SBAS completion inventory names unsupported files")
    data_path, receipt_path = product_directory / data_name, product_directory / receipt_name
    contract_path = product_directory / "geometry_time_contract.json"
    data_expected = _digest(inventory.get("data_sha256"), f"{name}.completed_product.data_sha256")
    receipt_expected = _digest(inventory.get("receipt_sha256"), f"{name}.completed_product.receipt_sha256")
    contract_descriptor = inventory.get("geometry_time_contract")
    if not isinstance(contract_descriptor, dict) or contract_descriptor.get("file") != "geometry_time_contract.json":
        raise _Blocked("COMPARISON_GEOMETRY_INVALID", f"{name} SBAS completion inventory has no geometry/time contract")
    contract_expected = _digest(contract_descriptor.get("sha256"), f"{name}.geometry_time_contract.sha256")
    bound_hashes = {"job_record_sha256": record_hash, "job_result_sha256": result_hash,
        "pipeline_receipt_sha256": completion["pipeline_receipt_sha256"], "data_sha256": data_expected,
        "receipt_sha256": receipt_expected, "geometry_time_contract_sha256": contract_expected}
    for field, actual in bound_hashes.items():
        if _digest(descriptor.get(field), f"{name}.{field}") != actual:
            raise _Blocked("COMPARISON_HASH_MISMATCH", f"{name} request {field} disagrees with its completed SBAS job")
    data_actual, _, data_signature = _hash_file(data_path, maximum=MAX_PRODUCT_BYTES)
    if data_actual != data_expected:
        raise _Blocked("COMPARISON_HASH_MISMATCH", f"{name} final SBAS product hash changed")
    receipt, receipt_hash, _ = _read_bounded_json(receipt_path, maximum=2 * 1024**2)
    if receipt_hash != receipt_expected:
        raise _Blocked("COMPARISON_HASH_MISMATCH", f"{name} SBAS engine receipt changed after job completion")
    contract, contract_hash, _ = _read_bounded_json(contract_path, maximum=65536)
    if contract_hash != contract_expected:
        raise _Blocked("COMPARISON_HASH_MISMATCH", f"{name} SBAS geometry/time contract changed")
    try:
        from .processing.native_sbas_workflow import verify_native_sbas_output, _valid_engine_fingerprint
        verified = verify_native_sbas_output(product_directory)
    except Exception as exc:
        raise _Blocked("COMPARISON_PRODUCT_INVALID", f"{name} SBAS output verification failed: {exc}") from exc
    if verified.get("run") != receipt:
        raise _Blocked("COMPARISON_RECEIPT_MISMATCH", f"{name} SBAS receipt changed while it was verified")
    receipt_contract = receipt.get("geometry_time_contract")
    if (contract.get("schema_version") != "insar-geometry-time-contract/1"
            or not isinstance(contract.get("grid_id"), str) or not _SHA.fullmatch(contract["grid_id"])
            or not isinstance(contract.get("grid"), dict)
            or not isinstance(receipt_contract, dict)
            or _geometry_contract_without_local_paths(receipt_contract)
                != _geometry_contract_without_local_paths(contract)):
        raise _Blocked("COMPARISON_GEOMETRY_INVALID", f"{name} SBAS product and sidecar contract disagree")
    assets = _check_geometry_assets(descriptor, contract, base)
    engine = receipt.get("engine")
    if (not isinstance(engine, dict) or not isinstance(engine.get("id"), str)
            or not isinstance(engine.get("version"), str) or not _valid_engine_fingerprint(engine)):
        raise _Blocked("COMPARISON_ENGINE_NOT_VERIFIED", f"{name} SBAS receipt has no verified engine source fingerprint")
    declared_engine = descriptor.get("engine")
    if not isinstance(declared_engine, dict):
        raise _Blocked("COMPARISON_ENGINE_INVALID", f"{name} request must pin its SBAS engine identity")
    engine_identity = {"name": _text(declared_engine.get("name"), f"{name}.engine.name"),
        "version": _text(declared_engine.get("version"), f"{name}.engine.version"),
        "sha256": _digest(declared_engine.get("sha256"), f"{name}.engine.sha256"),
        "binding": "PRODUCT_RECEIPT"}
    if (engine_identity["name"] != engine["id"] or engine_identity["version"] != engine["version"]
            or engine_identity["sha256"] != engine["sha256"]):
        raise _Blocked("COMPARISON_ENGINE_MISMATCH", f"{name} engine identity disagrees with the product receipt")
    try:
        import h5py
        with h5py.File(data_path, "r") as handle:
            embedded = handle.attrs.get("NATIVE_GEOMETRY_TIME_CONTRACT_JSON")
            if isinstance(embedded, bytes):
                embedded = embedded.decode("utf-8")
            if (embedded is None or _geometry_contract_without_local_paths(json.loads(str(embedded)))
                    != _geometry_contract_without_local_paths(contract)):
                raise ValueError("embedded geometry/time contract differs")
    except Exception as exc:
        raise _Blocked("COMPARISON_CONTRACT_MISMATCH", f"{name} SBAS HDF5 does not bind its geometry/time contract") from exc
    data_after, _, signature_after = _hash_file(data_path, maximum=MAX_PRODUCT_BYTES)
    record_after, _, _ = _hash_file(record_path, maximum=MAX_REQUEST_BYTES)
    result_after, _, _ = _hash_file(result_path, maximum=MAX_REQUEST_BYTES)
    pipeline_after, _, _ = _hash_file(output_directory / "job.json", maximum=MAX_REQUEST_BYTES)
    if (data_after != data_expected or data_signature != signature_after or record_after != record_hash
            or result_after != result_hash or pipeline_after != completion["pipeline_receipt_sha256"]):
        raise _Blocked("COMPARISON_INPUT_CHANGED", f"{name} SBAS product identity changed while being read")
    source_hash = receipt.get("input", {}).get("sha256") if isinstance(receipt.get("input"), dict) else None
    if not isinstance(source_hash, str) or not _SHA.fullmatch(source_hash):
        raise _Blocked("COMPARISON_SOURCE_IDENTITY_MISSING", f"{name} SBAS receipt has no exact source input hash")
    identity = {"job_id": job_id, "parent_job_kind": record["kind"], "product_directory": product_directory.name,
        "product_index": product_index, "kind": "sbas", **bound_hashes,
        "geometry_assets": assets, "source_sha256": source_hash,
        "created_utc": _utc_instant(record.get("created_utc"), f"{name}.job.created_utc")[1],
        "engine": engine_identity,
        "validation_protocol_sha256": validation_protocol.get("protocol_sha256") if validation_protocol else None}
    return {"identity": identity, "contract": contract, "run": receipt,
        "validation_protocol": validation_protocol, "data_path": data_path,
        "receipt_path": receipt_path, "contract_path": contract_path,
        "job_record_path": record_path, "job_result_path": result_path,
        "pipeline_receipt_path": output_directory / "job.json", "descriptor": descriptor,
        "root": product_directory}


def _sbas_contract_time(product: dict, name: str) -> tuple[list[str], list[str]]:
    time_contract = product["contract"].get("time")
    if not isinstance(time_contract, dict) or time_contract.get("axis_time_basis") != "UTC_INSTANT":
        raise _Blocked("COMPARISON_EXACT_TIME_REQUIRED", f"{name} SBAS product must declare exact UTC acquisition instants")
    labels, instants = time_contract.get("date_labels"), time_contract.get("acquisition_instants_utc")
    if not isinstance(labels, list) or not labels or not isinstance(instants, list) or len(labels) != len(instants):
        raise _Blocked("COMPARISON_TIME_INVALID", f"{name} SBAS exact-time axis is incomplete")
    normalized_labels = [_date_label(value, f"{name}.date_labels") for value in labels]
    normalized_instants = [_utc_instant(value, f"{name}.acquisition_instants_utc")[1] for value in instants]
    run = product["run"]
    run_dates = run.get("dates")
    if (run.get("time_basis") != "UTC_INSTANT" or not isinstance(run_dates, list)
            or [_date_label(value, f"{name}.run.dates") for value in run_dates] != normalized_labels
            or [_utc_instant(value, f"{name}.run.dates")[1] for value in run_dates] != normalized_instants):
        raise _Blocked("COMPARISON_TIME_MISMATCH", f"{name} SBAS receipt and contract exact UTC axes differ")
    if (normalized_labels != sorted(normalized_labels) or normalized_instants != sorted(normalized_instants)
            or len(set(normalized_labels)) != len(normalized_labels)
            or len(set(normalized_instants)) != len(normalized_instants)):
        raise _Blocked("COMPARISON_TIME_INVALID", f"{name} SBAS time axis is not strictly chronological")
    return normalized_labels, normalized_instants


def _contract_time(product: dict, name: str) -> tuple[list[str], list[str]]:
    contract = product["contract"]
    time_contract = contract.get("time")
    if not isinstance(time_contract, dict) or time_contract.get("axis_time_basis") != "UTC_INSTANT":
        raise _Blocked("COMPARISON_EXACT_TIME_REQUIRED", f"{name} must declare exact UTC acquisition instants")
    labels = time_contract.get("date_labels")
    instants = time_contract.get("acquisition_instants_utc")
    if not isinstance(labels, list) or not labels or not isinstance(instants, list) or len(labels) != len(instants):
        raise _Blocked("COMPARISON_TIME_INVALID", f"{name} exact time axis is incomplete")
    normalized_labels = [_date_label(value, f"{name}.date_labels") for value in labels]
    normalized_instants = [_utc_instant(value, f"{name}.acquisition_instants_utc")[1] for value in instants]
    if len(set(normalized_labels)) != len(normalized_labels) or len(set(normalized_instants)) != len(normalized_instants):
        raise _Blocked("COMPARISON_TIME_INVALID", f"{name} time axis contains duplicate epochs")
    if normalized_labels != sorted(normalized_labels) or normalized_instants != sorted(normalized_instants):
        raise _Blocked("COMPARISON_TIME_INVALID", f"{name} time axis must be strictly chronological")
    result_dates = [str(value) for value in product["result"].arrays["dates"]]
    if result_dates != normalized_labels:
        raise _Blocked("COMPARISON_TIME_MISMATCH", f"{name} exact time contract disagrees with the product date axis")
    return normalized_labels, normalized_instants


def _signed_id(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise _Blocked("COMPARISON_PLAN_INVALID", f"{name} must be a signed 64-bit decimal ID")
    if isinstance(value, int):
        result = value
    elif isinstance(value, str) and _INT64.fullmatch(value):
        result = int(value)
        if str(result) != value:
            raise _Blocked("COMPARISON_PLAN_INVALID", f"{name} is not a canonical decimal ID")
    else:
        raise _Blocked("COMPARISON_PLAN_INVALID", f"{name} must be a signed 64-bit decimal ID")
    if not -(2**63) <= result < 2**63:
        raise _Blocked("COMPARISON_PLAN_INVALID", f"{name} is outside signed 64-bit range")
    return result


def _numeric_policy(policy: Any) -> dict:
    if not isinstance(policy, dict) or policy.get("schema_version") != "insar-numerical-policy/1":
        raise _Blocked("COMPARISON_POLICY_INVALID", "a frozen insar-numerical-policy/1 is required")
    result = {"schema_version": policy["schema_version"]}
    for key in ("velocity_tolerance_mm_year", "displacement_tolerance_mm"):
        value = policy.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise _Blocked("COMPARISON_POLICY_INVALID", f"{key} must be finite and nonnegative")
        result[key] = float(value)
    minimum = policy.get("min_common_points")
    if isinstance(minimum, bool) or not isinstance(minimum, int) or not 2 <= minimum <= MAX_SELECTED_POINTS:
        raise _Blocked("COMPARISON_POLICY_INVALID", "min_common_points is outside its bounded integer range")
    result["min_common_points"] = minimum
    result["frozen_at_utc"] = _utc_instant(policy.get("frozen_at_utc"), "policy.frozen_at_utc")[1]
    return result


def _run_ps_profile(request: dict, base: Path) -> dict:
    plan = request.get("plan")
    if not isinstance(plan, dict) or plan.get("schema_version") != "insar-observation-plan/1":
        raise _Blocked("COMPARISON_PLAN_INVALID", "an insar-observation-plan/1 is required")
    plan_id = _text(plan.get("plan_id"), "plan.plan_id")
    point_ids = plan.get("point_ids")
    if not isinstance(point_ids, list) or not 2 <= len(point_ids) <= MAX_SELECTED_POINTS:
        raise _Blocked("COMPARISON_PLAN_INVALID", "plan.point_ids must contain 2..100000 selected points")
    point_ids = [_signed_id(value, "plan.point_ids entry") for value in point_ids]
    if len(set(point_ids)) != len(point_ids):
        raise _Blocked("COMPARISON_PLAN_INVALID", "plan.point_ids contains duplicates")
    anchor = _signed_id(plan.get("reference_point_id"), "plan.reference_point_id")
    if anchor not in point_ids:
        raise _Blocked("COMPARISON_PLAN_INVALID", "the datum anchor must be in the frozen point selection")
    reference_date = plan.get("reference_date")
    if not isinstance(reference_date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", reference_date):
        raise _Blocked("COMPARISON_PLAN_INVALID", "plan.reference_date must be YYYY-MM-DD")
    try:
        reference_date = date.fromisoformat(reference_date).isoformat()
    except ValueError as exc:
        raise _Blocked("COMPARISON_PLAN_INVALID", "plan.reference_date is invalid") from exc
    policy = _numeric_policy(request.get("policy"))
    candidate = _load_ps_product(request.get("candidate"), "candidate", base)
    validation_protocol = candidate.get("validation_protocol")
    if validation_protocol is not None:
        # Browser JSON.stringify serializes integral floats (for example 1.0) as
        # integers. Compare policies in the same validated numeric form on both sides.
        protocol_policy = _numeric_policy(validation_protocol["policy"])
        if (_canonical(protocol_policy) != _canonical(policy)
                or _canonical(validation_protocol["plan"]) != _canonical(plan)):
            raise _Blocked("COMPARISON_PROTOCOL_MISMATCH", "comparison policy/plan differ from the immutable candidate protocol")
    reference = _load_ps_product(request.get("reference"), "reference", base)
    frozen_at = _utc_instant(policy["frozen_at_utc"], "policy.frozen_at_utc")[0]
    candidate_created = _utc_instant(candidate["identity"]["created_utc"], "candidate.job.created_utc")[0]
    if frozen_at > candidate_created:
        raise _Blocked("COMPARISON_POLICY_NOT_PREREGISTERED",
                       "comparison thresholds must be frozen before candidate job submission")
    if candidate["root"] == reference["root"]:
        raise _Blocked("COMPARISON_PRODUCT_INVALID", "candidate and reference must be distinct products")
    contract_a, contract_b = candidate["contract"], reference["contract"]
    if (contract_a.get("grid_id") != contract_b.get("grid_id")
            or contract_a.get("grid") != contract_b.get("grid")):
        raise _Blocked("COMPARISON_GRID_MISMATCH", "candidate and reference must use the exact same declared grid")
    units_a, units_b = contract_a.get("units"), contract_b.get("units")
    if (not isinstance(units_a, dict) or not isinstance(units_b, dict)
            or units_a.get("displacement") != "mm" or units_b.get("displacement") != "mm"
            or units_a.get("velocity") != "mm/year" or units_b.get("velocity") != "mm/year"):
        raise _Blocked("COMPARISON_UNITS_MISMATCH", "PS final products must both declare mm and mm/year")
    sign_a = contract_a.get("los", {}).get("positive") if isinstance(contract_a.get("los"), dict) else None
    sign_b = contract_b.get("los", {}).get("positive") if isinstance(contract_b.get("los"), dict) else None
    aliases = {"toward_satellite": "towards_satellite", "towards_satellite": "towards_satellite",
               "away_from_satellite": "away_from_satellite"}
    if aliases.get(sign_a) is None or aliases.get(sign_a) != aliases.get(sign_b):
        raise _Blocked("COMPARISON_SIGN_MISMATCH", "candidate and reference LOS signs must match explicitly")
    mask_a, mask_b = contract_a.get("mask_semantics"), contract_b.get("mask_semantics")
    datum_a = mask_a.get("component_datum") if isinstance(mask_a, dict) else None
    datum_b = mask_b.get("component_datum") if isinstance(mask_b, dict) else None
    if not isinstance(datum_a, str) or not datum_a or datum_a != datum_b:
        raise _Blocked("COMPARISON_COMPONENT_DATUM_MISMATCH", "component datum semantics must match exactly")
    labels_a, instants_a = _contract_time(candidate, "candidate")
    labels_b, instants_b = _contract_time(reference, "reference")
    if labels_a != labels_b or instants_a != instants_b:
        raise _Blocked("COMPARISON_TIME_MISMATCH", "candidate and reference UTC instants must match exactly")
    if reference_date not in labels_a:
        raise _Blocked("COMPARISON_PLAN_INVALID", "plan.reference_date is absent from the exact product time axis")
    references = []
    for product, name in ((candidate, "candidate"), (reference, "reference")):
        spatial_reference = product["contract"].get("spatial_reference")
        if not isinstance(spatial_reference, dict):
            raise _Blocked("COMPARISON_REFERENCE_INVALID", f"{name} spatial reference is not declared")
        reference_id = _signed_id(spatial_reference.get("point_id"), f"{name}.spatial_reference.point_id")
        reference_epoch = spatial_reference.get("epoch_index")
        if reference_epoch is None:
            reference_epoch_label = spatial_reference.get("epoch_date", spatial_reference.get("epoch"))
            reference_epoch_label = _date_label(reference_epoch_label, f"{name}.spatial_reference.epoch")
            if reference_epoch_label not in labels_a:
                raise _Blocked("COMPARISON_REFERENCE_INVALID", f"{name} spatial-reference epoch is absent from the time axis")
        elif (isinstance(reference_epoch, bool) or not isinstance(reference_epoch, int)
              or not 0 <= reference_epoch < len(labels_a)):
            raise _Blocked("COMPARISON_REFERENCE_INVALID", f"{name} spatial-reference epoch index is invalid")
        else:
            reference_epoch_label = labels_a[reference_epoch]
            declared_epoch = spatial_reference.get("epoch_date", spatial_reference.get("epoch"))
            if declared_epoch is not None and _date_label(declared_epoch, f"{name}.spatial_reference.epoch") != reference_epoch_label:
                raise _Blocked("COMPARISON_REFERENCE_INVALID", f"{name} spatial-reference epoch label disagrees with its index")
        references.append({"point_id": str(reference_id), "epoch": reference_epoch_label,
                           "physically_stable": spatial_reference.get("physically_stable", "NOT_ESTABLISHED")})
    import numpy as np
    from psinsar.io import Result
    arrays_by_product = []
    for product, name in ((candidate, "candidate"), (reference, "reference")):
        result = product["result"]
        ids = np.asarray(result.arrays["point_ids"], dtype=np.int64)
        lookup = {int(value): index for index, value in enumerate(ids)}
        missing = [value for value in point_ids if value not in lookup]
        if missing:
            raise _Blocked("COMPARISON_SUPPORT_MISMATCH", f"{name} is missing frozen point support",
                           details={"missing_point_ids": [str(value) for value in missing]})
        indices = np.asarray([lookup[value] for value in point_ids], dtype=np.int64)
        arrays_by_product.append((result, indices))
    ca, ci = arrays_by_product[0]
    rb, ri = arrays_by_product[1]
    coords_a = np.asarray(ca.arrays["xy_m"])[ci]
    coords_b = np.asarray(rb.arrays["xy_m"])[ri]
    if not np.array_equal(coords_a, coords_b):
        raise _Blocked("COMPARISON_SUPPORT_MISMATCH", "selected point IDs do not resolve to identical metric coordinates")
    if ("lonlat_deg" in ca.arrays) != ("lonlat_deg" in rb.arrays):
        raise _Blocked("COMPARISON_SUPPORT_MISMATCH", "candidate and reference geographic coordinate support differs")
    if "lonlat_deg" in ca.arrays and not np.array_equal(np.asarray(ca.arrays["lonlat_deg"])[ci], np.asarray(rb.arrays["lonlat_deg"])[ri]):
        raise _Blocked("COMPARISON_SUPPORT_MISMATCH", "selected point geographic coordinates differ")
    required_arrays = ("point_ids", "dates", "displacement_mm", "velocity_mm_year", "component_labels", "fit_ok")
    def selected_result(result, indices):
        return Result(arrays={key: (np.asarray(result.arrays[key])[indices] if key != "dates" else result.arrays[key])
                              for key in required_arrays}, metadata=dict(result.metadata))
    candidate_result, reference_result = selected_result(ca, ci), selected_result(rb, ri)
    from psinsar.validation import compare_results
    try:
        comparison = compare_results(candidate_result, reference_result,
            reference_point_id=anchor, reference_date=reference_date,
            velocity_tolerance_mm_year=policy["velocity_tolerance_mm_year"],
            displacement_tolerance_mm=policy["displacement_tolerance_mm"],
            min_common_points=policy["min_common_points"], require_provenance=True)
    except ValueError as exc:
        message = str(exc)
        if "provenance" in message.lower():
            code = "COMPARISON_PROVENANCE_MISMATCH"
        elif "los sign" in message.lower():
            code = "COMPARISON_SIGN_MISMATCH"
        elif "reference_point_id" in message or "anchor" in message.lower():
            code = "COMPARISON_REFERENCE_INVALID"
        elif "date" in message.lower() or "acquisition" in message.lower():
            code = "COMPARISON_TIME_MISMATCH"
        else:
            code = "COMPARISON_REFERENCE_INCOMPATIBLE"
        raise _Blocked(code, message) from exc
    report = {"profile": "PS_PRODUCT_NUMERICAL/1", "decision": comparison["status"],
        "candidate": candidate["identity"], "reference": reference["identity"],
        "policy": {"sha256": validation_protocol["policy_sha256"] if validation_protocol else hashlib.sha256(_canonical(policy)).hexdigest(),
                   "value": policy},
        "validation_protocol": _protocol_report_summary(validation_protocol),
        "plan": {"plan_id": plan_id,
                 "sha256": validation_protocol["plan_sha256"] if validation_protocol else hashlib.sha256(_canonical(plan)).hexdigest(),
                 "normalized_sha256": hashlib.sha256(_canonical({**plan, "point_ids": [str(v) for v in point_ids],
                    "reference_point_id": str(anchor), "reference_date": reference_date})).hexdigest(),
                 "reference_point_id": str(anchor), "reference_date": reference_date,
                 "point_ids": [str(value) for value in point_ids], "date_labels": labels_a,
                 "acquisition_instants_utc": instants_a},
        "engine_hashes": {"candidate": candidate["identity"]["engine"]["sha256"],
                          "reference": reference["identity"]["engine"]["sha256"]},
        "support": comparison["support"], "metrics": {"velocity_mm_year": comparison["velocity_mm_year"],
            "displacement_mm": comparison["displacement_mm"]},
        "provenance": comparison["provenance"],
        "exclusions": {key: comparison["scope"].get(key) for key in
            ("candidate_only_point_count", "reference_only_point_count", "common_points_outside_scope",
             "component_membership_mismatch_point_ids")},
        "scope": comparison["scope"], "checks": comparison["checks"],
        "product_references": {"candidate": references[0], "reference": references[1],
                               "comparison_anchor_point_id": str(anchor),
                               "comparison_reference_epoch": reference_date,
                               "datum_operation": "explicit common spatial anchor and temporal epoch rebasing"},
        "tolerances": comparison["tolerances"], "warnings": comparison["warnings"],
        "limitations": ["Numerical agreement is not scientific validation or product promotion.",
            "Engine identity is hash-bound to product metadata; independent attestation remains outside this report.",
            "Source input hashes come from the completed result metadata; raw source bytes are not re-read during comparison.",
            "PS products are supported here. SBAS kernel benchmarks are not final geocoded product comparisons."]}
    return report



def _load_mintpy_sbas_reference(descriptor: Any, name: str, base: Path,
                                adapter_directory: Path) -> dict:
    """Verify MintPy HDF5 outputs and create a temporary comparison-only view."""
    required = {"source_kind", "schema_version", "reference_id", "product_directory",
        "timeseries_file", "timeseries_sha256", "velocity_file", "velocity_sha256",
        "mask_file", "mask_sha256", "receipt_file", "receipt_sha256",
        "geometry_time_contract_file", "geometry_time_contract_sha256", "geometry_assets",
        "source_input_sha256", "configuration_sha256", "spatial_reference", "engine"}
    if (not isinstance(descriptor, dict) or set(descriptor) != required
            or descriptor.get("source_kind") != "external_sbas_reference"
            or descriptor.get("schema_version") != "insar-mintpy-sbas-reference/1"):
        raise _Blocked("COMPARISON_PRODUCT_INVALID", f"{name} external SBAS descriptor schema is unsupported")
    reference_id = _text(descriptor.get("reference_id"), f"{name}.reference_id")
    product_directory = _path(descriptor.get("product_directory"), base,
        f"{name}.product_directory", directory=True)

    def product_file(filename_key, digest_key, default_name, maximum=MAX_PRODUCT_BYTES):
        filename = descriptor.get(filename_key)
        if (not isinstance(filename, str) or filename != default_name
                or Path(filename).name != filename or Path(filename).is_absolute()):
            raise _Blocked("COMPARISON_PRODUCT_INVALID", f"{name}.{filename_key} must be {default_name}")
        file_path = _path(filename, product_directory, f"{name}.{filename_key}")
        if file_path.parent != product_directory:
            raise _Blocked("COMPARISON_PATH_UNSAFE", f"{name}.{filename_key} must stay in its product directory")
        expected = _digest(descriptor.get(digest_key), f"{name}.{digest_key}")
        actual, _, signature = _hash_file(file_path, maximum=maximum)
        if actual != expected:
            raise _Blocked("COMPARISON_HASH_MISMATCH", f"{name}.{filename_key} hash changed")
        return file_path, actual, signature

    timeseries_path, timeseries_hash, timeseries_sig = product_file("timeseries_file", "timeseries_sha256", "timeseries.h5")
    velocity_path, velocity_hash, velocity_sig = product_file("velocity_file", "velocity_sha256", "velocity.h5")
    mask_path, mask_hash, mask_sig = product_file("mask_file", "mask_sha256", "maskTempCoh.h5")
    receipt_path, receipt_hash, receipt_sig = product_file("receipt_file", "receipt_sha256", "reference_receipt.json", 2 * 1024**2)
    contract_path, contract_hash, contract_sig = product_file("geometry_time_contract_file",
        "geometry_time_contract_sha256", "geometry_time_contract.json", 65536)
    receipt, actual_receipt_hash, _ = _read_bounded_json(receipt_path, maximum=2 * 1024**2)
    contract, actual_contract_hash, _ = _read_bounded_json(contract_path, maximum=65536)
    if receipt_hash != actual_receipt_hash or contract_hash != actual_contract_hash:
        raise _Blocked("COMPARISON_HASH_MISMATCH", f"{name} MintPy receipt or geometry contract changed")

    engine = descriptor.get("engine")
    engine_fields = {"name", "version", "repository", "commit", "artifact_path", "artifact_sha256"}
    if (not isinstance(engine, dict) or set(engine) != engine_fields
            or engine.get("name") != "MintPy"
            or engine.get("repository") != "https://github.com/insarlab/MintPy"
            or not isinstance(engine.get("commit"), str) or not re.fullmatch(r"[0-9a-f]{40}", engine["commit"])):
        raise _Blocked("COMPARISON_ENGINE_INVALID", f"{name} must identify a pinned MintPy release")
    engine_version = _text(engine.get("version"), f"{name}.engine.version")
    engine_path = _path(engine.get("artifact_path"), base, f"{name}.engine.artifact_path")
    engine_hash = _digest(engine.get("artifact_sha256"), f"{name}.engine.artifact_sha256")
    observed_engine_hash, _, engine_sig = _hash_file(engine_path, maximum=MAX_PRODUCT_BYTES)
    if observed_engine_hash != engine_hash:
        raise _Blocked("COMPARISON_ENGINE_MISMATCH", f"{name} MintPy source artifact hash changed")
    source_hash = _digest(descriptor.get("source_input_sha256"), f"{name}.source_input_sha256")
    config_hash = _digest(descriptor.get("configuration_sha256"), f"{name}.configuration_sha256")

    spatial = descriptor.get("spatial_reference")
    if (not isinstance(spatial, dict) or set(spatial) != {
            "pixel_row_column", "epoch_index", "epoch", "physically_stable"}
            or spatial.get("physically_stable") != "NOT_ESTABLISHED"):
        raise _Blocked("COMPARISON_REFERENCE_INVALID", f"{name} MintPy spatial reference is incomplete")
    pixel, epoch_index = spatial.get("pixel_row_column"), spatial.get("epoch_index")
    if (not isinstance(pixel, list) or len(pixel) != 2
            or any(isinstance(value, bool) or not isinstance(value, int) or value < 0 for value in pixel)
            or isinstance(epoch_index, bool) or not isinstance(epoch_index, int) or epoch_index < 0):
        raise _Blocked("COMPARISON_REFERENCE_INVALID", f"{name} MintPy reference pixel/epoch is invalid")
    epoch_label = _date_label(spatial.get("epoch"), f"{name}.spatial_reference.epoch")
    expected_engine_receipt = {"name": "MintPy", "version": engine_version,
        "repository": engine["repository"], "commit": engine["commit"], "artifact_sha256": engine_hash}
    if (receipt.get("schema_version") != "insar-mintpy-sbas-reference-receipt/1"
            or receipt.get("reference_id") != reference_id
            or receipt.get("source_input_sha256") != source_hash
            or receipt.get("configuration_sha256") != config_hash
            or receipt.get("timeseries_sha256") != timeseries_hash
            or receipt.get("velocity_sha256") != velocity_hash
            or receipt.get("mask_sha256") != mask_hash
            or receipt.get("geometry_time_contract_sha256") != contract_hash
            or receipt.get("spatial_reference") != spatial
            or receipt.get("engine") != expected_engine_receipt):
        raise _Blocked("COMPARISON_RECEIPT_MISMATCH", f"{name} MintPy receipt does not bind its files and run")

    if (contract.get("schema_version") != "insar-geometry-time-contract/1"
            or not isinstance(contract.get("grid_id"), str) or not _SHA.fullmatch(contract["grid_id"])
            or not isinstance(contract.get("grid"), dict)):
        raise _Blocked("COMPARISON_GEOMETRY_INVALID", f"{name} MintPy geometry/time contract is unsupported")
    time_contract, units = contract.get("time"), contract.get("units")
    output_contract, los = contract.get("output_contract"), contract.get("los")
    spatial_contract = contract.get("spatial_reference")
    if (not isinstance(time_contract, dict) or not isinstance(time_contract.get("date_labels"), list)
            or not isinstance(units, dict) or units.get("displacement") != "m" or units.get("velocity") != "m/year"
            or not isinstance(output_contract, dict) or output_contract.get("displacement_unit") != "m"
            or output_contract.get("velocity_unit") != "m/year"
            or not isinstance(los, dict) or los.get("positive") != "toward_satellite"
            or not isinstance(spatial_contract, dict)
            or spatial_contract.get("pixel_row_column") != pixel
            or spatial_contract.get("epoch_index") != epoch_index
            or _date_label(spatial_contract.get("epoch"), f"{name}.contract.reference.epoch") != epoch_label):
        raise _Blocked("COMPARISON_CONTRACT_MISMATCH", f"{name} MintPy output does not match units/sign/reference")
    assets = _check_geometry_assets(descriptor, contract, base)

    normalized_path = None
    normalized_identity = None

    def remove_owned_normalized_file():
        if normalized_path is None or normalized_identity is None:
            return
        try:
            current = normalized_path.lstat()
            if (not stat.S_ISLNK(current.st_mode)
                    and (current.st_dev, current.st_ino) == normalized_identity):
                normalized_path.unlink()
        except OSError:
            pass

    try:
        import h5py
        import numpy as np
        from .processing.native_sbas_workflow import STATUS_CODES

        with h5py.File(timeseries_path, "r") as ts_file, h5py.File(velocity_path, "r") as vel_file, h5py.File(mask_path, "r") as mask_file:
            def dataset(handle, key, role):
                link = handle.get(key, getlink=True)
                value = handle.get(key)
                if (not isinstance(link, h5py.HardLink) or not isinstance(value, h5py.Dataset)
                        or value.is_virtual or value.external):
                    raise _Blocked("COMPARISON_PRODUCT_INVALID", f"{name} MintPy {role} must be a local HDF5 dataset")
                return value
            series = dataset(ts_file, "timeseries", "timeseries")
            dates_ds = dataset(ts_file, "date", "date")
            velocity = dataset(vel_file, "velocity", "velocity")
            mask = dataset(mask_file, "mask", "mask")
            if (series.ndim != 3 or series.dtype.kind != "f" or dates_ds.ndim != 1
                    or dates_ds.shape[0] != series.shape[0] or velocity.ndim != 2
                    or velocity.dtype.kind != "f" or mask.ndim != 2 or mask.dtype.kind not in "iub"):
                raise _Blocked("COMPARISON_PRODUCT_INVALID", f"{name} MintPy HDF5 shape or dtype is invalid")
            height, width = series.shape[1:]
            if velocity.shape != (height, width) or mask.shape != (height, width):
                raise _Blocked("COMPARISON_GRID_MISMATCH", f"{name} MintPy output arrays use different grids")
            def unit(handle, key):
                value = handle.attrs.get(key, "")
                return value.decode("ascii") if isinstance(value, bytes) else str(value)
            if unit(ts_file, "UNIT") != "m" or unit(vel_file, "UNIT") != "m/year":
                raise _Blocked("COMPARISON_UNITS_MISMATCH", f"{name} MintPy files must declare m and m/year")
            ref_x, ref_y = ts_file.attrs.get("REF_X"), ts_file.attrs.get("REF_Y")
            def mintpy_reference_index(value, field):
                if isinstance(value, np.generic):
                    value = value.item()
                if type(value) is int:
                    index = value
                elif type(value) is bytes:
                    try:
                        text = value.decode("ascii")
                    except UnicodeDecodeError as exc:
                        raise _Blocked("COMPARISON_REFERENCE_INVALID",
                            f"{name} MintPy {field} must be a canonical decimal integer") from exc
                    if len(text) > 19 or not re.fullmatch(r"(?:0|[1-9][0-9]*)", text):
                        raise _Blocked("COMPARISON_REFERENCE_INVALID",
                            f"{name} MintPy {field} must be a canonical decimal integer")
                    index = int(text)
                elif type(value) is str:
                    if len(value) > 19 or not re.fullmatch(r"(?:0|[1-9][0-9]*)", value):
                        raise _Blocked("COMPARISON_REFERENCE_INVALID",
                            f"{name} MintPy {field} must be a canonical decimal integer")
                    index = int(value)
                else:
                    raise _Blocked("COMPARISON_REFERENCE_INVALID",
                        f"{name} MintPy {field} must be an integer or canonical decimal text")
                if not 0 <= index <= 2**63 - 1:
                    raise _Blocked("COMPARISON_REFERENCE_INVALID",
                        f"{name} MintPy {field} is outside the supported integer range")
                return index

            ref_x = mintpy_reference_index(ref_x, "REF_X")
            ref_y = mintpy_reference_index(ref_y, "REF_Y")
            if [ref_y, ref_x] != pixel:
                raise _Blocked("COMPARISON_REFERENCE_INVALID", f"{name} MintPy REF_X/REF_Y disagree with the receipt")
            date_labels = []
            for value in dates_ds[...]:
                if isinstance(value, (bytes, np.bytes_)):
                    value = bytes(value).decode("ascii")
                date_labels.append(_date_label(str(value).strip("\x00 "), f"{name}.MintPy.date"))
            contract_labels = [_date_label(value, f"{name}.contract.date_labels") for value in time_contract["date_labels"]]
            if (date_labels != contract_labels or epoch_index >= len(date_labels)
                    or date_labels[epoch_index] != epoch_label):
                raise _Blocked("COMPARISON_TIME_MISMATCH", f"{name} MintPy dates differ from the bound acquisition axis")
            if (contract.get("grid", {}).get("product_shape") != [height, width]
                    or pixel[0] >= height or pixel[1] >= width
                    or int(mask[pixel[0], pixel[1]]) != 1):
                raise _Blocked("COMPARISON_GRID_MISMATCH", f"{name} MintPy shape or reference pixel is invalid")

            adapter_directory = Path(adapter_directory).absolute()
            if any(parent.is_symlink() for parent in (adapter_directory, *adapter_directory.parents)):
                raise _Blocked("COMPARISON_PATH_UNSAFE", "MintPy adapter storage cannot traverse symbolic links")
            if not adapter_directory.exists():
                try:
                    adapter_directory.mkdir(mode=0o700)
                except FileExistsError:
                    pass
            if adapter_directory.is_symlink() or not adapter_directory.is_dir():
                raise _Blocked("COMPARISON_PATH_UNSAFE", "MintPy adapter storage must be an owned regular directory")
            adapter_root = adapter_directory.resolve(strict=True)
            directory_stat = adapter_root.stat()
            if hasattr(os, "geteuid") and directory_stat.st_uid != os.geteuid():
                raise _Blocked("COMPARISON_PATH_UNSAFE", "MintPy adapter storage must be owned by this process")
            fd, output_name = tempfile.mkstemp(prefix="mintpy-normalized-", suffix=".h5", dir=adapter_root)
            normalized_path = Path(output_name)
            opened_stat = os.fstat(fd)
            path_stat = normalized_path.lstat()
            normalized_identity = (opened_stat.st_dev, opened_stat.st_ino)
            if (not stat.S_ISREG(opened_stat.st_mode) or stat.S_ISLNK(path_stat.st_mode)
                    or path_stat.st_nlink != 1
                    or (opened_stat.st_dev, opened_stat.st_ino) != (path_stat.st_dev, path_stat.st_ino)
                    or (hasattr(directory_stat, "st_uid") and opened_stat.st_uid != directory_stat.st_uid)
                    or (hasattr(os, "geteuid") and opened_stat.st_uid != os.geteuid())
                    or normalized_path.resolve(strict=True).parent != adapter_root):
                os.close(fd)
                remove_owned_normalized_file()
                normalized_path = None
                normalized_identity = None
                raise _Blocked("COMPARISON_PATH_UNSAFE", "MintPy adapter output is not a new owned file inside its temporary directory")
            chunk_rows = max(1, min(64, height))
            with os.fdopen(fd, "r+b") as output_stream:
                with h5py.File(output_stream, "w") as normalized:
                    normalized.attrs["NATIVE_GEOMETRY_TIME_CONTRACT_JSON"] = _canonical(contract).decode("utf-8")
                    normalized_series = normalized.create_dataset("timeseries", (series.shape[0], height, width),
                        dtype="f8", chunks=(1, chunk_rows, width), compression="gzip", compression_opts=1)
                    normalized_velocity = normalized.create_dataset("velocity", (height, width),
                        dtype="f8", chunks=(chunk_rows, width), compression="gzip", compression_opts=1)
                    normalized_status = normalized.create_dataset("status", (height, width),
                        dtype="u1", chunks=(chunk_rows, width), compression="gzip", compression_opts=1, fillvalue=0)
                    for row_start in range(0, height, chunk_rows):
                        row_stop = min(height, row_start + chunk_rows)
                        mask_values = np.asarray(mask[row_start:row_stop, :])
                        if not np.isin(mask_values, (0, 1)).all():
                            raise _Blocked("COMPARISON_PRODUCT_INVALID", f"{name} MintPy mask must contain only 0/1")
                        valid = mask_values.astype(bool)
                        velocity_values = np.asarray(velocity[row_start:row_stop, :], dtype=np.float64)
                        if np.any(valid & ~np.isfinite(velocity_values)):
                            raise _Blocked("COMPARISON_NUMERICAL_INVALID", f"{name} MintPy velocity is non-finite inside its mask")
                        normalized_velocity[row_start:row_stop, :] = velocity_values
                        normalized_status[row_start:row_stop, :] = np.where(valid, STATUS_CODES["SOLVED"], 0)
                        for epoch in range(series.shape[0]):
                            values = np.asarray(series[epoch, row_start:row_stop, :], dtype=np.float64)
                            if np.any(valid & ~np.isfinite(values)):
                                raise _Blocked("COMPARISON_NUMERICAL_INVALID", f"{name} MintPy timeseries is non-finite inside its mask")
                            normalized_series[epoch, row_start:row_stop, :] = values
                    normalized_status[pixel[0], pixel[1]] = STATUS_CODES["REFERENCE_ANCHOR"]
    except _Blocked:
        remove_owned_normalized_file()
        raise
    except Exception as exc:
        remove_owned_normalized_file()
        raise _Blocked("COMPARISON_PRODUCT_INVALID", f"{name} MintPy HDF5 could not be verified: {exc}") from exc

    try:
        for file_path, expected, signature, maximum in (
                (timeseries_path, timeseries_hash, timeseries_sig, MAX_PRODUCT_BYTES),
                (velocity_path, velocity_hash, velocity_sig, MAX_PRODUCT_BYTES),
                (mask_path, mask_hash, mask_sig, MAX_PRODUCT_BYTES),
                (receipt_path, receipt_hash, receipt_sig, 2 * 1024**2),
                (contract_path, contract_hash, contract_sig, 65536),
                (engine_path, engine_hash, engine_sig, MAX_PRODUCT_BYTES)):
            actual, _, current_signature = _hash_file(file_path, maximum=maximum)
            if actual != expected or current_signature != signature:
                raise _Blocked("COMPARISON_INPUT_CHANGED", f"{name} MintPy source changed while being normalized")
    except _Blocked:
        remove_owned_normalized_file()
        raise
    except Exception as exc:
        remove_owned_normalized_file()
        raise _Blocked("COMPARISON_INPUT_CHANGED", f"{name} MintPy source could not be reverified") from exc

    try:
        if (normalized_path is None or normalized_path.is_symlink()
                or normalized_path.resolve(strict=True).parent != adapter_root):
            raise _Blocked("COMPARISON_PATH_UNSAFE", "MintPy adapter output left its owned temporary directory")
        final_stat = normalized_path.stat()
        if (normalized_identity != (final_stat.st_dev, final_stat.st_ino)
                or final_stat.st_nlink != 1):
            raise _Blocked("COMPARISON_PATH_UNSAFE", "MintPy adapter output no longer matches its owned file")
        normalized_hash, _, _ = _hash_file(normalized_path, maximum=MAX_PRODUCT_BYTES)
    except _Blocked:
        remove_owned_normalized_file()
        raise
    except Exception as exc:
        remove_owned_normalized_file()
        raise _Blocked("COMPARISON_PATH_UNSAFE", f"{name} MintPy adapter output could not be reverified") from exc
    identity = {"source_kind": "external_sbas_reference", "reference_id": reference_id,
        "kind": "sbas", "data_sha256": normalized_hash,
        "source_sha256": source_hash, "configuration_sha256": config_hash,
        "timeseries_sha256": timeseries_hash, "velocity_sha256": velocity_hash,
        "mask_sha256": mask_hash, "receipt_sha256": receipt_hash,
        "geometry_time_contract_sha256": contract_hash, "geometry_assets": assets,
        "engine": {"name": "MintPy", "version": engine_version, "repository": engine["repository"],
            "commit": engine["commit"], "sha256": engine_hash, "binding": "EXTERNAL_ENGINE_ARTIFACT"}}
    spatial_reference = {"pixel_row_column": pixel, "epoch_index": epoch_index,
        "epoch": epoch_label, "physically_stable": "NOT_ESTABLISHED"}
    run = {"shape": {"height": height, "width": width},
        "dates": list(time_contract["acquisition_instants_utc"]), "time_basis": "UTC_INSTANT",
        "spatial_reference": spatial_reference,
        "reference": {"pixel": pixel, "epoch_index": epoch_index, "epoch": epoch_label}}
    return {"identity": identity, "contract": contract, "run": run,
        "data_path": normalized_path, "root": product_directory,
        "external_receipt_path": receipt_path, "contract_path": contract_path, "descriptor": descriptor}



def _run_sbas_profile(request: dict, base: Path, adapter_directory: Path | None = None) -> dict:
    """Compare selected pixels from two verified final native SBAS products."""
    plan = request.get("plan")
    if not isinstance(plan, dict) or plan.get("schema_version") != "insar-sbas-observation-plan/1":
        raise _Blocked("COMPARISON_PLAN_INVALID", "an insar-sbas-observation-plan/1 is required")
    plan_id = _text(plan.get("plan_id"), "plan.plan_id")
    grid_expected = _digest(plan.get("grid_id"), "plan.grid_id")
    raw_pixels = plan.get("pixels")
    if not isinstance(raw_pixels, list) or not 2 <= len(raw_pixels) <= MAX_SELECTED_POINTS:
        raise _Blocked("COMPARISON_PLAN_INVALID", "plan.pixels must contain 2..100000 selected row/column pairs")

    def pixel(value, name):
        if (not isinstance(value, list) or len(value) != 2
                or any(isinstance(item, bool) or not isinstance(item, int) or item < 0 for item in value)):
            raise _Blocked("COMPARISON_PLAN_INVALID", f"{name} must be a [row, column] nonnegative integer pair")
        return int(value[0]), int(value[1])

    pixels = [pixel(value, "plan.pixels entry") for value in raw_pixels]
    if len(set(pixels)) != len(pixels):
        raise _Blocked("COMPARISON_PLAN_INVALID", "plan.pixels contains duplicate raster cells")
    anchor = pixel(plan.get("reference_pixel"), "plan.reference_pixel")
    if anchor not in pixels:
        raise _Blocked("COMPARISON_PLAN_INVALID", "common reference pixel must be included in frozen support")
    reference_date = plan.get("reference_date")
    if not isinstance(reference_date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", reference_date):
        raise _Blocked("COMPARISON_PLAN_INVALID", "plan.reference_date must be YYYY-MM-DD")
    try:
        reference_date = date.fromisoformat(reference_date).isoformat()
    except ValueError as exc:
        raise _Blocked("COMPARISON_PLAN_INVALID", "plan.reference_date is invalid") from exc
    policy = _numeric_policy(request.get("policy"))
    candidate = _load_sbas_job_product(request.get("candidate"), "candidate", base)
    validation_protocol = candidate.get("validation_protocol")
    if validation_protocol is not None:
        # Browser JSON.stringify serializes integral floats (for example 1.0) as
        # integers. Compare policies in the same validated numeric form on both sides.
        protocol_policy = _numeric_policy(validation_protocol["policy"])
        if (_canonical(protocol_policy) != _canonical(policy)
                or _canonical(validation_protocol["plan"]) != _canonical(plan)):
            raise _Blocked("COMPARISON_PROTOCOL_MISMATCH", "comparison policy/plan differ from the immutable candidate protocol")
    reference_descriptor = request.get("reference")
    if isinstance(reference_descriptor, dict) and reference_descriptor.get("source_kind") == "external_sbas_reference":
        if adapter_directory is None:
            raise _Blocked("COMPARISON_ADAPTER_UNAVAILABLE", "MintPy normalization needs temporary adapter storage")
        reference = _load_mintpy_sbas_reference(reference_descriptor, "reference", base, adapter_directory)
    else:
        reference = _load_sbas_job_product(reference_descriptor, "reference", base)
    if candidate["root"] == reference["root"]:
        raise _Blocked("COMPARISON_PRODUCT_INVALID", "candidate and reference must be distinct SBAS products")
    frozen_at = _utc_instant(policy["frozen_at_utc"], "policy.frozen_at_utc")[0]
    candidate_created = _utc_instant(candidate["identity"]["created_utc"], "candidate.job.created_utc")[0]
    if frozen_at > candidate_created:
        raise _Blocked("COMPARISON_POLICY_NOT_PREREGISTERED",
                       "comparison thresholds must be frozen before candidate job submission")
    contract_a, contract_b = candidate["contract"], reference["contract"]
    if (contract_a.get("grid_id") != contract_b.get("grid_id") or contract_a.get("grid_id") != grid_expected
            or contract_a.get("grid") != contract_b.get("grid")):
        raise _Blocked("COMPARISON_GRID_MISMATCH", "candidate, reference and frozen plan must use the exact same grid")
    units_a, units_b = contract_a.get("units"), contract_b.get("units")
    output_a, output_b = contract_a.get("output_contract"), contract_b.get("output_contract")
    if (not isinstance(units_a, dict) or not isinstance(units_b, dict)
            or units_a.get("displacement") != "m" or units_b.get("displacement") != "m"
            or units_a.get("velocity") != "m/year" or units_b.get("velocity") != "m/year"
            or not isinstance(output_a, dict) or not isinstance(output_b, dict)
            or output_a.get("displacement_unit") != "m" or output_b.get("displacement_unit") != "m"
            or output_a.get("velocity_unit") != "m/year" or output_b.get("velocity_unit") != "m/year"):
        raise _Blocked("COMPARISON_UNITS_MISMATCH", "native SBAS final products must declare m and m/year")
    los_a, los_b = contract_a.get("los"), contract_b.get("los")
    if (not isinstance(los_a, dict) or not isinstance(los_b, dict)
            or los_a.get("positive") != "toward_satellite" or los_a.get("positive") != los_b.get("positive")
            or output_a.get("los_positive") != "toward_satellite" or output_b.get("los_positive") != "toward_satellite"):
        raise _Blocked("COMPARISON_SIGN_MISMATCH", "native SBAS products must have the same explicit LOS sign")
    masks_a, masks_b = contract_a.get("mask_semantics"), contract_b.get("mask_semantics")
    datum_a = masks_a.get("component_datum") if isinstance(masks_a, dict) else None
    datum_b = masks_b.get("component_datum") if isinstance(masks_b, dict) else None
    if not isinstance(datum_a, str) or not datum_a or datum_a != datum_b:
        raise _Blocked("COMPARISON_COMPONENT_DATUM_MISMATCH", "SBAS component datum semantics must match exactly")
    labels_a, instants_a = _sbas_contract_time(candidate, "candidate")
    labels_b, instants_b = _sbas_contract_time(reference, "reference")
    if labels_a != labels_b or instants_a != instants_b:
        raise _Blocked("COMPARISON_TIME_MISMATCH", "candidate and reference SBAS UTC instants must match exactly")
    if reference_date not in labels_a:
        raise _Blocked("COMPARISON_PLAN_INVALID", "plan.reference_date is absent from the exact SBAS time axis")
    if len(labels_a) * len(pixels) > MAX_SBAS_COMPARISON_VALUES:
        raise _Blocked("COMPARISON_SCOPE_LIMIT", "selected SBAS pixels times exact acquisition epochs exceed the comparison budget")
    time_index = labels_a.index(reference_date)

    def product_reference(product, name):
        spatial = product["contract"].get("spatial_reference")
        run_reference = product["run"].get("reference")
        if not isinstance(spatial, dict) or not isinstance(run_reference, dict):
            raise _Blocked("COMPARISON_REFERENCE_INVALID", f"{name} SBAS spatial/temporal reference is missing")
        recorded_pixel = pixel(spatial.get("pixel_row_column"), f"{name}.spatial_reference.pixel_row_column")
        recorded_epoch = spatial.get("epoch_index")
        if (recorded_pixel != tuple(run_reference.get("pixel", []))
                or isinstance(recorded_epoch, bool) or not isinstance(recorded_epoch, int)
                or recorded_epoch != run_reference.get("epoch_index") or not 0 <= recorded_epoch < len(labels_a)
                or _date_label(spatial.get("epoch"), f"{name}.spatial_reference.epoch") != labels_a[recorded_epoch]
                or _date_label(run_reference.get("epoch"), f"{name}.run.reference.epoch") != labels_a[recorded_epoch]):
            raise _Blocked("COMPARISON_REFERENCE_INVALID", f"{name} SBAS receipt and contract references differ")
        return {"pixel": list(recorded_pixel), "epoch_index": recorded_epoch,
                "epoch": labels_a[recorded_epoch],
                "physically_stable": spatial.get("physically_stable", "NOT_ESTABLISHED")}

    reference_a, reference_b = product_reference(candidate, "candidate"), product_reference(reference, "reference")
    run_a, run_b = candidate["run"], reference["run"]
    height, width = run_a["shape"].get("height"), run_a["shape"].get("width")
    if (isinstance(height, bool) or not isinstance(height, int) or height <= 0
            or isinstance(width, bool) or not isinstance(width, int) or width <= 0
            or run_b["shape"].get("height") != height or run_b["shape"].get("width") != width
            or contract_a["grid"].get("product_shape") != [height, width]):
        raise _Blocked("COMPARISON_GRID_MISMATCH", "SBAS product dimensions disagree with the exact grid contract")
    if any(row >= height or column >= width for row, column in pixels):
        raise _Blocked("COMPARISON_PLAN_INVALID", "plan selects a pixel outside the product grid")
    if any(row >= height or column >= width for row, column in [anchor]):
        raise _Blocked("COMPARISON_PLAN_INVALID", "common reference pixel is outside the product grid")

    import numpy as np
    import h5py
    from .processing.native_sbas_workflow import STATUS_CODES, _checked_output_dataset
    allowed_status = {STATUS_CODES["SOLVED"], STATUS_CODES["REFERENCE_ANCHOR"]}
    displacement_acc = {"count": 0, "sum": 0.0, "sum_squares": 0.0, "max_absolute": 0.0}
    velocity_acc = {"count": 0, "sum": 0.0, "sum_squares": 0.0, "max_absolute": 0.0}
    candidate_valid, reference_valid, common, candidate_only, reference_only, neither, velocity_excluded = [], [], [], [], [], [], []

    def add_errors(accumulator, values, name):
        errors = np.asarray(values, dtype=np.float64).reshape(-1)
        if not errors.size:
            return
        if not np.all(np.isfinite(errors)):
            raise _Blocked("COMPARISON_NUMERICAL_INVALID", f"{name} comparison produced non-finite differences")
        total, squares = float(np.sum(errors, dtype=np.float64)), float(np.dot(errors, errors))
        if not math.isfinite(total) or not math.isfinite(squares):
            raise _Blocked("COMPARISON_NUMERICAL_INVALID", f"{name} comparison exceeded finite numeric range")
        accumulator["count"] += int(errors.size)
        accumulator["sum"] += total
        accumulator["sum_squares"] += squares
        accumulator["max_absolute"] = max(accumulator["max_absolute"], float(np.max(np.abs(errors))))

    try:
        with h5py.File(candidate["data_path"], "r") as candidate_file, h5py.File(reference["data_path"], "r") as reference_file:
            shape = (len(labels_a), height, width)
            ts_a = _checked_output_dataset(candidate_file, "timeseries", shape, "f")
            ts_b = _checked_output_dataset(reference_file, "timeseries", shape, "f")
            velocity_a = _checked_output_dataset(candidate_file, "velocity", (height, width), "f")
            velocity_b = _checked_output_dataset(reference_file, "velocity", (height, width), "f")
            status_a = _checked_output_dataset(candidate_file, "status", (height, width), "iu")
            status_b = _checked_output_dataset(reference_file, "status", (height, width), "iu")
            anchor_status_a, anchor_status_b = int(status_a[anchor]), int(status_b[anchor])
            anchor_series_a = np.asarray(ts_a[:, anchor[0], anchor[1]], dtype=np.float64)
            anchor_series_b = np.asarray(ts_b[:, anchor[0], anchor[1]], dtype=np.float64)
            anchor_velocity_a, anchor_velocity_b = float(velocity_a[anchor]), float(velocity_b[anchor])
            if (anchor_status_a not in allowed_status or anchor_status_b not in allowed_status
                    or not np.all(np.isfinite(anchor_series_a)) or not np.all(np.isfinite(anchor_series_b))
                    or not math.isfinite(anchor_velocity_a) or not math.isfinite(anchor_velocity_b)):
                raise _Blocked("COMPARISON_REFERENCE_INVALID", "common SBAS spatial anchor is not valid in both products")
            for row, column in pixels:
                cell = [row, column]
                series_a = np.asarray(ts_a[:, row, column], dtype=np.float64)
                series_b = np.asarray(ts_b[:, row, column], dtype=np.float64)
                valid_a = int(status_a[row, column]) in allowed_status and bool(np.all(np.isfinite(series_a)))
                valid_b = int(status_b[row, column]) in allowed_status and bool(np.all(np.isfinite(series_b)))
                if valid_a:
                    candidate_valid.append(cell)
                if valid_b:
                    reference_valid.append(cell)
                if valid_a and valid_b:
                    common.append(cell)
                    rebased_a = series_a - series_a[time_index] - anchor_series_a + anchor_series_a[time_index]
                    rebased_b = series_b - series_b[time_index] - anchor_series_b + anchor_series_b[time_index]
                    add_errors(displacement_acc, (rebased_a - rebased_b) * 1000.0, "SBAS displacement")
                    value_a, value_b = float(velocity_a[row, column]), float(velocity_b[row, column])
                    if math.isfinite(value_a) and math.isfinite(value_b):
                        add_errors(velocity_acc, [(value_a - anchor_velocity_a - value_b + anchor_velocity_b) * 1000.0],
                                   "SBAS velocity")
                    else:
                        velocity_excluded.append(cell)
                elif valid_a:
                    candidate_only.append(cell)
                elif valid_b:
                    reference_only.append(cell)
                else:
                    neither.append(cell)
    except _Blocked:
        raise
    except Exception as exc:
        raise _Blocked("COMPARISON_PRODUCT_INVALID", f"SBAS final-product comparison could not read bounded output arrays: {exc}") from exc

    for product, name in ((candidate, "candidate"), (reference, "reference")):
        identity = product["identity"]
        files_to_verify = [(product["data_path"], identity["data_sha256"], "final product", MAX_PRODUCT_BYTES)]
        for path_key, identity_key, field, maximum in (
                ("receipt_path", "receipt_sha256", "engine receipt", 2 * 1024**2),
                ("contract_path", "geometry_time_contract_sha256", "geometry/time contract", 65536),
                ("job_record_path", "job_record_sha256", "job record", MAX_REQUEST_BYTES),
                ("job_result_path", "job_result_sha256", "job result", MAX_REQUEST_BYTES),
                ("pipeline_receipt_path", "pipeline_receipt_sha256", "pipeline receipt", MAX_REQUEST_BYTES)):
            if path_key in product and identity_key in identity:
                files_to_verify.append((product[path_key], identity[identity_key], field, maximum))
        for path, expected, field, maximum in files_to_verify:
            actual, _, _ = _hash_file(path, maximum=maximum)
            if actual != expected:
                raise _Blocked("COMPARISON_INPUT_CHANGED", f"{name} {field} changed during numerical comparison")
        for index, item in enumerate(product["descriptor"].get("geometry_assets", [])):
            asset_path = _path(item.get("path"), base, f"{name}.geometry_assets[{index}].path")
            asset_hash, _, _ = _hash_file(asset_path, maximum=MAX_PRODUCT_BYTES)
            if asset_hash != _digest(item.get("sha256"), f"{name}.geometry_assets[{index}].sha256"):
                raise _Blocked("COMPARISON_INPUT_CHANGED", f"{name} geometry asset changed during numerical comparison")

    def metric(accumulator):
        count = accumulator["count"]
        if count == 0:
            return {"sample_count": 0, "bias": None, "rmse": None, "max_absolute": None}
        bias = accumulator["sum"] / count
        rmse = math.sqrt(accumulator["sum_squares"] / count)
        if not math.isfinite(bias) or not math.isfinite(rmse):
            raise _Blocked("COMPARISON_NUMERICAL_INVALID", "SBAS comparison metrics exceed finite numeric range")
        return {"sample_count": count, "bias": bias, "rmse": rmse,
                "max_absolute": accumulator["max_absolute"]}

    displacement_metrics, velocity_metrics = metric(displacement_acc), metric(velocity_acc)
    insufficient = (len(common) < policy["min_common_points"]
                    or velocity_acc["count"] == 0
                    or len(common) - len(velocity_excluded) < policy["min_common_points"])
    reason_codes = ["COMPARISON_SUPPORT_MISMATCH"] if insufficient else []
    if insufficient:
        decision = "BLOCKED"
    elif (displacement_metrics["max_absolute"] > policy["displacement_tolerance_mm"]
            or velocity_metrics["max_absolute"] > policy["velocity_tolerance_mm_year"]):
        decision = "NUMERICAL_FAIL"
    else:
        decision = "NUMERICAL_PASS"
    total = len(pixels)
    plan_core = {**plan, "pixels": [list(value) for value in pixels],
        "reference_pixel": list(anchor), "reference_date": reference_date}
    support = {"selected_pixel_count": total, "candidate_valid_pixel_count": len(candidate_valid),
        "reference_valid_pixel_count": len(reference_valid), "common_pixel_count": len(common),
        "velocity_common_pixel_count": len(common) - len(velocity_excluded),
        "coverage_fraction": len(common) / total,
        "common_pixels": common, "candidate_only_pixels": candidate_only,
        "reference_only_pixels": reference_only, "invalid_in_both_pixels": neither}
    return {"profile": "SBAS_PRODUCT_NUMERICAL/1", "decision": decision, "reason_codes": reason_codes,
        "candidate": candidate["identity"], "reference": reference["identity"],
        "policy": {"sha256": validation_protocol["policy_sha256"] if validation_protocol else hashlib.sha256(_canonical(policy)).hexdigest(),
                   "value": policy},
        "validation_protocol": _protocol_report_summary(validation_protocol),
        "plan": {"plan_id": plan_id,
            "sha256": validation_protocol["plan_sha256"] if validation_protocol else hashlib.sha256(_canonical(plan)).hexdigest(),
            "normalized_sha256": hashlib.sha256(_canonical(plan_core)).hexdigest(), **plan_core},
        "engine_hashes": {"candidate": candidate["identity"]["engine"]["sha256"],
                          "reference": reference["identity"]["engine"]["sha256"]},
        "support": support,
        "metrics": {"displacement_mm": displacement_metrics, "velocity_mm_year": velocity_metrics},
        "exclusions": {"candidate_only_pixels": candidate_only, "reference_only_pixels": reference_only,
            "invalid_in_both_pixels": neither, "velocity_invalid_pixels": velocity_excluded},
        "scope": {"grid_id": grid_expected, "grid": contract_a["grid"], "date_labels": labels_a,
            "acquisition_instants_utc": instants_a, "component_datum": datum_a,
            "spatial_reference_operation": "rebase both products to the frozen common pixel",
            "temporal_reference_operation": "rebase both products to the frozen acquisition epoch",
            "comparison_pixel_count": len(common)},
        "checks": {"grid": "PASS", "exact_time": "PASS", "units": "PASS", "los_sign": "PASS",
            "component_datum": "PASS", "candidate_reference": "PASS", "frozen_support": "EVALUATED"},
        "product_references": {"candidate": reference_a, "reference": reference_b,
            "comparison_pixel": list(anchor), "comparison_epoch": reference_date,
            "physically_stable": "NOT_ESTABLISHED"},
        "tolerances": {"displacement_mm": policy["displacement_tolerance_mm"],
            "velocity_mm_year": policy["velocity_tolerance_mm_year"],
            "minimum_common_pixels": policy["min_common_points"]},
        "limitations": ["Comparison covers only the frozen selected raster pixels and acquisition epochs.",
            "Output covariance and cross-pixel covariance are not part of this numerical agreement decision.",
            "Agreement is not scientific validation; no physical stability or product promotion is implied.",
            "The reference may be a completed native SBAS job or a hash-bound MintPy export adapter.",
            "MintPy receipt and source identities are hash-bound local attestations, not third-party signatures."]}


def _run_gnss_profile(request: dict, base: Path) -> dict:
    descriptor = request.get("quality_manifest")
    if not isinstance(descriptor, dict):
        raise _Blocked("QUALITY_MANIFEST_REQUIRED", "GNSS profile requires an insar-quality-manifest/1 file")
    path = _path(descriptor.get("path"), base, "quality_manifest.path")
    expected = _digest(descriptor.get("sha256"), "quality_manifest.sha256")
    actual, _, _ = _hash_file(path, maximum=16 * 1024**2)
    if actual != expected:
        raise _Blocked("COMPARISON_HASH_MISMATCH", "quality manifest hash changed",
                       details={"expected_sha256": expected, "observed_sha256": actual})
    from .quality import load_and_assess_quality
    assessment = load_and_assess_quality(path)
    documents = assessment.get("verified_documents", {})
    artifacts = assessment.get("verified_artifacts", {})
    identity = {key: value.get("sha256") for key, value in documents.items() if isinstance(value, dict)}
    assessed_scope = assessment.get("scope") if isinstance(assessment.get("scope"), dict) else {}
    processor = assessed_scope.get("processor") if isinstance(assessed_scope.get("processor"), dict) else None
    engine_sha256 = processor.get("engine_sha256") if isinstance(processor, dict) else None
    engine_source_id = processor.get("engine_source_id") if isinstance(processor, dict) else None
    verified_engine = artifacts.get(engine_source_id) if isinstance(artifacts, dict) and isinstance(engine_source_id, str) else None
    if engine_sha256 is not None:
        engine_sha256 = _digest(engine_sha256, "quality SAR processor.engine_sha256")
        if not isinstance(verified_engine, dict) or verified_engine.get("sha256") != engine_sha256:
            raise _Blocked("COMPARISON_ENGINE_NOT_VERIFIED", "quality manifest does not bind the declared engine bytes")
    requested_engine = request.get("engine_sha256")
    if requested_engine is not None:
        requested_engine = _digest(requested_engine, "engine_sha256")
        if engine_sha256 is None or requested_engine != engine_sha256:
            raise _Blocked("COMPARISON_ENGINE_MISMATCH", "request engine hash differs from the verified quality SAR engine")
    evaluator_decision = assessment.get("scientific_decision", "BLOCKED")
    decision = evaluator_decision
    reasons = list(assessment.get("reason_codes", []))
    if decision != "BLOCKED" and engine_sha256 is None:
        decision = "BLOCKED"
        reasons.append("ENGINE_HASH_NOT_VERIFIED")
    return {"profile": "GNSS_RELATIVE_LOS/1", "decision": decision,
        "evaluator_decision": evaluator_decision,
        "candidate": {"sar_document_sha256": identity.get("sar"), "processing_snapshot_sha256":
                      assessed_scope.get("processing_snapshot_sha256"),
                      "comparison_plan_sha256": assessed_scope.get("comparison_plan_sha256"),
                      "engine_sha256": engine_sha256, "engine_source_id": engine_source_id},
        "reference": {"controls_document_sha256": identity.get("controls"),
                      "verified_artifacts": {key: value.get("sha256") for key, value in artifacts.items()
                                             if isinstance(value, dict)}},
        "policy": {"protocol_sha256": identity.get("protocol")},
        "plan": {"comparison_document_sha256": identity.get("comparison")},
        "engine_hashes": {"candidate": engine_sha256,
            "binding": "QUALITY_MANIFEST_ARTIFACT" if engine_sha256 else "NOT_VERIFIED"},
        "support": assessment.get("support"), "metrics": assessment.get("statistics"),
        "exclusions": assessment.get("exclusions", []), "scope": assessment.get("scope"),
        "reason_codes": reasons, "quality_assessment": assessment,
        "limitations": ["The existing quality evaluator checks normalized evidence; it does not reprocess SAR data.",
            "The quality manifest hashes the declared engine artifact but does not independently attest that it produced the SAR file.",
            "A numerical PASS does not promote product scientific readiness."]}


def _blocked_report(request_hash: str | None, profile: str | None, exc: Exception,
                    request: dict | None = None) -> dict:
    if isinstance(exc, _Blocked):
        code, message, details = exc.code, str(exc), exc.details
    else:
        code, message, details = "COMPARISON_INPUT_INVALID", str(exc), {}
    declared = request if isinstance(request, dict) else {}
    def descriptor_binding(value):
        if not isinstance(value, dict):
            return None
        engine = value.get("engine") if isinstance(value.get("engine"), dict) else {}
        return {"descriptor_sha256": hashlib.sha256(_canonical(value)).hexdigest(),
            "job_id": value.get("job_id"), "product_index": value.get("product_index"),
            "job_record_sha256": value.get("job_record_sha256"),
            "job_result_sha256": value.get("job_result_sha256"),
            "pipeline_receipt_sha256": value.get("pipeline_receipt_sha256"),
            "data_sha256": value.get("data_sha256"), "receipt_sha256": value.get("receipt_sha256"),
            "geometry_time_contract_sha256": value.get("geometry_time_contract_sha256"),
            "source_sha256": value.get("source_sha256"), "engine_sha256": engine.get("sha256")}
    policy = declared.get("policy")
    plan = declared.get("plan")
    try:
        policy_binding = {"sha256": hashlib.sha256(_canonical(policy)).hexdigest(), "declared": policy} if isinstance(policy, dict) else None
    except (TypeError, ValueError):
        policy_binding = None
    try:
        plan_binding = {"sha256": hashlib.sha256(_canonical(plan)).hexdigest(), "declared": plan} if isinstance(plan, dict) else None
    except (TypeError, ValueError):
        plan_binding = None
    candidate_binding, reference_binding = descriptor_binding(declared.get("candidate")), descriptor_binding(declared.get("reference"))
    engine_hashes = {}
    if candidate_binding and candidate_binding.get("engine_sha256"):
        engine_hashes["candidate"] = candidate_binding["engine_sha256"]
    if reference_binding and reference_binding.get("engine_sha256"):
        engine_hashes["reference"] = reference_binding["engine_sha256"]
    if isinstance(declared.get("engine_sha256"), str):
        engine_hashes["declared"] = declared["engine_sha256"]
    return {"profile": profile or "UNRESOLVED", "decision": "BLOCKED",
            "reason_codes": [code], "reasons": [message[:2048]], "details": details,
            "request_sha256": request_hash, "candidate": candidate_binding, "reference": reference_binding,
            "policy": policy_binding, "plan": plan_binding, "engine_hashes": engine_hashes, "support": None,
            "metrics": None, "exclusions": [], "scope": None,
            "limitations": ["A blocked report records admission failure and is not a scientific decision."]}


def _seal_report(core: dict) -> tuple[dict, bytes]:
    payload = _canonical(core)
    report_hash = hashlib.sha256(payload).hexdigest()
    report = {**core, "report_sha256": report_hash}
    encoded = _canonical(report)
    if len(encoded) > MAX_REPORT_BYTES:
        raise _Blocked("COMPARISON_REPORT_TOO_LARGE", "comparison report exceeds its byte budget")
    return report, encoded


def _persist_immutable(report: dict, output_directory: str | Path,
                       *, protected_directories: tuple[Path, ...] = ()) -> tuple[Path, dict]:
    destination = Path(output_directory).absolute()
    if any(parent.is_symlink() for parent in (destination, *destination.parents)):
        raise _Blocked("COMPARISON_OUTPUT_UNSAFE", "report directory cannot traverse symbolic links")
    destination_resolved = destination.resolve(strict=False)
    for protected in protected_directories:
        if destination_resolved.is_relative_to(protected):
            raise _Blocked("COMPARISON_OUTPUT_UNSAFE", "report directory cannot be inside an immutable source product")
    destination.mkdir(parents=True, exist_ok=True)
    if destination.is_symlink() or not destination.is_dir():
        raise _Blocked("COMPARISON_OUTPUT_UNSAFE", "report destination must be a regular directory")
    sealed, payload = _seal_report(report)
    final_path = destination / f"comparison-{sealed['report_sha256']}.json"
    if final_path.exists():
        if (final_path.is_symlink() or final_path.stat().st_size > MAX_REPORT_BYTES
                or final_path.read_bytes() != payload):
            raise _Blocked("COMPARISON_REPORT_COLLISION", "immutable report path already contains different bytes")
        return final_path, sealed
    fd, temp_name = tempfile.mkstemp(prefix=".comparison-", suffix=".tmp", dir=destination)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temp_path, final_path)
        except FileExistsError:
            if final_path.is_symlink() or final_path.read_bytes() != payload:
                raise _Blocked("COMPARISON_REPORT_COLLISION", "immutable report path already contains different bytes")
        return final_path, sealed
    finally:
        try:
            temp_path.unlink()
        except OSError:
            pass


def run_comparison_request(request_path: str | Path, report_directory: str | Path) -> dict:
    """Run a bounded V2 request and persist PASS/FAIL/BLOCKED reports create-only.

    The function returns ``{"path": ..., "report": ...}``. V3 CLI/desktop
    callers can invoke this API without moving comparison work into an HTTP
    handler.
    """
    path = Path(request_path).absolute()
    request_hash = None
    profile = None
    request = None
    protected_directories: tuple[Path, ...] = ()
    try:
        if any(parent.is_symlink() for parent in (path, *path.parents)):
            raise _Blocked("COMPARISON_PATH_UNSAFE", "request path cannot traverse symbolic links")
        request, request_hash, _ = _read_bounded_json(path, maximum=MAX_REQUEST_BYTES)
        profile = request.get("profile")
        if request.get("schema_version") != REQUEST_SCHEMA:
            raise _Blocked("COMPARISON_SCHEMA_UNSUPPORTED", "unsupported comparison request schema")
        base = path.parent.resolve(strict=True)
        if profile == "PS_PRODUCT_NUMERICAL/1":
            requested_products = []
            for label in ("candidate", "reference"):
                descriptor = request.get(label)
                if isinstance(descriptor, dict) and isinstance(descriptor.get("job_directory"), str):
                    job_path = Path(descriptor["job_directory"])
                    if not job_path.is_absolute():
                        job_path = path.parent / job_path
                    requested_products.append(job_path.resolve(strict=True))
                elif isinstance(descriptor, dict) and isinstance(descriptor.get("product_directory"), str):
                    product_path = Path(descriptor["product_directory"])
                    if not product_path.is_absolute():
                        product_path = path.parent / product_path
                    if product_path.exists():
                        requested_products.append(product_path.resolve(strict=True))
            protected_directories = tuple(requested_products)
            core = _run_ps_profile(request, base)
        elif profile == "SBAS_PRODUCT_NUMERICAL/1":
            requested_products = []
            for label in ("candidate", "reference"):
                descriptor = request.get(label)
                if isinstance(descriptor, dict) and isinstance(descriptor.get("job_directory"), str):
                    job_path = Path(descriptor["job_directory"])
                    if not job_path.is_absolute():
                        job_path = path.parent / job_path
                    requested_products.append(job_path.resolve(strict=True))
                elif isinstance(descriptor, dict) and descriptor.get("source_kind") == "external_sbas_reference":
                    product_path = Path(str(descriptor.get("product_directory", "")))
                    if not product_path.is_absolute():
                        product_path = path.parent / product_path
                    if product_path.exists() and not product_path.is_symlink():
                        requested_products.append(product_path.resolve(strict=True))
            protected_directories = tuple(requested_products)
            with tempfile.TemporaryDirectory(prefix="insar-mintpy-adapter-") as scratch:
                scratch_path = Path(scratch)
                if scratch_path.is_symlink():
                    raise _Blocked("COMPARISON_PATH_UNSAFE", "MintPy adapter temporary root cannot be a symbolic link")
                # macOS may expose its system temporary directory through /var,
                # a symlink to /private/var. Resolve the owned TemporaryDirectory
                # before the adapter applies its stricter path traversal checks.
                adapter_scratch = scratch_path.resolve(strict=True)
                core = _run_sbas_profile(request, base, adapter_scratch)
        elif profile == "GNSS_RELATIVE_LOS/1":
            manifest_descriptor = request.get("quality_manifest")
            if isinstance(manifest_descriptor, dict) and isinstance(manifest_descriptor.get("path"), str):
                manifest_path = Path(manifest_descriptor["path"])
                if not manifest_path.is_absolute():
                    manifest_path = path.parent / manifest_path
                if manifest_path.exists():
                    protected_directories = (manifest_path.resolve(strict=True).parent,)
            core = _run_gnss_profile(request, base)
        else:
            raise _Blocked("COMPARISON_PROFILE_UNSUPPORTED", "unsupported comparison profile")
        if profile in {"PS_PRODUCT_NUMERICAL/1", "SBAS_PRODUCT_NUMERICAL/1"}:
            bound = core.get("validation_protocol", {})
            expected_protocol_sha256 = (bound.get("protocol_sha256")
                if bound.get("status") == "BOUND_BEFORE_CANDIDATE" else None)
            if request.get("validation_protocol_sha256") != expected_protocol_sha256:
                raise _Blocked("COMPARISON_PROTOCOL_IDENTITY_MISMATCH",
                    "comparison request protocol identity differs from the candidate's preregistration")
        core.update(schema_version=REPORT_SCHEMA, request_sha256=request_hash,
                    scientific_readiness="NOT_VALIDATED", scientific_acceptance=False)
    except Exception as exc:
        core = _blocked_report(request_hash, profile, exc, request)
        core.update(schema_version=REPORT_SCHEMA, scientific_readiness="NOT_VALIDATED", scientific_acceptance=False)
    try:
        report_path, report = _persist_immutable(core, report_directory,
                                                  protected_directories=protected_directories)
    except _Blocked as exc:
        # Output-path failures cannot themselves be recorded safely at that path.
        raise ValueError(f"{exc.code}: {exc}") from exc
    return {"path": str(report_path), "report": report}


def read_comparison_report(path: str | Path) -> dict:
    """Read and verify a content-addressed immutable comparison report."""
    report_path = Path(path).absolute()
    if any(parent.is_symlink() for parent in (report_path, *report_path.parents)):
        raise ValueError("COMPARISON_REPORT_UNSAFE: report path cannot traverse symbolic links")
    try:
        size = report_path.stat().st_size
        if size > MAX_REPORT_BYTES:
            raise ValueError("COMPARISON_REPORT_TOO_LARGE: report exceeds its bounded byte limit")
        with report_path.open("rb") as stream:
            payload = stream.read(MAX_REPORT_BYTES + 1)
        if len(payload) > MAX_REPORT_BYTES:
            raise ValueError("COMPARISON_REPORT_TOO_LARGE: report exceeds its bounded byte limit")
    except OSError as exc:
        raise ValueError("COMPARISON_REPORT_INVALID: report cannot be read as bounded JSON") from exc
    try:
        report = _json_bytes(payload)
    except (UnicodeError, ValueError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("COMPARISON_REPORT_INVALID: report JSON is malformed") from exc
    if report.get("schema_version") != REPORT_SCHEMA:
        raise ValueError("COMPARISON_REPORT_SCHEMA: unsupported report schema")
    if payload != _canonical(report):
        raise ValueError("COMPARISON_REPORT_HASH: report bytes are not canonical")
    actual = report.get("report_sha256")
    if not isinstance(actual, str) or not _SHA.fullmatch(actual):
        raise ValueError("COMPARISON_REPORT_HASH: report hash is missing")
    core = {key: value for key, value in report.items() if key != "report_sha256"}
    if hashlib.sha256(_canonical(core)).hexdigest() != actual:
        raise ValueError("COMPARISON_REPORT_HASH: report content does not match its hash")
    if report_path.name != f"comparison-{actual}.json":
        raise ValueError("COMPARISON_REPORT_NAME: report filename does not match its hash")
    return report
