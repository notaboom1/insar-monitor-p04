"""Bounded retrieval and validation of precise Sentinel-1 POEORB products."""
from __future__ import annotations

import hashlib
import html.parser
import math
import os
import re
import tempfile
import time
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit

import httpx
from defusedxml import ElementTree as ET

ESA_POEORB_BASE = "https://step.esa.int/auxdata/orbits/Sentinel-1/POEORB/"
_ORBIT_NAME = re.compile(
    r"(?P<platform>S1[ABCD])_OPER_AUX_POEORB_OPOD_"
    r"(?P<generated>\d{8}T\d{6})_V"
    r"(?P<start>\d{8}T\d{6})_(?P<stop>\d{8}T\d{6})\.EOF\.zip"
)
_MAX_INDEX_BYTES = 8 * 1024**2
_MAX_ARCHIVE_BYTES = 8 * 1024**2
_MAX_EOF_BYTES = 32 * 1024**2
_MAX_MONTH_INDEXES = 4
_MAX_RESPONSE_BYTES = _MAX_MONTH_INDEXES * _MAX_INDEX_BYTES + _MAX_ARCHIVE_BYTES
_MAX_REQUESTS = _MAX_MONTH_INDEXES + 1
_MAX_SECONDS = 600


class OrbitAcquisitionError(RuntimeError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class OrbitCandidate:
    filename: str
    url: str
    platform: str
    generated_utc: datetime
    valid_from_utc: datetime
    valid_to_utc: datetime


class _Links(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() != "a":
            return
        href = dict(attrs).get("href")
        if isinstance(href, str):
            self.hrefs.append(href)


def _utc(value: datetime | str, field: str) -> datetime:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"{field} must be an ISO-8601 timestamp") from exc
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must include a UTC offset")
    return value.astimezone(timezone.utc)


def _month_starts(start: datetime, stop: datetime) -> list[datetime]:
    # POEORB validity can straddle the acquisition month. Include the adjacent
    # months on both sides, but bound the catalogue work to four index pages.
    left = (start - timedelta(days=32)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    right = (stop + timedelta(days=32)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    result = []
    current = left
    while current <= right:
        result.append(current)
        year, month = current.year, current.month
        current = current.replace(year=year + (month == 12), month=1 if month == 12 else month + 1)
    if len(result) > _MAX_MONTH_INDEXES:
        raise OrbitAcquisitionError("ORBIT_INTERVAL_TOO_WIDE", "POEORB lookup interval spans too many month indexes")
    return result


def _candidate_from_name(name: str, platform: str, base_url: str) -> OrbitCandidate | None:
    match = _ORBIT_NAME.fullmatch(name)
    if not match or match.group("platform") != platform:
        return None
    try:
        generated = datetime.strptime(match.group("generated"), "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
        valid_from = datetime.strptime(match.group("start"), "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
        valid_to = datetime.strptime(match.group("stop"), "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    if valid_to <= valid_from:
        return None
    return OrbitCandidate(name, urljoin(base_url, name), platform, generated, valid_from, valid_to)


def _index_url(platform: str, month: datetime) -> str:
    return f"{ESA_POEORB_BASE}{platform}/{month:%Y/%m}/"


def _reject_linked_path(path: Path) -> None:
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current = current / part
        is_junction = getattr(current, "is_junction", lambda: False)()
        if current.is_symlink() or is_junction:
            raise OrbitAcquisitionError("ORBIT_OUTPUT_INVALID", "POEORB output path cannot traverse a link or junction")


def _read_response(response: httpx.Response, *, max_bytes: int, deadline: float,
                   cancelled: Callable[[], bool], budget: list[int]) -> bytes:
    if response.status_code != 200:
        raise OrbitAcquisitionError("ORBIT_HTTP_STATUS", f"ESA POEORB endpoint returned HTTP {response.status_code}")
    if response.headers.get("content-encoding", "identity").casefold() != "identity":
        raise OrbitAcquisitionError("ORBIT_ENCODING_UNSUPPORTED", "ESA POEORB response used unexpected content encoding")
    declared = response.headers.get("content-length")
    try:
        declared_bytes = int(declared) if declared is not None else None
    except ValueError:
        declared_bytes = None
    if declared_bytes is not None and (declared_bytes < 0 or declared_bytes > max_bytes):
        raise OrbitAcquisitionError("ORBIT_RESPONSE_LIMIT", "ESA POEORB response exceeds its per-file byte limit")
    output = bytearray()
    for block in response.iter_bytes():
        if cancelled():
            raise OrbitAcquisitionError("ORBIT_CANCELLED", "POEORB acquisition was cancelled")
        if time.monotonic() >= deadline:
            raise OrbitAcquisitionError("ORBIT_DEADLINE", "POEORB acquisition exceeded its deadline")
        budget[0] += len(block)
        if len(output) + len(block) > max_bytes or budget[0] > _MAX_RESPONSE_BYTES:
            raise OrbitAcquisitionError("ORBIT_RESPONSE_LIMIT", "POEORB acquisition exceeded its response byte budget")
        output.extend(block)
    if declared_bytes is not None and len(output) != declared_bytes:
        raise OrbitAcquisitionError("ORBIT_LENGTH_MISMATCH", "ESA POEORB response length differs from Content-Length")
    return bytes(output)


def _parse_index(data: bytes, platform: str, base_url: str) -> list[OrbitCandidate]:
    try:
        parser = _Links()
        parser.feed(data.decode("utf-8"))
        parser.close()
    except (UnicodeDecodeError, ValueError) as exc:
        raise OrbitAcquisitionError("ORBIT_INDEX_INVALID", "ESA POEORB index is not valid UTF-8 HTML") from exc
    candidates = []
    for href in parser.hrefs:
        # Do not follow nested, absolute, query-bearing, or path-like links.
        if (PurePosixPath(href).name != href or PureWindowsPath(href).name != href
                or href in {".", ".."} or not href.endswith(".EOF.zip")):
            continue
        item = _candidate_from_name(href, platform, base_url)
        if item is not None:
            candidates.append(item)
    return candidates


def _parse_time(value: str | None, field: str) -> datetime:
    if not isinstance(value, str):
        raise OrbitAcquisitionError("ORBIT_EOF_INVALID", f"Precise orbit has no {field}")
    cleaned = value.strip().removeprefix("UTC=")
    try:
        result = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise OrbitAcquisitionError("ORBIT_EOF_INVALID", f"Precise orbit has invalid {field}") from exc
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def _read_archive(data: bytes, candidate: OrbitCandidate, platform: str,
                  start: datetime, stop: datetime) -> tuple[bytes, int, datetime, datetime]:
    try:
        import io
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            files = [item for item in archive.infolist() if not item.is_dir()]
            wanted = candidate.filename.removesuffix(".zip")
            source = urlsplit(candidate.url)
            expected_url_path = (
                f"/auxdata/orbits/Sentinel-1/POEORB/{platform}/"
                f"{candidate.valid_from_utc:%Y/%m}/{candidate.filename}"
            )
            if (source.scheme != "https" or source.hostname != "step.esa.int"
                    or source.query or source.fragment or source.path != expected_url_path):
                raise OrbitAcquisitionError("ORBIT_SOURCE_INVALID",
                                            "POEORB URL does not match its exact ESA acquisition month")
            expected_members = {wanted, f"var/www{source.path.removesuffix('.zip')}"}
            if (not 1 <= len(files) <= 2 or any(
                    item.filename not in expected_members
                    or item.file_size > _MAX_EOF_BYTES or item.flag_bits & 1
                    or (item.compress_size == 0 and item.file_size > 0)
                    or (item.compress_size > 0 and item.file_size / item.compress_size > 128)
                    for item in files)):
                raise OrbitAcquisitionError("ORBIT_ARCHIVE_CONTENTS", "POEORB ZIP has unexpected members")
            raw = archive.read(files[0])
            if any(archive.read(item) != raw for item in files[1:]):
                raise OrbitAcquisitionError("ORBIT_ARCHIVE_CONFLICT", "POEORB ZIP contains conflicting duplicate EOF files")
    except OrbitAcquisitionError:
        raise
    except (OSError, zipfile.BadZipFile, KeyError, RuntimeError) as exc:
        raise OrbitAcquisitionError("ORBIT_ARCHIVE_INVALID", "ESA response is not a valid POEORB ZIP") from exc
    if len(raw) > _MAX_EOF_BYTES:
        raise OrbitAcquisitionError("ORBIT_ARCHIVE_CONTENTS", "POEORB EOF exceeds its uncompressed size limit")
    try:
        root = ET.fromstring(raw)
    except Exception as exc:
        raise OrbitAcquisitionError("ORBIT_EOF_INVALID", "POEORB EOF XML is invalid") from exc
    fixed = root.find("Earth_Explorer_Header/Fixed_Header")
    if fixed is None or fixed.findtext("File_Type") != "AUX_POEORB":
        raise OrbitAcquisitionError("ORBIT_TYPE_MISMATCH", "ESA product is not AUX_POEORB")
    mission = (fixed.findtext("Mission") or "").casefold()
    if mission not in {platform.casefold(), ("sentinel-1" + platform[-1]).casefold()}:
        raise OrbitAcquisitionError("ORBIT_PLATFORM_MISMATCH", "POEORB mission does not match the selected acquisition platform")
    # Earth_Explorer AUX_POEORB products place the validity bounds inside
    # Fixed_Header/Validity_Period. Keep the direct-child fallback for older
    # locally cached variants, but always prefer the standard nested fields.
    valid_from = _parse_time(
        fixed.findtext("Validity_Period/Validity_Start") or fixed.findtext("Validity_Start"),
        "Validity_Start",
    )
    valid_to = _parse_time(
        fixed.findtext("Validity_Period/Validity_Stop") or fixed.findtext("Validity_Stop"),
        "Validity_Stop",
    )
    if valid_to <= valid_from or valid_from > start or valid_to < stop:
        raise OrbitAcquisitionError("ORBIT_COVERAGE_MISMATCH", "POEORB validity interval does not cover the complete acquisition")
    vectors = root.findall("Data_Block/List_of_OSVs/OSV")
    vector_list = root.find("Data_Block/List_of_OSVs")
    if (not vectors or vector_list is None
            or vector_list.attrib.get("count") != str(len(vectors))):
        raise OrbitAcquisitionError("ORBIT_VECTORS_MISSING", "POEORB contains no state vectors")
    stamps = [_parse_time(item.findtext("UTC"), "OSV UTC") for item in vectors]
    if any(a >= b for a, b in zip(stamps, stamps[1:])):
        raise OrbitAcquisitionError("ORBIT_VECTORS_ORDER", "POEORB state vectors are not strictly time ordered")
    if stamps[0] > start or stamps[-1] < stop:
        raise OrbitAcquisitionError("ORBIT_VECTOR_COVERAGE", "POEORB state vectors do not cover the complete acquisition")
    for vector in vectors:
        for tag, expected_unit in [(axis, "m") for axis in "XYZ"] + [("V" + axis, "m/s") for axis in "XYZ"]:
            node = vector.find(tag)
            if node is None:
                raise OrbitAcquisitionError("ORBIT_VECTOR_INVALID", f"POEORB state vector is missing {tag}")
            unit = node.attrib.get("unit", expected_unit)
            try:
                value = float(node.text)
            except (TypeError, ValueError) as exc:
                raise OrbitAcquisitionError("ORBIT_VECTOR_INVALID", f"POEORB state vector has invalid {tag}") from exc
            if unit != expected_unit or not math.isfinite(value):
                raise OrbitAcquisitionError("ORBIT_VECTOR_INVALID", f"POEORB state vector has invalid {tag} units or value")
    return raw, len(vectors), valid_from, valid_to


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch_precise_orbit(platform: str, start_utc: datetime | str, stop_utc: datetime | str,
                        output_directory: Path | str, *, confirmed: bool = False,
                        client: httpx.Client | None = None,
                        cancelled: Callable[[], bool] | None = None,
                        progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """Fetch one exact ESA POEORB that covers an acquisition interval.

    Network access is explicit through ``confirmed=True``. Catalogue requests,
    response bytes, archive size, output names, XML, platform and validity are
    bounded and verified before the EOF is returned to a SAR worker.
    """
    if confirmed is not True:
        raise OrbitAcquisitionError("ORBIT_CONFIRMATION_REQUIRED", "Explicit confirmation is required before ESA orbit access")
    platform = str(platform).upper()
    if platform not in {"S1A", "S1B", "S1C", "S1D"}:
        raise ValueError("platform must be Sentinel-1A/B/C/D")
    start, stop = _utc(start_utc, "start_utc"), _utc(stop_utc, "stop_utc")
    if stop <= start:
        raise ValueError("stop_utc must be after start_utc")
    cancelled = cancelled or (lambda: False)
    progress = progress or (lambda event: None)
    directory = Path(output_directory).absolute()
    _reject_linked_path(directory)
    if directory.exists() and (directory.is_symlink() or not directory.is_dir()):
        raise OrbitAcquisitionError("ORBIT_OUTPUT_INVALID", "POEORB output path must be a real directory")
    directory.mkdir(parents=True, exist_ok=True)
    if directory.is_symlink():
        raise OrbitAcquisitionError("ORBIT_OUTPUT_INVALID", "POEORB output directory cannot be a symbolic link")
    directory = directory.resolve(strict=True)
    deadline = time.monotonic() + _MAX_SECONDS
    budget = [0]
    owned_client = client is None
    client = client or httpx.Client(follow_redirects=False, trust_env=True,
                                    headers={"Accept-Encoding": "identity", "User-Agent": "InSAR-Monitor/0.3.0"})
    request_count = 0
    try:
        candidates: dict[str, OrbitCandidate] = {}
        for month in _month_starts(start, stop):
            if cancelled():
                raise OrbitAcquisitionError("ORBIT_CANCELLED", "POEORB lookup was cancelled")
            if time.monotonic() >= deadline:
                raise OrbitAcquisitionError("ORBIT_DEADLINE", "POEORB lookup exceeded its deadline")
            index_url = _index_url(platform, month)
            parsed = urlsplit(index_url)
            if parsed.scheme != "https" or parsed.hostname != "step.esa.int":
                raise OrbitAcquisitionError("ORBIT_SOURCE_INVALID", "POEORB index escaped the official ESA host")
            request_count += 1
            if request_count > _MAX_REQUESTS:
                raise OrbitAcquisitionError("ORBIT_REQUEST_LIMIT", "POEORB request limit reached")
            progress({"stage": "ORBIT_INDEX", "platform": platform, "month": month.strftime("%Y-%m"),
                      "request_count": request_count})
            with client.stream("GET", index_url, timeout=httpx.Timeout(60, connect=10), follow_redirects=False) as response:
                if response.status_code == 404:
                    continue
                index = _read_response(response, max_bytes=_MAX_INDEX_BYTES, deadline=deadline,
                                        cancelled=cancelled, budget=budget)
            for candidate in _parse_index(index, platform, index_url):
                if candidate.valid_from_utc <= start and candidate.valid_to_utc >= stop:
                    candidates[candidate.filename] = candidate
        if not candidates:
            raise OrbitAcquisitionError("PRECISE_ORBIT_UNAVAILABLE", "ESA catalog has no POEORB covering the complete acquisition interval")
        selected = max(candidates.values(), key=lambda item: (item.generated_utc,
            -(item.valid_to_utc - item.valid_from_utc).total_seconds(), item.filename))
        final_archive = directory / selected.filename
        final_eof = directory / selected.filename.removesuffix(".zip")
        if final_archive.exists() or final_archive.is_symlink() or final_eof.exists() or final_eof.is_symlink():
            if any(path.is_symlink() for path in (final_archive, final_eof)) or not all(path.is_file() for path in (final_archive, final_eof)):
                raise OrbitAcquisitionError("ORBIT_CACHE_INVALID", "Partial or linked cached POEORB cannot be reused")
            if final_archive.stat().st_size > _MAX_ARCHIVE_BYTES or final_eof.stat().st_size > _MAX_EOF_BYTES:
                raise OrbitAcquisitionError("ORBIT_CACHE_INVALID", "Cached POEORB exceeds its size limit")
            archive_bytes = final_archive.read_bytes()
            raw, vector_count, valid_from, valid_to = _read_archive(archive_bytes, selected, platform, start, stop)
            if final_eof.read_bytes() != raw:
                raise OrbitAcquisitionError("ORBIT_CACHE_MISMATCH", "Cached POEORB archive and EOF bytes differ")
            cache_hit = True
        else:
            parsed = urlsplit(selected.url)
            if parsed.scheme != "https" or parsed.hostname != "step.esa.int" or parsed.query or parsed.fragment:
                raise OrbitAcquisitionError("ORBIT_SOURCE_INVALID", "POEORB download URL escaped the official ESA host")
            request_count += 1
            if request_count > _MAX_REQUESTS:
                raise OrbitAcquisitionError("ORBIT_REQUEST_LIMIT", "POEORB request limit reached")
            progress({"stage": "ORBIT_DOWNLOAD", "filename": selected.filename, "request_count": request_count})
            with client.stream("GET", selected.url, timeout=httpx.Timeout(60, connect=10), follow_redirects=False) as response:
                archive_bytes = _read_response(response, max_bytes=_MAX_ARCHIVE_BYTES, deadline=deadline,
                                               cancelled=cancelled, budget=budget)
            raw, vector_count, valid_from, valid_to = _read_archive(archive_bytes, selected, platform, start, stop)
            temp_paths: list[Path] = []
            try:
                for final, data in ((final_archive, archive_bytes), (final_eof, raw)):
                    fd, temp_name = tempfile.mkstemp(prefix=".poeorb-", suffix=".part", dir=directory)
                    temp = Path(temp_name)
                    temp_paths.append(temp)
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(data)
                        stream.flush()
                        os.fsync(stream.fileno())
                if final_archive.exists() or final_archive.is_symlink() or final_eof.exists() or final_eof.is_symlink():
                    raise OrbitAcquisitionError("ORBIT_OUTPUT_EXISTS", "POEORB output appeared during download")
                os.replace(temp_paths[0], final_archive)
                os.replace(temp_paths[1], final_eof)
            finally:
                for temp in temp_paths:
                    temp.unlink(missing_ok=True)
            cache_hit = False
        if cancelled():
            raise OrbitAcquisitionError("ORBIT_CANCELLED", "POEORB acquisition was cancelled before receipt")
        return {"schema_version": "insar-precise-orbit-receipt/1", "status": "POEORB_VERIFIED",
            "provider": "ESA_STEP", "platform": platform,
            "requested_interval_utc": {"start": start.isoformat(), "stop": stop.isoformat()},
            "selected": {"filename": selected.filename, "url": selected.url,
                "generated_utc": selected.generated_utc.isoformat(),
                "valid_from_utc": valid_from.isoformat(), "valid_to_utc": valid_to.isoformat(),
                "orbit_type": "POEORB", "vector_count": vector_count},
            "archive_path": str(final_archive), "archive_bytes": final_archive.stat().st_size,
            "archive_sha256": _sha256(archive_bytes), "eof_path": str(final_eof),
            "eof_bytes": len(raw), "eof_sha256": _sha256(raw),
            "request_count": request_count, "response_bytes": budget[0], "cache_hit": cache_hit,
            "scientific_readiness": "NOT_VALIDATED"}
    finally:
        if owned_client:
            client.close()

