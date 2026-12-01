"""Disk-backed input and exported-product contract tests."""
import json
import h5py
import numpy as np
import pytest

from psinsar.io import read_stack, write_stack, read_result, write_result, export_geojson
from psinsar.model import InputError, ProcessingCancelled
from psinsar.synthetic import make_stack, demo_config
from psinsar.pipeline import run


def is_mapped(array):
    while isinstance(array, np.ndarray):
        if isinstance(array, np.memmap):
            return True
        array = array.base
    return False


@pytest.mark.parametrize("extension", ["h5", "npz"])
def test_memory_mapped_input_is_exact_and_reused_without_materialization(tmp_path, extension):
    stack, _ = make_stack(side=8, epochs=24)
    path = tmp_path / f"Вхідний стек.{extension}"
    cache = tmp_path / "Кеш із пробілами"
    write_stack(path, stack)
    mapped = read_stack(path, mmap_directory=cache)
    assert mapped.fingerprint() == stack.fingerprint()
    assert is_mapped(mapped.phase_rad) and is_mapped(mapped.topo_phase_per_m)
    times = {p.name: p.stat().st_mtime_ns for p in cache.iterdir()}
    events = []
    reused = read_stack(path, mmap_directory=cache, progress=lambda stage, fraction: events.append(stage))
    assert reused.fingerprint() == stack.fingerprint()
    assert events == ["input_cache_reused"]
    assert times == {p.name: p.stat().st_mtime_ns for p in cache.iterdir()}


@pytest.mark.parametrize("extension", ["h5", "npz"])
def test_input_budget_is_checked_before_loading_arrays(tmp_path, extension):
    stack, _ = make_stack(side=8, epochs=24)
    source = tmp_path / f"input.{extension}"
    write_stack(source, stack)
    with pytest.raises(InputError, match="memory budget"):
        read_stack(source, max_memory_mb=.001)
    assert read_stack(source, mmap_directory=tmp_path / "cache", max_memory_mb=.001).shape == stack.shape


@pytest.mark.parametrize("change", ["attributes", "array", "source", "unexpected_path"])
def test_modified_input_cache_is_not_silently_reused(tmp_path, change):
    stack, _ = make_stack(side=6, epochs=20)
    source, cache = tmp_path / "input.h5", tmp_path / "cache"
    write_stack(source, stack)
    read_stack(source, mmap_directory=cache)
    manifest_path = cache / "stack.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if change == "attributes":
        manifest["wavelength_m"] *= 1.1
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    elif change == "unexpected_path":
        manifest["arrays"]["phase_rad"] = "../phase_rad.npy"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    elif change == "array":
        with (cache / "phase_rad.npy").open("r+b") as handle:
            handle.seek(-8, 2)
            handle.write(b"12345678")
    else:
        with source.open("ab") as handle:
            handle.write(b"source changed")
    with pytest.raises(InputError, match="cache"):
        read_stack(source, mmap_directory=cache)


def test_cache_cancellation_removes_staging_and_does_not_modify_source(tmp_path):
    stack, _ = make_stack(side=8, epochs=24)
    source, cache = tmp_path / "input.npz", tmp_path / "cache"
    write_stack(source, stack)
    original = source.read_bytes()
    stopped = False
    def progress(stage, fraction):
        nonlocal stopped
        stopped = True
    with pytest.raises(ProcessingCancelled):
        read_stack(source, mmap_directory=cache, progress=progress, cancel=lambda: stopped)
    assert not cache.exists()
    assert not list(tmp_path.glob(".cache.preparing-*"))
    assert source.read_bytes() == original


def test_cache_detects_source_change_during_copy(tmp_path):
    stack, _ = make_stack(side=8, epochs=24)
    source, cache = tmp_path / "input.npz", tmp_path / "cache"
    write_stack(source, stack)
    touched = False
    def progress(stage, fraction):
        nonlocal touched
        if not touched:
            with source.open("ab") as handle:
                handle.write(b"input changed during copy")
            touched = True
    with pytest.raises(InputError, match="Source changed"):
        read_stack(source, mmap_directory=cache, progress=progress)
    assert not cache.exists()


def test_opposite_sign_is_normalized_by_streaming_without_losing_mapping(tmp_path):
    stack, _ = make_stack(side=8, epochs=24)
    path = tmp_path / "opposite.h5"
    write_stack(path, stack)
    with h5py.File(path, "r+") as handle:
        attrs = json.loads(handle.attrs["manifest_json"])
        attrs["phase_convention"] = "reference_minus_secondary"
        handle.attrs["manifest_json"] = json.dumps(attrs)
        handle["phase_rad"][...] *= -1
        handle["topo_phase_per_m"][...] *= -1
    mapped = read_stack(path, mmap_directory=tmp_path / "cache")
    eager = read_stack(path)
    assert mapped.fingerprint() == eager.fingerprint()
    assert is_mapped(mapped.phase_rad) and is_mapped(mapped.topo_phase_per_m)
    np.testing.assert_array_equal(mapped.phase_rad, stack.phase_rad)


