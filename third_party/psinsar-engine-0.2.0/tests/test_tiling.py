"""Independent gauge, topology, resource and real orchestration checks."""
from dataclasses import replace
import json

import numpy as np
import pytest

import psinsar.pipeline as pipeline
from psinsar.io import Result, read_result, write_result
from psinsar.model import InputError, ProcessingCancelled, Stack, wrap_phase
from psinsar.pipeline import PipelineConfig
from psinsar.selection import SelectionConfig
from psinsar.tiling import TileConfig, _inside, _plan_tiles, merge_tile_results, run_tiled


def _physical(ids, t=12):
    ids = np.asarray(ids, dtype=np.int64)
    years = np.arange(t) / 12
    velocity = 2.7 + ids * .11
    displacement = velocity[:, None] * years + (ids % 5)[:, None] * .12 * np.sin(2 * np.pi * years)
    height = .7 * np.sin(ids * .31)
    g = .045 * np.sin(np.arange(t) * 1.7)
    return years, velocity, displacement, height, np.broadcast_to(g, (len(ids), t)).copy()


def _tile(ids, *, shift=0., velocity_shift=0., height_shift=0., labels=None, quality=.9):
    ids = np.asarray(ids, dtype=np.int64)
    years, v, d, h, g = _physical(ids)
    gauge = shift * np.sin(np.arange(len(years)) * .8)
    gauge[0] = 0
    d = d + gauge
    h = h + height_shift
    labels = np.zeros(len(ids), dtype=np.int64) if labels is None else np.asarray(labels, dtype=np.int64)
    references = np.array([ids[np.flatnonzero(labels == label)[0]] for label in labels], dtype=np.int64)
    v = v + velocity_shift
    for label in np.unique(labels):
        members = labels == label
        reference = int(np.flatnonzero(members)[0])
        d[members] -= d[reference].copy()
        v[members] -= v[reference]
        h[members] -= h[reference]
    factor = .056 * 1000 / (4 * np.pi)
    arrays = dict(point_ids=ids, dates=np.datetime64("2024-01-01") + np.arange(len(years)) * np.timedelta64(30, "D"),
        xy_m=np.column_stack([ids.astype(float) * 5, np.zeros(len(ids))]),
        component_labels=labels, reference_point_ids=references, displacement_mm=d,
        velocity_mm_year=v, dem_error_m=h, topo_phase_per_m=g,
        unwrapped_phase_rad=d / factor + g * h[:, None], fit_ok=np.ones(len(ids), bool),
        velocity_std_mm_year=np.full(len(ids), .2), dem_error_std_m=np.full(len(ids), .3),
        residual_rms_rad=np.full(len(ids), .01), temporal_coherence=np.full(len(ids), quality),
        selection_coherence=np.full(len(ids), .91), selection_p_values=np.full(len(ids), .01),
        amplitude_dispersion=np.full(len(ids), .1), aps_phase_rad=np.zeros_like(d),
        orbital_ramp_phase_rad=np.zeros_like(d), selection_dem_error_m=h.copy(),
        valid_observations=np.full(len(ids), len(years) - 1, dtype=np.int64),
        fit_condition_number=np.full(len(ids), 2.0))
    return Result(arrays, {"reference_epoch": 0, "reference_date": "2024-01-01",
                           "wavelength_m": .056, "year_days": 365.25,
                           "phase_convention": "secondary_minus_reference", "los_positive": "towards_satellite",
                           "displacement_units": "mm", "velocity_units": "mm/year", "coordinates_units": "m",
                           "reference_point_ids": {str(label): str(int(references[np.flatnonzero(labels == label)[0]]))
                                                   for label in np.unique(labels)},
                           "processing_status": "COMPLETED", "scientific_status": "NOT_INDEPENDENTLY_VALIDATED"})


def _assert_physical(result, atol=1e-9):
    _, v, d, h, _ = _physical(result.point_ids)
    _, rv, rd, rh, _ = _physical(result.arrays["reference_point_ids"])
    np.testing.assert_allclose(result.velocity_mm_year, v - rv, atol=atol)
    np.testing.assert_allclose(result.displacement_mm, d - rd, atol=atol)
    np.testing.assert_allclose(result.arrays["dem_error_m"], h - rh, atol=atol)


