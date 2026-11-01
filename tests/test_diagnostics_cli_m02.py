import json
import socket
from pathlib import Path
from types import SimpleNamespace
import pytest
from insar_monitor import cli,diagnostics
from insar_monitor.config import Settings
from insar_monitor.transfer import Credentials
from m02_helpers import plan,write_safe
from test_cli_m01 import invoke


def test_doctor_no_secrets_or_download(monkeypatch):
    monkeypatch.setattr(diagnostics.socket,'getaddrinfo',lambda *a,**kw:[('not-important',)])
    monkeypatch.setattr(Credentials,'from_environment',classmethod(lambda cls:cls(token='DO_NOT_REPORT_SECRET')))
    monkeypatch.setattr(diagnostics.shutil,'which',lambda name:'C:/sar-env/Scripts/burst2safe.exe')
    report=diagnostics.doctor()
    assert not report['download_performed'] and report['credential_mode']=='TOKEN'
    assert report['multi_burst_acquisition']['executable_status']=='FOUND'
    assert report['multi_burst_acquisition']['credential_status']=='TOKEN_CONFIGURED_NOT_VALIDATED'
    assert not report['multi_burst_acquisition']['download_performed']
    assert 'DO_NOT_REPORT_SECRET' not in json.dumps(report)


def test_doctor_detects_upstream_earthdata_environment_without_reporting_values(monkeypatch):
    monkeypatch.setattr(diagnostics.socket,'getaddrinfo',lambda *a,**kw:[('not-important',)])
    monkeypatch.setattr(Credentials,'from_environment',classmethod(lambda cls:cls()))
    monkeypatch.setattr(diagnostics.shutil,'which',lambda name:None)
    monkeypatch.setenv('EARTHDATA_USERNAME','private-user')
    monkeypatch.setenv('EARTHDATA_PASSWORD','private-password')
    report=diagnostics.doctor()
    encoded=json.dumps(report)
    assert report['multi_burst_acquisition']['credential_status']=='USERNAME_PASSWORD_CONFIGURED_NOT_VALIDATED'
    assert 'private-user' not in encoded and 'private-password' not in encoded


def test_doctor_dns_failure_is_visible(monkeypatch):
    def fail(*a,**kw):raise socket.gaierror(-3,'TEST DNS failure')
    monkeypatch.setattr(diagnostics.socket,'getaddrinfo',fail)
    monkeypatch.setattr(Credentials,'from_environment',classmethod(lambda cls:cls()))
    report=diagnostics.doctor()
    assert all(x['status']=='DNS_FAILED' for x in report['dns'].values())
    assert report['credential_mode']=='MISSING'
    assert report['multi_burst_acquisition']['executable_status']=='MISSING'
    assert report['multi_burst_acquisition']['credential_status']=='MISSING'


def test_live_check_records_stage_failure_no_fixtures(tmp_path,monkeypatch):
    monkeypatch.setattr(diagnostics,'doctor',lambda:{'kind':'TEST_ONLY'})
    def fail(q):raise RuntimeError('signed URL secret should not be persisted')
    monkeypatch.setattr(diagnostics,'AsfCatalogue',lambda **kw:SimpleNamespace(search=fail))
    result=diagnostics.live_check(Path('examples/fairbanks_request.json'),tmp_path/'run',Settings())
    assert result['status']=='FAILED' and result['active_stage']=='SLC_SEARCH'
    assert result['stages']==[] and not result['download_performed']
    assert not (tmp_path/'run/slc.json').exists()
    assert 'secret' not in (tmp_path/'run/validation.json').read_text()


def test_cli_preflight_is_explicit_and_offline(tmp_path,monkeypatch,capsys):
    p=tmp_path/'plan.json';p.write_text(json.dumps(plan()))
    invoke(monkeypatch,'preflight-burst',p,'--output',tmp_path/'out')
    output=json.loads(capsys.readouterr().out)
    assert output['scope']=='ONE_BURST_ONLY_NOT_COMPLETE_EPOCH_OR_STACK'
    assert not output['network_access_checked']


def test_cli_download_only_calls_single_burst(tmp_path,monkeypatch,capsys):
    p=tmp_path/'plan.json';p.write_text(json.dumps(plan()));calls=[]
    def do(*args):calls.append(args);return {'test_only':True}
    monkeypatch.setattr(cli,'download_burst',do)
    invoke(monkeypatch,'download-burst',p,'--stack','0','--epoch','0','--burst','0','--output',tmp_path/'out')
    assert calls[0][1:4]==(0,0,0)
    assert json.loads(capsys.readouterr().out)['test_only']


def test_cli_offline_safe_validation(tmp_path,monkeypatch):
    safe=write_safe(tmp_path);output=tmp_path/'validation.json'
    invoke(monkeypatch,'validate-safe',safe,'--output',output)
    result=json.loads(output.read_text())
    assert result['status']=='SINGLE_BURST_SAFE_STRUCTURALLY_VALIDATED' and not result['expected_identity_checked']


def test_cli_live_failure_is_nonzero(tmp_path,monkeypatch):
    monkeypatch.setattr(cli,'live_check',lambda *a,**kw:{'status':'FAILED'})
    with pytest.raises(SystemExit) as e:
        invoke(monkeypatch,'live-check','examples/fairbanks_request.json','--output',tmp_path/'run')
    assert e.value.code==1


def test_cli_live_download_is_opt_in(tmp_path,monkeypatch):
    calls=[]
    def check(*a,**kw):calls.append(kw);return {'status':'PASSED'}
    monkeypatch.setattr(cli,'live_check',check)
    invoke(monkeypatch,'live-check','examples/fairbanks_request.json','--output',tmp_path/'run')
    invoke(monkeypatch,'live-check','examples/fairbanks_request.json','--output',tmp_path/'run2','--download-one-burst')
    assert calls[0]['get_one_burst'] is False and calls[1]['get_one_burst'] is True
