# P0820 known-shift native validation (2026-12-12)

`CLOSEOUT_RESULTS_UK.md` records the corrected block-4 negative-control interpretation, the preregistered synthetic known-shift results, and the real-scene screen. No engine source defect was reproduced, so this folder adds evidence and replay tooling without changing engine code.

## Results

- Synthetic shifts `0, ±0.002, ±0.005, ±0.01 px`: 7/7 passed through native TOPS resampling, overlap IFG/DD, finite-difference sensitivity, production ESD fit, correction application through native resampling, and residual measurement. Maximum correction error was `2.31e-7 px`; maximum post-resampling residual was `2.31e-7 px`.
- Finite-difference sensitivity maximum analytic error was `0.002821 rad/px`; eps-to-eps/2 difference was at most `0.009619 rad/px`, both under the preregistered `0.02` tolerance.
- P0820 real-pair screen found no positive block: maximum resultant `0.132662` in block 9, below the unchanged `0.5` gate. Native fit was not run on these rejected blocks. The real-data outcome is `DATA_BLOCKED`.
- `scientific_acceptance=false`.

## Reproduction

Use `replay/known_shift_preregistration.json` before running `replay/run_native_known_shift.py`. The existing checkout Python 3.12 environment/native DLL and source tree are required. Source and DLL hashes are in `evidence/loaded_source_fingerprints_checkout.json`; full arrays and per-shift results are in `evidence/`.

The portable ZIP accompanying this closeout was extracted into a clean directory and passed all 7 tests with Python 3.12 (`python -B -m unittest discover -s tests -v`; 7 passed, 0 skipped). The original missing DIM/orbit-probe fixtures are included in that ZIP and match their supplied SHA-256 fingerprints.

This commit contains only the scoped validation report, preregistration, replay scripts, results, fingerprints, and the portable Windows temp-file regression adjustment. No push was performed.
