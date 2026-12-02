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
    _finite, _integer, _text, _utc, _values, _xml, validate_multiburst_pair,
)
from .transfer import IntegrityError, file_sha256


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


def _annotation_support(root, samples, projector):
    bursts = root.findall('swathTiming/burstList/burst')
    origin = _utc(_text(bursts[0], 'azimuthTime'))
    step = _finite(root, 'imageAnnotation/imageInformation/azimuthTimeInterval')
    lines = _integer(root, 'swathTiming/linesPerBurst')
    coordinates, located = _locate(samples, _grid_triangles(root, projector, origin))
    counts = np.zeros(len(samples), dtype=np.uint32)
    per_burst = []
    for burst in bursts:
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
        counts[selected[valid]] += 1
        per_burst.append(int(valid.sum()))
    supported = counts > 0
    return {
        'sampled_centres': len(samples), 'located_centres': int(located.sum()),
        'unlocated_centres': int((~located).sum()),
        'valid_support_centres': int(supported.sum()),
        'located_without_valid_support_centres': int((located & ~supported).sum()),
        'valid_support_sample_fraction': float(supported.mean()),
        'per_burst_valid_support_centres': per_burst,
        'multiple_burst_support_centres': int((counts > 1).sum()),
    }, supported


def inspect_multiburst_pair_aoi_support(reference_root, secondary_root, reference_bursts,
                                       secondary_bursts, aoi, *, spacing_m=20, settings=None):
    """Require structural validation, then estimate sampled AOI support offline."""
    settings = settings or DownloadSettings()
    samples, projector, sampling = _sample_aoi(aoi, spacing_m)
    structural = validate_multiburst_pair(reference_root, secondary_root,
                                        reference_bursts, secondary_bursts, settings=settings)
    reports, supported = {}, {}
    for side, directory in [('reference', reference_root), ('secondary', secondary_root)]:
        measurement = next((Path(directory) / 'measurement').glob('*.tif*'))
        annotation = Path(directory) / 'annotation' / (measurement.stem + '.xml')
        reports[side], supported[side] = _annotation_support(
            _xml(annotation, settings.max_xml_bytes), samples, projector)
    common = supported['reference'] & supported['secondary']
    return {
        'status': 'MULTIBURST_PAIR_AOI_SUPPORT_ESTIMATED_NOT_INSAR_READY',
        'scientific_readiness': 'NOT_VALIDATED', 'structural_validation': structural,
        'implementation': {'module': 'insar_monitor.safe_support',
                           'sha256': file_sha256(Path(__file__))},
        'environment': {'python': platform.python_version(),
                        **{name: version(name) for name in ('numpy', 'pyproj', 'shapely')}},
        'aoi_support': {
            'scope': 'SAMPLED_ANNOTATION_GEOLOCATION_ESTIMATE', 'sampling': sampling,
            **reports, 'pair_common_valid_support_centres': int(common.sum()),
            'pair_common_valid_support_sample_fraction': float(common.mean()),
            'method': 'Piecewise affine ground-to-time/range interpolation on fixed grid-cell '
                      'triangles; nearest annotated row/sample cells; no extrapolation.',
            'limitations': [
                'Sampling is not an exact geographic-area coverage or a processor acceptance gate.',
                'Sparse tie-point interpolation accuracy and terrain effects are not independently validated.',
                'Small holes or gaps between sampling centres may be missed; repeat at finer spacing.',
                'No radar samples, parent-SLC equality, phase continuity or ESD were compared.',
            ],
        },
    }
