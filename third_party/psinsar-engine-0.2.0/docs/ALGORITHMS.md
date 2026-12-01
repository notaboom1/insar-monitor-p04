# Numerical method and observable limitations

This is an independent processor, not a literal StaMPS port. The reference
pin, primary papers/manual and source links are in `source_reference.md`.

## Observation model

For point p and acquisition t, the prepared phase is approximately

```
phi[p,t] = 4*pi/lambda * LOS[p,t] + g[p,t]*height_error[p]
           + atmospheric_phase[p,t] + orbital_phase[p,t] + noise[p,t]
```

The measured value is wrapped modulo 2*pi. Displacement, height and phase are
relative to the chosen temporal/spatial datums. A single LOS observation does
not identify a three-dimensional or vertical displacement vector.

## Amplitude and phase selection

1. Preselect using population amplitude standard deviation / mean, observation
   count, finite geometry and configured dispersion threshold.
2. Select either the bounded metric kNN circular estimator or the independent
   adaptive spectral filter. kNN excludes direct self-contribution; repeated
   adaptive updates can still create indirect statistical dependence.
3. In `clap` mode, use four phase-independent folds. Estimate every held-out
   fold's background, including iterative DEM/offset adaptation, using only
   training folds. Weighted cloud-in-cell gridding and normalized window
   overlap-add preserve phase through holes and boundaries. This independent
   CLAP-family implementation differs from pinned StaMPS normalization,
   interpolation, spectral boundaries and cross-fitting. See `FILTERING.md`.
4. Search residual phase over a finite grid of DEM errors; optimize the
   magnitude of the mean complex residual and estimate its constant angle.
5. Update relative DEM estimates and coherence weights until coherence, heights
   and phase offsets converge or the explicit iteration limit. Reject selected
   fits at an active DEM search boundary; record support/identifiability failures.
6. Compare optimized coherence with a random independent phase null processed
   through the same height grid. Quantized geometry profiles use a conservative
   phase-error correction. Excess profile count falls back to an analytic bound.
7. Apply the configured BH or BY rule and coherence threshold. Optional spatial
   weeding removes closely spaced lower-quality duplicates.

Selection does not fit a linear velocity model. Spatially coherent nonlinear
deformation can therefore survive selection. Nevertheless, spatial filtering
can fail at genuine discontinuities or with poor neighbours. Its null assumes
independent uniform random phases; adaptive real SAR noise can violate that
assumption. A configured FDR is not a demonstrated field false-positive rate.

## Optional C++ kernel

`native/pskernels.cpp` implements the same phase-grid search in bounded loops
without allocating the full point x epoch x hypothesis temporary. It exposes
C ABI version 1 and is loaded with ctypes. `PSINSAR_NATIVE=auto` is default;
`off` forces NumPy; `require` fails when the compiled kernel is unavailable.
`PSINSAR_NATIVE_LIBRARY` can specify an explicit library path for testing.

The kernel needs no external executable, OpenMP installation or Python
extension build at runtime. Windows CMake selects the static MSVC runtime.
Numerical parity tests compare heights, phase offsets, coherence and missing
data with the NumPy implementation. They do not certify SAR science.
The loader records the SHA-256 of the actual loaded binary and refuses reuse
after an on-disk replacement in the same process. Restart the worker after
changing a native library or engine sources.

## Graph unwrapping

`PipelineConfig.unwrap_backend` chooses `spatial` (the default) or `space_time`.
It never silently changes to another algorithm after support rejection.

The spatial network combines Delaunay and k-nearest neighbours, truncating
edges longer than the configured physical distance. Each connected component
has its own fixed reference. No artificial edge bridges a gap to make a map
look connected.

At each acquisition, quality-guided spanning-tree integration initializes the
phase branches. A robust sparse least-squares iteration reconciles edge
differences, and integer projection preserves every measured phase modulo
2*pi relative to its component anchor. Missing-data islands disconnected from
that anchor remain NaN for that acquisition.

This method assumes resolvable spatial neighbour increments, normally below
pi after provisional DEM correction. It is not StaMPS 3D statistical-cost
unwrapping and does not invoke SNAPHU. Rapid/deep motion gradients, sparse PS
coverage and discontinuities may produce undetectable cycle aliases. Rewrapping
and zero cycle residuals alone cannot prove physical correctness.

Diagnostics include per-acquisition resolution/support, near-pi edges, branch
inconsistency, solver convergence and independent component references. Edge
branch RMS measures disagreement of chosen integer branches with principal
edge differences; it is not a phase-noise standard deviation.

### Space-time increment network

Absolute spatial phase gradients can exceed pi while the changes in those
gradients between nearby acquisitions remain resolvable. The `space_time`
backend exploits that condition:

1. Form temporal links between nearby acquisition indexes, bounded by the
   explicit maximum time gap. Defaults are three forward neighbours and 48 days.
2. Spatially unwrap each reference-relative phase-change field. Remove unsafe
   arcs, near-pi differences and graph bridges according to configured support
   requirements. Every link remains attached to the original component anchor.
