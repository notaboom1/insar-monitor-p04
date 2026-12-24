from insar_monitor.asf_storage import asf_download_present, job_output
from insar_monitor.desktop_jobs import LocalJobQueue, atomic_json, sha256_file
from insar_monitor.path_safety import windows_extended_path
from m02_helpers import PARENT


def test_safe_presence_and_project_job_receipt(tmp_path):
    project = tmp_path / 'project'
    project.mkdir()
    queue = LocalJobQueue(tmp_path / 'jobs')
    jid = 'a' * 32
    directory = queue.root / jid
    directory.mkdir(parents=True)
    record = {'id': jid, 'kind': 'asf_safe', 'state': 'COMPLETED',
              'created_utc': 'now', 'asf_project_directory': str(project)}
    output = windows_extended_path(job_output(directory, record))
    (output / 'safe-download').mkdir(parents=True)
    archive = output / 'safe-download' / (PARENT + '.zip')
    archive.write_bytes(b'abc')
    atomic_json(output / 'asf-safe-report.json', {'parent_slc_id': PARENT, 'bytes': 3})
    result = {'asf_safe_report': {'filename': 'asf-safe-report.json', 'parent_slc_id': PARENT}}
    atomic_json(output / 'job.json', result)
    atomic_json(directory / 'result.json', result)
    record['completion'] = {'result_sha256': sha256_file(directory / 'result.json'),
                            'pipeline_receipt_sha256': sha256_file(output / 'job.json')}
    atomic_json(directory / 'job.json', record)
    assert queue.get(jid)['download_present'] is True
    archive.write_bytes(b'a')
    assert queue.get(jid)['download_present'] is False
    archive.unlink()
    (output / 'job.json').unlink()
    assert queue.get(jid)['download_present'] is False


def test_burst_presence_requires_owned_safe_and_manifest(tmp_path):
    output = tmp_path / 'output'
    safe = output / 'burst-download' / 'scene.SAFE'
    safe.mkdir(parents=True)
    (safe / 'manifest.safe').write_text('test', encoding='utf-8')
    atomic_json(output / 'asf-burst-report.json', {'validation': {'safe_path': str(safe)}})
    result = {'asf_burst_report': {'filename': 'asf-burst-report.json'}}
    assert asf_download_present(output, 'asf_burst', result)
    outside = tmp_path / 'outside.SAFE'
    outside.mkdir()
    (outside / 'manifest.safe').write_text('test', encoding='utf-8')
    atomic_json(output / 'asf-burst-report.json', {'validation': {'safe_path': str(outside)}})
    assert not asf_download_present(output, 'asf_burst', result)
