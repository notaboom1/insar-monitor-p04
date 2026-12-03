"""Versioned HDF5/NPZ contracts and atomic, machine-readable exports."""
from __future__ import annotations

from dataclasses import dataclass, field
from contextlib import contextmanager
import csv
import json
import os
from pathlib import Path
import re
import tempfile

import numpy as np

from .model import Stack, SCHEMA_VERSION, InputError, CANONICAL_PHASE, parse_dates

RESULT_SCHEMA = "psinsar.result/1"
_ARRAYS = ("phase_rad", "xy_m", "dates", "topo_phase_per_m", "amplitude",
           "amplitude_dispersion", "lonlat_deg", "point_ids")


def json_safe(value):
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, np.ndarray):
        return json_safe(value.tolist())
    if isinstance(value, np.generic):
        return json_safe(value.item())
    if isinstance(value, float) and not np.isfinite(value):
        return None
    if isinstance(value, Path):
        return str(value)
    return value


@contextmanager
def atomic_target(destination):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent)
    os.close(fd)
    try:
        yield Path(tmp)
        # Flush Python/library handles before the rename; Windows forbids
        # replacing open files. All callers close their handles in this scope.
        # Writable access also supports the Windows FlushFileBuffers/_commit
        # path used by os.fsync; read-only handles are not portable here.
        with open(tmp, "r+b") as handle:
            os.fsync(handle.fileno())
        os.replace(tmp, destination)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def write_json(path, value):
    with atomic_target(path) as tmp:
        tmp.write_text(json.dumps(json_safe(value), ensure_ascii=False, indent=2,
                                  sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def _stack_attributes(stack):
    return {"schema": SCHEMA_VERSION, "wavelength_m": float(stack.wavelength_m),
            "reference_epoch": int(stack.reference_epoch), "phase_convention": stack.phase_convention,
            "metadata": stack.metadata}


def write_stack(path, stack: Stack):
    """Write a single-file .h5 or .npz stack; no pickled objects are used."""
    if not isinstance(stack, Stack):
        raise InputError("write_stack expects a Stack")
    stack.validate()
    path = Path(path)
    attrs = _stack_attributes(stack)
    arrays = {name: getattr(stack, name) for name in _ARRAYS if getattr(stack, name) is not None}
    arrays["dates"] = stack.dates.astype("S10")
    with atomic_target(path) as tmp:
        if path.suffix.lower() in (".h5", ".hdf5"):
            import h5py
            with h5py.File(tmp, "w") as handle:
                handle.attrs["manifest_json"] = json.dumps(attrs, allow_nan=False)
                for name, array in arrays.items():
                    handle.create_dataset(name, data=array, compression="gzip", shuffle=True)
        elif path.suffix.lower() == ".npz":
            with tmp.open("wb") as handle:
                np.savez_compressed(handle, manifest_json=json.dumps(attrs, allow_nan=False), **arrays)
        else:
            raise InputError("Stack output must end in .h5, .hdf5 or .npz")
    return path


def _make_stack(attrs, arrays):
    if not isinstance(attrs, dict):
        raise InputError("Stack manifest must be a JSON object")
    if attrs.get("schema") != SCHEMA_VERSION:
        raise InputError(f"Unsupported input schema {attrs.get('schema')!r}")
    missing_attrs = [key for key in ("wavelength_m", "reference_epoch", "phase_convention") if key not in attrs]
    if missing_attrs:
        raise InputError(f"Missing required stack attributes: {', '.join(missing_attrs)}")
    required = ("phase_rad", "xy_m", "dates", "topo_phase_per_m")
    missing = [key for key in required if key not in arrays]
    if missing:
        raise InputError(f"Missing required stack datasets: {', '.join(missing)}")
    return Stack(**arrays, wavelength_m=attrs["wavelength_m"],
                 reference_epoch=attrs["reference_epoch"], phase_convention=attrs["phase_convention"],
                 metadata=attrs.get("metadata", {}))


def _close_mapped_arrays(arrays):
    """Release mmap handles even when a traceback still owns array views."""
    closed = set()
    for value in arrays.values():
        while isinstance(value, np.ndarray):
            if isinstance(value, np.memmap):
                handle = value._mmap
                if id(handle) not in closed:
                    handle.close()
                    closed.add(id(handle))
                break
            value = value.base


def read_stack(path, *, mmap_directory=None, max_memory_mb=4096, progress=None, cancel=None) -> Stack:
    """Read canonical HDF5/NPZ or a memory-mapped .npy directory manifest.

    Directory layout: stack.json contains the same attributes as a single-file
    stack and arrays is a mapping of canonical names to relative .npy paths.
    This supports reading large inputs without first decompressing a ZIP.
    Algorithms allocate candidate arrays; this is not a fully out-of-core
    million-point solver. Use run_tiled with mmap_directory for bounded tile
    computation; the aggregate output still requires memory proportional to
    selected points and epochs.
    """
    if mmap_directory is not None:
        from .stack_cache import materialize_stack
        return materialize_stack(path, mmap_directory, progress=progress, cancel=cancel)
    if (isinstance(max_memory_mb, bool) or not isinstance(max_memory_mb, (int, float))
            or not np.isfinite(max_memory_mb) or max_memory_mb <= 0):
        raise InputError("max_memory_mb must be finite and positive")
    path = Path(path)
    if path.is_dir():
        path = path / "stack.json"
    if path.suffix.lower() in (".h5", ".hdf5"):
        import h5py
        with h5py.File(path, "r") as handle:
            if "manifest_json" not in handle.attrs:
                raise InputError("Not a canonical PS stack: manifest_json is missing")
            attrs = json.loads(handle.attrs["manifest_json"])
            size = sum(handle[key].size * handle[key].dtype.itemsize for key in _ARRAYS if key in handle)
            if size > max_memory_mb * 1024**2:
                raise InputError("Input exceeds the reading memory budget; provide mmap_directory for disk-backed input")
            arrays = {key: handle[key][...] for key in _ARRAYS if key in handle}
    elif path.suffix.lower() == ".npz":
        import zipfile
        with zipfile.ZipFile(path) as archive:
            size = sum(item.file_size for item in archive.infolist() if item.filename in {key + '.npy' for key in _ARRAYS})
        if size > max_memory_mb * 1024**2:
            raise InputError("Input exceeds the reading memory budget; provide mmap_directory for disk-backed input")
        with np.load(path, allow_pickle=False) as handle:
            if "manifest_json" not in handle:
                raise InputError("Not a canonical PS stack: manifest_json is missing")
            attrs = json.loads(str(handle["manifest_json"]))
            arrays = {key: handle[key] for key in _ARRAYS if key in handle}
    elif path.suffix.lower() == ".json":
        attrs = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(attrs, dict):
            raise InputError("Stack manifest must be a JSON object")
        array_paths = attrs.pop("arrays", {})
        if not isinstance(array_paths, dict):
            raise InputError("Stack manifest arrays must be an object of relative .npy paths")
        arrays = {}
        try:
            for key in _ARRAYS:
                if key in array_paths:
                    if (not isinstance(array_paths[key], str) or Path(array_paths[key]).is_absolute()
                            or Path(array_paths[key]).suffix.lower() != ".npy"):
                        raise InputError("Stack manifest arrays must use relative .npy paths")
                    item = (path.parent / array_paths[key]).resolve()
                    if not item.is_relative_to(path.parent.resolve()):
                        raise InputError("Stack manifest arrays must remain within its directory")
                    arrays[key] = np.load(item, mmap_mode="r", allow_pickle=False)
            return _make_stack(attrs, arrays)
        except BaseException:
            _close_mapped_arrays(arrays)
            raise
    else:
        raise InputError("Supported stack inputs: .h5, .hdf5, .npz, or stack.json")
    return _make_stack(attrs, arrays)


@dataclass
class Result:
    arrays: dict[str, np.ndarray]
    metadata: dict
    artifacts: dict[str, str] = field(default_factory=dict)

    @property
    def displacement_mm(self):
        return self.arrays["displacement_mm"]

    @property
    def velocity_mm_year(self):
        return self.arrays["velocity_mm_year"]

    @property
    def point_ids(self):
        return self.arrays["point_ids"]


def validate_result_metadata(metadata, *, epoch_count, dates=None):
    """Validate the semantic metadata shared by in-memory and streamed results.

    ``dates`` is optional so large HDF5 results can validate the manifest before
    materializing any time-series arrays. A caller that has read the small date
    axis should pass it to bind the declared reference date to that axis.
    """
    if not isinstance(metadata, dict):
        raise InputError("Result metadata must be an object")
    if (isinstance(epoch_count, (bool, np.bool_)) or not isinstance(epoch_count, (int, np.integer))
            or epoch_count < 2):
        raise InputError("Result epoch_count must be an integer of at least two")
    for key, value in (("phase_convention", CANONICAL_PHASE), ("los_positive", "towards_satellite"),
                       ("displacement_units", "mm"), ("velocity_units", "mm/year"),
                       ("coordinates_units", "m")):
        if metadata.get(key) != value:
            raise InputError(f"Result metadata {key} must explicitly equal {value!r}")
    year_days = metadata.get("year_days")
    if (isinstance(year_days, (bool, np.bool_)) or not isinstance(year_days, (int, float, np.integer, np.floating))
            or not np.isfinite(year_days) or float(year_days) != 365.25):
        raise InputError("Result metadata year_days must explicitly equal 365.25")
    epoch = metadata.get("reference_epoch")
    if (isinstance(epoch, (bool, np.bool_)) or not isinstance(epoch, (int, np.integer))
            or not 0 <= epoch < epoch_count):
        raise InputError("Result reference_epoch is missing or invalid")
    wavelength = metadata.get("wavelength_m")
    if (isinstance(wavelength, (bool, np.bool_))
            or not isinstance(wavelength, (int, float, np.integer, np.floating))
            or not np.isfinite(wavelength) or not 0 < wavelength < 10):
        raise InputError("Result wavelength_m must be finite and positive")
    reference_date = metadata.get("reference_date")
    if not isinstance(reference_date, str) or not reference_date:
        raise InputError("Result reference_date must explicitly identify the reference epoch")
    if dates is not None:
        date_axis = parse_dates(dates)
        if date_axis.shape != (epoch_count,) or str(date_axis[epoch]) != reference_date:
            raise InputError("Result reference_date disagrees with reference_epoch")
    references = metadata.get("reference_point_ids")
    if (not isinstance(references, dict) or not references
            or any(not isinstance(key, str) or not key.isascii() or not key.isdigit()
                   or str(int(key)) != key for key in references)
            or any(not isinstance(value, str) or re.fullmatch(r"-?(0|[1-9][0-9]*)", value) is None
                   or not -(2**63) <= int(value) < 2**63 for value in references.values())):
        raise InputError("Result reference_point_ids metadata must map component labels to exact signed int64 IDs")
    for key in ("input_sha256", "engine_sha256"):
        digest = metadata.get(key)
        if digest is not None and (not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None):
            raise InputError(f"Result metadata {key} must be a SHA-256 digest when present")
    provenance = metadata.get("input_provenance")
    if provenance is not None and not isinstance(provenance, dict):
        raise InputError("Result input_provenance must be an object when present")
    if isinstance(provenance, dict):
        parent = provenance.get("tiled_parent_input_sha256")
        if parent is not None and (not isinstance(parent, str) or re.fullmatch(r"[0-9a-f]{64}", parent) is None):
            raise InputError("Result tiled parent provenance must be a SHA-256 digest")
    for key in ("coordinate_frame", "coordinate_reference", "grid_id", "geometry_id"):
        value = metadata.get(key)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise InputError(f"Result metadata {key} must be a nonempty string when present")
    return metadata


def validate_result(result: Result):
    """Validate the exported numerical product, including its spatial datum.

    Result is also a lightweight container for reference comparisons, which
    may intentionally contain fewer fields. This complete-product contract is
    enforced at the HDF5/CSV/GeoJSON boundary, not in its constructor.
    """
    if not isinstance(result, Result) or not isinstance(result.arrays, dict) or not isinstance(result.metadata, dict):
        raise InputError("Expected a Result with array and metadata dictionaries")
    a, m = result.arrays, result.metadata
    required = ("point_ids", "dates", "xy_m", "displacement_mm", "velocity_mm_year",
                "component_labels", "reference_point_ids", "fit_ok")
    missing = [key for key in required if key not in a]
    if missing:
        raise InputError("Incomplete result: missing " + ", ".join(missing))
    for key, value in a.items():
        if not isinstance(key, str) or not key or "/" in key or "\\" in key or key == "manifest_json":
            raise InputError("Result array names must be simple dataset names")
        value = np.asarray(value)
        if value.ndim == 0 or value.dtype.kind not in "fiubMSU":
            raise InputError(f"Result array {key} must be a non-scalar numeric, boolean or date array")
    ids = np.asarray(a["point_ids"])
    n = len(ids)
    if (ids.ndim != 1 or n == 0 or ids.dtype.kind not in "iu"
            or (ids.dtype.kind == "u" and np.any(ids > np.iinfo(np.int64).max))
            or len(np.unique(ids)) != n):
        raise InputError("Result point_ids must be unique signed-64-bit-compatible integers")
    dates = parse_dates(a["dates"])
    t = len(dates)
    if t < 2 or dates.ndim != 1 or np.any(np.diff(dates).astype(int) <= 0):
        raise InputError("Result dates must be unique, sorted calendar days")
    validate_result_metadata(m, epoch_count=t, dates=dates)
    for key, shape in (("xy_m", (n, 2)), ("displacement_mm", (n, t)),
                       ("velocity_mm_year", (n,)), ("component_labels", (n,)),
                       ("reference_point_ids", (n,)), ("fit_ok", (n,))):
        if np.asarray(a[key]).shape != shape:
            raise InputError(f"Result {key} must have shape {shape}")
    for key in ("xy_m", "displacement_mm", "velocity_mm_year"):
        value = np.asarray(a[key])
        if value.dtype.kind not in "fiu" or np.any(np.isinf(value)):
            raise InputError(f"Result {key} must contain real values, with NaN for missing data")
    if not np.all(np.isfinite(a["xy_m"])) or len(np.unique(a["xy_m"], axis=0)) != n:
        raise InputError("Result xy_m must be finite unique metric positions")
    labels, refs = np.asarray(a["component_labels"]), np.asarray(a["reference_point_ids"])
    if labels.dtype.kind not in "iu" or np.any(labels < 0) or refs.dtype.kind not in "iu":
        raise InputError("Result components and reference IDs must be integer arrays")
    if refs.dtype.kind == "u" and np.any(refs > np.iinfo(np.int64).max):
        raise InputError("Result reference_point_ids must fit signed 64-bit integers")
    fit_ok = np.asarray(a["fit_ok"])
    if fit_ok.dtype.kind != "b" or np.any(fit_ok & ~np.isfinite(a["velocity_mm_year"])):
        raise InputError("Result fit_ok must be boolean and successful velocities must be finite")
    epoch = int(m["reference_epoch"])
    if np.any(np.abs(np.asarray(a["displacement_mm"])[:, epoch]) > 1e-6):
        raise InputError("Result displacement must be zero or missing at the reference epoch")
    for label in np.unique(labels):
        members = labels == label
        references = np.unique(refs[members])
        if len(references) != 1 or not np.any(ids[members] == references[0]):
            raise InputError("Every result component must use one reference ID belonging to that component")
        row = int(np.flatnonzero(ids == references[0])[0])
        if np.any(np.abs(np.asarray(a["displacement_mm"])[row]) > 1e-6):
            raise InputError("Reference-point displacement must be zero or missing at every epoch")
        if np.abs(np.asarray(a["velocity_mm_year"])[row]) > 1e-6:
            raise InputError("Reference-point velocity must be zero or missing")
        declared_references = m.get("reference_point_ids")
        if declared_references is not None:
            if (not isinstance(declared_references, dict) or str(label) not in declared_references
                    or str(declared_references[str(label)]) != str(int(references[0]))):
                raise InputError("Result reference metadata disagrees with the component datum arrays")
    if "reference_point_ids" in m and set(m["reference_point_ids"]) != {str(label) for label in np.unique(labels)}:
        raise InputError("Result reference metadata must describe exactly the output components")
    if "lonlat_deg" in a:
        coordinates = np.asarray(a["lonlat_deg"])
        if (coordinates.shape != (n, 2) or coordinates.dtype.kind not in "fiu"
                or not np.all(np.isfinite(coordinates)) or np.any(np.abs(coordinates[:, 0]) > 180)
                or np.any(np.abs(coordinates[:, 1]) > 90)):
            raise InputError("Result lonlat_deg must contain finite WGS84 longitude and latitude")
    for key in ("velocity_std_mm_year", "dem_error_m", "dem_error_std_m", "residual_rms_rad",
                "temporal_coherence", "amplitude_dispersion", "selection_coherence", "valid_observations"):
        if key in a and (np.asarray(a[key]).shape != (n,) or np.asarray(a[key]).dtype.kind not in "fiu"
                         or np.any(np.isinf(a[key]))):
            raise InputError(f"Result {key} must be a real point vector with NaN for missing data")
    for key in ("wrapped_phase_rad", "unwrapped_phase_rad", "topo_phase_per_m", "dem_phase_rad",
                "aps_phase_rad", "orbital_ramp_phase_rad", "fit_weights"):
        if key in a and (np.asarray(a[key]).shape != (n, t) or np.asarray(a[key]).dtype.kind not in "fiu"
                         or np.any(np.isinf(a[key]))):
            raise InputError(f"Result {key} must be a real (points, epochs) array without infinities")
    return result


def write_result(path, result: Result):
    import h5py
    validate_result(result)
    attrs = {**result.metadata, "schema": RESULT_SCHEMA}
    with atomic_target(path) as tmp:
        with h5py.File(tmp, "w") as handle:
            handle.attrs["manifest_json"] = json.dumps(json_safe(attrs), ensure_ascii=False, allow_nan=False)
            for key, array in result.arrays.items():
                array = np.asarray(array)
                if key == "dates":
                    array = parse_dates(array).astype("S10")
                elif array.dtype.kind == "M":
                    array = array.astype("S10")
                if array.dtype.kind == "U":
                    array = array.astype("S")
                handle.create_dataset(key, data=array, compression="gzip", shuffle=True)
    return Path(path)


def read_result(path, *, max_memory_mb=8192) -> Result:
    import h5py
    if (isinstance(max_memory_mb, bool) or not isinstance(max_memory_mb, (int, float))
            or not np.isfinite(max_memory_mb) or max_memory_mb <= 0):
        raise InputError("max_memory_mb must be finite and positive")
    with h5py.File(path, "r") as handle:
        if "manifest_json" not in handle.attrs:
            raise InputError("Not a canonical PS result: manifest_json is missing")
        attrs = json.loads(handle.attrs["manifest_json"])
        if not isinstance(attrs, dict) or attrs.get("schema") != RESULT_SCHEMA:
            raise InputError("Unsupported result schema")
        if any(not isinstance(handle[key], h5py.Dataset) for key in handle):
            raise InputError("Result files must contain only top-level datasets")
        if sum(handle[key].size * handle[key].dtype.itemsize for key in handle) > max_memory_mb * 1024**2:
            raise InputError("Result exceeds the configured reading memory budget")
        arrays = {key: handle[key][...] for key in handle}
    if "dates" in arrays:
        arrays["dates"] = parse_dates(arrays["dates"])
    return validate_result(Result(arrays=arrays, metadata=attrs,
                                  artifacts={"result_h5": str(Path(path).resolve())}))


def export_csv(path, result: Result):
    validate_result(result)
    keys = [key for key in ("point_ids", "component_labels", "reference_point_ids", "velocity_mm_year",
            "velocity_std_mm_year", "dem_error_m", "dem_error_std_m", "amplitude_dispersion",
            "selection_coherence", "temporal_coherence", "residual_rms_rad", "valid_observations",
            "fit_ok") if key in result.arrays]
    with atomic_target(path) as tmp:
        with tmp.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(keys + ["x_m", "y_m"] + (["longitude_deg", "latitude_deg"] if "lonlat_deg" in result.arrays else []))
            for p in range(len(result.point_ids)):
                row = [result.arrays[key][p] for key in keys]
                row.extend(result.arrays["xy_m"][p])
                if "lonlat_deg" in result.arrays:
                    row.extend(result.arrays["lonlat_deg"][p])
                writer.writerow(["" if isinstance(v, (float, np.floating)) and not np.isfinite(v) else v for v in row])


def export_geojson(path, result: Result):
    validate_result(result)
    if "lonlat_deg" not in result.arrays:
        raise InputError("WGS84 lonlat_deg is required for GeoJSON; xy metres cannot be relabelled as degrees")
    # Stream features so a large point product does not create a second huge
    # in-memory Python object tree. Time series remain in the HDF5 result.
    with atomic_target(path) as tmp:
        with tmp.open("w", encoding="utf-8") as handle:
            handle.write('{"type":"FeatureCollection","metadata":')
            handle.write(json.dumps(json_safe({"los_positive": "towards_satellite",
                "scientific_status": result.metadata["scientific_status"],
                "velocity_units": "mm/year", "reference": "per_component"}), allow_nan=False))
            handle.write(',"features":[')
            for p, point_id in enumerate(result.point_ids):
                properties = {key: result.arrays[key][p] for key in ("velocity_mm_year", "velocity_std_mm_year",
                    "dem_error_m", "temporal_coherence", "component_labels", "reference_point_ids", "fit_ok")
                    if key in result.arrays}
                # Browsers/JSON consumers commonly store numbers as binary64.
                # Decimal strings preserve the entire signed int64 ID domain.
                properties["reference_point_ids"] = str(int(result.arrays["reference_point_ids"][p]))
                feature = {"type": "Feature", "id": str(int(point_id)), "geometry": {
                    "type": "Point", "coordinates": result.arrays["lonlat_deg"][p].tolist()},
                    "properties": properties}
                if p:
                    handle.write(",")
                handle.write(json.dumps(json_safe(feature), allow_nan=False, separators=(",", ":")))
            handle.write("]}\n")


def export_result(directory, result: Result):
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    h5 = root / "result.h5"
    write_result(h5, result)
    export_csv(root / "points.csv", result)
    if "lonlat_deg" in result.arrays:
        export_geojson(root / "points.geojson", result)
        result.artifacts["geojson"] = str((root / "points.geojson").resolve())
    write_json(root / "quality.json", result.metadata)
    result.artifacts.update(result_h5=str(h5.resolve()), csv=str((root / "points.csv").resolve()),
                            quality_json=str((root / "quality.json").resolve()))
    return result.artifacts
