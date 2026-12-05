# V2 — Product-bound comparison runner

## Implemented contract

- Request schema: `insar-comparison-request/1`.
- Report schema: `insar-comparison-report/1`.
- Python entry point: `insar_monitor.comparison.run_comparison_request(request_path, report_directory)`.
- Canonical reports are content-addressed by SHA-256, written create-only, and verified by `read_comparison_report`. PASS, FAIL and BLOCKED remain inspectable.
- Every report keeps `scientific_readiness=NOT_VALIDATED` and `scientific_acceptance=false`.

## Supported profiles

### `PS_PRODUCT_NUMERICAL/1`

The candidate is pinned to a completed local PS job by job ID and product index. Its exact inventory binds the job record/result, pipeline receipt, final HDF5, engine receipt, geometry/time contract, measured geometry assets, source input hash, and engine identity. The reference is a canonical PS result with an `insar-independent-ps-reference/1` receipt binding its result, geometry, source hash, engine, and upstream provenance.

The frozen observation plan selects exact signed-int64 point IDs, a common spatial anchor, and a reference date. Admission requires matching grid IDs/descriptors, exact UTC instants, final `mm` / `mm/year` units, LOS sign, component datum, and identical metric/geographic coordinates for selected points. Threshold freeze time must precede candidate job submission. The existing `psinsar.validation.compare_results` supplies support, exclusions, bias, RMSE, maximum errors, and decision after explicit spatial-anchor and temporal-reference rebasing.

### `SBAS_PRODUCT_NUMERICAL/1`

The candidate is a hash-verified completed native SBAS product. A native job product or the versioned external MintPy adapter may provide the reference. The frozen plan binds the exact grid ID, raster pixel selection, common reference pixel, and reference date. Admission checks the job inventory, final `native_sbas.h5`, `run.json`, embedded and sidecar geometry/time contracts, geometry assets, exact UTC axis, units, LOS sign, component datum, and engine fingerprint.

The comparator reads only the frozen pixels. It rebases both time series to the same pixel and exact acquisition epoch, then reports coverage/exclusions plus bias, RMSE, and maximum absolute error for displacement and velocity. Pixels without valid status and finite values are excluded and listed. The declared minimum common-pixel count must pass before a numerical decision is possible. This is a final-product comparison; the existing kernel benchmark is not used as a substitute.

The bounded comparison input is limited to 5,000,000 selected-pixel × epoch values, in addition to the request and product byte limits.

Native SBAS run receipts bind a canonical SHA-256 fingerprint over the workflow, input reader, dense/sparse solvers, correction code, and NumPy/SciPy/h5py runtime versions. The HDF5 product repeats the fingerprint, and the product verifier checks both values. V2 blocks older products that lack this identity.

The `insar-mintpy-sbas-reference/1` adapter verifies MintPy `timeseries.h5`, `velocity.h5`, `maskTempCoh.h5`, geometry/time contract, local engine artifact, source/config hashes, and a receipt that binds them together. It reads exact UTC instants from the explicit geometry/time contract; missing units, LOS sign, datum, masks, reference or dates block admission. Receipt verification is a local hash check, not an upstream signature.

### `GNSS_RELATIVE_LOS/1`

This profile delegates numerical and geodetic evaluation to `quality.load_and_assess_quality` and preserves its selected support, statistics, exclusions, scope, and reason codes. Existing `insar-relative-los/1` documents can still be assessed by the quality evaluator, but V2 withholds any non-BLOCKED result when the verified engine hash is absent.

For V2 admission, the new `insar-relative-los/2` SAR document records `processor.engine_sha256` and `processor.engine_source_id`. The quality manifest must include that engine artifact and its exact bytes must match the declared SHA-256. V2 then preserves the evaluator’s PASS/FAIL/INCONCLUSIVE decision. This manifest binding does not independently attest that the declared engine produced the SAR product.

## Acceptance

`tests/test_comparison.py` covers known-good and known-bad PS/SBAS products, exact-time/grid/sign/component-datum admission, support and reference rebasing, policy chronology, tampered products/receipts/geometry/job inventory/engine artifact/report, deterministic output, and GNSS blocked/pass behavior. All fixtures are synthetic and do not establish independent scientific accuracy.

