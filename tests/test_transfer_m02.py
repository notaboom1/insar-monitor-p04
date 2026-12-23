"""HTTP contract tests only. MockTransport is NOT real ASF/live validation."""
import json
from pathlib import Path
import httpx
import pytest
from insar_monitor.download_config import DownloadSettings, load_download_settings
from insar_monitor.config import load_settings
from insar_monitor.transfer import (BurstDownloader, Credentials, DownloadError, AuthenticationRequired,
                                   IntegrityError, COOKIE_URL, AUTH_TOKEN_URL, AUTH_URL,
                                   file_lock, file_sha256, validate_source)
from m02_helpers import URL,GRANULE,safe_zip


def settings(tmp_path,**kw):
    return DownloadSettings(cache_dir=tmp_path/'cache',reserve_free_bytes=0,max_archive_bytes=1024**2,
                            max_transfer_bytes=2*1024**2,max_unpacked_bytes=2*1024**2,
                            poll_interval_s=0.001,checkpoint_bytes=1024,**kw)


def response(status=200,content=None,headers=None,stream=None):
    return httpx.Response(status,headers=headers or {},stream=stream or httpx.ByteStream(content or b''))


def client_for(handler):
    def wrapped(request):
        if str(request.url)==COOKIE_URL:
            return response(content=b'<metadata/>',headers={'set-cookie':'asf-urs=TEST_COOKIE; Domain=.asf.alaska.edu; Path=/; Secure'})
        return handler(request)
    return httpx.Client(transport=httpx.MockTransport(wrapped))


def zip_response(data,**extra):
    return response(content=data,headers={'content-type':'application/zip','content-length':str(len(data)),
                        'etag':'"asset-v1"','content-disposition':f'attachment; filename="{GRANULE}.zip"',**extra})


def downloader(tmp_path,handler,**kw):
    return BurstDownloader(settings(tmp_path,**kw),client=client_for(handler),credentials=Credentials(token='TEST_SECRET_ONLY'))


def test_complete_and_verified_cache_does_not_need_credentials(tmp_path):
    data=safe_zip(); d=downloader(tmp_path,lambda r:zip_response(data))
    got=d.fetch(URL,GRANULE+'.zip')
    assert Path(got['path']).read_bytes()==data and got['bytes']==len(data) and not got['cache_hit']
    assert got['status']=='ARCHIVE_COMPLETE_UNVALIDATED' and got['asset_response_body_bytes']==len(data)
    assert got['request_count']==2
    def deny(r):raise AssertionError('Cache hit must not make any request')
    again=BurstDownloader(d.settings,client=client_for(deny),credentials=Credentials()).fetch(URL,GRANULE+'.zip')
    assert again['cache_hit'] and again['request_count']==0


def test_tampered_cache_refused(tmp_path):
    d=downloader(tmp_path,lambda r:zip_response(safe_zip()))
    result=d.fetch(URL,GRANULE+'.zip');Path(result['path']).write_bytes(b'bad')
    with pytest.raises(IntegrityError,match='Cache integrity'):d.fetch(URL,GRANULE+'.zip')


def test_archive_without_receipt_is_not_complete(tmp_path):
    d=downloader(tmp_path,lambda r:zip_response(safe_zip()))
    result=d.fetch(URL,GRANULE+'.zip');Path(result['path']).with_name('receipt.json').unlink()
    with pytest.raises(IntegrityError,match='no completion'):d.fetch(URL,GRANULE+'.zip')


class BrokenStream(httpx.SyncByteStream):
    def __init__(self,data,cut=1024):self.data=data;self.cut=cut
    def __iter__(self):
        yield self.data[:self.cut]
        raise httpx.ReadError('intentional test interruption')


def interrupted(tmp_path,etag='"asset-v1"'):
    data=safe_zip()
    d=downloader(tmp_path,lambda r:response(headers={'content-type':'application/zip','content-length':str(len(data)),
                        'etag':etag},stream=BrokenStream(data)),retries=0)
    with pytest.raises(DownloadError,match='ReadError'):d.fetch(URL,GRANULE+'.zip')
    return d,data


