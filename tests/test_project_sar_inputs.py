from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import stat
from types import SimpleNamespace
import zipfile

import pytest

from insar_monitor import project_sar_inputs as inputs
from insar_monitor.transfer import IntegrityError


PARENT = "S1C_IW_SLC__1SSV_20261216T161913_20261216T161938_010802_0159F8_6E39"


def make_zip(path, extra=None):
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(PARENT + ".SAFE/manifest.safe", "<manifest/>")
        archive.writestr(PARENT + ".SAFE/measurement/data.tiff", b"sample")
        if extra:
            archive.writestr(*extra)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_parent_polarization_and_date():
    assert inputs.parent_info(PARENT) == {
        "platform": "S1C", "date": "20261216", "polarizations": ["VV"]
    }
    assert inputs.parent_info(PARENT.replace("1SSV", "1SDV"))["polarizations"] == ["VV", "VH"]
    with pytest.raises(ValueError):
        inputs.parent_info("../outside")


def test_unpack_checks_hash_and_publishes_atomically(tmp_path, monkeypatch):
    monkeypatch.setattr(inputs, "check_disk", lambda *args: {})
    archive = tmp_path / "safe.zip"
    digest = make_zip(archive)
    output = tmp_path / "output"
    output.mkdir()
    with pytest.raises(ValueError, match="checksum"):
        inputs.unpack_archive(archive, PARENT, "0" * 64, output, lambda: False, lambda _: None)
    assert not list(output.iterdir())
    report = inputs.unpack_archive(archive, PARENT, digest, output, lambda: False, lambda _: None)
    assert report["status"] == "SAFE_UNPACKED_NOT_SCIENTIFICALLY_VALIDATED"
    assert (output / "unpacked" / (PARENT + ".SAFE") / "manifest.safe").is_file()
    with pytest.raises(ValueError, match="already exists"):
        inputs.unpack_archive(archive, PARENT, digest, output, lambda: False, lambda _: None)


@pytest.mark.parametrize("member", ["../outside", PARENT + ".SAFE/../../outside", "other.SAFE/manifest.safe"])
def test_reject_unsafe_archive(tmp_path, member):
    archive = tmp_path / "safe.zip"
    make_zip(archive, (member, b"x"))
    with pytest.raises((ValueError, IntegrityError)):
        inputs.inspect_archive(archive, PARENT)


def test_reject_zip_symlink(tmp_path):
    entry = zipfile.ZipInfo(PARENT + ".SAFE/link")
    entry.create_system = 3
    entry.external_attr = (stat.S_IFLNK | 0o777) << 16
    archive = tmp_path / "safe.zip"
    make_zip(archive, (entry, "outside"))
    with pytest.raises(ValueError):
        inputs.inspect_archive(archive, PARENT)


def test_cancel_unpack_removes_staging(tmp_path, monkeypatch):
    monkeypatch.setattr(inputs, "check_disk", lambda *args: {})
    archive = tmp_path / "safe.zip"
    digest = make_zip(archive)
    output = tmp_path / "output"
    output.mkdir()
    with pytest.raises(InterruptedError):
        inputs.unpack_archive(archive, PARENT, digest, output, lambda: True, lambda _: None)
    assert not list(output.iterdir())


def test_owned_path_accepts_windows_extended_local_path(tmp_path):
    root = tmp_path / "output"
    root.mkdir()
    item = root / "image.SAFE"
    item.mkdir()
    value = Path("\\\\?\\" + str(item)) if os.name == "nt" else item
    assert inputs.owned_path(root, value, ".SAFE").is_dir()
    outside = tmp_path / "outside.SAFE"
    outside.mkdir()
    with pytest.raises(ValueError):
        inputs.owned_path(root, outside, ".SAFE")


