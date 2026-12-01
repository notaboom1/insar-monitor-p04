"""Private worker entry: configure numerical threads before importing NumPy."""
import json
import os
import sys

# Sparse solves repeatedly call medium-sized vector reductions. Many BLAS
# threads can cost far more than they save, especially with multiple jobs.
# This changes only the owned worker environment, never the parent process.
try:
    threads = int(os.environ.get("PSINSAR_NUM_THREADS", "1"))
    if not 1 <= threads <= 256:
        raise ValueError("outside range")
except ValueError:
    print(json.dumps({"event": "error", "error": {"type": "InputError",
        "message": "PSINSAR_NUM_THREADS must be an integer between 1 and 256"}}), flush=True)
    raise SystemExit(2)
for variable in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[variable] = str(threads)

# Static import is intentional for the freezer's dependency discovery.
from psinsar.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
