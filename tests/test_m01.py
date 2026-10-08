"""Deterministic metadata tests. Synthetic edge cases are confined to tests.

The separate fixture tests load real historical ASF records with provenance;
these are recorded-data integration tests, not a successful live network test.
"""
import copy
import hashlib
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from shapely.geometry import box, mapping, shape

from insar_monitor.aoi import parse_aoi, coverage_fraction, provider_search_polygon
from insar_monitor.catalogue import AsfCatalogue, normalise_product
from insar_monitor.config import Settings, StackPolicy, load_settings
from insar_monitor.http_source import AsfHttpSource, CatalogueUnavailable, CatalogueProtocolError
from insar_monitor.models import Scene, SearchRequest, DiscoveryResult
from insar_monitor.provenance import verify_run
from insar_monitor.replay import replay_run
from insar_monitor.stacks import rank_slc_stacks
from insar_monitor.subset import prepare_subset
from conftest import AOI, FakeSDK, sdk_product

FIXTURES=Path(__file__).parent/'fixtures/asf'


def feature(**kwargs):
    p=sdk_product(**kwargs)
    p.properties['url']='https://datapool.asf.alaska.edu/SLC/test-only.zip'
    return {'type':'Feature','properties':p.properties,'geometry':p.geometry}


def fc(features):
    return {'type':'FeatureCollection','features':features}


def provider_with_handler(handler,tmp_path,**settings):
    cfg=Settings(data_dir=tmp_path, retries=0,retry_backoff_s=0,**settings)
    client=httpx.Client(transport=httpx.MockTransport(handler))
    return AsfCatalogue(settings=cfg,http_source=AsfHttpSource(cfg,client),persist=True),client


def slcs(request_model,*,direction='ASCENDING',track=64,days=(4,16,28),partial=False):
    result=[]
    for i,day in enumerate(days):
        p=sdk_product(ident=f'TEST-{direction}-{track}-{day}',time=f'2020-01-{day:02d}T00:00:00Z',direction=direction,track=track)
        p.properties.update(orbit=1000+i,url='https://datapool.asf.alaska.edu/test-only.zip')
        if partial: p.geometry=mapping(box(10,45,10.005,45.01))
        result.append(normalise_product(p,'VV'))
    return result


def ranking(scenes,q,**kwargs):
    return rank_slc_stacks(scenes,q,AOI,catalogue_complete=True,**kwargs)


@pytest.mark.parametrize('direction,expected',[('BOTH',['ASCENDING','DESCENDING']),('ASCENDING',['ASCENDING']),('DESCENDING',['DESCENDING'])])
def test_date_only_inclusive_end_and_direction(direction,expected):
    q=SearchRequest(aoi=AOI,start='2020-01-01',end='2020-01-01',orbit_direction=direction)
    assert q.start==datetime(2020,1,1,tzinfo=timezone.utc)
    assert q.end==datetime(2020,1,2,tzinfo=timezone.utc)
    assert q.directions==expected


@pytest.mark.parametrize('patch',[{'end':'2019-12-31'}, {'start':'2020-01-01T00:00:00'}, {'orbit_direction':'SIDEWAYS'}, {'directions':['ASCENDING','ASCENDING']}, {'orbit_direction':'BOTH','directions':['ASCENDING']}])
def test_invalid_request_inputs(patch):
    with pytest.raises(ValueError): SearchRequest(**({'aoi':AOI,'start':'2020-01-01','end':'2020-02-01'}|patch))


def test_exact_timestamp_end_not_inclusive(request_model):
    p=sdk_product(time=request_model.end.isoformat())
    r=AsfCatalogue(FakeSDK([[p]])).search(request_model)
    assert not r.products
    assert r.rejected[0]['reason']=='OUTSIDE_DATE_INTERVAL'


def test_timezone_normalization():
    q=SearchRequest(aoi=AOI,start='2020-01-01T02:00:00+02:00',end='2020-02-01T00:00:00Z')
    assert q.start.hour==0


