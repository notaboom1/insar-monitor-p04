# Release candidate handoff — 2026-12-05

## Candidate identity

| Field | Value |
|---|---|
| Audited base | `4b92e0ef71da29e9def1189a59152abb5a17d741` (`main`) |
| R7 source implementation commit | `dec57bb2bdae214c724a6a3c7fcac15fbabb2521` |
| Product version | `0.3.0`; unchanged |
| Release tag | None |
| New portable ZIP / Setup | Not built |
| Payload manifest / artifact SHA-256 | Not available |
| Exact-artifact acceptance | Not run |
| Scientific status | `NOT_VALIDATED`; `scientific_acceptance=false` |

The implementation commit is a verified source change, not a distributable release candidate. The updated `README.md`, Windows quickstart, package handoff and evidence matrix form this documentation closeout. No tag or release was published.

## Implemented in the source commit

- R7-01: isolated adapter output ownership and cleanup on success/late failure.
- R7-02: accept integer or canonical decimal string/bytes for MintPy reference coordinates with strict bounds/consistency checks. A metadata-only fixture from pinned MintPy 1.6.2's real writer confirms the HDF5 string attributes; it has no displacement data and is not a complete SBAS reference export.
- R7-03: bind prepared input, manifest array, correction and declared geometry asset content hashes into validation protocol `/2`; verify before processing and record the protected read set.
- R7-04: make preregistration explicit and unchecked by default; reject incomplete binding before queue; save normalized bound JSON and retain exact identity on resubmission; add form reset/example behavior.
- R7-05: validate scene ESD prior pair scope, bounds and adjacent burst overlap at preflight.
- Extend local desktop/browser acceptance drivers. These changes have source tests and source Chrome results, not package acceptance.

## Verification evidence

- Full repository suite, Python 3.12.16 with pinned `h5py==3.15.1`: **1,981 passed, 21 skipped, 23 subtests passed** in 441.20 seconds. JUnit report: `reports/validation-workflow-r7-20261205/pytest-full-py312.xml`. The successful rerun includes the fix for a test-only desktop fixture whose text stub used an `.h5` suffix.
- Focused rerun of the desktop comparison worker and input-content protocol cases: **7 passed, 55 deselected**.
- Key R7 subset on Python 3.11 with pinned `h5py==3.15.1`: **10 passed, 22 deselected**, covering MintPy metadata parsing/output cleanup, content inventory, desktop comparison and scene ESD checks.
- Source Chrome confirmatory flow: incomplete protocol rejected before bind/queue; one successful bind; already-bound JSON resubmission kept the same protocol SHA; three jobs completed; viewer identity stayed on the first map while the second log was opened. The route input used a synthetic exact-time wrapper, with no independent reference.
- Source Chrome default Fernandina flow: protocol checkbox off; zero bind calls; unchanged input SHA; completed 32×32 SBAS example; JSON/HDF5/CSV observation exports. This is UI/worker evidence only; acceptance remained false.
- Reports: [confirmatory source browser](../reports/r7-final-c/browser-report.json), [exploratory source browser](../reports/r7-final-d/browser-report.json). Both were run with Chrome 158.0.8127.88 against source implementation commit `dec57bb2bdae214c724a6a3c7fcac15fbabb2521`.
- Tests were run with elevated local permissions only because the ordinary sandbox denied pytest writes to its temporary fixtures. The application source/browser acceptance used a separate local Chrome launch.
- The source release-input check passed for 27 declared source files. `scripts/check_project.py` now **PASSES** in the supported Python 3.12.16 dev environment after aligning pinned h5py. A separate stale Python 3.11 venv is outside the Python 3.12+ dev environment declared in `requirements-dev.txt`; its historical mismatch report is retained.
- MintPy 1.6.2 writer fixture: exact PyPI wheel hash verified; `writefile.write` produced HDF5 `REF_X="1"` and `REF_Y="0"` from integer metadata. Fixture scope is serialization only; no acquisition dates or displacement arrays were fabricated.

## First numerical pilot status

The audit authorizes a limited **prepared PS/SBAS** product/reference comparison after real inputs are supplied and an immutable policy/support is frozen before candidate submission. The audit package contains regression fixtures, not a campaign input or independent reference. No real numerical campaign was run.

The prepared-SBAS pilot is recorded as **`BLOCKED_INPUTS_NOT_SUPPLIED`** in [the campaign manifest](FIRST_NUMERICAL_PILOT_MANIFEST_2026-12-05_UK.json). Required evidence includes a prepared input stack and geometry/time assets; final candidate product/receipt; independent MintPy `timeseries.h5`, `velocity.h5`, `maskTempCoh.h5`, geometry/time contract, receipt, source/config hashes and pinned engine artifact; and owner-frozen policy and observation support. Values and hashes are intentionally not fabricated.

After those inputs and protocol exist, create `insar-comparison-request/1` and run:

```powershell
insar-monitor compare-products REQUEST --reports-dir DIR
```

Use the exact package private runtime after the package gate passes. A numerical PASS/FAIL is limited to the frozen support and does not prove physical reference stability or overall scientific accuracy.

## Open release and scientific gates

1. Obtain the pinned native build inputs and build portable ZIP plus Setup from a clean exact source SHA. `work/native-desktop-inputs` is absent; `zig`, `makensis` and `iscc` are unavailable on this Windows host; the current package builder requires Linux.
2. Validate a complete independent MintPy SBAS export through the adapter in the exact package runtime; the retained writer fixture only proves metadata serialization.
3. Run the updated acceptance driver inside both exact artifacts and preserve package hashes, payload manifest, private runtime identity and report hashes.
4. Exercise all six prepared/SAFE/scene PS/SBAS comparison routes with each private runtime; no current exact-artifact route was run.
5. Supply real candidate/reference campaign inputs, freeze the policy/support before processing, and keep `scientific_readiness=NOT_VALIDATED` until independent scientific acceptance is completed.
6. GNSS evidence builder remains a separate deliverable and is not part of this first product/reference campaign.

See the [support/evidence matrix](SUPPORT_EVIDENCE_MATRIX_2026-12-05_UK.md) for route-by-route scope and historical CI limitations.
