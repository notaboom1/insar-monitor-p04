from pathlib import Path

import pytest

from insar_monitor.asf_discard import asset_identity, discard_partial
from insar_monitor.desktop_jobs import FileLease, LocalJobQueue, atomic_json, sha256_file
from m02_helpers import PARENT


def add_job(queue, job_id, state="QUEUED"):
    directory = queue.root / job_id
    directory.mkdir(parents=True)
    spec = {"kind": "asf_safe", "parent_slc_id": PARENT}
    atomic_json(directory / "request.json", spec)
    atomic_json(directory / "job.json", {"id": job_id, "kind": "asf_safe", "state": state,
        "created_utc": "2026-01-01", "request_sha256": sha256_file(directory / "request.json")})
    return directory, spec


def setup_partial(tmp_path, monkeypatch, state="QUEUED"):
    queue = LocalJobQueue(tmp_path / "jobs")
    directory, spec = add_job(queue, "a" * 32, state)
    monkeypatch.setattr(queue, "_require_running", lambda: None)
    cache, name = asset_identity("asf_safe", spec, tmp_path)
    cache.mkdir(parents=True)
    (cache / "asset.part").write_bytes(b"unfinished")
    (cache / "partial.json").write_text("{}")
    return queue, directory, cache, name


def test_discard_cancels_and_removes_only_partial_files(tmp_path, monkeypatch):
    queue, directory, cache, name = setup_partial(tmp_path, monkeypatch)
    output = directory / "output" / "safe-download"
    output.mkdir(parents=True)
    (output / (name + ".part")).write_bytes(b"copy in progress")
    (output / name).write_bytes(b"published")
    (cache / "asset.zip").write_bytes(b"complete archive")
    (cache / "receipt.json").write_text("{}")
    assert queue.discard_asf("a" * 32)["discard_state"] == "PENDING"
    queue._finish_asf_discards()
    assert queue.get("a" * 32)["discard_state"] == "DONE"
    assert not (cache / "asset.part").exists() and not (cache / "partial.json").exists()
    assert not (output / (name + ".part")).exists()
    assert (cache / "asset.zip").read_bytes() == b"complete archive"
    assert (output / name).read_bytes() == b"published"
    with pytest.raises(ValueError, match="продовжити"):
        queue.resume("a" * 32)


def test_discard_waits_for_worker_lease(tmp_path, monkeypatch):
    queue, directory, cache, _ = setup_partial(tmp_path, monkeypatch, "RUNNING")
    with FileLease(directory / "worker.lock"):
        queue.discard_asf("a" * 32)
        record = queue._record("a" * 32)
        record["state"] = "CANCELLED"
        atomic_json(directory / "job.json", record)
        queue._finish_asf_discards()
        assert (cache / "asset.part").exists()
        assert queue._record("a" * 32)["discard_state"] == "PENDING"
    queue._finish_asf_discards()
    assert not (cache / "asset.part").exists()


def test_discard_keeps_partial_used_by_another_job(tmp_path, monkeypatch):
    queue, _, cache, _ = setup_partial(tmp_path, monkeypatch)
    add_job(queue, "b" * 32)
    queue.discard_asf("a" * 32)
    queue._finish_asf_discards()
    assert queue._record("a" * 32)["discard_state"] == "DONE"
    assert "іншого" in queue._record("a" * 32)["discard_note"]
    assert (cache / "asset.part").exists()


def test_discard_does_not_follow_links(tmp_path):
    cache = tmp_path / "cache" / "entry"
    cache.mkdir(parents=True)
    target = tmp_path / "outside"
    target.write_bytes(b"keep")
    try:
        (cache / "asset.part").symlink_to(target)
    except OSError:
        pytest.skip("Symbolic links unavailable")
    with pytest.raises(ValueError, match="Linked"):
        discard_partial(cache, "safe.zip", tmp_path / "job")
    assert target.read_bytes() == b"keep"
