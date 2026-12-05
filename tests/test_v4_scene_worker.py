"""V4 end-to-end scene worker acceptance on explicitly synthetic SAFE inputs."""
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import h5py
import numpy as np
import pytest
import tifffile

from fixtures import DEFAULT_TIME, make_eof, synthetic_orbit
from insar_monitor.processing.isce2_embedded import preparation_digest
from insar_monitor.processing.native_pipeline import preflight_native_job
from insar_monitor.processing.isce2_scene_embedded import installed_scene_build_digest
from insar_monitor.processing.native_sbas_workflow import STATUS_CODES
from isce2_s1.esd_prior import normalize_esd_prior
from isce2_s1.mosaic import MosaicConfig
from isce2_s1.safe import read_safe
from test_native_desktop import (ORIGIN, TOKEN, assert_observation_bundle_parity,
    authenticate, client_for, contracted_sbas_specification, finish,
    use_source_tree_for_worker)
from test_scene import config as scene_config, multi_scenes


def _utc(seconds):
    return datetime.fromtimestamp(float(seconds), timezone.utc).isoformat()


def _asset(path, root, kind, identifier, burst_id=None):
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    record = {"kind": kind, "source": "V4_SYNTHETIC_ACCEPTANCE_ONLY", "identifier": identifier,
        "relative_path": path.resolve().relative_to(root.resolve()).as_posix(),
        "size_bytes": path.stat().st_size, "sha256": digest,
        "verified_size_bytes": path.stat().st_size, "verified_sha256": digest}
    if burst_id is not None:
        record["burst_id"] = burst_id
    return record


def _write_scene_raster(path, values, nodata):
    height, width = values.shape
    scale = 20. / (width - 1)
    tifffile.imwrite(path, values, metadata=None, extratags=[
        (33550, "d", 3, (scale, scale, 0.), False),
        (33922, "d", 6, (0., 0., 0., -10., 10., 0.), False),
        (34735, "H", 16, (1, 1, 0, 3, 1024, 0, 1, 2,
                          1025, 0, 1, 2, 2048, 0, 1, 4326), False),
        (42113, "s", 0, str(nodata), False),
    ])
    return {"crs": "EPSG:4326", "width": width, "height": height,
        "geotransform": [-10., scale, 0., 10., 0., -scale], "grid_id": "V4_SYNTHETIC_GRID"}


