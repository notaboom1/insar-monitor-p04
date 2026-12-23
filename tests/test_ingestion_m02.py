"""Single-burst pipeline tests use explicit synthetic SAFE bytes, never fake live results."""
import json
from pathlib import Path
import pytest
from insar_monitor.ingestion import select_burst,preflight_burst,download_burst,burst_asset_sources,fetch_burst_assets
from insar_monitor.download_config import DownloadSettings
from insar_monitor.transfer import IntegrityError, DownloadError, AuthenticationRequired
from insar_monitor.provenance import atomic_json
from m02_helpers import plan,rehash,scene,URL,safe_zip,write_safe
from test_transfer_m02 import downloader,zip_response,settings


def test_select_real_documented_endpoint_not_full_slc():
    s,url=select_burst(plan(),0,0,0)
    assert url==URL and s.granule_id==scene().granule_id
    assert url.endswith('/2.zip') and '/IW2/VV/' in url


def test_select_preserves_platform_orbit_and_distinct_full_id_prefix():
    value=plan()
    value['burst_products'][0]['full_burst_id']='036_123456_IW2'
    value['stacks'][0]['required_full_burst_ids']=['036_123456_IW2']
    rehash(value)
    selected,_=select_burst(value,0,0,0)
    assert selected.relative_orbit==45
    assert selected.full_burst_id=='036_123456_IW2'


def test_exact_asf_tiff_and_annotation_assets_are_bound_to_scene():
    selected=burst_asset_sources(scene())
    assert selected['tiff_url']==scene().url
    assert selected['xml_url']==scene().additional_urls[0]
    assert selected['tiff_filename']==scene().granule_id+'.tiff'
    assert selected['xml_filename']==scene().parent_slc_id+'_VV.xml'
    wrong=scene().model_copy(update={'additional_urls':[scene().additional_urls[0].replace('/2.xml','/3.xml')]})
    with pytest.raises(DownloadError,match='does not match'):
        burst_asset_sources(wrong)


def test_fetch_burst_assets_uses_one_bounded_transport():
    seen=[]
    class Transport:
        def fetch_asset(self,selected,kind,*,offline=False):
            seen.append((selected.granule_id,kind,offline))
            return {'path':'cache/'+selected.granule_id+'.'+kind,
                    'sha256':'a'*64,'bytes':8,'cache_hit':False}
    result=fetch_burst_assets(scene(),Transport())
    assert result['granule_id']==scene().granule_id
    assert [item[1] for item in seen]==['tiff','xml']
    assert all(item[0]==scene().granule_id and not item[2] for item in seen)


@pytest.mark.parametrize('change',[
 lambda p:p.update(subset_status='BLOCKED'),
 lambda p:p.update(schema_version='0.1'),
 lambda p:p.update(preparation_errors=['BAD']),
 lambda p:p.update(full_slc_fallback_allowed=True),
 lambda p:p['stacks'][0]['epochs'][0].update(complete_burst_set=False),
 lambda p:p['stacks'][0].update(required_full_burst_ids=['045_999999_IW2']),
 lambda p:p['burst_products'][0].update(relative_orbit=46),
 lambda p:p['burst_products'][0].update(burst_index=3),
 lambda p:p['burst_products'][0].update(parent_slc_id='fake'),
 lambda p:p['burst_products'][0].update(url='https://evil.example/x.tiff'),
 lambda p:p['burst_products'].append(p['burst_products'][0]),
])
def test_unsafe_or_inconsistent_plan_refused_before_network(change):
    p=plan();change(p);rehash(p)
    with pytest.raises(ValueError):select_burst(p,0,0,0)


def test_tampered_plan_hash():
    p=plan();p['unexpected']='change'
    with pytest.raises(ValueError,match='integrity'):select_burst(p,0,0,0)


@pytest.mark.parametrize('indices',[(-1,0,0),(0,0,-1),(100,0,0),(0,0,99),(False,0,0)])
def test_indices(indices):
    with pytest.raises(ValueError):select_burst(plan(),*indices)


def test_preflight_is_offline_and_not_size_estimate(tmp_path,monkeypatch):
    result=preflight_burst(plan(),0,0,0,tmp_path/'out',settings(tmp_path))
    assert result['same_filesystem'] and not result['network_access_checked']
    assert not result['auth_checked'] and result['catalogued_sample_bytes_hint']==192
    assert result['disk_checks'][0]['required_additional_bytes']==3*1024**2