@pytest.fixture(autouse=True)
def _fixed_build(monkeypatch):
    # Source files in unrelated modules may be edited concurrently during
    # development. Each individual job here models one immutable build.
    monkeypatch.setattr(pipeline, "_engine_digest", lambda: "d" * 64)


def test_independently_shifted_overlapping_tiles_recover_one_datum_and_keep_one_uncertainty():
    a = _tile(range(10), shift=7, velocity_shift=9, height_shift=4)
    b = _tile(range(4, 14), shift=-3, velocity_shift=-6, height_shift=-5, quality=.97)
    result = merge_tile_results([a, b], tile_config=TileConfig(min_shared_points=4), reference_point_id=0)
    _assert_physical(result)
    assert len(result.point_ids) == 14
    assert set(result.arrays["component_labels"]) == {0}
    assert np.all(result.arrays["reference_point_ids"] == 0)
    assert result.metadata["tiling"]["accepted_overlap_count"] == 1
    assert result.metadata["tiling"]["duplicate_observation_count"] == 6
    assert np.all(result.arrays["source_tile_index"][4:] == 1)
    assert np.all(result.arrays["velocity_std_mm_year"] != result.arrays["velocity_std_mm_year"])
    np.testing.assert_allclose(result.arrays["source_velocity_std_mm_year"], .2)
    assert "selection_p_values" not in result.arrays
    assert "source_selection_p_values" in result.arrays
    assert result.metadata["tiling"]["overlap_is_independent_physical_validation"] is False


def test_hdf5_sliced_sources_match_in_memory_merge(tmp_path):
    values = [_tile(range(8), shift=4, height_shift=1), _tile(range(4, 12), shift=-2, height_shift=-3)]
    paths = []
    for i, value in enumerate(values):
        # Serialized complete products have an actual zero-valued internal
        # reference point. Their different physical reference points still
        # create independent nonzero gauges across the overlapping tiles.
        for key in ("displacement_mm", "velocity_mm_year", "dem_error_m", "unwrapped_phase_rad"):
            value.arrays[key] -= value.arrays[key][0].copy()
        path = tmp_path / f"Тайл {i}.h5"
        write_result(path, value)
        paths.append(path)
    tc = TileConfig(min_shared_points=3)
    memory = merge_tile_results(values, tile_config=tc)
    file_result = merge_tile_results(paths, tile_config=tc)
    for key in memory.arrays:
        np.testing.assert_equal(file_result.arrays[key], memory.arrays[key])


def _add_consensus_support(value, marker):
    n, t = value.displacement_mm.shape
    pairs = np.array([[0, 1], [1, 2], [0, 2], [2, 3], [1, 3]], dtype=np.int64)
    value.arrays.update(temporal_link_pairs=pairs,
        temporal_consensus_attempted=np.ones(n, dtype=bool),
        temporal_consensus_certificate_valid=np.ones(n, dtype=np.int8),
        temporal_consensus_rejected_link_mask=np.full((n, len(pairs)), marker, dtype=np.int8),
        temporal_consensus_dual_margin=np.full(n, .5),
        temporal_consensus_reason=np.full(n, 1, dtype=np.uint8),
        temporal_support_count=np.full((n, t), 3, dtype=np.int32),
        spatial_support_count=np.full((n, t), 4, dtype=np.int32),
        temporal_cycle_residual_rms_rad=np.full(n, 2 * np.pi),
        unresolved_reason=np.zeros((n, t), dtype=np.uint8))
    value.metadata["unwrapping"] = {
        "algorithm": "analytic_temporal_diagnostic_fixture", "temporal_cycle_policy": "l1_consensus",
        "support_units": {"temporal_consensus_rejected_link_mask": "points x configured links",
                          "temporal_support_count": "accepted incident temporal arcs"},
        "temporal_consensus_reason_codes": {"1": "certified_optimization_only"},
        "unresolved_reason_codes": {"0": "resolved"}}


