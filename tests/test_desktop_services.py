import pytest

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


def test_earthdata_token_is_posted_in_body_and_never_in_url(monkeypatch):
    calls = {}

    class Client:
        def __init__(self, **kwargs):
            calls["client"] = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def post(self, url, **kwargs):
            calls.update(url=url, kwargs=kwargs)
            return Response()

    monkeypatch.setattr(desktop_services, "_client_id", lambda: "public-asf-client-id")
    monkeypatch.setattr(desktop_services.httpx, "Client", Client)
    result = desktop_services.test_earthdata_token("secret-test-token-value")

    assert result["status"] == "EDL_TOKEN_VALID"
    assert "secret-test-token-value" not in calls["url"]
    assert calls["kwargs"]["data"] == {"token": "secret-test-token-value"}
    assert calls["kwargs"]["params"] == {"client_id": "public-asf-client-id"}


def test_rejected_earthdata_token_returns_secret_safe_error(monkeypatch):
    class Client:
        def __init__(self, **_): pass
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def post(self, *_args, **_kwargs): return Response(401)

    monkeypatch.setattr(desktop_services, "_client_id", lambda: "client")
    monkeypatch.setattr(desktop_services.httpx, "Client", Client)
    with pytest.raises(desktop_services.UpstreamServiceError) as error:
        desktop_services.test_earthdata_token("secret-test-token-value")
    assert error.value.code == "EARTHDATA_TOKEN_REJECTED"
    assert "secret-test-token-value" not in str(error.value)


def test_arcgis_metadata_and_tile_use_bearer_header(monkeypatch):
    calls = []

    class Client:
        def __init__(self, **_): pass
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def get(self, url, **kwargs):
            calls.append((url, kwargs))
            size, attribution = (256, "World imagery providers") if "World_Imagery" in url else (512, "Hybrid map providers")
            return Response(payload={"copyrightText": attribution, "tileInfo": {"rows": size}})
        def stream(self, method, url, **kwargs):
            calls.append((url, kwargs))
            return StreamResponse(Response(headers={"content-type": "image/png"}))

    monkeypatch.setattr(desktop_services.httpx, "Client", Client)
    metadata = desktop_services.basemap_metadata("arcgis-test-key")
    imagery_tile = desktop_services.basemap_tile("arcgis-test-key", "satellite", 5, 9, 13)
    labels_tile = desktop_services.basemap_tile("arcgis-test-key", "satellite-labels", 4, 4, 4)

    assert metadata["status"] == "ARCGIS_BASEMAP_AVAILABLE"
    assert metadata["styles"]["satellite"]["attribution"] == "World imagery providers"
    assert metadata["styles"]["satellite"]["tile_size"] == 256
    assert metadata["styles"]["satellite-labels"]["style"] == "open/hybrid/detail"
    assert metadata["styles"]["satellite-labels"]["tile_size"] == 512
    assert imagery_tile == labels_tile == b"image-bytes"
    assert all("arcgis-test-key" not in url for url, _ in calls)
    assert all(kwargs["headers"]["Authorization"] == "Bearer arcgis-test-key" for _, kwargs in calls)
    assert calls[0][1]["params"] == {"f": "json"}
    assert any("World_Imagery/MapServer/tile/5/9/13" in url for url, _ in calls)
    assert any("open/hybrid/detail/static/tile/4/4/4" in url for url, _ in calls)


def test_arcgis_tile_bounds_are_checked_before_network():
    with pytest.raises(desktop_services.UpstreamServiceError) as error:
        desktop_services.basemap_tile("arcgis-test-key", "satellite-labels", 3, 8, 0)
    assert error.value.status_code == 400
    assert error.value.code == "TILE_COORDINATE_INVALID"


def test_arcgis_tile_style_is_allowlisted_before_network():
    with pytest.raises(desktop_services.UpstreamServiceError) as error:
        desktop_services.basemap_tile("arcgis-test-key", "https://attacker.invalid", 3, 2, 1)
    assert error.value.status_code == 400
    assert error.value.code == "BASEMAP_STYLE_INVALID"
