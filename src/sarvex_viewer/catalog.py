"""Durable manifest shared by an existing job worker and a read-only viewer."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from .models import Limits, Product, Stage, ViewerError, check_metadata
from .raster import inspect_raster
from .vectors import load_vector


@dataclass(frozen=True, slots=True)
class Entry:
    product: Product
    revision: int
    stamp: str | None
    geometry: dict

    def as_dict(self) -> dict:
        return dict(self.product.model_dump(), revision=self.revision, geometry=self.geometry)


def _entry(row: tuple) -> Entry:
    data, rev, stamp, geo = row
    return Entry(Product.model_validate_json(data), rev, stamp, json.loads(geo))


def _stamp(path: Path) -> str:
    try:
        st = path.stat()
        if not path.is_file() or not st.st_size:
            raise OSError
    except OSError as exc:
        raise ViewerError("Файл відсутній, порожній або недоступний.", 410) from exc
    return f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}"


class Catalog:
    """Only a trusted host process may publish. All file paths are relative to root."""

    def __init__(self, root: str | Path, limits: Limits | None = None):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.limits = limits or Limits()
        self.db = self.root / ".viewer.sqlite3"
        with closing(sqlite3.connect(self.db, timeout=10)) as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS stages (
                  job TEXT, id TEXT, position INTEGER, data TEXT, PRIMARY KEY (job,id));
                CREATE TABLE IF NOT EXISTS products (
                  job TEXT, id TEXT, stage TEXT, data TEXT, rev INTEGER, stamp TEXT, geo TEXT,
                  PRIMARY KEY (job,id));
            """)

    @contextmanager
    def _connect(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.db, timeout=10)) as db, db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def register_stage(self, stage: Stage) -> None:
        with self._connect(True) as db:
            db.execute(
                "INSERT OR REPLACE INTO stages VALUES (?,?,?,?)",
                (stage.job_id, stage.stage_id, stage.position, stage.model_dump_json()),
            )

    def jobs(self) -> list[str]:
        with self._connect() as db:
            return [x[0] for x in db.execute("SELECT DISTINCT job FROM stages ORDER BY job")]

    def path(self, p: Product) -> Path:
        if not p.file_path:
            raise ViewerError("Для продукту не задано шлях.")
        rel = Path(p.file_path)
        win = PureWindowsPath(p.file_path)
        if (
            rel.is_absolute()
            or win.anchor
            or ".." in win.parts
            or ":" in p.file_path
            or "\x00" in p.file_path
        ):
            raise ViewerError("Дозволено лише відносні шляхи робочої теки.")
        try:
            path = (self.root / rel).resolve()
        except (OSError, RuntimeError, ValueError) as exc:
            raise ViewerError("Неприпустимий шлях продукту.") from exc
        if not path.is_relative_to(self.root) or path == self.db:
            raise ViewerError("Файл поза каталогом результатів.")
        if path.suffix.lower() not in ((".tif", ".tiff") if p.kind == "raster" else (".json",)):
            raise ViewerError("Непідтримуваний формат файлу продукту.")
        return path

    @staticmethod
    def _find(db: sqlite3.Connection, job: str, key: str) -> Entry | None:
        row = db.execute(
            "SELECT data,rev,stamp,geo FROM products WHERE job=? AND id=?", (job, key)
        ).fetchone()
        return _entry(row) if row else None

    def _put(
        self,
        p: Product,
        stamp: str | None = None,
        geometry: dict | None = None,
        expected: int | None = None,
    ) -> Entry:
        with self._connect(True) as db:
            old = self._find(db, p.job_id, p.product_id)
            if expected is not None and (old.revision if old else 0) != expected:
                raise ViewerError("Уже опубліковано новішу версію продукту.", 409)
            if old and old.product.stage_id != p.stage_id:
                raise ViewerError("product_id вже належить іншому етапу.", 409)
            if not old:
                n = db.execute("SELECT count(*) FROM products WHERE job=?", (p.job_id,)).fetchone()[
                    0
                ]
                if n >= self.limits.max_products:
                    raise ViewerError("Перевищено ліміт продуктів для завдання.", 413)
            # Bound the complete manifest before deserializing it into Python or the DOM.
            payload = p.model_dump_json()
            geom = json.dumps(geometry or {}, allow_nan=False)
            total = db.execute(
                """SELECT coalesce(sum(length(cast(data AS blob))+length(cast(geo AS blob))),0)
                   FROM products WHERE job=? AND id<>?""",
                (p.job_id, p.product_id),
            ).fetchone()[0]
            if total + len(payload.encode()) + len(geom.encode()) > self.limits.max_manifest_bytes:
                raise ViewerError("Перевищено бюджет описів продуктів. Скоротіть метадані.", 413)
            rev = old.revision + 1 if old else 1
            db.execute(
                "INSERT OR IGNORE INTO stages VALUES (?,?,?,?)",
                (
                    p.job_id,
                    p.stage_id,
                    0,
                    Stage(job_id=p.job_id, stage_id=p.stage_id, title=p.stage_id).model_dump_json(),
                ),
            )
            db.execute(
                "INSERT OR REPLACE INTO products VALUES (?,?,?,?,?,?,?)",
                (p.job_id, p.product_id, p.stage_id, payload, rev, stamp, geom),
            )
            return Entry(p, rev, stamp, geometry or {})

    def announce(self, p: Product) -> Entry:
        """Register a reservation, a producer in progress or a producer failure."""
        if p.availability == "available":
            raise ViewerError("Для готового файлу викликайте publish().")
        if p.availability == "error" and not p.reason:
            raise ViewerError("Опишіть причину помилки.")
        if p.file_path:
            self.path(p)
        return self._put(p)

    def fail(self, p: Product, reason: str) -> Entry:
        return self.announce(
            p.model_copy(update={"availability": "error", "reason": reason[:1024]})
        )

    def get(self, job: str, key: str, revision: int | None = None) -> Entry:
        with self._connect() as db:
            entry = self._find(db, job, key)
        if not entry:
            raise ViewerError("Продукт не зареєстровано.", 404)
        if revision is not None and revision != entry.revision:
            raise ViewerError("Версія продукту змінилася. Оновіть перегляд.", 409)
        if entry.product.availability != "available":
            raise ViewerError(entry.product.reason or "Результат ще не готовий.", 409)
        self.verify(entry)
        if entry.product.kind == "points":
            with self._connect() as db:
                bg = self._find(db, job, entry.product.metadata["background_id"])
            if (
                not bg
                or bg.revision != entry.geometry["background_revision"]
                or bg.product.kind != "raster"
                or bg.product.availability != "available"
            ):
                raise ViewerError("Фоновий растр не збігається з версією PS.", 409)
            self.verify(bg)
        return entry

    def verify(self, entry: Entry) -> Path:
        path = self.path(entry.product)
        if entry.product.kind == "raster" and any(
            path.with_name(path.name + suffix).exists() for suffix in (".msk", ".aux.xml")
        ):
            raise ViewerError(
                "Виявлено зовнішню маску або метадані. Потрібен самодостатній TIFF.", 409
            )
        if _stamp(path) != entry.stamp:
            raise ViewerError("Файл змінено після публікації. Потрібна повторна публікація.", 409)
        return path

    def _check_background(self, p: Product, data: dict) -> dict:
        bg_id = p.metadata.get("background_id")
        if not isinstance(bg_id, str) or not bg_id:
            raise ViewerError("Для PS потрібен ідентифікатор фонового растра background_id.")
        bg = self.get(p.job_id, bg_id)
        if (
            bg.product.kind != "raster"
            or bg.product.metadata.get("grid_id") != p.metadata["grid_id"]
            or any(data[k] != bg.geometry[k] for k in ("width", "height"))
        ):
            raise ViewerError("Геометрія PS не збігається з фоновим растром.")
        if bg.geometry.get("signal_count") != 1:
            raise ViewerError("Укажіть одноканальний фон PS без неоднозначності дати.")
        if "transform" in p.metadata and p.metadata["transform"] != bg.geometry.get("transform"):
            raise ViewerError("Афінне перетворення PS не відповідає фону.")
        if p.crs is not None and p.crs != bg.geometry.get("crs"):
            raise ViewerError("CRS точок не збігається з CRS фону.")
        return {**bg.geometry, "background_revision": bg.revision}

    def publish(self, p: Product) -> Entry:
        """After the worker closes an immutable file, validate then atomically publish it.

        Validation is performed outside the SQLite write transaction. A concurrent
        producer changing this product invalidates our attempted publication.
        """
        path = self.path(p)
        with self._connect() as db:
            previous = self._find(db, p.job_id, p.product_id)
        expected = previous.revision if previous else 0
        try:
            check_metadata(p)
            before = _stamp(path)
            geo = {}
            if p.kind == "raster":
                geo = inspect_raster(path, p, self.limits)
            else:
                data = load_vector(path, p, self.limits)
                if p.kind == "points":
                    geo = self._check_background(p, data)
            if before != _stamp(path) or self.path(p) != path:
                raise ViewerError("Під час перевірки файл змінився.", 409)
        except ViewerError as exc:
            self._put(
                p.model_copy(update={"availability": "error", "reason": str(exc)[:1024]}),
                expected=expected,
            )
            raise
        return self._put(
            p.model_copy(update={"availability": "available", "reason": None}),
            before,
            geo,
            expected=expected,
        )

    def snapshot(self, job: str) -> dict:
        with self._connect() as db:
            count, total = db.execute(
                """SELECT count(*),coalesce(sum(length(cast(data AS blob))+length(cast(geo AS blob))),0)
                   FROM products WHERE job=?""",
                (job,),
            ).fetchone()
            if count > self.limits.max_products or total > self.limits.max_manifest_bytes:
                raise ViewerError("Маніфест завдання перевищує ліміти цього переглядача.", 413)
            stages = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT data FROM stages WHERE job=? ORDER BY position,id", (job,)
                )
            ]
            entries = [
                _entry(r)
                for r in db.execute(
                    "SELECT data,rev,stamp,geo FROM products WHERE job=? ORDER BY rowid", (job,)
                )
            ]
        if not stages:
            raise ViewerError("Завдання не зареєстровано в переглядачі.", 404)
        products = []
        for entry in entries:
            d = entry.as_dict()
            if d["availability"] == "available":
                try:
                    self.verify(entry)
                except ViewerError as exc:
                    d.update(availability="error", reason=str(exc))
            products.append(d)
        indexed = {p["product_id"]: p for p in products}
        for p in products:
            if p["kind"] == "points" and p["availability"] == "available":
                bg = indexed.get(p["metadata"]["background_id"])
                if (
                    not bg
                    or bg["availability"] != "available"
                    or bg["revision"] != p["geometry"]["background_revision"]
                ):
                    p.update(
                        availability="error",
                        reason="Фоновий растр недоступний або змінений. Повторно опублікуйте шар PS.",
                    )
        return {"job_id": job, "stages": stages, "products": products}
