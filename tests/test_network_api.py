from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient
import pytest
from insar_monitor.api import app, catalogue
from insar_monitor.catalogue import AsfCatalogue
from insar_monitor.network import plan_sbas_network
from conftest import FakeSDK, sdk_product


def epochs(n):
    return [datetime(2020,1,1,tzinfo=timezone.utc)+timedelta(days=12*i) for i in range(n)]


def test_connected_redundant_network():
    result = plan_sbas_network(epochs(3),[(0,1,10),(1,2,20),(0,2,30)])
    assert result["status"] == "NETWORK_CANDIDATE" and result["cycle_count"] == 1


def test_disconnected_network_not_accepted():
    result = plan_sbas_network(epochs(4),[(0,1,10),(2,3,20)])
    assert not result["connected"] and result["status"] == "NETWORK_NOT_ACCEPTED"


def test_tree_without_closure_cycles_not_accepted():
    result = plan_sbas_network(epochs(3),[(0,1,10),(1,2,20)])
    assert result["connected"] and result["status"] == "NETWORK_NOT_ACCEPTED"


def test_unknown_baselines_not_assumed_zero():
    with pytest.raises(ValueError): plan_sbas_network(epochs(3),[(0,1,float("nan"))])


def test_api_health_no_fake_engine():
    with TestClient(app) as client:
        assert client.get("/health").json()["end_to_end_insar_available"] is False
        health = client.get("/health").json()
        assert health["scientific_readiness"] == "NOT_VALIDATED"
        assert client.post("/v1/processing/runs", json={}).status_code == 422
        readiness = client.get("/v1/science/readiness").json()
        assert readiness["status"] == "BLOCKED"
        assert readiness["scientific_readiness"] == "NOT_VALIDATED"
        assert readiness["scientific_acceptance"] is False


def test_api_catalogue_contract(request_model):
    app.dependency_overrides[catalogue] = lambda: AsfCatalogue(FakeSDK([[sdk_product()]]))
    try:
        with TestClient(app) as client:
            response = client.post("/v1/catalogue/search",json=request_model.model_dump(mode="json"))
            assert response.status_code == 200
            assert len(response.json()["products"]) == 1
    finally:
        app.dependency_overrides.clear()


def test_api_bad_aoi_is_validation_error(request_model):
    bad = request_model.model_dump(mode="json"); bad["aoi"] = {"type":"Point","coordinates":[1,2]}
    with TestClient(app) as client:
        assert client.post("/v1/catalogue/search",json=bad).status_code == 422
