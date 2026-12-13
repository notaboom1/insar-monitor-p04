"""Bounded annotation-based AOI sampling; not a geographic or science gate."""
from __future__ import annotations

import math
import platform
from importlib.metadata import version
from pathlib import Path

import numpy as np
from pyproj import CRS, Transformer
from shapely import contains_xy
from shapely.geometry import Polygon, mapping
from shapely.ops import transform, unary_union

from .aoi import parse_aoi
from .download_config import DownloadSettings
from .safe_validation import (
    _finite, _integer, _text, _utc, _values, _xml, inspect_complex_tiff,
    validate_multiburst_pair, validate_multiburst_safe,
)
from .transfer import IntegrityError, file_sha256
from .path_safety import is_junction


def _sample_aoi(aoi, spacing_m):
    if (isinstance(spacing_m, bool) or not isinstance(spacing_m, (int, float))
            or not math.isfinite(spacing_m) or not 0 < spacing_m <= 1000):
        raise ValueError('AOI sampling spacing must be finite, positive and <=1000 metres')
    geometry = parse_aoi(aoi)
    centre = geometry.centroid
    crs = CRS.from_proj4(
        f'+proj=aeqd +lat_0={centre.y} +lon_0={centre.x} +datum=WGS84 +units=m')
    projector = Transformer.from_crs(4326, crs, always_xy=True)
    projected = transform(projector.transform, geometry)
    west, south, east, north = projected.bounds
    nx, ny = math.ceil((east - west) / spacing_m), math.ceil((north - south) / spacing_m)
    if nx * ny > 250000:
        raise ValueError('AOI sampling exceeds 250000 bounding-box cells; increase spacing')
    x, y = np.meshgrid(west + (np.arange(nx) + 0.5) * spacing_m,
                       south + (np.arange(ny) + 0.5) * spacing_m)
    inside = contains_xy(projected, x, y)
    samples = np.column_stack((x[inside], y[inside]))
    if not len(samples):
        raise ValueError('AOI contains no sampling centres; decrease spacing')
    return samples, projector, {
        'spacing_m': spacing_m, 'projected_crs': crs.to_string(),
        'projected_grid_origin_m': [west, south], 'bounding_grid_cells_xy': [nx, ny],
        'sampled_aoi_centres': len(samples), 'aoi_area_projected_m2': projected.area,
        'aoi_wgs84': mapping(geometry),
        'sampling_rule': 'Regular grid centres strictly inside the projected AOI; holes excluded.',
    }


