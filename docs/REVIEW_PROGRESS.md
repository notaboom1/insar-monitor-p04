# Review progress - InSAR Monitor p04

Date: 2026-11-26. Canonical working copy: `E:\project_insar\workspace\insar_monitor_codex_handoff\insar-monitor-p04`.

This log records the checks and implementation performed in this workspace. Existing user changes were preserved. No changes were committed. Scientific readiness remains `NOT_VALIDATED`; no new SAR data was downloaded during the current 2E-2H work.

## Baseline and scope

- The detailed audit is `reviews/p04_deep_review/AUDIT_UK.md`; source inventory and historical audit artifacts are retained under `reviews/p04_deep_review/` and `work/review-20261124/`.
- The canonical checkout is on `main`, starting commit `00a3efc97de1f90a5fe1a6335faf6197b741ff47`. Existing tracked and untracked user changes were present before this work; they remain in place.
- `.venv312\Scripts\python.exe` is Python 3.12.14. `scripts/run_workspace_pytest.py` selects this checkout's `src` tree.
- Earlier phases 2A-2D addressed CLI/report/artifact, preprocessing and provenance/runtime findings. Their detailed source evidence remains in the review package and working tree. Historical baseline failures are not presented as fresh validation.

## 2E - transfer budgets and atomic publication (D14-D17)

Implemented strict CDSE scene identifiers and orbit bounds; explicit ordered UTC content times; bounded JSON bodies; an overall monotonic deadline; physical HTTP request accounting including retries; disk-space preflight; exclusive `.part` ownership; and atomic no-clobber publication. ASF retry/failure attempts now count toward `max_requests` and `FetchResult.request_count`.

Validation: targeted CDSE, HTTP source, catalogue plan, transfer and SAFE/burst tests: **177 passed, 1 skipped**. Full suite at that point: **640 passed, 14 failed, 5 skipped**. The 14 failures were comparator tests blocked by missing local `requests` / `asf_search` dependencies. No live provider request or SAR download was made.

Receipt: `work/review-20261126/step-2e.json`.

## 2F - phase, time and parent sample contracts (D18-D22)

- Phase residual summaries use a circular mean and explicitly mark degenerate resultants undefined.
- Deburst row mapping requires an explicit terminal-sample policy and records it; native SNAP policy remains unverified.
- Diagnostic time parsing rejects naive timestamps and normalizes explicit-offset timestamps to UTC.
- Reviewed diagnostics use explicit runtime guards instead of `assert` for required checks.
- Parent TIFF comparison validates complex integer I/Q representation, row geometry and byte order. Two cached SAFE TIFF headers passed metadata checks read-only; no extraction or processing occurred.

Validation: phase/deburst/review tests **39 passed**; selected parent comparator tests **8 passed, 26 deselected**. Full suite: **651 passed, 14 failed, 5 skipped**, same missing dependencies. Native SNAP seam policy and historical orbit/time-scale provenance remain blocked.

Receipt: `work/review-20261126/step-2f.json`.

## 2G - bounded work, Windows paths and UI response ownership (D25, D26, D28)

- Amplitude window search estimates element visits before scanning, enforces a default 50-million-visit budget, checks a monotonic deadline, and reports elapsed time, evaluated candidate count and sampled peak RSS.
- The Windows pair-validation wrapper resolves SAFE and plan inputs to absolute paths before changing cwd. Parser validation passed; a synthetic path exercise covered different cwd, spaces and Cyrillic, but no real SAFE wrapper run or UNC case was performed.
- Web catalogue/subset operations use a monotonic generation and bind subset responses to their originating discovery. Stale success/error responses cannot overwrite current UI state. Offline Node VM race reproduction rejects the stale SEARCH_A subset after SEARCH_B.

Validation: amplitude tests **12 passed** after the worst-case budget test; Node syntax check passed; offline race receipt reports `stale_response_rejected: true`; PowerShell parser passed. A wider command including parent comparator tests yielded **38 passed, 14 failed**; all 14 failures are the known missing `requests` / `asf_search` dependencies.

Receipts: `work/review-20261126/step-2g.json`, `work/review-20261126/ui-race-2g.json`.

## 2H - dependencies, review tests and summary evidence (D23, D24, D27)

- D23: `pyproject.toml` and `requirements-dev.txt` declare the diagnostics dependencies, and CI installs the development extras. The active venv lacks `requests` and `asf_search`; clean install and wheel smoke checks were not run because network installation was not attempted.
- D24: preprocessing has existing tests in the 2B suite. Added six synthetic pair-review test cases covering schema-derived states, GNSS-selection exclusion, refusal to promote LOS, and evidence integrity. Combined targeted test command: **28 passed**. No fresh coverage percentage is claimed because `coverage` and `pytest-cov` are absent.
- D27: amplitude summary source has no hard-coded test count; it emits `test_evidence.status=NOT_PROVIDED` with a reason and refuses stale implementation hashes. Historical reports were not rewritten.

Receipt: `work/review-20261126/step-2h.json`.

## Remaining blockers

