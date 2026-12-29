import json
from pathlib import Path
import h5py
import numpy as np
import pytest
from test_multi_iw import inputs
from test_native_desktop import authenticate, client_for, finish, use_source_tree_for_worker


def data(tmp_path, method):
    body = inputs(tmp_path, method, zipped=True)
    params = body.pop("settings")["IW1"]["bursts"]["0"]["parameters"]
    for key in ("reference_point_id", "reference_pixel", "reference_epoch"):
        params.pop(key, None)
    body["joint"] = dict(reference="auto", seconds=0.5, parameters=params)
    if method == "ps":
        body["joint"]["ps_points"] = dict(window=None, stride=[4, 4])
    return body


@pytest.mark.parametrize("method", ["sbas", "ps"])
def test_joint_workers(tmp_path, monkeypatch, method):
    use_source_tree_for_worker(monkeypatch)
    body = data(tmp_path, method)
    url = "/api/processing/iw-runs"
    with client_for(tmp_path) as client:
        h = authenticate(client)
        if method == "sbas":
            project = client.post(
                "/api/projects", headers=h, json=dict(parent_directory=str(tmp_path), name="Тест проекту")
            ).json()["project"]
            body.update(project_id=project["id"], project_revision=project["revision"])
        response = client.post(url, json=body, headers=h)
        assert response.status_code == 201, response.text
        run = response.json()
        assert not run["blocked"] and not run.get("project_saved") is False, run
        queue = client.app.state.queue
        for iw, job_id in run["jobs"].items():
            job = finish(queue, job_id, 90)
            assert job["state"] == "COMPLETED", job.get("error")
        job = finish(queue, run["scene"], 120)
        assert job["state"] == "COMPLETED", job.get("error")
        result = job["result"]
        assert len(result["products"]) == 1 and result["products"][0]["kind"] == method
        assert result["report"]["fit_count"] > 0
        support = result["report"]["support"]
        assert set(support["by_swath"]) == {"IW1", "IW2"}
        assert support["overlap_cells"][0] > 0 and support["gap_cells"][0] > 0
        assert support["valid_cells"][0] + support["gap_cells"][1] == support["total_cells"]
        mosaics = json.loads((Path(job["output_directory"]) / "scene/manifest.json").read_text())["mosaics"]
        for mosaic in mosaics.values():
            counts = mosaic["iw_support"]
            assert sum(counts["by_swath"].values()) - counts["overlap_cells"] == mosaic["valid_pixels"]
        assert result["report"]["stability_verified"] is False
        assert result["scientific_acceptance"] is False
        root = Path(job["output_directory"]) / "scene"
        assert result["report"]["candidates"][1]["shared_components"] > 0
        assert result["report"]["edges"] == (4 if method == "ps" else 3)
        # This fixture has a uniform imposed temporal phase plus IW biases.
        # The variation remaining after spatial referencing should be tiny.
        if method == "ps":
            with h5py.File(root.parent / "ps/result.h5") as f:
                assert np.unique(f["point_ids"][:]).size == len(f["point_ids"])
                assert set(f["reference_point_ids"][:]) == {int(result["report"]["selected"]["point_id"])}
                assert np.nanmax(abs(f["displacement_mm"][:])) < 0.005
        else:
            with h5py.File(root.parent / "sbas/geographic_scene/native_sbas.h5") as f:
                assert np.nanmax(abs(f["timeseries"][:])) < 0.000005
                assert f["status"][tuple(result["report"]["selected"]["cell"])] == 2
        for iw in run["jobs"]:
            receipt = json.loads((root / "subswaths" / iw / "manifest.json").read_text())
            assert receipt["coreg_source"]["job_id"] == run["jobs"][iw]
    with client_for(tmp_path) as client:
        status = client.get(url + "/" + run["id"], headers=authenticate(client)).json()
        assert status["combined_time_series"] and status["merge"] == "RELATIVE_SERIES"


