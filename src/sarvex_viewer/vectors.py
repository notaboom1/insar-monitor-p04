"""Strict readers for small, already computed PS overlays, networks and time series.

Only the engine supplies scientific values. Grid registration with the background
is checked by the service, not inferred from the vector coordinates.
"""

from __future__ import annotations

import json
import math
from datetime import date
from itertools import pairwise
from pathlib import Path
from typing import Any, NoReturn

from .models import Limits, Product, ViewerError

Record = dict[str, Any]
_RADIANS = {"rad", "radian", "radians", "mrad", "рад", "мрад"}
_ANGLES = _RADIANS | {"deg", "degree", "degrees", "°", "град"}
_PHASE = {"phase", "wrapped_phase", "unwrapped_phase", "phase_before_aps", "phase_after_aps"}
_DISPLACEMENT = {"los_displacement", "displacement_los", "cumulative_displacement_los"}
_VELOCITY = {"velocity_los", "los_velocity"}
_POINT_STATES = {"candidate", "selected", "rejected", "reference"}


def _fail(message: str, status: int = 422) -> NoReturn:
    raise ViewerError(message, status)


def _object(pairs: list[tuple[str, Any]]) -> Record:
    result = dict(pairs)
    if len(result) != len(pairs):
        _fail("JSON містить повторювані назви полів.")
    return result


def _constant(_: str) -> NoReturn:
    _fail("У JSON пропуски слід позначати null. NaN та Infinity неприпустимі.")


def _decode(path: Path, limit: int) -> Record:
    try:
        if path.stat().st_size > limit:
            _fail("JSON перевищує ліміт розміру. Розділіть продукт на частини.", 413)
        with path.open("rb") as stream:
            payload = stream.read(limit + 1)
    except FileNotFoundError as exc:
        raise ViewerError("Файл продукту не знайдено.", 404) from exc
    except OSError as exc:
        raise ViewerError("Неможливо прочитати файл продукту.") from exc
    # Recheck after the bounded read in case another process replaced the file.
    # Bound expansion of pathological JSON such as millions of empty objects.
    if (
        len(payload) > limit
        or payload.count(b"{") + payload.count(b"[") > 250_000
        or payload.count(b",") > 1_000_000
    ):
        _fail("Структура JSON перевищує ліміт. Розділіть продукт на частини.", 413)
    try:
        result = json.loads(
            payload.decode("utf-8-sig"), object_pairs_hook=_object, parse_constant=_constant
        )
    except (ValueError, RecursionError, OverflowError) as exc:
        raise ViewerError("Пошкоджений JSON або неприпустиме кодування UTF-8.") from exc
    if not isinstance(result, dict):
        _fail("Очікується об’єкт JSON.")
    return result


def _record(item: Any, where: str, keys: set[str]) -> Record:
    if not isinstance(item, dict) or not item.keys() <= keys:
        _fail(f"{where} має бути об’єктом із полями схеми продукту.")
    return item


def _text(value: Any, field: str, length: int = 256) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > length
        or value.strip() != value
        or not value.isprintable()
    ):
        _fail(f"Поле {field} має містити непорожній текст без керівних символів.")
    return value


def _array(value: Any, field: str, limit: int, *, length: int | None = None) -> list:
    if not isinstance(value, list):
        _fail(f"Поле {field} має бути масивом.")
    if len(value) > limit:
        _fail(f"Перевищено ліміт елементів у полі {field}.", 413)
    if length is not None and length != len(value):
        _fail(f"Довжина {field} не збігається з кількістю дат.")
    return value


