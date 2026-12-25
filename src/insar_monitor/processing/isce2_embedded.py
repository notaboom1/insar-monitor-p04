"""New worker adapter for insar-monitor-p04's prepared-input contract.

Copy this file to ``insar_monitor/processing/isce2_embedded.py`` after installing
the isce2-s1 module. Keep the existing ISCE2 topsStack adapter as a reference.
This adapter performs no HTTP work, downloads, subprocesses or science promotion.
"""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import re

import numpy as np
import tifffile

from isce2_s1 import __version__
from isce2_s1.errors import ProcessingError
from isce2_s1.geometry import RegularDEM
from isce2_s1.pipeline import PairConfig
from isce2_s1.runtime import Deadline, check_cancelled, sha256_file, write_json
from isce2_s1.safe import read_safe
from isce2_s1.stack import process_stack

IMPLEMENTED = True
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class EmbeddedAdapterError(ProcessingError):
    """Stable host admission or source-binding failure."""


def _reject(code, message):
    raise EmbeddedAdapterError(code, message)


def preparation_digest(manifest):
    """The exact canonicalization used by host preprocessing.prepare_inputs."""
    try:
        body = {key: value for key, value in manifest.items() if key != "preparation_id"}
        raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (AttributeError, TypeError, ValueError) as exc:
        raise EmbeddedAdapterError("PREPARATION_NOT_CANONICAL", "Preparation must contain finite JSON data") from exc
    return hashlib.sha256(raw).hexdigest()


def _utc(text):
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Missing timezone")
        return value.astimezone(timezone.utc)
    except (AttributeError, TypeError, ValueError) as exc:
        raise EmbeddedAdapterError("ACQUISITION_TIME_INVALID", "Preparation times must be timezone-aware UTC instants") from exc


def _json_value(value):
    return json.loads(json.dumps(value, allow_nan=False))


