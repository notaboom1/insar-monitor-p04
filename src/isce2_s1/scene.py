"""Embedded multi-burst, multi-IW-swath processing on one geographic grid.

Radar products retain their original provenance. Only wrapped complex data
are merged. Spatial phase ties are measured, and unwrapping runs afterward.
No external executable, automatic download, or implicit grid selection is used.
"""
from __future__ import annotations

from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
import shutil
import time

import numpy as np

from . import __version__
from .archive_safe_reader import ArchiveMember, archive_verification_session
from .acceptance import processing_engine_session
from .errors import ProcessingError
from .filtering import goldstein_filter
from .geometry import RegularDEM
from .mosaic import (GeoGrid, MosaicConfig, RadarLayer, measure_overlaps,
                     mosaic_pair, solve_stack_phase_offsets)
from .pipeline import PairConfig, _dem_identity, prepare_swath, process_pair
from .esd_prior import esd_prior_sha256, subset_esd_prior, validate_esd_prior_scope
from .runtime import (Deadline, check_cancelled, close_memmaps, reserve_output, write_json,
                      sha256_file, input_fingerprints, source_digest_session)
from .stack import process_stack


def _tagged_progress(progress, **tags):
    if progress is None:
        return None
    return lambda event: progress({**event, **tags})


def _options(config, mosaic_config, grid, swaths, dem, export_mintpy):
    config = PairConfig() if config is None else config
    if not isinstance(config, PairConfig):
        raise ProcessingError("CONFIG_TYPE", "config must be PairConfig")
    config.validate()
    if not isinstance(grid, GeoGrid):
        raise ProcessingError("MOSAIC_GRID", "Supply an explicit GeoGrid with pixel-centre coordinates")
    mosaic_config = (MosaicConfig(memory_limit_mb=config.memory_limit_mb, tile_rows=config.tile_rows)
                     if mosaic_config is None else mosaic_config)
    if not isinstance(mosaic_config, MosaicConfig):
        raise ProcessingError("MOSAIC_CONFIG", "mosaic_config must be MosaicConfig")
    mosaic_config.validate(grid)
    if (not isinstance(swaths, (list, tuple)) or not swaths or len(set(swaths)) != len(swaths)
            or any(name not in {"IW1", "IW2", "IW3"} for name in swaths)):
        raise ProcessingError("SCENE_SWATHS", "Choose distinct IW1, IW2 and/or IW3 swaths explicitly")
    swaths = tuple(sorted(swaths))
    if export_mintpy and not config.unwrap:
        raise ProcessingError("UNWRAPPING_REQUIRED", "HDF5 exchange requires successful post-mosaic unwrapping")
    dem_path = Path(dem) if isinstance(dem, (str, Path)) else None
    terrain = RegularDEM.load(dem_path) if dem_path is not None else dem
    if not isinstance(terrain, RegularDEM):
        raise ProcessingError("DEM_TYPE", "Supply a RegularDEM or a DEM file with ellipsoidal heights")
    return config, mosaic_config, swaths, terrain, dem_path


def _prepare_scene(safe, orbit, swaths, config):
    prepared = {name: prepare_swath(safe, orbit, replace(config, swath=name)) for name in swaths}
    first = prepared[swaths[0]]
    signature = lambda s: (s.platform, s.absolute_orbit, s.relative_orbit, s.direction, s.polarization)
    if any(signature(s) != signature(first) for s in prepared.values()):
        raise ProcessingError("SCENE_IDENTITY", "Selected swaths must belong to the same platform, pass, orbit and polarization")
    if any(s.acquisition_id[:8] != first.acquisition_id[:8] for s in prepared.values()):
        raise ProcessingError("SCENE_DATE_BOUNDARY", "Subswath annotations cross UTC dates; assemble a consistent acquisition-date mapping before scene processing")
    # TOPS subswaths start at different fractional times. Absolute orbit and
    # the explicit SAFE path identify their shared reference acquisition.
    identity = f"{first.platform}:{first.absolute_orbit}:{Path(safe).resolve()}"
    return prepared, first.acquisition_id[:8], identity


def _prepare_stack_sources(acquisitions, swaths, config, cancelled):
    if isinstance(acquisitions, dict):
        if set(acquisitions) != set(swaths):
            raise ProcessingError("SCENE_SWATHS", "Mapped acquisitions must contain exactly the requested subswaths")
        per_swath = acquisitions
    elif isinstance(acquisitions, (list, tuple)):
        per_swath = {name: acquisitions for name in swaths}
    else:
        raise ProcessingError("ACQUISITION_INPUT", "Supply acquisitions as a list or an explicit mapping of subswath lists")
    by_swath, inputs = {}, []
    for name in swaths:
        selected = per_swath[name]
        if not isinstance(selected, (list, tuple)) or len(selected) < 2:
            raise ProcessingError("STACK_TOO_SMALL", "Every selected subswath requires at least two acquisitions")
        by_date = {}
        for item in selected:
            check_cancelled(cancelled)
            if not isinstance(item, dict) or "safe" not in item or set(item) - {"safe", "orbit"}:
                raise ProcessingError("ACQUISITION_INPUT", "Each acquisition has safe and optional orbit paths")
            swath = prepare_swath(item["safe"], item.get("orbit"), replace(config, swath=name))
            date = swath.acquisition_id[:8]
            if date in by_date:
                raise ProcessingError("DATE_DUPLICATE", "Assemble same-date slices before scene-stack processing")
            by_date[date] = (item, swath)
            inputs.extend([item["safe"], *([item["orbit"]] if item.get("orbit") else [])])
        by_swath[name] = by_date
    first = by_swath[swaths[0]]
    dates = sorted(first)
    identity = lambda s: (s.platform, s.absolute_orbit, s.relative_orbit, s.direction, s.polarization)
    for name in swaths[1:]:
        if sorted(by_swath[name]) != dates:
            raise ProcessingError("SCENE_DATE_MISMATCH", "All subswaths must cover exactly the same UTC acquisition dates")
        if any(identity(by_swath[name][date][1]) != identity(first[date][1]) for date in dates):
            raise ProcessingError("SCENE_IDENTITY", "Per-date platform, absolute/relative orbit, pass and polarization must agree across subswaths")
    return per_swath, by_swath, dates, inputs


