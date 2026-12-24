from pathlib import Path

import pytest

from insar_monitor.asf_storage import job_output, project_base
from insar_monitor.desktop_jobs import LocalJobQueue, _completion_inventory, atomic_json, sha256_file
from m02_helpers import PARENT, plan


def test_project_safe_uses_project_for_cache_and_output(tmp_path, monkeypatch):
    jobs = tmp_path / "desktop" / "jobs"
    jobs.mkdir(parents=True)
    projects = {"a" * 32: tmp_path / "project-a", "b" * 32: tmp_path / "project-b"}
    for project in projects.values():
        project.mkdir()
    queue = LocalJobQueue(jobs)
    queue.project_directory = projects.__getitem__
    monkeypatch.setattr(queue, "_require_running", lambda: None)
    monkeypatch.setattr("insar_monitor.transfer.check_disk", lambda *args: {"sufficient": True})
    first = queue.submit_asf_safe(PARENT, 1024, project_id="a" * 32)
    second = queue.submit_asf_safe(PARENT, 1024, project_id="b" * 32)
    for record, project in ((first, projects["a" * 32]), (second, projects["b" * 32])):
        base = project / "SAR" / "ASF"
        assert Path(queue.request(record["id"])["settings"]["cache_dir"]) == base / "cache" / "asf-safe-cache"
        assert queue.output_directory(record["id"]) == base / "jobs" / record["id"] / "output"
        assert queue.get(record["id"])["output_directory"] == str(queue.output_directory(record["id"]))
    assert not (jobs / first["id"] / "output").exists()


def test_existing_jobs_keep_original_location(tmp_path):
    directory = tmp_path / "jobs" / ("a" * 32)
    assert job_output(directory, {"id": "a" * 32, "kind": "asf_safe", "project_id": "b" * 32}) == directory / "output"


def test_missing_project_is_not_silently_redirected(tmp_path):
    with pytest.raises(ValueError, match="недоступна"):
        project_base(tmp_path / "missing", create=True)


def test_project_burst_cache_and_partial_cleanup(tmp_path, monkeypatch):
    from insar_monitor import ingestion
    from insar_monitor.asf_discard import asset_identity

    project = tmp_path / "project"
    project.mkdir()
    queue = LocalJobQueue(tmp_path / "app" / "jobs")
    queue.root.mkdir(parents=True)
    queue.project_directory = lambda _: project
    monkeypatch.setattr(queue, "_require_running", lambda: None)
    monkeypatch.setattr(ingestion, "preflight_burst", lambda *args: {})
    body = {"plan": plan(), "stack_index": 0, "epoch_index": 0,
            "burst_index": 0, "confirm_download": True}
    record = queue.submit_asf_burst(body, project_id="a" * 32)
    request = queue.request(record["id"])
    cache, _ = asset_identity("asf_burst", request, project / "SAR" / "ASF" / "cache")
    assert cache.parent == Path(request["settings"]["cache_dir"])
    cache.mkdir(parents=True)
    (cache / "asset.part").write_bytes(b"partial")
    output = queue.output_directory(record["id"])
    stage = output / "burst-download" / "b-0123456789abcdef"
    stage.mkdir(parents=True)
    (stage / "partial").write_bytes(b"partial")
    queue.discard_asf(record["id"])
    queue._finish_asf_discards()
    assert not (cache / "asset.part").exists()
    assert not stage.exists()


def test_project_safe_completion_uses_project_output(tmp_path, monkeypatch):
    from insar_monitor.asf_cart import safe_url

    project = tmp_path / "project"
    project.mkdir()
    queue = LocalJobQueue(tmp_path / "app" / "jobs")
    queue.root.mkdir(parents=True)
    queue.project_directory = lambda _: project
    monkeypatch.setattr(queue, "_require_running", lambda: None)
    monkeypatch.setattr("insar_monitor.transfer.check_disk", lambda *args: {})
    record = queue.submit_asf_safe(PARENT, 1024, project_id="a" * 32)
    directory = queue._directory(record["id"])
    output = queue.output_directory(record["id"])
    (output / "safe-download").mkdir(parents=True)
    archive = output / "safe-download" / (PARENT + ".zip")
    archive.write_bytes(b"sample")
    report = {"parent_slc_id": PARENT, "source_url": safe_url(PARENT),
              "status": "SAFE_ZIP_STRUCTURE_CHECKED", "bytes": 6, "sha256": sha256_file(archive)}
    report_path = output / "asf-safe-report.json"
    atomic_json(report_path, report)
    result = {"schema_version": "insar-native-job-result/1", "state": "COMPLETED",
              "kind": "asf_safe", "scientific_readiness": "NOT_VALIDATED",
              "scientific_acceptance": False, "products": [],
              "asf_safe_report": {"filename": report_path.name, "report_sha256": sha256_file(report_path)}}
    atomic_json(output / "job.json", result)
    atomic_json(directory / "result.json", result)
    assert _completion_inventory(directory, record, result)["asf_safe_report"] == result["asf_safe_report"]