def validate_preparation(manifest, *, config, export_mintpy, expected_build_digest):
    if not isinstance(manifest, dict) or (manifest.get("schema_version") != "1.0"
            or manifest.get("kind") != "SAR_INPUT_PREPARATION_MANIFEST_NOT_PROCESSED"
            or manifest.get("status") != "INPUTS_VERIFIED"
            or manifest.get("processing_executed") is not False
            or manifest.get("scientific_readiness") != "NOT_VALIDATED"):
        _reject("PREPARATION_NOT_VERIFIED", "Expected the host's intact, unprocessed INPUTS_VERIFIED preparation")
    if manifest.get("preparation_id") != preparation_digest(manifest):
        _reject("PREPARATION_ID_MISMATCH", "Preparation content changed after hashing")
    engine = manifest.get("engine")
    if not isinstance(engine, dict) or engine.get("name") != "isce2-s1" or engine.get("version") != __version__:
        _reject("ENGINE_MISMATCH", "Regenerate preparation for the installed isce2-s1 version")
    if (not isinstance(expected_build_digest, str) or not _SHA256.fullmatch(expected_build_digest)
            or engine.get("build_digest") != expected_build_digest):
        _reject("ENGINE_BUILD_MISMATCH", "Preparation must match the host-pinned module release digest")
    if not isinstance(config, PairConfig):
        _reject("CONFIG_INVALID", "config must be an isce2_s1.pipeline.PairConfig")
    config.validate()
    if type(export_mintpy) is not bool:
        _reject("CONFIG_INVALID", "export_mintpy must be a Boolean")
    parameters = manifest.get("parameters")
    if not isinstance(parameters, dict) or set(parameters) - {"isce2_s1", "export_mintpy", "connections"}:
        _reject("PARAMETERS_UNSUPPORTED", "Prepare explicit isce2_s1, export_mintpy and connections parameters")
    if parameters.get("isce2_s1") != _json_value(asdict(config)) or parameters.get("export_mintpy") is not export_mintpy:
        _reject("PARAMETERS_MISMATCH", "Worker configuration differs from the prepared processing parameters")
    connections = parameters.get("connections")
    if type(connections) is not int or connections < 1:
        _reject("NETWORK_CONFIGURATION_REQUIRED", "Declare a positive temporal-neighbour connections count")
    if config.selected_bursts is not None:
        _reject("PREPARED_SCOPE_MISMATCH", "Stage and prepare the complete intended burst layout; this adapter does not silently subset it")
    acquisitions = manifest.get("acquisitions")
    if not isinstance(acquisitions, list) or len(acquisitions) < 2 or not all(isinstance(a, dict) for a in acquisitions):
        _reject("STACK_TOO_SMALL", "At least two verified acquisitions are required")
    ids = [a.get("acquisition_id") for a in acquisitions]
    if any(not isinstance(value, str) or not value for value in ids) or len(set(ids)) != len(ids):
        _reject("ACQUISITION_ID_INVALID", "Acquisition identifiers must be unique, nonempty strings")
    if any(not isinstance(a.get("scene_id"), str) or not a["scene_id"] for a in acquisitions):
        _reject("SCENE_ID_INVALID", "Prepared acquisitions need explicit nonempty scene identifiers")
    master = manifest.get("master_selection", {}).get("master_acquisition_id")
    if master not in ids:
        _reject("MASTER_NOT_IN_STACK", "Prepared master must be one of these acquisitions")
    dem = manifest.get("dem")
    if (not isinstance(dem, dict) or dem.get("height_reference") != "ELLIPSOIDAL_H"
            or dem.get("height_units") != "m" or manifest.get("expected_height_reference") != "ELLIPSOIDAL_H"
            or manifest.get("height_conversion") != "NONE" or manifest.get("geoid") is not None):
        _reject("DEM_CONVERSION_REQUIRED", "Perform and prepare an explicit WGS84 ellipsoidal DEM conversion before this worker")
    datum = re.sub(r"[^A-Z0-9]", "", str(dem.get("vertical_datum", "")).upper())
    if datum not in {"WGS84", "WGS84ELLIPSOID", "EPSG4979"}:
        _reject("DEM_DATUM_UNSUPPORTED", "Declare the WGS84 ellipsoid as the DEM vertical datum")
    masks = manifest.get("masks")
    if not isinstance(masks, list) or not any(isinstance(m, dict) and m.get("purpose") == "VALID_SAMPLE" for m in masks):
        _reject("MASK_REQUIRED", "The existing host contract requires an explicit VALID_SAMPLE raster mask")
    return acquisitions, master, connections


def _fingerprint(path, cache, cancelled):
    path = Path(path).resolve(strict=True)
    if path in cache:
        return cache[path]
    before = path.stat()
    if not path.is_file():
        _reject("ASSET_NOT_FILE", "Input must be a regular file")
    digest = sha256_file(path, cancelled=cancelled)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        _reject("INPUT_CHANGED", "Input changed while hashing")
    item = {"path": str(path), "size_bytes": after.st_size, "sha256": digest, "mtime_ns": after.st_mtime_ns}
    cache[path] = item
    return item


def _asset(asset, root, cache, cancelled, *, kind=None):
    if not isinstance(asset, dict) or (kind and asset.get("kind") != kind):
        _reject("ASSET_INVALID", "Prepared asset type is missing or incorrect")
    text = asset.get("relative_path")
    if not isinstance(text, str):
        _reject("ASSET_PATH_INVALID", "Prepared assets need portable relative paths")
    relative = PurePosixPath(text)
    if relative.is_absolute() or not relative.parts or "\\" in text or any(p in {".", ".."} or ":" in p for p in relative.parts):
        _reject("ASSET_PATH_INVALID", "Prepared asset path escapes its root or uses nonportable syntax")
    try:
        path = root.joinpath(*relative.parts).resolve(strict=True)
    except OSError as exc:
        raise EmbeddedAdapterError("ASSET_MISSING", "A prepared local asset is missing or inaccessible") from exc
    if root not in path.parents:
        _reject("ASSET_PATH_OUTSIDE_ROOT", "Prepared asset resolves outside asset_root")
    size, digest = asset.get("size_bytes"), asset.get("sha256")
    if (type(size) is not int or size <= 0 or not isinstance(digest, str) or not _SHA256.fullmatch(digest)
            or asset.get("verified_size_bytes") != size or asset.get("verified_sha256") != digest):
        _reject("ASSET_NOT_VERIFIED", "Asset lacks the host's verified size and SHA-256 fields")
    actual = _fingerprint(path, cache, cancelled)
    if actual["size_bytes"] != size or actual["sha256"] != digest:
        _reject("ASSET_CHANGED", "Prepared input bytes no longer match their recorded size/hash")
    return path


