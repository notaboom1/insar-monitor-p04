from pathlib import Path
import hashlib
import os
import shutil
import subprocess
import sys

import numpy as np
import pytest

from psinsar.native import clear_native_cache, grid_fit, native_status
from psinsar.selection import SelectionConfig, estimate_topographic_error, select_ps


@pytest.fixture(scope="module")
def native_library(tmp_path_factory):
    root = Path(__file__).resolve().parents[1]
    output = tmp_path_factory.mktemp("native-kernel")
    cmake = shutil.which("cmake")
    if sys.platform == "win32":
        if cmake is None:
            pytest.skip("CMake is unavailable; optional native build test")
        subprocess.run([cmake, "-S", str(root / "native"), "-B", str(output)], check=True, capture_output=True, text=True)
        subprocess.run([cmake, "--build", str(output), "--config", "Release"], check=True, capture_output=True, text=True)
        candidate = output / "Release" / "pskernels.dll"
        if not candidate.exists():
            candidate = output / "pskernels.dll"
        return candidate
    compiler = shutil.which("c++") or shutil.which("g++")
    if compiler is None:
        pytest.skip("C++ compiler is unavailable; optional native build test")
    suffix = ".dylib" if sys.platform == "darwin" else ".so"
    candidate = output / ("libpskernels" + suffix)
    command = [compiler, "-std=c++17", "-O2", "-shared", "-fPIC", str(root / "native" / "pskernels.cpp"), "-o", str(candidate)]
    subprocess.run(command, check=True, capture_output=True, text=True)
    return candidate


@pytest.fixture
def native_enabled(native_library, monkeypatch):
    monkeypatch.setenv("PSINSAR_NATIVE_LIBRARY", str(native_library))
    monkeypatch.setenv("PSINSAR_NATIVE", "require")
    clear_native_cache()
    yield
    clear_native_cache()


def test_optional_fallback_without_library(monkeypatch, tmp_path):
    monkeypatch.setenv("PSINSAR_NATIVE", "auto")
    monkeypatch.setenv("PSINSAR_NATIVE_LIBRARY", str(tmp_path / "missing.dll"))
    clear_native_cache()
    assert native_status()["available"] is False
    monkeypatch.setenv("PSINSAR_NATIVE", "require")
    with pytest.raises(RuntimeError, match="required but unavailable"):
        native_status()
    monkeypatch.setenv("PSINSAR_NATIVE", "off")
    assert native_status()["mode"] == "off"
    clear_native_cache()


def test_cpp_grid_matches_numpy_with_wrapping_nans_and_offsets(native_enabled, monkeypatch):
    rng = np.random.default_rng(652)
    n, epochs = 80, 37
    sensitivity = rng.normal(0, 0.05, (n, epochs))
    truth = rng.integers(-48, 49, n) * 2.
    phase = truth[:, None] * sensitivity + rng.uniform(-3, 3, (n, 1)) + rng.normal(0, 0.1, (n, epochs))
    phase = np.angle(np.exp(1j * phase))
    phase[rng.uniform(size=phase.shape) < 0.1] = np.nan
    sensitivity[0] = 0
    phase[1, 2:] = np.nan
    sensitivity[2, 4:10] = np.nan
    accelerated = estimate_topographic_error(phase, sensitivity, batch_points=11)
    assert native_status()["available"]
    monkeypatch.setenv("PSINSAR_NATIVE", "off")
    reference = estimate_topographic_error(phase, sensitivity, batch_points=13)
    for name in ("dem_error_m", "coherence", "phase_offset_rad"):
        np.testing.assert_allclose(getattr(accelerated, name), getattr(reference, name), rtol=1e-13, atol=1e-13, equal_nan=True)
    for name in ("observations", "identifiable", "at_search_boundary"):
        np.testing.assert_array_equal(getattr(accelerated, name), getattr(reference, name))


@pytest.mark.parametrize("filter_backend", ["knn", "clap"])
def test_cpp_complete_selection_is_equivalent(native_enabled, monkeypatch, filter_backend):
    rng = np.random.default_rng(75)
    xy = np.column_stack(np.unravel_index(np.arange(36), (6, 6))).astype(float) * 30
    g = rng.normal(0, 0.025, 28)
    g[0] = 0
    height = rng.integers(-15, 16, len(xy)) * 2
    common = np.sin(np.linspace(0, 10, len(g))) * 5
    phase = common[None] + height[:, None] * g + rng.normal(0, 0.05, (len(xy), len(g)))
    phase[:, 0] = 0
    amplitude = 10 + rng.normal(0, 0.2, phase.shape)
    cfg = SelectionConfig(null_samples=128, filter_backend=filter_backend, max_iterations=2)
    accelerated = select_ps(phase, amplitude, xy, g, config=cfg)
    monkeypatch.setenv("PSINSAR_NATIVE", "off")
    reference = select_ps(phase, amplitude, xy, g, config=cfg)
    np.testing.assert_array_equal(accelerated.indices, reference.indices)
    for name in ("dem_error_m", "coherence", "phase_offset_rad", "p_values"):
        np.testing.assert_allclose(getattr(accelerated, name), getattr(reference, name), rtol=1e-12, atol=1e-12, equal_nan=True)


def test_native_rejects_incompatible_shapes(native_enabled):
    with pytest.raises(ValueError, match="identical"):
        grid_fit(np.zeros((3, 5)), np.zeros(5), np.ones((3, 5)), np.arange(3.), 3)
    with pytest.raises(ValueError, match="symmetric"):
        grid_fit(np.zeros((3, 5)), np.zeros((3, 5)), np.ones((3, 5)), np.arange(3.), 3)


def test_loaded_binary_identity_cannot_follow_an_atomic_replacement(native_library, monkeypatch, tmp_path):
    private = tmp_path / native_library.name
    shutil.copyfile(native_library, private)
    monkeypatch.setenv("PSINSAR_NATIVE", "require")
    monkeypatch.setenv("PSINSAR_NATIVE_LIBRARY", str(private))
    clear_native_cache()
    before = native_status()
    assert before["loaded_sha256"] == hashlib.sha256(private.read_bytes()).hexdigest()
    replacement = tmp_path / "replacement"
    replacement.write_bytes(private.read_bytes() + b"changed-image-test")
    try:
        os.replace(replacement, private)
    except PermissionError:
        # Windows ordinarily locks a loaded DLL against replacement. That
        # platform protection itself prevents the stale-image identity hazard.
        assert native_status()["loaded_sha256"] == before["loaded_sha256"]
        return
    with pytest.raises(RuntimeError, match="restart"):
        native_status()
    clear_native_cache()
    with pytest.raises(RuntimeError, match="restart"):
        native_status()


def test_metadata_only_change_preserves_loaded_identity(native_library, monkeypatch, tmp_path):
    private = tmp_path / native_library.name
    shutil.copyfile(native_library, private)
    monkeypatch.setenv("PSINSAR_NATIVE", "require")
    monkeypatch.setenv("PSINSAR_NATIVE_LIBRARY", str(private))
    clear_native_cache()
    before = native_status()
    current = private.stat()
    try:
        os.utime(private, ns=(current.st_atime_ns, current.st_mtime_ns + 1000))
    except PermissionError:
        if sys.platform != "win32":
            raise
    assert native_status()["loaded_sha256"] == before["loaded_sha256"]
