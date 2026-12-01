"""Real bundled-worker integration through persisted PS run API endpoints."""
from dataclasses import asdict
import json
from pathlib import Path
import sys
import time

from fastapi.testclient import TestClient
from psinsar.io import write_stack
from psinsar.synthetic import demo_config, make_stack

from insar_monitor.api import app
from insar_monitor.processing.ps_jobs import _worker_command


def test_frozen_host_uses_installed_private_worker(tmp_path, monkeypatch):
    executable = tmp_path / "InSAR-Monitor.exe"
    worker = tmp_path / "engines" / "psinsar" / "psinsar-worker.exe"
    worker.parent.mkdir(parents=True)
    worker.write_bytes(b"test-only placeholder")
    monkeypatch.setattr(sys, "executable", str(executable))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("INSAR_PSINSAR_WORKER", raising=False)
    assert _worker_command() == ([str(worker)], False)


def test_ps_run_uses_worker_persists_result_and_serves_products(tmp_path, monkeypatch):
    monkeypatch.setenv("INSAR_DATA_DIR", str(tmp_path / "application-data"))
    stack, _truth = make_stack(side=14, epochs=42)
    stack_path = write_stack(tmp_path / "prepared-stack.h5", stack)
    with TestClient(app) as client:
        response = client.post("/v1/processing/runs", json={
            "stack_path": str(stack_path), "tiled": False,
            "config": asdict(demo_config()), "max_memory_mb": 4096,
            "timeout_seconds": 180})
        assert response.status_code == 202, response.text
        queued = response.json()
        run_id = queued["run_id"]
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            current = client.get(f"/v1/processing/runs/{run_id}").json()
            if current["status"] in {"COMPLETED", "FAILED", "CANCELLED"}:
                break
            time.sleep(.1)
        assert current["status"] == "COMPLETED", current
        assert current["result"]["engine"] == "psinsar"
        assert current["result"]["processing_status"] == "COMPLETED"
        assert current["result"]["scientific_status"] == "NOT_INDEPENDENTLY_VALIDATED"
        assert current["result"]["process"]["process_tree_stopped"] is True

        events = client.get(f"/v1/processing/runs/{run_id}/events").json()["events"]
        assert any(event.get("event") == "progress" for event in events)
        assert events[-1]["status"] == "COMPLETED"
        logs = client.get(f"/v1/processing/runs/{run_id}/logs")
        assert logs.status_code == 200
        assert '"event": "completed"' in logs.text
        for artifact in ("result_h5", "csv", "geojson", "quality_json"):
            downloaded = client.get(f"/v1/processing/runs/{run_id}/artifacts/{artifact}")
            assert downloaded.status_code == 200
            assert downloaded.content
        geojson = client.get(f"/v1/processing/runs/{run_id}/artifacts/geojson").json()
        feature = geojson["features"][0]
        point_id = feature["id"]
        mapped = client.get(f"/v1/processing/runs/{run_id}/points?limit=25").json()
        assert mapped["point_count"] >= mapped["shown_count"]
        assert mapped["shown_count"] <= 25
        assert mapped["points"][0]["point_id"]
        assert mapped["observable"] == "relative_line_of_sight_towards_satellite"
        series = client.get(f"/v1/processing/runs/{run_id}/points/{point_id}/series")
        assert series.status_code == 200, series.text
        payload = series.json()
        assert payload["point_id"] == point_id
        assert payload["observable"] == "relative_line_of_sight_towards_satellite"
        assert payload["units"] == {"displacement": "mm", "velocity": "mm/year"}
        assert len(payload["dates"]) == 42
        assert client.get("/v1/processing/runs?limit=10").json()["runs"][0]["run_id"] == run_id
        assert client.get(f"/v1/processing/runs/{run_id}/artifacts/unknown").status_code == 422


def test_ps_run_rejects_untrusted_or_non_engine_stack_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("INSAR_DATA_DIR", str(tmp_path / "application-data"))
    bad = tmp_path / "not-a-stack"
    bad.mkdir()
    (bad / "stack.json").write_text(json.dumps({"schema": "other"}), encoding="utf-8")
    with TestClient(app) as client:
        response = client.post("/v1/processing/runs", json={"stack_path": str(bad)})
    assert response.status_code == 422
    assert "psinsar.stack/1" in response.json()["detail"]
