"""Durable local PS runs backed by the bundled psinsar worker CLI."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
import codecs
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import threading
import uuid

from psinsar import PipelineConfig, TileConfig

from ..desktop_jobs import FileLease, QueueBusyError
from .errors import PSRunError
from .supervisor import run_supervised


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _worker_command() -> tuple[list[str], bool]:
    """Return the bundled worker command and whether it needs source imports."""
    override = os.environ.get("INSAR_PSINSAR_WORKER")
    if override:
        path = Path(override).expanduser().resolve(strict=True)
        return [str(path)], False
    if getattr(sys, "frozen", False):
        path = Path(sys.executable).resolve().parent / "engines" / "psinsar" / "psinsar-worker.exe"
        if not path.is_file():
            raise PSRunError("PS_WORKER_MISSING", "The installed PS-InSAR worker is missing")
        return [str(path)], False
    return [sys.executable, "-m", "psinsar.cli"], True


class PSRunManager:
    """Single-worker local queue with SQLite state and engine checkpoints.

    SQLite is the source of run status; the engine's own run journal is the
    source of numerical checkpoint state. This is not the deferred PG/Celery
    multi-user scheduler.
    """

    def __init__(self, data_directory: Path, *, max_workers: int = 1):
        self.root = Path(data_directory).expanduser().resolve() / "ps_runs"
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = self.root / "runs.sqlite3"
        self._lock = threading.RLock()
        self._lease = FileLease(self.root / "manager.lock")
        self._executor = None
        self._active: dict[str, threading.Event] = {}
        self._closed = False
        try:
            self._lease.acquire()
        except QueueBusyError as exc:
            raise PSRunError("PS_MANAGER_OWNED", "Another process already owns this PS run directory") from exc
        try:
            self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="psinsar-run")
            self._initialize()
            self._recover_interrupted()
        except BaseException:
            if self._executor is not None:
                self._executor.shutdown(wait=True, cancel_futures=True)
                self._executor = None
            self._lease.close()
            raise

    def _connect(self):
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def _initialize(self):
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
              CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                status TEXT NOT NULL, request_json TEXT NOT NULL, progress_json TEXT,
                result_json TEXT, error_json TEXT, worker_log_path TEXT, log_sha256 TEXT
              );
              CREATE TABLE IF NOT EXISTS events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL REFERENCES runs(run_id), created_at TEXT NOT NULL,
                event_json TEXT NOT NULL
              );
              CREATE TABLE IF NOT EXISTS attempts (
                attempt_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id),
                attempt_number INTEGER NOT NULL, status TEXT NOT NULL,
                started_at TEXT NOT NULL, finished_at TEXT, worker_log_path TEXT NOT NULL,
                log_sha256 TEXT, log_bytes_total INTEGER, log_truncated INTEGER,
                UNIQUE(run_id,attempt_number)
              );
              CREATE INDEX IF NOT EXISTS events_run_id_event_id ON events(run_id,event_id);
              CREATE INDEX IF NOT EXISTS attempts_run_id_attempt_number ON attempts(run_id,attempt_number);
            """)
            legacy = db.execute("""SELECT r.* FROM runs r WHERE r.worker_log_path IS NOT NULL
                AND NOT EXISTS (SELECT 1 FROM attempts a WHERE a.run_id=r.run_id)""").fetchall()
            for row in legacy:
                log_path = Path(row["worker_log_path"])
                log_bytes = log_path.stat().st_size if log_path.is_file() and not log_path.is_symlink() else None
                result = json.loads(row["result_json"]) if row["result_json"] else {}
                process = result.get("process", {}) if isinstance(result, dict) else {}
                finished = row["updated_at"] if row["status"] in {"COMPLETED", "FAILED", "CANCELLED", "INTERRUPTED"} else None
                db.execute("""INSERT INTO attempts(attempt_id,run_id,attempt_number,status,started_at,finished_at,
                    worker_log_path,log_sha256,log_bytes_total,log_truncated) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (f"legacy-{row['run_id']}", row["run_id"], 0, row["status"], row["created_at"], finished,
                     row["worker_log_path"], row["log_sha256"], log_bytes,
                     None if process.get("log_truncated") is None else int(process["log_truncated"])))

    def _recover_interrupted(self):
        queued = []
        with self._connect() as db:
            stale = db.execute("SELECT run_id FROM runs WHERE status IN ('RUNNING','CANCEL_REQUESTED')").fetchall()
            for row in stale:
                run_id = row["run_id"]
                attempt = db.execute("SELECT attempt_id,worker_log_path FROM attempts WHERE run_id=? AND status='RUNNING' ORDER BY attempt_number DESC LIMIT 1", (run_id,)).fetchone()
                if attempt is not None:
                    log_path = Path(attempt["worker_log_path"])
                    run_root = (self.root / run_id).resolve()
                    safe_log = (not log_path.is_symlink() and log_path.is_file()
                                and log_path.resolve().is_relative_to(run_root))
                    log_digest = hashlib.sha256(log_path.read_bytes()).hexdigest() if safe_log else None
                    log_bytes = log_path.stat().st_size if safe_log else None
                    db.execute("UPDATE attempts SET status='INTERRUPTED',finished_at=?,log_sha256=?,log_bytes_total=? WHERE attempt_id=?",
                               (_utc_now(), log_digest, log_bytes, attempt["attempt_id"]))
                db.execute("UPDATE runs SET status='INTERRUPTED',updated_at=? WHERE run_id=?",
                           (_utc_now(), run_id))
                self._insert_event(db, run_id, {"event": "state", "status": "INTERRUPTED",
                    "message": "Application stopped before the worker reported a terminal result."})
            queued = [row[0] for row in db.execute("SELECT run_id FROM runs WHERE status='QUEUED' ORDER BY created_at")]
        for run_id in queued:
            self._schedule(run_id)

    @staticmethod
    def _insert_event(db, run_id: str, event: dict):
        db.execute("INSERT INTO events(run_id,created_at,event_json) VALUES(?,?,?)",
                   (run_id, _utc_now(), json.dumps(event, ensure_ascii=False, allow_nan=False)))

    def _event(self, run_id: str, event: dict):
        with self._lock, self._connect() as db:
            row = db.execute("SELECT 1 FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                return
            if event.get("event") == "progress":
                db.execute("UPDATE runs SET progress_json=?,updated_at=? WHERE run_id=?",
                    (json.dumps(event, ensure_ascii=False, allow_nan=False), _utc_now(), run_id))
            self._insert_event(db, run_id, event)

    @staticmethod
    def _input_path(value) -> Path:
        try:
            path = Path(value).expanduser().resolve(strict=True)
        except (OSError, TypeError, ValueError) as exc:
            raise PSRunError("PS_INPUT_NOT_FOUND", "Prepared PS stack path is inaccessible") from exc
        if path.is_dir():
            manifest = path / "stack.json"
            if not manifest.is_file():
                raise PSRunError("PS_INPUT_FORMAT", "Stack directory must contain the engine-generated stack.json")
            try:
                attrs = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise PSRunError("PS_INPUT_FORMAT", "Stack manifest is not valid UTF-8 JSON") from exc
            if not isinstance(attrs, dict) or attrs.get("schema") != "psinsar.stack/1":
                raise PSRunError("PS_INPUT_FORMAT", "Only a verified psinsar.stack/1 input is accepted")
        elif path.suffix.lower() not in {".h5", ".hdf5", ".npz"}:
            raise PSRunError("PS_INPUT_FORMAT", "Select a canonical PS stack directory, HDF5, or NPZ file")
        return path

    @staticmethod
    def _json(value) -> str:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)

    def submit(self, *, stack_path, config=None, tiled=True, tile_config=None,
               max_memory_mb=4096, timeout_seconds=86400) -> dict:
        if not isinstance(tiled, bool):
            raise PSRunError("PS_REQUEST_INVALID", "tiled must be boolean")
        if isinstance(max_memory_mb, bool) or not isinstance(max_memory_mb, int) or not 128 <= max_memory_mb <= 32768:
            raise PSRunError("PS_RESOURCE_LIMIT", "max_memory_mb must be an integer from 128 to 32768")
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int) or not 1 <= timeout_seconds <= 604800:
            raise PSRunError("PS_RESOURCE_LIMIT", "timeout_seconds must be an integer from 1 to 604800")
        stack = self._input_path(stack_path)
        try:
            pipeline_config = PipelineConfig.from_dict(config or {})
            tiles = TileConfig.from_dict(tile_config or {}) if tiled else None
        except (TypeError, ValueError) as exc:
            raise PSRunError("PS_CONFIGURATION_INVALID", str(exc)) from exc
        if pipeline_config.max_working_memory_mb > max_memory_mb:
            raise PSRunError("PS_RESOURCE_LIMIT", "Pipeline working-memory budget exceeds the run memory limit")
        input_bytes = (sum(item.stat().st_size for item in stack.rglob("*") if item.is_file())
                       if stack.is_dir() else stack.stat().st_size)
        cache_bytes = input_bytes if tiled and stack.is_file() else 0
        required_free = 128 * 1024 ** 2 + cache_bytes
        if shutil.disk_usage(self.root).free < required_free:
            raise PSRunError("PS_DISK_BUDGET", "Output volume does not have the minimum free space for this run and its input cache")
        run_id = uuid.uuid4().hex
        directory = self.root / run_id
        directory.mkdir()
        output = directory / "products"
        cache = directory / "input-cache"
        cancel_path = directory / "cancel.signal"
        request = {"run_id": run_id, "stack_path": str(stack), "output_directory": str(output),
            "input_cache_directory": str(cache), "cancel_file": str(cancel_path),
            "configuration": asdict(pipeline_config),
            "tile_configuration": (asdict(tiles) if tiles is not None else {}),
            "tiled": tiled, "max_memory_mb": max_memory_mb, "timeout_seconds": timeout_seconds,
            "resume": False}
        now = _utc_now()
        with self._lock, self._connect() as db:
            db.execute("INSERT INTO runs(run_id,created_at,updated_at,status,request_json,worker_log_path) VALUES(?,?,?,?,?,NULL)",
                (run_id, now, now, "QUEUED", self._json(request)))
            self._insert_event(db, run_id, {"event": "state", "status": "QUEUED"})
        self._schedule(run_id)
        return self.get(run_id)

    def _schedule(self, run_id):
        if self._closed:
            raise PSRunError("PS_MANAGER_CLOSED", "PS worker manager is stopping")
        self._executor.submit(self._execute, run_id)

    def _request(self, run_id):
        with self._connect() as db:
            row = db.execute("SELECT request_json FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise PSRunError("PS_RUN_NOT_FOUND", "Processing run was not found")
        return json.loads(row["request_json"])

    def _begin_attempt(self, run_id: str) -> tuple[str, int, Path]:
        attempt_id = uuid.uuid4().hex
        attempt_root = self.root / run_id / "attempts"
        attempt_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self._lock, self._connect() as db:
            row = db.execute("SELECT COALESCE(MAX(attempt_number),0)+1 FROM attempts WHERE run_id=?", (run_id,)).fetchone()
            attempt_number = int(row[0])
            directory = attempt_root / f"{attempt_number:04d}-{attempt_id}"
            directory.mkdir(mode=0o700)
            log_path = directory / "worker.log"
            now = _utc_now()
            db.execute("INSERT INTO attempts(attempt_id,run_id,attempt_number,status,started_at,worker_log_path) VALUES(?,?,?,?,?,?)",
                (attempt_id, run_id, attempt_number, "RUNNING", now, str(log_path)))
            db.execute("UPDATE runs SET status='RUNNING',updated_at=?,worker_log_path=?,log_sha256=NULL WHERE run_id=?",
                (now, str(log_path), run_id))
            self._insert_event(db, run_id, {"event": "attempt_started", "attempt_id": attempt_id,
                "attempt_number": attempt_number, "status": "RUNNING"})
            self._insert_event(db, run_id, {"event": "state", "status": "RUNNING"})
        return attempt_id, attempt_number, directory

    def _finish_attempt(self, attempt_id: str, status: str, *, log_sha256=None,
                        log_bytes_total=None, log_truncated=None):
        with self._lock, self._connect() as db:
            db.execute("UPDATE attempts SET status=?,finished_at=?,log_sha256=?,log_bytes_total=?,log_truncated=? WHERE attempt_id=?",
                (status, _utc_now(), log_sha256, log_bytes_total,
                 None if log_truncated is None else int(log_truncated), attempt_id))

    def _execute(self, run_id):
        attempt_id = None
        attempt_directory = None
        process_result = None
        try:
            current = self.get(run_id)
            if current["status"] == "CANCEL_REQUESTED":
                with self._lock, self._connect() as db:
                    db.execute("UPDATE runs SET status='CANCELLED',updated_at=? WHERE run_id=?", (_utc_now(), run_id))
                    self._insert_event(db, run_id, {"event": "state", "status": "CANCELLED"})
                return
            request = self._request(run_id)
            job = Path(request["output_directory"]).parent
            job.mkdir(parents=True, exist_ok=True)
            if request["resume"] and not (Path(request["output_directory"]) / "run_state.json").exists() \
                    and not (Path(request["output_directory"]) / "tiled_run_state.json").exists():
                raise PSRunError("PS_RESUME_UNAVAILABLE", "The interrupted run has no engine checkpoint to resume")
            if not request["resume"] and Path(request["output_directory"]).exists():
                raise PSRunError("PS_OUTPUT_EXISTS", "Run output directory already exists")
            attempt_id, attempt_number, attempt_directory = self._begin_attempt(run_id)
            request_path = attempt_directory / "worker-request.json"
            config_path = attempt_directory / "pipeline-config.json"
            tile_path = attempt_directory / "tile-config.json"
            request_path.write_text(self._json(request), encoding="utf-8", newline="\n")
            config_path.write_text(self._json(request["configuration"]), encoding="utf-8", newline="\n")
            if request["tiled"]:
                tile_path.write_text(self._json(request["tile_configuration"]), encoding="utf-8", newline="\n")
            (attempt_directory / "attempt.json").write_text(self._json({
                "attempt_id": attempt_id, "attempt_number": attempt_number,
                "run_id": run_id, "resume": request["resume"],
                "configuration_sha256": hashlib.sha256(self._json(request["configuration"]).encode("utf-8")).hexdigest(),
            }) + "\n", encoding="utf-8", newline="")
            cancel_signal = Path(request["cancel_file"])
            cancel_signal.unlink(missing_ok=True)
            with self._lock:
                self._active[run_id] = threading.Event()
            command, source_worker = _worker_command()
            command.extend(["run-tiled" if request["tiled"] else "run",
                request["stack_path"], "--output", request["output_directory"], "--config", str(config_path),
                "--input-cache", request["input_cache_directory"], "--max-memory-mb", str(request["max_memory_mb"]),
                "--cancel-file", str(cancel_signal)])
            if request["resume"]:
                command.append("--resume")
            if request["tiled"]:
                command.extend(("--tile-config", str(tile_path)))
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            buffer = ""
            terminal = {}
            def on_bytes(chunk):
                nonlocal buffer
                buffer += decoder.decode(chunk)
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if event.get("event") == "progress":
                        self._event(run_id, event)
                    elif event.get("event") in {"completed", "error", "cancelled"}:
                        terminal.update(event)
                        self._event(run_id, event)

            env = dict(os.environ)
            source_root = str(Path(__file__).resolve().parents[2])
            if source_worker:
                env["PYTHONPATH"] = os.pathsep.join(
                    [source_root, *([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])])
            else:
                env.pop("PYTHONPATH", None)
            for key in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
                env[key] = "1"
            env["PSINSAR_NUM_THREADS"] = "1"
            process_result = run_supervised(command, cwd=job,
                log_path=attempt_directory / "worker.log", timeout_seconds=request["timeout_seconds"],
                env=env, output_callback=on_bytes)
            if buffer.strip():
                try:
                    event = json.loads(buffer)
                    if event.get("event") in {"completed", "error", "cancelled"}:
                        terminal.update(event)
                except json.JSONDecodeError:
                    pass
            if process_result.timed_out:
                raise PSRunError("PS_RUN_TIMEOUT", "The worker exceeded its configured time limit; its process tree was stopped")
            if process_result.returncode != 0 or terminal.get("event") != "completed":
                if terminal.get("event") == "cancelled":
                    status, error = "CANCELLED", terminal.get("error")
                else:
                    status, error = "FAILED", terminal.get("error", {"code": "PS_WORKER_FAILED", "message": "Worker exited without a completed result"})
            else:
                status, error = "COMPLETED", None
            payload = {"engine": "psinsar", "engine_version": "0.2.0",
                "processing_status": "COMPLETED" if status == "COMPLETED" else status,
                "scientific_status": terminal.get("scientific_status", "NOT_INDEPENDENTLY_VALIDATED"),
                "quality_status": terminal.get("quality_status", "REVIEW_REQUIRED"),
                "artifacts": terminal.get("artifacts", {}), "process": {
                    "returncode": process_result.returncode, "elapsed_seconds": process_result.elapsed_seconds,
                    "log_sha256": process_result.log_sha256, "log_bytes_total": process_result.log_bytes_total,
                    "log_truncated": process_result.log_truncated, "process_tree_stopped": process_result.process_tree_stopped}}
            with self._lock, self._connect() as db:
                finished = _utc_now()
                db.execute("UPDATE runs SET status=?,updated_at=?,result_json=?,error_json=?,log_sha256=? WHERE run_id=?",
                    (status, finished, self._json(payload), None if error is None else self._json(error), process_result.log_sha256, run_id))
                db.execute("UPDATE attempts SET status=?,finished_at=?,log_sha256=?,log_bytes_total=?,log_truncated=? WHERE attempt_id=?",
                    (status, finished, process_result.log_sha256, process_result.log_bytes_total,
                     int(process_result.log_truncated), attempt_id))
                self._insert_event(db, run_id, {"event": "state", "status": status})
        except BaseException as exc:
            status = "CANCELLED" if isinstance(exc, PSRunError) and exc.code == "CANCELLED" else "FAILED"
            error = {"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)}
            with self._lock, self._connect() as db:
                db.execute("UPDATE runs SET status=?,updated_at=?,error_json=? WHERE run_id=?",
                    (status, _utc_now(), self._json(error), run_id))
                if attempt_id is not None:
                    log_path = attempt_directory / "worker.log"
                    log_digest = None
                    log_bytes = None
                    if log_path.is_file() and not log_path.is_symlink():
                        digest = hashlib.sha256()
                        with log_path.open("rb") as stream:
                            for block in iter(lambda: stream.read(1024 * 1024), b""):
                                digest.update(block)
                        log_digest, log_bytes = digest.hexdigest(), log_path.stat().st_size
                    db.execute("UPDATE attempts SET status=?,finished_at=?,log_sha256=?,log_bytes_total=?,log_truncated=? WHERE attempt_id=?",
                        (status, _utc_now(), log_digest, log_bytes,
                         None if process_result is None else int(process_result.log_truncated), attempt_id))
                self._insert_event(db, run_id, {"event": "state", "status": status, "error": error})
        finally:
            with self._lock:
                self._active.pop(run_id, None)

    def get(self, run_id: str) -> dict:
        with self._connect() as db:
            row = db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            attempts = db.execute("""SELECT attempt_id,attempt_number,status,started_at,finished_at,
                log_sha256,log_bytes_total,log_truncated FROM attempts WHERE run_id=? ORDER BY attempt_number""",
                (run_id,)).fetchall() if row is not None else []
        if row is None:
            raise PSRunError("PS_RUN_NOT_FOUND", "Processing run was not found")
        return {"run_id": row["run_id"], "created_at": row["created_at"],
            "updated_at": row["updated_at"], "status": row["status"],
            "progress": None if row["progress_json"] is None else json.loads(row["progress_json"]),
            "result": None if row["result_json"] is None else json.loads(row["result_json"]),
            "error": None if row["error_json"] is None else json.loads(row["error_json"]),
            "log_sha256": row["log_sha256"],
            "attempts": [{"attempt_id": item["attempt_id"], "attempt_number": item["attempt_number"],
                "status": item["status"], "started_at": item["started_at"], "finished_at": item["finished_at"],
                "log_sha256": item["log_sha256"], "log_bytes_total": item["log_bytes_total"],
                "log_truncated": None if item["log_truncated"] is None else bool(item["log_truncated"])}
                for item in attempts]}

    def list(self, *, limit=100) -> list[dict]:
        with self._connect() as db:
            ids = [row[0] for row in db.execute("SELECT run_id FROM runs ORDER BY created_at DESC LIMIT ?", (limit,))]
        return [self.get(run_id) for run_id in ids]

    def events(self, run_id: str, *, after=0, limit=500) -> list[dict]:
        self.get(run_id)
        with self._connect() as db:
            rows = db.execute("SELECT event_id,created_at,event_json FROM events WHERE run_id=? AND event_id>? ORDER BY event_id LIMIT ?",
                              (run_id, after, limit)).fetchall()
        return [{"id": row["event_id"], "created_at": row["created_at"], **json.loads(row["event_json"])} for row in rows]

    def cancel(self, run_id: str) -> dict:
        current = self.get(run_id)
        if current["status"] in {"COMPLETED", "FAILED", "CANCELLED", "INTERRUPTED"}:
            raise PSRunError("PS_RUN_TERMINAL", f"Run is already {current['status']}")
        request = self._request(run_id)
        Path(request["cancel_file"]).parent.mkdir(parents=True, exist_ok=True)
        Path(request["cancel_file"]).write_text("cancel\n", encoding="ascii")
        with self._lock, self._connect() as db:
            db.execute("UPDATE runs SET status='CANCEL_REQUESTED',updated_at=? WHERE run_id=?", (_utc_now(), run_id))
            self._insert_event(db, run_id, {"event": "state", "status": "CANCEL_REQUESTED"})
        return self.get(run_id)

    def resume(self, run_id: str) -> dict:
        with self._lock, self._connect() as db:
            row = db.execute("SELECT status,request_json FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                raise PSRunError("PS_RUN_NOT_FOUND", "Processing run was not found")
            if row["status"] not in {"FAILED", "INTERRUPTED", "CANCELLED"}:
                raise PSRunError("PS_RUN_NOT_RESUMABLE", "Only failed, cancelled or interrupted runs with engine checkpoints can be resumed")
            request = json.loads(row["request_json"])
            request["resume"] = True
            db.execute("UPDATE runs SET status='QUEUED',updated_at=?,request_json=?,error_json=NULL,log_sha256=NULL WHERE run_id=?",
                       (_utc_now(), self._json(request), run_id))
            self._insert_event(db, run_id, {"event": "state", "status": "QUEUED", "resume": True})
        self._schedule(run_id)
        return self.get(run_id)

    def artifact_path(self, run_id: str, name: str) -> Path:
        allowed = {"result_h5": "result.h5", "csv": "points.csv", "geojson": "points.geojson", "quality_json": "quality.json"}
        if name not in allowed:
            raise PSRunError("PS_ARTIFACT_NOT_FOUND", "Unknown PS artifact")
        run = self.get(run_id)
        if run["status"] != "COMPLETED" or not run["result"]:
            raise PSRunError("PS_ARTIFACT_NOT_READY", "This run has no completed artifact set")
        artifact = run["result"].get("artifacts", {}).get(name)
        if not artifact:
            raise PSRunError("PS_ARTIFACT_NOT_FOUND", "This output format was not produced")
        path = Path(artifact).resolve(strict=True)
        expected_root = (self.root / run_id / "products").resolve()
        if not path.is_relative_to(expected_root) or path.name != allowed[name] or not path.is_file():
            raise PSRunError("PS_ARTIFACT_INTEGRITY", "Recorded artifact path escaped the run output")
        return path

    def log_path(self, run_id: str, *, attempt_id: str | None = None) -> Path:
        with self._connect() as db:
            run = db.execute("SELECT worker_log_path FROM runs WHERE run_id=?", (run_id,)).fetchone()
            row = (db.execute("SELECT worker_log_path FROM attempts WHERE run_id=? AND attempt_id=?",
                              (run_id, attempt_id)).fetchone() if attempt_id is not None else
                   db.execute("SELECT worker_log_path FROM attempts WHERE run_id=? ORDER BY attempt_number DESC LIMIT 1",
                              (run_id,)).fetchone())
        if run is None:
            raise PSRunError("PS_RUN_NOT_FOUND", "Processing run was not found")
        log_value = row["worker_log_path"] if row is not None else (run["worker_log_path"] if attempt_id is None else None)
        if not log_value:
            raise PSRunError("PS_LOG_NOT_READY", "Worker log is not available yet")
        candidate = Path(log_value)
        if candidate.is_symlink():
            raise PSRunError("PS_LOG_NOT_READY", "Worker log is not available yet")
        path = candidate.resolve()
        if not path.is_relative_to((self.root / run_id).resolve()) or not path.is_file():
            raise PSRunError("PS_LOG_NOT_READY", "Worker log is not available yet")
        return path

    def shutdown(self, *, wait=True):
        if self._closed:
            return
        self._closed = True
        for run_id in tuple(self._active):
            try:
                request = self._request(run_id)
                Path(request["cancel_file"]).write_text("cancel\n", encoding="ascii")
            except OSError:
                pass
        # Retain the directory lease until every child has stopped and committed
        # its terminal state, even if a caller requested a nonblocking shutdown.
        try:
            self._executor.shutdown(wait=True, cancel_futures=False)
        finally:
            self._lease.close()
