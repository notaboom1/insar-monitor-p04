"""Read-only local Sentinel-1 SAFE ZIP/ZIP64 access.

SafeArchive holds a checked index and an identity, never an open file. Each
ArchiveMember.open() owns its descriptor. Direct ranges make no archive CRC
claim. verify() streams every member; a member digest covers uncompressed bytes.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
import hashlib
import io
import json
import operator
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import struct
import threading
import time
from typing import Callable, Literal
import uuid
import zlib

from ._zip_index import Entry, Limits, index
from .errors import ProcessingError
from .runtime import check_cancelled

_BLOCK = 1 << 20
_CACHE = ".sarvex-safe-v1"


@dataclass(frozen=True)
class ArchiveOptions:
    mode: Literal["stream", "auto", "reject"] = "stream"
    project: Path | None = None
    quota_bytes: int = 64 << 30
    reserve_bytes: int = 1 << 30
    limits: Limits = Limits()
    expected_identities: tuple[tuple[Path, tuple[int, ...]], ...] = ()
    cancelled: Callable[[], bool] | None = field(default=None, compare=False, repr=False)

    def __post_init__(self):
        if self.mode not in ("stream", "auto", "reject"):
            raise ProcessingError("ZIP_MODE", "Use stream, auto or reject")
        if any(type(v) is not int or v < 0 for v in (self.quota_bytes, self.reserve_bytes)):
            raise ValueError("Cache quota and reserve must be nonnegative byte counts")


_options = ContextVar("safe_archive_options", default=ArchiveOptions())
_verified = ContextVar("safe_archive_verified", default=None)
_session_layouts = ContextVar("safe_archive_layouts", default=None)


@contextmanager
def archive_verification_session():
    """Share verified ZIP member CRCs within a run without changing cache options."""
    if _verified.get() is not None:
        yield
        return
    token = _verified.set({})
    layouts_token = _session_layouts.set({})
    try:
        yield
    finally:
        _session_layouts.reset(layouts_token)
        _verified.reset(token)


@contextmanager
def archive_session(options: ArchiveOptions):
    """Scope worker cache reuse and cancellation to a single job."""
    token = _options.set(options)
    cache_token = _verified.set({})
    layouts_token = _session_layouts.set({})
    try:
        yield
    finally:
        _session_layouts.reset(layouts_token)
        _verified.reset(cache_token)
        _options.reset(token)


def _stamp(s):
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def _linked(s):
    return stat.S_ISLNK(s.st_mode) or getattr(s, "st_file_attributes", 0) & 0x400


def _identity(path):
    s = path.lstat()
    if _linked(s) or not stat.S_ISREG(s.st_mode):
        raise ProcessingError("ZIP_PATH", "Expected a regular local file without links")
    return _stamp(s)


def _unchanged(path, identity, stream=None):
    try:
        # Windows fstat may report the modification time as st_ctime_ns,
        # while lstat reports the creation time. The path still checks all
        # fields; compare the stable file identity and modification fields
        # for the open handle on Windows.
        if _identity(path) != identity:
            raise ValueError("Path identity changed")
        if stream is not None:
            handle = _stamp(os.fstat(stream.fileno()))
            if (handle[:4] != identity[:4] if os.name == "nt" else handle != identity):
                raise ValueError("Handle identity changed")
        return
    except (OSError, ValueError):
        pass
    raise ProcessingError("INPUT_CHANGED", f"File changed or disappeared: {path.name}")


def _crc(entry, value):
    if value != entry.crc:
        raise ProcessingError("ZIP_CRC", f"CRC mismatch: {entry.path.name}")


class _Range(io.RawIOBase):
    """One bounded view. DEFLATE seek is lazy, with a per-handle replay budget."""

    def __init__(self, member, *, metadata=False, original=False):
        super().__init__()
        self._member = member
        self._entry = e = member.entry
        self._limits = member.archive.options.limits
        self._metadata_left = self._limits.tiff_metadata_bytes if metadata else None
        self._remaining = self._limits.replay_bytes
        self._pos = 0
        self.name = e.path.name
        self._cache = None if original else member.cache
        self._compressed = e.method == 8 and not self._cache
        self._base = 0 if self._cache else e.offset
        self._file = None
        self._check()
        self._file = (self._cache[0] if self._cache else member.archive.path).open("rb", buffering=0)
        try:
            self._check()
            self._reset()
        except BaseException:
            self.close()
            raise

    def _check(self):
        archive = self._member.archive
        check_cancelled(archive.options.cancelled)
        _unchanged(archive.path, archive.identity, None if self._cache else self._file)
        if self._cache:
            _unchanged(*self._cache, self._file)

    def _reset(self):
        self._file.seek(self._base)
        self._decoded = self._checksum = self._sequential = 0
        self.crc_verified = False
        if self._compressed:
            self._decoder = zlib.decompressobj(-15)
            self._packed_left = self._entry.packed
            self._pending = b""

    def close(self):
        if getattr(self, "_file", None) is not None:
            self._file.close()
        super().close()

    def write(self, data):
        raise io.UnsupportedOperation("Read-only SAFE member")

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        self._checkClosed()
        return self._pos

    def seek(self, offset, whence=0):
        self._checkClosed()
        if whence not in (0, 1, 2):
            raise ValueError("Invalid whence")
        target = (0, self._pos, self._entry.size)[whence] + operator.index(offset)
        if not 0 <= target <= self._entry.size:
            raise ProcessingError("ZIP_BOUNDS", "Seek outside ZIP member")
        self._pos = target
        return target

    def _inflate(self, count, keep):
        end = self._decoded + count
        result = bytearray()
        if count > self._remaining:
            raise ProcessingError("ZIP_SEEK_LIMIT", "DEFLATE replay limit exceeded. Use project cache mode.")
        self._remaining -= count
        while self._decoded < end or (end == self._entry.size and not self._decoder.eof):
            check_cancelled(self._member.archive.options.cancelled)
            if not self._pending and self._packed_left:
                self._pending = self._file.read(min(_BLOCK, self._packed_left))
                if not self._pending:
                    raise ProcessingError("ZIP_TRUNCATED", "Short compressed payload")
                self._packed_left -= len(self._pending)
            try:
                chunk = self._decoder.decompress(self._pending, max(1, min(_BLOCK, end - self._decoded)))
            except zlib.error as exc:
                raise ProcessingError("ZIP_DEFLATE", "Corrupt compressed payload") from exc
            self._pending = self._decoder.unconsumed_tail
            self._decoded += len(chunk)
            if (self._decoded > self._entry.size or self._decoder.unused_data
                    or (self._decoder.eof and (self._packed_left or self._decoded != self._entry.size))
                    or (not chunk and not self._decoder.eof and not self._packed_left and not self._pending)):
                raise ProcessingError("ZIP_DEFLATE", "DEFLATE stream and declared sizes disagree")
            self._checksum = zlib.crc32(chunk, self._checksum)
            if keep:
                result.extend(chunk)
        if self._decoder.eof:
            _crc(self._entry, self._checksum)
            self.crc_verified = True
        return bytes(result)

    def read(self, size=-1):
        self._checkClosed()
        self._check()
        left = self._entry.size - self._pos
        n = left if size is None or size < 0 else min(operator.index(size), left)
        if n > self._limits.read_bytes:
            raise ProcessingError("ZIP_READ_LIMIT", "Read smaller windows or stream in chunks")
        if self._metadata_left is not None:
            self._metadata_left -= n
            if self._metadata_left < 0:
                raise ProcessingError("ZIP_READ_LIMIT", "TIFF metadata read budget exceeded")
        if n == 0 and self._entry.size:
            return b""
        if self._compressed:
            if self._pos < self._decoded:
                self._reset()
            if self._decoded < self._pos:
                self._inflate(self._pos - self._decoded, False)
            data = self._inflate(n, True)
        else:
            self._file.seek(self._base + self._pos)
            data = self._file.read(n)
            if len(data) != n:
                raise ProcessingError("ZIP_TRUNCATED", "Short member read")
            if self._pos == self._sequential:
                self._checksum = zlib.crc32(data, self._checksum)
                self._sequential += n
                if self._sequential == self._entry.size:
                    _crc(self._entry, self._checksum)
                    self.crc_verified = True
        self._pos += n
        self._check()
        return data

    def readall(self):
        return self.read()

    def readinto(self, buffer):
        target = memoryview(buffer).cast("B")
        data = self.read(len(target))
        target[:len(data)] = data
        return len(data)


def _archive_tiff_tags(member):
    """Read only layout tags. Unrelated tags can point deep into a DEFLATE stream."""
    with member.open(metadata=True) as src:
        header = src.read(16)
        order = {b"II": "<", b"MM": ">"}.get(header[:2])
        if not order or len(header) != 16:
            raise ProcessingError("TIFF_INVALID", "Short or invalid TIFF header")
        version = struct.unpack_from(order + "H", header, 2)[0]
        if version == 42:
            pos = struct.unpack_from(order + "I", header, 4)[0]
            count, tag, link = "H", "HHII", "I"
        elif version == 43 and struct.unpack_from(order + "HH", header, 4) == (8, 0):
            pos = struct.unpack_from(order + "Q", header, 8)[0]
            count, tag, link = "Q", "HHQQ", "Q"
        else:
            raise ProcessingError("TIFF_INVALID", "Expected TIFF or BigTIFF")
        src.seek(pos)
        try:
            n = struct.unpack(order + count, src.read(struct.calcsize(order + count)))[0]
            if not 1 <= n <= 4096:
                raise ProcessingError("TIFF_INVALID", "Oversized or empty TIFF directory")
            tags = struct.Struct(order + tag)
            raw = src.read(n * tags.size)
            if len(raw) != n * tags.size or struct.unpack(order + link, src.read(struct.calcsize(order + link)))[0]:
                raise ProcessingError("TIFF_LAYOUT_UNSUPPORTED", "Expected a single complete TIFF directory")
            used = 0
            wanted = {256, 257, 258, 259, 273, 274, 277, 278, 279, 284, 317, 322, 323, 324, 325, 339}
            values, deferred, counts = {}, [], {}
            inline_size = 4 if version == 42 else 8
            formats = {1: 'B', 3: 'H', 4: 'I', 16: 'Q'}
            for i, (code, dtype, length, offset) in enumerate(tags.iter_unpack(raw)):
                unit = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4,
                        10: 8, 11: 4, 12: 8, 13: 4, 16: 8, 17: 8, 18: 8}.get(dtype)
                if unit is None or (code in (273, 279) and length > 1_000_000):
                    raise ProcessingError("TIFF_INVALID", "Unsupported TIFF field or strip count")
                used += unit * length
                if used > member.archive.options.limits.tiff_metadata_bytes:
                    raise ProcessingError("ZIP_READ_LIMIT", "TIFF tag budget exceeded")
                if code not in wanted:
                    continue
                if code in counts or dtype not in formats or length < 1:
                    raise ProcessingError("TIFF_INVALID", "Invalid or duplicate TIFF layout tag")
                counts[code] = length
                size = unit * length
                if size > inline_size and (offset < 8 or offset+size > member.entry.size):
                    raise ProcessingError("TIFF_INVALID", "TIFF tag points outside the member")
                if size <= inline_size:
                    end = (i+1)*tags.size
                    data = raw[end-inline_size:end-inline_size+size]
                    values[code] = tuple(v[0] for v in struct.iter_unpack(order+formats[dtype], data))
                else:
                    deferred.append((offset, code, dtype, length, size))
            # Forward reads avoid replaying the compressed member once per tag.
            for offset, code, dtype, length, size in sorted(deferred):
                src.seek(offset)
                limit = member.archive.options.limits.read_bytes
                data = b''.join(src.read(min(limit, size-start)) for start in range(0, size, limit))
                if len(data) != size:
                    raise ProcessingError("TIFF_INVALID", "Truncated TIFF layout tag")
                values[code] = tuple(v[0] for v in struct.iter_unpack(order+formats[dtype], data))
            return order, values
        except struct.error as exc:
            raise ProcessingError("TIFF_INVALID", "Truncated TIFF directory") from exc


@dataclass(frozen=True)
class ArchiveMember:
    """A logical member, deliberately not an os.PathLike."""
    archive: SafeArchive
    entry: Entry
    channel: tuple[str, str] | None = None
    cache: tuple[Path, tuple] | None = None
    written: int = field(default=0, compare=False)

    @property
    def name(self):
        return self.entry.path.name

    @property
    def stem(self):
        return self.entry.path.stem

    def open(self, mode="rb", *, metadata=False):
        if (self.entry.method and self.archive.options.mode == "reject"
                and self.entry.path.suffix.lower() in (".tif", ".tiff")):
            raise ProcessingError("ZIP_MODE", "Compressed TIFF disabled. Select stream or auto.")
        if mode != "rb":
            raise ValueError("Archive members are read-only")
        return _Range(self, metadata=metadata)

    def layout(self, inspect):
        """Reuse strip metadata for this checked index only."""
        self.archive.check()
        check_cancelled(self.archive.options.cancelled)
        if self.cache:
            _unchanged(*self.cache)
        shared = _session_layouts.get()
        key = (self.archive.path, self.archive.identity, self.entry, self.cache)
        layouts = shared if shared is not None else self.archive._layouts
        if key not in layouts:
            layouts[key] = inspect(self)
        return dict(layouts[key])

    def read_xml(self, limit=None):
        if self.entry.path.suffix.lower() not in (".xml", ".safe"):
            raise ProcessingError("ZIP_XML", "Expected XML member")
        bounds = self.archive.options.limits
        if self.entry.size > min(bounds.xml_bytes, limit if limit is not None else bounds.xml_bytes):
            raise ProcessingError("XML_TOO_LARGE", "SAFE XML exceeds read limit")
        with self.open() as stream:
            raw = b"".join(iter(lambda: stream.read(min(_BLOCK, bounds.read_bytes)), b""))
        try:
            raw.decode("utf-8")
        except UnicodeError as exc:
            raise ProcessingError("XML_UNSAFE", "Expected UTF-8 SAFE metadata") from exc
        if b"\0" in raw or re.search(rb"<!\s*(?:DOCTYPE|ENTITY)\b", raw, re.I):
            raise ProcessingError("XML_UNSAFE", "Unsafe XML declaration")
        return raw

    def sha256(self, *, cancelled=None):
        digest = hashlib.sha256()
        self._copy(digest.update, cancelled)
        return digest.hexdigest()

    def _copy(self, sink, cancelled=None):
        with _Range(self, original=True) as src:
            while data := src.read(min(_BLOCK, self.archive.options.limits.read_bytes)):
                check_cancelled(cancelled)
                sink(data)
            if not src.crc_verified:
                raise ProcessingError("ZIP_CRC", "Incomplete ZIP member verification")

    def source(self):
        return {"schema": "sarvex-safe-zip/1", "path": str(self.archive.path),
                "identity": list(map(str, self.archive.identity)), "member": self.entry.path.as_posix(),
                "bytes": self.entry.size, "crc32": f"{self.entry.crc:08x}",
                "channel": list(self.channel) if self.channel else None}

    def access(self):
        mode = "stored" if not self.entry.method else "cache" if self.cache else "stream"
        return {"mode": mode, "temporary_bytes": self.entry.size if self.cache else 0,
                "written_bytes": self.written, "member_crc_verified": bool(self.cache),
                "archive_crc_verified": False}

    @classmethod
    def restore(cls, source, *, options=None):
        if (not isinstance(source, dict) or not isinstance(source.get("path"), str)
                or not Path(source["path"]).is_absolute() or not isinstance(source.get("member"), str)
                or "channel" not in source):
            raise ProcessingError("ZIP_MEMBER", "Invalid SAFE ZIP source")
        archive = SafeArchive(source["path"], options=options)
        if source.get("schema") != "sarvex-safe-zip/1" or source.get("identity") != list(map(str, archive.identity)):
            raise ProcessingError("INPUT_CHANGED", "ZIP source identity changed")
        member = archive.member(source["member"])
        if source["channel"] is not None:
            if not isinstance(source["channel"], list) or len(source["channel"]) != 2:
                raise ProcessingError("ZIP_MEMBER", "Invalid channel descriptor")
            member = replace(member, channel=tuple(source["channel"]))
        if member.source() != source:
            raise ProcessingError("INPUT_CHANGED", "ZIP source identity changed")
        if member.channel:
            member = archive.select(member, *member.channel)
        return member


class SafeArchive:
    def __init__(self, path, *, options=None):
        self.options = options or _options.get()
        check_cancelled(self.options.cancelled)
        path = Path(path)
        self.identity = _identity(path)
        self.path = path.resolve(strict=True)
        expected = dict(self.options.expected_identities)
        if expected and expected.get(self.path) != self.identity:
            raise ProcessingError("INPUT_CHANGED", "Archive changed since queue admission")
        try:
            with self.path.open("rb") as stream:
                _unchanged(self.path, self.identity, stream)
                self.root, self._entries = index(stream, self.options.limits)
                self.check()
        except (struct.error, UnicodeError, OverflowError) as exc:
            raise ProcessingError("ZIP_INVALID", "Invalid ZIP index") from exc
        self._layouts = {}  # Per index, never retained across reopen or restart.
        self.manifest = self.member(f"{self.root}/manifest.safe")
        self.annotations = self._children("annotation", (".xml",))
        self.measurements = self._children("measurement", (".tiff", ".tif"))
        if len(self.annotations) > 24:
            raise ProcessingError("ZIP_LIMIT", "Too many SAFE annotations")

    def check(self):
        _unchanged(self.path, self.identity)
        return self.identity

    def member(self, name):
        entry = self._entries.get(PurePosixPath(name))
        if entry is None or entry.directory or str(name) != entry.path.as_posix():
            raise ProcessingError("ZIP_MEMBER", "Unknown SAFE file")
        return ArchiveMember(self, entry)

    @property
    def entries(self):
        return tuple(self._entries.values())

    def _children(self, folder, suffixes):
        return tuple(self.member(p) for p, e in sorted(self._entries.items())
                     if not e.directory and len(p.parts) == 3 and p.parts[1] == folder
                     and p.suffix.lower() in suffixes)

    def select(self, member, swath, polarization, *, progress=None):
        if (member.archive is not self or member.entry not in [m.entry for m in self.measurements]
                or swath not in ("IW1", "IW2", "IW3") or polarization not in ("VV", "VH", "HH", "HV")):
            raise ProcessingError("ZIP_MEMBER", "Expected one SAFE measurement and channel")
        member = replace(member, channel=(swath, polarization))
        if member.entry.method == 8:
            if self.options.mode == "reject":
                raise ProcessingError("ZIP_MODE", "Compressed TIFF disabled. Select stream or auto.")
            if self.options.mode == "auto":
                return _stage(member, progress=progress)
        return member

    def verify(self):
        """Full CRC sweep. Re-run after a change. No persistent validation flag."""
        self.check()
        for entry in self._entries.values():
            member = ArchiveMember(self, entry)
            if not entry.directory and entry.path.suffix.lower() in (".xml", ".safe"):
                member.read_xml()
            else:
                member._copy(lambda _: None)
        self.check()
        return {"entries": len(self._entries), "archive_crc_verified": True}


def _cache_dir(project):
    if project is None:
        raise ProcessingError("ZIP_CACHE_PROJECT", "Auto mode requires an explicit project directory")
    project = Path(project)
    if not project.is_absolute() or not project.is_dir() or any(
            _linked(p.lstat()) for p in (project, *project.parents)):
        raise ProcessingError("ZIP_CACHE_PROJECT", "Use an absolute project path without links")
    folder = project / _CACHE
    folder.mkdir(mode=0o700, exist_ok=True)
    info = folder.lstat()
    if _linked(info) or not stat.S_ISDIR(info.st_mode):
        raise ProcessingError("ZIP_CACHE_PROJECT", "Unsafe project cache directory")
    return folder


@contextmanager
def _exclusive_writer(folder):
    """Serialize quota accounting + publication. OS releases locks on process exit."""
    lock = folder / ".lock"
    try:
        handle = lock.open("xb")
    except FileExistsError:
        _identity(lock)
        handle = lock.open("r+b")
    with handle:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ProcessingError("ZIP_CACHE_BUSY", "Project cache busy. Retry after the other writer.") from exc
        yield


_PROCESS_WRITER = threading.RLock()


@contextmanager
def _writer(folder):
    """Serialize publication in this process and across processes."""
    with _PROCESS_WRITER, _exclusive_writer(folder):
        yield


def _cache_key(member):
    return hashlib.sha256(json.dumps(member.source(), sort_keys=True).encode()).hexdigest()


def _space(folder, selected, options):
    used = 0
    required = sum(selected.values())
    for path in folder.iterdir():
        check_cancelled(options.cancelled)
        # Only the exclusive writer can publish or recover its own staging names.
        if path.name[:64] in selected and re.fullmatch(r"[a-f0-9]{64}\.[a-f0-9]{16,32}\.part", path.name):
            _identity(path)
            path.unlink()
            continue
        if path.name.endswith((".tiff", ".part")):
            length = _identity(path)[2]
            used += length
            if path.suffix == ".tiff" and path.stem in selected:
                if length != selected[path.stem]:
                    raise ProcessingError("ZIP_CACHE_INVALID", "Cached TIFF size mismatch")
                required -= length
    if used + required > options.quota_bytes or (
            required and shutil.disk_usage(folder).free < required + options.reserve_bytes):
        raise ProcessingError("ZIP_CACHE_SPACE",
            f"Selected TIFFs need {required} additional bytes plus {options.reserve_bytes} reserve, "
            f"{used} cached, quota {options.quota_bytes}. Use stream or free project space.")
    return required


def check_cache_space(members, options):
    """Check the whole selection before staging. Rechecked under lock per write."""
    selected = {_cache_key(m): m.entry.size for m in members if m.entry.method and m.channel}
    if options.mode != "auto" or not selected:
        return 0
    folder = _cache_dir(options.project)
    with _writer(folder):
        return _space(folder, selected, options)


def _stage(member, *, progress=None):
    archive = member.archive
    options = archive.options
    key = _cache_key(member)
    try:
        folder = _cache_dir(options.project)
        target = folder / (key + ".tiff")
        def report(stage, done, total):
            now = time.monotonic()
            if progress and (done == 0 or done == total or now - last_report[0] >= 0.2):
                last_report[0] = now
                progress(dict(stage=stage, completed_bytes=done, total_bytes=total))

        last_report = [0.0]
        # The writer lock protects quota accounting and publication. Existing
        # immutable entries can be compared outside it, allowing independent
        # archives to be verified concurrently.
        with _writer(folder):
            archive.check()
            check_cancelled(options.cancelled)
            size = member.entry.size
            required = _space(folder, {key: size}, options)
            hit = required == 0 and target.exists()
            session = _verified.get()
            if hit:
                stamp = _identity(target)
                if stamp[2] != size:
                    raise ProcessingError("ZIP_CACHE_INVALID", "Cached TIFF size mismatch")
                if session is not None and session.get(target) == stamp:
                    archive.check()
                    return replace(member, cache=(target, stamp), written=0)
            else:
                part = folder / (key + "." + uuid.uuid4().hex[:16] + ".part")
                out = part.open("xb")
                try:
                    with out:
                        done = 0
                        report("safe_cache_stage", done, size)
                        def write_block(block):
                            nonlocal done
                            out.write(block)
                            done += len(block)
                            report("safe_cache_stage", done, size)
                        member._copy(write_block, options.cancelled)
                        out.flush()
                        os.fsync(out.fileno())
                    archive.check()
                    check_cancelled(options.cancelled)
                    if _identity(part)[2] != size:
                        raise ProcessingError("ZIP_CACHE_INVALID", "Incomplete TIFF staging")
                    part.rename(target)
                    stamp = _identity(target)
                finally:
                    part.unlink(missing_ok=True)
        if hit:
            # Compare every byte with the original, while _copy verifies the
            # ZIP member CRC. A writable sidecar is never trusted. This avoids
            # hashing both uncompressed copies separately.
            done = 0
            report("safe_cache_verify", done, size)
            with target.open("rb") as stream:
                _unchanged(target, stamp, stream)
                def compare_block(block):
                    nonlocal done
                    if stream.read(len(block)) != block:
                        raise ProcessingError("ZIP_CACHE_INVALID", "Cached TIFF differs from the source")
                    done += len(block)
                    report("safe_cache_verify", done, size)
                member._copy(compare_block, options.cancelled)
                if stream.read(1):
                    raise ProcessingError("ZIP_CACHE_INVALID", "Cached TIFF exceeds source size")
                _unchanged(target, stamp, stream)
            _unchanged(target, stamp)
        archive.check()
        if session is not None:
            session[target] = stamp
        return replace(member, cache=(target, stamp), written=required)
    except OSError as exc:
        raise ProcessingError("ZIP_CACHE_IO", f"Cannot prepare project cache: {exc}") from exc


def record_archive_inputs(record, swaths, cancelled):
    """At processing time verify selected TIFFs, even for sparse STORED reads."""
    verified = _verified.get()
    for swath in swaths:
        if not isinstance(swath.annotation, ArchiveMember):
            continue
        member = swath.bursts[0].measurement
        member.archive.check()
        key = (member.archive.path, member.archive.identity, member.entry)
        if not member.cache and (verified is None or key not in verified):
            member._copy(lambda _: None, cancelled)
            if verified is not None:
                verified[key] = True
        record.setdefault("safe_archives", []).append({
            "source": member.source(), "annotation": swath.annotation.source(),
            "access": {**member.access(), "member_crc_verified": True}})
