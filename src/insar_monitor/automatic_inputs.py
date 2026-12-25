"""Explicit, bounded retrieval of SAFE processing auxiliaries."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .orbits import fetch_precise_orbit
from .provenance import atomic_json


class AutomaticInputError(RuntimeError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def _sha256_file(path: Path, *, limit: int = 64 * 1024**2) -> str:
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)() or not path.is_file():
        raise AutomaticInputError("AUTO_ORBIT_INPUT_INVALID", "Automatic orbit input is missing, linked or not a file")
    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            total += len(block)
            if total > limit:
                raise AutomaticInputError("AUTO_ORBIT_INPUT_LIMIT", "Automatic orbit input exceeds its size limit")
            digest.update(block)
    return digest.hexdigest()


def _safe_root_is_valid(root: Path) -> Path:
    _reject_linked_path(root)
    if root.is_symlink() or getattr(root, "is_junction", lambda: False)() or not root.is_dir():
        raise AutomaticInputError("AUTO_ORBIT_CACHE_INVALID", "Automatic orbit cache must be a real directory")
    resolved = root.resolve(strict=True)
    current = Path(resolved.anchor)
    for part in resolved.parts[1:]:
        current /= part
        if current.is_symlink() or getattr(current, "is_junction", lambda: False)():
            raise AutomaticInputError("AUTO_ORBIT_CACHE_INVALID", "Automatic orbit cache cannot traverse a link or junction")
    return resolved


def _reject_linked_path(path: Path) -> None:
    absolute = Path(os.path.abspath(path))
    current = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        current /= part
        if current.is_symlink() or getattr(current, "is_junction", lambda: False)():
            raise AutomaticInputError("AUTO_ORBIT_CACHE_INVALID", "Automatic orbit cache cannot traverse a link or junction")


def _span(swath):
    start = min(burst.sensing_start for burst in swath.bursts)
    stop = max(burst.sensing_stop for burst in swath.bursts)
    return (datetime.fromtimestamp(start, timezone.utc), datetime.fromtimestamp(stop, timezone.utc))


def _safe_identity(safe_path: str, swath) -> dict[str, Any]:
    safe = Path(safe_path).resolve(strict=True)
    from isce2_s1.archive_safe_reader import ArchiveMember
    if isinstance(swath.annotation, ArchiveMember):
        archive = swath.annotation.archive
        if safe != archive.path or archive.manifest.entry.size > 16 * 1024**2:
            raise AutomaticInputError("AUTO_ORBIT_INPUT_INVALID", "Unexpected SAFE ZIP or oversized manifest")
        start, stop = _span(swath)
        return {"safe_path": str(safe), "acquisition_id": swath.acquisition_id,
                "platform": swath.platform, "manifest_sha256": archive.manifest.sha256(),
                "annotation_source": swath.annotation.source(), "annotation_sha256": swath.annotation.sha256(),
                "start_utc": start.isoformat(), "stop_utc": stop.isoformat()}
    manifest = safe / "manifest.safe"
    annotation = Path(swath.annotation).resolve(strict=True)
    if not annotation.is_relative_to(safe):
        raise AutomaticInputError("AUTO_ORBIT_SAFE_ESCAPE", "SAFE annotation resolves outside its SAFE directory")
    start, stop = _span(swath)
    return {"safe_path": str(safe), "acquisition_id": swath.acquisition_id,
        "platform": swath.platform, "manifest_sha256": _sha256_file(manifest, limit=16 * 1024**2),
        "annotation_path": str(annotation), "annotation_sha256": _sha256_file(annotation, limit=32 * 1024**2),
        "start_utc": start.isoformat(), "stop_utc": stop.isoformat()}


def _read_manifest(path: Path) -> dict[str, Any]:
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)() or not path.is_file():
        raise AutomaticInputError("AUTO_ORBIT_MANIFEST_INVALID", "Automatic POEORB manifest is missing or linked")
    if path.stat().st_size > 8 * 1024**2:
        raise AutomaticInputError("AUTO_ORBIT_MANIFEST_INVALID", "Automatic POEORB manifest is too large")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AutomaticInputError("AUTO_ORBIT_MANIFEST_INVALID", "Automatic POEORB manifest is unreadable") from exc
    if (type(value) is not dict or value.get("schema_version") != "insar-automatic-poeorb-manifest/1"
            or type(value.get("entries")) is not list):
        raise AutomaticInputError("AUTO_ORBIT_MANIFEST_INVALID", "Automatic POEORB manifest has an unsupported schema")
    return value


def _orbit_entry_paths(entry: dict[str, Any], cache_root: Path) -> tuple[Path, Path]:
    try:
        orbit_value, archive_value = Path(entry["eof_path"]), Path(entry["archive_path"])
        _reject_linked_path(orbit_value)
        _reject_linked_path(archive_value)
        orbit = orbit_value.resolve(strict=True)
        archive = archive_value.resolve(strict=True)
    except (KeyError, OSError, TypeError) as exc:
        raise AutomaticInputError("AUTO_ORBIT_MANIFEST_INVALID", "POEORB receipt paths are missing") from exc
    root = cache_root.resolve(strict=True)
    if (not orbit.is_relative_to(root) or not archive.is_relative_to(root)
            or orbit.is_symlink() or archive.is_symlink()
            or getattr(orbit, "is_junction", lambda: False)()
            or getattr(archive, "is_junction", lambda: False)()):
        raise AutomaticInputError("AUTO_ORBIT_MANIFEST_INVALID", "POEORB receipt paths escape the job cache")
    return orbit, archive


def _verify_fetch_receipt(receipt: Any, *, platform: str, identity: dict[str, Any],
                         eof_sha256: str, archive_sha256: str,
                         eof_path: Path | None = None, archive_path: Path | None = None) -> None:
    if type(receipt) is not dict:
        raise AutomaticInputError("AUTO_ORBIT_RECEIPT_INVALID", "POEORB receipt must be a JSON object")
    selected = receipt.get("selected")
    requested = receipt.get("requested_interval_utc")
    try:
        valid_from = datetime.fromisoformat(selected["valid_from_utc"])
        valid_to = datetime.fromisoformat(selected["valid_to_utc"])
        requested_start = datetime.fromisoformat(requested["start"])
        requested_stop = datetime.fromisoformat(requested["stop"])
        safe_start = datetime.fromisoformat(identity["start_utc"])
        safe_stop = datetime.fromisoformat(identity["stop_utc"])
    except (KeyError, TypeError, ValueError) as exc:
        raise AutomaticInputError("AUTO_ORBIT_RECEIPT_INVALID", "POEORB receipt interval is incomplete") from exc
    if (receipt.get("schema_version") != "insar-precise-orbit-receipt/1"
            or receipt.get("status") != "POEORB_VERIFIED" or receipt.get("provider") != "ESA_STEP"
            or receipt.get("platform") != platform or selected.get("orbit_type") != "POEORB"
            or requested_start.utcoffset() != timezone.utc.utcoffset(requested_start)
            or requested_stop.utcoffset() != timezone.utc.utcoffset(requested_stop)
            or valid_from.utcoffset() != timezone.utc.utcoffset(valid_from)
            or valid_to.utcoffset() != timezone.utc.utcoffset(valid_to)
            or requested_start.astimezone(timezone.utc) != safe_start.astimezone(timezone.utc)
            or requested_stop.astimezone(timezone.utc) != safe_stop.astimezone(timezone.utc)
            or valid_from.astimezone(timezone.utc) > safe_start.astimezone(timezone.utc)
            or valid_to.astimezone(timezone.utc) < safe_stop.astimezone(timezone.utc)
            or receipt.get("eof_sha256") != eof_sha256
            or receipt.get("archive_sha256") != archive_sha256
            or (eof_path is not None and eof_path.name != selected.get("filename", "").removesuffix(".zip"))
            or (archive_path is not None and archive_path.name != selected.get("filename"))):
        raise AutomaticInputError("AUTO_ORBIT_RECEIPT_INVALID", "POEORB receipt does not bind the requested SAFE interval and verified files")


def verify_auto_orbit_manifest(specification: dict[str, Any], manifest_path: Path | str,
                               *, expected_sha256: str | None = None) -> dict[str, Any]:
    """Verify cached orbit provenance against the immutable job request and SAFE metadata."""
    from .processing.native_pipeline import _canonical_sha256, validate_native_job

    normalized = validate_native_job(specification, allow_missing_esd_prior=True)
    if normalized.get("auto_fetch_precise_orbits") is not True or normalized.get("validation_protocol") is not None:
        raise AutomaticInputError("AUTO_ORBIT_REQUEST_INVALID", "Manifest verification requires an unbound auto-POEORB SAFE request")
    path = Path(manifest_path).absolute()
    raw_sha = _sha256_file(path, limit=8 * 1024**2)
    if expected_sha256 is not None and raw_sha != expected_sha256:
        raise AutomaticInputError("AUTO_ORBIT_MANIFEST_CHANGED", "Automatic POEORB manifest hash changed")
    manifest = _read_manifest(path)
    if manifest.get("request_sha256") != _canonical_sha256(normalized):
        raise AutomaticInputError("AUTO_ORBIT_REQUEST_MISMATCH", "Automatic POEORB manifest belongs to a different SAFE request")

    expected_indices = [index for index, item in enumerate(normalized["acquisitions"]) if "orbit" not in item]
    entries = {entry.get("acquisition_index"): entry for entry in manifest["entries"]
        if type(entry) is dict and type(entry.get("acquisition_index")) is int}
    if len(entries) != len(manifest["entries"]) or sorted(entries) != expected_indices:
        raise AutomaticInputError("AUTO_ORBIT_MANIFEST_MISMATCH", "POEORB manifest does not cover exactly the acquisitions without explicit orbits")

    from isce2_s1.safe import read_safe
    pair = normalized["pair_config"]
    for index in expected_indices:
        item, entry = normalized["acquisitions"][index], entries[index]
        orbit, archive = _orbit_entry_paths(entry, path.parent)
        if (_sha256_file(orbit) != entry.get("eof_sha256")
                or _sha256_file(archive, limit=8 * 1024**2) != entry.get("archive_sha256")):
            raise AutomaticInputError("AUTO_ORBIT_BYTES_CHANGED", "A cached POEORB file differs from its recorded SHA-256")
        swath = read_safe(item["safe"], pair["swath"], pair["polarization"], orbit)
        identity = _safe_identity(item["safe"], swath)
        receipt = entry.get("fetch_receipt")
        _verify_fetch_receipt(receipt, platform=swath.platform, identity=identity,
            eof_sha256=entry.get("eof_sha256"), archive_sha256=entry.get("archive_sha256"),
            eof_path=orbit, archive_path=archive)
        if (entry.get("safe_identity") != identity or swath.acquisition_id != entry.get("acquisition_id")
                or swath.platform != entry.get("platform") or entry.get("eof_path") != str(orbit)
                or entry.get("archive_path") != str(archive)
                or entry.get("eof_sha256") != receipt.get("eof_sha256")
                or entry.get("archive_sha256") != receipt.get("archive_sha256")):
            raise AutomaticInputError("AUTO_ORBIT_SAFE_MISMATCH", "Cached POEORB no longer matches its SAFE and acquisition identity")
    return {"manifest": manifest, "manifest_sha256": raw_sha,
        "entry_count": len(manifest["entries"]), "acquisition_ids": [entry["acquisition_id"]
            for entry in sorted(manifest["entries"], key=lambda value: value["acquisition_index"])]}


def prepare_native_job_inputs(specification: dict[str, Any], auxiliary_directory: Path | str, *,
                              confirmed: bool, cancelled: Callable[[], bool] | None = None,
                              progress: Callable[[dict[str, Any]], None] | None = None,
                              fetcher: Callable[..., dict[str, Any]] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Resolve explicitly requested POEORB inputs and return the engine specification."""
    if confirmed is not True:
        raise AutomaticInputError("ORBIT_CONFIRMATION_REQUIRED", "Explicit confirmation is required before ESA POEORB access")
    from .processing.native_pipeline import _canonical_sha256, validate_native_job
    from isce2_s1.safe import read_safe

    normalized = validate_native_job(specification, allow_missing_esd_prior=True)
    if normalized.get("auto_fetch_precise_orbits") is not True:
        raise AutomaticInputError("AUTO_ORBIT_NOT_REQUESTED", "SAFE request did not opt in to automatic POEORB retrieval")
    if normalized.get("validation_protocol") is not None:
        raise AutomaticInputError("AUTO_ORBIT_PROTOCOL_CONFLICT", "Freeze exact POEORB inputs before binding a validation protocol")
    if len(normalized["acquisitions"]) > 32:
        raise AutomaticInputError("AUTO_ORBIT_ACQUISITION_LIMIT", "Automatic POEORB retrieval is limited to 32 acquisitions per job")

    cancelled = cancelled or (lambda: False)
    progress = progress or (lambda event: None)
    fetcher = fetcher or fetch_precise_orbit
    cache_root = Path(auxiliary_directory).absolute()
    if cache_root.exists():
        _safe_root_is_valid(cache_root)
    else:
        cache_root.mkdir(parents=True, exist_ok=False, mode=0o700)
        _safe_root_is_valid(cache_root)
    manifest_path = cache_root / "poeorb-manifest.json"
    if manifest_path.exists() or manifest_path.is_symlink():
        verified = verify_auto_orbit_manifest(normalized, manifest_path)
        manifest = verified["manifest"]
    else:
        entries = []
        pair = normalized["pair_config"]
        orbit_root = cache_root / "orbits"
        orbit_root.mkdir(mode=0o700, exist_ok=True)
        _safe_root_is_valid(orbit_root)
        for index, item in enumerate(normalized["acquisitions"]):
            if "orbit" in item:
                continue
            if cancelled():
                raise AutomaticInputError("ORBIT_CANCELLED", "POEORB retrieval was cancelled")
            preliminary = read_safe(item["safe"], pair["swath"], pair["polarization"],
                require_orbit_coverage=False)
            identity = _safe_identity(item["safe"], preliminary)
            start = datetime.fromisoformat(identity["start_utc"])
            stop = datetime.fromisoformat(identity["stop_utc"])
            destination = orbit_root / str(index)
            progress({"stage": "PREPARING_PRECISE_ORBIT", "acquisition": preliminary.acquisition_id,
                "acquisition_index": index, "total_acquisitions": len(normalized["acquisitions"]),
                "fraction": index / max(1, len(normalized["acquisitions"]))})
            receipt = fetcher(preliminary.platform, start, stop, destination, confirmed=True,
                cancelled=cancelled, progress=lambda event, acq=preliminary.acquisition_id:
                    progress({**event, "acquisition": acq}))
            orbit = Path(receipt.get("eof_path", "")).resolve(strict=True)
            archive = Path(receipt.get("archive_path", "")).resolve(strict=True)
            destination = destination.resolve(strict=True)
            if orbit.parent != destination or archive.parent != destination:
                raise AutomaticInputError("AUTO_ORBIT_RECEIPT_INVALID", "Fetched POEORB outputs escaped their acquisition cache")
            if (_sha256_file(orbit) != receipt.get("eof_sha256")
                    or _sha256_file(archive, limit=8 * 1024**2) != receipt.get("archive_sha256")):
                raise AutomaticInputError("AUTO_ORBIT_RECEIPT_INVALID", "Fetched POEORB files do not match their receipt hashes")
            _verify_fetch_receipt(receipt, platform=preliminary.platform, identity=identity,
                eof_sha256=receipt.get("eof_sha256"), archive_sha256=receipt.get("archive_sha256"),
                eof_path=orbit, archive_path=archive)
            verified_swath = read_safe(item["safe"], pair["swath"], pair["polarization"], orbit)
            verified_identity = _safe_identity(item["safe"], verified_swath)
            if verified_identity != identity or verified_swath.acquisition_id != preliminary.acquisition_id:
                raise AutomaticInputError("AUTO_ORBIT_SAFE_MISMATCH", "Downloaded POEORB changed SAFE acquisition identity or metadata")
            entries.append({"acquisition_index": index, "acquisition_id": preliminary.acquisition_id,
                "platform": preliminary.platform, "safe_identity": identity,
                "archive_path": str(archive), "archive_sha256": receipt["archive_sha256"],
                "eof_path": str(orbit), "eof_sha256": receipt["eof_sha256"],
                "fetch_receipt": receipt})
        manifest = {"schema_version": "insar-automatic-poeorb-manifest/1",
            "request_sha256": _canonical_sha256(normalized), "created_utc": datetime.now(timezone.utc).isoformat(),
            "provider": "ESA_STEP", "entries": entries,
            "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False}
        atomic_json(manifest_path, manifest)
        verified = verify_auto_orbit_manifest(normalized, manifest_path)
        manifest = verified["manifest"]

    updated = copy.deepcopy(normalized)
    for entry in manifest["entries"]:
        index = entry["acquisition_index"]
        updated["acquisitions"][index]["orbit"] = entry["eof_path"]
    if cancelled():
        raise AutomaticInputError("ORBIT_CANCELLED", "POEORB preparation was cancelled before native preflight")
    progress({"stage": "PRECISE_ORBIT_RESOLVED", "acquisition_count": len(manifest["entries"]),
        "manifest_sha256": verified["manifest_sha256"], "fraction": 1.0})
    return updated, verified
