import json
from pathlib import Path


ASSETS = Path(__file__).resolve().parents[1] / "src" / "insar_monitor" / "desktop_web"


def test_bundled_place_labels_have_valid_coordinates_and_zoom():
    for name in ("places-ua.json", "places-world.json"):
        rows = json.loads((ASSETS / name).read_text(encoding="utf-8"))
        assert len(rows) > 7000
        for lon, lat, uk, en, zoom, priority in rows:
            assert -180 <= lon <= 180 and -85.052 <= lat <= 85.052
            assert isinstance(uk, str) and uk and isinstance(en, str) and en
            assert 0 <= zoom <= 14 and priority >= 0


def test_kyiv_and_smaller_ukrainian_settlements_are_available():
    rows = json.loads((ASSETS / "places-ua.json").read_text(encoding="utf-8"))
    kyiv = [row for row in rows if row[2] == "Київ" and row[4] <= 4]
    assert len(kyiv) == 1
    assert 30.4 < kyiv[0][0] < 30.8 and 50.3 < kyiv[0][1] < 50.6
    assert any(row[4] >= 11 for row in rows)