- D23: install diagnostics dependencies in a supported clean environment and run the complete suite plus wheel smoke test.
- D24: produce fresh measured coverage and bind it to source/test/environment receipts; broaden pair-review boundary tests as required by the audit.
- D25: sampled RSS is available, but resource-policy evidence at worst allowed dimensions and exact peak measurement remain limited.
- D26: UNC and real SAFE wrapper execution remain untested; synthetic different-cwd spaces/Cyrillic path resolution passed.
- D19/D20: native SNAP terminal sample policy and orbit/time-scale provenance remain unverified.
- D01-D28 findings should be considered individually against the audit evidence; this log does not imply every finding or integration gate is closed.
- G01-G06 remain product/integration gates for durable execution, science ledger, PS/SBAS engine adapters, GNSS/datum validation, persistence/publication and AUTO/forecasting. They are not established by passing unit tests.

No live network, SAR acquisition, native engine launch or scientific acceptance occurred during 2E-2I. Continue by resolving the remaining locally actionable blockers and separately planning G01-G06 integrations.


## 2I - resource telemetry and Windows path-resolution exercise (2026-11-26)

- D25 now returns elapsed time, candidate-window count and a best-effort sampled peak RSS value.
  On Windows RSS uses the process working set; on Linux it reads `/proc/self/statm`. RSS is
  sampled every 32 candidate positions, so this is bounded telemetry rather than an exact peak
  sampler. A maximum allowed 255x255 template in a 511x511 search is rejected before candidate
  iteration at the configured 50-million element-visit budget (estimated work exceeds 4 billion).
- D26: PowerShell resolved three synthetic relative input files containing spaces/Cyrillic from a
  different caller directory, then confirmed all remain addressable after changing to project root.
  Receipt: `work/review-20261126/windows-path-2g.json`. This exercises path semantics, not full
  wrapper execution. UNC and real SAFE inputs remain untested.
- Local pip cache inspection found no cached wheels for the missing diagnostics dependencies; no
  network install was attempted.

Validation: amplitude tests **12 passed**; Python compile passed; Node syntax and UI race checks
passed earlier in 2G; PowerShell parser passed. Scientific readiness remains `NOT_VALIDATED`.


## 2J - G02 evidence-ledger core (2026-11-26)

Added a deterministic, read-only ledger evaluator in `src/insar_monitor/quality.py`. It validates
bounded ledger shape, unique gate IDs and declared dispositions; checks evidence-root confinement,
symlink absence, byte counts and SHA-256; requires observation, uncertainty scope and limitations;
and blocks declared PASS when evidence is missing/stale or required held-out evidence is absent.
NOT_APPLICABLE requires a recorded reason. Evidence lists are bounded. The output always carries
`scientific_readiness=NOT_VALIDATED`; a gate PASS is explicitly not scientific acceptance.

Validation: `tests/test_quality_ledger.py` plus `tests/test_pair_review.py`: **16 passed**. Python
compile passed. This is the ledger/evidence-checking core only. It does not compute coherence,
coverage, unwrapping closure, covariance, geodetic uncertainty, or hotspot decisions, and is not
integrated with `check_p11_closeout.py` or persistent product storage. Therefore G02/P2.2 remains
open.

Receipt: `work/review-20261126/g02-ledger-core.json`.

The combined 2F/2G/G02 regression selection (`test_quality_ledger`, `test_pair_review`,
`test_amplitude_diagnostics`, `test_review_2b`, phase/deburst diagnostics and `test_review_2f`)
passed **78 tests**. `git diff --check` passed; only pre-existing line-ending warnings were emitted.

## G01 environment probe (2026-11-26)

The active environment has no psycopg/psycopg2, Celery, SQLAlchemy, Redis client, Docker, psql,
PostgreSQL server or redis-server. Therefore a durable PostgreSQL lease/restart test cannot be run
here. I did not add an in-memory substitute, because it would not satisfy the approved durability
contract. Receipt: `work/review-20261126/g01-prerequisites.json`.

## Remaining G01-G06 gate probe (2026-11-26)

- G01: no PostgreSQL/Celery/Redis/Docker stack or client libraries are installed; durability and
  restart behavior cannot be tested here.
- G02: evidence-ledger core exists, but it is not the complete geodetic quality product and is not
  integrated with the P1.1 closeout ledger.
- G03: ISCE2, MintPy, StaMPS, Dolphin and their Python modules are absent from the active venv;
  no engine acceptance run was attempted.
- G04: local GLSV daily station evidence is a regional reference time series, not independent
  deformation truth at the AOI. The municipal control catalog requires an authorized request; no
  request or AOI transmission was made.
- G05: PostgreSQL/PostGIS and an S3-compatible store are unavailable; production identity/secrets
  are also not configured.
- G06: the production PS/SBAS adapters and immutable, geodetically accepted input products that
  AUTO/forecasting depend on do not exist in this checkout.

No external request or scientific readiness promotion occurred. Machine-readable inventory:
`work/review-20261126/remaining-gates.json`.

## D23/D24 follow-up probes (2026-11-26)

- Offline wheel smoke was attempted in an isolated `work/review-20261126/wheel-smoke` directory.
  The active venv lacks setuptools; system Python has setuptools 65.5.0 while `pyproject.toml`
  requires at least 68. pip also could not create its build tracker in the managed temp directory.
  Build stopped before backend execution; no wheel was produced and no network was used.
- A stdlib `trace` run around pytest was inconclusive: tests emitted errors under tracing and the
  process stalled before a coverage summary. The process was stopped; no coverage number is claimed.

Receipt: `work/review-20261126/d23-d24-local-probes.json`.

## D08-D13 status reconciliation (2026-11-26)

