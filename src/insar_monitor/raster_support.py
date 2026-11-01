"""Bounded pixel-centre AOI membership; not physical SAR support validation."""
from __future__ import annotations

import math

import numpy as np
from pyproj import CRS, Transformer
from shapely import contains_xy

from .aoi import parse_aoi


def aoi_pixel_centre_mask(aoi, raster_shape, geotransform, raster_crs):
    """Test affine raster pixel centres strictly inside the WGS84 AOI.

    All six GDAL affine coefficients are used, including rotation. Polygon and
    hole boundaries are excluded. No epsilon buffer, repair or extrapolation is
    applied. This is geometric membership, not phase or geolocation accuracy.
    """
    if (not isinstance(raster_shape, (tuple, list)) or len(raster_shape) != 2
            or any(type(v) is not int or v <= 0 for v in raster_shape)
            or math.prod(raster_shape) > 16_000_000 or raster_shape[1] > 131072):
        raise ValueError('Invalid or oversized raster shape')
    if (not isinstance(geotransform, (tuple, list)) or len(geotransform) != 6
            or any(isinstance(v, bool) or not isinstance(v, (int, float))
                   or not math.isfinite(v) for v in geotransform)):
        raise ValueError('Expected six finite affine coefficients')
    gt = tuple(float(v) for v in geotransform)
    determinant = gt[1]*gt[5] - gt[2]*gt[4]
    if not math.isfinite(determinant) or determinant == 0:
        raise ValueError('Degenerate raster affine transform')
    try:
        crs = CRS.from_user_input(raster_crs)
        if not (crs.is_projected or crs.is_geographic):
            raise ValueError('Raster CRS must be projected or geographic')
        transformer = Transformer.from_crs(crs, 4326, always_xy=True)
    except Exception as exc:
        raise ValueError('Invalid raster CRS') from exc
    polygon = parse_aoi(aoi)
    height, width = raster_shape
    mask = np.zeros((height, width), dtype=bool)
    columns = np.arange(width, dtype=float)[None, :] + .5
    block_rows = max(1, min(256, 1_000_000 // width))
    for start in range(0, height, block_rows):
        stop = min(height, start+block_rows)
        rows = np.arange(start, stop, dtype=float)[:, None] + .5
        x = gt[0] + columns*gt[1] + rows*gt[2]
        y = gt[3] + columns*gt[4] + rows*gt[5]
        longitude, latitude = transformer.transform(x, y, errcheck=True)
        if not np.isfinite(longitude).all() or not np.isfinite(latitude).all():
            raise ValueError('Raster pixel centres cannot be transformed to WGS84')
        mask[start:stop] = contains_xy(polygon, longitude, latitude)
    return mask
