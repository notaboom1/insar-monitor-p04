"""Synthetic SAFE acquisitions and real native worker processes. No provider traffic."""

from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
import pytest

from insar_monitor.desktop_multi_iw import plan_area, split_requests
from isce2_s1.geometry import ecef_to_llh, rdr2geo
from isce2_s1.safe import read_safe
from test_archive_safe_reader import pack
from test_native_desktop import authenticate, client_for, finish, use_source_tree_for_worker
from test_native_pipeline import _ps_config
from test_scene import multi_scenes


def inputs(tmp_path, method="sbas", *, zipped=False, bursts=1, swaths=("IW1", "IW2")):
    phases = (0.0, 0.1, 0.2, 0.3, 0.4) if method == "ps" else (0.0, 0.4, 0.9)
    folders, terrain, grid = multi_scenes(tmp_path, phases=phases, bursts=bursts, swaths=swaths)
    items = []
    for index, folder in enumerate(folders):
        for name in swaths:
            sw = read_safe(folder, name)
            doc = ET.parse(sw.annotation)
            points = ET.SubElement(
                ET.SubElement(doc.getroot(), "geolocationGrid"), "geolocationGridPointList", count="4"
            )
            for b, row in [(sw.bursts[0], 0), (sw.bursts[-1], sw.bursts[-1].lines - 1)]:
                for col in (0, b.samples - 1):
                    instant = b.sensing_start + row * b.azimuth_interval
                    xyz, valid = rdr2geo(
                        sw.orbit,
                        np.array([instant]),
                        np.array([b.starting_range + col * b.range_pixel_spacing]),
                        terrain,
                    )
                    assert valid.all()
                    lat, lon, _ = ecef_to_llh(xyz)
                    p = ET.SubElement(points, "geolocationGridPoint")
                    for key, value in dict(
                        pixel=col,
                        latitude=lat[0],
                        longitude=lon[0],
                        azimuthTime=datetime.fromtimestamp(instant, timezone.utc).isoformat(),
                    ).items():
                        ET.SubElement(p, key).text = str(value)
            doc.write(sw.annotation)
        if zipped:
            folder = pack(folder, tmp_path / f"дані {index}.zip", 8 if index else 0)
        items.append({"safe": str(folder)})
    dem = tmp_path / "input.npz"
    np.savez(
        dem,
        latitudes=terrain.latitudes,
        longitudes=terrain.longitudes,
        heights=terrain.heights,
        height_reference="ELLIPSOIDAL_H",
    )
    bounds = [
        grid.west - 0.0001,
        grid.north + 99 * grid.y_step - 0.0001,
        grid.west + 139 * grid.x_step + 0.0001,
        grid.north + 0.0001,
    ]
    area = dict(acquisitions=items, bbox=bounds, polarization="VV", reference_date="20240101")
    spec = dict(
        schema_version="insar-native-job/1",
        kind="safe_" + method,
        acquisitions=items,
        reference_date=area["reference_date"],
        dem=str(dem),
        pair_config=dict(
            coregistration="geometry",
            polarization="VV",
            looks=[2, 3],
            tile_rows=13,
            backend="python",
            unwrap=method == "sbas",
            unwrap_method="quality_guided",
        ),
    )
    entry = (
        {"parameters": dict(reference_pixel=[20, 20], reference_epoch=0, uncertainty_mode="none")}
        if method == "sbas"
        else {
            "parameters": _ps_config(40 * 120 + 60, 4),
            "points": {"window": [32, 49, 48, 73], "stride": [4, 6]},
        }
    )
    settings = {iw: {"bursts": {str(b): deepcopy(entry) for b in range(bursts)}} for iw in swaths}
    return dict(area=area, settings=settings, specification=spec, plan_id=plan_area(area)["id"])


def test_boundaries_and_gap(tmp_path):
    data = inputs(tmp_path, bursts=2)
    area = data["area"]
    p = plan_area(area)
    assert p["gap_km2"] > 0 and p["overlap_km2"] > 0
    assert p["iw"]["IW3"]["state"] == "UNAVAILABLE"
    assert all(p["iw"][i]["bursts"] == [0, 1] for i in ("IW1", "IW2"))
    assert p["aoi_km2"] == pytest.approx(p["covered_km2"] + p["gap_km2"], rel=1.0e-5)
    assert p["covered_km2"] == pytest.approx(
        sum(p["iw"][i]["common_km2"] for i in ("IW1", "IW2")) - p["overlap_km2"], rel=1.0e-5
    )
    from shapely.geometry import shape

    only_one = shape(p["iw"]["IW1"]["common"]).difference(shape(p["iw"]["IW2"]["common"]))
    x, y = only_one.representative_point().coords[0]
    smaller = plan_area(dict(area, bbox=[x - 0.000001, y - 0.000001, x + 0.000001, y + 0.000001]))
    assert smaller["iw"]["IW1"]["state"] == "READY"
    assert smaller["iw"]["IW2"]["state"] == "OUTSIDE"
    with pytest.raises(ValueError, match="each available"):
        split_requests(p, area, data["specification"], {"IW1": data["settings"]["IW1"]})
    data["specification"]["pair_config"]["coregistration"] = "esd"
    with pytest.raises(ValueError, match="ESD"):
        split_requests(p, area, data["specification"], data["settings"])


