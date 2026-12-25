"""Strict single-volume SAFE ZIP index. No extraction, filesystem joins or payload reads.

Parse fixed-size records before allocating variable fields. In particular, a bogus
EOCD count cannot make ZipFile construct millions of ZipInfo objects first.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import PurePosixPath
import re
import stat
import struct
import unicodedata

from .errors import ProcessingError

_U32 = 0xffffffff
_END = struct.Struct("<4s4H2IH")
_CENTRAL = struct.Struct("<4s6H3I5H2I")
_LOCAL = struct.Struct("<4s5H3I2H")
_DEVICES = re.compile(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]", re.I)


@dataclass(frozen=True)
class Limits:
    entries: int = 10_000
    directory_bytes: int = 16 << 20
    total_bytes: int = 64 << 30
    member_bytes: int = 32 << 30
    ratio: int = 500
    xml_bytes: int = 32 << 20
    tiff_metadata_bytes: int = 32 << 20
    metadata_bytes: int = 96 << 20
    read_bytes: int = 32 << 20
    window_bytes: int = 1 << 30
    replay_bytes: int = 32 << 30

    def __post_init__(self):
        if any(type(v) is not int or v <= 0 for v in vars(self).values()):
            raise ValueError("Archive limits must be positive integers")


@dataclass(frozen=True)
class Entry:
    path: PurePosixPath
    offset: int
    size: int
    packed: int
    method: int
    crc: int
    directory: bool


def _require(condition, detail):
    if not condition:
        raise ProcessingError("ZIP_INVALID", detail)


def _read(f, n):
    data = f.read(n)
    _require(len(data) == n, "Short ZIP record")
    return data


def _directory(f, length, limits):
    tail = min(length, 65535 + _END.size)
    f.seek(length - tail)
    data = _read(f, tail)
    i = data.rfind(b"PK\x05\x06")
    _require(0 <= i <= tail - _END.size, "Missing ZIP end record")
    _, disk, start, here, count, size, offset, comment = _END.unpack_from(data, i)
    _require(not disk and not start and here == count and i + _END.size + comment == tail,
             "Split, truncated or ambiguous ZIP")
    end = length - tail + i
    if end >= 20:
        f.seek(end - 20)
        sig, disk, pos, disks = struct.unpack("<4sIQI", _read(f, 20))
        if sig == b"PK\x06\x07":
            _require(disk == 0 and disks == 1 and pos + 56 == end - 20, "Invalid ZIP64 locator")
            f.seek(pos)
            sig, n, _, _, disk, start, here, num, span, off = struct.unpack(
                "<4sQ2H2I4Q", _read(f, 56))
            _require(sig == b"PK\x06\x06" and n == 44 and not disk and not start and here == num
                     and count in (65535, num) and size in (_U32, span) and offset in (_U32, off),
                     "Inconsistent ZIP64 directory")
            count, size, offset, end = num, span, off, pos
    _require(0 < count <= limits.entries and size <= limits.directory_bytes
             and count * _CENTRAL.size <= size and offset + size == end,
             "ZIP directory outside limits or invalid count")
    return count, offset, end


def _expand(extra, *values, descriptor=False, with_zip64=False):
    """ZIP64 stores only the saturated fields, in their specified order."""
    seen = False
    values = list(values)
    while extra:
        _require(len(extra) >= 4, "Short ZIP extra field")
        kind, n = struct.unpack_from("<HH", extra)
        _require(n + 4 <= len(extra), "Truncated ZIP extra field")
        body, extra = extra[4:4+n], extra[4+n:]
        if kind != 1:
            continue
        _require(not seen, "Duplicate ZIP64 extra field")
        seen = True
        # Streaming writers may put zero placeholders in the local header
        # and a ZIP64 size pair in the extra field until the descriptor.
        if descriptor and values == [0, 0] and len(body) == 16:
            values = list(struct.unpack("<QQ", body))
            body = b""
        for i, value in enumerate(values):
            if value == _U32:
                _require(len(body) >= 8, "Missing ZIP64 value")
                values[i] = struct.unpack_from("<Q", body)[0]
                body = body[8:]
        _require(not body, "Unexpected ZIP64 extra values")
    _require(seen or _U32 not in values, "Missing ZIP64 extra field")
    return (values, seen) if with_zip64 else values


def _path(raw, flags, attrs):
    name = raw.decode("utf-8" if flags & 2048 else "cp437", errors="strict")
    folder = name.endswith("/")
    parts = name.removesuffix("/").split("/")
    _require(0 < len(parts) <= 32 and (len(parts) > 1 or folder)
             and parts[0].endswith(".SAFE"), "Expected one SAFE root")
    for part in parts:
        _require(part and not part.endswith((" ", ".")) and len(part.encode("utf-16le")) <= 510
                 and not any(ord(c) < 32 or c in '\\:<>"|?*' for c in part)
                 and not _DEVICES.fullmatch(part.split(".")[0].rstrip(" ")),
                 "Unsafe ZIP pathname")
    typ = stat.S_IFMT(attrs >> 16)
    _require(typ in (0, stat.S_IFDIR if folder else stat.S_IFREG)
             and not (attrs & 0x448) and (folder or not attrs & 0x10),
             "Links, devices and special ZIP files are unsupported")
    return PurePosixPath(*parts), folder


def _local(f, header, name, pos, boundary, size, packed, crc):
    f.seek(pos)
    fields = _LOCAL.unpack(_read(f, _LOCAL.size))
    sig, _, flags, _, _, _, check, compressed, plain, n, m = fields
    _require(sig == b"PK\x03\x04" and fields[2:6] == header[3:7]
             and n == len(name) and _read(f, n) == name, "Local/central ZIP header mismatch")
    wide = _U32 in (plain, compressed)
    (plain, compressed), extra_wide = _expand(_read(f, m), plain, compressed,
                                              descriptor=bool(flags & 8), with_zip64=True)
    wide = wide or (bool(flags & 8) and extra_wide)
    # A ZIP64 central directory can require version 4.5 solely for the
    # local-header offset. ASF archives may retain the original local
    # version (1.0 or 2.0) in that case.
    central_zip64 = _U32 in (header[8], header[9], header[16])
    upgraded = ((central_zip64 or (flags & 8 and wide))
                and fields[1] >> 8 == header[2] >> 8
                and (fields[1] & 0xff) in (10, 20) and (header[2] & 0xff) == 45)
    _require(fields[1] == header[2] or upgraded, "Local/central ZIP version mismatch")
    offset = f.tell()
    finish = offset + packed
    _require(finish <= boundary, "Truncated or overlapping ZIP payload")
    if flags & 8:
        _require(check in (0, crc) and plain in (0, size) and compressed in (0, packed),
                 "Inconsistent local ZIP sizes")
        f.seek(finish)
        layout = struct.Struct("<IQQ" if wide or max(size, packed) >= _U32 else "<III")
        raw = _read(f, layout.size)
        if raw[:4] == b"PK\x07\x08" and layout.unpack(raw) != (crc, packed, size):
            raw = raw[4:] + _read(f, 4)
        _require(layout.unpack(raw) == (crc, packed, size), "Invalid ZIP data descriptor")
        finish = f.tell()
    else:
        _require((check, compressed, plain) == (crc, packed, size), "Inconsistent ZIP CRC or sizes")
    _require(finish <= boundary, "ZIP descriptor overlaps next record")
    return offset


def index(f, limits):
    length = os.fstat(f.fileno()).st_size
    count, start, end = _directory(f, length, limits)
    records = []
    f.seek(start)
    total = metadata = 0
    seen, files, parents = set(), set(), set()
    root = None
    for _ in range(count):
        header = _CENTRAL.unpack(_read(f, _CENTRAL.size))
        (sig, _, _, flags, method, _, _, crc, packed, size, n, m, k,
         disk, _, attrs, pos) = header
        _require(sig == b"PK\x01\x02" and not disk and method in (0, 8)
                 and not flags & ~(0x808 | (6 if method == 8 else 0)),
                 "Encrypted, split or unsupported ZIP entry")
        _require(0 < n <= 4096 and f.tell() + n + m + k <= end, "Invalid ZIP field lengths")
        raw = _read(f, n)
        size, packed, pos = _expand(_read(f, m), size, packed, pos)
        f.seek(k, 1)
        path, folder = _path(raw, flags, attrs)
        root = root or path.parts[0]
        key = tuple(unicodedata.normalize("NFC", s).upper().casefold() for s in path.parts)
        ancestors = {key[:j] for j in range(1, len(key))}
        _require(path.parts[0] == root and key not in seen and not ancestors & files
                 and (folder or key not in parents), "Conflicting or duplicate ZIP path")
        seen.add(key)
        parents.update(ancestors)
        if not folder:
            files.add(key)
        total += size
        _require(pos < start and packed <= limits.member_bytes and size <= limits.member_bytes
                 and total <= limits.total_bytes and (not folder or size == crc == 0)
                 and ((method == 0 and size == packed)
                      or (method == 8 and packed and size <= limits.ratio * packed)),
                 "ZIP member exceeds size or ratio limits, or has inconsistent lengths")
        if path.suffix.lower() in {".xml", ".safe"} and not folder:
            metadata += size
            _require(size <= limits.xml_bytes and metadata <= limits.metadata_bytes,
                     "SAFE metadata exceeds limits")
        records.append((pos, header, raw, path, size, packed, folder))
    _require(f.tell() == end, "ZIP entry count does not match directory length")
    records.sort(key=lambda item: item[0])
    _require(records[0][0] == 0, "Unsupported ZIP prefix")
    entries = {}
    for i, (pos, header, raw, path, size, packed, folder) in enumerate(records):
        boundary = records[i+1][0] if i+1 < count else start
        crc = header[7]
        offset = _local(f, header, raw, pos, boundary, size, packed, crc)
        entries[path] = Entry(path, offset, size, packed, header[4], crc, folder)
    manifest = PurePosixPath(root, "manifest.safe")
    _require(manifest in entries and not entries[manifest].directory, "Missing manifest.safe")
    return root, entries
