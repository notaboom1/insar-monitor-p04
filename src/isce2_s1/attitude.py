"""Offline Sentinel-1 measured attitude and IAU terrestrial-frame conversion.

CPOD AUX_PROQUA gives scalar-first SRF-to-GCRF quaternions. RAW ancillary
quaternions use the passive GM2000-to-SARF convention of EOCFI-NOTE-052,
whose numerical example is independently tested. These are separate paths.
Both require a supplied antenna mount and Earth orientation measurements;
neither a nominal pointing law nor a zero Earth-orientation table is invented.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import io
import math
import struct
import tarfile
import zipfile

import numpy as np
from scipy.spatial.transform import Rotation

from .antenna import AttitudeSeries, _hash_arrays, _source
from .errors import ProcessingError
from .runtime import check_cancelled, sha256_file


_ARCSEC = np.pi / (180. * 3600.)
_GPS_EPOCH = 315964800.
_DAY = 86400.
_MAX_BYTES = 64 * 1024**2


def _erfa():
    try:
        import erfa
    except ImportError as exc:
        raise ProcessingError('ATTITUDE_ERFA', 'The packaged pyerfa dependency is required for measured celestial attitude') from exc
    return erfa


def _positive_limit(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ProcessingError('ATTITUDE_LIMIT', name+' must be a positive integer')
    return value


def _npz(path, maximum_bytes=_MAX_BYTES):
    """Check uncompressed member sizes before allocating archive arrays."""
    path = Path(path).resolve()
    _positive_limit(maximum_bytes, 'maximum_bytes')
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            if (len(members) > 32 or len({m.filename for m in members}) != len(members)
                    or sum(m.file_size for m in members) > maximum_bytes):
                raise ProcessingError('ATTITUDE_LIMIT', 'Auxiliary archive exceeds its explicit size limit')
        with np.load(path, allow_pickle=False) as archive:
            return {key: archive[key] for key in archive.files}
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise ProcessingError('ATTITUDE_FILE', 'Cannot read auxiliary NPZ: '+str(exc)) from exc


def _scalar(data, key):
    if key not in data or data[key].ndim != 0:
        raise ProcessingError('ATTITUDE_FILE', 'Expected scalar field '+key)
    return data[key].item()


@dataclass(frozen=True)
class AntennaMount:
    """A physical antenna-to-SRF/SARF rotation, never an inferred default."""
    matrix: np.ndarray
    frame: str
    source: str
    input_paths: tuple[Path, ...] = ()

    def __post_init__(self):
        matrix = np.array(self.matrix, dtype=float, copy=True)
        if (self.frame not in {'srf', 'sarf'} or matrix.shape != (3, 3)
                or not np.all(np.isfinite(matrix))
                or not np.allclose(matrix.T @ matrix, np.eye(3), atol=1e-10, rtol=0)
                or not np.isclose(np.linalg.det(matrix), 1., atol=1e-10, rtol=0)):
            raise ProcessingError('ANTENNA_MOUNT', 'Mount must be an explicit proper antenna-to-srf/sarf rotation')
        matrix.setflags(write=False)
        object.__setattr__(self, 'matrix', matrix)
        object.__setattr__(self, 'source', _source(self.source))
        object.__setattr__(self, 'input_paths', tuple(Path(p).resolve() for p in self.input_paths))

    @property
    def metadata(self):
        return {'frame': 'antenna_to_'+self.frame, 'matrix': self.matrix.tolist(), 'source': self.source,
                'matrix_sha256': _hash_arrays(self.matrix)}


def load_antenna_mount(path, *, expected_frame, maximum_bytes=_MAX_BYTES):
    data = _npz(path, maximum_bytes)
    if set(data) != {'antenna_to_body', 'frame', 'source'}:
        raise ProcessingError('ANTENNA_MOUNT', 'Mount NPZ requires antenna_to_body, frame and source')
    if expected_frame not in {'srf', 'sarf'} or _scalar(data, 'frame') != 'antenna_to_'+expected_frame:
        raise ProcessingError('ANTENNA_MOUNT', 'Mount frame does not match the attitude product')
    return AntennaMount(data['antenna_to_body'], expected_frame, _scalar(data, 'source'), (Path(path),))


class EarthOrientationSeries:
    """Measured, finite-coverage EOP and leap offsets, supplied offline.

    Input epochs are UTC POSIX seconds. Polar motion and optional celestial
    pole corrections are in arcseconds. UT1-UTC and TAI-UTC are in seconds.
    TAI-UTC is a step function, not a quantity to linearly interpolate. UT1-TAI
    is interpolated before adding the applicable step, preventing a spurious
    one-second UT1 ramp near a leap second. POSIX leap-second instants fail.
    """
    def __init__(self, times, xp_arcsec, yp_arcsec, ut1_minus_utc_seconds,
                 tai_minus_utc_seconds, *, source, max_gap_seconds,
                 dx_arcsec=None, dy_arcsec=None, input_paths=()):
        arrays = [np.asarray(v, dtype=float) for v in
                  (times, xp_arcsec, yp_arcsec, ut1_minus_utc_seconds, tai_minus_utc_seconds)]
        t, xp, yp, dut, tai = arrays
        if (t.ndim != 1 or len(t) < 2 or any(v.shape != t.shape for v in arrays)
                or any(not np.all(np.isfinite(v)) for v in arrays) or np.any(np.diff(t) <= 0)
                or np.any(tai != np.rint(tai)) or np.any((tai < 10) | (tai > 100))
                or np.any(np.abs(np.diff(tai)) > 1)
                or not np.isfinite(max_gap_seconds) or max_gap_seconds <= 0):
            raise ProcessingError('ATTITUDE_EOP', 'EOP requires increasing finite UTC epochs and valid explicit time offsets')
        if (dx_arcsec is None) != (dy_arcsec is None):
            raise ProcessingError('ATTITUDE_EOP', 'Both celestial pole corrections must be supplied together')
        self.has_pole_offsets = dx_arcsec is not None
        dx = np.zeros(t.shape) if dx_arcsec is None else np.asarray(dx_arcsec, float)
        dy = np.zeros(t.shape) if dy_arcsec is None else np.asarray(dy_arcsec, float)
        if (dx.shape != t.shape or dy.shape != t.shape
                or not np.all(np.isfinite(dx)) or not np.all(np.isfinite(dy))):
            raise ProcessingError('ATTITUDE_EOP', 'Celestial pole corrections must match the EOP epochs')
        # Bounds catch mixed arcsecond/radian/time-column schemas, not quality.
        if any(np.any(np.abs(v) > 10) for v in (xp, yp, dx, dy)) or np.any(np.abs(dut) > 2):
            raise ProcessingError('ATTITUDE_EOP', 'EOP values are outside the declared angular/time units')
        self.times, self.xp, self.yp, self.dut, self.tai, self.dx, self.dy = [
            np.array(v, dtype=float, copy=True) for v in (*arrays, dx, dy)]
        for v in (self.times, self.xp, self.yp, self.dut, self.tai, self.dx, self.dy):
            v.setflags(write=False)
        self.source = _source(source)
        self.max_gap_seconds = float(max_gap_seconds)
        self.input_paths = [Path(p).resolve() for p in input_paths]
        self.metadata = {'source': self.source, 'time_scale': 'UTC_POSIX', 'angular_units': 'arcsecond',
                         'time_offset_units': 'second', 'max_gap_seconds': self.max_gap_seconds,
                         'earth_rotation_model': 'IAU_2006_2000A_ERFA',
                         'celestial_pole_offsets': 'supplied_dX_dY' if self.has_pole_offsets else 'IAU_model_only',
                         'samples_sha256': _hash_arrays(*arrays, dx, dy)}

    @classmethod
    def load(cls, path, *, max_gap_seconds, maximum_bytes=_MAX_BYTES):
        data = _npz(path, maximum_bytes)
        required = {'times', 'xp_arcsec', 'yp_arcsec', 'ut1_minus_utc_seconds',
                    'tai_minus_utc_seconds', 'source'}
        optional = {'dx_arcsec', 'dy_arcsec'}
        if not required <= set(data) or set(data)-required not in (set(), optional):
            raise ProcessingError('ATTITUDE_EOP', 'EOP NPZ has missing or unsupported fields')
        return cls(*(data[k] for k in ('times', 'xp_arcsec', 'yp_arcsec', 'ut1_minus_utc_seconds',
                                      'tai_minus_utc_seconds')),
                   source=_scalar(data, 'source'), max_gap_seconds=max_gap_seconds,
                   dx_arcsec=data.get('dx_arcsec'), dy_arcsec=data.get('dy_arcsec'), input_paths=[path])

    def interpolate(self, times):
        t = np.asarray(times, float)
        idx = np.clip(np.searchsorted(self.times, t, side='right')-1, 0, len(self.times)-2)
        span = self.times[idx+1]-self.times[idx]
        exact = (t == self.times[idx]) | (t == self.times[idx+1])
        valid = (np.isfinite(t) & (t >= self.times[0]) & (t <= self.times[-1])
                 & ((span <= self.max_gap_seconds) | exact))
        tai_idx = np.clip(np.searchsorted(self.times, t, side='right')-1, 0, len(self.times)-1)
        tai = self.tai[tai_idx]
        frac = np.where(valid, (t-self.times[idx])/span, 0.)
        def linear(values):
            return values[idx] + frac*(values[idx+1]-values[idx])
        # Negative leaps remove a UTC-labelled second immediately before the
        # new offset. Such an epoch cannot be used as a physical observation.
        negative = np.flatnonzero(np.diff(self.tai) < 0)+1
        for at in negative:
            valid &= ~((t >= self.times[at]-1) & (t < self.times[at]))
        values = (linear(self.xp)*_ARCSEC, linear(self.yp)*_ARCSEC,
                  linear(self.dut-self.tai)+tai, tai,
                  linear(self.dx)*_ARCSEC, linear(self.dy)*_ARCSEC)
        return tuple(np.where(valid, v, np.nan) for v in values), valid

    def gps_to_utc(self, gps_seconds):
        gps = np.asarray(gps_seconds, float)
        clock = gps+_GPS_EPOCH
        gps_knots = self.times+self.tai-19.
        idx = np.clip(np.searchsorted(gps_knots, clock, side='right')-1, 0, len(self.times)-1)
        utc = clock-(self.tai[idx]-19.)
        for at in np.flatnonzero(np.diff(self.tai) > 0)+1:
            if np.any((clock >= gps_knots[at]-1.) & (clock < gps_knots[at])):
                raise ProcessingError('ATTITUDE_LEAP_SECOND', 'POSIX cannot represent an observed UTC leap-second instant')
        _, valid = self.interpolate(utc)
        valid &= np.isfinite(gps) & (gps >= 0)
        return np.where(valid, utc, np.nan), valid

    def celestial_to_terrestrial(self, times, *, cancelled=None, block_size=4096):
        _positive_limit(block_size, 'block_size')
        erfa = _erfa()
        t = np.asarray(times, float)
        shape = t.shape
        t = t.ravel()
        matrix = np.full((len(t), 3, 3), np.nan)
        (xp, yp, dut, tai, dx, dy), valid = self.interpolate(t)
        for start in range(0, len(t), block_size):
            check_cancelled(cancelled)
            index = np.flatnonzero(valid[start:start+block_size])+start
            if not len(index):
                continue
            # A day origin plus a small fractional part avoids first adding
            # small timing corrections to a 2.4-million-day Julian number.
            day = np.floor(t[index]/_DAY)
            jd0 = 2440587.5+day
            sec = t[index]-day*_DAY
            tt = (sec+tai[index]+32.184)/_DAY
            ut = (sec+dut[index])/_DAY
            if not self.has_pole_offsets:
                matrix[index] = erfa.c2t06a(jd0, tt, jd0, ut, xp[index], yp[index])
            else:
                x, y, _ = erfa.xys06a(jd0, tt)
                x, y = x+dx[index], y+dy[index]
                s = erfa.s06(jd0, tt, x, y)
                c2i = erfa.c2ixys(x, y, s)
                polar = erfa.pom00(xp[index], yp[index], erfa.sp00(jd0, tt))
                matrix[index] = erfa.c2tcio(c2i, erfa.era00(jd0, ut), polar)
        check_cancelled(cancelled)
        return matrix.reshape(shape+(3, 3)), valid.reshape(shape)


class _QualityAttitudeSeries(AttitudeSeries):
    """Keep rejected knots so interpolation cannot bridge a bad observation."""
    def __init__(self, times, quaternions, sample_valid, *, earth_orientation=None, **kwargs):
        super().__init__(times, quaternions, **kwargs)
        self.sample_valid = np.array(sample_valid, dtype=bool, copy=True)
        self.sample_valid.setflags(write=False)
        self.earth_orientation = earth_orientation
        self.continuous_series = None
        if earth_orientation is not None:
            at = np.clip(np.searchsorted(earth_orientation.times, self.times, side='right')-1,
                         0, len(earth_orientation.times)-1)
            self.continuous_series = AttitudeSeries(self.times+earth_orientation.tai[at], self.quaternions,
                source=self.source, max_gap_seconds=self.max_gap_seconds)
            self.metadata['interpolation_time_scale'] = 'TAI_continuous_seconds'
        if self.sample_valid.shape != self.times.shape:
            raise ProcessingError('ATTITUDE_QUALITY', 'Attitude quality vector has the wrong shape')

    def interpolate(self, times):
        t = np.asarray(times, float)
        if self.continuous_series is None:
            matrix, valid = super().interpolate(t)
        else:
            parameters, eop_valid = self.earth_orientation.interpolate(t)
            matrix, valid = self.continuous_series.interpolate(t+parameters[3])
            valid &= eop_valid
        idx = np.clip(np.searchsorted(self.times, t, side='right')-1, 0, len(self.times)-2)
        good = (self.sample_valid[idx] & self.sample_valid[idx+1])
        good = np.where(t == self.times[idx], self.sample_valid[idx], good)
        good = np.where(t == self.times[idx+1], self.sample_valid[idx+1], good)
        valid &= good
        return np.where(valid[..., None, None], matrix, np.nan), valid


def _compose(times, scalar_first, sample_valid, eop, mount, *, frame, source,
             input_paths, max_gap_seconds, metadata, cancelled):
    if not isinstance(eop, EarthOrientationSeries) or not isinstance(mount, AntennaMount) or mount.frame != frame:
        raise ProcessingError('ATTITUDE_FRAME', 'Measured attitude requires matching EOP and explicit physical mount objects')
    q = np.asarray(scalar_first, float)
    if (q.shape != (len(times), 4) or not np.all(np.isfinite(q))
            or np.any(np.abs(np.linalg.norm(q, axis=1)-1) > 1e-3)):
        raise ProcessingError('ATTITUDE_QUATERNION', 'Malformed measured quaternion: expected finite unit scalar-first values')
    check_cancelled(cancelled)
    inertial_from_body = Rotation.from_quat(q[:, [1, 2, 3, 0]]).as_matrix()
    if frame == 'sarf':
        # EOCFI-NOTE-052 section 3.5.2.2 gives Hamilton(q).T as the passive
        # mean-J2000->SARF matrix. Hence Hamilton(q) is SARF->mean-J2000.
        # ERFA expects GCRS, so remove the IAU mean-J2000 frame bias first.
        bias, _, _ = _erfa().bp06(2451545., 0.)
        inertial_from_body = bias.T @ inertial_from_body
    terrestrial, support = eop.celestial_to_terrestrial(times, cancelled=cancelled)
    valid = np.asarray(sample_valid, bool) & support
    if not np.any(valid):
        raise ProcessingError('ATTITUDE_SUPPORT', 'No measured attitude epochs satisfy quality and Earth-orientation coverage')
    matrix = terrestrial @ inertial_from_body @ mount.matrix
    matrix[~support] = np.eye(3)
    paths = list(dict.fromkeys([*map(Path, input_paths), *eop.input_paths, *mount.input_paths]))
    result = _QualityAttitudeSeries(times, Rotation.from_matrix(matrix).as_quat(), valid,
        source=source, max_gap_seconds=max_gap_seconds, input_paths=paths, earth_orientation=eop)
    result.metadata.update(metadata)
    result.metadata.update({'earth_orientation': eop.metadata, 'antenna_mount': mount.metadata,
        'pyerfa_version': _erfa().__version__, 'accepted_epochs': int(valid.sum()),
        'rejected_epochs': int((~valid).sum()), 'quality_masks_preserve_missing_intervals': True,
        'source_frame': 'SRF_to_GCRF' if frame == 'srf' else 'GM2000_to_SARF_passive',
        'frame_bias_applied': frame == 'sarf'})
    result.metadata['input_sha256'] = {str(p): sha256_file(p, cancelled=cancelled) for p in paths}
    check_cancelled(cancelled)
    return result


@contextmanager
def _cpod_stream(path, maximum_bytes):
    path = Path(path)
    if path.suffix.lower() in {'.tgz', '.gz'}:
        try:
            with tarfile.open(path, 'r:gz') as archive:
                chosen = None
                total = 0
                for i, member in enumerate(archive):
                    total += member.size
                    if i >= 16 or total > maximum_bytes or member.size < 0:
                        raise ProcessingError('ATTITUDE_LIMIT', 'CPOD archive exceeds its member/size limit')
                    if member.isfile() and Path(member.name).suffix.upper() == '.DBL':
                        if chosen is not None:
                            raise ProcessingError('ATTITUDE_CPOD', 'CPOD archive contains multiple data blocks')
                        chosen = member
                if chosen is None:
                    raise ProcessingError('ATTITUDE_CPOD', 'CPOD archive contains no DBL data block')
                with archive.extractfile(chosen) as stream:
                    with io.TextIOWrapper(stream, encoding='ascii') as text:
                        yield text
        except (tarfile.TarError, UnicodeError, OSError) as exc:
            raise ProcessingError('ATTITUDE_CPOD', 'Cannot read CPOD archive: '+str(exc)) from exc
    else:
        try:
            if path.stat().st_size > maximum_bytes:
                raise ProcessingError('ATTITUDE_LIMIT', 'CPOD file exceeds its explicit size limit')
            with path.open('rt', encoding='ascii') as stream:
                yield stream
        except (OSError, UnicodeError) as exc:
            raise ProcessingError('ATTITUDE_CPOD', 'Cannot read CPOD ASCII: '+str(exc)) from exc


def build_cpod_attitude(path, *, earth_orientation, antenna_to_srf, max_gap_seconds,
                        platform, allow_interpolated=True, cancelled=None,
                        maximum_records=1_000_000, maximum_bytes=_MAX_BYTES):
    """Read original AUX_PROQUA DBL or TGZ, preserving r/i/s quality flags.

    Only Sentinel-1 normal-pointing mode 15 and real observations (plus
    explicitly permitted interpolated observations) are supported. Simulated
    epochs remain holes even if the surrounding interval is otherwise short.
    """
    _positive_limit(maximum_records, 'maximum_records')
    _positive_limit(maximum_bytes, 'maximum_bytes')
    if platform not in {'S1A', 'S1B', 'S1C', 'S1D'} or not isinstance(allow_interpolated, bool):
        raise ProcessingError('ATTITUDE_CPOD', 'Explicit Sentinel-1 platform and Boolean interpolation policy are required')
    header, rows = {}, []
    check_cancelled(cancelled)
    with _cpod_stream(path, maximum_bytes) as stream:
        for line_no, line in enumerate(stream, 1):
            if line_no % 256 == 1:
                check_cancelled(cancelled)
            if len(line) > 8192:
                raise ProcessingError('ATTITUDE_LIMIT', 'CPOD line exceeds its explicit size limit')
            if not line.strip():
                continue
            if line.startswith('#'):
                key, sep, value = line[1:].partition(':')
                if sep and key.strip() in {'Parameter list', 'Satellite', 'Start date (GPS)', 'End date (GPS)', 'Step (sec)', 'Nr. records'}:
                    if rows or key.strip() in header:
                        raise ProcessingError('ATTITUDE_CPOD', 'Repeated or misplaced CPOD header field')
                    header[key.strip()] = value.strip()
                continue
            fields = line.split()
            parameters = header.get('Parameter list', '').split()
            required = {'Q_COMPR', 'Q_COMP1', 'Q_COMP2', 'Q_COMP3', 'ATT_MODE', 'SOURCE'}
            if len(parameters) != 6 or set(parameters) != required or len(fields) != 8:
                raise ProcessingError('ATTITUDE_CPOD', 'CPOD columns do not match its original declared schema')
            if len(rows) >= maximum_records:
                raise ProcessingError('ATTITUDE_LIMIT', 'CPOD record count exceeds its explicit limit')
            try:
                # The label is GPS calendar time. Treat UTC here only as a
                # Gregorian-to-seconds calculator, then explicitly convert it.
                clock = datetime.fromisoformat(fields[0].replace('/', '-')+'T'+fields[1]).replace(tzinfo=timezone.utc).timestamp()
                values = dict(zip(parameters, fields[2:]))
                q = [float(values[k]) for k in ('Q_COMPR', 'Q_COMP1', 'Q_COMP2', 'Q_COMP3')]
                mode = int(values['ATT_MODE'])
                flag = values['SOURCE']
                if flag not in {'r', 'i', 's'}:
                    raise ValueError('Unknown CPOD source flag')
                rows.append((clock-_GPS_EPOCH, q, mode, flag))
            except (ValueError, OverflowError) as exc:
                raise ProcessingError('ATTITUDE_CPOD', f'Malformed CPOD record at line {line_no}: {exc}') from exc
    if (header.get('Satellite') != 'Sentinel-1'+platform[-1]
            or set(header) != {'Parameter list', 'Satellite', 'Start date (GPS)', 'End date (GPS)', 'Step (sec)', 'Nr. records'}):
        raise ProcessingError('ATTITUDE_IDENTITY', 'CPOD header is incomplete or its satellite differs from the RAW platform')
    try:
        count = int(header['Nr. records'])
    except ValueError as exc:
        raise ProcessingError('ATTITUDE_CPOD', 'Invalid CPOD record count') from exc
    if len(rows) != count or len(rows) < 2:
        raise ProcessingError('ATTITUDE_CPOD', 'CPOD record count is inconsistent or too short')
    gps = np.array([r[0] for r in rows])
    if not np.all(np.isfinite(gps)) or np.any(np.diff(gps) <= 0):
        raise ProcessingError('ATTITUDE_CPOD', 'CPOD epochs must be finite and strictly increasing')
    try:
        endpoints = [datetime.fromisoformat(header[key].replace('/', '-')).replace(tzinfo=timezone.utc).timestamp()
                     for key in ('Start date (GPS)', 'End date (GPS)')]
        if not np.array_equal(np.floor(gps[[0, -1]]+_GPS_EPOCH), np.asarray(endpoints)):
            raise ValueError('Start/end header dates disagree with body epochs at one-second precision')
        step_text = header['Step (sec)']
        if step_text and step_text.lower() != 'null':
            step = float(step_text)
            if not np.isfinite(step) or step <= 0 or not np.allclose(np.diff(gps), step, rtol=0, atol=1e-6):
                raise ValueError('Declared CPOD step is inconsistent with its body epochs')
    except (ValueError, OverflowError) as exc:
        raise ProcessingError('ATTITUDE_CPOD', 'Invalid CPOD temporal header: '+str(exc)) from exc
    times, covered = earth_orientation.gps_to_utc(gps)
    # Preserve all unsupported knots with their nearest *explicit* offset only
    # for ordering. They remain invalid and never enter the physical rotation.
    clock = gps+_GPS_EPOCH
    at = np.clip(np.searchsorted(earth_orientation.times+earth_orientation.tai-19., clock, side='right')-1,
                 0, len(earth_orientation.times)-1)
    times = np.where(covered, times, clock-(earth_orientation.tai[at]-19.))
    quality = np.array([r[2] == 15 and (r[3] == 'r' or (allow_interpolated and r[3] == 'i')) for r in rows]) & covered
    metadata = {'reader': 'CPOD_AUX_PROQUA_FFS_3.0_section_7.1', 'platform': platform,
                'quality_flags': dict(Counter(r[3] for r in rows)), 'allow_interpolated': allow_interpolated,
                'simulated_attitude_accepted': False, 'accepted_mode': 15, 'record_count': len(rows)}
    return _compose(times, np.array([r[1] for r in rows]), quality, earth_orientation, antenna_to_srf,
        frame='srf', source='Original CPOD AUX_PROQUA: '+Path(path).name, input_paths=[path],
        max_gap_seconds=max_gap_seconds, metadata=metadata, cancelled=cancelled)


def build_raw_attitude(raw_paths, *, earth_orientation, antenna_to_sarf, max_gap_seconds,
                       platform, cancelled=None, maximum_packets=2_000_000,
                       maximum_records=1_000_000, maximum_files=64):
    """Reassemble actual RAW subcommutated words 23..41, without decoding IQ.

    A complete frame requires consecutive word indices and packet counters.
    Packet-counter wrap is accepted; loss, restart and data-take changes reset
    an incomplete frame. Repeated complete epochs must agree byte-for-byte.
    AOCS normal-pointing mode 5 and clear roll/pitch/yaw error bits are required.
    """
    from .raw import iter_raw_packets
    for value, name in ((maximum_packets, 'maximum_packets'), (maximum_records, 'maximum_records'),
                        (maximum_files, 'maximum_files')):
        _positive_limit(value, name)
    paths = [Path(p).resolve() for p in raw_paths]
    if not paths or len(paths) > maximum_files or len(set(paths)) != len(paths):
        raise ProcessingError('ATTITUDE_LIMIT', 'RAW attitude requires a bounded unique list of source files')
    if platform not in {'S1A', 'S1B', 'S1C', 'S1D'}:
        raise ProcessingError('ATTITUDE_IDENTITY', 'Explicit Sentinel-1 platform is required')
    frames, words = {}, bytearray()
    last_take = last_count = None
    next_word, packets, incomplete = 23, 0, 0
    last_signature = None
    for path in paths:
        check_cancelled(cancelled)
        for packet in iter_raw_packets(path, platform=platform, decode=False,
                maximum_packets=maximum_packets, reject_error_flags=False, cancelled=cancelled):
            packets += 1
            if packets > maximum_packets:
                raise ProcessingError('ATTITUDE_LIMIT', 'Total RAW attitude packet count exceeds its explicit limit')
            item = packet.secondary.subcom_ancillary_data
            index, value = int(item.data_word_index), bytes(item.data_word)
            take, count = packet.data_take_id, int(packet.secondary.counters.space_packet_count)
            signature = (take, count, index, value)
            if signature == last_signature:
                continue
            if last_take == take and last_count == count:
                raise ProcessingError('ATTITUDE_RAW_AMBIGUOUS', 'Repeated packet counters carry different ancillary words')
            contiguous = last_take == take and last_count is not None and ((count-last_count) & 0xffffffff) == 1
            if not contiguous or index != next_word:
                incomplete += bool(words)
                words.clear()
                next_word = 23
            last_take, last_count, last_signature = take, count, signature
            if index != next_word:
                continue
            if len(value) != 2:
                raise ProcessingError('ATTITUDE_RAW', 'Ancillary data word is not 16 bits')
            words.extend(value)
            next_word += 1
            if index != 41:
                continue
            block = bytes(words)
            words.clear()
            next_word = 23
            # Words37..40: one unused byte, 32 coarse GPS seconds and 24
            # fractional bits. This is 2**-24 s, never 10**-24 s.
            stamp = int.from_bytes(block[29:36], 'big')
            if stamp in frames and frames[stamp] != block:
                raise ProcessingError('ATTITUDE_RAW_AMBIGUOUS', 'Repeated attitude epochs disagree')
            frames[stamp] = block
            if len(frames) > maximum_records:
                raise ProcessingError('ATTITUDE_LIMIT', 'RAW attitude record count exceeds its explicit limit')
    incomplete += bool(words)
    if len(frames) < 2:
        raise ProcessingError('ATTITUDE_RAW_EMPTY', 'At least two complete measured ancillary attitude frames are required')
    stamps = sorted(frames)
    gps = np.array([(s >> 24)+(s & 0xffffff)/2**24 for s in stamps])
    times, covered = earth_orientation.gps_to_utc(gps)
    clock = gps+_GPS_EPOCH
    at = np.clip(np.searchsorted(earth_orientation.times+earth_orientation.tai-19., clock, side='right')-1,
                 0, len(earth_orientation.times)-1)
    times = np.where(covered, times, clock-(earth_orientation.tai[at]-19.))
    quaternions, quality, modes, errors = [], [], Counter(), 0
    for stamp in stamps:
        block = frames[stamp]
        values = struct.unpack('>7f', block[:28])
        if not all(math.isfinite(v) for v in values):
            raise ProcessingError('ATTITUDE_QUATERNION', 'Ancillary quaternion/angular rates must be finite')
        quaternions.append(values[:4])
        status = int.from_bytes(block[36:38], 'big')
        mode, bad = status >> 8, status & 7
        modes[str(mode)] += 1
        errors += bool(bad)
        quality.append(mode == 5 and bad == 0)
    metadata = {'reader': 'S1_RAW_subcommutated_attitude_words_23_41', 'platform': platform,
                'record_count': len(stamps), 'packet_count': packets, 'incomplete_frames': incomplete,
                'aocs_mode_counts': dict(modes), 'pointing_error_epochs': errors, 'accepted_mode': 5,
                'ancillary_timestamp_fraction': '2**-24_GPS_seconds',
                'quaternion_convention_source': 'ESA_EOCFI_NOTE_052_2.1_sections_3.5_and_6.5',
                'simulated_attitude_accepted': False}
    return _compose(times, np.array(quaternions), np.array(quality) & covered,
        earth_orientation, antenna_to_sarf, frame='sarf', source='Original Sentinel-1 RAW ancillary attitude',
        input_paths=paths, max_gap_seconds=max_gap_seconds, metadata=metadata, cancelled=cancelled)
