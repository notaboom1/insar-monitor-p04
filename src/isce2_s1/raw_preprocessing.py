"""Measured, bounded RAW I/Q and receiver-transient corrections.

DI-MPC-IPFDPM 2/5 sections 4.1 and 9.2 define the estimators and order.
Original AUX_PP1 flags select the operations; original AUX_INS supplies GV1
and GV2. There is no default gain curve or unmeasured nominal replacement.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import math

import numpy as np

from .errors import ProcessingError
from .raw_auxiliary import (_load, _one, _text, _records, _array, _number,
                            _boolean, load_calibration_auxiliary)
from .raw_calibration import InternalCalibrationConfig, _PacketRef, _read_selected
from .runtime import check_cancelled, sha256_file


_FLAGS = ('correctIQBiasFlag', 'correctIQGainImbalanceFlag',
          'correctIQOrthogonalityFlag', 'correctRxVariationFlag')


def _auxiliary(config, platform, cancelled):
    base = load_calibration_auxiliary(config.aux_ins, config.aux_pp1,
        platform=platform, product_id=config.product_id, cancelled=cancelled)
    instrument, _ = _load(config.aux_ins, 'ins', platform)
    processor, _ = _load(config.aux_pp1, 'pp1', platform)
    products = [p for p in _records(processor, 'productList', 'product')
                if _text(p, 'productId') == config.product_id]
    common = _one(products[0], 'commonProcParams')
    flags = {name: _boolean(common, name) for name in _FLAGS}
    pre = _one(products[0], 'preProcParams')
    limits = {name: _number(pre, name) for name in
              ('inputMeanExpected', 'inputMeanThreshold', 'inputStdDevExpected', 'inputStdDevThreshold')}
    if limits['inputMeanThreshold'] < 0 or limits['inputStdDevThreshold'] < 0:
        raise ProcessingError('RAW_PREPROCESS_AUXILIARY', 'Input statistics thresholds cannot be negative')
    models = {}
    if flags['correctRxVariationFlag']:
        for swath in _records(instrument, 'swathParamsList', 'swathParams'):
            name = _text(swath, 'swath')
            for record in _records(swath, 'rxVariationCorrectionParamsList', 'rxVariationCorrectionParams'):
                key = name, _text(record, 'rxPolarisation')
                trend = _array(record, 'gainTrendCoefficients')
                overshoot = _array(record, 'gainOvershootCoefficients')
                if key in models or key[1] not in {'H', 'V'} or len(trend) != 8 or len(overshoot) != 5:
                    raise ProcessingError('RAW_PREPROCESS_AUXILIARY', 'Duplicate or malformed receiver variation coefficients')
                models[key] = trend, overshoot
    return base, flags, limits, models


def receiver_amplitude_correction(sample_rate_hz, delay_after_current_tx_seconds,
                                  sample_count, trend, overshoot, *, first_sample=0):
    """DAD 9-9..9-16: inverse square root of the measured power-gain model.

