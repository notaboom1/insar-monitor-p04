# Terrain visibility and supplied atmospheric correction

These modules run inside the application. They do not start external programs,
retrieve weather data, infer missing observations or treat missing DEM support
as clear terrain. Their analytic tests establish specific mathematical and
input-contract properties. They do not establish accuracy on a real acquisition.

## Terrain visibility

`isce2_s1.visibility.classify_visibility` accepts an `Orbit`, UTC POSIX time
array, ECEF ground coordinates and the same ellipsoidal `RegularDEM` used by the
geometry solver. It returns separate arrays:

| Field | Meaning of a true value |
| --- | --- |
| `shadow` | Surface faces away from the satellite, or sampled terrain obstructs its sight line |
| `layover` | Local DEM surface has reversed slant-range ordering |
| `unknown` | Geometry, DEM coverage or sampling budget cannot decide visibility |
| `usable` | None of the three exclusions above applies |

`local_incidence_angle` is in degrees relative to the terrain normal.
`reason_codes` is a bit field with named values in `VisibilityReason` and in the
result metadata. It distinguishes invalid geometry, missing DEM, inconsistent
ground height, a sight line outside the DEM, an exhausted sampling budget,
back-facing terrain, intervening terrain obstruction and local layover.
`samples_per_ray` records actual terrain samples.

The local calculation uses the geodetic normal `n`, the tangent-plane DEM
gradient `g`, and the unit ground-to-satellite vector `u`. The terrain normal is
`(n-g)/|n-g|`. With ellipsoidal incidence `theta`, and `h` the horizontal direction
away from the radar, the slant-range derivative along the DEM is:

```text
dR/dground = sin(theta) - cos(theta) * dot(g, h)
```

A nonpositive derivative identifies local range reversal. A nonpositive
terrain-normal dot product with `u` identifies a back-facing facet. The sight
line test additionally walks the straight ECEF ray toward the satellite and
compares its ellipsoidal height with bilinear DEM terrain. This detects, for
example, a ridge shadow on a locally flat valley floor, which local incidence
alone cannot detect.

