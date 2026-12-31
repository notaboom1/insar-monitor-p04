from copy import deepcopy
import json
from threading import RLock
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient

from test_desktop_esd_exclusions import DATES, request


def test_retained_selection_keeps_original_bursts_when_coverage_expands(tmp_path):
    from test_multi_iw import inputs
    from insar_monitor.desktop_multi_iw import plan_area, _ready

    area = inputs(tmp_path, bursts=2)['area']
    original = plan_area(area)
    kept = {'IW1': _ready(original)['IW1'][:1]}
    restricted = plan_area(area, fixed_selection=kept)
    assert _ready(restricted) == kept
    assert restricted['id'] != original['id']


def test_rejected_dates_require_explicit_selection_and_stop_when_unsupported(tmp_path, monkeypatch):
    import insar_monitor.desktop_multi_iw as module
    from insar_monitor.processing import native_pipeline

    class Queue:
        root = tmp_path
        _mutex = RLock()
        jobs = {}
        def _directory(self, job): return tmp_path / job
        def submit(self, child, **kwargs):
            job = uuid.uuid4().hex
            self.jobs[job] = dict(state='RUNNING', id=job)
            return self.jobs[job]
        def request(self, job): return {'pair_config': {'selected_bursts': [0]}}

    queue = Queue()
    def status(q, batch):
        group = module.read_json(module._journal(q, batch))
        children = {iw: deepcopy(q.jobs[j]) for iw, j in group['jobs'].items()}
        state = ('ACTIVE' if any(j['state'] == 'RUNNING' for j in children.values()) else
                 'BLOCKED' if any(j['state'] == 'FAILED' for j in children.values()) else 'COMPLETED')
        return dict(group, children=children, state=state)
    monkeypatch.setattr(module, '_status', status)
    monkeypatch.setattr(native_pipeline, '_safe_epoch_date', lambda path: path.removeprefix('safe-'))
    monkeypatch.setattr(module, 'plan_area', lambda area, **kw: dict(id='old', iw={'IW1': dict(state='READY', bursts=[0])},
        overlap_km2=0, gap_km2=0, covered_km2=1, bbox=[0, 0, 1, 1]))
    monkeypatch.setattr(module, 'split_requests', lambda plan, area, spec, settings: {'IW1': spec})
    app = FastAPI()
    module.install_multi_iw(app, queue, lambda pid: None, lambda *args: None, lambda manifest: None)

    def reject(batch, day, final_gate=False):
        group = module.read_json(module._journal(queue, batch))
        job = group['jobs']['IW1']
        queue.jobs[job].update(state='FAILED', error={'code': 'ESD_PAIR_REJECTED' if final_gate else 'ESD_AUTO_RETRY_FAILED'})
        root = queue._directory(job) / 'output' / 'safe_stack'
        root.mkdir(parents=True)
        if final_gate:
            (root/'esd-coreg-rejection.json').write_text(json.dumps(dict(schema_version='sarvex-esd-coreg-rejection/1',
                status='REJECTED', reference_acquisition_id=DATES[0]+'T010101',
                secondary_acquisition_id=day+'T010101', code='ESD_BOUND', message='final gate')), encoding='utf-8')
            return
        (root/'esd-auto-retry.json').write_text(json.dumps(dict(schema_version='sarvex-esd-auto-retry/1',
            status='FAILED', pairs=[dict(reference_acquisition_id=DATES[0]+'T010101',
                secondary_acquisition_id=day+'T010101', status='FAILED',
                error={'code': 'ESD_AUTO_RETRY_FAILED'}, attempts=[{'code': 'ESD_BOUND'}])])), encoding='utf-8')

    with TestClient(app) as client:
        root = client.post('/api/processing/iw-runs', json=request()).json()['id']
        reject(root, DATES[1])
        app.state.iw_supervisor.tick()
        review = client.get('/api/processing/iw-runs/' + root).json()
        assert review['id'] == root and review['auto_esd']['state'] == 'REVIEW'
        assert len(queue.jobs) == 1
        second = client.post('/api/processing/iw-runs/' + root + '/retry-without-dates',
                             json={'dates': [DATES[1]]}).json()['id']
        assert second != root
        reject(second, DATES[2], final_gate=True)
        app.state.iw_supervisor.tick()
        assert client.get('/api/processing/iw-runs/' + second).json()['auto_esd']['state'] == 'REVIEW'
        assert len(queue.jobs) == 2
        third = client.post('/api/processing/iw-runs/' + second + '/retry-without-dates',
                            json={'dates': [DATES[2]]}).json()['id']
        assert third not in (root, second)
        group = module.read_json(module._journal(queue, third))
        queue.jobs[group['jobs']['IW1']]['state'] = 'COMPLETED'
        app.state.iw_supervisor.tick()
        final = client.get('/api/processing/iw-runs/' + third).json()
        assert final['state'] == 'COMPLETED' and final['auto_esd']['state'] == 'DONE'
        assert final['esd_exclusions']['dates'] == DATES[1:3]
        assert final['esd_exclusions']['reasons'][DATES[1]]['IW1'].startswith('ESD_BOUND')
        assert len(queue.jobs) == 3

        # Excluding every secondary would leave only the master. Stop and retain diagnostics.
        blocked = client.post('/api/processing/iw-runs', json=request()).json()['id']
        reject(blocked, DATES[1])
        group = module.read_json(module._journal(queue, blocked))
        path = queue._directory(group['jobs']['IW1']) / 'output' / 'safe_stack' / 'esd-auto-retry.json'
        data = json.loads(path.read_text(encoding='utf-8'))
        template = data['pairs'][0]
        data['pairs'] = [dict(template, secondary_acquisition_id=d+'T010101') for d in DATES[1:]]
        path.write_text(json.dumps(data), encoding='utf-8')
        app.state.iw_supervisor.tick()
        stopped = client.get('/api/processing/iw-runs/' + blocked).json()
        assert stopped['state'] == 'BLOCKED' and stopped['auto_esd']['state'] == 'STOPPED'
        assert len(stopped['auto_esd']['rejected']) == 4 and 'SUPPORT' in stopped['auto_esd']['reason']
        assert len(queue.jobs) == 4
