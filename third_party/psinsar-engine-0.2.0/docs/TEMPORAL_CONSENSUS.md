# Optional temporal integer consensus

The ordinary space-time backend requires all accepted temporal cycles to agree.
Real data can contain a few spatially mis-unwrapped interval fields, causing a
point's entire history to be withheld. The explicit `l1_consensus` policy solves
a bounded robust integer-consistency problem and publishes its evidence.

```python
from dataclasses import replace
from psinsar import PipelineConfig

base = PipelineConfig()
config = replace(
    base,
    unwrap_backend="space_time",
    space_time=replace(base.space_time, cycle_policy="l1_consensus"),
)
```

Defaults remain `cycle_policy="reject"`, maximum inconsistent count fraction
0.15, maximum inconsistent weight fraction 0.15, and minimum relative dual
margin 0.02. The latter three conditions are gates, not automatically tuned
thresholds. Repair is attempted only after the original strict graph detects a
conflict. Original conflict counts and RMS remain in the output. Any repaired
history retains `REVIEW_REQUIRED`.

## Observations and optimization

For one point, let `b[t]` be its measured wrapped phase relative to its fixed
spatial reference, and let `delta[e]` be an already spatially resolved phase
change on temporal edge `e=(a,b)`. The supplied integer edge observation is

```text
z[e] = round((delta[e] - (b[b] - b[a])) / (2*pi))
```

The solver checks congruence before rounding. The desired date labels `k[t]`
satisfy `k[reference]=0`. With an oriented incidence matrix `B`, it minimizes

```text
minimize  sum_e w[e] * abs((B @ k)[e] - z[e])
subject to k[reference] = 0
```

This fits integer constraints in a temporal graph. It does not fit velocity,
acceleration, a polynomial deformation history, or an interpolated time series.
The graph's supplied reliability weights remain explicit assumptions.

The equality-form linear program is `B*k - u + v = z`, with `u,v >= 0` and
objective `w*(u+v)`. The oriented incidence matrix with signed identity columns
has the network integrality property. The implementation nevertheless verifies
near-integral date potentials, primal feasibility, the objective after rounding,
finite numerical values, and phase precision limits. SciPy's bundled HiGHS dual
simplex performs the solve. No SNAPHU executable or separate optimizer install
is invoked.

Both the count and weight fraction of nonzero integer residuals must satisfy
the configured maximum. Passing only one fraction is insufficient.

## Uniqueness certificate

For residual `r = B*k-z`, the implementation constructs a separate dual vector:

- On nonzero residual edges, `y[e] = w[e] * sign(r[e])`.
- On zero residual edges, solve for `|y[e]| <= w[e] * (1-margin)`.
- Require stationarity `B.T @ y = 0`, with an explicit floating-point check.

A second LP maximizes the common relative margin. The zero-residual graph must
connect the candidate dates to the original reference. For any nonzero
anchored perturbation, strict slack on that graph makes the objective increase.
The numerical implementation checks a sufficient absolute gap:

```text
minimum accepted-edge dual slack
  > L1 norm of stationarity residual
    + accumulation-roundoff allowance
    + absolute numerical guard
```

Stationarity accumulation uses `math.fsum`. A positive relative margin alone is
not accepted if the stronger absolute numerical condition fails. Primal-dual
objective consistency is also checked. Ties and inconclusive certificates are
withheld rather than assigned arbitrary preferred branches.

**The certificate proves uniqueness of the supplied weighted-L1 problem. It
does not prove physical ground motion or the correctness of the supplied
integer observations.** A coherent integer alias can satisfy every constraint
and have a unique optimization solution. Independent physical validation and a
matched StaMPS comparison remain separate tasks.

## Support after optimization

After certification, inconsistent edges and graph bridges are removed. Only
dates with two edge-disjoint paths to the original reference receive output.
Missing observations stay missing. An interval disconnected from the original
reference never receives a replacement datum.

The reconstructed phase is the measured phase plus the selected integer
multiple of `2*pi`, relative to the original reference. Measurement noise is
preserved. No unsupported observation is manufactured to make the fitted
velocity or coverage look better.

A certificate may be mathematically valid while the remaining redundant graph
supports too few dates. Therefore certificate validity, phase support and
`fit_ok` are distinct properties.

## Persistent evidence

The ordinary pipeline checkpoints and exports the following point arrays:

- `temporal_consensus_attempted`
- `temporal_consensus_certificate_valid`: -1 not attempted, 0 failed, 1 certified
- `temporal_consensus_reason`: integer code with metadata mapping
- `temporal_consensus_solver_status`
- `temporal_consensus_dual_margin`
- `temporal_consensus_minimum_absolute_slack`
- `temporal_consensus_divergence_l1`
- `temporal_consensus_divergence_roundoff_bound`
- `temporal_consensus_strict_gap_bound`
- Inconsistent-link count, count fraction and weight fraction used by the gates
- Excluded-link count/fraction among all configured temporal links

`temporal_consensus_rejected_link_mask` has shape **points x temporal links**,
not points x acquisition dates. Values are -1 not attempted, 0 retained, 1
excluded. It includes unavailable or unsupported links as well as inconsistent
ones. Its overall exclusion fraction must not be confused with the narrower
inconsistent-edge fraction used by the acceptance gate.

Unattempted floating diagnostics are NaN. Metadata retains reason counts and
bounded diagnostic examples, not unbounded repeated per-point JSON. In a tiled
mosaic these diagnostics have `source_` prefixes and describe the selected
source tile; `source_temporal_link_pairs` defines the common link axis.

## Verification and runtime

The independent brute-force verifier enumerates all anchored integer
assignments in a prescribed finite box for small seeded graphs and compares
all optimum labels with the solver's accepted result. The fixture selection,
code and aggregate report are included in `verification/`. Analytic temporal
integration cases test known nonlinear motion, noise, middle reference dates,
missing anchors, gaps, excess contamination and real checkpoint/HDF5 roundtrip.

`psinsar-worker.exe check-runtime` executes an actual conflicting-graph LP and
checks its known unique solution. This catches a missing compiled HiGHS backend
in a frozen build. Real-stack results, support losses and overlap disagreements
are reported independently in `verification/VALIDATION_REPORT.md`.

LP calls have a finite solver time limit. Cancellation is checked before and
after each solver call, so cancellation during a native solve is cooperative
at its next return. The parent's grace/termination policy remains responsible
for a process that cannot return in time.
