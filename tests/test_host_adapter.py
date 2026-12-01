"""Host admission tests only; process_stack is isolated at its public boundary.

The real numerical SAFE-to-stack path is tested separately. None of these
fixtures are presented as live data or production execution evidence.
"""
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest
import tifffile

from isce2_s1 import __version__
from isce2_s1.pipeline import PairConfig
from fixtures import DEFAULT_TIME, make_eof, make_safe, synthetic_orbit


path = Path(__file__).resolve().parents[1] / "integration/isce2_embedded.py"
spec = importlib.util.spec_from_file_location("host_adapter_under_test", path)
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)
BUILD_DIGEST = "e" * 64


def utc(time):
    return datetime.fromtimestamp(time, timezone.utc).isoformat()


def asset(path, root, kind, identifier, burst_id=None):
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    item = {"kind": kind, "source": "EXPLICIT_SYNTHETIC_TEST", "identifier": identifier,
            "relative_path": path.relative_to(root).as_posix(), "size_bytes": path.stat().st_size,
            "sha256": digest, "verified_size_bytes": path.stat().st_size, "verified_sha256": digest}
    if burst_id is not None:
        item["burst_id"] = burst_id
    return item


def write_raster(path, array, nodata):
    tifffile.imwrite(path, array, metadata=None, extratags=[
        (33550, "d", 3, (1., 1., 0.), False),
        (33922, "d", 6, (0., 0., 0., -10., 10., 0.), False),
        (34735, "H", 16, (1, 1, 0, 3, 1024, 0, 1, 2, 1025, 0, 1, 1, 2048, 0, 1, 4326), False),
        (42113, "s", 0, str(nodata), False),
    ])


def resign(manifest):
    manifest["preparation_id"] = adapter.preparation_digest(manifest)


def prepared_case(tmp_path):
    root = tmp_path / "inputs"
    root.mkdir()
    config = PairConfig(coregistration="geometry", backend="python", looks=(1, 1))
    acquisitions, paths, orbits = [], {}, []
    for index, time in enumerate([DEFAULT_TIME, DEFAULT_TIME + 12 * 86400]):
        aid = "acq-" + str(index)
        safe = make_safe(root / aid, start_time=time)
        eof = make_eof(root / (aid + ".EOF"), start_time=time)
        measurement = next((safe / "measurement").glob("*.tiff"))
        annotation = next((safe / "annotation").glob("*.xml"))
        acquisitions.append({"acquisition_id": aid, "scene_id": "SYNTHETIC_SCENE_" + str(index),
            "platform": "Sentinel-1A", "mode": "IW", "swath": "IW2", "polarization": "VV",
            "direction": "ASCENDING", "relative_orbit": 88, "start_utc": utc(time),
            "stop_utc": utc(time + .128), "burst_layout": ["BURST-1"],
            "assets": [asset(measurement, root, "SLC_BURST", aid + "-slc", "BURST-1"),
                       asset(annotation, root, "ANNOTATION", aid + "-annotation"),
                       asset(safe / "manifest.safe", root, "MANIFEST", aid + "-manifest")],
            "compatible_orbit_ids": [aid + "-orbit"]})
        orbits.append({"asset": asset(eof, root, "ORBIT", aid + "-orbit"), "orbit_type": "POEORB",
                       "platform": "Sentinel-1A", "valid_from_utc": utc(time - 80),
                       "valid_to_utc": utc(time + 80), "product_version": "TEST"})
        paths[aid] = {"safe": safe, "orbit": eof}
    dem_path, mask_path = root / "dem.tif", root / "mask.tif"
    write_raster(dem_path, np.full((20, 20), 100., np.float32), -9999.)
    mask = np.ones((20, 20), np.uint8)
    mask[0, 0] = 0
    write_raster(mask_path, mask, 255)
    grid = {"crs": "EPSG:4326", "width": 20, "height": 20,
            "geotransform": [-10., 1., 0., 10., 0., -1.], "grid_id": "SYNTHETIC_GRID"}
    manifest = {"schema_version": "1.0", "kind": "SAR_INPUT_PREPARATION_MANIFEST_NOT_PROCESSED",
                "status": "INPUTS_VERIFIED", "processing_executed": False,
                "scientific_readiness": "NOT_VALIDATED", "selected_plan_hash": "a" * 64,
                "source_commit": "synthetic_host_contract_test", "acquisitions": acquisitions,
                "orbits": orbits, "geoid": None, "height_conversion": "NONE",
                "expected_height_reference": "ELLIPSOIDAL_H",
                "dem": {"asset": asset(dem_path, root, "DEM", "dem"), "grid": grid,
                        "height_reference": "ELLIPSOIDAL_H", "height_units": "m",
                        "vertical_datum": "WGS84", "nodata": -9999., "version": "TEST"},
                "masks": [{"asset": asset(mask_path, root, "MASK", "mask"), "purpose": "VALID_SAMPLE",
                           "grid": grid, "parameters": {}, "values": {"valid": 1, "invalid": 0, "nodata": 255},
                           "exclusion_reasons": {"0": "Synthetic exclusion test"}}],
                "engine": {"name": "isce2-s1", "version": __version__, "build_digest": BUILD_DIGEST},
                "master_selection": {"master_acquisition_id": "acq-1"},
                "parameters": {"isce2_s1": json.loads(json.dumps(asdict(config))), "export_mintpy": False, "connections": 1}}
    resign(manifest)
    kwargs = {"acquisition_paths": paths, "asset_root": root, "dem_file": dem_path,
              "work_directory": tmp_path / "work", "config": config, "expected_build_digest": BUILD_DIGEST}
    return manifest, kwargs


