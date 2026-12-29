"""Declared, acquisition-bound coarse priors for azimuth ESD corrections.

The prior is a numerical admission bound, not a result inferred from the ESD
phase fit. Its source remains a declaration unless the cited evidence is
independently reviewed.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import os
import re

from .errors import ProcessingError

SCHEMA_VERSION = "isce2-s1-esd-prior/1"
AXIS = "secondary_azimuth_sampling_row"
_ACQUISITION_ID = re.compile(r"^[0-9]{8}T[0-9]{6}$", re.ASCII)


def normalize_esd_prior(value):
    """Validate the small JSON prior contract used by PairConfig/native jobs."""
    if type(value) is not dict or set(value) != {"schema_version", "axis", "source", "pairs"}:
        raise ProcessingError("ESD_PRIOR_SCHEMA", "ESD prior needs schema_version, axis, source and pairs")
    if value["schema_version"] != SCHEMA_VERSION or value["axis"] != AXIS:
        raise ProcessingError("ESD_PRIOR_SCHEMA", f"Expected {SCHEMA_VERSION} on {AXIS}")
    source = value["source"]
    if (type(source) is not dict or set(source) - {"kind", "method", "reference", "created_utc", "evidence_path"}
            or not {"kind", "method", "reference", "created_utc"}.issubset(source)):
        raise ProcessingError("ESD_PRIOR_SOURCE", "Prior source needs kind, method, reference and created_utc")
    if (type(source["kind"]) is not str or
            source["kind"] not in {"external_measurement", "external_estimator", "published_reference", "internal_amplitude_estimator"}):
        raise ProcessingError("ESD_PRIOR_SOURCE", "Prior source kind must identify an external measurement, estimator or publication")
    for key in ("method", "reference"):
        if type(source[key]) is not str or not source[key].strip() or len(source[key]) > 1000:
            raise ProcessingError("ESD_PRIOR_SOURCE", f"Prior source {key} must be nonempty text up to 1000 characters")
    if type(source["created_utc"]) is not str:
        raise ProcessingError("ESD_PRIOR_SOURCE", "Prior source created_utc must be an ISO timestamp")
    try:
        timestamp = datetime.fromisoformat(source["created_utc"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise ProcessingError("ESD_PRIOR_SOURCE", "Prior source created_utc must be an ISO timestamp") from exc
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ProcessingError("ESD_PRIOR_SOURCE", "Prior source created_utc must include a timezone")
    normalized_source = {**source, "created_utc": timestamp.isoformat()}
    if "evidence_path" in source and (type(source["evidence_path"]) is not str
            or not source["evidence_path"].strip() or not os.path.isabs(source["evidence_path"])):
        raise ProcessingError("ESD_PRIOR_SOURCE", "evidence_path must be a nonempty absolute local path")
    pairs = value["pairs"]
    if type(pairs) is not list or not pairs:
        raise ProcessingError("ESD_PRIOR_PAIRS", "Provide at least one acquisition-pair prior")
    if source["kind"] == "internal_amplitude_estimator":
        if (source["method"] != "amplitude_ncc_spatial_holdout_v1" or
                not re.fullmatch(r"sha256:[0-9a-f]{64}", source["reference"]) or
                not source.get("evidence_path")):
            raise ProcessingError("ESD_PRIOR_SOURCE", "Internal prior requires a bound amplitude evidence report")
    normalized_pairs, seen = [], set()
    for pair in pairs:
        if (type(pair) is not dict or set(pair) != {"reference_acquisition_id", "secondary_acquisition_id",
                                                      "center_pixels", "half_width_pixels"}):
            raise ProcessingError("ESD_PRIOR_PAIRS", "Each prior pair needs exact acquisition IDs, center and half-width")
        reference, secondary = pair["reference_acquisition_id"], pair["secondary_acquisition_id"]
        if (type(reference) is not str or not _ACQUISITION_ID.fullmatch(reference)
                or type(secondary) is not str or not _ACQUISITION_ID.fullmatch(secondary)
                or reference == secondary):
            raise ProcessingError("ESD_PRIOR_PAIRS", "Prior acquisition IDs must be distinct YYYYMMDDTHHMMSS IDs")
        key = (reference, secondary)
        if key in seen:
            raise ProcessingError("ESD_PRIOR_PAIRS", "Prior acquisition pairs must be unique")
        seen.add(key)
        center, half_width = pair["center_pixels"], pair["half_width_pixels"]
        if (type(center) not in (int, float) or not math.isfinite(center)
                or type(half_width) not in (int, float) or not math.isfinite(half_width) or half_width <= 0):
            raise ProcessingError("ESD_PRIOR_BOUNDS", "Prior center must be finite and half-width finite and positive")
        normalized_pairs.append({"reference_acquisition_id": reference, "secondary_acquisition_id": secondary,
                                 "center_pixels": float(center), "half_width_pixels": float(half_width)})
    return {"schema_version": SCHEMA_VERSION, "axis": AXIS, "source": normalized_source,
            "pairs": normalized_pairs}


def prior_for_pair(value, reference_acquisition_id, secondary_acquisition_id, maximum_shift):
    """Return the exact prior entry for a pair, enforcing the configured outer cap."""
    prior = normalize_esd_prior(value)
    matches = [entry for entry in prior["pairs"]
               if entry["reference_acquisition_id"] == reference_acquisition_id
               and entry["secondary_acquisition_id"] == secondary_acquisition_id]
    if len(matches) != 1:
        raise ProcessingError("ESD_PRIOR_PAIR_MISSING", "No prior is declared for this exact reference/secondary acquisition pair")
    entry = matches[0]
    if prior["source"]["kind"] == "internal_amplitude_estimator":
        import json
        from pathlib import Path
        path = Path(prior["source"]["evidence_path"])
        try:
            if not path.is_file() or path.stat().st_size > 32 * 1024**2:
                raise ValueError("Missing or oversized amplitude evidence")
            data = path.read_bytes()
            if "sha256:" + hashlib.sha256(data).hexdigest() != prior["source"]["reference"]:
                raise ValueError("Amplitude evidence checksum changed")
            report = json.loads(data)
            keys = ("reference_acquisition_id", "secondary_acquisition_id", "center_pixels", "half_width_pixels")
            if (report.get("schema_version") != "sarvex-esd-amplitude-evidence/1" or
                    report.get("method") != prior["source"]["method"] or
                    report.get("created_utc") != prior["source"]["created_utc"] or
                    not any(all(p.get(k) == entry[k] for k in keys) for p in report["pairs"])):
                raise ValueError("Amplitude evidence does not bind this pair and interval")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ProcessingError("ESD_PRIOR_EVIDENCE", str(exc)) from exc
    created = datetime.fromisoformat(prior["source"]["created_utc"].replace("Z", "+00:00"))
    if created.astimezone(timezone.utc) > datetime.now(timezone.utc):
        raise ProcessingError("ESD_PRIOR_POSTDATED", "The declared coarse prior source must predate processing")
    if abs(entry["center_pixels"]) + entry["half_width_pixels"] > maximum_shift:
        raise ProcessingError("ESD_PRIOR_EXCEEDS_CONFIG", "The declared prior interval exceeds esd_maximum_shift")
    return {**entry, "source": prior["source"], "axis": prior["axis"],
            "prior_authenticity": "declared_not_independently_attested"}


def validate_esd_prior_scope(value, expected_pairs):
    """Require the declared prior table to cover exactly one requested job."""
    prior = normalize_esd_prior(value)
    expected = set(expected_pairs)
    actual = {(entry["reference_acquisition_id"], entry["secondary_acquisition_id"])
              for entry in prior["pairs"]}
    if actual != expected:
        missing, unused = expected - actual, actual - expected
        if missing:
            raise ProcessingError("ESD_PRIOR_PAIR_MISSING", "Prior table omits one or more exact acquisition pairs")
        if unused:
            raise ProcessingError("ESD_PRIOR_PAIR_UNUSED", "Prior table contains acquisition pairs outside this job")
    return prior


def esd_prior_sha256(value):
    """Hash the canonical full prior table for parent/child provenance."""
    prior = normalize_esd_prior(value)
    payload = json.dumps(prior, sort_keys=True, ensure_ascii=True,
                         separators=(",", ":"), allow_nan=False).encode("ascii")
    return hashlib.sha256(payload).hexdigest()


def subset_esd_prior(value, expected_pairs, *, parent_pairs=None):
    """Validate a parent scope and return only the exact pairs for one child."""
    prior = normalize_esd_prior(value)
    selected = set(expected_pairs)
    parent_scope = expected_pairs if parent_pairs is None else parent_pairs
    validate_esd_prior_scope(prior, parent_scope)
    parent_scope = set(parent_scope)
    if not selected or not selected.issubset(parent_scope):
        raise ProcessingError("ESD_PRIOR_PAIR_MISSING", "Child prior pairs must belong to the validated parent scope")
    return {**prior, "pairs": [entry for entry in prior["pairs"]
                               if (entry["reference_acquisition_id"], entry["secondary_acquisition_id"]) in selected]}
