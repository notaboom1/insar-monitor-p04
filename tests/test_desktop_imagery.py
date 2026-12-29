"""Offline checks for the bundled EOx imagery adapter."""
import httpx
import pytest

from insar_monitor import desktop_imagery as imagery
from insar_monitor.desktop_services import UpstreamServiceError


def test_eox_tile_uses_expected_layer_and_coordinates(monkeypatch):
    requests = []

    def respond(request):
        requests.append(str(request.url))
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"\xff\xd8\xfftest")

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(imagery, "_client", lambda: client)
        imagery.imagery_tile.cache_clear()
        try:
            assert imagery.imagery_tile(2025, 3, 2, 4) == b"\xff\xd8\xfftest"
            assert requests == ["https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2025_3857/default/g/3/2/4.jpg"]
        finally:
            imagery.imagery_tile.cache_clear()


@pytest.mark.parametrize("coords", [(2024, 3, 2, 4), (2025, -1, 0, 0), (2025, 3, 8, 0)])
def test_invalid_tile_coordinates_do_not_call_upstream(monkeypatch, coords):
    monkeypatch.setattr(imagery, "_client", lambda: pytest.fail("Unexpected upstream call"))
    imagery.imagery_tile.cache_clear()
    with pytest.raises(UpstreamServiceError, match="Unsupported"):
        imagery.imagery_tile(*coords)