def fake_boundary(monkeypatch):
    calls = []
    def engine(acquisitions, dem, output, **kwargs):
        calls.append((acquisitions, dem, output, kwargs))
        Path(output).mkdir()
        result = {"kind": "SYNTHETIC_ADAPTER_BOUNDARY_TEST_ONLY", "status": "COMPLETED",
                  "scientific_acceptance": False, "manifest_path": str(Path(output) / "manifest.json"), "exports": {}}
        (Path(output) / "manifest.json").write_text(json.dumps(result))
        return result
    monkeypatch.setattr(adapter, "process_stack", engine)
    return calls


def test_host_master_mapping_masks_and_identity(tmp_path, monkeypatch):
    manifest, kwargs = prepared_case(tmp_path)
    original = json.loads(json.dumps(manifest))
    calls = fake_boundary(monkeypatch)
    result = adapter.execute_embedded_stack(manifest, **kwargs)
    assert manifest == original
    assert len(calls) == 1
    _, terrain, _, arguments = calls[0]
    assert arguments["reference_date"] == "20240113"
    assert arguments["connections"] == 1
    assert np.isnan(terrain.heights[-1, 0]) and np.isfinite(terrain.heights[0, 0])
    assert result["master_acquisition_id"] == "acq-1"
    assert result["preparation_id"] == manifest["preparation_id"]
    assert result["acquisition_dates"] == {"acq-0": "20240101", "acq-1": "20240113"}
    assert result["masks_applied"][0]["accepted_cells"] == 399
    assert result["scientific_acceptance"] is False


@pytest.mark.parametrize("mutation,code", [
    (lambda m: m.update(status="COMPLETE"), "PREPARATION_NOT_VERIFIED"),
    (lambda m: m["engine"].update(name="ISCE2"), "ENGINE_MISMATCH"),
    (lambda m: m["engine"].update(version="99"), "ENGINE_MISMATCH"),
    (lambda m: m["engine"].update(build_digest="b" * 64), "ENGINE_BUILD_MISMATCH"),
    (lambda m: m["dem"].update(height_reference="ORTHOMETRIC_H"), "DEM_CONVERSION_REQUIRED"),
    (lambda m: m.update(masks=[]), "MASK_REQUIRED"),
    (lambda m: m["master_selection"].update(master_acquisition_id="unknown"), "MASTER_NOT_IN_STACK"),
    (lambda m: m["parameters"].update(export_mintpy=True), "PARAMETERS_MISMATCH"),
    (lambda m: m["parameters"].update(ignored_flag=True), "PARAMETERS_UNSUPPORTED"),
])
def test_admission_rejects_before_engine(tmp_path, monkeypatch, mutation, code):
    manifest, kwargs = prepared_case(tmp_path)
    calls = fake_boundary(monkeypatch)
    mutation(manifest)
    resign(manifest)
    with pytest.raises(adapter.EmbeddedAdapterError, match=code):
        adapter.execute_embedded_stack(manifest, **kwargs)
    assert not calls and not kwargs["work_directory"].exists()


