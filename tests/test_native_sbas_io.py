"""Synthetic-only numerical/storage contracts, not real SAR acceptance."""
import builtins
import hashlib
import os
from pathlib import Path

import numpy as np
import pytest

h5py = pytest.importorskip("h5py", reason="native-sbas optional dependency")

from insar_monitor.processing import native_sbas_io as io


DATES = ("2020-01-01", "2020-01-13", "2020-01-25")
PAIRS = np.array([[0, 1], [1, 2], [0, 2]], dtype=np.int64)


def inputs():
    values = np.arange(18, dtype=float).reshape(3, 2, 3) * 0.001
    valid = np.ones_like(values, dtype=bool)
    values[1, 1, 2] = np.nan
    valid[1, 1, 2] = False
    return values, valid


def native(path, **kwargs):
    values, valid = inputs()
    if kwargs.get("variance_m2") is not None or kwargs.get("covariance_m2") is not None:
        kwargs.setdefault("uncertainty_reference_pixel", (0, 0))
    return io.create_native_stack(path, DATES, PAIRS, values, valid,
                                  time_basis="UTC_DATE", wavelength_m=0.056,
                                  metadata={"source": "synthetic-test-only"}, **kwargs)


def mintpy(path, *, explicit_mask=False, unit=None, components=True):
    phase = np.arange(18, dtype=np.float32).reshape(3, 2, 3)
    phase[2, 1, 1] = np.nan
    with h5py.File(path, "w") as file:
        file.attrs.update(FILE_TYPE="ifgramStack", WAVELENGTH="0.056", LENGTH="2", WIDTH="3", REF_X="1", REF_Y="0")
        if unit is not None:
            file.attrs["UNIT"] = unit
        file.create_dataset("date", data=np.array([["20200101", "20200113"], ["20200113", "20200125"], ["20200101", "20200125"]], dtype="S8"))
        file.create_dataset("dropIfgram", data=np.array([True, False, True]))
        file.create_dataset("unwrapPhase", data=phase)
        file.create_dataset("coherence", data=np.full(phase.shape, 0.8, dtype=np.float32))
        if components:
            labels = np.ones(phase.shape, dtype=np.int16)
            labels[:, 1, 2] = 2
            file.create_dataset("connectComponent", data=labels)
        if explicit_mask:
            mask = np.ones(phase.shape, dtype=bool)
            mask[0, 1, 0] = False
            file.create_dataset("validMask", data=mask)
    return phase


def test_native_roundtrip_zero_masks_metadata_and_immutable_arrays(tmp_path):
    path = native(tmp_path / "native.h5", keep=np.array([True, False, True]),
                  components=np.ones((3, 2, 3), dtype=np.int16),
                  coherence=np.full((3, 2, 3), 0.7))
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    with io.StackReader(path) as reader:
        assert reader.dates == DATES
        assert reader.time_basis == "UTC_DATE" and reader.shape == (3, 2, 3)
        np.testing.assert_array_equal(reader.pairs, PAIRS)
        np.testing.assert_array_equal(reader.keep, [True, False, True])
        assert reader.wavelength_m == 0.056
        assert reader.metadata["source"] == "synthetic-test-only"
        assert reader.has_valid_mask and reader.has_components and reader.has_coherence
        assert reader.uncertainty_type == "NONE" and reader.covariance_m2 is None
        tile = reader.read_tile(0, 2)
        assert tile["displacement_m"][0, 0, 0] == 0
        assert tile["valid"][0, 0, 0]
        assert not tile["valid"][1, 1, 2]
        assert np.isnan(tile["displacement_m"][1, 1, 2])
        np.testing.assert_array_equal(tile["components"], np.ones((3, 2, 3)))
        for array in [reader.pairs, reader.keep, *tile.values()]:
            assert not array.flags.writeable
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_native_utc_instants_remain_instants(tmp_path):
    dates = ["2020-01-01T12:01:02+00:00", "2020-01-13T12:01:03Z", "2020-01-25T12:01:04.250000Z"]
    values, valid = inputs()
    path = io.create_native_stack(tmp_path / "instant.h5", dates, PAIRS, values, valid, time_basis="UTC_INSTANT")
    with io.StackReader(path) as reader:
        assert reader.time_basis == "UTC_INSTANT"
        assert reader.dates[0] == "2020-01-01T12:01:02Z"
        assert reader.dates[2].endswith("04.250000Z")
        assert reader.wavelength_m is None