def _raster(path, declared_grid, declared_nodata, memory_limit_mb):
    """Validate the host GeoTIFF grid and return source-order raster metadata."""
    try:
        with tifffile.TiffFile(path) as file:
            if len(file.pages) != 1:
                _reject("RASTER_UNSUPPORTED", "Expected one GeoTIFF image page")
            page = file.pages[0]
            tags = page.tags
            if 34264 in tags or any(key not in tags for key in (33550, 33922, 34735, 42113)):
                _reject("RASTER_UNSUPPORTED", "Use an axis-aligned geographic GeoTIFF with NoData")
            scale, tie = tuple(tags[33550].value), tuple(tags[33922].value)
            raw = tuple(tags[34735].value)
            keys = {raw[i]: raw[i + 3] for i in range(4, len(raw), 4) if raw[i + 1] == 0 and raw[i + 2] == 1}
            if (keys.get(1024) != 2 or keys.get(2048) != 4326 or keys.get(1025) not in {1, 2}
                    or len(tie) != 6 or tuple(tie[:3]) != (0., 0., 0.) or min(scale[:2]) <= 0):
                _reject("RASTER_UNSUPPORTED", "Use an unrotated EPSG:4326 grid with explicit pixel convention")
            transform = [tie[3], scale[0], 0., tie[4], 0., -scale[1]]
            if (not isinstance(declared_grid, dict) or declared_grid.get("crs", "").upper() != "EPSG:4326"
                    or declared_grid.get("width") != page.imagewidth or declared_grid.get("height") != page.imagelength
                    or len(declared_grid.get("geotransform", [])) != 6
                    or not np.allclose(transform, declared_grid["geotransform"], rtol=0, atol=1e-10)):
                _reject("RASTER_GRID_MISMATCH", "Actual GeoTIFF grid differs from the preparation")
            nodata = float(str(tags[42113].value).rstrip("\x00"))
            if not math.isfinite(nodata) or not math.isclose(nodata, float(declared_nodata), rel_tol=0, abs_tol=1e-12):
                _reject("RASTER_NODATA_MISMATCH", "Actual GeoTIFF NoData differs from the preparation")
            if page.imagewidth * page.imagelength * 32 > memory_limit_mb * 1024**2:
                _reject("DEM_MEMORY_BUDGET", "Prepare a smaller DEM/mask extent for the selected memory budget")
            return {"pixel_type": keys[1025], "width": page.imagewidth, "height": page.imagelength,
                    "geotransform": transform, "nodata": nodata}
    except EmbeddedAdapterError:
        raise
    except (OSError, KeyError, TypeError, ValueError, IndexError) as exc:
        raise EmbeddedAdapterError("RASTER_INVALID", "Unsupported or invalid prepared raster metadata") from exc


