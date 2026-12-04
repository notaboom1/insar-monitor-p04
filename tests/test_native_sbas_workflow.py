"""End-to-end numerical workflow tests; all radar arrays here are synthetic."""
from dataclasses import replace
import hashlib
import json

import h5py
import numpy as np
import pytest

from insar_monitor.processing.native_sbas_io import create_native_stack
from insar_monitor.processing.native_sbas_workflow import (
    NativeSBASConfig, NativeSBASWorkflowError, epoch_times_years,
    load_native_sbas_config, read_native_sbas_pixel, run_native_sbas,
    verify_native_sbas_output,
)


def input_stack(tmp_path, *, provided=True, components=True, height=1):
    pairs = np.array([[0, 1], [1, 2], [0, 2]])
    reference = np.array([.2, -.1, .1])
    data = np.broadcast_to(reference[:, None, None], (3, height, 6)).copy()
    data[:, :, 1:4] += np.array([.001, .002, .003])[:, None, None]
    valid = np.ones(data.shape, dtype=bool)
    valid[2, :, 2] = False  # tree
    valid[1:, :, 3] = False  # disconnected
    labels = np.ones(data.shape, dtype=np.uint8)
    labels[:, :, 5] = 2  # not tied to reference's unwrap component
    path = tmp_path / "prepared input.h5"
    create_native_stack(path, ["2020-01-01", "2020-01-02", "2020-01-03"], pairs, data, valid,
        time_basis="UTC_DATE", wavelength_m=.056, variance_m2=np.ones(3) * 1e-6 if provided else None,
        uncertainty_reference_pixel=(0, 0) if provided else None,
        components=labels if components else None, coherence=np.ones(data.shape), keep=np.ones(3, dtype=bool),
        metadata={"test_only": True})
    return path


def config(**kwargs):
    return NativeSBASConfig((0, 0), 0, "provided", store_covariance=True, **kwargs)


def test_whole_hdf5_workflow_matches_analytic_result_and_preserves_inputs(tmp_path):
    source = input_stack(tmp_path)
    original = hashlib.sha256(source.read_bytes()).hexdigest()
    out = tmp_path / "output with spaces"
    report = run_native_sbas(source, out, config=config())
    assert report["state"] == "COMPLETED"
    assert report["engine"]["algorithm"] == "sha256-canonical-engine-source-manifest-v1"
    assert len(report["engine"]["sha256"]) == 64
    assert report["pixel_counts"] == {"REFERENCE_ANCHOR": 1, "SOLVED": 3,
                                      "DISCONNECTED": 1, "NO_DATA": 1, "ILL_CONDITIONED": 0}
    assert not report["scientific_acceptance"]
    assert report["integer_ambiguity_resolved"] is False
    assert report["corrections_applied_by_engine"] == []
    assert hashlib.sha256(source.read_bytes()).hexdigest() == original
    assert verify_native_sbas_output(out)["status"] == "INTEGRITY_VERIFIED"
    pixel = read_native_sbas_pixel(out, 0, 1)
    np.testing.assert_allclose(pixel["timeseries_m"], [0, .001, .003], atol=1e-15)
    np.testing.assert_allclose(pixel["covariance_m2"][1:, 1:], np.array([[2, 1], [1, 2]]) / 3e6)
    assert pixel["velocity_m_per_year"] == pytest.approx(.0015 * 365.25)
    assert pixel["velocity_std_m_per_year"] == pytest.approx(np.sqrt(1e-6 / 6) * 365.25)
    zero = read_native_sbas_pixel(out, 0, 4)
    np.testing.assert_array_equal(zero["timeseries_m"], np.zeros(3))
    assert zero["timeseries_std_m"][1] > 0
    disconnected = read_native_sbas_pixel(out, 0, 3)
    assert disconnected["status_code"] == 3 and np.isnan(disconnected["timeseries_m"]).all()
    with h5py.File(out / "native_sbas.h5", "r") as data:
        assert data.attrs["ENGINE_SHA256"] == report["engine"]["sha256"]
        assert data["cycleCount"][0, 1] == 1 and data["cycleCount"][0, 2] == 0
        assert np.isnan(data["closureRMS"][0, 2])
        assert data["temporalCoherence"][0, 2] == pytest.approx(1)
        assert data.attrs["SCIENTIFIC_READINESS"] == "NOT_VALIDATED"


