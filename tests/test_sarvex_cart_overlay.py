import io
import zipfile

import httpx

from insar_monitor.asf_cart import SafeArchiveDownloader, SafeArchiveSettings, resolve_cart, safe_url
from test_sarvex_asf_cart import Source
from m02_helpers import PARENT, GRANULE


def test_resolved_cart_exposes_direction_and_source_mapping():
    items=resolve_cart([{"kind":"BURST","id":GRANULE},{"kind":"PARENT_SAFE","id":GRANULE},
                        {"kind":"SAFE","id":PARENT}],source=Source())
    assert items[0]["direction"]=="DESCENDING"
    assert items[0]["sources"]==[{"kind":"BURST","id":GRANULE}]
    assert items[1]["direction"]=="DESCENDING"
    assert items[1]["sources"]==[{"kind":"SAFE","id":PARENT},{"kind":"PARENT_SAFE","id":GRANULE}]


def test_transfer_reports_received_bytes(tmp_path,monkeypatch):
    data=io.BytesIO()
    with zipfile.ZipFile(data,"w") as z:
        for name in ("manifest.safe","annotation/a.xml","measurement/a.tiff"):
            z.writestr(PARENT+".SAFE/"+name,b"test")
    payload=data.getvalue()
    events=[]
    client=httpx.Client(transport=httpx.MockTransport(lambda request:
        httpx.Response(200,headers={"content-type":"application/zip","content-length":str(len(payload))},
                       stream=httpx.ByteStream(payload))))
    settings=SafeArchiveSettings(cache_dir=tmp_path/"cache",reserve_free_bytes=0,
                                 max_archive_bytes=1024**2,max_transfer_bytes=2*1024**2)
    downloader=SafeArchiveDownloader(settings,client=client,progress=lambda n,total:events.append((n,total)))
    monkeypatch.setattr(downloader,"authenticate",lambda:None)
    try:
        downloader.fetch(safe_url(PARENT),PARENT+".zip")
        assert events[0]==(0,len(payload))
        assert events[-1]==(len(payload),len(payload))
        events.clear()
        downloader.fetch(safe_url(PARENT),PARENT+".zip")
        assert events==[(len(payload),len(payload))]
    finally:
        downloader.close()
        client.close()
