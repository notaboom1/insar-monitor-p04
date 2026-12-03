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


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path, value):
    """Replace only an owned record, with closed handles before Windows rename."""
    path = Path(path)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=True, allow_nan=False, sort_keys=True)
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


def sha256_file(path):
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
    if (result.get("schema_version") != "insar-native-job-result/1" or result.get("state") != "COMPLETED"
            or result.get("kind") != record["kind"] or result.get("scientific_readiness") != "NOT_VALIDATED"
            or result.get("scientific_acceptance") is not False
            or not isinstance(result.get("products"), list) or not result["products"]):
        raise ValueError("Worker result has an invalid completion contract")
    if sha256_file(directory / "request.json") != record["request_sha256"]:
        raise ValueError("Submitted request changed during processing")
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
                elif (item["kind"] == "sbas" and request.get("kind") == "sbas"
                      and isinstance(asset, dict) and isinstance(asset.get("name"), str)
                      and Path(asset["name"]).name == asset["name"]):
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
    return {"result_sha256": sha256_file(directory / "result.json"),
            "pipeline_receipt_sha256": sha256_file(directory / "output" / "job.json"), "products": products}


class LocalJobQueue:
    def __init__(self, directory, *, poll_seconds=0.2, cancellation_grace_seconds=10):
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
                self._fatal = None
                for directory in self.root.iterdir():
                    if directory.is_symlink() or not directory.is_dir() or not re.fullmatch(r"[0-9a-f]{32}", directory.name):
                        continue
                    try:
                        item = self._record(directory.name)
                    except (OSError, ValueError, KeyError, TypeError):
                        continue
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
        if not isinstance(job_id, str) or not re.fullmatch(r"[0-9a-f]{32}", job_id):
            raise KeyError("Unknown job")
        directory = self.root / job_id
        if directory.is_symlink() or not directory.is_dir():
            raise KeyError("Unknown job")
        return directory

    def health(self):
        with self._mutex:
            return {"state": "FAILED" if self._fatal else "STOPPED" if self._stop.is_set() or self._thread is None else "RUNNING",
                    "error": self._fatal, "active_job": self._active_id, "draining_previous_workers": sorted(self._orphans)}

    def _require_running(self):
        if self._thread is None or not self._thread.is_alive() or self._stop.is_set() or self._fatal:
            raise QueueUnavailableError("The local queue is stopped or failed; restart the desktop application")

    def submit(self, specification, *, label=""):
        from .processing.native_pipeline import _input_paths, preflight_native_job
        preflight = preflight_native_job(specification)
        if not preflight["ready"]:
            reasons = "; ".join(f"{item['code']}: {item['message']}" for item in preflight["blocking_issues"])
            raise ValueError("JOB_PREFLIGHT_BLOCKED: " + reasons)
        specification = preflight["normalized_specification"]
        for source in _input_paths(specification):
            if source.is_dir() and self.root.resolve().is_relative_to(source.resolve()):
                raise ValueError("Queue journals must remain outside immutable input directories")
        if not isinstance(label, str) or len(label) > 240 or "\0" in label:
            raise ValueError("Job label must contain at most 240 characters without NUL")
        with self._mutex:
            self._require_running()  # close() may have run concurrently with validation
            job_id = uuid.uuid4().hex
            directory = self.root / job_id
            directory.mkdir(mode=0o700)
            atomic_json(directory / "request.json", specification)
            atomic_json(directory / "preflight.json", preflight)
            record = {"id": job_id, "label": label.strip() or specification["kind"].upper(),
                "kind": specification["kind"], "state": "QUEUED", "created_utc": utc_now(),
                "started_utc": None, "finished_utc": None, "scientific_readiness": "NOT_VALIDATED",
                "attempt": 0, "attempts": [],
                "request_sha256": sha256_file(directory / "request.json"),
                "preflight_sha256": sha256_file(directory / "preflight.json")}
            atomic_json(directory / "job.json", record)
            self._wake.set()
            return record

    def get(self, job_id):
        with self._mutex:
            directory, record = self._directory(job_id), self._record(job_id)
            record["output_directory"] = str(directory / "output")
            record["resume_available"] = (record["state"] in {"FAILED", "CANCELLED", "INTERRUPTED"}
                and (record.get("error") or {}).get("code") != "RESUME_RESTART_REQUIRED")
            attempts = record.get("attempts", [])
            if attempts:
                record["worker_log_path"] = attempts[-1].get("worker_log")
            if (directory / "progress.json").exists():
                try:
                    record["progress"] = read_json(directory / "progress.json")
                except (OSError, ValueError):
                    pass
            if record["state"] == "COMPLETED":
                completion = record.get("completion", {})
                if (sha256_file(directory / "result.json") != completion.get("result_sha256")
                        or sha256_file(directory / "output" / "job.json") != completion.get("pipeline_receipt_sha256")):
                    raise ValueError("Completed result inventory has changed")
                record["result"] = read_json(directory / "result.json")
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
                if job_id == self._active_id and self._cancel_since is None:
                    self._cancel_since = time.monotonic()
            atomic_json(directory / "job.json", record)
            self._wake.set()
            return self.get(job_id)

    def resume(self, job_id):
        """Queue a retained terminal job for a verified native resume attempt."""
        with self._mutex:
            self._require_running()
            directory, record = self._directory(job_id), self._record(job_id)
            if record["state"] not in {"FAILED", "CANCELLED", "INTERRUPTED"}:
                raise ValueError("Only failed, cancelled, or interrupted jobs can resume")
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
            resume = bool(record.pop("resume_requested", False))
            record.update(state="RUNNING", started_utc=utc_now(), finished_utc=None,
                          launch_token=uuid.uuid4().hex, attempt=number)
            record.setdefault("attempts", []).append({"number": number, "state": "RUNNING",
                "resume": resume, "started_utc": record["started_utc"], "worker_log": log_relative})
            atomic_json(directory / "job.json", record)
            self._log_stream = log_path.open("xb")
            environment = dict(os.environ)
            environment.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1",
                               PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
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
            self._release_active()
        if not self._stop.is_set() and not self._orphans:
            queued = [record for record in self.list() if record["state"] == "QUEUED"]
            if queued:
                self._launch(queued[-1])

    def _loop(self):
        try:
            while not self._stop.is_set() or self._process is not None:
                with self._mutex:
                    self._poll()
                self._wake.wait(self.poll_seconds)
                self._wake.clear()
        except BaseException as exc:
            with self._mutex:
                self._fatal = {"code": "QUEUE_LOOP_FAILED", "message": str(exc)}
                self._stop.set()
                try:
                    if self._process is not None:
                        if self._process.poll() is None:
                            self._process.kill()
                        self._process.wait(timeout=5)
                        try:
                            record = self._record(self._active_id)
                            record.update(state="FAILED", finished_utc=utc_now(), error=self._fatal)
                            atomic_json(self._directory(self._active_id) / "job.json", record)
                        except (OSError, ValueError, KeyError):
                            pass
                    atomic_json(self.root / "queue_status.json", {"state": "FAILED", "error": self._fatal, "updated_utc": utc_now()})
                finally:
                    self._release_active()

    def close(self):
        with self._lifecycle:
            with self._mutex:
                if self._thread is None:
                    return
                self._stop.set()
                if self._active_id is not None:
                    try:
                        self.cancel(self._active_id)
                    except (OSError, ValueError, KeyError, TypeError):
                        # Even a damaged journal must not strand a live child.
                        self._cancel_since = time.monotonic()
                self._wake.set()
                thread = self._thread
            thread.join(timeout=self.cancellation_grace_seconds + 3)
            with self._mutex:
                if self._process is not None and self._process.poll() is None:
                    self._process.kill()
            thread.join(timeout=5)
            if thread.is_alive():
                raise QueueUnavailableError("Queue shutdown has not completed; ownership is retained")
            with self._mutex:
                if self._process is not None:
                    self._process.wait(timeout=5)
                    self._release_active()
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
