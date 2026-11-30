"""Bounded normalized displacement controls with explicit geodetic provenance.

This versioned interchange contract does not parse vendor raw GNSS/leveling
formats. No frame/time-scale conversion, network access, physical collocation,
independence certification or scientific promotion occurs here.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
import json
import math
from numbers import Real
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

import numpy as np

from .geodesy._validation import (
    MAX_COVARIANCE_DIM, GeodeticContractError, canonical_hash, covariance_matrix,
    finite_array, readonly, utc_datetime,
)

IMPLEMENTED = True
TODO_ID = "P2.2"
SCHEMA_VERSION = "insar-controls/1"
MAX_OBSERVATIONS = 128
MAX_DOCUMENT_BYTES = 16 * 1024 * 1024
_SHA256 = re.compile(r"[0-9a-f]{64}")
_UNITS = {"m": 1.0, "cm": 0.01, "mm": 0.001}
_ROLES = {"ESTIMATION", "VALIDATION"}


def _fail(code: str, message: str):
    raise GeodeticContractError(code, message)


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        _fail("CONTROL_TEXT_INVALID", f"{name} must be a nonempty bounded string")
    return value


def _keys(value: Any, keys: set[str], name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or set(value) != keys:
        _fail("CONTROL_SCHEMA_INVALID", f"{name} requires exactly {sorted(keys)}")
    return value


def _sequence(value: Any, name: str, *, maximum: int = MAX_OBSERVATIONS,
              nonempty: bool = True) -> list:
    if not isinstance(value, (list, tuple)) or len(value) > maximum or (nonempty and not value):
        _fail("CONTROL_SIZE_INVALID", f"{name} must be a bounded {'nonempty ' if nonempty else ''}list")
    return list(value)


def _number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        _fail("CONTROL_NUMBER_INVALID", f"{name} must be a finite real number, not bool or text")
    try:
        result = float(value)
    except (ValueError, OverflowError) as exc:
        raise GeodeticContractError("CONTROL_NUMBER_INVALID", f"{name} is outside the supported numeric range") from exc
    if not math.isfinite(result):
        _fail("CONTROL_NUMBER_INVALID", f"{name} must be a finite real number")
    return result


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class ControlSource:
    source_id: str
    uri: str
    sha256: str
    processing_version: str

    def to_dict(self) -> dict[str, str]:
        return {key: getattr(self, key) for key in ("source_id", "uri", "sha256", "processing_version")}


def _source(value: Any) -> ControlSource:
    item = _keys(value, {"source_id", "uri", "sha256", "processing_version"}, "source")
    parts = {key: _text(item[key], f"source.{key}") for key in item}
    if not _SHA256.fullmatch(parts["sha256"]):
        _fail("CONTROL_SOURCE_HASH_INVALID", "source.sha256 must be lowercase hexadecimal SHA-256")
    return ControlSource(**parts)


@dataclass(frozen=True)
class ControlSegment:
    segment_id: str
    station_id: str
    support_id: str
    start_utc: datetime
    end_utc: datetime
    antenna_id: str
    reference_id: str
    change_description: str

    def to_dict(self) -> dict:
        return {"segment_id": self.segment_id, "station_id": self.station_id,
                "support_id": self.support_id, "start_utc": _iso(self.start_utc),
                "end_utc": _iso(self.end_utc), "antenna_id": self.antenna_id,
                "reference_id": self.reference_id, "change_description": self.change_description}


@dataclass(frozen=True)
class ControlObservation:
    observation_id: str
    station_id: str
    support_id: str
    physical_cluster_id: str
    epoch_utc: datetime
    role: str
    segment_id: str
    source_id: str
    quality_status: str
    longitude_deg: float
    latitude_deg: float
    temporal_support: str
    support_start_utc: datetime
    support_end_utc: datetime
    observation_mode: str
    lineage_ids: tuple[str, ...]
    benchmark_reference_id: str | None

    def to_dict(self, values_m: np.ndarray) -> dict:
        return {"observation_id": self.observation_id, "station_id": self.station_id,
                "support_id": self.support_id, "physical_cluster_id": self.physical_cluster_id,
                "epoch_utc": _iso(self.epoch_utc), "role": self.role,
                "segment_id": self.segment_id, "source_id": self.source_id,
                "quality_status": self.quality_status,
                "support_location": {"horizontal_crs": "EPSG:4326",
                                     "longitude_deg": self.longitude_deg, "latitude_deg": self.latitude_deg},
                "time_support": {"kind": self.temporal_support, "start_utc": _iso(self.support_start_utc),
                                 "end_utc": _iso(self.support_end_utc)},
                "observation_mode": self.observation_mode, "lineage_ids": list(self.lineage_ids),
                "benchmark_reference_id": self.benchmark_reference_id, "values": values_m.tolist()}


@dataclass(frozen=True, eq=False)
class ControlBundle:
    kind: str
    frame_id: str
    coordinate_epoch_utc: datetime
    reference_epoch_utc: datetime
    height_datum: str
    covariance_scope: str
    uncertainty_exclusions: tuple[str, ...]
    sources: tuple[ControlSource, ...]
    segments: tuple[ControlSegment, ...]
    observations: tuple[ControlObservation, ...]
    values_m: np.ndarray
    covariance_m2: np.ndarray
    parent_bundle_ids: tuple[str, ...]
    import_content_sha256: str
    bundle_id: str

    @property
    def dimension(self) -> int:
        return 3 if self.kind == "GNSS_ENU" else 1

    @property
    def observation_ids(self) -> tuple[str, ...]:
        return tuple(item.observation_id for item in self.observations)

    def to_dict(self) -> dict:
        """Return the complete normalized metre-based interchange document."""
        doc = {"schema_version": SCHEMA_VERSION, "kind": self.kind, "quantity": "DISPLACEMENT",
               "time_scale": "UTC", "frame_id": self.frame_id,
               "coordinate_epoch_utc": _iso(self.coordinate_epoch_utc),
               "reference_epoch_utc": _iso(self.reference_epoch_utc), "height_datum": self.height_datum,
               "units": "m", "covariance_units": "m2", "covariance_scope": self.covariance_scope,
               "uncertainty_exclusions": list(self.uncertainty_exclusions),
               "sources": [item.to_dict() for item in self.sources],
               "segments": [item.to_dict() for item in self.segments],
               "observations": [item.to_dict(value) for item, value in zip(self.observations, self.values_m)],
               "covariance": self.covariance_m2.tolist(), "parent_bundle_ids": list(self.parent_bundle_ids)}
        doc["content_sha256"] = canonical_hash(doc)
        return doc


_DOCUMENT_KEYS = {"schema_version", "kind", "quantity", "time_scale", "frame_id", "coordinate_epoch_utc",
                  "reference_epoch_utc", "height_datum", "units", "covariance_units", "covariance_scope",
                  "uncertainty_exclusions", "sources", "segments", "observations", "covariance",
                  "parent_bundle_ids", "content_sha256"}
_OBSERVATION_KEYS = {"observation_id", "station_id", "support_id", "physical_cluster_id", "epoch_utc", "role",
                     "segment_id", "source_id", "quality_status", "support_location", "time_support",
                     "observation_mode", "lineage_ids", "benchmark_reference_id", "values"}


def parse_control_bundle(document: Mapping[str, Any]) -> ControlBundle:
    """Validate the interchange document and copy values/covariance to metres.

    The document hash checks integrity, not source authenticity or physical
    independence. Source artifact bytes must be verified by the calling workflow.
    """
    doc = _keys(document, _DOCUMENT_KEYS, "control bundle")
    if doc["schema_version"] != SCHEMA_VERSION or doc["quantity"] != "DISPLACEMENT":
        _fail("CONTROL_SCHEMA_UNSUPPORTED", "only insar-controls/1 displacement bundles are supported")
    kind = _text(doc["kind"], "kind")
    if kind not in {"GNSS_ENU", "LEVELING_UP"}:
        _fail("CONTROL_KIND_UNSUPPORTED", "kind must be GNSS_ENU or LEVELING_UP")
    if doc["time_scale"] != "UTC":
        _fail("CONTROL_TIME_SCALE_UNSUPPORTED", "GPS/TAI require an explicit upstream conversion to UTC")
    units = doc["units"]
    if not isinstance(units, str) or units not in _UNITS or doc["covariance_units"] != units + "2":
        _fail("CONTROL_UNITS_INVALID", "units must be m/cm/mm and covariance_units their squared unit")
    dim = 3 if kind == "GNSS_ENU" else 1
    rows = _sequence(doc["observations"], "observations")
    sources = tuple(_source(x) for x in _sequence(doc["sources"], "sources"))
    if len({x.source_id for x in sources}) != len(sources):
        _fail("CONTROL_SOURCE_ID_DUPLICATE", "source IDs must be unique")
    source_ids = {x.source_id for x in sources}
    segments = []
    for raw in _sequence(doc["segments"], "segments"):
        seg = _keys(raw, {"segment_id", "station_id", "support_id", "start_utc", "end_utc", "antenna_id",
                          "reference_id", "change_description"}, "segment")
        start, end = utc_datetime(seg["start_utc"], "segment.start_utc"), utc_datetime(seg["end_utc"], "segment.end_utc")
        if start >= end:
            _fail("CONTROL_SEGMENT_INVALID", "segment start must be before its exclusive end")
        segments.append(ControlSegment(**{key: _text(seg[key], f"segment.{key}") for key in seg if key not in {"start_utc", "end_utc"}},
                                       start_utc=start, end_utc=end))
    if len({x.segment_id for x in segments}) != len(segments):
        _fail("CONTROL_SEGMENT_ID_DUPLICATE", "segment IDs must be unique")
    for i, a in enumerate(segments):
        for b in segments[i + 1:]:
            if ((a.station_id, a.support_id) == (b.station_id, b.support_id)
                    and max(a.start_utc, b.start_utc) < min(a.end_utc, b.end_utc)):
                _fail("CONTROL_SEGMENTS_OVERLAP", "station/support change segments must not overlap")
    segment_by_id = {x.segment_id: x for x in segments}
    observations, values, identities, seen_ids, seen_times = [], [], {}, set(), set()
    for raw in rows:
        row = _keys(raw, _OBSERVATION_KEYS, "observation")
        texts = {key: _text(row[key], f"observation.{key}") for key in (
            "observation_id", "station_id", "support_id", "physical_cluster_id", "role", "segment_id", "source_id",
            "quality_status", "observation_mode")}
        if texts["observation_id"] in seen_ids:
            _fail("CONTROL_OBSERVATION_ID_DUPLICATE", "observation IDs must be unique")
        seen_ids.add(texts["observation_id"])
        if texts["role"] not in _ROLES:
            _fail("CONTROL_ROLE_INVALID", "role must be ESTIMATION or VALIDATION")
        if texts["quality_status"] not in {"ACCEPTED", "REJECTED", "UNKNOWN"}:
            _fail("CONTROL_QUALITY_INVALID", "quality_status must be ACCEPTED, REJECTED or UNKNOWN")
        if texts["observation_mode"] not in {"OBSERVED", "MODEL_EVALUATED"}:
            _fail("CONTROL_MODE_INVALID", "observation_mode must be OBSERVED or MODEL_EVALUATED")
        if texts["source_id"] not in source_ids or texts["segment_id"] not in segment_by_id:
            _fail("CONTROL_PROVENANCE_MISSING", "observation must reference known source and segment IDs")
        epoch = utc_datetime(row["epoch_utc"], "observation.epoch_utc")
        time_key = (texts["station_id"], texts["support_id"], epoch)
        if time_key in seen_times:
            _fail("CONTROL_DUPLICATE_EPOCH", "a station/support may have only one observation at each epoch")
        seen_times.add(time_key)
        seg = segment_by_id[texts["segment_id"]]
        if (seg.station_id, seg.support_id) != (texts["station_id"], texts["support_id"]):
            _fail("CONTROL_SUPPORT_MISMATCH", "observation and segment station/support must match")
        temporal = _keys(row["time_support"], {"kind", "start_utc", "end_utc"}, "time_support")
        start = utc_datetime(temporal["start_utc"], "time_support.start_utc")
        end = utc_datetime(temporal["end_utc"], "time_support.end_utc")
        if temporal["kind"] == "INSTANT":
            valid_time = start == epoch == end and seg.start_utc <= epoch < seg.end_utc
        elif temporal["kind"] == "INTERVAL_MEAN":
            valid_time = start < end and start <= epoch < end and seg.start_utc <= start < end <= seg.end_utc
        else:
            valid_time = False
        if not valid_time:
            _fail("CONTROL_TIME_SUPPORT_INVALID", "time support must be explicit and contained in one change segment")
        location = _keys(row["support_location"], {"horizontal_crs", "longitude_deg", "latitude_deg"}, "support_location")
        lon, lat = _number(location["longitude_deg"], "longitude_deg"), _number(location["latitude_deg"], "latitude_deg")
        if location["horizontal_crs"] != "EPSG:4326" or not (-180 <= lon <= 180 and -90 <= lat <= 90):
            _fail("CONTROL_LOCATION_INVALID", "support location must declare valid EPSG:4326 longitude/latitude")
        identity = (texts["station_id"], texts["physical_cluster_id"], lon, lat)
        if texts["support_id"] in identities and identities[texts["support_id"]] != identity:
            _fail("CONTROL_SUPPORT_ID_CONFLICT", "one support ID cannot denote different stations, clusters or locations")
        identities[texts["support_id"]] = identity
        lineage = tuple(_text(x, "lineage_id") for x in _sequence(row["lineage_ids"], "lineage_ids", maximum=2 * MAX_OBSERVATIONS))
        if len(set(lineage)) != len(lineage):
            _fail("CONTROL_LINEAGE_INVALID", "lineage IDs must be unique")
        if texts["observation_mode"] == "OBSERVED" and lineage != (texts["observation_id"],):
            _fail("CONTROL_LINEAGE_INVALID", "an observed row's lineage must be its own observation ID")
        benchmark = row["benchmark_reference_id"]
        if dim == 1:
            benchmark = _text(benchmark, "benchmark_reference_id")
            if benchmark != seg.reference_id:
                _fail("CONTROL_LEVELING_REFERENCE_MISMATCH", "leveling benchmark must match segment reference")
        elif benchmark is not None:
            _fail("CONTROL_LEVELING_REFERENCE_INVALID", "GNSS benchmark_reference_id must be null")
        observations.append(ControlObservation(**texts, epoch_utc=epoch, longitude_deg=lon, latitude_deg=lat,
                                              temporal_support=temporal["kind"], support_start_utc=start, support_end_utc=end,
                                              lineage_ids=lineage, benchmark_reference_id=benchmark))
        values.append(finite_array(row["values"], "observation.values", shape=(dim,)))
    factor = _UNITS[units]
    n = len(rows) * dim
    cov = finite_array(doc["covariance"], "covariance", shape=(n, n))
    scaled_cov = cov * factor ** 2
    raw_values = np.array(values)
    scaled_values = raw_values * factor
    if np.any((cov != 0) & (scaled_cov == 0)) or np.any((raw_values != 0) & (scaled_values == 0)):
        _fail("CONTROL_NUMERICAL_UNDERFLOW", "unit normalization would silently turn a nonzero value into zero")
    cov = covariance_matrix(scaled_cov, n, "covariance_m2")
    exclusions = tuple(_text(x, "uncertainty_exclusion") for x in _sequence(doc["uncertainty_exclusions"], "uncertainty_exclusions", nonempty=False))
    parent_ids = tuple(_text(x, "parent_bundle_id") for x in _sequence(doc["parent_bundle_ids"], "parent_bundle_ids", nonempty=False))
    if any(not _SHA256.fullmatch(x) for x in parent_ids) or len(set(parent_ids)) != len(parent_ids):
        _fail("CONTROL_LINEAGE_INVALID", "parent bundle IDs must be unique SHA-256 identifiers")
    if any(x.observation_mode == "MODEL_EVALUATED" for x in observations) and not parent_ids:
        _fail("CONTROL_LINEAGE_INVALID", "modeled observations require parent bundle identity")
    checksum = _text(doc["content_sha256"], "content_sha256")
    if not _SHA256.fullmatch(checksum) or checksum != canonical_hash({k: v for k, v in doc.items() if k != "content_sha256"}):
        _fail("CONTROL_CONTENT_HASH_MISMATCH", "normalized input document checksum does not match its contents")
    bundle = ControlBundle(kind, _text(doc["frame_id"], "frame_id"),
                           utc_datetime(doc["coordinate_epoch_utc"], "coordinate_epoch_utc"),
                           utc_datetime(doc["reference_epoch_utc"], "reference_epoch_utc"),
                           _text(doc["height_datum"], "height_datum"), _text(doc["covariance_scope"], "covariance_scope"),
                           exclusions, sources, tuple(segments), tuple(observations), readonly(scaled_values),
                           readonly(cov), parent_ids, checksum, "")
    return replace(bundle, bundle_id=bundle.to_dict()["content_sha256"])


def load_control_bundle(path: Path | str) -> ControlBundle:
    """Read bounded UTF-8 JSON with duplicate-key and nonfinite-value rejection."""
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                _fail("CONTROL_DUPLICATE_JSON_KEY", f"duplicate JSON key: {key}")
            result[key] = value
        return result

    try:
        target = Path(path)
        if "\x00" in str(target):
            _fail("CONTROL_INPUT_PATH_INVALID", "control path must not contain NUL")
        with target.open("rb") as stream:
            data = stream.read(MAX_DOCUMENT_BYTES + 1)
    except (TypeError, ValueError) as exc:
        if isinstance(exc, GeodeticContractError):
            raise
        raise GeodeticContractError("CONTROL_INPUT_PATH_INVALID", "expected a valid control file path") from exc
    if len(data) > MAX_DOCUMENT_BYTES:
        _fail("CONTROL_DOCUMENT_TOO_LARGE", f"control document exceeds {MAX_DOCUMENT_BYTES} bytes")
    try:
        document = json.loads(data.decode("utf-8"), object_pairs_hook=unique,
                              parse_constant=lambda value: _fail("CONTROL_NUMBER_INVALID", f"nonfinite JSON value: {value}"))
    except GeodeticContractError:
        raise
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise GeodeticContractError("CONTROL_JSON_INVALID", "expected a UTF-8 normalized JSON control bundle") from exc
    return parse_control_bundle(document)


@dataclass(frozen=True, eq=False)
class LOSControls:
    observations: tuple[ControlObservation, ...]
    values_m: np.ndarray
    covariance_m2: np.ndarray
    los_enu: np.ndarray
    frame_id: str
    coordinate_epoch_utc: datetime
    reference_epoch_utc: datetime
    source_bundle_id: str
    sources: tuple[ControlSource, ...]
    covariance_scope: str
    uncertainty_exclusions: tuple[str, ...]
    geometry_provenance: ControlSource
    quantity: str = "LOS_TOWARD_SATELLITE"
    scientific_readiness: str = "NOT_VALIDATED"

    @property
    def observation_ids(self) -> tuple[str, ...]:
        return tuple(item.observation_id for item in self.observations)

    def to_dict(self) -> dict:
        return {"quantity": self.quantity, "units": "m", "covariance_units": "m2",
                "observation_ids": list(self.observation_ids), "values_m": self.values_m.tolist(),
                "covariance_m2": self.covariance_m2.tolist(), "los_enu": self.los_enu.tolist(),
                "frame_id": self.frame_id, "coordinate_epoch_utc": _iso(self.coordinate_epoch_utc),
                "reference_epoch_utc": _iso(self.reference_epoch_utc), "source_bundle_id": self.source_bundle_id,
                "sources": [item.to_dict() for item in self.sources], "covariance_scope": self.covariance_scope,
                "uncertainty_exclusions": list(self.uncertainty_exclusions),
                "geometry_provenance": self.geometry_provenance.to_dict(),
                "observations": [item.to_dict(np.array([value])) for item, value in zip(self.observations, self.values_m)],
                "scientific_readiness": self.scientific_readiness}


def _selected(bundle: ControlBundle, observation_ids: Sequence[str]) -> tuple[list[int], tuple[ControlObservation, ...]]:
    if not isinstance(bundle, ControlBundle):
        _fail("CONTROL_BUNDLE_INVALID", "expected parsed ControlBundle")
    ids = _sequence(observation_ids, "observation_ids")
    if any(not isinstance(x, str) for x in ids) or len(set(ids)) != len(ids):
        _fail("CONTROL_OBSERVATION_ID_INVALID", "selected observation IDs must be unique strings")
    lookup = {item.observation_id: i for i, item in enumerate(bundle.observations)}
    if any(value not in lookup for value in ids):
        _fail("CONTROL_OBSERVATION_UNKNOWN", "selected observation ID is absent from the bundle")
    indices = [lookup[value] for value in ids]
    selected = tuple(bundle.observations[i] for i in indices)
    if any(item.quality_status != "ACCEPTED" for item in selected):
        _fail("CONTROL_QUALITY_NOT_ACCEPTED", "projection/interpolation requires accepted source observations")
    return indices, selected


def project_gnss_to_los(bundle: ControlBundle, observation_ids: Sequence[str], los_enu: Any, *,
                        frame_id: str, coordinate_epoch_utc: str, reference_epoch_utc: str,
                        geometry_epochs_utc: Sequence[str], support_ids: Sequence[str],
                        geometry_provenance: Mapping[str, Any], required_role: str | None = None) -> LOSControls:
    """Project GNSS displacement and full cross-observation covariance onto LOS.

    Vectors must be actual ground-to-satellite unit vectors in each control's
    local ENU basis. This algebra does not establish a GNSS-to-radar local tie.
    Temporal support is preserved; a daily mean does not become an instant.
    """
    indices, selected = _selected(bundle, observation_ids)
    if bundle.kind != "GNSS_ENU":
        _fail("CONTROL_OBSERVABLE_MISMATCH", "leveling UP cannot be silently projected to LOS")
    if (frame_id != bundle.frame_id
            or utc_datetime(coordinate_epoch_utc, "coordinate_epoch_utc") != bundle.coordinate_epoch_utc
            or utc_datetime(reference_epoch_utc, "reference_epoch_utc") != bundle.reference_epoch_utc):
        _fail("CONTROL_FRAME_EPOCH_MISMATCH", "projection frame, coordinate epoch and displacement reference epoch must match")
    count = len(selected)
    supports = _sequence(support_ids, "support_ids")
    epochs = _sequence(geometry_epochs_utc, "geometry_epochs_utc")
    if len(supports) != count or len(epochs) != count or any(supports[i] != item.support_id for i, item in enumerate(selected)):
        _fail("CONTROL_SUPPORT_MISMATCH", "each geometry vector must identify its exact control support")
    if any(utc_datetime(epochs[i], "geometry_epoch_utc") != item.epoch_utc for i, item in enumerate(selected)):
        _fail("CONTROL_GEOMETRY_EPOCH_MISMATCH", "geometry epochs must exactly match selected control epochs")
    if required_role is not None and (not isinstance(required_role, str) or required_role not in _ROLES
                                     or any(item.role != required_role for item in selected)):
        _fail("CONTROL_ROLE_MISMATCH", "control role does not match the requested use")
    vectors = finite_array(los_enu, "los_enu", shape=(count, 3))
    if not np.allclose(np.linalg.norm(vectors, axis=1), 1.0, rtol=0.0, atol=1e-10):
        _fail("CONTROL_LOS_NOT_UNIT", "LOS vectors must be supplied as unit ground-to-satellite ENU vectors")
    geometry = _source(geometry_provenance)
    transform = np.zeros((count, len(bundle.observations) * 3))
    for i, index in enumerate(indices):
        transform[i, index * 3:index * 3 + 3] = vectors[i]
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            values = finite_array(transform @ bundle.values_m.reshape(-1), "projected_values_m", shape=(count,))
            cov = covariance_matrix(transform @ bundle.covariance_m2 @ transform.T, count, "projected_covariance_m2")
    except FloatingPointError as exc:
        raise GeodeticContractError("CONTROL_NUMERICAL_INSTABILITY", "LOS projection exceeds the supported numeric range") from exc
    return LOSControls(selected, readonly(values), readonly(cov), readonly(vectors), bundle.frame_id,
                       bundle.coordinate_epoch_utc, bundle.reference_epoch_utc, bundle.bundle_id, bundle.sources,
                       bundle.covariance_scope + "; linear LOS projection conditional on supplied geometry",
                       bundle.uncertainty_exclusions + ("LOS-vector uncertainty is not propagated; supplied geometry is treated as deterministic.",), geometry)


def interpolate_controls(bundle: ControlBundle, targets: Sequence[Mapping[str, Any]], *,
                         model_covariance_m2: Any, model_cross_covariance_m2: Any,
                         model_provenance: Mapping[str, Any], max_gap_seconds: float) -> ControlBundle:
    """Explicit linear interpolation preserving temporal covariance and lineage.

    Model covariance is for flattened output errors; model_cross_covariance is
    Cov(model error, flattened input observations). Both must be supplied,
    including explicit zeros when independence is a justified caller assumption.
    """
    if not isinstance(bundle, ControlBundle):
        _fail("CONTROL_BUNDLE_INVALID", "expected parsed ControlBundle")
    targets = _sequence(targets, "targets")
    gap = _number(max_gap_seconds, "max_gap_seconds")
    if gap <= 0:
        _fail("CONTROL_INTERPOLATION_GAP_INVALID", "max_gap_seconds must be positive")
    dim, count, input_size = bundle.dimension, len(targets), bundle.values_m.size
    out_size = count * dim
    if input_size + out_size > MAX_COVARIANCE_DIM:
        _fail("CONTROL_INTERPOLATION_LIMIT", "joint input/model covariance exceeds the bounded matrix limit")
    transform = np.zeros((out_size, input_size))
    rows, new_ids = [], set()
    source = _source(model_provenance)
    if source.source_id in {item.source_id for item in bundle.sources}:
        _fail("CONTROL_SOURCE_ID_DUPLICATE", "interpolation model needs a distinct provenance source ID")
    for i, target in enumerate(targets):
        item = _keys(target, {"observation_id", "left_id", "right_id", "epoch_utc"}, "interpolation target")
        identifier = _text(item["observation_id"], "target.observation_id")
        if identifier in new_ids or identifier in bundle.observation_ids:
            _fail("CONTROL_OBSERVATION_ID_DUPLICATE", "modeled observation IDs must be new and unique")
        new_ids.add(identifier)
        indices, pair = _selected(bundle, [item["left_id"], item["right_id"]])
        left, right = pair
        identity = lambda x: (x.station_id, x.support_id, x.physical_cluster_id, x.segment_id, x.role, x.benchmark_reference_id)
        if identity(left) != identity(right):
            _fail("CONTROL_INTERPOLATION_BOUNDARY", "interpolation cannot cross station/support, cluster, role, antenna or reference changes")
        if left.temporal_support != "INSTANT" or right.temporal_support != "INSTANT":
            _fail("CONTROL_INTERPOLATION_TIME_SUPPORT", "interval-mean observations require an external temporal observation model")
        epoch = utc_datetime(item["epoch_utc"], "target.epoch_utc")
        elapsed = (right.epoch_utc - left.epoch_utc).total_seconds()
        if not (left.epoch_utc < epoch < right.epoch_utc) or elapsed > gap:
            _fail("CONTROL_INTERPOLATION_OUTSIDE_SUPPORT", "targets must lie strictly inside the declared bounded observation interval")
        fraction = (epoch - left.epoch_utc).total_seconds() / elapsed
        for index, weight in zip(indices, (1.0 - fraction, fraction)):
            transform[i * dim:(i + 1) * dim, index * dim:(index + 1) * dim] = np.eye(dim) * weight
        rows.append(replace(left, observation_id=identifier, epoch_utc=epoch, source_id=source.source_id,
                            observation_mode="MODEL_EVALUATED", support_start_utc=epoch, support_end_utc=epoch,
                            lineage_ids=tuple(sorted(set(left.lineage_ids + right.lineage_ids)))))
    model_cov = covariance_matrix(model_covariance_m2, out_size, "model_covariance_m2")
    cross = finite_array(model_cross_covariance_m2, "model_cross_covariance_m2", shape=(out_size, input_size))
    joint = np.block([[bundle.covariance_m2, cross.T], [cross, model_cov]])
    covariance_matrix(joint, input_size + out_size, "joint_control_model_covariance_m2")
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            cov = transform @ bundle.covariance_m2 @ transform.T + model_cov + transform @ cross.T + cross @ transform.T
            covariance_matrix(cov, out_size, "interpolated_covariance_m2")
            values = finite_array((transform @ bundle.values_m.reshape(-1)).reshape(count, dim), "interpolated_values_m", shape=(count, dim))
    except FloatingPointError as exc:
        raise GeodeticContractError("CONTROL_NUMERICAL_INSTABILITY", "interpolation exceeds the supported numeric range") from exc
    result = replace(bundle, observations=tuple(rows), values_m=readonly(values),
                     covariance_m2=readonly(cov), sources=bundle.sources + (source,),
                     parent_bundle_ids=(bundle.bundle_id,), covariance_scope=bundle.covariance_scope + "; supplied interpolation model and full cross-covariance included",
                     import_content_sha256="", bundle_id="")
    return parse_control_bundle(result.to_dict())
