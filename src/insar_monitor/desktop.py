"""Native desktop profile: loopback UI, local jobs, bundled numerical engines.

The browser displays the UI; all processing happens in an isolated local worker.
No WSL, MATLAB, conda, Docker, MintPy executable or remote service is required.
"""
from __future__ import annotations

import argparse
import hashlib
from contextlib import asynccontextmanager, contextmanager
from datetime import date, datetime, timezone
import importlib.metadata
import json
import math
import os
from pathlib import Path
import re
import secrets
import socket
import sys
import tempfile
import threading
import time
import webbrowser

import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from .desktop_jobs import (LocalJobQueue, QueueUnavailableError, atomic_json, file_identity,
                           owned_product_directory, parse_json, read_json, sha256_file, utc_now)
from .local_projects import LocalProjectStore, project_input_fingerprint, project_summary
from .asf_storage import job_output
from .observation_bundle import (MAX_BUNDLE_EPOCHS, encode_csv, encode_hdf5, encode_json,
                                 encode_xlsx, make_bundle)


def _secure_equal(left, right):
    return isinstance(left, str) and left.isascii() and secrets.compare_digest(left, right)


def _geographic_grid_transform(grid):
    """Return an affine only when its CRS and numeric WGS84 axes are explicit."""
    if (not isinstance(grid, dict) or grid.get("kind") != "geographic"
            or grid.get("coordinate_reference") != "EPSG:4326"):
        return None
    keys = ("west", "north", "x_step", "y_step")
    values = [grid.get(key) for key in keys]
    if any(not isinstance(value, (int, float)) or isinstance(value, bool)
           or not math.isfinite(float(value)) for value in values):
        return None
    west, north, x_step, y_step = map(float, values)
    if x_step == 0 or y_step == 0:
        return None
    return dict(zip(keys, (west, north, x_step, y_step)))


def _distribution_version(name):
    """Return an installed distribution version, or None for an optional dependency."""
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


class _LocalBoundary:
    """Bound actual ASGI request bytes before FastAPI parses a JSON body."""
    def __init__(self, app, *, authority, origin, session):
        self.app, self.authority, self.origin, self.session = app, authority, origin, session

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        async def protected_send(message):
            if message["type"] == "http.response.start":
                message = dict(message)
                headers = list(message.get("headers", []))
                headers.extend((key.encode(), value.encode()) for key, value in {
                    "cache-control": "no-store", "referrer-policy": "no-referrer",
                    "x-content-type-options": "nosniff", "x-frame-options": "DENY",
                    "content-security-policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: https://tile.openstreetmap.org; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"}.items())
                message["headers"] = headers
            await send(message)
        async def refuse(status, detail):
            await JSONResponse({"detail": detail}, status_code=status)(scope, receive, protected_send)
        request = Request(scope)
        raw = scope.get("headers", [])
        if (len([1 for name, _ in raw if name.lower() == b"host"]) != 1
                or request.headers.get("host") != self.authority or request.client is None
                or request.client.host not in ("127.0.0.1", "::1")):
            return await refuse(403, "Local desktop origin required")
        if (request.headers.get("origin") not in (None, self.origin)
                or len([1 for name, _ in raw if name.lower() == b"origin"]) > 1
                or (scope["path"] != "/bootstrap" and request.headers.get("sec-fetch-site") == "cross-site")):
            return await refuse(403, "Cross-origin request refused")
        if scope["path"] != "/bootstrap" and not _secure_equal(request.cookies.get("insar_session", ""), self.session):
            return await refuse(401, "Open the desktop launcher to start a session")
        if request.method not in ("GET", "HEAD"):
            if request.headers.get("x-insar-request") != "1":
                return await refuse(403, "Desktop request header required")
            lengths = [value.decode("ascii", errors="replace") for name, value in raw if name.lower() == b"content-length"]
            if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit() or request.headers.get("transfer-encoding"):
                return await refuse(411, "One bounded Content-Length is required")
            # Catalogue snapshots and prepared plans can contain many footprints.
            # Keep the larger allowance confined to their authenticated endpoints.
            project_update = (request.method == "PUT" and
                              re.fullmatch(r"/api/projects/[0-9a-f]{32}", scope["path"]) is not None)
            plan_request = request.method == "POST" and scope["path"] in {
                "/api/asf-stacks/preflight", "/api/asf-stacks",
                "/api/asf-bursts/preflight", "/api/asf-bursts",
            }
            large_body = project_update or plan_request
            body_limit = 16 * 1024**2 if large_body else 1024**2
            limit_message = "Request exceeds 16 MiB" if large_body else "Request exceeds 1 MiB"
            if len(lengths[0]) > 10 or int(lengths[0]) > body_limit:
                return await refuse(413, limit_message)
            declared, total, chunks = int(lengths[0]), 0, []
            while True:
                message = await receive()
                if message["type"] != "http.request":
                    return await refuse(400, "Incomplete request body")
                chunk = message.get("body", b"")
                total += len(chunk)
                if total > body_limit:
                    return await refuse(413, limit_message)
                if total > declared:
                    return await refuse(400, "Content-Length disagrees with request bytes")
                chunks.append(chunk)
                if not message.get("more_body", False):
                    break
            if total != declared:
                return await refuse(400, "Content-Length disagrees with request bytes")
            body = b"".join(chunks)
            if body:
                if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
                    return await refuse(415, "Use application/json")
                try:
                    parse_json(body, body_limit)
                except ValueError as exc:
                    return await refuse(400, str(exc))
            delivered = False
            async def replay():
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()
            return await self.app(scope, replay, protected_send)
        if request.headers.get("content-length") not in (None, "0") or request.headers.get("transfer-encoding"):
            return await refuse(400, "GET/HEAD requests must not carry a body")
        return await self.app(scope, receive, protected_send)


def _json_safe(value):
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_safe(v) for v in value]
    if isinstance(value, np.ndarray):
        return _json_safe(value.tolist())
    if isinstance(value, np.generic):
        return _json_safe(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _asf_single_burst_io_status():
    try:
        from .safe_validation import require_io_dependencies
        require_io_dependencies()
    except RuntimeError as exc:
        return {"available": False, "status": "SINGLE_BURST_VALIDATION_RUNTIME_MISSING",
                "reason": str(exc)}
    return {"available": True, "status": "SINGLE_BURST_SAFE_VALIDATION_AVAILABLE"}


def default_data_directory():
    # An explicit location keeps large desktop jobs and ASF caches on the same volume.
    configured = os.environ.get("SARVEX_DATA_DIRECTORY")
    if configured is not None:
        path = Path(configured).expanduser()
        if not configured.strip() or not path.is_absolute():
            raise ValueError("SARVEX_DATA_DIRECTORY must be an absolute path")
        return path

    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "InSARMonitorDesktop"
    return Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local/share"))) / "insar-monitor-desktop"


@contextmanager
def _desktop_streams(data_directory):
    """pythonw.exe may expose no console streams; retain existing host streams."""
    missing = [name for name in ("stdout", "stderr") if getattr(sys, name) is None]
    if not missing:
        yield
        return
    selected = os.environ.get("INSAR_MONITOR_DESKTOP_LOG")
    path = Path(selected) if selected else Path(data_directory) / "logs" / "desktop.log"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink():
        raise ValueError("Desktop log cannot be a symbolic link")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0), 0o600)
    stream = os.fdopen(fd, "a", encoding="utf-8", buffering=1)
    for name in missing:
        setattr(sys, name, stream)
    try:
        yield
    finally:
        for name in missing:
            if getattr(sys, name) is stream:
                setattr(sys, name, None)
        stream.close()


def _verify_ps_product(directory, expected_hash, receipt_name="run_state.json"):
    """Verify every dataset the desktop reads, including formal uncertainty."""
    if receipt_name not in ("run_state.json", "tiled_run_state.json"):
        raise ValueError("Unsupported PS engine receipt")
    receipt = read_json(directory / receipt_name)
    expected = receipt.get("artifacts", {}).get("result_h5", {})
    if (receipt.get("status") != "COMPLETED" or expected.get("filename") != "result.h5"
            or expected.get("sha256") != expected_hash):
        raise ValueError("PS result does not match its completed receipt")
    from .processing.native_sbas_workflow import _checked_output_dataset
    import h5py
    with h5py.File(directory / "result.h5", "r") as handle:
        raw = handle.attrs.get("manifest_json")
        if not isinstance(raw, (str, bytes)):
            raise ValueError("PS result manifest is missing")
        metadata = parse_json(raw)
        if (metadata.get("schema") != "psinsar.result/1" or metadata.get("engine") != "psinsar"
                or metadata.get("processing_status") != "COMPLETED"
                or metadata.get("scientific_status") != "NOT_INDEPENDENTLY_VALIDATED"
                or metadata.get("stamps_parity") != "NOT_ESTABLISHED"
                or metadata.get("phase_convention") != "secondary_minus_reference"
                or metadata.get("los_positive") != "towards_satellite"
                or metadata.get("displacement_units") != "mm" or metadata.get("velocity_units") != "mm/year"
                or metadata.get("coordinates_units") != "m"):
            raise ValueError("PS result metadata or units disagree with the viewer contract")
        n, t = metadata.get("selected_point_count"), metadata.get("epoch_count")
        if type(n) is not int or type(t) is not int or n < 3 or t < 4 or t * 128 > 16 * 1024**2:
            raise ValueError("PS result shape or trajectory preview byte budget is invalid")
        for name, shape, kinds in (("xy_m", (n, 2), "f"), ("point_ids", (n,), "iu"),
                ("velocity_mm_year", (n,), "f"), ("velocity_std_mm_year", (n,), "f"),
                ("dates", (t,), "S"), ("displacement_mm", (n, t), "f")):
            ds = _checked_output_dataset(handle, name, shape, kinds)
            if ds.chunks is not None and math.prod(ds.chunks) * ds.dtype.itemsize > 128 * 1024**2:
                raise ValueError("PS result chunk exceeds the preview memory budget")
        labels = [v.decode("ascii") for v in handle["dates"][:]]
        if any(date.fromisoformat(v).isoformat() != v for v in labels) or any(a >= b for a, b in zip(labels, labels[1:])):
            raise ValueError("PS result dates must be unique increasing UTC calendar dates")
        reference = metadata.get("reference_epoch")
        if type(reference) is not int or not 0 <= reference < t or metadata.get("reference_date") != labels[reference]:
            raise ValueError("PS reference epoch disagrees with result dates")
    return metadata