def _layer(swath, burst_index, products, root, pair, reference_id, extra, crop_window=None):
    by_index = {burst.index: burst for burst in swath.bursts}
    if burst_index not in by_index:
        raise ProcessingError("SCENE_BURST_IDENTITY", "A child product identifies an unknown reference burst")
    paths = {key: str(Path(root) / path) for key, path in products["paths"].items()}
    burst=by_index[burst_index]
    if crop_window is not None:
        from .crop import cropped_burst
        burst=cropped_burst(burst,crop_window)
    return RadarLayer(f"{swath.swath}:burst:{burst_index:04d}", burst, swath.orbit,
                      tuple(products["looks"]), paths, tuple(pair), reference_id,
                      {"swath": swath.swath, "reference_burst": burst_index,
                       "annotation": (swath.annotation.source() if isinstance(swath.annotation, ArchiveMember)
                                      else str(swath.annotation)), "orbit_source": swath.orbit_source,
                       "acquisition_id": swath.acquisition_id, **extra})


def _filter_mosaic(paths, config, *, cancelled=None):
    """Bounded FFT overlap-add strips, isolated by measured phase component.

    Strip origins and halos follow the filter's global half-block lattice;
    retained interior values equal a whole-grid call up to floating roundoff.
    Different uncalibrated components never share a Fourier window's samples.
    """
    source = {}
    target = Path(paths["wrapped"]).parent
    output = {}
    try:
        for key in ("wrapped", "valid", "phase_component"):
            source[key] = np.load(paths[key], mmap_mode="r", allow_pickle=False)
        shape = source["valid"].shape
        n, step = config.filter_block_size, config.filter_block_size // 2
        rows = max(step, (config.tile_rows // step) * step)
        needed = (rows + 4 * n) * (shape[1] + 2 * n) * 160
        if needed > config.memory_limit_mb * 1024**2:
            raise ProcessingError("FILTER_RESOURCE_LIMIT", "A mosaic filter strip and its FFT halo exceed memory_limit_mb")
        output["filtered"] = np.lib.format.open_memmap(target / "filtered.npy", mode="w+", dtype="<c8", shape=shape)
        output["filtered_valid"] = np.lib.format.open_memmap(target / "filtered_valid.npy", mode="w+", dtype="|u1", shape=shape)
        for start in range(0, shape[0], rows):
            check_cancelled(cancelled)
            stop = min(shape[0], start + rows)
            lo, hi = max(0, start - n), min(shape[0], stop + n)
            local = slice(start - lo, stop - lo)
            components = source["phase_component"][lo:hi]
            valid = np.asarray(source["valid"][lo:hi], bool)
            filtered = np.zeros((stop - start, shape[1]), np.complex64)
            kept = np.zeros(filtered.shape, bool)
            for group in np.unique(components[local]):
                if not group:
                    continue
                check_cancelled(cancelled)
                values, good = goldstein_filter(source["wrapped"][lo:hi], valid=valid & (components == group),
                    alpha=config.filter_alpha, block_size=n)
                use = good[local] & (components[local] == group)
                filtered[use], kept[use] = values[local][use], True
            output["filtered"][start:stop] = filtered
            output["filtered_valid"][start:stop] = kept
        return {key: str(target / (key + ".npy")) for key in output}
    finally:
        close_memmaps(source)
        close_memmaps(output)


def _unwrap_mosaic(paths, config, *, cancelled=None):
    """Unwrap the combined wrapped scene, isolating unresolved spatial gauges."""
    from .unwrap import unwrap_phase
    key = "filtered" if "filtered" in paths else "wrapped"
    mask_key = "filtered_valid" if "filtered_valid" in paths else "valid"
    source, output, temporary = {}, {}, {}
    target = Path(paths["wrapped"]).parent
    transient_paths, scratch_directory, result = [], None, None
    try:
        for name in (key, mask_key, "coherence", "phase_component"):
            source[name] = np.load(paths[name], mmap_mode="r", allow_pickle=False)
        shape = source[mask_key].shape
        pixels = int(np.prod(shape))
        tiled = config.unwrap_method == "icu_tiled"
        if not tiled and (pixels > config.max_unwrap_pixels or pixels * 220 > config.memory_limit_mb * 1024**2):
            raise ProcessingError("UNWRAP_RESOURCE_LIMIT", "Combined-scene unwrapping exceeds its pixel or memory limit")
        rows = min(config.tile_rows, config.memory_limit_mb * 1024**2 // max(1, shape[1] * 160))
        if rows < 1:
            raise ProcessingError("UNWRAP_RESOURCE_LIMIT", "One scene unwrapping transfer row exceeds memory_limit_mb")
        if shutil.disk_usage(target).free < pixels * (72 if tiled else 32) + 64 * 1024**2:
            raise ProcessingError("UNWRAP_DISK_BUDGET", "Insufficient disk for phase, gauge masks and unwrapping outputs")
        for name, dtype in (("phase", "<f8"), ("group_valid", "|u1")):
            path = target / ("_unwrap_input_" + name + ".npy")
            transient_paths.append(path)
            temporary[name] = np.lib.format.open_memmap(path, mode="w+", dtype=dtype, shape=shape)
        phase = temporary["phase"]
        eligible_groups = set()
        for start in range(0, shape[0], rows):
            check_cancelled(cancelled)
            sl = slice(start, min(shape[0], start + rows))
            phase[sl] = np.angle(np.asarray(source[key][sl], np.complex128))
            coherence = source["coherence"][sl]
            eligible = (np.asarray(source[mask_key][sl], bool) & np.isfinite(coherence)
                        & (coherence >= config.unwrap_minimum_coherence) & (coherence <= 1))
            eligible_groups.update(int(group) for group in np.unique(source["phase_component"][sl][eligible]) if group)
        phase.flush()
        if not eligible_groups:
            raise ProcessingError("UNWRAP_EMPTY", "No common-grid samples meet the unwrapping quality threshold")
        output["unwrapped"] = np.lib.format.open_memmap(target / "unwrapped.npy", mode="w+", dtype="<f8" if tiled else "<f4", shape=shape)
        output["connect_component"] = np.lib.format.open_memmap(target / "connect_component.npy", mode="w+", dtype="<u4", shape=shape)
        for start in range(0, shape[0], rows):
            check_cancelled(cancelled)
            output["unwrapped"][start:start + rows] = np.nan
            output["connect_component"][start:start + rows] = 0
        offset, groups, total_residues, total_inconsistent = 0, [], 0, 0
        for group in sorted(eligible_groups):
            check_cancelled(cancelled)
            for start in range(0, shape[0], rows):
                check_cancelled(cancelled)
                sl = slice(start, min(shape[0], start + rows))
                temporary["group_valid"][sl] = np.asarray(source[mask_key][sl], bool) & (source["phase_component"][sl] == group)
            temporary["group_valid"].flush()
            try:
                if tiled:
                    from .icu_tiled import icu_unwrap_tiled
                    scratch_directory = target / ("_icu_group_" + str(group))
                    result = icu_unwrap_tiled(phase, source["coherence"], scratch_directory,
                        valid=temporary["group_valid"], minimum_coherence=config.unwrap_minimum_coherence,
                        tile_shape=config.unwrap_tile_shape, overlap=config.unwrap_overlap,
                        minimum_overlap_samples=config.unwrap_minimum_overlap_samples,
                        max_pixels=config.max_unwrap_pixels, memory_limit_mb=config.memory_limit_mb, cancelled=cancelled)
                else:
                    result = unwrap_phase(phase, source["coherence"], valid=temporary["group_valid"],
                        method=config.unwrap_method, minimum_quality=config.unwrap_minimum_coherence,
                        max_pixels=config.max_unwrap_pixels, memory_limit_mb=config.memory_limit_mb,
                        cancelled=cancelled)
                if offset + result.component_count > np.iinfo(np.uint32).max:
                    raise ProcessingError("UNWRAP_COMPONENT_LIMIT", "Too many unwrapped connected components")
                has_cuts = getattr(result, "branch_cuts", None) is not None
                if has_cuts and "branch_cuts" not in output:
                    output["branch_cuts"] = np.lib.format.open_memmap(target / "branch_cuts.npy", mode="w+", dtype="|u1", shape=shape)
                    for start in range(0, shape[0], rows):
                        check_cancelled(cancelled)
                        output["branch_cuts"][start:start + rows] = 0
                for start in range(0, shape[0], rows):
                    check_cancelled(cancelled)
                    sl = slice(start, min(shape[0], start + rows))
                    labels = np.asarray(result.components[sl])
                    used = labels > 0
                    output["unwrapped"][sl] = np.where(used, result.phase[sl], output["unwrapped"][sl])
                    output["connect_component"][sl] = np.where(used, labels + offset, output["connect_component"][sl])
                    if has_cuts:
                        own_group = (source["phase_component"][sl] == group) | (source["phase_component"][sl] == 0)
                        output["branch_cuts"][sl] |= np.asarray(result.branch_cuts[sl], bool) & own_group
                groups.append({"spatial_phase_component": int(group), "method": result.method,
                    "first_unwrap_component": offset + 1, "last_unwrap_component": offset + result.component_count,
                    "residue_count": result.residue_count, "inconsistent_edges": result.inconsistent_edges,
                    "diagnostics": getattr(result, "diagnostics", None)})
                offset += result.component_count
                total_residues += result.residue_count
                total_inconsistent += result.inconsistent_edges
            finally:
                if result is not None and callable(getattr(result, "close", None)):
                    result.close()
                result = None
                if scratch_directory is not None and scratch_directory.exists():
                    shutil.rmtree(scratch_directory)
                scratch_directory = None
        if not offset:
            raise ProcessingError("UNWRAP_EMPTY", "No common-grid samples meet the unwrapping quality threshold")
        return {key: str(target / (key + ".npy")) for key in output}, {
            "stage": "after_wrapped_geographic_mosaic", "method": config.unwrap_method,
            "component_count": offset, "residue_count": total_residues,
            "inconsistent_edges": total_inconsistent, "spatial_components": groups,
            "component_gauges": "Each returned connected component retains an undetermined integer-cycle gauge; temporal component alignment is not asserted"}
    finally:
        close_memmaps(source)
        close_memmaps(output)
        close_memmaps(temporary)
        for path in transient_paths:
            path.unlink(missing_ok=True)


def _finish_mosaic(record, config, *, cancelled=None):
    if config.filter_alpha is not None:
        record["paths"].update(_filter_mosaic(record["paths"], config, cancelled=cancelled))
        record["filter"] = {"method": "goldstein_style_fft", "alpha": config.filter_alpha,
                            "block_size": config.filter_block_size, "isolated_spatial_components": True}
    if config.unwrap:
        paths, details = _unwrap_mosaic(record["paths"], config, cancelled=cancelled)
        record["paths"].update(paths)
        record["unwrap"] = details
    write_json(Path(record["paths"]["wrapped"]).parent / "manifest.json", record)
    return record


def _export_scene(root, mosaics, dates, pairs, reference, reference_date, grid, *,
                  acquisition_instants_utc=None, cancelled=None):
    from .export import write_mintpy_inputs_streaming
    geometry = {}
    # These arrays describe the target DEM and reference orbit throughout the
    # grid, independently of the first edge's interferometric support.
    try:
        for key in ("latitude", "longitude", "height", "incidenceAngle", "azimuthAngle", "slantRangeDistance"):
            if key in mosaics[0]["paths"]:
                geometry[key] = np.load(mosaics[0]["paths"][key], mmap_mode="r", allow_pickle=False)
        if "amplitude_dispersion" in mosaics[0]["paths"]:
            geometry["amplitudeDispersion"] = np.load(
                mosaics[0]["paths"]["amplitude_dispersion"], mmap_mode="r", allow_pickle=False)
        diagnostic_root = Path(root) / "geometry"
        diagnostic_root.mkdir()
        for key in ("shadowMask", "layoverMask", "visibilityUnknown", "visibilityReason"):
            available = [m["paths"][key] for m in mosaics if key in m["paths"]]
            if not available:
                continue
            if len(available) != len(mosaics):
                raise ProcessingError("SCENE_VISIBILITY", "All scene edges must carry the same visibility diagnostics")
            dtype = "?" if key in {"shadowMask", "layoverMask"} else "<u2" if key == "visibilityReason" else "|u1"
            combined = np.lib.format.open_memmap(diagnostic_root / (key + ".npy"), mode="w+", dtype=dtype, shape=grid.shape)
            geometry[key] = combined
            combined[:] = 0
            for path in available:
                source = np.load(path, mmap_mode="r", allow_pickle=False)
                try:
                    for start in range(0, grid.height, 128):
                        check_cancelled(cancelled)
                        stop = min(grid.height, start + 128)
                        combined[start:stop] |= np.asarray(source[start:stop], dtype=dtype)
                finally:
                    close_memmaps([source])
            combined.flush()
        metadata = {**grid.metadata(), "PLATFORM": reference.platform,
            "ORBIT_DIRECTION": reference.direction, "REFERENCE_DATE": reference_date,
            "BPERP_REPRESENTATION": "geocoded_difference_of_epoch_baselines_relative_to_common_reference",
            "SPATIAL_PHASE_GAUGES": "measured_overlap_components", "SCIENTIFIC_READINESS": "NOT_VALIDATED",
            "VISIBILITY_GEOMETRY_POLICY": "conservative_union_over_requested_pairs; true_means_excluded"}
        if "amplitudeDispersion" in geometry:
            metadata.update(PS_AMPLITUDE_DISPERSION_SOURCE="temporal_cv_of_coregistered_complex_slc_amplitudes",
                           PS_AMPLITUDE_DISPERSION_DATES=",".join(dates))
        geometry_contract = {
            "grid": {"kind": "geographic", "coordinate_reference": "EPSG:4326",
                "product_shape": list(grid.shape), "width": grid.width, "height": grid.height,
                "pixel_coordinate_convention": "centre",
                "west": grid.west, "north": grid.north, "x_step": grid.x_step, "y_step": grid.y_step},
            "geometry_fields": {"height": {"dataset": "height", "unit": "m"},
                "latitude": {"dataset": "latitude", "unit": "degree"},
                "longitude": {"dataset": "longitude", "unit": "degree"},
                "incidenceAngle": {"dataset": "incidenceAngle", "unit": "degree"},
                "azimuthAngle": {"dataset": "azimuthAngle", "unit": "degree",
                    "convention": "ground_to_satellite_LOS_anticlockwise_from_north_degrees"}},
            "los": {"positive": "toward_satellite", "incidence_dataset": "incidenceAngle",
                "azimuth_dataset": "azimuthAngle", "vector_status": "measured angle lookups preserved"},
            "units": {"displacement": "m", "velocity": "m/year", "longitude_latitude": "degree"},
            "mask_semantics": {"valid": "finite scene observations and positive native component label",
                "component_datum": "measured_overlap_ties; disconnected components retain separate labels"},
            "phase_convention": "earlier_times_conjugate_later; geometric_difference_subtracted_once"}
        return {key: str(path) for key, path in write_mintpy_inputs_streaming(
            Path(root) / "inputs", dates, pairs, [m["paths"] for m in mosaics], geometry,
            reference.bursts[0].wavelength, metadata=metadata,
            acquisition_instants_utc=acquisition_instants_utc,
            geometry_contract=geometry_contract, cancelled=cancelled).items()}
    finally:
        close_memmaps(geometry)


def _qualification_context(config, atmospheric_files, policy, *, temporal_cycles=False):
    from .acceptance import processing_engine_fingerprint, prepare_qualification
    capabilities = ["geometry", "interferogram", "coherence", "mosaic"]
    if config.unwrap:
        capabilities.append("unwrapping")
    if config.terrain_visibility:
        capabilities.append("terrain_visibility")
    if atmospheric_files is not None:
        capabilities.append("atmosphere")
    if temporal_cycles:
        capabilities.append("temporal_closure")
    context = {"engine_fingerprint": processing_engine_fingerprint()}
    if policy is not None:
        context["qualification_request"] = prepare_qualification(policy, capabilities)
    return context, capabilities


def _merge_inputs(record, inputs):
    indexed = {item["path"]: item for item in record.get("inputs", [])}
    for item in inputs:
        if item["path"] in indexed and indexed[item["path"]] != item:
            raise ProcessingError("INPUT_CHANGED", "A shared input changed between subswath executions")
        indexed[item["path"]] = item
    record["inputs"] = [indexed[key] for key in sorted(indexed)]


def _start_record(kind, root, config, mosaic_config, grid, swaths, terrain, qualification):
    record = {"schema_version": "1.0", "kind": kind, "status": "IN_PROGRESS",
        "engine": {"name": "isce2-s1", "version": __version__},
        "scientific_acceptance": False, "scientific_readiness": "NOT_VALIDATED",
        "started_utc": datetime.now(timezone.utc).isoformat(), **qualification,
        "config": asdict(config), "mosaic_config": asdict(mosaic_config),
        "grid": asdict(grid), "grid_metadata": grid.metadata(), "swaths": list(swaths),
        "dem": _dem_identity(terrain), "subswaths": {}, "manifest_path": str(root / "manifest.json"),
        "limitations": ["Real-scene parity and native Windows execution require recorded validation",
                        "Measured phase ties use a constant-overlap model with explicit uncertainty",
                        "Unwrapped connected-component and temporal gauges require downstream resolution"]}
    write_json(root / "manifest.json", record)
    return record


def _failure(root, record, exc, started):
    record.update(status="CANCELLED" if isinstance(exc, KeyboardInterrupt) or getattr(exc, "code", None) == "CANCELLED" else "FAILED",
                  error={"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)},
                  elapsed_seconds=time.monotonic() - started)
    write_json(root / "manifest.json", record)


def _scene_esd_prior_scopes(by_swath, swaths, reference_date, value):
    if value is None:
        raise ProcessingError("ESD_PRIOR_MISSING",
            "ESD scene stacks require a declared prior for every exact reference/secondary acquisition pair")
    pairs_by_swath = {}
    for name in swaths:
        reference = by_swath[name][reference_date][1]
        pairs_by_swath[name] = [(reference.acquisition_id, item[1].acquisition_id)
            for date, item in by_swath[name].items() if date != reference_date]
    all_pairs = list(dict.fromkeys(pair for values in pairs_by_swath.values() for pair in values))
    if not all_pairs:
        raise ProcessingError("ESD_PRIOR_PAIRS", "ESD scene stacks require at least one secondary acquisition")
    return validate_esd_prior_scope(value, all_pairs), pairs_by_swath, all_pairs


def _artifacts(root, *, cancelled=None):
    # Store checksums of the combined deliverables; child manifests retain
    # checksums/provenance for the original per-swath processing products.
    return {path.relative_to(root).as_posix(): {"sha256": sha256_file(path, cancelled=cancelled), "bytes": path.stat().st_size}
            for directory in (root / "mosaic", root / "pairs", root / "inputs", root / "geometry", root / "temporal_closure") if directory.exists()
            for path in sorted(directory.rglob("*")) if path.is_file() and path.suffix in {".npy", ".h5"}}


@source_digest_session()
@archive_verification_session()
@processing_engine_session()
def process_scene_pair(reference_safe, secondary_safe, dem, output_directory, *, grid,
                       swaths=("IW1", "IW2", "IW3"), reference_orbit=None, secondary_orbit=None,
                       config=None, mosaic_config=None, atmospheric_files=None, export_mintpy=False,
                       qualification_policy=None, qualification_evidence=None, progress=None, cancelled=None):
    """Process all selected bursts/subswaths into one explicit geographic scene.

    The earlier acquisition is the reference so the resulting pair follows the
    shared stack/HDF5 sign convention. ``config.selected_bursts`` applies to
    each selected subswath; None processes every admitted reference burst.
    """
    config, mosaic_config, swaths, terrain, dem_path = _options(config, mosaic_config, grid, swaths, dem, export_mintpy)
    deadline = Deadline(cancelled, config.timeout_seconds)
    check_cancelled(deadline)
    references, first, reference_id = _prepare_scene(reference_safe, reference_orbit, swaths, config)
    second_references, second, _ = _prepare_scene(secondary_safe, secondary_orbit, swaths, config)
    if first >= second:
        raise ProcessingError("SCENE_PAIR_ORDER", "Scene pairs require an earlier reference and a later secondary UTC date")
    inputs = [reference_safe, secondary_safe, *[p for p in (reference_orbit, secondary_orbit, dem_path) if p is not None]]
    if atmospheric_files is not None:
        if not isinstance(atmospheric_files, dict):
            raise ProcessingError("ATMOSPHERE_INPUT", "atmospheric_files must map acquisition dates to local paths")
        inputs.extend(atmospheric_files.values())
    qualification, capabilities = _qualification_context(config, atmospheric_files, qualification_policy)
    root = reserve_output(output_directory, inputs)
    started = time.monotonic()
    record = _start_record("ISCE2_S1_GEOGRAPHIC_SCENE_PAIR", root, config, mosaic_config, grid, swaths, terrain, qualification)
    acquisition_instants = [references[swaths[0]].acquisition_instant_utc,
                            second_references[swaths[0]].acquisition_instant_utc]
    swath_instants = {name: [references[name].acquisition_instant_utc,
                             second_references[name].acquisition_instant_utc] for name in swaths}
    record.update(pair=[first, second], reference_date=first, reference_id=reference_id,
                  time_reference_swath=swaths[0], acquisition_instants_utc=acquisition_instants,
                  swath_acquisition_instants_utc=swath_instants,
                  phase_convention="earlier_times_conjugate_later; geometric_difference_subtracted_once")
    try:
        if dem_path is not None:
            _merge_inputs(record, input_fingerprints([dem_path], cancelled=deadline))
        layers = []
        for name in swaths:
            check_cancelled(deadline)
            directory = root / "subswaths" / name
            result = process_pair(reference_safe, secondary_safe, terrain, directory,
                reference_orbit=reference_orbit, secondary_orbit=secondary_orbit,
                _prepared_swaths=(references[name], second_references[name]),
                config=replace(config, swath=name, unwrap=False, filter_alpha=None), atmospheric_files=atmospheric_files,
                progress=_tagged_progress(progress, swath=name), cancelled=deadline)
            if result["status"] != "COMPLETED" or (result["reference_date"], result["secondary_date"]) != (first, second):
                raise ProcessingError("SCENE_CHILD_RESULT", "A subswath did not return the requested completed pair")
            record["subswaths"][name] = {"manifest": str(directory / "manifest.json"), "burst_count": len(result["bursts"])}
            _merge_inputs(record, result["inputs"])
            for burst in result["bursts"]:
                layers.append(_layer(references[name], burst["reference_burst"], burst["products"], directory,
                    (first, second), reference_id, {"pair_manifest": str(directory / "manifest.json"),
                        "atmosphere": result.get("atmosphere"), "terrain_visibility": result.get("terrain_visibility"),
                        "terrain_visibility_applied": config.terrain_visibility}))
            write_json(root / "manifest.json", record)
        combined = mosaic_pair(layers, terrain, grid, root / "mosaic", config=mosaic_config,
                               cancelled=deadline, progress=_tagged_progress(progress, pair=[first, second]))
        record["mosaic"] = _finish_mosaic(combined, config, cancelled=deadline)
        if export_mintpy:
            record["exports"] = _export_scene(root, [combined], [first, second], [(first, second)],
                references[swaths[0]], first, grid, acquisition_instants_utc=acquisition_instants, cancelled=deadline)
        record.update(status="COMPLETED", elapsed_seconds=time.monotonic() - started,
                      artifacts=_artifacts(root, cancelled=deadline))
        from .acceptance import finalize_qualification
        finalize_qualification(record, root, policy_path=qualification_policy, evidence_path=qualification_evidence,
                               required_capabilities=capabilities, cancelled=deadline)
        write_json(root / "manifest.json", record)
        return record
    except BaseException as exc:
        _failure(root, record, exc, started)
        raise
    finally:
        (root / "run.lock").unlink(missing_ok=True)


@source_digest_session()
@archive_verification_session()
@processing_engine_session()
def process_scene_stack(acquisitions, dem, output_directory, *, grid, swaths=("IW1", "IW2", "IW3"),
                        reference_date=None, pairs=None, connections=2, config=None, mosaic_config=None,
                        atmospheric_files=None, export_mintpy=False, export_ps_candidates=False, qualification_policy=None,
                        qualification_evidence=None, progress=None, cancelled=None, selected_by_swath=None,
                        prepared_by_swath=None, pixel_roi=None):
    """Create a common-grid scene stack with joint epoch-by-layer phase ties."""
    if prepared_by_swath is not None and (
            selected_by_swath is None or set(prepared_by_swath) != set(swaths)):
        raise ProcessingError("COREG_SOURCE_MISMATCH", "One verified preparation per selected IW required")
    if selected_by_swath is not None:
        if (not isinstance(selected_by_swath, dict) or set(selected_by_swath) != set(swaths)
                or getattr(config, "selected_bursts", None) is not None
                or any(not isinstance(v, (list, tuple)) or not v
                       or any(type(i) is not int or i < 0 for i in v) or sorted(set(v)) != list(v)
                       for v in selected_by_swath.values())):
            raise ProcessingError("BURST_SELECTION", "Select one ordered burst list per subswath")
    config, mosaic_config, swaths, terrain, dem_path = _options(config, mosaic_config, grid, swaths, dem, export_mintpy)
    deadline = Deadline(cancelled, config.timeout_seconds)
    per_swath, by_swath, dates, inputs = _prepare_stack_sources(acquisitions, swaths, config, deadline)
    reference_date = dates[0] if reference_date is None else reference_date
    if reference_date not in dates:
        raise ProcessingError("REFERENCE_DATE", "Reference YYYYMMDD must identify one supplied acquisition")
    from .stack import _network
    edges = _network(dates, pairs, connections)
    references = {name: by_swath[name][reference_date][1] for name in swaths}
    first_reference = references[swaths[0]]
    reference_id = f"{first_reference.platform}:{first_reference.absolute_orbit}:{reference_date}"
    if dem_path is not None:
        inputs.append(dem_path)
    if atmospheric_files is not None:
        if not isinstance(atmospheric_files, dict):
            raise ProcessingError("ATMOSPHERE_INPUT", "atmospheric_files must map acquisition dates to local paths")
        inputs.extend(atmospheric_files.values())
    qualification, capabilities = _qualification_context(config, atmospheric_files, qualification_policy,
                                                          temporal_cycles=len(edges) >= len(dates))
    root = reserve_output(output_directory, inputs)
    started = time.monotonic()
    record = _start_record("ISCE2_S1_GEOGRAPHIC_SCENE_STACK", root, config, mosaic_config, grid, swaths, terrain, qualification)
    esd_pairs_by_swath = {}
    parent_esd_prior = None
    if config.coregistration == "esd" and prepared_by_swath is not None:
        record["config"]["esd_prior"] = None
        record["esd_prior_by_swath"] = {
            name: {"scope": "prepared_swath", "sha256": esd_prior_sha256(prepared_by_swath[name]["esd_prior"]),
                   "job_id": prepared_by_swath[name]["link"]["job_id"]}
            for name in swaths}
    if config.coregistration == "esd" and prepared_by_swath is None:
        parent_esd_prior, esd_pairs_by_swath, all_esd_pairs = _scene_esd_prior_scopes(
            by_swath, swaths, reference_date, config.esd_prior)
        record["esd_prior_parent"] = {"scope": "complete_scene_stack_by_swath",
            "sha256": esd_prior_sha256(parent_esd_prior), "pair_count": len(parent_esd_prior["pairs"]),
            "table": parent_esd_prior,
            "swath_pairs": {name: [list(pair) for pair in values]
                for name, values in esd_pairs_by_swath.items()}}
    acquisition_instants = [by_swath[swaths[0]][date][1].acquisition_instant_utc for date in dates]
    swath_instants = {name: [by_swath[name][date][1].acquisition_instant_utc for date in dates] for name in swaths}
    record.update(dates=dates, pairs=[list(edge) for edge in edges], reference_date=reference_date,
                  reference_id=reference_id, time_reference_swath=swaths[0],
                  acquisition_instants_utc=acquisition_instants,
                  swath_acquisition_instants_utc=swath_instants, mosaics={},
                  phase_convention="earlier_times_conjugate_later; geometric_difference_subtracted_once")
    try:
        if dem_path is not None:
            _merge_inputs(record, input_fingerprints([dem_path], cancelled=deadline))
        all_layers = {tuple(edge): [] for edge in edges}
        for swath_index,name in enumerate(swaths):
            check_cancelled(deadline)
            if progress: progress(dict(stage="SCENE_PHASE",workflow_step="scene_prepare",
                completed_items=swath_index,total_items=len(swaths),swath=name))
            directory = root / "subswaths" / name
            child_config = replace(config, swath=name, unwrap=False, filter_alpha=None)
            if selected_by_swath is not None:
                child_config = replace(child_config, selected_bursts=tuple(selected_by_swath[name]))
            if parent_esd_prior is not None:
                child_config = replace(child_config,
                    esd_prior=subset_esd_prior(parent_esd_prior, esd_pairs_by_swath[name],
                                               parent_pairs=all_esd_pairs))
            reuse = {}
            if prepared_by_swath is not None:
                # The checkpoint importer independently revalidates each IW's UTC
                # scope, geometry settings, DEM, orbits and artifact fingerprints.
                prepared = prepared_by_swath[name]
                child_config = replace(child_config, selected_bursts=list(selected_by_swath[name]),
                                       esd_prior=prepared["esd_prior"])
                reuse = dict(coreg_checkpoint=prepared["path"], coreg_source=prepared["link"],
                             qualification_policy=qualification_policy)
                record.setdefault("prepared_swaths", {})[name] = prepared["link"]
            result = process_stack(per_swath[name], dem if reuse else terrain, directory,
                reference_date=reference_date, **reuse,
                _prepared_by_date=by_swath[name],
                pairs=edges, connections=connections, config=child_config,
                atmospheric_files=atmospheric_files, export_mintpy=False,
                export_ps_candidates=export_ps_candidates,
                pixel_roi=pixel_roi if prepared_by_swath is None else prepared_by_swath[name].get('pixel_roi'),
                progress=_tagged_progress(progress, swath=name), cancelled=deadline)
            if result["status"] != "COMPLETED" or result["dates"] != dates or result["pairs"] != [list(e) for e in edges]:
                raise ProcessingError("SCENE_CHILD_RESULT", "A subswath did not return the requested completed common-reference network")
            record["subswaths"][name] = {"manifest": str(directory / "manifest.json"), "burst_count": len(result["bursts"])}
            _merge_inputs(record, result["inputs"])
            for burst_index, products in result["bursts"].items():
                for edge in products:
                    pair = tuple(edge["pair"])
                    layer_products=edge["products"]
                    if export_ps_candidates:
                        candidate=result.get("ps_candidate_sources",{}).get(str(burst_index))
                        if not isinstance(candidate,dict) or "amplitude_dispersion" not in candidate:
                            raise ProcessingError("PS_AMPLITUDE_MISSING","The stack worker did not create real SLC amplitude-dispersion support")
                        layer_products={**layer_products,"paths":{**layer_products["paths"],
                            "amplitude_dispersion":candidate["amplitude_dispersion"]}}
                    all_layers[pair].append(_layer(references[name], int(burst_index), layer_products, directory,
                        pair, reference_id, {"stack_manifest": str(directory / "manifest.json"),
                            "atmosphere": result.get("atmosphere"), "terrain_visibility": result.get("terrain_visibility"),
                            "terrain_visibility_applied": config.terrain_visibility},
                            crop_window=result.get("roi_windows",{}).get(str(burst_index),{}).get("storage_window")))
            write_json(root / "manifest.json", record)
        if parent_esd_prior is not None:
            evidence_path = parent_esd_prior["source"].get("evidence_path")
            if evidence_path:
                resolved_evidence = Path(evidence_path).resolve(strict=True)
                evidence = next((item for item in record.get("inputs", [])
                    if Path(item["path"]).resolve() == resolved_evidence), None)
                if evidence is None:
                    raise ProcessingError("ESD_PRIOR_EVIDENCE_MISSING",
                        "Full parent ESD prior evidence was not included in the scene input inventory")
                record["esd_prior_parent"]["evidence"] = {"path": evidence["path"], "bytes": evidence["size"], "sha256": evidence["sha256"]}
        measurements = []
        for edge_index,edge in enumerate(edges):
            if progress: progress(dict(stage="SCENE_PHASE",workflow_step="scene_ties",
                completed_items=edge_index,total_items=len(edges),pair=list(edge)))
            measurements.append(measure_overlaps(all_layers[tuple(edge)], terrain, grid, mosaic_config,
                cancelled=deadline, progress=_tagged_progress(progress, pair=list(edge))))
        record["overlap_measurements"] = measurements
        write_json(root / "manifest.json", record)
        if selected_by_swath is not None:
            expected = {f"{name}:burst:{b:04d}" for name in swaths for b in selected_by_swath[name]}
            for measurement in measurements:
                sampled = {layer for layer, count in measurement["coverage_pixels"].items() if count > 0}
                if sampled != expected:
                    raise ProcessingError("MOSAIC_LAYER_SUPPORT", "Selected layers lack support on a common edge")
        calibration = solve_stack_phase_offsets(measurements, dates, mosaic_config, cancelled=deadline)
        record["phase_calibration"] = calibration
        write_json(root / "manifest.json", record)
        mosaics = []
        for edge_index,(edge, measurement) in enumerate(zip(edges, measurements)):
            if progress: progress(dict(stage="SCENE_PHASE",workflow_step="scene_mosaic",
                completed_items=edge_index,total_items=len(edges),pair=list(edge)))
            name = "_".join(edge)
            combined = mosaic_pair(all_layers[tuple(edge)], terrain, grid, root / "pairs" / name,
                config=mosaic_config, calibration=calibration["pair_calibrations"][name], measurement=measurement,
                cancelled=deadline, progress=_tagged_progress(progress, pair=list(edge)),
                report_iw=prepared_by_swath is not None)
            combined = _finish_mosaic(combined, config, cancelled=deadline)
            record["mosaics"][name] = combined
            mosaics.append(combined)
            write_json(root / "manifest.json", record)
        if progress: progress(dict(stage="SCENE_PHASE",workflow_step="scene_export",
            completed_items=0,total_items=2))
        from .temporal import build_closure_products
        record["temporal_closure"] = build_closure_products(root / "temporal_closure", dates, edges,
            [m["paths"] for m in mosaics], tile_rows=config.tile_rows, cancelled=deadline)
        if export_ps_candidates and not export_mintpy:
            raise ProcessingError("PS_EXPORT_REQUIRES_GEOGRAPHIC_STACK","PS candidate support requires the validated geographic HDF5 export")
        if export_mintpy:
            record["exports"] = _export_scene(root, mosaics, dates, edges, references[swaths[0]],
                reference_date, grid, acquisition_instants_utc=acquisition_instants, cancelled=deadline)
        if progress: progress(dict(stage="SCENE_PHASE",workflow_step="scene_export",
            completed_items=1,total_items=2))
        record.update(status="COMPLETED", elapsed_seconds=time.monotonic() - started,
                      artifacts=_artifacts(root, cancelled=deadline))
        from .acceptance import finalize_qualification
        finalize_qualification(record, root, policy_path=qualification_policy, evidence_path=qualification_evidence,
                               required_capabilities=capabilities, cancelled=deadline)
        write_json(root / "manifest.json", record)
        return record
    except BaseException as exc:
        _failure(root, record, exc, started)
        raise
    finally:
        (root / "run.lock").unlink(missing_ok=True)
