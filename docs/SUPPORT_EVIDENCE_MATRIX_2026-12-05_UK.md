# Support and evidence matrix — 2026-12-05

## Release state

- Audited source base: `688f7c80b721097d4fde7a5648ad93de55779e27` (`main`). Audit fixes and this evidence update are local, uncommitted changes.
- `pyproject.toml` and `src/insar_monitor/__init__.py` still identify version `0.3.0`; no new version/tag or candidate commit SHA is assigned.
- Exact portable ZIP and NSIS Setup for this source state: **not built or executed**. The workspace lacks `work/native-desktop-inputs`, and local `makensis.exe`/`iscc.exe` are unavailable.
- Scientific state remains **`scientific_readiness=NOT_VALIDATED`**, **`scientific_acceptance=false`**.
- Synthetic regression tests validate software contracts and numerical routing; they do not validate a real InSAR estimate or an independent scientific result.

## Requested audit scope

| Item | Source status | Evidence in this checkout | Remaining gate |
|---|---|---|---|
| PS resume and scene ESD preflight | Implemented | PS resume checks preserve exact output artifact identity despite inventory ordering; scene/SAFE preflight checks adjacent selected bursts and positive overlap. See `tests/test_native_pipeline.py` and `tests/test_v4_scene_worker.py`. | Re-run in the exact packaged Windows runtime; real ESD phase support still needs data. |
| Final SAFE/scene products in comparison backend, queue and UI | Implemented in source | Product descriptors and queue accept `ps`, `sbas`, `safe_ps`, `safe_sbas`, `scene_ps`, `scene_sbas`; comparison resolves the final child product and parent lineage. Targeted queue tests cover SAFE PS standard/tiled, SAFE SBAS and scene worker routes. | Exact portable/installed-artifact route acceptance has not run for this source. |
| Independent external SBAS reference | Implemented in source as `insar-mintpy-sbas-reference/1` | Hash-verified MintPy HDF5 datasets, exact geometry/time contract, mask, receipt, source/config hashes and pinned engine artifact. `tests/test_comparison.py` includes synthetic PASS, nonzero FAIL, tamper and incompatible-contract coverage. | A real independent MintPy export and its upstream provenance are not supplied. |
| Immutable pre-run validation protocol | Implemented as `insar-validation-protocol/2` | Candidate, preflight inventory, policy, plan, selected support, exclusions and processing scope hashes are recorded. Queue, worker receipt, comparison request and report verify the same identity. Tampered policy/plan/inventory are rejected. | Freeze the actual scientific policy and support with the campaign owner/data before any confirmatory run. |
| Exact portable/installed Windows artifact | **Open; acceptance drivers extended** | For the next exact build, the driver now binds a prepared SBAS protocol before submit, verifies final-product JSON/HDF5/CSV exports, and runs a candidate-derived MintPy adapter comparison through the package worker/report. The installer browser smoke also exercises the comparison form and report. Its synthetic route fixture promotes date-only example labels to midnight instants; it tests route integrity only. These exact-artifact checks have not run for this source SHA. | Build from a clean exact source SHA, run the updated drivers, then add/run SAFE/scene PS/SBAS-to-report journeys inside private package Python; retain artifact hashes, manifest and reports. |
| Quickstart, examples and release handoff | Updated as source docs | `START_WINDOWS_UK.md`, `packaging/native_desktop/README_UK.txt`, comparison docs and JSON templates now describe current source support and clearly label the package gate. | Fill exact version/SHA/package hashes and acceptance evidence after an immutable build. |
| GNSS evidence builder | Deferred per first-campaign scope | The first numeric campaign is product-to-independent-reference comparison; GNSS is a separate next deliverable. No GNSS controls, physical ties, covariance or builder output were fabricated. | Reopen only if the campaign scope explicitly includes GNSS controls. |

## Source regression results

- `.venv312\Scripts\python.exe -m pytest -p no:cacheprovider -q tests\test_comparison.py`: **29 passed**. Includes synthetic external MintPy adapter PASS/FAIL and mutation checks.
- Final combined resume/preflight/scene/desktop gate: **20 passed** in 134.12s after the protocol `/2` changes. It includes the complete scene-worker suite (**8**), SAFE PS standard/tiled, SAFE SBAS, PS/SBAS comparison request/report hash linkage, PS resume, scene ESD prior scoping and adjacent-overlap admission.
- Full repository suite: **1951 passed, 20 skipped, 23 subtests passed** in 450.81s using Python 3.12 and a short `C:\t\full05` basetemp.
- Acceptance-helper smoke after driver changes: the synthetic UTC-midnight wrapper preserved every pinned input observation, produced **1,023 SOLVED** cells and matched the Fernandina expected series; its generated MintPy descriptor passed the adapter's HDF5/receipt/geometry/time loader. This checks fixture construction on host Python only; it is not exact-artifact execution or an independent comparison.
- Package build and exact portable/installed Windows acceptance have not been run for this source state. The updated acceptance scripts are only wired; no result is claimed.

## Supported product-comparison routes in source

| Candidate parent | Final candidate | PS independent reference | SBAS independent reference | Exact current-artifact evidence |
|---|---|---|---|---|
| `ps` | PS HDF5 result | Yes | N/A | Not run for this source SHA |
| `safe_ps` | PS HDF5 result | Yes | N/A | Not run for this source SHA |
| `scene_ps` | PS HDF5 result | Yes | N/A | Not run for this source SHA |
| `sbas` | `native_sbas.h5` | N/A | Native SBAS or MintPy descriptor | Not run for this source SHA |
| `safe_sbas` | `native_sbas.h5` | N/A | Native SBAS or MintPy descriptor | Not run for this source SHA |
| `scene_sbas` | `native_sbas.h5` | N/A | Native SBAS or MintPy descriptor | Not run for this source SHA |

## Перший обмежений prepared PS/SBAS pilot

Аудит дозволяє розпочати контрольований numerical pilot на **prepared PS/SBAS** окремо від Windows package gate. До прогону потрібно надати реальні candidate/reference продукти, перевірити їх provenance/units/grid/time/sign/datum та зафіксувати policy, selection/support/exclusions і processing scope до candidate run. Це може бути окремий ручний preregistration artifact; новий source protocol `/2` теж доступний, але ще не упакований. Аудитова тека містить regression fixtures, не campaign input/reference, тому фактичний scientific run тут не виконувався.

## Докази перед повним Windows release з SAFE/scene scope

1. Закрити/зафіксувати source changes на clean SHA й призначити release version.
2. Зібрати portable ZIP і installer з цього SHA; зберегти build report, payload manifest та артефактні SHA-256.
3. Запустити кожен заявлений prepared/SAFE/scene маршрут усередині actual portable та installed package, його private Python і worker; зберегти input, product, observation export, external-reference та report hashes.
4. Для реальної SAFE/scene кампанії надати справжні inputs і незалежний зовнішній reference. Невідповідність може завершитись PASS, FAIL або BLOCKED; synthetic evidence не підвищує `scientific_readiness`.

