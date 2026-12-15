"""Real local HTTP/process boundary tests; analytic scenes exist only in tests."""
from dataclasses import asdict
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import insar_monitor.desktop_jobs as desktop_jobs_module
import importlib.metadata
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

from fastapi.testclient import TestClient
import h5py
import numpy as np
import pytest

from insar_monitor.desktop import create_desktop_app, _desktop_streams, _verify_ps_product
from insar_monitor.desktop_jobs import (LocalJobQueue, QueueBusyError, QueueUnavailableError,
                                        _completion_inventory, _worker_matches_launched_process,
                                        _worker_python, atomic_json,
                                        read_json, sha256_file, worker_lease_busy)
from insar_monitor.processing.native_sbas_io import create_native_stack
from psinsar.io import read_stack, write_stack
from test_native_pipeline import _ps_input, _safe_input

ORIGIN = "http://127.0.0.1:8765"
TOKEN = "test-only-bootstrap-capability-123456789"


def specification(tmp_path, width=8):
    dates = ["2020-01-01", "2020-02-01", "2020-03-01"]
    pairs = np.array([[0,1],[1,2],[0,2]])
    data = np.zeros((3,2,width))
    data[:,:,1:] = np.array([.001,.002,.003])[:,None,None]
    source = tmp_path / "Вхідний тест with spaces.h5"
    create_native_stack(source, dates, pairs, data, np.ones_like(data,dtype=bool),
        time_basis="UTC_DATE", components=np.ones_like(data,dtype=np.uint8),
        metadata={"test_only": True})
    return {"schema_version":"insar-native-job/1", "kind":"sbas", "input":str(source.resolve()),
        "parameters":{"reference_pixel":[0,0],"reference_epoch":0,"uncertainty_mode":"residual_iid"}}


def contracted_sbas_specification(tmp_path, *, exact_time=False):
    spec = specification(tmp_path)
    geometry = tmp_path / "geometryRadar.h5"
    with h5py.File(geometry, "w") as handle:
        handle.create_dataset("latitude", data=np.full((2, 8), 50.))
        handle.create_dataset("longitude", data=np.broadcast_to(30. + np.arange(8)[None, :] * .001, (2, 8)))
    instants = ["2020-01-01T03:00:00.000000Z", "2020-02-01T03:00:00.000000Z",
                "2020-03-01T03:00:00.000000Z"]
    contract = {"schema_version": "insar-geometry-time-contract/1", "grid_id": hashlib.sha256(b"grid").hexdigest(),
        "grid": {"kind": "radar_grid_row_column", "height": 2, "width": 8,
            "product_shape": [2, 8]},
        "geometry_asset": {"name": geometry.name, "bytes": geometry.stat().st_size,
            "sha256": sha256_file(geometry)},
        "time": {"date_labels": ["2020-01-01", "2020-02-01", "2020-03-01"],
            "axis_time_basis": "UTC_INSTANT", "acquisition_time_basis": "UTC_INSTANT",
            "acquisition_instants_utc": instants},
        "los": {"positive": "toward_satellite"},
        "units": {"displacement": "m", "velocity": "m/year"},
        "spatial_reference": {"pixel_row_column": [0, 0], "epoch_index": 0,
            "epoch": "2020-01-01", "physically_stable": "NOT_ESTABLISHED"},
        "mask_semantics": {"component_datum": "input components; output relative to selected pixel and epoch",
            "valid": "native status==VALID and finite"}}
    source = tmp_path / "contracted-native-stack.h5"
    spec["input"] = str(source.resolve())
    pairs = np.array([[0, 1], [1, 2], [0, 2]])
    data = np.zeros((3, 2, 8))
    data[:, :, 1:] = np.array([.001, .002, .003])[:, None, None]
    source_dates = instants if exact_time else ["2020-01-01", "2020-02-01", "2020-03-01"]
    create_native_stack(source, source_dates, pairs,
        data, np.ones(data.shape, dtype=bool), time_basis="UTC_INSTANT" if exact_time else "UTC_DATE",
        components=np.ones(data.shape, dtype=np.uint8), metadata={"geometry_time_contract": contract})
    return spec, geometry


def finish(queue, job_id, timeout=30):
    deadline = time.monotonic()+timeout
    while time.monotonic()<deadline:
        record = queue.get(job_id)
        if record["state"] in ("COMPLETED","FAILED","CANCELLED","INTERRUPTED"):
            return record
        time.sleep(.05)
    pytest.fail("Local child worker did not finish before test deadline")


def bind_candidate_via_api(client, headers, specification, protocol_id, policy, plan):
    response = client.post("/api/validation-protocol/bind", headers=headers, json={
        "specification": specification, "protocol_id": protocol_id, "policy": policy, "plan": plan})
    assert response.status_code == 200, response.text
    return response.json()["normalized_specification"]


def unavailable_ps_reference(path):
    return {"source_kind": "independent_ps_reference", "reference_id": "missing-independent-ps-reference",
        "product_directory": str(path), "data_sha256": "a" * 64, "receipt_sha256": "b" * 64,
        "geometry_time_contract_sha256": "c" * 64,
        "geometry_assets": [{"path": str(path / "geometry.bin"), "sha256": "d" * 64}],
        "engine": {"name": "independent-processor", "version": "test-fixture", "sha256": "e" * 64}}


def unavailable_sbas_reference(path):
    return {"source_kind": "external_sbas_reference", "schema_version": "insar-mintpy-sbas-reference/1",
        "reference_id": "missing-independent-sbas-reference", "product_directory": str(path),
        "timeseries_file": "timeseries.h5", "timeseries_sha256": "a" * 64,
        "velocity_file": "velocity.h5", "velocity_sha256": "b" * 64,
        "mask_file": "maskTempCoh.h5", "mask_sha256": "c" * 64,
        "receipt_file": "reference_receipt.json", "receipt_sha256": "d" * 64,
        "geometry_time_contract_file": "geometry_time_contract.json", "geometry_time_contract_sha256": "e" * 64,
        "geometry_assets": [], "source_input_sha256": "1" * 64, "configuration_sha256": "2" * 64,
        "spatial_reference": {"pixel_row_column": [0, 0], "epoch_index": 0,
            "epoch": "2020-01-01", "physically_stable": "NOT_ESTABLISHED"},
        "engine": {"name": "MintPy", "version": "1.6.2", "repository": "https://github.com/insarlab/MintPy",
            "commit": "3" * 40, "artifact_path": str(path / "mintpy-source.py"), "artifact_sha256": "4" * 64}}


def assert_queued_comparison_blocks_missing_reference(client, headers, queue, candidate_id, reference,
                                                        policy, plan):
    response = client.post("/api/comparisons", headers=headers, json={
        "candidate": {"job_id": candidate_id, "product_index": 0}, "reference": reference,
        "policy": policy, "plan": plan})
    assert response.status_code == 201, response.text
    job = finish(queue, response.json()["id"], timeout=60)
    assert job["state"] == "COMPLETED", job.get("error")
    report = client.get(f"/api/comparisons/{job['id']}/report", headers=headers)
    assert report.status_code == 200, report.text
    assert report.json()["decision"] == "BLOCKED"
    assert report.json()["reason_codes"] == ["COMPARISON_INPUT_UNAVAILABLE"], report.json()


def client_for(tmp_path):
    app = create_desktop_app(tmp_path / "desktop",bootstrap_token=TOKEN,origin=ORIGIN)
    return TestClient(app,base_url=ORIGIN,client=("127.0.0.1",55000))


@pytest.mark.parametrize("runtime_available", [True, False])
def test_asf_stack_preflight_reports_runtime_without_network(monkeypatch, tmp_path, runtime_available):
    from insar_monitor import multiburst_runner
    from test_multiburst import two_epoch_two_burst_plan

    monkeypatch.setattr(multiburst_runner, "asf_runtime_status", lambda: {
        "available": runtime_available, "status": "TEST_ONLY"})
    with client_for(tmp_path) as client:
        response = client.post("/api/asf-stacks/preflight", headers=authenticate(client), json={
            "plan": two_epoch_two_burst_plan(), "stack_index": 0})
    assert response.status_code == 200, response.text
    assert response.json()["private_runtime"]["available"] is runtime_available
    assert response.json()["network_started"] is False


def test_verified_asf_stack_report_exposes_method_guidance(tmp_path, monkeypatch):
    report = {
        "status": "MULTIBURST_STACK_ASSEMBLED_STRUCTURALLY_VALIDATED",
        "epoch_count": 5, "subswath": "IW2", "polarization": "VV",
        "selected_asset_bytes": 123456,
        "epochs": [{
            "epoch_index": index, "acquisition_id": f"202501{index + 1:02d}T050000",
            "acquired_at": f"2025-01-{index + 1:02d}T05:00:00Z",
        } for index in range(5)],
    }
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        queue = client.app.state.queue
        job_id = "a" * 32
        job_directory = queue.root / job_id
        output_directory = job_directory / "output"
        output_directory.mkdir(parents=True)
        report_path = output_directory / "asf-stack-report.json"
        atomic_json(report_path, report)
        record = {"id": job_id, "kind": "asf_stack", "state": "COMPLETED",
                  "result": {"asf_stack_report": {
                      "filename": report_path.name, "report_sha256": sha256_file(report_path)}}}
        monkeypatch.setattr(queue, "get", lambda requested: record if requested == job_id else None)
        response = client.get(f"/api/asf-stacks/{job_id}/guidance",
                              params={"method": "safe_sbas"}, headers=headers)
        assert response.status_code == 200, response.text
        guidance = response.json()
        assert guidance["facts"]["epoch_count"] == 5
        assert guidance["policy_version"] == "sarvex-user-guidance/1.0.0"
        by_parameter = {item["parameter"]: item for item in guidance["recommendations"]}
        assert by_parameter["swath"]["value"] == "IW2"
        assert by_parameter["connections"]["value"] == 2
        assert any(item["parameter"] == "per_burst_reference"
                   for item in guidance["manual_decisions"])

        report_path.write_text(report_path.read_text(encoding="utf-8") + " ", encoding="utf-8")
        tampered = client.get(f"/api/asf-stacks/{job_id}/guidance",
                              params={"method": "safe_sbas"}, headers=headers)
        assert tampered.status_code == 400


