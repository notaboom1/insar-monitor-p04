"""Bounded complex interferogram algebra diagnostics, not geometric validation."""
import numpy as np


def _circular_mean(values):
    resultant = np.mean(np.exp(1j * values))
    concentration = float(abs(resultant))
    # This is only a floating-point degeneracy guard, not a scientific acceptance threshold.
    defined = concentration > 16 * np.finfo(np.float64).eps
    return (float(np.angle(resultant)) if defined else None), concentration, defined


def paired_overlap_phase_diagnostics(first, second, support):
    """Measure signed wrapped phase(second)-phase(first) for supplied pairs."""
    a,b=[np.asarray(value,dtype=np.complex128) for value in (first,second)]
    mask=np.asarray(support)
    if (a.ndim!=2 or a.size==0 or a.size>1_000_000 or b.shape!=a.shape
            or mask.shape!=a.shape or mask.dtype.kind!='b'):
        raise ValueError('Expected bounded matching complex arrays and explicit boolean support')
    finite=np.isfinite(a)&np.isfinite(b)
    nonzero=(a!=0)&(b!=0)
    valid=mask&finite&nonzero
    if not valid.any():
        raise ValueError('No finite nonzero supported overlap pairs')
    delta=np.angle(np.exp(1j*(np.angle(b[valid])-np.angle(a[valid]))))
    mean_signed, concentration, mean_defined = _circular_mean(delta)
    return dict(status='PAIRED_OVERLAP_PHASE_DIAGNOSTIC_NOT_INSAR_READY',scientific_validation='NOT_VALIDATED',
        formula='wrapped phase(second) - phase(first)',total_pairs=int(a.size),
        compared_pairs=int(valid.sum()),excluded_by_support=int((~mask).sum()),
        excluded_supported_nonfinite=int((mask&~finite).sum()),
        excluded_supported_finite_zero=int((mask&finite&~nonzero).sum()),
        phase_difference_rad=dict(circular_mean_signed=mean_signed,
            circular_mean_signed_defined=mean_defined,
            wrapped_rms_about_zero=float(np.sqrt(np.mean(delta**2))),
            p99_absolute=float(np.quantile(np.abs(delta),.99)),max_absolute=float(np.max(np.abs(delta)))),
        unit_phasor_concentration=concentration,
        limitations=['Pair correspondence and support are supplied, not independently validated geometry.',
                     'Unit-phasor concentration is not SAR coherence; no acceptance threshold or physical displacement is inferred.'])


def interferogram_algebra_diagnostics(reference, secondary, observed, flat_earth_phase_rad):
    """Compare reference*conj(secondary)*exp(-i*flatEarth), preserving input signs."""
    r, s, z = [np.asarray(value, dtype=np.complex128) for value in (reference, secondary, observed)]
    f = np.asarray(flat_earth_phase_rad, dtype=np.float64)
    if (r.ndim != 2 or r.size == 0 or r.size > 1_000_000
            or any(value.shape != r.shape for value in (s,z,f))):
        raise ValueError('Expected matching nonempty 2D arrays, at most one million samples')
    finite = np.isfinite(r) & np.isfinite(s) & np.isfinite(z) & np.isfinite(f)
    nonzero = (r != 0) & (s != 0) & (z != 0)
    valid = finite & nonzero
    if not np.any(valid):
        raise ValueError('No finite nonzero complex support for phase comparison')
    with np.errstate(over='ignore', invalid='ignore'):
        expected = r[valid] * np.conj(s[valid]) * np.exp(-1j * f[valid])
    if not np.all(np.isfinite(expected)) or np.any(expected == 0):
        raise ValueError('Complex arithmetic overflow or underflow; diagnostic is undefined')
    actual = z[valid]
    error = np.angle(np.exp(1j * (np.angle(actual) - np.angle(expected))))
    mean_signed, concentration, mean_defined = _circular_mean(error)
    amplitude_error = np.abs(np.abs(actual) - np.abs(expected)) / np.abs(expected)
    if not np.all(np.isfinite(amplitude_error)):
        raise ValueError('Relative amplitude diagnostic overflow')
    return {
        'status': 'INTERFEROGRAM_ALGEBRA_DIAGNOSTIC_NOT_INSAR_READY',
        'scientific_validation': 'NOT_VALIDATED',
        'formula': 'reference * conjugate(secondary) * exp(-i * flat_earth_phase_rad)',
        'shape_lines_samples': list(r.shape), 'total_samples': int(r.size),
        'compared_finite_nonzero_samples': int(np.count_nonzero(valid)),
        'excluded_nonfinite_samples': int(np.count_nonzero(~finite)),
        'excluded_finite_zero_samples': int(np.count_nonzero(finite & ~nonzero)),
        'circular_phase_error_rad': {
            'mean_signed': mean_signed, 'mean_signed_defined': mean_defined,
            'rms': float(np.sqrt(np.mean(error**2))),
            'max_absolute': float(np.max(np.abs(error))),
            'p99_absolute': float(np.quantile(np.abs(error), .99)),
        },
        'relative_amplitude_error': {'max': float(np.max(amplitude_error)),
                                     'p99': float(np.quantile(amplitude_error,.99))},
        'phase_error_unit_phasor_concentration': concentration,
        'limitations': [
            'This checks algebra using supplied co-registered arrays and supplied phase correction.',
            'No independent co-registration, parent-SLC phase preservation or physical displacement is validated.',
            'Zero and nonfinite inputs are excluded and counted, not assigned phase zero.',
            'No acceptance tolerance is invented; exported phase rounding contributes to residual differences.',
        ],
    }
