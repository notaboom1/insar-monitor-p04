"""Project-linked ASF inputs and explicit, bounded local SAFE unpacking."""
from __future__ import annotations

import hashlib
import math
import os
from functools import lru_cache
from datetime import datetime, timezone
from pathlib import Path
import re
import shutil
import stat
import uuid
import zipfile

from isce2_s1.archive_safe_reader import SafeArchive

from .desktop_jobs import read_json, sha256_file
from .path_safety import is_junction, windows_extended_path
from .safe_validation import safe_member
from .transfer import check_disk

MAX_UNPACKED = 64 * 1024**3
RESERVE = 1024**3
PARENT_RE = re.compile(r"(S1[ABCD])_IW_SLC__1S([SD])([VH])_(\d{8})T\d{6}_\d{8}T\d{6}_\d{6}_[0-9A-F]{6}_[0-9A-F]{4}")
BURST_ID_RE = re.compile(r"(\d{3})_(\d+)_(IW[123])")

# A display grouping heuristic, used only to organize the project inventory.
# It does not establish phase compatibility or replace processing preflight.
TERRITORY_OVERLAP = 0.5


def annotation_footprint(xml):
    """Approximate channel extent from the SAFE annotation geolocation grid."""
    from shapely.geometry import MultiPoint, mapping

    points = xml.findall("geolocationGrid/geolocationGridPointList/geolocationGridPoint")
    if not 4 <= len(points) <= 4096:
        return None
    try:
        coordinates = [(float(p.findtext("longitude")), float(p.findtext("latitude"))) for p in points]
    except (TypeError, ValueError):
        return None
    if any(not math.isfinite(x) or not math.isfinite(y) or abs(x) > 180 or abs(y) > 90
           for x, y in coordinates):
        return None
    hull = MultiPoint(coordinates).convex_hull
    if hull.geom_type != "Polygon" or hull.area <= 0 or hull.bounds[2] - hull.bounds[0] > 180:
        return None
    return mapping(hull)


def archive_footprint(path, size, modified_ns, parent):
    """Keep inventory refresh cheap while invalidating on file replacement."""
    info = Path(path).lstat()
    if (info.st_size, info.st_mtime_ns) != (size, modified_ns):
        raise ValueError("SAFE ZIP changed before inventory")
    return _zip_metadata(path, size, modified_ns, info.st_dev, info.st_ino, info.st_ctime_ns, parent)


@lru_cache(maxsize=128)
def _zip_metadata(path, size, modified_ns, device, inode, changed_ns, parent):
    from isce2_s1.safe import _manifest_metadata, _xml
    from shapely.geometry import mapping, shape
    from shapely.ops import unary_union

    archive = SafeArchive(path)
    if archive.identity != (device, inode, size, modified_ns, changed_ns):
        raise ValueError("SAFE ZIP changed during inventory")
    if parent is not None and archive.root != parent + ".SAFE":
        raise ValueError("Unexpected SAFE ZIP root")
    orbit, direction, _ = _manifest_metadata(_xml(archive.manifest))
    if not archive.annotations or sum(m.entry.size for m in archive.annotations) > 64 * 1024**2:
        raise ValueError("Missing or oversized SAFE annotations")
    footprints, channels = [], {}
    for member in archive.annotations:
        if member.entry.size > 16 * 1024**2:
            raise ValueError("Oversized SAFE annotation")
        xml = _xml(member)
        header = xml.find("adsHeader")
        if header is None or header.findtext("productType") != "SLC" or header.findtext("mode") != "IW":
            raise ValueError("Invalid SAFE annotation")
        platform = platform_id(header.findtext("missionId"))
        if parent and platform != parent_info(parent)["platform"]:
            raise ValueError("SAFE annotation differs from product identity")
        footprint = annotation_footprint(xml)
        if footprint:
            footprints.append(shape(footprint))
        images = [m for m in archive.measurements if m.stem == member.stem]
        count = len(xml.findall("swathTiming/burstList/burst"))
        if not images or not count:
            continue  # A footprint alone is not a processable channel.
        iw = header.findtext("swath")
        pol = header.findtext("polarisation")
        if (len(images) != 1 or iw not in ("IW1", "IW2", "IW3") or pol not in ("VV", "VH", "HH", "HV")
                or (parent and pol not in parent_info(parent)["polarizations"]) or (iw, pol) in channels):
            raise ValueError("Invalid or ambiguous SAFE channel")
        instant = datetime.fromisoformat((header.findtext("startTime") or "").removeprefix("UTC=").replace("Z", "+00:00"))
        date = (instant.astimezone(timezone.utc) if instant.tzinfo else instant).strftime("%Y%m%d")
        image = images[0].entry
        channels[iw, pol] = dict(date=date, swath=iw, polarization=pol, platform=platform,
            footprint=footprint, bursts=count, cache_bytes=image.size if image.method else 0)
    archive.check()
    return {"direction": direction, "orbit": orbit, "channels": list(channels.values()),
            "footprint": mapping(unary_union(footprints)) if footprints else None}


