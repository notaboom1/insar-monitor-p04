"""Scene host admission contracts; the numerical scene engine is tested separately."""
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path

import numpy as np
import pytest

from fixtures import DEFAULT_TIME, make_safe
from isce2_s1.mosaic import GeoGrid, MosaicConfig
from integration import isce2_scene_embedded as adapter
from test_host_adapter import BUILD_DIGEST, asset, prepared_case, resign


def prepared_scene(tmp_path):
    base, old = prepared_case(tmp_path)
    preparations = {"IW2": base}
    paths = {"IW2": old["acquisition_paths"]}
    root = old["asset_root"]
    for name in ("IW1", "IW3"):
        manifest = deepcopy(base)
        config = replace(old["config"], swath=name)
        manifest["parameters"]["isce2_s1"] = json.loads(json.dumps(asdict(config)))
        selected = {}
        for i, acquisition in enumerate(manifest["acquisitions"]):
            aid = acquisition["acquisition_id"]
            safe = make_safe(root / (aid + "-" + name), start_time=DEFAULT_TIME + i * 12 * 86400,
                             swath=name, starting_range=850000. + (int(name[-1]) - 2) * 800.)
            acquisition["swath"] = name
            acquisition["assets"] = [
                asset(next((safe / "measurement").glob("*.tiff")), root, "SLC_BURST", aid + "-" + name + "-slc", "BURST-1"),
                asset(next((safe / "annotation").glob("*.xml")), root, "ANNOTATION", aid + "-" + name + "-annotation"),
                asset(safe / "manifest.safe", root, "MANIFEST", aid + "-" + name + "-manifest")]
            selected[aid] = {"safe": safe, "orbit": old["acquisition_paths"][aid]["orbit"]}
        resign(manifest)
        preparations[name], paths[name] = manifest, selected
    grid = GeoGrid(4.05, .60, .0005, -.0003, 120, 100)
    request = adapter.prepare_scene_request(preparations, config=old["config"], grid=grid,
        mosaic_config=MosaicConfig(minimum_overlap_samples=24), expected_build_digest=BUILD_DIGEST)
    kwargs = {"preparation_manifests": preparations, "acquisition_paths": paths,
              "asset_root": root, "dem_file": old["dem_file"],
              "work_directory": old["work_directory"], "expected_build_digest": BUILD_DIGEST}
    return request, kwargs, old["config"], grid


def fake_scene(monkeypatch, hook=None):
    calls = []
    def engine(acquisitions, terrain, output, **kwargs):
        calls.append((acquisitions, terrain, output, kwargs))
        Path(output).mkdir()
        if hook:
            hook()
        result = {"kind": "ISCE2_S1_GEOGRAPHIC_SCENE_STACK", "status": "COMPLETED",
            "scientific_acceptance": False, "scientific_readiness": "NOT_VALIDATED",
            "dates": ["20240101", "20240113"], "reference_date": kwargs["reference_date"],
            "manifest_path": str(Path(output) / "manifest.json"), "exports": {}}
        (Path(output) / "manifest.json").write_text(json.dumps(result))
        return result
    monkeypatch.setattr(adapter, "process_scene_stack", engine)
    return calls


def test_scene_request_binds_original_preparations_and_runs_one_common_stack(tmp_path, monkeypatch):
    request, kwargs, config, grid = prepared_scene(tmp_path)
    original = deepcopy(kwargs["preparation_manifests"])
    calls = fake_scene(monkeypatch)
    result = adapter.execute_embedded_scene_stack(request, **kwargs)
    assert len(calls) == 1 and kwargs["preparation_manifests"] == original
    sources, terrain, _, arguments = calls[0]
    assert set(sources) == {"IW1", "IW2", "IW3"}
    assert len({sources[name][0]["safe"] for name in sources}) == 3
    assert arguments["grid"] == grid
    assert arguments["reference_date"] == "20240113"
    assert arguments["connections"] == 1
    assert np.isnan(terrain.heights[-1, 0])
    assert result["preparation_ids"] == {name: value["preparation_id"] for name, value in original.items()}
    assert result["scene_preparation_id"] == request["scene_preparation_id"]
    assert result["master_acquisition_ids"] == {name: "acq-1" for name in original}
    assert result["status"] == "COMPLETED" and result["scientific_acceptance"] is False
    assert all(len(value["sha256"]) == 64 for value in result["source_fingerprints"])
    assert (kwargs["work_directory"] / "embedded-scene-host-execution.json").is_file()


def test_grid_tampering_and_wrong_release_are_rejected_before_engine(tmp_path, monkeypatch):
    request, kwargs, _, _ = prepared_scene(tmp_path)
    calls = fake_scene(monkeypatch)
    changed = deepcopy(request)
    changed["parameters"]["grid"]["width"] += 1
    with pytest.raises(adapter.EmbeddedAdapterError, match="SCENE_PREPARATION_ID_MISMATCH"):
        adapter.execute_embedded_scene_stack(changed, **kwargs)
    with pytest.raises(adapter.EmbeddedAdapterError, match="ENGINE_BUILD_MISMATCH"):
        adapter.execute_embedded_scene_stack(request, **{**kwargs, "expected_build_digest": "f" * 64})
    assert not calls and not kwargs["work_directory"].exists()


