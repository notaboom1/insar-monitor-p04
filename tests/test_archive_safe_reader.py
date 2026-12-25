"""Synthetic SAFE ZIP access, failure and resource tests. No external data."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import tracemalloc
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED, ZIP_STORED
import zipfile

import numpy as np
import pytest

from isce2_s1.archive_safe_reader import (
    ArchiveMember, ArchiveOptions, Limits, SafeArchive, archive_session,
)
from isce2_s1.errors import CancelledError, ProcessingError
from isce2_s1.pipeline import _signal_sources
from isce2_s1.runtime import input_fingerprints
from isce2_s1.safe import read_burst, read_safe
from vendor_helpers.isce_synthetic import make_safe


def pack(folder, target, method=ZIP_STORED, *, descriptor=False):
    class Pipe(io.BytesIO):
        def seek(self, *args):
            raise io.UnsupportedOperation

    buffer = Pipe() if descriptor else target
    with ZipFile(buffer, "w") as z:
        for path in sorted(folder.rglob("*")):
            if not path.is_file():
                continue
            name = path.relative_to(folder.parent).as_posix()
            item = ZipInfo(name)
            item.compress_type = method
            item.file_size = path.stat().st_size
            item.extra = struct.pack("<HH5s", 0xdead, 5, b"extra")
            with z.open(item, "w", force_zip64=descriptor) as stream:
                with path.open("rb") as inp:
                    shutil.copyfileobj(inp, stream)
    if descriptor:
        target.write_bytes(buffer.getvalue())
    return target


def _fixture(tmp_path, encoding="ci16"):
    rows, cols = np.indices((37, 61))
    values = (rows * 9 + cols + 1j * (cols * 4 - rows)).astype("complex64")
    first = np.array([2, -1, 0] + [1] * 34)
    last = np.array([57, -1, 60] + [59] * 34)
    return make_safe(tmp_path, data=np.stack((values, -values)), encoding=encoding,
                     first_valid=first, last_valid=last, rows_per_strip=5)


@pytest.mark.parametrize("encoding", ["ci16", "ci16_be", "cf64"])
@pytest.mark.parametrize("method,mode", [(0, "stream"), (8, "stream"), (8, "auto")])
def test_exact_windows_and_provenance(tmp_path, method, mode, encoding):
    base = tmp_path / "Дані 作品 💾"
    folder = _fixture(base, encoding)
    folder = folder.rename(base / "Знімок.SAFE")
    path = pack(folder, base / "майстер 影像.ZIP", method)
    options = ArchiveOptions(mode=mode, project=base)
    a, b = read_safe(folder), read_safe(path, archive_options=options)
    assert b.safe_path == path.resolve()
    assert _signal_sources(b) == [path.resolve()]
    assert input_fingerprints(_signal_sources(b))[0]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert a.annotation.read_bytes() == b.annotation.read_xml()
    for field in ("platform", "direction", "swath", "polarization", "relative_orbit",
                  "absolute_orbit", "processing_version", "acquisition_instant_utc"):
        assert getattr(a, field) == getattr(b, field)
    for name in ("times", "positions", "velocities"):
        assert getattr(a.orbit, name).tobytes() == getattr(b.orbit, name).tobytes()
    for x, y in zip(a.bursts, b.bursts, strict=True):
        for k in vars(x).keys() - {"measurement", "first_valid", "last_valid"}:
            assert getattr(x, k) == getattr(y, k)
        for k in ("first_valid", "last_valid"):
            assert getattr(x, k).tobytes() == getattr(y, k).tobytes()
        for window in [(0, 37), (31, 37), (1, 19), (3, 3), (0, 1), (9, 29)]:
            left, right = read_burst(x, *window), read_burst(y, *window)
            for lhs, rhs in zip(left, right, strict=True):
                assert lhs.dtype == rhs.dtype and lhs.shape == rhs.shape and lhs.tobytes() == rhs.tobytes()
        member = y.measurement
        assert member.sha256() == hashlib.sha256(x.measurement.read_bytes()).hexdigest()
        restored = ArchiveMember.restore(json.loads(json.dumps(member.source())), options=options)
        assert restored.source() == member.source()
        assert restored.access()["written_bytes"] == 0
        with pytest.raises(TypeError):
            Path(member)
    assert member.access()["mode"] == ("stored" if method == 0 else "cache" if mode == "auto" else "stream")
    assert not member.access()["archive_crc_verified"]
    assert member.archive.verify()["archive_crc_verified"]


@pytest.mark.parametrize("method", [ZIP_STORED, ZIP_DEFLATED])
@pytest.mark.parametrize("descriptor", [False, True])
def test_zip64_headers_and_descriptors(tmp_path, monkeypatch, method, descriptor):
    folder = _fixture(tmp_path)
    monkeypatch.setattr(zipfile, "ZIP64_LIMIT", 32)
    path = pack(folder, tmp_path / "wide.zip", method, descriptor=descriptor)
    assert b"PK\x06\x06" in path.read_bytes()
    assert SafeArchive(path).verify()["entries"] == 3
    assert read_burst(read_safe(path).bursts[1], 5, 17)[0].tobytes() == \
        read_burst(read_safe(folder).bursts[1], 5, 17)[0].tobytes()


@pytest.mark.skipif(os.name != "posix", reason="Sparse POSIX test, no large physical allocation")
def test_sparse_zip64_offsets_over_4gib(tmp_path):
    # Small hand-packed index around a sparse hole. Never sweep the hole.
    path = tmp_path / "sparse.zip"
    records = []
    with path.open("wb") as f:
        for name, size in ((b"A.SAFE/measurement/a.tiff", 2**32+8), (b"A.SAFE/manifest.safe", 4)):
            pos = f.tell()
            short = min(0xffffffff, size)
            extra = struct.pack("<HHQQ", 1, 16, size, size) if size > short else b""
            crc = 0 if extra else zipfile.crc32(b"<x/>")
            f.write(struct.pack("<4s5H3I2H", b"PK\x03\x04", 45, 0, 0, 0, 0, crc, short, short,
                                len(name), len(extra)) + name + extra)
            f.seek(size - 4, 1)
            f.write(b"tail" if extra else b"<x/>")
            wide = extra or struct.pack("<HHQ", 1, 8, pos)
            records.append(struct.pack("<4s6H3I5H2I", b"PK\x01\x02", 45, 45, 0, 0, 0, 0,
                           crc, short, short, len(name), len(wide), 0, 0, 0, 0, min(pos, 0xffffffff)) + name + wide)
        start = f.tell()
        f.write(b"".join(records))
        end = f.tell()
        f.write(struct.pack("<4sQ2H2I4Q", b"PK\x06\x06", 44, 45, 45, 0, 0, 2, 2, end-start, start))
        f.write(struct.pack("<4sIQI", b"PK\x06\x07", 0, end, 1))
        f.write(struct.pack("<4s4H2IH", b"PK\x05\x06", 0, 0, 2, 2, end-start, 0xffffffff, 0))
    archive = SafeArchive(path)
    assert archive.manifest.read_xml() == b"<x/>"
    with archive.measurements[0].open() as f:
        assert f.seek(-4, 2) > 2**32
        assert f.read(999) == b"tail" and not f.crc_verified


@pytest.mark.parametrize("method", [0, 8])
def test_bounded_seek_close_concurrent_archives(tmp_path, method):
    folder = _fixture(tmp_path)
    paths = [pack(folder, tmp_path / f"{i}.zip", method) for i in range(3)]
    original = next((folder / "measurement").iterdir()).read_bytes()

    def read(path):
        member = SafeArchive(path).measurements[0]
        with member.open() as f:
            assert f.seek(-9, 2) == len(original) - 9
            assert f.read(200) == original[-9:]
            assert f.read(1) == b""
            assert f.seek(0) == 0
            assert f.read(11) == original[:11]
            assert f.seek(4, 1) == 15
            buf = bytearray(8)
            assert f.readinto(buf) == 8 and buf == original[15:23]
            for offset in (-1, len(original)+1):
                with pytest.raises(ProcessingError, match="ZIP_BOUNDS"):
                    f.seek(offset)
            with pytest.raises(io.UnsupportedOperation):
                f.write(b"x")
        assert f.closed
        with pytest.raises(ValueError):
            f.read(1)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(read, paths * 3))
    for path in paths:
        path.rename(path.with_suffix(".moved"))


def test_only_requested_channel_is_cached_and_reused(tmp_path):
    folder = _fixture(tmp_path)
    for iw, pol in (("IW1", "VV"), ("IW3", "VH")):
        other = make_safe(tmp_path / iw, swath=iw, polarization=pol)
        for sub in ("annotation", "measurement"):
            shutil.copy(next((other / sub).iterdir()), folder / sub)
    path = pack(folder, tmp_path / "data.zip", ZIP_DEFLATED)
    options = ArchiveOptions(mode="auto", project=tmp_path)
    with archive_session(options):
        m = read_safe(path, "IW3", "VH").bursts[0].measurement
        assert m.access()["written_bytes"] == m.entry.size > 0
        assert m.access()["temporary_bytes"] == m.entry.size
        assert m.cache[0].read_bytes() == (folder / "measurement" / m.name).read_bytes()
        assert read_safe(path, "IW3", "VH").bursts[0].measurement.access()["written_bytes"] == 0
        assert list(m.cache[0].parent.glob("*.tiff")) == [m.cache[0]]
        other = read_safe(path, "IW1", "VV").bursts[0].measurement
        assert other.cache[0] != m.cache[0]
    with m.cache[0].open("r+b") as stream:
        stream.write(b"bad!")
    with pytest.raises(ProcessingError, match="ZIP_CACHE_INVALID"):
        read_safe(path, "IW3", "VH", archive_options=options)
    assert path.exists() and m.cache[0].exists()


def test_archive_replacement_and_in_place_edit(tmp_path):
    path = pack(_fixture(tmp_path), tmp_path / "selected.zip")
    burst = read_safe(path).bursts[0]
    descriptor = burst.measurement.source()
    with burst.measurement.open() as f:
        f.read(8)
        with path.open("ab") as out:
            out.write(b"x")
        with pytest.raises(ProcessingError, match="INPUT_CHANGED"):
            f.read(8)
    with pytest.raises(ProcessingError, match="INPUT_CHANGED"):
        read_burst(burst)
    path.rename(path.with_suffix(".old"))
    pack(_fixture(tmp_path / "other"), path)
    with pytest.raises(ProcessingError, match="INPUT_CHANGED"):
        ArchiveMember.restore(descriptor)


def test_crc_is_distinct_from_range_reads(tmp_path):
    path = pack(_fixture(tmp_path), tmp_path / "crc.zip")
    entry = SafeArchive(path).measurements[0].entry
    with path.open("r+b") as stream:
        stream.seek(entry.offset + entry.size - 1)
        byte = stream.read(1)
        stream.seek(-1, 1)
        stream.write(bytes([byte[0] ^ 1]))
    archive = SafeArchive(path)
    with archive.measurements[0].open() as stream:
        assert stream.read(8) and not stream.crc_verified
    with pytest.raises(ProcessingError, match="ZIP_CRC"):
        archive.verify()


@pytest.mark.parametrize("name", ["../a", "/a", "//server/share", r"\\host\file", "C:/s", "a\\b",
    "A.SAFE/../x", "A.SAFE/./x", "A.SAFE/a//b", "A.SAFE/a.", "A.SAFE/b ", "A.SAFE/a:x",
    "A.SAFE/PRN.dat", "A.SAFE/COM¹", "A.SAFE/aux .xml", "A.SAFE/CONOUT$", "A.SAFE/NUL",
    "A.SAFE/MANIFEST.SAFE", "A.SAFE/manifest.safe/x", "A.SAFE/N?x", "B.SAFE/x"])
def test_names(tmp_path, name):
    path = tmp_path / "bad.zip"
    with ZipFile(path, "w") as z:
        z.writestr("A.SAFE/manifest.safe", b"<root/>")
        z.writestr(name, b"x")
    with pytest.raises(ProcessingError):
        SafeArchive(path)


@pytest.mark.parametrize("mode", [stat.S_IFLNK, stat.S_IFIFO, stat.S_IFBLK, stat.S_IFSOCK])
def test_nonregular(tmp_path, mode):
    path = tmp_path / "bad.zip"
    with ZipFile(path, "w") as z:
        entry = ZipInfo("A.SAFE/manifest.safe")
        entry.external_attr = (mode | 0o600) << 16
        z.writestr(entry, b"a")
    with pytest.raises(ProcessingError):
        SafeArchive(path)


@pytest.mark.parametrize("field", ["encrypted", "filename", "method", "crc", "size", "end", "count", "offset"])
def test_corrupt_headers(tmp_path, field):
    path = pack(_fixture(tmp_path), tmp_path / "invalid.zip")
    raw = bytearray(path.read_bytes())
    central = raw.index(b"PK\x01\x02")
    if field == "encrypted":
        raw[6] |= 1
        raw[central+8] |= 1
    elif field == "end":
        del raw[-10:]
    elif field == "count":
        struct.pack_into("<HH", raw, len(raw)-14, 1, 1)
    else:
        raw[{"filename": 30, "method": 8, "crc": 14, "size": 22, "offset": central+42}[field]] ^= 1
    path.write_bytes(raw)
    with pytest.raises(ProcessingError):
        SafeArchive(path)


@pytest.mark.parametrize("bad", [b"<!DOCTYPE root><root/>", b"<!ENTITY x '1'><root/>",
                                 "<!DOCTYPE root><root/>".encode("utf-16")])
def test_unsafe_xml(tmp_path, bad):
    folder = _fixture(tmp_path)
    (folder / "manifest.safe").write_bytes(bad)
    with pytest.raises(ProcessingError, match="XML_UNSAFE"):
        read_safe(pack(folder, tmp_path / "unsafe.zip", 8))


def test_limits_and_replay(tmp_path):
    path = pack(_fixture(tmp_path), tmp_path / "data.zip", 8)
    for kwargs in (dict(entries=2), dict(ratio=1), dict(xml_bytes=8), dict(metadata_bytes=50),
                   dict(member_bytes=500), dict(total_bytes=5), dict(directory_bytes=10)):
        with pytest.raises(ProcessingError):
            SafeArchive(path, options=ArchiveOptions(limits=Limits(**kwargs)))
    with pytest.raises(ProcessingError, match="ZIP_MODE"):
        read_safe(path, archive_options=ArchiveOptions(mode="reject"))
    archive = SafeArchive(path, options=ArchiveOptions(limits=Limits(read_bytes=16, replay_bytes=80)))
    with archive.measurements[0].open() as stream:
        with pytest.raises(ProcessingError, match="ZIP_READ_LIMIT"):
            stream.read()
        stream.seek(50)
        stream.read(10)
        stream.seek(25)
        with pytest.raises(ProcessingError, match="ZIP_SEEK_LIMIT"):
            stream.read(5)
    sw = read_safe(path, archive_options=ArchiveOptions(limits=Limits(window_bytes=5)))
    with pytest.raises(ProcessingError, match="ZIP_WINDOW_LIMIT"):
        read_burst(sw.bursts[0])


def test_cache_space_cancellation_and_cleanup(tmp_path, monkeypatch):
    path = pack(_fixture(tmp_path), tmp_path / "data.zip", ZIP_DEFLATED)
    original = path.read_bytes()
    cache = tmp_path / ".sarvex-safe-v1"
    result = tmp_path / "result.npy"
    result.write_bytes(b"important")
    options = ArchiveOptions(mode="auto", project=tmp_path)
    with pytest.raises(ProcessingError, match="ZIP_CACHE_PROJECT"):
        read_safe(path, archive_options=replace(options, project=None))
    with pytest.raises(ProcessingError, match="ZIP_CACHE_SPACE"):
        read_safe(path, archive_options=replace(options, quota_bytes=1))
    with monkeypatch.context() as patch:
        patch.setattr(shutil, "disk_usage", lambda _: shutil._ntuple_diskusage(0, 0, 0))
        with pytest.raises(ProcessingError, match="ZIP_CACHE_SPACE"):
            read_safe(path, archive_options=options)
    with pytest.raises(CancelledError):
        read_safe(path, archive_options=replace(options, cancelled=lambda: any(cache.glob("*.part"))))
    assert not list(cache.glob("*.part")) and not list(cache.glob("*.tiff"))
    assert path.read_bytes() == original and result.read_bytes() == b"important"


def test_deflate_corruption_and_bomb(tmp_path):
    folder = _fixture(tmp_path)
    path = pack(folder, tmp_path / "bad.zip", 8)
    member = SafeArchive(path).measurements[0]
    with path.open("r+b") as f:
        f.seek(member.entry.offset)
        f.write(b"\xff")
    with pytest.raises(ProcessingError, match="ZIP_DEFLATE"):
        read_safe(path, archive_options=ArchiveOptions(mode="auto", project=tmp_path))
    assert not list(tmp_path.rglob("*.part"))
    with ZipFile(path, "w", ZIP_DEFLATED) as z:
        z.writestr("A.SAFE/manifest.safe", b"<x/>")
        z.writestr("A.SAFE/measurement/z.tiff", b"\0" * (2 << 20))
    with pytest.raises(ProcessingError):
        SafeArchive(path)


@pytest.mark.parametrize("method", [0, 8])
def test_large_forward_seek_has_bounded_memory(tmp_path, method):
    path = tmp_path / "bounded.zip"
    block = bytes(range(256)) * 1024
    with ZipFile(path, "w", method, compresslevel=1) as z:
        z.writestr("A.SAFE/manifest.safe", b"<x/>")
        with z.open("A.SAFE/measurement/a.tiff", "w") as out:
            for _ in range(64):
                out.write(block)
    tracemalloc.start()
    try:
        with SafeArchive(path).measurements[0].open() as f:
            f.seek(-8, 2)
            assert f.read(8) == block[-8:]
        assert tracemalloc.get_traced_memory()[1] < 6 * 1024**2
    finally:
        tracemalloc.stop()


def test_bigtiff_and_oversized_ifd(tmp_path):
    import tifffile
    folder = _fixture(tmp_path, "cf64")
    path = next((folder / "measurement").iterdir())
    data = tifffile.imread(path)
    tifffile.imwrite(path, data, bigtiff=True, rowsperstrip=3, metadata=None, photometric="minisblack")
    archive = pack(folder, tmp_path / "big.zip", 0)
    expected = read_burst(read_safe(folder).bursts[1], 7, 29)
    observed = read_burst(read_safe(archive).bursts[1], 7, 29)
    assert all(x.tobytes() == y.tobytes() for x, y in zip(expected, observed))
    with path.open("r+b") as f:
        f.seek(16)
        f.write(b"\xff" * 8)
    with pytest.raises(ProcessingError, match="TIFF_INVALID"):
        read_safe(pack(folder, tmp_path / "bad.zip", 8))


def test_cache_capacity_for_stack_and_interrupted_stage(tmp_path):
    from isce2_s1.archive_safe_reader import check_cache_space
    folder = _fixture(tmp_path)
    selected = [read_safe(pack(folder, tmp_path / f"{i}.zip", 8)).bursts[0].measurement for i in range(2)]
    total = sum(m.entry.size for m in selected)
    opts = ArchiveOptions(project=tmp_path, mode="auto", quota_bytes=total)
    assert check_cache_space(selected, opts) == total
    with pytest.raises(ProcessingError, match="ZIP_CACHE_SPACE"):
        check_cache_space(selected, replace(opts, quota_bytes=total - 1))
    cached = ArchiveMember.restore(selected[0].source(), options=opts)
    target = cached.cache[0]
    interrupted = target.with_suffix("." + "a"*32 + ".part")
    interrupted.write_bytes(b"incomplete")
    unrelated = target.parent / "user.part"
    unrelated.write_bytes(b"keep")
    assert check_cache_space(selected, replace(opts, quota_bytes=total+4)) == selected[1].entry.size
    assert not interrupted.exists() and unrelated.read_bytes() == b"keep"
    assert target.exists()


def test_linked_project_cache_rejected(tmp_path):
    folder = _fixture(tmp_path)
    path = pack(folder, tmp_path / "safe.zip", 8)
    outside = tmp_path / "unrelated"
    outside.mkdir()
    try:
        (tmp_path / ".sarvex-safe-v1").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("This account cannot create symlinks")
    with pytest.raises(ProcessingError, match="ZIP_CACHE_PROJECT"):
        read_safe(path, archive_options=ArchiveOptions(mode="auto", project=tmp_path))
    assert not list(outside.iterdir())


def test_invalid_deflate_end_and_descriptor(tmp_path):
    folder = _fixture(tmp_path)
    path = pack(folder, tmp_path / "truncated.zip", 8, descriptor=True)
    entry = SafeArchive(path).measurements[0].entry
    with path.open("r+b") as f:
        f.seek(entry.offset + entry.packed + 4)
        original = f.read(1)[0]
        f.seek(-1, 1)
        f.write(bytes([original ^ 1]))
    with pytest.raises(ProcessingError, match="descriptor"):
        SafeArchive(path)
    path = pack(folder, tmp_path / "deflate-end.zip", 8)
    pos = SafeArchive(path).measurements[0].entry
    with path.open("r+b") as f:
        f.seek(pos.offset)
        f.write(b"\x03\x00")  # A complete but empty raw stream cannot represent this TIFF.
    with pytest.raises(ProcessingError, match="ZIP_DEFLATE"):
        SafeArchive(path).verify()


def test_zip64_central_offset_with_older_local_version(tmp_path, monkeypatch):
    # ZIP64 may be needed only for the offset in the central directory.
    path = tmp_path / "offset.zip"
    monkeypatch.setattr(zipfile, "ZIP64_LIMIT", 32)
    with ZipFile(path, "w") as archive:
        archive.writestr("A.SAFE/manifest.safe", b"<x/>")
        archive.writestr("A.SAFE/annotation/a.xml", b"<x/>")
    data = bytearray(path.read_bytes())
    with ZipFile(path) as archive:
        member = archive.infolist()[1]
        assert member.header_offset > 32
        struct.pack_into("<H", data, member.header_offset + 4, 20)
    path.write_bytes(data)
    assert SafeArchive(path).verify()["entries"] == 2
