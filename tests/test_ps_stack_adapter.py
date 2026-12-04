"""PS adapter contract tests using explicit synthetic upstream products."""
from pathlib import Path
import json
import tempfile
import unittest

import h5py
import numpy as np

from insar_monitor.processing.ps import PSStackAdapterError, build_ps_stack_from_scene_export
from isce2_s1.errors import ProcessingError
from isce2_s1.export import write_mintpy_inputs_streaming
from isce2_s1.filtering import multilook
from isce2_s1.stack import _write_ps_amplitude_dispersion
from psinsar import read_stack


class PSStackAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dates = ["20250101", "20250113", "20250125", "20250206", "20250218"]
        # A chronological reference star with the actual reference in the middle.
        self.reference = self.dates[2]
        self.pairs = [(self.dates[0], self.reference), (self.dates[1], self.reference),
                      (self.reference, self.dates[3]), (self.reference, self.dates[4])]
        self.shape = (5, 4, 5)

    def write_inputs(self, *, pairs=None, amplitude=True):
        pairs = self.pairs if pairs is None else pairs
        phase = np.zeros((len(pairs), *self.shape[1:]), dtype=np.float32)
        # Upstream phase is reference times conjugate secondary. The adapter
        # must orient both sides of the star to secondary minus reference.
        values = [0.4, 0.2, -0.7, -1.0]
        for index in range(len(pairs)):
            phase[index] = values[index]
        coherence = np.full_like(phase, 0.8)
        components = np.ones(phase.shape, dtype=np.uint32)
        if len(pairs) == 4:
            components[2, 0, 0] = 0
            phase[2, 0, 0] = np.nan
            coherence[2, 0, 0] = np.nan
        baselines = np.broadcast_to(np.arange(1, len(pairs) + 1, dtype=np.float32)[:, None, None], phase.shape).copy()
        geometry = {
            "height": np.full(self.shape[1:], 130.0),
            "latitude": np.broadcast_to(48.2 - np.arange(self.shape[1])[:, None] * 1e-4, self.shape[1:]).copy(),
            "longitude": np.broadcast_to(28.1 + np.arange(self.shape[2])[None, :] * 1e-4, self.shape[1:]).copy(),
            "incidenceAngle": np.full(self.shape[1:], 37.0),
            "azimuthAngle": np.full(self.shape[1:], -104.0),
            "slantRangeDistance": np.full(self.shape[1:], 850000.0),
        }
        if amplitude:
            geometry["amplitudeDispersion"] = np.full(self.shape[1:], 0.12)
        product_root = Path(tempfile.mkdtemp(prefix="ps-products-", dir=self.root))
        products = []
        for index in range(len(pairs)):
            product = {}
            for name, values in (("unwrapped", phase), ("coherence", coherence),
                                 ("connect_component", components), ("bperp", baselines)):
                path = product_root / f"{index:04d}-{name}.npy"
                np.save(path, values[index], allow_pickle=False)
                product[name] = path
            products.append(product)
        geometry_contract = {
            "grid": {"kind": "geographic", "coordinate_reference": "EPSG:4326",
                "product_shape": list(self.shape[1:]), "width": self.shape[2], "height": self.shape[1],
                "pixel_coordinate_convention": "centre", "west": 28.1, "north": 48.2,
                "x_step": 1e-4, "y_step": -1e-4},
            "geometry_fields": {
                "height": {"dataset": "height", "unit": "m"},
                "latitude": {"dataset": "latitude", "unit": "degree"},
                "longitude": {"dataset": "longitude", "unit": "degree"},
                "incidenceAngle": {"dataset": "incidenceAngle", "unit": "degree"},
                "azimuthAngle": {"dataset": "azimuthAngle", "unit": "degree"}},
            "los": {"positive": "toward_satellite", "incidence_dataset": "incidenceAngle",
                "azimuth_dataset": "azimuthAngle"},
            "units": {"displacement": "m", "velocity": "m/year"},
            "mask_semantics": {"component_datum": "measured_overlap_ties; disconnected components remain separate"},
            "phase_convention": "earlier_times_conjugate_later; geometric_difference_subtracted_once"}
        return write_mintpy_inputs_streaming(
            self.root / "inputs", self.dates, pairs, products, geometry, 0.0555,
            geometry_contract=geometry_contract,
            metadata={"REFERENCE_DATE": self.reference,
                      "BPERP_REPRESENTATION": "difference_of_epoch_baselines_relative_to_common_reference",
                      "PS_AMPLITUDE_DISPERSION_SOURCE": "temporal_cv_of_coregistered_complex_slc_amplitudes",
                      "PS_AMPLITUDE_DISPERSION_DATES": ",".join(self.dates)})

    def test_builds_canonical_stack_and_preserves_signs_masks_and_provenance(self):
        paths = self.write_inputs()
        result = build_ps_stack_from_scene_export(paths, self.root / "ps-stack", tile_rows=2)
        self.assertEqual(result["status"], "PREPARED")
        self.assertEqual(result["scientific_status"], "NOT_INDEPENDENTLY_VALIDATED")
        stack = read_stack(result["stack_path"])
        self.assertEqual(stack.phase_convention, "secondary_minus_reference")
        self.assertEqual(stack.reference_epoch, 2)
        self.assertEqual(stack.shape, (20, 5))
        np.testing.assert_allclose(stack.phase_rad[1, [0, 1, 3, 4]], [0.4, 0.2, 0.7, 1.0], atol=1e-6)
        self.assertTrue(np.isnan(stack.phase_rad[0, 3]))
        self.assertEqual(stack.phase_rad[0, 2], 0.0)
        self.assertAlmostEqual(float(stack.amplitude_dispersion[0]), 0.12, places=6)
        self.assertTrue(stack.metadata["source_manifest_sha256"])
        self.assertEqual(stack.metadata["metric_crs"], result["metric_crs"])
        # First star edge is date1 -> reference, so its canonical baseline is
        # the negative of the upstream oriented edge baseline.
        expected = -4 * np.pi * (-1.0) * 1.0 / (0.0555 * 850000 * np.sin(np.deg2rad(37.0)))
        self.assertAlmostEqual(float(stack.topo_phase_per_m[1, 0]), expected, places=10)

    def test_rejects_non_star_network_and_missing_real_slc_dispersion(self):
        chain = list(zip(self.dates[:-1], self.dates[1:]))
        paths = self.write_inputs(pairs=chain)
        with self.assertRaises(PSStackAdapterError) as raised:
            build_ps_stack_from_scene_export(paths, self.root / "bad-network")
        self.assertEqual(raised.exception.code, "PS_NETWORK_NOT_REFERENCE_STAR")

        # Use a fresh destination because the writer publishes atomically.
        self.root.joinpath("inputs").rename(self.root / "chain-inputs")
        paths = self.write_inputs(amplitude=False)
        with self.assertRaises(PSStackAdapterError) as raised:
            build_ps_stack_from_scene_export(paths, self.root / "bad-amplitude")
        self.assertEqual(raised.exception.code, "PS_REQUIRED_OBSERVABLE_MISSING")

    def test_amplitude_dispersion_uses_temporal_true_slc_amplitude(self):
        sources = {}
        for index, date in enumerate(self.dates[:4], start=1):
            slc = np.full((4, 6), index + 0j, dtype=np.complex64)
            valid = np.ones((4, 6), dtype=bool)
            if index == 4:
                valid[0, 0] = False
            slc_path, valid_path = self.root / f"{date}.npy", self.root / f"{date}-valid.npy"
            np.save(slc_path, slc)
            np.save(valid_path, valid)
            sources[date] = {"slc": slc_path, "valid": valid_path}
        output = self.root / "amplitude"
        paths = _write_ps_amplitude_dispersion(sources, self.dates[:4], output, (1, 1))
        dispersion = np.load(paths["amplitude_dispersion"])
        support = np.load(paths["epoch_count"])
        expected = np.std([1, 2, 3, 4], ddof=0) / np.mean([1, 2, 3, 4])
        self.assertAlmostEqual(float(dispersion[1, 1]), expected, places=6)
        self.assertEqual(int(support[0, 0]), 3)
        self.assertTrue(np.isfinite(dispersion[0, 0]))

    def test_nondivisible_amplitude_grid_matches_ifg_crop_mask_and_tile_contract(self):
        dates = self.dates[:4]
        rows, cols = np.indices((7, 9))
        sources = {}
        for index, date in enumerate(dates):
            amplitude = 1.0 + rows * .1 + cols * .01 + index * .2
            valid = np.ones((7, 9), dtype=bool)
            if index == 0:
                valid[:2, :5] = False
                valid[2, :1] = False
            slc_path, valid_path = self.root / f"look-{index}.npy", self.root / f"look-{index}-valid.npy"
            np.save(slc_path, amplitude.astype(np.complex64))
            np.save(valid_path, valid)
            sources[date] = {"slc": slc_path, "valid": valid_path}

        first = _write_ps_amplitude_dispersion(sources, dates, self.root / "looked-a", (3, 7),
                                               tile_rows=1, min_valid_fraction=.5)
        second = _write_ps_amplitude_dispersion(sources, dates, self.root / "looked-b", (3, 7),
                                                tile_rows=2, min_valid_fraction=.5)
        dispersion = np.load(first["amplitude_dispersion"])
        support = np.load(first["epoch_count"])
        self.assertEqual(dispersion.shape, (2, 1))
        np.testing.assert_array_equal(dispersion, np.load(second["amplitude_dispersion"]))
        np.testing.assert_array_equal(support, np.load(second["epoch_count"]))
        self.assertEqual(support[:, 0].tolist(), [3, 4])

        looked, good, count = multilook(np.ones((7, 9), dtype=np.complex64), (3, 7),
                                        valid=np.load(sources[dates[0]]["valid"]),
                                        min_valid_fraction=.5)
        self.assertEqual(looked.shape, dispersion.shape)
        np.testing.assert_array_equal(good[:, 0], [False, True])
        self.assertEqual(count[:, 0].tolist(), [10, 21])
        contract = json.loads((self.root / "looked-a" / "grid.json").read_text())
        self.assertEqual(contract["policy"], "drop_incomplete_bottom_and_right_cells")
        self.assertEqual(contract["input_shape"], [7, 9])
        self.assertEqual(contract["looked_shape"], [2, 1])
        self.assertEqual(contract["dropped_bottom_pixels"], 1)
        self.assertEqual(contract["dropped_right_pixels"], 2)
        self.assertEqual(contract["first_cell_center_offset_input_pixels"], [1.0, 3.0])

    def test_multilook_grid_smaller_than_factors_is_rejected_without_output(self):
        sources = {}
        for index, date in enumerate(self.dates[:4]):
            slc = np.ones((2, 6), dtype=np.complex64)
            valid = np.ones(slc.shape, dtype=bool)
            slc_path, valid_path = self.root / f"small-{index}.npy", self.root / f"small-{index}-valid.npy"
            np.save(slc_path, slc)
            np.save(valid_path, valid)
            sources[date] = {"slc": slc_path, "valid": valid_path}
        with self.assertRaisesRegex(ProcessingError, "PS_AMPLITUDE_GRID"):
            _write_ps_amplitude_dispersion(sources, self.dates[:4], self.root / "too-small", (3, 7))
        self.assertFalse((self.root / "too-small").exists())


if __name__ == "__main__":
    unittest.main()
