# Scene-sized ICU unwrapping with verified tile gauges

`isce2_s1.icu_tiled.icu_unwrap_tiled` uses the embedded ISCE3 ICU kernel on
bounded overlapping tiles and joins their integer-cycle gauges only when
overlap evidence is consistent. It supports a scene larger than the native
per-call pixel budget. It does not silently switch algorithms, average phase
cycles, remove ambiguous offsets, or claim equivalence to a single global ICU
solve.

## API and output lifetime

```python
from isce2_s1.icu_tiled import icu_unwrap_tiled

result = icu_unwrap_tiled(
    wrapped_phase, coherence, scratch_output_directory,
    valid=valid_mask,
    tile_shape=(1024, 1024),
    overlap=64,
    minimum_overlap_samples=16,
    max_pixels=4_000_000,
    memory_limit_mb=1024,
    minimum_coherence=0.3,
    minimum_component_pixels=16,
    num_trees=7,
    max_branch_length=64,
    cancelled=cancellation_token,
)
try:
    # Copy or consume rows while these maps remain open.
    for row in range(0, result.phase.shape[0], 256):
        output_phase[row:row+256] = result.phase[row:row+256]
        output_components[row:row+256] = result.components[row:row+256]
        output_cuts[row:row+256] = result.branch_cuts[row:row+256]
    unwrap_metadata = result.diagnostics
finally:
    result.close()
```

The returned `TiledICUResult` follows the existing unwrap result shape:

| Field | Type and meaning |
| --- | --- |
| `phase` | Float64 NPY memmap, radians, NaN where excluded |
| `components` | UInt32 memmap of connected gauge groups, zero where excluded |
| `branch_cuts` | Boolean memmap, including native cuts and unresolved ownership seams |
| `component_count` | Gauge groups represented in the final output |
| `residue_count` | Unique fully supported residue cells in the input scene |
| `inconsistent_edges` | Zero on success; inconsistent results raise |
| `diagnostics` / `metadata` | Finite JSON-compatible counts, parameters and limitations |
| `paths` | Absolute map paths, separate from diagnostics |

Call `close()` before deleting the scratch directory, especially on Windows.
The context-manager form is also supported. Diagnostics contain no references
to scratch files and remain useful after cleanup. The caller owns the output
directory. It must be new or empty; pre-existing content is preserved by
rejecting the call.

Final phase uses float64 so large exact integer-cycle shifts do not introduce
additional float32 rounding at scene seams. Native tile phases remain float32.
This is a storage/numerical choice, not an increase in the information content
or accuracy of the measurements.

## Tiles, components and constraints

`tile_shape` is the maximum expanded shape, including a halo of `overlap`
pixels on each side. With the defaults, owned cores have stride 896 by 896.
Image-edge halos are clipped. Every output pixel has exactly one owning core.
An invalid pixel in that core is not filled from another tile's halo.

Each native ICU connected component becomes a graph node identified by its
tile and local component ID. For every pair of overlapping tiles, common valid
pixels are grouped by their component pair. If native phases are `u_A` and
`u_B`, the proposed integer relation is:

```text
k = round((u_A - u_B)/(2*pi))
g_B - g_A = k
aligned_phase = native_phase + 2*pi*g
```

For each prior/new tile pair, the comparison region is the newly added tile's
owned core intersected with the prior tile extent. Samples from the new tile's
temporary halo do not constrain a gauge because those pixels are not published
from that tile. Every supported sample in the comparison region must have a
fractional residual below `overlap_tolerance_rad`, default 0.001 radians. All
samples for a component pair must give the same integer `k`. At least
`minimum_overlap_samples` observations are required before that pair connects
the graph. A weighted union/find solves these exact integer relations and
checks redundant edges for nonzero graph cycles.

The code checks all geometrically overlapping tiles, including diagonal
overlaps and additional neighbors when a large halo reaches farther. It does
not assume that a whole tile has only one component or one phase offset.

After alignment, the chosen cores are assembled without averaging. Neighboring
ownership cores whose gauge groups could not be connected are separated by an
explicit excluded seam. All retained neighboring edges inside a gauge group
are then checked against the wrapped input difference. No inconsistent output
is published.