def test_resume_requires_verified_partial_etag_and_content_range(tmp_path):
    old,data=interrupted(tmp_path)
    calls=[]
    def handler(r):
        calls.append(r)
        assert r.headers['range']=='bytes=1024-' and r.headers['if-range']=='"asset-v1"'
        return response(206,data[1024:],{'content-type':'application/zip','content-length':str(len(data)-1024),
                         'content-range':f'bytes 1024-{len(data)-1}/{len(data)}','etag':'"asset-v1"'})
    result=downloader(tmp_path,handler).fetch(URL,GRANULE+'.zip')
    assert result['resumed_from_bytes']==1024 and result['asset_response_body_bytes']==len(data)-1024
    assert Path(result['path']).read_bytes()==data


@pytest.mark.parametrize('etag',[None,'W/"asset-v1"'])
def test_no_strong_validator_restarts_not_appends(tmp_path,etag):
    data=safe_zip();headers={'content-type':'application/zip','content-length':str(len(data))}
    if etag:headers['etag']=etag
    d=downloader(tmp_path,lambda r:response(headers=headers,stream=BrokenStream(data)),retries=0)
    with pytest.raises(DownloadError):d.fetch(URL,GRANULE+'.zip')
    def handler(r):
        assert 'range' not in r.headers
        return zip_response(data)
    result=downloader(tmp_path,handler).fetch(URL,GRANULE+'.zip')
    assert Path(result['path']).read_bytes()==data


def test_range_ignored_replaces_partial(tmp_path):
    _,data=interrupted(tmp_path)
    newdata=data+b'valid zip trailing test bytes'
    result=downloader(tmp_path,lambda r:zip_response(newdata,etag='"new-entity"')).fetch(URL,GRANULE+'.zip')
    assert Path(result['path']).read_bytes()==newdata
    assert result['resumed_from_bytes']==0 and result['resume_requested_from_bytes']==1024


@pytest.mark.parametrize('header,value',[('content-range','bytes 0-20/21'),('etag','"changed"'),('content-length','1')])
def test_bad_resume_headers_never_appended(tmp_path,header,value):
    _,data=interrupted(tmp_path)
    headers={'content-type':'application/zip','content-length':str(len(data)-1024),
             'content-range':f'bytes 1024-{len(data)-1}/{len(data)}','etag':'"asset-v1"'}
    headers[header]=value
    with pytest.raises(IntegrityError):downloader(tmp_path,lambda r:response(206,data[1024:],headers)).fetch(URL,GRANULE+'.zip')
    assert not list((tmp_path/'cache').rglob('asset.zip'))


def test_corrupted_partial_refused(tmp_path):
    _,data=interrupted(tmp_path)
    part=next((tmp_path/'cache').rglob('asset.part'));part.write_bytes(b'X'*1024)
    with pytest.raises(IntegrityError,match='checkpoint'):downloader(tmp_path,lambda r:zip_response(data)).fetch(URL,GRANULE+'.zip')


def test_uncommitted_suffix_trimmed_before_resume(tmp_path):
    _,data=interrupted(tmp_path)
    part=next((tmp_path/'cache').rglob('asset.part'))
    with part.open('ab') as f:f.write(b'UNCOMMITTED')
    def handler(r):
        assert r.headers['range']=='bytes=1024-'
        return response(206,data[1024:],{'content-type':'application/zip','content-length':str(len(data)-1024),
                         'content-range':f'bytes 1024-{len(data)-1}/{len(data)}','etag':'"asset-v1"'})
    assert Path(downloader(tmp_path,handler).fetch(URL,GRANULE+'.zip')['path']).read_bytes()==data


