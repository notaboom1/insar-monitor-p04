# Release candidate handoff — 2026-12-05

## Candidate identity

| Field | Value |
|---|---|
| Audited base | `4b92e0ef71da29e9def1189a59152abb5a17d741` (`main`) |
| R7 source implementation commit | `dec57bb2bdae214c724a6a3c7fcac15fbabb2521` |
| Product version | `0.3.0`; unchanged |
| Release tag | None |
| Current package source | `c3e254e7d5b6a9f55e8b695a0a43453b4733d3ac` (`main`) |
| New portable ZIP / Setup | Built: 100,530,988-byte ZIP and 61,883,290-byte Setup for the exact source above |
| Portable / Setup SHA-256 | ZIP `e519fb1d739186f5a2a3cf6f76fdf402b2ac7e4ff8757aadd426f152183a3c67`; Setup `2b45914d2c1f7e75765e9e299f59d98aeffd23c0fc10f8786cc8716531a0d1e9` |
| Payload manifest SHA-256 | `c83ef5e5463f16690aa7cb51969e0659c8c8cbcd1287d359ab7fd0832831c4b3` |
| Exact-artifact acceptance | Passed on Windows in [workflow run 47576290445](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47576290445); pinned Linux build tools were Zig 0.15.2 and NSIS 3.11-1 |
| P0.4 cross-platform validation | Passed on Ubuntu, macOS and Windows in [workflow run 47576290638](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47576290638) |
| Hash-bound acceptance evidence | [Exact package report](../reports/validation-workflow-r7-20261205/exact-package-acceptance-c3e254e.json) |
| Scientific status | `NOT_VALIDATED`; `scientific_acceptance=false` |

The candidate passed portable and installed private-runtime checks, installer/uninstaller and browser flows, user-data preservation and the 22-test V4 matrix (0 failures, 0 errors, 0 skipped). No tag or public release was published; the Windows binaries are unsigned.

## Implemented in the source commit

- R7-01: isolated adapter output ownership and cleanup on success/late failure.
- R7-02: accept integer or canonical decimal string/bytes for MintPy reference coordinates with strict bounds/consistency checks. A metadata-only fixture from pinned MintPy 1.6.2's real writer confirms the HDF5 string attributes; it has no displacement data and is not a complete SBAS reference export.
- R7-03: bind prepared input, manifest array, correction and declared geometry asset content hashes into validation protocol `/2`; verify before processing and record the protected read set.
- R7-04: make preregistration explicit and unchecked by default; reject incomplete binding before queue; save normalized bound JSON and retain exact identity on resubmission; add form reset/example behavior.
- R7-05: validate scene ESD prior pair scope, bounds and adjacent burst overlap at preflight.
- Extend local desktop/browser acceptance drivers. The Windows package run additionally passed portable/installed private-runtime checks, installer/browser/uninstall checks and the 22-test V4 worker matrix. Its synthetic SBAS reference was derived from the candidate; it is not independent scientific evidence.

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

Use the exact package private runtime for a campaign comparison after the real products and frozen protocol exist. A numerical PASS/FAIL is limited to the frozen support and does not prove physical reference stability or overall scientific accuracy.

## Open release and scientific gates

1. Validate a complete independent MintPy SBAS export through the exact package runtime; the retained writer fixture proves metadata serialization only.
2. Exercise all six prepared/SAFE/scene PS/SBAS comparison routes with each private runtime; current exact package acceptance covers bundled regression and a candidate-derived synthetic SBAS smoke route only.
3. Supply real candidate/reference campaign inputs and owner-freeze policy/support before processing. Keep `scientific_readiness=NOT_VALIDATED` until independent scientific acceptance is completed.
4. Upgrade-install, clean-machine image and publisher-signature acceptance remain unverified. Publishing a tag or public release is a separate action.
5. GNSS evidence builder remains a separate deliverable and is not part of this first product/reference campaign.

See the [support/evidence matrix](SUPPORT_EVIDENCE_MATRIX_2026-12-05_UK.md) for route-by-route scope and historical CI limitations.
