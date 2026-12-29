"""Single-inversion AOI processing. Reuse only preparations bound to this exact batch."""

from __future__ import annotations

from pathlib import Path
import shutil
import time
import uuid

import numpy as np

from .desktop_jobs import atomic_json, read_json, sha256_file
from .desktop_multi_iw import _grid, _ready, _verified_stacks, split_requests
from .processing import native_pipeline as native
from .path_safety import is_junction


def plan_joint(plan, body):
    """Validate references, network, grid and solver controls before admitting work."""
    from isce2_s1.stack import _network
    from .processing.isce2_scene_embedded import _scene_ps_points
    from isce2_s1.pipeline import PairConfig

    joint = body["joint"]
    if (
        type(joint) is not dict
        or set(joint) - {"reference", "seconds", "parameters", "ps_points", "fallback", "esd_control"}
        or body.get("tie_grid_arcsec") is not None
    ):
        raise ValueError("JOINT_CONFIG: use a single grid and solver configuration")
    grid = _grid(plan["bbox"], joint.get("seconds"), joint=True)
    ref = joint.get("reference")
    if ref != "auto" and not (
        type(ref) is list
        and len(ref) == 2
        and all(type(i) is int and 0 <= i < n for i, n in zip(ref, (grid.height, grid.width)))
    ):
        raise ValueError("JOINT_REFERENCE: choose auto (relative only) or a common grid [row,column]")
    fallback = joint.get("fallback", False)
    if type(fallback) is not bool or (fallback and ref != "auto"):
        raise ValueError("Independent fallback needs explicit automatic relative reference selection")
    selected = _ready(plan)
    if not selected or not plan.get("identity"):
        raise ValueError("No common burst support")
    priors = body.get("settings", {})
    if (
        not isinstance(priors, dict)
        or set(priors) - set(selected)
        or any(type(v) is not dict or set(v) - {"esd_prior"} for v in priors.values())
    ):
        raise ValueError("Joint settings only accept an ESD prior for each selected IW")
    settings = {
        iw: {**priors.get(iw, {}), "bursts": {str(i): {} for i in ids}} for iw, ids in selected.items()
    }
    spec = body.get("specification")
    children = split_requests(plan, body["area"], spec, settings)
    pair = spec["pair_config"]
    pixels = grid.width * grid.height
    if pair.get("unwrap_method", PairConfig.unwrap_method) != "icu_tiled":
        maximum = pair.get("max_unwrap_pixels", PairConfig.max_unwrap_pixels)
        budget = pair.get("memory_limit_mb", PairConfig.memory_limit_mb)
        if (
            type(maximum) is not int
            or type(budget) is not int
            or pixels > maximum
            or pixels * 220 > budget * 1024**2
        ):
            raise ValueError("JOINT_GRID: increase spacing or use tiled ICU within the native memory budget")
    method = spec["kind"].removeprefix("safe_")
    dates = sorted(t[0] for t in plan["identity"][2])
    master = plan["reference_date"]
    if master not in dates or len(dates) != len(set(dates)):
        raise ValueError("JOINT_DATES: missing master or duplicate dates")
    params = joint.get("parameters", {})
    if type(params) is not dict or set(params) & {"reference_point_id", "reference_pixel", "reference_epoch"}:
        raise ValueError("Use joint.reference and the selected master for the shared datum")
    scene = dict(
        kind="scene_" + method,
        iw_scene=True,
        seconds=joint["seconds"],
        bbox=plan["bbox"],
        reference=ref,
        dates=dates,
        master=master,
        fallback=fallback,
    )
    if pair.get("coregistration") == "esd":
        from .desktop_esd_review import normalize_control

        scene["esd_scope"] = dict(
            track=plan["identity"][0],
            direction=plan["identity"][1],
            polarization=plan["polarization"],
            swaths=sorted(selected),
        )
        if "esd_control" in joint:
            scene["esd_control"] = normalize_control(joint["esd_control"], scene["esd_scope"])
    elif "esd_control" in joint:
        raise ValueError("ESD_CONTROL_SCOPE: geometry mode does not accept ESD control data")
    if method == "ps":
        if "connections" in spec or "pairs" in spec:
            raise ValueError("PS needs a reference-star network")
        edges = sorted(tuple(sorted((master, d))) for d in dates if d != master)
        scene.update(
            ps_execution=native._ps_execution(spec.get("ps_execution")),
            ps_points=_scene_ps_points(joint.get("ps_points"), grid),
        )
        parameters = native._parameters(params, method)
        native._ps_temporal_support(dates, master, parameters, source="Joint PS")
    else:
        if (
            "ps_points" in joint
            or "ps_execution" in spec
            or ("connections" in spec and "pairs" in spec)
            or (
                "pairs" in spec
                and (
                    type(spec["pairs"]) is not list
                    or any(
                        type(edge) is not list or len(edge) != 2 or not all(type(d) is str for d in edge)
                        for edge in spec["pairs"]
                    )
                )
            )
        ):
            raise ValueError("Invalid joint SBAS network")
        edges = _network(dates, spec.get("pairs"), spec.get("connections", 2))
        if (
            params.get("component_policy", "same_reference") != "same_reference"
            or params.get("correction_files")
            or params.get("uncertainty_mode") == "provided"
        ):
            raise ValueError("Joint SBAS requires same_reference and no external correction/covariance files")
        parameters = native._parameters(
            dict(
                params, reference_epoch=dates.index(master), reference_pixel=[0, 0] if ref == "auto" else ref
            ),
            method,
        )
        parameters.pop("reference_pixel")
    scene.update(parameters=parameters, pairs=[list(pair) for pair in edges])
    for iw, child in children.items():
        for key in ("pixel_roi", "connections", "pairs", "ps_execution"):
            child.pop(key, None)
        child["pair_config"]["unwrap"] = False
        child["kind"] = "safe_coreg"
    timeout = spec.get("timeout_seconds", 3600)
    if type(timeout) not in (int, float) or not 0 < timeout <= 604800:
        raise ValueError("Invalid joint timeout")
    scene["timeout_seconds"] = timeout
    return children, scene


