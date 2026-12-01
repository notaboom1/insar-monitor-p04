# Pristine ISCE2 comparisons and optional compatibility primitives

The additional reference harness executes original ISCE2 algorithms from commit
`b7702cfbd571681a133ebc5c3b23a10c78d52706`. It verifies source bytes against Git
objects or the pinned offline snapshot, compiles a separate reference library, extracts unchanged Python
function bodies, and compares actual numerical outputs. The processor is not
used to generate its own expected values.

The offline v0.3 result is `reports/ISCE2_SUBSET_REFERENCE_COMPARISON_V030.json`;
the earlier `ISCE2_SUBSET_REFERENCE_COMPARISON.json` is retained unchanged. The
new run has 66 cases: 60 passed bounded checks, six measured differences, and
29 cases based on actual metadata. It distinguishes
matching operations, deliberately different algorithms, synthetic signals and
real Sentinel-1 metadata. Its engineering status is not `acceptance.json`, a
Windows execution receipt, a real-SLC interferometric validation, or proof that
all ISCE2 functionality has been ported.

## Optional original-algorithm choices

`isce2_s1.isce2_compat` supplies two explicitly named compatibility primitives.
They require no external process, compiler, download, or new native ABI at
runtime. Existing default numerical behavior remains a separate choice.

```python
from isce2_s1.isce2_compat import (
    resample_complex_isce2,
    phase_only_coherence,
)

samples, sample_valid = resample_complex_isce2(
    source_slc, secondary_rows, secondary_columns,
    valid=source_valid,
    doppler=doppler_radians_per_line,
    memory_limit_mb=256,
    cancelled=cancel_token,
)

phase_coherence, coherence_valid = phase_only_coherence(
    interferogram,
    valid=interferogram_valid,
    window=5,
    edge=0,
    memory_limit_mb=256,
    cancelled=cancel_token,
)
```

### Sinc profile: `isce2_gpu_cpp_8tap_8192_cosine`

This reproduces the original C++ `GPUresampslc` interpolation primitive using
eight taps and an 8192-phase cosine-window lookup table. It preserves the
original float32 coefficient storage, convolution order, Doppler removal and
restoration, and lack of fractional coefficient normalization. Consequently,
a constant complex input can have a small fractional-sample amplitude gain.
Renormalizing this gain would change the reference algorithm.

The name identifies the upstream source family. The portable primitive executes
on the CPU and does not require or claim CUDA execution. It is also distinct
from the CPU Fortran `resamp_slc` implementation, whose coefficient preparation
includes normalization.

Queries use zero-based pixel centres. The original chip bounds are retained:
`4 <= floor(row) < height - 4`, and the same rule for columns. All 64 consumed
samples must be finite and allowed by the source mask. The ninth chip row and
column are not consumed by the eight-tap convolution. Unsupported queries
return complex NaN and a false mask. This support contract is an explicit
extension of the old zero-filled output behavior.

The caller removes and restores the quadratic TOPS carrier separately. Doppler
is radians per azimuth line at the query location. Inputs are gathered in bounded
chunks and converted to complex64 at that point, preserving source memmaps
without whole-image copies. Output arrays, the lookup table and working chunks
are checked against the supplied memory budget. This portable path can be
slower than the package's native Lanczos implementation.

Direct comparison of 997 fractional random-signal queries with variable Doppler
gave maximum complex error `4.30e-7` and maximum phase error `4.78e-7 rad` in
this Linux environment. NumPy/libm/C++ floating-point differences remain visible;
the implementation is not advertised as bitwise identical on every toolchain.
The persisted report contains the reproducible fixed-seed compatibility cases.

### Coherence profile: `isce2_runion_phase_only`

This implements `TopsProc/runIon.cal_coherence`: each nonzero supported complex
sample is normalized to unit amplitude, then the magnitude of the summed
phasors is divided by their sample count. This estimator is different from
cross-power coherence using two SLC amplitudes and from ICU phase sigma.

All five original edge modes are available:

| Edge mode | Required support |
|---|---|
| `0` | A complete square window |
| `1` | At least `window * (half_window + 1)` samples |
| `2` | At least `(half_window + 1)**2` samples |
| `3` | Exclude the image's outer half-window |
| `4` | Retain supported centres with available samples |

The optional `min_samples` adds an explicitly stricter count requirement. Caller
masks and nonfinite values extend the upstream zero-invalid input convention.
Returned values are float32; invalid output is NaN, and only rounding outside
the physical `[0,1]` range is clipped. Measured zero coherence remains valid.
The upstream `window=1, edge=3` behavior, which removes all output, is retained.

Convolution uses row chunks with halos, bounded memory and an operation guard.
Cancellation is checked between chunks. Tests compare every edge mode with the
unchanged original Python function and check that different chunk boundaries
produce identical output.

### Selecting these algorithms in a pair or stack

