# Antenna illumination and radiometric normalization

The RAW focuser can consume measured antenna patterns, spacecraft attitude,
beam steering, internal calibration and an explicitly identified radiometric
reference. Antenna evaluation and the calibrated native backprojector run in
bounded pulse/point tiles. Outputs retain masks, operator denominators,
physical-input hashes and the radiometric scale status.

**Absolute scale is required by default.** When AUX_PP1 names
`ExtendedTapered` or `ExtendedFlat`, provide the actual reference-filter profile
or independent observations of targets with known RCS. The package does not
infer an unspecified taper from that annotation. Without an appropriate
reference it raises `RADIOMETRY_REFERENCE_REQUIRED`. An explicitly requested
`require_absolute_scale=False` permits a relative model estimate and labels it
accordingly.

## Implemented physical inputs

| Input | Implementation and use |
|---|---|
| Original AUX_CAL XML or unpacked SAFE | Selects one swath/polarization, reads EAP complex values, AAP and azimuth element patterns, their angular increments and Kabs |
| Original AUX_INS | Provides the explicit nominal roll law and nominal swath steering rate when those models are selected |
| Measured attitude | Antenna/body-to-ECEF NPZ, original CPOD AUX_PROQUA, or actual RAW ancillary words; see [ATTITUDE.md](ATTITUDE.md) |
| Physical mount/EOP | Required for celestial attitude; frame names, units, applicability and source are explicit |
| Steering history | Exact beam-address lookup, measured time series, or actual acquisition intervals with TOPS zero-steering epochs plus AUX_INS rate |
| AUX_PP1 | Selects the reference product and actual amplitude processing gain in HH, HV, VV, VH order; retains its reference-filter annotation |
| Per-pulse replicas | Actual replicas used during range compression determine range response and optional exact noise covariance |
| Absolute reference | Compatible unextended DAD reference, supplied actual reference-filter profile, or independent known-RCS observations |

Runtime downloads and guessed beam-address scales are absent. The 10-bit RAW
azimuth beam address indexes an instrument excitation setting; it is not
automatically interpreted as an angle. The caller supplies the actual mapping
or acquisition timing needed by the chosen steering model. Auxiliary file
validity must cover the acquisition. Dated auxiliary records bundled under
tests are reference fixtures, not runtime defaults.

## Pattern conventions

The original AUX_CAL elevation IQ convention differs from a usual voltage
sample. Its magnitude represents two-way power gain, with its complex angle
carrying phase. The evaluator first interpolates the original complex IQ
values, then forms

\[
 E_{el}=\sqrt{|P_{IQ}|}\,e^{i\arg P_{IQ}}.
\]

