"""Bounded ASF catalogue resolution and original SAFE ZIP acquisition."""
from __future__ import annotations

import os
import hashlib
import json
import re
import threading
import time
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from pydantic import Field

from .catalogue import normalise_product
from .download_config import DownloadSettings
from .http_source import AsfHttpSource, CatalogueProtocolError
from .ingestion import validate_burst_identity
from .parent_slc import BURST_ID, PARENT, catalogued_slc_archive
from .planning import canonical_hash
from .transfer import BurstDownloader, DownloadError, IntegrityError, check_disk, file_sha256

MAX_CART = 200


def safe_url(parent):
    if not isinstance(parent, str) or not re.fullmatch(PARENT, parent):
        raise ValueError("Некоректний ідентифікатор SAFE.")
    return f"https://datapool.asf.alaska.edu/SLC/S{parent[2]}/{parent}.zip"


def _canonical_burst_source(scene):
    # ASF sometimes returns its API Gateway alias for the documented extractor.
    # Accept only this exact alias and an exact, independently validated path.
    parsed = urlsplit(scene.url or "")
    if parsed.netloc == "zc42k0jwg3.execute-api.us-west-2.amazonaws.com":
        expected = f"/{scene.parent_slc_id}/{scene.subswath}/{scene.polarization}/{scene.burst_index}.tiff"
        if parsed.scheme != "https" or parsed.query or parsed.fragment or parsed.path != expected:
            raise CatalogueProtocolError("Адреса burst ASF не відповідає його метаданим.")
        scene = scene.model_copy(update={"url": "https://sentinel1-burst.asf.alaska.edu" + expected})
    return scene


def _resolve(ids, kind, source):
    pattern = BURST_ID if kind == "BURST" else re.compile(PARENT)
    if (not isinstance(ids, list) or not 1 <= len(ids) <= MAX_CART
            or any(not isinstance(i, str) or not pattern.fullmatch(i) for i in ids) or len(set(ids)) != len(ids)):
        raise ValueError("Оберіть від 1 до 200 унікальних записів ASF.")
    found = {}
    deadline = time.monotonic() + 180
    for start in range(0, len(ids), 20):
        batch = ids[start:start + 20]
        rows = source.lookup({"granule_list": ",".join(batch)}, deadline=deadline)
        for row in rows:
            p = row["properties"]
            # Exact SLC granule searches also return its separate metadata file.
            if kind == "SAFE" and p.get("processingLevel") == "METADATA_SLC" and p.get("sceneName") in batch:
                continue
            ident = p.get("sceneName") or p.get("fileID")
            if ident not in batch or ident in found or p.get("processingLevel") != ("BURST" if kind == "BURST" else "SLC"):
                raise CatalogueProtocolError("ASF повернув неочікувані або дубльовані метадані.")
            channels = str(p.get("polarization", "")).upper().replace("/", "+").split("+")
            pol = channels[0] if kind != "BURST" else ident.split("_")[-2]
            scene = normalise_product(SimpleNamespace(properties=p, geometry=row.get("geometry")), pol)
            if scene.granule_id != ident:
                raise CatalogueProtocolError("Ідентифікатор ASF не збігається.")
            found[ident] = _canonical_burst_source(scene) if kind == "BURST" else scene
    if set(found) != set(ids):
        raise CatalogueProtocolError("Не всі вибрані записи знайдено в ASF. Повторіть пошук.")
    return [found[i] for i in ids]