def _zip_channels(path, metadata, job_id=None, display_name=None):
    for c in metadata["channels"]:
        key = hashlib.sha256(f"{path}|{c['swath']}|{c['polarization']}".encode()).hexdigest()
        identity = "BURST" if c["bursts"] == 1 else "SAFE"
        item = {"job_id": job_id or "local-" + key, "date": c["date"], "name": display_name or path.name,
                "path": str(path), "kind": identity, "_footprint": c["footprint"],
                "zip_cache_bytes": c["cache_bytes"]}
        yield (item, metadata["direction"], metadata["orbit"], c["swath"], c["polarization"],
               identity, c["platform"], "local-" + key if identity == "BURST" else None)


def inventory_territories(groups):
    """Split parameter groups by overlapping footprint, keeping unknowns separate."""
    from shapely.geometry import shape
    from shapely.ops import unary_union

    def digest(value):
        return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]

    def geometry(value):
        try:
            g = shape(value) if value else None
            if (g is None or g.geom_type not in {"Polygon", "MultiPolygon"} or g.is_empty
                    or not g.is_valid or g.area <= 0 or g.bounds[2] - g.bounds[0] > 180
                    or any(not math.isfinite(x) for x in g.bounds)):
                return None
            return g
        except (TypeError, ValueError, KeyError):
            return None

    # Combine the channel footprints of each SAFE before comparing products.
    products = {}
    for group in groups:
        for item in group["items"]:
            key = (group["identity"], item["path"])
            hint = "|".join(str(group.get(k) or "") for k in ("platform", "direction", "orbit", "burst_id")) if group.get("burst_id") else item["path"]
            entry = products.setdefault(key, {"date": item["date"], "shapes": [], "hint": hint})
            footprint = geometry(item.pop("_footprint", None))
            if footprint is not None:
                entry["shapes"].append(footprint)
    assignments, clusters = {}, {}
    for key, product in sorted(products.items(), key=lambda pair: (pair[1]["date"], pair[0])):
        identity, path = key
        footprint = unary_union(product["shapes"]) if product["shapes"] else None
        candidates = []
        if footprint is not None:
            for cluster in clusters.setdefault(identity, []):
                overlap = cluster["core"].intersection(footprint)
                denominator = min(cluster["anchor_area"], footprint.area)
                score = overlap.area / denominator if denominator else 0
                if score >= TERRITORY_OVERLAP:
                    candidates.append((score, cluster, overlap))
        if candidates:
            _, cluster, overlap = max(candidates, key=lambda c: c[0])
            cluster["core"] = overlap
        elif footprint is not None:
            cluster = {"id": digest(identity + "|" + path), "core": footprint,
                       "anchor_area": footprint.area}
            clusters[identity].append(cluster)
        else:
            cluster = {"id": "unknown-" + digest(identity + "|" + product["hint"]), "core": None}
        assignments[key] = cluster

    result, territories = [], {}
    for group in groups:
        parts = {}
        for item in group["items"]:
            cluster = assignments[(group["identity"], item["path"])]
            parts.setdefault(cluster["id"], (cluster, []))[1].append(item)
        for tid, (cluster, items) in parts.items():
            core = cluster["core"]
            centre = [round(core.representative_point().y, 3), round(core.representative_point().x, 3)] if core is not None else None
            key = group["key"] + "|" + tid
            result.append({**group, "key": key, "territory_id": tid, "items": items,
                           "date_count": len({i["date"] for i in items})})
            territory = territories.setdefault(tid, {"id": tid, "identity": group["identity"],
                "center": centre, "group_keys": [], "_paths": set()})
            territory["group_keys"].append(key)
            territory["_paths"].update(i["path"] for i in items)
    for territory in territories.values():
        territory["file_count"] = len(territory.pop("_paths"))
    return result, list(territories.values())


