"""Bounded subprocess supervision for local native processor adapters."""
from __future__ import annotations

from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import Callable, Mapping, Sequence


class ProcessSupervisorError(RuntimeError):
    """A child process could not be safely launched or reaped."""


@dataclass(frozen=True)
class ProcessResult:
    returncode: int | None
    timed_out: bool
    cancelled: bool
    log_path: str
    log_sha256: str
    log_bytes_total: int
    log_bytes_retained: int
    log_truncated: bool
    process_tree_stopped: bool
    elapsed_seconds: float


def _group_has_live_processes(pgid: int) -> bool:
    """Return whether the owned POSIX group has a non-zombie process."""
    proc_root = Path("/proc")
    if proc_root.is_dir():
        for entry in proc_root.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                stat = (entry / "stat").read_text(encoding="ascii")
            except (OSError, UnicodeError):
                continue
            end = stat.rfind(")")
            if end < 0:
                continue
            fields = stat[end + 2:].split()
            if len(fields) >= 3 and fields[0] != "Z":
                try:
                    process_group = int(fields[2])
                except ValueError:
                    continue
                if process_group == pgid:
                    return True
        return False
    try:
        result = subprocess.run(["ps", "-Ao", "pgid=,stat="], capture_output=True,
                                text=True, encoding="ascii", errors="replace",
                                timeout=2, check=False)
    except (OSError, subprocess.TimeoutExpired):
        # If process-table inspection is unavailable, fail closed after a kill.
        return True
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0].isdigit() and int(fields[0]) == pgid:
            if not fields[1].startswith("Z"):
                return True
    return False


