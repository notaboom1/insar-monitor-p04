from __future__ import annotations

import json

import pytest

from insar_monitor.local_projects import LocalProjectStore, ProjectConflict, PROJECT_FILENAME, project_summary


def test_map_markers_persist_and_validate(tmp_path):
    store = LocalProjectStore(tmp_path / "app-data")
    project = store.create("Markers", tmp_path)
    markers = [[30.52, 50.45], [30.61, 50.48]]
    updated = store.update(project["id"], project["revision"], {"map_markers": markers})
    assert store.open_path(store.get(project["id"])[1])["map_markers"] == markers
    for invalid in ([[181, 0]], [[0, 90]], [[True, 0]], [[0]], [[0, 0]] * 101):
        with pytest.raises(ValueError, match="Map markers"):
            store.update(project["id"], updated["revision"], {"map_markers": invalid})


def test_project_create_update_and_reopen_preserves_user_state(tmp_path):
    parent = tmp_path / "work"
    parent.mkdir()
    store = LocalProjectStore(tmp_path / "app-data")
    created = store.create("Київський пілот", parent)
    project, path = store.get(created["id"])
    assert path.parent == parent
    assert (path / PROJECT_FILENAME).is_file()
    assert project["display_mode"] == "user"
    assert project["scientific_acceptance"] is False

    updated = store.update(created["id"], 1, {
        "aoi": {"type": "Polygon", "coordinates": [[[30, 50], [31, 50], [31, 51], [30, 50]]]},
        "aoi_label": "Київ",
        "search_request": {"start_date": "2025-01-01", "end_date": "2025-06-30"},
        "selected_products": [{"granule_id": "S1A_TEST"}],
        "method": "sbas",
        "configuration": {"mode": "user", "values": {"reference_epoch": "2025-01-01"},
                           "automatic_decisions": {"rule_version": "native-defaults/1"}},
        "active_stage": "processing",
    })
    assert updated["revision"] == 2
    reopened = LocalProjectStore(tmp_path / "app-data").open_path(path)
    assert reopened["id"] == created["id"]
    assert reopened["aoi_label"] == "Київ"
    assert reopened["selected_products"][0]["granule_id"] == "S1A_TEST"
    assert reopened["method"] == "sbas"
    assert reopened["configuration"]["mode"] == "user"
    assert reopened["active_stage"] == "processing"


def test_project_updates_are_revision_checked_and_reject_secrets(tmp_path):
    parent = tmp_path / "work"
    parent.mkdir()
    store = LocalProjectStore(tmp_path / "app-data")
    project = store.create("Test", parent)
    with pytest.raises(ProjectConflict):
        store.update(project["id"], 4, {"aoi_label": "stale"})
    with pytest.raises(ValueError, match="credentials"):
        store.update(project["id"], 1, {"configuration": {"mode": "user", "values": {"earthdata_token": "secret"}}})
    assert store.get(project["id"])[0]["revision"] == 1


def test_missing_or_moved_project_is_retained_and_can_be_relinked(tmp_path):
    parent = tmp_path / "work"
    parent.mkdir()
    store = LocalProjectStore(tmp_path / "app-data")
    project = store.create("Move me", parent)
    store.update(project["id"], project["revision"], {
        "aoi": [30.4, 50.3, 30.6, 50.5],
        "aoi_label": "Київ",
        "search_request": {"start": "2025-01-01", "end": "2025-06-30"},
        "method": "ps",
        "active_stage": "method",
    })
    _, original_path = store.get(project["id"])
    moved_path = tmp_path / "moved-project"
    original_path.rename(moved_path)

    listed = store.list()
    assert listed[0]["availability"] == "MOVED_OR_INACCESSIBLE"
    assert listed[0]["path"] == str(original_path)
    assert listed[0]["name"] == "Move me"
    assert listed[0]["aoi_label"] == "Київ"
    assert listed[0]["period"] == {"start": "2025-01-01", "end": "2025-06-30"}
    assert listed[0]["method"] == "ps"
    assert listed[0]["active_stage"] == "method"
    assert listed[0]["processing_state"] == "UNKNOWN"
    assert listed[0]["summary_source"] == "LAST_KNOWN"
    with pytest.raises(FileNotFoundError):
        store.get(project["id"])

    reopened = store.open_path(moved_path)
    assert reopened["id"] == project["id"]
    assert store.list()[0]["availability"] == "AVAILABLE"
    assert store.get(project["id"])[1] == moved_path