def test_failed_tie_keeps_independent_solutions(tmp_path, monkeypatch):
    use_source_tree_for_worker(monkeypatch)
    body = data(tmp_path, "sbas")
    body["joint"].update(seconds=15, fallback=True)
    url = "/api/processing/iw-runs"
    with client_for(tmp_path) as client:
        h = authenticate(client)
        run = client.post(url, json=body, headers=h).json()
        q = client.app.state.queue
        job = finish(q, run["scene"], 100)
        assert job["state"] == "FAILED" and job["error"]["code"].startswith("MOSAIC_PHASE"), job.get("error")
        group = client.get(url + "/" + run["id"], headers=h).json()
        assert sorted(group["separate"]) == ["IW1", "IW2"], (
            group.get("children", {}).get("AOI", {}).get("fallback_error")
        )
        for iw, job_id in group["separate"].items():
            item = finish(q, job_id, 80)
            assert item["state"] == "COMPLETED", item.get("error")
            assert item["result"]["report"]["links"][iw]["job_id"] == run["jobs"][iw]
        final = client.get(url + "/" + run["id"], headers=h).json()
        assert not final["combined_time_series"] and final["merge"] == "SEPARATE_PRODUCTS"


@pytest.mark.parametrize("phase_step", [True, False])
def test_three_iw_esd(tmp_path, monkeypatch, phase_step):
    import test_scene
    from copy import deepcopy

    if not phase_step:
        # Cancel only the fixture's 0.07 rad/epoch inter-burst contribution
        # before TIFF quantisation. Preserve the swath bias and all native gates.
        make_safe = test_scene.make_safe

        def generate(directory, data, **kw):
            epoch = int(Path(directory).name.split("-")[0].removeprefix("epoch"))
            correction = epoch * 0.07 * np.arange(len(data), dtype=float)[:, None, None]
            return make_safe(directory, (data * np.exp(1j * correction)).astype(np.complex64), **kw)

        monkeypatch.setattr(test_scene, "make_safe", generate)
    from test_end_to_end import esd_prior
    from insar_monitor.desktop_joint import plan_joint
    from insar_monitor.desktop_multi_iw import plan_area

    use_source_tree_for_worker(monkeypatch)
    body = inputs(tmp_path, "sbas", bursts=2, swaths=("IW1", "IW2", "IW3"))
    safe = [a["safe"] for a in body["area"]["acquisitions"]]
    body["specification"]["pair_config"].update(
        coregistration="esd",
        esd_range_step=2,
        esd_azimuth_step=1,
        esd_minimum_samples=32,
        esd_residual_tolerance_pixels=0.003,
    )
    body["joint"] = dict(reference="auto", seconds=1, parameters=dict(uncertainty_mode="none"))
    body["settings"] = {}
    with pytest.raises(ValueError, match="ESD"):
        plan_joint(plan_area(body["area"]), body)
    for iw in ["IW1", "IW2", "IW3"]:
        prior = esd_prior(safe[0], safe[1])
        prior["pairs"] += esd_prior(safe[0], safe[2])["pairs"]
        prior["source"]["reference"] += " " + iw
        body["settings"][iw] = dict(esd_prior=prior)
    url = "/api/processing/iw-runs"
    with client_for(tmp_path) as client:
        h = authenticate(client)
        run = client.post(url, json=body, headers=h).json()
        assert not run["blocked"], run.get("blocked")
        q = client.app.state.queue
        for iw, job_id in run["jobs"].items():
            prep = finish(q, job_id, 100)
            assert prep["state"] == "COMPLETED", prep.get("error")
        job = finish(q, run["scene"], 120)
        audit = json.loads((Path(job["output_directory"]) / "esd-check.json").read_text())
        assert len(audit["pairs"]) == 6
        if phase_step:
            assert job["state"] == "FAILED" and job["error"]["code"] == "ESD_CONTROL_REQUIRED"
            assert audit["summary"]["blocked"] == 6 and not (Path(job["output_directory"]) / "scene").exists()
            route = url + "/" + run["id"]
            state = client.get(route, headers=h).json()
            assert not state["combined_time_series"] and state["children"]["AOI"]["needs_esd_check"]
            control = dict(
                schema_version="sarvex-esd-control/1",
                track=88,
                direction="ASCENDING",
                polarization="VV",
                by_swath={},
            )
            for iw, settings in body["settings"].items():
                table = deepcopy(settings["esd_prior"])
                table["source"].update(kind="external_measurement", reference="synthetic zero shift truth")
                for pair in table["pairs"]:
                    pair["half_width_pixels"] = 0.002
                control["by_swath"][iw] = table
            payload = dict(scene=run["scene"], esd_control=control)
            response = client.post(route + "/esd-check", json=payload, headers=h)
            assert response.status_code == 201, response.text
            updated = response.json()
            assert updated["prior_scenes"] == [run["scene"]] and updated["jobs"] == run["jobs"]
            assert client.post(route + "/esd-check", json=payload, headers=h).status_code == 400
            checked = finish(q, updated["scene"], 60)
            assert checked["state"] == "FAILED" and checked["error"]["code"] == "ESD_CONTROL_REJECTED"
            assert all(q.get(j)["attempt"] == 1 for j in run["jobs"].values())
            return
        assert job["state"] == "COMPLETED", job.get("error")
        assert audit["summary"]["blocked"] == 0 and job["result"]["report"]["esd"]["rows"] == 6
        assert set(job["result"]["report"]["support"]["by_swath"]) == {"IW1", "IW2", "IW3"}
        with h5py.File(Path(job["output_directory"]) / "sbas/geographic_scene/native_sbas.h5") as f:
            assert np.nanmax(np.abs(f["timeseries"][:])) < 5e-6
        root = Path(job["output_directory"]) / "scene"
        for iw in run["jobs"]:
            child = json.loads((root / "subswaths" / iw / "manifest.json").read_text())
            assert child["coreg_source"]["job_id"] == run["jobs"][iw]
            assert len(child["bursts"]) == 2
            assert child["config"]["esd_prior"]["source"]["reference"].endswith(iw)


