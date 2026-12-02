"""Pure metadata screening. Does not estimate coherence or perpendicular baselines."""
from __future__ import annotations
from collections import defaultdict
from datetime import datetime, timezone
from statistics import median
from typing import Any
from shapely.geometry import shape, mapping
from shapely.ops import unary_union
from .aoi import coverage_fraction
from .models import Scene, SearchRequest


def _slc_identity(s: Scene):
    # ESA SLC name excluding the final checksum: alternative processings of the same slice.
    parts = s.granule_id.removesuffix("-SLC").removesuffix(".SAFE").split("_")
    return "_".join(parts[:-1]) if len(parts) >= 10 and parts[0].startswith("S1") else s.granule_id


def deduplicate_slices(scenes: list[Scene]) -> tuple[list[Scene], list[dict]]:
    chosen, discarded = {}, []
    for s in sorted(scenes, key=lambda p: (p.processing_date or datetime.min.replace(tzinfo=timezone.utc), p.granule_id)):
        key = (s.acquisition_id, _slc_identity(s))
        if key in chosen:
            discarded.append({"granule_id": chosen[key].granule_id, "reason": "ALTERNATIVE_PROCESSING_OF_SAME_SLICE"})
        chosen[key] = s
    return sorted(chosen.values(), key=lambda p: (p.acquired_at, p.granule_id)), discarded


def rank_slc_stacks(products: list[Scene], query: SearchRequest, processing_aoi: dict,
                    *, catalogue_complete: bool, metadata_valid: bool = True) -> dict[str, Any]:
    groups = defaultdict(list)
    for s in products:
        if s.product_type != "SLC":
            raise ValueError("Acquisition-stack ranking requires SLC scenes")
        if s.direction not in query.directions or s.polarization != query.polarization:
            raise ValueError("Stack member disagrees with request")
        if not query.start <= s.acquired_at < query.end:
            raise ValueError("Stack member is outside the requested interval")
        groups[s.stack_key].append(s)
    processing = shape(processing_aoi)
    # parse_aoi handles FeatureCollection as well as geometry/Feature.
    from .aoi import parse_aoi
    target = parse_aoi(query.aoi)
    policy = query.stack_policy
    stacks = []
    for key, candidates in sorted(groups.items()):
        scenes, duplicates = deduplicate_slices(candidates)
        by_epoch = defaultdict(list)
        for s in scenes:
            by_epoch[s.acquisition_id].append(s)
        epochs = []
        for aid, members in sorted(by_epoch.items()):
            footprint = unary_union([shape(s.footprint) for s in members])
            acquisition_time = min(s.acquired_at for s in members)
            tc, pc = coverage_fraction(footprint, target), coverage_fraction(footprint, processing)
            reasons = []
            if tc + 1e-10 < policy.min_coverage_fraction:
                reasons.append("INCOMPLETE_TARGET_COVERAGE")
            if pc + 1e-10 < policy.min_coverage_fraction:
                reasons.append("INCOMPLETE_PROCESSING_COVERAGE")
            if any(not s.url for s in members):
                reasons.append("MISSING_DOWNLOAD_URL")
            epochs.append({"acquisition_id": aid, "acquired_at": acquisition_time.isoformat(),
                           "scene_ids": [s.granule_id for s in members],
                           "target_coverage_fraction": tc, "processing_coverage_fraction": pc,
                           "coverage_geometry": mapping(footprint.intersection(processing)),
                           "eligible": not reasons, "rejection_reasons": reasons,
                           "known_slc_bytes": sum(s.size_bytes or 0 for s in members),
                           "unknown_size_count": sum(s.size_bytes is None for s in members)})
        epochs.sort(key=lambda e: (e["acquired_at"], e["acquisition_id"]))
        valid = [e for e in epochs if e["eligible"]]
        dates = [datetime.fromisoformat(e["acquired_at"]) for e in valid]
        gaps = [(b-a).total_seconds()/86400 for a,b in zip(dates, dates[1:])]
        span = (dates[-1]-dates[0]).total_seconds()/86400 if dates else 0
        requested = (query.end-query.start).total_seconds()/86400
        fraction = span/requested
        leading = (dates[0]-query.start).total_seconds()/86400 if dates else None
        trailing = (query.end-dates[-1]).total_seconds()/86400 if dates else None
        reasons = []
        if not catalogue_complete: reasons.append("SEARCH_TRUNCATED")
        if not metadata_valid: reasons.append("INVALID_PROVIDER_METADATA")
        if len(valid) < policy.min_acquisitions: reasons.append("TOO_FEW_COMPLETE_ACQUISITIONS")
        if fraction < policy.min_temporal_fraction: reasons.append("INSUFFICIENT_TEMPORAL_SPAN")
        if gaps and max(gaps) > policy.max_gap_days: reasons.append("TEMPORAL_GAP_EXCEEDS_POLICY")
        if leading is not None and max(leading, trailing) > policy.max_edge_gap_days:
            reasons.append("PERIOD_EDGES_NOT_COVERED")
        platforms = sorted({s.platform for s in scenes})
        stacks.append({"stack_key": key, "direction": scenes[0].direction,
                       "relative_orbit": scenes[0].relative_orbit, "polarization": scenes[0].polarization,
                       "platforms": platforms, "scene_count": len(scenes), "raw_scene_count": len(candidates),
                       "acquisition_count": len(epochs), "complete_acquisition_count": len(valid),
                       "epochs": epochs, "discarded": duplicates,
                       "start": dates[0].isoformat() if dates else None,
                       "end": dates[-1].isoformat() if dates else None,
                       "temporal_span_days": span, "requested_span_fraction": fraction,
                       "max_gap_days": max(gaps) if gaps else None,
                       "median_gap_days": median(gaps) if gaps else None,
                       "leading_gap_days": leading, "trailing_gap_days": trailing,
                       "eligible": not reasons, "rejection_reasons": reasons,
                       "selected": False, "status": "METADATA_CANDIDATE" if not reasons else "REJECTED",
                       "warnings": ["PHASE_VALID_SAMPLES_BASELINES_NOT_VALIDATED"] +
                           (["CROSS_PLATFORM_COMPATIBILITY_NOT_VALIDATED"] if len(platforms)>1 else [])})
    selected = {}
    for direction in query.directions:
        candidates = [s for s in stacks if s["direction"] == direction and s["eligible"]]
        # Deterministic lexicographic ranking, not an unexplained scientific quality score.
        candidates.sort(key=lambda s: (-s["complete_acquisition_count"], -s["requested_span_fraction"],
                                       s["max_gap_days"] or 0, s["stack_key"]))
        if candidates:
            candidates[0]["selected"] = True
            candidates[0]["selection_reason"] = "MOST_COMPLETE_EPOCHS_THEN_SPAN_THEN_SMALLEST_MAX_GAP"
            selected[direction] = candidates[0]["stack_key"]
    missing = [d for d in query.directions if d not in selected]
    status = "READY_FOR_SUBSET_PREPARATION" if not missing else ("PARTIAL_DIRECTIONS" if selected else "NO_ACCEPTABLE_STACK")
    if not catalogue_complete: status = "BLOCKED_TRUNCATED"
    if not metadata_valid: status = "BLOCKED_INVALID_METADATA"
    return {"stacks": stacks, "selected_stacks": selected, "missing_directions": missing, "selection_status": status}