def test_202_poll_and_redirect_strips_credentials(tmp_path):
    calls=[];data=safe_zip()
    def handler(r):
        calls.append(r)
        if len(calls)==1:return response(202,headers={'retry-after':'0'})
        if r.url.host=='sentinel1-burst.asf.alaska.edu':
            assert 'asf-urs=TEST_COOKIE' in r.headers.get('cookie','')
            return response(307,headers={'location':'https://test-bucket.s3.us-west-2.amazonaws.com/a.zip?X-Amz-Signature=TEST_SIGNED_SECRET'})
        assert 'authorization' not in r.headers and 'cookie' not in r.headers
        return zip_response(data)
    result=downloader(tmp_path,handler).fetch(URL,GRANULE+'.zip')
    assert len(calls)==3 and result['bytes']==len(data)
    texts=''.join(p.read_text() for p in (tmp_path/'cache').rglob('*.json'))
    assert 'TEST_SIGNED_SECRET' not in texts and 'TEST_SECRET_ONLY' not in texts and 'TEST_COOKIE' not in texts


@pytest.mark.parametrize('url',['http://sentinel1-burst.asf.alaska.edu/x','https://evil.example/x','https://127.0.0.1/private',
                                'https://urs.earthdata.nasa.gov@evil.example/x','https://test.s3.us-west-2.amazonaws.com.evil.example/x'])
def test_bad_redirect_not_followed(tmp_path,url):
    with pytest.raises(DownloadError,match='allowlisted'):
        downloader(tmp_path,lambda r:response(307,headers={'location':url})).fetch(URL,GRANULE+'.zip')


@pytest.mark.parametrize('status',[401,403])
def test_auth_failures_not_empty_success(tmp_path,status):
    with pytest.raises(AuthenticationRequired):downloader(tmp_path,lambda r:response(status)).fetch(URL,GRANULE+'.zip')
    assert not list((tmp_path/'cache').rglob('asset.zip'))


def test_no_credentials_no_data_requests(tmp_path):
    def reject(r):raise AssertionError('No request without creds')
    with pytest.raises(AuthenticationRequired,match='EARTHDATA_AUTH_REQUIRED'):
        BurstDownloader(settings(tmp_path),client=client_for(reject),credentials=Credentials()).fetch(URL,GRANULE+'.zip')


def test_wrong_bootstrap_cookie_is_failure(tmp_path):
    c=httpx.Client(transport=httpx.MockTransport(lambda r:response(content=b'<xml/>')))
    with pytest.raises(AuthenticationRequired,match='cookie'):
        BurstDownloader(settings(tmp_path),client=c,credentials=Credentials(token='TEST')).fetch(URL,GRANULE+'.zip')


@pytest.mark.parametrize('headers',[
 {'content-type':'text/html'}, {'content-type':'application/json'},
 {'content-type':'application/zip','content-disposition':'attachment; filename="wrong.zip"'},
 {'content-type':'application/zip','content-encoding':'gzip'},
 {'content-type':'application/zip','content-length':'-1'},
 {'content-type':'application/zip','content-length':'9999999999'}])
def test_unexpected_response_refused(tmp_path,headers):
    with pytest.raises(DownloadError):downloader(tmp_path,lambda r:response(content=b'BAD',headers=headers)).fetch(URL,GRANULE+'.zip')


@pytest.mark.parametrize(('requested_pol','safe_pol'), [('VV','SV'),('VH','SV'),('HH','SH'),('HV','SH')])
def test_asf_burst_zip_accepts_matching_generated_safe_filename(tmp_path,requested_pol,safe_pol):
    requested=GRANULE.replace('_VV_',f'_{requested_pol}_')+'.zip'
    returned=f'attachment; filename="S1A_IW_SLC__1S{safe_pol}_20200101T010101_20200101T010102_030000_037AAA_A1C9.zip"'
    d=downloader(tmp_path,lambda r:zip_response(safe_zip(),**{'content-disposition':returned}))
    try:
        got=d.fetch(URL,requested)
        assert got['status']=='ARCHIVE_COMPLETE_UNVALIDATED'
        assert got['filename']==requested
    finally:
        d.close()


