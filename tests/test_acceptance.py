"""Qualification mechanism contract tests.

All arrays and provenance declarations in this test file are synthetic fixtures.
Positive contract cases exercise declared-real metadata handling; they are not
evidence of an actual real-scene or Windows scientific validation.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from unittest import mock

import h5py
import numpy as np
import pytest

from isce2_s1 import acceptance as a
from isce2_s1.errors import CancelledError, ProcessingError


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False)+"\n")


def descriptor(path):
    return {"path": path.name, "sha256": a.sha256_file(path)}


def engine(platform="linux", native_hash=None):
    body = {"schema_version": "1.0", "algorithm": "sha256-canonical-json-v1",
            "files": {"test_fixture_only.py": hashlib.sha256(b"synthetic contract fixture").hexdigest()},
            "runtime": {"python": "test-fixture"}, "platform": platform,
            "machine": "AMD64" if platform == "win32" else "x86_64", "frozen_container": None}
    if native_hash:
        body["files"]["lib/isce2_s1_native.dll"] = native_hash
    return {**body, "sha256": a._digest(body)}


@pytest.fixture
def contract(tmp_path, monkeypatch):
    run = tmp_path/"run"; evidence = tmp_path/"evidence"
    run.mkdir(); evidence.mkdir()
    source = tmp_path/"synthetic_input.raw"; source.write_bytes(b"SYNTHETIC TEST INPUT ONLY")
    fp = engine()
    monkeypatch.setattr(a, "engine_fingerprint", lambda *args, **kwargs: deepcopy(fp))
    y, x = np.mgrid[:30, :40]
    signal = np.exp(1j*(.04*y+.08*x)).astype(np.complex64)
    mask = np.ones(signal.shape, bool)
    np.save(run/"candidate.npy", signal)
    np.save(run/"candidate_mask.npy", mask)
    np.save(evidence/"reference.npy", signal)
    np.save(evidence/"reference_mask.npy", mask)
    policy = {"schema_version": "1.0", "kind": "ISCE2_S1_QUALIFICATION_POLICY", "policy_id": "synthetic-contract-test-only",
        "created_utc": "2000-01-01T00:00:00+00:00",
        "scope": {"sensor": "Sentinel-1", "product_type": "SLC", "mode": "IW", "swaths": ["IW2"], "polarizations": ["VV"]},
        "reference_engine": {"name": "ISCE2", "revision": a.PINNED_ISCE2},
        "capabilities": {"interferogram": {"quantity": "complex", "processing_stage": "flattened_interferogram",
            "artifact_patterns": ["candidate.npy"], "limits": {"min_compared_samples": 100,
                "min_overlap_fraction": .98, "max_invalid_fraction": 0., "max_extra_support_fraction": 0.,
                "max_phase_rmse_rad": .02, "max_abs_phase_bias_rad": .02, "min_complex_correlation": .99,
                "max_relative_amplitude_rmse": .02}}},
        "windows_required_tests": ["contract.NativeTests.test_native"]}
    policy_path = tmp_path/"policy.json"; dump(policy_path, policy)
    request = a.prepare_qualification(policy_path, ["interferogram"])
    record = {"schema_version": "1.0", "status": "COMPLETED", "engine": {"name": "isce2-s1", "version": "contract-test"},
        "engine_fingerprint": fp, "qualification_request": request,
        "config": {"swath": "IW2", "polarization": "VV"}, "swath": "IW2", "polarization": "VV",
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "inputs": [{"path": str(source), "size": source.stat().st_size, "sha256": a.sha256_file(source)}],
        "artifacts": {p.name: {"sha256": a.sha256_file(p), "bytes": p.stat().st_size} for p in run.glob("*.npy")},
        "scientific_acceptance": False, "scientific_readiness": "NOT_VALIDATED"}
    provenance = {"reference_engine": policy["reference_engine"], "input_sha256": a.input_fingerprint(record),
                  "data_kind": "real_scene", "producer": "SIMULATED METADATA FOR UNIT TEST ONLY",
                  "command_or_workflow": "synthetic contract fixture, never an actual oracle"}
    provenance_path = evidence/"provenance.json"; dump(provenance_path, provenance)
    case = {"capability": "interferogram", "quantity": "complex", "processing_stage": "flattened_interferogram", "grid_id": "synthetic-contract-grid",
            "reference": descriptor(evidence/"reference.npy"), "reference_mask": descriptor(evidence/"reference_mask.npy"),
            "candidate": {"run_artifact": "candidate.npy", "sha256": record["artifacts"]["candidate.npy"]["sha256"]},
            "candidate_mask": {"run_artifact": "candidate_mask.npy", "sha256": record["artifacts"]["candidate_mask.npy"]["sha256"]}}
    body = {"schema_version": "1.0", "kind": "ISCE2_S1_QUALIFICATION_EVIDENCE", "data_kind": "real_scene",
            "created_utc": datetime.now(timezone.utc).isoformat(), "reference_engine": policy["reference_engine"],
            "run_sha256": a.run_fingerprint(record), "input_sha256": a.input_fingerprint(record),
            "engine_sha256": fp["sha256"], "policy_sha256": request["policy_sha256"],
            "reference_provenance": descriptor(provenance_path), "comparisons": [case]}
    evidence_path = evidence/"evidence.json"; dump(evidence_path, body)
    dump(run/"manifest.json", record)
    return {"run": run, "root": evidence, "record": record, "policy": policy, "policy_path": policy_path,
            "body": body, "evidence_path": evidence_path, "fp": fp}


def evaluate(c, **options):
    return a.evaluate_acceptance(c["record"], c["evidence_path"], policy_path=c["policy_path"], run_directory=c["run"],
                                 require_windows_execution=options.pop("require_windows_execution", False), **options)


def resave(c):
    dump(c["evidence_path"], c["body"])


def codes(report):
    return {reason["code"] for reason in report["reasons"]}


def test_declared_contract_qualifies_only_bound_outputs_not_full_isce2(contract):
    result = evaluate(contract)
    assert result["scientific_acceptance"] is True
    assert result["qualified_scope"]["capabilities"] == ["interferogram"]
    assert result["qualified_scope"]["outputs"] == {"interferogram": ["candidate.npy"]}
    assert result["windows_execution"]["qualified"] is False
    assert result["full_isce2_equivalence"] is False
    assert result["reference_authenticity"] == "declared_not_independently_attested"
    assert result["physical_accuracy_independently_established"] is False
    case = result["capabilities"]["interferogram"]["cases"][0]
    assert case["metrics"]["phase_rmse_rad"] == 0
    assert case["metrics"]["compared_samples"] == 1200


def test_runtime_windows_is_an_independent_required_gate(contract):
    result = evaluate(contract, require_windows_execution=True)
    assert result["scientific_acceptance"] is False
    assert result["capabilities"]["interferogram"]["qualified"] is True
    assert "WINDOWS_EXECUTION_MISSING" in codes(result)


def test_boolean_pass_report_cannot_qualify(contract):
    dump(contract["evidence_path"], {"passed": True, "scientific_acceptance": True, "platform": "Windows"})
    result = evaluate(contract)
    assert not result["scientific_acceptance"]
    assert "QUALIFICATION_EVIDENCE_SCHEMA" in codes(result)


def test_synthetic_evidence_never_qualifies_real_scene_scope(contract):
    contract["body"]["data_kind"] = "synthetic_test_only"; resave(contract)
    result = evaluate(contract)
    assert not result["scientific_acceptance"]
    assert "SYNTHETIC_EVIDENCE_NOT_SCIENCE" in codes(result)


@pytest.mark.parametrize("field", ["run_sha256", "engine_sha256", "input_sha256", "policy_sha256"])
def test_every_immutable_binding_is_required(contract, field):
    contract["body"][field] = "f"*64; resave(contract)
    result = evaluate(contract)
    assert "QUALIFICATION_BINDING_MISMATCH" in codes(result)
    assert not result["scientific_acceptance"]


def test_policy_cannot_be_selected_or_relaxed_after_run(contract):
    contract["policy"]["capabilities"]["interferogram"]["limits"]["max_phase_rmse_rad"] = 10.
    dump(contract["policy_path"], contract["policy"])
    result = evaluate(contract)
    assert "QUALIFICATION_POLICY_NOT_PRERECORDED" in codes(result)


def test_policy_limits_and_capability_scope_must_be_complete(contract):
    del contract["policy"]["capabilities"]["interferogram"]["limits"]["max_relative_amplitude_rmse"]
    dump(contract["policy_path"], contract["policy"])
    with pytest.raises(ProcessingError, match="QUALIFICATION_POLICY_LIMITS"):
        a.prepare_qualification(contract["policy_path"], ["interferogram"])
    with pytest.raises(ProcessingError):
        a.prepare_qualification(contract["policy_path"], ["full_ISCE2"])


def test_numerical_values_are_recomputed_ignoring_passed_flags(contract):
    c = contract
    signal = np.load(c["run"]/"candidate.npy")*np.exp(.2j)
    np.save(c["run"]/"candidate.npy", signal)
    c["record"]["artifacts"]["candidate.npy"] = {"sha256": a.sha256_file(c["run"]/"candidate.npy"), "bytes": (c["run"]/"candidate.npy").stat().st_size}
    c["body"]["comparisons"][0]["candidate"]["sha256"] = c["record"]["artifacts"]["candidate.npy"]["sha256"]
    c["body"]["run_sha256"] = a.run_fingerprint(c["record"])
    c["body"].update(passed=True, numerical_gate_passed=True, phase_rmse_rad=0)
    resave(c)
    result = evaluate(c)
    assert not result["scientific_acceptance"]
    assert "QUALIFICATION_NUMERICAL_LIMIT_FAILED" in codes(result)
    assert result["capabilities"]["interferogram"]["cases"][0]["metrics"]["phase_rmse_rad"] > .19


@pytest.mark.parametrize("location", ["run", "root"])
def test_array_tampering_is_detected(contract, location):
    name = "candidate.npy" if location == "run" else "reference.npy"
    with (contract[location]/name).open("ab") as stream:
        stream.write(b"tampering")
    result = evaluate(contract)
    assert not result["scientific_acceptance"]
    assert "EVIDENCE_HASH_MISMATCH" in codes(result)


def test_actual_output_inventory_prevents_substituting_a_new_candidate(contract):
    contract["body"]["comparisons"][0]["candidate"]["sha256"] = "f"*64
    resave(contract)
    assert "CANDIDATE_NOT_RUN_BOUND" in codes(evaluate(contract))


def test_matching_only_one_output_cannot_qualify_a_whole_selected_stack(contract):
    c = contract
    np.save(c["run"]/"candidate_second.npy", np.ones((30,40), np.complex64))
    c["record"]["artifacts"]["candidate_second.npy"] = {"sha256": a.sha256_file(c["run"]/"candidate_second.npy"), "bytes": (c["run"]/"candidate_second.npy").stat().st_size}
    c["policy"]["capabilities"]["interferogram"]["artifact_patterns"] = ["candidate*.npy"]
    dump(c["policy_path"], c["policy"])
    c["record"]["qualification_request"] = a.prepare_qualification(c["policy_path"], ["interferogram"])
    c["body"]["policy_sha256"] = c["record"]["qualification_request"]["policy_sha256"]
    c["body"]["run_sha256"] = a.run_fingerprint(c["record"])
    c["body"]["created_utc"] = datetime.now(timezone.utc).isoformat()
    resave(c)
    assert "QUALIFICATION_SCOPE_INCOMPLETE" in codes(evaluate(c))


def test_reference_path_cannot_escape_evidence_directory(contract):
    contract["body"]["comparisons"][0]["reference"]["path"] = "../run/candidate.npy"; resave(contract)
    assert "QUALIFICATION_PATH" in codes(evaluate(contract))


def test_failed_run_cannot_be_qualified(contract):
    contract["record"]["status"] = "FAILED"
    assert "RUN_NOT_COMPLETED" in codes(evaluate(contract))


def test_changed_runtime_fingerprint_is_rejected(contract, monkeypatch):
    monkeypatch.setattr(a, "engine_fingerprint", lambda: engine("different-platform"))
    assert "ENGINE_FINGERPRINT_MISMATCH" in codes(evaluate(contract))


def test_cancellation_is_not_converted_to_a_failed_science_report(contract):
    with pytest.raises(CancelledError):
        evaluate(contract, cancelled=lambda: True)


def test_memmaps_are_closed_even_when_comparison_fails(contract, monkeypatch):
    original = np.load; opened = []
    def load(*args, **kwargs):
        value = original(*args, **kwargs); opened.append(value); return value
    monkeypatch.setattr(np, "load", load)
    # A malformed mask is a failure after multiple arrays have been opened.
    mask = contract["root"]/"reference_mask.npy"
    np.save(mask, np.ones((2,2),bool))
    contract["body"]["comparisons"][0]["reference_mask"] = descriptor(mask)
    resave(contract)
    result = evaluate(contract)
    assert "EVIDENCE_ARRAY_SHAPE" in codes(result)
    assert opened and all(value._mmap.closed for value in opened)


def test_standalone_qualification_is_sidecar_and_keeps_run_identity(contract):
    c = contract
    manifest = c["run"] / "manifest.json"
    before_bytes = manifest.read_bytes()
    before = a.run_fingerprint(c["record"])
    result = a.apply_qualification(c["run"], policy_path=c["policy_path"], evidence_path=c["evidence_path"], require_windows_execution=False)
    assert result["scientific_acceptance"] is True
    assert result["run_sha256"] == before
    assert manifest.read_bytes() == before_bytes
    assert any((c["run"].parent / "qualification-reports").glob("report-*.json"))
    again = a.apply_qualification(c["run"], policy_path=c["policy_path"], evidence_path=c["evidence_path"], require_windows_execution=False)
    assert again["run_sha256"] == before
    assert manifest.read_bytes() == before_bytes


def test_post_run_qualification_sidecar_preserves_manifest_bytes(contract):
    c = contract
    manifest = c["run"] / "manifest.json"
    before = manifest.read_bytes()
    before_sha = a.sha256_file(manifest)
    receipt = c["run"].parent / "native-job.json"
    receipt.write_text('{"state":"COMPLETED"}\n', encoding="utf-8")
    receipt_before = receipt.read_bytes()
    result = a.apply_qualification_sidecar(c["run"], policy_path=c["policy_path"],
        evidence_path=c["evidence_path"], source_receipt_path=receipt, require_windows_execution=False)
    assert result["report"]["scientific_acceptance"] is True
    assert result["report"]["lineage"]["source_manifest_sha256"] == before_sha
    assert result["report"]["lineage"]["source_job_receipt_sha256"] == a.sha256_file(receipt)
    assert manifest.read_bytes() == before
    assert receipt.read_bytes() == receipt_before
    assert Path(result["sidecar_path"]).is_file()
    assert a.sha256_file(result["sidecar_path"]) == result["sidecar_sha256"]


def hdf5_contract(c):
    reference = np.stack([np.arange(1200).reshape(30,40)*.01, np.arange(1200).reshape(30,40)*.02]).astype(np.float32)
    labels = np.ones(reference.shape, np.uint32)
    for folder, name in [(c["run"],"stack.h5"),(c["root"],"reference.h5")]:
        with h5py.File(folder/name,"w") as file:
            file["unwrapPhase"] = reference
            file["connectComponent"] = labels
    c["record"]["artifacts"]["stack.h5"] = {"sha256": a.sha256_file(c["run"]/"stack.h5"), "bytes": (c["run"]/"stack.h5").stat().st_size}
    c["policy"]["capabilities"] = {"unwrapping": {"quantity":"radians", "processing_stage":"unwrapped_phase",
        "phase_or_displacement_datum":"explicit-test-component-anchor",
        "hdf5_datasets":[{"artifact_pattern":"stack.h5","dataset":"unwrapPhase","indices":"all"}],
        "limits":{"min_compared_samples":100,"min_overlap_fraction":.98,"max_invalid_fraction":0.,
                  "max_extra_support_fraction":0.,"max_rmse":.01,"max_abs_bias":.01,"max_error":.02}}}
    dump(c["policy_path"],c["policy"])
    c["record"]["qualification_request"] = a.prepare_qualification(c["policy_path"],["unwrapping"])
    c["body"]["comparisons"] = []
    for index in range(2):
        c["body"]["comparisons"].append({"capability":"unwrapping","quantity":"radians","processing_stage":"unwrapped_phase",
            "grid_id":"synthetic-grid","phase_or_displacement_datum":"explicit-test-component-anchor",
            "reference":{**descriptor(c["root"]/"reference.h5"),"dataset":"unwrapPhase","index":index},
            "reference_mask":{**descriptor(c["root"]/"reference.h5"),"dataset":"connectComponent","index":index},
            "candidate":{"run_artifact":"stack.h5","sha256":c["record"]["artifacts"]["stack.h5"]["sha256"],"dataset":"unwrapPhase","index":index},
            "candidate_mask":{"run_artifact":"stack.h5","sha256":c["record"]["artifacts"]["stack.h5"]["sha256"],"dataset":"connectComponent","index":index}})
    c["body"].update(run_sha256=a.run_fingerprint(c["record"]),policy_sha256=c["record"]["qualification_request"]["policy_sha256"],created_utc=datetime.now(timezone.utc).isoformat())
    resave(c)


def test_hdf5_qualification_binds_every_selected_plane_and_hashes_file_once(contract, monkeypatch):
    c = contract; hdf5_contract(c)
    original = a.sha256_file; calls = []
    def hash_file(path, **kwargs):
        calls.append(str(path)); return original(path, **kwargs)
    monkeypatch.setattr(a,"sha256_file",hash_file)
    result = evaluate(c)
    assert result["scientific_acceptance"] is True
    assert result["qualified_scope"]["outputs"]["unwrapping"] == ["stack.h5::unwrapPhase[0]","stack.h5::unwrapPhase[1]"]
    assert calls.count(str(c["run"]/"stack.h5")) == 1
    assert calls.count(str(c["root"]/"reference.h5")) == 1
    c["body"]["comparisons"].pop(); resave(c)
    assert "QUALIFICATION_SCOPE_INCOMPLETE" in codes(evaluate(c))


def test_hdf5_external_links_cannot_hide_unhashed_data(contract):
    c = contract; hdf5_contract(c)
    path = c["root"]/"reference.h5"
    with h5py.File(path,"a") as file:
        del file["unwrapPhase"]
        file["unwrapPhase"] = h5py.ExternalLink("../run/stack.h5","unwrapPhase")
    digest = a.sha256_file(path)
    for case in c["body"]["comparisons"]:
        case["reference"]["sha256"] = digest
        case["reference_mask"]["sha256"] = digest
    resave(c)
    assert "EVIDENCE_HDF5_LINK" in codes(evaluate(c))


def test_scalar_cycle_or_datum_change_is_not_removed_to_make_gate_pass(contract):
    c = contract; hdf5_contract(c)
    path = c["run"]/"stack.h5"
    with h5py.File(path,"a") as file:
        file["unwrapPhase"][0] += np.float32(2*np.pi)
    c["record"]["artifacts"]["stack.h5"]["sha256"] = a.sha256_file(path)
    for case in c["body"]["comparisons"]:
        case["candidate"]["sha256"] = c["record"]["artifacts"]["stack.h5"]["sha256"]
        case["candidate_mask"]["sha256"] = c["record"]["artifacts"]["stack.h5"]["sha256"]
    c["body"]["run_sha256"] = a.run_fingerprint(c["record"]); resave(c)
    result = evaluate(c)
    assert "QUALIFICATION_NUMERICAL_LIMIT_FAILED" in codes(result)
    assert result["capabilities"]["unwrapping"]["cases"][0]["metrics"]["rmse"] > 6


def test_metric_reads_are_bounded_to_256_rows():
    class Rows:
        def __init__(self, data):
            self.data=data;self.shape=data.shape;self.dtype=data.dtype;self.ndim=data.ndim;self.reads=[]
        def __getitem__(self,key):
            out=self.data[key];self.reads.append(out.shape[0]);return out
    reference=Rows(np.ones((1000,7),np.complex64)); candidate=Rows(np.ones((1000,7),np.complex64))
    mask=Rows(np.ones((1000,7),bool))
    result=a._metrics(reference,candidate,mask,mask,"complex")
    assert result["compared_samples"]==7000
    assert max(reference.reads+candidate.reads+mask.reads)<=256


def test_metric_chunks_shrink_for_full_radar_range_width():
    class WideRows:
        def __init__(self, dtype):
            self.shape=(17,32768);self.dtype=np.dtype(dtype);self.ndim=2;self.reads=[]
        def __getitem__(self,key):
            size=min(key.stop,self.shape[0])-key.start
            assert size<=8
            self.reads.append(size)
            return np.ones((size,self.shape[1]),self.dtype)
    reference=WideRows(np.complex64);candidate=WideRows(np.complex64);mask=WideRows(bool)
    result=a._metrics(reference,candidate,mask,mask,"complex")
    assert result["compared_samples"]==17*32768
    assert reference.reads==[8,8,1]


def test_metric_rejects_one_row_beyond_memory_bound_before_reading():
    class TooWide:
        shape=(1,262145);dtype=np.dtype(np.complex64);ndim=2
        def __getitem__(self,key):
            raise AssertionError("The memory guard must precede allocation/read")
    reference=TooWide();mask=TooWide();mask.dtype=np.dtype(bool)
    with pytest.raises(ProcessingError,match="EVIDENCE_ROW_TOO_WIDE"):
        a._metrics(reference,reference,mask,mask,"complex")


def test_fingerprint_tracks_code_native_bytes_and_raw_dependencies(tmp_path):
    (tmp_path/"lib").mkdir();(tmp_path/"processor.py").write_text("value=1\n")
    (tmp_path/"lib"/"native.so").write_bytes(b"synthetic binary hash specimen")
    first=a.engine_fingerprint(tmp_path)
    assert {"bpack","bitstruct"} <= set(first["runtime"])
    (tmp_path/"processor.py").write_text("value=2\n")
    assert a.engine_fingerprint(tmp_path)["sha256"]!=first["sha256"]
    second=a.engine_fingerprint(tmp_path)
    (tmp_path/"lib"/"native.so").write_bytes(b"different binary hash specimen")
    assert a.engine_fingerprint(tmp_path)["sha256"]!=second["sha256"]


def test_frozen_fingerprint_binds_actual_executable_and_external_pyz(tmp_path, monkeypatch):
    package=tmp_path/"isce2_s1";package.mkdir();(package/"lib").mkdir()
    (package/"lib"/"native.dll").write_bytes(b"test specimen")
    exe=tmp_path/"host.exe";exe.write_bytes(b"frozen bytecode container 1")
    pyz=tmp_path/"application.pyz";pyz.write_bytes(b"external bytecode 1")
    monkeypatch.setattr(sys,"frozen",True,raising=False)
    monkeypatch.setattr(sys,"_MEIPASS",str(tmp_path),raising=False)
    monkeypatch.setattr(sys,"executable",str(exe))
    first=a.engine_fingerprint(package)
    assert "@frozen/executable" in first["files"]
    assert "@frozen/pyz/application.pyz" in first["files"]
    exe.write_bytes(b"frozen bytecode container 2")
    assert a.engine_fingerprint(package)["sha256"]!=first["sha256"]
    second=a.engine_fingerprint(package);pyz.write_bytes(b"external bytecode 2")
    assert a.engine_fingerprint(package)["sha256"]!=second["sha256"]


def test_windows_collector_refuses_to_manufacture_execution_on_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(sys,"platform","linux")
    monkeypatch.setattr(a.platform,"system",lambda:"Linux")
    with pytest.raises(ProcessingError,match="WINDOWS_RUNTIME_REQUIRED"):
        a.record_windows_execution(tmp_path/"windows",tmp_path/"tests.xml")
    assert not (tmp_path/"windows").exists()


def analytic_runtime_outputs():
    """Known synthetic identities for receipt parser tests, not execution proof."""
    y,x=np.mgrid[:32,:40]
    return {"orbit_positions":np.array([[7000002.5,9375.,25.],[7000005.,18750.,50.]]),
            "orbit_velocities":np.array([[2.,7500.,20.]]*2),
            "sinc_samples":np.exp(1j*(2.5*np.array([9.3,18.2])+.03*np.array([11.4,17.1]))).astype(np.complex64),
            "sinc_valid":np.ones(2,bool),"icu_phase":(.17*y+.13*x+.2).astype(np.float32),
            "icu_components":np.ones(y.shape,np.uint32),"icu_cuts":np.zeros(y.shape,bool),
            "huffman_samples":np.arange(8,dtype=np.uint8),"huffman_used_bits":np.array([26],np.uint32),
            "backprojection_samples":np.array([np.exp(.37j)],np.complex64),
            "backprojection_valid":np.ones(1,bool),"backprojection_pulse_count":np.array([3],np.uint32),
            "antenna_backprojection_samples":np.array([np.exp(.37j)],np.complex64),
            "antenna_backprojection_valid":np.ones(1,bool),
            "antenna_backprojection_pulse_count":np.array([3],np.uint32),
            "antenna_backprojection_normalization":np.array([5.98],float)}


def test_windows_probe_values_recomputed_not_boolean():
    arrays=analytic_runtime_outputs()
    assert a._check_windows_probe(arrays)["icu_phase_max_error_rad"]<5e-6
    arrays["icu_phase"]+=1
    with pytest.raises(ProcessingError,match="WINDOWS_NUMERICAL_PROBE_FAILED"):
        a._check_windows_probe(arrays)


@pytest.mark.parametrize("name,value",[("huffman_samples",np.zeros(8,np.uint8)),
    ("huffman_used_bits",np.array([25],np.uint32)),
    ("backprojection_samples",np.array([1j],np.complex64)),
    ("backprojection_pulse_count",np.array([2],np.uint32)),
    ("antenna_backprojection_samples",np.array([1j],np.complex64)),
    ("antenna_backprojection_normalization",np.array([1.],float))])
def test_raw_runtime_probe_rechecks_each_native_numeric_result(name,value):
    arrays=analytic_runtime_outputs();arrays[name]=value
    with pytest.raises(ProcessingError,match="WINDOWS_NUMERICAL_PROBE_FAILED"):
        a._check_windows_probe(arrays)


def test_actual_raw_probe_executes_current_native_build_without_claiming_windows():
    from isce2_s1 import _native
    try:
        native=_native.select_backend("native")
    except ProcessingError:
        pytest.skip("Native build is not available in this source-only environment")
    if not hasattr(native,"s1_huffman_decode") or not hasattr(native,"s1_backproject"):
        pytest.skip("Native build does not contain the RAW C ABI")
    arrays=analytic_runtime_outputs()
    arrays.update(a._execute_raw_runtime_probe())
    metrics=a._check_windows_probe(arrays)
    assert metrics["huffman_symbol_errors"]==0
    assert metrics["backprojection_max_complex_error"]<2e-6


def test_junit_actual_cases_failures_and_required_tests(tmp_path):
    path=tmp_path/"tests.xml"
    path.write_text('<testsuite tests="999" failures="0"><testcase classname="contract.NativeTests" name="test_native"/></testsuite>')
    assert a._junit(path,["contract.NativeTests.test_native"])==1
    with pytest.raises(ProcessingError,match="WINDOWS_TESTS_MISSING"):
        a._junit(path,["contract.NativeTests.not_run"])
    path.write_text('<testsuite failures="0"><testcase classname="contract.NativeTests" name="test_native"><failure>actual failure</failure></testcase></testsuite>')
    with pytest.raises(ProcessingError,match="WINDOWS_TESTS_FAILED"):
        a._junit(path,[])


def test_windows_evidence_full_contract_uses_real_pe_bytes_and_synthetic_mock_outputs(contract):
    """This verifies the receipt contract only; it never executes Windows code."""
    c=contract
    root=Path(__file__).resolve().parents[1]
    specimens=[root/'prebuilt/windows-x86_64/isce2_s1_native.dll',root/'src/isce2_s1/lib/isce2_s1_native.dll']
    binary=next((path for path in specimens if path.is_file()),None)
    if binary is None:
        pytest.skip('Windows PE artifact is not present in this source-only test environment')
    # Actual PE bytes/exports are verified. The platform and execution outputs
    # below are explicitly simulated declarations for a parser/gate unit test.
    a._pe_exports(binary)
    directory=c['root']/'windows';directory.mkdir()
    target=directory/'isce2_s1_native.dll';target.write_bytes(binary.read_bytes())
    fingerprint=engine('win32',a.sha256_file(target))
    c['fp'].clear();c['fp'].update(fingerprint)
    c['record']['engine_fingerprint']=c['fp']
    arrays=analytic_runtime_outputs()
    files={}
    for name,value in arrays.items():
        path=directory/(name+'.npy');np.save(path,value);files[name]=descriptor(path)
    junit=directory/'tests.xml'
    junit.write_text('<testsuite><testcase classname="contract.NativeTests" name="test_native"/></testsuite>')
    log=directory/'execution.jsonl'
    events=[{'event':'native_loaded','module_sha256':a.sha256_file(target)},
            {'event':'orbit_probe'},{'event':'sinc_probe'},{'event':'icu_probe'},
            {'event':'huffman_probe'},{'event':'backprojection_probe'},{'event':'antenna_backprojection_probe'},
            {'event':'completed','exit_code':0,'probe_file_hashes':{key:value['sha256'] for key,value in files.items()}}]
    log.write_text(''.join(json.dumps(event)+'\n' for event in events))
    receipt={'schema_version':'1.0','kind':'ISCE2_S1_WINDOWS_NATIVE_EXECUTION','engine_fingerprint':c['fp'],
             'environment':{'system':'Windows','sys_platform':'win32','machine':'AMD64'},
             'loaded_module':{'path':r'C:\synthetic_contract_test\isce2_s1_native.dll','sha256':a.sha256_file(target),
                              'native_version':'contract;abi=1','icu_version':'contract;abi=1;'},
             'native_library':descriptor(target),'execution_log':descriptor(log),'junit':descriptor(junit),
             'probe_arrays':files}
    receipt_path=directory/'receipt.json';dump(receipt_path,receipt)
    c['body']['windows_execution']={'path':'windows/receipt.json','sha256':a.sha256_file(receipt_path)}
    c['body']['engine_sha256']=c['fp']['sha256'];c['body']['run_sha256']=a.run_fingerprint(c['record'])
    resave(c)
    result=evaluate(c,require_windows_execution=True)
    assert result['scientific_acceptance'] is True
    assert result['windows_execution']['qualified'] is True
    # Exact same receipt with a modified numeric output cannot rely on 'passed'.
    np.save(directory/'icu_phase.npy',np.zeros((32,40),np.float32))
    assert 'EVIDENCE_HASH_MISMATCH' in codes(evaluate(c,require_windows_execution=True))


def test_raw_focus_scope_has_explicit_instrument_selection(contract):
    c=contract
    gate=c["policy"]["capabilities"].pop("interferogram")
    gate["processing_stage"]="ground_grid_focused_slc"
    c["policy"]["capabilities"]={"raw_focusing":gate}
    c["policy"]["scope"]={"sensor":"Sentinel-1","product_type":"RAW","mode":"RAW_PULSES",
                           "platforms":["S1A"],"selection":{"swath_number":10,"rx_channel":0}}
    c["policy"]["reference_engine"]={"name":"ESA_IPF","revision":"unit-test-not-real-IPF"}
    dump(c["policy_path"],c["policy"])
    c["record"].update(platform="S1A",selection={"swath_number":10,"rx_channel":0})
    c["record"]["qualification_request"]=a.prepare_qualification(c["policy_path"],["raw_focusing"])
    c["body"]["comparisons"][0].update(capability="raw_focusing",processing_stage="ground_grid_focused_slc")
    provenance=json.loads((c["root"]/"provenance.json").read_text())
    provenance["reference_engine"]=c["policy"]["reference_engine"];dump(c["root"]/"provenance.json",provenance)
    c["body"].update(reference_engine=c["policy"]["reference_engine"],reference_provenance=descriptor(c["root"]/"provenance.json"),
                      run_sha256=a.run_fingerprint(c["record"]),policy_sha256=c["record"]["qualification_request"]["policy_sha256"],
                      created_utc=datetime.now(timezone.utc).isoformat())
    resave(c)
    assert evaluate(c)["scientific_acceptance"] is True
    c["record"]["selection"]["rx_channel"]=1
    assert "QUALIFICATION_SCOPE_MISMATCH" in codes(evaluate(c))
