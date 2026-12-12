from __future__ import annotations

import hashlib
import io
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from insar_monitor.orbits import OrbitAcquisitionError, fetch_precise_orbit


START = datetime(2021, 1, 5, 12, 0, tzinfo=timezone.utc)
STOP = datetime(2021, 1, 5, 12, 1, tzinfo=timezone.utc)


def _filename(generated="20210108T000000"):
    return ("S1A_OPER_AUX_POEORB_OPOD_" + generated
            + "_V20210104T000000_20210106T000000.EOF.zip")


def _eof(*, mission="Sentinel-1A", file_type="AUX_POEORB", stop="2021-01-06T00:00:00"):
    return f"""<?xml version="1.0"?>
<Earth_Explorer_File>
  <Earth_Explorer_Header><Fixed_Header>
    <Mission>{mission}</Mission><File_Type>{file_type}</File_Type>
    <Validity_Period>
      <Validity_Start>UTC=2021-01-04T00:00:00</Validity_Start>
      <Validity_Stop>UTC={stop}</Validity_Stop>
    </Validity_Period>
  </Fixed_Header></Earth_Explorer_Header>
  <Data_Block><List_of_OSVs count="3">
    <OSV><UTC>UTC=2021-01-04T00:00:00</UTC><X unit="m">7000000</X><Y unit="m">0</Y><Z unit="m">0</Z><VX unit="m/s">0</VX><VY unit="m/s">7000</VY><VZ unit="m/s">0</VZ></OSV>
    <OSV><UTC>UTC=2021-01-05T12:00:00</UTC><X unit="m">7000000</X><Y unit="m">0</Y><Z unit="m">0</Z><VX unit="m/s">0</VX><VY unit="m/s">7000</VY><VZ unit="m/s">0</VZ></OSV>
    <OSV><UTC>UTC=2021-01-06T00:00:00</UTC><X unit="m">7000000</X><Y unit="m">0</Y><Z unit="m">0</Z><VX unit="m/s">0</VX><VY unit="m/s">7000</VY><VZ unit="m/s">0</VZ></OSV>
  </List_of_OSVs></Data_Block>
</Earth_Explorer_File>""".encode("utf-8")


def _archive(filename, data=None):
    data = data if data is not None else _eof()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(filename.removesuffix(".zip"), data)
    return buffer.getvalue()


def _client(orbit_name=None, orbit_bytes=None, *, index_status=200):
    requested = []
    names = [orbit_name or _filename("20210108T000000"), _filename("20210107T000000")]

    def respond(request):
        requested.append(str(request.url))
        if request.url.path.endswith(".EOF.zip"):
            if request.url.path.endswith("/" + names[0]):
                payload = orbit_bytes if orbit_bytes is not None else _archive(names[0])
                return httpx.Response(200, content=payload, headers={"content-length": str(len(payload) if isinstance(payload, bytes) else len(payload))})
            return httpx.Response(404)
        if request.url.path.endswith("/2021/01/"):
            body = "<html><body>" + "".join(f'<a href="{name}">{name}</a>' for name in names) + "</body></html>"
            return httpx.Response(index_status, text=body if index_status == 200 else "missing")
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(respond)), requested, names


def test_precise_orbit_requires_explicit_confirmation_before_any_request(tmp_path):
    client, requested, _ = _client()
    with client:
        with pytest.raises(OrbitAcquisitionError, match="confirmation") as error:
            fetch_precise_orbit("S1A", START, STOP, tmp_path / "orbit", client=client)
    assert error.value.code == "ORBIT_CONFIRMATION_REQUIRED"
    assert requested == []
    assert not (tmp_path / "orbit").exists()


def test_fetch_selects_latest_covering_poeorb_and_reuses_verified_cache(tmp_path):
    client, requested, names = _client()
    output = tmp_path / "orbits"
    with client:
        first = fetch_precise_orbit("S1A", START, STOP, output, confirmed=True, client=client)
        first_request_count = len(requested)
        second = fetch_precise_orbit("S1A", START, STOP, output, confirmed=True, client=client)

    assert first["status"] == "POEORB_VERIFIED"
    assert first["selected"]["filename"] == names[0]
    assert first["selected"]["orbit_type"] == "POEORB"
    assert first["selected"]["vector_count"] == 3
    assert Path(first["eof_path"]).read_bytes() == _eof()
    assert first["eof_sha256"] == hashlib.sha256(_eof()).hexdigest()
    assert first["cache_hit"] is False
    assert second["cache_hit"] is True
    assert len(requested) == first_request_count + 3  # index pages only; no second archive fetch


