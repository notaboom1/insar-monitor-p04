"""Atomic, schema-checked exchange files for MintPy and native raster readers.

The phase sign is intentionally UNCHANGED from this engine's earlier times
conjugate(later) interferogram. MintPy solves a later-minus-earlier phase series
and multiplies by -wavelength/(4*pi); its LOS displacement is toward-positive.
Thus a positive phase here means range increased, and MintPy yields negative
toward-positive displacement. Negating the exported phase would be a sign bug.
Primary-source provenance and conventions are in docs/SOURCE_AUDIT.md.
"""
from __future__ import annotations

from datetime import datetime, timezone
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Mapping
import xml.etree.ElementTree as ET

import numpy as np

from .errors import ProcessingError
from .runtime import check_cancelled

PHASE_CONVENTION = "reference_times_conjugate_secondary"
BPERP_CONVENTION = "sign(dot(cross(target-ref_position,sec-ref_position),ref_velocity))*sqrt(norm(sec-ref_position)^2-dot(sec-ref_position,look_unit)^2)"
AZIMUTH_CONVENTION = "ground_to_satellite_LOS_anticlockwise_from_north_degrees"
MINTPY_REFERENCE_COMMIT = "b9bc62148e0f9b592bd3344f36ab524638164590"
_GEOMETRY_FIELDS = ("height", "latitude", "longitude", "incidenceAngle", "azimuthAngle")
_WORKFLOW_METADATA = ("RANGE_PIXEL_SIZE", "EARTH_RADIUS", "CENTER_LINE_UTC", "HEIGHT",
                      "STARTING_RANGE", "PLATFORM", "ORBIT_DIRECTION", "ALOOKS", "RLOOKS")


def _h5py():
    try:
        import h5py
    except ImportError as exc:
        raise ProcessingError("HDF5_DEPENDENCY", "Bundle h5py to export or inspect MintPy HDF5 files") from exc
    return h5py


def _date_network(dates, pairs):
    dates, pairs = tuple(dates), tuple(pairs)
    if len(dates) < 2 or any(not isinstance(date, str) for date in dates) or len(set(dates)) != len(dates):
        raise ProcessingError("EXPORT_DATES", "At least two unique acquisition dates are required")
    for date in dates:
        if not isinstance(date, str) or re.fullmatch(r"[0-9]{8}", date) is None:
            raise ProcessingError("EXPORT_DATES", "Dates must be YYYYMMDD strings")
        try:
            datetime.strptime(date, "%Y%m%d")
        except ValueError as exc:
            raise ProcessingError("EXPORT_DATES", f"Invalid acquisition date {date!r}") from exc
    if dates != tuple(sorted(dates)):
        raise ProcessingError("EXPORT_DATES", "Acquisition dates must be in chronological order")
    if not pairs:
        raise ProcessingError("EXPORT_NETWORK", "At least one interferogram is required")
    adjacency = {date: set() for date in dates}
    normalized, seen = [], set()
    for pair in pairs:
        if not isinstance(pair, (tuple, list, np.ndarray)) or len(pair) != 2:
            raise ProcessingError("EXPORT_NETWORK", "Every interferogram pair needs two dates")
        first, second = pair
        if first not in adjacency or second not in adjacency or first >= second:
            raise ProcessingError("EXPORT_NETWORK", f"Pair {pair!r} must contain known, earlier/later dates")
        value = (first, second)
        if value in seen:
            raise ProcessingError("EXPORT_NETWORK", f"Duplicate interferogram pair {value!r}")
        seen.add(value)
        normalized.append(value)
        adjacency[first].add(second)
        adjacency[second].add(first)
    visited, pending = {dates[0]}, [dates[0]]
    while pending:
        current = pending.pop()
        for date in adjacency[current] - visited:
            visited.add(date)
            pending.append(date)
    if len(visited) != len(dates):
        raise ProcessingError("EXPORT_NETWORK_DISCONNECTED", f"Disconnected acquisitions: {sorted(set(dates)-visited)}")
    return dates, tuple(normalized)


def _metadata_dict(metadata):
    if metadata is None:
        return {}
    if not isinstance(metadata, Mapping):
        raise ProcessingError("EXPORT_METADATA", "metadata must be a mapping of scalar attributes")
    result = {}
    for name, value in metadata.items():
        if not isinstance(name, str) or not name:
            raise ProcessingError("EXPORT_METADATA", "Attribute names must be nonempty strings")
        if isinstance(value, np.generic):
            value = value.item()
        if not isinstance(value, (str, int, float, bool)):
            raise ProcessingError("EXPORT_METADATA", f"Attribute {name} is not a scalar")
        if isinstance(value, float) and not math.isfinite(value):
            raise ProcessingError("EXPORT_METADATA", f"Attribute {name} is nonfinite")
        result[name] = value
    return result


def _checked_float32(array, name, mask=None):
    source = np.asarray(array)
    if source.dtype.kind not in "fiu":
        raise ProcessingError("EXPORT_DTYPE", f"{name} must be a real numeric array")
    selected = source if mask is None else source[mask]
    if np.any(np.isfinite(selected) & (np.abs(selected.astype(np.float64)) > np.finfo(np.float32).max)):
        raise ProcessingError("EXPORT_PRECISION", f"{name} cannot be represented as float32")
    with np.errstate(over="ignore", invalid="ignore"):
        return source.astype(np.float32, copy=False)


def _observation_block(phase, coherence, components):
    """Normalize one bounded block, or the array API's already resident cube."""
    phase, coh, component = np.asarray(phase), np.asarray(coherence), np.asarray(components)
    if coh.shape != phase.shape or component.shape != phase.shape:
        raise ProcessingError("EXPORT_SHAPE", "Phase, coherence and components must have identical shapes")
    if component.dtype.kind not in "iu" or np.any(component < 0) or np.any(component > np.iinfo(np.uint32).max):
        raise ProcessingError("EXPORT_COMPONENTS", "Components must be nonnegative integers fitting uint32")
    valid = component > 0
    phase = _checked_float32(phase, "unwrapPhase", valid)
    coh = _checked_float32(coh, "coherence", valid)
    if not np.isfinite(phase[valid]).all() or not np.isfinite(coh[valid]).all():
        raise ProcessingError("EXPORT_MASK", "Positive components require finite phase and coherence")
    if np.any((coh[valid] < 0) | (coh[valid] > 1)):
        raise ProcessingError("EXPORT_COHERENCE", "Valid coherence must be in [0, 1]")
    return (np.where(valid, phase, np.nan).astype(np.float32),
            np.where(valid, coh, np.nan).astype(np.float32),
            component.astype(np.uint32), valid)


def _spatial_baseline_block(baseline, valid):
    raw = np.asarray(baseline)
    if raw.shape != valid.shape:
        raise ProcessingError("EXPORT_BASELINE", "Spatial baseline shape differs from observations")
    result = _checked_float32(raw, "bperpSpatial", valid)
    if not np.isfinite(result[valid]).all():
        raise ProcessingError("EXPORT_BASELINE", "Every valid observation needs a finite spatial baseline")
    return np.where(valid, result, np.nan).astype(np.float32)