@pytest.mark.parametrize('geometry',[
 {'type':'Point','coordinates':[10,45]},
 {'type':'Polygon','coordinates':[[[10,45],[11,46],[11,45],[10,46],[10,45]]]},
 {'type':'Polygon','coordinates':[[[10,45,1],[10.01,45,1],[10.01,45.01,1],[10,45,1]]]},
 {'type':'FeatureCollection','features':[]},
 {**AOI,'crs':{'type':'name','properties':{'name':'EPSG:3857'}}},
 {'type':'Polygon','coordinates':[[[float('nan'),45],[10.01,45],[10.01,45.01],[10,45],[float('nan'),45]]]},
])
def test_aoi_invalid_geometry(geometry):
    with pytest.raises(ValueError): parse_aoi(geometry)


def test_multipolygon_holes_and_exact_intersection():
    target=box(10,45,10.1,45.1).difference(box(10.02,45.02,10.08,45.08))
    qgeom=mapping(target)
    assert coverage_fraction(box(10.03,45.03,10.04,45.04),parse_aoi(qgeom))==0
    assert provider_search_polygon(qgeom).geom_type=='Polygon'
    mp=mapping(box(10,45,10.01,45.01).union(box(10.02,45,10.03,45.01)))
    assert parse_aoi(mp).geom_type=='MultiPolygon'
    assert provider_search_polygon(mp).geom_type=='Polygon'


def test_touching_scene_not_coverage(request_model):
    p=sdk_product(); p.geometry=mapping(box(10.01,45,10.02,45.01))
    r=AsfCatalogue(FakeSDK([[p]])).search(request_model)
    assert not r.products and r.rejected[0]['reason']=='NO_POSITIVE_AREA_INTERSECTION'


def test_wrong_direction_and_relative_orbit_filtered(request_model):
    q=request_model.model_copy(update={'directions':['ASCENDING']})
    r=AsfCatalogue(FakeSDK([[sdk_product(direction='DESCENDING'),sdk_product(track=20)]])).search(q,relative_orbit=64)
    assert not r.products and len(r.rejected)==2


def test_missing_metadata_blocks_selection(request_model):
    p=sdk_product();p.properties.pop('flightDirection')
    result=AsfCatalogue(FakeSDK([[p]])).search(request_model)
    assert result.metadata_valid is False
    assert result.selection_status=='BLOCKED_INVALID_METADATA'


def test_stack_keys_do_not_mix_relative_orbit_or_direction(request_model):
    request_model=request_model.model_copy(update={'stack_policy':StackPolicy(min_temporal_fraction=0.3)})
    a=slcs(request_model);b=slcs(request_model,track=65);d=slcs(request_model,direction='DESCENDING')
    r=ranking(a+b+d,request_model)
    assert len(r['stacks'])==3
    assert len(r['selected_stacks'])==2
    assert all(len({p.relative_orbit for p in a+b+d if p.stack_key==s['stack_key']})==1 for s in r['stacks'])


def test_slices_are_one_acquisition_and_cover_jointly(request_model):
    scenes=slcs(request_model,partial=True)
    members=[]
    for s in scenes:
        members += [s, s.model_copy(update={'granule_id':s.granule_id+'-OTHER-SLICE','footprint':mapping(box(10.005,45,10.01,45.01))})]
    stack=ranking(members,request_model)['stacks'][0]
    assert stack['scene_count']==6 and stack['acquisition_count']==3
    assert stack['complete_acquisition_count']==3


def test_partial_coverage_not_automatically_chosen(request_model):
    r=ranking(slcs(request_model,partial=True),request_model)
    assert not r['selected_stacks']
    assert r['stacks'][0]['complete_acquisition_count']==0


def test_insufficient_time_span_is_rejected(request_model):
    r=ranking(slcs(request_model,days=(1,2,3)),request_model)
    assert 'INSUFFICIENT_TEMPORAL_SPAN' in r['stacks'][0]['rejection_reasons']


