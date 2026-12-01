"""Independent end-to-end recovery and durable-job integrity checks."""
from dataclasses import replace
import json

import numpy as np
import pytest

import psinsar.pipeline as pipeline
from psinsar.estimation import EstimationConfig
from psinsar.io import read_result, read_stack, write_stack
from psinsar.model import InputError, ProcessingCancelled, Stack, wrap_phase
from psinsar.pipeline import PipelineConfig, run
from psinsar.selection import SelectionConfig


def analytic_case(*, islands=False, proportional=False, reference_epoch=0):
    yy, xx = np.mgrid[:6, :7]
    xy = np.column_stack([xx.ravel(), yy.ravel()]) * 40.0
    velocity = xx.ravel() * 5.0 + yy.ravel() * 4.0
    height = np.random.default_rng(7).uniform(-8, 8, len(xy))
    if islands:
        xy = np.concatenate([xy, xy + [20000, 10000]])
        velocity = np.r_[velocity, velocity + 80]
        height = np.r_[height, height + 20]
    dates = np.datetime64("2024-01-01") + np.arange(31) * np.timedelta64(12, "D")
    years = (dates - dates[reference_epoch]).astype(float) / 365.25
    g = .06 * np.sin(np.arange(31) * 2.3) + .02 * np.cos(np.arange(31) * .79)
    g -= g[reference_epoch]
    scales = np.linspace(.95, 1.05, len(xy)) if proportional else np.ones(len(xy))
    sensitivity = scales[:, None] * g
    factor = .056 * 1000 / (4 * np.pi)
    phase = velocity[:, None] * years / factor + height[:, None] * sensitivity
    stack = Stack(
        phase_rad=wrap_phase(phase), xy_m=xy, dates=dates,
        topo_phase_per_m=sensitivity, wavelength_m=.056,
        reference_epoch=reference_epoch, phase_convention="secondary_minus_reference",
        amplitude=np.ones_like(phase), point_ids=np.arange(len(xy)) + 1000,
        lonlat_deg=np.column_stack([12.0 + xy[:, 0] / 100000, 42.0 + xy[:, 1] / 100000]),
        metadata={"kind": "analytic_test", "xy_crs": "synthetic_metric_plane"},
    )
    config = PipelineConfig(
        selection=SelectionConfig(
            null_samples=256, fdr=.1, dem_error_max_m=20, dem_grid_step_m=1,
            neighbors=8, spatial_radius_m=90, spatial_sigma_m=60,
            max_iterations=3, coherence_min=.75,
        ),
        network_neighbors=4, max_edge_length_m=57, reference_point_id=1000,
    )
    return stack, config, velocity, height, scales


@pytest.fixture(autouse=True)
def pinned_source_during_test(monkeypatch):
    # Other agents may legitimately edit separate module files while this test
    # suite runs. Model a fixed build here, and explicitly test upgrade rejection
    # below. This never changes numerical code or substitutes a stage result.
    monkeypatch.setattr(pipeline, "_engine_digest", lambda: "0" * 64)


def assert_recovery(result, case):
    stack, _, velocity, height, scales = case
    index = result.arrays["input_indices"]
    references = result.arrays["reference_point_ids"] - 1000
    assert len(index) >= 30
    assert result.arrays["fit_ok"].all()
    expected_velocity = velocity[index] - velocity[references]
    expected_height = height[index] - scales[references] / scales[index] * height[references]
    np.testing.assert_allclose(result.velocity_mm_year, expected_velocity, atol=1e-8)
    np.testing.assert_allclose(result.arrays["dem_error_m"], expected_height, atol=1e-8)
    np.testing.assert_allclose(result.displacement_mm, expected_velocity[:, None] * stack.years, atol=1e-8)
    raw_relative = stack.phase_rad[index] - stack.phase_rad[references]
    np.testing.assert_allclose(wrap_phase(result.arrays["unwrapped_phase_rad"] - raw_relative), 0, atol=1e-9)
    assert result.metadata["processing_status"] == "COMPLETED"
    assert result.metadata["scientific_status"] == "NOT_INDEPENDENTLY_VALIDATED"
    assert result.metadata["stamps_parity"] == "NOT_ESTABLISHED"


def test_complete_numerical_chain_recovers_velocity_and_height_without_double_counting():
    case = analytic_case()
    result = run(case[0], case[1])
    assert_recovery(result, case)
    # Nontrivial initial DEM corrections are removed for branch determination
    # and restored for the final joint fit. A double subtraction fails above.
    assert np.max(np.abs(result.arrays["selection_dem_error_m"])) > 3