def platform_id(value):
    match = re.fullmatch(r"(?:Sentinel-|S)(1[ABCD])", str(value or ""), re.IGNORECASE)
    if not match:
        raise ValueError("Missing or unsupported Sentinel-1 platform")
    return "S" + match[1].upper()


def parent_info(parent):
    m = PARENT_RE.fullmatch(parent or "")
    if not m:
        raise ValueError("Invalid Sentinel-1 SAFE identifier")
    pols = [m[3] * 2] if m[2] == "S" else (["VV", "VH"] if m[3] == "V" else ["HH", "HV"])
    return {"platform": m[1], "date": m[4], "polarizations": pols}


def owned_path(root, value, suffix=None):
    """Resolve an artifact only inside its owning job output, rejecting links."""
    def comparable(path):
        value = str(path)
        return Path(value[4:]) if re.match(r"^\\\\\?\\[A-Za-z]:", value) else path
    root = Path(root).resolve(strict=True)
    path = Path(value).resolve(strict=True)
    if not comparable(path).is_relative_to(comparable(root)) or comparable(path) == comparable(root):
        raise ValueError("Artifact is outside its job output")
    current = Path(value)
    while current != current.parent and comparable(current.resolve()) != comparable(root):
        if current.is_symlink() or is_junction(current):
            raise ValueError("Linked artifacts are unsupported")
        current = current.parent
    if suffix and path.suffix.upper() != suffix:
        raise ValueError("Unexpected artifact type")
    return path


def report_for(queue, record, key, filename):
    from .asf_storage import job_output
    descriptor = (record.get("result") or {}).get(key) or {}
    if descriptor.get("filename") != filename or not re.fullmatch(r"[0-9a-f]{64}", descriptor.get("report_sha256") or ""):
        raise ValueError("Invalid completed input receipt")
    output = job_output(queue._directory(record["id"]), record)
    path = owned_path(output, output / filename)
    if sha256_file(path) != descriptor["report_sha256"]:
        raise ValueError("Input receipt changed")
    return read_json(path, limit=32 * 1024**2), output