def test_large_temporal_gap_and_edges_rejected(request_model):
    scenes=slcs(request_model,days=(1,2,3))
    scenes[-1]=scenes[-1].model_copy(update={'acquired_at':datetime(2020,2,28,tzinfo=timezone.utc)})
    assert 'TEMPORAL_GAP_EXCEEDS_POLICY' in ranking(scenes,request_model)['stacks'][0]['rejection_reasons']
    q=request_model.model_copy(update={'stack_policy':StackPolicy(max_edge_gap_days=1)})
    assert 'PERIOD_EDGES_NOT_COVERED' in ranking(slcs(q),q)['stacks'][0]['rejection_reasons']


def test_mixed_platforms_share_track_but_not_acquisition_ids(request_model):
    a=slcs(request_model)
    b=[p.model_copy(update={'platform':'Sentinel-1B','granule_id':p.granule_id+'-SB'}) for p in a]
    stack=ranking(a+b,request_model)['stacks'][0]
    assert stack['acquisition_count']==6
    assert 'CROSS_PLATFORM_COMPATIBILITY_NOT_VALIDATED' in stack['warnings']


def test_ranking_preference_and_determinism(request_model):
    q=request_model.model_copy(update={'stack_policy':StackPolicy(min_temporal_fraction=0.1)})
    scenes=slcs(q,track=65,days=(1,10,20,30))+slcs(q,track=64)
    first=ranking(scenes,q)
    assert first['selected_stacks']['ASCENDING'].endswith(':065:VV')
    assert first==ranking(list(reversed(scenes)),q)


def test_configuration_precedence_and_unknown_fields(tmp_path,monkeypatch):
    f=tmp_path/'config.toml';f.write_text('[catalogue]\nretries=1\nread_timeout_s=12\n')
    monkeypatch.setenv('INSAR_RETRIES','3')
    assert load_settings(f).retries==3 and load_settings(f).read_timeout_s==12
    f.write_text('[catalogue]\nunknown_setting=true\n')
    with pytest.raises(ValueError): load_settings(f)


def test_http_requests_real_documented_contract(request_model,tmp_path):
    calls=[]
    def handle(req):
        calls.append(dict(req.url.params))
        assert str(req.url).startswith('https://api.daac.asf.alaska.edu/services/search/param?')
        return httpx.Response(200,json=fc([feature()]))
    provider,client=provider_with_handler(handle,tmp_path)
    with client: r=provider.search(request_model)
    assert calls[0]['dataset']=='SENTINEL-1' and calls[0]['processingLevel']=='SLC'
    assert 'polarization' not in calls[0] and 'flightDirection' not in calls[0]
    assert calls[0]['intersectsWith'].startswith('POLYGON')
    assert r.products[0].available_polarizations==['VV','VH']
    assert r.products[0].online is None
    assert r.products[0].availability=='CATALOGUED_DOWNLOAD_UNVERIFIED'
    assert verify_run(tmp_path/r.provenance['run_id'])['status']=='COMPLETED'
    assert replay_run(tmp_path/r.provenance['run_id'])['provenance']['result_matches']


@pytest.mark.parametrize('status',[401,403,404,500,502,503,429])
def test_http_error_is_failure_not_empty_success(request_model,tmp_path,status):
    provider,client=provider_with_handler(lambda req:httpx.Response(status),tmp_path)
    with client,pytest.raises(CatalogueUnavailable): provider.search(request_model)
    manifest=json.loads(next(tmp_path.glob('*/manifest.json')).read_text())
    assert manifest['status']=='FAILED'
    assert not list(tmp_path.glob('*/result.json'))


@pytest.mark.parametrize('payload',[{},[],{'type':'FeatureCollection','features':[{}]}, {'error':'bad query'}])
def test_bad_protocol_rejected(request_model,tmp_path,payload):
    provider,client=provider_with_handler(lambda req:httpx.Response(200,json=payload),tmp_path)
    with client,pytest.raises(CatalogueProtocolError):provider.search(request_model)


