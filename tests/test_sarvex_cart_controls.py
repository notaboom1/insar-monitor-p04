import time
from pathlib import Path

import httpx
import pytest

from insar_monitor.desktop_jobs import LocalJobQueue, atomic_json, sha256_file
from insar_monitor.transfer import BurstDownloader, Credentials
from test_transfer_m02 import settings, client_for, response, URL, GRANULE, safe_zip


def test_pause_and_resume_queued_asf_job(tmp_path, monkeypatch):
    q=LocalJobQueue(tmp_path)
    jid="a"*32
    d=tmp_path/jid
    d.mkdir()
    atomic_json(d/"request.json", {"kind":"asf_safe"})
    atomic_json(d/"job.json", {"id":jid,"kind":"asf_safe","state":"QUEUED","created_utc":"now",
        "request_sha256":sha256_file(d/"request.json"),"attempt":0})
    monkeypatch.setattr(q,"get",lambda ident:q._record(ident))
    monkeypatch.setattr(q,"_require_running",lambda:None)
    paused=q.pause_asf(jid)
    assert paused["state"]=="CANCELLED" and paused["pause_requested"]
    assert (d/"cancel.request").exists()
    resumed=q.resume(jid)
    assert resumed["state"]=="QUEUED" and "pause_requested" not in resumed
    assert not (d/"cancel.request").exists()


def test_open_folder_is_scoped_to_asf_job(tmp_path,monkeypatch):
    q=LocalJobQueue(tmp_path)
    jid="b"*32
    d=tmp_path/jid
    d.mkdir()
    rec={"id":jid,"kind":"asf_burst","state":"COMPLETED","created_utc":"now"}
    atomic_json(d/"job.json",rec)
    opened=[]
    monkeypatch.setattr("insar_monitor.desktop_jobs._open_local_folder",lambda p:opened.append(str(p)))
    result=q.open_asf_output(jid)
    assert opened==[str(d/"output")] and result["path"]==opened[0]
    rec["kind"]="ps_dem";atomic_json(d/"job.json",rec)
    with pytest.raises(ValueError):q.open_asf_output(jid)
    with pytest.raises(ValueError):q.pause_asf(jid)


def test_cancelled_transfer_keeps_verified_checkpoint_and_resumes(tmp_path):
    data=safe_zip()
    stopped=[False]
    class Stream(httpx.SyncByteStream):
        def __iter__(self):
            yield data[:1024]
            yield data[1024:]
    def progress(done,total):
        if done>=1024:stopped[0]=True
    client=client_for(lambda r:response(headers={"content-type":"application/zip",
        "content-length":str(len(data)),"etag":'"v1"'},stream=Stream()))
    d=BurstDownloader(settings(tmp_path),client=client,credentials=Credentials(token="TEST_ONLY"),progress=progress,cancelled=lambda:stopped[0])
    try:
        with pytest.raises(InterruptedError):d.fetch(URL,GRANULE+".zip")
    finally:d.close();client.close()
    def resume(r):
        assert r.headers["range"]=="bytes=1024-" and r.headers["if-range"]=='"v1"'
        return response(206,data[1024:],{"content-type":"application/zip","etag":'"v1"',
            "content-length":str(len(data)-1024),"content-range":f"bytes 1024-{len(data)-1}/{len(data)}"})
    client=client_for(resume)
    d=BurstDownloader(settings(tmp_path),client=client,credentials=Credentials(token="TEST_ONLY"))
    try:
        result=d.fetch(URL,GRANULE+".zip")
        assert result["resumed_from_bytes"]==1024
        assert Path(result["path"]).read_bytes()==data
    finally:d.close();client.close()


import hashlib
from insar_monitor.asf_cart import safe_url
from m02_helpers import PARENT

def test_active_safe_opens_its_own_cache(tmp_path,monkeypatch):
    q=LocalJobQueue(tmp_path/"jobs")
    jid="c"*32
    directory=q.root/jid
    directory.mkdir(parents=True)
    atomic_json(directory/"request.json",{"parent_slc_id":PARENT})
    atomic_json(directory/"job.json",{"id":jid,"kind":"asf_safe","state":"RUNNING","created_utc":"now",
        "request_sha256":sha256_file(directory/"request.json")})
    key=hashlib.sha256((safe_url(PARENT)+"\0"+PARENT+".zip").encode()).hexdigest()
    entry=tmp_path/"asf-safe-cache"/key
    entry.mkdir(parents=True)
    opened=[]
    monkeypatch.setattr("insar_monitor.desktop_jobs._open_local_folder",lambda p:opened.append(str(p)))
    assert q.open_asf_output(jid)=={"path":str(entry),"location":"cache"}
    assert opened==[str(entry)]
