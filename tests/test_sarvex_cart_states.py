import io
import os
from pathlib import Path

import pytest
from insar_monitor import desktop_jobs as jobs
from insar_monitor.path_safety import windows_extended_path
from insar_monitor.safe_validation import extract_and_validate, validate_safe
from m02_helpers import safe_zip, scene
from test_safe_validation_m02 import cfg


def test_retry_archives_old_handshake_before_launch(tmp_path, monkeypatch):
    q=jobs.LocalJobQueue(tmp_path)
    jid="d"*32
    d=tmp_path/jid;d.mkdir()
    jobs.atomic_json(d/"request.json",{"kind":"test"})
    record={"id":jid,"kind":"test","state":"QUEUED","created_utc":"now","attempt":1,
            "request_sha256":jobs.sha256_file(d/"request.json"),"resume_requested":True}
    jobs.atomic_json(d/"job.json",record)
    jobs.atomic_json(d/"worker.json",{"launch_token":"old"})
    jobs.atomic_json(d/"error.json",{"message":"old failure"})
    class Process:
        pid=123
        stdin=io.BytesIO()
        def poll(self):return None
    process=Process()
    monkeypatch.setattr(jobs,"worker_lease_busy",lambda path:False)
    monkeypatch.setattr(jobs,"_worker_environment",lambda *a,**kw:{})
    monkeypatch.setattr(jobs.subprocess,"Popen",lambda *a,**kw:process)
    q._launch(record)
    assert not (d/"worker.json").exists() and not (d/"error.json").exists()
    assert (d/"attempts"/"0002"/"previous-worker.json").exists()
    token=q._record(jid)["launch_token"]
    jobs.atomic_json(d/"worker.json",{"launch_token":token,"pid":123})
    monkeypatch.setattr(jobs,"worker_lease_busy",lambda path:True)
    monkeypatch.setattr(jobs,"_worker_matches_launched_process",lambda *a:True)
    q._poll()
    assert process.stdin.getvalue()==(token+"\n").encode()
    q._release_active()


@pytest.mark.skipif(os.name!="nt",reason="Windows extended path contract")
def test_extract_and_validate_beyond_max_path(tmp_path):
    archive=tmp_path/"sample.zip";archive.write_bytes(safe_zip())
    output=tmp_path/("a"*90)/("b"*90)/("c"*90)/"out"
    assert len(str(output))>260
    report=extract_and_validate(archive,output,scene(),cfg())
    root=Path(report["safe_path"])
    assert root.is_dir()
    assert validate_safe(root,scene(),settings=cfg())["status"]=="SINGLE_BURST_SAFE_STRUCTURALLY_VALIDATED"
    assert str(windows_extended_path(output)).startswith("\\\\?\\")
