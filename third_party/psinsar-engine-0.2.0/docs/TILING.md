# Spatial tiles and overlap datums

`psinsar.tiling.run_tiled` processes a prepared `Stack` in bounded spatial
subsets and merges their selected PS points. The implementation runs the real
selection, unwrapping and motion/DEM fit in every tile. It does not invoke
MATLAB, SNAPHU, a shell executable or a second Python environment.

Tiling removes the requirement to run the entire numerical pipeline in one
candidate-sized working set. It does **not** establish equivalence to a
monolithic run, independent physical accuracy, or StaMPS numerical parity.
Selection neighbourhoods, phase graphs and optional atmospheric models can
change at tile boundaries. These effects need assessment on the intended
real acquisition stacks.

## Library API

```python
from psinsar.io import read_stack
from psinsar.pipeline import PipelineConfig
from psinsar.tiling import TileConfig, run_tiled

stack = read_stack("prepared_stack.h5")
pipeline = PipelineConfig(reference_point_id=123456)
tiles = TileConfig(
    tile_size_m=2000,
    halo_m=400,
    max_tile_points=20000,
    min_shared_points=6,
    max_merge_memory_mb=2048,
    disconnected_policy="separate",
)

result = run_tiled(
    stack, pipeline, tiles,
    output_dir="mosaic_run",
    progress=lambda stage, fraction: print(stage, fraction),
    cancel=lambda: False,
    resume=False,
)
```

The complete signature is:

```python
run_tiled(stack, config=None, tile_config=None, *, output_dir=None,
          progress=None, cancel=None, resume=False,
          stable_control_mask=None) -> Result
```

`stable_control_mask`, if supplied, is a Boolean vector in the parent stack's
point order. Each tile receives its corresponding subset. Orbital ramp
estimation still requires explicit stable controls and sufficient control
support in every processed tile. Atmospheric and orbital models remain
local to their tiles; shared-point consistency checks can reject incompatible
local estimates.

An input backed by memory-mapped arrays is supported. The prepared input
itself is owned by the caller. The returned merged `Result` is in memory;
this API is not an unlimited, fully disk-streaming mosaic solver. Host
applications should execute it in a background worker and retain the output
directory when cancellation/resume is needed.

With `output_dir=None`, the same child pipeline writes temporary intermediate
files, merges them and removes those files before returning. The result has
no artifact paths and explicitly reports that intermediate files were not
retained. `resume=True` requires a persistent output directory.

## Spatial partition and resource controls

Core boxes form a deterministic half-open metric grid rooted at the minimum
input x/y coordinate. Every candidate belongs to exactly one core. Empty grid
cells are omitted. A halo extends each box in both coordinate directions and
supplies real neighbouring candidates to that tile. A point may consequently
be processed in several halos, but its original signed 64-bit point ID is
preserved throughout.

If a halo contains too many candidates, the core is split along its longest
populated coordinate span at a deterministic median coordinate. Splitting
continues until the halo fits both `max_tile_points` and the pipeline's
estimated memory budget. It never randomly thins or silently drops input
points. If a single dense neighbourhood already exceeds the budget, reducing
the core cannot solve the problem; processing raises an `InputError` asking
for a smaller halo or larger explicit budget. Nonempty tiles that cannot
support `min_selected_points` also fail explicitly.

The principal controls are:

| Parameter | Default | Meaning |
| --- | ---: | --- |
| `tile_size_m` | 2000 | Initial square core width in input metric coordinates |
| `halo_m` | 400 | Context added to every side of the core |
| `max_tile_points` | 20000 | Maximum candidates in any processed core plus halo |
| `max_tiles` | 4096 | Maximum occupied or adaptively split tiles |
| `max_split_depth` | 32 | Maximum recursive splits of one core |
| `max_merge_memory_mb` | 2048 | Guard for result arrays, descriptors, graph and overlap working memory |
| `max_alignment_nodes` | 32768 | Maximum separate tile-component nodes |
| `max_overlap_edges` | 131072 | Maximum overlap candidates, including rejected candidates |

These are engineering limits, not accepted scientific operating ranges. The
working-set estimates are conservative allocation guards, not an operating
system RSS quota. The parent input, Python/runtime overhead and numerical
library workspaces also consume memory. Tile planning requires arrays that
scale with the candidate count; merging requires point descriptors that
scale with the total selected observations across all tiles, and a final
output that scales with unique selected points and acquisition count.

