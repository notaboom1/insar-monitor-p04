"""Local desktop queue with exclusive worker leases and completion identities.

A child acquires its job lease and receives a parent handshake before work.
Restart waits for old worker leases; it never promotes interrupted products.
This local profile does not replace the planned production job architecture.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import threading
import time
import uuid

TERMINAL = {"COMPLETED", "FAILED", "CANCELLED", "INTERRUPTED"}
_STATES = TERMINAL | {"QUEUED", "RUNNING", "CANCELLING"}
_DECISION_SOURCES = {"accepted_recommendation", "manual_override", "manual_input", "advanced_json"}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path, value):
    """Replace only an owned record, with closed handles before Windows rename."""
    path = Path(path)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            # A single buffered write avoids thousands of small writes for catalogue snapshots.
            stream.write(json.dumps(value, ensure_ascii=True, allow_nan=False, sort_keys=True))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        # Windows can briefly deny replacement while a concurrent reader has
        # the old record open without FILE_SHARE_DELETE. Retry that sharing
        # conflict; other failures still surface after a short bounded wait.
        for attempt in range(12):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == 11:
                    raise
                time.sleep(0.025)
    finally:
        temporary.unlink(missing_ok=True)


def parse_json(payload, limit=2 * 1024**2):
    """Bounded objects without duplicate keys, nonfinite values or huge integers."""
    if not isinstance(payload, (str, bytes)) or len(payload) > limit:
        raise ValueError("JSON record exceeds its byte budget")
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result or "\0" in key:
                raise ValueError("duplicate or invalid JSON key")
            result[key] = value
        return result
    def integer(text):
        if len(text) > 20:
            raise ValueError("JSON integer exceeds signed 64-bit storage")
        value = int(text)
        if not -(2**63) <= value < 2**63:
            raise ValueError("JSON integer exceeds signed 64-bit storage")
        return value
    def number(text):
        value = float(text)
        if not math.isfinite(value):
            raise ValueError("JSON numbers must be finite")
        return value
    try:
        value = json.loads(payload, object_pairs_hook=unique, parse_int=integer, parse_float=number,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite JSON")))
        if not isinstance(value, dict):
            raise ValueError("JSON record must be an object")
        def bounded(item, depth=0):
            if depth > 32:
                raise ValueError("JSON nesting exceeds 32 levels")
            if isinstance(item, dict):
                for child in item.values():
                    bounded(child, depth + 1)
            elif isinstance(item, list):
                for child in item:
                    bounded(child, depth + 1)
            elif isinstance(item, str) and "\0" in item:
                raise ValueError("JSON text cannot contain NUL")
        bounded(value)
        return value
    except (UnicodeError, RecursionError, OverflowError) as exc:
        raise ValueError("Invalid bounded JSON record") from exc


def file_identity(path):
    value = Path(path).lstat()
    if not stat.S_ISREG(value.st_mode):
        raise ValueError("Artifact must be a regular local file")
    return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)


def sha256_file(path, *, cancelled=None):
    before = file_identity(path)
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        opened = os.fstat(stream.fileno())
        opened_identity = (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns,
                           opened.st_ctime_ns)
        # Windows path stat and descriptor fstat expose incompatible ctime values.
        # Keep the full path identity checks before and after the read; compare only
        # fields with stable path/descriptor semantics while the handle is open.
        expected_open_identity = before[:4] if os.name == "nt" else before
        if opened_identity[:len(expected_open_identity)] != expected_open_identity:
            raise ValueError("Artifact changed before hashing")
        while chunk := stream.read(1024**2):
            if cancelled is not None and cancelled():
                raise InterruptedError("Checksum verification cancelled")
            digest.update(chunk)
    if file_identity(path) != before:
        raise ValueError("Artifact changed while hashing")
    return digest.hexdigest()


def read_json(path, limit=2 * 1024**2):
    path = Path(path)
    for attempt in range(12):
        before = file_identity(path)
        if before[2] > limit:
            raise ValueError("JSON record is not a bounded local file")
        try:
            with path.open("rb") as stream:
                payload = stream.read(limit + 1)
        except PermissionError:
            # Windows security scanners can briefly deny opening a file while
            # its owner atomically replaces the JSON record.
            if attempt == 11:
                raise
            time.sleep(0.025)
            continue
        if file_identity(path) != before:
            # A normal atomic progress update can replace the path between
            # lstat and the post-read identity check. Discard those bytes and
            # retry against the new record; persistent churn remains bounded.
            if attempt == 11:
                raise ValueError("JSON record changed while being read")
            time.sleep(0.025)
            continue
        return parse_json(payload, limit)


def validate_decision_provenance(value):
    """Validate small, secret-free UI decision metadata stored beside a job."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("JOB_DECISION_PROVENANCE_INVALID: unsupported decision record")
    schema = value.get("schema_version")
    expected_keys = ({"schema_version", "mode", "entries"}
                     if schema == "sarvex-parameter-decisions/1" else
                     {"schema_version", "policy_version", "mode", "entries"}
                     if schema == "sarvex-parameter-decisions/2" else set())
    policy_version = value.get("policy_version")
    if (not expected_keys or set(value) != expected_keys
            or not isinstance(value.get("mode"), str) or value["mode"] not in {"user", "advanced"}
            or not isinstance(value.get("entries"), list) or len(value["entries"]) > 64):
        raise ValueError("JOB_DECISION_PROVENANCE_INVALID: unsupported decision record")
    if schema == "sarvex-parameter-decisions/2" and (
            not isinstance(policy_version, str)
            or not re.fullmatch(r"sarvex-user-guidance/[0-9]+\.[0-9]+\.[0-9]+", policy_version)):
        raise ValueError("JOB_DECISION_PROVENANCE_INVALID: unsupported policy version")
    entries = []
    for item in value["entries"]:
        if (not isinstance(item, dict)
                or set(item) != {"parameter", "selected_value", "source", "basis_code"}
                or not isinstance(item.get("parameter"), str)
                or not re.fullmatch(r"[a-z][a-z0-9_.]{0,79}", item["parameter"])
                or not isinstance(item.get("source"), str) or item["source"] not in _DECISION_SOURCES
                or not isinstance(item.get("basis_code"), str)
                or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", item["basis_code"])):
            raise ValueError("JOB_DECISION_PROVENANCE_INVALID: malformed decision entry")
        selected = item["selected_value"]
        if isinstance(selected, str):
            if len(selected) > 96 or not re.fullmatch(r"[A-Za-z0-9_.+\-]*", selected):
                raise ValueError("JOB_DECISION_PROVENANCE_INVALID: unsafe decision value")
        elif isinstance(selected, bool) or selected is None:
            pass
        elif isinstance(selected, int):
            if not -(2**63) <= selected < 2**63:
                raise ValueError("JOB_DECISION_PROVENANCE_INVALID: decision integer is outside signed 64-bit range")
        elif isinstance(selected, float):
            if not math.isfinite(selected):
                raise ValueError("JOB_DECISION_PROVENANCE_INVALID: non-finite decision value")
        elif (isinstance(selected, list) and len(selected) <= 4
              and all((isinstance(part, int) and not isinstance(part, bool) and -(2**63) <= part < 2**63)
                      or (isinstance(part, float) and math.isfinite(part)) for part in selected)):
            selected = list(selected)
        else:
            raise ValueError("JOB_DECISION_PROVENANCE_INVALID: unsupported decision value")
        entries.append({"parameter": item["parameter"], "selected_value": selected,
                        "source": item["source"], "basis_code": item["basis_code"]})
    result = {"schema_version": value["schema_version"], "mode": value["mode"], "entries": entries}
    if schema == "sarvex-parameter-decisions/2":
        result["policy_version"] = policy_version
    encoded = json.dumps(result, ensure_ascii=True, allow_nan=False, sort_keys=True,
                         separators=(",", ":")).encode("ascii")
    if len(encoded) > 64 * 1024:
        raise ValueError("JOB_DECISION_PROVENANCE_INVALID: decision record exceeds its size limit")
    return result


def decision_provenance_sha256(value):
    encoded = json.dumps(value, ensure_ascii=True, allow_nan=False, sort_keys=True,
                         separators=(",", ":")).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


class QueueBusyError(RuntimeError):
    pass


class QueueUnavailableError(RuntimeError):
    pass


class FileLease:
    """Cross-platform OS lock, released automatically after its process dies."""
    def __init__(self, path):
        self.path, self.stream = Path(path), None

    def acquire(self):
        if self.path.is_symlink():
            raise ValueError("Lease file cannot be a symbolic link")
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(self.path, flags, 0o600)
        stream = os.fdopen(fd, "r+b")
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("Lease must be a regular file")
            if os.name == "nt":
                import msvcrt
                if stream.read(1) == b"":
                    stream.write(b"0")
                    stream.flush()
                stream.seek(0)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            stream.close()
            raise QueueBusyError("Another process owns this lease") from exc
        except BaseException:
            stream.close()
            raise
        self.stream = stream
        return self

    def close(self):
        if self.stream is not None:
            stream, self.stream = self.stream, None
            try:
                if os.name == "nt":
                    import msvcrt
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            finally:
                stream.close()

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *args):
        self.close()


def worker_lease_busy(directory):
    try:
        with FileLease(Path(directory) / "worker.lock"):
            return False
    except QueueBusyError:
        return True


def request_cancel(directory):
    path = Path(directory) / "cancel.request"
    try:
        with path.open("xb"):
            pass
    except FileExistsError:
        file_identity(path)  # never touch a symlink or unrelated target


def _worker_python(executable, *, windows=None):
    """Keep the selected environment; pythonw's private console peer has stdio."""
    path = Path(executable).absolute()
    if (os.name == "nt" if windows is None else windows) and path.name.casefold() == "pythonw.exe":
        path = path.with_name("python.exe")
    if not path.is_file():
        raise FileNotFoundError("The private worker Python executable is missing")
    # Do not resolve a venv symlink: that would discard its pyvenv.cfg context.
    return str(path)


def _worker_environment(record, credential_provider=None, *, login_provider=None, base_environment=None):
    """Build a bounded child environment without exposing Earthdata tokens to unrelated jobs."""
    environment = dict(os.environ if base_environment is None else base_environment)
    environment.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1",
                       PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    if record.get("kind") not in {"asf_stack", "asf_burst", "asf_safe"}:
        for key in ("EARTHDATA_TOKEN", "EARTHDATA_USERNAME", "EARTHDATA_PASSWORD"):
            environment.pop(key, None)
    else:
        login = login_provider() if callable(login_provider) else None
        if login:
            from .credential_store import decode_earthdata_login
            username, password = decode_earthdata_login(login)
            environment.pop("EARTHDATA_TOKEN", None)
            environment.update(EARTHDATA_USERNAME=username, EARTHDATA_PASSWORD=password)
        elif callable(credential_provider):
            earthdata_token = credential_provider()
            if earthdata_token:
                environment["EARTHDATA_TOKEN"] = earthdata_token
    return environment


def _worker_matches_launched_process(ready, launched_pid, *, windows=None):
    """Match the launched process or a direct interpreter child behind a Windows launcher."""
    if (not isinstance(ready, dict) or type(launched_pid) is not int
            or launched_pid < 1):
        return False
    worker_pid = ready.get("pid")
    if type(worker_pid) is not int or worker_pid < 1:
        return False
    if worker_pid == launched_pid:
        return True
    windows = os.name == "nt" if windows is None else windows
    return (windows and type(ready.get("parent_pid")) is int
            and ready["parent_pid"] == launched_pid)


