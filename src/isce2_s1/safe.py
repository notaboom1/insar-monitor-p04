"""Bounded Sentinel-1 IW SLC SAFE and Earth Explorer orbit readers.

Metadata conventions follow ISCE2 ``Sensor/TOPS/Sentinel1.py`` at the pinned
commit in :mod:`models`. This module is an independent, explicit IO boundary:
it has no ISCE Component framework, GDAL, shell, or environment-path dependency.
It does not calibrate radiometry or manufacture missing orbit/product metadata.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import struct
from typing import Any
import xml.etree.ElementTree as ET
import zipfile

import numpy as np

from .archive_safe_reader import ArchiveMember, ArchiveOptions, SafeArchive
from .errors import ProcessingError
from .models import Burst, C, RangePolynomial, Swath
from .orbit import Orbit

MAX_XML_BYTES = 32 * 1024 * 1024
_FORBIDDEN_XML = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


def _xml(path: Path | ArchiveMember) -> ET.Element:
    try:
        if isinstance(path, ArchiveMember):
            raw = path.read_xml(MAX_XML_BYTES)
        elif path.stat().st_size > MAX_XML_BYTES:
            raise ProcessingError("XML_TOO_LARGE", f"XML exceeds {MAX_XML_BYTES} bytes: {path.name}")
        else:
            raw = path.read_bytes()
        # Decode before scanning as well, preventing UTF-16 declarations from
        # bypassing the byte pattern. DTDs are unnecessary in SAFE/EOF metadata.
        if b"\x00" in raw or _FORBIDDEN_XML.search(raw):
            raise ProcessingError("XML_UNSAFE", "DTD, entities, and non-UTF-8 XML are unsupported")
        if isinstance(path, ArchiveMember):
            # Enforce a bound while parsing, before constructing a huge tree.
            parser = ET.XMLPullParser(events=("start", "end"))
            nodes = depth = 0
            for offset in range(0, len(raw), 65536):
                parser.feed(raw[offset:offset + 65536])
                for event, node in parser.read_events():
                    if event == "start":
                        if not nodes:
                            root = node
                        nodes += 1
                        depth += 1
                        if nodes > 500000 or depth > 128:
                            raise ProcessingError("XML_TOO_LARGE", "SAFE XML tree exceeds limits")
                    else:
                        depth -= 1
            parser.close()
        else:
            root = ET.fromstring(raw)
    except ProcessingError:
        raise
    except (OSError, ET.ParseError, ValueError, LookupError) as exc:
        raise ProcessingError("XML_INVALID", f"Cannot parse {path.name}") from exc
    for node in root.iter():
        if "}" in node.tag:
            node.tag = node.tag.rsplit("}", 1)[1]
    return root


def _node(root: ET.Element, path: str) -> ET.Element:
    found = root.findall(path)
    if len(found) != 1:
        raise ProcessingError("METADATA_MISSING", f"Expected one XML element: {path}")
    return found[0]


def _text(root: ET.Element, path: str) -> str:
    text = (_node(root, path).text or "").strip()
    if not text:
        raise ProcessingError("METADATA_MISSING", f"Empty XML element: {path}")
    return text


def _float(root: ET.Element, path: str, positive: bool = False) -> float:
    try:
        value = float(_text(root, path))
    except ValueError as exc:
        if isinstance(exc, ProcessingError):
            raise
        raise ProcessingError("METADATA_INVALID", f"Non-numeric XML element: {path}") from exc
    if not math.isfinite(value) or (positive and value <= 0):
        raise ProcessingError("METADATA_INVALID", f"Invalid numeric XML element: {path}")
    return value


def _int(root: ET.Element, path: str, positive: bool = False) -> int:
    try:
        value = int(_text(root, path))
    except ValueError as exc:
        if isinstance(exc, ProcessingError):
            raise
        raise ProcessingError("METADATA_INVALID", f"Non-integer XML element: {path}") from exc
    if positive and value <= 0:
        raise ProcessingError("METADATA_INVALID", f"Expected a positive integer: {path}")
    return value


def _utc(value: str) -> float:
    value = value.removeprefix("UTC=")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if dt.utcoffset().total_seconds() != 0:
            raise ValueError("Expected UTC")
        return dt.timestamp()
    except (ValueError, OverflowError) as exc:
        raise ProcessingError("TIME_INVALID", "Expected an ISO-8601 UTC timestamp") from exc


def _utc_iso(value: str) -> str:
    """Normalize a SAFE UTC instant without reducing it to a calendar date."""
    value = value.removeprefix("UTC=")
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=timezone.utc)
        if instant.utcoffset() != timezone.utc.utcoffset(instant):
            raise ValueError("Expected UTC")
        return instant.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    except (ValueError, OverflowError) as exc:
        raise ProcessingError("TIME_INVALID", "Expected an ISO-8601 UTC timestamp") from exc


def _count(node: ET.Element, children: list[ET.Element], label: str) -> None:
    try:
        count = int(node.attrib["count"])
    except (KeyError, ValueError) as exc:
        raise ProcessingError("METADATA_COUNT_INVALID", f"Missing or invalid count: {label}") from exc
    if count != len(children) or count <= 0:
        raise ProcessingError("METADATA_COUNT_INVALID", f"Incorrect element count: {label}")


def _orbit_from_annotation(root: ET.Element) -> Orbit:
    node = _node(root, "generalAnnotation/orbitList")
    records = node.findall("orbit")
    _count(node, records, "orbitList")
    times, positions, velocities = [], [], []
    for record in records:
        frame = record.find("frame")
        if frame is not None and (frame.text or "").strip().upper() not in {"EARTH FIXED", "EARTH_FIXED", "ECEF"}:
            raise ProcessingError("ORBIT_FRAME_UNSUPPORTED", "Orbit vectors must be Earth fixed")
        times.append(_utc(_text(record, "time")))
        positions.append([_float(record, f"position/{axis}") for axis in "xyz"])
        velocities.append([_float(record, f"velocity/{axis}") for axis in "xyz"])
    return Orbit(np.asarray(times), np.asarray(positions), np.asarray(velocities))


def _parse_eof(path: Path) -> tuple[Orbit, ET.Element]:
    root = _xml(path)
    node = _node(root, "Data_Block/List_of_OSVs")
    records = node.findall("OSV")
    _count(node, records, "List_of_OSVs")
    times, positions, velocities = [], [], []
    for record in records:
        times.append(_utc(_text(record, "UTC")))
        for tag, expected in [(a, "m") for a in "XYZ"] + [("V" + a, "m/s") for a in "XYZ"]:
            unit = _node(record, tag).attrib.get("unit", expected)
            if unit != expected:
                raise ProcessingError("ORBIT_UNITS_INVALID", f"{tag} must be in {expected}")
        positions.append([_float(record, axis) for axis in "XYZ"])
        velocities.append([_float(record, "V" + axis) for axis in "XYZ"])
    orbit = Orbit(np.asarray(times), np.asarray(positions), np.asarray(velocities))
    return orbit, root


def parse_eof(path: str | Path) -> Orbit:
    """Read EOF vectors in ECEF metres and metres/second, without extrapolation."""
    return _parse_eof(Path(path))[0]


def _polynomials(root: ET.Element, path: str, tag: str) -> list[tuple[float, RangePolynomial]]:
    parent = _node(root, path)
    records = list(parent)
    _count(parent, records, path)
    out = []
    for record in records:
        epoch = _utc(_text(record, "azimuthTime"))
        t0 = _float(record, "t0", positive=True)
        if tag == "azimuthFmRatePolynomial" and record.find(tag) is None:
            coefficients = tuple(_float(record, "c" + str(i)) for i in range(3))
        else:
            try:
                coefficients = tuple(float(v) for v in _text(record, tag).split())
            except ValueError as exc:
                if isinstance(exc, ProcessingError):
                    raise
                raise ProcessingError("POLYNOMIAL_INVALID", f"Invalid {tag}") from exc
        if not coefficients or len(coefficients) > 8 or not np.isfinite(coefficients).all():
            raise ProcessingError("POLYNOMIAL_INVALID", f"Invalid coefficients: {tag}")
        out.append((epoch, RangePolynomial(t0, coefficients)))
    return out


def _valid_samples(node: ET.Element, name: str, lines: int, samples: int) -> np.ndarray:
    element = _node(node, name)
    try:
        values = np.array([int(v) for v in (element.text or "").split()], dtype=np.int64)
        count = int(element.attrib.get("count", str(lines)))
    except (ValueError, OverflowError) as exc:
        raise ProcessingError("VALID_SAMPLES_INVALID", f"Invalid {name}") from exc
    if count != lines or len(values) != lines or np.any(values < -1) or np.any(values >= samples):
        raise ProcessingError("VALID_SAMPLES_INVALID", f"Invalid count or range in {name}")
    values.flags.writeable = False
    return values


def _manifest_metadata(root: ET.Element) -> tuple[int, str, str | None]:
    relative_nodes = root.findall(".//relativeOrbitNumber")
    try:
        relative = {int((n.text or "").strip()) for n in relative_nodes}
    except ValueError as exc:
        raise ProcessingError("RELATIVE_ORBIT_INVALID", "Invalid manifest relative orbit") from exc
    if len(relative) != 1 or not 1 <= next(iter(relative)) <= 175:
        raise ProcessingError("RELATIVE_ORBIT_INVALID", "SAFE must declare one consistent relative orbit")
    passes = {(n.text or "").strip().upper() for n in root.findall(".//pass")}
    if len(passes) != 1 or not passes <= {"ASCENDING", "DESCENDING"}:
        raise ProcessingError("PASS_INVALID", "SAFE must declare one orbit pass direction")
    software = root.findall(".//processing//software")
    versions = {n.attrib["version"] for n in software if n.attrib.get("version")}
    if len(versions) > 1:
        raise ProcessingError("IPF_VERSION_AMBIGUOUS", "Multiple processing software versions")
    return next(iter(relative)), next(iter(passes)), next(iter(versions), None)


def _check_tiff(path: Path | ArchiveMember) -> dict[str, Any]:
    return path.layout(_inspect_tiff) if isinstance(path, ArchiveMember) else _inspect_tiff(path)


def _archive_tiff_page(path):
    from types import SimpleNamespace
    from .archive_safe_reader import _archive_tiff_tags

    order, tags = _archive_tiff_tags(path)

    def scalar(code, default=None):
        values = tags.get(code)
        if values is None:
            if default is not None:
                return default
            raise ProcessingError('TIFF_INVALID', 'Missing TIFF layout tag')
        if not values or len(set(values)) != 1:
            raise ProcessingError('TIFF_INVALID', 'Inconsistent TIFF layout tag')
        return values[0]

    width, height = scalar(256), scalar(257)
    orientation = tags.get(274)
    page = SimpleNamespace(imagewidth=width, imagelength=height,
        bitspersample=scalar(258, 1), compression=scalar(259, 1),
        samplesperpixel=scalar(277, 1), rowsperstrip=scalar(278, height),
        planarconfig=scalar(284, 1), predictor=scalar(317, 1), sampleformat=scalar(339, 1),
        is_tiled=any(code in tags for code in (322, 323, 324, 325)),
        tags={'Orientation': SimpleNamespace(value=scalar(274))} if orientation else {},
        dataoffsets=tags.get(273, ()), databytecounts=tags.get(279, ()))
    return page, order


def _validated_tiff_layout(p, byteorder, path):
    if p.is_tiled or int(p.compression) != 1 or int(p.predictor) != 1 or int(p.planarconfig) != 1:
        raise ProcessingError("TIFF_LAYOUT_UNSUPPORTED", "Only uncompressed, unpredicted, contiguous-planar strips are supported")
    orientation = p.tags.get("Orientation")
    if orientation is not None and orientation.value != 1:
        raise ProcessingError("TIFF_ORIENTATION_UNSUPPORTED", "Expected top-left TIFF orientation")
    sf, bits, spp = int(p.sampleformat), int(p.bitspersample), int(p.samplesperpixel)
    if (sf, bits, spp) == (5, 32, 1):
        encoding, pixel_bytes = "ci16", 4
    elif sf == 6 and spp == 1 and bits in {64, 128}:
        encoding, pixel_bytes = "cf" + str(bits // 8), bits // 8
    elif (sf, bits, spp) == (2, 16, 2):
        encoding, pixel_bytes = "ci16", 4
    else:
        raise ProcessingError("TIFF_SAMPLE_UNSUPPORTED", f"Expected complex SLC samples; got sampleformat={sf}, bits={bits}, samples={spp}")
    width, height, rps = int(p.imagewidth), int(p.imagelength), int(p.rowsperstrip)
    offsets, counts = tuple(p.dataoffsets), tuple(p.databytecounts)
    if min(width, height, rps) < 1 or len(offsets) != math.ceil(height / rps) or len(counts) != len(offsets):
        raise ProcessingError("TIFF_LAYOUT_INVALID", "Inconsistent strip dimensions")
    size = path.entry.size if isinstance(path, ArchiveMember) else path.stat().st_size
    for i, (offset, count) in enumerate(zip(offsets, counts)):
        required = min(rps, height - i * rps) * width * pixel_bytes
        if offset < 0 or count < required or offset + count > size:
            raise ProcessingError("TIFF_TRUNCATED", "TIFF strips exceed file bounds or lack samples")
    return {"width": width, "height": height, "rowsperstrip": rps, "offsets": offsets,
            "byteorder": byteorder, "encoding": encoding, "pixel_bytes": pixel_bytes}


def _inspect_tiff(path: Path | ArchiveMember) -> dict[str, Any]:
    if isinstance(path, ArchiveMember):
        page, order = _archive_tiff_page(path)
        return _validated_tiff_layout(page, order, path)
    try:
        import tifffile
    except ImportError as exc:
        raise ProcessingError("TIFF_DEPENDENCY_MISSING", "Bundle tifffile with the application runtime") from exc
    try:
        source = path.open("rb", metadata=True) if isinstance(path, ArchiveMember) else path.open("rb")
        with source, tifffile.TiffFile(source) as tif:
            if len(tif.pages) != 1:
                raise ProcessingError("TIFF_LAYOUT_UNSUPPORTED", "Expected one TIFF image directory")
            return _validated_tiff_layout(tif.pages[0], tif.byteorder, path)
    except ProcessingError:
        raise
    except (OSError, ValueError, TypeError, OverflowError, KeyError, struct.error) as exc:
        raise ProcessingError("TIFF_INVALID", f"Cannot read TIFF metadata: {path.name}") from exc


def read_safe(path: str | Path, swath: str = "IW2", polarization: str = "VV",
              orbit_file: str | Path | None = None, *,
              require_orbit_coverage: bool = True, archive_options: ArchiveOptions | None = None,
              verify_tiff_layout: bool = True, progress=None) -> Swath:
    """Read one focused IW subswath/polarization from a directory or a local SAFE ZIP.

    External orbits override annotation vectors after mission/coverage checks.
    ZIP reads default to streaming. Auto mode stages only the selected compressed
    TIFF under the explicit project path. Calibration/noise LUTs are not needed for raw SLC phase.
    IPF 2.36 data require an antenna phase correction and are rejected here.
    """
    root_path = Path(path).resolve()
    swath, polarization = swath.upper(), polarization.upper()
    if swath not in {"IW1", "IW2", "IW3"} or polarization not in {"VV", "VH", "HH", "HV"}:
        raise ProcessingError("PRODUCT_SELECTION_INVALID", "Select IW1/IW2/IW3 and a valid polarization")
    archive = None
    if not root_path.is_dir():
        if root_path.suffix.lower() != ".zip" or not root_path.is_file():
            raise ProcessingError("SAFE_NOT_DIRECTORY", "Expected a SAFE directory or ZIP")
        archive = SafeArchive(path, options=archive_options)
    manifest = _xml(archive.manifest if archive else root_path / "manifest.safe")
    relative_orbit, direction, version = _manifest_metadata(manifest)
    if version is not None and version.lstrip("0") in {"2.36", "2.360"}:
        raise ProcessingError("AUX_CAL_REQUIRED", "IPF 2.36 needs the elevation antenna phase correction")
    candidates = []
    if archive:
        annotations = archive.annotations
    else:
        annotation_dir = root_path / "annotation"
        if not annotation_dir.is_dir():
            raise ProcessingError("ANNOTATION_MISSING", "SAFE annotation directory is missing")
        annotations = sorted(annotation_dir.iterdir())
    for candidate in annotations:
        if archive or (candidate.is_file() and candidate.suffix.lower() == ".xml"):
            annotation = _xml(candidate)
            header = annotation.find("adsHeader")
            if header is not None and _text(header, "swath").upper() == swath and _text(header, "polarisation").upper() == polarization:
                if archive and candidates:
                    raise ProcessingError("ANNOTATION_SELECTION_AMBIGUOUS", "Duplicate SAFE channel")
                candidates.append((candidate, annotation))
    if len(candidates) != 1:
        raise ProcessingError("ANNOTATION_SELECTION_AMBIGUOUS", "Expected exactly one annotation for selected swath/polarization")
    annotation_path, root = candidates[0]
    if not archive and root_path not in annotation_path.resolve().parents:
        raise ProcessingError("SAFE_PATH_ESCAPE", "Annotation resolves outside SAFE")
    if _text(root, "adsHeader/productType").upper() != "SLC" or _text(root, "adsHeader/mode").upper() != "IW":
        raise ProcessingError("PRODUCT_UNSUPPORTED", "Only focused Sentinel-1 IW SLC is supported")
    mission = _text(root, "adsHeader/missionId").upper()
    if mission not in {"S1A", "S1B", "S1C", "S1D"}:
        raise ProcessingError("MISSION_UNSUPPORTED", f"Unsupported mission {mission}")
    absolute_orbit = _int(root, "adsHeader/absoluteOrbitNumber", positive=True)
    info = "generalAnnotation/productInformation/"
    if _text(root, info + "pass").upper() != direction:
        raise ProcessingError("PASS_MISMATCH", "Annotation and manifest orbit directions disagree")
    if archive:
        measurements = [p for p in archive.measurements if p.stem == annotation_path.stem]
    else:
        measurements = [p for p in (root_path / "measurement").glob(annotation_path.stem + ".*")
                        if p.suffix.lower() in {".tif", ".tiff"} and p.is_file()]
    if len(measurements) != 1:
        raise ProcessingError("MEASUREMENT_MISSING", "Expected one TIFF with the annotation basename")
    measurement = (archive.select(measurements[0], swath, polarization, progress=progress) if archive
                   else measurements[0].resolve())
    if not archive and root_path not in measurement.parents:
        raise ProcessingError("SAFE_PATH_ESCAPE", "Measurement resolves outside SAFE")
    lines = _int(root, "swathTiming/linesPerBurst", positive=True)
    samples = _int(root, "swathTiming/samplesPerBurst", positive=True)
    if archive and (samples > 1_000_000 or lines > 1_000_000):
        raise ProcessingError("ZIP_LIMIT", "Oversized SAFE burst dimensions")
    image = "imageAnnotation/imageInformation/"
    dt = _float(root, image + "azimuthTimeInterval", positive=True)
    r0 = _float(root, image + "slantRangeTime", positive=True) * C / 2
    dr = C / (2 * _float(root, info + "rangeSamplingRate", positive=True))
    wavelength = C / _float(root, info + "radarFrequency", positive=True)
    steering = math.radians(_float(root, info + "azimuthSteeringRate"))
    range_pixel = root.find(image + "rangePixelSpacing")
    if range_pixel is not None and not math.isclose(_float(root, image + "rangePixelSpacing", positive=True), dr, rel_tol=5e-5):
        raise ProcessingError("RANGE_SPACING_MISMATCH", "Sample rate and range pixel spacing disagree")
    fm_rates = _polynomials(root, "generalAnnotation/azimuthFmRateList", "azimuthFmRatePolynomial")
    dopplers = _polynomials(root, "dopplerCentroid/dcEstimateList", "dataDcPolynomial")
    burst_list = _node(root, "swathTiming/burstList")
    records = burst_list.findall("burst")
    _count(burst_list, records, "burstList")
    if type(verify_tiff_layout) is not bool:
        raise ProcessingError('TIFF_INVALID', 'verify_tiff_layout must be boolean')
    # A DEFLATE member may place its IFD after the image. Admission uses
    # annotation geometry; processing always reopens with full TIFF validation.
    defer_layout = (not verify_tiff_layout and isinstance(measurement, ArchiveMember)
                    and measurement.entry.method == 8 and measurement.cache is None)
    if not defer_layout:
        layout = _check_tiff(measurement)
        if layout["width"] != samples or layout["height"] != lines * len(records):
            raise ProcessingError("TIFF_DIMENSION_MISMATCH", "Measurement dimensions differ from burst metadata")
    elif measurement.entry.size < samples * lines * len(records) * 4:
        raise ProcessingError("TIFF_TRUNCATED", "Measurement is too small for the declared complex samples")
    for tag, expected in [("numberOfSamples", samples), ("numberOfLines", lines * len(records))]:
        if root.find(image + tag) is not None and _int(root, image + tag, positive=True) != expected:
            raise ProcessingError("IMAGE_DIMENSION_MISMATCH", "Image and burst dimensions disagree")
    bursts = []
    for index, record in enumerate(records):
        first = _valid_samples(record, "firstValidSample", lines, samples)
        last = _valid_samples(record, "lastValidSample", lines, samples)
        if np.any((first == -1) != (last == -1)) or np.any((first >= 0) & (last < first)):
            raise ProcessingError("VALID_SAMPLES_INVALID", "Invalid first/last sample pairs")
        sensing_start = _utc(_text(record, "azimuthTime"))
        mid = sensing_start + (lines - 1) * dt / 2
        fm = min(fm_rates, key=lambda x: abs(x[0] - mid))[1]
        dc = min(dopplers, key=lambda x: abs(x[0] - mid))[1]
        if np.any(np.abs(fm(r0 + np.arange(samples) * dr)) < 1e-12):
            raise ProcessingError("FM_RATE_INVALID", "Azimuth FM rate crosses zero")
        anx = record.find("azimuthAnxTime")
        bursts.append(Burst(index=index, measurement=measurement, line_offset=index * lines,
                            lines=lines, samples=samples, sensing_start=sensing_start,
                            azimuth_interval=dt, starting_range=r0, range_pixel_spacing=dr,
                            wavelength=wavelength, steering_rate=steering, fm_rate=fm,
                            doppler=dc, first_valid=first, last_valid=last,
                            azimuth_anx_time=_float(record, "azimuthAnxTime") if anx is not None else None))
    if any(b.sensing_start <= a.sensing_start for a, b in zip(bursts, bursts[1:])):
        raise ProcessingError("BURST_TIME_INVALID", "Burst starts must be strictly increasing")
    if orbit_file is None:
        orbit, source = _orbit_from_annotation(root), "annotation"
    else:
        orbit, eof_root = _parse_eof(Path(orbit_file))
        expected = "Sentinel-1" + mission[-1]
        actual = _text(eof_root, "Earth_Explorer_Header/Fixed_Header/Mission")
        if actual.casefold() not in {expected.casefold(), mission.casefold()}:
            raise ProcessingError("ORBIT_MISSION_MISMATCH", "Orbit EOF belongs to a different satellite")
        file_type = _text(eof_root, "Earth_Explorer_Header/Fixed_Header/File_Type")
        if file_type not in {"AUX_POEORB", "AUX_RESORB"}:
            raise ProcessingError("ORBIT_TYPE_UNSUPPORTED", "Use precise or restituted Sentinel-1 orbit files")
        source = file_type + ":" + Path(orbit_file).name
    # Metadata-only admission may inspect acquisition identity and burst times
    # before an explicit precise orbit has been resolved. Processing and normal
    # preflight retain the strict coverage check.
    if type(require_orbit_coverage) is not bool:
        raise ProcessingError("ORBIT_COVERAGE_POLICY", "require_orbit_coverage must be boolean")
    if require_orbit_coverage:
        orbit.interpolate(np.array([bursts[0].sensing_start, max(b.sensing_stop for b in bursts)]))
    start_text = _text(root, "adsHeader/startTime")
    start = _utc(start_text)
    acquisition_instant_utc = _utc_iso(start_text)
    acquisition_id = datetime.fromtimestamp(start, timezone.utc).strftime("%Y%m%dT%H%M%S")
    return Swath(root_path, annotation_path, acquisition_id, mission, "IW", swath,
                 polarization, relative_orbit, direction, orbit, tuple(bursts), source, version,
                 absolute_orbit=absolute_orbit, acquisition_instant_utc=acquisition_instant_utc)


def read_burst(burst: Burst, row_start: int = 0, row_stop: int | None = None, *, col_start: int = 0, col_stop: int | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Read a row-bounded burst as complex64 and an explicit support mask.

    Only requested strip byte ranges are read. Valid zero complex samples remain
    valid; NoData is determined by SAFE valid-sample vectors and finite values.
    Input files are opened read-only and never changed.
    """
    if row_stop is None:
        row_stop = burst.lines
    if (isinstance(row_start, bool) or isinstance(row_stop, bool) or not isinstance(row_start, int)
            or not isinstance(row_stop, int) or not 0 <= row_start <= row_stop <= burst.lines):
        raise ProcessingError("ROW_WINDOW_INVALID", "Requested rows must be within the burst")
    if col_stop is None: col_stop = burst.samples
    if (type(col_start) is not int or type(col_stop) is not int
            or not 0 <= col_start <= col_stop <= burst.samples):
        raise ProcessingError("COLUMN_WINDOW_INVALID", "Requested columns must be within the burst")
    width = col_stop-col_start
    layout = _check_tiff(burst.measurement)
    if layout["width"] != burst.samples or burst.line_offset + burst.lines > layout["height"]:
        raise ProcessingError("TIFF_DIMENSION_MISMATCH", "Burst does not fit measurement dimensions")
    limits = (burst.measurement.archive.options.limits
              if isinstance(burst.measurement, ArchiveMember) else None)
    if limits and (row_stop - row_start) * width * 9 > limits.window_bytes:
        raise ProcessingError("ZIP_WINDOW_LIMIT", "Request a smaller burst row window")
    output = np.empty((row_stop - row_start, width), dtype=np.complex64)
    start, stop = burst.line_offset + row_start, burst.line_offset + row_stop
    rps, row_bytes = layout["rowsperstrip"], burst.samples * layout["pixel_bytes"]
    try:
        with burst.measurement.open("rb") as f:
            row = start
            while row < stop:
                strip, within = divmod(row, rps)
                nrows = min(stop - row, rps - within)
                if limits:
                    nrows = min(nrows, max(1, limits.read_bytes // row_bytes))
                pixel_bytes = layout["pixel_bytes"]
                if col_start == 0 and col_stop == burst.samples:
                    f.seek(layout["offsets"][strip] + within * row_bytes)
                    raw = f.read(nrows * row_bytes)
                else:
                    pieces = []
                    for j in range(nrows):
                        f.seek(layout["offsets"][strip] + (within+j)*row_bytes + col_start*pixel_bytes)
                        pieces.append(f.read(width*pixel_bytes))
                    raw = b''.join(pieces)
                if len(raw) != nrows * width * layout['pixel_bytes']:
                    raise ProcessingError("TIFF_TRUNCATED", "Measurement changed or is truncated")
                if layout["encoding"] == "ci16":
                    values = np.frombuffer(raw, dtype=layout["byteorder"] + "i2").reshape(nrows, width, 2)
                    decoded = values[..., 0].astype(np.float32) + 1j * values[..., 1].astype(np.float32)
                else:
                    decoded = np.frombuffer(raw, dtype=layout["byteorder"] + layout["encoding"].replace("cf", "c")).reshape(nrows, width)
                output[row - start:row - start + nrows] = decoded
                row += nrows
    except OSError as exc:
        raise ProcessingError("TIFF_READ_FAILED", "Cannot read measurement sample window") from exc
    cols = np.arange(col_start,col_stop)[None,:]
    first = burst.first_valid[row_start:row_stop,None]
    last = burst.last_valid[row_start:row_stop,None]
    valid = (first >= 0) & (cols >= first) & (cols <= last) & np.isfinite(output)
    output[~valid] = 0
    return output, valid


def stage_safe_zip(zip_path: str | Path, output_dir: str | Path, *, max_bytes: int = 20 * 1024**3,
                   max_files: int = 10000) -> Path:
    """Extract a selected SAFE ZIP into a new directory with explicit disk limits.

    Preflight rejects traversal, links, duplicate names (case insensitive for
    Windows), special files, encrypted entries, and oversized archives. A failed
    extraction removes only the new directory created by this call.
    """
    if type(max_bytes) is not int or max_bytes <= 0 or type(max_files) is not int or max_files <= 0:
        raise ProcessingError("ARCHIVE_LIMIT_INVALID", "ZIP limits must be positive integers")
    dest = Path(output_dir).resolve()
    if dest.exists():
        raise ProcessingError("OUTPUT_EXISTS", "ZIP staging requires a new output directory")
    try:
        with zipfile.ZipFile(zip_path) as archive:
            entries = archive.infolist()
            if not entries or len(entries) > max_files:
                raise ProcessingError("ARCHIVE_LIMIT_EXCEEDED", "Archive file count exceeds limit")
            total = sum(e.file_size for e in entries)
            if total > max_bytes:
                raise ProcessingError("ARCHIVE_LIMIT_EXCEEDED", "Archive uncompressed bytes exceed limit")
            names, roots = set(), set()
            for item in entries:
                name = item.filename
                parts = PurePosixPath(name).parts
                # Windows also treats colons as streams and trailing dots/spaces
                # as aliases. Reject these at staging time on every platform.
                if (not parts or name.startswith("/") or "\\" in name or any(
                        p in {".", ".."} or ":" in p or p.rstrip(". ") != p
                        or re.fullmatch(r"(?i)(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", p)
                        for p in parts)):
                    raise ProcessingError("ARCHIVE_PATH_UNSAFE", "Unsafe archive member path")
                key = "/".join(parts).casefold()
                if key in names:
                    raise ProcessingError("ARCHIVE_PATH_DUPLICATE", "Archive has duplicate Windows paths")
                names.add(key)
                roots.add(parts[0])
                mode = item.external_attr >> 16
                if stat.S_ISLNK(mode) or (stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR}) or item.flag_bits & 1:
                    raise ProcessingError("ARCHIVE_ENTRY_UNSUPPORTED", "Links, special files, and encryption are unsupported")
            if len(roots) != 1 or not next(iter(roots)).upper().endswith(".SAFE"):
                raise ProcessingError("ARCHIVE_LAYOUT_INVALID", "ZIP must contain exactly one SAFE root")
            safe_name = next(iter(roots))
            if (safe_name + "/manifest.safe").casefold() not in names:
                raise ProcessingError("ARCHIVE_LAYOUT_INVALID", "ZIP contains no manifest.safe")
            dest.parent.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(dest.parent).free < total + 1024**2:
                raise ProcessingError("INSUFFICIENT_DISK", "Not enough free space for SAFE staging")
            dest.mkdir()
            try:
                written = 0
                for item in entries:
                    target = dest.joinpath(*PurePosixPath(item.filename).parts)
                    if item.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(item) as source, target.open("xb") as out:
                        file_written = 0
                        while block := source.read(1024**2):
                            written += len(block)
                            file_written += len(block)
                            if written > max_bytes or file_written > item.file_size:
                                raise ProcessingError("ARCHIVE_LIMIT_EXCEEDED", "ZIP expanded beyond declared size")
                            out.write(block)
                        if file_written != item.file_size:
                            raise ProcessingError("ARCHIVE_TRUNCATED", "ZIP member size mismatch")
            except Exception:
                shutil.rmtree(dest)
                raise
            return dest / safe_name
    except ProcessingError:
        raise
    except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise ProcessingError("ARCHIVE_INVALID", "Cannot stage SAFE ZIP") from exc
