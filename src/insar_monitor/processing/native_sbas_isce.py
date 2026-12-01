"""Stream prepared ISCE interferograms into native HDF5 without ISCE or MintPy.

This reader consumes existing unwrapped rasters and explicit XML layout. It does
not process SLC, unwrap phase, verify phase ambiguity or estimate atmosphere.
The caller must explicitly identify the supported interferometric convention.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import re
import time

import numpy as np
from defusedxml import ElementTree

from ..artifact_helpers import new_json, protect_output
from .native_sbas_io import (NativeStackWriter, DEFAULT_MAX_AXIS, DEFAULT_MAX_INDEX,
    DEFAULT_MAX_INPUT_BYTES, DEFAULT_MAX_OUTPUT_BYTES, DEFAULT_MAX_HEADER_BYTES,
    DEFAULT_MAX_TILE_BYTES, validate_header_limits, validate_shape_limits)


PHASE_CONVENTION = "isce-reference-times-conjugate-secondary"
MAX_XML_BYTES = 128 * 1024


class ISCEImportError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def _fail(code, message):
    raise ISCEImportError(code, message)


def _stamp(path: Path) -> tuple[int, int, int, int, int]:
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _require_contained(path: Path, root: Path) -> None:
    """Bind every selected input to the declared tree, including link ancestors."""
    try:
        contained = path.resolve(strict=True).is_relative_to(root.resolve(strict=True))
    except (OSError, RuntimeError) as exc:
        raise ISCEImportError("INPUT_PATH_INVALID", "selected input path cannot be resolved") from exc
    if not contained:
        _fail("INPUT_PATH_ESCAPE", "selected input resolves outside the declared source tree")


def _positive_int(text: str, name: str, maximum=DEFAULT_MAX_INDEX) -> int:
    if not isinstance(text, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", text.strip()):
        _fail("XML_LAYOUT", f"{name} must be an explicit positive integer")
    value = int(text)
    if value > maximum:
        _fail("XML_LAYOUT", f"{name} exceeds the supported axis limit")
    return value


def _properties(node) -> dict[str, str]:
    values = {}
    for prop in node.findall("property"):
        name = prop.attrib.get("name", "").casefold()
        children = prop.findall("value")
        if not name or name in values or len(children) != 1 or children[0].text is None:
            _fail("XML_LAYOUT", "missing or duplicate scalar XML property")
        values[name] = children[0].text.strip()
    return values


@dataclass(frozen=True)
class RasterLayout:
    path: Path
    xml_path: Path
    width: int
    height: int
    bands: int
    scheme: str
    dtype: str
    role: str
    grid: tuple[float, float, float, float]
    data_stamp: tuple[int, int, int, int, int]
    xml_stamp: tuple[int, int, int, int, int]
    xml_sha256: str


def inspect_isce_raster(path: Path | str, *, role: str, max_axis=DEFAULT_MAX_AXIS,
                        max_raster_bytes=DEFAULT_MAX_INPUT_BYTES) -> RasterLayout:
    """Validate real XML dimensions, interleave, endian, grid and byte count.

    Archival XML file_name paths are never followed or executed. Their basename
    must agree with the explicitly selected local raster.
    """
    path = Path(path)
    xml_path = path.with_name(path.name + ".xml")
    if role not in ("phase", "coherence", "components"):
        _fail("RASTER_ROLE", "role must be phase, coherence or components")
    try:
        if not path.is_file() or not xml_path.is_file() or path.is_symlink() or xml_path.is_symlink():
            _fail("RASTER_MISSING", "raster and XML must be regular local files")
        before = _stamp(xml_path)
        if before[2] > MAX_XML_BYTES:
            _fail("XML_LIMIT", "XML sidecar exceeds the bounded size")
        payload = xml_path.read_bytes()
        if before != _stamp(xml_path):
            _fail("INPUT_CHANGED", "XML changed during inspection")
        root = ElementTree.fromstring(payload)
        if root.tag != "image_name":
            _fail("XML_LAYOUT", "expected an ISCE image_name XML document")
        props = _properties(root)
        required = {"width", "length", "number_bands", "scheme", "data_type", "byte_order", "file_name"}
        if not required.issubset(props):
            _fail("XML_LAYOUT", "XML lacks an explicit raster layout property")
        if props["file_name"].replace("\\", "/").rsplit("/", 1)[-1] != path.name:
            _fail("XML_FILE_IDENTITY", "XML basename does not identify the selected raster")
        width = _positive_int(props["width"], "width", max_axis)
        height = _positive_int(props["length"], "length", max_axis)
        bands = _positive_int(props["number_bands"], "number_bands")
        scheme = props["scheme"].upper()
        datatype = props["data_type"].upper()
        if scheme not in ("BIL", "BIP", "BSQ") or props["byte_order"].casefold() not in ("l", "b"):
            _fail("XML_LAYOUT", "unsupported interleave or missing explicit byte order")
        if role == "components":
            if datatype != "BYTE" or bands != 1:
                _fail("XML_LAYOUT", "connected components require one unsigned BYTE band")
            base = "u1"
        else:
            if datatype not in ("FLOAT", "DOUBLE") or bands not in ((2,) if role == "phase" else (1, 2)):
                _fail("XML_LAYOUT", "phase requires two floating bands; coherence one or two")
            base = "f4" if datatype == "FLOAT" else "f8"
        if any(props.get(name, "0") != "0" for name in ("header_offset", "byte_offset")):
            _fail("XML_LAYOUT", "nonzero raster header offsets are not supported")
        dtype = ("<" if props["byte_order"].casefold() == "l" else ">") + base
        validate_shape_limits((height, width, bands), max_logical_bytes=max_raster_bytes,
                              bytes_per_value=np.dtype(dtype).itemsize, max_axis=max_axis)
        coordinates = {}
        for node in root.findall("component"):
            name = node.attrib.get("name", "").casefold()
            if name in ("coordinate1", "coordinate2"):
                if name in coordinates:
                    _fail("XML_LAYOUT", "duplicate raster coordinate component")
                coordinates[name] = _properties(node)
        grid = []
        for name, size in (("coordinate1", width), ("coordinate2", height)):
            values = coordinates.get(name, {})
            if not {"size", "startingvalue", "delta"}.issubset(values):
                _fail("XML_GRID", "explicit coordinate size, origin and increment are required")
            if _positive_int(values["size"], name + ".size", max_axis) != size:
                _fail("XML_GRID", "coordinate size disagrees with raster dimensions")
            origin, increment = float(values["startingvalue"]), float(values["delta"])
            if not math.isfinite(origin) or not math.isfinite(increment) or increment == 0:
                _fail("XML_GRID", "coordinate origin/increment must be finite and increment nonzero")
            grid.extend((origin, increment))
        data_stamp = _stamp(path)
        if data_stamp[2] != width * height * bands * np.dtype(dtype).itemsize:
            _fail("RASTER_BYTES", "raster byte count disagrees with its XML layout")
        return RasterLayout(path, xml_path, width, height, bands, scheme, dtype, role,
                            tuple(grid), data_stamp, before, hashlib.sha256(payload).hexdigest())
    except (OSError, ValueError, TypeError, OverflowError, ElementTree.ParseError) as exc:
        if isinstance(exc, ISCEImportError):
            raise
        raise ISCEImportError("RASTER_INSPECTION_FAILED", "cannot inspect the selected ISCE raster contract") from exc


def read_isce_crop(layout: RasterLayout, crop: tuple[int, int, int, int], *,
                   max_read_bytes=DEFAULT_MAX_TILE_BYTES, checkpoint=None) -> np.ndarray:
    """Read [y0:y1,x0:x1], choosing phase/coherence band from its verified role."""
    if (not isinstance(crop, (list, tuple)) or len(crop) != 4 or
            any(isinstance(n, bool) or not isinstance(n, int) for n in crop)):
        _fail("CROP_BOUNDS", "crop must contain four integer pixel bounds")
    y0, y1, x0, x1 = crop
    if not 0 <= y0 < y1 <= layout.height or not 0 <= x0 < x1 <= layout.width:
        _fail("CROP_BOUNDS", "crop lies outside the declared raster")
    if type(max_read_bytes) is not int or max_read_bytes < 1:
        _fail("RESOURCE_LIMIT", "max_read_bytes must be a positive integer")
    if (y1-y0) * (x1-x0) * np.dtype(layout.dtype).itemsize > max_read_bytes:
        _fail("CROP_LIMIT", "window exceeds max_read_bytes")
    if checkpoint is not None:
        checkpoint()
    if _stamp(layout.path) != layout.data_stamp or _stamp(layout.xml_path) != layout.xml_stamp:
        _fail("INPUT_CHANGED", "raster or XML changed after inspection")
    shape = {"BIL": (layout.height, layout.bands, layout.width),
             "BIP": (layout.height, layout.width, layout.bands),
             "BSQ": (layout.bands, layout.height, layout.width)}[layout.scheme]
    band = layout.bands - 1 if layout.role in ("phase", "coherence") else 0
    mapping = np.memmap(layout.path, dtype=layout.dtype, mode="r", shape=shape)
    try:
        if layout.scheme == "BIL":
            values = mapping[y0:y1, band, x0:x1]
        elif layout.scheme == "BIP":
            values = mapping[y0:y1, x0:x1, band]
        else:
            values = mapping[band, y0:y1, x0:x1]
        result = np.array(values, copy=True)
    finally:
        mapping._mmap.close()
    if _stamp(layout.path) != layout.data_stamp or _stamp(layout.xml_path) != layout.xml_stamp:
        _fail("INPUT_CHANGED", "raster or XML changed during read")
    if checkpoint is not None:
        checkpoint()
    return result


def _fingerprint(path: Path, root: Path, expected=None, *, checkpoint=None) -> dict:
    _require_contained(path, root)
    before = _stamp(path)
    if expected is not None and before != expected:
        _fail("INPUT_CHANGED", "input changed before fingerprinting")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            if checkpoint is not None:
                checkpoint()
            digest.update(chunk)
    if before != _stamp(path):
        _fail("INPUT_CHANGED", "input changed during fingerprinting")
    return {"path": str(path.relative_to(root)), "bytes": before[2], "sha256": digest.hexdigest()}


def import_isce_stack(source_root, output, crop=None, *, wavelength_m, phase_convention,
                      provenance_path=None, tile_shape=(32, 128),
                      max_input_bytes=DEFAULT_MAX_INPUT_BYTES,
                      max_output_bytes=DEFAULT_MAX_OUTPUT_BYTES,
                      max_header_bytes=DEFAULT_MAX_HEADER_BYTES,
                      max_tile_bytes=DEFAULT_MAX_TILE_BYTES,
                      max_axis=DEFAULT_MAX_AXIS, max_index=DEFAULT_MAX_INDEX,
                      timeout_seconds=3600.0, progress=None, cancel=None) -> dict:
    """Stream a full prepared grid, or an explicit crop, into native HDF5.

    Inputs remain immutable. Resource budgets bound logical/output bytes, input
    bytes, date/layout bookkeeping and live windows. Cancellation and deadlines
    are checked while inspecting, hashing, reading and before atomic publication.
    No SLC processing, unwrapping, fabricated geometry or uncertainty is performed.
    """
    for name, value in (("max_input_bytes", max_input_bytes), ("max_output_bytes", max_output_bytes),
                        ("max_header_bytes", max_header_bytes), ("max_tile_bytes", max_tile_bytes),
                        ("max_axis", max_axis), ("max_index", max_index)):
        if type(value) is not int or value < 1:
            _fail("RESOURCE_LIMIT", f"{name} must be a positive integer")
    if (type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0 or any(callback is not None and not callable(callback)
                                         for callback in (progress, cancel))):
        _fail("RESOURCE_LIMIT", "timeout and progress/cancel callbacks are invalid")
    started = time.monotonic()
    deadline = started + timeout_seconds

    def checkpoint():
        if cancel is not None and cancel():
            _fail("CANCELLED", "prepared ISCE import cancelled")
        if time.monotonic() > deadline:
            _fail("DEADLINE_EXCEEDED", "prepared ISCE import exceeded its deadline")

    def emit(stage, **fields):
        checkpoint()
        if progress is not None:
            progress({"stage": stage, **fields})
        checkpoint()

    source_root = Path(source_root).resolve(strict=True)
    output = Path(output).absolute()
    provenance_path = (Path(provenance_path).absolute() if provenance_path is not None
                       else output.with_suffix(".sources.json"))
    protect_output(output, [source_root], new_file=True)
    protect_output(provenance_path, [source_root, output], new_file=True)
    if output.resolve() in provenance_path.resolve().parents or provenance_path.resolve() in output.resolve().parents:
        _fail("OUTPUT_PATH_OVERLAP", "output and source manifest must be separate files")
    if phase_convention != PHASE_CONVENTION:
        _fail("PHASE_CONVENTION", "an explicit supported ISCE complex-product convention is required")
    if isinstance(wavelength_m, bool) or not isinstance(wavelength_m, (int, float)):
        _fail("WAVELENGTH", "wavelength must be an explicit positive finite number in metres")
    try:
        wavelength = float(wavelength_m)
    except (OverflowError, ValueError):
        _fail("WAVELENGTH", "wavelength is outside the supported numeric range")
    if not math.isfinite(wavelength) or wavelength <= 0:
        _fail("WAVELENGTH", "wavelength must be positive and finite")
    factor = -wavelength / (4 * np.pi)
    if factor == 0 or not math.isfinite(factor):
        _fail("WAVELENGTH", "phase conversion is outside the supported numeric range")
    pairs_root = source_root / "merged" / "interferograms"
    if not pairs_root.is_dir() or pairs_root.is_symlink():
        _fail("ISCE_LAYOUT", "merged/interferograms must be a local directory")
    _require_contained(pairs_root, source_root)
    directories = []
    for path in pairs_root.iterdir():
        checkpoint()
        if path.is_dir():
            directories.append(path)
            # Conservative allocation for 3 layouts, 6 provenance records and indexes.
            if len(directories) * 6144 > max_header_bytes or len(directories) > max_index:
                _fail("HEADER_BYTE_LIMIT", "ISCE layout/provenance bookkeeping exceeds its byte/index budget")
    directories.sort()
    if not directories:
        _fail("PAIR_LIMIT", "prepared stack contains no IFG directories")
    indexed, all_dates = [], set()
    input_bytes = 0
    for number, directory in enumerate(directories, 1):
        checkpoint()
        if directory.is_symlink() or not re.fullmatch(r"[0-9]{8}_[0-9]{8}", directory.name):
            _fail("PAIR_DIRECTORY", "each IFG directory must have a forward YYYYMMDD_YYYYMMDD identity")
        _require_contained(directory, source_root)
        try:
            first, second = (datetime.strptime(value, "%Y%m%d").date().isoformat() for value in directory.name.split("_"))
        except ValueError as exc:
            raise ISCEImportError("PAIR_DATE", "IFG directory contains an invalid calendar date") from exc
        if first >= second:
            _fail("PAIR_ORDER", "ISCE IFG directories must be first-date before second-date")
        layouts = [inspect_isce_raster(directory / name, role=role, max_axis=max_axis,
                                      max_raster_bytes=max_input_bytes) for name, role in
                   (("filt_fine.unw", "phase"), ("filt_fine.cor", "coherence"),
                    ("filt_fine.unw.conncomp", "components"))]
        input_bytes += sum(layout.data_stamp[2] + layout.xml_stamp[2] for layout in layouts)
        if input_bytes > max_input_bytes:
            _fail("INPUT_BYTE_LIMIT", "selected prepared input files exceed max_input_bytes")
        indexed.append((first, second, layouts))
        all_dates.update((first, second))
        emit("INSPECTING", completed_ifgrams=number, total_ifgrams=len(directories))
    validate_header_limits(len(all_dates), len(indexed), max_header_bytes=max_header_bytes, max_index=max_index)
    reference = indexed[0][2][0]
    common_grid = (reference.width, reference.height, reference.grid)
    if any((layout.width, layout.height, layout.grid) != common_grid
           for _, _, layouts in indexed for layout in layouts):
        _fail("RASTER_GRID_MISMATCH", "all phase, coherence and component rasters must share a declared grid")
    full_grid = crop is None
    crop = (0, reference.height, 0, reference.width) if full_grid else crop
    if (not isinstance(crop, (tuple, list)) or len(crop) != 4
            or any(type(v) is not int for v in crop)
            or not 0 <= crop[0] < crop[1] <= reference.height
            or not 0 <= crop[2] < crop[3] <= reference.width):
        _fail("CROP_BOUNDS", "crop must be an in-grid integer window, or None for the full grid")
    crop = tuple(crop)
    dates = tuple(sorted(all_dates))
    date_index = {value: index for index, value in enumerate(dates)}
    pairs = np.asarray([[date_index[a], date_index[b]] for a, b, _ in indexed], dtype=np.int64)
    shape = (len(indexed), crop[1] - crop[0], crop[3] - crop[2])
    validate_shape_limits(shape, max_logical_bytes=max_output_bytes, bytes_per_value=25,
                          max_axis=max_axis, max_index=max_index)
    records = []
    files_total = len(indexed) * 6
    for _, _, layouts in indexed:
        for layout in layouts:
            records.append(_fingerprint(layout.path, source_root, layout.data_stamp, checkpoint=checkpoint))
            record = _fingerprint(layout.xml_path, source_root, layout.xml_stamp, checkpoint=checkpoint)
            if record["sha256"] != layout.xml_sha256:
                _fail("INPUT_CHANGED", "XML identity changed since layout validation")
            records.append(record)
            emit("FINGERPRINTING", completed_files=len(records), total_files=files_total)
    wavelength_source = "EXPLICIT_CALLER_VALUE"
    rsc = source_root / "reference" / "data.rsc"
    rsc_stamp = None
    if rsc.exists():
        if rsc.is_symlink() or not rsc.is_file() or rsc.stat().st_size > MAX_XML_BYTES:
            _fail("RSC_INVALID", "optional data.rsc must be a bounded regular file")
        _require_contained(rsc, source_root)
        rsc_stamp = _stamp(rsc)
        input_bytes += rsc_stamp[2]
        if input_bytes > max_input_bytes:
            _fail("INPUT_BYTE_LIMIT", "selected inputs and RSC exceed max_input_bytes")
        matches = [line.split()[1:] for line in rsc.read_text(encoding="utf-8").splitlines()
                   if line.split() and line.split()[0] == "WAVELENGTH"]
        if len(matches) != 1 or len(matches[0]) != 1:
            _fail("RSC_WAVELENGTH", "existing data.rsc must declare exactly one wavelength")
        try:
            declared = float(matches[0][0])
        except ValueError as exc:
            raise ISCEImportError("RSC_WAVELENGTH", "existing wavelength is not numeric") from exc
        if not math.isfinite(declared) or not math.isclose(declared, wavelength, rel_tol=1e-12, abs_tol=0):
            _fail("RSC_WAVELENGTH", "explicit wavelength disagrees with existing data.rsc")
        records.append(_fingerprint(rsc, source_root, rsc_stamp, checkpoint=checkpoint))
        wavelength_source = "EXPLICIT_VALUE_MATCHES_EXISTING_DATA_RSC"
    provenance = {
        "kind": "PREPARED_ISCE_INPUT_PROVENANCE", "source_format": "ISCE_PREPARED_UNWRAPPED",
        "source_root": str(source_root), "crop_y0_y1_x0_x1": list(crop), "full_grid": full_grid,
        "source_grid": {"width": reference.width, "height": reference.height, "coordinate_origins_increments": list(reference.grid)},
        "dates": list(dates), "time_basis": "UTC_DATE", "ifgram_count": len(indexed),
        "phase_convention": phase_convention, "phase_to_toward_los_scale_m_per_rad": factor,
        "wavelength_m": wavelength, "wavelength_source": wavelength_source,
        "source_files": records, "input_bytes": input_bytes, "scientific_readiness": "NOT_VALIDATED",
        "limitations": ["Dates have calendar-day precision; acquisition instants are not reconstructed.",
                        "Prepared phase, unwrapping, geometry and corrections are not scientifically verified by import.",
                        "Coherence and component labels are preserved, not converted into measurement covariance.",
                        "The imported grid has pixel-index support; geocoding is not established by import."],
    }
    encoded = json.dumps(provenance, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode("utf-8")
    if len(encoded) > max_header_bytes:
        _fail("HEADER_BYTE_LIMIT", "source provenance exceeds max_header_bytes")
    provenance_hash = hashlib.sha256(encoded).hexdigest()
    output_record = {}

    def before_publish(staging):
        emit("VERIFYING_OUTPUT")
        output_record.update(_fingerprint(staging, staging.parent, checkpoint=checkpoint))
        for _, _, layouts in indexed:
            for layout in layouts:
                checkpoint()
                _require_contained(layout.path, source_root)
                _require_contained(layout.xml_path, source_root)
                if _stamp(layout.path) != layout.data_stamp or _stamp(layout.xml_path) != layout.xml_stamp:
                    _fail("INPUT_CHANGED", "selected source changed before publication")
        if rsc_stamp is not None and _stamp(rsc) != rsc_stamp:
            _fail("INPUT_CHANGED", "wavelength sidecar changed before publication")
        checkpoint()
        new_json(provenance_path, provenance)
        checkpoint()

    valid_observations = 0
    with NativeStackWriter(output, dates, pairs, shape, time_basis="UTC_DATE", wavelength_m=wavelength,
            has_components=True, has_coherence=True, tile_shape=tile_shape,
            max_output_bytes=max_output_bytes, max_header_bytes=max_header_bytes,
            max_tile_bytes=max_tile_bytes, max_axis=max_axis, max_index=max_index,
            before_publish=before_publish,
            metadata={"source_format": "ISCE_PREPARED_UNWRAPPED", "source_manifest_sha256": provenance_hash,
                      "source_manifest_name": provenance_path.name, "crop_y0_y1_x0_x1": list(crop),
                      "full_grid": full_grid, "source_grid": provenance["source_grid"],
                      "phase_convention": phase_convention, "scientific_readiness": "NOT_VALIDATED"}) as writer:
        for number, (y0, y1, x0, x1) in enumerate(writer.windows(), 1):
            checkpoint()
            window = (y0 + crop[0], y1 + crop[0], x0 + crop[2], x1 + crop[2])
            window_shape = (len(indexed), y1 - y0, x1 - x0)
            values = np.empty(window_shape, dtype=np.float64)
            coherence = np.empty(window_shape, dtype=np.float64)
            components = np.empty(window_shape, dtype=np.uint8)
            for i, (_, _, layouts) in enumerate(indexed):
                phase, cor, comp = [read_isce_crop(layout, window, max_read_bytes=max_tile_bytes,
                                                  checkpoint=checkpoint) for layout in layouts]
                with np.errstate(over="ignore", invalid="ignore", under="ignore"):
                    values[i] = phase.astype(np.float64) * factor
                if np.any(np.isfinite(phase) & (~np.isfinite(values[i]) | ((phase != 0) & (values[i] == 0)))):
                    _fail("NUMERICAL_RANGE", "phase-to-displacement conversion exceeds representable range")
                coherence[i], components[i] = cor, comp
            valid = np.isfinite(values) & (components > 0)
            writer.write_window(y0, y1, x0, x1, values, valid, components=components, coherence=coherence)
            valid_observations += int(np.count_nonzero(valid))
            emit("IMPORTING", completed_windows=number, total_windows=writer.window_count,
                 output_shape=list(shape), valid_observations=valid_observations)
    return {"kind": "PREPARED_ISCE_IMPORTED_NOT_SCIENCE_ACCEPTED", "output": str(output),
            "output_sha256": output_record["sha256"], "output_bytes": output_record["bytes"],
            "provenance": str(provenance_path), "provenance_sha256": provenance_hash,
            "shape": list(shape), "dates": len(dates), "full_grid": full_grid,
            "tile_shape": list(writer.tile_shape), "window_count": writer.window_count,
            "logical_output_bytes": writer.logical_output_bytes, "input_bytes": input_bytes,
            "max_tile_bytes": max_tile_bytes, "elapsed_seconds": time.monotonic() - started,
            "valid_observations": valid_observations, "scientific_readiness": "NOT_VALIDATED",
            "raw_slc_processed": False, "mintpy_used": False}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path, help="Prepared ISCE directory containing merged/interferograms")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--provenance", type=Path)
    parser.add_argument("--crop", nargs=4, type=int, metavar=("Y0", "Y1", "X0", "X1"),
                        help="Optional pixel crop; omission imports the full prepared grid")
    parser.add_argument("--tile-shape", nargs=2, type=int, default=(32, 128), metavar=("ROWS", "COLS"))
    parser.add_argument("--max-input-bytes", type=int, default=DEFAULT_MAX_INPUT_BYTES)
    parser.add_argument("--max-output-bytes", type=int, default=DEFAULT_MAX_OUTPUT_BYTES)
    parser.add_argument("--max-tile-bytes", type=int, default=DEFAULT_MAX_TILE_BYTES)
    parser.add_argument("--timeout-seconds", type=float, default=3600.0)
    parser.add_argument("--wavelength-m", type=float, required=True)
    parser.add_argument("--phase-convention", choices=(PHASE_CONVENTION,), required=True)
    args = parser.parse_args(argv)
    try:
        result = import_isce_stack(args.source_root, args.output, args.crop, wavelength_m=args.wavelength_m,
            phase_convention=args.phase_convention, provenance_path=args.provenance,
            tile_shape=args.tile_shape, max_input_bytes=args.max_input_bytes,
            max_output_bytes=args.max_output_bytes, max_tile_bytes=args.max_tile_bytes,
            timeout_seconds=args.timeout_seconds)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Prepared ISCE import failed: {exc}\n")
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0
