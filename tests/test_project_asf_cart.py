import json

import pytest

from insar_monitor.local_projects import LocalProjectStore, PROJECT_FILENAME


def cart(number):
    product = f"S1A_IW_SLC__1SDV_2025010{number}T123456_TEST"
    return {
        "entries": [{"kind": "SAFE", "id": product,
                     "meta": {"direction": "ASCENDING", "relative_orbit": 102,
                              "polarization": "VV+VH", "bytes": 123456},
                     "job_id": str(number) * 32, "job_state": "COMPLETED"}],
        "selected": [],
    }


def test_carts_survive_restart_and_are_independent_until_removed(tmp_path):
    store = LocalProjectStore(tmp_path / "app")
    projects = [store.create(f"Project {n}", tmp_path) for n in (1, 2, 3)]
    paths = [store.get(p["id"])[1] for p in projects]
    for n, project in enumerate(projects, 1):
        store.update(project["id"], project["revision"], {"asf_cart": cart(n)})

    restarted = LocalProjectStore(tmp_path / "app")
    assert [restarted.open_path(path)["asf_cart"] for path in paths] == [cart(1), cart(2), cart(3)]
    first, _ = restarted.get(projects[0]["id"])
    restarted.update(first["id"], first["revision"], {"asf_cart": {"entries": [], "selected": []}})
    assert restarted.open_path(paths[0])["asf_cart"]["entries"] == []
    assert restarted.open_path(paths[1])["asf_cart"] == cart(2)
    assert restarted.open_path(paths[2])["asf_cart"] == cart(3)


def test_cart_selection_and_shared_download_are_preserved(tmp_path):
    store = LocalProjectStore(tmp_path / "app")
    project = store.create("Selection", tmp_path)
    entries = [{"kind": "PARENT_SAFE", "id": f"S1_BURST_{n}",
                "resolved": {"id": "S1_PARENT", "direction": "DESCENDING"},
                "job_id": "a" * 32, "job_state": "RUNNING"} for n in (1, 2)]
    entries.append({"kind": "BURST", "id": "S1_BURST_3", "meta": {"relative_orbit": 29}})
    saved = {"entries": entries, "selected": ["BURST:S1_BURST_3"]}
    store.update(project["id"], project["revision"], {"asf_cart": saved})
    assert LocalProjectStore(tmp_path / "app").get(project["id"])[0]["asf_cart"] == saved


@pytest.mark.parametrize("invalid", [
    {"entries": [], "selected": ["SAFE:missing"]},
    {"entries": [{"kind": [], "id": "x"}], "selected": []},
    {"entries": [{"kind": "SAFE", "id": "x", "job_state": []}], "selected": []},
    {"entries": [{"kind": "SAFE", "id": "x"}] * 2, "selected": []},
    {"entries": [{"kind": "SAFE", "id": "../x"}], "selected": []},
    {"entries": [{"kind": "SAFE", "id": "x", "meta": {"bytes": -1}}], "selected": []},
    {"entries": [{"kind": "SAFE", "id": "x", "meta": {"token": "secret"}}], "selected": []},
])
def test_invalid_cart_is_rejected_without_changing_project(tmp_path, invalid):
    store = LocalProjectStore(tmp_path / "app")
    project = store.create("Invalid", tmp_path)
    with pytest.raises(ValueError):
        store.update(project["id"], project["revision"], {"asf_cart": invalid})
    assert store.get(project["id"])[0]["revision"] == project["revision"]


def test_older_project_without_cart_can_be_opened_and_updated(tmp_path):
    store = LocalProjectStore(tmp_path / "app")
    project = store.create("Legacy", tmp_path)
    path = store.get(project["id"])[1] / PROJECT_FILENAME
    old = json.loads(path.read_text(encoding="utf-8"))
    del old["asf_cart"]
    path.write_text(json.dumps(old), encoding="utf-8")
    assert "asf_cart" not in store.open_path(path)
    store.update(project["id"], project["revision"], {"asf_cart": cart(1)})
    assert store.open_path(path)["asf_cart"] == cart(1)
