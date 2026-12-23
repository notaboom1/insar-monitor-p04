from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from insar_monitor.catalogue import AsfCatalogue
from insar_monitor.config import Settings
from insar_monitor.http_source import FetchResult
from insar_monitor.models import SearchRequest

AOI = {"type": "Polygon", "coordinates": [[[10, 45], [10.01, 45], [10.01, 45.01], [10, 45.01], [10, 45]]]}


def query(**updates):
    return SearchRequest.model_validate({"aoi": AOI, "start": "2020-01-01", "end": "2020-02-01",
        "reference_buffer_m": 0, "directions": ["ASCENDING", "DESCENDING"],
        "relative_orbits": {"ASCENDING": 64, "DESCENDING": 138}, "max_products": 5, **updates})


class Source:
    def __init__(self):
        self.calls = []

    def fetch(self, params, *, max_products, record=None, **kwargs):
        self.calls.append((params.copy(), max_products))
        direction = params["flightDirection"]
        orbit = params["relativeOrbit"]
        properties = {"fileID": direction, "sceneName": direction, "platform": "Sentinel-1A",
            "flightDirection": direction, "pathNumber": orbit, "orbit": 32861,
            "polarization": "VV+VH", "processingLevel": "SLC", "beamModeType": "IW",
            "startTime": "2020-01-04T02:23:12Z", "bytes": 12345}
        return FetchResult([{"properties": properties, "geometry": AOI}], True, 1)


def test_directional_queries_and_evidence(tmp_path):
    source = Source()
    catalogue = AsfCatalogue(settings=Settings(data_dir=tmp_path), http_source=source, persist=True)
    result = catalogue.search(query())
    assert [(p["flightDirection"], p["relativeOrbit"], limit) for p, limit in source.calls] == [
        ("ASCENDING", 64, 3), ("DESCENDING", 138, 2)]
    assert {(p.direction, p.relative_orbit) for p in result.products} == {
        ("ASCENDING", 64), ("DESCENDING", 138)}
    assert result.catalogue_complete and result.metadata_valid
    assert len(result.provenance["direction_queries"]) == 2
    assert (tmp_path / result.provenance["run_id"] / "result.json").exists()


@pytest.mark.parametrize("updates", [
    {"relative_orbits": {"ASCENDING": 64}},
    {"relative_orbits": {"ASCENDING": 64, "DESCENDING": 176}},
    {"relative_orbit": 64},
    {"max_products": 1},
])
def test_invalid_directional_orbits(updates):
    with pytest.raises(ValidationError):
        query(**updates)