def _terrain(manifest, dem_path, root, cache, config, cancelled):
    declared = manifest["dem"]
    dem_asset = _asset(declared.get("asset"), root, cache, cancelled, kind="DEM")
    if _fingerprint(dem_path, cache, cancelled)["sha256"] != cache[dem_asset]["sha256"]:
        _reject("DEM_BINDING_MISMATCH", "Supplied DEM is not the prepared DEM asset")
    metadata = _raster(dem_path, declared.get("grid"), declared.get("nodata"), config.memory_limit_mb)
    terrain = RegularDEM.load(dem_path, height_reference="ELLIPSOIDAL_H")
    keep = np.isfinite(terrain.heights)
    records = []
    for mask in manifest["masks"]:
        check_cancelled(cancelled)
        if not isinstance(mask, dict) or mask.get("purpose") not in {"VALID_SAMPLE", "WATER", "GEOMETRIC_SUPPORT", "USER_EXCLUSION"}:
            _reject("MASK_UNSUPPORTED", "Unsupported prepared mask purpose")
        values = mask.get("values")
        if (not isinstance(values, dict) or set(values) != {"valid", "invalid", "nodata"}
                or any(type(value) is not int for value in values.values()) or len(set(values.values())) != 3
                or not mask.get("exclusion_reasons") or mask.get("grid") != declared.get("grid")):
            _reject("MASK_SEMANTICS_INVALID", "Mask values/grid/exclusion reasons do not match the host contract")
        path = _asset(mask.get("asset"), root, cache, cancelled, kind="MASK")
        mask_metadata = _raster(path, mask["grid"], values["nodata"], config.memory_limit_mb)
        if mask_metadata["pixel_type"] != metadata["pixel_type"]:
            _reject("MASK_GRID_MISMATCH", "Mask and DEM pixel conventions differ")
        raster = tifffile.imread(path)
        if raster.shape != terrain.heights.shape or np.iscomplexobj(raster) or not np.isin(raster, list(values.values())).all():
            _reject("MASK_VALUES_INVALID", "Mask contains undeclared values or an unsupported band layout")
        # These supported GeoTIFFs have north-to-south rows. RegularDEM normalizes
        # latitude to ascending order; apply the same transformation to masks.
        accepted = (raster == values["valid"])[::-1]
        keep &= accepted
        records.append({"purpose": mask["purpose"], "asset_identifier": mask["asset"].get("identifier"),
                        "sha256": cache[path]["sha256"], "accepted_cells": int(accepted.sum()),
                        "parameters": mask.get("parameters", {}), "exclusion_reasons": mask["exclusion_reasons"],
                        "rule": "All four DEM interpolation-support cells must be valid"})
    if not keep.any():
        _reject("MASK_NO_SUPPORT", "Prepared masks remove all DEM support")
    terrain = RegularDEM(terrain.latitudes, terrain.longitudes, np.where(keep, terrain.heights, np.nan))
    return terrain, records


def _match_safe(acquisition, entry, root, cache, config, cancelled):
    aid = acquisition["acquisition_id"]
    if not isinstance(entry, dict) or set(entry) != {"safe", "orbit"}:
        _reject("ACQUISITION_PATHS_INVALID", "Each acquisition needs exactly safe and precise orbit paths")
    safe = Path(entry["safe"]).resolve(strict=True)
    orbit_path = Path(entry["orbit"]).resolve(strict=True)
    swath = read_safe(safe, swath=config.swath, polarization=config.polarization, orbit_file=orbit_path)
    expected_platform = "Sentinel-1" + swath.platform[-1]
    actual = (expected_platform, swath.mode, swath.direction, swath.relative_orbit, swath.swath, swath.polarization)
    declared = tuple(acquisition.get(key) for key in ("platform", "mode", "direction", "relative_orbit", "swath", "polarization"))
    if actual != declared:
        _reject("SAFE_METADATA_MISMATCH", "SAFE satellite/mode/orbit/pass/subswath/polarization differs from preparation")
    start, stop = _utc(acquisition.get("start_utc")), _utc(acquisition.get("stop_utc"))
    if (stop <= start or start.strftime("%Y%m%dT%H%M%S") != swath.acquisition_id
            or _utc(swath.acquisition_instant_utc) != start):
        _reject("SAFE_TIME_MISMATCH", "SAFE acquisition time differs from the prepared epoch")
    if any(b.sensing_start < start.timestamp() - b.azimuth_interval or b.sensing_stop > stop.timestamp() + b.azimuth_interval for b in swath.bursts):
        _reject("SAFE_TIME_MISMATCH", "Prepared acquisition interval does not contain the selected SAFE burst grid")
    layout = acquisition.get("burst_layout")
    if (not isinstance(layout, list) or not all(isinstance(value, str) and value for value in layout)
            or len(layout) != len(swath.bursts) or len(set(layout)) != len(layout)):
        _reject("BURST_LAYOUT_MISMATCH", "Prepared ordered burst layout must cover this entire staged SAFE selection")
    assets = acquisition.get("assets")
    if not isinstance(assets, list) or not assets:
        _reject("ASSET_INVALID", "Acquisition has no verified assets")
    for asset in assets:
        _asset(asset, root, cache, cancelled)
    slc_assets = [asset for asset in assets if asset.get("kind") == "SLC_BURST"]
    if sorted(a.get("burst_id", "") for a in slc_assets) != sorted(layout):
        _reject("BURST_ASSET_MISMATCH", "Prepared SLC assets must exactly cover the declared burst identifiers")
    from isce2_s1.archive_safe_reader import ArchiveMember
    if isinstance(swath.annotation, ArchiveMember):
        _fingerprint(safe, cache, cancelled)
        manifest = swath.annotation.archive.manifest
    else:
        manifest = safe / "manifest.safe"
    sources = [(manifest, "MANIFEST"), (swath.annotation, "ANNOTATION")]
    sources.extend((path, "SLC_BURST") for path in sorted({b.measurement for b in swath.bursts}))
    for path, kind in sources:
        digest = (path.sha256(cancelled=cancelled) if isinstance(path, ArchiveMember)
                  else _fingerprint(path, cache, cancelled)["sha256"])
        candidates = [a for a in assets if a.get("kind") == kind and a.get("sha256") == digest]
        if not candidates:
            _reject("STAGED_SAFE_NOT_BOUND", "Consumed SAFE bytes differ from prepared assets; prepare the assembled SAFE explicitly")
        if kind == "SLC_BURST" and any(a.get("sha256") != digest for a in slc_assets):
            _reject("STAGED_SAFE_NOT_BOUND", "Individual burst files cannot attest a newly assembled TIFF by filename alone")
    if not swath.orbit_source.startswith("AUX_POEORB:"):
        _reject("PRECISE_ORBIT_REQUIRED", "The existing host contract requires an actual POEORB EOF")
    return {"safe": str(safe), "orbit": str(orbit_path)}, swath, start, stop