@pytest.mark.parametrize('returned', [
    'S1A_IW_SLC__1SSV_20200101T010102_20200101T010102_030000_037AAA_A1C9.zip',
    'S1A_IW_SLC__1SSH_20200101T010101_20200101T010101_030000_037AAA_A1C9.zip',
    '../S1A_IW_SLC__1SSV_20200101T010101_20200101T010101_030000_037AAA_A1C9.zip',
    'unrelated.zip',
])
def test_asf_generated_safe_filename_still_must_match_burst_identity(tmp_path,returned):
    d=downloader(tmp_path,lambda r:None)
    try:
        with pytest.raises(IntegrityError,match='filename'):
            d._check_filename(GRANULE+'.zip',returned)
    finally:
        d.close()


def test_request_and_transfer_budget(tmp_path):
    with pytest.raises(DownloadError,match='request budget'):
        downloader(tmp_path,lambda r:response(202),max_requests=3).fetch(URL,GRANULE+'.zip')
    cfg=settings(tmp_path/'bytes').model_copy(update={'max_transfer_bytes':1024})
    d=BurstDownloader(cfg,client=client_for(lambda r:zip_response(safe_zip())),credentials=Credentials(token='TEST'))
    with pytest.raises(DownloadError,match='byte budget'):d.fetch(URL,GRANULE+'.zip')


def test_disk_preflight_before_auth_or_transfer(tmp_path,monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr('insar_monitor.transfer.shutil.disk_usage',lambda p:SimpleNamespace(free=1))
    with pytest.raises(DownloadError,match='Недостатньо місця'):
        downloader(tmp_path,lambda r:pytest.fail('No network after failed disk check')).fetch(URL,GRANULE+'.zip')


def test_local_lock_released(tmp_path):
    lock=tmp_path/'lock'
    with file_lock(lock):
        with pytest.raises(DownloadError,match='Another process'):
            with file_lock(lock):pass
    with file_lock(lock):pass


def test_config_sections_and_env_override(tmp_path,monkeypatch):
    path=tmp_path/'config.toml';path.write_text('[catalogue]\nretries=1\n[download]\nretries=2\n')
    monkeypatch.setenv('INSAR_DOWNLOAD_RETRIES','4')
    assert load_settings(path).retries==1 and load_download_settings(path).retries==4
    path.write_text('[download]\nbad_key=1\n')
    with pytest.raises(ValueError):load_download_settings(path)


@pytest.mark.parametrize('url',[URL.replace('https:','http:'),URL+'?token=x',URL.replace('/2.zip','/1500.zip'),URL.replace('/IW2/','/EW2/')])
def test_source_allowlist(url):
    with pytest.raises(DownloadError):validate_source(url)


def test_environment_token_not_exposed_in_repr(monkeypatch):
    monkeypatch.setenv('EARTHDATA_TOKEN','SUPER_PRIVATE_TEST_TOKEN')
    creds=Credentials.from_environment()
    assert creds.mode=='TOKEN' and creds.token=='SUPER_PRIVATE_TEST_TOKEN'
    assert 'SUPER_PRIVATE_TEST_TOKEN' not in repr(creds)


def test_netrc_protected_and_parsed_locally(tmp_path,monkeypatch):
    monkeypatch.delenv('EARTHDATA_TOKEN',raising=False)
    monkeypatch.setattr(Path,'home',classmethod(lambda cls:tmp_path))
    f=tmp_path/'.netrc';f.write_text('machine urs.earthdata.nasa.gov login TEST_USER password TEST_PASSWORD\n');f.chmod(0o600)
    creds=Credentials.from_environment()
    assert creds.mode=='USERNAME_PASSWORD' and creds.username=='TEST_USER'
    f.chmod(0o644)
    import os
    if os.name == 'posix':
        with pytest.raises(AuthenticationRequired,match='600'):Credentials.from_environment()
    else:
        # Windows chmod does not implement Unix group/other permission bits.
        assert Credentials.from_environment().mode == 'USERNAME_PASSWORD'


@pytest.mark.parametrize('mode, rejected', [(0o100600, False), (0o100644, True)])
def test_posix_netrc_permission_guard_on_any_platform(tmp_path, monkeypatch, mode, rejected):
    from types import SimpleNamespace
    from insar_monitor import transfer
    monkeypatch.delenv('EARTHDATA_TOKEN', raising=False)
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: tmp_path))
    f=tmp_path/'.netrc'
    f.write_text('machine urs.earthdata.nasa.gov login TEST_USER password TEST_PASSWORD\n')
    original=Path.stat
    monkeypatch.setattr(Path, 'stat', lambda p, **kw:
                        SimpleNamespace(st_mode=mode) if p == f else original(p, **kw))
    # Patch only transfer's OS view; changing global os.name breaks pathlib.
    monkeypatch.setattr(transfer, 'os', SimpleNamespace(name='posix', environ=transfer.os.environ))
    if rejected:
        with pytest.raises(AuthenticationRequired, match='600'):
            Credentials.from_environment()
    else:
        assert Credentials.from_environment().mode == 'USERNAME_PASSWORD'


