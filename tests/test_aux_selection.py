"""Versioned AUX selection and integrity regression, all entries synthetic."""
from dataclasses import replace
import hashlib
import json
import pytest
from isce2_s1.aux_selection import AuxCandidate, select_latest_valid, select_processor_aux, load_aux_manifest
from isce2_s1.errors import ProcessingError


def _make(tmp_path, *, platform='S1C', icid=5, product_type='AUX_CAL', valid='2026-01-01T00:00:00Z',
          generated='2026-01-05T00:00:00Z', content=b'synthetic', basename='a.xml'):
    path = tmp_path / basename
    path.write_bytes(content)
    return AuxCandidate(product_type,platform,icid,valid,generated,str(path),hashlib.sha256(content).hexdigest(),'SYNTHETIC catalog fixture')


def test_latest_valid_rejects_wrong_mission_icid_future_and_missing(tmp_path):
    older = _make(tmp_path, basename='old.xml', generated='2026-01-03T00:00:00Z')
    newer = _make(tmp_path, basename='new.xml', generated='2026-02-03T00:00:00Z')
    wrong = replace(newer, platform='S1A')
    future = _make(tmp_path,basename='future.xml',valid='2027-01-01T00:00:00Z',generated='2027-01-02T00:00:00Z')
    match = select_latest_valid([older,newer,wrong,future], product_type='AUX_CAL',
        platform='S1C',icid=5,sensing_start_utc='2026-04-01T15:14:00+00:00')
    assert match == newer
    with pytest.raises(ProcessingError,match='AUX_SELECTION_NO_MATCH'):
        select_latest_valid([older,wrong],product_type='AUX_CAL',platform='S1D',icid=5,
            sensing_start_utc='2026-04-01T00:00:00Z')
    with pytest.raises(ProcessingError,match='AUX_SELECTION_NO_MATCH'):
        select_latest_valid([older,wrong],product_type='AUX_CAL',platform='S1C',icid=7,
            sensing_start_utc='2026-04-01T00:00:00Z')
    with pytest.raises(ProcessingError,match='AUX_SELECTION_NO_MATCH'):
        select_latest_valid([future],product_type='AUX_CAL',platform='S1C',icid=5,
            sensing_start_utc='2026-04-01T00:00:00Z')


def test_integrity_fails_and_same_priority_different_bytes_is_ambiguous(tmp_path):
    first = _make(tmp_path, basename='a.xml')
    second = _make(tmp_path, basename='b.xml',content=b'different')
    with pytest.raises(ProcessingError,match='AUX_SELECTION_AMBIGUOUS'):
        select_latest_valid([first,second],product_type='AUX_CAL',platform='S1C',icid=5,
            sensing_start_utc='2026-04-01T00:00:00Z')
    (tmp_path/'a.xml').write_bytes(b'tampered')
    with pytest.raises(ProcessingError,match='AUX_SELECTION_CHANGED'):
        select_latest_valid([first],product_type='AUX_CAL',platform='S1C',icid=5,
            sensing_start_utc='2026-04-01T00:00:00Z')


def test_manifest_roundtrip_requires_valid_signature_and_explicit_time(tmp_path):
    a = _make(tmp_path, basename='p.xml',product_type='AUX_PP1')
    b = _make(tmp_path,basename='i.xml',product_type='AUX_INS')
    c = _make(tmp_path,basename='c.xml',product_type='AUX_CAL')
    for row in (a,b,c):
        assert row.sha256 == hashlib.sha256((tmp_path/str(row.path).split('/')[-1]).read_bytes()).hexdigest()
    manifest=tmp_path/'sources.json'
    from dataclasses import asdict
    manifest.write_text(json.dumps({'schema_version':'1.0', 'candidates':[asdict(v) for v in (a,b,c)]}))
    selected=select_processor_aux(load_aux_manifest(manifest),platform='S1C',icid=5,
        sensing_start_utc='2026-04-01T00:00:00Z')
    assert set(selected)=={'AUX_PP1','AUX_CAL','AUX_INS'}
    with pytest.raises(ProcessingError,match='AUX_SELECTION_TIME'):
        select_latest_valid([a],product_type='AUX_PP1',platform='S1C',icid=5,
            sensing_start_utc='2026-04-01T00:00:00')
    manifest.write_text('{"schema_version":"1.0","schema_version":"1.0","candidates":[]}')
    with pytest.raises(ProcessingError,match='AUX_SELECTION_SCHEMA'):
        load_aux_manifest(manifest)


def test_public_host_manifest_resolution_preserves_provenance(tmp_path):
    from isce2_s1 import resolve_processor_aux_manifest
    from dataclasses import asdict
    rows = [_make(tmp_path, basename=name+'.xml', product_type=name)
            for name in ('AUX_INS','AUX_PP1','AUX_CAL')]
    manifest = tmp_path/'inputs.json'
    manifest.write_text(json.dumps({'schema_version':'1.0','candidates':[asdict(x) for x in rows]}))
    selected = resolve_processor_aux_manifest(manifest,platform='S1C',icid=5,
        sensing_start_utc='2026-04-01T00:00:00Z')
    assert set(selected)=={'AUX_INS','AUX_PP1','AUX_CAL'}
    for entry in selected.values():
        assert entry['provenance']=='SYNTHETIC catalog fixture'
        assert entry['platform']=='S1C'
        assert entry['icid']==5
