import httpx
import pytest

from insar_monitor.config import Settings
from insar_monitor.http_source import AsfHttpSource, CatalogueUnavailable


PARAMS = {"start": "2021-01-01T00:00:00+00:00", "end": "2021-01-03T00:00:00+00:00"}


def empty_catalogue(request):
    return httpx.Response(200, json={"type": "FeatureCollection", "features": []}, request=request)


def test_asf_request_count_includes_retries_and_final_success():
    responses = iter([503, 503, 200])
    calls = []

    def handler(request):
        calls.append(request)
        status = next(responses)
        if status == 200:
            return empty_catalogue(request)
        return httpx.Response(status, request=request)

    settings = Settings(max_requests=3, retries=2, retry_backoff_s=0, page_size=2)
    source = AsfHttpSource(settings, httpx.Client(transport=httpx.MockTransport(handler)))
    result = source.fetch(PARAMS, max_products=5)

    assert len(calls) == 3
    assert source.request_count == 3
    assert result.request_count == 3
    assert result.complete


def test_asf_retry_attempt_cannot_exceed_physical_request_budget():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503, request=request)

    settings = Settings(max_requests=1, retries=2, retry_backoff_s=0, page_size=2)
    source = AsfHttpSource(settings, httpx.Client(transport=httpx.MockTransport(handler)))

    with pytest.raises(CatalogueUnavailable, match="request budget"):
        source.fetch(PARAMS, max_products=5)

    assert len(calls) == 1
    assert source.request_count == 1


def test_asf_window_subdivision_reports_actual_request_count_and_incomplete_scope():
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            features = [{"type": "Feature", "properties": {"fileID": f"ID-{i}"}} for i in range(3)]
            return httpx.Response(200, json={"type": "FeatureCollection", "features": features}, request=request)
        return empty_catalogue(request)

    settings = Settings(max_requests=2, retries=0, page_size=2)
    source = AsfHttpSource(settings, httpx.Client(transport=httpx.MockTransport(handler)))
    result = source.fetch(PARAMS, max_products=2)

    assert len(calls) == 2
    assert result.request_count == source.request_count == 2
    assert not result.complete
