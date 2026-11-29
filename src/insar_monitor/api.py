"""Local metadata API. SAR computation and authentication are deliberately absent."""
from contextlib import asynccontextmanager
from pathlib import Path
import logging
import time
import uuid
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from .catalogue import AsfCatalogue, CatalogueUnavailable
from .config import load_settings
from .logging_setup import configure_logging
from .models import DiscoveryResult, SearchRequest
from .planning import build_burst_plan
from .quality_admission import assess_scoped_science_admission
from .subset import prepare_subset

logger=logging.getLogger("insar_monitor.api")

@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging(load_settings().log_level)
    yield

app=FastAPI(title="InSAR Monitor - Sentinel-1 discovery",version="0.3.0",lifespan=lifespan,
            description="M0.1: real ASF metadata adapter, stack screening and burst subset preparation. No deformation simulation.")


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
        response.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'"
    logger.info("request_completed",extra={"request_id":request_id,"status_code":response.status_code,
                                          "elapsed_ms":round((time.monotonic()-start)*1000)})
    return response


@app.exception_handler(OSError)
async def storage_error(request: Request, exc: OSError):
    logger.error("local_storage_failure",extra={"error_type":type(exc).__name__})
    return JSONResponse(status_code=500,content={"detail":"Local evidence storage failed. No successful run has been recorded."})


@app.get("/health")
def health() -> dict:
    return {"status":"ok","stage":"M0.1","end_to_end_insar_available":False,
            "implemented":["asf_http_metadata","slc_stack_screening","burst_subset_preparation","offline_replay"],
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


@app.post("/v1/subsets/prepare")
def subset(discovery: DiscoveryResult,provider: AsfCatalogue=Depends(catalogue)):
    try: return prepare_subset(discovery,provider)
    except CatalogueUnavailable as exc: raise HTTPException(503,str(exc)) from exc
    except ValueError as exc: raise HTTPException(422,str(exc)) from exc


@app.post("/v1/plans/bursts")
def burst_plan(discovery: DiscoveryResult):
    try: return build_burst_plan(discovery)
    except ValueError as exc: raise HTTPException(422,str(exc)) from exc


@app.post("/v1/processing/runs")
def not_implemented():
    raise HTTPException(501,"PS/SBAS processing is not implemented. No dummy product will be created.")

app.mount("/ui",StaticFiles(directory=Path(__file__).parent/"web",html=True),name="ui")