def _grid_triangles(root, projector, origin):
    point_list = root.find('geolocationGrid/geolocationGridPointList')
    points = [] if point_list is None else point_list.findall('geolocationGridPoint')
    if not points or len(points) > 4096 or point_list.attrib.get('count') != str(len(points)):
        raise IntegrityError('Missing, oversized or inconsistent geolocation grid')
    rows = {}
    for point in points:
        line, pixel = _integer(point, 'line'), _integer(point, 'pixel')
        lat, lon = _finite(point, 'latitude'), _finite(point, 'longitude')
        if not -90 <= lat <= 90 or not -180 <= lon <= 180:
            raise IntegrityError('Invalid geolocation grid coordinates')
        time = (_utc(_text(point, 'azimuthTime')) - origin).total_seconds()
        x, y = projector.transform(lon, lat)
        if not all(math.isfinite(v) for v in (x, y, time)):
            raise IntegrityError('Cannot project geolocation grid')
        row = rows.setdefault(line, {})
        if pixel in row:
            raise IntegrityError('Duplicate geolocation grid line/pixel')
        row[pixel] = (x, y, time, pixel)
    ordered_rows = [rows[line] for line in sorted(rows)]
    pixels = sorted(ordered_rows[0])
    if len(rows) < 2 or len(pixels) < 2 or any(sorted(row) != pixels for row in ordered_rows):
        raise IntegrityError('AOI inspection requires a rectangular geolocation grid with >=2 rows/columns')
    triangles, polygons, orientation = [], [], None
    for upper, lower in zip(ordered_rows, ordered_rows[1:]):
        if any(lower[pixel][2] <= upper[pixel][2] for pixel in pixels):
            raise IntegrityError('Geolocation grid azimuth times are not increasing within each range column')
        for left, right in zip(pixels, pixels[1:]):
            vertices = np.asarray([upper[left], lower[left], lower[right], upper[right]], dtype=float)
            polygon = Polygon(vertices[:, :2])
            if not polygon.is_valid or polygon.area <= 0:
                raise IntegrityError('Invalid or folded geolocation grid cell')
            polygons.append(polygon)
            for indices in ((0, 1, 2), (0, 2, 3)):
                triangle = vertices[list(indices)]
                determinant = np.linalg.det(triangle[1:, :2] - triangle[0, :2])
                if determinant == 0 or not math.isfinite(determinant):
                    raise IntegrityError('Degenerate geolocation grid triangle')
                sign = determinant > 0
                if orientation is None:
                    orientation = sign
                elif sign != orientation:
                    raise IntegrityError('Geolocation grid changes orientation or folds')
                triangles.append(triangle)
    area_sum = sum(polygon.area for polygon in polygons)
    # Numerical geometry tolerance only, not an SAR acceptance threshold.
    if area_sum - unary_union(polygons).area > area_sum * 1e-9:
        raise IntegrityError('Geolocation grid cells overlap or fold')
    return triangles


def _locate(samples, triangles):
    if len(samples) * len(triangles) > 50000000:
        raise ValueError('AOI/grid inspection exceeds work bound; increase sampling spacing')
    coordinates = np.full((len(samples), 2), np.nan)
    located = np.zeros(len(samples), dtype=bool)
    for triangle in triangles:
        xy = triangle[:, :2]
        candidates = np.flatnonzero(~located & np.all(samples >= xy.min(axis=0), axis=1)
                                   & np.all(samples <= xy.max(axis=0), axis=1))
        if not len(candidates):
            continue
        weights = (samples[candidates] - xy[0]) @ np.linalg.inv(xy[1:] - xy[0])
        barycentric = np.column_stack((1 - weights.sum(axis=1), weights))
        inside = np.all(barycentric >= -1e-10, axis=1)  # floating-point boundary tolerance
        indices = candidates[inside]
        coordinates[indices] = barycentric[inside] @ triangle[:, 2:]
        located[indices] = True
    return coordinates, located


def _annotation_support(root, samples, projector, *, collect_raster_locations=False):
    bursts = root.findall('swathTiming/burstList/burst')
    origin = _utc(_text(bursts[0], 'azimuthTime'))
    step = _finite(root, 'imageAnnotation/imageInformation/azimuthTimeInterval')
    lines = _integer(root, 'swathTiming/linesPerBurst')
    coordinates, located = _locate(samples, _grid_triangles(root, projector, origin))
    counts = np.zeros(len(samples), dtype=np.uint32)
    raster_locations = [None] * len(samples) if collect_raster_locations else None
    per_burst = []
    for burst_index, burst in enumerate(bursts):
        first = np.asarray(_values(burst, 'firstValidSample', lines))
        last = np.asarray(_values(burst, 'lastValidSample', lines))
        offset = (_utc(_text(burst, 'azimuthTime')) - origin).total_seconds()
        selected = np.flatnonzero(located & (coordinates[:, 0] >= offset - step / 2)
                                  & (coordinates[:, 0] < offset + (lines - 0.5) * step))
        rows = np.floor((coordinates[selected, 0] - offset) / step + 0.5).astype(int)
        pixels = np.floor(coordinates[selected, 1] + 0.5).astype(int)
        in_bounds = (rows >= 0) & (rows < lines)
        selected, rows, pixels = selected[in_bounds], rows[in_bounds], pixels[in_bounds]
        valid = (first[rows] >= 0) & (pixels >= first[rows]) & (pixels <= last[rows])
        valid_samples = selected[valid]
        counts[valid_samples] += 1
        if raster_locations is not None:
            for sample_index, row, pixel in zip(valid_samples, rows[valid], pixels[valid]):
                if raster_locations[sample_index] is None:
                    raster_locations[sample_index] = (burst_index * lines + int(row), int(pixel))
        per_burst.append(int(valid.sum()))
    supported = counts > 0
    report = {
        'sampled_centres': len(samples), 'located_centres': int(located.sum()),
        'unlocated_centres': int((~located).sum()),
        'valid_support_centres': int(supported.sum()),
        'located_without_valid_support_centres': int((located & ~supported).sum()),
        'valid_support_sample_fraction': float(supported.mean()),
        'per_burst_valid_support_centres': per_burst,
        'multiple_burst_support_centres': int((counts > 1).sum()),
    }
    if raster_locations is not None:
        return report, supported, raster_locations
    return report, supported


