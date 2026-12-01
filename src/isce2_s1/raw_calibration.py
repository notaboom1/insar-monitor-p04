"""Measured S1A/B and S1C/D RAW internal calibration, without a nominal fallback.

PCC selection comes from the supplied AUX_INS; source options and validation
thresholds come from AUX_PP1. Reconstruction follows DI-MPC-IPFDPM 2/5,
equations 4-29--4-45 and 9-17--9-18. This module is deliberately independent
of the focuser: returned templates use its documented unit-RMS, linear,
energy-normalised matched-filter convention, not IPF output DN scaling.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import hashlib
import math

import numpy as np
from scipy.fft import fft, ifft, fftfreq, next_fast_len
from scipy.signal import resample

from .errors import ProcessingError
from .raw import RawSelection, iter_raw_packets, gps_to_utc
from .raw_auxiliary import load_calibration_auxiliary, signals_for_platform, PCCRule
from .runtime import check_cancelled, sha256_file
from ._vendor.s1isp.descriptors import PrimaryHeader, SecondaryHeaderS1AB, SecondaryHeaderS1CD
from ._vendor.s1isp.udf import decode_ud





@dataclass(frozen=True)
class InternalCalibrationConfig:
    aux_ins: str | Path
    aux_pp1: str | Path
    product_id: str
    ascending_node_time: float
    replica_source: str = 'aux'
    maximum_packets: int = 2_000_000
    maximum_calibration_packets: int = 200_000
    maximum_calibration_runs: int = 20_000
    maximum_sequence_seconds: float = 30.
    maximum_interpolation_gap_seconds: float = 30.
    maximum_extrapolation_seconds: float = 0.
    memory_limit_mb: int = 1024
    fft_oversample: int = 16
    spectral_floor_relative: float = 1e-8
    amplitude_degree: int = 3
    phase_degree: int = 3
    maximum_fit_phase_residual_rad: float = .2
    maximum_fit_amplitude_fraction: float = .2
    maximum_internal_delay_seconds: float = 10e-6
    maximum_saturation_fraction: float = 0.
    # AUX value is applied as a signed additive correction to the azimuth
    # processing epoch, not to the instrument packet timestamp.
    azimuth_time_bias_convention: str = 'add_to_processing_epoch'
    statistics_maximum_lines: int = 128
    statistics_minimum_samples: int = 1024
    preprocessing_chunk_samples: int = 16384
    gps_utc_offset_seconds: int | None = None

    def validate(self):
        if not isinstance(self.product_id, str) or not self.product_id:
            raise ProcessingError('RAW_CAL_CONFIG', 'An exact AUX_PP1 product_id is required')
        if self.azimuth_time_bias_convention not in {'add_to_processing_epoch', 'subtract_from_processing_epoch', 'reject_nonzero'}:
            raise ProcessingError('RAW_CAL_CONFIG', 'Unknown azimuth time bias convention')
        if self.replica_source not in {'aux', 'extracted', 'nominal'}:
            raise ProcessingError('RAW_CAL_CONFIG', 'replica_source must be aux, extracted or nominal')
        for name in ('maximum_packets','maximum_calibration_packets','maximum_calibration_runs',
                     'memory_limit_mb','fft_oversample','statistics_maximum_lines',
                     'statistics_minimum_samples','preprocessing_chunk_samples'):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ProcessingError('RAW_CAL_CONFIG', name+' must be a positive integer')
        if self.fft_oversample > 128:
            raise ProcessingError('RAW_CAL_CONFIG', 'FFT oversampling exceeds 128')
        for name in ('amplitude_degree', 'phase_degree'):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 12:
                raise ProcessingError('RAW_CAL_CONFIG', name+' must be an integer in [0,12]')
        for name in ('ascending_node_time','maximum_sequence_seconds',
                     'maximum_interpolation_gap_seconds','maximum_extrapolation_seconds',
                     'maximum_fit_phase_residual_rad','maximum_fit_amplitude_fraction',
                     'maximum_internal_delay_seconds','spectral_floor_relative','maximum_saturation_fraction'):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int,float)) or not math.isfinite(value):
                raise ProcessingError('RAW_CAL_CONFIG', name+' must be finite')
            if name != 'ascending_node_time' and value < 0:
                raise ProcessingError('RAW_CAL_CONFIG', name+' cannot be negative')
        if self.maximum_sequence_seconds == 0 or self.maximum_interpolation_gap_seconds == 0:
            raise ProcessingError('RAW_CAL_CONFIG', 'Calibration time support limits must be positive')
        if not 0 < self.spectral_floor_relative < 1:
            raise ProcessingError('RAW_CAL_CONFIG', 'Spectral floor must be in (0,1)')
        if self.maximum_saturation_fraction>1:
            raise ProcessingError('RAW_CAL_CONFIG', 'Saturation fraction must be in [0,1]')


@dataclass(frozen=True)
class InternalCalibrationResult:
    instrument_gain: np.ndarray
    range_delay_bias_seconds: np.ndarray
    transmit_time_bias_seconds: np.ndarray
    quality: np.ndarray
    replica_indices: np.ndarray
    replicas: tuple[np.ndarray, ...]
    metadata: dict
    input_paths: tuple[Path, ...]

    def replica_for_pulse(self, index):
        if isinstance(index, bool) or not isinstance(index, (int,np.integer)) or not 0 <= index < len(self.replica_indices):
            raise IndexError('Selected pulse index is out of bounds')
        return self.replicas[int(self.replica_indices[index])]


def combine_calibration_pulses(pulses, rules):
    """Apply original one-based AUX pulse orders; preserve complex phase.

