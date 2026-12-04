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

The candidate and reference must each be a hash-verified completed native SBAS job product. The frozen plan binds the exact grid ID, raster pixel selection, common reference pixel, and reference date. Admission checks the job inventory, final `native_sbas.h5`, `run.json`, embedded and sidecar geometry/time contracts, geometry assets, exact UTC axis, units, LOS sign, component datum, and engine fingerprint.

The comparator reads only the frozen pixels. It rebases both time series to the same pixel and exact acquisition epoch, then reports coverage/exclusions plus bias, RMSE, and maximum absolute error for displacement and velocity. Pixels without valid status and finite values are excluded and listed. The declared minimum common-pixel count must pass before a numerical decision is possible. This is a final-product comparison; the existing kernel benchmark is not used as a substitute.

The bounded comparison input is limited to 5,000,000 selected-pixel × epoch values, in addition to the request and product byte limits.

Native SBAS run receipts now bind a canonical SHA-256 fingerprint over the workflow, input reader, dense/sparse solvers, correction code, and NumPy/SciPy/h5py runtime versions. The HDF5 product repeats the fingerprint, and the product verifier checks both values. V2 blocks older products that lack this identity.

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
- Desktop: select a completed local native candidate. SBAS uses a second completed native SBAS job as reference. PS requires a canonical independent PS reference descriptor with its result, receipt, geometry/time contract, geometry assets, and engine identity; another ordinary native PS job is rejected because it is not an independent reference. The policy freeze time must predate the candidate job. Descriptor verification, numerical comparison, and report persistence happen in `desktop_worker`.
- Completed comparison jobs expose a report action in the queue. The report endpoint re-verifies the content-addressed report before returning it to the UI. Blocked reports are retained and viewable. Scientific readiness remains `NOT_VALIDATED` and acceptance remains false.
- The desktop action accepts prepared native `ps` and `sbas` candidates. For PS, paste the `independent_ps_reference` JSON descriptor into the UI; its paths stay on the local machine and the worker rechecks the file hashes and receipt. The CLI remains the route for GNSS relative-LOS requests and other requests that already have explicit descriptors. SAFE/scene job records are not admitted by the current V2 product loaders.
- Desktop queue/worker acceptance and visual UI inspection are recorded in `TODO.md`.

## Limits and next work

- The SBAS profile currently consumes completed native SBAS jobs in this schema. A third-party SBAS reference needs its own verified product adapter.
- Product engine identity is hash-bound to output metadata/receipts. Quality manifests verify the declared engine artifact bytes. Neither mechanism is independent attestation.
- Source input hashes are inherited from verified product metadata; the original raw input bytes are not re-read during comparison.
- SBAS output covariance and cross-pixel covariance are not part of this numerical agreement decision. Numerical agreement does not establish geodetic accuracy or physical reference stability.
- The V3 desktop action does not construct or freeze scientific thresholds or support plans; users provide those JSON records, and the runner blocks late or incompatible policy/plan inputs.
- The PS profile supports external canonical PS references through a receipt. The SBAS profile currently expects both products to be completed local native jobs.
