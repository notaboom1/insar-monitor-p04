from __future__ import annotations

import builtins
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from insar_monitor.processing.hdf5_validation import (
    _connected_cycle_basis,
    _tiles,
    validate_mintpy_hdf5_products,
)


DATES = ["20200101", "20200113", "20200125"]
PAIRS = [(DATES[0], DATES[1]), (DATES[0], DATES[2]), (DATES[1], DATES[2])]
ENGINE_BUILD = "c" * 64


def _scope():
    return {
        "dates": DATES,
        "pairs": PAIRS,
        "grid": {"length": 2, "width": 3, "coordinate_mode": "RADAR"},
        "reference_date": DATES[0],
        "reference_pixel": {"x": 0, "y": 0},
        "units": {"timeseries": "m", "velocity": "m/year"},
        "mask_rule_sha256": "a" * 64,
        "orbit_direction": "DESCENDING",
    }


def test_tile_iterator_never_exceeds_byte_budget():
    tiles = list(_tiles(7, 11, itemsize=4, max_tile_bytes=80))
    assert tiles
    assert all((y.stop - y.start) * (x.stop - x.start) * 4 <= 80 for y, x in tiles)
    assert sum((y.stop-y.start)*(x.stop-x.start) for y, x in tiles) == 77


def test_fundamental_cycle_basis_is_signed_and_not_only_a_count():
    cycles, components = _connected_cycle_basis(PAIRS)
    assert components == 1
    assert len(cycles) == 1
    assert len(cycles[0]) == 3
    assert {edge for edge, _sign in cycles[0]} == {0, 1, 2}
    assert sum(sign for _edge, sign in cycles[0]) in {-1, 1}


def test_missing_h5py_is_reported_as_blocked_not_pass(tmp_path, monkeypatch):
    original_import = builtins.__import__

    def import_without_h5py(name, *args, **kwargs):
        if name == "h5py":
            raise ImportError("simulated missing h5py")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_without_h5py)
    report = validate_mintpy_hdf5_products(tmp_path, _scope())
    assert report["status"] == "BLOCKED"
    assert report["scientific_readiness"] == "NOT_VALIDATED"
    assert any(item["code"] == "H5PY_RUNTIME_MISSING" for item in report["issues"])


def _attrs(handle, file_type, *, orbit=True, unit=None, ref=False):
    handle.attrs["FILE_TYPE"] = file_type
    handle.attrs["LENGTH"] = 2
    handle.attrs["WIDTH"] = 3
    if orbit:
        handle.attrs["ORBIT_DIRECTION"] = "DESCENDING"
    if unit is not None:
        handle.attrs["UNIT"] = unit
    if ref:
        handle.attrs["REF_DATE"] = DATES[0]
        handle.attrs["REF_X"] = 0
        handle.attrs["REF_Y"] = 0


