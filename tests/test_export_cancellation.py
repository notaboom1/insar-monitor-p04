"""Late export cancellation must leave no published or locked partial bundle."""
from pathlib import Path

import h5py
import numpy as np
import pytest

import isce2_s1.export as export
from isce2_s1.errors import CancelledError, ProcessingError


@pytest.fixture
def exchange_inputs(tmp_path):
    shape = (700, 11)  # More than two streaming blocks.
    row, col = np.indices(shape)
    product = {}
    fields = {'unwrapped':(.01*row+.02*col).astype(np.float32),
              'coherence':np.full(shape,.9,np.float32),
              'connect_component':np.ones(shape,np.uint32),
              'bperp':np.full(shape,23.,np.float32)}
    for name, values in fields.items():
        path = tmp_path/(name+'.npy')
        np.save(path,values,allow_pickle=False)
        product[name] = path
    geometry = {'latitude':np.full(shape,45.),'longitude':np.full(shape,20.),
                'height':np.full(shape,150.),'incidenceAngle':np.full(shape,35.),
                'azimuthAngle':np.full(shape,-100.)}
    return (['20250101','20250113'],[('20250101','20250113')],[product],geometry,.0555)


def _track_handles(monkeypatch):
    mappings, files = [], []
    original_load, original_file = np.load, h5py.File
    def load(*args,**kwargs):
        result = original_load(*args,**kwargs)
        if isinstance(result,np.memmap):
            mappings.append(result._mmap)
        return result
    def file(*args,**kwargs):
        result = original_file(*args,**kwargs)
        files.append(result)
        return result
    monkeypatch.setattr(export.np,'load',load)
    monkeypatch.setattr(h5py,'File',file)
    return mappings,files


def test_cancellation_during_later_pair_block_removes_staging(exchange_inputs,tmp_path,monkeypatch):
    mappings,files = _track_handles(monkeypatch)
    state = {'blocks':0,'cancelled':False}
    original = export._observation_block
    def observation(*args,**kwargs):
        result = original(*args,**kwargs)
        state['blocks'] += 1
        if state['blocks'] == 2:
            state['cancelled'] = True
        return result
    monkeypatch.setattr(export,'_observation_block',observation)
    with pytest.raises(CancelledError):
        export.write_mintpy_inputs_streaming(tmp_path/'bundle',*exchange_inputs,
                                            cancelled=lambda:state['cancelled'])
    assert state['blocks'] == 2
    assert not (tmp_path/'bundle').exists()
    assert not list(tmp_path.glob('.bundle.partial-*'))
    assert mappings and all(mapping.closed for mapping in mappings)
    assert files and all(not file.id.valid for file in files)


def test_cancellation_during_geometry_write_cleans_all_files(exchange_inputs,tmp_path,monkeypatch):
    mappings,files = _track_handles(monkeypatch)
    state = {'writes':0,'cancelled':False}
    original = h5py.Dataset.__setitem__
    def write(dataset,key,value):
        result = original(dataset,key,value)
        if dataset.name == '/height':
            state['writes'] += 1
            if state['writes'] == 2:
                state['cancelled'] = True
        return result
    monkeypatch.setattr(h5py.Dataset,'__setitem__',write)
    with pytest.raises(CancelledError):
        export.write_mintpy_inputs_streaming(tmp_path/'bundle',*exchange_inputs,
                                            cancelled=lambda:state['cancelled'])
    assert state['writes'] == 2
    assert not (tmp_path/'bundle').exists()
    assert not list(tmp_path.glob('.bundle.partial-*'))
    assert mappings and all(mapping.closed for mapping in mappings)
    assert files and all(not file.id.valid for file in files)


def test_cancellation_at_hash_stage_never_publishes_bundle(exchange_inputs,tmp_path,monkeypatch):
    mappings,files = _track_handles(monkeypatch)
    state = {'hashing':False}
    original = export._sha256
    def digest(path,cancelled=None):
        state['hashing'] = True
        return original(path,cancelled=cancelled)
    monkeypatch.setattr(export,'_sha256',digest)
    with pytest.raises(CancelledError):
        export.write_mintpy_inputs_streaming(tmp_path/'bundle',*exchange_inputs,
                                            cancelled=lambda:state['hashing'])
    assert state['hashing']
    assert not (tmp_path/'bundle').exists()
    assert not list(tmp_path.glob('.bundle.partial-*'))
    assert all(mapping.closed for mapping in mappings)
    assert all(not file.id.valid for file in files)


def test_sha256_checks_cancellation_between_chunks(tmp_path):
    path = tmp_path/'large.bin'
    with path.open('wb') as stream:
        for _ in range(10):
            stream.write(b'x'*(1024*1024))
    calls = 0
    def cancelled():
        nonlocal calls
        calls += 1
        return calls >= 3
    with pytest.raises(CancelledError):
        export._sha256(path,cancelled=cancelled)
    assert calls == 3  # Entry, first block, then second block.
    path.rename(tmp_path/'renamed.bin')


def test_schema_scan_can_cancel_after_first_row_block_without_mutation(exchange_inputs,tmp_path,monkeypatch):
    paths = export.write_mintpy_inputs_streaming(tmp_path/'bundle',*exchange_inputs)
    before = {key:export._sha256(path) for key,path in paths.items()}
    mappings,files = _track_handles(monkeypatch)
    state = {'blocks':0,'cancelled':False}
    original = export._geometry
    def geometry(*args,**kwargs):
        result = original(*args,**kwargs)
        state['blocks'] += 1
        state['cancelled'] = True
        return result
    monkeypatch.setattr(export,'_geometry',geometry)
    with pytest.raises(CancelledError):
        export.inspect_mintpy_inputs(paths,cancelled=lambda:state['cancelled'])
    assert state['blocks'] == 1
    assert files and all(not file.id.valid for file in files)
    assert before == {key:export._sha256(path) for key,path in paths.items()}


def test_deadline_callback_error_is_preserved_and_cleans_staging(exchange_inputs,tmp_path,monkeypatch):
    state = {'ready':False}
    original = export._stream_pair
    def stream(*args,**kwargs):
        state['ready'] = True
        return original(*args,**kwargs)
    monkeypatch.setattr(export,'_stream_pair',stream)
    def deadline():
        if state['ready']:
            raise ProcessingError('DEADLINE_EXCEEDED','Injected host deadline')
        return False
    with pytest.raises(ProcessingError,match='DEADLINE_EXCEEDED'):
        export.write_mintpy_inputs_streaming(tmp_path/'bundle',*exchange_inputs,cancelled=deadline)
    assert not (tmp_path/'bundle').exists()
    assert not list(tmp_path.glob('.bundle.partial-*'))
