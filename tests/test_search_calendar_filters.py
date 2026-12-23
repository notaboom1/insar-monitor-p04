from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from insar_monitor.catalogue import AsfCatalogue
from insar_monitor.models import SearchRequest

AOI = {"type": "Polygon", "coordinates": [[[30, 50], [30.01, 50], [30.01, 50.01], [30, 50.01], [30, 50]]]}
GROUP = "S1A_IWDV_0372_0379_048153_131"


def query(**kwargs):
    return SearchRequest(aoi=AOI, start="2023-04-18", end="2023-04-18", reference_buffer_m=0, **kwargs)


def raw(pol="VV+VH", group=GROUP):
    return SimpleNamespace(geometry=AOI, properties={
        "sceneName": "TEST_SLC", "fileID": "TEST_SLC", "platform": "Sentinel-1A",
        "flightDirection": "ASCENDING", "pathNumber": 64, "orbit": 48153,
        "polarization": pol, "processingLevel": "SLC", "beamModeType": "IW",
        "startTime": "2023-04-18T16:28:27Z", "groupID": group,
    })


def test_group_and_exact_slc_polarization_filters():
    q = query(group_id=GROUP, slc_polarization="VV+VH")
    result = AsfCatalogue.normalise([raw(), raw("HH+HV"), raw(group="OTHER")], q, AOI)
    assert len(result.products) == 1
    assert result.products[0].group_id == GROUP
    assert result.products[0].available_polarizations == ["VV", "VH"]


def test_any_slc_polarization_accepts_horizontal_products():
    result = AsfCatalogue.normalise([raw("HH+HV")], query(slc_polarization="ANY"), AOI)
    assert len(result.products) == 1
    assert result.products[0].polarization == "HH"


def test_invalid_group_and_calendar_period():
    with pytest.raises(ValidationError):
        query(group_id="bad group")
    q = query()
    assert (q.end - q.start).days == 1
