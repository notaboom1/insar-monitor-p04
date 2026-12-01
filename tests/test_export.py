"""Exchange-format tests: sign, masks, baseline provenance and atomic failure."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import h5py
import numpy as np

from isce2_s1.errors import ProcessingError
from isce2_s1.export import (
    AZIMUTH_CONVENTION, BPERP_CONVENTION, PHASE_CONVENTION,
    inspect_mintpy_inputs, write_isce_raster, write_mintpy_inputs, write_mintpy_inputs_streaming,
)


class MintPyExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dates = ["20250101", "20250113", "20250125"]
        self.pairs = [(self.dates[0], self.dates[1]), (self.dates[1], self.dates[2]),
                      (self.dates[0], self.dates[2])]
        self.shape = (3, 7, 9)
        self.wavelength = 0.0555
        self.phase = np.zeros(self.shape, dtype=np.float64)
        self.coherence = np.full(self.shape, 0.8, dtype=np.float32)
        self.components = np.ones(self.shape, dtype=np.uint32)
        self.baseline = np.array([10.0, 12.0, 22.0])
        self.geometry = {
            "height": np.full(self.shape[1:], 130.0),
            "latitude": np.full(self.shape[1:], 48.2),
            "longitude": np.full(self.shape[1:], 28.1),
            "incidenceAngle": np.full(self.shape[1:], 37.0),
            "azimuthAngle": np.full(self.shape[1:], -104.0),
        }

    def write(self, **changes):
        params = dict(output_dir=self.root / "inputs", dates=self.dates, pairs=self.pairs,
                      unwrap_phase=self.phase, coherence=self.coherence,
                      connect_component=self.components, geometry=self.geometry,
                      wavelength=self.wavelength, bperp=self.baseline)
        params.update(changes)
        return write_mintpy_inputs(**params)

    def assert_code(self, code, callable):
        with self.assertRaises(ProcessingError) as raised:
            callable()
        self.assertEqual(raised.exception.code, code)

    def test_standard_datasets_are_readable_with_correct_types(self):
        paths = self.write()
        result = inspect_mintpy_inputs(paths)
        self.assertTrue(result["schema_valid"])
        self.assertEqual(result["scientific_validation"], "not_established_by_schema_check")
        self.assertEqual(result["shape"], list(self.shape))
        with h5py.File(paths["ifgramStack"], "r") as stack:
            self.assertEqual(stack["date"].shape, (3, 2))
            self.assertEqual(stack["date"].dtype, np.dtype("S8"))
            self.assertTrue(stack["dropIfgram"][:].all())
            self.assertEqual(stack["dropIfgram"].dtype, np.dtype(bool))
            self.assertEqual(stack["unwrapPhase"].dtype, np.dtype("float32"))
            self.assertEqual(stack["connectComponent"].dtype, np.dtype("uint32"))
            self.assertEqual(stack.attrs["PROCESSOR"], "isce2_s1")
            self.assertEqual(stack.attrs["PHASE_CONVENTION"], PHASE_CONVENTION)
            self.assertEqual(stack.attrs["AZIMUTH_ANGLE_CONVENTION"], AZIMUTH_CONVENTION)
            np.testing.assert_array_equal(stack["bperp"][:], self.baseline)

    def test_mintpy_negative_conversion_yields_away_negative_without_phase_negation(self):
        # Independent analytic range changes: later target is farther by 1/3 mm.
        ranges = np.array([0.0, 0.001, 0.003])
        expected_pairs = np.array([0.001, 0.002, 0.003])
        self.phase[:] = (4 * np.pi / self.wavelength * expected_pairs)[:, None, None]
        paths = self.write()
        with h5py.File(paths["ifgramStack"], "r") as stack:
            observed_phase = stack["unwrapPhase"][:, 0, 0]
        # MintPy's actual design-matrix convention is -1 at first date, +1 at second.
        design = np.array([[1, 0], [-1, 1], [0, 1]], dtype=float)
        phase_ts = np.r_[0.0, np.linalg.lstsq(design, observed_phase, rcond=None)[0]]
        displacement_toward = phase_ts * (-self.wavelength / (4 * np.pi))
        np.testing.assert_allclose(displacement_toward, -ranges, atol=1e-9)

    def test_valid_zero_phase_survives_and_invalid_finite_data_become_nan(self):
        self.components[:, 0, 0] = 0
        self.phase[:, 0, 0] = 123.0
        paths = self.write()
        with h5py.File(paths["ifgramStack"], "r") as stack:
            self.assertTrue(np.isnan(stack["unwrapPhase"][:, 0, 0]).all())
            self.assertTrue(np.isnan(stack["coherence"][:, 0, 0]).all())
            np.testing.assert_array_equal(stack["unwrapPhase"][:, 1, 1], 0)
            np.testing.assert_array_equal(stack["connectComponent"][:, 1, 1], 1)

    def test_positive_component_requires_finite_phase_and_coherence(self):
        self.phase[0, 0, 0] = np.nan
        self.assert_code("EXPORT_MASK", self.write)
        self.phase[0, 0, 0] = 0
        self.coherence[0, 0, 0] = np.nan
        self.assert_code("EXPORT_MASK", self.write)

    def test_missing_baselines_are_rejected(self):
        self.assert_code("BPERP_REQUIRED", lambda: self.write(bperp=None))
        self.assertFalse((self.root / "inputs").exists())

    def test_spatial_baseline_is_retained_and_reduced_over_valid_samples_only(self):
        cube = np.broadcast_to(np.arange(9), self.shape).copy().astype(float)
        self.components[:, 0, 0] = 0
        cube[:, 0, 0] = 999999
        paths = self.write(bperp=cube)
        with h5py.File(paths["ifgramStack"], "r") as stack:
            self.assertTrue(np.isnan(stack["bperpSpatial"][:, 0, 0]).all())
            expected = [cube[i][self.components[i] > 0].mean() for i in range(3)]
            np.testing.assert_allclose(stack["bperp"][:], expected, rtol=1e-6)
        inspect_mintpy_inputs(paths)

    def test_empty_pair_and_noninteger_components_rejected(self):
        self.components[0] = 0
        self.assert_code("EXPORT_EMPTY_PAIR", self.write)
        self.components[0] = 1
        self.assert_code("EXPORT_COMPONENTS", lambda: self.write(connect_component=self.components.astype(float)))

    def test_disconnected_dates_are_not_silently_dropped(self):
        dates = self.dates + ["20250206"]
        self.assert_code("EXPORT_NETWORK_DISCONNECTED", lambda: self.write(dates=dates))

    def test_date_and_pair_validation(self):
        self.assert_code("EXPORT_DATES", lambda: self.write(dates=["20250101", "20250230", "20250301"]))
        self.assert_code("EXPORT_DATES", lambda: self.write(dates=self.dates[::-1]))
        self.assert_code("EXPORT_DATES", lambda: self.write(dates=["250101", "250113"]))
        self.assert_code("EXPORT_NETWORK", lambda: self.write(pairs=[self.pairs[0], self.pairs[0], self.pairs[2]]))
        self.assert_code("EXPORT_NETWORK", lambda: self.write(pairs=[self.pairs[0][::-1], *self.pairs[1:]]))

    def test_geometry_units_ranges_and_nodata_are_checked(self):
        geometry = {**self.geometry, "latitude": np.full(self.shape[1:], 123.0)}
        self.assert_code("EXPORT_GEOMETRY", lambda: self.write(geometry=geometry))
        geometry = {**self.geometry, "height": self.geometry["height"].copy()}
        geometry["height"][0, 0] = np.nan
        self.assert_code("EXPORT_GEOMETRY", lambda: self.write(geometry=geometry))
        self.components[:, 0, 0] = 0
        paths = self.write(geometry=geometry)
        inspect_mintpy_inputs(paths)

    def test_false_shadow_mask_is_not_fabricated(self):
        paths = self.write()
        with h5py.File(paths["geometryRadar"], "r") as geometry:
            self.assertNotIn("shadowMask", geometry)
            self.assertNotIn("layoverMask", geometry)
            np.testing.assert_allclose(geometry["height"][:], self.geometry["height"])

    def test_metadata_cannot_override_phase_sign_or_physical_facts(self):
        self.assert_code("EXPORT_METADATA_CONFLICT", lambda: self.write(metadata={"WAVELENGTH": 0.03}))
        self.assert_code("EXPORT_METADATA_CONFLICT", lambda: self.write(metadata={"MINTPY_PHASE_SIGN_MULTIPLIER": -1}))

    def test_actual_metadata_is_preserved_and_missing_fields_reported(self):
        metadata = {"ALOOKS": 3, "RLOOKS": 7, "PLATFORM": "sen", "RANGE_PIXEL_SIZE": 16.3}
        paths = self.write(metadata=metadata)
        report = inspect_mintpy_inputs(paths)
        self.assertIn("HEIGHT", report["missing_workflow_metadata"])
        self.assertNotIn("ALOOKS", report["missing_workflow_metadata"])
        with h5py.File(paths["ifgramStack"], "r") as stack:
            self.assertEqual(stack.attrs["ALOOKS"], 3)
            self.assertEqual(stack.attrs["RANGE_PIXEL_SIZE"], 16.3)

    def test_signed_baselines_and_common_reference_representation_are_preserved(self):
        representation = "difference_of_epoch_baselines_relative_to_common_reference"
        paths = self.write(bperp=np.array([-10.0, 12.0, 2.0]),
                           metadata={"BPERP_REPRESENTATION": representation,
                                     "REFERENCE_DATE": self.dates[0]})
        with h5py.File(paths["ifgramStack"], "r") as stack:
            np.testing.assert_array_equal(stack["bperp"][:], [-10.0, 12.0, 2.0])
            self.assertEqual(stack.attrs["BPERP_REPRESENTATION"], representation)
            self.assertEqual(stack.attrs["REFERENCE_DATE"], self.dates[0])
            self.assertEqual(stack.attrs["BPERP_CONVENTION"], BPERP_CONVENTION)
            self.assertIn("cross(target-ref_position,sec-ref_position)", stack.attrs["BPERP_CONVENTION"])

    def test_existing_output_is_not_overwritten(self):
        paths = self.write()
        before = paths["manifest"].read_bytes()
        self.assert_code("EXPORT_EXISTS", self.write)
        self.assertEqual(paths["manifest"].read_bytes(), before)

    def test_write_failure_never_publishes_partial_bundle(self):
        with patch("isce2_s1.export._write_geometry_file", side_effect=OSError("simulated full disk")):
            with self.assertRaises(OSError):
                self.write()
        self.assertFalse((self.root / "inputs").exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_postpublication_tampering_is_detected(self):
        paths = self.write()
        with h5py.File(paths["ifgramStack"], "r+") as stack:
            stack["unwrapPhase"][0, 0, 0] = 999
        self.assert_code("EXPORT_INTEGRITY", lambda: inspect_mintpy_inputs(paths))

    def test_missing_final_manifest_is_incomplete(self):
        paths = self.write()
        paths["manifest"].unlink()
        self.assert_code("EXPORT_INCOMPLETE", lambda: inspect_mintpy_inputs(paths))

    def test_float32_overflow_is_rejected(self):
        self.phase[0, 0, 0] = 1e100
        self.assert_code("EXPORT_PRECISION", self.write)

    def save_products(self, baseline=None):
        products = []
        baseline = (np.broadcast_to(self.baseline[:, None, None], self.shape)
                    if baseline is None else baseline)
        for index in range(len(self.pairs)):
            product = {}
            for name, values in (("unwrapped", self.phase), ("coherence", self.coherence),
                                 ("connect_component", self.components), ("bperp", baseline)):
                path = self.root / f"pair_{index}_{name}.npy"
                np.save(path, values[index])
                product[name] = path
            products.append(product)
        return products

    def stream(self, products):
        return write_mintpy_inputs_streaming(self.root / "streamed", self.dates, self.pairs,
                                             products, self.geometry, self.wavelength)

    def test_streaming_matches_array_writer_and_preserves_zero_masks(self):
        self.phase[:] = np.arange(self.phase.size).reshape(self.shape) / 100
        self.components[:, 0, 0] = 0
        baseline = np.broadcast_to(np.arange(self.shape[-1]), self.shape).astype(float).copy()
        baseline[:, 0, 0] = np.nan
        ordinary = self.write(bperp=baseline)
        streamed = self.stream(self.save_products(baseline))
        with h5py.File(ordinary["ifgramStack"], "r") as a, h5py.File(streamed["ifgramStack"], "r") as b:
            self.assertEqual(set(a), set(b))
            for name in a:
                if a[name].dtype.kind in "f":
                    np.testing.assert_allclose(a[name][:], b[name][:], equal_nan=True)
                else:
                    np.testing.assert_array_equal(a[name][:], b[name][:])
        inspect_mintpy_inputs(streamed)

    def test_streaming_explicitly_closes_all_memmaps(self):
        products = self.save_products()
        original_load = np.load
        opened = []
        def tracked(*args, **kwargs):
            array = original_load(*args, **kwargs)
            if isinstance(array, np.memmap):
                opened.append(array)
            return array
        with patch("isce2_s1.export.np.load", side_effect=tracked):
            self.stream(products)
        self.assertGreater(len(opened), 4)
        self.assertTrue(all(array._mmap.closed for array in opened))

    def test_streaming_missing_baseline_and_mask_conflict_fail(self):
        products = self.save_products()
        del products[1]["bperp"]
        self.assert_code("BPERP_REQUIRED", lambda: self.stream(products))
        self.assertFalse((self.root / "streamed").exists())
        products = self.save_products()
        bad = np.full(self.shape[1:], np.nan, dtype=np.float32)
        np.save(products[1]["bperp"], bad)
        self.assert_code("EXPORT_BASELINE", lambda: self.stream(products))
        self.assertFalse((self.root / "streamed").exists())
        self.assertFalse(list(self.root.glob(".streamed.partial-*")))

    def test_streaming_checks_later_row_blocks_and_closes_after_failure(self):
        self.shape = (3, 300, 9)
        self.phase = np.zeros(self.shape, dtype=np.float32)
        self.coherence = np.ones(self.shape, dtype=np.float32)
        self.components = np.ones(self.shape, dtype=np.uint32)
        self.geometry = {name: np.full(self.shape[1:], array[0, 0]) for name, array in self.geometry.items()}
        self.phase[2, 299, 8] = np.nan
        products = self.save_products()
        original_load, opened = np.load, []
        def tracked(*args, **kwargs):
            array = original_load(*args, **kwargs)
            opened.append(array)
            return array
        with patch("isce2_s1.export.np.load", side_effect=tracked):
            self.assert_code("EXPORT_MASK", lambda: self.stream(products))
        self.assertTrue(all(array._mmap.closed for array in opened))
        self.assertFalse((self.root / "streamed").exists())

    def test_streaming_and_inspection_read_single_pairs_in_bounded_rows(self):
        self.shape = (3, 300, 9)
        self.phase = np.zeros(self.shape, dtype=np.float32)
        self.coherence = np.ones(self.shape, dtype=np.float32)
        self.components = np.ones(self.shape, dtype=np.uint32)
        self.geometry = {name: np.full(self.shape[1:], array[0, 0]) for name, array in self.geometry.items()}
        products = self.save_products()
        original_getitem = h5py.Dataset.__getitem__
        read_shapes = []
        def bounded(dataset, index, *args, **kwargs):
            result = original_getitem(dataset, index, *args, **kwargs)
            if len(dataset.shape) == 3:
                read_shapes.append(result.shape)
                self.assertEqual(result.ndim, 2)
                self.assertLessEqual(result.shape[0], 256)
            return result
        with patch.object(h5py.Dataset, "__getitem__", bounded):
            paths = self.stream(products)
            inspect_mintpy_inputs(paths)
        self.assertGreater(len(read_shapes), 6)


class ISCENativeRasterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_complex_raster_and_sidecar_dimensions(self):
        data = (np.arange(20).reshape(4, 5) + 1j).astype(np.complex64)
        paths = write_isce_raster(self.root / "burst.int", data)
        np.testing.assert_array_equal(np.fromfile(paths["raster"], "<c8").reshape(4, 5), data)
        xml = ET.parse(paths["xml"]).getroot()
        self.assertEqual(xml.find("property[@name='WIDTH']/value").text, "5")
        vrt = ET.parse(paths["vrt"]).getroot()
        self.assertEqual(vrt.attrib["rasterYSize"], "4")
        self.assertEqual(vrt.find("VRTRasterBand/SourceFilename").text, "burst.int")
        self.assertTrue(paths["manifest"].is_file())

    def test_non_ascii_xml_filename_is_escaped_correctly(self):
        paths = write_isce_raster(self.root / "зміщення&дані.bin", np.ones((3, 4), dtype=np.float32))
        root = ET.parse(paths["vrt"]).getroot()
        self.assertEqual(root.find("VRTRasterBand/SourceFilename").text, "зміщення&дані.bin")

    def test_target_reuse_and_unsafe_dtype_are_rejected(self):
        write_isce_raster(self.root / "a.bin", np.zeros((2, 2), dtype=np.float32))
        with self.assertRaises(ProcessingError):
            write_isce_raster(self.root / "a.bin", np.ones((2, 2), dtype=np.float32))
        with self.assertRaises(ProcessingError):
            write_isce_raster(self.root / "b.bin", np.full((2, 2), 70000, dtype=np.int32), "int16")


if __name__ == "__main__":
    unittest.main()
