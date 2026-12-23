"""Build a complete, self-describing run in a new directory."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pyproj
import rasterio
import scipy
from pyproj.exceptions import ProjError

from .grid import Monitor
from .ingest import ingest
from .models import (
    CancelCallback,
    CrsError,
    DemConfig,
    DemInputError,
    DemIOError,
    DemResult,
    PointSource,
    ProgressCallback,
    PSPoint,
    ResourceLimitError,
)
from .rasters import LAYERS, export
from .reference import Reference
from .sampling import aggregate, load_samples
from .surface import Surface

__version__ = "0.1.0"
_DEFAULT = DemConfig()


def _sha256(path: Path, monitor: Monitor) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1024 * 1024):
            monitor.check()
            digest.update(block)
    return digest.hexdigest()


def _products(directory: Path, monitor: Monitor) -> dict:
    paths = sorted(directory.iterdir())
    products = {}
    for i, p in enumerate(paths):
        item = {"sha256": _sha256(p, monitor), "bytes": p.stat().st_size}
        if p.suffix == ".tif":
            dtype, nodata, unit, description = LAYERS[p.stem]
            item.update(
                {
                    "dtype": dtype,
                    "nodata": "NaN" if np.isnan(nodata) else nodata,
                    "units": unit,
                    "description": description,
                }
            )
        products[p.name] = item
        monitor.emit("finalize", i + 1, len(paths) + 1)
    return products


def _build(
    points: Iterable[PSPoint],
    source: PointSource,
    cfg: DemConfig,
    ref: Reference,
    temp: Path,
    destination: Path,
    monitor: Monitor,
) -> DemResult:
    work = temp / "products"
    work.mkdir()
    histogram_name = "histograms.jsonl" if cfg.save_histograms else None
    with closing(sqlite3.connect(temp / "work.sqlite")) as db:
        # Disposable scratch only. Immutable outputs are published after successful close.
        db.executescript("""
            PRAGMA cache_size = -2048;
            PRAGMA temp_store = FILE;
            PRAGMA journal_mode = OFF;
            PRAGMA synchronous = OFF;
        """)
        grid, input_stats = ingest(db, points, ref, cfg, monitor)
        cells = aggregate(
            db,
            cfg,
            grid,
            input_stats["accepted_before_cell_filter"],
            monitor,
            work / histogram_name if histogram_name else None,
        )
        monitor.emit("fit", 0, 2)
        xy, z = load_samples(db, grid, cells["samples"], monitor)
        monitor.emit("fit", 1, 2)
        model = Surface(xy, z, cfg)
        del xy, z
        monitor.emit("fit", 2, 2)
        coverage, ps_stats, fit_stats = export(work, db, grid, source, ref, cfg, model, monitor)
        diagnostics = model.diagnostics
        del model

    monitor.emit("finalize", 0, None)
    products = _products(work, monitor)
    warnings = ["Internal residuals reuse input PS and are not an independent accuracy assessment."]
    if cfg.mode == "ground_candidates":
        warnings.append("Lowest supported peaks can include roofs or other objects. Not a DTM.")
    if cfg.mode == "dtm":
        warnings.append("Ground selection is an upstream assertion. No ground classifier was run.")
    if cfg.outlier_mad_factor is not None and cfg.statistic != "median":
        warnings.append("Single-population MAD filtering can remove a genuine secondary peak.")
    if cfg.interpolation in ("poly1", "poly2"):
        warnings.append(
            "Global fit uses all samples. Gap limits mask predictions, not fit coefficients."
        )
    if diagnostics["observed_centres_only"]:
        warnings.append("No supported triangle. Predictions are restricted to sampled centres.")
    if input_stats["external_residuals_supplied"]:
        warnings.append("External DEM residuals were counted but never used as absolute heights.")
    transformation = ref.transformer
    report = {
        "schema_version": 1,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "software": {
            "sarvex_ps_dem": __version__,
            "python": platform.python_version(),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
            "rasterio": rasterio.__version__,
            "gdal": rasterio.__gdal_version__,
            "pyproj": pyproj.__version__,
            "proj": pyproj.proj_version_str,
        },
        "source": asdict(source),
        "parameters": asdict(cfg),
        "height": {
            "input_field": "height_m",
            "kind": "absolute",
            "unit": "m",
            "positive": "up",
            "vertical_reference": source.vertical_reference,
            "vertical_transformation": None,
            "used_external_residuals_for_surface": False,
        },
        "grid": {
            "width": grid.width,
            "height": grid.height,
            "bounds": list(
                rasterio.transform.array_bounds(grid.height, grid.width, grid.transform)
            ),
            "affine_a_b_c_d_e_f": list(grid.transform)[:6],
            "pixel_reference": "centre",
            "input_crs_wkt": ref.source_crs.to_wkt(),
            "output_crs_wkt": ref.output_crs.to_wkt(),
            "output_crs": ref.output_crs.to_string(),
            "always_xy": True,
            "operation": transformation.description if transformation else "identity",
        },
        "input": input_stats,
        "cells": cells,
        "surface": diagnostics,
        "coverage": coverage,
        "internal_residuals": {
            "points": asdict(ps_stats),
            "cell_fit": asdict(fit_stats),
            "point_definition": "Each retained PS height minus its cell's predicted height. "
            "The residual raster stores their per-cell median.",
            "fit_definition": "One sampled height per eligible cell minus its predicted height.",
            "excluded_points_without_prediction": cells["remaining_points"] - ps_stats.count,
            "standard_deviation": "population, ddof=0",
        },
        "independent_validation": {"performed": False, "metrics": None},
        "scientific_acceptance": False,
        "warnings": warnings,
        "products": products,
    }
    with (work / "report.json").open("w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2, ensure_ascii=False, allow_nan=False)
        f.write("\n")
    result = DemResult(
        surface_path=destination / "surface.tif",
        residuals_path=destination / "residuals.tif",
        density_path=destination / "density.tif",
        fit_residuals_path=destination / "fit_residuals.tif",
        support_path=destination / "support.tif",
        report_path=destination / "report.json",
        histograms_path=destination / histogram_name if histogram_name else None,
        width=grid.width,
        height=grid.height,
        sample_cells=cells["samples"],
        valid_cells=coverage["valid_cells"],
        point_residuals=ps_stats,
        fit_residuals=fit_stats,
    )
    monitor.emit("finalize", len(products) + 1, len(products) + 1)
    if os.path.lexists(destination):
        raise DemIOError(f"Output directory already exists: {destination}")
    work.rename(destination)
    return result


def build_dem_from_ps(
    points: Iterable[PSPoint],
    *,
    source: PointSource,
    output_dir: str | Path,
    config: DemConfig = _DEFAULT,
    progress: ProgressCallback | None = None,
    cancelled: CancelCallback | None = None,
) -> DemResult:
    """Grid absolute heights from a one-pass iterable. Publish only a complete run.

    The destination must be new. The caller can pass threading.Event.is_set as
    cancelled. Progress callbacks run synchronously on the caller's thread.
    """
    monitor = Monitor(progress, cancelled)
    monitor.check()
    ref = Reference(source, config)
    destination = Path(output_dir).absolute()
    if os.path.lexists(destination):
        raise DemIOError(f"Choose a new output directory: {destination}")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".ps-dem-", dir=destination.parent) as scratch:
            return _build(points, source, config, ref, Path(scratch), destination, monitor)
    except MemoryError as exc:
        raise ResourceLimitError("Out of memory. Reduce area or increase the cell size.") from exc
    except ProjError as exc:
        raise CrsError("Horizontal transformation failed. Check CRS and PROJ resources.") from exc
    except (OSError, sqlite3.Error, rasterio.errors.RasterioError) as exc:
        raise DemIOError(f"Cannot create a complete DEM in {destination}: {exc}") from exc
    except (FloatingPointError, OverflowError) as exc:
        raise DemInputError(
            "Numeric overflow. Check input units, grid size and height range."
        ) from exc