- D08: `source_identity(root)` includes recursive package files, Python scripts and `pyproject.toml`; added regression coverage proving script/config changes alter its hash and wrong checkout roots are rejected. **Partial:** current run receipts do not universally bind Git commit/dirty diff, wheel/build identity and engine digest.
- D09: stale tracked wheel remains removed; a new wheel could not be built because the active environment has no setuptools >=68 and no offline wheel cache. Source/install equivalence remains open.
- D10 (updated 2026-11-27): `require_tracked_helper` now checks Git index membership, rejects symlink path components, and fails closed when Git verification cannot run. Six Calern diagnostics defer loading the ignored helper until `main()` and only through that verifier. The helper is absent, so those historical diagnostics stay blocked. Compile and safe-import probes passed; the static regression passed (1 test). Filesystem tests ran successfully through `scripts/run_workspace_pytest.py`; the standard system-Temp path remains ACL-blocked. Clean-checkout helper inventory remains open. Receipt: `work/review-20261127/d10-follow-up.json`.
- D11: Windows process-tree ownership is implemented through Job Objects and exact-PID fallback. The local Windows fault tests passed. POSIX process-group behavior remains untested on this host.
- D12: the reviewed ESD runner uses an attempt-owned SNAP home, verifies fresh sidecars, and binds them to the graph hash. Static/source tests pass; native SNAP rerun and concurrent-run proof remain open.
- D13: explicit local asset import copies source bytes into a content-keyed cache, rejects symlinks/unexpected files, verifies source/payload hashes and writes a completion receipt. `test_burst_assets.py` passed in the targeted run; no new asset import was performed.

Targeted validation: `test_provenance_identity.py`, `test_review_2c.py`, `test_review_2d.py`, and `test_burst_assets.py`: **19 passed**. Receipt: `work/review-20261126/d08-d13-reconciliation.json`.


## D10 follow-up (2026-11-27)

Six scripts that previously imported `run_calern_tops_deramp.py` from ignored `work/` now load it only inside `main()` after Git tracking and path checks. The required helper is absent, so execution stops with an explicit blocked diagnostic. `compileall`, six import-safe probes, one static pytest regression, and `git diff --check` passed. The ordinary pytest Temp path is ACL-blocked, but the workspace runner successfully ran filesystem tests; see the full-suite follow-up below.

Receipt: `work/review-20261127/d10-follow-up.json`. Scientific readiness remains `NOT_VALIDATED`.


## Full pytest follow-up (2026-11-27)

Ran the complete suite through `scripts/run_workspace_pytest.py`, which places `tmp_path` fixtures under the repository's `work/` directory. Result: **673 passed, 5 skipped, 14 failed, 0 errors** (94.76 s). This eliminated the earlier 301 setup errors caused by the system Temp ACL. The remaining 14 are all `ModuleNotFoundError` failures for `requests` and `asf_search` in `tests/test_parent_slc_burst_compare.py`; there are no assertion failures in this run.

Pip was allowed to use the declared index after overriding `PIP_NO_INDEX=1`, but the configured proxy refused connections (`WinError 10061`), so the pinned diagnostic dependencies could not be installed. As a diagnostic only, the ASF test module was run under local Python 3.14 with `requests 2.34.2` and `asf_search 14.0.3`: **34 passed**. This does not substitute for the pinned `.venv312` profile.

The stale placeholder-only assertion for the partial `quality.py` ledger core was fixed in `tests/test_handoff.py`; focused rerun: **28 passed, 6 deselected**.

Full-run log: `work/review-20261127/pytest-workspace-full.log`. Machine summary: `work/review-20261127/pytest-full-summary.json`. Scientific readiness remains `NOT_VALIDATED`.

## Full pytest green run (2026-11-27)

The user provided a local wheelhouse, allowing installation of the pinned `requests==2.32.5` and `asf-search==10.2.0` dependencies (and their dependencies) into `.venv312` without package-index access. The complete suite then exposed a CDSE deadline propagation bug: `download_orbit_pair()` was converting the operation-wide `CDSE_DEADLINE_EXCEEDED` into an item-level failure. The handler now propagates that global deadline error while retaining per-item handling for ordinary burst failures.

Final validation through `scripts/run_workspace_pytest.py -q --tb=short`: **687 passed, 5 skipped, 0 failed, 0 errors** (89.71 s). The targeted regression also passed. Full-run log: `work/review-20261127/pytest-workspace-full-green-check.log`; machine summary: `work/review-20261127/pytest-full-summary.json`. Scientific readiness remains `NOT_VALIDATED`; D23 wheel smoke and coverage evidence and the G01-G06 integration gates remain open.

## Wheel, coverage and integration gate follow-up (2026-11-27)

