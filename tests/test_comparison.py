"""Synthetic acceptance for product-bound V2 comparison reports."""
import hashlib
import json
from pathlib import Path
import shutil

import numpy as np
import pytest

from insar_monitor.comparison import (_Blocked, _load_mintpy_sbas_reference,
    read_comparison_report, run_comparison_request)
from psinsar.io import Result, write_result


def _sha(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _write_json(path: Path, value: dict) -> bytes:
    payload = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                         allow_nan=False).encode("utf-8")
    path.write_bytes(payload)
    return payload


def _write_ps_job(root: Path, job_id: str, *, engine_sha: str, displacement=None,
                  velocity=None, grid_id: str | None = None, sign: str = "toward_satellite",
                  component_datum: str = "relative to component anchor", instants=None) -> dict:
    n, t = 4, 4
    dates = np.asarray(["2020-01-01", "2020-02-01", "2020-03-01", "2020-04-01"], dtype="datetime64[D]")
    ids = np.asarray([100, 101, 102, 103], dtype=np.int64)
    xy = np.column_stack((np.arange(n, dtype=float) * 10., np.arange(n, dtype=float) * 5.))
    values = np.asarray([[0., i * .1, i * .2, i * .3] for i in range(n)], dtype=float)
    speeds = np.asarray([i * .1 for i in range(n)], dtype=float)
    if displacement is not None:
        values = displacement(values)
    if velocity is not None:
        speeds = velocity(speeds)

    job_dir = root / "jobs" / job_id
    output = job_dir / "output"
    product = output / "ps"
    product.mkdir(parents=True)
    geometry_path = product / "geometry.bin"
    geometry_path.write_bytes(b"shared measured geometry fixture")
    geometry_sha = _sha(geometry_path.read_bytes())
    labels = [value.strftime("%Y%m%d") for value in dates.astype(object)]
    instants = instants or [f"{label[:4]}-{label[4:6]}-{label[6:8]}T03:00:00.000000Z" for label in labels]
    contract = {
        "schema_version": "insar-geometry-time-contract/1",
        "grid_id": grid_id or _sha(b"same exact grid and support"),
        "grid": {"kind": "prepared_metric_points", "point_count": n, "coordinate_reference": "LOCAL_ENU_METRES"},
        "geometry_asset": {"name": "geometry.bin", "path_relative_to_job": "ps/geometry.bin",
                           "bytes": geometry_path.stat().st_size, "sha256": geometry_sha},
        "time": {"date_labels": labels, "axis_time_basis": "UTC_INSTANT",
                 "acquisition_time_basis": "UTC_INSTANT", "acquisition_instants_utc": instants},
        "los": {"positive": sign},
        "units": {"displacement": "mm", "velocity": "mm/year"},
        "spatial_reference": {"point_id": 100, "epoch_index": 0, "epoch_date": "2020-01-01",
                               "physically_stable": "NOT_ESTABLISHED"},
        "mask_semantics": {"component_datum": component_datum, "valid": "finite fitted support"},
    }
    contract_bytes = _write_json(product / "geometry_time_contract.json", contract)
    result_path = product / "result.h5"
    input_sha = _sha(b"same frozen source stack")
    metadata = {
        "engine": "psinsar", "engine_version": "test-fixture", "engine_sha256": engine_sha,
        "input_sha256": input_sha, "input_provenance": {},
        "processing_status": "COMPLETED", "scientific_status": "NOT_INDEPENDENTLY_VALIDATED",
        "stamps_parity": "NOT_ESTABLISHED", "phase_convention": "secondary_minus_reference",
        "los_positive": "towards_satellite", "displacement_units": "mm", "velocity_units": "mm/year",
        "coordinates_units": "m", "year_days": 365.25, "wavelength_m": .05546576,
        "reference_epoch": 0, "reference_date": "2020-01-01", "reference_point_ids": {"0": "100"},
        "selected_point_count": n, "epoch_count": t,
        "geometry_time_contract": contract,
        "component_datum": component_datum,
    }
    if job_id == "reference":
        metadata.update(source_input_sha256=input_sha,
            upstream_repository="https://example.invalid/independent-processor",
            upstream_commit="1" * 40, validation_source="independent_control")
    arrays = {
        "point_ids": ids, "dates": dates, "xy_m": xy, "displacement_mm": values,
        "velocity_mm_year": speeds, "component_labels": np.zeros(n, dtype=np.int32),
        "reference_point_ids": np.full(n, 100, dtype=np.int64), "fit_ok": np.ones(n, dtype=bool),
        "velocity_std_mm_year": np.full(n, .01),
    }
    write_result(result_path, Result(arrays=arrays, metadata=metadata))
    data_sha = _sha(result_path.read_bytes())
    receipt = {"status": "COMPLETED", "identity": {"engine_sha256": engine_sha},
        "artifacts": {"result_h5": {"filename": "result.h5", "sha256": data_sha}}}
    _write_json(product / "run_state.json", receipt)
    request_bytes = _write_json(job_dir / "request.json", {"schema_version": "insar-native-job/1",
        "kind": "ps", "input": str(root / "source-stack.h5")})
    (root / "source-stack.h5").write_bytes(b"declared source input")
    record = {"id": job_id, "kind": "ps", "state": "COMPLETED",
        "created_utc": "2026-12-04T00:00:00Z", "request_sha256": _sha(request_bytes),
        "output_directory": str(output.resolve())}
    _write_json(job_dir / "job.json", record)
    result = {"schema_version": "insar-native-job-result/1", "state": "COMPLETED", "kind": "ps",
        "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
        "products": [{"kind": "ps", "directory": "ps", "execution": {"mode": "standard"},
            "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
            "geometry_time_contract": {"file": "geometry_time_contract.json",
                "bytes": len(contract_bytes), "sha256": _sha(contract_bytes)}}]}
    _write_json(job_dir / "result.json", result)
    _write_json(output / "job.json", result)
    return {"source_kind": "insar_monitor_job", "job_id": job_id,
        "job_directory": str(job_dir.relative_to(root)), "product_index": 0,
        "job_record_sha256": _sha((job_dir / "job.json").read_bytes()),
        "job_result_sha256": _sha((job_dir / "result.json").read_bytes()),
        "pipeline_receipt_sha256": _sha((output / "job.json").read_bytes()),
        "data_sha256": data_sha, "receipt_sha256": _sha((product / "run_state.json").read_bytes()),
        "geometry_time_contract_sha256": _sha(contract_bytes),
        "geometry_assets": [{"path": str(geometry_path.relative_to(root)), "sha256": geometry_sha}],
        "engine": {"name": "psinsar", "version": "test-fixture", "sha256": engine_sha}}


