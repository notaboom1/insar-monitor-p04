"""Independent-source comparison tests, not whole-framework acceptance.

The numerical oracle tests use the bundled pinned Apache source snapshot.
An explicit full Git checkout remains supported. No network/compiler install
is attempted; source tests skip only when developer compiler tools are absent.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess

import numpy as np
import pytest


ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("upstream_subset_harness",ROOT/"tools/verify_upstream_subset.py")
harness=importlib.util.module_from_spec(spec)
spec.loader.exec_module(harness)


@pytest.fixture(scope="module")
def upstream():
    path=Path(os.environ.get("ISCE2_UPSTREAM_DIR",harness.BUNDLED_REFERENCE))
    if not shutil.which("cmake"):
        pytest.skip("Developer CMake prerequisite is unavailable; no compiled upstream comparison was produced")
    if not (path/"PROVENANCE.json").is_file() and not shutil.which("git"):
        pytest.skip("Git is required only for the explicitly supplied checkout verification")
    from isce2_s1 import _native
    try:
        _native.select_backend("native")
    except Exception as exc:
        pytest.skip("Native candidate build is unavailable: "+str(exc))
    harness.verified_sources(path)
    return path


@pytest.fixture(scope="module")
def report(upstream,tmp_path_factory):
    folder=harness.BUNDLED_METADATA
    metadata=folder if all((folder/info["name"]).is_file() for info in harness.DATASET.values()) else None
    return harness.run_comparison(upstream,tmp_path_factory.mktemp("pristine-isce2-reference"),s1_reader_data=metadata)


def test_pristine_numeric_oracles_and_known_differences_are_separate(report):
    assert report["engineering_checks_passed"] is True
    assert not report["failed_cases"]
    matching=[case for case in report["cases"] if case["status"]=="PASS"]
    diagnostic=[case for case in report["cases"] if case["status"]=="MEASURED_DIFFERENCE"]
    assert len(matching)>=23
    assert len(diagnostic)==6
    assert all(case["engineering_limits"] for case in matching)
    assert all(not case["engineering_limits"] for case in diagnostic)
    assert {"orbit_hermite","tops_carrier","tops_deramp","interferogram_and_flatten_sign",
            "phase_only_coherence_common_domain","weighted_coherence","complex_sinc",
            "isce2_table_sinc_compat","isce2_phase_only_coherence_compat"}==set(report["coverage"]["compared_algorithm_groups"])
    assert report["scientific_acceptance"] is False
    assert report["full_isce2_equivalence"] is False
    assert report["real_slc_interferometric_validation"] is False
    assert report["native_windows_execution_evidence"] is False


def test_true_metadata_orbit_comparison_does_not_become_a_real_slc_claim(report):
    if report["primary_metadata_dataset"] is None:
        pytest.skip("The optional pinned real metadata files were not supplied")
    assert report["primary_metadata_dataset"]["contains_slc_samples"] is False
    assert {item["swath"] for item in report["primary_metadata_dataset"]["annotations"]}=={"IW1","IW2","IW3"}
    real=[case for case in report["cases"] if case["data_kind"]=="real_metadata_only"]
    assert len(real)==29
    assert all(case["status"]=="PASS" for case in real)
    assert all(case["algorithm"] in {"tops_carrier","orbit_hermite"} for case in real)


def test_upstream_function_detects_candidate_tops_sign_regression(upstream,monkeypatch):
    from isce2_s1 import phase
    namespace={"np":np}
    harness.extract_python(upstream,harness.CARRIER,["computeAzimuthCarrier","computeRamp"],namespace)
    original=phase.carrier_phase
    monkeypatch.setattr(phase,"carrier_phase",lambda *args,**kwargs:-original(*args,**kwargs))
    cases=harness.carrier_cases(namespace,harness._burst(),7530.,"injected_wrong_sign")
    assert any(case["status"]=="FAIL" and case["algorithm"]=="tops_carrier" for case in cases)
    assert any(case["status"]=="FAIL" and case["algorithm"]=="tops_deramp" for case in cases)


def test_reference_worktree_bytes_must_match_pinned_git_objects(tmp_path):
    upstream=Path(os.environ.get("ISCE2_GIT_UPSTREAM_DIR",ROOT.parent/"upstream-isce2"))
    if not (upstream/".git").exists() or not shutil.which("git"):
        pytest.skip("Optional full Git-checkout tamper test needs the separate developer checkout")
    clone=tmp_path/"changed-oracle"
    subprocess.run(["git","clone","--shared","--no-checkout",str(upstream),str(clone)],check=True,capture_output=True)
    subprocess.run(["git","-C",str(clone),"checkout",harness.PIN,"--",*harness.SOURCES],check=True,capture_output=True)
    harness.verified_sources(clone)
    source=clone/harness.HERMITE_C
    source.write_bytes(source.read_bytes()+b"\n/* deliberate oracle tamper test */\n")
    with pytest.raises(ValueError,match="Pristine upstream source was changed"):
        harness.verified_sources(clone)


def test_offline_snapshot_does_not_need_git_and_omits_restricted_headers(monkeypatch):
    def forbidden(*args,**kwargs):
        raise AssertionError('No external command is needed to authenticate the bundled source snapshot')
    monkeypatch.setattr(harness,'_run',forbidden)
    root,files=harness.verified_sources(harness.BUNDLED_REFERENCE)
    assert set(files)==set(harness.SNAPSHOT_ORIGINALS)|{'PROVENANCE.json'}
    assert not (root/harness.ORBIT_H).exists()
    assert not (root/harness.GEOMETRY_H).exists()


def test_offline_snapshot_rejects_changed_kernel_and_rewritten_manifest(tmp_path):
    source=tmp_path/'reference'
    shutil.copytree(harness.BUNDLED_REFERENCE,source)
    target=source/harness.HERMITE_C
    target.write_bytes(target.read_bytes()+b'\n/* deliberate oracle tampering */\n')
    with pytest.raises(ValueError,match='Pristine upstream source was changed'):
        harness.verified_sources(source)
    manifest=source/'PROVENANCE.json'
    data=json.loads(manifest.read_text())
    data['files'][harness.HERMITE_C]['sha256']=harness.sha256(target)
    manifest.write_text(json.dumps(data,indent=2,sort_keys=True)+'\n')
    with pytest.raises(ValueError,match='pinned manifest'):
        harness.verified_sources(source)


def test_scalar_comparison_cannot_broadcast_a_convenient_constant():
    with pytest.raises(ValueError,match="exactly matching shapes"):
        harness.compare_case("bad","bad",np.ones((3,5)),1.,{"max_error":0.})


def test_complex_comparison_rejects_zero_phase_support_and_nonfinite_values():
    with pytest.raises(ValueError,match="nonzero common phase support"):
        harness.complex_metrics(np.zeros((3,5),complex),np.zeros((3,5),complex))
    with pytest.raises(ValueError,match="finite"):
        harness.complex_metrics(np.array([1j]),np.array([np.nan+1j]))


def test_wrong_real_metadata_bytes_are_rejected_before_parsing(tmp_path):
    for info in harness.DATASET.values():
        (tmp_path/info["name"]).write_bytes(b"not the actual primary data")
    with pytest.raises(ValueError,match="pinned primary source"):
        harness.real_metadata_cases(tmp_path,None,None,"native")


def test_reference_build_cannot_replace_an_existing_project(tmp_path):
    (tmp_path/"CMakeLists.txt").write_text("project(UserApplication)\n")
    with pytest.raises(ValueError,match="another project"):
        harness.build_reference(tmp_path.parent/"external-source",tmp_path)
