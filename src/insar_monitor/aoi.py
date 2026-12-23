"""Strict WGS84 AOI parsing and metric buffering. No silent geometry repair."""
from __future__ import annotations

import math
from typing import Any

from pyproj import CRS, Geod, Transformer
from shapely.geometry import Point, mapping, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import transform, unary_union
from shapely.validation import explain_validity


def parse_footprint(value: dict[str, Any], *, vertex_limit: int = 100000) -> BaseGeometry:
    """Validate 2D geographic polygon coordinates without applying the small-AOI area cap."""
    if not isinstance(value,dict) or value.get("type") not in {"Polygon","MultiPolygon"}:
        raise ValueError("Expected Polygon or MultiPolygon")
    if "crs" in value:
        raise ValueError("Legacy CRS is not accepted; use WGS84 longitude/latitude")
    coords=value.get("coordinates")
    if not isinstance(coords,(list,tuple)) or not coords:
        raise ValueError("Empty polygon coordinates")
    polygons=[coords] if value["type"]=="Polygon" else coords
    count=0
    for polygon in polygons:
        if not isinstance(polygon,(list,tuple)) or not polygon: raise ValueError("Empty polygon")
        for ring in polygon:
            if not isinstance(ring,(list,tuple)) or len(ring)<4: raise ValueError("Ring needs at least four positions")
            for pair in ring:
                count+=1
                if count>vertex_limit: raise ValueError("Geometry vertex limit exceeded; simplify or partition")
                if not isinstance(pair,(list,tuple)) or len(pair)!=2:
                    raise ValueError("Coordinates must be 2D longitude/latitude pairs")
                if any(isinstance(x,bool) or not isinstance(x,(int,float)) or not math.isfinite(x) for x in pair):
                    raise ValueError("Coordinates must be finite numbers")
                if not -180<=pair[0]<=180 or not -90<=pair[1]<=90:
                    raise ValueError("Footprint must be WGS84 longitude/latitude")
            if list(ring[0]) != list(ring[-1]):
                raise ValueError("GeoJSON polygon rings must be closed")
    geom=shape(value)
    if geom.is_empty or not geom.is_valid:
        raise ValueError(f"Invalid polygon: {explain_validity(geom)}")
    if geom.bounds[2]-geom.bounds[0]>180:
        raise ValueError("Antimeridian geometry requires explicit partitioning")
    return geom


MAX_AOI_AREA_KM2 = 50000.0


def parse_aoi(value: dict[str, Any], *, max_area_km2: float = MAX_AOI_AREA_KM2) -> BaseGeometry:
    if not isinstance(value, dict):
        raise ValueError("AOI must be a GeoJSON object")
    if "crs" in value:
        raise ValueError("Legacy GeoJSON CRS is not accepted; export WGS84 lon/lat GeoJSON")
    if value.get("type") == "Feature":
        value = value.get("geometry") or {}
        if value.get("type") not in {"Polygon","MultiPolygon"}:
            raise ValueError("AOI Feature must contain Polygon or MultiPolygon")
    if value.get("type") == "FeatureCollection":
        features = value.get("features", [])
        if not isinstance(features,list) or len(features)>128 or any(not isinstance(f,dict) or f.get("type")!="Feature" for f in features):
            raise ValueError("FeatureCollection must contain at most 128 polygon Features")
        parts = [parse_aoi(f, max_area_km2=max_area_km2) for f in features]
        if not parts:
            raise ValueError("AOI FeatureCollection is empty")
        geom = unary_union(parts)
    else:
        try:
            geom = parse_footprint(value, vertex_limit=20000)
        except Exception as exc:
            raise ValueError("Invalid GeoJSON geometry") from exc
    if geom.geom_type not in {"Polygon", "MultiPolygon"} or geom.is_empty:
        raise ValueError("AOI must be a non-empty Polygon or MultiPolygon")
    if not geom.is_valid:
        raise ValueError(f"Invalid AOI: {explain_validity(geom)}")
    west, south, east, north = geom.bounds
    if not all(math.isfinite(x) for x in geom.bounds):
        raise ValueError("AOI coordinates must be finite")
    if not (-180 <= west <= east <= 180 and -80 <= south <= north <= 80):
        raise ValueError("M0 supports WGS84 longitude/latitude between 80S and 80N")
    if east - west > 180:
        raise ValueError("Antimeridian AOIs require partitioning; unsupported in M0")
    if geom.has_z:
        raise ValueError("AOI must be 2D WGS84 coordinates, without altitude")
    if east - west > 15 or north - south > 15:
        raise ValueError("M0.1 supports local AOIs with extent <=15 degrees; partition large extents")
    # Orient each polygon so that holes do not add area and multipart signs do not cancel.
    from shapely.geometry.polygon import orient
    polygons = [geom] if geom.geom_type == "Polygon" else list(geom.geoms)
    area = sum(abs(Geod(ellps="WGS84").geometry_area_perimeter(orient(p, sign=1))[0]) for p in polygons)
    if not 0 < area / 1e6 <= max_area_km2:
        raise ValueError(f"AOI area must be positive and <= {max_area_km2:g} km² in M0")
    return geom


