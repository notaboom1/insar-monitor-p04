import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from insar_monitor.providers.cdse import (
    CDSE_BURSTS_URL,
    CDSE_TOKEN_URL,
    CdseAuthenticationError,
    CdseClient,
    CdseCredentials,
    CdseError,
    CdseProtocolError,
)


BURST_ID = "35d6ae34-dc97-4b63-ab6d-f62d78f978e3"
RECORD = {
    "Id": BURST_ID,
    "Name": "S1A-SLC-20210102T032040-200142-IW2-VV-194755",
    "ParentProductName": "S1B_IW_SLC__1SDV_20210102T032031_20210102T032058_024970_02F8C3_C081.SAFE",
    "PlatformSerialIdentifier": "B",
    "BurstId": 200142,
    "AbsoluteBurstId": 53631995,
    "SwathIdentifier": "IW2",
    "PolarisationChannels": "VV",
    "OrbitDirection": "ASCENDING",
    "RelativeOrbitNumber": 94,
    "ContentDate": {
        "Start": "2021-01-02T03:20:40.000Z",
        "End": "2021-01-02T03:20:41.000Z",
    },
}


def zip_bytes() -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("burst.txt", "CDSE TEST ONLY")
    return stream.getvalue()


def settings(tmp_path):
    from insar_monitor.download_config import DownloadSettings

    return DownloadSettings(cache_dir=tmp_path / "cache", reserve_free_bytes=0,
                            max_archive_bytes=1024 * 1024, max_transfer_bytes=1024 * 1024)


def client_for(handler, tmp_path, credentials=None):
    return CdseClient(client=httpx.Client(transport=httpx.MockTransport(handler)),
                      credentials=credentials or CdseCredentials(token="TOKEN"),
                      settings=settings(tmp_path))


def test_search_builds_safe_filters_and_normalises_burst(tmp_path):
    seen = {}

    def handler(request):
        seen.update(request.url.params.multi_items())
        return httpx.Response(200, json={"value": [RECORD]}, request=request)

    with client_for(handler, tmp_path) as client:
        result = client.search_bursts(
            parent_product_name=RECORD["ParentProductName"],
            start=datetime(2021, 1, 1, tzinfo=timezone.utc),
            end=datetime(2021, 1, 3, tzinfo=timezone.utc),
            polarization="vv", swath="iw2", orbit_direction="ascending",
            platform="S1B", relative_orbit=94, burst_id=200142, top=5,
            aoi={"type": "Polygon", "coordinates": [[[-147.8, 64.8], [-147.7, 64.8],
                    [-147.7, 64.85], [-147.8, 64.85], [-147.8, 64.8]]]},
        )

    assert result[0].id == BURST_ID
    assert result[0].platform_serial_identifier == "B"
    assert seen["$top"] == "5"
    assert "PlatformSerialIdentifier eq 'B'" in seen["$filter"]
    assert "OrbitDirection eq 'ASCENDING'" in seen["$filter"]
    assert "OData.CSC.Intersects(area=geography'SRID=4326;POLYGON" in seen["$filter"]
    assert "ParentProductName eq 'S1B_IW_SLC__1SDV_" in seen["$filter"]


def test_search_follows_catalogue_pagination_within_total_limit(tmp_path):
    calls = []

    def handler(request):
        calls.append(request.url)
        if request.url.params.get("page") == "2":
            return httpx.Response(200, json={"value": [RECORD]}, request=request)
        return httpx.Response(200, json={
            "value": [RECORD],
            "@odata.nextLink": "https://catalogue.dataspace.copernicus.eu/odata/v1/Bursts?page=2",
        }, request=request)

    with client_for(handler, tmp_path) as client:
        result = client.search_bursts(top=2)

    assert len(result) == 2
    assert len(calls) == 2


