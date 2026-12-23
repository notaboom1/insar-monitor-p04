import httpx
import pytest

from insar_monitor.credential_store import encode_earthdata_login, decode_earthdata_login
from insar_monitor.desktop_jobs import _worker_environment
from insar_monitor import desktop_services, transfer


def test_login_round_trip_and_worker_isolation():
    encoded = encode_earthdata_login('test-user', 'test password')
    assert decode_earthdata_login(encoded) == ('test-user', 'test password')
    base = {'EARTHDATA_TOKEN': 'old-token', 'EARTHDATA_PASSWORD': 'old-password'}
    env = _worker_environment({'kind': 'asf_burst'}, lambda: 'old-token',
                              login_provider=lambda: encoded, base_environment=base)
    assert 'EARTHDATA_TOKEN' not in env
    assert env['EARTHDATA_USERNAME'] == 'test-user'
    assert env['EARTHDATA_PASSWORD'] == 'test password'
    unrelated = _worker_environment({'kind': 'sbas'}, login_provider=lambda: encoded, base_environment=env)
    assert not any(k.startswith('EARTHDATA_') for k in unrelated)
    assert transfer.Credentials.from_environment is not None


@pytest.mark.parametrize('username,password', [('', 'pw'), ('user name', 'pw'), ('user', 'bad\npassword')])
def test_login_rejects_invalid_input(username, password):
    with pytest.raises(ValueError):
        encode_earthdata_login(username, password)


def test_login_cookie_flow_never_forwards_basic_auth_to_asf(monkeypatch):
    seen = []
    client_type = httpx.Client

    def handler(request):
        seen.append((request.url.host, request.headers.get('authorization', '')))
        if request.url.path.endswith('find_or_create_token'):
            return httpx.Response(200, stream=httpx.ByteStream(b'{"access_token":"fixture-access-token"}'))
        if request.url.path == '/oauth/authorize':
            return httpx.Response(302, headers={'location': 'https://auth.asf.alaska.edu/login'})
        return httpx.Response(200, headers={'set-cookie': 'asf-urs=fixture; Domain=.asf.alaska.edu; Path=/; Secure'},
                              stream=httpx.ByteStream(b'ok'))

    monkeypatch.setattr(transfer.httpx, 'Client', lambda **kw: client_type(transport=httpx.MockTransport(handler), **kw))
    result = desktop_services.test_asf_login_authentication('test-user', 'test-password')
    assert result['status'] == 'ASF_SESSION_ESTABLISHED'
    assert result['download_performed'] is False
    assert all(not auth or host == transfer.URS for host, auth in seen)
    assert 'test-password' not in repr(result)


def test_login_endpoint_stores_only_after_success(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from insar_monitor.desktop import create_desktop_app

    origin = 'http://127.0.0.1:8765'
    bootstrap = 'fixture-bootstrap-token-123456789'
    app = create_desktop_app(tmp_path / 'data', bootstrap_token=bootstrap, origin=origin)
    headers = {'Origin': origin, 'X-Insar-Request': '1'}
    monkeypatch.setattr(desktop_services, 'test_asf_login_authentication',
                        lambda *_: {'status': 'ASF_SESSION_NOT_ESTABLISHED', 'reason_code': 'ASF_ACCESS_DENIED'})
    with TestClient(app, base_url=origin, client=('127.0.0.1', 55123)) as client:
        assert client.get('/bootstrap', params={'token': bootstrap}).status_code == 200
        body = {'username': 'fixture-user', 'password': 'fixture-password', 'persistence': 'session'}
        assert client.post('/api/settings/earthdata/login', headers=headers, json=body).status_code == 422
        assert app.state.credential_vault.get('earthdata_login') is None
        monkeypatch.setattr(desktop_services, 'test_asf_login_authentication',
                            lambda *_: {'status': 'ASF_SESSION_ESTABLISHED'})
        response = client.post('/api/settings/earthdata/login', headers=headers, json=body)
        assert response.status_code == 200
        assert 'fixture-password' not in response.text
        assert client.get('/api/settings/credentials', headers=headers).json()['earthdata']['login']['configured']
        assert client.post('/api/settings/earthdata/disconnect', headers=headers, json={}).status_code == 200
        assert app.state.credential_vault.get('earthdata_login') is None