def test_prepared_ps_inspection_returns_resource_guidance_without_science_claims(tmp_path):
    specification, _ = _ps_input(tmp_path, epochs=20)
    with client_for(tmp_path) as client:
        response = client.post("/api/inspect", headers=authenticate(client),
                               json={"kind": "ps", "input": specification["input"]})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["shape"] == [16, 20]
    guidance = payload["guidance"]
    assert guidance["schema_version"] == "sarvex-ps-guidance/1"
    assert guidance["analysis_scope"] == "bounded_array_headers_and_date_axis_no_phase_scan"
    assert guidance["facts"]["point_count"] == 16
    assert guidance["recommendations"][0]["parameter"] == "ps_execution_mode"
    assert guidance["recommendations"][0]["value"] == "standard"
    assert guidance["manual_decisions"][0]["parameter"] == "reference_point_id"
    assert guidance["scientific_readiness"] == "NOT_VALIDATED"


def test_asf_stack_preflight_rejects_invalid_plan_before_runtime_probe(monkeypatch, tmp_path):
    from insar_monitor import multiburst_runner

    monkeypatch.setattr(multiburst_runner, "asf_runtime_status", lambda: pytest.fail("runtime must not be probed"))
    with client_for(tmp_path) as client:
        response = client.post("/api/asf-stacks/preflight", headers=authenticate(client),
                               json={"plan": {}, "stack_index": 0})
    assert response.status_code >= 400


def test_asf_stack_preflight_enforces_configured_transfer_limit(monkeypatch, tmp_path):
    from insar_monitor import download_config, multiburst_runner
    from test_multiburst import two_epoch_two_burst_plan

    settings = download_config.load_download_settings().model_copy(update={"max_transfer_bytes": 1})
    monkeypatch.setattr(download_config, "load_download_settings", lambda: settings)
    monkeypatch.setattr(multiburst_runner, "asf_runtime_status", lambda: pytest.fail("limit must reject first"))
    with client_for(tmp_path) as client:
        response = client.post("/api/asf-stacks/preflight", headers=authenticate(client), json={
            "plan": two_epoch_two_burst_plan(), "stack_index": 0})
    assert response.status_code >= 400
    assert "transfer limit" in response.text.lower()


def test_asf_single_burst_preflight_is_offline_when_stack_runtime_is_missing(monkeypatch, tmp_path):
    from insar_monitor import multiburst_runner
    from m02_helpers import plan

    monkeypatch.setattr(multiburst_runner, "asf_runtime_status", lambda: {
        "available": False, "status": "PRIVATE_ASF_RUNTIME_MISSING_OR_INVALID"})
    with client_for(tmp_path) as client:
        response = client.post("/api/asf-bursts/preflight", headers=authenticate(client), json={
            "plan": plan(), "stack_index": 0, "epoch_index": 0, "burst_index": 0})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["scope"] == "ONE_BURST_ONLY_NOT_COMPLETE_EPOCH_OR_STACK"
    assert result["full_stack_assembly_runtime"]["available"] is False
    assert result["single_burst_safe"]["available"] is True
    assert result["network_started"] is False
    assert result["network_access_checked"] is False
    assert result["auth_checked"] is False


def test_asf_single_burst_queue_submission_records_confirmed_offline_preflight(monkeypatch, tmp_path):
    from insar_monitor import ingestion, multiburst_runner
    from m02_helpers import plan

    monkeypatch.setattr(ingestion, "preflight_burst", lambda *args: {
        "status": "DISK_PREFLIGHT_PASSED", "network_access_checked": False,
        "auth_checked": False, "scope": "ONE_BURST_ONLY_NOT_COMPLETE_EPOCH_OR_STACK"})
    monkeypatch.setattr(multiburst_runner, "asf_runtime_status", lambda: pytest.fail(
        "single-burst download must not require full-stack assembly runtime"))
    queue = LocalJobQueue(tmp_path / "jobs")
    queue.root.mkdir(parents=True)
    queue._thread = threading.current_thread()
    body = {"plan": plan(), "stack_index": 0, "epoch_index": 0, "burst_index": 0,
            "confirm_download": True}
    record = queue.submit_asf_burst(body, label="one burst", project_id="a" * 32)
    request = queue.request(record["id"])
    preflight = read_json(queue._directory(record["id"]) / "preflight.json")
    assert record["kind"] == "asf_burst" and record["state"] == "QUEUED"
    assert record["project_id"] == "a" * 32
    assert request["schema_version"] == "insar-desktop-asf-burst-job/1"
    assert request["confirm_download"] is True
    assert "EARTHDATA_TOKEN" not in json.dumps(request)
    assert preflight["network_started"] is False
    assert preflight["scope"] == "ONE_BURST_ONLY_NOT_COMPLETE_EPOCH_OR_STACK"
    with pytest.raises(ValueError, match="explicit confirmation"):
        queue.submit_asf_burst({**body, "confirm_download": False})


def test_asf_single_burst_api_requires_explicit_confirmation(monkeypatch, tmp_path):
    from insar_monitor import desktop_jobs
    from m02_helpers import plan

    calls = []
    def submit(self, body, *, label="", project_id=None):
        calls.append((body, label, project_id))
        return {"id": "f" * 32, "kind": "asf_burst", "state": "QUEUED"}
    monkeypatch.setattr(desktop_jobs.LocalJobQueue, "submit_asf_burst", submit)
    payload = {"plan": plan(), "stack_index": 0, "epoch_index": 0, "burst_index": 0,
               "confirm_download": False, "label": "one burst"}
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        rejected = client.post("/api/asf-bursts", headers=headers, json=payload)
        assert rejected.status_code == 400
        accepted = client.post("/api/asf-bursts", headers=headers,
            json={**payload, "confirm_download": True})
    assert accepted.status_code == 201, accepted.text
    assert len(calls) == 1 and calls[0][1] == "one burst"
    assert calls[0][0]["confirm_download"] is True


def test_asf_single_burst_completion_revalidates_the_exact_safe(tmp_path):
    from insar_monitor.download_config import DownloadSettings
    from insar_monitor.ingestion import download_burst
    from m02_helpers import plan, safe_zip
    from test_transfer_m02 import downloader as make_downloader, zip_response

    selected_plan = plan()
    transport = make_downloader(tmp_path, lambda request: zip_response(safe_zip()))
    job = tmp_path / "j"
    output = job / "output"
    output.mkdir(parents=True)
    report = download_burst(selected_plan, 0, 0, 0, output / "d",
                            settings=transport.settings, downloader=transport)
    report_path = output / "asf-burst-report.json"
    atomic_json(report_path, report)
    settings = DownloadSettings.model_validate(transport.settings.model_dump(mode="json"))
    request = {"schema_version": "insar-desktop-asf-burst-job/1", "kind": "asf_burst",
        "plan": selected_plan, "stack_index": 0, "epoch_index": 0, "burst_index": 0,
        "confirm_download": True, "settings": settings.model_dump(mode="json")}
    request_path, preflight_path = job / "request.json", job / "preflight.json"
    atomic_json(request_path, request)
    atomic_json(preflight_path, {"network_started": False})
    descriptor = {"filename": report_path.name, "report_sha256": sha256_file(report_path),
        "status": report["status"], "granule_id": report["granule_id"], "scope": report["scope"]}
    result = {"schema_version": "insar-native-job-result/1", "state": "COMPLETED",
        "kind": "asf_burst", "scientific_readiness": "NOT_VALIDATED",
        "scientific_acceptance": False, "products": [], "asf_burst_report": descriptor}
    atomic_json(output / "job.json", result)
    atomic_json(job / "result.json", result)
    record = {"kind": "asf_burst", "request_sha256": sha256_file(request_path),
        "preflight_sha256": sha256_file(preflight_path)}

    completion = _completion_inventory(job, record, result)
    assert completion["asf_burst_report"] == descriptor
    assert completion["result_sha256"] == sha256_file(job / "result.json")
    Path(report["validation"]["safe_path"], "measurement", "synthetic.tiff").write_bytes(b"changed")
    with pytest.raises(Exception):
        _completion_inventory(job, record, result)

def use_source_tree_for_worker(monkeypatch):
    source_root = str(Path(__file__).resolve().parents[1] / "src")
    existing_pythonpath = os.environ.get("PYTHONPATH", "")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(value for value in (source_root, existing_pythonpath) if value))