The polynomial coefficient order is p0..p4,q0..q2; overshoot is a,b,c,d,phi.
Both time axes are microseconds. The current PRI's TX, not the RANK-earlier
target-illuminating TX, establishes the receiver recovery time.
"""
    trend, overshoot = np.asarray(trend, float), np.asarray(overshoot, float)
    if (trend.shape != (8,) or overshoot.shape != (5,) or
            not np.all(np.isfinite(trend)) or not np.all(np.isfinite(overshoot)) or
            not math.isfinite(sample_rate_hz) or sample_rate_hz <= 0 or
            not math.isfinite(delay_after_current_tx_seconds) or delay_after_current_tx_seconds < 0 or
            isinstance(sample_count, bool) or not isinstance(sample_count, (int, np.integer)) or sample_count < 1 or
            isinstance(first_sample, bool) or not isinstance(first_sample, (int, np.integer)) or first_sample < 0):
        raise ProcessingError('RAW_RX_TIMING', 'Invalid receiver gain model or sample-time support')
    ts = (first_sample + np.arange(sample_count, dtype=float)) * (1e6 / sample_rate_hz)
    t1 = ts + delay_after_current_tx_seconds * 1e6
    with np.errstate(over='ignore', invalid='ignore', divide='ignore'):
        denominator = np.polynomial.polynomial.polyval(t1, trend[5:])
        scale = np.polynomial.polynomial.polyval(np.abs(t1), np.abs(trend[5:]))
        if np.any(np.abs(denominator) <= 64*np.finfo(float).eps*np.maximum(scale, np.finfo(float).tiny)):
            raise ProcessingError('RAW_RX_MODEL_SINGULAR', 'Receiver gain trend denominator is singular on the acquired grid')
        gv1 = np.polynomial.polynomial.polyval(t1, trend[:5]) / denominator
        a, b, c, d, phi = overshoot
        gv2 = a * np.exp(-b*ts) * np.sin(d*ts+phi) + c
        correction = np.power(10., -(gv1+gv2)/20.)
    if not np.all(np.isfinite(correction)) or np.any(correction <= 0):
        raise ProcessingError('RAW_RX_MODEL_RANGE', 'Receiver gain model produces a zero or nonfinite amplitude correction')
    return correction


@dataclass(frozen=True)
class RawPreprocessingResult:
    group_indices: np.ndarray
    sample_counts: np.ndarray
    sample_rates_hz: np.ndarray
    delay_after_current_tx_seconds: np.ndarray
    groups: tuple[dict, ...]
    metadata: dict
    input_paths: tuple[Path, ...]
    flags: dict
    chunk_samples: int
    memory_limit_mb: int
    _cancelled: object = field(default=None, repr=False)

    def correct_samples(self, pulse_index, samples):
        """Return one corrected complex64 echo line, without changing input."""
        if (isinstance(pulse_index, bool) or not isinstance(pulse_index, (int, np.integer)) or
                not 0 <= pulse_index < len(self.group_indices)):
            raise IndexError('Selected pulse index is out of bounds')
        values = np.asarray(samples)
        count = int(self.sample_counts[pulse_index])
        if values.shape != (count,) or values.dtype.kind != 'c':
            raise ProcessingError('RAW_PREPROCESS_SAMPLES', 'Samples must be a complex vector on the selected packet grid')
        block = min(self.chunk_samples, count)
        if count*24 + block*160 > self.memory_limit_mb*1024**2//2:
            raise ProcessingError('RAW_PREPROCESS_MEMORY', 'Receiver correction workspace exceeds its allowance')
        result = np.empty(count, dtype=np.complex64)
        group = self.groups[int(self.group_indices[pulse_index])]
        offset = complex(*group['additive_bias']) if self.flags['correctIQBiasFlag'] else 0j
        rho = group['gain_ratio'] if self.flags['correctIQGainImbalanceFlag'] else 1.
        theta = group['quadrature_departure_radians'] if self.flags['correctIQOrthogonalityFlag'] else 0.
        for start in range(0, count, block):
            check_cancelled(self._cancelled)
            stop = min(count, start+block)
            z = np.asarray(values[start:stop], dtype=np.complex128)+offset
            if not np.all(np.isfinite(z)):
                raise ProcessingError('RAW_PREPROCESS_SAMPLES', 'Nonfinite decoded echo samples')
            i = z.real
            q = rho*z.imag
            if self.flags['correctIQOrthogonalityFlag']:
                q = q/math.cos(theta) - i*math.tan(theta)
            z = i+1j*q
            if self.flags['correctRxVariationFlag']:
                z *= receiver_amplitude_correction(float(self.sample_rates_hz[pulse_index]),
                    float(self.delay_after_current_tx_seconds[pulse_index]), stop-start,
                    group['gain_trend_coefficients'], group['gain_overshoot_coefficients'], first_sample=start)
            with np.errstate(over='ignore', invalid='ignore'):
                result[start:stop] = z
            if not np.all(np.isfinite(result[start:stop])):
                raise ProcessingError('RAW_PREPROCESS_RANGE', 'Corrected echo exceeds the complex64 numeric range')
        return result


def _statistics(path, indices, pulses, config, cancelled):
    """Merge centred per-line moments; retain only bounded packet evidence."""
    total = 0
    mean = np.zeros(2, dtype=float)
    m2 = np.zeros(2, dtype=float)
    fisher = []
    evidence = []
    singular_lines = 0
    for index in indices:
        check_cancelled(cancelled)
        packet = pulses[index].packet
        if packet.sample_count*96 > config.memory_limit_mb*1024**2//2:
            raise ProcessingError('RAW_PREPROCESS_MEMORY', 'Statistics line exceeds its workspace allowance')
        values, source = _read_selected(_PacketRef(path, packet, 0.), cancelled)
        i, q = values.real.astype(float), values.imag.astype(float)
        local_mean = np.array([np.mean(i), np.mean(q)])
        i -= local_mean[0]
        q -= local_mean[1]
        local_m2 = np.array([np.dot(i, i), np.dot(q, q)])
        n = len(values)
        delta = local_mean-mean
        new_total = total+n
        m2 += local_m2 + delta*delta*(total*n/new_total)
        mean += delta*(n/new_total)
        total = new_total
        covariance_scale = math.sqrt(float(local_m2[0]*local_m2[1]))
        if covariance_scale > 0:
            correlation = float(np.dot(i, q)/covariance_scale)
            if not -1 < correlation < 1:
                singular_lines += 1
            else:
                fisher.append(math.atanh(correlation))
        else:
            singular_lines += 1
        evidence.append(source)
    if total < config.statistics_minimum_samples:
        raise ProcessingError('RAW_PREPROCESS_SUPPORT', 'Insufficient measured echo samples for the requested statistics')
    std = np.sqrt(m2/total)
    rho = float(std[0]/std[1]) if std[1] > 0 else None
    bounds = 3*std/math.sqrt(total)
    record = {'sample_count':total, 'sampled_lines':len(indices), 'mean_i':float(mean[0]), 'mean_q':float(mean[1]),
        'standard_deviation_i':float(std[0]), 'standard_deviation_q':float(std[1]),
        'additive_bias':[-float(mean[0]), -float(mean[1])], 'gain_ratio':rho,
        'bias_significant_i':bool(abs(mean[0]) > bounds[0]), 'bias_significant_q':bool(abs(mean[1]) > bounds[1]),
        'gain_significant':bool(rho is not None and abs(rho-1) > 3/math.sqrt(total)),
        'singular_correlation_lines':singular_lines, 'packets':evidence,
        'quadrature_departure_radians':None, 'quadrature_bounds_radians':None}
    if fisher:
        mu, sigma = float(np.mean(fisher)), float(np.std(fisher))
        correlation = math.tanh(mu)
        record.update({'quadrature_departure_radians':math.asin(correlation),
            'quadrature_bounds_radians':[math.asin(math.tanh(mu-sigma)), math.asin(math.tanh(mu+sigma))],
            'fisher_mean':mu, 'fisher_standard_deviation':sigma, 'correlation_line_count':len(fisher)})
    else:
        record['correlation_line_count'] = 0
    return record


def prepare_raw_preprocessing(raw_path, *, platform, selected_pulses, config, cancelled=None):
    """Measure selected echoes and prepare their original-AUX corrections.

