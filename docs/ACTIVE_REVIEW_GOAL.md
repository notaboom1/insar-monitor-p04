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

- D08-D13: D10 follow-up on 2026-11-27 added tracked-helper verification and deferred imports for six Calern scripts. Compile, import-safe probes and a static regression passed. The required helper is still absent; full pytest temp-fixture validation and clean-checkout helper inventory remain open. Other D08-D13 integration/build/platform gaps remain as listed in `docs/REVIEW_PROGRESS.md`.
- D23: pinned `requests==2.32.5` and `asf-search==10.2.0` were installed from the user-provided local wheelhouse. The full supported pytest suite now passes; wheel build/install smoke and fresh statement coverage remain open.
- D24: synthetic pair-review tests are added; fresh statement coverage is still unavailable. The standard-library trace experiment was inconclusive and does not produce coverage evidence.
- D25: bounded-work guard, deadline, elapsed time, candidate count, and sampled RSS are implemented. Exact peak RSS telemetry and worst-case profiling remain open; maximum allowed synthetic dimensions are rejected before scanning.
- D26: absolute path resolution is implemented and tested with different cwd, spaces and Cyrillic. UNC and real SAFE end-to-end cases remain open.
- D27: hard-coded test count was removed; summary explicitly reports missing immutable test evidence and checks source hashes.
- D28: stale UI search/subset responses are rejected in the offline deterministic reproduction; browser/live ASF behavior remains unverified.
- G01: durable execution requires PostgreSQL/queue services and clients absent from this environment.
- G02: conservative evidence-ledger core exists and has tests; full geodetic quality product and P1.1 ledger integration remain open.
- G03: engine adapters remain unimplemented; ISCE2, MintPy, StaMPS and Dolphin are absent locally.
- G04: independent AOI control data is unavailable. Existing GLSV station series is not AOI deformation truth; the Kyiv municipal control catalog requires an authorized request.
- G05: PostgreSQL/PostGIS and S3-compatible storage are unavailable.
- G06: production PS/SBAS adapters and immutable accepted geodetic products are prerequisites for AUTO/forecasting and remain absent.
- D19/D20: native SNAP terminal-sample policy and orbit/time-scale provenance remain unverified.

## Operating rules

- Continue local code review, implementation and tests autonomously within this approved objective.
- Preserve existing edits and historical evidence; write new receipts to `work/review-20261126/` or `work/review-20261127/`.
- Do not initiate external control-data requests, transmit AOI coordinates, acquire SAR data, or promote scientific status without the required explicit authorization/evidence.
- When blocked, record the exact missing prerequisite and proceed to the next independent local check.



- Full pytest via `scripts/run_workspace_pytest.py` on 2026-11-27: **687 passed, 5 skipped, 0 failed, 0 errors**. Pinned ASF extras came from the local wheelhouse. The run exposed and verified a fix for propagation of the shared CDSE operation deadline. See `work/review-20261127/pytest-full-summary.json` and `work/review-20261127/pytest-workspace-full-green-check.log`.
