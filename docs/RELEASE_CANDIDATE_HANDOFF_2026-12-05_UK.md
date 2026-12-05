# Release candidate handoff — 2026-12-05

## Candidate identity

| Field | Value |
|---|---|
| Source base | `688f7c80b721097d4fde7a5648ad93de55779e27` |
| Working source | Local modifications on `main`; not committed |
| Product version | `0.3.0` in `pyproject.toml`; not yet advanced |
| Candidate tag/SHA | Not assigned |
| Portable ZIP / Setup | Not built for these changes |
| Payload manifest / artifact SHA | Not available |
| Exact-artifact acceptance | Not run |
| Scientific status | `NOT_VALIDATED`; acceptance `false` |

This is a source handoff draft, not a distributable release candidate. Naming a version/tag before a clean source commit and package build would create an unverifiable identity. No release was published.

The audit permits a **limited prepared PS/SBAS numerical pilot** to start separately from the package gate, once real candidate/reference products are supplied and a manual immutable protocol is frozen before the run. The audit bundle contains no campaign products or independent reference, so this session did not make a scientific comparison. Exact Windows package acceptance remains required before claiming the new SAFE/scene routes in a Windows release.

## Intended release scope

- Local Windows Native Desktop with prepared, SAFE and scene PS/SBAS jobs.
- Comparison against a verified independent PS reference or native/MintPy SBAS reference.
- Validation protocol `/2` bound before candidate submission, with policy, plan, support/exclusions, preflight inventory and processing-scope hashes.
- Clean install only until an in-place `N -> N+1` upgrade is separately exercised on a pinned prior package.
- GNSS evidence builder deferred from the first numeric product-comparison campaign.

## Source changes in this handoff

- Final SAFE/scene PS/SBAS descriptors and comparison product loading in backend and desktop queue/UI.
- Versioned MintPy SBAS reference adapter with local hash/receipt/geometry/time verification.
- Prerun protocol `/2`; records policy, selection support, exclusions, inventory and processing scope hashes across queue, worker, comparison request and report.
- PS resume artifact identity and ESD scene/SAFE preflight checks.
- Current Windows desktop quickstart, comparison contract, evidence matrix and JSON templates.
- Exact Windows acceptance drivers now preregister a prepared SBAS candidate before queue submission, export observation JSON/HDF5/CSV, run a candidate-derived MintPy adapter smoke through the packaged worker/report route, and exercise the comparison form/report in the installed browser UI. The route fixture promotes date-only example labels to synthetic UTC-midnight instants and is explicitly not an independent reference.

## Open release gates

1. Re-run all targeted source regressions after the protocol `/2` changes; then run the appropriate full source suite.
2. Build from a clean committed source SHA with the pinned native inputs and toolchain; create both portable ZIP and Setup.
3. Run the prepared SBAS-to-comparison route in both exact artifacts and the installed UI route. Then run the declared SAFE/scene PS/SBAS comparison matrix inside each exact artifact using only its private runtime; that matrix is still open.
4. Retain source SHA, installer/portable SHA-256, payload manifest, actual runtime paths, exact route requests/results and report hashes.
5. Re-run the pinned previous Fernandina numerical regression, browser two-job identity, uninstall/user-data preservation and any clean-install checks in scope.
6. For a prepared pilot, supply real candidate/reference products and freeze protocol/support before execution. For a SAFE/scene pilot, also pass the exact package acceptance gate above. A synthetic MintPy-shaped fixture exercises the adapter but does not establish independent scientific accuracy.

## Reproducible source checks already observed

- `tests/test_comparison.py`: 29 passed.
- Combined final resume/preflight/scene/desktop source gate: 20 passed in 134.12s, including protocol `/2`, the full scene worker suite, SAFE PS/SBAS queue routes and PS/SBAS report hash linkage.
- Full repository suite: 1951 passed, 20 skipped, 23 subtests passed in 450.81s.
- Added acceptance-fixture helper smoke: observation values stayed byte-equivalent across the synthetic-time wrapper, the pinned Fernandina SBAS regression remained within its frozen tolerance with 1,023 solved pixels, and the MintPy-shaped descriptor passed the adapter loader. This is host helper verification only.

All are source-level synthetic checks. Exact command outputs and the remaining Windows package gate are tracked in [the evidence matrix](SUPPORT_EVIDENCE_MATRIX_2026-12-05_UK.md). Do not create a tag or publish until the above identity and artifact fields are populated from a successful exact build/acceptance.