def test_consensus_link_diagnostics_keep_source_scope_and_non_date_axis(tmp_path):
    a, b = _tile(range(8)), _tile(range(4, 12), quality=.97)
    _add_consensus_support(a, 0)
    _add_consensus_support(b, 1)
    result = merge_tile_results([a, b], tile_config=TileConfig(min_shared_points=3))
    mask = result.arrays["source_temporal_consensus_rejected_link_mask"]
    assert mask.shape == (12, 5)
    assert len(result.arrays["dates"]) == 12  # K differs from T deliberately.
    np.testing.assert_array_equal(mask[:4], 0)
    np.testing.assert_array_equal(mask[4:], 1)
    np.testing.assert_array_equal(result.arrays["source_temporal_link_pairs"], a.arrays["temporal_link_pairs"])
    assert result.arrays["source_temporal_support_count"].shape == (12, 12)
    assert "temporal_consensus_attempted" not in result.arrays
    assert "temporal_consensus_dual_margin" not in result.arrays
    assert result.metadata["tiling"]["source_local_diagnostic_metadata"][0]["temporal_consensus_reason_codes"] == {"1": "certified_optimization_only"}
    assert "not acquisition dates" in result.metadata["tiling"]["source_temporal_link_axis"]
    path = tmp_path / "consensus_mosaic.h5"
    write_result(path, result)
    reopened = read_result(path)
    np.testing.assert_array_equal(reopened.arrays["source_temporal_consensus_rejected_link_mask"], mask)
    np.testing.assert_array_equal(reopened.arrays["source_temporal_link_pairs"], a.arrays["temporal_link_pairs"])


def test_consensus_link_axis_mismatch_cannot_be_silently_merged():
    a, b = _tile(range(8)), _tile(range(4, 12))
    _add_consensus_support(a, 0)
    _add_consensus_support(b, 0)
    b.arrays["temporal_link_pairs"] = b.arrays["temporal_link_pairs"][::-1]
    with pytest.raises(InputError, match="different temporal_link_pairs"):
        merge_tile_results([a, b])
    b.arrays["temporal_link_pairs"] = a.arrays["temporal_link_pairs"]
    b.arrays["temporal_consensus_rejected_link_mask"] = np.zeros((8, 12), dtype=np.int8)
    with pytest.raises(InputError, match="points x temporal links"):
        merge_tile_results([a, b])


def test_graph_nodes_distinguish_two_disconnected_components_inside_one_tile():
    a = _tile(list(range(6)) + list(range(100, 106)), labels=[0] * 6 + [1] * 6, shift=5)
    b = _tile(range(2, 8), shift=-4, height_shift=3)
    c = _tile(range(102, 108), shift=2, height_shift=-2)
    tc = TileConfig(min_shared_points=3)
    result = merge_tile_results([a, b, c], tile_config=tc, reference_point_id=0)
    _assert_physical(result)
    assert result.metadata["tiling"]["alignment_node_count"] == 4
    assert result.metadata["tiling"]["graph_component_count"] == 2
    assert len(np.unique(result.arrays["reference_point_ids"])) == 2
    assert np.all(result.arrays["component_labels"][result.point_ids < 100] == 0)
    assert np.all(result.arrays["component_labels"][result.point_ids >= 100] == 1)
    with pytest.raises(InputError, match="disconnected datums"):
        merge_tile_results([a, b, c], tile_config=replace(tc, disconnected_policy="error"))


def test_insufficient_shared_points_remain_separate_and_duplicate_does_not_link_datums():
    result = merge_tile_results([_tile(range(6), shift=3), _tile(range(4, 10), shift=-1)],
                                tile_config=TileConfig(min_shared_points=3), reference_point_id=0)
    _assert_physical(result)
    assert result.metadata["tiling"]["accepted_overlap_count"] == 0
    assert result.metadata["tiling"]["rejected_overlaps"][0]["reason"] == "insufficient_shared_points"
    assert len(np.unique(result.arrays["component_labels"])) == 2
    for label in np.unique(result.arrays["component_labels"]):
        mask = result.arrays["component_labels"] == label
        assert result.arrays["reference_point_ids"][mask][0] in result.point_ids[mask]


