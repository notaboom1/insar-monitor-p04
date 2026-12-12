"""Local metadata API. SAR computation and authentication are deliberately absent."""
from contextlib import asynccontextmanager
from pathlib import Path
import logging
import json
import time
import uuid
from importlib.util import find_spec
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from fastapi.staticfiles import StaticFiles
from .catalogue import AsfCatalogue, CatalogueUnavailable
from .config import load_settings
from .logging_setup import configure_logging
from .models import DiscoveryResult, SearchRequest
from .planning import build_burst_plan
from .quality_admission import assess_scoped_science_admission
from .subset import prepare_subset
from .processing.errors import PSRunError

logger=logging.getLogger("insar_monitor.api")

@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = load_settings()
    configure_logging(settings.log_level)
    app.state.ps_runs = None
    try:
        # Metadata-only installs do not carry the scientific processing stack.
        # Keep those routes available without importing scipy/h5py at module load.
        if find_spec("scipy") is not None and find_spec("h5py") is not None:
            from .processing.ps_jobs import PSRunManager
            app.state.ps_runs = PSRunManager(settings.data_dir)
        yield
    finally:
        manager = getattr(app.state, "ps_runs", None)
        if manager is not None:
            manager.shutdown(wait=True)

app=FastAPI(title="InSAR Monitor - metadata API",version="0.3.0",lifespan=lifespan,
            description="Server metadata profile with optional prepared-PS runs. Full local SAR processing is provided by Native Desktop.")


def catalogue() -> AsfCatalogue:
    return AsfCatalogue()


@app.middleware("http")
async def request_log(request: Request, call_next):
    request_id=uuid.uuid4().hex
    start=time.monotonic()
    response=await call_next(request)
    response.headers["X-Request-ID"]=request_id
    response.headers["X-Content-Type-Options"]="nosniff"
    response.headers["Referrer-Policy"]="no-referrer"
    if request.url.path.startswith("/ui"):
        response.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: https://tile.openstreetmap.org; connect-src 'self'; object-src 'none'; frame-ancestors 'none'"
    logger.info("request_completed",extra={"request_id":request_id,"status_code":response.status_code,
                                          "elapsed_ms":round((time.monotonic()-start)*1000)})
    return response


@app.exception_handler(OSError)
async def storage_error(request: Request, exc: OSError):
    logger.error("local_storage_failure",extra={"error_type":type(exc).__name__})
    return JSONResponse(status_code=500,content={"detail":"Local evidence storage failed. No successful run has been recorded."})


@app.get("/health")
def health(request: Request) -> dict:
    return {"status":"ok","profile":"server_metadata","stage":"M0.3","end_to_end_insar_available":False,
            "prepared_ps_stack_processing_available":getattr(request.app.state, "ps_runs", None) is not None,
            "implemented":["asf_http_metadata","slc_stack_screening","burst_subset_preparation","offline_replay","prepared_ps_stack_runs"],
            "production_ready":False,"asset_download_verified":False,
            "scientific_readiness":"NOT_VALIDATED"}


@app.get("/v1/science/readiness")
def science_readiness() -> dict:
    """Report admission state; this metadata API has no persisted science-run store."""
    return assess_scoped_science_admission(
        expected_scope=None, expected_scope_path=None,
        execution_record=None, execution_record_path=None,
        hdf5_report=None, quality_ledger=None, evidence_root=None,
        evaluator_report=None, evaluator_report_path=None,
    )


@app.post("/v1/catalogue/search",response_model=DiscoveryResult)
def search(query: SearchRequest, bursts: bool=False, provider: AsfCatalogue=Depends(catalogue)):
    try: return provider.search(query,bursts=bursts)
    except CatalogueUnavailable as exc: raise HTTPException(503,str(exc)) from exc
    except ValueError as exc: raise HTTPException(422,str(exc)) from exc


@app.post("/v1/geo/search")
def place_search(body: dict, request: Request):
    if set(body) != {"query"} or not isinstance(body.get("query"), str):
        raise HTTPException(422, "Supply one explicit place-name query")
    if request.client is None or request.client.host not in {"127.0.0.1", "::1"}:
        raise HTTPException(403, "Place lookup is available only from the local UI")
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != str(request.base_url).rstrip("/"):
        raise HTTPException(403, "Cross-origin place lookup is refused")
    from .geocoding import GeocodingUnavailable, search_places
    try:
        return {"results": search_places(body["query"]), "provider": "OpenStreetMap Nominatim"}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except GeocodingUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


