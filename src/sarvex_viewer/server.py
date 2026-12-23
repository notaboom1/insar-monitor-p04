"""Read-only, same-origin application. All blocking work runs in ASGI worker threads."""

from __future__ import annotations

import base64
import hashlib
import sys
import threading
from collections import OrderedDict
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .catalog import Catalog, Entry
from .models import ViewerError
from .raster import Rendered, render, sample
from .vectors import describe_vector, load_vector, sample_vector

WEB = Path(__file__).with_name("web")
_PRODUCT = "/api/jobs/{job}/products/{product_id}"


def _weight(value: Any) -> int:
    """Conservative Python heap estimate. Shared refs can be counted twice."""
    if isinstance(value, Rendered):
        return sys.getsizeof(value) + _weight(value.png) + _weight(value.info)
    if isinstance(value, dict):
        return sys.getsizeof(value) + sum(_weight(k) + _weight(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return sys.getsizeof(value) + sum(map(_weight, value))
    return sys.getsizeof(value)


class _Cache:
    def __init__(self, budget: int):
        self.budget = budget
        self.used = 0
        self.entries: OrderedDict[tuple, tuple[Any, int]] = OrderedDict()
        self.lock = threading.Lock()
        self.stripes = [threading.Lock() for _ in range(31)]

    def load(self, key: tuple, fn: Callable[[], Any]) -> Any:
        with self.stripes[hash(key) % len(self.stripes)]:
            with self.lock:
                if key in self.entries:
                    self.entries.move_to_end(key)
                    return self.entries[key][0]
            value = fn()
            cost = _weight(value) + _weight(key) + 256
            if cost <= self.budget:
                with self.lock:
                    while self.used + cost > self.budget:
                        self.used -= self.entries.popitem(last=False)[1][1]
                    self.entries[key] = (value, cost)
                    self.used += cost
            return value


class _Reader:
    def __init__(self, catalog: Catalog):
        self.catalog = catalog
        self.limits = catalog.limits
        self.cache = _Cache(self.limits.cache_bytes)
        self.gate = threading.BoundedSemaphore(self.limits.workers)

    @contextmanager
    def request(self, job: str, key: str, rev: int | None):
        if not self.gate.acquire(timeout=15):
            raise ViewerError("Усі потоки перегляду зайняті. Спробуйте ще раз.", 503)
        try:
            entry = self.catalog.get(job, key, rev)
            yield entry
            # Do not return results under an obsolete product revision.
            self.catalog.get(job, key, entry.revision)
        finally:
            self.gate.release()

    def cached(self, e: Entry, *key: Any, read: Callable[[], Any]) -> Any:
        p = e.product
        return self.cache.load((p.job_id, p.product_id, e.revision, e.stamp, *key), read)

    def vector(self, e: Entry) -> dict:
        if e.product.kind == "raster":
            raise ViewerError("Для цього шару використовуйте API прев’ю.")
        return self.cached(
            e, "vector", read=lambda: load_vector(self.catalog.verify(e), e.product, self.limits)
        )


def create_app(catalog: Catalog) -> FastAPI:
    """Create an independent loopback app. Never accepts files, commands or new job requests."""
    app = FastAPI(title="SARVEX Viewer", docs_url=None, redoc_url=None, openapi_url=None)
    reader = _Reader(catalog)
    app.state.reader = reader
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
    )

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        origin = request.headers.get("origin")
        try:
            external = bool(origin) and (
                urlsplit(origin).netloc != request.headers.get("host")
                or urlsplit(origin).scheme != request.url.scheme
            )
        except ValueError:
            external = True
        if request.headers.get("sec-fetch-site") == "cross-site" or external:
            return JSONResponse({"detail": "Дозволено тільки локальний перегляд."}, 403)
        result = await call_next(request)
        result.headers.update(
            {
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Cache-Control": "no-store",
                "Content-Security-Policy": (
                    "default-src 'none'; script-src 'self'; style-src 'self'; "
                    "img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; "
                    "object-src 'none'; base-uri 'none'; frame-ancestors 'self'; form-action 'none'"
                ),
            }
        )
        return result

    @app.exception_handler(ViewerError)
    async def handle(request: Request, exc: ViewerError):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @app.get("/")
    def home():
        return FileResponse(WEB / "index.html")

    @app.get("/api/jobs")
    def jobs():
        return JSONResponse({"jobs": catalog.jobs(), "max_preview": catalog.limits.max_preview})

    @app.get("/api/jobs/{job}/products")
    def products(request: Request, job: str):
        response = JSONResponse(catalog.snapshot(job))
        etag = '"' + hashlib.sha256(response.body).hexdigest() + '"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        response.headers["ETag"] = etag
        return response

    @app.get(_PRODUCT + "/preview")
    def preview(
        job: str,
        product_id: str,
        rev: int | None = None,
        band: int = Query(1, ge=1),
        size: int = Query(1200, ge=1),
        format: Literal["json", "png"] = "json",
    ):
        with reader.request(job, product_id, rev) as e:
            p = e.product
            if p.kind != "raster":
                raise ViewerError("Прев’ю доступне для растра. Для JSON використайте /data.")
            side = min(size, reader.limits.max_preview)
            result = reader.cached(
                e,
                "preview",
                side,
                band,
                read=lambda: render(catalog.verify(e), p, reader.limits, side, band),
            )
            if format == "png":
                return Response(result.png, media_type="image/png")
            return JSONResponse(
                {
                    "image_base64": base64.b64encode(result.png).decode("ascii"),
                    "info": result.info,
                    "revision": e.revision,
                }
            )

    @app.get(_PRODUCT + "/data")
    def vector(job: str, product_id: str, rev: int | None = None):
        with reader.request(job, product_id, rev) as e:
            return JSONResponse(describe_vector(reader.vector(e), e.product))

    @app.get(_PRODUCT + "/point")
    @app.get(_PRODUCT + "/series")
    def point(
        job: str,
        product_id: str,
        rev: int | None = None,
        col: int | None = Query(None, ge=0),
        row: int | None = Query(None, ge=0),
        band: int = Query(1, ge=1),
        point_id: str = Query("", max_length=256),
    ):
        with reader.request(job, product_id, rev) as e:
            p = e.product
            if p.kind == "raster":
                if col is None or row is None:
                    raise ViewerError("Вкажіть індекси col і row у вихідному растрі.")
                data = reader.cached(
                    e,
                    "pixel",
                    col,
                    row,
                    band,
                    read=lambda: sample(catalog.verify(e), p, reader.limits, col, row, band),
                )
            else:
                data = sample_vector(reader.vector(e), p, point_id)
            return JSONResponse({**data, "product_id": p.product_id, "revision": e.revision})

    app.mount("/assets", StaticFiles(directory=WEB), name="assets")
    return app
