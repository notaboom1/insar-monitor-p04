# Frozen comparison before optional temporal consensus

This comparison preserves the two real-stack experiments at engine fingerprint
`a505f3e33d26282b4c0c242489c5239d8ea4800440c354b113371f4921de9a5f`.
It describes the strict temporal integration implementation at that exact
build, before any subsequent optional L1 consensus changes. The complete
reports remain `v02_real_tiling_spatial.json` and
`v02_real_tiling_space_time.json`.

The only pipeline configuration difference was `unwrap_backend`:
`spatial` versus `space_time`. Both used the same 4096-candidate, 76-date
real prepared stack, K-nearest-neighbour selection, four 1500 m cores with
400 m halos, minimum six common successful points, and unchanged overlap
and numerical thresholds. Both used single-thread BLAS/OpenMP settings.

| Observation | Spatial backend | Strict space-time backend |
| --- | ---: | ---: |
| Import, tile processing, merge and export | 55.645 s | 259.051 s |
| Unique selected points | 3977 | 3977 |
| Retained successful fits | 3977 | 493 |
| Non-fit rows | 0 | 3484 |
| Nonfinite displacement cells | 0 | 264784 |
| Accepted overlap edges | 3 | 3 |
| Rejected overlap edges | 4 | 4 |
| Separate output datums | 4 | 4 |
| Output component sizes, including non-fit rows | 2609, 1364, 2, 2 | 2574, 1399, 2, 2 |
| Usable observations in the rewrap check | 298275 | 36975 |
| Maximum absolute rewrap residual | 2.38419e-7 rad | 2.38419e-7 rad |
| Rewrap residuals above 1e-6 rad | 0 | 0 |
| Export/reopen verification | Passed | Passed |
| Completed-job checksum resume | Passed, 0.261 s | Passed, 0.285 s |

**Strict temporal integration did not demonstrate repair of the cross-tile
integer disagreements on this crop.** It retained successful fits for
approximately 12.4% of selected points and took approximately 4.66 times the
spatial-run wall time in these particular executions. These figures describe
this fixture and environment, not a general performance guarantee.

In the spatial result, three overlap candidates had full `2*pi` raw-phase
discrepancies and approximately 26-28 mm displacement residuals. In the
strict space-time result, those same three node pairs had zero common
successful fits. Their rejection reasons consequently changed from
`inconsistent_shared_points` to `insufficient_shared_points`. The fourth
rejected edge still had only four shared points, below the required six.
Thus the disappearance of a reported 2*pi overlap residual is a consequence
of withholding unsupported estimates, not evidence that the branches were
corrected.

Inspection of the private source-tile quality records confirms that strict
temporal integration encountered contradictory paths and withheld entire
affected time series. The four tiles reported 3481, 1154, 1819 and 758
temporal-cycle-conflict points out of 3744, 1365, 2048 and 980 selected tile
points respectively. These counts include duplicate points across halos.
The final strict space-time components contained 263, 226, 2 and 2 successful
fits respectively, matching the total 493.

The strict backend's `max_dem_projection_error_rad` aggregate is null because
its full output includes non-fit rows with undefined DEM estimates. Those
rows remain marked `fit_ok=False` and do not gain invented motion or height
values. The smaller rewrap-check sample contains only successful finite
observations; a low residual over that sample cannot characterize withheld
points.

Both experiments exercised actual numerical code, artifact serialization and
resume checks successfully. Neither establishes independent physical truth,
StaMPS equivalence, a common datum over all output points, or an advantage of
one backend in physical accuracy. The spatial solution has broader numerical
coverage but demonstrated cross-tile cycle disagreements. The strict temporal
solution is more conservative and leaves most time series unresolved on this
fixture. Both remain `NOT_INDEPENDENTLY_VALIDATED` and `REVIEW_REQUIRED`.

For reproduction, use `v02_real_tiling_benchmark.py` with the same source
patch, explicit phase convention and environment limits from
`v02_real_tiling_summary.md`. Add `--unwrap-backend space_time` for the strict
temporal comparison and use a new private output directory. Exact historical
reproduction additionally requires the recorded engine build; later optional
consensus results must be recorded separately with their new engine identity.
