# Prepared PS stack contract

Schema: `psinsar.stack/1`. All point arrays preserve the same order. Inputs are
single-reference, already coregistered and nominally topography/flat-earth
corrected. The engine estimates residual height, not the original terrain DEM.

| Field | Shape | Meaning |
|---|---|---|
| `phase_rad` | N x T, real float | Wrapped phase in [-pi, pi]; NaN is missing |
| `xy_m` | N x 2 | Distinct finite projected/local metric coordinates |
| `dates` | T | Sorted unique YYYY-MM-DD calendar dates, years 0001-9999; master included |
| `reference_epoch` | integer | Zero-based master date index |
| `phase_convention` | string | `secondary_minus_reference` or `reference_minus_secondary` |
| `topo_phase_per_m` | N x T or T | Signed derivative of IFG phase wrt residual height, rad/m |
| `wavelength_m` | scalar | Actual radar wavelength in metres |
| `amplitude` | N x T, optional | SLC amplitude, not intensity/IFG magnitude; zeros treated missing |
| `amplitude_dispersion` | N, optional | Actual precomputed amplitude standard deviation / mean |
| `point_ids` | N, optional | Unique signed-64-bit-compatible integer persistent IDs; generated only if absent |
| `lonlat_deg` | N x 2, optional | WGS84 longitude then latitude for GeoJSON |
| `metadata` | JSON object | Processor, source hashes, geometry provenance, coordinate frame |

Amplitude or amplitude dispersion is required. Missing data must use NaN, not
zero phases or infinities. Every point has exactly zero phase and zero height
sensitivity in the master column. Master phase is excluded from statistical
coherence and regression degrees of freedom.

The canonical phase is `angle(secondary * conj(reference))`. Positive output
LOS is towards the satellite, with `d_mm = phase * wavelength_m * 1000/(4*pi)`.
For opposite input phase convention, **both phase and its signed height
derivative** are negated during normalization. An unknown phase convention
must be resolved in the upstream adapter, not inferred from the sign of a map.

The optional geometry helper uses
`g = -4*pi*B_perp/(wavelength*range*sin(incidence))`. Its signed perpendicular
baseline orientation must agree with this formula. If the preprocessor uses
another convention, provide the actual derivative directly. Do not replace
incidence with look angle or degrees with radians.

## Storage

`write_stack(path, stack)` supports HDF5 or NPZ. `manifest_json` stores schema,
wavelength, reference epoch, phase convention and metadata. Arrays use the
names above. NPZ never contains pickled objects. HDF5 uses compressed datasets.

For an NPY directory, `stack.json` contains these same attributes plus an
`arrays` mapping from canonical array names to relative `.npy` paths. Arrays
are memory mapped. Paths cannot escape the directory. Some processing stages
allocate full candidate matrices; memory mapping is not a claim of fully
out-of-core processing. The pipeline estimates and enforces a working-set budget.

`read_stack(path, mmap_directory=...)` materializes a canonical HDF5/NPZ input
in bounded row blocks. Integer DEM derivatives become float64 before any sign
reversal, avoiding unsigned overflow or a later full-matrix conversion. A private
staging directory is validated before atomic publication. Source/array hashes
and metadata checks detect changed or incompatible cache reuse. Cache validation
failure releases memory mappings before cleanup, including on Windows.

Ordinary HDF5/NPZ reads check a configurable uncompressed-array budget before
loading. Disk materialization also checks available space; both the compressed
source and expanded NPY cache can coexist. The caller owns cache retention.
The tiled worker creates its cache next to, and outside, the output directory.

## StaMPS import

`psinsar.stamps.read_stamps_patch` supports `psN`, `phN`, `bpN`, `daN`, optional
incidence files and `parms`. MATLAB v5 and HDF5 v7.3 are supported. HDF5 point
crops are loaded before reading large phase matrices. Point IDs, master and
dates come from source metadata. Unavailable geometry raises an error.

`laN.la` is not universally interpreted as incidence. This importer accepts
that interpretation only when source processor metadata identifies the
GAMMA/SNAP loader documented in the pinned upstream source; otherwise provide
incidence explicitly or use a genuine incidence field.

## Result

