# Active goal: complete the p04 InSAR Monitor review

**Owner intent:** continue through the outstanding review checks without asking the user to re-authorize each local step.

**Working copy:** `E:\project_insar\workspace\insar_monitor_codex_handoff\insar-monitor-p04`

## Completion criteria

- Reconcile every D01-D28 finding against current source and evidence, distinguishing fixed, verified, partially verified, and blocked.
- Close locally actionable findings with regression tests or reproducible receipts; preserve pre-existing user edits and historical evidence.
- Close integration gates G01-G06 only with the required service, engine, control-data and acceptance evidence. Do not claim scientific readiness from synthetic tests or static checks.
- Run the complete supported dependency profile, full test suite, wheel build/install smoke, and required platform/integration checks when the environment supports them.
- Keep `scientific_readiness=NOT_VALIDATED` until independent geodetic validation and the approved science gates actually pass.
- Keep this file and `docs/REVIEW_PROGRESS.md` current after each verified increment.

## Current state

Current source audit: [scientific validation audit](SCIENTIFIC_VALIDATION_AUDIT_20261129_UK.md).
Next bounded sequence: [Codex instructions](CODEX_SCIENTIFIC_VALIDATION_NEXT_UK.txt).
Historical Windows results below are documented receipts, not reruns on this checkout.

- D08-D13: D10 follow-up on 2026-11-27 added tracked-helper verification and deferred imports for six Calern scripts. Compile, import-safe probes, static regression and full pytest passed. The required helper is still absent; clean-checkout helper inventory remains open. Other D08-D13 integration/build/platform gaps remain as listed in `docs/REVIEW_PROGRESS.md`.
- D23: wheel build and clean Python 3.12.14 install/import smoke passed from an isolated source copy. Artifact: `E:\wheelhouse\_insar-wheel-smoke\dist\insar_monitor-0.3.0-py3-none-any.whl` (SHA-256 `296f1300ab661711642c8606c8c731fe236ee47f9fabc5f8187a4d8337ccd9ce`). The project `dist/` was not touched.
- D24: full-suite statement coverage was measured at **86.45%** (4,990/5,772 statements; 782 missed) with Python 3.12.14, coverage 7.17.5 and pytest-cov 7.1.0. The run passed 687 tests and skipped 5. Machine report and log are under `work/review-20261127/`.
- D24: the earlier inconclusive standard-library trace experiment and unavailable-coverage note are superseded by the measured 2026-11-27 result above. That coverage percentage is not a measurement of later source changes.
- D25: bounded-work guard, deadline, elapsed time, candidate count, and sampled RSS are implemented. Exact peak RSS telemetry and worst-case profiling remain open; maximum allowed synthetic dimensions are rejected before scanning.
- D26: absolute path resolution is implemented and tested with different cwd, spaces and Cyrillic. UNC and real SAFE end-to-end cases remain open.
- D27: hard-coded test count was removed; summary explicitly reports missing immutable test evidence and checks source hashes.
- D28: stale UI search/subset responses are rejected in the offline deterministic reproduction; browser/live ASF behavior remains unverified.
- G01: durable execution remains unimplemented. The 2026-11-27 Windows probe reported missing service/provisioning dependencies. This application gate is not a prerequisite for a bounded CLI science pilot.
- G02: conservative evidence-ledger core exists and has tests; full geodetic quality product and P1.1 ledger integration remain open.
- G03: preprocessing, ISCE2 and SBAS/MintPy CLI adapters are implemented as of 2026-11-29; native adapter-to-runtime acceptance remains open. PS/StaMPS remain placeholders. A historical native run predating the wrappers does not verify them. Current Git evidence does not establish the installed engines on the owner's machine.
- G04: no portable, independently verified control-data package for the current ZEGV product is present in Git. Historical Kyiv, Calern and Polish controls have separate scopes and limitations; none automatically validates a different AOI or epoch set.
- G05: the 2026-11-27 Windows probe reported unavailable PostgreSQL/PostGIS, S3-compatible storage and local Docker/Podman provisioning. Current deployment availability has not been reverified; this application gate does not block a bounded CLI SBAS pilot.
- G06: immutable accepted geodetic products and verified selected adapters are still prerequisites for AUTO/forecasting. The new SBAS wrapper is not yet science accepted; optional PS/AUTO/forecasting do not block a bounded SBAS diagnostic.
- D19/D20: native SNAP terminal-sample policy and orbit/time-scale provenance remain unverified.

## Operating rules

- Continue local code review, implementation and tests autonomously within this approved objective.
- Preserve existing edits and historical evidence; write new receipts to a fresh dated directory. Portable audit evidence from 2026-11-29 is summarized in `reports/scientific-audit-20261129/validation.json`.
- Do not initiate external control-data requests, transmit AOI coordinates, acquire SAR data, or promote scientific status without the required explicit authorization/evidence.
- When blocked, record the exact missing prerequisite and proceed to the next independent local check.



- Full pytest via `scripts/run_workspace_pytest.py` on 2026-11-27: **687 passed, 5 skipped, 0 failed, 0 errors**. Pinned ASF extras came from the local wheelhouse. The run exposed and verified a fix for propagation of the shared CDSE operation deadline. See `work/review-20261127/pytest-full-summary.json` and `work/review-20261127/pytest-workspace-full-green-check.log`.
- The early 2026-11-27 wheel/coverage install failure was superseded by the successful local PowerShell build and measured coverage recorded above and in `REVIEW_PROGRESS.md`. The tracked `dist/` wheel still differs from current source; do not use it as current-source evidence.
- 2026-11-29 independent source audit on Linux/Python 3.12.14: original snapshot **697 passed, 7 skipped**; patched source **713 passed, 7 skipped**. Native engines, real HDF5 content, GNSS/CR validation and scientific release were not executed. `scientific_readiness=NOT_VALIDATED` is unchanged.
