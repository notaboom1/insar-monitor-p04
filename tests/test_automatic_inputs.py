from __future__ import annotations

from copy import deepcopy
from datetime import timedelta
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from insar_monitor import automatic_inputs


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fixture(tmp_path, monkeypatch):
    from insar_monitor.processing import native_pipeline

    safes = []
    for instant in ("20250101T050000", "20250113T050000"):
        safe = tmp_path / (instant + ".SAFE")
        (safe / "annotation").mkdir(parents=True)
        (safe / "manifest.safe").write_bytes(("manifest-" + instant).encode())
        (safe / "annotation" / "iw2-vv.xml").write_bytes(("annotation-" + instant).encode())
        safes.append(safe)

    def fake_validate(specification, *, allow_missing_esd_prior=False):
        return deepcopy(specification)

    monkeypatch.setattr(native_pipeline, "validate_native_job", fake_validate)

    def fake_read_safe(path, swath, polarization, orbit_file=None, *, require_orbit_coverage=True):
        safe = Path(path).resolve()
        timestamp = safe.name[:15]
        start_dt = automatic_inputs.datetime.strptime(timestamp, "%Y%m%dT%H%M%S").replace(
            tzinfo=automatic_inputs.timezone.utc)
        start = start_dt.timestamp()
        annotation = safe / "annotation" / "iw2-vv.xml"
        burst = SimpleNamespace(sensing_start=start, sensing_stop=start + 20.0)
        return SimpleNamespace(safe_path=safe, annotation=annotation, acquisition_id=timestamp,
            platform="S1A", bursts=[burst])

    monkeypatch.setattr("isce2_s1.safe.read_safe", fake_read_safe)
    specification = {"schema_version": "insar-native-job/1", "kind": "safe_sbas",
        "auto_fetch_precise_orbits": True,
        "pair_config": {"swath": "IW2", "polarization": "VV"},
        "acquisitions": [{"safe": str(path)} for path in safes]}
    fetch_calls = []

    def fake_fetch(platform, start, stop, directory, **kwargs):
        fetch_calls.append((platform, start, stop, directory))
        directory.mkdir(parents=True, exist_ok=True)
        stem = f"{platform}_OPER_AUX_POEORB_OPOD_20250115T120000_V20241231T000000_20250131T000000.EOF"
        eof, archive = directory / stem, directory / (stem + ".zip")
        eof_bytes, archive_bytes = b"verified EOF specimen", b"verified ZIP specimen"
        eof.write_bytes(eof_bytes)
        archive.write_bytes(archive_bytes)
        before, after = start - timedelta(hours=1), stop + timedelta(hours=1)
        return {"schema_version": "insar-precise-orbit-receipt/1", "status": "POEORB_VERIFIED",
            "provider": "ESA_STEP", "platform": platform,
            "requested_interval_utc": {"start": start.isoformat(), "stop": stop.isoformat()},
            "selected": {"filename": archive.name, "orbit_type": "POEORB",
                         "valid_from_utc": before.isoformat(),
                         "valid_to_utc": after.isoformat()},
            "eof_path": str(eof.resolve()), "archive_path": str(archive.resolve()),
            "eof_sha256": _digest(eof_bytes), "archive_sha256": _digest(archive_bytes)}

    return specification, safes, fetch_calls, fake_fetch


def test_auto_orbits_are_fetched_once_and_hash_bound_for_resume(tmp_path, monkeypatch):
    specification, _, calls, fake_fetch = _fixture(tmp_path, monkeypatch)
    auxiliary = tmp_path / "job" / "auxiliary"

    first, first_receipt = automatic_inputs.prepare_native_job_inputs(specification, auxiliary,
        confirmed=True, fetcher=fake_fetch)
    assert len(calls) == 2
    assert all("orbit" in item for item in first["acquisitions"])
    assert first_receipt["entry_count"] == 2

    resumed, second_receipt = automatic_inputs.prepare_native_job_inputs(specification, auxiliary,
        confirmed=True, fetcher=lambda *args, **kwargs: pytest.fail("resume must not query ESA"))
    assert resumed == first
    assert second_receipt["manifest_sha256"] == first_receipt["manifest_sha256"]
    assert len(calls) == 2


def test_auto_orbit_manifest_rejects_changed_request_or_safe_metadata(tmp_path, monkeypatch):
    specification, safes, _, fake_fetch = _fixture(tmp_path, monkeypatch)
    auxiliary = tmp_path / "job" / "auxiliary"
    automatic_inputs.prepare_native_job_inputs(specification, auxiliary, confirmed=True, fetcher=fake_fetch)

    changed_request = deepcopy(specification)
    changed_request["reference_date"] = "20250101"
    with pytest.raises(automatic_inputs.AutomaticInputError, match="different SAFE request"):
        automatic_inputs.prepare_native_job_inputs(changed_request, auxiliary,
            confirmed=True, fetcher=lambda *args, **kwargs: pytest.fail("must reject changed request"))

    (safes[0] / "annotation" / "iw2-vv.xml").write_bytes(b"changed annotation")
    with pytest.raises(automatic_inputs.AutomaticInputError, match="SAFE and acquisition identity"):
        automatic_inputs.prepare_native_job_inputs(specification, auxiliary,
            confirmed=True, fetcher=lambda *args, **kwargs: pytest.fail("must reject changed SAFE"))


def test_auto_orbit_retrieval_requires_explicit_confirmation(tmp_path):
    with pytest.raises(automatic_inputs.AutomaticInputError, match="Explicit confirmation"):
        automatic_inputs.prepare_native_job_inputs({}, tmp_path / "auxiliary", confirmed=False)


def test_native_job_cli_requires_auxiliary_confirmation_and_uses_worker_preparation(tmp_path, monkeypatch, capsys):
    from insar_monitor import cli
    from insar_monitor.processing import native_pipeline

    specification_path = tmp_path / "safe-job.json"
    specification_path.write_text(json.dumps({"schema_version": "insar-native-job/1",
        "kind": "safe_sbas", "auto_fetch_precise_orbits": True}), encoding="utf-8")
    output = tmp_path / "native-result"
    monkeypatch.setattr(cli, "load_settings", lambda _path: SimpleNamespace(log_level="INFO"))
    monkeypatch.setattr(cli, "configure_logging", lambda _level: None)
    calls = []

    with pytest.raises(SystemExit) as caught:
        cli.main(["run-native-job", str(specification_path), "--output-dir", str(output)])
    assert caught.value.code == 2

    def prepare(spec, auxiliary, *, confirmed, progress):
        calls.append((spec, auxiliary, confirmed))
        return spec, {"manifest_sha256": "a" * 64, "entry_count": 2,
            "acquisition_ids": ["20250101T050000", "20250113T050000"]}

    monkeypatch.setattr(automatic_inputs, "prepare_native_job_inputs", prepare)
    monkeypatch.setattr(native_pipeline, "run_native_job", lambda spec, path, resume=False: {
        "schema_version": "insar-native-job-result/1", "state": "COMPLETED", "kind": spec["kind"]})
    status = cli.main(["run-native-job", str(specification_path), "--output-dir", str(output),
        "--confirm-auxiliary-downloads"])

    assert status == 0
    assert calls and calls[0][2] is True
    payload = json.loads(capsys.readouterr().out)
    assert payload["automatic_inputs"]["entry_count"] == 2
    assert payload["result"]["state"] == "COMPLETED"