def test_mintpy_exact_time_contract_compares_normalized_utc_instants(tmp_path):
    from isce2_s1.export import write_mintpy_inputs_streaming

    dates = ("20240101", "20240113", "20240125")
    pairs = ((dates[0], dates[1]), (dates[1], dates[2]), (dates[0], dates[2]))
    instants = [f"{date[:4]}-{date[4:6]}-{date[6:8]}T00:00:00.000000Z" for date in dates]
    shape = (2, 3)
    products = []
    for index in range(len(pairs)):
        product = {}
        arrays = {"unwrapped": np.zeros(shape, dtype=np.float32),
            "coherence": np.ones(shape, dtype=np.float32),
            "connect_component": np.ones(shape, dtype=np.uint32),
            "bperp": np.zeros(shape, dtype=np.float32)}
        for name, values in arrays.items():
            path = tmp_path / f"{index}-{name}.npy"
            np.save(path, values)
            product[name] = path
        products.append(product)
    units = {"height": "m", "latitude": "degree", "longitude": "degree",
        "incidenceAngle": "degree", "azimuthAngle": "degree"}
    geometry = {name: np.full(shape, 12.0 if name == "azimuthAngle" else 38.0 if name == "incidenceAngle"
        else 50.0 if name == "latitude" else 30.0 if name == "longitude" else 100.0, dtype=np.float32)
        for name in units}
    contract = {"grid": {"kind": "radar", "product_shape": list(shape)},
        "geometry_fields": {name: {"dataset": name, "unit": unit} for name, unit in units.items()},
        "los": {"positive": "toward_satellite", "incidence_dataset": "incidenceAngle",
            "azimuth_dataset": "azimuthAngle"},
        "units": {"displacement": "m", "velocity": "m/year"},
        "mask_semantics": {"component_datum": "synthetic_test_fixture"},
        "phase_convention": "earlier_times_conjugate_later"}
    bundle = write_mintpy_inputs_streaming(tmp_path / "mintpy", dates, pairs, products, geometry, 0.056,
        acquisition_instants_utc=instants, geometry_contract=contract)

    with io.StackReader(bundle["ifgramStack"], input_format="mintpy") as reader:
        assert reader.time_basis == "UTC_INSTANT"
        assert reader.dates == tuple(f"{date[:4]}-{date[4:6]}-{date[6:8]}T00:00:00Z" for date in dates)


@pytest.mark.parametrize("shape", [(3,), (3, 2, 3)])
def test_variance_keeps_units_and_referenced_domain(tmp_path, shape):
    variance = np.full(shape, 0.000004)
    path = native(tmp_path / "variance.h5", variance_m2=variance)
    with io.StackReader(path) as reader:
        assert reader.uncertainty_type == "VARIANCE"
        assert reader.metadata["UNCERTAINTY_DOMAIN"] == "referenced_ifg"
        assert reader.uncertainty_reference_pixel == (0, 0)
        assert reader.metadata["UNCERTAINTY_CONTRAST"] == "target-minus-reference"
        actual = reader.read_tile(1, 2)["variance_m2"]
        np.testing.assert_array_equal(actual, variance if len(shape) == 1 else variance[:, 1:2, :])


@pytest.mark.parametrize("reference", [(0, 0), (1, 1)])
def test_zero_variance_is_allowed_only_at_bound_anchor_in_cube(tmp_path, reference):
    variance = np.ones((3, 2, 3))
    variance[:, reference[0], reference[1]] = 0
    path = native(tmp_path / "anchor.h5", variance_m2=variance, uncertainty_reference_pixel=reference)
    with io.StackReader(path) as reader:
        for y0 in range(2):
            actual = reader.read_tile(y0, y0 + 1)["variance_m2"]
            np.testing.assert_array_equal(actual, variance[:, y0:y0+1, :])


