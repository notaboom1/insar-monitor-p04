"""Offline validation of an ASF single-burst SAFE, not InSAR processing.

Bounds/archive paths/CRC, manifest references, annotation identity and TIFF layout
are checked. Spot-read complex samples are NOT a phase-preservation proof or a
coherence estimate. No XML schema, image, orbit or DEM is downloaded implicitly.
"""
from __future__ import annotations
import hashlib
import math
import os
import re
import shutil
import stat
import struct
import uuid
import zipfile
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

from .download_config import DownloadSettings
from .models import Scene
from .transfer import IntegrityError, check_disk, file_sha256


def require_io_dependencies():
    try:
        import tifffile
        from defusedxml import ElementTree
    except ImportError:
        raise RuntimeError('Install insar-monitor[io] to validate TIFF/XML; catalogue search needs no image libraries') from None


def safe_member(name: str) -> PurePosixPath:
    if (not isinstance(name, str) or not name or '\\' in name or ':' in name
            or any(ord(c) < 32 or c in '<>\"|?*' for c in name)):
        raise IntegrityError('Unsafe archive/manifest path')
    path = PurePosixPath(name)
    raw_parts = name.rstrip('/').split('/')
    if path.is_absolute() or any(p in {'', '.', '..'} or p.endswith((' ', '.')) for p in raw_parts):
        raise IntegrityError('Unsafe archive/manifest path')
    reserved = {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10))}
    if any(len(p) > 255 or p.split('.')[0].upper() in reserved for p in raw_parts):
        raise IntegrityError('Unsupported or unsafe path component')
    return path


def _windows_max_path_chars():
    """Return MAX_PATH for ordinary Windows paths, including the NUL terminator."""
    return 260 if os.name == 'nt' else None


def _check_extraction_path_lengths(staging: Path, paths, output: Path):
    limit = _windows_max_path_chars()
    if limit is None:
        return
    if limit == 260 and all(str(p).startswith("\\\\?\\") for p in (staging, output)):
        limit = 32767
    # Check both the temporary extraction and published SAFE paths. The final
    # directory name can be longer than the short staging name on Windows.
    roots = (Path(os.path.abspath(staging)), Path(os.path.abspath(output)))
    longest = max((len(str(root / str(rel))) + 1 for root in roots for rel in paths), default=0)
    if longest > limit:
        raise IntegrityError(
            'SAFE extraction path exceeds the standard Windows MAX_PATH limit; '
            'choose a shorter output folder'
        )


