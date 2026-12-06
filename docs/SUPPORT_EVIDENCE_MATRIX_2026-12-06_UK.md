# Support evidence matrix — 2026-12-06

## Scope

This is a continuation of the 2026-12-05 validation-workflow audit. The latest hosted source reviewed here is `8b1bb63` (`fix(ci): report failing PE payload path`), following the ASF runtime provisioning, release-tag resolution, bounded subprocess diagnostics, setuptools compatibility pin, canonical Git blob extraction, and pinned launcher-template checks. Run #46 pinpointed a PE parser failure in the bundled GDAL DLL. Prior Portable/Setup acceptance on SHA `c3e254e7d5b6a9f55e8b695a0a43453b4733d3ac` does not cover this source state.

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
- Run [#39](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47630925778) reached `conda-pack.exe` and failed, but the builder suppressed subprocess stderr. The follow-up [run #40](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47631965296) exposed the traceback: `ModuleNotFoundError: No module named 'pkg_resources'` while importing `conda_pack.core`. Its environment resolved setuptools `84.2.1`; setuptools removed `pkg_resources` in `82.0.0`. This follow-up constrains setuptools below `82` for compatibility with conda-pack `0.8.1`.
- In [run #41](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47632807572), the Windows runtime built and uploaded successfully. The Linux package builder then rejected the ASF `LICENSE` because the extracted file bytes did not match its pinned Git blob SHA-1. The runtime builder copied the Windows checkout file directly; the follow-up now reads the canonical blob from Git and verifies its Git blob hash before archiving it.
- In [run #42](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47633837877), runtime construction and canonical LICENSE verification passed. Linux package validation then rejected `asf_runtime/Lib/site-packages/pip/_vendor/distlib/t32.exe` as non-x86-64. These `t32.exe` and `w32.exe` files are inert 32-bit console/GUI launcher templates carried by pip's vendored distlib; the builder now allows only these exact paths after verifying each is an I386 PE32 executable. All other packaged EXE/DLL/PYD architecture checks remain enforced.
- In [run #43](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47634662460), the Windows runtime job passed, then Linux packaging rejected `distlib/t64-arm.exe`. Inspection of the local pip vendored distlib shows its six launcher templates: `t32.exe`/`w32.exe` (I386 PE32), `t64.exe`/`w64.exe` (AMD64 PE32+), and `t64-arm.exe`/`w64-arm.exe` (ARM64 PE32+). The builder now permits only the four non-x64 templates at their exact pip paths and checks their expected machine, PE format and non-DLL status; x64 templates still pass the normal AMD64 validation and all other EXE/DLL/PYD architecture checks remain enforced.
- In [run #44](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47635737162), runtime construction passed and Linux packaging cleared all pip distlib templates, then rejected `setuptools/cli-32.exe`. The runtime job resolved pip `26.3` and setuptools `81.0.0`. Read-only inspection of the corresponding upstream source trees confirms six setuptools launcher templates (`cli-32.exe`, `cli.exe`, `cli-arm64.exe`, `gui-32.exe`, `gui.exe`, `gui-arm64.exe`) alongside the two x64 variants. A local PE inventory scanned 238 executables/libraries and found non-x64 binaries only in these setuptools templates and the four pip distlib templates; their machine/format signatures are now checked under exact paths. Normal payload binaries remain restricted to AMD64.
- The same commit passed Native SBAS on Windows and Ubuntu, Native Desktop on Windows, and P0.4 on Ubuntu and macOS. P0.4 on Windows was still in progress when this note was written.
- In [run #45](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47636619664), pinned ASF runtime construction passed and Linux packaging passed the known pip/setuptools template checks. It then failed with `Unterminated PE name`; the existing parser message omitted the offending file path. The builder now wraps malformed-PE errors with their payload-relative path before the next rerun.
- The same commit passed Native Desktop on Windows, Native SBAS on Windows and Ubuntu, and P0.4 on Ubuntu and macOS. P0.4 on Windows was still installing Chromium when this status was captured.
- In [run #46](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47637450970), runtime construction and all other workflows passed. The package builder identified `asf_runtime/Library/bin/gdal.dll` as the file rejected with `Unterminated PE name`. The PE reader previously imposed an arbitrary 1 KiB string scan limit; it now searches within the containing section up to 64 KiB and includes the RVA in any remaining unterminated-name error.
- On this commit, Native Desktop on Windows, Native SBAS on Windows and Ubuntu, and P0.4 on Windows, Ubuntu and macOS all passed. Only Portable/Setup package creation and its dependent Windows acceptance remain open.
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
| GitHub runtime workflow for `ad1b26e` and `20c97e2` | **Failed** at conda-pack startup because `pkg_resources` was absent from setuptools `84.2.1`. | Pin `<82` is prepared locally; its hosted result is pending. No artifacts exist yet. |
| GitHub runtime workflow for `9fd7665` | **Windows runtime build passed**; Linux package build failed on the ASF `LICENSE` Git blob hash check. | Canonical Git blob extraction is prepared. Portable/Setup and Windows acceptance did not run. |
| GitHub runtime workflow for `8b1bb63` | **Windows runtime and canonical LICENSE checks passed**; Linux package build identified `asf_runtime/Library/bin/gdal.dll` as the PE name parsing failure. | The reader now scans bounded PE section strings up to 64 KiB; the next hosted build will verify the parser change. |
| Other CI workflows for `114ecbf` | **Native SBAS, Native Desktop and P0.4 passed.** | Only the Portable/Setup runtime provisioning gate remains on this source. |
| Latest local ASF-suite retry | **Not completed**; pytest hit `WinError 5` enumerating its temp root before completing the suite. | This is a host ACL failure, not a recorded test assertion failure. Earlier focused and broader passes above remain the available test evidence. |

Commit `114ecbf` added the Windows runtime job, explicit package lock, license/provenance inventory and same-SHA artifact handoff to the Linux package job. Run #39 confirmed the pinned release version but failed during conda-pack startup; run #40 exposed the setuptools compatibility issue. The `<82` pin and clearer subprocess errors are prepared for the next hosted run.

No ESA catalogue call, MintPy processing run, campaign comparison or Sentinel SAFE download was performed.

## Open distribution gate

Portable ZIP and Setup remain **unbuilt and unaccepted**. Runs #41–#44 resolved license and launcher-template checks; run #45 exposed an unscoped PE parser error, and run #46 located it in the bundled GDAL DLL. The next hosted build must verify section-bounded PE name parsing, then produce exact package hashes and pass Windows acceptance. The previous accepted artifacts are from the older `c3e254e...` source and do not certify ASF/POEORB behavior.

The source-only 27/27 preflight checks the declared file contract, but it is not evidence that this source can be frozen, installed, upgraded, or run from an exact package. The new local provisioning workflow still needs a committed source revision, hosted run, package hashes, and Windows acceptance report.

## Open numerical pilot

Status remains **`BLOCKED_INPUTS_NOT_SUPPLIED`**. Required inputs remain:

- Real prepared candidate SBAS stack, geometry/time assets and completed candidate provenance receipt.
- Complete independent MintPy 1.6.2 reference export (`timeseries.h5`, `velocity.h5`, `maskTempCoh.h5`) with a source/reference receipt.
- Owner-frozen numerical tolerances and exact observation support before candidate execution.

The pinned MintPy 1.6.2 writer fixture checks metadata serialization only; it is not a numerical reference. Existing synthetic adapter fixtures are also not a reference product. The candidate engine remains InSAR Monitor's Native SBAS workflow. MintPy is required only to provide an independent reference for the campaign comparison. No candidate/reference comparison was run.

## Status and next gate

Keep `scientific_readiness=NOT_VALIDATED` and `scientific_acceptance=false`. To close distribution acceptance, rerun the hosted build with section-bounded PE name parsing, resolve any remaining package payload issue, then accept Portable/Setup against the resulting artifact hashes. To run the pilot, provide the candidate/reference inputs and freeze the policy/support first. DEM remains a user-supplied WGS84 ellipsoidal-height input; automatic DEM conversion, master selection and ESD prior creation remain outside this increment.