def owned_product_directory(base, relative):
    if (not isinstance(relative, str) or not relative or "\0" in relative
            or Path(relative).is_absolute() or ".." in Path(relative).parts):
        raise ValueError("Product must use a relative owned directory")
    base = Path(base)
    if base.is_symlink():
        raise ValueError("Output directory cannot be a symbolic link")
    candidate = base
    for part in Path(relative).parts:
        candidate /= part
        if candidate.is_symlink():
            raise ValueError("Product directory cannot follow symbolic links")
    directory = candidate.resolve(strict=True)
    if not directory.is_dir() or not directory.is_relative_to(base.resolve(strict=True)):
        raise ValueError("Product path escapes the job directory")
    return directory


def _completion_inventory(directory, record, result):
    from .asf_storage import job_output
    output = job_output(directory, record)
    if record.get("kind") in ("initial_dem", "iw_ties"):
        from .desktop_multi_iw import verify_auxiliary
        return verify_auxiliary(directory, record, result)
    if record.get("kind") == "ps_dem":
        from .desktop_dem import verify_dem
        verify_dem(directory, record, result)
        return {"result_sha256": sha256_file(directory / "result.json"),
                "pipeline_receipt_sha256": sha256_file(directory / "output" / "job.json"),
                "dem_report": result["dem_report"]}
    if record.get("kind") == "comparison":
        if (result.get("schema_version") != "insar-native-job-result/1"
                or result.get("state") != "COMPLETED" or result.get("kind") != "comparison"
                or result.get("scientific_readiness") != "NOT_VALIDATED"
                or result.get("scientific_acceptance") is not False
                or result.get("products") != []):
            raise ValueError("Worker comparison result has an invalid completion contract")
        if sha256_file(directory / "request.json") != record.get("request_sha256"):
            raise ValueError("Submitted comparison request changed during processing")
        if read_json(directory / "output" / "job.json") != result:
            raise ValueError("Worker result disagrees with its comparison receipt")
        comparison = result.get("comparison_report")
        if (not isinstance(comparison, dict)
                or set(comparison) != {"filename", "report_sha256", "decision", "profile"}
                or not isinstance(comparison.get("filename"), str)
                or not re.fullmatch(r"comparison-[0-9a-f]{64}\.json", comparison["filename"])):
            raise ValueError("Worker comparison report descriptor is invalid")
        report_directory = directory.parent.parent / "comparison-reports"
        if report_directory.is_symlink() or not report_directory.is_dir():
            raise ValueError("Comparison report directory is unavailable")
        report_path = report_directory / comparison["filename"]
        from .comparison import read_comparison_report
        report = read_comparison_report(report_path)
        if (report.get("report_sha256") != comparison.get("report_sha256")
                or report.get("decision") != comparison.get("decision")
                or report.get("profile") != comparison.get("profile")
                or report.get("scientific_readiness") != "NOT_VALIDATED"
                or report.get("scientific_acceptance") is not False):
            raise ValueError("Comparison report does not match its completed job result")
        return {"result_sha256": sha256_file(directory / "result.json"),
                "pipeline_receipt_sha256": sha256_file(directory / "output" / "job.json"),
                "comparison_report": dict(comparison)}
    if record.get("kind") == "asf_unpack":
        if (result.get("schema_version") != "insar-native-job-result/1" or result.get("state") != "COMPLETED"
                or result.get("kind") != "asf_unpack" or result.get("scientific_readiness") != "NOT_VALIDATED"
                or result.get("scientific_acceptance") is not False or result.get("products") != []
                or sha256_file(directory / "request.json") != record.get("request_sha256")
                or sha256_file(directory / "preflight.json") != record.get("preflight_sha256")
                or read_json(output / "job.json") != result):
            raise ValueError("Invalid SAFE unpack completion")
        descriptor = result.get("asf_unpack_report") or {}
        if descriptor.get("filename") != "asf-unpack-report.json":
            raise ValueError("Invalid SAFE unpack report")
        report_path = output / descriptor["filename"]
        report = read_json(report_path)
        from .project_sar_inputs import owned_path, parent_info
        parent_info(report.get("parent_slc_id"))
        manifest = owned_path(output, output / "unpacked" /
                              (report["parent_slc_id"] + ".SAFE") / "manifest.safe")
        if (sha256_file(report_path) != descriptor.get("report_sha256")
                or sha256_file(manifest) != report.get("manifest_sha256")
                or report.get("archive_sha256") != read_json(directory / "request.json").get("archive_sha256")):
            raise ValueError("SAFE unpack artifacts changed")
        return {"result_sha256": sha256_file(directory / "result.json"),
                "pipeline_receipt_sha256": sha256_file(output / "job.json"),
                "asf_unpack_report": dict(descriptor)}
    if record.get("kind") == "asf_stack":
        if (result.get("schema_version") != "insar-native-job-result/1"
                or result.get("state") != "COMPLETED" or result.get("kind") != "asf_stack"
                or result.get("scientific_readiness") != "NOT_VALIDATED"
                or result.get("scientific_acceptance") is not False or result.get("products") != []):
            raise ValueError("Worker ASF stack result has an invalid completion contract")
        if sha256_file(directory / "request.json") != record.get("request_sha256"):
            raise ValueError("Submitted ASF stack request changed during processing")
        if sha256_file(directory / "preflight.json") != record.get("preflight_sha256"):
            raise ValueError("Submitted ASF stack preflight changed during processing")
        if read_json(output / "job.json") != result:
            raise ValueError("Worker result disagrees with its ASF stack receipt")
        descriptor = result.get("asf_stack_report")
        if (not isinstance(descriptor, dict)
                or set(descriptor) != {"filename", "report_sha256", "status", "epoch_count"}
                or descriptor.get("filename") != "asf-stack-report.json"
                or not isinstance(descriptor.get("report_sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", descriptor["report_sha256"])
                or type(descriptor.get("epoch_count")) is not int or descriptor["epoch_count"] < 2):
            raise ValueError("Worker ASF stack report descriptor is invalid")
        report_path = output / descriptor["filename"]
        report = read_json(report_path, limit=32 * 1024**2)
        if (sha256_file(report_path) != descriptor["report_sha256"]
                or report.get("status") != descriptor["status"]
                or report.get("epoch_count") != descriptor["epoch_count"]
                or report.get("scientific_readiness") != "NOT_VALIDATED"):
            raise ValueError("ASF stack report does not match its completed job receipt")
        return {"result_sha256": sha256_file(directory / "result.json"),
                "pipeline_receipt_sha256": sha256_file(output / "job.json"),
                "asf_stack_report": dict(descriptor)}
    if record.get("kind") == "asf_safe":
        from .asf_cart import safe_url
        from .planning import canonical_hash
        if (result.get("schema_version") != "insar-native-job-result/1" or result.get("state") != "COMPLETED"
                or result.get("kind") != "asf_safe" or result.get("scientific_readiness") != "NOT_VALIDATED"
                or result.get("scientific_acceptance") is not False or result.get("products") != []
                or sha256_file(directory / "request.json") != record.get("request_sha256")
                or sha256_file(directory / "preflight.json") != record.get("preflight_sha256")
                or read_json(output / "job.json") != result):
            raise ValueError("Invalid ASF SAFE completion contract")
        request = read_json(directory / "request.json")
        parent = request.get("parent_slc_id")
        url = safe_url(parent)
        descriptor = result.get("asf_safe_report")
        if (request.get("kind") != "asf_safe" or request.get("confirm_download") is not True
                or not isinstance(descriptor, dict) or descriptor.get("filename") != "asf-safe-report.json"):
            raise ValueError("Invalid ASF SAFE request or report")
        report_path = output / descriptor["filename"]
        report = read_json(report_path)
        archive = output / "safe-download" / (parent + ".zip")
        from .path_safety import is_junction
        if (sha256_file(report_path) != descriptor.get("report_sha256")
                or report.get("parent_slc_id") != parent or report.get("source_url") != url
                or report.get("status") != "SAFE_ZIP_STRUCTURE_CHECKED"
                or not archive.is_file() or archive.is_symlink() or is_junction(archive)
                or archive.stat().st_size != report.get("bytes") or sha256_file(archive) != report.get("sha256")):
            raise ValueError("ASF SAFE archive or receipt changed")
        return {"result_sha256": sha256_file(directory / "result.json"),
                "pipeline_receipt_sha256": sha256_file(output / "job.json"),
                "asf_safe_report": dict(descriptor)}
    if record.get("kind") == "asf_burst":
        if (result.get("schema_version") != "insar-native-job-result/1"
                or result.get("state") != "COMPLETED" or result.get("kind") != "asf_burst"
                or result.get("scientific_readiness") != "NOT_VALIDATED"
                or result.get("scientific_acceptance") is not False or result.get("products") != []):
            raise ValueError("Worker ASF burst result has an invalid completion contract")
        if (sha256_file(directory / "request.json") != record.get("request_sha256")
                or sha256_file(directory / "preflight.json") != record.get("preflight_sha256")):
            raise ValueError("Submitted ASF burst request or preflight changed during download")
        if read_json(output / "job.json") != result:
            raise ValueError("Worker result disagrees with its ASF burst receipt")
        descriptor = result.get("asf_burst_report")
        if (not isinstance(descriptor, dict)
                or set(descriptor) != {"filename", "report_sha256", "status", "granule_id", "scope"}
                or descriptor.get("filename") != "asf-burst-report.json"
                or not isinstance(descriptor.get("report_sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", descriptor["report_sha256"])
                or descriptor.get("status") != "DOWNLOADED_AND_STRUCTURALLY_VALIDATED"
                or descriptor.get("scope") != "ONE_BURST_ONLY_NOT_COMPLETE_EPOCH_OR_STACK"):
            raise ValueError("Worker ASF burst report descriptor is invalid")
        report_path = output / descriptor["filename"]
        report = read_json(report_path)
        if sha256_file(report_path) != descriptor["report_sha256"]:
            raise ValueError("ASF burst report does not match its completed job receipt")
        from .planning import canonical_hash
        from .ingestion import select_burst
        from .download_config import DownloadSettings
        from .safe_validation import validate_safe
        from .path_safety import is_junction, windows_extended_path
        request = read_json(directory / "request.json")
        if (request.get("schema_version") != "insar-desktop-asf-burst-job/1"
                or request.get("kind") != "asf_burst" or request.get("confirm_download") is not True
                or any(type(request.get(key)) is not int or request[key] < 0
                       for key in ("stack_index", "epoch_index", "burst_index"))):
            raise ValueError("Completed ASF burst request is invalid or lacks download confirmation")
        expected_scene, _ = select_burst(request["plan"], request["stack_index"],
                                         request["epoch_index"], request["burst_index"])
        if (report.get("status") != descriptor["status"]
                or report.get("granule_id") != expected_scene.granule_id
                or descriptor.get("granule_id") != expected_scene.granule_id
                or report.get("plan_hash") != request["plan"].get("manifest_hash")
                or report.get("scope") != descriptor["scope"]
                or report.get("scientific_readiness") != "NOT_VALIDATED"
                or report.get("receipt_hash") != canonical_hash(
                    {key: value for key, value in report.items() if key != "receipt_hash"})):
            raise ValueError("ASF burst report does not match its prepared selection or integrity receipt")
        validation = report.get("validation")
        if (not isinstance(validation, dict) or not isinstance(validation.get("safe_path"), str)
                or validation.get("status") != "SINGLE_BURST_SAFE_STRUCTURALLY_VALIDATED"
                or validation.get("scientific_readiness") != "NOT_VALIDATED"):
            raise ValueError("ASF burst report has no validated SAFE path")
        output_root = windows_extended_path(output).resolve(strict=True)
        safe_path = windows_extended_path(Path(validation["safe_path"]))
        if safe_path.is_symlink() or is_junction(safe_path) or not safe_path.is_dir():
            raise ValueError("Completed ASF burst SAFE is missing or linked")
        safe_path = safe_path.resolve(strict=True)
        if (not safe_path.is_relative_to(output_root) or not safe_path.name.upper().endswith(".SAFE")):
            raise ValueError("Completed ASF burst SAFE escapes its job output")
        settings = DownloadSettings.model_validate(request.get("settings"))
        checked = validate_safe(safe_path, expected_scene, settings=settings)
        receipt_validation = {key: value for key, value in validation.items() if key != "safe_path"}
        if checked != receipt_validation:
            raise ValueError("Completed ASF burst SAFE changed after structural validation")
        return {"result_sha256": sha256_file(directory / "result.json"),
                "pipeline_receipt_sha256": sha256_file(output / "job.json"),
                "asf_burst_report": dict(descriptor)}
    if (result.get("schema_version") != "insar-native-job-result/1" or result.get("state") != "COMPLETED"
            or result.get("kind") != record["kind"] or result.get("scientific_readiness") != "NOT_VALIDATED"
            or result.get("scientific_acceptance") is not False
            or not isinstance(result.get("products"), list) or (not result["products"] and record["kind"] != "safe_coreg")):
        raise ValueError("Worker result has an invalid completion contract")
    if sha256_file(directory / "request.json") != record["request_sha256"]:
        raise ValueError("Submitted request changed during processing")
    specification = read_json(directory / "request.json")
    protocol = specification.get("validation_protocol")
    if (result.get("validation_protocol") != protocol
            or record.get("validation_protocol") != protocol
            or record.get("validation_protocol_sha256") != (protocol.get("protocol_sha256") if protocol else None)
            or record.get("candidate_specification_sha256") != (protocol.get("candidate_specification_sha256") if protocol else None)):
        raise ValueError("Worker result lost or changed the immutable validation protocol")
    if protocol is not None:
        preflight_path = directory / "preflight.json"
        if sha256_file(preflight_path) != record.get("preflight_sha256"):
            raise ValueError("Submitted preflight inventory changed during processing")
        preflight = read_json(preflight_path)
        if preflight.get("normalized_specification", {}).get("validation_protocol") != protocol:
            raise ValueError("Preflight did not retain the candidate validation protocol")
        from .processing.native_pipeline import _canonical_sha256, verify_validation_protocol
        verify_validation_protocol(specification)
        if _canonical_sha256(preflight.get("inventory")) != protocol.get("preflight_inventory_sha256"):
            raise ValueError("Preflight inventory differs from the validation protocol scope")
    if read_json(directory / "output" / "job.json") != result:
        raise ValueError("Worker result disagrees with the pipeline receipt")
    products, names = [], set()
    for item in result["products"]:
        if not isinstance(item, dict) or item.get("kind") not in ("sbas", "ps"):
            raise ValueError("Unsupported completed product")
        if (item.get("scientific_readiness") != "NOT_VALIDATED"
                or item.get("scientific_acceptance") is not False):
            raise ValueError("Product science status must remain NOT_VALIDATED and unaccepted")
        product = owned_product_directory(directory / "output", item.get("directory"))
        if str(product) in names:
            raise ValueError("Completed product directories are duplicated")
        names.add(str(product))
        if item["kind"] == "sbas":
            receipt_name, data_name = "run.json", "native_sbas.h5"
        else:
            tiled = item.get("execution", {}).get("mode") == "tiled"
            receipt_name, data_name = ("tiled_run_state.json" if tiled else "run_state.json"), "result.h5"
        receipt = read_json(product / receipt_name)
        digest = sha256_file(product / data_name)
        if item["kind"] == "sbas":
            expected = receipt.get("product", {})
            good = (receipt.get("state") == "COMPLETED" and expected.get("path") == data_name
                    and expected.get("sha256") == digest)
        else:
            expected = receipt.get("artifacts", {}).get("result_h5", {})
            good = (receipt.get("status") == "COMPLETED" and expected.get("filename") == data_name
                    and expected.get("sha256") == digest)
        if not good:
            raise ValueError("Completed product does not match its engine receipt")
        contract_descriptor = item.get("geometry_time_contract")
        if contract_descriptor is not None:
            if (not isinstance(contract_descriptor, dict)
                    or set(contract_descriptor) != {"file", "bytes", "sha256"}
                    or contract_descriptor.get("file") != "geometry_time_contract.json"
                    or type(contract_descriptor.get("bytes")) is not int
                    or not isinstance(contract_descriptor.get("sha256"), str)):
                raise ValueError("Product geometry/time contract descriptor is invalid")
            contract_path = product / contract_descriptor["file"]
            if (contract_path.is_symlink() or not contract_path.is_file()
                    or file_identity(contract_path)[2] != contract_descriptor["bytes"]
                    or sha256_file(contract_path) != contract_descriptor["sha256"]):
                raise ValueError("Product geometry/time contract failed its hash check")
            contract = read_json(contract_path, limit=65536)
            if (contract.get("schema_version") != "insar-geometry-time-contract/1"
                    or not re.fullmatch(r"[0-9a-f]{64}", str(contract.get("grid_id", "")))):
                raise ValueError("Product geometry/time contract schema is invalid")
            time_contract = contract.get("time")
            if (not isinstance(time_contract, dict)
                    or time_contract.get("axis_time_basis") not in {"UTC_DATE", "UTC_INSTANT"}
                    or not isinstance(time_contract.get("date_labels"), list)
                    or not time_contract["date_labels"]):
                raise ValueError("Product time axis contract is invalid")
            labels = time_contract["date_labels"]
            label_days = []
            for label in labels:
                try:
                    text_label = str(label)
                    if "T" in text_label:
                        label_time = datetime.fromisoformat(text_label.replace("Z", "+00:00"))
                        if label_time.tzinfo is None or label_time.utcoffset() != timezone.utc.utcoffset(label_time):
                            raise ValueError("UTC offset required")
                        label_days.append(label_time.astimezone(timezone.utc).date())
                    else:
                        label_days.append(datetime.strptime(text_label.replace("-", ""), "%Y%m%d").date())
                except (TypeError, ValueError, OverflowError) as exc:
                    raise ValueError("Product date label is invalid") from exc
            if label_days != sorted(label_days) or len(set(label_days)) != len(label_days):
                raise ValueError("Product date labels are not unique and chronological")
            instants = time_contract.get("acquisition_instants_utc")
            if time_contract["axis_time_basis"] == "UTC_INSTANT" and not isinstance(instants, list):
                raise ValueError("Exact-time axis has no UTC acquisition instants")
            if instants is not None:
                if not isinstance(instants, list) or len(instants) != len(labels):
                    raise ValueError("Acquisition instants do not match the declared date axis")
                normalized = []
                for label, value in zip(labels, instants):
                    try:
                        text_label, text_value = str(label), str(value)
                        if "T" in text_label:
                            label_time = datetime.fromisoformat(text_label.replace("Z", "+00:00"))
                            if label_time.tzinfo is None or label_time.utcoffset() != timezone.utc.utcoffset(label_time):
                                raise ValueError("UTC offset required")
                            day = label_time.astimezone(timezone.utc).date()
                        else:
                            day = datetime.strptime(text_label.replace("-", ""), "%Y%m%d").date()
                        instant = datetime.fromisoformat(text_value.replace("Z", "+00:00"))
                        if instant.tzinfo is None or instant.utcoffset() != timezone.utc.utcoffset(instant):
                            raise ValueError("UTC offset required")
                        canonical = instant.astimezone(timezone.utc)
                        if canonical.date() != day:
                            raise ValueError("date mismatch")
                        normalized.append(canonical)
                    except (TypeError, ValueError, OverflowError) as exc:
                        raise ValueError("Acquisition instant does not match its date label") from exc
                if normalized != sorted(normalized) or len(set(normalized)) != len(normalized):
                    raise ValueError("Acquisition instants are not unique and chronological")
            los, units, mask = contract.get("los"), contract.get("units"), contract.get("mask_semantics")
            if (not isinstance(los, dict) or los.get("positive") != "toward_satellite"
                    or not isinstance(units, dict) or units.get("displacement") not in {"m", "mm"}
                    or units.get("velocity") not in {"m/year", "mm/year"}
                    or not isinstance(mask, dict) or not isinstance(mask.get("component_datum"), str)
                    or not mask["component_datum"]):
                raise ValueError("Product sign, units or component datum are missing")
            asset_entries = []
            if isinstance(contract.get("geometry_asset"), dict):
                asset_entries.append(contract["geometry_asset"])
            geometry_assets = contract.get("geometry_assets", [])
            if not isinstance(geometry_assets, list):
                raise ValueError("Geometry asset inventory is invalid")
            asset_entries.extend(geometry_assets)
            if not asset_entries:
                raise ValueError("Geometry/time contract does not bind any measured geometry asset")
            grid = contract.get("grid")
            if isinstance(grid, dict) and grid.get("kind") == "radar_sparse_points":
                identity = json.dumps({"shape": grid.get("full_resolution_shape"),
                    "burst": grid.get("reference_burst"), "geometry_assets": geometry_assets},
                    sort_keys=True, separators=(",", ":"), allow_nan=False)
                if hashlib.sha256(identity.encode("utf-8")).hexdigest() != contract["grid_id"]:
                    raise ValueError("Sparse radar grid identifier does not bind its measured geometry assets")
                fields = contract.get("geometry_fields")
                by_role = {entry.get("role"): entry for entry in geometry_assets if isinstance(entry, dict)}
                units_by_role = {"height": "m", "latitude": "degree", "longitude": "degree",
                                 "incidenceAngle": "degree", "azimuthAngle": "degree"}
                if (not isinstance(fields, dict) or set(fields) != set(units_by_role)
                        or set(by_role) != set(units_by_role) or len(by_role) != len(geometry_assets)):
                    raise ValueError("Sparse radar grid does not declare all measured geometry fields")
                for role, unit in units_by_role.items():
                    field, asset = fields[role], by_role[role]
                    if (not isinstance(field, dict) or field.get("sha256") != asset.get("sha256")
                            or field.get("path_relative_to_job") != asset.get("path_relative_to_job")
                            or field.get("unit") != unit):
                        raise ValueError(f"Sparse radar geometry field {role} is not bound to its asset")
            request = read_json(directory / "request.json")
            for asset in asset_entries:
                relative = asset.get("path_relative_to_job") if isinstance(asset, dict) else None
                if isinstance(relative, str):
                    if Path(relative).is_absolute() or ".." in Path(relative).parts:
                        raise ValueError("Geometry asset path must remain within the output job")
                    candidate = directory / "output"
                    for part in Path(relative).parts:
                        candidate /= part
                        if candidate.is_symlink():
                            raise ValueError("Geometry asset path follows a symbolic link")
                    asset_path = candidate.resolve(strict=True)
                    if not asset_path.is_relative_to((directory / "output").resolve()):
                        raise ValueError("Geometry asset escapes the output job")
                elif (item["kind"] in {"sbas", "ps"} and request.get("kind") == item["kind"]
                      and isinstance(asset, dict) and isinstance(asset.get("name"), str)
                      and Path(asset["name"]).name == asset["name"]
                      and isinstance(request.get("input"), str)):
                    source = Path(request["input"]).resolve(strict=True)
                    asset_path = source.parent / asset["name"]
                else:
                    raise ValueError("Geometry asset has no verifiable path")
                if (asset_path.is_symlink() or not asset_path.is_file()
                        or not re.fullmatch(r"[0-9a-f]{64}", str(asset.get("sha256", "")))
                        or sha256_file(asset_path) != asset.get("sha256")):
                    raise ValueError("Hash-bound geometry asset is missing or changed")
        products.append({"kind": item["kind"], "directory": item["directory"],
            "receipt": receipt_name, "receipt_sha256": sha256_file(product / receipt_name),
            "data": data_name, "data_sha256": digest, "data_bytes": file_identity(product / data_name)[2],
            **({"geometry_time_contract": contract_descriptor} if contract_descriptor is not None else {})})
    completion = {"result_sha256": sha256_file(directory / "result.json"),
        "pipeline_receipt_sha256": sha256_file(directory / "output" / "job.json"), "products": products}
    if record["kind"] == "safe_coreg":
        from .desktop_preparation import completion as preparation_completion
        completion["coreg_source"] = preparation_completion(directory, record, result, specification)
    if specification.get("coreg_source") is not None:
        if result.get("coreg_source") != specification["coreg_source"]:
            raise ValueError("Result lost its reviewed preparation")
        completion["reused_coreg"] = specification["coreg_source"]
    elif specification.get("auto_fetch_precise_orbits") is True:
        from .automatic_inputs import verify_auto_orbit_manifest
        manifest_path = directory / "auxiliary" / "poeorb-manifest.json"
        verified = verify_auto_orbit_manifest(specification, manifest_path)
        completion["automatic_inputs"] = {"filename": "auxiliary/poeorb-manifest.json",
            "manifest_sha256": verified["manifest_sha256"],
            "entry_count": verified["entry_count"], "acquisition_ids": verified["acquisition_ids"]}
    return completion


def _open_local_folder(path):
    if os.name != "nt" or not hasattr(os, "startfile"):
        raise ValueError("Відкриття папки доступне у Windows.")
    os.startfile(str(path))


class LocalJobQueue:
    # Desktop supplies the project store resolver. Standalone queues retain
    # their original data directory when no project store is attached.
    project_directory = None

    def _asf_storage(self, project_id):
        from .asf_storage import cache_base
        if project_id is not None and (not isinstance(project_id, str)
                                       or not re.fullmatch(r"[0-9a-f]{32}", project_id)):
            raise ValueError("Invalid project identifier")
        project = self.project_directory(project_id) if project_id and self.project_directory else None
        cache = cache_base(self.root.parent, project)
        return project, cache

    @staticmethod
    def _bind_asf_storage(record, project):
        if project is not None:
            record["asf_project_directory"] = str(project)

    def output_directory(self, job_id):
        from .asf_storage import job_output
        directory = self._directory(job_id)
        return job_output(directory, self._record(job_id))

    def __init__(self, directory, *, poll_seconds=0.2, cancellation_grace_seconds=10, _download_lane=False):
        for value in (poll_seconds, cancellation_grace_seconds):
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError("Queue time intervals must be finite and positive")
        self.root = Path(directory).absolute()
        self.poll_seconds, self.cancellation_grace_seconds = poll_seconds, cancellation_grace_seconds
        self._mutex, self._lifecycle = threading.RLock(), threading.Lock()
        self._wake, self._stop = threading.Event(), threading.Event()
        self._thread = self._lease = self._process = None
        self._active_id = self._log_stream = self._cancel_since = self._terminate_since = None
        self._handshake_sent, self._orphans, self._fatal = False, set(), None
        self.credential_provider = None
        self.login_provider = None
        self._owner = self
        self._queue_scan_at = 0.0
        self._queued_cache = []
        self._discard_pending = set()
        # Extra lanes run only ASF transfers. Other processing remains exclusive.
        self._download_lanes = []
        if not _download_lane:
            for _ in range(2):
                lane = LocalJobQueue(directory, poll_seconds=poll_seconds,
                    cancellation_grace_seconds=cancellation_grace_seconds, _download_lane=True)
                lane._mutex = self._mutex
                lane._owner = self
                self._download_lanes.append(lane)

    def _slots(self):
        return [self, *self._download_lanes]

    def _record(self, job_id):
        record = read_json(self._directory(job_id) / "job.json")
        if record.get("id") != job_id or record.get("state") not in _STATES or not isinstance(record.get("created_utc"), str):
            raise ValueError("Invalid queue job record")
        return record

    def start(self):
        with self._lifecycle, self._mutex:
            if self._thread is not None:
                if self._thread.is_alive() and not self._fatal and not self._stop.is_set():
                    return self
                raise QueueUnavailableError("Close the stopped queue before restarting it")
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            self._lease = FileLease(self.root / "queue.lock").acquire()
            try:
                self._orphans.clear()
                self._discard_pending.clear()
                self._fatal = None
                for directory in self.root.iterdir():
                    if directory.is_symlink() or not directory.is_dir() or not re.fullmatch(r"[0-9a-f]{32}", directory.name):
                        continue
                    try:
                        item = self._record(directory.name)
                    except (OSError, ValueError, KeyError, TypeError):
                        continue
                    if item.get("discard_state") == "PENDING":
                        self._discard_pending.add(directory.name)
                    if item["state"] in ("RUNNING", "CANCELLING"):
                        request_cancel(directory)
                        busy = worker_lease_busy(directory)
                        if busy:
                            self._orphans.add(directory.name)
                        # Acquiring the queue lease while this job is still
                        # nonterminal proves its previous queue owner was lost.
                        # Record that at restart too: the worker may observe the
                        # cancellation and release its lease before its stdin
                        # watchdog gets scheduled to write this marker.
                        owner_lost = directory / "owner_lost.json"
                        if not owner_lost.exists():
                            try:
                                atomic_json(owner_lost, {"code": "PARENT_LOST", "updated_utc": utc_now()})
                            except OSError:
                                pass
                        item.update(state="CANCELLING" if busy else "INTERRUPTED", finished_utc=None if busy else utc_now(),
                            error={"code": "DESKTOP_RESTARTED", "message": "Previous worker ownership was lost; retained outputs are not promoted."})
                        attempts = item.get("attempts", [])
                        if not busy and attempts and attempts[-1].get("state") == "RUNNING":
                            attempts[-1].update(state="INTERRUPTED", finished_utc=item["finished_utc"], error=item["error"])
                        atomic_json(directory / "job.json", item)
                self._stop.clear()
                atomic_json(self.root / "queue_status.json", {"state": "RUNNING", "updated_utc": utc_now()})
                self._thread = threading.Thread(target=self._loop, name="insar-local-queue", daemon=True)
                self._thread.start()
                return self
            except BaseException:
                self._lease.close()
                self._lease = self._thread = None
                raise

    def _directory(self, job_id):
        from .path_safety import is_junction
        if not isinstance(job_id, str) or not re.fullmatch(r"[0-9a-f]{32}", job_id):
            raise KeyError("Unknown job")
        directory = self.root / job_id
        if directory.is_symlink() or is_junction(directory) or not directory.is_dir():
            raise KeyError("Unknown job")
        return directory

    def health(self):
        with self._mutex:
            return {"state": "FAILED" if self._fatal else "STOPPED" if self._stop.is_set() or self._thread is None else "RUNNING",
                    "error": self._fatal, "active_job": next((s._active_id for s in self._slots() if s._active_id), None),
                    "active_jobs": [s._active_id for s in self._slots() if s._active_id],
                    "download_slots": 3, "draining_previous_workers": sorted(self._orphans)}

    def _require_running(self):
        if self._thread is None or not self._thread.is_alive() or self._stop.is_set() or self._fatal:
            raise QueueUnavailableError("The local queue is stopped or failed; restart the desktop application")

    def submit(self, specification, *, label="", project_id=None, decision_provenance=None,
               initial_dem_sha256=None, cancelled=None):
        from .processing.native_pipeline import _input_paths, preflight_native_job
        decision_provenance = validate_decision_provenance(decision_provenance)
        preflight = preflight_native_job(specification)
        if not preflight["ready"]:
            reasons = "; ".join(f"{item['code']}: {item['message']}" for item in preflight["blocking_issues"])
            raise ValueError("JOB_PREFLIGHT_BLOCKED: " + reasons)
        specification = preflight["normalized_specification"]
        if initial_dem_sha256 is not None:
            if specification["kind"] not in ("safe_ps", "safe_sbas", "safe_coreg") or not re.fullmatch("[0-9a-f]{64}", initial_dem_sha256):
                raise ValueError("Invalid initial DEM binding")
            preflight["initial_dem_sha256"] = initial_dem_sha256
        if "coreg_source" in specification:
            from .desktop_preparation import approved_source
            approved_source(self.root, specification, project_id)
        for source in _input_paths(specification):
            if source.is_dir() and self.root.resolve().is_relative_to(source.resolve()):
                raise ValueError("Queue journals must remain outside immutable input directories")
        if not isinstance(label, str) or len(label) > 240 or "\0" in label:
            raise ValueError("Job label must contain at most 240 characters without NUL")
        if project_id is not None and (not isinstance(project_id, str) or not re.fullmatch(r"[0-9a-f]{32}", project_id)):
            raise ValueError("Project identifier is invalid")
        if preflight.get("safe_archives"):
            from .project_sar_inputs import archive_source
            if project_id and self.project_directory:
                preflight["safe_cache_project"] = str(self.project_directory(project_id))
            for item in preflight["safe_archives"]:
                source = Path(item["source"]["path"])
                # Bind an ASF download to its completed job receipt. Arbitrary
                # locally selected ZIPs have no upstream checksum to attest.
                if (source.parent.name == "safe-download" and source.parents[1].name == "output"
                        and re.fullmatch("[0-9a-f]{32}", source.parents[2].name)):
                    receipt = self.get(source.parents[2].name)
                    if receipt["kind"] != "asf_safe" or receipt["state"] != "COMPLETED":
                        raise ValueError("Incomplete SAFE ZIP download")
                    archive, _, digest = archive_source(self, receipt)
                    if not archive.samefile(source):
                        raise ValueError("SAFE ZIP does not match its job")
                    item["expected_sha256"] = digest
        with self._mutex:
            self._require_running()  # close() may have run concurrently with validation
            if cancelled is not None and cancelled():
                raise InterruptedError("Підготовку запуску перервано.")
            # Repeated submission of the same active request returns its existing
            # job. Completed runs remain immutable and may be explicitly rerun.
            if self.root.exists():
                for candidate in self.root.iterdir():
                    if not re.fullmatch(r"[0-9a-f]{32}", candidate.name):
                        continue
                    existing = self._record(candidate.name)
                    if (existing.get("state") in {"QUEUED", "RUNNING", "CANCELLING"}
                            and existing.get("project_id") == project_id
                            and existing.get("label") == (label.strip() or specification["kind"].upper())
                            and existing.get("initial_dem_sha256") == initial_dem_sha256
                            and existing.get("decision_provenance") == decision_provenance
                            and self.request(candidate.name) == specification):
                        return self.get(candidate.name)
            job_id = uuid.uuid4().hex
            directory = self.root / job_id
            directory.mkdir(mode=0o700)
            atomic_json(directory / "request.json", specification)
            atomic_json(directory / "preflight.json", preflight)
            record = {"id": job_id, "label": label.strip() or specification["kind"].upper(),
                "kind": specification["kind"], "state": "QUEUED", "created_utc": utc_now(),
                "started_utc": None, "finished_utc": None, "scientific_readiness": "NOT_VALIDATED",
                "validation_protocol": specification.get("validation_protocol"),
                "validation_protocol_sha256": (specification.get("validation_protocol") or {}).get("protocol_sha256"),
                "candidate_specification_sha256": (specification.get("validation_protocol") or {}).get("candidate_specification_sha256"),
                "attempt": 0, "attempts": [],
                "request_sha256": sha256_file(directory / "request.json"),
                "preflight_sha256": sha256_file(directory / "preflight.json")}
            if initial_dem_sha256 is not None:
                record["initial_dem_sha256"] = initial_dem_sha256
            if decision_provenance is not None:
                record["decision_provenance"] = decision_provenance
                record["decision_provenance_sha256"] = decision_provenance_sha256(decision_provenance)
            if project_id is not None:
                record["project_id"] = project_id
            atomic_json(directory / "job.json", record)
            self._wake.set()
            return record

    def submit_asf_stack(self, body, *, label="ASF багатодатний стек", project_id=None):
        """Queue an explicitly confirmed, bounded ASF burst stack acquisition."""
        if (not isinstance(body, dict) or set(body) != {"plan", "stack_index", "confirm_download", "keep_files"}
                or not isinstance(body.get("plan"), dict)
                or type(body.get("stack_index")) is not int or body["stack_index"] < 0
                or body.get("confirm_download") is not True
                or type(body.get("keep_files")) is not bool):
            raise ValueError("ASF stack submission requires an integrity checked plan, stack index, and explicit download confirmation")
        from .download_config import load_download_settings
        from .multiburst import prepare_multiburst_stack_request
        from .multiburst_runner import asf_runtime_status
        runtime = asf_runtime_status()
        if not runtime.get("available"):
            raise ValueError("The pinned private ASF runtime is unavailable; no download task was queued")
        project, cache = self._asf_storage(project_id)
        settings = load_download_settings().model_copy(update={
            "cache_dir": (cache / "asf-burst-cache").resolve(),
        })
        preview = prepare_multiburst_stack_request(body["plan"], body["stack_index"], self.root / "asf-stack-preview")
        if preview.catalogued_burst_bytes > settings.max_transfer_bytes:
            raise ValueError("Catalogue size estimate exceeds the configured ASF transfer limit")
        specification = {
            "schema_version": "insar-desktop-asf-stack-job/1", "kind": "asf_stack",
            "plan": body["plan"], "stack_index": body["stack_index"],
            "confirm_download": True, "keep_files": body["keep_files"],
            "settings": settings.model_dump(mode="json"),
        }
        preflight = {**preview.model_dump(), "status": "MULTIBURST_STACK_PREPARED_DOWNLOAD_CONFIRMED",
                     "configured_limits": settings.model_dump(mode="json"),
                     "network_started": False}
        if len(json.dumps(specification, ensure_ascii=False).encode("utf-8")) > 2 * 1024**2:
            raise ValueError("Prepared ASF stack request exceeds the local queue record limit")
        if not isinstance(label, str) or len(label) > 240 or "\0" in label:
            raise ValueError("Job label must contain at most 240 characters without NUL")
        if project_id is not None and (not isinstance(project_id, str) or not re.fullmatch(r"[0-9a-f]{32}", project_id)):
            raise ValueError("Project identifier is invalid")
        with self._mutex:
            self._require_running()
            job_id = uuid.uuid4().hex
            directory = self.root / job_id
            directory.mkdir(mode=0o700)
            atomic_json(directory / "request.json", specification)
            atomic_json(directory / "preflight.json", preflight)
            record = {"id": job_id, "label": label.strip() or "ASF багатодатний стек",
                "kind": "asf_stack", "state": "QUEUED", "created_utc": utc_now(),
                "started_utc": None, "finished_utc": None, "scientific_readiness": "NOT_VALIDATED",
                "attempt": 0, "attempts": [],
                "request_sha256": sha256_file(directory / "request.json"),
                "preflight_sha256": sha256_file(directory / "preflight.json")}
            if project_id is not None:
                record["project_id"] = project_id
            self._bind_asf_storage(record, project)
            atomic_json(directory / "job.json", record)
            self._wake.set()
            return record

    def submit_asf_burst(self, body, *, label="Один ASF burst", project_id=None):
        """Queue one explicitly confirmed, bounded ASF burst SAFE download."""
        expected = {"plan", "stack_index", "epoch_index", "burst_index", "confirm_download"}
        if (not isinstance(body, dict) or set(body) != expected or not isinstance(body.get("plan"), dict)
                or any(type(body.get(key)) is not int or body[key] < 0
                       for key in ("stack_index", "epoch_index", "burst_index"))
                or body.get("confirm_download") is not True):
            raise ValueError("One ASF burst download requires a prepared plan, exact indices, and explicit confirmation")
        from .download_config import load_download_settings
        from .ingestion import preflight_burst
        from .safe_validation import require_io_dependencies
        require_io_dependencies()
        project, cache = self._asf_storage(project_id)
        settings = load_download_settings().model_copy(update={
            "cache_dir": (cache / "asf-burst-cache").resolve(),
        })
        preview = preflight_burst(body["plan"], body["stack_index"], body["epoch_index"],
                                  body["burst_index"], cache / "asf-burst-preview", settings)
        specification = {
            "schema_version": "insar-desktop-asf-burst-job/1", "kind": "asf_burst",
            "plan": body["plan"], "stack_index": body["stack_index"],
            "epoch_index": body["epoch_index"], "burst_index": body["burst_index"],
            "confirm_download": True, "settings": settings.model_dump(mode="json"),
        }
        preflight = {**preview, "status": "ASF_BURST_DISK_PREFLIGHT_PASSED",
                     "download_confirmation": True, "network_started": False,
                     "scope": "ONE_BURST_ONLY_NOT_COMPLETE_EPOCH_OR_STACK"}
        if len(json.dumps(specification, ensure_ascii=False).encode("utf-8")) > 2 * 1024**2:
            raise ValueError("Prepared ASF burst request exceeds the local queue record limit")
        if not isinstance(label, str) or len(label) > 240 or "\0" in label:
            raise ValueError("Job label must contain at most 240 characters without NUL")
        if project_id is not None and (not isinstance(project_id, str) or not re.fullmatch(r"[0-9a-f]{32}", project_id)):
            raise ValueError("Project identifier is invalid")
        with self._mutex:
            self._require_running()
            job_id = uuid.uuid4().hex
            directory = self.root / job_id
            directory.mkdir(mode=0o700)
            atomic_json(directory / "request.json", specification)
            atomic_json(directory / "preflight.json", preflight)
            record = {"id": job_id, "label": label.strip() or "Один ASF burst",
                "kind": "asf_burst", "state": "QUEUED", "created_utc": utc_now(),
                "started_utc": None, "finished_utc": None, "scientific_readiness": "NOT_VALIDATED",
                "attempt": 0, "attempts": [],
                "request_sha256": sha256_file(directory / "request.json"),
                "preflight_sha256": sha256_file(directory / "preflight.json")}
            if project_id is not None:
                record["project_id"] = project_id
            self._bind_asf_storage(record, project)
            atomic_json(directory / "job.json", record)
            self._wake.set()
            return record

    def submit_asf_unpack(self, source_id, *, project_id):
        from .project_sar_inputs import archive_source, inspect_archive, RESERVE
        from .transfer import check_disk
        record = self.get(source_id)
        if record.get("kind") != "asf_safe" or record.get("state") != "COMPLETED":
            raise ValueError("Select a completed SAFE download")
        if not isinstance(project_id, str) or not re.fullmatch(r"[0-9a-f]{32}", project_id):
            raise ValueError("Invalid project identifier")
        archive, parent, digest = archive_source(self, record)
        size, _ = inspect_archive(archive, parent)
        project, cache = self._asf_storage(project_id)
        disk = check_disk(cache, size, RESERVE)
        spec = {"schema_version": "insar-desktop-asf-unpack/1", "kind": "asf_unpack",
                "source_job_id": source_id, "parent_slc_id": parent, "archive_sha256": digest,
                "source_output_directory": str(self.output_directory(source_id))}
        preview = {"status": "LOCAL_UNPACK_PREFLIGHT_PASSED", "unpacked_bytes": size,
                   "disk_checks": [disk], "network_started": False}
        with self._mutex:
            self._require_running()
            job_id = uuid.uuid4().hex
            directory = self.root / job_id
            directory.mkdir(mode=0o700)
            atomic_json(directory / "request.json", spec)
            atomic_json(directory / "preflight.json", preview)
            record = {"id": job_id, "label": "Підготовка SAFE · " + parent, "kind": "asf_unpack",
                "state": "QUEUED", "project_id": project_id, "created_utc": utc_now(),
                "started_utc": None, "finished_utc": None, "scientific_readiness": "NOT_VALIDATED",
                "attempt": 0, "attempts": [], "request_sha256": sha256_file(directory / "request.json"),
                "preflight_sha256": sha256_file(directory / "preflight.json")}
            self._bind_asf_storage(record, project)
            atomic_json(directory / "job.json", record)
            self._wake.set()
            return record

    def submit_asf_safe(self, parent, size=None, *, project_id=None):
        from .asf_cart import SafeArchiveSettings, safe_url, safe_archive_bound, safe_additional_bytes
        from .transfer import check_disk
        url = safe_url(parent)
        if project_id is not None and (not isinstance(project_id, str) or not re.fullmatch(r"[0-9a-f]{32}", project_id)):
            raise ValueError("Invalid project identifier")
        project, cache = self._asf_storage(project_id)
        settings = SafeArchiveSettings(cache_dir=(cache / "asf-safe-cache").resolve())
        if size is not None and (type(size) is not int or size <= 0 or size > settings.max_archive_bytes):
            raise ValueError("SAFE exceeds the configured archive limit")
        settings = settings.model_copy(update={"max_archive_bytes": safe_archive_bound(size)})
        disk = check_disk(cache, safe_additional_bytes(settings, parent, size, cache),
                          settings.reserve_free_bytes)
        spec = {"schema_version": "insar-desktop-asf-safe-job/1", "kind": "asf_safe",
                "parent_slc_id": parent, "source_url": url, "confirm_download": True,
                "settings": settings.model_dump(mode="json")}
        preview = {"status": "ASF_SAFE_DISK_PREFLIGHT_PASSED", "parent_slc_id": parent,
                   "disk_checks": [disk], "network_started": False, "download_confirmation": True}
        with self._mutex:
            self._require_running()
            job_id = uuid.uuid4().hex
            directory = self.root / job_id
            directory.mkdir(mode=0o700)
            atomic_json(directory / "request.json", spec)
            atomic_json(directory / "preflight.json", preview)
            record = {"id": job_id, "label": parent, "kind": "asf_safe", "state": "QUEUED",
                      "created_utc": utc_now(), "started_utc": None, "finished_utc": None,
                      "scientific_readiness": "NOT_VALIDATED", "attempt": 0, "attempts": [],
                      "request_sha256": sha256_file(directory / "request.json"),
                      "preflight_sha256": sha256_file(directory / "preflight.json")}
            if project_id is not None:
                record["project_id"] = project_id
            self._bind_asf_storage(record, project)
            atomic_json(directory / "job.json", record)
            self._wake.set()
            return record

    def submit_comparison(self, body, *, label="Порівняння продуктів", project_id=None):
        """Queue a product comparison; numerical work runs in desktop_worker."""
        if (not isinstance(body, dict) or set(body) != {"candidate", "reference", "policy", "plan"}
                or not isinstance(body.get("candidate"), dict)
                or not isinstance(body.get("reference"), dict)
                or not isinstance(body.get("policy"), dict)
                or not isinstance(body.get("plan"), dict)):
            raise ValueError("Supply candidate, reference, frozen policy, and observation plan objects")
        if project_id is not None and (not isinstance(project_id, str) or not re.fullmatch(r"[0-9a-f]{32}", project_id)):
            raise ValueError("Project identifier is invalid")
        selections, product_kinds = {}, {}
        candidate_record = None
        for role in ("candidate",):
            selection = body[role]
            if set(selection) != {"job_id", "product_index"}:
                raise ValueError(f"{role} must contain exactly job_id and product_index")
            job_id, index = selection["job_id"], selection["product_index"]
            if not isinstance(job_id, str) or not re.fullmatch(r"[0-9a-f]{32}", job_id):
                raise ValueError(f"{role}.job_id is invalid")
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < 16:
                raise ValueError(f"{role}.product_index is outside its bounded range")
            record = self.get(job_id)
            if (record.get("state") != "COMPLETED"
                    or record.get("kind") not in {"ps", "sbas", "safe_ps", "safe_sbas", "scene_ps", "scene_sbas"}):
                raise ValueError(f"{role} must select a completed supported native product job")
            candidate_record = record
            products = record.get("result", {}).get("products", [])
            parent_kind = record["kind"]
            expected_kind = {"ps": "ps", "safe_ps": "ps", "scene_ps": "ps",
                             "sbas": "sbas", "safe_sbas": "sbas", "scene_sbas": "sbas"}[parent_kind]
            if (not isinstance(products, list) or index >= len(products)
                    or not isinstance(products[index], dict) or products[index].get("kind") != expected_kind):
                raise ValueError(f"{role} must select a completed final {expected_kind.upper()} product")
            selections[role] = {"job_id": job_id, "product_index": index}
            product_kinds[role] = expected_kind
        from .comparison import _numeric_policy
        from .processing.native_pipeline import _canonical_sha256, verify_validation_protocol
        candidate_directory = self._directory(selections["candidate"]["job_id"])
        candidate_specification = read_json(candidate_directory / "request.json")
        try:
            protocol = verify_validation_protocol(candidate_specification)
        except ValueError as exc:
            raise ValueError(f"Candidate validation protocol is invalid: {exc}") from exc
        if protocol is None:
            raise ValueError("Candidate has no preregistered validation protocol; bind policy and plan before running it")
        expected_profile = "PS_PRODUCT_NUMERICAL/1" if product_kinds["candidate"] == "ps" else "SBAS_PRODUCT_NUMERICAL/1"
        if protocol["profile"] != expected_profile:
            raise ValueError("Candidate validation protocol profile does not match its final product")
        try:
            bound_at = datetime.fromisoformat(protocol["bound_at_utc"].replace("Z", "+00:00"))
            created_at = datetime.fromisoformat(candidate_record["created_utc"].replace("Z", "+00:00"))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Candidate protocol binding or submission timestamp is invalid") from exc
        if bound_at > created_at:
            raise ValueError("Candidate validation protocol was bound after candidate submission")
        try:
            requested_policy = _numeric_policy(body["policy"])
            bound_policy = _numeric_policy(protocol["policy"])
        except ValueError as exc:
            raise ValueError(f"Comparison policy is invalid: {exc}") from exc
        if (_canonical_sha256(requested_policy) != _canonical_sha256(bound_policy)
                or _canonical_sha256(body["plan"]) != _canonical_sha256(protocol["plan"])):
            raise ValueError("Comparison policy and observation plan must exactly match the candidate's immutable protocol")
        reference = body["reference"]
        if reference.get("source_kind") == "independent_ps_reference":
            required = {"source_kind", "reference_id", "product_directory", "data_sha256",
                        "receipt_sha256", "geometry_time_contract_sha256", "geometry_assets", "engine"}
            if set(reference) != required:
                raise ValueError("PS reference descriptor must contain the exact independent reference fields")
            if product_kinds["candidate"] != "ps":
                raise ValueError("Independent PS references can only be paired with a PS candidate")
            for field in ("reference_id", "product_directory"):
                value = reference[field]
                if (not isinstance(value, str) or not value.strip() or len(value) > 4096
                        or "\0" in value):
                    raise ValueError(f"PS reference {field} is invalid")
            for field in ("data_sha256", "receipt_sha256", "geometry_time_contract_sha256"):
                if not isinstance(reference[field], str) or not re.fullmatch(r"[0-9a-f]{64}", reference[field]):
                    raise ValueError(f"PS reference {field} must be an exact lowercase SHA-256")
            assets = reference["geometry_assets"]
            if not isinstance(assets, list) or not 1 <= len(assets) <= 64:
                raise ValueError("PS reference geometry_assets must contain 1..64 assets")
            for index, asset in enumerate(assets):
                if (not isinstance(asset, dict) or set(asset) != {"path", "sha256"}
                        or not isinstance(asset["path"], str) or not asset["path"].strip()
                        or len(asset["path"]) > 4096 or "\0" in asset["path"]
                        or not isinstance(asset["sha256"], str)
                        or not re.fullmatch(r"[0-9a-f]{64}", asset["sha256"])):
                    raise ValueError(f"PS reference geometry asset {index} is invalid")
            engine = reference["engine"]
            if (not isinstance(engine, dict) or set(engine) != {"name", "version", "sha256"}
                    or any(not isinstance(engine[field], str) or not engine[field].strip()
                           or len(engine[field]) > 256 for field in ("name", "version"))
                    or not isinstance(engine["sha256"], str)
                    or not re.fullmatch(r"[0-9a-f]{64}", engine["sha256"])):
                raise ValueError("PS reference engine identity is invalid")
            selections["reference"] = reference
            product_kinds["reference"] = "ps"
        elif reference.get("source_kind") == "external_sbas_reference":
            required = {"source_kind", "schema_version", "reference_id", "product_directory",
                "timeseries_file", "timeseries_sha256", "velocity_file", "velocity_sha256",
                "mask_file", "mask_sha256", "receipt_file", "receipt_sha256",
                "geometry_time_contract_file", "geometry_time_contract_sha256", "geometry_assets",
                "source_input_sha256", "configuration_sha256", "spatial_reference", "engine"}
            if set(reference) != required or reference.get("schema_version") != "insar-mintpy-sbas-reference/1":
                raise ValueError("External SBAS reference descriptor must use insar-mintpy-sbas-reference/1")
            if product_kinds["candidate"] != "sbas":
                raise ValueError("External SBAS references can only be paired with an SBAS candidate")
            selections["reference"] = reference
            product_kinds["reference"] = "sbas"
        else:
            if product_kinds["candidate"] == "ps":
                raise ValueError("A PS candidate requires an independent PS reference descriptor with a verified receipt")
            if set(reference) != {"job_id", "product_index"}:
                raise ValueError("SBAS reference must contain exactly job_id and product_index")
            job_id, index = reference["job_id"], reference["product_index"]
            if not isinstance(job_id, str) or not re.fullmatch(r"[0-9a-f]{32}", job_id):
                raise ValueError("reference.job_id is invalid")
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < 16:
                raise ValueError("reference.product_index is outside its bounded range")
            record = self.get(job_id)
            if (record.get("state") != "COMPLETED"
                    or record.get("kind") not in {"sbas", "safe_sbas", "scene_sbas"}):
                raise ValueError("SBAS reference must select a completed native SBAS product job")
            products = record.get("result", {}).get("products", [])
            if (not isinstance(products, list) or index >= len(products)
                    or not isinstance(products[index], dict) or products[index].get("kind") != "sbas"):
                raise ValueError("reference must select a completed final SBAS product")
            selections["reference"] = {"job_id": job_id, "product_index": index}
            product_kinds["reference"] = "sbas"
        if product_kinds["candidate"] != product_kinds["reference"]:
            raise ValueError("Candidate and reference must have the same native product kind")
        if ("job_id" in selections["reference"]
                and selections["candidate"] == selections["reference"]):
            raise ValueError("Candidate and reference must be distinct completed products")
        if not isinstance(label, str) or len(label) > 240 or "\0" in label:
            raise ValueError("Job label must contain at most 240 characters without NUL")
        specification = {"schema_version": "insar-desktop-comparison-job/1", "kind": "comparison",
            **selections, "policy": body["policy"], "plan": body["plan"]}
        with self._mutex:
            self._require_running()
            job_id = uuid.uuid4().hex
            directory = self.root / job_id
            directory.mkdir(mode=0o700)
            atomic_json(directory / "request.json", specification)
            preflight = {"schema_version": "insar-desktop-comparison-preflight/1", "ready": True,
                "profile": "PS_PRODUCT_NUMERICAL/1" if product_kinds["candidate"] == "ps"
                           else "SBAS_PRODUCT_NUMERICAL/1",
                "scientific_readiness": "NOT_VALIDATED"}
            atomic_json(directory / "preflight.json", preflight)
            record = {"id": job_id, "label": label.strip() or "Порівняння продуктів",
                "kind": "comparison", "state": "QUEUED", "created_utc": utc_now(),
                "started_utc": None, "finished_utc": None, "scientific_readiness": "NOT_VALIDATED",
                "attempt": 0, "attempts": [], "request_sha256": sha256_file(directory / "request.json"),
                "preflight_sha256": sha256_file(directory / "preflight.json")}
            if project_id is not None:
                record["project_id"] = project_id
            atomic_json(directory / "job.json", record)
            self._wake.set()
            return record

    def get(self, job_id):
        with self._mutex:
            from .desktop_progress import DesktopProgress, reconcile_workflow
            directory, record = self._directory(job_id), self._record(job_id)
            from .asf_storage import job_output
            record["output_directory"] = str(job_output(directory, record))
            record["resume_available"] = (not record.get("remove_requested")
                and record["state"] in {"FAILED", "CANCELLED", "INTERRUPTED"}
                and record.get("discard_state") not in {"PENDING", "DONE", "FAILED"}
                and (record.get("error") or {}).get("code") != "RESUME_RESTART_REQUIRED")
            if record.get("kind") in {"ps_dem", "asf_unpack"}:
                record["resume_available"] = False
            attempts = record.get("attempts", [])
            if attempts:
                record["worker_log_path"] = attempts[-1].get("worker_log")
            if record["state"] == "QUEUED":
                try:
                    spec = ({"kind": record["kind"]} if record.get("kind") in {"asf_burst", "asf_safe"}
                            else self.request(job_id))
                    record["progress"] = {"workflow": DesktopProgress(spec).pending()}
                except (OSError, ValueError):
                    # Older or damaged journals may have no verified request.
                    record.pop("progress", None)
            elif (directory / "progress.json").exists():
                try:
                    progress = read_json(directory / "progress.json")
                    # An older attempt must never appear as the current worker.
                    if (progress.get("job_id") == job_id
                            and progress.get("attempt") == record.get("attempt")):
                        record["progress"] = progress
                except (OSError, ValueError):
                    pass
            if record["state"] == "COMPLETED":
                completion = record.get("completion", {})
                receipt = Path(record["output_directory"]) / "job.json"
                missing_asf_receipt = record.get("kind") in {"asf_safe", "asf_burst"} and not receipt.exists()
                if (sha256_file(directory / "result.json") != completion.get("result_sha256")
                        or (not missing_asf_receipt and sha256_file(receipt) != completion.get("pipeline_receipt_sha256"))):
                    raise ValueError("Completed result inventory has changed")
                record["result"] = read_json(directory / "result.json")
                if record.get("kind") in {"asf_safe", "asf_burst"}:
                    from .asf_storage import asf_download_present
                    record["download_present"] = not missing_asf_receipt and asf_download_present(
                        Path(record["output_directory"]), record["kind"], record["result"])
            workflow = (record.get("progress") or {}).get("workflow")
            if not workflow:
                try:
                    spec = ({"kind": record["kind"]} if record.get("kind") in {"asf_burst", "asf_safe"}
                            else self.request(job_id))
                    tracker = DesktopProgress(spec)
                    record["progress"] = {"workflow": tracker.snapshot(record["state"], record.get("error"))}
                    workflow = record["progress"]["workflow"]
                except (OSError, ValueError):
                    # Preserve the queue state without inventing a plan.
                    record.pop("progress", None)
            if workflow:
                record["progress"]["workflow"] = reconcile_workflow(
                    workflow, record["state"], record.get("error"))
            return record

    def request(self, job_id):
        """Return the immutable normalized request for a local queued job."""
        with self._mutex:
            directory = self._directory(job_id)
            record = self._record(job_id)
            path = directory / "request.json"
            if sha256_file(path) != record.get("request_sha256"):
                raise ValueError("Immutable local job request changed")
            return read_json(path)

    def list(self):
        with self._mutex:
            records = []
            if self.root.exists():
                for directory in self.root.iterdir():
                    if re.fullmatch(r"[0-9a-f]{32}", directory.name):
                        try:
                            record = self._record(directory.name)
                            if (record.get("remove_requested") and record["state"] in TERMINAL
                                    and not worker_lease_busy(directory)):
                                continue
                            records.append(self.get(directory.name))
                        except (OSError, ValueError, KeyError, TypeError):
                            records.append({"id": directory.name, "label": "Invalid local job record", "kind": "unknown",
                                "state": "FAILED", "created_utc": "", "scientific_readiness": "NOT_VALIDATED",
                                "error": {"code": "RECORD_INVALID", "message": "Retained job record is unreadable or modified."}})
            return sorted(records, key=lambda record: record["created_utc"], reverse=True)

    def cancel(self, job_id):
        with self._mutex:
            directory, record = self._directory(job_id), self._record(job_id)
            if record["state"] in TERMINAL:
                return self.get(job_id)
            request_cancel(directory)
            if record["state"] == "QUEUED":
                record.update(state="CANCELLED", finished_utc=utc_now())
            else:
                record["state"] = "CANCELLING"
                slot = next((s for s in self._slots() if s._active_id == job_id), None)
                if slot is not None and slot._cancel_since is None:
                    slot._cancel_since = time.monotonic()
            atomic_json(directory / "job.json", record)
            self._wake.set()
            return self.get(job_id)

    def remove(self, job_id):
        """Stop if necessary and remove a run from the list, retaining its files."""
        with self._mutex:
            self._require_running()
            directory, record = self._directory(job_id), self._record(job_id)
            if record["state"] not in TERMINAL:
                self.cancel(job_id)
                record = self._record(job_id)
            record.pop("resume_after_pause", None)
            record.pop("pause_requested", None)
            record["remove_requested"] = True
            record.setdefault("remove_requested_utc", utc_now())
            atomic_json(directory / "job.json", record)
            self._wake.set()
            return {**record, "resume_available": False}

    def pause_asf(self, job_id):
        """Stop an ASF transfer at its durable checkpoint. Resume uses the same cache."""
        with self._mutex:
            directory, record = self._directory(job_id), self._record(job_id)
            if record.get("kind") not in {"asf_burst", "asf_safe"}:
                raise ValueError("Призупинення доступне для завантажень ASF.")
            if record["state"] not in {"QUEUED", "RUNNING"}:
                raise ValueError("Завдання вже зупинене або завершене.")
            self.cancel(job_id)
            record = self._record(job_id)
            record["pause_requested"] = True
            atomic_json(directory / "job.json", record)
            return self.get(job_id)

    def discard_asf(self, job_id):
        """Cancel an unfinished cart download and durably request partial cleanup."""
        with self._mutex:
            self._require_running()
            directory, record = self._directory(job_id), self._record(job_id)
            if record.get("kind") not in {"asf_burst", "asf_safe"}:
                raise ValueError("Видалення доступне лише для завантажень ASF.")
            if record["state"] == "COMPLETED" or record.get("discard_state") == "DONE":
                return self.get(job_id)
            if record["state"] not in TERMINAL:
                self.cancel(job_id)
                record = self._record(job_id)
            record.pop("resume_after_pause", None)
            record.pop("pause_requested", None)
            record.pop("discard_note", None)
            record["discard_state"] = "PENDING"
            atomic_json(directory / "job.json", record)
            self._discard_pending.add(job_id)
            self._wake.set()
            return self.get(job_id)

    def _finish_asf_discards(self):
        from .asf_discard import asset_identity, discard_partial
        from .asf_storage import cache_base, job_output
        from .transfer import DownloadError
        if not self._discard_pending:
            return
        protected = set()
        for other in self.root.iterdir():
            if not re.fullmatch(r"[0-9a-f]{32}", other.name) or other.is_symlink():
                continue
            try:
                candidate = self._record(other.name)
                if (candidate.get("kind") not in {"asf_burst", "asf_safe"}
                        or candidate.get("discard_state") in {"PENDING", "DONE"}
                        or not (candidate["state"] in {"QUEUED", "RUNNING", "CANCELLING"}
                                or candidate.get("pause_requested"))):
                    continue
                base = cache_base(self.root.parent, candidate.get("asf_project_directory"), create=False)
                cache, _ = asset_identity(candidate["kind"], self.request(other.name), base)
                protected.add(cache)
            except (OSError, ValueError, KeyError, TypeError):
                continue
        for job_id in tuple(self._discard_pending):
            directory = record = None
            try:
                directory, record = self._directory(job_id), self._record(job_id)
                if record.get("discard_state") != "PENDING":
                    self._discard_pending.discard(job_id)
                    continue
                if record["state"] not in TERMINAL or worker_lease_busy(directory):
                    continue
                if record["state"] != "COMPLETED":
                    base = cache_base(self.root.parent, record.get("asf_project_directory"), create=False)
                    cache, filename = asset_identity(record["kind"], self.request(job_id), base)
                    shared = cache in protected
                    discard_partial(cache, filename, directory, keep_cache=shared,
                                    output_directory=job_output(directory, record))
                    if shared:
                        record["discard_note"] = "Частковий кеш збережено для іншого завдання ASF."
                record["discard_state"] = "DONE"
            except DownloadError as exc:
                if "Another process is using" in str(exc):
                    continue
                record["discard_state"] = "FAILED"
                record["discard_note"] = str(exc)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                if record is None:
                    self._discard_pending.discard(job_id)
                    continue
                record["discard_state"] = "FAILED"
                record["discard_note"] = "Не вдалося безпечно видалити часткові файли: " + str(exc)
            try:
                atomic_json(directory / "job.json", record)
            except OSError:
                continue
            self._discard_pending.discard(job_id)

    def open_asf_output(self, job_id):
        from .asf_storage import job_output
        from .path_safety import is_junction
        with self._mutex:
            directory, record = self._directory(job_id), self._record(job_id)
            if record.get("kind") not in {"asf_burst", "asf_safe"}:
                raise ValueError("Папка доступна для завантажень ASF.")
            if directory.is_symlink() or is_junction(directory) or directory.resolve().parent != self.root.resolve():
                raise ValueError("Некоректна папка завдання.")
            output = job_output(directory, record)
            # During transfer the downloader writes a resumable cache entry.
            # Open it when available, then open the published output after completion.
            if record["state"] != "COMPLETED":
                spec = self.request(job_id)
                if record["kind"] == "asf_safe":
                    from .asf_cart import safe_url
                    parent = spec["parent_slc_id"]
                    url, filename = safe_url(parent), parent + ".zip"
                    cache = Path(spec.get("settings", {}).get("cache_dir", self.root.parent / "asf-safe-cache"))
                else:
                    from .ingestion import select_burst
                    scene, url = select_burst(spec["plan"], spec["stack_index"], spec["epoch_index"], spec["burst_index"])
                    filename = scene.granule_id + ".zip"
                    cache = Path(spec.get("settings", {}).get("cache_dir", self.root.parent / "asf-burst-cache"))
                key = hashlib.sha256((url + "\0" + filename).encode()).hexdigest()
                entry = cache / key
                if cache.is_symlink() or is_junction(cache) or entry.is_symlink() or is_junction(entry):
                    raise ValueError("Посилання на папки не підтримуються.")
                if entry.is_dir() and entry.resolve().parent == cache.resolve():
                    _open_local_folder(entry)
                    return {"path": str(entry), "location": "cache"}
            if directory.is_symlink() or is_junction(directory) or output.is_symlink() or is_junction(output):
                raise ValueError("Посилання на папки не підтримуються.")
            if directory.resolve().parent != self.root.resolve():
                raise ValueError("Некоректна папка завдання.")
            output.mkdir(parents=True, exist_ok=True)
            if not record.get("asf_project_directory") and output.resolve().parent != directory.resolve():
                raise ValueError("Некоректна папка результатів.")
            _open_local_folder(output)
            return {"path": str(output), "location": "output"}

    def resume(self, job_id):
        """Queue a retained terminal job for a verified native resume attempt."""
        with self._mutex:
            self._require_running()
            directory, record = self._directory(job_id), self._record(job_id)
            if record.get("remove_requested"):
                raise ValueError("Видалений запуск не можна продовжити.")
            if record.get("discard_state") in {"PENDING", "DONE", "FAILED"}:
                raise ValueError("Видалене завантаження не можна продовжити.")
            if record["state"] == "CANCELLING" and record.get("pause_requested"):
                record["resume_after_pause"] = True
                atomic_json(directory / "job.json", record)
                return self.get(job_id)
            if record["state"] not in {"FAILED", "CANCELLED", "INTERRUPTED"}:
                raise ValueError("Only failed, cancelled, or interrupted jobs can resume")
            if record.get("kind") == "ps_dem":
                raise ValueError("DEM не має контрольної точки. Створіть нову задачу.")
            if (record.get("error") or {}).get("code") == "RESUME_RESTART_REQUIRED":
                raise ValueError("This processing stage has no safe checkpoint; submit a new job to restart it")
            if worker_lease_busy(directory):
                raise ValueError("A previous worker still owns this job")
            request_path = directory / "request.json"
            if sha256_file(request_path) != record.get("request_sha256"):
                raise ValueError("Immutable local job request changed")
            cancel_path = directory / "cancel.request"
            if cancel_path.is_symlink() or (cancel_path.exists() and not cancel_path.is_file()):
                raise ValueError("Cancellation marker is not a regular file")
            cancel_path.unlink(missing_ok=True)
            owner_lost = directory / "owner_lost.json"
            if owner_lost.is_symlink() or (owner_lost.exists() and not owner_lost.is_file()):
                raise ValueError("Previous worker marker is not a regular file")
            owner_lost.unlink(missing_ok=True)
            record.pop("pause_requested", None)
            record.pop("resume_after_pause", None)
            record.update(state="QUEUED", finished_utc=None, resume_requested=True,
                          resumed_from_attempt=record.get("attempt", 0), error=None)
            atomic_json(directory / "job.json", record)
            self._wake.set()
            return self.get(job_id)

    def _launch(self, record):
        directory = self._directory(record["id"])
        try:
            if sha256_file(directory / "request.json") != record.get("request_sha256"):
                raise ValueError("Queued request has changed")
            if worker_lease_busy(directory):
                raise ValueError("A previous worker still owns this job")
            number = int(record.get("attempt", 0)) + 1
            log_relative = f"attempts/{number:04d}/worker.log"
            log_path = directory / log_relative
            log_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            # A previous attempt's readiness/error files must not be mistaken
            # for the new worker's handshake or failure.
            from .path_safety import is_junction
            for name in ("worker.json", "error.json"):
                previous = directory / name
                if previous.is_symlink() or is_junction(previous):
                    raise ValueError("Previous worker marker is linked")
                if previous.exists():
                    archived = log_path.parent / ("previous-" + name)
                    if not previous.is_file() or archived.exists() or archived.is_symlink():
                        raise ValueError("Previous worker marker cannot be archived")
                    previous.replace(archived)
            resume = bool(record.pop("resume_requested", False))
            record.update(state="RUNNING", started_utc=utc_now(), finished_utc=None,
                          launch_token=uuid.uuid4().hex, attempt=number)
            record.setdefault("attempts", []).append({"number": number, "state": "RUNNING",
                "resume": resume, "started_utc": record["started_utc"], "worker_log": log_relative})
            atomic_json(directory / "job.json", record)
            self._log_stream = log_path.open("xb")
            environment = _worker_environment(record, self.credential_provider, login_provider=self.login_provider)
            command = [_worker_python(sys.executable), "-B", "-u", "-X", "utf8", "-m", "insar_monitor.desktop_worker",
                "--job-directory", str(directory), "--launch-token", record["launch_token"],
                "--orphan-grace-seconds", str(self.cancellation_grace_seconds)]
            if resume:
                command.append("--resume")
            self._process = subprocess.Popen(command, stdin=subprocess.PIPE,
                stdout=self._log_stream, stderr=subprocess.STDOUT, cwd=directory, env=environment,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            self._active_id = record["id"]
            self._handshake_sent = False
            self._cancel_since = self._terminate_since = None
        except (OSError, ValueError) as exc:
            self._release_active()
            record.update(state="FAILED", finished_utc=utc_now(), error={"code": "WORKER_START_FAILED", "message": str(exc)})
            attempts = record.get("attempts", [])
            if attempts and attempts[-1].get("state") == "RUNNING":
                attempts[-1].update(state="FAILED", finished_utc=record["finished_utc"], error=record["error"])
            atomic_json(directory / "job.json", record)

    def _release_active(self):
        if self._process is not None and self._process.stdin is not None:
            try:
                self._process.stdin.close()
            except OSError:
                pass
        if self._log_stream is not None:
            self._log_stream.close()
        self._process = self._active_id = self._log_stream = self._cancel_since = self._terminate_since = None
        self._handshake_sent = False

    def _poll(self):
        for job_id in tuple(self._orphans):
            directory = self._directory(job_id)
            if not worker_lease_busy(directory):
                record = self._record(job_id)
                record.update(state="INTERRUPTED", finished_utc=utc_now())
                attempts = record.get("attempts", [])
                if attempts and attempts[-1].get("state") in {"RUNNING", "CANCELLING"}:
                    attempts[-1].update(state="INTERRUPTED", finished_utc=record["finished_utc"],
                                        error=record.get("error"))
                atomic_json(directory / "job.json", record)
                self._orphans.remove(job_id)
        for slot in self._slots():
            try:
                slot._poll_active()
            except (OSError, ValueError, KeyError, TypeError) as exc:
                slot._fail_active(exc)
        self._finish_asf_discards()
        if not self._stop.is_set() and not self._orphans:
            self._schedule()

    def _queued_records(self):
        # Scheduling needs only the small journal, not completion inventories.
        now = time.monotonic()
        if now - self._queue_scan_at < 1:
            return self._queued_cache
        records = []
        for directory in self.root.iterdir():
            if re.fullmatch(r"[0-9a-f]{32}", directory.name) and directory.is_dir():
                try:
                    record = self._record(directory.name)
                    if record["state"] == "QUEUED":
                        records.append(record)
                except (OSError, ValueError, KeyError, TypeError):
                    continue
        self._queued_cache = sorted(records, key=lambda r: (r["created_utc"], r["id"]))
        self._queue_scan_at = now
        return self._queued_cache

    def _schedule(self):
        slots = self._slots()
        active = [slot for slot in slots if slot._process is not None]
        transfer_kinds = {"asf_burst", "asf_safe"}
        if len(active) == len(slots) or any(
                slot._record(slot._active_id).get("kind") not in transfer_kinds for slot in active):
            return
        for cached in self._queued_records():
            try:
                record = self._record(cached["id"])
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if record["state"] != "QUEUED":
                continue
            if record.get("kind") == "iw_ties" or record.get("iw_scene"):
                # Filesystem timestamp precision can tie the queue sort keys on Windows.
                # Never start a phase pass while a dependent worker is still queued.
                try:
                    dependencies = {iw: self._record(j) for iw, j in
                                    self.request(record["id"])["jobs"].items()}
                    if any(job["state"] not in TERMINAL for job in dependencies.values()):
                        continue
                    failed = {iw: job["state"] for iw, job in dependencies.items()
                              if job["state"] != "COMPLETED"}
                    if failed:
                        # A joint worker cannot validate a failed input. Do not
                        # launch it or obscure the original IW failure.
                        record.update(state="FAILED", finished_utc=utc_now(), error={
                            "code": "DEPENDENCY_FAILED",
                            "message": "Спільний етап не запущено: не завершено " +
                                       ", ".join(f"{iw} ({state})" for iw, state in sorted(failed.items())),
                            "dependencies": failed})
                        atomic_json(self._directory(record["id"]) / "job.json", record)
                        continue
                except (OSError, ValueError, KeyError, TypeError):
                    # _launch and the worker reject corrupt requests/dependencies
                    # as individual failures without stopping unrelated workers.
                    pass
            if active:
                if (record.get("kind") not in transfer_kinds or any(
                        slot._record(slot._active_id).get("kind") not in transfer_kinds for slot in active)):
                    break
            slot = next((s for s in slots if s._process is None), None)
            if slot is None:
                break
            slot.credential_provider, slot.login_provider = self.credential_provider, self.login_provider
            slot._launch(record)
            if slot._process is not None:
                active.append(slot)
            if record.get("kind") not in transfer_kinds or len(active) == len(slots):
                break

    def _fail_active(self, exc):
        # A bad worker must not interrupt unrelated transfers.
        if self._process is None or self._active_id is None:
            raise exc
        process = self._process
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        directory = self._directory(self._active_id)
        record = self._record(self._active_id)
        error = {"code": "WORKER_SUPERVISION_FAILED", "message": str(exc)}
        record.update(state="FAILED", finished_utc=utc_now(), error=error)
        if record.get("attempts"):
            record["attempts"][-1].update(state="FAILED", finished_utc=record["finished_utc"], error=error)
        atomic_json(directory / "job.json", record)
        self._release_active()

    def _poll_active(self):
        if self._process is not None:
            process, directory = self._process, self._directory(self._active_id)
            if process.poll() is None and not self._handshake_sent and (directory / "worker.json").exists():
                ready, record = read_json(directory / "worker.json"), self._record(self._active_id)
                if ready.get("launch_token") != record.get("launch_token"):
                    raise ValueError("Worker handshake launch token is invalid")
                if not _worker_matches_launched_process(ready, process.pid):
                    raise ValueError("Worker handshake process is not the launched process or its Windows launcher child")
                if not worker_lease_busy(directory):
                    raise ValueError("Worker handshake did not retain its exclusive lease")
                try:
                    process.stdin.write((record["launch_token"] + "\n").encode("ascii"))
                    process.stdin.flush()
                    self._handshake_sent = True
                except (OSError, BrokenPipeError):
                    pass
            if self._cancel_since is not None and process.poll() is None:
                now = time.monotonic()
                if self._terminate_since is None and now - self._cancel_since >= self.cancellation_grace_seconds:
                    process.terminate()
                    self._terminate_since = now
                elif self._terminate_since is not None and now - self._terminate_since >= 1:
                    process.kill()
            code = process.poll()
            if code is None:
                return
            record = self._record(self._active_id)
            try:
                if record.get("iw_scene"):
                    # Bind a checkpoint to the attempt which actually produced it.
                    # Never re-pin files after edits during a later resume.
                    pins = record.setdefault("iw_checkpoints", {})
                    for name in ("joint-scene.json", "joint-solver.json"):
                        path = directory / "output" / name
                        if name not in pins and path.is_file():
                            digest = sha256_file(path)
                            if (read_json(path, limit=16*1024**2).get("attempt") == record["attempt"]
                                    and sha256_file(path) == digest):
                                pins[name] = digest
                # An accepted cancel wins even if work finishes before this poll.
                if (directory / "cancel.request").exists():
                    record["state"] = "CANCELLED"
                elif code == 0:
                    result = read_json(directory / "result.json")
                    record["completion"] = _completion_inventory(directory, record, result)
                    record["state"] = "COMPLETED"
                else:
                    record["state"] = "FAILED"
                if record["state"] != "COMPLETED":
                    record["error"] = (read_json(directory / "error.json") if (directory / "error.json").exists()
                        else {"code": "CANCELLED" if record["state"] == "CANCELLED" else "WORKER_EXIT",
                              "message": f"Worker exited with status {code}; see worker.log"})
            except (OSError, ValueError, KeyError, TypeError) as exc:
                record.update(state="FAILED", error={"code": "RESULT_INVALID", "message": str(exc)})
            record.update(finished_utc=utc_now(), exit_code=code)
            attempts = record.get("attempts", [])
            if attempts:
                attempts[-1].update(state=record["state"], finished_utc=record["finished_utc"],
                    exit_code=code, error=record.get("error"))
            atomic_json(directory / "job.json", record)
            job_id = self._active_id
            self._release_active()
            if record.get("iw_scene") and record["state"] == "FAILED" and not self._owner._stop.is_set():
                try:
                    from .desktop_joint import phase_fallback
                    phase_fallback(self._owner, record)
                except (OSError, ValueError, TypeError, KeyError, QueueUnavailableError) as exc:
                    record["fallback_error"] = str(exc)
                    atomic_json(directory / "job.json", record)
            if record["state"] == "CANCELLED" and record.get("resume_after_pause") and not self._owner._stop.is_set():
                try:
                    self._owner.resume(job_id)
                except (OSError, ValueError, QueueUnavailableError) as exc:
                    record.pop("resume_after_pause", None)
                    record["error"] = {"code": "RESUME_FAILED", "message": str(exc)}
                    atomic_json(directory / "job.json", record)

    def _loop(self):
        try:
            while not self._stop.is_set() or any(s._process is not None for s in self._slots()):
                with self._mutex:
                    self._poll()
                if self._wake.wait(self.poll_seconds):
                    self._queue_scan_at = 0.0
                self._wake.clear()
        except BaseException as exc:
            with self._mutex:
                self._fatal = {"code": "QUEUE_LOOP_FAILED", "message": str(exc)}
                self._stop.set()
                try:
                    for slot in self._slots():
                        if slot._process is not None:
                            if slot._process.poll() is None:
                                slot._process.kill()
                            slot._process.wait(timeout=5)
                            try:
                                record = self._record(slot._active_id)
                                record.update(state="FAILED", finished_utc=utc_now(), error=self._fatal)
                                atomic_json(self._directory(slot._active_id) / "job.json", record)
                            except (OSError, ValueError, KeyError):
                                pass
                    atomic_json(self.root / "queue_status.json", {"state": "FAILED", "error": self._fatal, "updated_utc": utc_now()})
                finally:
                    for slot in self._slots():
                        slot._release_active()

    def close(self):
        with self._lifecycle:
            with self._mutex:
                if self._thread is None:
                    return
                self._stop.set()
                for slot in self._slots():
                    if slot._active_id is not None:
                        try:
                            self.cancel(slot._active_id)
                        except (OSError, ValueError, KeyError, TypeError):
                            slot._cancel_since = time.monotonic()
                self._wake.set()
                thread = self._thread
            thread.join(timeout=self.cancellation_grace_seconds + 3)
            with self._mutex:
                for slot in self._slots():
                    if slot._process is not None and slot._process.poll() is None:
                        slot._process.kill()
            thread.join(timeout=5)
            if thread.is_alive():
                raise QueueUnavailableError("Queue shutdown has not completed; ownership is retained")
            with self._mutex:
                for slot in self._slots():
                    if slot._process is not None:
                        slot._process.wait(timeout=5)
                        slot._release_active()
                self._thread = None
                try:
                    if not self._fatal:
                        atomic_json(self.root / "queue_status.json", {"state": "STOPPED", "updated_utc": utc_now()})
                finally:
                    if self._lease is not None:
                        self._lease.close()
                        self._lease = None

    def __enter__(self):
        return self.start()

    def __exit__(self, *args):
        self.close()
