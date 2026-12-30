from contextvars import ContextVar
from threading import Barrier, get_ident
import json

import numpy as np
import pytest
from scipy.ndimage import map_coordinates, spline_filter

from isce2_s1 import stack
from isce2_s1.archive_safe_reader import ArchiveOptions, archive_session
from isce2_s1.safe import read_safe
from isce2_s1.runtime import input_fingerprints, source_digest_session
from insar_monitor.desktop_progress import DesktopProgress
from insar_monitor.desktop_jobs import LocalJobQueue
from test_archive_safe_reader import _fixture, pack
from zipfile import ZIP_DEFLATED


def test_parallel_prepare_preserves_order_context_and_callback_thread(monkeypatch):
    context = ContextVar("test_context")
    token = context.set("job")
    barrier = Barrier(2, timeout=5)
    caller = get_ident()
    events = []

    def prepare(path, orbit, config, *, progress):
        assert context.get() == "job"
        barrier.wait()
        progress(dict(stage="safe_cache_verify", completed_bytes=5, total_bytes=10))
        return path

    monkeypatch.setattr(stack, "prepare_swath", prepare)
    try:
        result = stack._prepare_swaths([{"safe": "a.zip"}, {"safe": "b.zip"}], None,
            lambda e: events.append((get_ident(), e)), None)
    finally:
        context.reset(token)
    assert result == ["a.zip", "b.zip"]
    assert all(thread == caller for thread, _ in events)
    assert events[-1][1]["workflow_fraction"] == 0.5
    assert any(e["stage"] == "safe_cache_verify" for _, e in events)


def test_cache_reports_and_checks_original_bytes(tmp_path):
    folder = _fixture(tmp_path)
    path = pack(folder, tmp_path / "data.zip", ZIP_DEFLATED)
    options = ArchiveOptions(mode="auto", project=tmp_path)
    events = []
    with archive_session(options):
        first = read_safe(path, "IW2", "VV", progress=events.append)
    assert any(e["stage"] == "safe_cache_stage" for e in events)
    events.clear()
    with archive_session(options):
        read_safe(path, "IW2", "VV", progress=events.append)
    assert any(e["stage"] == "safe_cache_verify" and e["completed_bytes"] == e["total_bytes"] for e in events)
    cache = first.bursts[0].measurement.cache[0]
    with cache.open("r+b") as stream:
        stream.write(b"bad!")
    with archive_session(options), pytest.raises(Exception, match="ZIP_CACHE_INVALID"):
        read_safe(path, "IW2", "VV")


def test_safe_and_dem_progress_are_distinct():
    progress = DesktopProgress({"kind": "safe_coreg"})
    snapshot = progress.update(dict(stage="safe_cache_verify", component="safe",
        completed_bytes=5, total_bytes=10, workflow_fraction=0.25))
    assert snapshot["current_step"] == "safe"
    assert snapshot["operation_fraction"] == 0.5
    assert snapshot["steps"][1]["fraction"] == 0.25
    snapshot = progress.update(dict(stage="dem_prepare", component="safe", completed_items=1, total_items=1))
    assert snapshot["current_step"] == "dem"
    assert snapshot["operation_fraction"] == 1


def test_cubic_prefilter_matches_scipy():
    image = np.random.default_rng(42).random((60, 75))
    coords = np.array([[2.3, 10.4, 40.7], [3.2, 12.9, 62.1]])
    expected = map_coordinates(image, coords, order=3, mode="constant", prefilter=True)
    actual = map_coordinates(spline_filter(image, order=3, mode="constant"),
                             coords, order=3, mode="constant", prefilter=False)
    np.testing.assert_allclose(actual, expected, atol=1e-14)


def test_failed_iw_does_not_launch_joint_worker(tmp_path):
    queued = {"id": "joint", "kind": "scene_ps", "iw_scene": True, "state": "QUEUED"}
    records = {"joint": queued, "child": {"state": "FAILED"}}

    class Queue:
        _process = None

        def _slots(self):
            return [self]

        def _queued_records(self):
            return [queued]

        def _record(self, key):
            return records[key].copy()

        def request(self, key):
            return {"jobs": {"IW2": "child"}}

        def _directory(self, key):
            return tmp_path

        def _launch(self, record):
            pytest.fail("Joint worker must not start")

    LocalJobQueue._schedule(Queue())
    result = json.loads((tmp_path / "job.json").read_text(encoding="utf-8"))
    assert result["state"] == "FAILED"
    assert result["error"]["code"] == "DEPENDENCY_FAILED"
    assert result["error"]["dependencies"] == {"IW2": "FAILED"}


def test_source_hash_is_reused_only_in_current_session(tmp_path, monkeypatch):
    from isce2_s1 import runtime
    source = tmp_path / "source.zip"
    source.write_bytes(b"local source" * 100)
    calls = []
    original = runtime.sha256_file

    def digest(path, **kwargs):
        calls.append(path)
        return original(path, **kwargs)

    monkeypatch.setattr(runtime, "sha256_file", digest)
    events = []
    with source_digest_session():
        first = input_fingerprints([source], register_sources=True, progress=lambda n, t: events.append((n, t)))
        second = input_fingerprints([source], register_sources=True)
    assert first == second
    assert len(calls) == 1
    assert events[0][0] == 0 and events[-1] == (source.stat().st_size, source.stat().st_size)
