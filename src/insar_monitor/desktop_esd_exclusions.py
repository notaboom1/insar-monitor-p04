"""Prepare an explicit, auditable retry after automatic ESD pair rejection."""
from copy import deepcopy
import logging
import threading


class AutoEsdSupervisor:
    """Advance persisted AOI runs while Desktop is open, even without a browser."""

    def __init__(self, tick, interval=3.0):
        self.tick = tick
        self.interval = interval
        self.lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name='sarvex-esd-supervisor', daemon=True)
        self._thread.start()

    def _run(self):
        while not self._stop.is_set():
            try:
                with self.lock:
                    self.tick()
            except Exception:
                logging.getLogger(__name__).exception('Automatic ESD supervision failed')
            self._stop.wait(self.interval)

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None


def rejected_pairs(report, reference_date, dates):
    """Accept only failed automatic ESD pairs belonging to this stack."""
    if report.get('schema_version') != 'sarvex-esd-auto-retry/1' or report.get('status') != 'FAILED':
        raise ValueError('ESD_EXCLUSION_REPORT: invalid automatic ESD report')
    result = {}
    for pair in report.get('pairs', []):
        if pair.get('status') != 'FAILED':
            continue
        ref = str(pair.get('reference_acquisition_id', ''))[:8]
        sec = str(pair.get('secondary_acquisition_id', ''))[:8]
        error = pair.get('error') or {}
        if (ref != reference_date or sec == reference_date or sec not in dates or sec in result
                or error.get('code') != 'ESD_AUTO_RETRY_FAILED'):
            raise ValueError('ESD_EXCLUSION_SCOPE: rejected pair does not match the requested stack')
        attempts = pair.get('attempts') or []
        last = attempts[-1] if attempts else {}
        result[sec] = (f"{last['code']} · {last.get('message', '')}" if last.get('code')
                       else error.get('message', 'ESD rejected both attempts'))
    if not result:
        raise ValueError('ESD_EXCLUSION_REPORT: no rejected pairs')
    return result


def rejected_coreg_pair(report, reference_date, dates):
    """Validate a final coregistration gate rejection before excluding its epoch."""
    from isce2_s1.esd_auto_retry import RETRYABLE
    ref = str(report.get('reference_acquisition_id', ''))[:8]
    sec = str(report.get('secondary_acquisition_id', ''))[:8]
    if (report.get('schema_version') != 'sarvex-esd-coreg-rejection/1' or report.get('status') != 'REJECTED'
            or ref != reference_date or sec == reference_date or sec not in dates or report.get('code') not in RETRYABLE):
        raise ValueError('ESD_EXCLUSION_REPORT: invalid coregistration rejection')
    return {sec: f"{report['code']} · {report.get('message', '')}"}


def exclusion_request(body, dates, excluded, candidates):
    """Return a new request, preserving the master, datum and network contracts."""
    from isce2_s1.stack import _network
    from .processing import native_pipeline as native

    spec = body['specification']
    pair = spec['pair_config']
    if (pair.get('coregistration') != 'esd' or pair.get('esd_prior_mode') != 'auto'
            or pair.get('esd_prior') or spec.get('qualification_policy') or spec.get('qualification_request')
            or spec.get('coreg_source') or (body.get('joint') or {}).get('esd_control')
            or any(v.get('esd_prior') for v in body.get('settings', {}).values())):
        raise ValueError('ESD_EXCLUSION_SCOPE: only automatic ESD without external controls can be retried')
    if (not isinstance(excluded, list) or not excluded or any(type(d) is not str for d in excluded)
            or len(set(excluded)) != len(excluded) or not set(excluded) <= set(candidates)):
        raise ValueError('ESD_EXCLUSION_SELECTION: select rejected dates only')
    master = spec['reference_date']
    if master in excluded or master not in dates or len(set(dates)) != len(dates):
        raise ValueError('ESD_EXCLUSION_REFERENCE: the reference cannot be excluded')
    remaining = sorted(set(dates) - set(excluded))
    if len(remaining) < 2:
        raise ValueError('ESD_EXCLUSION_SUPPORT: at least two dates must remain')
    result = deepcopy(body)
    target = result['specification']
    if body['area']['acquisitions'] != spec['acquisitions'] or len(dates) != len(spec['acquisitions']):
        raise ValueError('ESD_EXCLUSION_SCOPE: acquisition inventory changed')
    kept = [a for a, d in zip(spec['acquisitions'], dates) if d in remaining]
    target['acquisitions'] = kept
    result['area']['acquisitions'] = deepcopy(kept)
    if spec['kind'] == 'safe_ps':
        if 'joint' in result:
            native._ps_temporal_support(remaining, master, result['joint'].get('parameters', {}), source='Joint PS')
        else:
            for channel in result['settings'].values():
                for entry in channel['bursts'].values():
                    native._ps_temporal_support(remaining, master, entry.get('parameters', {}), source='PS')
    else:
        edges = target.get('pairs')
        if edges is not None:
            target['pairs'] = [edge for edge in edges if all(d in remaining for d in edge)]
        _network(remaining, target.get('pairs'), target.get('connections', 2))
        # Per-burst SBAS reference epochs are indices on the original sorted axis.
        if 'joint' not in result:
            original = sorted(dates)
            for channel in result['settings'].values():
                for entry in channel['bursts'].values():
                    params = entry.get('parameters', {})
                    index = params.get('reference_epoch')
                    if type(index) is int:
                        if not 0 <= index < len(original) or original[index] not in remaining:
                            raise ValueError('ESD_EXCLUSION_REFERENCE: the SBAS reference epoch was excluded')
                        params['reference_epoch'] = remaining.index(original[index])
                    if params.get('correction_files') or params.get('uncertainty_mode') == 'provided':
                        raise ValueError('ESD_EXCLUSION_SCOPE: external SBAS corrections require a new configuration')
    result.pop('project_revision', None)
    return result
