"""Raw-body quota contracts using synthetic HTTP responses only."""
import time

import httpx
import pytest

from insar_monitor.download_config import DownloadSettings
from insar_monitor.transfer import BurstDownloader, Credentials, DownloadError, ResponseBodyBudget


class Chunks(httpx.SyncByteStream):
    def __init__(self, chunks, fail=False):
        self.chunks, self.fail, self.closed = chunks, fail, False
    def __iter__(self):
        yield from self.chunks
        if self.fail:
            raise httpx.ReadError("synthetic disconnect")
    def close(self):
        self.closed = True


def test_budget_counts_error_attempt_before_success():
    budget = ResponseBodyBudget(8)
    streams = iter([Chunks([b"abc"], fail=True), Chunks([b"12345"])])
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, stream=next(streams))),
                      event_hooks={"response": [budget.observe]}) as client:
        with pytest.raises(httpx.ReadError):
            client.get("https://example.test")
        assert client.get("https://example.test").content == b"12345"
    assert budget.receipt()["consumed_bytes"] == 8
    assert budget.receipt()["responses_observed"] == 2


def test_crossing_chunk_is_counted_refused_and_closed():
    budget = ResponseBodyBudget(4)
    stream = Chunks([b"abc", b"de", b"unread"])
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, stream=stream)),
                      event_hooks={"response": [budget.observe]}) as client:
        with pytest.raises(DownloadError, match="budget exceeded"):
            client.get("https://example.test")
    assert budget.receipt()["consumed_bytes"] == 5
    assert budget.receipt()["exceeded"] is True
    assert stream.closed


def test_shared_budget_between_downloader_instances_and_safe_receipt():
    budget = ResponseBodyBudget(5)
    cfg = DownloadSettings(reserve_free_bytes=0)
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, stream=Chunks([b"abc"]))))
    first = BurstDownloader(cfg, client=client, credentials=Credentials(token="synthetic-secret"), response_budget=budget)
    second = BurstDownloader(cfg, client=client, credentials=Credentials(token="synthetic-secret"), response_budget=budget)
    first._deadline = second._deadline = time.monotonic() + 10
    try:
        with first._request("https://sentinel1-burst.asf.alaska.edu/test") as response:
            assert response.read() == b"abc"
        assert budget.consumed == 3, "duplicate hooks must not double charge"
        first.close()
        with pytest.raises(DownloadError):
            with second._request("https://sentinel1-burst.asf.alaska.edu/test") as response:
                response.read()
        assert budget.consumed == 6
        observed = budget.responses
        with pytest.raises(DownloadError, match="before request"):
            with second._request("https://sentinel1-burst.asf.alaska.edu/test"):
                pytest.fail("Exhausted budget must block another request")
        assert budget.responses == observed
        assert set(budget.receipt()) == {"scope", "maximum_bytes", "consumed_bytes", "responses_observed", "exceeded"}
    finally:
        first.close()
        second.close()
        client.close()


def test_redirect_and_error_bodies_count_when_consumed():
    budget = ResponseBodyBudget(6)
    def handler(request):
        if request.url.path == "/start":
            return httpx.Response(302, headers={"location": "/end"}, stream=Chunks([b"ab"]))
        return httpx.Response(503, stream=Chunks([b"cdef"]))
    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True,
                      event_hooks={"response": [budget.observe]}) as client:
        assert client.get("https://example.test/start").status_code == 503
    assert budget.consumed == 6


@pytest.mark.parametrize("maximum", [0, -1, True, 1.5])
def test_invalid_budget_rejected(maximum):
    with pytest.raises(ValueError):
        ResponseBodyBudget(maximum)


def test_invalid_charge_cannot_refund_budget():
    budget = ResponseBodyBudget(5)
    budget.charge(3)
    for size in (-3, True, 0.5):
        with pytest.raises(ValueError):
            budget.charge(size)
    assert budget.consumed == 3
