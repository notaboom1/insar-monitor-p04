"""Explicit atmospheric-delay inputs and phase correction for ref*conj(sec).

No model is downloaded and missing observations are not replaced by zeros.
Positive delay is additional ONE-WAY propagation path in metres. A complex
SLC with extra path D has phase -4*pi*D/wavelength, so the atmospheric phase
of reference*conj(secondary) is +4*pi*(D_secondary/lambda_secondary -
D_reference/lambda_reference). This module returns that phase to SUBTRACT.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path

import numpy as np

from .errors import ProcessingError
from .geometry import A, E2, RegularDEM, ecef_to_llh
from .runtime import check_cancelled, sha256_file


POSITIVE_DELAY = 'increased_one_way_path'
_METRES = {'m': 1., 'cm': .01, 'mm': .001}


def _utc_seconds(value, name):
    if isinstance(value, (bool, np.bool_)):
        raise ProcessingError('ATMOSPHERE_TIME', f'{name} must be UTC POSIX seconds or an ISO-8601 time with timezone')
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError as exc:
            raise ProcessingError('ATMOSPHERE_TIME', f'{name} is not a valid ISO-8601 timestamp') from exc
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ProcessingError('ATMOSPHERE_TIME', f'{name} needs an explicit UTC offset or Z')
        value = stamp.timestamp()
    try:
        value = float(value)
    except (TypeError, ValueError) as exc:
        raise ProcessingError('ATMOSPHERE_TIME', f'{name} is not a scalar UTC time') from exc
    if not math.isfinite(value):
        raise ProcessingError('ATMOSPHERE_TIME', f'{name} must be finite')
    return value


def _iso_utc(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace('+00:00', 'Z')


def _scalar(data, name):
    try:
        value = np.asarray(data[name])
        if value.ndim != 0:
            raise ValueError('not scalar')
        return value.item()
    except (KeyError, TypeError, ValueError) as exc:
        raise ProcessingError('ATMOSPHERE_METADATA', f'Atmospheric field {name} must be a scalar') from exc


@dataclass(frozen=True)
class DelaySample:
    delay_m: np.ndarray
    valid: np.ndarray
    metadata: dict


@dataclass(frozen=True)
class AtmosphericCorrection:
    phase: np.ndarray
    valid: np.ndarray
    reference_delay_m: np.ndarray
    secondary_delay_m: np.ndarray
    metadata: dict

    @property
    def phase_to_subtract(self):
        return self.phase


class AtmosphericDelayGrid:
    """A supplied per-epoch regular WGS84 geographic delay raster.

    ``geometry`` must be ``'zenith'`` or ``'slant'``. Zenith rasters are mapped
    to slant using sec(ellipsoidal incidence), an explicit plane-parallel
    approximation. Slant rasters must already correspond to this acquisition's
    look geometry and epoch. ``component`` identifies ``total``, ``dry`` or
    ``wet``; a wet-only raster never claims correction of the dry component.

    ``reference`` is ``absolute`` or ``spatial_anomaly``. Absolute path delays
    cannot be negative; anomalies may be signed and require ``reference_id``
    naming the common spatial gauge. Mixing gauges/components is rejected when
    a pair is formed. This is tropospheric, non-dispersive path delay input;
    an ionospheric phase advance is not accepted as the same convention.
    """
    def __init__(self, latitudes, longitudes, delays, *, epoch_id,
                 measurement_time, valid_from, valid_to, units, geometry,
                 component='total', positive_delay=POSITIVE_DELAY,
                 reference='absolute', reference_id=None, source=None,
                 max_zenith_incidence_deg=80.):
        if units not in _METRES:
            raise ProcessingError('ATMOSPHERE_UNITS', 'Delay units must be explicitly m, cm or mm')
        if geometry not in {'zenith', 'slant'}:
            raise ProcessingError('ATMOSPHERE_GEOMETRY', 'Delay geometry must be zenith or slant')
        if positive_delay != POSITIVE_DELAY:
            raise ProcessingError('ATMOSPHERE_SIGN', 'Positive delay must mean increased_one_way_path; phase/two-way or opposite-sign data must be converted explicitly')
        if component not in {'total', 'dry', 'wet'}:
            raise ProcessingError('ATMOSPHERE_COMPONENT', 'Component must be total, dry or wet')
        if reference not in {'absolute', 'spatial_anomaly'} or (reference == 'spatial_anomaly' and not reference_id):
            raise ProcessingError('ATMOSPHERE_REFERENCE', 'Spatial anomalies need an explicit common reference_id')
        if reference == 'absolute' and reference_id is not None:
            raise ProcessingError('ATMOSPHERE_REFERENCE', 'Absolute delay has no spatial reference_id')
        if not isinstance(epoch_id, str) or not epoch_id.strip():
            raise ProcessingError('ATMOSPHERE_EPOCH', 'A non-empty acquisition epoch_id is required')
        self.measurement_time = _utc_seconds(measurement_time, 'measurement_time')
        self.valid_from = _utc_seconds(valid_from, 'valid_from')
        self.valid_to = _utc_seconds(valid_to, 'valid_to')
        if not self.valid_from <= self.measurement_time <= self.valid_to:
            raise ProcessingError('ATMOSPHERE_TIME', 'Measurement time must lie in its declared validity interval')
        if (not np.isfinite(max_zenith_incidence_deg) or
                not 0 < max_zenith_incidence_deg < 90):
            raise ProcessingError('ATMOSPHERE_INCIDENCE', 'The zenith mapping incidence limit must be between 0 and 90 degrees')
        if np.iscomplexobj(delays):
            raise ProcessingError('ATMOSPHERE_FORMAT', 'Atmospheric delay values must be real')
        values = np.asarray(delays, dtype=float)*_METRES[units]
        if np.isinf(values).any():
            raise ProcessingError('ATMOSPHERE_FORMAT', 'Delay NoData must be NaN, not infinity')
        if reference == 'absolute' and np.any(values[np.isfinite(values)] < 0):
            raise ProcessingError('ATMOSPHERE_NEGATIVE', 'Absolute additional propagation path cannot be negative')
        try:
            # Reuse the already validated, immutable regular-grid interpolation
            # implementation; these values remain delays, never DEM heights.
            self._field = RegularDEM(latitudes, longitudes, values)
        except ProcessingError as exc:
            raise ProcessingError('ATMOSPHERE_GRID', str(exc)) from exc
        self.epoch_id = epoch_id
        self.units = 'm'
        self.input_units = units
        self.geometry = geometry
        self.component = component
        self.positive_delay = positive_delay
        self.reference = reference
        self.reference_id = reference_id
        self.source = dict(source) if isinstance(source, dict) else {'description': str(source)} if source is not None else {'description': 'caller-supplied in-memory field'}
        self.max_zenith_incidence_deg = float(max_zenith_incidence_deg)

    @property
    def latitudes(self):
        return self._field.latitudes

    @property
    def longitudes(self):
        return self._field.longitudes

    @property
    def delays_m(self):
        return self._field.heights

    @property
    def metadata(self):
        return {'epoch_id': self.epoch_id, 'measurement_time': _iso_utc(self.measurement_time),
                'valid_from': _iso_utc(self.valid_from), 'valid_to': _iso_utc(self.valid_to),
                'units': 'm', 'input_units': self.input_units, 'geometry': self.geometry,
                'component': self.component, 'positive_delay': self.positive_delay,
                'reference': self.reference, 'reference_id': self.reference_id,
                'grid_crs': 'EPSG:4326', 'grid_coordinates': 'pixel centres, degrees',
                'shape': list(self.delays_m.shape),
                'mapping': ('sec(ellipsoidal incidence); plane-parallel approximation'
                            if self.geometry == 'zenith' else 'supplied slant path for declared epoch'),
                'max_zenith_incidence_deg': self.max_zenith_incidence_deg,
                'source': dict(self.source)}

    @classmethod
    def load(cls, path, *, cancelled=None):
        """Load an explicit NPZ field or a JSON header referencing NPY arrays.

        Required fields: latitudes, longitudes, delays, epoch_id,
        measurement_time, valid_from, valid_to, units, geometry, component,
        positive_delay. JSON array values may be inline numeric arrays or a
        relative path to one NPY file; pickle and object arrays are not read.
        NPZ scalar timestamps are UTC POSIX seconds or ISO-8601 strings with Z
        or a UTC offset. Unknown provider-specific raster formats are rejected.
        Source SHA-256 values are retained for the manifest.
        """
        check_cancelled(cancelled)
        path = Path(path).resolve()
        required = {'latitudes', 'longitudes', 'delays', 'epoch_id', 'measurement_time',
                    'valid_from', 'valid_to', 'units', 'geometry', 'component', 'positive_delay'}
        keys = required-{'latitudes', 'longitudes', 'delays'}
        optional = {'reference', 'reference_id', 'max_zenith_incidence_deg'}
        files = [path]
        try:
            if path.suffix.lower() == '.npz':
                with np.load(path, allow_pickle=False) as data:
                    if not required.issubset(data.files):
                        raise ProcessingError('ATMOSPHERE_METADATA', 'Atmospheric NPZ is missing: '+', '.join(sorted(required-set(data.files))))
                    arrays = [data[name] for name in ('latitudes', 'longitudes', 'delays')]
                    kwargs = {name: _scalar(data, name) for name in keys | (optional & set(data.files))}
            elif path.suffix.lower() == '.json':
                data = json.loads(path.read_text(encoding='utf-8'))
                if not isinstance(data, dict) or not required.issubset(data):
                    raise ProcessingError('ATMOSPHERE_METADATA', 'Atmospheric JSON is missing required fields')
                arrays = []
                for name in ('latitudes', 'longitudes', 'delays'):
                    check_cancelled(cancelled)
                    value = data[name]
                    if isinstance(value, str):
                        child = (path.parent/value).resolve()
                        if child.suffix.lower() != '.npy':
                            raise ProcessingError('ATMOSPHERE_FORMAT', 'JSON array paths must name NPY files')
                        value = np.load(child, allow_pickle=False)
                        files.append(child)
                    arrays.append(value)
                kwargs = {name: data[name] for name in keys | (optional & set(data))}
            else:
                raise ProcessingError('ATMOSPHERE_FORMAT', 'Use an explicit atmospheric NPZ or JSON+NPY field')
        except ProcessingError:
            raise
        except (OSError, ValueError, TypeError) as exc:
            raise ProcessingError('ATMOSPHERE_READ', f'Cannot read atmospheric field: {exc}') from exc
        check_cancelled(cancelled)
        source = {'files': [{'path': str(item), 'sha256': sha256_file(item, cancelled=cancelled)} for item in files]}
        return cls(*arrays, source=source, **kwargs)

    def sample_slant(self, lat, lon, *, times, incidence_angle=None,
                     expected_epoch=None, chunk_size=65536, cancelled=None):
        """Sample delay; missing grid/time/incidence coverage returns NaN/False.

        Temporal validity is a supplied applicability interval, not an implicit
        temporal interpolation or a claim that weather remained constant.
        ``expected_epoch`` validates that a slant or zenith grid was associated
        with the correct acquisition by the caller.
        """
        check_cancelled(cancelled)
        if expected_epoch is not None and str(expected_epoch) != self.epoch_id:
            raise ProcessingError('ATMOSPHERE_EPOCH', f'Expected atmospheric epoch {expected_epoch}, got {self.epoch_id}')
        if isinstance(chunk_size, bool) or not isinstance(chunk_size, (int, np.integer)) or chunk_size < 1:
            raise ProcessingError('ATMOSPHERE_CHUNK', 'chunk_size must be a positive integer')
        if self.geometry == 'zenith' and incidence_angle is None:
            raise ProcessingError('ATMOSPHERE_INCIDENCE', 'Zenith delay mapping requires ellipsoidal incidence in degrees')
        try:
            arrays = np.broadcast_arrays(np.asarray(lat, float), np.asarray(lon, float),
                                         np.asarray(times, float),
                                         np.asarray(0. if incidence_angle is None else incidence_angle, float))
        except ValueError as exc:
            raise ProcessingError('ATMOSPHERE_SHAPE', 'Atmospheric query shapes are incompatible') from exc
        shape = arrays[0].shape
        latitude, longitude, time, incidence = [array.reshape(-1) for array in arrays]
        delay = np.full(time.size, np.nan, dtype=np.float64)
        valid = np.zeros(time.size, dtype=bool)
        for start in range(0, time.size, chunk_size):
            check_cancelled(cancelled)
            stop = min(start+chunk_size, time.size)
            block = self._field.sample(latitude[start:stop], longitude[start:stop])
            good = (np.isfinite(block) & np.isfinite(time[start:stop]) &
                    (time[start:stop] >= self.valid_from) & (time[start:stop] <= self.valid_to))
            if self.geometry == 'zenith':
                inc = incidence[start:stop]
                good &= np.isfinite(inc) & (inc >= 0) & (inc <= self.max_zenith_incidence_deg)
                with np.errstate(invalid='ignore', divide='ignore'):
                    block = block/np.cos(np.deg2rad(inc))
            delay[start:stop] = np.where(good, block, np.nan)
            valid[start:stop] = good
        return DelaySample(delay.reshape(shape), valid.reshape(shape), self.metadata)


def pair_atmospheric_phase(reference, secondary, latitude, longitude, *,
                           reference_times, secondary_times,
                           reference_incidence=None, secondary_incidence=None,
                           wavelength_reference, wavelength_secondary=None,
                           reference_epoch=None, secondary_epoch=None,
                           chunk_size=65536, cancelled=None):
    """Return atmospheric phase to subtract from reference*conj(secondary).

    Supply both epoch fields explicitly. A missing field, a component mismatch,
    or incompatible spatial anomaly gauges raises instead of silently applying
    a partial or fabricated correction. No spatial-reference phase subtraction
    is done here; the host may subsequently apply its declared InSAR gauge.
    """
    check_cancelled(cancelled)
    if not isinstance(reference, AtmosphericDelayGrid) or not isinstance(secondary, AtmosphericDelayGrid):
        raise ProcessingError('ATMOSPHERE_MISSING', 'Both acquisitions need explicit AtmosphericDelayGrid inputs')
    if (reference.component != secondary.component or reference.reference != secondary.reference or
            reference.reference_id != secondary.reference_id):
        raise ProcessingError('ATMOSPHERE_PAIR', 'Atmospheric pair inputs must share component and spatial reference convention')
    if wavelength_secondary is None:
        wavelength_secondary = wavelength_reference
    wavelengths = np.asarray([wavelength_reference, wavelength_secondary], dtype=float)
    if wavelengths.shape != (2,) or not np.isfinite(wavelengths).all() or np.any(wavelengths <= 0):
        raise ProcessingError('ATMOSPHERE_WAVELENGTH', 'Both wavelengths must be positive finite metres')
    a = reference.sample_slant(latitude, longitude, times=reference_times,
        incidence_angle=reference_incidence, expected_epoch=reference_epoch,
        chunk_size=chunk_size, cancelled=cancelled)
    b = secondary.sample_slant(latitude, longitude, times=secondary_times,
        incidence_angle=secondary_incidence, expected_epoch=secondary_epoch,
        chunk_size=chunk_size, cancelled=cancelled)
    try:
        da, db, va, vb = np.broadcast_arrays(a.delay_m, b.delay_m, a.valid, b.valid)
    except ValueError as exc:
        raise ProcessingError('ATMOSPHERE_SHAPE', 'Acquisition atmospheric query shapes are incompatible') from exc
    valid = va & vb
    phase = np.where(valid, 4*np.pi*(db/wavelengths[1]-da/wavelengths[0]), np.nan)
    metadata = {'applied': True, 'quantity': 'phase_to_subtract_radians',
                'formula': '4*pi*(D_secondary/lambda_secondary - D_reference/lambda_reference)',
                'interferogram_convention': 'reference * conjugate(secondary)',
                'positive_delay': POSITIVE_DELAY, 'component': reference.component,
                'coverage': {'valid': int(valid.sum()), 'total': int(valid.size)},
                'reference': a.metadata, 'secondary': b.metadata,
                'temporal_model': 'each supplied epoch field within its declared validity; no implicit time interpolation',
                'unmodelled_components': ([] if reference.component == 'total' else
                    ['dry' if reference.component == 'wet' else 'wet'])+['ionosphere'],
                'scientific_acceptance': False}
    check_cancelled(cancelled)
    return AtmosphericCorrection(phase, valid, np.where(valid, da, np.nan),
                                 np.where(valid, db, np.nan), metadata)


def correct_interferogram(interferogram, correction, *, valid=None):
    """Apply a supplied pair correction, retaining unsupported pixels as NaN."""
    data = np.asarray(interferogram)
    if not np.iscomplexobj(data) or not isinstance(correction, AtmosphericCorrection):
        raise ProcessingError('ATMOSPHERE_CORRECTION', 'Expected complex interferogram and AtmosphericCorrection')
    try:
        mask = np.broadcast_to(correction.valid, data.shape) & np.isfinite(data)
        if valid is not None:
            mask &= np.broadcast_to(np.asarray(valid, dtype=bool), data.shape)
        phase = np.broadcast_to(correction.phase, data.shape)
    except ValueError as exc:
        raise ProcessingError('ATMOSPHERE_SHAPE', 'Interferogram and correction shapes are incompatible') from exc
    output = np.full(data.shape, np.nan+1j*np.nan, dtype=data.dtype)
    output[mask] = data[mask]*np.exp(-1j*phase[mask])
    return output, mask


@dataclass(frozen=True)
class WeatherDelaySample:
    delay_m: np.ndarray
    dry_delay_m: np.ndarray
    wet_delay_m: np.ndarray
    valid: np.ndarray
    metadata: dict


class AtmosphericWeatherVolume:
    """Supplied weather fields for an epoch on an ellipsoidal-height volume.

    Arrays have shape (height, latitude, longitude), heights are geometric WGS84
    ellipsoidal metres and pressure is TOTAL pressure. Refractivity follows
    ITU-R P.453-14 equation 2: N_dry=77.6*(P-e)/T and
    N_wet=72*e/T + 3.75e5*e/T**2, with hPa and kelvin.

    ``top_tail_dry_m`` and ``top_tail_wet_m`` are explicitly supplied zenith
    additional paths ABOVE the highest level. They are mapped at the top-ray
    incidence using the stated plane-parallel approximation. Passing zero is
    an explicit truncation assumption, never an automatically invented weather
    observation. No pressure-level/geopotential-height conversion is guessed.
    """
    def __init__(self, heights, latitudes, longitudes, pressure, temperature,
                 vapour_pressure, *, epoch_id, measurement_time, valid_from,
                 valid_to, pressure_units, temperature_units,
                 vapour_pressure_units, height_reference,
                 top_tail_dry_m, top_tail_wet_m, source=None):
        check_units = {'hPa': 1., 'Pa': .01}
        if pressure_units not in check_units or vapour_pressure_units not in check_units or temperature_units != 'K':
            raise ProcessingError('WEATHER_UNITS', 'Pressure and vapour pressure must declare hPa or Pa, temperature K')
        if height_reference != 'ELLIPSOIDAL_H':
            raise ProcessingError('WEATHER_HEIGHT', 'Weather levels must be geometric WGS84 ellipsoidal metres')
        if not isinstance(epoch_id, str) or not epoch_id.strip():
            raise ProcessingError('WEATHER_EPOCH', 'Weather volume requires an acquisition epoch_id')
        tails = np.asarray([top_tail_dry_m, top_tail_wet_m], dtype=float)
        if tails.shape != (2,) or not np.isfinite(tails).all() or np.any(tails < 0):
            raise ProcessingError('WEATHER_TOP_TAIL', 'Explicit finite nonnegative dry and wet zenith delay above the model top is required')
        if any(np.iscomplexobj(item) for item in (heights, latitudes, longitudes, pressure, temperature, vapour_pressure)):
            raise ProcessingError('WEATHER_FORMAT', 'Weather fields and coordinates must be real')
        levels = np.asarray(heights, dtype=float)
        lat, lon = np.asarray(latitudes, dtype=float), np.asarray(longitudes, dtype=float)
        if levels.ndim != 1 or levels.size < 2 or not np.isfinite(levels).all():
            raise ProcessingError('WEATHER_HEIGHT', 'At least two finite height levels are required')
        if lat.ndim != 1 or lon.ndim != 1:
            raise ProcessingError('WEATHER_GRID', 'Weather horizontal coordinates must be 1D regular WGS84 vectors')
        shape = (levels.size, lat.size, lon.size)
        p, t, e = (np.asarray(item, dtype=float) for item in (pressure, temperature, vapour_pressure))
        if any(item.shape != shape for item in (p, t, e)):
            raise ProcessingError('WEATHER_SHAPE', 'Weather arrays need shape (height, latitude, longitude)')
        p = p*check_units[pressure_units]
        e = e*check_units[vapour_pressure_units]
        if np.isinf(p).any() or np.isinf(t).any() or np.isinf(e).any():
            raise ProcessingError('WEATHER_FORMAT', 'Weather NoData must be NaN, not infinity')
        physical = np.isfinite(p) & np.isfinite(t) & np.isfinite(e)
        if np.any(physical & ((p < 0.) | (t <= 0.) | (e < 0.) | (e > p))):
            raise ProcessingError('WEATHER_PHYSICS', 'Require total pressure >= vapour pressure >= 0 and temperature > 0 K')
        with np.errstate(divide='ignore', invalid='ignore'):
            dry = np.where(physical, 77.6*(p-e)/t, np.nan)
            wet = np.where(physical, 72.*e/t+375000.*e/t**2, np.nan)
        try:
            horizontal = RegularDEM(lat, lon, np.zeros((lat.size, lon.size)))
        except ProcessingError as exc:
            raise ProcessingError('WEATHER_GRID', str(exc)) from exc
        if levels[1] < levels[0]:
            levels, dry, wet = levels[::-1], dry[::-1], wet[::-1]
        if not np.all(np.diff(levels) > 0.):
            raise ProcessingError('WEATHER_HEIGHT', 'Weather heights must be strictly monotonic')
        if lat[1] < lat[0]:
            dry, wet = dry[:, ::-1], wet[:, ::-1]
        if lon[1] < lon[0]:
            dry, wet = dry[:, :, ::-1], wet[:, :, ::-1]
        self.heights = np.array(levels, copy=True)
        self.latitudes, self.longitudes = horizontal.latitudes, horizontal.longitudes
        self.dry_refractivity = np.array(dry, copy=True)
        self.wet_refractivity = np.array(wet, copy=True)
        for item in (self.heights, self.dry_refractivity, self.wet_refractivity):
            item.setflags(write=False)
        self.epoch_id = epoch_id
        self.measurement_time = _utc_seconds(measurement_time, 'measurement_time')
        self.valid_from, self.valid_to = _utc_seconds(valid_from, 'valid_from'), _utc_seconds(valid_to, 'valid_to')
        if not self.valid_from <= self.measurement_time <= self.valid_to:
            raise ProcessingError('WEATHER_TIME', 'Weather measurement time must lie in its declared interval')
        self.top_tail_dry_m, self.top_tail_wet_m = map(float, tails)
        self.source = dict(source) if isinstance(source, dict) else {'description': str(source)} if source is not None else {'description': 'caller-supplied weather volume'}

    @property
    def metadata(self):
        return {'epoch_id': self.epoch_id, 'measurement_time': _iso_utc(self.measurement_time),
                'valid_from': _iso_utc(self.valid_from), 'valid_to': _iso_utc(self.valid_to),
                'refractivity': 'ITU-R P.453-14 equation 2; dry pressure = total pressure - vapour pressure',
                'ray_model': 'straight ECEF ray, trilinear refractivity, trapezoid path integration',
                'height_reference': 'ELLIPSOIDAL_H',
                'model_height_min_m': float(self.heights[0]), 'model_height_max_m': float(self.heights[-1]),
                'top_tail_dry_zenith_m': self.top_tail_dry_m,
                'top_tail_wet_zenith_m': self.top_tail_wet_m,
                'top_tail_mapping': 'caller-supplied zenith residual mapped with sec(ellipsoidal incidence at model top)',
                'top_tail_zero_is_explicit_truncation': self.top_tail_dry_m == 0. or self.top_tail_wet_m == 0.,
                'unmodelled': ['ray bending', 'ionosphere', 'unsupplied temporal variation'],
                'source': dict(self.source), 'scientific_acceptance': False}

    @classmethod
    def load(cls, path, *, cancelled=None):
        """Load the documented provider-neutral NPZ weather-volume schema."""
        check_cancelled(cancelled)
        path = Path(path).resolve()
        arrays = ('heights', 'latitudes', 'longitudes', 'pressure', 'temperature', 'vapour_pressure')
        scalar = {'epoch_id', 'measurement_time', 'valid_from', 'valid_to', 'pressure_units',
                  'temperature_units', 'vapour_pressure_units', 'height_reference',
                  'top_tail_dry_m', 'top_tail_wet_m'}
        if path.suffix.lower() != '.npz':
            raise ProcessingError('WEATHER_FORMAT', 'Weather input requires the documented NPZ schema')
        try:
            with np.load(path, allow_pickle=False) as data:
                if not set(arrays).union(scalar).issubset(data.files):
                    raise ProcessingError('WEATHER_METADATA', 'Weather NPZ lacks required coordinate, unit, time or top-tail fields')
                values = [data[name] for name in arrays]
                kwargs = {name: _scalar(data, name) for name in scalar}
        except ProcessingError:
            raise
        except (OSError, ValueError, TypeError) as exc:
            raise ProcessingError('WEATHER_READ', f'Cannot read weather volume: {exc}') from exc
        source = {'files': [{'path': str(path), 'sha256': sha256_file(path, cancelled=cancelled)}]}
        return cls(*values, source=source, **kwargs)

    def _sample(self, lat, lon, height):
        """Trilinear N, requiring all eight finite supporting model nodes."""
        dy, dx = self.latitudes[1]-self.latitudes[0], self.longitudes[1]-self.longitudes[0]
        yy, xx = (lat-self.latitudes[0])/dy, (lon-self.longitudes[0])/dx
        good = (np.isfinite(yy) & np.isfinite(xx) & np.isfinite(height) &
                (yy >= -1e-9) & (yy <= self.latitudes.size-1+1e-9) &
                (xx >= -1e-9) & (xx <= self.longitudes.size-1+1e-9) &
                (height >= self.heights[0]-1e-4) & (height <= self.heights[-1]+1e-4))
        yy = np.clip(np.where(good, yy, 0.), 0., self.latitudes.size-1)
        xx = np.clip(np.where(good, xx, 0.), 0., self.longitudes.size-1)
        zz = np.clip(np.where(good, height, self.heights[0]), self.heights[0], self.heights[-1])
        i = np.clip(np.floor(yy).astype(np.int64), 0, self.latitudes.size-2)
        j = np.clip(np.floor(xx).astype(np.int64), 0, self.longitudes.size-2)
        k = np.clip(np.searchsorted(self.heights, zz)-1, 0, self.heights.size-2)
        fy, fx = yy-i, xx-j
        fz = (zz-self.heights[k])/(self.heights[k+1]-self.heights[k])
        dry, wet = np.zeros(yy.shape), np.zeros(yy.shape)
        for dk in (0, 1):
            for di in (0, 1):
                for dj in (0, 1):
                    weight = (fz if dk else 1-fz)*(fy if di else 1-fy)*(fx if dj else 1-fx)
                    nd, nw = self.dry_refractivity[k+dk, i+di, j+dj], self.wet_refractivity[k+dk, i+di, j+dj]
                    good &= np.isfinite(nd) & np.isfinite(nw)
                    dry += weight*nd
                    wet += weight*nw
        return np.where(good, dry, np.nan), np.where(good, wet, np.nan), good

    def integrate_slant(self, ground_xyz, satellite_xyz, *, times, expected_epoch=None,
                        step_m=100., max_samples_per_ray=2048, chunk_size=1024,
                        cancelled=None):
        """Integrate 1e-6*N ds, returning NaN for incomplete model paths.

        ``step_m`` caps slant step. Steps are also capped to half the smallest
        vertical layer interval and half a horizontal grid cell projected onto
        the ray. Work is bounded by ``max_samples_per_ray`` and ``chunk_size``;
        cancellation is checked in each numerical block. This is a geometric
        straight-ray model, not a solution of atmospheric ray bending.
        """
        check_cancelled(cancelled)
        if expected_epoch is not None and str(expected_epoch) != self.epoch_id:
            raise ProcessingError('WEATHER_EPOCH', 'Weather volume belongs to a different acquisition')
        if not np.isfinite(step_m) or step_m <= 0:
            raise ProcessingError('WEATHER_STEP', 'step_m must be finite and positive')
        for name, item in (('max_samples_per_ray', max_samples_per_ray), ('chunk_size', chunk_size)):
            if isinstance(item, (bool, np.bool_)) or not isinstance(item, (int, np.integer)) or item < 1:
                raise ProcessingError('WEATHER_BUDGET', name+' must be a positive integer')
        p, s = np.asarray(ground_xyz, float), np.asarray(satellite_xyz, float)
        if p.ndim < 1 or s.ndim < 1 or p.shape[-1] != 3 or s.shape[-1] != 3:
            raise ProcessingError('WEATHER_SHAPE', 'Ground and satellite ECEF arrays need last dimension 3')
        try:
            shape = np.broadcast_shapes(p.shape[:-1], s.shape[:-1], np.shape(times))
            p = np.broadcast_to(p, shape+(3,)).reshape(-1, 3)
            s = np.broadcast_to(s, shape+(3,)).reshape(-1, 3)
            time = np.broadcast_to(np.asarray(times, float), shape).reshape(-1)
        except ValueError as exc:
            raise ProcessingError('WEATHER_SHAPE', 'Weather ray query shapes are incompatible') from exc
        result_dry = np.full(time.size, np.nan)
        result_wet = np.full(time.size, np.nan)
        valid = np.zeros(time.size, dtype=bool)
        count = {'invalid_geometry_or_time': 0, 'missing_model': 0, 'sample_limit': 0}
        for start in range(0, time.size, chunk_size):
            check_cancelled(cancelled)
            stop = min(start+chunk_size, time.size)
            ground, satellite, tt = p[start:stop], s[start:stop], time[start:stop]
            lat, lon, height = ecef_to_llh(ground)
            satellite_height = ecef_to_llh(satellite)[2]
            ray = satellite-ground
            length = np.linalg.norm(ray, axis=-1)
            with np.errstate(divide='ignore', invalid='ignore'):
                ray /= length[:, None]
            phi, lam = np.deg2rad(lat), np.deg2rad(lon)
            up = np.stack((np.cos(phi)*np.cos(lam), np.cos(phi)*np.sin(lam), np.sin(phi)), axis=-1)
            cosine = np.sum(up*ray, axis=-1)
            sine = np.sqrt(np.maximum(0., 1-np.clip(cosine, -1., 1.)**2))
            good = (np.isfinite(ground).all(axis=-1) & np.isfinite(satellite).all(axis=-1) &
                    np.isfinite(tt) & (tt >= self.valid_from) & (tt <= self.valid_to) &
                    (length > 0) & (cosine > 0) & (height >= self.heights[0]-1e-4) &
                    (height < self.heights[-1]) & (satellite_height > self.heights[-1]))
            count['invalid_geometry_or_time'] += int((~good).sum())
            nd, nw, supported = self._sample(lat, lon, height)
            count['missing_model'] += int((good & ~supported).sum())
            good &= supported
            indices = np.flatnonzero(good)
            if not indices.size:
                continue
            # Find each straight ray's exact intersection with the highest
            # ellipsoidal model-height surface, without a flat-Earth shortcut.
            low, high = np.zeros(indices.size), length[indices].copy()
            for _ in range(40):
                check_cancelled(cancelled)
                middle = .5*(low+high)
                h = ecef_to_llh(ground[indices]+middle[:, None]*ray[indices])[2]
                below = h < self.heights[-1]
                low = np.where(below, middle, low)
                high = np.where(below, high, middle)
            end = np.zeros(tt.size)
            end[indices] = .5*(low+high)
            top_xyz = ground[indices]+end[indices, None]*ray[indices]
            top_lat, top_lon, _ = ecef_to_llh(top_xyz)
            top_phi, top_lam = np.deg2rad(top_lat), np.deg2rad(top_lon)
            top_up = np.stack((np.cos(top_phi)*np.cos(top_lam), np.cos(top_phi)*np.sin(top_lam), np.sin(top_phi)), axis=-1)
            top_cosine = np.sum(top_up*ray[indices], axis=-1)
            tail_factor = np.zeros(tt.size)
            tail_factor[indices] = 1/top_cosine
            radius = A/np.sqrt(1-E2*np.sin(phi)**2)
            meridian = A*(1-E2)/(1-E2*np.sin(phi)**2)**1.5
            horizontal_spacing = np.minimum((meridian+height)*(self.latitudes[1]-self.latitudes[0]),
                (radius+height)*np.abs(np.cos(phi))*(self.longitudes[1]-self.longitudes[0]))*np.pi/180
            with np.errstate(divide='ignore', invalid='ignore'):
                step = np.minimum(float(step_m), .5*horizontal_spacing/np.maximum(sine, 1e-8))
                # Height increases no faster than slant distance, so half the
                # narrowest vertical interval is a conservative vertical cap.
                step = np.minimum(step, .5*float(np.min(np.diff(self.heights))))
            position, dry, wet = np.zeros(tt.size), np.zeros(tt.size), np.zeros(tt.size)
            active = good.copy()
            for _ in range(max_samples_per_ray):
                if not active.any():
                    break
                check_cancelled(cancelled)
                q = np.flatnonzero(active)
                advance = np.minimum(step[q], end[q]-position[q])
                position[q] += advance
                qlat, qlon, qheight = ecef_to_llh(ground[q]+position[q, None]*ray[q])
                next_dry, next_wet, support = self._sample(qlat, qlon, qheight)
                failed = q[~support]
                count['missing_model'] += int(failed.size)
                good[failed] = active[failed] = False
                dry[q] += 1e-6*.5*(nd[q]+next_dry)*advance
                wet[q] += 1e-6*.5*(nw[q]+next_wet)*advance
                nd[q], nw[q] = next_dry, next_wet
                active[q[position[q] >= end[q]-1e-7]] = False
            count['sample_limit'] += int(active.sum())
            good &= ~active
            result_dry[start:stop] = np.where(good, dry+self.top_tail_dry_m*tail_factor, np.nan)
            result_wet[start:stop] = np.where(good, wet+self.top_tail_wet_m*tail_factor, np.nan)
            valid[start:stop] = good
        metadata = dict(self.metadata, coverage=dict(count, valid=int(valid.sum()), total=int(valid.size)),
                        max_slant_step_m=float(step_m), max_samples_per_ray=int(max_samples_per_ray))
        return WeatherDelaySample((result_dry+result_wet).reshape(shape), result_dry.reshape(shape),
                                  result_wet.reshape(shape), valid.reshape(shape), metadata)
