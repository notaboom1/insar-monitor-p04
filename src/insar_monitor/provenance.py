"""Immutable local evidence for metadata runs. No credentials, no background jobs."""
from __future__ import annotations
import hashlib
import importlib.metadata
import json
import os
import platform
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("xb") as f:
            f.write(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode())
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def code_hash() -> str:
    files = sorted(Path(__file__).parent.glob("*.py"))
    return sha256(b"".join(p.name.encode()+b"\0"+p.read_bytes()+b"\0" for p in files))


class RunStore:
    def __init__(self, root: Path, request: dict):
        self.run_id = uuid.uuid4().hex
        self.path = root / self.run_id
        self.path.mkdir(parents=True, exist_ok=False)
        self.responses: list[dict] = []
        self.manifest = {"schema_version": "0.2", "run_id": self.run_id,
                         "kind": "METADATA_SEARCH", "status": "RUNNING",
                         "started_at": datetime.now(timezone.utc).isoformat(),
                         "code_sha256": code_hash(), "python": platform.python_version(),
                         "request_sha256": sha256(json.dumps(request, sort_keys=True).encode()),
                         "versions": {p: importlib.metadata.version(p) for p in
                                      ("httpx", "pydantic", "shapely", "pyproj")},
                         "responses": self.responses}
        atomic_json(self.path / "request.json", request)
        atomic_json(self.path / "manifest.json", self.manifest)

    def record(self, params: dict, body: bytes, status: int) -> None:
        # Only our fixed public catalogue requests reach this recorder. No headers/tokens.
        name = f"response-{len(self.responses):04d}.json"
        (self.path/name).write_bytes(body)
        self.responses.append({"file": name, "sha256": sha256(body), "bytes": len(body),
                               "status": status, "params": params,
                               "received_at": datetime.now(timezone.utc).isoformat()})
        atomic_json(self.path / "manifest.json", self.manifest)

    def finish(self, result: dict) -> dict:
        result["provenance"] = {"run_id": self.run_id, "mode": "LIVE_CATALOGUE_REQUEST",
                                "code_sha256": self.manifest["code_sha256"],
                                "response_count": len(self.responses)}
        atomic_json(self.path / "result.json", result)
        self.manifest.update(status="COMPLETED", finished_at=datetime.now(timezone.utc).isoformat(),
                             result_sha256=sha256((self.path/"result.json").read_bytes()))
        atomic_json(self.path / "manifest.json", self.manifest)
        return result

    def fail(self, error: Exception) -> None:
        self.manifest.update(status="FAILED", error_type=type(error).__name__,
                             finished_at=datetime.now(timezone.utc).isoformat())
        atomic_json(self.path / "manifest.json", self.manifest)


def verify_run(path: Path) -> dict:
    manifest = json.loads((path/"manifest.json").read_text())
    request = json.loads((path/"request.json").read_text())
    if sha256(json.dumps(request, sort_keys=True).encode()) != manifest["request_sha256"]:
        raise ValueError("Request integrity check failed")
    for entry in manifest["responses"]:
        # Do not let a modified manifest read outside the run directory.
        name = entry["file"]
        if not isinstance(name, str) or Path(name).name != name or not name.startswith("response-"):
            raise ValueError("Invalid response filename")
        if sha256((path/name).read_bytes()) != entry["sha256"]:
            raise ValueError("Response integrity check failed")
    if manifest["status"] != "COMPLETED":
        raise ValueError("Cannot replay an incomplete or failed run")
    if sha256((path/"result.json").read_bytes()) != manifest["result_sha256"]:
        raise ValueError("Result integrity check failed")
    return manifest