def test_residual_uncertainty_is_missing_for_tree_and_model_scales_differ(tmp_path):
    source = input_stack(tmp_path, provided=False)
    cfg = replace(config(), uncertainty_mode="residual_iid")
    out = tmp_path / "result"
    run_native_sbas(source, out, config=cfg)
    tree = read_native_sbas_pixel(out, 0, 2)
    assert np.isnan(tree["timeseries_std_m"][1:]).all()
    assert tree["timeseries_std_m"][0] == 0  # gauge, not estimated precision
    assert tree["velocity_std_m_per_year"] > 0  # linear model has its own residual dof
    with h5py.File(out / "native_sbas.h5", "r") as data:
        assert data["dof"][0, 2] == 0 and data["velocityDof"][0, 2] == 1


def test_masked_ifg_does_not_need_a_valid_reference_when_dropped(tmp_path):
    source = input_stack(tmp_path)
    with h5py.File(source, "r+") as file:
        file["keep"][2] = False
        file["valid"][2, 0, 0] = False
    report = run_native_sbas(source, tmp_path / "result", config=config())
    assert report["retained_ifgrams"] == 2


def test_missing_components_requires_explicit_diagnostic_declaration(tmp_path):
    source = input_stack(tmp_path, components=False)
    with pytest.raises(NativeSBASWorkflowError, match="COMPONENTS_UNAVAILABLE"):
        run_native_sbas(source, tmp_path / "bad", config=config())
    assert not (tmp_path / "bad").exists()
    out = tmp_path / "declared"
    report = run_native_sbas(source, out, config=replace(config(), component_policy="unavailable_declared"))
    assert report["parameters"]["component_policy"] == "unavailable_declared"
    assert report["integer_ambiguity_resolved"] is False


def test_provided_uncertainty_cannot_be_reused_with_a_different_spatial_reference(tmp_path):
    source = input_stack(tmp_path)
    with pytest.raises(NativeSBASWorkflowError, match="UNCERTAINTY_REFERENCE"):
        run_native_sbas(source, tmp_path / "wrong reference", config=replace(config(), reference_pixel=(0, 1)))
    assert not (tmp_path / "wrong reference").exists()


def test_output_verifier_rejects_external_dataset_even_with_updated_receipt_hash(tmp_path):
    source = input_stack(tmp_path)
    out = tmp_path / "completed"
    run_native_sbas(source, out, config=config())
    external = tmp_path / "external.h5"
    with h5py.File(external, "w") as file:
        file.create_dataset("outside", data=np.zeros((3, 1, 6)))
    product = out / "native_sbas.h5"
    with h5py.File(product, "r+") as file:
        del file["timeseries"]
        file["timeseries"] = h5py.ExternalLink(str(external), "outside")
    receipt = out / "run.json"
    report = json.loads(receipt.read_text(encoding="utf-8"))
    report["product"]["sha256"] = hashlib.sha256(product.read_bytes()).hexdigest()
    report["product"]["bytes"] = product.stat().st_size
    receipt.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(NativeSBASWorkflowError, match="OUTPUT_VERIFICATION_FAILED"):
        read_native_sbas_pixel(out, 0, 1)


def test_condition_boundary_is_rejected_before_any_processing():
    with pytest.raises(NativeSBASWorkflowError, match="CONDITION_POLICY_INVALID"):
        config(max_condition=1)


def test_workflow_adapts_tile_rows_to_reader_limit(tmp_path, monkeypatch):
    from functools import partial
    from insar_monitor.processing import native_sbas_workflow as workflow
    from insar_monitor.processing.native_sbas_io import StackReader
    source = input_stack(tmp_path, height=3)
    monkeypatch.setattr(workflow, "StackReader", partial(StackReader, max_tile_values=20))
    events = []
    run_native_sbas(source, tmp_path / "bounded", config=config(), progress=events.append)
    assert [item["completed_rows"] for item in events if item["stage"] == "INVERTING"] == [1, 2, 3]


