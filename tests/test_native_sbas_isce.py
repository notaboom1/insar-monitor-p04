"""Streaming prepared-ISCE imports; every radar array here is synthetic."""
import hashlib
import json

import numpy as np
import pytest

from insar_monitor.processing import native_sbas_isce as isce
from insar_monitor.processing.native_sbas_io import StackReader
from test_native_sbas_acceptance import _write_prepared_raster


def prepared(tmp_path):
    root = tmp_path / "prepared"
    phase = np.arange(35, dtype=np.float32).reshape(5, 7) - 8
    for pair in ("20200101_20200113", "20200113_20200125", "20200101_20200125"):
        directory = root / "merged" / "interferograms" / pair
        for name, values, role in (("filt_fine.unw", phase, "phase"),
                ("filt_fine.cor", np.full(phase.shape, .8), "coherence"),
                ("filt_fine.unw.conncomp", np.ones(phase.shape, dtype=np.uint8), "components")):
            _write_prepared_raster(directory / name, values, role=role)
    return root, phase


def test_full_grid_import_uses_windows_and_preserves_streamed_source_hashes(tmp_path, monkeypatch):
    source, phase = prepared(tmp_path)
    original = isce.read_isce_crop
    seen = []
    def bounded(layout, crop, **kwargs):
        assert crop[1] - crop[0] <= 2 and crop[3] - crop[2] <= 3
        seen.append(crop)
        return original(layout, crop, **kwargs)
    monkeypatch.setattr(isce, "read_isce_crop", bounded)
    events = []
    target = tmp_path / "full.h5"
    result = isce.import_isce_stack(source, target, wavelength_m=.056,
        phase_convention=isce.PHASE_CONVENTION, tile_shape=(2, 3), progress=events.append)
    assert result["shape"] == [3, 5, 7] and result["full_grid"] is True and result["window_count"] == 9
    assert len(seen) == 81 and result["output_sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()
    assert {event["stage"] for event in events} == {"INSPECTING", "FINGERPRINTING", "IMPORTING", "VERIFYING_OUTPUT"}
    with StackReader(target) as reader:
        np.testing.assert_allclose(reader.read_tile(0, 5)["displacement_m"][0], phase.astype(float) * (-.056 / (4 * np.pi)))
    provenance = json.loads(target.with_suffix(".sources.json").read_text(encoding="utf-8"))
    assert provenance["full_grid"] is True and provenance["crop_y0_y1_x0_x1"] == [0, 5, 0, 7]
    for record in provenance["source_files"]:
        assert record["sha256"] == hashlib.sha256((source / record["path"]).read_bytes()).hexdigest()


@pytest.mark.parametrize("stage", ["FINGERPRINTING", "IMPORTING", "VERIFYING_OUTPUT"])
def test_cancelled_streaming_import_does_not_publish_a_stack_or_manifest(tmp_path, stage):
    source, _ = prepared(tmp_path)
    stopped = {"value": False}
    def progress(event):
        if event["stage"] == stage:
            stopped["value"] = True
    target = tmp_path / "cancelled.h5"
    with pytest.raises(isce.ISCEImportError, match="CANCELLED"):
        isce.import_isce_stack(source, target, wavelength_m=.056,
            phase_convention=isce.PHASE_CONVENTION, tile_shape=(2, 3),
            progress=progress, cancel=lambda: stopped["value"])
    assert not target.exists() and not target.with_suffix(".sources.json").exists()
    assert not list(tmp_path.glob(".native-sbas-*"))


def test_deadline_is_checked_before_publication(tmp_path, monkeypatch):
    source, _ = prepared(tmp_path)
    clock = {"now": 0.0}
    monkeypatch.setattr(isce.time, "monotonic", lambda: clock["now"])
    def progress(event):
        if event["stage"] == "IMPORTING":
            clock["now"] = 20
    target = tmp_path / "expired.h5"
    with pytest.raises(isce.ISCEImportError, match="DEADLINE_EXCEEDED"):
        isce.import_isce_stack(source, target, wavelength_m=.056,
            phase_convention=isce.PHASE_CONVENTION, tile_shape=(2, 3), timeout_seconds=10, progress=progress)
    assert not target.exists() and not target.with_suffix(".sources.json").exists()


def test_input_byte_budget_rejects_before_output_creation(tmp_path):
    source, _ = prepared(tmp_path)
    target = tmp_path / "budget.h5"
    with pytest.raises(ValueError, match="INPUT_BYTE_LIMIT|RASTER_INSPECTION_FAILED"):
        isce.import_isce_stack(source, target, wavelength_m=.056,
            phase_convention=isce.PHASE_CONVENTION, max_input_bytes=2048)
    assert not target.exists() and not target.with_suffix(".sources.json").exists()
