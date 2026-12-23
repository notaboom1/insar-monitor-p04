from types import SimpleNamespace

from insar_monitor import desktop_jobs as jobs
from insar_monitor.asf_cart import MAX_CART


def test_three_transfers_fifo_and_processing_exclusive(tmp_path, monkeypatch):
    q=jobs.LocalJobQueue(tmp_path)
    records=[{"id":str(i),"kind":"asf_burst","state":"QUEUED"} for i in range(4)]
    records += [{"id":"native","kind":"native","state":"QUEUED"},
                {"id":"later","kind":"asf_safe","state":"QUEUED"}]
    by_id={r["id"]:r for r in records}
    monkeypatch.setattr(q,"_queued_records",lambda:records)
    for slot in q._slots():
        monkeypatch.setattr(slot,"_record",lambda ident:by_id[ident])
        def launch(record,slot=slot):
            record["state"]="RUNNING"
            slot._process=SimpleNamespace(stdin=None)
            slot._active_id=record["id"]
        monkeypatch.setattr(slot,"_launch",launch)
    q._schedule()
    assert [s._active_id for s in q._slots()]==["0","1","2"]
    q._slots()[1]._release_active();by_id["1"]["state"]="COMPLETED"
    q._schedule()
    assert [s._active_id for s in q._slots()]==["0","3","2"]
    for slot in q._slots():
        by_id[slot._active_id]["state"]="COMPLETED";slot._release_active()
    q._schedule()
    assert q._active_id=="native" and all(s._active_id is None for s in q._download_lanes)
    q._schedule()
    assert by_id["later"]["state"]=="QUEUED"


def test_pause_routes_to_own_lane(tmp_path,monkeypatch):
    q=jobs.LocalJobQueue(tmp_path)
    jid="e"*32;d=tmp_path/jid;d.mkdir()
    jobs.atomic_json(d/"job.json",{"id":jid,"kind":"asf_safe","state":"RUNNING","created_utc":"now"})
    lane=q._download_lanes[0];lane._active_id=jid;lane._process=SimpleNamespace(stdin=None)
    monkeypatch.setattr(q,"get",lambda ident:q._record(ident))
    result=q.pause_asf(jid)
    assert result["state"]=="CANCELLING" and result["pause_requested"]
    assert lane._cancel_since is not None and q._cancel_since is None
    assert (d/"cancel.request").exists()


def test_cart_limit_is_200():
    assert MAX_CART==200

def test_resume_while_pause_is_finishing(tmp_path, monkeypatch):
    q=jobs.LocalJobQueue(tmp_path)
    jid="a"*32
    directory=tmp_path/jid
    directory.mkdir()
    jobs.atomic_json(directory/"job.json", {"id":jid,"kind":"asf_burst","state":"CANCELLING",
        "pause_requested":True,"created_utc":"now"})
    monkeypatch.setattr(q,"_require_running",lambda:None)
    monkeypatch.setattr(q,"get",lambda ident:q._record(ident))
    assert q.resume(jid)["resume_after_pause"] is True


def test_finished_pause_requeues_without_stopping_other_slots(tmp_path, monkeypatch):
    q=jobs.LocalJobQueue(tmp_path)
    jid="b"*32
    directory=tmp_path/jid
    directory.mkdir()
    jobs.atomic_json(directory/"job.json", {"id":jid,"kind":"asf_safe","state":"CANCELLING",
        "pause_requested":True,"resume_after_pause":True,"created_utc":"now"})
    (directory/"cancel.request").touch()
    lane=q._download_lanes[0]
    lane._active_id=jid
    lane._process=SimpleNamespace(stdin=None,poll=lambda:130)
    resumed=[]
    monkeypatch.setattr(q,"resume",lambda ident:resumed.append(ident))
    lane._poll_active()
    assert resumed==[jid]
    assert q._record(jid)["state"]=="CANCELLED"
    assert lane._process is None


def test_queued_asf_status_does_not_read_large_request(tmp_path, monkeypatch):
    q=jobs.LocalJobQueue(tmp_path)
    jid="c"*32
    directory=tmp_path/jid
    directory.mkdir()
    jobs.atomic_json(directory/"job.json", {"id":jid,"kind":"asf_burst","state":"QUEUED","created_utc":"now"})
    def unexpected(_):
        raise AssertionError("Queued ASF status should use its fixed workflow")
    monkeypatch.setattr(q,"request",unexpected)
    assert q.get(jid)["progress"]["workflow"]["steps"]