AAP and element-pattern values are two-way dB. Their voltage factors are
`10**(dB/20)`. The code preserves the measured absolute EAP scale; it does not
normalize the LUT to unity. These storage and conversion conventions follow
the [IPF Auxiliary Product Specification, tables 5-4 to 5-7](https://sentiwiki.copernicus.eu/__attachments/1673968/S1-RS-MDA-52-7443%20-%20Sentinel-1%20IPF%20Auxiliary%20Product%20Specification%202024%20-%203.14.3.pdf)
and [DAD 2.5 sections 9.5 and 9.15](https://sentiwiki.copernicus.eu/__attachments/1673968/DI-MPC-IPFDPM%20-%20Sentinel-1%20Level%201%20Detailed%20Algorithm%20Definition%202022%20-%202.5.pdf).

Electronic steering translates the array factor in direction-cosine space.
For observed azimuth alpha and steering angle alpha_s,

\[
 \alpha' = \arcsin(\sin\alpha-\sin\alpha_s),\qquad
 E_{az}(\alpha,\alpha_s)
 = AAP(\alpha')\frac{AAEP(\alpha)}{AAEP(\alpha')}.
\]

The element pattern remains tied to the physical antenna. Nonzero steering
therefore requires its measured LUT. The evaluator rejects directions outside
any required support, behind the antenna, at unusable pattern nulls, outside
the supplied time coverage, or with unknown attitude/steering. It never
extrapolates a clear aperture mask.

The implemented model is separable in elevation and azimuth. AUX_CAL supplies
elevation phase but no measured azimuth phase or complete two-dimensional
coupling. The model evaluates attitude at transmit time and freezes it over
the pulse's flight interval. These assumptions are recorded in metadata.

### Point response and distributed-scene reference

For the point-target observation model used by backprojection,

\[
 h_j(x)=E_{el,j}(x) E_{az,j}(x)
       \left(\frac{R_{ref}}{R_j(x)}\right)^2.
\]

Its range power law is R^-4. This point-response factor differs from the
distributed-scene reference power used by the DAD range-spreading correction,
which has R^-3 dependence. `AntennaSample.reference_input_power` explicitly
contains `abs(EAP_IQ)*(Rref/R)**3` when a reference range is supplied. The two
quantities have separate names and uses.

## Native estimator and accepted-observation diagnostics

`AntennaIllumination.evaluate(pulse_slice, points_xyz)` returns:

```python
AntennaSample(
    response=complex64_array,           # shape (pulses, points)
    valid=boolean_array,
    reference_input_power=power_or_None,
)
```

The focuser intersects this support with range interpolation and other
physical masks. For a propagation-phase-corrected observation y_j, nonnegative
pulse weight w_j and known complex response h_j, the calibrated estimator is

\[
 N=\sum_j w_j h_j^* y_j,\quad
 D=\sum_j w_j |h_j|^2,\quad a=N/D.
\]

Only actually accepted range observations enter the native sums. Missing
range support therefore changes the denominator, PSF area and coherent gain
together. A Python precomputed count of illuminated pulses cannot replace
these diagnostics. The original uncalibrated ABI remains available separately.

The optional white-input-noise diagnostic includes the actual replica and
fractional-sinc coefficient covariance. For a replica p with energy E,

\[
 C[d]=\frac{\sum_k p_k^*p_{k+d}}{E^2},\qquad
 \operatorname{Var}\!\left(\sum_i b_i y_i\right)
 =\sum_{i,j}b_i b_j^* C[i-j].
\]

The positive-lag cross term uses the later coefficient times the conjugate of
the earlier one. An independent dense raw-filter-coefficient test guards this
complex sign. Instrument-gain correction is included by the focuser when
referring this energy to captured samples. `N/sqrt(q)` is an operator noise
normalization diagnostic. Absolute diffuse backscatter also needs the
physical calibration and spatial response below.

## Local spatial-response normalization

`range_response_metrics` integrates the complete linear range response using
FFT Parseval, with zero padding sufficient to avoid circular overlap. It
returns the amplitude-normalized backprojection response area J_j in metres
and the selected reference-operator response area Jref_j. Direct independent
linear correlations test both quantities.

The local beta plane uses along-track and slant-range coordinates. The model
derives spatial Doppler frequencies from actual sensor/ground geometry, uses
their neighboring bin widths, and includes the local range-axis projection.
Let Delta f_j be the positive along-track frequency-bin width, p_j the range
projection factor, and s_j the relative physical point-response power gain.
The actual accepted-observation area accumulator is

\[
 A_{num}=\sum_j
 \frac{w_j^2 |h_j|^4 J_j s_j}{\Delta f_j p_j},\qquad
 A_{eff}=A_{num}/D^2.
\]

The radiometric model supplies `psf_area_weight` to the native kernel. Native
accumulation over accepted observations gives A_num. The first waveform is a
bookkeeping reference: changing it rescales k_0 and s_j consistently and
leaves physical output unchanged.

For a compatible AUX/DAD reference,

\[
 k_0=\frac{K_{abs}}
 {g_{proc}^2 Jref_0 R_{ref} B},\qquad
 s_j=Jref_0/Jref_j,
\]

where B integrates measured AAP power over one reference PRF interval in
direction-cosine coordinates. The AAP LUT must cover that interval. The
processing gain g_proc is an **amplitude** gain and is squared here.
Independent target calibration instead measures k_j directly, sets
k_0=k_first and s_j=k_j/k_0, and bypasses this IPF reference-operator bridge.

The native coherent gain accumulator also handles varying replicas:

\[
 G=\sum_j w_j|h_j|^2\sqrt{s_j},\qquad
 RCS=\frac{|a|^2}{k_0(G/D)^2},\qquad
 \beta^0=\frac{|a|^2}{k_0 A_{eff}}.
\]

RCS is meaningful for an isolated target evaluated at its response peak.
For ellipsoidal incidence theta,
`sigma0=beta0*sin(theta)` and `gamma0=beta0*tan(theta)`, following the
calibration convention in DAD section 9.19. These products are linear powers.
An optional supplied focused-noise power is subtracted without clipping
negative unbiased estimates.

This is a local tangent-plane model with separable range response and
continuous-aperture frequency bins. It excludes invalid or nonmonotonic
frequency geometry and large PRI gaps. It does not correct layover/shadow,
unresolved sampling aliases, or local terrain area distortion. The geometric
visibility module handles exclusion masks. `gamma0` here uses ellipsoidal
incidence and is not a terrain-flattened gamma product. Independent numerical
PSF-area tests validate the implemented approximation; scene-specific accuracy
still requires matched physical evidence.

## Absolute scale and the ExtendedTapered boundary

DAD section 6.1.1 supplies an inverse-amplitude, unit-energy L1 replica
normalization. AUX_PP1 additionally names reference-spectrum choices. The
public documents examined for this implementation do not specify all
coefficients of the `ExtendedTapered` extension. Applying an unextended
reference to that annotation would leave an unresolved absolute scale.

`AuxRadiometricConfig` therefore has these explicit modes:

| Reference | `require_absolute_scale=True` behavior | Metadata status |
|---|---|---|
| AUX_PP1 `Unextended`, compatible DAD L1 reference | Uses the derived AUX scale | `absolute_unextended_DAD_reference` |
| Supplied actual unit-energy filter profile matching the annotation and waveform | Computes its actual response and uses the derived AUX scale | `absolute_reference_operator` |
| Independent known-RCS observations covering each actual waveform | Fits physical per-waveform gain and bypasses the IPF reference bridge | `absolute_known_targets` |
| Unresolved `ExtendedTapered`/`ExtendedFlat` | Raises `RADIOMETRY_REFERENCE_REQUIRED` | No completed absolute product |
| Explicit `require_absolute_scale=False` with unresolved reference | Returns the declared model estimate | `relative_model_estimate`, `absolute_backscatter_units=False` |

`absolute_backscatter_units=True` describes the supplied physical scale and
its declared model. `scientific_acceptance` remains false until independent
qualification is supplied. Neither original auxiliary parsing nor a passing
synthetic test establishes full ISCE2/IPF parity.

### Common reference-file identity

Both reference options use NPZ, without pickle, and require these scalar
fields:

```text
source, platform, swath, polarization, product_id,
valid_from, valid_to, reference_range_m, antenna_lut_sha256
```

Times are UTC POSIX seconds. The interval must cover all selected pulses.
The antenna digest is `antenna.pattern.metadata['lut_sha256']`; it binds the
physical response convention to the actual LUT. Source must identify the
reference measurement/operator provenance. The processor hashes the file and
includes its identity in the output manifest. A wrong channel, LUT, reference
range, interval or waveform fails explicitly.

### Actual reference-filter profile

Set `reference_filter_file=...`. In addition to the common identity, provide:

| Field | Required content |
|---|---|
| `rrf_spectrum` | Scalar string exactly matching original AUX_PP1 |
| `filter_convention` | `correlation_template_unit_energy` |
| `replica_samples` | Packed finite complex samples of the actual per-waveform replicas |
| `replica_offsets` | Integer K+1 offsets, starting at zero and ending at sample count |
| `reference_samples` | Packed actual finite complex reference correlation templates |
| `reference_offsets` | Integer K+1 offsets into those templates |
| `sample_rate_hz` | K positive sample rates |

Each supplied template must have unit discrete energy within floating-point
storage tolerance. The implementation does not silently normalize an
arbitrary filter. Each template is paired with its actual replica, whose
SHA256 must match the replica used by the focuser. Complete linear response
energy is recomputed from the supplied coefficients. The profile is a real
physical/operator input; it is not an invitation to synthesize a guessed
`ExtendedTapered` filter.

### Independent known-RCS calibration

Set `absolute_scale_file=...`. In addition to common identity, provide scalar
`normalization_convention='antenna_range_corrected_point_normalized_backprojection'`
and parallel nonempty vectors:

```text
replica_sha256, measured_peak_power, known_rcs_m2, noise_power,
target_id, reference_product_sha256
```

Optional `weights` are positive fitting weights. SHA256 vectors contain
lowercase 64-character hexadecimal identities. Each actual pulse waveform
must have independent target observations. Reference powers must come from
isolated targets focused with a homogeneous waveform and the same
antenna/range and internal-calibration voltage convention. A change to that
convention requires a matching reference calibration.

The implementation subtracts supplied reference noise power and fits each
waveform's gain through the physical zero origin:

\[
 k_j = \frac{\sum_l w_l\,RCS_l\,(P_l-N_l)}
              {\sum_l w_l\,RCS_l^2}.
\]

It records target/product identities and residuals. It does not invent a gain,
assume zero reference noise, or turn a small fitting residual into scientific
acceptance. The supplied RCS values, observation identities, applicability
interval and their uncertainty remain physical calibration inputs.

## Python interfaces and bounded integration

```python
from isce2_s1.radiometry import AuxRadiometricConfig, build_aux_radiometry

config = AuxRadiometricConfig(
    aux_pp1=aux_pp1_path,
    product_id="IW_SLC__1",
    reference_range_m=reference_range_m,
    reference_filter_file=actual_reference_profile,
    require_absolute_scale=True,
)
model = build_aux_radiometry(
    config, antenna_model, per_pulse_range_metrics,
    pulse_positions, pulse_velocities,
    carrier_frequency_hz=carrier_frequency_hz,
    cancelled=cancelled,
)
```

The high-level `focus_raw(..., antenna=AntennaConfig(...), radiometry=config)`
builds models from actual resolved transmit pulses. The lower-level native
integration calls `model.evaluate(slice, points, antenna_sample=...)` and
passes its validity, PSF weight and coherent RCS gain to the calibrated ABI.
`model.calibrate(...)` consumes those native accumulators and returns
`beta0`, `sigma0`, `gamma0`, `rcs`, `effective_area_m2`, validity masks and
metadata. `metadata` and `input_paths` are available before final publication.

Pulse/point evaluation counts and reference-file sizes are bounded.
Interpolation and calibration check cancellation. Arrays are read-only where
they identify a model. Native diagnostics preserve actual support when a
range chip, antenna direction or physical geometry is invalid.

## Verification and remaining evidence

The focused tests include original AUX_CAL parsing, independent EAP/AAP
conversion, array-factor steering with a fixed element pattern, attitude
SLERP and mounts, support holes, exact complex noise-coefficient energy,
linear range correlations, numerical azimuth PSF integration, per-waveform
coherent RCS scaling, supplied reference-filter energy, independent known-RCS
fits, identity rejection and strict absolute-scale admission.

`tests/data/auxiliary/PROVENANCE.json` identifies the unchanged original
IW1/VV AUX_CAL record extracted for parser tests. Synthetic response,
attitude and calibration fixtures remain explicitly synthetic. Read
the release's validation report for observed native builds, execution
platforms and real-data comparisons. Windows DLL compilation and synthetic
physics checks are separate from real-scene radiometric qualification.
