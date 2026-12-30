"""AOI plans use annotations only. Each admitted IW keeps its native job and receipts."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import itertools
import json
import math
from pathlib import Path
import re
import uuid

from fastapi import HTTPException
from pyproj import Geod
from shapely.geometry import Polygon, box, mapping, shape
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from .desktop_coverage import _outline_gate, outline_coverage
from .desktop_jobs import TERMINAL, atomic_json, read_json, sha256_file, utc_now

IW = ("IW1", "IW2", "IW3")
GEOD = Geod(ellps="WGS84")


def _area(geometry):
    if geometry.is_empty:
        return 0.0
    if geometry.geom_type == "Polygon":
        # Clip operations insert vertices along lon/lat edges. Subdivide these
        # linear edges consistently before integrating short ellipsoidal arcs.
        dense = geometry.simplify(0).segmentize(0.005)
        return abs(GEOD.geometry_area_perimeter(orient(dense))[0]) / 1.0e6
    return sum(_area(g) for g in getattr(geometry, "geoms", []))


def _polygons(geometry):
    if not geometry.is_empty:
        if geometry.geom_type == "Polygon":
            yield geometry
        for part in getattr(geometry, "geoms", []):
            yield from _polygons(part)


def _geometry(geometry):
    return mapping(unary_union(list(_polygons(geometry)))) if geometry.area else None


def plan_area(body, *, fixed_selection=None):
    from isce2_s1.pixel_roi import normalize_roi

    if (
        not isinstance(body, dict)
        or set(body) != {"bbox", "polarization", "acquisitions", "reference_date"}
        or body["polarization"] not in ("VV", "VH", "HH", "HV")
        or not isinstance(body["acquisitions"], list)
        or not 2 <= len(body["acquisitions"]) <= 512
        or not re.fullmatch(r"[0-9]{8}", str(body["reference_date"]))
    ):
        raise ValueError("Select a master date, polarization, AOI and 2 to 512 SAFE inputs")
    bbox = normalize_roi({"space": "wgs84", "bbox": body["bbox"]})["bbox"]
    if bbox[2] - bbox[0] > 180 or max(abs(bbox[1]), abs(bbox[3])) > 85.05112878:
        raise ValueError("Split AOI at the dateline or Web Mercator limit")
    if fixed_selection is not None and (not isinstance(fixed_selection, dict) or not fixed_selection
            or set(fixed_selection) - set(IW) or any(not isinstance(ids, (list, tuple)) or not ids
            or len(set(ids)) != len(ids) or any(type(i) is not int or i < 0 for i in ids)
            for ids in fixed_selection.values())):
        raise ValueError("ESD_EXCLUSION_GEOMETRY: invalid retained burst selection")
    aoi = box(*bbox)
    km2 = _area(aoi)
    if not km2:
        raise ValueError("AOI has no measurable area")
    regions, items, support, inventories = {}, {}, [aoi], {}
    key = None
    if not _outline_gate.acquire(timeout=5):
        raise HTTPException(503, "Preview busy")
    try:
        for iw in IW:
            try:
                inventory = inventories[iw] = dict(orbits={}, missing=[], sources=[])
                data = outline_coverage(dict(body, swath=iw, bursts=[]), inventory=inventory)
            except (ValueError, OSError) as exc:
                items[iw] = dict(state="UNAVAILABLE", reason=str(exc), bursts=[])
                continue
            master = data["master"]
            identity = (
                master["track"],
                master["direction"],
                [
                    (d["date"], d["platform"], d["index"], inventory["orbits"].get(d["date"]))
                    for d in data["dates"]
                ],
            )
            if not inventory["missing"]:
                if key is not None and key != identity:
                    raise ValueError("IW_IDENTITY: dates, acquisitions, orbits, passes or platforms differ")
                key = identity
            parts = {p["index"]: Polygon(p["ring"]) for p in master["bursts"]}
            hit = unary_union(list(parts.values())).intersection(aoi)
            common = shape(data["common"]).intersection(aoi) if data["common"] else Polygon()
            selected = [i for i, p in parts.items() if p.intersection(common).area > 0]
            if fixed_selection is not None:
                wanted = fixed_selection.get(iw, [])
                if not set(wanted) <= set(selected):
                    raise ValueError("ESD_EXCLUSION_GEOMETRY: retained bursts no longer cover the AOI")
                selected = list(wanted)
                common = common.intersection(unary_union([parts[i] for i in selected])) if selected else Polygon()
            state = "READY" if selected else "NO_COMMON_DATES" if hit.area else "OUTSIDE"
            if selected:
                regions[iw] = common
                support.extend(parts[i] for i in selected)
            items[iw] = dict(
                state=state,
                bursts=selected,
                master_km2=_area(hit),
                missing_indices=inventory["missing"],
                common_km2=_area(common),
                fraction=min(1.0, _area(common) / km2),
                common=_geometry(common),
            )
    finally:
        _outline_gate.release()
    if fixed_selection is not None and set(regions) != set(fixed_selection):
        raise ValueError("ESD_EXCLUSION_GEOMETRY: retained IW coverage is unavailable")
    covered = unary_union(list(regions.values()))
    gaps = aoi.difference(covered)
    ties = [a.intersection(b) for a, b in itertools.combinations(regions.values(), 2)]
    overlaps = unary_union(ties)
    plan = dict(
        iw=items,
        bbox=bbox,
        identity=key,
        polarization=body["polarization"],
        reference_date=body["reference_date"],
        aoi_km2=km2,
        covered_km2=_area(covered),
        gap_km2=_area(gaps),
        overlap_km2=_area(overlaps),
        gaps=_geometry(gaps),
        overlaps=_geometry(overlaps),
        approximate=True,
        scientific_acceptance=False,
        dem_bounds=list(unary_union(support).bounds),
    )
    identity = [body, plan, inventories]
    if fixed_selection is not None:
        identity.append(fixed_selection)
    plan["id"] = hashlib.sha256(json.dumps(identity, sort_keys=True, allow_nan=False).encode()).hexdigest()
    return plan


def _ready(plan):
    return {iw: info["bursts"] for iw, info in plan["iw"].items() if info["state"] == "READY"}


def split_requests(plan, area, spec, settings):
    if (
        not isinstance(spec, dict)
        or spec.get("kind") not in ("safe_sbas", "safe_ps")
        or not isinstance(spec.get("pair_config"), dict)
        or any(k in spec for k in ("coreg_source", "validation_protocol", "qualification_request"))
        or not isinstance(settings, dict)
        or not settings
        or set(settings) != set(_ready(plan))
    ):
        raise ValueError("Expected one explicit SAFE analysis configuration for each available IW")
    if (
        spec.get("acquisitions") != area["acquisitions"]
        or spec["pair_config"].get("polarization") != area["polarization"]
        or spec.get("reference_date") != area["reference_date"]
    ):
        raise ValueError("IW_IDENTITY: request differs from coverage plan")
    if "pixel_roi" in spec and spec["pixel_roi"] != {"space": "wgs84", "bbox": area["bbox"]}:
        raise ValueError("IW_IDENTITY: rectangle differs from coverage plan")
    jobs = {}
    for iw, indices in _ready(plan).items():
        config = settings[iw]
        if (
            not isinstance(config, dict)
            or set(config) - {"bursts", "esd_prior"}
            or not isinstance(config.get("bursts"), dict)
            or set(config["bursts"]) != set(map(str, indices))
        ):
            raise ValueError(f"{iw}: supply references for bursts {indices}")
        child = deepcopy(spec)
        child["bursts"] = config["bursts"]
        child["pixel_roi"] = {"space": "wgs84", "bbox": plan["bbox"]}
        pair = child["pair_config"]
        pair.update(swath=iw, selected_bursts=indices)
        if pair.get("coregistration") == "esd":
            if not config.get("esd_prior") and pair.get("esd_prior_mode", "explicit") != "auto":
                raise ValueError(iw + ": ESD needs its own acquisition-bound prior")
            if config.get("esd_prior"):
                pair["esd_prior"] = config["esd_prior"]
        jobs[iw] = child
    return jobs


def _auxiliary(queue, spec, project_id, label):
    with queue._mutex:
        queue._require_running()
        for existing in queue.root.iterdir():
            if not re.fullmatch("[0-9a-f]{32}", existing.name):
                continue
            job = queue._record(existing.name)
            if (
                job["state"] in ("QUEUED", "RUNNING")
                and job["kind"] == spec["kind"]
                and job.get("project_id") == project_id
                and queue.request(job["id"]) == spec
            ):
                return queue.get(job["id"])
        job_id = uuid.uuid4().hex
        folder = queue.root / job_id
        folder.mkdir(mode=0o700)
        atomic_json(folder / "request.json", spec)
        atomic_json(folder / "preflight.json", {"ready": True, "scientific_acceptance": False})
        job = dict(
            id=job_id,
            project_id=project_id,
            label=label,
            kind=spec["kind"],
            state="QUEUED",
            created_utc=utc_now(),
            started_utc=None,
            finished_utc=None,
            scientific_readiness="NOT_VALIDATED",
            attempt=0,
            attempts=[],
            request_sha256=sha256_file(folder / "request.json"),
            preflight_sha256=sha256_file(folder / "preflight.json"),
        )
        if spec.get("iw_scene"):
            job["iw_scene"] = True
        atomic_json(folder / "job.json", job)
        queue._wake.set()
        return job


def verify_auxiliary(directory, record, result):
    receipt = directory / "output" / "job.json"
    if (
        result.get("kind") != record["kind"]
        or result.get("state") != "COMPLETED"
        or result.get("scientific_acceptance") is not False
        or result.get("products") != []
        or result.get("scientific_readiness") != "NOT_VALIDATED"
        or sha256_file(directory / "request.json") != record["request_sha256"]
        or read_json(receipt) != result
    ):
        raise ValueError("Invalid AOI worker receipt")
    report = result["report"]
    request = read_json(directory / "request.json")
    if record["kind"] == "initial_dem":
        path = Path(report["path"])
        if (
            path.parent != Path(request["base"]) / ".sarvex-dem-v1"
            or report["provenance"]["bounds"] != request["bounds"]
            or report["provenance"]["height_reference"] != "ELLIPSOIDAL_H"
        ):
            raise ValueError("Initial DEM provenance mismatch")
    else:
        path = directory / "output" / f"scene-{record['attempt']}" / "manifest.json"
        if str(path) != report["path"]:
            raise ValueError("Unknown scene receipt")
    if sha256_file(path) != report["sha256"]:
        raise ValueError("AOI worker artifact changed")
    return dict(
        result_sha256=sha256_file(directory / "result.json"),
        pipeline_receipt_sha256=sha256_file(receipt),
        artifact_sha256=report["sha256"],
    )


def _journal(queue, batch):
    if not re.fullmatch("[0-9a-f]{32}", batch):
        raise ValueError("Invalid AOI run")
    return queue.root / ("iw-" + batch + ".json")


def _status(queue, batch):
    group = read_json(_journal(queue, batch))
    details = {}
    for iw, job_id in group["jobs"].items():
        job = queue.get(job_id)
        if (
            job.get("project_id") != group["project_id"]
            or job["kind"] != ("safe_coreg" if group.get("joint") else group["kind"])
            or queue.request(job_id)["pair_config"]["swath"] != iw
            or job["label"] != f"{iw} · AOI {batch}"
        ):
            raise ValueError("AOI run identity changed")
        details[iw] = job
    if group.get("scene"):
        final = queue.get(group["scene"])
        request = queue.request(final["id"])
        if (
            not final.get("iw_scene")
            or final["kind"] != group["kind"].replace("safe_", "scene_")
            or request["jobs"] != group["jobs"]
            or request["batch"] != batch
            or final.get("project_id") != group["project_id"]
        ):
            raise ValueError("Invalid combined AOI job")
        if final["state"] == "FAILED" and (final.get("error") or {}).get("code") in (
            "ESD_CONTROL_REQUIRED",
            "ESD_CONTROL_REJECTED",
            "ESD_CONTROL_SOURCE",
        ):
            final["resume_available"] = False
            final["needs_esd_check"] = True
        if (
            final["state"] == "COMPLETED"
            and not final["result"].get("report", {}).get("esd")
            and any(
                queue.request(j)["pair_config"].get("coregistration") == "esd" for j in group["jobs"].values()
            )
        ):
            final["legacy_esd"] = True
        details["AOI"] = final
        for iw, separate_id in group.get("separate", {}).items():
            job = queue.get(separate_id)
            child = queue.request(separate_id)
            if (
                job.get("project_id") != group["project_id"]
                or job["kind"] != final["kind"]
                or not job.get("iw_scene")
                or child["batch"] != batch
                or child["jobs"] != {iw: group["jobs"][iw]}
                or child["fallback"]
            ):
                raise ValueError("Invalid separate product job")
            details[iw + " · " + job["kind"][6:].upper()] = job
    if group.get("ties"):
        ties = queue.get(group["ties"])
        if ties["kind"] != "iw_ties" or queue.request(ties["id"])["jobs"] != group["jobs"]:
            raise ValueError("Invalid overlap job")
        details["IFG"] = ties
    states = [job["state"] for k, job in details.items() if k != "IFG"]
    if any(job["state"] not in TERMINAL for job in details.values()):
        state = "ACTIVE"
    elif states and set(states) == {"COMPLETED"} and not group["blocked"]:
        state = "COMPLETED"
    elif "COMPLETED" in states:
        state = "PARTIAL"
    elif set(states) == {"CANCELLED"}:
        state = "CANCELLED"
    else:
        state = "BLOCKED"
    if group.get("joint") and not group.get("scene") and state == "COMPLETED":
        state = "BLOCKED"
    if set(group["jobs"]) != set(group["planned"]) and state == "COMPLETED":
        state = "PARTIAL"
    combined = bool(group.get("scene")) and state == "COMPLETED" and not group.get("separate")
    if group.get("joint"):
        if group.get("separate"):
            merge = "SEPARATE_PRODUCTS"
            if state != "ACTIVE":
                state = (
                    "PARTIAL"
                    if any(
                        v["state"] == "COMPLETED"
                        for k, v in details.items()
                        if k not in group["jobs"] and k != "AOI"
                    )
                    else "BLOCKED"
                )
        elif combined:
            merge = "RELATIVE_SERIES"
        else:
            merge = "JOINT_PENDING" if state == "ACTIVE" else "JOINT_BLOCKED"
            if state == "PARTIAL":
                state = "BLOCKED"
    elif len(group["planned"]) < 2:
        merge = "SINGLE_IW"
    elif state != "COMPLETED":
        merge = "INCOMPLETE_IW"
    elif not group["overlap_km2"]:
        merge = "NO_COMMON_OVERLAP"
    elif "IFG" not in details:
        merge = "PHASE_LINK_UNVERIFIED"
    elif details["IFG"]["state"] != "COMPLETED":
        merge = "PHASE_LINK_FAILED"
    else:
        merge = "WRAPPED_ONLY"
    return {
        **group,
        "children": details,
        "state": state,
        "merge": merge,
        "combined_time_series": combined,
        "scientific_acceptance": False,
    }


def _grid(bbox, seconds, *, joint=False):
    from isce2_s1.mosaic import GeoGrid, MosaicConfig

    if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0.01 <= seconds <= 30:
        raise ValueError("Grid spacing must be 0.01 to 30 arc seconds")
    w, s, e, n = bbox
    dx = seconds / 3600
    width, height = math.ceil((e - w) / dx), math.ceil((n - s) / dx)
    limit = MosaicConfig().max_output_pixels if joint else 4_000_000
    if min(width, height) < 2 or width * height > limit:
        raise ValueError(f"Select a common grid with 2 or more rows/columns and up to {limit} cells")
    dx, dy = (e - w) / width, (n - s) / height
    return GeoGrid(w + dx / 2, n - dy / 2, dx, -dy, width, height)


def run_ties(directory, spec, progress, cancelled):
    from dataclasses import replace
    from isce2_s1.archive_safe_reader import archive_session
    from isce2_s1.pipeline import PairConfig
    from isce2_s1.scene import process_scene_stack

    child, selection, inventories, options, _ = _verified_stacks(directory, spec, cancelled)
    pair = child["pair_config"]
    config = replace(PairConfig(**pair), selected_bursts=None, unwrap=False, filter_alpha=None)
    out = directory / "output" / f"scene-{read_json(directory / 'job.json')['attempt']}"
    with archive_session(options):
        result = process_scene_stack(
            inventories,
            child["dem"],
            out,
            grid=_grid(spec["bbox"], spec["seconds"]),
            swaths=sorted(selection),
            reference_date=child["reference_date"],
            pairs=child.get("pairs"),
            connections=child.get("connections", 2),
            config=config,
            selected_by_swath=selection,
            pixel_roi={"space":"wgs84","bbox":spec["bbox"]},
            qualification_policy=child.get("qualification_policy"),
            progress=lambda e: progress({**e, "workflow_step": "scene"}),
            cancelled=cancelled,
        )
    expected = {f"{iw}:burst:{index:04d}" for iw in selection for index in selection[iw]}
    calibration = result.get("phase_calibration") or {}
    if (
        result["status"] != "COMPLETED"
        or calibration.get("global_phase_connected") is not True
        or set(calibration.get("layer_component", {})) != expected
        or not result.get("overlap_measurements")
        or any(
            {name for name, count in measurement["coverage_pixels"].items() if count > 0} != expected
            for measurement in result["overlap_measurements"]
        )
    ):
        raise ValueError("IW_SUPPORT: not every selected layer is connected and sampled on every edge")
    return dict(
        path=str(out / "manifest.json"),
        sha256=sha256_file(out / "manifest.json"),
        scope="WRAPPED_IFG_ONLY",
        combined_time_series=False,
    )


def _verified_stacks(directory, spec, cancelled, *, verify_source=None):
    """Verify the native receipts and input content, including project-bound archive identities."""
    from isce2_s1.runtime import sha256_file as digest
    from .desktop_jobs import owned_product_directory
    from .desktop_worker import _archive_options

    digest = verify_source or digest
    prepared = {}
    joint = spec.get("iw_scene")

    common, selection, inventories = None, {}, {}
    for iw, job_id in spec["jobs"].items():
        if iw not in IW or not re.fullmatch("[0-9a-f]{32}", job_id):
            raise ValueError("Unexpected child")
        folder = owned_product_directory(directory.parent, job_id)
        record = read_json(folder / "job.json")
        if (
            record["state"] != "COMPLETED"
            or record["kind"] not in (("safe_coreg",) if joint else ("safe_ps", "safe_sbas"))
            or (
                joint
                and (
                    record["label"] != f"{iw} · AOI {spec['batch']}"
                    or record["request_sha256"] != spec["requests"][iw]
                )
            )
            or record.get("project_id") != spec["project_id"]
            or sha256_file(folder / "request.json") != record["request_sha256"]
            or sha256_file(folder / "result.json") != record["completion"]["result_sha256"]
        ):
            raise ValueError(f"{iw}: verified completed input required")
        child = read_json(folder / "request.json")
        pair = child["pair_config"]
        roi = {"space": "wgs84", "bbox": spec["bbox"]}
        # Previously completed joint preparations may have used the full grid.
        allowed_roi = (None, roi) if joint else (roi,)
        if pair["swath"] != iw or child.get("pixel_roi") not in allowed_roi:
            raise ValueError("IW_GEOMETRY: swath or AOI mismatch")
        selection[iw] = tuple(pair["selected_bursts"])
        if not joint and pair["coregistration"] != "geometry":
            raise ValueError("ESD_SCOPE: independent priors cannot establish a joint ESD prior")
        options = _archive_options(folder, record, child, cancelled, verify_source=verify_source)
        if child.pop("auto_fetch_precise_orbits", False):
            from .automatic_inputs import verify_auto_orbit_manifest

            verified = verify_auto_orbit_manifest(
                read_json(folder / "request.json"),
                folder / "auxiliary" / "poeorb-manifest.json",
                expected_sha256=record["completion"]["automatic_inputs"]["manifest_sha256"],
            )
            for entry in verified["manifest"]["entries"]:
                child["acquisitions"][entry["acquisition_index"]]["orbit"] = entry["eof_path"]
        # Keep actual paths per IW for separate POEORB copies. Check content equality.
        identities = [
            (a["safe"], digest(a["orbit"], cancelled=cancelled) if a.get("orbit") else None)
            for a in child["acquisitions"]
        ]
        signature = [
            identities,
            child["kind"],
            child["reference_date"],
            child["dem"],
            child.get("pairs"),
            child.get("connections"),
            child.get("qualification_policy"),
            {k: v for k, v in pair.items() if k not in ("swath", "selected_bursts", "esd_prior")},
        ]
        if common is not None and signature != common:
            raise ValueError("IW_REFERENCE: dates, orbit files, reference, DEM or processing differ")
        common = signature
        stack_root = owned_product_directory(folder, "output/safe_stack")
        manifest_path = stack_root / "manifest.json"
        if manifest_path.is_symlink():
            raise ValueError("IW_RECEIPT: linked stack manifest")
        manifest = read_json(manifest_path, limit=64 * 1024**2)
        receipt = read_json(folder / "output" / "job.json")
        if sha256_file(folder / "output" / "job.json") != record["completion"]["pipeline_receipt_sha256"]:
            raise ValueError("IW_RECEIPT: original analysis changed")
        manifest_digest = sha256_file(manifest_path)
        if not any(
            Path(f["path"]) == manifest_path and f["sha256"] == manifest_digest for f in receipt["sources"]
        ):
            raise ValueError("IW_RECEIPT: missing or changed stack manifest")
        if (
            manifest["reference_date"] != child["reference_date"]
            or set(manifest["bursts"]) != set(child["bursts"])
            or manifest["status"] != "COMPLETED"
        ):
            raise ValueError("IW_RECEIPT: incompatible child stack")
        if joint:
            link = dict(job_id=job_id, manifest_sha256=manifest_digest)
            if record["completion"].get("coreg_source") != link or not manifest.get("preparation_only"):
                raise ValueError("Invalid preparation receipt")
            esd = None
            if pair["coregistration"] == "esd":
                esd = {
                    key: manifest[key]
                    for key in ("config", "dates", "reference_date", "esd_priors", "coregistered")
                }
            prepared[iw] = dict(
                path=manifest_path.parent, link=link, esd_prior=manifest["config"].get("esd_prior"), esd=esd, pixel_roi=child.get("pixel_roi")
            )
        for f in manifest["inputs"]:
            if digest(f["path"], cancelled=cancelled) != f["sha256"]:
                raise ValueError("IW_SOURCE: an input changed after the original analysis")
        inventories[iw] = child["acquisitions"]
    return child, selection, inventories, options, prepared


def install_multi_iw(app, queue, require_project, add_run, fingerprint):
    def context(body):
        pid = body.get("project_id")
        if pid is None:
            return None, None
        manifest, _ = require_project(pid)
        if "project_revision" in body and manifest["revision"] != body["project_revision"]:
            raise HTTPException(409, "Project changed. Reopen the AOI.")
        return pid, fingerprint(manifest)

    @app.post("/api/processing/iw-plan")
    def preview(body: dict):
        return plan_area(body)

    @app.post("/api/processing/initial-dem", status_code=201)
    def dem(body: dict):
        from .initial_dem import layout

        pid, _ = context(body)
        plan = plan_area(body.get("area"))
        if not _ready(plan) or body.get("plan_id") != plan["id"]:
            raise ValueError("DEM needs a current AOI plan with common coverage")
        layout(plan["dem_bounds"])
        base = queue.project_directory(pid) if pid else queue.root.parent
        spec = dict(kind="initial_dem", base=str(base), bounds=plan["dem_bounds"])
        return _auxiliary(queue, spec, pid, "Copernicus GLO-30 · EGM2008")

    def submit_run(body, *, batch=None, lineage=None, selection=None, progress=None, cancelled=None):
        def check_cancelled():
            if cancelled is not None and cancelled():
                raise InterruptedError("Підготовку запуску перервано.")
        check_cancelled()
        pid, stamp = context(body)
        area = body.get("area")
        plan = plan_area(area, fixed_selection=selection) if selection is not None else plan_area(area)
        check_cancelled()
        if body.get("plan_id") != plan["id"]:
            raise ValueError("IW_PLAN_CHANGED: refresh the AOI")
        scene = None
        if "joint" in body:
            from .desktop_joint import plan_joint

            jobs, scene = plan_joint(plan, body)
        else:
            jobs = split_requests(plan, area, body.get("specification"), body.get("settings"))
        seconds = None if scene else body.get("tie_grid_arcsec")
        tie_issue = None
        if seconds is not None and plan["overlap_km2"]:
            try:
                _grid(plan["bbox"], seconds)
            except ValueError as exc:
                # An unsuitable output grid blocks only the optional IFG pass.
                tie_issue = str(exc)
                seconds = None
        dem_id = body.get("dem_job")
        dem_hash = None
        if dem_id is not None:
            if not isinstance(dem_id, str) or not re.fullmatch("[0-9a-f]{32}", dem_id):
                raise ValueError("Invalid initial DEM job")
            dem = queue.get(dem_id)
            if (
                dem["kind"] != "initial_dem"
                or dem["state"] != "COMPLETED"
                or dem.get("project_id") != pid
                or queue.request(dem_id)["bounds"] != plan["dem_bounds"]
                or dem["result"]["report"]["path"] != body["specification"]["dem"]
            ):
                raise ValueError("DEM job does not match this project and AOI")
            verify_auxiliary(queue._directory(dem_id), dem, dem["result"])
            dem_hash = dem["completion"]["artifact_sha256"]
        batch = batch or uuid.uuid4().hex
        journal = _journal(queue, batch)
        saved_request = journal.with_suffix(".request")
        if journal.exists() or (saved_request.exists() and
                (not lineage or read_json(saved_request, limit=8 * 1024**2) != body)):
            raise ValueError("AOI batch already exists")
        pair = body["specification"].get("pair_config", {})
        automatic = pair.get("coregistration") == "esd" and pair.get("esd_prior_mode") == "auto"
        group = dict(
            id=batch,
            created_utc=utc_now(),
            project_id=pid,
            plan_id=plan["id"],
            bbox=plan["bbox"],
            planned=_ready(plan),
            fingerprint=stamp,
            kind=body["specification"]["kind"],
            reference_date=body["specification"]["reference_date"],
            jobs={},
            blocked={},
            overlap_km2=plan["overlap_km2"],
            gap_km2=plan["gap_km2"],
            covered_km2=plan["covered_km2"],
            seconds=seconds,
            tie_issue=tie_issue,
            joint=bool(scene),
            ties=None,
            submission_complete=False,
        )
        if automatic:
            group["auto_esd"] = {"state": "BUILDING", "root_batch": (lineage or {}).get("root_batch", batch)}
        if lineage:
            group["esd_exclusions"] = lineage
        if selection is not None:
            group["fixed_selection"] = selection
        # All members use the existing native preflight, lease and resume checks.
        # A rejected IW must not remove another IW's completed products.
        request_path = journal.with_suffix(".request")
        atomic_json(request_path, body)
        group["request_sha256"] = sha256_file(request_path)
        atomic_json(journal, group)
        for index, (iw, child) in enumerate(jobs.items()):
            check_cancelled()
            if progress:
                progress('preflight', current=index, total=len(jobs), iw=iw)
            try:
                job = queue.submit(
                    child, label=f"{iw} · AOI {batch}", project_id=pid, initial_dem_sha256=dem_hash,
                    **({"cancelled": cancelled} if cancelled is not None else {})
                )
            except InterruptedError:
                raise
            except (ValueError, OSError) as exc:
                group["blocked"][iw] = str(exc)
            else:
                group["jobs"][iw] = job["id"]
                if pid:
                    try:
                        add_run(pid, job["id"], stamp)
                    except (OSError, ValueError, KeyError):
                        group["project_saved"] = False
            atomic_json(journal, group)
        check_cancelled()
        if progress:
            progress('finalize', current=len(jobs), total=len(jobs))
        if scene and not group["blocked"]:
            scene.update(
                project_id=pid,
                jobs=group["jobs"],
                batch=batch,
                requests={iw: queue.get(j)["request_sha256"] for iw, j in group["jobs"].items()},
            )
            group["scene"] = _auxiliary(queue, scene, pid, "AOI · " + batch)["id"]
            if pid:
                try:
                    add_run(pid, group["scene"], stamp)
                except (OSError, ValueError, KeyError):
                    group["project_saved"] = False
        if seconds is not None and plan["overlap_km2"] and not group["blocked"] and len(jobs) > 1:
            tie = dict(kind="iw_ties", jobs=group["jobs"], project_id=pid, bbox=plan["bbox"], seconds=seconds)
            group["ties"] = _auxiliary(queue, tie, pid, "IFG · AOI " + batch)["id"]
        group["submission_complete"] = True
        if automatic:
            group["auto_esd"]["state"] = "WAITING"
        atomic_json(journal, group)
        return _status(queue, batch)

    from .desktop_aoi_submissions import AoiSubmissions

    def submission_completed(key):
        path = _journal(queue, key)
        return path.exists() and read_json(path).get('submission_complete') is True

    def cancel_partial_submission(key):
        path = _journal(queue, key)
        if not path.exists():
            return
        with app.state.iw_supervisor.lock, queue._mutex:
            group = read_json(path)
            control = group.get("auto_esd")
            if control:
                control.update(state="STOPPED", reason="CANCELLED")
            ids = list(group["jobs"].values()) + list(group.get("separate", {}).values())
            ids += [group[name] for name in ("scene", "ties") if group.get(name)]
            for job_id in ids:
                queue.cancel(job_id)
            group["submission_cancelled"] = True
            group["blocked"]["admission"] = "Підготовку запуску перервано."
            atomic_json(path, group)

    submissions = AoiSubmissions(queue.root, submission_completed, cancel_partial_submission)
    app.state.aoi_submissions = submissions

    @app.post('/api/processing/iw-submissions/{key}', status_code=202)
    def begin_submission(key: str, body: dict):
        return submissions.begin(key, body, submit_run)

    @app.post('/api/processing/iw-submissions/{key}/cancel')
    def cancel_submission(key: str):
        try:
            return submissions.cancel(key)
        except KeyError as exc:
            raise HTTPException(404, 'Unknown AOI submission') from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get('/api/processing/iw-submissions/{key}')
    def submission_status(key: str):
        try:
            return submissions.status(key)
        except KeyError as exc:
            raise HTTPException(404, 'Unknown AOI submission') from exc

    @app.post("/api/processing/iw-runs", status_code=201)
    def submit(body: dict):
        return submit_run(body)

    @app.get("/api/processing/iw-runs/{batch}")
    def status(batch: str):
        return visible_status(batch)

    @app.get("/api/processing/iw-runs")
    def recent(project_id: str | None = None):
        if project_id:
            require_project(project_id)
        entries = []
        for path in queue.root.glob("iw-*.json"):
            group = read_json(path)
            if group["project_id"] == project_id and not group.get("removed_utc"):
                entries.append(group)
        return {"runs": sorted(entries, key=lambda g: g["created_utc"], reverse=True)[:40]}

    @app.post("/api/processing/iw-runs/{batch}/rerun", status_code=201)
    def rerun(batch: str):
        group = _status(queue, batch)
        if group["state"] == "ACTIVE":
            raise ValueError("Wait for the active run or cancel it first")
        saved = _journal(queue, batch).with_suffix(".request")
        if sha256_file(saved) != group["request_sha256"]:
            raise ValueError("AOI configuration changed")
        body = read_json(saved, limit=8 * 1024**2)
        if body.get("project_id") != group["project_id"]:
            raise ValueError("Project changed")
        if group["project_id"]:
            manifest, _ = require_project(group["project_id"])
            if fingerprint(manifest) != group["fingerprint"]:
                raise ValueError("Project inputs changed. Review an updated plan before launching.")
            body["project_revision"] = manifest["revision"]
        if group.get("prior_scenes"):
            body["joint"]["esd_control"] = queue.request(group["scene"])["esd_control"]
        return submit_run(body, selection=group.get("fixed_selection"))

    def exclusion_context(batch):
        """Read only the failed children's fixed, local ESD reports."""
        from .desktop_esd_exclusions import rejected_pairs, rejected_coreg_pair
        from .processing.native_pipeline import _safe_epoch_date
        from .desktop_jobs import owned_product_directory
        current = _status(queue, batch)
        if current["state"] == "ACTIVE":
            raise ValueError("Wait for the current run to finish")
        if current.get("blocked") or set(current["jobs"]) != set(current["planned"]):
            raise ValueError("ESD_EXCLUSION_SCOPE: an IW was not submitted")
        saved = _journal(queue, batch).with_suffix(".request")
        if sha256_file(saved) != current["request_sha256"]:
            raise ValueError("AOI configuration changed")
        body = read_json(saved, limit=8 * 1024**2)
        if body.get("project_id") != current["project_id"]:
            raise ValueError("Project changed")
        dates = [_safe_epoch_date(a["safe"]) for a in body["specification"]["acquisitions"]]
        candidates = {}
        for iw, job_id in current["jobs"].items():
            job = current["children"][iw]
            if job["state"] == "COMPLETED":
                continue
            code = (job.get("error") or {}).get("code")
            if job["state"] != "FAILED" or code not in ("ESD_AUTO_RETRY_FAILED", "ESD_PAIR_REJECTED"):
                raise ValueError("ESD_EXCLUSION_SCOPE: another failure needs attention first")
            root = owned_product_directory(queue._directory(job_id), "output/safe_stack")
            report_path = root / ("esd-coreg-rejection.json" if code == "ESD_PAIR_REJECTED" else "esd-auto-retry.json")
            from .path_safety import is_junction
            if report_path.is_symlink() or is_junction(report_path):
                raise ValueError("ESD_EXCLUSION_REPORT: linked report")
            report = read_json(report_path, limit=32 * 1024**2)
            parse = rejected_coreg_pair if code == "ESD_PAIR_REJECTED" else rejected_pairs
            for day, message in parse(report, body["specification"]["reference_date"], dates).items():
                candidates.setdefault(day, {})[iw] = message
        if not candidates:
            raise ValueError("ESD_EXCLUSION_SCOPE: no rejected automatic ESD pairs")
        return current, body, dates, candidates

    @app.get("/api/processing/iw-runs/{batch}/esd-exclusions")
    def esd_exclusions(batch: str):
        from .desktop_esd_exclusions import exclusion_request
        _, body, dates, candidates = exclusion_context(batch)
        # Keep the diagnosis visible even when excluding every date is infeasible.
        try:
            exclusion_request(body, dates, sorted(candidates), candidates)
        except ValueError as exc:
            return {"candidates": candidates, "retry_warning": str(exc)}
        return {"candidates": candidates, "retry_warning": None}

    @app.post("/api/processing/iw-runs/{batch}/retry-without-dates", status_code=201)
    def retry_without_dates(batch: str, selection: dict):
        if set(selection) != {"dates"}:
            raise ValueError("Select rejected dates")
        current, body, dates, candidates = exclusion_context(batch)
        if (current.get("auto_esd") or {}).get("state") in ("WAITING", "SUBMITTING", "LINKED"):
            raise ValueError("Automatic ESD retry is already enabled")
        revised = prepare_exclusion(current, body, dates, candidates, selection["dates"])
        return submit_run(revised, lineage=exclusion_lineage(current, candidates, selection["dates"]),
                          selection=current["planned"])

    def exclusion_lineage(current, candidates, selected):
        previous = current.get("esd_exclusions") or {}
        reasons = dict(previous.get("reasons", {}))
        reasons.update({d: candidates[d] for d in selected})
        return dict(previous_batch=current["id"],
                    root_batch=(current.get("auto_esd") or {}).get("root_batch", current["id"]),
                    reference_date=current.get("reference_date"),
                    dates=sorted(reasons), reasons=reasons)

    def prepare_exclusion(current, body, dates, candidates, selected):
        from .desktop_esd_exclusions import exclusion_request
        pid = current["project_id"]
        if pid and fingerprint(require_project(pid)[0]) != current["fingerprint"]:
            raise ValueError("Project inputs changed. Refresh the AOI.")
        revised = exclusion_request(body, dates, selected, candidates)
        # Do not silently change the spatial selection when the date set changes.
        previous = {iw: sorted(queue.request(j)["pair_config"]["selected_bursts"])
                    for iw, j in current["jobs"].items()}
        plan = plan_area(revised["area"], fixed_selection=previous)
        if {iw: sorted(ids) for iw, ids in _ready(plan).items()} != previous:
            raise ValueError("ESD_EXCLUSION_GEOMETRY: IW/burst selection changed; review the AOI manually")
        revised["plan_id"] = plan["id"]
        if pid:
            revised["project_revision"] = require_project(pid)[0]["revision"]
        return revised

    def visible_status(batch):
        """Follow automatic retries while retaining each original batch on disk."""
        seen = set()
        while batch not in seen:
            seen.add(batch)
            current = _status(queue, batch)
            control = current.get("auto_esd") or {}
            if control.get("state") == "LINKED":
                batch = control["next_batch"]
                continue
            if control.get("state") in ("WAITING", "SUBMITTING") and current["state"] != "ACTIVE":
                return {**current, "state": "ACTIVE", "auto_esd_pending": True}
            return current
        raise ValueError("ESD_EXCLUSION_LINEAGE: cyclic batch history")

    def advance_automatic():
        """Schedule at most one new batch per rejected set, outside the worker queue."""
        def save_control(path, control):
            # Other queue callbacks may have updated the group while a worker finished.
            with queue._mutex:
                latest = read_json(path)
                latest["auto_esd"] = control
                atomic_json(path, latest)
        for path in sorted(queue.root.glob("iw-*.json")):
            try:
                group = read_json(path)
            except (OSError, ValueError):
                continue
            control = group.get("auto_esd") or {}
            state = control.get("state")
            if state not in ("WAITING", "SUBMITTING"):
                continue
            batch = group["id"]
            try:
                current = _status(queue, batch)
                if state == "WAITING":
                    if current["state"] == "ACTIVE":
                        continue
                    failed = any(j["state"] == "FAILED" and
                                 (j.get("error") or {}).get("code") in ("ESD_AUTO_RETRY_FAILED", "ESD_PAIR_REJECTED")
                                 for j in current["children"].values())
                    if not failed:
                        control.update(state="DONE", outcome=current["state"])
                        save_control(path, control)
                        continue
                    _, _, _, candidates = exclusion_context(batch)
                    control.update(state="SUBMITTING", next_batch=uuid.uuid4().hex,
                                   selected=sorted(candidates), rejected=candidates)
                    save_control(path, control)
                next_batch = control["next_batch"]
                next_path = _journal(queue, next_batch)
                if next_path.exists():
                    child = read_json(next_path)
                    if (not child.get("submission_complete") or
                            (child.get("esd_exclusions") or {}).get("previous_batch") != batch):
                        raise ValueError("ESD_EXCLUSION_INTERRUPTED: retry submission was incomplete")
                else:
                    current, body, dates, candidates = exclusion_context(batch)
                    selected = control["selected"]
                    revised = prepare_exclusion(current, body, dates, candidates, selected)
                    submit_run(revised, batch=next_batch, selection=current["planned"],
                               lineage=exclusion_lineage(current, candidates, selected))
                control["state"] = "LINKED"
                save_control(path, control)
            except Exception as exc:
                control.update(state="STOPPED", reason=str(exc))
                save_control(path, control)

    from .desktop_esd_exclusions import AutoEsdSupervisor
    app.state.iw_supervisor = AutoEsdSupervisor(advance_automatic)

    @app.post("/api/processing/iw-runs/{batch}/esd-check", status_code=201)
    def check_again(batch: str, body: dict):
        """Only replace a rejected scene. Preserve every previous request and its evidence."""
        from .desktop_esd_review import normalize_control

        current = _status(queue, batch)
        if (
            set(body) != {"scene", "esd_control"}
            or current.get("scene") != body["scene"]
            or not current["children"].get("AOI", {}).get("needs_esd_check")
            or current["state"] == "ACTIVE"
        ):
            raise ValueError("Only the current ESD-blocked scene can be checked again")
        pid = current["project_id"]
        if pid and fingerprint(require_project(pid)[0]) != current["fingerprint"]:
            raise ValueError("Project inputs changed. Refresh the plan.")
        spec = queue.request(current["scene"])
        spec["esd_control"] = normalize_control(body["esd_control"], spec["esd_scope"])
        path = _journal(queue, batch)
        with queue._mutex:
            group = read_json(path)
            if group["scene"] != current["scene"] or queue.get(group["scene"])["state"] != "FAILED":
                raise ValueError("The scene has already changed")
            group.setdefault("prior_scenes", []).append(group["scene"])
            group["scene"] = _auxiliary(queue, spec, pid, "AOI · " + batch)["id"]
            atomic_json(path, group)
        if pid:
            try:
                add_run(pid, group["scene"], group["fingerprint"])
            except (OSError, ValueError, KeyError):
                with queue._mutex:
                    group = read_json(path)
                    group["project_saved"] = False
                    atomic_json(path, group)
        return _status(queue, batch)

    @app.post("/api/processing/iw-runs/{batch}/{action}")
    def change(batch: str, action: str):
        if action not in ("cancel", "resume", "remove"):
            raise ValueError("Expected cancel, resume or remove")
        with app.state.iw_supervisor.lock, queue._mutex:
            status = visible_status(batch)
            path = _journal(queue, status["id"])
            group = read_json(path)
            control = group.get("auto_esd")
            if action == "remove":
                if control:
                    control.update(state="STOPPED", reason="CANCELLED")
                for child in status["children"].values():
                    queue.remove(child["id"])
                group["removed_utc"] = utc_now()
                atomic_json(path, group)
                return {"removed": True, "id": status["id"]}
            if action == "cancel" and control and control["state"] in ("WAITING", "SUBMITTING"):
                control.update(state="STOPPED", reason="CANCELLED")
                atomic_json(path, group)
            for child in status["children"].values():
                if action == "cancel" and child["state"] in ("QUEUED", "RUNNING"):
                    queue.cancel(child["id"])
                if action == "resume" and status.get("separate") and child["id"] == status["scene"]:
                    continue
                if action == "resume" and child["resume_available"]:
                    queue.resume(child["id"])
                    if control and control.get("reason") == "CANCELLED":
                        control.update(state="WAITING")
                        control.pop("reason", None)
                        atomic_json(path, group)
            return visible_status(status["id"])