def test_no_common_date_and_identity(tmp_path):
    body = inputs(tmp_path)
    area = body["area"]
    xml = read_safe(area["acquisitions"][-1]["safe"], "IW2").annotation
    tree = ET.parse(xml)
    for lon in tree.findall(".//geolocationGridPoint/longitude"):
        lon.text = str(float(lon.text) + 1)
    tree.write(xml)
    p = plan_area(area)
    assert p["iw"]["IW2"]["state"] == "NO_COMMON_DATES"
    assert p["iw"]["IW1"]["state"] == "READY" and p["overlap_km2"] == 0
    tree.find("adsHeader/startTime").text = "2024-01-26T00:00:00.000000"
    tree.write(xml)
    with pytest.raises(ValueError, match="IW_IDENTITY"):
        plan_area(area)
    xml.unlink()
    incomplete = plan_area(area)
    assert incomplete["iw"]["IW2"]["missing_indices"] == [2]
    assert incomplete["iw"]["IW2"]["state"] == "NO_COMMON_DATES"


@pytest.mark.parametrize("method", ["sbas", "ps"])
def test_real_workers_and_restart(tmp_path, monkeypatch, method):
    use_source_tree_for_worker(monkeypatch)
    body = inputs(tmp_path, method, zipped=method == "sbas")
    if method == "sbas":
        body["tie_grid_arcsec"] = 0.5
    url = "/api/processing/iw-runs"
    with client_for(tmp_path) as client:
        h = authenticate(client)
        assert client.post(url, json=dict(body, plan_id="stale"), headers=h).status_code == 400
        response = client.post(url, json=body, headers=h)
        assert response.status_code == 201, response.text
        run = response.json()
        assert not run["blocked"], run["blocked"]
        assert len(run["jobs"]) == 2
        for iw, job_id in run["jobs"].items():
            queue = client.app.state.queue
            assert queue.request(job_id)["pair_config"]["swath"] == iw
            job = finish(queue, job_id, 60)
            assert job["state"] == "COMPLETED", job.get("error")
            assert job["result"]["products"][0]["kind"] == method
        if method == "sbas":
            ties = finish(queue, run["ties"], 80)
            assert ties["state"] == "COMPLETED", ties.get("error")
            scene = json.loads(Path(ties["result"]["report"]["path"]).read_text())
            assert scene["phase_calibration"] and len(scene["subswaths"]) == 2
            assert scene["scientific_acceptance"] is False
    with client_for(tmp_path) as client:
        h = authenticate(client)
        assert client.get(url, headers=h).json()["runs"][0]["id"] == run["id"]
        saved = client.get(url + "/" + run["id"], headers=h).json()
        assert saved["state"] == "COMPLETED" and saved["combined_time_series"] is False
        assert saved["merge"] == ("WRAPPED_ONLY" if method == "sbas" else "PHASE_LINK_UNVERIFIED")
        assert (
            client.post(url + "/" + run["id"] + "/resume", headers=h, json={}).json()["jobs"] == run["jobs"]
        )


def test_batch_cancel_resume_and_rerun(tmp_path, monkeypatch):
    use_source_tree_for_worker(monkeypatch)
    body = inputs(tmp_path)
    url = "/api/processing/iw-runs"
    with client_for(tmp_path) as client:
        h = authenticate(client)
        project = client.post(
            "/api/projects", headers=h, json=dict(parent_directory=str(tmp_path), name="Супутник")
        ).json()["project"]
        body.update(project_id=project["id"], project_revision=project["revision"])
        queue = client.app.state.queue
        # Keep the queue at the deterministic, cancellable admission boundary.
        schedule = queue._schedule
        monkeypatch.setattr(queue, "_schedule", lambda: None)

        def post(path, data=None):
            response = client.post(path, headers=h, json=data or {})
            assert response.status_code in (200, 201), response.text
            return response.json()

        batch = post(url, body)
        run = url + "/" + batch["id"]
        assert len(batch["jobs"]) == 2 and batch["state"] == "ACTIVE"
        assert post(run + "/cancel")["state"] == "CANCELLED"
        resumed = post(run + "/resume")
        assert all(j["state"] == "QUEUED" for j in resumed["children"].values())
        assert resumed["jobs"] == batch["jobs"]
        monkeypatch.setattr(queue, "_schedule", schedule)
        for job in batch["jobs"].values():
            done = finish(queue, job, 60)
            assert done["state"] == "COMPLETED", done.get("error")
        monkeypatch.setattr(queue, "_schedule", lambda: None)
        repeated = post(run + "/rerun")
        assert not set(repeated["jobs"].values()).intersection(batch["jobs"].values())
        assert post(url + "/" + repeated["id"] + "/cancel")["state"] == "CANCELLED"
        assert client.get(run, headers=h).json()["state"] == "COMPLETED"
        assert len(client.get("/api/projects/" + project["id"], headers=h).json()["runs"]) == 4