@pytest.mark.parametrize("pixel,value", [((0, 2), 0), ((0, 0), -1), ((0, 0), np.nan)])
def test_cube_variance_does_not_relax_nonreference_or_finite_rules(tmp_path, pixel, value):
    variance = np.ones((3, 2, 3))
    variance[:, pixel[0], pixel[1]] = value
    with pytest.raises(io.NativeSBASIOError, match="VARIANCE_INVALID"):
        native(tmp_path / "invalid.h5", variance_m2=variance, uncertainty_reference_pixel=(0, 0))
    path = native(tmp_path / "tampered.h5", variance_m2=np.ones((3, 2, 3)))
    with h5py.File(path, "r+") as file:
        file["variance"][:, pixel[0], pixel[1]] = value
    with io.StackReader(path) as reader:
        with pytest.raises(io.NativeSBASIOError, match="VARIANCE_INVALID"):
            reader.read_tile(0, 1)


def test_full_correlated_covariance_is_preserved(tmp_path):
    covariance = np.array([[4, 1, 2], [1, 5, 1], [2, 1, 6]], dtype=float) * 1e-6
    path = native(tmp_path / "correlated.h5", covariance_m2=covariance)
    with io.StackReader(path) as reader:
        assert reader.uncertainty_type == "COVARIANCE"
        np.testing.assert_allclose(reader.covariance_m2, covariance, rtol=0, atol=0)
        assert not reader.covariance_m2.flags.writeable
        assert "variance_m2" not in reader.read_tile(0, 1)


@pytest.mark.parametrize("covariance", [np.diag([1., 0., 1.]), np.ones((3, 3))])
def test_full_singular_covariance_rejected_at_writer_and_reader(tmp_path, covariance):
    with pytest.raises(io.NativeSBASIOError, match="COVARIANCE_INVALID"):
        native(tmp_path / "singular.h5", covariance_m2=covariance)
    assert not (tmp_path / "singular.h5").exists()
    path = native(tmp_path / "modified.h5", covariance_m2=np.eye(3))
    with h5py.File(path, "r+") as file:
        file["covariance"][:] = covariance
    with pytest.raises(io.NativeSBASIOError, match="COVARIANCE_INVALID"):
        with io.StackReader(path):
            pass


@pytest.mark.parametrize("pixel", [None, (-1, 0), (2, 0), (0, 3), (True, 0), (0,), ("0", 0)])
def test_supplied_uncertainty_requires_valid_reference_binding(tmp_path, pixel):
    values, valid = inputs()
    with pytest.raises(io.NativeSBASIOError, match="UNCERTAINTY_REFERENCE_INVALID"):
        io.create_native_stack(tmp_path / "unbound.h5", DATES, PAIRS, values, valid,
            time_basis="UTC_DATE", variance_m2=np.ones(3), uncertainty_reference_pixel=pixel)
    assert not (tmp_path / "unbound.h5").exists()


@pytest.mark.parametrize("attribute,value", [
    ("UNCERTAINTY_REF_Y", None), ("UNCERTAINTY_REF_X", 3),
    ("UNCERTAINTY_REF_Y", True), ("UNCERTAINTY_CONTRAST", "raw_pixel"),
])
def test_reader_rejects_missing_or_invalid_covariance_reference(tmp_path, attribute, value):
    path = native(tmp_path / "bound.h5", covariance_m2=np.eye(3))
    with h5py.File(path, "r+") as file:
        if value is None:
            del file.attrs[attribute]
        else:
            file.attrs[attribute] = value
    with pytest.raises(io.NativeSBASIOError, match="METADATA_MISSING|UNCERTAINTY_REFERENCE_INVALID|UNCERTAINTY_CONTRAST_INVALID"):
        with io.StackReader(path):
            pass


def test_workflow_rejects_covariance_for_another_reference_before_output(tmp_path):
    from insar_monitor.processing.native_sbas_workflow import (
        NativeSBASConfig, NativeSBASWorkflowError, run_native_sbas,
    )
    path = native(tmp_path / "bound.h5", variance_m2=np.ones(3), uncertainty_reference_pixel=(0, 0))
    config = NativeSBASConfig(reference_pixel=(0, 1), reference_epoch=0, uncertainty_mode="provided",
                              component_policy="unavailable_declared")
    with pytest.raises(NativeSBASWorkflowError, match="UNCERTAINTY_REFERENCE_MISMATCH"):
        run_native_sbas(path, tmp_path / "output", config=config)
    assert not (tmp_path / "output").exists()


