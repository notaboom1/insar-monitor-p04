"""Burst acquisition planning. No mixing of tracks or silently shrinking burst sets."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any
from shapely.geometry import shape
from shapely.ops import unary_union

from .aoi import coverage_fraction, parse_aoi
from .models import DiscoveryResult, Scene


def canonical_hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _preferred(scene: Scene) -> tuple:
    return (scene.processing_date or datetime.min.replace(tzinfo=timezone.utc), scene.granule_id)


def build_burst_plan(discovery: DiscoveryResult) -> dict[str, Any]:
    if not discovery.catalogue_complete:
        raise ValueError("Cannot plan from a truncated catalogue")
    if not discovery.metadata_valid:
        raise ValueError("Cannot plan from invalid provider metadata")
    if any(s.product_type != "BURST" for s in discovery.products):
        raise ValueError("Burst planning needs BURST results, not full SLC scene footprints")
    groups: dict[tuple[str, str, str], list[Scene]] = defaultdict(list)
    for scene in discovery.products:
        if not scene.full_burst_id or not scene.subswath:
            raise ValueError("Missing burst identity")
        # Plan independent swaths. Their eventual phase mosaicking is an engine-level task.
        groups[(scene.stack_key, scene.subswath, scene.platform)].append(scene)
    stacks = []
    discarded = []
    for (stack_key, swath, platform), scenes in sorted(groups.items()):
        by_acquisition: dict[str, dict[str, Scene]] = defaultdict(dict)
        required = sorted({s.full_burst_id for s in scenes})
        for s in scenes:
            existing = by_acquisition[s.acquisition_id].get(s.full_burst_id)
            if existing is None:
                by_acquisition[s.acquisition_id][s.full_burst_id] = s
            else:
                chosen, rejected = sorted([existing, s], key=_preferred, reverse=True)
                by_acquisition[s.acquisition_id][s.full_burst_id] = chosen
                discarded.append({"granule_id": rejected.granule_id, "reason": "Alternative processing of same burst/acquisition"})
        epochs = []
        for acquisition_id, available in sorted(by_acquisition.items()):
            chosen = sorted(available.values(), key=lambda s: (s.acquired_at, s.granule_id))
            missing = sorted(set(required) - set(available))
            warnings = ["VALID_SAMPLES_AND_CONTIGUITY_NOT_VALIDATED", "ESD_OVERLAP_NOT_VALIDATED"]
            if len(required) < 2:
                warnings.append("SINGLE_BURST: NESD overlap support is absent; expand plan or validate alternative coregistration")
            epochs.append({
                "acquisition_id": acquisition_id, "acquired_at": min(s.acquired_at for s in chosen).isoformat(),
                "granule_ids": [s.granule_id for s in chosen], "missing_full_burst_ids": missing,
                "complete_burst_set": not missing,
                "known_slc_bytes": sum(s.size_bytes or 0 for s in chosen),
                "unknown_size_count": sum(s.size_bytes is None for s in chosen),
                "warnings": warnings,
            })
        epochs.sort(key=lambda e: e["acquired_at"])
        stacks.append({
            "stack_key": stack_key, "platform": platform, "subswath": swath,
            "required_full_burst_ids": required,
            "epochs": epochs, "complete_acquisition_count": sum(e["complete_burst_set"] for e in epochs),
            "platforms": [platform],
            "scientific_readiness": "NOT_VALIDATED",
        })
    selected_ids = {granule_id for stack in stacks for epoch in stack["epochs"]
                    for granule_id in epoch["granule_ids"]}
    body = {
        "schema_version": "0.1", "kind": "acquisition_plan_not_deformation",
        "query": discovery.query.model_dump(mode="json"), "processing_aoi": discovery.processing_aoi,
        "stacks": stacks, "discarded": discarded, "catalogue_rejections": discovery.rejected,
        "provider": "ASF", "download_strategy": "burst2safe_explicit_granules",
        "full_slc_fallback_allowed": False,
        "burst_products": [scene.model_dump(mode="json") for scene in discovery.products
                           if scene.granule_id in selected_ids],
        "warnings": [
            "Required burst IDs are a conservative UNION. Missing dates remain explicitly excluded.",
            "Single-swath plans are not mosaicked full-AOI products.",
            "Revalidate exact downloaded bursts, overlap, orbit/IPF compatibility and coverage before InSAR.",
        ],
    }
    body["manifest_hash"] = canonical_hash(body)
    return body


def prepare_catalogued_burst_plan(discovery: DiscoveryResult) -> dict[str, Any]:
    """Prepare a direct ASF burst search for review and explicit stack preflight.

    The resulting plan remains metadata-only. Coverage uses catalogue footprints
    and does not establish valid SAR sample support or scientific readiness.
    """
    plan = build_burst_plan(discovery)
    products = [Scene.model_validate(item) for item in plan["burst_products"]]
    target = parse_aoi(discovery.query.aoi)
    processing = parse_aoi(discovery.processing_aoi)
    by_acquisition: dict[tuple[str, str], list[Scene]] = defaultdict(list)
    for scene in products:
        by_acquisition[(scene.stack_key, scene.acquisition_id)].append(scene)

    checks = []
    problems = [] if products else ["NO_BURST_PRODUCTS"]
    threshold = discovery.query.stack_policy.min_coverage_fraction
    for (stack_key, acquisition_id), scenes in sorted(by_acquisition.items()):
        footprint = unary_union([shape(scene.footprint) for scene in scenes])
        target_fraction = coverage_fraction(footprint, target)
        processing_fraction = coverage_fraction(footprint, processing)
        local_problems = []
        if target_fraction + 1e-10 < threshold or processing_fraction + 1e-10 < threshold:
            local_problems.append("INSUFFICIENT_BURST_FOOTPRINT_COVERAGE")
        check = {"stack_key": stack_key, "acquisition_id": acquisition_id,
                 "target_coverage_fraction": target_fraction,
                 "processing_coverage_fraction": processing_fraction, "problems": local_problems}
        checks.append(check)
        problems.extend(local_problems)

    directions = {scene.direction for scene in products}
    missing_directions = [direction for direction in discovery.query.directions if direction not in directions]
    plan.pop("manifest_hash")
    plan.update(
        schema_version="0.2",
        subset_status="PREPARED_METADATA_ONLY" if not problems else "BLOCKED",
        preparation_errors=sorted(set(problems)),
        selected_stacks={},
        missing_directions=missing_directions,
        requested_directions_satisfied=not missing_directions,
        epoch_coverage_checks=checks,
        scene_search_provenance=discovery.provenance,
        burst_search_provenance=[],
        estimated_payload={
            "known_burst_bytes": sum(scene.size_bytes or 0 for scene in products),
            "unknown_burst_size_count": sum(scene.size_bytes is None for scene in products),
            "is_download_or_peak_disk_budget": False,
            "note": "Catalogue burst byte hints exclude SAFE annotations, transfer encoding and temporary copies.",
        },
        warnings=[*plan["warnings"],
                  "Direct ASF burst search is metadata-only; no bytes were downloaded.",
                  "Revalidate downloaded manifests, parent-SLC lineage, valid samples, overlap and orbit/IPF compatibility before processing."],
    )
    plan["manifest_hash"] = canonical_hash(plan)
    return plan
