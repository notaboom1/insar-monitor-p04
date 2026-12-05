"""Desktop worker adapter for the product-bound comparison runner."""
from __future__ import annotations

import json
from pathlib import Path
import re

from .comparison import run_comparison_request
from .desktop_jobs import _completion_inventory, atomic_json, owned_product_directory, read_json


def _job_directory(queue_root: Path, job_id: str) -> Path:
    if not isinstance(job_id, str) or not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise ValueError("Comparison job selector contains an invalid job ID")
    root = queue_root.resolve(strict=True)
    directory = queue_root / job_id
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Selected completed product job is unavailable")
    resolved = directory.resolve(strict=True)
    if not resolved.is_relative_to(root):
        raise ValueError("Selected completed product job escapes the local queue")
    return resolved


def _owned_file(base: Path, relative: str) -> Path:
    if (not isinstance(relative, str) or not relative or "\0" in relative
            or Path(relative).is_absolute() or ".." in Path(relative).parts):
        raise ValueError("Geometry asset must use a relative owned path")
    candidate = base
    for part in Path(relative).parts:
        candidate /= part
        if candidate.is_symlink():
            raise ValueError("Geometry asset cannot follow a symbolic link")
    resolved = candidate.resolve(strict=True)
    if not resolved.is_file() or not resolved.is_relative_to(base.resolve(strict=True)):
        raise ValueError("Geometry asset escapes its owner directory")
    return resolved


def _geometry_assets(product_directory: Path, output_directory: Path, product: dict,
                     request: dict, contract: dict) -> list[dict]:
    entries = []
    if isinstance(contract.get("geometry_asset"), dict):
        entries.append(contract["geometry_asset"])
    many = contract.get("geometry_assets", [])
    if not isinstance(many, list):
        raise ValueError("Completed product geometry asset inventory is invalid")
    entries.extend(many)
    if not entries:
        raise ValueError("Completed product has no hash-bound geometry assets")
    result = []
    for asset in entries:
        if not isinstance(asset, dict) or not isinstance(asset.get("sha256"), str):
            raise ValueError("Completed product geometry asset descriptor is invalid")
        relative = asset.get("path_relative_to_job")
        if isinstance(relative, str):
            path = _owned_file(output_directory, relative)
        elif (request.get("kind") == product.get("kind") and isinstance(asset.get("name"), str)
                and Path(asset["name"]).name == asset["name"] and isinstance(request.get("input"), str)):
            source = Path(request["input"])
            if not source.is_absolute():
                source = output_directory.parent / source
            if any(parent.is_symlink() for parent in (source, *source.parents)):
                raise ValueError("Prepared input path cannot traverse symbolic links")
            source = source.resolve(strict=True)
            path = source.parent / asset["name"]
            if path.is_symlink() or not path.is_file():
                raise ValueError("Completed product geometry asset is unavailable")
        else:
            raise ValueError("Completed product geometry asset has no verifiable local path")
        result.append({"path": str(path), "sha256": asset["sha256"]})
    return result