def _externalize_reference(root: Path, job_descriptor: dict) -> dict:
    source = root / job_descriptor["job_directory"] / "output" / "ps"
    destination = root / "independent" / "reference"
    destination.mkdir(parents=True)
    for name in ("result.h5", "geometry_time_contract.json", "geometry.bin"):
        shutil.copyfile(source / name, destination / name)
    result_sha = _sha((destination / "result.h5").read_bytes())
    contract_sha = _sha((destination / "geometry_time_contract.json").read_bytes())
    geometry_sha = _sha((destination / "geometry.bin").read_bytes())
    engine = job_descriptor["engine"]
    receipt = {"schema_version": "insar-independent-ps-reference/1", "reference_id": "known-control",
        "result_h5_sha256": result_sha, "geometry_time_contract_sha256": contract_sha,
        "geometry_asset_sha256": [geometry_sha], "source_input_sha256": _sha(b"same frozen source stack"),
        "engine": engine, "validation_source": "independent_control",
        "upstream_repository": "https://example.invalid/independent-processor",
        "upstream_commit": "1" * 40}
    receipt_bytes = _write_json(destination / "reference_receipt.json", receipt)
    return {"source_kind": "independent_ps_reference", "reference_id": "known-control",
        "product_directory": str(destination.relative_to(root)), "data_sha256": result_sha,
        "receipt_sha256": _sha(receipt_bytes), "geometry_time_contract_sha256": contract_sha,
        "geometry_assets": [{"path": str((destination / "geometry.bin").relative_to(root)),
                             "sha256": geometry_sha}], "engine": engine}


def _request(tmp_path: Path, *, bad_reference=False, profile="PS_PRODUCT_NUMERICAL/1",
             reference_options=None) -> Path:
    candidate = _write_ps_job(tmp_path, "candidate", engine_sha="a" * 64)
    if bad_reference:
        reference_job = _write_ps_job(tmp_path, "reference", engine_sha="b" * 64,
            displacement=lambda values: values + np.asarray([[0., 0., 0., 0.],
                [0., 0., 6., 0.], [0., 0., 0., 0.], [0., 0., 0., 0.]]))
        reference = _externalize_reference(tmp_path, reference_job)
    else:
        reference_job = _write_ps_job(tmp_path, "reference", engine_sha="b" * 64, **(reference_options or {}))
        reference = _externalize_reference(tmp_path, reference_job)
    policy = {"schema_version": "insar-numerical-policy/1", "velocity_tolerance_mm_year": .5,
        "displacement_tolerance_mm": 1., "min_common_points": 4,
        "frozen_at_utc": "2026-12-01T00:00:00Z"}
    plan = {"schema_version": "insar-observation-plan/1", "plan_id": "synthetic-plan",
        "point_ids": ["100", "101", "102", "103"], "reference_point_id": "100",
        "reference_date": "2020-01-01"}
    request = {"schema_version": "insar-comparison-request/1", "profile": profile,
        "candidate": candidate, "reference": reference, "policy": policy, "plan": plan}
    path = tmp_path / "comparison-request.json"
    _write_json(path, request)
    return path


