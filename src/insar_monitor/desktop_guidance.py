"""Evidence-bounded parameter guidance for the local desktop workflow."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import zipfile


GUIDANCE_SCHEMA = "sarvex-sbas-guidance/1"
GUIDANCE_POLICY_VERSION = "sarvex-user-guidance/1.0.0"


def sbas_parameter_guidance(reader) -> dict[str, object]:
    """Return header-derived suggestions without reading raster-wide statistics.

    The guidance deliberately avoids selecting a stable spatial reference,
    coherence threshold, or uncertainty model when the input does not provide
    direct evidence for that choice.
    """
    dates = list(reader.dates)
    uncertainty_type = str(reader.uncertainty_type)
    components = bool(reader.has_components)
    valid_mask = bool(reader.has_valid_mask)
    coherence = bool(reader.has_coherence)

    recommendations: list[dict[str, object]] = []
    if dates:
        recommendations.append({
            "id": "first_epoch_datum",
            "parameter": "reference_epoch",
            "value": dates[0],
            "basis_code": "FIRST_INPUT_EPOCH_CONVENTION",
            "evidence": {"dates_first": dates[0], "date_count": len(dates)},
            "scope": "relative_temporal_datum_only",
        })
    if uncertainty_type != "NONE":
        recommendations.append({
            "id": "provided_uncertainty",
            "parameter": "uncertainty_mode",
            "value": "provided",
            "basis_code": "INPUT_UNCERTAINTY_PRESENT",
            "evidence": {"uncertainty_type": uncertainty_type,
                         "reference_pixel": (list(reader.uncertainty_reference_pixel)
                                             if reader.uncertainty_reference_pixel is not None else None)},
            "scope": "input_supplied_uncertainty",
        })
    if components:
        recommendations.append({
            "id": "same_reference_components",
            "parameter": "component_policy",
            "value": "same_reference",
            "basis_code": "INPUT_COMPONENT_LABELS_PRESENT",
            "evidence": {"components_present": True},
            "scope": "backend_component_support_rule",
        })
    elif valid_mask:
        recommendations.append({
            "id": "unavailable_components_diagnostic",
            "parameter": "component_policy",
            "value": "unavailable_declared",
            "basis_code": "COMPONENT_LABELS_MISSING_DIAGNOSTIC_ONLY",
            "evidence": {"components_present": False, "valid_mask_present": True},
            "scope": "exploratory_diagnostic_only",
        })

    manual_decisions = [
        {"parameter": "reference_pixel", "reason_code": "STABILITY_NOT_INFERABLE_FROM_HEADER"},
        {"parameter": "coherence_min", "reason_code": "COHERENCE_DISTRIBUTION_NOT_SCANNED"
         if coherence else "COHERENCE_LAYER_ABSENT"},
    ]
    if uncertainty_type == "NONE":
        manual_decisions.append({
            "parameter": "uncertainty_mode",
            "reason_code": "INPUT_HAS_NO_UNCERTAINTY_PRODUCT",
        })
    if not components and not valid_mask:
        manual_decisions.append({
            "parameter": "mask_policy",
            "reason_code": "VALIDITY_SUPPORT_NOT_DECLARED",
        })

    return {
        "schema_version": GUIDANCE_SCHEMA,
        "policy_version": GUIDANCE_POLICY_VERSION,
        "analysis_scope": "bounded_header_metadata_only",
        "facts": {
            "dates": dates,
            "first_epoch": dates[0] if dates else None,
            "epoch_count": len(dates),
            "uncertainty_type": uncertainty_type,
            "uncertainty_reference_pixel": (list(reader.uncertainty_reference_pixel)
                                            if reader.uncertainty_reference_pixel is not None else None),
            "components_present": components,
            "valid_mask_present": valid_mask,
            "coherence_present": coherence,
        },
        "recommendations": recommendations,
        "manual_decisions": manual_decisions,
        "scientific_readiness": "NOT_VALIDATED",
    }


def ps_parameter_guidance(path) -> dict[str, object]:
    """Choose only the prepared-PS execution mode supported by bounded headers."""
    from .processing.native_pipeline import (
        _pipeline_config, _prepared_ps_temporal_preflight,
    )

    config = _pipeline_config({})
    # Tiled preflight reads bounded array headers and the small date axis while
    # avoiding allocation of phase arrays, even when a standard run is too large.
    facts = _prepared_ps_temporal_preflight(path, {}, {"mode": "tiled"})
    point_count = int(facts["point_count"])
    epoch_count = int(facts["epoch_count"])
    input_bytes = int(facts["input_array_bytes"])
    estimated_bytes = (point_count * epoch_count * 8 * 14
                       + point_count * config.network_neighbors * 128
                       + input_bytes)
    standard_budget_bytes = config.max_working_memory_mb * 1024**2
    selected_mode = "standard" if estimated_bytes <= standard_budget_bytes else "tiled"
    if selected_mode == "standard" and Path(path).suffix.lower() == ".npz":
        with zipfile.ZipFile(path) as archive:
            if sum(item.file_size for item in archive.infolist()) > standard_budget_bytes:
                selected_mode = "tiled"
    if selected_mode == "standard":
        # Confirm the recommendation against the same standard-path checks used
        # by preflight; this remains a header-only inspection.
        _prepared_ps_temporal_preflight(path, {}, {"mode": "standard"})
    return {
        "schema_version": "sarvex-ps-guidance/1",
        "policy_version": GUIDANCE_POLICY_VERSION,
        "analysis_scope": "bounded_array_headers_and_date_axis_no_phase_scan",
        "facts": {
            "point_count": point_count,
            "epoch_count": epoch_count,
            "input_array_bytes": input_bytes,
            "estimated_standard_working_bytes": estimated_bytes,
            "standard_budget_bytes": standard_budget_bytes,
            "network_neighbors": config.network_neighbors,
        },
        "recommendations": [{
            "id": "prepared_ps_resource_profile",
            "parameter": "ps_execution_mode",
            "value": selected_mode,
            "basis_code": ("ESTIMATED_WORKING_SET_WITHIN_DEFAULT_BUDGET"
                           if selected_mode == "standard"
                           else "ESTIMATED_WORKING_SET_EXCEEDS_DEFAULT_BUDGET"),
            "evidence": {
                "point_count": point_count,
                "epoch_count": epoch_count,
                "estimated_standard_working_bytes": estimated_bytes,
                "standard_budget_bytes": standard_budget_bytes,
            },
            "scope": "resource_profile_only_preflight_still_required",
            "backend_tile_config": {} if selected_mode == "tiled" else None,
            "auto_apply": False,
        }],
        "manual_decisions": [{
            "parameter": "reference_point_id",
            "reason_code": "PHYSICAL_REFERENCE_NOT_INFERABLE_FROM_ARRAY_HEADERS",
        }],
        "limitations": [
            "The estimate uses declared array shapes and dtypes; no phase samples or spatial distribution were scanned.",
            "A tiled recommendation is a resource profile only; backend preflight must validate the requested window and tiles.",
        ],
        "scientific_readiness": "NOT_VALIDATED",
    }


def safe_stack_parameter_guidance(report: dict, method: str) -> dict[str, object]:
    """Derive conservative SAFE form suggestions from a verified stack report."""
    if method not in {"safe_ps", "safe_sbas"}:
        raise ValueError("SAFE guidance requires safe_ps or safe_sbas")
    if (not isinstance(report, dict)
            or report.get("status") != "MULTIBURST_STACK_ASSEMBLED_STRUCTURALLY_VALIDATED"
            or not isinstance(report.get("epochs"), list)
            or type(report.get("epoch_count")) is not int
            or report.get("epoch_count") != len(report["epochs"])
            or not report["epochs"]
            or report.get("subswath") not in {"IW1", "IW2", "IW3"}
            or report.get("polarization") not in {"VV", "VH", "HH", "HV"}):
        raise ValueError("SAFE guidance requires a structurally validated ASF stack report")
    epochs = report["epochs"]
    dates, acquisition_ids = [], []
    for index, item in enumerate(epochs):
        if (not isinstance(item, dict) or item.get("epoch_index") != index
                or not isinstance(item.get("acquired_at"), str)
                or not isinstance(item.get("acquisition_id"), str)
                or not item["acquisition_id"]):
            raise ValueError("SAFE stack report has an incomplete or unordered epoch inventory")
        try:
            acquired = datetime.fromisoformat(item["acquired_at"].replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("SAFE stack report has an invalid acquisition timestamp") from exc
        if acquired.tzinfo is None or acquired.utcoffset() is None:
            raise ValueError("SAFE stack timestamps must carry an explicit UTC offset")
        dates.append(acquired.astimezone(timezone.utc).strftime("%Y%m%d"))
        acquisition_ids.append(item["acquisition_id"])
    if (len(set(dates)) != len(dates) or dates != sorted(dates)
            or len(set(acquisition_ids)) != len(acquisition_ids)):
        raise ValueError("SAFE stack report epoch dates or acquisition IDs are not unique and chronological")

    method_minimum = 4 if method == "safe_ps" else 2
    recommendations = [
        {"id": "stack_subswath", "parameter": "swath", "value": report["subswath"],
         "basis_code": "EXACT_VERIFIED_STACK_SUBSWATH",
         "evidence": {"subswath": report["subswath"]}, "scope": "stack_selection",
         "auto_apply": True},
        {"id": "stack_polarization", "parameter": "polarization", "value": report["polarization"],
         "basis_code": "EXACT_VERIFIED_STACK_POLARIZATION",
         "evidence": {"polarization": report["polarization"]}, "scope": "stack_selection",
         "auto_apply": True},
        {"id": "first_stack_epoch_datum", "parameter": "reference_date", "value": dates[0],
         "basis_code": "FIRST_STACK_EPOCH_TEMPORAL_DATUM",
         "evidence": {"first_acquisition_id": acquisition_ids[0], "date_count": len(dates)},
         "scope": "relative_temporal_datum_only", "auto_apply": False},
        {"id": "geometry_without_esd_prior", "parameter": "coregistration", "value": "geometry",
         "basis_code": "SUPPORTED_GEOMETRY_PROFILE_NO_INFERRED_ESD_PRIOR",
         "evidence": {"method": method, "esd_prior_inferred": False},
         "scope": "processing_profile_requires_user_confirmation", "auto_apply": False},
    ]
    if method == "safe_sbas" and len(dates) >= 2:
        recommendations.append({
            "id": "sbas_chronological_connections", "parameter": "connections",
            "value": min(2, len(dates) - 1),
            "basis_code": "BOUNDED_CHRONOLOGICAL_NETWORK_STARTER",
            "evidence": {"epoch_count": len(dates), "maximum_connections": len(dates) - 1},
            "scope": "network_starter_requires_preflight", "auto_apply": False,
        })
    blockers = []
    if len(dates) < method_minimum:
        blockers.append({"code": "SAFE_STACK_EPOCHS_BELOW_METHOD_MINIMUM",
                         "required": method_minimum, "observed": len(dates)})
    manual_decisions = [
        {"parameter": "dem", "reason_code": "DEM_NOT_PRESENT_IN_STACK_REPORT"},
        {"parameter": "orbit_inputs", "reason_code": "EXACT_POEORB_NOT_PRESENT_IN_STACK_REPORT"},
        {"parameter": "selected_bursts", "reason_code": "BURST_SUPPORT_REQUIRES_DOWNSTREAM_PREFLIGHT"},
        {"parameter": "per_burst_reference", "reason_code": "SPATIAL_REFERENCE_NOT_INFERABLE_FROM_STACK_METADATA"},
        {"parameter": "esd_prior", "reason_code": "ESD_PRIOR_REQUIRED_IF_ESD_SELECTED"},
    ]
    if method == "safe_ps":
        manual_decisions.extend([
            {"parameter": "reference_point_id", "reason_code": "PS_REFERENCE_NOT_INFERABLE_FROM_STACK_METADATA"},
            {"parameter": "points", "reason_code": "PS_POINT_WINDOW_AND_STRIDE_REQUIRE_USER_SCOPE"},
        ])
    return {
        "schema_version": "sarvex-safe-guidance/1",
        "policy_version": GUIDANCE_POLICY_VERSION,
        "analysis_scope": "verified_asf_stack_report_metadata_only",
        "facts": {
            "method": method,
            "epoch_count": len(dates),
            "minimum_epochs": method_minimum,
            "dates": dates,
            "acquisition_ids": acquisition_ids,
            "subswath": report["subswath"],
            "polarization": report["polarization"],
            "selected_asset_bytes": report.get("selected_asset_bytes"),
        },
        "recommendations": recommendations,
        "manual_decisions": manual_decisions,
        "blocking_issues": blockers,
        "scientific_readiness": "NOT_VALIDATED",
    }