def _geometry(geometry, shape, observation_valid):
    if not isinstance(geometry, Mapping) or any(name not in geometry for name in _GEOMETRY_FIELDS):
        raise ProcessingError("EXPORT_GEOMETRY", f"Geometry must contain {', '.join(_GEOMETRY_FIELDS)}")
    result = {}
    for name, array in geometry.items():
        if not isinstance(name, str) or not name or "/" in name:
            raise ProcessingError("EXPORT_GEOMETRY", "Geometry fields need simple dataset names")
        raw = np.asarray(array)
        if raw.shape != shape:
            raise ProcessingError("EXPORT_GEOMETRY", f"Geometry {name} has shape {raw.shape}, expected {shape}")
        if name in {"waterMask", "shadowMask", "layoverMask"}:
            if raw.dtype.kind != "b":
                raise ProcessingError("EXPORT_GEOMETRY", f"{name} must be a boolean mask")
            result[name] = raw
        else:
            if raw.dtype.kind not in "fiu":
                raise ProcessingError("EXPORT_DTYPE", f"Geometry {name} must be a real numeric array")
            # Preserve supplied double-precision coordinates/heights. A degree
            # rounded to float32 can move a geographic point by decimetres.
            result[name] = raw.astype(np.float64 if raw.dtype.itemsize > 4 else np.float32, copy=False)
    needed = np.any(observation_valid, axis=0)
    finite = np.logical_and.reduce([np.isfinite(result[name]) for name in _GEOMETRY_FIELDS])
    if np.any(needed & ~finite):
        raise ProcessingError("EXPORT_GEOMETRY", "Every valid observation requires finite geometry")
    for name, lower, upper in (("latitude", -90, 90), ("longitude", -180, 180),
                               ("incidenceAngle", 0, 90), ("azimuthAngle", -360, 360)):
        if np.any(needed & ((result[name] < lower) | (result[name] > upper))):
            raise ProcessingError("EXPORT_GEOMETRY", f"{name} must be degrees in [{lower}, {upper}]")
    return result


def _streaming_geometry(geometry, shape):
    """Validate descriptors without casting or scanning full geometry rasters.

    ndarray/memmap inputs remain views of their existing storage, including
    integer diagnostic bit fields. Finite values and geographic ranges are
    checked against actual observation support by _stream_pair in row blocks.
    """
    if not isinstance(geometry, Mapping) or any(name not in geometry for name in _GEOMETRY_FIELDS):
        raise ProcessingError("EXPORT_GEOMETRY", f"Geometry must contain {', '.join(_GEOMETRY_FIELDS)}")
    result = {}
    for name, array in geometry.items():
        if not isinstance(name, str) or not name or "/" in name:
            raise ProcessingError("EXPORT_GEOMETRY", "Geometry fields need simple dataset names")
        raw = np.asarray(array)
        if raw.shape != shape:
            raise ProcessingError("EXPORT_GEOMETRY", f"Geometry {name} has shape {raw.shape}, expected {shape}")
        if name in {"waterMask", "shadowMask", "layoverMask"}:
            if raw.dtype.kind != "b":
                raise ProcessingError("EXPORT_GEOMETRY", f"{name} must be a boolean mask")
        elif raw.dtype.kind not in "fiu":
            raise ProcessingError("EXPORT_DTYPE", f"Geometry {name} must be a real numeric array")
        result[name] = raw
    return result


def _attributes(metadata, shape, wavelength, dates):
    reserved = {
        "FILE_TYPE": "ifgramStack", "PROCESSOR": "isce2_s1", "UNIT": "radian",
        "LENGTH": str(shape[0]), "WIDTH": str(shape[1]), "WAVELENGTH": str(float(wavelength)),
        "PHASE_CONVENTION": PHASE_CONVENTION,
        "RANGE_CHANGE_SIGN": "away_positive_phase",
        "MINTPY_DISPLACEMENT_SIGN": "toward_satellite_positive",
        "MINTPY_PHASE_SIGN_MULTIPLIER": "1",
        "BPERP_CONVENTION": BPERP_CONVENTION,
        "BPERP_REPRESENTATION": metadata.get("BPERP_REPRESENTATION", "caller_supplied_pair_baselines"),
        "AZIMUTH_ANGLE_CONVENTION": AZIMUTH_CONVENTION,
        "HEIGHT_REFERENCE": "ELLIPSOIDAL_H",
        "START_DATE": dates[0], "END_DATE": dates[-1],
        "DATA_TYPE": "float32",
    }
    for key, value in metadata.items():
        if key in reserved and str(value) != str(reserved[key]):
            # Physical numeric facts may have equivalent scalar representations.
            numeric_equal = False
            if key in {"LENGTH", "WIDTH", "WAVELENGTH"}:
                try:
                    numeric_equal = float(value) == float(reserved[key])
                except (TypeError, ValueError):
                    pass
            if not numeric_equal:
                raise ProcessingError("EXPORT_METADATA_CONFLICT", f"Attribute {key} contradicts the exported data")
    for key in ("ALOOKS", "RLOOKS", "RANGE_PIXEL_SIZE", "EARTH_RADIUS", "HEIGHT", "STARTING_RANGE"):
        if key in metadata:
            try:
                value = float(metadata[key])
                if not math.isfinite(value) or value <= 0:
                    raise ValueError
            except (TypeError, ValueError) as exc:
                raise ProcessingError("EXPORT_METADATA", f"{key} must be finite and positive") from exc
    return {**metadata, **reserved}


def _dataset(handle, name, values, *, units=None):
    array = np.asarray(values)
    options = {}
    if array.ndim >= 2:
        shape = array.shape
        options = {"chunks": ((1,) if array.ndim == 3 else ()) +
                   (min(shape[-2], 256), min(shape[-1], 256)),
                   "compression": "gzip", "compression_opts": 4, "shuffle": True}
    dataset = handle.create_dataset(name, data=array, **options)
    if units:
        dataset.attrs["UNIT"] = units
    return dataset


def _write_stack_file(path, phase, coherence, components, pairs, mean_baseline, spatial_baseline, attrs):
    with _h5py().File(path, "w") as file:
        for key, value in attrs.items():
            file.attrs[key] = value
        _dataset(file, "date", np.asarray(pairs, dtype="S8"))
        _dataset(file, "dropIfgram", np.ones(len(pairs), dtype=bool))
        _dataset(file, "bperp", mean_baseline, units="m")
        if spatial_baseline is not None:
            _dataset(file, "bperpSpatial", spatial_baseline, units="m")
        _dataset(file, "unwrapPhase", phase, units="radian")
        _dataset(file, "coherence", coherence, units="1")
        _dataset(file, "connectComponent", components, units="1")
        file["unwrapPhase"].attrs["NO_DATA_VALUE"] = "NaN"
        file["coherence"].attrs["NO_DATA_VALUE"] = "NaN"
        file["connectComponent"].attrs["NO_DATA_VALUE"] = 0
        file.flush()