def test_reference_binding_is_not_accepted_without_uncertainty(tmp_path):
    with pytest.raises(io.NativeSBASIOError, match="UNCERTAINTY_REFERENCE_UNEXPECTED"):
        native(tmp_path / "unnecessary.h5", uncertainty_reference_pixel=(0, 0))


def test_mintpy_sign_conversion_drop_keep_and_reference_not_applied(tmp_path):
    path = tmp_path / "mintpy.h5"
    phase = mintpy(path)
    before = path.read_bytes()
    with io.StackReader(path, input_format="mintpy") as reader:
        assert reader.dates == DATES and reader.time_basis == "UTC_DATE"
        np.testing.assert_array_equal(reader.keep, [True, False, True])
        np.testing.assert_array_equal(reader.pairs, PAIRS)
        assert not reader.has_valid_mask
        assert reader.has_components and reader.has_coherence
        assert reader.metadata["REF_X"] == "1" and reader.metadata["REF_Y"] == "0"
        tile = reader.read_tile(0, 2)
        expected = -0.056 / (4 * np.pi) * phase.astype(float)
        np.testing.assert_allclose(tile["displacement_m"], expected, rtol=1e-14, equal_nan=True)
        assert tile["displacement_m"][0, 0, 1] != 0  # REF_X/Y did not trigger subtraction.
        assert tile["valid"][0, 0, 0]  # A measured zero is valid.
        assert not tile["valid"][2, 1, 1]
        assert tile["components"][0, 1, 2] == 2  # Policy belongs to workflow.
        assert reader.uncertainty_type == "NONE"
    assert path.read_bytes() == before


def test_mintpy_explicit_mask_combines_with_finite_values(tmp_path):
    path = tmp_path / "mintpy.h5"
    mintpy(path, explicit_mask=True)
    with io.StackReader(path, "mintpy") as reader:
        tile = reader.read_tile(0, 2)
        assert reader.has_valid_mask
        assert not tile["valid"][0, 1, 0]
        assert not tile["valid"][2, 1, 1]
        assert tile["valid"][0, 0, 0]


@pytest.mark.parametrize("unit", ["m", "degree", "pixel"])
def test_mintpy_rejects_contradictory_units(tmp_path, unit):
    path = tmp_path / "mintpy.h5"
    mintpy(path, unit=unit)
    with pytest.raises(io.NativeSBASIOError, match="UNITS_INVALID"):
        with io.StackReader(path, "mintpy"):
            pass


@pytest.mark.parametrize("attribute,value,code", [
    ("SCHEMA_VERSION", "unrecognized/9", "SCHEMA_UNSUPPORTED"),
    ("LOS_POSITIVE", "away_satellite", "SCHEMA_UNSUPPORTED"),
    ("PAIR_CONVENTION", "first-minus-secondary", "SCHEMA_UNSUPPORTED"),
    ("SPATIAL_REFERENCE_APPLIED", 1, "REFERENCE_ALREADY_APPLIED"),
    ("TIME_BASIS", "GPS", "TIME_BASIS_INVALID"),
    ("UNIT", "mm", "UNITS_INVALID"),
])
def test_native_rejects_metadata_contract_changes(tmp_path, attribute, value, code):
    path = native(tmp_path / "native.h5")
    with h5py.File(path, "r+") as file:
        file.attrs[attribute] = value
    with pytest.raises(io.NativeSBASIOError, match=code):
        with io.StackReader(path):
            pass


@pytest.mark.parametrize("change", ["missing", "raw_ifg"])
def test_uncertainty_never_implies_raw_pixel_independence(tmp_path, change):
    path = native(tmp_path / "variance.h5", variance_m2=np.ones(3))
    with h5py.File(path, "r+") as file:
        if change == "missing":
            del file.attrs["UNCERTAINTY_DOMAIN"]
        else:
            file.attrs["UNCERTAINTY_DOMAIN"] = change
    with pytest.raises(io.NativeSBASIOError, match="METADATA_MISSING|UNCERTAINTY_DOMAIN_INVALID"):
        with io.StackReader(path):
            pass


