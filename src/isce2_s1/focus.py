"""Bounded RAW SAR range compression and time-domain backprojection.

Backprojection focuses directly onto the caller's ECEF/DEM ground grid. The
geometric propagation phase is removed by the matched filter, so these complex
products must not be flattened a second time. Calibration is explicit.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
import ctypes
import math
import shutil
import time

import numpy as np
from scipy.fft import fft, ifft, next_fast_len

from . import __version__
from ._native import select_backend
from .acceptance import engine_fingerprint, prepare_qualification, finalize_qualification
from .errors import ProcessingError
from .geometry import RegularDEM, geo2rdr, incidence_angle, llh_to_ecef
from .raw import (RawSelection, S1AB_LATCH_TO_TX_SECONDS, iter_raw_packets,
                  iter_resolved_pulses)
from .runtime import (Deadline, assert_inputs_unchanged, check_cancelled,
                      close_memmaps, input_fingerprints, managed_memmaps,
                      reserve_output, sha256_file, track_memmap, write_json)
from .safe import parse_eof
from .orbit import Orbit


@dataclass(frozen=True)
class FocusConfig:
    carrier_frequency_hz: float = 5.405e9
    half_width: int = 32
    point_tile: int = 512
    pulse_tile: int = 128
    minimum_pulses: int = 16
    memory_limit_mb: int = 1024
    maximum_packets: int = 2_000_000
    maximum_selected_pulses: int = 100_000
    maximum_evaluations: int = 10_000_000_000
    bistatic_motion: bool = True
    gps_utc_offset_seconds: int | None = None
    datation_reference: str = 'instrument_latch'
    instrument_latch_to_tx_seconds: float | None = None
    timeout_seconds: float | None = None

    def validate(self):
        for name in ('half_width','point_tile','pulse_tile','minimum_pulses','memory_limit_mb',
                     'maximum_packets','maximum_selected_pulses','maximum_evaluations'):
            value = getattr(self,name)
            if isinstance(value,bool) or not isinstance(value,int) or value < 1:
                raise ProcessingError('FOCUS_CONFIG', name+' must be a positive integer')
        if not 2 <= self.half_width <= 32 or self.memory_limit_mb < 64:
            raise ProcessingError('FOCUS_CONFIG','Sinc width must be 2..32 and memory budget at least 64 MiB')
        if not np.isfinite(self.carrier_frequency_hz) or self.carrier_frequency_hz <= 0:
            raise ProcessingError('FOCUS_CONFIG','Carrier frequency must be positive Hz')
        if not isinstance(self.bistatic_motion,bool):
            raise ProcessingError('FOCUS_CONFIG','bistatic_motion must be Boolean')
        if self.datation_reference not in {'instrument_latch','receive_window_start','transmit_start'}:
            raise ProcessingError('FOCUS_CONFIG','Unknown datation reference')
        if self.instrument_latch_to_tx_seconds is not None and (isinstance(self.instrument_latch_to_tx_seconds,bool) or not np.isfinite(self.instrument_latch_to_tx_seconds)):
            raise ProcessingError('FOCUS_CONFIG','Latch-to-transmit offset must be finite seconds')
        if self.timeout_seconds is not None and (not np.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0):
            raise ProcessingError('FOCUS_CONFIG','Timeout must be positive seconds')


def chirp_replica(sample_rate, duration, start_frequency, chirp_rate, *, window=None):
    """Sample the causal transmit chirp, with phase zero at pulse start."""
    values = (sample_rate,duration,start_frequency,chirp_rate)
    if not all(np.isfinite(v) for v in values) or sample_rate <= 0 or duration <= 0:
        raise ProcessingError('CHIRP_CONFIG','Invalid chirp parameters')
    count = int(math.ceil(sample_rate*duration))
    if not 2 <= count <= 2_000_000:
        raise ProcessingError('CHIRP_SIZE','Invalid sampled chirp length')
    if max(abs(start_frequency),abs(start_frequency+chirp_rate*duration)) > sample_rate/2*(1+1e-9):
        raise ProcessingError('CHIRP_ALIAS','Chirp exceeds the sampled Nyquist band')
    t = np.arange(count,dtype=np.float64)/sample_rate
    result = np.exp(2j*np.pi*(start_frequency*t+.5*chirp_rate*t*t))
    if window is not None:
        weights = np.asarray(window,float)
        if weights.shape != (count,) or not np.all(np.isfinite(weights)) or np.any(weights < 0):
            raise ProcessingError('CHIRP_WINDOW','Window must contain nonnegative finite pulse weights')
        result *= weights
    return result.astype(np.complex64)


def range_compress(raw, replica, *, valid=None):
    """Linear matched filtering with zero-lag output, never circular wraparound.

    Returned index n is the hypothesized chirp-start delay n/sample_rate.
    A full replica must fit inside valid acquired data for an output to be valid.
    The normalization preserves unit target amplitude for a matched replica.
    """
    raw, replica = np.asarray(raw), np.asarray(replica)
    if raw.ndim != 1 or replica.ndim != 1 or not np.iscomplexobj(raw) or not np.iscomplexobj(replica):
        raise ProcessingError('RANGE_COMPRESSION_SHAPE','Expected complex raw and replica vectors')
    if not 2 <= replica.size <= raw.size or not np.all(np.isfinite(replica)):
        raise ProcessingError('RANGE_REPLICA','Replica must be finite and fit within the receive window')
    energy = float(np.vdot(replica,replica).real)
    if energy <= 0:
        raise ProcessingError('RANGE_REPLICA','Replica energy must be positive')
    good = np.isfinite(raw)
    if valid is not None:
        if np.shape(valid) != raw.shape:
            raise ProcessingError('RANGE_MASK','Raw mask shape differs')
        good &= np.asarray(valid,bool)
    nfft = next_fast_len(raw.size+replica.size-1)
    transformed = fft(np.where(good,raw,0),nfft)*fft(np.conj(replica[::-1]),nfft)
    output = ifft(transformed)[replica.size-1:replica.size-1+raw.size]/energy
    invalid = np.concatenate(([0],np.cumsum(~good,dtype=np.int64)))
    full = raw.size-replica.size+1
    mask = np.zeros(raw.size,bool)
    mask[:full] = (invalid[replica.size:]-invalid[:-replica.size]) == 0
    return np.where(mask,output,0).astype(np.complex64),mask


def backproject(compressed, valid, positions, velocities, accelerations,
                delay_start, sample_rate, points, *, carrier_frequency_hz,
                range_carrier_hz=0., pulse_weights=None, config=None, cancelled=None,
                progress=None, antenna=None, return_diagnostics=False,
                range_noise_covariance=None, radiometric_model=None):
    """Focus range-compressed pulses on arbitrary fixed ECEF target coordinates.

    `positions`, `velocities`, `accelerations` are transmit-time ECEF states.
    Bistatic mode uses a second-order receive trajectory over the millisecond
    flight interval and rotates Earth-fixed coordinates during propagation.
    An antenna model supplies the complex forward voltage response for each
    pulse/point tile. The native weighted least-squares estimate corrects both
    antenna phase and amplitude, excluding unsupported observations. The
    optional fourth return value records the actual normalization and weight
    moments; it does not automatically establish absolute radiometric units.
    """
    config = FocusConfig(carrier_frequency_hz=carrier_frequency_hz) if config is None else config
    config.validate()
    if not np.isfinite(carrier_frequency_hz) or carrier_frequency_hz <= 0:
        raise ProcessingError('FOCUS_CONFIG','Carrier frequency must be positive')
    source=np.asarray(compressed);mask=np.asarray(valid)
    if source.ndim != 2 or not np.iscomplexobj(source) or mask.shape != source.shape or min(source.shape)<1:
        raise ProcessingError('FOCUS_ARRAYS','Compressed data and validity must be matching 2-D arrays')
    pulses,samples=source.shape
    xyz=np.asarray(points,dtype=np.float64)
    if xyz.ndim < 2 or xyz.shape[-1] != 3:
        raise ProcessingError('FOCUS_GRID','Targets need ECEF coordinates in the last dimension')
    shape=xyz.shape[:-1];xyz=np.ascontiguousarray(xyz.reshape(-1,3))
    if pulses > config.maximum_selected_pulses or pulses*len(xyz)>config.maximum_evaluations:
        raise ProcessingError('FOCUS_RESOURCE_LIMIT','Backprojection exceeds explicit pulse/evaluation budget')
    states=[]
    for value in (positions,velocities,accelerations):
        value=np.ascontiguousarray(value,dtype=np.float64)
        if value.shape != (pulses,3) or not np.all(np.isfinite(value)):
            raise ProcessingError('FOCUS_ORBIT','State vectors must be finite (pulses,3) arrays')
        states.append(value)
    vectors=[]
    for value in (delay_start,sample_rate,range_carrier_hz,1. if pulse_weights is None else pulse_weights):
        try:value=np.ascontiguousarray(np.broadcast_to(np.asarray(value,float),(pulses,)))
        except ValueError as exc:raise ProcessingError('FOCUS_TIMING','Per-pulse parameter shape differs') from exc
        if not np.all(np.isfinite(value)):
            raise ProcessingError('FOCUS_TIMING','Pulse timing/frequency/weights must be finite')
        vectors.append(value)
    if np.any(vectors[1]<=0) or np.any(vectors[3]<0):
        raise ProcessingError('FOCUS_TIMING','Sample rates must be positive and weights nonnegative')
    covariance=None
    if radiometric_model is not None and (antenna is None or not callable(getattr(radiometric_model,'evaluate',None))):
        raise ProcessingError('FOCUS_RADIOMETRY','Radiometry requires antenna illumination and a bound model')
    if range_noise_covariance is not None:
        if antenna is None:
            raise ProcessingError('FOCUS_NOISE_MODEL','Range covariance requires an explicit antenna model')
        covariance=np.asarray(range_noise_covariance)
        if (covariance.shape!=(pulses,2*config.half_width) or not np.iscomplexobj(covariance) or
                not np.all(np.isfinite(covariance)) or np.any(covariance[:,0].real<=0) or
                np.any(abs(covariance[:,0].imag)>1e-12*covariance[:,0].real)):
            raise ProcessingError('FOCUS_NOISE_MODEL','Expected finite per-pulse normalized replica covariance with positive real zero lag')
        covariance=np.ascontiguousarray(covariance,dtype=np.complex128)
    budget=config.memory_limit_mb*1024**2
    if (xyz.nbytes+len(xyz)*80+config.pulse_tile*samples*9+
            (config.pulse_tile*config.point_tile*48 if antenna is not None else 0)+
            (covariance.nbytes if covariance is not None else 0)) > budget:
        raise ProcessingError('FOCUS_MEMORY','Reduce pulse_tile/grid or increase the explicit memory budget')
    library=select_backend('native')
    symbol='s1_backproject_calibrated' if antenna is not None else 's1_backproject'
    if not hasattr(library,symbol):
        raise ProcessingError('NATIVE_RAW_ABI_MISSING','Rebuild native library with focusing support')
    if antenna is not None and not callable(getattr(antenna,'evaluate',None)):
        raise ProcessingError('FOCUS_ANTENNA','An antenna model must implement evaluate(pulse_slice, points)')
    fptr=ctypes.POINTER(ctypes.c_float);dptr=ctypes.POINTER(ctypes.c_double)
    bptr=ctypes.POINTER(ctypes.c_uint8);uptr=ctypes.POINTER(ctypes.c_uint32)
    function=getattr(library,symbol)
    common_types=[ctypes.c_int64,ctypes.c_int64,fptr,bptr,*([dptr]*7),
                  ctypes.c_int64,dptr,ctypes.c_double,ctypes.c_int32,ctypes.c_int32]
    function.argtypes=common_types+([fptr,bptr,fptr,uptr,dptr,dptr,dptr,dptr,dptr,dptr,dptr,dptr,dptr,dptr]
                                  if antenna is not None else [fptr,uptr,dptr])
    function.restype=ctypes.c_int
    total=np.zeros(len(xyz),np.complex128);counts=np.zeros(len(xyz),np.uint32);weights=np.zeros(len(xyz),float)
    noise_weights=np.zeros(len(xyz),float)
    raw_noise=np.zeros(len(xyz),float) if covariance is not None else None
    reference_noise=np.zeros(len(xyz),float) if covariance is not None else None
    reference_noise_available=True
    psf_area_sum=np.zeros(len(xyz),float) if radiometric_model is not None else None
    rcs_gain_sum=np.zeros(len(xyz),float) if radiometric_model is not None else None
    for p0 in range(0,pulses,config.pulse_tile):
        check_cancelled(cancelled);p1=min(pulses,p0+config.pulse_tile)
        block=np.ascontiguousarray(source[p0:p1],dtype=np.complex64)
        valid_block=np.ascontiguousarray(mask[p0:p1],dtype=np.uint8)
        parameters=[np.ascontiguousarray(a[p0:p1]) for a in states+vectors]
        covariance_block=np.ascontiguousarray(covariance[p0:p1]) if covariance is not None else None
        for x0 in range(0,len(xyz),config.point_tile):
            check_cancelled(cancelled);x1=min(len(xyz),x0+config.point_tile)
            values=np.empty(x1-x0,np.complex64);support=np.empty(x1-x0,np.uint32);den=np.empty(x1-x0,float)
            arguments=[p1-p0,samples,block.ctypes.data_as(fptr),valid_block.ctypes.data_as(bptr),
                *[a.ctypes.data_as(dptr) for a in parameters],x1-x0,xyz[x0:x1].ctypes.data_as(dptr),
                carrier_frequency_hz,config.half_width,int(config.bistatic_motion)]
            if antenna is not None:
                evaluated=antenna.evaluate(slice(p0,p1),xyz[x0:x1])
                response=np.asarray(evaluated.response)
                illumination=np.asarray(evaluated.valid)
                expected=(p1-p0,x1-x0)
                if (response.shape!=expected or illumination.shape!=expected or
                        not np.iscomplexobj(response) or illumination.dtype.kind not in 'bu'):
                    raise ProcessingError('FOCUS_ANTENNA','Response and validity must match the pulse/point tile')
                illumination=illumination.astype(bool,copy=False)
                if not np.all(np.isfinite(response[illumination])):
                    raise ProcessingError('FOCUS_ANTENNA','Supported antenna response must be finite')
                response=np.ascontiguousarray(np.where(illumination,response,0),dtype=np.complex64)
                illumination=np.ascontiguousarray(illumination,dtype=np.uint8)
                if not np.all(np.isfinite(response)):
                    raise ProcessingError('FOCUS_ANTENNA','Antenna response exceeds complex64 dynamic range')
                noise_den=np.empty(x1-x0,float)
                raw_noise_block=np.empty(x1-x0,float) if covariance is not None else None
                reference_noise_block=None;reference_power=None
                if covariance is not None and getattr(evaluated,'reference_input_power',None) is not None:
                    reference_power=np.asarray(evaluated.reference_input_power,float)
                    if (reference_power.shape!=expected or not np.all(np.isfinite(reference_power[illumination>0])) or
                            np.any(reference_power[illumination>0]<0)):
                        raise ProcessingError('FOCUS_NOISE_MODEL','Reference-input power must match actual supported observations')
                    reference_power=np.ascontiguousarray(np.where(illumination,reference_power,0))
                    reference_noise_block=np.empty(x1-x0,float)
                elif covariance is not None:
                    reference_noise_available=False
                psf_area_block=None;psf_area_weights=None;rcs_gain_weights=None;rcs_gain_block=None
                if radiometric_model is not None:
                    area_sample=radiometric_model.evaluate(slice(p0,p1),xyz[x0:x1],antenna_sample=evaluated)
                    area_valid=np.asarray(area_sample.valid)
                    if area_valid.shape!=expected or area_valid.dtype.kind!='b':
                        raise ProcessingError('FOCUS_RADIOMETRY','Radiometric validity must match the pulse/point tile')
                    illumination=np.ascontiguousarray((illumination>0)&area_valid,dtype=np.uint8)
                    response[illumination==0]=0
                    psf_area_weights=np.asarray(area_sample.psf_area_weight,float)
                    if (psf_area_weights.shape!=expected or
                            not np.all(np.isfinite(psf_area_weights[illumination>0])) or
                            np.any(psf_area_weights[illumination>0]<0)):
                        raise ProcessingError('FOCUS_RADIOMETRY','Radiometric PSF-area weights must match supported observations')
                    psf_area_weights=np.ascontiguousarray(np.where(illumination,psf_area_weights,0))
                    psf_area_block=np.empty(x1-x0,float)
                    rcs_gain_weights=np.asarray(area_sample.rcs_amplitude_gain,float)
                    if (rcs_gain_weights.shape!=expected or
                            not np.all(np.isfinite(rcs_gain_weights[illumination>0])) or
                            np.any(rcs_gain_weights[illumination>0]<=0)):
                        raise ProcessingError('FOCUS_RADIOMETRY','RCS amplitude gains must be positive on supported observations')
                    rcs_gain_weights=np.ascontiguousarray(np.where(illumination,rcs_gain_weights,0))
                    rcs_gain_block=np.empty(x1-x0,float)
                arguments.extend([response.ctypes.data_as(fptr),illumination.ctypes.data_as(bptr),
                    values.ctypes.data_as(fptr),support.ctypes.data_as(uptr),den.ctypes.data_as(dptr),
                    noise_den.ctypes.data_as(dptr),
                    covariance_block.ctypes.data_as(dptr) if covariance_block is not None else None,
                    reference_power.ctypes.data_as(dptr) if reference_power is not None else None,
                    raw_noise_block.ctypes.data_as(dptr) if raw_noise_block is not None else None,
                    reference_noise_block.ctypes.data_as(dptr) if reference_noise_block is not None else None,
                    psf_area_weights.ctypes.data_as(dptr) if psf_area_weights is not None else None,
                    psf_area_block.ctypes.data_as(dptr) if psf_area_block is not None else None,
                    rcs_gain_weights.ctypes.data_as(dptr) if rcs_gain_weights is not None else None,
                    rcs_gain_block.ctypes.data_as(dptr) if rcs_gain_block is not None else None])
            else:
                arguments.extend([values.ctypes.data_as(fptr),support.ctypes.data_as(uptr),den.ctypes.data_as(dptr)])
            status=function(*arguments)
            if status:
                raise ProcessingError('NATIVE_FOCUS_ERROR',f'Native backprojection returned {status}')
            total[x0:x1]+=values*den;counts[x0:x1]+=support;weights[x0:x1]+=den
            if antenna is not None:noise_weights[x0:x1]+=noise_den
            if covariance is not None:
                raw_noise[x0:x1]+=raw_noise_block
                if reference_noise_block is not None:reference_noise[x0:x1]+=reference_noise_block
            if radiometric_model is not None:
                psf_area_sum[x0:x1]+=psf_area_block;rcs_gain_sum[x0:x1]+=rcs_gain_block
        if progress:progress({'stage':'raw_backprojection','completed_pulses':p1,'total_pulses':pulses})
    good=(counts>=config.minimum_pulses)&(weights>0)
    output=np.zeros(len(xyz),np.complex64);output[good]=(total[good]/weights[good]).astype(np.complex64)
    result=(output.reshape(shape),good.reshape(shape),counts.reshape(shape))
    if return_diagnostics:
        result+=({'normalization':weights.reshape(shape),
                  'noise_weight_sum':noise_weights.reshape(shape) if antenna is not None else None,
                  'normalization_definition':'sum(pulse_weight*abs(forward_voltage_response)**2)',
                  'noise_weight_definition':'sum(pulse_weight**2*abs(forward_voltage_response)**2); excludes range/interpolation covariance',
                  'raw_operator_noise_energy':raw_noise.reshape(shape) if raw_noise is not None else None,
                  'reference_operator_noise_energy':reference_noise.reshape(shape) if covariance is not None and reference_noise_available else None,
                  'noise_covariance_definition':'actual normalized replica autocovariance and fractional-delay carrier-aware sinc coefficients',
                  'psf_area_numerator':psf_area_sum.reshape(shape) if psf_area_sum is not None else None,
                  'rcs_gain_numerator':rcs_gain_sum.reshape(shape) if rcs_gain_sum is not None else None,
                  'antenna_applied':antenna is not None},)
    return result


def _bound_antenna_channel_identity(antenna, resolved, aux_ins, platform, *, cancelled=None):
    """Bind a preconstructed pattern to actual transmitter and receiver headers.

    A packet swath number is an instrument code; only the original AUX_INS
    ECC/swath map may translate it to the named physical pattern swath.
    """
    from .antenna import _xml
    if antenna.pattern.platform != platform:
        raise ProcessingError('RAW_ANTENNA_BINDING','Antenna platform differs from the actual RAW platform')
    for pulse in resolved:
        tx = pulse.transmit_packet
        polarization = ('V' if int(tx.configuration.sas.polarization)>=4 else 'H') + ('V' if pulse.packet.rx_channel==0 else 'H')
        if polarization != antenna.pattern.polarization:
            raise ProcessingError('RAW_ANTENNA_BINDING','Antenna polarization differs from the actual transmit/receive channel')
    if aux_ins is None:
        raise ProcessingError('RAW_ANTENNA_IDENTITY_REQUIRED',
            'A direct antenna model needs the original AUX_INS channel map; use AntennaConfig or internal_calibration with AUX_INS')
    auxiliary,source,digest = _xml(aux_ins,'auxiliaryInstrument',cancelled=cancelled)
    mapping = {}
    for timeline in auxiliary.findall('timelineList/timeline'):
        ecc = timeline.findtext('eccNumber')
        for row in timeline.findall('swathMapList/swathMap'):
            key = (ecc,row.findtext('swathNumber'))
            if key in mapping:
                raise ProcessingError('RAW_ANTENNA_BINDING','Duplicate ECC/swath mapping in AUX_INS')
            mapping[key] = row.findtext('swath')
    channels = set()
    for pulse in resolved:
        tx = pulse.transmit_packet
        key = (str(int(tx.secondary.fixed_ancillary_data.ecc_num)),str(tx.swath_number))
        if mapping.get(key) != antenna.pattern.swath:
            raise ProcessingError('RAW_ANTENNA_BINDING','Antenna swath differs from the actual AUX_INS transmitter mapping')
        channels.add((*key,int(pulse.packet.rx_channel)))
    return {'source':'actual transmit packet ECC/swath and receive channel',
            'aux_ins_sha256':digest,'aux_ins_path':str(source),
            'channels':[list(channel) for channel in sorted(channels)],
            'swath':antenna.pattern.swath,'polarization':antenna.pattern.polarization}


@managed_memmaps
def focus_raw(path, orbit, dem, output_directory, *, platform, latitudes, longitudes,
              selection=None, config=None, calibration=None, qualification_policy=None,
              qualification_evidence=None, cancelled=None, progress=None,
              internal_calibration=None, calibration_raw_paths=None,
              antenna=None, radiometry=None):
    """Decode, compress and focus a selected RAW acquisition in the host process.

    Calibration can provide a measured replica at `sample_rate_hz`, a nonzero
    complex per-pulse `instrument_gain`, `range_delay_bias_seconds` (positive
    adds to the captured fast-time origin), and `transmit_time_bias_seconds`
    (positive adds to absolute transmit UTC). Its provenance is mandatory.
    Optional `range_carrier_hz` overrides the per-pulse interpolation carrier.
    ``internal_calibration`` selects automatic reconstruction from the actual
    calibration packets and original AUX_INS/AUX_PP1 parameters. Optional
    ``calibration_raw_paths`` supplies split initial/final calibration files.
    It is mutually exclusive with externally supplied ``calibration`` values.
    Antenna and radiometry models act on this processor's actual operator.
    """
    config=FocusConfig() if config is None else config;config.validate()
    selection=RawSelection() if selection is None else selection;selection.validate()
    from .raw_models import AntennaConfig, auxiliary_input_paths
    from .antenna import AntennaIllumination
    from .radiometry import AuxRadiometricConfig
    try:
        if isinstance(antenna,dict):antenna=AntennaConfig(**antenna)
        if isinstance(radiometry,dict):radiometry=AuxRadiometricConfig(**radiometry)
    except (TypeError,ValueError) as exc:
        raise ProcessingError('RAW_MODEL_CONFIG','Malformed antenna/radiometric configuration') from exc
    if antenna is not None and not isinstance(antenna,(AntennaConfig,AntennaIllumination)):
        raise ProcessingError('RAW_MODEL_CONFIG','Antenna must be an AntennaConfig or a bound AntennaIllumination')
    if isinstance(antenna,AntennaConfig):
        antenna.validate()
        antenna=replace(antenna,maximum_model_bytes=min(antenna.maximum_model_bytes,
                                                       config.memory_limit_mb*1024**2//8))
    if radiometry is not None:
        if not isinstance(radiometry,AuxRadiometricConfig) or antenna is None:
            raise ProcessingError('RAW_MODEL_CONFIG','Radiometry requires AuxRadiometricConfig and an antenna model')
        radiometry.validate()
        if internal_calibration is None and (not isinstance(calibration,dict) or not {'replica','instrument_gain'}.issubset(calibration)):
            raise ProcessingError('RAW_RADIOMETRY_CALIBRATION','Radiometry requires automatic internal calibration or a measured replica and instrument gain')
    capabilities=['raw_focusing','geometry']
    internal_config=None
    if internal_calibration is not None:
        from .raw_calibration import InternalCalibrationConfig
        if calibration is not None:
            raise ProcessingError('RAW_CALIBRATION_CONFLICT','Select automatic internal calibration or external values, not both')
        try:
            internal_config=(InternalCalibrationConfig(**internal_calibration)
                             if isinstance(internal_calibration,dict) else internal_calibration)
        except (TypeError,ValueError) as exc:
            raise ProcessingError('RAW_CALIBRATION','Invalid internal calibration configuration') from exc
        if not isinstance(internal_config,InternalCalibrationConfig):
            raise ProcessingError('RAW_CALIBRATION','Expected InternalCalibrationConfig or its field mapping')
        internal_config.validate()
        if internal_config.memory_limit_mb > config.memory_limit_mb:
            internal_config=replace(internal_config,memory_limit_mb=config.memory_limit_mb)
        capabilities+=['internal_calibration_gain','internal_calibration_delay','internal_calibration_replica']
    elif calibration_raw_paths is not None:
        raise ProcessingError('RAW_CALIBRATION','Calibration RAW paths require internal calibration options')
    antenna_aux_ins = (antenna.aux_ins if isinstance(antenna,AntennaConfig) else
                       internal_config.aux_ins if internal_config is not None else None)
    if antenna is not None:capabilities.append('antenna_illumination')
    if radiometry is not None:capabilities.append('radiometry')
    if qualification_evidence is not None and qualification_policy is None:
        raise ProcessingError('QUALIFICATION_POLICY_MISSING','Evidence requires an independently supplied pre-run policy')
    qualification=(prepare_qualification(qualification_policy,capabilities) if qualification_policy is not None else None)
    engine_identity=engine_fingerprint()
    if selection.signal_type != 0:
        raise ProcessingError('RAW_NOT_ECHO','Only echo packets can form a focused ground image')
    deadline=Deadline(cancelled,config.timeout_seconds)
    terrain=RegularDEM.load(dem) if isinstance(dem,(str,Path)) else dem
    orbit_path=Path(orbit) if isinstance(orbit,(str,Path)) else None
    orbit=parse_eof(orbit_path) if orbit_path else orbit
    if not isinstance(terrain,RegularDEM) or not isinstance(orbit,Orbit):
        raise ProcessingError('RAW_GEOMETRY','A regular ellipsoidal DEM and explicit precise orbit are required')
    lat,lon=np.asarray(latitudes,float),np.asarray(longitudes,float)
    if (lat.ndim!=1 or lon.ndim!=1 or min(len(lat),len(lon))<2 or not np.all(np.isfinite(lat))
            or not np.all(np.isfinite(lon)) or np.any(np.diff(lat)==0) or np.any(np.diff(lon)==0)
            or np.max(np.abs(lat))>90 or np.max(np.abs(lon))>180):
        raise ProcessingError('RAW_GRID','Provide finite monotonic latitude/longitude pixel centres')
    if not (np.all(np.diff(lat)>0) or np.all(np.diff(lat)<0)) or not (np.all(np.diff(lon)>0) or np.all(np.diff(lon)<0)):
        raise ProcessingError('RAW_GRID','Grid axes must be monotonic')
    paths=[Path(path),*([orbit_path] if orbit_path else []),*([Path(dem)] if isinstance(dem,(str,Path)) else [])]
    calibration_paths=[]
    if internal_config is not None:
        calibration_paths=[Path(p) for p in (calibration_raw_paths if calibration_raw_paths is not None else [path])]
        if not calibration_paths:
            raise ProcessingError('RAW_CALIBRATION','At least one actual calibration RAW file is required')
        paths.extend([*calibration_paths,*auxiliary_input_paths(internal_config.aux_ins),
                      *auxiliary_input_paths(internal_config.aux_pp1)])
    if antenna is not None:paths.extend(Path(p) for p in antenna.input_paths)
    if radiometry is not None:
        paths.extend(auxiliary_input_paths(radiometry.aux_pp1))
        for field in ('reference_filter_file','absolute_scale_file'):
            if getattr(radiometry,field,None) is not None:paths.append(Path(getattr(radiometry,field)))
    paths=list(dict.fromkeys(paths))
    root=reserve_output(output_directory,paths);started=time.monotonic()
    record={'schema_version':'2.0','kind':'SENTINEL1_RAW_FOCUSED_GROUND_GRID','status':'IN_PROGRESS',
            'engine':{'name':'isce2-s1','version':__version__},'platform':platform,'config':asdict(config),
            'selection':asdict(selection),'scientific_acceptance':False,
            'started_utc':datetime.now(timezone.utc).isoformat(),'engine_fingerprint':engine_identity,
            'qualification_request':qualification,'required_capabilities':capabilities,
            'phase_reference':'DEM backprojection geometric propagation removed; no further flattening',
            'height_reference':'ELLIPSOIDAL_H','carrier_frequency_hz':config.carrier_frequency_hz,
            'wavelength':299792458./config.carrier_frequency_hz,
            'antenna_illumination':{'applied':False,'mask_available':False,
                'pulse_count_meaning':'valid interpolation support, not independent proof of antenna illumination',
                'aperture':'caller-selected echo packets; no automatic antenna-pattern or attitude weighting'},
            'radiometric_calibration':{'applied':False,'absolute_backscatter_units':False,
                'scope':'nominal or supplied instrument gain/replica correction only; no automatic antenna, range-spreading or absolute calibration'},
            'valid_mask_meaning':'finite DEM point with minimum usable range-interpolation pulse count; antenna illumination is not established'}
    arrays=[]
    try:
        write_json(root/'manifest.json',record)
        record['inputs']=input_fingerprints(paths,cancelled=deadline)
        resolved=[]
        for pulse in iter_resolved_pulses(path,platform=platform,selection=selection,
                maximum_packets=config.maximum_packets,
                gps_utc_offset_seconds=config.gps_utc_offset_seconds,
                datation_reference=config.datation_reference,
                instrument_latch_to_tx_seconds=config.instrument_latch_to_tx_seconds,
                cancelled=deadline):
            if len(resolved)>=config.maximum_selected_pulses:
                raise ProcessingError('RAW_PULSE_LIMIT','Selected pulses exceed the configured limit')
            if (len(resolved)+1)*4096 > config.memory_limit_mb*1024**2/2:
                raise ProcessingError('FOCUS_MEMORY','Selected packet metadata exceed the memory budget; reduce the aperture or increase memory_limit_mb')
            resolved.append(pulse)
        packets=[pulse.packet for pulse in resolved]
        if len(packets)<config.minimum_pulses:
            raise ProcessingError('RAW_PULSE_SUPPORT','Too few selected echo pulses')
        if len({(p.swath_number,p.rx_channel,int(p.configuration.sas.polarization),
                 int(p.secondary.fixed_ancillary_data.data_take_id)) for p in packets}) != 1:
            raise ProcessingError('RAW_MIXED_SELECTION','Select one instrument swath, polarization and data take')
        pulses=len(packets);width=max(p.sample_count for p in packets)
        if pulses*len(lat)*len(lon)>config.maximum_evaluations:
            raise ProcessingError('FOCUS_RESOURCE_LIMIT','Ground grid exceeds explicit evaluation budget')
        grid_size=len(lat)*len(lon)
        grid_bytes=416 if radiometry is not None else 288 if antenna is not None else 224
        if grid_size*grid_bytes+pulses*4300+config.pulse_tile*width*16 > config.memory_limit_mb*1024**2:
            raise ProcessingError('FOCUS_MEMORY','Ground-grid working arrays exceed the memory budget before allocation')
        needed=pulses*(width*9+128)+grid_size*(240 if radiometry is not None else 152)+orbit.times.nbytes+orbit.positions.nbytes+orbit.velocities.nbytes
        if shutil.disk_usage(root).free<needed+64*1024**2:
            raise ProcessingError('DISK_BUDGET','Insufficient disk space for range compression and focused output')
        compressed=track_memmap(np.lib.format.open_memmap(root/'range_compressed.npy',mode='w+',dtype='<c8',shape=(pulses,width)))
        validity=track_memmap(np.lib.format.open_memmap(root/'range_valid.npy',mode='w+',dtype='u1',shape=(pulses,width)))
        arrays=[compressed,validity]
        timing=np.asarray([(p.transmit_time,p.delay_start) for p in resolved])
        times,delays=timing.T
        if np.any(np.diff(times)<=0):
            raise ProcessingError('RAW_PULSE_TIME','Selected transmit times must increase strictly')
        rates=np.asarray([p.sample_rate for p in packets])
        tx_configs=[p.transmit_packet.configuration for p in resolved]
        centres=np.asarray([c.get_tx_pulse_start_freq_hz()+.5*c.get_tx_ramp_rate_hz_per_sec()*c.get_tx_pulse_length_sec() for c in tx_configs])
        gains=np.ones(pulses,np.complex64);replica=None;internal_result=None
        bias=np.zeros(pulses,float);time_bias=np.zeros(pulses,float)
        if internal_config is not None:
            from .raw_calibration import build_internal_calibration
            if progress:progress({'stage':'raw_internal_calibration','selected_pulses':pulses})
            internal_result=build_internal_calibration(calibration_paths,platform=platform,
                selected_pulses=resolved,config=internal_config,cancelled=deadline)
            gains=np.asarray(internal_result.instrument_gain,np.complex64)
            bias=np.asarray(internal_result.range_delay_bias_seconds,float)
            time_bias=np.asarray(internal_result.transmit_time_bias_seconds,float)
            if any(value.shape!=(pulses,) for value in (gains,bias,time_bias)) or not all(
                    np.all(np.isfinite(value)) for value in (gains,bias,time_bias)) or np.any(abs(gains)==0):
                raise ProcessingError('RAW_CALIBRATION','Internal calibration returned malformed per-pulse corrections')
            delays+=bias;times+=time_bias
            if np.any(np.diff(times)<=0):
                raise ProcessingError('RAW_PULSE_TIME','Calibrated transmit times must increase strictly')
            record['calibration']={'applied':True,'method':'automatic_internal_calibration',
                **internal_result.metadata,
                'range_delay_bias_convention':'positive adds to captured fast-time origin',
                'transmit_time_bias_convention':'positive adds to absolute transmit UTC'}
        elif calibration is not None:
            if not isinstance(calibration,dict) or not isinstance(calibration.get('provenance'),str) or not calibration['provenance'].strip():
                raise ProcessingError('RAW_CALIBRATION','Calibration needs explicit source provenance')
            if set(calibration)-{'provenance','replica','sample_rate_hz','instrument_gain','range_delay_bias_seconds','transmit_time_bias_seconds','range_carrier_hz'}:
                raise ProcessingError('RAW_CALIBRATION','Unexpected calibration fields')
            try:
                gains=np.broadcast_to(np.asarray(calibration.get('instrument_gain',1.),np.complex64),(pulses,))
                bias=np.broadcast_to(np.asarray(calibration.get('range_delay_bias_seconds',0.),float),(pulses,))
                time_bias=np.broadcast_to(np.asarray(calibration.get('transmit_time_bias_seconds',0.),float),(pulses,))
                if 'range_carrier_hz' in calibration:
                    centres=np.array(np.broadcast_to(np.asarray(calibration['range_carrier_hz'],float),(pulses,)),copy=True)
            except (TypeError,ValueError) as exc:
                raise ProcessingError('RAW_CALIBRATION','Calibration arrays must be scalar or have one value per selected pulse') from exc
            if not np.all(np.isfinite(gains)) or np.any(np.abs(gains)==0):
                raise ProcessingError('RAW_CALIBRATION','Instrument gains must be finite and nonzero')
            if not np.all(np.isfinite(bias)) or not np.all(np.isfinite(time_bias)) or not np.all(np.isfinite(centres)):
                raise ProcessingError('RAW_CALIBRATION','Timing biases and interpolation carriers must be finite')
            delays+=bias
            times+=time_bias
            if np.any(np.diff(times)<=0):
                raise ProcessingError('RAW_PULSE_TIME','Calibrated transmit times must increase strictly')
            if 'replica' in calibration:
                replica=np.asarray(calibration['replica'])
                fs=float(calibration.get('sample_rate_hz',float('nan')))
                if not np.allclose(rates,fs,rtol=0,atol=1e-6):
                    raise ProcessingError('RAW_CALIBRATION','Measured replica sampling rate must match every selected pulse')
            record['calibration']={'applied':True,'provenance':calibration['provenance'],
                                   'measured_replica':replica is not None,'calibration_values_sha256':None,
                                   'radiometric_calibration':False,
                                   'range_delay_bias_convention':'positive adds to captured fast-time origin',
                                   'transmit_time_bias_convention':'positive adds to absolute transmit UTC'}
            import hashlib
            digest=hashlib.sha256(gains.tobytes()+bias.tobytes()+time_bias.tobytes()+centres.tobytes())
            if replica is not None:digest.update(replica.tobytes())
            record['calibration']['calibration_values_sha256']=digest.hexdigest()
        else:
            record['calibration']={'applied':False,'method':'nominal_header_chirp','radiometric_calibration':False}
        preprocessing=None
        if internal_config is not None:
            from .raw_preprocessing import prepare_raw_preprocessing
            if progress:progress({'stage':'raw_preprocessing_statistics','selected_pulses':pulses})
            preprocessing=prepare_raw_preprocessing(path,platform=platform,selected_pulses=resolved,
                                                     config=internal_config,cancelled=deadline)
            known_inputs={Path(item['path']).resolve() for item in record['inputs']}
            if any(Path(p).resolve() not in known_inputs for p in preprocessing.input_paths):
                raise ProcessingError('RAW_PREPROCESSING_INPUT','Preprocessing used an input absent from the preflight inventory')
            record['raw_preprocessing']=preprocessing.metadata
        cache={};cache_bytes=0;decoded_count=0
        replica_energies=np.empty(pulses,float)
        replica_lengths=np.empty(pulses,np.int32)
        response_metrics=[];response_cache={}
        for i,packet in enumerate(iter_raw_packets(path,platform=platform,selection=selection,
                       maximum_packets=config.maximum_packets,cancelled=deadline)):
            if i>=pulses or packet.index!=packets[i].index:
                raise ProcessingError('INPUT_MUTATED','RAW packet selection changed during processing')
            cfg=tx_configs[i]
            key=(rates[i],cfg.get_tx_pulse_length_sec(),cfg.get_tx_pulse_start_freq_hz(),cfg.get_tx_ramp_rate_hz_per_sec())
            if internal_result is not None:
                pulse_replica=internal_result.replica_for_pulse(i)
            elif replica is None:
                if key not in cache:
                    value=chirp_replica(*key)
                    if cache_bytes+value.nbytes > min(64*1024**2,config.memory_limit_mb*1024**2//8):
                        cache.clear();cache_bytes=0
                    cache[key]=value;cache_bytes+=value.nbytes
                pulse_replica=cache[key]
            else:pulse_replica=replica
            replica_energies[i]=float(np.vdot(pulse_replica,pulse_replica).real)
            replica_lengths[i]=len(pulse_replica)
            if radiometry is not None:
                from .radiometry import range_response_metrics
                response_key=(float(rates[i]),int(internal_result.replica_indices[i]) if internal_result is not None else key)
                if response_key not in response_cache:
                    response_cache[response_key]=range_response_metrics(pulse_replica,float(rates[i]),cancelled=deadline,
                        require_reference=(radiometry.reference_filter_file is None and radiometry.absolute_scale_file is None))
                response_metrics.append(response_cache[response_key])
            raw_samples=preprocessing.correct_samples(i,packet.samples) if preprocessing is not None else packet.samples
            line,mask=range_compress(raw_samples/gains[i],pulse_replica)
            compressed[i]=0;validity[i]=0
            compressed[i,:len(line)]=line;validity[i,:len(line)]=mask
            decoded_count+=1
            if progress and i%32==0:progress({'stage':'raw_range_compression','completed_pulses':i+1,'total_pulses':pulses})
        if decoded_count != pulses:
            raise ProcessingError('INPUT_MUTATED','RAW packet count changed during processing')
        compressed.flush();validity.flush()
        positions,velocities=orbit.interpolate(times)
        _,v0=orbit.interpolate(times-.05);_,v1=orbit.interpolate(times+.05)
        acceleration=(v1-v0)/.1
        latitude,longitude=np.meshgrid(lat,lon,indexing='ij')
        height=terrain.sample(latitude,longitude)
        xyz=llh_to_ecef(latitude,longitude,height)
        if isinstance(antenna,AntennaConfig):
            antenna=antenna.build(resolved,times,positions,orbit,platform=platform,cancelled=deadline)
        if antenna is not None:
            if (antenna.pattern.platform!=platform or antenna.pulse_times.shape!=times.shape
                    or not np.allclose(antenna.pulse_times,times,rtol=0,atol=1e-9)
                    or not np.allclose(antenna.positions,positions,rtol=0,atol=1e-6)):
                raise ProcessingError('RAW_ANTENNA_BINDING','Antenna states must match the calibrated selected transmit pulses')
            channel_identity = _bound_antenna_channel_identity(antenna,resolved,antenna_aux_ins,
                                                              platform,cancelled=deadline)
            record['antenna_illumination']={**antenna.metadata,'mask_available':True,
                'raw_channel_identity':channel_identity,
                'pulse_count_meaning':'actual supported antenna/range-interpolation observations used by the operator'}
            record['valid_mask_meaning']='finite DEM point with minimum usable illuminated range-interpolation pulse count'
        radiometric_model=None
        if radiometry is not None:
            from .radiometry import build_aux_radiometry
            radiometric_model=build_aux_radiometry(radiometry,antenna,response_metrics,positions,velocities,
                                                  carrier_frequency_hz=config.carrier_frequency_hz,cancelled=deadline)
        slc,valid,counts,operator=backproject(compressed,validity,positions,velocities,acceleration,delays,rates,xyz,
            carrier_frequency_hz=config.carrier_frequency_hz,range_carrier_hz=centres,
            config=config,cancelled=deadline,progress=progress,antenna=antenna,
            radiometric_model=radiometric_model,return_diagnostics=True)
        valid &= np.isfinite(height)
        if not np.any(valid):
            raise ProcessingError('RAW_FOCUS_EMPTY','No ground samples have sufficient coherent pulse support')
        slc[~valid]=0
        # Per-pixel reference radar geometry is retained for subsequent LOS and
        # baseline calculations, even though the focused image is geographic.
        grid_time,grid_range,geometry_valid=geo2rdr(
            orbit,xyz,time_bounds=(float(times[0]),float(times[-1])),cancelled=deadline)
        incidence=np.full(height.shape,np.nan)
        if np.any(geometry_valid):incidence[geometry_valid]=incidence_angle(
            orbit,grid_time[geometry_valid],xyz[geometry_valid],cancelled=deadline)
        outputs={'slc':slc,'valid':valid,'pulse_count':counts,'latitude':latitude,'longitude':longitude,'ecef':xyz,
                 'height':height,'incidenceAngle':incidence,'radar_time':grid_time,
                 'slant_range':grid_range,'geometry_valid':geometry_valid,
                 'pulse_transmit_time':times,'pulse_delay_start':delays,'pulse_sample_rate':rates,
                 'pulse_range_carrier':centres,
                 'pulse_replica_energy':replica_energies,'pulse_replica_length':replica_lengths,
                 'orbit_times':orbit.times,'orbit_positions':orbit.positions,'orbit_velocities':orbit.velocities,
                 'transmit_packet_index':np.asarray([p.transmit_packet.index for p in resolved],dtype=np.int64),
                 'receive_pri_count':np.asarray([p.packet.pri_count for p in resolved],dtype=np.uint32)}
        if calibration is not None or internal_result is not None:
            outputs.update({'calibration_gain':gains[:,None],
                            'calibration_range_delay':bias[:,None],
                            'calibration_transmit_bias':time_bias[:,None],
                            'calibration_pulse_valid':np.ones((pulses,1),bool)})
        if internal_result is not None:
            outputs['calibration_quality']=internal_result.quality[:,None]
            outputs['calibration_replica_index']=internal_result.replica_indices[:,None]
            replica_paths=[]
            replica_directory=root/'calibration_replicas';replica_directory.mkdir()
            for index,value in enumerate(internal_result.replicas):
                check_cancelled(deadline)
                relative=f'calibration_replicas/replica_{index:05d}.npy'
                mask_relative=f'calibration_replicas/replica_{index:05d}_valid.npy'
                np.save(root/relative,np.asarray(value)[None,:],allow_pickle=False)
                np.save(root/mask_relative,np.ones((1,len(value)),bool),allow_pickle=False)
                replica_paths.append({'index':index,'path':relative,'valid':mask_relative})
            record['calibration']['replica_artifacts']=replica_paths
        if antenna is not None:
            outputs.update(antenna_valid=valid.copy(),antenna_normalization=operator['normalization'],
                           antenna_weight_moment=operator['noise_weight_sum'])
        if radiometric_model is not None:
            products=radiometric_model.calibrate(slc,valid,xyz,incidence,operator['normalization'],
                operator['psf_area_numerator'],rcs_gain_numerator=operator['rcs_gain_numerator'])
            if not np.any(products['valid']):
                raise ProcessingError('RAW_RADIOMETRY_EMPTY','No ground samples meet the radiometric geometry/support requirements')
            outputs.update({name:products[name] for name in ('beta0','sigma0','gamma0','rcs','effective_area_m2')})
            outputs.update(radiometry_valid=products['valid'],rcs_valid=products['rcs_valid'],
                           psf_area_numerator=operator['psf_area_numerator'],
                           rcs_gain_numerator=operator['rcs_gain_numerator'])
            record['radiometric_calibration']={**products['metadata'],'applied':True,
                'absolute_backscatter_units':bool(products['metadata'].get('absolute_backscatter_units',False)),
                'backscatter_units':'linear dimensionless power under the recorded scale status',
                'rcs_units':'square metres per isolated target, evaluated at its response peak',
                'reference_convention':'AUX-derived DAD reference with actual backprojection PSF normalization',
                'terrain_flattened':False}
        for name,value in outputs.items():
            check_cancelled(deadline);np.save(root/(name+'.npy'),value,allow_pickle=False)
        record.update({'status':'COMPLETED','shape':list(slc.shape),'pulse_count':pulses,
            'first_packet':packets[0].identity(),'last_packet':packets[-1].identity(),
            'transmit_time_start':float(times[0]),'transmit_time_stop':float(times[-1]),
            'valid_fraction':float(np.mean(valid)),
            'orbit_representation':'UTC POSIX seconds and ECEF metres/metres-per-second; exact input state vectors retained',
            'motion_model':'bistatic rotating Earth; second-order receive orbit' if config.bistatic_motion else 'explicit stop-go',
            'timing':{'datation_reference':config.datation_reference,
                      'latch_to_transmit_seconds':(S1AB_LATCH_TO_TX_SECONDS if config.instrument_latch_to_tx_seconds is None else config.instrument_latch_to_tx_seconds) if config.datation_reference=='instrument_latch' else None,
                      'absolute_tag_quantization_seconds':2**-16,
                      'fast_time':'sum of actual preceding RANK PRI header intervals + current SWST + decimation transient + explicit calibration bias',
                      'transmit_waveform':'header of data-take/PRI_count minus RANK, including unselected preceding packets',
                      'source':'ESA DI-MPC-IPFDPM 2.5 sections9.23.1-2; S1-IF-ASD-PL-0007 issue13 sections3.2.5.6-11'},
            'paths':{name:name+'.npy' for name in outputs},
            'grid':{'crs':'EPSG:4326','pixel_centres':True,'latitudes':lat.tolist(),'longitudes':lon.tolist()}})
        close_memmaps(arrays)
        assert_inputs_unchanged(record['inputs'])
        record['artifacts']={p.relative_to(root).as_posix():{'sha256':sha256_file(p,cancelled=deadline),'bytes':p.stat().st_size}
                             for p in root.rglob('*.npy')}
        record['elapsed_seconds']=time.monotonic()-started
        record['manifest_path']=str(root/'manifest.json')
        finalize_qualification(record,root,policy_path=qualification_policy,evidence_path=qualification_evidence,
                               required_capabilities=capabilities,cancelled=deadline)
        write_json(root/'manifest.json',record)
        return record
    except BaseException as exc:
        record['status']='CANCELLED' if isinstance(exc,KeyboardInterrupt) or getattr(exc,'code',None)=='CANCELLED' else 'FAILED'
        record['error']={'code':getattr(exc,'code',type(exc).__name__),'message':str(exc)}
        write_json(root/'manifest.json',record)
        raise
    finally:
        close_memmaps(arrays)
        (root/'run.lock').unlink(missing_ok=True)