def _write_sbas_job(root: Path, job_id: str, *, reference_pixel=(0, 0), reference_epoch=0,
                    instants=None, perturb=False, created_utc="2026-12-01T00:00:00Z") -> dict:
    from insar_monitor.processing.native_sbas_io import create_native_stack
    from insar_monitor.processing.native_sbas_workflow import NativeSBASConfig, run_native_sbas

    instants = instants or ["2020-01-01T00:00:00Z", "2020-01-02T00:00:00Z", "2020-01-03T00:00:00Z"]
    labels = [value[:10] for value in instants]
    grid = {"kind": "projected_raster", "product_shape": [1, 6], "crs": "EPSG:32632",
        "transform": [0., 1., 0., 0., 0., -1.]}
    job_dir = root / "sbas-jobs" / job_id
    output = job_dir / "output"
    product = output / "sbas"
    job_dir.mkdir(parents=True)
    geometry = job_dir / "geometry.bin"
    geometry.write_bytes(b"synthetic measured geometry; test only")
    geometry_sha = _sha(geometry.read_bytes())
    grid_id = _sha(json.dumps({"grid": grid, "geometry_sha256": geometry_sha}, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode())
    contract = {"schema_version": "insar-geometry-time-contract/1", "grid_id": grid_id,
        "grid": grid, "geometry_asset": {"name": geometry.name, "sha256": geometry_sha},
        "time": {"date_labels": labels, "axis_time_basis": "UTC_INSTANT",
            "acquisition_instants_utc": instants},
        "los": {"positive": "toward_satellite"},
        "units": {"displacement": "m", "velocity": "m/year"},
        "mask_semantics": {"component_datum": "input connected-component support; relative to declared anchor"}}
    pairs = np.asarray([[0, 1], [1, 2], [0, 2]], dtype=np.int64)
    values = np.broadcast_to(np.asarray([.2, -.1, .1])[:, None, None], (3, 1, 6)).copy()
    point_factors = np.arange(1, 7, dtype=np.float64) * .25
    values += np.asarray([.001, .002, .003])[:, None, None] * point_factors[None, None, :]
    if perturb:
        values[0, 0, 3] += .01
        values[2, 0, 3] += .01
    source = job_dir / "input.h5"
    create_native_stack(source, instants, pairs, values, np.ones(values.shape, dtype=bool),
        time_basis="UTC_INSTANT", wavelength_m=.056,
        components=np.ones(values.shape, dtype=np.uint8), metadata={"geometry_time_contract": contract})
    run = run_native_sbas(source, product, config=NativeSBASConfig(reference_pixel=reference_pixel,
        reference_epoch=reference_epoch, uncertainty_mode="none", store_residuals=False,
        store_covariance=False))
    contract_bytes = _write_json(product / "geometry_time_contract.json", run["geometry_time_contract"])
    contract_descriptor = {"file": "geometry_time_contract.json", "bytes": len(contract_bytes),
        "sha256": _sha(contract_bytes)}
    request_bytes = _write_json(job_dir / "request.json", {"kind": "sbas", "input": str(source)})
    record = {"id": job_id, "kind": "sbas", "state": "COMPLETED", "created_utc": created_utc,
        "request_sha256": _sha(request_bytes), "output_directory": str(output)}
    product_item = {"kind": "sbas", "directory": "sbas", "scientific_readiness": "NOT_VALIDATED",
        "scientific_acceptance": False, "geometry_time_contract": contract_descriptor}
    result = {"schema_version": "insar-native-job-result/1", "state": "COMPLETED", "kind": "sbas",
        "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False, "products": [product_item]}
    _write_json(job_dir / "job.json", record)
    _write_json(job_dir / "result.json", result)
    _write_json(output / "job.json", result)
    from insar_monitor.desktop_jobs import _completion_inventory
    inventory = _completion_inventory(job_dir, record, result)
    engine = run["engine"]
    return {"source_kind": "insar_monitor_job", "job_id": job_id,
        "job_directory": str(job_dir), "product_index": 0,
        "job_record_sha256": _sha((job_dir / "job.json").read_bytes()),
        "job_result_sha256": inventory["result_sha256"],
        "pipeline_receipt_sha256": inventory["pipeline_receipt_sha256"],
        "data_sha256": inventory["products"][0]["data_sha256"],
        "receipt_sha256": inventory["products"][0]["receipt_sha256"],
        "geometry_time_contract_sha256": inventory["products"][0]["geometry_time_contract"]["sha256"],
        "geometry_assets": [{"path": str(geometry), "sha256": geometry_sha}],
        "engine": {"name": engine["id"], "version": engine["version"], "sha256": engine["sha256"]}}


def _mintpy_reference(root: Path, native_candidate: dict) -> dict:
    """Create a synthetic MintPy-shaped export; this is adapter coverage, not science."""
    import h5py

    product = root / "mintpy-reference"
    product.mkdir(parents=True)
    native_dir = Path(native_candidate["job_directory"]) / "output" / "sbas"
    native_data = native_dir / "native_sbas.h5"
    with h5py.File(native_data, "r") as source:
        series = np.asarray(source["timeseries"], dtype=np.float64)
        velocity = np.asarray(source["velocity"], dtype=np.float64)
        status = np.asarray(source["status"], dtype=np.uint8)
        dates = [bytes(value).decode("ascii")[:10] for value in source["dates"]]
    anchor, epoch = (0, 1), 1
    referenced_series = series - series[epoch:epoch+1] - series[:, anchor[0], anchor[1]][:, None, None] + series[epoch, anchor[0], anchor[1]]
    referenced_velocity = velocity - velocity[anchor]
    contract = _read_json(native_dir / "geometry_time_contract.json")
    contract["spatial_reference"] = {"pixel_row_column": [anchor[0], anchor[1]], "epoch_index": epoch,
        "epoch": dates[epoch], "physically_stable": "NOT_ESTABLISHED"}
    contract_bytes = _write_json(product / "geometry_time_contract.json", contract)
    geometry_path = Path(native_candidate["geometry_assets"][0]["path"])
    geometry_hash = _sha(geometry_path.read_bytes())

    timeseries_path = product / "timeseries.h5"
    with h5py.File(timeseries_path, "w") as handle:
        handle.attrs["UNIT"] = "m"
        handle.attrs["REF_X"] = anchor[1]
        handle.attrs["REF_Y"] = anchor[0]
        handle.create_dataset("date", data=np.asarray([value.replace("-", "") for value in dates], dtype="S8"))
        handle.create_dataset("timeseries", data=referenced_series)
    velocity_path = product / "velocity.h5"
    with h5py.File(velocity_path, "w") as handle:
        handle.attrs["UNIT"] = "m/year"
        handle.create_dataset("velocity", data=referenced_velocity)
    mask_path = product / "maskTempCoh.h5"
    with h5py.File(mask_path, "w") as handle:
        handle.create_dataset("mask", data=np.where(status > 0, 1, 0).astype(np.uint8))
    artifact = product / "mintpy-source.py"
    artifact.write_bytes(b"synthetic pinned MintPy identity; adapter test only\n")
    file_hashes = {"timeseries": _sha(timeseries_path.read_bytes()),
        "velocity": _sha(velocity_path.read_bytes()), "mask": _sha(mask_path.read_bytes())}
    engine = {"name": "MintPy", "version": "1.6.2", "repository": "https://github.com/insarlab/MintPy",
        "commit": "1" * 40, "artifact_path": str(artifact), "artifact_sha256": _sha(artifact.read_bytes())}
    spatial = contract["spatial_reference"]
    receipt = {"schema_version": "insar-mintpy-sbas-reference-receipt/1", "reference_id": "mintpy-synthetic-01",
        "source_input_sha256": _sha(b"synthetic source inputs; test only"),
        "configuration_sha256": _sha(b"synthetic config; test only"),
        "timeseries_sha256": file_hashes["timeseries"], "velocity_sha256": file_hashes["velocity"],
        "mask_sha256": file_hashes["mask"], "geometry_time_contract_sha256": _sha(contract_bytes),
        "spatial_reference": spatial,
        "engine": {"name": engine["name"], "version": engine["version"],
            "repository": engine["repository"], "commit": engine["commit"], "artifact_sha256": engine["artifact_sha256"]}}
    receipt_bytes = _write_json(product / "reference_receipt.json", receipt)
    return {"source_kind": "external_sbas_reference", "schema_version": "insar-mintpy-sbas-reference/1",
        "reference_id": receipt["reference_id"], "product_directory": str(product),
        "timeseries_file": "timeseries.h5", "timeseries_sha256": file_hashes["timeseries"],
        "velocity_file": "velocity.h5", "velocity_sha256": file_hashes["velocity"],
        "mask_file": "maskTempCoh.h5", "mask_sha256": file_hashes["mask"],
        "receipt_file": "reference_receipt.json", "receipt_sha256": _sha(receipt_bytes),
        "geometry_time_contract_file": "geometry_time_contract.json",
        "geometry_time_contract_sha256": _sha(contract_bytes),
        "geometry_assets": [{"path": str(geometry_path), "sha256": geometry_hash}],
        "source_input_sha256": receipt["source_input_sha256"],
        "configuration_sha256": receipt["configuration_sha256"],
        "spatial_reference": spatial, "engine": engine}


def _sbas_request(root: Path, *, reference_instants=None, perturb=False) -> Path:
    candidate = _write_sbas_job(root, "candidate", reference_pixel=(0, 0), reference_epoch=0)
    reference = _write_sbas_job(root, "reference", reference_pixel=(0, 1), reference_epoch=1,
        instants=reference_instants, perturb=perturb)
    grid_id = _read_json(Path(candidate["job_directory"]) / "output" / "sbas" / "geometry_time_contract.json")["grid_id"]
    request = {"schema_version": "insar-comparison-request/1", "profile": "SBAS_PRODUCT_NUMERICAL/1",
        "candidate": candidate, "reference": reference,
        "policy": {"schema_version": "insar-numerical-policy/1", "velocity_tolerance_mm_year": .5,
            "displacement_tolerance_mm": 1., "min_common_points": 3,
            "frozen_at_utc": "2026-11-30T00:00:00Z"},
        "plan": {"schema_version": "insar-sbas-observation-plan/1", "plan_id": "sbas-test-plan",
            "grid_id": grid_id, "pixels": [[0, 1], [0, 2], [0, 3], [0, 4]],
            "reference_pixel": [0, 2], "reference_date": "2020-01-02"}}
    path = root / "sbas-comparison-request.json"
    _write_json(path, request)
    return path


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_ps_product_comparison_persists_repeatable_hash_bound_report(tmp_path):
    request = _request(tmp_path)
    first = run_comparison_request(request, tmp_path / "reports")
    second = run_comparison_request(request, tmp_path / "reports")
    assert first["report"]["decision"] == "NUMERICAL_PASS"
    assert first["report"]["scientific_readiness"] == "NOT_VALIDATED"
    assert first["report"]["scientific_acceptance"] is False
    assert first["report"]["metrics"]["displacement_mm"]["max_absolute"] == pytest.approx(0.)
    assert first["report"]["engine_hashes"] == {"candidate": "a" * 64, "reference": "b" * 64}
    assert first["report"]["report_sha256"] == second["report"]["report_sha256"]
    assert Path(first["path"]).read_bytes() == Path(second["path"]).read_bytes()
    assert read_comparison_report(first["path"]) == first["report"]


def test_numerical_fail_is_persisted_and_not_promoted(tmp_path):
    request = _request(tmp_path, bad_reference=True)
    result = run_comparison_request(request, tmp_path / "reports")
    assert result["report"]["decision"] == "NUMERICAL_FAIL"
    assert result["report"]["metrics"]["displacement_mm"]["max_absolute"] > 1.
    assert read_comparison_report(result["path"])["decision"] == "NUMERICAL_FAIL"


def test_mintpy_reference_adapter_compares_hash_bound_final_export(tmp_path):
    native_request = _sbas_request(tmp_path)
    request = _read_json(native_request)
    request["reference"] = _mintpy_reference(tmp_path, request["candidate"])
    _write_json(native_request, request)

    result = run_comparison_request(native_request, tmp_path / "reports")

    assert result["report"]["decision"] == "NUMERICAL_PASS", result["report"]
    assert result["report"]["reference"]["source_kind"] == "external_sbas_reference"
    assert result["report"]["reference"]["engine"]["name"] == "MintPy"
    assert result["report"]["validation_protocol"]["status"] == "UNBOUND_EXPLORATORY"
    assert result["report"]["scientific_readiness"] == "NOT_VALIDATED"


def test_mintpy_adapter_temporary_directory_is_removed_after_success_and_late_failure(tmp_path, monkeypatch):
    import tempfile

    temporary_root = tmp_path / "temporary-root"
    temporary_root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary_root))

    success_root = tmp_path / "success"
    success_root.mkdir()
    success_request_path = _sbas_request(success_root)
    success_request = _read_json(success_request_path)
    success_request["reference"] = _mintpy_reference(success_root, success_request["candidate"])
    _write_json(success_request_path, success_request)
    success = run_comparison_request(success_request_path, success_root / "reports")
    assert success["report"]["decision"] == "NUMERICAL_PASS"
    assert not list(temporary_root.glob("insar-mintpy-adapter-*"))

    failure_root = tmp_path / "late-failure"
    failure_root.mkdir()
    failure_request_path = _sbas_request(failure_root)
    failure_request = _read_json(failure_request_path)
    failure_request["reference"] = _mintpy_reference(failure_root, failure_request["candidate"])
    failure_request["validation_protocol_sha256"] = "0" * 64
    _write_json(failure_request_path, failure_request)
    failure = run_comparison_request(failure_request_path, failure_root / "reports")
    assert failure["report"]["decision"] == "BLOCKED"
    assert failure["report"]["reason_codes"] == ["COMPARISON_PROTOCOL_IDENTITY_MISMATCH"]
    assert not list(temporary_root.glob("insar-mintpy-adapter-*"))


