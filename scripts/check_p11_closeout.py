"""Conservative P1.1 evidence ledger; missing science gates cannot become PASS."""
import hashlib
import json
import sys
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / "src"))
from insar_monitor.provenance import atomic_json


def read(name):
    path = repo / "work" / name
    data = path.read_bytes()
    if len(data) > 16*1024**2:
        raise RuntimeError("Evidence JSON exceeds ledger bound")
    evidence[name] = hashlib.sha256(data).hexdigest()
    return json.loads(data)


evidence = {}
pair = read("p11-controlled-offline-pair-v4-20261010.json")
samples = read("p11-controlled-sample-equality-20261010.json")
imports = read("p11-controlled-input-import-20261010.json")
parents = read("parent-slcs-two-pass-20261010-v3.json")
live = read("xml-live-resume-ae15a1222eae42439ba027affbbfd820/result.json")
orbits = read("precise-orbit-provenance-0df401101f3e4dc7beecc574b93805ae/result.json")
official_geometry = read("snap-windows-pair-20261009/cross-epoch-official-eof-20261010.json")
ground_mapping = read("common-ground-radar-mapping-v2-20261010.json")
observed = read("p11-observed-amplitude-summary-final-20261011.json")
third = read("controlled-third-epoch-20261011-73aad3b91d4348a4b71abd94f32aca54/result.json")
same_platform = read("same-platform-control-20261011/snap-v4/aoi-patch-diagnostics.json")
same_platform_execution = read("same-platform-control-20261011/snap-v4/execution.json")
same_platform_samples = read("same-platform-control-20261011/snap-v3/source-equality.json")
geometric_phase = read("same-platform-control-20261011/snap-v5-geometric-phase/geometric-phase-audit.json")
overlap_phase = read("same-platform-control-20261011/snap-v6-overlap-phase/overlap-phase-audit.json")
orbit_phase_controls = read("same-platform-control-20261011/native-orbit-phase-controls.json")
within_epoch_ground = read("same-platform-control-20261011/within-epoch-common-ground-amplitude.json")
esd_control = read("same-platform-control-20261011/snap-v10-esd-control/esd-audit.json")
esd_sensitivity = read("same-platform-control-20261011/esd-estimator-sensitivity.json")
esd_blocks = read("same-platform-control-20261011/snap-v19-direct-blocks-ordered-sources/block-audit.json")
isce2_reference_metadata = read("isce2-safe-metadata-20210101-20261011.json")
isce2_secondary_metadata = read("isce2-safe-metadata-20210113-20261011.json")
isce2_payload_windows = read("isce2-safe-window-read-20261011.json")
isce2_valid_payload_windows = read("isce2-safe-valid-payload-window-20261011.json")
fine_grid_aoi_support = read("kyiv-pilot-2km-aoi-support-5m-20261012.json")
one_m_aoi_support = read("kyiv-pilot-2km-aoi-support-1m-20261012.json")
approved_layout = read("kyiv-pilot-2km-january-2021-2burst-subset.json")
acquisition_attempts = {
    name: read(name) for name in (
        "p11-authorized-layout-tiff-acquisition-20261012.json",
        "p11-authorized-layout-tiff-acquisition-20261012-retry1.json",
        "p11-authorized-layout-tiff-acquisition-20261012-retry2.json",
        "p11-authorized-layout-tiff-acquisition-20261012-retry3.json",
        "p11-authorized-layout-tiff-acquisition-20261012-retry4.json",
        "p11-authorized-layout-tiff-acquisition-20261012-retry5.json",
        "p11-authorized-layout-tiff-acquisition-20261012-retry6.json",
        "p11-authorized-layout-tiff-acquisition-20261012-retry7.json",
        "p11-authorized-layout-tiff-acquisition-20261012-retry8.json",
        "p11-authorized-layout-tiff-acquisition-20261012-retry9.json",
        "p11-authorized-layout-tiff-acquisition-20261012-retry10.json",
    )
}
imported = {item["granule"] + ".tiff": item["sha256"] for item in imports["inputs"] if item["kind"] == "tiff"}
parent_hashes = {burst["file_name"]: burst["source_sha256"] for product in parents["products"] for burst in product["bursts"]}
source_hashes = {digest for epoch in samples["epochs"].values() for path, digest in epoch["input_sha256"].items() if path.endswith("asset.tiff")}
lineage_matches = imported == parent_hashes and source_hashes == set(imported.values())
known_tiff_granules = {
    item["granule"] for item in imports["inputs"] if item["kind"] == "tiff"
} | {
    item["granule"] for item in third["inputs"] if item["kind"] == "tiff"
}
planned_bursts = approved_layout["burst_products"]
missing_planned_bursts = [item for item in planned_bursts if item["granule_id"] not in known_tiff_granules]
missing_planned_dates = sorted({item["acquired_at"][:10] for item in missing_planned_bursts})
layout_inventory = {
    "status": "PASSED" if len(planned_bursts) == 22
        and len(known_tiff_granules) == 6
        and len(missing_planned_bursts) == 16
        and len(missing_planned_dates) == 8
        and sum(item["size_bytes"] for item in missing_planned_bursts) == 2405510720
        else "FAILED",
    "planned_epochs": 11,
    "planned_directions": {"ASCENDING": 6, "DESCENDING": 5},
    "planned_burst_payloads": len(planned_bursts),
    "retained_burst_payloads": len(known_tiff_granules),
    "retained_payload_dates": sorted({
        item["acquired_at"][:10] for item in planned_bursts
        if item["granule_id"] in known_tiff_granules
    }),
    "missing_dates": missing_planned_dates,
    "missing_burst_payloads": len(missing_planned_bursts),
    "missing_metadata_payload_bytes": sum(item["size_bytes"] for item in missing_planned_bursts),
    "limitation": "Nominal TIFF sizes from the metadata-only plan; excludes XML/orbits and is not an observed transfer measurement",
}
size_preflight = acquisition_attempts["p11-authorized-layout-tiff-acquisition-20261012-retry6.json"]
preflight_tiff_bytes = sum(size_preflight.get("content_lengths", {}).values())
preflight_success_ids = {
    probe["granule"] for probe in size_preflight.get("probe_responses", [])
    if probe.get("http_status") == 206
    and probe.get("content_length") == "1"
    and isinstance(probe.get("content_range"), str)
}
prior_response_body_bytes = sum(
    report.get("current_preflight_and_auth_response_body_bytes",
               (report.get("response_body_budget") or {}).get("consumed_bytes", 0))
    for report in acquisition_attempts.values()
)
acquisition = acquisition_attempts["p11-authorized-layout-tiff-acquisition-20261012-retry10.json"]
acquisition_inputs = acquisition.get("inputs", [])
acquired_by_id = {item.get("granule"): item for item in acquisition_inputs}
expected_missing_by_id = {item["granule_id"]: item for item in missing_planned_bursts}
measured_sizes_by_id = size_preflight.get("content_lengths", {})
authorized_layout_acquisition_valid = (
    acquisition.get("status") == "AUTHORIZED_BURST_TIFF_INPUTS_CACHED_NOT_ASSEMBLED"
    and len(acquisition_inputs) == 16
    and set(acquired_by_id) == set(expected_missing_by_id)
    and set(measured_sizes_by_id) == set(expected_missing_by_id)
    and all(acquired_by_id[key].get("bytes") == measured_sizes_by_id[key]
            and isinstance(acquired_by_id[key].get("sha256"), str)
            and len(acquired_by_id[key]["sha256"]) == 64
            and acquired_by_id[key].get("cache_hit") is True
            for key in expected_missing_by_id)
    and acquisition.get("response_body_budget", {}).get("consumed_bytes") == 0
    and prior_response_body_bytes <= acquisition.get("authorized_response_body_cap_bytes", 0)
)
newly_downloaded_tiffs = sum(
    not item.get("cache_hit", True)
    for report in acquisition_attempts.values()
    for item in report.get("completed_tiff_inputs", [])
) + sum(
    not item.get("cache_hit", True)
    for report in acquisition_attempts.values()
    for item in report.get("inputs", [])
)
newly_downloaded_tiff_bytes = sum(
    item.get("bytes", 0)
    for report in acquisition_attempts.values()
    for item in report.get("completed_tiff_inputs", [])
    if not item.get("cache_hit", True)
) + sum(
    item.get("bytes", 0)
    for report in acquisition_attempts.values()
    for item in report.get("inputs", [])
    if not item.get("cache_hit", True)
)
actual_size_preflight = {
    "status": "MEASURED_AND_COMPLETE_TRANSFER_WITHIN_CAP" if authorized_layout_acquisition_valid else "MEASURED_BUT_ACQUISITION_INCOMPLETE",
    "original_preflight_status": size_preflight.get("status"),
    "measured_burst_tiff_count": len(size_preflight.get("content_lengths", {})),
    "successful_one_byte_range_probe_count": len(preflight_success_ids),
    "measured_tiff_payload_bytes": preflight_tiff_bytes,
    "cumulative_response_body_bytes_in_attempts": prior_response_body_bytes,
    "newly_downloaded_tiff_payload_bytes": newly_downloaded_tiff_bytes,
    "response_overhead_bytes": prior_response_body_bytes - newly_downloaded_tiff_bytes,
    "authorized_response_body_cap_bytes": size_preflight.get("authorized_response_body_cap_bytes"),
    "cap_remaining_bytes": acquisition.get("authorized_response_body_cap_bytes", 0) - prior_response_body_bytes,
    "full_tiff_transfers": newly_downloaded_tiffs,
    "network_requests_across_attempts": sum(report.get("network_requests", 0) for report in acquisition_attempts.values()),
    "limitation": "Content-Length probes and payload response bodies are measured across retained acquisition reports; complete local TIFF receipts establish cache integrity, not SAFE/phase/scientific validity",
}
gates = {
    "selected_two_epoch_two_burst_layout": {"status": "PASSED" if len(pair["inputs"]) == 8 and all(pair[s]["annotation"]["burst_count"] == 2 for s in ("reference", "secondary")) else "FAILED",
        "scope": "Selected ASC/087 IW2/VV pair only; not all requested ASC/DESC epochs"},
    "safe_structure": {"status": "PASSED" if pair["status"] == "MULTIBURST_PAIR_STRUCTURALLY_VALIDATED_NOT_INSAR_READY" else "FAILED"},
    "assembly_samples_and_parent_lineage": {"status": "PASSED" if lineage_matches and samples["complex_samples_compared"] == parents["complex_samples_compared"] == 155767352 and samples["mismatching_complex_samples"] == parents["mismatching_complex_samples"] == 0 else "FAILED",
        "lineage_hashes_match": lineage_matches, "scope": "Four retained bursts, exact I/Q preservation"},
    "real_local_input_cache_and_offline_assembly": {"status": "PASSED" if pair["offline"] and all(i["cache_hit"] for i in pair["inputs"]) and pair["response_body_budget"]["consumed_bytes"] == 0 else "FAILED"},
    "live_controlled_transfer_and_range_resume": {"status": "PASSED" if live["status"] == "PASSED" and live["metadata_sha256_matches_retained"] and live["range_resume_proven"] and live["request_count"] <= 16 and live["response_body_budget"]["consumed_bytes"] <= 16777216 and live["tiff_or_slc_downloads"] == 0 and third["live_tiff_resume_proven"] and third["requests"] <= 32 and third["response_body_budget"]["consumed_bytes"] <= 768*1024**2 and third["mismatching_complex_samples"] == 0 else "OPEN", "metadata_transfer_verified": live["metadata_sha256_matches_retained"], "range_resume_proven": live["range_resume_proven"], "live_tiff_resume_proven": third["live_tiff_resume_proven"], "scope": "Selected XML plus one deliberately interrupted Jan-13 TIFF; no full-stack claim"},
    "authorized_layout_tiff_acquisition": {"status": "PASSED" if authorized_layout_acquisition_valid else "OPEN", "completed_selected_tiffs": len(acquired_by_id), "expected_selected_tiffs": len(expected_missing_by_id), "all_cached_and_sha256_verified": authorized_layout_acquisition_valid, "cumulative_response_body_bytes": prior_response_body_bytes, "authorized_response_body_cap_bytes": acquisition.get("authorized_response_body_cap_bytes"), "scope": "Sixteen missing January burst TIFF payloads; 22 planned files now present including six retained inputs; not assembled or science validated"},
    "full_aoi_valid_sample_coverage": {"status": "OPEN", "reason": "A 1 m annotation-geolocation grid now supports all 4,100,550 sampled AOI centres in the Jan-01/Jan-13 pair; exact area coverage and independent geolocation/interpolation acceptance remain unavailable"},
    "independent_cross_burst_cross_slice_spatial_continuity": {"status": "OPEN", "official_orbit_labels_match": all(p.get("matches_retained_orbit_label") for p in orbits["products"]), "official_eof_geometry_diagnostic": official_geometry["status"], "common_ground_mapping_diagnostic": ground_mapping["status"], "observed_amplitude_diagnostic": observed["status"], "reason": "Nine interior AOI patches and sparse overlap patches support model image correspondence; varying within-epoch burst residuals and phase/subpixel acceptance remain unresolved"},
    "independent_phase_esd_acceptance": {"status": "OPEN", "same_platform_diagnostic": same_platform["status"], "same_platform_execution": same_platform_execution["status"], "same_platform_read_samples": same_platform_samples["complex_samples_compared"], "same_platform_read_mismatches": same_platform_samples["mismatching_complex_samples"], "median_complex_coherence_no_flat_earth_removal": same_platform["median_complex_coherence_no_flat_earth_removal"], "reason": "Same-platform deramped AOI patches measured, without geometric phase removal or independent phase/ESD acceptance"},
    "broader_approved_layout": {"status": "OPEN", "additional_selected_epoch_status": third["status"], "planned_layout_inventory": layout_inventory, "actual_size_preflight": actual_size_preflight, "authorized_layout_tiff_acquisition": "PASSED" if authorized_layout_acquisition_valid else "OPEN", "reason": "All 22 planned January burst TIFF payloads are now cached with verified local SHA-256 receipts. They have not been assembled and SAFE/orbit validation, complete AOI support, spatial continuity, independent phase/ESD acceptance and scientific readiness remain open"},
}
gates["independent_phase_esd_acceptance"]["geometric_phase_diagnostic"] = geometric_phase["status"]
gates["independent_phase_esd_acceptance"]["geometric_phase_patch_medians"] = geometric_phase["medians"]
gates["independent_phase_esd_acceptance"]["candidate_overlap_diagnostic"] = overlap_phase["status"]
gates["independent_phase_esd_acceptance"]["reason"] = "Geometric phase algebra, direct model centres and 74411 candidate overlap pairs measured; no independent phase criterion, accepted correspondence or ESD acceptance"
gates["independent_phase_esd_acceptance"]["orbit_model_sensitivity"] = orbit_phase_controls["status"]
gates["independent_phase_esd_acceptance"]["original_eof_model_residual_rad"] = orbit_phase_controls["original_eof_model_residual_rad"]
gates["independent_cross_burst_cross_slice_spatial_continuity"]["within_epoch_common_ground_diagnostic"] = within_epoch_ground["status"]
gates["independent_cross_burst_cross_slice_spatial_continuity"]["within_epoch_amplitude_summaries"] = within_epoch_ground["summaries"]
gates["independent_phase_esd_acceptance"]["native_esd_diagnostic"] = esd_control["status"]
gates["independent_phase_esd_acceptance"]["native_esd_shifts_pixels"] = esd_control["native_estimated_shifts_pixels"]
gates["independent_phase_esd_acceptance"]["native_estimator_sensitivity"] = esd_sensitivity["status"]
gates["independent_phase_esd_acceptance"]["average_minus_periodogram_pixels"] = esd_sensitivity["average_minus_periodogram_pixels"]
gates["independent_phase_esd_acceptance"]["native_block_sensitivity"] = esd_blocks["status"]
gates["independent_phase_esd_acceptance"]["native_block_method_summaries"] = esd_blocks["methods"]
gates["independent_phase_esd_acceptance"]["reason"] = "Native ESD completed and same-ground intra-epoch amplitude checked; native internal thresholds are not independent scientific acceptance, one-overlap precision and continuity remain unaccepted"
isce2_pair_metadata = [isce2_reference_metadata, isce2_secondary_metadata]
metadata_read = {
    "status": "PASSED" if all(
        item["status"] == "ISCE2_SAFE_METADATA_PARSE_SUCCEEDED"
        and item["scientific_readiness"] == "NOT_VALIDATED"
        and item["input"]["measurement_payload_opened"] is False
        and item["execution_boundary"]["sar_pixel_samples_read"] == 0
        and item["execution_boundary"]["network_requests"] == 0
        and item["execution_boundary"]["full_stack_executed"] is False
        for item in isce2_pair_metadata
    ) else "FAILED",
    "reader": isce2_reference_metadata["runtime"]["reader"],
    "scope": "Jan-01/Jan-13 SAFE annotations/manifests plus retained precise EOFs; metadata only",
    "safe_names": [item["input"]["safe_name"] for item in isce2_pair_metadata],
    "measurement_payloads_opened": [item["input"]["measurement_payload_opened"] for item in isce2_pair_metadata],
    "sar_pixel_samples_read": sum(item["execution_boundary"]["sar_pixel_samples_read"] for item in isce2_pair_metadata),
    "orbit_state_vectors_loaded": [item["parsed_metadata"]["orbit_state_vectors_loaded"] for item in isce2_pair_metadata],
    "annotation_orbit_fallback": "UNRESOLVED_ORBIT2SCH_NATIVE_SYMBOL",
}
payload_window_read = {
    "status": "PASSED" if isce2_payload_windows["status"] == "ISCE2_GDAL_SELECTED_TIFF_WINDOWS_READ_SUCCEEDED"
        and isce2_payload_windows["scientific_readiness"] == "NOT_VALIDATED"
        and len(isce2_payload_windows["inputs"]) == 2
        and all(item["band_type"] == "CInt16" and len(item["requested_payload_windows"]) == 3 for item in isce2_payload_windows["inputs"])
        and isce2_payload_windows["execution_boundary"]["requested_sample_values_total"] == 1536
        and isce2_payload_windows["execution_boundary"]["network_requests"] == 0
        and isce2_payload_windows["execution_boundary"]["whole_tiff_scan"] is False
        and isce2_payload_windows["execution_boundary"]["full_stack_executed"] is False
        else "FAILED",
    "scope": "Three 32x8 windows from each selected TIFF; GDAL block row extent is recorded separately",
    "requested_sample_values": isce2_payload_windows["execution_boundary"]["requested_sample_values_total"],
    "sample_values_in_touched_gdal_blocks": isce2_payload_windows["execution_boundary"]["sample_values_in_touched_gdal_blocks"],
    "physical_bytes_read_from_disk_measured": isce2_payload_windows["execution_boundary"]["physical_bytes_read_from_disk_measured"],
}
valid_payload_windows = [window for item in isce2_valid_payload_windows["inputs"] for window in item["windows"]]
valid_payload_window_read = {
    "status": "PASSED" if isce2_valid_payload_windows["status"] == "ANNOTATION_SUPPORTED_TIFF_WINDOW_READ_COMPLETED"
        and isce2_valid_payload_windows["scientific_readiness"] == "NOT_VALIDATED"
        and len(isce2_valid_payload_windows["inputs"]) == 2
        and all(len(item["windows"]) == 2 for item in isce2_valid_payload_windows["inputs"])
        and len(valid_payload_windows) == 4
        and all(window["annotation_supported_sample_positions"] == 256
                and window["outside_annotation_support_positions"] == 0
                and window["finite_values"] == 256
                for window in valid_payload_windows)
        and isce2_valid_payload_windows["execution_boundary"]["requested_sample_values_total"] == 1024
        and isce2_valid_payload_windows["execution_boundary"]["tiff_full_scan"] is False
        and isce2_valid_payload_windows["execution_boundary"]["network_requests"] == 0
        and isce2_valid_payload_windows["execution_boundary"]["full_stack_executed"] is False
        else "FAILED",
    "scope": "One 32x8 annotation-supported window per burst in each existing Jan-01/Jan-13 TIFF",
    "requested_sample_values": isce2_valid_payload_windows["execution_boundary"]["requested_sample_values_total"],
    "annotation_supported_sample_positions": sum(window["annotation_supported_sample_positions"] for window in valid_payload_windows),
    "finite_values": sum(window["finite_values"] for window in valid_payload_windows),
    "zero_values_inside_annotation_support": sum(window["zero_values_inside_annotation_support"] for window in valid_payload_windows),
}
fine_grid_aoi_support_read = {
    "status": "PASSED" if fine_grid_aoi_support["status"] == "FINE_GRID_AOI_VALID_SAMPLE_SUPPORT_ESTIMATE"
        and fine_grid_aoi_support["scientific_readiness"] == "NOT_VALIDATED"
        and fine_grid_aoi_support["pair_validation_status"] == "SELECTED_THIRD_EPOCH_STRUCTURALLY_VALIDATED_NOT_INSAR_READY"
        and fine_grid_aoi_support["aoi_support"]["sampling"]["spacing_m"] == 5.0
        and fine_grid_aoi_support["aoi_support"]["sampling"]["sampled_aoi_centres"] == 164000
        and all(fine_grid_aoi_support["aoi_support"][side]["valid_support_centres"] == 164000
                and fine_grid_aoi_support["aoi_support"][side]["unlocated_centres"] == 0
                for side in ("reference", "secondary"))
        and fine_grid_aoi_support["aoi_support"]["pair_common_valid_support_centres"] == 164000
        and fine_grid_aoi_support["aoi_support"]["pair_common_valid_support_sample_fraction"] == 1.0
        and fine_grid_aoi_support["execution_boundary"]["sar_pixel_samples_read"] == 0
        and fine_grid_aoi_support["execution_boundary"]["network_requests"] == 0
        and fine_grid_aoi_support["execution_boundary"]["full_stack_executed"] is False
        else "FAILED",
    "scope": "January 1 / January 13 pair; 5 m annotation-geolocation sample grid",
    "sampled_centres": fine_grid_aoi_support["aoi_support"]["sampling"]["sampled_aoi_centres"],
    "pair_common_valid_support_centres": fine_grid_aoi_support["aoi_support"]["pair_common_valid_support_centres"],
    "pair_common_valid_support_sample_fraction": fine_grid_aoi_support["aoi_support"]["pair_common_valid_support_sample_fraction"],
    "limitation": "A finer sampled estimate only; AOI acceptance gate remains OPEN",
}
one_m_aoi_support_read = {
    "status": "PASSED" if one_m_aoi_support["status"] == "FINE_GRID_AOI_VALID_SAMPLE_SUPPORT_ESTIMATE"
        and one_m_aoi_support["scientific_readiness"] == "NOT_VALIDATED"
        and one_m_aoi_support["pair_validation_status"] == "SELECTED_THIRD_EPOCH_STRUCTURALLY_VALIDATED_NOT_INSAR_READY"
        and one_m_aoi_support["aoi_support"]["spacing_m"] == 1.0
        and one_m_aoi_support["aoi_support"]["sampled_aoi_centres"] == 4100550
        and all(one_m_aoi_support["aoi_support"][side]["valid"] == 4100550
                and one_m_aoi_support["aoi_support"][side]["located"] == 4100550
                and one_m_aoi_support["aoi_support"][side]["valid_per_burst"] == [4100550, 0]
                for side in ("reference", "secondary"))
        and one_m_aoi_support["aoi_support"]["pair_common_valid_support_centres"] == 4100550
        and one_m_aoi_support["aoi_support"]["pair_common_valid_support_sample_fraction"] == 1.0
        and one_m_aoi_support["execution_boundary"]["sar_pixel_samples_read"] == 0
        and one_m_aoi_support["execution_boundary"]["network_requests"] == 0
        and one_m_aoi_support["execution_boundary"]["full_stack_executed"] is False
        else "FAILED",
    "scope": "January 1 / January 13 pair; 1 m annotation-geolocation sample grid",
    "sampled_centres": one_m_aoi_support["aoi_support"]["sampled_aoi_centres"],
    "reference_supported_centres": one_m_aoi_support["aoi_support"]["reference"]["valid"],
    "secondary_supported_centres": one_m_aoi_support["aoi_support"]["secondary"]["valid"],
    "pair_common_valid_support_centres": one_m_aoi_support["aoi_support"]["pair_common_valid_support_centres"],
    "pair_common_valid_support_sample_fraction": one_m_aoi_support["aoi_support"]["pair_common_valid_support_sample_fraction"],
    "limitation": "One-metre sampled estimate only; exact area and independent interpolation acceptance remain open",
}
atomic_json(repo / "work/p11-closeout-ledger-20261012.json", {
    "p11_status": "OPEN", "scientific_readiness": "NOT_VALIDATED", "gates": gates,
    "diagnostics": {
        "isce2_safe_metadata_read": metadata_read,
        "isce2_safe_payload_window_read": payload_window_read,
        "isce2_safe_valid_payload_window_read": valid_payload_window_read,
        "fine_grid_aoi_valid_sample_support": fine_grid_aoi_support_read,
        "one_m_aoi_valid_sample_support": one_m_aoi_support_read,
        "approved_layout_inventory": layout_inventory,
        "approved_layout_actual_size_preflight": actual_size_preflight,
    },
    "evidence_sha256": evidence, "live_new_tiff_downloads": sum(i["kind"] == "tiff" and not i["cache_hit"] for i in third["inputs"]), "authorized_layout_tiff_downloads": newly_downloaded_tiffs, "full_parent_slc_downloads_in_this_increment": 0,
    "limitation": "This ledger checks consistency of retained evidence; it cannot certify missing independent science gates"})
print(json.dumps({"p11_status": "OPEN", "passed_gates": sum(g["status"] == "PASSED" for g in gates.values()),
                  "open_gates": sum(g["status"] == "OPEN" for g in gates.values())}))