```python
from isce2_s1.pipeline import PairConfig, process_pair

config = PairConfig(
    resampling_kernel="isce2_table",
    coherence_estimator="isce2_phase_only",
    half_width=4,
    coherence_window=(5, 5),
    memory_limit_mb=512,
)
manifest = process_pair(reference_safe, secondary_safe, dem, output_dir,
                        config=config, cancelled=cancel_token)
```

The same `PairConfig` is accepted by the stack and scene entry points. The
selected sinc algorithm applies to secondary TOPS sampling and to every
resampling used in the numerical ESD sensitivity calculation. Absolute burst
row coordinates remain in use when input is read in strips. Configured memory
and cancellation reach the bounded compatibility primitive.

The selected output coherence is computed from the already flattened and,
when requested, atmosphere-corrected full-resolution interferogram. The pair
pipeline uses the original complete-window edge mode, then averages valid
coherence values over the requested looks. It requires square odd windows
from 3 to 127 pixels for this estimator. Product metadata records the actual
estimator, window, aggregation and resampling selection.

ESD's separate fit-quality weights remain amplitude-weighted 3x3 cross-power
coherence. This choice is recorded in the ESD manifest; selecting phase-only
output coherence does not change the ESD weight definition. Mosaicking,
geometry, phase filtering and RAW focusing do not become original ISCE2
algorithms through these two settings.

`tests/test_compatibility_workflow.py` checks known Doppler/carrier sampling,
input-strip and output-tile invariance, a direct independent phasor-window
calculation on variable-amplitude signals, correction of a known fractional
timing error through ESD, resource/cancellation propagation and correct
manifest fields. These are explicitly synthetic workflow tests, additional to
the pristine kernel comparisons, and preserve false scientific acceptance.

## Executed reference scope

| Algorithm | Actual reference | Comparison boundary |
|---|---|---|
| Hermite orbit | Original `orbit.c` and `orbitHermite.c`, separately compiled | Nonuniform vectors, stencil boundaries, large POSIX times and actual S1A POEORB data; both native and Python candidate paths |
| TOPS carrier/ramp | Unmodified `computeAzimuthCarrier` and `computeRamp` | Odd/even burst lengths, fractional coordinates, positive/negative offsets, deramp tiles, and actual IW1/IW2/IW3 parameters |
| IFG and flatten sign | Unmodified topsStack `generateIgram.multiply` | Actual multiplication/phase code; only GDAL and image metadata providers replaced by array adapters; equal Sentinel-1 wavelengths |
| Original sinc primitive | Original `Interpolator.cpp` and `ResampMethods.cpp`, separately compiled | Table preparation and convolution; the new adapter supplies the data chip and Doppler, following the original convention |
| Phase-only coherence | Unmodified `runIon.cal_coherence` | Unit-amplitude common domain, variable-amplitude difference diagnosis, and all five modes of the new explicit compatibility estimator |

The original full Fortran resampler, GDAL IO, CUDA execution, real-SLC ESD,
`topo`/`geo2rdr` end-to-end geometry, Goldstein filter, ICU phase-sigma estimator,
complete mosaicking, RAW-to-IPF focusing and geodetic displacement accuracy are
not qualified by these comparisons. The existing separate ICU comparison still
applies only to its pinned ISCE3 kernels and scenarios.

### Differences are recorded rather than hidden

The original default Lanczos and weighted-coherence implementations remain
different numerical choices. Before selecting the compatibility primitives,
the diagnostic fixed-seed comparison measured:

| Default implementation compared with original | Measured difference |
|---|---|
| Slow-phase fractional Lanczos versus original C++ sinc | Phase RMSE `0.00145 rad` |
| Fractional speckle Lanczos versus original C++ sinc | Phase RMSE `0.0567 rad`, maximum `0.3505 rad` |
| Integer-coordinate sampling | Exact equality for the tested arrays |
| Weighted cross-power versus phase-only coherence, variable amplitude | RMSE `0.511` on the specified synthetic case |

These values describe those inputs and source implementations. They are not
general accuracy bounds. The report preserves these six diagnostic comparisons
without pass thresholds and adds separate original-algorithm compatibility
checks. A new compatibility choice therefore does not erase evidence about
the other available algorithm.

Matching-operation checks found exact real-EOF native position/velocity output
at the 257 tested queries, carrier differences no larger than `7.28e-12 rad`,
and flattened IFG phase difference no larger than `1.78e-5 rad` against the old
complex64 implementation. The script contains the engineering tolerances used
for these checks; they are not automatically adopted as project science limits.

## Genuine small Sentinel-1 metadata

