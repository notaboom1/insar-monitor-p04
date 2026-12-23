"""Read scalar, self-contained GeoTIFFs without loading a full science raster.

Previews sample the original pixel grid, using nearest neighbours only. Cursor
values and time series always come from full-resolution one-pixel windows.
"""

from __future__ import annotations

import io
import math
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
from PIL import Image
from rasterio.crs import CRS
from rasterio.enums import ColorInterp, Resampling
from rasterio.errors import NotGeoreferencedWarning, RasterioError
from rasterio.windows import Window

from .models import Limits, Product, ViewerError

_MAX_SIDE = 2048
_CACHE = 8 * 1024**2
_MAX_LEGEND = 64
_SIGNATURES = (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")
_RAMPS = {
    "gray": ["#0a0f17", "#f8fafc"],
    "viridis": ["#440154", "#414487", "#2a788e", "#22a884", "#7ad151", "#fde725"],
    "diverging": ["#234fa4", "#559cd5", "#edf3f0", "#ef9f5b", "#bb353b"],
    "cyclic": [
        "#7336ac",
        "#2260b5",
        "#15c3d5",
        "#6edb73",
        "#ffe057",
        "#f77d48",
        "#d93264",
        "#7336ac",
    ],
    "classes": [
        "#253344",
        "#53e1bf",
        "#ffd166",
        "#5ba1fe",
        "#e276ae",
        "#ff995f",
        "#83d36d",
        "#ac83ff",
        "#5dd5ee",
        "#fa7777",
        "#badc58",
        "#abaebe",
    ],
}


@dataclass(frozen=True, slots=True)
class Rendered:
    png: bytes
    info: dict[str, Any]


def _guard_file(path: Path) -> None:
    if path.suffix.lower() not in {".tif", ".tiff"} or not path.is_file() or path.is_symlink():
        raise ViewerError("Потрібен локальний файл GeoTIFF (.tif або .tiff).")
    with path.open("rb") as f:
        if f.read(4) not in _SIGNATURES:
            raise ViewerError("Неправильний заголовок TIFF або пошкоджений файл.")
    # Reading a masked TIFF as unmasked because its sidecar was suppressed would
    # introduce false data. Require the producer to embed masks and metadata.
    if any(path.with_name(path.name + suffix).exists() for suffix in (".msk", ".aux.xml")):
        raise ViewerError("Потрібен самодостатній TIFF із вбудованими масками та метаданими.")


def _axis(p: Product, count: int) -> tuple[int, list[int]]:
    """Only explicit time axes create series. Never guess dates from filenames."""
    m = p.metadata
    uncertainties = m.get("uncertainty_bands", [])
    dates = m.get("dates")
    if not ({"dates", "acquisition_ids", "uncertainty_bands"} & m.keys()):
        if p.product_type == "sbas_timeseries":
            raise ViewerError("У кубі SBAS немає часової осі.")
        return count, []
    if count == 1 or ("date" in m or "acquisition_id" in m or "pair" in m):
        raise ViewerError("Вісь часу потребує багатоканального растра без одиничної дати чи пари.")
    if not isinstance(dates, list) or not dates or not all(isinstance(d, str) for d in dates):
        raise ViewerError("Для часового ряду потрібні дати всіх вимірювань.")
    n = len(dates)
    if n < 2:
        raise ViewerError("Для часового ряду потрібні принаймні дві дати.")
    if not isinstance(uncertainties, list) or (
        uncertainties
        and (
            len(uncertainties) != n
            or any(type(b) is not int for b in uncertainties)
            or sorted(uncertainties) != list(range(n + 1, 2 * n + 1))
        )
    ):
        raise ViewerError("Неправильний перелік каналів невизначеності.")
    if count != n + len(uncertainties):
        raise ViewerError("Кількість дат і каналів не відповідає структурі растра.")
    ids = m.get("acquisition_ids")
    if (
        not isinstance(ids, list)
        or len(ids) != n
        or not all(isinstance(s, str) and s.strip() for s in ids)
        or len(set(ids)) != n
    ):
        raise ViewerError("Для кожної дати потрібен ідентифікатор знімка.")
    try:
        if any(date.fromisoformat(d).isoformat() != d for d in dates):
            raise ValueError
    except ValueError as exc:
        raise ViewerError("Дати часового ряду мають бути у форматі YYYY-MM-DD.") from exc
    if any(earlier >= later for earlier, later in pairwise(dates)):
        raise ViewerError("Дати вимірювань мають строго зростати в порядку вихідних каналів.")
    return n, uncertainties


def _nodata(ds: Any, p: Product) -> int | float | str | None:
    embedded = ds.nodata
    explicit = p.nodata
    if embedded is not None and math.isnan(embedded):
        embedded = "NaN"
    # GDAL reports the stored float32 sentinel promoted to float64.
    if (
        explicit is not None
        and embedded is not None
        and embedded != explicit
        and (
            isinstance(explicit, str)
            or isinstance(embedded, str)
            or np.dtype(ds.dtypes[0]).kind != "f"
            or float(np.asarray(explicit, dtype=ds.dtypes[0])) != embedded
        )
    ):
        raise ViewerError("Відлік NoData у продукті та GeoTIFF не збігається.")
    value = embedded if embedded is not None else explicit
    if value is not None and value != "NaN" and not math.isfinite(value):
        raise ViewerError("Некоректна позначка NoData.")
    return value


def _semantics(p: Product) -> dict[str, Any]:
    keys = ("phase_sign", "los_positive", "reference_epoch", "reference_point")
    return {k: p.metadata[k] for k in keys if k in p.metadata}


def _inspect(ds: Any, p: Product, limits: Limits, *, pixel_only: bool = False) -> dict[str, Any]:
    if not 1 <= ds.count <= limits.max_bands or not 1 <= ds.width * ds.height <= limits.max_pixels:
        raise ViewerError("Кількість каналів або пікселів перевищує ліміт перегляду.", 413)
    if ds.driver != "GTiff" or any(np.dtype(t).kind not in "uif" for t in ds.dtypes):
        raise ViewerError(
            "Потрібен числовий скалярний растр. Експортуйте комплексні дані окремими шарами."
        )
    # A single compressed pixel-interleaved (BIP) tile can expand to all
    # channels even for a one-pixel window. The GDAL cache limit alone is
    # insufficient to constrain that temporary allocation.
    packed = ds.profile.get("interleave") == "pixel"
    for (rows, cols), dtype in zip(ds.block_shapes, ds.dtypes, strict=True):
        decoded = rows * cols * np.dtype(dtype).itemsize * (ds.count if packed else 1)
        if decoded > limits.max_block_bytes:
            raise ViewerError(
                "Завеликий блок TIFF. Експортуйте тайловий GeoTIFF із меншими блоками.", 413
            )
    if any(v != 1 for v in ds.scales) or any(v != 0 for v in ds.offsets):
        raise ViewerError(
            "Непідтримувані scale/offset. Потрібні вже масштабовані фізичні значення."
        )
    if any(unit and unit != p.units for unit in ds.units):
        raise ViewerError("Одиниці вимірювання в продукті та GeoTIFF не збігаються.")
    if "dates" in p.metadata and ColorInterp.alpha in ds.colorinterp:
        raise ViewerError("Альфа-канал не може бути каналом часового ряду.")
    if p.crs and (not ds.crs or CRS.from_user_input(p.crs) != ds.crs):
        raise ViewerError("Горизонтальна система координат у продукті та GeoTIFF не збігається.")
    # Some GDAL builds return an invalid transform for an ungeoreferenced TIFF.
    # A reported missing transform can only be viewed in pixel coordinates.
    if pixel_only and (ds.crs or p.crs or "transform" in p.metadata):
        raise ViewerError("Растр не має афінної прив’язки.")
    tx = rasterio.Affine.identity() if pixel_only else ds.transform
    if (
        not all(math.isfinite(v) for v in tx)
        or not math.isfinite(tx.determinant)
        or tx.determinant == 0
    ):
        raise ViewerError("Некоректне афінне перетворення растра.")
    if ds.gcps[0] or ds.rpcs:
        raise ViewerError(
            "Геометрія GCP/RPC потребує окремого адаптера. Надайте растр з афінною прив’язкою."
        )
    if "transform" in p.metadata and list(p.metadata["transform"]) != list(tx)[:6]:
        raise ViewerError("Афінне перетворення в описі не відповідає GeoTIFF.")
    n, _ = _axis(p, ds.count)
    return {
        **_semantics(p),
        "width": ds.width,
        "height": ds.height,
        "count": ds.count,
        "signal_count": n,
        "crs": ds.crs.to_string() if ds.crs else None,
        "transform": list(tx)[:6],
        "coordinate_space": "pixel" if pixel_only else "affine",
        "area_or_point": ds.tags().get("AREA_OR_POINT"),
        "nodata": _nodata(ds, p),
        "dtype": ds.dtypes[0],
        "units": p.units,
    }


@contextmanager
def _raster(path: Path, p: Product, limits: Limits) -> Iterator[tuple[Any, dict[str, Any]]]:
    try:
        _guard_file(path)
        with (
            rasterio.Env(
                GDAL_CACHEMAX=_CACHE,
                GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                GDAL_PAM_ENABLED="NO",
                GDAL_NUM_THREADS="1",
            ),
            warnings.catch_warnings(record=True) as caught,
        ):
            warnings.simplefilter("always", NotGeoreferencedWarning)
            with rasterio.open(
                path,
                "r",
                driver="GTiff",
                sharing=False,
                OVERVIEW_LEVEL="NONE",
                GEOREF_SOURCES="INTERNAL",
            ) as ds:
                pixel_only = any(issubclass(w.category, NotGeoreferencedWarning) for w in caught)
                yield ds, _inspect(ds, p, limits, pixel_only=pixel_only)
    except ViewerError:
        raise
    except MemoryError as exc:
        raise ViewerError("Недостатньо пам’яті для читання растра.", 413) from exc
    except (RasterioError, OSError, ValueError, TypeError, OverflowError, RuntimeError) as exc:
        raise ViewerError(
            "Не вдалося прочитати GeoTIFF. Перевірте формат, цілісність і метадані."
        ) from exc


def inspect_raster(path: Path, p: Product, limits: Limits) -> dict[str, Any]:
    with _raster(path, p, limits) as (_, info):
        return info


def _band(info: dict[str, Any], band: int) -> None:
    if type(band) is not int or not 1 <= band <= info["signal_count"]:
        raise ViewerError("Номер каналу поза межами вимірювань растра.")


def _values(
    ds: Any, band: int, info: dict[str, Any], shape: tuple[int, int], window: Window | None = None
) -> tuple[np.ndarray, np.ndarray]:
    kw = {"out_shape": shape, "window": window, "resampling": Resampling.nearest}
    values = ds.read(band, **kw)
    valid = ds.read_masks(band, **kw) != 0
    valid &= np.isfinite(values)
    nodata = info["nodata"]
    if nodata is not None and nodata != "NaN":
        valid &= values != nodata
    if (
        values.dtype.kind in "iu"
        and values.dtype.itemsize == 8
        and (((values > 2**53 - 1) | (values < -(2**53 - 1))) & valid).any()
    ):
        raise ViewerError("Значення поза межами точного цілого числа у вебпереглядачі.")
    return values, valid


def _palette(p: Product) -> str:
    if "palette" in p.metadata:
        name = p.metadata["palette"]
        if not isinstance(name, str) or name not in _RAMPS:
            raise ViewerError("Невідома палітра растра.")
        return name
    kind = p.product_type.lower()
    if "mask" in kind or "component" in kind:
        return "classes"
    if (
        "amplitude" in kind
        and "stability" not in kind
        or kind in {"master", "master_sar", "reflectivity"}
    ):
        return "gray"
    if kind in {"wrapped_phase", "interferogram", "phase_wrapped"}:
        return "cyclic"
    if any(
        key in kind
        for key in ("velocity", "residual", "displacement", "unwrapped", "aps", "offset")
    ):
        return "diverging"
    return "viridis"


def _bounds(p: Product, name: str, low: float, high: float) -> tuple[float, float]:
    if "range" in p.metadata:
        bounds = p.metadata["range"]
        if (
            not isinstance(bounds, (tuple, list))
            or len(bounds) != 2
            or any(type(x) not in (int, float) or not math.isfinite(x) for x in bounds)
            or bounds[0] >= bounds[1]
        ):
            raise ViewerError("Некоректний діапазон палітри.")
        return float(bounds[0]), float(bounds[1])
    if name == "cyclic" and p.units == "rad" and low >= -math.pi - 1e-6 and high <= math.pi + 1e-6:
        return -math.pi, math.pi
    if "coherence" in p.product_type and 0 <= low <= high <= 1:
        return 0.0, 1.0
    if name == "diverging":
        limit = max(abs(low), abs(high))
        return -limit, limit
    return low, high


def _lut(colors: list[str], categorical: bool) -> np.ndarray:
    rgb = np.array([list(bytes.fromhex(c[1:])) for c in colors], dtype=np.uint8)
    if categorical:
        return rgb
    x = np.linspace(0.0, 255.0, len(colors))
    return (
        np.column_stack([np.interp(np.arange(256), x, c) for c in rgb.T]).round().astype(np.uint8)
    )


def _histogram(data: np.ndarray, sampled: bool) -> dict[str, Any]:
    if data.size == 0:
        return {"edges": [], "counts": [], "sampled": sampled}
    lo, hi = float(data.min()), float(data.max())
    if not math.isfinite(hi - lo):
        raise ViewerError("Занадто широкий числовий діапазон растра.")
    if max(abs(lo), abs(hi)) > 1e300:
        raise ViewerError("Значення поза межами відтворюваного діапазону.")
    if lo == hi:
        gap = max(0.5, abs(lo) * 1e-8)
        return {"edges": [lo - gap, hi + gap], "counts": [int(data.size)], "sampled": sampled}
    bins = min(64, max(1, int(math.sqrt(data.size))))
    # Histogram bins contain physical values, before any palette clipping.
    counts, edges = np.histogram(data.astype(np.float64, copy=False), bins=bins)
    return {"edges": edges.tolist(), "counts": counts.tolist(), "sampled": sampled}


def _paint(
    p: Product, values: np.ndarray, valid: np.ndarray, sampled: bool
) -> tuple[np.ndarray, dict[str, Any]]:
    name = _palette(p)
    colors = _RAMPS[name]
    rgb = _lut(colors, name == "classes")
    data = values[valid]
    details: dict[str, Any] = {
        "palette": name,
        "ramp": list(colors),
        "valid_pixels": int(data.size),
        "vmin": None,
        "vmax": None,
        "histogram": _histogram(data, sampled),
    }
    rgba = np.zeros((*values.shape, 4), dtype=np.uint8)
    if not data.size:
        details["message"] = "Вибірка містить лише NoData."
        return rgba, details
    lower, upper = _bounds(p, name, float(data.min()), float(data.max()))
    if not math.isfinite(upper - lower):
        raise ViewerError("Занадто широкий діапазон палітри.")
    details.update(vmin=lower, vmax=upper)
    if name == "classes":
        if values.dtype.kind == "f" and (
            np.any(data != np.trunc(data)) or np.max(np.abs(data)) > 2**53 - 1
        ):
            raise ViewerError("Для категорій потрібні цілочисельні коди.")
        labels = p.metadata.get("labels", {})
        if not isinstance(labels, dict):
            raise ViewerError("Підписи класів мають бути словником кодів і назв.")
        codes = np.unique(data)
        details["categories"] = [
            {
                "value": int(code),
                "label": str(labels.get(str(int(code)), str(int(code)))),
                "color": colors[int(code) % len(colors)],
            }
            for code in codes[:_MAX_LEGEND]
        ]
        details["category_count"] = len(codes)
        idx = (data.astype(np.int64, copy=False) % len(colors)).astype(np.uint8)
    elif lower == upper:
        idx = np.full(data.shape, 128, dtype=np.uint8)
    else:
        normalized = data.astype(np.float64, copy=False)
        np.clip(normalized, lower, upper, out=normalized)
        normalized -= lower
        normalized /= upper - lower
        normalized *= 255.0
        idx = np.rint(normalized).astype(np.uint8)
    rgba[valid, :3] = rgb[idx]
    rgba[valid, 3] = 255
    return rgba, details


def render(path: Path, p: Product, limits: Limits, size: int, band: int = 1) -> Rendered:
    """Decode a bounded nearest-neighbour preview and its sampled histogram.

    Array size is proportional to min(size, max_preview)**2. Block, GDAL,
    Pillow and worker allocations are additional. This is not an RSS cap.
    """
    if type(size) is not int or size < 1:
        raise ViewerError("Розмір прев’ю має бути додатним цілим числом.")
    with _raster(path, p, limits) as (ds, info):
        _band(info, band)
        side = min(size, limits.max_preview, _MAX_SIDE)
        ratio = min(1.0, side / max(ds.width, ds.height))
        w, h = max(1, round(ds.width * ratio)), max(1, round(ds.height * ratio))
        values, valid = _values(ds, band, info, (h, w))
        rgba, details = _paint(p, values, valid, ratio < 1)
        info.update(preview_width=w, preview_height=h, band=band, **details)
        buf = io.BytesIO()
        Image.fromarray(rgba).save(buf, format="PNG", compress_level=3)
        return Rendered(buf.getvalue(), info)


def sample(
    path: Path, p: Product, limits: Limits, col: int, row: int, band: int = 1
) -> dict[str, Any]:
    """Read an exact source pixel. No nearest-valid fallback or gap filling."""
    with _raster(path, p, limits) as (ds, info):
        _band(info, band)
        if (
            type(col) is not int
            or type(row) is not int
            or not (0 <= col < ds.width and 0 <= row < ds.height)
        ):
            raise ViewerError("Піксель поза межами растра.")
        window = Window(col, row, 1, 1)

        def at(b: int) -> int | float | None:
            data, valid = _values(ds, b, info, (1, 1), window)
            return data.item() if valid.item() else None

        series = []
        n = info["signal_count"]
        if "dates" in p.metadata and ds.count > 1:
            measurements = [at(b) for b in range(1, n + 1)]
            value = measurements[band - 1]
            entry = {
                **_semantics(p),
                "name": p.metadata.get("series_name", p.product_type),
                "units": p.units,
                "dates": p.metadata["dates"],
                "acquisition_ids": p.metadata["acquisition_ids"],
                "values": measurements,
            }
            uncertainty_bands = p.metadata.get("uncertainty_bands", [])
            if uncertainty_bands:
                uncertainties = [
                    at(b) if z is not None else None
                    for b, z in zip(uncertainty_bands, measurements, strict=True)
                ]
                if any(v is not None and v < 0 for v in uncertainties):
                    raise ViewerError("Невизначеність у растрі містить від’ємні значення.")
                entry["uncertainty"] = uncertainties
            series.append(entry)
        else:
            value = at(band)
        tx = rasterio.Affine(*info["transform"])
        x = tx.c + tx.a * (col + 0.5) + tx.b * (row + 0.5)
        y = tx.f + tx.d * (col + 0.5) + tx.e * (row + 0.5)
        return {
            **_semantics(p),
            "col": col,
            "row": row,
            "x": x,
            "y": y,
            "crs": info["crs"],
            "band": band,
            "value": value,
            "units": p.units,
            "series": series,
            "valid": value is not None,
        }
