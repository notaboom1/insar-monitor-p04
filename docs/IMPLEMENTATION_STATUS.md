## A01–A06 local fix follow-up — 2026-12-06

База — `90e5efcbe91707114bf23953b2774ad2760509b8`; зміни в цьому follow-up локальні й не закомічені. A01–A05 виправлено з regression tests. Для A06 додано реальний offline harness `scripts/asf_burst2stack_runtime_integration.py`, opt-in test і підключення до package Windows runtime probe. Локальний ASF environment виконав upstream `burst2stack` і створив дві перевірені SAFE; його Python/GDAL/PROJ версії відрізняються від bundled manifest. Точний package acceptance чекає чистого source SHA та нового Portable/Setup.

Повний suite на Windows / Python 3.12.16: **2029 passed, 22 skipped, 23 subtests**; check_project **PASSED**; scoped active-code undefined-name check — **0 findings**. `pip check` виявив 15 відсутніх залежностей встановленого MintPy 1.6.2. Детальний evidence і A01–A11 статуси: [closeout report](../reports/a01-a06-fix-closeout-2026-12-06/A01_A11_fix_closeout_UK.md). `scientific_readiness=NOT_VALIDATED`, `scientific_acceptance=false`.

## Актуалізація аудиту F01–F09 — 2026-12-02

Для поточних меж підтримки та актуальних результатів використовуйте
[SUPPORT_EVIDENCE_MATRIX_2026-12-02_UK.md](SUPPORT_EVIDENCE_MATRIX_2026-12-02_UK.md).
Аудит почався з `030fcba7edda723245fad206b829c7160439aa63`; його зміни тривають у
`codex/audit-stabilization-20261202`. Нижче зберігається хронологічний ledger, тому старі
фрази на кшталт «cancellation/resume не перевірялися» описують ранні перевірки 2026-12-01;
їх замінюють лише нові докази з support matrix та свіжі звіти, а не сам факт внесення коду.

Поточні робочі профілі: `local_desktop` — окремий однокористувацький processing/UI process;
`server_metadata` — FastAPI metadata service з опційним prepared-PS run API та SQLite. Це різні
межі підтримки; не вважайте жодну з них production multi-user orchestration. Науковий статус
залишається `NOT_VALIDATED`.

# Історичний журнал реалізації та відповідність погодженій архітектурі

## PS-InSAR Engine 0.2.0 source integration — 2026-12-01

Vendored the supplied 0.2.0 release tree at `third_party/psinsar-engine-0.2.0/`
and its unchanged Python package at `src/psinsar/`. The application package
finder now includes `psinsar`; the `ps-engine` optional dependency set uses
the host's pinned SciPy/HDF5 runtime versions. The supplied release tree
matches the source directory byte-for-byte (107 files). Its original test
suite ran on Windows/Python 3.12.14: 302 passed, 6 skipped because CMake is
unavailable. A host wheel built successfully from an isolated source copy and
contains all 20 `psinsar` entries, engine version 0.2.0, its source digest and
the existing ISCE2 DLL. This verifies Python package contents, not an app
runtime or installer.

The embedded scene adapter now optionally exports the actual looked temporal
coefficient of variation of aligned complex-SLC amplitudes. For an explicit
reference-star network, it verifies the geographic HDF5 bundle, converts the
upstream `reference_times_conjugate_secondary` phase to the engine's
`secondary_minus_reference` convention, computes spatial topographic phase
derivatives from signed per-pixel baselines, actual wavelength, slant range and
incidence, projects candidate coordinates to a local UTM CRS, and writes the
engine's NPY `psinsar.stack/1` directory contract. Missing observations remain
NaN; upstream masks and source raster point IDs are retained. This is a
structural input adapter, not a PS processing run or scientific validation.
The HDF5 geometry metadata declares the amplitude source method and complete
epoch set; the adapter checks these declarations and units before admission.
Windows mmap handles are closed before publication by atomic directory rename.

The adapter's synthetic tests cover amplitude dispersion, reference-star
admission, phase and derivative signs, masks, engine-reader validation, missing
required observables and Windows file-handle behavior. Targeted Windows checks
passed: adapter tests (3), HDF5 export tests (27), and geographic scene stack
tests (2). The supplied engine suite remains 302 passed / 6 skipped because
CMake is unavailable. A real four-or-more epoch scene has not yet been run
through this bridge. Durable processing runs, worker supervision, API/UI,
private runtime, application installer, StaMPS numerical parity, and
independent geodetic acceptance remain open. Scientific status remains
`NOT_VALIDATED`.

## Local PS run worker/API — 2026-12-01

The prepared-stack PS route now creates persisted local runs in SQLite and
starts the bundled engine CLI through the existing process-tree supervisor.
Requests validate the canonical stack location and pipeline/tile configuration,
apply memory and output-volume free-space gates, set BLAS/OpenMP child threads
to one, and retain the engine's own source-bound run journals. The API exposes
run list/status, incremental progress events, bounded worker logs, cooperative
cancellation, resume of failed/cancelled/interrupted runs, and allowlisted
HDF5/CSV/GeoJSON/quality downloads. A point-series endpoint preserves decimal
64-bit IDs, null missing samples, component reference IDs, LOS sign and units.
Startup reschedules queued runs and marks previously running jobs interrupted
so the engine journal can be resumed. A single local worker is intentional;
this does not implement the approved multi-user PostgreSQL/Celery scheduler or
production authorization/quotas.

Windows/Python 3.12.14 checks passed: API-level real worker execution and
artifact/time-series reads, plus API and process-supervision regression tests
(14 passed, 2 platform-specific tests skipped). Inputs in this API are already
prepared engine stacks. It does not start ASF download, SAR preprocessing or
SBAS. The passing API job used the engine's analytic synthetic fixture; it is
not a real SAR/PS comparison. Application-level cancellation/resume and
restart recovery were not exercised by this API test; visual browser review,
installer, StaMPS parity and independent geodetic acceptance remain open.
Scientific status remains `NOT_VALIDATED`.

## Prepared PS workbench — 2026-12-01

The existing metadata page now includes a prepared-stack PS workbench with
explicit spatial versus space-time unwrap and kNN versus CLAP-family selection
(never labelled as StaMPS parity). It polls persisted progress without
presenting stage-local fractions as a global percentage; it can request
cancellation, reopen prior runs, and request resume for failed/cancelled/
interrupted runs. Completed outputs include quality/provenance JSON, downloads,
a geographic point view, component/reference IDs, LOS velocity and per-point
time-series charts. Point IDs remain decimal strings; missing series values are
gaps; the page labels LOS as towards-satellite and says it is not vertical
displacement. Large maps use a deterministic sample of at most 5,000 points and
no third-party map tiles.

The point-summary, series, artifact and worker flows were exercised through
API integration tests, and the local `/ui/` and `app.js` endpoints returned
HTTP 200 with the PS workbench present. Browser screenshot/interaction review
was not completed: the Windows `node_repl` UI capture failed twice with an
expired continuation. No claim of visually verified UI is made. Real-data
processing, interactive cancel/resume/restart recovery, private runtime,
installer, StaMPS comparison and independent geodetic validation remain open.

## Виконувані геодезичні модулі, 2026-11-29

На запит користувача замінено placeholders у `controls.py`, `quality.py`,
`geodesy/datum.py`, `geodesy/collocation.py`, `geodesy/reference_validation.py`.
Їхній `IMPLEMENTED=True` означає реалізований нижче контракт, а не science acceptance
усього InSAR pipeline. Дані для numerical tests є явно синтетичними лише в `tests/`.

| Модуль | Реалізована поведінка | Межа |
|---|---|---|
| controls | normalized GNSS/leveling, m/cm/mm і covariance scale², UTC/frame/epoch/support/roles/lineage, ENU-to-LOS, explicit interpolation | Без vendor raw parsing, frame conversion або доказу фізичного tie |
| datum | повна linear spatial/temporal covariance, fixed reference membership, GLS external offset лише ESTIMATION controls | Один offset не відновлює довільний time-dependent common mode |
| collocation | same interval/model/support, ASC/DESC E/U, явна N-модель, coverage/conditioning, uncertainty propagation | Без прихованого nearest-date/pixel matching; корельований LOS/N prior явно відхиляється |
| reference_validation | capped weighted median sensitivity, leave-point/cluster-out, original-datum alternatives, independent external reference checks | Internal consistency не доводить нерухомість reference |
| quality | SHA-256/size-verified inputs, frozen protocol, target/reference four-endpoint LOS contrast, joint covariance, GLS/bias/RMSE/chi-square/rank/precision gates | PASS лише заданого relative LOS scope, не global release |
| CLI | `insar-monitor validate-science MANIFEST --output NEW_REPORT` | Offline, жодного native SAR запуску або завантаження |

Контракти: `CONTROLS_CONTRACT_UK.md`, `DATUM_COLLOCATION_CONTRACT_UK.md`,
`REFERENCE_VALIDATION_CONTRACT_UK.md`, `QUALITY_CONTRACT_UK.md`.
Актуальні фактичні перевірки: `../reports/geodetic-core-20261129/validation.json`.
Інструкція для Codex: `CODEX_GEODETIC_MODULES_READY_UK.txt`.
Історичні записи нижче збережено. Native data extraction, підтверджені фізичні ties,
реальні незалежні controls, processor acceptance та product publication ще потрібні.

## Calern survey-epoch acquisition, 2026-10-19

Acquired one real S1A IW1/VV burst 187128 on 2023-02-02, orbit 88,
136,355,228 bytes, plus ESA POEORB. Identity and ZIP CRC passed.
Fixed research ASF helper selection of primary XML in products with RFI
annotations and made catalogue timestamp convention explicit, preserving
legacy CDSE sensingTime plans. Four real-archive checks passed, including
wrong-orbit/time rejection. Near-survey uncorrected peak residual is
[-0.045135, +1.366081] pixels; fixed-height horizontal equivalent 5.7023 m.
This is one-scene geometry, not displacement validation or a production
pipeline capability. Independent dated reflector/reference measurements are
listed as available on request from IGN; request prepared, not sent.
Scientific readiness remains NOT_VALIDATED. Evidence:
`E:/project_insar/work/calern-validation-20261019/CALERN_PROGRESS_UK.md`.

## Calern supplied survey/LiDAR audit, 2026-10-19

Read all 33,793,193 user-supplied COPC points and extracted the complete 21×21
survey SINEX covariance. Verified copied-input SHA256, positive covariance,
published GRCC confidence axes, server header and local tile coverage. Built a
40×40-cell, 1 m IGN69 ground grid with real support in every cell. Ten integrity
and numerical checks passed. Official RAF20 gives an approximate +50.582 m
height offset; epoch-aware IGS20/RGF93 v1/v2b reconciliation remains unresolved.
Fixed-lat/lon precise-orbit height sensitivity for 2019-08-10/22 is −0.001103 rad
for LiDAR versus prior SRTM; no radar correction applied. These inputs do not
provide two-date reflector/reference motion, an independent phase datum or an
atmospheric correction. No production processor capability was added and
scientific readiness remains NOT_VALIDATED. Evidence and reproducible scripts:
`E:/project_insar/work/calern-final-20261019/CALERN_REVIEW_UK.md`.

## P1.1 scientific review, 2026-10-13

The independent Paris/Calern control check is within ESA's nominal 7 m
uncorrected TOPS IW SLC geolocation requirement for both retained dates
(epoch-adjusted horizontal residuals 4.662 m and 5.588 m). This is a two-scene
site check, not a system-wide 3-sigma characterization. Raw complex coherence
around the reflector is 0.950 in a 5x5 window, compared with a local-background
median of 0.573 (72 windows); this is a raw repeatability diagnostic. ESD could
not be evaluated because each input contains only one burst. A separate local
amplitude-chip match across 9–33 px windows consistently estimated the secondary
chip alignment shift at about -0.18 line / +0.16 sample (NCC 0.78–0.93);
this is local repeatability, not a processor residual or phase-accuracy check.
Processed phase/ESD
acceptance remains open; overall readiness remains `NOT_VALIDATED` and P1.2
production processing remains blocked. The within-AOI burst seam is not
applicable to the sampled January Kyiv pilot scope because all sampled centres
map to burst 0; this says nothing about continuity outside that AOI. See
`P11_SCIENTIFIC_DECISION_20261013.md` and
`work/paris-validation/calern-metadata-search/calern-subpixel-registration-20261014.json`.

## P1.1 engineering milestone, 2026-10-13

Engineering for the approved January layout is complete: 11/11 epochs were
assembled offline into structurally validated SAFEs, with recorded transfer,
provenance, sample-lineage and bounded reader evidence. This does not close
scientific acceptance. Independent AOI geolocation/terrain, observed seam
continuity and external phase/ESD acceptance remain OPEN;
`scientific_readiness` remains `NOT_VALIDATED`, and production P1.2 remains
gated. The scoped closeout and evidence matrix are in
`docs/P11_ENGINEERING_CLOSEOUT_20261013.md`.

## Current P1.1 increment, 2026-10-11

`amplitude_diagnostics.py` implements only bounded real-amplitude mean-removed
normalized correlation on explicit valid windows. Complex inputs are refused;
large finite amplitudes are scaled to avoid overflow. Annotation masks define
support; zero amplitude is preserved, separately from phase's nonzero restriction.
`check_observed_amplitude_correspondence.py` reads row-strip source TIFF windows,
binds TIFF/XML hashes, compares model-predicted coordinates, searches +/-12 integer
pixels, performs reverse and same-index controls. `check_pilot_aoi_ground_mapping.py`
adds nine model-derived interior locations from the actual query AOI.

Final summary: `work/p11-observed-amplitude-summary-final-20261011.json`.
At 33x65 and 49x97, all nine AOI patches are searchable, no boundary peaks,
reverse return 9/9 and 8/9, additional shifts at most one integer pixel.
Model-predicted median NCC 0.350656/0.302512 vs same-index -0.010176/0.000945.
Overlap controls: 24/30 patches searchable, 23/24 reverse return. Within-epoch
burst residuals vary by up to 1 row/3 columns; these are weaker and do not close
continuity or phase acceptance. Early nonzero-only reports are preserved and
superseded. Targeted amplitude/phase-algebra/raster-support tests: 31 passed.
No new registration correction or complex interpolation is applied to production data.

Bounded live third epoch: `scripts/check_bounded_third_epoch.py`, exact Jan-13
S1B IW2/VV two-burst selection; reused Jan-01 cache. Report:
`work/controlled-third-epoch-20261011-73aad3b91d4348a4b71abd94f32aca54/result.json`.
Own transport then network-disabled upstream local2safe yielded a structurally
valid same-platform pair. Deliberate large TIFF interruption resumed at
8,398,431 bytes via ranged HTTP 206; final sources assembled with all 77,873,120
complex samples unchanged. Consumed HTTP bodies 324,044,348 bytes (cap
805,306,368), 25 requests (cap 32). No whole parent SLC/full stack downloaded.
The new epoch has no independent parent-SLC comparison or phase acceptance.

New ledger `work/p11-closeout-ledger-20261011.json` preserves the prior dated
ledger, records live TIFF resume and sparse observed amplitude evidence, and
keeps four science/full-layout gates OPEN. Three ASC/087 epochs have payload;
the approved January plan contains six ASC and five DESC dates. P1.1 OPEN,
scientific readiness NOT_VALIDATED; no P1.2 advancement.

Current user-facing capabilities: `docs/CURRENT_CAPABILITIES_UK.md`.
Latest P1.1 geometry increment: `scripts/check_common_ground_radar_mapping.py`
mapped 30 reference model ground points to secondary fractional radar indices
with original public EOFs. Report `work/common-ground-radar-mapping-v2-20261010.json`:
27 valid neighboring sample sets, median offsets -7.393477 rows / +99.580804 columns,
maximum forward/inverse horizontal numerical closure 0.002119813 m.
The same-index cross-date comparison is therefore not a ground correspondence check.
Neither model closure nor this sparse sample establishes observed registration,
full AOI support, phase acceptance or displacement. No new downloads in this increment.
Scientific readiness NOT_VALIDATED; P1.1 remains OPEN.

- [x] **2026-10-10: cross-epoch duplicate-overlap FM control.** Compared
  `master * conjugate(slave)` at the same 74,374 common finite nonzero pairs
  in the retained crop before/after aligning reference FM records to parent
  indices 2/3. Normalized complex coherence between paired duplicate IFG
  samples changed 0.670396→0.638611; unit-phasor concentration changed
  0.149703→0.131036. Thus the FM-only control does not improve cross-epoch
  duplicate-overlap consistency either. This is a same-grid, reference-row
  diagnostic without independently validated ground correspondence or an
  acceptance threshold. Evidence:
  `work/fm-aligned-control-20261010/cross-epoch-overlap-comparison.json`;
  reproducible script: `scripts/compare_fm_control_interferogram_overlap.py`.


- [x] **2026-10-10: isolated SNAP reference FM alignment control.** Copied
  reference orbit DIMAP locally, retaining only original FM records 2/3 as
  cropped records 0/1; secondary, orbit, DEM, interpolation and crop settings
  stayed the same. All 16 copied data files passed SHA-256 equality checks.
  SNAP completed with exit 0 in 20.31 s after repairing DIMAP sibling-data/grid
  paths (two earlier initialization failures preserved). Original metadata
  and raster products are unchanged. On 74,445 common finite nonzero overlap
  pairs, baseline/control complex coherence is 0.05697357/0.05656260 and unit
  phasor concentration 0.00557382/0.00620646. Median/p99 wrapped master phase
  change is 0.45117/0.58105 rad; relative master amplitude L2 change is
  6.86e-8. Reference FM alignment alone does not restore coherent duplicate
  overlap in this crop. This is not cross-epoch or ground-geometry validation.
  Evidence: `work/fm-aligned-control-20261010/comparison.json`, prepared graph,
  execution-v3.json, input-copy-integrity.json and preserved logs. Reproducible
  comparison: `scripts/compare_fm_alignment_control.py` (bounded read_bytes;
  avoids unstable memory-mapped raster access in the current environment).
  Next unresolved direction: separate phase convention/model assumptions
  from independent pixel/ground correspondence; no new acceptance threshold.


- [x] **2026-10-10: parent-to-cropped SAFE metadata audit.** Retained reference
  parent XML has nine IW2/VV bursts; diagnostic SAFE retains parent indices
  2/3 as 0/1. Burst time and valid-sample arrays match exactly; only byteOffset
  differs among burst leaf fields. Lines/samples per burst, azimuth interval,
  slant-range time, range sampling rate and radar frequency match. The entire
  11-record FM list is preserved; its crop-index records 0/1 differ from
  parent-index records 2/3. The cropped DC list has four records instead of
  eleven; its first two records exactly match parent DC records 2/3 including
  nested coefficients. This identifies metadata indexing asymmetry, not an
  established phase defect: earlier FM 0/1 versus 2/3 experiments did not
  establish stable overlap coherence. No processing settings were changed.
  Offline evidence: `work/parent-burst-metadata-index-audit-20261010-v2.json`;
  reproducible script: `scripts/audit_parent_burst_metadata.py`.
  Absolute ground correspondence and cross-epoch phase remain open.


- [x] **2026-10-10: live exact parent-SLC equality for four selected bursts.**
  All three parent products completed live range comparison. A final aggregation
  KeyError (`lines` absent from catalogue records) was corrected; the final
  report was recovered offline from the preserved completed-product checkpoint.
  Reviewed burst identities, payload counts and retained TIFF SHA-256 were
  rechecked. Exactly 155,767,352 expected complex I/Q samples were compared;
  zero mismatches. Measurement responses: 4,165,749,316 bytes; all requested
  range responses/budget: 4,166,468,439 bytes, below the 5.59 GB cap.
  Evidence: `work/parent-slcs-two-pass-20261010-v3.json` and original
  `work/parent-slcs-two-pass-20261010-v3.partial.json` (preserved).
  Finalizer tests reject missing/duplicate bursts, wrong counts and changed
  source hashes. 34 direct offline checks passed (pytest unavailable):
  `work/parent-final-summary-checks-20261010.json`.
  This proves equality only for these four IW2/VV bursts. Geolocation, overlap
  correspondence, phase quality and InSAR readiness remain independently open.


- **2026-10-10: bounded network retries.** v2 live comparison stopped with
  ConnectionError during its metadata pass; equality remains unverified.
  `fetch_range` now allows three attempts for transient connection/timeout/
  interrupted-body errors, keeping completed in-process stream state and
  closing failed responses. Range/layout/security/budget validation errors
  still stop immediately. Every attempt reserves the complete requested byte
  range before sending, so failed transfers cannot bypass the 5.59 GB cap.
  Reports include `attempted_range_budget_bytes`. 31 direct offline checks
  passed (pytest unavailable), including bounded retries, interrupted bodies,
  credential-safe failure text, budget reservations and no validation retries.
  Evidence: `work/parent-range-retry-checks-20261010.json`.

- **2026-10-10: sample boundary correction.** User live run reached the sample
  pass but stopped when a DEFLATE block split an I/Q sample. No equality was
  established. Streaming comparison now carries at most three bytes per burst,
  requires contiguous input, counts each complete sample once and preserves
  mismatch coordinates. 26 direct offline tests passed (pytest unavailable),
  including arbitrary alignments and end-to-end unaligned decompression.
  Evidence: `work/parent-two-pass-split-samples-checks-20261010.json`.
  Partial reports remain diagnostic only; retries use a new output path and
  restart both passes. Real parent-SLC sample equality remains unverified.

