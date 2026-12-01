"""Small deployment check that executes the compiled LP backend, not imports."""
from itertools import combinations
import os
import platform

import numpy as np

from . import __version__
from .native import native_status
from .temporal_consensus import reconcile_temporal_cycles


def check_runtime():
    """Exercise an analytically known, uniquely recoverable graph conflict.

    A missing SciPy/HiGHS binary in a frozen worker must fail this operation.
    The fixture is fixed before execution and deliberately contains a bad
    temporal cycle. This is a packaging/kernel check, not SAR validation.
    """
    import scipy
    import h5py
    pairs = np.asarray(list(combinations(range(5), 2)), dtype=np.int64)
    base = np.array([.1, -.2, 0., .3, -.4])
    known_labels = np.array([-2, 1, 0, 3, -1], dtype=np.int64)
    expected = base + 2 * np.pi * known_labels
    increments = expected[pairs[:, 1]] - expected[pairs[:, 0]]
    increments[0] += 2 * np.pi
    result = reconcile_temporal_cycles(base, pairs, increments, np.ones(len(pairs)), 2)
    if not result.diagnostics.get("optimization_certificate_valid"):
        raise RuntimeError("The temporal consensus runtime check did not obtain its expected uniqueness certificate")
    if (not result.accepted_vertices.all() or not np.allclose(result.phase_rad, expected, atol=1e-10, rtol=0)
            or not np.array_equal(result.rejected_edge_ids, [0])):
        raise RuntimeError("The temporal consensus runtime check returned an incorrect known integer solution")
    return {"schema": "psinsar.runtime_check/1", "engine_version": __version__,
            "status": "PASSED_RUNTIME_CHECK", "platform": platform.system(),
            "python": platform.python_version(), "numpy": np.__version__,
            "scipy": scipy.__version__, "h5py": h5py.__version__,
            "native_backend": native_status(),
            "temporal_consensus": {"actual_lp_executed": result.diagnostics.get("primal_solver") == "scipy_highs_dual_simplex",
                "phase_max_absolute_error_rad": float(np.max(np.abs(result.phase_rad - expected))),
                "rejected_temporal_edge_ids": result.rejected_edge_ids.tolist(),
                "certificate": result.diagnostics["certificate"]},
            "thread_environment": {key: os.environ.get(key) for key in
                ("PSINSAR_NUM_THREADS", "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")},
            "scientific_acceptance": "NOT_ESTABLISHED_BY_RUNTIME_CHECK"}
