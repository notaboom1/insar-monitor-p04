"""Synthetic unit-test metadata only. These are NOT fetched scenes or deformation outputs."""
from datetime import datetime, timezone
from types import SimpleNamespace
import pytest
from insar_monitor.models import SearchRequest, Scene, DiscoveryResult

AOI = {"type": "Polygon", "coordinates": [[[10, 45], [10.01, 45], [10.01, 45.01], [10, 45.01], [10, 45]]]}

@pytest.fixture
def request_model():
    return SearchRequest(aoi=AOI, start="2020-01-01T00:00:00Z", end="2020-03-01T00:00:00Z", reference_buffer_m=0)


def scene_factory(*, burst_id="064_136231_IW2", orbit=32861, stamp="2020-01-04T02:23:12+00:00", direction="ASCENDING", track=64, uid="7C85", kind="BURST", platform="Sentinel-1A"):
    dt = datetime.fromisoformat(stamp)
    bid = burst_id.split("_")[1]
    return Scene(granule_id=f"S1_{bid}_IW2_{dt.strftime('%Y%m%dT%H%M%S')}_VV_{uid}-BURST", platform=platform,
                 direction=direction, relative_orbit=track, absolute_orbit=orbit, polarization="VV",
                 acquired_at=dt, product_type=kind, footprint=AOI, size_bytes=123456,
                 full_burst_id=burst_id if kind == "BURST" else None, subswath="IW2" if kind == "BURST" else None)


def sdk_product(*, ident="TEST_ONLY", polarization="VV+VH", kind="SLC", time="2020-01-04T00:00:00Z", track=64, direction="ASCENDING"):
    return SimpleNamespace(properties={
        "fileID": ident, "sceneName": ident, "platform": "Sentinel-1A", "flightDirection": direction,
        "pathNumber": track, "orbit": 32861, "polarization": polarization, "processingLevel": kind,
        "beamModeType": "IW", "startTime": time, "bytes": 12345,
        "burst": {"fullBurstID": "064_136231_IW2", "subswath": "IW2", "burstIndex": 0} if kind == "BURST" else {},
    }, geometry=AOI)


class FakeSDK:
    def __init__(self, pages):
        self.pages = pages
        self.kwargs = None
    def search_generator(self, **kwargs):
        self.kwargs = kwargs
        yield from self.pages


def discovery(request_model, scenes):
    return DiscoveryResult(query=request_model, processing_aoi=AOI, products=scenes, catalogue_complete=True)


@pytest.fixture(autouse=True)
def isolate_desktop_credentials(monkeypatch):
    """Tests must never access the current user's Windows Credential Manager."""
    from insar_monitor.credential_store import CredentialVault

    class MemoryStore:
        def __init__(self):
            self.values = {}
        def get(self, name):
            return self.values.get(name)
        def set(self, name, value):
            self.values[name] = value
        def delete(self, name):
            self.values.pop(name, None)

    original = CredentialVault.__init__
    def isolated(self, store=None):
        original(self, store if store is not None else MemoryStore())
    monkeypatch.setattr(CredentialVault, "__init__", isolated)
