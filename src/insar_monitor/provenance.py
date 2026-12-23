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


_SOURCE_SUFFIXES = {".py", ".html", ".css", ".js"}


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


def source_identity(root: Path | None = None) -> dict[str, Any]:
    """Return a deterministic identity for executable/package source.

    Installed distributions hash the complete package tree.  A checkout may
    additionally pass its root to bind tracked scripts and build configuration.
    Runtime output, caches, ``work/`` and review evidence are deliberately not
    inputs to this identity.
    """
    package = Path(__file__).resolve().parent
    roots: list[tuple[str, Path]] = [("src/insar_monitor", package)]
    if root is not None:
        checkout = Path(root).resolve()
        expected = checkout / "src" / "insar_monitor"
        if package != expected.resolve():
            raise ValueError("The supplied checkout root does not own the imported package")
        scripts = checkout / "scripts"
        if scripts.is_dir():
            roots.append(("scripts", scripts))
    entries: list[tuple[str, bytes]] = []
    for prefix, tree in roots:
        for path in tree.rglob("*"):
            if path.is_file() and path.suffix.lower() in _SOURCE_SUFFIXES and "__pycache__" not in path.parts:
                relative = Path(prefix) / path.relative_to(tree)
                entries.append((relative.as_posix(), path.read_bytes()))
    if root is not None:
        config = Path(root).resolve() / "pyproject.toml"
        if config.is_file():
            entries.append(("pyproject.toml", config.read_bytes()))
    entries.sort(key=lambda item: item[0])
    digest = sha256(b"".join(name.encode("utf-8") + b"\0" + data + b"\0" for name, data in entries))
    return {"sha256": digest, "files": len(entries), "paths": [name for name, _ in entries]}


def code_hash() -> str:
    return source_identity()["sha256"]


class RunStore:
    def __init__(self, root: Path, request: dict, *, source_hash: str | None = None):
        self.run_id = uuid.uuid4().hex
        self.path = root / self.run_id
        self.path.mkdir(parents=True, exist_ok=False)
        self.responses: list[dict] = []
        self.manifest = {"schema_version": "0.2", "run_id": self.run_id,
                         "kind": "METADATA_SEARCH", "status": "RUNNING",
                         "started_at": datetime.now(timezone.utc).isoformat(),
                         "code_sha256": source_hash or code_hash(), "python": platform.python_version(),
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
        result["provenance"] = {**result.get("provenance", {}), "run_id": self.run_id, "mode": "LIVE_CATALOGUE_REQUEST",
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
