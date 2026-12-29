from copy import deepcopy
import hashlib
import json
from pathlib import Path
from threading import RLock
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from insar_monitor.desktop_esd_exclusions import exclusion_request, rejected_pairs


DATES = ['20240101', '20240113', '20240125', '20240206', '20240218']


def request():
    acquisitions = [dict(safe='safe-' + d) for d in DATES]
    return dict(area=dict(acquisitions=deepcopy(acquisitions)), plan_id='old',
        specification=dict(kind='safe_sbas', acquisitions=acquisitions, reference_date=DATES[0],
            pair_config=dict(coregistration='esd', esd_prior_mode='auto'), connections=2),
        settings={'IW1': {'bursts': {'0': {'parameters': {'reference_epoch': 3}}}}})


def report():
    return dict(schema_version='sarvex-esd-auto-retry/1', status='FAILED', pairs=[
        dict(reference_acquisition_id=DATES[0]+'T010101', secondary_acquisition_id=DATES[1]+'T010101',
             status='FAILED', error=dict(code='ESD_AUTO_RETRY_FAILED', message='ESD_BOUND')),
        dict(reference_acquisition_id=DATES[0]+'T010101', secondary_acquisition_id=DATES[2]+'T010101',
             status='ACCEPTED')])


def test_exclusion_preserves_reference_and_network():
    body = request()
    candidates = rejected_pairs(report(), DATES[0], DATES)
    revised = exclusion_request(body, DATES, [DATES[1]], candidates)
    assert len(body['area']['acquisitions']) == 5
    assert len(revised['area']['acquisitions']) == 4
    assert revised['area']['acquisitions'] == revised['specification']['acquisitions']
    assert revised['settings']['IW1']['bursts']['0']['parameters']['reference_epoch'] == 2
    with pytest.raises(ValueError, match='SELECTION'):
        exclusion_request(body, DATES, [DATES[0]], candidates)
    body['settings']['IW1']['bursts']['0']['parameters']['reference_epoch'] = 1
    with pytest.raises(ValueError, match='REFERENCE'):
        exclusion_request(body, DATES, [DATES[1]], candidates)


def test_rejects_external_controls_and_foreign_reports():
    body = request()
    body['joint'] = {'esd_control': {'source': 'external'}}
    with pytest.raises(ValueError, match='SCOPE'):
        exclusion_request(body, DATES, [DATES[1]], {DATES[1]: 'failed'})
    bad = report()
    bad['pairs'][0]['reference_acquisition_id'] = '20230101T010101'
    with pytest.raises(ValueError, match='SCOPE'):
        rejected_pairs(bad, DATES[0], DATES)


def test_ps_and_disconnected_network_are_blocked():
    body = request()
    body['specification']['kind'] = 'safe_ps'
    body['settings']['IW1']['bursts']['0']['parameters'] = {}
    with pytest.raises(ValueError, match='PS_TEMPORAL_SUPPORT'):
        exclusion_request(body, DATES, [DATES[1]], {DATES[1]: 'failed'})
    body = request()
    body['specification']['pairs'] = [[DATES[0], DATES[1]], [DATES[1], DATES[2]],
                                      [DATES[2], DATES[3]], [DATES[3], DATES[4]]]
    with pytest.raises(Exception, match='connected'):
        exclusion_request(body, DATES, [DATES[1]], {DATES[1]: 'failed'})


def test_retry_endpoint_retains_old_run_and_excludes_across_iws(tmp_path, monkeypatch):
    import insar_monitor.desktop_multi_iw as module
    from insar_monitor.processing import native_pipeline

    old = 'a'*32
    jid = 'b'*32
    root = tmp_path / jid / 'output' / 'safe_stack'
    root.mkdir(parents=True)
    (root/'esd-auto-retry.json').write_text(json.dumps(report()), encoding='utf-8')
    body = request()
    saved = tmp_path / ('iw-' + old + '.request')
    saved.write_text(json.dumps(body), encoding='utf-8')
    initial = dict(id=old, project_id=None, fingerprint=None, state='BLOCKED',
        request_sha256=hashlib.sha256(saved.read_bytes()).hexdigest(), jobs={'IW1': jid},
        planned={'IW1': [0]}, blocked={},
        children={'IW1': dict(state='FAILED', error={'code': 'ESD_AUTO_RETRY_FAILED'})})

    class Queue:
        root = tmp_path
        _mutex = RLock()
        def _directory(self, job): return tmp_path / job
        def request(self, job): return {'pair_config': {'selected_bursts': [0]}}
        def submit(self, child, **kwargs):
            assert len(child['acquisitions']) == 4
            return {'id': 'c'*32}

    queue = Queue()
    def status(q, batch):
        if batch == old: return initial
        return dict(module.read_json(module._journal(q, batch)), state='ACTIVE')
    monkeypatch.setattr(module, '_status', status)
    monkeypatch.setattr(native_pipeline, '_safe_epoch_date', lambda path: path.removeprefix('safe-'))
    monkeypatch.setattr(module, 'plan_area', lambda area, **kw: dict(id='new', iw={'IW1': dict(state='READY', bursts=[0])},
        overlap_km2=0, gap_km2=0, covered_km2=1, bbox=[0, 0, 1, 1]))
    monkeypatch.setattr(module, 'split_requests', lambda plan, area, spec, settings: {'IW1': spec})
    app = FastAPI()
    module.install_multi_iw(app, queue, lambda pid: None, lambda *args: None, lambda manifest: None)
    with TestClient(app) as client:
        preview = client.get(f'/api/processing/iw-runs/{old}/esd-exclusions')
        assert preview.status_code == 200, preview.text
        assert set(preview.json()['candidates']) == {DATES[1]}
        reply = client.post(f'/api/processing/iw-runs/{old}/retry-without-dates', json={'dates': [DATES[1]]})
        assert reply.status_code == 201, reply.text
        assert reply.json()['esd_exclusions']['previous_batch'] == old
    assert saved.exists() and (root/'esd-auto-retry.json').exists()


def test_real_worker_writes_rejected_pair_report(tmp_path, monkeypatch):
    from test_multi_iw import inputs
    from test_native_desktop import authenticate, client_for, finish, use_source_tree_for_worker

    use_source_tree_for_worker(monkeypatch)
    body = inputs(tmp_path, bursts=2, swaths=('IW1',))
    body['specification']['pair_config'].update(coregistration='esd', esd_prior_mode='auto')
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        reply = client.post('/api/processing/iw-runs', json=body, headers=headers)
        assert reply.status_code == 201, reply.text
        run = reply.json()
        job = finish(client.app.state.queue, run['jobs']['IW1'], 90)
        assert job['state'] == 'FAILED', job
        assert job['error']['code'] == 'ESD_AUTO_RETRY_FAILED', job['error']
        path = Path(job['output_directory']) / 'safe_stack' / 'esd-auto-retry.json'
        result = json.loads(path.read_text(encoding='utf-8'))
        assert result['status'] == 'FAILED'
        assert any(p['status'] == 'FAILED' for p in result['pairs'])
        preview = client.get('/api/processing/iw-runs/' + run['id'] + '/esd-exclusions', headers=headers)
        assert preview.status_code == 200, preview.text
        assert len(preview.json()['candidates']) == 2
        assert preview.json()['retry_warning']
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            final = client.get('/api/processing/iw-runs/' + run['id'], headers=headers).json()
            if final.get('auto_esd', {}).get('state') == 'STOPPED':
                break
            time.sleep(0.2)
        assert final['auto_esd']['state'] == 'STOPPED'
        assert len(final['auto_esd']['rejected']) == 2
