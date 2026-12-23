from fastapi.testclient import TestClient

from insar_monitor.catalogue import AsfCatalogue
from insar_monitor.desktop import create_desktop_app
from conftest import AOI, discovery, scene_factory


def test_search_reports_bounded_metadata_reason_codes(tmp_path, monkeypatch):
    origin = "http://127.0.0.1:8765"
    token = "sarvex-test-bootstrap-token-123456789"
    app = create_desktop_app(tmp_path / "data", bootstrap_token=token, origin=origin)

    def invalid(self, request, *, bursts=False, newest_first=False):
        return discovery(request, [scene_factory()]).model_copy(update={
            "metadata_valid": False,
            "rejected": [{"category": "INVALID_METADATA", "reason": "Missing fullBurstID; private detail"}],
        })

    monkeypatch.setattr(AsfCatalogue, "search", invalid)
    with TestClient(app, base_url=origin, client=("127.0.0.1", 55123)) as client:
        assert client.get("/bootstrap", params={"token": token}).status_code == 200
        response = client.post("/api/asf-stacks/search", headers={"Origin": origin, "X-Insar-Request": "1"},
                               json={"query": {"aoi": AOI, "start": "2020-01-01", "end": "2020-02-01"}})
        assert response.status_code == 200, response.text
        assert response.json()["summary"]["metadata_issues"] == {"MISSING_BURST_ID": 1}
        assert response.json()["plan"] is None
        assert "private detail" not in response.text
