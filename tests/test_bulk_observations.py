import csv
import io
import json
import xml.etree.ElementTree as ET
import zipfile

import h5py
import numpy as np
import pytest

from insar_monitor.bulk_observations import validate_selection, write_selection


def template(kind):
    return {
        "schema_version": "insar-observation-bundle/1",
        "product": {"job_id": "run", "product_index": 0, "kind": kind, "directory": "product"},
        "processing": {}, "artifacts": [], "geometry_time_contract": {}, "grid": {"grid_id": "grid"},
        "time": {"date_labels": ["20200101", "20200201"], "acquisition_instants_utc": [None, None]},
        "spatial": {"row": 0, "column": 0}, "spatial_reference": None, "selection": {},
        "measurement": {"declared_unit_conversion": {"scale": 1000 if kind == "sbas" else 1},
                        "velocity_conversion": {"scale": 1000 if kind == "sbas" else 1},
                        "displacement_positive": "toward_satellite"},
        "metadata": {}, "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
        "epochs": [{"date_label": "20200101", "valid": True, "displacement_mm": 0}],
        "export_uncertainty_available": True, "export_project": {"id": "project"},
    }


@pytest.fixture
def sources(tmp_path):
    sbas, ps = tmp_path / "sbas.h5", tmp_path / "ps.h5"
    with h5py.File(sbas, "w") as f:
        f["velocity"] = [[.001, .002], [.003, .004]]
        f["velocityStd"] = np.full((2, 2), .0001)
        f["status"] = [[1, 0], [1, 1]]
        f["timeseries"] = np.arange(8).reshape(2, 2, 2) / 1000
        f["timeseriesStd"] = np.full((2, 2, 2), .0002)
    with h5py.File(ps, "w") as f:
        f["point_ids"] = np.array([9007199254740993, 2], dtype=np.int64)
        f["xy_m"] = [[1, 2], [3, 4]]
        f["velocity_mm_year"] = [2., 4.]
        f["velocity_std_mm_year"] = [.1, .2]
        f["fit_ok"] = [True, False]
        f["displacement_mm"] = [[0., 3.], [0., 5.]]
    return sbas, ps


def export(tmp_path, source, kind, selection, fmt):
    output = tmp_path / ("export." + fmt)
    progress = []
    count = write_selection(output, source, template(kind), selection, fmt,
                            lambda *args: progress.append(args), lambda: False)
    assert progress
    return output, count


def test_csv_filtered_and_group(tmp_path, sources):
    output, count = export(tmp_path, sources[0], "sbas",
                           {"scope": "filtered", "filters": {"velocity_min": 2, "valid_only": True}}, "csv")
    assert count == 2
    with zipfile.ZipFile(output) as archive:
        rows = list(csv.DictReader(io.StringIO(archive.read("observations.csv").decode("utf-8-sig"))))
        meta = json.loads(archive.read("metadata.json"))
    assert len(rows) == 4 and rows[0]["velocity_mm_year"] == "3.0"
    assert rows[0]["standard_deviation_mm"] == "0.2"
    assert meta["exported_points"] == 2 and meta["scientific_readiness"] == "NOT_VALIDATED"
    _, count = export(tmp_path, sources[0], "sbas",
                      {"scope": "group", "points": [{"row": 0, "column": 1}]}, "csv")
    assert count == 1


def test_xlsx_preserves_large_ids_and_valid_xml(tmp_path, sources):
    output, count = export(tmp_path, sources[1], "ps",
                           {"scope": "group", "points": [{"point_id": "9007199254740993"}]}, "xlsx")
    assert count == 1
    with zipfile.ZipFile(output) as archive:
        for name in archive.namelist():
            ET.fromstring(archive.read(name))
        assert b"9007199254740993" in archive.read("xl/worksheets/sheet1.xml")
        assert b"20200201" in archive.read("xl/worksheets/sheet2.xml")
        assert b"NOT_VALIDATED" in archive.read("xl/worksheets/sheet3.xml")


def test_invalid_selections_and_cancel(tmp_path, sources):
    with pytest.raises(ValueError):
        validate_selection({"scope": "group", "points": [{"point_id": "02"}]}, "ps")
    with pytest.raises(ValueError):
        validate_selection({"scope": "filtered", "filters": {"velocity_min": 4, "velocity_max": 2}}, "sbas")
    with pytest.raises(ValueError, match="cancelled"):
        write_selection(tmp_path / "cancel.zip", sources[0], template("sbas"), {"scope": "all"},
                        "csv", lambda *args: None, lambda: True)


def test_large_workbook_splits_without_losing_rows(tmp_path, sources, monkeypatch):
    monkeypatch.setattr("insar_monitor.bulk_observations.EXCEL_ROWS", 3)
    output, count = export(tmp_path, sources[0], "sbas", {"scope": "all"}, "xlsx")
    assert count == 4
    with zipfile.ZipFile(output) as archive:
        sheets = [name for name in archive.namelist() if name.startswith("xl/worksheets/")]
        assert len(sheets) == 7  # two point sheets, four series sheets, metadata
        assert sum(archive.read(name).count(b"<row ") - 1 for name in sheets[:-1]) == 12


def test_verified_geographic_lookup(tmp_path, sources):
    geometry = tmp_path / "geometry.h5"
    with h5py.File(geometry, "w") as f:
        f["latitude"] = [[1., 2.], [3., 4.]]
        f["longitude"] = [[10., 20.], [30., 40.]]
    output = tmp_path / "geo.zip"
    write_selection(output, sources[0], template("sbas"),
                    {"scope": "group", "points": [{"row": 1, "column": 0}]},
                    "csv", lambda *args: None, lambda: False, geometry_source=geometry)
    with zipfile.ZipFile(output) as archive:
        row = next(csv.DictReader(io.StringIO(archive.read("observations.csv").decode("utf-8-sig"))))
    assert row["latitude_deg"] == "3.0" and row["longitude_deg"] == "30.0"