- Wheel smoke ultimately passed from an isolated copy of `pyproject.toml`, `README.md` and `src` staged under `E:\wheelhouse\_insar-wheel-smoke`, avoiding writes to the checkout's existing `build/` and `dist/`. The wheel `insar_monitor-0.3.0-py3-none-any.whl` (177,143 bytes; SHA-256 `296f1300ab661711642c8606c8c731fe236ee47f9fabc5f8187a4d8337ccd9ce`) installed into a clean Python 3.12.14 venv with `--no-deps`; both import and distribution metadata reported version 0.3.0. Earlier attempts from the managed execution shell remain blocked by its temp-directory ACL, so the successful build/install was run in the user's local PowerShell.
- The first coverage wheel was `cp311` and incompatible with the Python 3.12 test venv. A compatible `coverage-7.17.5-cp312-cp312-win_amd64.whl` was then supplied; `coverage==7.17.5` and `pytest-cov==7.1.0` installed offline. Full-suite measured statement coverage: **86.45%** (4,990 of 5,772 statements covered; 782 missed across 71 files). The coverage run passed **687 tests, 5 skipped, 0 failed** in 100.71 s. JSON: `work/review-20261127/coverage-full.json`; log: `work/review-20261127/pytest-workspace-full-coverage.log`. The earlier stdlib trace experiment remains inconclusive and is superseded by this measured run.
- Fresh local G01-G06 prerequisite probe: G01 lacks PostgreSQL/psycopg, Celery/Redis and Docker/Podman; G02 remains a partial ledger core; G03 lacks ISCE2, MintPy, StaMPS and Dolphin engines/adapters; G04 lacks independent AOI deformation control data (GLSV is not AOI truth); G05 lacks PostgreSQL/PostGIS and S3-compatible storage; G06 lacks production PS/SBAS adapters and immutable accepted geodetic products. Thus no integration or geodetic gate can be closed from this machine's current evidence. No external request, SAR download or scientific readiness promotion occurred.

Detailed command outcomes and limits: `work/review-20261127/review-gates-and-tooling.json`. Scientific readiness remains `NOT_VALIDATED`.

## Multi-burst offline regression follow-up (2026-11-29)

- Fixed two restart/resume tests to use pytest 	mp_path, avoiding writes to protected repository work/. P1.1 targeted offline regression: **131 passed, 1 skipped, 0 failed**. Exact command and scope: work/review-20261129/p11-multiburst-offline-regression.json.
- This closes the local test ACL regression only. P1.1 stays open pending real processor continuity/cross-slice, parent-SLC equality, exact AOI support and downstream processor/ESD evidence. Scientific readiness remains NOT_VALIDATED.

## SAR input contract regression follow-up (2026-11-29)

- 	ests/test_review_2b.py: **11 passed**. The P1.2 validator binds the request to the selected plan and checks asset size/SHA-256, orbit interval coverage, DEM and mask GeoTIFF CRS/grid/NoData, burst layout and declared master ranking. Evidence: work/review-20261129/p12-input-contract-regression.json.
- P1.2 remains open until the verified manifest is exercised end-to-end in a pinned native runtime. No scientific validation or readiness promotion occurred.

## ISCE2 adapter implementation and historical output audit (2026-11-29)

- Added the fail-closed isce2-stack CLI for a P1.2 manifest, one assembled SAFE per epoch, orbit/AUX/ISCE DEM paths and AOI bbox. It runs stackSentinel.py and numbered run files sequentially with a deadline and retained log, then checks the output structure. The API path remains inactive.
- The read-only audit of the existing native ZEGV run found 17 SAFE inputs, 16 numbered stages, and 31 IFG pairs. All 31 pairs contain the 4 required non-empty products (124/124); the plan contains overlap/misregistration stages and the run has 1,890 non-empty ESD files. This historical run predates the new P04 adapter; it does not prove the adapter-to-runtime handoff. See work/review-20261129/p13-existing-stack-structural-audit.json.
- Regression coverage includes command construction, wrong engine/workflow rejection, SAFE count/date matching, run-file ordering, incomplete outputs, and the execution record. Full P04 suite: **693 passed, 5 skipped, 0 failed**. Details: work/review-20261129/p13-isce2-adapter-offline.json.
- P1.3 remains open until the new CLI runs in a pinned runtime and observes/records the actual engine identity. P1.4 SBAS/MintPy is still unimplemented; scientific readiness remains NOT_VALIDATED.


## SBAS/MintPy adapter implementation (2026-11-29)

- Added `prepare-sbas-network` and `run-mintpy-sbas` CLI paths. SBAS preflight binds measured baseline edges to the exact completed ISCE2 IFG pair set, applies explicit thresholds, and requires a connected graph with a cycle. MintPy template generation binds every graph edge to the corresponding IFG date pair and uses ISCE2 merged geometry paths.
- Added offline contract checks. Five direct checks and CLI help pass. Pytest could not run because the managed Windows ACL denies pytest access to its temporary directories; this is recorded as blocked, not passed. Evidence: `work/review-20261129/p14-sbas-mintpy-offline.json`.
- P1.4 remains open until both adapters run in the pinned native Linux runtime and MintPy HDF5 contents plus scientific coherence/closure/reference-point results are checked. Scientific readiness remains `NOT_VALIDATED`.

- Real historical ZEGV stack preflight: 17 SAFE dates, 31/31 IFG pairs, connected graph with 15 independent cycles. Pair Bperp was derived from the 16 ISCE2 per-acquisition average Bperp files against common reference date 2025-10-10; maximum derived absolute pair baseline is 261.48 m and the explicit pilot screen was 300 m. MintPy metadata, baseline folder, and five merged geometry rasters were found and passed non-empty-file checks; this is structural evidence only. Evidence: `work/review-20261129/p14-zegv-real-stack/sbas-network.json`.

## Scientific validation source audit (2026-11-29)