@pytest.mark.parametrize("change,code", [
    (lambda manifest: manifest["master_selection"].update(master_acquisition_id="acq-0"), "SCENE_EPOCH_MISMATCH"),
    (lambda manifest: manifest["masks"][0]["parameters"].update(meaning="different policy"), "SCENE_TERRAIN_MISMATCH"),
    (lambda manifest: manifest["parameters"].update(connections=2), "SCENE_NETWORK_MISMATCH"),
])
def test_preparation_scopes_must_agree(tmp_path, change, code):
    request, kwargs, config, grid = prepared_scene(tmp_path)
    manifest = kwargs["preparation_manifests"]["IW3"]
    change(manifest)
    resign(manifest)
    with pytest.raises(adapter.EmbeddedAdapterError, match=code):
        adapter.prepare_scene_request(kwargs["preparation_manifests"], config=config, grid=grid, expected_build_digest=BUILD_DIGEST)


def test_actual_absolute_orbit_mismatch_rejected_even_after_reprepared_metadata(tmp_path, monkeypatch):
    _, kwargs, config, grid = prepared_scene(tmp_path)
    manifest = kwargs["preparation_manifests"]["IW3"]
    acquisition = manifest["acquisitions"][0]
    safe = kwargs["acquisition_paths"]["IW3"]["acq-0"]["safe"]
    annotation = next((safe / "annotation").glob("*.xml"))
    text = annotation.read_text()
    assert "<absoluteOrbitNumber>10000</absoluteOrbitNumber>" in text
    annotation.write_text(text.replace("<absoluteOrbitNumber>10000</absoluteOrbitNumber>", "<absoluteOrbitNumber>10001</absoluteOrbitNumber>"))
    acquisition["assets"][1] = asset(annotation, kwargs["asset_root"], "ANNOTATION", "changed-test-orbit-annotation")
    resign(manifest)
    request = adapter.prepare_scene_request(kwargs["preparation_manifests"], config=config, grid=grid, expected_build_digest=BUILD_DIGEST)
    calls = fake_scene(monkeypatch)
    with pytest.raises(adapter.EmbeddedAdapterError, match="SCENE_ACTUAL_IDENTITY"):
        adapter.execute_embedded_scene_stack(request, **kwargs)
    assert not calls


def test_consumed_tiff_change_and_extra_epoch_are_rejected(tmp_path, monkeypatch):
    request, kwargs, _, _ = prepared_scene(tmp_path)
    calls = fake_scene(monkeypatch)
    selected = kwargs["acquisition_paths"]["IW1"]
    selected["extra"] = selected["acq-0"]
    with pytest.raises(adapter.EmbeddedAdapterError, match="ACQUISITION_PATHS_MISMATCH"):
        adapter.execute_embedded_scene_stack(request, **kwargs)
    selected.pop("extra")
    image = next((selected["acq-0"]["safe"] / "measurement").glob("*.tiff"))
    with image.open("ab") as stream:
        stream.write(b"modified since preparation")
    with pytest.raises(adapter.EmbeddedAdapterError, match="ASSET_CHANGED"):
        adapter.execute_embedded_scene_stack(request, **kwargs)
    assert not calls


def test_mutation_during_scene_execution_is_reported_failed(tmp_path, monkeypatch):
    request, kwargs, _, _ = prepared_scene(tmp_path)
    path = kwargs["asset_root"] / "mask.tif"
    def change():
        with path.open("ab") as stream:
            stream.write(b"concurrent modification")
    fake_scene(monkeypatch, change)
    with pytest.raises(adapter.EmbeddedAdapterError, match="INPUT_CHANGED"):
        adapter.execute_embedded_scene_stack(request, **kwargs)
    saved = json.loads((kwargs["work_directory"] / "embedded-scene-host-execution.json").read_text())
    assert saved["status"] == "FAILED" and saved["scientific_acceptance"] is False


def test_atmospheric_npy_dependencies_are_part_of_scene_request(tmp_path, monkeypatch):
    _, kwargs, config, grid = prepared_scene(tmp_path)
    files = {}
    for index, date in enumerate(("20240101", "20240113")):
        target = kwargs["asset_root"] / date
        target.mkdir()
        np.save(target / "delay.npy", np.ones((2, 2)))
        time = DEFAULT_TIME + index * 12 * 86400
        header = {"latitudes": [-10., 10.], "longitudes": [-10., 10.], "delays": "delay.npy",
                  "epoch_id": date, "measurement_time": time, "valid_from": time - 1., "valid_to": time + 1.,
                  "units": "m", "geometry": "zenith", "component": "total", "positive_delay": "increased_one_way_path"}
        path = target / "field.json"
        path.write_text(json.dumps(header))
        files[date] = path
    request = adapter.prepare_scene_request(kwargs["preparation_manifests"], config=config, grid=grid,
        expected_build_digest=BUILD_DIGEST, atmospheric_files=files)
    assert len(request["atmosphere"]["20240101"]["files"]) == 2
    np.save(files["20240101"].parent / "delay.npy", np.full((2, 2), 1.1))
    calls = fake_scene(monkeypatch)
    with pytest.raises(adapter.EmbeddedAdapterError, match="SCENE_PARAMETERS_MISMATCH"):
        adapter.execute_embedded_scene_stack(request, atmospheric_files=files, **kwargs)
    assert not calls
