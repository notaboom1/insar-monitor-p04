import pytest
from pydantic import ValidationError

from insar_monitor.catalogue import AsfCatalogue, summarise_stacks
from insar_monitor.config import Settings
from insar_monitor.http_source import FetchResult
from insar_monitor.models import SearchRequest

AOI = {"type":"Polygon","coordinates":[[[30,50],[30.1,50],[30.1,50.1],[30,50.1],[30,50]]]}

def query(**kwargs):
    return SearchRequest(aoi=AOI, start="2020-01-01", end="2020-02-01",
        reference_buffer_m=0, directions=["ASCENDING","DESCENDING"],
        relative_orbits={"ASCENDING":[64,102],"DESCENDING":[51,153]}, max_products=20,
        slc_polarization="ANY", **kwargs)

def test_multi_orbit_search_keeps_orbits_separate(tmp_path):
    calls = []
    class Source:
        def fetch(self, params, *, max_products, record=None, **kwargs):
            direction, orbit = params["flightDirection"], params["relativeOrbit"]
            calls.append((direction, orbit, max_products))
            props = {"fileID":f"{direction}-{orbit}","sceneName":f"{direction}-{orbit}",
                "platform":"Sentinel-1A","flightDirection":direction,"pathNumber":orbit,
                "orbit":32861,"polarization":"VV+VH","processingLevel":"SLC",
                "beamModeType":"IW","startTime":"2020-01-04T02:23:12Z","bytes":12345}
            return FetchResult([{"properties":props,"geometry":AOI}], True, 1)
    result = AsfCatalogue(settings=Settings(data_dir=tmp_path), http_source=Source(), persist=False).search(query())
    assert set(calls) == {("ASCENDING",64,5),("ASCENDING",102,5),("DESCENDING",51,5),("DESCENDING",153,5)}
    assert {(p.direction,p.relative_orbit) for p in result.products} == {(d,n) for d,n,_ in calls}
    assert len(summarise_stacks(result.products)) == 4
    assert result.catalogue_complete

@pytest.mark.parametrize("orbits,limit", [
    ({"ASCENDING":[],"DESCENDING":[51]},20),
    ({"ASCENDING":[64,64],"DESCENDING":[51]},20),
    ({"ASCENDING":[176],"DESCENDING":[51]},20),
    ({"ASCENDING":[True],"DESCENDING":[51]},20),
    ({"ASCENDING":[64],"DESCENDING":[51]},1),
    ({"ASCENDING":[64]},20),
])
def test_invalid_multi_orbit_selection(orbits, limit):
    with pytest.raises(ValidationError):
        SearchRequest(aoi=AOI, start="2020-01-01", end="2020-02-01",
            directions=["ASCENDING","DESCENDING"],relative_orbits=orbits,max_products=limit)

def test_legacy_single_orbit_per_direction_still_accepted():
    q = SearchRequest(aoi=AOI, start="2020-01-01", end="2020-02-01",
        directions=["ASCENDING","DESCENDING"],relative_orbits={"ASCENDING":64,"DESCENDING":51})
    assert q.relative_orbits == {"ASCENDING":64,"DESCENDING":51}