PCC2 uses alternating signs in the supplied order and divides by its length.
Isolation subtraction does not introduce a spurious factor of two.
"""
    selected = {}
    shape = None
    for signal, rule in rules.items():
        if (not isinstance(rule, PCCRule) or rule.signal != signal or not rule.order
                or any(isinstance(v,bool) or not isinstance(v,int) or v<1 for v in rule.order)
                or len(set(rule.order))!=len(rule.order)):
            raise ProcessingError('RAW_CAL_PCC', 'Malformed PCC rule')
        sequence = pulses.get(signal)
        if sequence is None:
            raise ProcessingError('RAW_CAL_SEQUENCE', 'Missing calibration signal '+signal)
        vectors = []
        for position in rule.order:
            try:
                value = sequence[position] if isinstance(sequence, dict) else sequence[position-1]
            except (KeyError, IndexError, TypeError) as exc:
                raise ProcessingError('RAW_CAL_SEQUENCE', f'{signal} missing one-based pulse {position}') from exc
            value = np.asarray(value, dtype=np.complex128)
            if value.ndim != 1 or not value.size or not np.all(np.isfinite(value)):
                raise ProcessingError('RAW_CAL_PCC', 'Invalid calibration waveform')
            if shape is None:
                shape = value.shape
            if value.shape != shape:
                raise ProcessingError('RAW_CAL_SAMPLE_GRID', 'PCC waveforms have different sample grids')
            vectors.append(value)
        if rule.method in {'PCC2','PCC2 And Isolation Subtraction'}:
            if len(vectors) % 2:
                raise ProcessingError('RAW_CAL_PCC', 'PCC2 needs an even number of pulses')
            value = sum((v if i % 2 == 0 else -v) for i,v in enumerate(vectors))/len(vectors)
        elif rule.method == 'Average':
            value = sum(vectors)/len(vectors)
        elif rule.method == 'Isolation Subtraction':
            if len(vectors) != 1:
                raise ProcessingError('RAW_CAL_PCC', 'Isolation subtraction selects one pulse')
            value = vectors[0].copy()
        else:
            raise ProcessingError('RAW_CAL_PCC', 'Unsupported calibration combination '+rule.method)
        selected[signal] = value
    if 'TxCal' in rules and 'Isolation' in rules['TxCal'].method:
        isolation = 'TxCalIso' if 'TxCalIso' in selected else 'TxHCalIso'
        if isolation not in selected:
            raise ProcessingError('RAW_CAL_SEQUENCE', 'Transmit isolation signal is missing')
        selected['TxCal'] = selected['TxCal']-selected[isolation]
    return selected


def reconstruct_replica(signals, *, sample_rate_hz, passband_hz=None,
                        spectral_floor_relative=1e-8):
    """Apply the measured RF-network quotient of DAD equations 4-32/4-33.

