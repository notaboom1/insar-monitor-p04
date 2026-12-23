import hashlib
import os

import pytest

from isce2_s1 import storage
from isce2_s1.errors import ProcessingError


def entry(path):
    data = path.read_bytes()
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def require_links(tmp_path):
    source, link = tmp_path / "probe", tmp_path / "probe-link"
    source.write_bytes(b"probe")
    try:
        os.link(source, link)
    except OSError:
        pytest.skip("Filesystem does not support hard links")
    finally:
        link.unlink(missing_ok=True)
        source.unlink(missing_ok=True)


def test_import_reuses_verified_array(tmp_path, monkeypatch):
    require_links(tmp_path)
    monkeypatch.setattr(storage, "MIN_LINK_BYTES", 1)
    source, target = tmp_path / "source.npy", tmp_path / "target.npy"
    source.write_bytes(b"array data")
    assert storage.import_verified(source, target, entry(source)) == "hardlink"
    assert source.samefile(target)


def test_import_falls_back_and_rejects_changed_data(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "MIN_LINK_BYTES", 1)
    def unsupported(*args):
        raise OSError("unsupported")
    monkeypatch.setattr(storage.os, "link", unsupported)
    source, target = tmp_path / "source.npy", tmp_path / "target.npy"
    source.write_bytes(b"array data")
    expected = entry(source)
    assert storage.import_verified(source, target, expected) == "copy"
    assert not source.samefile(target)
    target.unlink()
    source.write_bytes(b"changed")
    with pytest.raises(ProcessingError, match="Checksum mismatch"):
        storage.import_verified(source, target, expected)
    assert source.read_bytes() == b"changed"
    assert not target.exists()


def test_finished_arrays_only_are_deduplicated(tmp_path):
    require_links(tmp_path)
    a, b, c, receipt = (tmp_path / name for name in ("a.npy", "b.npy", "c.npy", "d.json"))
    a.write_bytes(b"same array")
    b.write_bytes(a.read_bytes())
    c.write_bytes(b"different")
    receipt.write_bytes(a.read_bytes())
    artifacts = {p.name: entry(p) for p in (a, b, c, receipt)}
    result = storage.deduplicate_artifacts(tmp_path, artifacts, min_bytes=1)
    assert result == {"linked_files": 1, "logical_bytes_shared": a.stat().st_size}
    assert a.samefile(b)
    assert not a.samefile(c) and not a.samefile(receipt)


def test_changed_array_is_not_replaced(tmp_path):
    require_links(tmp_path)
    a, b = tmp_path / "a.npy", tmp_path / "b.npy"
    a.write_bytes(b"same array")
    b.write_bytes(a.read_bytes())
    artifacts = {p.name: entry(p) for p in (a, b)}
    b.write_bytes(b"other data")
    with pytest.raises(ProcessingError, match="changed"):
        storage.deduplicate_artifacts(tmp_path, artifacts, min_bytes=1)
    assert not a.samefile(b)
    assert b.read_bytes() == b"other data"
