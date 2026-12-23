import io
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from insar_monitor import asf_cart
from insar_monitor.desktop import create_desktop_app
from insar_monitor.ingestion import select_burst
from m02_helpers import PARENT, GRANULE, scene, rehash


def feature(burst=True):
    s=scene()
    p={"sceneName":GRANULE if burst else PARENT, "fileID":GRANULE if burst else PARENT,
       "processingLevel":"BURST" if burst else "SLC", "beamMode":"IW", "beamModeType":"IW",
       "polarization":"VV" if burst else "VV+VH", "startTime":"2020-01-01T01:01:01Z",
       "platform":"Sentinel-1A", "flightDirection":"DESCENDING", "pathNumber":45, "orbit":30000,
       "bytes":192, "url":s.url if burst else asf_cart.safe_url(PARENT),
       "burst":{"fullBurstID":"045_123456_IW2","subswath":"IW2","burstIndex":2,"samplesPerBurst":8} if burst else {}}
    return {"properties":p,"geometry":s.footprint}


class Source:
    def __init__(self):
        self.calls=[]
    def lookup(self, params, *, deadline):
        ids=params["granule_list"].split(",")
        self.calls.append(ids)
        return [feature(i==GRANULE) for i in ids]


def test_resolve_deduplicates_and_selects_standalone():
    source=Source()
    items=asf_cart.resolve_cart([{"kind":"BURST","id":GRANULE},
        {"kind":"PARENT_SAFE","id":GRANULE},{"kind":"SAFE","id":PARENT}], source=source)
    assert [(x["kind"],x["id"]) for x in items]==[("BURST",GRANULE),("SAFE",PARENT)]
    selected,url=select_burst(items[0]["plan"],0,0,0)
    assert selected.granule_id==GRANULE and url.endswith("/2.zip")
    with pytest.raises(ValueError):
        select_burst(items[0]["plan"],0,0,1)
    items[0]["plan"]["provider"]="OTHER"
    with pytest.raises(ValueError):
        select_burst(items[0]["plan"],0,0,0)
    assert source.calls==[[GRANULE],[PARENT]]


def test_cart_rejects_bad_and_incomplete_catalogue():
    with pytest.raises(ValueError):
        asf_cart.resolve_cart([{"kind":"SAFE","id":"https://example.com"}],source=Source())
    with pytest.raises(ValueError):
        asf_cart.resolve_cart([{"kind":"BURST","id":GRANULE}]*2,source=Source())
    class Empty:
        def lookup(self,*a,**kw): return []
    with pytest.raises(asf_cart.CatalogueProtocolError):
        asf_cart.resolve_cart([{"kind":"SAFE","id":PARENT}],source=Empty())


def test_safe_zip_download_and_cache(tmp_path,monkeypatch):
    data=io.BytesIO()
    with zipfile.ZipFile(data,"w") as z:
        root=PARENT+".SAFE/"
        for name in ("manifest.safe","annotation/test.xml","measurement/test.tiff"):
            z.writestr(root+name,b"test")
    payload=data.getvalue()
    client=httpx.Client(transport=httpx.MockTransport(lambda request:
        httpx.Response(200,headers={"content-type":"application/zip","content-length":str(len(payload))},
                       stream=httpx.ByteStream(payload))))
    settings=asf_cart.SafeArchiveSettings(cache_dir=tmp_path/"cache",reserve_free_bytes=0,max_archive_bytes=1024**2,max_transfer_bytes=2*1024**2)
    downloader=asf_cart.SafeArchiveDownloader(settings,client=client)
    monkeypatch.setattr(downloader,"authenticate",lambda:None)
    try:
        receipt=downloader.fetch(asf_cart.safe_url(PARENT),PARENT+".zip")
        assert receipt["bytes"]==len(payload) and Path(receipt["path"]).is_file()
        assert downloader.fetch(asf_cart.safe_url(PARENT),PARENT+".zip")["cache_hit"]
        bad=tmp_path/"bad.zip"
        with zipfile.ZipFile(bad,"w") as z: z.writestr("../bad",b"bad")
        with pytest.raises(asf_cart.IntegrityError): downloader._verify_payload(bad)
    finally:
        downloader.close()
        client.close()


def test_cart_token_expires_and_is_single_use():
    store=asf_cart.CartStore()
    token=store.put([1])
    assert store.take(token)==[1]
    with pytest.raises(ValueError): store.take(token)
    token=store.put([2])
    store._items[token]=(time.monotonic()-1,[2])
    with pytest.raises(ValueError): store.take(token)


def test_api_requires_confirmation_and_queues_only_prepared(tmp_path,monkeypatch):
    items=asf_cart.resolve_cart([{"kind":"BURST","id":GRANULE},{"kind":"SAFE","id":PARENT}],source=Source())
    monkeypatch.setattr(asf_cart,"resolve_cart",lambda entries:items)
    import insar_monitor.ingestion as ingestion
    import insar_monitor.safe_validation as validation
    import insar_monitor.transfer as transfer
    monkeypatch.setattr(ingestion,"preflight_burst",lambda *a:{})
    monkeypatch.setattr(validation,"require_io_dependencies",lambda:None)
    monkeypatch.setattr(transfer,"check_disk",lambda *a:{"passed":True})
    app=create_desktop_app(tmp_path/"app",bootstrap_token="test-token-01234567890123456789",origin="http://127.0.0.1:8765")
    with TestClient(app,base_url="http://127.0.0.1:8765",client=("127.0.0.1",50000)) as client:
        client.get("/bootstrap?token=test-token-01234567890123456789",follow_redirects=False)
        headers={"X-Insar-Request":"1","Origin":"http://127.0.0.1:8765"}
        monkeypatch.setattr(app.state.queue,"submit_asf_burst",lambda *a,**kw:{"id":"burst-job"})
        monkeypatch.setattr(app.state.queue,"submit_asf_safe",lambda *a,**kw:{"id":"safe-job"})
        response=client.post("/api/asf-cart/prepare",json={"entries":[{"kind":"BURST","id":GRANULE}]},headers=headers)
        assert response.status_code==200,response.text
        token=response.json()["token"]
        assert not response.json()["network_download_started"]
        assert client.post("/api/asf-cart/submit",json={"token":token},headers=headers).status_code==400
        response=client.post("/api/asf-cart/submit",json={"token":token,"confirm_download":True},headers=headers)
        assert response.status_code==201,response.text
        assert len(response.json()["queued"])==2
        assert client.post("/api/asf-cart/submit",json={"token":token,"confirm_download":True},headers=headers).status_code==400





def test_safe_queue_uses_bounded_size_and_earthdata(tmp_path,monkeypatch):
    from insar_monitor.desktop_jobs import LocalJobQueue, _worker_environment, read_json
    q=LocalJobQueue(tmp_path/"jobs")
    q.root.mkdir()
    monkeypatch.setattr(q,"_require_running",lambda:None)
    record=q.submit_asf_safe(PARENT,192)
    request=read_json(q.root/record["id"]/"request.json")
    assert request["settings"]["max_archive_bytes"]==asf_cart.safe_archive_bound(192)
    assert request["source_url"]==asf_cart.safe_url(PARENT)
    env=_worker_environment({"kind":"asf_safe"},credential_provider=lambda:"test-secret",base_environment={})
    assert env["EARTHDATA_TOKEN"]=="test-secret"
    unrelated=_worker_environment({"kind":"ps"},credential_provider=lambda:"test-secret",
                                  base_environment={"EARTHDATA_TOKEN":"test-secret"})
    assert "EARTHDATA_TOKEN" not in unrelated