Audited base commit `b0451326f56f55b766a503870244790ea002cb5e` from a separate Linux/Python 3.12.14 checkout. This is a source/offline audit; the historical Windows `work/` products were not available or rerun.

- Fixed the native ISCE2 reference argument (`YYYYMMDD`, previously an ISO date) and MintPy loaded-stack location (`inputs/ifgramStack.h5`). Contracts were checked against pinned official upstream source.
- Hardened the evidence ledger against source evidence reused as holdout, nonboolean holdout requirements, and blank not-applicable reasons. Distinct file bytes still do not prove independent observations. Scientific readiness remains `NOT_VALIDATED`.
- Original HEAD full suite: **697 passed, 7 skipped**. Patched focused suite: **38 passed**. The same focused checks on original source produced **19 failed, 19 passed**, demonstrating the corrected defects. Patched full suite: **713 passed, 7 skipped, 0 failed, 0 errors**. The seven skips are two opt-in live ASF tests, four Windows-specific tests, and one optional-lxml module collection skip.
- `scripts/check_project.py` and `git diff --check` passed. An isolated wheel build and installed-target import/CLI smoke passed; all 77 package source/assets matched patched source bytes. This used audit-venv dependencies, not a fresh native processor environment. Historical `dist/` was preserved.
- Current-state documentation now distinguishes existing CLI adapters from missing native integration and full science acceptance. Original historical reports remain intact.
- Open: native SLC/VRT output contract, actual launch-time input/engine binding, process-tree supervision/log caps, semantic HDF5 validation, portable historical evidence, and scoped independent geodetic validation.

Details: `docs/SCIENTIFIC_VALIDATION_AUDIT_20261129_UK.md`. Next steps: `docs/CODEX_SCIENTIFIC_VALIDATION_NEXT_UK.txt`. Portable receipts and evidence hashes: `reports/scientific-audit-20261129/validation.json`; full test logs/XML are included in the audit handoff package. No SAR data was downloaded, no native processing ran, and no scientific gate was promoted. Remote connection was read-only; changes were prepared as local commits and patch files.

## Scientific audit follow-up: checkout and ZEGV input inventory (2026-11-29)

- Applied the four audit mailbox commits on `codex/scientific-audit-20261129`, starting from the clean `b0451326f56f55b766a503870244790ea002cb5e` checkout. Current Python is `.venv312/Scripts/python.exe` (3.12.14); with `PYTHONPATH=src`, `insar_monitor.__file__` resolves inside this checkout. The venv has neither the `isce` nor `mintpy` module. `stackSentinel.py` and `smallbaselineApp.py` are not on PATH. `wsl.exe --list --quiet` is blocked by `Wsl/EnumerateDistros/Service/E_ACCESSDENIED`.
- Local pytest was attempted against the corrected checkout. The focused and full invocations fail during pytest `tmp_path` setup with `PermissionError [WinError 5]` at `os.scandir()` of the managed temporary root; pytest then hits the same ACL error during cleanup. The managed environment produced no valid test count, so these attempts are recorded as BLOCKED, not as code failures or passes. The original Linux/Python evidence remains historical and is not a fresh run here.
- The portable inventory reports 17 SAFE entries, 17 EOFs, 31 IFG pairs and 124/124 non-empty required IFG rasters. SHA-256 and sizes are recorded for accessible EOF sources, all required IFG rasters (2,593,899,084 bytes), 289 configuration files, 17 run scripts, baselines, audit receipts and source files. The 1,890 ESD files total 3,663,639,045 bytes; their per-file content hashes were not computed in this bounded inventory.
- SAFE entries are LxSymlinks to `/home/not_a_boom/insar-data-e/...`; those bytes and the staged DEM target under `/home/not_a_boom/insar-zegv-2025-01/...` cannot be read through this runner, so their SHA-256 values are absent. Request/selected-plan/P1.2 preparation manifest and launch receipt were not found at the candidate paths recorded in the inventory. The mapped 17 EOF sources were hashed, but that alone does not establish full input lineage.
- The selected SBAS IFG VRTs have 155 source references with no missing targets. The broader run contains 1,502 VRTs and 1,717 references; 206 are unresolved, including staged SAFE dependencies. The merged-SLC chain has 17 VRT products and three unresolved references into the 2025-10-10 reference SAFE. These are dependency/inventory findings, not phase or science QA. Historical product XML says ISCE2 `Release: 2.6.5, svn-, 20260630`; this does not identify the currently installed runtime. MintPy was not run.

Versioned inventory: `reports/scientific-audit-20261129/zegv-stack-inventory.json` (SHA-256 `b5d3cb712184420e982eb7ca7da32293f2710bd5dd874ec2181bb0cf3729e159`); generator: `scripts/inventory_zegv_stack.py`. Scientific readiness remains `NOT_VALIDATED`.

## ISCE2/MintPy launch binding and process supervision (2026-11-29)