def test_retry_and_timeout_budget(request_model,tmp_path):
    calls=[]
    def handler(req):
        calls.append(req)
        if len(calls)==1: return httpx.Response(429,headers={'retry-after':'0'})
        return httpx.Response(200,json=fc([feature()]))
    cfg=Settings(data_dir=tmp_path,retries=1,retry_backoff_s=0)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        r=AsfCatalogue(settings=cfg,http_source=AsfHttpSource(cfg,client)).search(request_model)
    assert len(calls)==2 and len(r.products)==1
    assert calls[0].extensions['timeout']['connect']==cfg.connect_timeout_s


def test_transport_timeout_failure_saved(request_model,tmp_path):
    def handler(req):raise httpx.ReadTimeout('test-only',request=req)
    provider,client=provider_with_handler(handler,tmp_path)
    with client,pytest.raises(CatalogueUnavailable):provider.search(request_model)


def test_byte_limit_is_not_truncated_success(request_model,tmp_path):
    provider,client=provider_with_handler(lambda req:httpx.Response(200,content=b'x'*2048),tmp_path,max_response_bytes=1024)
    with client,pytest.raises(CatalogueProtocolError):provider.search(request_model)


def test_temporal_bisection_dedup_and_complete(request_model,tmp_path):
    all_features=[feature(ident=f'T{i}',time=f'2020-01-{i:02d}T00:00:00Z') for i in (1,10,20,30)]
    calls=[]
    def handler(req):
        params=dict(req.url.params);calls.append(params)
        lo=datetime.fromisoformat(params['start']);hi=datetime.fromisoformat(params['end'])
        matches=[f for f in all_features if lo<=datetime.fromisoformat(f['properties']['startTime'].replace('Z','+00:00'))<=hi]
        return httpx.Response(200,json=fc(matches[:int(params['maxResults'])]))
    provider,client=provider_with_handler(handler,tmp_path,page_size=2)
    with client:r=provider.search(request_model)
    assert r.catalogue_complete and len(r.products)==4 and len(calls)>1
    assert len({p.granule_id for p in r.products})==4
    assert replay_run(tmp_path/r.provenance['run_id'])['provenance']['result_matches']


def test_limit_blocks_selection(request_model,tmp_path):
    dataset=fc([feature(ident=f'T{i}') for i in range(3)])
    provider,client=provider_with_handler(lambda req:httpx.Response(200,json=dataset),tmp_path,page_size=2,max_requests=1)
    with client:r=provider.search(request_model)
    assert not r.catalogue_complete and r.selection_status=='BLOCKED_TRUNCATED'
    assert not r.selected_stacks


def test_evidence_tampering_detected(request_model,tmp_path):
    provider,client=provider_with_handler(lambda req:httpx.Response(200,json=fc([feature()])),tmp_path)
    with client:r=provider.search(request_model)
    path=tmp_path/r.provenance['run_id']
    (path/'response-0000.json').write_bytes(b'{}')
    with pytest.raises(ValueError,match='integrity'):replay_run(path)


def test_real_historical_metadata_fixture_integration():
    # No invented acquisitions. Deliberately archived data, not live API output.
    manifest=json.loads((FIXTURES/'PROVENANCE.json').read_text())
    for f in manifest['files']:
        assert hashlib.sha256((FIXTURES/f['local_file']).read_bytes()).hexdigest()==f['sha256']
    data=json.loads((FIXTURES/'slc_fairbanks_2021.json').read_text())
    q=SearchRequest.model_validate_json((Path(__file__).parent.parent/'examples/fairbanks_request.json').read_text())
    raws=[SimpleNamespace(properties=f['properties'],geometry=f['geometry']) for f in data['features']]
    result=AsfCatalogue.normalise(raws,q,mapping(parse_aoi(q.aoi)),complete=True)
    assert len(result.products)==3 and result.metadata_valid
    assert result.selected_stacks=={'ASCENDING':'S1:IW:ASCENDING:094:VV'}
    assert result.missing_directions==['DESCENDING']
    assert result.stacks[0]['complete_acquisition_count']==3
    assert result.stacks[0]['max_gap_days']==pytest.approx(12,abs=0.00002)
    assert result.products[0].acquired_at.isoformat()=='2021-01-02T03:20:31.092706+00:00'
    assert all(p.online is None for p in result.products)


