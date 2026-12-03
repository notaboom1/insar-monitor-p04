"""Native desktop profile: loopback UI, local jobs, bundled numerical engines.

The browser displays the UI; all processing happens in an isolated local worker.
No WSL, MATLAB, conda, Docker, MintPy executable or remote service is required.
"""
from __future__ import annotations

import argparse
import csv
from contextlib import asynccontextmanager, contextmanager
from datetime import date, datetime, timezone
import importlib.metadata
import io
import math
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import time
import webbrowser

import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from .desktop_jobs import (LocalJobQueue, QueueUnavailableError, atomic_json, file_identity,
                           owned_product_directory, parse_json, read_json, sha256_file)


def _secure_equal(left, right):
    return isinstance(left, str) and left.isascii() and secrets.compare_digest(left, right)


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
                    "content-security-policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"}.items())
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
            if len(lengths[0]) > 10 or int(lengths[0]) > 1024**2:
                return await refuse(413, "Request exceeds 1 MiB")
            declared, total, chunks = int(lengths[0]), 0, []
            while True:
                message = await receive()
                if message["type"] != "http.request":
                    return await refuse(400, "Incomplete request body")
                chunk = message.get("body", b"")
                total += len(chunk)
                if total > 1024**2:
                    return await refuse(413, "Request exceeds 1 MiB")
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
                    parse_json(body, 1024**2)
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


