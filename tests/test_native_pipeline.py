"""Actual integrated computations on explicitly synthetic inputs only."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import h5py
import numpy as np
import pytest

from insar_monitor.processing.native_pipeline import (
    NativePipelineError, _Job, _canonical_sha256, _load_ps, _safe_ps_stack, bind_validation_protocol,
    preflight_native_job, run_native_job, validate_native_job, verify_validation_protocol,
)
from insar_monitor.processing.native_sbas_io import create_native_stack
from insar_monitor.processing.native_sbas_workflow import read_native_sbas_pixel
from insar_monitor.processing.native_sbas_workflow import NativeSBASWorkflowError
from psinsar.io import read_result, write_stack
from psinsar.model import Stack
from psinsar.pipeline import PipelineConfig
from vendor_helpers.isce_synthetic import DEFAULT_TIME, make_safe


def _sbas_input(tmp_path):
    path = tmp_path / "synthetic prepared input.h5"
    pairs = np.array([[0, 1], [1, 2], [0, 2]])
    displacement = np.zeros((3, 2, 3))
    displacement[:, :, 1:] = np.array([.001, .002, .003])[:, None, None]
    create_native_stack(path, ["2024-01-01", "2024-01-13", "2024-01-25"], pairs,
        displacement, np.ones(displacement.shape, bool), time_basis="UTC_DATE",
        components=np.ones(displacement.shape, np.uint8), metadata={"test_only": True})
    return {"schema_version": "insar-native-job/1", "kind": "sbas", "input": str(path),
            "parameters": {"reference_pixel": [0, 0], "reference_epoch": 0, "uncertainty_mode": "none"}}


def test_prepared_sbas_preflight_validates_header_network_reference_and_resources(tmp_path):
    plan = preflight_native_job(_sbas_input(tmp_path))

    assert plan["ready"] is True
    inventory = plan["inventory"]
    assert inventory["mode"] == "prepared_product_validated"
    assert inventory["shape"] == [3, 2, 3]
    assert inventory["pair_count"] == inventory["retained_pair_count"] == 3
    assert inventory["network_connected"] is True
    assert inventory["reference"] == {
        "pixel_row_column": [0, 0], "epoch_index": 0, "epoch": "2024-01-01",
        "valid_for_all_retained_pairs": True,
    }
    assert inventory["reference_pixel_read_only"] is True
    assert inventory["scientific_readiness"] == "NOT_VALIDATED"
    resources = plan["resource_estimate"]
    assert resources["estimated_output_bytes"] > 0
    assert resources["tile_shape"] == [2, 3]
    assert resources["tile_buffer_estimate_bytes"] > 0
    assert resources["awaiting_worker_disk_check"] is True


@pytest.mark.parametrize(("case", "code"), [
    ("reference_outside", "REFERENCE_PIXEL_OUTSIDE"),
    ("reference_mask", "REFERENCE_INVALID"),
    ("disconnected", "GLOBAL_NETWORK_DISCONNECTED"),
    ("output_limit", "OUTPUT_SIZE_LIMIT"),
    ("solver_limit", "SOLVER_MEMORY_LIMIT"),
])
def test_prepared_sbas_preflight_blocks_invalid_support_and_resource_limits(tmp_path, case, code):
    spec = _sbas_input(tmp_path)
    if case == "reference_outside":
        spec["parameters"]["reference_pixel"] = [2, 0]
    elif case == "output_limit":
        spec["parameters"]["max_output_bytes"] = 1
    elif case == "solver_limit":
        spec["parameters"].update(solver_backend="dense", max_solver_bytes=1)
    else:
        with h5py.File(spec["input"], "r+") as handle:
            if case == "reference_mask":
                handle["valid"][1, 0, 0] = False
            else:
                handle["keep"][...] = [True, False, False]

    plan = preflight_native_job(spec)
    assert plan["ready"] is False
    assert any(issue["code"] == code for issue in plan["blocking_issues"])


def test_prepared_sbas_preflight_rejects_invalid_hdf5_header(tmp_path):
    spec = _sbas_input(tmp_path)
    Path(spec["input"]).write_bytes(b"not an HDF5 stack")

    plan = preflight_native_job(spec)

    assert plan["ready"] is False
    assert plan["blocking_issues"][0]["code"] in {"INPUT_INVALID", "INPUT_NOT_REGULAR"}

def _ps_config(reference=0, observations=8):
    return {"reference_point_id": reference, "selection": {"min_observations": observations,
        "dem_error_max_m": 0, "null_samples": 256},
        "estimation": {"estimate_dem": False, "min_observations": observations}}


def _temporal_parameters(profile):
    if profile == "default":
        return {"reference_point_id": 0}
    selection = {"min_observations": 3}
    estimation = {"estimate_dem": False, "min_observations": 4}
    if profile == "annual_no_dem":
        estimation["annual_motion"] = True
    elif profile == "annual_dem":
        estimation.update(estimate_dem=True, annual_motion=True)
    return {"reference_point_id": 0, "selection": selection, "estimation": estimation}


def _ps_input(tmp_path, suffix=".h5", *, epochs=20, parameters=None):
    y, x = np.indices((4, 4))
    xy = np.column_stack((x.ravel(), y.ravel())) * 20.
    dates = np.datetime64("2024-01-01") + np.arange(epochs) * np.timedelta64(12, "D")
    years = (dates - dates[0]).astype(float) / 365.25
    velocity = .4 * x.ravel() - .2 * y.ravel()  # mm/year, independent exact truth
    phase = velocity[:, None] * years[None, :] * (4 * np.pi / .056 / 1000)
    stack = Stack(phase, xy, dates, np.zeros_like(phase), .056, 0,
        "secondary_minus_reference", amplitude=np.full_like(phase, 100.), metadata={"test_only": True})
    path = tmp_path / ("synthetic PS" + suffix)
    if suffix == ".json":
        directory = tmp_path / "canonical PS arrays"
        directory.mkdir()
        path = directory / "stack.json"
        arrays = {"phase_rad": phase, "xy_m": xy, "dates": dates.astype("S10"),
            "topo_phase_per_m": np.zeros_like(phase), "amplitude": stack.amplitude}
        for name, array in arrays.items():
            np.save(directory / (name + ".npy"), array, allow_pickle=False)
        path.write_text(json.dumps({"schema": "psinsar.stack/1", "wavelength_m": .056,
            "reference_epoch": 0, "phase_convention": "secondary_minus_reference", "metadata": {"test_only": True},
            "arrays": {name: name + ".npy" for name in arrays}}), encoding="utf-8")
    else:
        write_stack(path, stack)
    return {"schema_version": "insar-native-job/1", "kind": "ps", "input": str(path),
            "parameters": _ps_config() if parameters is None else parameters}, velocity


def _safe_input(tmp_path, epochs=3, bursts=2, *, method="sbas"):
    # These TIFF/XML files are genuine numerical test fixtures, never provider
    # observations. A deterministic carrier matches the fixture annotation.
    lines, samples = 48, 60
    row, col = np.indices((lines, samples))
    wavelength = 299792458.0 / 5.405e9
    speed = 7078137. * 2 * np.pi / 6000
    ks = 2 * speed * np.deg2rad(.979) / wavelength
    kt = ks / (1 - ks / -2300.)
    carrier = np.pi * kt * ((row - lines // 2) * .002)**2
    acquisitions = []
    for epoch in range(epochs):
        data = np.stack([np.exp(1j * (carrier + .04*(row + b*(lines-8)) + .06*col
                            - .0003 * epoch * col)) for b in range(bursts)]).astype(np.complex64)
        path = make_safe(tmp_path / f"synthetic_{epoch}.SAFE", data=data,
                         start_time=DEFAULT_TIME + epoch * 12 * 86400)
        acquisitions.append({"safe": str(path)})
    dem = tmp_path / "synthetic ellipsoid DEM.npz"
    np.savez(dem, latitudes=np.linspace(-10., 10., 80), longitudes=np.linspace(-10., 10., 80),
             heights=np.zeros((80, 80)), height_reference="ELLIPSOIDAL_H")
    settings = {}
    for burst in range(bursts):
        if method == "sbas":
            settings[str(burst)] = {"parameters": {"reference_pixel": [12, 15], "reference_epoch": 0,
                                                   "uncertainty_mode": "none"}}
        else:
            settings[str(burst)] = {"parameters": _ps_config(24 * samples + 30, 4),
                "points": {"window": [16, 33, 18, 43], "stride": [4, 6]}}
    return {"schema_version": "insar-native-job/1", "kind": "safe_" + method,
        "acquisitions": acquisitions, "dem": str(dem), "reference_date": "20240101",
        "pair_config": {"coregistration": "geometry", "looks": [2, 2], "tile_rows": 16,
                        "unwrap": method == "sbas", "backend": "python"}, "bursts": settings}


def test_auto_precise_orbit_preflight_defers_geometry_until_worker(tmp_path):
    specification = _safe_input(tmp_path, epochs=2, bursts=1, method="sbas")
    specification["auto_fetch_precise_orbits"] = True

    preflight = preflight_native_job(specification)

    assert preflight["ready"] is True
    assert preflight["inventory"]["geometry_preflight"] == "DEFERRED_UNTIL_PRECISE_ORBIT"
    assert preflight["inventory"]["pending_precise_orbit_acquisitions"] == [
        "20240101T000000", "20240113T000000"]
    assert preflight["resource_estimate"]["awaiting_worker_preflight"] is True
    assert any(item["code"] == "PRECISE_ORBIT_PREFLIGHT_DEFERRED" for item in preflight["warnings"])


def test_auto_precise_orbit_cannot_be_bound_to_unresolved_validation_protocol(tmp_path):
    specification = _safe_input(tmp_path, epochs=2, bursts=1, method="sbas")
    specification["auto_fetch_precise_orbits"] = True
    specification["validation_protocol"] = {"schema_version": "insar-validation-protocol/2"}

    with pytest.raises(NativePipelineError) as caught:
        validate_native_job(specification)

    assert caught.value.code == "AUTO_ORBIT_PROTOCOL_CONFLICT"


def _scene_job_spec(tmp_path, kind, **network):
    tmp_path.mkdir(parents=True, exist_ok=True)
    manifest = tmp_path / "synthetic-preparation.json"
    manifest.write_text("{}", encoding="utf-8")
    dem = tmp_path / "synthetic-dem.json"
    dem.write_text("{}", encoding="utf-8")
    return {"schema_version": "insar-native-job/1", "kind": kind,
        "preparation_manifests": {"IW2": str(manifest)},
        "acquisition_paths": {"IW2": {"20240101T000000": {"safe": str(tmp_path)}}},
        "asset_root": str(tmp_path), "dem": str(dem),
        "pair_config": {"coregistration": "geometry", "unwrap": True, "backend": "python"},
        "grid": {"west": 30., "north": 50., "x_step": .001, "y_step": -.001, "height": 4, "width": 4},
        "mosaic_config": {}, "parameters": ({"reference_pixel": [0, 0], "reference_epoch": 0,
            "uncertainty_mode": "none"} if kind == "scene_sbas" else {"reference_point_id": 0}), **network}


def test_prepared_sbas_job_runs_actual_solver_and_preserves_source(tmp_path):
    spec = _sbas_input(tmp_path)
    source = Path(spec["input"])
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    events = []
    result = run_native_job(spec, tmp_path / "output space", progress=events.append)
    assert result["state"] == "COMPLETED" and result["scientific_acceptance"] is False
    assert result["products"][0]["directory"] == "sbas"
    pixel = read_native_sbas_pixel(tmp_path / "output space" / "sbas", 1, 2)
    np.testing.assert_allclose(pixel["timeseries_m"], [0, .001, .003], atol=1e-15)
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    assert any(event.get("component") == "sbas" for event in events)
    assert json.loads((tmp_path / "output space" / "job.json").read_text(encoding="utf-8"))["state"] == "COMPLETED"


@pytest.mark.parametrize("mode", ["standard", "tiled"])
def test_completed_prepared_ps_resume_ignores_artifact_inventory_order(tmp_path, mode):
    spec, _ = _ps_input(tmp_path)
    spec["ps_execution"] = {"mode": mode}
    output = tmp_path / f"completed-ps-{mode}"

    first = run_native_job(spec, output)
    assert first["state"] == "COMPLETED"
    resumed = run_native_job(spec, output, resume=True)

    assert resumed == first


def test_validation_protocol_binds_exact_normalized_candidate_before_execution(tmp_path):
    spec, _ = _ps_input(tmp_path)
    policy = {"schema_version": "insar-numerical-policy/1", "velocity_tolerance_mm_year": .5,
        "displacement_tolerance_mm": 1., "min_common_points": 4,
        "frozen_at_utc": "2024-01-01T00:00:00Z"}
    plan = {"schema_version": "insar-observation-plan/1", "plan_id": "m1-first-pass",
        "point_ids": ["0", "1", "2", "3"], "reference_point_id": "0",
        "reference_date": "2024-01-01"}

    bound = bind_validation_protocol(spec, protocol_id="campaign-m1-aoi-01", policy=policy, plan=plan)
    normalized = bound["normalized_specification"]
    protocol = verify_validation_protocol(normalized)

    assert normalized["validation_protocol"] == protocol
    assert protocol["profile"] == "PS_PRODUCT_NUMERICAL/1"
    assert protocol["schema_version"] == "insar-validation-protocol/2"
    assert protocol["plan"] == plan
    assert protocol["policy"]["frozen_at_utc"] == "2024-01-01T00:00:00.000000Z"
    assert protocol["candidate_specification_sha256"]
    assert protocol["preflight_inventory_sha256"] == _canonical_sha256(bound["preflight_summary"]["inventory"])
    assert protocol["policy_sha256"] and protocol["plan_sha256"]
    assert protocol["support_sha256"] and protocol["exclusions_sha256"]
    assert protocol["processing_scope_sha256"]
    assert validate_native_job(normalized) == normalized

    # JSON.stringify converts the integral JS number 1.0 to 1. The saved
    # protocol must retain the same semantic policy identity across that transport.
    browser_roundtrip = deepcopy(normalized)
    browser_roundtrip["validation_protocol"]["policy"]["displacement_tolerance_mm"] = 1
    assert (_canonical_sha256(browser_roundtrip["validation_protocol"]["policy"])
            != protocol["policy_sha256"])
    assert validate_native_job(browser_roundtrip) == browser_roundtrip
    assert preflight_native_job(browser_roundtrip)["ready"] is True

    changed_candidate = deepcopy(normalized)
    changed_candidate["timeout_seconds"] += 1
    with pytest.raises(NativePipelineError, match="VALIDATION_PROTOCOL_SCOPE_MISMATCH"):
        validate_native_job(changed_candidate)

    changed_protocol = deepcopy(normalized)
    changed_protocol["validation_protocol"]["plan"]["plan_id"] = "changed-after-binding"
    with pytest.raises(NativePipelineError, match="VALIDATION_PROTOCOL_HASH_MISMATCH"):
        validate_native_job(changed_protocol)

    changed_policy = deepcopy(normalized)
    changed_policy["validation_protocol"]["policy"]["velocity_tolerance_mm_year"] = 10.
    with pytest.raises(NativePipelineError, match="VALIDATION_PROTOCOL_HASH_MISMATCH"):
        validate_native_job(changed_policy)

    changed_inventory = deepcopy(normalized)
    changed_scope = changed_inventory["validation_protocol"]
    changed_scope["preflight_inventory_sha256"] = "0" * 64
    changed_scope["processing_scope"] = {"kind": "ps",
        "candidate_specification_sha256": changed_scope["candidate_specification_sha256"],
        "preflight_inventory_sha256": "0" * 64,
        "input_content_inventory_sha256": changed_scope["input_content_inventory_sha256"]}
    changed_scope["processing_scope_sha256"] = _canonical_sha256(changed_scope["processing_scope"])
    changed_scope["protocol_sha256"] = _canonical_sha256({key: value for key, value in changed_scope.items()
        if key != "protocol_sha256"})
    inventory_check = preflight_native_job(changed_inventory)
    assert inventory_check["ready"] is False
    assert inventory_check["blocking_issues"][0]["code"] == "VALIDATION_PROTOCOL_SCOPE_MISMATCH"


@pytest.mark.parametrize("storage", ["hdf5", "manifest"])
def test_validation_protocol_rejects_prepared_ps_bytes_changed_before_admission(tmp_path, storage):
    from insar_monitor.processing.native_pipeline import _prepared_input_content_inventory

    spec, _ = _ps_input(tmp_path, suffix=".json" if storage == "manifest" else ".h5")
    policy = {"schema_version": "insar-numerical-policy/1", "velocity_tolerance_mm_year": .5,
        "displacement_tolerance_mm": 1., "min_common_points": 4,
        "frozen_at_utc": "2024-01-01T00:00:00Z"}
    plan = {"schema_version": "insar-observation-plan/1", "plan_id": "ps-input-content",
        "point_ids": ["0", "1", "2", "3"], "reference_point_id": "0",
        "reference_date": "2024-01-01"}
    bound = bind_validation_protocol(spec, protocol_id=f"ps-input-{storage}", policy=policy, plan=plan)
    inventory = bound["validation_protocol"]["input_content_inventory"]
    assert inventory == _prepared_input_content_inventory(bound["normalized_specification"])
    if storage == "manifest":
        target = Path(spec["input"]).parent / "phase_rad.npy"
        array = np.load(target, allow_pickle=False)
        array[0, 0] += 0.125
        np.save(target, array, allow_pickle=False)
    else:
        with Path(spec["input"]).open("ab") as stream:
            stream.write(b"\x00")
    preflight = preflight_native_job(bound["normalized_specification"])
    assert preflight["ready"] is False
    assert preflight["blocking_issues"][0]["code"] == "VALIDATION_PROTOCOL_INPUT_CHANGED"
    output = tmp_path / "rejected-worker-output"
    with pytest.raises(NativePipelineError, match="VALIDATION_PROTOCOL_INPUT_CHANGED"):
        run_native_job(bound["normalized_specification"], output)
    assert not output.exists()


def test_validation_protocol_rejects_prepared_sbas_correction_mutation_before_admission(tmp_path):
    from insar_monitor.processing.native_sbas_corrections import create_correction_stack, correction_grid_id

    spec = _sbas_input(tmp_path)
    source = Path(spec["input"])
    correction = tmp_path / "correction-input.h5"
    with h5py.File(source, "r") as handle:
        dates = [value.decode("ascii") for value in handle["dates"][...]]
        pairs = handle["pairs"][...]
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    shape = (len(pairs), 2, 3)
    create_correction_stack(correction, np.zeros(shape), np.ones(shape, dtype=bool),
        dates=dates, domain="ifgram", pairs=pairs, target_stack_sha256=digest,
        kind="troposphere", effect_id="troposphere:total", source_sha256="b" * 64,
        model="explicit_protocol_test", grid_id=correction_grid_id(digest, shape),
        uncertainty="unknown", time_basis="UTC_DATE", spatial_reference_pixel=(0, 0))
    spec["parameters"]["correction_files"] = [str(correction)]
    policy = {"schema_version": "insar-numerical-policy/1", "velocity_tolerance_mm_year": .5,
        "displacement_tolerance_mm": 1., "min_common_points": 2,
        "frozen_at_utc": "2024-01-01T00:00:00Z"}
    plan = {"schema_version": "insar-sbas-observation-plan/1", "plan_id": "sbas-correction-content",
        "grid_id": "a" * 64, "pixels": [[0, 0], [0, 1]], "reference_pixel": [0, 0],
        "reference_date": "2024-01-01"}
    bound = bind_validation_protocol(spec, protocol_id="sbas-correction-content", policy=policy, plan=plan)
    correction.write_text("changed bytes after binding\n", encoding="utf-8")
    preflight = preflight_native_job(bound["normalized_specification"])
    assert preflight["ready"] is False
    assert preflight["blocking_issues"][0]["code"] == "VALIDATION_PROTOCOL_INPUT_CHANGED"


def test_validation_protocol_binds_prepared_geometry_asset_bytes(tmp_path):
    from insar_monitor.processing.native_pipeline import _prepared_input_content_inventory

    spec, _ = _ps_input(tmp_path)
    geometry = Path(spec["input"]).with_name("geometryRadar.h5")
    geometry.write_bytes(b"prepared measured geometry bytes")
    with h5py.File(spec["input"], "r+") as handle:
        manifest = json.loads(handle.attrs["manifest_json"])
        dates = [value.decode("ascii") if isinstance(value, bytes) else str(value)
                 for value in handle["dates"][...]]
        manifest["metadata"]["geometry_time_contract"] = {
            "schema_version": "insar-geometry-time-contract/1",
            "geometry_asset": {"name": geometry.name,
                "sha256": hashlib.sha256(geometry.read_bytes()).hexdigest(),
                "bytes": geometry.stat().st_size},
            "time": {"date_labels": [value.replace("-", "") for value in dates]},
            "units": {"displacement": "mm", "velocity": "mm/year"}}
        handle.attrs["manifest_json"] = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
    policy = {"schema_version": "insar-numerical-policy/1", "velocity_tolerance_mm_year": .5,
        "displacement_tolerance_mm": 1., "min_common_points": 4,
        "frozen_at_utc": "2024-01-01T00:00:00Z"}
    plan = {"schema_version": "insar-observation-plan/1", "plan_id": "ps-geometry-content",
        "point_ids": ["0", "1", "2", "3"], "reference_point_id": "0",
        "reference_date": "2024-01-01"}
    bound = bind_validation_protocol(spec, protocol_id="ps-geometry-content", policy=policy, plan=plan)
    inventory = bound["validation_protocol"]["input_content_inventory"]
    assert inventory == _prepared_input_content_inventory(bound["normalized_specification"])
    geometry_entry = next(item for item in inventory["files"] if item["role"] == "geometry_asset:0")
    assert geometry_entry["path"] == str(geometry.resolve())

    geometry.write_bytes(b"geometry changed after binding")
    preflight = preflight_native_job(bound["normalized_specification"])
    assert preflight["ready"] is False
    assert preflight["blocking_issues"][0]["code"] == "VALIDATION_PROTOCOL_INPUT_CHANGED"


@pytest.mark.parametrize("kind", ["ps", "sbas"])
def test_validation_protocol_inventory_hashes_input_without_hdf5_metadata(tmp_path, kind):
    from insar_monitor.processing.native_pipeline import _prepared_input_content_inventory

    spec = _sbas_input(tmp_path) if kind == "sbas" else _ps_input(tmp_path)[0]
    source = Path(spec["input"])
    source.write_bytes(b"declared source input")

    inventory = _prepared_input_content_inventory(spec)

    assert len(inventory["files"]) == 1
    assert inventory["files"][0]["role"] == "input"
    assert inventory["files"][0]["sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()


@pytest.mark.parametrize("kind", ["ps", "sbas"])
def test_validation_protocol_preserves_unchanged_prepared_numerical_run(tmp_path, kind):
    policy = {"schema_version": "insar-numerical-policy/1", "velocity_tolerance_mm_year": .5,
        "displacement_tolerance_mm": 1., "min_common_points": 2 if kind == "sbas" else 4,
        "frozen_at_utc": "2024-01-01T00:00:00Z"}
    if kind == "ps":
        spec, _ = _ps_input(tmp_path)
        plan = {"schema_version": "insar-observation-plan/1", "plan_id": "ps-numerical-smoke",
            "point_ids": ["0", "1", "2", "3"], "reference_point_id": "0",
            "reference_date": "2024-01-01"}
    else:
        spec = _sbas_input(tmp_path)
        plan = {"schema_version": "insar-sbas-observation-plan/1", "plan_id": "sbas-numerical-smoke",
            "grid_id": "a" * 64, "pixels": [[0, 0], [0, 1]], "reference_pixel": [0, 0],
            "reference_date": "2024-01-01"}

    plain_output, bound_output = tmp_path / "plain-output", tmp_path / "bound-output"
    plain = run_native_job(spec, plain_output)
    bound = bind_validation_protocol(spec, protocol_id=f"prepared-{kind}-positive", policy=policy, plan=plan)
    confirmed = run_native_job(bound["normalized_specification"], bound_output)
    assert confirmed["state"] == "COMPLETED"
    assert confirmed["scientific_acceptance"] is False
    assert confirmed["validation_protocol"] == bound["validation_protocol"]
    receipt = json.loads((bound_output / "job.json").read_text(encoding="utf-8"))
    assert receipt["validation_protocol"]["protocol_sha256"] == bound["validation_protocol"]["protocol_sha256"]
    source_record = next(item for item in receipt["sources"] if item["path"] == str(Path(spec["input"]).resolve()))
    assert source_record["sha256"] == hashlib.sha256(Path(spec["input"]).read_bytes()).hexdigest()

    if kind == "ps":
        plain_product = read_result(plain_output / plain["products"][0]["directory"] / "result.h5")
        bound_product = read_result(bound_output / confirmed["products"][0]["directory"] / "result.h5")
        for name in plain_product.arrays:
            np.testing.assert_array_equal(bound_product.arrays[name], plain_product.arrays[name])
    else:
        plain_pixel = read_native_sbas_pixel(plain_output / "sbas", 1, 2)
        bound_pixel = read_native_sbas_pixel(bound_output / "sbas", 1, 2)
        np.testing.assert_array_equal(bound_pixel["timeseries_m"], plain_pixel["timeseries_m"])
        np.testing.assert_allclose(bound_pixel["timeseries_m"], [0., .001, .003], atol=1e-15)


def test_completed_native_resume_reverifies_product_before_reusing_receipt(tmp_path):
    spec = _sbas_input(tmp_path)
    output = tmp_path / "resumable-output"
    first = run_native_job(spec, output)
    resumed = run_native_job(spec, output, resume=True)
    assert resumed == first

    product = output / "sbas" / "native_sbas.h5"
    with h5py.File(product, "r+") as handle:
        handle["timeseries"][1, 0, 1] += .001
    with pytest.raises(NativeSBASWorkflowError):
        run_native_job(spec, output, resume=True)


def test_safe_job_ecef_storage_is_optional(tmp_path):
    spec = _safe_input(tmp_path, epochs=2, bursts=1, method="sbas")
    assert validate_native_job(spec)["pair_config"]["retain_ecef"] is False
    spec["pair_config"]["retain_ecef"] = True
    assert validate_native_job(spec)["pair_config"]["retain_ecef"] is True


def test_scene_network_normalization_is_idempotent_and_kind_specific(tmp_path):
    default_sbas = validate_native_job(_scene_job_spec(tmp_path / "default-sbas", "scene_sbas"))
    assert default_sbas["pair_config"]["retain_ecef"] is False
    assert validate_native_job(default_sbas) == default_sbas
    assert "pairs" not in default_sbas and "connections" not in default_sbas

    connected_sbas = validate_native_job(_scene_job_spec(tmp_path / "connected-sbas", "scene_sbas", connections=3))
    assert validate_native_job(connected_sbas) == connected_sbas
    assert connected_sbas["connections"] == 3 and "pairs" not in connected_sbas

    paired_sbas = validate_native_job(_scene_job_spec(tmp_path / "paired-sbas", "scene_sbas",
        pairs=[["20240101", "20240113"]]))
    assert validate_native_job(paired_sbas) == paired_sbas
    assert paired_sbas["pairs"] == [["20240101", "20240113"]] and "connections" not in paired_sbas

    scene_ps = validate_native_job(_scene_job_spec(tmp_path / "scene-ps", "scene_ps"))
    assert scene_ps["pair_config"]["retain_ecef"] is False
    assert validate_native_job(scene_ps) == scene_ps
    assert "pairs" not in scene_ps and "connections" not in scene_ps
    with pytest.raises(NativePipelineError, match="NETWORK_INVALID"):
        validate_native_job(_scene_job_spec(tmp_path / "scene-ps-pairs", "scene_ps",
            pairs=[["20240101", "20240113"]]))


def test_scene_esd_parent_scope_subsets_distinct_acquisition_ids_per_swath():
    from isce2_s1.esd_prior import subset_esd_prior
    from isce2_s1.scene import _scene_esd_prior_scopes

    by_swath = {
        "IW1": {"20240101": ({}, SimpleNamespace(acquisition_id="20240101T000000")),
                 "20240113": ({}, SimpleNamespace(acquisition_id="20240113T000000"))},
        "IW3": {"20240101": ({}, SimpleNamespace(acquisition_id="20240101T000001")),
                 "20240113": ({}, SimpleNamespace(acquisition_id="20240113T000001"))},
    }
    pairs = [("20240101T000000", "20240113T000000"),
             ("20240101T000001", "20240113T000001")]
    prior = {"schema_version": "isce2-s1-esd-prior/1", "axis": "secondary_azimuth_sampling_row",
        "source": {"kind": "external_estimator", "method": "synthetic swath-scope test",
            "reference": "test-only", "created_utc": "2000-01-01T00:00:00Z"},
        "pairs": [{"reference_acquisition_id": reference, "secondary_acquisition_id": secondary,
            "center_pixels": 0., "half_width_pixels": .05} for reference, secondary in pairs]}

    parent, pairs_by_swath, all_pairs = _scene_esd_prior_scopes(by_swath, ("IW1", "IW3"), "20240101", prior)
    assert all_pairs == pairs
    assert parent["pairs"] == prior["pairs"]
    for name, expected in zip(("IW1", "IW3"), pairs):
        child = subset_esd_prior(parent, pairs_by_swath[name], parent_pairs=all_pairs)
        assert [(item["reference_acquisition_id"], item["secondary_acquisition_id"])
            for item in child["pairs"]] == [expected]


@pytest.mark.parametrize("suffix", [".h5", ".npz", ".json"])
def test_prepared_ps_job_runs_selection_unwrap_and_known_velocity(tmp_path, suffix):
    spec, velocity = _ps_input(tmp_path, suffix)
    result = run_native_job(spec, tmp_path / "output")
    assert result["products"][0]["kind"] == "ps"
    product = read_result(tmp_path / "output" / "ps" / "result.h5")
    ids = product.arrays["point_ids"]
    assert len(ids) == 16
    np.testing.assert_allclose(product.arrays["velocity_mm_year"], velocity[ids], atol=1e-8)
    assert result["scientific_readiness"] == "NOT_VALIDATED"
    assert result["products"][0]["stamps_parity"] == "NOT_ESTABLISHED"


@pytest.mark.parametrize("job_kind,epochs,profile,accepted", [
    ("prepared", 4, "minimal", False), ("prepared", 5, "minimal", True),
    ("prepared", 4, "default", False), ("prepared", 8, "default", False),
    ("prepared", 9, "default", True),
    ("prepared", 6, "annual_no_dem", False), ("prepared", 7, "annual_no_dem", True),
    ("prepared", 7, "annual_dem", False), ("prepared", 8, "annual_dem", True),
    ("safe", 4, "minimal", False), ("safe", 5, "minimal", True),
    ("safe", 4, "default", False), ("safe", 8, "default", False),
    ("safe", 9, "default", True),
    ("safe", 6, "annual_no_dem", False), ("safe", 7, "annual_no_dem", True),
    ("safe", 7, "annual_dem", False), ("safe", 8, "annual_dem", True),
])
def test_ps_temporal_preflight_uses_unique_dates_and_model_support(tmp_path, job_kind, epochs, profile, accepted):
    parameters = _temporal_parameters(profile)
    if job_kind == "prepared":
        spec, _ = _ps_input(tmp_path, epochs=epochs, parameters=parameters)
    else:
        spec = _safe_input(tmp_path, epochs=epochs, bursts=1, method="ps")
        spec["bursts"]["0"]["parameters"] = parameters
    if accepted:
        normalized = validate_native_job(spec)
        assert normalized["kind"] == ("ps" if job_kind == "prepared" else "safe_ps")
    else:
        with pytest.raises(NativePipelineError, match="PS_TEMPORAL_SUPPORT_INSUFFICIENT"):
            validate_native_job(spec)


def test_safe_ps_temporal_preflight_rejects_two_slices_of_one_date(tmp_path):
    spec = _safe_input(tmp_path, epochs=5, bursts=1, method="ps")
    duplicate = make_safe(tmp_path / "another slice same date.SAFE", data=np.zeros((1, 48, 60), np.complex64),
                          start_time=DEFAULT_TIME)
    spec["acquisitions"][-1]["safe"] = str(duplicate)
    with pytest.raises(NativePipelineError, match="ACQUISITION_EPOCH_DUPLICATE"):
        validate_native_job(spec)


def test_safe_preflight_inventories_exact_bursts_and_resource_plan(tmp_path):
    spec = _safe_input(tmp_path, epochs=3, bursts=2, method="sbas")
    plan = preflight_native_job(spec)
    assert plan["ready"] is True
    assert plan["inventory"]["selected_reference_bursts"] == [0, 1]
    assert len(plan["inventory"]["acquisitions"]) == 3
    assert set(plan["inventory"]["burst_mapping"]) == {"20240101", "20240113", "20240125"}
    assert plan["resource_estimate"]["estimated_stack_bytes"] > 0


def test_safe_ps_preflight_reports_supported_temporal_design(tmp_path):
    spec = _safe_input(tmp_path, epochs=5, bursts=1, method="ps")
    spec["bursts"]["0"]["parameters"] = _temporal_parameters("minimal")
    plan = preflight_native_job(spec)
    support = plan["inventory"]["temporal_support"]["ps_support_by_burst"]["0"]
    assert plan["ready"] is True
    assert support["unique_dates"] == 5
    assert support["temporal_rank_preflight"] == "PASSED"
    assert support["available_nonreference_observations"] >= support["required_nonreference_observations"]
    del spec["bursts"]["0"]["parameters"]["reference_point_id"]
    automatic = preflight_native_job(spec)
    assert automatic["ready"] is True
    assert automatic["inventory"]["temporal_support"]["ps_support_by_burst"]["0"] == support


def test_esd_safe_preflight_blocks_without_exact_acquisition_prior(tmp_path):
    spec = _safe_input(tmp_path, epochs=3, bursts=2, method="sbas")
    spec["pair_config"]["coregistration"] = "esd"
    with pytest.raises(NativePipelineError, match="ESD_PRIOR_MISSING"):
        validate_native_job(spec)
    plan = preflight_native_job(spec)
    assert plan["ready"] is False
    assert any(item["code"] == "ESD_PRIOR_MISSING" for item in plan["blocking_issues"])


@pytest.mark.parametrize("ps_only", [False, True])
def test_three_epoch_esd_stack_dispatches_exact_child_prior_and_keeps_parent_table(tmp_path, ps_only):
    from test_end_to_end import esd_prior, scenes
    from isce2_s1.pipeline import PairConfig
    from isce2_s1.safe import read_safe
    from isce2_s1.stack import process_stack
    from isce2_s1.esd_prior import esd_prior_sha256

    safe, dem = scenes(tmp_path, offsets=(0., 0., 0.))
    parent = esd_prior(safe[0], safe[1])
    for secondary in safe[2:]:
        parent["pairs"].extend(esd_prior(safe[0], secondary)["pairs"])
    config = PairConfig(coregistration="esd", looks=(2, 3), tile_rows=13,
        unwrap=False, backend="python", esd_range_step=2, esd_azimuth_step=1,
        esd_minimum_samples=32, esd_residual_tolerance_pixels=.003, esd_prior=parent)
    output = tmp_path / f"esd-stack-{ps_only}"
    result = process_stack([{"safe": path} for path in safe], dem, output,
        config=config, export_mintpy=False, ps_only=ps_only)

    assert result["status"] == "COMPLETED"
    assert result["network"]["mode"] == ("common_reference_only" if ps_only else "network")
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    parent_record = manifest["esd_prior_parent"]
    assert parent_record["pair_count"] == 2
    assert parent_record["table"]["pairs"] == manifest["config"]["esd_prior"]["pairs"]
    assert parent_record["sha256"] == esd_prior_sha256(parent_record["table"])
    for secondary in safe[1:]:
        date = read_safe(secondary).acquisition_id[:8]
        child = json.loads((output / "coregistered" / date / "manifest.json").read_text(encoding="utf-8"))
        assert len(child["config"]["esd_prior"]["pairs"]) == 1
        assert child["config"]["esd_prior"]["pairs"][0]["secondary_acquisition_id"].startswith(date)


def test_esd_preflight_admits_only_adjacent_bursts_with_positive_metadata_overlap(tmp_path):
    from test_end_to_end import esd_prior

    single_root = tmp_path / "single"
    single_root.mkdir()
    single = _safe_input(single_root, epochs=2, bursts=1, method="sbas")
    single["pair_config"].update(coregistration="esd", esd_prior=esd_prior(
        single["acquisitions"][0]["safe"], single["acquisitions"][1]["safe"]))
    rejected = preflight_native_job(single)
    assert rejected["ready"] is False
    assert any(issue["code"] == "ESD_OVERLAP_REQUIRED" for issue in rejected["blocking_issues"])
    assert rejected["normalized_specification"]["pair_config"]["coregistration"] == "esd"

    adjacent_root = tmp_path / "adjacent"
    adjacent_root.mkdir()
    adjacent = _safe_input(adjacent_root, epochs=2, bursts=2, method="sbas")
    adjacent["pair_config"].update(coregistration="esd", esd_prior=esd_prior(
        adjacent["acquisitions"][0]["safe"], adjacent["acquisitions"][1]["safe"]))
    admitted = preflight_native_job(adjacent)
    assert admitted["ready"] is True, admitted["blocking_issues"]
    overlap = admitted["inventory"]["esd_adjacent_overlap_by_acquisition"]["20240113"]
    assert overlap and overlap[0]["common_overlap_seconds"] > 0

    disjoint_root = tmp_path / "disjoint"
    disjoint_root.mkdir()
    disjoint = _safe_input(disjoint_root, epochs=2, bursts=3, method="sbas")
    disjoint["pair_config"].update(coregistration="esd", selected_bursts=[0, 2], esd_prior=esd_prior(
        disjoint["acquisitions"][0]["safe"], disjoint["acquisitions"][1]["safe"]))
    disjoint["bursts"] = {key: disjoint["bursts"][key] for key in ("0", "2")}
    blocked = preflight_native_job(disjoint)
    assert blocked["ready"] is False
    assert any(issue["code"] == "ESD_OVERLAP_REQUIRED" for issue in blocked["blocking_issues"])

    geometry_root = tmp_path / "geometry"
    geometry_root.mkdir()
    geometry_only = _safe_input(geometry_root, epochs=2, bursts=1, method="sbas")
    assert preflight_native_job(geometry_only)["ready"] is True


def test_prepared_ps_temporal_preflight_rejects_duplicate_date_axis(tmp_path):
    spec, _ = _ps_input(tmp_path, epochs=9, parameters=_temporal_parameters("default"))
    with h5py.File(spec["input"], "r+") as handle:
        dates = handle["dates"][...]
        dates[1] = dates[0]
        handle["dates"][...] = dates
    with pytest.raises(NativePipelineError, match="ACQUISITION_EPOCH_DUPLICATE"):
        validate_native_job(spec)


def test_actual_safe_stack_exports_every_burst_into_sbas(tmp_path):
    spec = _safe_input(tmp_path)
    result = run_native_job(spec, tmp_path / "output")
    assert {entry["burst"] for entry in result["products"]} == {0, 1}
    wavelength = 299792458.0 / 5.405e9
    for entry in result["products"]:
        directory = tmp_path / "output" / entry["directory"]
        # Looked column 20 is centred on full-resolution col 40.5; reference
        # looked col15 is centred on30.5. ISCE ref*conj(sec) phase is positive,
        # so the independent positive-towards LOS expectation is negative.
        pixel = read_native_sbas_pixel(directory, 12, 20)
        expected = -wavelength/(4*np.pi) * .0003 * 10 * np.arange(3)
        np.testing.assert_allclose(pixel["timeseries_m"], expected, atol=3e-7)
        assert (directory / "run.json").is_file()
    assert (tmp_path / "output" / "safe_stack" / "bursts" / "burst_0001" / "inputs" / "geometryRadar.h5").is_file()


def test_actual_safe_common_grid_to_ps_has_signed_displacement_and_metric_coordinates(tmp_path):
    spec = _safe_input(tmp_path, epochs=5, bursts=1, method="ps")
    result = run_native_job(spec, tmp_path / "output")
    entry = result["products"][0]
    prepared = tmp_path / "output" / entry["prepared_stack"]
    stack, _ = _load_ps(prepared, PipelineConfig.from_dict(spec["bursts"]["0"]["parameters"]), _Job(60, None, None))
    assert stack.phase_convention == "secondary_minus_reference"
    assert stack.metadata["enu_origin_lat_lon_ellipsoidal_height"]
    anchor = np.flatnonzero(stack.point_ids == 24*60+30)[0]
    np.testing.assert_allclose(stack.xy_m[anchor], 0, atol=1e-10)
    assert np.max(np.linalg.norm(stack.xy_m, axis=1)) > 100  # metres, not degrees/pixel indices
    product = read_result(tmp_path / "output" / entry["directory"] / "result.h5")
    columns = product.arrays["point_ids"] % 60
    expected = -.0003 * (columns-30) * 365.25/12 * (299792458./5.405e9)*1000/(4*np.pi)
    np.testing.assert_allclose(product.arrays["velocity_mm_year"], expected, atol=.003)


def test_three_dimensional_right_looking_baseline_height_derivative():
    # Independent geometry, no adapter formula reused for the derivative.
    theta, distance = np.deg2rad(38.), 850000.
    master = np.array([0., 0., distance*np.cos(theta)])
    target = np.array([distance*np.sin(theta), 0., 0.])
    baseline = np.array([80., 7., -35.])
    secondary = master + baseline
    velocity = np.array([0., 7500., 0.])
    outward = (target-master) / distance
    # Cross-track projection is exact to first order in baseline/range;
    # along-track baseline is removed for this radial-height sensitivity.
    cross_track = baseline - np.dot(baseline, velocity)*velocity/np.dot(velocity, velocity)
    bperp = np.dot(np.cross(outward, cross_track), velocity/np.linalg.norm(velocity))
    def range_difference(height):
        x = np.sqrt(distance**2 - (height-master[2])**2)
        point = np.array([x, 0., height])
        return np.linalg.norm(secondary-point) - np.linalg.norm(master-point)
    derivative = (range_difference(.1) - range_difference(-.1))/.2
    assert derivative == pytest.approx(bperp/(distance*np.sin(theta)), rel=2e-4, abs=2e-9)
    wavelength = .056
    phase_derivative = -4*np.pi/wavelength*derivative
    assert np.sign(phase_derivative) == np.sign(-bperp)


def test_safe_ps_adapter_removes_nonzero_geometry_once_and_preserves_signed_baseline(tmp_path):
    # An explicit synthetic common-grid exchange fixture isolates the phase
    # bridge from the SAR engine. Geometry phases deliberately exceed pi and
    # baselines change sign. The reference epoch is in the middle of the list.
    root = tmp_path / "synthetic common grid"
    reference = root / "reference" / "burst_0000"
    reference.mkdir(parents=True)
    dates = ["20240101", "20240113", "20240125", "20240206"]
    manifest = {"dates": dates, "reference_date": dates[1], "coregistered": {},
        "acquisition_instants_utc": {epoch: f"{epoch[:4]}-{epoch[4:6]}-{epoch[6:8]}T00:00:00.000000Z"
            for epoch in dates}}
    row, col = np.indices((3, 3))
    ref_phase = .2 * row + .3 * col
    wavelength = .056
    k = 4*np.pi/wavelength
    ref_slc = np.exp(1j*ref_phase)
    geography = {"latitude": 50 + row*.0001, "longitude": 30 + col*.0001,
                 "height": np.full((3, 3), 100.), "incidenceAngle": np.full((3, 3), 38.),
                 "azimuthAngle": np.full((3, 3), 12.)}
    for name, value in {**geography, "slc": ref_slc, "valid": np.ones((3, 3), np.uint8),
                        "geometric_phase": np.zeros((3, 3)), "bperp": np.zeros((3, 3))}.items():
        np.save(reference / (name + ".npy"), value)
    offsets = np.array([-.001, 0, .002, -.003])
    baselines = np.array([-15., 0., 23., -8.])
    expected_phase = np.empty((9, 4))
    for index, epoch in enumerate(dates):
        displacement = offsets[index] * (1 + .2*row + .1*col)
        expected_phase[:, index] = k*displacement.ravel()
        if index == 1:
            continue
        parent = root / "coregistered" / epoch
        full = parent / "full"
        full.mkdir(parents=True)
        flatten = (index-1)*(3.4 + .5*row + .2*col)
        arrays = {"secondary": np.exp(1j*(ref_phase - flatten + k*displacement)),
            "geometric_phase": flatten, "bperp": np.full((3, 3), baselines[index]),
            "valid": np.ones((3, 3), np.uint8)}
        if index == 3:
            arrays["bperp"][2, 2] = np.nan  # actual absent geometry excludes this point
        artifact_records = {}
        for name, value in arrays.items():
            path = full / (name + ".npy")
            np.save(path, value)
            artifact_records[path.relative_to(parent).as_posix()] = {
                "bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        receipt = {"status": "COMPLETED", "bursts": [{"reference_burst": 0, "full_directory": "full",
            "full_shape": [3, 3], "wavelength": wavelength, "starting_range": 850000., "range_pixel_spacing": 20.}],
            "artifacts": artifact_records}
        (parent / "manifest.json").write_text(json.dumps(receipt))
        manifest["coregistered"][epoch] = {"manifest": str((parent / "manifest.json").relative_to(root))}
    manifest["artifacts"] = {path.relative_to(root).as_posix(): {
        "bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        for path in root.rglob("*") if path.is_file()}
    (root / "manifest.json").write_text(json.dumps(manifest))
    settings = {"parameters": _ps_config(4, 4), "points": {"window": None, "stride": [1, 1]}}
    stack, _ = _safe_ps_stack(root, manifest, 0, settings, _Job(60, None, None),
                              working_directory=tmp_path / "prepared_ps")
    np.testing.assert_array_equal(stack.point_ids, np.arange(8))
    np.testing.assert_allclose(stack.phase_rad, expected_phase[:8], atol=2e-15)
    distance = 850000 + (stack.point_ids % 3)*20
    expected_g = -4*np.pi*baselines[None, :]/(wavelength*distance[:, None]*np.sin(np.deg2rad(38.)))
    np.testing.assert_allclose(stack.topo_phase_per_m, expected_g, rtol=1e-14)
    assert stack.reference_epoch == 1
    assert stack.metadata["excluded_points_missing_common_geometry"] == 1
    assert stack.metadata["phase_formula"] == "wrap(angle(secondary * conj(reference)) + geometric_phase)"
    # Automatic mode uses the same measured geometry and leaves datum selection
    # to the PS solver after its quality checks.
    automatic = {"parameters": _ps_config(None, 3), "points": {"window": None, "stride": [1, 1]}}
    automatic["parameters"]["estimation"]["min_observations"] = 4
    auto_stack, _ = _safe_ps_stack(root, manifest, 0, automatic, _Job(60, None, None),
                                   working_directory=tmp_path / "prepared_auto")
    np.testing.assert_array_equal(auto_stack.point_ids, stack.point_ids)
    assert auto_stack.metadata["geometry_time_contract"]["spatial_reference"]["point_id"] is None
    tampered = root / "coregistered" / dates[0] / "full" / "bperp.npy"
    np.save(tampered, np.full((3, 3), 999.))
    with pytest.raises(NativePipelineError, match="SAFE_STACK_INVALID"):
        _safe_ps_stack(root, manifest, 0, settings, _Job(60, None, None),
                       working_directory=tmp_path / "prepared_ps_tampered")


@pytest.mark.parametrize("change", [
    {"schema_version": "wrong"}, {"kind": "fake"}, {"extra": True},
    {"timeout_seconds": False}, {"timeout_seconds": float("nan")}, {"input": "relative.h5"},
])
def test_job_validation_rejects_malformed_requests_without_output(tmp_path, change):
    spec = _sbas_input(tmp_path)
    spec.update(change)
    with pytest.raises((NativePipelineError, ValueError)):
        run_native_job(spec, tmp_path / "output")
    assert not (tmp_path / "output").exists()


def test_existing_output_and_input_overlap_are_rejected(tmp_path):
    spec = _sbas_input(tmp_path)
    with pytest.raises(ValueError):
        run_native_job(spec, spec["input"])
    target = tmp_path / "existing"
    target.mkdir()
    with pytest.raises(NativePipelineError, match="OUTPUT_NOT_NEW"):
        run_native_job(spec, target)
    assert list(target.iterdir()) == []


def test_cancellation_before_and_during_processing_never_publishes_completion(tmp_path):
    spec = _sbas_input(tmp_path)
    with pytest.raises(NativePipelineError, match="CANCELLED"):
        run_native_job(spec, tmp_path / "before", cancel=lambda: True)
    assert not (tmp_path / "before").exists()
    cancelled = [False]
    def progress(event):
        cancelled[0] = True
    with pytest.raises(NativePipelineError, match="CANCELLED"):
        run_native_job(spec, tmp_path / "during", progress=progress, cancel=lambda: cancelled[0])
    assert not (tmp_path / "during" / "job.json").exists()
    failure = json.loads((tmp_path / "during" / "failure.json").read_text(encoding="utf-8"))
    assert failure["state"] == "CANCELLED" and failure["scientific_acceptance"] is False


def test_deadline_is_enforced_inside_numerical_stage(tmp_path, monkeypatch):
    spec = _sbas_input(tmp_path)
    ticks = [0.]
    monkeypatch.setattr("insar_monitor.processing.native_pipeline.time.monotonic", lambda: ticks[0])
    def progress(event):
        ticks[0] = 4000.
    with pytest.raises(NativePipelineError, match="DEADLINE_EXCEEDED"):
        run_native_job(spec, tmp_path / "output", progress=progress)
    assert not (tmp_path / "output" / "job.json").exists()


def test_ps_external_hdf5_and_unbound_control_ids_are_rejected(tmp_path):
    spec, _ = _ps_input(tmp_path)
    external = tmp_path / "outside.h5"
    with h5py.File(external, "w") as handle:
        handle.create_dataset("phase", data=np.zeros((16, 20)))
    with h5py.File(spec["input"], "r+") as handle:
        del handle["phase_rad"]
        handle["phase_rad"] = h5py.ExternalLink(str(external), "phase")
    with pytest.raises(NativePipelineError, match="PS_INPUT_UNSAFE"):
        run_native_job(spec, tmp_path / "unsafe")
    spec, _ = _ps_input(tmp_path)
    spec["stable_control_ids"] = [999]
    with pytest.raises(NativePipelineError, match="CONTROL_IDS_INVALID"):
        run_native_job(spec, tmp_path / "bad-controls")


def test_ps_memory_guard_runs_before_large_array_read(tmp_path):
    path = tmp_path / "huge sparse allocation.h5"
    with h5py.File(path, "w") as handle:
        handle.attrs["manifest_json"] = json.dumps({"schema": "psinsar.stack/1", "wavelength_m": .056,
            "reference_epoch": 0, "phase_convention": "secondary_minus_reference"})
        for name, shape, dtype in (("phase_rad", (100000, 100), "f8"), ("xy_m", (100000, 2), "f8"),
                                   ("dates", (100,), "S10"), ("topo_phase_per_m", (100,), "f8")):
            handle.create_dataset(name, shape=shape, dtype=dtype, chunks=True)
    spec = {"schema_version": "insar-native-job/1", "kind": "ps", "input": str(path),
            "parameters": {"max_working_memory_mb": 1}}
    with pytest.raises(NativePipelineError, match="PS_MEMORY_LIMIT"):
        run_native_job(spec, tmp_path / "output")


def test_ps_manifest_cannot_escape_or_truncate_timestamp_to_date(tmp_path):
    spec, _ = _ps_input(tmp_path, ".json")
    path = Path(spec["input"])
    original = json.loads(path.read_text(encoding="utf-8"))
    changed = deepcopy(original)
    changed["arrays"]["phase_rad"] = "../outside.npy"
    np.save(path.parent.parent / "outside.npy", np.zeros((16, 20)))
    path.write_text(json.dumps(changed))
    with pytest.raises(NativePipelineError, match="ARTIFACT_PATH_INVALID"):
        run_native_job(spec, tmp_path / "escape")
    path.write_text(json.dumps(original))
    np.save(path.parent / "dates.npy", np.array([f"2024-01-{day:02d}T12:00:00" for day in range(1, 21)]))
    with pytest.raises(NativePipelineError, match="DATE_INVALID"):
        run_native_job(spec, tmp_path / "timestamps")


def test_safe_jobs_require_complete_explicit_burst_reference_contract(tmp_path):
    spec = _safe_input(tmp_path, method="sbas")
    spec["pair_config"]["selected_bursts"] = [0]
    with pytest.raises(NativePipelineError, match="BURSTS_INVALID"):
        validate_native_job(spec)
    spec["pair_config"]["selected_bursts"] = [0, 1]
    spec["pair_config"]["unwrap"] = False
    with pytest.raises(NativePipelineError, match="UNWRAPPING_REQUIRED"):
        validate_native_job(spec)


def test_ps_solver_publishes_automatic_reference_contract(tmp_path):
    from psinsar.io import read_stack
    from insar_monitor.processing.native_pipeline import _run_ps
    spec, _ = _ps_input(tmp_path, parameters=_ps_config(None, 8))
    stack = read_stack(spec["input"])
    stack.metadata["geometry_time_contract"] = {
        "schema_version": "insar-geometry-time-contract/1",
        "units": {"displacement": "mm", "velocity": "mm/year"},
        "time": {"axis_time_basis": "UTC_DATE", "acquisition_instants_utc": None,
                 "date_labels": [str(date).replace("-", "") for date in stack.dates]},
        "spatial_reference": {"point_id": None, "physically_stable": "NOT_ESTABLISHED"},
    }
    product = _run_ps(stack, {"parameters": spec["parameters"]}, tmp_path / "auto_result", _Job(60, None, None))
    ref = stack.metadata["geometry_time_contract"]["spatial_reference"]
    with h5py.File(tmp_path / "auto_result" / "result.h5", "r") as handle:
        actual = json.loads(handle.attrs["manifest_json"])["reference_point_ids"]
    assert ref["reference_point_ids_by_component"] == actual
    assert all(int(value) in stack.point_ids for value in actual.values())
    assert ref["physically_stable"] == "NOT_ESTABLISHED"
    assert product["scientific_acceptance"] is False