def _scene_spec(tmp_path, kind, *, ps_mode="standard", bursts=1):
    epochs = 5 if kind == "scene_ps" else 3
    phases = (0., .1, .2, .3, .4) if kind == "scene_ps" else (0., .4, .9)
    root = tmp_path / "scene-assets"
    root.mkdir()
    safes, _, grid = multi_scenes(root, phases=phases, bursts=bursts, swaths=("IW2",))
    raster_shape = (80, 80)
    dem = root / "synthetic-ellipsoid-dem.tif"
    mask = root / "synthetic-valid-mask.tif"
    grid_contract = _write_scene_raster(dem, np.zeros(raster_shape, np.float32), -9999.)
    _write_scene_raster(mask, np.ones(raster_shape, np.uint8), 255)

    acquisitions, orbits, acquisition_paths = [], [], {}
    for index, safe in enumerate(safes):
        timestamp = DEFAULT_TIME + index * 12 * 86400
        swath = read_safe(safe, swath="IW2")
        acquisition_id = swath.acquisition_id
        orbit_id = f"synthetic-orbit-{index}"
        orbit_path = make_eof(root / f"{orbit_id}.EOF", orbit=synthetic_orbit(timestamp),
                              start_time=timestamp)
        measurement = next((safe / "measurement").glob("*.tiff"))
        annotation = next((safe / "annotation").glob("*.xml"))
        burst_layout = [f"BURST-{burst.index + 1}" for burst in swath.bursts]
        acquisitions.append({
            "acquisition_id": acquisition_id,
            "scene_id": f"V4_SYNTHETIC_{index}",
            "platform": "Sentinel-1" + swath.platform[-1],
            "mode": swath.mode,
            "swath": swath.swath,
            "polarization": swath.polarization,
            "direction": swath.direction,
            "relative_orbit": swath.relative_orbit,
            "start_utc": _utc(timestamp),
            "stop_utc": _utc(timestamp + 5.),
            "burst_layout": burst_layout,
            "assets": [
                *[_asset(measurement, root, "SLC_BURST", f"synthetic-slc-{index}-{burst_id}", burst_id)
                    for burst_id in burst_layout],
                _asset(annotation, root, "ANNOTATION", f"synthetic-annotation-{index}"),
                _asset(safe / "manifest.safe", root, "MANIFEST", f"synthetic-manifest-{index}"),
            ],
            "compatible_orbit_ids": [orbit_id],
        })
        orbits.append({
            "asset": _asset(orbit_path, root, "ORBIT", orbit_id),
            "orbit_type": "POEORB",
            "platform": "Sentinel-1" + swath.platform[-1],
            "valid_from_utc": _utc(timestamp - 80.),
            "valid_to_utc": _utc(timestamp + 80.),
            "product_version": "SYNTHETIC_TEST_ONLY",
        })
        acquisition_paths[acquisition_id] = {"safe": str(safe), "orbit": str(orbit_path)}

    pair_config = scene_config()
    engine_digest = installed_scene_build_digest()
    manifest = {
        "schema_version": "1.0",
        "kind": "SAR_INPUT_PREPARATION_MANIFEST_NOT_PROCESSED",
        "status": "INPUTS_VERIFIED",
        "processing_executed": False,
        "scientific_readiness": "NOT_VALIDATED",
        "selected_plan_hash": "a" * 64,
        "source_commit": "V4_SYNTHETIC_ACCEPTANCE_ONLY",
        "acquisitions": acquisitions,
        "orbits": orbits,
        "geoid": None,
        "height_conversion": "NONE",
        "expected_height_reference": "ELLIPSOIDAL_H",
        "dem": {"asset": _asset(dem, root, "DEM", "synthetic-dem"),
            "grid": grid_contract, "height_reference": "ELLIPSOIDAL_H", "height_units": "m",
            "vertical_datum": "WGS84", "nodata": -9999., "version": "SYNTHETIC_TEST_ONLY"},
        "masks": [{"asset": _asset(mask, root, "MASK", "synthetic-valid-mask"),
            "purpose": "VALID_SAMPLE", "grid": grid_contract,
            "parameters": {"test_only": True}, "values": {"valid": 1, "invalid": 0, "nodata": 255},
            "exclusion_reasons": {"0": "synthetic acceptance fixture"}}],
        "engine": {"name": "isce2-s1", "version": __import__("isce2_s1").__version__,
            "build_digest": engine_digest},
        "master_selection": {"master_acquisition_id": acquisitions[1]["acquisition_id"]},
        "parameters": {"isce2_s1": json.loads(json.dumps(asdict(pair_config))),
            "export_mintpy": True, "connections": 2},
    }
    manifest["preparation_id"] = preparation_digest(manifest)
    preparation_path = root / "synthetic-preparation-IW2.json"
    preparation_path.write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True,
        indent=2, allow_nan=False) + "\n", encoding="utf-8")

    if kind == "scene_sbas":
        parameters = {"reference_pixel": [50, 70], "reference_epoch": 0,
            "uncertainty_mode": "none"}
    else:
        parameters = {"reference_point_id": 52 * grid.width + 72,
            "selection": {"min_observations": 4, "dem_error_max_m": 0, "null_samples": 256},
            "estimation": {"estimate_dem": False, "min_observations": 4}}
    spec = {"schema_version": "insar-native-job/1", "kind": kind,
        "preparation_manifests": {"IW2": str(preparation_path)},
        "acquisition_paths": {"IW2": acquisition_paths}, "asset_root": str(root),
        "dem": str(dem), "pair_config": asdict(pair_config),
        "grid": asdict(grid), "mosaic_config": asdict(MosaicConfig(minimum_overlap_samples=24)),
        "parameters": parameters}
    if kind == "scene_ps":
        spec["ps_points"] = {"window": [20, 80, 20, 120], "stride": [4, 4]}
        spec["ps_execution"] = {"mode": ps_mode}
    assert len(acquisitions) == epochs
    return spec, grid