def test_consistent_closed_overlap_loop_passes_and_inconsistent_loop_fails():
    a = _tile([0, 1, 2, 6, 7, 8], shift=4, velocity_shift=7, height_shift=2)
    b = _tile([0, 1, 2, 3, 4, 5], shift=-2, velocity_shift=-1, height_shift=5)
    c = _tile([3, 4, 5, 6, 7, 8], shift=9, velocity_shift=3, height_shift=-3)
    tc = TileConfig(min_shared_points=3, max_loop_residual_mm=.01,
                    max_loop_velocity_residual_mm_year=.01, max_loop_phase_residual_rad=.01)
    result = merge_tile_results([a, b, c], tile_config=tc)
    _assert_physical(result)
    assert result.metadata["tiling"]["accepted_overlap_count"] == 3
    assert result.metadata["tiling"]["max_loop_displacement_residual_mm"] < 1e-10
    # Each edge still has a perfectly constant shift on its own shared IDs,
    # but the three shifts cannot coexist around the closed loop.
    years = _physical(c.point_ids)[0]
    c.arrays["displacement_mm"][3:] += 10 * years
    c.arrays["velocity_mm_year"][3:] += 10
    c.arrays["unwrapped_phase_rad"][3:] += 10 * years / (.056 * 1000 / (4 * np.pi))
    with pytest.raises(InputError, match="Inconsistent overlap loop"):
        merge_tile_results([a, b, c], tile_config=tc)


def test_overlap_scatter_rejects_nonconstant_spatial_offsets():
    a, b = _tile(range(10)), _tile(range(4, 14))
    b.arrays["displacement_mm"][:6, 3] += np.arange(6) * 5
    result = merge_tile_results([a, b], tile_config=TileConfig(min_shared_points=4))
    assert result.metadata["tiling"]["accepted_overlap_count"] == 0
    assert result.metadata["tiling"]["rejected_overlaps"][0]["reason"] == "inconsistent_shared_points"


def test_missing_common_epoch_support_is_never_filled_with_zero_offset():
    a, b = _tile(range(8)), _tile(range(4, 12))
    b.arrays["displacement_mm"][:4, 5] = np.nan
    result = merge_tile_results([a, b], tile_config=TileConfig(min_shared_points=3))
    assert result.metadata["tiling"]["accepted_overlap_count"] == 0
    assert result.metadata["tiling"]["rejected_overlaps"][0]["reason"] == "insufficient_common_epoch_support"


def test_requested_reference_missing_or_incomplete_fails():
    a = _tile(range(8))
    with pytest.raises(InputError, match="not selected"):
        merge_tile_results([a], reference_point_id=999)
    a.arrays["displacement_mm"][0, 3] = np.nan
    with pytest.raises(InputError, match="no complete valid time series"):
        merge_tile_results([a], reference_point_id=0)


def test_same_point_geometry_and_metadata_must_match():
    a, b = _tile(range(8)), _tile(range(4, 12))
    b.arrays["xy_m"][0, 1] = 1
    with pytest.raises(InputError, match="different coordinates"):
        merge_tile_results([a, b])
    b.arrays["xy_m"][0, 1] = 0
    b.arrays["topo_phase_per_m"][0, 4] += .1
    with pytest.raises(InputError, match="different topographic sensitivity"):
        merge_tile_results([a, b])
    b.metadata["phase_convention"] = "reference_minus_secondary"
    with pytest.raises(InputError, match="phase_convention must explicitly equal"):
        merge_tile_results([a, b])


@pytest.mark.parametrize("field,value", [
    ("displacement_units", "m"), ("velocity_units", "m/year"),
    ("los_positive", "away_from_satellite"),
    ("phase_convention", "reference_minus_secondary"),
    ("year_days", 360), ("coordinates_units", "degrees"),
    ("reference_date", "2024-01-02"),
])
def test_merge_rejects_noncanonical_result_and_streamed_hdf5_contracts(tmp_path, field, value):
    import h5py

    base = _tile(range(8))
    for key in ("displacement_mm", "velocity_mm_year", "dem_error_m", "unwrapped_phase_rad"):
        base.arrays[key] -= base.arrays[key][0].copy()
    changed = _tile(range(8))
    changed.metadata[field] = value
    with pytest.raises(InputError):
        merge_tile_results([changed])

    path = tmp_path / f"{field.replace('/', '_')}.h5"
    write_result(path, base)
    with h5py.File(path, "r+") as handle:
        manifest = json.loads(handle.attrs["manifest_json"])
        manifest[field] = value
        handle.attrs["manifest_json"] = json.dumps(manifest)
    with pytest.raises(InputError):
        merge_tile_results([path])
    with pytest.raises(InputError):
        read_result(path)