3. Integrate recovered increments through each point's redundant temporal
   graph anchored to the original reference date. Project to the exact observed
   phase modulo 2*pi. Conflicting temporal cycles are rejected by the strict mode.
4. Preserve missing observations, unsupported gaps and original reference
   failures as NaN with per-sample reason codes. No temporal interpolation or
   per-point linear-velocity prior is used.

This is more capable than one-dimensional `numpy.unwrap` along a time series:
an individual point's phase change may exceed 2*pi when its spatial increment
field remains resolvable. It remains conditional on that spatial observability
assumption. A spatially and temporally consistent integer alias is undetectable
from graph closure alone. This backend is not SNAPHU or a numerical StaMPS port.

The strict mode can withhold most of a real stack when any surviving temporal
cycle is inconsistent. Its actual coverage, conflict counts and speed are
reported in the versioned real-data verification files; successful synthetic
recovery does not establish sufficient real-scene coverage. The compatibility
default therefore remains `spatial`.

The explicit `space_time.cycle_policy="l1_consensus"` option attempts robust
integer-constraint reconciliation after a strict conflict. It requires both
count/weight rejection gates, a separate strict dual uniqueness certificate
with floating-point stationarity bounds, and redundant paths to the original
anchor. Original conflict diagnostics and `REVIEW_REQUIRED` remain. The
certificate establishes a unique conditional graph optimum, not physical
integer-cycle truth. See `TEMPORAL_CONSENSUS.md` for the objective and proof.

## Height and motion estimation

After unwrapping provisionally height-corrected phases, the pipeline restores
that removed term with the same spatial datum. A robust joint regression fits
an offset, linear velocity and residual DEM error. Annual sin/cos columns are
optional. The master column is excluded because its deterministic zero is not
an independent observation.

The output time series is measured unwrapped phase with the fitted height
term removed, converted to millimetres. It retains non-linear residual motion
and measurement error; it is not merely the fitted straight line. Velocity is
the conditional linear component of the chosen model. The implementation
checks rank and normalized condition number to avoid reporting a solution
when baseline-dependent height and time-dependent motion cannot be separated.

For varying per-point sensitivities `g[p,t] = s[p]*B[t]`, the fitted height is
`h[p] - s[ref]/s[p] * h[ref]`, not an absolute terrain height error. For slightly
nonproportional profiles the pipeline bounds the reference-height residual
using the configured height interval and rejects geometry outside the allowed
phase budget. That is a conditional approximation bound, not a measured
reference-height uncertainty. General nonproportional geometry needs a joint
reference-height model and is explicitly rejected when unsupported.

Formal coefficient standard deviations use residuals and the weighted design
matrix. They omit correlated atmosphere, uncertain reference motion, orbit/DEM
systematics and integer-cycle errors. They must not be presented as total
geodetic accuracy.
The final regression coefficients, residuals and covariance use the same
IRLS weights, including when the iteration limit is reached. Per-observation
fit weights exclude the deterministic master and missing observations;
effective observation count and downweighted-outlier fraction are saved.

## Optional nuisance corrections

APS estimation uses temporal high-pass and spatial low-pass filtering of
post-fit residuals, separately within each spatial component. It is disabled
by default. A spatially smooth transient deformation can be confused with
atmosphere and removed, so the application must expose that model choice and
retain both removed phases and provenance.
Support requires enough temporal neighbours and spatial neighbours within
the configured finite sigma radius, including support for the component's
reference correction. Unsupported APS values are NaN and have a false
`aps_supported` mask. The pipeline preserves the original phase there and
does not silently report a supported zero atmospheric correction.

Orbital planes require an explicit stable-control mask with enough noncollinear
controls in every component/acquisition. The engine does not infer stability
from its own velocity map. Broad deformation and orbit error are not separable
from phase alone.

## Tiled processing

`run_tiled` computes bounded core/halo subsets sequentially. Shared selected,
successfully fitted IDs constrain robust relative offsets in displacement,
velocity, DEM phase and raw unwrapped phase. Accepted overlap edges form a
separate graph whose closure is checked. Geographically adjacent tiles without
adequate shared numerical support do not receive a common datum.

Duplicate estimates are correlated: choose a documented highest-quality source
instead of averaging them to claim more precision. Source formal uncertainties
remain available as `source_*`; common-datum standard deviations are NaN because
alignment uncertainty has not been propagated. Tile FDR is explicitly local.
See `TILING.md` for exact algorithm, resource and restart contracts.

## Scope of supported claims

- Analytic fixtures test implementation against known constructed truth.
- A real-stack run tests input handling, numerical execution and internal
  consistency for the observed stack and configuration.
- A pinned, matched StaMPS comparison tests numerical agreement in that scope.
- Independent geodetic controls test physical observables in their own datum,
  spatial support and time interval.
- Windows execution tests platform packaging.

Each is a different piece of evidence. None is silently promoted to another.