def default_data_directory():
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
    verified_cache = {}
    cache_lock = threading.Lock()

    @asynccontextmanager
    async def lifespan(app):
        queue.start()
        try:
            yield
        finally:
            queue.close()

    app = FastAPI(title="InSAR Monitor Desktop", version="0.2.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.queue = queue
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

    @app.get("/")
    def index():
        return FileResponse(web / "index.html")

    @app.get("/api/capabilities")
    def capabilities():
        from isce2_s1._native import backend_info
        from psinsar.native import native_status
        from .resources import fernandina_fixture_directory
        example = fernandina_fixture_directory() / "crop.h5"
        examples = [{"id": "fernandina", "label": "Fernandina · справжні дані", "input": str(example.resolve()),
                     "input_format": "native", "reference_pixel": [16, 16], "reference_epoch": "2014-12-13",
                     "uncertainty_mode": "residual_iid", "coherence_min": .3}]
        from .processing.native_sbas_workflow import ENGINE_VERSION
        from .processing.isce2_scene_embedded import installed_scene_build_digest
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
            "jobs_directory": str(queue.root), "scientific_readiness": "NOT_VALIDATED",
            "corrections": corrections,
            "correction_backends": {"solid_earth_tide": {"package": "pyTMD", "required_version": "3.1.0",
                                      "installed_version": versions["pyTMD"], "available": tide_available}},
            "versions": versions}

    @app.get("/api/files")
    def files(directory: str = ""):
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
                if is_directory or entry.suffix.lower() in (".h5", ".hdf5", ".npz", ".json", ".npy", ".tif", ".tiff", ".eof", ".zip", ".safe", ".mat"):
                    entries.append({"name": entry.name, "path": str(entry), "directory": is_directory,
                                    "bytes": None if is_directory else entry.stat().st_size})
            except OSError:
                continue
        drives = [str(Path(f"{c}:/")) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.name == "nt" and Path(f"{c}:/").exists()]
        return {"directory": str(path), "parent": str(path.parent), "drives": drives,
                "entries": sorted(entries, key=lambda e: (not e["directory"], e["name"].casefold()))}

    @app.post("/api/inspect")
    def inspect(body: dict):
        if body.get("kind", "sbas") != "sbas":
            raise ValueError("Header inspection accepts native or MintPy SBAS inputs")
        if not isinstance(body.get("input"), str) or not body["input"]:
            raise ValueError("A local input file path is required")
        from .processing.native_sbas_io import StackReader
        with StackReader(body["input"], input_format=body.get("input_format", "native")) as reader:
            return {"shape": list(reader.shape), "dates": list(reader.dates), "time_basis": reader.time_basis,
                "components": reader.has_components, "coherence": reader.has_coherence,
                "uncertainty": reader.uncertainty_type,
                "uncertainty_reference_pixel": reader.uncertainty_reference_pixel,
                "wavelength_m": reader.wavelength_m, "metadata": reader.metadata}

    @app.post("/api/preflight")
    def preflight(body: dict):
        if set(body) != {"specification"}:
            raise ValueError("Supply exactly one native job specification")
        from .processing.native_pipeline import preflight_native_job
        return _json_safe(preflight_native_job(body["specification"]))

    @app.get("/api/jobs")
    def jobs():
        return {"jobs": queue.list(), "queue_status": queue.health()}

    @app.post("/api/jobs", status_code=201)
    def submit(body: dict):
        return queue.submit(body.get("specification"), label=body.get("label", ""))

    def get_job(job_id):
        try:
            return queue.get(job_id)
        except KeyError as exc:
            raise HTTPException(404, "Unknown job") from exc

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str):
        return get_job(job_id)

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
        if expected.get("kind") != selected["kind"] or expected.get("directory") != selected["directory"]:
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
        return selected, directory, data_path, metadata, identity

    def unchanged_product(selected, directory, path, identity):
        receipt = directory / ("run.json" if selected["kind"] == "sbas" else
            "tiled_run_state.json" if selected.get("execution", {}).get("mode") == "tiled" else "run_state.json")
        if tuple(file_identity(p) for p in (receipt, path)) != identity:
            raise ValueError("Completed artifact changed while reading the preview")

    @app.get("/api/jobs/{job_id}/map")
    def map_data(job_id: str, product_index: int = 0):
        selected, directory, path, metadata, identity = product(job_id, product_index)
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
                geographic = grid.get("kind") == "geographic"
                payload = {"kind": "raster", "values_mm_year": values, "step": step,
                    "full_shape": [height,width], "dates": metadata["dates"], "reference": metadata["reference"],
                    "coordinates": "geographic_grid" if geographic else "radar_grid_row_column",
                    "coordinate_reference": grid.get("coordinate_reference") if geographic else None,
                    "grid_transform": ({key: grid[key] for key in ("west", "north", "x_step", "y_step")}
                        if geographic and all(key in grid for key in ("west", "north", "x_step", "y_step")) else None),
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
        return _json_safe(payload)

    @app.get("/api/jobs/{job_id}/pixel")
    def pixel_data(job_id: str, product_index: int = 0, row: int = 0, column: int = 0, point_index: int = 0):
        selected, directory, path, metadata, identity = product(job_id, product_index)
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
            else:
                if not 0 <= point_index < len(handle["point_ids"]):
                    raise ValueError("Point is outside the product")
                payload = {"dates": [v.decode() for v in handle["dates"][:]],
                    "displacement_mm": handle["displacement_mm"][point_index],
                    "std_mm": None, "point_id": str(int(handle["point_ids"][point_index])),
                    "velocity_mm_year": float(handle["velocity_mm_year"][point_index]),
                    "velocity_std_mm_year": float(handle["velocity_std_mm_year"][point_index])}
        payload["scientific_readiness"] = "NOT_VALIDATED"
        unchanged_product(selected, directory, path, identity)
        return _json_safe(payload)

    @app.get("/api/jobs/{job_id}/observations.csv")
    def export_observation(job_id: str, product_index: int = 0, row: int | None = None,
                           column: int | None = None, point_index: int | None = None):
        """Export one selected time series with its grid, time, mask and datum."""
        selected, directory, path, metadata, identity = product(job_id, product_index)
        if (selected["kind"] == "sbas" and (row is None or column is None or point_index is not None)
                or selected["kind"] == "ps" and (point_index is None or row is not None or column is not None)):
            raise ValueError("Select exactly one radar pixel or PS point")
        import h5py
        with h5py.File(path, "r") as handle:
            if selected["kind"] == "sbas":
                height, width = handle["timeseries"].shape[1:]
                if not 0 <= row < height or not 0 <= column < width:
                    raise ValueError("Pixel is outside the product")
                labels = metadata["dates"]
                displacement = np.asarray(handle["timeseries"][:, row, column], dtype=float) * 1000
                standard = np.asarray(handle["timeseriesStd"][:, row, column], dtype=float) * 1000
                valid = int(handle["status"][row, column]) == 1
                location = {"row": row, "column": column, "point_id": "", "x_m": "", "y_m": "",
                            "latitude_deg": "", "longitude_deg": ""}
                time_basis = metadata.get("time_basis", "UTC_DATE")
                contract = metadata.get("geometry_time_contract")
                reference = metadata.get("reference", {})
            else:
                if not 0 <= point_index < len(handle["point_ids"]):
                    raise ValueError("Point is outside the product")
                labels = [value.decode("ascii") for value in handle["dates"][:]]
                displacement = np.asarray(handle["displacement_mm"][point_index], dtype=float)
                standard = None
                valid = True
                xy = handle["xy_m"][point_index]
                lonlat = handle["lonlat_deg"][point_index] if "lonlat_deg" in handle else (np.nan, np.nan)
                longitude, latitude = float(lonlat[0]), float(lonlat[1])
                location = {"row": "", "column": "", "point_id": str(int(handle["point_ids"][point_index])),
                            "x_m": float(xy[0]), "y_m": float(xy[1]),
                            "longitude_deg": longitude if np.isfinite(longitude) else "",
                            "latitude_deg": latitude if np.isfinite(latitude) else ""}
                provenance = metadata.get("input_provenance", {})
                contract = provenance.get("geometry_time_contract") if isinstance(provenance, dict) else None
                contract_axis = contract.get("time") if isinstance(contract, dict) else None
                time_basis = contract_axis.get("axis_time_basis", "UTC_DATE") if isinstance(contract_axis, dict) else "UTC_DATE"
                reference = {"epoch": metadata.get("reference_date"), "point_ids": metadata.get("reference_point_ids")}
        geometry_identity = None
        if selected["kind"] == "sbas" and isinstance(contract, dict):
            asset = contract.get("geometry_asset")
            if isinstance(asset, dict) and isinstance(asset.get("sha256"), str):
                relative = asset.get("path_relative_to_job")
                if isinstance(relative, str):
                    if Path(relative).is_absolute() or ".." in Path(relative).parts:
                        raise ValueError("Geometry asset path is invalid")
                    root = Path(get_job(job_id)["output_directory"])
                    geometry_path = root
                    for part in Path(relative).parts:
                        geometry_path /= part
                        if geometry_path.is_symlink():
                            raise ValueError("Geometry asset path follows a symbolic link")
                else:
                    request = queue.request(job_id)
                    source = Path(request["input"]).resolve(strict=True)
                    asset_name = asset.get("name")
                    if not isinstance(asset_name, str) or Path(asset_name).name != asset_name:
                        raise ValueError("Geometry asset name is invalid")
                    geometry_path = source.parent / asset_name
                geometry_identity = file_identity(geometry_path)
                if sha256_file(geometry_path) != asset["sha256"]:
                    raise ValueError("Geometry asset changed after job completion")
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
        exact_instants = []
        contract_time = contract.get("time", {}) if isinstance(contract, dict) else {}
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
            exact_instants = labels
        else:
            exact_instants = [""] * len(labels)
        grid = contract.get("grid", {}) if isinstance(contract, dict) else {}
        mask = contract.get("mask_semantics", {}) if isinstance(contract, dict) else {}
        component_datum = mask.get("component_datum", "") if isinstance(mask, dict) else ""
        grid_id = contract.get("grid_id", "") if isinstance(contract, dict) else ""
        output = io.StringIO(newline="")
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(["job_id", "product", "point_id", "row", "column", "x_m", "y_m",
            "latitude_deg", "longitude_deg",
            "date_label", "axis_time_basis", "acquisition_time_utc", "displacement_mm",
            "standard_deviation_mm", "valid", "los_positive", "reference", "grid_id",
            "component_datum", "mask_semantics", "scientific_readiness"])
        for index, label in enumerate(labels):
            value = float(displacement[index])
            sigma = None if standard is None else float(standard[index])
            row_valid = valid and np.isfinite(value)
            exact = exact_instants[index] if index < len(exact_instants) else ""
            writer.writerow([job_id, selected["directory"], location["point_id"], location["row"], location["column"],
                location["x_m"], location["y_m"], location["latitude_deg"], location["longitude_deg"],
                label, time_basis, exact,
                value if row_valid else "",
                sigma if sigma is not None and np.isfinite(sigma) and row_valid else "",
                "VALID" if row_valid else "EXCLUDED", "toward_satellite", json.dumps(reference, ensure_ascii=False),
                grid_id, component_datum, json.dumps(mask, ensure_ascii=False), "NOT_VALIDATED"])
        unchanged_product(selected, directory, path, identity)
        if geometry_identity is not None and file_identity(geometry_path) != geometry_identity:
            raise ValueError("Geometry asset changed while exporting the observation")
        return Response(output.getvalue().encode("utf-8-sig"), media_type="text/csv; charset=utf-8",
            headers={"content-disposition": f'attachment; filename="insar-observation-{job_id}.csv"'})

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
        print("InSAR Monitor Desktop: " + origin, flush=True)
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