def test_reference_eligibility_and_components(tmp_path):
    from insar_monitor.desktop_joint import reference_candidates, _ps_datum
    from insar_monitor.processing.native_pipeline import _Job

    obs = tmp_path / "stack.h5"
    geo = tmp_path / "geometry.h5"
    with h5py.File(obs, "w") as f:
        f["unwrapPhase"] = np.array([[[0, 1, 1], [2, 3, 4]], [[0, 2, 1], [4, 3, 4]]], float)
        f["connectComponent"] = np.array([[[1, 1, 1], [1, 1, 1]], [[0, 1, 2], [1, 1, 1]]])
        f["coherence"] = np.array([[[1, 0.9, 0.8], [0.6, 0.3, 0.5]], [[1, 0.9, 0.8], [0.6, 0.8, 0.5]]])
    with h5py.File(geo, "w") as f:
        f["latitude"] = np.ones((2, 3))
        f["longitude"] = np.ones((2, 3))
        f["amplitudeDispersion"] = np.ones((2, 3))
    exports = {"geometryRadar": str(geo), "ifgramStack": str(obs)}
    job = _Job(5, None, None)
    info = reference_candidates(exports, "auto", job)
    assert info["eligible"] == 5 and info["selected"]["cell"] == [0, 1]
    assert info["candidates"][1]["shared_components"] == 1
    assert reference_candidates(exports, [1, 0], job)["selected"]["point_id"] == "3"
    with pytest.raises(ValueError, match="JOINT_REFERENCE"):
        reference_candidates(exports, [0, 0], job)
    with pytest.raises(ValueError, match="JOINT_REFERENCE"):
        reference_candidates(exports, "auto", job, coherence_min=0.95)
    with pytest.raises(ValueError, match="JOINT_PS_IDS"):
        reference_candidates(exports, "auto", job, point_ids=np.array([1, 1]))
    with pytest.raises(ValueError, match="JOINT_PS_DATUM"):
        reference_candidates(exports, "auto", job, point_ids=np.array([0, 1]), anchor_id=0)
    with pytest.raises(ValueError, match="cancel"):
        reference_candidates(exports, "auto", _Job(5, None, lambda: True))
    with h5py.File(obs, "a") as f:
        f["point_ids"] = [1, 2, 3]
        f["fit_ok"] = [1, 1, 1]
        f["reference_point_ids"] = [1, 1, 3]
    with pytest.raises(ValueError, match="JOINT_PS_DATUM"):
        _ps_datum(obs, 1, job)