- Added create-only, 15-minute launch receipts with rechecks immediately before launch. ISCE2 receipts bind the canonical preparation manifest, assembled SAFE trees, orbit/AUX trees, DEM and XML sidecar, runner, command parameters, resolved entrypoint bytes/version-probe outcome, selected runtime environment, and the manifest build digest. MintPy receipts bind the network report, generated template, every graph-pair unwrapped/coherence/connected-component file, geometry, baselines, executable, and reference/swath parameters. The declared engine build digest must match `INSAR_ENGINE_BUILD_DIGEST`; MintPy takes the declared digest as `--engine-build-digest`.
- ISCE2 and MintPy commands now use bounded process-tree supervision with timeout/cancellation, full-stream SHA-256, per-command capped logs, and create-only success/failure/cancellation execution records. The ISCE2 SLC contract now reads `merged/SLC`, checks the XML sidecar, recursively resolves VRT targets, and rejects missing sources and cycles. These checks are structural and do not establish phase or deformation accuracy.
- Targeted adapter/supervisor suite: **25 passed, 2 skipped**. Full local offline suite through `scripts/run_workspace_pytest.py`: **725 passed, 7 skipped, 0 failed, 0 errors**. `scripts/check_project.py`, Python compilation, CLI help, and `git diff --check` passed. Platform-specific POSIX `/proc` descendant and symlink tests are skipped on this Windows runner.
- Native integration remains BLOCKED: `isce` and `mintpy` imports are absent; `stackSentinel.py` and `smallbaselineApp.py` are not on PATH; WSL enumeration returns `Wsl/EnumerateDistros/Service/E_ACCESSDENIED`; `INSAR_ENGINE_BUILD_DIGEST` is unset. The 17 staged SAFE links resolve to unavailable `/home/not_a_boom/insar-data-e/...` targets, including the 2025-09-28 `manifest.safe`, and DEM data/XML/VRT targets under `/home/not_a_boom/insar-zegv-2025-01/dem` cannot be read. The existing IFGs are historical outputs and do not provide a new adapter execution receipt.
- No native processing or SAR download was run. The engine build digest is captured from the pinned runtime wrapper and is not independently recomputed from container layers/shared libraries by this adapter. Scientific readiness remains `NOT_VALIDATED`.

Machine-readable review: `reports/scientific-audit-20261129/adapter-launch-contract-review.json`.

## Scoped geodetic validation protocol (CODEX_NEXT step 3, 2026-11-29)

- Added a reviewer-facing draft for the historical S1A descending IW3/VV stack: 17 acquisitions (2025-09-28–2026-05-14), 31 network pairs, and baseline reference date 2025-10-10. The baseline reference is not assumed to be the MintPy temporal zero. AOI/mask, accepted targets, reference pixel, phase-to-displacement sign, estimator configuration, complete uncertainty model, and numeric acceptance thresholds remain unset.
- Defined independent observation identifiers, station/time-block split rules, pre-control freeze requirements, GNSS ENU-to-date-specific-LOS projection requirements, ARP-to-target tie evidence, and PASS/FAIL/INCONCLUSIVE/BLOCKED meanings. No SAR branch, phase cycle, reference, mask, or threshold may be tuned using control GNSS.
- Audited historical TENV3 projection and follow-on records. Its 16-date blind projection reports no SAR values read, but downstream frozen SAR/GNSS comparisons exist; the evidence also lacks cross-time covariance, surveyed phase-center ties, and several uncertainty terms. ZEGV/CBW1 therefore remain historical candidates and are not admitted as an untouched holdout.
- No classifier/evaluator or native processing ran. JSON parsing and SHA-256 cross-checks for four current inventory inputs and five historical source receipts passed. This is protocol/evidence provenance checking only, not a scientific result.
- Concrete blockers are itemized in `reports/scientific-audit-20261129/scoped-geodetic-protocol-review.json`; the human-readable draft is `docs/SCOPED_GEODETIC_VALIDATION_PROTOCOL_20261129_UK.md`. Scientific readiness remains `NOT_VALIDATED`.

## MintPy HDF5 semantic validator (CODEX_NEXT step 4, 2026-11-29)

- Added `src/insar_monitor/processing/hdf5_validation.py::validate_mintpy_hdf5_products`. It checks required MintPy datasets and dtypes, exact dates/pairs, shared grid/CRS/reference metadata, units, LOS geometry, masks/NoData and finite support, connected-component support, current product byte hashes against the execution record, and the create-only launch receipt chain. Large arrays are read in bounded tiles.
- Added descriptive coherence and per-pixel temporal phase-closure diagnostics across deterministic fundamental loops. The report does not apply thresholds or infer scientific PASS from graph cycles; `scientific_readiness` stays `NOT_VALIDATED`. `verify_mintpy_outputs` now includes `inputs/geometryRadar.h5` in the required/hash set, while semantic validation remains an explicit later admission step.
- Added optional `hdf5` extra and the same pinned `h5py==3.15.1` to the test extra. Current `.venv312` has no `h5py` and its local pip cache has no wheel. Thus 11 targeted tests pass and 2 HDF5 file-based tests skip. The full offline suite passes **728 passed, 9 skipped, 0 failed**; the two new HDF5 integration cases are among the skips. Python compilation passes.
- `scripts/check_project.py` is BLOCKED solely because it requires installed `h5py==3.15.1` and observes `MISSING`. The current `work/review-20261129/p14-zegv-real-stack` directory contains only acquisition/baseline/network JSON; all six MintPy HDF5 products, `mintpy-execution-record.json`, and the launch receipt are absent. The direct validator probe therefore returns `BLOCKED` with no product hashes. No native engine or scientific evaluator ran.
- Full blockers and exact outcomes: `reports/scientific-audit-20261129/hdf5-semantic-validator-review.json`. Scientific readiness remains `NOT_VALIDATED`.