def test_moved_project_retains_last_known_results_after_manifest_update(tmp_path):
    parent = tmp_path / "work"
    parent.mkdir()
    store = LocalProjectStore(tmp_path / "app-data")
    project = store.create("Results remembered", parent)
    job_id = "e" * 32
    store.add_run(project["id"], job_id)
    completed_job = {
        "id": job_id,
        "project_id": project["id"],
        "state": "COMPLETED",
        "created_utc": "2026-01-01T00:00:00Z",
        "result": {"products": [{"kind": "sbas"}]},
    }
    store.list([completed_job])

    manifest, original_path = store.get(project["id"])
    store.update(project["id"], manifest["revision"], {"aoi_label": "Оновлена територія"})
    moved_path = tmp_path / "moved-results-project"
    original_path.rename(moved_path)

    listed = store.list()[0]
    assert listed["availability"] == "MOVED_OR_INACCESSIBLE"
    assert listed["has_results"] is True
    assert listed["results_freshness"] == "UNKNOWN"
    assert listed["processing_state"] == "UNKNOWN"


def test_opening_non_project_folder_does_not_create_or_delete_data(tmp_path):
    folder = tmp_path / "not-a-project"
    folder.mkdir()
    content = folder / "keep.txt"
    content.write_text("preserve", encoding="utf-8")
    store = LocalProjectStore(tmp_path / "app-data")
    with pytest.raises(ValueError, match="not a SARVEX project"):
        store.open_path(folder)
    assert content.read_text(encoding="utf-8") == "preserve"
    assert not store.index_path.exists()


def test_project_summary_separates_job_state_from_scientific_acceptance(tmp_path):
    parent = tmp_path / "work"
    parent.mkdir()
    store = LocalProjectStore(tmp_path / "app-data")
    project = store.create("Active", parent)
    job_id = "a" * 32
    store.add_run(project["id"], job_id)
    listed = store.list([{"id": job_id, "project_id": project["id"], "state": "RUNNING",
                          "created_utc": "2026-01-01T00:00:00Z", "result": None}])[0]
    assert listed["user_state"] == "RUNNING"
    assert listed["processing_state"] == "RUNNING"
    manifest, _ = store.get(project["id"])
    assert manifest["scientific_readiness"] == "NOT_VALIDATED"
    assert manifest["scientific_acceptance"] is False


def test_project_summary_marks_results_stale_when_saved_processing_inputs_change(tmp_path):
    parent = tmp_path / "work"
    parent.mkdir()
    store = LocalProjectStore(tmp_path / "app-data")
    project = store.create("Freshness", parent)
    manifest, _ = store.get(project["id"])
    manifest = store.update(project["id"], manifest["revision"], {
        "aoi_label": "AOI A", "selected_products": [{"granule_id": "S1A_A"}], "method": "sbas",
        "configuration": {"mode": "user", "values": {"reference_epoch": "2026-01-01"}},
    })
    job_id = "b" * 32
    store.add_run(project["id"], job_id)
    job = {"id": job_id, "project_id": project["id"], "state": "COMPLETED",
           "created_utc": "2026-01-01T00:00:00Z", "result": {"products": [{"kind": "sbas"}]}}
    current, _ = store.get(project["id"])
    assert project_summary(current, [job])["results_freshness"] == "CURRENT"

    store.update(project["id"], current["revision"], {"selected_products": [{"granule_id": "S1A_B"}]})
    changed, _ = store.get(project["id"])
    summary = project_summary(changed, [job])
    assert summary["results_freshness"] == "STALE"
    assert summary["stale_result_job_ids"] == [job_id]


def test_project_summary_prefers_any_active_run_over_a_newer_terminal_run(tmp_path):
    parent = tmp_path / "work"
    parent.mkdir()
    store = LocalProjectStore(tmp_path / "app-data")
    project = store.create("Multiple runs", parent)
    active_id, failed_id = "c" * 32, "d" * 32
    store.add_run(project["id"], active_id)
    store.add_run(project["id"], failed_id)
    summary = project_summary(store.get(project["id"])[0], [
        {"id": active_id, "project_id": project["id"], "state": "RUNNING", "created_utc": "2026-01-01T00:00:00Z"},
        {"id": failed_id, "project_id": project["id"], "state": "FAILED", "created_utc": "2026-01-02T00:00:00Z"},
    ])
    assert summary["processing_state"] == "RUNNING"
    assert summary["active_job_id"] == active_id


def test_open_project_by_manifest_or_directory(tmp_path):
    store = LocalProjectStore(tmp_path / "app-data")
    project = store.create("Folder selection", tmp_path)
    _, folder = store.get(project["id"])
    before = (folder / PROJECT_FILENAME).read_bytes()
    assert store.open_path(folder)["id"] == project["id"]
    assert store.open_path(folder / PROJECT_FILENAME)["id"] == project["id"]
    assert (folder / PROJECT_FILENAME).read_bytes() == before
    with pytest.raises(ValueError, match="not a SARVEX project"):
        store.open_path(tmp_path)