def test_bad_netrc_refused(tmp_path,monkeypatch):
    monkeypatch.delenv('EARTHDATA_TOKEN',raising=False)
    monkeypatch.setattr(Path,'home',classmethod(lambda cls:tmp_path))
    f=tmp_path/'.netrc';f.write_text('not_a_netrc_keyword BAD\n');f.chmod(0o600)
    with pytest.raises(AuthenticationRequired,match='Invalid Earthdata'):Credentials.from_environment()


def test_username_environment_is_last_choice(tmp_path,monkeypatch):
    monkeypatch.delenv('EARTHDATA_TOKEN',raising=False)
    monkeypatch.setattr(Path,'home',classmethod(lambda cls:tmp_path))
    monkeypatch.setenv('EARTHDATA_USERNAME','TEST_USER');monkeypatch.setenv('EARTHDATA_PASSWORD','TEST_PASSWORD')
    assert Credentials.from_environment().mode=='USERNAME_PASSWORD'


def test_basic_auth_sent_only_to_urs(tmp_path):
    import base64
    seen=[]
    def handler(r):
        seen.append(r)
        if str(r.url) == AUTH_TOKEN_URL:
            assert r.method == 'POST'
            assert r.headers['authorization']=='Basic '+base64.b64encode(b'TEST_USER:TEST_PASSWORD').decode()
            return response(content=b'{"access_token":"TEST_EDL_TOKEN"}')
        if str(r.url) == AUTH_URL:
            assert r.method == 'GET'
            assert str(r.url) == AUTH_URL
            assert r.headers['authorization']=='Basic '+base64.b64encode(b'TEST_USER:TEST_PASSWORD').decode()
            return response(302,headers={'location':'https://cumulus.asf.alaska.edu/TEST_cookie'})
        if r.url.path=='/TEST_cookie':
            assert 'authorization' not in r.headers
            return response(content=b'<xml/>',headers={'set-cookie':'asf-urs=TEST; Domain=.asf.alaska.edu; Path=/; Secure'})
        assert 'authorization' not in r.headers
        return zip_response(safe_zip())
    d=BurstDownloader(settings(tmp_path),client=httpx.Client(transport=httpx.MockTransport(handler)),
                      credentials=Credentials(username='TEST_USER',password='TEST_PASSWORD'))
    assert d.fetch(URL,GRANULE+'.zip')['bytes']>0


def test_token_redirect_requires_cookie_login_without_forwarding_token(tmp_path):
    seen=[]
    def handler(request):
        seen.append(request)
        assert str(request.url) == COOKIE_URL
        assert request.headers['authorization'] == 'Bearer TEST_SECRET_ONLY'
        return response(302, headers={'location': 'https://urs.earthdata.nasa.gov/oauth/authorize?code=PRIVATE'})
    d=BurstDownloader(settings(tmp_path), client=httpx.Client(transport=httpx.MockTransport(handler)),
                      credentials=Credentials(token='TEST_SECRET_ONLY'))
    with pytest.raises(AuthenticationRequired) as caught:
        d.fetch(URL, GRANULE+'.zip')
    assert caught.value.safe_details() == {'reason_code': 'TOKEN_BOOTSTRAP_REQUIRES_LOGIN',
                                           'http_status': None, 'auth_host': 'urs.earthdata.nasa.gov',
                                           'auth_stage': 'ASF_BURST'}
    assert len(seen) == 1 and d.body_bytes == 0
    assert 'PRIVATE' not in json.dumps(caught.value.safe_details())


