"""Large-scene export must not cast or validate whole geometry rasters."""
from pathlib import Path

import h5py
import numpy as np
import pytest

from isce2_s1 import export
from isce2_s1.errors import ProcessingError
from isce2_s1.runtime import close_memmaps


def inputs(tmp_path):
    shape = (700, 11)
    product = {}
    for name, array in {
        "unwrapped": np.zeros(shape, np.float32), "coherence": np.full(shape, .9, np.float32),
        "connect_component": np.ones(shape, np.uint32), "bperp": np.full(shape, 15., np.float32),
    }.items():
        product[name] = tmp_path / (name + ".npy")
        np.save(product[name], array)
    geometry = {}
    for name, value, dtype in [("latitude", 45., "<f8"), ("longitude", 20., "<f8"),
        ("height", 123, "<i2"), ("incidenceAngle", 35., "<f4"), ("azimuthAngle", -100., "<f4"),
        ("shadowMask", False, "?"), ("layoverMask", False, "?"),
        ("visibilityUnknown", 0, "|u1"), ("visibilityReason", 49153, "<u2")]:
        path = tmp_path / ("geometry-" + name + ".npy")
        np.save(path, np.full(shape, value, dtype))
        geometry[name] = np.load(path, mmap_mode="r+", allow_pickle=False)
    return (["20250101", "20250113"], [("20250101", "20250113")], [product], geometry, .0555)


def test_streaming_geometry_keeps_source_storage_and_integer_types(tmp_path, monkeypatch):
    arguments = inputs(tmp_path)
    geometry = arguments[3]
    finite, writer = export.np.isfinite, export._write_geometry_file
    observed = []
    def bounded_finite(array, *args, **kwargs):
        assert np.ndim(array) < 2 or np.shape(array)[0] <= 256, "A whole-scene finite temporary was requested"
        return finite(array, *args, **kwargs)
    def checked_writer(path, values, attrs, **kwargs):
        for name, array in values.items():
            assert array.dtype == geometry[name].dtype
            assert np.shares_memory(array, geometry[name]), "Geometry was copied or cast before streaming"
        observed.append(True)
        return writer(path, values, attrs, **kwargs)
    monkeypatch.setattr(export.np, "isfinite", bounded_finite)
    monkeypatch.setattr(export, "_write_geometry_file", checked_writer)
    try:
        result = export.write_mintpy_inputs_streaming(tmp_path / "bundle", *arguments)
        assert observed == [True]
        with h5py.File(result["geometryRadar"], "r") as handle:
            for name, array in geometry.items():
                assert handle[name].dtype == array.dtype
                assert handle[name][600, 5] == array[600, 5]
            assert handle["visibilityReason"].dtype == np.dtype("uint16")
            assert handle["visibilityUnknown"].dtype == np.dtype("uint8")
            assert handle["shadowMask"].dtype.kind == "b"
            assert handle["visibilityReason"].attrs["UNIT"] == "1"
    finally:
        close_memmaps(geometry)


@pytest.mark.parametrize("field,value", [("height", np.nan), ("latitude", 91.), ("incidenceAngle", 91.)])
def test_later_geometry_blocks_still_enforce_observed_finiteness_and_ranges(tmp_path, field, value):
    arguments = list(inputs(tmp_path))
    geometry = arguments[3]
    try:
        # Height in the normal fixture is integer. A real missing-height case
        # requires a floating source with an explicit NaN at a late row.
        if field == "height":
            replacement = np.asarray(geometry[field], np.float64).copy()
            replacement[650, 4] = value
            geometry[field]._mmap.close()
            geometry[field] = replacement
        else:
            geometry[field][650, 4] = value
            geometry[field].flush()
        with pytest.raises(ProcessingError, match="EXPORT_GEOMETRY"):
            export.write_mintpy_inputs_streaming(tmp_path / "invalid", *arguments)
        assert not (tmp_path / "invalid").exists()
        assert not list(tmp_path.glob(".invalid.partial-*"))
    finally:
        close_memmaps(geometry)


def test_streaming_preserves_boolean_mask_schema(tmp_path):
    arguments = list(inputs(tmp_path))
    geometry = arguments[3]
    original = geometry["shadowMask"]
    try:
        geometry["shadowMask"] = np.asarray(original, np.uint8)
        with pytest.raises(ProcessingError, match="EXPORT_GEOMETRY"):
            export.write_mintpy_inputs_streaming(tmp_path / "invalid-mask", *arguments)
        assert not (tmp_path / "invalid-mask").exists()
    finally:
        close_memmaps([original])
        close_memmaps(geometry)
