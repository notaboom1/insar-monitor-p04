# Support and evidence matrix — 2026-12-05

## Source and release identity

- Audited baseline: `4b92e0ef71da29e9def1189a59152abb5a17d741` on `main`.
- R7 implementation code commit: `dec57bb2bdae214c724a6a3c7fcac15fbabb2521` (`fix(validation): stabilize protocol-bound comparison workflow`).
- Product version remains `0.3.0`; no tag or release version was assigned.
- Current exact package source: `c3e254e7d5b6a9f55e8b695a0a43453b4733d3ac` (`main`). Portable ZIP and NSIS Setup 0.3.0 were built with pinned Linux toolchain and **accepted on Windows** in [run 47576290445](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47576290445). P0.4 passed on Ubuntu, macOS and Windows in [run 47576290638](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47576290638). Exact bytes, hashes, acceptance scope and limits are in [package evidence](../reports/validation-workflow-r7-20261205/exact-package-acceptance-c3e254e.json).
- Global status remains `scientific_readiness=NOT_VALIDATED`, `scientific_acceptance=false`.

## R7 audit findings

| Finding | Source result | Evidence | Remaining gate |
|---|---|---|---|
| R7-01 — MintPy comparison output ownership and cleanup | Implemented. Adapter output is isolated under a unique owned temporary directory and removed after success or late failure; output path/alias checks remain enforced. | `tests/test_comparison.py`, including success and late-failure cleanup coverage; included in the full suite below. | Run against a real pinned MintPy export inside the exact package runtime. |
| R7-02 — MintPy `REF_X` / `REF_Y` metadata types | Parser accepts integer values and canonical decimal strings/bytes, then enforces bounds and consistency. | A metadata-only fixture created by `mintpy.utils.writefile.write` from pinned MintPy 1.6.2 serializes integer `REF_X=1`, `REF_Y=0` as HDF5 strings `"1"`, `"0"`. [Fixture evidence](../reports/validation-workflow-r7-20261205/mintpy-1.6.2-writer-fixture/fixture.json), [reproducer](../reports/validation-workflow-r7-20261205/create_mintpy_162_writer_fixture.py), [upstream writer](https://raw.githubusercontent.com/insarlab/MintPy/v1.6.2/src/mintpy/utils/writefile.py#L125-L130). The PyPI wheel SHA-256 was verified against official release metadata. | **Open:** validate a complete independent MintPy SBAS export in the exact package runtime. This fixture has only an empty `/date` dataset and is not a reference product. |
| R7-03 — immutable prepared-input content inventory | Protocol `/2` binds primary inputs, manifest-listed arrays, corrections and declared geometry assets. Bind, preflight and worker checks compare hashes and receipts; the worker includes bound source files in the protected read set. Non-HDF5 stubs still receive a primary-file hash, while geometry metadata is extracted only from readable containers. | `tests/test_native_pipeline.py`, including mutation, unchanged numerical run, geometry asset and unrecognized-HDF5 inventory cases; desktop bound-protocol route; full suite below. | Run against real prepared inputs and the exact package runtime. |
| R7-04 — exploratory versus confirmatory UI | Preregistration is explicit and unchecked by default. Incomplete bind requests are rejected before bind/queue; successful bind saves normalized JSON and turns the checkbox off; resubmitting the same bound JSON preserves protocol identity without rebinding. Reset and example loading return to exploratory behavior. | Final source Chrome reports: [confirmatory](../reports/r7-final-c/browser-report.json), [exploratory](../reports/r7-final-d/browser-report.json). Both report no page errors or unexpected network requests. | Repeat in the exact portable and installed packages. |
| R7-05 — scene ESD prior admission | Scene/SAFE preflight enforces exact prior pair scope, bounds and positive overlap for selected adjacent bursts. | `tests/test_v4_scene_worker.py`; the complete suite includes the scene prior and overlap tests. | Real acquisition ESD phase support and exact packaged runtime remain unverified. |

## Source verification results

- Full repository suite on Python 3.12.16 with the pinned `h5py==3.15.1`: **1,981 passed, 21 skipped, 23 subtests passed** in 441.20 seconds. JUnit evidence: `reports/validation-workflow-r7-20261205/pytest-full-py312.xml`. Temporary fixtures required an elevated local test process because ordinary sandbox execution could not write the pytest temp files.
- Focused regression after the input-inventory compatibility fix: **7 passed, 55 deselected** (`test_comparison_desktop_worker_persists_and_serves_verified_report` plus prepared-input protocol cases).
- Key R7 subset on Python 3.11 with pinned `h5py==3.15.1`: **10 passed, 22 deselected**; covers MintPy reference attributes/output cleanup, input inventory, desktop comparison worker and scene ESD admission.
- Source Chrome confirmatory route: all three local jobs completed; incomplete preregistration caused no bind or queue call; a complete bind was performed once; reusing the already-bound JSON retained the same protocol SHA; the viewer stayed attached to the first job while the second job log opened. The input was a synthetic exact-time fixture derived from bundled date labels; it is not an independent reference and does not establish numerical accuracy.
- Source Chrome default Fernandina route: example input SHA-256 stayed `41faf356e2dd741f4d200b1df733679416606934e31c4f288dbbc590dd62763a`; no protocol bind occurred; the 32×32 result and JSON/HDF5/CSV observation exports were served. These UI/worker checks are not scientific acceptance.
- Browser version: Chrome `158.0.8127.88`. Retained final reports and screenshots are under `reports/r7-final-c/` and `reports/r7-final-d/`.
- `scripts/check_native_release_inputs.py --report reports/validation-workflow-r7-20261205/release-inputs-check.json`: **PASSED**, all 27 declared source release inputs present at code commit `dec57bb2bdae214c724a6a3c7fcac15fbabb2521`. This source-file inventory does not include the missing private build/toolchain matrix.
- `scripts/check_project.py --report reports/validation-workflow-r7-20261205/project-check.json`: **PASSED** in the supported Python 3.12.16 development environment after aligning `h5py` to the declared `3.15.1` pin. `requirements-dev.txt` explicitly requires Python 3.12+. The separate Python 3.11 venv remains stale (`setuptools 65.5.0`, `tifffile 2026.3.3`) and is not the project development environment; its older check report is retained as historical evidence.
- Hosted Actions evidence at the audited baseline `4b92e0e` passed: [Native SBAS 47552031672](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47552031672), [Native Desktop Windows 47552031453](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47552031453), [P0.4 environment 47552031409](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47552031409), [Windows package acceptance 47552031389](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47552031389). These runs predate the R7 code commit and are not evidence for it.
- Current P0.4 run `47576290638` passed dependency consistency, repository checks, native backend build/verification, full test suite and browser smoke on all three OS runners. The independent native Windows and SBAS component runs also passed: [Windows 47576290488](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47576290488), [SBAS 47576290423](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47576290423). This closes the supported-environment CI check; the separate stale Python 3.11 virtual environment remains outside the declared Python 3.12+ development environment.

## Route support and package boundary

| Candidate parent | Final comparison product in source | Source regression coverage | Exact current package |
|---|---|---|---|
| `ps` | Final PS HDF5 | Synthetic product, worker and report tests | No dedicated private-runtime comparison route in package acceptance |
| `safe_ps` | Final PS HDF5 | Synthetic standard/tiled route tests | No dedicated private-runtime comparison route in package acceptance |
| `scene_ps` | Final PS HDF5 | Synthetic scene worker and prior-scope tests | No dedicated private-runtime comparison route in package acceptance |
| `sbas` | `native_sbas.h5` | Synthetic prepared route, browser protocol flow, product/report tests | Bundled regression and candidate-derived synthetic adapter/UI smoke passed; not an independent reference |
| `safe_sbas` | `native_sbas.h5` | Synthetic route and worker tests | No dedicated private-runtime comparison route in package acceptance |
| `scene_sbas` | `native_sbas.h5` | Synthetic scene worker and prior-scope tests | No dedicated private-runtime comparison route in package acceptance |

The package build/runtime gate passed through pinned Linux/Windows GitHub Actions; this host did not need Linux, WSL, a local private-input directory or local Zig/NSIS. The Windows installer test passed install/uninstall, browser flows and user-data preservation; portable and installed private-runtime checks passed. The V4 Windows matrix reported 22 tests, 0 failures, 0 errors and 0 skipped. This does **not** complete the six dedicated PS/SBAS comparison routes above. Upgrade-install, clean-machine image and publisher-signature acceptance remain unverified. The R7 comparison smoke used a candidate-derived synthetic MintPy reference (`independent_reference=false`, `scientific_acceptance=false`).

## First numerical pilot

The controlled route is prepared SBAS candidate versus an independently produced MintPy SBAS export. The campaign manifest lists the required candidate/reference files, metadata, owner-frozen protocol fields and command: [FIRST_NUMERICAL_PILOT_MANIFEST_2026-12-05_UK.json](FIRST_NUMERICAL_PILOT_MANIFEST_2026-12-05_UK.json). Status is **`BLOCKED_INPUTS_NOT_SUPPLIED`**: there is no real prepared campaign input, independent reference export, or owner-frozen policy/support in the audit directory. The metadata-only MintPy writer fixture is not a numerical reference. No campaign comparison was run. The synthetic audit fixtures were not promoted to campaign evidence.

After real products and the protocol exist, the comparison request follows `insar-comparison-request/1`; the source CLI is `insar-monitor compare-products REQUEST --reports-dir DIR`. Use the exact package's private Python only after the package gate passes. `NUMERICAL_PASS` / `FAIL` applies only to the frozen support and does not establish physical stability or independent scientific accuracy.

## Remaining work

1. Exercise all six declared prepared/SAFE/scene PS/SBAS comparison routes in the exact portable and installed private runtimes; current package acceptance is not the full route matrix.
2. Supply real prepared candidate and independent-reference inputs with full provenance and hashes; owner-freeze policy and support before the candidate job.
3. Validate a complete independent MintPy SBAS export through the adapter in the exact package runtime.
4. Keep scientific readiness `NOT_VALIDATED` until separate scientific acceptance criteria and independent evidence pass.
5. Upgrade-install, clean-machine and publisher-signature checks remain separate distribution gates; no public release was published.
