"""Build a hash-bound relocatable Windows runtime for the pinned ASF worker.

This runs only on the Windows packaging runner. It installs the pinned public
ASF source into an isolated conda-forge environment, records an explicit
package lock and licenses, then wraps the conda-pack archive in the manifest
contract consumed by the Linux release builder.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
import zipfile


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT / "src"))
from insar_monitor.asf_runtime import ASF_UPSTREAM_COMMIT, ASF_UPSTREAM_VERSION  # noqa: E402

LICENSE_GIT_BLOBS = {
    "LICENSE": "48c47bb0f19ff0269069b637d670470dc6c5df1b",
    "CITATION.cff": "753c1039baf0677f69dd6873b7f3c84221360770",
}
MAX_ARCHIVE_BYTES = 2 * 1024**3
MAX_ARCHIVE_FILES = 100_000
LOCK_MEMBER = "licenses/build-provenance/conda-explicit-lock.txt"


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_member(name: str) -> PurePosixPath:
    member = PurePosixPath(name.rstrip("/"))
    if (not name or not member.parts or member.is_absolute() or "\\" in name
            or any(part in ("", ".", "..") or part.rstrip(" .") != part
                   or any(ord(char) < 32 or char in '<>:\\"|?*' for char in part)
                   for part in member.parts)):
        raise ValueError(f"Unsafe Windows runtime archive member: {name!r}")
    reserved = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                *(f"lpt{i}" for i in range(1, 10))}
    if any(part.split(".", 1)[0].casefold() in reserved for part in member.parts):
        raise ValueError(f"Windows-reserved runtime archive member: {name!r}")
    return member


def _run(command: list[str | Path], *, cwd: Path | None = None, env=None) -> str:
    result = subprocess.run([str(value) for value in command], cwd=cwd, env=env,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", check=False, shell=False)
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        detail = "\n".join(detail.splitlines()[-40:])
        if len(detail) > 4000:
            detail = detail[-4000:]
        suffix = f"\n{detail}" if detail else ""
        raise RuntimeError(
            f"ASF runtime build command failed: {Path(command[0]).name} "
            f"(exit {result.returncode}){suffix}"
        )
    return result.stdout.strip()


def _git(source: Path, *args: str) -> str:
    return _run(["git", "-C", source, *args], cwd=source)


def _git_blob_bytes(source: Path, path: str) -> bytes:
    result = subprocess.run(["git", "-C", str(source), "cat-file", "blob", f"HEAD:{path}"],
        cwd=source, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        check=False, shell=False)
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()[-1000:]
        suffix = f": {detail}" if detail else ""
        raise RuntimeError(f"Could not read pinned ASF Git blob {path}{suffix}")
    return result.stdout


def _source_archive_sha256(source: Path) -> str:
    commit = _git(source, "rev-parse", "HEAD")
    if commit != ASF_UPSTREAM_COMMIT:
        raise ValueError("ASF source checkout does not match the pinned upstream commit")
    process = subprocess.Popen(["git", "-C", str(source), "archive", "--format=tar", "HEAD"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)
    assert process.stdout is not None
    digest = hashlib.sha256()
    for chunk in iter(lambda: process.stdout.read(1024 * 1024), b""):
        digest.update(chunk)
    stderr = process.stderr.read() if process.stderr else b""
    code = process.wait()
    if code:
        raise RuntimeError("Could not hash the pinned ASF source archive: " +
                           stderr.decode("utf-8", errors="replace")[-400:])
    return digest.hexdigest()


def _conda_records(prefix: Path, conda_exe: Path) -> tuple[bytes, list[dict], list[dict], dict[str, bytes]]:
    explicit = _run([conda_exe, "list", "--explicit", "--md5", "--prefix", prefix])
    lock_bytes = (explicit.rstrip() + "\n").encode("utf-8")
    urls = [line for line in explicit.splitlines() if line.startswith("https://")]
    if not urls or "# platform: win-64" not in explicit:
        raise ValueError("Conda did not return an explicit win-64 package lock")
    for value in urls:
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or parsed.hostname not in ("conda.anaconda.org", "repo.anaconda.com")
                or parsed.username or parsed.password or parsed.query
                or not re.search(r"#[0-9a-f]{32}$", value)):
            raise ValueError("Conda lock contains a non-public or unverified package URL")
    listing = json.loads(_run([conda_exe, "list", "--json", "--prefix", prefix]))
    if not isinstance(listing, list) or not listing:
        raise ValueError("Conda runtime package inventory is empty")
    packages = []
    licenses = []
    license_files: dict[str, bytes] = {}
    meta = prefix / "conda-meta"
    for record_path in sorted(meta.glob("*.json")):
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        name = str(record.get("name", ""))
        version = str(record.get("version", ""))
        build = str(record.get("build", record.get("build_string", "")))
        if name and version:
            packages.append({"name": name, "version": version, "build": build,
                "channel": str(record.get("channel", "")),
                "license": str(record.get("license", "")),
                "license_family": str(record.get("license_family", ""))})
        source_text = record.get("link", {}).get("source") if isinstance(record.get("link"), dict) else None
        copied = []
        if isinstance(source_text, str):
            license_root = Path(source_text) / "info" / "licenses"
            if license_root.is_dir() and not license_root.is_symlink():
                label = re.sub(r"[^A-Za-z0-9_.+-]", "_", f"{name}-{version}-{build}")
                for path in sorted(license_root.rglob("*")):
                    if path.is_symlink() or not path.is_file():
                        continue
                    relative = path.relative_to(license_root).as_posix()
                    member = f"licenses/conda-forge/{label}/{relative}"
                    safe_member(member)
                    license_files[member] = path.read_bytes()
                    copied.append(member)
        if name:
            licenses.append({"name": name, "version": version, "build": build,
                "license": str(record.get("license", "")),
                "license_family": str(record.get("license_family", "")),
                "license_files": copied})
    packages.sort(key=lambda item: (item["name"].casefold(), item["version"], item["build"]))
    return lock_bytes, packages, licenses, license_files


def _smoke_runtime(prefix: Path) -> dict:
    python = prefix / "python.exe"
    library_bin = prefix / "Library" / "bin"
    for relative in ("python.exe", "Library/bin", "Library/share/gdal", "Library/share/proj"):
        path = prefix / relative
        if path.is_symlink() or not path.exists():
            raise ValueError(f"ASF runtime is missing required path: {relative}")
    environment = {"SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
        "PATH": str(library_bin) + os.pathsep + str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"),
        "GDAL_DATA": str(prefix / "Library" / "share" / "gdal"),
        "PROJ_DATA": str(prefix / "Library" / "share" / "proj"),
        "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}
    code = ("import importlib.metadata,json,platform; from osgeo import gdal,osr; "
        "from burst2safe.local2safe import local2safe; from burst2safe.burst2stack import burst2stack; "
        "print(json.dumps({'python_version':platform.python_version(),'burst2safe_version':"
        "importlib.metadata.version('burst2safe'),'gdal_version':gdal.VersionInfo('RELEASE_NAME'),"
        "'proj_version':'.'.join(map(str,(osr.GetPROJVersionMajor(),osr.GetPROJVersionMinor(),"
        "osr.GetPROJVersionMicro()))),'local2safe_callable':callable(local2safe),"
        "'burst2stack_callable':callable(burst2stack)}))")
    result = subprocess.run([str(python), "-I", "-B", "-c", code], cwd=prefix,
        env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
        timeout=90, shell=False)
    if result.returncode:
        raise RuntimeError("ASF/GDAL/PROJ runtime import smoke test failed")
    try:
        observed = json.loads(result.stdout.splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        raise ValueError("ASF runtime smoke test returned no JSON record") from None
    if (observed.get("burst2safe_version") != ASF_UPSTREAM_VERSION
            or observed.get("local2safe_callable") is not True
            or observed.get("burst2stack_callable") is not True):
        raise ValueError("ASF runtime API does not match the pinned release")
    return observed


def _zip_info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = (stat.S_IFREG | 0o644) << 16
    return info


def _add_bytes(archive: zipfile.ZipFile, name: str, value: bytes,
               records: list[dict], seen: set[str], total: list[int]) -> None:
    member = safe_member(name)
    key = str(member).casefold()
    if key in seen:
        raise ValueError("ASF runtime archive has a Windows path collision")
    seen.add(key)
    if total[0] + len(value) > MAX_ARCHIVE_BYTES:
        raise ValueError("ASF runtime archive exceeds the 2 GiB expanded limit")
    with archive.open(_zip_info(str(member)), "w", force_zip64=True) as target:
        target.write(value)
    total[0] += len(value)
    records.append({"path": str(member), "bytes": len(value), "sha256": sha256_bytes(value)})


def _wrap_conda_archive(raw_archive: Path, output: Path, extra_files: dict[str, bytes],
                        manifest_fields: dict) -> dict:
    if output.exists() or output.is_symlink():
        raise FileExistsError("ASF runtime output archive must be new")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.partial")
    if temporary.exists() or temporary.is_symlink():
        raise FileExistsError("ASF runtime temporary output already exists")
    records: list[dict] = []
    seen: set[str] = set()
    total = [0]
    try:
        with zipfile.ZipFile(raw_archive, "r") as source, zipfile.ZipFile(
                temporary, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as target:
            entries = [item for item in source.infolist() if not item.is_dir()]
            if not entries or len(entries) > MAX_ARCHIVE_FILES:
                raise ValueError("conda-pack archive is empty or exceeds the file-count cap")
            for item in entries:
                member = safe_member(item.filename)
                key = str(member).casefold()
                if key in seen or stat.S_ISLNK(item.external_attr >> 16):
                    raise ValueError("conda-pack archive has a path collision or link")
                seen.add(key)
                if total[0] + item.file_size > MAX_ARCHIVE_BYTES:
                    raise ValueError("ASF runtime archive exceeds the 2 GiB expanded limit")
                digest = hashlib.sha256()
                count = 0
                with source.open(item, "r") as input_stream, target.open(
                        _zip_info(str(member)), "w", force_zip64=True) as output_stream:
                    for chunk in iter(lambda: input_stream.read(1024 * 1024), b""):
                        count += len(chunk)
                        if count > item.file_size or total[0] + count > MAX_ARCHIVE_BYTES:
                            raise ValueError("conda-pack member exceeded its declared size")
                        digest.update(chunk)
                        output_stream.write(chunk)
                if count != item.file_size:
                    raise ValueError("conda-pack member length differed from its ZIP header")
                total[0] += count
                records.append({"path": str(member), "bytes": count, "sha256": digest.hexdigest()})
            for name, value in sorted(extra_files.items()):
                _add_bytes(target, name, value, records, seen, total)
            records.sort(key=lambda item: item["path"])
            manifest = {"schema_version": "insar-monitor-asf-runtime/1",
                "upstream_version": ASF_UPSTREAM_VERSION, "upstream_commit": ASF_UPSTREAM_COMMIT,
                "platform": "windows-x86_64", **manifest_fields,
                "license_file_git_blobs": LICENSE_GIT_BLOBS, "files": records}
            encoded = (json.dumps(manifest, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
            target.writestr(_zip_info("asf-runtime-manifest.json"), encoded)
        temporary.replace(output)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return {"archive": output.name, "bytes": output.stat().st_size,
        "sha256": sha256_file(output), "manifest_entries": len(records),
        "expanded_bytes": total[0], "upstream_version": ASF_UPSTREAM_VERSION,
        "upstream_commit": ASF_UPSTREAM_COMMIT,
        "upstream_source_sha256": manifest_fields["upstream_source_sha256"],
        "python_version": manifest_fields["python_version"],
        "gdal_version": manifest_fields["gdal_version"],
        "proj_version": manifest_fields["proj_version"]}


def build(args) -> dict:
    prefix = args.environment_prefix.resolve(strict=True)
    source = args.upstream_source.resolve(strict=True)
    spec = args.environment_spec.resolve(strict=True)
    output = args.output.absolute()
    if os.name != "nt" or sys.maxsize <= 2**32:
        raise RuntimeError("ASF runtime packaging is supported only on 64-bit Windows")
    if Path(sys.executable).resolve() != (prefix / "python.exe").resolve():
        raise RuntimeError("Build script must run inside the target ASF conda environment")
    if not (prefix / "conda-meta").is_dir():
        raise ValueError("ASF runtime prefix has no conda metadata")

    source_sha = _source_archive_sha256(source)
    upstream_tag = _git(source, "describe", "--exact-match", "--tags", "HEAD")
    if upstream_tag != f"v{ASF_UPSTREAM_VERSION}":
        raise ValueError("ASF source commit is not the exact pinned release tag")
    upstream_license_bytes = {}
    for filename, expected in LICENSE_GIT_BLOBS.items():
        if _git(source, "rev-parse", f"HEAD:{filename}") != expected:
            raise ValueError(f"Pinned ASF license identity differs: {filename}")
        content = _git_blob_bytes(source, filename)
        git_blob = hashlib.sha1(f"blob {len(content)}\0".encode("ascii") + content).hexdigest()
        if git_blob != expected:
            raise ValueError(f"Pinned ASF license Git blob bytes differ: {filename}")
        upstream_license_bytes[filename] = content
    upstream_version = importlib.metadata.version("burst2safe")
    if upstream_version != ASF_UPSTREAM_VERSION:
        raise ValueError("Installed ASF package version differs from the pinned source")

    conda_text = os.environ.get("CONDA_EXE")
    conda_exe = Path(conda_text).resolve(strict=True) if conda_text else Path(shutil.which("conda") or "")
    if not conda_exe.is_file():
        raise RuntimeError("Pinned conda executable is unavailable to the runtime build")
    lock_bytes, packages, license_inventory, license_files = _conda_records(prefix, conda_exe)
    observed = _smoke_runtime(prefix)
    conda_pack_version = importlib.metadata.version("conda-pack")
    if conda_pack_version != "0.8.1":
        raise ValueError("conda-pack version differs from the pinned build tool")

    license_entries = {
        f"licenses/burst2safe/{filename}": content
        for filename, content in upstream_license_bytes.items()
    }
    license_entries.update(license_files)
    license_report = {"schema_version": "asf-runtime-license-inventory/1",
        "source_commit": ASF_UPSTREAM_COMMIT, "conda_packages": license_inventory,
        "notice": "ASF LICENSE and CITATION.cff are both retained because their SPDX declarations differ."}
    extras = {
        **license_entries,
        LOCK_MEMBER: lock_bytes,
        "licenses/build-provenance/conda-package-licenses.json":
            (json.dumps(license_report, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8"),
        "licenses/build-provenance/environment.yml": spec.read_bytes(),
        "licenses/build-provenance/pip-freeze.txt":
            (_run([prefix / "python.exe", "-m", "pip", "freeze", "--all"]) + "\n").encode("utf-8"),
    }
    provenance = {"schema_version": "asf-runtime-build-provenance/1",
        "upstream_repository": "https://github.com/ASFHyP3/burst2safe",
        "upstream_version": ASF_UPSTREAM_VERSION, "upstream_commit": ASF_UPSTREAM_COMMIT,
        "upstream_source_sha256": source_sha, "environment_spec_sha256": sha256_file(spec),
        "conda_explicit_lock_path": LOCK_MEMBER, "conda_explicit_lock_sha256": sha256_bytes(lock_bytes),
        "conda_package_count": len(packages), "conda_pack_version": conda_pack_version,
        "python_version": observed["python_version"], "gdal_version": observed["gdal_version"],
        "proj_version": observed["proj_version"], "resolved_conda_packages": packages,
        "runtime_import_smoke": observed, "sentinel_data_downloaded": False}
    extras["licenses/build-provenance/runtime-build.json"] = (
        json.dumps(provenance, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    manifest_fields = {
        "python_version": observed["python_version"], "gdal_version": observed["gdal_version"],
        "proj_version": observed["proj_version"], "upstream_source_sha256": source_sha,
        "environment_build": {"manager": "conda-forge", "conda_pack_version": conda_pack_version,
            "environment_spec_sha256": provenance["environment_spec_sha256"],
            "explicit_lock_path": LOCK_MEMBER, "explicit_lock_sha256": provenance["conda_explicit_lock_sha256"],
            "package_count": len(packages)}}

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="insar-asf-runtime-") as temporary_dir:
        raw = Path(temporary_dir) / "conda-pack-runtime.zip"
        pack_executable = prefix / "Scripts" / "conda-pack.exe"
        if not pack_executable.is_file():
            raise RuntimeError("conda-pack executable is missing from the ASF build environment")
        _run([pack_executable, "--prefix", prefix, "--output", raw, "--format", "zip"])
        result = _wrap_conda_archive(raw, output, extras, manifest_fields)
    return {**result, "conda_package_count": len(packages),
        "conda_explicit_lock_sha256": provenance["conda_explicit_lock_sha256"],
        "environment_spec_sha256": provenance["environment_spec_sha256"],
        "network_started": False, "sentinel_data_downloaded": False,
        "scientific_acceptance": False}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment-prefix", type=Path, required=True)
    parser.add_argument("--upstream-source", type=Path, required=True)
    parser.add_argument("--environment-spec", type=Path,
        default=REPOSITORY_ROOT / "packaging/native_desktop/asf-runtime-environment.yml")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = build(args)
    except Exception as exc:
        print(f"ASF runtime packaging failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