def _write_geometry_file(path, geometry, attrs, *, cancelled=None):
    check_cancelled(cancelled)
    with _h5py().File(path, "w") as file:
        for key, value in attrs.items():
            file.attrs[key] = value
        file.attrs["FILE_TYPE"] = "geometry"
        file.attrs["UNIT"] = "mixed"
        for name, values in geometry.items():
            check_cancelled(cancelled)
            units = "degree" if name in {"latitude", "longitude", "incidenceAngle", "azimuthAngle"} else "m"
            if values.dtype.kind == "b" or name in {"visibilityUnknown", "visibilityReason", "amplitudeDispersion"}:
                units = "1"
            dataset = file.create_dataset(name, shape=values.shape, dtype=values.dtype,
                chunks=(min(values.shape[0],256),min(values.shape[1],256)),
                compression="gzip",compression_opts=4,shuffle=True)
            dataset.attrs["UNIT"] = units
            for start in range(0,values.shape[0],256):
                check_cancelled(cancelled)
                stop=min(start+256,values.shape[0])
                dataset[start:stop,:] = values[start:stop,:]
        check_cancelled(cancelled)
        file.flush()


def _sha256(path, cancelled=None):
    check_cancelled(cancelled)
    digest = hashlib.sha256()
    with Path(path).open("rb") as file:
        for block in iter(lambda: file.read(4 * 1024 * 1024), b""):
            check_cancelled(cancelled)
            digest.update(block)
    check_cancelled(cancelled)
    return digest.hexdigest()


def _normalize_acquisition_instants(dates, values):
    if values is None:
        return None
    if isinstance(values, (str, bytes)) or not isinstance(values, (list, tuple)) or len(values) != len(dates):
        raise ProcessingError("EXPORT_TIME_CONTRACT", "Provide one exact UTC instant for each acquisition date")
    normalized = []
    for date, value in zip(dates, values):
        if not isinstance(value, str) or len(value) > 40:
            raise ProcessingError("EXPORT_TIME_CONTRACT", "Acquisition instants must be bounded ISO-8601 strings")
        try:
            instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if instant.tzinfo is None or instant.utcoffset() != timezone.utc.utcoffset(instant):
                raise ValueError("UTC offset required")
            canonical = instant.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
            if canonical[:10].replace("-", "") != date:
                raise ValueError("date disagrees")
        except (ValueError, OverflowError) as exc:
            raise ProcessingError("EXPORT_TIME_CONTRACT", "Each UTC instant must match its YYYYMMDD date label") from exc
        normalized.append(canonical)
    if normalized != sorted(normalized) or len(set(normalized)) != len(normalized):
        raise ProcessingError("EXPORT_TIME_CONTRACT", "Acquisition instants must be unique and strictly increasing")
    return normalized


def write_mintpy_inputs(
    output_dir, dates, pairs, unwrap_phase, coherence, connect_component,
    geometry, wavelength, *, bperp=None, metadata=None,
) -> dict[str, Path]:
    """Write an atomic new bundle with actual phase, baselines and geometry.

    ``output_dir`` must not exist. ``unwrap_phase``, ``coherence`` and integer
    ``connect_component`` have shape (pairs, rows, columns). Component > 0 is
    the authoritative valid mask: those phase/coherence values must be finite;
    component 0 is written as NaN in the two floating datasets. Valid zero phase
    is retained. Independent component gauges are preserved, not harmonized.

    ``bperp`` is mandatory, either (pairs,) signed metres or a matching spatial
    cube. A cube is retained as the nonstandard ``bperpSpatial`` dataset and its
    valid-pixel means form MintPy's standard 1-D ``bperp``. The official ISCE2
    baseline convention is signed transverse magnitude: sign of
    dot(cross(target-reference_position, secondary-reference_position),
    reference_velocity), times the baseline component perpendicular to LOS.
    For a common-reference stack, supplied edge baselines are differences of
    epoch baselines in that reference geometry. Set metadata
    BPERP_REPRESENTATION='difference_of_epoch_baselines_relative_to_common_reference'
    and REFERENCE_DATE explicitly for that representation; these are not
    claimed to be exact baselines recomputed in every edge's local frame.

    Geometry azimuthAngle is the LOS from ground to satellite measured
    anti-clockwise from north, in degrees. Height is WGS84 ellipsoidal metres.
    No unwrapping, gauge alignment, baseline fabrication or sign conversion is
    performed by this writer. A bundle meeting this schema is not evidence of
    scientific correctness or of complete MintPy workflow metadata.
    """
    dates, pairs = _date_network(dates, pairs)
    if not np.isscalar(wavelength) or not math.isfinite(float(wavelength)) or wavelength <= 0:
        raise ProcessingError("EXPORT_WAVELENGTH", "Wavelength must be finite positive metres")
    if bperp is None:
        raise ProcessingError("BPERP_REQUIRED", "Supply measured/computed perpendicular baselines; zeros are not fabricated")
    phase = np.asarray(unwrap_phase)
    if phase.ndim != 3 or phase.shape[0] != len(pairs) or 0 in phase.shape:
        raise ProcessingError("EXPORT_SHAPE", "unwrap_phase must have shape (pairs, rows, columns)")
    phase, coh, component, valid = _observation_block(phase, coherence, connect_component)
    if np.any(np.count_nonzero(valid, axis=(1, 2)) == 0):
        raise ProcessingError("EXPORT_EMPTY_PAIR", "Every interferogram must have at least one valid component")
    geometry = _geometry(geometry, phase.shape[1:], valid)
    baseline = np.asarray(bperp)
    if baseline.shape == (len(pairs),):
        mean_baseline = _checked_float32(baseline, "bperp")
        if not np.isfinite(mean_baseline).all():
            raise ProcessingError("EXPORT_BASELINE", "All pair baselines must be finite")
        spatial_baseline = None
    elif baseline.shape == phase.shape:
        spatial_baseline = _spatial_baseline_block(baseline, valid)
        mean_baseline = np.array([np.mean(spatial_baseline[i][valid[i]], dtype=np.float64)
                                  for i in range(len(pairs))], dtype=np.float32)
    else:
        raise ProcessingError("EXPORT_BASELINE", "bperp must be (pairs,) or match the phase cube")
    metadata = _metadata_dict(metadata)
    attrs = _attributes(metadata, phase.shape[1:], wavelength, dates)
    destination = Path(output_dir).resolve()
    if destination.exists():
        raise ProcessingError("EXPORT_EXISTS", f"Output directory already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.partial-", dir=destination.parent))
    names = {"ifgramStack": "ifgramStack.h5", "geometryRadar": "geometryRadar.h5", "manifest": "manifest.json"}
    try:
        stack_partial = staging / (names["ifgramStack"] + ".partial")
        geometry_partial = staging / (names["geometryRadar"] + ".partial")
        _write_stack_file(stack_partial, phase, coh, component, pairs, mean_baseline, spatial_baseline, attrs)
        _write_geometry_file(geometry_partial, geometry, attrs)
        stack_partial.rename(staging / names["ifgramStack"])
        geometry_partial.rename(staging / names["geometryRadar"])
        limitations = [
            "Schema validation does not establish scientific accuracy or real-scene equivalence.",
            "Graph connectivity is global; per-pixel temporal connectivity must be checked during inversion.",
            "Connected-component phase gauges are preserved and require downstream reference/closure handling.",
            "Formal geometry does not by itself establish absence of layover or radar shadow.",
        ]
        if "shadowMask" not in geometry or "layoverMask" not in geometry:
            limitations.append("A complete layover/shadow detection result was not supplied; no mask was fabricated.")
        manifest = {
            "schema_version": 1, "status": "complete", "processor": "isce2_s1",
            "dates": list(dates), "pairs": [list(pair) for pair in pairs],
            "shape": list(phase.shape), "phase_convention": PHASE_CONVENTION,
            "phase_sign_multiplier": 1, "mintpy_displacement_sign": "toward_satellite_positive",
            "mintpy_source_commit": MINTPY_REFERENCE_COMMIT,
            "baseline_convention": BPERP_CONVENTION, "azimuth_angle_convention": AZIMUTH_CONVENTION,
            "baseline_representation": attrs["BPERP_REPRESENTATION"],
            "missing_workflow_metadata": [key for key in _WORKFLOW_METADATA if key not in attrs],
            "valid_pixels_per_pair": np.count_nonzero(valid, axis=(1, 2)).tolist(),
            "limitations": limitations,
            "files": {key: {"name": names[key], "sha256": _sha256(staging / names[key])}
                      for key in ("ifgramStack", "geometryRadar")},
        }
        temporary_manifest = staging / (names["manifest"] + ".partial")
        temporary_manifest.write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        temporary_manifest.rename(staging / names["manifest"])
        inspect_mintpy_inputs(staging)
        if destination.exists():
            raise ProcessingError("EXPORT_EXISTS", "Output directory appeared while exporting")
        staging.rename(destination)
        return {key: destination / name for key, name in names.items()}
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


