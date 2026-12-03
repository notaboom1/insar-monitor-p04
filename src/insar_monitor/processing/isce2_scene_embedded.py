"""Worker integration for one geographic scene stack from prepared IW scopes.

Copy alongside isce2_embedded.py inside insar_monitor.processing. Each existing
single-swath preparation remains intact. No SAFE is synthesized, no verified
asset is rewritten, and no per-swath engine execution is duplicated here.
"""
from __future__ import annotations

from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path

import numpy as np

from isce2_s1.mosaic import GeoGrid, MosaicConfig
from isce2_s1.pipeline import PairConfig, _atmospheric_inputs
from isce2_s1.runtime import Deadline, check_cancelled, sha256_file, write_json
from isce2_s1.scene import process_scene_stack

from .isce2_embedded import (EmbeddedAdapterError, _asset, _fingerprint, _json_value,
    _match_safe, _reject, _terrain, _utc, validate_preparation)

IMPLEMENTED = True


def installed_scene_build_digest():
    """Return the trusted fingerprint a scene preparation must target.

    The value is computed from the installed processor files and runtime, so a
    submitted job cannot select its own expected engine identity.
    """
    from isce2_s1.acceptance import engine_fingerprint
    from psinsar.pipeline import _engine_digest
    host_root = Path(__file__).resolve().parents[1]
    host_paths = (
        Path(__file__).resolve(), Path(__file__).with_name("isce2_embedded.py").resolve(strict=True),
        host_root / "processing" / "native_pipeline.py", host_root / "processing" / "native_sbas_io.py",
        host_root / "processing" / "native_sbas_workflow.py", host_root / "processing" / "ps.py",
        host_root / "desktop_worker.py", host_root / "desktop.py")
    host_files = {}
    for path in host_paths:
        path = path.resolve(strict=True)
        host_files[path.relative_to(host_root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    body = {"schema_version": "insar-scene-host-build/1",
        "processor_fingerprint": engine_fingerprint()["sha256"],
        "ps_engine_fingerprint": _engine_digest(), "host_adapter_files": host_files}
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def scene_preparation_digest(record):
    try:
        body = {key: value for key, value in record.items() if key != "scene_preparation_id"}
        raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (AttributeError, TypeError, ValueError) as exc:
        raise EmbeddedAdapterError("SCENE_PREPARATION_CANONICAL", "Scene request must contain finite JSON data") from exc
    return hashlib.sha256(raw).hexdigest()


def _asset_identity(asset):
    if not isinstance(asset, dict):
        _reject("ASSET_INVALID", "Prepared terrain asset must be a mapping")
    return {key: asset.get(key) for key in ("kind", "size_bytes", "sha256", "verified_size_bytes", "verified_sha256")}


def _terrain_identity(preparation):
    dem = {key: value for key, value in preparation["dem"].items() if key != "asset"}
    dem["asset"] = _asset_identity(preparation["dem"].get("asset"))
    if any(not isinstance(mask, dict) for mask in preparation["masks"]):
        _reject("MASK_INVALID", "Every prepared mask must declare its asset and semantics")
    masks = [{**{key: value for key, value in mask.items() if key != "asset"},
              "asset": _asset_identity(mask.get("asset"))} for mask in preparation["masks"]]
    return {"dem": dem, "masks": sorted(masks, key=lambda item: json.dumps(item, sort_keys=True, allow_nan=False)),
            "height_conversion": preparation["height_conversion"], "geoid": preparation["geoid"],
            "expected_height_reference": preparation["expected_height_reference"]}


def _contracts(preparations, config, export_mintpy, expected_build_digest):
    if (not isinstance(preparations, dict) or not preparations
            or any(name not in {"IW1", "IW2", "IW3"} for name in preparations)):
        _reject("SCENE_PREPARATIONS", "Supply explicit IW1/IW2/IW3 preparation manifests")
    swaths = tuple(sorted(preparations))
    records, terrain, shared_dates, reference_date, connections = {}, None, None, None, None
    for name in swaths:
        manifest = preparations[name]
        acquisitions, master, count = validate_preparation(manifest, config=replace(config, swath=name),
            export_mintpy=export_mintpy, expected_build_digest=expected_build_digest)
        if any(acquisition.get("swath") != name for acquisition in acquisitions):
            _reject("SCENE_PREPARATION_SWATH", "Each preparation must describe its named subswath")
        instants = {acquisition["acquisition_id"]: _utc(acquisition.get("start_utc"))
                    for acquisition in acquisitions}
        dates = {acquisition_id: instant.strftime("%Y%m%d") for acquisition_id, instant in instants.items()}
        if len(set(dates.values())) != len(dates):
            _reject("DATE_DUPLICATE", "Each prepared subswath requires unique acquisition dates")
        this_terrain = _terrain_identity(manifest)
        this_dates = sorted(dates.values())
        if terrain is None:
            terrain, shared_dates, reference_date, connections = this_terrain, this_dates, dates[master], count
        elif this_terrain != terrain:
            _reject("SCENE_TERRAIN_MISMATCH", "Every subswath must prepare identical DEM bytes, datum, mask bytes and mask semantics")
        if this_dates != shared_dates or dates[master] != reference_date:
            _reject("SCENE_EPOCH_MISMATCH", "All preparations must describe the same epoch dates and selected master date")
        if count != connections:
            _reject("SCENE_NETWORK_MISMATCH", "Temporal connections must agree across prepared subswaths")
        records[name] = {"acquisitions": acquisitions, "master": master, "dates": dates,
            "instants_utc_by_date": {dates[aid]: instant.isoformat(timespec="microseconds").replace("+00:00", "Z")
                for aid, instant in instants.items()}}
    # Metadata agreement is checked both here and against actual SAFE/EOF
    # content immediately before execution.
    signatures = {}
    for name, record in records.items():
        for acquisition in record["acquisitions"]:
            date = record["dates"][acquisition["acquisition_id"]]
            # Swath annotations may have slightly different sensing start
            # instants for the same acquisition. The host records all of them,
            # while the shared output axis is anchored to the first swath.
            signature = tuple(acquisition.get(key) for key in ("platform", "mode", "direction", "relative_orbit", "polarization"))
            if date in signatures and signatures[date] != signature:
                _reject("SCENE_METADATA_MISMATCH", "Prepared per-date platform, mode, orbit, pass and polarization differ")
            signatures[date] = signature
    return swaths, records, shared_dates, reference_date, connections, terrain


def _atmosphere_identity(files, dates, cache, cancelled):
    if files is None:
        return None
    if not isinstance(files, dict) or set(files) != set(dates):
        _reject("SCENE_ATMOSPHERE_SCOPE", "Atmospheric files must identify exactly the prepared acquisition dates")
    models, _ = _atmospheric_inputs(files, dates, cancelled)
    binding = {}
    for date in dates:
        model = models[date]
        source = model.metadata.get("source", {}).get("files", [])
        if not source:
            _reject("SCENE_ATMOSPHERE_BINDING", "Atmospheric models must retain their actual local source files")
        entry = _fingerprint(files[date], cache, cancelled)
        dependencies = []
        for item in source:
            actual = _fingerprint(item["path"], cache, cancelled)
            if item.get("sha256") != actual["sha256"]:
                _reject("INPUT_CHANGED", "Atmospheric input changed while preparing its scene binding")
            dependencies.append({key: actual[key] for key in ("sha256", "size_bytes")})
        binding[date] = {"entry": {key: entry[key] for key in ("sha256", "size_bytes")},
            "files": sorted(dependencies, key=lambda item: (item["sha256"], item["size_bytes"])),
            "metadata": {key: value for key, value in model.metadata.items() if key != "source"}}
    return binding


def _policy_identity(path, cache, cancelled):
    if path is None:
        return None
    item = _fingerprint(path, cache, cancelled)
    return {key: item[key] for key in ("sha256", "size_bytes")}


def _scene_ps_points(value, grid):
    if value is None:
        value = {"window": None, "stride": [1, 1]}
    if not isinstance(value, dict) or set(value) != {"window", "stride"}:
        _reject("PS_POINT_SELECTION", "Scene PS points need window and stride fields")
    window, stride = value["window"], value["stride"]
    if window is not None and (not isinstance(window, list) or len(window) != 4
            or any(type(v) is not int or v < 0 for v in window)
            or window[0] >= window[1] or window[2] >= window[3]
            or window[1] > grid.height or window[3] > grid.width):
        _reject("PS_POINT_SELECTION", "Scene PS window must be [row_start,row_stop,column_start,column_stop] inside the common grid")
    if not isinstance(stride, list) or len(stride) != 2 or any(type(v) is not int or v < 1 for v in stride):
        _reject("PS_POINT_SELECTION", "Scene PS stride must contain two positive integers")
    return {"window": window, "stride": list(stride)}


def prepare_scene_request(preparation_manifests, *, config: PairConfig, grid: GeoGrid,
                          expected_build_digest: str, mosaic_config=None,
                          export_mintpy=False, export_ps_candidates=False, ps_points=None,
                          pairs=None, atmospheric_files=None,
                          qualification_policy=None, cancelled=None):
    """Bind scene-specific controls to intact existing preparation identifiers.

    This read-only helper does not assert that an execution has occurred.
    The worker revalidates all actual SAFE, EOF, DEM, mask and atmosphere bytes.
    The build digest must come from trusted host release configuration.
    """
    if not isinstance(config, PairConfig) or not isinstance(grid, GeoGrid):
        _reject("SCENE_CONFIG", "Supply PairConfig and explicit GeoGrid objects")
    config.validate()
    mosaic_config = MosaicConfig(memory_limit_mb=config.memory_limit_mb, tile_rows=config.tile_rows) if mosaic_config is None else mosaic_config
    if not isinstance(mosaic_config, MosaicConfig):
        _reject("SCENE_CONFIG", "mosaic_config must be MosaicConfig")
    mosaic_config.validate(grid)
    if export_mintpy and not config.unwrap:
        _reject("UNWRAPPING_REQUIRED", "Scene HDF5 export requires post-mosaic unwrapping")
    if type(export_ps_candidates) is not bool:
        _reject("PS_EXPORT_CONFIG", "export_ps_candidates must be a boolean")
    if export_ps_candidates and not export_mintpy:
        _reject("PS_EXPORT_CONFIG", "PS stack preparation requires the geographic HDF5 product")
    deadline = Deadline(cancelled, config.timeout_seconds)
    swaths, records, dates, reference_date, connections, terrain = _contracts(
        preparation_manifests, config, export_mintpy, expected_build_digest)
    ps_points = _scene_ps_points(ps_points, grid) if export_ps_candidates else None
    from isce2_s1.stack import _network
    if export_ps_candidates:
        if len(dates) < 4:
            _reject("PS_STACK_TOO_SMALL", "PS processing requires at least four acquisition dates")
        reference_star=[(min(reference_date,date),max(reference_date,date)) for date in dates if date!=reference_date]
        if pairs is not None and [tuple(pair) for pair in pairs] != reference_star:
            _reject("PS_NETWORK_NOT_REFERENCE_STAR", "The PS adapter requires exactly one measured interferogram from the explicit reference to every acquisition")
        pairs=reference_star
    elif pairs is not None:
        try:
            pairs=[tuple(pair) for pair in pairs]
        except TypeError as exc:
            raise EmbeddedAdapterError("SCENE_NETWORK", "pairs must be chronological date pairs") from exc
    edges=_network(dates,pairs,connections)
    cache = {}
    instants_by_swath = {name: {date: records[name]["instants_utc_by_date"][date] for date in dates}
                         for name in swaths}
    body = {"schema_version": "1.0", "kind": "ISCE2_S1_SCENE_PREPARATION_REQUEST_NOT_PROCESSED",
        "status": "PARAMETERS_BOUND", "processing_executed": False,
        "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
        "engine": dict(preparation_manifests[swaths[0]]["engine"]),
        "preparations": {name: preparation_manifests[name]["preparation_id"] for name in swaths},
        "swaths": list(swaths), "dates": dates, "reference_date": reference_date,
        "time_reference_swath": swaths[0],
        "acquisition_instants_utc": [instants_by_swath[swaths[0]][date] for date in dates],
        "swath_acquisition_instants_utc": instants_by_swath,
        "master_acquisition_ids": {name: records[name]["master"] for name in swaths},
        "acquisition_dates": {name: records[name]["dates"] for name in swaths},
        "parameters": {"config": _json_value(asdict(config)), "grid": _json_value(asdict(grid)),
                       "mosaic_config": _json_value(asdict(mosaic_config)),
                       "export_mintpy": export_mintpy, "export_ps_candidates":export_ps_candidates,
                       "pairs":[list(pair) for pair in edges], "connections": connections},
        "terrain_contract_sha256": scene_preparation_digest(terrain),
        "atmosphere": _atmosphere_identity(atmospheric_files, dates, cache, deadline),
        "qualification_policy": _policy_identity(qualification_policy, cache, deadline)}
    body["scene_preparation_id"] = scene_preparation_digest(body)
    if ps_points is not None:
        # Include point selection before hashing the canonical request.
        body["parameters"]["ps_points"] = ps_points
        body["scene_preparation_id"] = scene_preparation_digest(body)
    return body


def _read_request(request):
    if (not isinstance(request, dict) or request.get("schema_version") != "1.0"
            or request.get("kind") != "ISCE2_S1_SCENE_PREPARATION_REQUEST_NOT_PROCESSED"
            or request.get("status") != "PARAMETERS_BOUND" or request.get("processing_executed") is not False
            or request.get("scientific_acceptance") is not False
            or request.get("scientific_readiness") != "NOT_VALIDATED"):
        _reject("SCENE_PREPARATION_INVALID", "Use an intact request produced by prepare_scene_request")
    if request.get("scene_preparation_id") != scene_preparation_digest(request):
        _reject("SCENE_PREPARATION_ID_MISMATCH", "Scene request changed after its parameters were bound")
    try:
        parameters = _json_value(request["parameters"])
        config = PairConfig(**parameters["config"])
        grid = GeoGrid(**parameters["grid"])
        mosaic = MosaicConfig(**parameters["mosaic_config"])
        exported = parameters["export_mintpy"]
        ps_candidates = parameters["export_ps_candidates"]
        pairs = [tuple(pair) for pair in parameters["pairs"]]
        ps_points = parameters.get("ps_points")
    except (KeyError, TypeError, ValueError) as exc:
        raise EmbeddedAdapterError("SCENE_CONFIG", "Scene request has unsupported processing parameters") from exc
    return config, grid, mosaic, exported, ps_candidates, pairs, ps_points


def _root(value):
    try:
        root = Path(value).resolve(strict=True)
    except (OSError, TypeError) as exc:
        raise EmbeddedAdapterError("ASSET_ROOT_INVALID", "Prepared asset root is inaccessible") from exc
    if not root.is_dir():
        _reject("ASSET_ROOT_INVALID", "Prepared asset root must be a directory")
    return root


def _bind_prepared_swath(manifest, paths, root, config, cache, cancelled):
    acquisitions = manifest["acquisitions"]
    if not isinstance(paths, dict) or set(paths) != {a["acquisition_id"] for a in acquisitions}:
        _reject("ACQUISITION_PATHS_MISMATCH", "Supply exactly the prepared acquisition IDs for every subswath")
    orbits = manifest.get("orbits")
    if not isinstance(orbits, list) or not orbits:
        _reject("PRECISE_ORBIT_REQUIRED", "Every subswath preparation requires precise orbit assets")
    orbit_records = {}
    for record in orbits:
        if not isinstance(record, dict) or record.get("orbit_type") not in {"POEORB", "PRECISE"}:
            _reject("PRECISE_ORBIT_REQUIRED", "Use prepared precise orbit records")
        path = _asset(record.get("asset"), root, cache, cancelled, kind="ORBIT")
        identifier = record["asset"].get("identifier")
        if not identifier or identifier in orbit_records:
            _reject("ORBIT_IDENTIFIER_INVALID", "Prepared orbit identifiers must be unique")
        orbit_records[identifier] = (record, path)
    inputs, bindings, signatures = [], [], {}
    for acquisition in acquisitions:
        check_cancelled(cancelled)
        aid = acquisition["acquisition_id"]
        item, swath, start, stop = _match_safe(acquisition, paths[aid], root, cache, config, cancelled)
        digest = _fingerprint(item["orbit"], cache, cancelled)["sha256"]
        matched = []
        for orbit_id in acquisition.get("compatible_orbit_ids", []):
            if orbit_id not in orbit_records:
                _reject("ORBIT_BINDING_MISMATCH", "A compatible orbit ID is absent from preparation")
            record, path = orbit_records[orbit_id]
            if (cache[path]["sha256"] == digest and record.get("platform") == acquisition["platform"]
                    and _utc(record.get("valid_from_utc")) <= start and _utc(record.get("valid_to_utc")) >= stop):
                matched.append(orbit_id)
        if not matched:
            _reject("ORBIT_BINDING_MISMATCH", "Supplied EOF is not a compatible hash-matching prepared precise orbit")
        date = start.strftime("%Y%m%d")
        if date in signatures:
            _reject("DATE_DUPLICATE", "Prepared subswath has repeated actual UTC dates")
        signatures[date] = (swath.platform, swath.absolute_orbit, swath.relative_orbit,
                            swath.direction, swath.polarization, digest)
        inputs.append(item)
        bindings.append({"acquisition_id": aid, "scene_id": acquisition["scene_id"], "date": date,
            "absolute_orbit": swath.absolute_orbit, "platform": swath.platform,
            "compatible_orbit_ids_used": matched, "orbit_sha256": digest,
            "burst_layout": acquisition["burst_layout"], "safe": item["safe"]})
    return inputs, bindings, signatures


def execute_embedded_scene_stack(scene_request, *, preparation_manifests,
                                 acquisition_paths, asset_root, dem_file,
                                 work_directory, expected_build_digest,
                                 atmospheric_files=None, qualification_policy=None,
                                 qualification_evidence=None, progress=None, cancelled=None):
    """Revalidate prepared bytes and invoke exactly one scene-stack processor.

    acquisition_paths is {swath: {prepared_acquisition_id: {safe, orbit}}}.
    asset_root may be one shared directory or a mapping of subswath directories.
    The request itself carries config/grid/mosaic settings; no reinterpretation
    of existing single-swath preparations is required in the worker.
    """
    config, grid, mosaic, exported, ps_candidates, pairs, ps_points = _read_request(scene_request)
    expected = prepare_scene_request(preparation_manifests, config=config, grid=grid,
        mosaic_config=mosaic, export_mintpy=exported, export_ps_candidates=ps_candidates,
        ps_points=ps_points, pairs=pairs,
        expected_build_digest=expected_build_digest,
        atmospheric_files=atmospheric_files, qualification_policy=qualification_policy, cancelled=cancelled)
    if expected != scene_request:
        _reject("SCENE_PARAMETERS_MISMATCH", "Scene controls, preparation identifiers, atmospheric bytes or qualification policy changed")
    swaths = tuple(scene_request["swaths"])
    if not isinstance(acquisition_paths, dict) or set(acquisition_paths) != set(swaths):
        _reject("SCENE_ACQUISITION_PATHS", "Acquisition paths must identify exactly the prepared subswaths")
    if isinstance(asset_root, dict):
        if set(asset_root) != set(swaths):
            _reject("ASSET_ROOT_INVALID", "Mapped asset roots must identify exactly the prepared subswaths")
        roots = {name: _root(asset_root[name]) for name in swaths}
    else:
        roots = {name: _root(asset_root) for name in swaths}
    work = Path(work_directory).resolve()
    for root in roots.values():
        if work == root or root in work.parents or work in root.parents:
            _reject("WORK_SOURCE_OVERLAP", "Work directory must be outside every prepared asset tree")
    if work.exists() and (not work.is_dir() or any(work.iterdir())):
        _reject("WORK_DIRECTORY_NOT_EMPTY", "Use a new or empty work directory")
    deadline = Deadline(cancelled, config.timeout_seconds)
    cache, inputs, bindings, mask_records = {}, {}, {}, {}
    terrain, reference_signatures = None, None
    for name in swaths:
        check_cancelled(deadline)
        prepared = preparation_manifests[name]
        current, masks = _terrain(prepared, Path(dem_file).resolve(strict=True), roots[name], cache, config, deadline)
        if terrain is None:
            terrain = current
        elif (not np.array_equal(terrain.latitudes, current.latitudes)
                or not np.array_equal(terrain.longitudes, current.longitudes)
                or not np.array_equal(terrain.heights, current.heights, equal_nan=True)):
            _reject("SCENE_TERRAIN_MISMATCH", "Actual prepared masked terrain differs between subswaths")
        mask_records[name] = masks
        inputs[name], bindings[name], signatures = _bind_prepared_swath(prepared,
            acquisition_paths[name], roots[name], replace(config, swath=name), cache, deadline)
        if reference_signatures is None:
            reference_signatures = signatures
        elif signatures != reference_signatures:
            _reject("SCENE_ACTUAL_IDENTITY", "Actual epoch dates, platform, pass, absolute/relative orbit, polarization or precise EOF bytes differ")
    if _atmosphere_identity(atmospheric_files, scene_request["dates"], cache, deadline) != scene_request["atmosphere"]:
        _reject("SCENE_ATMOSPHERE_BINDING", "Atmospheric source bytes changed during admission")
    if _policy_identity(qualification_policy, cache, deadline) != scene_request["qualification_policy"]:
        _reject("SCENE_QUALIFICATION_BINDING", "Qualification policy changed during admission")
    if qualification_evidence is not None:
        _fingerprint(qualification_evidence, cache, deadline)
    record = {"schema_version": "1.0", "kind": "EMBEDDED_ISCE2_S1_SCENE_HOST_EXECUTION",
        "status": "IN_PROGRESS", "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
        "scene_preparation_id": scene_request["scene_preparation_id"], "scene_request": scene_request,
        "preparation_ids": scene_request["preparations"], "engine": scene_request["engine"],
        "engine_release_digest_binding": "MATCHED_HOST_PIN; host validates installation provenance",
        "master_acquisition_ids": scene_request["master_acquisition_ids"],
        "reference_date": scene_request["reference_date"], "acquisition_dates": scene_request["acquisition_dates"],
        "acquisitions": bindings, "masks_applied": mask_records, "source_fingerprints": list(cache.values())}
    try:
        qualifiers = {}
        if qualification_policy is not None:
            qualifiers["qualification_policy"] = qualification_policy
        if qualification_evidence is not None:
            qualifiers["qualification_evidence"] = qualification_evidence
        result = process_scene_stack(inputs, terrain, work, grid=grid, swaths=swaths,
            reference_date=scene_request["reference_date"], connections=scene_request["parameters"]["connections"],
            pairs=pairs, config=config, mosaic_config=mosaic, atmospheric_files=atmospheric_files,
            export_mintpy=exported, export_ps_candidates=ps_candidates,
            progress=progress, cancelled=deadline, **qualifiers)
        if (not isinstance(result, dict) or result.get("kind") != "ISCE2_S1_GEOGRAPHIC_SCENE_STACK"
                or result.get("status") != "COMPLETED" or type(result.get("scientific_acceptance")) is not bool
                or result.get("reference_date") != scene_request["reference_date"]
                or result.get("dates") != scene_request["dates"]):
            _reject("ENGINE_RESULT_INVALID", "Scene engine did not return the exact requested completed stack")
        if exported:
            exports = result.get("exports")
            manifest_path = exports.get("manifest") if isinstance(exports, dict) else None
            try:
                export_manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
                exported_instants = export_manifest["geometry_time_contract"]["time"]["acquisition_instants_utc"]
            except (OSError, TypeError, ValueError, KeyError, AttributeError) as exc:
                raise EmbeddedAdapterError("SCENE_TIME_CONTRACT_MISSING", "Scene export lacks its exact acquisition-time contract") from exc
            if (scene_request.get("time_reference_swath") != swaths[0]
                    or exported_instants != scene_request.get("acquisition_instants_utc")):
                _reject("SCENE_TIME_CONTRACT_MISMATCH", "Exported UTC instants differ from the frozen reference-swath times")
        if result["scientific_acceptance"] and qualification_evidence is None:
            _reject("ENGINE_ACCEPTANCE_UNEXPECTED", "Scientific acceptance requires explicit exact-run qualification evidence")
        ps_stack_input=None
        if ps_candidates:
            from .ps import build_ps_stack_from_scene_export
            ps_stack_input=build_ps_stack_from_scene_export(result.get("exports",{}),
                work/"psinsar-input",points=ps_points,cancelled=deadline,progress=progress)
            stack_root = Path(ps_stack_input["stack_path"]).resolve(strict=True)
            if stack_root != (work / "psinsar-input").resolve():
                _reject("SCENE_PS_INPUT_INVALID", "Prepared PS stack escaped the owned scene directory")
            artifacts = {}
            for path in sorted(stack_root.iterdir()):
                if path.is_symlink() or not path.is_file():
                    _reject("SCENE_PS_INPUT_INVALID", "Prepared PS stack contains a non-file artifact")
                artifacts[path.name] = {"sha256": sha256_file(path, cancelled=deadline),
                    "bytes": path.stat().st_size}
            if "stack.json" not in artifacts:
                _reject("SCENE_PS_INPUT_INVALID", "Prepared PS stack has no canonical manifest")
            ps_stack_input["artifacts"] = artifacts
        for item in cache.values():
            check_cancelled(deadline)
            path = Path(item["path"])
            if path.stat().st_size != item["size_bytes"] or sha256_file(path, cancelled=deadline) != item["sha256"]:
                _reject("INPUT_CHANGED", "A prepared input changed while scene processing was running")
        record.update(status="COMPLETED", engine_manifest=result.get("manifest_path"),
            exports=result.get("exports", {}), embedded_result=result,
            ps_stack_input=ps_stack_input,
            scientific_acceptance=result["scientific_acceptance"], scientific_readiness=result.get("scientific_readiness", "NOT_VALIDATED"))
        write_json(work / "embedded-scene-host-execution.json", record)
        return record
    except BaseException as exc:
        record.update(status="CANCELLED" if isinstance(exc, KeyboardInterrupt) or getattr(exc, "code", None) == "CANCELLED" else "FAILED",
            error={"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)})
        if work.is_dir():
            write_json(work / "embedded-scene-host-execution.json", record)
        raise