def test_scaled_geometry_and_middle_master_keep_correct_effective_datum():
    case = analytic_case(proportional=True, reference_epoch=14)
    result = run(case[0], case[1])
    assert_recovery(result, case)
    assert result.metadata["geometry_approximation_bound_rad"] < 1e-12
    np.testing.assert_allclose(result.displacement_mm[:, 14], 0)


def test_disconnected_islands_keep_independent_references():
    case = analytic_case(islands=True)
    result = run(case[0], case[1])
    assert_recovery(result, case)
    assert len(np.unique(result.arrays["component_labels"])) == 2
    assert len(np.unique(result.arrays["reference_point_ids"])) == 2
    assert result.metadata["unwrapping"]["independent_component_datums"]
    assert result.metadata["reference_ground_stability_verified"] is False


def test_nonproportional_reference_geometry_fails_instead_of_biasing_velocity(tmp_path):
    stack, cfg, velocity, height, _ = analytic_case()
    perturbation = .02 * np.sin(np.arange(31) * .41)
    stack.topo_phase_per_m[0] += perturbation
    phase = velocity[:, None] * stack.years / stack.phase_to_mm + height[:, None] * stack.topo_phase_per_m
    stack.phase_rad = wrap_phase(phase)
    with pytest.raises(InputError, match="not sufficiently proportional"):
        run(stack, cfg, output_dir=tmp_path)
    state = json.loads((tmp_path / "run_state.json").read_text())
    assert state["status"] == "FAILED"
    assert not (tmp_path / "result.h5").exists()


def test_explicit_reference_cannot_be_silently_replaced(tmp_path):
    stack, cfg, *_ = analytic_case()
    stack.amplitude_dispersion = np.full(stack.shape[0], .1)
    stack.amplitude = None
    stack.amplitude_dispersion[0] = 1.0
    with pytest.raises(InputError, match="datum will not be silently replaced"):
        run(stack, cfg, output_dir=tmp_path)
    assert json.loads((tmp_path / "run_state.json").read_text())["status"] == "FAILED"


@pytest.mark.parametrize("extension", ["h5", "npz"])
def test_canonical_input_and_export_roundtrip(tmp_path, extension):
    case = analytic_case()
    stack, cfg, *_ = case
    path = tmp_path / "Дані з пробілами" / f"stack.{extension}"
    write_stack(path, stack)
    restored = read_stack(path)
    assert restored.fingerprint() == stack.fingerprint()
    output = tmp_path / "Результат"
    result = run(restored, cfg, output_dir=output)
    disk = read_result(output / "result.h5")
    assert_recovery(disk, case)
    np.testing.assert_array_equal(result.point_ids, disk.point_ids)
    state = json.loads((output / "run_state.json").read_text())
    assert state["status"] == "COMPLETED"
    assert set(state["artifacts"]) == {"result_h5", "csv", "geojson", "quality_json"}
    geo = json.loads((output / "points.geojson").read_text())
    assert len(geo["features"]) == len(result.point_ids)
    assert geo["metadata"]["scientific_status"] == "NOT_INDEPENDENTLY_VALIDATED"


def test_cancellation_saves_selection_and_resume_reuses_valid_checkpoint(tmp_path):
    case = analytic_case()
    cancelled = False
    def progress(stage, fraction):
        nonlocal cancelled
        if stage == "selection" and fraction == 1:
            cancelled = True
    with pytest.raises(ProcessingCancelled):
        run(case[0], case[1], output_dir=tmp_path, progress=progress, cancel=lambda: cancelled)
    state_before = json.loads((tmp_path / "run_state.json").read_text())
    assert state_before["status"] == "CANCELLED"
    assert "selection" in state_before["checkpoints"]
    assert not (tmp_path / "result.h5").exists()
    events = []
    result = run(case[0], case[1], output_dir=tmp_path, resume=True,
                 progress=lambda stage, fraction: events.append(stage))
    assert_recovery(result, case)
    assert "selection_resumed" in events
    assert "selection_iteration" not in events
    assert events[-1] == "complete"
    state_after = json.loads((tmp_path / "run_state.json").read_text())
    assert state_after["status"] == "COMPLETED"
    assert state_after["checkpoints"]["selection"] == state_before["checkpoints"]["selection"]


