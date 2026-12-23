from types import SimpleNamespace
from datetime import datetime, timezone

import pytest

from insar_monitor.http_source import CatalogueProtocolError
from insar_monitor.parent_slc import prepare_parent_slcs, catalogued_slc_archive
from insar_monitor.catalogue import _frame_number


PARENT = "S1A_IW_SLC__1SDV_20230418T162827_20230418T162854_048153_05CA1A_A7E1"
GROUP = "S1A_IWDV_0372_0379_048153_131"
IDS = ["S1_279916_IW1_20230418T162849_VV_A7E1-BURST",
       "S1_279917_IW1_20230418T162850_VV_A7E1-BURST"]
URL = f"https://datapool.asf.alaska.edu/SLC/SA/{PARENT}.zip"


@pytest.mark.parametrize("raw,expected", [(373, 373), ("0373", 373), (None, None),
                                         (True, None), ("bad", None), (7201, None)])
def test_optional_frame_number(raw, expected):
    assert _frame_number(raw) == expected


def test_archive_exposes_frame():
    scene = SimpleNamespace(granule_id=PARENT, product_type="SLC", platform="Sentinel-1A",
        absolute_orbit=48153, relative_orbit=131, url=URL, size_bytes=123,
        available_polarizations=["VV"], footprint={}, frame_number=373,
        direction="DESCENDING", acquired_at=datetime(2023, 4, 18, tzinfo=timezone.utc))
    assert catalogued_slc_archive(scene)["frame_number"] == 373


def feature(**properties):
    return {"properties": properties}


class Source:
    def __init__(self):
        self.bursts = [feature(sceneName=i, processingLevel="BURST", groupID=GROUP, orbit=48153,
                               url=f"https://sentinel1-burst.asf.alaska.edu/{PARENT}/IW1/VV/{n}.tiff")
                       for n, i in enumerate(IDS, 7)]
        self.slcs = [feature(sceneName=PARENT, processingLevel="SLC", groupID=GROUP,
                             url=URL, bytes="4417006397", polarization="VV+VH")]
        self.calls = []

    def lookup(self, params, *, deadline):
        self.calls.append(params)
        return self.bursts if "granule_list" in params else self.slcs


def prepare(ids, source):
    return prepare_parent_slcs(ids, source=source, settings=SimpleNamespace(search_deadline_s=60))


def test_resolves_and_deduplicates_original_archive():
    source = Source()
    result = prepare(IDS, source)
    assert len(result) == 1
    assert result[0]["url"] == URL
    assert result[0]["bytes"] == 4417006397
    assert result[0]["burst_ids"] == IDS
    assert len(source.calls) == 2


@pytest.mark.parametrize("ids", [[], ["../bad"], [IDS[0], IDS[0]], IDS * 11])
def test_rejects_invalid_selection(ids):
    with pytest.raises(ValueError):
        prepare(ids, Source())


def test_rejects_untrusted_archive_and_incomplete_bursts():
    source = Source()
    source.slcs[0]["properties"]["url"] = "https://example.org/archive.zip"
    with pytest.raises(CatalogueProtocolError):
        prepare(IDS, source)
    source = Source()
    source.bursts.pop()
    with pytest.raises(CatalogueProtocolError):
        prepare(IDS, source)


def test_rejects_mismatched_orbit_and_duplicate_parent():
    source = Source()
    source.bursts[0]["properties"]["orbit"] = 123
    with pytest.raises(CatalogueProtocolError):
        prepare(IDS, source)
    source = Source()
    source.slcs *= 2
    with pytest.raises(CatalogueProtocolError):
        prepare(IDS, source)
