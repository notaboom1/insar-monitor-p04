"""Prepare deterministic inputs for the .NET process-client smoke harness.

This is a developer verification tool, not an installed-application dependency.
Windows runs use the bundled worker executable and omit fake-workers from the
C# harness arguments. POSIX additionally gets executable Python protocol probes
and a source-worker launcher for tests before the frozen worker is available.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "src"))

from psinsar.io import write_stack
from psinsar.synthetic import demo_config, make_stack


FAKE_SOURCE = '''import json, os, sys, time
r = json.loads(sys.stdin.readline())
mode = os.path.basename(sys.argv[0])
def emit(value):
    print(json.dumps(value), flush=True)
def completed():
    emit({"id": r["id"], "event": "completed",
          "artifacts": {"result_h5": r["params"]["stack_path"]},
          "scientific_status": "NOT_INDEPENDENTLY_VALIDATED",
          "quality_status": "INTERNAL_CONSISTENCY_ONLY"})
if mode == "wrong-id":
    emit({"id": "wrong", "event": "error",
          "error": {"type": "InputError", "message": "wrong id"}})
elif mode == "duplicate-json":
    request_id = json.dumps(r["id"])
    print('{"id":' + request_id + ',"id":' + request_id +
          ',"event":"error","error":{"type":"InputError","message":"duplicate"}}', flush=True)
elif mode == "oversized-line":
    print("X" * 4096, flush=True)
elif mode == "extra-after-terminal":
    completed()
    emit({"id": r["id"], "event": "progress", "stage": "unexpected", "fraction": 0.5})
elif mode == "partial-line":
    sys.stdout.write("{}"); sys.stdout.flush()
elif mode == "check-threads":
    keys = ["PSINSAR_NUM_THREADS", "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"]
    if any(os.environ.get(key) != "2" for key in keys):
        emit({"id": r["id"], "event": "error",
              "error": {"type": "ThreadEnvironmentError", "message": "child thread settings mismatch"}})
    else:
        completed()
elif mode == "hang":
    sys.stderr.write("D" * 131072); sys.stderr.flush()
    while True:
        time.sleep(0.05)
else:
    raise ValueError("Unknown protocol fixture")
'''


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=True)
    for name in ("stack.h5", "cancel-stack.h5", "config.json", "python-worker", "fake-workers"):
        if (root / name).exists():
            parser.error(f"Fixture path already exists: {root / name}")
    stack, _ = make_stack()
    cancel_stack, _ = make_stack(side=32, epochs=60)
    write_stack(root / "stack.h5", stack)
    write_stack(root / "cancel-stack.h5", cancel_stack)
    (root / "config.json").write_text(json.dumps(asdict(demo_config()), indent=2), encoding="utf-8")
    if os.name == "posix":
        launcher = root / "python-worker"
        launcher.write_text(
            "#!" + sys.executable + "\nimport os, sys\ne = os.environ.copy()\n"
            + "e['PYTHONPATH'] = " + repr(str(PROJECT / "src"))
            + "\nos.execve(sys.executable, [sys.executable, '-m', 'psinsar', *sys.argv[1:]], e)\n",
            encoding="utf-8",
        )
        launcher.chmod(0o700)
        probes = root / "fake-workers"
        probes.mkdir()
        for name in ("wrong-id", "duplicate-json", "oversized-line", "extra-after-terminal",
                     "partial-line", "check-threads", "hang"):
            path = probes / name
            path.write_text("#!" + sys.executable + "\n" + FAKE_SOURCE, encoding="utf-8")
            path.chmod(0o700)
    print(root)


if __name__ == "__main__":
    main()
