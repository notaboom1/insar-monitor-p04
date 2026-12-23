"""Typed interchange schema. No worker, GUI or SAR processing imports."""

from __future__ import annotations

import json
import math
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$")]
Kind = Literal["raster", "points", "network", "series"]
Availability = Literal["waiting", "creating", "available", "error"]


class ViewerError(Exception):
    """Recoverable data, request or capacity error, safe for a local viewer."""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


class Limits(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    max_preview: int = Field(default=1200, ge=1, le=2048)
    max_block_bytes: int = Field(default=16 * 1024**2, ge=1)
    max_bands: int = Field(default=512, ge=1, le=2048)
    max_pixels: int = Field(default=4_000_000_000, ge=1)
    max_json_bytes: int = Field(default=8 * 1024**2, ge=1)
    max_points: int = Field(default=25_000, ge=1)
    max_edges: int = Field(default=50_000, ge=1)
    cache_bytes: int = Field(default=48 * 1024**2, ge=0)
    workers: int = Field(default=2, ge=1, le=8)
    max_manifest_bytes: int = Field(default=8 * 1024**2, ge=1)
    max_products: int = Field(default=4096, ge=1)


class Product(BaseModel):
    """Relative file paths are resolved only by the trusted publishing adapter."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    product_id: Identifier
    job_id: Identifier
    stage_id: Identifier
    product_type: Identifier
    kind: Kind = "raster"
    file_path: str | None = Field(default=None, max_length=1024)
    title: str | None = Field(default=None, max_length=180)
    units: str = Field(min_length=1, max_length=100)
    crs: str | None = Field(default=None, max_length=16384)
    nodata: float | Literal["NaN"] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    availability: Availability = "waiting"
    reason: str | None = Field(default=None, max_length=1024)

    @field_validator("units")
    @classmethod
    def meaningful_unit(cls, units: str) -> str:
        if not units.strip():
            raise ValueError("Specify units or '1' for a dimensionless quantity")
        return units

    @field_validator("metadata")
    @classmethod
    def json_only(cls, v: dict[str, Any]) -> dict[str, Any]:
        try:
            raw = json.dumps(v, allow_nan=False, ensure_ascii=False).encode()
        except (ValueError, TypeError, RecursionError) as exc:
            raise ValueError("Metadata must be finite JSON") from exc
        if len(raw) > 128 * 1024:
            raise ValueError("Metadata exceeds 128 KiB. Store arrays in the product file.")
        return v


class Stage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    job_id: Identifier
    stage_id: Identifier
    title: str = Field(min_length=1, max_length=180)
    position: int = 0
    family: Literal["SAR", "PS-InSAR", "SBAS"] = "SAR"


def _nonempty(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _check_date(value: Any) -> None:
    try:
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError as exc:
        raise ViewerError("Дату слід вказати у форматі YYYY-MM-DD.") from exc


def check_metadata(p: Product) -> None:
    """Check semantics at publication, while allowing incomplete reservations."""
    m = p.metadata
    if not _nonempty(m.get("provenance")) or not isinstance(m.get("parameters"), dict):
        raise ViewerError("Вкажіть походження продукту та параметри обробки.")
    if p.kind in ("raster", "points") and not _nonempty(m.get("grid_id")):
        raise ViewerError("Потрібен grid_id для ідентифікації геометрії.")
    if "date" in m or "acquisition_id" in m:
        _check_date(m.get("date"))
        if not _nonempty(m.get("acquisition_id")):
            raise ViewerError("Потрібен ідентифікатор знімка.")
    if "pair" in m:
        pair = m["pair"]
        if not isinstance(pair, list) or len(pair) != 2:
            raise ViewerError("Задайте пару з двох знімків у вихідному порядку.")
        for frame in pair:
            if not isinstance(frame, dict) or not _nonempty(frame.get("id")):
                raise ViewerError("Для кожного знімка пари потрібні id та date.")
            _check_date(frame.get("date"))
        if pair[0]["id"] == pair[1]["id"]:
            raise ViewerError("Знімки пари повинні мати різні ID.")
    if (
        p.product_type
        in {
            "interferogram",
            "wrapped_phase",
            "unwrapped_phase",
            "spatial_coherence",
            "sbas_coherence",
            "sbas_unwrapped_phase",
        }
        and "pair" not in m
    ):
        raise ViewerError("Немає впорядкованої пари знімків.")
    if p.product_type in {"master", "master_amplitude", "amplitude"} and "date" not in m:
        raise ViewerError("Для цього шару обов’язкові дата та ID знімка.")
    if "reference_epoch" in m:
        _check_date(m["reference_epoch"])
    is_phase = (
        p.units.lower() in {"rad", "mrad", "radian", "radians", "рад", "мрад"}
        or "phase" in p.product_type
        or p.product_type == "interferogram"
    )
    if p.kind == "raster" and is_phase and not _nonempty(m.get("phase_sign")):
        raise ViewerError("Відсутня конвенція знака фази.")
    if p.product_type in {
        "los_velocity",
        "sbas_velocity",
        "los_displacement",
        "sbas_displacement",
        "sbas_timeseries",
        "ps_velocity",
    }:
        if not _nonempty(m.get("los_positive")):
            raise ViewerError("Вкажіть додатний напрямок LOS.")
        if not _nonempty(m.get("reference_point")) or not m.get("reference_epoch"):
            raise ViewerError("Вкажіть опорну точку й епоху для LOS.")
    if p.kind == "raster":
        unit = p.units.casefold()
        if p.product_type in {
            "interferogram",
            "wrapped_phase",
            "unwrapped_phase",
            "sbas_unwrapped_phase",
        } and unit not in {
            "rad",
            "radian",
            "radians",
            "mrad",
            "рад",
            "мрад",
            "deg",
            "degree",
            "degrees",
            "°",
            "град",
        }:
            raise ViewerError("Одиниці фази мають бути кутовими.")
        if p.product_type in {"los_velocity", "sbas_velocity", "ps_velocity"} and unit not in {
            "m/year",
            "cm/year",
            "mm/year",
            "m/yr",
            "cm/yr",
            "mm/yr",
            "mm/y",
            "м/рік",
            "см/рік",
            "мм/рік",
        }:
            raise ViewerError("Для швидкості LOS потрібні одиниці довжини за рік.")
        if p.product_type in {
            "los_displacement",
            "sbas_displacement",
            "sbas_timeseries",
        } and unit not in {"m", "cm", "mm", "м", "см", "мм"}:
            raise ViewerError("Зміщення LOS потребує одиниць довжини.")
        if "palette" in m and m["palette"] not in (
            "gray",
            "viridis",
            "diverging",
            "cyclic",
            "classes",
        ):
            raise ViewerError("Невідома палітра растра.")
    if "transform" in m:
        tx = m["transform"]
        if (
            not isinstance(tx, list)
            or len(tx) != 6
            or not all(type(t) in (int, float) and math.isfinite(t) for t in tx)
        ):
            raise ViewerError("Некоректні шість коефіцієнтів афінного перетворення.")
    if "range" in m:
        r = m["range"]
        if (
            not isinstance(r, list)
            or len(r) != 2
            or not all(type(v) in (int, float) and math.isfinite(v) for v in r)
            or r[0] >= r[1]
        ):
            raise ViewerError("Діапазон кольорів повинен містити дві зростаючі межі.")
