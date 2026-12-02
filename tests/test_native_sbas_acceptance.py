"""Independent analytic checks, not external geodetic or native-SAR truth.

The expected numbers below come from hand-solvable graph/GLS identities.  They
do not use the engine's design matrix or solver to construct their own oracle.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from insar_monitor.processing.native_sbas import (
    NativeSBASContractError,
    build_design_matrix,
    fit_linear_velocity,
    fundamental_cycle_closures,
    invert_pixel,
)


TRIANGLE = np.array([[0, 1], [1, 2], [0, 2]], dtype=np.int64)
SIGMA = 0.002


def test_triangle_known_noise_has_exact_solution_and_nonzero_uncertainty():
    result = invert_pixel(
        np.array([0.001, 0.002, 0.003]), TRIANGLE, 3,
        covariance_m2=np.full(3, SIGMA**2), uncertainty_mode="provided",
    )
    assert result.status == "SOLVED" and result.rank == 2 and result.dof == 1
    np.testing.assert_allclose(result.timeseries_m, [0, 0.001, 0.003], atol=1e-17)
    expected = SIGMA**2 / 3 * np.array([[0, 0, 0], [0, 2, 1], [0, 1, 2]])
    np.testing.assert_allclose(result.covariance_m2, expected, rtol=2e-14, atol=1e-20)
    np.testing.assert_allclose(result.residual_m, 0, atol=1e-17)
    assert result.chi_square == pytest.approx(0, abs=1e-26)
    assert result.variance_scale == 1
    assert result.covariance_m2[1, 1] > 0


def test_triangle_single_edge_error_has_exact_residual_and_chi_square():
    error = 0.0009
    result = invert_pixel(
        [0.001, 0.002 + error, 0.003], TRIANGLE, 3,
        covariance_m2=np.full(3, SIGMA**2), uncertainty_mode="provided",
    )
    np.testing.assert_allclose(
        result.timeseries_m, [0, 0.001 - error / 3, 0.003 + error / 3], atol=1e-17,
    )
    np.testing.assert_allclose(result.residual_m, [error / 3, error / 3, -error / 3], atol=1e-17)
    assert result.residual_rms_m == pytest.approx(error / 3)
    assert result.chi_square == pytest.approx(error**2 / (3 * SIGMA**2))


def test_correlated_triangle_matches_closed_form_conditional_projection():
    # For closure c=[1,1,-1], Cc=s²[3,3,-1] and c'Cc=7s².
    # GLS residual is Cc*(c'y)/(c'Cc), with no diagonal approximation.
    covariance = SIGMA**2 * np.array([[2, 1, 0], [1, 3, 1], [0, 1, 2]])
    result = invert_pixel(
        [0.001, 0.002, 0.004], TRIANGLE, 3,
        covariance_m2=covariance, uncertainty_mode="provided",
    )
    np.testing.assert_allclose(result.timeseries_m, [0, 0.010 / 7, 0.027 / 7], atol=1e-17)
    np.testing.assert_allclose(result.residual_m, [-0.003 / 7, -0.003 / 7, 0.001 / 7], atol=1e-17)
    expected = SIGMA**2 / 7 * np.array([[0, 0, 0], [0, 5, 3], [0, 3, 13]])
    np.testing.assert_allclose(result.covariance_m2, expected, rtol=3e-14, atol=1e-20)
    assert result.chi_square == pytest.approx(0.001**2 / (7 * SIGMA**2))


def test_masked_tree_is_solved_but_has_no_residual_noise_estimate():
    values = np.array([0.001, 0.002, np.nan])
    valid = np.array([True, True, False])
    supplied = invert_pixel(
        values, TRIANGLE, 3, valid=valid,
        covariance_m2=np.full(3, SIGMA**2), uncertainty_mode="provided",
    )
    estimated = invert_pixel(values, TRIANGLE, 3, valid=valid, uncertainty_mode="residual_iid")
    np.testing.assert_allclose(supplied.timeseries_m, [0, 0.001, 0.003], atol=1e-17)
    np.testing.assert_allclose(
        supplied.covariance_m2, SIGMA**2 * np.array([[0, 0, 0], [0, 1, 1], [0, 1, 2]]),
        rtol=2e-14, atol=1e-20,
    )
    assert supplied.status == estimated.status == "SOLVED"
    assert supplied.dof == estimated.dof == 0
    assert estimated.covariance_m2 is None and estimated.variance_scale is None
    assert np.isnan(supplied.residual_m[2])
    closures = fundamental_cycle_closures(values, TRIANGLE, 3, valid=valid)
    assert closures.cycle_count == 0 and closures.network_rank == 2


@pytest.mark.parametrize("valid,status,rank", [
    ([True, False, False], "DISCONNECTED", 1),
    ([False, False, False], "NO_DATA", 0),
])
def test_missing_pixel_edges_never_fill_unidentified_epochs_with_zero(valid, status, rank):
    result = invert_pixel([0.0, np.nan, np.nan], TRIANGLE, 3, valid=valid)
    assert result.status == status and result.rank == rank
    assert np.isnan(result.timeseries_m).all()
    assert result.covariance_m2 is None
    trend = fit_linear_velocity([0.0, np.nan, np.nan], TRIANGLE, [0, 1, 2], valid=valid)
    assert trend.status == status and np.isnan(trend.estimate_m_per_year)


def test_zero_is_a_valid_observation_and_nonfinite_values_require_a_mask():
    result = invert_pixel([0.0, 0.0, 0.0], TRIANGLE, 3, uncertainty_mode="none")
    assert result.status == "SOLVED" and result.used_mask.all()
    np.testing.assert_array_equal(result.timeseries_m, [0, 0, 0])
    with pytest.raises(NativeSBASContractError, match="OBSERVATION_NONFINITE"):
        invert_pixel([0.0, np.nan, 0.0], TRIANGLE, 3)


def test_reference_change_transforms_full_covariance_and_preserves_pair_predictions():
    values = np.array([0.001, 0.0029, 0.003])
    covariance = SIGMA**2 * np.array([[2, 1, 0], [1, 3, 1], [0, 1, 2]])
    initial = invert_pixel(values, TRIANGLE, 3, covariance_m2=covariance, uncertainty_mode="provided")
    changed = invert_pixel(
        values, TRIANGLE, 3, reference_index=1,
        covariance_m2=covariance, uncertainty_mode="provided",
    )
    transform = np.eye(3)
    transform[:, 1] -= 1
    np.testing.assert_allclose(changed.timeseries_m, transform @ initial.timeseries_m, atol=1e-17)
    np.testing.assert_allclose(changed.covariance_m2, transform @ initial.covariance_m2 @ transform.T, atol=1e-19)
    np.testing.assert_allclose(changed.residual_m, initial.residual_m, atol=1e-17)
    assert changed.timeseries_m[1] == 0
    np.testing.assert_array_equal(changed.covariance_m2[1], [0, 0, 0])


def test_ifg_permutation_preserves_correlated_solution():
    values = np.array([0.001, 0.002, 0.004])
    covariance = SIGMA**2 * np.array([[2, 1, 0], [1, 3, 1], [0, 1, 2]])
    order = np.array([2, 0, 1])
    original = invert_pixel(values, TRIANGLE, 3, covariance_m2=covariance, uncertainty_mode="provided")
    permuted = invert_pixel(values[order], TRIANGLE[order], 3,
                            covariance_m2=covariance[np.ix_(order, order)], uncertainty_mode="provided")
    np.testing.assert_allclose(permuted.timeseries_m, original.timeseries_m, atol=1e-17)
    np.testing.assert_allclose(permuted.covariance_m2, original.covariance_m2, atol=1e-19)
    np.testing.assert_allclose(permuted.residual_m, original.residual_m[order], atol=1e-17)


def test_velocity_uses_ifg_covariance_not_independent_reconstructed_epochs():
    result = fit_linear_velocity(
        [0.001, 0.002, 0.003], TRIANGLE, [0.0, 1.0, 2.0],
        covariance_m2=np.full(3, SIGMA**2), uncertainty_mode="provided",
    )
    assert result.status == "SOLVED" and result.rank == 1 and result.dof == 2
    assert result.estimate_m_per_year == pytest.approx(0.0015, rel=1e-14)
    assert result.variance_m2_per_year2 == pytest.approx(SIGMA**2 / 6, rel=1e-14)
    np.testing.assert_allclose(result.residual_m, [-0.0005, 0.0005, 0], atol=1e-17)


def test_velocity_uses_actual_irregular_time_intervals():
    times = np.array([0.0, 0.25, 2.0])
    velocity = -0.008
    values = velocity * np.array([0.25, 1.75, 2.0])
    result = fit_linear_velocity(values, TRIANGLE, times, uncertainty_mode="none")
    assert result.estimate_m_per_year == pytest.approx(velocity, rel=1e-14)
    assert result.variance_m2_per_year2 is None


def test_acquisition_integer_cycles_are_invisible_to_closure_and_residuals():
    wavelength = 0.056
    values = np.array([0.001, 0.002, 0.003])
    cycles = np.array([0, 1, -1])
    cycle_changes = np.array([1, -2, -1])
    altered = values + wavelength / 2 * cycle_changes
    first = invert_pixel(values, TRIANGLE, 3, uncertainty_mode="none")
    second = invert_pixel(altered, TRIANGLE, 3, uncertainty_mode="none")
    np.testing.assert_allclose(second.timeseries_m - first.timeseries_m, wavelength / 2 * cycles, atol=2e-17)
    np.testing.assert_allclose(second.residual_m, first.residual_m, atol=3e-17)
    np.testing.assert_allclose(fundamental_cycle_closures(altered, TRIANGLE, 3).closures_m, 0, atol=2e-17)
    # SOLVED describes linear identifiability, not a resolution of these cycles.
    assert first.status == second.status == "SOLVED"
    assert not hasattr(second, "scientific_acceptance")
    assert not hasattr(second, "ambiguity_resolved")


@pytest.mark.parametrize("covariance", [np.zeros(3), np.diag([1, 1, 0]), np.array([[2, -1, 1], [-1, 2, 1], [1, 1, 2]])])
def test_unsupported_singular_noise_is_rejected_instead_of_pseudoinverse_acceptance(covariance):
    with pytest.raises(NativeSBASContractError, match="COVARIANCE_NOT_PD"):
        invert_pixel([0.001, 0.002, 0.004], TRIANGLE, 3,
                     covariance_m2=covariance, uncertainty_mode="provided")


def test_duplicate_ifgs_cannot_manufacture_redundancy():
    with pytest.raises(NativeSBASContractError, match="DUPLICATE_PAIR"):
        build_design_matrix([[0, 1], [0, 1], [1, 2]], 3)


def test_engine_preserves_caller_arrays_and_returns_readonly_estimates():
    values = np.array([0.001, 0.002, 0.003])
    pairs = TRIANGLE.copy()
    valid = np.ones(3, dtype=bool)
    covariance = np.eye(3) * SIGMA**2
    copies = [item.copy() for item in (values, pairs, valid, covariance)]
    result = invert_pixel(values, pairs, 3, valid=valid, covariance_m2=covariance, uncertainty_mode="provided")
    for actual, expected in zip((values, pairs, valid, covariance), copies):
        np.testing.assert_array_equal(actual, expected)
    for array in (result.timeseries_m, result.covariance_m2, result.residual_m, result.used_mask):
        assert not array.flags.writeable


def _write_prepared_raster(path, values, *, scheme="BIL", endian="l", role="phase", x_origin=100):
    """Write an explicitly synthetic XML/raw fixture with independently laid out bands."""
    height, width = values.shape
    bands = 2 if role == "phase" else 1
    dtype = "u1" if role == "components" else ("<" if endian == "l" else ">") + "f4"
    band_values = np.stack([np.full_like(values, 97), values]) if bands == 2 else values[None]
    laid_out = {"BIL": band_values.transpose(1, 0, 2),
                "BIP": band_values.transpose(1, 2, 0), "BSQ": band_values}[scheme]
    path.parent.mkdir(parents=True, exist_ok=True)
    laid_out.astype(dtype).tofile(path)
    scalar = lambda name, value: f'<property name="{name}"><value>{value}</value></property>'
    properties = {"width": width, "length": height, "number_bands": bands, "scheme": scheme,
                  "data_type": "BYTE" if role == "components" else "FLOAT", "byte_order": endian,
                  "file_name": "/archived/path/that/must/not/be/followed/" + path.name}
    xml = "<image_name>" + "".join(scalar(k, v) for k, v in properties.items())
    for name, size, origin in (("coordinate1", width, x_origin), ("coordinate2", height, 200)):
        xml += f'<component name="{name}">' + scalar("size", size) + scalar("startingvalue", origin) + scalar("delta", 1) + "</component>"
    xml += "</image_name>"
    path.with_name(path.name + ".xml").write_text(xml, encoding="utf-8")


@pytest.mark.parametrize("scheme", ["BIL", "BIP", "BSQ"])
@pytest.mark.parametrize("endian", ["l", "b"])
def test_prepared_isce_reader_obeys_actual_band_endian_interleave_and_crop(tmp_path, scheme, endian):
    from insar_monitor.processing.native_sbas_isce import inspect_isce_raster, read_isce_crop
    phase = np.array([[0, 7, -8], [12, -14, 21]], dtype=float)
    path = tmp_path / "filt_fine.unw"
    _write_prepared_raster(path, phase, scheme=scheme, endian=endian)
    layout = inspect_isce_raster(path, role="phase")
    np.testing.assert_array_equal(read_isce_crop(layout, (0, 2, 1, 3)), phase[:, 1:3])


@pytest.mark.parametrize("defect,code", [("truncated", "RASTER_BYTES"), ("coordinate", "XML_GRID"), ("basename", "XML_FILE_IDENTITY")])
def test_prepared_isce_reader_rejects_contradictory_file_contract(tmp_path, defect, code):
    from insar_monitor.processing.native_sbas_isce import ISCEImportError, inspect_isce_raster
    path = tmp_path / "filt_fine.unw"
    _write_prepared_raster(path, np.zeros((2, 3)))
    xml = path.with_name(path.name + ".xml")
    if defect == "truncated":
        path.write_bytes(path.read_bytes()[:-1])
    elif defect == "coordinate":
        xml.write_text(xml.read_text(encoding="utf-8").replace('<property name="size"><value>3</value>', '<property name="size"><value>4</value>'))
    else:
        xml.write_text(xml.read_text(encoding="utf-8").replace("/filt_fine.unw</value>", "/wrong.unw</value>"))
    with pytest.raises(ISCEImportError, match=code):
        inspect_isce_raster(path, role="phase")


def test_prepared_isce_import_preserves_phase_scale_zero_masks_and_provenance(tmp_path):
    pytest.importorskip("h5py")
    from insar_monitor.processing.native_sbas_io import StackReader
    from insar_monitor.processing.native_sbas_isce import PHASE_CONVENTION, import_isce_stack
    import hashlib
    import json

    source = tmp_path / "prepared"
    phase = np.array([[0, 2 * np.pi, -2 * np.pi], [1, -1, 0]], dtype=np.float32)
    component = np.array([[1, 1, 1], [1, 1, 0]], dtype=np.uint8)
    for pair in ("20200101_20200113", "20200113_20200125", "20200101_20200125"):
        directory = source / "merged" / "interferograms" / pair
        for name, values, role in (("filt_fine.unw", phase, "phase"),
                                   ("filt_fine.cor", np.full(phase.shape, 0.8), "coherence"),
                                   ("filt_fine.unw.conncomp", component, "components")):
            _write_prepared_raster(directory / name, values, role=role)
    originals = {path: path.read_bytes() for path in source.rglob("*") if path.is_file()}
    output = tmp_path / "cropped.h5"
    result = import_isce_stack(source, output, (0, 2, 0, 3), wavelength_m=0.056, phase_convention=PHASE_CONVENTION)
    assert result["mintpy_used"] is False and result["raw_slc_processed"] is False
    assert result["scientific_readiness"] == "NOT_VALIDATED"
    with StackReader(output) as reader:
        tile = reader.read_tile(0, 2)
        np.testing.assert_allclose(tile["displacement_m"][0], phase.astype(float) * (-0.056 / (4 * np.pi)))
        assert tile["displacement_m"][0, 0, 1] == pytest.approx(-0.028, abs=1e-9)
        assert tile["valid"][0, 0, 0] and tile["displacement_m"][0, 0, 0] == 0
        assert not tile["valid"][0, 1, 2]
        np.testing.assert_array_equal(tile["components"][0], component)
        assert reader.uncertainty_type == "NONE"
        manifest = output.with_suffix(".sources.json")
        assert reader.metadata["source_manifest_sha256"] == hashlib.sha256(manifest.read_bytes()).hexdigest()
        assert json.loads(manifest.read_text(encoding="utf-8"))["phase_convention"] == PHASE_CONVENTION
    assert all(path.read_bytes() == before for path, before in originals.items())
    with pytest.raises(ValueError):
        import_isce_stack(source, output, (0, 2, 0, 3), wavelength_m=0.056, phase_convention=PHASE_CONVENTION)


@pytest.mark.parametrize("ancestor", ["merged", "reference"])
def test_prepared_isce_import_rejects_ancestor_links_outside_declared_source(tmp_path, ancestor):
    from insar_monitor.processing.native_sbas_isce import ISCEImportError, PHASE_CONVENTION, import_isce_stack
    source, external = tmp_path / "source", tmp_path / "external"
    source.mkdir()
    external.mkdir()
    base = external if ancestor == "merged" else source
    directory = base / "merged/interferograms/20200101_20200113"
    for name, role, value in (("filt_fine.unw", "phase", 0.0),
                              ("filt_fine.cor", "coherence", 0.8),
                              ("filt_fine.unw.conncomp", "components", 1)):
        _write_prepared_raster(directory / name, np.array([[value]]), role=role)
    if ancestor == "reference":
        (external / "data.rsc").write_text("WAVELENGTH 0.056\n")
    target = external / "merged" if ancestor == "merged" else external
    try:
        (source / ancestor).symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("Host does not permit creating a directory symlink")
    output = tmp_path / "result.h5"
    with pytest.raises(ISCEImportError, match="INPUT_PATH_ESCAPE"):
        import_isce_stack(source, output, (0, 1, 0, 1), wavelength_m=0.056, phase_convention=PHASE_CONVENTION)
    assert not output.exists() and not output.with_suffix(".sources.json").exists()


@pytest.mark.skipif(
    not (Path(__file__).parent/'data/native_sbas_fernandina/manifest.json').is_file(),
    reason='Optional frozen Fernandina acceptance data are not included in this checkout',
)
def test_real_fernandina_workflow_matches_frozen_upstream_without_mintpy_or_network(tmp_path):
    """Real prepared data and frozen official estimates; no claim of physical truth."""
    h5py = pytest.importorskip("h5py")
    pytest.importorskip("scipy")
    import hashlib
    import json
    from pathlib import Path

    from insar_monitor.processing.native_sbas_workflow import (
        NativeSBASConfig, run_native_sbas, verify_native_sbas_output,
    )

    fixture = Path(__file__).parent / "data/native_sbas_fernandina"
    payload = (fixture / "manifest.json").read_bytes()
    assert hashlib.sha256(payload).hexdigest() == "07114de822d6b62227b3865a2b593802b7ef5987d8199af86272e31d0bcb9b30"
    manifest = json.loads(payload)
    for record in manifest["files"]:
        data = (fixture / record["path"]).read_bytes()
        assert len(data) == record["bytes"]
        assert hashlib.sha256(data).hexdigest() == record["sha256"]
    with np.load(fixture / "expected.npz", allow_pickle=False) as reference:
        expected = reference["timeseries_m"]
        used = reference["used_mask"]
        compared = reference["compared_mask"]
        assert expected.shape == (36, 32, 32) and used.shape == (102, 32, 32)
        assert compared.all()
        assert str(reference["input_sha256"]) == hashlib.sha256((fixture / "crop.h5").read_bytes()).hexdigest()
        assert str(reference["upstream_source_sha256"]) == manifest["upstream_source_sha256"]
        config = NativeSBASConfig(
            reference_pixel=tuple(manifest["reference_pixel_yx"]), reference_epoch=manifest["reference_epoch"],
            uncertainty_mode="residual_iid", coherence_min=manifest["minimum_coherence"],
            tile_rows=7, timeout_seconds=120,
        )
        result = run_native_sbas(fixture / "crop.h5", tmp_path / "run", config=config, input_format="native")
        assert result["state"] == "COMPLETED"
        assert result["pixel_counts"] == {
            "NO_DATA": 0, "SOLVED": 1023, "REFERENCE_ANCHOR": 1,
            "DISCONNECTED": 0, "ILL_CONDITIONED": 0,
        }
        assert result["scientific_readiness"] == "NOT_VALIDATED"
        assert result["scientific_acceptance"] is False
        assert result["integer_ambiguity_resolved"] is False
        assert result["reference"]["physically_stable"] == "NOT_ESTABLISHED"
        with h5py.File(tmp_path / "run/native_sbas.h5", "r") as product:
            np.testing.assert_allclose(product["timeseries"][:], expected,
                                       rtol=manifest["relative_tolerance"], atol=manifest["absolute_tolerance_m"])
            expected_counts = used.sum(axis=0)
            # The workflow fixes the self-reference contrast directly, so it
            # consumes no IFGs for that structural anchor's zero time series.
            expected_counts[tuple(manifest["reference_pixel_yx"])] = 0
            np.testing.assert_array_equal(product["numInvIfgram"][:], expected_counts)
            assert np.isfinite(product["velocity"][:]).all()
            assert np.isfinite(product["timeseriesStd"][:]).all()
        assert verify_native_sbas_output(tmp_path / "run")["status"] == "INTEGRITY_VERIFIED"


@pytest.mark.parametrize("wrong_reference", [False, True])
def test_benchmark_variance_binding_and_zero_anchor_path_are_explicit(tmp_path, monkeypatch, wrong_reference):
    """A synthetic protocol double tests the benchmark harness, not upstream truth."""
    pytest.importorskip("h5py")
    pytest.importorskip("scipy")
    import importlib.util
    from pathlib import Path
    from insar_monitor.processing.native_sbas_io import create_native_stack

    path = Path(__file__).parents[1] / "scripts/benchmark_native_sbas.py"
    spec = importlib.util.spec_from_file_location("synthetic_benchmark_contract_test", path)
    benchmark = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(benchmark)
    calls = []

    def synthetic_kernel(a, b, observations, tbase, **kwargs):
        weights = kwargs["weight_sqrt"]
        assert weights is None or np.isfinite(weights).all()
        calls.append(weights)
        y0, y1, y2 = observations[:, 0]
        expected = np.array([0, (2*y0-y1+y2)/3, (y0+y1+2*y2)/3], dtype=np.float32)
        return expected[:, None], 0, 3

    monkeypatch.setattr(benchmark, "load_pinned_upstream", lambda source: synthetic_kernel)
    stack = tmp_path / "synthetic.h5"
    values = np.array([0.001, 0.002, 0.003])[:, None, None] * np.array([[0, 1], [2, 3]])
    variance = np.full(values.shape, 1e-6)
    variance[:, 0, 0] = 0
    create_native_stack(
        stack, ["2020-01-01", "2020-01-13", "2020-01-25"], TRIANGLE, values,
        np.ones(values.shape, dtype=bool), time_basis="UTC_DATE", variance_m2=variance,
        uncertainty_reference_pixel=(0, 0), metadata={"test_only": True},
    )
    output = tmp_path / "synthetic-report.json"
    if wrong_reference:
        with pytest.raises(ValueError, match="another spatial reference"):
            benchmark.compare(stack, tmp_path / "unused-test-only-upstream.py", output,
                              reference_pixel=(0, 1), weighting="input_variance", max_pixels=4)
        assert not calls and not output.exists()
    else:
        with np.errstate(divide="raise", invalid="raise"):
            result = benchmark.compare(stack, tmp_path / "unused-test-only-upstream.py", output,
                                       reference_pixel=(0, 0), weighting="input_variance", max_pixels=4)
        assert calls[0] is None and len(calls) == 4
        assert result["mismatched_pixels"] == 0
        assert result["scientific_acceptance"] is False