@pytest.mark.parametrize("kind", ["reference", "global_network", "uncertainty", "tile", "output"])
def test_preflight_errors_do_not_create_a_product(tmp_path, kind):
    source = input_stack(tmp_path)
    cfg = config()
    expected = {"reference": "REFERENCE_INVALID", "global_network": "GLOBAL_NETWORK_DISCONNECTED",
                "uncertainty": "UNCERTAINTY_POLICY_MISMATCH", "tile": "TILE_MEMORY_LIMIT",
                "output": "OUTPUT_SIZE_LIMIT"}[kind]
    if kind in ("reference", "global_network"):
        with h5py.File(source, "r+") as file:
            if kind == "reference":
                file["valid"][0, 0, 0] = False
            else:
                file["keep"][:] = [True, False, False]
    if kind == "uncertainty":
        cfg = replace(cfg, uncertainty_mode="none")
    if kind == "tile":
        cfg = replace(cfg, max_tile_bytes=1)
    if kind == "output":
        cfg = replace(cfg, max_output_bytes=1)
    with pytest.raises(NativeSBASWorkflowError, match=expected):
        run_native_sbas(source, tmp_path / "no product", config=cfg)
    assert not (tmp_path / "no product").exists()


def test_cancellation_retains_only_incomplete_evidence(tmp_path):
    source = input_stack(tmp_path, height=2)
    flag = {"cancel": False}

    def progress(event):
        if event["stage"] == "INVERTING":
            flag["cancel"] = True

    out = tmp_path / "cancelled"
    with pytest.raises(NativeSBASWorkflowError, match="CANCELLED"):
        run_native_sbas(source, out, config=config(tile_rows=1), progress=progress, cancel=lambda: flag["cancel"])
    assert not (out / "run.json").exists()
    assert json.loads((out / "incomplete.json").read_text(encoding="utf-8"))["state"] == "CANCELLED"
    assert (out / "native_sbas.partial.h5").exists()


def test_existing_output_cannot_be_reused_or_overwritten(tmp_path):
    source = input_stack(tmp_path)
    output = tmp_path / "existing"
    output.mkdir()
    retained = output / "keep.txt"
    retained.write_text("retained")
    with pytest.raises(NativeSBASWorkflowError, match="OUTPUT_NOT_NEW"):
        run_native_sbas(source, output, config=config())
    assert retained.read_text(encoding="utf-8") == "retained"


def test_source_change_during_run_never_publishes_completed_receipt(tmp_path):
    source = input_stack(tmp_path)

    def progress(event):
        if event["stage"] == "VERIFYING_OUTPUT":
            with source.open("ab") as file:
                file.write(b"external-change")

    out = tmp_path / "changed"
    with pytest.raises(NativeSBASWorkflowError, match="INPUT_CHANGED"):
        run_native_sbas(source, out, config=config(), progress=progress)
    assert not (out / "run.json").exists()


def test_product_tampering_is_detected(tmp_path):
    source = input_stack(tmp_path)
    out = tmp_path / "result"
    run_native_sbas(source, out, config=config())
    with h5py.File(out / "native_sbas.h5", "r+") as file:
        file["velocity"][0, 1] = 99
    with pytest.raises(NativeSBASWorkflowError, match="OUTPUT_VERIFICATION_FAILED"):
        read_native_sbas_pixel(out, 0, 1)


@pytest.mark.parametrize("text", [
    '{"reference_pixel":[0,0],"reference_epoch":0,"uncertainty_mode":"none","magic_correction":true}',
    '{"reference_pixel":[0,0],"reference_pixel":[1,1],"reference_epoch":0,"uncertainty_mode":"none"}',
    '[]',
])
def test_configuration_is_strict(tmp_path, text):
    path = tmp_path / "config.json"
    path.write_text(text)
    with pytest.raises(NativeSBASWorkflowError, match="CONFIG_INVALID"):
        load_native_sbas_config(path)


def test_time_axis_does_not_invent_instants_or_use_calendar_fractional_years():
    day_axis = epoch_times_years(("2019-12-31", "2020-01-01", "2021-01-01"), "UTC_DATE")
    np.testing.assert_allclose(day_axis, np.array([0, 1, 367]) / 365.25)
    exact_axis = epoch_times_years(("2020-01-01T00:00:00Z", "2020-01-01T12:00:00Z"), "UTC_INSTANT")
    assert exact_axis[1] == pytest.approx(.5 / 365.25)