@pytest.mark.parametrize(
    ("mission", "file_type", "stop", "expected_code"),
    [
        ("Sentinel-1B", "AUX_POEORB", "2021-01-06T00:00:00", "ORBIT_PLATFORM_MISMATCH"),
        ("Sentinel-1A", "AUX_RESORB", "2021-01-06T00:00:00", "ORBIT_TYPE_MISMATCH"),
        ("Sentinel-1A", "AUX_POEORB", "2021-01-05T00:00:00", "ORBIT_COVERAGE_MISMATCH"),
    ],
)
def test_rejects_wrong_platform_type_or_time_coverage(tmp_path, mission, file_type, stop, expected_code):
    name = _filename()
    client, _, _ = _client(orbit_name=name, orbit_bytes=_archive(name, _eof(mission=mission, file_type=file_type, stop=stop)))
    with client:
        with pytest.raises(OrbitAcquisitionError) as error:
            fetch_precise_orbit("S1A", START, STOP, tmp_path / "orbit", confirmed=True, client=client)
    assert error.value.code == expected_code
    assert not (tmp_path / "orbit" / name).exists()


def test_skips_missing_month_index_but_stays_on_esa_host(tmp_path):
    client, requested, names = _client()
    output = tmp_path / "orbits"
    with client:
        result = fetch_precise_orbit("S1A", START, STOP, output, confirmed=True, client=client)
    assert result["selected"]["filename"] == names[0]
    assert all(url.startswith("https://step.esa.int/") for url in requested)


def test_rejects_bad_platform_and_naive_times_without_network(tmp_path):
    client, requested, _ = _client()
    with client:
        with pytest.raises(ValueError, match="platform"):
            fetch_precise_orbit("S1E", START, STOP, tmp_path / "orbit", confirmed=True, client=client)
        with pytest.raises(ValueError, match="UTC offset"):
            fetch_precise_orbit("S1A", datetime(2021, 1, 5), STOP, tmp_path / "orbit", confirmed=True, client=client)
    assert requested == []


def test_cli_requires_confirmation_and_persists_receipt(tmp_path, monkeypatch, capsys):
    import insar_monitor.cli as cli

    output_dir = tmp_path / "poeorb"
    report = tmp_path / "receipt.json"
    calls = []

    def fake_fetch(platform, start, stop, directory, *, confirmed, progress):
        calls.append((platform, start, stop, Path(directory), confirmed))
        Path(directory).mkdir(parents=True)
        return {"status": "POEORB_VERIFIED", "platform": platform, "scientific_readiness": "NOT_VALIDATED"}

    monkeypatch.setattr(cli, "fetch_precise_orbit", fake_fetch)
    args = ["fetch-poeorb", "--platform", "S1A", "--start-utc", "2021-01-05T12:00:00Z",
        "--stop-utc", "2021-01-05T12:01:00Z", "--output-dir", str(output_dir), "--output", str(report)]
    with pytest.raises(SystemExit):
        cli.main(args)
    assert calls == []

    assert cli.main([*args, "--confirm"]) == 0
    assert calls == [("S1A", "2021-01-05T12:00:00Z", "2021-01-05T12:01:00Z", output_dir, True)]
    assert 'POEORB_VERIFIED' in report.read_text(encoding="utf-8")
    assert str(report) in capsys.readouterr().out


def test_accepts_esa_zip_with_verified_duplicate_internal_path(tmp_path):
    name = _filename()
    raw = _eof()
    buffer = io.BytesIO()
    nested = "var/www/auxdata/orbits/Sentinel-1/POEORB/S1A/2021/01/" + name.removesuffix(".zip")
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name.removesuffix(".zip"), raw)
        archive.writestr(nested, raw)
    client, _, _ = _client(orbit_name=name, orbit_bytes=buffer.getvalue())
    with client:
        result = fetch_precise_orbit("S1A", START, STOP, tmp_path / "orbit",
                                     confirmed=True, client=client)
    assert result["status"] == "POEORB_VERIFIED"
    assert Path(result["eof_path"]).read_bytes() == raw

@pytest.mark.parametrize("unsafe_prefix", ["../", "/tmp/", "var/www/other/"])
def test_rejects_noncanonical_nested_orbit_members(tmp_path, unsafe_prefix):
    name = _filename()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(unsafe_prefix + name.removesuffix(".zip"), _eof())
    client, _, _ = _client(orbit_name=name, orbit_bytes=buffer.getvalue())
    with client:
        with pytest.raises(OrbitAcquisitionError) as error:
            fetch_precise_orbit("S1A", START, STOP, tmp_path / "orbit",
                                confirmed=True, client=client)
    assert error.value.code == "ORBIT_ARCHIVE_CONTENTS"