@pytest.mark.parametrize("dates", [
    ["2020-01-01", "2020-01-01", "2020-01-25"],
    ["2020-01-13", "2020-01-01", "2020-01-25"],
    ["2020-02-30", "2020-03-13", "2020-03-25"],
    ["20200101", "20200113", "20200125"],
])
def test_writer_rejects_invalid_date_axes(tmp_path, dates):
    values, valid = inputs()
    path = tmp_path / "invalid.h5"
    with pytest.raises(io.NativeSBASIOError, match="DATES_INVALID"):
        io.create_native_stack(path, dates, PAIRS, values, valid, time_basis="UTC_DATE")
    assert not path.exists()


@pytest.mark.parametrize("dates", [None, 7, np.asarray("2020-01-01"),
                                  {"2020-01-01": 1, "2020-01-13": 2}])
def test_writer_rejects_nonsequence_date_arguments(tmp_path, dates):
    values, valid = inputs()
    with pytest.raises(io.NativeSBASIOError, match="DATES_INVALID"):
        io.create_native_stack(tmp_path / "invalid.h5", dates, PAIRS, values, valid, time_basis="UTC_DATE")


@pytest.mark.skipif(np.finfo(np.longdouble).max <= np.finfo(np.float64).max,
                    reason="platform does not have extended-range floating point")
@pytest.mark.parametrize("value", ["1e400", "1e-400"])
def test_writer_rejects_float64_conversion_overflow_and_underflow(tmp_path, value):
    values = np.ones((3, 2, 3), dtype=np.longdouble)
    values[0, 0, 0] = np.longdouble(value)
    with pytest.raises(io.NativeSBASIOError, match="NUMERIC_RANGE"):
        io.create_native_stack(tmp_path / "invalid.h5", DATES, PAIRS, values,
                               np.ones(values.shape, dtype=bool), time_basis="UTC_DATE")
    assert not (tmp_path / "invalid.h5").exists()


@pytest.mark.parametrize("pairs", [
    [[0, 1], [0, 1], [0, 2]], [[1, 0], [1, 2], [0, 2]],
    [[0, 0], [1, 2], [0, 2]], [[0, 1], [1, 3], [0, 2]],
    [[0.0, 1], [1, 2], [0, 2]], [[False, 1], [1, 2], [0, 2]],
])
def test_writer_rejects_duplicate_reversed_self_and_invalid_pairs(tmp_path, pairs):
    values, valid = inputs()
    with pytest.raises(io.NativeSBASIOError, match="PAIRS_INVALID"):
        io.create_native_stack(tmp_path / "invalid.h5", DATES, pairs, values, valid, time_basis="UTC_DATE")


@pytest.mark.parametrize("kind", ["soft", "external", "virtual", "external_storage"])
def test_reader_rejects_nonlocal_used_dataset_storage(tmp_path, kind):
    path = native(tmp_path / "native.h5")
    with h5py.File(path, "r+") as file:
        values = file["displacement"][:]
        del file["displacement"]
        if kind == "soft":
            file.create_dataset("original", data=values)
            file["displacement"] = h5py.SoftLink("/original")
        elif kind == "external":
            file["displacement"] = h5py.ExternalLink("missing-secret.h5", "/data")
        elif kind == "virtual":
            layout = h5py.VirtualLayout(shape=values.shape, dtype=float)
            layout[:] = h5py.VirtualSource(str(tmp_path / "other.h5"), "data", shape=values.shape)
            file.create_virtual_dataset("displacement", layout)
        else:
            file.create_dataset("displacement", data=values, external=[(str(tmp_path / "external.bin"), 0, h5py.h5f.UNLIMITED)])
    with pytest.raises(io.NativeSBASIOError, match="UNSAFE_HDF5_LINK|UNSAFE_HDF5_STORAGE"):
        with io.StackReader(path):
            pass


def test_unused_external_link_is_not_followed(tmp_path):
    path = native(tmp_path / "native.h5")
    with h5py.File(path, "r+") as file:
        file["unused"] = h5py.ExternalLink("missing-unused.h5", "/data")
    with io.StackReader(path) as reader:
        assert reader.read_tile(0, 1)["valid"].all()


