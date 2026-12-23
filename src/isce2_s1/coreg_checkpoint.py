"""Verified reuse of a common reference grid, without opening it for writing."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .errors import ProcessingError
from .runtime import check_cancelled


def geometry_config(pair):
    """Only downstream filtering, multilooking, unwrapping and time limits may differ."""
    downstream = {
        "looks",
        "coherence_estimator",
        "coherence_window",
        "minimum_valid_fraction",
        "filter_alpha",
        "filter_block_size",
        "max_unwrap_pixels",
        "unwrap",
        "timeout_seconds",
    }
    return {
        k: v
        for k, v in pair.items()
        if k not in downstream and not k.startswith("unwrap_")
    }


def import_preparation(directory, link, target, record, roi, cancelled):
    root = Path(directory)
    path = root / "manifest.json"
    if root.is_symlink() or path.is_symlink() or path.stat().st_size > 32 * 1024**2:
        raise ProcessingError("COREG_SOURCE_INVALID", "Not a bounded local stack")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != link["manifest_sha256"]:
        raise ProcessingError(
            "COREG_SOURCE_CHANGED", "Approved preparation manifest changed"
        )
    doc = json.loads(data)
    if (
        doc.get("preparation_only") is not True
        or doc.get("status") != "COMPLETED"
        or doc.get("network", {}).get("mode") != "common_reference_only"
        or doc.get("pixel_roi") != roi
        or geometry_config(doc["config"]) != geometry_config(record["config"])
        or any(
            doc.get(k) != record[k]
            for k in (
                "kind",
                "engine_fingerprint",
                "dates",
                "reference_date",
                "acquisition_instants_utc",
                "inputs",
                "dem",
                "atmosphere",
                "terrain_visibility",
            )
        )
    ):
        raise ProcessingError(
            "COREG_SOURCE_MISMATCH",
            "Changed SAFE, orbit, DEM, geometry, region or engine. Repeat preparation.",
        )
    if set(doc["coregistered"]) != set(record["dates"]) - {record["reference_date"]}:
        raise ProcessingError(
            "COREG_SOURCE_MISMATCH", "Incomplete set of registered dates"
        )
    # Copy only recorded measurements and per-pair receipts. A later analysis may
    # rebuild a look grid or an ROI mask without mutating the reviewed preparation.
    for name, expected in doc["artifacts"].items():
        rel = Path(name)
        if rel.is_absolute() or rel.drive or ".." in rel.parts or not rel.parts:
            raise ProcessingError("COREG_SOURCE_INVALID", "Invalid artifact path")
        if (
            rel.parts[0] not in ("reference", "coregistered")
            or rel.name == "roi_mask.npy"
        ):
            continue
        source = root
        for part in rel.parts:
            source /= part
            if source.is_symlink() or getattr(source, "is_junction", lambda: False)():
                raise ProcessingError(
                    "COREG_SOURCE_INVALID", "Linked preparation asset"
                )
        if (
            not source.is_file()
            or not source.resolve().is_relative_to(root.resolve())
            or source.stat().st_size != expected["bytes"]
        ):
            raise ProcessingError("COREG_SOURCE_CHANGED", f"Missing or altered {name}")
        destination = target / rel
        destination.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        with source.open("rb") as reader, destination.open("xb") as writer:
            while block := reader.read(4 * 1024**2):
                check_cancelled(cancelled)
                digest.update(block)
                writer.write(block)
        if digest.hexdigest() != expected["sha256"]:
            raise ProcessingError(
                "COREG_SOURCE_CHANGED", f"Checksum mismatch for {name}"
            )
    return doc
