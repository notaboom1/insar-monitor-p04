import pytest
from shapely.geometry import shape
from insar_monitor.aoi import parse_aoi, buffered_aoi
from insar_monitor.models import SearchRequest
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


def test_naive_time_rejected():
    with pytest.raises(ValueError):
        SearchRequest(aoi=AOI, start="2020-01-01T00:00:00", end="2020-02-01T00:00:00Z")


def test_reversed_time_rejected():
    with pytest.raises(ValueError):
        SearchRequest(aoi=AOI, start="2020-02-01T00:00:00Z", end="2020-01-01T00:00:00Z")
