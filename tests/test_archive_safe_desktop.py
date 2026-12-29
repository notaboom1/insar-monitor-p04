"""Integration with the real Desktop fixtures, local worker and SAFE preflight."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
import pytest

from insar_monitor.automatic_inputs import _safe_identity
from insar_monitor.desktop_coverage import coverage, master_preview
from insar_monitor.desktop_worker import _archive_options
from insar_monitor.processing.native_pipeline import _safe_epoch_date, preflight_native_job
from insar_monitor.project_sar_inputs import project_inputs
from insar_monitor.stack_footprints import local_safe_inventory
from isce2_s1.archive_safe_reader import ArchiveMember, ProcessingError
from isce2_s1.safe import read_safe
from test_archive_safe_reader import pack
from test_native_pipeline import _safe_input
from vendor_helpers.isce_synthetic import make_eof


def _grid(safe):
    sw = read_safe(safe)
    doc = ET.parse(sw.annotation)
    grid = ET.SubElement(ET.SubElement(doc.getroot(), "geolocationGrid"), "geolocationGridPointList", count="4")
    for b, line in [(sw.bursts[0], 0), (sw.bursts[-1], sw.bursts[-1].lines-1)]:
        for col in (0, b.samples-1):
            point = ET.SubElement(grid, "geolocationGridPoint")
            t = datetime.fromtimestamp(b.sensing_start + line*b.azimuth_interval, tz=timezone.utc)
            row = b.line_offset + line
            for k, v in dict(line=row, pixel=col, latitude=0.575 + row*.0001,
                             longitude=4.07 + col*.0001, azimuthTime=t.isoformat()).items():
                ET.SubElement(point, k).text = str(v)
    doc.write(sw.annotation)


def _zips(tmp_path, spec):
    archived = deepcopy(spec)
    folder = tmp_path / "Супутник"
    folder.mkdir()
    for i, item in enumerate(archived["acquisitions"]):
        directory = Path(item["safe"])
        _grid(directory)
        item["safe"] = str(pack(directory, folder / f"{i}.zip", 8 if i else 0))
    return archived, folder


def test_inventory_orbits_footprints_and_master(tmp_path):
    spec = _safe_input(tmp_path, 2, 2)
    archived, directory = _zips(tmp_path, spec)
    result = project_inputs(None, [], directory)
    assert result["issues"] == [] and len(result["groups"]) == 1
    assert result["groups"][0]["date_count"] == 2
    assert result["groups"][0]["items"][0]["zip_cache_bytes"] == 0
    assert result["groups"][0]["items"][1]["zip_cache_bytes"] > 0
    assert not list(directory.glob("*.SAFE"))
    args = dict(swath="IW2", polarization="VV")
    date = spec["reference_date"]
    def inspect(job):
        items = job["acquisitions"]
        return (local_safe_inventory([item["safe"] for item in items], "IW2", "VV", date),
                master_preview(dict(**args, acquisition=items[1], date="20240113", burst=1)),
                coverage(dict(**args, acquisitions=items, reference_date=date, bursts=[0])))
    assert inspect(spec) == inspect(archived)
    eof = tmp_path / "orbit.EOF"
    make_eof(eof)
    identities = []
    for job in (spec, archived):
        source = job["acquisitions"][0]["safe"]
        assert _safe_epoch_date(source) == date
        sw = read_safe(source, orbit_file=eof)
        assert sw.orbit_source == "AUX_POEORB:orbit.EOF"
        identities.append(_safe_identity(source, sw))
    for key in ("manifest_sha256", "annotation_sha256", "acquisition_id", "platform", "start_utc", "stop_utc"):
        assert identities[0][key] == identities[1][key]
    assert isinstance(ArchiveMember.restore(identities[1]["annotation_source"]), ArchiveMember)


@pytest.mark.parametrize("auto", [False, True])
def test_preflight_reopens_original_no_cache(tmp_path, auto):
    spec = _safe_input(tmp_path, 3, 1)
    spec["auto_fetch_precise_orbits"] = auto
    archived, folder = _zips(tmp_path, spec)
    folder_plan = preflight_native_job(spec)
    plan = preflight_native_job(json.loads(json.dumps(archived)))
    assert plan["ready"] and plan["inventory"] == folder_plan["inventory"]
    assert len(plan["safe_archives"]) == 3
    assert plan["resource_estimate"]["safe_cache_bytes_upper_bound"] > 0
    assert all(not a["access"]["temporary_bytes"] for a in plan["safe_archives"])
    assert not list(tmp_path.rglob(".sarvex-safe-v1"))
    path = tmp_path / "preflight.json"
    path.write_text(json.dumps(plan))
    record = {"preflight_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    assert _archive_options(tmp_path, record, archived, None).mode == "stream"
    with (folder / "0.zip").open("ab") as out:
        out.write(b"changed")
    with pytest.raises(ProcessingError):
        _archive_options(tmp_path, record, archived, None)


def test_asf_completed_archive_is_selectable(tmp_path, monkeypatch):
    from insar_monitor import project_sar_inputs
    spec = _safe_input(tmp_path, 2, 2)
    parent = "S1A_IW_SLC__1SSV_20240101T000000_20240101T000025_010802_0159F8_6E39"
    folder = Path(spec["acquisitions"][0]["safe"]).rename(tmp_path / (parent + ".SAFE"))
    _grid(folder)
    archive = pack(folder, tmp_path / (parent + ".zip"), 8)
    monkeypatch.setattr(project_sar_inputs, "archive_source", lambda *_: (archive, parent, "0"*64))
    result = project_inputs(None, [{"id": "abc", "state": "COMPLETED", "kind": "asf_safe"}])
    assert not result["issues"]
    assert result["groups"][0]["items"][0]["path"] == str(archive)
    assert result["archives"][0]["territory_id"] == result["groups"][0]["territory_id"]


def test_queue_coreg_uses_project_cache_and_original_hashes(tmp_path, monkeypatch):
    from test_native_desktop import client_for, finish, use_source_tree_for_worker
    from test_desktop_preparation import prep
    from insar_monitor.processing.native_pipeline import run_native_job
    use_source_tree_for_worker(monkeypatch)
    spec = prep(_safe_input(tmp_path, 3, 1))
    archived, project = _zips(tmp_path, spec)
    baseline = tmp_path / "directory-run"
    run_native_job(spec, baseline)
    with client_for(tmp_path) as client:
        queue = client.app.state.queue
        monkeypatch.setattr(queue, "project_directory", lambda _: project)
        job = queue.submit(archived, project_id="1"*32)
        done = finish(queue, job["id"], timeout=60)
        assert done["state"] == "COMPLETED", done.get("error")
        root = Path(done["output_directory"]) / "safe_stack"
        doc = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        assert len(doc["safe_archives"]) == 3
        assert [a["access"]["mode"] for a in doc["safe_archives"]] == ["stored", "cache", "cache"]
        for item in archived["acquisitions"]:
            path = Path(item["safe"])
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            assert any(v["sha256"] == digest and Path(v["path"]).resolve() == path.resolve() for v in doc["inputs"])
        assert not list(project.rglob("*.SAFE"))
        assert len(list((project / ".sarvex-safe-v1").glob("*.tiff"))) == 2
        assert not list((tmp_path / "desktop").rglob("*.tiff"))
        arrays = list(root.rglob("*.npy"))
        assert arrays
        for path in arrays:
            reference = baseline / "safe_stack" / path.relative_to(root)
            assert np.load(path, allow_pickle=False).tobytes() == np.load(reference, allow_pickle=False).tobytes()


@pytest.mark.parametrize("method,epochs", [("sbas", 3), ("ps", 5)])
def test_directory_and_zip_downstream_controls(tmp_path, method, epochs):
    from insar_monitor.processing.native_pipeline import run_native_job
    from insar_monitor.processing.native_sbas_workflow import read_native_sbas_pixel
    from isce2_s1.archive_safe_reader import ArchiveOptions, archive_session
    from psinsar.io import read_result

    spec = _safe_input(tmp_path, epochs, 1, method=method)
    archived, project = _zips(tmp_path, spec)
    observations = []
    for name, job in [("folder", spec), ("zip", archived)]:
        out = tmp_path / ("run-" + name)
        with archive_session(ArchiveOptions(mode="auto", project=project)):
            result = run_native_job(job, out)
        assert result["scientific_acceptance"] is False
        root = out / result["products"][0]["directory"]
        if method == "sbas":
            values = read_native_sbas_pixel(root, 12, 20)["timeseries_m"]
            observations.append(np.asarray(values).tobytes())
        else:
            arrays = read_result(root / "result.h5").arrays
            observations.append((arrays["point_ids"].tobytes(), arrays["velocity_mm_year"].tobytes()))
    assert observations[0] == observations[1]


def test_worker_checks_receipt_and_pins_identity(tmp_path):
    from isce2_s1.archive_safe_reader import archive_session
    spec, project = _zips(tmp_path, _safe_input(tmp_path, 2, 1))
    plan = preflight_native_job(spec)
    plan["safe_cache_project"] = str(project)
    first = plan["safe_archives"][0]
    path = Path(first["source"]["path"])
    def options():
        payload = json.dumps(plan).encode()
        (tmp_path / "preflight.json").write_bytes(payload)
        return _archive_options(tmp_path, {"preflight_sha256": hashlib.sha256(payload).hexdigest()}, spec, None)
    first["expected_sha256"] = "0"*64
    with pytest.raises(ValueError, match="checksum"):
        options()
    first["expected_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    with archive_session(options()):
        path.rename(path.with_suffix(".old"))
        path.write_bytes(path.with_suffix(".old").read_bytes())
        with pytest.raises(ProcessingError, match="INPUT_CHANGED"):
            read_safe(path)