def test_guard_joint_parameters_and_resources(tmp_path, monkeypatch):
    from insar_monitor.desktop_joint import plan_joint, _scene
    from insar_monitor.desktop_multi_iw import plan_area
    from types import SimpleNamespace
    from copy import deepcopy

    body = data(tmp_path, "sbas")
    plan = plan_area(body["area"])
    for change in (
        {"reference": [-1, 0]},
        {"reference": [0, 0], "fallback": True},
        {"parameters": {"component_policy": "unavailable_declared"}},
        {"parameters": {"reference_pixel": [1, 1]}},
        {"seconds": 0.01},
    ):
        item = deepcopy(body)
        item["joint"].update(change)
        with pytest.raises(ValueError):
            plan_joint(plan, item)
    children, scene = plan_joint(plan, body)
    assert set(children) == {"IW1", "IW2"}
    assert all(
        child["kind"] == "safe_coreg" and not child["pair_config"]["unwrap"] for child in children.values()
    )
    monkeypatch.setattr("shutil.disk_usage", lambda path: SimpleNamespace(free=1))
    with pytest.raises(ValueError, match="JOINT_DISK"):
        _scene(tmp_path, scene, None, (children["IW1"], None, None, None, None))
    body["joint"]["seconds"] = 0.02
    body["specification"]["pair_config"]["unwrap_method"] = "icu_tiled"
    assert plan_joint(plan, body)[1]["seconds"] == 0.02


def test_resume_rechecks_geo_assets_and_original_archive(tmp_path, monkeypatch):
    use_source_tree_for_worker(monkeypatch)
    body = data(tmp_path, "sbas")
    body["joint"].update(reference=[0, 0], seconds=1)
    url = "/api/processing/iw-runs"
    with client_for(tmp_path) as client:
        h = authenticate(client)
        q = client.app.state.queue
        run = client.post(url, json=body, headers=h).json()
        assert "scene" in run
        route = url + "/" + run["id"]
        first = finish(q, run["scene"], 90)
        assert first["state"] == "FAILED" and "JOINT_REFERENCE" in first["error"]["message"]
        root = Path(first["output_directory"])
        checkpoint = json.loads((root / "joint-scene.json").read_text())
        manifest = root / "scene/manifest.json"
        stamp = manifest.stat().st_mtime_ns

        def resume():
            group = client.post(route + "/resume", json={}, headers=h).json()
            assert group["jobs"] == run["jobs"]
            job = finish(q, run["scene"], 90)
            assert job["state"] == "FAILED"
            assert manifest.stat().st_mtime_ns == stamp
            return job["error"]["message"]

        assert "JOINT_REFERENCE" in resume()
        export = Path(checkpoint["execution"]["exports"]["geometryRadar"])
        with export.open("ab") as out:
            out.write(b"changed")
        assert "JOINT_CHECKPOINT" in resume()
        with Path(body["area"]["acquisitions"][0]["safe"]).open("ab") as out:
            out.write(b"changed")
        assert "ZIP" in resume()
        status = client.get(route, headers=h).json()
        assert not status["combined_time_series"] and status["merge"] == "JOINT_BLOCKED"
        assert all(q.get(child)["attempt"] == 1 for child in run["jobs"].values())