@contextmanager
def _product_arrays(product, *, cancelled=None):
    """Open only mmap NPY rasters, and release every Windows mapping on exit."""
    if not isinstance(product, Mapping):
        raise ProcessingError("EXPORT_PRODUCT", "Each product must map raster keys to NPY paths")
    opened, provenance = {}, {}
    try:
        for name in ("unwrapped", "coherence", "connect_component", "bperp"):
            check_cancelled(cancelled)
            if name not in product or product[name] is None:
                code = "BPERP_REQUIRED" if name == "bperp" else "EXPORT_PRODUCT"
                raise ProcessingError(code, f"Product is missing {name}")
            path = Path(product[name]).resolve()
            if path.suffix.lower() != ".npy" or not path.is_file():
                code = "BPERP_REQUIRED" if name == "bperp" else "EXPORT_PRODUCT"
                raise ProcessingError(code, f"{name} must identify an existing NPY raster")
            before = path.stat()
            try:
                array = np.load(path, mmap_mode="r", allow_pickle=False)
            except (OSError, TypeError, ValueError) as exc:
                raise ProcessingError("EXPORT_PRODUCT", f"Cannot mmap {name} NPY raster") from exc
            if not isinstance(array, np.memmap):
                if hasattr(array, "close"):
                    array.close()
                raise ProcessingError("EXPORT_PRODUCT", "Streaming requires mmap-backed NPY rasters")
            opened[name] = array
            provenance[name] = {"path": str(path), "size_bytes": before.st_size, "mtime_ns": before.st_mtime_ns}
        check_cancelled(cancelled)
        yield opened, provenance
        for record in provenance.values():
            check_cancelled(cancelled)
            after = Path(record["path"]).stat()
            if after.st_size != record["size_bytes"] or after.st_mtime_ns != record["mtime_ns"]:
                raise ProcessingError("EXPORT_INPUT_CHANGED", "A product raster changed during export")
    finally:
        for array in opened.values():
            mapping = getattr(array, "_mmap", None)
            if mapping is not None:
                mapping.close()
        opened.clear()


def _stream_pair(stack, index, arrays, geometry, shape, *, cancelled=None):
    check_cancelled(cancelled)
    for name, array in arrays.items():
        if array.shape != shape or array.ndim != 2:
            raise ProcessingError("EXPORT_SHAPE", f"Product {name} does not match common raster shape {shape}")
    valid_count, baseline_sum = 0, 0.0
    for start in range(0, shape[0], 256):
        check_cancelled(cancelled)
        rows = slice(start, min(start + 256, shape[0]))
        phase, coh, components, valid = _observation_block(
            arrays["unwrapped"][rows], arrays["coherence"][rows], arrays["connect_component"][rows])
        baseline = _spatial_baseline_block(arrays["bperp"][rows], valid)
        geometry_block = {name: values[rows] for name, values in geometry.items()}
        _geometry(geometry_block, valid.shape, valid[None, ...])
        check_cancelled(cancelled)
        stack["unwrapPhase"][index, rows, :] = phase
        stack["coherence"][index, rows, :] = coh
        stack["connectComponent"][index, rows, :] = components
        stack["bperpSpatial"][index, rows, :] = baseline
        valid_count += int(np.count_nonzero(valid))
        baseline_sum += float(np.sum(baseline[valid], dtype=np.float64))
    if valid_count == 0:
        raise ProcessingError("EXPORT_EMPTY_PAIR", f"Interferogram {index} has no valid component")
    stack["bperp"][index] = np.float32(baseline_sum / valid_count)
    check_cancelled(cancelled)
    return valid_count