def completed_product_descriptor(queue_root: Path, job_id: str, product_index: int) -> dict:
    """Build the exact V2 descriptor from the queue's persisted completion inventory."""
    if isinstance(product_index, bool) or not isinstance(product_index, int) or not 0 <= product_index < 16:
        raise ValueError("Comparison product index is outside its bounded range")
    directory = _job_directory(queue_root, job_id)
    record = read_json(directory / "job.json")
    result = read_json(directory / "result.json")
    if (record.get("id") != job_id or record.get("state") != "COMPLETED"
            or record.get("kind") not in {"ps", "sbas", "safe_ps", "safe_sbas", "scene_ps", "scene_sbas"}):
        raise ValueError("Selected job is not a completed native PS or SBAS job")
    inventory = _completion_inventory(directory, record, result)
    products = result.get("products")
    if not isinstance(products, list) or product_index >= len(products):
        raise ValueError("Selected completed job has no product at this index")
    product = products[product_index]
    product_inventory = inventory["products"][product_index]
    expected_kind = {"ps": "ps", "safe_ps": "ps", "scene_ps": "ps",
                     "sbas": "sbas", "safe_sbas": "sbas", "scene_sbas": "sbas"}[record["kind"]]
    if product.get("kind") != expected_kind or product_inventory.get("kind") != expected_kind:
        raise ValueError("Selected completed product kind does not match its parent job")
    output_directory = directory / "output"
    product_directory = owned_product_directory(output_directory, product["directory"])
    contract_path = product_directory / "geometry_time_contract.json"
    contract = read_json(contract_path, limit=65536)
    source_request = read_json(directory / "request.json")
    descriptor = {"source_kind": "insar_monitor_job", "job_id": job_id,
        "parent_job_kind": record["kind"], "product_kind": product["kind"],
        "job_directory": str(directory), "product_index": product_index,
        "job_record_sha256": _sha256(directory / "job.json"),
        "job_result_sha256": inventory["result_sha256"],
        "pipeline_receipt_sha256": inventory["pipeline_receipt_sha256"],
        "data_sha256": product_inventory["data_sha256"],
        "receipt_sha256": product_inventory["receipt_sha256"],
        "geometry_time_contract_sha256": product_inventory["geometry_time_contract"]["sha256"],
        "geometry_assets": _geometry_assets(product_directory, output_directory, product, source_request, contract),
        "validation_protocol": source_request.get("validation_protocol")}
    if product["kind"] == "ps":
        import h5py
        data_path = product_directory / "result.h5"
        with h5py.File(data_path, "r") as handle:
            raw = handle.attrs.get("manifest_json")
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        metadata = json.loads(str(raw))
        descriptor["engine"] = {"name": metadata.get("engine"), "version": metadata.get("engine_version"),
                                 "sha256": metadata.get("engine_sha256")}
    else:
        receipt = read_json(product_directory / "run.json")
        engine = receipt.get("engine", {})
        descriptor["engine"] = {"name": engine.get("id"), "version": engine.get("version"),
                                 "sha256": engine.get("sha256")}
    return descriptor


def _sha256(path: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_desktop_comparison(directory: Path, specification: dict) -> dict:
    """Create descriptors and run comparison inside the isolated worker process."""
    if (specification.get("schema_version") != "insar-desktop-comparison-job/1"
            or specification.get("kind") != "comparison"):
        raise ValueError("Unsupported local desktop comparison request")
    queue_root = directory.parent
    candidate_selection = specification.get("candidate")
    reference_selection = specification.get("reference")
    if not isinstance(candidate_selection, dict) or not isinstance(reference_selection, dict):
        raise ValueError("Desktop comparison job is missing its selected product identities")
    candidate = completed_product_descriptor(queue_root, candidate_selection.get("job_id"),
                                             candidate_selection.get("product_index"))
    candidate_kind = candidate["product_kind"]
    if candidate_kind == "ps":
        if reference_selection.get("source_kind") != "independent_ps_reference":
            raise ValueError("A PS candidate requires an independent PS reference descriptor")
        reference = reference_selection
        profile = "PS_PRODUCT_NUMERICAL/1"
    elif candidate_kind == "sbas":
        if isinstance(reference_selection, dict) and reference_selection.get("source_kind") == "external_sbas_reference":
            reference = reference_selection
        else:
            reference = completed_product_descriptor(queue_root, reference_selection.get("job_id"),
                                                     reference_selection.get("product_index"))
            if (reference.get("product_kind") != "sbas"
                    or (candidate["job_id"] == reference["job_id"]
                        and candidate["product_index"] == reference["product_index"])):
                raise ValueError("SBAS candidate and reference must be distinct completed SBAS products")
        profile = "SBAS_PRODUCT_NUMERICAL/1"
    else:
        raise ValueError("Desktop comparisons support completed native PS or SBAS candidates")
    if candidate.get("engine") is None or reference.get("engine") is None:
        raise ValueError("Selected products do not expose a verified engine identity")
    request = {"schema_version": "insar-comparison-request/1", "profile": profile,
        "candidate": candidate, "reference": reference,
        "policy": specification.get("policy"), "plan": specification.get("plan"),
        "validation_protocol_sha256": (candidate.get("validation_protocol") or {}).get("protocol_sha256")}
    request_path = directory / "comparison-request.json"
    atomic_json(request_path, request)
    report_directory = directory.parent.parent / "comparison-reports"
    outcome = run_comparison_request(request_path, report_directory)
    report = outcome["report"]
    return {"filename": Path(outcome["path"]).name, "report_sha256": report["report_sha256"],
            "decision": report["decision"], "profile": report["profile"]}