- **2026-10-10: parent-SLC two-pass reader.** The observed parent TIFF directory
  follows pixel data (user diagnostic: byte 1,713,806,124). The comparator now
  streams a metadata pass and a selected-sample pass, retaining only a 16-byte
  header plus at most 16 MiB of metadata. No full raster or compressed member
  is materialized. The user authorized a 5,590,000,000-byte total transfer cap;
  measurement responses have the additional 5,587,927,536-byte bound. HTTPS,
  pinned CloudFront distribution, credential stripping and 8 MiB requests
  remain enforced. Missing metadata regions, bad ZIP CRC on complete metadata
  scans, mismatching annotation dimensions and budget overruns fail explicitly.
  22 offline functions passed by direct execution in the isolated burst2safe
  Python (pytest unavailable); evidence is
  `work/parent-two-pass-offline-checks-20261010.json`.
  Authenticated live transfer and real parent sample equality remain unverified.

- [x] **P1.1 follow-up: overlap geolocation evidence boundary.** Reference
  annotation contains 63 geolocation nodes at only stored rows 0, 1508, 3016
  (21 range nodes each). Compared overlap rows are first 1366..1483 and second
  1533..1650; no direct geolocation grid row occurs inside either interval.
  Range-dependent grid time span is about 0.000201 s and is explicitly retained.
  Shared interpolation/nearest burst-centre times cannot independently verify
  duplicate-overlap pixel correspondence. This absence is an evidence gap,
  not proof of invalid imagery or an ESD defect. Independent orbit/range-Doppler
  or separately justified source geometry remains open. Evidence:
  `work/snap-windows-pair-20261009/overlap-geolocation-evidence-20261009.json`.
  No scientific gate or processor setting changed.

- [x] **P1.1 follow-up: overlap scatter across processor stages.** Reused
  integrity-checked nearest-time mapping and compared back-geocoded, ESD-corrected
  raw reference*conjugate(secondary), and flat-Earth-subtracted IFG. On the
  same 74,374 common finite nonzero pairs, wrapped RMS differences are
  1.449507 / 1.445728 / 1.445505 rad, respectively. Broad scatter is already
  present before ESD; this diagnostic does not identify physical cause or
  establish that pair geometry/gauge is correct. Per-epoch phase and exclusions
  are also retained. Evidence: `work/snap-windows-pair-20261009/`
  `overlap-processing-stages-20261009.json` and read-only reproducible script.
  No processor settings, data arrays, acceptance thresholds or scientific
  readiness gates changed; further independent correspondence remains open.

- [x] **P1.1 follow-up: measured nearest-time burst-overlap IFG phase.**
  Reference annotation nearest-time pairs in range columns [10939,11570),
  overlapping valid rows: 74,374 finite nonzero pairs; 84 zero pairs excluded,
  no nonfinite pairs. Wrapped phase(second)-phase(first): circular mean
  +0.0404569 rad, RMS about zero 1.44550 rad, p99 absolute 3.07808 rad;
  unit-phasor concentration 0.324057 (not SAR coherence). Broad scatter is
  retained without scientific acceptance. Overlap is outside user AOI in
  azimuth; only range-column span matches. Pair geometry, secondary validity,
  deramp/resampling gauge and parent-SLC equality remain independently
  unvalidated. Evidence: `work/snap-windows-pair-20261009/burst-overlap-phase-20261009.json`.
  Windows phase/deburst tests: 28 passed.

- [x] **Windows launcher failure contracts and quick start.** Added
  root `START_WINDOWS_UK.md` with launch/stop, occupied-port and missing-Python
  instructions and actual feature boundaries. Launcher checks required source
  files and localhost port availability before starting. Three native Windows
  tests confirm missing Python, occupied port and out-of-range port fail
  explicitly. Evidence: `work/windows-launcher-errors-20261009.xml`.
  Port preflight does not remove the race before Uvicorn bind; Uvicorn failure
  still returns a nonzero exit. No system execution-policy changes or new
  dependency installations. Clean-machine setup remains unvalidated.

- [x] **Windows package isolation and launcher.** Installed the offline
  wheel into a separate work folder; explicit source-fallback prevention
  confirms API import from the installed package. Health/UI/report JS return
  200 and unfinished processing remains 501. Added `scripts/start_windows.cmd`
  and `.ps1`: choose local venv or explicit PythonPath, bind localhost only,
  validate dependencies and keep server in the terminal for Ctrl+C shutdown.
  CMD wrapper uses process-scoped execution policy; system policy unchanged.
  Actual launcher tested at 127.0.0.1:8057 then stopped. Evidence:
  `work/package-check-20261009/installed-package-validation.json` and
  `work/windows-launcher-validation-20261009.json`. Existing dependencies reused;
  clean-machine installation and scientific accuracy remain unvalidated.

- [x] **Accumulated Windows regression and package validation.** Full
  Python suite: 477 passed, 3 opt-in/unsupported checks skipped (17.17 s),
  evidence `work/full-regression-20261009.xml`. Wheel built offline with
  existing bundled setuptools/wheel because runtime venv lacks build backend;
  no runtime dependencies changed. New raster modules, CLI and report-viewer
  assets match source bytes inside wheel; direct wheel import and diagnostic
  CLI help pass. Evidence: `work/package-check-20261009/validation.json`.
  This is native Windows code/package validation, not clean-machine setup,
  independent SAR accuracy, Linux/macOS CI or deployment acceptance.

- [x] **P1.1 follow-up: bind UI integrity evidence to the loaded report.**
  Local viewer accepts an optional verify-raster-report JSON and compares its
  report_sha256 to SHA256 of the exact loaded report bytes using Web Crypto.
  Unknown statuses, mismatched digest and inconsistent checks fail. Changing
  the report clears verification state; async selections cannot attach stale
  results. UI labels verification as historical, not current file rehashing
  or scientific accuracy. Native Windows Chrome real paired reports pass,
  no page errors or HTTP requests. Evidence: `work/diagnostic-verification-view-20261009/`.
  JavaScript contracts: 16 assertions passed.

- [x] **P1.1 follow-up: local diagnostic report viewer.** Existing local UI
  now imports a bounded raster-support JSON file in the browser and displays
  AOI/signal/zero-amplitude/NoData counts with explicit grid and scientific
  limitations. Counts and raster dimensions must reconcile; unknown report
  types, invalid counts and unsupported grid status are rejected. Text is
  rendered using textContent; the report is not uploaded or interpreted as
  current-file integrity verification. Existing metadata search is preserved.
  Native Windows Chrome: real report rendered (40,995 signal / 7 zero / 0
  missing), invalid report rejected, no page errors or HTTP network requests.
  11 JS assertions passed. Screenshot and fresh browser validation:
  `work/diagnostic-view-20261009/`. Python SAR/API runtime remains unchanged.

- [x] **P1.1 follow-up: raster report input verification.** Added
  `verify-raster-report REPORT --input-root ROOT --output VERIFICATION`.
  Bounded raster diagnostic evidence (.img/.hdr/.json) is rehashed only inside
  explicitly supplied roots; changed/missing files get per-input reason codes
  and a nonzero CLI exit. Reports and evidence cannot be overwritten by the
  verification output. Hash matches do not authenticate an editable report or
  establish transitive processor/scientific validity. Real exported-mask
  diagnostic: all three input hashes match. Evidence: `work/snap-windows-pair-20261009/`
  `raster-report-verification-20261009.json`. Windows: 48 targeted tests passed.

- [x] **P1.1 follow-up: explicit raster NoData contract.** Raster command
  now honours ENVI `data ignore value` and optional `--signal-nodata` /
  `--phase-nodata`; conflicting declarations fail, signal flags 0/1 cannot be
  NoData, and undefined values still fail. Missing signal inside AOI produces
  an INCOMPLETE diagnostic and separate counts; finite phase sentinels are
  excluded from usable numeric support. NaN declarations serialize as strings.
  GDAL WGS-84 north-up UTM map info with implicit metre units is supported only
  with matching verified metric CRS. Exact affine checks remain unchanged.
  Real exported mask converted to float32 ENVI: 40,995 signal-present, 7 zero
  amplitude, 0 inside NoData, 2,882 outside NoData=255. The GDAL header rounds
  affine origins during serialization; its own explicitly declared grid is
  retained, rather than accepting a mismatch against the original SNAP grid.
  Evidence: `work/snap-windows-pair-20261009/cli-exported-mask-nodata-20261009.json`.
  42 native Windows raster/CLI tests passed; no scientific acceptance claim.

- [x] **P1.1 follow-up: ENVI metadata grid alignment.** Raster diagnostic
  command now checks available map info and WKT against the declared CRS and
  affine transform; optional `--require-georeferencing` rejects missing header
  georeferencing. Supported contract: north-up WGS84 UTM in metres, fractional
  one-based tiepoints. Pixel/half-pixel shifts, wrong zone/CRS, malformed or
  duplicate metadata, mixed missing/present metadata and unsupported rotation
  are rejected. Metadata-free legacy use remains explicitly labelled
  CALLER_DECLARED_NOT_VERIFIED. Real mask/phase headers pass strict mode:
  ENVI_HEADER_GRIDS_MATCH_DECLARATION, 40,995 signal-present / 7 zero amplitude.
  Evidence: `work/snap-windows-pair-20261009/cli-raster-grid-verified-20261009.json`.
  30 native Windows raster/CLI tests passed after UTF-8 fixture correction.
  Header consistency does not establish independent physical geolocation.

- [x] **P1.1 follow-up: reusable offline raster support CLI.** Added
  `raster_diagnostics.inspect_raster_aoi_support` and CLI
  `inspect-raster-aoi-support SIGNAL_ENVI GRID_JSON --phase-band PHASE_ENVI
  --output REPORT_JSON`. The declared grid requires exactly aoi/crs/geotransform;
  binary signal flags must be 0/1, input sizes are bounded and hashes retained.
  Phase zero and zero complex amplitude are counted separately. Optional phase
  dimensions must match; alignment/provenance is explicitly caller-declared.
  Real Windows CLI report reproduces 41,002 AOI centres, 40,995 signal-present
  and 7 zero amplitude. Evidence: `work/snap-windows-pair-20261009/`
  `cli-raster-aoi-support-20261009.json`. 20 raster/CLI tests passed.
  This is offline diagnostic access, not automatic processing or scientific
  acceptance; approved ISCE2 chain and P1.1 scientific boundary remain open.

- [x] **P1.1 follow-up: canonical raster AOI membership.** Added bounded
  `raster_support.aoi_pixel_centre_mask`: strict WGS84 polygon membership,
  hole exclusion, all six affine coefficients including rotation, validated
  CRS/geometry and a 16-million-cell allocation cap. It does not certify SAR
  phase validity or geographic accuracy. The real retained TIFF gives 41,002
  centres using both original GDAL rectangle logic and the canonical helper;
  membership differences are zero, including comparison to the exported
  signal mask. Historical 41,001 was assigned by finalize_aoi_quality.py from
  a coherence comparison; that comparison's upstream count remains unverified.
  Historical reports preserved. Evidence: `work/snap-windows-pair-20261009/`
  `aoi-membership-reconciliation-20261009.json`. Windows: 38 tests passed.

- [x] **P1.1 follow-up: propagated diagnostic complex-signal mask.** Native
  SNAP BandMaths -> nearest-neighbour Terrain-Correction -> AOI Subset ran
  successfully (exit 0, 17.813 s). Source I/Q is audited finite, so mask 1
  denotes nonzero complex amplitude, 0 zero amplitude. Repeated phase and
  coherence match the retained 212x207 TIFF exactly (0 component mismatches).
  Current AOI membership: 41,002 centres, 40,995 signal-present, 7 zero
  amplitude; 2,882 outside-AOI centres get explicit NoData. New immutable
  diagnostic exports: `user-aoi-complex-signal-mask.tif` (0/1/255 NoData)
  and `user-aoi-phase-coherence-signal-masked.tif` (NaN NoData), under
  `work/snap-windows-pair-20261009/`. Both were read back and checked.
  Evidence: `aoi-signal-mask-export-20261009.json`. Process freshness guard
  corrected to inspect files recursively, excluding the vector_data folder;
  original status preserved. This is signal presence, not a scientific
  quality/layover/shadow mask, geographic accuracy or deformation validation.

- [x] **P1.1 follow-up: AOI zero provenance and GeoTIFF semantics.** All 41,000
  annotation-grid sampled source/target I/Q components match. The 12 zero
  centres represent 10 unique pixels and are already zero before Deburst:
  six centres have zero corrected reference amplitude, six zero secondary
  amplitude; none has both inputs nonzero. Original acquisition/resampling
  cause remains open. Reports: `aoi-zero-provenance-20261009.json` and
  `geotiff-support-semantics-20261009.json` under `work/snap-windows-pair-20261009/`.
  The retained TIFF has no GDAL NoData tag and keeps finite values outside
  the AOI. Historical `phase_valid_fraction=1` means finite numeric support,
  not physical phase validity. Fresh UTM membership counts 41,002 centres
  versus historical 41,001 (explicit unresolved one-centre discrepancy);
  seven phase values and three coherence values are numeric zero. Numeric
  phase zero is not synonymous with zero complex amplitude or NoData.
  Terrain-corrected and annotation grids are not traced one-to-one.

- [x] **P1.1 follow-up: sampled AOI vs Deburst clipping.** The retained 2 km AOI
  was sampled at 10 m in local AEQD: all 41,000 centres lie inside the copy
  rectangle; none unlocated or outside the raster. Target rows 792..959,
  columns 10939..11569; minimum margins top/bottom/left/right 768/1865/9745/14016
  radar pixels. 40,988 sampled values are finite nonzero, 12 finite zero,
  none nonfinite; 34,631 unique target pixels. This sampled diagnostic does
  not certify full polygon coverage, geolocation accuracy or deformation.
  Evidence: `work/snap-windows-pair-20261009/aoi-deburst-support-20261009.json`;
  reproducible read-only script checks preceding evidence hashes first.

## Complete Deburst target accounting — 2026-10-09

`inspect_deburst_border_support` scans the entire supplied I/Q target row by row,
counting finite nonzero, finite zero and nonfinite samples separately inside and
outside a declared half-open copy rectangle. Unexpected nonzero/nonfinite border
values are reported with the first coordinate; zeros are never phase evidence.
Dimensions, work and bounds are checked. This complements the exact row-copy
comparer without adding a geometric acceptance threshold.

On the retained single-IW2 Windows target (2849×25820), processor metadata-derived
positive ratios truncate to rows **[24,2825)** and columns **[1194,25586)**.
The unrounded first/last row ratios are approximately 24.99997677/2824.99998469;
the last column ratio is approximately 25585.99999999998. These floating boundary
effects are retained and documented, rather than rounding indices to alter the
observed copy bounds. They describe processor metadata consistency, not an
independent physical valid-sample footprint.

All **73,561,180** target sample centres are accounted for:

- **68,321,992** inside the copy rectangle compare exactly with their allowed
  mapped source complex components; zero mismatches, including the previously
  declared one-row seam timing ambiguity. **68,299,399** have finite nonzero phase
  support, and **22,593** are equal zero samples.
- **5,239,188** outside samples are all finite complex zeros; no unexpected
  nonzero or nonfinite values were found.
- **1,214,857** finite nonzero mapped source samples exist outside the copied
  rectangle and are clipped in the target. This count is retained explicitly;
  these source samples have not independently been established as physically
  valid, and unselected overlapping source burst rows are not included.

Evidence: `work/snap-windows-pair-20261009/deburst-border-audit-20261009.json`,
with original floating index ratios, copy selections, whole-target support counts
and source/target/annotation/DIMAP hashes; retained script `check_deburst_borders.py`.
Status `DEBURST_FULL_TARGET_ACCOUNTED_NOT_INSAR_READY` means exact copy/padding
accounting only. It does not mean every source sample survived or certify seam
continuity, independent geolocation or original parent-SLC equality. No new SNAP
execution or input download occurred. Native Windows targeted regression:
**57 passed**, JUnit `work/p11-deburst-border-tests-20261009.xml`.

## Single-IW2 Deburst copy audit — 2026-10-09

`deburst_diagnostics.py` predicts nearest source rows from relative annotation
burst start times and target azimuth spacing, selecting across adjacent burst
overlap at the midpoint of their nominal time intervals. The default exact
midpoint uses the earlier burst. A caller-declared timing uncertainty retains
both candidates only at ambiguous seam times; it never searches arbitrary source
rows for a better match. Unsupported time gaps remain incomplete. The streaming
component comparator is bounded, uses exact signed values, counts nonfinite
values as mismatches and distinguishes equal zeros from nonzero phase support.

The retained Windows experiment uses annotation timestamps serialized at
microsecond precision and a declared 1 microsecond uncertainty at the seam,
verified matching target time origin/interval, a single IW2 swath and the explicit
interior rectangle target rows [26,2823), columns [1200,25580). All
**68,190,860** compared complex samples match source IFG I/Q exactly;
**68,169,669** have finite nonzero phase support. One target row, **1424**, is
timing-ambiguous and matches **source row 1591** of the second burst. The alternate
source is reported, not treated as a uniquely predicted result. Nonambiguous
rows use only the time-predicted source row.

