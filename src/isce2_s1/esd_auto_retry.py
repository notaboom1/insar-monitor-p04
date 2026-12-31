"""One bounded retry of automatic ESD, with unchanged scientific gates.

The second pass samples a shifted amplitude grid. It is not independent
validation and cannot resolve a missing overlap or establish ground truth.
"""
from __future__ import annotations

from .coregistration import refine_esd
from .errors import ProcessingError


RETRYABLE = frozenset({
    'ESD_AUTO_PRIOR_UNRELIABLE', 'ESD_AMBIGUITY', 'ESD_SAMPLES',
    'ESD_INCOHERENT', 'ESD_SENSITIVITY', 'ESD_BOUND', 'ESD_UNCERTAIN',
    'ESD_RESIDUAL', 'ESD_PRIOR_EXCEEDED',
})


def verify_candidate(reference, secondary, matches, dem, config, candidate, *, cancelled=None, progress=None, roi=None):
    """Run the same overlap, interval and residual checks as pair processing."""
    center, width = candidate['center_pixels'], candidate['half_width_pixels']
    shift = center
    history = []
    def reject(code, message, preflight=None):
        error = ProcessingError(code, message)
        error.esd_diagnostics = dict(history=list(history), preflight=preflight)
        return error
    for iteration in range(config.esd_maximum_iterations + 1):
        preflight = None
        def overlap_progress(event):
            nonlocal preflight
            if event.get('stage') == 'esd_preflight':
                preflight = dict(event)
            if progress:
                progress({**event, 'stage': 'esd_auto_verify', 'iteration': iteration})
        if progress:
            progress(dict(stage='esd_auto_verify', iteration=iteration))
        try:
            estimate = refine_esd(reference, secondary, matches, dem,
                maximum_shift=width, minimum_coherence=config.esd_minimum_coherence,
                min_samples=config.esd_minimum_samples, half_width=config.half_width,
                backend=config.backend, resampling_kernel=config.resampling_kernel,
                memory_limit_mb=config.memory_limit_mb, range_step=config.esd_range_step,
                azimuth_step=config.esd_azimuth_step, max_samples=config.esd_maximum_samples,
                cancelled=cancelled, progress=overlap_progress, applied_shift=shift, pixel_roi=roi)
        except ProcessingError as exc:
            exc.esd_diagnostics = dict(history=list(history), preflight=preflight,
                                       estimate=getattr(exc, 'esd_diagnostics', None),
                                       iteration=iteration)
            raise
        history.append({'iteration': iteration, 'applied_shift_pixels': shift,
                        'residual_pixels': estimate.offset_pixels,
                        'resultant': getattr(estimate, 'resultant', None),
                        'retained_samples': getattr(estimate, 'samples', None),
                        'residual_rms_radians': getattr(estimate, 'residual_rms_radians', None),
                        'standard_error_pixels': getattr(estimate, 'standard_error_pixels', None),
                        'preflight': preflight})
        if iteration > 0 and abs(estimate.offset_pixels) <= config.esd_residual_tolerance_pixels:
            return {'history': history, 'accumulated_shift_pixels': shift}
        if iteration == config.esd_maximum_iterations:
            raise reject('ESD_RESIDUAL', 'Corrected overlap residual exceeds the configured pixel tolerance', preflight)
        shift += estimate.offset_pixels
        if not center - width <= shift <= center + width:
            raise reject('ESD_PRIOR_EXCEEDED', 'Accumulated correction exceeds the declared acquisition-bound prior interval', preflight)


def resolve_pair(reference, secondary, matches, dem, config, estimate, *, cancelled=None,
                 progress=None, record_attempt=None, roi=None):
    """Try the normal grid, then one staggered grid for recoverable failures only."""
    for attempt in range(2):
        if progress:
            progress(dict(stage='esd_auto_prior', attempt=attempt+1, completed_items=0, total_items=2))
        phase = 'amplitude'
        candidate = None
        try:
            candidate = estimate(attempt)
            phase = 'esd'
            if progress:
                progress(dict(stage='esd_auto_verify', attempt=attempt+1))
            def verify_progress(event):
                if progress:
                    progress({**event, 'attempt': attempt+1})
            verification = verify_candidate(reference, secondary, matches, dem, config, candidate,
                                            cancelled=cancelled, progress=verify_progress, roi=roi)
        except ProcessingError as exc:
            if exc.code not in RETRYABLE:
                raise
            if record_attempt:
                record_attempt(dict(attempt=attempt+1, sampling='regular' if not attempt else 'staggered',
                    phase=phase, status='REJECTED', code=exc.code, message=str(exc),
                    candidate=candidate, diagnostics=getattr(exc, 'esd_diagnostics', None)))
            if progress:
                progress(dict(stage='esd_auto_retry', attempt=attempt+1, code=exc.code))
            if attempt == 0:
                continue
            raise ProcessingError('ESD_AUTO_RETRY_FAILED',
                f'{reference.acquisition_id} → {secondary.acquisition_id}: both attempts rejected; '
                f'last reason {exc}. See esd-auto-retry.json') from exc
        if record_attempt:
            record_attempt(dict(attempt=attempt+1, sampling='regular' if not attempt else 'staggered',
                phase='esd', status='ACCEPTED', candidate=candidate, verification=verification))
        return {**candidate, 'sampling_attempt': attempt+1, 'esd_precheck': verification}