def _update_mintpy_receipt(descriptor, *, reference_id=None, timeseries_sha256=None):
    product = Path(descriptor["product_directory"])
    receipt_path = product / descriptor["receipt_file"]
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    if reference_id is not None:
        descriptor["reference_id"] = reference_id
        receipt["reference_id"] = reference_id
    if timeseries_sha256 is not None:
        descriptor["timeseries_sha256"] = timeseries_sha256
        receipt["timeseries_sha256"] = timeseries_sha256
    descriptor["receipt_sha256"] = _sha(_write_json(receipt_path, receipt))


@pytest.mark.parametrize("reference_id", [
    "../escaped", "../../escaped", r"..\escaped", r"C:\\audit\\marker",
    r"D:\\temp\\reference", "/absolute/reference",
])
def test_mintpy_reference_id_never_controls_adapter_output_path(tmp_path, reference_id):
    import h5py

    native_request = _sbas_request(tmp_path)
    request = _read_json(native_request)
    descriptor = _mintpy_reference(tmp_path, request["candidate"])
    _update_mintpy_receipt(descriptor, reference_id=reference_id)
    product = Path(descriptor["product_directory"])
    with h5py.File(product / "timeseries.h5", "r+") as handle:
        handle.attrs["REF_X"] = str(int(handle.attrs["REF_X"]))
        handle.attrs["REF_Y"] = str(int(handle.attrs["REF_Y"]))
    _update_mintpy_receipt(descriptor,
        timeseries_sha256=_sha((product / "timeseries.h5").read_bytes()))
    marker = tmp_path / "escaped-mintpy-normalized.h5"
    marker.write_bytes(b"audit marker must remain untouched")
    marker_before = marker.read_bytes()
    adapter_directory = tmp_path / "owned-adapter"

    loaded = _load_mintpy_sbas_reference(descriptor, "reference", tmp_path, adapter_directory)

    output_path = Path(loaded["data_path"])
    assert output_path.parent.resolve() == adapter_directory.resolve()
    assert output_path.name.startswith("mintpy-normalized-")
    assert loaded["identity"]["reference_id"] == reference_id
    assert marker.read_bytes() == marker_before
    assert output_path.is_file()