## Bounded native pilot gate (CODEX_NEXT step 5, 2026-11-29)

- No pilot was launched. The current P14 network report is explicitly preflight-only; it supplies 17 candidate dates and 31 historical pairs but no canonical preparation manifest, selected pilot pair, exact AOI/mask, MintPy outputs or new execution receipt.
- The local runtime still lacks ISCE2/MintPy imports and entrypoints; `INSAR_ENGINE_BUILD_DIGEST` is unset and WSL enumeration is access denied. SAFE/DEM source bytes are inaccessible LxSymlink targets. `h5py==3.15.1` is also missing for semantic output validation.
- The process supervisor enforces process-tree timeout/cancellation and bounded logs; this checkout has no CPU, memory or disk quota enforcement for a native pilot. CPU/RAM/wall-time/disk limits therefore remain unset and unproven. I did not choose arbitrary pilot limits or a substitute AOI/pair.
- The exact blockers and candidate inventory are recorded in `reports/scientific-audit-20261129/bounded-native-pilot-review.json`. No SAR data was downloaded and no engine ran; scientific readiness remains `NOT_VALIDATED`.

## GNSS ENU to date-specific LOS contract (CODEX_NEXT step 6, 2026-11-29)

- Added `src/insar_monitor/geodesy/los_validation.py::validate_gnss_enu_los_scope`. It requires actual per-acquisition ground-to-satellite LOS vectors; UTC epoch matching evidence; explicit horizontal/vertical frame, coordinate epoch and units; a surveyed, stable ARP-to-reflector tie with covariance; independent control IDs disjoint from fitted controls; and a full joint covariance over date-specific ENU deltas, the tie and LOS vectors. Cross-date/cross-source terms are accepted and never inferred as independent.
- The first-order covariance propagation is explicitly scoped. Missing tie/controls or other required provenance returns `BLOCKED`; an evidenced ambiguous phase branch returns `INCONCLUSIVE` without residual-based correction; complete inputs return only `READY_FOR_SCOPED_EVALUATOR`. Every disposition keeps scientific readiness `NOT_VALIDATED`.
- Compilation and focused synthetic contract tests passed: **27 passed** across the new validator and existing LOS geometry tests. Full offline suite: **736 passed, 9 skipped, 0 failed**. Synthetic arrays are tests only and are not observational evidence.
- `scripts/check_project.py` remains BLOCKED because the environment is missing the declared `h5py==3.15.1` dependency; no package was installed. `compileall` and `git diff --check` passed.
- Current evidence remains blocked: the historical TENV3 blind projection has 16 common dates but later SAR/GNSS comparisons exist; prior-use split is unproven; there is no admitted surveyed target tie or full cross-epoch/tie/LOS covariance. The current P14 folder contains only acquisitions, pair-baselines and SBAS network JSON; no MintPy outputs or execution receipt. The exact evidence and blockers are in `reports/scientific-audit-20261129/gnss-enu-los-contract-review.json`.
- No real projection, phase-branch adjudication, scoped evaluator, or native processor ran. Scientific readiness remains `NOT_VALIDATED`.

## Scoped science admission (CODEX_NEXT step 7, 2026-11-29)

- Added `quality_admission.assess_scoped_science_admission`, a separate narrow P2.2 module that keeps execution, software identity, HDF5 structure/lineage, evidence-ledger status and scientific decision separate. A readiness promotion requires an exact current frozen-scope hash, current execution and launch receipt chain, current MintPy product hashes, verified evidence ledger, disjoint frozen fit/validation IDs, prior-use/freeze audit, approved threshold-policy hash, resolved phase branch, required uncertainty coverage and an evaluator receipt whose metrics satisfy the approved limits. The full `quality.py` P2.2 module remains an honest TODO placeholder.
- Added CLI `assess-science-readiness` to run HDF5 validation and compare it with the ledger/evaluator receipt; added read-only API `GET /v1/science/readiness`. API processing remains disabled with HTTP 501. Ordinary native output/structural validation remains diagnostic and `NOT_VALIDATED`.
- Added the receipt contract in `docs/SCOPED_EVALUATOR_RECEIPT_SCHEMA_UK.md`; HDF5 validation reports now bind the canonical expected-scope SHA-256.
- Targeted workspace-local suite: **48 passed, 2 skipped, 0 failed**; focused handoff/API/CLI/HDF5 subset after preserving the `quality.py` TODO boundary: **82 passed, 2 skipped**. Full offline suite: **743 passed, 9 skipped, 0 failed**. Fixtures are synthetic software tests only. The actual ZEGV CLI assessment returned `BLOCKED` with exit 0; that exit means the diagnostic report was written and is not a science result. Exact assessment: `reports/scientific-audit-20261129/scoped-science-admission-review-final.json`.
- `scripts/check_project.py` remains BLOCKED solely because `h5py==3.15.1` is missing. `compileall` and `git diff --check` passed. The existing `quality.py` remains `IMPLEMENTED=False`; only the separately named admission helper is implemented.
- Concrete blockers: the draft scope lacks dates/pairs/grid/reference/mask and frozen independent IDs; current P14 directory has no MintPy HDF5 products or execution record; `h5py==3.15.1` is missing; ledger/evaluator receipt and approved numeric thresholds are absent; no fresh prior-use-audited holdout, surveyed target tie, or complete uncertainty evidence exists. No scientific PASS was issued; readiness remains `NOT_VALIDATED`.

