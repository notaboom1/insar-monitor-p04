"""Real bundled-worker integration through persisted PS run API endpoints."""
from dataclasses import asdict
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from psinsar.io import write_stack
from psinsar.synthetic import demo_config, make_stack

from insar_monitor.api import app
from insar_monitor.processing.ps_jobs import PSRunManager, _worker_command
from insar_monitor.processing.errors import PSRunError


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


def test_ps_manager_has_one_lifespan_owner_for_concurrent_first_requests(tmp_path, monkeypatch):
    monkeypatch.setenv("INSAR_DATA_DIR", str(tmp_path / "application-data"))
    original = PSRunManager.__init__
    created = []
    def counted(self, *args, **kwargs):
        created.append(self)
        return original(self, *args, **kwargs)
    monkeypatch.setattr(PSRunManager, "__init__", counted)
    with TestClient(app) as client:
        manager = app.state.ps_runs
        with ThreadPoolExecutor(max_workers=8) as pool:
            responses = list(pool.map(lambda _: client.get("/v1/processing/runs?limit=1"), range(16)))
        assert all(response.status_code == 200 for response in responses)
        assert app.state.ps_runs is manager
        assert created == [manager]


def test_ps_manager_exclusive_lease_blocks_another_host_and_constructor_failure_releases_it(tmp_path, monkeypatch):
    directory = tmp_path / "shared-state"
    manager = PSRunManager(directory)
    try:
        child_code = """import sys
from pathlib import Path
from insar_monitor.processing.ps_jobs import PSRunManager
from insar_monitor.processing.errors import PSRunError
try:
    PSRunManager(Path(sys.argv[1]))
except PSRunError as error:
    print(error.code)
    sys.exit(0 if error.code == "PS_MANAGER_OWNED" else 2)
else:
    sys.exit(3)
"""
        environment = dict(os.environ)
        source = str(Path(__file__).resolve().parents[1] / "src")
        environment["PYTHONPATH"] = os.pathsep.join(filter(None, (source, environment.get("PYTHONPATH"))))
        result = subprocess.run([sys.executable, "-c", child_code, str(directory)], env=environment,
                                capture_output=True, text=True, timeout=30)
        assert result.returncode == 0 and "PS_MANAGER_OWNED" in result.stdout, result.stdout + result.stderr
        with manager._connect() as db:
            db.execute("INSERT INTO runs(run_id,created_at,updated_at,status,request_json) VALUES(?,?,?,?,?)",
                       ("active-host-run", "2026-12-02", "2026-12-02", "RUNNING", "{}"))
        second = subprocess.run([sys.executable, "-c", child_code, str(directory)], env=environment,
                                capture_output=True, text=True, timeout=30)
        assert second.returncode == 0 and "PS_MANAGER_OWNED" in second.stdout
        with manager._connect() as db:
            assert db.execute("SELECT status FROM runs WHERE run_id='active-host-run'").fetchone()[0] == "RUNNING"
    finally:
        manager.shutdown()

    failing_directory = tmp_path / "failed-constructor"
    original_initialize = PSRunManager._initialize
    def fail_initialize(self):
        raise RuntimeError("injected startup failure")
    monkeypatch.setattr(PSRunManager, "_initialize", fail_initialize)
    with pytest.raises(RuntimeError, match="injected startup failure"):
        PSRunManager(failing_directory)
    monkeypatch.setattr(PSRunManager, "_initialize", original_initialize)
    recovered = PSRunManager(failing_directory)
    recovered.shutdown()


def test_ps_worker_resume_uses_immutable_attempt_logs_and_preserves_input(tmp_path, monkeypatch):
    from psinsar.io import write_stack
    from psinsar.synthetic import demo_config, make_stack

    data_directory = tmp_path / "application-data"
    monkeypatch.setenv("INSAR_DATA_DIR", str(data_directory))
    monkeypatch.delenv("INSAR_PSINSAR_WORKER", raising=False)
    stack, _truth = make_stack(side=52, epochs=72)
    stack_path = write_stack(tmp_path / "resume-stack.h5", stack)
    original_input_hash = __import__("hashlib").sha256(stack_path.read_bytes()).hexdigest()
    with TestClient(app) as client:
        response = client.post("/v1/processing/runs", json={
            "stack_path": str(stack_path), "tiled": False,
            "config": asdict(demo_config()), "timeout_seconds": 240})
        assert response.status_code == 202, response.text
        run_id = response.json()["run_id"]
        output = data_directory / "ps_runs" / run_id / "products"
        deadline = time.monotonic() + 180
        checkpoint_seen = False
        while time.monotonic() < deadline:
            current = client.get(f"/v1/processing/runs/{run_id}").json()
            checkpoint_seen = (output / "run_state.json").is_file()
            if checkpoint_seen and current["status"] == "RUNNING":
                break
            if current["status"] in {"COMPLETED", "FAILED", "CANCELLED", "INTERRUPTED"}:
                pytest.fail(f"PS run terminated before a checkpoint could be cancelled: {current}")
            time.sleep(.01)
        assert checkpoint_seen and current["status"] == "RUNNING"
        cancelled = client.post(f"/v1/processing/runs/{run_id}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            current = client.get(f"/v1/processing/runs/{run_id}").json()
            if current["status"] in {"CANCELLED", "FAILED", "COMPLETED", "INTERRUPTED"}:
                break
            time.sleep(.05)
        assert current["status"] == "CANCELLED", current
        first = current["attempts"][-1]
        assert first["attempt_number"] == 1 and first["log_sha256"]
        first_log = client.get(f"/v1/processing/runs/{run_id}/logs", params={"attempt_id": first["attempt_id"]})
        assert first_log.status_code == 200 and '"event": "cancelled"' in first_log.text
        immutable_bytes = first_log.content

        resumed = client.post(f"/v1/processing/runs/{run_id}/resume")
        assert resumed.status_code == 202, resumed.text
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            current = client.get(f"/v1/processing/runs/{run_id}").json()
            if current["status"] in {"COMPLETED", "FAILED", "CANCELLED", "INTERRUPTED"}:
                break
            time.sleep(.05)
        assert current["status"] == "COMPLETED", current
        assert [item["attempt_number"] for item in current["attempts"]] == [1, 2]
        first_after = next(item for item in current["attempts"] if item["attempt_id"] == first["attempt_id"])
        second = current["attempts"][-1]
        assert first_after["log_sha256"] == first["log_sha256"]
        assert second["status"] == "COMPLETED" and second["attempt_id"] != first["attempt_id"]
        first_after_log = client.get(f"/v1/processing/runs/{run_id}/logs", params={"attempt_id": first["attempt_id"]})
        second_log = client.get(f"/v1/processing/runs/{run_id}/logs", params={"attempt_id": second["attempt_id"]})
        assert first_after_log.content == immutable_bytes
        assert second_log.status_code == 200 and '"event": "completed"' in second_log.text
    assert __import__("hashlib").sha256(stack_path.read_bytes()).hexdigest() == original_input_hash
