# v0.2 real-stack tiled execution evidence

The prepared real-data crop completed the implemented four-tile processing,
overlap inspection, export/reopen and checksum resume paths. The overlap
checks retained **four separate datums**. This exercise does not establish
one globally linked deformation map, correct integer phase branches,
independent geodetic accuracy, or StaMPS numerical parity.

The machine-readable evidence is `v02_real_tiling_report.json`. The exact
runner is `v02_real_tiling_benchmark.py`. No input MAT files, candidate phase
arrays or pointwise derived products are included in this verification folder.

## Input and runtime

The source is the previously inspected stage-1 prepared StaMPS patch from
`mdelgadoblasco/InSAR_dataset_test`, revision
`cabed239a0e7f5fe4db8db45ce6d17466dc2b800`, described in
`docs/source_reference.md`. It has no independent deformation truth supplied
to this exercise. The upstream processor's phase sign was not independently
verified; the importer received explicit `secondary_minus_reference`.

The crop bounds were `[-16000, -6000, -13000, -3000]` metres. The importer's
existing deterministic spatial crop selected at most 4096 candidates. The
actual stack contains 4096 candidates and 76 acquisitions from 2023-03-04 to
2025-08-20, with 2023-03-04 as the reference epoch. Geometry came from
`parms.lambda`, the GAMMA loader's incidence interpretation of `la.la`, and
the explicit `ps.mean_range` scene-mean approximation.

The benchmark ran on Linux x86-64, Python 3.12.14, NumPy 2.3.5, SciPy 1.17.0
and h5py 3.16.0, using the compiled C++ kernel ABI 1. It is not a Windows
execution test. The runtime set `OPENBLAS_NUM_THREADS=1`,
`OMP_NUM_THREADS=1` and `MKL_NUM_THREADS=1`. These settings control nested
numerical threading; they do not change science thresholds.

| Identity | Value |
| --- | --- |
| Imported stack fingerprint | `e02ebcb94f7cc321a45c060b27fa31bb6a9f17b3b838222af68dcbec38602141` |
| Engine fingerprint, unchanged at start and end | `a505f3e33d26282b4c0c242489c5239d8ea4800440c354b113371f4921de9a5f` |
| Loaded native binary SHA-256 | `e1e04e1956fb7aa66d287fcaa5499be7eeaa133ec2d2fc1fac3801452d14793f` |

## Parameters chosen before numerical execution

The phase-independent metric footprint produces four occupied cores at
`tile_size_m=1500`. `halo_m=400` is the TileConfig default. The maximum tile
candidate count was set to the complete crop size, 4096. The four halos
contained 3834, 1402, 2115 and 1013 candidates; all original core candidates
were included.

All `PipelineConfig` algorithm parameters and all overlap consistency
thresholds remained at their defaults. The spatial unwrapping backend and
K-nearest-neighbour phase selection were used. APS and orbital ramp removal
were disabled. No threshold was tuned to turn a rejected overlap into an
accepted one. In particular, minimum shared support remained six PS points,
maximum displacement overlap residual 1 mm, velocity residual 0.5 mm/year
and DEM/raw-phase residual 0.25 rad.

## Observed results

| Measurement | Result |
| --- | ---: |
| Import, four tile runs, merge and export | 55.645 s |
| Unique selected points | 3977 |
| Successful local fits retained | 3977 |
| Non-fit output rows | 0 |
| Nonfinite displacement cells | 0 |
| Tile-component graph nodes | 6 |
| Accepted overlaps | 3 |
| Rejected overlaps | 4 |
| Output datum components | 4 |
| Output component sizes | 2609, 1364, 2, 2 |
| Duplicate tile observations removed | 4160 |
| Final HDF5 reopen comparison | Passed |
| Completed-job checksum resume | Passed, 0.261 s |

Three rejected overlaps contained sufficient shared selected points but
inconsistent estimates: their shared raw-phase residuals included a full
`2*pi` cycle, with maximum displacement residuals of approximately 26 to
28 mm. Their velocity residuals also exceeded the configured 0.5 mm/year
limit. These edges were not used to connect datums. Another potential link
had only four common successful points, below the six-point minimum.

The three accepted links connect three of the six graph nodes. Their largest
90th-percentile displacement residual was 0.0607004 mm, largest velocity
residual 0.00000550465 mm/year, and largest DEM/raw-phase residual
0.00000772546 rad. Fitted loop residuals were zero in this data realization.
The maximum common-height projection error was approximately
`1.324e-7` rad. These small accepted-edge residuals demonstrate internal
agreement only; the same acquisition errors can occur on both sides of an
overlap.

The selected raw unwrapped phase, after each component's actual final
reference, was compared modulo `2*pi` against the original wrapped phase.
All 3977 retained points contributed usable non-reference observations,
totalling 298275 cells. The maximum absolute wrapped residual was
`2.3841858e-7` rad, and no residual exceeded `1e-6` rad. A modulo check cannot
distinguish a physically correct branch from one displaced by an integer
number of cycles. The rejected overlaps show why this test alone cannot
justify a single-datum map.

The merged canonical formal uncertainty columns are NaN. The selected source
tile's conditional errors remain in `source_velocity_std_mm_year` and
`source_dem_error_std_m`; duplicate count does not reduce them. Selection
p-values and FDR statements retain per-tile scope.

## Reproduction

Supply the privately retained source patch and use a new private output
directory. On a POSIX development shell the exercised command was:

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
python verification/v02_real_tiling_benchmark.py \
  --patch /private/PATCH_1 \
  --phase-convention secondary_minus_reference \
  --output /private/v02_real_tiling_run \
  --report verification/v02_real_tiling_report.json
```

The runner writes a success or failure aggregate report and keeps all
pointwise derived outputs in the explicitly supplied private directory.
On a successful run it verifies HDF5 reopening and attempts completed-job
resume if the engine fingerprint is unchanged. Source hashes incorporate
provenance metadata, including importer paths, so an import at a different
absolute path need not have the identical input fingerprint even when the
underlying numerical data are identical.

Two earlier attempts were interrupted before a completed product: one to
respect the coordinated source freeze, and one because uncontrolled BLAS
threading caused severe overhead. The completed evidence above comes from
the fresh, fully executed run with all three thread limits set to one.

The product status remains `NOT_INDEPENDENTLY_VALIDATED`, with
`stamps_parity=NOT_ESTABLISHED` and `quality_status=REVIEW_REQUIRED`.
