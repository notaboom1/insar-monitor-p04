"""Offline preparation and continuation, using synthetic SAFE measurements only."""

import json
from copy import deepcopy
from datetime import UTC
from pathlib import Path

import numpy as np
import pytest
from test_native_desktop import (
    authenticate,
    client_for,
    finish,
    use_source_tree_for_worker,
)
from test_native_pipeline import _safe_input

from insar_monitor.processing.native_pipeline import run_native_job
from insar_monitor.processing.native_sbas_workflow import read_native_sbas_pixel
from psinsar.io import read_result


def prep(spec):
    req = deepcopy(spec)
    req["kind"] = "safe_coreg"
    req["bursts"] = {key: {} for key in spec["bursts"]}
    req["pair_config"]["unwrap"] = False
    return req


@pytest.mark.parametrize("method", ["sbas", "ps"])
def test_review_then_continue(tmp_path, monkeypatch, method):
    use_source_tree_for_worker(monkeypatch)
    spec = _safe_input(tmp_path, 5 if method == "ps" else 3, 1, method=method)
    spec["pixel_roi"] = {"space": "radar", "window": [9, 40, 11, 52]}
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        queue = client.app.state.queue
        job = queue.submit(prep(spec))
        done = finish(queue, job["id"])
        assert done["state"] == "COMPLETED", done.get("error")
        url = "/api/jobs/" + job["id"] + "/coreg"
        base = Path(done["output_directory"]) / "safe_stack"
        assert not list(base.rglob("interferogram.npy"))
        assert not list(base.rglob("result.h5"))
        assert not list(base.rglob("native_sbas.h5"))
        assert done["result"]["products"] == []
        assert client.get(url + "/20240113/0").json()["window"] == [9, 40, 11, 52]
        link = client.get(url).json()["coreg_source"]
        spec["coreg_source"] = link
        with pytest.raises((ValueError, OSError)):
            queue.submit(spec)
        body = {
            "project_id": None,
            "confirm": True,
            "manifest_sha256": link["manifest_sha256"],
        }
        assert (
            client.post(
                url + "/confirm", json={**body, "confirm": False}, headers=headers
            ).status_code
            == 400
        )
        assert (
            client.post(url + "/confirm", json=body, headers=headers).json()[
                "coreg_source"
            ]
            == link
        )
        with pytest.raises(ValueError):
            queue.submit(spec, project_id="1" * 32)
        changed = deepcopy(spec)
        changed["reference_date"] = "20240113"
        with pytest.raises(ValueError, match="COREG_SOURCE_MISMATCH"):
            queue.submit(changed)
        run = queue.submit(spec)
        after = finish(queue, run["id"])
        assert after["state"] == "COMPLETED", after.get("error")
        assert after["completion"]["reused_coreg"] == link
        out = Path(after["output_directory"])
        assert (
            json.loads((out / "safe_stack/manifest.json").read_text())["coreg_source"]
            == link
        )
        direct = deepcopy(spec)
        del direct["coreg_source"]
        compare = run_native_job(direct, tmp_path / "direct")
        one = out / after["result"]["products"][0]["directory"]
        two = tmp_path / "direct" / compare["products"][0]["directory"]
        if method == "sbas":
            np.testing.assert_allclose(
                read_native_sbas_pixel(one, 8, 15)["timeseries_m"],
                read_native_sbas_pixel(two, 8, 15)["timeseries_m"],
                rtol=0,
                atol=1e-10,
            )
        else:
            for key in ["point_ids", "velocity_mm_year"]:
                np.testing.assert_allclose(
                    read_result(one / "result.h5").arrays[key],
                    read_result(two / "result.h5").arrays[key],
                )