def test_inprocess_cancellation_uses_same_exception_type():
    stack, cfg, *_ = analytic_case()
    # Trigger specifically inside the numerical selection loop, after the
    # pipeline validation callback, to exercise the public normalization.
    with pytest.raises(ProcessingCancelled):
        calls = 0
        def cancel():
            nonlocal calls
            calls += 1
            return calls >= 3
        run(stack, cfg, cancel=cancel)


def test_completed_resume_reads_verified_outputs_without_reprocessing(tmp_path):
    case = analytic_case()
    initial = run(case[0], case[1], output_dir=tmp_path)
    events = []
    resumed = run(case[0], case[1], output_dir=tmp_path, resume=True,
                  progress=lambda stage, fraction: events.append(stage))
    np.testing.assert_array_equal(resumed.displacement_mm, initial.displacement_mm)
    assert events == ["resumed_completed"]
    assert set(resumed.artifacts) == set(initial.artifacts)


@pytest.mark.parametrize("change", ["input", "configuration", "controls", "engine"])
def test_resume_refuses_changed_job_identity(tmp_path, monkeypatch, change):
    stack, cfg, *_ = analytic_case()
    controls = np.zeros(stack.shape[0], bool)
    run(stack, cfg, output_dir=tmp_path, stable_control_mask=controls)
    if change == "input":
        stack.phase_rad[3, 4] += .01
    elif change == "configuration":
        cfg = replace(cfg, max_edge_length_m=58)
    elif change == "controls":
        controls[1] = True
    else:
        monkeypatch.setattr(pipeline, "_engine_digest", lambda: "1" * 64)
    with pytest.raises(InputError, match="changed"):
        run(stack, cfg, output_dir=tmp_path, resume=True, stable_control_mask=controls)


def test_modified_checkpoint_is_not_silently_recomputed(tmp_path):
    stack, cfg, *_ = analytic_case()
    cancelled = False
    def progress(stage, fraction):
        nonlocal cancelled
        if stage == "selection" and fraction == 1:
            cancelled = True
    with pytest.raises(ProcessingCancelled):
        run(stack, cfg, output_dir=tmp_path, progress=progress, cancel=lambda: cancelled)
    checkpoint = tmp_path / "checkpoint_selection.npz"
    checkpoint.write_bytes(checkpoint.read_bytes() + b"changed")
    with pytest.raises(InputError, match="missing or modified"):
        run(stack, cfg, output_dir=tmp_path, resume=True)
    assert json.loads((tmp_path / "run_state.json").read_text())["status"] == "FAILED"


@pytest.mark.parametrize("filename", ["result.h5", "points.csv", "quality.json", "points.geojson"])
def test_completed_resume_checks_every_artifact(tmp_path, filename):
    stack, cfg, *_ = analytic_case()
    run(stack, cfg, output_dir=tmp_path)
    target = tmp_path / filename
    target.write_bytes(target.read_bytes() + b"changed")
    events = []
    with pytest.raises(InputError, match="missing or modified"):
        run(stack, cfg, output_dir=tmp_path, resume=True,
            progress=lambda stage, fraction: events.append(stage))
    assert not events
    assert json.loads((tmp_path / "run_state.json").read_text())["status"] == "INVALIDATED"
    with pytest.raises(InputError, match="invalidated"):
        run(stack, cfg, output_dir=tmp_path, resume=True)


@pytest.mark.parametrize("resume", [False, True])
def test_orphan_result_is_not_overwritten(tmp_path, resume):
    stack, cfg, *_ = analytic_case()
    orphan = tmp_path / "result.h5"
    orphan.write_bytes(b"existing unrelated output")
    with pytest.raises(InputError, match="without a valid run_state"):
        run(stack, cfg, output_dir=tmp_path, resume=resume)
    assert orphan.read_bytes() == b"existing unrelated output"


def test_export_failure_never_emits_complete_or_marks_completed(tmp_path, monkeypatch):
    stack, cfg, *_ = analytic_case()
    original_export = pipeline.export_result
    def failing_export(*args, **kwargs):
        raise OSError("simulated disk full")
    monkeypatch.setattr(pipeline, "export_result", failing_export)
    events = []
    with pytest.raises(OSError, match="disk full"):
        run(stack, cfg, output_dir=tmp_path, progress=lambda stage, fraction: events.append(stage))
    state = json.loads((tmp_path / "run_state.json").read_text())
    assert state["status"] == "FAILED"
    assert "complete" not in events
    assert "compute_complete" in events
    monkeypatch.setattr(pipeline, "export_result", original_export)
    events.clear()
    result = run(stack, cfg, output_dir=tmp_path, resume=True,
                 progress=lambda stage, fraction: events.append(stage))
    assert "selection_resumed" in events and "unwrap_resumed" in events
    assert events[-1] == "complete"
    assert result.metadata["processing_status"] == "COMPLETED"


