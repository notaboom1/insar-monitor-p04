# Measured spacecraft attitude

`isce2_s1.attitude` reads original CPOD AUX_PROQUA ASCII/TGZ products and
Sentinel-1 RAW ancillary words. It composes measured spacecraft attitude with
an explicitly supplied antenna mount and offline Earth-orientation data.
The result implements the existing `AttitudeSeries` interface used by the
antenna evaluator. There is no runtime download, external astronomy program,
or implicit replacement by a nominal pointing law.

## Source conventions

| Input | Original representation | Implemented transformation |
|---|---|---|
| CPOD AUX_PROQUA DBL/TGZ | Scalar-first Q_COMPR, Q_COMP1, Q_COMP2, Q_COMP3; SRF to GCRF; GPS calendar epochs | Active Hamilton matrix from SRF to GCRF, then IAU celestial-to-terrestrial rotation |
| RAW ancillary words 23..41 | Scalar-first Q0..Q3; passive mean-J2000 to Sentinel satellite attitude frame, SARF | ESA's passive matrix is the transpose of Hamilton(Q). Therefore Hamilton(Q) maps SARF to mean-J2000; apply inverse frame bias, then celestial-to-terrestrial rotation |
| Explicit measured NPZ | Active xyzw antenna/body to ECEF | Existing direct loader, without a celestial-frame assumption |

The distinction between the first two rows is deliberate. The published ESA
numerical quaternion and matrix in EOCFI-NOTE-052 section 3.5.2.2 are reproduced
as a regression test. A transpose chosen merely to make a scene look correct
would fail this test. CPOD's SRF is not silently identified with the RAW SARF;
the supplied mount names the intended frame.