def test_reader_rejects_lossy_filter(tmp_path):
    path = native(tmp_path / "native.h5")
    with h5py.File(path, "r+") as file:
        del file["displacement"]
        file.create_dataset("displacement", data=np.ones((3, 2, 3)), scaleoffset=2)
    with pytest.raises(io.NativeSBASIOError, match="UNSUPPORTED_HDF5_FILTER"):
        with io.StackReader(path):
            pass


def test_logical_dataset_and_tile_limits_precede_array_reads(tmp_path):
    path = native(tmp_path / "native.h5")
    with io.StackReader(path, max_tile_values=9) as reader:
        reader.read_tile(0, 1)
        with pytest.raises(io.NativeSBASIOError, match="TILE_LIMIT"):
            reader.read_tile(0, 2)
    with h5py.File(path, "r+") as file:
        del file["displacement"]
        file.create_dataset("displacement", shape=(3, 1000, 1000), dtype=float, chunks=(1, 10, 10), compression="gzip")
    with pytest.raises(io.NativeSBASIOError, match="DATASET_LIMIT"):
        with io.StackReader(path, max_input_values=1000):
            pass


def test_malformed_wide_pairs_are_rejected_before_materialization(tmp_path, monkeypatch):
    path = native(tmp_path / "native.h5")
    with h5py.File(path, "r+") as file:
        del file["pairs"]
        file.create_dataset("pairs", shape=(3, 1_000_000), dtype=np.int64, chunks=(1, 128))
    original = h5py.Dataset.__getitem__

    def reject_pair_materialization(dataset, key, *args, **kwargs):
        assert dataset.name != "/pairs", "malformed pairs must not be materialized"
        return original(dataset, key, *args, **kwargs)

    monkeypatch.setattr(h5py.Dataset, "__getitem__", reject_pair_materialization)
    with pytest.raises(io.NativeSBASIOError, match="PAIRS_INVALID"):
        with io.StackReader(path):
            pass


@pytest.mark.parametrize("bounds", [(-1, 1), (0, 0), (0, 3), (True, 2), (0.0, 1)])
def test_tile_bounds_and_closed_reader(tmp_path, bounds):
    path = native(tmp_path / "native.h5")
    reader = io.StackReader(path)
    with pytest.raises(io.NativeSBASIOError, match="READER_CLOSED"):
        reader.read_tile(0, 1)
    with reader:
        with pytest.raises(io.NativeSBASIOError, match="TILE_BOUNDS_INVALID"):
            reader.read_tile(*bounds)
    with pytest.raises(io.NativeSBASIOError, match="READER_CLOSED"):
        reader.read_tile(0, 1)


def test_input_mutation_invalidates_reader(tmp_path):
    path = native(tmp_path / "native.h5")
    with io.StackReader(path) as reader:
        info = path.stat()
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))
        with pytest.raises(io.NativeSBASIOError, match="INPUT_CHANGED"):
            reader.read_tile(0, 1)


def test_writer_rejects_uncertainty_conflict_and_invalid_variance(tmp_path):
    with pytest.raises(io.NativeSBASIOError, match="UNCERTAINTY_CONFLICT"):
        native(tmp_path / "both.h5", variance_m2=np.ones(3), covariance_m2=np.eye(3))
    for variance in ([1, 0, 1], [1, -1, 1], [1, np.nan, 1]):
        with pytest.raises(io.NativeSBASIOError, match="VARIANCE_INVALID"):
            native(tmp_path / "invalid.h5", variance_m2=variance)
    with pytest.raises(io.NativeSBASIOError, match="COVARIANCE_INVALID"):
        native(tmp_path / "invalid.h5", covariance_m2=np.diag([1, 1, -1]))


def test_writer_rejects_numeric_masks_and_invalid_coherence(tmp_path):
    values, valid = inputs()
    with pytest.raises(io.NativeSBASIOError, match="DATASET_TYPE"):
        io.create_native_stack(tmp_path / "mask.h5", DATES, PAIRS, values, valid.astype(np.uint8), time_basis="UTC_DATE")
    coherence = np.ones_like(values)
    coherence[0, 0, 0] = 1.01
    with pytest.raises(io.NativeSBASIOError, match="COHERENCE_INVALID"):
        native(tmp_path / "coherence.h5", coherence=coherence)
    with pytest.raises(io.NativeSBASIOError, match="COMPONENTS_INVALID"):
        native(tmp_path / "components.h5", components=np.full(values.shape, -1))


