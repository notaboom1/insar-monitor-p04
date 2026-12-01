#!/usr/bin/env python3
"""Build-time helpers for an offline, private host-application payload.

This tool is never called by the runtime processor. It does not install into the
developer's interpreter or overwrite an existing application's directories.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile


class BundleError(ValueError):
    pass


_REFERENCE_METADATA_ZIP = Path('third_party/s1_reader_metadata/S1A_IW_SLC__1SDV_20200511T135117_20200511T135144_032518_03C421_7768.zip')
_REFERENCE_METADATA_ZIP_SHA256 = 'da3486fccddb5b9a0373febea85dbcfde897a244a9b10365af7fd303da8f4784'
_REFERENCE_METADATA_ZIP_BYTES = 2344330


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024**2), b""):
            digest.update(block)
    return digest.hexdigest()


def _link(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def inventory(root: str | Path, *, excluded=()) -> list[dict]:
    """Hash a regular-file tree and reject symlinks/junctions and case aliases."""
    root = Path(root)
    if _link(root) or not root.is_dir():
        raise BundleError("Payload root must be a regular directory")
    root = root.resolve()
    files, seen = [], set()
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        for name in sorted(dirnames + filenames):
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()
            if _link(path):
                raise BundleError(f"Links and junctions are not allowed: {relative}")
            key = relative.casefold()
            if key in seen:
                raise BundleError(f"Duplicate Windows path: {relative}")
            seen.add(key)
            if path.is_file() and relative not in excluded:
                files.append({"path": relative, "size_bytes": path.stat().st_size,
                              "sha256": sha256(path)})
            elif not path.is_file() and not path.is_dir():
                raise BundleError(f"Special files are unsupported: {relative}")
    return sorted(files, key=lambda item: item["path"])


def manifest(root: str | Path, *, platform: str, python_version: str) -> dict:
    return {"schema_version": "1.0", "kind": "PRIVATE_HOST_RUNTIME_PAYLOAD",
            "platform": platform, "python_version": python_version,
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "contains_python_interpreter": False,
            "runtime_installation_required": False,
            "files": inventory(root, excluded=("payload-manifest.json",))}


def _pe_amd64(data: bytes) -> bool:
    if len(data) < 64 or data[:2] != b"MZ":
        return False
    offset = struct.unpack_from("<I", data, 0x3C)[0]
    return (64 <= offset <= len(data) - 6 and data[offset:offset + 4] == b"PE\0\0"
            and struct.unpack_from("<H", data, offset + 4)[0] == 0x8664)


def validate_windows_wheel(path: str | Path) -> dict:
    """Reject platform-neutral/mislabeled or foreign-native module wheels."""
    path = Path(path)
    if not path.name.endswith("-win_amd64.whl") or not path.name.startswith("isce2_s1-"):
        raise BundleError("Module wheel must have a win_amd64 platform tag")
    try:
        with zipfile.ZipFile(path) as archive:
            names, native = set(), None
            wheel_metadata = []
            for item in archive.infolist():
                parts = PurePosixPath(item.filename).parts
                if not parts or item.filename.startswith("/") or "\\" in item.filename or any(p in {"..", "."} or ":" in p for p in parts):
                    raise BundleError("Unsafe wheel member path")
                key = item.filename.casefold()
                if key in names:
                    raise BundleError("Duplicate wheel path")
                names.add(key)
                if stat.S_ISLNK(item.external_attr >> 16):
                    raise BundleError("Wheel contains a symlink")
                if item.filename.endswith((".so", ".dylib")):
                    raise BundleError("Windows module wheel contains a foreign library")
                if item.filename == "isce2_s1/lib/isce2_s1_native.dll":
                    native = archive.read(item)
                if item.filename.endswith(".dist-info/WHEEL"):
                    wheel_metadata.append(archive.read(item).decode("utf-8"))
            if native is None or not _pe_amd64(native):
                raise BundleError("Wheel lacks an AMD64 PE native library")
            if len(wheel_metadata) != 1 or "win_amd64" not in wheel_metadata[0]:
                raise BundleError("Wheel metadata and filename platform disagree")
    except (OSError, zipfile.BadZipFile, UnicodeError) as exc:
        raise BundleError("Invalid module wheel") from exc
    return {"filename": path.name, "sha256": sha256(path), "native_machine": "AMD64"}


def _pinned_requirements(path: Path) -> list[str]:
    pins = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if not re.fullmatch(r"[A-Za-z0-9_.-]+==[A-Za-z0-9_.+!-]+", line):
            raise BundleError("Offline runtime requirements must contain exact pins only")
        pins.append(line)
    if not pins:
        raise BundleError("Runtime requirements are empty")
    return pins


def stage_payload(wheelhouse: str | Path, module_wheel: str | Path, destination: str | Path,
                  requirements: str | Path, *, python_version: str,
                  python_executable: str | Path = sys.executable) -> dict:
    """Install compatible local wheels into a new private folder using pip offline.

    Target platform is Windows AMD64, CPython 3.12/3.13. A Linux build machine can
    stage these bytes but cannot validate execution of the resulting Windows DLL.
    The host supplies its own private CPython or freezes this payload with itself.
    """
    if python_version not in {"3.12", "3.13"}:
        raise BundleError("Supported target CPython versions are 3.12 and 3.13")
    wheelhouse = Path(wheelhouse).resolve(strict=True)
    module_wheel = Path(module_wheel).resolve(strict=True)
    requirements = Path(requirements).resolve(strict=True)
    destination = Path(destination).absolute()
    if destination.exists() or _link(destination):
        raise BundleError("Payload destination must not exist")
    if not wheelhouse.is_dir():
        raise BundleError("wheelhouse must be a directory")
    # All candidate wheels are inventoried before invoking pip, retaining hashes.
    wheel_inventory = inventory(wheelhouse)
    module_identity = validate_windows_wheel(module_wheel)
    pins = _pinned_requirements(requirements)
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".isce2-payload-", dir=destination.parent))
    try:
        environment = {**os.environ, "PIP_CONFIG_FILE": os.devnull,
                       "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PYTHONNOUSERSITE": "1"}
        argv = [str(python_executable), "-m", "pip", "install", "--no-index", "--no-cache-dir", "--no-deps",
                "--only-binary=:all:", "--no-compile", "--find-links", str(wheelhouse),
                "--platform", "win_amd64", "--python-version", python_version,
                "--implementation", "cp", "--abi", "cp" + python_version.replace(".", ""),
                "--target", str(staging), str(module_wheel), *pins]
        subprocess.run(argv, env=environment, check=True)
        native = staging / "isce2_s1/lib/isce2_s1_native.dll"
        if not native.is_file() or not _pe_amd64(native.read_bytes()):
            raise BundleError("Staged payload lacks a native AMD64 library")
        body = manifest(staging, platform="win_amd64", python_version=python_version)
        body["module_wheel"] = module_identity
        body["wheelhouse"] = wheel_inventory
        body["runtime_requirements"] = pins
        body["execution_checked"] = False
        (staging / "payload-manifest.json").write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
        # The temporary directory and target share a filesystem. Refuse any
        # destination created in the meantime rather than merging host files.
        if destination.exists():
            raise BundleError("Payload destination appeared during staging")
        staging.rename(destination)
        return body
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def copy_sources(source: str | Path, destination: str | Path) -> None:
    """Copy a clean build tree, omitting locally built platform binaries."""
    source = Path(source).resolve(strict=True)
    destination = Path(destination).absolute()
    if destination.exists():
        raise BundleError("Build source destination must not exist")
    if source in destination.parents and destination.relative_to(source).parts[0] not in {"build", "dist"}:
        raise BundleError("An in-tree build destination must be under build/ or dist/")
    ordinary_ignored = shutil.ignore_patterns(".git", ".pytest_cache", "__pycache__", "build", "dist",
                                              "*.egg-info", "*.so", "*.dll", "*.dylib", "*.pyd", "*.pyc", "*.zip")
    def ignored(directory, names):
        omit = ordinary_ignored(directory, names)
        # Preserve exactly the authenticated metadata-only reference fixture.
        # Unrelated distribution archives remain excluded from the build tree.
        for name in tuple(omit):
            candidate = Path(directory)/name
            if candidate.relative_to(source) == _REFERENCE_METADATA_ZIP:
                if (_link(candidate) or not candidate.is_file()
                        or candidate.stat().st_size != _REFERENCE_METADATA_ZIP_BYTES
                        or sha256(candidate) != _REFERENCE_METADATA_ZIP_SHA256):
                    raise BundleError('Pinned Sentinel metadata ZIP differs from its authenticated source')
                omit.remove(name)
        return omit
    # Check the selected tree without dereferencing links during copy.
    for directory, dirs, files in os.walk(source, followlinks=False):
        omit = ignored(directory, dirs + files)
        dirs[:] = [name for name in dirs if name not in omit]
        for name in dirs + [f for f in files if f not in omit]:
            if _link(Path(directory) / name):
                raise BundleError("Source tree contains a link; supply regular source files")
    shutil.copytree(source, destination, ignore=ignored)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    stage = commands.add_parser("stage")
    stage.add_argument("--wheelhouse", required=True)
    stage.add_argument("--wheel", required=True)
    stage.add_argument("--destination", required=True)
    stage.add_argument("--requirements", default=str(Path(__file__).resolve().parents[1] / "requirements-windows.lock"))
    stage.add_argument("--python-version", choices=["3.12", "3.13"], required=True)
    stage.add_argument("--python", default=sys.executable)
    check = commands.add_parser("check-wheel")
    check.add_argument("wheel")
    copy = commands.add_parser("copy-sources")
    copy.add_argument("source")
    copy.add_argument("destination")
    tree = commands.add_parser("manifest")
    tree.add_argument("directory")
    tree.add_argument("--python-version", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "stage":
            result = stage_payload(args.wheelhouse, args.wheel, args.destination, args.requirements,
                                   python_version=args.python_version, python_executable=args.python)
            print(json.dumps({"destination": str(Path(args.destination).absolute()),
                              "files": len(result["files"]), "execution_checked": False}))
        elif args.command == "check-wheel":
            print(json.dumps(validate_windows_wheel(args.wheel), indent=2))
        elif args.command == "copy-sources":
            copy_sources(args.source, args.destination)
        else:
            print(json.dumps(manifest(args.directory, platform="win_amd64", python_version=args.python_version), indent=2))
    except (BundleError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f"Bundle preparation failed: {exc}\n")


if __name__ == "__main__":
    main()