@pytest.mark.parametrize(
    ("kind", "bursts", "ready"),
    [
        ("scene_sbas", 1, False),
        ("scene_ps", 1, False),
        ("scene_sbas", 2, True),
        ("scene_ps", 2, True),
    ],
)
def test_scene_esd_overlap_is_admitted_before_queueing(tmp_path, kind, bursts, ready):
    spec, _ = _scene_spec(tmp_path, kind, bursts=bursts)
    manifest_path = Path(spec["preparation_manifests"]["IW2"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    reference_id = manifest["master_selection"]["master_acquisition_id"]
    prior = {
        "schema_version": "isce2-s1-esd-prior/1",
        "axis": "secondary_azimuth_sampling_row",
        "source": {
            "kind": "external_estimator",
            "method": "synthetic acceptance fixture",
            "reference": "test-only",
            "created_utc": "2000-01-01T00:00:00Z",
        },
        "pairs": [
            {
                "reference_acquisition_id": reference_id,
                "secondary_acquisition_id": item["acquisition_id"],
                "center_pixels": 0.0,
                "half_width_pixels": 0.05,
            }
            for item in manifest["acquisitions"]
            if item["acquisition_id"] != reference_id
        ],
    }
    spec["pair_config"].update(coregistration="esd", esd_prior=normalize_esd_prior(prior))
    manifest["parameters"]["isce2_s1"] = spec["pair_config"]
    manifest["preparation_id"] = preparation_digest(manifest)
    manifest_path.write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8")

    result = preflight_native_job(spec)
    assert result["ready"] is ready, result["blocking_issues"]
    if ready:
        scopes = result["inventory"]["esd_adjacent_overlap_by_swath_acquisition"]
        assert scopes
        assert all(scope["adjacent_overlaps"] for scope in scopes.values())
        prior_scope = result["inventory"]["esd_prior_scope"]
        assert prior_scope["pairs_by_swath"]["IW2"]
        assert len(prior_scope["all_pairs"]) == len(manifest["acquisitions"]) - 1
    else:
        assert any(issue["code"] == "ESD_OVERLAP_REQUIRED" for issue in result["blocking_issues"])


@pytest.mark.parametrize("kind", ["scene_sbas", "scene_ps"])
@pytest.mark.parametrize("prior_mode", ["missing", "incomplete", "wrong_scope"])
def test_scene_esd_prior_is_checked_during_admission(tmp_path, kind, prior_mode):
    spec, _ = _scene_spec(tmp_path, kind, bursts=2)
    manifest_path = Path(spec["preparation_manifests"]["IW2"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    reference_id = manifest["master_selection"]["master_acquisition_id"]
    pairs = [{"reference_acquisition_id": reference_id,
        "secondary_acquisition_id": item["acquisition_id"], "center_pixels": 0.0,
        "half_width_pixels": 0.05}
        for item in manifest["acquisitions"] if item["acquisition_id"] != reference_id]
    if prior_mode == "incomplete":
        pairs = pairs[:1]
    elif prior_mode == "wrong_scope":
        secondary_id = pairs[0]["secondary_acquisition_id"]
        pairs.append({"reference_acquisition_id": secondary_id,
            "secondary_acquisition_id": reference_id, "center_pixels": 0.0,
            "half_width_pixels": 0.05})
    prior = {"schema_version": "isce2-s1-esd-prior/1",
        "axis": "secondary_azimuth_sampling_row",
        "source": {"kind": "external_estimator", "method": "synthetic admission fixture",
            "reference": "test-only", "created_utc": "2000-01-01T00:00:00Z"},
        "pairs": pairs}
    spec["pair_config"].update(coregistration="esd")
    if prior_mode != "missing":
        spec["pair_config"]["esd_prior"] = normalize_esd_prior(prior)
    manifest["parameters"]["isce2_s1"] = spec["pair_config"]
    manifest["preparation_id"] = preparation_digest(manifest)
    manifest_path.write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8")

    result = preflight_native_job(spec)

    assert result["ready"] is False
    codes = {issue["code"] for issue in result["blocking_issues"]}
    expected = {"missing": "ESD_PRIOR_MISSING", "incomplete": "ESD_PRIOR_PAIR_MISSING",
        "wrong_scope": "ESD_PRIOR_PAIR_UNUSED"}[prior_mode]
    assert expected in codes


def _run_scene_job(tmp_path, monkeypatch, kind, *, ps_mode="standard"):
    use_source_tree_for_worker(monkeypatch)
    spec, grid = _scene_spec(tmp_path, kind, ps_mode=ps_mode)
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        preflight = client.post("/api/preflight", json={"specification": spec}, headers=headers)
        assert preflight.status_code == 200, preflight.text
        assert preflight.json()["ready"] is True, preflight.json()
        submitted = client.post("/api/jobs", json={"specification": spec, "label": f"V4 {kind}"},
                                headers=headers)
        assert submitted.status_code == 201, submitted.text
        job_id = submitted.json()["id"]
        record = finish(client.app.state.queue, job_id, timeout=1200)
        assert record["state"] == "COMPLETED", record
        assert record["result"]["kind"] == kind
        assert record["result"]["scientific_acceptance"] is False
        assert record["result"]["scientific_readiness"] == "NOT_VALIDATED"

        map_response = client.get(f"/api/jobs/{job_id}/map", headers=headers)
        assert map_response.status_code == 200, map_response.text
        output = Path(record["output_directory"])
        product = output / record["completion"]["products"][0]["directory"]
        contract = json.loads((product / "geometry_time_contract.json").read_text(encoding="utf-8"))
        assert contract["time"]["axis_time_basis"] == "UTC_INSTANT"
        assert len(contract["time"]["acquisition_instants_utc"]) == (5 if kind == "scene_ps" else 3)
        descriptor = record["completion"]["products"][0]
        from insar_monitor.desktop_comparison import completed_product_descriptor
        comparison_descriptor = completed_product_descriptor(client.app.state.queue.root, job_id, 0)
        assert comparison_descriptor["parent_job_kind"] == kind
        assert comparison_descriptor["product_kind"] == descriptor["kind"]

        if kind == "scene_sbas":
            assert map_response.json()["kind"] == "raster"
            with h5py.File(product / "native_sbas.h5", "r") as handle:
                status = np.asarray(handle["status"])
                assert int(np.count_nonzero(status == STATUS_CODES["REFERENCE_ANCHOR"])) == 1
                row, column = map(int, np.argwhere(status == STATUS_CODES["SOLVED"])[0])
                series = np.asarray(handle["timeseries"][:, row, column], dtype=float)
                assert series.shape == (3,) and np.isfinite(series).all()
                assert series[0] == pytest.approx(0., abs=1e-12)
                displacement = np.asarray(handle["timeseries"][:], dtype=float)
                solved = status == STATUS_CODES["SOLVED"]
                median_epoch_one_m = float(np.nanmedian(displacement[1][solved]))
                # The controlled phase shift is spatially uniform, so the
                # declared reference-pixel rebase must remove it everywhere.
                assert median_epoch_one_m == pytest.approx(0., abs=5e-4)
            pixel = client.get(f"/api/jobs/{job_id}/pixel?row={row}&column={column}", headers=headers)
            assert pixel.status_code == 200, pixel.text
            assert len(pixel.json()["displacement_mm"]) == 3
            selector = {"row": row, "column": column}
        else:
            assert map_response.json()["kind"] == "points"
            with h5py.File(product / "result.h5", "r") as handle:
                ids = np.asarray(handle["point_ids"], dtype=np.int64)
                reference_id = 52 * grid.width + 72
                position = int(np.flatnonzero(ids == reference_id)[0])
                velocity = np.asarray(handle["velocity_mm_year"], dtype=float)
                displacement = np.asarray(handle["displacement_mm"], dtype=float)
                assert displacement.shape[1] == 5
                assert np.allclose(displacement[position], 0., atol=1e-5)
                assert abs(float(velocity[position])) < 1e-5
                point_id = str(int(ids[0]))
            pixel = client.get(f"/api/jobs/{job_id}/pixel?point_index=0", headers=headers)
            assert pixel.status_code == 200, pixel.text
            assert len(pixel.json()["displacement_mm"]) == 5
            selector = {"point_id": point_id}

        bundle = assert_observation_bundle_parity(client, job_id, headers, selector,
            expected_product=descriptor)
        assert bundle["product"]["directory"] == descriptor["directory"]
        assert bundle["scientific_acceptance"] is False

        geometry_assets = ([contract["geometry_asset"]] if isinstance(contract.get("geometry_asset"), dict)
            else contract.get("geometry_assets", []))
        assert geometry_assets
        asset = geometry_assets[0]
        geometry_path = output / asset["path_relative_to_job"]
        original = geometry_path.read_bytes()
        geometry_path.write_bytes(original + b"V4 tamper")
        csv_endpoint = f"/api/jobs/{job_id}/observations.csv"
        bundle_endpoint = f"/api/jobs/{job_id}/observations.bundle.json"
        assert client.get(csv_endpoint, params=selector, headers=headers).status_code == 400
        assert client.get(bundle_endpoint, params=selector, headers=headers).status_code == 400


def test_v4_scene_sbas_actual_worker_preflight_open_export_and_numeric_truth(tmp_path, monkeypatch):
    _run_scene_job(tmp_path, monkeypatch, "scene_sbas")


@pytest.mark.parametrize("mode", ["standard", "tiled"])
def test_v4_scene_ps_actual_worker_preflight_open_export_and_reference_truth(tmp_path, monkeypatch, mode):
    _run_scene_job(tmp_path, monkeypatch, "scene_ps", ps_mode=mode)


def test_v4_actual_completed_sbas_workers_produce_verified_comparison_report(tmp_path, monkeypatch):
    use_source_tree_for_worker(monkeypatch)
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        jobs = []
        policy = {"schema_version": "insar-numerical-policy/1",
            "velocity_tolerance_mm_year": .5, "displacement_tolerance_mm": 1.,
            "min_common_points": 4, "frozen_at_utc": "2024-01-01T00:00:00.000000Z"}
        for role in ("candidate", "reference"):
            inputs = tmp_path / role
            inputs.mkdir()
            spec, _ = contracted_sbas_specification(inputs, exact_time=True)
            preflight = client.post("/api/preflight", json={"specification": spec}, headers=headers)
            assert preflight.status_code == 200 and preflight.json()["ready"] is True
            if role == "candidate":
                from insar_monitor.processing.native_sbas_io import StackReader
                with StackReader(spec["input"]) as reader:
                    input_contract = reader.metadata["geometry_time_contract"]
                plan = {"schema_version": "insar-sbas-observation-plan/1",
                    "plan_id": "v4-actual-worker-sbas-plan", "grid_id": input_contract["grid_id"],
                    "pixels": [[0, 1], [0, 2], [1, 1], [1, 2]],
                    "reference_pixel": [0, 2], "reference_date": input_contract["time"]["date_labels"][0]}
                bound = client.post("/api/validation-protocol/bind", headers=headers, json={
                    "specification": preflight.json()["normalized_specification"],
                    "protocol_id": "v4-actual-worker-sbas-preregistration", "policy": policy, "plan": plan})
                assert bound.status_code == 200, bound.text
                spec = bound.json()["normalized_specification"]
            submitted = client.post("/api/jobs", json={"specification": spec, "label": f"V4 {role}"},
                                    headers=headers)
            assert submitted.status_code == 201, submitted.text
            jobs.append(submitted.json()["id"])

        records = [finish(client.app.state.queue, job_id, timeout=60) for job_id in jobs]
        assert all(record["state"] == "COMPLETED" for record in records), records
        contract = json.loads((Path(records[0]["output_directory"]) / "sbas" /
                               "geometry_time_contract.json").read_text(encoding="utf-8"))
        comparison = client.post("/api/comparisons", headers=headers, json={
            "candidate": {"job_id": jobs[0], "product_index": 0},
            "reference": {"job_id": jobs[1], "product_index": 0},
            "policy": policy, "plan": plan,
        })
        assert comparison.status_code == 201, comparison.text
        report_job = finish(client.app.state.queue, comparison.json()["id"], timeout=60)
        assert report_job["state"] == "COMPLETED", report_job
        response = client.get(f"/api/comparisons/{report_job['id']}/report", headers=headers)
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["decision"] == "NUMERICAL_PASS", report
        assert report["scientific_readiness"] == "NOT_VALIDATED"
        assert report["scientific_acceptance"] is False