def test_download_preserves_bearer_across_manual_redirect(tmp_path):
    payload = zip_bytes()
    seen = []

    def handler(request):
        seen.append((request.method, request.url.host, request.headers.get("authorization")))
        if request.url == httpx.URL(f"{CDSE_BURSTS_URL}({BURST_ID})"):
            return httpx.Response(200, json=RECORD, request=request)
        if request.url == httpx.URL(f"{CDSE_BURSTS_URL}({BURST_ID})/$value"):
            return httpx.Response(302, headers={"Location": "https://bursts-processing.dataspace.copernicus.eu/job/1"}, request=request)
        if request.url == httpx.URL("https://bursts-processing.dataspace.copernicus.eu/job/1"):
            return httpx.Response(200, headers={"Content-Type": "application/zip"}, content=payload, request=request)
        return httpx.Response(404, request=request)

    output = tmp_path / "burst.zip"
    with client_for(handler, tmp_path) as client:
        result = client.download_burst(BURST_ID, output)

    assert output.read_bytes() == payload
    assert result["redirect_count"] == 1
    assert result["bytes"] == len(payload)
    assert seen[1] == ("POST", "catalogue.dataspace.copernicus.eu", "Bearer TOKEN")
    assert seen[2] == ("POST", "bursts-processing.dataspace.copernicus.eu", "Bearer TOKEN")
    assert not output.with_name("burst.zip.part").exists()


@pytest.mark.parametrize("redirect_url", [
    "https://evil.example/data",
    "https://dataspace.copernicus.eu.evil.example/data",
])
def test_download_rejects_unallowlisted_redirect_without_writing(tmp_path, redirect_url):
    def handler(request):
        if request.url.path.endswith("/$value"):
            return httpx.Response(302, headers={"Location": redirect_url}, request=request)
        return httpx.Response(200, json=RECORD, request=request)

    output = tmp_path / "burst.zip"
    with client_for(handler, tmp_path) as client, pytest.raises(CdseProtocolError, match="evil.example"):
        client.download_burst(BURST_ID, output, validate_catalogue=False)
    assert not output.exists()


def test_token_exchange_classifies_rejected_credentials_without_body(tmp_path):
    def handler(request):
        assert request.url == httpx.URL(CDSE_TOKEN_URL)
        assert b"password=secret" in request.content
        return httpx.Response(401, json={"error": "invalid_grant", "error_description": "secret details"}, request=request)

    with client_for(handler, tmp_path, CdseCredentials(username="user", password="secret")) as client:
        with pytest.raises(CdseAuthenticationError) as caught:
            client.access_token()
    assert caught.value.safe_details() == {
        "reason_code": "CDSE_INVALID_CREDENTIALS", "http_status": 401,
        "auth_host": "identity.dataspace.copernicus.eu", "auth_stage": "CDSE_TOKEN",
    }
    assert "secret" not in repr(caught.value)


@pytest.mark.parametrize("payload", [{}, {"access_token": ""}, {"access_token": 7}])
def test_token_exchange_classifies_missing_empty_and_wrong_type_tokens(tmp_path, payload):
    def handler(request):
        assert request.url == httpx.URL(CDSE_TOKEN_URL)
        return httpx.Response(200, json=payload, request=request)

    credentials = CdseCredentials(username="user", password="test-only-password")
    with client_for(handler, tmp_path, credentials) as client:
        with pytest.raises(CdseProtocolError) as caught:
            client.access_token()
    assert caught.value.safe_details() == {
        "reason_code": "CDSE_TOKEN_MISSING", "http_status": 200,
        "auth_host": "identity.dataspace.copernicus.eu", "auth_stage": "CDSE_TOKEN",
    }

def test_invalid_json_and_non_zip_are_rejected(tmp_path):
    def bad_json(request):
        return httpx.Response(200, content=b"not-json", headers={"Content-Type": "application/json"}, request=request)

    with client_for(bad_json, tmp_path) as client, pytest.raises(CdseProtocolError, match="invalid JSON"):
        client.get_burst(BURST_ID)

    def bad_zip(request):
        if request.url.path.endswith("/$value"):
            return httpx.Response(200, content=b"login", headers={"Content-Type": "application/zip"}, request=request)
        return httpx.Response(200, json=RECORD, request=request)

    output = tmp_path / "bad.zip"
    with client_for(bad_zip, tmp_path) as client, pytest.raises(CdseProtocolError, match="ZIP archive"):
        client.download_burst(BURST_ID, output)
    assert not output.exists()
    assert not output.with_name("bad.zip.part").exists()


