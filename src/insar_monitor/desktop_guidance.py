"""Evidence-bounded parameter guidance for the local desktop workflow."""
from __future__ import annotations


GUIDANCE_SCHEMA = "sarvex-sbas-guidance/1"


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
