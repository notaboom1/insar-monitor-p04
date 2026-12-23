from datetime import date
from types import SimpleNamespace

from insar_monitor import asf_availability as availability
from insar_monitor.models import SearchRequest


def query(**extra):
    return SearchRequest(aoi={"type": "Polygon", "coordinates": [
        [[30, 50], [30.1, 50], [30.1, 50.1], [30, 50.1], [30, 50]]]},
        start="2020-01-01", end="2020-02-01", reference_buffer_m=0, **extra)


def test_edges_find_inclusive_dates(monkeypatch):
    dates = [date(2018, 2, 3), date(2023, 7, 9)]

    class Source:
        def __init__(self, settings, **kwargs):
            pass

        def lookup(self, params, *, deadline):
            lo = date.fromisoformat(params["start"][:10])
            hi = date.fromisoformat(params["end"][:10])
            return [1] if any(lo <= day < hi for day in dates) else []

    monkeypatch.setattr(availability, "AsfHttpSource", Source)
    assert availability._edge({}, date(2014, 1, 1), date(2026, 12, 18), True, 1) == "2018-02-03"
    assert availability._edge({}, date(2014, 1, 1), date(2026, 12, 18), False, 1) == "2023-07-09"
    assert availability.burst_date_bounds(query()) == {
        "first_date": "2018-02-03", "last_date": "2023-07-09", "scope": "IW_BURSTS"}


def test_orbits_verify_bursts_and_report_incompleteness(monkeypatch):
    class Source:
        def __init__(self, settings, **kwargs):
            pass

        def lookup(self, params, *, deadline):
            if params["processingLevel"] == "SLC":
                return [{"properties": {"pathNumber": 64, "flightDirection": "ASCENDING"}}]
            return [1] if params["relativeOrbit"] == 64 else []

    monkeypatch.setattr(availability, "AsfHttpSource", Source)
    result = availability.available_orbits(query(), "BURST")
    assert result == {"orbits": [{"relative_orbit": 64, "directions": ["ASCENDING"]}],
                      "catalogue_complete": True}
