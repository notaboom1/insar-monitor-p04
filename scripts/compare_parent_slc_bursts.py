"""Compare retained ASF burst TIFF samples with their parent SAFE SLC measurements.

Reads each outer ZIP DEFLATE stream twice: bounded TIFF metadata discovery,
then sample comparison through the last selected burst row. All HTTP reads use bounded byte ranges; no temporary raster is written.
"""

from __future__ import annotations

import argparse
import binascii
import hashlib
import json
import logging
import os
import re
import struct
import sys
import time
import traceback
import zipfile
import zlib
from datetime import datetime, timezone
from io import BytesIO, RawIOBase
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import numpy as np
import tifffile
try:
    from defusedxml import ElementTree as SafeET
except ModuleNotFoundError:
    # burst2safe's isolated Python may omit this optional project dependency.
    # xml_values rejects DTD/entity declarations before using this stdlib fallback.
    import xml.etree.ElementTree as SafeET


MAX_RANGE_BYTES = 8 * 1024 * 1024
MAX_METADATA_BYTES = 64 * 1024 * 1024
MAX_TIFF_PREFIX_BYTES = 16 * 1024 * 1024
OUTPUT_BLOCK_BYTES = 1024 * 1024
MAX_TOTAL_TRANSFER_BYTES = 5_590_000_000
# Exact distribution observed in an ASF datapool redirect; never trust arbitrary
# CloudFront tenants merely because they share the AWS CDN domain.
ASF_CLOUDFRONT_HOST = "dy4owt9f80bz7.cloudfront.net"


class CompareError(RuntimeError):
    pass


def parse_range_size(value: str) -> int | None:
    value = value.strip().lower()
    if not value.startswith("bytes="):
        return None
    bounds = value[6:]
    if "," in bounds:
        return None
    start, sep, end = bounds.partition("-")
    if not sep:
        return None
    if not start:
        return int(end) if end else None
    if not end:
        return None
    low, high = int(start), int(end)
    return high - low + 1 if high >= low else None


