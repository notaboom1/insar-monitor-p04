"""Metered TIFF/XML inputs for upstream offline local2safe assembly.

Uses the existing host-scoped auth, strong-ETag range resume, locks and SHA-256
transport. All assets fetched by one instance share deadline/request/body quotas.
"""
from __future__ import annotations
import hashlib
import json
import time
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .path_safety import is_junction
from .transfer import (BurstDownloader, DownloadError, IntegrityError, check_disk,
                       file_lock, file_sha256, validate_source)
from .provenance import atomic_json


def burst_asset_sources(scene):
    """Return the exact ASF data/metadata URLs and local2safe file names."""
    if (not scene.parent_slc_id or not scene.subswath or scene.burst_index is None
            or scene.product_type != "BURST"):
        raise DownloadError("Selected ASF burst has an incomplete parent/burst identity")
    base = (f"https://sentinel1-burst.asf.alaska.edu/{scene.parent_slc_id}/"
            f"{scene.subswath}/{scene.polarization}/{scene.burst_index}")
    validate_source(base + ".zip")
    tiff_url, xml_url = base + ".tiff", base + ".xml"
    if scene.url != tiff_url or xml_url not in scene.additional_urls:
        raise IntegrityError("Asset URL does not match selected parent/burst identity")
    return {"tiff_url": tiff_url, "xml_url": xml_url,
            "tiff_filename": scene.granule_id + ".tiff",
            "xml_filename": scene.parent_slc_id + "_" + scene.polarization + ".xml"}