def test_cancel_queued_joint_as_group(tmp_path, monkeypatch):
    body = data(tmp_path, "sbas")
    body["joint"]["fallback"] = True
    url = "/api/processing/iw-runs"
    with client_for(tmp_path) as client:
        q = client.app.state.queue
        monkeypatch.setattr(q, "_schedule", lambda: None)
        h = authenticate(client)
        run = client.post(url, json=body, headers=h).json()
        route = url + "/" + run["id"]
        stopped = client.post(route + "/cancel", headers=h, json={}).json()
        assert stopped["state"] == "CANCELLED" and not stopped.get("separate")
        assert len(stopped["children"]) == 3 and all(
            j["state"] == "CANCELLED" for j in stopped["children"].values()
        )
        resumed = client.post(route + "/resume", headers=h, json={}).json()
        assert resumed["scene"] == run["scene"] and resumed["state"] == "ACTIVE"
        client.post(route + "/cancel", headers=h, json={})
        repeat = client.post(route + "/rerun", headers=h, json={}).json()
        assert repeat["scene"] != run["scene"] and repeat["jobs"] != run["jobs"]


@pytest.mark.parametrize("method", ["sbas", "ps"])
def test_retry_publication_reuses_validated_inversion(tmp_path, monkeypatch, method):
    from insar_monitor import desktop_jobs

    use_source_tree_for_worker(monkeypatch)
    request = data(tmp_path, method)
    request["joint"]["seconds"] = 1
    url = "/api/processing/iw-runs"
    with client_for(tmp_path) as client:
        h = authenticate(client)
        q = client.app.state.queue
        original = desktop_jobs._completion_inventory

        def interrupt_once(path, record, receipt):
            if record.get("iw_scene") and record["attempt"] == 1:
                raise OSError("synthetic interruption after solver commit")
            return original(path, record, receipt)

        monkeypatch.setattr(desktop_jobs, "_completion_inventory", interrupt_once)
        batch = client.post(url, json=request, headers=h).json()
        scene = batch["scene"]
        initial = finish(q, scene, 120)
        assert initial["state"] == "FAILED" and initial["error"]["code"] == "RESULT_INVALID", initial.get(
            "error"
        )
        assert set(initial["iw_checkpoints"]) == {"joint-solver.json", "joint-scene.json"}
        out = Path(initial["output_directory"])
        arr = out / ("ps/result.h5" if method == "ps" else "sbas/geographic_scene/native_sbas.h5")
        before = desktop_jobs.file_identity(arr)
        q.resume(scene)
        final = finish(q, scene, 90)
        assert final["state"] == "COMPLETED", final.get("error")
        assert final["result"]["report"]["reused_inversion"] is True
        assert before == desktop_jobs.file_identity(arr)
        assert not list(out.glob("*-partial-*"))


def test_source_digests_shared_only_during_one_worker(tmp_path, monkeypatch):
    import os
    from isce2_s1 import runtime

    path = tmp_path / "Оригінал.zip"
    path.write_bytes(b"one")
    calls = []
    digest = runtime.sha256_file

    def count(p, **options):
        calls.append(p)
        return digest(p, **options)

    monkeypatch.setattr(runtime, "sha256_file", count)
    with runtime.source_digest_session() as verify:
        original = verify(path)
        for _ in range(3):
            assert runtime.input_fingerprints([path])[0]["sha256"] == original
        assert len(calls) == 1
        with pytest.raises(runtime.CancelledError):
            verify(path, cancelled=lambda: True)
    assert runtime.input_fingerprints([path])[0]["sha256"] == original and len(calls) == 2
    with pytest.raises(ValueError, match="INPUT_CHANGED"):
        with runtime.source_digest_session() as verify:
            verify(path)
            old = path.stat()
            replacement = path.with_suffix(".replacement")
            replacement.write_bytes(b"two")
            os.utime(replacement, ns=(old.st_atime_ns, old.st_mtime_ns))
            os.replace(replacement, path)
    assert runtime.input_fingerprints([path])[0]["sha256"] != original