def parse_content_range(value: str | None) -> tuple[int, int, int | None] | None:
    if not value:
        return None
    import re

    match = re.fullmatch(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", value.strip(), re.I)
    if not match:
        return None
    start, end, total = match.groups()
    return int(start), int(end), None if total == "*" else int(total)


def checked_redirect_target(response_url: str, location: str) -> str:
    target = urljoin(response_url, location)
    parsed = urlparse(target)
    host = (parsed.hostname or "").lower()
    allowed_host = (
        host == "asf.alaska.edu"
        or host.endswith(".asf.alaska.edu")
        or host == "amazonaws.com"
        or host.endswith(".amazonaws.com")
        or host == ASF_CLOUDFRONT_HOST
    )
    if (parsed.scheme != "https" or not allowed_host
            or parsed.username is not None or parsed.password is not None
            or parsed.port not in (None, 443)):
        raise CompareError(
            "Safety stop: ASF redirect target must use HTTPS on an ASF, AWS S3 or explicitly allowed ASF CloudFront host "
            f"(scheme={parsed.scheme!r}, host={host!r})."
        )
    return target


def make_session(token: str, measurement_cap: int):
    try:
        import asf_search as asf
    except ImportError:
        raise CompareError(
            "The selected Python environment lacks asf_search; use the configured burst2safe Python environment."
        ) from None

    class BoundedSession(asf.ASFSession):
        def __init__(self):
            super().__init__()
            self.max_redirects = 5
            self.range_log: list[dict[str, Any]] = []
            self.response_bytes = 0
            self.metadata_bytes = 0
            self.measurement_bytes = 0
            self.current_category = "metadata"
            self.transfer_budget_bytes = 0
            self.measurement_budget_bytes = 0
            self.metadata_budget_bytes = 0

        def get_redirect_target(self, response):
            location = super().get_redirect_target(response)
            if location:
                try:
                    return checked_redirect_target(response.url, location)
                except CompareError:
                    response.close()
                    raise
            return None

        def rebuild_auth(self, prepared_request, response):
            super().rebuild_auth(prepared_request, response)
            target_host = (urlparse(prepared_request.url).hostname or "").lower()
            if not (target_host == "asf.alaska.edu" or target_host.endswith(".asf.alaska.edu")):
                prepared_request.headers.pop("Authorization", None)

        def get(self, url, *args, **kwargs):
            parsed = urlparse(url)
            if parsed.scheme != "https" or parsed.hostname != "datapool.asf.alaska.edu":
                raise CompareError("Safety stop: refusing a non-ASF or non-HTTPS GET.")
            headers = kwargs.get("headers") or {}
            range_header = headers.get("Range") or headers.get("range")
            requested = parse_range_size(range_header) if range_header else None
            if requested is None or requested <= 0 or requested > MAX_RANGE_BYTES:
                raise CompareError("Safety stop: every GET must be a byte range of at most 8 MiB.")
            # Reserve the whole requested range before sending. A connection
            # failure may occur after unknown bytes were transferred.
            if self.transfer_budget_bytes + requested > min(measurement_cap + MAX_METADATA_BYTES, MAX_TOTAL_TRANSFER_BYTES):
                raise CompareError("Safety stop: total attempted-range byte cap reached.")
            if self.current_category == "measurement":
                if self.measurement_budget_bytes + requested > measurement_cap:
                    raise CompareError("Safety stop: attempted measurement byte cap reached.")
                self.measurement_budget_bytes += requested
            else:
                if self.metadata_budget_bytes + requested > MAX_METADATA_BYTES:
                    raise CompareError("Safety stop: attempted metadata byte cap reached.")
                self.metadata_budget_bytes += requested
            self.transfer_budget_bytes += requested
            kwargs["allow_redirects"] = True
            response = super().get(url, *args, **kwargs)
            content_range = parse_content_range(response.headers.get("Content-Range"))
            content_length = response.headers.get("Content-Length")
            try:
                declared_length = int(content_length) if content_length is not None else None
            except ValueError:
                declared_length = None
            if (
                response.status_code != 206
                or content_range is None
                or content_range[1] < content_range[0]
                or content_range[1] - content_range[0] + 1 > requested
                or (declared_length is not None and declared_length > requested)
            ):
                response_host = urlparse(getattr(response, "url", "")).hostname
                response_details = (
                    f"HTTP {response.status_code}; requested {range_header}; "
                    f"Content-Range={response.headers.get('Content-Range')!r}; "
                    f"Content-Length={content_length!r}; response host={response_host!r}"
                )
                response.close()
                raise CompareError(
                    "Safety stop: ASF did not honor a bounded byte-range request ("
                    f"{response_details})."
                )
            received = content_range[1] - content_range[0] + 1
            projected_total = self.response_bytes + received
            if projected_total > min(measurement_cap + MAX_METADATA_BYTES, MAX_TOTAL_TRANSFER_BYTES):
                response.close()
                raise CompareError("Safety stop: total range-response cap would be exceeded.")
            if self.current_category == "measurement":
                if self.measurement_bytes + received > measurement_cap:
                    response.close()
                    raise CompareError("Safety stop: authorized parent-measurement byte cap reached.")
                self.measurement_bytes += received
            else:
                if self.metadata_bytes + received > MAX_METADATA_BYTES:
                    response.close()
                    raise CompareError("Safety stop: 64 MiB ZIP/XML metadata cap reached.")
                self.metadata_bytes += received
            self.response_bytes = projected_total
            self.range_log.append({
                "url_host": parsed.hostname,
                "response_host": urlparse(response.url).hostname,
                "redirect_hosts": [urlparse(item.url).hostname for item in response.history],
                "requested_range": range_header,
                "status_code": response.status_code,
                "content_range": response.headers.get("Content-Range"),
                "response_bytes": received,
                "category": self.current_category,
            })
            return response

    session = BoundedSession()
    try:
        session.auth_with_token(token)
    except Exception as exc:
        raise CompareError(f"Earthdata authentication failed ({type(exc).__name__}); token was not displayed.") from None
    return session


def fetch_range(session, url: str, start: int, end: int, total_size: int, category: str) -> bytes:
    if start < 0 or end < start or end >= total_size:
        raise CompareError("Requested archive byte range is outside the known product size.")
    if end - start + 1 > MAX_RANGE_BYTES:
        raise CompareError("Requested archive byte range exceeds 8 MiB.")
    from requests.exceptions import ConnectionError, Timeout, ChunkedEncodingError

    previous = session.current_category
    session.current_category = category
    try:
        for attempt in range(1, 4):
            response = None
            try:
                response = session.get(
                    url, headers={"Range": f"bytes={start}-{end}"},
                    stream=True, timeout=(30, 180),
                )
                content_range = parse_content_range(response.headers.get("Content-Range"))
                if content_range != (start, end, total_size):
                    raise CompareError("ASF returned a range different from the requested ZIP bytes.")
                data = response.content
                if len(data) != end - start + 1:
                    raise CompareError("ASF range body length did not match its Content-Range.")
                return data
            except (ConnectionError, Timeout, ChunkedEncodingError) as exc:
                if response is not None:
                    response.close()
                    response = None
                if attempt == 3:
                    raise CompareError(
                        f"Range transfer failed after 3 attempts ({type(exc).__name__}); "
                        "completed in-process data was retained, but this run cannot continue."
                    ) from None
                print(f"Temporary range transfer failure ({type(exc).__name__}); "
                      f"retry {attempt}/2 for the same {end-start+1:,}-byte range.", flush=True)
                time.sleep(2 * attempt)
            finally:
                if response is not None:
                    response.close()
    finally:
        session.current_category = previous


def member_data_offset(session, url: str, archive_size: int, info: zipfile.ZipInfo) -> int:
    header = fetch_range(session, url, info.header_offset, info.header_offset + 29, archive_size, "metadata")
    if len(header) != 30:
        raise CompareError("Truncated local ZIP file header.")
    signature, _version, flags, method, _mtime, _mdate, _crc, _csize, _usize, name_len, extra_len = struct.unpack(
        "<IHHHHHIIIHH", header
    )
    if signature != 0x04034B50:
        raise CompareError(f"ZIP member has an unexpected local-header signature: {info.filename}")
    if flags & 0x1:
        raise CompareError("Encrypted ZIP members are not supported.")
    if method != info.compress_type:
        raise CompareError("ZIP local header and central directory compression methods disagree.")
    raw_name = fetch_range(
        session,
        url,
        info.header_offset + 30,
        info.header_offset + 29 + name_len,
        archive_size,
        "metadata",
    ) if name_len else b""
    encoding = "utf-8" if flags & 0x800 else "cp437"
    if raw_name.decode(encoding) != info.filename:
        raise CompareError("ZIP local header member name disagrees with the central directory.")
    return info.header_offset + 30 + name_len + extra_len


def inflate_member(session, url: str, archive_size: int, info: zipfile.ZipInfo, category: str,
                   uncompressed_limit: int) -> bytes:
    if info.file_size > uncompressed_limit:
        raise CompareError(f"ZIP metadata member exceeds its {uncompressed_limit}-byte safety limit.")
    data_offset = member_data_offset(session, url, archive_size, info)
    output = bytearray()
    checksum = 0
    if info.compress_type == zipfile.ZIP_STORED:
        dec = None
    elif info.compress_type == zipfile.ZIP_DEFLATED:
        dec = zlib.decompressobj(-15)
    else:
        raise CompareError(f"Unsupported ZIP compression method {info.compress_type} for {info.filename}.")
    consumed = 0
    while consumed < info.compress_size:
        amount = min(MAX_RANGE_BYTES, info.compress_size - consumed)
        block = fetch_range(session, url, data_offset + consumed, data_offset + consumed + amount - 1,
                            archive_size, category)
        consumed += amount
        if dec is None:
            decoded_parts = [block]
        else:
            decoded_parts = []
            pending = block
            while pending:
                before = pending
                decoded = dec.decompress(pending, uncompressed_limit - len(output) + 1)
                decoded_parts.append(decoded)
                output.extend(decoded)
                checksum = binascii.crc32(decoded, checksum)
                if len(output) > uncompressed_limit:
                    raise CompareError("ZIP member expanded beyond its safety limit.")
                pending = dec.unconsumed_tail
                if len(pending) == len(before) and not decoded:
                    raise CompareError("ZIP DEFLATE decoder stopped making progress.")
            continue
        for decoded in decoded_parts:
            output.extend(decoded)
            checksum = binascii.crc32(decoded, checksum)
            if len(output) > uncompressed_limit:
                raise CompareError("ZIP member expanded beyond its safety limit.")
    if dec is not None:
        tail = dec.flush(max(1, uncompressed_limit - len(output) + 1))
        output.extend(tail)
        if len(output) > uncompressed_limit:
            raise CompareError("ZIP member expanded beyond its safety limit.")
        checksum = binascii.crc32(tail, checksum)
        if not dec.eof or dec.unused_data or dec.unconsumed_tail:
            raise CompareError(f"Could not fully validate the DEFLATE stream for {info.filename}.")
    if len(output) != info.file_size or (checksum & 0xFFFFFFFF) != info.CRC:
        raise CompareError(f"ZIP member size or CRC check failed for {info.filename}.")
    return bytes(output)


def xml_values(xml_bytes: bytes) -> tuple[int, int, int, int]:
    if re.search(rb"<!\s*(?:DOCTYPE|ENTITY)\b", xml_bytes, flags=re.IGNORECASE):
        raise CompareError("Parent annotation uses a DTD or entity declaration; refusing unsafe XML.")
    root = SafeET.fromstring(xml_bytes)
    lines = samples = None
    burst_list = None
    for element in root.iter():
        name = element.tag.rsplit("}", 1)[-1]
        if name == "linesPerBurst":
            lines = int(element.text or "")
        elif name == "samplesPerBurst":
            samples = int(element.text or "")
        elif name == "burstList":
            burst_list = element
    if not lines or not samples or burst_list is None:
        raise CompareError("Parent annotation lacks required burst dimensions/list.")
    bursts = [node for node in list(burst_list) if node.tag.rsplit("}", 1)[-1] == "burst"]
    declared = int(burst_list.attrib.get("count", len(bursts)))
    if not bursts or declared != len(bursts):
        raise CompareError("Parent annotation burstList count is missing or inconsistent.")
    return lines, samples, len(bursts), declared


def tiff_directory_offset(prefix: bytes | bytearray) -> int | None:
    if len(prefix) < 16:
        return None
    order = {b"II": "<", b"MM": ">"}.get(bytes(prefix[:2]))
    if order is None:
        raise CompareError("Parent measurement does not begin with a TIFF byte-order signature.")
    version = struct.unpack_from(order + "H", prefix, 2)[0]
    if version == 42:
        return struct.unpack_from(order + "I", prefix, 4)[0]
    if version == 43:
        if struct.unpack_from(order + "HH", prefix, 4) != (8, 0):
            raise CompareError("Parent BigTIFF has an unsupported offset layout.")
        return struct.unpack_from(order + "Q", prefix, 8)[0]
    raise CompareError(f"Parent measurement has unsupported TIFF version {version}.")


class MetadataWindow(RawIOBase):
    """Seekable virtual TIFF exposing only retained header and metadata bytes."""
    def __init__(self, header: bytes, start: int, data: bytes, size: int):
        self.segments = ((0, header), (start, data))
        self.size = size
        self.position = 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=0):
        base = (0, self.position, self.size)[whence]
        position = base + offset
        if position < 0:
            raise ValueError("Negative TIFF seek")
        self.position = position
        return position

    def read(self, size=-1):
        end = self.size if size < 0 else min(self.size, self.position + size)
        if end <= self.position:
            return b""
        pieces = []
        while self.position < end:
            for start, data in self.segments:
                if start <= self.position < start + len(data):
                    stop = min(end, start + len(data))
                    pieces.append(data[self.position-start:stop-start])
                    self.position = stop
                    break
            else:
                raise CompareError("TIFF metadata points outside the retained 16 MiB metadata window.")
        return b"".join(pieces)

    def readinto(self, buffer):
        data = self.read(len(buffer))
        buffer[:len(data)] = data
        return len(data)


