"""Measured Sentinel-1 antenna patterns, attitude and bounded illumination.

The antenna frame is right handed: +x is positive azimuth, +y is positive
elevation, +z is mechanical boresight. Rotations map this frame into ECEF.
No quaternion frame, beam-address angle, calibration interval or unity pattern
is inferred. AUX_CAL EAP complex numbers are *not* voltage samples: their
magnitude is square rooted while their phase is retained (DAD 2.5, 9.5.1).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET
import hashlib
import json
import math

import numpy as np
from scipy.spatial.transform import Rotation

from .errors import ProcessingError
from .geometry import ecef_to_llh
from .runtime import check_cancelled, sha256_file


def _source(value):
    if not isinstance(value, str) or not value.strip():
        raise ProcessingError('ANTENNA_PROVENANCE', 'A nonempty physical-input provenance is required')
    return value.strip()


def _array(value, *, complex_value=False):
    a = np.array(value, dtype=np.complex128 if complex_value else np.float64, copy=True)
    if not np.all(np.isfinite(a)):
        raise ProcessingError('ANTENNA_VALUES', 'Antenna and attitude inputs must be finite')
    a.setflags(write=False)
    return a


def _axis(value, name):
    a = _array(value)
    if a.ndim != 1 or len(a) < 2 or np.any(np.diff(a) <= 0):
        raise ProcessingError('ANTENNA_AXIS', name + ' must be an increasing vector of at least two values')
    return a


def _interval(start, stop):
    if not all(np.isfinite(x) for x in (start, stop)) or stop <= start:
        raise ProcessingError('ANTENNA_VALIDITY', 'Explicit increasing UTC POSIX validity endpoints are required')
    return float(start), float(stop)


def _hash_arrays(*arrays):
    digest = hashlib.sha256()
    for a in arrays:
        a = np.asarray(a)
        digest.update(str(a.shape).encode('ascii')); digest.update(a.dtype.str.encode('ascii'))
        digest.update(np.ascontiguousarray(a).tobytes())
    return digest.hexdigest()


def _xml(path, expected_root, *, cancelled=None, maximum_bytes=64 * 1024**2):
    path = Path(path)
    if path.is_dir():
        candidates = sorted((path / 'data').glob('*.xml'))
        if len(candidates) != 1:
            raise ProcessingError('ANTENNA_AUX_LAYOUT', 'Expected exactly one auxiliary XML under data/')
        path = candidates[0]
    check_cancelled(cancelled)
    try:
        if path.stat().st_size > maximum_bytes:
            raise ProcessingError('ANTENNA_RESOURCE_LIMIT', 'Auxiliary XML exceeds the configured size limit')
        data = path.read_bytes()
        if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
            raise ProcessingError('ANTENNA_AUX_XML', 'XML entity declarations are not supported')
        root = ET.fromstring(data)
    except (OSError, ET.ParseError) as exc:
        raise ProcessingError('ANTENNA_AUX_XML', 'Cannot read antenna auxiliary XML: ' + str(exc)) from exc
    for node in root.iter():
        node.tag = node.tag.rsplit('}', 1)[-1]
    if root.tag != expected_root:
        raise ProcessingError('ANTENNA_AUX_TYPE', 'Expected ' + expected_root + ', found ' + root.tag)
    check_cancelled(cancelled)
    return root, path.resolve(), hashlib.sha256(data).hexdigest()


def _text(node, path):
    found = node.findall(path)
    if len(found) != 1 or found[0].text is None:
        raise ProcessingError('ANTENNA_AUX_FIELD', 'Missing or duplicated auxiliary field: ' + path)
    return found[0].text.strip()


def _number(node, path):
    try:
        value = float(_text(node, path))
    except ValueError as exc:
        raise ProcessingError('ANTENNA_AUX_FIELD', 'Nonnumeric auxiliary field: ' + path) from exc
    if not np.isfinite(value):
        raise ProcessingError('ANTENNA_AUX_FIELD', 'Nonfinite auxiliary field: ' + path)
    return value


def _xml_vector(node, path, *, complex_value=False):
    matches = node.findall(path)
    if len(matches) != 1:
        raise ProcessingError('ANTENNA_AUX_FIELD', 'Missing or duplicated vector: ' + path)
    field = matches[0]
    try:
        count = int(field.attrib['count'])
        values = np.array([float(v) for v in (field.text or '').split()], dtype=np.float64)
    except (KeyError, ValueError) as exc:
        raise ProcessingError('ANTENNA_AUX_FIELD', 'Invalid count or numeric vector: ' + path) from exc
    if count < 3 or count % 2 != 1 or values.size != count * (2 if complex_value else 1):
        raise ProcessingError('ANTENNA_AUX_COUNT', 'Antenna LUT needs its declared odd sample count: ' + path)
    if not np.all(np.isfinite(values)):
        raise ProcessingError('ANTENNA_AUX_FIELD', 'Nonfinite antenna vector: ' + path)
    return values[::2] + 1j * values[1::2] if complex_value else values


def _interp(axis, values, queries):
    q = np.asarray(queries, float)
    support = np.isfinite(q) & (q >= axis[0]) & (q <= axis[-1])
    safe = np.where(support, q, axis[0])
    answer = np.interp(safe, axis, values)
    return answer, support


@dataclass(frozen=True)
class AntennaSample:
    response: np.ndarray
    valid: np.ndarray
    reference_input_power: np.ndarray | None = None


class BeamPattern:
    """Separable measured two-way EAP/AAP plus an optional element pattern.

    ``elevation_iq`` uses the official AUX_CAL convention. ``azimuth_db`` and
    ``element_db`` are two-way power dB, hence voltage = 10**(dB/20).
    Electronic steering shifts the array factor in direction-cosine space;
    the element pattern remains fixed to the physical antenna. At nonzero
    steering the element LUT is mandatory. This measured separable model
    does not model azimuth/elevation coupling absent from these auxiliary LUTs.
    """
    def __init__(self, elevation_angles_deg, elevation_iq,
                 azimuth_angles_deg, azimuth_db, *,
                 source, valid_from, valid_to, swath, polarization, platform,
                 element_angles_deg=None, element_db=None,
                 absolute_calibration_constant=None, input_paths=()):
        self.elevation_angles_deg = _axis(elevation_angles_deg, 'Elevation angles')
        self.elevation_iq = _array(elevation_iq, complex_value=True)
        self.azimuth_angles_deg = _axis(azimuth_angles_deg, 'Azimuth angles')
        self.azimuth_db = _array(azimuth_db)
        if self.elevation_iq.shape != self.elevation_angles_deg.shape or self.azimuth_db.shape != self.azimuth_angles_deg.shape:
            raise ProcessingError('ANTENNA_LUT_SHAPE', 'Antenna values and angle vectors must match')
        if np.any(np.abs(self.elevation_angles_deg) >= 90) or np.any(np.abs(self.azimuth_angles_deg) >= 90):
            raise ProcessingError('ANTENNA_AXIS', 'Antenna LUT angles must be inside the forward hemisphere')
        if (element_angles_deg is None) != (element_db is None):
            raise ProcessingError('ANTENNA_ELEMENT_MISSING', 'Both element angles and values are required')
        self.element_angles_deg = self.element_db = None
        if element_angles_deg is not None:
            self.element_angles_deg = _axis(element_angles_deg, 'Element angles')
            self.element_db = _array(element_db)
            if self.element_db.shape != self.element_angles_deg.shape or np.any(np.abs(self.element_angles_deg) >= 90):
                raise ProcessingError('ANTENNA_LUT_SHAPE', 'Invalid azimuth element LUT')
        self.valid_from, self.valid_to = _interval(valid_from, valid_to)
        self.source = _source(source)
        if not swath or polarization not in {'HH', 'HV', 'VH', 'VV'} or platform not in {'S1A', 'S1B', 'S1C', 'S1D'}:
            raise ProcessingError('ANTENNA_IDENTITY', 'Explicit mission, swath and polarization are required')
        self.swath, self.polarization, self.platform = swath, polarization, platform
        if absolute_calibration_constant is not None and (not np.isfinite(absolute_calibration_constant) or absolute_calibration_constant <= 0):
            raise ProcessingError('ANTENNA_KABS', 'Absolute calibration constant must be finite and positive')
        self.absolute_calibration_constant = absolute_calibration_constant
        self.input_paths = [Path(p).resolve() for p in input_paths]
        arrays = [self.elevation_angles_deg, self.elevation_iq, self.azimuth_angles_deg, self.azimuth_db]
        if self.element_db is not None:
            arrays.extend([self.element_angles_deg, self.element_db])
        self.metadata = {
            'source': self.source, 'platform': platform, 'swath': swath, 'polarization': polarization,
            'valid_from': self.valid_from, 'valid_to': self.valid_to,
            'lut_sha256': _hash_arrays(*arrays), 'model': 'measured_separable_two_way',
            'eap_convention': 'sqrt(abs(IQ))*exp(i*arg(IQ))',
            'aap_convention': '10**(dB/20)',
            'steering_model': 'array_factor_direction_cosine_shift_with_fixed_element_pattern',
            'phase_coupling': 'AUX_CAL provides EAP phase; no measured azimuth phase or 2D coupling',
        }

    @classmethod
    def from_aux_cal(cls, path, *, swath, polarization, platform, valid_from, valid_to, cancelled=None):
        root, source_path, digest = _xml(path, 'auxiliaryCalibration', cancelled=cancelled)
        rows = root.findall('./calibrationParamsList/calibrationParams')
        matches = [r for r in rows if r.findtext('swath') == swath and r.findtext('polarisation') == polarization]
        if len(matches) != 1:
            raise ProcessingError('ANTENNA_AUX_SELECTION', 'AUX_CAL swath/polarization selection must be unique')
        row = matches[0]
        eap = _xml_vector(row, 'elevationAntennaPattern/values', complex_value=True)
        aap = _xml_vector(row, 'azimuthAntennaPattern/values')
        estep = _number(row, 'elevationAntennaPattern/elevationAngleIncrement')
        astep = _number(row, 'azimuthAntennaPattern/azimuthAngleIncrement')
        if estep <= 0 or astep <= 0:
            raise ProcessingError('ANTENNA_AUX_FIELD', 'Antenna angle increments must be positive')
        element = row.find('azimuthAntennaElementPattern')
        kwargs = {}
        if element is not None:
            values = _xml_vector(element, 'values')
            step = _number(element, 'azimuthAngleIncrement')
            if step <= 0:
                raise ProcessingError('ANTENNA_AUX_FIELD', 'Element angle increment must be positive')
            kwargs.update(element_angles_deg=(np.arange(len(values))-(len(values)-1)/2)*step, element_db=values)
        result = cls((np.arange(len(eap))-(len(eap)-1)/2)*estep, eap,
                     (np.arange(len(aap))-(len(aap)-1)/2)*astep, aap,
                     source='AUX_CAL ' + source_path.name, swath=swath, polarization=polarization,
                     platform=platform, valid_from=valid_from, valid_to=valid_to,
                     absolute_calibration_constant=_number(row, 'absoluteCalibrationConstant'),
                     input_paths=[source_path], **kwargs)
        result.metadata.update(aux_sha256=digest, aux_schema_version=root.attrib.get('schemaVersion'))
        return result

    def evaluate_angles(self, elevation_deg, azimuth_deg, *, steering_deg, times=None):
        elevation, azimuth, steering = np.broadcast_arrays(np.asarray(elevation_deg, float),
                                                           np.asarray(azimuth_deg, float),
                                                           np.asarray(steering_deg, float))
        valid = np.isfinite(elevation) & np.isfinite(azimuth) & np.isfinite(steering)
        valid &= (np.abs(azimuth) < 90) & (np.abs(elevation) < 90) & (np.abs(steering) < 90)
        direction = np.sin(np.deg2rad(azimuth)) - np.sin(np.deg2rad(steering))
        valid &= np.abs(direction) <= 1
        equivalent = np.rad2deg(np.arcsin(np.clip(direction, -1, 1)))
        eap, good_e = _interp(self.elevation_angles_deg, self.elevation_iq, elevation)
        aap_db, good_a = _interp(self.azimuth_angles_deg, self.azimuth_db, equivalent)
        valid &= good_e & good_a & (np.abs(eap) > 0)
        if np.any(np.isfinite(steering) & (steering != 0)):
            if self.element_db is None:
                raise ProcessingError('ANTENNA_ELEMENT_MISSING', 'Steered illumination requires a measured element pattern')
            fixed, good_f = _interp(self.element_angles_deg, self.element_db, azimuth)
            shifted, good_s = _interp(self.element_angles_deg, self.element_db, equivalent)
            aap_db = aap_db + fixed - shifted
            valid &= good_f & good_s
        if times is not None:
            utc = np.broadcast_to(np.asarray(times, float), valid.shape)
            valid &= np.isfinite(utc) & (utc >= self.valid_from) & (utc <= self.valid_to)
        with np.errstate(over='ignore', invalid='ignore', divide='ignore'):
            magnitude = np.abs(eap)
            response = eap / np.sqrt(np.where(magnitude > 0, magnitude, 1)) * 10.**(aap_db/20)
        valid &= np.isfinite(response) & (np.abs(response) > 0) & (np.abs(response) < np.finfo(np.float32).max)
        return AntennaSample(np.where(valid, response, 0).astype(np.complex64), valid)


class AttitudeSeries:
    """Measured active Hamilton rotations from antenna frame to ECEF.

    Quaternions are xyzw. Antipodal signs are aligned before shortest-arc
    SLERP. Time extrapolation and intervals longer than max_gap_seconds are
    unsupported, with an explicit validity mask.
    """
    def __init__(self, times, quaternions, *, source, max_gap_seconds, input_paths=()):
        self.times = _axis(times, 'Attitude times')
        q = np.array(quaternions, float, copy=True)
        if q.shape != (len(self.times), 4) or not np.all(np.isfinite(q)):
            raise ProcessingError('ANTENNA_ATTITUDE', 'Expected finite (epochs,4) xyzw quaternions')
        norms = np.linalg.norm(q, axis=1)
        if np.any(np.abs(norms-1) > 1e-3):
            raise ProcessingError('ANTENNA_ATTITUDE', 'Quaternion norms must be within 1e-3 of unity')
        q /= norms[:, None]
        signs = np.where(np.sum(q[1:]*q[:-1], axis=1) < 0, -1., 1.)
        q[1:] *= np.cumprod(signs)[:, None]
        q.setflags(write=False)
        if not np.isfinite(max_gap_seconds) or max_gap_seconds <= 0:
            raise ProcessingError('ANTENNA_ATTITUDE', 'A positive maximum attitude interpolation gap is required')
        self.quaternions = q
        self.max_gap_seconds = float(max_gap_seconds)
        self.source = _source(source)
        self.input_paths = [Path(p).resolve() for p in input_paths]
        self.metadata = {'source': self.source, 'frame': 'antenna_to_ecef', 'quaternion_order': 'xyzw',
                         'interpolation': 'shortest_arc_slerp', 'max_gap_seconds': self.max_gap_seconds,
                         'samples_sha256': _hash_arrays(self.times, self.quaternions),
                         'measured_attitude': True}

    @classmethod
    def from_body_to_ecef(cls, times, quaternions, antenna_to_body, **kwargs):
        mount = np.asarray(antenna_to_body, float)
        if (mount.shape != (3,3) or not np.all(np.isfinite(mount))
                or not np.allclose(mount.T@mount, np.eye(3), atol=1e-10, rtol=0)
                or not np.isclose(np.linalg.det(mount), 1., atol=1e-10, rtol=0)):
            raise ProcessingError('ANTENNA_MOUNT', 'Antenna-to-body must be a proper orthonormal rotation')
        # Validate supplied quaternion norms before scipy's implicit normalization.
        original = cls(times, quaternions, **kwargs)
        composed = Rotation.from_quat(original.quaternions.copy()) * Rotation.from_matrix(mount.copy())
        result = cls(times, composed.as_quat(), **kwargs)
        result.metadata['antenna_to_body'] = mount.tolist()
        return result

    @classmethod
    def load(cls, path):
        path = Path(path)
        try:
            with np.load(path, allow_pickle=False) as data:
                if str(data['frame'].item()) != 'antenna_to_ecef' or str(data['quaternion_order'].item()) != 'xyzw':
                    raise ProcessingError('ANTENNA_ATTITUDE_FRAME', 'Only explicit antenna_to_ecef, xyzw NPZ is accepted')
                result = cls(data['times'], data['quaternions'], source=str(data['source'].item()),
                             max_gap_seconds=float(data['max_gap_seconds'].item()), input_paths=[path])
        except (OSError, ValueError, KeyError) as exc:
            raise ProcessingError('ANTENNA_ATTITUDE_FILE', 'Cannot load explicit attitude NPZ: ' + str(exc)) from exc
        result.metadata['file_sha256'] = sha256_file(path)
        return result

    def interpolate(self, times):
        t = np.asarray(times, float)
        idx = np.clip(np.searchsorted(self.times, t, side='right')-1, 0, len(self.times)-2)
        span = self.times[idx+1]-self.times[idx]
        valid = np.isfinite(t) & (t >= self.times[0]) & (t <= self.times[-1])
        # Exact observations remain valid even across a telemetry gap.
        exact = (t == self.times[idx]) | (t == self.times[idx+1])
        valid &= (span <= self.max_gap_seconds) | exact
        fraction = np.where(valid, (t-self.times[idx])/span, 0)
        qa, qb = self.quaternions[idx], self.quaternions[idx+1]
        dot = np.clip(np.sum(qa*qb, axis=-1), -1., 1.)
        angle = np.arccos(dot)
        denominator = np.sin(angle)
        small = denominator < 1e-8
        safe = np.where(small, 1., denominator)
        a = np.where(small, 1-fraction, np.sin((1-fraction)*angle)/safe)
        b = np.where(small, fraction, np.sin(fraction*angle)/safe)
        q = a[..., None]*qa + b[..., None]*qb
        q /= np.linalg.norm(q, axis=-1, keepdims=True)
        matrix = Rotation.from_quat(q.reshape(-1,4)).as_matrix().reshape(t.shape+(3,3))
        return np.where(valid[..., None, None], matrix, np.nan), valid


class NominalRollAttitude:
    """Explicit DAD 9.5 roll law on an orbit frame, not measured attitude.

    The caller must select this model deliberately. It does not reconstruct
    measured yaw/pitch or platform pointing errors. Real measured attitude
    should instead be supplied through AttitudeSeries.
    """
    def __init__(self, orbit, *, reference_angle_deg, reference_height_m,
                 sensitivity_deg_per_m, source, look_side='right', input_paths=()):
        numbers = (reference_angle_deg, reference_height_m, sensitivity_deg_per_m)
        if not all(np.isfinite(v) for v in numbers) or look_side not in {'right', 'left'}:
            raise ProcessingError('ANTENNA_ROLL', 'Invalid explicit nominal roll-law parameters')
        self.orbit, self.reference_angle_deg = orbit, float(reference_angle_deg)
        self.reference_height_m, self.sensitivity_deg_per_m = float(reference_height_m), float(sensitivity_deg_per_m)
        self.look_side = look_side
        self.input_paths = [Path(p).resolve() for p in input_paths]
        self.metadata = {'source': _source(source), 'model': 'DAD_2.5_equation_9-19_nominal_roll',
                         'measured_attitude': False, 'reference_angle_deg': self.reference_angle_deg,
                         'reference_height_m': self.reference_height_m,
                         'sensitivity_deg_per_m': self.sensitivity_deg_per_m, 'look_side': look_side}

    @classmethod
    def from_aux_ins(cls, path, orbit, *, look_side='right', cancelled=None):
        root, source_path, digest = _xml(path, 'auxiliaryInstrument', cancelled=cancelled)
        result = cls(orbit, reference_angle_deg=_number(root, 'rollSteeringParams/referenceAntennaAngle'),
                     reference_height_m=_number(root, 'rollSteeringParams/referenceHeight'),
                     sensitivity_deg_per_m=_number(root, 'rollSteeringParams/rollSteeringSensitivity'),
                     source='AUX_INS nominal roll ' + source_path.name, look_side=look_side, input_paths=[source_path])
        result.metadata['aux_sha256'] = digest
        return result

    def interpolate(self, times):
        t = np.asarray(times, float)
        valid = np.isfinite(t) & (t >= self.orbit.times[0]) & (t <= self.orbit.times[-1])
        matrix = np.full(t.shape+(3,3), np.nan)
        if not np.any(valid):
            return matrix, valid
        pos, vel = self.orbit.interpolate(t[valid])
        nadir = -pos/np.linalg.norm(pos, axis=-1, keepdims=True)
        along = vel - np.sum(vel*nadir, axis=-1, keepdims=True)*nadir
        along /= np.linalg.norm(along, axis=-1, keepdims=True)
        right = np.cross(nadir, along)
        height = ecef_to_llh(pos)[2]
        theta = np.deg2rad(self.reference_angle_deg-self.sensitivity_deg_per_m*(height-self.reference_height_m))
        if self.look_side == 'left':
            theta = -theta
        z = nadir*np.cos(theta)[:,None] + right*np.sin(theta)[:,None]
        y = right*np.cos(theta)[:,None] - nadir*np.sin(theta)[:,None]
        matrix[valid] = np.stack((along,y,z), axis=-1)
        return matrix, valid


class BeamSteeringTable:
    """An explicitly supplied instrument beam-address to steering-angle map."""
    def __init__(self, addresses, angles_deg, *, source, valid_from, valid_to):
        addresses = np.asarray(addresses)
        angles = _array(angles_deg)
        if (addresses.ndim != 1 or addresses.shape != angles.shape or len(addresses) < 1
                or addresses.dtype.kind not in 'iu' or np.any(addresses < 0) or np.any(addresses > 1023)
                or len(np.unique(addresses)) != len(addresses) or np.any(np.abs(angles) >= 90)):
            raise ProcessingError('ANTENNA_STEERING', 'Beam addresses and angles must form an unambiguous instrument table')
        order = np.argsort(addresses)
        self.addresses, self.angles_deg = addresses[order].copy(), angles[order].copy()
        self.addresses.setflags(write=False); self.angles_deg.setflags(write=False)
        self.valid_from, self.valid_to = _interval(valid_from, valid_to)
        self.metadata = {'source': _source(source), 'valid_from': self.valid_from, 'valid_to': self.valid_to,
                         'mapping_sha256': _hash_arrays(self.addresses, self.angles_deg)}

    def lookup(self, addresses, times):
        codes, t = np.broadcast_arrays(np.asarray(addresses), np.asarray(times, float))
        if codes.dtype.kind not in 'iu':
            raise ProcessingError('ANTENNA_STEERING', 'Beam addresses must be integer codes')
        idx = np.clip(np.searchsorted(self.addresses, codes), 0, len(self.addresses)-1)
        valid = (self.addresses[idx] == codes) & np.isfinite(t) & (t >= self.valid_from) & (t <= self.valid_to)
        return np.where(valid, self.angles_deg[idx], np.nan), valid


class AntennaIllumination:
    """Per-pulse/per-point forward voltage for calibrated backprojection.

    ``evaluate(pulse_slice, points_xyz)`` is bounded by ``maximum_evaluations``.
    All pulses need explicit steering angles, including zero for a confirmed
    unsteered acquisition. ``reference_range_m`` enables the point-target R^-4
    power law in the forward model; it is deliberately distinct from IPF's
    distributed-scene R^-3 range normalization.
    """
    def __init__(self, pattern, attitude, pulse_times, positions, *,
                 steering_angles_deg, steering_source, reference_range_m=None,
                 minimum_relative_power=0., maximum_evaluations=2_000_000,
                 cancelled=None, input_paths=()):
        if not isinstance(pattern, BeamPattern) or not hasattr(attitude, 'interpolate'):
            raise ProcessingError('ANTENNA_MODEL', 'Measured beam pattern and an explicit attitude model are required')
        self.pattern, self.attitude = pattern, attitude
        self.pulse_times = _array(pulse_times)
        self.positions = _array(positions)
        self.steering_angles_deg = np.array(steering_angles_deg, dtype=float, copy=True)
        if (self.pulse_times.ndim != 1 or self.positions.shape != (len(self.pulse_times),3)
                or self.steering_angles_deg.shape != self.pulse_times.shape
                or np.any(np.diff(self.pulse_times) <= 0)):
            raise ProcessingError('ANTENNA_PULSES', 'Pulse time/state/steering vectors must match and times must increase')
        self.steering_angles_deg.setflags(write=False)
        if reference_range_m is not None and (not np.isfinite(reference_range_m) or reference_range_m <= 0):
            raise ProcessingError('ANTENNA_RANGE', 'Reference range must be positive metres')
        if not np.isfinite(minimum_relative_power) or not 0 <= minimum_relative_power < 1:
            raise ProcessingError('ANTENNA_THRESHOLD', 'Relative-power support threshold must be in [0,1)')
        if isinstance(maximum_evaluations, bool) or not isinstance(maximum_evaluations, int) or maximum_evaluations < 1:
            raise ProcessingError('ANTENNA_RESOURCE_LIMIT', 'Maximum evaluations must be a positive integer')
        self.reference_range_m, self.minimum_relative_power = reference_range_m, float(minimum_relative_power)
        self.maximum_evaluations, self.cancelled = maximum_evaluations, cancelled
        self.input_paths = list(dict.fromkeys([*pattern.input_paths, *attitude.input_paths,
                                             *[Path(p).resolve() for p in input_paths]]))
        self.metadata = {'applied': True, 'model': 'measured_antenna_forward_voltage', 'pattern': pattern.metadata,
                         'attitude': attitude.metadata, 'steering_source': _source(steering_source),
                         'pulse_inputs_sha256': _hash_arrays(self.pulse_times,self.positions,self.steering_angles_deg),
                         'range_model': 'point_target_R4' if reference_range_m is not None else 'none',
                         'reference_range_m': reference_range_m, 'minimum_relative_power': self.minimum_relative_power,
                         'antenna_time_model': 'transmit_time_two_way_pattern; attitude frozen over pulse flight',
                         'estimator': 'sum(w*conj(response)*sample)/sum(w*abs(response)**2)'}

    def evaluate(self, pulse_slice, points_xyz):
        check_cancelled(self.cancelled)
        if not isinstance(pulse_slice, slice) or pulse_slice.step not in (None, 1):
            raise ProcessingError('ANTENNA_PULSES', 'A contiguous pulse slice is required')
        t = self.pulse_times[pulse_slice]
        positions = self.positions[pulse_slice]
        steering = self.steering_angles_deg[pulse_slice]
        xyz = np.asarray(points_xyz, float)
        if xyz.ndim != 2 or xyz.shape[1] != 3:
            raise ProcessingError('ANTENNA_GRID', 'Point tile must have shape (points,3) in ECEF metres')
        if len(t)*len(xyz) > self.maximum_evaluations:
            raise ProcessingError('ANTENNA_RESOURCE_LIMIT', 'Reduce pulse or point tile for antenna evaluation')
        matrices, attitude_valid = self.attitude.interpolate(t)
        delta = xyz[None,:,:]-positions[:,None,:]
        ranges = np.linalg.norm(delta, axis=-1)
        valid = np.all(np.isfinite(delta), axis=-1) & (ranges > 0) & attitude_valid[:,None]
        safe_matrices = np.where(attitude_valid[:,None,None], matrices, 0.)
        local = np.einsum('pji,pxj->pxi', safe_matrices, delta)
        azimuth = np.rad2deg(np.arctan2(local[...,0], np.hypot(local[...,1],local[...,2])))
        elevation = np.rad2deg(np.arctan2(local[...,1],local[...,2]))
        valid &= local[...,2] > 0
        answer = self.pattern.evaluate_angles(elevation, azimuth, steering_deg=steering[:,None], times=t[:,None])
        valid &= answer.valid
        response = answer.response.astype(np.complex128)
        if self.minimum_relative_power > 0:
            peak = np.max(np.abs(self.pattern.elevation_iq)) * 10.**(np.max(self.pattern.azimuth_db)/10)
            valid &= np.abs(response)**2 >= self.minimum_relative_power*peak
        reference_power = None
        if self.reference_range_m is not None:
            eap, eap_valid = _interp(self.pattern.elevation_angles_deg,self.pattern.elevation_iq,elevation)
            reference_power = np.abs(eap)*(self.reference_range_m/np.where(ranges > 0,ranges,1.))**3
            valid &= eap_valid & np.isfinite(reference_power) & (reference_power > 0)
            response *= (self.reference_range_m/np.where(ranges > 0,ranges,1.))**2
        valid &= np.isfinite(response) & (np.abs(response) < np.finfo(np.float32).max)
        check_cancelled(self.cancelled)
        return AntennaSample(np.where(valid,response,0).astype(np.complex64),valid,
                             None if reference_power is None else np.where(valid,reference_power,0.))


def nominal_steering_from_aux_ins(path, swath, pulse_times, zero_steering_times, *, cancelled=None):
    """Evaluate the explicitly selected nominal rate law around supplied zero crossings.

    The zero crossing must come from the acquisition timeline. Packet beam
    addresses are indices, not angles; this function never interprets them as
    angles or infers a burst centre from a cropped pulse selection.
    """
    root, source_path, digest = _xml(path, 'auxiliaryInstrument', cancelled=cancelled)
    rows = [r for r in root.findall('swathParamsList/swathParams') if r.findtext('swath') == swath]
    if len(rows) != 1:
        raise ProcessingError('ANTENNA_AUX_SELECTION', 'AUX_INS swath selection must be unique')
    rate = _number(rows[0], 'radarParams/azimuthSteeringRate')
    t, t0 = np.broadcast_arrays(np.asarray(pulse_times,float),np.asarray(zero_steering_times,float))
    if not np.all(np.isfinite(t)) or not np.all(np.isfinite(t0)):
        raise ProcessingError('ANTENNA_STEERING', 'Pulse times and actual timeline zero crossings must be finite')
    return rate*(t-t0), {'source': str(source_path), 'sha256': digest, 'swath': swath,
                         'rate_deg_per_s': rate, 'model': 'explicit_nominal_linear_steering_law'}
