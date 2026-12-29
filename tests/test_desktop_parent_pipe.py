"""A live parent pipe must not block loading scientific native extensions."""
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading


def test_parent_pipe_allows_native_import_and_detects_eof():
    code = """
import sys, threading, time
from insar_monitor.desktop_worker import _wait_for_parent_pipe
finished = threading.Event()
watch = threading.Thread(target=_wait_for_parent_pipe, args=(finished,), daemon=True)
watch.start()
time.sleep(0.2)
import scipy.ndimage
print("READY", flush=True)
watch.join(20)
print("EOF" if not watch.is_alive() else "TIMEOUT", flush=True)
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    env["OPENBLAS_NUM_THREADS"] = "1"
    child = subprocess.Popen([sys.executable, "-u", "-c", code], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    lines = queue.Queue()
    def read_lines():
        for line in child.stdout:
            lines.put(line.decode("utf8", errors="replace").strip())
    threading.Thread(target=read_lines, daemon=True).start()
    try:
        assert lines.get(timeout=30) == "READY"
        child.stdin.close()
        assert lines.get(timeout=20) == "EOF"
        assert child.wait(timeout=10) == 0
    finally:
        if not child.stdin.closed:
            child.stdin.close()
        if child.poll() is None:
            child.kill()
            child.wait()