def discover_tiff_metadata(session, url, archive_size, info, member_start, progress, checkpoint):
    decoder = zlib.decompressobj(-15)
    position = 0
    compressed_position = 0
    header = b""
    retained = bytearray()
    window_start = None
    window_end = None
    checksum = 0
    last_checkpoint = 0
    diagnostics = {}
    measurement_bytes_start = session.measurement_bytes
    while compressed_position < info.compress_size:
        amount = min(MAX_RANGE_BYTES, info.compress_size - compressed_position)
        pending = fetch_range(session, url, member_start + compressed_position,
                              member_start + compressed_position + amount - 1,
                              archive_size, "measurement")
        compressed_position += amount
        while pending:
            before = len(pending)
            decoded = decoder.decompress(pending, OUTPUT_BLOCK_BYTES)
            pending = decoder.unconsumed_tail
            if not decoded and len(pending) == before:
                raise CompareError("Metadata DEFLATE decoder stopped making progress.")
            if not decoded:
                continue
            block_start = position
            position += len(decoded)
            checksum = binascii.crc32(decoded, checksum)
            if position > info.file_size:
                raise CompareError("Parent measurement expanded beyond its declared size.")
            if window_start is None:
                header += decoded[:16-len(header)]
                if len(header) < 16:
                    continue
                directory = tiff_directory_offset(header)
                if directory is None or directory < 8 or directory >= info.file_size:
                    raise CompareError("Parent TIFF directory is outside the measurement member.")
                window_start = max(16, directory - MAX_TIFF_PREFIX_BYTES // 2)
                window_end = min(info.file_size, window_start + MAX_TIFF_PREFIX_BYTES)
                progress["first_tiff_directory_byte"] = directory
            left, right = max(block_start, window_start), min(position, window_end)
            if right > left:
                retained.extend(decoded[left-block_start:right-block_start])
        progress.update(phase="metadata", metadata_pass_compressed_bytes=compressed_position,
                        metadata_pass_uncompressed_bytes=position,
                        compressed_bytes_read=session.measurement_bytes - measurement_bytes_start)
        if checkpoint and compressed_position - last_checkpoint >= 64 * 1024 * 1024:
            checkpoint(progress)
            last_checkpoint = compressed_position
        if window_end is not None and position >= window_end:
            break
    if window_end is None:
        raise CompareError("Parent measurement ended before its TIFF header was read.")
    if decoder.eof:
        if position != info.file_size or (checksum & 0xffffffff) != info.CRC:
            raise CompareError("Parent measurement metadata pass failed ZIP size/CRC validation.")
    elif compressed_position == info.compress_size:
        raise CompareError("Parent measurement DEFLATE stream is truncated.")
    if position < window_end:
        raise CompareError("Parent stream ended before the TIFF metadata window was read.")
    virtual = MetadataWindow(header, window_start, bytes(retained), info.file_size)
    meta = parse_tiff_prefix(virtual, diagnostics)
    if meta is None:
        raise CompareError(f"Cannot parse retained parent TIFF metadata: {diagnostics.get('parser_error_type')}: "
                           f"{diagnostics.get('parser_error')}")
    return meta, compressed_position


def _sample_format(page) -> int | tuple[int, ...]:
    tag = page.tags.get("SampleFormat")
    value = tag.value if tag is not None else 1
    if isinstance(value, (tuple, list)):
        return tuple(int(item) for item in value)
    return int(value)


def parse_tiff_prefix(prefix, diagnostics: dict[str, Any] | None = None):
    try:
        with tifffile.TiffFile(prefix if isinstance(prefix, MetadataWindow) else BytesIO(prefix)) as tif:
            page = tif.pages[0]
            return {
                "shape": tuple(page.shape),
                "dtype": str(page.dtype),
                "byteorder": tif.byteorder,
                "compression": int(page.compression),
                "rows_per_strip": int(page.rowsperstrip),
                "dataoffsets": tuple(map(int, page.dataoffsets)),
                "databytecounts": tuple(map(int, page.databytecounts)),
                "bits_per_sample": int(page.bitspersample),
                "samples_per_pixel": int(page.samplesperpixel),
                "sample_format": _sample_format(page),
            }
    except Exception as exc:
        if diagnostics is not None:
            # Only local parser errors, never remote URLs or credentials.
            diagnostics["parser_error_type"] = type(exc).__name__
            diagnostics["parser_error"] = str(exc)[:300]
        return None


def validate_raster_layout(meta: dict[str, Any], lines: int, samples: int, label: str) -> int:
    if meta["shape"] != (lines, samples):
        raise CompareError(f"{label} shape {meta['shape']} disagrees with annotation {(lines, samples)}.")
    if (meta.get("dtype") != "complex64" or meta.get("bits_per_sample") != 32
            or meta.get("samples_per_pixel") != 1 or meta.get("sample_format") != 5):
        raise CompareError(f"{label} TIFF is not the validated complex-integer I/Q sample layout.")
    if meta["compression"] != int(tifffile.COMPRESSION.NONE):
        raise CompareError(f"{label} TIFF has internal compression; refusing unplanned decoding.")
    if meta["rows_per_strip"] != 1 or len(meta["dataoffsets"]) != lines:
        raise CompareError(f"{label} TIFF does not have one independently addressed strip per row.")
    row_bytes = samples * 4  # two signed 16-bit I/Q components per complex sample
    if len(meta["databytecounts"]) != lines or any(count != row_bytes for count in meta["databytecounts"]):
        raise CompareError(f"{label} TIFF strip sizes do not match packed complex-int16 I/Q rows.")
    offsets = meta["dataoffsets"]
    if any(right != left + row_bytes for left, right in zip(offsets, offsets[1:])):
        raise CompareError(f"{label} TIFF pixel rows are not contiguous in the member stream.")
    return row_bytes


def source_metadata(path: Path, lines: int, samples: int) -> tuple[dict[str, Any], int]:
    with tifffile.TiffFile(path) as tif:
        page = tif.pages[0]
        meta = {
            "shape": tuple(page.shape),
            "dtype": str(page.dtype),
            "byteorder": tif.byteorder,
            "compression": int(page.compression),
            "rows_per_strip": int(page.rowsperstrip),
            "dataoffsets": tuple(map(int, page.dataoffsets)),
            "databytecounts": tuple(map(int, page.databytecounts)),
            "bits_per_sample": int(page.bitspersample),
            "samples_per_pixel": int(page.samplesperpixel),
            "sample_format": _sample_format(page),
        }
    return meta, validate_raster_layout(meta, lines, samples, f"Source {path.name}")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def compare_intersection(block: bytes, block_start: int, target: dict[str, Any], source_stream) -> None:
    block_end = block_start + len(block)
    overlap_start = max(block_start, target["parent_start"])
    overlap_end = min(block_end, target["parent_end"])
    if overlap_end <= overlap_start:
        return
    carry = target.get("pending_sample_bytes", b"")
    expected_start = target["parent_start"] + target["compared_bytes"] + len(carry)
    if overlap_start != expected_start:
        raise CompareError("Selected sample stream has a gap or overlapping blocks.")
    actual = carry + block[overlap_start - block_start:overlap_end - block_start]
    length = len(actual) - len(actual) % 4
    target["pending_sample_bytes"] = actual[length:]
    if not length:
        return
    actual = actual[:length]
    source_offset = target["source_start"] + target["compared_bytes"]
    source_stream.seek(source_offset)
    expected = source_stream.read(length)
    if len(expected) != length:
        raise CompareError(f"Source TIFF ended early while reading {target['file_name']}.")
    if len(actual) != len(expected):
        raise CompareError("Internal comparison buffer length mismatch.")
    expected_words = np.frombuffer(expected, dtype=np.uint8).reshape(-1, 4)
    actual_words = np.frombuffer(actual, dtype=np.uint8).reshape(-1, 4)
    unequal = np.any(expected_words != actual_words, axis=1)
    mismatch_count = int(np.count_nonzero(unequal))
    if mismatch_count and target["first_mismatch"] is None:
        first = int(np.flatnonzero(unequal)[0])
        mismatch_byte_offset = target["compared_bytes"] + first * 4
        target["first_mismatch"] = {
            "burst_row": mismatch_byte_offset // target["row_bytes"],
            "sample_in_row": (mismatch_byte_offset % target["row_bytes"]) // 4,
            "component_bytes_differ": int(np.flatnonzero(expected_words[first] != actual_words[first])[0]),
        }
    target["mismatching_complex_samples"] += mismatch_count
    target["compared_bytes"] += length


def stream_and_compare(session, url: str, archive_size: int, info: zipfile.ZipInfo,
                       targets: list[dict[str, Any]], measurement_cap: int,
                       progress: dict[str, Any], checkpoint=None) -> dict[str, Any]:
    member_start = member_data_offset(session, url, archive_size, info)
    if info.compress_type != zipfile.ZIP_DEFLATED:
        raise CompareError("Expected a ZIP_DEFLATED parent measurement member.")
    measurement_bytes_start = session.measurement_bytes
    page_meta, metadata_compressed_bytes = discover_tiff_metadata(
        session, url, archive_size, info, member_start, progress, checkpoint)
    expected_shape = targets[0].get("expected_parent_shape")
    if expected_shape is not None and page_meta["shape"] != expected_shape:
        raise CompareError("Parent TIFF dimensions disagree with parent annotation burst geometry.")
    parent_lines, parent_samples = page_meta["shape"]
    row_bytes = validate_raster_layout(page_meta, parent_lines, parent_samples, "Parent SLC")
    if page_meta["byteorder"] != targets[0]["source_byteorder"]:
        raise CompareError("Parent/source TIFF byte orders differ; exact raw-word comparison is not enabled.")
    if page_meta["sample_format"] != 5:
        raise CompareError("Parent TIFF is not encoded as packed complex-integer I/Q samples.")
    for target in targets:
        if target["samples"] != parent_samples or target["row_bytes"] != row_bytes:
            raise CompareError("Burst/source dimensions disagree with parent measurement TIFF.")
        if (
            target["source_meta"]["dtype"] != page_meta["dtype"]
            or target["source_byteorder"] != page_meta["byteorder"]
            or target["source_meta"]["bits_per_sample"] != page_meta["bits_per_sample"]
            or target["source_meta"]["samples_per_pixel"] != page_meta["samples_per_pixel"]
            or target["source_meta"]["sample_format"] != page_meta["sample_format"]
        ):
            raise CompareError("Parent/source TIFF sample layouts differ; exact raw-word comparison is unsafe.")
        first_row = target["burst_index"] * target["lines"]
        last_row = first_row + target["lines"]
        if last_row > parent_lines:
            raise CompareError("Selected burst rows extend beyond parent measurement dimensions.")
        offsets = page_meta["dataoffsets"]
        target["parent_start"] = offsets[first_row]
        target["parent_end"] = offsets[last_row - 1] + row_bytes
        target["row_bytes"] = row_bytes
        if target["parent_end"] - target["parent_start"] != target["lines"] * row_bytes:
            raise CompareError("Parent TIFF row offsets are not contiguous for a selected burst.")
        target["source_start"] = target["source_meta"]["dataoffsets"][0]
        target["compared_bytes"] = 0
        target["mismatching_complex_samples"] = 0
        target["first_mismatch"] = None
        target["pending_sample_bytes"] = b""
    needed_end = max(target["parent_end"] for target in targets)
    if any(offset < 8 or offset + count > info.file_size
           for offset, count in zip(page_meta["dataoffsets"], page_meta["databytecounts"])):
        raise CompareError("Parent TIFF row addresses lie outside the member.")
    decompressor = zlib.decompressobj(-15)
    uncompressed_position = 0
    compressed_position = 0
    last_checkpoint_position = 0
    if checkpoint:
        progress["phase"] = "samples"
        checkpoint(progress)
    while compressed_position < info.compress_size:
        amount = min(MAX_RANGE_BYTES, info.compress_size - compressed_position)
        pending = fetch_range(session, url, member_start + compressed_position,
                              member_start + compressed_position + amount - 1,
                              archive_size, "measurement")
        compressed_position += amount
        while pending:
            before = len(pending)
            decoded = decompressor.decompress(pending, OUTPUT_BLOCK_BYTES)
            pending = decompressor.unconsumed_tail
            if not decoded and len(pending) == before:
                raise CompareError("Sample DEFLATE decoder stopped making progress.")
            block_start = uncompressed_position
            uncompressed_position += len(decoded)
            if uncompressed_position > info.file_size:
                raise CompareError("Parent measurement expanded beyond its declared size.")
            for target in targets:
                compare_intersection(decoded, block_start, target, target["source_stream"])
            if uncompressed_position >= needed_end:
                break
        progress.update(phase="samples", sample_pass_compressed_bytes=compressed_position,
                        compressed_bytes_read=session.measurement_bytes - measurement_bytes_start,
                        parent_tiff_uncompressed_bytes_scanned=uncompressed_position)
        if checkpoint and compressed_position - last_checkpoint_position >= 64 * 1024 * 1024:
            checkpoint(progress)
            last_checkpoint_position = compressed_position
        if uncompressed_position >= needed_end:
            break
    for target in targets:
        if target["pending_sample_bytes"] or target["compared_bytes"] != target["lines"] * target["row_bytes"]:
            raise CompareError("Parent stream ended before all selected burst samples were compared.")

    return {
        "parent_measurement_member": info.filename,
        "parent_measurement_compression": "ZIP_DEFLATED",
        "compressed_member_bytes": info.compress_size,
        "compressed_bytes_read_for_selected_bursts": compressed_position,
        "metadata_pass_compressed_bytes": metadata_compressed_bytes,
        "measurement_bytes_read_both_passes": session.measurement_bytes - measurement_bytes_start,
        "parent_tiff_uncompressed_bytes_scanned": uncompressed_position,
        "parent_tiff_shape": list(page_meta["shape"]),
        "parent_tiff_dtype": page_meta["dtype"],
        "parent_tiff_rows_per_strip": page_meta["rows_per_strip"],
        "parent_tiff_internal_compression": page_meta["compression"],
        "bursts": [
            {
                "file_name": target["file_name"],
                "parent_burst_index": target["burst_index"],
                "parent_row_start": target["burst_index"] * target["lines"],
                "parent_row_count": target["lines"],
                "complex_samples_compared": target["lines"] * target["samples"],
                "mismatching_complex_samples": target["mismatching_complex_samples"],
                "first_mismatch": target["first_mismatch"],
                "source_sha256": target["source_sha256"],
                "status": "EXACT_PARENT_SAMPLES_MATCH" if not target["mismatching_complex_samples"]
                          else "PARENT_SAMPLE_MISMATCH",
            }
            for target in targets
        ],
    }


def load_bursts(catalogue_path: Path, inputs: dict[str, Any], reports: dict[str, Any], root_dir: Path):
    catalogue = json.loads(catalogue_path.read_text(encoding="utf-8"))
    features = catalogue.get("features", [])
    all_bursts = {burst["file_name"]: burst for product in inputs["products"]
                  for burst in product["source_bursts"]}
    report_by_filename: dict[str, str] = {}
    for report in reports.values():
        for source_path, digest in report["input_sha256"].items():
            report_by_filename[Path(source_path).name] = digest
    resolved = {}
    for feature in features:
        props = feature.get("properties", {})
        filename = props.get("fileName")
        if filename not in all_bursts:
            continue
        if props.get("processingLevel") != "BURST":
            raise CompareError(f"Catalogue product is not BURST level: {filename}")
        parsed = urlparse(props.get("url", ""))
        pieces = parsed.path.strip("/").split("/")
        if parsed.scheme != "https" or parsed.hostname != "sentinel1-burst.asf.alaska.edu" or len(pieces) != 4:
            raise CompareError(f"Unsafe or malformed ASF burst URL for {filename}.")
        index_name = pieces[0]
        if pieces[1:3] != ["IW2", "VV"] or not pieces[3].endswith(".tiff"):
            raise CompareError(f"Unexpected burst channel or path for {filename}.")
        # ASF's endpoint path is /<parent-granule>/IW2/VV/<zero-based-index>.tiff.
        parent_id = index_name
        try:
            burst_index = int(Path(pieces[3]).stem)
        except ValueError as exc:
            raise CompareError(f"Malformed ASF burst index for {filename}.") from exc
        feature_burst = props.get("burst", {})
        if int(feature_burst.get("burstIndex", -1)) != burst_index:
            raise CompareError(f"Catalogue burst index disagrees with its endpoint URL for {filename}.")
        if feature_burst.get("subswath") != "IW2" or props.get("polarization") != "VV":
            raise CompareError(f"Catalogue burst identity mismatch for {filename}.")
        source = all_bursts[filename]
        source_path = Path(source["path"])
        if not source_path.is_absolute():
            source_path = root_dir / source_path
        resolved[filename] = {
            **source,
            "path": str(source_path.resolve()),
            "parent_granule_id": parent_id,
            "burst_index": burst_index,
            "burst_id": feature_burst.get("fullBurstID"),
            "provider_url": props["url"],
            "provider_pixel_payload_bytes": int(props["bytes"]),
            "source_sha256": report_by_filename.get(filename),
        }
    missing = sorted(set(all_bursts) - set(resolved))
    if missing:
        raise CompareError(f"Saved ASF catalogue response does not map all local bursts: {missing}")
    return resolved


def map_probe_products(inputs: dict[str, Any], probe: dict[str, Any]) -> dict[str, dict[str, Any]]:
    input_products = {item["parent_granule_id"]: item for item in inputs["products"]}
    probe_products = {item["parent_granule_id"]: item for item in probe["products"]}
    if set(input_products) != set(probe_products):
        raise CompareError("Range probe products do not match the saved parent archive inputs.")
    mapped = {}
    for parent_id, probe_product in probe_products.items():
        input_product = input_products[parent_id]
        if int(input_product["archive_size_bytes_from_catalogue"]) != int(
            probe_product["catalogue_archive_size_bytes"]
        ):
            raise CompareError(f"Catalogue archive size disagrees between inputs and range probe for {parent_id}.")
        mapped[parent_id] = {**probe_product, "url": input_product["url"]}
    return mapped


def summarize_completed_products(products, bursts):
    expected_names = set(bursts)
    seen = set()
    compared = mismatches = expected = 0
    for product in products:
        for result in product["bursts"]:
            name = result["file_name"]
            if name not in expected_names or name in seen:
                raise CompareError("Completed products contain unexpected or duplicate bursts.")
            seen.add(name)
            source = bursts[name]
            payload = source["provider_pixel_payload_bytes"]
            if payload <= 0 or payload % 4:
                raise CompareError("Reviewed burst payload is not a whole number of I/Q samples.")
            count = payload // 4
            if (result["complex_samples_compared"] != count
                    or result["parent_row_count"] * product["parent_tiff_shape"][1] != count):
                raise CompareError("Completed sample count disagrees with reviewed burst payload.")
            if (product["parent_granule_id"] != source["parent_granule_id"]
                    or result["parent_burst_index"] != source["burst_index"]
                    or result["source_sha256"] != source["source_sha256"]):
                raise CompareError("Completed burst identity disagrees with reviewed inputs.")
            unequal = result["mismatching_complex_samples"]
            if not isinstance(unequal, int) or not 0 <= unequal <= count:
                raise CompareError("Completed mismatch count is invalid.")
            compared += result["complex_samples_compared"]
            expected += count
            mismatches += unequal
    if seen != expected_names:
        raise CompareError("Not all reviewed bursts have completed sample comparisons.")
    return dict(complex_samples_compared=compared, expected_complex_samples=expected,
                mismatching_complex_samples=mismatches)


def run(args) -> dict[str, Any]:
    try:
        from remotezip import RemoteZip
    except ImportError:
        raise CompareError(
            "The selected Python environment lacks remotezip; use the configured burst2safe Python environment."
        ) from None

    if args.output.exists():
        raise CompareError(f"Refusing to overwrite existing report: {args.output}")
    inputs = json.loads(args.inputs.read_text(encoding="utf-8"))
    probe = json.loads(args.probe.read_text(encoding="utf-8"))
    if probe.get("measurement_tiff_payload_read") is not False:
        raise CompareError("Prior range probe must confirm no measurement payload was read.")
    comparison_reports = {
        "reference": json.loads(args.reference_comparison.read_text(encoding="utf-8")),
        "secondary": json.loads(args.secondary_comparison.read_text(encoding="utf-8")),
    }
    bursts = load_bursts(args.catalogue, inputs, comparison_reports, args.inputs.resolve().parent.parent)
    for burst in bursts.values():
        source_path = Path(burst["path"])
        if not source_path.is_file():
            raise CompareError(f"Retained source burst is missing: {burst['file_name']}.")
        expected_hash = burst.get("source_sha256")
        if not expected_hash or sha256_file(source_path) != expected_hash:
            raise CompareError(f"Retained source burst SHA-256 differs from the reviewed comparison: {burst['file_name']}.")
    expected_products = map_probe_products(inputs, probe)
    if set(expected_products) != {burst["parent_granule_id"] for burst in bursts.values()}:
        raise CompareError("Saved catalogue parent granules disagree with the ZIP range probe.")
    total_compressed_cap = sum(
        item["selected_measurement_member"]["compressed_size_bytes"]
        for item in probe["products"]
    )
    if total_compressed_cap > 2_793_963_768:
        raise CompareError("Selected parent measurement members exceed the explicitly authorized 2.79 GB cap.")
    total_compressed_cap *= 2  # User-authorized two-pass bound: 5,587,927,536 bytes.
    token = os.environ.get("EARTHDATA_TOKEN", "").strip()
    if not token:
        raise CompareError("EARTHDATA_TOKEN is not set in this shell; token was not requested or displayed.")
    logging.disable(logging.CRITICAL)
    session = make_session(token, total_compressed_cap)
    products = []
    partial_path = args.output.with_name(args.output.stem + ".partial" + args.output.suffix)
    if partial_path.exists():
        raise CompareError(f"Refusing to overwrite existing partial report: {partial_path}")

    def save_partial(progress: dict[str, Any] | None = None) -> None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        partial = {
            "schema_version": "parent-slc-burst-sample-comparison-v1",
            "status": "INCOMPLETE",
            "measurement_bytes_read": session.measurement_bytes,
            "measurement_member_compressed_bytes_upper_bound": total_compressed_cap // 2,
            "measurement_transfer_bytes_upper_bound": total_compressed_cap,
            "total_transfer_bytes_upper_bound": MAX_TOTAL_TRANSFER_BYTES,
            "metadata_bytes_read": session.metadata_bytes,
            "total_range_response_bytes": session.response_bytes,
            "attempted_range_budget_bytes": session.transfer_budget_bytes,
            "range_request_count": len(session.range_log),
            "range_requests": session.range_log,
            "completed_products": products,
            "current_product_progress": progress,
            "note": "Partial checkpoint only; it does not establish sample equality or resume the transfer.",
        }
        partial_path.write_text(json.dumps(partial, indent=2) + "\n", encoding="utf-8")
        if progress is not None:
            print(
                f"Progress {progress['parent_granule_id']} [{progress.get('phase', 'unknown')}]: "
                f"{progress.get('compressed_bytes_read', 0):,} bytes in this parent; "
                f"{session.measurement_bytes:,} / {total_compressed_cap:,} measurement bytes total.",
                flush=True,
            )

    by_parent: dict[str, list[dict[str, Any]]] = {}
    for burst in bursts.values():
        by_parent.setdefault(burst["parent_granule_id"], []).append(burst)

    for parent_id, selected in by_parent.items():
        product = expected_products[parent_id]
        url = product["url"]
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != "datapool.asf.alaska.edu":
            raise CompareError("Unsafe or non-ASF parent ZIP URL in range probe.")
        session.current_category = "metadata"
        with RemoteZip(url, session=session, initial_buffer_size=64 * 1024) as archive:
            if archive.size() != product["catalogue_archive_size_bytes"]:
                raise CompareError(f"Parent ZIP length changed for {parent_id}.")
            expected_member = product["selected_measurement_member"]
            member = archive.getinfo(expected_member["name"])
            if member.compress_type != zipfile.ZIP_DEFLATED:
                raise CompareError(f"Parent measurement member is no longer ZIP_DEFLATED for {parent_id}.")
            if member.compress_size != expected_member["compressed_size_bytes"]:
                raise CompareError(f"Parent measurement member size changed for {parent_id}.")
            annotation_candidates = [
                name for name in product["annotation_member_names"]
                if "iw2-slc-vv" in name.lower()
            ]
            if len(annotation_candidates) != 1:
                raise CompareError(f"Expected one parent IW2/VV annotation member for {parent_id}.")
            annotation_info = archive.getinfo(annotation_candidates[0])
            annotation = inflate_member(session, url, archive.size(), annotation_info,
                                        "metadata", MAX_METADATA_BYTES)
            lines, samples, burst_count, _ = xml_values(annotation)
            prepared_targets = []
            open_sources = []
            try:
                for burst in sorted(selected, key=lambda b: b["burst_index"]):
                    if burst["burst_index"] >= burst_count:
                        raise CompareError(f"Burst index {burst['burst_index']} is outside the parent annotation list.")
                    source_path = Path(burst["path"])
                    source_meta, row_bytes = source_metadata(source_path, lines, samples)
                    if int(np.prod(source_meta["shape"], dtype=np.int64)) * 4 != burst["provider_pixel_payload_bytes"]:
                        raise CompareError(f"Local source dimensions disagree with ASF payload bytes: {burst['file_name']}.")
                    source_file = source_path.open("rb")
                    open_sources.append(source_file)
                    prepared_targets.append({
                        **burst,
                        "lines": lines,
                        "samples": samples,
                        "row_bytes": row_bytes,
                        "source_meta": source_meta,
                        "source_stream": source_file,
                        "source_byteorder": source_meta["byteorder"],
                        "expected_parent_shape": (lines * burst_count, samples),
                    })
                progress = {"parent_granule_id": parent_id}
                session.current_category = "measurement"
                product_result = stream_and_compare(
                    session, url, archive.size(), member, prepared_targets,
                    total_compressed_cap, progress, save_partial
                )
                product_result["parent_granule_id"] = parent_id
                product_result["progress"] = progress
                products.append(product_result)
                save_partial(None)
                print(
                    f"Compared {parent_id}: {progress['compressed_bytes_read']} compressed bytes read; "
                    f"{sum(b['complex_samples_compared'] for b in product_result['bursts'])} complex samples checked.",
                    flush=True,
                )
            finally:
                for source_file in open_sources:
                    source_file.close()

    summary = summarize_completed_products(products, bursts)
    mismatches = summary["mismatching_complex_samples"]
    expected_samples = summary["expected_complex_samples"]
    compared_samples = summary["complex_samples_compared"]
    return {
        "schema_version": "parent-slc-burst-sample-comparison-v1",
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "EXACT_PARENT_SLC_BURST_SAMPLES_MATCH" if mismatches == 0 else "PARENT_SLC_BURST_SAMPLE_MISMATCH",
        "provider_lineage": "ASF catalogue BURST endpoints mapped to parent SLC granules and burst indexes",
        "range_requests_only": True,
        "measurement_zip_compression": "ZIP_DEFLATED",
        "measurement_bytes_read": session.measurement_bytes,
        "measurement_member_compressed_bytes_upper_bound": total_compressed_cap // 2,
        "measurement_transfer_bytes_upper_bound": total_compressed_cap,
        "total_transfer_bytes_upper_bound": MAX_TOTAL_TRANSFER_BYTES,
        "metadata_bytes_read": session.metadata_bytes,
        "total_range_response_bytes": session.response_bytes,
        "attempted_range_budget_bytes": session.transfer_budget_bytes,
        "range_request_count": len(session.range_log),
        "range_requests": session.range_log,
        "complex_samples_compared": compared_samples,
        "expected_complex_samples": expected_samples,
        "mismatching_complex_samples": mismatches,
        "products": products,
        "limitations": [
            "Exact equality applies only to the selected IW2/VV burst sample rows and does not establish geolocation, phase quality or InSAR readiness.",
            "No complete parent SAFE archive or full measurement TIFF was materialized; the first DEFLATE pass retained only a bounded metadata window and the second compared selected burst rows.",
            "A .partial.json checkpoint is written during streaming; it is diagnostic only and cannot resume an interrupted range transfer.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path(__file__).resolve().parents[1]
    parser.add_argument("--inputs", type=Path, default=root / "work/parent-slcs-range-probe-inputs-20261010.json")
    parser.add_argument("--probe", type=Path, default=root / "work/parent-slcs-range-probe-20261010.json")
    parser.add_argument("--catalogue", type=Path, default=root / "work/runs/6be2e6be30f84390b7f0e65f39e32f7d/response-0000.json")
    parser.add_argument("--reference-comparison", type=Path, default=root / "work/burst-source-comparison-reference-20261010.json")
    parser.add_argument("--secondary-comparison", type=Path, default=root / "work/burst-source-comparison-secondary-20261010.json")
    parser.add_argument("--output", type=Path, default=root / "work/parent-slcs-burst-sample-comparison-20261010.json")
    args = parser.parse_args(argv)
    try:
        from insar_monitor.artifact_helpers import protect_output, new_json
        inputs = [args.inputs, args.probe, args.catalogue, args.reference_comparison, args.secondary_comparison]
        protect_output(args.output, inputs)
        protect_output(args.output.with_name(args.output.stem + ".partial" + args.output.suffix), inputs)
        result = run(args)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        new_json(args.output, result)
        partial_path = args.output.with_name(args.output.stem + ".partial" + args.output.suffix)
        if partial_path.exists():
            partial_path.unlink()
    except CompareError as exc:
        print(str(exc), file=sys.stderr)
        partial_path = args.output.with_name(args.output.stem + ".partial" + args.output.suffix)
        if partial_path.exists():
            print(f"Partial progress report: {partial_path}", file=sys.stderr)
        return 2
    except KeyError as exc:
        frame = traceback.extract_tb(exc.__traceback__)[-1]
        missing_key = repr(exc.args[0]) if exc.args else "<unknown>"
        print(
            f"Comparison stopped: unexpected missing field {missing_key} "
            f"at {Path(frame.filename).name}:{frame.lineno}.",
            file=sys.stderr,
        )
        partial_path = args.output.with_name(args.output.stem + ".partial" + args.output.suffix)
        if partial_path.exists():
            print(f"Partial progress report: {partial_path}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Comparison stopped safely ({type(exc).__name__}); credentials were not displayed.", file=sys.stderr)
        partial_path = args.output.with_name(args.output.stem + ".partial" + args.output.suffix)
        if partial_path.exists():
            print(f"Partial progress report: {partial_path}", file=sys.stderr)
        return 1
    print(f"Status: {result['status']}")
    print(f"Complex samples compared: {result['complex_samples_compared']}")
    print(f"Mismatching complex samples: {result['mismatching_complex_samples']}")
    print(f"Measurement range bytes: {result['measurement_bytes_read']} / {result['measurement_transfer_bytes_upper_bound']}")
    print(f"Report: {args.output}")
    if isinstance(result.get("mismatching_complex_samples"), int) and result["mismatching_complex_samples"] > 0:
        return 1
    if (type(result.get("mismatching_complex_samples")) is not int
            or result["mismatching_complex_samples"] != 0
            or type(result.get("complex_samples_compared")) is not int
            or type(result.get("expected_complex_samples")) is not int
            or result.get("status") != "EXACT_PARENT_SLC_BURST_SAMPLES_MATCH"
            or result.get("complex_samples_compared", 0) <= 0
            or result.get("complex_samples_compared") != result.get("expected_complex_samples")):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
