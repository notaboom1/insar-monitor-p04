import json
from pathlib import Path

from fastapi.testclient import TestClient

from insar_monitor import catalogue, provenance
from insar_monitor.config import Settings
from insar_monitor.desktop import create_desktop_app
from insar_monitor.http_source import AsfHttpSource, CatalogueResponseTooLarge, FetchResult
from insar_monitor.models import SearchRequest

AOI = {"type": "Polygon", "coordinates": [[[30, 50], [30.1, 50], [30.1, 50.1], [30, 50.1], [30, 50]]]}


def test_large_project_save_and_reopen(tmp_path):
    origin = "http://127.0.0.1:8765"
    token = "isolated-test-bootstrap-123456789"
    headers = {"Origin": origin, "X-Insar-Request": "1"}
    app = create_desktop_app(tmp_path / "data", bootstrap_token=token, origin=origin)
    with TestClient(app, base_url=origin, client=("127.0.0.1", 55123)) as client:
        assert client.get("/bootstrap", params={"token": token}).status_code == 200
        created = client.post("/api/projects", headers=headers,
            json={"name": "Large catalogue", "parent_directory": str(tmp_path)})
        assert created.status_code == 201
        project = created.json()["project"]
        products = [{"granule_id": f"burst-{i}", "footprint": AOI, "metadata": "x" * 1000}
                    for i in range(2000)]
        update = {"revision": project["revision"], "updates": {
            "discovery": {"products": products}, "selected_products": products}}
        assert 4 * 1024**2 < len(json.dumps(update).encode()) < 16 * 1024**2
        saved = client.put("/api/projects/" + project["id"], headers=headers, json=update)
        assert saved.status_code == 200, saved.text[:300]
        reopened = client.get("/api/projects/" + project["id"])
        assert reopened.status_code == 200, reopened.text[:300]
        assert len(reopened.json()["project"]["discovery"]["products"]) == 2000
        assert client.post("/api/projects", headers=headers, json={"padding": "x" * 1024**2}).status_code == 413


def test_parallel_search_reuses_connection_and_source_identity(monkeypatch, tmp_path):
    identities, clients = [], []
    monkeypatch.setattr(provenance, "code_hash", lambda: identities.append(1) or "a" * 64)

    class Source:
        def __init__(self, settings):
            self.client = None

        def fetch(self, params, **kwargs):
            clients.append(self.client)
            return FetchResult([], True, 1)

    monkeypatch.setattr(catalogue, "AsfHttpSource", Source)
    query = SearchRequest(aoi=AOI, start="2020-01-01", end="2020-02-01",
        directions=["ASCENDING", "DESCENDING"], relative_orbits={"ASCENDING": 64, "DESCENDING": 51},
        reference_buffer_m=0, max_products=10)
    result = catalogue.AsfCatalogue(settings=Settings(data_dir=tmp_path)).search(query, bursts=True)
    assert result.catalogue_complete
    assert identities == [1]
    assert len(clients) == 2 and clients[0] is clients[1] and clients[0].is_closed
    manifests = list(tmp_path.glob("*/manifest.json"))
    assert len(manifests) == 3
    assert all(json.loads(p.read_text())["code_sha256"] == "a" * 64 for p in manifests)


def test_oversized_pages_split_in_newest_first_order(tmp_path):
    class Source(AsfHttpSource):
        def _get(self, client, params, deadline, record, *, max_attempts):
            self.request_count += 1
            if self.request_count == 1:
                raise CatalogueResponseTooLarge("too large")
            return [{"properties": {"fileID": params["start"]}}]

    source = Source(Settings(data_dir=tmp_path), client=object())
    result = source.fetch({"start": "2020-01-01", "end": "2020-01-03"},
                          max_products=10, newest_first=True)
    assert result.complete and result.request_count == 3
    assert [f["properties"]["fileID"] for f in result.features] == [
        "2020-01-02T00:00:00", "2020-01-01T00:00:00"]
