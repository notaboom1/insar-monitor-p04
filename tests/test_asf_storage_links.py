import hashlib
import os

import pytest

from insar_monitor import asf_cart, multiburst_runner


def test_stack_retention_links_and_counts_once(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    source = cache / "asset.tiff"
    source.write_bytes(b"verified input")
    epoch = tmp_path / "output" / "epoch"
    epoch.mkdir(parents=True)
    receipt = {"path": str(source), "filename": "scene.tiff", "bytes": source.stat().st_size,
               "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
    try:
        retained = multiburst_runner._retain_stack_asset(receipt, epoch)
    except multiburst_runner.MultiBurstExecutionError as exc:
        if isinstance(exc.__cause__, OSError):
            pytest.skip("Hard links unavailable on the test filesystem")
        raise
    assert os.path.samefile(source, retained)
    assert multiburst_runner._combined_tree_bytes(cache, epoch) == source.stat().st_size


def test_stack_does_not_copy_when_link_fails(tmp_path, monkeypatch):
    source = tmp_path / "asset"
    source.write_bytes(b"input")
    epoch = tmp_path / "epoch"
    epoch.mkdir()
    receipt = {"path": str(source), "filename": "scene.tiff", "bytes": 5,
               "sha256": hashlib.sha256(b"input").hexdigest()}
    def fail_link(*args):
        raise OSError("unsupported")
    monkeypatch.setattr(os, "link", fail_link)
    with pytest.raises(multiburst_runner.MultiBurstExecutionError, match="no duplicate"):
        multiburst_runner._retain_stack_asset(receipt, epoch)
    assert not list((epoch / "input-assets").iterdir())
    assert source.read_bytes() == b"input"


def test_safe_does_not_copy_when_link_fails(tmp_path, monkeypatch):
    source = tmp_path / "asset.zip"
    source.write_bytes(b"archive")
    class Downloader:
        def __init__(self, *args, **kwargs):
            pass
        def fetch(self, *args):
            return {"path": str(source), "sha256": hashlib.sha256(b"archive").hexdigest()}
        def close(self):
            pass
    def fail_link(*args):
        raise OSError("unsupported")
    monkeypatch.setattr(asf_cart, "SafeArchiveDownloader", Downloader)
    monkeypatch.setattr(os, "link", fail_link)
    output = tmp_path / "output"
    with pytest.raises(asf_cart.DownloadError, match="додаткову копію не створено"):
        asf_cart.download_safe("S1A_IW_SLC__1SDV_20250101T000000_20250101T000030_000001_000001_ABCD",
                              output, None)
    assert not list(output.iterdir())
    assert source.read_bytes() == b"archive"