def _xml(path: Path, limit: int):
    require_io_dependencies()
    from defusedxml import ElementTree
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise IntegrityError('Missing, oversized or symlink XML')
    try:
        root = ElementTree.fromstring(path.read_bytes(), forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except Exception:
        raise IntegrityError('Invalid or unsafe XML; external/entity content is never resolved') from None
    for i, node in enumerate(root.iter()):
        if i > 500000:
            raise IntegrityError('XML element count exceeds validation bound')
        node.tag = node.tag.rsplit('}', 1)[-1]
    return root


def _text(root, path):
    node = root.find(path)
    if node is None or node.text is None or not node.text.strip():
        raise IntegrityError(f'Missing annotation field: {path}')
    return node.text.strip()


def _integer(root, path):
    try:
        return int(_text(root, path))
    except ValueError:
        raise IntegrityError(f'Invalid integer annotation: {path}') from None


def _utc(raw: str):
    try:
        dt = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except ValueError:
        raise IntegrityError('Invalid annotation timestamp') from None


def _finite(root, path):
    try:
        result = float(_text(root, path))
    except ValueError:
        raise IntegrityError(f'Invalid numeric annotation: {path}') from None
    if not math.isfinite(result):
        raise IntegrityError(f'Non-finite annotation: {path}')
    return result


def _values(root, path, count):
    node = root.find(path)
    if node is None:
        raise IntegrityError(f'Missing annotation vector: {path}')
    try:
        values = [int(x) for x in (node.text or '').split()]
        declared = int(node.attrib.get('count', str(len(values))))
    except ValueError:
        raise IntegrityError('Invalid annotation vector') from None
    if len(values) != count or declared != count:
        raise IntegrityError('Valid-sample vector count does not equal linesPerBurst')
    return values


def _burst_overlap_diagnostics(starts, masks, interval):
    """Intersect valid row cells in one SAFE's shared time/range grid.

    This measures annotation support only, without reading or comparing phase.
    Half-open row cells extend half an azimuth interval around each line centre.
    Rational arithmetic avoids reporting overlap at an exactly touching edge.
    """
    step = Fraction(str(interval))

    def cells(mask, offset):
        first, last = mask
        for row, (lo, hi) in enumerate(zip(first, last)):
            if lo >= 0:
                begin = offset + (Fraction(row) - Fraction(1, 2)) * step
                yield begin, begin + step, lo, hi

    pairs = []
    for index in range(len(starts) - 1):
        delta = starts[index + 1] - starts[index]
        offset = Fraction(delta.days * 86400 + delta.seconds) + Fraction(delta.microseconds, 1000000)
        left_cells = iter(cells(masks[index], Fraction(0)))
        right_cells = iter(cells(masks[index + 1], offset))
        left, right = next(left_cells, None), next(right_cells, None)
        common_time, support = Fraction(0), Fraction(0)
        max_range = 0
        while left is not None and right is not None:
            duration = min(left[1], right[1]) - max(left[0], right[0])
            samples = min(left[3], right[3]) - max(left[2], right[2]) + 1
            if duration > 0 and samples > 0:
                common_time += duration
                support += duration * samples
                max_range = max(max_range, samples)
            left_end, right_end = left[1], right[1]
            if left_end <= right_end:
                left = next(left_cells, None)
            if right_end <= left_end:
                right = next(right_cells, None)
        pairs.append({
            'left_burst_index': index, 'right_burst_index': index + 1,
            'has_common_valid_support': support > 0,
            'common_azimuth_seconds': float(common_time),
            'equivalent_azimuth_lines': float(common_time / step),
            'max_common_range_samples': max_range,
            'common_support_sample_seconds': float(support),
        })
    present = all(pair['has_common_valid_support'] for pair in pairs) if pairs else None
    return {
        'status': ('NOT_APPLICABLE_SINGLE_BURST' if not pairs else
                   'COMMON_VALID_SUPPORT_PRESENT' if present else 'COMMON_VALID_SUPPORT_MISSING'),
        'scope': 'ANNOTATION_TIME_RANGE_SUPPORT_ONLY',
        'all_adjacent_pairs_have_common_valid_support': present,
        'pairs': pairs,
        'limitations': [
            'Support uses annotated row cells and the shared range-sample grid within one SAFE.',
            'Positive support is not a phase, spatial continuity, AOI coverage or ESD validation.',
            'No minimum overlap threshold for a SAR processor was applied.',
        ],
    }


def _annotation(root, expected: Scene | None, expected_bursts: list[Scene] | None = None):
    if root.tag != 'product':
        raise IntegrityError('Expected a Sentinel-1 product annotation')
    identity = {k: _text(root, 'adsHeader/' + k) for k in
                ('missionId', 'productType', 'polarisation', 'mode', 'swath', 'absoluteOrbitNumber')}
    if identity['productType'] != 'SLC' or identity['mode'] != 'IW':
        raise IntegrityError('Not IW SLC annotation; GRD/detected images cannot substitute complex SLC')
    if not re.fullmatch(r'S1[ABCD]', identity['missionId']) or not re.fullmatch(r'IW[123]', identity['swath']):
        raise IntegrityError('Unsupported mission/swath annotation')
    if expected is not None:
        required = {'missionId': 'S1' + expected.platform[-1], 'productType': 'SLC',
                    'polarisation': expected.polarization, 'mode': 'IW',
                    'swath': expected.subswath, 'absoluteOrbitNumber': str(expected.absolute_orbit)}
        if identity != required:
            raise IntegrityError('SAFE annotation identity does not match selected catalogue burst')
    width = _integer(root, 'imageAnnotation/imageInformation/numberOfSamples')
    height = _integer(root, 'imageAnnotation/imageInformation/numberOfLines')
    lines = _integer(root, 'swathTiming/linesPerBurst')
    samples = _integer(root, 'swathTiming/samplesPerBurst')
    burst_count = len(expected_bursts) if expected_bursts is not None else 1
    if min(width, height, lines, samples) <= 0 or width != samples or height != lines * burst_count:
        raise IntegrityError('SAFE dimensions are inconsistent with its burst count')
    if expected is not None and expected.samples_per_burst is not None and width != expected.samples_per_burst:
        raise IntegrityError('TIFF/annotation width does not match catalogue samplesPerBurst')
    burst_list = root.find('swathTiming/burstList')
    bursts = burst_list.findall('burst') if burst_list is not None else []
    if burst_list is None or len(bursts) != burst_count or burst_list.attrib.get('count') != str(burst_count):
        if expected_bursts is None:
            raise IntegrityError('This validator requires exactly one burst; use multi-burst validation for assembled SAFE')
        raise IntegrityError('SAFE burst count does not match the expected ordered burst set')
    dt = _finite(root, 'imageAnnotation/imageInformation/azimuthTimeInterval')
    if dt <= 0:
        raise IntegrityError('Invalid azimuth time interval')
    burst_reports = []
    locations = []
    total_valid_pixels = 0
    starts = []
    masks = []
    for index, burst in enumerate(bursts):
        first = _values(burst, 'firstValidSample', lines)
        last = _values(burst, 'lastValidSample', lines)
        good_rows = []
        valid_pixels = 0
        for row, (lo, hi) in enumerate(zip(first, last)):
            if lo == hi == -1:
                continue
            if not 0 <= lo <= hi < samples:
                raise IntegrityError('Invalid firstValidSample/lastValidSample bounds')
            good_rows.append(row); valid_pixels += hi - lo + 1
        if not good_rows:
            raise IntegrityError('Burst has no valid-sample support')
        start = _utc(_text(burst, 'azimuthTime'))
        starts.append(start)
        masks.append((first, last))
        rows = sorted({good_rows[0], good_rows[len(good_rows) // 2], good_rows[-1]})
        locations.extend((index * lines + row, col) for row in rows
                         for col in sorted({first[row], (first[row] + last[row]) // 2, last[row]}))
        burst_reports.append({'index': index, 'azimuth_start_utc': start.isoformat(),
                              'valid_sample_count': valid_pixels, 'valid_line_count': len(good_rows)})
        total_valid_pixels += valid_pixels
    if any(right <= left for left, right in zip(starts, starts[1:])):
        raise IntegrityError('SAFE bursts are not in strictly increasing azimuth-time order')
    start = starts[0]
    header_start = _utc(_text(root, 'adsHeader/startTime'))
    header_stop = _utc(_text(root, 'adsHeader/stopTime'))
    if header_stop < header_start or abs((header_start - start).total_seconds()) > 1:
        raise IntegrityError('Burst and header start/stop times disagree')
    if abs((header_stop - starts[-1]).total_seconds() - (lines - 1) * dt) > 1:
        raise IntegrityError('Header stopTime disagrees with burst line timing')
    if expected_bursts is not None:
        if len({s.granule_id for s in expected_bursts}) != burst_count or len({s.full_burst_id for s in expected_bursts}) != burst_count:
            raise IntegrityError('Expected burst and full burst IDs must be unique')
        common = {(s.platform, s.polarization, s.acquisition_mode, s.subswath,
                   s.absolute_orbit, s.relative_orbit, s.direction) for s in expected_bursts}
        if len(common) != 1:
            raise IntegrityError('Expected bursts do not form one same-track, same-swath, co-polarized set')
        widths = {s.samples_per_burst for s in expected_bursts if s.samples_per_burst is not None}
        if widths and (len(widths) != 1 or width not in widths):
            raise IntegrityError('TIFF/annotation width does not match catalogue samplesPerBurst')
        burst_numbers = []
        for scene, actual_start in zip(expected_bursts, starts):
            match = re.fullmatch(r'S1_(\d+)_(IW[123])_(\d{8}T\d{6})_(VV|VH|HH|HV)_[A-Fa-f0-9]{4}-BURST', scene.granule_id)
            full_match = re.fullmatch(r'(\d{3})_(\d+)_(IW[123])', scene.full_burst_id or '')
            if not match or not full_match:
                raise IntegrityError('Invalid expected burst ID')
            if (match[1] != full_match[2] or match[2] != full_match[3] or match[2] != scene.subswath
                    or match[4] != scene.polarization or not 1 <= int(full_match[1]) <= 175):
                raise IntegrityError('Expected granule and full burst identities disagree')
            burst_numbers.append(int(match[1]))
            nominal = datetime.strptime(match[3], '%Y%m%dT%H%M%S').replace(tzinfo=timezone.utc)
            if not 0 <= (actual_start - nominal).total_seconds() < 1.000001:
                raise IntegrityError('SAFE burst time/order does not match requested burst IDs')
            elapsed = (scene.acquired_at - actual_start).total_seconds()
            if not -1 <= elapsed <= lines * dt + 1:
                raise IntegrityError('Catalogue startTime lies outside burst timing support')
        if any(right != left + 1 for left, right in zip(burst_numbers, burst_numbers[1:])):
            raise IntegrityError('Expected full burst sequence is not contiguous and ordered')
    elif expected is not None:
        # Provider acquired_at can be the first valid line, not the padded burst start.
        match = re.fullmatch(r'S1_\d+_IW[123]_(\d{8}T\d{6})_(?:VV|VH|HH|HV)_[A-Fa-f0-9]{4}-BURST', expected.granule_id)
        if not match:
            raise IntegrityError('Invalid expected burst ID')
        nominal = datetime.strptime(match[1], '%Y%m%dT%H%M%S').replace(tzinfo=timezone.utc)
        if not 0 <= (start - nominal).total_seconds() < 1.000001:
            raise IntegrityError('SAFE burst time does not match requested burst ID')
        elapsed = (expected.acquired_at - start).total_seconds()
        if not -1 <= elapsed <= lines * dt + 1:
            raise IntegrityError('Catalogue startTime lies outside burst timing support')
    points = root.findall('geolocationGrid/geolocationGridPointList/geolocationGridPoint')
    point_list = root.find('geolocationGrid/geolocationGridPointList')
    if not points or point_list.attrib.get('count') != str(len(points)):
        raise IntegrityError('Missing or inconsistent geolocation grid')
    for point in points:
        lat, lon = _finite(point, 'latitude'), _finite(point, 'longitude')
        if not -90 <= lat <= 90 or not -180 <= lon <= 180:
            raise IntegrityError('Geolocation coordinate outside geographic bounds')
        _finite(point, 'height')
        line, pixel = _finite(point, 'line'), _finite(point, 'pixel')
        # Sentinel-1 SLC geolocation grids may place their final tie point at
        # the end boundary of the last burst (line == numberOfLines).
        if not 0 <= line <= height or not 0 <= pixel < width:
            raise IntegrityError('Geolocation grid point lies outside assembled image bounds')
    return {'identity': identity, 'width': width, 'height': height,
            'azimuth_start_utc': start.isoformat(), 'valid_sample_count': total_valid_pixels,
            'valid_line_count': sum(b['valid_line_count'] for b in burst_reports),
            'burst_count': burst_count, 'bursts': burst_reports,
            'geolocation_grid_points': len(points),
            'burst_overlap_diagnostics': _burst_overlap_diagnostics(starts, masks, dt)}, locations


def inspect_complex_tiff(path: Path, width: int, height: int, locations: list[tuple[int, int]]):
    require_io_dependencies()
    import tifffile
    if path.is_symlink():
        raise IntegrityError('Symlink TIFF refused')
    size = path.stat().st_size
    try:
        with tifffile.TiffFile(path) as tf:
            if len(tf.pages) != 1:
                raise IntegrityError('Expected one complex TIFF image')
            page = tf.pages[0]
            if page.imagewidth != width or page.imagelength != height or page.samplesperpixel != 1:
                raise IntegrityError('TIFF dimensions/bands disagree with annotation')
            sampleformat, bits = int(page.sampleformat), int(page.bitspersample)
            if (sampleformat, bits) not in {(5, 32), (6, 64), (6, 128)}:
                raise IntegrityError('TIFF samples are not supported complex I/Q data')
            if page.is_tiled or int(page.compression) != 1 or int(page.predictor) != 1:
                raise IntegrityError('Unsupported TIFF layout: this validator requires uncompressed strips')
            rows = int(page.rowsperstrip)
            if rows <= 0:
                raise IntegrityError('Invalid TIFF rowsPerStrip')
            offsets, counts = list(page.dataoffsets), list(page.databytecounts)
            if len(offsets) != (height + rows - 1) // rows or len(counts) != len(offsets):
                raise IntegrityError('TIFF strip count does not cover the declared image')
            bpp = bits // 8
            for i, (offset, count) in enumerate(zip(offsets, counts)):
                required = min(rows, height - i * rows) * width * bpp
                if offset < 8 or count != required or offset + count > size:
                    raise IntegrityError('Truncated TIFF or inconsistent strip byte ranges')
            ordered = sorted(zip(offsets, counts))
            if any(a + n > b for (a, n), (b, _) in zip(ordered, ordered[1:])):
                raise IntegrityError('Overlapping TIFF strips')
            format_code = {32: 'hh', 64: 'ff', 128: 'dd'}[bits]
            nonzero = 0
            with path.open('rb') as stream:
                for row, col in locations:
                    if not (0 <= row < height and 0 <= col < width):
                        raise IntegrityError('Sample inspection location outside raster')
                    byte = offsets[row // rows] + ((row % rows) * width + col) * bpp
                    stream.seek(byte)
                    iq = struct.unpack(tf.byteorder + format_code, stream.read(bpp))
                    if not all(math.isfinite(float(x)) for x in iq):
                        raise IntegrityError('Non-finite complex sample in validated support')
                    nonzero += any(x != 0 for x in iq)
            return {'sample_format': sampleformat, 'bits_per_complex_sample': bits,
                    'width': width, 'height': height, 'strips_checked': len(offsets),
                    'complex_samples_spot_read': len(locations), 'nonzero_spot_samples': nonzero,
                    'full_raster_decoded': False}
    except IntegrityError:
        raise
    except Exception:
        raise IntegrityError('Cannot parse/decode TIFF structure') from None


def _validate_safe(root: Path, expected: Scene | None = None, *, expected_bursts: list[Scene] | None = None,
                   settings: DownloadSettings | None = None):
    from .path_safety import windows_extended_path
    # Preserve ordinary short paths for callers while supporting long SAFE roots.
    if os.name == "nt" and not root.is_symlink():
        extended = windows_extended_path(root)
        if len(str(root.absolute())) >= 200 or any(
            len(os.path.join(base, name)) > 259
            for base, dirs, files in os.walk(extended, followlinks=False)
            for name in dirs + files
        ):
            root = extended
    settings = settings or DownloadSettings()
    require_io_dependencies()
    if root.is_symlink() or not root.is_dir() or not root.name.endswith('.SAFE'):
        raise IntegrityError('Expected a real .SAFE directory, not a symlink')
    root = root.resolve()
    all_files = []
    for f in root.rglob('*'):
        if f.is_symlink():
            raise IntegrityError('Symlinks are not allowed inside SAFE')
        if f.is_file():
            all_files.append(f)
        if len(all_files) > settings.max_zip_members:
            raise IntegrityError('Too many SAFE files')
    total = sum(p.stat().st_size for p in all_files)
    if total > settings.max_unpacked_bytes:
        raise IntegrityError('SAFE exceeds validation size bound')
    manifest = _xml(root / 'manifest.safe', settings.max_xml_bytes)
    if manifest.tag != 'XFDU':
        raise IntegrityError('manifest.safe is not XFDU')
    referenced = set()
    checksums = 0
    for obj in manifest.findall('.//dataObject'):
        stream = obj.find('byteStream')
        if stream is None:
            raise IntegrityError('Manifest dataObject has no byteStream')
        location = stream.find('fileLocation')
        if location is None:
            raise IntegrityError('Manifest byteStream has no fileLocation')
        href = location.attrib.get('href', '')
        if urlsplit(href).scheme or urlsplit(href).netloc:
            raise IntegrityError('External manifest file reference refused')
        href = unquote(href)
        while href.startswith('./'):
            href = href[2:]
        rel = str(safe_member(href))
        file = root / rel
        if file.is_symlink() or not file.is_file() or not file.resolve().is_relative_to(root):
            raise IntegrityError('Manifest references a missing or unsafe file')
        referenced.add(rel)
        declared = stream.attrib.get('size')
        if declared:
            try:
                size = int(declared)
            except ValueError:
                raise IntegrityError('Invalid manifest byteStream size') from None
            if size != file.stat().st_size:
                raise IntegrityError('Manifest file size mismatch')
        checksum = stream.find('checksum')
        if checksum is not None and checksum.text and checksum.text.strip():
            algorithm = checksum.attrib.get('checksumName', '').lower().replace('-', '')
            if algorithm not in {'md5', 'sha256'}:
                raise IntegrityError('Unsupported manifest checksum algorithm')
            digest = hashlib.new(algorithm)
            with file.open('rb') as f:
                for block in iter(lambda: f.read(1024**2), b''):
                    digest.update(block)
            if digest.hexdigest() != checksum.text.strip().lower():
                raise IntegrityError('Manifest checksum mismatch')
            checksums += 1
    measured = sorted((root / 'measurement').glob('*.tif*'))
    if len(measured) != 1:
        raise IntegrityError('SAFE validator requires exactly one measurement TIFF for this swath/polarization')
    tiff = measured[0]
    annotation_file = root / 'annotation' / (tiff.stem + '.xml')
    for path in (tiff, annotation_file):
        if path.relative_to(root).as_posix() not in referenced:
            raise IntegrityError('Measurement/product annotation is not referenced in manifest')
    annotation = _xml(annotation_file, settings.max_xml_bytes)
    if expected_bursts is not None:
        if not expected_bursts:
            raise IntegrityError('Expected burst sequence cannot be empty')
        expected = expected_bursts[0]
    product, locations = _annotation(annotation, expected, expected_bursts)
    aux_checked = []
    for kind in ('calibration', 'noise'):
        f = root / 'annotation' / 'calibration' / f'{kind}-{tiff.stem}.xml'
        if f.relative_to(root).as_posix() not in referenced:
            raise IntegrityError('Missing manifest reference for calibration/noise annotation')
        aux = _xml(f, settings.max_xml_bytes)
        if aux.tag != kind:
            raise IntegrityError('Wrong auxiliary annotation type')
        for key in ('missionId', 'swath', 'polarisation'):
            if _text(aux, 'adsHeader/' + key) != product['identity'][key]:
                raise IntegrityError('Auxiliary annotation identity mismatch')
        aux_checked.append(kind)
    if expected is not None:
        directions = [n.text.strip().upper() for n in manifest.findall('.//pass') if n.text]
        paths = [n.text.strip() for n in manifest.findall('.//relativeOrbitNumber') if n.text]
        if not directions or any(x != expected.direction for x in directions):
            raise IntegrityError('Manifest orbit direction disagrees with catalogue')
        try:
            if not paths or any(int(x) != expected.relative_orbit for x in paths):
                raise IntegrityError('Manifest relative orbit disagrees with catalogue')
        except ValueError:
            raise IntegrityError('Invalid manifest relative orbit') from None
    raster = inspect_complex_tiff(tiff, product['width'], product['height'], locations)
    artifacts = [{'path': str(f.relative_to(root)), 'bytes': f.stat().st_size, 'sha256': file_sha256(f)}
                 for f in sorted(all_files)]
    return {'status': 'MULTI_BURST_SAFE_STRUCTURALLY_VALIDATED' if expected_bursts is not None else 'SINGLE_BURST_SAFE_STRUCTURALLY_VALIDATED',
            'scientific_readiness': 'NOT_VALIDATED', 'expected_identity_checked': expected is not None,
            'safe_name': root.name, 'safe_bytes': total, 'files': artifacts,
            'manifest_references_checked': len(referenced), 'manifest_checksums_checked': checksums,
            'auxiliary_headers_checked': aux_checked, 'annotation': product, 'tiff': raster,
            'limitations': ['No co-registration, coherence, interferogram or deformation was computed.',
                           'No comparison of every complex sample against the parent SLC.',
                           'XML checks are structural/semantic, not full ESA XSD conformance.',
                           'Calibration/noise headers checked; vector values not scientifically validated.',
                           'Geolocation grid checked, not valid-sample coverage projected to AOI.',
                           'Structural checks do not establish a complete epoch/stack or ESD overlap.']}


def validate_safe(root: Path, expected: Scene | None = None, *, settings: DownloadSettings | None = None):
    """Validate one-burst SAFE; kept as the strict single-burst public entry point."""
    return _validate_safe(root, expected, settings=settings)


def validate_multiburst_safe(root: Path, expected_bursts: list[Scene], *, settings: DownloadSettings | None = None):
    """Structurally validate an assembled SAFE against an explicit ordered burst set.

    This does not compare image values against the parent SLC or establish scientific readiness.
    """
    if len(expected_bursts) < 2:
        raise IntegrityError('Multi-burst SAFE validation requires at least two expected bursts')
    return _validate_safe(root, expected_bursts=expected_bursts, settings=settings)


def validate_multiburst_pair(reference_root: Path, secondary_root: Path,
                             reference_bursts: list[Scene], secondary_bursts: list[Scene], *,
                             settings: DownloadSettings | None = None):
    """Validate two assembled SAFEs against a prepared same-track burst pair.

    Both SAFE files are checked independently before their shared layout and ordering are
    reported. This does not assess phase, ESD, coregistration, or InSAR suitability.
    """
    if len(reference_bursts) < 2 or len(secondary_bursts) < 2:
        raise IntegrityError('Both sides of a multi-burst pair require at least two expected bursts')
    ref_ids = [scene.full_burst_id for scene in reference_bursts]
    sec_ids = [scene.full_burst_id for scene in secondary_bursts]
    if ref_ids != sec_ids:
        raise IntegrityError('Reference and secondary full burst IDs/order do not match')
    ref_common = {(s.direction, s.relative_orbit, s.subswath, s.polarization) for s in reference_bursts}
    sec_common = {(s.direction, s.relative_orbit, s.subswath, s.polarization) for s in secondary_bursts}
    if len(ref_common) != 1 or ref_common != sec_common:
        raise IntegrityError('Reference and secondary do not share one direction, track, swath and polarization')
    if max(s.acquired_at for s in reference_bursts) >= min(s.acquired_at for s in secondary_bursts):
        raise IntegrityError('All reference bursts must precede all secondary bursts')
    settings = settings or DownloadSettings()
    reference = validate_multiburst_safe(reference_root, reference_bursts, settings=settings)
    secondary = validate_multiburst_safe(secondary_root, secondary_bursts, settings=settings)
    for field in ('productType', 'polarisation', 'mode', 'swath'):
        if reference['annotation']['identity'][field] != secondary['annotation']['identity'][field]:
            raise IntegrityError(f'Reference and secondary SAFE {field} identities do not match')
    return {
        'status': 'MULTIBURST_PAIR_STRUCTURALLY_VALIDATED_NOT_INSAR_READY',
        'scientific_readiness': 'NOT_VALIDATED',
        'same_ordered_full_burst_ids': ref_ids,
        'direction': reference_bursts[0].direction,
        'relative_orbit': reference_bursts[0].relative_orbit,
        'subswath': reference_bursts[0].subswath,
        'polarization': reference_bursts[0].polarization,
        'reference_platform': reference_bursts[0].platform,
        'secondary_platform': secondary_bursts[0].platform,
        'same_platform': reference_bursts[0].platform == secondary_bursts[0].platform,
        'reference': reference,
        'secondary': secondary,
        'limitations': [
            'No parent-SLC sample equality or cross-slice spatial continuity was checked.',
            'No valid-sample support was projected onto the AOI.',
            'No phase overlap, ESD, coregistration, interferogram or deformation was computed.',
        ],
    }


def extract_and_validate(archive: Path, output: Path, expected: Scene, settings: DownloadSettings):
    """Extract only to a new private staging directory; publish after validation.

    The cached ZIP remains intact. ZIP corruption and failed validation never leave
    a completed SAFE at the target. Existing user files are never overwritten.
    """
    from .path_safety import windows_extended_path
    if os.name == "nt":
        # Inspect names only. Use the extended namespace for the entire
        # extraction when either staging or publication would exceed MAX_PATH.
        try:
            with zipfile.ZipFile(archive) as names:
                longest = max((len(i.filename) for i in names.infolist()), default=0)
        except (zipfile.BadZipFile, OSError):
            raise IntegrityError('ZIP extraction failed; no SAFE completion is published') from None
        stage_parent = output.parent / ("b-" + "0" * 16)
        if max(len(str(output.absolute())), len(str(stage_parent.absolute()))) + longest + 2 > 259:
            output = windows_extended_path(output)
    require_io_dependencies()
    if output.is_symlink() or output.exists():
        raise IntegrityError('SAFE output already exists; verify its receipt or use a new output')
    output.parent.mkdir(parents=True, exist_ok=True)
    # Create with inherited parent ACLs. tempfile.mkdtemp can create a
    # directory inaccessible to this sandboxed Windows process. Keep the
    # random staging name short too: nested SAFE members can otherwise exceed
    # the legacy Windows path limit before validation has a chance to run.
    staging = output.parent / f'b-{uuid.uuid4().hex[:16]}'
    staging.mkdir()
    try:
        with zipfile.ZipFile(archive) as z:
            items = z.infolist()
            if not items or len(items) > settings.max_zip_members:
                raise IntegrityError('Empty ZIP or too many ZIP members')
            paths, seen, roots = [], set(), set()
            for entry in items:
                rel = safe_member(entry.filename)
                casekey = str(rel).casefold()
                if casekey in seen:
                    raise IntegrityError('Duplicate/case-colliding ZIP entry')
                seen.add(casekey); roots.add(rel.parts[0])
                mode = (entry.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(mode) or (stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)):
                    raise IntegrityError('ZIP contains a symlink or special file')
                if entry.flag_bits & 1 or entry.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                    raise IntegrityError('Encrypted or unsupported ZIP compression')
                if entry.file_size < 0 or entry.compress_size < 0:
                    raise IntegrityError('Invalid ZIP sizes')
                paths.append(rel)
            _check_extraction_path_lengths(staging, paths, output)
            if len(roots) != 1 or not next(iter(roots)).endswith('.SAFE'):
                raise IntegrityError('ZIP must contain exactly one .SAFE root')
            safe_name = next(iter(roots))
            if f'{safe_name}/manifest.safe' not in {str(p) for p in paths}:
                raise IntegrityError('ZIP has no SAFE manifest')
            unpacked = sum(i.file_size for i in items)
            if unpacked > settings.max_unpacked_bytes:
                raise IntegrityError('ZIP exceeds configured uncompressed-size bound')
            # Free space is a filesystem property; inspect the already-known
            # output parent rather than the private staging directory. Some
            # restricted Windows environments deny volume queries on that
            # newly-created temporary directory.
            check_disk(staging.parent, unpacked, settings.reserve_free_bytes)
            actual = 0
            for entry, rel in zip(items, paths):
                destination = staging / str(rel)
                if entry.is_dir():
                    destination.mkdir(parents=True, exist_ok=True); continue
                if str(rel).lower().endswith(('.xml', '.safe')) and entry.file_size > settings.max_xml_bytes:
                    raise IntegrityError('Oversized XML member')
                destination.parent.mkdir(parents=True, exist_ok=True)
                with z.open(entry) as src, destination.open('xb') as dst:
                    written = 0
                    for block in iter(lambda: src.read(1024**2), b''):
                        actual += len(block); written += len(block)
                        if actual > settings.max_unpacked_bytes or written > entry.file_size:
                            raise IntegrityError('Unpacked bytes exceed archive declarations/limits')
                        check_disk(staging.parent, len(block), settings.reserve_free_bytes)
                        dst.write(block)
                if written != entry.file_size:
                    raise IntegrityError('Truncated ZIP member')
            report = validate_safe(staging / safe_name, expected, settings=settings)
            # output is an acquisition wrapper; the original provider SAFE name stays unchanged.
            staging.rename(output)
            report['safe_path'] = str((output / safe_name).resolve())
            return report
    except IntegrityError:
        raise
    except (zipfile.BadZipFile, RuntimeError, EOFError, OSError):
        raise IntegrityError('ZIP extraction failed; no SAFE completion is published') from None
    finally:
        if staging.exists():
            shutil.rmtree(staging)