The included metadata dataset is taken from
[isce-framework/s1-reader](https://github.com/isce-framework/s1-reader/tree/5a78c32608b493df32ae9c336d85af88b092aab5/tests/data),
commit `5a78c32608b493df32ae9c336d85af88b092aab5`:

- A 2,344,330-byte SAFE metadata ZIP for S1A on 2020-05-11.
- Its 4,409,894-byte precise orbit EOF.

The [upstream test-data description](https://github.com/isce-framework/s1-reader/blob/5a78c32608b493df32ae9c336d85af88b092aab5/tests/README.md)
explicitly says the measurement TIFFs were replaced by empty files. The harness
checks that fact. It reads actual orbital states and actual annotation
parameters, including first/middle/last bursts from all three IW swaths, without
inventing SLC measurements. Its 29 real-metadata cases are labelled
`real_metadata_only`. These are useful additional physical-input checks, but
cannot establish interferometric image quality or a complete real-scene result.

The source handoff includes these exact files under
`third_party/s1_reader_metadata`, together with the original repository Apache
license, data description, hash provenance and Copernicus attribution. The
[European Commission's legal notice](https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice)
permits lawful reproduction, distribution and modification with attribution and
its stated conditions. Contains modified Copernicus Sentinel data 2020.

The optional developer downloader restores a missing copy after checking the
exact byte count, SHA-256 and Git blob identity. It neither runs within normal
processing nor fetches a full scene:

```text
python tools/fetch_upstream_metadata.py ../s1-reader-reference
```

The package already has separate real ESA-derived RAW packet comparisons. The
workspace investigation did not find a complete real Sentinel-1 SLC pair with
matching independently processed phase products and DEM/orbit provenance.
No large scene download was attempted.

## Reproduce the reference comparison

The source handoff contains the small audited Apache reference snapshot under
`third_party/isce2_reference`. Provide a developer C/C++ compiler and CMake.
The default run needs no network access, full ISCE2 installation or Git checkout:

```text
python tools/build_native.py
python tools/verify_upstream_subset.py --build-dir build/upstream-subset-reference --output reports/local-upstream-reference.json
python -m pytest tests/test_isce2_compat.py tests/test_upstream_subset.py tests/test_compatibility_workflow.py -q
```

The snapshot records original paths, Git blob IDs, SHA-256 hashes and byte
counts. The harness also pins its complete manifest hash, rejecting changes to
either the source files or their expected identities. Tests verify this even
with Git calls disabled. Missing compiler tools produce an explicit test skip,
not a positive comparison result.

A full pristine checkout remains supported through `--upstream PATH` or
`ISCE2_UPSTREAM_DIR` for tests; its actual Git objects are checked. The separate
checkout-tamper regression uses `ISCE2_GIT_UPSTREAM_DIR` and is optional when
only the offline snapshot is present. `--synthetic-only` explicitly omits the
real-metadata cases; `--s1-reader-data PATH` selects a separate pinned data copy.

The report records all original source hashes, extracted function hashes,
compiler/build commands, reference binary hash, candidate numerical-file
hashes, actual output-array hashes and errors. Source changes during comparison
invalidate the run. Whole-package fingerprints before and after are retained so
concurrent changes outside the compared files remain visible.

The reference build directory is developer material and must not be included
in the runtime bundle. Some old ISCE2 headers and the Fortran resampler carry
legacy restrictive notices. They are not included in the reference snapshot.
The new `tools/reference_orbit_api.h` supplies only the minimal private C
interface needed by unchanged `orbit.c`; no original geometry header or
framework binary ABI is needed. The shim also allows the unused legacy text
reader to compile with MSVC without POSIX `getline`. The compared orbit stencil
and numerical arithmetic remain the unmodified original source.

The compatibility module and included reference sources follow the separately
identified C/C++ and Python files without contrary per-file headers, retaining
the original ISCE2 license and attribution. The source and metadata snapshots
are developer material, separate from the small installed processor wheel.

## Native Windows execution route

The observed execution surface is Linux. The GitHub CLI has no authenticated
account, and the connector reports `pull=true, push=false` for
`notaboom1/insar-monitor-p04`. No native Windows execution was performed during
these comparisons. A Linux cross-build, a PE inspection, or Wine would not
change that result.

The supplied `.github/workflows/windows.yml` is a concrete Windows execution
route after a writable checkout publishes the revision. It has a
`workflow_dispatch` trigger, targets `windows-2022`, and runs CPython 3.12/3.13,
builds, installed-package tests, execution receipts and the frozen smoke host.
On an independently available Windows machine, the same developer entry point
is `tools/build_windows.ps1 -FreezeSmokeHost`. Preserve the actual outputs and
feed the corresponding receipt into the separate qualification evaluator.

## Primary source map

- [Orbit source](https://github.com/isce-framework/isce2/tree/b7702cfbd571681a133ebc5c3b23a10c78d52706/components/isceobj/Util/Library/orbit)
- [TOPS carrier/ramp](https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/components/isceobj/Sensor/TOPS/TOPSSwathSLCProduct.py)
- [topsStack interferogram multiplication](https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/contrib/stack/topsStack/generateIgram.py)
- [Original C++ interpolation primitives](https://github.com/isce-framework/isce2/tree/b7702cfbd571681a133ebc5c3b23a10c78d52706/components/zerodop/GPUresampslc)
- [Original phase-only coherence](https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/components/isceobj/TopsProc/runIon.py)