def test_exclusive_atomic_writer_preserves_existing_and_concurrent_output(tmp_path, monkeypatch):
    path = tmp_path / "existing.h5"
    path.write_bytes(b"original evidence")
    with pytest.raises(io.NativeSBASIOError, match="OUTPUT_EXISTS"):
        native(path)
    assert path.read_bytes() == b"original evidence"
    link = os.link
    concurrent = tmp_path / "concurrent.h5"

    def race(source, destination):
        Path(destination).write_bytes(b"other writer")
        return link(source, destination)

    monkeypatch.setattr(io.os, "link", race)
    with pytest.raises(io.NativeSBASIOError, match="OUTPUT_EXISTS"):
        native(concurrent)
    assert concurrent.read_bytes() == b"other writer"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["concurrent.h5", "existing.h5"]


def test_optional_h5py_is_only_required_at_open_or_write(tmp_path, monkeypatch):
    original = builtins.__import__

    def without_h5py(name, *args, **kwargs):
        if name == "h5py":
            raise ImportError("test-only absent optional dependency")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_h5py)
    reader = io.StackReader(tmp_path / "not-opened.h5")
    with pytest.raises(io.NativeSBASIOError, match="HDF5_DEPENDENCY_MISSING"):
        with reader:
            pass


def test_counts_above_previous_caps_are_admitted_by_byte_budgets(tmp_path):
    from datetime import date, timedelta
    from itertools import combinations
    dates = tuple((date(2020, 1, 1) + timedelta(days=i)).isoformat() for i in range(300))
    pairs = np.asarray(list(combinations(range(300), 2))[:600], dtype=np.int64)
    values = np.ones((600, 1, 2))
    path = io.create_native_stack(tmp_path / "large-header.h5", dates, pairs, values,
                                 np.ones(values.shape, dtype=bool), time_basis="UTC_DATE")
    with io.StackReader(path) as reader:
        assert len(reader.dates) == 300 and len(reader.pairs) == 600
        np.testing.assert_array_equal(reader.read_window(0, 1, 1, 2)["displacement_m"], values[:, :, 1:2])
    with pytest.raises(io.NativeSBASIOError, match="HEADER_BYTE_LIMIT"):
        io.validate_header_limits(300, 600, max_header_bytes=100_000)


def test_logical_arrays_above_old_global_element_cap_still_use_tiny_windows(tmp_path):
    path = native(tmp_path / "logical.h5")
    shape = (3, 1, 200_000_001)
    with h5py.File(path, "r+") as file:
        del file["displacement"], file["valid"]
        file.create_dataset("displacement", shape=shape, dtype="f8", chunks=(1, 1, 64), fillvalue=np.nan)
        file.create_dataset("valid", shape=shape, dtype=bool, chunks=(1, 1, 64), fillvalue=False)
        file["displacement"][:, 0, 0] = [0, 1, 2]
        file["valid"][:, 0, 0] = True
    assert path.stat().st_size < 1_000_000
    with io.StackReader(path, max_tile_bytes=1024) as reader:
        assert reader.shape == shape and reader.logical_input_bytes > 5_000_000_000
        np.testing.assert_array_equal(reader.read_window(0, 1, 0, 1)["displacement_m"][:, 0, 0], [0, 1, 2])
        with pytest.raises(io.NativeSBASIOError, match="TILE_LIMIT"):
            reader.read_tile(0, 1)
    with pytest.raises(io.NativeSBASIOError, match="DATASET_LIMIT"):
        with io.StackReader(path, max_input_bytes=1_000_000):
            pass


def test_column_window_preserves_uncertainty_anchor_and_byte_limit(tmp_path):
    variance = np.ones((3, 2, 3))
    variance[:, 1, 2] = 0
    path = native(tmp_path / "window.h5", variance_m2=variance, uncertainty_reference_pixel=(1, 2))
    with io.StackReader(path, max_tile_bytes=3 * 48) as reader:
        tile = reader.read_window(1, 2, 2, 3)
        np.testing.assert_array_equal(tile["variance_m2"], np.zeros((3, 1, 1)))
        assert not tile["variance_m2"].flags.writeable
        with pytest.raises(io.NativeSBASIOError, match="TILE_LIMIT"):
            reader.read_window(0, 1, 0, 2)


