# Support evidence matrix — 2026-12-06

## Scope

This is a continuation of the 2026-12-05 validation-workflow audit. Current committed source `HEAD` and GitHub `main` are `114ecbf646cfb045f1d4289b448c8bc1382580fe`. Commit `a50c2aa` contains the ASF multi-date integration and POEORB additions. Commit `114ecbf` adds Windows source-CI coverage and the ASF runtime provisioning workflow. Local uncommitted follow-up changes address the first runtime-job failure described below. Prior Portable/Setup acceptance on SHA `c3e254e7d5b6a9f55e8b695a0a43453b4733d3ac` does not cover this source state.

## Completed in this continuation

- Added bounded, explicit ESA STEP POEORB retrieval for local `safe_sbas` and `safe_ps` jobs when an acquisition has no separate EOF. The fetcher checks platform, precise orbit type, validity/OSV coverage, response limits and ZIP contents before publishing the `.EOF` and archive.
- Added a Desktop opt-in checkbox and `insar-monitor run-native-job ... --confirm-auxiliary-downloads`. The option fetches POEORB only; Sentinel SAFE scenes are not fetched. A hash-bound manifest is stored outside native output. Resume verifies the original SAFE metadata, archive/EOF hashes and manifest and reuses the same exact orbit.
- Added metadata-only admission for the explicit auto-orbit mode. Exact burst geometry, ESD overlap and resource checks are repeated in the worker after the POEORB is available. A job cannot bind a validation protocol while its orbit is unresolved.
- Clarified the engine boundary in README: InSAR Monitor's ISCE2/Native SBAS route makes the candidate; MintPy is an independent SBAS reference route and is not launched by SAFE candidate processing.

## GitHub commit and CI review

