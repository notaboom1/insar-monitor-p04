"""SLC selection -> real ASF burst lookup -> conservative, explicit subset plan.

No SAR samples are fetched here. Plan consistency is necessary, not sufficient,
for scientific processing. Phase validity/ESD remain external engine checks.
"""
from __future__ import annotations
from collections import defaultdict
from typing import Any
from shapely.geometry import shape
from shapely.ops import unary_union
from .aoi import parse_aoi, buffered_aoi, coverage_fraction
from .catalogue import AsfCatalogue
from .models import DiscoveryResult, SearchRequest
from .planning import build_burst_plan, canonical_hash
from .stacks import rank_slc_stacks


def prepare_subset(discovery: DiscoveryResult, provider: AsfCatalogue) -> dict[str, Any]:
    if discovery.query_kind != "SLC" or any(p.product_type!="SLC" for p in discovery.products):
        raise ValueError("Subset preparation requires full SLC discovery metadata")
    if not discovery.catalogue_complete or not discovery.metadata_valid:
        raise ValueError("Incomplete/invalid catalogue cannot authorise a subset plan")
    # Recompute, never trust client-supplied selected flags, polygons, or stack summaries.
    area = buffered_aoi(discovery.query.aoi, discovery.query.reference_buffer_m)
    ranked = rank_slc_stacks(discovery.products,discovery.query,area,catalogue_complete=True,metadata_valid=True)
    if not ranked["selected_stacks"]:
        raise ValueError("No acceptable SLC stack; inspect temporal/coverage rejection reasons")
    products, burst_runs, errors, rejections = [], [], [], []
    expected = {}
    for stack in ranked["stacks"]:
        if not stack["selected"]: continue
        expected[stack["stack_key"]] = {e["acquisition_id"]: e for e in stack["epochs"] if e["eligible"]}
        q = SearchRequest.model_validate({**discovery.query.model_dump(mode="json"), "directions":[stack["direction"]]})
        b = provider.search(q,bursts=True,relative_orbit=stack["relative_orbit"])
        if not b.catalogue_complete or not b.metadata_valid:
            raise ValueError("Burst catalogue incomplete or invalid; no subset plan is authorised")
        burst_runs.append(b.provenance)
        slc_ids={p.granule_id.removesuffix("-SLC").removesuffix(".SAFE") for p in discovery.products
                 if p.stack_key==stack["stack_key"]}
        for product in b.products:
            if product.stack_key!=stack["stack_key"] or product.acquisition_id not in expected[stack["stack_key"]]:
                rejections.append({"granule_id":product.granule_id,"reason":"NOT_IN_SELECTED_SLC_ACQUISITIONS"})
                continue
            if not product.parent_slc_id or product.parent_slc_id not in slc_ids:
                rejections.append({"granule_id":product.granule_id,"reason":"PARENT_SLC_NOT_VERIFIED"})
                errors.append("PARENT_SLC_NOT_VERIFIED")
                continue
            products.append(product)
    merged=DiscoveryResult(query=discovery.query,processing_aoi=area,products=products,rejected=rejections,
                           catalogue_complete=True,metadata_valid=True,query_kind="BURST")
    plan=build_burst_plan(merged)
    plan.pop("manifest_hash")
    selected_ids = {gid for stack in plan["stacks"] for epoch in stack["epochs"]
                    for gid in epoch["granule_ids"]}
    accepted = [p for p in products if p.granule_id in selected_ids]
    if len({p.granule_id for p in accepted}) != len(selected_ids):
        raise ValueError("Planned burst product set is incomplete or ambiguous")
    by_epoch=defaultdict(list)
    for p in accepted: by_epoch[(p.stack_key,p.acquisition_id)].append(p)
    epoch_checks=[]
    target, processing=parse_aoi(discovery.query.aoi),parse_aoi(area)
    threshold=discovery.query.stack_policy.min_coverage_fraction
    for key, epochs in sorted(expected.items()):
        for aid, metadata in sorted(epochs.items()):
            members=by_epoch[(key,aid)]
            footprint=unary_union([shape(p.footprint) for p in members])
            tc,pc=coverage_fraction(footprint,target),coverage_fraction(footprint,processing)
            problems=[]
            if not members: problems.append("MISSING_ACQUISITION_BURSTS")
            if tc+1e-10<threshold or pc+1e-10<threshold: problems.append("INSUFFICIENT_BURST_FOOTPRINT_COVERAGE")
            if any(not p.url for p in members): problems.append("MISSING_BURST_URL")
            # Every planned swath layout must be present at every selected epoch.
            swath_epochs=[e for s in plan["stacks"] if s["stack_key"]==key for e in s["epochs"] if e["acquisition_id"]==aid]
            platform = members[0].platform if members else None
            swath_count=sum(s["stack_key"]==key and s.get("platform")==platform for s in plan["stacks"])
            if len(swath_epochs)!=swath_count or any(not e["complete_burst_set"] for e in swath_epochs):
                problems.append("INCONSISTENT_BURST_LAYOUT")
            epoch_checks.append({"stack_key":key,"acquisition_id":aid,"target_coverage_fraction":tc,
                                 "processing_coverage_fraction":pc,"problems":problems})
            errors.extend(problems)
    # Consecutive burstIndex is checkable only inside a single parent SAFE.
    # Cross-slice contiguity needs annotations and is explicitly pending.
    for stack in plan["stacks"]:
        for epoch in stack["epochs"]:
            members=[p for p in accepted if p.stack_key==stack["stack_key"] and
                     p.subswath==stack["subswath"] and p.acquisition_id==epoch["acquisition_id"]]
            parents={p.parent_slc_id for p in members}
            indices=sorted({p.burst_index for p in members if p.burst_index is not None})
            if len(parents)==1 and len(indices)==len(members):
                status="CONSECUTIVE_WITHIN_PARENT" if not indices or indices[-1]-indices[0]+1==len(indices) else "NONCONTIGUOUS_WITHIN_PARENT"
            else: status="ANNOTATION_CHECK_REQUIRED"
            epoch["contiguity_status"]=status
            if status=="NONCONTIGUOUS_WITHIN_PARENT": errors.append(status)
    known_burst_bytes=sum(e["known_slc_bytes"] for s in plan["stacks"] for e in s["epochs"])
    unknown_burst_sizes=sum(e["unknown_size_count"] for s in plan["stacks"] for e in s["epochs"])
    known_full_bytes=sum(e["known_slc_bytes"] for epochs in expected.values() for e in epochs.values())
    plan.update(schema_version="0.2", subset_status="PREPARED_METADATA_ONLY" if not errors else "BLOCKED",
                preparation_errors=sorted(set(errors)), selected_stacks=ranked["selected_stacks"],
                missing_directions=ranked["missing_directions"], requested_directions_satisfied=not ranked["missing_directions"],
                epoch_coverage_checks=epoch_checks, scene_search_provenance=discovery.provenance,
                burst_search_provenance=burst_runs,
                estimated_payload={"known_burst_bytes":known_burst_bytes,"unknown_burst_size_count":unknown_burst_sizes,
                    "known_full_slc_archive_bytes":known_full_bytes,
                    "is_download_or_peak_disk_budget":False,
                    "note":"Burst sample bytes exclude SAFE annotations, transfer encoding and temporary copies; no claimed savings percentage."},
                burst_products=[p.model_dump(mode="json") for p in accepted])
    plan["warnings"].extend(["No bytes downloaded. Earthdata authorisation is required for extraction.",
                            "ASF supports burst extraction, not arbitrary polygon cropping of complex SLC.",
                            "No automatic full-SLC fallback. Conservative burst union is not a minimum-size optimiser."])
    plan["manifest_hash"]=canonical_hash(plan)
    return plan
