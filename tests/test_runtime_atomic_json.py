"""Atomic journal replacement and Windows sharing violations."""
import json
import os
from pathlib import Path
import threading

import pytest

from isce2_s1 import runtime


def test_transient_windows_sharing_violation_is_retried(tmp_path, monkeypatch):
    target = tmp_path / "manifest.json"
    replace = Path.replace
    calls = []

    def transient(self, destination):
        calls.append(self)
        if len(calls) < 3:
            error = PermissionError("sharing violation")
            error.winerror = 32
            raise error
        return replace(self, destination)

    monkeypatch.setattr(Path, "replace", transient)
    runtime.write_json(target, {"ok": True})
    assert len(calls) == 3
    assert json.loads(target.read_text(encoding="utf-8")) == {"ok": True}
    assert list(tmp_path.iterdir()) == [target]


def test_non_sharing_failure_is_not_hidden(tmp_path, monkeypatch):
    target = tmp_path / "manifest.json"
    def fail(self, destination):
        raise FileNotFoundError("missing destination")
    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(FileNotFoundError):
        runtime.write_json(target, {"ok": True})
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing semantics")
def test_real_windows_reader_without_delete_sharing(tmp_path):
    import ctypes
    from ctypes import wintypes
    target = tmp_path / "manifest.json"
    runtime.write_json(target, {"version": 1})
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateFileW(str(target), 0x80000000, 3, None, 3, 0x80, None)
    assert handle != wintypes.HANDLE(-1).value
    timer = threading.Timer(0.15, lambda: kernel.CloseHandle(handle))
    timer.start()
    try:
        runtime.write_json(target, {"version": 2})
    finally:
        timer.join()
    assert json.loads(target.read_text(encoding="utf-8")) == {"version": 2}
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.skipif(os.name != "nt", reason="Windows extended-length paths")
def test_windows_journal_long_path(tmp_path):
    directories = []
    current = tmp_path
    try:
        for _ in range(5):
            current = current / ("segment-" + "x" * 42)
            runtime._windows_long_path(current).mkdir()
            directories.append(current)
        target = current / "manifest.json"
        assert len(str(target)) > 260
        runtime.write_json(target, {"long_path": True})
        actual = runtime._windows_long_path(target)
        assert json.loads(actual.read_text(encoding="utf-8")) == {"long_path": True}
        actual.unlink()
    finally:
        for directory in reversed(directories):
            runtime._windows_long_path(directory).rmdir()