Pass the same ordered, metadata-only RANK-resolved pulses used by the focuser.
Each group is one logical swath, receive polarization, sample rate and header
attenuation. Uniformly spaced complete lines give bounded deterministic sample
support. This is a measured-statistics implementation; legacy ASAR nominal
replacement parameters absent from Sentinel AUX files are never invented.
"""
    config = InternalCalibrationConfig(**config) if isinstance(config, dict) else config
    if not isinstance(config, InternalCalibrationConfig):
        raise ProcessingError('RAW_PREPROCESS_CONFIG', 'InternalCalibrationConfig is required')
    config.validate()
    check_cancelled(cancelled)
    path = Path(raw_path)
    if not path.is_file() or path.is_symlink():
        raise ProcessingError('RAW_PREPROCESS_INPUT', 'A regular, non-symlink RAW echo file is required')
    path = path.resolve()
    pulses = list(selected_pulses)
    if not pulses or len(pulses)*4096 > config.memory_limit_mb*1024**2//8:
        raise ProcessingError('RAW_PREPROCESS_MEMORY', 'Selected pulse metadata is empty or exceeds its allowance')
    auxiliary, flags, limits, models = _auxiliary(config, platform, cancelled)
    raw_input = {'path':str(path), 'size_bytes':path.stat().st_size,
                 'sha256':sha256_file(path, cancelled=cancelled), 'role':'RAW_STATISTICS_SOURCE'}
    first = pulses[0].packet
    identity = (first.data_take_id, int(first.secondary.fixed_ancillary_data.ecc_num),
                int(first.secondary.fixed_ancillary_data.instrument_configuration_id))
    timeline = auxiliary.timelines.get(identity[1])
    if timeline is None or not config.product_id.startswith(timeline['mode']+'_'):
        raise ProcessingError('RAW_PREPROCESS_SELECTION', 'AUX timeline/product does not match the echo acquisition')
    grouped = {}
    counts = np.empty(len(pulses), dtype=np.int64)
    rates = np.empty(len(pulses), dtype=float)
    delays = np.empty(len(pulses), dtype=float)
    group_indices = np.empty(len(pulses), dtype=np.int32)
    previous_index = -1
    for index, pulse in enumerate(pulses):
        check_cancelled(cancelled)
        p, cfg = pulse.packet, pulse.packet.configuration
        if (p.signal_type != 0 or cfg.error_flag or p.index <= previous_index or p.index >= config.maximum_packets or
                (p.data_take_id, int(p.secondary.fixed_ancillary_data.ecc_num),
                 int(p.secondary.fixed_ancillary_data.instrument_configuration_id)) != identity):
            raise ProcessingError('RAW_PREPROCESS_SELECTION', 'Echo selection mixes acquisition/configuration, order or error states')
        previous_index = p.index
        swath = timeline['swath_map'].get(p.swath_number)
        if swath is None or p.rx_channel not in {0, 1}:
            raise ProcessingError('RAW_PREPROCESS_SELECTION', 'Echo swath or receive channel is unsupported')
        rx = 'V' if p.rx_channel == 0 else 'H'
        tx = 'V' if int(cfg.sas.polarization) >= 4 else 'H'
        key = swath, tx+rx, float(p.sample_rate), int(cfg.rx_gain)
        grouped.setdefault(key, []).append(index)
        counts[index], rates[index] = p.sample_count, p.sample_rate
        delays[index] = cfg.get_swst_sec()+cfg.get_delta_t_suppr_sec()-cfg.get_tx_pulse_length_sec()
        if flags['correctRxVariationFlag'] and delays[index] < 0:
            raise ProcessingError('RAW_RX_TIMING', 'Acquired receive window precedes the current transmit pulse end')
    groups = []
    for key, all_indices in grouped.items():
        check_cancelled(cancelled)
        chosen = np.linspace(0, len(all_indices)-1, min(len(all_indices), config.statistics_maximum_lines), dtype=np.int64)
        indices = [all_indices[int(i)] for i in chosen]
        stats = _statistics(path, indices, pulses, config, cancelled)
        if flags['correctIQGainImbalanceFlag'] and (stats['gain_ratio'] is None or stats['gain_ratio'] <= 0):
            raise ProcessingError('RAW_IQ_SINGULAR', 'Measured I/Q variances cannot determine gain imbalance')
        theta = stats['quadrature_departure_radians']
        if flags['correctIQOrthogonalityFlag'] and (theta is None or
                stats['correlation_line_count'] < 2 or stats['singular_correlation_lines'] or abs(math.cos(theta)) < 1e-8):
            raise ProcessingError('RAW_IQ_SINGULAR', 'Measured line correlations cannot determine a stable quadrature correction')
        mean_out = any(abs(stats['mean_'+c]-limits['inputMeanExpected']) > limits['inputMeanThreshold'] for c in ('i', 'q'))
        std_out = any(abs(stats['standard_deviation_'+c]-limits['inputStdDevExpected']) > limits['inputStdDevThreshold'] for c in ('i', 'q'))
        if mean_out or std_out:
            raise ProcessingError('RAW_PREPROCESS_QUALITY', 'Measured RAW mean/standard deviation exceeds original AUX_PP1 limits')
        stats.update({'swath':key[0], 'polarization':key[1], 'sample_rate_hz':key[2], 'rx_gain_code':key[3],
                      'input_mean_outside_nominal_range':mean_out, 'input_stddev_outside_nominal_range':std_out})
        if flags['correctRxVariationFlag']:
            model = models.get((key[0], key[1][1]))
            if model is None:
                raise ProcessingError('RAW_PREPROCESS_AUXILIARY', 'No original receiver variation model for selected swath/channel')
            stats.update({'gain_trend_coefficients':model[0].tolist(), 'gain_overshoot_coefficients':model[1].tolist()})
        group_indices[all_indices] = len(groups)
        groups.append(stats)
    inputs = [raw_input]+list(auxiliary.inputs)
    for record in inputs:
        p = Path(record['path'])
        if p.stat().st_size != record['size_bytes'] or sha256_file(p, cancelled=cancelled) != record['sha256']:
            raise ProcessingError('RAW_CAL_SOURCE_CHANGED', 'Preprocessing source changed during statistics preparation')
    metadata = {'kind':'SENTINEL1_MEASURED_RAW_PREPROCESSING', 'platform':platform,
        'product_id':config.product_id, 'flags':flags, 'groups':groups, 'inputs':inputs,
        'source_equations':'DI-MPC-IPFDPM 2/5:4-1..4-23,9-1..9-16; AUX specification3/14',
        'statistics_sampling':'Uniformly spaced complete selected echo lines per swath/polarization/rate/attenuation',
        'bias_convention':'additive_bias = -measured_mean; enforces zero mean as required by section9.2.1',
        'statistics_significance_policy':'Diagnostics retained; no undocumented ASAR nominal-value substitution',
        'correction_order':['I/Q bias', 'I/Q gain imbalance', 'I/Q non-orthogonality', 'receiver GV1/GV2 amplitude'],
        'receiver_time_convention':'t_s = sample/fs; Delta = current SWST + decimation suppression - current TX duration; both axes in microseconds',
        'receiver_amplitude_convention':'Multiply complex samples by 10**(-(GV1_dB+GV2_dB)/20)',
        'maximum_statistics_lines_per_group':config.statistics_maximum_lines,
        'minimum_statistics_samples_per_group':config.statistics_minimum_samples,
        'memory_limit_mb':config.memory_limit_mb, 'scientific_acceptance':False}
    for array in (group_indices, counts, rates, delays):
        array.flags.writeable = False
    return RawPreprocessingResult(group_indices, counts, rates, delays, tuple(groups), metadata,
        (path,)+auxiliary.input_paths, flags, config.preprocessing_chunk_samples, config.memory_limit_mb, cancelled)