def test_merge_rejects_partial_parent_provenance_and_reference_metadata_mismatch():
    a, b = _tile(range(8)), _tile(range(4, 12))
    a.metadata["input_provenance"] = {"tiled_parent_input_sha256": "a" * 64}
    with pytest.raises(InputError, match="provenance is incomplete"):
        merge_tile_results([a, b])
    b.metadata["input_provenance"] = {"tiled_parent_input_sha256": "a" * 64}
    b.metadata["reference_point_ids"] = {"0": "999"}
    with pytest.raises(InputError, match="reference metadata disagrees"):
        merge_tile_results([b])


def test_merge_rejects_mixed_wavelengths_even_when_each_is_valid():
    a, b = _tile(range(8)), _tile(range(4, 12))
    b.metadata["wavelength_m"] = .028
    with pytest.raises(InputError, match="wavelength"):
        merge_tile_results([a, b])


def test_id_collisions_are_checked_even_with_disjoint_bounding_boxes():
    a, b = _tile(range(8)), _tile(range(4, 12))
    b.arrays["xy_m"] += [10000, 10000]
    with pytest.raises(InputError, match="different coordinates"):
        merge_tile_results([a, b])


def test_tile_parent_provenance_and_signed_reference_id_domain_are_checked():
    a, b = _tile(range(8)), _tile(range(4, 12))
    a.metadata["input_provenance"] = {"tiled_parent_input_sha256": "a" * 64}
    b.metadata["input_provenance"] = {"tiled_parent_input_sha256": "b" * 64}
    with pytest.raises(InputError, match="different parent input stacks"):
        merge_tile_results([a, b])
    a.arrays["reference_point_ids"] = np.full(8, 2 ** 63, dtype=np.uint64)
    with pytest.raises(InputError, match="reference_point_ids must fit signed 64-bit"):
        merge_tile_results([a])


def test_robust_offset_is_not_pulled_to_a_single_low_quality_duplicate():
    a = _tile(range(10), shift=4)
    b = _tile(range(4, 14), shift=-2, quality=.8)
    b.arrays["displacement_mm"][1, 4] += .5
    b.arrays["velocity_mm_year"][1] += .1
    result = merge_tile_results([a, b], tile_config=TileConfig(min_shared_points=4))
    _assert_physical(result)
    assert result.metadata["tiling"]["accepted_overlap_count"] == 1


def test_int64_ids_stay_exact_in_metadata_and_arrays():
    a = _tile(range(8))
    shift = 2 ** 53 + 123
    a.arrays["point_ids"] += shift
    a.arrays["reference_point_ids"] += shift
    a.metadata["reference_point_ids"] = {"0": str(shift)}
    result = merge_tile_results([a], reference_point_id=shift)
    assert result.metadata["reference_point_ids"] == {"0": str(shift)}
    assert result.point_ids.dtype == np.int64
    assert result.point_ids[0] == shift


def test_merged_reference_requires_representable_dem_geometry():
    a = _tile(range(8), height_shift=2)
    a.arrays["dem_phase_rad"] = a.arrays["topo_phase_per_m"] * a.arrays["dem_error_m"][:, None]
    a.arrays["dem_phase_rad"][1] += .2 * np.sin(np.arange(12) * .3)
    with pytest.raises(InputError, match="Merged DEM reference geometry"):
        merge_tile_results([a], reference_point_id=0, max_geometry_model_error_rad=.001)