def archive_source(queue, record):
    report, output = report_for(queue, record, "asf_safe_report", "asf-safe-report.json")
    parent = report.get("parent_slc_id")
    parent_info(parent)
    if report.get("status") != "SAFE_ZIP_STRUCTURE_CHECKED":
        raise ValueError("SAFE archive was not completed")
    archive = owned_path(output, output / "safe-download" / (parent + ".zip"), ".ZIP")
    if not archive.is_file() or archive.stat().st_size != report.get("bytes"):
        raise ValueError("SAFE archive is missing or has changed size")
    digest = report.get("sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("Invalid SAFE archive checksum")
    return archive, parent, digest


def managed_safe_cache_inputs(root):
    """Read completed ASF cache entries without unpacking or hashing multi-GB SLCs.

    The receipt binds the original product name to the cache key. ZIP structure
    and channel metadata are checked separately. The processing admission path
    performs its own input integrity checks.
    """
    root = Path(root).resolve(strict=True)
    found, issues = [], []
    folder = root
    try:
        for part in ("SAR", "ASF", "cache", "asf-safe-cache"):
            folder = folder / part
            if folder.is_symlink() or is_junction(folder):
                raise ValueError("Linked SAFE cache directories are unsupported")
            if not folder.exists():
                return found, issues
            if not folder.is_dir():
                raise ValueError("Invalid SAFE cache directory")
        from itertools import islice
        entries = list(islice(folder.iterdir(), 513))
        if len(entries) > 512:
            raise ValueError("SAFE cache scan limit reached")
        for entry in sorted(entries):
            if not re.fullmatch(r"[0-9a-f]{64}", entry.name):
                continue
            try:
                if entry.is_symlink() or is_junction(entry) or not entry.is_dir():
                    raise ValueError("Linked or invalid SAFE cache entry")
                archive, receipt_path = entry / "asset.zip", entry / "receipt.json"
                if not archive.exists():
                    continue  # A download may still be in progress.
                if any(p.is_symlink() or is_junction(p) or not p.is_file()
                       for p in (archive, receipt_path)):
                    raise ValueError("SAFE cache archive or receipt is missing or linked")
                receipt = read_json(receipt_path, limit=64 * 1024)
                if not isinstance(receipt, dict):
                    raise ValueError("Invalid SAFE cache receipt")
                filename, url = receipt.get("filename"), receipt.get("source_url")
                if (not isinstance(filename, str) or not filename.endswith(".zip")
                        or not isinstance(url, str) or len(url) > 8192):
                    raise ValueError("Invalid SAFE cache identity")
                parent = filename[:-4]
                parent_info(parent)
                key = hashlib.sha256((url + "\0" + filename).encode()).hexdigest()
                info = archive.stat()
                if (key != entry.name or receipt.get("status") != "ARCHIVE_COMPLETE_UNVALIDATED"
                        or type(receipt.get("bytes")) is not int or receipt["bytes"] != info.st_size
                        or not isinstance(receipt.get("sha256"), str)
                        or not re.fullmatch(r"[0-9a-f]{64}", receipt["sha256"])):
                    raise ValueError("SAFE cache receipt does not match archive")
                metadata = archive_footprint(str(archive), info.st_size, info.st_mtime_ns, parent)
                found.extend(_zip_channels(archive, metadata, display_name=filename))
            except (ValueError, OSError, RuntimeError) as exc:
                issues.append({"name": entry.name, "message": str(exc)})
    except (ValueError, OSError, RuntimeError) as exc:
        issues.append({"name": folder.name, "message": str(exc)})
    return found, issues


def folder_inputs(directory):
    """Discover SAFE ZIPs and directories beneath the selected project only."""
    from .safe_validation import _xml
    from isce2_s1.safe import _manifest_metadata

    root = Path(directory).resolve(strict=True)
    found, issues, pending, visited = [], [], [(root, 0)], 0
    while pending:
        folder, depth = pending.pop()
        try:
            children = list(folder.iterdir())
        except OSError as exc:
            issues.append({"message": str(exc), "name": folder.name})
            continue
        for path in children:
            visited += 1
            if visited > 5000 or len(found) >= 512:
                issues.append({"message": "Project folder scan limit reached"})
                return found, issues
            if path.is_symlink() or is_junction(path):
                continue
            if path.suffix.lower() == ".zip" and path.is_file():
                try:
                    info = path.stat()
                    metadata = archive_footprint(str(path), info.st_size, info.st_mtime_ns, None)
                    found.extend(_zip_channels(path, metadata))
                except (ValueError, OSError, RuntimeError) as exc:
                    issues.append({"message": str(exc), "name": path.name})
                continue
            if not path.is_dir() or path.name == ".sarvex-safe-v1":
                continue
            if path.suffix.upper() != ".SAFE":
                if depth < 3 and path.name not in {".git", ".venv", "node_modules", "__pycache__"}:
                    pending.append((path, depth + 1))
                continue
            try:
                manifest = owned_path(root, path / "manifest.safe")
                orbit, direction, _ = _manifest_metadata(_xml(manifest, 32 * 1024**2))
                annotations = path / "annotation"
                if annotations.is_symlink() or is_junction(annotations) or not annotations.is_dir():
                    raise ValueError("SAFE annotations unavailable")
                files = sorted(annotations.glob("*.xml"))
                if not 1 <= len(files) <= 24:
                    raise ValueError("Invalid SAFE annotation count")
                entries = []
                for annotation in files:
                    annotation = owned_path(path, annotation, ".XML")
                    xml = _xml(annotation, 16 * 1024**2)
                    header = xml.find("adsHeader")
                    if header is None or header.findtext("productType") != "SLC" or header.findtext("mode") != "IW":
                        raise ValueError("Only Sentinel-1 IW SLC is supported")
                    swath = (header.findtext("swath") or "").upper()
                    pol = (header.findtext("polarisation") or "").upper()
                    platform = platform_id(header.findtext("missionId"))
                    if swath not in {"IW1", "IW2", "IW3"} or pol not in {"VV", "VH", "HH", "HV"}:
                        raise ValueError("Unsupported SAFE channel")
                    instant = datetime.fromisoformat((header.findtext("startTime") or "").removeprefix("UTC=").replace("Z", "+00:00"))
                    instant = instant.replace(tzinfo=timezone.utc) if instant.tzinfo is None else instant.astimezone(timezone.utc)
                    burst_list = xml.find("swathTiming/burstList")
                    count = len(burst_list.findall("burst")) if burst_list is not None else 0
                    measurement = path / "measurement"
                    if (not count or measurement.is_symlink() or is_junction(measurement)
                            or not any(p.suffix.lower() in {".tif", ".tiff"} and not p.is_symlink() and not is_junction(p)
                                       for p in measurement.glob(annotation.stem + ".*"))):
                        raise ValueError("SAFE measurement or bursts unavailable")
                    identity = "BURST" if count == 1 else "SAFE"
                    key = hashlib.sha256((str(path).casefold() + "|" + swath + "|" + pol).encode()).hexdigest()
                    item = {"job_id": "local-" + key, "date": instant.strftime("%Y%m%d"), "name": path.name,
                            "path": str(path), "kind": identity, "_footprint": annotation_footprint(xml)}
                    # A local single-burst SAFE has no verified ASF fullBurstID.
                    # Keep it separate until its spatial identity is established.
                    burst_key = "local-" + key if identity == "BURST" else None
                    entries.append((item, direction, orbit, swath, pol, identity, platform, burst_key))
                found.extend(entries)
            except (ValueError, RuntimeError, OSError) as exc:
                issues.append({"message": str(exc), "name": path.name})
    cached, cache_issues = managed_safe_cache_inputs(root)
    found.extend(cached)
    issues.extend(cache_issues)
    return found, issues


def project_inputs(queue, records, project_directory=None):
    groups, archives, issues, archive_groups = {}, [], [], []
    unpacked_sources = set()
    for record in records:
        if record.get("kind") == "asf_unpack" and record.get("state") == "COMPLETED":
            try:
                unpacked_sources.add(queue.request(record["id"])["source_job_id"])
            except (ValueError, KeyError, OSError):
                pass
    def add(item, direction, orbit, swath, pol, identity, platform, burst_key=None):
        platform = platform_id(platform)
        if direction not in {"ASCENDING", "DESCENDING"} or not 1 <= int(orbit) <= 175:
            raise ValueError("Invalid direction or relative orbit")
        key = "|".join(map(str, (identity, platform, direction, orbit, swath, pol, burst_key or "")))
        group = groups.setdefault(key, {"key": key, "direction": direction, "orbit": orbit,
            "swath": swath, "polarization": pol, "identity": identity, "platform": platform,
            "burst_id": burst_key if burst_key and not burst_key.startswith("local-") else None,
            "unverified_burst": bool(burst_key and burst_key.startswith("local-")), "items": []})
        def normalized(path):
            value = os.path.normcase(os.path.normpath(path))
            return value[4:] if re.match(r"^\\\\\?\\[A-Za-z]:", value) else value
        if not any(normalized(existing["path"]) == normalized(item["path"]) for existing in group["items"]):
            group["items"].append(item)
    for record in records:
        if record.get("state") != "COMPLETED" or record.get("kind") not in {"asf_burst", "asf_safe", "asf_unpack"}:
            continue
        try:
            kind = record["kind"]
            if kind == "asf_burst":
                from .ingestion import select_burst
                req = queue.request(record["id"])
                scene, _ = select_burst(req["plan"], req["stack_index"], req["epoch_index"], req["burst_index"])
                report, output = report_for(queue, record, "asf_burst_report", "asf-burst-report.json")
                if report.get("granule_id") != scene.granule_id or report.get("status") != "DOWNLOADED_AND_STRUCTURALLY_VALIDATED":
                    raise ValueError("Burst receipt does not match its request")
                path = owned_path(output / "burst-download", report["validation"]["safe_path"], ".SAFE")
                from datetime import timezone
                item = {"job_id": record["id"], "date": scene.acquired_at.astimezone(timezone.utc).strftime("%Y%m%d"),
                        "name": scene.granule_id, "path": str(path), "kind": "BURST", "burst_id": scene.full_burst_id,
                        "_footprint": getattr(scene, "footprint", None)}
                match = BURST_ID_RE.fullmatch(scene.full_burst_id or "")
                if not match or not 1 <= int(match[1]) <= 175 or match[3] != scene.subswath:
                    raise ValueError("Invalid ASF burst identity")
                add(item, scene.direction, scene.relative_orbit, scene.subswath, scene.polarization,
                    "BURST", scene.platform, scene.full_burst_id)
            elif kind == "asf_safe":
                archive, parent, _ = archive_source(queue, record)
                if record["id"] not in unpacked_sources:
                    info = parent_info(parent)
                    stat_info = archive.stat()
                    entry = {"job_id": record["id"], "name": parent, "bytes": stat_info.st_size, **info}
                    archives.append(entry)
                    metadata = archive_footprint(str(archive), stat_info.st_size, stat_info.st_mtime_ns, parent)
                    entry.update(direction=metadata["direction"], orbit=metadata["orbit"])
                    for channel in _zip_channels(archive, metadata, record["id"]):
                        add(*channel)
                    archive_groups.append({"key": "archive|" + record["id"], "identity": "SAFE",
                        "archive": True, "direction": metadata["direction"], "orbit": metadata["orbit"],
                        "platform": info["platform"], "items": [{"job_id": record["id"], "date": info["date"],
                        "name": parent, "path": str(archive), "_footprint": metadata["footprint"]}]})
            else:
                report, output = report_for(queue, record, "asf_unpack_report", "asf-unpack-report.json")
                parent = report["parent_slc_id"]
                info = parent_info(parent)
                path = owned_path(output, output / "unpacked" / (parent + ".SAFE"), ".SAFE")
                manifest = owned_path(path, path / "manifest.safe")
                if sha256_file(manifest) != report.get("manifest_sha256"):
                    raise ValueError("Unpacked SAFE manifest changed")
                channels, channel_issues = folder_inputs(path.parent)
                issues.extend(channel_issues)
                for item, direction, orbit, swath, pol, identity, platform, _ in channels:
                    if Path(item["path"]).resolve() != path.resolve():
                        continue
                    if platform != info["platform"] or pol not in info["polarizations"]:
                        raise ValueError("SAFE annotation differs from its product identity")
                    add({**item, "job_id": record["id"], "date": info["date"], "name": parent, "kind": "SAFE"},
                        direction, orbit, swath, pol, "SAFE", platform)
        except (ValueError, KeyError, OSError, RuntimeError) as exc:
            issues.append({"job_id": record["id"], "message": str(exc)})
    if project_directory is not None:
        try:
            local, local_issues = folder_inputs(project_directory)
            issues.extend(local_issues)
            for entry in local:
                add(*entry)
        except (ValueError, OSError, RuntimeError) as exc:
            issues.append({"message": str(exc)})
    grouped, territories = inventory_territories([*groups.values(), *archive_groups])
    archive_by_id = {a["job_id"]: a for a in archives}
    for group in grouped:
        if group.get("archive"):
            for item in group["items"]:
                archive_by_id[item["job_id"]]["territory_id"] = group["territory_id"]
    grouped = [group for group in grouped if not group.get("archive")]
    for group in grouped:
        group["items"].sort(key=lambda x: (x["date"], x["name"]))
    return {"groups": sorted(grouped, key=lambda g: (-g["date_count"], g["key"])),
            "territories": sorted(territories, key=lambda t: (t["identity"], t["center"] or [999, 999], t["id"])),
            "archives": archives, "issues": issues}


def inspect_archive(archive, parent):
    parent_info(parent)
    SafeArchive(archive)  # Also check local headers before explicit legacy extraction.
    with zipfile.ZipFile(archive) as z:
        entries = z.infolist()
        if not entries or len(entries) > 10000:
            raise ValueError("Invalid SAFE ZIP member count")
        seen, paths, size = set(), [], 0
        for entry in entries:
            rel = safe_member(entry.filename)
            mode = (entry.external_attr >> 16) & 0xffff
            if (rel.parts[0] != parent + ".SAFE" or str(rel).casefold() in seen
                    or stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)
                    or entry.flag_bits & 1 or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    or entry.file_size < 0):
                raise ValueError("Unsafe or unsupported SAFE ZIP member")
            seen.add(str(rel).casefold())
            if str(rel).lower().endswith((".xml", ".safe")) and entry.file_size > 32 * 1024**2:
                raise ValueError("Oversized SAFE XML")
            size += entry.file_size
            paths.append(rel)
        if size > MAX_UNPACKED or (parent + ".SAFE/manifest.safe").casefold() not in seen:
            raise ValueError("SAFE ZIP exceeds the unpacking limit or has no manifest")
    return size, paths


