"""Mount the read-only result viewer inside the authenticated desktop origin."""
from __future__ import annotations

import threading
from pathlib import Path, PureWindowsPath
import tempfile
import uuid

from fastapi.responses import JSONResponse
from .desktop_jobs import file_identity, read_json, sha256_file
from .path_safety import is_junction


class DesktopViewer:
    """Initialize optional raster dependencies only when the viewer is requested."""

    def __init__(self, root):
        self.root = root
        self._lock = threading.Lock()
        self._app = self._catalog = None

    def catalog(self):
        with self._lock:
            if self._catalog is None:
                from sarvex_viewer import Catalog
                self._catalog = Catalog(self.root)
            return self._catalog

    async def __call__(self, scope, receive, send):
        try:
            catalog = self.catalog()
            with self._lock:
                if self._app is None:
                    from sarvex_viewer import create_app
                    self._app = create_app(catalog)
        except ImportError:
            response = JSONResponse({"detail": "Для перегляду потрібні залежності Desktop (Rasterio, Pillow)."},
                                    status_code=503)
            return await response(scope, receive, send)
        return await self._app(scope, receive, send)


def import_viewer_manifest(value, catalog):
    """Import a local snapshot of the viewer contract into an owned directory."""
    from sarvex_viewer import Catalog, Product, Stage
    if not isinstance(value, str) or not value or "\0" in value:
        raise ValueError("Вкажіть файл маніфесту JSON.")
    manifest_path = Path(value).expanduser().absolute()
    if (str(manifest_path).startswith(("\\\\", "//")) or
            any(p.is_symlink() or is_junction(p) for p in (manifest_path, *manifest_path.parents))
            or manifest_path.suffix.lower() != ".json"):
        raise ValueError("Потрібен локальний маніфест без посилань.")
    manifest = read_json(manifest_path, limit=8 * 1024**2)
    if set(manifest) != {"stages", "products"} or not isinstance(manifest["stages"], list) or not isinstance(manifest["products"], list):
        raise ValueError("Маніфест потребує stages та products.")
    if not 1 <= len(manifest["stages"]) <= 128 or not 1 <= len(manifest["products"]) <= 128:
        raise ValueError("Маніфест має містити до 128 етапів і продуктів.")
    stages = [Stage.model_validate(item) for item in manifest["stages"]]
    products = [Product.model_validate(item) for item in manifest["products"]]
    jobs = {p.job_id for p in products} | {s.job_id for s in stages}
    stage_ids = {s.stage_id for s in stages}
    if (len(jobs) != 1 or len(stage_ids) != len(stages)
            or len({p.product_id for p in products}) != len(products)
            or any(p.stage_id not in stage_ids or p.availability != "available" for p in products)):
        raise ValueError("Імпорт потребує одного завдання з унікальними готовими продуктами.")
    job = uuid.uuid4().hex
    parent = catalog.root / "viewer-imports"
    parent.mkdir(parents=True, exist_ok=True)
    if parent.is_symlink() or is_junction(parent):
        raise ValueError("Каталог імпорту містить посилання.")
    destination = parent / job
    # Validate in an isolated temporary catalogue before exposing any files.
    with tempfile.TemporaryDirectory(prefix=".viewer-import-", dir=parent) as scratch:
        scratch = Path(scratch)
        staged = []
        total = 0
        for index, product in enumerate(products):
            rel = product.file_path or ""
            win = PureWindowsPath(rel)
            if not rel or win.anchor or ".." in win.parts or ":" in rel:
                raise ValueError("Шляхи продуктів мають бути відносними.")
            source = manifest_path.parent.joinpath(*win.parts)
            if any(p.is_symlink() or is_junction(p) for p in (source, *source.parents)):
                raise ValueError("Файл продукту містить посилання.")
            if not source.is_file() or not source.resolve().is_relative_to(manifest_path.parent.resolve()):
                raise ValueError("Файл продукту відсутній або поза каталогом маніфесту.")
            if any(source.with_name(source.name + suffix).exists() for suffix in (".msk", ".aux.xml")):
                raise ValueError("Растр має містити маски та метадані всередині TIFF.")
            total += source.stat().st_size
            if total > 2 * 1024**3:
                raise ValueError("Обсяг імпорту перевищує 2 GiB.")
            name = f"{index:04d}" + (".tif" if product.kind == "raster" else ".json")
            if source.suffix.lower() not in ((".tif", ".tiff") if product.kind == "raster" else (".json",)):
                raise ValueError("Розширення файлу не відповідає типу продукту.")
            target = scratch / name
            identity = file_identity(source)
            with source.open("rb") as src, target.open("xb") as dst:
                remaining = identity[2]
                while remaining:
                    block = src.read(min(1024**2, remaining))
                    if not block:
                        raise ValueError("Файл продукту змінився під час імпорту.")
                    dst.write(block)
                    remaining -= len(block)
            if file_identity(source) != identity:
                raise ValueError("Файл продукту змінився під час імпорту.")
            digest = sha256_file(target)
            if product.metadata.get("sha256", digest) != digest:
                raise ValueError("Контрольна сума продукту не збігається.")
            staged.append(product.model_copy(update={"job_id": job, "file_path": name}))
        check = Catalog(scratch, catalog.limits)
        for stage in stages:
            check.register_stage(stage.model_copy(update={"job_id": job}))
        for product in sorted(staged, key=lambda p: p.kind == "points"):
            check.publish(product)
        destination.mkdir()
        for product in staged:
            (scratch / product.file_path).replace(destination / product.file_path)
        for stage in stages:
            catalog.register_stage(stage.model_copy(update={"job_id": job}))
        for product in sorted(staged, key=lambda p: p.kind == "points"):
            catalog.publish(product.model_copy(update={
                "file_path": (destination / product.file_path).relative_to(catalog.root).as_posix()}))
    return {"url": "/result-viewer/?job=" + job}
