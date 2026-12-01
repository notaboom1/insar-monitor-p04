# SAFE input boundary

The reader handles an unpacked Sentinel-1 focused **IW SLC** SAFE, selecting one
subswath and polarization per call. Supported mission metadata are S1A/S1B/S1C/S1D.
It is deliberately separate from acquisition, radiometric calibration, and any
provider authentication. A selected ZIP can be staged with `stage_safe_zip`.

## Implemented

- Namespace-aware-by-local-name XML lookup with explicit required fields and list
  count checks. DTD/entity declarations and non-UTF-8 XML are rejected.
- Manifest relative orbit and pass direction, compared with annotation pass.
- Required positive `adsHeader/absoluteOrbitNumber` retained independently of
  scene/slice start time. Different slice timestamps, including a UTC midnight
  crossing, do not establish different repeat-pass acquisitions.
- Per-burst azimuth UTC, sampling intervals, inclusive first/last valid samples,
  Doppler centroid and FM polynomial records selected by nearest burst midpoint.
  Polynomial variable is two-way slant range time minus `t0`, in seconds.
- Modern `azimuthFmRatePolynomial` and older `c0/c1/c2` representations.
- Annotation ECEF orbit vectors; optional POEORB or RESORB EOF replacement with
  satellite identity, units and interpolation-coverage checks.
- Bounded row reads of uncompressed strip TIFFs, including Sentinel complex int16
  (`SampleFormat=5`, `BitsPerSample=32`), complex float32/float64, both byte orders,
  and TIFF/BigTIFF container parsing through `tifffile`.
- Valid zero-valued samples stay valid. Invalid support and nonfinite complex
  values have a separate Boolean mask and are set to zero in returned arrays.
- ZIP preflight rejects traversal, symlinks/special files, alternate data streams,
  reserved Windows path names, case-insensitive duplicate paths, byte/file-count
  overruns and encrypted entries. Extraction creates a new directory only.

## Explicit rejection and limits

GRD, RAW, EW, wave mode, compressed/tiled TIFF and IPF 2.36 without antenna phase
correction are not processed. An IPF 2.36 product raises `AUX_CAL_REQUIRED`; this
port does not silently omit its required AUX_CAL operation. A SAFE with ambiguous
selected annotation, absent orbit metadata or an out-of-coverage EOF fails.

Each read selects one SAFE slice. It does not merge multiple slices into an epoch,
discover other subswaths, acquire data, or claim radiometric calibration. A missing
processing version remains `None` in metadata; the host's data admission policy
must decide whether provenance is adequate. Annotation or restituted orbit source
is preserved in output metadata and is not relabeled as precise.

Parsing S1A/S1B/S1C/S1D metadata does not itself admit mixed-satellite processing.
The host's pair-admission rules must compare mission, relative orbit, direction,
subswath and polarization; absolute orbit numbers are satellite-specific and
should be used together with mission identity to reject same-pass slices.

The included generated fixtures are **synthetic tests**, with an illustrative
circular ECEF trajectory. They establish parser and byte-decoding behavior, not
compatibility with every provider SAFE or accuracy on real Sentinel-1 data.

## Provenance

Metadata conventions were checked against ISCE2 2.6.5:

https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/components/isceobj/Sensor/TOPS/Sentinel1.py

The SAFE reader itself is new Python code and does not import ISCE's component
framework or copy its sensor class. The native orbit implementation is documented
separately in the package's third-party provenance.

## DEM raster decoding boundary

The DEM reader accepts regular WGS84 geographic NPZ grids and axis-aligned
EPSG:4326 GeoTIFF with an explicit ellipsoidal-height declaration. Uncompressed
GeoTIFF is supported by the bundled TIFF reader. A compressed GeoTIFF is
accepted only when that reader already has its required codec. No codec or
external application is downloaded during processing. Missing codec support
raises `DEM_CODEC_UNAVAILABLE`; other TIFF sample-decoding failures raise
`DEM_TIFF_DECODE`. An uncompressed GeoTIFF or the documented NPZ representation
can be supplied without adding runtime programs. This DEM boundary is separate
from the stricter uncompressed-strip requirement for Sentinel SLC measurements.
