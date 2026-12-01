# ISCE2 S1 Embedded 0.4.0 — host integration report

Date: 2026-12-01. Target checkout: `insar-monitor-p04`, branch
`codex/geodetic-validation-core-20261130`. Windows validation ran on
Windows 10 x64, CPython 3.12.14, using the checkout's `.venv312` and the
module's offline Windows CPython 3.12 wheels.

## Integrated source and current behavior

- The 0.4.0 `isce2_s1` package is included under `src/isce2_s1/`, with the
  supplied Windows DLL at `src/isce2_s1/lib/isce2_s1_native.dll`. The pinned
  native C/C++ sources, prebuilt artifact/notices, upstream reference files,
  package tools, tests, licenses and release documents are retained in the
  checkout. `ARTIFACT_MANIFEST_040.json` is the supplied artifact manifest.
- The single-swath and scene-stack adapters are included at
  `src/insar_monitor/processing/isce2_embedded.py` and
  `src/insar_monitor/processing/isce2_scene_embedded.py`. They bind the
  existing preparation IDs, actual SAFE/EOF/DEM/mask bytes, engine digest,
  processing settings, progress/cancellation callbacks and output provenance.
  The scene adapter calls `process_scene_stack` once for the geographic
  multi-swath product.
- `pyproject.toml` has an `embedded` extra and includes the package DLL in
  built host wheels. The old `processing/isce2.py` topsStack adapter remains
  available for controlled oracle comparisons.
- The engine code itself supports Sentinel-1 IW SLC processing and selected
  Level-0 RAW workflows for S1A/B/C/D. Unsupported GRD/EW/SM workflows,
  SNAPHU, exact IPF ExtendedFlat/ExtendedTapered filter generation, and full
  ISCE2/IPF equivalence remain unsupported or unverified as described in
  `RELEASE_GATES_UK.md`.

## Validation evidence

| Check | Result | Boundary |
|---|---|---|
| Installed 0.4.0 wheel `self-test --require-native` on Windows | **Passed, 11 checks** | Actual packaged DLL load and runtime identities; analytic/synthetic probes only |
| Source import and DLL-relative load | **Passed** | `backend_info()` reported `native`, ABI 1; adapter modules imported from the host source tree |
| Full host + embedded pytest suite | **1506 passed, 14 skipped, 23 subtests passed** in 905.95 s | Test suite evidence, not real-scene scientific acceptance |
| S1C/D H/V RAW decode-to-focus tests | **4 passed** | Synthetic encoded Level-0 and target scenarios |
| Focused host ISCE2/SBAS/MintPy/SAFE regression | **26 passed** | Adapter and structural contracts only |
| `pip check` | **Passed** | Build environment dependency consistency |
| Host wheel build from an isolated source copy | **Passed**; `insar_monitor-0.3.0-py3-none-any.whl`, 731,790 bytes; 149 entries included `isce2_s1`, both host adapters, native DLL, engine licenses and toolchain notices | This is a Python wheel, not a Windows application installer |
| Native Windows rebuild via `tools/build_native.py --arch x64` | **Blocked** | The machine has no CMake; script reports `CMake is missing` |

The `.venv312` environment was the existing checkout environment, not a fresh
Windows account or clean VM. The module wheels were installed offline from the
supplied `wheelhouse/windows-cp312/`. A separate successful frozen host build
or application installer build was not produced.

## Application integration still open

The existing host does not yet have the application job/project service needed
to invoke these adapters from the product UI:

- `src/insar_monitor/api.py` still returns HTTP 501 for
  `POST /v1/processing/runs`; it has no durable run store, progress polling or
  cancellation endpoint.
- `src/insar_monitor/workers/sar.py`, `src/insar_monitor/execution.py`,
  `src/insar_monitor/projects.py`, and `src/insar_monitor/processing/auto.py`
  remain TODO boundaries. The current static UI in
  `src/insar_monitor/web/` only searches metadata and prepares subset plans;
  it has no engine selector or processing-job controls.
- The current SBAS/MintPy host adapters still require the topsStack directory
  layout: `src/insar_monitor/processing/sbas.py` calls
  `verify_stack_outputs`, and `mintpy.py` reads the topsStack geometry files.
  They do not yet validate or consume the embedded engine's direct
  `ifgramStack.h5` / `geometryRadar.h5` exports. `ps.py` and `stamps.py` remain
  placeholders, so the StaMPS path is not connected.
- No private CPython runtime, dependency payload, PyInstaller host executable,
  or single Windows installer has been built. The supplied `host.spec` is an
  engine smoke-host example, not the existing application's installer.

These are integration work items, not successful or simulated processing
results. They require implementing and reviewing the host's processing-job
contract and downstream HDF5 adapter before the backend can be selected from
the application UI.

## Scientific release gates

No real SAFE-to-IFG/unwrap/HDF5 run was performed in this integration pass, and
no independent matched ISCE2/IPF outputs or comparison limits were supplied.
Accordingly `scientific_acceptance=false` and `scientific_readiness=
NOT_VALIDATED` remain required. The tests do not establish absolute displacement
accuracy, full IPF equivalence, or S1C/D calibration parity on mission RAW data.

Open gates include real matched SAFE/EOF/ellipsoidal DEM processing and
downstream HDF5 QA; Windows execution from a clean packaged host; exact
ExtendedFlat/ExtendedTapered reference response; mission S1C/D AUX and RAW
reference comparison; independent validation of `azimuthTimeBias` sign; and
full RAW-to-IPF comparisons where reference data are available. Do not promote
any run based on `COMPLETED` or synthetic tests alone.