def execute_embedded_stack(preparation_manifest, *, acquisition_paths, asset_root,
                           dem_file, work_directory, config: PairConfig,
                           expected_build_digest: str, export_mintpy=False,
                           progress=None, cancelled=None):
    """Run the embedded stack after binding prepared assets to consumed bytes.

    expected_build_digest comes from the host's trusted release configuration,
    normally the distributed module wheel hash. It must not be copied blindly
    out of an untrusted request. The adapter compares this release identity; it
    does not reconstruct an installed wheel hash from extracted package files.
    """
    acquisitions, master, connections = validate_preparation(preparation_manifest, config=config,
        export_mintpy=export_mintpy, expected_build_digest=expected_build_digest)
    if not isinstance(acquisition_paths, dict) or set(acquisition_paths) != {a["acquisition_id"] for a in acquisitions}:
        _reject("ACQUISITION_PATHS_MISMATCH", "Supply exactly the prepared acquisition IDs, with no extra epochs")
    root = Path(asset_root).resolve(strict=True)
    if not root.is_dir():
        _reject("ASSET_ROOT_INVALID", "asset_root must be a directory")
    work = Path(work_directory).resolve()
    if work == root or root in work.parents or work in root.parents:
        _reject("WORK_SOURCE_OVERLAP", "Work directory must be separate from the prepared asset tree")
    if work.exists() and (not work.is_dir() or any(work.iterdir())):
        _reject("WORK_DIRECTORY_NOT_EMPTY", "Use a new or empty work directory")
    deadline = Deadline(cancelled, config.timeout_seconds)
    check_cancelled(deadline)
    cache = {}
    terrain, mask_records = _terrain(preparation_manifest, Path(dem_file).resolve(strict=True), root, cache, config, deadline)
    orbits = preparation_manifest.get("orbits")
    if not isinstance(orbits, list) or not orbits:
        _reject("PRECISE_ORBIT_REQUIRED", "Preparation contains no precise orbit records")
    orbit_records = {}
    for record in orbits:
        if not isinstance(record, dict) or record.get("orbit_type") not in {"POEORB", "PRECISE"}:
            _reject("PRECISE_ORBIT_REQUIRED", "Preparation contains a non-precise orbit record")
        path = _asset(record.get("asset"), root, cache, deadline, kind="ORBIT")
        identifier = record["asset"].get("identifier")
        if not identifier or identifier in orbit_records:
            _reject("ORBIT_IDENTIFIER_INVALID", "Prepared orbit identifiers must be unique")
        orbit_records[identifier] = (record, path)
    inputs, bindings, dates = [], [], {}
    for acquisition in acquisitions:
        check_cancelled(deadline)
        aid = acquisition["acquisition_id"]
        item, swath, start, stop = _match_safe(acquisition, acquisition_paths[aid], root, cache, config, deadline)
        orbit_digest = _fingerprint(item["orbit"], cache, deadline)["sha256"]
        matched = []
        for orbit_id in acquisition.get("compatible_orbit_ids", []):
            if orbit_id not in orbit_records:
                _reject("ORBIT_BINDING_MISMATCH", "Compatible orbit ID is absent from prepared orbit records")
            record, path = orbit_records[orbit_id]
            if (cache[path]["sha256"] == orbit_digest and record.get("platform") == acquisition["platform"]
                    and _utc(record.get("valid_from_utc")) <= start and _utc(record.get("valid_to_utc")) >= stop):
                matched.append(orbit_id)
        if not matched:
            _reject("ORBIT_BINDING_MISMATCH", "Supplied EOF is not a compatible, hash-matching prepared orbit")
        date = start.strftime("%Y%m%d")
        if date in dates.values():
            _reject("DATE_DUPLICATE", "Assemble same-date slices before preparing the stack")
        dates[aid] = date
        inputs.append(item)
        bindings.append({"acquisition_id": aid, "scene_id": acquisition.get("scene_id"),
                         "date": date, "absolute_orbit": swath.absolute_orbit,
                         "platform": acquisition["platform"], "compatible_orbit_ids_used": matched,
                         "burst_layout": acquisition["burst_layout"], "safe": item["safe"]})
    record = {"schema_version": "1.0", "kind": "EMBEDDED_ISCE2_S1_HOST_EXECUTION_NOT_SCIENCE_ACCEPTED",
              "preparation_id": preparation_manifest["preparation_id"], "engine": dict(preparation_manifest["engine"]),
              "engine_release_digest_binding": "MATCHED_HOST_PIN; host validates installation provenance",
              "master_acquisition_id": master, "reference_date": dates[master],
              "acquisition_dates": dates, "acquisitions": bindings, "masks_applied": mask_records,
              "prepared_parameters": preparation_manifest["parameters"],
              "source_fingerprints": list(cache.values()), "scientific_readiness": "NOT_VALIDATED",
              "scientific_acceptance": False, "status": "IN_PROGRESS"}
    try:
        result = process_stack(inputs, terrain, work, reference_date=dates[master], connections=connections,
                               config=config, export_mintpy=export_mintpy, progress=progress, cancelled=deadline)
        if (not isinstance(result, dict) or result.get("status") != "COMPLETED"
                or result.get("scientific_acceptance") is not False):
            _reject("ENGINE_RESULT_INVALID", "Embedded engine did not return a completed, unaccepted stack record")
        for fingerprint in cache.values():
            check_cancelled(deadline)
            path = Path(fingerprint["path"])
            if path.stat().st_size != fingerprint["size_bytes"] or sha256_file(path, cancelled=deadline) != fingerprint["sha256"]:
                _reject("INPUT_CHANGED", "A prepared input changed while the embedded engine was running")
        record["status"] = "COMPLETED"
        record["engine_manifest"] = result.get("manifest_path")
        record["exports"] = result.get("exports", {})
        record["embedded_result"] = result
        write_json(work / "embedded-host-execution.json", record)
        return record
    except Exception as exc:
        record["status"] = "CANCELLED" if getattr(exc, "code", None) == "CANCELLED" else "FAILED"
        record["error"] = {"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)}
        if work.is_dir():
            write_json(work / "embedded-host-execution.json", record)
        raise