@pytest.mark.parametrize('status', [401,403])
def test_bootstrap_status_preserved_without_response_secrets(tmp_path, status):
    def handler(request):
        return response(status, content=b'SECRET_RESPONSE', headers={'set-cookie': 'SECRET_COOKIE=x'})
    d=BurstDownloader(settings(tmp_path), client=httpx.Client(transport=httpx.MockTransport(handler)),
                      credentials=Credentials(token='SECRET_TOKEN'))
    with pytest.raises(AuthenticationRequired) as caught:
        d.fetch(URL, GRANULE+'.zip')
    assert caught.value.safe_details() == {'reason_code': 'BOOTSTRAP_HTTP_ERROR', 'http_status': status,
                                           'auth_host': 'sentinel1.asf.alaska.edu', 'auth_stage': 'ASF_BURST'}
    assert 'SECRET' not in json.dumps(caught.value.safe_details())


def test_auth_diagnostics_never_serialize_arbitrary_exception_fields():
    error=AuthenticationRequired('SECRET_MESSAGE', reason_code='SECRET_URL', http_status='SECRET_TOKEN')
    assert error.safe_details() == {'reason_code':'AUTHENTICATION_FAILED','http_status':None}


@pytest.mark.parametrize('cookie', [True, False])
def test_direct_auth_check_requires_cookie_and_never_requests_burst(tmp_path, cookie):
    seen=[]
    def handler(r):
        seen.append((r.method, str(r.url)))
        if str(r.url) == AUTH_TOKEN_URL:
            assert r.method == 'POST'
            assert r.headers['authorization'].startswith('Basic ')
            return response(content=b'{"access_token":"TEST_EDL_TOKEN"}')
        if str(r.url) == AUTH_URL:
            assert r.method == 'GET'
            assert r.headers['authorization'].startswith('Basic ')
            return response(302, headers={'location': 'https://cumulus.asf.alaska.edu/login?code=PRIVATE'})
        assert r.url.host == 'cumulus.asf.alaska.edu'
        assert 'authorization' not in r.headers
        headers={'set-cookie':'asf-urs=TEST; Domain=.asf.alaska.edu; Path=/; Secure'} if cookie else {}
        return response(content=b'login complete', headers=headers)
    d=BurstDownloader(settings(tmp_path), client=httpx.Client(transport=httpx.MockTransport(handler)),
                      credentials=Credentials(username='TEST_USER', password='TEST_PASSWORD'))
    if cookie:
        assert d.check_authentication() == {'status':'ASF_SESSION_ESTABLISHED',
            'credential_mode':'USERNAME_PASSWORD','request_count':3,'download_performed':False}
    else:
        with pytest.raises(AuthenticationRequired) as caught:
            d.check_authentication()
        assert caught.value.reason_code == 'ASF_SESSION_COOKIE_MISSING'
        assert caught.value.safe_details()['auth_stage'] == 'ASF_OAUTH_COOKIE'
    assert seen == [('POST', AUTH_TOKEN_URL), ('GET', AUTH_URL),
                    ('GET', 'https://cumulus.asf.alaska.edu/login?code=PRIVATE')]
    assert d.body_bytes == 0


