from __future__ import annotations

from datetime import datetime, timezone, timedelta
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .aoi import buffered_control_points, parse_aoi, parse_footprint
from .config import StackPolicy

Direction = Literal["ASCENDING", "DESCENDING"]
Polarization = Literal["VV", "VH", "HH", "HV"]
SentinelPlatform = Literal["Sentinel-1A", "Sentinel-1B", "Sentinel-1C", "Sentinel-1D"]
IWSubswath = Literal["IW1", "IW2", "IW3"]


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    aoi: dict[str, Any] | None = None
    control_points: list[list[float]] | None = None
    control_point_buffer_m: float | None = Field(default=None, gt=0, le=30000)
    start: datetime
    end: datetime
    platforms: list[SentinelPlatform] = Field(
        default_factory=lambda: ["Sentinel-1A", "Sentinel-1B", "Sentinel-1C", "Sentinel-1D"], min_length=1)
    relative_orbit: int | None = Field(default=None, ge=1, le=175)
    relative_orbits: dict[Direction, int | list[int]] | None = None
    frame_number: int | None = Field(default=None, ge=0, le=7200, strict=True)
    frame_numbers: list[int] | None = Field(default=None, min_length=1, max_length=7201)
    group_id: str | None = Field(default=None, pattern=r"^[A-Z0-9_]{1,100}$")
    subswaths: list[IWSubswath] = Field(default_factory=lambda: ["IW1", "IW2", "IW3"], min_length=1)
    polarization: Polarization = "VV"
    slc_polarization: Literal["ANY", "VV", "VH", "HH", "HV", "VV+VH", "HH+HV"] | None = None
    directions: list[Direction] = Field(default_factory=lambda: ["ASCENDING", "DESCENDING"], min_length=1)
    reference_buffer_m: float = Field(default=5000, ge=0, le=30000)
    max_products: int = Field(default=20000, ge=1, le=100000)
    stack_policy: StackPolicy = Field(default_factory=StackPolicy)

    @model_validator(mode="before")
    @classmethod
    def convenient_inputs(cls, value):
        if not isinstance(value, dict):
            return value
        value = dict(value)
        points = value.get("control_points")
        if points is not None:
            point_buffer = value.get("control_point_buffer_m")
            if point_buffer is None:
                if value.get("aoi") is not None:
                    raise ValueError("Control-point AOI with aoi requires control_point_buffer_m provenance")
                point_buffer = value.pop("reference_buffer_m", 5000)
                value["reference_buffer_m"] = 0
            else:
                value.setdefault("reference_buffer_m", 0)
            expected_aoi = buffered_control_points(points, point_buffer)
            supplied_aoi = value.get("aoi")
            if supplied_aoi is None:
                value["aoi"] = expected_aoi
            elif not parse_aoi(supplied_aoi).equals(parse_aoi(expected_aoi)):
                raise ValueError("aoi does not match the supplied control points and metric buffer")
            value["control_point_buffer_m"] = point_buffer
        elif value.get("control_point_buffer_m") is not None:
            raise ValueError("control_point_buffer_m requires control_points")
        if "orbit_direction" in value:
            direction = value.pop("orbit_direction")
            if "directions" in value:
                raise ValueError("Use orbit_direction OR directions, not both")
            if direction not in {"ASCENDING", "DESCENDING", "BOTH"}:
                raise ValueError("orbit_direction must be ASCENDING, DESCENDING or BOTH")
            value["directions"] = ["ASCENDING", "DESCENDING"] if direction == "BOTH" else [direction]
        # Date-only input means inclusive UTC calendar dates. Explicit timestamps remain [start,end).
        for field in ("start", "end"):
            raw = value.get(field)
            if isinstance(raw, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
                dt = datetime.fromisoformat(raw).replace(tzinfo=timezone.utc)
                try:
                    value[field] = dt + (timedelta(days=1) if field == "end" else timedelta())
                except OverflowError as exc:
                    raise ValueError("Calendar end date exceeds the supported datetime range") from exc
        return value

    @field_validator("aoi")
    @classmethod
    def valid_aoi(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return value
        parse_aoi(value)
        return value

    @field_validator("frame_numbers", mode="before")
    @classmethod
    def valid_frames(cls, value):
        if value is not None and (not isinstance(value, list) or any(type(n) is not int or not 0 <= n <= 7200 for n in value) or len(set(value)) != len(value)):
            raise ValueError("Frame numbers must be unique integers from 0 to 7200")
        return value

    @field_validator("relative_orbits", mode="before")
    @classmethod
    def valid_orbit_input(cls, value):
        if value is None or not isinstance(value, dict):
            return value
        for item in value.values():
            group = item if isinstance(item, list) else [item]
            if any(isinstance(n, bool) for n in group):
                raise ValueError("Relative orbits must be integers")
        return value

    @field_validator("start", "end")
    @classmethod
    def utc_dates(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Use timezone-aware UTC timestamps, e.g. 2020-01-01T00:00:00Z")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def check_period(self) -> "SearchRequest":
        if self.aoi is None:
            raise ValueError("Supply a polygon/BBOX AOI or buffered control points")
        if self.control_points is not None and self.control_point_buffer_m is None:
            raise ValueError("Control-point searches require a metric control_point_buffer_m")
        if self.end <= self.start:
            raise ValueError("end must be after start; the interval is [start, end)")
        if len(set(self.directions)) != len(self.directions):
            raise ValueError("Duplicate orbit directions")
        if len(set(self.platforms)) != len(self.platforms):
            raise ValueError("Duplicate Sentinel-1 platforms")
        if self.relative_orbits is not None:
            if self.relative_orbit is not None or set(self.relative_orbits) != set(self.directions):
                raise ValueError("Supply relative orbits for each requested direction, without relative_orbit")
            groups = [v if isinstance(v, list) else [v] for v in self.relative_orbits.values()]
            if any(not group or len(set(group)) != len(group) for group in groups):
                raise ValueError("Select at least one unique relative orbit per direction")
            if any(isinstance(n, bool) or not 1 <= n <= 175 for group in groups for n in group):
                raise ValueError("Relative orbits must be between 1 and 175")
            if self.max_products < sum(map(len, groups)):
                raise ValueError("The product limit must cover each requested orbit")
        if self.frame_number is not None and self.frame_numbers is not None:
            raise ValueError("Use frame_number or frame_numbers, not both")
        if len(set(self.subswaths)) != len(self.subswaths):
            raise ValueError("Duplicate IW subswaths")
        return self


class Scene(BaseModel):
    model_config = ConfigDict(extra="forbid")
    granule_id: str
    platform: str
    direction: Direction
    relative_orbit: int = Field(ge=1, le=175)
    absolute_orbit: int = Field(ge=1)
    polarization: Polarization
    acquisition_mode: Literal["IW"] = "IW"
    acquired_at: datetime
    processing_date: datetime | None = None
    product_type: Literal["SLC", "BURST"]
    footprint: dict[str, Any]
    size_bytes: int | None = Field(default=None, ge=0)
    full_burst_id: str | None = None
    subswath: str | None = None
    group_id: str | None = None
    frame_number: int | None = Field(default=None, ge=0, le=7200)
    url: str | None = None
    additional_urls: list[str] = Field(default_factory=list)
    provider_product_id: str | None = None
    available_polarizations: list[Polarization] = Field(default_factory=list)
    stopped_at: datetime | None = None
    availability: Literal["CATALOGUED_DOWNLOAD_UNVERIFIED", "ON_DEMAND_AUTH_REQUIRED", "NO_DOWNLOAD_URL"] = "NO_DOWNLOAD_URL"
    online: bool | None = None  # ASF catalogue membership is not a successful authenticated download.
    burst_index: int | None = Field(default=None, ge=0)
    samples_per_burst: int | None = Field(default=None, gt=0)
    parent_slc_id: str | None = None
    target_coverage_fraction: float | None = Field(default=None, ge=0, le=1)
    processing_coverage_fraction: float | None = Field(default=None, ge=0, le=1)

    @field_validator("footprint")
    @classmethod
    def scene_footprint(cls, value):
        parse_footprint(value)
        return value

    @field_validator("platform")
    @classmethod
    def scene_platform(cls, value):
        value=value.upper().replace("SENTINEL-", "Sentinel-")
        if not re.fullmatch(r"Sentinel-1[ABCD]", value):
            raise ValueError("Unsupported Sentinel-1 satellite")
        return value

    @field_validator("acquired_at", "stopped_at", "processing_date")
    @classmethod
    def scene_dates(cls, value):
        if value is not None:
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("Scene timestamps must be timezone-aware")
            return value.astimezone(timezone.utc)
        return value

    @model_validator(mode="after")
    def scene_consistency(self):
        if self.stopped_at is not None and self.stopped_at < self.acquired_at:
            raise ValueError("Product stopTime is earlier than startTime")
        return self

    @property
    def acquisition_id(self) -> str:
        # Absolute orbits are platform-specific. One local AOI overflight may span slices/dates.
        return f"{self.platform}:{self.absolute_orbit}"

    @property
    def stack_key(self) -> str:
        return f"S1:IW:{self.direction}:{self.relative_orbit:03d}:{self.polarization}"


class DiscoveryResult(BaseModel):
    schema_version: Literal["0.1", "0.2"] = "0.2"
    source: Literal["ASF"] = "ASF"
    query: SearchRequest
    processing_aoi: dict[str, Any]
    products: list[Scene]
    rejected: list[dict[str, str]] = Field(default_factory=list)
    stacks: list[dict[str, Any]] = Field(default_factory=list)
    catalogue_complete: bool
    warnings: list[str] = Field(default_factory=list)
    query_kind: Literal["SLC", "BURST"] = "SLC"
    metadata_valid: bool = True
    selected_stacks: dict[str, str] = Field(default_factory=dict)
    missing_directions: list[Direction] = Field(default_factory=list)
    selection_status: str = "NOT_EVALUATED"
    provenance: dict[str, Any] = Field(default_factory=dict)