def test_streaming_writer_exact_coverage_and_value_roundtrip(tmp_path):
    path = tmp_path / "streamed.h5"
    with io.NativeStackWriter(path, DATES, PAIRS, (3, 5, 7), time_basis="UTC_DATE",
                              tile_shape=(2, 3), has_components=True, has_coherence=True) as writer:
        assert writer.window_count == 9 and not path.exists()
        for y0, y1, x0, x1 in writer.windows():
            spatial = np.arange(y0, y1)[:, None] * 10 + np.arange(x0, x1)
            values = np.arange(3)[:, None, None] + spatial[None]
            writer.write_window(y0, y1, x0, x1, values, np.ones(values.shape, dtype=bool),
                components=np.ones(values.shape, dtype=np.uint8), coherence=np.full(values.shape, .7))
    with io.StackReader(path) as reader:
        expected = np.arange(3)[:, None, None] + np.arange(5)[None, :, None] * 10 + np.arange(7)[None, None, :]
        np.testing.assert_array_equal(reader.read_tile(0, 5)["displacement_m"], expected)


@pytest.mark.parametrize("mode", ["incomplete", "duplicate", "cancelled", "before_publish"])
def test_streaming_writer_never_publishes_partial_or_failed_coverage(tmp_path, mode):
    path = tmp_path / "failed.h5"
    def reject(staging):
        assert staging.is_file() and not path.exists()
        raise RuntimeError("cancel before publication")
    with pytest.raises((io.NativeSBASIOError, RuntimeError)):
        with io.NativeStackWriter(path, DATES, PAIRS, (3, 1, 2), time_basis="UTC_DATE",
                tile_shape=(1, 1), before_publish=reject if mode == "before_publish" else None) as writer:
            values = np.zeros((3, 1, 1))
            writer.write_window(0, 1, 0, 1, values, np.ones(values.shape, dtype=bool))
            if mode == "cancelled":
                raise RuntimeError("cancelled")
            if mode == "duplicate":
                with pytest.raises(io.NativeSBASIOError, match="WINDOW_COVERAGE_INVALID"):
                    writer.write_window(0, 1, 0, 1, values, np.ones(values.shape, dtype=bool))
            if mode == "before_publish":
                writer.write_window(0, 1, 1, 2, values, np.ones(values.shape, dtype=bool))
    assert not path.exists() and not list(tmp_path.glob(".native-sbas-*"))


def test_full_covariance_above_512_uses_explicit_memory_budget(tmp_path):
    from datetime import date, timedelta
    from itertools import combinations
    dates = tuple((date(2020, 1, 1) + timedelta(days=i)).isoformat() for i in range(33))
    pairs = np.asarray(list(combinations(range(33), 2))[:513], dtype=np.int64)
    values = np.zeros((513, 1, 1))
    path = io.create_native_stack(tmp_path / "covariance.h5", dates, pairs, values,
        np.ones(values.shape, dtype=bool), time_basis="UTC_DATE", covariance_m2=np.eye(513),
        uncertainty_reference_pixel=(0, 0))
    with io.StackReader(path) as reader:
        assert reader.covariance_m2.shape == (513, 513)
        np.testing.assert_array_equal(np.diag(reader.covariance_m2), np.ones(513))
    with pytest.raises(io.NativeSBASIOError, match="COVARIANCE_BYTE_LIMIT"):
        with io.StackReader(path, max_covariance_bytes=1_000_000):
            pass


def test_compressed_storage_chunk_must_fit_memory_before_a_tiny_window_is_read(tmp_path):
    path = native(tmp_path / 'compressed-chunk.h5')
    with h5py.File(path, 'r+') as file:
        del file['displacement'], file['valid']
        file.create_dataset('displacement', shape=(3,128,128), dtype='f8',
                            chunks=(1,128,128), compression='gzip', fillvalue=0.)
        file.create_dataset('valid', shape=(3,128,128), dtype=bool,
                            chunks=(1,128,128), compression='gzip', fillvalue=True)
    with pytest.raises(io.NativeSBASIOError, match='HDF5_CHUNK_BYTE_LIMIT'):
        with io.StackReader(path, max_tile_bytes=4096):
            pass