def test_master_annotation_boundary_and_mask(tmp_path):
    import base64
    import io
    from datetime import datetime
    from xml.etree import ElementTree as ET

    import tifffile
    from PIL import Image

    from isce2_s1.safe import read_safe

    spec = _safe_input(tmp_path, 2, 1)
    item = spec["acquisitions"][0]
    sw = read_safe(item["safe"])
    b = sw.bursts[0]
    tree = ET.parse(sw.annotation)
    root = tree.getroot()
    point_list = ET.SubElement(
        ET.SubElement(root, "geolocationGrid"), "geolocationGridPointList", count="4"
    )
    for row in [0, b.lines - 1]:
        for col in [0, b.samples - 1]:
            node = ET.SubElement(point_list, "geolocationGridPoint")
            stamp = datetime.fromtimestamp(
                b.sensing_start + row * b.azimuth_interval, tz=UTC
            )
            for k, value in {
                "line": row,
                "pixel": col,
                "latitude": 0.575 + row * 0.0001,
                "longitude": 4.07 + col * 0.0001,
                "azimuthTime": stamp.isoformat(),
            }.items():
                ET.SubElement(node, k).text = str(value)
    root.find("swathTiming/burstList/burst/firstValidSample").text = " ".join(
        ["3"] * b.lines
    )
    tree.write(sw.annotation)
    data = tifffile.imread(b.measurement)
    data[:, :] = np.arange(b.samples, dtype=float)
    tifffile.imwrite(
        b.measurement, data, rowsperstrip=9, photometric="minisblack", metadata=None
    )
    body = {"acquisitions": [item], "swath": "IW2", "polarization": "VV", "bursts": [0]}
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        result = client.post("/api/processing/coverage", json=body, headers=headers)
        assert result.status_code == 200, result.text
        part = result.json()["master"]["bursts"][0]
        assert part["source"] == "SAFE"
        assert part["ring"][0] == pytest.approx([4.0703, 0.575])
        request = {**body, "date": "20240101", "acquisition": item, "burst": 0}
        response = client.post(
            "/api/processing/master", json=request, headers=headers
        ).json()
        pixels = np.array(Image.open(io.BytesIO(base64.b64decode(response["png"]))))
        assert response["geometry"] == "radar" and response["unit"] == "log(1 + |SLC|)"
        assert pixels.shape == (48, 60, 4)
        assert not np.any(pixels[:, :3, 3]) and np.all(pixels[:, 3:, 3] == 255)
        assert pixels[23, 5, 0] < pixels[23, 28, 0] < pixels[23, 50, 0]
        for change in [{"burst": 2}, {"date": "20240113"}]:
            assert (
                client.post(
                    "/api/processing/master",
                    json={**request, **change},
                    headers=headers,
                ).status_code
                == 400
            )


def test_coverage_is_restricted_to_master_selection(tmp_path):
    from insar_monitor.desktop_coverage import coverage

    spec = _safe_input(tmp_path, 2, 2)
    body = {
        "acquisitions": spec["acquisitions"],
        "reference_date": "20240113",
        "dem": spec["dem"],
        "swath": "IW2",
        "polarization": "VV",
        "bursts": [1],
    }
    result = coverage(body)
    assert result["master"]["date"] == "20240113"
    assert result["master"]["track"] == 88
    assert result["common"] and result["approximate"] is True
    assert [b["index"] for b in result["master"]["bursts"]] == [1]
    assert result["master"]["bursts"][0]["source"] == "DEM"
    for changes in [
        {"bursts": [-1]},
        {"bursts": [8]},
        {"bursts": [0, 0]},
        {"dem": ""},
        {"reference_date": "20510101"},
        {"acquisitions": body["acquisitions"][:1] * 2},
    ]:
        with pytest.raises(ValueError):
            coverage({**body, **changes})


def test_separate_esd_then_reject_tampered_checkpoint(tmp_path, monkeypatch):
    from test_end_to_end import esd_prior, scenes

    use_source_tree_for_worker(monkeypatch)
    spec = _safe_input(tmp_path, 2, 2)
    safe, _ = scenes(tmp_path, offsets=(0.0, 0.0), metadata_shift=0.04)
    spec["acquisitions"] = [{"safe": str(p)} for p in safe]
    spec["pair_config"].update(
        coregistration="esd",
        esd_range_step=2,
        esd_azimuth_step=1,
        esd_minimum_samples=32,
        esd_residual_tolerance_pixels=0.003,
        esd_prior=esd_prior(*safe),
    )
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        queue = client.app.state.queue
        job = queue.submit(prep(spec))
        done = finish(queue, job["id"])
        assert done["state"] == "COMPLETED", done.get("error")
        url = "/api/jobs/" + job["id"] + "/coreg"
        view = client.get(url + "/20240113/0").json()
        assert view["esd_applied"] and view["applied_shift_px"] == pytest.approx(
            0.04, abs=0.005
        )
        link = client.get(url).json()["coreg_source"]
        request = {
            "project_id": None,
            "confirm": True,
            "manifest_sha256": link["manifest_sha256"],
        }
        assert (
            client.post(url + "/confirm", headers=headers, json=request).status_code
            == 200
        )
        spec["coreg_source"] = link
        path = next(Path(done["output_directory"]).rglob("secondary.npy"))
        with path.open("r+b") as fp:
            fp.seek(-1, 2)
            byte = fp.read(1)
            fp.seek(-1, 2)
            fp.write(bytes([byte[0] ^ 1]))
        run = queue.submit(spec)
        after = finish(queue, run["id"])
        assert after["state"] == "FAILED"
        assert "Checksum mismatch" in str(after["error"]), after["error"]
