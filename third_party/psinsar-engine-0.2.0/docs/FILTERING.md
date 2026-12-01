# Spatial phase filtering and PS selection

The selection stage offers two background estimators. `knn` retains the existing weighted circular-neighbor method. `clap` uses an adaptive spectral filter combined with a physical low-pass response, with four independent point folds for the final point predictions. Both fit wrapped DEM error without assuming a linear displacement history.

## Enable the spectral backend

```python
from dataclasses import replace
from psinsar import PipelineConfig, run

base = PipelineConfig()
config = replace(
    base,
    selection=replace(base.selection, filter_backend="clap"),
    unwrap_backend="space_time",
)
result = run(prepared_stack, config)
```

The filter parameters accepted through `SelectionConfig` are:

| Parameter | Default | Meaning |
| --- | --- | --- |
| `filter_backend` | `knn` | `knn` or `clap`; explicit choice preserves existing configurations |
| `filter_grid_size_m` | 50 | Metric spacing of the temporary interpolation grid |
| `filter_low_pass_wavelength_m` | 800 | Spatial wavelength at the low-pass cutoff |
| `spatial_radius_m` | 1000 | Radius used to require nearby training observations |
| `min_support_neighbors` | 2 | Minimum valid training neighbors per epoch |
| `neighbors` | 12 | Maximum neighbors considered by the support gate |

The spectral implementation uses a 32-cell analysis window, quarter-window strides, and half-window zero padding. The adaptive exponent is 0.5 and its contribution is weighted by 0.1. These are fixed for the selection backend. The low-level filtering function exposes them for controlled numerical experiments. The low-pass wavelength must span at least two grid cells.

## Filtering and normalization

Training phasors and their reliability weights are deposited into four surrounding grid cells using cloud-in-cell coefficients. The coefficients sum to one, including for coincident observations. Each grid cell retains both the complex weighted sum and the observation mass. Missing samples contribute neither phase nor mass.

Each overlapping frame is analyzed in the frequency domain. A smoothed spectral-amplitude estimate identifies locally dominant spatial frequencies. A fifth-order separable low-pass response retains the long-wavelength signal. A relative numerical floor prevents a pure tone's roundoff-only spectral background from producing unbounded gain.

Positive sine analysis and synthesis windows provide overlap coverage at edges. The filtered observation mass normalizes the reconstructed complex field. Only its real, positive part is used as a divisor, so normalization does not rotate phase. Nonpositive or negligible mass response is unsupported. A second convolution with the absolute impulse response supplies a bounded support measure for unit phasors. This support measure is separate from the final temporal selection coherence.

Zero padding supplies no fabricated observations. Missing epochs and isolated targets remain unsupported. The nearby-neighbor radius is an observation-support condition; it does not claim to truncate the Fourier filter's impulse response at an exact distance. A grid is limited to two million cells, after which the caller must process bounded spatial tiles or choose a coarser grid explicitly.

## Excluding the point under test

Subtracting a point from an already-adapted spectral output would leave its influence in the adaptive response. The `clap` selection backend instead partitions candidates into four phase-independent spatially interleaved folds.

For each held-out fold, all spectral responses, iterative training DEM fits, phase offsets, and reliability weights are computed using only the other folds. The resulting background is then evaluated at the held-out coordinates. Changing a held-out point's entire phase series leaves its own predicted background unchanged. This invariant is covered by a regression test.

Training points may participate in their training predictions. Those predictions are used to construct the background and never as the held-out selection statistic. Training-fold height datums are aligned using common reliable training points. The alignment rank and offsets are reported. Final height estimates remain relative to a spatial background, as a common height term cannot be separated from that background during selection.

## Coherence, null calibration, and boundary behavior

The reference acquisition does not enter phase-coherence statistics. Candidate residuals are evaluated against the same explicit wrapped DEM grid used for random-phase calibration. Reused Monte Carlo profiles receive a conservative coherence adjustment for sensitivity quantization. Profiles beyond the configured simulation budget use an analytical upper bound. The final report identifies the actual route and Monte Carlo resolution.

The four-fold spectral background is independent of the tested point's phase values under the independent uniform-phase null. Correlated real SAR noise and phase-dependent missingness still require empirical calibration. The older `knn` method excludes the target directly from each neighbor mean, but iterative feedback can indirectly reintroduce its influence; its diagnostic flag therefore identifies the background as not independently fitted.

A high-coherence fit at the configured DEM search boundary is excluded from selection. An endpoint maximum does not establish an interior optimum. Zero baseline diversity returns zero height correction with an explicit unidentifiable-height flag; it does not manufacture a DEM estimate. Iteration convergence checks coherence, height changes, and circular offset changes together.

## Relationship to StaMPS

This is original code implementing the mathematical filter family described in Hooper, Segall and Zebker (2007), [doi:10.1029/2006JB004763](https://doi.org/10.1029/2006JB004763). The implementation was reviewed against the pinned StaMPS source at commit `c159eb81b16c446e0e8fdef7dd435eb22e0240ed`, including [clap_filt.m](https://github.com/dbekaert/StaMPS/blob/c159eb81b16c446e0e8fdef7dd435eb22e0240ed/matlab/clap_filt.m), `clap_filt_patch.m`, and the phase-estimation/selection callers. No StaMPS source code is included in this module.

Differences include cloud-in-cell interpolation, normalized analysis/synthesis windows, periodic spectral smoothing, the numerical spectral floor, explicit support masks, and independent point folds. Consequently, the code does not claim identical StaMPS intermediate arrays. The separate reference-comparison harness can measure agreement for a supplied pinned reference execution.

Focused integration evidence is reproduced with `verification/v02_filter_temporal_run.py`. Its aggregate JSON records the actual settings, source hashes, loaded native-library hash, selection and fit counts, phase support, cycle flags, runtime, and wrapped-phase preservation. Real-data wrapped preservation is an internal consistency check; no deformation truth is inferred from it.
