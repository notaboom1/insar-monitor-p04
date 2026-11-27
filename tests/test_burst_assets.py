"""Synthetic TIFF/XML transport contracts; no provider traffic."""
import httpx
import pytest

from insar_monitor.burst_assets import BurstAssetDownloader
from insar_monitor.download_config import DownloadSettings
from insar_monitor.models import Scene
from insar_monitor.transfer import Credentials, DownloadError, IntegrityError
from test_multiburst import two_epoch_two_burst_plan


def scene():
    value = Scene.model_validate(two_epoch_two_burst_plan()["burst_products"][0])
    base = f"https://sentinel1-burst.asf.alaska.edu/{value.parent_slc_id}/{value.subswath}/{value.polarization}/{value.burst_index}"
    return value.model_copy(update={"url": base + ".tiff", "additional_urls": [base + ".xml"]})


class Stream(httpx.SyncByteStream):
    def __init__(self, chunks, fail=False):
        self.chunks, self.fail = chunks, fail
    def __iter__(self):
        yield from self.chunks
        if self.fail:
            raise httpx.ReadError("synthetic interruption")


def downloader(tmp_path, handler, **changes):
    settings = DownloadSettings(cache_dir=tmp_path / "cache", reserve_free_bytes=0,
        retries=0, max_archive_bytes=4096, max_transfer_bytes=8192, poll_interval_s=0.001)
    settings = settings.model_copy(update=changes)
    result = BurstAssetDownloader(settings, client=httpx.Client(transport=httpx.MockTransport(handler)), credentials=Credentials())
    result._authenticated = True
    return result


def test_tiff_range_resume_and_offline_cache(tmp_path):
    data = b"II*\0" + b"x" * 200
    selected = scene()
    requests = []
    def handler(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(200, headers={"content-type": "image/tiff", "content-length": str(len(data)), "etag": '"strong"'},
                                  stream=Stream([data[:40]], fail=True))
        assert request.headers["range"] == "bytes=40-"
        assert request.headers["if-range"] == '"strong"'
        return httpx.Response(206, headers={"content-type": "image/tiff", "content-length": str(len(data)-40),
            "content-range": f"bytes 40-{len(data)-1}/{len(data)}", "etag": '"strong"'}, stream=Stream([data[40:]]))
    transport = downloader(tmp_path, handler)
    try:
        with pytest.raises(DownloadError, match="interrupted"):
            transport.fetch_asset(selected, "tiff")
        receipt = transport.fetch_asset(selected, "tiff")
        assert receipt["resumed_from_bytes"] == 40
        assert transport.response_budget.consumed == len(data)
        from pathlib import Path
        assert Path(receipt["path"]).read_bytes() == data
        assert transport.fetch_asset(selected, "tiff", offline=True)["cache_hit"]
        assert len(requests) == 2
        Path(receipt["path"]).write_bytes(b"corrupt")
        with pytest.raises(IntegrityError):
            transport.fetch_asset(selected, "tiff", offline=True)
    finally:
        transport.close()


@pytest.mark.parametrize("body,content_type", [(b"<burst/>", "text/xml"), (b"<html/>", "text/html"),
    (b'<!DOCTYPE burst [<!ENTITY x "secret">]><burst>&x;</burst>', "text/xml")])
def test_xml_wrapper_and_unsafe_inputs(tmp_path, body, content_type):
    transport = downloader(tmp_path, lambda r: httpx.Response(200,
        headers={"content-type": content_type, "content-length": str(len(body))}, stream=Stream([body])))
    try:
        if body == b"<burst/>":
            assert transport.fetch_asset(scene(), "xml")["bytes"] == len(body)
        else:
            with pytest.raises(DownloadError):
                transport.fetch_asset(scene(), "xml")
    finally:
        transport.close()


def test_identity_and_incomplete_offline_cache_never_send(tmp_path):
    transport = downloader(tmp_path, lambda r: pytest.fail("must not send"))
    selected = scene()
    try:
        with pytest.raises(IntegrityError):
            transport.fetch_asset(selected.model_copy(update={"url": selected.url.replace(".tiff", ".zip")}), "tiff")
        with pytest.raises(DownloadError, match="incomplete"):
            transport.fetch_asset(selected, "tiff", offline=True)
    finally:
        transport.close()


def test_explicit_local_import_has_zero_traffic(tmp_path):
    source = tmp_path / "source.xml"
    source.write_bytes(b"<burst/>")
    transport = downloader(tmp_path, lambda r: pytest.fail("must not send"))
    try:
        transport.import_local_asset(scene(), "xml", source)
        result = transport.fetch_asset(scene(), "xml", offline=True)
        assert result["origin"] == "EXPLICIT_LOCAL_INPUT_COPY_NOT_LIVE_DOWNLOAD"
        assert transport.response_budget.consumed == 0
        assert source.read_bytes() == b"<burst/>"
    finally:
        transport.close()


def test_invalid_local_import_can_retry_same_cache_key(tmp_path):
    source = tmp_path / "source.xml"
    source.write_bytes(b"<not-burst/>")
    transport = downloader(tmp_path, lambda r: pytest.fail("must not send"))
    try:
        with pytest.raises(IntegrityError, match="Expected ASF burst"):
            transport.import_local_asset(scene(), "xml", source)
        source.write_bytes(b"<burst/>")
        receipt = transport.import_local_asset(scene(), "xml", source)
        assert receipt["bytes"] == len(b"<burst/>")
        assert not list((tmp_path / "cache").rglob("import.part"))
    finally:
        transport.close()


def test_local_import_recovers_publish_before_receipt(tmp_path):
    source = tmp_path / "source.xml"
    source.write_bytes(b"<burst/>")
    transport = downloader(tmp_path, lambda r: pytest.fail("must not send"))
    try:
        _, _, root = transport._spec(scene(), "xml")
        root.mkdir(parents=True)
        (root / "asset.xml").write_bytes(source.read_bytes())
        receipt = transport.import_local_asset(scene(), "xml", source)
        assert receipt["sha256"]
        assert (root / "receipt.json").is_file()
    finally:
        transport.close()