class BurstAssetDownloader(BurstDownloader):
    completion_status = "BURST_ASSET_COMPLETE_UNVALIDATED"

    def _spec(self, scene, kind):
        if kind not in {"tiff", "xml"}:
            raise DownloadError("Unsupported burst asset kind")
        sources = burst_asset_sources(scene)
        url, filename = sources[kind + "_url"], sources[kind + "_filename"]
        key = hashlib.sha256((url + "\0" + filename).encode()).hexdigest()
        return url, filename, self.settings.cache_dir.resolve() / key

    def import_local_asset(self, scene, kind, source: Path):
        """Explicit local cache import; source is copied, never modified."""
        url, filename, root = self._spec(scene, kind)
        if source.is_symlink() or is_junction(source) or not source.is_file():
            raise IntegrityError("Local input source is missing or linked")
        limit = min(self.settings.max_archive_bytes, self.settings.max_xml_bytes) if kind == "xml" else self.settings.max_archive_bytes
        if source.stat().st_size > limit:
            raise DownloadError("Local input exceeds asset quota")
        if root.is_symlink() or is_junction(root):
            raise IntegrityError("Linked input cache refused")
        root.mkdir(parents=True, exist_ok=True)
        final = root / ("asset." + kind)
        temporary = root / "import.part"
        receipt_path = root / "receipt.json"
        self.kind = kind
        with file_lock(root / ".lock"):
            allowed = {".lock", temporary.name, final.name, receipt_path.name}
            unexpected = [path.name for path in root.iterdir() if path.name not in allowed]
            if unexpected:
                raise IntegrityError("Local cache entry contains undeclared files; manual quarantine required")
            if final.is_file() and receipt_path.is_file():
                receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
                if (receipt.get("source_url") != url or receipt.get("filename") != filename
                        or receipt.get("status") != self.completion_status
                        or receipt.get("bytes") != final.stat().st_size
                        or receipt.get("sha256") != file_sha256(final)):
                    raise IntegrityError("Cached burst input integrity mismatch")
                self._verify_payload(final)
                return {**receipt, "path": str(final), "cache_hit": True}
            # Only this import API owns import.part.  An interrupted/invalid
            # attempt is replaceable under the per-key lock; source is untouched.
            temporary.unlink(missing_ok=True)
            if final.exists():
                # Crash after publish but before receipt: recover only if the
                # immutable source still proves the exact final bytes.
                self._verify_payload(final)
                digest_value = file_sha256(final)
                if final.stat().st_size != source.stat().st_size or file_sha256(source) != digest_value:
                    raise IntegrityError("Receipt-less cache asset does not match the supplied source")
                count = final.stat().st_size
            else:
                check_disk(root, source.stat().st_size, self.settings.reserve_free_bytes)
                deadline = time.monotonic() + self.settings.deadline_s
                digest = hashlib.sha256()
                count = 0
                try:
                    with source.open("rb") as inp, temporary.open("xb") as out:
                        while block := inp.read(1024**2):
                            count += len(block)
                            if count > limit or time.monotonic() >= deadline:
                                raise DownloadError("Local cache import exceeded quota/deadline")
                            check_disk(root, len(block), self.settings.reserve_free_bytes)
                            out.write(block)
                            digest.update(block)
                        out.flush()
                        os.fsync(out.fileno())
                    self._verify_payload(temporary)
                    if file_sha256(source) != digest.hexdigest():
                        raise IntegrityError("Source changed during cache import")
                    os.replace(temporary, final)
                    digest_value = digest.hexdigest()
                except Exception:
                    temporary.unlink(missing_ok=True)
                    raise
            receipt = {"status": self.completion_status, "source_url": url, "filename": filename,
                       "bytes": count, "sha256": digest_value, "etag": None,
                       "origin": "EXPLICIT_LOCAL_INPUT_COPY_NOT_LIVE_DOWNLOAD"}
            atomic_json(receipt_path, receipt)
            return {**receipt, "path": str(final), "cache_hit": True}

    def _check_content_type(self, content_type):
        allowed = {"application/octet-stream", "binary/octet-stream"}
        allowed |= {"image/tiff", "image/geotiff"} if self.kind == "tiff" else {"application/xml", "text/xml"}
        if content_type not in allowed:
            raise DownloadError("Expected burst TIFF/XML bytes, not a login page or error")

    def _check_filename(self, filename, returned):
        if self.kind == "tiff":
            super()._check_filename(filename, returned)
        elif returned and (not returned.endswith(".xml") or "/" in returned or "\\" in returned):
            raise IntegrityError("Invalid metadata response filename")

    def _verify_payload(self, path):
        if self.kind == "tiff":
            with path.open("rb") as stream:
                if stream.read(4) not in {b"II*\0", b"MM\0*", b"II+\0", b"MM\0+"}:
                    raise IntegrityError("Burst data are not a TIFF")
        else:
            from defusedxml.ElementTree import parse
            try:
                root = parse(path).getroot()
            except Exception:
                raise IntegrityError("Burst metadata XML is invalid or unsafe") from None
            if root.tag.split("}")[-1] != "burst":
                raise IntegrityError("Expected ASF burst metadata wrapper")

    def fetch_asset(self, scene, kind: str, *, offline: bool = False) -> dict:
        url, filename, root = self._spec(scene, kind)
        if self._deadline == 0:
            self._deadline = time.monotonic() + self.settings.deadline_s
        self._remaining()
        self.kind = kind
        if root.is_symlink() or is_junction(root):
            raise IntegrityError("Linked input cache refused")
        if offline and not root.is_dir():
            raise DownloadError("Offline burst input cache is incomplete")
        root.mkdir(parents=True, exist_ok=True)
        final, part, state, receipt_path = [root / name for name in ("asset." + kind, "asset.part", "partial.json", "receipt.json")]
        if any(path.is_symlink() or is_junction(path) for path in (final, part, state, receipt_path, root / ".lock")):
            raise IntegrityError("Linked input cache files refused")
        original_settings = self.settings
        if kind == "xml":
            self.settings = self.settings.model_copy(update={"max_archive_bytes": min(self.settings.max_archive_bytes, self.settings.max_xml_bytes)})
        try:
            with file_lock(root / ".lock"):
                if final.exists():
                    if not receipt_path.is_file():
                        raise IntegrityError("Cached burst asset lacks completion receipt")
                    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
                    if (receipt.get("source_url") != url or receipt.get("filename") != filename
                            or receipt.get("status") != self.completion_status
                            or receipt.get("bytes") != final.stat().st_size
                            or final.stat().st_size > self.settings.max_archive_bytes
                            or receipt.get("sha256") != file_sha256(final)):
                        raise IntegrityError("Cached burst input integrity mismatch")
                    self._verify_payload(final)
                    self._remaining()
                    return {**receipt, "path": str(final), "cache_hit": True,
                            "response_body_budget": self.response_budget.receipt()}
                if offline:
                    raise DownloadError("Offline burst input cache is incomplete")
                check_disk(root, self.settings.max_archive_bytes, self.settings.reserve_free_bytes)
                self.authenticate()
                try:
                    return self._download(url, filename, final, part, state, receipt_path)
                except httpx.TransportError:
                    raise DownloadError("Burst asset transfer interrupted; verified checkpoints retained") from None
        finally:
            self.settings = original_settings