MAX_AOI_COMPLEX_SAMPLE_READS = 50000


def _bounded_aoi_sample_grid(aoi, spacing_m):
    if (isinstance(spacing_m, bool) or not isinstance(spacing_m, (int, float))
            or not math.isfinite(spacing_m) or not 0 < spacing_m <= 1000):
        raise ValueError('AOI sampling spacing must be finite, positive and <=1000 metres')
    requested = float(spacing_m)
    effective = requested
    for _ in range(16):
        try:
            samples, projector, sampling = _sample_aoi(aoi, effective)
        except ValueError as exc:
            message = str(exc)
            if 'bounding-box cells' in message and effective < 1000:
                effective = min(1000.0, effective * 2)
                continue
            if 'no sampling centres' in message and effective > 1:
                effective = max(1.0, effective / 2)
                continue
            raise
        if len(samples) <= MAX_AOI_COMPLEX_SAMPLE_READS:
            sampling['requested_spacing_m'] = requested
            sampling['spacing_adapted_for_sample_read_cap'] = not math.isclose(
                effective, requested, rel_tol=0, abs_tol=1e-12)
            return samples, projector, sampling
        effective = min(1000.0, max(effective + 1, effective *
            math.sqrt(len(samples) / MAX_AOI_COMPLEX_SAMPLE_READS) * 1.02))
    raise ValueError('Cannot produce an AOI sample grid within the bounded complex-pixel read limit')


