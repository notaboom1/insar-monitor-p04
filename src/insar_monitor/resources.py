"""Resolve and verify required package data for source, wheel and private runtime."""
from __future__ import annotations

from contextlib import ExitStack
from importlib.resources import as_file, files
import atexit
import hashlib
import json
from pathlib import Path
from pathlib import PurePosixPath

FERNANDINA_MANIFEST_SHA256 = "07114de822d6b62227b3865a2b593802b7ef5987d8199af86272e31d0bcb9b30"
_RESOURCE_STACK = ExitStack()
atexit.register(_RESOURCE_STACK.close)
_FERNANDINA_DIRECTORY: Path | None = None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def fernandina_fixture_directory() -> Path:
    """Return the mandatory attributed real-data regression fixture.

    The package resource is materialized for the lifetime of this process when
    the importer is not filesystem-backed. Every declared fixture file is
    checked against the pinned manifest before a caller can use it.
    """
    global _FERNANDINA_DIRECTORY
    if _FERNANDINA_DIRECTORY is None:
        resource = files("insar_monitor").joinpath("desktop_examples", "fernandina")
        directory = Path(_RESOURCE_STACK.enter_context(as_file(resource))).resolve()
        manifest_path = directory / "manifest.json"
        if not manifest_path.is_file() or manifest_path.is_symlink():
            raise FileNotFoundError("Required bundled Fernandina manifest is missing")
        manifest_bytes = manifest_path.read_bytes()
        if hashlib.sha256(manifest_bytes).hexdigest() != FERNANDINA_MANIFEST_SHA256:
            raise ValueError("Bundled Fernandina manifest differs from its pinned identity")
        manifest = json.loads(manifest_bytes)
        if manifest.get("schema") != "native-sbas-real-regression/1" or manifest.get("scientific_acceptance") is not False:
            raise ValueError("Bundled Fernandina manifest has an unsupported contract")
        for record in manifest.get("files", []):
            relative = PurePosixPath(record.get("path", ""))
            if relative.is_absolute() or not relative.parts or ".." in relative.parts:
                raise ValueError("Bundled Fernandina manifest contains an unsafe path")
            path = directory.joinpath(*relative.parts)
            if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(directory):
                raise FileNotFoundError(f"Required bundled Fernandina file is missing: {relative.as_posix()}")
            if path.stat().st_size != record.get("bytes") or _sha256(path) != record.get("sha256"):
                raise ValueError(f"Bundled Fernandina file failed its manifest check: {relative.as_posix()}")
        _FERNANDINA_DIRECTORY = directory
    return _FERNANDINA_DIRECTORY