def test_esd_measurements_are_bound_and_must_resolve_the_offset(tmp_path):
    from insar_monitor.desktop_esd_review import evaluate_swath, normalize_control
    from isce2_s1.esd_prior import prior_for_pair
    from copy import deepcopy

    pair = dict(
        reference_acquisition_id="20240101T000000",
        secondary_acquisition_id="20240113T000000",
        center_pixels=0.0,
        half_width_pixels=0.09,
    )
    prior = dict(
        schema_version="isce2-s1-esd-prior/1",
        axis="secondary_azimuth_sampling_row",
        source=dict(
            kind="external_estimator",
            method="synthetic",
            reference="prior",
            created_utc="2020-01-01T00:00:00Z",
        ),
        pairs=[pair],
    )
    measured = deepcopy(prior)
    measured["source"].update(kind="external_measurement", reference="independent fixture")
    measured["pairs"][0].update(center_pixels=-0.04, half_width_pixels=0.002)
    original = prior_for_pair(prior, pair["reference_acquisition_id"], pair["secondary_acquisition_id"], 0.1)
    receipt = dict(
        applied=True,
        prior=original,
        residual_tolerance_pixels=0.003,
        residual_offset_pixels=0.00001,
        accumulated_shift_pixels=-0.041,
    )
    stack = dict(
        config=dict(swath="IW2", esd_residual_tolerance_pixels=0.003, esd_prior=prior),
        dates=["20240101", "20240113"],
        reference_date="20240101",
        coregistered={"20240113": {"esd": receipt}},
        esd_priors={"20240113": original},
    )
    scope = dict(track=88, direction="ASCENDING", polarization="VV", swaths=["IW2"])
    control = dict(
        schema_version="sarvex-esd-control/1",
        track=88,
        direction="ASCENDING",
        polarization="VV",
        by_swath={"IW2": measured},
    )
    accepted = normalize_control(json.dumps(control), scope)

    def verify(table):
        return evaluate_swath("IW2", stack, table)[0]["state"]

    assert verify(accepted["by_swath"]["IW2"]) == "CORROBORATED"
    assert verify(None) == "NEEDS_CONTROL"
    with pytest.raises(ValueError, match="SCOPE"):
        normalize_control(dict(control, polarization="VH"), scope)
    with pytest.raises(ValueError, match="duplicate"):
        normalize_control('{"a":1,"a":2}', scope)
    measured["pairs"][0]["half_width_pixels"] = 0.08
    assert verify(measured) == "INCONCLUSIVE"
    measured["pairs"][0]["secondary_acquisition_id"] = "20240114T000000"
    with pytest.raises(ValueError, match="PAIR_MISSING"):
        verify(measured)
    receipt["residual_offset_pixels"] = 0.01
    with pytest.raises(ValueError, match="ESD_CHECK_INVALID"):
        verify(None)

def test_hermite_order_at_swath_edges():
    """Use scalar binary64 operations in the order of the existing C kernel."""
    from math import prod
    from fixtures import DEFAULT_TIME, synthetic_orbit
    from isce2_s1.orbit import Orbit

    times, positions, velocities = (a[7:11] for a in synthetic_orbit())
    orbit = Orbit(times, positions, velocities, backend="python")
    queries = DEFAULT_TIME + np.arange(0, 256, 3) * 0.00275
    t = (times - times[0]).tolist()
    p = positions[:, 0].tolist()
    v = velocities[:, 0].tolist()
    expected = []
    for q in (queries - times[0]).tolist():
        x = dx = 0.0
        for i in range(4):
            other = [j for j in range(4) if j != i]
            a = {j: (q - t[j]) / (t[i] - t[j]) for j in other}
            h = prod(a.values())
            s = dh = 0.0
            for j in other:
                inv = 1.0 / (t[i] - t[j])
                s += inv
                dh += inv * prod(a[k] for k in other if k != j)
            dt = q - t[i]
            f = 1.0 - 2.0 * dt * s
            g = 2.0 * (f * dh - h * s)
            x += (p[i] * f + v[i] * dt) * h * h
            dx += (p[i] * g + v[i] * (h + 2.0 * dt * dh)) * h
        expected.append((x, dx))
    xyz, speed = orbit.interpolate(queries)
    np.testing.assert_array_equal(np.column_stack((xyz[:, 0], speed[:, 0])), expected)
