"""Packaging/provenance checks. All tiny PE headers are structural fixtures.

No test pretends to execute a Windows binary on Linux or to provide a real ISCE2
oracle. Numerical reference fixtures below are labeled synthetic_test_only.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import zipfile

import numpy as np
import pytest


def load_tool(name):
    path = Path(__file__).resolve().parents[1] / "tools" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bundle = load_tool("bundle_host")
comparison = load_tool("compare_reference")


def pe_fixture():
    body = bytearray(128)
    body[:2] = b"MZ"
    struct.pack_into("<I", body, 0x3C, 64)
    body[64:68] = b"PE\0\0"
    struct.pack_into("<H", body, 68, 0x8664)
    return bytes(body)


def wheel_fixture(tmp_path, *, name="isce2_s1-0.1.0-py3-none-win_amd64.whl", extra=None, native=None):
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("isce2_s1/__init__.py", "# structural package test fixture\n")
        archive.writestr("isce2_s1/lib/isce2_s1_native.dll", pe_fixture() if native is None else native)
        archive.writestr("isce2_s1-0.1.0.dist-info/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-win_amd64\n")
        archive.writestr("isce2_s1-0.1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: isce2-s1\nVersion: 0.1.0\n")
        archive.writestr("isce2_s1-0.1.0.dist-info/RECORD", "")
        if extra:
            archive.writestr(*extra)
    return path


def test_inventory_hashes_bytes_and_excludes_manifest(tmp_path):
    (tmp_path / "code.py").write_bytes(b"print(42)\n")
    (tmp_path / "payload-manifest.json").write_text("old content")
    body = bundle.manifest(tmp_path, platform="win_amd64", python_version="3.12")
    assert len(body["files"]) == 1
    assert body["files"][0]["sha256"] == hashlib.sha256(b"print(42)\n").hexdigest()
    assert body["contains_python_interpreter"] is False
    (tmp_path / "code.py").write_bytes(b"print(43)\n")
    assert bundle.manifest(tmp_path, platform="win_amd64", python_version="3.12")["files"] != body["files"]


def test_payload_symlink_rejected(tmp_path):
    target = tmp_path / "outside.txt"
    target.write_text("unrelated input")
    payload = tmp_path / "payload"
    payload.mkdir()
    try:
        (payload / "alias").symlink_to(target)
    except OSError:
        pytest.skip("OS does not allow this test account to create symlinks")
    with pytest.raises(bundle.BundleError, match="Links"):
        bundle.inventory(payload)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows already aliases these names")
def test_payload_case_alias_rejected(tmp_path):
    (tmp_path / "Name.txt").write_text("a")
    try:
        with (tmp_path / "name.TXT").open("x") as stream:
            stream.write("b")
    except FileExistsError:
        pytest.skip("The test filesystem is case-insensitive and cannot represent both aliases")
    with pytest.raises(bundle.BundleError, match="Duplicate Windows path"):
        bundle.inventory(tmp_path)


def test_windows_wheel_structural_check(tmp_path):
    path = wheel_fixture(tmp_path)
    metadata = bundle.validate_windows_wheel(path)
    assert metadata["native_machine"] == "AMD64"
    assert metadata["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("name,extra,native,match", [
    ("isce2_s1-0.1.0-py3-none-any.whl", None, None, "platform tag"),
    ("isce2_s1-0.1.0-py3-none-win_amd64.whl", ("isce2_s1/lib/libnative.so", b"ELF"), None, "foreign library"),
    ("isce2_s1-0.1.0-py3-none-win_amd64.whl", ("../outside", b"bad"), None, "Unsafe"),
    ("isce2_s1-0.1.0-py3-none-win_amd64.whl", None, b"ELF pretending to be a DLL", "AMD64 PE"),
])
def test_invalid_wheels_rejected(tmp_path, name, extra, native, match):
    with pytest.raises(bundle.BundleError, match=match):
        bundle.validate_windows_wheel(wheel_fixture(tmp_path, name=name, extra=extra, native=native))


def test_source_copy_omits_platform_artifacts_and_preserves_original(tmp_path):
    source = tmp_path / "source"
    (source / "src/lib").mkdir(parents=True)
    (source / "src/code.py").write_text("source")
    (source / "src/lib/old.dll").write_bytes(b"old artifact")
    (source / "src/lib/old.so").write_bytes(b"old artifact")
    destination = source / "build" / "fresh"
    bundle.copy_sources(source, destination)
    assert (destination / "src/code.py").read_text() == "source"
    assert not list((destination / "src/lib").iterdir())
    assert (source / "src/lib/old.so").exists()
    with pytest.raises(bundle.BundleError, match="must not exist"):
        bundle.copy_sources(source, destination)


def test_source_copy_rejects_recursive_destination(tmp_path):
    with pytest.raises(bundle.BundleError, match="under build"):
        bundle.copy_sources(tmp_path, tmp_path / "arbitrary" / "copy")


def test_source_copy_keeps_pinned_metadata_zip_but_not_distribution_archives(tmp_path):
    project=Path(__file__).resolve().parents[1]
    source=tmp_path/'source'
    relative=bundle._REFERENCE_METADATA_ZIP
    fixture=source/relative
    fixture.parent.mkdir(parents=True)
    shutil.copyfile(project/relative,fixture)
    shutil.copyfile(project/'.gitattributes',source/'.gitattributes')
    (fixture.parent/'unrelated.zip').write_bytes(b'distribution archive, not reference data')
    (source/'release.zip').write_bytes(b'old release archive')
    destination=tmp_path/'stage'
    bundle.copy_sources(source,destination)
    assert bundle.sha256(destination/relative)==bundle._REFERENCE_METADATA_ZIP_SHA256
    assert (destination/relative).stat().st_size==bundle._REFERENCE_METADATA_ZIP_BYTES
    assert not (destination/'release.zip').exists()
    assert not (destination/relative.parent/'unrelated.zip').exists()
    assert (destination/'.gitattributes').read_bytes()==(source/'.gitattributes').read_bytes()
    with fixture.open('ab') as stream:
        stream.write(b'changed')
    with pytest.raises(bundle.BundleError,match='Pinned Sentinel metadata ZIP'):
        bundle.copy_sources(source,tmp_path/'corrupt-stage')
    assert not (tmp_path/'corrupt-stage').exists()


def test_pinned_reference_bytes_survive_git_autocrlf_checkout(tmp_path):
    if not shutil.which('git'):
        pytest.skip('Git checkout regression needs developer Git; no download is attempted')
    project=Path(__file__).resolve().parents[1]
    paths=[Path('third_party/isce2_reference/PROVENANCE.json'),
           Path('third_party/isce2_reference/components/isceobj/Util/Library/orbit/src/orbit.c'),
           next((project/'third_party/s1_reader_metadata').glob('*.EOF')).relative_to(project)]
    expected={path:(project/path).read_bytes() for path in paths}
    shutil.copyfile(project/'.gitattributes',tmp_path/'.gitattributes')
    for path,content in expected.items():
        target=tmp_path/path;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(content)
    def git(*args):
        subprocess.run(['git','-C',str(tmp_path),'-c','core.autocrlf=true',*args],
                       check=True,capture_output=True)
    git('init')
    git('add','.gitattributes',*[path.as_posix() for path in paths])
    for path in paths:(tmp_path/path).unlink()
    git('checkout-index','-a','-f')
    for path,content in expected.items():
        assert (tmp_path/path).read_bytes()==content


def test_offline_lock_disallows_direct_urls(tmp_path):
    path = tmp_path / "requirements.lock"
    path.write_text("numpy @ https://example.invalid/bad.whl\n")
    with pytest.raises(bundle.BundleError, match="exact pins"):
        bundle._pinned_requirements(path)


def synthetic_comparison_manifest(tmp_path):
    phase = np.linspace(-1., 1., 80).reshape(8, 10)
    reference = (2 * np.exp(1j * phase)).astype(np.complex64)
    candidate = (2 * np.exp(1j * (phase + .1))).astype(np.complex64)
    mask = np.ones(reference.shape, bool)
    arrays = {"reference_complex": reference, "candidate_complex": candidate,
              "reference_mask": mask, "candidate_mask": mask,
              "reference_xyz": np.zeros((*mask.shape, 3)),
              "candidate_xyz": np.broadcast_to([3., 4., 0.], (*mask.shape, 3)).copy()}
    files = {}
    for name, array in arrays.items():
        path = tmp_path / (name + ".npy")
        np.save(path, array)
        files[name] = {"path": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    common = {"scene_ids": ["SYNTHETIC_REFERENCE", "SYNTHETIC_SECONDARY"],
              "input_hashes": {"explicit_synthetic_case": "0" * 64},
              "grid_id": "SYNTHETIC_TEST_GRID", "phase_convention": comparison.PHASE_CONVENTION,
              "height_datum": "ELLIPSOIDAL_H", "processing_stage": "flattened_ifg"}
    body = {"schema_version": "1.0", "data_kind": "synthetic_test_only", "files": files,
            "geometry_coordinates": "ECEF_METRES",
            "reference": {**common, "engine": "ANALYTIC_TEST", "reference_tag": "SYNTHETIC_TEST_ONLY"},
            "candidate": {**common, "engine": "isce2-s1", "version": "test-only"}}
    path = tmp_path / "comparison.json"
    path.write_text(json.dumps(body))
    return path, body


def test_comparison_recovers_known_bias_and_geometry(tmp_path):
    path, _ = synthetic_comparison_manifest(tmp_path)
    report = comparison.compare(path)
    assert report["complex"]["phase_bias_rad"] == pytest.approx(.1, abs=2e-8)
    assert report["complex"]["phase_rmse_rad"] == pytest.approx(.1, abs=2e-8)
    assert report["complex"]["phase_rmse_after_constant_bias_rad"] < 1e-7
    assert report["complex"]["complex_correlation"] == pytest.approx(1.)
    assert report["geometry"]["rmse_m"] == 5.
    assert report["numerical_gate_passed"] is None
    assert report["scientific_acceptance"] is False


def test_comparison_explicit_threshold_failure(tmp_path):
    path, _ = synthetic_comparison_manifest(tmp_path)
    report = comparison.compare(path, {"max_abs_phase_bias_rad": .05, "max_geometry_rmse_m": 5.1})
    assert report["numerical_gate_passed"] is False
    assert report["threshold_evaluations"]["max_geometry_rmse_m"]["passed"] is True
    assert report["scientific_acceptance"] is False


def test_comparison_hash_tampering_rejected(tmp_path):
    path, body = synthetic_comparison_manifest(tmp_path)
    array = tmp_path / body["files"]["candidate_complex"]["path"]
    array.write_bytes(array.read_bytes() + b"changed")
    with pytest.raises(comparison.ComparisonError, match="checksum"):
        comparison.compare(path)


@pytest.mark.parametrize("field,value", [("grid_id", "other"), ("phase_convention", "secondary_times_conjugate_reference"),
                                          ("height_datum", "ORTHOMETRIC_H"), ("processing_stage", "unflattened_ifg")])
def test_comparison_provenance_mismatch_rejected(tmp_path, field, value):
    path, body = synthetic_comparison_manifest(tmp_path)
    body["candidate"][field] = value
    path.write_text(json.dumps(body))
    with pytest.raises(comparison.ComparisonError, match="Provenance mismatch"):
        comparison.compare(path)


def test_real_reference_requires_pinned_identity(tmp_path):
    path, body = synthetic_comparison_manifest(tmp_path)
    body["data_kind"] = "real_scene"
    path.write_text(json.dumps(body))
    with pytest.raises(comparison.ComparisonError, match="pinned ISCE2"):
        comparison.compare(path)


def test_no_support_and_unknown_threshold_rejected(tmp_path):
    image = np.ones((2, 3), np.complex64)
    with pytest.raises(comparison.ComparisonError, match="No common"):
        comparison.complex_metrics(image, image, np.zeros(image.shape, bool), np.ones(image.shape, bool))
    path, _ = synthetic_comparison_manifest(tmp_path)
    with pytest.raises(comparison.ComparisonError, match="Unsupported"):
        comparison.compare(path, {"pretend_scientific_pass": 1})


def test_comparison_phase_wrap_and_mask():
    phase = np.array([[np.pi - .01, -np.pi + .01]])
    ref = np.ones_like(phase, dtype=np.complex128)
    cand = np.exp(1j * phase)
    valid = np.ones(ref.shape, bool)
    metrics = comparison.complex_metrics(ref, cand, valid, valid)
    assert abs(metrics["phase_bias_rad"]) == pytest.approx(np.pi)
    assert metrics["phase_rmse_after_constant_bias_rad"] == pytest.approx(.01)