def phase_fallback(queue, record):
    """Schedule independent inversions only for an opted-in failed overlap, never on cancellation."""
    from .desktop_multi_iw import _journal, _auxiliary

    if record["state"] != "FAILED" or (record.get("error") or {}).get("code") not in {
        "MOSAIC_PHASE_UNOBSERVABLE",
        "MOSAIC_PHASE_INCONSISTENT",
        "MOSAIC_PHASE_DISCONNECTED",
        "MOSAIC_LAYER_SUPPORT",
    }:
        return
    spec = queue.request(record["id"])
    if not spec.get("fallback") or len(spec["jobs"]) < 2:
        return
    path = _journal(queue, spec["batch"])
    group = read_json(path)
    if (
        group.get("scene") != record["id"]
        or group["jobs"] != spec["jobs"]
        or group["project_id"] != record["project_id"]
        or spec["reference"] != "auto"
        or sha256_file(queue.root / record["id"] / "request.json") != record["request_sha256"]
    ):
        raise ValueError("Fallback group identity mismatch")
    for iw, source in spec["jobs"].items():
        if iw in group.setdefault("separate", {}):
            continue
        task = dict(spec, jobs={iw: source}, requests={iw: spec["requests"][iw]}, fallback=False)
        child = _auxiliary(queue, task, group["project_id"], f"{iw} · separate · {group['id']}")
        group["separate"][iw] = child["id"]
        atomic_json(path, group)