## Реальна SWEPOS-пара: deadline у геометричних ітераціях (2026-12-09)

- Після зависання реальної пари 2024-05-04 → 2024-06-09 на 1504/1519 рядках додано cooperative cancellation checks між ітераціями `geo2rdr` і `rdr2geo`, а callback deadline передано до викликів geometry/coregistration, focus, stack і mosaic. Алгоритмічні формули не змінювалися.
- Повторний прогін пари з 5400-секундною межею завершився зі статусом `COMPLETED` за 1173.141 с; усі 1519 рядків оброблено. Mosaic на сітці 248×248 має 60,953/61,504 валідних пікселів (99.10%). Повторний прогін відбувся після loop-check у геометричних розв’язувачах, але до завершального прокидання callback через усі додаткові callsites; фінальний wiring перевірено regression та integration тестами. Тому маніфест цього real run не є fingerprint точного фінального working tree.
- SNAP 13 порівняння на 60,953 спільних пікселях: Pearson `r=0.7191`, Spearman `rho=0.6748`, медіанна абсолютна різниця когерентності `0.03935`, RMSE `0.06187`. SNAP та рушій використали ідентичні EOF payloads за SHA-256. Це порівняння когерентності, не визначення точності одного рушія.
- Повний pytest прогін: **2038 passed, 22 skipped, 7 failed**; усі сім падінь — `FileNotFoundError` під час створення синтетичних SAFE у вкладених Windows temp-шляхах. Ті самі сім cases повторно пройшли з коротким temp-root: **7 passed за 101.96 с**. Сфокусовані geometry/coregistration та mosaic перевірки також пройшли. `scripts/check_project.py --report work/project-check-deadlinefix-20261209.json`: **PASSED**, Python 3.12.16, 329 файлів скомпільовано, 198 шляхів маніфесту перевірено; `git diff --check` без помилок.
- Рівень наукової готовності лишається `NOT_VALIDATED`/`NOT_QUALIFIED`, acceptance `false`: цей прогін не перевіряє фазову неперервність, ESD, розгортання фази, деформацію чи узгодження з GNSS. Існуючий SWEPOS report за 2026-12-08 окремо документує пошук за точками та burst metadata для 30 дат; поточний pair run не є повторною перевіркою пошуку каталогу.

## SWEPOS: 10 епох, 9 суміжних real-data пар (2026-12-09)

- Усі 9 native pair runs, 9 common-grid mosaics і 9 SNAP coherence comparisons завершені на одному engine fingerprint 5f4d84eb8c875b4ed20233e9902a950c00694ba351cb510c2bb47b57fb23ba46; кожен manifest має статус COMPLETED. Перші чотири пари повторені на фінальному коді; для кожної всі 20 масивів мозаїки SHA-256 тотожні попередньому запуску.
- Native час 18.63-20.09 min (середнє 19.28 min); mosaic coverage 98.77-99.36%; увесь валідний native support кожної пари покритий finite positive SNAP coherence.
- Pearson r 0.671-0.757; Spearman rho 0.645-0.725; median absolute difference 0.0393-0.0482; RMSE 0.0613-0.0748.
- Таблиця: [REAL_DATA_VALIDATION_UK.md](../reports/swepos-real-data-20261209/REAL_DATA_VALIDATION_UK.md); machine-readable summary збережений у validation_runtime на E:.
- Межі: один попередньо вибраний burst per SAFE, geometry-only та coherence. Multi-burst/ESD, phase, unwrapping, displacement та GNSS ще не валідовані. Наукова готовність NOT_VALIDATED/NOT_QUALIFIED, acceptance false.

## SWEPOS: ESD та tiled unwrapping — продовження (2026-12-10)

- SNAP 13 ESD та native fit перевірені на чотирьох реальних двоберстових парах. Native ESD жодного разу не пройшов: чотири однозначні fit-и завершилися `ESD_INCOHERENT` (resultant 0.0036–0.0881); ще два прогони правильно зупинилися на alias-bound. На найкращій за звичайною когерентністю парі 2024-08-20→2024-10-07 поріг native coherence 0.4 дозволив однозначний fit, але resultant лишився 0.0881. SNAP block shifts мають помітний розкид; пріори були лише діагностичними.
- `tests/test_esd.py`: **27 passed, 8 subtests passed**. Конкретний дефект у ESD-коді не встановлено, тому engine-код не змінювався; низькі resultant-и залишилися fail-closed.
- `icu_tiled` виконано на збереженому geometry-only one-burst IFG: 35,820 розгорнутих із 550,893 пікселів з coherence ≥0.3 (6.50%), 1,722 компоненти та 9,474 residues. Rewrap максимум 4.22×10⁻⁷ rad та внутрішні tile-edge перевірки пройшли; низьке покриття не є науковим прийманням і цей прогін не містить ESD.
- Деталі й manifests: [ESD_UNWRAP_FOLLOWUP_20261210_UK.md](../reports/swepos-real-data-20261209/ESD_UNWRAP_FOLLOWUP_20261210_UK.md). Наступний обов'язковий крок — коротший часовий baseline із надійною когерентністю в перекритті сусідніх burst-ів, потім повний native ESD→unwrap і незалежна фазова перевірка. PS-InSAR поки не приймати; scientific readiness лишається NOT_VALIDATED.
