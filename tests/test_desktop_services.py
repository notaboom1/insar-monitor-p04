import pytest
import httpx

from insar_monitor import desktop_services


class Response:
    def __init__(self, status_code=200, *, payload=None, content=b"image-bytes", headers=None):
        self.status_code = status_code
        self._payload = payload
        self.content = content
        self.headers = headers or {"content-type": "image/png"}

    def json(self):
        return self._payload

    def iter_bytes(self):
        yield self.content


class StreamResponse:
    def __init__(self, response):
        self.response = response

    def __enter__(self):
        return self.response

    def __exit__(self, *_):
        return False


def test_earthdata_token_check_uses_the_downloader_asf_session(monkeypatch):
    calls = []
    session = {"status": "ASF_SESSION_ESTABLISHED", "request_count": 1,
               "download_performed": False}
    monkeypatch.setattr(desktop_services, "test_asf_burst_authentication",
                        lambda token: calls.append(token) or session)

    result = desktop_services.test_earthdata_token("secret-test-token-value")

    assert result == {"status": "EARTHDATA_TOKEN_VALID", "verification": "ASF_BEARER_SESSION",
                      "asf_session": session}
    assert calls == ["secret-test-token-value"]


@pytest.mark.parametrize(("session", "expected"), [
    ({"status": "ASF_UNAVAILABLE", "reason_code": "NETWORK_ERROR", "download_performed": False},
     "CHECK_UNAVAILABLE"),
    ({"status": "ASF_SESSION_NOT_ESTABLISHED", "reason_code": "AUTH_REJECTED", "download_performed": False},
     "TOKEN_REJECTED"),
])
def test_earthdata_token_check_separates_rejection_from_network_failure(monkeypatch, session, expected):
    monkeypatch.setattr(desktop_services, "test_asf_burst_authentication", lambda _token: session)

    result = desktop_services.test_earthdata_token("secret-test-token-value")

    assert result["status"] == expected
    assert result["verification"] == "ASF_BEARER_SESSION"
    assert result["asf_session"] == session
    assert "secret-test-token-value" not in repr(result)


def test_asf_session_check_uses_bearer_token_without_requesting_a_burst(monkeypatch):
    from insar_monitor import transfer

    token = "secret-test-earthdata-token"
    seen = []
    real_client = httpx.Client

    def handler(request):
        seen.append(request)
        assert str(request.url) == transfer.COOKIE_URL
        assert request.headers["authorization"] == f"Bearer {token}"
        return httpx.Response(200, headers={
            "set-cookie": "asf-urs=fixture-cookie; Domain=.asf.alaska.edu; Path=/; Secure",
            "content-type": "application/xml"}, stream=httpx.ByteStream(b"<metadata/>"), request=request)

    monkeypatch.setattr(transfer.httpx, "Client", lambda **kwargs: real_client(
        transport=httpx.MockTransport(handler), **kwargs))
    result = desktop_services.test_asf_burst_authentication(token)

    assert result == {"status": "ASF_SESSION_ESTABLISHED", "credential_mode": "TOKEN",
                      "request_count": 1, "download_performed": False}
    assert len(seen) == 1 and str(seen[0].url) == transfer.COOKIE_URL
    assert token not in str(seen[0].url)
    assert token not in repr(result)


def test_asf_session_check_keeps_network_failure_separate_from_token_validity(monkeypatch):
    from insar_monitor import transfer

    token = "secret-test-earthdata-token"
    real_client = httpx.Client

    def handler(request):
        raise httpx.ConnectError("offline; token=" + token, request=request)

    monkeypatch.setattr(transfer.httpx, "Client", lambda **kwargs: real_client(
        transport=httpx.MockTransport(handler), **kwargs))
    result = desktop_services.test_asf_burst_authentication(token)

    assert result == {"status": "ASF_UNAVAILABLE", "reason_code": "NETWORK_ERROR",
                      "download_performed": False}
    assert token not in repr(result)


def test_eox_tile_uses_allowlisted_layer_and_jpeg(monkeypatch):
    from insar_monitor import desktop_imagery as imagery
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"\xff\xd8\xfffixture")
    imagery.imagery_tile.cache_clear()
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        monkeypatch.setattr(imagery, "_client", lambda: client)
        assert imagery.imagery_tile(2025, 4, 4, 4) == b"\xff\xd8\xfffixture"
        assert imagery.imagery_tile(2025, 4, 4, 4) == b"\xff\xd8\xfffixture"
    imagery.imagery_tile.cache_clear()
    assert len(calls) == 1
    assert "/s2cloudless-2025_3857/default/g/4/4/4.jpg" in str(calls[0].url)
    assert "authorization" not in calls[0].headers


@pytest.mark.parametrize("coordinates", [(2016, 3, 2, 1), (2024, 3, 2, 1), (2025, 15, 0, 0),
                                         (2025, 3, 8, 0), (2025, 3, 0, -1)])
def test_eox_tile_rejects_invalid_coordinates(coordinates):
    from insar_monitor.desktop_imagery import imagery_tile
    with pytest.raises(desktop_services.UpstreamServiceError) as error:
        imagery_tile(*coordinates)
    assert error.value.status_code == 400