PowerShell focused acceptance command (Python 3.12.16):

```powershell
.\.venv312\Scripts\python.exe -m pytest -p no:cacheprovider -q tests\test_comparison.py tests\test_native_sbas_workflow.py tests\test_quality_scientific.py --basetemp="C:\Users\Юрченко Микола\AppData\Local\Temp\pytest-insar-v2-20261204-11"
```

The current result is `99 passed, 1 skipped`. The V1 prepared-SBAS observation export regression is run separately because its bundle now includes the SBAS engine fingerprint.

## V3 CLI and desktop flow

- CLI: `insar-monitor compare-products REQUEST --reports-dir DIR`. The request is an `insar-comparison-request/1` JSON file; the command prints the immutable report path, SHA-256, decision, and unchanged scientific readiness. PASS/NUMERICAL_PASS exits 0, numerical failure exits 2, INCONCLUSIVE exits 3, and a persisted BLOCKED report exits 4.
- Desktop: select a completed local candidate from `ps`, `sbas`, `safe_ps`, `safe_sbas`, `scene_ps` or `scene_sbas`; comparison consumes the final PS/SBAS child product and its verified parent lineage. SBAS can use a second native product or MintPy descriptor. PS requires a canonical independent PS reference descriptor with its result, receipt, geometry/time contract, geometry assets, and engine identity; another ordinary native PS job is rejected as an independent reference. Descriptor verification, numerical comparison, and report persistence happen in `desktop_worker`.
- Completed comparison jobs expose a report action in the queue. The report endpoint re-verifies the content-addressed report before returning it to the UI. Blocked reports are retained and viewable. Scientific readiness remains `NOT_VALIDATED` and acceptance remains false.
- The desktop action accepts final products from all six native parent kinds. For PS, provide an `independent_ps_reference` JSON descriptor; SBAS accepts an external MintPy descriptor. Paths stay local, and the worker rechecks product, receipt and asset hashes. The CLI remains the route for GNSS relative-LOS requests.
- Desktop queue/worker acceptance and visual UI inspection are recorded in `TODO.md`.

## Limits and next work

- Source support does not by itself imply exact portable/installed acceptance: each claimed route must still be exercised with the private package runtime. Current exact Portable/Setup acceptance passed for source `c3e254e7d5b6a9f55e8b695a0a43453b4733d3ac` in [run 47576290445](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47576290445); it covers bundled regression and one candidate-derived SBAS adapter/UI smoke route, not all six routes or an independent reference.
- Product engine identity is hash-bound to output metadata/receipts. Quality manifests verify the declared engine artifact bytes. Neither mechanism is independent attestation.
- Source input hashes are inherited from verified product metadata; the original raw input bytes are not re-read during comparison.
- SBAS output covariance and cross-pixel covariance are not part of this numerical agreement decision. Numerical agreement does not establish geodetic accuracy or physical reference stability.
- Validation protocol `insar-validation-protocol/2` is bound to the normalized candidate before queue submission. It carries separate hashes for candidate, policy, plan, predeclared support/exclusions, preflight inventory, and processing scope. The queue, worker completion receipt, comparison request and final report cross-check the same protocol identity. Explicit non-empty predeclared exclusions are currently rejected; the exact selected support must be declared in the plan.
- GNSS evidence builder is not in the first numeric product-comparison campaign; it remains a separate next deliverable. No GNSS controls or physical ties are fabricated by these workflows.

## Audit addendum — 2026-12-05

Historical source regression results: `tests/test_comparison.py` **29 passed**; the final combined resume/preflight/scene/desktop gate **20 passed in 134.12s**; full repository suite **1951 passed, 20 skipped, 23 subtests passed** in 450.81s. They are source tests; integration fixtures are synthetic. The current package and cross-platform acceptance is recorded in [the R7 support matrix](SUPPORT_EVIDENCE_MATRIX_2026-12-05_UK.md); scientific readiness remains `NOT_VALIDATED`, and scientific acceptance remains false.