def reference_candidates(exports, requested, job, *, point_ids=None, coherence_min=None, anchor_id=None):
    """Rank measured support only. No assumption of zero motion or absolute geodetic stability."""
    import h5py

    best = []
    anchor_item = None
    count = 0
    with h5py.File(exports["ifgramStack"], "r") as obs, h5py.File(exports["geometryRadar"], "r") as geom:
        edges, height, width = obs["unwrapPhase"].shape
        if not edges:
            raise ValueError("JOINT_REFERENCE: no measured edges")
        if point_ids is not None:
            if (
                point_ids.ndim != 1
                or not len(point_ids)
                or point_ids[0] < 0
                or point_ids[-1] >= height * width
                or np.any(point_ids[1:] <= point_ids[:-1])
            ):
                raise ValueError("JOINT_PS_IDS: expected unique ordered common cell IDs")
        rows = max(1, min(128, 131072 // width))
        for y in range(0, height, rows):
            stop = min(height, y + rows)
            at = np.s_[y:stop, :]
            valid = np.isfinite(geom["latitude"][at]) & np.isfinite(geom["longitude"][at])
            minimum = np.ones(valid.shape)
            total = np.zeros(valid.shape)
            for i in range(edges):
                job.check()
                chunk = np.s_[i, y:stop, :]
                c = obs["coherence"][chunk]
                valid &= (obs["connectComponent"][chunk] > 0) & np.isfinite(obs["unwrapPhase"][chunk])
                valid &= np.isfinite(c) & (c > 0) & (c <= 1)
                if coherence_min is not None:
                    valid &= c >= coherence_min
                minimum = np.minimum(c, minimum)
                total += c
            amp = np.zeros(valid.shape)
            if point_ids is not None:
                lo, hi = np.searchsorted(point_ids, [y * width, stop * width])
                sampled = np.zeros(valid.size, dtype=bool)
                sampled[point_ids[lo:hi] - y * width] = True
                amp = geom["amplitudeDispersion"][at]
                valid &= sampled.reshape(valid.shape) & np.isfinite(amp) & (amp >= 0)
            count += int(np.count_nonzero(valid))
            if requested != "auto":
                if not y <= requested[0] < stop:
                    continue
                only = np.zeros_like(valid)
                only[requested[0] - y, requested[1]] = True
                valid &= only
            if anchor_id is not None and y * width <= anchor_id < stop * width:
                idx = anchor_id - y * width
                if valid.flat[idx]:
                    anchor_item = (
                        -float(minimum.flat[idx]),
                        -float(total.flat[idx] / edges),
                        float(amp.flat[idx]),
                        anchor_id,
                    )
            ids = np.flatnonzero(valid)
            order = np.lexsort((ids, amp.flat[ids], -total.flat[ids], -minimum.flat[ids]))
            for idx in ids[order[:8]]:
                best.append(
                    (
                        -float(minimum.flat[idx]),
                        -float(total.flat[idx] / edges),
                        float(amp.flat[idx]),
                        y * width + int(idx),
                    )
                )
            best = sorted(best)[:8]
        if anchor_id is not None:
            if anchor_item is None:
                raise ValueError(
                    "JOINT_PS_DATUM: selected PS anchor lacks support on every reference-star edge"
                )
            best = ([anchor_item] + [item for item in best if item[3] != anchor_id])[:8]
        if not best:
            raise ValueError(
                "JOINT_REFERENCE: no eligible reference with finite, connected support on every edge"
            )
        candidates = []
        for low, avg, disp, idx in best:
            row, col = divmod(idx, width)
            candidates.append(
                dict(
                    cell=[row, col],
                    point_id=str(idx),
                    min_coherence=-low,
                    mean_coherence=-avg,
                    amplitude_dispersion=disp if point_ids is not None else None,
                    lon=float(geom["longitude"][row, col]),
                    lat=float(geom["latitude"][row, col]),
                )
            )
        # Diagnostic only. Different connected components never contribute an
        # unwrapped difference, and candidate agreement is not a stability test.
        anchor = tuple(candidates[0]["cell"])
        anchor_labels = obs["connectComponent"][:, *anchor]
        anchor_phase = obs["unwrapPhase"][:, *anchor].astype(float)
        for entry in candidates[1:]:
            job.check()
            cell = tuple(entry["cell"])
            shared = anchor_labels == obs["connectComponent"][:, *cell]
            delta = obs["unwrapPhase"][:, *cell].astype(float)[shared] - anchor_phase[shared]
            entry.update(
                shared_components=len(delta),
                relative_phase_rms_rad=float(np.sqrt(np.mean(delta**2))) if len(delta) else None,
            )
    return dict(
        requested=requested,
        selected=candidates[0],
        candidates=candidates,
        eligible=count,
        edges=edges,
        datum="RELATIVE_ONLY",
        stability_verified=False,
    )


def _scene(target, spec, job, verified):
    from dataclasses import replace
    from isce2_s1.archive_safe_reader import archive_session
    from isce2_s1.pipeline import PairConfig
    from isce2_s1.scene import process_scene_stack
    from .processing.ps import build_ps_stack_from_scene_export

    child, selection, inventories, options, prepared = verified
    ps = spec["kind"] == "scene_ps"
    config = replace(PairConfig(**child["pair_config"]), selected_bursts=None, unwrap=True)
    grid = _grid(spec["bbox"], spec["seconds"], joint=True)
    pixels = grid.height * grid.width
    estimate = pixels * (128 + 96 * len(spec["pairs"]) + 48 * len(spec["dates"])) + 64 * 1024**2
    if shutil.disk_usage(target).free < estimate:
        raise ValueError(
            f"JOINT_DISK: geographic products need approximately {estimate} free bytes plus radar files"
        )
    scene = target / "scene"
    job.step("scene")
    with archive_session(options):
        result = process_scene_stack(
            inventories,
            child["dem"],
            scene,
            grid=grid,
            swaths=sorted(selection),
            reference_date=spec["master"],
            pairs=spec["pairs"],
            config=config,
            selected_by_swath=selection,
            prepared_by_swath=prepared,
            pixel_roi={"space":"wgs84","bbox":spec["bbox"]},
            qualification_policy=child.get("qualification_policy"),
            export_mintpy=True,
            export_ps_candidates=ps,
            cancelled=job.cancelled,
            progress=lambda e: job.emit(e, component="scene"),
        )
    calibration = result.get("phase_calibration") or {}
    expected = {f"{iw}:burst:{b:04d}" for iw, indices in selection.items() for b in indices}
    if (
        result.get("status") != "COMPLETED"
        or result["dates"] != spec["dates"]
        or result["pairs"] != spec["pairs"]
        or calibration.get("global_phase_connected") is not True
        or set(calibration.get("layer_component", {})) != expected
        or len(result.get("overlap_measurements", [])) != len(spec["pairs"])
    ):
        raise ValueError("JOINT_SUPPORT: incomplete or disconnected spatiotemporal phase graph")
    supports = [m["iw_support"] for m in result["mosaics"].values()]

    # Min/max describe pairwise support, not a spatial intersection of all dates.
    def span(values):
        return [min(values), max(values)]

    support = dict(
        stage="WRAPPED_IFG",
        total_cells=pixels,
        pair_count=len(supports),
        by_swath={iw: span([s["by_swath"][iw] for s in supports]) for iw in selection},
        **{key: span([s[key] for s in supports]) for key in ("valid_cells", "overlap_cells", "gap_cells")},
    )
    execution = dict(exports=result["exports"], support=support)
    if ps:
        execution["ps_stack_input"] = build_ps_stack_from_scene_export(
            result["exports"],
            scene / "psinsar-input",
            points=spec["ps_points"],
            cancelled=job.cancelled,
            progress=job.emit,
        )
    return execution


def _exchange_files(scene, execution, job):
    """Limit reusable files to the fixed local paths used by the native readers."""
    from isce2_s1.runtime import sha256_file as digest

    files = [scene / "manifest.json"]
    for key in ("ifgramStack", "geometryRadar", "manifest"):
        path = Path(execution["exports"][key])
        if path.parent != scene / "inputs":
            raise ValueError("Unexpected export directory")
        files.append(path)
    if "ps_stack_input" in execution:
        root = scene / "psinsar-input"
        if Path(execution["ps_stack_input"]["stack_path"]) != root:
            raise ValueError("Unexpected PS input directory")
        files.extend(sorted(root.iterdir()))
    result = {}
    for path in files:
        if path.is_symlink() or path.parent.is_symlink() or is_junction(path.parent) or not path.is_file():
            raise ValueError("Incomplete or linked scene checkpoint")
        result[path.relative_to(scene).as_posix()] = digest(path, cancelled=job.cancelled)
    return result


def _retain_partial(path):
    if path.is_symlink() or is_junction(path):
        raise ValueError("Refusing linked output")
    if path.exists():
        path.rename(path.with_name(path.name + "-partial-" + uuid.uuid4().hex))


def _ps_datum(path, requested, job):
    import h5py

    with h5py.File(path, "r") as h:
        ids = h["point_ids"][:]
        if not len(ids):
            raise ValueError("JOINT_PS_IDS: no selected scatterers")
        reference_id = int(h["reference_point_ids"][0])
        ids_ordered = np.sort(ids)
        if (
            np.any(ids_ordered[1:] == ids_ordered[:-1])
            or not np.any(ids == reference_id)
            or (requested is not None and int(requested) != reference_id)
        ):
            raise ValueError("JOINT_PS_IDS: duplicate cells or missing reference")
        job.check()
        ok = h["fit_ok"][:].astype(bool)
        if np.any(h["reference_point_ids"][:] != reference_id) or not np.any(ok & (ids != reference_id)):
            raise ValueError(
                "JOINT_PS_DATUM: independent component references or no usable non-reference fit"
            )
        return int(ok.sum()), reference_id, ids_ordered


def run_joint(directory, spec, progress, cancelled):
    from isce2_s1.runtime import source_digest_session

    with source_digest_session() as verify_source:
        result = _run_joint(directory, spec, progress, cancelled, verify_source)
    # No completion receipt until every source has passed the final identity check.
    atomic_json(directory / "output" / "job.json", result)
    return result


def _run_joint(directory, spec, progress, cancelled, verify_source):
    started = time.monotonic()
    record = read_json(directory / "job.json")
    job = native._Job(spec["timeout_seconds"], progress, cancelled)
    job.step("stack_verify")
    verified = _verified_stacks(directory, spec, job.cancelled, verify_source=verify_source)
    target = directory / "output"
    if target.is_symlink() or is_junction(target):
        raise ValueError("Unexpected output link")
    target.mkdir(exist_ok=True)
    from .desktop_esd_review import check_esd

    esd = check_esd(target, spec, verified[-1])
    checkpoint = target / "joint-scene.json"
    scene = target / "scene"
    if checkpoint.is_symlink() or scene.is_symlink() or is_junction(scene):
        raise ValueError("Unexpected checkpoint link")
    identity = dict(
        engine=native._native_resume_engine_fingerprint(spec),
        request=record["request_sha256"],
        links={iw: v["link"] for iw, v in verified[-1].items()},
    )
    pins = record.get("iw_checkpoints", {})
    solver = target / "joint-solver.json"
    if solver.is_symlink():
        raise ValueError("Unexpected solver receipt link")
    for item in (checkpoint, solver):
        if item.name in pins and (not item.is_file() or sha256_file(item) != pins[item.name]):
            raise ValueError("JOINT_CHECKPOINT: a committed receipt is missing or changed")
    if checkpoint.name in pins:
        saved = read_json(checkpoint, limit=16 * 1024**2)
        execution = saved["execution"]
        if saved["identity"] != identity or saved["files"] != _exchange_files(scene, execution, job):
            raise ValueError("JOINT_CHECKPOINT: scene request, engine or exchange changed")
        job.emit(dict(stage="WORKFLOW_STEP", workflow_reused=["scene"]))
    else:
        # An interrupted worker may leave uncommitted files without queue provenance.
        _retain_partial(checkpoint)
        _retain_partial(scene)
        execution = _scene(target, spec, job, verified)
        saved = dict(
            attempt=record["attempt"],
            identity=identity,
            execution=execution,
            files=_exchange_files(scene, execution, job),
        )
        atomic_json(checkpoint, saved)
    ps = spec["kind"] == "scene_ps"
    params = dict(spec["parameters"])
    if ps:
        # Native selection uses observed availability and coherence of retained
        # PS. Verify its actual datum after inversion, including every edge.
        params["reference_point_id"] = None
        if spec["reference"] != "auto":
            row, col = spec["reference"]
            width = _grid(spec["bbox"], spec["seconds"], joint=True).width
            params["reference_point_id"] = str(row * width + col)
    else:
        report = reference_candidates(
            execution["exports"], spec["reference"], job, coherence_min=params.get("coherence_min")
        )
        params["reference_pixel"] = report["selected"]["cell"]
    records = []
    if esd is not None:
        native._track_scene_record(records, target / "esd-check.json", job)
    for path in (scene / "manifest.json", checkpoint):
        native._track_scene_record(records, path, job)
    products = []
    stages = {}
    reuse = solver.name in pins
    scene_digest = sha256_file(checkpoint)
    if reuse:
        stage = read_json(solver)
        name = "ps" if ps else "sbas"
        if (
            checkpoint.name not in pins
            or stage.get("scene_sha256") != scene_digest
            or stage.get("stage") != name
            or stage.get("parameters") != params
        ):
            raise ValueError("JOINT_CHECKPOINT: incompatible inversion receipt")
        from .desktop_jobs import owned_product_directory

        folder = owned_product_directory(target, "ps" if ps else "sbas/geographic_scene")
        data = folder / ("result.h5" if ps else "native_sbas.h5")
        journal = folder / (
            ("tiled_run_state.json" if spec["ps_execution"]["mode"] == "tiled" else "run_state.json")
            if ps
            else "run.json"
        )
        if (
            data.is_symlink()
            or journal.is_symlink()
            or native._record(data, job)["sha256"] != stage["data_sha256"]
            or native._record(journal, job)["sha256"] != stage["receipt_sha256"]
        ):
            raise ValueError("JOINT_CHECKPOINT: the committed inversion changed")
        stages[name] = stage
    else:
        # Keep unfinished work for diagnostics. Never import partial arrays.
        _retain_partial(solver)
        for name in ("ps", "sbas", "ps_inputs"):
            _retain_partial(target / name)

    def commit(name, **values):
        if not reuse:
            atomic_json(
                solver,
                dict(
                    stage=name,
                    attempt=record["attempt"],
                    parameters=params,
                    scene_sha256=scene_digest,
                    **values,
                ),
            )

    native._solve_scene_products(
        dict(spec, parameters=params),
        target,
        job,
        execution,
        resume=reuse,
        state={"completed_stages": stages},
        commit_stage=commit,
        records=records,
        products=products,
    )
    if len(products) != 1:
        raise ValueError("Expected one verified geographic product")
    if ps:
        count, anchor, ids = _ps_datum(target / "ps" / "result.h5", params["reference_point_id"], job)
        report = reference_candidates(
            execution["exports"], spec["reference"], job, point_ids=ids, anchor_id=anchor
        )
    else:
        count = read_json(target / "sbas/geographic_scene/run.json")["pixel_counts"]["SOLVED"]
    report.update(
        esd=esd,
        support=execution["support"],
        reused_inversion=reuse,
        fit_count=count,
        links=identity["links"],
        master=spec["master"],
        scene_sha256=saved["files"]["manifest.json"],
    )
    atomic_json(target / "reference.json", report)
    native._track_scene_record(records, target / "reference.json", job)
    job.step("publish")
    native._unchanged(records)
    result = dict(
        schema_version=native.RESULT_SCHEMA_VERSION,
        kind=spec["kind"],
        state="COMPLETED",
        products=products,
        report=report,
        elapsed_seconds=time.monotonic() - started,
        scientific_readiness="NOT_VALIDATED",
        scientific_acceptance=False,
        sources=[{k: item[k] for k in ("path", "sha256", "bytes")} for item in records],
    )
    return result