def resolve_cart(entries, *, source=None):
    """Resolve only catalogue IDs. No client-provided download URLs are accepted."""
    if (not isinstance(entries, list) or not 1 <= len(entries) <= MAX_CART
            or any(not isinstance(e, dict) or set(e) != {"kind", "id"} or not isinstance(e["id"], str)
                   or e["kind"] not in ("BURST", "SAFE", "PARENT_SAFE") for e in entries)
            or len({(e["kind"], e["id"]) for e in entries}) != len(entries)):
        raise ValueError("Некоректний кошик ASF.")
    owned = source is None
    if owned:
        from .config import load_settings
        source = AsfHttpSource(load_settings())
    result, seen = [], set()
    try:
        bursts = [e["id"] for e in entries if e["kind"] == "BURST"]
        selected_bursts = [e["id"] for e in entries if e["kind"] == "PARENT_SAFE"]
        burst_ids = list(dict.fromkeys(bursts + selected_bursts))
        scenes = {s.granule_id: s for s in _resolve(burst_ids, "BURST", source)} if burst_ids else {}
        for scene in scenes.values():
            validate_burst_identity(scene)
        def details(scene):
            return {"direction": scene.direction, "platform": scene.platform,
                    "relative_orbit": scene.relative_orbit, "subswath": scene.subswath,
                    "polarization": scene.polarization, "full_burst_id": scene.full_burst_id}
        for scene in (scenes[i] for i in bursts):
            _, url = validate_burst_identity(scene)
            plan = {"schema_version": "0.2", "kind": "single_burst_selection", "provider": "ASF",
                    "burst_products": [scene.model_dump(mode="json")]}
            plan["manifest_hash"] = canonical_hash(plan)
            result.append({"kind": "BURST", "id": scene.granule_id, "date": scene.acquired_at.isoformat(),
                           "bytes": scene.size_bytes, "plan": plan, **details(scene),
                           "sources": [{"kind": "BURST", "id": scene.granule_id}]})
        parents = [e["id"] for e in entries if e["kind"] == "SAFE"]
        parents.extend(scenes[i].parent_slc_id for i in selected_bursts)
        parents = list(dict.fromkeys(parents))
        for scene in _resolve(parents, "SAFE", source) if parents else []:
            archive = catalogued_slc_archive(scene)
            if not archive or archive["url"] != safe_url(scene.granule_id):
                raise CatalogueProtocolError("ASF не підтвердив оригінальний SAFE.")
            key = ("SAFE", scene.granule_id)
            if key not in seen:
                seen.add(key)
                result.append({"kind": "SAFE", "id": scene.granule_id, "date": scene.acquired_at.isoformat(),
                               "bytes": scene.size_bytes, "url": archive["url"], **details(scene),
                               "sources": ([{"kind": "SAFE", "id": scene.granule_id}]
                                   if scene.granule_id in [e["id"] for e in entries if e["kind"] == "SAFE"] else [])
                                   + [{"kind": "PARENT_SAFE", "id": i} for i in selected_bursts
                                      if scenes[i].parent_slc_id == scene.granule_id]})
        return result
    finally:
        if owned and source.client is not None:
            source.client.close()


class CartStore:
    """Short-lived server-owned preparations, consumed once on confirmation."""
    def __init__(self):
        self._lock = threading.Lock()
        self._items = {}

    def put(self, items):
        with self._lock:
            now = time.monotonic()
            self._items = {k: v for k, v in self._items.items() if v[0] > now}
            if len(self._items) >= 8:
                raise ValueError("Забагато незавершених перевірок кошика. Повторіть пізніше.")
            token = uuid.uuid4().hex
            self._items[token] = (now + 600, items)
            return token

    def discard(self, token):
        with self._lock:
            self._items.pop(token, None)

    def take(self, token):
        with self._lock:
            entry = self._items.pop(token, None)
            if not entry or entry[0] <= time.monotonic():
                raise ValueError("Перевірка кошика застаріла. Перевірте його повторно.")
            return entry[1]


class SafeArchiveSettings(DownloadSettings):
    max_archive_bytes: int = Field(default=32 * 1024**3, ge=1024, le=64 * 1024**3)
    max_transfer_bytes: int = Field(default=40 * 1024**3, ge=1024, le=80 * 1024**3)
    max_zip_members: int = Field(default=10000, ge=1, le=10000)
    deadline_s: float = Field(default=7200, gt=0, le=7200)


