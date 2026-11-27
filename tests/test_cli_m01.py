"""CLI wiring tests. Injected functions are test doubles, never live validation."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from insar_monitor import cli
from insar_monitor.aoi import parse_footprint
from insar_monitor.models import SearchRequest, DiscoveryResult
from conftest import AOI


def invoke(monkeypatch, *args):
    monkeypatch.setattr(sys, 'argv', ['insar-monitor', *map(str, args)])
    monkeypatch.setattr(cli, 'configure_logging', lambda level: None)
    cli.main()


def test_cli_search_writes_actual_adapter_result(tmp_path, monkeypatch, request_model, capsys):
    query_file = tmp_path / 'request.json'
    query_file.write_text(request_model.model_dump_json())
    output = tmp_path / 'nested/result.json'
    expected = DiscoveryResult(query=request_model, processing_aoi=AOI,
                               products=[], catalogue_complete=True)
    calls = []
    def search(query, *, bursts):
        calls.append((query, bursts))
        return expected
    monkeypatch.setattr(cli, 'AsfCatalogue', lambda **kw: SimpleNamespace(search=search))
    invoke(monkeypatch, 'search', query_file, '--output', output)
    assert json.loads(output.read_text()) == expected.model_dump(mode='json')
    assert calls[0][0] == request_model and calls[0][1] is False
    assert str(output) in capsys.readouterr().out


@pytest.mark.parametrize('command,target', [('plan','build_burst_plan'), ('prepare-subset','prepare_subset')])
def test_cli_plan_routes_only_requested_stage(tmp_path, monkeypatch, request_model, command, target):
    source = tmp_path / 'discovery.json'
    source.write_text(DiscoveryResult(query=request_model, processing_aoi=AOI,
                      products=[], catalogue_complete=True).model_dump_json())
    output = tmp_path / 'plan.json'
    calls = []
    def call(*args):
        calls.append(args)
        return {'test_only': True, 'stage': command}
    monkeypatch.setattr(cli, target, call)
    monkeypatch.setattr(cli, 'AsfCatalogue', lambda **kw: object())
    invoke(monkeypatch, command, source, '--output', output)
    assert len(calls) == 1 and isinstance(calls[0][0], DiscoveryResult)
    assert json.loads(output.read_text())['stage'] == command


def test_cli_replay_explicit_only(tmp_path, monkeypatch):
    calls = []
    def replay(path):
        calls.append(path)
        return {'provenance': {'mode': 'OFFLINE_REPLAY'}}
    monkeypatch.setattr(cli, 'replay_run', replay)
    output = tmp_path/'replay.json'
    retained = tmp_path/'retained-run'; retained.mkdir()
    invoke(monkeypatch, 'replay', retained, '--output', output)
    assert calls == [retained]
    assert json.loads(output.read_text())['provenance']['mode'] == 'OFFLINE_REPLAY'


def test_cli_verify_prints_result(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, 'verify_run', lambda path: {'status': 'COMPLETED'})
    invoke(monkeypatch, 'verify-run', tmp_path)
    assert json.loads(capsys.readouterr().out)['status'] == 'COMPLETED'


def test_cli_missing_file_is_error_not_empty_success(tmp_path, monkeypatch, capsys):
    output = tmp_path/'result.json'
    with pytest.raises(SystemExit) as exc:
        invoke(monkeypatch, 'search', tmp_path/'absent.json', '--output', output)
    assert exc.value.code == 1 and not output.exists()
    assert 'ERROR:' in capsys.readouterr().err


def test_scalar_ring_position_rejected_cleanly():
    geometry = {'type': 'Polygon', 'coordinates': [[10, [11,45], [11,46], 10]]}
    with pytest.raises(ValueError, match='2D'):
        parse_footprint(geometry)


def test_overflowing_date_rejected():
    with pytest.raises(ValueError, match='datetime range'):
        SearchRequest(aoi=AOI, start='2021-01-01', end='9999-12-31')
