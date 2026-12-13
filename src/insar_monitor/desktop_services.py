"""Bounded, secret-safe upstream calls for the Native Desktop settings and basemap."""
from __future__ import annotations

import json
from pathlib import Path

import httpx


EARTHDATA_OAUTH_URL = "https://urs.earthdata.nasa.gov/oauth/tokens/user"
ARCGIS_BASE = "https://static-map-tiles-api.arcgis.com/arcgis/rest/services/static-basemap-tiles-service/v1"
ARCGIS_HYBRID_METADATA = ARCGIS_BASE + "/open/hybrid/detail/static"
ARCGIS_HYBRID_TILE = ARCGIS_BASE + "/open/hybrid/detail/static/tile"
ARCGIS_IMAGERY_METADATA = "https://ibasemaps-api.arcgis.com/arcgis/rest/services/World_Imagery/MapServer"
ARCGIS_IMAGERY_TILE = ARCGIS_IMAGERY_METADATA + "/tile"
MAX_TILE_BYTES = 2 * 1024**2
MAX_METADATA_BYTES = 512 * 1024


class UpstreamServiceError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 503):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _client_id() -> str:
    try:
        from asf_search.constants import INTERNAL
        value = INTERNAL.EDL_CLIENT_ID
    except Exception:
        raise UpstreamServiceError("ASF_AUTH_RUNTIME_UNAVAILABLE",
                                   "The pinned ASF authentication client is unavailable in this runtime") from None
    if not isinstance(value, str) or not value or any(char in value for char in "\r\n"):
        raise UpstreamServiceError("ASF_AUTH_CLIENT_INVALID", "The ASF authentication client is not configured")
    return value


def test_earthdata_token(token: str) -> dict[str, object]:
    """Validate a user token through ASF's registered Earthdata OAuth client."""
    timeout = httpx.Timeout(20.0, connect=5.0)
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=True) as client:
            response = client.post(EARTHDATA_OAUTH_URL, params={"client_id": _client_id()},
                                   data={"token": token}, headers={"Accept": "application/json"})
    except UpstreamServiceError:
        raise
    except httpx.HTTPError:
        raise UpstreamServiceError("EARTHDATA_UNAVAILABLE",
                                   "Could not reach NASA Earthdata Login. Check the network and try again") from None
    if response.status_code in (401, 403):
        raise UpstreamServiceError("EARTHDATA_TOKEN_REJECTED",
                                   "Earthdata rejected this token. Check that it is current and try again", 422)
    if not 200 <= response.status_code < 300:
        raise UpstreamServiceError("EARTHDATA_CHECK_FAILED",
                                   f"Earthdata token check failed (HTTP {response.status_code})")
    return {"status": "EDL_TOKEN_VALID"}


def test_asf_burst_authentication(token: str) -> dict[str, object]:
    """Check the bounded ASF cookie bootstrap without requesting a burst asset."""
    from .download_config import DownloadSettings
    from .transfer import AuthenticationRequired, BurstDownloader, Credentials, DownloadError

    settings = DownloadSettings(cache_dir=Path("."), connect_timeout_s=5, read_timeout_s=10,
                                deadline_s=20, retries=0, max_requests=8,
                                max_transfer_bytes=2 * 1024**2)
    downloader = BurstDownloader(settings, credentials=Credentials(token=token))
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
        return {"status": "ASF_SESSION_NOT_ESTABLISHED", "reason_code": "ASF_CHECK_FAILED",
                "download_performed": False}
    finally:
        downloader.close()


