"""Derived antenna/aperture radiometry for point-normalized backprojection.

An AUX_CAL constant applies to the DAD-normalized processor, not directly to a
mean backprojection. This module computes range impulse-response energy and a
local spatial-frequency Parseval normalization for the actual aperture. The
model is explicitly local and paraxial; it does not establish IPF equivalence,
terrain-flattened gamma0, or independent scientific acceptance.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict, replace
from pathlib import Path
import hashlib
import math

import numpy as np
from scipy.fft import fft, ifft, next_fast_len

from .antenna import AntennaIllumination, BeamPattern, _number, _text, _xml
from .errors import ProcessingError
from .geometry import surface_normal
from .runtime import check_cancelled, sha256_file

C = 299792458.


def _replica(replica):
    p = np.asarray(replica, np.complex128)
    if p.ndim != 1 or not 2 <= p.size <= 2_000_000 or not np.all(np.isfinite(p)):
        raise ProcessingError('RADIOMETRY_REPLICA', 'Expected a finite complex replica vector of length2..2000000')
    energy = float(np.vdot(p,p).real)
    if not np.isfinite(energy) or energy <= 0:
        raise ProcessingError('RADIOMETRY_REPLICA', 'Replica energy must be finite and positive')
    return p, energy


def replica_noise_covariance(replica, half_width):
    """Covariance of amplitude-normalized range compression at lags0..2H-1.

    C[d] = sum(conj(p[k])*p[k+d])/E**2. It is referred to complex white noise
    of unit E[abs(noise)**2] before range compression. For coefficients b_i
    applied as sum(b_i*y_i), variance is sum_i,j b_i*conj(b_j)*C[i-j].
    Negative lags are conjugated. Instrument-gain scaling is a separate stage.
    """
    p, energy = _replica(replica)
    if isinstance(half_width,bool) or not isinstance(half_width,int) or not 2 <= half_width <= 32:
        raise ProcessingError('RADIOMETRY_SINC', 'Half width must be an integer in2..32')
    result = np.zeros(2*half_width, np.complex128)
    for lag in range(min(len(result),len(p))):
        result[lag] = np.vdot(p[:len(p)-lag],p[lag:])/energy**2
    return result


def interpolation_noise_energy(coefficients, covariance):
    """Exact Toeplitz coefficient energy, useful for validating native sinc."""
    b, cov = np.asarray(coefficients,np.complex128), np.asarray(covariance,np.complex128)
    if (b.ndim < 1 or cov.ndim != 1 or len(cov) < b.shape[-1]
            or not np.all(np.isfinite(b)) or not np.all(np.isfinite(cov))):
        raise ProcessingError('RADIOMETRY_COVARIANCE', 'Finite coefficients and enough covariance lags are required')
    total = np.sum(np.abs(b)**2,axis=-1)*cov[0].real
    for lag in range(1,b.shape[-1]):
        total += 2*np.real(np.sum(b[...,lag:]*np.conj(b[...,:-lag]),axis=-1)*cov[lag])
    scale = np.sum(np.abs(b),axis=-1)**2*abs(cov[0])
    if np.any(total < -1e-12*np.maximum(scale,np.finfo(float).tiny)):
        raise ProcessingError('RADIOMETRY_COVARIANCE', 'Covariance gives negative coefficient energy')
    return np.maximum(total,0.)


@dataclass(frozen=True)
class RangeResponseMetrics:
    replica_energy: float
    matched_area_m: float
    reference_area_m: float | None
    sample_rate_hz: float
    replica_sha256: str
    reference_model: str = 'DAD_2.5_L1_inverse_amplitude_replica_unit_energy'


def range_response_metrics(replica, sample_rate_hz, *, cancelled=None,
                           minimum_replica_relative_amplitude=1e-6,
                           reference_template=None, require_reference=True):
    """Integrate actual range response and DAD L1 reference response.

    The backprojector uses p correlated with p, divided by E, so its on-target
    response is1. DAD6.1.1 uses the inverse-amplitude chirp p/abs(p)**2, then
    normalizes that filter to unit energy. Each integral is the complete
    linear response power times c/(2fs), with no circular wrap or truncated
    sidelobe sum. The interpolation model is bandlimited at the sample rate.
    """
    p, energy = _replica(replica)
    if not np.isfinite(sample_rate_hz) or sample_rate_hz <= 0:
        raise ProcessingError('RADIOMETRY_SAMPLE_RATE', 'Sample rate must be positive Hz')
    if not np.isfinite(minimum_replica_relative_amplitude) or not 0 < minimum_replica_relative_amplitude < 1:
        raise ProcessingError('RADIOMETRY_REPLICA', 'Replica support threshold must be in(0,1)')
    magnitude = np.abs(p)
    model = 'DAD_2.5_L1_inverse_amplitude_replica_unit_energy'
    if reference_template is not None:
        reference, reference_energy = _replica(reference_template)
        if not np.isclose(reference_energy, 1., rtol=1e-6, atol=0):
            raise ProcessingError('RADIOMETRY_REFERENCE_FILTER', 'Supplied correlation template must have explicit unit energy')
        model = 'supplied_unit_energy_correlation_template'
    elif np.any(magnitude <= magnitude.max()*minimum_replica_relative_amplitude):
        if require_reference:
            raise ProcessingError('RADIOMETRY_REPLICA_ZERO', 'Inverse-amplitude DAD reference cannot cover zero/tapered-away replica samples')
        reference, reference_energy, model = None, None, 'no_reference_operator_requested'
    else:
        reference = p/(magnitude*magnitude)
        reference_energy = float(np.vdot(reference,reference).real)
    check_cancelled(cancelled)
    nfft = next_fast_len(max(2*len(p)-1, len(p)+(len(reference) if reference is not None else 1)-1))
    signal = fft(p,nfft)
    matched = signal*np.conj(signal)/energy
    # Parseval: complete time-domain sum equals spectral energy divided by nfft.
    spacing = C/(2*sample_rate_hz)
    matched_area = float(np.vdot(matched,matched).real/nfft*spacing)
    if reference is None:
        reference_area = None
    else:
        ref_spectrum = signal*np.conj(fft(reference,nfft))/math.sqrt(reference_energy)
        reference_area = float(np.vdot(ref_spectrum,ref_spectrum).real/nfft*spacing)
    check_cancelled(cancelled)
    return RangeResponseMetrics(energy,matched_area,reference_area,float(sample_rate_hz),
                                hashlib.sha256(np.ascontiguousarray(p).tobytes()).hexdigest(), model)


def azimuth_power_integral(pattern, *, direction_cosine_bounds=None, quadrature_order=8):
    """Integrate measured AAP power over u=sin(azimuth), using dB interpolation.

    This is the antenna-weighted frequency measure in DAD9.15/6.3.4.1.2,
    since Doppler=2*speed*u/wavelength. The supplied LUT's entire support is
    used unless an explicit Doppler direction-cosine interval is supplied.
    There is no sinc substitute or unmeasured extension past that LUT.
    """
    if not isinstance(pattern,BeamPattern):
        raise ProcessingError('RADIOMETRY_PATTERN', 'A measured BeamPattern is required')
    if not isinstance(quadrature_order,int) or not 2 <= quadrature_order <= 64:
        raise ProcessingError('RADIOMETRY_QUADRATURE', 'Quadrature order must be2..64')
    theta = np.deg2rad(pattern.azimuth_angles_deg)
    db_values = pattern.azimuth_db
    if direction_cosine_bounds is not None:
        low,high = direction_cosine_bounds
        if not np.isfinite(low) or not np.isfinite(high) or not -1 < low < high < 1:
            raise ProcessingError('RADIOMETRY_PATTERN','Invalid AAP direction-cosine integration interval')
        endpoints = np.arcsin([low,high])
        if endpoints[0] < theta[0] or endpoints[1] > theta[-1]:
            raise ProcessingError('RADIOMETRY_PATTERN_COVERAGE','Measured AAP does not cover one complete reference PRF interval')
        selected = theta[(theta > endpoints[0]) & (theta < endpoints[1])]
        old = theta
        theta = np.r_[endpoints[0],selected,endpoints[1]]
        db_values = np.interp(theta,old,db_values)
    nodes, weights = np.polynomial.legendre.leggauss(quadrature_order)
    half = np.diff(theta)/2
    query = (theta[:-1]+theta[1:])[:,None]/2+half[:,None]*nodes
    fraction = (nodes+1)/2
    db = db_values[:-1,None]*(1-fraction)+db_values[1:,None]*fraction
    integral = float(np.sum(half[:,None]*weights*10.**(db/10)*np.cos(query)))
    if not np.isfinite(integral) or integral <= 0:
        raise ProcessingError('RADIOMETRY_PATTERN', 'Antenna power integral must be finite and positive')
    return integral


@dataclass(frozen=True)
class AuxRadiometricConfig:
    aux_pp1: str | Path
    product_id: str
    reference_range_m: float
    maximum_pri_gap_factor: float = 1.5
    minimum_pulses: int = 4
    maximum_evaluations: int = 2_000_000
    reference_filter_file: str | Path | None = None
    absolute_scale_file: str | Path | None = None
    require_absolute_scale: bool = True

    @property
    def input_paths(self):
        from .raw_models import auxiliary_input_paths
        return [*auxiliary_input_paths(self.aux_pp1),
                *([Path(self.reference_filter_file)] if self.reference_filter_file is not None else []),
                *([Path(self.absolute_scale_file)] if self.absolute_scale_file is not None else [])]

    def validate(self):
        if not self.product_id or not np.isfinite(self.reference_range_m) or self.reference_range_m <= 0:
            raise ProcessingError('RADIOMETRY_CONFIG', 'Product identifier and positive IPF reference range are required')
        if not np.isfinite(self.maximum_pri_gap_factor) or self.maximum_pri_gap_factor < 1:
            raise ProcessingError('RADIOMETRY_CONFIG', 'Maximum PRI gap factor must be at least1')
        for name in ('minimum_pulses','maximum_evaluations'):
            value = getattr(self,name)
            if isinstance(value,bool) or not isinstance(value,int) or value < 1:
                raise ProcessingError('RADIOMETRY_CONFIG', name+' must be a positive integer')
        if not isinstance(self.require_absolute_scale, bool):
            raise ProcessingError('RADIOMETRY_CONFIG', 'require_absolute_scale must be Boolean')
        if self.reference_filter_file is not None and self.absolute_scale_file is not None:
            raise ProcessingError('RADIOMETRY_CONFIG', 'Choose an original reference operator or independent target scale')


@dataclass(frozen=True)
class RadiometricSample:
    psf_area_weight: np.ndarray
    valid: np.ndarray
    rcs_amplitude_gain: np.ndarray


def _processing_gain(path, product_id, swath, polarization, *, cancelled=None):
    root, source_path, digest = _xml(path,'l1AuxiliaryProcessorParameters',cancelled=cancelled)
    products = [p for p in root.findall('productList/product') if p.findtext('productId') == product_id]
    if len(products) != 1:
        raise ProcessingError('RADIOMETRY_AUX_SELECTION', 'AUX_PP1 productId must select exactly one product')
    slc = products[0].find('slcProcParams')
    if slc is None:
        raise ProcessingError('RADIOMETRY_AUX_SELECTION', 'AUX_PP1 selection has no SLC processor parameters')
    rows = [r for r in slc.findall('swathParamsList/swathParams') if r.findtext('swath') == swath]
    if len(rows) != 1:
        raise ProcessingError('RADIOMETRY_AUX_SELECTION', 'AUX_PP1 swath selection must be unique')
    field = rows[0].find('gain')
    try:
        gains = [float(x) for x in _text(rows[0],'gain').split()]
    except ValueError as exc:
        raise ProcessingError('RADIOMETRY_AUX_GAIN', 'Invalid AUX_PP1 gain vector') from exc
    if field is None or field.attrib.get('count') != '4' or len(gains) != 4 or not np.all(np.isfinite(gains)) or min(gains) <= 0:
        raise ProcessingError('RADIOMETRY_AUX_GAIN', 'Expected four positive amplitude gains ordered HH HV VV VH')
    gain = gains[('HH','HV','VV','VH').index(polarization)]
    return gain, source_path, {'source_sha256':digest,'product_id':product_id,'swath':swath,
                              'polarization':polarization,'amplitude_gain':gain,
                              'gain_order':['HH','HV','VV','VH'],
                              'rrf_spectrum_annotation':_text(slc,'rrfSpectrum'),
                              'reference_filter': 'DAD_2.5_L1_inverse_amplitude_replica_unit_energy'}


_REFERENCE_IDENTITY_FIELDS = {'source', 'platform', 'swath', 'polarization', 'product_id',
    'valid_from', 'valid_to', 'reference_range_m', 'antenna_lut_sha256'}


def _reference_identity(data, config, antenna):
    from .attitude import _scalar
    expected = {'platform': antenna.pattern.platform, 'swath': antenna.pattern.swath,
                'polarization': antenna.pattern.polarization, 'product_id': config.product_id,
                'antenna_lut_sha256': antenna.pattern.metadata['lut_sha256']}
    for name, value in expected.items():
        if _scalar(data, name) != value:
            raise ProcessingError('RADIOMETRY_REFERENCE_IDENTITY', 'Reference '+name+' differs from this acquisition/operator')
    source = _scalar(data, 'source')
    if not isinstance(source, str) or not source.strip():
        raise ProcessingError('RADIOMETRY_REFERENCE_IDENTITY', 'Independent reference provenance is required')
    try:
        low, high, distance = (float(_scalar(data, name)) for name in ('valid_from', 'valid_to', 'reference_range_m'))
    except (TypeError, ValueError) as exc:
        raise ProcessingError('RADIOMETRY_REFERENCE_IDENTITY', 'Invalid reference applicability values') from exc
    if (not all(np.isfinite(v) for v in (low, high, distance)) or low >= high
            or antenna.pulse_times[0] < low or antenna.pulse_times[-1] > high
            or not np.isclose(distance, config.reference_range_m, rtol=0, atol=1e-6)):
        raise ProcessingError('RADIOMETRY_REFERENCE_IDENTITY', 'Reference validity/range does not cover the selected pulse series')
    return {'source': source.strip(), **expected, 'valid_from': low, 'valid_to': high,
            'reference_range_m': distance}


def _packed_vectors(data, samples, offsets):
    values = np.asarray(data[samples])
    index = np.asarray(data[offsets])
    if (values.ndim != 1 or not np.iscomplexobj(values) or not np.all(np.isfinite(values))
            or index.ndim != 1 or index.size < 2 or index.dtype.kind not in 'iu'
            or index[0] != 0 or index[-1] != len(values) or np.any(np.diff(index.astype(np.int64)) < 2)):
        raise ProcessingError('RADIOMETRY_REFERENCE_FILTER', 'Reference vectors need finite packed complex values and increasing offsets')
    return [values[int(a):int(b)] for a, b in zip(index[:-1], index[1:])]


def _load_reference_filters(path, config, antenna, metrics, spectrum, *, cancelled=None):
    """Use supplied actual reference filters; never invent ExtendedTapered."""
    from .attitude import _npz, _scalar
    data = _npz(path)
    fields = {'rrf_spectrum', 'filter_convention', 'replica_samples', 'replica_offsets',
              'reference_samples', 'reference_offsets', 'sample_rate_hz'}
    if set(data) != _REFERENCE_IDENTITY_FIELDS | fields:
        raise ProcessingError('RADIOMETRY_REFERENCE_FILTER', 'Reference-filter archive has missing or unsupported fields')
    metadata = _reference_identity(data, config, antenna)
    if (_scalar(data, 'rrf_spectrum') != spectrum
            or _scalar(data, 'filter_convention') != 'correlation_template_unit_energy'):
        raise ProcessingError('RADIOMETRY_REFERENCE_FILTER', 'Reference filter spectrum/convention differs from AUX_PP1')
    replicas = _packed_vectors(data, 'replica_samples', 'replica_offsets')
    templates = _packed_vectors(data, 'reference_samples', 'reference_offsets')
    rates = np.asarray(data['sample_rate_hz'], float)
    if len(replicas) != len(templates) or rates.shape != (len(replicas),):
        raise ProcessingError('RADIOMETRY_REFERENCE_FILTER', 'One reference template and sample rate is required per waveform')
    by_hash = {}
    for replica, template, rate in zip(replicas, templates, rates):
        check_cancelled(cancelled)
        metric = range_response_metrics(replica, rate, reference_template=template, cancelled=cancelled)
        if metric.replica_sha256 in by_hash:
            raise ProcessingError('RADIOMETRY_REFERENCE_FILTER', 'Duplicate reference waveform identity')
        by_hash[metric.replica_sha256] = metric
    result = []
    for metric in metrics:
        supplied = by_hash.get(metric.replica_sha256)
        if supplied is None or not np.isclose(supplied.sample_rate_hz, metric.sample_rate_hz, rtol=1e-12, atol=0):
            raise ProcessingError('RADIOMETRY_REFERENCE_FILTER', 'No matching original reference filter for an actual pulse replica')
        if not np.isclose(supplied.matched_area_m, metric.matched_area_m, rtol=1e-11, atol=0):
            raise ProcessingError('RADIOMETRY_REFERENCE_FILTER', 'Reference replica response differs from the focused operator')
        result.append(replace(metric, reference_area_m=supplied.reference_area_m,
                              reference_model=supplied.reference_model))
    metadata.update(file_sha256=sha256_file(path, cancelled=cancelled),
                    rrf_spectrum=spectrum, filter_convention='correlation_template_unit_energy',
                    waveform_count=len(by_hash), scientific_acceptance=False)
    return result, metadata


def _load_target_scale(path, config, antenna, metrics, *, cancelled=None):
    """Fit per-waveform gains from independently observed known-RCS targets.

    Reference peaks must be focused with a homogeneous waveform, with the
    same antenna/range and internal-calibration voltage convention. This is
    an alternative physical calibration input, not a user-supplied gain knob.
    """
    from .attitude import _npz, _scalar
    data = _npz(path)
    fields = {'normalization_convention', 'replica_sha256', 'measured_peak_power', 'known_rcs_m2',
              'noise_power', 'target_id', 'reference_product_sha256'}
    if set(data) not in (_REFERENCE_IDENTITY_FIELDS | fields, _REFERENCE_IDENTITY_FIELDS | fields | {'weights'}):
        raise ProcessingError('RADIOMETRY_REFERENCE_SCALE', 'Known-target archive has missing or unsupported fields')
    metadata = _reference_identity(data, config, antenna)
    convention = 'antenna_range_corrected_point_normalized_backprojection'
    if _scalar(data, 'normalization_convention') != convention:
        raise ProcessingError('RADIOMETRY_REFERENCE_SCALE', 'Independent target powers use a different focused-voltage convention')
    names = ('replica_sha256', 'measured_peak_power', 'known_rcs_m2', 'noise_power', 'target_id', 'reference_product_sha256')
    values = {k: np.asarray(data[k]) for k in names}
    n = values['measured_peak_power'].size
    if n < 1 or any(v.shape != (n,) for v in values.values()):
        raise ProcessingError('RADIOMETRY_REFERENCE_SCALE', 'Known-target measurements must be parallel nonempty vectors')
    for key in ('replica_sha256', 'reference_product_sha256'):
        if values[key].dtype.kind not in 'US' or any(len(str(s)) != 64 or any(c not in '0123456789abcdef' for c in str(s)) for s in values[key]):
            raise ProcessingError('RADIOMETRY_REFERENCE_SCALE', 'Target records require explicit SHA256 identities')
    if values['target_id'].dtype.kind not in 'US' or any(not str(s).strip() for s in values['target_id']):
        raise ProcessingError('RADIOMETRY_REFERENCE_SCALE', 'Each known target must have an identifier')
    weights = np.asarray(data.get('weights', np.ones(n)), float)
    if weights.shape != (n,):
        raise ProcessingError('RADIOMETRY_REFERENCE_SCALE', 'Target weights must match the observation vector')
    gains, fits = {}, []
    for digest in sorted({m.replica_sha256 for m in metrics}):
        check_cancelled(cancelled)
        chosen = values['replica_sha256'] == digest
        if not chosen.any():
            raise ProcessingError('RADIOMETRY_REFERENCE_SCALE', 'Independent known-target observations do not cover an actual pulse waveform')
        fit = calibration_from_reference_targets(values['measured_peak_power'][chosen], values['known_rcs_m2'][chosen],
            noise_power=values['noise_power'][chosen], source=metadata['source'], weights=weights[chosen])
        gains[digest] = fit['gain_dn2_per_m2']
        fits.append({**fit, 'replica_sha256': digest, 'target_ids': values['target_id'][chosen].tolist(),
                     'reference_product_sha256': values['reference_product_sha256'][chosen].tolist()})
    metadata.update(file_sha256=sha256_file(path, cancelled=cancelled), normalization_convention=convention,
                    waveform_fits=fits, scientific_acceptance=False,
                    instrument_convention='same antenna/range and internal-calibration voltage scale as the reference observations')
    return np.array([gains[m.replica_sha256] for m in metrics]), metadata


class AuxRadiometry:
    """AUX-derived local diffuse-backscatter normalization for calibrated BP.

    Required antenna response includes EAP/AAP and the point-target forward
    voltage (Rref/R)**2. Spatial-frequency bin widths come from the actual
    pulse positions. Pulse support must be intersected with this model's
    validity before the native numerator/denominator/area sums.

    This is a local tangent-plane continuous-aperture approximation. It uses
    independent scattering in beta-plane coordinates and cannot correct
    shadow/layover, unresolved grating lobes, local terrain area distortion,
    or an incorrect physical calibration file.
    """
    def __init__(self, config, antenna, range_metrics, positions, velocities, *,
                 carrier_frequency_hz, pulse_weights=None, cancelled=None):
        config.validate()
        if not isinstance(antenna,AntennaIllumination):
            raise ProcessingError('RADIOMETRY_ANTENNA', 'Explicit measured antenna illumination is required')
        if antenna.reference_range_m is None or not np.isclose(antenna.reference_range_m,config.reference_range_m,rtol=0,atol=1e-6):
            raise ProcessingError('RADIOMETRY_RANGE', 'Antenna must use the same explicit point-target reference range')
        if antenna.pattern.absolute_calibration_constant is None and config.absolute_scale_file is None:
            raise ProcessingError('RADIOMETRY_KABS', 'Actual AUX_CAL absoluteCalibrationConstant is required')
        self.config, self.antenna, self.cancelled = config, antenna, cancelled
        self.positions = np.array(positions,float,copy=True)
        self.velocities = np.array(velocities,float,copy=True)
        self.times = antenna.pulse_times
        n = len(self.times)
        if (n < config.minimum_pulses or self.positions.shape != (n,3) or self.velocities.shape != (n,3)
                or not np.all(np.isfinite(self.positions)) or not np.all(np.isfinite(self.velocities))
                or not np.array_equal(self.positions,antenna.positions)):
            raise ProcessingError('RADIOMETRY_PULSES', 'Radiometric pulse state vectors must match the antenna model')
        if not np.isfinite(carrier_frequency_hz) or carrier_frequency_hz <= 0:
            raise ProcessingError('RADIOMETRY_FREQUENCY', 'Carrier frequency must be positive Hz')
        self.wavelength = C/carrier_frequency_hz
        metrics = list(range_metrics)
        if len(metrics) != n or not all(isinstance(m,RangeResponseMetrics) for m in metrics):
            raise ProcessingError('RADIOMETRY_REPLICA', 'One RangeResponseMetrics record is required per pulse')
        try:
            self.pulse_weights = np.array(np.broadcast_to(1. if pulse_weights is None else pulse_weights,(n,)),float,copy=True)
        except ValueError as exc:
            raise ProcessingError('RADIOMETRY_WEIGHTS', 'Pulse weights must broadcast to the pulse count') from exc
        if np.any(self.pulse_weights < 0) or not np.all(np.isfinite(self.pulse_weights)):
            raise ProcessingError('RADIOMETRY_WEIGHTS', 'Pulse weights must be finite and nonnegative')
        self.processing_gain, pp1_path, pp1_metadata = _processing_gain(config.aux_pp1,config.product_id,
                    antenna.pattern.swath,antenna.pattern.polarization,cancelled=cancelled)
        spectrum = pp1_metadata['rrf_spectrum_annotation']
        if spectrum not in {'Unextended', 'ExtendedFlat', 'ExtendedTapered'}:
            raise ProcessingError('RADIOMETRY_REFERENCE_FILTER', 'Unknown AUX_PP1 reference-filter spectrum')
        reference_details = None
        target_gains = None
        if config.reference_filter_file is not None:
            metrics, reference_details = _load_reference_filters(config.reference_filter_file, config, antenna,
                                    metrics, spectrum, cancelled=cancelled)
            scale_status, absolute = 'absolute_reference_operator', True
            pp1_metadata['reference_filter'] = 'supplied_actual_unit_energy_correlation_templates'
        elif config.absolute_scale_file is not None:
            target_gains, reference_details = _load_target_scale(config.absolute_scale_file, config, antenna,
                                                               metrics, cancelled=cancelled)
            scale_status, absolute = 'absolute_known_targets', True
            pp1_metadata['used_for_absolute_scale'] = False
        else:
            absolute = (spectrum == 'Unextended' and all(m.reference_model ==
                         'DAD_2.5_L1_inverse_amplitude_replica_unit_energy' for m in metrics))
            scale_status = 'absolute_unextended_DAD_reference' if absolute else 'relative_model_estimate'
            if config.require_absolute_scale and not absolute:
                raise ProcessingError('RADIOMETRY_REFERENCE_REQUIRED',
                    'AUX_PP1 '+spectrum+' needs the actual reference-filter profile or independent known-RCS observations; '
                    'require_absolute_scale=False explicitly requests a nonabsolute model estimate')
        self.matched_area = np.asarray([m.matched_area_m for m in metrics], dtype=float)
        self.reference_area = np.asarray([m.reference_area_m for m in metrics], dtype=float)
        if (not np.all(np.isfinite(self.matched_area)) or np.any(self.matched_area <= 0)
                or (target_gains is None and (not np.all(np.isfinite(self.reference_area)) or np.any(self.reference_area <= 0)))):
            raise ProcessingError('RADIOMETRY_REPLICA', 'Required range-response areas must be positive and finite')
        intervals = np.diff(self.times)
        median = float(np.median(intervals))
        self.reference_prf_hz = 1/median
        self.reference_speed_mps = float(np.median(np.linalg.norm(self.velocities,axis=1)))
        if self.reference_speed_mps <= 0:
            raise ProcessingError('RADIOMETRY_ORBIT','Positive satellite speed is required for the Doppler normalization')
        u_limit = self.wavelength*self.reference_prf_hz/(4*self.reference_speed_mps)
        self.kabs = (None if antenna.pattern.absolute_calibration_constant is None
                     else float(antenna.pattern.absolute_calibration_constant))
        if target_gains is None:
            self.antenna_integral = azimuth_power_integral(antenna.pattern,direction_cosine_bounds=(-u_limit,u_limit))
            # The first waveform defines a bookkeeping reference only. Its
            # Jref cancels exactly against reference_area[0]/reference_area[j].
            self.rcs_gain = self.kabs/(self.processing_gain**2*self.reference_area[0]
                                      *config.reference_range_m*self.antenna_integral)
            self.reference_area_ratio = self.reference_area[0]/self.reference_area
            scale_source = 'AUX_CAL_Kabs_and_AUX_PP1_amplitude_gain_and_declared_reference_operator'
        else:
            self.antenna_integral = None  # Independent targets bypass the IPF reference operator.
            self.rcs_gain = float(target_gains[0])
            self.reference_area_ratio = target_gains/target_gains[0]
            scale_source = 'independent_known_RCS_target_observations'
        self.constant_point_gain = bool(np.allclose(self.reference_area_ratio,1.,rtol=1e-10,atol=0))
        self.pulse_timing_valid = np.ones(n,bool)
        gaps = intervals > median*config.maximum_pri_gap_factor
        self.pulse_timing_valid[:-1] &= ~gaps
        self.pulse_timing_valid[1:] &= ~gaps
        self.input_paths = list(dict.fromkeys([*antenna.input_paths,pp1_path,
            *([Path(config.reference_filter_file).resolve()] if config.reference_filter_file is not None else []),
            *([Path(config.absolute_scale_file).resolve()] if config.absolute_scale_file is not None else [])]))
        self.metadata = {
            'applied':True, 'model':('AUX_DAD_reference_local_beta_plane_Parseval' if target_gains is None
                                   else 'independent_target_local_beta_plane_Parseval'),
            'absolute_scale_source':scale_source if absolute else None,
            'normalization_scale_source':scale_source,'aux_absolute_constant_used':target_gains is None,
            'absolute_backscatter_units':absolute,'radiometric_status':scale_status,
            'unresolved_reference_spectrum':not absolute,
            'reference_details':reference_details,'require_absolute_scale':config.require_absolute_scale,
            'backscatter_units':'linear dimensionless power' if absolute else 'relative model-estimate scale',
            'rcs_units':'square metres per isolated target at its response peak' if absolute else 'relative model-estimate scale',
            'absolute_calibration_constant':self.kabs,'processing':pp1_metadata,
            'reference_range_m':config.reference_range_m,'azimuth_power_integral_du':self.antenna_integral,
            'reference_prf_hz':self.reference_prf_hz,'reference_speed_mps':self.reference_speed_mps,
            'reference_direction_cosine_bounds':[-u_limit,u_limit] if target_gains is None else None,
            'reference_rcs_gain_dn2_per_m2':self.rcs_gain,'constant_point_rcs_gain':self.constant_point_gain,
            'range_metrics_sha256':hashlib.sha256(repr([asdict(m) for m in metrics]).encode('utf-8')).hexdigest(),
            'waveform_count':len({m.replica_sha256 for m in metrics}),
            'reference_range_area_m':float(self.reference_area[0]) if target_gains is None else None,
            'minimum_range_area_m':float(self.matched_area.min()),'maximum_range_area_m':float(self.matched_area.max()),
            'approximation':'local tangent plane, separable range response and continuous aperture frequency bins',
            'area_convention':'calibration-weighted beta-plane point-spread area, m2',
            'incidence_convention':'ellipsoidal; sigma0=beta0*sin(theta), gamma0=beta0*tan(theta)',
            'terrain_flattened':False,'thermal_noise_removed':False,'ipf_equivalence':False,
            'scientific_acceptance':False,'maximum_pri_gap_factor':config.maximum_pri_gap_factor,
        }
        for a in (self.positions,self.velocities,self.matched_area,self.reference_area,self.reference_area_ratio,self.pulse_weights):
            a.setflags(write=False)

    def _axes(self, points):
        centre = len(self.times)//2
        line = points-self.positions[centre]
        distance = np.linalg.norm(line,axis=1)
        los = line/np.where(distance[:,None] > 0,distance[:,None],1.)
        normal = surface_normal(points)
        along = np.cross(normal,los)
        size = np.linalg.norm(along,axis=1)
        along /= np.where(size[:,None] > 0,size[:,None],1.)
        orient = np.where(np.sum(along*self.velocities[centre],axis=1) >= 0,1.,-1.)
        along *= orient[:,None]
        across = los-np.sum(los*normal,axis=1)[:,None]*normal
        sine = np.linalg.norm(across,axis=1)
        across /= np.where(sine[:,None] > 0,sine[:,None],1.)
        valid = np.all(np.isfinite(points),axis=1) & (distance > 0) & (size > 1e-8) & (sine > 1e-8)
        return along,across,sine,valid

    def evaluate(self, pulse_slice, points_xyz, *, antenna_sample=None):
        check_cancelled(self.cancelled)
        if not isinstance(pulse_slice,slice) or pulse_slice.step not in (None,1):
            raise ProcessingError('RADIOMETRY_PULSES','A contiguous pulse slice is required')
        start,stop,step = pulse_slice.indices(len(self.times))
        indices = np.arange(start,stop)
        points = np.asarray(points_xyz,float)
        if points.ndim != 2 or points.shape[1] != 3:
            raise ProcessingError('RADIOMETRY_GRID','ECEF point tile must have shape(points,3)')
        if len(indices)*len(points) > self.config.maximum_evaluations:
            raise ProcessingError('RADIOMETRY_RESOURCE_LIMIT','Reduce radiometry pulse/point tile')
        sample = self.antenna.evaluate(pulse_slice,points) if antenna_sample is None else antenna_sample
        if sample.response.shape != (len(indices),len(points)) or sample.valid.shape != sample.response.shape:
            raise ProcessingError('RADIOMETRY_ANTENNA','Antenna sample shape differs from the radiometry tile')
        along,across,sine,axis_valid = self._axes(points)
        before = np.maximum(indices-1,0)
        after = np.minimum(indices+1,len(self.times)-1)
        def directions(rows):
            vector = points[None,:,:]-self.positions[rows,None,:]
            distance = np.linalg.norm(vector,axis=-1)
            return vector/np.where(distance[...,None] > 0,distance[...,None],1.)
        prev,current,next_ = directions(before),directions(indices),directions(after)
        f0 = (2/self.wavelength)*np.einsum('pxi,xi->px',prev,along)
        f1 = (2/self.wavelength)*np.einsum('pxi,xi->px',current,along)
        f2 = (2/self.wavelength)*np.einsum('pxi,xi->px',next_,along)
        first,last = indices == 0, indices == len(self.times)-1
        left = np.where(first[:,None],f2-f1,f1-f0)
        right = np.where(last[:,None],f1-f0,f2-f1)
        width = (np.abs(left)+np.abs(right))/2
        projection = np.abs(np.einsum('pxi,xi->px',current,across))/np.where(sine > 0,sine,1.)
        valid = (sample.valid & axis_valid[None,:] & self.pulse_timing_valid[indices,None]
                 & np.isfinite(width) & (width > 1e-12) & (left*right > 0)
                 & np.isfinite(projection) & (projection > 1e-8))
        safe = np.where(valid,width*projection,1.)
        area = (np.abs(sample.response.astype(np.complex128))**2
                *self.matched_area[indices,None]*self.reference_area_ratio[indices,None]/safe)
        valid &= np.isfinite(area) & (area > 0)
        check_cancelled(self.cancelled)
        rcs_gain = np.broadcast_to(np.sqrt(self.reference_area_ratio[indices,None]),area.shape)
        return RadiometricSample(np.where(valid,area,0.),valid,np.where(valid,rcs_gain,0.))

    def calibrate(self, slc, valid, points, incidence, normalization, psf_area_numerator, *,
                  rcs_gain_numerator=None, thermal_noise_power=None):
        """Return calibrated powers in linear units and explicit masks.

        ``psf_area_numerator`` must come from the native accepted-observation
        sum w**2*abs(h)**2*evaluate(...).psf_area_weight. This is not the count
        of illuminated pulses. ``normalization`` is sum w*abs(h)**2 over the
        same observations. Optional thermal noise is in focused-SLC power
        units, with no clipping of negative unbiased estimates.
        """
        check_cancelled(self.cancelled)
        z = np.asarray(slc)
        try:
            mask = np.broadcast_to(np.asarray(valid,bool),z.shape).copy()
            angle = np.broadcast_to(np.asarray(incidence,float),z.shape)
            den = np.broadcast_to(np.asarray(normalization,float),z.shape)
            numerator = np.broadcast_to(np.asarray(psf_area_numerator,float),z.shape)
        except ValueError as exc:
            raise ProcessingError('RADIOMETRY_SHAPE','Radiometric inputs must share the focused grid') from exc
        if np.shape(points) != z.shape+(3,):
            raise ProcessingError('RADIOMETRY_GRID','Point coordinates must match focused-grid shape')
        mask &= (np.isfinite(z) & np.isfinite(den) & (den > 0) & np.isfinite(numerator)
                 & (numerator > 0) & np.isfinite(angle) & (angle > 0) & (angle < 90))
        area = np.full(z.shape,np.nan,float)
        np.divide(numerator,den*den,out=area,where=mask)
        power = np.abs(z.astype(np.complex128))**2
        if thermal_noise_power is not None:
            try: noise = np.broadcast_to(np.asarray(thermal_noise_power,float),z.shape)
            except ValueError as exc: raise ProcessingError('RADIOMETRY_NOISE','Noise raster shape differs') from exc
            mask &= np.isfinite(noise) & (noise >= 0)
            power = power-noise
        beta = np.full(z.shape,np.nan,float)
        np.divide(power,self.rcs_gain*area,out=beta,where=mask)
        radians = np.deg2rad(angle)
        sigma, gamma = beta*np.sin(radians),beta*np.tan(radians)
        if rcs_gain_numerator is not None:
            try: coherent = np.broadcast_to(np.asarray(rcs_gain_numerator,float),z.shape)
            except ValueError as exc: raise ProcessingError('RADIOMETRY_SHAPE','Coherent RCS gain shape differs') from exc
            rcs_valid = mask & np.isfinite(coherent) & (coherent > 0)
            factor = np.full(z.shape,np.nan,float)
            np.divide(coherent,den,out=factor,where=rcs_valid)
        else:
            rcs_valid = mask.copy() if self.constant_point_gain else np.zeros(z.shape,bool)
            factor = np.ones(z.shape,float)
        rcs = np.full(z.shape,np.nan,float)
        np.divide(power,self.rcs_gain*factor**2,out=rcs,where=rcs_valid)
        metadata = dict(self.metadata)
        metadata.update(thermal_noise_removed=thermal_noise_power is not None,
                        valid_pixels=int(mask.sum()),total_pixels=int(mask.size))
        check_cancelled(self.cancelled)
        return {'beta0':beta,'sigma0':sigma,'gamma0':gamma,'rcs':rcs,
                'valid':mask,'rcs_valid':rcs_valid,'effective_area_m2':area,'metadata':metadata}


def build_aux_radiometry(config, antenna, range_metrics, positions, velocities, *,
                         carrier_frequency_hz, pulse_weights=None, cancelled=None):
    if isinstance(config,dict):
        config = AuxRadiometricConfig(**config)
    if not isinstance(config,AuxRadiometricConfig):
        raise ProcessingError('RADIOMETRY_CONFIG','Expected AuxRadiometricConfig or its fields')
    return AuxRadiometry(config,antenna,range_metrics,positions,velocities,
                         carrier_frequency_hz=carrier_frequency_hz,
                         pulse_weights=pulse_weights,cancelled=cancelled)


def noise_normalized_backprojection(slc, normalization, raw_operator_noise_energy, *, valid=None):
    """Unit white-input-noise-energy diagnostic, explicitly not beta0.

    Exact raw matched-filter and fractional-sinc covariance must be included
    in q. This normalization alone cannot bridge EAP or diffuse-scene gain.
    """
    z,d,q = np.broadcast_arrays(np.asarray(slc),np.asarray(normalization,float),
                                np.asarray(raw_operator_noise_energy,float))
    mask = np.isfinite(z) & np.isfinite(d) & (d > 0) & np.isfinite(q) & (q > 0)
    if valid is not None:
        mask &= np.broadcast_to(np.asarray(valid,bool),mask.shape)
    answer = np.zeros(z.shape,np.complex128)
    np.divide(z*d,np.sqrt(np.where(mask,q,1.)),out=answer,where=mask)
    return np.where(mask,answer,np.nan+1j*np.nan),mask


def calibration_from_reference_targets(measured_peak_power, known_rcs_m2, *,
                                       noise_power, source, weights=None):
    """Estimate a point-response absolute gain from independent known targets.

    This complementary route is useful for instrument validation. Inputs must
    refer to isolated target peaks corrected to the same antenna/range and
    matched-filter convention. The fit is through the physical zero origin.
    """
    p,s,n = np.broadcast_arrays(np.asarray(measured_peak_power,float),np.asarray(known_rcs_m2,float),
                                np.asarray(noise_power,float))
    w = np.broadcast_to(np.asarray(1. if weights is None else weights,float),p.shape)
    if (p.size < 1 or not isinstance(source,str) or not source.strip()
            or not all(np.all(np.isfinite(x)) for x in (p,s,n,w))
            or np.any(s <= 0) or np.any(n < 0) or np.any(p <= n) or np.any(w <= 0)):
        raise ProcessingError('RADIOMETRY_REFERENCE','Positive independent target powers/RCS and provenance are required')
    corrected = p-n
    gain = float(np.sum(w*s*corrected)/np.sum(w*s*s))
    residual = corrected-gain*s
    return {'gain_dn2_per_m2':gain,'source':source.strip(),'target_count':int(p.size),
            'rms_power_residual':float(np.sqrt(np.sum(w*residual**2)/np.sum(w))),
            'scientific_acceptance':False}


def sampled_psf_area(response, cell_area_m2, *, normalization_at_target,
                     maximum_boundary_power_fraction, cancelled=None):
    """Integrate a supplied independently evaluated local point-spread response.

    This validates the Parseval approximation against an actual numerical PSF.
    It rejects unresolved boundary energy rather than assuming cropped tails
    are zero. The caller chooses the boundary tolerance for this integration;
    it is not a hardcoded scientific acceptance threshold.
    """
    h = np.asarray(response)
    if (h.ndim != 2 or min(h.shape) < 3 or not np.all(np.isfinite(h))
            or not np.isfinite(normalization_at_target) or abs(normalization_at_target) <= 0
            or not np.isfinite(maximum_boundary_power_fraction) or not 0 <= maximum_boundary_power_fraction < 1):
        raise ProcessingError('RADIOMETRY_PSF','A finite 2D response, on-target amplitude and boundary tolerance are required')
    try: area = np.broadcast_to(np.asarray(cell_area_m2,float),h.shape)
    except ValueError as exc: raise ProcessingError('RADIOMETRY_PSF','Cell area shape differs') from exc
    if not np.all(np.isfinite(area)) or np.any(area <= 0):
        raise ProcessingError('RADIOMETRY_PSF','Integration cell areas must be positive and finite')
    check_cancelled(cancelled)
    energy = np.abs(h/normalization_at_target)**2*area
    total = float(energy.sum())
    boundary = float(energy[0].sum()+energy[-1].sum()+energy[1:-1,0].sum()+energy[1:-1,-1].sum())
    if total <= 0 or boundary/total > maximum_boundary_power_fraction:
        raise ProcessingError('RADIOMETRY_PSF_TRUNCATED','PSF has unresolved energy at its integration boundary')
    return {'area_m2':total,'boundary_power_fraction':boundary/total,'shape':list(h.shape)}
