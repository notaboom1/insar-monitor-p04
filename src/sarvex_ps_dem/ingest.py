"""Validate a one-pass stream, hash its content and stage accepted heights on disk."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections import Counter
from collections.abc import Iterable, Sized
from dataclasses import replace
from numbers import Integral, Real

from .grid import Grid, Monitor, indices
from .models import DemConfig, DemInputError, InsufficientSupportError, PSPoint
from .reference import Reference


def _number(v: object) -> float | None:
    if isinstance(v, bool) or not isinstance(v, Real):
        return None
    try:
        n = float(v)
    except OverflowError:
        return None
    return n if math.isfinite(n) else None


def _quality_issue(
    z: float | None,
    coh: float | None,
    error: float | None,
    supplied_error: bool,
    ground: bool | None,
    cfg: DemConfig,
) -> str | None:
    if z is None:
        return "missing_or_invalid_absolute_height"
    if coh is None or not 0 <= coh <= 1:
        return "invalid_coherence"
    if coh < cfg.min_coherence:
        return "low_coherence"
    if (error is None and supplied_error) or (error is not None and error < 0):
        return "invalid_height_error"
    if cfg.max_height_error_m is not None:
        if error is None:
            return "missing_height_error"
        if error > cfg.max_height_error_m:
            return "high_height_error"
    if cfg.mode == "dtm" and ground is not True:
        return "ground_not_confirmed"
    return None


def ingest(
    db: sqlite3.Connection,
    points: Iterable[PSPoint],
    ref: Reference,
    cfg: DemConfig,
    monitor: Monitor,
) -> tuple[Grid, dict]:
    grid = Grid.requested(cfg)
    db.executescript("""
        CREATE TABLE ids (id TEXT PRIMARY KEY) WITHOUT ROWID;
        CREATE TABLE raw (iy INTEGER, ix INTEGER, seq INTEGER, z REAL,
                          PRIMARY KEY (iy DESC, ix, seq)) WITHOUT ROWID;
    """)
    total = len(points) if isinstance(points, Sized) else None
    monitor.emit("input", 0, total)
    digest = hashlib.sha256()
    rejected: Counter[str] = Counter()
    valid_deltas = invalid_deltas = count = kept = 0
    extent: tuple[int, int, int, int] | None = None
    geographic = ref.source_crs.is_geographic
    for count, p in enumerate(points, 1):
        if count % 256 == 0:
            monitor.emit("input", count, total)
        if not isinstance(p, PSPoint):
            raise DemInputError(f"Row {count}: expected a PSPoint.")
        if isinstance(p.id, bool) or not isinstance(p.id, (str, Integral)):
            raise DemInputError(f"Row {count}: ID must be a string or integer.")
        key = str(p.id).strip()
        if not key or len(key) > 4096 or "\x00" in key:
            raise DemInputError(f"Row {count}: empty, excessively long or invalid ID.")
        try:
            db.execute("INSERT INTO ids VALUES (?)", (key,))
        except sqlite3.IntegrityError as exc:
            raise DemInputError(f"Duplicate PS ID at input row {count}: {key!r}.") from exc
        x, y, z, coh, err, delta = map(
            _number, (p.x, p.y, p.height_m, p.coherence, p.height_error_m, p.residual_height_m)
        )
        invalid_delta = p.residual_height_m is not None and delta is None
        ref.check_point(replace(p, residual_height_m=None) if invalid_delta else p)
        invalid_deltas += int(invalid_delta)
        valid_deltas += int(delta is not None)
        normalized = [
            key,
            x,
            y,
            z,
            coh,
            err,
            delta,
            p.ground_confirmed,
            p.crs,
            p.vertical_reference,
            p.height_error_m is not None,
            p.residual_height_m is not None,
        ]
        digest.update(
            (json.dumps(normalized, separators=(",", ":"), allow_nan=False) + "\n").encode()
        )
        issue = _quality_issue(z, coh, err, p.height_error_m is not None, p.ground_confirmed, cfg)
        if issue is not None:
            rejected[issue] += 1
            continue
        if x is None or y is None or (geographic and not (-180 <= x <= 180 and -90 <= y <= 90)):
            rejected["invalid_coordinates"] += 1
            continue
        if ref.transformer is not None:
            x, y = ref.transformer.transform(x, y, errcheck=False)
            if not (math.isfinite(x) and math.isfinite(y)):
                rejected["failed_projection"] += 1
                continue
        ix, iy = indices(x, y, cfg)
        if grid and not grid.contains(ix, iy):
            rejected["outside_bounds"] += 1
            continue
        if extent is None:
            extent = ix, iy, ix + 1, iy + 1
        else:
            l, b, r, t = extent
            extent = min(l, ix), min(b, iy), max(r, ix + 1), max(t, iy + 1)
        db.execute("INSERT INTO raw VALUES (?,?,?,?)", (iy, ix, count, z))
        kept += 1
    if not kept or extent is None:
        raise InsufficientSupportError(
            f"No eligible PS points out of {count}. Rejections: {dict(rejected)}"
        )
    if grid is None:
        grid = Grid.create(cfg, *extent)
    monitor.emit("input", count, count)
    return grid, {
        "total": count,
        "accepted_before_cell_filter": kept,
        "rejected": dict(rejected),
        "external_residuals_supplied": valid_deltas,
        "invalid_external_residuals_ignored": invalid_deltas,
        "normalized_stream_sha256": digest.hexdigest(),
    }