All vectors are on the original calibration sample grid. A deficient inverse
inside the requested chirp band raises. Unsupported out-of-band bins are
excluded and reported; denominators are never replaced by arbitrary epsilon.
"""
    # New S1C/D tile amplifiers remove TA/APDN calibration paths.
    # See S1CD-PL-ASD-IN06-0013 issue 7, eq. 9.2-10 .. 9.2-13.
    if {'TaCal','ApdnCal'} & set(signals):
        required = ('TxCal','RxCal','TaCal','EpdnCal','ApdnCal')
        generation = 'S1AB_FIVE_PATH'
    else:
        required = ('TxCal','RxCal','EpdnCal')
        generation = 'S1CD_THREE_PATH'
    if set(required)-set(signals):
        raise ProcessingError('RAW_CAL_SEQUENCE', 'Replica reconstruction is missing required RF paths')
    arrays = [np.asarray(signals[name],dtype=np.complex128) for name in required]
    n = arrays[0].size
    if (n < 4 or any(v.ndim != 1 or v.size != n or not np.all(np.isfinite(v)) for v in arrays)
            or not math.isfinite(sample_rate_hz) or sample_rate_hz <= 0
            or not 0 < spectral_floor_relative < 1):
        raise ProcessingError('RAW_CAL_SAMPLE_GRID', 'Invalid reconstruction sample grid')
    transformed = [fft(v) for v in arrays]
    denominator = transformed[3]*transformed[4] if generation == 'S1AB_FIVE_PATH' else transformed[2]
    frequencies = fftfreq(n, 1/sample_rate_hz)
    if passband_hz is None:
        required_band = np.ones(n,dtype=bool)
    else:
        low, high = map(float, passband_hz)
        if not -sample_rate_hz/2 <= low < high <= sample_rate_hz/2:
            raise ProcessingError('RAW_CAL_BANDWIDTH', 'Calibration chirp band exceeds Nyquist')
        required_band = (frequencies >= low) & (frequencies <= high)
        if np.count_nonzero(required_band) < 3:
            raise ProcessingError('RAW_CAL_BANDWIDTH', 'Calibration chirp has insufficient spectral support')
    scale = float(np.max(abs(denominator[required_band])))
    supported = abs(denominator) > scale*spectral_floor_relative
    if not math.isfinite(scale) or scale <= 0 or np.any(required_band & ~supported):
        raise ProcessingError('RAW_CAL_SPECTRAL_NULL', 'Measured EPDN/APDN inverse is singular inside the chirp band')
    spectrum = np.zeros(n,dtype=np.complex128)
    numerator = (transformed[0]*transformed[1]*transformed[2]
                 if generation == 'S1AB_FIVE_PATH' else transformed[0]*transformed[1])
    spectrum[supported] = numerator[supported]/denominator[supported]
    reconstructed = ifft(spectrum)
    if not np.all(np.isfinite(reconstructed)) or np.vdot(reconstructed,reconstructed).real <= 0:
        raise ProcessingError('RAW_CAL_REPLICA', 'Reconstructed replica is invalid')
    return reconstructed, {'rf_chain_generation':generation,'spectral_bins':n,'excluded_out_of_band_bins':int(np.count_nonzero(~supported)),
                           'minimum_denominator_fraction_in_band':float(np.min(abs(denominator[required_band]))/scale)}


def _correlation(signal, reference, oversample):
    nfft = next_fast_len(len(signal)+len(reference)-1)
    spectrum = fft(signal,nfft)*np.conj(fft(reference,nfft))
    correlation = ifft(spectrum)
    # scipy.resample handles even-N Nyquist splitting. The initial forward
    # transform was zero-padded for LINEAR correlation, not a wrapped lag.
    zoom = resample(correlation, nfft*oversample)
    maximum_lag = len(signal)-len(reference)
    if maximum_lag < 0:
        raise ProcessingError('RAW_CAL_SAMPLE_GRID', 'Calibration window is shorter than the replica')
    end = maximum_lag*oversample+1
    region = abs(zoom[:end])**2
    peak = int(np.argmax(region))
    delta = 0.
    if 0 < peak < len(region)-1:
        a,b,c = region[peak-1:peak+2]
        denominator = a-2*b+c
        if denominator < 0:
            delta = float(np.clip(.5*(a-c)/denominator,-.5,.5))
    lag = (peak+delta)/oversample
    # Evaluate the complex Fourier interpolant at the refined lag, retaining
    # phase. Taking max(complex_array) or fitting magnitude as phase is wrong.
    value = np.sum(spectrum*np.exp(2j*np.pi*fftfreq(nfft)*lag))/nfft
    if not np.isfinite(value) or abs(value) == 0:
        raise ProcessingError('RAW_CAL_PEAK', 'No finite calibration correlation peak')
    return lag, complex(value), zoom, nfft


def _response_metrics(zoom, peak_lag, oversample):
    peak = int(round(peak_lag*oversample)) % len(zoom)
    power = np.roll(abs(zoom)**2, len(zoom)//2-peak)
    centre = len(power)//2
    peak_power = float(power[centre])
    if peak_power <= 0:
        raise ProcessingError('RAW_CAL_PEAK', 'Empty calibration impulse response')
    half = peak_power*.5
    left = centre
    right = centre
    while left > 0 and power[left] >= half:
        left -= 1
    while right < len(power)-1 and power[right] >= half:
        right += 1
    if left == 0 or right == len(power)-1:
        raise ProcessingError('RAW_CAL_PEAK', 'Correlation has no resolved half-power width')
    low = left+(half-power[left])/(power[left+1]-power[left])
    high = right-1+(power[right-1]-half)/(power[right-1]-power[right])
    # The first minima on either side delimit the measured main lobe.
    lobe_left, lobe_right = left, right
    while lobe_left > 0 and power[lobe_left-1] < power[lobe_left]:
        lobe_left -= 1
    while lobe_right < len(power)-1 and power[lobe_right+1] < power[lobe_right]:
        lobe_right += 1
    side = np.concatenate((power[:lobe_left],power[lobe_right+1:]))
    main = float(np.sum(power[lobe_left:lobe_right+1]))
    tiny = np.finfo(float).tiny
    return {'width_3db_samples':float((high-low)/oversample),
            'pslr_db':float(10*np.log10(max(float(np.max(side,initial=0))/peak_power,tiny))),
            'islr_db':float(10*np.log10(max(float(np.sum(side))/main,tiny)))}


def _extract(reconstructed, nominal, fs, config, thresholds, *, validate_shape):
    lag, value, zoom, _ = _correlation(reconstructed,nominal,config.fft_oversample)
    metrics = _response_metrics(zoom,lag,config.fft_oversample)
    _, _, nominal_response, _ = _correlation(nominal,nominal,config.fft_oversample)
    nominal_metrics = _response_metrics(nominal_response,0.,config.fft_oversample)
    metrics['irw_broadening_percent'] = 100*(metrics['width_3db_samples']/nominal_metrics['width_3db_samples']-1)
    metrics['peak_location_samples'] = lag
    if validate_shape and (metrics['width_3db_samples'] > thresholds['maxXCorrPulseIrw']
            or metrics['pslr_db'] > thresholds['maxXCorrPulsePslr']
            or metrics['islr_db'] > thresholds['maxXCorrPulseIslr']):
        raise ProcessingError('RAW_CAL_REPLICA_QUALITY', 'Measured image replica exceeds AUX_PP1 response thresholds')
    # Positive correlation lag means the measured chirp begins later than
    # packet sample zero. Remove that lag to obtain a chirp-start template.
    shifted = ifft(fft(reconstructed)*np.exp(2j*np.pi*fftfreq(len(reconstructed))*lag))
    extracted = shifted[:len(nominal)].copy()
    return extracted, lag/fs, metrics


def _fit_replica(replica, nominal, config):
    n = len(replica)
    if n <= max(config.amplitude_degree,config.phase_degree)+1:
        raise ProcessingError('RAW_CAL_FIT', 'Replica is too short for the requested polynomial fits')
    u = np.linspace(-1.,1.,n)
    amplitude = abs(replica)
    if np.any(amplitude <= 0):
        raise ProcessingError('RAW_CAL_FIT', 'Replica has zero amplitude')
    phase = np.unwrap(np.angle(replica*np.conj(nominal)))
    ac = np.polynomial.polynomial.polyfit(u,amplitude,config.amplitude_degree)
    pc = np.polynomial.polynomial.polyfit(u,phase,config.phase_degree)
    fitted_amp = np.polynomial.polynomial.polyval(u,ac)
    fitted_phase = np.polynomial.polynomial.polyval(u,pc)
    amp_residual = float(np.sqrt(np.mean((amplitude-fitted_amp)**2))/np.mean(amplitude))
    phase_residual = float(np.sqrt(np.mean((phase-fitted_phase)**2)))
    if (np.any(fitted_amp <= 0) or amp_residual > config.maximum_fit_amplitude_fraction
            or phase_residual > config.maximum_fit_phase_residual_rad):
        raise ProcessingError('RAW_CAL_FIT', 'Replica polynomial fit exceeds the explicit residual limits')
    fit = fitted_amp*np.exp(1j*(np.angle(nominal)+fitted_phase))
    rms = float(np.sqrt(np.mean(abs(fit)**2)))
    fit = np.asarray(fit/rms,dtype=np.complex64)
    fit.flags.writeable = False
    return fit, {'amplitude_coefficients_scaled_time':ac.tolist(),
                 'residual_phase_coefficients_scaled_time':pc.tolist(),
                 'time_coordinate':'linspace(-1,1,N); chirp start to last sample',
                 'amplitude_fit_relative_rms':amp_residual,
                 'phase_fit_rms_rad':phase_residual,'removed_amplitude_rms':rms}


def interpolate_complex_drift(times, values, query, *, maximum_gap_seconds,
                              maximum_extrapolation_seconds=0.):
    """Cartesian complex linear interpolation, with bounded end extrapolation.