def _case():
    yy, xx = np.mgrid[:6, :7]
    xy = np.column_stack([xx.ravel(), yy.ravel()]) * 40.0
    velocity = xx.ravel() * 5.0 + yy.ravel() * 4.0
    height = np.random.default_rng(7).uniform(-8, 8, len(xy))
    dates = np.datetime64("2024-01-01") + np.arange(31) * np.timedelta64(12, "D")
    years = (dates - dates[0]).astype(float) / 365.25
    g = .06 * np.sin(np.arange(31) * 2.3) + .02 * np.cos(np.arange(31) * .79)
    g -= g[0]
    g = np.broadcast_to(g, (len(xy), len(years)))
    factor = .056 * 1000 / (4 * np.pi)
    phase = velocity[:, None] * years / factor + height[:, None] * g
    stack = Stack(phase_rad=wrap_phase(phase), xy_m=xy, dates=dates,
        topo_phase_per_m=g, wavelength_m=.056, reference_epoch=0,
        phase_convention="secondary_minus_reference", amplitude=np.ones_like(phase),
        point_ids=np.arange(len(xy)) + 1000, metadata={"kind": "analytic_tiling_test"})
    cfg = PipelineConfig(selection=SelectionConfig(null_samples=256, fdr=.1, dem_error_max_m=20,
        dem_grid_step_m=1, neighbors=8, spatial_radius_m=90, spatial_sigma_m=60,
        max_iterations=3, coherence_min=.75), network_neighbors=4, max_edge_length_m=57,
        reference_point_id=1000)
    tc = TileConfig(tile_size_m=160, halo_m=80, max_tile_points=42, min_shared_points=4,
                    max_overlap_residual_mm=.001, max_overlap_velocity_residual_mm_year=.001)
    return stack, cfg, tc, velocity, height


def _assert_pipeline_truth(result, case):
    stack, _, _, velocity, height = case
    selected = result.arrays["input_indices"]
    ref = result.arrays["reference_point_ids"] - 1000
    assert len(selected) >= 30
    np.testing.assert_array_equal(result.point_ids, stack.point_ids[selected])
    np.testing.assert_allclose(result.velocity_mm_year, velocity[selected] - velocity[ref], atol=1e-8)
    np.testing.assert_allclose(result.displacement_mm, (velocity[selected] - velocity[ref])[:, None] * stack.years, atol=1e-8)
    np.testing.assert_allclose(result.arrays["dem_error_m"], height[selected] - height[ref], atol=1e-8)
    assert result.metadata["scientific_status"] == "NOT_INDEPENDENTLY_VALIDATED"


def test_real_per_tile_pipeline_known_truth_and_atomic_exports(tmp_path):
    case = _case()
    stack, cfg, tc, *_ = case
    result = run_tiled(stack, cfg, tc, output_dir=tmp_path / "Мозаїка")
    _assert_pipeline_truth(result, case)
    assert result.metadata["tiling"]["tile_count"] == 4
    assert result.metadata["tiling"]["accepted_overlap_count"] >= 3
    assert result.metadata["tiling"]["output_component_count"] == 1
    _assert_pipeline_truth(read_result(result.artifacts["result_h5"]), case)
    state = json.loads((tmp_path / "Мозаїка" / "tiled_run_state.json").read_text())
    assert state["status"] == "COMPLETED"
    assert len(state["tiles"]) == 4
    assert set(state["artifacts"]) == {"result_h5", "csv", "quality_json"}


def test_cancel_after_tile_resume_reuses_valid_child_and_completed_resume(tmp_path):
    case = _case()
    stack, cfg, tc, *_ = case
    stopped = False
    def progress(stage, fraction):
        nonlocal stopped
        if stage == "tile_completed":
            stopped = True
    with pytest.raises(ProcessingCancelled):
        run_tiled(stack, cfg, tc, output_dir=tmp_path, progress=progress, cancel=lambda: stopped)
    before = json.loads((tmp_path / "tiled_run_state.json").read_text())
    assert before["status"] == "CANCELLED" and len(before["tiles"]) == 1
    assert not (tmp_path / "result.h5").exists()
    events = []
    result = run_tiled(stack, cfg, tc, output_dir=tmp_path, resume=True,
                       progress=lambda stage, fraction: events.append(stage))
    _assert_pipeline_truth(result, case)
    assert "tile_00000/resumed_completed" in events
    after = json.loads((tmp_path / "tiled_run_state.json").read_text())
    assert before["tiles"]["0"] == after["tiles"]["0"]
    events.clear()
    restored = run_tiled(stack, cfg, tc, output_dir=tmp_path, resume=True,
                         progress=lambda stage, fraction: events.append(stage))
    _assert_pipeline_truth(restored, case)
    assert events == ["resumed_completed"]