Schema: `psinsar.result/1`. `result.h5` contains the selected point IDs,
coordinates, dates, component labels and reference IDs; measured wrapped and
reconstructed unwrapped phases; DEM sensitivity, removed APS/ramp; selection
statistics; displacement, velocity, effective DEM error and formal standard
deviations; fit validity, condition numbers; spatial edges and branch metrics.

Additional version 0.2 arrays:

| Field | Shape | Interpretation |
|---|---|---|
| `dem_phase_rad` | N x T | Actual fitted height phase term, in the selected component datum |
| `fit_weights` | N x T | Final robust-fit weights; NaN for master/missing/failed fits |
| `fit_outlier_fraction` | N | Fraction of fitted observations with weight below 0.5 |
| `fit_effective_observations` | N | Kish effective count of final positive fit weights |
| `aps_supported` | N x T, bool | An atmospheric correction was supported and applied; master is false |
| `aps_temporal_support_count` | N x T | Available bounded temporal neighbours, when APS enabled |
| `aps_spatial_support_count` | N x T | Available bounded spatial neighbours, when APS enabled |
| `temporal_support_count` | N x T | Accepted temporal-link degree, in space-time mode |
| `spatial_support_count` | N x T | Spatially supported temporal-link degree, in space-time mode |
| `temporal_cycle_residual_rms_rad` | N | Per-point cycle inconsistency before acceptance/rejection |
| `temporal_link_pairs` | K x 2 | Zero-based acquisition-index pairs; K is not the point count |
| `unresolved_reason` | N x T, uint8 | Explicit reason code for absent space-time estimates |

Unresolved codes: 0 resolved, 1 missing observation, 2 missing component
reference, 3 no temporal path to the original reference, 4 contradictory
temporal cycle, 5 no spatial increment support, 6 missing reference epoch.
Zero at the mathematical reference is a datum, not an extra independent sample.

Optional temporal consensus adds attempted/certificate/reason arrays and
per-point dual-margin, slack, divergence, numerical bound and rejection
fractions. `temporal_consensus_rejected_link_mask` is N x K, not N x T:
-1 means unattempted, 0 retained, 1 excluded. Exact field semantics and the
distinction between unavailable/excluded and inconsistent constraints are in
`TEMPORAL_CONSENSUS.md`. A valid optimization certificate does not imply
`fit_ok` or independently verified physical motion.

Mosaics also contain source tile index, duplicate count and graph-node alignment
arrays. Those graph arrays are indexed by tile-component node, not output point.
Local-model diagnostics use `source_*` names where they cannot be interpreted
as a common-datum estimate. See `TILING.md` for the complete mosaic contract.

`points.csv` provides the point summary. `points.geojson` is written only when
valid WGS84 coordinates exist. Time series remain in HDF5 to avoid giant
duplicated JSON features. `quality.json` includes source/configuration hashes,
algorithm versions, diagnostics, units, sign, assumptions, timings and states.

Fields with no supported estimate stay NaN in numerical files, blank in CSV,
and null in JSON. Invalid points are not silently replaced with zero motion.
HDF5/CSV retain exact integer IDs. GeoJSON feature IDs and reference IDs are
decimal strings, and metadata reference ID values are strings too, preserving
IDs beyond the binary64 exact-integer range. Do not coerce JSON null velocity
or missing time-series samples to zero in the map/UI.

Complete result I/O validates date order, shapes, coordinate domain, units,
phase/LOS convention, finite successful velocities, unique IDs and one explicit
reference per component. Reference arrays and metadata must agree. Reference
displacement and velocity must be zero or missing. A lightweight `Result` can
still hold a partial external comparison fixture, but exporting it as a complete
canonical product requires the complete contract.

## Execution states and integrity

`run_state.json` distinguishes RUNNING, COMPLETED, FAILED, CANCELLED and
INVALIDATED. Checkpoints/results are atomically written and hashed. Resume
requires exactly matching input, configuration, controls and engine identity.
Changed or missing completed artifacts invalidate the run. Resume does not
silently overwrite a completed or orphaned product. A new output directory is
the recovery route for an invalidated product.
Tiled runs use `tiled_run_state.json` and child run journals. All merged children
must share the parent's exact source build; changing code during a tiled job
causes rejection instead of a mixed-build mosaic.

The output contains separate computational and scientific statuses. Completed
processing and internal consistency do not establish physical accuracy,
stable reference ground, correct integer cycles, or StaMPS parity.