This preserves DAD9-17. It does not independently interpolate wrapped angles.
"""
    times,values,query = np.asarray(times,float),np.asarray(values,complex),np.asarray(query,float)
    if (times.ndim != 1 or values.shape != times.shape or len(times)<2 or query.ndim!=1
            or not np.all(np.isfinite(times)) or not np.all(np.isfinite(values))
            or not np.all(np.isfinite(query)) or np.any(np.diff(times)<=0)):
        raise ProcessingError('RAW_CAL_DRIFT_SUPPORT', 'At least two ordered finite PG measurements are required')
    before,after = np.maximum(times[0]-query,0.),np.maximum(query-times[-1],0.)
    if np.any(np.maximum(before,after)>maximum_extrapolation_seconds):
        raise ProcessingError('RAW_CAL_DRIFT_SUPPORT', 'Echo lies outside bounded calibration time support')
    right = np.clip(np.searchsorted(times,query,side='right'),1,len(times)-1)
    left = right-1
    spans=times[right]-times[left]
    if np.any(spans>maximum_gap_seconds):
        raise ProcessingError('RAW_CAL_DRIFT_GAP', 'Interpolation would bridge an excessive calibration gap')
    weight=(query-times[left])/spans
    result=values[left]+weight*(values[right]-values[left])
    if not np.all(np.isfinite(result)) or np.any(abs(result)<=np.finfo(float).tiny):
        raise ProcessingError('RAW_CAL_DRIFT_ZERO', 'Complex PG interpolation has a zero or nonfinite gain')
    return result,(before>0)|(after>0)


@dataclass(frozen=True)
class _PacketRef:
    path: Path
    packet: object
    time: float


@dataclass
class _Run:
    key: tuple
    signal: str
    swath: str
    channel: int
    mode: int
    tx: str
    first: _PacketRef
    last: _PacketRef
    count: int = 0
    selected: dict = field(default_factory=dict)
    band: str | None = None


def _waveform(packet):
    c=packet.configuration
    return (float(packet.sample_rate),int(c.tx_pulse_length),int(c.tx_pulse_start_freq),int(c.tx_ramp_rate))


def _tx_polarization(packet):
    return 'V' if int(packet.configuration.sas.polarization)>=4 else 'H'


def _scan_runs(paths, platform, auxiliary, config, take, mode, tx, cancelled):
    timeline=auxiliary.timelines[mode]
    names={value:name for name,value in signals_for_platform(platform).items()}
    runs=[]
    total_cal=0
    retained=0
    calibration_configuration=None
    for path in paths:
        current={}
        def finish(channel):
            run=current.pop(channel,None)
            if run is None:
                return
            possible={band for sw,signal,band,count in timeline['patterns']
                      if sw==run.swath and signal==run.signal and count==run.count}
            if int(run.first.packet.configuration.ses.cal_mode)==0:
                possible &= {'Full'}
            if len(possible)!=1:
                raise ProcessingError('RAW_CAL_TIMELINE',
                    f'{run.signal} run of {run.count} PRIs in {run.swath} has no unique AUX_INS bandwidth assignment')
            run.band=possible.pop()
            runs.append(run)
            if len(runs)>config.maximum_calibration_runs:
                raise ProcessingError('RAW_CAL_LIMIT', 'Calibration run count exceeds its explicit limit')
        for packet in iter_raw_packets(path,platform=platform,selection=RawSelection(signal_type=None),
                decode=False,maximum_packets=config.maximum_packets,reject_error_flags=False,cancelled=cancelled):
            check_cancelled(cancelled)
            if packet.data_take_id!=take or int(packet.secondary.fixed_ancillary_data.ecc_num)!=mode or _tx_polarization(packet)!=tx:
                for channel in tuple(current):
                    finish(channel)
                continue
            channel=packet.rx_channel
            if packet.signal_type < 8:
                finish(channel)
                continue
            total_cal+=1
            if total_cal>config.maximum_calibration_packets:
                raise ProcessingError('RAW_CAL_LIMIT', 'Calibration packet count exceeds its explicit limit')
            cfg=packet.configuration
            if (packet.signal_type not in names or cfg.error_flag or int(cfg.baq_mode)!=0 or not cfg.sas.ssb_flag
                    or int(cfg.sas.get_sas_test())!=1 or int(cfg.sas.get_cal_type())!=packet.signal_type-8
                    or int(cfg.ses.cal_mode) not in {0,1}):
                raise ProcessingError('RAW_CAL_PACKET_MODE', 'Unsupported, erroneous or inconsistent internal-calibration packet')
            configuration_id=int(packet.secondary.fixed_ancillary_data.instrument_configuration_id)
            if calibration_configuration is None:
                calibration_configuration=configuration_id
            elif configuration_id!=calibration_configuration:
                raise ProcessingError('RAW_CAL_CONFIGURATION', 'Calibration files mix instrument configuration identifiers')
            if packet.swath_number not in timeline['swath_map']:
                raise ProcessingError('RAW_CAL_SWATH', 'Calibration packet swath has no AUX_INS mapping')
            swath=timeline['swath_map'][packet.swath_number]
            signal=names[packet.signal_type]
            key=(signal,swath,packet.swath_number,packet.sample_count,_waveform(packet),
                 int(cfg.ses.cal_mode),int(cfg.rx_gain),int(cfg.sas.polarization))
            timestamp=gps_to_utc(packet.gps_time,gps_utc_offset_seconds=config.gps_utc_offset_seconds)
            ref=_PacketRef(path,packet,timestamp)
            run=current.get(channel)
            if run is None or run.key!=key or ((packet.pri_count-run.last.packet.pri_count)&0xffffffff)!=1:
                finish(channel)
                run=_Run(key,signal,swath,channel,mode,tx,ref,ref)
                current[channel]=run
            run.count+=1
            run.last=ref
            pol=tx+('V' if channel==0 else 'H')
            parameters=auxiliary.channels.get((swath,pol))
            if parameters is None:
                raise ProcessingError('RAW_CAL_AUXILIARY', 'No AUX_INS channel calibration for '+swath+'/'+pol)
            wanted=set()
            for rules in (parameters.replica_rules,parameters.pg_rules):
                if signal in rules:
                    wanted.update(rules[signal].order)
            if run.count in wanted:
                run.selected[run.count]=ref
                retained+=1
            if retained*4096 > config.memory_limit_mb*1024**2//8:
                raise ProcessingError('RAW_CAL_MEMORY', 'Calibration metadata exceeds its memory allowance')
        for channel in tuple(current):
            finish(channel)
    return sorted(runs,key=lambda r:(r.first.time,r.channel,str(r.first.path),r.first.packet.index))


def _read_selected(ref, cancelled):
    check_cancelled(cancelled)
    packet=ref.packet
    with ref.path.open('rb') as stream:
        stream.seek(packet.offset)
        data=stream.read(packet.length)
    if len(data)!=packet.length or PrimaryHeader.frombytes(data[:6])!=packet.primary or type(packet.secondary).frombytes(data[6:68])!=packet.secondary:
        raise ProcessingError('RAW_CAL_SOURCE_CHANGED', 'RAW packet changed after calibration inventory')
    c=packet.configuration
    try:
        values=decode_ud(data[68:],packet.sample_count//2,c.baq_mode,
            packet.secondary.fixed_ancillary_data.test_mode,blocksize=c.get_baq_block_len_samples()//2)
    except (ValueError,TypeError,IndexError,KeyError,RuntimeError) as exc:
        raise ProcessingError('RAW_CAL_DECODE', 'Calibration sample decoding failed') from exc
    if values.shape!=(packet.sample_count,) or not np.all(np.isfinite(values)):
        raise ProcessingError('RAW_CAL_DECODE', 'Calibration samples are invalid')
    return values, {'path':str(ref.path),'packet_index':packet.index,'file_offset':packet.offset,
                    'length':packet.length,'sha256':hashlib.sha256(data).hexdigest(),
                    'pri_count':packet.pri_count,'rx_channel':packet.rx_channel}


def _template_duration(packet, parameters=None):
    duration=packet.configuration.get_tx_pulse_length_sec()
    if parameters is not None and 0<parameters.nominal_pulse_length<duration:
        return parameters.nominal_pulse_length
    return duration


def _template_origin(packet, parameters=None):
    return (packet.configuration.get_tx_pulse_length_sec()-_template_duration(packet,parameters))/2


def _nominal(packet, parameters=None):
    c=packet.configuration
    fs=packet.sample_rate
    duration=_template_duration(packet,parameters)
    n=int(math.ceil(fs*duration))
    if not 2<=n<=packet.sample_count:
        raise ProcessingError('RAW_CAL_SAMPLE_GRID', 'Nominal chirp does not fit the calibration window')
    t=np.arange(n)/fs
    if parameters is None:
        phase=2*np.pi*(c.get_tx_pulse_start_freq_hz()*t+.5*c.get_tx_ramp_rate_hz_per_sec()*t*t)
        result=np.exp(1j*phase)
    else:
        # AUX coefficients are polynomial cycles on the centred pulse axis.
        centred=t-duration/2
        phase=2*np.pi*np.polynomial.polynomial.polyval(centred,parameters.phase_coefficients)
        amplitude=np.polynomial.polynomial.polyval(centred,parameters.amplitude_coefficients)
        if np.any(amplitude<=0):
            raise ProcessingError('RAW_CAL_AUXILIARY', 'Nominal AUX amplitude is not positive across the chirp')
        result=amplitude*np.exp(1j*phase)
    return result


def _cycle(anchor, all_runs, upper_time, auxiliary, polarization, config, cancelled):
    band=anchor.band
    co_channel=0 if anchor.tx=='V' else 1
    target_channel=0 if polarization[1]=='V' else 1
    co=auxiliary.channels[(anchor.swath,anchor.tx*2)]
    target=auxiliary.channels[(anchor.swath,polarization)]
    rules=co.pg_rules if band=='Full' else co.replica_rules
    target_rules=target.pg_rules if band=='Full' else target.replica_rules
    selected_runs={}
    for signal in rules:
        channel=target_channel if signal=='RxCal' else co_channel
        possibilities=[r for r in all_runs if r.band==band and r.swath==anchor.swath
            and r.signal==signal and r.channel==channel
            and anchor.first.time-2**-15<=r.first.time<upper_time
            and r.last.time-anchor.first.time<=config.maximum_sequence_seconds]
        if not possibilities:
            raise ProcessingError('RAW_CAL_SEQUENCE', f'Incomplete {band} sequence: missing {signal} in channel {channel}')
        # The declared timeline can contain a repeated APDN block at its end.
        # Reconstruction uses the first complete occurrence following TxCal;
        # no block from after the next TxCal can enter this cycle.
        selected_runs[signal]=possibilities[0]
    vectors,provenance={},[]
    signature=None
    used_rules=dict(rules)
    used_rules['RxCal']=target_rules['RxCal']
    estimate=anchor.first.packet.sample_count*(config.fft_oversample*128+1024)
    if estimate>config.memory_limit_mb*1024**2//2:
        raise ProcessingError('RAW_CAL_MEMORY', 'Calibration FFT workspace exceeds its memory allowance')
    for signal,run in selected_runs.items():
        packet=run.first.packet
        grid=(packet.sample_count,_waveform(packet))
        if signature is None:
            signature=grid
        if grid!=signature:
            raise ProcessingError('RAW_CAL_SAMPLE_GRID', 'RF path measurements have inconsistent waveform/sample grids')
        vectors[signal]={}
        for position in used_rules[signal].order:
            if position not in run.selected:
                raise ProcessingError('RAW_CAL_SEQUENCE', f'Missing selected {signal} pulse {position}')
            values,source=_read_selected(run.selected[position],cancelled)
            saturated=int(np.count_nonzero((abs(values.real)>=511)|(abs(values.imag)>=511)))
            source['saturated_sample_count']=saturated
            if saturated/len(values)>config.maximum_saturation_fraction:
                raise ProcessingError('RAW_CAL_SATURATION', 'Calibration samples reach the bypass quantizer bound')
            vectors[signal][position]=values
            provenance.append(source)
    isolated=combine_calibration_pulses(vectors,used_rules)
    packet=anchor.first.packet
    cfg=packet.configuration
    f0=cfg.get_tx_pulse_start_freq_hz()
    f1=f0+cfg.get_tx_ramp_rate_hz_per_sec()*cfg.get_tx_pulse_length_sec()
    replica,spectral=reconstruct_replica(isolated,sample_rate_hz=packet.sample_rate,
        passband_hz=(min(f0,f1),max(f0,f1)),spectral_floor_relative=config.spectral_floor_relative)
    nominal=_nominal(packet,None if band=='Full' else target)
    extracted,peak_seconds,quality=_extract(replica,nominal,packet.sample_rate,config,auxiliary.thresholds,
                                           validate_shape=band=='Image')
    end=max(r.last.time for r in selected_runs.values())
    start=min(r.first.time for r in selected_runs.values())
    chirp_origin=_template_origin(packet,None if band=='Full' else target)
    delay=peak_seconds-(auxiliary.delta_guard-auxiliary.delta_suppr)-chirp_origin
    if abs(delay)>config.maximum_internal_delay_seconds:
        raise ProcessingError('RAW_CAL_TIME_DELAY', 'Measured calibration time delay exceeds its explicit bound')
    return {'band':band,'swath':anchor.swath,'time':.5*(start+end),'waveform':_waveform(packet),
        'replica':replica,'extracted':extracted,'nominal':nominal,
        'internal_delay_seconds':delay,'rx_power':float(np.mean(abs(isolated['RxCal'])**2)),
        'chirp_start_offset_seconds':chirp_origin,
        'rx_gain_db':selected_runs['RxCal'].first.packet.configuration.get_rx_gain_db(),
        'quality':quality,'spectral':spectral,'packets':provenance,'sample_rate_hz':packet.sample_rate}


def _model(parameters, times, config):
    model_times=config.ascending_node_time+np.arange(len(parameters.model_values))*parameters.model_interval
    return interpolate_complex_drift(model_times,parameters.model_values,np.asarray(times,float),
        maximum_gap_seconds=parameters.model_interval*(1+1e-12),maximum_extrapolation_seconds=0.)[0]


def _validate_pg(values, model, thresholds):
    amplitude=np.abs(values)
    phase=np.unwrap(np.angle(values))
    amp_dev=np.abs(amplitude-np.mean(amplitude))
    phase_dev=np.abs(phase-np.mean(phase))
    # Exact constant sequences have zero variance and remain valid. Finite
    # roundoff tolerance only prevents a zero-threshold numerical rejection.
    eps=64*np.finfo(float).eps
    relative=(amp_dev<=thresholds['maxPgAmpStdFraction']*np.std(amplitude)+eps*np.max(amplitude)) & (
        phase_dev<=thresholds['maxPgPhaseStdFraction']*np.std(phase)+eps)
    # AUX specification 3/14 table 4-10 supersedes stale XSD comments:
    # absolute dimensionless amplitude deviation and radians, not dB/degrees.
    amp_error=np.abs(amplitude-abs(model))
    phase_error=np.abs(np.angle(values*np.conj(model)))
    absolute=(amp_error<=thresholds['maxPgAmpError']) & (phase_error<=thresholds['maxPgPhaseError'])
    return relative & absolute,relative,absolute,amp_error,phase_error


def build_internal_calibration(raw_paths, *, platform, selected_pulses, config, cancelled=None):
    """Build a measured calibration plan for already RANK-resolved echo pulses.