class _PosixProcessTree:
    def __init__(self, process: subprocess.Popen[bytes]):
        self.process = process
        self.pgid = process.pid

    def stop(self, grace_seconds: float = 2.0) -> None:
        try:
            os.killpg(self.pgid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        deadline = time.monotonic() + max(0.0, grace_seconds)
        while _group_has_live_processes(self.pgid) and time.monotonic() < deadline:
            time.sleep(0.025)
        if _group_has_live_processes(self.pgid):
            try:
                os.killpg(self.pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        try:
            self.process.wait(timeout=max(0.25, grace_seconds))
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=2.0)
        deadline = time.monotonic() + 2.0
        while _group_has_live_processes(self.pgid) and time.monotonic() < deadline:
            time.sleep(0.025)
        if _group_has_live_processes(self.pgid):
            raise ProcessSupervisorError("owned POSIX process group is still active after termination")

    def close(self) -> None:
        self.stop(grace_seconds=0.25)


def _process_tree(process: subprocess.Popen[bytes]):
    if os.name == "nt":
        # The existing Windows job-object helper is shared with the bounded
        # acquisition runner; the gate below prevents a child-before-job race.
        from ..multiburst_runner import _ProcessTree
        return _ProcessTree(process)
    return _PosixProcessTree(process)


def _append_tail(chunks: deque[bytes], retained: int, chunk: bytes, limit: int) -> int:
    if limit <= 0 or not chunk:
        return retained
    chunks.append(chunk)
    retained += len(chunk)
    while chunks and retained > limit:
        excess = retained - limit
        first = chunks[0]
        if len(first) <= excess:
            retained -= len(chunks.popleft())
        else:
            chunks[0] = first[excess:]
            retained -= excess
    return retained


def run_supervised(argv: Sequence[str], *, cwd: Path, log_path: Path,
                   timeout_seconds: float, max_log_bytes: int = 4 * 1024 * 1024,
                   cancel_event: threading.Event | None = None,
                   env: Mapping[str, str] | None = None,
                   output_callback: Callable[[bytes], None] | None = None,
                   poll_interval_seconds: float = 0.05) -> ProcessResult:
    """Run a command without a shell, own its process tree, and retain a log tail.

    The SHA-256 covers the entire streamed stdout/stderr even when the retained
    log is capped. On cancellation or deadline expiry, return only after the
    owned process tree has been stopped.
    """
    command = [str(part) for part in argv]
    if not command or any(not part for part in command):
        raise ProcessSupervisorError("argv must contain non-empty arguments")
    if not (timeout_seconds > 0 and timeout_seconds < float("inf")):
        raise ProcessSupervisorError("timeout_seconds must be finite and positive")
    if isinstance(max_log_bytes, bool) or not isinstance(max_log_bytes, int) or max_log_bytes < 0:
        raise ProcessSupervisorError("max_log_bytes must be a non-negative integer")
    if not (poll_interval_seconds > 0 and poll_interval_seconds < 5):
        raise ProcessSupervisorError("poll_interval_seconds must be in (0, 5)")
    work = Path(cwd).resolve(strict=True)
    if not work.is_dir():
        raise ProcessSupervisorError("cwd must be an existing directory")
    target_log = Path(log_path)
    target_log.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    digest = hashlib.sha256()
    tail: deque[bytes] = deque()
    counters = {"total": 0, "retained": 0}
    reader_errors: list[BaseException] = []
    timed_out = False
    cancelled = False
    tree_stopped = False
    returncode: int | None = None
    identifier = uuid.uuid4().hex

    def drain(pipe) -> None:
        try:
            while True:
                block = pipe.read(64 * 1024)
                if not block:
                    break
                digest.update(block)
                counters["total"] += len(block)
                counters["retained"] = _append_tail(tail, counters["retained"],
                                                      block, max_log_bytes)
                if output_callback is not None:
                    output_callback(block)
        except BaseException as exc:  # surfaced after the process has been reaped
            reader_errors.append(exc)
        finally:
            try:
                pipe.close()
            except OSError:
                pass

    with target_log.open("xb") as log_file:
        with ExitStack() as cleanup:
            # Keep the coordination files in a short-lived private temp folder.
            # An attempt log can already be nested under a long user profile and
            # run ID; adding another UUID-sized filename can exceed MAX_PATH on
            # Windows before the worker even starts.
            temp = Path(cleanup.enter_context(tempfile.TemporaryDirectory(prefix="insar-p-")))
            gate = temp / "s"
            status_path = temp / "e"
            pid_path = temp / "p"
            launch_argv = command
            creation: dict[str, object] = {}
            if os.name == "nt":
                creation["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
                if getattr(sys, "frozen", False):
                    # In a PyInstaller host sys.executable is the application
                    # itself, not a Python interpreter. The worker is a sibling
                    # frozen executable, so launch it directly and let the
                    # Windows Job Object own it and any descendants.
                    launch_argv = command
                else:
                    wrapper = (
                        "import json,pathlib,subprocess,sys,time; "
                        "g=pathlib.Path(sys.argv[1]); s=pathlib.Path(sys.argv[2]); "
                        "p=pathlib.Path(sys.argv[3]); cwd=sys.argv[4]; "
                        "deadline=time.monotonic()+30; "
                        "\nwhile not g.exists():\n"
                        "  time.sleep(.01)\n"
                        "  if time.monotonic()>deadline: raise SystemExit(124)\n"
                        "proc=subprocess.Popen(json.loads(sys.argv[5]),cwd=cwd,shell=False,stdin=subprocess.DEVNULL); "
                        "p.write_text(str(proc.pid),encoding='ascii'); code=proc.wait(); "
                        "s.write_text(str(code),encoding='ascii'); "
                        "\nwhile True: time.sleep(60)"
                    )
                    launch_argv = [sys.executable, "-c", wrapper, str(gate), str(status_path),
                                   str(pid_path), str(work), json.dumps(command)]
            else:
                creation["start_new_session"] = True

            try:
                process = subprocess.Popen(
                    launch_argv, cwd=work, shell=False, stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, **creation,
                )
            except OSError as exc:
                raise ProcessSupervisorError(f"process launch failed: {type(exc).__name__}") from exc

            try:
                tree = _process_tree(process)
            except BaseException:
                process.kill()
                process.wait(timeout=2.0)
                if process.stdout is not None:
                    process.stdout.close()
                raise

            reader = threading.Thread(target=drain, args=(process.stdout,),
                                      name=f"insar-log-{identifier[:8]}", daemon=True)
            reader.start()
            if os.name == "nt" and not getattr(sys, "frozen", False):
                gate.write_text("assigned", encoding="ascii")

            deadline = started + timeout_seconds
            try:
                while True:
                    if os.name == "nt" and not getattr(sys, "frozen", False) and pid_path.is_file():
                        try:
                            tree.target_pid = int(pid_path.read_text(encoding="ascii").strip())
                        except (OSError, ValueError):
                            pass
                    if cancel_event is not None and cancel_event.is_set():
                        cancelled = True
                        tree.stop()
                        tree_stopped = True
                        returncode = process.poll()
                        break
                    if time.monotonic() >= deadline:
                        timed_out = True
                        tree.stop()
                        tree_stopped = True
                        returncode = process.poll()
                        break
                    if os.name == "nt" and not getattr(sys, "frozen", False) and status_path.is_file():
                        try:
                            returncode = int(status_path.read_text(encoding="ascii").strip())
                        except (OSError, ValueError) as exc:
                            tree.stop()
                            tree_stopped = True
                            raise ProcessSupervisorError("Windows child exit status receipt is invalid") from exc
                        tree.close()
                        tree_stopped = True
                        break
                    returncode = process.poll()
                    if returncode is not None:
                        tree.close()
                        tree_stopped = True
                        break
                    time.sleep(min(poll_interval_seconds, max(0.005, deadline-time.monotonic())))
            except BaseException:
                if not tree_stopped:
                    tree.stop()
                    tree_stopped = True
                raise
            finally:
                if not tree_stopped:
                    tree.stop()
                    tree_stopped = True
                reader.join(timeout=10.0)
                if reader.is_alive():
                    if process.stdout is not None:
                        process.stdout.close()
                    reader.join(timeout=2.0)
                if reader.is_alive():
                    raise ProcessSupervisorError("native log stream did not close after process-tree termination")
                log_file.write(b"".join(tail))
                log_file.flush()
                os.fsync(log_file.fileno())

    if reader_errors:
        raise ProcessSupervisorError(f"native log stream failed: {type(reader_errors[0]).__name__}")
    if returncode is None:
        raise ProcessSupervisorError("supervised process ended without a recorded exit status")
    return ProcessResult(
        returncode=returncode,
        timed_out=timed_out,
        cancelled=cancelled,
        log_path=str(target_log.resolve()),
        log_sha256=digest.hexdigest(),
        log_bytes_total=counters["total"],
        log_bytes_retained=counters["retained"],
        log_truncated=counters["total"] > counters["retained"],
        process_tree_stopped=tree_stopped,
        elapsed_seconds=round(time.monotonic() - started, 3),
    )