def safe_archive_bound(size):
    """Allow modest catalogue-size variation within the absolute SAFE limit."""
    cap = SafeArchiveSettings.model_fields["max_archive_bytes"].default
    if size is None:
        return cap
    if type(size) is not int or not 0 < size <= cap:
        raise ValueError("Некоректний розмір SAFE.")
    return min(cap, max(1024, size + max(64 * 1024**2, size // 20)))


def cached_safe_bytes(settings, parent):
    """Estimate reuse only for a completed cache entry; fetch rechecks its SHA-256."""
    url, filename = safe_url(parent), parent + ".zip"
    key = hashlib.sha256((url + "\0" + filename).encode()).hexdigest()
    root = settings.cache_dir.resolve() / key
    archive, receipt = root / "asset.zip", root / "receipt.json"
    try:
        if root.is_symlink() or archive.is_symlink() or receipt.is_symlink():
            return None
        if receipt.stat().st_size > 1024**2:
            return None
        data = json.loads(receipt.read_text(encoding="utf-8"))
        size = archive.stat().st_size
        if (archive.is_file() and data.get("source_url") == url
                and data.get("filename") == filename
                and data.get("status") == "ARCHIVE_COMPLETE_UNVALIDATED"
                and data.get("bytes") == size and 0 < size <= settings.max_archive_bytes
                and re.fullmatch(r"[0-9a-f]{64}", str(data.get("sha256", "")))):
            return size
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return None


def safe_additional_bytes(settings, parent, size, output):
    """Account for same-volume cache reuse; otherwise reserve a full archive."""
    cached = cached_safe_bytes(settings, parent)
    if cached is None:
        return safe_archive_bound(size)
    destination = Path(output).resolve()
    while not destination.exists():
        destination = destination.parent
    try:
        return 0 if os.stat(destination).st_dev == os.stat(settings.cache_dir).st_dev else cached
    except OSError:
        return cached


class SafeArchiveDownloader(BurstDownloader):
    def fetch(self, url, filename):
        parent = filename.removesuffix(".zip")
        if filename != parent + ".zip" or url != safe_url(parent):
            raise DownloadError("Некоректна адреса оригінального SAFE.")
        self.expected_parent = parent
        return self._fetch_validated(url, filename)

    def _check_filename(self, filename, returned):
        if returned and returned != filename:
            raise IntegrityError("Назва архіву ASF не збігається з SAFE.")

    def _verify_payload(self, path):
        super()._verify_payload(path)
        try:
            with zipfile.ZipFile(path) as archive:
                members = archive.infolist()
                root = self.expected_parent + ".SAFE/"
                names = [m.filename for m in members]
                if (len(members) > self.settings.max_zip_members or len(names) != len(set(names))
                        or any(not n.startswith(root) or "\\" in n or ".." in n.split("/") for n in names)
                        or root + "manifest.safe" not in names
                        or not any("/measurement/" in n and n.lower().endswith(".tiff") for n in names)
                        or not any("/annotation/" in n and n.lower().endswith(".xml") for n in names)):
                    raise IntegrityError("Структура ZIP не відповідає вибраному SAFE.")
        except zipfile.BadZipFile as exc:
            raise IntegrityError("Пошкоджений ZIP SAFE.") from exc


def download_safe(parent, output: Path, settings: SafeArchiveSettings, cancelled=lambda: False, progress=None):
    url = safe_url(parent)
    downloader = SafeArchiveDownloader(settings, progress=progress, cancelled=cancelled)
    try:
        receipt = downloader.fetch(url, parent + ".zip")
    finally:
        downloader.close()
    if cancelled():
        raise InterruptedError("Завантаження SAFE скасовано.")
    source = Path(receipt["path"])
    output.mkdir(parents=True, exist_ok=True)
    target = output / (parent + ".zip")
    if target.exists():
        if file_sha256(target) != receipt["sha256"]:
            raise IntegrityError("Наявний SAFE ZIP має іншу контрольну суму.")
    else:
        try:
            os.link(source, target)
        except OSError:
            check_disk(output, source.stat().st_size, settings.reserve_free_bytes)
            temporary = target.with_suffix(".zip.part")
            created = False
            try:
                with source.open("rb") as src, temporary.open("xb") as dest:
                    created = True
                    while block := src.read(1024**2):
                        if cancelled():
                            raise InterruptedError("Завантаження SAFE скасовано.")
                        dest.write(block)
                if file_sha256(temporary) != receipt["sha256"]:
                    raise IntegrityError("Контрольна сума копії SAFE не збігається.")
                os.replace(temporary, target)
            finally:
                if created:
                    temporary.unlink(missing_ok=True)
    return {**receipt, "path": str(target), "parent_slc_id": parent,
            "status": "SAFE_ZIP_STRUCTURE_CHECKED", "scientific_readiness": "NOT_VALIDATED"}