@app.post("/v1/subsets/prepare")
def subset(discovery: DiscoveryResult,provider: AsfCatalogue=Depends(catalogue)):
    try: return prepare_subset(discovery,provider)
    except CatalogueUnavailable as exc: raise HTTPException(503,str(exc)) from exc
    except ValueError as exc: raise HTTPException(422,str(exc)) from exc


@app.post("/v1/plans/bursts")
def burst_plan(discovery: DiscoveryResult):
    try: return build_burst_plan(discovery)
    except ValueError as exc: raise HTTPException(422,str(exc)) from exc


class PSRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stack_path: str = Field(min_length=1, max_length=4096)
    config: dict = Field(default_factory=dict)
    tiled: bool = True
    tile_config: dict = Field(default_factory=dict)
    max_memory_mb: int = Field(default=4096, ge=128, le=32768)
    timeout_seconds: int = Field(default=86400, ge=1, le=604800)


def ps_run_manager(request: Request):
    manager = getattr(request.app.state, "ps_runs", None)
    if manager is None or manager._closed:
        raise HTTPException(503, "PS processing requires the installed processing profile (scipy and h5py)")
    return manager


def _run_http_error(exc: PSRunError):
    status = 503 if exc.code == "PS_MANAGER_OWNED" else 404 if exc.code == "PS_RUN_NOT_FOUND" else 409 if exc.code in {
        "PS_RUN_TERMINAL", "PS_RUN_NOT_RESUMABLE", "PS_ARTIFACT_NOT_READY", "PS_RESUME_UNAVAILABLE", "PS_LOG_NOT_READY"
    } else 422 if exc.code.startswith("PS_") else 500
    raise HTTPException(status, str(exc)) from exc


@app.post("/v1/processing/runs", status_code=202)
def create_ps_run(query: PSRunCreate, request: Request):
    try:
        return ps_run_manager(request).submit(**query.model_dump())
    except PSRunError as exc:
        _run_http_error(exc)


@app.get("/v1/processing/runs")
def list_ps_runs(request: Request, limit: int = Query(default=50, ge=1, le=200)):
    return {"runs": ps_run_manager(request).list(limit=limit)}


@app.get("/v1/processing/runs/{run_id}")
def get_ps_run(run_id: str, request: Request):
    try:
        return ps_run_manager(request).get(run_id)
    except PSRunError as exc:
        _run_http_error(exc)


@app.get("/v1/processing/runs/{run_id}/events")
def ps_run_events(run_id: str, request: Request,
                  after: int = Query(default=0, ge=0), limit: int = Query(default=200, ge=1, le=500)):
    try:
        return {"events": ps_run_manager(request).events(run_id, after=after, limit=limit)}
    except PSRunError as exc:
        _run_http_error(exc)


@app.post("/v1/processing/runs/{run_id}/cancel")
def cancel_ps_run(run_id: str, request: Request):
    try:
        return ps_run_manager(request).cancel(run_id)
    except PSRunError as exc:
        _run_http_error(exc)


@app.post("/v1/processing/runs/{run_id}/resume", status_code=202)
def resume_ps_run(run_id: str, request: Request):
    try:
        return ps_run_manager(request).resume(run_id)
    except PSRunError as exc:
        _run_http_error(exc)


@app.get("/v1/processing/runs/{run_id}/artifacts/{name}")
def ps_run_artifact(run_id: str, name: str, request: Request):
    try:
        path = ps_run_manager(request).artifact_path(run_id, name)
    except PSRunError as exc:
        _run_http_error(exc)
    media = {"result_h5": "application/x-hdf5", "csv": "text/csv",
             "geojson": "application/geo+json", "quality_json": "application/json"}[name]
    return FileResponse(path, media_type=media, filename=path.name)


@app.get("/v1/processing/runs/{run_id}/logs")
def ps_run_logs(run_id: str, request: Request, attempt_id: str | None = None):
    try:
        path = ps_run_manager(request).log_path(run_id, attempt_id=attempt_id)
    except PSRunError as exc:
        _run_http_error(exc)
    return FileResponse(path, media_type="text/plain; charset=utf-8", filename=f"worker-{attempt_id or 'latest'}.log")


