from pathlib import Path
from xml.etree.ElementTree import fromstring, tostring

import pytest

from insar_monitor.stack_footprints import local_safe_inventory


def make_safe(root, name, date):
    safe=root/(name+'.SAFE')
    annotation=safe/'annotation';annotation.mkdir(parents=True)
    points=''.join(f'<geolocationGridPoint><line>{y}</line><pixel>{x}</pixel>'
                   f'<longitude>{30+x/10}</longitude><latitude>{50+y/10}</latitude>'
                   '</geolocationGridPoint>' for y in (0,4,9) for x in (0,10))
    xml=f"""<product><adsHeader><swath>IW2</swath><polarisation>VV</polarisation>
        <productType>SLC</productType><mode>IW</mode><missionId>S1A</missionId>
        <startTime>{date}T12:00:00Z</startTime></adsHeader>
        <swathTiming><linesPerBurst>5</linesPerBurst><burstList><burst/><burst/></burstList></swathTiming>
        <geolocationGrid><geolocationGridPointList count="6">{points}</geolocationGridPointList></geolocationGrid>
        </product>"""
    (annotation/'image.xml').write_bytes(tostring(fromstring(xml)))
    return safe


def test_local_inventory_and_reference(tmp_path):
    first=make_safe(tmp_path,'first','2020-01-01')
    second=make_safe(tmp_path,'second','2020-02-01')
    paths=[str(second),str(first)]
    assert local_safe_inventory(paths,'IW2','VV')['dates']==['20200101','20200201']
    result=local_safe_inventory(paths,'IW2','VV','20200201')
    assert [b['index'] for b in result['bursts']]==[0,1]
    with pytest.raises(ValueError):local_safe_inventory(paths,'IW2','VV','20200301')
    with pytest.raises(ValueError):local_safe_inventory([str(first),str(first)],'IW2','VV')
    with pytest.raises(ValueError):local_safe_inventory([str(first),'//server/share.SAFE'],'IW2','VV')


def test_authenticated_local_footprint_route(tmp_path):
    from fastapi.testclient import TestClient
    from insar_monitor.desktop import create_desktop_app
    first=make_safe(tmp_path,'first','2020-01-01')
    second=make_safe(tmp_path,'second','2020-02-01')
    origin='http://127.0.0.1:8765'
    token='sarvex-test-bootstrap-token-123456789'
    app=create_desktop_app(tmp_path/'app-data',bootstrap_token=token,origin=origin)
    with TestClient(app,base_url=origin,client=('127.0.0.1',55123)) as client:
        assert client.get('/bootstrap',params={'token':token}).status_code==200
        body={'paths':[str(first),str(second)],'swath':'IW2','polarization':'VV','date':'20200201'}
        assert client.post('/api/local-safe/footprints',json=body).status_code==403
        response=client.post('/api/local-safe/footprints',json=body,headers={'Origin':origin,'X-Insar-Request':'1'})
        assert response.status_code==200,response.text
        assert len(response.json()['bursts'])==2
        body['paths']=[str(first),'//server/share.SAFE']
        assert client.post('/api/local-safe/footprints',json=body,headers={'Origin':origin,'X-Insar-Request':'1'}).status_code==400