def write_mintpy_inputs_streaming(
    output_dir, dates, pairs, products, geometry, wavelength, *, metadata=None,
    acquisition_instants_utc=None, geometry_contract=None, cancelled=None,
) -> dict[str, Path]:
    """Export an actual stack without allocating a full observation cube.

    ``products`` is a sequence in pair order. Each item maps ``unwrapped``,
    ``coherence``, ``connect_component`` and ``bperp`` to 2-D NPY paths on the
    common reference grid. All four are opened read-only with mmap and read
    in at most 256-row blocks. Each mapping is explicitly closed in ``finally``
    before moving to the next pair, including after validation errors.

    Baselines are real spatial rasters in signed metres, using the official
    ISCE2 signed-transverse convention described by ``write_mintpy_inputs``.
    A common-reference stack supplies differences between epoch baselines
    measured relative to that common reference, and declares this through
    BPERP_REPRESENTATION metadata. Their valid-pixel
    means populate standard ``bperp``; the original masked arrays are preserved
    as ``bperpSpatial``. Component IDs provide the validity mask. No phase sign
    changes or unwrap/baseline substitutes are made. Common geometry uses
    memory proportional to one raster, not the number of interferograms.

    The destination must not exist. Complete files and a verified final
    manifest are published together through a same-parent directory rename.
    Input paths, sizes and modification timestamps are retained as provenance;
    output file SHA256 hashes are authoritative bundle integrity checks.
    ``cancelled`` may be a host cancellation/deadline callback. It is checked
    between pair blocks, geometry blocks, hash chunks and schema blocks. A
    cancelled export closes its files and removes its unpublished staging tree.
    """
    check_cancelled(cancelled)
    dates, pairs = _date_network(dates, pairs)
    products = tuple(products)
    if len(products) != len(pairs):
        raise ProcessingError("EXPORT_PRODUCT", "One product mapping is required per date pair")
    if not np.isscalar(wavelength) or not math.isfinite(float(wavelength)) or wavelength <= 0:
        raise ProcessingError("EXPORT_WAVELENGTH", "Wavelength must be finite positive metres")
    with _product_arrays(products[0],cancelled=cancelled) as (first, _):
        shape = first["unwrapped"].shape
        if len(shape) != 2 or 0 in shape:
            raise ProcessingError("EXPORT_SHAPE", "Products must contain nonempty 2-D rasters")
    # Only descriptor validation here: a scene-sized all-false support mask
    # would still trigger whole-raster finite/range temporaries and dtype
    # casts. Actual observed geometry is validated in _stream_pair blocks.
    geometry = _streaming_geometry(geometry, shape)
    check_cancelled(cancelled)
    metadata = _metadata_dict(metadata)
    attrs = _attributes(metadata, shape, wavelength, dates)
    acquisition_instants_utc = _normalize_acquisition_instants(dates, acquisition_instants_utc)
    if geometry_contract is not None and (not isinstance(geometry_contract, Mapping)
            or not isinstance(geometry_contract.get("grid"), Mapping)):
        raise ProcessingError("EXPORT_GEOMETRY_CONTRACT", "geometry_contract must declare a grid object")
    if acquisition_instants_utc is not None and geometry_contract is None:
        raise ProcessingError("EXPORT_GEOMETRY_CONTRACT", "exact SAFE instants require an explicit radar-grid contract")
    destination = Path(output_dir).resolve()
    if destination.exists():
        raise ProcessingError("EXPORT_EXISTS", f"Output directory already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.partial-", dir=destination.parent))
    names = {"ifgramStack": "ifgramStack.h5", "geometryRadar": "geometryRadar.h5", "manifest": "manifest.json"}
    valid_counts, source_records = [], []
    try:
        check_cancelled(cancelled)
        stack_partial = staging / (names["ifgramStack"] + ".partial")
        geometry_partial = staging / (names["geometryRadar"] + ".partial")
        cube_shape = (len(pairs), *shape)
        chunks = (1, min(shape[0], 256), min(shape[1], 256))
        with _h5py().File(stack_partial, "w") as stack:
            for key, value in attrs.items():
                stack.attrs[key] = value
            _dataset(stack, "date", np.asarray(pairs, dtype="S8"))
            _dataset(stack, "dropIfgram", np.ones(len(pairs), dtype=bool))
            bperp = stack.create_dataset("bperp", shape=(len(pairs),), dtype="float32", fillvalue=np.nan)
            bperp.attrs["UNIT"] = "m"
            for name, dtype, fill, unit in (("unwrapPhase", "float32", np.nan, "radian"),
                                            ("coherence", "float32", np.nan, "1"),
                                            ("connectComponent", "uint32", 0, "1"),
                                            ("bperpSpatial", "float32", np.nan, "m")):
                dataset = stack.create_dataset(name, shape=cube_shape, dtype=dtype, chunks=chunks,
                                               compression="gzip", compression_opts=4, shuffle=True,
                                               fillvalue=fill)
                dataset.attrs["UNIT"] = unit
                dataset.attrs["NO_DATA_VALUE"] = 0 if name == "connectComponent" else "NaN"
            for index, product in enumerate(products):
                check_cancelled(cancelled)
                with _product_arrays(product,cancelled=cancelled) as (arrays, provenance):
                    valid_counts.append(_stream_pair(stack,index,arrays,geometry,shape,cancelled=cancelled))
                    source_records.append({"pair": list(pairs[index]), "rasters": provenance})
            check_cancelled(cancelled)
            stack.flush()
        _write_geometry_file(geometry_partial,geometry,attrs,cancelled=cancelled)
        check_cancelled(cancelled)
        stack_partial.rename(staging / names["ifgramStack"])
        geometry_partial.rename(staging / names["geometryRadar"])
        native_contract = None
        if acquisition_instants_utc is not None or geometry_contract is not None:
            geometry_sha = _sha256(staging / names["geometryRadar"], cancelled=cancelled)
            grid = None if geometry_contract is None else dict(geometry_contract["grid"])
            fields = {} if geometry_contract is None else dict(geometry_contract.get("geometry_fields", {}))
            los = {} if geometry_contract is None else dict(geometry_contract.get("los", {}))
            payload = {"schema_version": "insar-geometry-time-contract/1",
                "grid": grid, "geometry_fields": fields, "los": los,
                "geometry_asset": {"name": names["geometryRadar"], "sha256": geometry_sha,
                    "datasets": {name: {"shape": list(shape), "unit": fields.get(name, {}).get("unit")}
                                  for name in fields}},
                "time": {"date_labels": list(dates),
                    "axis_time_basis": "UTC_INSTANT" if acquisition_instants_utc is not None else "UTC_DATE",
                    "acquisition_instants_utc": acquisition_instants_utc},
                "units": {} if geometry_contract is None else dict(geometry_contract.get("units", {})),
                "mask_semantics": {} if geometry_contract is None else dict(geometry_contract.get("mask_semantics", {})),
                "phase_convention": None if geometry_contract is None else geometry_contract.get("phase_convention")}
            grid_identity = json.dumps({"grid": grid, "geometry_sha256": geometry_sha,
                "dates": dates, "acquisition_instants_utc": acquisition_instants_utc},
                sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
            payload["grid_id"] = hashlib.sha256(grid_identity.encode("utf-8")).hexdigest()
            native_contract = payload
            encoded_contract = json.dumps(native_contract, sort_keys=True, separators=(",", ":"),
                                          ensure_ascii=False, allow_nan=False)
            if len(encoded_contract.encode("utf-8")) > 48 * 1024:
                raise ProcessingError("EXPORT_GEOMETRY_CONTRACT", "geometry/time contract exceeds its metadata budget")
            with _h5py().File(staging / names["ifgramStack"], "r+") as stack:
                stack.attrs["NATIVE_GEOMETRY_TIME_CONTRACT_JSON"] = encoded_contract
                if acquisition_instants_utc is not None:
                    stack.create_dataset("NATIVE_ACQUISITION_INSTANTS_UTC",
                        data=np.asarray(acquisition_instants_utc, dtype="S40"))
                stack.flush()
        limitations = [
            "Schema validation does not establish scientific accuracy or real-scene equivalence.",
            "Graph connectivity is global; per-pixel temporal connectivity must be checked during inversion.",
            "Connected-component phase gauges are preserved and require downstream reference/closure handling.",
            "Formal geometry does not by itself establish absence of layover or radar shadow.",
        ]
        if "shadowMask" not in geometry or "layoverMask" not in geometry:
            limitations.append("A complete layover/shadow detection result was not supplied; no mask was fabricated.")
        manifest = {
            "schema_version": 1, "status": "complete", "processor": "isce2_s1",
            "dates": list(dates), "pairs": [list(pair) for pair in pairs], "shape": list(cube_shape),
            "phase_convention": PHASE_CONVENTION, "phase_sign_multiplier": 1,
            "mintpy_displacement_sign": "toward_satellite_positive",
            "mintpy_source_commit": MINTPY_REFERENCE_COMMIT,
            "baseline_convention": BPERP_CONVENTION, "azimuth_angle_convention": AZIMUTH_CONVENTION,
            "baseline_representation": attrs["BPERP_REPRESENTATION"],
            "missing_workflow_metadata": [key for key in _WORKFLOW_METADATA if key not in attrs],
            "valid_pixels_per_pair": valid_counts, "limitations": limitations,
            "streaming": {"max_block_rows": 256, "full_stack_materialized": False},
            "source_products": source_records,
            "geometry_time_contract": native_contract,
            "files": {key: {"name": names[key], "sha256": _sha256(staging / names[key],cancelled=cancelled)}
                      for key in ("ifgramStack", "geometryRadar")},
        }
        temporary_manifest = staging / (names["manifest"] + ".partial")
        temporary_manifest.write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        temporary_manifest.rename(staging / names["manifest"])
        inspect_mintpy_inputs(staging,cancelled=cancelled)
        check_cancelled(cancelled)
        if destination.exists():
            raise ProcessingError("EXPORT_EXISTS", "Output directory appeared while exporting")
        staging.rename(destination)
        return {key: destination / name for key, name in names.items()}
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _as_text(value):
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def inspect_mintpy_inputs(paths, *, cancelled=None) -> dict:
    """Read schema, dates, graph, masks and geometry; fail on partial/tampered bundles.

    ``paths`` is either the writer's returned mapping or the bundle directory.
    Returns numerical/schema diagnostics only. This does not perform a MintPy
    time-series inversion or resolve independent unwrapped component gauges.
    Raster data are checked in row blocks to avoid loading another whole stack.
    An optional cancellation/deadline callback is checked during hashes and
    row-block scans; cancellation closes all HDF5 handles without changing files.
    """
    check_cancelled(cancelled)
    if isinstance(paths, Mapping):
        try:
            resolved = {key: Path(paths[key]) for key in ("ifgramStack", "geometryRadar", "manifest")}
        except KeyError as exc:
            raise ProcessingError("EXPORT_SCHEMA", "Paths need ifgramStack, geometryRadar and manifest") from exc
    else:
        root = Path(paths)
        resolved = {"ifgramStack": root / "ifgramStack.h5", "geometryRadar": root / "geometryRadar.h5",
                    "manifest": root / "manifest.json"}
    if any(not path.is_file() for path in resolved.values()):
        raise ProcessingError("EXPORT_INCOMPLETE", "Complete HDF5 pair and final manifest are required")
    try:
        manifest = json.loads(resolved["manifest"].read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise ProcessingError("EXPORT_SCHEMA", "Manifest is not readable JSON") from exc
    if manifest.get("schema_version") != 1 or manifest.get("status") != "complete":
        raise ProcessingError("EXPORT_INCOMPLETE", "Manifest does not describe a complete schema-1 bundle")
    dates, pairs = _date_network(manifest.get("dates", []), manifest.get("pairs", []))
    if manifest.get("phase_convention") != PHASE_CONVENTION or manifest.get("phase_sign_multiplier") != 1:
        raise ProcessingError("EXPORT_PHASE_SIGN", "Unexpected phase convention or sign conversion")
    verified_files = {}
    for key in ("ifgramStack", "geometryRadar"):
        check_cancelled(cancelled)
        record = manifest.get("files", {}).get(key, {})
        before = resolved[key].stat()
        digest = _sha256(resolved[key], cancelled=cancelled)
        after = resolved[key].stat()
        file_identity = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
        if (file_identity(before) != file_identity(after) or record.get("name") != resolved[key].name
                or record.get("sha256") != digest):
            raise ProcessingError("EXPORT_INTEGRITY", f"{key} does not match its final manifest")
        verified_files[key] = file_identity(after)
    h5py = _h5py()
    try:
        check_cancelled(cancelled)
        with h5py.File(resolved["ifgramStack"], "r") as stack, h5py.File(resolved["geometryRadar"], "r") as geom:
            required = {"date", "dropIfgram", "bperp", "unwrapPhase", "coherence", "connectComponent"}
            if not required.issubset(stack) or not set(_GEOMETRY_FIELDS).issubset(geom):
                raise ProcessingError("EXPORT_SCHEMA", "Required HDF5 datasets are missing")
            if _as_text(stack.attrs.get("FILE_TYPE")) != "ifgramStack" or _as_text(geom.attrs.get("FILE_TYPE")) != "geometry":
                raise ProcessingError("EXPORT_SCHEMA", "HDF5 FILE_TYPE attributes are invalid")
            if _as_text(stack.attrs.get("PROCESSOR")) != "isce2_s1" or _as_text(stack.attrs.get("UNIT")) != "radian":
                raise ProcessingError("EXPORT_SCHEMA", "Stack processor or units are invalid")
            if _as_text(stack.attrs.get("PHASE_CONVENTION")) != PHASE_CONVENTION:
                raise ProcessingError("EXPORT_PHASE_SIGN", "Unexpected HDF5 phase convention")
            shape = stack["unwrapPhase"].shape
            if len(shape) != 3 or 0 in shape or shape[0] != len(pairs) or list(shape) != manifest.get("shape"):
                raise ProcessingError("EXPORT_SCHEMA", "Interferogram shape disagrees with dates or manifest")
            if any(stack[name].shape != shape for name in ("coherence", "connectComponent")):
                raise ProcessingError("EXPORT_SCHEMA", "Stack raster shapes differ")
            if stack["unwrapPhase"].dtype.kind != "f" or stack["coherence"].dtype.kind != "f" or stack["connectComponent"].dtype.kind not in "iu":
                raise ProcessingError("EXPORT_SCHEMA", "Unexpected stack raster dtypes")
            if stack["date"].shape != (len(pairs), 2) or stack["date"].dtype != np.dtype("S8"):
                raise ProcessingError("EXPORT_SCHEMA", "date must be an (n,2) S8 dataset")
            stored_pairs = tuple(tuple(_as_text(x) for x in pair) for pair in stack["date"][:])
            if stored_pairs != pairs:
                raise ProcessingError("EXPORT_SCHEMA", "Stored pair order differs from manifest")
            declared_contract = manifest.get("geometry_time_contract")
            raw_contract = stack.attrs.get("NATIVE_GEOMETRY_TIME_CONTRACT_JSON")
            instant_dataset = stack.get("NATIVE_ACQUISITION_INSTANTS_UTC")
            if declared_contract is None:
                if raw_contract is not None or instant_dataset is not None:
                    raise ProcessingError("EXPORT_GEOMETRY_CONTRACT", "HDF5 contains an unbound geometry/time contract")
            else:
                if not isinstance(raw_contract, (str, bytes)):
                    raise ProcessingError("EXPORT_GEOMETRY_CONTRACT", "HDF5 geometry/time contract is missing")
                try:
                    parsed_contract = json.loads(_as_text(raw_contract))
                except (ValueError, TypeError) as exc:
                    raise ProcessingError("EXPORT_GEOMETRY_CONTRACT", "HDF5 geometry/time contract is invalid JSON") from exc
                if parsed_contract != declared_contract or declared_contract.get("schema_version") != "insar-geometry-time-contract/1":
                    raise ProcessingError("EXPORT_GEOMETRY_CONTRACT", "HDF5 geometry/time contract differs from the bundle manifest")
                geometry_record = manifest.get("files", {}).get("geometryRadar", {})
                asset = declared_contract.get("geometry_asset", {})
                if (not isinstance(asset, dict) or asset.get("name") != resolved["geometryRadar"].name
                        or asset.get("sha256") != geometry_record.get("sha256")):
                    raise ProcessingError("EXPORT_GEOMETRY_CONTRACT", "Geometry asset identity is not bound to the final HDF5 hash")
                grid = declared_contract.get("grid")
                if not isinstance(grid, dict) or grid.get("product_shape") != list(shape[1:]):
                    raise ProcessingError("EXPORT_GEOMETRY_CONTRACT", "Grid dimensions disagree with the exported product")
                time_contract = declared_contract.get("time")
                if not isinstance(time_contract, dict):
                    raise ProcessingError("EXPORT_TIME_CONTRACT", "Geometry/time contract has no time axis")
                grid_identity = json.dumps({"grid": grid, "geometry_sha256": geometry_record["sha256"],
                    "dates": list(dates), "acquisition_instants_utc": time_contract.get(
                        "acquisition_instants_utc")}, sort_keys=True, separators=(",", ":"),
                    ensure_ascii=False, allow_nan=False)
                if declared_contract.get("grid_id") != hashlib.sha256(grid_identity.encode("utf-8")).hexdigest():
                    raise ProcessingError("EXPORT_GEOMETRY_CONTRACT", "Grid identifier is not bound to geometry and time")
                fields = declared_contract.get("geometry_fields")
                datasets = asset.get("datasets")
                if (not isinstance(fields, dict) or set(fields) != set(_GEOMETRY_FIELDS)
                        or not isinstance(datasets, dict) or set(datasets) != set(_GEOMETRY_FIELDS)):
                    raise ProcessingError("EXPORT_GEOMETRY_CONTRACT", "Every measured geometry field must be declared")
                expected_units = {"height": "m", "latitude": "degree", "longitude": "degree",
                                  "incidenceAngle": "degree", "azimuthAngle": "degree"}
                for name in _GEOMETRY_FIELDS:
                    field, descriptor = fields[name], datasets[name]
                    geometry_link = geom.get(name, getlink=True)
                    geometry_dataset = geom.get(name)
                    if (not isinstance(field, dict) or field.get("dataset") != name
                            or field.get("unit") != expected_units[name]
                            or not isinstance(descriptor, dict)
                            or descriptor.get("shape") != list(shape[1:])
                            or descriptor.get("unit") != expected_units[name]
                            or not isinstance(geometry_link, h5py.HardLink)
                            or not isinstance(geometry_dataset, h5py.Dataset)
                            or geometry_dataset.is_virtual or geometry_dataset.external
                            or geometry_dataset.shape != shape[1:]
                            or _as_text(geometry_dataset.attrs.get("UNIT", "")) != expected_units[name]):
                        raise ProcessingError("EXPORT_GEOMETRY_CONTRACT", f"Geometry dataset {name} disagrees with its contract")
                los = declared_contract.get("los")
                units = declared_contract.get("units")
                mask = declared_contract.get("mask_semantics")
                if (not isinstance(los, dict) or los.get("positive") != "toward_satellite"
                        or los.get("incidence_dataset") != "incidenceAngle"
                        or los.get("azimuth_dataset") != "azimuthAngle"
                        or not isinstance(declared_contract.get("phase_convention"), str)
                        or not declared_contract["phase_convention"]
                        or not isinstance(units, dict) or units.get("displacement") != "m"
                        or units.get("velocity") != "m/year"
                        or not isinstance(mask, dict) or not isinstance(mask.get("component_datum"), str)
                        or not mask["component_datum"]):
                    raise ProcessingError("EXPORT_GEOMETRY_CONTRACT", "LOS sign, physical units or component datum are missing")
                if time_contract.get("date_labels") != list(dates):
                    raise ProcessingError("EXPORT_TIME_CONTRACT", "Geometry/time contract dates disagree with the bundle")
                instants = time_contract.get("acquisition_instants_utc")
                basis = time_contract.get("axis_time_basis")
                if basis == "UTC_INSTANT":
                    if instant_dataset is None or instant_dataset.shape != (len(dates),) or instant_dataset.dtype.kind != "S":
                        raise ProcessingError("EXPORT_TIME_CONTRACT", "Exact UTC instants require a matching HDF5 dataset")
                    values = [_as_text(value) for value in instant_dataset[:].tolist()]
                    if values != _normalize_acquisition_instants(dates, instants):
                        raise ProcessingError("EXPORT_TIME_CONTRACT", "Exact UTC instants differ from the HDF5 extension dataset")
                elif basis != "UTC_DATE" or instants is not None or instant_dataset is not None:
                    raise ProcessingError("EXPORT_TIME_CONTRACT", "Date-only products must not claim or store exact acquisition instants")
            if stack["dropIfgram"].shape != (len(pairs),) or stack["dropIfgram"].dtype.kind != "b" or not stack["dropIfgram"][:].all():
                raise ProcessingError("EXPORT_SCHEMA", "New bundles must keep all pairs using boolean dropIfgram=True")
            if stack["bperp"].shape != (len(pairs),) or not np.isfinite(stack["bperp"][:]).all():
                raise ProcessingError("EXPORT_SCHEMA", "bperp must contain one finite actual baseline per pair")
            if "bperpSpatial" in stack and stack["bperpSpatial"].shape != shape:
                raise ProcessingError("EXPORT_SCHEMA", "Spatial baseline cube has the wrong shape")
            if any(geom[name].shape != shape[1:] for name in _GEOMETRY_FIELDS):
                raise ProcessingError("EXPORT_SCHEMA", "Geometry shape does not match stack")
            try:
                wavelength = float(stack.attrs["WAVELENGTH"])
                same_wavelength = float(geom.attrs["WAVELENGTH"]) == wavelength
                dimensions_match = all(int(file.attrs["LENGTH"]) == shape[1] and int(file.attrs["WIDTH"]) == shape[2]
                                       for file in (stack, geom))
            except (KeyError, TypeError, ValueError) as exc:
                raise ProcessingError("EXPORT_SCHEMA", "Invalid dimension/wavelength metadata") from exc
            if not math.isfinite(wavelength) or wavelength <= 0 or not same_wavelength or not dimensions_match:
                raise ProcessingError("EXPORT_SCHEMA", "Wavelength/dimension metadata disagree")
            valid_counts = np.zeros(shape[0], dtype=np.int64)
            baseline_sums = np.zeros(shape[0], dtype=np.float64)
            for pair_index in range(shape[0]):
                check_cancelled(cancelled)
                for start in range(0, shape[1], 256):
                    check_cancelled(cancelled)
                    rows = slice(start, min(start + 256, shape[1]))
                    component = stack["connectComponent"][pair_index, rows, :]
                    valid = component > 0
                    phase = stack["unwrapPhase"][pair_index, rows, :]
                    coh = stack["coherence"][pair_index, rows, :]
                    if np.any(component < 0) or np.any(valid != np.isfinite(phase)) or np.any(valid != np.isfinite(coh)):
                        raise ProcessingError("EXPORT_MASK", "Finite phase/coherence and positive components must have identical masks")
                    if np.any(~valid & (~np.isnan(phase) | ~np.isnan(coh))):
                        raise ProcessingError("EXPORT_MASK", "Invalid observations must be NaN")
                    if np.any((coh[valid] < 0) | (coh[valid] > 1)):
                        raise ProcessingError("EXPORT_COHERENCE", "Stored coherence is outside [0,1]")
                    geometry = {name: geom[name][rows, :] for name in _GEOMETRY_FIELDS}
                    _geometry(geometry, (rows.stop - rows.start, shape[2]), valid[None, ...])
                    valid_counts[pair_index] += int(np.count_nonzero(valid))
                    if "bperpSpatial" in stack:
                        baseline = stack["bperpSpatial"][pair_index, rows, :]
                        if np.any(valid != np.isfinite(baseline)):
                            raise ProcessingError("EXPORT_BASELINE", "Spatial baseline validity differs from phase")
                        baseline_sums[pair_index] += float(np.sum(baseline[valid], dtype=np.float64))
            if np.any(valid_counts == 0) or valid_counts.tolist() != manifest.get("valid_pixels_per_pair"):
                raise ProcessingError("EXPORT_EMPTY_PAIR", "Pair masks disagree with manifest or are empty")
            if "bperpSpatial" in stack and not np.allclose(baseline_sums / valid_counts, stack["bperp"][:], rtol=1e-6, atol=1e-6):
                raise ProcessingError("EXPORT_BASELINE", "Standard baselines do not equal valid spatial means")
    except OSError as exc:
        raise ProcessingError("EXPORT_HDF5", "Cannot read the exported HDF5 files") from exc
    check_cancelled(cancelled)
    for key, expected_identity in verified_files.items():
        try:
            current = resolved[key].stat()
            if (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns, current.st_ctime_ns) != expected_identity:
                raise ProcessingError("EXPORT_INTEGRITY", f"{key} changed while its geometry/time contract was inspected")
        except OSError as exc:
            raise ProcessingError("EXPORT_INTEGRITY", f"{key} disappeared while it was inspected") from exc
    return {"schema_valid": True, "scientific_validation": "not_established_by_schema_check",
            "dates": list(dates), "pairs": [list(pair) for pair in pairs], "shape": list(shape),
            "valid_pixels_per_pair": valid_counts.tolist(), "phase_sign_multiplier": 1,
            "missing_workflow_metadata": manifest.get("missing_workflow_metadata", [])}


def write_isce_raster(path, array, dtype=None) -> dict[str, Path]:
    """Write a new single-band little-endian raw raster plus ISCE XML/GDAL VRT.

    This is an interoperable raster format, not a serialized ISCE2 product.
    Dtypes: float32, float64, complex64, complex128, int16, uint8, uint32.
    Files are staged in the same directory; the final .complete.json marker
    is written last. Readers must require it to avoid partial bundle reads.
    Existing target files are never intentionally overwritten.
    """
    target = Path(path).resolve()
    data = np.asarray(array)
    if data.ndim != 2 or 0 in data.shape:
        raise ProcessingError("RASTER_EXPORT_SHAPE", "Expected a nonempty 2-D array")
    supported = {"float32": ("FLOAT", "Float32"), "float64": ("DOUBLE", "Float64"),
                 "complex64": ("CFLOAT", "CFloat32"), "complex128": ("CDOUBLE", "CFloat64"),
                 "int16": ("SHORT", "Int16"), "uint8": ("BYTE", "Byte"), "uint32": ("UINT", "UInt32")}
    try:
        chosen = np.dtype(data.dtype if dtype is None else dtype).newbyteorder("<")
    except TypeError as exc:
        raise ProcessingError("RASTER_EXPORT_DTYPE", "Unsupported raster dtype") from exc
    if chosen.name not in supported or not np.can_cast(data.dtype, chosen, casting="same_kind"):
        raise ProcessingError("RASTER_EXPORT_DTYPE", "Unsupported or unsafe raster dtype conversion")
    # Reject integer truncation/overflow rather than wrapping category labels.
    if chosen.kind in "iu" and (data.dtype.kind not in "iu" or
                               np.any(data < np.iinfo(chosen).min) or np.any(data > np.iinfo(chosen).max)):
        raise ProcessingError("RASTER_EXPORT_DTYPE", "Integer raster values do not fit target type")
    if chosen.kind in "fc":
        limit = np.finfo(np.float32 if chosen.itemsize in (4, 8) and chosen.name != "float64" else np.float64).max
        parts = (data.real, data.imag) if np.iscomplexobj(data) else (data,)
        if any(np.any(np.isfinite(part) & (np.abs(part) > limit)) for part in parts):
            raise ProcessingError("RASTER_EXPORT_DTYPE", "Finite raster values exceed target floating range")
    files = {"raster": target, "xml": Path(str(target) + ".xml"),
             "vrt": Path(str(target) + ".vrt"), "manifest": Path(str(target) + ".complete.json")}
    if any(item.exists() for item in files.values()):
        raise ProcessingError("EXPORT_EXISTS", "A raster bundle target already exists")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.partial-", dir=target.parent))
    published = []
    try:
        raster = staging / target.name
        data.astype(chosen).tofile(raster)
        isce_type, gdal_type = supported[chosen.name]
        root = ET.Element("imageFile")
        for name, value in (("FILE_NAME", target.name), ("WIDTH", data.shape[1]), ("LENGTH", data.shape[0]),
                            ("NUMBER_BANDS", 1), ("DATA_TYPE", isce_type), ("SCHEME", "BSQ"), ("BYTE_ORDER", "l")):
            item = ET.SubElement(root, "property", name=name)
            ET.SubElement(item, "value").text = str(value)
        for name, size in (("coordinate1", data.shape[1]), ("coordinate2", data.shape[0])):
            component = ET.SubElement(root, "component", name=name)
            for key, value in (("size", size), ("startingValue", 0), ("delta", 1)):
                prop = ET.SubElement(component, "property", name=key)
                ET.SubElement(prop, "value").text = str(value)
        ET.indent(root)
        ET.ElementTree(root).write(staging / files["xml"].name, encoding="utf-8", xml_declaration=True)
        vrt = ET.Element("VRTDataset", rasterXSize=str(data.shape[1]), rasterYSize=str(data.shape[0]))
        band = ET.SubElement(vrt, "VRTRasterBand", dataType=gdal_type, band="1", subClass="VRTRawRasterBand")
        ET.SubElement(band, "SourceFilename", relativeToVRT="1").text = target.name
        ET.SubElement(band, "ImageOffset").text = "0"
        ET.SubElement(band, "PixelOffset").text = str(chosen.itemsize)
        ET.SubElement(band, "LineOffset").text = str(chosen.itemsize * data.shape[1])
        ET.SubElement(band, "ByteOrder").text = "LSB"
        ET.indent(vrt)
        ET.ElementTree(vrt).write(staging / files["vrt"].name, encoding="utf-8", xml_declaration=True)
        manifest = {"status": "complete", "shape": list(data.shape), "dtype": chosen.str,
                    "files": {name: {"name": final.name, "sha256": _sha256(staging / final.name)}
                              for name, final in files.items() if name != "manifest"}}
        (staging / files["manifest"].name).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        for final in files.values():
            if final.exists():
                raise ProcessingError("EXPORT_EXISTS", "A raster target appeared while exporting")
            # Hard linking is atomic and fails if another writer created final.
            os.link(staging / final.name, final)
            published.append(final)
        return files
    except BaseException:
        for final in published:
            final.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