def basemap_metadata(api_key: str) -> dict[str, object]:
    timeout = httpx.Timeout(15.0, connect=5.0)
    headers = {"Authorization": "Bearer " + api_key, "Accept": "application/json"}
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=True) as client:
            imagery_response = client.get(ARCGIS_IMAGERY_METADATA, params={"f": "json"}, headers=headers)
            hybrid_response = client.get(ARCGIS_HYBRID_METADATA, params={"f": "json"}, headers=headers)
    except httpx.HTTPError:
        raise UpstreamServiceError("ARCGIS_UNAVAILABLE",
                                   "Could not reach ArcGIS basemap services. Check the network and try again") from None
    styles = {}
    for name, response, expected_size, style_name in (
        ("satellite", imagery_response, 256, "World_Imagery"),
        ("satellite-labels", hybrid_response, 512, "open/hybrid/detail"),
    ):
        if response.status_code in (401, 403):
            raise UpstreamServiceError("ARCGIS_KEY_REJECTED",
                                       "ArcGIS rejected this key or its basemap tile privilege", 422)
        if not 200 <= response.status_code < 300:
            raise UpstreamServiceError("ARCGIS_CHECK_FAILED",
                                       f"ArcGIS basemap metadata failed (HTTP {response.status_code})")
        if len(response.content) > MAX_METADATA_BYTES:
            raise UpstreamServiceError("ARCGIS_METADATA_TOO_LARGE", "ArcGIS basemap metadata exceeded its size limit")
        try:
            payload = response.json()
        except (json.JSONDecodeError, ValueError):
            raise UpstreamServiceError("ARCGIS_METADATA_INVALID", "ArcGIS returned invalid basemap metadata") from None
        if not isinstance(payload, dict) or payload.get("error"):
            raise UpstreamServiceError("ARCGIS_METADATA_INVALID", "ArcGIS returned invalid basemap metadata")
        tile_info = payload.get("tileInfo")
        tile_size = tile_info.get("rows") if isinstance(tile_info, dict) else expected_size
        if type(tile_size) is not int or tile_size != expected_size:
            raise UpstreamServiceError("ARCGIS_TILING_UNSUPPORTED", "ArcGIS returned an unsupported tile scheme")
        attribution = payload.get("copyrightText") or payload.get("attribution")
        if not isinstance(attribution, str) or not attribution.strip():
            raise UpstreamServiceError("ARCGIS_ATTRIBUTION_MISSING", "ArcGIS basemap metadata did not include attribution")
        styles[name] = {"style": style_name, "tile_size": tile_size,
                        "attribution": attribution[:2000]}
    return {"status": "ARCGIS_BASEMAP_AVAILABLE", "styles": styles}


def basemap_tile(api_key: str, style: str, level: int, row: int, column: int) -> bytes:
    if style not in {"satellite", "satellite-labels"}:
        raise UpstreamServiceError("BASEMAP_STYLE_INVALID", "Basemap style is not supported", 400)
    maximum_level = 23 if style == "satellite" else 22
    if any(type(value) is not int for value in (level, row, column)) or not 0 <= level <= maximum_level:
        raise UpstreamServiceError("TILE_COORDINATE_INVALID", "Basemap tile coordinates are outside their valid range", 400)
    limit = 2 ** level
    if not 0 <= row < limit or not 0 <= column < limit:
        raise UpstreamServiceError("TILE_COORDINATE_INVALID", "Basemap tile coordinates are outside their valid range", 400)
    tile_root = ARCGIS_IMAGERY_TILE if style == "satellite" else ARCGIS_HYBRID_TILE
    url = f"{tile_root}/{level}/{row}/{column}"
    timeout = httpx.Timeout(15.0, connect=5.0)
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=True) as client:
            with client.stream("GET", url, headers={"Authorization": "Bearer " + api_key,
                                                    "Accept": "image/png"}) as response:
                if response.status_code in (401, 403):
                    raise UpstreamServiceError("ARCGIS_KEY_REJECTED",
                                               "ArcGIS rejected the basemap key or its tile privilege", 424)
                if not 200 <= response.status_code < 300:
                    raise UpstreamServiceError("ARCGIS_TILE_FAILED",
                                               f"ArcGIS basemap tile failed (HTTP {response.status_code})", 502)
                if "image/png" not in response.headers.get("content-type", "").lower():
                    raise UpstreamServiceError("ARCGIS_TILE_INVALID", "ArcGIS returned a non-PNG tile", 502)
                chunks = bytearray()
                for chunk in response.iter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > MAX_TILE_BYTES:
                        raise UpstreamServiceError("ARCGIS_TILE_TOO_LARGE", "ArcGIS basemap tile exceeded its size limit", 502)
                if not chunks:
                    raise UpstreamServiceError("ARCGIS_TILE_EMPTY", "ArcGIS returned an empty tile", 502)
                return bytes(chunks)
    except UpstreamServiceError:
        raise
    except httpx.HTTPError:
        raise UpstreamServiceError("ARCGIS_UNAVAILABLE",
                                   "ArcGIS basemap tile is unavailable; switch to the schematic basemap") from None