def test_download_refuses_to_replace_existing_archive(tmp_path):
    def handler(request):
        if request.url.path.endswith("/$value"):
            pytest.fail("must not start a download when the destination already exists")
        return httpx.Response(200, json=RECORD, request=request)

    output = tmp_path / "burst.zip"
    output.write_bytes(b"keep me")
    with client_for(handler, tmp_path) as client, pytest.raises(CdseError, match="already exists"):
        client.download_burst(BURST_ID, output)
    assert output.read_bytes() == b"keep me"


def test_download_orbit_pair_checks_directions_and_reuses_token(tmp_path):
    descending_id = "aafd2d64-bd2c-4e92-9797-8321c7861ac9"
    payload = zip_bytes()
    token_calls = []
    seen_bearers = []

    def handler(request):
        if request.url == httpx.URL(CDSE_TOKEN_URL):
            token_calls.append(1)
            return httpx.Response(200, json={"access_token": "PAIR_TOKEN"}, request=request)
        if request.method == "GET":
            record = dict(RECORD)
            record["Id"] = descending_id if descending_id in request.url.path else BURST_ID
            record["OrbitDirection"] = "DESCENDING" if record["Id"] == descending_id else "ASCENDING"
            return httpx.Response(200, json=record, request=request)
        seen_bearers.append(request.headers.get("authorization"))
        if request.url.path.endswith("/$value"):
            burst_id = descending_id if descending_id in request.url.path else BURST_ID
            return httpx.Response(302, headers={
                "Location": f"https://bursts-processing.dataspace.copernicus.eu/{burst_id}"
            }, request=request)
        return httpx.Response(200, headers={"Content-Type": "application/zip"}, content=payload, request=request)

    credentials = CdseCredentials(username="user", password="secret")
    output_dir = tmp_path / "pair"
    with client_for(handler, tmp_path, credentials) as client:
        result = client.download_orbit_pair(BURST_ID, descending_id, output_dir)

    assert result["status"] == "CDSE_ORBIT_PAIR_RECEIVED"
    assert [item["direction"] for item in result["items"]] == ["ASCENDING", "DESCENDING"]
    assert len(token_calls) == 1
    assert seen_bearers == ["Bearer PAIR_TOKEN"] * 4
    assert all(Path(item["path"]).is_file() for item in result["items"])


def test_download_orbit_pair_rejects_wrong_direction_before_token_or_download(tmp_path):
    def handler(request):
        return httpx.Response(200, json=RECORD, request=request)

    with client_for(handler, tmp_path) as client, pytest.raises(CdseProtocolError, match="orbit directions"):
        client.download_orbit_pair(BURST_ID, "aafd2d64-bd2c-4e92-9797-8321c7861ac9", tmp_path / "pair")


def test_download_orbit_pair_preserves_success_when_other_direction_fails(tmp_path):
    descending_id = "aafd2d64-bd2c-4e92-9797-8321c7861ac9"
    payload = zip_bytes()

    def handler(request):
        if request.method == "GET":
            record = dict(RECORD)
            record["Id"] = descending_id if descending_id in request.url.path else BURST_ID
            record["OrbitDirection"] = "DESCENDING" if record["Id"] == descending_id else "ASCENDING"
            return httpx.Response(200, json=record, request=request)
        if request.url.path.endswith("/$value"):
            burst_id = descending_id if descending_id in request.url.path else BURST_ID
            return httpx.Response(302, headers={
                "Location": f"https://bursts-processing.dataspace.copernicus.eu/{burst_id}"
            }, request=request)
        if descending_id in request.url.path:
            return httpx.Response(401, request=request)
        return httpx.Response(200, headers={"Content-Type": "application/zip"}, content=payload, request=request)

    output_dir = tmp_path / "partial-pair"
    with client_for(handler, tmp_path) as client:
        result = client.download_orbit_pair(BURST_ID, descending_id, output_dir)

    assert result["status"] == "CDSE_ORBIT_PAIR_PARTIAL"
    assert Path(result["items"][0]["path"]).is_file()
    assert result["items"][1]["reason_code"] == "CDSE_AUTH_REQUIRED"
    assert not (output_dir / f"DESC-{descending_id}.zip").exists()