def test_postconstruction_invalid_mutation_cannot_bypass_input_contract():
    stack, cfg, *_ = analytic_case()
    stack.phase_rad[2, 3] = np.inf
    with pytest.raises(InputError, match="NaN for missing"):
        run(stack, cfg)


@pytest.mark.parametrize("indices", [[.1, 1.1, 2.1], [0, 1, 1], [0, 1, -1], [0, 1, 500]])
def test_subset_does_not_truncate_or_silently_remap_indexes(indices):
    stack, *_ = analytic_case()
    with pytest.raises(InputError, match="subset indices"):
        stack.subset(indices)


def test_unsigned_point_ids_cannot_wrap_when_written_as_reference_ids():
    stack, *_ = analytic_case()
    stack.point_ids = np.arange(stack.shape[0], dtype=np.uint64) + np.uint64(2 ** 63)
    with pytest.raises(InputError, match="signed 64-bit"):
        stack.validate()


def test_precomputed_dispersion_infinity_is_rejected():
    stack, *_ = analytic_case()
    stack.amplitude = None
    stack.amplitude_dispersion = np.full(stack.shape[0], .2)
    stack.amplitude_dispersion[0] = np.inf
    with pytest.raises(InputError, match="dispersion"):
        stack.validate()


def test_manifest_cannot_read_arrays_outside_its_directory(tmp_path):
    outside = tmp_path / "outside.npy"
    np.save(outside, np.zeros((3, 12)))
    folder = tmp_path / "stack"
    folder.mkdir()
    manifest = folder / "stack.json"
    manifest.write_text(json.dumps({"arrays": {"phase_rad": "../outside.npy"}}))
    with pytest.raises(InputError, match="remain within"):
        read_stack(manifest)


def test_same_output_directory_cannot_be_used_by_two_workers(tmp_path):
    stack, cfg, *_ = analytic_case()
    with pipeline._job_lock(tmp_path):
        with pytest.raises(InputError, match="Another worker"):
            run(stack, cfg, output_dir=tmp_path)


def test_reversed_phase_convention_normalizes_to_same_displacement():
    case = analytic_case()
    stack, cfg, *_ = case
    reversed_stack = Stack(
        phase_rad=-stack.phase_rad, xy_m=stack.xy_m, dates=stack.dates,
        topo_phase_per_m=-stack.topo_phase_per_m, wavelength_m=stack.wavelength_m,
        reference_epoch=stack.reference_epoch, phase_convention="reference_minus_secondary",
        amplitude=stack.amplitude, point_ids=stack.point_ids,
    )
    result = run(reversed_stack, cfg)
    assert_recovery(result, case)


def test_resume_does_not_follow_altered_artifact_paths(tmp_path):
    stack, cfg, *_ = analytic_case()
    run(stack, cfg, output_dir=tmp_path)
    state_path = tmp_path / "run_state.json"
    state = json.loads(state_path.read_text())
    state["artifacts"]["csv"]["filename"] = "../outside.csv"
    state_path.write_text(json.dumps(state))
    with pytest.raises(InputError, match="invalid file record"):
        run(stack, cfg, output_dir=tmp_path, resume=True)
    assert json.loads(state_path.read_text())["status"] == "INVALIDATED"


def test_resume_does_not_follow_altered_checkpoint_paths(tmp_path):
    stack, cfg, *_ = analytic_case()
    cancelled = False
    def progress(stage, fraction):
        nonlocal cancelled
        if stage == "selection" and fraction == 1:
            cancelled = True
    with pytest.raises(ProcessingCancelled):
        run(stack, cfg, output_dir=tmp_path, progress=progress, cancel=lambda: cancelled)
    state_path = tmp_path / "run_state.json"
    state = json.loads(state_path.read_text())
    state["checkpoints"]["selection"]["filename"] = "../outside.npz"
    state_path.write_text(json.dumps(state))
    with pytest.raises(InputError, match="invalid file record"):
        run(stack, cfg, output_dir=tmp_path, resume=True)
    assert json.loads(state_path.read_text())["status"] == "FAILED"
