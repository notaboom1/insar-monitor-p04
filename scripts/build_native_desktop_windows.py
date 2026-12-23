"""Build an actual private-runtime Windows ZIP and NSIS installer on Linux.

All inputs must already exist locally. The builder never downloads or installs
software into the user's machine, and never claims to have executed Windows code.
Official embedded CPython, target-compatible wheels, native sources, original
licences and component hashes are included in the resulting distribution.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import email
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
import time
import tomllib
import zipfile

from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version
from native_release_contract import (
    PS_KERNEL_SOURCE, PS_LICENSE, PS_NATIVE_ROOT, PS_NOTICE,
    REQUIRED_NATIVE_RELEASE_INPUTS,
)


PYTHON_VERSION = "3.14.10"
PYTHON_ARCHIVE = "python-3.14.10-embed-amd64.zip"
PYTHON_SHA256 = "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"
ASF_RUNTIME_ARCHIVE = "asf-runtime-windows-x86_64.zip"
ASF_UPSTREAM_VERSION = "2.0.3"
ASF_UPSTREAM_COMMIT = "b5436cea79885bf95bc49114060b906392741917"
ASF_LICENSE_GIT_BLOBS = {
    "licenses/burst2safe/LICENSE": "48c47bb0f19ff0269069b637d670470dc6c5df1b",
    "licenses/burst2safe/CITATION.cff": "753c1039baf0677f69dd6873b7f3c84221360770",
}
NON_RUNTIME_PE_TEMPLATES = {
    "asf_runtime/Lib/site-packages/pip/_vendor/distlib/t32.exe": ("I386", "PE32"),
    "asf_runtime/Lib/site-packages/pip/_vendor/distlib/w32.exe": ("I386", "PE32"),
    "asf_runtime/Lib/site-packages/pip/_vendor/distlib/t64-arm.exe": ("0xaa64", "PE32+"),
    "asf_runtime/Lib/site-packages/pip/_vendor/distlib/w64-arm.exe": ("0xaa64", "PE32+"),
    "asf_runtime/Lib/site-packages/setuptools/cli-32.exe": ("I386", "PE32"),
    "asf_runtime/Lib/site-packages/setuptools/cli.exe": ("I386", "PE32"),
    "asf_runtime/Lib/site-packages/setuptools/cli-arm64.exe": ("0xaa64", "PE32+"),
    "asf_runtime/Lib/site-packages/setuptools/gui-32.exe": ("I386", "PE32"),
    "asf_runtime/Lib/site-packages/setuptools/gui.exe": ("I386", "PE32"),
    "asf_runtime/Lib/site-packages/setuptools/gui-arm64.exe": ("0xaa64", "PE32+"),
}
OPTIONAL_MPI_BLACS_RUNTIME_DLLS = frozenset({
    "Library/bin/mkl_blacs_intelmpi_ilp64.2.dll",
    "Library/bin/mkl_blacs_intelmpi_lp64.2.dll",
    "Library/bin/mkl_blacs_msmpi_ilp64.2.dll",
    "Library/bin/mkl_blacs_msmpi_lp64.2.dll",
})
SYSTEM_DLLS = frozenset(name + ".dll" for name in (
    "kernel32", "kernelbase", "ntdll", "user32", "gdi32", "advapi32", "ws2_32", "mswsock",
    "ole32", "oleaut32", "shell32", "shlwapi", "comdlg32", "comctl32", "crypt32", "bcrypt",
    "bcryptprimitives", "ncrypt", "secur32", "rpcrt4", "userenv", "version", "winmm", "psapi",
    "iphlpapi", "normaliz", "msvcrt", "ucrtbase", "netapi32", "setupapi", "cfgmgr32", "imm32",
    "dbghelp", "powrprof", "wintrust", "winhttp", "dnsapi", "dhcpcsvc", "shcore", "dwmapi", "propsys",
    "cabinet", "msi", "odbc32", "wsock32", "wldap32", "d3dcompiler_47", "d3d11", "dxgi",
))


def digest(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024**2), b""):
            result.update(chunk)
    return result.hexdigest()


def record(path, root=None):
    path = Path(path)
    return {"path": str(path.relative_to(root)) if root else path.name,
            "bytes": path.stat().st_size, "sha256": digest(path)}


def write_json(path, value):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


def safe_member(name):
    path = PurePosixPath(name)
    if (not name or path.is_absolute() or "\\" in name
            or any(part in ("", ".", "..") or part.rstrip(" .") != part
                   or any(ord(c) < 32 or c in '<>:"|?*' for c in part)
                   for part in path.parts)):
        raise ValueError(f"Unsafe archive path: {name!r}")
    reserved = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
    if any(part.split(".", 1)[0].casefold() in reserved for part in path.parts):
        raise ValueError(f"Windows-reserved archive path: {name!r}")
    return path


def extract_zip(archive, destination, *, wheel=False):
    """Wheel spread into a private prefix, with no pip or arbitrary scripts."""
    root = Path(destination)
    seen = {}
    with zipfile.ZipFile(archive) as stream:
        total = sum(entry.file_size for entry in stream.infolist())
        if total > 2 * 1024**3 or len(stream.infolist()) > 100_000:
            raise ValueError("Archive exceeds the build input expansion budget")
        for entry in stream.infolist():
            member = safe_member(entry.filename.rstrip("/"))
            if stat.S_ISLNK(entry.external_attr >> 16):
                raise ValueError("Symlink archive entries are not supported")
            if entry.is_dir():
                continue
            if wheel:
                parts = member.parts
                if parts[0].endswith(".data"):
                    if len(parts) < 3:
                        raise ValueError("Malformed wheel .data entry")
                    category = parts[1]
                    prefixes = {"purelib": root / "Lib/site-packages", "platlib": root / "Lib/site-packages",
                                "scripts": root / "Scripts", "data": root, "headers": root / "Include"}
                    if category not in prefixes:
                        raise ValueError(f"Unsupported wheel installation category: {category}")
                    target = prefixes[category].joinpath(*parts[2:])
                else:
                    target = root / "Lib/site-packages" / str(member)
            else:
                target = root / str(member)
            key = str(target.relative_to(root)).casefold()
            if key in seen:
                raise ValueError("Case-insensitive archive path collision")
            seen[key] = True
            if target.exists():
                raise ValueError(f"Package file collision: {target.relative_to(root)}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with stream.open(entry) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output, length=1024**2)


def git_blob_sha1(path):
    path = Path(path)
    digest_value = hashlib.sha1()
    digest_value.update(f"blob {path.stat().st_size}\0".encode("ascii"))
    with path.open("rb") as stream:
        shutil.copyfileobj(stream, _HashWriter(digest_value), length=1024**2)
    return digest_value.hexdigest()


class _HashWriter:
    def __init__(self, digest_value):
        self.digest = digest_value

    def write(self, value):
        self.digest.update(value)
        return len(value)


def verify_asf_runtime(root):
    """Verify a separately provisioned private runtime before bundling it."""
    root = Path(root)
    manifest_path = root / "asf-runtime-manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file() or manifest_path.stat().st_size > 16 * 1024**2:
        raise ValueError("Private ASF runtime has no bounded manifest")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (not isinstance(manifest, dict)
            or manifest.get("schema_version") != "insar-monitor-asf-runtime/1"
            or manifest.get("upstream_version") != ASF_UPSTREAM_VERSION
            or manifest.get("upstream_commit") != ASF_UPSTREAM_COMMIT
            or manifest.get("platform") != "windows-x86_64"
            or not re.fullmatch(r"3\.(1[0-3])\.\d+", str(manifest.get("python_version", "")))
            or not re.fullmatch(r"[0-9a-f]{64}", str(manifest.get("upstream_source_sha256", "")))
            or not isinstance(manifest.get("gdal_version"), str)
            or not manifest["gdal_version"].strip()
            or not isinstance(manifest.get("proj_version"), str)
            or not manifest["proj_version"].strip()
            or manifest.get("license_file_git_blobs") != {
                "LICENSE": ASF_LICENSE_GIT_BLOBS["licenses/burst2safe/LICENSE"],
                "CITATION.cff": ASF_LICENSE_GIT_BLOBS["licenses/burst2safe/CITATION.cff"]}):
        raise ValueError("Private ASF runtime identity does not match the pinned component contract")
    records = manifest.get("files")
    if not isinstance(records, list) or not records or len(records) > 100_000:
        raise ValueError("Private ASF runtime file inventory is absent or unbounded")
    seen, total = set(), 0
    for item in records:
        if (not isinstance(item, dict) or set(item) != {"path", "bytes", "sha256"}
                or not isinstance(item["path"], str) or type(item["bytes"]) is not int or item["bytes"] < 0
                or not re.fullmatch(r"[0-9a-f]{64}", str(item["sha256"]))):
            raise ValueError("Private ASF runtime inventory record is invalid")
        member = safe_member(item["path"])
        key = str(member).casefold()
        if key in seen:
            raise ValueError("Private ASF runtime inventory has a Windows path collision")
        seen.add(key)
        path = root.joinpath(*member.parts)
        if (path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve())
                or path.stat().st_size != item["bytes"] or digest(path) != item["sha256"]):
            raise ValueError(f"Private ASF runtime inventory mismatch: {item['path']}")
        total += item["bytes"]
        if total > 2 * 1024**3:
            raise ValueError("Private ASF runtime exceeds its 2 GiB bundle budget")
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError("Private ASF runtime contains a linked filesystem entry")
    actual = {path.relative_to(root).as_posix() for path in root.rglob("*")
              if path.is_file() and path != manifest_path}
    if actual != {item["path"] for item in records}:
        raise ValueError("Private ASF runtime contains unlisted or missing files")
    required_runtime_files = {
        "python.exe", "lib/site-packages/burst2safe/local2safe.py",
    }
    if not required_runtime_files <= seen:
        raise ValueError("Private ASF runtime lacks Python or the pinned local2safe module")
    for relative in ("Library/bin", "Library/share/gdal", "Library/share/proj"):
        path = root / PurePosixPath(relative)
        if path.is_symlink() or not path.is_dir():
            raise ValueError(f"Private ASF runtime lacks {relative}")
    for relative, expected_blob in ASF_LICENSE_GIT_BLOBS.items():
        path = root.joinpath(*PurePosixPath(relative).parts)
        if path.is_symlink() or not path.is_file() or git_blob_sha1(path) != expected_blob:
            raise ValueError(f"Pinned ASF upstream license file differs: {relative}")
        seen.add(relative.casefold())
    return manifest


def wheel_metadata(path):
    name, version, _, tags = parse_wheel_filename(path.name)
    accepted = False
    for tag in tags:
        if tag.platform == "any" and tag.abi == "none" and tag.interpreter in ("py3", "py314"):
            accepted = True
        if tag.platform == "win_amd64" and tag.interpreter == "cp314" and tag.abi == "cp314":
            accepted = True
        if (tag.platform == "win_amd64" and tag.abi == "abi3"
                and re.fullmatch(r"cp3[0-9]+", tag.interpreter)
                and int(tag.interpreter[3:]) <= 14):
            accepted = True
    if not accepted:
        raise ValueError(f"Wheel does not target CPython 3.14 Windows x86-64: {path.name}")
    with zipfile.ZipFile(path) as stream:
        files = [item for item in stream.namelist() if item.endswith(".dist-info/METADATA")]
        if len(files) != 1:
            raise ValueError(f"Wheel must contain one metadata file: {path.name}")
        metadata = email.message_from_bytes(stream.read(files[0]))
    if canonicalize_name(metadata["Name"]) != name or Version(metadata["Version"]) != version:
        raise ValueError("Wheel filename and metadata identity differ")
    if metadata.get("Requires-Python") and PYTHON_VERSION not in SpecifierSet(metadata["Requires-Python"]):
        raise ValueError(f"Unsupported Python requirement: {path.name}")
    return metadata


def validate_dependencies(wheels, project):
    target = default_environment()
    target.update(os_name="nt", sys_platform="win32", platform_machine="AMD64", platform_system="Windows",
                  platform_release="10", platform_version="10.0.19045", python_version="3.14",
                  python_full_version=PYTHON_VERSION, implementation_version=PYTHON_VERSION, extra="")
    installed, metadata = {}, {}
    for path in wheels:
        item = wheel_metadata(path)
        key = canonicalize_name(item["Name"])
        if key in installed:
            raise ValueError(f"More than one wheel for {key}")
        installed[key] = item["Version"]
        metadata[key] = item
    roots = project["dependencies"] + project["optional-dependencies"]["desktop"]
    queue = [(Requirement(text), {""}) for text in roots]
    checked = set()
    while queue:
        requirement, parent_extras = queue.pop()
        if requirement.marker and not any(requirement.marker.evaluate({**target, "extra": extra}) for extra in parent_extras):
            continue
        key = canonicalize_name(requirement.name)
        if key not in installed or installed[key] not in requirement.specifier:
            raise ValueError(f"Missing target-platform dependency: {requirement}")
        extras = frozenset({"", *requirement.extras})
        marker = (key, extras)
        if marker in checked:
            continue
        checked.add(marker)
        queue.extend((Requirement(text), extras) for text in metadata[key].get_all("Requires-Dist", []))
    # Also inspect dependencies of optional wheels that are shipped in this bundle.
    for key, item in metadata.items():
        for text in item.get_all("Requires-Dist", []):
            requirement = Requirement(text)
            if requirement.marker and not requirement.marker.evaluate(target):
                continue
            dependent = canonicalize_name(requirement.name)
            if dependent not in installed or installed[dependent] not in requirement.specifier:
                raise ValueError(f"Incomplete bundled wheel dependency: {key} needs {requirement}")
    return installed


def pe_info(path):
    """Inspect PE header, imports and exports without running Windows code."""
    data = Path(path).read_bytes()
    if len(data) < 128 or data[:2] != b"MZ":
        raise ValueError(f"Expected Windows PE file: {path}")
    offset = struct.unpack_from("<I", data, 0x3C)[0]
    if data[offset:offset + 4] != b"PE\0\0":
        raise ValueError("Invalid PE signature")
    machine, sections = struct.unpack_from("<HH", data, offset + 4)
    optional_size, characteristics = struct.unpack_from("<HH", data, offset + 20)
    optional = offset + 24
    magic = struct.unpack_from("<H", data, optional)[0]
    if magic not in (0x10B, 0x20B):
        raise ValueError("Unsupported PE optional header")
    directory = optional + (112 if magic == 0x20B else 96)
    section_table = optional + optional_size
    mappings = []
    for index in range(sections):
        start = section_table + index * 40
        virtual_size, rva, raw_size, raw = struct.unpack_from("<IIII", data, start + 8)
        mappings.append((rva, max(virtual_size, raw_size), raw, raw_size))

    def mapped_location(rva, length=1):
        for start, size, raw, raw_size in mappings:
            delta = rva - start
            if 0 <= delta and delta + length <= min(size, raw_size):
                position = raw + delta
                if position + length <= len(data):
                    return position, min(len(data), raw + raw_size)
        raise ValueError(f"PE RVA outside file sections: {rva}")

    def location(rva, length=1):
        return mapped_location(rva, length)[0]

    def string(rva):
        position, section_end = mapped_location(rva)
        end = data.find(b"\0", position, min(section_end, position + 65536))
        if end == -1:
            raise ValueError(f"Unterminated PE name at RVA 0x{rva:x}")
        try:
            return data[position:end].decode("ascii")
        except UnicodeDecodeError as exc:
            raise ValueError(f"Non-ASCII PE name at RVA 0x{rva:x}") from exc

    imports = []
    import_rva, import_size = struct.unpack_from("<II", data, directory + 8)
    if import_rva:
        position = location(import_rva, min(import_size, 20))
        for index in range(min(import_size // 20 + 1, 10000)):
            descriptor = struct.unpack_from("<IIIII", data, position + index * 20)
            if not any(descriptor):
                break
            imports.append(string(descriptor[3]))
    delay_imports = []
    directories_count = struct.unpack_from("<I", data, directory - 4)[0]
    if directories_count > 13:
        delay_rva, delay_size = struct.unpack_from("<II", data, directory + 13 * 8)
        if delay_rva:
            position = location(delay_rva, min(delay_size, 32))
            image_base = struct.unpack_from("<Q" if magic == 0x20B else "<I", data,
                                            optional + (24 if magic == 0x20B else 28))[0]
            for index in range(min(delay_size // 32 + 1, 10000)):
                descriptor = struct.unpack_from("<IIIIIIII", data, position + index * 32)
                if not any(descriptor):
                    break
                name_rva = descriptor[1] if descriptor[0] & 1 else descriptor[1] - image_base
                delay_imports.append(string(name_rva))
    exports = []
    export_rva = struct.unpack_from("<I", data, directory)[0]
    if export_rva:
        position = location(export_rva, 40)
        count = struct.unpack_from("<I", data, position + 24)[0]
        names_rva = struct.unpack_from("<I", data, position + 32)[0]
        if count > 100000:
            raise ValueError("Excessive PE export names")
        if count:
            names = location(names_rva, 4 * count)
            exports = [string(struct.unpack_from("<I", data, names + 4*i)[0]) for i in range(count)]
    return {"machine": "AMD64" if machine == 0x8664 else "I386" if machine == 0x14C else hex(machine),
            "format": "PE32+" if magic == 0x20B else "PE32",
            "subsystem": struct.unpack_from("<H", data, optional + 68)[0],
            "is_dll": bool(characteristics & 0x2000), "imports": sorted(set(imports)),
            "delay_imports": sorted(set(delay_imports)), "exports": sorted(exports)}


def command(args, log, *, environment=None, cwd=None):
    result = subprocess.run([str(arg) for arg in args], shell=False, check=False,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=environment, cwd=cwd)
    log.write_text(result.stdout, encoding="utf-8")
    if result.returncode:
        raise RuntimeError(f"Build command failed with code {result.returncode}; see {log}")
    return result.stdout.strip()


def included_source(path, source):
    if path.is_symlink():
        raise ValueError(f"Source payload contains a symlink: {path}")
    return (path.is_file() and "__pycache__" not in path.parts
        and not any(part.startswith(".") for part in path.relative_to(source).parts)
        and path.suffix.lower() not in (".pyc", ".pyo", ".so", ".dylib", ".a", ".lib", ".o", ".pdb"))


def source_snapshot(repo):
    required = [repo / name for name in REQUIRED_NATIVE_RELEASE_INPUTS]
    missing = [path.relative_to(repo).as_posix() for path in required if not path.is_file() or path.is_symlink()]
    if missing:
        raise FileNotFoundError("Required native release sources are missing: " + ", ".join(missing))
    files = [repo / "pyproject.toml", repo / "setup.py", repo / "scripts/build_native_desktop_windows.py",
             repo / "scripts/native_release_contract.py", repo / "scripts/check_native_release_inputs.py",
             repo / "scripts/check_native_desktop_windows.py", repo / "scripts/verify_installed_ps_wheel.py",
             repo / "scripts/accept_native_desktop_installer.ps1", repo / ".github/workflows/native-desktop.yml",
             repo / PS_KERNEL_SOURCE, repo / PS_LICENSE, repo / PS_NOTICE,
             repo / "tests/test_native_geometry.py", repo / "third_party/psinsar-engine-0.2.0/tests/test_native.py"]
    files.extend(sorted((repo / "packaging/native_desktop").glob("*")))
    for package in ("insar_monitor", "isce2_s1", "psinsar", "sarvex_viewer", "sarvex_ps_dem"):
        root = repo / "src" / package
        files.extend(path for path in sorted(root.rglob("*")) if included_source(path, root))
    return {path.relative_to(repo).as_posix(): digest(path) for path in files if path.is_file()}


def copy_sources(source, destination):
    for path in sorted(source.rglob("*")):
        if not included_source(path, source):
            continue
        target = destination / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)


def nsis_escape(value):
    return str(value).replace("$", "$$").replace('"', '$\\"')


def build(args):
    started = time.perf_counter()
    repo = Path(__file__).resolve().parents[1]
    inputs, output = args.inputs.resolve(strict=True), args.output_dir.absolute()
    if output.exists() or output.is_symlink():
        raise ValueError("Build output directory must be new")
    revision_result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
        check=False, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if revision_result.returncode:
        raise RuntimeError("A committed source revision is required to build the private Windows release")
    source_revision = revision_result.stdout.strip()
    status_result = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=repo,
        check=False, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if status_result.returncode or status_result.stdout.strip():
        raise RuntimeError("Build from a clean committed checkout so release evidence binds to one exact SHA")
    project = tomllib.loads((repo / "pyproject.toml").read_text())["project"]
    initial_sources = source_snapshot(repo)
    version = project["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Installer requires a three-part numeric project version")
    archive = inputs / PYTHON_ARCHIVE
    if digest(archive) != PYTHON_SHA256:
        raise ValueError("Official embedded CPython archive does not match its pinned SHA256")
    wheels = sorted((inputs / "wheels").glob("*.whl"))
    if not wheels:
        raise ValueError("No predownloaded Windows wheels")
    dependencies = validate_dependencies(wheels, project)
    asf_archive = (args.asf_runtime.resolve(strict=True) if args.asf_runtime is not None
                   else inputs / ASF_RUNTIME_ARCHIVE)
    if asf_archive.exists() and (asf_archive.is_symlink() or not asf_archive.is_file()):
        raise ValueError("Private ASF runtime input must be a regular local ZIP archive")
    if not asf_archive.is_file():
        raise FileNotFoundError(
            "Pinned private ASF/GDAL/PROJ runtime ZIP is required; refusing to build a package with ASF stack support disabled")
    zig = inputs / "zig-x86_64-linux-0.15.2/zig"
    if not zig.is_file():
        raise ValueError("Pinned Zig 0.15.2 executable is absent")
    output.mkdir(parents=True)
    logs = output / "logs"
    logs.mkdir()
    preflight = command([sys.executable, repo / "scripts/check_native_release_inputs.py",
        "--report", logs / "source-preflight.json"], logs / "source-preflight-command.txt")
    zig_version = command([zig, "version"], logs / "zig-version.txt")
    if zig_version != "0.15.2":
        raise ValueError("Unexpected Zig version")
    name = f"InSARMonitor-{version}-windows-x86_64"
    payload = output / name
    runtime = payload / "python"
    app = payload / "app"
    runtime.mkdir(parents=True)
    app.mkdir()
    asf_runtime = payload / "asf_runtime"
    asf_runtime.mkdir()
    extract_zip(asf_archive, asf_runtime)
    asf_runtime_info = verify_asf_runtime(asf_runtime)
    # oneMKL's MPI BLACS libraries are optional cluster backends. The desktop
    # processing path is single-node and does not ship an MPI runtime.
    excluded_mpi_blacs = []
    for relative in sorted(OPTIONAL_MPI_BLACS_RUNTIME_DLLS):
        path = asf_runtime / relative
        if path.is_file():
            excluded_mpi_blacs.append(record(path, payload))
            path.unlink()
    asf_runtime_record = record(asf_archive)
    extract_zip(archive, runtime)
    for wheel in wheels:
        extract_zip(wheel, runtime, wheel=True)
    (runtime / "python314._pth").write_text(
        "python314.zip\n.\nLib\nLib/site-packages\n../app\nimport site\n", encoding="utf-8")
    for package in ("insar_monitor", "isce2_s1", "psinsar", "sarvex_viewer", "sarvex_ps_dem"):
        copy_sources(repo / "src" / package, app / package)
    project_metadata = app / f"insar_monitor-{version}.dist-info"
    project_metadata.mkdir()
    (project_metadata / "METADATA").write_text(
        f"Metadata-Version: 2.4\nName: insar-monitor\nVersion: {version}\n"
        f"Requires-Python: {project['requires-python']}\nSummary: InSAR Monitor private desktop distribution\n", encoding="utf-8")
    (project_metadata / "INSTALLER").write_text("insar-native-desktop-bundler\n", encoding="ascii")
    template = repo / "packaging/native_desktop"
    launcher_resource = logs / "launcher.res"
    command([zig, "rc", "/fo", launcher_resource, template / "launcher.rc"],
            logs / "launcher-resource-build.txt", cwd=template)
    compile_launcher = [zig, "cc", "-target", "x86_64-windows-gnu", "-O2", "-municode",
        "-Wl,--subsystem,windows", template / "launcher.c", launcher_resource,
        "-o", payload / "InSARMonitor.exe",
        "-lshell32", "-lole32", "-luuid", "-luser32"]
    command(compile_launcher, logs / "launcher-build.txt")
    ps_native = app / "psinsar/_native/pskernels.dll"
    ps_native.parent.mkdir(parents=True, exist_ok=True)
    compile_ps = [zig, "c++", "-target", "x86_64-windows-gnu", "-O3", "-std=c++17",
        "-fno-fast-math", "-shared", repo / PS_KERNEL_SOURCE, "-o", ps_native]
    command(compile_ps, logs / "ps-native-build.txt")
    required = {"InSARMonitor.exe": (2, set()),
        "app/isce2_s1/lib/isce2_s1_native.dll": (None, {"s1_native_version", "s1_orbit_interpolate", "s1_resample_complex"}),
        "app/psinsar/_native/pskernels.dll": (None, {"pskernels_abi_version", "pskernels_grid_fit"})}
    binary_records = []
    dll_names = {path.name.casefold() for path in payload.rglob("*") if path.is_file() and path.suffix.casefold() == ".dll"}
    unresolved = []
    for path in sorted(payload.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in (".pyd", ".dll", ".exe"):
            continue
        relative = path.relative_to(payload).as_posix()
        try:
            info = pe_info(path)
        except (ValueError, struct.error) as exc:
            raise ValueError(f"Unable to inspect PE payload binary {relative}: {exc}") from exc
        if relative in NON_RUNTIME_PE_TEMPLATES:
            expected_machine, expected_format = NON_RUNTIME_PE_TEMPLATES[relative]
            if (info["machine"] != expected_machine or info["format"] != expected_format
                    or info["is_dll"]):
                raise ValueError(f"Unexpected pip distlib launcher template: {relative}")
            continue
        if info["machine"] != "AMD64":
            raise ValueError(f"Non-x86-64 payload binary: {relative}")
        if relative in required:
            subsystem, exports = required[relative]
            if subsystem is not None and info["subsystem"] != subsystem:
                raise ValueError("Launcher must use the Windows GUI subsystem")
            if not exports.issubset(info["exports"]):
                raise ValueError(f"Required ABI exports missing: {relative}")
        for dependency in (*info["imports"], *info["delay_imports"]):
            lower = dependency.casefold()
            if lower not in dll_names and lower not in SYSTEM_DLLS and not lower.startswith(("api-ms-win-", "ext-ms-win-")):
                unresolved.append({"binary": relative, "dependency": dependency})
        binary_records.append({**record(path, payload), **info})
    if not required.keys() <= {item["path"] for item in binary_records}:
        raise ValueError("A mandatory launcher/native kernel is absent")
    if unresolved:
        write_json(output / "unresolved-dlls.json", unresolved)
        preview = json.dumps(unresolved[:20], sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        suffix = f"; first {min(20, len(unresolved))}: {preview}"
        raise ValueError(f"Static PE import audit found {len(unresolved)} unbundled non-system DLL import(s){suffix}")
    licenses = payload / "licenses"
    licenses.mkdir()
    shutil.copyfile(runtime / "LICENSE.txt", licenses / "PYTHON-LICENSE.txt")
    license_sources = {
        "isce2_s1": (repo / "src/isce2_s1", [
            path for path in sorted((repo / "src/isce2_s1").rglob("*"))
            if path.is_file() and any(word in path.name.upper() for word in ("LICENSE", "NOTICE", "COPYING", "SOURCE_ORIGIN"))
        ]),
        "psinsar": (repo / PS_NATIVE_ROOT.parent, [repo / PS_LICENSE, repo / PS_NOTICE]),
    }
    for package, (source_root, paths) in license_sources.items():
        if not source_root.is_dir() or any(not path.is_file() for path in paths):
            raise FileNotFoundError(f"Required license source files are absent: {package}")
        for path in paths:
            if (path.is_file() and (any(word in path.name.upper() for word in ("LICENSE", "NOTICE", "COPYING", "SOURCE_ORIGIN"))
                    or path.name == "UPSTREAM.md")):
                destination = licenses / package / path.relative_to(source_root)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, destination)
    # Retain exact source of the two binaries compiled for this distribution.
    (licenses / "compiled-sources").mkdir()
    shutil.copyfile(template / "launcher.c", licenses / "compiled-sources/launcher.c")
    shutil.copyfile(repo / PS_KERNEL_SOURCE, licenses / "compiled-sources/pskernels.cpp")
    if digest(licenses / "psinsar/LICENSE") != digest(repo / PS_LICENSE) or digest(licenses / "psinsar/NOTICE.md") != digest(repo / PS_NOTICE):
        raise ValueError("The private release must include the original PS engine LICENSE and NOTICE")
    asf_license_destination = licenses / "asf-burst2safe"
    asf_license_destination.mkdir()
    for relative in ASF_LICENSE_GIT_BLOBS:
        shutil.copyfile(payload / "asf_runtime" / relative,
                        asf_license_destination / Path(relative).name)
    for filename in ("LICENSE", "LICENSE.txt", "COPYING"):
        if (repo / filename).is_file():
            shutil.copyfile(repo / filename, licenses / f"PROJECT-{filename}")
    if args.nsis:
        nsis_copyright = args.nsis.resolve(strict=True).parent.parent / "share/doc/nsis-common/copyright"
        if nsis_copyright.is_file():
            shutil.copyfile(nsis_copyright, licenses / "NSIS-COPYRIGHT.txt")
    shutil.copyfile(template / "README_UK.txt", payload / "README_UK.txt")
    files = [record(path, payload) for path in sorted(payload.rglob("*")) if path.is_file()]
    if len({item["path"].casefold() for item in files}) != len(files):
        raise ValueError("Payload has a case-insensitive Windows path collision")
    manifest = {"schema_version": "insar-monitor-windows-payload/1", "product_version": version,
        "source_revision": source_revision,
        "platform": "windows-x86_64", "minimum_windows": "Windows 10", "python_version": PYTHON_VERSION,
        "python_archive": record(archive), "dependencies": dependencies,
        "asf_stack_runtime_included": True,
        "asf_runtime": {
            "archive": asf_runtime_record,
            "manifest_sha256": digest(payload / "asf_runtime" / "asf-runtime-manifest.json"),
            "upstream_version": asf_runtime_info["upstream_version"],
            "upstream_commit": asf_runtime_info["upstream_commit"],
            "upstream_source_sha256": asf_runtime_info["upstream_source_sha256"],
            "license_file_git_blobs": asf_runtime_info["license_file_git_blobs"],
            "python_version": asf_runtime_info["python_version"],
            "gdal_version": asf_runtime_info["gdal_version"],
            "proj_version": asf_runtime_info["proj_version"],
            "excluded_optional_mpi_blacs_files": excluded_mpi_blacs},
        "wheels": [record(path) for path in wheels], "files": files,
        "binaries": binary_records, "static_non_system_imports_present": True,
        "python_path_mode": "private ._pth plus import site for bundled wheel DLL bootstrap",
        "launcher_argument_passthrough": True, "launcher_disables_bytecode_cache": True,
        "windows_execution_tested": False, "windows_installer_tested": False,
        "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
        "signed_by_publisher": False}
    write_json(payload / "payload-manifest.json", manifest)
    # Exact uninstall paths preserve unrelated files and all external user jobs.
    uninstall = output / "uninstall-files.nsh"
    payload_files = [path for path in sorted(payload.rglob("*")) if path.is_file()]
    # Keep the manifest until all other owned files have been removed. A failed
    # uninstall retains both its registration and a useful payload inventory.
    uninstall_files = [path for path in payload_files if path.name != "payload-manifest.json"]
    uninstall_files.append(payload / "payload-manifest.json")
    # File-derived parents miss empty directories that NSIS /r may still
    # create. Include every staged directory so a successful uninstall can
    # remove the installation root without touching external user data.
    directories = sorted((path.relative_to(payload) for path in payload.rglob("*") if path.is_dir()),
                         key=lambda p: (len(p.parts), str(p)), reverse=True)
    with uninstall.open("x", encoding="utf-8") as stream:
        for path in uninstall_files:
            relative = nsis_escape(str(path.relative_to(payload)).replace("/", "\\"))
            stream.write(f'  !insertmacro DeleteOwnedFile "$INSTDIR\\{relative}"\n')
        for path in directories:
            stream.write(f'  RMDir "$INSTDIR\\{nsis_escape(str(path).replace(chr(47), chr(92)))}"\n')
    portable = output / f"{name}-portable.zip"
    with zipfile.ZipFile(portable, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as archive_out:
        for path in payload_files:
            archive_out.write(path, f"{name}/{path.relative_to(payload).as_posix()}")
    installer = None
    nsis_version = None
    if args.nsis:
        nsis = args.nsis.resolve(strict=True)
        environment = os.environ.copy()
        if args.nsis_dir:
            environment["NSISDIR"] = str(args.nsis_dir.resolve(strict=True))
        nsis_version = command([nsis, "-VERSION"], logs / "nsis-version.txt", environment=environment)
        installer = output / f"{name}-Setup.exe"
        nsis_command = [nsis, "-NOCONFIG", "-V3", "-WX", "-INPUTCHARSET", "UTF8",
            f"-DPAYLOAD={nsis_escape(payload)}", f"-DOUTPUT={nsis_escape(installer)}", f"-DVERSION={version}",
            f"-DUNINSTALL_INCLUDE={nsis_escape(uninstall)}", template / "installer.nsi"]
        command(nsis_command, logs / "installer-build.txt", environment=environment)
        if pe_info(installer)["machine"] not in ("I386", "AMD64"):
            raise ValueError("Installer is not a Windows PE executable")
    if source_snapshot(repo) != initial_sources:
        raise ValueError("Application/build sources changed during packaging; use a new output directory after freezing the payload")
    write_json(output / "source-snapshot.json", initial_sources)
    build_report = {"schema_version": "insar-monitor-windows-build/1", "status": "BUILT_NOT_WINDOWS_EXECUTED",
        "created_utc": datetime.now(timezone.utc).isoformat(), "elapsed_seconds": time.perf_counter()-started,
        "build_host": sys.platform, "source_revision": source_revision,
        "product_version": version, "python_version": PYTHON_VERSION,
        "asf_stack_runtime_included": True,
        "asf_runtime_archive": asf_runtime_record,
        "zig_version": zig_version, "nsis_version": nsis_version,
        "python_archive": record(archive), "portable": record(portable),
        "installer": None if installer is None else record(installer),
        "payload_manifest": record(payload / "payload-manifest.json"),
        "source_snapshot": record(output / "source-snapshot.json"), "source_unchanged_during_build": True,
        "payload_file_count": len(payload_files), "payload_bytes": sum(path.stat().st_size for path in payload_files),
        "dependency_versions": dependencies, "target_dependency_metadata_validated": True,
        "build_sources": [record(repo / "scripts/build_native_desktop_windows.py", repo),
            record(template / "launcher.c", repo), record(template / "launcher.rc", repo),
            record(template / "installer.nsi", repo),
            record(template / "README_UK.txt", repo)],
        "toolchain": {"zig_executable": record(zig),
            "nsis_executable": record(args.nsis) if args.nsis else None,
            "nsis_download_provenance": json.loads((inputs / "nsis-downloads/provenance.json").read_text())
                if (inputs / "nsis-downloads/provenance.json").is_file() else None},
        "pe_binary_count": len(binary_records), "static_unresolved_non_system_imports": unresolved,
        "launcher_unicode_api": "CreateProcessW, explicit private executable, no shell",
        "launcher_argument_passthrough": True, "launcher_disables_bytecode_cache": True,
        "launcher_subsystem": "Windows GUI", "private_import_paths": True,
        "publisher_signature": "NOT_SIGNED", "windows_execution_tested": False,
        "windows_installer_tested": False, "scientific_acceptance": False, "scientific_readiness": "NOT_VALIDATED",
        "commands": [[str(item) for item in compile_launcher], [str(item) for item in compile_ps]],
        "limitations": ["PE headers/imports/exports and wheel metadata were inspected on Linux; no Windows execution occurred.",
            "Static DLL presence does not prove runtime DLL search resolution or clean-machine startup.",
            "Installer creation does not prove install, launch, jobs, cancellation or uninstall behavior on Windows."]}
    write_json(output / "build-report.json", build_report)
    return build_report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--nsis", type=Path)
    parser.add_argument("--nsis-dir", type=Path)
    parser.add_argument("--asf-runtime", type=Path,
        help="Locally provisioned pinned ASF/GDAL/PROJ runtime ZIP; defaults to --inputs/asf-runtime-windows-x86_64.zip; never downloaded")
    args = parser.parse_args(argv)
    try:
        report = build(args)
    except (ValueError, OSError, RuntimeError, zipfile.BadZipFile) as exc:
        print(f"Windows distribution build failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