This follows the physical distinction described by the
[ESA SNAP SAR simulation terrain correction documentation](https://step.esa.int/main/wp-content/help/versions/9.0.0/snap-toolboxes/org.esa.s1tbx.s1tbx.op.sar.processing.ui/operators/SARSimTerrainCorrectionOp.html).
The implementation is independent. It is not a claim of equivalence to SNAP's
two-pass mask algorithm or ISCE2 `topo` masks.

### Coverage and resolution contract

The optional `terrain_ceiling_m` is the caller's explicit upper bound on terrain
anywhere along these sight lines, including areas outside the supplied DEM.
After an outward ray rises above that bound, terrain sampling may stop. A finite
DEM's highest observed cell is never silently treated as an upper bound for
unobserved terrain.

Without such a bound, a finite DEM can still establish a clear sight line when
the entire remaining ray to the satellite is supported. Above the maximum of a
DEM with no holes, the implementation may skip the rest of a ray only after
conservative analytic latitude and longitude bounds prove that the entire
remaining ECEF segment stays inside that DEM. The latitude bound includes the
maximum WGS84 geodetic versus geocentric latitude difference. This optimization
does not weaken the coverage condition. An explicit global `ConstantDEM` is a
different model and supplies its declared constant height as a bound.

`ray_step_m` caps ground-projected sampling distance. A regular DEM also caps it
at half the smaller local grid-cell spacing. `max_samples_per_ray` and
`chunk_size` bound work and working memory. Cancellation is checked between
blocks and ray steps. Holes, map exits before a valid termination, and exhausted
budgets produce `unknown=True`.

The mask resolves the supplied DEM and sampling model. It cannot recover
sub-grid buildings, cliffs or vegetation omitted by that DEM. A sampled LOS
test is not an exact continuous terrain intersection proof; near tangencies
and features below the configured obstruction tolerance are resolution
limits. The layover flag detects **local** range reversal. It does not certify
the absence of every nonlocal many-to-one range-Doppler mapping. Those limits
are retained in the result metadata, rather than being hidden behind a generic
"all clear" mask.

For a pair, evaluate both sensor geometries and intersect both `usable` masks
with the SLC and geometric coverage masks before coherence, multilooking and
unwrapping. Keep the exclusion arrays so the host can distinguish obstruction
from absent information. A missing terrain observation is not a displacement
measurement.

```python
from isce2_s1.visibility import classify_visibility

visibility = classify_visibility(
    orbit, acquisition_times, ground_xyz, dem,
    terrain_ceiling_m=verified_global_ceiling_m,  # None keeps strict DEM support
    ray_step_m=requested_ground_step_m,
    max_samples_per_ray=4096,
    cancelled=cancellation_token,
)
usable &= visibility.usable
```

## Atmospheric delay rasters

`AtmosphericDelayGrid` represents **supplied** per-epoch additional one-way
propagation path. It requires georeferencing, units, epoch identity, timestamp,
validity interval, component and sign convention. A missing epoch is an error
when a correction is requested. It never becomes an automatically generated
zero-delay raster.

The grid is regular geographic WGS84, with latitude/longitude coordinates at
pixel centres. Delay units are explicitly `m`, `cm` or `mm` and are converted to
metres. `geometry` is `zenith` or `slant`:

- A zenith field is mapped by `D_slant = D_zenith / cos(incidence)` using the
  ellipsoidal incidence of each acquisition, not the terrain-local incidence.
  This is a declared plane-parallel approximation. Invalid or excessive
  incidence is excluded; the default upper limit is 80 degrees.
- A slant field already represents that epoch's look geometry. Its identity
  and temporal applicability must match the acquisition. The module does not
  reproject an unrelated slant field into a different orbit geometry.

`component` is `total`, `dry` or `wet`. Pair components must agree. A wet-only
correction records that the dry component remains unmodelled. This input is
non-dispersive tropospheric path delay; ionospheric phase advance is a separate
physical model and is not silently interpreted with the same sign.

`reference='absolute'` requires nonnegative delays. A signed
`reference='spatial_anomaly'` field requires a `reference_id`, and both epochs
must share that reference. No spatial gauge is invented or removed by this
module. Time validity is an explicit supplied applicability interval, not a
claim that weather remained constant or an implicit interpolation between
weather snapshots.

### Input schema

`AtmosphericDelayGrid.load(path, cancelled=...)` accepts NPZ, or JSON with inline
numeric arrays / relative NPY array paths. All NumPy inputs use
`allow_pickle=False`.

| Required field | Content |
| --- | --- |
| `latitudes`, `longitudes` | Regular geographic coordinate vectors in degrees |
| `delays` | Two-dimensional raster, NaN for NoData |
| `epoch_id` | Acquisition key used by the host, such as `20240101` |
| `measurement_time` | UTC POSIX seconds or ISO-8601 with `Z` / UTC offset |
| `valid_from`, `valid_to` | Explicit applicability interval, inclusive |
| `units` | `m`, `cm` or `mm` |
| `geometry` | `zenith` or `slant` |
| `component` | `total`, `dry` or `wet` |
| `positive_delay` | Exactly `increased_one_way_path` |

Optional fields are `reference`, `reference_id` and
`max_zenith_incidence_deg`. File paths and SHA-256 hashes are retained as source
metadata. Provider-specific products such as an arbitrary GACOS binary, a GRIB
weather file or a wrapped phase screen are not guessed from filename or shape.
The host must convert them to this explicit schema, including their real units,
datum, sign, epoch and reference convention.

```python
from isce2_s1.atmosphere import (
    AtmosphericDelayGrid, pair_atmospheric_phase, correct_interferogram,
)

reference_delay = AtmosphericDelayGrid.load(reference_weather_file)
secondary_delay = AtmosphericDelayGrid.load(secondary_weather_file)
correction = pair_atmospheric_phase(
    reference_delay, secondary_delay, latitude, longitude,
    reference_times=reference_times,
    secondary_times=secondary_times,
    reference_incidence=reference_ellipsoidal_incidence,
    secondary_incidence=secondary_ellipsoidal_incidence,
    wavelength_reference=reference_wavelength,
    wavelength_secondary=secondary_wavelength,
    reference_epoch=reference_date,
    secondary_epoch=secondary_date,
    cancelled=cancellation_token,
)
corrected, valid = correct_interferogram(interferogram, correction, valid=valid)
```

Apply this correction before spatial complex averaging. Pixels without both
valid epoch delays remain NaN / invalid. Preserve the correction and its
provenance alongside the corrected product so a host can reproduce or revise
the model.

### Phase sign

For the package's convention, the SLC propagation factor is
`exp(-i*4*pi*(R+D)/lambda)` and the pair is `reference*conjugate(secondary)`.
Therefore the atmospheric phase to **subtract** is:

```text
4*pi*(D_secondary/lambda_secondary - D_reference/lambda_reference)
```

`correction.phase` and `correction.phase_to_subtract` are that quantity in
radians. `correct_interferogram` multiplies by `exp(-1j*correction.phase)`. The
tests construct an independently delayed complex signal and verify that this
operation removes the atmospheric component while preserving a known target
displacement. Unequal wavelengths are supported explicitly.

## Optional weather-volume ray integration

`AtmosphericWeatherVolume` provides a local path from supplied meteorological
data to delay. It uses pressure, temperature and water-vapour-pressure arrays
with shape `(height, latitude, longitude)`. Horizontal axes must be regular
WGS84 geographic vectors. Vertical levels may be irregular but must be strictly
monotonic **geometric ellipsoidal heights in metres**. Geopotential heights,
pressure-level coordinates and orthometric heights require an explicit prior
conversion.

Refractivity follows
[ITU-R P.453-14, equations 1-5](https://www.itu.int/dms_pubrec/itu-r/rec/p/R-REC-P.453-14-201908-I%21%21PDF-E.pdf):

```text
N_dry = 77.6 * (P-e) / T
N_wet = 72 * e / T + 375000 * e / T**2
n = 1 + 1e-6 * (N_dry + N_wet)
D = 1e-6 * integral(N ds)
```

Here `P` is total pressure and `e` is water-vapour pressure in hPa, and `T` is
kelvin. Explicit input `Pa` is also converted. Negative pressure, vapour
pressure greater than total pressure, and nonpositive temperature are rejected.
The dry term is computed from the supplied dry pressure; the code does not
invent a hydrostatic pressure profile.

`.integrate_slant(ground_xyz, satellite_xyz, times=..., ...)` intersects each
straight ECEF sight line with the model top, samples the volume trilinearly,
and integrates dry/wet refractivity with the trapezoid rule. All eight
supporting model nodes must exist. Grid holes, an unsupported path, an invalid
time or an exhausted ray budget produce NaN / False. The method checks
cancellation and bounds per-block memory. The default maximum slant step is
100 m, further capped by model grid spacing. Step size is a numerical choice;
convergence must be checked against the resolution and gradients of actual
input data.

The constructor and NPZ loader require `top_tail_dry_m` and `top_tail_wet_m`,
the supplied zenith delay **above the highest model level**. The tail is mapped
at the model-top incidence by the same declared secant approximation. Explicit
zero means the caller assumes a truncated atmosphere. It is recorded as such;
the code does not silently claim that atmosphere above the model disappeared.
The straight-ray model does not include ray bending, ionosphere or unsupplied
temporal variation.

The NPZ weather schema requires `heights`, `latitudes`, `longitudes`, `pressure`,
`temperature`, `vapour_pressure`, `epoch_id`, `measurement_time`, `valid_from`,
`valid_to`, `pressure_units`, `temperature_units`, `vapour_pressure_units`,
`height_reference`, `top_tail_dry_m`, and `top_tail_wet_m`. `height_reference`
must be `ELLIPSOIDAL_H`. Returned arrays are `delay_m`, `dry_delay_m`,
`wet_delay_m`, `valid` and metadata. A host can write the resulting delay on its
geographic grid as a `geometry='slant'` `AtmosphericDelayGrid` for the usual pair
pipeline. Loading and converting a provider's weather model is an explicit host
task; no network access occurs in these functions.

## Validation performed

`tests/test_visibility_atmosphere.py` covers flat terrain, high and low ridges,
local range reversal, back-facing slopes, finite coverage, DEM holes, resource
limits, cancellation, timing, units, epoch/reference compatibility, spatial
interpolation, complex phase sign, constant refractivity and vertical-gradient
integration convergence. The constant-refractivity case uses an independent
closed-form straight-ray intersection with the curved equatorial WGS84 surface.

On this Linux development environment, an analytic 32 by 20,000 point flat
scene with a complete +/-10 degree DEM took approximately 1.32 seconds for
visibility, with 71.4 MiB peak process RSS. Two simple delay rasters on the same
640,000-point tile took approximately 0.18 seconds; peak RSS after both tasks
was 75.2 MiB. These are small synthetic resource checks, not real-scene speed or
accuracy benchmarks. Mountainous terrain, fine DEMs and incompletely supported
sight lines require more work. No Windows execution or real-acquisition
scientific acceptance is implied by these tests.
