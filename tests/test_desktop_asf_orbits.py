from fastapi.testclient import TestClient

from insar_monitor.catalogue import AsfCatalogue, CatalogueUnavailable, summarise_relative_orbits
from insar_monitor.desktop import create_desktop_app
from conftest import AOI, discovery, scene_factory


def test_orbit_summary_counts_acquisitions_without_double_counting_bursts():
    scenes = [scene_factory(), scene_factory(burst_id="064_136232_IW2"),
              scene_factory(platform="Sentinel-1B"),
              scene_factory(track=17, direction="DESCENDING")]
    result = summarise_relative_orbits(scenes)
    assert [item["relative_orbit"] for item in result] == [17, 64]
    assert result[1]["product_count"] == 3
    assert result[1]["acquisition_count"] == 2
    assert result[0]["directions"] == ["DESCENDING"]


def test_desktop_orbit_discovery_requires_complete_unfiltered_metadata(tmp_path, monkeypatch):
    origin = "http://127.0.0.1:8765"
    token = "sarvex-test-bootstrap-token-123456789"
    app = create_desktop_app(tmp_path / "data", bootstrap_token=token, origin=origin)
    headers = {"Origin": origin, "X-Insar-Request": "1"}
    query = {"aoi": AOI, "start": "2020-01-01", "end": "2020-02-01"}
    calls = []

    def search(self, request, *, bursts=False):
        calls.append((request, bursts, self.persist))
        return discovery(request, [scene_factory()])

    monkeypatch.setattr(AsfCatalogue, "search", search)
    with TestClient(app, base_url=origin, client=("127.0.0.1", 55123)) as client:
        assert client.get("/bootstrap", params={"token": token}).status_code == 200
        response = client.post("/api/asf-stacks/orbits", headers=headers, json={"query": query})
        assert response.status_code == 200, response.text
        assert response.json()["orbits"][0]["relative_orbit"] == 64
        assert calls[0][1:] == (True, False)
        assert client.post("/api/asf-stacks/orbits", headers=headers,
                           json={"query": {**query, "relative_orbit": 64}}).status_code == 422
        assert len(calls) == 1

        def incomplete(self, request, *, bursts=False):
            return discovery(request, [scene_factory()]).model_copy(update={"catalogue_complete": False})

        monkeypatch.setattr(AsfCatalogue, "search", incomplete)
        response = client.post("/api/asf-stacks/orbits", headers=headers, json={"query": query})
        assert response.json()["orbits"] == []
        assert response.json()["catalogue_complete"] is False
        assert response.json()["metadata_issues"] == {}

        def invalid(self, request, *, bursts=False):
            return discovery(request, [scene_factory()]).model_copy(update={
                "metadata_valid": False, "rejected": [
                    {"category": "INVALID_METADATA", "reason": "Missing fullBurstID; private provider detail"},
                    {"category": "FILTERED", "reason": "WRONG_PLATFORM"},
                ]})

        monkeypatch.setattr(AsfCatalogue, "search", invalid)
        response = client.post("/api/asf-stacks/orbits", headers=headers, json={"query": query})
        assert response.json()["catalogue_complete"] is True
        assert response.json()["metadata_valid"] is False
        assert response.json()["orbits"] == []
        assert response.json()["metadata_issues"] == {"MISSING_BURST_ID": 1}
        assert "private provider detail" not in response.text

        def unavailable(self, request, *, bursts=False):
            raise CatalogueUnavailable("offline")

        monkeypatch.setattr(AsfCatalogue, "search", unavailable)
        assert client.post("/api/asf-stacks/orbits", headers=headers,
                           json={"query": query}).status_code == 503