def _inspect_multiburst_safe_aoi_samples(safe_root, samples, projector, sampling,
                                         structural, settings):
    root = Path(safe_root)
    measurements = sorted(path for path in (root / 'measurement').glob('*')
                          if path.suffix.lower() in {'.tif', '.tiff'})
    if len(measurements) != 1 or measurements[0].is_symlink():
        raise IntegrityError('AOI sample inspection requires exactly one local SAFE measurement TIFF')
    measurement = measurements[0]
    annotation_path = root / 'annotation' / f'{measurement.stem}.xml'
    if annotation_path.is_symlink() or not annotation_path.is_file():
        raise IntegrityError('AOI sample inspection requires the matching local SAFE annotation')
    annotation = _xml(annotation_path, settings.max_xml_bytes)
    report, supported, raster_locations = _annotation_support(
        annotation, samples, projector, collect_raster_locations=True)
    indices = np.flatnonzero(supported)
    locations = [raster_locations[int(index)] for index in indices]
    if any(location is None for location in locations):
        raise IntegrityError('SAFE valid-sample mask has no corresponding measurement pixel')
    raster = inspect_complex_tiff(
        measurement, structural['annotation']['width'], structural['annotation']['height'], locations)
    if raster.get('complex_samples_spot_read') != len(locations):
        raise IntegrityError('SAFE measurement TIFF did not verify every sampled AOI pixel')
    expected_hashes = {str(item['path']).replace('\\', '/'): item['sha256']
                       for item in structural['files']}
    for path in (measurement, annotation_path):
        if path.is_symlink() or is_junction(path) or path.stat().st_size > settings.max_unpacked_bytes:
            raise IntegrityError('SAFE measurement or annotation changed to an unsafe file during AOI inspection')
        relative_path = path.relative_to(root).as_posix()
        if file_sha256(path) != expected_hashes.get(relative_path):
            raise IntegrityError('SAFE measurement or annotation changed during AOI sample inspection')
    report.update({
        'finite_complex_samples_read': len(locations),
        'nonzero_complex_samples_read': raster.get('nonzero_spot_samples', 0),
        'zero_complex_samples_read': len(locations) - raster.get('nonzero_spot_samples', 0),
        'measurement_file': measurement.name,
        'measurement_sha256': expected_hashes[measurement.relative_to(root).as_posix()],
        'annotation_sha256': expected_hashes[annotation_path.relative_to(root).as_posix()],
        'scope': 'SAMPLED_ACTUAL_COMPLEX_IQ_PIXELS_WITHIN_ANNOTATED_VALID_SUPPORT',
    })
    result = {
        'status': 'MULTIBURST_SAFE_AOI_SAMPLE_SUPPORT_CHECKED_NOT_INSAR_READY',
        'scientific_readiness': 'NOT_VALIDATED',
        'structural_validation': structural,
        'implementation': {'module': 'insar_monitor.safe_support',
                           'sha256': file_sha256(Path(__file__))},
        'environment': {'python': platform.python_version(),
                        **{name: version(name) for name in ('numpy', 'pyproj', 'shapely')}},
        'aoi_support': {
            'scope': 'SAMPLED_ANNOTATION_MASK_AND_COMPLEX_PIXEL_CHECK',
            'sampling': sampling, **report,
            'valid_complex_sample_fraction': float(supported.mean()),
            'method': 'Regular WGS84 AOI centres are located by piecewise-affine SAFE geolocation '
                      'triangles, filtered by burst first/lastValidSample masks, then mapped to and '
                      'read from the assembled complex measurement TIFF.',
            'limitations': [
                'This sampled estimate is not exact geographic-area coverage; small holes may be missed.',
                'Sparse geolocation tie-point interpolation and terrain effects are not independently validated.',
                'Finite/zero I/Q reads establish local sample presence only, not phase continuity or correctness.',
                'No parent-SLC sample equality, TOPS debursting, ESD or interferogram was checked.',
            ],
        },
    }
    return result, supported.tolist()


def inspect_multiburst_safe_aoi_support(safe_root, expected_bursts, aoi, *,
                                        spacing_m=20, settings=None):
    """Check sampled AOI support against SAFE masks and actual complex TIFF pixels.

    Ground sample centres are mapped through the SAFE geolocation grid and
    first/last-valid-sample masks. One corresponding complex I/Q sample is
    then read directly from the assembled measurement TIFF for each supported
    centre. This is a bounded coverage estimate, not a full image comparison.
    """
    settings = settings or DownloadSettings()
    samples, projector, sampling = _bounded_aoi_sample_grid(aoi, spacing_m)
    structural = validate_multiburst_safe(safe_root, expected_bursts, settings=settings)
    return _inspect_multiburst_safe_aoi_samples(
        safe_root, samples, projector, sampling, structural, settings)


