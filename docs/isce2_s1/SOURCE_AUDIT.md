# Source mapping and phase conventions

## Pinned references

ISCE2: [`b7702cfbd571681a133ebc5c3b23a10c78d52706`](https://github.com/isce-framework/isce2/tree/b7702cfbd571681a133ebc5c3b23a10c78d52706), release 2.6.5.

MintPy schema/sign reference: [`b9bc62148e0f9b592bd3344f36ab524638164590`](https://github.com/insarlab/MintPy/tree/b9bc62148e0f9b592bd3344f36ab524638164590).

This package is an embedded, limited Sentinel-1 processor. The identified Hermite kernel, ICU kernels and RAW packet
decoder components are vendored from individually pinned upstream projects.
Other numerical components are adaptations or independent implementations as
listed below. It is not a binary-compatible
or complete replacement for all ISCE2 applications.

| Package component | Primary source or mathematical reference | Relationship |
|---|---|---|
| Native orbit interpolation | [ISCE2 orbitHermite.c](https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/components/isceobj/Util/Library/orbit/src/orbitHermite.c) | Retained small C Hermite kernel, portable C ABI wrapper and validation added. |
| Orbit state selection | [ISCE2 orbit.c](https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/components/isceobj/Util/Library/orbit/src/orbit.c) | Four-state bracket convention; extrapolation rejected. |
| SAFE metadata interpretation | [ISCE2 Sentinel1.py](https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/components/isceobj/Sensor/TOPS/Sentinel1.py) | Independent parser with explicit product support and per-line validity masks. |
| Quadratic azimuth carrier | [ISCE2 TOPSSwathSLCProduct.py](https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/components/isceobj/Sensor/TOPS/TOPSSwathSLCProduct.py) | Same analytical carrier expression evaluated directly, without upstream polynomial fitting. |
| Complex resampling | [ISCE2 resamp_slc.f90](https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/components/stdproc/stdproc/resamp_slc/src/resamp_slc.f90) | Same deramp/Doppler/reramp sequence; independent normalized Lanczos sinc, not upstream's quantized sinc table. |
| Range-Doppler geometry | [ISCE2 geo2rdr.f90](https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/components/zerodop/geo2rdr/src/geo2rdr.f90) | Independent safeguarded zero-Doppler solver and terrain intersection; no bitwise-equivalence claim. |
| Interferogram flattening | [ISCE2 runBurstIfg.py](https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/components/isceobj/TopsProc/runBurstIfg.py) | Reference times conjugate secondary; geometric phase removed once. |
| Signed transverse baseline | [ISCE2 computeBaseline.py](https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/contrib/stack/topsStack/computeBaseline.py) | Same triple-product sign and transverse magnitude for each epoch relative to the common reference. |
| ESD concept | [ISCE2 runPrepESD.py](https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/components/isceobj/TopsProc/runPrepESD.py), [runESD.py](https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/components/isceobj/TopsProc/runESD.py) | Independent bounded circular robust fit; derivative convention is explicit, not blindly interchangeable with the upstream frequency factor. |
| HDF5 pair schema | [MintPy stack.py](https://github.com/insarlab/MintPy/blob/b9bc62148e0f9b592bd3344f36ab524638164590/src/mintpy/objects/stack.py), [attributes](https://github.com/insarlab/MintPy/blob/b9bc62148e0f9b592bd3344f36ab524638164590/docs/api/attributes.md) | Compatible named arrays and conventions; direct writer independent of MintPy. |

## Carrier and resampling conventions

XML DC and FM coefficients are ascending powers of `2 * slant_range / c - t0`.
Steering rate is converted from degrees per second to radians per second.
Burst output start time uses XML `azimuthTime`, rather than raw-burst
`sensingTime`. Coordinates in this package are zero-based pixel centres.

```text
Ks      = 2 * speed * steering_rate / wavelength
eta     = (row - floor(number_of_lines / 2)) * azimuth_interval
eta_ref = fd(starting_range) / Ka(starting_range) - fd(range) / Ka(range)
Kt      = Ks / (1 - Ks / Ka(range))
carrier = pi * Kt * (eta - eta_ref)^2
```

Remove `exp(+i * carrier)` before interpolation. A residual Doppler phase is
still present after this operation: the resampler corrects every source tap by
`exp(i * doppler_radians_per_line * (query_row - source_row))`. Restore the
analytical carrier at the secondary query coordinates afterward.

The Lanczos implementation is not the upstream eight-tap, 8,192-bin coefficient
table. Synthetic agreement and native/reference agreement test implementation
behavior; neither establishes full real-scene equivalence to upstream.

## Geometric phase and MintPy sign

For propagation phase `-4*pi*R/lambda`:

```text
interferogram = earlier * conjugate(later)
geometric_phase = 4*pi*(R_later/lambda_later - R_earlier/lambda_earlier)
flattened_interferogram = interferogram * exp(-i * geometric_phase)
```

Positive residual phase means increasing range. The helper `phase_to_los`
therefore uses **away-positive** range change `+phase*lambda/(4*pi)`.

MintPy uses a different displacement sign, not a different ISCE interferogram
sign. Its [inversion](https://github.com/insarlab/MintPy/blob/b9bc62148e0f9b592bd3344f36ab524638164590/src/mintpy/ifgram_inversion.py)
multiplies phase by `-lambda/(4*pi)`. Its
[`enu2los`](https://github.com/insarlab/MintPy/blob/b9bc62148e0f9b592bd3344f36ab524638164590/src/mintpy/utils/utils0.py)
defines displacement toward the satellite as positive. Hence **the exporter
must preserve the original phase sign**. A one-millimetre increase in range
becomes a negative one-millimetre MintPy LOS displacement.

The HDF5 files explicitly record this convention. They never silently negate
phase, replace unknown baselines with zero, or relabel wrapped phase as
unwrapped phase. `dropIfgram=True` means keep the interferogram, as implemented
by MintPy. Component IDs > 0 identify valid unwrapped samples; component 0 maps
to floating NaN. A valid phase value of exactly zero remains valid.

`azimuthAngle` is the ground-to-satellite LOS azimuth measured anti-clockwise
from north, in degrees. It is the negative of a clockwise compass azimuth,
not the spacecraft's along-track heading. Incidence is measured from the
geodetic ellipsoid normal. DEM heights must be ellipsoidal.

## Perpendicular baseline convention

Define `B = secondary_position - reference_position`,
`L = target - reference_position`, and `look_unit = L / norm(L)`. The pinned
ISCE2 TOPS stack baseline source uses:

```text
direction = sign(dot(cross(L, B), reference_velocity))
magnitude = sqrt(max(0, dot(B, B) - dot(B, look_unit)^2))
bperp = direction * magnitude
```

Upstream expresses the magnitude by the equivalent triangle law of cosines.
The triple-product sign is equivalent to `dot(B, cross(velocity, L))`, not
`dot(B, cross(L, velocity))`; reversing the cross-product reverses the sign.
The magnitude is the entire component perpendicular to the reference LOS,
rather than only one projection onto a cross-track unit vector.

For a common-reference stack, this formula is evaluated for every epoch
relative to the common reference acquisition. A network edge exports
`bperp_epoch[second] - bperp_epoch[first]`, consistently with the common
reference geometry used for all SLCs. That difference is not claimed to be
an independently recomputed exact pair-local baseline. Metadata records
`BPERP_REPRESENTATION=difference_of_epoch_baselines_relative_to_common_reference`
and `REFERENCE_DATE`; `BPERP_CONVENTION` records the epoch formula.

The generic array export API also accepts explicitly supplied pair baselines.
It preserves their sign and values and records the caller's declared
representation. A numerical file writer cannot establish that a supplied
baseline was scientifically computed correctly.

## ESD fit sign and limits

`estimate_esd` receives `k = d angle(top_ifg * conj(bottom_ifg)) / d offset`,
where offset is **added** to the secondary sampling row. If the current phase
is `phi`, the corrected phase is approximately `phi + k*s`, so the returned
correction is `s = -phi/k`.

The search prior must be strictly smaller than `pi/max(abs(k))`. No
integer-cycle ambiguity is inferred. This is a conditional bound supplied by
the caller after coarse registration, not evidence that coarse registration
has succeeded. The caller must apply the correction, resample again and check
residual ESD. Reported standard error assumes independent samples and may be
optimistic because radar pixels are spatially correlated.

Network edges follow `correction[second] - correction[first] = edge_offset`.
Disconnected graphs are rejected. Weighted least squares returns residuals and
formal uncertainties. A tree without specified measurement variances has no
redundancy for estimating noise, so its free-node uncertainties are NaN.

## Scope and release gates

The original ISCE2 [CMake](https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/CMakeLists.txt)
uses C/C++/Fortran, FFTW, OpenMP, Python development and other optional native
dependencies. This package instead supplies a small native library and Python
modules intended to be included in the host application's own distribution.

Before a scientific production release, run these gates:

1. Build and load on Windows x64, then test the relocated application on a clean
   Windows machine with no separately installed scientific environments.
2. Compare a real IW SLC pair against pinned upstream: masks, geometry,
   offsets, complex resampling, ESD residuals, flattened phase and coherence.
3. Verify actual bursts, seams and orbit coverage; include nonzero Doppler,
   known subpixel offsets and realistic memory/performance checks.
4. Validate unwrapping and component gauges independently before using the
   observations for deformation estimation. HDF5 schema validation cannot do
   this and does not imply per-pixel network connectivity.
5. Validate implemented terrain visibility, tropospheric correction, RAW focusing
   and mosaics against appropriate independent references. Applicable instrument
   calibration, ionospheric treatment, precise-orbit provenance and downstream
   PS/SBAS inversion retain their explicit scientific scope.

Old IPF `002.36` requires an AUX_CAL elevation antenna pattern phase correction
in upstream; unsupported processing versions must not be silently accepted.
Preserve the root Apache license, upstream notice and exact provenance of
vendored code. Some older ISCE2 files contain additional legacy notices; the
source mapping above does not imply all upstream files were copied or
relicensed.


## Added in 0.2.0

| Component | Pinned source / implementation | Validation boundary |
| --- | --- | --- |
| ICU | ISCE3 commit `edc76bfdc03259b69c265997fe24d5f2250c516d`, C++ residue/neutron/tree/grass kernels; Apache-2.0. | Five numerical cases compare the ported kernels to separately built pristine sources. This does not claim full original raster-driver or all-scene equivalence. |
| Tiled ICU | New integer-cycle overlap graph around the ported native kernel. | Exact integer seam/cycle checks, independent gauges, resource/cancellation tests and a 9.44-million-pixel synthetic ramp. |
| RAW ISP | s1isp commit `b40ba344c5871e90034cef62387417458f714e2b`, Apache-2.0; descriptor/LUT files and bounds-checked Huffman C kernel. | Three real ESA-derived packet references; detailed hashes in `third_party/S1ISP_PROVENANCE.json`. |
| RAW focusing | New causal matched filtering and native time-domain backprojection, ESA packet/DAD timing conventions. | Independent encoded echo simulation, transition/PRI/calibration tests and inertial light-path checks. Full real ESA-IPF image equivalence has not been established. |
| Mosaic | New direct geographic-to-radar mapping and measured circular phase-tie graph. | Three swaths, multiple bursts and a three-date stack processed numerically; phase-gauge identity and temporal cycles checked. |
| Terrain | New local slope/range reversal, backface and bounded DEM ray occlusion. | Analytic ridges/slopes and unknown-coverage tests; finite DEM holes are never clear placeholders. |
| Atmosphere | Explicit slant/zenith path delays; 3-D pressure/temperature/vapour ray integration. | Unit/time/sign/datum/coverage checks, independent known-delay pipeline and volume integration tests. |
| Qualification | New pre-run policy and exact output content binding. | Recomputes metrics from NPY/HDF5 observations; neither a passed Boolean nor a compiled DLL changes scientific admission. |

The new source notices are retained in `third_party/ISCE3_LICENSE.txt` and
`third_party/S1ISP_LICENSE.txt`. See `native/icu/UPSTREAM.md`, `docs/ICU.md`,
`docs/ICU_TILED.md`, `docs/RAW_FOCUS_TIMING.md`, `docs/TERRAIN_ATMOSPHERE.md`,
`docs/SCENE_MOSAICS.md` and `docs/QUALIFICATION.md` for full conventions.


## Added in0.3.0

| Component | Basis | Verification and scope |
|---|---|---|
| Internal calibration | New portable implementation of DI-MPC-IPFDPM2.5 PCC/RF network, PG and timing equations; original AUX_INS/AUX_PP1 schemas. | Independently encoded synthetic calibration/echo packets, original auxiliary schema reads and explicit source/quantity units. S1A/B RF chain; not a silent S1C/D substitution. |
| Antenna | New measured AUX_CAL EAP/AAP/element-pattern implementation, SLERP, physical steering and nominal AUX roll option. | Original AUX_CAL record fixture, independent quaternion/angle tests, complex voltage and validity tests. |
| Radiometry | New actual-operator PSF/RCS moments, DAD reference normalization and local beta-plane Parseval area. | Independent covariance/response integrals and diffuse/point-target tests. Exact ExtendedTapered IPF filter and whole-IPF equivalence not asserted. |
| Measured attitude | Original Sentinel CPOD/RAW conventions with explicit mount and offline Earth-orientation inputs; ERFA IAU frame conversion. | Source-frame conventions and UTC/TT/UT1 remain explicit. pyerfa is bundled with its own license. |
| ISCE2 compatibility profiles | Apache-licensed original GPUresampslc C++ table sinc and runIon phase-only coherence translated to bounded NumPy/SciPy. | Separately compiled pristine C++/unchanged Python reference bodies and real EOF/TOPS metadata. See UPSTREAM_SUBSET_VALIDATION.md. |

Primary algorithm reference: https://sentiwiki.copernicus.eu/web/s1-documents
(DI-MPC-IPFDPM, issue2.5, 2022; Sentinel IPF Auxiliary Product Specification).
Reference source and all file-level adaptations remain recorded in NOTICE and
the relevant module docstrings. Physical-data validity, actual Windows execution
and real-scene scientific qualification are separate from source provenance.
