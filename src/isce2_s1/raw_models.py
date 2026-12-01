"""File-backed antenna models bound to actual selected RAW transmit pulses.

Physical inputs stay local. Beam addresses are never interpreted as angles,
and a cropped aperture midpoint is never substituted for a TOPS zero crossing.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import zipfile
import numpy as np

from .antenna import (AntennaIllumination, AttitudeSeries, BeamPattern,
                      BeamSteeringTable, NominalRollAttitude, _xml, _number,
                      nominal_steering_from_aux_ins)
from .errors import ProcessingError
from .runtime import check_cancelled, sha256_file


def auxiliary_input_paths(path):
    """Resolve XML and SAFE manifest before hashing/reserving outputs."""
    path = Path(path)
    if not path.is_dir():
        return [path]
    candidates = sorted((path/'data').glob('*.xml'))
    if len(candidates) != 1:
        raise ProcessingError('RAW_AUX_LAYOUT', 'Expected one auxiliary XML under data/')
    manifest = path/'manifest.safe'
    return [*candidates, *([manifest] if manifest.is_file() else [])]


def _npz(path, maximum_bytes):
    try:
        with zipfile.ZipFile(path) as archive:
            items = archive.infolist()
            if (len(items) > 32 or len({i.filename for i in items}) != len(items)
                    or sum(i.file_size for i in items) > maximum_bytes):
                raise ProcessingError('RAW_MODEL_MEMORY', 'Model archive exceeds its explicit size limit')
        with np.load(path, allow_pickle=False) as data:
            return {key: data[key] for key in data.files}
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise ProcessingError('RAW_MODEL_FILE', 'Cannot read model NPZ: '+str(exc)) from exc


def _scalar(data, name):
    if name not in data or data[name].ndim != 0:
        raise ProcessingError('RAW_MODEL_FIELD', 'Expected scalar field '+name)
    return data[name].item()


def _check_fields(data, fields):
    if set(data) != set(fields):
        raise ProcessingError('RAW_MODEL_FIELD', 'Model fields must be: '+', '.join(sorted(fields)))


def _load_attitude(path, maximum_bytes):
    data = _npz(path, maximum_bytes)
    required = {'times','quaternions','frame','quaternion_order','source','max_gap_seconds'}
    frame = _scalar(data,'frame')
    _check_fields(data, required|({'antenna_to_body'} if frame == 'body_to_ecef' else set()))
    if _scalar(data,'quaternion_order') != 'xyzw':
        raise ProcessingError('ANTENNA_ATTITUDE_FRAME', 'Quaternions must explicitly use xyzw order')
    kwargs = dict(source=_scalar(data,'source'), max_gap_seconds=_scalar(data,'max_gap_seconds'), input_paths=[path])
    if frame == 'antenna_to_ecef':
        result = AttitudeSeries(data['times'],data['quaternions'],**kwargs)
    elif frame == 'body_to_ecef':
        result = AttitudeSeries.from_body_to_ecef(data['times'],data['quaternions'],data['antenna_to_body'],**kwargs)
    else:
        raise ProcessingError('ANTENNA_ATTITUDE_FRAME', 'Use explicit antenna/body-to-ECEF rotation')
    result.metadata['file_sha256'] = sha256_file(path)
    return result


@dataclass(frozen=True)
class AntennaConfig:
    aux_cal: str | Path
    aux_ins: str | Path
    swath: str
    polarization: str
    valid_from: float
    valid_to: float
    attitude_file: str | Path | None = None
    attitude_model: str = 'measured'
    earth_orientation_file: str | Path | None = None
    antenna_to_body_file: str | Path | None = None
    attitude_raw_paths: tuple[str | Path, ...] | None = None
    attitude_max_gap_seconds: float = 2.
    maximum_eop_gap_seconds: float = 172800.
    attitude_allow_interpolated: bool = True
    maximum_attitude_packets: int = 2_000_000
    steering_file: str | Path | None = None
    steering_model: str = 'beam_address'
    reference_range_m: float | None = None
    minimum_relative_power: float = 0.
    maximum_evaluations: int = 2_000_000
    maximum_model_bytes: int = 64*1024**2
    look_side: str = 'right'

    @property
    def input_paths(self):
        return [*auxiliary_input_paths(self.aux_cal), *auxiliary_input_paths(self.aux_ins),
                *([Path(self.attitude_file)] if self.attitude_file is not None else []),
                *([Path(self.earth_orientation_file)] if self.earth_orientation_file is not None else []),
                *([Path(self.antenna_to_body_file)] if self.antenna_to_body_file is not None else []),
                *([Path(p) for p in self.attitude_raw_paths] if self.attitude_raw_paths is not None else []),
                *([Path(self.steering_file)] if self.steering_file is not None else [])]

    def validate(self):
        if self.attitude_model not in {'measured','nominal_roll','cpod','raw'}:
            raise ProcessingError('ANTENNA_CONFIG', 'Unknown attitude_model')
        if (self.attitude_file is None) != (self.attitude_model in {'nominal_roll','raw'}):
            raise ProcessingError('ANTENNA_CONFIG', 'Measured NPZ and CPOD attitude require attitude_file')
        celestial=self.attitude_model in {'cpod','raw'}
        if (self.earth_orientation_file is not None)!=celestial or (self.antenna_to_body_file is not None)!=celestial:
            raise ProcessingError('ANTENNA_CONFIG', 'CPOD/RAW celestial attitude requires Earth orientation and a measured mount file')
        if self.attitude_model=='raw':
            if not isinstance(self.attitude_raw_paths,(list,tuple)) or not self.attitude_raw_paths:
                raise ProcessingError('ANTENNA_CONFIG', 'RAW attitude requires a nonempty actual packet-file list')
        elif self.attitude_raw_paths is not None:
            raise ProcessingError('ANTENNA_CONFIG', 'attitude_raw_paths is used only by the RAW attitude model')
        for name in ('attitude_max_gap_seconds','maximum_eop_gap_seconds'):
            value=getattr(self,name)
            if not np.isfinite(value) or value<=0:
                raise ProcessingError('ANTENNA_CONFIG',name+' must be positive finite seconds')
        if not isinstance(self.attitude_allow_interpolated,bool):
            raise ProcessingError('ANTENNA_CONFIG','attitude_allow_interpolated must be Boolean')
        if isinstance(self.maximum_attitude_packets,bool) or not isinstance(self.maximum_attitude_packets,int) or self.maximum_attitude_packets<1:
            raise ProcessingError('ANTENNA_CONFIG','maximum_attitude_packets must be a positive integer')
        if self.steering_model not in {'beam_address','nominal_timeline','time_series','unsteered'}:
            raise ProcessingError('ANTENNA_CONFIG', 'Unknown physical steering model')
        if (self.steering_file is None) != (self.steering_model == 'unsteered'):
            raise ProcessingError('ANTENNA_CONFIG', 'Steered acquisitions require a physical steering file')
        if self.look_side not in {'right','left'}:
            raise ProcessingError('ANTENNA_CONFIG', 'look_side must be right or left')
        if isinstance(self.maximum_model_bytes,bool) or not isinstance(self.maximum_model_bytes,int) or self.maximum_model_bytes < 1024:
            raise ProcessingError('ANTENNA_CONFIG', 'maximum_model_bytes must be an integer of at least1024')

    def build(self, selected_pulses, pulse_times, positions, orbit, *, platform, cancelled=None):
        self.validate(); check_cancelled(cancelled)
        if not selected_pulses or len(selected_pulses) != len(pulse_times):
            raise ProcessingError('ANTENNA_PULSES', 'Selected transmit pulses must match the timing vector')
        for path in (self.aux_ins,self.aux_cal):
            filename=auxiliary_input_paths(path)[0].name.lower()
            if filename.startswith(('s1a-','s1b-','s1c-','s1d-')) and not filename.startswith(platform.lower()+'-'):
                raise ProcessingError('ANTENNA_IDENTITY','Auxiliary mission filename differs from the RAW platform')
        root, _, _ = _xml(self.aux_ins,'auxiliaryInstrument',cancelled=cancelled)
        mapping = {}
        for timeline in root.findall('timelineList/timeline'):
            ecc = timeline.findtext('eccNumber')
            for row in timeline.findall('swathMapList/swathMap'):
                key = (ecc,row.findtext('swathNumber'))
                if key in mapping:
                    raise ProcessingError('ANTENNA_IDENTITY', 'Duplicate ECC/swath mapping in AUX_INS')
                mapping[key] = row.findtext('swath')
        for pulse in selected_pulses:
            check_cancelled(cancelled)
            packet = pulse.transmit_packet
            ecc = str(int(packet.secondary.fixed_ancillary_data.ecc_num))
            pol = ('V' if int(packet.configuration.sas.polarization) >= 4 else 'H')+('V' if pulse.packet.rx_channel == 0 else 'H')
            if mapping.get((ecc,str(packet.swath_number))) != self.swath or pol != self.polarization:
                raise ProcessingError('ANTENNA_IDENTITY', 'Selected echo channel differs from the antenna configuration')
        pattern = BeamPattern.from_aux_cal(self.aux_cal,swath=self.swath,polarization=self.polarization,
            platform=platform,valid_from=self.valid_from,valid_to=self.valid_to,cancelled=cancelled)
        if self.attitude_model=='measured':
            attitude=_load_attitude(self.attitude_file,self.maximum_model_bytes)
        elif self.attitude_model=='nominal_roll':
            attitude=NominalRollAttitude.from_aux_ins(self.aux_ins,orbit,look_side=self.look_side,cancelled=cancelled)
        else:
            from .attitude import (EarthOrientationSeries,load_antenna_mount,
                                   build_cpod_attitude,build_raw_attitude)
            eop=EarthOrientationSeries.load(self.earth_orientation_file,max_gap_seconds=self.maximum_eop_gap_seconds,
                                           maximum_bytes=self.maximum_model_bytes)
            frame='srf' if self.attitude_model=='cpod' else 'sarf'
            mount=load_antenna_mount(self.antenna_to_body_file,expected_frame=frame,maximum_bytes=self.maximum_model_bytes)
            maximum_records=max(2,min(1_000_000,self.maximum_model_bytes//512))
            if self.attitude_model=='cpod':
                attitude=build_cpod_attitude(self.attitude_file,earth_orientation=eop,antenna_to_srf=mount,
                    max_gap_seconds=self.attitude_max_gap_seconds,platform=platform,
                    allow_interpolated=self.attitude_allow_interpolated,cancelled=cancelled,
                    maximum_records=maximum_records,maximum_bytes=self.maximum_model_bytes)
            else:
                attitude=build_raw_attitude(self.attitude_raw_paths,earth_orientation=eop,antenna_to_sarf=mount,
                    max_gap_seconds=self.attitude_max_gap_seconds,platform=platform,cancelled=cancelled,
                    maximum_packets=self.maximum_attitude_packets,maximum_records=maximum_records)
        t = np.asarray(pulse_times,float)
        if self.steering_model == 'unsteered':
            rows = [r for r in root.findall('swathParamsList/swathParams') if r.findtext('swath') == self.swath]
            if len(rows) != 1 or _number(rows[0],'radarParams/azimuthSteeringRate') != 0:
                raise ProcessingError('ANTENNA_STEERING', 'Unsteered selection requires an actual zero AUX_INS steering rate')
            angles = np.zeros(t.shape)
            steering_metadata = {'source':'AUX_INS zero azimuthSteeringRate','model':'unsteered'}
        else:
            data = _npz(self.steering_file,self.maximum_model_bytes)
            source = _scalar(data,'source')
            if not isinstance(source,str) or not source.strip():
                raise ProcessingError('ANTENNA_PROVENANCE', 'Steering source must identify its measurement/timeline')
            steering_metadata = {'source':source,'model':self.steering_model,'file_sha256':sha256_file(self.steering_file)}
            if self.steering_model == 'beam_address':
                _check_fields(data,{'addresses','angles_deg','source','valid_from','valid_to'})
                table = BeamSteeringTable(data['addresses'],data['angles_deg'],source=source,
                    valid_from=_scalar(data,'valid_from'),valid_to=_scalar(data,'valid_to'))
                codes = np.array([int(p.transmit_packet.configuration.sas.get_azimuth_beam_address()) for p in selected_pulses])
                angles,supported = table.lookup(codes,t)
                steering_metadata['table'] = table.metadata
            elif self.steering_model == 'nominal_timeline':
                _check_fields(data,{'starts','stops','zero_crossings','source'})
                starts,stops,zeros = [np.asarray(data[k],float) for k in ('starts','stops','zero_crossings')]
                if (starts.ndim != 1 or not len(starts) or stops.shape != starts.shape or zeros.shape != starts.shape
                        or not all(np.all(np.isfinite(x)) for x in (starts,stops,zeros))
                        or np.any(stops <= starts) or np.any(starts[1:] < stops[:-1])
                        or np.any(zeros < starts) or np.any(zeros > stops)):
                    raise ProcessingError('ANTENNA_STEERING', 'Timeline needs ordered nonoverlapping intervals and actual zero crossings')
                at = np.clip(np.searchsorted(starts,t,side='right')-1,0,len(starts)-1)
                supported = (t >= starts[at]) & (t < stops[at])
                angles = np.full(t.shape,np.nan)
                angles[supported],law = nominal_steering_from_aux_ins(self.aux_ins,self.swath,t[supported],zeros[at[supported]],cancelled=cancelled)
                steering_metadata['law'] = law
            else:
                _check_fields(data,{'times','angles_deg','source','max_gap_seconds'})
                knots,values = np.asarray(data['times'],float),np.asarray(data['angles_deg'],float)
                gap = float(_scalar(data,'max_gap_seconds'))
                if (knots.ndim != 1 or len(knots)<2 or values.shape!=knots.shape or np.any(np.diff(knots)<=0)
                        or not np.all(np.isfinite(knots)) or not np.all(np.isfinite(values))
                        or np.any(abs(values)>=90) or not np.isfinite(gap) or gap<=0):
                    raise ProcessingError('ANTENNA_STEERING', 'Invalid measured steering time series')
                at = np.clip(np.searchsorted(knots,t,side='right')-1,0,len(knots)-2)
                exact = (t==knots[at])|(t==knots[at+1])
                supported = (t>=knots[0])&(t<=knots[-1])&((knots[at+1]-knots[at]<=gap)|exact)
                angles = np.where(supported,np.interp(t,knots,values),np.nan)
                steering_metadata['max_gap_seconds'] = gap
            steering_metadata['supported_pulses'] = int(supported.sum())
        result = AntennaIllumination(pattern,attitude,t,positions,steering_angles_deg=angles,
            steering_source=steering_metadata['source'],reference_range_m=self.reference_range_m,
            minimum_relative_power=self.minimum_relative_power,maximum_evaluations=self.maximum_evaluations,
            cancelled=cancelled,input_paths=self.input_paths)
        result.metadata['steering'] = steering_metadata
        result.metadata['file_model_limits']={'maximum_model_bytes':self.maximum_model_bytes,
            'maximum_attitude_packets':self.maximum_attitude_packets,
            'attitude_max_gap_seconds':self.attitude_max_gap_seconds,
            'maximum_eop_gap_seconds':self.maximum_eop_gap_seconds}
        check_cancelled(cancelled)
        return result
