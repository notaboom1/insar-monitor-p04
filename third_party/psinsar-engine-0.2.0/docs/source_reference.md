# Sources, conventions, and validation boundaries

## Official StaMPS reference

The file-format reference inspected for this implementation is the official
[dbekaert/StaMPS repository](https://github.com/dbekaert/StaMPS) at commit
[`c159eb81b16c446e0e8fdef7dd435eb22e0240ed`](https://github.com/dbekaert/StaMPS/commit/c159eb81b16c446e0e8fdef7dd435eb22e0240ed),
committed 2019-09-12. The default branch was resolved using the GitHub connector
on 2026-11-30. This pin identifies the inspected source, not the unknown code
version that generated someone else's MAT files.

The [official manual](https://github.com/dbekaert/StaMPS/blob/c159eb81b16c446e0e8fdef7dd435eb22e0240ed/Manual/StaMPS_Manual.tex)
separates SAR preprocessing from PS processing. Its PS sequence loads candidates,
estimates phase noise, selects and weeds points, corrects phase, unwraps,
estimates correlated look-angle error, and filters other correlated noise.
Steps 1-5 ordinarily operate on patches before merging. Default 3-D unwrapping
uses SNAPHU, and the upstream Step 8 uses Triangle.

The [upstream license file](https://github.com/dbekaert/StaMPS/blob/c159eb81b16c446e0e8fdef7dd435eb22e0240ed/LICENSE)
identifies GNU GPL version 3. No upstream source code is bundled in this
independent engine. This source review must not be read as permission to copy
upstream code under a different license.

## Algorithm comparison

The upstream [gamma estimator](https://github.com/dbekaert/StaMPS/blob/c159eb81b16c446e0e8fdef7dd435eb22e0240ed/matlab/ps_est_gamma_quick.m)
estimates spatial phase with a CLAP filter, fits baseline-correlated residual
phase, and iterates weights. Its random-phase calibration uses 300,000 samples.
It does not prescribe a linear displacement model for selecting PS.

The upstream [selection stage](https://github.com/dbekaert/StaMPS/blob/c159eb81b16c446e0e8fdef7dd435eb22e0240ed/matlab/ps_select.m)
calibrates random-phase contamination using amplitude-dispersion bins and
re-estimates coherence after excluding the target's phase contribution.
Statistical selection in this independent engine is a different procedure.

The official [unwrapping entry point](https://github.com/dbekaert/StaMPS/blob/c159eb81b16c446e0e8fdef7dd435eb22e0240ed/matlab/ps_unwrap.m)
already has a Windows branch, but that branch invokes an older method without
the default statistical-cost processing. The graph solver provided here is also
a different algorithm. Matching array shapes and successful rewrapping do not
establish StaMPS equivalence or correct integer cycles.

Useful comparison products are `pmN.coh_ps`, `K_ps`, `C_ps`, `ph_patch`,
`selectN.ix/keep_ix`, `weedN.ix_weed`, `rcN.ph_rc`, `phuwN.ph_uw`,
`sclaN.ph_scla/K_ps_uw/C_ps_uw`, and `scnN.ph_scn_slave`. Their meanings are
defined by the corresponding source files:

- [Phase correction](https://github.com/dbekaert/StaMPS/blob/c159eb81b16c446e0e8fdef7dd435eb22e0240ed/matlab/ps_correct_phase.m)
- [Weeding](https://github.com/dbekaert/StaMPS/blob/c159eb81b16c446e0e8fdef7dd435eb22e0240ed/matlab/ps_weed.m)
- [SCLA estimation](https://github.com/dbekaert/StaMPS/blob/c159eb81b16c446e0e8fdef7dd435eb22e0240ed/matlab/ps_calc_scla.m)
- [SCN estimation](https://github.com/dbekaert/StaMPS/blob/c159eb81b16c446e0e8fdef7dd435eb22e0240ed/matlab/ps_scn_filt.m)

## Importing StaMPS MAT workspaces

`psinsar.stamps.read_stamps_patch` reads MATLAB v5 or v7.3 workspaces directly.
MATLAB is not needed. Required content includes point coordinates, complex
interferograms, dates and reference epoch, signed baselines, amplitude dispersion,
wavelength, range, and incidence geometry. It supports explicit stage selection,
spatial bounds, and a deterministic maximum-point crop.

For v7.3, HDF5 dimensions are reversed into MATLAB logical order and compound
`real/imag` arrays become complex phasors. Phase and pointwise baseline arrays
are cropped before reading. SciPy must decode v5 compressed matrices in full,
so `max_points` does not bound v5 input-decoding memory. The importer sorts dates,
inserts a missing reference phase column, preserves source point IDs, and joins
stage-1 amplitude dispersion by ID when later stages do not contain `daN`.

`phase_convention` is mandatory. The caller must identify whether the source is
`secondary_minus_reference` or `reference_minus_secondary`. The importer does
not infer this from filenames or processor names. The latter convention is
converted by changing the sign of both phase and topographic sensitivity.

The signed height relation follows [K2q.m](https://github.com/dbekaert/StaMPS/blob/c159eb81b16c446e0e8fdef7dd435eb22e0240ed/matlab/K2q.m):

`q = -K * wavelength * range * sin(incidence) / (4*pi)`

Thus sensitivity is `-4*pi*Bperp/(wavelength*range*sin(incidence))` in the
corresponding input baseline convention. Positive height error means actual
elevation above the DEM. A source's signed LOS displacement convention still
requires separate confirmation; do not infer it from a plausible velocity map.

`incN.inc` is used as incidence. A generic `laN.la` is not accepted as incidence
without evidence. The [GAMMA loader](https://github.com/dbekaert/StaMPS/blob/c159eb81b16c446e0e8fdef7dd435eb22e0240ed/matlab/ps_load_initial_gamma.m)
explicitly stores computed incidence in `la`, despite that name. The
[main dispatcher](https://github.com/dbekaert/StaMPS/blob/c159eb81b16c446e0e8fdef7dd435eb22e0240ed/matlab/stamps.m)
uses this loader for GAMMA and SNAP. Consequently `laN` is accepted only when
the input parameters identify GAMMA or SNAP. Other cases need `incN`, explicit
`incidence_rad`, or an existing `psN.mean_incidence`.

An existing `psN.mean_range` or `mean_incidence` is accepted as a scene-mean
approximation and identified in metadata. For stronger geometry fidelity,
pass pointwise ranges and incidence angles. Missing values never become a
fabricated range, angle, wavelength, or zero baseline. Interferogram magnitudes
are not treated as an SLC amplitude time series.

## Public real-data check

The public [mdelgadoblasco/InSAR_dataset_test dataset](https://huggingface.co/datasets/mdelgadoblasco/InSAR_dataset_test)
was read at revision `cabed239a0e7f5fe4db8db45ce6d17466dc2b800`.
Its `PATCH_1` MAT workspaces contain 81,428 candidates and 76 dates from
2023-03-04 to 2025-08-20. A local 4,096-point import succeeded using its real
phasors, baselines, geometry, and amplitude-dispersion metadata. The source
parameters identify the GAMMA-format loader. Input files were HDF5 MAT v7.3.

These inputs support an integration check. The exact StaMPS generation commit,
independent displacement truth, and absolute phase orientation were not
published with the inspected fixture. Its dataset card does not specify a data
redistribution license, so no raw or cropped observations are bundled here.

The separate Rome ZIP in that repository is a different 12-date stack and must
not be combined with the 76-date MAT workspaces. Another potential benchmark is
the [Beijing 2018 dataset](https://zenodo.org/records/19304715), which provides a
CC-BY-4.0 license and a 7.6 GB input ZIP; that input ZIP was not downloaded.

## Other Python port inspected

[BitterSnow/StaMPS-PyRefactor](https://github.com/BitterSnow/StaMPS-PyRefactor)
was inspected at `a551275c84e4aa14d7e4bc059d8ef7bf2db83dec` (2026-06-26).
Its [README](https://github.com/BitterSnow/StaMPS-PyRefactor/blob/a551275c84e4aa14d7e4bc059d8ef7bf2db83dec/README.md)
reports real PS processing, but also notes limited automated tests, incomplete
TRAIN support, an external SNAPHU requirement, and incomplete numerical
equivalence. Its standalone grid/edge regression and complex Goldstein filter
check passed in this session. Those checks do not execute SNAPHU or establish
full-chain numerical accuracy. No code from that port is included here.

## What a parity or release claim requires

Before numerical comparison, align point IDs, dates, excluded epochs, temporal
and spatial references, phase sign, units, geometry, correction settings, and
integer-cycle offsets. Compare intermediate products as well as final velocities.
Report failure rates and rejected/disconnected points. A synthetic scenario
validates only the errors and deformation represented by that scenario.
Executing real inputs without independent truth is an integration check.

Native Windows compilation, an actual run of the packaged worker on Windows,
and real-stack comparison against a pinned StaMPS run remain separate release
gates. Building configuration files is not evidence that those gates passed.