Evidence: `work/snap-windows-pair-20261009/deburst-copy-audit-20261009.json`,
retaining every row selection, source/target band/header/annotation/DIMAP SHA256;
script `check_deburst_copy.py`. The mapping rule was checked against the
[SNAP operator source](https://github.com/senbox-org/microwave-toolbox/blob/master/sar-op-sentinel1/src/main/java/eu/esa/sar/sentinel1/gpf/TOPSARDeburstOp.java)
and against the local SNAP 13 outputs. This is processor-copy consistency, not
independent physical validation. Clipped borders and the full target raster are
outside the declared comparison rectangle; no artificial padding is compared as
phase evidence. Existing seam phase differences, geometric accuracy,
terrain-correction effects and original parent-SLC equality remain unvalidated.
No new processing or downloads were required. Native Windows regression:
**49 passed**, JUnit `work/p11-deburst-tests-20261009.xml`.

## Post-ESD interferogram algebra audit — 2026-10-09

`phase_diagnostics.py` provides bounded array diagnostics for
`reference * conjugate(secondary) * exp(-i * flat_earth_phase_rad)`. It preserves
signed complex inputs, reports circular phase differences and relative amplitude
differences, counts excluded zero/nonfinite support, rejects empty support,
shape mismatch and arithmetic overflow, and invents no acceptance tolerance.
The ENVI reader's float32 support is explicit opt-in for diagnostics; exact
SAFE/split/orbit comparison continues to require int16.

The existing interferogram metadata specifies flat-earth subtraction=true,
topographic subtraction=false, polynomial degree 5, 501 estimation points and
orbit degree 3. A native SNAP 13 graph on the corrected stack exported the same
IFG and its flat-earth phase in the bounded source rectangle x=12000, y=900,
width=128, height=1200, spanning the two storage burst regions. No new input
download, DEM or full-size raster product was needed. Native exit 0, elapsed
10.89 s. The repeated IFG has **zero complex-component mismatches** against the
same rectangle of the retained IFG.

Of 153,600 stored sample centres, **152,280** were finite/nonzero and compared;
excluded support is explicitly recorded. Independent NumPy algebra yields
phase RMS **0.0000700520 rad**, max absolute **0.0001220921 rad** and p99 absolute
**0.0001208118 rad**. The exported float32 flat-earth phase has maximum half-ULP
**0.0001220703 rad**; IFG float32 output rounding also contributes. Maximum relative
amplitude difference is **5.9025e-8**. These numbers describe numerical agreement
with a supplied processor correction, not a physical displacement error.

Evidence and per-burst-region diagnostics:
`work/snap-windows-pair-20261009/interferogram-algebra-audit-20261009.json`,
with input/band/header/graph/process SHA256; reproducible summarizer
`check_interferogram_algebra.py` and `phase-audit-subset.xml` are retained there.
The orbit-derived flat-earth polynomial is supplied by SNAP, not independently
recomputed. Coregistration accuracy, original parent-SLC phase preservation,
deburst/terrain-correction effects and InSAR readiness remain unvalidated.
This is a diagnostic increment, not a replacement processing engine.
Native Windows numerical/IQ/ESD tests: **40 passed**, JUnit
`work/p11-ifg-algebra-tests-20261009.xml`.

## Apply-Orbit-File sample preservation — 2026-10-09

The exact SAFE/ENVI comparer now accepts an explicit `target_stage='orbit'`
(`--target-stage orbit` in CLI); the existing split default and status remain
compatible. Stage labels are caller declarations and do not verify the processing
graph. No support for resampling stages or numerical tolerance was introduced.

On the retained native Windows pair, all **77,873,120 reference** and
**77,894,232 secondary** complex samples after Apply-Orbit-File equal the original
assembled SAFE samples exactly, with **zero mismatches**. Reports and full input
hashes: `work/snap-windows-pair-20261009/reference-orbit-sample-equality-20261009.json`
and `secondary-orbit-sample-equality-20261009.json`.

The retained offline script `check_orbit_metadata.py` also inspected primary DIMAP
metadata: reference orbit vectors changed from 16 to 25 and secondary from 19 to
25; all position/velocity fields are finite, times strictly increase, and vectors
bracket each complete acquisition interval. Acquisition start/end times are
unchanged. Both labelled POEORB filenames contain validity intervals covering
the corresponding scene times. Evidence: `orbit-metadata-audit-20261009.json`.
These are metadata interval checks; the original orbit EOF archive, authenticity
and physical accuracy were not independently verified. No P1.2 implementation
or InSAR acceptance is claimed, and post-resampling phase checks remain open.

Native Windows regression: **80 passed, 1 skipped**, JUnit
`work/p11-orbit-sample-tests-20261009.xml`; short temporary path `work/iq-orbit`.

## Exact SAFE/SNAP split I/Q comparison — 2026-10-09

`sample_equality.py` and CLI `compare-safe-snap-samples` stream every stored
complex-int16 TIFF row and compare signed I and Q exactly with supplied SNAP
split ENVI bands. No phase wrapping, amplitude-only comparison, crop, gain,
offset or numerical tolerance hides differences. Supported input is deliberately
limited to one uncompressed TIFF page, one strip per row, SampleFormat=5/32 bits,
and matching unscaled single-band int16 ENVI dimensions. Row width and total work
are bounded; duplicate header fields, truncated bands and changed inputs fail.
Byte order is respected. File SHA256 evidence includes TIFF, both bands and headers.

Real native Windows results: reference 3016×25820 = **77,873,120** complex samples;
secondary 3016×25827 = **77,894,232**; **zero mismatches** on both, including stored
samples outside annotation valid support. Reports:
`work/snap-windows-pair-20261009/reference-sample-equality-20261009.json` and
`secondary-sample-equality-20261009.json`. Status
`SAFE_SNAP_SPLIT_SAMPLES_EQUAL_NOT_INSAR_READY` establishes only ingestion equality
against the supplied assembled SAFEs. It does not independently prove equality
with unavailable original parent-SLC data or preservation through co-registration,
interferogram formation, debursting or terrain correction. P1.1 remains open.
Targeted native Windows tests: 78 passed, 1 skipped; JUnit
`work/p11-sample-equality-tests-20261009.xml`.
The final suite uses `--basetemp work/iq-final`: the earlier long temporary path
failed one existing assembled-SAFE fixture on Windows; rerunning unchanged tests
with the short path passed. No scientific threshold or test assertion was weakened.

## ESD process-status guard — 2026-10-09

`snap_diagnostics.snap_run_diagnostic_status` now requires explicit zero integer
exit code, `timed_out=false`, `outputs_fresh=true` and `source_dimap_unchanged=true`
before labelling a post-correction estimate complete. Missing legacy fields,
timeouts, stale outputs and changed inputs remain partial. Boolean exit codes
and string/integer substitutes for boolean evidence are rejected. The retained
experiment summarizer uses this helper; no processing engine or scientific gate changed.
Native Windows: **21 passed**, JUnit `work/p11-esd-status-tests-20261009.xml`.

The confirmed earlier run's retained output mtimes were checked against its
process interval and the input DIMAP against the original import SHA256, then
explicit freshness/source flags were added retrospectively. Original status and
comparison files are preserved as `*-before-status-guard.json` alongside the
current reports. No new radar processing or downloads were necessary.

## Post-correction ESD experiment — native Windows, 2026-10-09

SNAP 13.0.0 re-estimated shifts on the retained `esd-corrected.dim` input using
`Enhanced-Spectral-Diversity`, Periodogram, coherence threshold 0.3, ten overlap
blocks, 512×512 range correlation windows, oversampling 128 and `Inv Quadratic`
weights, matching the initial experiment. The final graph uses
`doNotWriteTargetBands=true`, reads the already corrected complex bands, and
writes only SNAP's shift reports, without a second full raster product or downloads.

Confirmed process exit **0**, elapsed **73.94 s**, captured directly through
Python subprocess rather than inferring success from Windows PowerShell stderr.
Earlier PowerShell launches returned shell status 1 despite numeric reports and
no explicit computation error; their actual native process exit was not captured.
A tiny 32×32 diagnostic output was also attempted while investigating that
ambiguity; it is not used as a validated product. The final estimate-only run is
the authoritative process evidence.

| Estimate (pixel) | Before correction | Re-estimated after correction |
| --- | ---: | ---: |
| Range | +0.0234375 | +0.00390625 |
| Azimuth | +0.0017768152 | +0.000005083905196109349 |

Ten printed post-correction azimuth block values have maximum absolute magnitude
0.000528 pixel (TXT precision 0.000001 pixel). Original signs are retained; block
values need not average to the weighted overall estimate. The original DIMAP
SHA256 still matches the earlier import. The report is
`work/snap-windows-pair-20261009/post-esd-comparison-20261009.json`, status
`POST_CORRECTION_ESD_ESTIMATED_NOT_INDEPENDENTLY_VALIDATED`. Raw shift JSON/TXT,
graph, process log/status and an offline summarizer are retained alongside it.

This is a same-processor residual estimate over the assembled IW2 overlap, not an
AOI-specific independent geometric check or phase preservation proof. Range
cross-correlation is quantized; ratios are not physical accuracy improvements.
No millimetre accuracy, displacement, acceptance threshold or P1.1 completion
is inferred. The next scientific gap is independent geometric/phase validation
and comparison against the original parent-SLC data, which are not available locally.
No runtime processing module or architecture was changed in this experiment.

## Offline SNAP ESD metadata import — 2026-10-09

`snap_diagnostics.py` and CLI `inspect-snap-esd` import the five pair/swath
ESD measurement sections from bounded, entity-free DIMAP XML. Explicit pixel
units, finite values, required fields, list counts, unique indices and matching
swaths are checked. SNAP's separate Network section is not imported. No raster
or external reference is opened; the supplied metadata is not independently verified.
Original signed estimates and source SHA256 are retained; no threshold or science
gate is introduced. This does not replace the approved processing architecture.

Real Windows evidence: `work/snap-windows-pair-20261009/esd-import-20261009.json`,
one IW2 pair, two range/azimuth burst records, one overlap and ten blocks;
overall shifts +0.0234375 range and +0.0017768152 azimuth pixel. Negative overlap
and block values are preserved, without reinterpreting their sign as displacement.
Status: `SNAP_ESD_ESTIMATES_IMPORTED_NOT_INSAR_READY`; independently measured
post-correction residuals and phase preservation remain unvalidated.
Targeted native Windows regression: 96 passed, 1 skipped; JUnit evidence
`work/p11-esd-tests-20261009.xml`. The initial sandbox attempt failed on pytest
temporary-directory ACLs (WinError 5), then the same tests passed outside that limit.

Snapshot: M0.2 / 0.3.0 + Codex handoff. Це не нова архітектура.

## CDSE provider increment

`src/insar_monitor/providers/cdse.py` is now an explicit, independent CDSE
Sentinel-1 Burst adapter. It supports public OData burst search, platform and
ASCENDING/DESCENDING filters, AOI intersection, bounded OData pagination, UUID
metadata validation, local credential to Keycloak token exchange, one-burst and
explicit two-orbit pair downloads. Redirects are disabled
and replayed only to allowlisted CDSE hosts with the bearer token preserved.
The trusted redirect policy includes HTTPS subdomains of the official
`dataspace.copernicus.eu` domain used by the burst service.
Archive size, content type, ZIP magic, SHA-256, and temporary-file publication
checks are enforced. No automatic ASF fallback, full-SLC download, or
scientific/SAFE validation claim was added.

The CLI exposes `cdse-search`, `cdse-download-burst`, and
`cdse-download-orbit-pair`; credentials are read
from local `CDSE_*` environment variables or hidden terminal prompts and are
never written to evidence. `validate-burst-archive` reuses the SAFE structural
validator and requires a selected scene identity. Contract coverage is in
`tests/test_cdse.py`; one retrieved S1B burst has passed this validator, without
claiming scientific readiness. P0.3 evidence, archive/hash/SAFE byte counts, CRC and
I/Q spot-read limits are recorded in `docs/P0_VALIDATION_20261008_UK.md` and
`work/p03-20261008/cdse-single-burst-validation.json`.

An explicit ASC/DESC CDSE pair was subsequently downloaded and structurally
validated from the user's AOI search. Both ZIP CRC checks and catalogue identity
cross-checks passed. Per-burst SAFE/TIFF reports and limitations are recorded in
`docs/CDSE_ORBIT_PAIR_VALIDATION_20261008_UK.md`. This remains two individual
bursts, not a complete multi-burst AOI acquisition or a scientifically validated
cross-orbit InSAR pair.

P0.4 environment verification on 2026-10-08: a fresh `.venv-p04` was created with
Python 3.12.14 and `requirements-dev.txt` installed successfully from the local
package cache. `pip check` reported no broken requirements; `scripts/check_project.py`
passed and the full suite passed (321 passed, 3 skipped) from that clean environment.
The repository report is `work/p04-check-clean-20261008-final.json`. Browser smoke passed
both in installed Chrome (`work/p04-browser-smoke-20261008-final/`) and in the Playwright-
managed Chromium (`work/browser-smoke-20261008T115250Z/`) without a system-browser override.
The first GitHub run passed Windows and Docker but failed Ubuntu and macOS. The Ubuntu
log showed CSP blocking `page.wait_for_function` because it evaluates a JavaScript string;
the script now waits with a Playwright text locator instead. This fix passed local
Playwright smoke on managed Chromium (`work/browser-smoke-20261008T133236Z/`), with
`pip check`, `scripts/check_project.py`, and pytest (321 passed, 3 skipped) also passing.
No live search or download was attempted. The script accepts fresh output paths and uses
a unique `work/` directory by default. Playwright is pinned as the `browser` optional
extra included in `requirements-dev.txt`; it is installed only in the ignored local
`.venv-p04`. The default Windows temporary directory was inaccessible to the sandbox,
so bootstrap, tests, and browser process launch needed an approved elevated runner.
`.github/workflows/p04-validation.yml` defines the Python/browser test matrix for
Ubuntu, Windows and macOS plus a separate Docker build. The user's second GitHub Actions
run (commit `533471c`) passed, but a later commit exposed that the workflow invoked the
duplicate `scripts/browser_smoke.py`, which still used the CSP-blocked JavaScript wait.
Commit `36a5869` fixed that executed copy. GitHub Actions run #4 passed all
Linux/Windows/macOS Python/browser jobs and the Docker image build, closing the remote
platform matrix and Docker checks. This successful run is the remote evidence for the
final smoke-test source.
P0.4 is complete.
P1.1 is in progress. An offline `prepare-multiburst` command now validates the
integrity-checked subset plan, requires a passing metadata-footprint AOI check, verifies
one complete stack/epoch, checks burst/granule identity and contiguous identifiers, and
prepares an explicit all-granule request for the upstream `burst2safe` CLI. It does not
execute the command or download data. Bounded execution/cache quotas, annotation-based
cross-slice continuity, parent-SLC sample comparison, and valid-sample AOI coverage remain
open; `scientific_readiness` stays `NOT_VALIDATED`.
On Python 3.12.14, the nine new offline contract tests pass, the full suite passes
(329 passed, 3 skipped), and `scripts/check_project.py` passes. The suite required a
short Windows temp path to stay below the machine's path-length limit. No authenticated
download, SAFE assembly, or live provider check was run in this increment.
The next offline increment adds `prepare-multiburst-pair`, which validates a
reference/secondary candidate from one stack and prepares separate `burst2safe` argv
for both epochs. It rejects cross-direction/cross-relative-orbit mixing, mismatched
ordered full-burst IDs, cross-polarization pairs, reversed acquisition chronology, and
epochs spanning over two minutes. ASCENDING and DESCENDING remain independent stacks;
they are not paired into one interferogram. The JSON status remains
`MULTIBURST_PAIR_PREPARED_NOT_EXECUTED` / `NOT_VALIDATED`; no download or SAFE assembly
is executed. Four new offline contract tests pass, 13 total in `tests/test_multiburst.py`.
Annotation-level cross-slice continuity and valid-sample AOI coverage remain open.
The next increment adds offline `validate-multiburst-safe` for one assembled SAFE and
`validate-multiburst-pair` for the two assembled epochs. They check ordered burst IDs and
times, annotation/header identity, dimensions and complex TIFF layout, per-burst valid-sample
vectors, manifest/checksums, and matching pair layout. Both report structural validation only;
neither proves parent-SLC equality, spatial continuity, AOI valid-sample coverage or InSAR
readiness. CI run #6 passed the single-epoch validator, run #7 passed the pair validator,
and run #8 passed the CLI-level pair-plan test on Linux/Windows/macOS plus Docker build.
Seven targeted synthetic tests pass locally for this validator increment. CI confirms the
code contract, not provider output or science. No real multi-burst SAFE was assembled or
checked, and `burst2safe` is not installed in the current local environment. Continuing
toward spatial-continuity/AOI coverage requires a real assembled SAFE and explicit measurable
acceptance criteria; processor readiness remains blocked until those checks exist.

The next increment adds the explicit CLI command `assemble-multiburst-pair`. It executes
the two prepared `burst2safe` granule lists sequentially with `shell=False`, local inherited
credentials only, a new-output-path requirement, deadline/disk-reserve/output-size guards,
and no retained upstream console logs. It validates each resulting SAFE and then the pair;
failure reports retain safe reason text and partial outputs without recording credentials.
No HTTP route starts this network action. The upstream executable must be installed in a
separate SAR environment and supplied on PATH or via `--executable`. Local targeted tests:
54 passed, 1 skipped, with six pre-existing archive-cleanup tests deselected after they hit
Windows `WinError 5`; the checker passes. CI run #11 passed for Linux, Windows, macOS, and the Docker build.
No authenticated acquisition or actual SAFE assembly was performed. Parent-SLC equality,
spatial continuity, AOI valid-sample coverage, phase/ESD and InSAR readiness remain open.
The local `doctor` report now includes a non-secret multi-burst preflight: whether
`burst2safe` resolves on PATH and whether an Earthdata token, username/password pair, or
`.netrc` appears configured. It does not validate credentials or perform a download. Nine diagnostics/CLI tests pass;
this preflight-only follow-up has not yet run in CI.

Live-data follow-up on 2026-10-09: the user assembled and locally validated a real two-burst
SAFE pair for the same ascending relative orbit and ordered burst IDs, with Sentinel-1B as
reference (2021-01-01) and Sentinel-1A as secondary (2021-01-07). The pair validator was
corrected to allow cross-platform A/B pairs on the same track and to accept the documented
SLC geolocation-grid endpoint at `line == numberOfLines`. Both SAFE products now pass the
structural checks. Evidence: `work/kyiv-pilot-2km-ascending-20210101-20210107-2burst-final-validation.json`.
This does not close P1.1: parent-SLC sample equality, spatial continuity, valid-sample AOI
coverage, phase/ESD overlap and InSAR readiness remain unvalidated.

A subsequent Windows 10 / SNAP 13.0 diagnostic used the exact AOI from the saved project
request (30.7918–30.8206° E, 50.37835–50.39635° N) at 10 m. It contains 41,001 AOI pixel
centres; phase and coherence are finite across them. Mean coherence is 0.4744, median 0.4758,
and 71.1% of values exceed 0.3. A second 3×3 coherence estimate over the same AOI has mean
0.5917 and median 0.6166, with 87.0% above 0.3. The smaller window has positive estimator
bias, so the two windows are not direct quality-score comparisons. The earlier central-Kyiv
trial crop did not match the request and has been superseded. Rasters and machine-readable
details are in `work/snap-windows-pair-20261009/`. This is a local processing diagnostic,
not independently validated phase/ESD, unwrapped phase, displacement, or scientific readiness.

The next offline increment adds `annotation.burst_overlap_diagnostics` to SAFE validation.
Adjacent valid row cells are intersected in the annotated shared azimuth-time/range-sample
grid using burst timestamps, the azimuth interval and each row's first/last valid sample.
Invalid rows, disjoint range support and merely touching temporal edges contribute no
overlap. A linear sweep uses rational timing arithmetic to avoid false edge overlap.
The common grid assumption follows [Copernicus S1 processing documentation](https://sentiwiki.copernicus.eu/web/s1-processing).
These are annotation support estimates, not geographic or phase-continuity measurements;
no processor acceptance threshold is invented and the existing structural status remains.
For the actual Windows SAFE pair, support is approximately 118 reference and 119 secondary
equivalent azimuth lines (0.242556 and 0.244611 seconds respectively). Fresh evidence is
`work/kyiv-pilot-2km-2burst-overlap-validation-20261009.json`; the prior report is preserved.
Windows/Python 3.12.14: SAFE, multi-burst and overlap tests passed (70 passed, 1 skipped).
The standard pytest temporary folders were blocked by sandbox ACL, so this successful run
used the approved native runner. P1.1 remains open for parent-SLC equality, spatial
continuity, AOI valid-sample coverage and phase/processor-specific validation.

An additional offline command, `inspect-multiburst-aoi-support`, uses the prepared plan's
`query.aoi` after validating both SAFE products against the selected epoch pair. The new
`safe_support.py` module samples AOI interiors on a bounded local metric grid, including
holes, and inversely interpolates geolocation-cell triangles to azimuth time/range sample.
Geolocation timestamps are used instead of concatenated image line numbers across bursts.
The inferred row/sample cells are checked against first/last-valid-sample masks for each
burst; pair support is the intersection of both dates on the same AOI sampling grid.
No extrapolation, implicit grid repair or success fallback is used. Rectangular-grid
completeness, time order, geometry folding and computation-size limits are checked.
This is a piecewise affine annotation estimate with unvalidated geolocation/terrain
accuracy; small gaps between sampling centres can be missed. It does not implement a
processor acceptance threshold or close the exact AOI-area coverage/scientific gate.
The actual Windows pair has 10,200 common supported centres out of 10,200 at 20 m and
41,000 out of 41,000 at 10 m. Neither date has unlocated or invalid-support sample centres.
These local AEQD sampling grids differ from the terrain-corrected GeoTIFF grid; their
centre counts are not expected to match. Evidence and dependency/source hashes are in
`work/kyiv-pilot-2km-aoi-support-20m-20261009.json` and
`work/kyiv-pilot-2km-aoi-support-10m-20261009.json`.
Targeted tests on Windows/Python 3.12.14: 87 passed, 1 skipped; JUnit evidence is
`work/p11-aoi-support-tests-20261009-final.xml`. No new radar download or SAR-engine change occurred.

Усі runtime-файли початкового M0.2 залишені на місці; порівняння hashes записано в
reports/handoff/preservation.json. Повний перелік кожного файла: FILES.md.

| Погоджений шар | Реально наявне | Явний TODO | Джерело |
|---|---|---|---|
| Frontend | src/insar_monitor/web/{index.html,app.js,style.css}, FastAPI /ui/ | frontend/src/: React/Next.js, map, rich results | A1/G1 |
| API/control | api.py, cli.py, models.py, config.py, logging_setup.py | projects.py, execution.py, artifacts.py; planned routes | A1/A2 |
| Acquisition | aoi.py, catalogue.py, http_source.py, stacks.py, planning.py, subset.py, providers/cdse.py (limited) | multiburst.py; ASF/CDSE multi-burst fallback orchestration | B1/D |
| Single-burst IO | download_config.py, transfer.py, ingestion.py, safe_validation.py | real provider acceptance; full epoch/layout validation | ADR_0002/B1 |
| Provenance | provenance.py, replay.py, diagnostics.py | durable distributed run registry | A2 |
| SAR processing | network.py лише graph QA; endpoint 501 | processing/{preprocessing,isce2,sbas,mintpy,stamps,ps,auto}.py | B2-B5/C |
| Geodesy | geometry/reference primitives; controls, datum, matched collocation, reference validation і scoped quality core (2026-11-29) | native extraction, physical acceptance, hotspots і product integration | E/F/G2 |
| Storage | локальні manifests/cache | storage/{postgres,object_store,timeseries}.py, migrations/ | A3 |
| Workers | немає daemon/queue | workers/{scheduler,sar,geodesy,forecast}.py | A1/A2 |
| Publication | metadata table/JSON у current UI | publication.py, results frontend | G1 |
| Forecasting | немає | forecasting/{models,evaluation}.py | G3 |
| Deployment | deploy/Dockerfile для metadata API | окремі SAR images, production orchestration/security | A4 |

## Значення статусів

`IMPLEMENTED_LOCAL`: реальний виконуваний код наявний у межах M0.2; перевірений локально,
але не означає closed live/provider/phase/science gate.
`IMPLEMENTED_LIMITED`: справжня вузька чисельна або compatibility функція; не весь погоджений шар.
`TODO`: тільки docstring/comments і marker, немає алгоритму/контейнера/успішного результату.
`TODO_NAMESPACE`: importable namespace майбутнього пакета, не реалізована служба.
`TEST`: automated tests; synthetic edge cases не підмінюють production data.
`SOURCE_DOCUMENT` / `HISTORICAL_EVIDENCE`: незмінні передані джерела/попередні журнали.
`IMPLEMENTED_TOOL`: локальні засоби перевірки структури handoff, не InSAR calculations.

## Незакриті межі та відомі дрібні неузгодження

Немає успішного live ASF/авторизованого burst SAFE в попередніх доказах, немає PS/SBAS.
`scientific_readiness` залишається NOT_VALIDATED. Будь-які успіхи поза цим потребують нових evidence.
Старий `/health.stage` і description API містять M0.1 як scope metadata HTTP API;
package/API version дорівнює 0.3.0. Це успадкований текст, не proof of M0.1-only source.
Handoff його не змінює та не збільшує номер функціональної версії.

`acquire.py` містить лише legacy command builder та явну відмову для unbounded acquire.
`download-burst` є чинним bounded шляхом; не видаляти запобіжники заради старого command.

TODO-модулі не імпортуються жодним чинним runtime module і не реєструють маршрути/worker.
У них немає прихованих dependency imports або тестових fixtures. Порожні TypeScript modules
не вважаються готовими React components. Повні external engines не встановлюються в API venv.

Детальні числові результати повторної перевірки цього snapshot: docs/HANDOFF_VALIDATION_UK.md.

## Нова перевірка P0.1/P0.2 — 07.10.2026

Windows 10 / Python 3.12.14: встановлено незмінені pinned dependencies;
301 passed, 3 skipped; repository checker, CLI help, pip check і localhost HTTP smoke
успішні. Виправлено два Windows-дефекти: зіставлення SAFE manifest paths та UTF-8
читання completed receipt для кириличних шляхів. Додано regression tests.
Повний dev/io environment потребує Python 3.12+ через tifffile; metadata runtime
зберігає оголошену вимогу Python 3.11+ (окремо тут не перевірений).

Новий live gate PASSED: 7 SLC metadata records, 6 BURST records, 3 ASC/094 epochs,
2 integrity-checked replays з повним збігом результатів і поточного code hash.
DESC не відібраний, requested_directions_satisfied=false. Це успіх metadata pipeline
для доступного ASC-стеку, не підтвердження повноти BOTH або East/Up.
Earthdata відсутній, радарних ZIP/SAFE не отримано; scientific_readiness=NOT_VALIDATED.
Старі звіти незмінні. Деталі: P0_VALIDATION_20261007_UK.md;
evidence: work/p0-20261007/ та work/live-codex-20261007-03/.

P0.3, наступна спроба 07.10.2026: користувацький token-запуск завершився
AuthenticationRequired, 0 asset bytes; старі журнали не містять точної причини.
Локальний helper тепер підтримує --auth password для cookie-login; runtime зберігає
безпечні reason codes/HTTP status без секретів. 305 passed, 3 skipped після зміни.
Фактична Earthdata авторизація і burst SAFE залишаються непідтвердженими.
Докладно: work/p03-20261007/AUTH_DIAGNOSIS.md.

Після двох незалежних HTTP 401 виправлено callback password OAuth на ASF bulk-download
endpoint `https://auth.asf.alaska.edu/login` замість застарілого cumulus callback;
`auth.asf.alaska.edu` додано до allowlist. Код компілюється, project checker PASSED.
Повний privileged pytest повторно не запускався: automatic approval review тимчасово
заблокував зовнішні/поза-sandbox команди через usage limit; sandbox прогін мав 6 passed
і setup PermissionError через Windows temp restrictions. Попередній повний прогін до
цього однопунктового callback fix: 308 passed, 3 skipped.

Після підтвердження браузерного входу та повторного HTTP 401 виправлено ще один
інтеграційний дефект: password bootstrap тепер повторює актуальний ASFSession flow —
спочатку `POST /api/users/find_or_create_token`, потім BasicAuth OAuth GET для
створення `asf-urs` cookie. Токен читається лише в пам'ять; redirect для POST
заборонений, а BasicAuth надсилається тільки на URS. Додано contract coverage для
двох кроків, помилкового JSON і відсутнього access token. Повна локальна перевірка
після зміни: **310 passed, 3 skipped**, `scripts/check_project.py` PASSED,
`py_compile` PASSED. P0.3 ще не закритий: потрібен новий локальний `--auth-only`
запуск користувача.

Історичний проміжний варіант password bootstrap використовував прямий URS OAuth
маршрут ASF HyP3 SDK з callback `cumulus.asf.alaska.edu`; після повторного 401 він
замінений описаним вище актуальним ASFSession двокроковим flow. `BasicAuth`
залишається обмеженим точним URS host. Додано `check_authentication()` та
`--auth-only` у локальний helper; відмови записують лише allowlisted host/status.
Фактичний вхід за виправленим маршрутом ще потребує локального запуску користувачем.

Після нової спроби користувача з двокроковим flow знову отримано HTTP 401 на
`urs.earthdata.nasa.gov`; старий report не містив етапу запиту. Додано безпечне
поле `auth_stage` (`EARTHDATA_TOKEN`, `ASF_OAUTH_COOKIE` або `ASF_BURST`) до
наступних evidence, щоб відокремити відмову Earthdata від ASF cookie/EULA.
Нова спроба зафіксувала `EARTHDATA_TOKEN` + HTTP 401; production ASF application
вже авторизований і production ASF EULA прийнятий у браузері; додаткові MERIS/
Sentinel угоди не є причиною 401. Наступна дія — виправити truthful Study Area
профілю на `Land Processes`, повторно ввійти в Vertex і перевірити `--auth-only`.
# Local orbit/geometry feasibility audit — 2026-10-09

Raw duplicate overlap sample check — 2026-10-10:
`work/snap-windows-pair-20261009/raw-overlap-samples-20261010.json` compares
2,877,659 nonzero, annotation-supported raw reference SLC pairs over all range
columns. Magnitude correlation is 0.514 overall (0.439 over the AOI-matched range
span); median amplitude ratio is 1.008 overall. A diagnostic secondary azimuth
row search from −3 to +3 peaks at zero shift (0.514); adjacent shifts score
0.405 and 0.407. This is real signal-content evidence supporting the annotation
nearest-time duplicate-row mapping within this raw reference acquisition.
It does not independently prove reference-to-secondary mapping, absolute
geolocation, or processed interferogram phase. Raw complex coherence is 0.0099,
consistent with phase ramps requiring a separate TOPS phase treatment; it is not
interpreted as a quality verdict. This remains a diagnostic without acceptance
thresholds; scientific validation stays open.

Local terrain follow-up — 2026-10-10:
`work/snap-windows-pair-20261009/srtm-overlap-geometry-20261010.json` samples
the cached 3-arcsecond SRTM tile covering 30–35E, 50–55N and the cached 15-arcminute
EGM96 grid. It solves nine selected overlap coordinates with interpolated SRTM
orthometric height plus EGM96 geoid height. The sampled SRTM heights are 111–122 m;
resulting ellipsoidal heights are 136–147 m. Range-equation residuals are at most
1.25 micrometres and zero-Doppler distance residuals at most 12 nanometres; these
are numerical solver residuals only. Pair locations differ by about 11.5 micrometres
because paired times differ by only 1.7 ns under the same reference-orbit/range
model. This near identity is imposed by shared equations and is not independent
pixel correspondence. Terrain data coverage and vertical conversion were computed,
but their accuracy and match to the earlier processing settings are unverified.
P1.1 remains open; no phase or physical accuracy claim follows.

Conditional overlap solver — 2026-10-10:
`work/snap-windows-pair-20261009/conditional-overlap-geometry-20261010.json`.
Nine selected nearest-time/same-column overlap pairs (three rows, three columns)
were solved against reference orbit range and zero-Doppler equations on WGS84
at assumed ellipsoidal heights 0 and 170 m. All 36 individual solutions converged.
Maximum paired ECEF separation is 0.00001150 m; this is expected under the shared
orbit/time/range model, not independent radar-sample correspondence. Changing
the assumed height shifts the resulting 3D point by up to 273.054 m, including
the height component; these heights are sensitivity scenarios, not measured
terrain. The samples are outside the user AOI azimuth interval. Supplied DEM
support, height datum and upstream timing corrections are not established by
this solver. No phase preservation, physical accuracy or gate acceptance is
claimed. All raster inputs remain unchanged.

Conditional numeric grid diagnostic — 2026-10-10:
`work/snap-windows-pair-20261009/conditional-grid-geometry-20261010.json`.
All 126 supplied grid nodes were evaluated using WGS84 ECEF coordinates under
the explicit unverified hypothesis that annotation height is ellipsoidal and
DIMAP orbit coordinates/velocities are ECEF metres/metres per second. No geoid
correction was applied to annotation height. Eight-point Lagrange interpolation
gives range residuals 0.029069–0.031707 m for reference and 0.000098–0.001492 m
for secondary. Signed velocity-projection RMS is 0.0001293/0.0000514 m/s.
Lagrange versus two-point cubic Hermite position differences are at most
0.000113/0.000063 m. Cubic polynomial reproduction and extrapolation refusal
checks pass; their tolerances are numerical test tolerances, not SAR acceptance.
Small conditional residuals support further investigation of the height
hypothesis, not a confirmed datum or centimetre/millimetre accuracy claim.
These are supplied grid nodes, not independently located overlap pixels;
no direct grid rows sample the compared overlap intervals. No physical gate
is closed, correction is applied, or raster changed.

Reader/orbit follow-up — 2026-10-10:
`work/snap-windows-pair-20261009/installed-reader-orbit-bytecode-20261010.json`
retains installed reader and orbit method instructions plus hashes. Inspected
orbit position/velocity interpolation forms Lagrange product weights from at
most eight selected vectors, accumulating position and velocity separately;
no external timing/atmosphere/geoid correction call occurs in that method.
Actual SAFE-to-split/orbit comparisons pass for both epochs (four products):
first-burst UTC and line interval match exactly, and the declared first-pixel
slant distance equals annotation two-way range time multiplied by c/2 with
zero reported double-arithmetic difference. This narrows the metadata reading
question; it does not establish physical overlap correspondence, orbit-source
accuracy or IPF upstream corrections. No imagery or historical report changed.

Timing follow-up — 2026-10-10:
`work/snap-windows-pair-20261009/installed-timing-bytecode-20261010.json` records
installed SARGeocoding, Sentinel1Utils, AbstractMetadata and ProductData.UTC
methods with module/script hashes. Sentinel1Utils divides annotation two-way
slantRangeTime by two, reads azimuthTimeInterval directly, and stores burst
azimuthTime as MJD multiplied by 86400. The inspected timestamp parser retains
six fractional digits as microseconds; AbstractMetadata truncates finer digits.
Thus the six-digit annotation fractions are not discarded by that parser.
Zero-Doppler and slant-range methods use orbit interpolation and geometric
Doppler/distance evaluation; no explicit additional bi-static/atmospheric
correction call was found in these methods. This is not a whole-chain absence
claim. Product-reader/IPF conventions and orbit interpolation remain unaudited;
no independent geometry accuracy, historical settings or numerical timing
correction is established. Existing imagery and earlier reports are unchanged.

Installed-bytecode follow-up:
`work/snap-windows-pair-20261009/installed-geometry-bytecode-20261009.json`.
The actual installed SRTM tile method adds EGM96 to non-NoData samples. Its
caller converts each uncached row only when `useDEMGravitationalModel` is true;
the constructor reads `snap.useDEMGravitationalModel` with default true. The
effective preference during the earlier processing run was not established.
Installed ordinary BackGeocoding getPosition instructions also confirm the
zero-Doppler/burst-time/slant-range index path reviewed in tagged source.
This static audit resolves the implementation's addition sign and conditional
call path, not annotation height datum, numeric accuracy, historical execution
or corrections inside called routines. No input arrays were modified.

Follow-up local resource/convention audit:
`work/snap-windows-pair-20261009/geometry-conventions-audit-20261009.json`.
Three cached archives (two SRTM 3Sec tiles and EGM96) passed full member CRC
checks. Installed DEM and Sentinel-1 modules report version 13.0.0; their
relevant classes reference EGM96/getEGM. This does not establish conversion
sign/order, execution, or source/binary equivalence. Tagged 13.0.0 BackGeocoding
source was reviewed: getPosition uses zero-Doppler time and burst timing to
derive rows, and slant range to derive columns, without an explicit additional
bi-static term in that method. Corrections elsewhere remain unaudited.
Both annotations show far-minus-near grid azimuth times of 200–201 microseconds
and two-way range differences near 401 microseconds. These are measured input
conventions, not a demonstrated processing defect or validated correction.
No new DEM/SLC download, resampling or parameter change occurred. Vertical
datum and independent overlap geometry remain unresolved.

Retained reference and secondary orbit products each contain 25 finite, ordered
state vectors bracketing all 63 annotation geolocation nodes. The required node
fields are present. Fresh evidence:
`work/snap-windows-pair-20261009/geometry-input-feasibility-20261009.json`.
This is input availability, not independent overlap correspondence or accuracy.
The annotation node fields do not explicitly establish a vertical datum/geoid
conversion; the official product specification describes height above sea level.
Range-dependent bi-static timing, orbit frame/units/provenance, and a separately
justified range/Doppler solution remain unresolved. No solver or new download was
introduced; P1.1 remains open. The cited 2023 specification does not establish the
processor conventions of the January 2021 acquisition.

A local TOPS sensitivity experiment applied the tagged SNAP 13.0.0 deramp and
Doppler-demodulation phase model to the annotation-mapped duplicate reference
samples. The experiment tested both phase signs and both burst-index and nearest
annotation-time FM-rate record selection because the SAFE contains 11 FM records
for the two retained burst rows. Across 2,877,659 valid sample pairs, whole-span
normalized complex coherence stayed below 0.015 for all tested variants. In the
selected AOI range it was 0.024 raw and about 0.057 for one sign, but unit-phasor
concentration remained low. This does not validate corrected phase: the effective
FM/DC metadata mapping in the historical SNAP processing chain is still unknown,
and no independent cross-epoch geometry or phase reference was used. See
`work/snap-windows-pair-20261009/tops-deramp-overlap-20261010.json` and the
versioned [SNAP Sentinel1Utils source](https://raw.githubusercontent.com/senbox-org/microwave-toolbox/13.0.0/sar-commons/src/main/java/eu/esa/sar/commons/Sentinel1Utils.java).

SAFE-to-Split metadata comparison confirms the retained IW2 annotation is
unchanged: 2 selected burst records, 11 azimuth FM records, and 4 Doppler
centroid records occur in both files. The tagged SNAP 13.0.0 utility indexes the
FM-rate list with the selected burst-list index; with two retained bursts it
therefore uses list entries 0 and 1. Its Doppler-centroid path returns the list
as-is when record count is at least burst count, so it also uses entries 0 and 1.
Here DC entries 0 and 1 are temporally close to the selected bursts, while FM
entries 2 and 3 are closest by timestamp. The tested FM-index and nearest-time
phase corrections both leave whole-span coherence below 0.015. This narrows the
metadata question but does not prove historical graph execution used this exact
code/version, nor validate the corrected phase. Evidence:
`work/snap-windows-pair-20261009/split-doppler-metadata-20261010.json`.

A separate diagnostic Back-Geocoding run enabled `outputDerampDemodPhase` while
leaving `disableReramp=false`, matching the default reramp setting. The output
master phase band is exactly zero over all 77,873,120 pixels; the slave phase
band is populated. The audit now reports this as an unwritten
master band and marks formula comparison not applicable. Upstream
`BackGeocodingOp` writes master phase values only in its `disableReramp` branch,
which is consistent with this result; the product history records Microwave
Toolbox 13.0.0, while the linked source is current upstream and not pinned to
that exact build. This identifies an output-mode behavior, not a processing
defect or scientific phase validation. Evidence and checksums:
`work/snap-windows-pair-20261009/snap-phase-band-reproduction-20261010.json`.

A follow-up cropped run with `disableReramp=true` exited successfully and wrote a
350×631 output around the annotated overlap. The apparent extreme values came
from my audit script reading the ENVI `byte order=1` raster as little-endian;
ENVI defines 1 as big-endian, and the project's existing `_envi` reader already
handles that correctly. With the header-defined byte order, SNAP's master phase
band reproduces the local formula for FM records 0/1 over 74,445 supported
samples in each burst (median wrapped error ≈0.0104 rad, p99 ≈0.0125 rad). The
nearest-time FM records 2/3 have median errors of ≈0.44–0.45 rad. This is strong
internal evidence for SNAP's burst-index FM mapping in this 13.0.0 run, and
SNAP's output I/Q equals raw I/Q multiplied by exp(+i·phase) for both bursts at
normalized complex coherence 1.0. Despite this exact internal relation, the
deramped same-acquisition duplicate overlap remains low (normalized coherence
≈0.057; unit-phasor concentration ≈0.0056). This explains the earlier false
“corrupt raster” interpretation and narrows the remaining issue to phase
behavior across the duplicate overlap. It remains internal formula reproduction:
it does not establish physical or cross-epoch phase correctness or deformation
accuracy. Evidence:
`work/snap-windows-pair-20261009/snap-phase-crop-formula-comparison-20261010.json`.

To locate the residual, the same 74,445 supported overlap samples were summarized
in a 6-by-7 azimuth/range grid. Corrected amplitude-weighted coherence has a
median of 0.115 across cells (raw median 0.079); six of 42 cells exceed 0.20,
but row and range aggregates show no consistent spatial band. Unit-phasor
concentration remains low (median 0.032 across cells), indicating that the
amplitude-weighted gains do not reflect stable phase alignment. This remains a
diagnostic of duplicate samples within one acquisition, not cross-epoch phase
validation. Evidence:
`work/snap-windows-pair-20261009/corrected-overlap-residuals-20261010.json`.

A local registration search over ±3 secondary-burst rows and ±5 range pixels
keeps the annotation-derived zero shift at the maximum magnitude correlation
(0.439) and maximum corrected complex coherence (0.057). No tested offset
produces meaningful phase concentration; the highest is 0.013. This makes a
small sample-pairing offset an unlikely cause inside this crop, without
establishing geolocation independently. Evidence:
`work/snap-windows-pair-20261009/overlap-local-shift-search-20261010.json`.

The Doppler-centroid list mapping was also tested while holding the
SNAP-reproducing FM records 0/1 fixed. DC records 0/1 reproduce the phase band
with median wrapped error ≈0.0104 rad and worst per-burst p99 ≈0.0125 rad; the
other five ordered record pairs tested have median error 0.89–2.34 rad. This
supports the list-order DC mapping in this SNAP 13.0.0 diagnostic. It remains
an internal reproduction check and does not resolve the low phase concentration
or validate physical/cross-epoch phase. Evidence:
`work/snap-windows-pair-20261009/snap-phase-dc-record-mapping-20261010.json`.

Neighboring-pixel phase autocorrelation shows that correction shifts the mean
azimuth phase increment from −1.79 to −0.10 rad/pixel at lag 1, while
concentration remains ≈0.279. By lag 2 it is ≈0.015; range lag-1 concentration
is ≈0.180 and is effectively unchanged. The result is consistent with removal
of a local azimuth slope without recovery of broader phase coherence. This is a
descriptive diagnostic, not an independent validation. Evidence:
`work/snap-windows-pair-20261009/overlap-phase-spatial-correlation-20261010.json`.

Overlapping local windows from 3×3 to 101×101 pixels show higher median
unit-phasor concentration after correction at every tested scale: 0.298→0.385,
0.179→0.238, 0.098→0.138, 0.059→0.083, 0.035→0.050, 0.017→0.023, 0.011→0.016,
and 0.008→0.012, respectively. Only windows with at least 80% valid samples
are included. The gain is consistent, while phase concentration still decreases
with window size and approaches the low-concentration regime at large windows. These
descriptive local statistics do not define an acceptance threshold or establish
physical/cross-epoch phase validity. Evidence:
`work/snap-windows-pair-20261009/overlap-multilook-coherence-20261010.json`.

Brightness stratification gives a mixed result. Complex coherence increases
with paired-sample brightness, but unit-phasor concentration remains low until
the brightest 1% of samples, where it rises from 0.016 raw to 0.078 after
correction (745 samples). This suggests some phase retention among strong
returns, while showing that low-amplitude samples alone do not account for the
full result. Brightness is an uncalibrated signal-quality proxy here; this is
exploratory and does not establish SNR or phase validity. Evidence:
`work/snap-windows-pair-20261009/overlap-brightness-phase-concentration-20261010.json`.

The spatial distribution of binned unit-phasor concentration is shown in
`work/snap-windows-pair-20261009/overlap-coherence-map-20261010.png`; gains are
spatially mixed rather than forming a continuous high-concentration band.

Brightness-selected spatial bins show stronger local phase concentration than
their pooled concentration across bins. Among the brightest 1%, 711 samples in
28 eligible bins have weighted within-bin concentration 0.154 raw→0.237 after
correction, versus pooled concentration 0.020→0.082. For the brightest 5%, the
within-bin and pooled values are 0.097→0.111 and 0.033→0.038, respectively.
This is consistent with inter-bin phase cancellation, but the selected samples
are sparse and the brightness measure is uncalibrated, so the result remains
exploratory. Evidence:
`work/snap-windows-pair-20261009/overlap-bright-samples-spatial-distribution-20261010.json`.

A linear phase-plane fit to these selected bins improves in-sample concentration,
but does not generalize to checkerboard holdout cells. For the brightest 1%
after SNAP deramp/demod, in-sample pooled concentration changes 0.082→0.105,
while the two held-out folds decline 0.072→0.043 and 0.099→0.062. This argues
against applying a simple smooth phase plane based on this diagnostic. It is an
exploratory same-acquisition overlap test, not physical or cross-epoch
validation. Evidence:
`work/snap-windows-pair-20261009/overlap-bright-phase-plane-20261010.json`.

Amplitude correspondence was also checked independently in each of 42 spatial
bins over the local ±3-row/±5-range-sample search. The zero-shift pairing has
the strongest amplitude correlation in 31 bins and is within 0.01 of the local
maximum in 32; the median correlation remains 0.417 even after selecting each
bin's best shift. This makes a small integer-pixel pairing error less likely
as the main explanation for the low phase concentration, but amplitude
correlation alone cannot validate geolocation or phase. Evidence:
`work/snap-windows-pair-20261009/overlap-local-shift-by-cell-20261010.json`.

Along azimuth, the overlap was split into twelve consecutive 10-row segments.
Corrected phase concentration remains low (median 0.018) and has only a weak
descriptive rank trend with row position (Spearman rho=-0.16, p=0.62). The
sample therefore shows no clear edge-localized loss or azimuth trend within
this crop. Evidence:
`work/snap-windows-pair-20261009/overlap-phase-by-azimuth-segment-20261010.json`.

An exploratory bilinear amplitude-registration fit estimates a consistent
range displacement near +0.4 pixel and improves held-out amplitude correlation
in 80 of 84 checkerboard cell-folds. Applying those amplitude-derived shifts
to held-out SNAP deramp/demod complex samples leaves pooled phase concentration
unchanged or slightly lower (0.0055→0.0053 and 0.0059→0.0049 across folds);
normalized complex coherence also changes only slightly. Thus subpixel
amplitude alignment may be present, but does not account for the low pooled
phase concentration in this diagnostic. The SAFE annotation pairs burst rows
within 1.7 ns and defines a shared product-level range axis; it does not
independently validate a burst-specific fractional range correction. The
interpolation experiment does not validate geolocation or scientific phase. Evidence:
`work/snap-windows-pair-20261009/overlap-subpixel-shift-by-cell-20261010.json`
and `work/snap-windows-pair-20261009/overlap-subpixel-phase-holdout-20261010.json`.

### SAFE sample-copy equality audit, 2026-10-10

Added a bounded row-streaming CLI comparison for Sentinel complex signed-int16
I/Q TIFF samples. The supplied files match across all 77,873,120 samples and
share a SHA-256 hash. An identity audit then found that the purported parent
SAFE has the same two-burst annotation hash, dimensions and measurement bytes
as the assembled SAFE. This confirms duplicate/copy sample equality only; it
does not compare against an independently identified original parent SLC, so
parent-SLC equality remains open. The current comparator requires equal raster
dimensions and cannot yet select requested burst rows from a longer parent
product. Evidence:
`work/assembled-safe-copy-equality-20261010.json`. Tests cover equality across
byte orders, first mismatch reporting, unequal dimensions, CLI success and
retained nonzero mismatch reports. Geolocation, phase quality and InSAR
readiness remain unvalidated. The installed `burst2safe` implementation removes
downloaded intermediate burst TIFF/XML after assembly unless `--keep-files` is
set. A future bounded rerun can retain the selected burst inputs and verify
assembly preservation without downloading the full scene.

### Ordered burst-source sample preservation comparator, 2026-10-10

Added `compare-burst-source-samples` for an assembled SAFE measurement TIFF and
one or more explicitly ordered retained burst TIFFs. It streams source strips
with a 32-row memory bound and compares exact signed-int16 I/Q samples, reporting
hashes and the first mismatch. Synthetic checks cover equal arrays across TIFF
byte orders, mismatch attribution and rejection of a height mismatch. In both
selected epochs, every assembled complex sample matches the two ordered source
burst TIFFs exactly (77,873,120 reference and 77,894,232 secondary). Evidence:
`work/burst-source-comparison-reference-20261010.json` and
`work/burst-source-comparison-secondary-20261010.json`. The first paired run
failed before writing the reference `manifest.safe`; its 293-character output
TIFF path makes a Windows path-length limit plausible, though the upstream
traceback was suppressed. Re-running only the secondary two-burst set to a
short output root succeeded. The project SAFE validator then rejected
burst2safe's backslash manifest hrefs; `work/normalize_safe_manifests.py`
normalizes these hrefs before validation. Both assembled SAFE products then
passed structural validation, and their pair passed as
`MULTIBURST_PAIR_STRUCTURALLY_VALIDATED_NOT_INSAR_READY` with the same ordered
IW2/VV burst IDs and relative orbit 87. Platforms differ (S1B reference, S1A
secondary). This does not validate parent-SLC lineage, cross-epoch geometry,
AOI coverage, phase overlap, ESD, coregistration, an interferogram or
deformation; scientific readiness remains `NOT_VALIDATED`. Evidence:
`work/secondary-safe-validation-20261010.json` and
`work/multiburst-pair-validation-20261010.json`.
# Update 2026-10-10: parent-SLC CloudFront redirect

`scripts/compare_parent_slc_bursts.py` now accepts the exact CloudFront
distribution `dy4owt9f80bz7.cloudfront.net` observed in the user's ASF datapool
redirect. Arbitrary CloudFront distributions, HTTP, nonstandard ports and URL
credentials are rejected. Authorization is removed outside ASF; bounded range
and byte-budget checks remain. All 12 comparison test functions passed by
direct offline execution with the isolated burst2safe Python; pytest was absent.
No authenticated download was run and parent-SLC sample equality remains open.

# Update 2026-10-10: wide duplicate-overlap shift holdout

Added `work/snap-windows-pair-20261009/audit_overlap_wide_shift_holdout_20261010.py`
and its fresh report. The same-acquisition reference SAFE overlap was searched
over ±16 azimuth rows and ±32 range samples using a coarse-to-fine grid and two
reversed checkerboard train/holdout folds. Zero shift ranked first in both
search folds and both held-out folds. This is an exploratory amplitude-content
diagnostic only; it does not validate geolocation, phase, cross-epoch
registration, or deformation. No processing product or source raster was
modified. Evidence: `work/snap-windows-pair-20261009/overlap-wide-shift-holdout-20261010.json`.

# Update 2026-10-10: cross-epoch duplicate-overlap phase structure

Added a diagnostic of 74,374 nearest-time paired samples from the two cross-
epoch IFGs. Pooled unit-phasor concentration is 0.150 overall and 0.400 in the
brightest 5% by an uncalibrated IFG-magnitude proxy; the sample-weighted mean
within-cell concentration for that subset is 0.826. A linear phase plane fit
on one checkerboard half increases the held-out bright-subset concentration
from 0.413 to 0.830; reversing the folds gives a similar result. The fitted
baseline plane also transfers to the FM-aligned SNAP control, increasing its
held-out bright-subset concentration from 0.37 to 0.83. The corresponding
individual master and slave duplicate-phase planes do not show comparable
holdout gain. This is evidence of a repeatable, spatially structured
cross-epoch phase difference, not a causal attribution: topography, perpendicular
baseline, temporal decorrelation and residual registration remain unresolved.
No phase correction was applied to any product. Evidence:
`work/cross-epoch-overlap-brightness-20261010.json` and
`work/snap-windows-pair-20261009/audit_cross_epoch_overlap_brightness_20261010.py`.

# Update 2026-10-10: SNAP phase-band / duplicate IFG relation

Compared the observed phase difference between paired duplicate-row cross-
epoch IFGs against the retained per-epoch `derampDemodPhase` bands. Subtracting
the master phase-band row-pair delta minus the slave delta increases unit-
phasor concentration from 0.150 to 0.324 over the common 74,374 pairs and
from 0.400 to 0.836 in the baseline-selected brightest 5%; the opposite sign
reduces these values to 0.034 and 0.088. The same phase-band-derived result is
present in the FM-aligned control. This is an internal numerical relationship
within the SNAP processing chain, not independent phase truth or a validated
operational correction. No source or output raster was modified. Evidence:
`work/duplicate-ifg-phase-band-relation-20261010.json` and
`work/snap-windows-pair-20261009/audit_duplicate_ifg_phase_band_relation_20261010.py`.

# Update 2026-10-10: spatial stratification of the phase-band relation

Added a 6×7 spatial stratification of the same 74,374 paired samples. In the
baseline-selected brightest 5%, pooled unit-phasor concentration rises
0.400→0.836 after removing the SNAP phase-band differential. The weighted
within-cell mean is already 0.824 before and becomes 0.837; among 17 cells with
at least 100 bright samples, 14 improve (weighted mean 0.819→0.830). This
suggests the pooled gain mainly reflects phase variation between spatial cells,
with a modest within-cell increase. The result is still internal to the same
SNAP processing chain and is not independent geometric or physical validation.
No product was modified. Evidence:
`work/duplicate-ifg-phase-band-strata-20261010.json` and
`work/snap-windows-pair-20261009/audit_duplicate_ifg_phase_band_strata_20261010.py`.

# Update 2026-10-10: modeled topographic phase on duplicate rows

Ran a separate SNAP Interferogram diagnostic with topographic subtraction and
the topo-phase output enabled, then compared its modeled phase band across the
same 74,374 duplicate-row pairs. The band is nonzero across the crop (0.729 to
0.912 rad), but paired-row differences are at float precision (median absolute
5.96e-8 rad; p95 2.38e-7 rad). Applying either sign leaves pooled phase
concentration unchanged (0.149703 overall; 0.399907 in the bright 5%). Under
this SNAP geometry model and same-grid pairing, the modeled topographic term
does not explain the observed duplicate phase variation. This is not
independent geometric truth. The separate `TopoPhaseRemoval` operator rejected
the non-debursted TOPS input, so the test used the Interferogram operator's own
topo-phase band. No input or prior raster was modified. Evidence:
`work/topo-phase-duplicate-ifg-comparison-20261010.json`,
`work/snap-windows-pair-20261009/interferogram-topo-phase-subtracted-20261010.json`,
and `work/snap-windows-pair-20261009/audit_topo_phase_vs_duplicate_ifg.py`.

# Update 2026-10-10: SAFE annotation overlap geolocation feasibility

Read each acquisition's IW2/VV SAFE annotation independently and compared
nearest-time rows over the common range interval. The reference geolocation
grid has only azimuth rows 0/1508/3016; the secondary has 0/1507/3016. Relative
to a continuous line-time clock, the reference node times differ by about
-0.343 s at line 1508 and -0.685 s at line 3016; the secondary differs by
-0.687 s at line 3016. A naive bilinear interpolation across the global line
axis yields apparent 2.06–2.24 km duplicate-row separations, but these values
are invalid: the coarse nodes do not resolve burst timing/overlap structure.
They must not be interpreted as measured ground mismatch. The SAFE annotation
grid cannot independently validate overlap correspondence for this pair;
absolute geolocation and physical correspondence remain unresolved. No
processing settings or rasters were changed. Evidence:
`work/snap-windows-pair-20261009/annotation-overlap-geolocation-20261010.json`
and `work/snap-windows-pair-20261009/audit_annotation_overlap_geolocation_20261010.py`.

# Update 2026-10-10: original-parent overlap grid and range-time audit

Inspected the retained full-parent IW2/VV annotation subtrees for all four
selected burst sides: reference parent bursts 2/3 and secondary parent bursts
8/0. The grids have 10/10/10/12 azimuth rows, but none falls inside the paired
overlap row intervals. At the 631 selected range samples, each adjacent-burst
pair has identical burst-start range-time corrections at the 1 us resolution
of stored annotation timestamps. The row-time formula's nominal residual is
about 1.7 ns, below that metadata resolution. This supports annotation timing
consistency only; physical ground correspondence, subpixel accuracy and phase
cause remain open. No interpolated cross-seam coordinates, SNAP phase bands,
or raster changes were used. Evidence:
`work/snap-windows-pair-20261009/parent-annotation-overlap-grid-20261010.json`,
`work/snap-windows-pair-20261009/parent-annotation-range-time-20261010.json`,
and the corresponding `audit_parent_annotation_*_20261010.py` scripts.

# Update 2026-10-10: sparse cross-epoch range-Doppler model diagnostic

Solved 60 ground-coordinate estimates at five paired overlap row positions
and three common range columns, using separate labelled SNAP precise-orbit
DIMAPs, each date's full-parent IW2/VV burst annotation, cached SRTM 3Sec and
EGM96. The 30 same-local-row/column comparisons have a median separation of
386.5 m between cross-epoch model coordinates (p95 389.5 m; maximum 391.6 m).
The two duplicate sides within each date solve to the same coordinates for
these mapped row pairs, and the maximum absolute range/zero-Doppler residual
is 4.3e-7 m. This internal consistency does not validate the geometry: no
direct geolocation node is present in the overlap rows, burst-start range-time
correction is held constant over azimuth, original EOF provenance and DEM
accuracy/configuration are unverified, and no IPF/ETAD/bistatic correction is
applied. Do not interpret the 386.5 m result as measured ground displacement
or producer geolocation error. Scientific readiness remains `NOT_VALIDATED`.
Evidence: `work/snap-windows-pair-20261009/cross-epoch-range-doppler-20261010.json`
and `work/snap-windows-pair-20261009/audit_cross_epoch_range_doppler_20261010.py`.

## P1.1 follow-up: range-Doppler terrain-height sensitivity

Applied constant terrain-height offsets to the sparse cross-epoch solve as
stress scenarios. A shared +/-100 m offset changes individual coordinates by
up to about 128–129 m but changes median same-index separation by less than
0.6 m (385.9–386.5 m). Artificial opposite +/-100 m per-epoch offsets give
medians from 159.1 to 631.9 m. The latter are differential stress scenarios,
not an empirical DEM error interval; the same cached terrain is used for both
dates, and spatially varying errors were not modeled. No DEM or source raster
was changed. This remains a model sensitivity test, not geometry or science
validation. Evidence:
`work/snap-windows-pair-20261009/cross-epoch-range-doppler-height-sensitivity-20261010.json`
and `work/snap-windows-pair-20261009/audit_cross_epoch_range_doppler_height_sensitivity_20261010.py`.

## P1.1 follow-up: SAFE-embedded orbit record cross-check

Parsed the 16 Earth-Fixed vectors labelled `Auxiliary` in each parent SAFE
annotation and repeated the same 30 range-Doppler coordinate solves. At the
sample times, SAFE versus SNAP DIMAP (`AUX_POEORB`) position vectors differ by
median 3.6 cm for reference and 1.4 cm for secondary. The alternative-orbit
median same-index separation is 386.53 m versus 386.49 m with the SNAP vectors.
This confirms strong numerical consistency between the records but is not an
independent orbit validation: the original Auxiliary/POEORB archives are not
available, and the vectors are nearly identical. The same burst-start timing
and terrain assumptions remain; geometry/phase accuracy and scientific
readiness are still open. Evidence:
`work/snap-windows-pair-20261009/cross-epoch-annotation-orbit-20261010.json`
and `work/snap-windows-pair-20261009/audit_cross_epoch_annotation_orbit_20261010.py`.

## P1.1 follow-up: unresampled source-SAFE phase comparison

Decoded only the mapped overlap strips from the original source SAFE TIFFs,
using each annotation's own timing and valid-sample vectors. The 118 selected
row pairs agree between the two annotations; there are 74,359 common supported
complex samples. A direct same-index raw IFG, without Back-Geocoding resampling
or deramp/demod, has unit-phasor concentration 0.00572. The retained SNAP IFG
on the same output indices has 0.32403; the raw-to-SNAP phase residual
concentration is 0.00239. This demonstrates that unresampled same-index raw
phase does not reproduce the processed IFG. It is not evidence of a processor
defect: the direct calculation omits the geometry mapping and phase processing
used by SNAP, so it cannot validate or refute final phase quality. The prior
full-raster SAFE-to-orbit-stage I/Q equality checks confirm that the source
TIFF samples were preserved at that stage, but do not extend through
Back-Geocoding. Scientific readiness remains `NOT_VALIDATED`. Evidence:
`work/snap-windows-pair-20261009/unresampled-source-phase-20261010.json`
and `work/snap-windows-pair-20261009/audit_unresampled_parent_phase_20261010.py`.

## P1.1 local check closeout review, 2026-10-10

The current offline repository checker passed and recorded its scope as
`OFFLINE_REPOSITORY_CONSISTENCY_NOT_LIVE_OR_SCIENTIFIC_VALIDATION` in
`work/p11-closeout-project-check-20261010.json`. The current checkout's
`tests/test_multiburst.py` passes (14 tests), as does
`tests/test_burst_overlap_support.py` (7 tests) and
`tests/test_safe_support.py` (17 tests). A broader targeted run is
partially constrained by this Windows sandbox: the project Python lacks
`requests` and `asf_search` for the parent-SLC helper tests (20 passed, 14
dependency failures), and test fixtures using `tmp_path` cannot enumerate the
pytest temp root (`WinError 5`). Reusing site-packages from the separate Python
3.14 SAR environment is not a valid workaround because its compiled `regex`
module is incompatible with Python 3.12 (30 passed, 4 failures in the helper
suite). These are environment limits, not recorded as code passes.

The retained real-data evidence covers a two-epoch, two-burst IW2/VV pilot:
both SAFEs pass structural validation; annotation-based adjacent-burst support
is approximately 118/119 equivalent lines; sampled AOI support is reported at
10 m and 20 m; and the bounded live parent-SLC comparison matches all
155,767,352 selected complex samples with zero mismatches. The pair spans
multiple parent SLC products, but these measurements do not establish
independent spatial continuity across slices or physical phase/geolocation
accuracy. The raw source phase comparison also cannot substitute for the
processor's resampling and phase steps.

The multi-burst runner enforces transfer, output-size, deadline and disk-reserve
limits, and its prior CI contract run passed. It does not yet provide a
reusable/resumable multi-burst cache. No cache-hit/resume behavior was proven
for a multi-burst pair. P1.1 therefore remains open for cache/restart behavior,
independent spatial continuity/phase-ESD acceptance and a broader approved
layout; scientific readiness remains `NOT_VALIDATED`. No new authenticated
download was made during this closeout review.


## P1.1 follow-up: completion quota checks, 2026-10-10

Fixed `multiburst_runner._run_burst2safe`: an exit-zero first poll previously
returned before checking deadline, output bytes and free-disk reserve. Completed
processes now pass those checks before SAFE validation can begin. Four offline
regressions cover excess output, depleted reserve, expired deadline and exact
quota boundaries; no subprocess or download is started in these tests.
Validation in `.venv312` (Python 3.12): 42 passed across completion limits,
multiburst planning, overlap support and SAFE support. The separate `.venv`
lacks pytest; it was not used as a passing test environment.

Resource boundary clarification: `max_transfer_bytes` checks the catalogue size
estimate before acquisition; this adapter does not meter upstream burst2safe's
actual HTTP response bytes. Output-size/disk monitoring is periodic, not a hard
filesystem quota. Reusable/resumable multi-burst cache, measured transfer quotas,
independent spatial continuity and phase/ESD acceptance remain open. P1.1 is
not closed; P1.2 was not started; scientific readiness is `NOT_VALIDATED`.
Evidence: `work/p11-completion-limits-20261010.json`.

## P1.1 completed-epoch restart, 2026-10-10

Added explicit `assemble-multiburst-pair --resume`. Each structurally validated
SAFE epoch receives an atomic checkpoint tied to the full plan, selected epoch
indices and keep-files option, with streaming SHA-256 for every SAFE file.
On reuse, file inventory/hash equality and structural validation are required;
linked epoch/SAFE paths and uncheckpointed partial epochs are refused. A fully
checkpointed pair can be revalidated without finding or invoking burst2safe.
A missing epoch may still invoke upstream and requires the usual separately
authorized bounded acquisition. An interrupted epoch directory is retained and
refused, not treated as a valid input cache or automatically deleted.

Offline synthetic integration covers a complete pair cache hit, restarting
from one checkpointed epoch, changed options, damaged files, an uncheckpointed
partial epoch and checkpoint path traversal. Combined targeted suite: 43 passed
in `.venv312` (Python 3.12.14). No upstream process or authenticated download was
run. Real-data cache reuse was not tested; existing SAFEs without this checkpoint
are not silently imported. This is completed-epoch reuse in the same output root,
not byte-range download resume or a shared cross-run burst cache. Actual upstream
HTTP traffic metering, cross-slice continuity, independent phase/ESD acceptance
and broader layout validation remain open. P1.1 remains OPEN, scientific readiness
`NOT_VALIDATED`, P1.2 not started. Evidence: `work/p11-epoch-resume-20261010.json`.

## P1.1 offline cache preflight and real SAFE reuse, 2026-10-10

Added `checkpoint-multiburst-pair` for explicit offline registration of an
existing local reference/secondary pair. The command checks each SAFE and the
pair against the integrity-checked selected plan, computes streaming SHA-256
inventories twice to reject changes during registration, and publishes a new
checkpoint without changing SAFE payload. Existing checkpoints are refused.
Added `assemble-multiburst-pair --resume --offline`: incomplete cache fails
without invoking upstream. All cached epochs and partial/missing-epoch conditions
are now checked before any upstream execution, including a missing reference
with a damaged secondary. Disk preflight budgets only missing epochs plus reserve;
complete local reuse no longer needs disk for a second copy of catalogue input.
Junction checks and checkpoint schema validation were strengthened. Pair deadline
and disk reserve are also checked after final validation.

Real local verification copied the retained `C:\Nick\insar\ref` and `sec` SAFE
pair into `work/local-real-pair-cache-v2-20261010`: 625,766,564 bytes, two cache
hits, both structurally validated, original inventories unchanged. Upstream
runner/executable lookup were replaced by failing sentinels during the direct
reuse verification; neither was invoked. The source-checkout CLI subsequently
passed `--resume --offline` on the same checkpoint. No authenticated download
or HTTP transfer occurred. Evidence:
`work/p11-real-cache-verification-20261010.json`,
`work/p11-real-cache-reuse-20261010.json`,
`work/p11-real-cache-cli-20261010.json`; reproducible bounded copy/check script:
`scripts/verify_local_pair_cache.py` (fresh output path required for a new run).
The first copy attempt hit Windows long-path limits and its partial output is
retained separately; the successful run uses extended Windows paths.

Targeted offline tests: 43 passed in `.venv312`, including explicit registration,
existing-checkpoint refusal, incomplete offline cache refusal and preflight before
any download. CLI help was checked from `src`; ordinary module invocation in this
venv otherwise selects an older installed package, so source-checkout selection
is required as documented in README. P1.1 remains OPEN: completed SAFE reuse is
proven for this pair, but partial TIFF/XML download resume, a shared input cache,
actual upstream HTTP byte metering, independently validated spatial continuity,
phase/ESD acceptance and broader approved layout remain unresolved. Scientific
readiness stays `NOT_VALIDATED`; P1.2 was not started.

## P1.1 interrupted-epoch retry, 2026-10-10

Added explicit `assemble-multiburst-pair --resume --retry-partial`. An interrupted
uncheckpointed epoch is preserved byte-for-byte; retry creates a fresh empty
`<epoch>-attempt-<uuid>` directory. Completed epochs keep their SHA-256/structural
checks and are not fetched again. Successful checkpoints record the restricted
epoch-directory name, allowing subsequent offline reuse of the retry result.
The first acquisition now atomically records plan/option identity before upstream
starts, so even interruption during the first epoch can be resumed explicitly.
Default resume still refuses partial epochs; retry cannot be used without resume
or with offline. All retained attempts count toward the output quota and reserve;
no failed directory is moved or deleted automatically.

Synthetic offline tests simulate failures during reference and secondary epochs,
then verify explicit restart, original partial bytes retained, empty upstream
retry directory, completed-reference reuse, later complete offline cache hits,
and quota refusal before upstream runs. Invalid retry flag combinations are
rejected. Targeted suite: 47 passed in `.venv312` (Python 3.12.14); current-source
CLI help includes `--retry-partial`. Evidence:
`work/p11-partial-restart-tests-20261010.json`.

No real upstream executable, authenticated download or live retry was invoked.
This is epoch-level restart from scratch, not HTTP byte-range continuation of
partially downloaded TIFF/XML. Actual upstream HTTP byte metering, shared input
cache, independent continuity/phase/ESD acceptance and broader layout validation
remain open. P1.1 remains OPEN; scientific readiness `NOT_VALIDATED`; P1.2 not
started. Changes: multiburst_runner.py, cli.py, test_multiburst_partial_restart.py,
README.md, TODO.md and this status document.

## P1.1 shared raw-response body accounting, 2026-10-10

Implemented `ResponseBodyBudget` in transfer.py and attached it to the project's
BurstDownloader HTTPX response streams. Its monotonic, lock-protected counter
includes consumed raw body bytes from auth, redirects/error responses when read,
and failed/repeated attempts; multiple downloaders may share one budget. Duplicate
hooks on one response do not double count. Exhaustion blocks the next downloader
request before sending; a crossing chunk is counted, refused and its stream closed.
Invalid charge values cannot refund the budget. Safe receipts contain numerical
counters/scope only, no URLs, headers, cookies or credentials. The existing auth
check response contract is preserved. Download/cache receipts add the shared-budget
snapshot; the budget is not reset by fetch/authentication calls.

Important measurement boundary: this is bytes delivered by HTTPX's raw response
stream, not HTTP headers, TLS overhead, unread bodies or socket prefetch. A crossing
chunk may already have arrived and is reported as consumed, even above the cap.
The external burst2safe subprocess remains unmetered; its existing catalogue-size
gate is still an estimate. P1.1's actual multi-burst transfer gate is not closed by
this change. The next integration is controlled TIFF/XML retrieval followed by
upstream local2safe assembly, keeping the approved burst2safe chain.

Validation: 114 passed in `.venv312` (Python 3.12.14), covering test_transfer_m02.py,
response budget, partial restart, epoch cache reuse, completion limits, multiburst,
overlap support and SAFE support. `scripts/run_workspace_pytest.py` provides empty
workspace-local tmp_path directories with Windows extended paths; assertions and
tests are unchanged. This resolves tmp_path placement for these suites; it does
not assert all Windows ACL problems are solved. Initial normal-path run hit long
paths; after extended-path correction, two actual compatibility issues were fixed
(preserve auth response fields and existing byte-budget error wording). Final run
has no failures. Evidence: `work/p11-response-body-budget-tests-20261010.json`.
No live HTTP/authenticated data downloads were performed. P1.1 remains OPEN;
independent geometry/continuity/phase/ESD gates remain unresolved and scientific
readiness stays `NOT_VALIDATED`; P1.2 not started.

## P1.1 controlled inputs, offline upstream assembly and closure ledger, 2026-10-10

Implemented `BurstAssetDownloader`: selected canonical TIFF/XML URLs are tied
to parent/swath/polarization/burst index; it reuses host-scoped authentication,
allowlisted redirects, request/body/deadline quotas, OS cache locks, SHA-256
receipts and strong-ETag range resume from the existing project transport.
XML has its own size bound, defused parser and burst-wrapper requirement;
TIFF signature checks precede publication. Offline cache reads reject missing,
modified or linked inputs. Explicit local imports preserve source files and
label their provenance as local copies, not live transfers. All assets share
the downloader's deadline/request/body budgets rather than resetting per file.

Added CLI `assemble-controlled-pair`: project transport obtains only selected
inputs, upstream local2safe assembles them in isolated SAR Python with socket
connect/DNS/bind audit events refused. Input cache plus current assembly output
is bounded; failed products/reports remain diagnostic. Same-parent XML hashes
must agree and their assembly paths are deduplicated, as upstream requires.
Generated Windows manifests need forward-slash references: normalization checks
confined existing targets, preserves the original manifest and records before/
after SHA-256; radar files and strict SAFE validator rules are unchanged.

Real local inputs were explicitly imported and reused without network traffic:
649,234,625 input-cache bytes, 625,806,712 output bytes. Both assembled SAFEs pass
structural validation. Every one of 155,767,352 complex I/Q samples matches its
ordered source TIFFs, with zero mismatches. Source hashes also match all four
bursts in the prior real parent-SLC comparison, establishing retained provenance
continuity to that result; no new parent transfer was made. Evidence:
`work/p11-controlled-input-import-20261010.json`,
`work/p11-controlled-offline-pair-v4-20261010.json`,
`work/p11-controlled-sample-equality-20261010.json`.
Earlier local failures (unselected input lookup, repeated same-parent XML paths,
Windows manifest separators) are retained separately; final v4 is the passing
assembly. These fixes do not prove physical geometry/phase quality.

Tests: 133 passed in the Python 3.12 project venv for controlled pair, raw assets,
original ZIP transport, shared budgets, restart/cache/completion limits,
multiburst, overlap/SAFE support and raster support. In native Python 3.14 SAR
runtime, 39 passed: 34 parent-helper tests and 5 manifest normalization tests.
Only pure-Python pytest is reused there; compiled dependencies remain native;
`--noconftest` avoids unrelated project pydantic imports. Parent-helper missing
dependency failures from prior runs are therefore resolved in their proper
runtime, not by mixing compiled Python 3.12/3.14 packages. A broader project run
recorded 176 passed / 6 failed / 1 skipped: all six failures are extraction-staging
Windows ACL errors from tempfile.mkdtemp; the private staging contract was not
weakened to pass them. Project checker and source-checkout CLI help passed.
Evidence: `work/p11-controlled-tests-20261010.json`.

User explicitly authorized ONE reference burst-index-2 XML check: total consumed
HTTP bodies <=16 MiB, requests <=16, deadline 180 s, no TIFF/SLC. Its attempted
run stopped with AuthenticationRequired before HTTP: current local credential
mode MISSING, zero responses/bytes. Standard .netrc files are absent at the
current user and C:\Nick paths; no secret file contents were read into the chat.
Report: `work/xml-live-resume-9cf8c41ebd254a999a704983482cabaf/result.json`.
Prepared safe retry script `scripts/check_bounded_xml_resume.py`; authorization
remains restricted to this XML test. User must configure credentials locally
before the live step can run; never send secrets in chat.

Conservative closure ledger: `work/p11-closeout-ledger-20261010.json`, generated
by scripts/check_p11_closeout.py, verifies selected-layout/structure, local
input cache/assembly and exact sample/parent-hash lineage (4 passing gates).
Five gates remain open: live controlled transfer/resume, independently accepted
full AOI support, independent cross-burst/cross-slice correspondence, phase/ESD
acceptance, and broader approved real layout. Sparse 10/20 m AOI sampling and
SNAP internal consistency do not substitute for those gates. No missing science
criterion was marked PASSED; scientific readiness is NOT_VALIDATED, P1.1 OPEN,
P1.2 not started. Further radar downloads require a separately reviewed bounded
selection; the existing XML authorization does not permit them.
# Authorized XML live check, 2026-10-10

Final authorized retry PASSED: `work/xml-live-resume-ae15a1222eae42439ba027affbbfd820/result.json`, injected read interruption, strong ETag, subsequent ranged HTTP 206, matching retained SHA256, 8 requests / 6,253,957 raw body bytes, zero TIFF/SLC downloads. The closeout ledger now records 5 passed / 4 open gates. This verifies selected XML resume, not live TIFF resume or scientific readiness.

Original precise EOFs were also acquired from public ESA indexes for both selected epochs. The S1B validity interval starts in December 2020; initial wrong-month and duplicate-ZIP-content failures were preserved. ESA ZIPs contain two byte-identical EOF records; both are validated and read in memory, with no archive-path extraction. Final provenance/25-vector-per-date interpolation audit: `work/precise-orbit-provenance-0df401101f3e4dc7beecc574b93805ae/result.json` (offline, zero HTTP). Both labels match retained SNAP metadata; maximum position component difference below 0.0019 m. This is numerical consistency, not an orbit accuracy threshold.

Direct-EOF geometry control: `work/snap-windows-pair-20261009/cross-epoch-official-eof-20261010.json`, 60 ground solutions, original EOF position/velocity units checked, no extrapolation, SRTM/EGM96 retained. Executed in `.venv312`; isolated SAR runtime lacks pyproj, and that failed attempt is not a successful check. Maximum change from prior DIMAP-based cross-epoch same-index distance is 0.0013096 m; median remains about 386.488 m. This is not a displacement or observed correspondence. Four science/layout acceptance gates remain OPEN and scientific readiness NOT_VALIDATED.

Follow-up: `work/xml-live-resume-0fe3c967cd504cab904ed57c8bd21ca4/result.json` also matches retained metadata (6 requests / 6,253,957 body bytes). Combined authorized consumption is 12 requests / 12,507,914 bytes. Range resume remains unproven: the final response did not match the hook's XML MIME filter. The hook now accepts the same octet-stream types as the asset transport, while redirect allowlisting remains enforced by the transport. No additional live trial was run after this change. Asset/budget regression tests: 15 passed. A further complete live trial requires a fresh bounded authorization; remaining original bytes cannot accommodate it.

Local Earthdata credentials are detected. The sandbox attempt failed with ConnectError before consuming any HTTP bodies; the same authorized check outside the network restriction obtained the selected XML. Its SHA256 matches retained metadata. The report is `work/xml-live-resume-6e51a248249e490b96c30b5be97d610c/result.json`: 6 requests, 6,253,957 consumed raw response-body bytes, zero TIFF/SLC downloads. The interruption hook observed an extractor redirect but did not interrupt the final payload, so live range resume is not proven. The closeout ledger records successful metadata transfer while retaining the combined transfer/resume gate OPEN. Scientific readiness remains NOT_VALIDATED.



### 2026-10-11: same-platform local phase control

Jan-01/Jan-13 S1B/S1B local SNAP Read and Back-Geocoding completed.
All 77,873,120 Jan-13 assembled complex samples survived SNAP Read unchanged.
Nine deramped AOI patches: median log-intensity NCC 0.303086, complex coherence
0.143409 without geometric phase removal; no acceptance threshold or displacement.
See docs/P11_SAME_PLATFORM_CONTROL_20261011.md and retained snap-v4 evidence.
P1.1 remains open; scientific_readiness NOT_VALIDATED; production P1.2 not started.
31 targeted amplitude/phase/support tests passed.


### 2026-10-11: geometric phase and same-platform overlap

Native local phase controls v5/v6 completed without acquisition nodes. Nine AOI
patches: median reramped coherence 0.171408 before, 0.190706 flat-only,
0.193772 flat-plus-topographic. Exported phase algebra RMS 0.000141 rad.
74,411 candidate overlap pairs measured, corrected duplicate-IFG coherence
0.249322; no accepted correspondence or phase/ESD threshold. Direct EOF/terrain
centre model differs from SNAP by median 5.794647 unwrapped rad, unexplained.
See docs/P11_SAME_PLATFORM_CONTROL_20261011.md. P1.1 remains OPEN and
scientific_readiness NOT_VALIDATED; no new downloads or production P1.2.


### 2026-10-11: orbit phase discrepancy isolated

Native degree-5 and both-original-EOF controls confirm the main orbit-model
cause of the earlier 5.794647 rad disagreement. Final nine-point absolute
residual median 0.008505 rad, maximum 0.026335; no fitted phase or cycle shift.
Reference crop arrays unchanged, degree-only reference/secondary arrays identical.
See docs/P11_SAME_PLATFORM_CONTROL_20261011.md and
work/same-platform-control-20261011/native-orbit-phase-controls.json.
This resolves the large model discrepancy, not scientific phase/ESD or accepted
burst correspondence. P1.1 remains OPEN; no new downloads or production P1.2.


### 2026-10-11: within-epoch correspondence and native ESD

Raw same-ground intra-epoch searches: nine locations per date, two windows;
36/36 usable, zero row shifts and at most one column shift; reciprocal
returns 8-9/9. Native local ESD completed on Jan-01/Jan-13 pair in 84.578s.
Estimated range 0.015625 and azimuth -0.004170606463 pixels; reference crop
arrays unchanged. Common-support AOI corrected coherence median
0.197111 -> 0.197923; amplitude NCC 0.303086 -> 0.302991.
Native settings are estimator thresholds, not independent acceptance.
See docs/P11_SAME_PLATFORM_CONTROL_20261011.md and snap-v10 esd-audit.json.
P1.1 remains OPEN / NOT_VALIDATED; ESD execution is now evidenced,
independent subpixel/ESD precision and broader continuity remain open.
No new downloads or production P1.2.


### 2026-10-11: bounded native ESD estimator sensitivity

Added explicit Periodogram/Average selection to the retained local ESD runner and auditor, plus `scripts/compare_same_platform_esd_estimators.py`. Comparison verifies input/evidence hashes, equivalent graphs except estimator/output, other parameters, exact AOI support masks, and baseline metrics. Native Average run completed in 81.594 s; azimuth difference from Periodogram is -0.002989152010 pixels, with zero reference complex-sample changes. Closeout ledger includes the sensitivity evidence. No production processor or new acquisition added; independent science gates remain open.


### 2026-10-11: ESD block diagnostics and output-status guard

Added `src/insar_monitor/esd_block_diagnostics.py`: signed weighted aggregation, weight concentration, RMS block spread, and leave-one-block-out sensitivity with explicit unsupported/one-block statuses. Processor weights are not inverse variances and these statistics do not certify accuracy. Added meaningful numerical/invalid-input tests and a regression test proving that a zero native exit with missing output is FAILED. The ESD runner now resets failure status after output verification errors. The new diagnostics, metadata importer, and runner guard pass 36 targeted tests.

Added optional `snap-bridge` dependency JPype1 1.6.0, installed only in the separate workspace diagnostic target. Pinned platform wheel fetched from PyPI with SHA256 verification: two requests, 385,527 response-body bytes, no radar download. Source for dependencies remains `pyproject.toml`; runtime/API environment is unchanged. Direct native operator capture is a P1.1 local diagnostic, not a production processor or alternative processing architecture.


Direct native ESD block capture is now executed and audited: 143.375 s, exit 0,
10/10 positive-weight blocks for both methods, exact reproduction of prior
native JSON shifts. Weighted RMS spread is 0.000643242080 pixels (Periodogram)
and 0.001506353878 pixels (Average); block-deletion ranges are retained. The
capture verifies reference/secondary roles before estimation, uses two active
processors and a 2 GiB heap, and reads metadata after native execution. Graph
export and initial bridge failures remain retained and excluded. Ledger still
has 5 passed / 4 open gates; these diagnostics do not establish independent
precision or scientific readiness.

### Approved processor runtime preflight (2026-10-11)

`scripts/check_isce2_runtime.py` performs bounded, read-only discovery of ISCE2 modules, topsStack entrypoints and host processor tools. It refuses to overwrite evidence, makes no network requests and does not execute SAR processing. Discovery success is explicitly distinct from compiled-extension or scientific validation.

Current report `work/isce2-runtime-preflight-20261011.json`: ISCE2_RUNTIME_NOT_DISCOVERED. Windows Python has no isce/isceobj/iscesys modules; Docker and stackSentinel.py are not on PATH. WSL launcher exists, but --status returns 50 and --list --quiet returns 1 with installation help; no usable Linux runtime was demonstrated. This is a runtime blocker for the approved independent ISCE2 comparison, not a new scientific failure. Existing deploy/Dockerfile serves the API and is not an ISCE2 processor image. Linux feature activation, distribution installation and possible system restart have not been performed. P1.1 remains open / NOT_VALIDATED.

Windows target clarified: the application remains on Windows; separate Linux processor runtime is allowed by the user. Hardware preflight confirmed firmware virtualization disabled despite SLAT support, with no active hypervisor. Prepared scripts/Enable-IsceWslPrerequisites.ps1 (administrator and virtualization guards, only WSL/VirtualMachinePlatform, NoRestart) and docs/WINDOWS_ISCE2_SETUP_UK.md. PowerShell syntax check passed. Script was not executed; no system installation or reboot performed. Firmware activation requires the user's physical BIOS/UEFI step. Retained hardware report: work/wsl2-hardware-readiness-20261011.json. P1.1 remains OPEN / NOT_VALIDATED.

### WSL1 Ubuntu installation update (2026-10-11)

User enabled the Windows Subsystem for Linux optional component in elevated PowerShell and restarted Windows. WSL default version was set to 1 and Ubuntu 26.04.1 LTS was initialized. Installed micromamba 2.9.0 and conda-forge ISCE2 2.6.5 / Python 3.12.15. Core imports succeeded and `stackSentinel.py --help` exited 0 after setting ISCE package paths. Real SAFE processing under WSL1 is not yet validated; no SAR processing or data downloads were performed. Evidence: `work/isce2-wsl1-runtime-20261011.json`; scientific readiness remains NOT_VALIDATED.

### ISCE2 runtime installed under WSL1 (2026-10-11)

Ubuntu 26.04.1 LTS is registered and running as WSL1 (kernel 4.4.0-19041-Microsoft). Installed micromamba 2.9.0 and conda-forge ISCE2 2.6.5 / Python 3.12.15 (222 packages; planned transfer size from package metadata 272,774,378 bytes). Imports of isce, isceobj and iscesys succeeded. Sentinel topsStack `stackSentinel.py --help` exited 0 after adding `<env>/share/isce2/topsStack` to PATH and `<env>/share/isce2` to PYTHONPATH. WSL1 only; legacy kernel compatibility for real Sentinel processing remains unvalidated. No SAR payload was downloaded and no SAR processing was run. Evidence: `work/isce2-wsl1-runtime-20261011.json`. P1.1 remains OPEN / scientific_readiness NOT_VALIDATED.

### ISCE2 metadata-only SAFE parse (2026-10-11)

ISCE2 2.6.5 `Sentinel1.parse()` successfully parsed both retained Jan-01 and
Jan-13 S1B IW2/VV SAFE annotations/manifests using their already cached precise
EOFs. It loaded nine and eight orbit vectors and returned mission, swath,
polarization, pass, dimensions, timing, range spacing and PRF for both inputs.
The TIFFs were supplied as paths for SAFE input validation only; neither TIFF
payload was opened and zero SAR samples were read. No network requests,
downloads, `extractImage`, or `stackSentinel` execution occurred. The
annotation-orbit fallback separately fails to load
`orbit2sch.abi3.so` due to undefined symbol `orbit2sch_`; using the retained EOF
avoids that path. This is a metadata-reader check only and does not validate
TIFF readers, full processing or scientific quality. Evidence:
`work/isce2-safe-metadata-20210101-20261011.json` and
`work/isce2-safe-metadata-20210113-20261011.json`. P1.1 remains OPEN /
scientific_readiness NOT_VALIDATED; production P1.2 was not started.

### Bounded ISCE2/GDAL TIFF window read (2026-10-11)

Using the same WSL1 ISCE2 environment, GDAL opened the existing Jan-01 and
Jan-13 measurement TIFFs read-only as one-band CInt16 rasters, each 25,820 ×
3,016. Three 32×8 windows per TIFF returned successfully (1,536 requested
sample values total). GDAL reports 25,820 × 1 scanline blocks, so the six
windows touched 24 complete rows per TIFF; this corresponds to 619,680 complex
values per file exposed to GDAL blocks. Physical disk bytes were not measured.
No full scan, ISCE `extractImage`, `stackSentinel.py`, download or scientific
operation occurred. This proves only selected TIFF payload access in this
runtime. Evidence: `work/isce2-safe-window-read-20261011.json`. P1.1 remains
OPEN / `NOT_VALIDATED`.

Correction from the support-mask audit: the initial edge/interior windows were
all outside the annotation valid-sample masks; their values are not evidence
about valid SAR samples. A bounded follow-up read one 32×8 window within each
burst's supported interval in each TIFF. All 1,024 requested values were
finite, annotation-supported and nonzero. The 16 touched scanlines per TIFF
correspond to up to 413,120 complex values exposed through full-width GDAL
blocks; physical disk bytes were not measured. This validates only selected
supported payload access. It does not establish AOI coverage, phase quality,
cross-burst continuity or science readiness. Evidence:
`work/isce2-safe-window-valid-payload-20261011.json`. P1.1 remains OPEN /
NOT_VALIDATED; production P1.2 was not started.

### Finer sampled AOI support estimate (2026-10-12)

Repeated the annotation-based support estimate for the structurally validated
Jan-01/Jan-13 pair at 5 m spacing. All 164,000 projected AOI grid centres were
located and had valid-sample support in both SAFE annotations; all fall in
burst 0. This used two annotation XML files and read no measurement TIFF
pixels, made no network requests, and ran no stack processing. Evidence:
`work/kyiv-pilot-2km-aoi-support-5m-20261012.json`.

The new grid is four times denser than the retained 10 m estimate and sixteen
times denser than the 20 m estimate. It remains a sampled estimate using
piecewise-affine interpolation of sparse geolocation tie points, so the AOI
acceptance gate remains OPEN. Phase/ESD acceptance, spatial continuity and
broader approved layout remain open; scientific readiness is NOT_VALIDATED.

### One-metre AOI support audit (2026-10-12)

Expanded the annotation-only coverage estimate to 1 m spacing using bounded
row chunks. It evaluated 4,100,550 projected AOI centres; both Jan-01 and
Jan-13 annotations located and marked every centre valid, all in burst 0.
No measurement TIFF pixels, network data or stack processing were used.
Evidence: `work/kyiv-pilot-2km-aoi-support-1m-20261012.json`.

This is a substantially denser estimate than the prior 5/10/20 m grids, but it
still interpolates sparse geolocation tie points and can miss sub-metre gaps.
Exact AOI-area coverage and independent geolocation accuracy remain open, so
the AOI gate stays OPEN.

### Approved January burst TIFF acquisition (2026-10-12)

Acquired the 16 previously missing TIFF payloads in the approved 22-burst
January layout. Offline cache validation confirmed all 16 selected granules,
their measured Content-Length values, and their local SHA-256 receipts. The
2,405,875,872 TIFF payload bytes completed within the 2,406,000,000-byte
response-body cap; acquisition attempts consumed 2,405,905,136 raw response
body bytes, leaving 94,864 bytes. The final TIFF resumed from a validated
checkpoint after the earlier run reached its time limit. Evidence:
`work/p11-authorized-layout-tiff-acquisition-20261012-retry10.json` and
`work/p11-closeout-ledger-20261012.json`.

This adds cached measurement inputs only. The 22 TIFFs have not been assembled
into full-layout SAFE products; metadata/orbit completeness, full AOI support,
cross-burst continuity and independent phase/ESD acceptance remain open.
P1.1 remains OPEN and scientific readiness remains NOT_VALIDATED.

### ISCE2 independent two-date interferogram diagnostic (2026-10-12)

Completed a local ISCE2 2.6.5 geometry-coregistration run for the Jan-01/Jan-13 IW2 VV pair and both bursts. It generated the merged 2868 x 949 interferogram, filtered interferogram and coherence. All 2,917 AOI geolocation cells had finite nonzero IFG values and valid band-2 coherence (median 0.363, mean 0.404). No network requests, unwrapping, deformation estimate or full-stack processing occurred. The nine-control comparison against SNAP was inconclusive: median absolute wrapped difference was 1.917 rad using the direct convention and 1.322 rad using the conjugate convention; source supports and phase processing differ. Evidence: `work/isce2-independent-pair-aoi-diagnostic-20261012.json`, `work/snap-isce2-same-ground-phase-diagnostic-20261012.json`, and `work/p11-closeout-ledger-20261012.json`.

Audited the installed TOPS resampling source and retained run settings. The wrapper estimates the azimuth carrier; the zero range-carrier message is the processor's explicit default when no range carrier is supplied. SLC flattening was enabled in secondary resampling, while the later IFG range-offset flatten option was false. Recomputed SHA-256 hashes for the four reported IFG/coherence outputs and confirmed they match the diagnostic report. This does not resolve the inconclusive SNAP phase comparison or establish phase acceptance. Evidence: `work/isce2-resampling-carrier-audit-20261012.json`.

This provides an independent processor output for one pair, not independent phase truth. AOI geolocation accuracy, cross-slice continuity and phase/ESD acceptance remain OPEN; P1.1 remains OPEN and scientific readiness remains NOT_VALIDATED.

GNSS reference feasibility check (2026-10-12): public official archives advertise daily RINEX v3 from 2021, but this pass did not verify specific station/date files or download observations. The closest located station candidate is about 9.1 km from the AOI bounding box; no collocated control or independent 2021 displacement series was established. This is a feasibility note only; AOI/geolocation and phase/ESD gates remain OPEN. Evidence: `work/p11-independent-geodetic-reference-feasibility-20261012.json`.

### Offline repository verification (2026-10-12)

`python scripts/check_project.py --report work/p11-project-check-20261012.json`
passed: 159 Python files compiled, 13 documents and 196 manifest paths checked,
zero checker errors. The full workspace pytest run initially failed collection
because the ACL-aware wrapper omitted the repository root from `sys.path`; the
wrapper now adds it, so `scripts.*` helpers import correctly. The rerun collected
the suite and reported 552 passed, 23 failed, 4 skipped. Fourteen failures in
`test_parent_slc_burst_compare.py` are blocked by absent optional `requests` and
`asf_search` packages. Nine ingestion/SAFE extraction failures hit Windows
`WinError 5` while traversing or cleaning temporary directories in this
sandbox. This is not a clean full-suite result; do not interpret it as a
production runtime or science failure. Detailed summary: `work/p11-verification-audit-20261012.json`.
P1.1 remains OPEN / `scientific_readiness: NOT_VALIDATED`; P1.2 remains gated.

### P1.2 contract preparation (2026-10-12)

Added `docs/P1.2_PREPROCESSING_CONTRACT_UK.md` as documentation-only preparation:
input provenance/checksum fields, orbit coverage and platform compatibility,
explicit DEM height datum and conditional `h = H + N`, mask semantics,
deterministic master-selection requirements, engine ownership of TOPS
deramp/resample/reramp, and reproducibility criteria. No processing code,
test, route, download, or product was added. The current TODO gate explicitly
bars advancing to production P1.2 while independent AOI geolocation/terrain,
observed cross-slice continuity, and phase/ESD acceptance remain open. The user
authorized contract preparation, not removal of that gate. `preprocessing.py`
remains an unimplemented placeholder; P1.1 is OPEN and scientific readiness is
`NOT_VALIDATED`.

### P1.1 closeout ledger integrity recheck (2026-10-12)

Resolved every declared artifact path in `work/p11-closeout-ledger-20261012.json`
against retained `work/` reports and `scripts/` sources, then recomputed SHA-256.
All 57/57 hashes match; no missing or changed artifact was found. Detailed
path-resolution and hash receipts:
`work/p11-closeout-ledger-evidence-integrity-20261012.json`. This confirms
evidence integrity only. The three science gates remain OPEN and
`scientific_readiness: NOT_VALIDATED`.

Official-source fallback review (2026-10-12): National Geoportal documentation
describes public metadata/catalogue and geospatial services, but also states
that access during martial law is limited to local self-government and central
authorities. No coordinate/elevation control-point extract in the pilot AOI was
verified or downloaded. Metadata and the 2010 ortho basemap do not establish
independent geolocation accuracy. Sources: [National Geoportal access](https://nsdi.gov.ua/docs/about/index.html),
[metadata catalogue](https://nsdi.gov.ua/docs/portal/3nabory_geodanykh/metadata_catalog.html).
The geolocation gate remains OPEN.

User confirmation (2026-10-12): no official Kyiv MGN coordinate/elevation
extract source is available. No AOI-local independent survey/control source
has been identified. The geolocation/terrain gate remains OPEN; observed
cross-slice continuity and independent phase/ESD acceptance are also OPEN, so
P1.1 cannot be scientifically closed on current evidence.


### 2026-10-14: bounded Calern adjacent-burst overlap diagnostic

Six local archives checked; four adjacent overlaps have 119–122 supported row pairs.
Sparse amplitude diagnostics completed offline; no TOPS deramp/coregistration or ESD
acceptance is claimed. ASF/CDSE common complex sample equivalence remains open.
Evidence: `work/paris-validation/calern-metadata-search/calern-adjacent-overlap-20261014.json`;
review and remaining steps: `work/paris-validation/calern-metadata-search/calern-adjacent-overlap-review-20261014.md`.
Scientific readiness remains `NOT_VALIDATED`.


### 2026-10-14: Calern TOPS deramp preflight

Six single-burst 800 x 1498 crops processed by installed SNAP. Six amplitude
preservation and float32 deramp-equation checks passed. No geometric
back-geocoding, cross-date coregistration or ESD was performed. Local Calern
DEM is missing; a separate one-tile acquisition plan awaits authorization.
ASF/CDSE same-burst complex equivalence remains unverified. Evidence/review:
`work/paris-validation/calern-metadata-search/calern-tops-deramp-review-20261014.md`.
Scientific readiness: `NOT_VALIDATED`.


### 2026-10-14: Calern native ESD diagnostic completed

This supersedes the earlier same-day missing-DEM dependency note. The explicitly
authorized DEM and two ASF parent XMLs were acquired (28,806,100 selected
response bytes total; zero new SAR bytes). Two CDSE bursts per date were
assembled offline by upstream burst2safe. All 131,392,576 complex samples
matched source bursts after assembly and again after SNAP read. Retained
precise EOF vectors, geometric back-geocoding, native Periodogram ESD and
flat-earth/topographic phase correction completed. Native corrections: range
+0.109375 px, azimuth +0.005709931783844678 px; these are estimates, not
independent residuals. Scientific readiness remains NOT_VALIDATED. Native
block weights, independent post-correction phase residuals and mixed-provider
complex equivalence remain open. Full evidence and limits:
`work/paris-validation/calern-metadata-search/calern-tops-esd-review-20261014.md`.


### 2026-10-14: Calern native ESD block evidence captured

Supersedes the earlier missing-block-evidence note. Native Periodogram and
Average each yielded ten positive-weight blocks. Periodogram exactly matched
the retained +0.005709931783844678 px correction. Deleting one block gives
0.005599669349..0.005764062605 px; Average gives +0.010191627159 px overall.
These are influence diagnostics, not independent residual accuracy or confidence
intervals. Native run exit 0 (109.078 s); provenance and summary recomputation
audit passed. No new downloads or production algorithm changes. Scientific
readiness remains NOT_VALIDATED; independent residual/phase acceptance and
ASF/CDSE same-burst complex equivalence remain open. Evidence: work/cd14a;
review: work/paris-validation/calern-metadata-search/calern-esd-block-review-20261014.md.


### 2026-10-14: Calern provider phase and held-out residual checks

One explicitly authorized ASF 2019-08-22 IW1/VV burst 187128 acquired:
132,429,604 bytes (160,000,000-byte cap). All 32,848,144 complex samples
exactly match retained CDSE; 29,868,621 valid nonzero phase samples have
zero difference. Direct original SAFE native deramp FAILED equivalence;
Doppler table lengths and native first-line-time context differ. Through
upstream offline burst2safe with the original parent XML/index 7, both
providers preserve every source sample and give exactly equal I/Q and
deramp phase on the 800x1498 crop. This supersedes the blanket untested
provider note for this pair only; original SAFE reader paths are not
interchangeable. Agreement does not prove physical common phase correctness.

A different masked amplitude-only estimator on 9 interior centers x 3
window sizes gave median correction [-0.04,-0.02] output pixels; spatial,
window and signal sensitivity remain substantial. It is independent of the
ESD statistic, not independent physical truth or demonstrated 0.005-pixel
precision. Numerical and provenance audits passed. Scientific readiness
remains NOT_VALIDATED; independent phase/geodetic accuracy acceptance and
whole mixed-provider multiburst validation remain open. No production
algorithm changed. Review and evidence:
work/paris-validation/calern-metadata-search/calern-phase-residual-review-20261014.md
work/paris-validation/calern-metadata-search/calern-phase-residual-closeout-20261014.json


### 2026-10-14: Calern DC-table effect isolated; before-control matched

Three controlled copies isolate DC-list composition as sufficient to reproduce
the direct ASF/CDSE native deramp difference for the tested burst. Acquisition
start/stop alone changes no output sample. Original archives remain untouched.
Audited ce14/cf14 dependencies use canonical burst2safe sources, not ct14
deramped rasters. Old cg14 before-control had a different metadata context.
New cmg14 omits only ESD from the retained graph; master I/Q exactly match
ce14 (2,396,800 samples per channel). Matched amplitude medians [azimuth,range]
change [-0.04,+0.05] to [-0.04,-0.02] px; all after-estimates equal prior cr14b.
Spatial/window sensitivity remains; no physical phase precision accepted.
Native controls and provenance/numerical audits passed. No downloads or
production algorithms changed. Scientific readiness remains NOT_VALIDATED.
Evidence: work/cx14, work/cmg14, work/cr14c. Review:
work/paris-validation/calern-metadata-search/calern-metadata-isolation-review-20261014.md


### 2026-10-14: Calern mixed-provider three-burst / two-overlap control

Offline canonical assembly and SNAP reading preserve all 197,088,864 complex
source samples exactly. Both native ESD estimators expose 20 positive-weight
blocks across two overlaps. Periodogram overlap corrections +0.0057099364 and
+0.0055402650 px; Average +0.0101915520 and +0.0143088065 px. Estimator disagreement
remains; block stability is not independent accuracy. Native range corrections
+0.125, +0.09375, 0 px include no independent confidence flag for the last value.
Separate amplitude check accepts 26/27 fixed patches; range medians +0.02,
-0.01, +0.03 px. Provenance/hash/native-metadata audit passed. No downloads.
Scientific readiness remains NOT_VALIDATED. Review:
work/paris-validation/calern-metadata-search/calern-three-burst-review-20261014.md


### 2026-10-14: external phase-reference preparation

Independent complex arithmetic verified on 27 fixed patches of ce314 I/Q;
raw spatial phase dispersion is not physical phase error. Downloaded bounded
public NGL IGS20 GRAS series and format specification (no SAR/authentication).
Both 2019-08-10/22 daily estimates exist: delta ENU [+2.147,-0.730,-3.806] mm,
formal sigma [1.052,1.300,4.281] mm assuming zero cross-epoch covariance.
No SAR/GNSS accuracy comparison yet: 2019 GRAS/GRCC local tie stability,
phase-center suitability, reference/LOS/atmospheric/ambiguity treatment remain
required. Scientific readiness NOT_VALIDATED. Evidence work/cphase14/review-uk.md.


### 2026-10-14: Calern external LOS feasibility and target extraction

Projected retained GRAS daily ENU delta onto orbit-derived secondary LOS at
GRAS: -4.2579 mm (positive toward satellite), formal sigma 3.5700 mm assuming
zero cross-epoch covariance; excludes atmosphere, sampling and GRAS/GRCC tie.
This daily reference alone cannot establish sub-mm phase accuracy. Audited
corrected cf14 target extraction across 45 fixed center/window variants; central
1-to-11-pixel window phase change 0.048509 rad is sensitivity, not error.
No SAR-minus-GNSS residual fitted; reference/atmosphere/height/tie unresolved.
No new payloads. Scientific readiness NOT_VALIDATED. Evidence work/cbudget14/review-uk.md.


### 2026-10-14: observed GRAS troposphere at SAR epochs

Bounded public NGL 2019 trop archive acquired (4 MiB cap), two retained days
verified at 288 records/day, 300-second spacing. Zenith delay delta +13.541 mm
(UTC-label scenario), +13.475 mm (GPS/UTC+18 scenario). Secant slant sensitivity
+16.365/+16.285 mm; NOT applied to SAR (time scale, VMF1/gradients/height/spatial
transfer and differential phase reference remain unresolved). Published
March 2019/2021 leveling is not an August 10/22 local-tie motion measurement.
Physical accuracy remains NOT_VALIDATED; no fitted SAR-minus-GNSS residual.
Evidence work/catmo14/review-uk.md. No new SAR payloads.


### 2026-10-14: Calern surveyed height and angular transfer sensitivity

Retained epoch-propagated apex WGS84 height 1320.36187 m; local bilinear
SRTM+EGM96 1314.08491 m, difference 6.27696 m. Fixed-lat/lon zero-Doppler
geometric phase sensitivity -0.00019555 rad/m, survey-minus-DEM effect
-0.00122462 rad (diagnostic sign; NOT applied to native SAR). Checked ECEF
roundtrip, geoid grid poles/seams, finite differences and source hashes.
GRAS/GRCC separation 111.62 m; identical-ZTD secant angular transfer changes
the two-date difference by +0.001254 mm, not a spatial-atmosphere estimate.
No new downloads or raster changes. Physical accuracy NOT_VALIDATED:
external differential reference and atmosphere/local-tie uncertainty absent.
Evidence work/chgeo14/review-uk.md.


### 2026-10-14: independent Calern reference dataset identified

EEA CIS2 UID 829 lists Calern corner-reflector time series/positioning
(levelling/GNSS), originator IGN UID 130, temporal coverage from 2018, Excel,
Restricted policy. Anonymous catalogue HTTP 200 archived with SHA-256; no
measurement payload accessed. Open search found no suitable August 10/22
2019 external series. Exact data request prepared, NOT sent. Physical accuracy
NOT_VALIDATED pending suitable external measurements and datum/uncertainty
contracts. No new SAR. Evidence work/cexternal14/review-uk.md.


### 2026-10-14: open Calern manuscript data extracted

HAL full manuscript retrieved and read (19 pages, PDF SHA-256 retained).
Table 2 GRAS-to-CR ECEF tie [13.184,107.821,-25.713] m and frame/epoch-specific
apex coordinates extracted. Section 3.4 gives 18-image SNAP-StaMPS study and
reflector temporal spread 0.46-0.76 mm for five lowest-spread PS after local
referencing, not independent physical accuracy. No August 10/22 ground-truth
table or covariance found in manuscript; plotted SAR series is not external
truth. No correspondence or SAR acquisition. NOT_VALIDATED.
Evidence work/carticles14/review-uk.md and extracted-calern-data.json.


### Calern independent ISCE2 diagnostic (2026-10-14)
Native ISCE2 topo/geo2rdr/resamp_withCarrier/generateIgram completed for retained 2019-08-10/22 IW1/VV, three bursts, range AOI 11000:12800. Three numerical complex IFGs exported; 119 file hashes verified. First SNAP comparison: 27 patches, median amplitude correlation 0.9979294, raw wrapped RMS 1.4631714 rad, locally constant-centered RMS 0.1844346 rad. ISCE2 ESD not applied; phase datum/geometry differences remain unresolved. Scientific readiness remains NOT_VALIDATED. Evidence: work/cifg-reference14/isce2-review-uk.md. No production processor integration or new SAR acquisition.


### Calern ISCE2 raw phase and native ESD diagnostic (2026-10-15)
Raw no-flattening comparison median wrapped RMS 0.2008332 rad; native ESD (-0.00168552 pixels, 143 multilooked points from only one overlap at default coherence 0.95) applied independently, comparison RMS 0.1892260 rad on non-overlap patches. Native ISCE geometric correction agrees with direct EOF zero-Doppler/8-state Lagrange ranges to max 0.00219145 rad at 27 native geometry points. SNAP geometric correction differences remain unresolved; no external physical accuracy acceptance. Evidence: work/cifg-reference15/review-uk.md. Scientific readiness NOT_VALIDATED.


### Calern geometric phase diagnostic correction (2026-10-15)
Earlier SNAP geometric-phase results from early-subset graphs are excluded from accuracy evidence: native coordinates were displaced 49–51 km. Original data and historical artifacts retained. Diagnostic original-grid restoration verifies all available I/Q samples exactly; missing outside support remains zero. Native SNAP correction-before-subset completed. Orbit polynomial degree 3 remains unsuitable in this diagnostic; degree 5 gives median SNAP/ISCE2 ESD+flattened wrapped RMS 0.188429 rad over 27 patches (one patch only 67 valid pairs). At 26 nonzero native SNAP geometry points, direct EOF/Lagrange zero-Doppler correction agrees within 0.004168082 rad; one zero-amplitude point excluded explicitly. Degree selection is diagnostic, not blind validation. Physical displacement accuracy remains NOT_VALIDATED. Evidence: work/cifg-reference16/review-uk.md and historical-result-exclusions.json. Old cf14/cifg14/cifg15 SNAP geometry interpretations must not be used as physical accuracy evidence. No new SAR download or production processor integration.


### Calern physical validation feasibility (2026-10-15)
Corrected target-window SNAP/ISCE2 phase differences 0.01762–0.02145 rad remain processor diagnostics. GRAS LOS -4.258 mm, formal sigma 3.570 mm rechecked from retained GNSS hashes; no SAR-minus-GNSS residual because reflector tie, datum, instantaneous epochs and atmosphere remain unresolved. Open ground-truth candidate DOI 10.17632/gtxcgbz789.1 identified (levelling/GNSS, 2018–2019, CC-BY-4.0); file inventory/content not acquired due HTTP403 and unavailable browser runtime. No new SAR or ground-truth files. Need verify actual benchmark files before planning bounded SAR acquisition. Physical status NOT_VALIDATED. Evidence work/cphysical17/review-uk.md.


### Polish ground-control workbook received (2026-10-15)
User supplied niwelacja_reflektory_SAR.xlsx (SHA256 1db80901375cb47ad6861929c9b5734f107fd29878531472679213d51f1a05c0). Five CRs, 2018/2019 PL-ETRF2000 GRS80h and PL-KRON86-NH; 30 arithmetic formulas independently reconciled to cached values. Vertical changes CR01 -457.1, CR02 -215.9, CR03 -49.9, CR04 -20.5, CR06 -15.3 mm. Both height differences identical with constant height anomaly; do not count as independent measurements. Exact dates/covariance absent, 2020 empty. Article campaign dates remain separate external context. Ground-control candidate available; no SAR processing/accuracy acceptance or downloads yet. Evidence work/cgroundtruth18/review-uk.md, ground-control.json. NOT_VALIDATED.


### Bounded cleanup and Polish SAR metadata feasibility (2026-10-15)
User-authorized cleanup removed 39 reproducible/failed derived numerical files (6,914,612,208 bytes), retaining source SAR, EOF/DEM, successful outputs, reports/logs/headers and pre-deletion SHA256 manifest. Free C: increased from 8.64 to 15.56 GB. Remaining 60 reference16 manifest artifacts rehashed successfully; 4 restored-grid rasters intentionally removed and tombstoned. Evidence work/cleanup-20261015/review-uk.md.
Article explicitly links DOI ground truth. Two ASF metadata-only queries (38,508 bytes, 16 records) confirm ASC175 2018-07-04/2019-06-29 full five-point scene-footprint coverage; adjacent slices are partial coverage, not separate epochs. DESC51/124 alternatives exist. Burst coverage, time-network, reference and uncertainty remain unresolved; no SAR acquisition or physical acceptance. Evidence work/cgroundtruth18/sar-feasibility-uk.md. NOT_VALIDATED.


### Polish burst-network metadata audit (2026-10-15)
ASC175 one burst 175_374035_IW2: 61 dates, all five catalogue points covered, ~9.808 GB TIFF. DESC124: 122 records are 61 dates of two adjacent bursts; main 124_264971_IW1 alone covers all five each date, ~8.141 GB TIFF. Six-day metadata spacing does not establish phase connectivity. Proposed two-date DESC124 visibility-only pilot 2019-06-20/26, 180,000,000-byte archive cap, 360,000,000-byte aggregate including bounded XML and retry traffic; awaiting bounded download authorization. No SAR downloaded, no ESD/physical validation. Evidence work/cburst19/review-uk.md and pilot-plan.json. NOT_VALIDATED.

### Polish two-date pilot acquisition completed (2026-10-15)
User authorized increased bounded downloads. DESC124/264971 IW1 VV 2019-06-20/26: two TIFF and two XML, 280,952,854 source bytes. Limits 250 MB/TIFF, 8 MB/XML, 520 MB total; conservative transfer accounting 493,407,400 including interrupted overlapping attempts. Single-process file lock and progress receipts added. SHA256 rechecked; XML satellite/swath/polarization/index7/time checked; both TIFF fully decoded to complex64, 1504x22284/22285. Three nonzero finite 32x32 reader windows per date. No physical accuracy, reflector visibility, annual phase continuity or ESD acceptance. NOT_VALIDATED. Evidence work/cburst19/download-review-uk.md, downloads/receipt.json, reader-validation.json. Next: locate five reflectors and assess usable phase support.

### Polish pilot reflector-window diagnostic (2026-10-15)
Offline annotation-orbit zero-Doppler projection of five 2019 GRS80 controls into each June burst: all 10 predictions inside first/last valid sample support. Four targets have strong local peaks within <1 row and ~1-2 range pixels of predictions on both dates. CR03 June26 has a stronger competing neighbor; a closer local peak is 8.228 dB below that maximum, so independent peak picking is unsafe. Hermite vs 8-state Lagrange same-orbit projections differ by <=0.000582 row / 0.000089 range pixel: numerical agreement only. Peak/median is not SCR/coherence; no raw TOPS phase comparison, no physical validation. NOT_VALIDATED. Evidence work/cburst19/control-windows-review-uk.md, control-windows.json, locate_controls.py. Next: reader/SAFE adaptation and small native-geometry coregistration; preserve CR03 ambiguity.

### Polish coregistration preflight (2026-10-15)
Upstream local2safe assembled both June epochs offline; every complex source sample compared exactly, zero mismatches. Native WSL ISCE2 Sentinel1 parse and virtual extraction passed for both, one burst each, embedded annotation orbit only (not InSAR grade). Amplitude-only log-power diagnostic excluding central 11x11 target: 65x65/97x97 windows at all five controls select integer residual [0,0] around predicted orbit shift; NCC 0.202-0.530, no boundary hits. No complex resampling, phase comparison, DEM topo, deramp/reramp, precise orbit processing or ESD performed. Additional one DEM and two precise EOF downloads <=80 MB requested, awaiting explicit answer; no new downloads. Evidence work/cburst19/coreg-preflight-review-uk.md, safe-inputs/execution.json, isce-inputs/execution.json, amplitude-alignment.json. Scientific readiness NOT_VALIDATED.

### Polish precise-orbit DEM geometric coregistration (2026-10-15)
Authorized one DEM + two ESA precise orbits <=80 MB: 19,945,389 bytes incl. ESA listings; ZIP CRC, hashes, orbit coverage/units and five-point DEM support passed. SRTM40_02 EGM96 heights converted using retained local EGM96 grid, h=H+N (40.377-42.671 m over crop). Native WSL ISCE2 precise-orbit reader -> 1504x1000 range crop -> topo -> geo2rdr -> resamp_withCarrier -> generateIgram completed offline. First Windows-backed shelve chmod failure retained; r2 native /tmp success copied to workspace. Unflattened IFG, no ESD or physical accuracy acceptance. 1,410,555 common valid IFG/pair pixels agree with master*conj(secondary), max relative error 1.142e-7; 6769 nonzero pairs excluded by IFG mask. 5x5 complex local correlation 0.900-0.958; CR03 declines to .407 at9x9 and .235 at17x17, target ambiguity persists. NOT_VALIDATED. Evidence work/cburst19/coregistration-review-uk.md, auxiliary/receipt.json, coregistration-r2/execution.json and output-qc.json. Next: geometry phase correction and residual subpixel/target-isolation checks. VRTs still reference native /tmp paths; preserve/rebase before cleanup.

### Polish native flattening and residual estimator sensitivity (2026-10-15)
Native generateIgram -f completed offline in separate output. 1,410,555 valid pixels match float64 offset-phase formula: max wrapped 5.750e-8 rad, RMS1.266e-8. Recomputed secondary orbit.geo2rdr at five topo coordinates differs from native float32 offset correction <=0.000467 rad (same-orbit numerical check, not independent truth). Secondary-master startingRange=+0.107300052885 m: native pixel-offset flatten leaves a constant full-range geometry term +24.309992895 rad; explicit additional exp(-i*term) needed for full range difference, no phase fitting applied. Bilinear log-power residual estimator yields ~0.24-0.39px, but padded Fourier shifts mostly ~0.00-0.085px; CR04 row .219/.095 for65/97 windows, method/window sensitivity retained. No residual shifts applied, no ESD/phase accuracy acceptance. CR03 phase changes .057rad between5x5/9x9 and nearby competing bright target remains ambiguous. NOT_VALIDATED. Evidence work/cburst19/phase-check-review-uk.md, phase-check/results.json, residual-fourier.json. Next: fixed reflector identification/isolation and TOPS azimuth phase-sensitivity/residual check; not annual physical validation.

### CORRECTION: Polish flatten ownership and measured TOPS sensitivity (2026-10-15)
Native resamp_withCarrier default flatten=True: original coregistration-r2/ifg already once corrected. Later phase-check/ifg-flat is DOUBLE corrected and excluded; previous unflattened wording, phase interpretation and extra constant-range correction recommendation withdrawn. Controlled --noflat resampling + generateIgram -f vs default resampling + IFG agrees over1,410,555 pixels RMS4.696e-8 rad/max2.840e-7 (implementation consistency only). Actual offset perturbations +/-0.001,+/-0.01px produce5x5 phase response ~21-27rad/azimuth px. First perturbation series excluded because copied offset XML referenced baseline; r2 rebinds headers and asserts changed complex output. Fixed master-peak3x3/9x9 power fraction CR03 falls72.0%->7.5%, secondary competing maximum [+1,+4]px and central pixel -9.663dB; exclude CR03 from reliable phase control. Other targets fractions75-88%. No ESD, measured real azimuth error, physical or annual validation. NOT_VALIDATED. Current evidence work/cburst19/tops-sensitivity-review-uk.md, flatten-ownership/results.json, tops-sensitivity-r2/results.json, tops-sensitivity/fixed-target-support.json. Adjacent burst/overlap needed for ESD, not yet authorized or downloaded.

### Four Polish candidates retained; adjacent ESD scope concretized (2026-10-15)
User agreed to proceed without CR03. Retain CR01/02/04/06 as candidates only, no stable reference or physical acceptance. Reuse correct once-flattened fixed-master phases in four-control-selection.json. Existing original parent XML and ASF catalogue establish exact264972 IW1 VV index8 on both June20/26 dates, same parents as existingindex7. Annotation-only nearest-line support withinrange18000:19000 gives123/124rows (~123k/124kpixels), not coherence or ESD acceptance. Local neighbor TIFF absent. Requested explicit two-new-TIFF authorization <=250MB each/520MB aggregate, reuse XML/EOF; no payload downloaded pending answer. Native overlap_withDEM and estimateAzimuthMisreg available. Existing DEM coverage must be assessed for overlap; full neighbor extends below50N, not silently assumed covered. Evidence work/cburst19/four-controls-esd-review-uk.md, esd-overlap-plan.json. NOT_VALIDATED.


### Polish native ESD overlap and failed scale gate (2026-10-15)
Authorized adjacent264972 IW1/VV TIFFs June20/26 downloaded:268172092 source bytes,268213688 network body bytes <=520MB. SHA256 rechecked, dual-burst SAFE134063552 complex samples exact. Native overlap topo/geo2rdr/resampling/IFGs/ESD completed offline inside DEM; once flatten only. 5x15 looks ->24x66; threshold.95 has0 eligible samples. Lower-threshold medians -.000676 to-.001036px are diagnostic and NOT accepted: controlled +.001px perturbation in BOTH maps recovers -.000329264px median/118886pixels, scale gate unresolved. First partial-map perturbation excluded, retained. No real correction applied. Next: audit offset temporal coordinates vs full-source carrier/frequency formula; do not fit arbitrary factor or claim mm accuracy. CR03 excluded, four candidates retained. Evidence work/cburst19/esd-review-uk.md, esd-estimate/results.json and known-offset-response-r2.json. NOT_VALIDATED. Preserve native /tmp VRT targets.


### Polish ESD coordinate scale localized; quality gate still open (2026-10-15)
Analytical secondary carrier derivative at actual source_row=local_row+geo2rdr_offset gives ~-60.783rad/px. Native factor ~+182.355 combines master60.815 and secondary121.540 with topStart/botStart added to source-referenced offsets; conventions differ from secondary-only perturbation. Not a universal upstream bug claim. Separate analytical factor recovers imposed+.001,+.01,-.01 as+.000987826,+.010003200,-.010003165px; actual float32 deltas explain small-probe median deviation. Observed/predicted phase median ratios .99978-.99982; same-source numerical consistency only. Offline width4000 overlap native processing completed inside existing DEM,24x266 multilooked. Threshold.95 yields only4 spatially correlated points; native estimate retained EXCLUDED, exploratory analytical estimates NOT_ACCEPTED. No correction/downloads, no independent physical or annual accuracy. Current work/cburst19/esd-scale-review-uk.md, esd-coordinate-audit/scale-response.json and wide-exploratory-estimate.json. NOT_VALIDATED. Preserve /tmp VRT targets. Next scientific gate requires adequate coherent support and independent processor/physical comparison.


### Polish independent SNAP processor comparison completed (2026-10-15)
Offline SNAP read both dual-burst SAFE:134063552 complex source samples exact. Local precise EOF vectors injected into separate metadata copies. Native Back-Geocoding -> Interferogram flat+topo (orbitDegree5) -> final4000x3008 crop completed, no ESD/no early subset. At4 fixed controls, SNAP/ISCE master coordinates differ0.67-2.78m (cross-model, not geolocation truth). 5x5 amplitude correlations.9964-.9993; raw mean phase differences+.6991..+.8774rad, not phase acceptance. Real raw --noflat vs once ISCE audit over1410555pixels matches offset-only correction RMS4.375e-8rad. Separate metadata-only starting-range term+.107300052885m implies diagnostic rotation+.822748334rad; arithmetic variant means become-.12369..+.05461rad, centered RMS.1105-.4498rad. No phase fitting, second full flatten, baseline mutation or new download. Historical double-flat products remain excluded; previous production advice not reinstated. Work/cburst19/snap-independent/review-uk.md, comparison.json and range-origin-diagnostic.json. NOT_VALIDATED. Next separate geometric-model phase from complex resampling on each native coordinate grid; real azimuth/physical/annual gates remain open.


### Polish geometry vs resampling comparison separated (2026-10-15)
Independent numerical 8-state EOF Lagrange zero-Doppler at4 own-coordinate points: SNAP fep+topo agrees with direct geometry <=.002869rad; ISCE offset+metadata-origin <=.001020rad. Shared orbit/DEM, not independent physical reference. Reconstruct raw SNAP IFG via exp(i*(output float32 fep+topo)) and compare true ISCE --noflat. Fixed5x5 cross-amplitude-weighted mean phase differences -.004158,-.003630,+.003386,-.001710rad; weighted RMS .004939-.017384rad, normalized complex correlation .996959-.999385. Unit-weighted RMS .1175-.4711rad retained; bright-target weighting not a universal phase bound. Reconstruction includes float32 correction quantization. No empirical phase fitting or correction applied, no download. Current work/cburst19/snap-independent/review-uk.md, own-coordinate-geometry.json and resampling-phase-comparison.json. Local numerical compatibility improved; real ESD/physical/annual gates NOT_VALIDATED.


### Polish physical-validation stage1 2018 completed, annual gate open (2026-10-15)
User authorized4 burst TIFF,2XML,2precise EOF and larger than1.1GB; executor retained1.1GB cap. Network551575110bytes. Full identity/SHA256/complex decode passed; dual-burst SAFE134060544 complex samples exact. Main short pair native precise-orbit/DEM topo/coreg/once IFG and4000-column overlap completed offline. Fixed master target maxima remain[0,0]secondary forCR01/02/04/06,5x5 correlation .951515-.975075,3x3/9x9 power .814-.916. CR03 excluded. ESD.95 has17samples(16first quarter,1third), nativefactor excluded (~3x coordinate mismatch); analytical+.01px probe recovers+.010012763px/478743pixels. No real ESD correction/annual physical acceptance. Ground annual LOS preliminary -437.315,-128.711,+.841,+1.873mm includes horizontal components, no ground-guided cycle choice.57dates/114newTIFF(~15.210GB) remain for annual network, proposed20GB transfer/5GB staged cache; full network and disposal of only new verified temporary full inputs not yet explicitly authorized. Current work/cburst19/physical-validation/stage1-review-uk.md, protocol-uk.md, annual-network-plan.json. NOT_VALIDATED. Native /tmp links retained.


### Polish fixed-target annual phase contrast completed (2026-10-15)
Offline native ISCE2 pair S1A 2018-07-01 -> 2019-06-26,360 days, on existing SAFE/precise EOF/DEM,4000 range columns. Native carrier resampler applied default flatten once; IFG formed without -f; ESD omitted because existing estimator/support not accepted. Fixed 2018 master peaks held at same pixels in secondary; all 9x9 secondary maxima [0,0]. 5x5 phase/correlation CR01 +.107rad/.950; CR02 -.172/.938; CR04 +.332/.929; CR06 -.514/.970. Metadata-derived delta starting range=0.000m, no fitted phase origin. Ground ENU projected using both endpoint look vectors from exact 2018/2019 POEORB at each survey coordinate; this changed each ground LOS prediction by <.008mm from the former 2019-only geometry. Ground LOS contrasts vs SAR: independent CR01-CR02 residual -.524rad (+2.31mm toward satellite); CR01-CR04 +1.035rad (-4.57mm); CR01-CR06 +1.647rad (-7.27mm). Remaining 3 pair values retained but dependent. Full cycles unresolved; residuals do not agree modulo 2pi, so no physical acceptance; NOT_VALIDATED. Ground campaigns July2-4 2018 / June28-30 2019, SAR endpoints 1-3d early. No annual network downloads. Evidence work/cburst19/physical-validation/annual-pair/{execution.json,annual-comparison.json,annual-ground-geometry.json}, run_annual_pair.py, analyze_annual_pair.py, audit_annual_ground_geometry.py, stage1-review-uk.md. Preserve /tmp/poland_annual_pair_20261015 because native VRT reference it. P1.1 empirical pairwise comparison complete; multi-epoch cycle closure/phase-center/atmosphere gates remain open.
An independent SNAP implementation then read the same two SAFE with injected precise EOF metadata copies and local DEM; Back-Geocoding/Interferogram ran in a bounded local job (no network nodes), no ESD. For fixed5x5 targets, SNAP−ISCE wrapped phase CR01 +.004, CR02 -.047, CR04 +.096, CR06 -.039rad; same-pixel complex correlation .9982-.9996. SNAP-ground residuals on three independent contrasts -.473,+.943,+1.689rad modulo2pi; conclusion of non-agreement with ground unchanged. This supports cross-implementation numerical consistency at those patches, not physical truth. Current work/cburst19/physical-validation/annual-pair/snap-isce-comparison.json and snap/execution.json; retain SNAP outputs for provenance. No cycle choice, correction, or network download. NOT_VALIDATED.

### P1.2 input manifest preflight (2026-10-18)

Implemented `src/insar_monitor/processing/preprocessing.py` as a fail-closed local input validator and deterministic preparation-manifest builder. It validates Sentinel-1 acquisition/burst layout declarations, exact SLC-burst asset membership, orbit platform and full acquisition-time coverage, locally resolved asset paths, byte counts and SHA-256 values, explicit DEM CRS/grid/height datum, conditional geoid metadata for orthometric-to-ellipsoidal use, distinct valid/invalid/NoData mask values, stable grid declarations, engine name/version/build digest, source commit, and caller-supplied ordered master criteria. Master ties and missing eligibility fail with structured reason codes. Manifest IDs hash canonical content; the writer refuses to overwrite an existing manifest.

No download, raster rewrite, reprojection, resampling, SAR engine execution, route/worker integration, phase processing, or scientific acceptance was added. Raster metadata are currently declared inputs rather than independently read from TIFF/VRT/ISCE sidecars; engine-specific compatibility and targeted tests remain open. P1.1 remains open and scientific readiness remains `NOT_VALIDATED`. User explicitly authorized transition to P1.2 in the 2026-10-18 request.


### Review increment 2A — 2026-11-24

D01-D03: added CLI output/read-set protection and write-once reports, required
DIMAP/ENVI artifact checks before completion in the three reviewed runners,
and nonzero verification exits for mismatch/incomplete evidence.
This is a bounded safety increment, not completion of P2.1 or scientific admission.
Actual tests, environment limits and remaining blockers: [REVIEW_PROGRESS.md](REVIEW_PROGRESS.md).

### Review increment 2B — 2026-11-24

Subset coverage now uses only the accepted product set; multi-burst preparation recomputes
selected AOI coverage against the declared threshold. Preprocessing is bound to an intact
selected plan and checks actual GeoTIFF EPSG/grid/NoData metadata plus required SAFE manifest
and annotation inputs. This is local structural readiness; native engine and science gates
remain blocked. See `REVIEW_PROGRESS.md`.
## Review increment 2C (2026-11-24)

Recursive installed-package source identity, explicit tracked-helper admission, pair-review
negative contracts and truthful absent test evidence are implemented and unit tested. The
obsolete wheel that disagreed with source is no longer an active artifact. Clean wheel build,
install smoke and diagnostics extras installation are environment-blocked, so release/build
readiness remains BLOCKED. No native SAR or scientific processing was run.

## Review increment 2D (2026-11-24)

The existing multiburst subprocess boundary now retains native logs and supervises the exact
process tree. Windows validation covers a parent that exits before its child and deadline
cancellation; POSIX process-group behavior is implemented but was not executed on this host.
The reviewed ESD diagnostic has a per-attempt SNAP home and fresh sidecar binding. Local asset
imports are recoverable under a per-key lock. Durable SQL leases/DAG execution and real native
engine acceptance remain unimplemented or blocked; scientific status remains NOT_VALIDATED.

## Review increment 2E - 2026-11-26

CDSE metadata parsing now rejects truncated/fractional IDs and incomplete, naive, non-UTC or
inverted acquisition times. CDSE JSON and archive reads enforce streaming byte caps and one
end-to-end monotonic deadline; request and disk budgets cover redirects and paired downloads.
Archive staging is exclusive and final publication is atomic/no-clobber. ASF physical request
counts include retries and failed attempts. Targeted Windows tests pass; live CDSE, alternate
filesystem behavior, clean diagnostics extras and scientific processing remain unverified.
Full-suite status and exact commands are recorded in `REVIEW_PROGRESS.md`.

## Review increment 2F - 2026-11-26

Circular phase summaries now use circular statistics and mark numerically undefined means.
Deburst row mapping requires and records a caller-selected terminal sample policy; native SNAP
acceptance remains blocked until that policy is verified against actual processor output. The
reviewed GNSS/orbit diagnostics reject naive timestamps and explicit runtime data guards replace
assertions in the cited helpers. Parent SAFE sample comparison now checks complex-integer TIFF
SampleFormat and I/Q layout before byte comparison. Unit and cached-header checks pass; full-suite
dependency failures and remaining native/time-scale blockers are detailed in `REVIEW_PROGRESS.md`.

## Scientific validation source audit, 2026-11-29

For base `b0451326f56f55b766a503870244790ea002cb5e`, corrected native ISCE2 reference-date formatting and MintPy loaded-stack output path. Strengthened quality-ledger holdout/type/not-applicable checks. These are software contract fixes; the full quality product remains unimplemented and `scientific_readiness=NOT_VALIDATED` is preserved.

Fresh Linux/Python 3.12.14 validation: original 697 passed/7 skipped; patched 713 passed/7 skipped; focused 38 passed; the same focused tests on original source 19 failed/19 passed. Repository checks and isolated wheel import/CLI smoke passed, with 77 package files matching patched source. No native engine or physical/geodetic validation was executed. Detailed scope, remaining defects and next steps are in `docs/SCIENTIFIC_VALIDATION_AUDIT_20261129_UK.md`, `docs/CODEX_SCIENTIFIC_VALIDATION_NEXT_UK.txt` and `reports/scientific-audit-20261129/validation.json`.

## Embedded ISCE2 S1 engine integration, 2026-12-01

Added the supplied 0.4.0 source package, Windows DLL, native sources/notices,
reference material and engine tests. Added single-swath and scene-stack host
adapters plus an `embedded` dependency extra and wheel package-data rules. The
full Windows host + engine regression run passed (1506 passed, 14 skipped,
23 subtests); installed engine self-test passed 11 groups and the built host
wheel contains the package, adapters and DLL. Detailed evidence and limits:
`docs/isce2_s1/HOST_INTEGRATION_REPORT_UK.md`.

For the embedded ISCE2 path, project-level jobs/SAR workers, UI run controls,
and HDF5 consumption by SBAS/MintPy remain unimplemented. Native ISCE2 rebuild
was blocked because CMake is unavailable on this machine. No real
SAFE-to-output or independent IPF/reference comparison was performed.
Scientific readiness remains `NOT_VALIDATED` and no run is promoted by the
unit/synthetic checks. The later prepared-stack PS route is tracked below.

## PS-InSAR Engine 0.2.0 integration, 2026-12-01

The supplied `E:\project_insar\workspace\psinsar_windows_source_0.2.0\psinsar_windows`
source manifest matches the vendored engine source identity. Prepared-stack
adaptation, the local run/API path, and a results workbench are implemented in
separate increments. Windows packaging now has a frozen host spec, per-user
Inno Setup installer recipe, and a runtime that selects the adjacent frozen
worker. The engine worker was built on Windows with native kernels disabled:
301 tests passed; the frozen executable passed runtime checks, synthetic known
truth, isolated and tiled runs, tiled resume, and NDJSON protocol checks.

The single host installer was not compiled because Inno Setup is absent. Native
kernel compilation was not attempted because CMake and Visual Studio Build
Tools are absent. No clean-VM install or real SAR stack run has been verified;
synthetic engine status is not physical/scientific validation. Prepared PS
stacks remain the only PS processing input, and readiness stays
`NOT_VALIDATED`. See the build script and installer recipe under `tools/` and
`packaging/`.
