# Support evidence matrix — 2026-12-06

## Scope

This is a continuation of the 2026-12-05 validation-workflow audit on the current source worktree. Current `HEAD` is `bce0d142f29dd01cc0a45b16e9ca600163da1ae4`; the worktree contains uncommitted ASF integration changes and the POEORB additions below. Prior Portable/Setup acceptance on SHA `c3e254e7d5b6a9f55e8b695a0a43453b4733d3ac` does not cover this source state.

## Completed in this continuation

- Added bounded, explicit ESA STEP POEORB retrieval for local `safe_sbas` and `safe_ps` jobs when an acquisition has no separate EOF. The fetcher checks platform, precise orbit type, validity/OSV coverage, response limits and ZIP contents before publishing the `.EOF` and archive.
- Added a Desktop opt-in checkbox and `insar-monitor run-native-job ... --confirm-auxiliary-downloads`. The option fetches POEORB only; Sentinel SAFE scenes are not fetched. A hash-bound manifest is stored outside native output. Resume verifies the original SAFE metadata, archive/EOF hashes and manifest and reuses the same exact orbit.
- Added metadata-only admission for the explicit auto-orbit mode. Exact burst geometry, ESD overlap and resource checks are repeated in the worker after the POEORB is available. A job cannot bind a validation protocol while its orbit is unresolved.
- Clarified the engine boundary in README: InSAR Monitor's ISCE2/Native SBAS route makes the candidate; MintPy is an independent SBAS reference route and is not launched by SAFE candidate processing.

## Checks

| Check | Result | Boundary |
|---|---|---|
| `scripts/check_project.py --report work/project-check-auto-poeorb-20261206.json` | **PASSED**, Python 3.12.16, pinned dependencies match, 322 Python files compile. | Offline repository consistency; not package or scientific acceptance. |
| `scripts/check_native_release_inputs.py --report work/native-release-inputs-auto-poeorb-20261206.json` | **PASSED**, 27/27 declared inputs at HEAD `bce0d142...`. | This source preflight checks declared release inputs at HEAD; it does not bind the dirty changes or supply private runtime/build inputs. |
| Focused POEORB/preflight/CLI tests | **14 passed** on Python 3.12.16. | ESA traffic is mocked; SAFE data is synthetic. |
| Native SAFE/Desktop worker regression | **109 passed** in 274.88 s on Python 3.12.16; short `work/t2` pytest temp path avoids Windows path-length failures. | Software regression only; no external scene or campaign evidence. |
| Python compilation, `node --check`, and `git diff --check` | Passed after source and documentation edits. | The regression set is synthetic/mock-only. |

No ESA catalogue call, MintPy processing run, campaign comparison or Sentinel SAFE download was performed.

## Open distribution gate

Portable ZIP and Setup were **not built or accepted for the current worktree**. The builder requires a clean committed source revision and an explicit `--inputs` directory with pre-provisioned private assets. No such bundle was supplied with the current checkout/audit snapshot; the required embedded Python, Windows wheelhouse and private ASF runtime archive are absent from the project/audit evidence. Windows has no `zig` or `makensis` command. WSL returned `E_ACCESSDENIED` while enumerating distributions, so no usable Linux toolchain was available in this session. The previous accepted artifacts are from the older `c3e254e...` source and do not certify the current ASF/POEORB changes.

The source-only 27/27 preflight is useful for checking the declared file contract, but it is not evidence that this dirty source can be frozen, installed, upgraded, or run from the exact package.

## Open numerical pilot

Status remains **`BLOCKED_INPUTS_NOT_SUPPLIED`**. Required inputs remain:

- Real prepared candidate SBAS stack, geometry/time assets and completed candidate provenance receipt.
- Complete independent MintPy 1.6.2 reference export (`timeseries.h5`, `velocity.h5`, `maskTempCoh.h5`) with a source/reference receipt.
- Owner-frozen numerical tolerances and exact observation support before candidate execution.

The pinned MintPy 1.6.2 writer fixture checks metadata serialization only; it is not a numerical reference. The candidate engine remains InSAR Monitor's Native SBAS workflow. MintPy is required only to provide an independent reference for the comparison. No candidate/reference comparison was run.

## Status and next gate

Keep `scientific_readiness=NOT_VALIDATED` and `scientific_acceptance=false`. To close distribution acceptance, provision the pinned private build inputs and Linux toolchain, commit this exact source state, build Portable/Setup, then run acceptance against those exact hashes. To run the pilot, provide the candidate/reference inputs and freeze the policy/support first. DEM remains a user-supplied WGS84 ellipsoidal-height input; automatic DEM conversion, master selection and ESD prior creation remain outside this increment.