def test_project_groups_bursts_by_date_and_polarization(tmp_path, monkeypatch):
    from insar_monitor import ingestion

    scenes = {}
    records = []
    for n, day in enumerate((16, 16, 10)):
        job_id = str(n)
        output = tmp_path / job_id / "output"
        safe = output / "burst-download" / (str(n) + ".SAFE")
        safe.mkdir(parents=True)
        report = {"status": "DOWNLOADED_AND_STRUCTURALLY_VALIDATED",
                  "granule_id": job_id, "validation": {"safe_path": str(safe)}}
        import json
        path = output / "asf-burst-report.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        records.append({"id": job_id, "kind": "asf_burst", "state": "COMPLETED",
                        "result": {"asf_burst_report": {"filename": path.name,
                         "report_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}}})
        scenes[job_id] = SimpleNamespace(granule_id=job_id, acquired_at=datetime(2026, 12, day, tzinfo=timezone.utc),
            full_burst_id="029_060464_IW2", platform="Sentinel-1C",
            direction="ASCENDING", relative_orbit=29, subswath="IW2", polarization="VV")
    queue = SimpleNamespace(_directory=lambda job: tmp_path / job,
        request=lambda job: {"plan": job, "stack_index": 0, "epoch_index": 0, "burst_index": 0})
    monkeypatch.setattr(ingestion, "select_burst", lambda job, *args: (scenes[job], None))
    result = inputs.project_inputs(queue, records)
    assert result["issues"] == []
    assert len(result["groups"]) == 1
    assert result["groups"][0]["date_count"] == 2
    assert len(result["groups"][0]["items"]) == 3


def test_project_folder_discovers_local_safe(tmp_path):
    safe = tmp_path / "data" / "example.SAFE"
    (safe / "annotation").mkdir(parents=True)
    (safe / "measurement").mkdir()
    (safe / "manifest.safe").write_text(
        "<root><relativeOrbitNumber>29</relativeOrbitNumber><pass>ASCENDING</pass></root>", encoding="utf-8")
    (safe / "annotation" / "channel.xml").write_text(
        "<root><adsHeader><missionId>S1C</missionId><productType>SLC</productType><mode>IW</mode><swath>IW2</swath>"
        "<polarisation>VV</polarisation><startTime>2026-12-16T16:19:13</startTime></adsHeader>"
        "<swathTiming><burstList><burst/><burst/></burstList></swathTiming></root>", encoding="utf-8")
    (safe / "measurement" / "channel.tiff").write_bytes(b"test")
    result = inputs.project_inputs(None, [], tmp_path)
    assert not result["issues"]
    group = result["groups"][0]
    assert (group["orbit"], group["swath"], group["polarization"], group["identity"]) == (29, "IW2", "VV", "SAFE")
    assert group["items"][0]["date"] == "20261216"


def test_groups_keep_orbits_platforms_and_burst_ids_separate(tmp_path, monkeypatch):
    from insar_monitor import ingestion

    specs = [
        ("Sentinel-1C", "ASCENDING", 29, "029_060464_IW2", 10),
        ("Sentinel-1C", "ASCENDING", 29, "029_060464_IW2", 16),
        ("Sentinel-1C", "ASCENDING", 29, "029_060465_IW2", 16),
        ("Sentinel-1C", "DESCENDING", 153, "153_327235_IW2", 16),
        ("Sentinel-1A", "ASCENDING", 29, "029_060464_IW2", 16),
    ]
    scenes = {
        str(i): SimpleNamespace(platform=p, direction=d, relative_orbit=o, full_burst_id=b,
            subswath="IW2", polarization="VV", granule_id=str(i),
            acquired_at=datetime(2026, 12, day, tzinfo=timezone.utc))
        for i, (p, d, o, b, day) in enumerate(specs)
    }
    monkeypatch.setattr(ingestion, "select_burst", lambda plan, *args: (scenes[plan], None))
    monkeypatch.setattr(inputs, "report_for", lambda q, r, *args: (
        {"granule_id": r["id"], "status": "DOWNLOADED_AND_STRUCTURALLY_VALIDATED",
         "validation": {"safe_path": str(tmp_path / (r["id"] + ".SAFE"))}}, tmp_path))
    monkeypatch.setattr(inputs, "owned_path", lambda root, path, suffix=None: Path(path))
    queue = SimpleNamespace(request=lambda job: {
        "plan": job, "stack_index": 0, "epoch_index": 0, "burst_index": 0})
    records = [{"id": i, "kind": "asf_burst", "state": "COMPLETED"} for i in scenes]
    result = inputs.project_inputs(queue, records)
    assert not result["issues"]
    assert len(result["groups"]) == 4
    assert sorted(g["date_count"] for g in result["groups"]) == [1, 1, 1, 2]
    for group in result["groups"]:
        members = [scenes[item["job_id"]] for item in group["items"]]
        assert len({(s.platform, s.direction, s.relative_orbit, s.full_burst_id) for s in members}) == 1


def test_unpacked_safe_only_advertises_observed_channels(tmp_path, monkeypatch):
    output = tmp_path / "output"
    safe = output / "unpacked" / (PARENT + ".SAFE")
    safe.mkdir(parents=True)
    manifest = safe / "manifest.safe"
    manifest.write_text("<manifest/>", encoding="utf-8")
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    monkeypatch.setattr(inputs, "report_for", lambda *args: (
        {"parent_slc_id": PARENT, "manifest_sha256": digest}, output))
    item = {"job_id": "local", "date": "20261216", "name": safe.name,
            "path": str(safe), "kind": "SAFE"}
    monkeypatch.setattr(inputs, "folder_inputs", lambda root: (
        [(item, "ASCENDING", 29, "IW2", "VV", "SAFE", "S1C", None)], []))
    queue = SimpleNamespace(request=lambda job: {"source_job_id": "source"})
    result = inputs.project_inputs(queue, [{"id": "unpacked", "kind": "asf_unpack", "state": "COMPLETED"}])
    assert not result["issues"]
    assert [(g["swath"], g["polarization"]) for g in result["groups"]] == [("IW2", "VV")]


def test_territories_split_coverage_and_keep_directions_separate():
    def footprint(x, y):
        return {"type": "Polygon", "coordinates": [[
            [x, y], [x + 1, y], [x + 1, y + 1], [x, y + 1], [x, y]]]}

    def group(key, direction, locations):
        return {"key": key, "identity": "SAFE", "direction": direction,
            "items": [{"path": key + str(i), "date": f"202401{i + 1:02}",
                       "_footprint": footprint(x, y)} for i, (x, y) in enumerate(locations)]}

    groups = [group("asc", "ASCENDING", [(30, 50)] * 2),
              group("desc", "DESCENDING", [(30, 50)] * 3 + [(40, 55)] * 5)]
    result, areas = inputs.inventory_territories(groups)
    assert sorted(a["file_count"] for a in areas) == [5, 5]
    assert sorted(g["date_count"] for g in result) == [2, 3, 5]
    assert len({g["territory_id"] for g in result if g["key"].startswith("desc|")}) == 2
    assert all("_footprint" not in i for g in result for i in g["items"])


def test_unknown_footprints_are_not_merged_by_date_or_orbit():
    groups = [{"key": "safe", "identity": "SAFE", "items": [
        {"path": "one", "date": "20240101"}, {"path": "two", "date": "20240102"}]}]
    result, areas = inputs.inventory_territories(groups)
    assert len(result) == len(areas) == 2
    assert all(a["center"] is None for a in areas)


def test_archive_metadata_is_grouped_without_unpacking(tmp_path, monkeypatch):
    grid = "".join(
        f"<geolocationGridPoint><longitude>{x}</longitude><latitude>{y}</latitude></geolocationGridPoint>"
        for x, y in [(30, 50), (31, 50), (31, 51), (30, 51)]
    )
    xml = ("<root><adsHeader><missionId>S1C</missionId><productType>SLC</productType>"
           "<mode>IW</mode></adsHeader><geolocationGrid><geolocationGridPointList>" + grid +
           "</geolocationGridPointList></geolocationGrid></root>")
    archive = tmp_path / "safe.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(PARENT + ".SAFE/manifest.safe",
                   "<root><relativeOrbitNumber>29</relativeOrbitNumber><pass>ASCENDING</pass></root>")
        z.writestr(PARENT + ".SAFE/annotation/channel.xml", xml)
    monkeypatch.setattr(inputs, "archive_source", lambda *args: (archive, PARENT, "0" * 64))
    footprint = inputs.archive_footprint(str(archive), archive.stat().st_size, archive.stat().st_mtime_ns, PARENT)
    item = {"job_id": "local", "date": "20261210", "name": "local.SAFE", "path": "local.SAFE",
            "kind": "SAFE", "_footprint": footprint["footprint"]}
    monkeypatch.setattr(inputs, "folder_inputs", lambda *args: (
        [(item, "ASCENDING", 29, "IW2", "VV", "SAFE", "S1C", None)], []))
    result = inputs.project_inputs(None, [{"id": "archive", "kind": "asf_safe", "state": "COMPLETED"}], tmp_path)
    assert not result["issues"]
    assert len(result["groups"]) == 1
    assert result["archives"][0]["territory_id"] == result["groups"][0]["territory_id"]
    assert archive.exists()


def test_project_discovers_completed_managed_safe_cache(tmp_path):
    import json
    url, filename = "https://example.invalid/product", PARENT + ".zip"
    key = hashlib.sha256((url + "\0" + filename).encode()).hexdigest()
    entry = tmp_path / "SAR/ASF/cache/asf-safe-cache" / key
    entry.mkdir(parents=True)
    archive = entry / "asset.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(PARENT + ".SAFE/manifest.safe",
                   "<root><relativeOrbitNumber>29</relativeOrbitNumber><pass>ASCENDING</pass></root>")
        for swath in ("IW1", "IW2", "IW3"):
            stem = swath.lower()
            z.writestr(PARENT + ".SAFE/annotation/" + stem + ".xml",
                "<root><adsHeader><missionId>S1C</missionId><productType>SLC</productType>"
                "<mode>IW</mode><swath>" + swath + "</swath><polarisation>VV</polarisation>"
                "<startTime>2026-12-16T16:19:13</startTime></adsHeader>"
                "<swathTiming><burstList><burst/><burst/></burstList></swathTiming></root>")
            z.writestr(PARENT + ".SAFE/measurement/" + stem + ".tiff", b"sample")
    receipt = {"filename": filename, "source_url": url, "status": "ARCHIVE_COMPLETE_UNVALIDATED",
               "bytes": archive.stat().st_size, "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}
    (entry / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    result = inputs.project_inputs(None, [], tmp_path)
    assert not result["issues"]
    assert {g["swath"] for g in result["groups"]} == {"IW1", "IW2", "IW3"}
    assert all(g["items"][0]["name"] == filename for g in result["groups"])
    assert all(g["items"][0]["path"] == str(archive.resolve()) for g in result["groups"])
    receipt["bytes"] += 1
    (entry / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    result = inputs.project_inputs(None, [], tmp_path)
    assert not result["groups"]
    assert result["issues"]
    assert archive.exists()
