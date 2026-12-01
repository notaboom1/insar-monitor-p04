# Embedded ICU phase unwrapping

`isce2_s1.icu.icu_unwrap` runs the ported ISCE3 ICU residue, branch-cut and
component-growing implementation inside the host process. It can process
nonzero phase residues and nonzero winding around masked holes. It requires
the native library built with `native/icu/icu.cmake`; no standalone unwrap
program, GDAL installation or runtime compiler is required.

```python
from isce2_s1.icu import icu_unwrap

result = icu_unwrap(
    wrapped_phase_radians,
    coherence,
    valid=valid_mask,
    minimum_coherence=0.3,
    minimum_component_pixels=16,
    num_trees=7,
    max_branch_length=64,
    pixel_spacing_ratio=1.0,
    seed=0,
    max_pixels=4_000_000,
    memory_limit_mb=1024,
    cancelled=cancel_token,
)
unwrapped = result.phase
components = result.components
branch_cuts = result.branch_cuts
```

## Measurement support and gauges

Phase is float32 radians. Component labels are uint32, with 0 meaning excluded.
Excluded phase is NaN; an observed phase of exactly zero remains valid. The
input mask, finite-value checks and the explicit coherence threshold determine
eligible support. The implementation never bridges through excluded pixels.

The returned cut mask identifies algorithmic branch cuts. Cut pixels are
excluded from phase/components. A minimum component size is applied after
removing cuts. Therefore the accepted mask can be smaller than the input mask.
This is recorded in the diagnostics rather than filled with invented samples.

Each output component has its own unknown integer-cycle datum. Its
highest-coherence pixel is anchored to that pixel's wrapped phase. Do not treat
different component numbers as a known common absolute phase. Time-series
processing still needs component matching, temporal closure checks and a
physically justified reference.

The wrapper checks every retained adjacent edge for an unresolved integer-cycle
defect. A remaining defect raises `ICU_UNRESOLVED_LOOPS`; it is not repaired by
silently switching to the old forest. This check is a consistency test, not
proof that the selected cycles are physically correct.

## Parameters and resources

`num_trees`, `max_branch_length`, spacing ratio and seed govern the genuine ICU
tree search. A charged twig left after the bounded search receives an explicit
cut to the nearest image boundary. The implementation processes one bounded
raster, with no automatic tile stitching or phase alignment across separate
rasters. Pixel count and a conservative allocation estimate are checked before
native work. This estimate is not a hard operating-system RSS limit.

Cancellation is polled while preparing input, calculating residues, building
search tables, growing trees and components, and validating output. C++ RAII
releases working memory on cancellation and failure. `CancelledError` preserves
the host's normal cancellation contract. Calls have separate state and may run
on separate worker threads. The ctypes call releases the Python GIL; cancellation
callbacks reacquire it only when polled.

`diagnostics` includes the actual native version, source commit, parameters,
eligible/output pixel counts, component count and cut count. The two residue
counts are intentionally different: `residue_count` uses fully eligible cells;
`algorithm_residue_count` also includes charges from the internal phase
extension around masks. They are not estimates of displacement error.

## Verification and origin

See `native/icu/UPSTREAM.md` for the exact Apache-2.0 source pin, licenses,
preserved files and reproducible modification script.

Developer checks:

```bash
python tools/build_native.py
python -m pytest -q tests/test_icu.py
python native/icu/verify_upstream.py
```

The source comparison compiles the pristine and ported kernels independently,
checks source hashes, and compares raw output on five explicitly synthetic
cases. The public API tests additionally cover residues, winding holes,
independent gauges, more than 255 components, native cancellation, concurrency,
resource limits and invalid ABI containment. Real Sentinel-1 comparison and
independent scientific validation are separate requirements. No synthetic test
result sets scientific acceptance to true.
