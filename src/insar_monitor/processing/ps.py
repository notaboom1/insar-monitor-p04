"""Admission adapter from the embedded geographic scene export to PS stack/1.

This module converts verified raster products and their real source SLC
amplitude-dispersion support. It does not run or emulate a PS algorithm.
"""
from __future__ import annotations

import json
import hashlib
import math
from pathlib import Path
import shutil
import uuid

import numpy as np

from psinsar import read_stack
from isce2_s1.export import inspect_mintpy_inputs

IMPLEMENTED = True
TODO_ID = "P3.1"


class PSStackAdapterError(ValueError):
    """Stable fail-closed error while creating the engine input contract."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def _date(value) -> str:
    if isinstance(value, bytes):
        value = value.decode("ascii", errors="strict")
    text = str(value).replace("-", "")
    if len(text) != 8 or not text.isdigit():
        raise PSStackAdapterError("PS_DATE_INVALID", f"Unsupported acquisition date {text!r}")
    return f"{text[:4]}-{text[4:6]}-{text[6:8]}"


def _projection(lon: np.ndarray, lat: np.ndarray, *, longitude_extent=None):
    from pyproj import CRS, Transformer

    if lon.ndim != 1 or lat.shape != lon.shape or len(lon) < 1:
        raise PSStackAdapterError("PS_GEOMETRY_INVALID", "Finite WGS84 coordinates are required")
    if not np.all(np.isfinite(lon)) or not np.all(np.isfinite(lat)):
        raise PSStackAdapterError("PS_GEOMETRY_INVALID", "WGS84 coordinates must be finite")
    extent = float(np.max(lon) - np.min(lon)) if longitude_extent is None else float(longitude_extent)
    if not math.isfinite(extent) or extent > 6.0:
        raise PSStackAdapterError("PS_PROJECTION_EXTENT", "Scene spans more than one UTM zone; use a scoped metric projection adapter")
    lon0, lat0 = float(np.mean(lon)), float(np.mean(lat))
    zone = min(60, max(1, int((lon0 + 180.0) // 6.0) + 1))
    epsg = (32600 if lat0 >= 0 else 32700) + zone
    transformer = Transformer.from_crs(CRS.from_epsg(4326), CRS.from_epsg(epsg), always_xy=True)
    return transformer, f"EPSG:{epsg}"


def _star_epoch_map(dates: list[str], pairs: list[tuple[str, str]], reference: str):
    expected = {(min(reference, date), max(reference, date)) for date in dates if date != reference}
    if len(pairs) != len(expected) or set(pairs) != expected:
        raise PSStackAdapterError(
            "PS_NETWORK_NOT_REFERENCE_STAR",
            "PS input requires exactly one measured reference interferogram for every non-reference date",
        )
    return {pair[0] if pair[1] == reference else pair[1]: i for i, pair in enumerate(pairs)}


def _validate_geographic_scene_grid(contract, height, width, latitude, longitude, components, *, tile_rows, cancelled):
    grid = contract.get("grid") if isinstance(contract, dict) else None
    if (not isinstance(grid, dict) or grid.get("kind") != "geographic"
            or grid.get("coordinate_reference") != "EPSG:4326"
            or grid.get("pixel_coordinate_convention") != "centre"
            or grid.get("product_shape") != [height, width]
            or grid.get("width") != width or grid.get("height") != height):
        raise PSStackAdapterError("PS_GEOMETRY_GRID", "PS scene input must declare its exact geographic pixel-centre grid")
    try:
        west, north = float(grid["west"]), float(grid["north"])
        x_step, y_step = float(grid["x_step"]), float(grid["y_step"])
    except (KeyError, TypeError, ValueError) as exc:
        raise PSStackAdapterError("PS_GEOMETRY_GRID", "Geographic grid transform is incomplete") from exc
    if (not all(math.isfinite(value) for value in (west, north, x_step, y_step))
            or x_step <= 0 or y_step >= 0
            or not -180 <= west <= west + (width - 1) * x_step <= 180
            or not -90 <= north + (height - 1) * y_step <= north <= 90
            or components.ndim != 3 or components.shape[1:] != (height, width)):
        raise PSStackAdapterError("PS_GEOMETRY_GRID", "Geographic grid bounds or IFG support shape are invalid")
    tolerance = max(1e-10, abs(x_step) * 1e-7, abs(y_step) * 1e-7)
    columns = west + np.arange(width, dtype=np.float64) * x_step
    for start in range(0, height, tile_rows):
        if cancelled and cancelled():
            raise PSStackAdapterError("CANCELLED", "Geographic grid validation was cancelled")
        stop = min(height, start + tile_rows)
        rows = north + np.arange(start, stop, dtype=np.float64) * y_step
        actual_latitude = np.asarray(latitude[start:stop], dtype=np.float64)
        actual_longitude = np.asarray(longitude[start:stop], dtype=np.float64)
        finite_latitude, finite_longitude = np.isfinite(actual_latitude), np.isfinite(actual_longitude)
        if (np.any(np.isinf(actual_latitude)) or np.any(np.isinf(actual_longitude))
                or np.any(finite_latitude != finite_longitude)
                or np.any(finite_latitude & (np.abs(actual_latitude - rows[:, None]) > tolerance))
                or np.any(finite_longitude & (np.abs(actual_longitude - columns[None, :]) > tolerance))):
            raise PSStackAdapterError("PS_GEOMETRY_GRID", "Measured WGS84 lookup arrays differ from the frozen grid")
        support = np.zeros((stop - start, width), dtype=bool)
        for pair_index in range(components.shape[0]):
            support |= np.asarray(components[pair_index, start:stop, :]) > 0
        if np.any(support & ~finite_latitude):
            raise PSStackAdapterError("PS_GEOMETRY_GRID", "Observed PS scene pixels lack finite geographic coordinates")


def build_ps_stack_from_scene_export(paths, output_directory: Path, *,
                                     tile_rows: int = 128, points=None, cancelled=None,
                                     progress=None) -> dict:
    """Create an internal NPY stack from one completed, verified scene export.

    The scene must contain a reference-star interferogram network,
    `slantRangeDistance`, and `amplitudeDispersion` derived from aligned SLC
    amplitudes. Output arrays are memory-mapped and remain inside the new
    stack directory; no user-authored JSON or HDF5 manifest is required.
    """
    if isinstance(tile_rows, bool) or not isinstance(tile_rows, int) or tile_rows < 1:
        raise PSStackAdapterError("PS_TILE_ROWS", "tile_rows must be a positive integer")
    try:
        receipt = inspect_mintpy_inputs(paths, cancelled=cancelled)
    except Exception as exc:
        raise PSStackAdapterError("PS_UPSTREAM_EXPORT_INVALID", str(exc)) from exc
    if not isinstance(receipt, dict) or receipt.get("schema_valid") is not True:
        raise PSStackAdapterError("PS_UPSTREAM_EXPORT_INVALID", "Upstream HDF5 verification did not return a valid receipt")

    if cancelled and cancelled():
        raise PSStackAdapterError("CANCELLED", "PS stack preparation was cancelled")
    try:
        import h5py
        from isce2_s1.export import _as_text
        resolved = {key: Path(paths[key]).resolve(strict=True) for key in ("ifgramStack", "geometryRadar", "manifest")}
        manifest = json.loads(resolved["manifest"].read_text(encoding="utf-8"))
        dates = [_date(value) for value in manifest["dates"]]
        pairs = [tuple(_date(value) for value in pair) for pair in manifest["pairs"]]
        if dates != sorted(set(dates)):
            raise PSStackAdapterError("PS_EPOCH_CONTRACT", "Acquisition dates must be unique and sorted")
        if len(dates) < 4:
            raise PSStackAdapterError("PS_STACK_TOO_SMALL", "PS processing requires at least four acquisition dates")
        reference = None
        reference_epoch = None

        with h5py.File(resolved["ifgramStack"], "r") as stack, h5py.File(resolved["geometryRadar"], "r") as geom:
            raw_reference=stack.attrs.get("REFERENCE_DATE",geom.attrs.get("REFERENCE_DATE"))
            reference=_date(_as_text(raw_reference))
            raw_geometry_contract = stack.attrs.get("NATIVE_GEOMETRY_TIME_CONTRACT_JSON")
            geometry_time_contract = None
            if raw_geometry_contract is not None:
                try:
                    geometry_time_contract = json.loads(_as_text(raw_geometry_contract))
                except (TypeError, ValueError, RecursionError) as exc:
                    raise PSStackAdapterError("PS_GEOMETRY_TIME_CONTRACT", "Scene geometry/time contract is invalid") from exc
                if (not isinstance(geometry_time_contract, dict)
                        or geometry_time_contract.get("schema_version") != "insar-geometry-time-contract/1"
                        or geometry_time_contract != manifest.get("geometry_time_contract")):
                    raise PSStackAdapterError("PS_GEOMETRY_TIME_CONTRACT", "Scene HDF5 and manifest geometry/time contracts disagree")
            geometry_metadata={}
            for key,value in geom.attrs.items():
                if isinstance(value,bytes): value=value.decode("utf-8",errors="strict")
                elif isinstance(value,np.generic): value=value.item()
                geometry_metadata[str(key)]=value
            if reference not in dates:
                raise PSStackAdapterError("PS_EPOCH_CONTRACT", "The exported reference date must identify one acquisition")
            epoch_by_date = _star_epoch_map(dates, pairs, reference)
            reference_epoch = dates.index(reference)
            phase_ds, coherence_ds, components_ds = (stack[key] for key in ("unwrapPhase", "coherence", "connectComponent"))
            baseline_ds = stack.get("bperpSpatial")
            amplitude_ds = geom.get("amplitudeDispersion")
            range_ds = geom.get("slantRangeDistance")
            incidence_ds, lon_ds, lat_ds = (geom.get(key) for key in ("incidenceAngle", "longitude", "latitude"))
            required = (baseline_ds, amplitude_ds, range_ds, incidence_ds, lon_ds, lat_ds)
            if any(value is None for value in required):
                raise PSStackAdapterError("PS_REQUIRED_OBSERVABLE_MISSING", "Export is missing spatial baseline, SLC amplitude dispersion, slant range or geometry")
            height, width = phase_ds.shape[1:]
            _validate_geographic_scene_grid(geometry_time_contract, height, width,
                lat_ds, lon_ds, components_ds, tile_rows=tile_rows, cancelled=cancelled)
            if points is None:
                points = {"window": None, "stride": [1, 1]}
            if (not isinstance(points, dict) or set(points) != {"window", "stride"}
                    or not isinstance(points["stride"], list) or len(points["stride"]) != 2
                    or any(type(value) is not int or value < 1 for value in points["stride"])):
                raise PSStackAdapterError("PS_POINT_SELECTION", "PS point selection requires an explicit window and positive two-axis stride")
            window = points["window"]
            if window is None:
                y0, y1, x0, x1 = 0, height, 0, width
            elif (not isinstance(window, list) or len(window) != 4
                    or any(type(value) is not int or value < 0 for value in window)):
                raise PSStackAdapterError("PS_POINT_SELECTION", "PS point selection window is invalid")
            else:
                y0, y1, x0, x1 = window
                if y0 >= y1 or x0 >= x1 or y1 > height or x1 > width:
                    raise PSStackAdapterError("PS_POINT_SELECTION", "PS point selection window is outside the geographic grid")
            normalized_points = {"window": None if points["window"] is None else [y0, y1, x0, x1],
                                 "stride": list(points["stride"])}
            dy, dx = normalized_points["stride"]
            if phase_ds.shape != (len(pairs), height, width) or any(
                    ds.shape != (height, width) for ds in (amplitude_ds, range_ds, incidence_ds, lon_ds, lat_ds)):
                raise PSStackAdapterError("PS_SHAPE_MISMATCH", "IFG and PS geometry arrays do not share one grid")
            if baseline_ds.shape != phase_ds.shape:
                raise PSStackAdapterError("PS_BASELINE_SPATIAL_REQUIRED", "Per-pixel signed bperpSpatial is required; scene mean baselines are insufficient")
            expected_units = ((baseline_ds, "m", "bperpSpatial"),
                              (amplitude_ds, "1", "amplitudeDispersion"),
                              (range_ds, "m", "slantRangeDistance"),
                              (incidence_ds, "degree", "incidenceAngle"),
                              (lon_ds, "degree", "longitude"), (lat_ds, "degree", "latitude"))
            for dataset, unit, name in expected_units:
                if _as_text(dataset.attrs.get("UNIT", "")) != unit:
                    raise PSStackAdapterError("PS_UNITS_INVALID", f"{name} must declare UNIT={unit}")
            if (_as_text(geom.attrs.get("PS_AMPLITUDE_DISPERSION_SOURCE", ""))
                    != "temporal_cv_of_coregistered_complex_slc_amplitudes"
                    or _as_text(geom.attrs.get("PS_AMPLITUDE_DISPERSION_DATES", ""))
                    != ",".join(manifest["dates"])):
                raise PSStackAdapterError("PS_AMPLITUDE_PROVENANCE", "SLC amplitude-dispersion method and epoch coverage must be declared by the scene exporter")
            wavelength = float(stack.attrs.get("WAVELENGTH", 0.0))
            if not math.isfinite(wavelength) or wavelength <= 0:
                raise PSStackAdapterError("PS_WAVELENGTH_INVALID", "The actual positive radar wavelength is required")
            if _as_text(stack.attrs.get("PHASE_CONVENTION")) != "reference_times_conjugate_secondary":
                raise PSStackAdapterError("PS_PHASE_CONVENTION", "Only the explicitly audited upstream reference-times-conjugate-secondary convention is supported")

            def candidate_block(start, stop):
                lon = np.asarray(lon_ds[start:stop, x0:x1], dtype=np.float64)
                lat = np.asarray(lat_ds[start:stop, x0:x1], dtype=np.float64)
                amplitude = np.asarray(amplitude_ds[start:stop, x0:x1], dtype=np.float64)
                slant_range = np.asarray(range_ds[start:stop, x0:x1], dtype=np.float64)
                incidence = np.deg2rad(np.asarray(incidence_ds[start:stop, x0:x1], dtype=np.float64))
                valid = (np.isfinite(lon) & np.isfinite(lat) & np.isfinite(amplitude) & (amplitude >= 0)
                         & np.isfinite(slant_range) & (slant_range > 0)
                         & np.isfinite(incidence) & (incidence > 0) & (incidence < np.pi / 2))
                observations = np.zeros(valid.shape, dtype=np.uint16)
                for pair_index in epoch_by_date.values():
                    component = np.asarray(components_ds[pair_index, start:stop, x0:x1], dtype=np.int64)
                    phase = np.asarray(phase_ds[pair_index, start:stop, x0:x1], dtype=np.float64)
                    coherence = np.asarray(coherence_ds[pair_index, start:stop, x0:x1], dtype=np.float64)
                    observations += ((component > 0) & np.isfinite(phase) & np.isfinite(coherence)).astype(np.uint16)
                global_rows = np.arange(start, stop)
                global_columns = np.arange(x0, x1)
                selected = (((global_rows - y0) % dy == 0)[:, None]
                    & ((global_columns - x0) % dx == 0)[None, :])
                return lon, lat, valid & (observations >= 3) & selected

            # First pass counts the source-supported points and derives the
            # local UTM CRS centre without retaining a scene-sized index list.
            n_points = 0
            lon_sum = lat_sum = 0.0
            longitude_min, longitude_max = math.inf, -math.inf
            for start in range(y0, y1, tile_rows):
                if cancelled and cancelled():
                    raise PSStackAdapterError("CANCELLED", "PS stack preparation was cancelled")
                stop = min(y1, start + tile_rows)
                lon, lat, valid = candidate_block(start, stop)
                count = int(np.count_nonzero(valid))
                n_points += count
                if count:
                    lon_sum += float(np.sum(lon[valid], dtype=np.float64))
                    lat_sum += float(np.sum(lat[valid], dtype=np.float64))
                    longitude_min = min(longitude_min, float(np.min(lon[valid])))
                    longitude_max = max(longitude_max, float(np.max(lon[valid])))
            if n_points < 3:
                raise PSStackAdapterError("PS_CANDIDATES_EMPTY", "Fewer than three geographic pixels have sufficient measured PS input support")
            transformer, metric_crs = _projection(np.asarray([lon_sum/n_points]),
                np.asarray([lat_sum/n_points]), longitude_extent=longitude_max-longitude_min)

            target = Path(output_directory).resolve()
            if target.exists():
                raise PSStackAdapterError("PS_OUTPUT_EXISTS", "PS stack output directory already exists")
            target.parent.mkdir(parents=True, exist_ok=True)
            staging = target.with_name(f".{target.name}.{uuid.uuid4().hex}.partial")
            staging.mkdir()
            try:
                shape = (n_points, len(dates))
                arrays = {
                    "phase_rad": np.lib.format.open_memmap(staging / "phase_rad.npy", mode="w+", dtype="<f8", shape=shape),
                    "topo_phase_per_m": np.lib.format.open_memmap(staging / "topo_phase_per_m.npy", mode="w+", dtype="<f8", shape=shape),
                    "dates": np.lib.format.open_memmap(staging / "dates.npy", mode="w+", dtype="S10", shape=(len(dates),)),
                    "xy_m": np.lib.format.open_memmap(staging / "xy_m.npy", mode="w+", dtype="<f8", shape=(n_points, 2)),
                    "lonlat_deg": np.lib.format.open_memmap(staging / "lonlat_deg.npy", mode="w+", dtype="<f8", shape=(n_points, 2)),
                    "point_ids": np.lib.format.open_memmap(staging / "point_ids.npy", mode="w+", dtype="<i8", shape=(n_points,)),
                    "amplitude_dispersion": np.lib.format.open_memmap(staging / "amplitude_dispersion.npy", mode="w+", dtype="<f8", shape=(n_points,)),
                }
                arrays["phase_rad"][:] = np.nan
                arrays["topo_phase_per_m"][:] = np.nan
                arrays["dates"][:] = np.asarray(dates, dtype="S10")
                arrays["phase_rad"][:, reference_epoch] = 0.0
                arrays["topo_phase_per_m"][:, reference_epoch] = 0.0
                cursor = 0
                for start in range(y0, y1, tile_rows):
                    if cancelled and cancelled():
                        raise PSStackAdapterError("CANCELLED", "PS stack preparation was cancelled")
                    stop_row = min(y1, start + tile_rows)
                    lon, lat, valid = candidate_block(start, stop_row)
                    rows, cols = np.nonzero(valid)
                    if not len(rows):
                        continue
                    global_rows = start + rows
                    global_columns = x0 + cols
                    lon_values, lat_values = lon[rows, cols], lat[rows, cols]
                    stop = cursor + len(global_rows)
                    x, y = transformer.transform(lon_values, lat_values)
                    arrays["xy_m"][cursor:stop, 0] = x
                    arrays["xy_m"][cursor:stop, 1] = y
                    arrays["lonlat_deg"][cursor:stop, 0] = lon_values
                    arrays["lonlat_deg"][cursor:stop, 1] = lat_values
                    arrays["point_ids"][cursor:stop] = global_rows.astype(np.int64) * width + global_columns.astype(np.int64)
                    local_rows = rows
                    arrays["amplitude_dispersion"][cursor:stop] = np.asarray(
                        amplitude_ds[start:stop_row, x0:x1], dtype=np.float64)[local_rows, cols]
                    slant_range = np.asarray(range_ds[start:stop_row, x0:x1], dtype=np.float64)[local_rows, cols]
                    incidence = np.deg2rad(np.asarray(
                        incidence_ds[start:stop_row, x0:x1], dtype=np.float64)[local_rows, cols])
                    denominator = wavelength * slant_range * np.sin(incidence)
                    if np.any(~np.isfinite(denominator)) or np.any(denominator <= 0):
                        raise PSStackAdapterError("PS_GEOMETRY_INVALID", "Range/incidence geometry produced an invalid phase derivative")
                    for date, pair_index in epoch_by_date.items():
                        pair = pairs[pair_index]
                        phase_multiplier = 1.0 if pair[1] == reference else -1.0
                        baseline_multiplier = -phase_multiplier
                        raw_phase = np.asarray(phase_ds[pair_index, start:stop_row, x0:x1], dtype=np.float64)[local_rows, cols]
                        component = np.asarray(components_ds[pair_index, start:stop_row, x0:x1])[local_rows, cols]
                        coherence = np.asarray(coherence_ds[pair_index, start:stop_row, x0:x1], dtype=np.float64)[local_rows, cols]
                        observed = (component > 0) & np.isfinite(raw_phase) & np.isfinite(coherence)
                        epoch_index = dates.index(date)
                        wrapped = np.angle(np.exp(1j * raw_phase))
                        arrays["phase_rad"][cursor:stop, epoch_index] = np.where(observed, phase_multiplier * wrapped, np.nan)
                        baseline = np.asarray(baseline_ds[pair_index, start:stop_row, x0:x1], dtype=np.float64)[local_rows, cols]
                        derivative = -4.0 * np.pi * baseline_multiplier * baseline / denominator
                        # Missing phase stays NaN. Its derivative is unused by
                        # the engine's masked observations; zero here is only
                        # the finite geometry placeholder required by Stack/1.
                        arrays["topo_phase_per_m"][cursor:stop, epoch_index] = np.where(
                            np.isfinite(derivative), derivative, 0.0)
                    cursor = stop
                    if progress:
                        progress({"stage": "ps_stack_materialize", "completed_points": cursor, "total_points": n_points})

                for value in arrays.values():
                    value.flush()
                metadata = {
                    "source": "isce2_s1_geographic_scene_export",
                    "source_manifest": str(resolved["manifest"]),
                    "source_manifest_sha256": hashlib.sha256(resolved["manifest"].read_bytes()).hexdigest(),
                    "metric_crs": metric_crs,
                    "source_grid": geometry_metadata,
                    "point_selection": normalized_points,
                    **({"geometry_time_contract": geometry_time_contract} if geometry_time_contract is not None else {}),
                    "phase_sign_conversion": "reference_times_conjugate_secondary_to_secondary_minus_reference",
                    "baseline_derivative": "-4*pi*Bperp/(wavelength*slantRangeDistance*sin(incidenceAngle)) with star-edge epoch orientation",
                    "amplitude_dispersion_source": "temporal coefficient of variation of looked true complex-SLC amplitudes",
                    "quality_status": "NOT_INDEPENDENTLY_VALIDATED",
                    "scientific_status": "NOT_INDEPENDENTLY_VALIDATED",
                }
                manifest_out = {
                    "schema": "psinsar.stack/1", "wavelength_m": wavelength,
                    "reference_epoch": reference_epoch, "phase_convention": "secondary_minus_reference",
                    "metadata": metadata,
                    "dates": dates,
                    "arrays": {name: name + ".npy" for name in arrays},
                }
                (staging / "stack.json").write_text(json.dumps(manifest_out, ensure_ascii=False,
                    sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8")
                # The canonical engine reader validates shapes, signs, IDs and
                # missing-value semantics before the new directory is published.
                validated = read_stack(staging)
                if validated.shape != shape or validated.phase_convention != "secondary_minus_reference":
                    raise PSStackAdapterError("PS_STACK_VALIDATION", "Engine rejected the generated canonical stack")
                # On Windows the engine reader's mmap handles must be closed
                # before the staging directory can be atomically renamed.
                for name in ("phase_rad", "topo_phase_per_m", "dates", "xy_m",
                             "lonlat_deg", "point_ids", "amplitude_dispersion"):
                    value = getattr(validated, name, None)
                    mmap = getattr(value, "_mmap", None)
                    if mmap is not None:
                        mmap.close()
                del validated
                for value in arrays.values():
                    mmap = getattr(value, "_mmap", None)
                    if mmap is not None:
                        mmap.close()
                staging.rename(target)
                return {"status": "PREPARED", "stack_path": str(target), "points": n_points,
                        "epochs": len(dates), "reference_date": reference, "metric_crs": metric_crs,
                        "phase_convention": "secondary_minus_reference", "wavelength_m": wavelength,
                        "upstream_validation": receipt, "scientific_status": "NOT_INDEPENDENTLY_VALIDATED"}
            except BaseException:
                for value in locals().get("arrays", {}).values():
                    mmap = getattr(value, "_mmap", None)
                    if mmap is not None:
                        try:
                            mmap.close()
                        except OSError:
                            pass
                shutil.rmtree(staging, ignore_errors=True)
                raise
    except PSStackAdapterError:
        raise
    except Exception as exc:
        raise PSStackAdapterError("PS_STACK_ADAPTER_FAILED", str(exc)) from exc
