"""Fail-closed validation and reproducible manifesting for P1.2 SAR inputs.

This module does not process SLC/DEM pixels or execute a SAR engine. It validates
declared inputs, verifies their local bytes, selects a master from caller-supplied
measured criteria, and returns a deterministic preparation manifest.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator


IMPLEMENTED = True
TODO_ID = "P1.2"
SCHEMA_VERSION = "1.0"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class PreparationIssue(BaseModel):
    """Stable machine-readable validation failure."""

    model_config = ConfigDict(extra="forbid")
    code: str
    path: str
    message: str


class PreparationError(ValueError):
    """Input rejected with one or more stable reason codes."""

    def __init__(self, issues: list[PreparationIssue]):
        self.issues = issues
        super().__init__("; ".join(f"{i.code} at {i.path}: {i.message}" for i in issues))


class Asset(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["SLC_BURST", "ANNOTATION", "MANIFEST", "ORBIT", "DEM", "GEOID", "MASK", "OTHER"]
    source: str = Field(min_length=1)
    identifier: str = Field(min_length=1)
    relative_path: str = Field(min_length=1)
    size_bytes: int = Field(gt=0)
    sha256: str
    burst_id: str | None = None

    @field_validator("sha256")
    @classmethod
    def valid_sha256(cls, value: str) -> str:
        value = value.lower()
        if not _SHA256.fullmatch(value):
            raise ValueError("sha256 must be 64 hexadecimal characters")
        return value


class Acquisition(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    acquisition_id: str = Field(min_length=1)
    scene_id: str = Field(min_length=1)
    platform: str = Field(pattern=r"^Sentinel-1[ABCD]$")
    mode: Literal["IW"]
    swath: str = Field(pattern=r"^IW[1-3]$")
    polarization: Literal["VV", "VH", "HH", "HV"]
    start_utc: datetime
    stop_utc: datetime
    burst_layout: list[str] = Field(min_length=1)
    assets: list[Asset] = Field(min_length=1)

    @field_validator("start_utc", "stop_utc")
    @classmethod
    def utc_only(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("UTC timestamp must include a timezone")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def layout_has_exact_slc_assets(self) -> "Acquisition":
        if self.stop_utc <= self.start_utc:
            raise ValueError("stop_utc must be after start_utc")
        if len(set(self.burst_layout)) != len(self.burst_layout):
            raise ValueError("burst_layout contains duplicate burst IDs")
        slc_ids = [a.burst_id for a in self.assets if a.kind == "SLC_BURST"]
        if sorted(slc_ids) != sorted(self.burst_layout):
            raise ValueError("SLC_BURST assets must exactly match the declared burst_layout")
        return self


class Orbit(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    asset: Asset
    orbit_type: Literal["POEORB", "PRECISE"]
    platform: str = Field(pattern=r"^Sentinel-1[ABCD]$")
    valid_from_utc: datetime
    valid_to_utc: datetime
    product_version: str = Field(min_length=1)

    @field_validator("valid_from_utc", "valid_to_utc")
    @classmethod
    def utc_only(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("UTC timestamp must include a timezone")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def valid_interval(self) -> "Orbit":
        if self.valid_to_utc <= self.valid_from_utc:
            raise ValueError("valid_to_utc must be after valid_from_utc")
        if self.asset.kind != "ORBIT":
            raise ValueError("orbit asset kind must be ORBIT")
        return self


class RasterGrid(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    crs: str = Field(min_length=1)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    geotransform: list[float] = Field(min_length=6, max_length=6)
    grid_id: str = Field(min_length=1)

    @field_validator("geotransform")
    @classmethod
    def finite_transform(cls, value: list[float]) -> list[float]:
        if not all(math.isfinite(v) for v in value):
            raise ValueError("geotransform values must be finite")
        return value


class GeoidModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    asset: Asset
    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    units: Literal["m"]
    vertical_datum: str = Field(min_length=1)

    @model_validator(mode="after")
    def geoid_asset_kind(self) -> "GeoidModel":
        if self.asset.kind != "GEOID":
            raise ValueError("geoid asset kind must be GEOID")
        return self


class DEM(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    asset: Asset
    version: str = Field(min_length=1)
    grid: RasterGrid
    height_units: Literal["m"]
    height_reference: Literal["ELLIPSOIDAL_H", "ORTHOMETRIC_H"]
    vertical_datum: str = Field(min_length=1)

    @model_validator(mode="after")
    def dem_asset_kind(self) -> "DEM":
        if self.asset.kind != "DEM":
            raise ValueError("DEM asset kind must be DEM")
        return self


class Mask(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    asset: Asset
    purpose: Literal["VALID_SAMPLE", "WATER", "GEOMETRIC_SUPPORT", "USER_EXCLUSION"]
    grid: RasterGrid
    parameters: dict[str, Any]
    values: dict[str, int]
    exclusion_reasons: dict[str, str]

    @model_validator(mode="after")
    def mask_semantics(self) -> "Mask":
        if self.asset.kind != "MASK":
            raise ValueError("mask asset kind must be MASK")
        required = {"valid", "invalid", "nodata"}
        if set(self.values) != required or len(set(self.values.values())) != 3:
            raise ValueError("mask values must distinctly define valid, invalid and nodata")
        if not self.exclusion_reasons:
            raise ValueError("at least one explicit exclusion reason is required")
        return self


class MasterCriterion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    key: str = Field(min_length=1)
    direction: Literal["MAXIMIZE", "MINIMIZE"]


class MasterCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    acquisition_id: str = Field(min_length=1)
    eligible: bool
    rejection_reason: str | None = None
    measured_criteria: dict[str, float]

    @field_validator("measured_criteria")
    @classmethod
    def finite_criteria(cls, value: dict[str, float]) -> dict[str, float]:
        if not all(math.isfinite(v) for v in value.values()):
            raise ValueError("master measurements must be finite")
        return value

    @model_validator(mode="after")
    def rejection_explained(self) -> "MasterCandidate":
        if not self.eligible and not (self.rejection_reason or "").strip():
            raise ValueError("ineligible master candidate needs a rejection_reason")
        if self.eligible and self.rejection_reason is not None:
            raise ValueError("eligible master candidate cannot have a rejection_reason")
        return self


class PreparationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    acquisitions: list[Acquisition] = Field(min_length=1)
    orbits: list[Orbit] = Field(min_length=1)
    dem: DEM
    geoid: GeoidModel | None = None
    masks: list[Mask]
    expected_height_reference: Literal["ELLIPSOIDAL_H", "ORTHOMETRIC_H"]
    engine: dict[str, str]
    source_commit: str = Field(min_length=1)
    parameters: dict[str, Any]
    master_criteria: list[MasterCriterion] = Field(min_length=1)
    master_candidates: list[MasterCandidate] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_and_supported(self) -> "PreparationRequest":
        ids = [a.acquisition_id for a in self.acquisitions]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate acquisition_id")
        if len({c.acquisition_id for c in self.master_candidates}) != len(self.master_candidates):
            raise ValueError("duplicate master candidate")
        if len({c.key for c in self.master_criteria}) != len(self.master_criteria):
            raise ValueError("duplicate master criterion")
        if set(self.engine) != {"name", "version", "build_digest"}:
            raise ValueError("engine requires exactly name, version and build_digest")
        if not self.engine["name"].strip() or not self.engine["version"].strip() or not _SHA256.fullmatch(self.engine["build_digest"].lower()):
            raise ValueError("engine name/version and SHA-256 build_digest are required")
        if not any(m.purpose == "VALID_SAMPLE" for m in self.masks):
            raise ValueError("a VALID_SAMPLE mask is required")
        if self.dem.height_reference != self.expected_height_reference:
            if not (self.dem.height_reference == "ORTHOMETRIC_H"
                    and self.expected_height_reference == "ELLIPSOIDAL_H"
                    and self.geoid is not None):
                raise ValueError("DEM height reference is incompatible with engine expectation")
            if self.geoid is not None and self.geoid.vertical_datum != self.dem.vertical_datum:
                raise ValueError("geoid vertical datum does not match the DEM datum")
        if self.geoid is not None and self.geoid.asset.kind != "GEOID":
            raise ValueError("geoid asset kind must be GEOID")
        acquisition_ids = set(ids)
        if {c.acquisition_id for c in self.master_candidates} != acquisition_ids:
            raise ValueError("master_candidates must account for every acquisition exactly once")
        criterion_keys = {c.key for c in self.master_criteria}
        for candidate in self.master_candidates:
            if candidate.eligible and not criterion_keys.issubset(candidate.measured_criteria):
                raise ValueError("eligible master candidate lacks a policy measurement")
        return self


def _issue(code: str, path: str, message: str) -> PreparationIssue:
    return PreparationIssue(code=code, path=path, message=message)


def _parse_request(value: dict[str, Any] | PreparationRequest) -> PreparationRequest:
    if isinstance(value, PreparationRequest):
        return value
    try:
        return PreparationRequest.model_validate(value)
    except ValidationError as exc:
        issues = [
            _issue("INVALID_INPUT_SCHEMA", ".".join(str(p) for p in item["loc"]), item["msg"])
            for item in exc.errors()
        ]
        raise PreparationError(issues) from exc


def _verified_asset(asset: Asset, root: Path, location: str) -> dict[str, Any]:
    rel = Path(asset.relative_path)
    if rel.is_absolute() or ".." in rel.parts:
        raise PreparationError([_issue("ASSET_PATH_OUTSIDE_ROOT", location, "asset path must be relative and cannot traverse parents")])
    root_resolved = root.resolve(strict=True)
    win_path = PureWindowsPath(asset.relative_path)
    if "\\" in asset.relative_path or win_path.is_absolute() or win_path.drive:
        raise PreparationError([_issue("ASSET_PATH_INVALID", location, "relative_path must use portable forward slashes")])
    path = (root_resolved / rel).resolve(strict=False)
    try:
        path.relative_to(root_resolved)
    except ValueError as exc:
        raise PreparationError([_issue("ASSET_PATH_OUTSIDE_ROOT", location, "resolved asset path escapes the asset root")]) from exc
    try:
        is_file = path.is_file()
    except OSError as exc:
        raise PreparationError([_issue("ASSET_READ_ERROR", location, "asset cannot be inspected")]) from exc
    if not is_file:
        raise PreparationError([_issue("ASSET_MISSING", location, "asset file is missing or not a regular file")])
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise PreparationError([_issue("ASSET_READ_ERROR", location, "asset size cannot be read")]) from exc
    if size != asset.size_bytes:
        raise PreparationError([_issue("ASSET_SIZE_MISMATCH", location, f"expected {asset.size_bytes} bytes, found {size}")])
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as exc:
        raise PreparationError([_issue("ASSET_READ_ERROR", location, "asset checksum could not be read")]) from exc
    if digest.hexdigest() != asset.sha256:
        raise PreparationError([_issue("ASSET_SHA256_MISMATCH", location, "file checksum differs from declared SHA-256")])
    return {**asset.model_dump(mode="json"), "verified_size_bytes": size, "verified_sha256": digest.hexdigest()}


def _master_selection(request: PreparationRequest) -> dict[str, Any]:
    criteria = request.master_criteria
    eligible = [c for c in request.master_candidates if c.eligible]
    rejected = [
        {"acquisition_id": c.acquisition_id, "accepted": False, "reason_code": "INELIGIBLE_BY_POLICY", "reason": c.rejection_reason}
        for c in request.master_candidates if not c.eligible
    ]
    if not eligible:
        raise PreparationError([_issue("NO_ELIGIBLE_MASTER", "master_candidates", "no acquisition passed the declared eligibility policy")])
    def rank(candidate: MasterCandidate) -> tuple[float, ...]:
        return tuple(candidate.measured_criteria[item.key] * (1 if item.direction == "MAXIMIZE" else -1) for item in criteria)
    ordered = sorted(eligible, key=rank, reverse=True)
    if len(ordered) > 1 and rank(ordered[0]) == rank(ordered[1]):
        raise PreparationError([_issue("AMBIGUOUS_MASTER_SELECTION", "master_candidates", "top candidates tie under the declared ordered criteria")])
    selected = ordered[0]
    decisions = sorted(rejected + [
        {"acquisition_id": c.acquisition_id, "accepted": True, "reason_code": "SELECTED_MASTER" if c is selected else "LOWER_POLICY_RANK", "rank": list(rank(c))}
        for c in eligible
    ], key=lambda item: item["acquisition_id"])
    return {"master_acquisition_id": selected.acquisition_id, "criteria": [c.model_dump() for c in criteria], "decisions": decisions}


def prepare_inputs(value: dict[str, Any] | PreparationRequest, asset_root: Path) -> dict[str, Any]:
    """Verify declared SAR inputs and return a deterministic, non-processing manifest.

    The request must include explicit master measurements and policy order. This
    function never downloads data, transforms a DEM, changes an SLC, or invokes an
    engine. Any missing, inconsistent or checksum-mismatched input is rejected.
    """
    request = _parse_request(value)
    root = Path(asset_root)
    try:
        root = root.resolve(strict=True)
    except OSError as exc:
        raise PreparationError([_issue("ASSET_ROOT_MISSING", "asset_root", "asset root does not exist")]) from exc
    if not root.is_dir():
        raise PreparationError([_issue("ASSET_ROOT_NOT_DIRECTORY", "asset_root", "asset root is not a directory")])

    verified_acquisitions: list[dict[str, Any]] = []
    for acquisition in sorted(request.acquisitions, key=lambda a: a.acquisition_id):
        orbits = [o for o in request.orbits if o.platform == acquisition.platform
                  and o.valid_from_utc <= acquisition.start_utc
                  and o.valid_to_utc >= acquisition.stop_utc]
        if not orbits:
            raise PreparationError([_issue("ORBIT_COVERAGE_MISSING", f"acquisitions.{acquisition.acquisition_id}", "no precise orbit with matching platform covers the complete acquisition interval")])
        verified_scene_assets = []
        for index, asset in enumerate(acquisition.assets):
            item = _verified_asset(asset, root, f"acquisitions.{acquisition.acquisition_id}.assets[{index}]")
            verified_scene_assets.append(item)
        verified_acquisitions.append({
            **acquisition.model_dump(mode="json", exclude={"assets"}),
            "assets": verified_scene_assets,
            "compatible_orbit_ids": sorted(o.asset.identifier for o in orbits),
        })

    verified_orbits = []
    for index, orbit in enumerate(request.orbits):
        verified_orbits.append({**orbit.model_dump(mode="json", exclude={"asset"}),
                                "asset": _verified_asset(orbit.asset, root, f"orbits[{index}].asset")})
    dem = {**request.dem.model_dump(mode="json", exclude={"asset"}),
           "asset": _verified_asset(request.dem.asset, root, "dem.asset")}
    geoid = None
    if request.geoid is not None:
        geoid = {**request.geoid.model_dump(mode="json", exclude={"asset"}),
                 "asset": _verified_asset(request.geoid.asset, root, "geoid.asset")}
    masks = []
    declared_grids: dict[str, tuple[Any, ...]] = {}
    for index, mask in enumerate(request.masks):
        signature = (mask.grid.crs, mask.grid.width, mask.grid.height, tuple(mask.grid.geotransform))
        previous = declared_grids.setdefault(mask.grid.grid_id, signature)
        if previous != signature:
            raise PreparationError([_issue("MASK_GRID_ID_CONFLICT", f"masks[{index}].grid", "same grid_id is declared with different CRS, dimensions or transform")])
        masks.append({**mask.model_dump(mode="json", exclude={"asset"}),
                      "asset": _verified_asset(mask.asset, root, f"masks[{index}].asset")})

    master = _master_selection(request)
    body: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "kind": "SAR_INPUT_PREPARATION_MANIFEST_NOT_PROCESSED",
        "status": "INPUTS_VERIFIED",
        "acquisitions": verified_acquisitions,
        "orbits": verified_orbits,
        "dem": dem,
        "geoid": geoid,
        "masks": masks,
        "expected_height_reference": request.expected_height_reference,
        "height_conversion": ("h = H + N; conversion is described but not executed" if geoid is not None
                              and request.dem.height_reference == "ORTHOMETRIC_H"
                              and request.expected_height_reference == "ELLIPSOIDAL_H" else "NONE"),
        "engine": {**request.engine, "build_digest": request.engine["build_digest"].lower()},
        "source_commit": request.source_commit,
        "parameters": request.parameters,
        "master_selection": master,
        "scientific_readiness": "NOT_VALIDATED",
        "processing_executed": False,
        "warnings": ["Structural input verification does not establish DEM/orbit/geolocation/phase accuracy or scientific acceptance."],
    }
    try:
        canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise PreparationError([_issue("NON_CANONICAL_PARAMETERS", "parameters", "parameters must contain finite JSON values only")]) from exc
    body["preparation_id"] = hashlib.sha256(canonical).hexdigest()
    return body


def write_preparation_manifest(path: Path, manifest: dict[str, Any]) -> None:
    """Create a new JSON manifest without overwriting an existing artifact."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode("utf-8") + b"\n"
    try:
        with target.open("xb") as stream:
            stream.write(payload)
            stream.flush()
    except FileExistsError as exc:
        raise PreparationError([_issue("MANIFEST_ALREADY_EXISTS", str(target), "refusing to overwrite an existing manifest")]) from exc