def test_real_burst_metadata_normalisation():
    f=json.loads((FIXTURES/'burst_20180815.json').read_text())['features'][0]
    p=normalise_product(SimpleNamespace(properties=f['properties'],geometry=f['geometry']),'VV')
    assert p.platform=='Sentinel-1B' # production SLC and BURST case differs
    assert p.direction=='DESCENDING' and p.relative_orbit==174
    assert p.parent_slc_id=='S1B_IW_SLC__1SDV_20180815T151543_20180815T151610_012275_0169E6_6BD3'
    assert p.full_burst_id=='174_372326_IW3' and p.burst_index==5
    assert p.availability=='ON_DEMAND_AUTH_REQUIRED' and p.online is None


def subset_input(request_model,*,missing=False,wrong_parent=False,partial=False,truncated=False):
    """Synthetic controlled parent/burst association; never shipped as discovered data."""
    q=request_model.model_copy(update={'end':datetime(2020,2,1,tzinfo=timezone.utc),'directions':['ASCENDING']})
    parents=slcs(q)
    bursts=[]
    for i,s in enumerate(parents):
        p=s.model_copy(update={'granule_id':f'S1_136231_IW2_{s.acquired_at.strftime("%Y%m%dT%H%M%S")}_VV_AA00-BURST',
          'product_type':'BURST','full_burst_id':'064_136231_IW2','subswath':'IW2','parent_slc_id':s.granule_id,
          'burst_index':0,'availability':'ON_DEMAND_AUTH_REQUIRED'})
        bursts.append(p)
    if missing:bursts=bursts[:-1]
    if wrong_parent:bursts[0]=bursts[0].model_copy(update={'parent_slc_id':'TEST-ONLY-UNKNOWN'})
    if partial:bursts[0]=bursts[0].model_copy(update={'footprint':mapping(box(10,45,10.005,45.01))})
    result=DiscoveryResult(query=q,processing_aoi=AOI,products=parents,catalogue_complete=True)
    class Provider:
        calls=[]
        def search(self,query,*,bursts,relative_orbit):
            self.calls.append((query.directions,bursts,relative_orbit))
            assert query.directions==['ASCENDING'] and bursts and relative_orbit==64
            return burst_result
    burst_result=DiscoveryResult(query=q,processing_aoi=AOI,products=bursts,catalogue_complete=not truncated,query_kind='BURST')
    return result,Provider()


def test_complete_subset_pipeline_not_sar_computation(request_model):
    discovery,provider=subset_input(request_model)
    plan=prepare_subset(discovery,provider)
    assert plan['subset_status']=='PREPARED_METADATA_ONLY'
    assert len(plan['epoch_coverage_checks'])==3
    assert plan['full_slc_fallback_allowed'] is False
    assert plan['download_strategy']=='burst2safe_explicit_granules'
    assert plan['stacks'][0]['scientific_readiness']=='NOT_VALIDATED'
    assert plan['stacks'][0]['epochs'][0]['contiguity_status']=='CONSECUTIVE_WITHIN_PARENT'
    assert plan['estimated_payload']['is_download_or_peak_disk_budget'] is False


@pytest.mark.parametrize('option,error',[('missing','MISSING_ACQUISITION_BURSTS'),('wrong_parent','PARENT_SLC_NOT_VERIFIED'),('partial','INSUFFICIENT_BURST_FOOTPRINT_COVERAGE')])
def test_subset_checks_block_bad_preparation(request_model,option,error):
    discovery,provider=subset_input(request_model,**{option:True})
    plan=prepare_subset(discovery,provider)
    assert plan['subset_status']=='BLOCKED' and error in plan['preparation_errors']