def test_direct_auth_401_records_only_trusted_host_and_status(tmp_path):
    def handler(r):
        assert str(r.url) == AUTH_TOKEN_URL
        assert r.method == 'POST'
        return response(401, content=b'PRIVATE_RESPONSE', headers={'set-cookie':'SECRET=VALUE'})
    d=BurstDownloader(settings(tmp_path), client=httpx.Client(transport=httpx.MockTransport(handler)),
                      credentials=Credentials(username='TEST_USER', password='TEST_PASSWORD'))
    with pytest.raises(AuthenticationRequired) as caught:
        d.check_authentication()
    assert caught.value.safe_details() == {'reason_code':'BOOTSTRAP_HTTP_ERROR',
        'http_status':401,'auth_host':'urs.earthdata.nasa.gov', 'auth_stage':'EARTHDATA_TOKEN'}
    error=AuthenticationRequired('SECRET', auth_host='https://bad.example/?token=PRIVATE')
    assert 'auth_host' not in error.safe_details()


@pytest.mark.parametrize('payload,reason', [
    (b'{"error":"invalid_credentials","error_description":"Invalid user credentials"}',
     'EARTHDATA_INVALID_CREDENTIALS'),
    (b'{"error":"profile_required","error_description":"Please update your profile"}',
     'EARTHDATA_PROFILE_INCOMPLETE'),
])
def test_direct_auth_401_classifies_only_allowlisted_provider_error(tmp_path, payload, reason):
    def handler(r):
        assert str(r.url) == AUTH_TOKEN_URL
        return response(401, content=payload)
    d = BurstDownloader(settings(tmp_path), client=httpx.Client(transport=httpx.MockTransport(handler)),
                        credentials=Credentials(username='TEST_USER', password='TEST_PASSWORD'))
    with pytest.raises(AuthenticationRequired) as caught:
        d.check_authentication()
    assert caught.value.safe_details() == {
        'reason_code': reason, 'http_status': 401,
        'auth_host': 'urs.earthdata.nasa.gov', 'auth_stage': 'EARTHDATA_TOKEN'
    }
    assert 'Invalid user credentials' not in json.dumps(caught.value.safe_details())


@pytest.mark.parametrize('payload,reason', [
    (b'not-json', 'BOOTSTRAP_RESPONSE_INVALID'),
    (b'{}', 'BOOTSTRAP_TOKEN_MISSING'),
])
def test_direct_auth_token_bootstrap_is_validated(tmp_path, payload, reason):
    def handler(r):
        assert str(r.url) == AUTH_TOKEN_URL
        assert r.method == 'POST'
        return response(content=payload)
    d = BurstDownloader(settings(tmp_path), client=httpx.Client(transport=httpx.MockTransport(handler)),
                        credentials=Credentials(username='TEST_USER', password='TEST_PASSWORD'))
    with pytest.raises(AuthenticationRequired) as caught:
        d.check_authentication()
    assert caught.value.safe_details() == {
        'reason_code': reason, 'http_status': None, 'auth_host': 'urs.earthdata.nasa.gov',
        'auth_stage': 'EARTHDATA_TOKEN'
    }


def test_416_is_restarted_not_inferred_completed(tmp_path):
    _,data=interrupted(tmp_path)
    count=0
    def handler(r):
        nonlocal count
        count+=1
        if count==1:
            assert 'range' in r.headers
            return response(416)
        assert 'range' not in r.headers
        return zip_response(data)
    assert Path(downloader(tmp_path,handler).fetch(URL,GRANULE+'.zip')['path']).read_bytes()==data


def test_transient_http_error_then_success(tmp_path):
    count=0
    def handler(r):
        nonlocal count
        count+=1
        return response(503) if count==1 else zip_response(safe_zip())
    assert downloader(tmp_path,handler).fetch(URL,GRANULE+'.zip')['bytes']>0


def test_repeated_http_failure_exhausts_budget(tmp_path):
    with pytest.raises(DownloadError,match='retry budget'):
        downloader(tmp_path,lambda r:response(500),retries=1).fetch(URL,GRANULE+'.zip')


def test_pending_download_deadline(tmp_path):
    cfg=settings(tmp_path).model_copy(update={'deadline_s':0.000001})
    d=BurstDownloader(cfg,client=client_for(lambda r:response(202)),credentials=Credentials(token='TEST'))
    with pytest.raises(DownloadError,match='deadline'):d.fetch(URL,GRANULE+'.zip')
