# Changes

## 0.2.0 - 2026-11-30

### Numerical processing

- Added spatial unwrapping of bounded-time phase increments and redundant
  temporal graph integration, preserving nonlinear deformation and measured
  phases with explicit missing-support/cycle-conflict diagnostics.
- Added explicit weighted-L1 temporal integer consensus with a separate strict
  dual uniqueness certificate, numerical stationarity/roundoff guards, count
  and weight rejection gates, and redundant paths to the original datum.
  Preserved original conflicts and per-link rejection evidence after repair.
  An independent exhaustive small-graph oracle checks accepted optimum labels.
- Added an independently implemented CLAP-family adaptive spectral filter,
  weighted irregular-point gridding, normalized overlap-add and four-fold
  held-out prediction without target-phase feedback into trained backgrounds.
- Hardened selection convergence, degenerate baseline treatment, DEM search
  boundary rejection and native/NumPy equivalence tests.
- Added adaptive metric core/halo tiles and robust overlap-graph alignment of
  displacement, velocity, fitted DEM phase and raw unwrapped phase. Disconnected
  datums, insufficient support and contradictory overlaps are explicit.
- Fixed final IRLS weight/covariance consistency and exported fit weights,
  effective observation counts and outlier fractions.
- Added bounded APS support gates and an applied-support mask; unsupported
  corrections no longer masquerade as valid zero estimates.

### Data and integration

- Added bounded HDF5/NPZ-to-NPY materialization with content checks, cancellation,
  disk-budget checks, atomic publication and Windows-compatible mapping cleanup.
- Fixed unsigned/integer geometry normalization before phase-sign reversal.
- Added complete result contract validation at HDF5/CSV/GeoJSON boundaries.
- Preserved int64 IDs through JSON/GeoJSON using decimal strings.
- Added `run-tiled` CLI and `run_tiled` worker method with automatic input cache.
- Tightened worker JSON/type validation and deterministic error correlation.
- Extended source/build/native identity checks, including loaded-library hashes
  and refusal to combine or resume results from changed implementation bytes.
- Added a .NET 8 owned-process client with bounded protocol and stderr handling,
  cancellation, timeouts and no external NuGet dependencies.
- Expanded Windows source/frozen/tiling/NDJSON build gates and supplied an
  Inno Setup include fragment for the parent application's single installer.
- Set and restore UTF-8 native-pipe and console encodings in the build script
  so Windows PowerShell 5.1 does not corrupt Cyrillic NDJSON input paths.
- Added `check-runtime`, which executes an actual conflicting-graph HiGHS solve
  and verifies its analytically known solution in a packaged installation.
- Set a private frozen-worker numerical-thread default of one with an explicit
  `PSINSAR_NUM_THREADS` override, without changing the parent's environment.

### Compatibility and evidence

- Default selection/unwrapping remain `knn` and `spatial`; advanced modes are
  explicit configuration choices with measurable support/coverage limits.
- Existing stack/result schema version 1 remains, with additional diagnostics.
  GeoJSON ID consumers must accept string IDs. Python/HDF5 IDs remain int64.
- Mosaic canonical uncertainty fields are NaN until datum-alignment error is
  propagated; conditional local uncertainties remain in `source_*` fields.
- Numerical tests, real-stack runs and runtime packaging checks are reported
  in `verification/VALIDATION_REPORT.md`. Those results do not establish a
  literal StaMPS port, field accuracy or an unexecuted Windows release gate.

## 0.1.0

Initial independent PS pipeline, C++ DEM/coherence kernel, StaMPS MAT importer,
canonical data/result contracts, optional nuisance models, reference comparator,
resumable processing and Windows packaging source.
