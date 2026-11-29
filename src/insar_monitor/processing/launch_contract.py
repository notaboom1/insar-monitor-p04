"""Short-lived, content-bound receipts for native processing launches.

Receipts protect against stale inputs/configuration and record the exact engine
entrypoint available to the launcher. They are reproducibility records, not
signed attestations and not evidence of scientific validity.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import uuid
from typing import Any, Iterable, Mapping

from .supervisor import run_supervised


class LaunchContractError(ValueError):
    """A launch receipt or one of its bound inputs is invalid or stale."""


_SCHEMA = "INSAR_NATIVE_LAUNCH_RECEIPT"
_VERSION = "1.0"
_RUNTIME_ENVIRONMENT_KEYS = (
    "PATH", "PYTHONPATH", "PYTHONHOME", "PYTHONNOUSERSITE", "VIRTUAL_ENV",
    "CONDA_PREFIX", "CONDA_DEFAULT_ENV", "HOME", "USERPROFILE", "SYSTEMROOT",
    "WINDIR", "PATHEXT", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "ISCE_HOME",
    "ISCE_ROOT", "MINTPY_HOME", "GDAL_DATA", "PROJ_LIB", "MPLCONFIGDIR",
    "TMP", "TEMP", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "TZ",
    "OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
    "INSAR_ENGINE_BUILD_DIGEST",
)


def canonical_sha256(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
            size += len(block)
    return digest.hexdigest(), size


def fingerprint(path: Path, *, label: str, kind: str = "file") -> dict[str, Any]:
    """Fingerprint a regular file or a deterministic directory tree.

    Root symlinks are resolved once and the resolved path is recorded. Symlinks
    inside directory trees are rejected so a tree digest cannot escape its root.
    """
    try:
        resolved = Path(path).resolve(strict=True)
    except OSError as exc:
        raise LaunchContractError(f"{label} is missing or inaccessible") from exc
    if kind == "file":
        if not resolved.is_file():
            raise LaunchContractError(f"{label} must be a regular file")
        digest, size = _sha256_file(resolved)
        if size <= 0:
            raise LaunchContractError(f"{label} must not be empty")
        return {"label": label, "kind": kind, "path": str(resolved),
                "file_count": 1, "total_bytes": size, "mode": stat.S_IMODE(resolved.stat().st_mode),
                "sha256": digest}
    if kind != "tree":
        raise LaunchContractError(f"unsupported fingerprint kind: {kind}")
    if not resolved.is_dir():
        raise LaunchContractError(f"{label} must be a directory")
    tree_digest = hashlib.sha256()
    file_count = 0
    total_bytes = 0
    try:
        def walk_error(exc: OSError) -> None:
            raise exc

        for current, dir_names, file_names in os.walk(resolved, followlinks=False, onerror=walk_error):
            base = Path(current)
            dir_names.sort()
            file_names.sort()
            for name in list(dir_names):
                candidate = base / name
                if candidate.is_symlink():
                    raise LaunchContractError(f"{label} contains a nested directory symlink")
                if not candidate.is_dir():
                    raise LaunchContractError(f"{label} contains a non-directory entry")
                relative = candidate.relative_to(resolved).as_posix().encode("utf-8")
                mode = stat.S_IMODE(candidate.stat(follow_symlinks=False).st_mode)
                tree_digest.update(b"D\0" + relative + b"\0" + str(mode).encode("ascii") + b"\n")
            for name in file_names:
                candidate = base / name
                if candidate.is_symlink():
                    raise LaunchContractError(f"{label} contains a nested file symlink")
                mode = candidate.stat(follow_symlinks=False).st_mode
                if not stat.S_ISREG(mode):
                    raise LaunchContractError(f"{label} contains a non-regular file")
                relative = candidate.relative_to(resolved).as_posix().encode("utf-8")
                file_hash, size = _sha256_file(candidate)
                tree_digest.update(b"F\0" + relative + b"\0" + str(size).encode("ascii") + b"\0")
                tree_digest.update(str(stat.S_IMODE(mode)).encode("ascii") + b"\0")
                tree_digest.update(file_hash.encode("ascii") + b"\n")
                file_count += 1
                total_bytes += size
    except OSError as exc:
        raise LaunchContractError(f"could not fingerprint {label}") from exc
    if file_count == 0 or total_bytes == 0:
        raise LaunchContractError(f"{label} has no non-empty regular files")
    return {"label": label, "kind": kind, "path": str(resolved),
            "file_count": file_count, "total_bytes": total_bytes,
            "root_mode": stat.S_IMODE(resolved.stat().st_mode),
            "sha256": tree_digest.hexdigest()}


def resolve_executable(executable: str | Path) -> Path:
    value = str(executable)
    candidate = Path(value)
    if candidate.is_absolute() or os.sep in value or (os.altsep and os.altsep in value):
        found = candidate
    else:
        located = shutil.which(value)
        if not located:
            raise LaunchContractError(f"engine executable is not on PATH: {value}")
        found = Path(located)
    try:
        resolved = found.resolve(strict=True)
    except OSError as exc:
        raise LaunchContractError("engine executable is missing or inaccessible") from exc
    if not resolved.is_file():
        raise LaunchContractError("engine executable must be a regular file")
    return resolved


def observe_engine(executable: str | Path, *, cwd: Path,
                   log_directory: Path | None = None,
                   version_args: Iterable[str] = ("--version",)) -> dict[str, Any]:
    """Bind an executable hash and bounded version-probe outcome.

    Some legacy entrypoints reject ``--version``. That outcome is recorded
    exactly; the entrypoint bytes and caller-declared ISCE2 build digest remain
    bound, while the limitation stays visible in the receipt.
    """
    binary = resolve_executable(executable)
    binary_hash, binary_size = _sha256_file(binary)
    runtime_environment = {name: os.environ[name] for name in _RUNTIME_ENVIRONMENT_KEYS
                           if name in os.environ}
    args = [str(part) for part in version_args]
    probe_result: dict[str, Any]
    probe_cwd = Path(cwd).resolve(strict=True)
    log_root = Path(log_directory).resolve() if log_directory is not None else probe_cwd
    log_root.mkdir(parents=True, exist_ok=True)
    log_path = log_root / f".insar-engine-probe-{uuid.uuid4().hex}.log"
    try:
        result = run_supervised([str(binary), *args], cwd=probe_cwd, log_path=log_path,
                                timeout_seconds=15, max_log_bytes=32 * 1024,
                                poll_interval_seconds=0.025, env=runtime_environment)
        preview = log_path.read_bytes().decode("utf-8", errors="replace")[-8192:]
        probe_result = {"status": "OBSERVED" if result.returncode == 0 and preview.strip() else "UNAVAILABLE",
                        "argv": [str(binary), *args], "returncode": result.returncode,
                        "timed_out": result.timed_out, "cancelled": result.cancelled,
                        "process_tree_stopped": result.process_tree_stopped,
                        "sha256": result.log_sha256, "bytes": result.log_bytes_total,
                        "preview": preview}
    except Exception as exc:
        probe_result = {"status": "UNAVAILABLE", "argv": [str(binary), *args],
                        "error_type": type(exc).__name__}
    finally:
        try:
            log_path.unlink(missing_ok=True)
        except OSError:
            pass
    body = {"scope": "resolved executable bytes, version-probe output, and selected runtime environment variables",
            "path": str(binary), "sha256": binary_hash, "size_bytes": binary_size,
            "version_probe": probe_result, "runtime_environment": runtime_environment,
            "runtime_environment_sha256": canonical_sha256(runtime_environment)}
    body["fingerprint"] = canonical_sha256(body)
    return body


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _validate_declared_engine_build(declared_engine: Mapping[str, Any] | None) -> dict[str, Any]:
    declared = dict(declared_engine or {})
    digest = declared.get("build_digest")
    if digest is None:
        return declared
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
        raise LaunchContractError("declared engine build_digest must be a SHA-256 hex value")
    observed = os.environ.get("INSAR_ENGINE_BUILD_DIGEST", "")
    if observed.casefold() != digest.casefold():
        raise LaunchContractError("INSAR_ENGINE_BUILD_DIGEST is missing or differs from the declared engine build_digest")
    return declared


def prepare_receipt(path: Path, *, adapter: str, contract: Mapping[str, Any],
                    input_specs: Iterable[tuple[str, Path, str]],
                    evidence_specs: Iterable[tuple[str, Path]],
                    executable: str | Path, cwd: Path,
                    probe_directory: Path | None = None,
                    declared_engine: Mapping[str, Any] | None = None,
                    expires_in_seconds: int = 900) -> dict[str, Any]:
    if isinstance(expires_in_seconds, bool) or not isinstance(expires_in_seconds, int) or not 60 <= expires_in_seconds <= 86400:
        raise LaunchContractError("receipt lifetime must be an integer from 60 through 86400 seconds")
    declared = _validate_declared_engine_build(declared_engine)
    resolved_executable = resolve_executable(executable)
    fingerprints = [fingerprint(item_path, label=label, kind=kind)
                    for label, item_path, kind in input_specs]
    evidence = [fingerprint(item_path, label=label, kind="file")
                for label, item_path in evidence_specs]
    engine = observe_engine(resolved_executable, cwd=Path(cwd), log_directory=probe_directory)
    now = _utc_now()
    body: dict[str, Any] = {
        "schema_version": _VERSION,
        "kind": _SCHEMA,
        "adapter": adapter,
        "status": "READY_TO_LAUNCH",
        "created_at_utc": now.isoformat().replace("+00:00", "Z"),
        "expires_at_utc": (now + timedelta(seconds=expires_in_seconds)).isoformat().replace("+00:00", "Z"),
        "contract": dict(contract),
        "contract_sha256": canonical_sha256(contract),
        "inputs": fingerprints,
        "evidence_files": evidence,
        "engine": {"declared": declared, "observed_entrypoint": engine},
        "scientific_readiness": "NOT_VALIDATED",
        "scientific_acceptance": False,
    }
    body["receipt_sha256"] = canonical_sha256(body)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(body, stream, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
    except FileExistsError as exc:
        raise LaunchContractError("refusing to overwrite an existing launch receipt") from exc
    return body


def verify_receipt(path: Path, *, adapter: str, contract: Mapping[str, Any],
                   executable: str | Path, cwd: Path,
                   probe_directory: Path | None = None,
                   declared_engine: Mapping[str, Any] | None = None) -> dict[str, Any]:
    try:
        receipt = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LaunchContractError("launch receipt is missing or invalid JSON") from exc
    if (not isinstance(receipt, dict) or receipt.get("kind") != _SCHEMA
            or receipt.get("schema_version") != _VERSION
            or receipt.get("status") != "READY_TO_LAUNCH"):
        raise LaunchContractError("launch receipt has an unsupported schema or state")
    recorded_hash = receipt.get("receipt_sha256")
    unhashed = {key: value for key, value in receipt.items() if key != "receipt_sha256"}
    if not isinstance(recorded_hash, str) or canonical_sha256(unhashed) != recorded_hash:
        raise LaunchContractError("launch receipt integrity check failed")
    try:
        expires = datetime.fromisoformat(str(receipt["expires_at_utc"]).replace("Z", "+00:00"))
    except (KeyError, ValueError) as exc:
        raise LaunchContractError("launch receipt expiry is invalid") from exc
    if expires.tzinfo is None or _utc_now() >= expires:
        raise LaunchContractError("launch receipt is stale or has no timezone")
    if receipt.get("adapter") != adapter:
        raise LaunchContractError("launch receipt belongs to another adapter")
    if receipt.get("contract_sha256") != canonical_sha256(contract):
        raise LaunchContractError("launch parameters differ from the prepared receipt")
    declared = _validate_declared_engine_build(declared_engine)
    if receipt.get("engine", {}).get("declared", {}) != declared:
        raise LaunchContractError("declared engine identity differs from the prepared receipt")
    for recorded in receipt.get("inputs", []):
        current = fingerprint(Path(recorded["path"]), label=recorded["label"], kind=recorded["kind"])
        if current != recorded:
            raise LaunchContractError(f"bound input changed since receipt preparation: {recorded['label']}")
    for recorded in receipt.get("evidence_files", []):
        current = fingerprint(Path(recorded["path"]), label=recorded["label"], kind="file")
        if current != recorded:
            raise LaunchContractError(f"bound evidence changed since receipt preparation: {recorded['label']}")
    observed = observe_engine(executable, cwd=Path(cwd), log_directory=probe_directory)
    if observed != receipt.get("engine", {}).get("observed_entrypoint"):
        raise LaunchContractError("engine executable or observed version probe changed since receipt preparation")
    return receipt
