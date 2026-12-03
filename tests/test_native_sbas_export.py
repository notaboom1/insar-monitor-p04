"""Real file exports from a synthetic, explicitly non-science-accepted run."""
import csv
from dataclasses import replace
from datetime import date, timedelta
import hashlib
import json
import os
from pathlib import Path

import h5py
import numpy as np
import pytest

from insar_monitor.processing import native_sbas_export as export
from insar_monitor.processing.native_sbas_io import create_native_stack
from insar_monitor.processing.native_sbas_workflow import (
    NativeSBASConfig, NativeSBASWorkflowError, run_native_sbas, verify_native_sbas_output,
)
from test_native_sbas_workflow import config, input_stack


def run(tmp_path, *, uncertainty="provided", height=2, instants=False):
    source = input_stack(tmp_path, provided=uncertainty == "provided", height=height)
    if instants:
        with h5py.File(source, "r+") as file:
            file.attrs["TIME_BASIS"] = "UTC_INSTANT"
            file["dates"][:] = np.asarray(["2020-01-01T12:00:00Z", "2020-01-02T12:00:01Z",
                                           "2020-01-03T12:00:02Z"], dtype="S40")
    directory = tmp_path / "run"
    report = run_native_sbas(source, directory, config=replace(config(), uncertainty_mode=uncertainty))
    return directory, report


def rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def refresh_hash(directory):
    path = directory / "run.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    product = directory / "native_sbas.h5"
    document["product"]["sha256"] = hashlib.sha256(product.read_bytes()).hexdigest()
    document["product"]["bytes"] = product.stat().st_size
    path.write_text(json.dumps(document))


