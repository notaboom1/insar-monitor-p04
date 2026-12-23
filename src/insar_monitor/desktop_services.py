"""Bounded, secret-safe upstream calls for the Native Desktop settings and basemap."""
from __future__ import annotations

from pathlib import Path

import httpx


class UpstreamServiceError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 503):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def test_earthdata_token(token: str) -> dict[str, object]:
    """Verify that the Bearer token can establish the ASF session used by downloads.

    Earthdata's documented user-token management API uses Basic credentials to list
    tokens; it does not provide a Bearer-token introspection endpoint.  The bounded
    ASF cookie bootstrap is the check the actual downloader needs and requests no
    burst data.
    """
    session = test_asf_burst_authentication(token)
    status = session.get("status")
    if status == "ASF_SESSION_ESTABLISHED":
        return {"status": "EARTHDATA_TOKEN_VALID", "verification": "ASF_BEARER_SESSION",
                "asf_session": session}
    if status == "ASF_UNAVAILABLE":
        return {"status": "CHECK_UNAVAILABLE", "verification": "ASF_BEARER_SESSION",
                "asf_session": session}
    return {"status": "TOKEN_REJECTED", "verification": "ASF_BEARER_SESSION",
            "asf_session": session}


def test_asf_burst_authentication(token: str) -> dict[str, object]:
    """Check the bounded ASF cookie bootstrap without requesting a burst asset."""
    from .transfer import Credentials
    return _test_asf_authentication(Credentials(token=token))


def test_asf_login_authentication(username: str, password: str) -> dict[str, object]:
    """Check the ASF cookie flow used for SLC bursts with Earthdata Login."""
    from .transfer import Credentials
    return _test_asf_authentication(Credentials(username=username, password=password))


def _test_asf_authentication(credentials) -> dict[str, object]:
    from .download_config import DownloadSettings
    from .transfer import AuthenticationRequired, BurstDownloader, DownloadError

    settings = DownloadSettings(cache_dir=Path("."), connect_timeout_s=5, read_timeout_s=10,
                                deadline_s=20, retries=0, max_requests=8,
                                max_transfer_bytes=2 * 1024**2)
    downloader = BurstDownloader(settings, credentials=credentials)
    try:
        return downloader.check_authentication()
    except AuthenticationRequired as exc:
        details = exc.safe_details()
        return {"status": "ASF_SESSION_NOT_ESTABLISHED",
                "reason_code": details["reason_code"],
                "http_status": details.get("http_status"),
                "auth_host": details.get("auth_host"),
                "download_performed": False}
    except httpx.HTTPError:
        return {"status": "ASF_UNAVAILABLE", "reason_code": "NETWORK_ERROR",
                "download_performed": False}
    except DownloadError:
        return {"status": "ASF_UNAVAILABLE", "reason_code": "ASF_CHECK_FAILED",
                "download_performed": False}
    finally:
        downloader.close()