def test_preparation_hash_tampering_rejected(tmp_path, monkeypatch):
    manifest, kwargs = prepared_case(tmp_path)
    calls = fake_boundary(monkeypatch)
    manifest["parameters"]["connections"] = 3
    with pytest.raises(adapter.EmbeddedAdapterError, match="PREPARATION_ID_MISMATCH"):
        adapter.execute_embedded_stack(manifest, **kwargs)
    assert not calls


def test_changed_asset_rejected(tmp_path, monkeypatch):
    manifest, kwargs = prepared_case(tmp_path)
    calls = fake_boundary(monkeypatch)
    measurement = next((kwargs["acquisition_paths"]["acq-0"]["safe"] / "measurement").glob("*.tiff"))
    with measurement.open("ab") as stream:
        stream.write(b"changed after preparation")
    with pytest.raises(adapter.EmbeddedAdapterError, match="ASSET_CHANGED"):
        adapter.execute_embedded_stack(manifest, **kwargs)
    assert not calls


def test_reassembled_tiff_requires_new_preparation(tmp_path, monkeypatch):
    manifest, kwargs = prepared_case(tmp_path)
    calls = fake_boundary(monkeypatch)
    other = make_safe(tmp_path / "different-staging", data=np.full((64, 80), 2 + 3j, np.complex64))
    kwargs["acquisition_paths"]["acq-0"]["safe"] = other
    with pytest.raises(adapter.EmbeddedAdapterError, match="STAGED_SAFE_NOT_BOUND"):
        adapter.execute_embedded_stack(manifest, **kwargs)
    assert not calls


def test_unbound_precise_orbit_rejected(tmp_path, monkeypatch):
    manifest, kwargs = prepared_case(tmp_path)
    calls = fake_boundary(monkeypatch)
    other = make_eof(tmp_path / "other.EOF", orbit=synthetic_orbit(offset=(0., 1., 0.)))
    kwargs["acquisition_paths"]["acq-0"]["orbit"] = other
    with pytest.raises(adapter.EmbeddedAdapterError, match="ORBIT_BINDING_MISMATCH"):
        adapter.execute_embedded_stack(manifest, **kwargs)
    assert not calls


def test_extra_acquisition_rejected(tmp_path, monkeypatch):
    manifest, kwargs = prepared_case(tmp_path)
    calls = fake_boundary(monkeypatch)
    kwargs["acquisition_paths"]["unknown"] = kwargs["acquisition_paths"]["acq-0"]
    with pytest.raises(adapter.EmbeddedAdapterError, match="ACQUISITION_PATHS_MISMATCH"):
        adapter.execute_embedded_stack(manifest, **kwargs)
    assert not calls


def test_mask_unknown_values_rejected(tmp_path, monkeypatch):
    manifest, kwargs = prepared_case(tmp_path)
    calls = fake_boundary(monkeypatch)
    path = kwargs["asset_root"] / manifest["masks"][0]["asset"]["relative_path"]
    values = np.ones((20, 20), np.uint8)
    values[2, 3] = 42
    write_raster(path, values, 255)
    manifest["masks"][0]["asset"] = asset(path, kwargs["asset_root"], "MASK", "mask")
    resign(manifest)
    with pytest.raises(adapter.EmbeddedAdapterError, match="MASK_VALUES_INVALID"):
        adapter.execute_embedded_stack(manifest, **kwargs)
    assert not calls


def test_mutation_during_processing_is_reported_failed(tmp_path, monkeypatch):
    manifest, kwargs = prepared_case(tmp_path)
    def engine(acquisitions, dem, output, **ignored):
        Path(output).mkdir()
        mask_path = kwargs["asset_root"] / "mask.tif"
        with mask_path.open("ab") as file:
            file.write(b"mutation")
        return {"status": "COMPLETED", "scientific_acceptance": False}
    monkeypatch.setattr(adapter, "process_stack", engine)
    with pytest.raises(adapter.EmbeddedAdapterError, match="INPUT_CHANGED"):
        adapter.execute_embedded_stack(manifest, **kwargs)
    record = json.loads((kwargs["work_directory"] / "embedded-host-execution.json").read_text())
    assert record["status"] == "FAILED" and record["scientific_acceptance"] is False