- `main` and local `HEAD` are at [`114ecbf`](https://github.com/notaboom1/insar-monitor-p04/commit/114ecbf646cfb045f1d4289b448c8bc1382580fe), `ci(insar): provision ASF runtime for Windows packages`.
- For that exact SHA, Native SBAS, Native Desktop on Windows, and P0.4 validation passed: [run 47615438781](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47615438781), [run 47615438834](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47615438834), [run 47615438845](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47615438845).
- On `114ecbf`, Native SBAS, Native Desktop on Windows, and P0.4 also passed: [run 47629063006](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47629063006), [run 47629062988](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47629062988), [run 47629063042](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47629063042). Only the new package/runtime workflow failed.
- Portable/Setup job [run 47615438803](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47615438803) failed before producing artifacts. The builder reported: `Pinned private ASF/GDAL/PROJ runtime ZIP is required; refusing to build a package with ASF stack support disabled`. The workflow prepared Python, Zig, NSIS, and Windows wheels but did not create or provide `asf-runtime-windows-x86_64.zip`; Windows acceptance was consequently skipped.
- The new runtime workflow [run 47629063114](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47629063114) reached environment creation and source installation, then failed its build step: the shallow upstream checkout had no release tags, so `setuptools-scm` built version `0.1.dev1+gb5436cea7` instead of the pinned `2.0.3`. The pinned commit is the upstream `v2.0.3` release tag. Package and Windows acceptance jobs were skipped and no artifacts were produced. The `libmamba` notice did not terminate its successful environment transaction; the separate `nodefaults` deprecation warning is being removed from the local follow-up.
- Commit `114ecbf` adds the ASF/POEORB tests and their source paths to the Windows source workflow. The Windows source workflow passed on that commit in [run 47629062988](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47629062988). The remaining distribution failure is isolated to the separate package/runtime workflow described above.

## Checks

| Check | Result | Boundary |
|---|---|---|
| `scripts/check_project.py --report work/project-check-github-a50c2-20261206.json` | **PASSED**, Python 3.12.16, pinned dependencies match, 322 Python files compile at `a50c2aa`. | Offline repository consistency; not package or scientific acceptance. |
| `scripts/check_native_release_inputs.py --report work/native-release-inputs-github-a50c2-20261206.json` | **PASSED**, 27/27 declared inputs at HEAD `a50c2aad...`. | Source contract only; the private ASF/GDAL/PROJ runtime archive is a separate required package input. |
| Focused POEORB/preflight/CLI tests | **14 passed** on Python 3.12.16. | ESA traffic is mocked; SAFE data is synthetic. |
| Native SAFE/Desktop worker regression | **109 passed** in 274.88 s on Python 3.12.16; short `work/t2` pytest temp path avoids Windows path-length failures. | Software regression only; no external scene or campaign evidence. |
| Python compilation, `node --check`, and `git diff --check` | Passed after source and documentation edits. | The regression set is synthetic/mock-only. |
| GitHub source CI for `a50c2aa` | **3 workflow groups passed; Portable/Setup failed** as detailed above. | Windows source CI did not include the ASF/POEORB tests before commit `114ecbf`; no package artifact was produced. |
| GitHub runtime workflow for `114ecbf` | **Failed** in the runtime build step on the `0.1.dev1+gb5436cea7` versus `2.0.3` version mismatch. | No package or Windows acceptance artifact exists for this commit. Local follow-up fetches upstream tags/history and verifies exact `v2.0.3` before building. |
| Other CI workflows for `114ecbf` | **Native SBAS, Native Desktop and P0.4 passed.** | Only the Portable/Setup runtime provisioning gate remains on this source. |
| Latest local ASF-suite retry | **Not completed**; pytest hit `WinError 5` enumerating its temp root before completing the suite. | This is a host ACL failure, not a recorded test assertion failure. Earlier focused and broader passes above remain the available test evidence. |

Commit `114ecbf` added the Windows runtime job, explicit package lock, license/provenance inventory and same-SHA artifact handoff to the Linux package job. Its first hosted run exposed missing tag metadata in the shallow checkout. Local follow-up now fetches upstream history/tags and verifies the exact `v2.0.3` tag before building. This follow-up has not yet run on GitHub.

No ESA catalogue call, MintPy processing run, campaign comparison or Sentinel SAFE download was performed.

## Open distribution gate

Portable ZIP and Setup were **not built or accepted for `114ecbf`**. The first workflow run failed while deriving the upstream package version, before the runtime archive or package was created; later jobs were skipped. The local follow-up requires a hosted rerun, then exact package hashes and Windows acceptance. The previous accepted artifacts are from the older `c3e254e...` source and do not certify ASF/POEORB behavior.

The source-only 27/27 preflight checks the declared file contract, but it is not evidence that this source can be frozen, installed, upgraded, or run from an exact package. The new local provisioning workflow still needs a committed source revision, hosted run, package hashes, and Windows acceptance report.

## Open numerical pilot

Status remains **`BLOCKED_INPUTS_NOT_SUPPLIED`**. Required inputs remain:

- Real prepared candidate SBAS stack, geometry/time assets and completed candidate provenance receipt.
- Complete independent MintPy 1.6.2 reference export (`timeseries.h5`, `velocity.h5`, `maskTempCoh.h5`) with a source/reference receipt.
- Owner-frozen numerical tolerances and exact observation support before candidate execution.

The pinned MintPy 1.6.2 writer fixture checks metadata serialization only; it is not a numerical reference. Existing synthetic adapter fixtures are also not a reference product. The candidate engine remains InSAR Monitor's Native SBAS workflow. MintPy is required only to provide an independent reference for the campaign comparison. No candidate/reference comparison was run.

## Status and next gate

Keep `scientific_readiness=NOT_VALIDATED` and `scientific_acceptance=false`. To close distribution acceptance, commit the tag-resolution follow-up, rerun the hosted build, and accept Portable/Setup against those artifact hashes. To run the pilot, provide the candidate/reference inputs and freeze the policy/support first. DEM remains a user-supplied WGS84 ellipsoidal-height input; automatic DEM conversion, master selection and ESD prior creation remain outside this increment.
