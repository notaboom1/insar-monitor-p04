from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from insar_monitor.catalogue import AsfCatalogue
from insar_monitor.desktop import create_desktop_app
from insar_monitor.local_projects import _validate_marker_identity
from insar_monitor.parent_slc import catalogued_slc_archive

PARENT = "S1A_IW_SLC__1SDV_20230418T162827_20230418T162854_048153_05CA1A_A7E1"
URL = f"https://datapool.asf.alaska.edu/SLC/SA/{PARENT}.zip"
AOI = {"type": "Polygon", "coordinates": [[[30, 50], [30.01, 50], [30.01, 50.01], [30, 50.01], [30, 50]]]}


def scene():
    return SimpleNamespace(granule_id=PARENT, product_type="SLC", platform="Sentinel-1A",
                           absolute_orbit=48153, url=URL, size_bytes=123,
                           available_polarizations=["VV", "VH"], footprint=AOI,
                           direction="ASCENDING", relative_orbit=64,
                           acquired_at=datetime(2023, 4, 18, tzinfo=timezone.utc))


def test_archive_requires_exact_original_slc():
    product = scene()
    assert catalogued_slc_archive(product)["url"] == URL
    product.url = "https://example.org/archive.zip"
    assert catalogued_slc_archive(product) is None
    product = scene()
    product.absolute_orbit = 123
    assert catalogued_slc_archive(product) is None


@pytest.mark.parametrize("identity,count", [
    ({"ids": [1, 1], "next_id": 2}, 2),
    ({"ids": [1, 3], "next_id": 3}, 2),
    ({"ids": [True], "next_id": 2}, 1),
    ({"ids": [], "next_id": 1}, 1),
])
def test_invalid_marker_identity(identity, count):
    with pytest.raises(ValueError):
        _validate_marker_identity(identity, count)


def test_full_search_uses_all_subswaths_and_returns_archive(tmp_path, monkeypatch):
    calls = []
    def search(self, request, *, bursts=False, newest_first=False):
        calls.append((request, bursts, newest_first))
        return SimpleNamespace(products=[scene()], catalogue_complete=True, metadata_valid=True)
    monkeypatch.setattr(AsfCatalogue, "search", search)
    origin = "http://127.0.0.1:8765"
    token = "sarvex-test-bootstrap-token-123456789"
    app = create_desktop_app(tmp_path / "data", bootstrap_token=token, origin=origin)
    with TestClient(app, base_url=origin, client=("127.0.0.1", 55123)) as client:
        client.get("/bootstrap", params={"token": token})
        response = client.post("/api/asf-full-slcs/search", headers={"Origin": origin, "X-Insar-Request": "1"},
            json={"query": {"aoi": AOI, "start": "2023-04-18", "end": "2023-04-19",
                            "subswaths": ["IW3"], "max_products": 1000}})
        assert response.status_code == 200, response.text
        assert response.json()["archives"][0]["url"] == URL
        assert response.json()["download_started"] is False
    assert calls[0][1] is False
    assert calls[0][2] is True
    assert calls[0][0].subswaths == ["IW1", "IW2", "IW3"]
    assert calls[0][0].max_products == 200
