"""Strict, executable result comparison with explicit datum and provenance.

A numerical comparison is scoped to common selected point IDs in the supplied
anchor's spatial component and to exactly matching dates. It does not prove
physical accuracy, reference stability, StaMPS algorithm equivalence, or
Windows release readiness. Provenance fields are checked for consistency; this
module cannot independently attest who produced a reference file.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re

import numpy as np
from scipy.io import loadmat

from .io import Result, json_safe
from .model import InputError


COMPARISON_SCHEMA = "psinsar.comparison/1"
REFERENCE_SCHEMA = "psinsar.reference/1"


def _integer_vector(value, name):
    a = np.asarray(value)
    if a.ndim != 1 or a.dtype.kind not in "iuf":
        raise InputError(f"{name} must be a one-dimensional integer-valued array")
    if a.dtype.kind == "f":
        if not np.isfinite(a).all() or np.any(a != np.floor(a)) or np.any(np.abs(a) > 2 ** 53):
            raise InputError(f"{name} contains invalid or inexact floating-point IDs")
    if a.dtype.kind == "u" and np.any(a > np.iinfo(np.int64).max):
        raise InputError(f"{name} exceeds the supported int64 range")
    return a.astype(np.int64)


def _dates(value, name):
    a = np.asarray(value)
    if a.ndim != 1 or len(a) < 2:
        raise InputError(f"{name} must contain at least two acquisition dates")
    if a.dtype.kind == "M":
        days = a.astype("datetime64[D]")
        if np.any(np.isnat(days)) or not np.all(a == days):
            raise InputError(f"{name} must contain valid whole calendar days")
    elif a.dtype.kind in "SUO":
        text = [v.decode("utf-8") if isinstance(v, bytes) else str(v) for v in a]
        if any(not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) for v in text):
            raise InputError(f"{name} must use YYYY-MM-DD dates")
        try:
            text = [date.fromisoformat(v).isoformat() for v in text]
            days = np.asarray(text, dtype="datetime64[D]")
        except ValueError as exc:
            raise InputError(f"{name} contains an invalid calendar date") from exc
    else:
        raise InputError(f"{name} has an unsupported date representation")
    if np.any(np.diff(days).astype(int) <= 0):
        raise InputError(f"{name} must be unique and strictly increasing")
    return days


def _validate_result(result: Result, name: str):
    required = ("point_ids", "dates", "displacement_mm", "velocity_mm_year", "component_labels")
    missing = [key for key in required if key not in result.arrays]
    if missing:
        raise InputError(f"{name} is missing required arrays: {', '.join(missing)}")
    ids = _integer_vector(result.arrays["point_ids"], f"{name}.point_ids")
    if len(np.unique(ids)) != len(ids):
        raise InputError(f"{name}.point_ids must be unique")
    dates = _dates(result.arrays["dates"], f"{name}.dates")
    labels = _integer_vector(result.arrays["component_labels"], f"{name}.component_labels")
    if labels.shape != ids.shape or np.any(labels < 0):
        raise InputError(f"{name}.component_labels must provide a nonnegative component for every point")
    displacement = np.asarray(result.displacement_mm, dtype=float)
    velocity = np.asarray(result.velocity_mm_year, dtype=float)
    if displacement.shape != (len(ids), len(dates)) or velocity.shape != ids.shape:
        raise InputError(f"{name} displacement/velocity shapes do not match point IDs and dates")
    if np.any(np.isinf(displacement)) or np.any(np.isinf(velocity)):
        raise InputError(f"{name} contains infinite output values; use NaN for unsupported observations")
    fit_ok = np.asarray(result.arrays.get("fit_ok", np.ones(len(ids), dtype=bool)))
    if fit_ok.shape != ids.shape or fit_ok.dtype.kind not in "buif" or not np.isin(fit_ok, [0, 1]).all():
        raise InputError(f"{name}.fit_ok must contain one Boolean flag per point")
    if not isinstance(result.metadata, dict):
        raise InputError(f"{name} metadata must be an object")
    return ids, dates, labels, displacement, velocity, fit_ok.astype(bool)


def _positive_metadata(metadata, key, name):
    try:
        value = float(metadata[key])
    except (KeyError, ValueError, TypeError) as exc:
        raise InputError(f"{name} requires explicit {key}") from exc
    if not np.isfinite(value) or value <= 0:
        raise InputError(f"{name}.{key} must be finite and positive")
    return value


def _metadata_compatibility(candidate, reference):
    for key, expected in (("displacement_units", "mm"), ("velocity_units", "mm/year")):
        if candidate.get(key) != expected or reference.get(key) != expected:
            raise InputError(f"Both results must explicitly declare {key}={expected!r}")
    sign = candidate.get("los_positive")
    if sign not in {"towards_satellite", "away_from_satellite"} or reference.get("los_positive") != sign:
        raise InputError("LOS sign conventions must be explicit and identical; no sign is guessed")
    wavelength = _positive_metadata(candidate, "wavelength_m", "candidate")
    reference_wavelength = _positive_metadata(reference, "wavelength_m", "reference")
    if not np.isclose(wavelength, reference_wavelength, rtol=1e-10, atol=1e-12):
        raise InputError("Radar wavelengths differ")
    if "phase_convention" in candidate or "phase_convention" in reference:
        if candidate.get("phase_convention") != reference.get("phase_convention"):
            raise InputError("Declared phase conventions differ or are missing in one result")
    if "year_days" in candidate or "year_days" in reference:
        year = _positive_metadata(candidate, "year_days", "candidate")
        ref_year = _positive_metadata(reference, "year_days", "reference")
        if not np.isclose(year, ref_year, rtol=0, atol=1e-10):
            raise InputError("Velocity year definitions differ")
    return wavelength, sign


def _provenance(candidate, reference, required):
    if not isinstance(required, bool):
        raise InputError("require_provenance must be Boolean")
    issues = []
    repository = reference.get("upstream_repository")
    if not isinstance(repository, str) or not repository.strip():
        issues.append("reference.upstream_repository is missing")
    commit = reference.get("upstream_commit")
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", commit):
        issues.append("reference.upstream_commit must be an exact 40-digit Git SHA")
    source = reference.get("validation_source")
    if source not in {"StaMPS", "independent_control"}:
        issues.append("reference.validation_source must be StaMPS or independent_control")
    candidate_hash, reference_hash = candidate.get("input_sha256"), reference.get("source_input_sha256")
    for value, name in ((candidate_hash, "candidate.input_sha256"), (reference_hash, "reference.source_input_sha256")):
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", value):
            issues.append(f"{name} must be an exact SHA-256")
    if isinstance(candidate_hash, str) and isinstance(reference_hash, str) and candidate_hash.lower() != reference_hash.lower():
        issues.append("candidate and reference source input SHA-256 values differ")
    if required and issues:
        raise InputError("Reference provenance is insufficient: " + "; ".join(issues))
    return {
        "required": required, "consistent": not issues, "issues": issues,
        "validation_source": source, "upstream_repository": repository,
        "upstream_commit": commit, "candidate_input_sha256": candidate_hash,
        "reference_source_input_sha256": reference_hash,
        "reference_execution_independently_attested": False,
    }


def _statistics(difference):
    data = np.asarray(difference, dtype=float)
    data = data[np.isfinite(data)]
    if not len(data):
        return {"count": 0, "rmse": None, "bias": None, "mean_absolute": None,
                "median": None, "p95_absolute": None, "max_absolute": None}
    return {
        "count": len(data), "rmse": float(np.sqrt(np.mean(data ** 2))),
        "bias": float(np.mean(data)), "mean_absolute": float(np.mean(np.abs(data))),
        "median": float(np.median(data)), "p95_absolute": float(np.quantile(np.abs(data), .95)),
        "max_absolute": float(np.max(np.abs(data))),
    }


def compare_results(
    candidate: Result,
    reference: Result,
    *,
    reference_point_id: int,
    reference_date: str,
    velocity_tolerance_mm_year: float = .5,
    displacement_tolerance_mm: float = 1.,
    min_common_points: int = 10,
    require_provenance: bool = True,
) -> dict:
    """Compare results after only explicit spatial and temporal rebasing.

    There is no fitted offset, fitted ramp, sign search, temporal interpolation,
    trend removal, or silent date cropping. Primary error statistics omit the
    deterministic anchor row and reference-date column. A numerical pass
    requires complete common support and every compared error to stay within
    the specified tolerances. Other components are explicitly out of scope.
    """
    if isinstance(reference_point_id, (bool, np.bool_)) or not isinstance(reference_point_id, (int, np.integer)):
        raise InputError("reference_point_id must be an integer")
    if isinstance(min_common_points, (bool, np.bool_)) or not isinstance(min_common_points, (int, np.integer)) or min_common_points < 2:
        raise InputError("min_common_points must be an integer of at least two")
    for value, name in ((velocity_tolerance_mm_year, "velocity_tolerance_mm_year"), (displacement_tolerance_mm, "displacement_tolerance_mm")):
        if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.integer, np.floating)) or not np.isfinite(value) or value < 0:
            raise InputError(f"{name} must be finite and nonnegative")
    ci, cd, cl, cx, cv, cf = _validate_result(candidate, "candidate")
    ri, rd, rl, rx, rv, rf = _validate_result(reference, "reference")
    wavelength, sign = _metadata_compatibility(candidate.metadata, reference.metadata)
    provenance = _provenance(candidate.metadata, reference.metadata, require_provenance)
    if not np.array_equal(cd, rd):
        raise InputError("Acquisition dates must match exactly; date subsets and interpolation are not permitted")
    if not isinstance(reference_date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", reference_date):
        raise InputError("reference_date must be an explicit YYYY-MM-DD calendar date")
    try:
        chosen_date = np.datetime64(date.fromisoformat(reference_date), "D")
    except ValueError as exc:
        raise InputError("reference_date is invalid") from exc
    date_index = np.flatnonzero(cd == chosen_date)
    if not len(date_index):
        raise InputError("reference_date is absent from the exact common acquisition list")
    epoch = int(date_index[0])
    ca, ra = np.flatnonzero(ci == reference_point_id), np.flatnonzero(ri == reference_point_id)
    if not len(ca) or not len(ra):
        raise InputError("The requested reference_point_id must be selected in both results")
    ca, ra = int(ca[0]), int(ra[0])
    if not cf[ca] or not rf[ra] or not np.isfinite(cv[ca]) or not np.isfinite(rv[ra]) or not np.isfinite(cx[ca, epoch]) or not np.isfinite(rx[ra, epoch]):
        raise InputError("The common anchor must have a valid velocity and displacement at reference_date in both results")
    common_ids, cindex, rindex = np.intersect1d(ci, ri, return_indices=True)
    same_candidate_component = cl[cindex] == cl[ca]
    same_reference_component = rl[rindex] == rl[ra]
    mismatch = same_candidate_component != same_reference_component
    in_scope = same_candidate_component & same_reference_component
    ids, cc, rr = common_ids[in_scope], cindex[in_scope], rindex[in_scope]
    if len(ids) < min_common_points:
        raise InputError(f"Only {len(ids)} common selected points share the anchor component; need {min_common_points}")
    # Double differences implement precisely the explicitly requested datum.
    c_spatial = cx[cc] - cx[ca]
    r_spatial = rx[rr] - rx[ra]
    c_aligned = c_spatial - c_spatial[:, [epoch]]
    r_aligned = r_spatial - r_spatial[:, [epoch]]
    difference = c_aligned - r_aligned
    velocity_difference = (cv[cc] - cv[ca]) - (rv[rr] - rv[ra])
    fit_ok = cf[cc] & rf[rr]
    non_anchor = ids != reference_point_id
    non_reference = np.arange(len(cd)) != epoch
    eligible_velocity = np.isfinite(velocity_difference) & fit_ok & non_anchor
    eligible_series = np.isfinite(difference) & fit_ok[:, None] & non_anchor[:, None] & non_reference[None, :]
    velocity_metrics = _statistics(velocity_difference[eligible_velocity])
    displacement_metrics = _statistics(difference[eligible_series])
    total_velocity = int(non_anchor.sum())
    total_series = total_velocity * int(non_reference.sum())
    velocity_fraction = velocity_metrics["count"] / total_velocity if total_velocity else 0.
    series_fraction = displacement_metrics["count"] / total_series if total_series else 0.
    complete = velocity_fraction == 1.0 and series_fraction == 1.0
    velocity_pass = velocity_metrics["max_absolute"] is not None and velocity_metrics["max_absolute"] <= velocity_tolerance_mm_year
    displacement_pass = displacement_metrics["max_absolute"] is not None and displacement_metrics["max_absolute"] <= displacement_tolerance_mm
    cycle_mm = wavelength * 500.0
    errors = difference[eligible_series]
    nearest = np.rint(errors / cycle_mm)
    cycle_tolerance = min(float(displacement_tolerance_mm), cycle_mm * .1)
    near_cycles = (np.abs(nearest) >= 1) & (np.abs(errors - nearest * cycle_mm) <= cycle_tolerance)
    adjacent = np.isfinite(difference[:, 1:]) & np.isfinite(difference[:, :-1]) & fit_ok[:, None] & non_anchor[:, None]
    jumps = np.diff(difference, axis=1)[adjacent]
    jump_cycles = np.rint(jumps / cycle_mm)
    near_jumps = (np.abs(jump_cycles) >= 1) & (np.abs(jumps - jump_cycles * cycle_mm) <= cycle_tolerance)
    checks = {
        "exact_dates": True, "compatible_units_sign_wavelength": True,
        "minimum_common_points": True, "anchor_component_membership_consistent": not bool(np.any(mismatch)),
        "complete_common_valid_support": complete,
        "velocity_all_errors_within_tolerance": bool(velocity_pass),
        "displacement_all_errors_within_tolerance": bool(displacement_pass),
    }
    passed = all(checks.values())
    warnings = [
        "Numerical agreement is scoped to the reported common points and dates and does not establish scientific accuracy or production readiness.",
        "The input provenance declarations are consistency-checked, not independently attested executions.",
        "Integer-cycle-like differences are diagnostics, not a proof of their physical cause.",
    ]
    if not require_provenance:
        warnings.append("Provenance enforcement was explicitly disabled; this comparison cannot establish a trusted upstream benchmark.")
    if not complete:
        warnings.append("Missing or rejected observations reduce the paired support; a numerical pass is withheld.")
    if np.any(mismatch):
        warnings.append("The two products disagree about membership of the anchor's connected component.")
    if np.any(~in_scope):
        warnings.append("Common points outside the shared anchor component are explicitly excluded; they require separate anchors and comparisons.")
    return json_safe({
        "schema": COMPARISON_SCHEMA, "status": "NUMERICAL_PASS" if passed else "NUMERICAL_FAIL",
        "numerical_pass": passed, "scientific_validated": False, "production_ready": False,
        "checks": checks, "provenance": provenance,
        "scope": {
            "reference_point_id": int(reference_point_id), "reference_date": str(chosen_date),
            "dates": cd.astype(str).tolist(), "compared_point_ids": ids.tolist(),
            "candidate_selected_points": len(ci), "reference_selected_points": len(ri),
            "common_selected_points_all_components": len(common_ids), "common_points_in_scope": len(ids),
            "candidate_anchor_component_label": int(cl[ca]), "reference_anchor_component_label": int(rl[ra]),
            "component_membership_mismatch_point_ids": common_ids[mismatch].tolist(),
            "common_points_outside_scope": common_ids[~in_scope].tolist(),
            "candidate_only_point_count": len(ci) - len(common_ids), "reference_only_point_count": len(ri) - len(common_ids),
            "los_positive": sign, "wavelength_m": wavelength,
            "alignment": "subtract common spatial anchor, then chosen temporal reference; no fitted trends, ramps, sign changes or arbitrary offsets",
            "deterministic_anchor_and_reference_excluded_from_error_statistics": True,
        },
        "tolerances": {"velocity_mm_year": float(velocity_tolerance_mm_year), "displacement_mm": float(displacement_tolerance_mm),
                       "criterion": "maximum absolute error on complete common support"},
        "velocity_mm_year": velocity_metrics, "displacement_mm": displacement_metrics,
        "support": {"paired_velocity_points": velocity_metrics["count"], "expected_velocity_points": total_velocity,
                    "velocity_valid_fraction": velocity_fraction, "paired_displacement_samples": displacement_metrics["count"],
                    "expected_displacement_samples": total_series, "displacement_valid_fraction": series_fraction,
                    "points_with_rejected_fit": ids[~fit_ok].tolist()},
        "datum_adjustments_mm": {"candidate_reference_date_after_spatial_rebase": _statistics(c_spatial[:, epoch]),
                                 "reference_reference_date_after_spatial_rebase": _statistics(r_spatial[:, epoch])},
        "integer_cycle_diagnostics": {
            "one_cycle_los_mm": cycle_mm, "near_cycle_tolerance_mm": cycle_tolerance,
            "samples_near_nonzero_integer_cycle": int(near_cycles.sum()),
            "fraction_near_nonzero_integer_cycle": float(np.mean(near_cycles)) if len(near_cycles) else None,
            "maximum_absolute_nearest_cycle": float(np.max(np.abs(nearest))) if len(nearest) else None,
            "adjacent_date_differences_near_nonzero_integer_cycle": int(near_jumps.sum()),
        },
        "warnings": warnings,
    })


def _mat_text(value):
    a = np.asarray(value)
    if a.ndim == 0:
        v = a.item()
        return v.decode("utf-8") if isinstance(v, bytes) else str(v)
    if a.dtype.kind in "SU":
        return "".join(a.astype(str).ravel())
    raise InputError("MAT text field has an unsupported representation")


def load_reference_mat(path) -> Result:
    """Read the explicit -v7 MATLAB export contract, never guess StaMPS fields.

    Fields: reference_schema, point_ids, dates_yyyymmdd, displacement_mm,
    velocity_mm_year, component_labels, metadata_json, optional fit_ok.
    This supports MATLAB v5/v7 MAT files; v7.3 is deliberately not guessed.
    """
    path = Path(path)
    try:
        raw = loadmat(path, simplify_cells=True)
    except (ValueError, OSError, NotImplementedError) as exc:
        raise InputError("Cannot read the reference MAT file; export using the supplied -v7 helper") from exc
    required = ("reference_schema", "point_ids", "dates_yyyymmdd", "displacement_mm", "velocity_mm_year", "component_labels", "metadata_json")
    missing = [key for key in required if key not in raw]
    if missing:
        raise InputError(f"Reference MAT is missing fields: {', '.join(missing)}")
    if _mat_text(raw["reference_schema"]) != REFERENCE_SCHEMA:
        raise InputError("Unsupported reference MAT schema")
    try:
        metadata = json.loads(_mat_text(raw["metadata_json"]))
    except (json.JSONDecodeError, ValueError) as exc:
        raise InputError("Reference metadata_json is not valid JSON") from exc
    if not isinstance(metadata, dict):
        raise InputError("Reference metadata_json must describe an object")
    ids = _integer_vector(np.asarray(raw["point_ids"]).reshape(-1), "reference.point_ids")
    dates_raw = np.asarray(raw["dates_yyyymmdd"]).reshape(-1)
    dates = []
    for value in dates_raw:
        if isinstance(value, (int, float, np.integer, np.floating)):
            if not np.isfinite(value) or value != int(value):
                raise InputError("Reference numeric dates must be whole calendar days")
            # The supplied exporter normalizes to YYYYMMDD strings. This
            # compatibility branch accepts explicit numeric YYYYMMDD/datenum.
            if value >= 10000000:
                text = str(int(value))
            else:
                try:
                    text = (datetime.fromordinal(int(value)) - timedelta(days=366)).strftime("%Y%m%d")
                except (ValueError, OverflowError) as exc:
                    raise InputError("Reference MATLAB date number is invalid") from exc
        else:
            text = _mat_text(value)
        if not re.fullmatch(r"\d{8}", text):
            raise InputError("Reference dates_yyyymmdd must contain eight-digit dates")
        try:
            dates.append(datetime.strptime(text, "%Y%m%d").date().isoformat())
        except ValueError as exc:
            raise InputError("Reference date is not a valid calendar day") from exc
    displacement = np.asarray(raw["displacement_mm"], dtype=float)
    if displacement.ndim == 1 and (len(ids) == 1 or len(dates) == 1):
        displacement = displacement.reshape(len(ids), len(dates))
    result = Result(arrays={
        "point_ids": ids, "dates": np.asarray(dates, dtype="datetime64[D]"),
        "component_labels": _integer_vector(np.asarray(raw["component_labels"]).reshape(-1), "reference.component_labels"),
        "displacement_mm": displacement,
        "velocity_mm_year": np.asarray(raw["velocity_mm_year"], dtype=float).reshape(-1),
        "fit_ok": np.asarray(raw.get("fit_ok", np.ones(len(ids), dtype=bool))).reshape(-1),
    }, metadata=metadata, artifacts={"reference_mat": str(path.resolve())})
    _validate_result(result, "reference")
    return result