@pytest.mark.parametrize("attribute_value", [
    True, 1.5, "01", "-1", "9223372036854775808", b"\xff", "not-an-index", "999",
])
def test_mintpy_reference_attributes_reject_bad_or_mismatched_values(tmp_path, attribute_value):
    import h5py

    native_request = _sbas_request(tmp_path)
    request = _read_json(native_request)
    descriptor = _mintpy_reference(tmp_path, request["candidate"])
    product = Path(descriptor["product_directory"])
    timeseries_path = product / "timeseries.h5"
    with h5py.File(timeseries_path, "r+") as handle:
        del handle.attrs["REF_X"]
        handle.attrs["REF_X"] = attribute_value
    _update_mintpy_receipt(descriptor, timeseries_sha256=_sha(timeseries_path.read_bytes()))
    request["reference"] = descriptor
    _write_json(native_request, request)

    result = run_comparison_request(native_request, tmp_path / "reports")

    assert result["report"]["decision"] == "BLOCKED"
    assert result["report"]["reason_codes"] == ["COMPARISON_REFERENCE_INVALID"]


def test_mintpy_integer_and_upstream_decimal_reference_attributes_agree(tmp_path):
    import h5py

    native_request = _sbas_request(tmp_path)
    request = _read_json(native_request)
    descriptor = _mintpy_reference(tmp_path, request["candidate"])
    request["reference"] = descriptor
    _write_json(native_request, request)
    integer_result = run_comparison_request(native_request, tmp_path / "integer-reports")["report"]

    product = Path(descriptor["product_directory"])
    with h5py.File(product / "timeseries.h5", "r+") as handle:
        handle.attrs["REF_X"] = str(int(handle.attrs["REF_X"]))
        handle.attrs["REF_Y"] = str(int(handle.attrs["REF_Y"]))
    _update_mintpy_receipt(descriptor,
        timeseries_sha256=_sha((product / "timeseries.h5").read_bytes()))
    request["reference"] = descriptor
    _write_json(native_request, request)
    string_result = run_comparison_request(native_request, tmp_path / "string-reports")["report"]

    assert integer_result["decision"] == string_result["decision"] == "NUMERICAL_PASS"
    assert integer_result["metrics"] == string_result["metrics"]