def buffered_aoi(value: dict[str, Any], buffer_m: float) -> dict[str, Any]:
    if not math.isfinite(buffer_m) or not 0 <= buffer_m <= 30000:
        raise ValueError("buffer_m must be between 0 and 30000 metres")
    geom = parse_aoi(value)
    if buffer_m == 0:
        return mapping(geom)
    c = geom.centroid
    local = CRS.from_proj4(f"+proj=aeqd +lat_0={c.y} +lon_0={c.x} +datum=WGS84 +units=m")
    forward = Transformer.from_crs(4326, local, always_xy=True).transform
    backward = Transformer.from_crs(local, 4326, always_xy=True).transform
    result = transform(backward, transform(forward, geom).buffer(buffer_m))
    result_json = mapping(result)
    parse_aoi(result_json)
    return result_json


def buffered_control_points(points: Any, buffer_m: float, *, max_points: int = 512) -> dict[str, Any]:
    """Build a WGS84 AOI from control-point coordinates and a metric radius.

    Each point is buffered in its own local azimuthal-equidistant projection,
    then the resulting footprints are unioned. The original points remain in
    the search request as provenance; this geometry is only the catalogue AOI.
    """
    if (not isinstance(points, (list, tuple)) or not points or len(points) > max_points
            or isinstance(buffer_m, bool) or not isinstance(buffer_m, (int, float))
            or not math.isfinite(buffer_m) or not 0 < buffer_m <= 30000):
        raise ValueError("Control points need a positive buffer up to 30000 m and a bounded non-empty point list")
    polygons = []
    for pair in points:
        if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                or any(isinstance(value, bool) or not isinstance(value, (int, float))
                       or not math.isfinite(value) for value in pair)):
            raise ValueError("Each control point must be a finite [longitude, latitude] pair")
        longitude, latitude = float(pair[0]), float(pair[1])
        if not -180 <= longitude <= 180 or not -80 <= latitude <= 80:
            raise ValueError("Control points must use WGS84 longitude/latitude between 80S and 80N")
        local = CRS.from_proj4(
            f"+proj=aeqd +lat_0={latitude} +lon_0={longitude} +datum=WGS84 +units=m")
        forward = Transformer.from_crs(4326, local, always_xy=True).transform
        backward = Transformer.from_crs(local, 4326, always_xy=True).transform
        circle = transform(backward, transform(forward, Point(longitude, latitude)).buffer(float(buffer_m)))
        polygons.append(circle)
    result = mapping(unary_union(polygons))
    parse_aoi(result)
    return result


def area_m2(geom: BaseGeometry) -> float:
    """Ellipsoidal polygon area; collections of line/point intersections have zero area."""
    from shapely.geometry.polygon import orient
    if geom.is_empty:
        return 0.0
    if geom.geom_type == "Polygon":
        return abs(Geod(ellps="WGS84").geometry_area_perimeter(orient(geom, sign=1))[0])
    if hasattr(geom, "geoms"):
        return sum(area_m2(part) for part in geom.geoms)
    return 0.0


def coverage_fraction(footprint: BaseGeometry, target: BaseGeometry) -> float:
    """Area intersection, not a bounding-box hit or boundary touch."""
    denominator = area_m2(target)
    if denominator <= 0:
        raise ValueError("Target must have positive polygon area")
    return min(1.0, max(0.0, area_m2(footprint.intersection(target)) / denominator))


def provider_search_polygon(value: dict[str, Any]) -> BaseGeometry:
    """ASF REST does not support MultiPolygon and ignores holes.
    Search the enclosing rectangle, then apply exact geometry locally. No AOI is repaired.
    """
    return parse_aoi(value).envelope