@pytest.mark.parametrize("extension", ["h5", "npz"])
@pytest.mark.parametrize("reverse", [False, True])
def test_integer_geometry_is_stream_converted_before_sign_reversal(tmp_path, extension, reverse):
    from psinsar.io import _ARRAYS, _stack_attributes
    stack, _ = make_stack(side=6, epochs=20)
    attrs = _stack_attributes(stack)
    arrays = {key: getattr(stack, key) for key in _ARRAYS if getattr(stack, key) is not None}
    arrays["dates"] = stack.dates.astype("S10")
    g = np.broadcast_to(np.arange(stack.shape[1], dtype=np.uint16), stack.shape).copy()
    g[:, stack.reference_epoch] = 0
    arrays["topo_phase_per_m"] = g
    if reverse:
        attrs["phase_convention"] = "reference_minus_secondary"
        arrays["phase_rad"] = -stack.phase_rad
    path = tmp_path / f"unsigned.{extension}"
    if extension == "h5":
        with h5py.File(path, "w") as handle:
            handle.attrs["manifest_json"] = json.dumps(attrs)
            for key, value in arrays.items():
                handle.create_dataset(key, data=value)
    else:
        np.savez_compressed(path, manifest_json=json.dumps(attrs), **arrays)
    eager = read_stack(path)
    mapped = read_stack(path, mmap_directory=tmp_path / "cache")
    assert mapped.fingerprint() == eager.fingerprint()
    assert mapped.topo_phase_per_m.dtype == np.float64
    assert is_mapped(mapped.topo_phase_per_m)
    np.testing.assert_array_equal(mapped.topo_phase_per_m, -g.astype(float) if reverse else g.astype(float))


def test_failed_mapped_validation_releases_handles_and_removes_staging(tmp_path, monkeypatch):
    stack, _ = make_stack(side=6, epochs=20)
    path, cache = tmp_path / "invalid.h5", tmp_path / "cache"
    write_stack(path, stack)
    with h5py.File(path, "r+") as handle:
        handle["phase_rad"][0, 1] = 10.0
    load = np.load
    mappings = []
    def tracked_load(*args, **kwargs):
        value = load(*args, **kwargs)
        if isinstance(value, np.memmap):
            mappings.append(value._mmap)
        return value
    monkeypatch.setattr(np, "load", tracked_load)
    with pytest.raises(InputError, match="wrapped"):
        read_stack(path, mmap_directory=cache)
    assert mappings and all(mapping.closed for mapping in mappings)
    assert not cache.exists() and not list(tmp_path.glob(".cache.preparing-*"))


@pytest.fixture
def product():
    stack, _ = make_stack(side=6, epochs=24)
    stack.point_ids = stack.point_ids + 2**53
    return run(stack, demo_config())


def test_geojson_preserves_large_int64_ids_as_decimal_strings(tmp_path, product):
    path = tmp_path / "points.geojson"
    export_geojson(path, product)
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert [item["id"] for item in doc["features"]] == [str(int(pid)) for pid in product.point_ids]
    assert all(isinstance(item["properties"]["reference_point_ids"], str) for item in doc["features"])


@pytest.mark.parametrize("change", ["dates", "ids", "shape", "datum", "units", "velocity", "fit_flag", "metadata_datum", "reference_velocity"])
def test_invalid_result_cannot_be_silently_read(tmp_path, product, change):
    path = tmp_path / "result.h5"
    write_result(path, product)
    with h5py.File(path, "r+") as handle:
        if change == "dates":
            handle["dates"][1] = handle["dates"][0]
        elif change == "ids":
            handle["point_ids"][1] = handle["point_ids"][0]
        elif change == "shape":
            del handle["displacement_mm"]
            handle.create_dataset("displacement_mm", data=np.zeros((2, 2)))
        elif change == "datum":
            handle["reference_point_ids"][...] = -999
        elif change in ("units", "metadata_datum"):
            attrs = json.loads(handle.attrs["manifest_json"])
            if change == "units":
                attrs["velocity_units"] = "m/year"
            else:
                attrs["reference_point_ids"] = {"0": "-123"}
            handle.attrs["manifest_json"] = json.dumps(attrs)
        elif change == "velocity":
            handle["velocity_mm_year"][0] = np.inf
        elif change == "reference_velocity":
            refs = handle["reference_point_ids"][...]
            ids = handle["point_ids"][...]
            handle["velocity_mm_year"][int(np.flatnonzero(ids == refs[0])[0])] = 2.0
        else:
            handle["velocity_mm_year"][0] = np.nan
            handle["fit_ok"][0] = True
    with pytest.raises(InputError):
        read_result(path)


def test_result_budget_and_unknown_array_types_rejected(tmp_path, product):
    path = tmp_path / "result.h5"
    write_result(path, product)
    with pytest.raises(InputError, match="memory budget"):
        read_result(path, max_memory_mb=.001)
    product.arrays["untrusted"] = np.array([object()], dtype=object)
    with pytest.raises(InputError, match="non-scalar"):
        write_result(tmp_path / "bad.h5", product)
    assert not (tmp_path / "bad.h5").exists()