def create_desktop_app(data_directory, *, bootstrap_token, origin="http://127.0.0.1:8765"):
    if not isinstance(bootstrap_token, str) or not bootstrap_token.isascii() or len(bootstrap_token) < 24:
        raise ValueError("A strong per-launch bootstrap token is required")
    from urllib.parse import urlsplit
    parsed = urlsplit(origin)
    if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.path or parsed.query
            or parsed.fragment or parsed.username or parsed.password or parsed.port is None or not 1 <= parsed.port <= 65535):
        raise ValueError("The desktop server must use the IPv4 loopback origin")
    authority = parsed.netloc
    session = secrets.token_urlsafe(32)
    bootstrap_used = [False]
    bootstrap_lock = threading.Lock()
    queue = LocalJobQueue(Path(data_directory) / "jobs")
    project_store = LocalProjectStore(data_directory)
    queue.project_directory = lambda project_id: project_store.get(project_id)[1]
    from .asf_cart import CartStore
    cart_store = CartStore()
    from .credential_store import CredentialVault, validate_secret
    credentials = CredentialVault()
    credential_checks = {"earthdata": None, "earthdata_asf": None,
                         "earthdata_asf_status": "NOT_CHECKED"}
    queue.credential_provider = lambda: credentials.get("earthdata")
    queue.login_provider = lambda: credentials.get("earthdata_login")
    verified_cache = {}
    cache_lock = threading.Lock()
    export_lock = threading.Lock()
    export_tasks = {}
    export_directory = tempfile.TemporaryDirectory(prefix="sarvex-export-")

    @asynccontextmanager
    async def lifespan(app):
        queue.start()
        app.state.iw_supervisor.start()
        try:
            yield
        finally:
            app.state.aoi_submissions.close()
            app.state.iw_supervisor.close()
            with export_lock:
                tasks = list(export_tasks.values())
            for task in tasks:
                task["cancel"].set()
            for task in tasks:
                task["thread"].join()
            export_directory.cleanup()
            queue.close()

    app = FastAPI(title="SARVEX InSAR Desktop", version="0.3.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.queue = queue
    app.state.project_store = project_store
    app.state.credential_vault = credentials
    app.state.request_shutdown = lambda: None

    app.add_middleware(_LocalBoundary, authority=authority, origin=origin, session=session)

    @app.exception_handler(ValueError)
    async def invalid_input(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(OSError)
    async def file_error(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(QueueUnavailableError)
    async def queue_error(request, exc):
        return JSONResponse({"detail": str(exc), "queue_status": queue.health()}, status_code=503)

    @app.get("/bootstrap")
    def bootstrap(token: str = ""):
        with bootstrap_lock:
            if bootstrap_used[0] or not _secure_equal(token, bootstrap_token):
                raise HTTPException(401, "Invalid or consumed launch token")
            bootstrap_used[0] = True
        response = RedirectResponse("/", status_code=303)
        response.set_cookie("insar_session", session, httponly=True, samesite="strict", path="/")
        return response

    web = Path(__file__).parent / "desktop_web"
    app.mount("/assets", StaticFiles(directory=web), name="desktop-assets")
    from .desktop_viewer import DesktopViewer
    viewer = DesktopViewer(Path(data_directory))
    app.mount("/result-viewer", viewer, name="result-viewer")

    @app.get("/")
    def index():
        return FileResponse(web / "index.html")

    def project_payload(project_id):
        try:
            manifest, directory = project_store.get(project_id)
        except KeyError as exc:
            raise HTTPException(404, "Unknown project") from exc
        except FileNotFoundError as exc:
            raise HTTPException(409, str(exc)) from exc
        jobs = queue.list()
        related = [item for item in jobs if item.get("id") in manifest.get("run_ids", [])
                   or item.get("project_id") == project_id]
        summary = project_summary(manifest, related)
        summary["path"] = str(directory)
        return {"project": manifest, "summary": summary, "runs": related}

    def require_project(project_id):
        try:
            return project_store.get(project_id)
        except KeyError as exc:
            raise HTTPException(404, "Unknown project") from exc
        except FileNotFoundError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/projects")
    def list_projects():
        return {"projects": project_store.list(queue.list())}

    @app.post("/api/projects", status_code=201)
    def create_project(body: dict):
        if set(body) != {"name", "parent_directory"}:
            raise ValueError("Supply exactly a project name and parent directory")
        manifest = project_store.create(body["name"], body["parent_directory"])
        return project_payload(manifest["id"])

    @app.post("/api/projects/open")
    def open_project(body: dict):
        if set(body) != {"path"} or not isinstance(body.get("path"), str):
            raise ValueError("Select a SARVEX project folder")
        try:
            manifest = project_store.open_path(body["path"])
        except (OSError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return project_payload(manifest["id"])

    @app.get("/api/projects/{project_id}")
    def get_project(project_id: str):
        return project_payload(project_id)

    @app.get("/api/projects/{project_id}/sar-inputs")
    def get_project_sar_inputs(project_id: str):
        from .project_sar_inputs import project_inputs
        manifest, directory = require_project(project_id)
        related = [r for r in queue.list() if r.get("project_id") == project_id
                   or r.get("id") in manifest.get("run_ids", [])]
        result = project_inputs(queue, related, directory)
        search = manifest.get("search_request") or {}
        result["preferred_polarization"] = search.get("slc_polarization") or search.get("polarization")
        result["preferred_swaths"] = search.get("subswaths") or []
        result["unpacking"] = [r["id"] for r in related if r.get("kind") == "asf_unpack"
                               and r.get("state") in {"QUEUED", "RUNNING"}]
        return result

    @app.post("/api/projects/{project_id}/sar-inputs/unpack", status_code=201)
    def unpack_project_safe(project_id: str, body: dict):
        manifest, _ = require_project(project_id)
        if set(body) != {"source_job_id", "confirm"} or body.get("confirm") is not True:
            raise ValueError("Confirm local SAFE unpacking")
        source_id = body.get("source_job_id")
        record = get_job(source_id)
        if record.get("project_id") != project_id and source_id not in manifest.get("run_ids", []):
            raise HTTPException(403, "The download does not belong to this project")
        for existing in queue.list():
            if (existing.get("kind") == "asf_unpack" and existing.get("state") in {"QUEUED", "RUNNING", "COMPLETED"}
                    and existing.get("project_id") == project_id
                    and queue.request(existing["id"]).get("source_job_id") == source_id):
                raise HTTPException(409, "Цей SAFE вже підготовлено або він у черзі.")
        created = queue.submit_asf_unpack(source_id, project_id=project_id)
        try:
            project_store.add_run(project_id, created["id"])
        except (OSError, ValueError, KeyError):
            pass
        return created

    @app.put("/api/projects/{project_id}")
    def update_project(project_id: str, body: dict):
        if set(body) != {"revision", "updates"}:
            raise ValueError("Supply the loaded revision and project updates")
        from .local_projects import ProjectConflict
        try:
            project_store.update(project_id, body["revision"], body["updates"])
        except ProjectConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        return project_payload(project_id)

    @app.get("/api/settings/credentials")
    def credential_status():
        earthdata = credentials.status("earthdata")
        from .multiburst_runner import asf_runtime_status
        assembler = asf_runtime_status()
        return {"earthdata": {**earthdata, "login": credentials.status("earthdata_login"),
                              "last_successful_check_utc": credential_checks["earthdata"],
                              "asf_session_status": credential_checks["earthdata_asf_status"],
                              "last_successful_asf_session_check_utc": credential_checks["earthdata_asf"]},
                "asf_components": {"downloader": {"available": True,
                    "status": "BUNDLED_BURST_DOWNLOADER"},
                    "single_burst_safe": _asf_single_burst_io_status(), "assembler": assembler},
                "browser_oauth": {"available": False,
                    "reason": "Earthdata application client registration and redirect URI are not configured in this build."}}

    @app.post("/api/settings/earthdata/test")
    def test_earthdata(body: dict):
        if set(body) != {"token"}:
            raise ValueError("Supply exactly one Earthdata token for the connection check")
        token = validate_secret(body["token"])
        from .desktop_services import UpstreamServiceError, test_earthdata_token
        try:
            result = test_earthdata_token(token)
        except UpstreamServiceError as exc:
            raise HTTPException(exc.status_code, {"code": exc.code, "message": str(exc)}) from exc
        if result["status"] == "EARTHDATA_TOKEN_VALID":
            credential_checks["earthdata"] = utc_now()
        asf_result = result["asf_session"]
        credential_checks["earthdata_asf_status"] = asf_result["status"]
        credential_checks["earthdata_asf"] = (utc_now()
            if asf_result["status"] == "ASF_SESSION_ESTABLISHED" else None)
        return result

    @app.post("/api/settings/earthdata/connect")
    def connect_earthdata(body: dict):
        if credentials.status("earthdata_login")["configured"]:
            raise HTTPException(409, "Спочатку від’єднайте Earthdata Login, щоб перейти на токен.")
        if set(body) != {"token", "persistence"} or body.get("persistence") not in {"session", "computer"}:
            raise ValueError("Supply an Earthdata token and choose session-only or protected computer storage")
        token = validate_secret(body["token"])
        from .desktop_services import UpstreamServiceError, test_earthdata_token
        try:
            result = test_earthdata_token(token)
            if result["status"] == "CHECK_UNAVAILABLE":
                raise HTTPException(503, {"code": "ASF_UNAVAILABLE",
                                          "message": "Не вдалося завершити перевірку ASF. Для SLC bursts скористайтеся входом Earthdata Login."})
            if result["status"] != "EARTHDATA_TOKEN_VALID":
                reason = result.get("asf_session", {}).get("reason_code")
                message = ("Для SLC bursts увійдіть через Earthdata Login у цьому вікні."
                           if reason in {"TOKEN_BOOTSTRAP_REQUIRES_LOGIN", "ASF_SESSION_COOKIE_MISSING"}
                           else "ASF could not establish a session with this Earthdata token")
                raise HTTPException(422, {"code": "EARTHDATA_TOKEN_REJECTED", "message": message})
            credentials.set("earthdata", token, persist=body["persistence"] == "computer")
        except HTTPException:
            raise
        except UpstreamServiceError as exc:
            raise HTTPException(exc.status_code, {"code": exc.code, "message": str(exc)}) from exc
        except RuntimeError as exc:
            raise HTTPException(501, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(503, "Windows Credential Manager could not save this credential") from exc
        credential_checks["earthdata"] = utc_now()
        credential_checks["earthdata_asf"] = utc_now()
        credential_checks["earthdata_asf_status"] = "ASF_SESSION_ESTABLISHED"
        return {"status": result["status"], "credential": credentials.status("earthdata"),
                "asf_session_status": "ASF_SESSION_ESTABLISHED",
                "warning": "ASF established a session without downloading a burst. This does not verify product access or a complete SLC download."}

    @app.post("/api/settings/earthdata/login")
    def connect_earthdata_login(body: dict):
        from .credential_store import encode_earthdata_login
        from .desktop_services import test_asf_login_authentication
        if set(body) != {"username", "password", "persistence"} or body["persistence"] not in {"session", "computer"}:
            raise ValueError("Supply Earthdata Login credentials and storage choice")
        encoded = encode_earthdata_login(body["username"], body["password"])
        result = test_asf_login_authentication(body["username"], body["password"])
        if result["status"] != "ASF_SESSION_ESTABLISHED":
            code = result.get("reason_code", "ASF_CHECK_FAILED")
            raise HTTPException(503 if result["status"] == "ASF_UNAVAILABLE" else 422,
                                {"code": code, "message": "Не вдалося створити ASF-сесію через Earthdata Login. Перевірте вхід і доступ ASF."})
        try:
            credentials.set("earthdata_login", encoded, persist=body["persistence"] == "computer")
        except RuntimeError as exc:
            raise HTTPException(501, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(503, "Windows Credential Manager could not save this credential") from exc
        credential_checks["earthdata"] = utc_now()
        credential_checks["earthdata_asf"] = utc_now()
        credential_checks["earthdata_asf_status"] = "ASF_SESSION_ESTABLISHED"
        return {"status": "ASF_SESSION_ESTABLISHED"}

    @app.post("/api/settings/earthdata/disconnect")
    def disconnect_earthdata():
        try:
            credentials.delete("earthdata")
            credentials.delete("earthdata_login")
        except OSError as exc:
            raise HTTPException(503, "Windows Credential Manager could not remove this credential") from exc
        credential_checks["earthdata"] = None
        credential_checks["earthdata_asf"] = None
        credential_checks["earthdata_asf_status"] = "NOT_CHECKED"
        return {"status": "DISCONNECTED", "credential": credentials.status("earthdata")}

    @app.get("/api/basemap/tile/{year}/{level}/{row}/{column}")
    def basemap_tile(year: int, level: int, row: int, column: int):
        from .desktop_services import UpstreamServiceError
        from .desktop_imagery import imagery_tile
        try:
            payload = imagery_tile(year, level, row, column)
        except UpstreamServiceError as exc:
            raise HTTPException(exc.status_code, {"code": exc.code, "message": str(exc)}) from exc
        from fastapi.responses import Response
        return Response(payload, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    def desktop_examples():
        from .resources import fernandina_fixture_directory
        example = fernandina_fixture_directory() / "crop.h5"
        return [{"id": "fernandina", "label": "Fernandina · справжні дані", "input": str(example.resolve()),
                 "input_format": "native", "reference_pixel": [16, 16], "reference_epoch": "2014-12-13",
                 "uncertainty_mode": "residual_iid", "coherence_min": .3}]

    @app.get("/api/desktop-status")
    def desktop_status():
        # The full capabilities endpoint fingerprints the processing engines.
        # The workspace can start before that expensive inspection is requested.
        from .multiburst_runner import asf_runtime_status
        return {"jobs_directory": str(queue.root), "queue_status": queue.health(),
                "examples": desktop_examples(), "asf_stack_assembly": {"runtime": asf_runtime_status()}}

    @app.get("/api/capabilities")
    def capabilities():
        from isce2_s1._native import backend_info
        from psinsar.native import native_status
        examples = desktop_examples()
        from .processing.native_sbas_workflow import ENGINE_VERSION
        from .processing.isce2_scene_embedded import installed_scene_build_digest
        from .multiburst_runner import asf_runtime_status
        versions = {name: _distribution_version(name) for name in ("numpy", "scipy", "h5py", "pyTMD")}
        tide_available = versions["pyTMD"] == "3.1.0"
        corrections = ["troposphere", "ionosphere", "dem_error", "orbital_ramp"]
        if tide_available:
            corrections.append("solid_earth_tide")
        return {"profile": "local_desktop", "version": "0.2.0", "queue": "one_local_worker", "queue_status": queue.health(),
            "examples": examples,
            "engines": {"sbas": ENGINE_VERSION, "sentinel1": backend_info(), "ps": native_status()},
            "scene_preparation": {"engine_build_digest": installed_scene_build_digest(),
                "required_manifest_field": "engine.build_digest"},
            "asf_stack_assembly": {"provider": "ASF", "assembler": "pinned offline burst2safe local2safe",
                "runtime": asf_runtime_status(), "download_requires_explicit_confirmation": True,
                "scientific_readiness": "NOT_VALIDATED"},
            "asf_single_burst_download": {"provider": "ASF", **_asf_single_burst_io_status(),
                "download_requires_explicit_confirmation": True,
                "scope": "ONE_BURST_ONLY_NOT_COMPLETE_EPOCH_OR_STACK",
                "scientific_readiness": "NOT_VALIDATED"},
            "jobs_directory": str(queue.root), "scientific_readiness": "NOT_VALIDATED",
            "corrections": corrections,
            "correction_backends": {"solid_earth_tide": {"package": "pyTMD", "required_version": "3.1.0",
                                      "installed_version": versions["pyTMD"], "available": tide_available}},
            "versions": versions}

    @app.get("/api/files")
    def files(directory: str = "", projects_only: bool = False):
        from .local_projects import PROJECT_FILENAME, _is_junction
        path = Path(directory or Path.home()).expanduser().resolve(strict=True)
        if not path.is_dir():
            path = path.parent
        entries = []
        for entry in path.iterdir():
            if entry.name.startswith("."):
                continue
            if len(entries) >= 2000:
                break
            try:
                is_directory = entry.is_dir()
                if is_directory or entry.suffix.lower() in (".h5", ".hdf5", ".npz", ".json", ".geojson", ".mbtiles", ".npy", ".tif", ".tiff", ".eof", ".zip", ".safe", ".mat", ".csv"):
                    item = {"name": entry.name, "path": str(entry), "directory": is_directory,
                            "bytes": None if is_directory else entry.stat().st_size}
                    if projects_only:
                        if entry.is_symlink() or _is_junction(entry):
                            continue
                        if not is_directory and entry.name.casefold() != PROJECT_FILENAME.casefold():
                            continue
                        marker = entry / PROJECT_FILENAME if is_directory else entry
                        item["is_project"] = (marker.is_file() and not marker.is_symlink()
                                              and not _is_junction(marker))
                    entries.append(item)
            except OSError:
                continue
        drives = [str(Path(f"{c}:/")) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.name == "nt" and Path(f"{c}:/").exists()]
        return {"directory": str(path), "parent": str(path.parent), "drives": drives,
                "entries": sorted(entries, key=lambda e: (not e["directory"], e["name"].casefold()))}

    @app.post("/api/inspect")
    def inspect(body: dict):
        if not isinstance(body.get("input"), str) or not body["input"]:
            raise ValueError("A local input file path is required")
        kind = body.get("kind", "sbas")
        if kind == "ps":
            from .processing.native_pipeline import _input_path
            from .desktop_guidance import ps_parameter_guidance
            input_path = _input_path(body["input"])
            guidance = ps_parameter_guidance(input_path)
            facts = guidance["facts"]
            return {"shape": [facts["point_count"], facts["epoch_count"]],
                    "dates": [], "time_basis": "UTC_DATE", "guidance": guidance}
        if kind != "sbas":
            raise ValueError("Header inspection accepts prepared PS or native/MintPy SBAS inputs")
        from .processing.native_sbas_io import StackReader
        with StackReader(body["input"], input_format=body.get("input_format", "native")) as reader:
            from .desktop_guidance import sbas_parameter_guidance
            return {"shape": list(reader.shape), "dates": list(reader.dates), "time_basis": reader.time_basis,
                "components": reader.has_components, "coherence": reader.has_coherence,
                "valid_mask": reader.has_valid_mask,
                "uncertainty": reader.uncertainty_type,
                "uncertainty_reference_pixel": reader.uncertainty_reference_pixel,
                "wavelength_m": reader.wavelength_m, "metadata": reader.metadata,
                "guidance": sbas_parameter_guidance(reader)}

    @app.post("/api/preflight")
    def preflight(body: dict):
        if set(body) != {"specification"}:
            raise ValueError("Supply exactly one native job specification")
        from .processing.native_pipeline import preflight_native_job
        return _json_safe(preflight_native_job(body["specification"]))

    @app.post("/api/validation-protocol/bind")
    def bind_validation_protocol_route(body: dict):
        expected = {"specification", "protocol_id", "policy", "plan"}
        if set(body) != expected:
            raise ValueError("Supply specification, protocol_id, policy, and plan")
        from .processing.native_pipeline import bind_validation_protocol
        return _json_safe(bind_validation_protocol(body["specification"],
            protocol_id=body["protocol_id"], policy=body["policy"], plan=body["plan"]))

    @app.post("/api/geo/search")
    def search_places(body: dict):
        if set(body) != {"query"} or not isinstance(body.get("query"), str):
            raise ValueError("Supply one explicit place-name query")
        from .geocoding import GeocodingUnavailable, search_places as lookup_places
        try:
            return {"results": lookup_places(body["query"]), "provider": "OpenStreetMap Nominatim"}
        except GeocodingUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc

    @app.post("/api/asf-availability")
    def asf_availability(body: dict):
        from .asf_availability import cached_availability
        from .http_source import CatalogueUnavailable
        from .models import SearchRequest
        if (set(body) != {"query", "phase", "product_type"} or
                body["phase"] not in ("bounds", "orbits") or body["product_type"] not in ("BURST", "SLC")):
            raise HTTPException(422, "Некоректний запит доступності ASF.")
        try:
            query = SearchRequest.model_validate(body["query"])
            return cached_availability(query, body["phase"], body["product_type"])
        except CatalogueUnavailable as exc:
            raise HTTPException(503, "Не вдалося перевірити доступність в ASF. Спробуйте пізніше.") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/asf-stacks/orbits")
    def discover_asf_orbits(body: dict):
        if (set(body) - {"query", "product_type"} or not isinstance(body.get("query"), dict)
                or body.get("product_type", "BURST") not in ("BURST", "SLC")):
            raise ValueError("Supply one ASF burst catalogue query")
        from .catalogue import AsfCatalogue, CatalogueUnavailable, summarise_relative_orbits, summarise_metadata_issues
        from .models import SearchRequest
        try:
            query = SearchRequest.model_validate(body["query"])
            if query.relative_orbit is not None:
                raise ValueError("Orbit discovery requires a query without a relative orbit")
            discovery = AsfCatalogue(persist=False).search(query, bursts=body.get("product_type", "BURST") == "BURST")
        except CatalogueUnavailable as exc:
            raise HTTPException(503, "Каталог ASF недоступний. Спробуйте пізніше.") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        usable = discovery.catalogue_complete and discovery.metadata_valid
        return {"orbits": summarise_relative_orbits(discovery.products) if usable else [],
                "catalogue_complete": discovery.catalogue_complete,
                "metadata_valid": discovery.metadata_valid,
                "rejected_count": len(discovery.rejected), "product_count": len(discovery.products),
                "metadata_issues": summarise_metadata_issues(discovery.rejected)}

    @app.post("/api/asf-full-slcs/search")
    def search_full_asf_slcs(body: dict):
        from .catalogue import AsfCatalogue, CatalogueUnavailable
        from .models import SearchRequest
        from .parent_slc import catalogued_slc_archive
        if set(body) != {"query"} or not isinstance(body["query"], dict):
            raise HTTPException(422, "Передайте параметри пошуку SAFE.")
        try:
            query = SearchRequest.model_validate(body["query"])
            query = query.model_copy(update={"max_products": min(query.max_products, 200),
                                              "subswaths": ["IW1", "IW2", "IW3"]})
            discovery = AsfCatalogue(persist=False).search(query, bursts=False, newest_first=True)
            archives = [a for scene in discovery.products if (a := catalogued_slc_archive(scene)) is not None]
            return {"archives": archives, "catalogue_complete": discovery.catalogue_complete,
                    "metadata_valid": discovery.metadata_valid, "unresolved_count": len(discovery.products)-len(archives),
                    "limit": query.max_products, "download_started": False}
        except CatalogueUnavailable as exc:
            raise HTTPException(503, "Каталог повних SAFE недоступний. Спробуйте пізніше.") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/asf-cart/prepare")
    def prepare_asf_cart(body: dict):
        from .asf_cart import SafeArchiveSettings, resolve_cart, safe_additional_bytes
        from .download_config import load_download_settings
        from .http_source import CatalogueUnavailable
        from .ingestion import preflight_burst
        from .safe_validation import require_io_dependencies
        from .transfer import check_disk, DownloadError
        if set(body) != {"entries"}:
            raise ValueError("Передайте записи кошика ASF.")
        try:
            items = resolve_cart(body["entries"])
            burst_settings = load_download_settings().model_copy(update={
                "cache_dir": (queue.root.parent / "asf-burst-cache").resolve()})
            safe_settings = SafeArchiveSettings(cache_dir=(queue.root.parent / "asf-safe-cache").resolve())
            if any(item["kind"] == "BURST" for item in items):
                require_io_dependencies()
            estimate, allocation, unknown = 0, 0, 0
            for item in items:
                if item["kind"] == "BURST":
                    preflight_burst(item["plan"], 0, 0, 0, queue.root / "asf-burst-preview", burst_settings)
                    cap = burst_settings.max_archive_bytes
                else:
                    cap = safe_settings.max_archive_bytes
                size = item.get("bytes")
                if type(size) is int and size > cap:
                    raise ValueError("Вибраний файл перевищує ліміт розміру.")
                if type(size) is int and size > 0:
                    estimate += size
                else:
                    unknown += 1
                    estimate += cap
                allocation += (safe_additional_bytes(safe_settings, item["id"], size, queue.root)
                               if item["kind"] == "SAFE" else (size or cap))
            disk = check_disk(queue.root, allocation, max(burst_settings.reserve_free_bytes, safe_settings.reserve_free_bytes))
            token = cart_store.put(items)
            return {"token": token, "items": [{k: v for k, v in item.items() if k in ("kind", "id", "date", "bytes", "direction", "platform", "relative_orbit",
                                                               "subswath", "polarization", "full_burst_id", "sources")}
                                             for item in items],
                    "estimated_archive_bytes": estimate, "unknown_sizes": unknown,
                    "disk": disk, "output_root": str(queue.root), "network_download_started": False}
        except CatalogueUnavailable as exc:
            from .http_source import CatalogueProtocolError
            if isinstance(exc, CatalogueProtocolError):
                raise HTTPException(422, str(exc)) from exc
            raise HTTPException(503, "ASF тимчасово недоступний. Повторіть перевірку кошика.") from exc
        except DownloadError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/asf-cart/discard")
    def discard_asf_cart(body: dict):
        if set(body) != {"token"} or not isinstance(body["token"], str) or not re.fullmatch(r"[0-9a-f]{32}", body["token"]):
            raise ValueError("Некоректний код перевірки кошика.")
        cart_store.discard(body["token"])
        return {"discarded": True}

    @app.post("/api/asf-cart/submit", status_code=201)
    def submit_asf_cart(body: dict):
        if (set(body) - {"token", "confirm_download", "project_id"} or body.get("confirm_download") is not True
                or not isinstance(body.get("token"), str)):
            raise ValueError("Потрібне підтвердження завантаження перевіреного кошика.")
        project_id = body.get("project_id")
        if project_id is not None:
            require_project(project_id)
        items = cart_store.take(body["token"])
        queued, failed, project_warnings = [], [], []
        for item in items:
            try:
                if item["kind"] == "BURST":
                    record = queue.submit_asf_burst({"plan": item["plan"], "stack_index": 0,
                        "epoch_index": 0, "burst_index": 0, "confirm_download": True},
                        label=item["id"], project_id=project_id)
                else:
                    record = queue.submit_asf_safe(item["id"], item.get("bytes"), project_id=project_id)
                queued.append({"kind": item["kind"], "id": item["id"], "job_id": record["id"]})
                if project_id is not None:
                    try:
                        project_store.add_run(project_id, record["id"])
                    except (OSError, ValueError, KeyError):
                        project_warnings.append(record["id"])
            except (OSError, ValueError, RuntimeError) as exc:
                failed.append({"kind": item["kind"], "id": item["id"], "error": str(exc)})
        return {"queued": queued, "failed": failed, "project_warnings": project_warnings}

    @app.post("/api/asf-parent-slcs/prepare")
    def prepare_asf_parent_slcs(body: dict):
        from .http_source import CatalogueUnavailable
        from .parent_slc import prepare_parent_slcs
        if set(body) != {"burst_ids"}:
            raise HTTPException(422, "Передайте список ASF burst.")
        try:
            return {"archives": prepare_parent_slcs(body["burst_ids"]), "download_started": False}
        except CatalogueUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/asf-stacks/search")
    def search_asf_stack(body: dict):
        if set(body) != {"query"} or not isinstance(body.get("query"), dict):
            raise ValueError("Supply one ASF burst catalogue query")
        from .catalogue import AsfCatalogue, CatalogueUnavailable, summarise_metadata_issues
        from .config import load_settings
        from .models import SearchRequest
        from .planning import prepare_catalogued_burst_plan
        try:
            query = SearchRequest.model_validate(body["query"])
            base_settings = load_settings()
            catalogue_settings = base_settings.model_copy(update={
                "data_dir": Path(data_directory) / "catalogue-runs",
                # Larger bounded pages reduce repeated date-window requests.
                # Oversized responses are split by the transport.
                "page_size": max(base_settings.page_size, min(query.max_products, 2000)),
            })
            discovery = AsfCatalogue(settings=catalogue_settings).search(query, bursts=True, newest_first=True)
            plan = (prepare_catalogued_burst_plan(discovery)
                    if discovery.catalogue_complete and discovery.metadata_valid else None)
        except CatalogueUnavailable as exc:
            raise HTTPException(503, "ASF burst catalogue is unavailable; no plan was created") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if plan is not None and len(json.dumps(plan, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > 12 * 1024**2:
            raise HTTPException(413, "Prepared ASF plan exceeds the Desktop transfer limit; reduce max_products")
        scenes_by_stack = {}
        for scene in discovery.products:
            scenes_by_stack.setdefault((scene.stack_key, scene.subswath, scene.platform), []).append(scene)
        stacks = []
        for index, item in enumerate(plan["stacks"] if plan is not None else []):
            scenes = scenes_by_stack.get((item.get("stack_key"), item.get("subswath"), item.get("platform")), [])
            target_coverage = [scene.target_coverage_fraction for scene in scenes
                               if scene.target_coverage_fraction is not None]
            processing_coverage = [scene.processing_coverage_fraction for scene in scenes
                                   if scene.processing_coverage_fraction is not None]
            stacks.append({"stack_index": index, "stack_key": item.get("stack_key"),
                "direction": scenes[0].direction if scenes else None,
                "relative_orbit": scenes[0].relative_orbit if scenes else None,
                "platform": scenes[0].platform if scenes else item.get("platform"),
                "polarization": scenes[0].polarization if scenes else None,
                "subswath": item.get("subswath"), "epoch_count": len(item.get("epochs", [])),
                "complete_acquisition_count": item.get("complete_acquisition_count"),
                "required_full_burst_ids": item.get("required_full_burst_ids", []),
                "catalogue_footprint_coverage_only": {
                    "target_min_fraction": min(target_coverage) if target_coverage else None,
                    "processing_min_fraction": min(processing_coverage) if processing_coverage else None}})
        products = [{"granule_id": scene.granule_id, "platform": scene.platform,
                     "direction": scene.direction, "relative_orbit": scene.relative_orbit,
                     "absolute_orbit": scene.absolute_orbit, "polarization": scene.polarization,
                     "subswath": scene.subswath, "full_burst_id": scene.full_burst_id,
                     "acquired_at": scene.acquired_at.isoformat(),
                     "processing_date": scene.processing_date.isoformat() if scene.processing_date else None,
                     "footprint": scene.footprint,
                     "target_coverage_fraction": scene.target_coverage_fraction,
                     "processing_coverage_fraction": scene.processing_coverage_fraction}
                    for scene in discovery.products]
        return {"plan": plan, "products": products, "processing_aoi": discovery.processing_aoi,
            "summary": {"provider": "ASF", "query_kind": "BURST",
            "product_count": len(discovery.products), "catalogue_complete": discovery.catalogue_complete,
            "metadata_valid": discovery.metadata_valid, "rejected_count": len(discovery.rejected),
            "metadata_issues": summarise_metadata_issues(discovery.rejected),
            "warnings": discovery.warnings, "stacks": stacks,
            "plan_status": plan.get("subset_status") if plan else "BLOCKED_INCOMPLETE_OR_INVALID_CATALOGUE",
            "preparation_errors": plan.get("preparation_errors", []) if plan else [],
            "network_data_downloaded": False, "scientific_readiness": "NOT_VALIDATED"}}

    @app.post("/api/asf-stacks/preflight")
    def preflight_asf_stack(body: dict):
        if (set(body) != {"plan", "stack_index"} or not isinstance(body.get("plan"), dict)
                or type(body.get("stack_index")) is not int or body["stack_index"] < 0):
            raise ValueError("Supply a prepared ASF plan and non-negative stack index")
        from .multiburst import prepare_multiburst_stack_request
        from .download_config import load_download_settings
        from .models import Scene
        from .multiburst_runner import asf_runtime_status
        request = prepare_multiburst_stack_request(body["plan"], body["stack_index"], "asf-stack-preview")
        limits = load_download_settings()
        if request.catalogued_burst_bytes > limits.max_transfer_bytes:
            raise ValueError("Catalogue size estimate exceeds the configured ASF transfer limit")
        preview = request.model_dump()
        products_by_id = {item.get("granule_id"): Scene.model_validate(item)
                          for item in body["plan"].get("burst_products", [])}
        for epoch in preview["epochs"]:
            scenes = [products_by_id[granule_id] for granule_id in epoch["granule_ids"]]
            target_coverage = [scene.target_coverage_fraction for scene in scenes
                               if scene.target_coverage_fraction is not None]
            processing_coverage = [scene.processing_coverage_fraction for scene in scenes
                                   if scene.processing_coverage_fraction is not None]
            epoch["catalogue_footprint_coverage_only"] = {
                "target_min_fraction": min(target_coverage) if target_coverage else None,
                "processing_min_fraction": min(processing_coverage) if processing_coverage else None}
        return _json_safe({**preview, "configured_limits": limits.model_dump(mode="json"),
                           "network_started": False,
                           "private_runtime": asf_runtime_status()})

    @app.post("/api/asf-stacks", status_code=201)
    def submit_asf_stack(body: dict):
        required = {"plan", "stack_index", "confirm_download", "keep_files", "label"}
        allowed = required | {"project_id", "project_revision"}
        if not required <= set(body) or set(body) - allowed or ("project_revision" in body and "project_id" not in body):
            raise ValueError("Supply plan, stack_index, explicit confirmation, keep_files, label, and optional project_id")
        project_id = body.get("project_id")
        input_fingerprint = None
        if project_id is not None:
            manifest, _ = require_project(project_id)
            if body.get("project_revision") is not None and (
                    type(body["project_revision"]) is not int or body["project_revision"] != manifest["revision"]):
                raise HTTPException(409, "Project changed while the job was being prepared; refresh the project and retry")
            input_fingerprint = project_input_fingerprint(manifest)
        record = queue.submit_asf_stack({key: body[key] for key in
            ("plan", "stack_index", "confirm_download", "keep_files")},
            label=body["label"], project_id=project_id)
        if project_id is not None:
            try:
                project_store.add_run(project_id, record["id"], input_fingerprint)
            except (OSError, ValueError, KeyError):
                record["project_saved"] = False
        return record

    @app.post("/api/asf-bursts/preflight")
    def preflight_asf_burst(body: dict):
        required = {"plan", "stack_index", "epoch_index", "burst_index"}
        if (set(body) != required or not isinstance(body.get("plan"), dict)
                or any(type(body.get(key)) is not int or body[key] < 0
                       for key in ("stack_index", "epoch_index", "burst_index"))):
            raise ValueError("Supply a prepared ASF plan and non-negative stack, epoch, and burst indices")
        io_status = _asf_single_burst_io_status()
        if not io_status["available"]:
            raise HTTPException(503, io_status["reason"])
        from .download_config import load_download_settings
        from .ingestion import preflight_burst
        from .multiburst_runner import asf_runtime_status
        settings = load_download_settings().model_copy(update={
            "cache_dir": (queue.root.parent / "asf-burst-cache").resolve(),
        })
        preview = preflight_burst(body["plan"], body["stack_index"], body["epoch_index"],
                                  body["burst_index"], queue.root / "asf-burst-preflight", settings)
        return _json_safe({**preview, "single_burst_safe": io_status,
                           "full_stack_assembly_runtime": asf_runtime_status(),
                           "network_started": False})

    @app.post("/api/asf-bursts", status_code=201)
    def submit_asf_burst(body: dict):
        required = {"plan", "stack_index", "epoch_index", "burst_index", "confirm_download", "label"}
        allowed = required | {"project_id", "project_revision"}
        if (not required <= set(body) or set(body) - allowed
                or ("project_revision" in body and "project_id" not in body)):
            raise ValueError("Supply a prepared burst selection, explicit download confirmation, label, and optional project")
        if body.get("confirm_download") is not True:
            raise ValueError("One-burst download requires explicit confirmation")
        project_id = body.get("project_id")
        input_fingerprint = None
        if project_id is not None:
            manifest, _ = require_project(project_id)
            if body.get("project_revision") is not None and (
                    type(body["project_revision"]) is not int or body["project_revision"] != manifest["revision"]):
                raise HTTPException(409, "Project changed while the burst was being prepared; refresh the project and retry")
            input_fingerprint = project_input_fingerprint(manifest)
        record = queue.submit_asf_burst({key: body[key] for key in
            ("plan", "stack_index", "epoch_index", "burst_index", "confirm_download")},
            label=body["label"], project_id=project_id)
        if project_id is not None:
            try:
                project_store.add_run(project_id, record["id"], input_fingerprint)
            except (OSError, ValueError, KeyError):
                record["project_saved"] = False
        return record

    from .desktop_coreg import install_coreg_routes
    install_coreg_routes(app, queue)
    from .desktop_preparation import install_approval
    install_approval(app, queue)
    from .desktop_coverage import install_coverage
    install_coverage(app)
    from .desktop_multi_iw import install_multi_iw
    install_multi_iw(app, queue, require_project, project_store.add_run, project_input_fingerprint)

    @app.get("/api/jobs")
    def jobs():
        return {"jobs": queue.list(), "queue_status": queue.health()}

    @app.post("/api/workflow-plan")
    def workflow_plan(body: dict):
        from .desktop_progress import DesktopProgress
        if (set(body) != {"kind", "tiled", "auto_orbits", "bursts"}
                or body["kind"] not in {"ps", "sbas", "safe_ps", "safe_sbas", "scene_ps", "scene_sbas"}
                or type(body["tiled"]) is not bool or type(body["auto_orbits"]) is not bool
                or not isinstance(body["bursts"], list) or len(body["bursts"]) > 256
                or any(type(i) is not int or i < 0 for i in body["bursts"])
                or len(set(body["bursts"])) != len(body["bursts"])):
            raise ValueError("Invalid draft workflow description")
        spec = {"kind": body["kind"], "ps_execution": {"mode": "tiled" if body["tiled"] else "standard"},
                "auto_fetch_precise_orbits": body["auto_orbits"],
                "bursts": {str(i): {} for i in body["bursts"]}}
        return DesktopProgress(spec).pending()

    @app.post("/api/jobs", status_code=201)
    def submit(body: dict):
        allowed = {"specification", "label", "project_id", "project_revision", "decision_provenance"}
        if set(body) - allowed or "specification" not in body or (
                "project_revision" in body and "project_id" not in body):
            raise ValueError("Supply a specification, optional label, and optional project_id")
        project_id = body.get("project_id")
        input_fingerprint = None
        if project_id is not None:
            manifest, _ = require_project(project_id)
            if body.get("project_revision") is not None and (
                    type(body["project_revision"]) is not int or body["project_revision"] != manifest["revision"]):
                raise HTTPException(409, "Project changed while the job was being prepared; refresh the project and retry")
            input_fingerprint = project_input_fingerprint(manifest)
        record = queue.submit(body["specification"], label=body.get("label", ""), project_id=project_id,
                              decision_provenance=body.get("decision_provenance"))
        if project_id is not None:
            try:
                project_store.add_run(project_id, record["id"], input_fingerprint)
            except (OSError, ValueError, KeyError):
                record["project_saved"] = False
        return record

    @app.post("/api/result-viewer/import", status_code=201)
    def import_result_viewer(body: dict):
        from .desktop_viewer import import_viewer_manifest
        from sarvex_viewer import ViewerError
        if set(body) != {"manifest"}:
            raise ValueError("Вкажіть маніфест продуктів.")
        try:
            return import_viewer_manifest(body["manifest"], viewer.catalog())
        except ViewerError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @app.post("/api/ps-dem", status_code=201)
    def submit_ps_dem(body: dict):
        from .desktop_dem import submit_dem
        if set(body) - {"input", "source", "config", "project_id"}:
            raise ValueError("Невідомі поля запиту DEM.")
        project_id = body.get("project_id")
        fingerprint = None
        if project_id is not None:
            manifest, _ = require_project(project_id)
            fingerprint = project_input_fingerprint(manifest)
        record = submit_dem(queue, {k: v for k, v in body.items() if k != "project_id"}, project_id)
        if project_id is not None:
            try:
                project_store.add_run(project_id, record["id"], fingerprint)
            except (OSError, ValueError, KeyError):
                record["project_saved"] = False
        return record

    @app.get("/api/ps-dem/jobs")
    def ps_dem_jobs(project_id: str | None = None):
        return {"jobs": [{"id": r["id"], "state": r["state"], "created_utc": r["created_utc"]}
            for r in queue.list() if r.get("kind") == "ps_dem"
            and (project_id is None or r.get("project_id") == project_id)]}

    @app.post("/api/ps-dem/{job_id}/viewer")
    def open_ps_dem(job_id: str):
        from .desktop_dem import publish_dem
        record = queue.get(job_id)
        if record.get("kind") != "ps_dem" or record.get("state") != "COMPLETED":
            raise ValueError("Оберіть завершену задачу DEM.")
        return publish_dem(queue._directory(job_id), record, record["result"], viewer.catalog())

    @app.post("/api/comparisons", status_code=201)
    def submit_comparison(body: dict):
        if not isinstance(body, dict):
            raise ValueError("Supply a comparison request")
        project_id = body.get("project_id")
        input_fingerprint = None
        if project_id is not None:
            manifest, _ = require_project(project_id)
            input_fingerprint = project_input_fingerprint(manifest)
        record = queue.submit_comparison({key: value for key, value in body.items() if key != "project_id"},
                                         project_id=project_id)
        if project_id is not None:
            try:
                project_store.add_run(project_id, record["id"], input_fingerprint)
            except (OSError, ValueError, KeyError):
                record["project_saved"] = False
        return record

    def get_job(job_id):
        try:
            return queue.get(job_id)
        except KeyError as exc:
            raise HTTPException(404, "Unknown job") from exc

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str):
        return get_job(job_id)

    @app.get("/api/jobs/{job_id}/configuration")
    def job_configuration(job_id: str):
        record = get_job(job_id)
        if record["kind"] not in {"ps", "sbas", "safe_ps", "safe_sbas", "scene_ps", "scene_sbas", "safe_coreg"}:
            raise HTTPException(409, "This job has no InSAR processing configuration")
        return {"specification": queue.request(job_id), "sha256": record["request_sha256"],
                "decision_provenance": record.get("decision_provenance")}

    @app.get("/api/asf-stacks/{job_id}/report")
    def asf_stack_report(job_id: str):
        record = get_job(job_id)
        if record.get("kind") != "asf_stack" or record.get("state") != "COMPLETED":
            raise HTTPException(409, "Only completed ASF stack jobs have a report")
        descriptor = record.get("result", {}).get("asf_stack_report")
        if (not isinstance(descriptor, dict) or descriptor.get("filename") != "asf-stack-report.json"
                or not isinstance(descriptor.get("report_sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", descriptor["report_sha256"])):
            raise ValueError("Completed ASF stack job has an invalid report descriptor")
        report_path = job_output(queue._directory(job_id), record) / descriptor["filename"]
        report = read_json(report_path, limit=32 * 1024**2)
        if sha256_file(report_path) != descriptor["report_sha256"]:
            raise ValueError("ASF stack report does not match the completed job inventory")
        return _json_safe(report)

    @app.get("/api/asf-stacks/{job_id}/footprints")
    def asf_stack_footprints(job_id: str, date: str | None = None):
        # Read only the completed, hash-bound stack report and its local annotations.
        from .stack_footprints import owned_safe_path, safe_burst_footprints
        from .path_safety import is_junction
        from .transfer import IntegrityError
        report = asf_stack_report(job_id)
        epochs = report.get("epochs")
        if not isinstance(epochs, list) or not 2 <= len(epochs) <= 512:
            raise ValueError("Invalid completed SAFE epoch inventory")
        by_date = {}
        for epoch in epochs:
            try:
                day = datetime.fromisoformat(epoch["acquired_at"]).strftime("%Y%m%d")
                path = epoch["safe_path"]
            except (KeyError, TypeError, ValueError):
                raise ValueError("Invalid completed SAFE epoch") from None
            if day in by_date or not isinstance(path, str):
                raise ValueError("Duplicate or invalid SAFE epoch")
            by_date[day] = path
        result = {"dates": sorted(by_date), "reference_date": date,
                  "scope": "ANNOTATION_GRID_APPROXIMATE_WHOLE_BURST_SELECTION"}
        if date is None:
            return result
        if date not in by_date:
            raise ValueError("Reference date is not in this stack")
        root = job_output(queue._directory(job_id), get_job(job_id)) / "asf-stack"
        if root.is_symlink() or is_junction(root):
            raise ValueError("Linked stack directory is not supported")
        safe = owned_safe_path(by_date[date], root)
        try:
            result["bursts"] = safe_burst_footprints(safe, report.get("subswath"), report.get("polarization"))
        except IntegrityError as exc:
            raise ValueError(str(exc)) from exc
        result["swath"], result["polarization"] = report.get("subswath"), report.get("polarization")
        return result

    @app.post("/api/local-safe/footprints")
    def local_safe_footprints(body: dict):
        from .stack_footprints import local_safe_inventory
        from .transfer import IntegrityError
        try:
            return local_safe_inventory(body.get("paths"), body.get("swath"),
                                        body.get("polarization"), body.get("date"))
        except IntegrityError as exc:
            raise ValueError(str(exc)) from exc

    @app.get("/api/asf-stacks/{job_id}/guidance")
    def asf_stack_guidance(job_id: str, method: str = Query(...)):
        report = asf_stack_report(job_id)
        from .desktop_guidance import safe_stack_parameter_guidance
        return safe_stack_parameter_guidance(report, method)

    @app.get("/api/asf-bursts/{job_id}/report")
    def asf_burst_report(job_id: str):
        record = get_job(job_id)
        if record.get("kind") != "asf_burst" or record.get("state") != "COMPLETED":
            raise HTTPException(409, "Only completed one-burst ASF jobs have a report")
        descriptor = record.get("result", {}).get("asf_burst_report")
        if (not isinstance(descriptor, dict) or descriptor.get("filename") != "asf-burst-report.json"
                or not isinstance(descriptor.get("report_sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", descriptor["report_sha256"])
                or descriptor.get("scope") != "ONE_BURST_ONLY_NOT_COMPLETE_EPOCH_OR_STACK"):
            raise ValueError("Completed ASF burst job has an invalid report descriptor")
        report_path = job_output(queue._directory(job_id), record) / descriptor["filename"]
        report = read_json(report_path)
        if sha256_file(report_path) != descriptor["report_sha256"]:
            raise ValueError("ASF burst report does not match the completed job inventory")
        return _json_safe(report)

    @app.get("/api/comparisons/{job_id}/report")
    def comparison_report(job_id: str):
        record = get_job(job_id)
        if record.get("kind") != "comparison" or record.get("state") != "COMPLETED":
            raise HTTPException(409, "Only completed comparison jobs have a report")
        descriptor = record.get("result", {}).get("comparison_report")
        if (not isinstance(descriptor, dict)
                or not isinstance(descriptor.get("filename"), str)
                or not re.fullmatch(r"comparison-[0-9a-f]{64}\.json", descriptor["filename"])):
            raise ValueError("Completed comparison job has an invalid report descriptor")
        report_directory = queue.root.parent / "comparison-reports"
        if report_directory.is_symlink() or not report_directory.is_dir():
            raise ValueError("Comparison report directory is unavailable")
        from .comparison import read_comparison_report
        report = read_comparison_report(report_directory / descriptor["filename"])
        if (report.get("report_sha256") != descriptor.get("report_sha256")
                or report.get("decision") != descriptor.get("decision")
                or report.get("profile") != descriptor.get("profile")):
            raise ValueError("Comparison report does not match the completed job inventory")
        return _json_safe(report)

    @app.post("/api/jobs/{job_id}/qualification")
    def qualify_job(job_id: str, body: dict):
        record = get_job(job_id)
        if record["state"] != "COMPLETED":
            raise HTTPException(409, "Only completed jobs can be qualified")
        if set(body) != {"evidence_path"} or not isinstance(body.get("evidence_path"), str):
            raise ValueError("Supply exactly one local evidence_path")
        request = queue.request(job_id)
        policy_path = request.get("qualification_policy")
        if not policy_path or not request.get("kind", "").startswith(("safe_", "scene_")):
            raise HTTPException(409, "This SAFE/scene job has no hash-bound pre-run qualification policy")
        output = Path(record["output_directory"]).resolve(strict=True)
        run_path = output / ("scene" if request.get("kind", "").startswith("scene_") else "safe_stack")
        if run_path.is_symlink() or not run_path.is_dir():
            raise HTTPException(409, "The completed job has no native SAFE stack to qualify")
        from .processing.native_pipeline import _input_path
        from isce2_s1.acceptance import apply_qualification_sidecar
        evidence_path = _input_path(body["evidence_path"])
        result = apply_qualification_sidecar(run_path, policy_path=policy_path,
            evidence_path=evidence_path, sidecar_directory=output / "qualification-reports",
            source_receipt_path=output / "job.json")
        return _json_safe(result)

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel(job_id: str):
        get_job(job_id)
        return queue.cancel(job_id)

    @app.post("/api/jobs/{job_id}/remove")
    def remove_job(job_id: str):
        try:
            return queue.remove(job_id)
        except KeyError as exc:
            raise HTTPException(404, "Unknown job") from exc
        except (ValueError, QueueUnavailableError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/jobs/{job_id}/pause")
    def pause_asf_job(job_id: str):
        get_job(job_id)
        try:
            return queue.pause_asf(job_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/jobs/{job_id}/discard-asf")
    def discard_asf_job(job_id: str):
        get_job(job_id)
        try:
            return queue.discard_asf(job_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/jobs/{job_id}/open-folder")
    def open_asf_folder(job_id: str):
        get_job(job_id)
        try:
            return queue.open_asf_output(job_id)
        except (OSError, ValueError) as exc:
            raise HTTPException(409, "Не вдалося відкрити папку результатів.") from exc

    @app.post("/api/jobs/{job_id}/resume")
    def resume_job(job_id: str):
        get_job(job_id)
        try:
            return queue.resume(job_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    def product(job_id, index):
        record = get_job(job_id)
        if record["state"] != "COMPLETED":
            raise HTTPException(409, "The job has no completed result")
        products = record["result"].get("products", [])
        if type(index) is not int or not 0 <= index < len(products):
            raise HTTPException(404, "Unknown product")
        selected = products[index]
        directory = owned_product_directory(Path(record["output_directory"]), selected["directory"])
        expected = record["completion"]["products"][index]
        if (expected.get("kind") != selected["kind"] or expected.get("directory") != selected["directory"]
                or expected.get("geometry_time_contract") != selected.get("geometry_time_contract")):
            raise ValueError("Completed product inventory changed")
        if selected["kind"] == "sbas":
            receipt_path, data_path = directory / "run.json", directory / "native_sbas.h5"
        elif selected["kind"] == "ps":
            receipt_name = "tiled_run_state.json" if selected.get("execution", {}).get("mode") == "tiled" else "run_state.json"
            receipt_path, data_path = directory / receipt_name, directory / "result.h5"
        else:
            raise ValueError("Unsupported product kind")
        if (expected.get("receipt") != receipt_path.name or expected.get("data") != data_path.name
                or file_identity(data_path)[2] != expected.get("data_bytes")):
            raise ValueError("OUTPUT_VERIFICATION_FAILED: completed product identity changed")
        identity = tuple(file_identity(p) for p in (receipt_path, data_path))
        cache_identity = (identity, expected.get("receipt_sha256"), expected.get("data_sha256"))
        key = str(directory)
        with cache_lock:
            previous = verified_cache.get(key)
        if previous is None or previous[0] != cache_identity:
            if sha256_file(receipt_path) != expected["receipt_sha256"]:
                raise ValueError("OUTPUT_VERIFICATION_FAILED: completed engine receipt changed")
            if selected["kind"] == "sbas":
                from .processing.native_sbas_workflow import verify_native_sbas_output
                metadata = verify_native_sbas_output(directory)["run"]
                if metadata["product"]["sha256"] != expected["data_sha256"]:
                    raise ValueError("OUTPUT_VERIFICATION_FAILED: completed data identity changed")
            else:
                if sha256_file(data_path) != expected["data_sha256"]:
                    raise ValueError("OUTPUT_VERIFICATION_FAILED: completed PS data changed")
                metadata = _verify_ps_product(directory, expected["data_sha256"], expected.get("receipt", "run_state.json"))
            if tuple(file_identity(p) for p in (receipt_path, data_path)) != identity:
                raise ValueError("Completed artifact changed during verification")
            with cache_lock:
                if len(verified_cache) > 128:
                    verified_cache.clear()
                verified_cache[key] = (cache_identity, metadata)
        else:
            metadata = previous[1]
        contract_identity = None
        descriptor = expected.get("geometry_time_contract")
        if descriptor is not None:
            if (not isinstance(descriptor, dict)
                    or set(descriptor) != {"file", "bytes", "sha256"}
                    or descriptor.get("file") != "geometry_time_contract.json"
                    or type(descriptor.get("bytes")) is not int
                    or not isinstance(descriptor.get("sha256"), str)):
                raise ValueError("Completed product geometry/time contract descriptor is invalid")
            contract_path = directory / descriptor["file"]
            if contract_path.is_symlink() or not contract_path.is_file():
                raise ValueError("OUTPUT_VERIFICATION_FAILED: product geometry/time contract is missing")
            contract_identity = file_identity(contract_path)
            if (contract_identity[2] != descriptor["bytes"]
                    or sha256_file(contract_path) != descriptor["sha256"]):
                raise ValueError("OUTPUT_VERIFICATION_FAILED: product geometry/time contract changed")
            contract = read_json(contract_path, limit=65536)
            embedded_contract = metadata.get("geometry_time_contract")
            if (contract.get("schema_version") != "insar-geometry-time-contract/1"
                    or (isinstance(embedded_contract, dict)
                        and embedded_contract.get("grid_id") not in (None, contract.get("grid_id")))):
                raise ValueError("OUTPUT_VERIFICATION_FAILED: product geometry/time contract is invalid")
            if file_identity(contract_path) != contract_identity:
                raise ValueError("OUTPUT_VERIFICATION_FAILED: product geometry/time contract changed while reading")
            metadata = dict(metadata)
            metadata["geometry_time_contract"] = contract
        return selected, directory, data_path, metadata, identity, (contract_path, contract_identity) if contract_identity is not None else None

    def verified_geometry_assets(record, selected, contract):
        if not isinstance(contract, dict):
            return []
        assets = []
        single = contract.get("geometry_asset")
        if isinstance(single, dict):
            assets.append(single)
        many = contract.get("geometry_assets", [])
        if not isinstance(many, list):
            raise ValueError("Product geometry asset inventory is invalid")
        assets.extend(many)
        if not assets:
            raise ValueError("Product geometry/time contract has no measured geometry assets")
        output_root = Path(record["output_directory"]).resolve(strict=True)
        resolved = []
        for asset in assets:
            if not isinstance(asset, dict) or not isinstance(asset.get("sha256"), str):
                raise ValueError("Product geometry asset identity is invalid")
            relative = asset.get("path_relative_to_job")
            if isinstance(relative, str):
                parts = Path(relative).parts
                if Path(relative).is_absolute() or not parts or any(part in {".", ".."} for part in parts):
                    raise ValueError("Geometry asset path is invalid")
                geometry_path = output_root
                for part in parts:
                    geometry_path /= part
                    if geometry_path.is_symlink():
                        raise ValueError("Geometry asset path follows a symbolic link")
                geometry_path = geometry_path.resolve(strict=True)
                if not geometry_path.is_relative_to(output_root):
                    raise ValueError("Geometry asset path escapes the job output")
            else:
                request_path = output_root.parent / "request.json"
                request_hash = record.get("request_sha256")
                if (selected.get("kind") not in {"sbas", "ps"} or record.get("kind") != selected.get("kind")
                        or not isinstance(request_hash, str) or not request_path.is_file()
                        or request_path.is_symlink() or sha256_file(request_path) != request_hash):
                    raise ValueError("Geometry asset has no verified job-relative path")
                request = read_json(request_path)
                source_value, asset_name = request.get("input"), asset.get("name")
                if (request.get("kind") != selected.get("kind") or not isinstance(source_value, str)
                        or not isinstance(asset_name, str) or Path(asset_name).name != asset_name
                        or asset_name in {".", ".."}):
                    raise ValueError("Prepared product geometry asset source is invalid")
                source = Path(source_value).resolve(strict=True)
                if not source.is_file():
                    raise ValueError("Prepared SBAS source input is missing")
                geometry_path = source.parent / asset_name
                if geometry_path.is_symlink():
                    raise ValueError("Geometry asset cannot be a symbolic link")
            if not geometry_path.is_file() or geometry_path.is_symlink():
                raise ValueError("Hash-bound geometry asset is missing")
            identity = file_identity(geometry_path)
            if (not re.fullmatch(r"[0-9a-f]{64}", asset["sha256"])
                    or sha256_file(geometry_path) != asset["sha256"]
                    or ("bytes" in asset and identity[2] != asset["bytes"])):
                raise ValueError("Geometry asset changed after job completion")
            resolved.append((asset, geometry_path, identity))
        return resolved

    def unchanged_contract(contract_identity):
        if contract_identity is not None:
            path, identity = contract_identity
            if file_identity(path) != identity:
                raise ValueError("Product geometry/time contract changed while reading")

    def unchanged_product(selected, directory, path, identity):
        receipt = directory / ("run.json" if selected["kind"] == "sbas" else
            "tiled_run_state.json" if selected.get("execution", {}).get("mode") == "tiled" else "run_state.json")
        if tuple(file_identity(p) for p in (receipt, path)) != identity:
            raise ValueError("Completed artifact changed while reading the preview")

    @app.get("/api/jobs/{job_id}/map")
    def map_data(job_id: str, product_index: int = 0):
        selected, directory, path, metadata, identity, contract_identity = product(job_id, product_index)
        import h5py
        with h5py.File(path, "r") as handle:
            if selected["kind"] == "sbas":
                height, width = handle["velocity"].shape
                step = max(1, math.ceil(max(height,width)/512))
                values = handle["velocity"][::step,::step]*1000
                status = handle["status"][::step,::step]
                values[status != 1] = np.nan
                contract = metadata.get("geometry_time_contract")
                grid = contract.get("grid", {}) if isinstance(contract, dict) else {}
                grid_transform = _geographic_grid_transform(grid)
                geographic = grid_transform is not None
                payload = {"kind": "raster", "values_mm_year": values, "step": step,
                    "full_shape": [height,width], "dates": metadata["dates"], "reference": metadata["reference"],
                    "coordinates": "geographic_grid" if geographic else "radar_grid_row_column",
                    "coordinate_reference": grid.get("coordinate_reference") if geographic else None,
                    "grid_transform": grid_transform if geographic else None,
                    "scientific_readiness": "NOT_VALIDATED"}
            else:
                count = len(handle["point_ids"])
                step = max(1, math.ceil(count/20000))
                payload = {"kind": "points", "xy_m": handle["xy_m"][::step],
                    "values_mm_year": handle["velocity_mm_year"][::step],
                    "point_ids": [str(int(value)) for value in handle["point_ids"][::step]],
                    "point_indices": np.arange(0,count,step),
                    "step": step, "total_points": count,
                    "dates": [v.decode() for v in handle["dates"][:]],
                    "coordinates": "local_metric", "scientific_readiness": "NOT_VALIDATED"}
        payload["metadata"] = metadata
        unchanged_product(selected, directory, path, identity)
        unchanged_contract(contract_identity)
        return _json_safe(payload)

    @app.get("/api/jobs/{job_id}/pixel")
    def pixel_data(job_id: str, product_index: int = 0, row: int = 0, column: int = 0, point_index: int = 0):
        selected, directory, path, metadata, identity, contract_identity = product(job_id, product_index)
        import h5py
        with h5py.File(path, "r") as handle:
            if selected["kind"] == "sbas":
                height,width = handle["velocity"].shape
                if not 0 <= row < height or not 0 <= column < width:
                    raise ValueError("Pixel is outside the product")
                payload = {"dates": metadata["dates"], "displacement_mm": handle["timeseries"][:,row,column]*1000,
                    "std_mm": handle["timeseriesStd"][:,row,column]*1000,
                    "velocity_mm_year": float(handle["velocity"][row,column])*1000,
                    "velocity_std_mm_year": float(handle["velocityStd"][row,column])*1000,
                    "status": int(handle["status"][row,column]), "row": row, "column": column}
                payload["metrics"] = {
                    "temporal_coherence": float(handle["temporalCoherence"][row, column]) if "temporalCoherence" in handle else None,
                    "residual_rms_mm": float(handle["residualRMS"][row, column]) * 1000 if "residualRMS" in handle else None}
            else:
                if not 0 <= point_index < len(handle["point_ids"]):
                    raise ValueError("Point is outside the product")
                payload = {"dates": [v.decode() for v in handle["dates"][:]],
                    "displacement_mm": handle["displacement_mm"][point_index],
                    "std_mm": None, "point_id": str(int(handle["point_ids"][point_index])),
                    "velocity_mm_year": float(handle["velocity_mm_year"][point_index]),
                    "velocity_std_mm_year": float(handle["velocity_std_mm_year"][point_index])}
                payload["metrics"] = {key: float(handle[key][point_index]) if key in handle else None
                    for key in ("temporal_coherence", "dem_error_m", "dem_error_std_m",
                                "residual_rms_rad", "selection_coherence", "amplitude_dispersion")}
                if "lonlat_deg" in handle:
                    payload["lonlat_deg"] = handle["lonlat_deg"][point_index]
                if "reference_point_ids" in handle:
                    payload["reference_point_id"] = str(int(handle["reference_point_ids"][point_index]))
                if "component_labels" in handle:
                    payload["component_label"] = int(handle["component_labels"][point_index])
        payload["scientific_readiness"] = "NOT_VALIDATED"
        unchanged_product(selected, directory, path, identity)
        unchanged_contract(contract_identity)
        return _json_safe(payload)

    def observation_bundle(job_id: str, product_index: int = 0,
                           row: int | None = None, column: int | None = None,
                           point_index: int | None = None, point_id: str | None = None,
                           date_label: list[str] | None = None, bundle_route: bool = True):
        """Read one observation from the verified completed product."""
        selected, directory, path, metadata, identity, contract_identity = product(job_id, product_index)
        if (selected["kind"] == "sbas" and (row is None or column is None or point_index is not None)
                or selected["kind"] == "sbas" and point_id is not None
                or selected["kind"] == "ps" and (row is not None or column is not None
                    or (point_index is None and point_id is None)
                    or (point_index is not None and point_id is not None))
                or bundle_route and selected["kind"] == "ps" and point_id is None):
            raise ValueError("Select exactly one radar pixel or PS point")
        record = get_job(job_id)
        contract = metadata.get("geometry_time_contract") if contract_identity is not None else None
        if contract is not None and not isinstance(contract, dict):
            raise ValueError("Verified product geometry/time contract is invalid")
        contract_time = contract.get("time", {}) if isinstance(contract, dict) else {}
        if not isinstance(contract_time, dict):
            raise ValueError("Product time contract is invalid")
        time_basis = contract_time.get("axis_time_basis", metadata.get("time_basis", "UTC_DATE"))
        units = contract.get("units", {}) if isinstance(contract, dict) else {}
        if not isinstance(units, dict):
            raise ValueError("Product units contract is invalid")
        if selected["kind"] == "sbas":
            displacement_unit = units.get("displacement", "m")
            velocity_unit = units.get("velocity", "m/year")
            if displacement_unit not in {"m", "mm"} or velocity_unit not in {"m/year", "mm/year"}:
                raise ValueError("SBAS product units do not match its final HDF5 output")
            displacement_scale = 1000.0 if displacement_unit == "m" else 1.0
            velocity_scale = 1000.0 if velocity_unit == "m/year" else 1.0
        else:
            if contract is not None and (units.get("displacement") != "mm" or units.get("velocity") != "mm/year"):
                raise ValueError("PS product geometry/time contract must describe result.h5 in mm and mm/year")
            displacement_scale = 1.0
            velocity_scale = 1.0
        los = contract.get("los", {}) if isinstance(contract, dict) else {}
        los_positive = los.get("positive", "toward_satellite") if isinstance(los, dict) else None
        if los_positive not in {"toward_satellite", "towards_satellite"}:
            raise ValueError("Product LOS sign convention is missing or unsupported")
        reference = (contract.get("spatial_reference") if isinstance(contract, dict) else None)
        component_label = ""
        fit_ok = True
        selected_mask = {}
        epoch_indices = []
        velocity_mm_year = None
        velocity_std_mm_year = None
        covariance_mm2 = None
        uncertainty_scope = "NOT_PROVIDED"

        def select_epochs(axis_labels):
            axis_labels = [str(value) for value in axis_labels]
            if date_label is None:
                indices = list(range(len(axis_labels)))
            else:
                if (not isinstance(date_label, list) or not date_label
                        or len(date_label) > MAX_BUNDLE_EPOCHS
                        or len(set(date_label)) != len(date_label)):
                    raise ValueError("Frozen temporal selection must contain unique product date labels")
                positions = {label: index for index, label in enumerate(axis_labels)}
                if any(label not in positions for label in date_label):
                    raise ValueError("Temporal selection contains a date label outside the verified product")
                indices = [positions[label] for label in date_label]
                if indices != sorted(indices):
                    raise ValueError("Temporal selection must preserve product acquisition order")
            if not 1 <= len(indices) <= MAX_BUNDLE_EPOCHS:
                raise ValueError("Select at most 512 exact product epochs for one observation bundle")
            return axis_labels, indices

        import h5py
        with h5py.File(path, "r") as handle:
            if selected["kind"] == "sbas":
                height, width = handle["timeseries"].shape[1:]
                if not 0 <= row < height or not 0 <= column < width:
                    raise ValueError("Pixel is outside the product")
                labels, epoch_indices = select_epochs(metadata["dates"])
                displacement = np.asarray(handle["timeseries"][epoch_indices, row, column], dtype=float) * displacement_scale
                formal_uncertainty = metadata.get("uncertainty", {})
                if not isinstance(formal_uncertainty, dict):
                    formal_uncertainty = {}
                if formal_uncertainty.get("formal_standard_deviations_available") is True:
                    standard = np.asarray(handle["timeseriesStd"][epoch_indices, row, column], dtype=float) * displacement_scale
                    uncertainty_scope = str(formal_uncertainty.get("scope", "SBAS_CONDITIONAL_PIXEL_UNCERTAINTY"))
                else:
                    standard = None
                velocity_mm_year = float(handle["velocity"][row, column]) * velocity_scale
                raw_velocity_std = float(handle["velocityStd"][row, column])
                velocity_std_mm_year = raw_velocity_std * velocity_scale if math.isfinite(raw_velocity_std) else None
                if "timeseriesCovariance" in handle:
                    selected_covariance = np.asarray(
                        handle["timeseriesCovariance"][epoch_indices, :, row, column], dtype=float)
                    selected_covariance = selected_covariance[:, epoch_indices]
                    covariance_mm2 = selected_covariance * displacement_scale**2
                status = int(handle["status"][row, column])
                valid = status == 1
                if "component_labels" in handle:
                    component_label = int(handle["component_labels"][row, column])
                location = {"row": row, "column": column, "point_id": "", "x_m": "", "y_m": "",
                            "latitude_deg": "", "longitude_deg": ""}
                if reference is None:
                    reference = metadata.get("reference", {})
                selected_mask = {"contract": contract.get("mask_semantics", {}) if isinstance(contract, dict) else {},
                    "product_status": status}
            else:
                if point_id is not None:
                    if (len(point_id) > 20 or not re.fullmatch(r"-?(?:0|[1-9][0-9]*)", point_id)
                            or point_id == "-0"):
                        raise ValueError("PS point_id must be a canonical signed 64-bit decimal string")
                    exact_point_id = int(point_id)
                    if not -(2**63) <= exact_point_id < 2**63:
                        raise ValueError("PS point_id is outside signed 64-bit storage")
                    matches = np.flatnonzero(np.asarray(handle["point_ids"], dtype=np.int64) == exact_point_id)
                    if len(matches) != 1:
                        raise ValueError("PS point_id is missing or ambiguous in the verified product")
                    point_index = int(matches[0])
                if not 0 <= point_index < len(handle["point_ids"]):
                    raise ValueError("Point is outside the product")
                labels, epoch_indices = select_epochs([value.decode("ascii") for value in handle["dates"][:]])
                displacement = np.asarray(handle["displacement_mm"][point_index, epoch_indices], dtype=float)
                standard = None
                velocity_mm_year = float(handle["velocity_mm_year"][point_index])
                raw_velocity_std = float(handle["velocity_std_mm_year"][point_index])
                velocity_std_mm_year = raw_velocity_std if math.isfinite(raw_velocity_std) else None
                uncertainty_scope = "PER_POINT_VELOCITY_FIT_STANDARD_ERROR; NOT A JOINT TEMPORAL COVARIANCE"
                component_label = (int(handle["component_labels"][point_index])
                    if "component_labels" in handle else "")
                fit_ok = bool(handle["fit_ok"][point_index]) if "fit_ok" in handle else True
                valid = fit_ok
                xy = handle["xy_m"][point_index]
                lonlat = handle["lonlat_deg"][point_index] if "lonlat_deg" in handle else (np.nan, np.nan)
                longitude, latitude = float(lonlat[0]), float(lonlat[1])
                location = {"row": "", "column": "", "point_id": str(int(handle["point_ids"][point_index])),
                            "x_m": float(xy[0]), "y_m": float(xy[1]),
                            "longitude_deg": longitude if np.isfinite(longitude) else "",
                            "latitude_deg": latitude if np.isfinite(latitude) else ""}
                if reference is None:
                    reference = {"epoch": metadata.get("reference_date"),
                        "point_ids": metadata.get("reference_point_ids")}
                selected_mask = {"contract": contract.get("mask_semantics", {}) if isinstance(contract, dict) else {},
                    "component_label": component_label, "fit_ok": fit_ok}
        labels = [labels[index] for index in epoch_indices]
        geometry_assets = verified_geometry_assets(record, selected, contract) if isinstance(contract, dict) else []
        geometry_identity = [(asset, geometry_path, asset_identity)
            for asset, geometry_path, asset_identity in geometry_assets]
        if selected["kind"] == "sbas" and isinstance(contract, dict):
            asset = contract.get("geometry_asset")
            geometry_path = next((candidate for item, candidate, _ in geometry_assets if item is asset), None)
            if geometry_path is not None:
                before_geometry = next(identity for item, candidate, identity in geometry_identity if item is asset)
                with h5py.File(geometry_path, "r") as geometry_handle:
                    latitude_dataset = geometry_handle.get("latitude")
                    longitude_dataset = geometry_handle.get("longitude")
                    if (not isinstance(geometry_handle.get("latitude", getlink=True), h5py.HardLink)
                            or not isinstance(geometry_handle.get("longitude", getlink=True), h5py.HardLink)
                            or not isinstance(latitude_dataset, h5py.Dataset) or latitude_dataset.is_virtual
                            or latitude_dataset.external or not isinstance(longitude_dataset, h5py.Dataset)
                            or longitude_dataset.is_virtual or longitude_dataset.external):
                        raise ValueError("Geometry asset lacks local latitude/longitude lookup datasets")
                    if latitude_dataset.shape != (height, width) or longitude_dataset.shape != (height, width):
                        raise ValueError("Geometry lookup shape differs from selected observation grid")
                    latitude = float(latitude_dataset[row, column])
                    longitude = float(longitude_dataset[row, column])
                    location["latitude_deg"] = latitude if np.isfinite(latitude) else ""
                    location["longitude_deg"] = longitude if np.isfinite(longitude) else ""
                if file_identity(geometry_path) != before_geometry:
                    raise ValueError("Geometry asset changed while exporting the observation")
        grid = contract.get("grid", {}) if isinstance(contract, dict) else {}
        mask = contract.get("mask_semantics", {}) if isinstance(contract, dict) else {}
        component_datum = mask.get("component_datum", "") if isinstance(mask, dict) else ""
        grid_id = contract.get("grid_id", "") if isinstance(contract, dict) else ""
        los_geometry = {}
        geometry_fields = contract.get("geometry_fields", {}) if isinstance(contract, dict) else {}
        if isinstance(geometry_fields, dict) and geometry_identity:
            sample_row, sample_column = row, column
            if selected["kind"] == "ps" and isinstance(grid, dict):
                shape = grid.get("full_resolution_shape")
                formula = grid.get("point_id_formula")
                try:
                    if (formula == "row * full_grid_width + column" and isinstance(shape, list)
                            and len(shape) == 2 and all(type(item) is int and item > 0 for item in shape)):
                        sample_row, sample_column = divmod(int(location["point_id"]), shape[1])
                        if not 0 <= sample_row < shape[0]:
                            sample_row = sample_column = None
                except (TypeError, ValueError, OverflowError):
                    sample_row = sample_column = None
            if sample_row is not None and sample_column is not None:
                for field_name in ("incidenceAngle", "azimuthAngle"):
                    field_descriptor = geometry_fields.get(field_name)
                    if not isinstance(field_descriptor, dict):
                        continue
                    aggregate_asset = contract.get("geometry_asset") if isinstance(contract, dict) else None
                    field_hash = field_descriptor.get("sha256")
                    field_path = field_descriptor.get("path_relative_to_job")
                    if (not isinstance(field_hash, str) and isinstance(aggregate_asset, dict)
                            and isinstance(aggregate_asset.get("datasets"), dict)
                            and field_name in aggregate_asset["datasets"]):
                        field_hash = aggregate_asset.get("sha256")
                        field_path = aggregate_asset.get("path_relative_to_job")
                    matched = [(asset, geometry_path, asset_identity) for asset, geometry_path, asset_identity
                        in geometry_identity if asset.get("sha256") == field_hash
                        and asset.get("path_relative_to_job") == field_path]
                    if len(matched) != 1:
                        raise ValueError(f"LOS geometry field {field_name} is not bound to one verified asset")
                    _, geometry_path, before_geometry = matched[0]
                    value = None
                    if geometry_path.suffix.lower() == ".npy":
                        sampled = np.load(geometry_path, mmap_mode="r", allow_pickle=False, max_header_size=1024**2)
                        expected_shape = (shape if selected["kind"] == "ps" and isinstance(shape, list)
                            else (height, width) if selected["kind"] == "sbas" else None)
                        if (not isinstance(sampled, np.ndarray) or sampled.dtype.kind not in "fiu"
                                or sampled.ndim != 2 or expected_shape is None
                                or sampled.shape != tuple(expected_shape)):
                            raise ValueError(f"LOS geometry field {field_name} has an invalid measured grid")
                        raw_value = float(sampled[sample_row, sample_column])
                        value = raw_value if math.isfinite(raw_value) else None
                        del sampled
                    elif geometry_path.suffix.lower() in {".h5", ".hdf5"}:
                        with h5py.File(geometry_path, "r") as geometry_handle:
                            link = geometry_handle.get(field_name, getlink=True)
                            dataset = geometry_handle.get(field_name)
                            expected_shape = (shape if selected["kind"] == "ps" and isinstance(shape, list)
                                else (height, width) if selected["kind"] == "sbas" else None)
                            if (not isinstance(link, h5py.HardLink) or not isinstance(dataset, h5py.Dataset)
                                    or dataset.is_virtual or dataset.external or dataset.dtype.kind not in "fiu"
                                    or expected_shape is None or dataset.shape != tuple(expected_shape)):
                                raise ValueError(f"LOS geometry field {field_name} has an invalid measured grid")
                            raw_value = float(dataset[sample_row, sample_column])
                            value = raw_value if math.isfinite(raw_value) else None
                    else:
                        raise ValueError(f"LOS geometry field {field_name} uses an unsupported measured asset")
                    if file_identity(geometry_path) != before_geometry:
                        raise ValueError("LOS geometry asset changed while sampling the selected observation")
                    los_geometry[field_name] = {"value": value, "unit": field_descriptor.get("unit")}
        exact_instants = []
        declared_instants = contract_time.get("acquisition_instants_utc", []) if isinstance(contract_time, dict) else []
        declared_labels = contract_time.get("date_labels", []) if isinstance(contract_time, dict) else []
        if isinstance(declared_instants, list) and declared_instants:
            if (not isinstance(declared_labels, list) or len(declared_labels) != len(declared_instants)
                    or len(set(str(value) for value in declared_labels)) != len(declared_labels)):
                raise ValueError("Geometry/time contract has an invalid date-to-instant mapping")
            by_day = {}
            for label, instant in zip(declared_labels, declared_instants):
                try:
                    day = date.fromisoformat(str(label)[:10]) if len(str(label)) >= 10 else date.fromisoformat(
                        f"{str(label)[:4]}-{str(label)[4:6]}-{str(label)[6:8]}")
                    parsed = datetime.fromisoformat(str(instant).replace("Z", "+00:00"))
                    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
                        raise ValueError("UTC offset required")
                    canonical = parsed.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
                    if canonical[:10] != day.isoformat():
                        raise ValueError("date and acquisition instant disagree")
                except (TypeError, ValueError, OverflowError) as exc:
                    raise ValueError("Geometry/time contract contains an invalid UTC instant") from exc
                if day in by_day:
                    raise ValueError("Geometry/time contract maps multiple acquisitions to one date")
                by_day[day] = canonical
            exact_instants = []
            for label in labels:
                try:
                    value = str(label)
                    day = (date.fromisoformat(value[:10]) if len(value) >= 10 and value[4:5] == "-"
                           else date.fromisoformat(f"{value[:4]}-{value[4:6]}-{value[6:8]}"))
                except (TypeError, ValueError) as exc:
                    raise ValueError("Observation date label is invalid") from exc
                if day not in by_day:
                    raise ValueError("Geometry/time contract does not cover the selected date axis")
                exact_instants.append(by_day[day])
        elif time_basis == "UTC_INSTANT" and len(labels) > 0:
            raise ValueError("UTC_INSTANT product has no verified acquisition instants")
        else:
            exact_instants = [""] * len(labels)
        epochs = []
        for index, label in enumerate(labels):
            value = float(displacement[index])
            sigma = None if standard is None else float(standard[index])
            row_valid = bool(valid and np.isfinite(value))
            exact = exact_instants[index] if index < len(exact_instants) else ""
            epochs.append({"date_label": str(label), "acquisition_time_utc": exact or None,
                "displacement_mm": value if np.isfinite(value) else None,
                "standard_deviation_mm": sigma if sigma is not None and np.isfinite(sigma) else None,
                "valid": row_valid})

        def add_artifact(items, role, name, digest, byte_count=None, verification="COMPLETION_INVENTORY_BOUND"):
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError(f"Observation artifact {role} has no verified SHA-256")
            item = {"role": role, "name": name, "sha256": digest, "verification": verification}
            if type(byte_count) is int and byte_count >= 0:
                item["bytes"] = byte_count
            if not any(existing["role"] == role and existing["sha256"] == digest for existing in items):
                items.append(item)

        artifacts = []
        completion = record.get("completion", {})
        completed_product = completion.get("products", [])[product_index]
        add_artifact(artifacts, "job_request", "request.json", record.get("request_sha256"))
        add_artifact(artifacts, "job_result", "result.json", completion.get("result_sha256"))
        add_artifact(artifacts, "pipeline_receipt", "output/job.json", completion.get("pipeline_receipt_sha256"))
        add_artifact(artifacts, "engine_receipt", completed_product.get("receipt"),
                     completed_product.get("receipt_sha256"), verification="BYTE_VERIFIED")
        add_artifact(artifacts, "final_product", completed_product.get("data"),
                     completed_product.get("data_sha256"), completed_product.get("data_bytes"),
                     verification="BYTE_VERIFIED")
        contract_descriptor = completed_product.get("geometry_time_contract")
        if isinstance(contract_descriptor, dict):
            add_artifact(artifacts, "geometry_time_contract", contract_descriptor.get("file"),
                         contract_descriptor.get("sha256"), contract_descriptor.get("bytes"),
                         verification="BYTE_VERIFIED")
        for asset, geometry_path, asset_identity in geometry_identity:
            asset_name = asset.get("path_relative_to_job") or asset.get("name") or geometry_path.name
            add_artifact(artifacts, f"geometry:{asset.get('role', geometry_path.name)}", asset_name,
                         asset.get("sha256"), asset_identity[2], verification="BYTE_VERIFIED")

        def collect_source_hashes(value, prefix="source", depth=0):
            if depth > 10:
                return
            if isinstance(value, dict):
                digest = value.get("sha256")
                if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest):
                    raw_name = value.get("path") or value.get("name") or value.get("role")
                    name = Path(str(raw_name).replace("\\", "/")).name if raw_name else prefix
                    add_artifact(artifacts, f"input:{prefix}:{name}", name, digest, value.get("bytes"),
                                 verification="ENGINE_RECEIPT_BOUND")
                for key, child in value.items():
                    if key not in {"sha256", "path", "name", "bytes", "identity"}:
                        collect_source_hashes(child, f"{prefix}.{key}", depth + 1)
            elif isinstance(value, list):
                for index, child in enumerate(value[:4096]):
                    collect_source_hashes(child, f"{prefix}.{index}", depth + 1)

        if isinstance(metadata.get("input"), dict):
            collect_source_hashes(metadata["input"], "primary")
        if isinstance(metadata.get("input_sha256"), str):
            add_artifact(artifacts, "input:stack_fingerprint", "stack_fingerprint",
                         metadata["input_sha256"], verification="ENGINE_RECEIPT_BOUND")
        engine_record = metadata.get("engine") if isinstance(metadata.get("engine"), dict) else {}
        engine_sha256 = metadata.get("engine_sha256", engine_record.get("sha256"))
        if isinstance(engine_sha256, str):
            add_artifact(artifacts, "engine_build", "engine_build", engine_sha256,
                         verification="PRODUCT_MANIFEST_BOUND")
        collect_source_hashes(metadata.get("sources"), "native_sources")
        collect_source_hashes(metadata.get("input_metadata"), "input_metadata")
        collect_source_hashes(metadata.get("input_provenance"), "input_provenance")
        collect_source_hashes(metadata.get("prepared_stack_artifacts"), "prepared_stack")
        collect_source_hashes(metadata.get("corrections_applied_by_engine"), "correction")

        engine = metadata.get("engine")
        if isinstance(engine, dict):
            engine_identity = {"id": engine.get("id"), "version": engine.get("version")}
            if isinstance(engine.get("sha256"), str):
                engine_identity["sha256"] = engine["sha256"]
        else:
            engine_identity = {"id": engine, "version": metadata.get("engine_version")}
        configuration = metadata.get("configuration", metadata.get("parameters"))
        configuration_sha256 = metadata.get("config_sha256")
        if not isinstance(configuration_sha256, str) and isinstance(configuration, dict):
            configuration_bytes = json.dumps(configuration, sort_keys=True, separators=(",", ":"),
                allow_nan=False).encode("utf-8")
            configuration_sha256 = hashlib.sha256(configuration_bytes).hexdigest()
        spatial_selector = ({"kind": "ps_point", "point_id": location["point_id"]}
            if selected["kind"] == "ps" else {"kind": "sbas_pixel", "row": row, "column": column})
        spatial_snapshot = {key: (None if value == "" else value) for key, value in location.items()}
        displacement_uncertainty_available = (standard is not None and
            any(value is not None and math.isfinite(value) for value in
                (float(item) if item is not None else None for item in standard)))
        covariance_values = covariance_mm2.tolist() if covariance_mm2 is not None else None
        uncertainty = {"availability": "AVAILABLE" if displacement_uncertainty_available else "NOT_PROVIDED",
            "scope": uncertainty_scope if displacement_uncertainty_available else "NOT_PROVIDED",
            "unit": "mm", "covariance_availability": "AVAILABLE" if covariance_values is not None else "NOT_PROVIDED",
            "covariance_scope": ("PER_PIXEL_FULL_TEMPORAL_COVARIANCE_CONDITIONAL_ON_DECLARED_INPUTS; CROSS_PIXEL_COVARIANCE_NOT_PROVIDED"
                if covariance_values is not None else "NOT_PROVIDED"),
            "covariance_unit": "mm^2", "covariance_mm2": covariance_values}
        velocity_uncertainty = {"availability": "AVAILABLE" if velocity_std_mm_year is not None else "NOT_PROVIDED",
            "value_mm_year": velocity_std_mm_year,
            "scope": uncertainty_scope if selected["kind"] == "sbas" else
                "PER_POINT_VELOCITY_FIT_STANDARD_ERROR; NOT A JOINT TEMPORAL COVARIANCE"}
        snapshot = {"schema_version": "insar-observation-bundle/1",
            "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
            "product": {"job_id": job_id, "product_index": product_index, "kind": selected["kind"],
                "directory": selected["directory"],
                "engine_receipt": {"name": completed_product["receipt"],
                    "sha256": completed_product["receipt_sha256"]},
                "data_artifact": {"name": completed_product["data"],
                    "sha256": completed_product["data_sha256"], "bytes": completed_product["data_bytes"]}},
            "selection": {"spatial": spatial_selector,
                "temporal": {"kind": "explicit_product_date_labels", "date_labels": [str(value) for value in labels],
                    "axis_time_basis": time_basis,
                    "acquisition_instants_utc": [value or None for value in exact_instants]}},
            "processing": {"engine": engine_identity,
                "configuration_sha256": configuration_sha256,
                "input_sha256": (metadata.get("input", {}).get("sha256") if isinstance(metadata.get("input"), dict)
                    else metadata.get("input_sha256")),
                "job_request_sha256": record.get("request_sha256"),
                "result_sha256": completion.get("result_sha256"),
                "pipeline_receipt_sha256": completion.get("pipeline_receipt_sha256")},
            "artifacts": sorted(artifacts, key=lambda item: (item["role"], item["name"], item["sha256"])),
            "geometry_time_contract": contract,
            "grid": {"grid_id": grid_id, "contract": grid},
            "time": {"axis_time_basis": time_basis, "date_labels": [str(value) for value in labels],
                "acquisition_instants_utc": [value or None for value in exact_instants],
                "temporal_reference": (reference.get("epoch_date", reference.get("epoch"))
                    if isinstance(reference, dict) else None)},
            "spatial": {**spatial_snapshot, "los_geometry_contract": los, "los_geometry": los_geometry},
            "spatial_reference": reference,
            "measurement": {"displacement_unit": "mm",
                "displacement_positive": "toward_satellite" if los_positive == "towards_satellite" else los_positive,
                "declared_unit_conversion": {"input_unit": displacement_unit if selected["kind"] == "sbas" else "mm",
                    "output_unit": "mm", "scale": displacement_scale,
                    "lineage": contract.get("processing_lineage", "Applied only the product-declared native HDF5 unit conversion.")
                        if isinstance(contract, dict) else "Applied only the product-declared native HDF5 unit conversion."},
                "velocity_conversion": {"input_unit": velocity_unit if selected["kind"] == "sbas" else "mm/year",
                    "output_unit": "mm/year", "scale": velocity_scale},
                "velocity_mm_year": velocity_mm_year,
                "velocity_uncertainty": velocity_uncertainty,
                "displacement_uncertainty": uncertainty},
            "metadata": {"component_datum": str(component_datum), "component_label": component_label,
                "fit_ok": bool(fit_ok), "mask_semantics": {**mask, **selected_mask}},
            "epochs": epochs}
        bundle = make_bundle(snapshot)
        unchanged_product(selected, directory, path, identity)
        unchanged_contract(contract_identity)
        for _, geometry_path, asset_identity in geometry_identity:
            if file_identity(geometry_path) != asset_identity:
                raise ValueError("Geometry asset changed while exporting the observation")
        return bundle

    @app.get("/api/jobs/{job_id}/observations.csv")
    @app.get("/api/jobs/{job_id}/observations.xlsx")
    @app.get("/api/jobs/{job_id}/observations.bundle.json")
    @app.get("/api/jobs/{job_id}/observations.bundle.h5")
    def export_observation(job_id: str, request: Request, product_index: int = 0,
                           row: int | None = None, column: int | None = None,
                           point_index: int | None = None, point_id: str | None = None,
                           date_label: list[str] | None = Query(default=None)):
        bundle = observation_bundle(job_id, product_index, row, column, point_index, point_id,
            date_label, request.url.path.endswith((".bundle.json", ".bundle.h5")))
        if request.url.path.endswith(".bundle.json"):
            payload, media_type, suffix = encode_json(bundle), "application/json; charset=utf-8", "bundle.json"
        elif request.url.path.endswith(".bundle.h5"):
            payload, media_type, suffix = encode_hdf5(bundle), "application/x-hdf5", "bundle.h5"
        elif request.url.path.endswith(".xlsx"):
            payload, media_type, suffix = (encode_xlsx(bundle),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx")
        else:
            payload, media_type, suffix = encode_csv(bundle), "text/csv; charset=utf-8", "csv"
        return Response(payload, media_type=media_type, headers={
            "content-disposition": f'attachment; filename="insar-observation-{job_id}.{suffix}"',
            "x-insar-bundle-sha256": bundle["bundle_sha256"]})

    @app.post("/api/jobs/{job_id}/selection-exports")
    def start_selection_export(job_id: str, body: dict):
        from .bulk_observations import validate_selection, write_selection
        index, fmt, selection = body.get("product_index"), body.get("format"), body.get("selection")
        if type(index) is not int or fmt not in {"csv", "xlsx"}:
            raise ValueError("Choose a product and CSV or XLSX")
        selected, directory, path, metadata, identity, contract_identity = product(job_id, index)
        validate_selection(selection, selected["kind"])
        project_id = body.get("project_id")
        if not isinstance(project_id, str):
            raise ValueError("Select a project")
        try:
            manifest, _ = project_store.get(project_id)
        except KeyError as exc:
            raise ValueError("Unknown project") from exc
        record = get_job(job_id)
        if job_id not in manifest.get("run_ids", []) and record.get("project_id") != project_id:
            raise ValueError("The selected run does not belong to this project")
        project = {"id": project_id, "name": manifest.get("name")}
        token = secrets.token_hex(16)
        destination = Path(export_directory.name) / (token + (".zip" if fmt == "csv" else ".xlsx"))
        cancel = threading.Event()
        task = {"state": "RUNNING", "phase": 0, "scanned": 0, "total": None,
                "points": None, "error": None, "cancel": cancel, "path": destination}

        def progress(phase, scanned, total):
            with export_lock:
                task.update(phase=phase, scanned=scanned, total=total)

        def run():
            try:
                import h5py
                with h5py.File(path, "r") as source:
                    labels = (list(metadata["dates"]) if selected["kind"] == "sbas" else
                              [value.decode("ascii") for value in source["dates"][:]])
                if not labels:
                    raise ValueError("Product has no acquisition dates")
                chunks = [labels[i:i + MAX_BUNDLE_EPOCHS] for i in range(0, len(labels), MAX_BUNDLE_EPOCHS)]
                if selected["kind"] == "sbas":
                    selector = {"row": 0, "column": 0}
                else:
                    selector = {"point_index": 0, "bundle_route": False}
                template = observation_bundle(job_id, index, date_label=chunks[0], **selector)
                for chunk in chunks[1:]:
                    part = observation_bundle(job_id, index, date_label=chunk, **selector)
                    for key in ("date_labels", "acquisition_instants_utc"):
                        template["time"][key].extend(part["time"][key])
                template["export_project"] = project
                uncertainty = metadata.get("uncertainty", {})
                template["export_uncertainty_available"] = (isinstance(uncertainty, dict)
                    and uncertainty.get("formal_standard_deviations_available") is True)
                geometry_source = geometry_identity = None
                contract = metadata.get("geometry_time_contract")
                if selected["kind"] == "sbas" and isinstance(contract, dict) and contract.get("geometry_asset"):
                    assets = verified_geometry_assets(record, selected, contract)
                    matches = [(p, ident) for asset, p, ident in assets if asset is contract["geometry_asset"]]
                    if len(matches) != 1:
                        raise ValueError("Verified geometry grid is missing or ambiguous")
                    geometry_source, geometry_identity = matches[0]
                count = write_selection(destination, path, template, selection, fmt, progress, cancel.is_set,
                                        geometry_source=geometry_source)
                if geometry_source is not None and file_identity(geometry_source) != geometry_identity:
                    raise ValueError("Geometry grid changed while exporting")
                if cancel.is_set():
                    raise ValueError("Export cancelled")
                unchanged_product(selected, directory, path, identity)
                unchanged_contract(contract_identity)
                with export_lock:
                    task.update(state="COMPLETED", points=count)
            except Exception as exc:
                destination.unlink(missing_ok=True)
                with export_lock:
                    task.update(state="CANCELLED" if cancel.is_set() else "FAILED", error=str(exc))

        thread = threading.Thread(target=run, name="sarvex-selection-export", daemon=True)
        task["thread"] = thread
        with export_lock:
            if any(item["state"] == "RUNNING" for item in export_tasks.values()):
                raise HTTPException(409, "An export is already running")
            for old_token, old in list(export_tasks.items()):
                if len(export_tasks) < 8:
                    break
                try:
                    old["path"].unlink(missing_ok=True)
                except OSError:
                    continue
                del export_tasks[old_token]
            if len(export_tasks) >= 8:
                raise HTTPException(409, "Export storage is busy")
            export_tasks[token] = task
            thread.start()
        return {"id": token, "state": "RUNNING"}

    def selection_export_task(token):
        task = export_tasks.get(token)
        if task is None:
            raise HTTPException(404, "Unknown export")
        return task

    @app.get("/api/selection-exports/{token}")
    def selection_export_status(token: str):
        with export_lock:
            task = selection_export_task(token)
            return {key: task[key] for key in ("state", "phase", "scanned", "total", "points", "error")}

    @app.post("/api/selection-exports/{token}/cancel")
    def cancel_selection_export(token: str):
        with export_lock:
            task = selection_export_task(token)
            if task["state"] == "RUNNING":
                task["cancel"].set()
            return {"state": task["state"]}

    @app.get("/api/selection-exports/{token}/download")
    def download_selection_export(token: str):
        with export_lock:
            task = selection_export_task(token)
            if task["state"] != "COMPLETED":
                raise HTTPException(409, "Export is not ready")
            path = task["path"]
        return FileResponse(path, filename="sarvex-selection" + path.suffix)

    @app.get("/api/jobs/{job_id}/log")
    def log_tail(job_id: str):
        record = get_job(job_id)
        root = Path(record["output_directory"]).parent
        relative = record.get("worker_log_path", "worker.log")
        if not isinstance(relative, str) or Path(relative).is_absolute() or ".." in Path(relative).parts:
            raise ValueError("Job log path is invalid")
        path = root / relative
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("Job log escapes its local journal")
        if not path.is_file():
            return {"text": ""}
        file_identity(path)
        with path.open("rb") as stream:
            stream.seek(max(0,path.stat().st_size-65536))
            return {"text": stream.read(65536).decode("utf-8", errors="replace")}

    @app.post("/api/shutdown")
    def shutdown():
        app.state.request_shutdown()
        return {"state": "SHUTTING_DOWN"}

    return app


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-directory", type=Path, default=default_data_directory())
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--connection-file", type=Path, help="Private launch details for local integration tests")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("port must be 0..65535")
    with _desktop_streams(args.data_directory):
        return _run_server(args)


def _run_server(args):
    import uvicorn
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", args.port))
    listener.listen(128)
    origin = "http://127.0.0.1:" + str(listener.getsockname()[1])
    token = secrets.token_urlsafe(32)
    app = create_desktop_app(args.data_directory, bootstrap_token=token, origin=origin)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", access_log=False, log_level="warning", proxy_headers=False))
    app.state.request_shutdown = lambda: setattr(server, "should_exit", True)
    def launch():
        while not server.started and not server.should_exit:
            time.sleep(0.05)
        if not server.started:
            return
        url = origin + "/bootstrap?token=" + token
        if args.connection_file:
            args.connection_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            atomic_json(args.connection_file, {"origin": origin, "bootstrap_url": url})
            if os.name != "nt":
                args.connection_file.chmod(0o600)
        if not args.no_browser:
            webbrowser.open(url)
        print("SARVEX InSAR Desktop: " + origin, flush=True)
    launch_thread = threading.Thread(target=launch, name="desktop-launch", daemon=True)
    launch_thread.start()
    try:
        server.run(sockets=[listener])
    finally:
        server.should_exit = True
        launch_thread.join(timeout=2)
        listener.close()
        if args.connection_file:
            args.connection_file.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