A gauge group can have spatially separated retained pieces when excluded
ownership cuts divide the output. Its relative integer gauge is still supported
by the tile-overlap graph. Different groups retain independent native anchor
gauges. They must not be treated as a common displacement reference by a
downstream time-series solver.

## Failure and resource contract

The following errors are explicit and do not trigger another algorithm:

| Code | Meaning |
| --- | --- |
| `ICU_TILE_FRACTIONAL` | A common pixel differs by a noninteger phase offset |
| `ICU_TILE_MIXED_GAUGE` | One component pair requires different integer offsets in its overlap |
| `ICU_TILE_CYCLE` | Graph constraints imply a nonzero integer-cycle loop |
| `ICU_TILE_SEAM` | The assembled output violates a retained wrapped neighbor edge |
| `UNWRAP_RESOURCE_LIMIT` | A tile, scene, component graph or working estimate exceeds the chosen limit |
| `UNWRAP_EMPTY` | No supported owned pixels remain |

Insufficient overlap support alone does not invent a connection. The gauges
remain separate and unresolved ownership boundaries are excluded. Empty tiles
are excluded; a completely empty scene is an error.

`max_pixels` limits each native tile. `max_total_pixels`, `max_tiles`,
`max_nodes` and `max_overlap_pairs` bound scene and graph work. The working
memory estimate includes native buffers, tile adapter arrays and graph storage.
Mapped input/output pages managed by the operating system are not a hard
process-RSS guarantee. The implementation estimates peak disk requirements
before tile work. Final outputs use 13 bytes per pixel, plus NPY headers;
temporary tile outputs use 9 bytes per expanded tile pixel and are removed on
success.

Tile results and final arrays are staged. The product directory is published
only after overlap, graph and final-edge verification, hashing and cancellation
checks. Failure or cancellation closes all maps, removes unpublished products
and records a failed/cancelled manifest. A published result retains its own
manifest and artifact hashes.

## Scientific scope

ICU's branch-cut choices can depend on raster boundaries. Splitting a scene
therefore changes the mathematical processing problem. Tile overlap checks
establish consistency on the retained support, not equivalence to a global
solution or correctness of the underlying deformation signal. A difficult
residue layout can produce incompatible tile choices and an explicit failure.
Larger tiles or overlap are caller-selected changes that require reassessment,
not an automatic success-seeking fallback.

`minimum_component_pixels` is applied by each native tile. It is not a global
component-size filter. Native masked extension, branch-cut exclusion and
bounded-search behavior remain those of the ICU adapter documented in
`src/isce2_s1/icu.py`. The tiled result reports both unique input residue cells
and separately named sums of tile algorithm residues/cuts, so overlap does not
silently double-count scene statistics.

No spatial reference, phase trend or deformation acceptance threshold is fitted
to force a desired answer. Scientific qualification requires independent real
data and reference products in addition to the algorithmic checks below.

## Validation performed

`tests/test_icu_tiled.py` checks independent integer-graph constraints and cycle
rejection, native multicycle ramps, different tile sizes, residue-dipole branch
cuts, disconnected masked regions, insufficient overlap, deliberately corrupted
fractional/mixed offsets, late cancellation, map closure and resource limits.
The native ICU tests are also retained.

The recorded engineering check in
`reports/ICU_TILED_BENCHMARK.json` processed an analytic **3072 by 3072** scene,
or **9,437,184 pixels**, using 16 native tiles. The largest native call had
1,048,576 pixels, below the 4,000,000 per-call budget. On the Linux development
host it completed in approximately 4.16 seconds, with approximately 269.4 MiB
peak process RSS. All analytic ramp pixels belonged to one supported gauge;
the maximum error up to that gauge was 1.03e-6 radians and the maximum retained
edge error was 1.85e-6 radians. The estimated peak scratch space was about
247 MB. The benchmark used three trees and branch length 16 on a residue-free
synthetic ramp.

These measurements demonstrate the large-raster execution path on that host.
They do not predict a mountainous/noisy real-scene runtime, prove real InSAR
accuracy, or record a Windows execution. The report explicitly sets
`scientific_acceptance=false` and `windows_execution=false`.