def serve_completed_product_as_scene(client, job_id, scene_kind):
    queue = client.app.state.queue
    original_get = queue.get
    record = original_get(job_id)
    product = record["result"]["products"][0]
    output = Path(record["output_directory"])
    product_directory = output / product["directory"]
    contract_path = product_directory / "geometry_time_contract.json"
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    asset = contract["geometry_asset"]
    source = Path(queue.request(job_id)["input"]).resolve(strict=True).parent / asset["name"]
    destination = product_directory / asset["name"]
    shutil.copy2(source, destination)
    asset["path_relative_to_job"] = (Path(product["directory"]) / asset["name"]).as_posix()
    contract_path.write_text(json.dumps(contract, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    descriptor = {"file": contract_path.name, "bytes": contract_path.stat().st_size,
        "sha256": sha256_file(contract_path)}

    def get_with_scene_kind(selected_job_id):
        current = original_get(selected_job_id)
        if selected_job_id == job_id:
            current["kind"] = scene_kind
            current["result"]["products"][0]["geometry_time_contract"] = descriptor
            current["completion"]["products"][0]["geometry_time_contract"] = descriptor
        return current

    queue.get = get_with_scene_kind


def assert_observation_bundle_parity(client, job_id, headers, selector, *, date_labels=None, expected_product=None):
    params = dict(selector)
    if date_labels is not None:
        params["date_label"] = list(date_labels)
    root = f"/api/jobs/{job_id}/observations"
    json_response = client.get(root + ".bundle.json", params=params, headers=headers)
    assert json_response.status_code == 200, json_response.text
    bundle = json_response.json()
    digest = bundle["bundle_sha256"]
    assert json_response.headers["x-insar-bundle-sha256"] == digest
    core = {key: value for key, value in bundle.items() if key != "bundle_sha256"}
    canonical = json.dumps(core, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                           allow_nan=False).encode("utf-8")
    assert hashlib.sha256(canonical).hexdigest() == digest
    assert bundle["schema_version"] == "insar-observation-bundle/1"
    assert bundle["scientific_readiness"] == "NOT_VALIDATED"
    assert bundle["scientific_acceptance"] is False
    assert bundle["selection"]["temporal"]["date_labels"] == [item["date_label"] for item in bundle["epochs"]]
    assert any(item["role"] == "final_product" and item["verification"] == "BYTE_VERIFIED"
               for item in bundle["artifacts"])
    roles = {item["role"] for item in bundle["artifacts"]}
    assert {"job_request", "job_result", "pipeline_receipt", "engine_receipt",
            "final_product", "geometry_time_contract"} <= roles
    assert any(role.startswith("input:") for role in roles)
    assert all(len(item["sha256"]) == 64 for item in bundle["artifacts"])
    if expected_product is not None:
        assert bundle["product"]["directory"] == expected_product["directory"]
        assert bundle["product"]["data_artifact"]["sha256"] == expected_product["data_sha256"]

    csv_response = client.get(root + ".csv", params=params, headers=headers)
    assert csv_response.status_code == 200, csv_response.text
    assert csv_response.headers["x-insar-bundle-sha256"] == digest
    rows = list(csv.DictReader(io.StringIO(csv_response.content.decode("utf-8-sig"))))
    assert len(rows) == len(bundle["epochs"])
    for row, epoch in zip(rows, bundle["epochs"]):
        assert row["date_label"] == epoch["date_label"]
        assert row["acquisition_time_utc"] == (epoch["acquisition_time_utc"] or "")
        assert row["scientific_readiness"] == bundle["scientific_readiness"]
        assert row["scientific_acceptance"] == "FALSE"
        assert row["application_mode"] == "alpha_testing"
        if epoch["valid"]:
            assert float(row["displacement_mm"]) == pytest.approx(epoch["displacement_mm"], abs=1e-10)
        else:
            assert row["displacement_mm"] == ""

    h5_response = client.get(root + ".bundle.h5", params=params, headers=headers)
    assert h5_response.status_code == 200, h5_response.text
    assert h5_response.headers["x-insar-bundle-sha256"] == digest
    with h5py.File(io.BytesIO(h5_response.content), "r") as handle:
        assert handle.attrs["bundle_sha256"] == digest
        assert not bool(handle.attrs["scientific_acceptance"])
        hdf5_bundle = json.loads(handle["canonical_json_utf8"][:].tobytes().decode("utf-8"))
        assert hdf5_bundle == bundle
        expected_values = [np.nan if item["displacement_mm"] is None else item["displacement_mm"]
                           for item in bundle["epochs"]]
        np.testing.assert_allclose(handle["displacement_mm"][:], expected_values, equal_nan=True)
        np.testing.assert_array_equal(handle["valid"][:], [item["valid"] for item in bundle["epochs"]])
        uncertainty = bundle["measurement"]["displacement_uncertainty"]
        assert ("displacement_standard_deviation_mm" in handle) == (uncertainty["availability"] == "AVAILABLE")
        assert ("displacement_covariance_mm2" in handle) == (uncertainty["covariance_availability"] == "AVAILABLE")

    import zipfile
    from xml.etree import ElementTree as ET
    xlsx_response = client.get(root + ".xlsx", params=params, headers=headers)
    assert xlsx_response.status_code == 200, xlsx_response.text
    assert xlsx_response.headers["x-insar-bundle-sha256"] == digest
    assert "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" in xlsx_response.headers["content-type"]
    with zipfile.ZipFile(io.BytesIO(xlsx_response.content)) as workbook:
        assert workbook.testzip() is None
        namespace = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        description = ET.fromstring(workbook.read("xl/workbook.xml"))
        assert [item.attrib["name"] for item in description.findall(".//main:sheet", namespace)] == [
            "Точки", "Часові ряди", "Метадані"]
        metadata_sheet = ET.fromstring(workbook.read("xl/worksheets/sheet3.xml"))
        metadata_rows = metadata_sheet.findall(".//main:row", namespace)
        metadata_values = {}
        for row in metadata_rows[1:]:
            cells = row.findall("main:c", namespace)
            field = cells[0].find("main:is/main:t", namespace).text
            value_node = cells[1].find("main:is/main:t", namespace)
            metadata_values[field] = value_node.text if value_node is not None else None
        assert metadata_values["scientific_readiness"] == '"' + bundle["scientific_readiness"] + '"'
        assert metadata_values["scientific_acceptance"] == "false"
        assert metadata_values["application_mode"] == "\"alpha_testing\""
        series = ET.fromstring(workbook.read("xl/worksheets/sheet2.xml"))
        rows = series.findall(".//main:row", namespace)
        assert len(rows) == len(bundle["epochs"]) + 1
        first_epoch = bundle["epochs"][0]
        first_value = rows[1].find("main:c[@r='C2']/main:v", namespace)
        if first_epoch["valid"]:
            assert first_value is not None
            assert float(first_value.text) == pytest.approx(first_epoch["displacement_mm"], abs=1e-10)
        else:
            assert rows[1].find("main:c[@r='C2']", namespace) is None
    return bundle


def authenticate(client):
    response = client.get("/bootstrap", params={"token":TOKEN})
    assert response.status_code==200
    return {"X-Insar-Request":"1","Origin":ORIGIN}


@pytest.mark.parametrize(("ready", "launched_pid", "windows", "matches"), [
    ({"pid": 7}, 7, False, True),
    ({"pid": 8, "parent_pid": 7}, 7, True, True),
    ({"pid": 8, "parent_pid": 7}, 7, False, False),
    ({"pid": 8, "parent_pid": 9}, 7, True, False),
    ({"pid": True, "parent_pid": 7}, 7, True, False),
    ({"pid": 0, "parent_pid": 7}, 7, True, False),
    ({"pid": -1, "parent_pid": 7}, 7, True, False),
    ({"pid": 8, "parent_pid": True}, 7, True, False),
])
def test_worker_handshake_matches_direct_process_or_windows_launcher(ready, launched_pid, windows, matches):
    assert _worker_matches_launched_process(ready, launched_pid, windows=windows) is matches


@pytest.mark.parametrize(("field", "value"), [
    ("scientific_readiness", "VALIDATED"),
    ("scientific_acceptance", True),
])
def test_completion_rejects_product_level_scientific_promotion(tmp_path, field, value):
    job = tmp_path / "job"
    output = job / "output"
    output.mkdir(parents=True)
    request = job / "request.json"
    atomic_json(request, {"schema_version": "test-request/1"})
    result = {
        "schema_version": "insar-native-job-result/1",
        "state": "COMPLETED",
        "kind": "sbas",
        "scientific_readiness": "NOT_VALIDATED",
        "scientific_acceptance": False,
        "products": [{
            "kind": "sbas",
            "directory": "sbas",
            "scientific_readiness": "NOT_VALIDATED",
            "scientific_acceptance": False,
        }],
    }
    result["products"][0][field] = value
    atomic_json(output / "job.json", result)
    record = {"kind": "sbas", "request_sha256": sha256_file(request)}

    with pytest.raises(ValueError, match="Product science status must remain NOT_VALIDATED and unaccepted"):
        _completion_inventory(job, record, result)


def test_atomic_json_retries_transient_replace_denial(tmp_path, monkeypatch):
    path = tmp_path / "progress.json"
    atomic_json(path, {"stage": "old"})
    replace = desktop_jobs_module.os.replace
    calls = 0

    def transient_denial(source, destination):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise PermissionError("temporary Windows sharing violation")
        return replace(source, destination)

    monkeypatch.setattr(desktop_jobs_module.os, "replace", transient_denial)
    atomic_json(path, {"stage": "new"})
    assert calls == 2
    assert read_json(path) == {"stage": "new"}


def test_read_json_retries_transient_open_denial(tmp_path, monkeypatch):
    path = tmp_path / "progress.json"
    atomic_json(path, {"stage": "INVERTING"})
    original_open = Path.open
    calls = 0

    def transient_denial(target, *args, **kwargs):
        nonlocal calls
        if target == path and calls == 0:
            calls += 1
            raise PermissionError("temporary Windows sharing violation")
        return original_open(target, *args, **kwargs)

    monkeypatch.setattr(Path, "open", transient_denial)
    assert read_json(path) == {"stage": "INVERTING"}
    assert calls == 1


def test_read_json_retries_atomic_replacement_during_read(tmp_path, monkeypatch):
    path = tmp_path / "progress.json"
    atomic_json(path, {"stage": "INVERTING"})
    original_identity = desktop_jobs_module.file_identity
    calls = 0

    def one_transient_identity_change(target):
        nonlocal calls
        identity = original_identity(target)
        calls += 1
        if calls == 2:
            return (*identity[:-1], identity[-1] + 1)
        return identity

    monkeypatch.setattr(desktop_jobs_module, "file_identity", one_transient_identity_change)
    assert read_json(path) == {"stage": "INVERTING"}
    assert calls == 4


def test_atomic_json_sha256_handles_windows_stat_semantics(tmp_path):
    path = tmp_path / "atomic-record.json"
    atomic_json(path, {"payload": "written and closed before hashing"})
    assert sha256_file(path) == hashlib.sha256(path.read_bytes()).hexdigest()


def test_capabilities_report_missing_optional_tide_backend(tmp_path, monkeypatch):
    installed_version = importlib.metadata.version

    def version_or_missing(name):
        if name == "pyTMD":
            raise importlib.metadata.PackageNotFoundError(name)
        return installed_version(name)

    monkeypatch.setattr("insar_monitor.desktop.importlib.metadata.version", version_or_missing)
    with client_for(tmp_path) as client:
        authenticate(client)
        response = client.get("/api/capabilities")

    assert response.status_code == 200, response.text
    capabilities = response.json()
    assert "solid_earth_tide" not in capabilities["corrections"]
    assert capabilities["correction_backends"]["solid_earth_tide"] == {
        "package": "pyTMD", "required_version": "3.1.0", "installed_version": None, "available": False}
    assert capabilities["versions"]["pyTMD"] is None


def test_origin_session_and_request_boundary(tmp_path):
    with client_for(tmp_path) as client:
        assert client.get("/api/jobs").status_code==401
        assert client.get("/bootstrap?token=wrong").status_code==401
        assert client.get("/bootstrap", params={"token": "не-ASCII"}).status_code==401
        headers = authenticate(client)
        assert client.get("/bootstrap",params={"token":TOKEN}).status_code==401
        assert client.get("/api/jobs",headers={"Host":"attacker.example"}).status_code==403
        assert client.post("/api/jobs",json={},headers={**headers,"Origin":"https://attacker.example"}).status_code==403
        assert client.post("/api/jobs",json={}).status_code==403
        assert client.post("/api/inspect",json={},headers=headers).status_code==400
        response=client.get("/assets/app.js")
        assert response.status_code==200
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
        assert client.get("/api/jobs", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        capabilities = client.get("/api/capabilities").json()
        assert capabilities["queue_status"]["state"] == "RUNNING"
        assert all(item["id"] == "fernandina" and Path(item["input"]).is_file() for item in capabilities["examples"])


def test_real_http_job_worker_map_and_timeseries_round_trip(tmp_path):
    spec=specification(tmp_path)
    with client_for(tmp_path) as client:
        headers=authenticate(client)
        inspected=client.post("/api/inspect",json={"input":spec["input"]},headers=headers)
        assert inspected.status_code==200 and inspected.json()["shape"]==[3,2,8]
        assert inspected.json()["guidance"]["schema_version"]=="sarvex-sbas-guidance/1"
        assert inspected.json()["guidance"]["analysis_scope"]=="bounded_header_metadata_only"
        decisions={"schema_version":"sarvex-parameter-decisions/1","mode":"user","entries":[
            {"parameter":"reference_epoch","selected_value":0,"source":"accepted_recommendation",
             "basis_code":"FIRST_INPUT_EPOCH_CONVENTION"}]}
        response=client.post("/api/jobs",json={"specification":spec,"label":"Тестова ділянка",
            "decision_provenance":decisions},headers=headers)
        assert response.status_code==201,response.text
        assert response.json()["decision_provenance"]==decisions
        assert len(response.json()["decision_provenance_sha256"])==64
        job_id=response.json()["id"]
        record=finish(client.app.state.queue,job_id)
        assert record["state"]=="COMPLETED",record
        assert record["decision_provenance"]==decisions
        assert record["decision_provenance_sha256"]==response.json()["decision_provenance_sha256"]
        assert record["result"]["scientific_acceptance"] is False
        result=client.get(f"/api/jobs/{job_id}/map")
        assert result.status_code==200,result.text
        assert result.json()["kind"]=="raster"
        pixel=client.get(f"/api/jobs/{job_id}/pixel?row=0&column=1")
        assert pixel.status_code==200,pixel.text
        np.testing.assert_allclose(pixel.json()["displacement_mm"],[0,1,3],atol=1e-12)
        assert client.get(f"/api/jobs/{job_id}/pixel?row=-1").status_code==400
        # Product corruption must invalidate the identity cache used by the viewer.
        product=Path(record["output_directory"])/record["result"]["products"][0]["directory"]/'native_sbas.h5'
        with h5py.File(product,"r+") as f:f["velocity"][0,1]+=1
        rejected=client.get(f"/api/jobs/{job_id}/map")
        assert rejected.status_code==400 and "VERIFICATION" in rejected.text
        # Updating the data's own receipt cannot re-authorize modified output.
        receipt_path = product.parent / "run.json"
        receipt = read_json(receipt_path)
        receipt["product"]["sha256"] = hashlib.sha256(product.read_bytes()).hexdigest()
        receipt["product"]["bytes"] = product.stat().st_size
        atomic_json(receipt_path, receipt)
        rejected = client.get(f"/api/jobs/{job_id}/map")
        assert rejected.status_code == 400 and "VERIFICATION" in rejected.text
        result_path = Path(record["output_directory"]).parent / "result.json"
        changed = read_json(result_path)
        changed["products"][0]["directory"] = "../unrelated"
        atomic_json(result_path, changed)
        rejected = client.get(f"/api/jobs/{job_id}/map")
        assert rejected.status_code == 400 and "inventory" in rejected.text


def test_http_observation_export_reads_verified_prepared_sbas_contract_and_geometry(tmp_path):
    spec, geometry = contracted_sbas_specification(tmp_path)
    spec["parameters"]["store_covariance"] = True
    original_geometry = geometry.read_bytes()
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        submitted = client.post("/api/jobs", json={"specification": spec}, headers=headers)
        assert submitted.status_code == 201, submitted.text
        job_id = submitted.json()["id"]
        record = finish(client.app.state.queue, job_id)
        assert record["state"] == "COMPLETED", record

        endpoint = f"/api/jobs/{job_id}/observations.csv?row=0&column=1"
        response = client.get(endpoint, headers=headers)
        assert response.status_code == 200, response.text
        rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
        assert len(rows) == 3
        np.testing.assert_allclose([float(item["displacement_mm"]) for item in rows], [0., 1., 3.], atol=1e-12)
        assert rows[0]["axis_time_basis"] == "UTC_INSTANT"
        assert rows[0]["acquisition_time_utc"] == "2020-01-01T03:00:00.000000Z"
        assert float(rows[0]["latitude_deg"]) == 50.
        assert float(rows[0]["longitude_deg"]) == pytest.approx(30.001)
        assert rows[0]["los_positive"] == "toward_satellite"
        assert json.loads(rows[0]["reference"])["epoch"] == "2020-01-01"
        assert rows[0]["component_datum"]
        product_descriptor = record["completion"]["products"][0]
        bundle = assert_observation_bundle_parity(client, job_id, headers,
            {"row": 0, "column": 1}, expected_product=product_descriptor)
        np.testing.assert_allclose([item["displacement_mm"] for item in bundle["epochs"]], [0., 1., 3.], atol=1e-12)
        assert bundle["time"]["acquisition_instants_utc"][0] == "2020-01-01T03:00:00.000000Z"
        assert bundle["measurement"]["displacement_uncertainty"]["covariance_availability"] == "AVAILABLE"
        with h5py.File(Path(record["output_directory"]) / "sbas" / "native_sbas.h5", "r") as handle:
            covariance_mm2 = np.asarray(handle["timeseriesCovariance"][:, :, 0, 1], dtype=float) * 1e6
        np.testing.assert_allclose(bundle["measurement"]["displacement_uncertainty"]["covariance_mm2"],
                                   covariance_mm2, atol=1e-8)

        geometry.write_bytes(b"tampered geometry")
        assert client.get(endpoint, headers=headers).status_code == 400
        assert client.get(f"/api/jobs/{job_id}/observations.bundle.json?row=0&column=1",
                          headers=headers).status_code == 400
        geometry.write_bytes(original_geometry)

        serve_completed_product_as_scene(client, job_id, "scene_sbas")
        scene_response = client.get(endpoint, headers=headers)
        assert scene_response.status_code == 200, scene_response.text
        scene_rows = list(csv.DictReader(io.StringIO(scene_response.content.decode("utf-8-sig"))))
        assert scene_rows[0]["acquisition_time_utc"] == "2020-01-01T03:00:00.000000Z"
        assert float(scene_rows[0]["longitude_deg"]) == pytest.approx(30.001, abs=1e-6)
        scene_bundle = assert_observation_bundle_parity(client, job_id, headers,
            {"row": 0, "column": 1}, expected_product=product_descriptor)
        assert scene_bundle["geometry_time_contract"]["grid_id"] == bundle["geometry_time_contract"]["grid_id"]

        output = Path(record["output_directory"])
        contract_path = output / "sbas" / "geometry_time_contract.json"
        original_contract = contract_path.read_bytes()
        changed = json.loads(original_contract)
        changed["grid_id"] = "f" * 64
        contract_path.write_text(json.dumps(changed), encoding="utf-8")
        assert client.get(endpoint, headers=headers).status_code == 400
        assert client.get(f"/api/jobs/{job_id}/observations.bundle.h5?row=0&column=1",
                          headers=headers).status_code == 400
        contract_path.write_bytes(original_contract)

        for field_change in (
            lambda value: value["time"]["acquisition_instants_utc"].__setitem__(0, "2020-01-01T03:00:01.000000Z"),
            lambda value: value["los"].__setitem__("positive", "away_from_satellite"),
            lambda value: value["spatial_reference"].__setitem__("epoch", "2020-02-01"),
        ):
            changed = json.loads(original_contract)
            field_change(changed)
            contract_path.write_text(json.dumps(changed), encoding="utf-8")
            assert client.get(f"/api/jobs/{job_id}/observations.bundle.json?row=0&column=1",
                              headers=headers).status_code == 400
        contract_path.write_bytes(original_contract)

        data_path = output / "sbas" / "native_sbas.h5"
        with h5py.File(data_path, "r+") as handle:
            handle["timeseries"][0, 0, 1] += .001
        assert client.get(endpoint, headers=headers).status_code == 400
        assert client.get(f"/api/jobs/{job_id}/observations.bundle.json?row=0&column=1",
                          headers=headers).status_code == 400


def test_prepared_ps_queue_observation_export_and_scene_sidecar_resolution(tmp_path, monkeypatch):
    use_source_tree_for_worker(monkeypatch)
    ps_root = tmp_path / "prepared-ps"
    ps_root.mkdir()
    spec, _ = _ps_input(ps_root, epochs=9)
    stack = read_stack(spec["input"])
    geometry = tmp_path / "prepared-ps" / "prepared-ps-geometry.h5"
    geometry.parent.mkdir(parents=True, exist_ok=True)
    with h5py.File(geometry, "w") as handle:
        handle.create_dataset("latitude", data=np.full((len(stack.point_ids),), 50.))
        handle.create_dataset("longitude", data=30. + np.arange(len(stack.point_ids)) * .001)
    labels = [np.datetime_as_string(value, unit="D").replace("-", "") for value in stack.dates]
    contract = {"schema_version": "insar-geometry-time-contract/1", "grid_id": hashlib.sha256(b"prepared-ps-grid").hexdigest(),
        "grid": {"kind": "prepared_metric_points", "point_count": len(stack.point_ids)},
        "geometry_asset": {"name": geometry.name, "bytes": geometry.stat().st_size,
            "sha256": sha256_file(geometry)},
        "time": {"date_labels": labels, "axis_time_basis": "UTC_INSTANT", "acquisition_time_basis": "UTC_INSTANT",
            "acquisition_instants_utc": [f"{np.datetime_as_string(value, unit='D')}T03:00:00.000000Z"
                for value in stack.dates]},
        "los": {"positive": "toward_satellite"},
        "units": {"displacement": "m", "velocity": "m/year"},
        "spatial_reference": {"point_id": int(stack.point_ids[0]), "epoch": labels[0], "physically_stable": "NOT_ESTABLISHED"},
        "mask_semantics": {"component_datum": "prepared PS input components", "valid": "finite fit support"}}
    stack.lonlat_deg = np.column_stack((30. + stack.xy_m[:, 0] / 100000., 50. + stack.xy_m[:, 1] / 100000.))
    stack.metadata["geometry_time_contract"] = contract
    write_stack(spec["input"], stack)

    with client_for(tmp_path) as client:
        headers = authenticate(client)
        submitted = client.post("/api/jobs", json={"specification": spec}, headers=headers)
        assert submitted.status_code == 201, submitted.text
        job_id = submitted.json()["id"]
        record = finish(client.app.state.queue, job_id, timeout=60)
        assert record["state"] == "COMPLETED", record
        product = Path(record["output_directory"]) / record["result"]["products"][0]["directory"]
        result_contract = json.loads((product / "geometry_time_contract.json").read_text(encoding="utf-8"))
        assert result_contract["units"]["displacement"] == "mm"
        assert result_contract["units"]["velocity"] == "mm/year"
        assert result_contract["processing_lineage"]["input_units"] == {"displacement": "m", "velocity": "m/year"}
        endpoint = f"/api/jobs/{job_id}/observations.csv?point_index=0"
        response = client.get(endpoint, headers=headers)
        assert response.status_code == 200, response.text
        rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
        assert rows[0]["acquisition_time_utc"] == result_contract["time"]["acquisition_instants_utc"][0]
        assert float(rows[0]["longitude_deg"]) == pytest.approx(30.)
        assert float(rows[0]["latitude_deg"]) == pytest.approx(50.)
        assert float(rows[0]["displacement_mm"]) == pytest.approx(0., abs=1e-8)
        assert result_contract["geometry_asset"]["sha256"] == sha256_file(geometry)
        selected_product = record["completion"]["products"][0]
        point_id = rows[0]["point_id"]
        bundle = assert_observation_bundle_parity(client, job_id, headers,
            {"point_id": point_id}, expected_product=selected_product)
        assert bundle["measurement"]["displacement_uncertainty"]["availability"] == "NOT_PROVIDED"
        assert bundle["measurement"]["velocity_uncertainty"]["scope"].startswith("PER_POINT_VELOCITY_FIT_STANDARD_ERROR")
        selected_labels = [bundle["time"]["date_labels"][1], bundle["time"]["date_labels"][3]]
        subset = assert_observation_bundle_parity(client, job_id, headers,
            {"point_id": point_id}, date_labels=selected_labels, expected_product=selected_product)
        assert [item["date_label"] for item in subset["epochs"]] == selected_labels
        assert client.get(f"/api/jobs/{job_id}/observations.bundle.json?point_index=0",
                          headers=headers).status_code == 400

        serve_completed_product_as_scene(client, job_id, "scene_ps")
        scene_response = client.get(endpoint, headers=headers)
        assert scene_response.status_code == 200, scene_response.text
        scene_rows = list(csv.DictReader(io.StringIO(scene_response.content.decode("utf-8-sig"))))
        assert len(scene_rows) == len(labels)
        assert float(scene_rows[0]["displacement_mm"]) == pytest.approx(0., abs=1e-8)
        scene_bundle = assert_observation_bundle_parity(client, job_id, headers,
            {"point_id": point_id}, expected_product=selected_product)
        assert scene_bundle["spatial_reference"] == bundle["spatial_reference"]


def test_queue_exclusive_owner_and_cancel_before_execution(tmp_path):
    spec=specification(tmp_path)
    root=tmp_path/'queue'
    with LocalJobQueue(root) as queue:
        with pytest.raises(QueueBusyError):
            LocalJobQueue(root).start()
        with queue._mutex:
            record=queue.submit(spec)
            cancelled=queue.cancel(record['id'])
        assert cancelled['state']=='CANCELLED'
        assert not (root/record['id']/'output').exists()
    with LocalJobQueue(root) as restarted:
        assert restarted.get(record['id'])['state']=='CANCELLED'


def test_restart_never_promotes_an_incomplete_job(tmp_path):
    root=tmp_path/'queue';directory=root/('a'*32);directory.mkdir(parents=True)
    atomic_json(directory/'job.json',{'id':'a'*32,'state':'RUNNING','created_utc':'2026-01-01T00:00:00+00:00'})
    with LocalJobQueue(root) as queue:
        record=queue.get('a'*32)
        assert record['state']=='INTERRUPTED'
        assert record['error']['code']=='DESKTOP_RESTARTED'


def test_ps_real_child_process_result_viewer(tmp_path):
    from vendor_helpers.psinsar_synthetic import make_stack,demo_config
    from psinsar.io import write_stack
    stack,truth=make_stack(side=8,epochs=24)
    good_indices=np.flatnonzero(truth['good_points'])
    ids=np.arange(stack.shape[0],dtype=np.int64)+100000
    int64_min=-(2**63);large_id=2**53+1
    ids[good_indices[0]]=int64_min
    ids[good_indices[1]]=large_id
    ids[good_indices[2]]=-7
    ids[good_indices[3]]=2**63-1
    stack.point_ids=ids
    source=tmp_path/'explicit-analytic-ps.h5';write_stack(source,stack)
    config=asdict(demo_config());config['reference_point_id']=str(int64_min)
    spec={'schema_version':'insar-native-job/1','kind':'ps','input':str(source.resolve()),
          'parameters':config,'stable_control_ids':[str(int64_min),str(large_id),'-7']}
    from insar_monitor.processing.native_pipeline import NativePipelineError,validate_native_job
    normalized=validate_native_job(spec)
    assert normalized['parameters']['reference_point_id']==str(int64_min)
    assert normalized['stable_control_ids']==[str(int64_min),str(large_id),'-7']
    unsafe={**spec,'parameters':{**config,'reference_point_id':large_id}}
    with pytest.raises(NativePipelineError,match='POINT_ID_UNSAFE_NUMBER'):
        validate_native_job(unsafe)
    out_of_range={**spec,'parameters':{**config,'reference_point_id':str(2**63)}}
    with pytest.raises(NativePipelineError,match='POINT_ID_RANGE'):
        validate_native_job(out_of_range)
    with client_for(tmp_path) as client:
        headers=authenticate(client)
        response=client.post('/api/jobs',json={'specification':spec},headers=headers)
        assert response.status_code==201,response.text
        job_id=response.json()['id'];record=finish(client.app.state.queue,job_id,60)
        assert record['state']=='COMPLETED',record
        result=client.get(f'/api/jobs/{job_id}/map')
        assert result.status_code==200,result.text
        assert result.json()['kind']=='points'
        mapped=result.json()
        assert all(isinstance(point_id,str) for point_id in mapped['point_ids'])
        assert str(int64_min) in mapped['point_ids']
        assert str(int64_min) in mapped['metadata']['reference_point_ids'].values()
        point_position=mapped['point_ids'].index(str(int64_min))
        product_index=mapped['point_indices'][point_position]
        pixel=client.get(f'/api/jobs/{job_id}/pixel?point_index={product_index}')
        assert pixel.status_code==200,pixel.text
        assert pixel.json()['point_id']==str(int64_min)
        assert len(pixel.json()['displacement_mm'])==24
        product = Path(record["output_directory"]) / record["result"]["products"][0]["directory"]
        external = tmp_path / "external uncertainty.h5"
        with h5py.File(external, "w") as handle:
            handle.create_dataset("uncertainty", data=np.ones(1))
        data = product / "result.h5"
        with h5py.File(data, "r+") as handle:
            del handle["velocity_std_mm_year"]
            handle["velocity_std_mm_year"] = h5py.ExternalLink(str(external), "uncertainty")
        digest = hashlib.sha256(data.read_bytes()).hexdigest()
        receipt = read_json(product / "run_state.json")
        receipt["artifacts"]["result_h5"]["sha256"] = digest
        atomic_json(product / "run_state.json", receipt)
        with pytest.raises(ValueError, match="velocity_std_mm_year"):
            _verify_ps_product(product, digest)
        assert client.get(f"/api/jobs/{job_id}/pixel?point_index=0").status_code == 400


@pytest.mark.parametrize("mode", ["standard", "tiled"])
def test_safe_ps_queue_completion_and_observation_csv_use_final_mm_contract(tmp_path, mode, monkeypatch):
    use_source_tree_for_worker(monkeypatch)
    safe_root = tmp_path / "safe-inputs"
    safe_root.mkdir()
    spec = _safe_input(safe_root, epochs=5, bursts=1, method="ps")
    spec["ps_execution"] = {"mode": mode}
    policy = {"schema_version": "insar-numerical-policy/1", "velocity_tolerance_mm_year": .5,
        "displacement_tolerance_mm": 1., "min_common_points": 4,
        "frozen_at_utc": "2024-01-01T00:00:00.000000Z"}
    plan = {"schema_version": "insar-observation-plan/1", "plan_id": f"safe-ps-{mode}-plan",
        "point_ids": ["978", "984", "990", "996"], "reference_point_id": "990",
        "reference_date": "2024-01-01"}
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        spec = bind_candidate_via_api(client, headers, spec, f"safe-ps-{mode}-preregistration", policy, plan)
        submitted = client.post("/api/jobs", json={"specification": spec}, headers=headers)
        assert submitted.status_code == 201, submitted.text
        job_id = submitted.json()["id"]
        record = finish(client.app.state.queue, job_id, timeout=60)
        assert record["state"] == "COMPLETED", record
        selected = record["result"]["products"][0]
        product = Path(record["output_directory"]) / selected["directory"]
        contract = json.loads((product / "geometry_time_contract.json").read_text(encoding="utf-8"))
        assert contract["units"]["displacement"] == "mm"
        assert contract["units"]["velocity"] == "mm/year"
        assert contract["output_product"]["displacement_dataset"] == "displacement_mm"
        assert contract["time"]["axis_time_basis"] == "UTC_INSTANT"
        assert len(contract["time"]["acquisition_instants_utc"]) == 5
        assert contract["spatial_reference"]["point_id"] == 24 * 60 + 30
        assert contract["mask_semantics"]["component_datum"]

        data_path = product / "result.h5"
        with h5py.File(data_path, "r") as handle:
            ids = np.asarray(handle["point_ids"])
            displacement = np.asarray(handle["displacement_mm"][0])
            columns = ids % 60
            expected_velocity = -.0003 * (columns - 30) * 365.25 / 12 * (299792458. / 5.405e9) * 1000 / (4*np.pi)
            np.testing.assert_allclose(handle["velocity_mm_year"][:], expected_velocity, atol=.003)
            result_metadata = json.loads(handle.attrs["manifest_json"])
            assert result_metadata["displacement_units"] == "mm"
            assert result_metadata["velocity_units"] == "mm/year"
            point_id = int(ids[0])

        endpoint = f"/api/jobs/{job_id}/observations.csv?point_index=0"
        response = client.get(endpoint, headers=headers)
        assert response.status_code == 200, response.text
        rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
        assert len(rows) == 5
        assert all(item["point_id"] == str(point_id) for item in rows)
        assert all(item["axis_time_basis"] == "UTC_INSTANT" for item in rows)
        assert rows[0]["acquisition_time_utc"] == contract["time"]["acquisition_instants_utc"][0]
        np.testing.assert_allclose([float(item["displacement_mm"]) for item in rows], displacement, atol=1e-12)
        assert rows[0]["component_label"]
        assert rows[0]["fit_ok"] == "TRUE"
        assert rows[0]["latitude_deg"]
        assert rows[0]["longitude_deg"]
        assert json.loads(rows[0]["reference"])["epoch_date"] == "20240101"
        completed_descriptor = record["completion"]["products"][0]
        bundle = assert_observation_bundle_parity(client, job_id, headers,
            {"point_id": str(point_id)}, expected_product=completed_descriptor)
        np.testing.assert_allclose([item["displacement_mm"] for item in bundle["epochs"]], displacement, atol=1e-12)
        if "incidenceAngle" in contract.get("geometry_fields", {}):
            shape = contract["grid"]["full_resolution_shape"]
            sample_row, sample_column = divmod(point_id, shape[1])
            field = contract["geometry_fields"]["incidenceAngle"]
            field_asset = next(asset for asset in contract["geometry_assets"]
                if asset["sha256"] == field["sha256"])
            field_path = Path(record["output_directory"]) / field_asset["path_relative_to_job"]
            geometry_values = np.load(field_path, mmap_mode="r", allow_pickle=False)
            assert bundle["spatial"]["los_geometry"]["incidenceAngle"]["value"] == pytest.approx(
                float(geometry_values[sample_row, sample_column]))
            del geometry_values

        from insar_monitor.desktop_comparison import completed_product_descriptor
        candidate_descriptor = completed_product_descriptor(client.app.state.queue.root, job_id, 0)
        assert candidate_descriptor["parent_job_kind"] == "safe_ps"
        assert candidate_descriptor["product_kind"] == "ps"
        page = client.get("/", headers=headers)
        assert 'id="comparison-sbas-reference-descriptor"' in page.text
        assert 'id="comparison-ps-reference-descriptor"' not in page.text
        assert_queued_comparison_blocks_missing_reference(client, headers, client.app.state.queue,
            job_id, unavailable_ps_reference(tmp_path / "missing-safe-ps-reference"), policy, plan)

        if mode == "standard":
            asset = contract["geometry_assets"][0]
            geometry_path = Path(record["output_directory"]) / asset["path_relative_to_job"]
            original_geometry = geometry_path.read_bytes()
            geometry_path.write_bytes(b"tampered geometry")
            assert client.get(endpoint, headers=headers).status_code == 400
            geometry_path.write_bytes(original_geometry)


def test_safe_sbas_queue_observation_csv_reads_hash_bound_geometry_and_exact_time(tmp_path, monkeypatch):
    use_source_tree_for_worker(monkeypatch)
    safe_root = tmp_path / "safe-sbas-inputs"
    safe_root.mkdir()
    spec = _safe_input(safe_root, epochs=3, bursts=1, method="sbas")
    spec["connections"] = 1
    spec["pair_config"]["unwrap_method"] = "icu"
    policy = {"schema_version": "insar-numerical-policy/1", "velocity_tolerance_mm_year": .5,
        "displacement_tolerance_mm": 1., "min_common_points": 2,
        "frozen_at_utc": "2024-01-01T00:00:00.000000Z"}
    plan = {"schema_version": "insar-sbas-observation-plan/1", "plan_id": "safe-sbas-missing-reference-plan",
        "grid_id": "0" * 64, "pixels": [[0, 0], [0, 1]], "reference_pixel": [0, 0],
        "reference_date": "2024-01-01"}
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        spec = bind_candidate_via_api(client, headers, spec, "safe-sbas-preregistration", policy, plan)
        submitted = client.post("/api/jobs", json={"specification": spec}, headers=headers)
        assert submitted.status_code == 201, submitted.text
        job_id = submitted.json()["id"]
        record = finish(client.app.state.queue, job_id, timeout=90)
        assert record["state"] == "COMPLETED", record
        selected = record["result"]["products"][0]
        output = Path(record["output_directory"])
        product = output / selected["directory"]
        contract = json.loads((product / "geometry_time_contract.json").read_text(encoding="utf-8"))
        asset = contract["geometry_asset"]
        geometry = output / asset["path_relative_to_job"]
        assert geometry.is_file() and sha256_file(geometry) == asset["sha256"]
        with h5py.File(product / "native_sbas.h5", "r") as handle:
            row, column = map(int, np.argwhere(np.asarray(handle["status"]) == 1)[0])
            expected = np.asarray(handle["timeseries"][:, row, column], dtype=float) * 1000
        endpoint = f"/api/jobs/{job_id}/observations.csv?row={row}&column={column}"
        response = client.get(endpoint, headers=headers)
        assert response.status_code == 200, response.text
        rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
        np.testing.assert_allclose([float(item["displacement_mm"]) for item in rows], expected, atol=1e-9)
        assert rows[0]["axis_time_basis"] == "UTC_INSTANT"
        assert rows[0]["acquisition_time_utc"] == contract["time"]["acquisition_instants_utc"][0]
        with h5py.File(geometry, "r") as handle:
            assert float(rows[0]["latitude_deg"]) == pytest.approx(float(handle["latitude"][row, column]))
            assert float(rows[0]["longitude_deg"]) == pytest.approx(float(handle["longitude"][row, column]))
        assert rows[0]["los_positive"] == "toward_satellite"
        assert rows[0]["component_datum"]
        bundle = assert_observation_bundle_parity(client, job_id, headers,
            {"row": row, "column": column}, expected_product=record["completion"]["products"][0])
        np.testing.assert_allclose([item["displacement_mm"] for item in bundle["epochs"]], expected, atol=1e-9)
        from insar_monitor.desktop_comparison import completed_product_descriptor
        candidate_descriptor = completed_product_descriptor(client.app.state.queue.root, job_id, 0)
        assert candidate_descriptor["parent_job_kind"] == "safe_sbas"
        assert candidate_descriptor["product_kind"] == "sbas"
        assert_queued_comparison_blocks_missing_reference(client, headers, client.app.state.queue,
            job_id, unavailable_sbas_reference(tmp_path / "missing-safe-sbas-reference"), policy, plan)
        assert bundle["time"]["acquisition_instants_utc"][0] == contract["time"]["acquisition_instants_utc"][0]


def wait_for(predicate, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(.02)
    pytest.fail("Expected local process state was not observed before the deadline")


def test_cancel_actual_running_inversion_and_restart_queue(tmp_path):
    spec = specification(tmp_path, width=12000)
    root = tmp_path / "queue"
    with LocalJobQueue(root, poll_seconds=.02, cancellation_grace_seconds=1) as queue:
        record = queue.submit(spec)
        job_id = record["id"]
        wait_for(lambda: queue.get(job_id).get("progress", {}).get("stage") == "INVERTING")
        assert worker_lease_busy(root / job_id)
        assert queue.get(job_id)["state"] == "RUNNING"
        assert queue.cancel(job_id)["state"] == "CANCELLING"
        cancelled = finish(queue, job_id)
        assert cancelled["state"] == "CANCELLED"
        assert not (root / job_id / "result.json").exists()
        assert not worker_lease_busy(root / job_id)
    with LocalJobQueue(root, poll_seconds=.02) as restarted:
        assert restarted.get(job_id)["state"] == "CANCELLED"
        small = tmp_path / "small"
        small.mkdir()
        next_job = restarted.submit(specification(small))
        assert finish(restarted, next_job["id"])["state"] == "COMPLETED"


def test_parent_crash_drains_real_worker_before_restart_runs_next_job(tmp_path):
    spec = specification(tmp_path, width=16000)
    request_path = tmp_path / "owner-input.json"
    atomic_json(request_path, spec)
    root = tmp_path / "queue"
    script = tmp_path / "test_owner.py"
    script.write_text("""import sys, time
from pathlib import Path
from insar_monitor.desktop_jobs import LocalJobQueue, atomic_json, read_json
queue = LocalJobQueue(Path(sys.argv[1]), poll_seconds=.02, cancellation_grace_seconds=.4).start()
job = queue.submit(read_json(Path(sys.argv[2])))
atomic_json(Path(sys.argv[3]), {'id':job['id']})
while True:
    time.sleep(.05)
""", encoding="utf-8")
    launched = tmp_path / "owner-ready.json"
    owner = subprocess.Popen([sys.executable, str(script), str(root), str(request_path), str(launched)],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        wait_for(launched.exists)
        job_id = read_json(launched)["id"]
        directory = root / job_id
        def computing():
            try:
                return read_json(directory / "progress.json").get("stage") == "INVERTING"
            except FileNotFoundError:
                return False
        wait_for(computing)
        assert worker_lease_busy(directory)
        owner.kill()
        owner.wait(timeout=5)
        small = tmp_path / "small-after-crash"
        small.mkdir()
        with LocalJobQueue(root, poll_seconds=.02) as restarted:
            next_job = restarted.submit(specification(small))
            with restarted._mutex:
                if worker_lease_busy(directory):
                    assert restarted.get(next_job["id"])["state"] == "QUEUED"
                    assert restarted._process is None
            old = finish(restarted, job_id)
            assert old["state"] == "INTERRUPTED"
            assert not worker_lease_busy(directory)
            assert (directory / "owner_lost.json").is_file()
            assert not (directory / "result.json").exists()
            assert finish(restarted, next_job["id"])["state"] == "COMPLETED"
    finally:
        if owner.poll() is None:
            owner.kill()
        owner.communicate(timeout=5)


def test_restart_records_lost_owner_for_stale_job_without_worker(tmp_path):
    root = tmp_path / "queue"
    job_id = "a" * 32
    directory = root / job_id
    directory.mkdir(parents=True)
    atomic_json(directory / "job.json", {
        "id": job_id, "label": "stale worker", "kind": "sbas", "state": "RUNNING",
        "created_utc": "2026-12-02T00:00:00+00:00", "started_utc": "2026-12-02T00:00:01+00:00",
        "finished_utc": None, "scientific_readiness": "NOT_VALIDATED", "request_sha256": "0" * 64,
    })

    with LocalJobQueue(root, poll_seconds=.02) as restarted:
        old = restarted.get(job_id)
        assert old["state"] == "INTERRUPTED"
        assert old["error"]["code"] == "DESKTOP_RESTARTED"
        assert read_json(directory / "owner_lost.json")["code"] == "PARENT_LOST"


def test_scheduler_failure_is_visible_and_retains_single_owner(tmp_path):
    spec = specification(tmp_path)
    root = tmp_path / "queue"
    with LocalJobQueue(root, poll_seconds=.02) as queue:
        def broken_poll():
            raise OSError("test-only scheduler I/O failure")
        with queue._mutex:
            queue._poll = broken_poll
            queue._wake.set()
        wait_for(lambda: queue.health()["state"] == "FAILED")
        assert read_json(root / "queue_status.json")["error"]["code"] == "QUEUE_LOOP_FAILED"
        with pytest.raises(QueueUnavailableError):
            queue.submit(spec)
        with pytest.raises(QueueBusyError):
            LocalJobQueue(root).start()
    with LocalJobQueue(root) as restarted:
        assert restarted.health()["state"] == "RUNNING"


def test_submit_cannot_enter_queue_after_close_during_validation(tmp_path, monkeypatch):
    from insar_monitor.processing import native_pipeline
    spec = specification(tmp_path)
    queue = LocalJobQueue(tmp_path / "queue").start()
    entered, release = threading.Event(), threading.Event()
    original = native_pipeline.validate_native_job
    def validation(value, **options):
        entered.set()
        assert release.wait(5)
        return original(value, **options)
    monkeypatch.setattr(native_pipeline, "validate_native_job", validation)
    errors = []
    def submit():
        try:
            queue.submit(spec)
        except BaseException as exc:
            errors.append(exc)
    thread = threading.Thread(target=submit)
    thread.start()
    assert entered.wait(5)
    queue.close()
    release.set()
    thread.join(timeout=5)
    assert len(errors) == 1 and isinstance(errors[0], QueueUnavailableError)
    assert queue.list() == []


def test_actual_body_bytes_and_strict_json_are_bounded(tmp_path):
    with client_for(tmp_path) as client:
        headers = {**authenticate(client), "Content-Type": "application/json"}
        bad = client.post("/api/inspect", content=b"{}          ", headers={**headers, "Content-Length": "2"})
        assert bad.status_code == 400 and "Content-Length" in bad.text
        large = client.post("/api/inspect", content=b" "*(1024**2+1), headers={**headers, "Content-Length": "2"})
        assert large.status_code == 413
        for text in ('{"input":1e400}', '{"input":"a","input":"b"}', '{"input":9999999999999999999999999}'):
            response = client.post("/api/inspect", content=text, headers=headers)
            assert response.status_code == 400
        assert client.get("/api/jobs", headers={"Cookie": r'insar_session="\377"'}).status_code == 401


def test_pythonw_missing_streams_allow_real_uvicorn_logging_without_replacing_existing_streams(tmp_path, monkeypatch):
    import logging
    import uvicorn
    selected = tmp_path / "logs" / "launcher.log"
    with monkeypatch.context() as patch:
        patch.setenv("INSAR_MONITOR_DESKTOP_LOG", str(selected))
        patch.setattr(sys, "stdout", None)
        patch.setattr(sys, "stderr", None)
        with _desktop_streams(tmp_path):
            assert sys.stdout is sys.stderr and sys.stdout is not None
            uvicorn.Config(create_desktop_app(tmp_path, bootstrap_token=TOKEN, origin=ORIGIN), access_log=False)
            logging.getLogger("uvicorn.error").warning("test-only pythonw log message")
            print("test-only missing stdout")
        assert sys.stdout is None and sys.stderr is None
    assert "test-only pythonw log message" in selected.read_text(encoding="utf-8")
    assert "test-only missing stdout" in selected.read_text(encoding="utf-8")
    with monkeypatch.context() as patch:
        existing = io.StringIO()
        patch.setattr(sys, "stdout", existing)
        patch.setattr(sys, "stderr", None)
        patch.delenv("INSAR_MONITOR_DESKTOP_LOG", raising=False)
        with _desktop_streams(tmp_path):
            assert sys.stdout is existing
            print("test-only stderr fallback", file=sys.stderr)
        assert sys.stdout is existing and sys.stderr is None
    assert (tmp_path / "logs" / "desktop.log").is_file()
    # Restore ordinary handlers after exercising GUI-subsystem stream setup.
    uvicorn.Config(create_desktop_app(tmp_path, bootstrap_token=TOKEN, origin=ORIGIN), access_log=False)


def test_pythonw_worker_uses_only_its_existing_private_console_peer(tmp_path):
    windowed = tmp_path / "private runtime" / "pythonw.exe"
    windowed.parent.mkdir()
    windowed.write_bytes(b"test-only path fixture, not executable code")
    with pytest.raises(FileNotFoundError, match="private worker"):
        _worker_python(str(windowed), windows=True)
    console = windowed.with_name("python.exe")
    console.write_bytes(b"test-only path fixture, not executable code")
    assert _worker_python(str(windowed), windows=True) == str(console)
    assert _worker_python(sys.executable, windows=False) == str(Path(sys.executable).absolute())


def _seed_completed_comparison_product(queue_root, job_id, engine_sha, *, independent_reference=False):
    from test_comparison import _write_ps_job
    _write_ps_job(queue_root.parent, job_id, engine_sha=engine_sha)
    directory = queue_root / job_id
    if independent_reference:
        from psinsar.io import Result, read_result, write_result
        product = directory / "output" / "ps"
        data_path = product / "result.h5"
        result = read_result(data_path)
        metadata = dict(result.metadata)
        metadata.update(source_input_sha256=metadata["input_sha256"],
            upstream_repository="https://example.invalid/independent-processor",
            upstream_commit="1" * 40, validation_source="independent_control")
        write_result(data_path, Result(arrays=result.arrays, metadata=metadata))
        receipt_path = product / "run_state.json"
        receipt = read_json(receipt_path)
        receipt["artifacts"]["result_h5"]["sha256"] = sha256_file(data_path)
        atomic_json(receipt_path, receipt)
    record = read_json(directory / "job.json")
    record.pop("output_directory", None)
    atomic_json(directory / "job.json", record)
    result = read_json(directory / "result.json")
    record["completion"] = _completion_inventory(directory, record, result)
    atomic_json(directory / "job.json", record)


def _bind_seeded_candidate_protocol(queue_root, job_id, policy, plan, protocol_id):
    from insar_monitor.processing.native_pipeline import (
        _canonical_sha256, _prepared_input_content_inventory, _validation_protocol_hashes,
    )

    directory = queue_root / job_id
    request_path = directory / "request.json"
    specification = read_json(request_path)
    record = read_json(directory / "job.json")
    created = datetime.fromisoformat(record["created_utc"].replace("Z", "+00:00"))
    bound_at = (created - timedelta(days=1)).astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    preflight_path = directory / "preflight.json"
    preflight = (read_json(preflight_path) if preflight_path.exists() else {
        "schema_version": "insar-native-preflight/1", "ready": True,
        "inventory": {"seeded_test_candidate": job_id}})
    input_content_inventory = _prepared_input_content_inventory(specification)
    input_content_inventory_sha256 = (_canonical_sha256(input_content_inventory)
        if input_content_inventory is not None else None)
    if input_content_inventory is not None:
        preflight["inventory"] = {**preflight["inventory"],
            "input_content_inventory": input_content_inventory}
    candidate_sha256 = _canonical_sha256(specification)
    inventory_sha256 = _canonical_sha256(preflight["inventory"])
    hashes = _validation_protocol_hashes(kind=record["kind"], candidate_sha256=candidate_sha256,
        inventory_sha256=inventory_sha256, policy=policy, plan=plan,
        input_content_inventory_sha256=input_content_inventory_sha256)
    core = {"schema_version": "insar-validation-protocol/2", "protocol_id": protocol_id,
        "profile": "PS_PRODUCT_NUMERICAL/1" if record["kind"] in {"ps", "safe_ps", "scene_ps"}
            else "SBAS_PRODUCT_NUMERICAL/1", "bound_at_utc": bound_at,
        "candidate_specification_sha256": candidate_sha256,
        "preflight_inventory_sha256": inventory_sha256,
        "input_content_inventory": input_content_inventory,
        "input_content_inventory_sha256": input_content_inventory_sha256,
        "policy": policy, "plan": plan, **hashes}
    protocol = {**core, "protocol_sha256": _canonical_sha256(core)}
    # Match the browser JSON.stringify wire form, which writes 1.0 as 1.
    wire_policy = dict(protocol["policy"])
    for field in ("velocity_tolerance_mm_year", "displacement_tolerance_mm"):
        value = wire_policy[field]
        if type(value) is float and value.is_integer():
            wire_policy[field] = int(value)
    protocol["policy"] = wire_policy
    specification["validation_protocol"] = protocol
    atomic_json(request_path, specification)
    preflight["normalized_specification"] = specification
    atomic_json(preflight_path, preflight)
    result_path = directory / "result.json"
    result = read_json(result_path)
    result["validation_protocol"] = protocol
    atomic_json(result_path, result)
    atomic_json(directory / "output" / "job.json", result)
    record["request_sha256"] = sha256_file(request_path)
    record["validation_protocol"] = protocol
    record["validation_protocol_sha256"] = protocol["protocol_sha256"]
    record["candidate_specification_sha256"] = protocol["candidate_specification_sha256"]
    record["preflight_sha256"] = sha256_file(preflight_path)
    record["completion"] = _completion_inventory(directory, record, result)
    atomic_json(directory / "job.json", record)
    return protocol


def test_comparison_desktop_worker_persists_and_serves_verified_report(tmp_path, monkeypatch):
    use_source_tree_for_worker(monkeypatch)
    from test_comparison import _externalize_reference
    from insar_monitor.desktop_comparison import completed_product_descriptor
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        queue = client.app.state.queue
        candidate_id, reference_id = "a" * 32, "b" * 32
        _seed_completed_comparison_product(queue.root, candidate_id, "1" * 64)
        _seed_completed_comparison_product(queue.root, reference_id, "2" * 64,
                                           independent_reference=True)
        reference_job = completed_product_descriptor(queue.root, reference_id, 0)
        reference = _externalize_reference(queue.root.parent, reference_job)
        reference["product_directory"] = str((queue.root.parent / reference["product_directory"]).resolve())
        for asset in reference["geometry_assets"]:
            asset["path"] = str((queue.root.parent / asset["path"]).resolve())

        page = client.get("/")
        assert page.status_code == 200
        assert 'id="comparison-candidate"' in page.text
        assert 'id="comparison-reference-descriptor"' in page.text
        assert 'id="comparison-report"' in page.text

        request_body = {
            "candidate": {"job_id": candidate_id, "product_index": 0},
            "reference": reference,
            "policy": {"schema_version": "insar-numerical-policy/1",
                "velocity_tolerance_mm_year": .5, "displacement_tolerance_mm": 1.,
                "min_common_points": 4, "frozen_at_utc": "2026-11-30T00:00:00.000000Z"},
            "plan": {"schema_version": "insar-observation-plan/1", "plan_id": "desktop-test-plan",
                "point_ids": ["100", "101", "102", "103"], "reference_point_id": "100",
                "reference_date": "2020-01-01"}}
        candidate_protocol = _bind_seeded_candidate_protocol(queue.root, candidate_id, request_body["policy"],
            request_body["plan"], "desktop-ps-preregistration")
        altered = dict(request_body)
        altered["policy"] = {**request_body["policy"], "velocity_tolerance_mm_year": 10.}
        mismatch = client.post("/api/comparisons", headers=headers, json=altered)
        assert mismatch.status_code == 400
        assert "exactly match" in mismatch.text

        native_reference = client.post("/api/comparisons", headers=headers, json={
            **request_body, "reference": {"job_id": reference_id, "product_index": 0}})
        assert native_reference.status_code == 400
        assert "independent PS reference descriptor" in native_reference.text

        response = client.post("/api/comparisons", headers=headers, json=request_body)
        assert response.status_code == 201, response.text
        job = finish(queue, response.json()["id"], timeout=40)
        assert job["state"] == "COMPLETED", job.get("error")
        assert job["scientific_readiness"] == "NOT_VALIDATED"

        report_response = client.get(f"/api/comparisons/{job['id']}/report", headers=headers)
        assert report_response.status_code == 200, report_response.text
        report = report_response.json()
        assert report["decision"] == "NUMERICAL_PASS", {
            key: report.get(key) for key in ("reason_codes", "reasons", "details")}
        assert report["scientific_acceptance"] is False
        protocol_report = report["validation_protocol"]
        assert protocol_report["protocol_sha256"] == candidate_protocol["protocol_sha256"]
        assert protocol_report["policy_sha256"] == report["policy"]["sha256"]
        assert protocol_report["plan_sha256"] == report["plan"]["sha256"]
        assert protocol_report["support_sha256"] and protocol_report["exclusions_sha256"]
        comparison_request = read_json(queue.root / response.json()["id"] / "comparison-request.json")
        assert comparison_request["validation_protocol_sha256"] == candidate_protocol["protocol_sha256"]
        report_path = queue.root.parent / "comparison-reports" / job["result"]["comparison_report"]["filename"]
        report_path.write_bytes(report_path.read_bytes() + b" ")
        changed = client.get(f"/api/comparisons/{job['id']}/report", headers=headers)
        assert changed.status_code == 400


def _seed_completed_sbas_comparison_product(queue_root, job_id, *, reference_pixel, reference_epoch):
    from test_comparison import _write_sbas_job
    job = _write_sbas_job(queue_root.parent, job_id, reference_pixel=reference_pixel,
                          reference_epoch=reference_epoch)
    source_directory = Path(job["job_directory"])
    directory = queue_root / job_id
    source_directory.rename(directory)
    request_path = directory / "request.json"
    request = read_json(request_path)
    request["input"] = str((directory / "input.h5").resolve())
    atomic_json(request_path, request)
    record = read_json(directory / "job.json")
    record.pop("output_directory", None)
    record["request_sha256"] = sha256_file(request_path)
    atomic_json(directory / "job.json", record)
    result = read_json(directory / "result.json")
    record["completion"] = _completion_inventory(directory, record, result)
    atomic_json(directory / "job.json", record)


def test_sbas_comparison_desktop_worker_persists_and_serves_report(tmp_path, monkeypatch):
    use_source_tree_for_worker(monkeypatch)
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        queue = client.app.state.queue
        candidate_id, reference_id = "c" * 32, "d" * 32
        _seed_completed_sbas_comparison_product(queue.root, candidate_id,
            reference_pixel=(0, 0), reference_epoch=0)
        _seed_completed_sbas_comparison_product(queue.root, reference_id,
            reference_pixel=(0, 1), reference_epoch=1)
        contract = read_json(queue.root / candidate_id / "output" / "sbas" / "geometry_time_contract.json")

        policy = {"schema_version": "insar-numerical-policy/1",
            "velocity_tolerance_mm_year": .5, "displacement_tolerance_mm": 1.,
            "min_common_points": 3, "frozen_at_utc": "2024-01-01T00:00:00.000000Z"}
        plan = {"schema_version": "insar-sbas-observation-plan/1", "plan_id": "desktop-sbas-test-plan",
            "grid_id": contract["grid_id"], "pixels": [[0, 1], [0, 2], [0, 3], [0, 4]],
            "reference_pixel": [0, 2], "reference_date": "2020-01-02"}
        candidate_protocol = _bind_seeded_candidate_protocol(queue.root, candidate_id, policy, plan,
            "desktop-sbas-preregistration")
        assert type(candidate_protocol["policy"]["displacement_tolerance_mm"]) is int
        response = client.post("/api/comparisons", headers=headers, json={
            "candidate": {"job_id": candidate_id, "product_index": 0},
            "reference": {"job_id": reference_id, "product_index": 0},
            "policy": policy, "plan": plan})
        assert response.status_code == 201, response.text
        job = finish(queue, response.json()["id"], timeout=40)
        assert job["state"] == "COMPLETED", job.get("error")
        report_response = client.get(f"/api/comparisons/{job['id']}/report", headers=headers)
        assert report_response.status_code == 200, report_response.text
        report = report_response.json()
        assert report["decision"] == "NUMERICAL_PASS", report
        assert report["scientific_readiness"] == "NOT_VALIDATED"
        assert report["scientific_acceptance"] is False
        assert report["validation_protocol"]["protocol_sha256"] == candidate_protocol["protocol_sha256"]
        assert report["policy"]["sha256"] == candidate_protocol["policy_sha256"]
        assert report["plan"]["sha256"] == candidate_protocol["plan_sha256"]
        comparison_request = read_json(queue.root / response.json()["id"] / "comparison-request.json")
        assert comparison_request["validation_protocol_sha256"] == candidate_protocol["protocol_sha256"]