def test_pipeline_download_validation_and_reuse(tmp_path):
    d=downloader(tmp_path,lambda r:zip_response(safe_zip()))
    result=download_burst(plan(),0,0,0,tmp_path/'out',d.settings,downloader=d)
    assert result['status']=='DOWNLOADED_AND_STRUCTURALLY_VALIDATED'
    assert result['validation']['tiff']['sample_format']==5
    assert result['scope']=='ONE_BURST_ONLY_NOT_COMPLETE_EPOCH_OR_STACK'
    assert result['actual_retained_data_bytes']==result['archive']['bytes']+result['validation']['safe_bytes']
    again=download_burst(plan(),0,0,0,tmp_path/'out',d.settings,downloader=d)
    assert again['reused_completed_output'] and again['current_asset_response_body_bytes']==0
    target=Path(result['validation']['safe_path'])/'measurement/synthetic.tiff'
    target.write_bytes(b'tampered')
    with pytest.raises(IntegrityError):download_burst(plan(),0,0,0,tmp_path/'out',d.settings,downloader=d)


def test_completed_receipt_reuse_with_unicode_path_and_legacy_locale(tmp_path, monkeypatch):
    output=tmp_path/'дані'
    d=downloader(tmp_path,lambda r:zip_response(safe_zip()))
    result=download_burst(plan(),0,0,0,output,d.settings,downloader=d)
    original=Path.read_text
    def legacy_read(path, encoding=None, errors=None):
        return original(path, encoding=encoding or 'cp1251', errors=errors)
    monkeypatch.setattr(Path, 'read_text', legacy_read)
    monkeypatch.setattr(d, 'fetch', lambda *args: pytest.fail('Completed output must not download again'))
    again=download_burst(plan(),0,0,0,output,d.settings,downloader=d)
    assert again['reused_completed_output'] and again['current_asset_response_body_bytes'] == 0
    assert again['validation']['safe_path'] == result['validation']['safe_path']


def test_failed_transfer_writes_failed_evidence_no_success(tmp_path):
    d=downloader(tmp_path,lambda r:pytest.fail('No request permitted'))
    def fail(*args):raise AuthenticationRequired('TEST SECRET must not enter report')
    d.fetch=fail
    with pytest.raises(AuthenticationRequired):download_burst(plan(),0,0,0,tmp_path/'out',d.settings,downloader=d)
    path=next((tmp_path/'out/runs').rglob('result.json'));report=json.loads(path.read_text())
    assert report['status']=='FAILED' and report['error_type']=='AuthenticationRequired'
    assert report['authentication_failure'] == {'reason_code':'EARTHDATA_AUTH_REQUIRED','http_status':None}
    assert 'TEST SECRET' not in path.read_text() and not list((tmp_path/'out').glob('*.SAFE'))


def test_bad_archive_does_not_leave_completed_output(tmp_path):
    d=downloader(tmp_path,lambda r:zip_response(b'PK\x03\x04INVALID'))
    with pytest.raises(IntegrityError):download_burst(plan(),0,0,0,tmp_path/'out',d.settings,downloader=d)
    report=json.loads(next((tmp_path/'out/runs').rglob('result.json')).read_text())
    assert report['status']=='FAILED' and report['archive']['status']=='ARCHIVE_COMPLETE_UNVALIDATED'
    assert not list((tmp_path/'out').glob('b-*'))


def test_legacy_unbounded_acquire_no_longer_runs_subprocess(tmp_path):
    from insar_monitor.acquire import acquire_epoch
    with pytest.raises(RuntimeError,match='disabled'):acquire_epoch(plan(),0,0,tmp_path)


def test_archived_asf_burst_identity_passes_endpoint_validation():
    from types import SimpleNamespace
    from insar_monitor.catalogue import normalise_product
    from insar_monitor.planning import canonical_hash
    root=Path(__file__).parent/'fixtures/asf'
    files=list(root.glob('*.json'))
    actual=None
    for file in files:
        raw=json.loads(file.read_text())
        features=raw.get('features',[]) if isinstance(raw,dict) else []
        for f in features:
            if f.get('properties',{}).get('processingLevel')=='BURST':
                actual=normalise_product(SimpleNamespace(properties=f['properties'],geometry=f['geometry']),'VV')
    assert actual is not None,'Must use the existing attributed archived ASF metadata fixture'
    p=plan();p['burst_products']=[actual.model_dump(mode='json')]
    p['stacks']=[{'stack_key':actual.stack_key,'subswath':actual.subswath,
                 'required_full_burst_ids':[actual.full_burst_id],
                 'epochs':[{'acquisition_id':actual.acquisition_id,'complete_burst_set':True,
                            'missing_full_burst_ids':[],'granule_ids':[actual.granule_id]}]}]
    _,url=select_burst(rehash(p),0,0,0)
    assert url.endswith('/IW3/VV/5.zip') and actual.relative_orbit==174
    # Plan above is test-only projection, not a live prepared stack or downloaded raster.
