import importlib.util
from pathlib import Path
import os

import pytest

from insar_monitor.desktop import default_data_directory

spec = importlib.util.spec_from_file_location(
    "storage_audit", Path(__file__).resolve().parents[1] / "scripts/sarvex_storage_audit.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def test_storage_override(monkeypatch, tmp_path):
    monkeypatch.setenv("SARVEX_DATA_DIRECTORY", str(tmp_path))
    assert default_data_directory() == tmp_path
    monkeypatch.setenv("SARVEX_DATA_DIRECTORY", "relative")
    with pytest.raises(ValueError, match="absolute"):
        default_data_directory()


def test_default_storage_without_override(monkeypatch, tmp_path):
    monkeypatch.delenv("SARVEX_DATA_DIRECTORY", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert default_data_directory().parent == tmp_path


def test_inventory_counts_hardlinks_once(tmp_path):
    original = tmp_path / "original"
    original.write_bytes(b"12345")
    try:
        os.link(original, tmp_path / "linked")
    except OSError:
        pytest.skip("Hard links unavailable")
    assert audit.inventory(tmp_path)["unique_logical_bytes"] == 5
