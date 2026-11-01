import json
import pytest

from insar_monitor.raster_diagnostics import verify_raster_report
from insar_monitor.transfer import IntegrityError, file_sha256


def report(tmp_path):
    source=tmp_path/'signal.img';source.write_bytes(b'original raster')
    path=tmp_path/'report.json'
    path.write_text(json.dumps(dict(status='RASTER_AOI_SIGNAL_SUPPORT_DIAGNOSED_NOT_INSAR_READY',
        scientific_validation='NOT_VALIDATED',evidence_sha256={str(source.resolve()):file_sha256(source)})))
    return path,source


def test_unchanged_inputs_verified_without_scientific_promotion(tmp_path):
    path,source=report(tmp_path)
    result=verify_raster_report(path,[tmp_path])
    assert result['failed_input_checks']==0
    assert result['scientific_validation']=='NOT_VALIDATED'
    assert result['report_sha256']==file_sha256(path)


@pytest.mark.parametrize('missing',[False,True])
def test_changed_and_missing_inputs_are_reported(tmp_path,missing):
    path,source=report(tmp_path)
    if missing:source.unlink()
    else:source.write_bytes(b'modified raster')
    result=verify_raster_report(path,[tmp_path])
    assert result['failed_input_checks']==1
    assert result['input_checks'][0]['result']==('MISSING' if missing else 'HASH_MISMATCH')


def test_paths_outside_explicit_root_rejected(tmp_path):
    path,_=report(tmp_path);root=tmp_path/'allowed';root.mkdir()
    with pytest.raises(IntegrityError,match='outside'):
        verify_raster_report(path,[root])


def test_unsupported_file_contract_rejected(tmp_path):
    path,_=report(tmp_path);document=json.loads(path.read_text())
    document['evidence_sha256']={str(tmp_path/'credentials.env'):'a'*64}
    path.write_text(json.dumps(document))
    with pytest.raises(IntegrityError,match='path'):
        verify_raster_report(path,[tmp_path])


def test_cli_returns_nonzero_and_preserves_changed_input_report(tmp_path,monkeypatch):
    from insar_monitor.cli import main
    path,source=report(tmp_path);source.write_bytes(b'changed')
    output=tmp_path/'verified.json'
    monkeypatch.setattr('sys.argv',['insar-monitor','verify-raster-report',str(path),
                       '--input-root',str(tmp_path),'--output',str(output)])
    with pytest.raises(SystemExit) as exc:main()
    assert exc.value.code==1
    assert json.loads(output.read_text())['failed_input_checks']==1
