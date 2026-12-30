import threading
import time

import pytest

from insar_monitor.desktop_aoi_submissions import AoiSubmissions
from insar_monitor.desktop_jobs import LocalJobQueue, worker_lease_busy
from test_native_desktop import specification, wait_for


def test_remove_queued_run_retains_files_and_cannot_resume(tmp_path):
    root = tmp_path / "queue"
    with LocalJobQueue(root, poll_seconds=.02) as queue:
        with queue._mutex:
            job = queue.submit(specification(tmp_path))
            removed = queue.remove(job["id"])
        assert removed["state"] == "CANCELLED"
        assert not removed["resume_available"]
        assert queue.list() == []
        assert (root / job["id"] / "request.json").is_file()
        with pytest.raises(ValueError, match="Видалений"):
            queue.resume(job["id"])
    with LocalJobQueue(root) as restarted:
        assert restarted.list() == []
        assert restarted.get(job["id"])["state"] == "CANCELLED"


def test_remove_running_run_waits_for_worker_and_keeps_files(tmp_path):
    root = tmp_path / "queue"
    with LocalJobQueue(root, poll_seconds=.02, cancellation_grace_seconds=1) as queue:
        job = queue.submit(specification(tmp_path, width=12000))
        key = job["id"]
        wait_for(lambda: queue.get(key).get("progress", {}).get("stage") == "INVERTING")
        assert worker_lease_busy(root / key)
        assert queue.remove(key)["state"] == "CANCELLING"
        wait_for(lambda: not queue.list())
        assert queue.get(key)["state"] == "CANCELLED"
        assert not worker_lease_busy(root / key)
        assert (root / key / "request.json").is_file()


def test_cancel_admission_prevents_later_submission_and_cleans_partial(tmp_path):
    entered, release = threading.Event(), threading.Event()
    cleaned, submitted = [], []
    service = AoiSubmissions(tmp_path, lambda key: False, cleaned.append)

    def submit(body, *, batch, cancelled, progress):
        entered.set()
        assert release.wait(5)
        progress("preflight")
        if not cancelled():
            submitted.append(batch)

    key = "a" * 32
    try:
        service.begin(key, {}, submit)
        assert entered.wait(5)
        assert service.cancel(key)["state"] == "CANCELLING"
        release.set()
        end = time.monotonic() + 5
        while time.monotonic() < end and service.status(key)["state"] != "CANCELLED":
            time.sleep(.02)
        assert service.status(key)["state"] == "CANCELLED"
        assert cleaned == [key] and not submitted
        assert service.cancel(key)["state"] == "CANCELLED"
    finally:
        release.set()
        service.close()


def test_remove_aoi_batch_from_history_preserves_requests(tmp_path, monkeypatch):
    from test_native_desktop import authenticate, client_for
    from test_multi_iw import inputs

    body = inputs(tmp_path)
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        queue = client.app.state.queue
        monkeypatch.setattr(queue, "_schedule", lambda: None)
        response = client.post("/api/processing/iw-runs", json=body, headers=headers)
        assert response.status_code == 201, response.text
        batch = response.json()
        ids = [child["id"] for child in batch["children"].values()]
        assert ids
        response = client.post("/api/processing/iw-runs/" + batch["id"] + "/remove", headers=headers)
        assert response.status_code == 200, response.text
        assert all(queue.get(key)["state"] == "CANCELLED" for key in ids)
        assert all((queue.root / key / "request.json").is_file() for key in ids)
        assert not any(run["id"] == batch["id"] for run in
                       client.get("/api/processing/iw-runs", headers=headers).json()["runs"])


def test_interrupt_aoi_admission_via_desktop_api(tmp_path, monkeypatch):
    from test_native_desktop import authenticate, client_for
    from test_multi_iw import inputs
    import insar_monitor.desktop_multi_iw as multi

    body = inputs(tmp_path)
    entered, release = threading.Event(), threading.Event()
    original = multi.plan_area

    def slow_plan(area):
        entered.set()
        assert release.wait(10)
        return original(area)

    monkeypatch.setattr(multi, "plan_area", slow_plan)
    key = "d" * 32
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        url = "/api/processing/iw-submissions/" + key
        try:
            assert client.post(url, json=body, headers=headers).status_code == 202
            assert entered.wait(5)
            assert client.post(url + "/cancel", json={}, headers=headers).status_code == 200
        finally:
            release.set()
        end = time.monotonic() + 15
        while time.monotonic() < end:
            state = client.get(url, headers=headers).json()
            if state["state"] == "CANCELLED":
                break
            time.sleep(.05)
        assert state["state"] == "CANCELLED", state
        assert client.app.state.queue.list() == []