def test_csv_exports_only_solved_pixels_and_preserves_numeric_zero_and_units(tmp_path):
    directory, report = run(tmp_path)
    before = {name: (directory / name).read_bytes() for name in ("run.json", "native_sbas.h5")}
    target = tmp_path / "trajectory.csv"
    result = export.export_native_sbas_csv(directory, target)
    data = rows(target)
    assert tuple(data[0]) == export.CSV_FIELDS
    assert result["rows"] == report["pixel_counts"]["SOLVED"] * 3 == len(data)
    assert result["scientific_readiness"] == "NOT_VALIDATED" and result["scientific_acceptance"] is False
    assert all(row["status"] == "SOLVED" and row["scientific_readiness"] == "NOT_VALIDATED" for row in data)
    assert {(int(row["row"]), int(row["col"])) for row in data} == {(0, 1), (0, 2), (0, 4), (1, 0), (1, 1), (1, 2), (1, 4)}
    assert [(int(row["row"]), int(row["col"]), row["epoch"]) for row in data] == sorted(
        (int(row["row"]), int(row["col"]), row["epoch"]) for row in data)
    trajectory = [row for row in data if row["row"] == "0" and row["col"] == "1"]
    np.testing.assert_allclose([float(row["los_m"]) for row in trajectory], [0, .001, .003], atol=1e-15)
    assert float(trajectory[1]["velocity_m_per_year"]) == pytest.approx(.0015 * 365.25)
    assert float(trajectory[1]["velocity_std_m_per_year"]) == pytest.approx(np.sqrt(1e-6 / 6) * 365.25)
    assert all(row["los_m"] == "0" for row in data if row["col"] == "4")
    assert result["sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()
    assert before == {name: (directory / name).read_bytes() for name in before}


def test_csv_blank_unknown_uncertainty_and_explicit_reference_anchor(tmp_path):
    directory, report = run(tmp_path, uncertainty="none")
    target = tmp_path / "reference.csv"
    export.export_native_sbas_csv(directory, target, include_reference=True)
    data = rows(target)
    assert len(data) == (report["pixel_counts"]["SOLVED"] + 1) * 3
    anchors = [row for row in data if row["status"] == "REFERENCE_ANCHOR"]
    assert len(anchors) == 3
    assert all(row["row"] == row["col"] == row["los_m"] == row["los_std_m"] == "0" for row in anchors)
    solved = [row for row in data if row["status"] == "SOLVED"]
    assert all(row["los_std_m"] == "" for row in solved if row["epoch"] != "2020-01-01")
    assert all(row["velocity_std_m_per_year"] == "" for row in solved)


def test_exports_verify_source_before_creation_and_reject_hash_tampering(tmp_path, monkeypatch):
    directory, _ = run(tmp_path)
    original = export.verify_native_sbas_output
    calls = []

    def verify(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(export, "verify_native_sbas_output", verify)
    export.export_native_sbas_csv(directory, tmp_path / "good.csv")
    export.export_native_sbas_mintpy(directory, tmp_path / "good-profile")
    assert calls == [directory, directory]
    with h5py.File(directory / "native_sbas.h5", "r+") as file:
        file["timeseries"][1, 0, 1] = 42
    with pytest.raises(NativeSBASWorkflowError, match="OUTPUT_VERIFICATION_FAILED"):
        export.export_native_sbas_csv(directory, tmp_path / "bad.csv")
    assert not (tmp_path / "bad.csv").exists()


def test_receipt_cannot_misattribute_the_native_engine(tmp_path):
    directory, _ = run(tmp_path)
    receipt = directory / "run.json"
    report = json.loads(receipt.read_text(encoding="utf-8"))
    report["engine"]["id"] = "mintpy"
    receipt.write_text(json.dumps(report))
    with pytest.raises((export.NativeSBASExportError, NativeSBASWorkflowError),
                       match="EXPORT_INPUT_INVALID|OUTPUT_VERIFICATION_FAILED"):
        export.export_native_sbas_csv(directory, tmp_path / "misattributed.csv")
    assert not (tmp_path / "misattributed.csv").exists()


def test_export_reads_bounded_spatial_slices_instead_of_full_trajectories(tmp_path, monkeypatch):
    directory, _ = run(tmp_path, height=3)
    monkeypatch.setattr(export, "TILE_ROWS", 1)
    monkeypatch.setattr(export, "TILE_COLUMNS", 2)
    original = h5py.Dataset.__getitem__
    slices = []

    def bounded(dataset, key, *args, **kwargs):
        if dataset.name in ("/timeseries", "/timeseriesStd"):
            assert isinstance(key, tuple) and len(key) == 3
            assert key[1].stop - key[1].start <= 1 and key[2].stop - key[2].start <= 2
            slices.append(key)
        return original(dataset, key, *args, **kwargs)

    monkeypatch.setattr(h5py.Dataset, "__getitem__", bounded)
    export.export_native_sbas_csv(directory, tmp_path / "tiles.csv")
    export.export_native_sbas_mintpy(directory, tmp_path / "tiles-profile")
    assert len(slices) >= 36


def test_mintpy_profile_dates_units_masking_and_engine_provenance(tmp_path):
    directory, report = run(tmp_path)
    target = tmp_path / "mintpy-profile"
    result = export.export_native_sbas_mintpy(directory, target)
    assert result == json.loads((target / "export.json").read_text(encoding="utf-8"))
    assert result["state"] == "COMPLETED" and result["mintpy_executed"] is False
    with h5py.File(target / "timeseries.h5", "r") as ts, h5py.File(target / "velocity.h5", "r") as velocity:
        assert set(ts) == {"date", "timeseries"}
        assert set(velocity) == {"velocity", "velocityStd"}
        assert ts["date"].dtype == np.dtype("S8")
        assert ts["date"][:].tolist() == [b"20200101", b"20200102", b"20200103"]
        assert ts["timeseries"].dtype == np.dtype("f4") and velocity["velocity"].dtype == np.dtype("f4")
        assert ts.attrs["FILE_TYPE"] == "timeseries" and ts.attrs["UNIT"] == "m"
        assert velocity.attrs["FILE_TYPE"] == "velocity" and velocity.attrs["UNIT"] == "m/year"
        assert ts.attrs["REF_DATE"] == "20200101" and ts.attrs["REF_X"] == ts.attrs["REF_Y"] == "0"
        assert velocity.attrs["DATE12"] == "20200101_20200103"
        assert ts.attrs["SCIENTIFIC_READINESS"] == "NOT_VALIDATED"
        assert ts.attrs["ENGINE_ID"] == report["engine"]["id"] and ts.attrs["MINTPY_EXECUTED"] == "False"
        assert not {"X_FIRST", "Y_FIRST", "X_STEP", "Y_STEP", "EPSG", "CENTER_LINE_UTC"} & set(ts.attrs)
        np.testing.assert_allclose(ts["timeseries"][:, 0, 1], [0, .001, .003], rtol=1e-7, atol=1e-12)
        np.testing.assert_array_equal(ts["timeseries"][:, 0, 4], np.zeros(3))
        assert np.isnan(ts["timeseries"][:, 0, 0]).all()  # Reference omitted explicitly.
        assert np.isnan(ts["timeseries"][:, 0, 3]).all()  # Disconnected pixel.
        assert velocity["velocity"][0, 1] == pytest.approx(.0015 * 365.25, rel=1e-7)
    for name, product in result["products"].items():
        assert product["sha256"] == hashlib.sha256((target / name).read_bytes()).hexdigest()


def test_mintpy_profile_preserves_unknown_uncertainty_and_optional_reference(tmp_path):
    directory, _ = run(tmp_path, uncertainty="none")
    target = tmp_path / "profile"
    export.export_native_sbas_mintpy(directory, target, include_reference=True)
    with h5py.File(target / "timeseries.h5", "r") as ts, h5py.File(target / "velocity.h5", "r") as velocity:
        np.testing.assert_array_equal(ts["timeseries"][:, 0, 0], np.zeros(3))
        assert np.isnan(velocity["velocityStd"][0, 1])
        assert velocity["velocityStd"][0, 0] == 0


def test_csv_keeps_exact_utc_instants_and_mintpy_profile_refuses_truncation(tmp_path):
    directory, _ = run(tmp_path, instants=True)
    export.export_native_sbas_csv(directory, tmp_path / "instants.csv")
    assert {row["time_basis"] for row in rows(tmp_path / "instants.csv")} == {"UTC_INSTANT"}
    assert {row["epoch"] for row in rows(tmp_path / "instants.csv")} == {
        "2020-01-01T12:00:00Z", "2020-01-02T12:00:01Z", "2020-01-03T12:00:02Z"}
    with pytest.raises(export.NativeSBASExportError, match="MINTPY_TIME_BASIS_UNSUPPORTED"):
        export.export_native_sbas_mintpy(directory, tmp_path / "bad-profile")
    assert not (tmp_path / "bad-profile").exists()


def test_300_epoch_run_verifies_and_exports_without_truncating_values_or_dates(tmp_path):
    epochs = 300
    pairs = np.asarray(
        [(i, i + 1) for i in range(epochs - 1)]
        + [(i, i + 2) for i in range(epochs - 2)], dtype=np.int64,
    )
    dates = [(date(2020, 1, 1) + timedelta(days=i)).isoformat() for i in range(epochs)]
    truth = np.arange(epochs, dtype=np.float64) * 0.00002
    values = np.zeros((len(pairs), 1, 3), dtype=np.float64)
    values[:, 0, 1] = truth[pairs[:, 1]] - truth[pairs[:, 0]]
    valid = np.ones(values.shape, dtype=bool)
    valid[:, :, 2] = False  # Explicit NoData pixel remains outside the export.
    source = tmp_path / "large-network.h5"
    create_native_stack(source, dates, pairs, values, valid,
                        time_basis="UTC_DATE", components=np.ones(values.shape, dtype=np.uint8),
                        metadata={"test_only": True, "purpose": "300_epoch_export_contract"})

    directory = tmp_path / "large-result"
    config = NativeSBASConfig(reference_pixel=(0, 0), reference_epoch=0, uncertainty_mode="none",
                              tile_columns=1, max_tile_bytes=256 * 1024, store_residuals=False)
    report = run_native_sbas(source, directory, config=config)
    assert report["shape"] == {"epochs": 300, "ifgrams": 597, "height": 1, "width": 3}
    assert verify_native_sbas_output(directory)["status"] == "INTEGRITY_VERIFIED"

    csv_path = tmp_path / "large.csv"
    csv_report = export.export_native_sbas_csv(directory, csv_path)
    csv_rows = rows(csv_path)
    assert csv_report["rows"] == 300 and len(csv_rows) == 300
    assert [row["epoch"] for row in csv_rows] == dates
    assert {row["col"] for row in csv_rows} == {"1"}
    np.testing.assert_allclose([float(row["los_m"]) for row in csv_rows], truth, atol=1e-14)
    assert csv_rows[0]["los_std_m"] == "0"  # Reference epoch is an exact relative zero.
    assert all(row["los_std_m"] == "" for row in csv_rows[1:])

    profile = tmp_path / "large-profile"
    export_report = export.export_native_sbas_mintpy(directory, profile)
    assert export_report["state"] == "COMPLETED"
    with h5py.File(directory / "native_sbas.h5", "r") as native, \
            h5py.File(profile / "timeseries.h5", "r") as mintpy:
        assert mintpy["date"].shape == (300,)
        assert mintpy["date"][0] == b"20200101" and mintpy["date"][-1] == b"20201026"
        np.testing.assert_allclose(mintpy["timeseries"][:, 0, 1], native["timeseries"][:, 0, 1],
                                   rtol=1e-7, atol=1e-10)
        assert np.isnan(native["timeseries"][:, 0, 2]).all()
        assert np.isnan(mintpy["timeseries"][:, 0, 2]).all()


@pytest.mark.parametrize("kind", ["csv", "mintpy"])
def test_exports_reject_existing_paths_and_immutable_input_overlap(tmp_path, kind):
    directory, _ = run(tmp_path)
    method = export.export_native_sbas_csv if kind == "csv" else export.export_native_sbas_mintpy
    target = tmp_path / "existing"
    target.write_bytes(b"preserve existing evidence")
    with pytest.raises(export.NativeSBASExportError, match="EXPORT_EXISTS"):
        method(directory, target)
    assert target.read_bytes() == b"preserve existing evidence"
    with pytest.raises(export.NativeSBASExportError, match="EXPORT_INPUT_OVERLAP"):
        method(directory, directory / "export")
    assert not (directory / "export").exists()


def test_atomic_csv_does_not_clobber_a_concurrent_output(tmp_path, monkeypatch):
    directory, _ = run(tmp_path)
    target = tmp_path / "concurrent.csv"
    original = os.link

    def race(source, destination):
        Path(destination).write_bytes(b"concurrent output")
        return original(source, destination)

    monkeypatch.setattr(export.os, "link", race)
    with pytest.raises(export.NativeSBASExportError, match="EXPORT_EXISTS"):
        export.export_native_sbas_csv(directory, target)
    assert target.read_bytes() == b"concurrent output"
    assert not list(tmp_path.glob(".native-sbas-export-*"))


def test_export_size_bound_is_checked_before_output_creation(tmp_path, monkeypatch):
    directory, _ = run(tmp_path)
    monkeypatch.setattr(export, "MAX_EXPORT_BYTES", 32)
    with pytest.raises(export.NativeSBASExportError, match="EXPORT_SIZE_LIMIT"):
        export.export_native_sbas_csv(directory, tmp_path / "too-big.csv")
    with pytest.raises(export.NativeSBASExportError, match="EXPORT_SIZE_LIMIT"):
        export.export_native_sbas_mintpy(directory, tmp_path / "too-big-profile")
    assert not (tmp_path / "too-big.csv").exists() and not (tmp_path / "too-big-profile").exists()


def test_mintpy_float32_range_failure_has_no_completed_receipt(tmp_path):
    directory, _ = run(tmp_path)
    with h5py.File(directory / "native_sbas.h5", "r+") as file:
        file["timeseries"][1, 0, 1] = 1e100
    refresh_hash(directory)
    target = tmp_path / "overflow"
    with pytest.raises(export.NativeSBASExportError, match="EXPORT_NUMERIC_RANGE"):
        export.export_native_sbas_mintpy(directory, target)
    assert target.is_dir() and list(target.iterdir()) == []


def test_reader_detects_source_changes_before_publication(tmp_path, monkeypatch):
    directory, _ = run(tmp_path)
    original = export._tiles

    def changed(*args, **kwargs):
        for tile in original(*args, **kwargs):
            info = (directory / "run.json").stat()
            os.utime(directory / "run.json", ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))
            yield tile

    monkeypatch.setattr(export, "_tiles", changed)
    with pytest.raises(export.NativeSBASExportError, match="EXPORT_INPUT_CHANGED"):
        export.export_native_sbas_csv(directory, tmp_path / "changed.csv")
    assert not (tmp_path / "changed.csv").exists()