def _write_hdf5_products(work: Path):
    h5py = pytest.importorskip("h5py")
    inputs = work / "inputs"
    inputs.mkdir(parents=True)
    pair_dates = np.asarray([[a.encode(), b.encode()] for a, b in PAIRS], dtype="S8")
    with h5py.File(inputs / "ifgramStack.h5", "w") as f:
        _attrs(f, "ifgramStack")
        f.create_dataset("date", data=pair_dates)
        phase = np.zeros((3, 2, 3), dtype=np.float32)
        phase[2, 0, 1] = 2 * np.pi
        f.create_dataset("unwrapPhase", data=phase)
        f.create_dataset("coherence", data=np.full((3, 2, 3), 0.75, dtype=np.float32))
        f.create_dataset("connectComponent", data=np.ones((3, 2, 3), dtype=np.int16))
        f.create_dataset("dropIfgram", data=np.ones(3, dtype=np.bool_))
        f.create_dataset("bperp", data=np.zeros(3, dtype=np.float32))
    with h5py.File(work / "timeseries.h5", "w") as f:
        _attrs(f, "timeseries", unit="m", ref=True)
        f.create_dataset("date", data=np.asarray([d.encode() for d in DATES], dtype="S8"))
        f.create_dataset("timeseries", data=np.zeros((3, 2, 3), dtype=np.float32))
        f.create_dataset("bperp", data=np.zeros(3, dtype=np.float32))
    with h5py.File(work / "velocity.h5", "w") as f:
        _attrs(f, "velocity", orbit=False, unit="m/year", ref=True)
        f.create_dataset("velocity", data=np.zeros((2, 3), dtype=np.float32))
    with h5py.File(work / "temporalCoherence.h5", "w") as f:
        _attrs(f, "temporalCoherence", orbit=False)
        f.create_dataset("temporalCoherence", data=np.full((2, 3), 0.8, dtype=np.float32))
    with h5py.File(work / "maskTempCoh.h5", "w") as f:
        _attrs(f, "mask", orbit=False)
        f.create_dataset("mask", data=np.ones((2, 3), dtype=np.bool_))
    with h5py.File(inputs / "geometryRadar.h5", "w") as f:
        _attrs(f, "geometry")
        f.create_dataset("height", data=np.zeros((2, 3), dtype=np.float32))
        f.create_dataset("latitude", data=np.full((2, 3), 52.0, dtype=np.float32))
        f.create_dataset("longitude", data=np.full((2, 3), 4.8, dtype=np.float32))
        f.create_dataset("incidenceAngle", data=np.full((2, 3), 43.0, dtype=np.float32))
        f.create_dataset("azimuthAngle", data=np.full((2, 3), -99.0, dtype=np.float32))

    from insar_monitor.processing.launch_contract import canonical_sha256

    receipt = {
        "schema_version": "1.0", "kind": "INSAR_LAUNCH_RECEIPT", "adapter": "mintpy",
        "status": "READY_TO_LAUNCH", "contract": {}, "inputs": [{"sha256": "1" * 64}],
        "evidence_files": [{"sha256": "2" * 64}],
        "engine": {"declared": {"build_digest": ENGINE_BUILD}},
    }
    receipt["receipt_sha256"] = canonical_sha256(receipt)
    receipt_path = work / "launch.json"
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
    artifacts = {}
    for relative in (
        "inputs/ifgramStack.h5", "timeseries.h5", "velocity.h5",
        "temporalCoherence.h5", "maskTempCoh.h5", "inputs/geometryRadar.h5",
    ):
        artifacts[relative] = hashlib.sha256((work / relative).read_bytes()).hexdigest()
    record = {
        "status": "SUCCEEDED", "launch_receipt": str(receipt_path.resolve()),
        "launch_receipt_sha256": receipt["receipt_sha256"],
        "process": {"returncode": 0, "timed_out": False, "cancelled": False,
                    "process_tree_stopped": True},
        "outputs": {"artifacts": artifacts},
    }
    (work / "mintpy-execution-record.json").write_text(json.dumps(record), encoding="utf-8")
    return receipt_path


def test_semantic_validator_checks_grid_lineage_support_and_pixel_cycles(tmp_path):
    receipt_path = _write_hdf5_products(tmp_path)
    report = validate_mintpy_hdf5_products(tmp_path, _scope(), launch_receipt_path=receipt_path,
                                          max_tile_bytes=32)
    assert report["status"] == "STRUCTURAL_VALIDATION_COMPLETE"
    assert report["structural_check_status"] == "PASS"
    assert report["scientific_readiness"] == "NOT_VALIDATED"
    assert report["scientific_acceptance"] is False
    assert report["lineage"]["status"] == "VERIFIED"
    assert report["checks"]["coherence"]["status"] == "DESCRIPTIVE_ONLY"
    closure = report["checks"]["temporal_phase_closure"]
    assert closure["diagnostic_cycle_count"] == 1
    assert closure["cycles"][0]["common_valid_pixel_count"] == 6
    integer_hist = closure["cycles"][0]["integer_closure_cycle_histogram"]
    assert sum(abs(int(value)) * count for value, count in integer_hist.items()) == 1


def test_semantic_validator_rejects_wrong_dates_and_empty_valid_support(tmp_path):
    h5py = pytest.importorskip("h5py")
    receipt_path = _write_hdf5_products(tmp_path)
    with h5py.File(tmp_path / "timeseries.h5", "r+") as f:
        f["date"][1] = b"20200114"
    with h5py.File(tmp_path / "maskTempCoh.h5", "r+") as f:
        f["mask"][...] = 0
    report = validate_mintpy_hdf5_products(tmp_path, _scope(), launch_receipt_path=receipt_path)
    codes = {item["code"] for item in report["issues"]}
    assert report["structural_check_status"] == "FAIL"
    assert "ACQUISITION_DATES_MISMATCH" in codes
    assert "MASK_SUPPORT_EMPTY" in codes
    assert report["scientific_readiness"] == "NOT_VALIDATED"
