"""Copernicus Data Space Ecosystem Sentinel-1 burst adapter.

The adapter is deliberately independent from the ASF catalogue and transfer
modules. CDSE identifies a burst with an OData UUID, exchanges credentials
for a short-lived Keycloak token, and extracts the burst with an on-demand
POST. Redirects are handled explicitly because the service can move the POST
to a provider-owned download host; the bearer token is never sent to an
unallowlisted host and secrets are never persisted.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import threading
import time
from typing import Any
from urllib.parse import urljoin, urlsplit
from uuid import UUID

import httpx

from ..download_config import DownloadSettings


CDSE_TOKEN_URL = (
    "https://identity.dataspace.copernicus.eu/auth/realms/cdse/"
    "protocol/openid-connect/token"
)
CDSE_CLIENT_ID = "cdse-public"
CDSE_BURSTS_URL = "https://catalogue.dataspace.copernicus.eu/odata/v1/Bursts"
CDSE_ALLOWED_HOSTS = frozenset(
    {
        "identity.dataspace.copernicus.eu",
        "catalogue.dataspace.copernicus.eu",
        "download.dataspace.copernicus.eu",
        "zipper.dataspace.copernicus.eu",
    }
)
CDSE_TRUSTED_DOMAIN = "dataspace.copernicus.eu"
CDSE_JSON_CONTENT_TYPES = frozenset({"application/json", "application/problem+json"})
CDSE_ARCHIVE_CONTENT_TYPES = frozenset(
    {
        "application/zip",
        "application/octet-stream",
        "application/x-zip-compressed",
        "binary/octet-stream",
    }
)
_DIRECTIONS = frozenset({"ASCENDING", "DESCENDING"})
_POLARIZATIONS = frozenset({"VV", "VH", "HH", "HV"})
_SWATHES = frozenset({"IW1", "IW2", "IW3", "EW1", "EW2", "EW3", "EW4", "EW5"})


def _is_trusted_cdse_host(host: str | None) -> bool:
    normalized = (host or "").lower().rstrip(".")
    return (normalized in CDSE_ALLOWED_HOSTS or normalized == CDSE_TRUSTED_DOMAIN
            or normalized.endswith("." + CDSE_TRUSTED_DOMAIN))


class CdseError(RuntimeError):
    """Safe provider error suitable for a local receipt."""

    def __init__(self, message: str, *, reason_code: str, http_status: int | None = None,
                 host: str | None = None, stage: str | None = None):
        super().__init__(message)
        self.reason_code = reason_code
        self.http_status = http_status
        self.host = host
        self.stage = stage

    def safe_details(self) -> dict[str, Any]:
        details: dict[str, Any] = {"reason_code": self.reason_code, "http_status": None}
        if isinstance(self.http_status, int) and 100 <= self.http_status <= 599:
            details["http_status"] = self.http_status
        if _is_trusted_cdse_host(self.host):
            details["auth_host"] = self.host
        if self.stage in {"CDSE_TOKEN", "CDSE_CATALOGUE", "CDSE_BURST"}:
            details["auth_stage"] = self.stage
        return details


class CdseAuthenticationError(CdseError):
    """The CDSE token or the authorized burst request was rejected."""


class CdseProtocolError(CdseError):
    """CDSE returned an invalid or unsupported response."""


@dataclass(repr=False, frozen=True)
class CdseCredentials:
    """Credentials kept in memory only; ``repr`` never exposes secrets."""

    token: str | None = None
    username: str | None = None
    password: str | None = None

    @property
    def mode(self) -> str:
        if self.token:
            return "TOKEN"
        if self.username and self.password:
            return "USERNAME_PASSWORD"
        return "MISSING"

    @classmethod
    def from_environment(cls) -> "CdseCredentials":
        return cls(
            token=os.environ.get("CDSE_ACCESS_TOKEN"),
            username=os.environ.get("CDSE_USERNAME"),
            password=os.environ.get("CDSE_PASSWORD"),
        )


@dataclass(frozen=True)
class CdseBurst:
    """Validated fields needed to select a CDSE burst without guessing its ID."""

    id: str
    name: str
    parent_product_name: str
    platform_serial_identifier: str
    burst_id: int
    absolute_burst_id: int | None
    swath_identifier: str
    polarisation_channels: str
    orbit_direction: str | None
    relative_orbit_number: int | None
    content_start: datetime
    content_end: datetime

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "CdseBurst":
        required = ("Id", "Name", "ParentProductName", "PlatformSerialIdentifier",
                    "BurstId", "SwathIdentifier", "PolarisationChannels")
        if not isinstance(record, dict) or any(
            key not in record or record[key] is None or record[key] == "" for key in required
        ):
            raise CdseProtocolError("CDSE burst record is missing required identity fields",
                                    reason_code="CDSE_INVALID_BURST_METADATA", stage="CDSE_CATALOGUE")
        try:
            UUID(str(record["Id"]))
            burst_id = _strict_int(record["BurstId"], "BurstId", minimum=1)
            absolute = (None if record.get("AbsoluteBurstId") is None else
                        _strict_int(record["AbsoluteBurstId"], "AbsoluteBurstId", minimum=1))
            relative = (None if record.get("RelativeOrbitNumber") is None else
                        _strict_int(record["RelativeOrbitNumber"], "RelativeOrbitNumber", minimum=1, maximum=175))
        except (TypeError, ValueError):
            raise CdseProtocolError("CDSE burst record has invalid identity values",
                                    reason_code="CDSE_INVALID_BURST_METADATA", stage="CDSE_CATALOGUE") from None

        swath = str(record["SwathIdentifier"]).upper()
        polarization = str(record["PolarisationChannels"]).upper()
        platform = str(record["PlatformSerialIdentifier"]).upper()
        direction = record.get("OrbitDirection")
        direction = None if direction is None else str(direction).upper()
        if swath not in _SWATHES or polarization not in _POLARIZATIONS or platform not in {"A", "B", "C", "D"}:
            raise CdseProtocolError("CDSE burst record has unsupported mode, platform or polarization",
                                    reason_code="CDSE_INVALID_BURST_METADATA", stage="CDSE_CATALOGUE")
        if direction is not None and direction not in _DIRECTIONS:
            raise CdseProtocolError("CDSE burst record has invalid orbit direction",
                                    reason_code="CDSE_INVALID_BURST_METADATA", stage="CDSE_CATALOGUE")
        content_date = record.get("ContentDate")
        if not isinstance(content_date, dict):
            raise CdseProtocolError("CDSE burst record has incomplete acquisition times",
                                    reason_code="CDSE_INVALID_BURST_METADATA", stage="CDSE_CATALOGUE")
        start = _parse_datetime(content_date.get("Start"))
        end = _parse_datetime(content_date.get("End"))
        if start is None or end is None or start >= end:
            raise CdseProtocolError("CDSE burst record has incomplete or inverted acquisition times",
                                    reason_code="CDSE_INVALID_BURST_METADATA", stage="CDSE_CATALOGUE")
        return cls(
            id=str(record["Id"]), name=str(record["Name"]),
            parent_product_name=str(record["ParentProductName"]),
            platform_serial_identifier=platform, burst_id=burst_id,
            absolute_burst_id=absolute, swath_identifier=swath,
            polarisation_channels=polarization, orbit_direction=direction,
            relative_orbit_number=relative,
            content_start=start,
            content_end=end,
        )

    def model_dump(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "parent_product_name": self.parent_product_name,
            "platform_serial_identifier": self.platform_serial_identifier, "burst_id": self.burst_id,
            "absolute_burst_id": self.absolute_burst_id, "swath_identifier": self.swath_identifier,
            "polarisation_channels": self.polarisation_channels, "orbit_direction": self.orbit_direction,
            "relative_orbit_number": self.relative_orbit_number,
            "content_start": self.content_start.isoformat(),
            "content_end": self.content_end.isoformat(),
        }


def _strict_int(value: Any, name: str, *, minimum: int, maximum: int = 2_147_483_647) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer in the supported range")
    return value


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise CdseProtocolError("CDSE burst record has invalid acquisition time",
                                reason_code="CDSE_INVALID_BURST_METADATA", stage="CDSE_CATALOGUE") from None
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise CdseProtocolError("CDSE acquisition time must include an explicit UTC offset",
                                reason_code="CDSE_INVALID_BURST_METADATA", stage="CDSE_CATALOGUE")
    return parsed.astimezone(timezone.utc)


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _geography_clause(geojson: dict[str, Any]) -> str:
    from ..aoi import parse_footprint

    if not isinstance(geojson, dict):
        raise ValueError("CDSE AOI must be a Polygon or MultiPolygon GeoJSON geometry")
    geometry = geojson.get("geometry") if geojson.get("type") == "Feature" else geojson
    if not isinstance(geometry, dict):
        raise ValueError("CDSE AOI must be a Polygon or MultiPolygon GeoJSON geometry")
    shape = parse_footprint(geometry)
    return f"OData.CSC.Intersects(area=geography'SRID=4326;{shape.wkt}')"


def _validate_uuid(value: str) -> str:
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("CDSE burst id must be a UUID") from None


def _validate_url(url: str) -> None:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if (parsed.scheme != "https" or not _is_trusted_cdse_host(host)
            or parsed.port not in (None, 443) or parsed.username or parsed.password
            or parsed.fragment):
        display_host = host if host and host.isascii() else "unknown"
        raise CdseProtocolError(
            f"CDSE returned an HTTPS redirect to untrusted host {display_host}",
            reason_code="CDSE_REDIRECT_NOT_ALLOWED", host=host,
                                stage="CDSE_BURST")


def _content_type(response: httpx.Response) -> str:
    return response.headers.get("content-type", "").split(";", 1)[0].strip().lower()


def _response_json(response: httpx.Response, raw: bytes, *, stage: str) -> dict[str, Any]:
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise CdseProtocolError("CDSE returned invalid JSON", reason_code="CDSE_INVALID_JSON",
                                http_status=response.status_code, host=response.request.url.host,
                                stage=stage) from None
    if not isinstance(value, dict):
        raise CdseProtocolError("CDSE returned a non-object JSON response",
                                reason_code="CDSE_INVALID_JSON", http_status=response.status_code,
                                host=response.request.url.host, stage=stage)
    return value


class CdseClient:
    """Explicit CDSE catalog/on-demand client; it never silently falls back."""

    def __init__(self, *, client: httpx.Client | None = None,
                 credentials: CdseCredentials | None = None,
                 settings: DownloadSettings | None = None,
                 max_response_bytes: int = 8 * 1024 * 1024,
                 max_redirects: int = 4):
        self.settings = settings or DownloadSettings()
        self.credentials = credentials or CdseCredentials.from_environment()
        self.max_response_bytes = max_response_bytes
        self.max_redirects = max_redirects
        self._owned = client is None
        timeout = httpx.Timeout(self.settings.read_timeout_s, connect=self.settings.connect_timeout_s)
        self.client = client or httpx.Client(follow_redirects=False, trust_env=True, timeout=timeout)
        self.request_count = 0
        self._request_lock = threading.Lock()

    def _new_deadline(self) -> float:
        return time.monotonic() + self.settings.deadline_s

    def _timeout(self, deadline: float, *, stage: str) -> httpx.Timeout:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise CdseError("CDSE operation deadline exceeded", reason_code="CDSE_DEADLINE_EXCEEDED",
                            stage=stage)
        return httpx.Timeout(
            connect=min(self.settings.connect_timeout_s, remaining),
            read=min(self.settings.read_timeout_s, remaining),
            write=min(self.settings.read_timeout_s, remaining),
            pool=min(self.settings.connect_timeout_s, remaining),
        )

    def _claim_request(self, deadline: float, *, url: str, stage: str) -> httpx.Timeout:
        timeout = self._timeout(deadline, stage=stage)
        with self._request_lock:
            if self.request_count >= self.settings.max_requests:
                raise CdseError("CDSE request budget exceeded", reason_code="CDSE_REQUEST_BUDGET",
                                host=urlsplit(url).hostname, stage=stage)
            self.request_count += 1
        return timeout

    def _read_body(self, response: httpx.Response, *, max_bytes: int, deadline: float,
                   stage: str) -> bytes:
        body = bytearray()
        for chunk in response.iter_bytes():
            if time.monotonic() > deadline:
                raise CdseError("CDSE operation deadline exceeded while receiving response",
                                reason_code="CDSE_DEADLINE_EXCEEDED", http_status=response.status_code,
                                host=response.request.url.host, stage=stage)
            if len(body) + len(chunk) > max_bytes:
                raise CdseProtocolError("CDSE response exceeds the configured byte limit",
                                        reason_code="CDSE_RESPONSE_TOO_LARGE", http_status=response.status_code,
                                        host=response.request.url.host, stage=stage)
            body.extend(chunk)
        if time.monotonic() > deadline:
            raise CdseError("CDSE operation deadline exceeded while receiving response",
                            reason_code="CDSE_DEADLINE_EXCEEDED", http_status=response.status_code,
                            host=response.request.url.host, stage=stage)
        return bytes(body)

    def _request_json(self, method: str, url: str, *, deadline: float, stage: str,
                      params: dict[str, Any] | None = None,
                      data: dict[str, str] | None = None) -> dict[str, Any]:
        _validate_url(url)
        timeout = self._claim_request(deadline, url=url, stage=stage)
        with self.client.stream(method, url, params=params, data=data,
                                follow_redirects=False, timeout=timeout) as response:
            if response.status_code in {400, 401, 403} and stage == "CDSE_TOKEN":
                raise CdseAuthenticationError("CDSE rejected the local credentials",
                                              reason_code="CDSE_INVALID_CREDENTIALS",
                                              http_status=response.status_code,
                                              host=response.request.url.host, stage=stage)
            if response.status_code == 401:
                raise CdseAuthenticationError("CDSE catalogue authorization failed",
                                              reason_code="CDSE_AUTH_REQUIRED", http_status=401,
                                              host=response.request.url.host, stage=stage)
            if response.status_code == 404 and stage == "CDSE_CATALOGUE":
                raise CdseError("CDSE burst was not found", reason_code="CDSE_BURST_NOT_FOUND",
                                http_status=404, host=response.request.url.host, stage=stage)
            if response.status_code != 200:
                reason = "CDSE_TOKEN_ERROR" if stage == "CDSE_TOKEN" else "CDSE_CATALOGUE_ERROR"
                label = "token endpoint" if stage == "CDSE_TOKEN" else "catalogue"
                raise CdseError(f"CDSE {label} returned HTTP {response.status_code}",
                                reason_code=reason, http_status=response.status_code,
                                host=response.request.url.host, stage=stage)
            if _content_type(response) not in CDSE_JSON_CONTENT_TYPES:
                raise CdseProtocolError("CDSE response is not JSON", reason_code="CDSE_INVALID_CONTENT_TYPE",
                                        http_status=response.status_code, host=response.request.url.host,
                                        stage=stage)
            raw = self._read_body(response, max_bytes=self.max_response_bytes,
                                  deadline=deadline, stage=stage)
            return _response_json(response, raw, stage=stage)

    def close(self) -> None:
        if self._owned:
            self.client.close()

    def __enter__(self) -> "CdseClient":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def _get_json(self, url: str, *, params: dict[str, Any] | None = None,
                  stage: str = "CDSE_CATALOGUE", deadline: float | None = None) -> dict[str, Any]:
        return self._request_json("GET", url, params=params,
                                  deadline=deadline if deadline is not None else self._new_deadline(),
                                  stage=stage)

    def get_burst(self, burst_id: str, *, _deadline: float | None = None) -> CdseBurst:
        burst_uuid = _validate_uuid(burst_id)
        record = self._get_json(f"{CDSE_BURSTS_URL}({burst_uuid})", deadline=_deadline)
        return CdseBurst.from_record(record)

    def search_bursts(self, *, parent_product_name: str | None = None,
                      start: datetime | None = None, end: datetime | None = None,
                      polarization: str | None = None, swath: str | None = None,
                      orbit_direction: str | None = None, platform: str | None = None,
                      relative_orbit: int | None = None, burst_id: int | None = None,
                      absolute_burst_id: int | None = None, aoi: dict[str, Any] | None = None,
                      top: int = 100) -> list[CdseBurst]:
        """Search public CDSE burst metadata; no credentials are needed."""
        if not 1 <= top <= 10000:
            raise ValueError("CDSE search top must be between 1 and 10000")
        clauses: list[str] = []
        if parent_product_name:
            clauses.append(f"ParentProductName eq {_quote(parent_product_name)}")
        if aoi is not None:
            clauses.append(_geography_clause(aoi))
        if start:
            clauses.append(f"ContentDate/Start ge {start.isoformat().replace('+00:00', 'Z')}")
        if end:
            clauses.append(f"ContentDate/Start lt {end.isoformat().replace('+00:00', 'Z')}")
        if polarization:
            polarization = polarization.upper()
            if polarization not in _POLARIZATIONS:
                raise ValueError("Unsupported CDSE polarization")
            clauses.append(f"PolarisationChannels eq {_quote(polarization)}")
        if swath:
            swath = swath.upper()
            if swath not in _SWATHES:
                raise ValueError("Unsupported CDSE swath")
            clauses.append(f"SwathIdentifier eq {_quote(swath)}")
        if orbit_direction:
            orbit_direction = orbit_direction.upper()
            if orbit_direction not in _DIRECTIONS:
                raise ValueError("CDSE orbit direction must be ASCENDING or DESCENDING")
            clauses.append(f"OrbitDirection eq {_quote(orbit_direction)}")
        if platform:
            platform = platform.upper().removeprefix("S1")
            if platform not in {"A", "B", "C", "D"}:
                raise ValueError("Unsupported CDSE platform")
            clauses.append(f"PlatformSerialIdentifier eq {_quote(platform)}")
        for name, value in (("RelativeOrbitNumber", relative_orbit), ("BurstId", burst_id),
                            ("AbsoluteBurstId", absolute_burst_id)):
            if value is not None:
                if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                    raise ValueError(f"{name} must be a positive integer")
                clauses.append(f"{name} eq {value}")
        # CDSE caps one OData page at 1000; `top` is the bounded total desired.
        params: dict[str, Any] = {"$top": min(top, 1000), "$orderby": "ContentDate/Start asc"}
        if clauses:
            params["$filter"] = " and ".join(clauses)
        deadline = self._new_deadline()
        payload = self._get_json(CDSE_BURSTS_URL, params=params, deadline=deadline)
        results: list[CdseBurst] = []
        while True:
            values = payload.get("value")
            if not isinstance(values, list):
                raise CdseProtocolError("CDSE catalogue response has no value list",
                                        reason_code="CDSE_INVALID_CATALOGUE_RESPONSE", stage="CDSE_CATALOGUE")
            results.extend(CdseBurst.from_record(item) for item in values[:max(0, top - len(results))])
            next_link = payload.get("@odata.nextLink") or payload.get("odata.nextLink")
            if len(results) >= top or not next_link:
                break
            if not isinstance(next_link, str):
                raise CdseProtocolError("CDSE catalogue nextLink is invalid",
                                        reason_code="CDSE_INVALID_CATALOGUE_RESPONSE", stage="CDSE_CATALOGUE")
            next_url = urljoin(CDSE_BURSTS_URL, next_link)
            _validate_url(next_url)
            payload = self._get_json(next_url, deadline=deadline)
        return results

    def access_token(self, *, _deadline: float | None = None) -> str:
        """Exchange local username/password for a CDSE token in memory."""
        if self.credentials.token:
            return self.credentials.token
        if not (self.credentials.username and self.credentials.password):
            raise CdseAuthenticationError("CDSE credentials are not configured",
                                          reason_code="CDSE_AUTH_REQUIRED", host=urlsplit(CDSE_TOKEN_URL).hostname,
                                          stage="CDSE_TOKEN")
        payload = self._request_json(
            "POST", CDSE_TOKEN_URL,
            data={"client_id": CDSE_CLIENT_ID, "username": self.credentials.username,
                  "password": self.credentials.password, "grant_type": "password"},
            deadline=_deadline if _deadline is not None else self._new_deadline(),
            stage="CDSE_TOKEN",
        )
        token = payload.get("access_token")
        if not isinstance(token, str) or not token:
            raise CdseProtocolError("CDSE token response has no access token",
                                    reason_code="CDSE_TOKEN_MISSING", http_status=200,
                                    host=urlsplit(CDSE_TOKEN_URL).hostname, stage="CDSE_TOKEN")
        return token

    def download_burst(self, burst_id: str, output: Path, *, validate_catalogue: bool = True) -> dict[str, Any]:
        """Extract one CDSE burst ZIP using a manually authenticated redirect chain."""
        deadline = self._new_deadline()
        burst_uuid = _validate_uuid(burst_id)
        if validate_catalogue:
            self.get_burst(burst_uuid, _deadline=deadline)
        token = self.access_token(_deadline=deadline)
        return self._download_authenticated_burst(burst_uuid, output, token, deadline=deadline)

    def download_orbit_pair(self, ascending_id: str, descending_id: str,
                            output_dir: Path) -> dict[str, Any]:
        """Download two explicitly selected, matching-mode ASC/DESC bursts."""
        deadline = self._new_deadline()
        ascending_id, descending_id = _validate_uuid(ascending_id), _validate_uuid(descending_id)
        if ascending_id == descending_id:
            raise ValueError("ASCENDING and DESCENDING burst UUIDs must differ")
        ascending = self.get_burst(ascending_id, _deadline=deadline)
        descending = self.get_burst(descending_id, _deadline=deadline)
        if ascending.orbit_direction != "ASCENDING" or descending.orbit_direction != "DESCENDING":
            raise CdseProtocolError("Selected UUIDs do not match the requested orbit directions",
                                    reason_code="CDSE_PAIR_DIRECTION_MISMATCH", stage="CDSE_CATALOGUE")
        if (ascending.swath_identifier != descending.swath_identifier
                or ascending.polarisation_channels != descending.polarisation_channels):
            raise CdseProtocolError("Selected orbit pair must use the same swath and polarization",
                                    reason_code="CDSE_PAIR_MODE_MISMATCH", stage="CDSE_CATALOGUE")
        output_dir = Path(output_dir)
        if output_dir.is_symlink():
            raise CdseError("CDSE pair output directory symlink is not allowed",
                            reason_code="CDSE_OUTPUT_INVALID", stage="CDSE_BURST")
        output_dir.mkdir(parents=True, exist_ok=True)
        free_bytes = shutil.disk_usage(output_dir).free
        pair_bound = 2 * min(self.settings.max_archive_bytes, self.settings.max_transfer_bytes)
        required_bytes = pair_bound + self.settings.reserve_free_bytes
        if free_bytes < required_bytes:
            raise CdseError("Insufficient free space for the configured two-burst upper bound",
                            reason_code="CDSE_DISK_PREFLIGHT_FAILED", stage="CDSE_BURST")
        targets = [(ascending, output_dir / f"ASC-{ascending.id}.zip"),
                   (descending, output_dir / f"DESC-{descending.id}.zip")]
        if any(path.exists() or path.is_symlink() for _, path in targets):
            raise CdseError("A pair output already exists; choose a new output directory",
                            reason_code="CDSE_OUTPUT_EXISTS", stage="CDSE_BURST")
        token = self.access_token(_deadline=deadline)
        items = []
        for burst, path in targets:
            try:
                result = self._download_authenticated_burst(burst.id, path, token, deadline=deadline)
                items.append({"direction": burst.orbit_direction, **result})
            except (CdseError, OSError, httpx.HTTPError) as exc:
                # A shared operation deadline is global to the pair, not a
                # recoverable per-burst failure. Returning PARTIAL/FAILED here
                # would hide that the pair operation exceeded its contract.
                if isinstance(exc, CdseError) and exc.reason_code == "CDSE_DEADLINE_EXCEEDED":
                    raise
                reason = exc.reason_code if isinstance(exc, CdseError) else "CDSE_TRANSPORT_OR_IO_ERROR"
                items.append({"direction": burst.orbit_direction, "burst_id": burst.id,
                              "status": "FAILED", "reason_code": reason})
        successes = sum(item["status"] == "CDSE_BURST_ARCHIVE_RECEIVED" for item in items)
        status = "CDSE_ORBIT_PAIR_RECEIVED" if successes == 2 else (
            "CDSE_ORBIT_PAIR_PARTIAL" if successes else "CDSE_ORBIT_PAIR_FAILED")
        return {"status": status, "provider": "CDSE", "items": items,
                "credential_mode": self.credentials.mode, "request_count": self.request_count,
                "disk_preflight": {"free_bytes": free_bytes, "required_additional_bytes": required_bytes,
                                   "sufficient": True},
                "note": "Explicit two-burst download only; spatial/temporal InSAR compatibility is not established."}

    def _download_authenticated_burst(self, burst_uuid: str, output: Path, token: str,
                                     *, deadline: float | None = None) -> dict[str, Any]:
        deadline = deadline if deadline is not None else self._new_deadline()
        output = Path(output)
        if output.is_symlink():
            raise CdseError("CDSE output symlink is not allowed", reason_code="CDSE_OUTPUT_INVALID",
                            stage="CDSE_BURST")
        output = output.resolve()
        if output.exists():
            raise CdseError("CDSE output already exists; choose a new path",
                            reason_code="CDSE_OUTPUT_EXISTS", stage="CDSE_BURST")
        output.parent.mkdir(parents=True, exist_ok=True)
        required_bytes = min(self.settings.max_archive_bytes, self.settings.max_transfer_bytes) + self.settings.reserve_free_bytes
        free_bytes = shutil.disk_usage(output.parent).free
        if free_bytes < required_bytes:
            raise CdseError("Insufficient free space for the configured burst upper bound",
                            reason_code="CDSE_DISK_PREFLIGHT_FAILED", stage="CDSE_BURST")
        temp = output.with_name(output.name + ".part")
        try:
            stream = temp.open("xb")
        except FileExistsError:
            raise CdseError("A partial or active CDSE transfer already owns this output path",
                            reason_code="CDSE_OUTPUT_PARTIAL_EXISTS", stage="CDSE_BURST") from None
        current = f"{CDSE_BURSTS_URL}({burst_uuid})/$value"
        redirects = 0
        try:
            with stream:
                while True:
                    _validate_url(current)
                    timeout = self._claim_request(deadline, url=current, stage="CDSE_BURST")
                    with self.client.stream(
                        "POST", current,
                        headers={"Authorization": f"Bearer {token}", "Accept": "application/zip"},
                        follow_redirects=False,
                        timeout=timeout,
                    ) as response:
                        if time.monotonic() > deadline:
                            raise CdseError("CDSE operation deadline exceeded",
                                            reason_code="CDSE_DEADLINE_EXCEEDED", http_status=response.status_code,
                                            host=response.request.url.host, stage="CDSE_BURST")
                        if response.status_code in {301, 302, 303, 307, 308}:
                            if redirects >= self.max_redirects:
                                raise CdseError("CDSE returned too many redirects", reason_code="CDSE_REDIRECT_LIMIT",
                                                host=response.request.url.host, stage="CDSE_BURST")
                            location = response.headers.get("location")
                            if not location:
                                raise CdseProtocolError("CDSE redirect has no Location header",
                                                        reason_code="CDSE_REDIRECT_INVALID", host=response.request.url.host,
                                                        stage="CDSE_BURST")
                            current = urljoin(current, location)
                            redirects += 1
                            continue
                        if response.status_code in {401, 403}:
                            raise CdseAuthenticationError("CDSE rejected the burst access token",
                                                          reason_code="CDSE_AUTH_REQUIRED", http_status=response.status_code,
                                                          host=response.request.url.host, stage="CDSE_BURST")
                        if response.status_code != 200:
                            raise CdseError(f"CDSE burst endpoint returned HTTP {response.status_code}",
                                            reason_code="CDSE_BURST_ERROR", http_status=response.status_code,
                                            host=response.request.url.host, stage="CDSE_BURST")
                        content_type = _content_type(response)
                        if content_type not in CDSE_ARCHIVE_CONTENT_TYPES:
                            raise CdseProtocolError("CDSE burst response is not a ZIP-compatible object",
                                                    reason_code="CDSE_INVALID_CONTENT_TYPE", http_status=200,
                                                    host=response.request.url.host, stage="CDSE_BURST")
                        declared = response.headers.get("content-length")
                        if declared is not None:
                            try:
                                declared_bytes = int(declared)
                            except ValueError:
                                raise CdseProtocolError("CDSE returned an invalid Content-Length",
                                                        reason_code="CDSE_INVALID_CONTENT_LENGTH", http_status=200,
                                                        host=response.request.url.host, stage="CDSE_BURST") from None
                            if declared_bytes < 0 or declared_bytes > self.settings.max_archive_bytes:
                                raise CdseError("CDSE burst exceeds the configured archive limit",
                                                reason_code="CDSE_ARCHIVE_TOO_LARGE", http_status=200,
                                                host=response.request.url.host, stage="CDSE_BURST")
                        digest = hashlib.sha256()
                        total = 0
                        first = b""
                        for block in response.iter_bytes(1024 * 1024):
                            if time.monotonic() > deadline:
                                raise CdseError("CDSE operation deadline exceeded while receiving archive",
                                                reason_code="CDSE_DEADLINE_EXCEEDED", http_status=200,
                                                host=response.request.url.host, stage="CDSE_BURST")
                            if not block:
                                continue
                            if not first:
                                first = block[:4]
                            total += len(block)
                            if total > self.settings.max_archive_bytes or total > self.settings.max_transfer_bytes:
                                raise CdseError("CDSE burst exceeded the configured byte limit",
                                                reason_code="CDSE_ARCHIVE_TOO_LARGE", http_status=200,
                                                host=response.request.url.host, stage="CDSE_BURST")
                            stream.write(block)
                            digest.update(block)
                        if first not in {b"PK\x03\x04", b"PK\x05\x06"}:
                            raise CdseProtocolError("CDSE response is not a ZIP archive",
                                                    reason_code="CDSE_NOT_ZIP", http_status=200,
                                                    host=response.request.url.host, stage="CDSE_BURST")
                        break
                stream.flush()
                os.fsync(stream.fileno())
            try:
                # A same-directory hard link publishes atomically and fails if another writer won.
                os.link(temp, output)
            except FileExistsError:
                raise CdseError("CDSE output was created by another writer",
                                reason_code="CDSE_OUTPUT_EXISTS", stage="CDSE_BURST") from None
            temp.unlink()
        finally:
            temp.unlink(missing_ok=True)
        return {
            "status": "CDSE_BURST_ARCHIVE_RECEIVED", "provider": "CDSE", "burst_id": burst_uuid,
            "path": str(output), "bytes": total, "sha256": digest.hexdigest(),
            "redirect_count": redirects, "request_count": self.request_count,
            "credential_mode": self.credentials.mode,
            "integrity_scope": "LOCAL_SHA256_AND_ZIP_MAGIC_NOT_PROVIDER_SIGNATURE",
        }


IMPLEMENTED = True
TODO_ID = "P4.2"
