from fastapi.testclient import TestClient

from insar_monitor.desktop import create_desktop_app


ORIGIN = "http://127.0.0.1:8765"
BOOTSTRAP = "sarvex-test-bootstrap-token-123456789"


def local_client(tmp_path):
    app = create_desktop_app(tmp_path / "app-data", bootstrap_token=BOOTSTRAP, origin=ORIGIN)
    client = TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 55123))
    assert client.get("/bootstrap", params={"token": BOOTSTRAP}).status_code == 200
    return client, {"Origin": ORIGIN, "X-Insar-Request": "1"}


def test_removed_map_provider_routes_are_unavailable(tmp_path):
    client, headers = local_client(tmp_path)
    with client:
        assert client.get("/api/settings/mapbox/public-token").status_code == 404
        assert client.post("/api/settings/mapbox/connect", headers=headers, json={}).status_code == 404
        assert client.get("/api/settings/local-imagery").status_code == 404
        assert "mapbox" not in client.get("/api/settings/credentials").json()


def test_desktop_status_does_not_fingerprint_processing_engines(tmp_path, monkeypatch):
    from insar_monitor.processing import isce2_scene_embedded

    def unexpected_fingerprint():
        raise AssertionError("Startup must not fingerprint processing engines")

    monkeypatch.setattr(isce2_scene_embedded, "installed_scene_build_digest", unexpected_fingerprint)
    client, headers = local_client(tmp_path)
    try:
        with client:
            response = client.get("/api/desktop-status", headers=headers)
            assert response.status_code == 200
            assert response.json()["queue_status"]["state"] == "RUNNING"
            assert response.json()["examples"][0]["id"] == "fernandina"
    finally:
        client.close()


def test_earthdata_settings_store_session_token_without_echoing_it(monkeypatch, tmp_path):
    from insar_monitor import desktop_services

    secret = "earthdata-test-token-not-returned"
    monkeypatch.setattr(desktop_services, "test_earthdata_token", lambda token: {
        "status": "EARTHDATA_TOKEN_VALID", "verification": "ASF_BEARER_SESSION",
        "asf_session": {"status": "ASF_SESSION_ESTABLISHED", "download_performed": False}})
    client, headers = local_client(tmp_path)
    try:
        with client:
            response = client.post("/api/settings/earthdata/connect", headers=headers,
                                   json={"token": secret, "persistence": "session"})
            assert response.status_code == 200, response.text
            assert secret not in response.text
            assert response.json()["asf_session_status"] == "ASF_SESSION_ESTABLISHED"
            assert client.app.state.credential_vault.get("earthdata") == secret
            status = client.get("/api/settings/credentials", headers=headers)
            assert status.status_code == 200, status.text
            assert status.json()["earthdata"]["configured"] is True
            assert status.json()["earthdata"]["session_only"] is True
            disconnected = client.post("/api/settings/earthdata/disconnect", headers=headers, json={})
            assert disconnected.status_code == 200
            assert client.app.state.credential_vault.get("earthdata") is None
    finally:
        client.close()


def test_earthdata_check_reports_asf_network_failure_without_claiming_token_valid(monkeypatch, tmp_path):
    from insar_monitor import desktop_services

    secret = "earthdata-test-token-not-returned"
    monkeypatch.setattr(desktop_services, "test_earthdata_token", lambda _token: {
        "status": "CHECK_UNAVAILABLE", "verification": "ASF_BEARER_SESSION",
        "asf_session": {"status": "ASF_UNAVAILABLE", "reason_code": "NETWORK_ERROR",
                         "download_performed": False}})
    client, headers = local_client(tmp_path)
    try:
        with client:
            response = client.post("/api/settings/earthdata/test", headers=headers,
                                   json={"token": secret})
            assert response.status_code == 200, response.text
            assert secret not in response.text
            assert response.json()["status"] == "CHECK_UNAVAILABLE"
            assert response.json()["asf_session"]["status"] == "ASF_UNAVAILABLE"
            status = client.get("/api/settings/credentials", headers=headers)
            earth = status.json()["earthdata"]
            assert earth["asf_session_status"] == "ASF_UNAVAILABLE"
            assert earth["last_successful_check_utc"] is None
            assert earth["last_successful_asf_session_check_utc"] is None
            assert status.json()["asf_components"]["downloader"]["available"] is True
            assert "assembler" in status.json()["asf_components"]
    finally:
        client.close()