def test_mintpy_adapter_rejects_symlink_directory_and_cleans_failed_output(tmp_path):
    import h5py

    native_request = _sbas_request(tmp_path)
    request = _read_json(native_request)
    descriptor = _mintpy_reference(tmp_path, request["candidate"])
    adapter_directory = tmp_path / "adapter-target"
    adapter_directory.mkdir()
    link = tmp_path / "adapter-link"
    try:
        link.symlink_to(adapter_directory, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory symlink creation is unavailable on this Windows account")
    with pytest.raises(_Blocked) as blocked:
        _load_mintpy_sbas_reference(descriptor, "reference", tmp_path, link)
    assert blocked.value.code == "COMPARISON_PATH_UNSAFE"

    product = Path(descriptor["product_directory"])
    mask_path = product / "maskTempCoh.h5"
    with h5py.File(mask_path, "r+") as handle:
        handle["mask"][0, 0] = 3
    receipt_path = product / descriptor["receipt_file"]
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    descriptor["mask_sha256"] = receipt["mask_sha256"] = _sha(mask_path.read_bytes())
    descriptor["receipt_sha256"] = _sha(_write_json(receipt_path, receipt))
    with pytest.raises(_Blocked) as invalid_product:
        _load_mintpy_sbas_reference(descriptor, "reference", tmp_path, adapter_directory)
    assert invalid_product.value.code == "COMPARISON_PRODUCT_INVALID"
    assert list(adapter_directory.iterdir()) == []


def test_mintpy_reference_adapter_blocks_changed_hdf5_bytes(tmp_path):
    native_request = _sbas_request(tmp_path)
    request = _read_json(native_request)
    request["reference"] = _mintpy_reference(tmp_path, request["candidate"])
    timeseries = Path(request["reference"]["product_directory"]) / "timeseries.h5"
    timeseries.write_bytes(timeseries.read_bytes() + b"tampered")
    _write_json(native_request, request)

    result = run_comparison_request(native_request, tmp_path / "reports")

    assert result["report"]["decision"] == "BLOCKED"
    assert result["report"]["reason_codes"] == ["COMPARISON_HASH_MISMATCH"]


def test_sbas_final_products_rebase_to_frozen_pixel_and_exact_epoch(tmp_path):
    request = _sbas_request(tmp_path)
    result = run_comparison_request(request, tmp_path / "reports")
    report = result["report"]
    assert report["decision"] == "NUMERICAL_PASS", report
    assert report["support"]["common_pixel_count"] == 4
    assert report["scope"]["spatial_reference_operation"] == "rebase both products to the frozen common pixel"
    assert report["product_references"]["candidate"]["pixel"] == [0, 0]
    assert report["product_references"]["reference"]["pixel"] == [0, 1]
    assert report["metrics"]["displacement_mm"]["max_absolute"] == pytest.approx(0., abs=1e-8)
    assert read_comparison_report(result["path"])["decision"] == "NUMERICAL_PASS"


def test_sbas_final_product_numerical_error_is_fail(tmp_path):
    request = _sbas_request(tmp_path, perturb=True)
    result = run_comparison_request(request, tmp_path / "reports")
    assert result["report"]["decision"] == "NUMERICAL_FAIL"
    assert result["report"]["metrics"]["displacement_mm"]["max_absolute"] > 1.


def test_sbas_exact_time_mismatch_is_persisted_as_blocked(tmp_path):
    instants = ["2020-01-01T00:00:00Z", "2020-01-02T00:01:00Z", "2020-01-03T00:00:00Z"]
    request = _sbas_request(tmp_path, reference_instants=instants)
    result = run_comparison_request(request, tmp_path / "reports")
    assert result["report"]["decision"] == "BLOCKED"
    assert result["report"]["reason_codes"] == ["COMPARISON_TIME_MISMATCH"]


def test_sbas_product_tampering_is_persisted_as_blocked(tmp_path):
    request = _sbas_request(tmp_path)
    spec = _read_json(request)
    product_path = Path(spec["candidate"]["job_directory"]) / "output" / "sbas" / "native_sbas.h5"
    product_path.write_bytes(product_path.read_bytes() + b"tamper")
    result = run_comparison_request(request, tmp_path / "reports")
    assert result["report"]["decision"] == "BLOCKED"
    assert result["report"]["reason_codes"] == ["COMPARISON_COMPLETION_INVALID"]


@pytest.mark.parametrize(("change", "reason"), [
    ("time", "COMPARISON_TIME_MISMATCH"),
    ("grid", "COMPARISON_GRID_MISMATCH"),
    ("sign", "COMPARISON_SIGN_MISMATCH"),
    ("datum", "COMPARISON_COMPONENT_DATUM_MISMATCH"),
])
def test_incompatible_product_contracts_create_inspectable_blocked_reports(tmp_path, change, reason):
    reference_options = {}
    if change == "time":
        reference_options["instants"] = ["2020-01-01T03:00:00.000000Z", "2020-02-01T04:00:00.000000Z",
            "2020-03-01T03:00:00.000000Z", "2020-04-01T03:00:00.000000Z"]
    elif change == "grid":
        reference_options["grid_id"] = "f" * 64
    elif change == "sign":
        reference_options["sign"] = "away_from_satellite"
    else:
        reference_options["component_datum"] = "different datum"
    request = _request(tmp_path, reference_options=reference_options)
    result = run_comparison_request(request, tmp_path / "reports")
    assert result["report"]["decision"] == "BLOCKED"
    assert reason in result["report"]["reason_codes"]
    assert read_comparison_report(result["path"])["reason_codes"] == result["report"]["reason_codes"]


@pytest.mark.parametrize("target", ["product", "receipt", "contract", "geometry", "job_result", "pipeline_receipt"])
def test_tampered_job_artifact_creates_blocked_report(tmp_path, target):
    request = _request(tmp_path)
    product_dir = tmp_path / "jobs" / "candidate" / "output" / "ps"
    paths = {
        "product": product_dir / "result.h5",
        "receipt": product_dir / "run_state.json",
        "contract": product_dir / "geometry_time_contract.json",
        "geometry": product_dir / "geometry.bin",
        "job_result": tmp_path / "jobs" / "candidate" / "result.json",
        "pipeline_receipt": tmp_path / "jobs" / "candidate" / "output" / "job.json",
    }
    path = paths[target]
    path.write_bytes(path.read_bytes() + b"tamper")
    result = run_comparison_request(request, tmp_path / "reports")
    assert result["report"]["decision"] == "BLOCKED"
    expected = "COMPARISON_JSON_INVALID" if target == "job_result" else "COMPARISON_COMPLETION_INVALID"
    assert result["report"]["reason_codes"] == [expected]


@pytest.mark.parametrize("target", ["result", "receipt", "contract", "geometry"])
def test_tampered_independent_reference_artifact_creates_blocked_report(tmp_path, target):
    request = _request(tmp_path)
    reference_dir = tmp_path / "independent" / "reference"
    paths = {"result": reference_dir / "result.h5", "receipt": reference_dir / "reference_receipt.json",
             "contract": reference_dir / "geometry_time_contract.json", "geometry": reference_dir / "geometry.bin"}
    path = paths[target]
    path.write_bytes(path.read_bytes() + b"tamper")
    result = run_comparison_request(request, tmp_path / "reports")
    assert result["report"]["decision"] == "BLOCKED"
    assert result["report"]["reason_codes"][0] in {"COMPARISON_HASH_MISMATCH", "COMPARISON_JSON_INVALID"}


def test_missing_frozen_support_is_blocked_and_bound_to_the_plan(tmp_path):
    request = _request(tmp_path)
    spec = json.loads(request.read_text(encoding="utf-8"))
    spec["plan"]["point_ids"][-1] = "999"
    _write_json(request, spec)
    result = run_comparison_request(request, tmp_path / "reports")
    assert result["report"]["decision"] == "BLOCKED"
    assert result["report"]["reason_codes"] == ["COMPARISON_SUPPORT_MISMATCH"]
    assert result["report"]["candidate"]["data_sha256"] == spec["candidate"]["data_sha256"]
    assert result["report"]["plan"]["declared"]["point_ids"][-1] == "999"


def test_gnss_profile_without_a_verified_manifest_persists_blocked_report(tmp_path):
    request = _request(tmp_path, profile="GNSS_RELATIVE_LOS/1")
    spec = json.loads(request.read_text(encoding="utf-8"))
    spec["quality_manifest"] = {"path": "missing-manifest.json", "sha256": "0" * 64}
    _write_json(request, spec)
    result = run_comparison_request(request, tmp_path / "reports")
    assert result["report"]["decision"] == "BLOCKED"
    assert "COMPARISON_INPUT_UNAVAILABLE" in result["report"]["reason_codes"]


def test_gnss_profile_reuses_quality_evaluator_but_withholds_unbound_engine_pass(tmp_path):
    from test_quality_scientific import write_quality_case

    manifest = write_quality_case(tmp_path / "quality")
    request = tmp_path / "gnss-request.json"
    _write_json(request, {"schema_version": "insar-comparison-request/1",
        "profile": "GNSS_RELATIVE_LOS/1",
        "quality_manifest": {"path": "quality/manifest.json", "sha256": _sha(manifest.read_bytes())}})
    result = run_comparison_request(request, tmp_path / "reports")
    assert result["report"]["quality_assessment"]["scientific_decision"] == "PASS"
    assert result["report"]["decision"] == "BLOCKED"
    assert "ENGINE_HASH_NOT_VERIFIED" in result["report"]["reason_codes"]
    assert result["report"]["reference"]["controls_document_sha256"]
    assert read_comparison_report(result["path"])["decision"] == "BLOCKED"


def test_gnss_profile_accepts_a_quality_manifest_bound_engine_artifact(tmp_path):
    from test_quality_scientific import quality_documents, write_quality_case

    documents, artifacts = quality_documents()
    engine_payload = b"synthetic engine build identity; test only"
    engine_sha256 = _sha(engine_payload)
    artifacts["synthetic-engine"] = engine_payload
    documents["sar"]["schema_version"] = "insar-relative-los/2"
    documents["sar"]["processor"].update(engine_sha256=engine_sha256, engine_source_id="synthetic-engine")
    manifest = write_quality_case(tmp_path / "quality", documents, artifacts)
    request = tmp_path / "gnss-request.json"
    _write_json(request, {"schema_version": "insar-comparison-request/1",
        "profile": "GNSS_RELATIVE_LOS/1",
        "quality_manifest": {"path": "quality/manifest.json", "sha256": _sha(manifest.read_bytes())}})
    result = run_comparison_request(request, tmp_path / "reports")
    assert result["report"]["quality_assessment"]["scientific_decision"] == "PASS"
    assert result["report"]["decision"] == "PASS"
    assert result["report"]["engine_hashes"] == {
        "candidate": engine_sha256, "binding": "QUALITY_MANIFEST_ARTIFACT"}
    assert read_comparison_report(result["path"])["decision"] == "PASS"


def test_gnss_profile_blocks_if_manifest_engine_artifact_changes(tmp_path):
    from test_quality_scientific import quality_documents, write_quality_case

    documents, artifacts = quality_documents()
    engine_payload = b"synthetic engine build identity; test only"
    engine_sha256 = _sha(engine_payload)
    artifacts["synthetic-engine"] = engine_payload
    documents["sar"]["schema_version"] = "insar-relative-los/2"
    documents["sar"]["processor"].update(engine_sha256=engine_sha256, engine_source_id="synthetic-engine")
    manifest = write_quality_case(tmp_path / "quality", documents, artifacts)
    (manifest.parent / "synthetic-engine.txt").write_bytes(engine_payload + b" changed")
    request = tmp_path / "gnss-request.json"
    _write_json(request, {"schema_version": "insar-comparison-request/1",
        "profile": "GNSS_RELATIVE_LOS/1",
        "quality_manifest": {"path": "quality/manifest.json", "sha256": _sha(manifest.read_bytes())}})
    result = run_comparison_request(request, tmp_path / "reports")
    assert result["report"]["decision"] == "BLOCKED"
    assert "QUALITY_EVIDENCE_CHANGED" in result["report"]["reason_codes"]


def test_threshold_policy_must_precede_candidate_job_submission(tmp_path):
    request = _request(tmp_path)
    spec = json.loads(request.read_text(encoding="utf-8"))
    spec["policy"]["frozen_at_utc"] = "2026-12-05T00:00:00Z"
    _write_json(request, spec)
    result = run_comparison_request(request, tmp_path / "reports")
    assert result["report"]["decision"] == "BLOCKED"
    assert result["report"]["reason_codes"] == ["COMPARISON_POLICY_NOT_PREREGISTERED"]


def test_report_reader_detects_content_tampering_and_output_is_create_only(tmp_path):
    request = _request(tmp_path)
    result = run_comparison_request(request, tmp_path / "reports")
    path = Path(result["path"])
    original = path.read_bytes()
    path.write_bytes(original + b" ")
    with pytest.raises(ValueError, match="COMPARISON_REPORT_HASH"):
        read_comparison_report(path)
    with pytest.raises(ValueError, match="COMPARISON_REPORT_COLLISION"):
        run_comparison_request(request, tmp_path / "reports")
    assert path.read_bytes() == original + b" "
