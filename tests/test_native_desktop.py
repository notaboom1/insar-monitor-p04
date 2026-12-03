"""Real local HTTP/process boundary tests; analytic scenes exist only in tests."""
from dataclasses import asdict
import hashlib
import insar_monitor.desktop_jobs as desktop_jobs_module
import importlib.metadata
import io
import json
from pathlib import Path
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


def finish(queue, job_id, timeout=30):
    deadline = time.monotonic()+timeout
    while time.monotonic()<deadline:
        record = queue.get(job_id)
        if record["state"] in ("COMPLETED","FAILED","CANCELLED","INTERRUPTED"):
            return record
        time.sleep(.05)
    pytest.fail("Local child worker did not finish before test deadline")


def client_for(tmp_path):
    app = create_desktop_app(tmp_path / "desktop",bootstrap_token=TOKEN,origin=ORIGIN)
    return TestClient(app,base_url=ORIGIN,client=("127.0.0.1",55000))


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
        response=client.post("/api/jobs",json={"specification":spec,"label":"Тестова ділянка"},headers=headers)
        assert response.status_code==201,response.text
        job_id=response.json()["id"]
        record=finish(client.app.state.queue,job_id)
        assert record["state"]=="COMPLETED",record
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