@pytest.mark.parametrize(("field", "value"), [
    ("BurstId", -3),
    ("BurstId", 3.7),
    ("BurstId", True),
    ("AbsoluteBurstId", 12.8),
    ("RelativeOrbitNumber", 999),
    ("RelativeOrbitNumber", 94.5),
])
def test_burst_record_rejects_non_integer_or_out_of_range_ids(field, value):
    from insar_monitor.providers.cdse import CdseBurst

    record = dict(RECORD)
    record[field] = value
    with pytest.raises(CdseProtocolError) as caught:
        CdseBurst.from_record(record)
    assert caught.value.reason_code == "CDSE_INVALID_BURST_METADATA"


@pytest.mark.parametrize(("start", "end"), [
    ("2021-01-02T03:20:40", "2021-01-02T03:20:41Z"),
    ("2021-01-02T03:20:40Z", "2021-01-02T03:20:39Z"),
    (None, "2021-01-02T03:20:41Z"),
    ("2021-01-02T03:20:40Z", None),
])
def test_burst_record_requires_ordered_explicit_utc_times(start, end):
    from insar_monitor.providers.cdse import CdseBurst

    record = {**RECORD, "ContentDate": {"Start": start, "End": end}}
    with pytest.raises(CdseProtocolError) as caught:
        CdseBurst.from_record(record)
    assert caught.value.reason_code == "CDSE_INVALID_BURST_METADATA"


def test_cdse_json_stream_stops_at_configured_response_limit(tmp_path):
    class Chunks(httpx.SyncByteStream):
        def __iter__(self):
            yield b'{"value":[]}'
            yield b" " * 1024

        def close(self):
            pass

    def handler(request):
        return httpx.Response(200, stream=Chunks(), headers={"Content-Type": "application/json"}, request=request)

    with client_for(handler, tmp_path) as client:
        client.max_response_bytes = 64
        with pytest.raises(CdseProtocolError) as caught:
            client.search_bursts(top=2)
    assert caught.value.reason_code == "CDSE_RESPONSE_TOO_LARGE"


def test_cdse_streaming_body_obeys_overall_deadline(tmp_path):
    import time
    from insar_monitor.download_config import DownloadSettings

    class SlowChunks(httpx.SyncByteStream):
        def __iter__(self):
            time.sleep(0.06)
            yield b'{"value":[]}'

        def close(self):
            pass

    def handler(request):
        return httpx.Response(200, stream=SlowChunks(), headers={"Content-Type": "application/json"}, request=request)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    settings_obj = DownloadSettings(cache_dir=tmp_path / "cache", reserve_free_bytes=0, deadline_s=0.03)
    with CdseClient(client=http, credentials=CdseCredentials(token="TOKEN"), settings=settings_obj) as client:
        with pytest.raises(CdseError) as caught:
            client.search_bursts(top=2)
    assert caught.value.reason_code == "CDSE_DEADLINE_EXCEEDED"


def test_cdse_archive_stream_without_length_is_byte_bounded(tmp_path):
    class Chunks(httpx.SyncByteStream):
        def __iter__(self):
            yield b"PK\x03\x04"
            yield b"x" * (1024 * 1024)

        def close(self):
            pass

    def handler(request):
        return httpx.Response(200, stream=Chunks(), headers={"Content-Type": "application/zip"}, request=request)

    output = tmp_path / "too-large.zip"
    with client_for(handler, tmp_path) as client, pytest.raises(CdseError) as caught:
        client.download_burst(BURST_ID, output, validate_catalogue=False)
    assert caught.value.reason_code == "CDSE_ARCHIVE_TOO_LARGE"
    assert not output.exists()
    assert not output.with_name(output.name + ".part").exists()


