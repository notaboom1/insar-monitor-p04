import pytest
from shapely.geometry import Point, shape
from insar_monitor.aoi import parse_aoi, buffered_aoi, buffered_control_points
from insar_monitor.models import DiscoveryResult, SearchRequest
from conftest import AOI


def test_valid_polygon():
    assert parse_aoi(AOI).area > 0

def test_feature_collection():
    assert parse_aoi({"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": AOI}]}).equals(shape(AOI))

@pytest.mark.parametrize("geometry", [
    {"type": "Point", "coordinates": [10, 45]},
    {"type": "FeatureCollection", "features": []},
    {"type": "Polygon", "coordinates": [[[0,0],[1,1],[1,0],[0,1],[0,0]]]},
    {"type": "Polygon", "coordinates": [[[179,0],[-179,0],[-179,1],[179,1],[179,0]]]},
])
def test_invalid_aoi_rejected(geometry):
    with pytest.raises(ValueError): parse_aoi(geometry)


def test_metric_buffer():
    expanded = shape(buffered_aoi(AOI, 1000))
    assert expanded.covers(shape(AOI))
    # 1 km latitude expansion, not a buffer measured in angular degrees.
    assert .008 < 45-expanded.bounds[1] < .011


def test_invalid_buffer():
    with pytest.raises(ValueError): buffered_aoi(AOI, float("nan"))


def test_control_points_form_a_buffered_aoi_and_remain_in_search_provenance():
    points = [[24.0312, 49.8421], [24.0875, 49.9013]]
    request = SearchRequest(control_points=points, control_point_buffer_m=1500,
        start="2025-01-01", end="2025-02-01")
    geometry = parse_aoi(request.aoi)
    assert all(geometry.covers(Point(*point)) for point in points)
    assert request.control_points == points
    assert request.control_point_buffer_m == 1500
    assert request.reference_buffer_m == 0
    restored = SearchRequest.model_validate(request.model_dump(mode="json"))
    assert parse_aoi(restored.aoi).equals(geometry)
    assert restored.control_points == request.control_points
    discovery = DiscoveryResult(query=request, processing_aoi=request.aoi, products=[], catalogue_complete=True)
    restored_discovery = DiscoveryResult.model_validate_json(discovery.model_dump_json())
    assert restored_discovery.query.control_points == request.control_points
    assert parse_aoi(restored_discovery.query.aoi).equals(geometry)


@pytest.mark.parametrize("points, radius", [
    ([], 1000), ([[24, 49, 1]], 1000), ([[True, 49]], 1000),
    ([[24, 81]], 1000), ([[24, 49]], 0), ([[24, 49]], 30001),
])
def test_invalid_control_point_aoi_rejected(points, radius):
    with pytest.raises(ValueError):
        buffered_control_points(points, radius)


def test_control_points_reject_a_mismatched_polygon_aoi():
    with pytest.raises(ValueError, match="does not match"):
        SearchRequest(aoi=AOI, control_points=[[24, 49]], control_point_buffer_m=1000,
            start="2025-01-01", end="2025-02-01")


def test_naive_time_rejected():
    with pytest.raises(ValueError):
        SearchRequest(aoi=AOI, start="2020-01-01T00:00:00", end="2020-02-01T00:00:00Z")


def test_reversed_time_rejected():
    with pytest.raises(ValueError):
        SearchRequest(aoi=AOI, start="2020-02-01T00:00:00Z", end="2020-01-01T00:00:00Z")