def test_earthdata_connect_does_not_store_token_rejected_by_asf(monkeypatch, tmp_path):
    from insar_monitor import desktop_services

    secret = "earthdata-test-token-not-returned"
    monkeypatch.setattr(desktop_services, "test_earthdata_token", lambda _token: {
        "status": "TOKEN_REJECTED", "verification": "ASF_BEARER_SESSION",
        "asf_session": {"status": "ASF_SESSION_NOT_ESTABLISHED", "download_performed": False}})
    client, headers = local_client(tmp_path)
    try:
        with client:
            response = client.post("/api/settings/earthdata/connect", headers=headers,
                                   json={"token": secret, "persistence": "session"})
            assert response.status_code == 422
            assert secret not in response.text
            assert client.app.state.credential_vault.get("earthdata") is None
    finally:
        client.close()


def test_imagery_tile_is_served_without_a_key(monkeypatch, tmp_path):
    from insar_monitor import desktop_imagery
    monkeypatch.setattr(desktop_imagery, "imagery_tile", lambda year, level, row, column: b"jpeg-fixture")
    client, headers = local_client(tmp_path)
    try:
        with client:
            tile = client.get("/api/basemap/tile/2025/3/2/1", headers=headers)
            assert tile.status_code == 200
            assert tile.content == b"jpeg-fixture"
            assert tile.headers["content-type"] == "image/jpeg"
            policy = tile.headers["content-security-policy"]
            assert "https://tile.openstreetmap.org" in policy
            assert "https://api.mapbox.com" not in policy
            assert "https://gibs.earthdata.nasa.gov" not in policy.split("connect-src")[1]
            assert client.post("/api/settings/basemap/connect", headers=headers, json={}).status_code == 404
    finally:
        client.close()


def test_project_api_round_trips_view_search_and_user_mode(tmp_path):
    client, headers = local_client(tmp_path)
    parent = tmp_path / "projects"
    parent.mkdir()
    try:
        with client:
            created = client.post("/api/projects", headers=headers,
                                  json={"name": "Київський проєкт", "parent_directory": str(parent)})
            assert created.status_code == 201, created.text
            assert created.json()["project"]["map_view"]["basemap"] == "satellite"
            project_id = created.json()["project"]["id"]
            updated = client.put(f"/api/projects/{project_id}", headers=headers, json={
                "revision": 1,
                "updates": {"aoi_label": "Київ", "map_view": {"center": [30.52, 50.45], "zoom": 9,
                    "basemap": "street"}, "search_request": {"start": "2025-01-01", "end": "2025-06-30"},
                    "configuration": {"mode": "user", "values": {},
                        "automatic_decisions": {"rule_version": "sarvex-ui-engine-defaults/1"}},
                    "display_mode": "user"}})
            assert updated.status_code == 200, updated.text
            reopened = client.post("/api/projects/open", headers=headers,
                                   json={"path": updated.json()["summary"]["path"]})
            assert reopened.status_code == 200, reopened.text
            assert reopened.json()["project"]["id"] == project_id
            assert reopened.json()["project"]["map_view"]["center"] == [30.52, 50.45]
            assert reopened.json()["project"]["search_request"]["start"] == "2025-01-01"
            assert reopened.json()["project"]["scientific_readiness"] == "NOT_VALIDATED"
    finally:
        client.close()


def test_job_submit_rejects_a_stale_project_revision_before_queueing(tmp_path):
    client, headers = local_client(tmp_path)
    parent = tmp_path / "projects"
    parent.mkdir()
    try:
        with client:
            created = client.post("/api/projects", headers=headers,
                                  json={"name": "Revision check", "parent_directory": str(parent)})
            assert created.status_code == 201, created.text
            project_id = created.json()["project"]["id"]
            updated = client.put(f"/api/projects/{project_id}", headers=headers, json={
                "revision": 1, "updates": {"aoi_label": "Changed after form snapshot"}})
            assert updated.status_code == 200, updated.text
            response = client.post("/api/jobs", headers=headers, json={
                "specification": {"schema_version": "invalid"}, "project_id": project_id,
                "project_revision": 1,
            })
            assert response.status_code == 409, response.text
            assert client.get("/api/jobs", headers=headers).json()["jobs"] == []
    finally:
        client.close()
