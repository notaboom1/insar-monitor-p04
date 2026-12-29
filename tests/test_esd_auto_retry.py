from types import SimpleNamespace
import json

import pytest

from isce2_s1 import esd_auto_retry as retry
from isce2_s1 import esd_auto_prior as auto
from isce2_s1.errors import ProcessingError
from isce2_s1.pipeline import PairConfig


REF = SimpleNamespace(acquisition_id='20240101T010101')
SEC = SimpleNamespace(acquisition_id='20240201T010101')
CANDIDATE = dict(center_pixels=.02, half_width_pixels=.04)


def test_retry_uses_new_sampling_and_unchanged_gates(monkeypatch):
    attempts, records = [], []
    def estimate(attempt):
        attempts.append(attempt)
        return {**CANDIDATE, 'attempt': attempt}
    def verify(*args, **kw):
        if args[5]['attempt'] == 0:
            raise ProcessingError('ESD_BOUND', 'boundary')
        return dict(history=[dict(residual_pixels=.001)])
    monkeypatch.setattr(retry, 'verify_candidate', verify)
    result = retry.resolve_pair(REF, SEC, [], None, PairConfig(), estimate, record_attempt=records.append)
    assert attempts == [0, 1]
    assert [r['status'] for r in records] == ['REJECTED', 'ACCEPTED']
    assert records[0]['code'] == 'ESD_BOUND' and records[1]['sampling'] == 'staggered'
    assert result['sampling_attempt'] == 2


def test_two_rejections_fail_without_third_attempt():
    attempts, records = [], []
    def estimate(attempt):
        attempts.append(attempt)
        raise ProcessingError('ESD_AUTO_PRIOR_UNRELIABLE', 'insufficient support')
    with pytest.raises(ProcessingError) as exc:
        retry.resolve_pair(REF, SEC, [], None, PairConfig(), estimate, record_attempt=records.append)
    assert exc.value.code == 'ESD_AUTO_RETRY_FAILED'
    assert attempts == [0, 1] and len(records) == 2


@pytest.mark.parametrize('code', ['CANCELLED', 'ESD_OVERLAP_REQUIRED', 'ESD_RESOURCE_LIMIT', 'ESD_INPUT'])
def test_structural_and_cancelled_errors_are_not_retried(code):
    attempts = []
    def estimate(attempt):
        attempts.append(attempt)
        raise ProcessingError(code, 'stop')
    with pytest.raises(ProcessingError) as exc:
        retry.resolve_pair(REF, SEC, [], None, PairConfig(), estimate)
    assert exc.value.code == code and attempts == [0]


def test_precheck_obeys_original_interval_and_residual(monkeypatch):
    offsets = iter([.01, .001])
    monkeypatch.setattr(retry, 'refine_esd', lambda *a, **kw: SimpleNamespace(offset_pixels=next(offsets)))
    result = retry.verify_candidate(REF, SEC, [], None, PairConfig(), CANDIDATE)
    assert result['accumulated_shift_pixels'] == pytest.approx(.03)
    monkeypatch.setattr(retry, 'refine_esd', lambda *a, **kw: SimpleNamespace(offset_pixels=.05))
    with pytest.raises(ProcessingError) as exc:
        retry.verify_candidate(REF, SEC, [], None, PairConfig(), CANDIDATE)
    assert exc.value.code == 'ESD_PRIOR_EXCEEDED'


def test_rejected_preflight_records_numerical_diagnostics(monkeypatch):
    records = []
    def refine(*args, progress, **kw):
        progress(dict(stage='esd_preflight', eligible_samples=2, prior_unambiguous=False))
        raise ProcessingError('ESD_SAMPLES', 'too few')
    monkeypatch.setattr(retry, 'refine_esd', refine)
    with pytest.raises(ProcessingError):
        retry.resolve_pair(REF, SEC, [], None, PairConfig(), lambda attempt: CANDIDATE,
                           record_attempt=records.append)
    assert len(records) == 2
    assert records[0]['diagnostics']['preflight']['eligible_samples'] == 2
    assert records[1]['diagnostics']['preflight']['prior_unambiguous'] is False


def test_failed_pair_diagnostics_do_not_hide_other_pair_checks(tmp_path, monkeypatch):
    good = SimpleNamespace(acquisition_id='20240301T010101')
    seen = []
    def estimate(reference, secondary, *args, sampling_attempt, **kw):
        seen.append((secondary.acquisition_id, sampling_attempt))
        if secondary is SEC:
            raise ProcessingError('ESD_AUTO_PRIOR_UNRELIABLE', 'no support')
        return {**CANDIDATE, 'reference_acquisition_id': REF.acquisition_id,
                'secondary_acquisition_id': secondary.acquisition_id}
    monkeypatch.setattr(auto, 'estimate_pair', estimate)
    monkeypatch.setattr(retry, 'verify_candidate', lambda *a, **kw: {'history': []})
    with pytest.raises(ProcessingError) as exc:
        auto.make_prior(REF, [('a', SEC), ('b', good)], {'a': [], 'b': []}, None,
                        PairConfig(), {}, tmp_path/'evidence.json')
    assert exc.value.code == 'ESD_AUTO_RETRY_FAILED'
    assert seen == [(SEC.acquisition_id, 0), (SEC.acquisition_id, 1), (good.acquisition_id, 0)]
    diag = json.loads((tmp_path/'esd-auto-retry.json').read_text(encoding='utf-8'))
    assert diag['status'] == 'FAILED'
    assert [p['status'] for p in diag['pairs']] == ['FAILED', 'ACCEPTED']
    assert not (tmp_path/'evidence.json').exists()