Choose a halo large enough for the intended spatial selection and unwrapping
neighbourhoods and for adequate shared selected PS support. A 400 m halo does
not contain an entire 1000 m selection radius. Increasing it can improve
context, but increases duplicate work and memory. The implementation does
not claim that any fixed halo reproduces an untiled nonlinear estimator.

## What an overlap can identify

The datum graph has a separate node for **each spatial component inside each
tile**. One tile containing two disconnected phase networks cannot connect
those networks through a shared tile number.

Two nodes become candidates for linking only if they contain common selected
point IDs. Common IDs must have matching metric coordinates and actual
topographic phase sensitivities. Geographic proximity, intersecting bounding
boxes and a shared acquisition list are insufficient to create a link.

For every candidate pair the merger:

1. Uses only shared points whose local motion fit succeeded in both sources.
2. Requires `min_shared_points` support for every acquisition channel and the
   velocity channel. Missing overlap observations are not replaced by zero.
3. Calculates robust median A-minus-B offsets for each LOS displacement
   epoch, velocity, fitted DEM phase term and raw unwrapped phase epoch.
4. Checks the 90th percentile absolute residual after removing each offset.
   A constant median by itself is insufficient evidence of agreement.
5. Rejects an inconsistent or sparsely supported edge, recording its reason.

For a channel with observations `x`, an edge measures
`delta_ab = median(x_a - x_b)`. The sparse graph solves
`offset_a - offset_b = delta_ab`, weighted by minimum common support.
One computational node gauge per connected graph component is fixed during
this solve. Every accepted edge is then checked against the fitted offsets.
An incompatible loop raises an error instead of silently averaging away the
contradiction. A tree has no independent loop-closure information; its local
overlap residual checks still apply.

Default residual limits are explicit and configurable:

| Check | Displacement | Velocity | DEM/raw phase |
| --- | ---: | ---: | ---: |
| Shared-point residual, 90th percentile | 1.0 mm | 0.5 mm/year | 0.25 rad |
| Maximum fitted graph-edge closure residual | 0.5 mm | 0.25 mm/year | 0.1 rad |

These thresholds do not prove accuracy at those numerical levels. An
incorrect phase branch or spatially smooth bias can be common to both
overlapping estimates. No overlap from the same input is independent
physical validation.

The fitted DEM phase is aligned as a time series, using `dem_phase_rad` when
available and `topo_phase_per_m * dem_error_m` otherwise. After final spatial
referencing, it is projected through each point's actual topographic
sensitivity to recover a scalar height error. If the residual exceeds
`PipelineConfig.max_geometry_model_error_rad`, the merger rejects that common
scalar-height interpretation. It does not manufacture incidence or baseline
geometry, or treat all differing reference heights as a constant number of
metres when the sensitivities differ.

## Final datums and duplicate observations

Each original ID has one retained record. The deterministic preference is:
successful local fit, higher temporal coherence, higher selection coherence,
lower local residual RMS, then earlier source tile. Duplicate estimates are
not averaged. The output records `source_tile_index`,
`source_component_labels`, `source_reference_point_ids` and `duplicate_count`.

After duplicate selection, the merger chooses a real retained point with a
complete successful time series as the final computational reference of each
output component. The caller's `PipelineConfig.reference_point_id` is used
in the graph component containing that point. It must exist in the input,
be selected in at least one tile and have a complete valid merged time
series. Otherwise the run fails; it never silently substitutes another point
for an explicit request. Child tiles choose their own temporary internal
references and do not attempt to impose a nonexistent global reference.

With `disconnected_policy="separate"`, unlinked components keep independent
references. A requested reference applies only to its connected component.
With `disconnected_policy="error"`, any disconnected datum graph fails. Two
components sharing fewer than the required number of selected points remain
separate even if one duplicate point is retained from only one source.
Every reported component reference is present among that component's final
point records.

Reference IDs stay `int64` in numerical arrays. Metadata serializes them as
decimal strings so JavaScript hosts do not round IDs above `2**53`.
`reference_ground_stability_verified` remains false. A computational zero is
not a demonstration of physically stable ground.

## Uncertainty and local diagnostics

The common-datum uncertainty has not been propagated through overlap medians,
correlated tile estimates and a new spatial reference. Therefore:

- `velocity_std_mm_year` and `dem_error_std_m` are NaN in the merged product.
- `source_velocity_std_mm_year` and `source_dem_error_std_m` retain the chosen
  tile's conditional formal errors without any duplicate-count reduction.
- Local APS/ramp fields, their support counts, fit weights, selection DEM
  estimates and selection p-values use `source_*` dataset names.
- Temporal support/reason arrays and every `temporal_consensus_*` point
  diagnostic also remain `source_*` fields. The consensus rejected-link mask
  is points by configured temporal links, `N x K`, rather than points by
  acquisition dates. Its second axis is preserved in the shared
  `source_temporal_link_pairs`, a `K x 2` array of acquisition indexes.
  Different link ordering or incompatible masks are rejected during merge.
  Per-tile units and reason-code mappings accompany those source diagnostics
  in `tiling.source_local_diagnostic_metadata`. An optimization certificate
  remains a statement about that tile's graph objective after mosaic
  referencing; it never becomes a physical accuracy certificate.
- Retained coherence, residual and fit diagnostics describe the chosen source
  tile. Metadata states that they were not recomputed after mosaic referencing.
- Selection p-values and false-discovery control have **per-tile scope**.
  Repeated tests in overlapping tiles do not establish global mosaic FDR.

The HDF5 output also carries node offsets for displacement, velocity, DEM
phase and raw phase, node identities, graph component labels and a graph-to-
output-component mapping. Metadata includes accepted edge support, residuals,
rejected-edge reasons, closure maxima, the complete tile plan and source
result fingerprints. These make the alignment inspectable without implying
that its scientific limitations have disappeared.

## Durable jobs and cancellation

The output directory contains:

```text
mosaic_run/
    tiled_run_state.json
    tiles/
        tile_00000/
            run_state.json
            checkpoint_selection.npz
            checkpoint_unwrap.npz
            result.h5
            points.csv
            quality.json
        tile_00001/
            ...
    result.h5
    points.csv
    points.geojson       # when input WGS84 coordinates are available
    quality.json
```

The parent obtains an OS lock independent of each child pipeline lock.
Its identity includes the complete input fingerprint, engine source/runtime
fingerprint, pipeline configuration, tile configuration, stable-control hash
and deterministic plan hash. Each finished child has recorded result and
state SHA-256 hashes. Resuming checks those files and the child's own complete
artifact inventory. A changed input, changed configuration, different build,
corrupted intermediate or modified final artifact is not silently reused.

Cancellation raises the shared `ProcessingCancelled` exception and records
`CANCELLED`. Child checkpoints remain available. Resume reuses finished tiles
and the existing child's genuine selection/unwrapping checkpoints where
applicable. The overlap graph/merge is recalculated after an interrupted
merge; it is not separately checkpointed. No cancellation flag is serialized
as a permanent instruction to cancel future resume attempts.

Final files are written atomically one file at a time using the shared export
implementation. The parent state reaches `COMPLETED` only after every final
artifact exists and its checksum is recorded. Consumers must use this state
gate; a directory may contain partial final exports while a job is running,
failed or cancelled. This is not a multi-file filesystem transaction.

## Independent checks in this package

`tests/test_tiling.py` covers analytically known independently shifted tile
time series, a correct three-edge loop and a deliberately contradictory loop,
multiple spatial components inside one tile, sparse/missing overlap support,
coordinate/geometry mismatches, robust medians, exact large IDs, deterministic
resource splitting, explicit reference errors and corrupted resume artifacts.
It also executes the full numerical pipeline on a small known-truth stack in
four actual tiles, checks recovered motion and DEM error, cancels after a
finished tile, resumes it without recomputation and verifies the final
serialized result. These are engineering and synthetic checks. They are not
an independent real-stack StaMPS acceptance benchmark.

For separate integration tests, the merge operation is public:

```python
from psinsar.tiling import merge_tile_results

mosaic = merge_tile_results(
    ["tile_a/result.h5", "tile_b/result.h5"],
    tile_config=TileConfig(min_shared_points=6),
    reference_point_id=123456,
    max_geometry_model_error_rad=0.05,
)
```

The input sequence can contain in-memory `Result` objects or HDF5 paths. HDF5
time-series rows are read only when needed for a particular overlap or chosen
output source. For durable end-to-end processing, prefer `run_tiled`, which
also establishes input provenance, checksum validation and global input row
indices.