def _integer(value: Any, field: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        _fail(f"Поле {field} виходить за межі сітки або не є цілим числом.")
    return value


def _numeric(value: Any, field: str) -> float | int | None:
    # JavaScript numbers cannot preserve large integer identifiers or values exactly.
    if value is None or (type(value) is int and abs(value) < 2**53):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    _fail(f"Поле {field} має містити скінченне число або null.")


def _date(value: Any) -> date:
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    except (TypeError, ValueError):
        pass
    _fail("Дата має бути календарною датою у форматі YYYY-MM-DD.")


def _units(name: str, value: Any) -> str:
    units = _text(value, "units", 64).casefold()
    key = name.casefold().replace(" ", "_")
    if key in _PHASE and units not in _ANGLES:
        _fail("Фазу потрібно подавати в кутових одиницях.")
    if key in _DISPLACEMENT and units not in {"mm", "cm", "m", "мм", "см", "м"}:
        _fail("Для зміщення LOS потрібні одиниці довжини.")
    if key in _VELOCITY and units not in {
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
        _fail("Для швидкості LOS потрібні одиниці довжини за рік.")
    return units


def _metrics(metrics: Any) -> None:
    if not isinstance(metrics, dict):
        _fail("Очікується об’єкт metrics.")
    for name, item in metrics.items():
        _text(name, "metrics")
        if "<" in name or ">" in name or name in {"__proto__", "prototype", "constructor"}:
            _fail("Некоректна назва метрики.")
        obj = _record(item, "Метрика", {"units", "value"})
        _units(name, obj.get("units"))
        if "value" not in obj:
            _fail("Для кожної метрики потрібне поле value.")
        _numeric(obj["value"], name)


def _series(items: Any, p: Product, limits: Limits, acquisitions: dict[str, date]) -> None:
    names: set[str] = set()
    for entry in _array(items, "series", limits.max_bands):
        line = _record(
            entry,
            "Часовий ряд",
            {
                "name",
                "units",
                "dates",
                "values",
                "acquisition_ids",
                "uncertainty",
                "phase_sign",
                "reference_epoch",
                "reference_point",
                "los_positive",
            },
        )
        name = _text(line.get("name"), "series.name")
        if name in names:
            _fail("Назви часових рядів однієї точки мають бути унікальними.")
        names.add(name)
        units = _units(name, line.get("units"))
        dates = [_date(d) for d in _array(line.get("dates"), "dates", limits.max_bands)]
        n = len(dates)
        if not dates or any(a >= b for a, b in pairwise(dates)):
            _fail("Дати часового ряду мають бути унікальними і впорядкованими за зростанням.")
        for value in _array(line.get("values"), "values", limits.max_bands, length=n):
            _numeric(value, "values")
        if "acquisition_ids" in line:
            ids = _array(line["acquisition_ids"], "acquisition_ids", limits.max_bands, length=n)
            for scene, epoch in zip(ids, dates):
                key = _text(scene, "acquisition_ids")
                if acquisitions.setdefault(key, epoch) != epoch:
                    _fail("Ідентифікатор знімка пов’язано з різними датами.")
        if "uncertainty" in line:
            for error in _array(line["uncertainty"], "uncertainty", limits.max_bands, length=n):
                if _numeric(error, "uncertainty") is not None and error < 0:
                    _fail("Невизначеність не може бути від’ємною.")
        if "reference_epoch" in line:
            _date(line["reference_epoch"])
        if units in _RADIANS or name.casefold().replace(" ", "_") in _PHASE:
            line.setdefault("phase_sign", p.metadata.get("phase_sign"))
            _text(line["phase_sign"], "phase_sign")
        for key in ("phase_sign", "reference_epoch", "reference_point", "los_positive"):
            if key in line:
                _text(line[key], key)


def _edges(
    items: Any, p: Product, limits: Limits, ids: set[str], dates: dict[str, date] | None
) -> None:
    seen: set[tuple[str, str]] = set()
    keys = {"source", "target", "metrics"}
    if dates is not None:
        keys.update({"temporal_days", "perpendicular_m", "closure", "closure_units"})
    for item in _array(items, "edges", limits.max_edges):
        edge = _record(item, "Ребро", keys)
        a, b = _text(edge.get("source"), "source"), _text(edge.get("target"), "target")
        if a not in ids or b not in ids or a == b or (a, b) in seen:
            _fail("Ребро дублюється, утворює петлю або посилається на відсутній вузол.")
        seen.add((a, b))
        _metrics(edge.get("metrics", {}))
        if dates is None:
            continue
        dt = _numeric(edge.get("temporal_days"), "temporal_days")
        delta = (dates[b] - dates[a]).days
        if dt is not None and dt not in (delta, abs(delta)):
            _fail("Заявлена часова база пари не відповідає датам знімків.")
        _numeric(edge.get("perpendicular_m"), "perpendicular_m")
        if _numeric(edge.get("closure"), "closure") is not None:
            edge.setdefault("closure_units", p.metadata.get("closure_units"))
        if "closure_units" in edge:
            _text(edge["closure_units"], "closure_units", 64)


def load_vector(path: Path, p: Product, limits: Limits) -> Record:
    """Decode one bounded payload. No reprojection, interpolation or phase conversion."""
    data = _decode(path, limits.max_json_bytes)
    acquisitions: dict[str, date] = {}
    if p.kind == "points":
        _record(data, "PS", {"width", "height", "points", "edges"})
        w = _integer(data.get("width"), "width", 1, 2**31 - 1)
        h = _integer(data.get("height"), "height", 1, 2**31 - 1)
        if w * h > limits.max_pixels:
            _fail("Розмір сітки PS перевищує ліміт пікселів.", 413)
        ids: set[str] = set()
        for item in _array(data.get("points"), "points", limits.max_points):
            pt = _record(item, "PS-точка", {"id", "col", "row", "status", "metrics", "series"})
            pid = _text(pt.get("id"), "id")
            if pid in ids:
                _fail("Ідентифікатори PS-точок мають бути унікальними.")
            ids.add(pid)
            _integer(pt.get("col"), "col", 0, w - 1)
            _integer(pt.get("row"), "row", 0, h - 1)
            if _text(pt.get("status"), "status") not in _POINT_STATES:
                _fail("Невідомий статус PS-точки.")
            _metrics(pt.setdefault("metrics", {}))
            _series(pt.setdefault("series", []), p, limits, acquisitions)
        _edges(data.setdefault("edges", []), p, limits, ids, None)
    elif p.kind == "network":
        _record(data, "Мережа", {"nodes", "edges", "units"})
        if "units" in data:
            _text(data["units"], "units", 64)
        for item in _array(data.get("nodes"), "nodes", limits.max_points):
            node = _record(item, "Вузол", {"id", "date", "baseline_m"})
            key = _text(node.get("id"), "id")
            if key in acquisitions:
                _fail("Повторюваний ідентифікатор вузла.")
            acquisitions[key] = _date(node.get("date"))
            _numeric(node.get("baseline_m"), "baseline_m")
        _edges(data.get("edges"), p, limits, set(acquisitions), acquisitions)
    elif p.kind == "series":
        _record(data, "Діагностика", {"series", "metrics"})
        _metrics(data.get("metrics", {}))
        _series(data.get("series"), p, limits, acquisitions)
    else:
        _fail("Для цього продукту не передбачено читання JSON.")
    return data


def describe_vector(data: Record, p: Product) -> Record:
    """Defer potentially large PS time series until an individual point is chosen."""
    if p.kind != "points":
        return data
    return {
        **data,
        "points": [
            {key: value for key, value in point.items() if key != "series"}
            for point in data["points"]
        ],
    }


def sample_vector(data: Record, p: Product, point_id: str) -> Record:
    """Return the exact identified PS or a supplied standalone diagnostic series."""
    if p.kind == "series":
        return data
    if p.kind != "points":
        _fail("Продукт не містить часових рядів точок.")
    for pt in data["points"]:
        if pt["id"] == point_id:
            return pt
    _fail("У цьому продукті не знайдено вибраної PS-точки.", 404)
