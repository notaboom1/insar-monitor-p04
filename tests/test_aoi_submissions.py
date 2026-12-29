import threading
import time

from insar_monitor.desktop_aoi_submissions import AoiSubmissions
from test_native_desktop import authenticate, client_for, use_source_tree_for_worker


def test_admission_returns_before_coverage_and_deduplicates(tmp_path, monkeypatch):
    import insar_monitor.desktop_multi_iw as multi

    entered, release = threading.Event(), threading.Event()

    def slow_plan(body):
        entered.set()
        release.wait(10)
        raise ValueError('TEST_COVERAGE_REJECTED')

    monkeypatch.setattr(multi, 'plan_area', slow_plan)
    key = 'a' * 32
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        url = '/api/processing/iw-submissions/' + key
        try:
            response = client.post(url, json={'area': {}}, headers=headers)
            assert response.status_code == 202
            assert entered.wait(5)
            assert client.get(url, headers=headers).json()['stage'] == 'coverage'
            assert client.post(url, json={'area': {}}, headers=headers).status_code == 202
        finally:
            release.set()
        for _ in range(100):
            state = client.get(url, headers=headers).json()
            if state['state'] == 'FAILED':
                break
            time.sleep(.02)
        assert state['state'] == 'FAILED' and 'TEST_COVERAGE_REJECTED' in state['error']


def test_interrupted_submission_recovers_completed_journal(tmp_path):
    from insar_monitor.desktop_jobs import atomic_json

    key = 'b' * 32
    service = AoiSubmissions(tmp_path, lambda candidate: candidate == key)
    try:
        service.root.mkdir(parents=True, exist_ok=True)
        atomic_json(service.path(key), dict(id=key, state='SUBMITTING', stage='preflight'))
        state = service.status(key)
        assert state['state'] == 'COMPLETED' and state['batch_id'] == key
    finally:
        service.close()


def test_submission_creates_real_aoi_run(tmp_path, monkeypatch):
    from test_multi_iw import inputs

    use_source_tree_for_worker(monkeypatch)
    body = inputs(tmp_path)
    key = 'c' * 32
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        url = '/api/processing/iw-submissions/' + key
        assert client.post(url, json=body, headers=headers).status_code == 202
        end = time.monotonic() + 120
        while time.monotonic() < end:
            state = client.get(url, headers=headers).json()
            if state['state'] in ('COMPLETED', 'FAILED', 'INTERRUPTED'):
                break
            time.sleep(.1)
        assert state['state'] == 'COMPLETED', state
        run = '/api/processing/iw-runs/' + state['batch_id']
        result = client.get(run, headers=headers).json()
        assert set(result['jobs']) == {'IW1', 'IW2'}
        if result['state'] == 'ACTIVE':
            assert client.post(run + '/cancel', json={}, headers=headers).status_code == 200