def inspect_multiburst_stack_aoi_support(safe_roots, expected_bursts_by_epoch, aoi, *,
                                         spacing_m=20, settings=None):
    """Verify actual sampled complex-pixel support in every SAFE epoch of a stack."""
    if (not isinstance(safe_roots, (list, tuple)) or len(safe_roots) < 2
            or not isinstance(expected_bursts_by_epoch, (list, tuple))
            or len(expected_bursts_by_epoch) != len(safe_roots)):
        raise ValueError('Stack AOI support requires at least two SAFE epochs with matching burst lists')
    epochs, masks = [], []
    for index, (safe_root, expected) in enumerate(zip(safe_roots, expected_bursts_by_epoch)):
        report, support = inspect_multiburst_safe_aoi_support(
            safe_root, expected, aoi, spacing_m=spacing_m, settings=settings)
        epochs.append({'epoch_index': index, 'safe_path': str(Path(safe_root).resolve()),
                       'aoi_support': report['aoi_support']})
        masks.append(support)
    if len({len(mask) for mask in masks}) != 1:
        raise IntegrityError('AOI sampling grid changed while checking the SAFE stack')
    common = [all(mask[index] for mask in masks) for index in range(len(masks[0]))]
    return {
        'status': 'MULTIBURST_STACK_AOI_SAMPLE_SUPPORT_CHECKED_NOT_INSAR_READY',
        'scientific_readiness': 'NOT_VALIDATED',
        'sampling': epochs[0]['aoi_support']['sampling'],
        'epoch_count': len(epochs), 'epochs': epochs,
        'common_valid_support_centres': sum(common),
        'common_valid_support_sample_fraction': sum(common) / len(common),
        'method': 'Intersection of actual finite complex-I/Q samples at identical sampled AOI centres across every epoch.',
        'limitations': [
            'Sampled support is an estimate, not exact AOI area coverage or scientific acceptance.',
            'No parent-SLC equality, phase continuity, ESD, coregistration or interferogram was checked.',
        ],
    }


def inspect_multiburst_pair_aoi_support(reference_root, secondary_root, reference_bursts,
                                       secondary_bursts, aoi, *, spacing_m=20, settings=None):
    """Require structural validation, then estimate sampled AOI support offline."""
    settings = settings or DownloadSettings()
    samples, projector, sampling = _bounded_aoi_sample_grid(aoi, spacing_m)
    structural = validate_multiburst_pair(reference_root, secondary_root,
                                        reference_bursts, secondary_bursts, settings=settings)
    reports, supported = {}, {}
    for side, directory, expected in (
            ('reference', reference_root, reference_bursts),
            ('secondary', secondary_root, secondary_bursts)):
        reports[side], supported[side] = _inspect_multiburst_safe_aoi_samples(
            directory, samples, projector, sampling, structural[side], settings)
    # The per-SAFE inspector returns Python lists; normalize them before
    # intersecting so this works for its actual return type as well as arrays.
    reference_support = np.asarray(supported['reference'], dtype=bool)
    secondary_support = np.asarray(supported['secondary'], dtype=bool)
    if reference_support.shape != secondary_support.shape:
        raise IntegrityError('AOI sampling grid changed while checking the SAFE pair')
    common = reference_support & secondary_support
    return {
        'status': 'MULTIBURST_PAIR_AOI_SUPPORT_ESTIMATED_NOT_INSAR_READY',
        'scientific_readiness': 'NOT_VALIDATED', 'structural_validation': structural,
        'implementation': {'module': 'insar_monitor.safe_support',
                           'sha256': file_sha256(Path(__file__))},
        'environment': {'python': platform.python_version(),
                        **{name: version(name) for name in ('numpy', 'pyproj', 'shapely')}},
        'aoi_support': {
            'scope': 'SAMPLED_ANNOTATION_MASK_AND_COMPLEX_PIXEL_CHECK', 'sampling': sampling,
            **reports, 'pair_common_valid_support_centres': int(common.sum()),
            'pair_common_valid_support_sample_fraction': float(common.mean()),
            'method': 'Piecewise-affine SAFE geolocation interpolation, per-burst valid-range '
                      'masking, and direct finite complex-I/Q reads at supported AOI centres.',
            'limitations': [
                'Sampling is not an exact geographic-area coverage or a processor acceptance gate.',
                'Sparse tie-point interpolation accuracy and terrain effects are not independently validated.',
                'Small holes or gaps between sampling centres may be missed; repeat at finer spacing.',
                'Finite/zero I/Q reads establish local sample presence only, not parent-SLC equality, phase continuity or ESD.',
            ],
        },
    }