def test_cdse_pair_uses_one_deadline_for_metadata_and_downloads(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from insar_monitor.download_config import DownloadSettings
    from insar_monitor.providers import cdse as cdse_module

    clock = [0.0]
    monkeypatch.setattr(cdse_module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    calls = []

    def handler(request):
        calls.append(request)
        clock[0] += 0.03
        record = dict(RECORD)
        record["Id"] = "aafd2d64-bd2c-4e92-9797-8321c7861ac9" if len(calls) == 2 else BURST_ID
        record["OrbitDirection"] = "DESCENDING" if len(calls) == 2 else "ASCENDING"
        return httpx.Response(200, json=record, request=request)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    config = DownloadSettings(cache_dir=tmp_path / "cache", reserve_free_bytes=0, deadline_s=0.05)
    with CdseClient(client=http, credentials=CdseCredentials(token="TOKEN"), settings=config) as client:
        with pytest.raises(CdseError) as caught:
            client.download_orbit_pair(BURST_ID, "aafd2d64-bd2c-4e92-9797-8321c7861ac9", tmp_path / "pair")
    assert caught.value.reason_code == "CDSE_DEADLINE_EXCEEDED"
    # Each metadata response consumes 30 ms from the same 50 ms pair budget;
    # expiry during the second response must prevent the first download.
    assert len(calls) == 2
    assert client.request_count == len(calls)


def test_cdse_disk_preflight_rejects_before_network(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import insar_monitor.providers.cdse as cdse_module

    def handler(request):
        pytest.fail("disk preflight must run before starting the download")

    monkeypatch.setattr(cdse_module.shutil, "disk_usage", lambda _path: SimpleNamespace(free=0))
    output = tmp_path / "disk-full.zip"
    with client_for(handler, tmp_path) as client, pytest.raises(CdseError) as caught:
        client.download_burst(BURST_ID, output, validate_catalogue=False)
    assert caught.value.reason_code == "CDSE_DISK_PREFLIGHT_FAILED"


def test_cdse_redirect_attempts_consume_physical_request_budget(tmp_path):
    calls = []
    from insar_monitor.download_config import DownloadSettings

    def handler(request):
        calls.append(request)
        return httpx.Response(302, headers={"Location": "https://zipper.dataspace.copernicus.eu/job/1"}, request=request)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    config = DownloadSettings(cache_dir=tmp_path / "cache", reserve_free_bytes=0, max_requests=2)
    with CdseClient(client=http, credentials=CdseCredentials(token="TOKEN"), settings=config) as client:
        with pytest.raises(CdseError) as caught:
            client.download_burst(BURST_ID, tmp_path / "redirect.zip", validate_catalogue=False)
    assert caught.value.reason_code == "CDSE_REQUEST_BUDGET"
    assert len(calls) == 2
    assert client.request_count == 2


def test_cdse_download_never_overwrites_output_created_during_request(tmp_path):
    payload = zip_bytes()
    output = tmp_path / "raced.zip"

    def handler(request):
        output.write_bytes(b"winner")
        return httpx.Response(200, headers={"Content-Type": "application/zip"}, content=payload, request=request)

    with client_for(handler, tmp_path) as client, pytest.raises(CdseError) as caught:
        client.download_burst(BURST_ID, output, validate_catalogue=False)
    assert caught.value.reason_code == "CDSE_OUTPUT_EXISTS"
    assert output.read_bytes() == b"winner"
    assert not output.with_name(output.name + ".part").exists()


def test_cdse_two_writers_cannot_publish_over_each_other(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    payload = zip_bytes()
    output = tmp_path / "concurrent.zip"

    def handler(request):
        return httpx.Response(200, headers={"Content-Type": "application/zip"}, content=payload, request=request)

    def download():
        with client_for(handler, tmp_path) as client:
            try:
                return client.download_burst(BURST_ID, output, validate_catalogue=False)["status"]
            except CdseError as exc:
                return exc.reason_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _index: download(), range(2)))

    assert results.count("CDSE_BURST_ARCHIVE_RECEIVED") == 1
    assert sum(value in {"CDSE_OUTPUT_EXISTS", "CDSE_OUTPUT_PARTIAL_EXISTS"} for value in results) == 1
    assert output.read_bytes() == payload
    assert not output.with_name(output.name + ".part").exists()


def test_cdse_download_preserves_unowned_partial_and_does_not_request(tmp_path):
    def handler(request):
        pytest.fail("stale partial must fail closed before network access")

    output = tmp_path / "stale.zip"
    partial = output.with_name(output.name + ".part")
    partial.write_bytes(b"unowned")
    with client_for(handler, tmp_path) as client, pytest.raises(CdseError) as caught:
        client.download_burst(BURST_ID, output, validate_catalogue=False)
    assert caught.value.reason_code == "CDSE_OUTPUT_PARTIAL_EXISTS"
    assert partial.read_bytes() == b"unowned"