def unpack_archive(archive, parent, expected_sha, output, cancelled, progress):
    size, paths = inspect_archive(archive, parent)
    check_disk(output, size, RESERVE)
    digest = hashlib.sha256()
    with archive.open("rb") as stream:
        while block := stream.read(4 * 1024**2):
            if cancelled():
                raise InterruptedError("SAFE preparation cancelled")
            digest.update(block)
    if digest.hexdigest() != expected_sha:
        raise ValueError("SAFE archive checksum changed")
    output = windows_extended_path(output)
    target = output / "unpacked"
    if target.exists() or target.is_symlink():
        raise ValueError("SAFE output already exists")
    stage = output / ("u-" + uuid.uuid4().hex)
    stage.mkdir()
    try:
        written = 0
        with zipfile.ZipFile(archive) as z:
            entries = z.infolist()
            for entry, rel in zip(entries, paths):
                dest = stage / str(rel)
                if entry.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(entry) as src, dest.open("xb") as dst:
                    count = 0
                    while block := src.read(4 * 1024**2):
                        if cancelled():
                            raise InterruptedError("SAFE preparation cancelled")
                        written += len(block); count += len(block)
                        if written > size or count > entry.file_size:
                            raise ValueError("SAFE ZIP exceeded declared size")
                        dst.write(block)
                        progress({"stage": "ASF_SAFE_UNPACK", "workflow_step": "transfer",
                                  "fraction": written / max(size, 1)})
                if count != entry.file_size:
                    raise ValueError("Truncated SAFE ZIP member")
        manifest = stage / (parent + ".SAFE") / "manifest.safe"
        manifest_sha = sha256_file(manifest)
        if sha256_file(archive) != expected_sha:
            raise ValueError("SAFE archive changed during unpacking")
        stage.rename(target)
        return {"parent_slc_id": parent, "archive_sha256": expected_sha, "manifest_sha256": manifest_sha,
                "unpacked_bytes": written, "status": "SAFE_UNPACKED_NOT_SCIENTIFICALLY_VALIDATED"}
    finally:
        if stage.exists():
            shutil.rmtree(stage)
