import time

import httpx
import pytest

from insar_monitor.transfer import (
    ASF_CLOUDFRONT_HOST, BurstDownloader, Credentials, DownloadError, _allowed_redirect,
)
from test_transfer_m02 import settings


def test_asf_cloudfront_redirect_does_not_forward_credentials(tmp_path):
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.host == "datapool.asf.alaska.edu":
            assert request.headers["authorization"] == "Bearer TEST_TOKEN"
            return httpx.Response(307, headers={"location": f"https://{ASF_CLOUDFRONT_HOST}/file.zip?signature=TEST"})
        assert request.url.host == ASF_CLOUDFRONT_HOST
        assert "authorization" not in request.headers and "cookie" not in request.headers
        assert request.headers["range"] == "bytes=10-"
        return httpx.Response(206, content=b"test")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        downloader = BurstDownloader(settings(tmp_path), client=client, credentials=Credentials(token="TEST_TOKEN"))
        downloader._deadline = time.monotonic() + 30
        try:
            with downloader._request("https://datapool.asf.alaska.edu/file.zip", bootstrap=True,
                                     headers={"Range": "bytes=10-"}) as response:
                assert response.status_code == 206
        finally:
            downloader.close()
    assert len(requests) == 2


@pytest.mark.parametrize("url", [
    "https://other.cloudfront.net/file.zip",
    f"https://{ASF_CLOUDFRONT_HOST}.evil.example/file.zip",
    f"http://{ASF_CLOUDFRONT_HOST}/file.zip",
    f"https://user:password@{ASF_CLOUDFRONT_HOST}/file.zip",
    f"https://{ASF_CLOUDFRONT_HOST}:8443/file.zip",
])
def test_untrusted_redirects_remain_blocked(url):
    with pytest.raises(DownloadError, match="allowlisted"):
        _allowed_redirect(url)


def test_redirect_error_does_not_disclose_signed_query():
    with pytest.raises(DownloadError) as error:
        _allowed_redirect("https://other.cloudfront.net/file.zip?signature=SECRET")
    assert "other.cloudfront.net" in str(error.value)
    assert "SECRET" not in str(error.value)
