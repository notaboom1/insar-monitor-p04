import csv
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from insar_monitor.desktop import create_desktop_app
from insar_monitor.desktop_dem import prepare_dem, run_dem, verify_dem
from insar_monitor.desktop_jobs import atomic_json, sha256_file, _completion_inventory
from insar_monitor.desktop_viewer import import_viewer_manifest


def inputs(tmp_path):
    path = tmp_path / "heights.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["id", "x", "y", "height_m", "coherence", "ground_confirmed"])
        for i in range(4):
            for j in range(4):
                for k in range(3):
                    writer.writerow([f"{i}-{j}-{k}", 500005 + i*10 + k*.1,
                        5400005 + j*10, 100 + i*.2 + j*.1 + k*.01, .95, 1])
    return {"input": str(path), "source": {"source_id": "test-v1", "crs": "EPSG:32635",
        "vertical_reference": "EPSG:3855"}, "config": {"cell_size_m": 10, "mode": "dem"}}


def test_dem_build_and_integrity(tmp_path):
    body = inputs(tmp_path)
    spec = prepare_dem(body)
    directory = tmp_path / "jobs" / ("a" * 32)
    directory.mkdir(parents=True)
    atomic_json(directory / "request.json", spec)
    atomic_json(directory / "preflight.json", {"ready": True})
    record = {"id": "a" * 32, "kind": "ps_dem",
        "request_sha256": sha256_file(directory / "request.json"),
        "preflight_sha256": sha256_file(directory / "preflight.json")}
    descriptor = run_dem(directory, spec, lambda event: None, lambda: False)
    result = {"schema_version": "insar-native-job-result/1", "state": "COMPLETED",
        "kind": "ps_dem", "scientific_readiness": "NOT_VALIDATED",
        "scientific_acceptance": False, "products": [], "dem_report": descriptor}
    atomic_json(directory / "output/job.json", result)
    atomic_json(directory / "result.json", result)
    assert _completion_inventory(directory, record, result)["dem_report"] == descriptor
    run, report = verify_dem(directory, record, result)
    assert report["scientific_acceptance"] is False
    (run / "surface.tif").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Контрольна сума"):
        verify_dem(directory, record, result)


def test_dem_rejects_changed_input_and_missing_datum(tmp_path):
    body = inputs(tmp_path)
    with pytest.raises(ValueError):
        prepare_dem({**body, "source": {**body["source"], "vertical_reference": ""}})
    spec = prepare_dem(body)
    Path(body["input"]).write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="змінився"):
        run_dem(tmp_path / "job", spec, lambda event: None, lambda: False)


def test_desktop_queue_and_viewer(tmp_path):
    body = inputs(tmp_path)
    origin = "http://127.0.0.1:8765"
    token = "test-bootstrap-token-long-enough-12345"
    app = create_desktop_app(tmp_path / "data", bootstrap_token=token, origin=origin)
    with TestClient(app, base_url=origin, client=("127.0.0.1", 1234)) as client:
        assert client.get("/result-viewer/api/jobs").status_code == 401
        assert client.get("/bootstrap", params={"token": token}).status_code == 200
        headers = {"Origin": origin, "X-Insar-Request": "1"}
        response = client.post("/api/ps-dem", json=body, headers=headers)
        assert response.status_code == 201, response.text
        job_id = response.json()["id"]
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            job = client.get("/api/jobs/" + job_id).json()
            if job["state"] in {"COMPLETED", "FAILED", "CANCELLED"}:
                break
            time.sleep(.2)
        assert job["state"] == "COMPLETED", job.get("error", job)
        response = client.post(f"/api/ps-dem/{job_id}/viewer", json={}, headers=headers)
        assert response.status_code == 200, response.text
        assert client.get(response.json()["url"]).status_code == 200
        manifest = client.get(f"/result-viewer/api/jobs/{job_id}/products").json()
        assert len(manifest["products"]) == 5
        product = manifest["products"][0]
        url = f"/result-viewer/api/jobs/{job_id}/products/{product['product_id']}"
        assert client.get(url + "/preview?size=50").status_code == 200
        assert client.get(url + "/point?col=0&row=0").status_code == 200


def test_import_viewer_manifest(tmp_path):
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin
    from sarvex_viewer import Catalog
    source = tmp_path / "source"
    source.mkdir()
    raster = source / "layer.tif"
    with rasterio.open(raster, "w", driver="GTiff", width=3, height=3, count=1,
                       dtype="float32", crs="EPSG:32635",
                       transform=from_origin(500000, 5400000, 10, 10)) as dataset:
        dataset.write(np.ones((3, 3), dtype="float32"), 1)
    manifest = {"stages": [{"job_id": "source", "stage_id": "stage", "title": "Stage"}],
        "products": [{"job_id": "source", "stage_id": "stage", "product_id": "layer",
            "product_type": "height", "units": "m", "file_path": "layer.tif",
            "availability": "available", "metadata": {"provenance": "test",
                "parameters": {}, "grid_id": "grid"}}]}
    path = source / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    catalog = Catalog(tmp_path / "data")
    url = import_viewer_manifest(str(path), catalog)["url"]
    job = url.split("job=")[1]
    assert catalog.snapshot(job)["products"][0]["availability"] == "available"
    manifest["products"][0]["file_path"] = "../layer.tif"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError):
        import_viewer_manifest(str(path), catalog)


def test_viewer_unreferenced_raster_uses_pixel_coordinates(tmp_path):
    import numpy as np
    import rasterio
    from rasterio.errors import NotGeoreferencedWarning
    from sarvex_viewer import Limits, Product
    from sarvex_viewer.raster import sample
    path = tmp_path / "radar.tif"
    with pytest.warns(NotGeoreferencedWarning):
        with rasterio.open(path, "w", driver="GTiff", width=3, height=2, count=1,
                           dtype="float32") as ds:
            ds.write(np.ones((2, 3), dtype="float32"), 1)
    product = Product(product_id="p", job_id="j", stage_id="s", product_type="amplitude",
                      units="DN", file_path="radar.tif")
    result = sample(path, product, Limits(), 1, 0)
    assert result["crs"] is None
    assert (result["x"], result["y"]) == (1.5, 0.5)