@app.get("/v1/processing/runs/{run_id}/points/{point_id}/series")
def ps_point_series(run_id: str, point_id: str, request: Request):
    try:
        result_path = ps_run_manager(request).artifact_path(run_id, "result_h5")
    except PSRunError as exc:
        _run_http_error(exc)
    try:
        identifier = int(point_id, 10)
        if not -(2**63) <= identifier <= 2**63 - 1:
            raise ValueError
    except ValueError as exc:
        raise HTTPException(422, "point_id must be a decimal signed 64-bit ID") from exc
    try:
        import h5py
        import numpy as np
        with h5py.File(result_path, "r") as handle:
            attrs = json.loads(handle.attrs["manifest_json"])
            if attrs.get("schema") != "psinsar.result/1" or "point_ids" not in handle:
                raise ValueError("invalid PS result schema")
            ids = handle["point_ids"]
            row = None
            for start in range(0, len(ids), 65536):
                positions = np.flatnonzero(ids[start:start + 65536] == identifier)
                if len(positions):
                    row = start + int(positions[0])
                    break
            if row is None:
                raise KeyError("point ID not found")
            dates = [value.decode("ascii") if isinstance(value, bytes) else str(value)
                     for value in handle["dates"][:]]
            displacement = np.asarray(handle["displacement_mm"][row], dtype=float)
            series = [float(value) if np.isfinite(value) else None for value in displacement]
            velocity = float(handle["velocity_mm_year"][row])
            component = int(handle["component_labels"][row])
            reference_id = str(int(handle["reference_point_ids"][row]))
            fit_ok = bool(handle["fit_ok"][row])
    except KeyError as exc:
        raise HTTPException(404, "PS point ID was not found in this result") from exc
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(422, "PS result file is invalid or unreadable") from exc
    return {"point_id": str(identifier), "dates": dates, "displacement_mm": series,
        "velocity_mm_year": velocity if np.isfinite(velocity) else None,
        "units": {"displacement": "mm", "velocity": "mm/year"},
        "observable": "relative_line_of_sight_towards_satellite",
        "component": component, "reference_point_id": reference_id, "fit_ok": fit_ok,
        "scientific_status": attrs.get("scientific_status", "NOT_INDEPENDENTLY_VALIDATED")}


@app.get("/v1/processing/runs/{run_id}/points")
def ps_run_points(run_id: str, request: Request,
                  limit: int = Query(default=5000, ge=1, le=20000)):
    try:
        result_path = ps_run_manager(request).artifact_path(run_id, "result_h5")
    except PSRunError as exc:
        _run_http_error(exc)
    try:
        import h5py
        import numpy as np
        with h5py.File(result_path, "r") as handle:
            attrs = json.loads(handle.attrs["manifest_json"])
            if attrs.get("schema") != "psinsar.result/1" or "lonlat_deg" not in handle:
                raise ValueError("result has no validated WGS84 coordinates")
            count = len(handle["point_ids"])
            indices = np.linspace(0, count - 1, min(count, limit), dtype=np.int64) if count else np.empty(0, dtype=np.int64)
            ids = handle["point_ids"][indices]
            lonlat = handle["lonlat_deg"][indices]
            velocity = handle["velocity_mm_year"][indices]
            fit_ok = handle["fit_ok"][indices]
            component = handle["component_labels"][indices]
            references = handle["reference_point_ids"][indices]
        points = [{"point_id": str(int(ids[i])), "longitude_deg": float(lonlat[i, 0]),
            "latitude_deg": float(lonlat[i, 1]),
            "velocity_mm_year": float(velocity[i]) if np.isfinite(velocity[i]) else None,
            "fit_ok": bool(fit_ok[i]), "component": int(component[i]),
            "reference_point_id": str(int(references[i]))} for i in range(len(indices))]
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(422, "PS result has no readable WGS84 point map") from exc
    return {"points": points, "point_count": count, "shown_count": len(points),
        "sampled": len(points) < count,
        "units": {"velocity": "mm/year"},
        "observable": "relative_line_of_sight_towards_satellite",
        "scientific_status": attrs.get("scientific_status", "NOT_INDEPENDENTLY_VALIDATED")}

app.mount("/ui",StaticFiles(directory=Path(__file__).parent/"web",html=True),name="ui")