def test_subset_refuses_partial_catalogue(request_model):
    discovery,provider=subset_input(request_model,truncated=True)
    with pytest.raises(ValueError,match='Burst catalogue'): prepare_subset(discovery,provider)
    discovery.catalogue_complete=False
    with pytest.raises(ValueError,match='Incomplete'): prepare_subset(discovery,provider)


def test_subset_does_not_trust_client_selected_flags(request_model):
    discovery,provider=subset_input(request_model)
    discovery.selected_stacks={'DESCENDING':'fake-user-flag'}
    discovery.processing_aoi=mapping(box(12,45,12.01,45.01))
    plan=prepare_subset(discovery,provider)
    assert plan['selected_stacks']=={'ASCENDING':'S1:IW:ASCENDING:064:VV'}
    assert plan['epoch_coverage_checks'][0]['target_coverage_fraction']==pytest.approx(1)


def test_subset_blocks_unknown_empty_selection(request_model):
    discovery,provider=subset_input(request_model)
    discovery.products=[]
    with pytest.raises(ValueError,match='No acceptable'):prepare_subset(discovery,provider)

@pytest.mark.parametrize('bad',[
 {'type':'Polygon','coordinates':[[[10,45],[10.01,45],[10.01,45.01],[10,45.01]]]},
 {'type':'Polygon','coordinates':[[[10,45],[10.01,float('inf')],[10.01,45.01],[10,45]]]},
 {'type':'Feature','geometry':{**AOI,'crs':{'name':'EPSG:3857'}}},
 {'type':'Polygon','coordinates':[[[True,45],[10.01,45],[10.01,45.01],[True,45]]]},
])
def test_strict_aoi_coordinates(bad):
    with pytest.raises(ValueError):parse_aoi(bad)


@pytest.mark.parametrize('field,value',[('pathNumber',94.5),('orbit',True),('platform','Unknown'),('polarization',None)])
def test_malformed_provider_values_not_silently_accepted(field,value):
    raw=sdk_product();raw.properties[field]=value
    with pytest.raises(ValueError):normalise_product(raw,'VV')


def test_scene_stop_time_before_start_is_invalid():
    p=sdk_product();p.properties['stopTime']='2019-01-01T00:00:00Z'
    with pytest.raises(ValueError):normalise_product(p,'VV')


def test_ui_served_without_external_dependencies():
    from fastapi.testclient import TestClient
    from insar_monitor.api import app
    with TestClient(app) as client:
        page=client.get('/ui/')
        assert page.status_code==200 and 'Content-Security-Policy' in page.headers
        assert 'X-Request-ID' in page.headers
        assert client.get('/ui/app.js').status_code==200
        assert client.get('/ui/style.css').status_code==200
        assert 'cdn.' not in page.text
        assert 'Пошук ще не виконувався.' in page.text


def test_api_provider_failure_is_not_an_empty_scene_list(request_model):
    from fastapi.testclient import TestClient
    from insar_monitor.api import app,catalogue
    class Unavailable:
        def search(self,*args,**kwargs):raise CatalogueUnavailable('No network; no substitute')
    app.dependency_overrides[catalogue]=lambda:Unavailable()
    try:
        with TestClient(app) as client:
            r=client.post('/v1/catalogue/search',json=request_model.model_dump(mode='json'))
            assert r.status_code==503 and 'products' not in r.json()
    finally:app.dependency_overrides.clear()


def test_blocked_subset_cannot_start_download(request_model,tmp_path):
    from insar_monitor.acquire import acquire_epoch
    d,p=subset_input(request_model,partial=True)
    plan=prepare_subset(d,p)
    with pytest.raises(ValueError,match='blocked'):acquire_epoch(plan,0,0,tmp_path)
