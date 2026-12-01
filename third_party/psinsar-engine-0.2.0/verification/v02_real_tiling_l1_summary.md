# Final real-stack tiled L1 consensus evidence

The optional weighted-L1 temporal consensus completed the actual four-tile
pipeline and recovered substantially more usable time series than strict
temporal-cycle rejection on this crop. **It did not eliminate the cross-tile
integer disagreements.** The merger correctly retained four independent
datums and rejected the inconsistent links. This result remains unsuitable
as evidence of a single-datum, independently validated deformation map.

## Reproducible run

The complete aggregate is `v02_real_tiling_l1_consensus.json`. It used engine
fingerprint
`2dd6982f2dc38151becfdd4caf3af1d8bf45bda407075c96d923efa62a2f8491`,
unchanged from start through final checksum resume. The earlier exact spatial
and strict space-time reports retain their historical
`a505f3e33d26282b4c0c242489c5239d8ea4800440c354b113371f4921de9a5f`
identity. They were not overwritten or relabelled as results of the new build.

Input and tile geometry were unchanged: the same 4096-candidate, 76-epoch
prepared real stack, bounds `[-16000, -6000, -13000, -3000]` metres, 1500 m
cores, 400 m halos and four occupied tiles. Selection remained `knn`.
`unwrap_backend="space_time"` and `cycle_policy="l1_consensus"` enabled the
new optional policy. Its default maximum inconsistent-link count/weight
fraction remained 0.15 and minimum relative dual margin remained 0.02.
All previous overlap thresholds and minimum six-point support remained
unchanged. No thresholds were tuned to make a rejected link pass.

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
python verification/v02_real_tiling_benchmark.py \
  --patch /private/PATCH_1 \
  --phase-convention secondary_minus_reference \
  --output /private/v02_real_tiling_l1_run \
  --report verification/v02_real_tiling_l1_consensus.json \
  --unwrap-backend space_time \
  --cycle-policy l1_consensus
```

The source data and pointwise derived outputs remain outside the distributed
package. Geometry still includes the declared scene-mean slant-range
approximation, and the upstream absolute LOS sign is not independently
verified. The test ran on Linux, not Windows, with the runtime versions and
native binary hash recorded in the JSON report.

## Results and historical comparison

| Observation | Spatial, historical | Strict space-time, historical | Optional L1, final build |
| --- | ---: | ---: | ---: |
| Unique selected points | 3977 | 3977 | 3977 |
| Successful fits | 3977 | 493 | 3560 |
| Non-fit rows | 0 | 3484 | 417 |
| Nonfinite displacement cells | 0 | 264784 | 34642 |
| Accepted / rejected overlaps | 3 / 4 | 3 / 4 | 3 / 4 |
| Independent output datums | 4 | 4 | 4 |
| Import, computation, merge and export | 55.645 s | 259.051 s | 404.592 s |
| Completed-job checksum resume | Passed | Passed | Passed, 0.337 s |

The optional policy supplies successful numerical fits for 89.5% of the
selected points, compared with 12.4% under strict temporal rejection on the
historical build. The final component sizes are 2369, 1604, 2 and 2 selected
points, with 2269, 1287, 2 and 2 successful fits respectively. The remaining
unsupported rows and observations stay NaN. These percentages measure
numerical support/coverage, not independently established accuracy.

Three overlap candidates still exhibit a full `2*pi` raw-phase difference,
with approximately 28.37-28.42 mm displacement residuals and
14.55-14.59 mm/year velocity residuals. Those velocity disagreements are
larger than in the historical spatial run. They exceed the unchanged limits
and are rejected. The fourth rejected candidate still has only four common
successful points. There is no basis here to claim that the optional
consensus repairs these cross-tile ambiguities or improves physical accuracy.

The three accepted links have zero measured residual in this realization,
with minimum per-epoch supports of 825, 835 and 832 shared successful points.
Their graph loop residuals are zero. This consistency within one connected
subset does not validate the other datums or prove that common biases are
absent.

The rewrap check includes 264050 finite, non-reference observations from the
3560 successful rows. Its maximum residual is `2.3841858e-7` rad; none exceed
`1e-6` rad. This verifies congruence to the measured wrapped observations.
Integer-cycle errors can satisfy that same check, as the rejected overlaps
demonstrate.

## What the optimization certificate means

Among the retained chosen-source records, 3494 rows attempted optional
consensus. There are 3210 valid certificates for the supplied weighted-L1
optimization problem, but only 3077 of those attempted rows have a successful
final motion/DEM fit. The source reason-code counts are:

| Source outcome | Rows |
| --- | ---: |
| Consensus not attempted | 483 |
| Certified optimization with redundant reference support | 3078 |
| Optimization uniqueness not certified | 284 |
| Insufficient redundant reference support | 132 |

One of the 3078 rows with certified redundant support still lacks the required
final fit support. The 132 rows with insufficient redundancy can possess a
unique optimization solution while lacking the graph support needed to emit
a usable time series. Consumers must therefore check `fit_ok` and finite
observations, rather than treating a certificate flag as a replacement for
the full validity contract.

A certificate concerns the unique optimum of the stated graph objective.
A consistently aliased input graph can have such a unique optimum. No
certificate in this implementation claims physical uniqueness or geodetic
truth. Source tile diagnostics remain explicitly source-local after mosaic
referencing, and common-datum formal uncertainties remain NaN.

## Serialization and independent numerical checks

The numerical product reopened exactly for its core output arrays, and
completed-job resume validated all owned artifacts before reusing it. A
separate independent fidelity checker then joined the final output back to
the actual chosen child rows by original point IDs. All 15
`source_temporal_consensus_*` fields matched exactly in dtype, shape and
values, including NaN: 938572 scalar values were checked. The rejected-link
mask is `3977 x 222`, and its shared link axis is `222 x 2`. These links are
not the 76 acquisition dates.

That aggregate evidence is
`v02_real_tiling_l1_diagnostic_fidelity.json`; the reusable checker is
`v02_check_tiled_diagnostics.py`. The output contains per-source units and
reason-code mappings needed to interpret these fields.

Separately, `v02_temporal_consensus_bruteforce.json` records an independent
100-case small-graph oracle. Each case enumerates 14641 anchored integer
assignments without using the LP solver: 90 accepted solutions matched all
exact minimizers, nine ambiguous cases were rejected, one case was rejected
conservatively, and no false success or exception occurred. This tests the
numerical implementation of the optimization criterion, not the physical
assumptions on this real stack.

The final real product retains `scientific_status=NOT_INDEPENDENTLY_VALIDATED`,
`stamps_parity=NOT_ESTABLISHED` and `quality_status=REVIEW_REQUIRED`.
