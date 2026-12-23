from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from insar_monitor.aoi import parse_aoi
from insar_monitor.catalogue import AsfCatalogue
from insar_monitor.config import Settings
from insar_monitor.desktop import create_desktop_app
from insar_monitor.http_source import FetchResult
from insar_monitor.models import SearchRequest


def rectangle(w, s, e, n):
    return {"type": "Polygon", "coordinates": [[[w,s],[e,s],[e,n],[w,n],[w,s]]]}


def test_larger_local_area_and_upper_bound():
    assert parse_aoi(rectangle(30, 50, 32, 51)).area > 0
    with pytest.raises(ValueError, match="50000"):
        parse_aoi(rectangle(30, 50, 34, 52))
    with pytest.raises(ValueError, match="15 degrees"):
        parse_aoi(rectangle(0, 0, 16, 1))


def test_directional_http_searches_run_concurrently(monkeypatch, tmp_path):
    from insar_monitor import catalogue
    barrier = Barrier(2, timeout=5)
    calls = []

    class Source:
        def __init__(self, settings):
            pass

        def fetch(self, params, *, max_products, record=None, newest_first=False):
            calls.append((params["flightDirection"], params["relativeOrbit"], newest_first))
            barrier.wait()
            return FetchResult([], True, 1)

    monkeypatch.setattr(catalogue, "AsfHttpSource", Source)
    query = SearchRequest(aoi=rectangle(30,50,30.1,50.1), start="2020-01-01", end="2020-02-01",
        directions=["ASCENDING","DESCENDING"], relative_orbits={"ASCENDING":64,"DESCENDING":138},
        reference_buffer_m=0, max_products=10)
    result = AsfCatalogue(settings=Settings(data_dir=tmp_path), persist=False).search(
        query, bursts=True, newest_first=True)
    assert result.catalogue_complete
    assert set(calls) == {("ASCENDING",64,True),("DESCENDING",138,True)}


def test_large_project_update_and_other_request_limits(tmp_path):
    origin = "http://127.0.0.1:8765"
    token = "test-bootstrap-token-123456789"
    app = create_desktop_app(tmp_path / "data", bootstrap_token=token, origin=origin)
    headers = {"Origin":origin, "X-Insar-Request":"1"}
    with TestClient(app, base_url=origin, client=("127.0.0.1", 55123)) as client:
        assert client.get("/bootstrap", params={"token":token}).status_code == 200
        created = client.post("/api/projects", headers=headers,
            json={"name":"Search test","parent_directory":str(tmp_path)})
        assert created.status_code == 201, created.text
        project = created.json()["project"]
        products = [{"granule_id":f"burst-{i}", "footprint":rectangle(30,50,30.1,50.1)}
                    for i in range(1942)]
        response = client.put("/api/projects/"+project["id"], headers=headers,
            json={"revision":project["revision"],"updates":{"selected_products":products,
                "discovery":{"products":products}}})
        assert response.status_code == 200, response.text[:500]
        assert len(response.json()["project"]["discovery"]["products"]) == 1942
        assert client.post("/api/projects", headers=headers, json={"padding":"x"*(1024**2)}).status_code == 413
        assert client.put("/api/projects/"+project["id"], headers=headers,
            json={"padding":"x"*(16*1024**2)}).status_code == 413
        # A large prepared-plan request reaches validation on its specific route.
        plan_response = client.post("/api/asf-stacks/preflight", headers=headers,
            json={"plan":{"padding":"x"*(2*1024**2)},"stack_index":0})
        assert plan_response.status_code != 413
        assert client.post("/api/asf-stacks/preflight", headers=headers,
            json={"padding":"x"*(16*1024**2)}).status_code == 413
