"""Check ESD provenance and corroboration before a joint scene can be published.

This is an admission policy, not an estimator. Convergence tests alone do not
separate a burst-dependent phase step from a real sampling-row offset.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math

from isce2_s1.errors import ProcessingError
from isce2_s1.esd_prior import normalize_esd_prior, validate_esd_prior_scope

from .desktop_jobs import atomic_json, parse_json


def _pair(entry):
    return (entry["reference_acquisition_id"], entry["secondary_acquisition_id"])


def normalize_control(control, scope):
    if isinstance(control, str):
        control = parse_json(control, limit=512 * 1024)
    if (
        type(control) is not dict
        or set(control) != {"schema_version", "direction", "track", "polarization", "by_swath"}
        or control["schema_version"] != "sarvex-esd-control/1"
        or type(control["track"]) is not int
        or any(control[k] != scope[k] for k in ("direction", "track", "polarization"))
        or type(control["by_swath"]) is not dict
        or set(control["by_swath"]) != set(scope["swaths"])
    ):
        raise ValueError("ESD_CONTROL_SCOPE: expected the planned pass, track, polarization and exact IW set")
    normalized = {}
    for iw, value in control["by_swath"].items():
        table = normalize_esd_prior(value)
        source = table["source"]
        if (
            source["kind"] != "external_measurement"
            or "evidence_path" in source
            or datetime.fromisoformat(source["created_utc"]) > datetime.now(timezone.utc)
        ):
            raise ValueError(
                "ESD_CONTROL_SOURCE: use independent measurements, with an inline source and date"
            )
        normalized[iw] = table
    return {**control, "by_swath": normalized}


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ProcessingError("ESD_CHECK_INVALID", "Expected a finite, signed ESD observation")
    return float(value)


def evaluate_swath(iw, stack, table):
    """Report the original and applied shifts in the same sensor sampling axis."""
    pair = stack["config"]
    dates = set(stack["dates"]) - {stack["reference_date"]}
    if (
        not dates
        or pair["swath"] != iw
        or set(stack["coregistered"]) != dates
        or set(stack["esd_priors"]) != dates
    ):
        raise ProcessingError("ESD_CHECK_INVALID", "Missing or mismatched ESD preparation scope")
    expected = [_pair(stack["esd_priors"][d]) for d in sorted(dates)]
    controls = {}
    if table is not None:
        try:
            table = validate_esd_prior_scope(table, expected)
        except ProcessingError as exc:
            raise ProcessingError("ESD_CONTROL_REJECTED", f"{iw} {exc}") from exc
        controls = {_pair(p): p for p in table["pairs"]}
        if (
            table["source"]["reference"].strip().casefold()
            == pair["esd_prior"]["source"]["reference"].strip().casefold()
        ):
            raise ProcessingError(
                "ESD_CONTROL_SOURCE", "The prior and independent check cite the same source"
            )
    results = []
    for date in sorted(dates):
        entry = stack["coregistered"][date]["esd"]
        prior = stack["esd_priors"][date]
        first, second = _pair(prior)
        center = _number(prior["center_pixels"])
        applied = _number(entry["accumulated_shift_pixels"])
        residual = _number(entry["residual_offset_pixels"])
        tolerance = _number(pair["esd_residual_tolerance_pixels"])
        if (
            entry.get("applied") is not True
            or entry.get("prior") != prior
            or first[:8] != stack["reference_date"]
            or second[:8] != date
            or not 0 < tolerance < _number(prior["half_width_pixels"])
            or abs(applied - center) > prior["half_width_pixels"]
            or _number(entry["residual_tolerance_pixels"]) != tolerance
            or abs(residual) > tolerance
        ):
            raise ProcessingError("ESD_CHECK_INVALID", "ESD receipt is inconsistent with the admitted prior")
        # Reuse the configured convergence tolerance only as a trigger for review.
        # It is not a confidence interval or a geodetic accuracy bound.
        needs_check = abs(applied - center) > tolerance
        check = controls.get((first, second))
        line = dict(
            swath=iw,
            date=date,
            reference_acquisition_id=first,
            secondary_acquisition_id=second,
            prior_center_px=center,
            applied_px=applied,
            change_px=applied - center,
            residual_px=residual,
            tolerance_px=tolerance,
        )
        if check is None:
            state = "NEEDS_CONTROL" if needs_check else "WITHIN_PRIOR_TOLERANCE"
        else:
            measured = check["center_pixels"]
            radius = check["half_width_pixels"]
            line.update(control_px=measured, control_half_width_px=radius)
            if abs(applied - measured) > radius:
                state = "CONTRADICTED"
            elif needs_check and abs(center - measured) <= radius:
                state = "INCONCLUSIVE"
            else:
                state = "CORROBORATED"
        results.append(dict(line, state=state))
    return results


def check_esd(target, spec, prepared):
    """Write all reasons before raising so the user can review every rejected pair."""
    if not any(v.get("esd") is not None for v in prepared.values()):
        if spec.get("esd_control") is not None:
            raise ProcessingError(
                "ESD_CONTROL_SCOPE", "Geometry-only preparation cannot consume ESD controls"
            )
        return None
    control = spec.get("esd_control")
    digest = None
    if control is not None:
        control = normalize_control(control, spec["esd_scope"])
        digest = hashlib.sha256(
            json.dumps(control, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        ).hexdigest()
    rows = []
    for iw, item in prepared.items():
        if item.get("esd") is None:
            raise ProcessingError("ESD_CHECK_INVALID", "Cannot mix ESD and geometry-only preparations")
        rows.extend(evaluate_swath(iw, item["esd"], control["by_swath"][iw] if control else None))
    blocked = [r for r in rows if r["state"] not in ("CORROBORATED", "WITHIN_PRIOR_TOLERANCE")]
    summary = dict(
        rows=len(rows),
        blocked=len(blocked),
        control_sha256=digest,
        external_authenticity_verified=False,
        max_change_px=max(abs(r["change_px"]) for r in rows),
    )
    atomic_json(target / "esd-check.json", dict(summary=summary, pairs=rows, scientific_acceptance=False))
    if blocked:
        reasons = ", ".join(
            f"{r['swath']}/{r['date']} {r['change_px']:+.6g} px ({r['state']})" for r in blocked[:8]
        )
        code = "ESD_CONTROL_REQUIRED" if control is None else "ESD_CONTROL_REJECTED"
        raise ProcessingError(
            code,
            f"{len(blocked)} ESD pair(s) need an independent offset check. {reasons}. See esd-check.json",
        )
    return summary
