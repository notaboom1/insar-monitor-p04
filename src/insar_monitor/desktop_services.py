"""Bounded, secret-safe upstream calls for the Native Desktop settings and basemap."""
from __future__ import annotations

import json

import httpx


EARTHDATA_OAUTH_URL = "https://urs.earthdata.nasa.gov/oauth/tokens/user"
ARCGIS_BASE = "https://static-map-tiles-api.arcgis.com/arcgis/rest/services/static-basemap-tiles-service/v1"
ARCGIS_HYBRID_METADATA = ARCGIS_BASE + "/open/hybrid/detail/static"
ARCGIS_HYBRID_TILE = ARCGIS_BASE + "/open/hybrid/detail/static/tile"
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
    return {"status": "EDL_TOKEN_VALID", "burst_cookie_ready": False,
            "warning": "Bearer token validation does not establish the asf-urs cookie required by the current SLC BURST extractor."}


def basemap_metadata(api_key: str) -> dict[str, object]:
    timeout = httpx.Timeout(15.0, connect=5.0)
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=True) as client:
            response = client.get(ARCGIS_HYBRID_METADATA, params={"f": "json"},
                                  headers={"Authorization": "Bearer " + api_key, "Accept": "application/json"})
    except httpx.HTTPError:
        raise UpstreamServiceError("ARCGIS_UNAVAILABLE",
                                   "Could not reach ArcGIS Static Basemap Tiles. Check the network and try again") from None
    if response.status_code in (401, 403):
        raise UpstreamServiceError("ARCGIS_KEY_REJECTED",
                                   "ArcGIS rejected this key or it lacks Static Basemap Tiles access", 422)
    if not 200 <= response.status_code < 300:
        raise UpstreamServiceError("ARCGIS_CHECK_FAILED",
                                   f"ArcGIS basemap check failed (HTTP {response.status_code})")
    if len(response.content) > MAX_METADATA_BYTES:
        raise UpstreamServiceError("ARCGIS_METADATA_TOO_LARGE", "ArcGIS style metadata exceeded its size limit")
    try:
        payload = response.json()
    except (json.JSONDecodeError, ValueError):
        raise UpstreamServiceError("ARCGIS_METADATA_INVALID", "ArcGIS returned invalid style metadata") from None
    if not isinstance(payload, dict) or payload.get("error"):
        raise UpstreamServiceError("ARCGIS_METADATA_INVALID", "ArcGIS returned invalid style metadata")
    attribution = payload.get("copyrightText")
    if not isinstance(attribution, str) or not attribution.strip():
        attribution = "Map data © OpenStreetMap contributors, Microsoft, Esri Community Maps contributors; map layer by Esri"
    return {"status": "ARCGIS_BASEMAP_AVAILABLE", "style": "open/hybrid/detail",
            "attribution": attribution[:2000]}


def basemap_tile(api_key: str, level: int, row: int, column: int) -> bytes:
    if any(type(value) is not int for value in (level, row, column)) or not 0 <= level <= 21:
        raise UpstreamServiceError("TILE_COORDINATE_INVALID", "Basemap tile coordinates are outside their valid range", 400)
    limit = 2 ** level
    if not 0 <= row < limit or not 0 <= column < limit:
        raise UpstreamServiceError("TILE_COORDINATE_INVALID", "Basemap tile coordinates are outside their valid range", 400)
    url = f"{ARCGIS_HYBRID_TILE}/{level}/{row}/{column}"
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