def test_partial_failure_does_not_consume_completed_iw(tmp_path, monkeypatch):
    use_source_tree_for_worker(monkeypatch)
    body = inputs(tmp_path)
    body["settings"]["IW2"]["bursts"]["0"]["parameters"]["reference_pixel"] = [-1, 20]
    url = "/api/processing/iw-runs"
    with client_for(tmp_path) as client:
        h = authenticate(client)
        value = client.post(url, headers=h, json=body).json()
        assert "IW2" in value["blocked"] and "IW1" in value["jobs"]
        finish(client.app.state.queue, value["jobs"]["IW1"], 60)
        result = client.get(url + "/" + value["id"], headers=h).json()
        assert result["state"] == "PARTIAL" and result["merge"] == "INCOMPLETE_IW"
        assert result["children"]["IW1"]["result"]["products"]


def test_reject_false_phase_tie(tmp_path, monkeypatch):
    use_source_tree_for_worker(monkeypatch)
    # A real coarse common grid has too few independent samples for the native gate.
    body = inputs(tmp_path)
    body["tie_grid_arcsec"] = 15
    url = "/api/processing/iw-runs"
    with client_for(tmp_path) as client:
        h = authenticate(client)
        value = client.post(url, headers=h, json=body).json()
        assert value["ties"]
        finish(client.app.state.queue, value["ties"], 90)
        result = client.get(url + "/" + value["id"], headers=h).json()
        assert result["state"] == "COMPLETED"
        assert result["merge"] == "PHASE_LINK_FAILED"
        assert "MOSAIC" in result["children"]["IFG"]["error"]["code"]
        assert not result["combined_time_series"]
        assert all(result["children"][iw]["result"]["products"] for iw in ("IW1", "IW2"))


def test_three_iw_and_different_burst_indices(tmp_path, monkeypatch):
    data = inputs(tmp_path, bursts=2, swaths=("IW1", "IW2", "IW3"))
    plan = plan_area(data["area"])
    assert list(plan["iw"]) == ["IW1", "IW2", "IW3"]
    assert all(info["state"] == "READY" for info in plan["iw"].values())
    assert len(split_requests(plan, data["area"], data["specification"], data["settings"])) == 3
    # Exact geometry control for touch-only boundaries, disjoint bursts and
    # triple-overlap counting. Native tests above use actual SAFE XML.
    import insar_monitor.desktop_multi_iw as multi
    from shapely.geometry import box, mapping

    def outlines(request, *, inventory):
        left = {"IW1": 0, "IW2": 0.5, "IW3": 0.8}[request["swath"]]
        index = {"IW1": 1, "IW2": 4, "IW3": 3}[request["swath"]]
        shape = box(left, 0, 2, 1)
        return dict(
            master=dict(
                track=88,
                direction="ASCENDING",
                bursts=[
                    dict(index=index, ring=list(shape.exterior.coords)),
                    dict(index=9, ring=list(box(2, 0, 3, 1).exterior.coords)),
                ],
            ),
            common=mapping(shape),
            dates=[dict(date=str(i), platform="S1A", index=i) for i in range(3)],
        )

    monkeypatch.setattr(multi, "outline_coverage", outlines)
    result = plan_area(dict(data["area"], bbox=[0, 0, 2, 1]))
    assert [v["bursts"] for v in result["iw"].values()] == [[1], [4], [3]]
    assert result["overlap_km2"] == pytest.approx(result["iw"]["IW2"]["common_km2"], rel=1.0e-5)


def test_bad_grid_keeps_both_iw_requests(tmp_path, monkeypatch):
    body = inputs(tmp_path)
    body["tie_grid_arcsec"] = 0
    url = "/api/processing/iw-runs"
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        monkeypatch.setattr(client.app.state.queue, "_schedule", lambda: None)
        result = client.post(url, headers=headers, json=body).json()
        assert set(result["jobs"]) == {"IW1", "IW2"} and not result["ties"]
        assert "Grid spacing" in result["tie_issue"]
        cancelled = client.post(url + "/" + result["id"] + "/cancel", headers=headers, json={})
        assert cancelled.json()["state"] == "CANCELLED"