The source definitions are in [CPOD File Format Specification 3.0,
sections 7.1.2 and 7.1.8.2](https://sentinels.copernicus.eu/documents/d/sentinel/copernicus-pod-service-file-format-specification)
and [ESA EOCFI-NOTE-052 version 2.1, sections 3.5 and 6.5](https://forum.step.esa.int/uploads/default/original/2X/3/315f415284743cf42be03a464121df1ca337a26d.pdf).
The instrument packet layout is specified by [S1-IF-ASD-PL-0007 issue 13,
section 3.2.3](https://sentinels.copernicus.eu/documents/247904/2142675/Sentinel-1-SAR-Space-Packet-Protocol-Data-Unit.pdf)
and the corresponding [Sentinel-1C/D packet specification issue 2](https://sentiwiki.copernicus.eu/__attachments/1673968/S1CD-IF-ASD-IF01-0005-Sentinel-1C-1D-SAR-Space-Packet-Protocol-Data-Unit-2.0.pdf).

## Offline Earth orientation

`EarthOrientationSeries.load(path, max_gap_seconds=...)` accepts an NPZ with
these exact fields. Arrays have the same one-dimensional shape, at least two
epochs, and increasing UTC times. No object-pickle arrays are accepted.

| Field | Type and units |
|---|---|
| `times` | float64 UTC POSIX seconds |
| `xp_arcsec`, `yp_arcsec` | finite polar-motion coordinates, arcseconds |
| `ut1_minus_utc_seconds` | finite UT1 minus UTC, seconds |
| `tai_minus_utc_seconds` | explicit integer TAI minus UTC at each epoch |
| `source` | nonempty scalar string identifying the physical EOP input |
| `dx_arcsec`, `dy_arcsec` | optional paired celestial-pole corrections, arcseconds |

The table can be prepared from a locally held IERS solution. This adapter
does not guess an IERS text-file edition or column layout. Provenance and the
original file's identity should accompany that conversion. The NPZ itself is
hashed as a processing input.

The implementation uses packaged `pyerfa==2.0.1.5`. It forms TT from
UTC + (TAI-UTC) + 32.184 seconds and UT1 from UTC + (UT1-UTC). ERFA's
`c2t06a` supplies the IAU 2006/2000A transformation, including polar motion.
With explicit dX/dY, the implementation uses `xys06a`, corrected celestial
pole coordinates, `s06`, `c2ixys`, `pom00`, `era00`, and `c2tcio`. RAW
mean-J2000 coordinates additionally use the transpose of the `bp06` frame-bias
matrix. Julian dates retain a day part and a small fractional part, avoiding
the loss caused by adding microsecond corrections to a full Julian date.
These routines and their validation values are provided by the
[ERFA/PyERFA project](https://github.com/liberfa/pyerfa).

When dX/dY are absent, metadata explicitly records `IAU_model_only` for the
celestial pole. It does not claim observed pole corrections. EOP coverage
and maximum interpolation gaps are checked both at attitude knots and at
every requested interpolation epoch.

### Leap seconds

TAI-UTC is a step function. UT1-TAI is interpolated as a continuous quantity
before the applicable TAI-UTC step is restored. GPS-to-UTC conversion uses
this same supplied offset table, with TAI-GPS = 19 seconds.

Attitude SLERP and its maximum-gap test use continuous TAI elapsed seconds.
Public query times remain UTC POSIX. This matters when two UTC-labelled
epochs straddle a positive leap: their physical separation includes the
extra second. The regression test spanning 2017-01-01 compares against direct
ERFA rotation and checks the physical gap limit. An observation inside the
literal leap second raises `ATTITUDE_LEAP_SECOND`, because POSIX cannot
represent that instant unambiguously.

## Physical antenna mount

`load_antenna_mount(path, expected_frame='srf')`, or `'sarf'` for RAW, accepts:

| Field | Meaning |
|---|---|
| `antenna_to_body` | finite proper orthonormal 3x3 rotation matrix |
| `frame` | exactly `antenna_to_srf` or `antenna_to_sarf` |
| `source` | nonempty scalar provenance string |

The package's antenna frame has +x along positive antenna azimuth, +y along
positive elevation, and +z on mechanical boresight. Matrix columns give those
axes in the declared spacecraft frame. Reflections, wrong frame labels and
non-orthogonal matrices fail. A platform roll reference angle is not a
substitute for a measured mounting/alignment transformation.

## Original-product readers

```python
from isce2_s1.attitude import (
    EarthOrientationSeries, load_antenna_mount,
    build_cpod_attitude, build_raw_attitude,
)

eop = EarthOrientationSeries.load(eop_file, max_gap_seconds=172800.)
mount = load_antenna_mount(mount_file, expected_frame="srf")
attitude = build_cpod_attitude(
    cpod_dbl_or_tgz,
    earth_orientation=eop,
    antenna_to_srf=mount,
    max_gap_seconds=2.,
    platform="S1A",
    allow_interpolated=True,
    cancelled=cancelled,
)
matrices, valid = attitude.interpolate(pulse_times_utc)
```

The file-backed `AntennaConfig` exposes these inputs as `attitude_model='cpod'`,
`attitude_file`, `earth_orientation_file`, `antenna_to_body_file`,
`attitude_max_gap_seconds`, `maximum_eop_gap_seconds`, and
`attitude_allow_interpolated`.

For RAW use `attitude_model='raw'` with `attitude_raw_paths`, or call
`build_raw_attitude(raw_paths, earth_orientation=eop,
antenna_to_sarf=mount, max_gap_seconds=..., platform=..., cancelled=...)`.
Supply actual packet files containing the ancillary cycle, including coverage
before/after the focused aperture when needed. The decoder reads metadata
without decompressing IQ.

### CPOD validation

The reader checks satellite identity, declared parameter columns, record
count, start/end dates at their documented second precision, and the declared
step when present. It supports an original DBL file or the DBL member of an
original TGZ, without extracting archive paths onto disk.

Sentinel-1 normal pointing mode 15 is accepted. `r` means a measured sample;
`i` is accepted only when `allow_interpolated=True`; `s` is always excluded.
Rejected knots remain in the time series, so SLERP cannot bridge a known
simulated or degraded interval. Valid exact observations adjacent to a gap
remain usable.

### RAW validation

Only complete consecutive words 23 through 41 form an attitude record. Packet
loss, counter restart, and data-take changes reset an incomplete frame.
Modulo-2^32 packet-counter wrap is supported. Repeated full epochs must agree
byte-for-byte. The ancillary CUC timestamp contains 32 coarse GPS seconds and
24 binary fractional bits. Its fractional unit is **2^-24 seconds**.

AOCS mode 5 and clear roll, pitch and yaw error bits are required. Malformed
quaternion norms, nonfinite values and contradictory duplicate epochs fail.
A wholly missing record can be interpolated only if its physical time gap
fits the caller's limit. A known bad record is never bridged, even if that
limit is large.

## Bounds and evidence

NPZ and CPOD inputs default to 64 MiB uncompressed, with bounded member counts.
CPOD and RAW record counts, RAW packet counts, source-file counts, and ERFA
conversion blocks have explicit limits. The readers and conversion loop
check cancellation. Metadata includes input hashes, accepted/rejected sample
counts, quality policy, frame convention, EOP model and PyERFA version.

`tests/test_attitude.py` includes published ESA quaternion/matrix numbers,
published SOFA/ERFA C2T reference values, independent byte-serialized RAW,
original-format synthetic CPOD, leap/gap/quality cases, cancellation and both
`AntennaConfig` integration routes. Synthetic fixtures establish software
behavior. They do not establish real-scene pointing accuracy or Windows
execution. See the release validation report for separately observed evidence.