def test_engine_change_between_parent_and_child_is_not_mislabelled_as_one_build(tmp_path, monkeypatch):
    stack, cfg, tc, *_ = _case()
    calls = 0
    def changed_build():
        nonlocal calls
        calls += 1
        return ("a" if calls == 1 else "b") * 64
    monkeypatch.setattr(pipeline, "_engine_digest", changed_build)
    with pytest.raises(InputError, match="mixed-build tiles cannot be merged"):
        run_tiled(stack, cfg, tc, output_dir=tmp_path)
    state = json.loads((tmp_path / "tiled_run_state.json").read_text())
    assert state["status"] == "FAILED"
    assert not (tmp_path / "result.h5").exists()


def test_resume_detects_final_and_child_tampering_and_changed_config(tmp_path):
    stack, cfg, tc, *_ = _case()
    output = tmp_path / "run"
    run_tiled(stack, cfg, tc, output_dir=output)
    with pytest.raises(InputError, match="configuration"):
        run_tiled(stack, cfg, replace(tc, halo_m=81), output_dir=output, resume=True)
    with (output / "points.csv").open("a") as handle:
        handle.write("tampered\n")
    with pytest.raises(InputError, match="missing or modified"):
        run_tiled(stack, cfg, tc, output_dir=output, resume=True)
    assert json.loads((output / "tiled_run_state.json").read_text())["status"] == "INVALIDATED"
    other = tmp_path / "child"
    run_tiled(stack, cfg, tc, output_dir=other)
    (other / "tiles" / "tile_00000" / "run_state.json").write_text("{}")
    with pytest.raises(InputError, match="Tile 0 state is missing or modified"):
        run_tiled(stack, cfg, tc, output_dir=other, resume=True)


def test_adaptive_tiles_cover_every_core_once_and_never_exceed_resource_limit():
    stack, cfg, _, *_ = _case()
    tc = TileConfig(tile_size_m=1000, halo_m=0, max_tile_points=12)
    plan = _plan_tiles(stack, cfg, tc, None)
    membership = np.stack([_inside(stack.xy_m, tile.core_bbox_m) for tile in plan])
    np.testing.assert_array_equal(np.sum(membership, axis=0), 1)
    assert max(tile.input_point_count for tile in plan) <= 12
    assert plan == _plan_tiles(stack, cfg, tc, None)
    with pytest.raises(InputError, match="halo exceeds"):
        _plan_tiles(stack, cfg, replace(tc, halo_m=1000), None)
    with pytest.raises(InputError, match="max_tiles"):
        _plan_tiles(stack, cfg, replace(tc, max_tiles=1), None)


def test_small_output_budget_is_checked_before_large_mosaic_allocation():
    values = [_tile(range(3000))]
    with pytest.raises(InputError, match="max_merge_memory_mb"):
        merge_tile_results(values, tile_config=TileConfig(max_merge_memory_mb=1))


def test_in_memory_run_removes_temporary_artifacts_and_missing_reference_fails():
    case = _case()
    stack, cfg, tc, *_ = case
    result = run_tiled(stack, cfg, replace(tc, tile_size_m=1000))
    _assert_pipeline_truth(result, case)
    assert result.artifacts == {}
    assert result.metadata["tiling"]["intermediate_files_retained"] is False
    with pytest.raises(InputError, match="absent from the input"):
        run_tiled(stack, replace(cfg, reference_point_id=999999), tc)
    with pytest.raises(InputError, match="resume requires"):
        run_tiled(stack, cfg, tc, resume=True)
    with pytest.raises(InputError, match="resume must be boolean"):
        run_tiled(stack, cfg, tc, resume="false")


@pytest.mark.parametrize("value", [
    {"tile_size_m": 0}, {"halo_m": -1}, {"max_tile_points": True},
    {"min_shared_points": 2}, {"max_loop_residual_mm": float("nan")},
    {"disconnected_policy": "geographic"}, {"unknown": 1},
])
def test_invalid_tile_configuration(value):
    with pytest.raises(InputError):
        TileConfig.from_dict(value)