``raw_paths`` may contain separate co-/cross-polarisation files and the complete
preamble/postamble. Their actual packet headers and AUX timeline select every
used calibration sample. Image and PG sequences are never guessed from an IW
label or substituted with simulated data.
"""
    config=InternalCalibrationConfig(**config) if isinstance(config,dict) else config
    if not isinstance(config,InternalCalibrationConfig):
        raise ProcessingError('RAW_CAL_CONFIG', 'An InternalCalibrationConfig is required')
    config.validate()
    check_cancelled(cancelled)
    auxiliary=load_calibration_auxiliary(config.aux_ins,config.aux_pp1,platform=platform,
        product_id=config.product_id,cancelled=cancelled)
    if isinstance(raw_paths,(str,Path)):
        raw_paths=[raw_paths]
    paths=tuple(Path(p).resolve() for p in raw_paths)
    if not paths or len(paths)>16 or len(set(paths))!=len(paths) or any(not p.is_file() for p in paths):
        raise ProcessingError('RAW_CAL_INPUT', 'Supply one to sixteen distinct existing RAW files')
    pulses=list(selected_pulses)
    if not pulses or len(pulses)*4096>config.memory_limit_mb*1024**2//8:
        raise ProcessingError('RAW_CAL_MEMORY', 'Selected pulse metadata is empty or exceeds the calibration allowance')
    first=pulses[0].packet
    configuration_id=int(first.secondary.fixed_ancillary_data.instrument_configuration_id)
    take=first.data_take_id
    mode=int(first.secondary.fixed_ancillary_data.ecc_num)
    tx=_tx_polarization(first)
    polarization=tx+('V' if first.rx_channel==0 else 'H')
    if mode not in auxiliary.timelines or auxiliary.timelines[mode]['reference_swath'] is None:
        raise ProcessingError('RAW_CAL_TIMELINE', 'No acquisition timeline for the selected ECC mode')
    timeline=auxiliary.timelines[mode]
    if not config.product_id.startswith(timeline['mode']+'_'):
        raise ProcessingError('RAW_CAL_PRODUCT_MODE', 'AUX_PP1 product_id does not match the RAW acquisition mode')
    raw_inputs=[{'path':str(p),'size_bytes':p.stat().st_size,'sha256':sha256_file(p,cancelled=cancelled),'role':'RAW_CALIBRATION_SOURCE'} for p in paths]
    sample_times=[]
    swaths=[]
    for pulse in pulses:
        p=pulse.packet
        if (p.signal_type!=0 or p.data_take_id!=take or p.rx_channel!=first.rx_channel
                or int(p.secondary.fixed_ancillary_data.ecc_num)!=mode or _tx_polarization(p)!=tx):
            raise ProcessingError('RAW_CAL_SELECTION', 'Selected echoes must share data take, mode and polarization')
        if int(p.secondary.fixed_ancillary_data.instrument_configuration_id)!=configuration_id:
            raise ProcessingError('RAW_CAL_CONFIGURATION', 'Selected echoes mix instrument configuration identifiers')
        if p.swath_number not in timeline['swath_map']:
            raise ProcessingError('RAW_CAL_SWATH', 'Echo swath has no AUX_INS mapping')
        swath=timeline['swath_map'][p.swath_number]
        if (swath,polarization) not in auxiliary.channels:
            raise ProcessingError('RAW_CAL_AUXILIARY', 'Selected echo channel has no calibration parameters')
        swaths.append(swath)
        # The received echo timestamp determines instrument RX drift, while
        # the earlier transmit packet determines the matched-filter waveform.
        sample_times.append(gps_to_utc(p.gps_time,gps_utc_offset_seconds=config.gps_utc_offset_seconds))
    runs=_scan_runs(paths,platform,auxiliary,config,take,mode,tx,cancelled)
    if any(int(r.first.packet.secondary.fixed_ancillary_data.instrument_configuration_id)!=configuration_id for r in runs):
        raise ProcessingError('RAW_CAL_CONFIGURATION', 'Echo and calibration instrument configurations differ')
    co_channel=0 if tx=='V' else 1
    anchors=[r for r in runs if r.signal=='TxCal' and r.channel==co_channel]
    if not anchors:
        raise ProcessingError('RAW_CAL_SEQUENCE', 'No co-polarisation TX calibration sequence is present')
    reconstructed=[]
    reconstructed_bytes=0
    rejected=[]
    for index,anchor in enumerate(anchors):
        check_cancelled(cancelled)
        following=[r.first.time for r in anchors[index+1:] if r.band==anchor.band and r.swath==anchor.swath]
        limit=min(following,default=anchor.first.time+config.maximum_sequence_seconds+1e-6)
        try:
            result=_cycle(anchor,runs,limit,auxiliary,polarization,config,cancelled)
            reconstructed_bytes+=sum(result[name].nbytes for name in ('replica','extracted','nominal'))
            if reconstructed_bytes>config.memory_limit_mb*1024**2//4:
                raise ProcessingError('RAW_CAL_MEMORY', 'Reconstructed calibration bank exceeds its memory allowance')
            reconstructed.append(result)
        except ProcessingError as exc:
            if exc.code in {'CANCELLED','RAW_CAL_MEMORY','RAW_CAL_SOURCE_CHANGED','RAW_CAL_DECODE'}:
                raise
            rejected.append({'band':anchor.band,'swath':anchor.swath,'time':anchor.first.time,
                             'code':exc.code,'message':str(exc)})
    reference_swath=timeline['reference_swath']
    pg=[r for r in reconstructed if r['band']=='Full' and r['swath']==reference_swath]
    images=[r for r in reconstructed if r['band']=='Image']
    if not pg:
        raise ProcessingError('RAW_CAL_SEQUENCE', 'No complete, valid Full-band calibration sequence: '+str(rejected[:3]))
    pg.sort(key=lambda r:r['time'])
    if any(r['waveform']!=pg[0]['waveform'] or len(r['replica'])!=len(pg[0]['replica']) for r in pg):
        raise ProcessingError('RAW_CAL_SAMPLE_GRID', 'PG calibration waveform changes within the data take')
    pg_parameters=auxiliary.channels[(reference_swath,polarization)]
    # DAD4-36 uses the first valid extracted PG replica as the reference,
    # without replacing its measured amplitude or phase by an ideal chirp.
    reference_pg=pg[0]['extracted']
    values=[]
    for record in pg:
        _,peak,_,_=_correlation(record['replica'],reference_pg,config.fft_oversample)
        values.append(pg_parameters.pg_reference/peak)
    values=np.asarray(values,dtype=np.complex128)
    times=np.asarray([r['time'] for r in pg])
    model=_model(pg_parameters,times,config)
    accepted,relative,absolute,amp_error,phase_error=_validate_pg(values,model,auxiliary.thresholds)
    rejected_pg=sum(r['band']=='Full' and r['swath']==reference_swath for r in rejected)
    invalid_fraction=float((np.count_nonzero(~accepted)+rejected_pg)/(len(accepted)+rejected_pg))
    if auxiliary.pg_source!='Extracted':
        raise ProcessingError('RAW_CAL_MODEL_SELECTED', 'AUX_PP1 selects a PG model; automatic measured calibration requires explicit Extracted PG source')
    if invalid_fraction>auxiliary.thresholds['maxNumInvalidPgValFraction'] or np.count_nonzero(accepted)<2:
        raise ProcessingError('RAW_CAL_PG_QUALITY', 'Too few valid measured PG values; a model is not substituted')
    average_delay=float(np.mean([r['internal_delay_seconds'] for r,ok in zip(pg,accepted) if ok]))
    correction,extrapolated=interpolate_complex_drift(times[accepted],values[accepted],np.asarray(sample_times),
        maximum_gap_seconds=config.maximum_interpolation_gap_seconds,
        maximum_extrapolation_seconds=config.maximum_extrapolation_seconds)
    source=(auxiliary.replica_source if config.replica_source=='aux' else config.replica_source.capitalize())
    replicas=[]
    replica_map={}
    reference_records=[]
    indices=np.empty(len(pulses),dtype=np.int32)
    delay_bias=np.empty(len(pulses),dtype=np.float64)
    tx_bias=np.empty(len(pulses),dtype=np.float64)
    quality=np.ones(len(pulses),dtype=np.uint16)
    quality[extrapolated] |= 2
    correction=correction.astype(np.complex128)
    image_reference={}
    for record in images:
        image_reference.setdefault((record['swath'],record['waveform']),record)
    ref_images=[r for r in images if r['swath']==reference_swath]
    if not ref_images:
        raise ProcessingError('RAW_CAL_SEQUENCE', 'Image RxCal of the reference swath is required for gain-offset measurement')
    ref_rx_power=ref_images[0]['rx_power']
    if not math.isfinite(ref_rx_power) or ref_rx_power<=0:
        raise ProcessingError('RAW_CAL_RX_GAIN', 'Reference RxCal power is invalid')
    for i,(pulse,swath) in enumerate(zip(pulses,swaths)):
        check_cancelled(cancelled)
        # Current RX sampling rate and RANK-earlier TX waveform are distinct.
        c=pulse.transmit_packet.configuration
        waveform=(float(pulse.packet.sample_rate),int(c.tx_pulse_length),int(c.tx_pulse_start_freq),int(c.tx_ramp_rate))
        key=(swath,waveform)
        parameters=auxiliary.channels[(swath,polarization)]
        image=image_reference.get(key)
        if image is None:
            raise ProcessingError('RAW_CAL_WAVEFORM', 'No image calibration matches the actual RANK-resolved echo waveform')
        if parameters.azimuth_time_bias and config.azimuth_time_bias_convention == 'reject_nonzero':
            raise ProcessingError('RAW_CAL_AZIMUTH_BIAS', 'Nonzero AUX azimuth time bias disabled by caller')
        if source=='Extracted' and (parameters.extracted_gain.real<=0 or
                abs(parameters.extracted_gain.imag)>1e-12*abs(parameters.extracted_gain)):
            raise ProcessingError('RAW_CAL_AUXILIARY', 'Extracted-gain phase must be zero; replica already contains the channel phase')
        if key not in replica_map:
            if source=='Extracted':
                template,fit=_fit_replica(image['extracted'],image['nominal'],config)
            else:
                template=np.asarray(image['nominal']/np.sqrt(np.mean(abs(image['nominal'])**2)),dtype=np.complex64)
                template.flags.writeable=False
                fit={'amplitude_coefficients':parameters.amplitude_coefficients.tolist(),
                     'phase_coefficients_cycles':parameters.phase_coefficients.tolist(),
                     'source':'Explicit AUX_INS nominal polynomial'}
            replica_map[key]=len(replicas)
            replicas.append(template)
            reference_records.append({'swath':swath,'waveform':list(waveform),'source':source,
                'time':image['time'],'quality':image['quality'],'fit':fit,
                'spectral':image['spectral'],'packets':image['packets'],
                'rx_power':image['rx_power'],'rx_gain_db':image['rx_gain_db'],
                'chirp_start_offset_seconds':image['chirp_start_offset_seconds'],
                'sha256':hashlib.sha256(template.tobytes()).hexdigest()})
        indices[i]=replica_map[key]
        if image['rx_power']<=0:
            raise ProcessingError('RAW_CAL_RX_GAIN', 'Image RxCal power is not positive')
        # DAD4-38 uses this measured POWER ratio. Preserve the published
        # equation's convention; this is not an arbitrary sqrt conversion.
        correction[i] *= ref_rx_power/image['rx_power']
        correction[i] *= parameters.extracted_gain if source=='Extracted' else parameters.nominal_gain
        gain_db=pulse.packet.configuration.get_rx_gain_db()
        attenuation_factor=10**((image['rx_gain_db']-gain_db)/20)
        correction[i] *= attenuation_factor
        if gain_db!=image['rx_gain_db']:
            quality[i] |= 4
        delay_bias[i]=-average_delay-parameters.swst_bias-image['chirp_start_offset_seconds']
        expected_tx=gps_to_utc(pulse.transmit_packet.gps_time,gps_utc_offset_seconds=config.gps_utc_offset_seconds)+auxiliary.delta_tx_latch
        signed_bias = (-parameters.azimuth_time_bias if config.azimuth_time_bias_convention == 'subtract_from_processing_epoch'
                       else parameters.azimuth_time_bias)
        tx_bias[i]=expected_tx-pulse.transmit_time+signed_bias
    gain=np.asarray(1/correction,dtype=np.complex64)
    if np.any(abs(gain)==0) or not np.all(np.isfinite(gain)):
        raise ProcessingError('RAW_CAL_DRIFT_ZERO', 'Applied calibration gain overflows or is zero')
    for record in raw_inputs+list(auxiliary.inputs):
        p=Path(record['path'])
        if p.stat().st_size!=record['size_bytes'] or sha256_file(p,cancelled=cancelled)!=record['sha256']:
            raise ProcessingError('RAW_CAL_SOURCE_CHANGED', 'Calibration source changed during processing')
    pg_records=[]
    for i,r in enumerate(pg):
        pg_records.append({'time':r['time'],'internal_delay_seconds':r['internal_delay_seconds'],
            'correction_re':float(values[i].real),'correction_im':float(values[i].imag),
            'valid':bool(accepted[i]),'relative_valid':bool(relative[i]),'absolute_valid':bool(absolute[i]),
            'amplitude_model_absolute_error':float(amp_error[i]),'phase_model_error_radians':float(phase_error[i]),
            'quality':r['quality'],'spectral':r['spectral'],'packets':r['packets']})
    metadata={'kind':'SENTINEL1_MEASURED_INTERNAL_CALIBRATION','platform':platform,'polarization':polarization,
        'data_take_id':take,'instrument_configuration_id':configuration_id,'mode':timeline['mode'],'product_id':config.product_id,
        'pg_source':'Extracted','replica_source':source,'automatic_packet_extraction':True,
        'threshold_units':{'maxXCorrPulseIrw':'original samples','maxPgAmpError':'absolute amplitude',
                           'maxPgPhaseError':'radians'},
        'source_equations':('S1CD-PL-ASD-IN06-0013 issue7:9.2-10..9.2-13; DI-MPC-IPFDPM 2/5:6-3,9-17..9-18'
                            if platform in {'S1C','S1D'} else
                            'DI-MPC-IPFDPM 2/5:4-29..4-45,6-3,9-17..9-18; AUX specification3/15'),
        'reference_swath':reference_swath,'mean_internal_delay_seconds':average_delay,
        'ascending_node_time':config.ascending_node_time,'invalid_pg_fraction':invalid_fraction,
        'pg_records':pg_records,'image_references':reference_records,'rejected_sequences':rejected,
        'inputs':raw_inputs+list(auxiliary.inputs),'auxiliary_release_validity':'Caller-selected; data XML has no validity end date',
        'range_filter_convention':'Unit-RMS measured/declared nominal chirp, linear matched correlation divided by template energy',
        'range_delay_convention':'Added bias = -measured internal delay - AUX swstBias - nominal pulse trimming origin; template begins at its declared reference start',
        'drift_convention':'Multiply RAW by Cartesian linearly interpolated PG; focuser receives instrument_gain=1/correction',
        'azimuth_time_bias_convention':config.azimuth_time_bias_convention,
        'azimuth_time_bias_units':'seconds; signed AUX correction applied to focus azimuth epoch once',
        'azimuth_time_bias_external_ipf_parity_verified':False,
        'rx_attenuation_convention':'Multiply by 10**((ImageRxCal_gain_db-Echo_gain_db)/20)',
        'quality_bits':{'1':'Measured PG applied','2':'Explicitly bounded extrapolation','4':'RX attenuation changed from Image RxCal'},
        'quality_counts':{'pulses':len(pulses),'extrapolated':int(np.count_nonzero(extrapolated)),
                          'rx_attenuation_corrected':int(np.count_nonzero(quality&4))},
        'absolute_backscatter_calibrated':False,'scientific_acceptance':False,
        'pulse_array_sha256':{name:hashlib.sha256(value.tobytes()).hexdigest() for name,value in
            [('instrument_gain',gain),('range_delay_bias_seconds',delay_bias),('transmit_time_bias_seconds',tx_bias),
             ('quality',quality),('replica_indices',indices)]},
        'limits':{'maximum_sequence_seconds':config.maximum_sequence_seconds,
                  'maximum_interpolation_gap_seconds':config.maximum_interpolation_gap_seconds,
                  'maximum_extrapolation_seconds':config.maximum_extrapolation_seconds,
                  'memory_limit_mb':config.memory_limit_mb,'spectral_floor_relative':config.spectral_floor_relative,
                  'maximum_saturation_fraction':config.maximum_saturation_fraction}}
    for array in (gain,delay_bias,tx_bias,quality,indices):
        array.flags.writeable=False
    return InternalCalibrationResult(gain,delay_bias,tx_bias,quality,indices,tuple(replicas),metadata,
                                     paths+auxiliary.input_paths)
