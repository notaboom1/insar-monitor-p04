"""A blocked-optional-import subprocess exercises the metadata-only API profile."""
import os
from pathlib import Path
import subprocess
import sys


def test_metadata_api_import_health_and_science_route_without_processing_extras():
    root = Path(__file__).resolve().parents[1]
    code = r'''
import importlib.abc, importlib.util, pathlib, sys
from fastapi.testclient import TestClient

blocked = {"scipy", "h5py", "pyTMD", "psinsar"}
real_find_spec = importlib.util.find_spec
class RejectProcessingImports(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".", 1)[0] in blocked:
            raise ModuleNotFoundError("metadata-only profile blocked optional module " + fullname)
        return None
def base_find_spec(name, package=None):
    if name.split(".", 1)[0] in blocked:
        return None
    return real_find_spec(name, package)
sys.meta_path.insert(0, RejectProcessingImports())
importlib.util.find_spec = base_find_spec
from insar_monitor.api import app
with TestClient(app) as client:
    health = client.get("/health")
    assert health.status_code == 200 and health.json()["status"] == "ok", health.text
    assert health.json()["profile"] == "server_metadata"
    assert health.json()["prepared_ps_stack_processing_available"] is False
    science = client.get("/v1/science/readiness")
    assert science.status_code == 200, science.text
    assert science.json()["scientific_readiness"] == "NOT_VALIDATED", science.text
    assert science.json()["scientific_acceptance"] is False, science.text
    schema = client.get("/openapi.json")
    assert schema.status_code == 200 and "/v1/catalogue/search" in schema.json()["paths"]
    processing = client.post("/v1/processing/runs", json={"stack_path": "missing.h5"})
    assert processing.status_code == 503, processing.text
'''
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(root / "src")
    environment.pop("INSAR_DATA_DIR", None)
    result = subprocess.run([sys.executable, "-c", code], cwd=root, env=environment,
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert result.returncode == 0, result.stdout + result.stderr
