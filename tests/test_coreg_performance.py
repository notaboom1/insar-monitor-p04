"""Offline checks for run-scoped reuse and ESD sampling equivalence."""

import numpy as np
import pytest

from isce2_s1 import acceptance, pipeline, runtime, scene, stack
from isce2_s1 import coregistration
from isce2_s1.coregistration import sample_burst
from isce2_s1.pipeline import PairConfig
from test_scene import multi_scenes


def test_registered_sources_are_hashed_once_and_checked_on_exit(tmp_path, monkeypatch):
    source = tmp_path / 'source.zip'
    source.write_bytes(b'original')
    calls = []
    digest = runtime.sha256_file

    def counted(path, **kwargs):
        calls.append(path)
        return digest(path, **kwargs)

    monkeypatch.setattr(runtime, 'sha256_file', counted)
    with pytest.raises(runtime.ProcessingError, match='INPUT_CHANGED'):
        with runtime.source_digest_session():
            first = runtime.input_fingerprints([source], register_sources=True)
            with runtime.source_digest_session():
                assert runtime.input_fingerprints([source], register_sources=True) == first
            assert len(calls) == 1
            source.write_bytes(b'changed content')
    assert runtime._SOURCE_VERIFY.get() is None
    assert runtime.input_fingerprints([source])[0]['sha256'] != first[0]['sha256']
    assert len(calls) == 2


def test_engine_identity_is_shared_and_rechecked(monkeypatch):
    calls = []

    def fingerprint():
        calls.append(1)
        return {'sha256': 'original' if len(calls) == 1 else 'changed'}

    monkeypatch.setattr(acceptance, 'engine_fingerprint', fingerprint)
    with pytest.raises(runtime.ProcessingError, match='ENGINE_CHANGED'):
        with acceptance.processing_engine_session():
            a = acceptance.processing_engine_fingerprint()
            with acceptance.processing_engine_session():
                assert acceptance.processing_engine_fingerprint() is a
            assert len(calls) == 1
    assert len(calls) == 2


@pytest.mark.parametrize('kernel', ['lanczos', 'isce2_table'])
def test_esd_batched_queries_equal_individual_samples(tmp_path, kernel):
    safes, _, _ = multi_scenes(tmp_path, phases=(0., .4), bursts=2, swaths=('IW1',))
    cfg = PairConfig(swath='IW1', backend='python')
    swath = pipeline.prepare_swath(safes[1], None, cfg)
    burst = swath.bursts[0]
    rows, cols = np.broadcast_arrays(np.arange(2., 18.)[:, None], np.arange(3., 110., 5.)[None, :])
    options = dict(backend='python', resampling_kernel=kernel)
    values, valid = coregistration._sample_esd_offsets(swath, burst, rows, cols, .002, options)
    for index, offset in enumerate((-.002, 0., .002)):
        expected, mask = sample_burst(swath, burst, rows+offset, cols, **options)
        np.testing.assert_array_equal(valid[index], mask)
        np.testing.assert_allclose(values[index], expected, rtol=1e-6, atol=1e-6)


def test_esd_batch_respects_per_query_resource_limit(monkeypatch):
    def sample(swath, burst, rows, columns, **options):
        if rows.ndim == 3:
            raise runtime.ProcessingError('SOURCE_TILE_RESOURCE_LIMIT', 'test limit')
        return rows.astype(complex), np.ones(rows.shape, bool)

    monkeypatch.setattr(coregistration, 'sample_burst', sample)
    rows = np.arange(12.).reshape(3, 4)
    values, valid = coregistration._sample_esd_offsets(None, None, rows, rows, .002, {})
    assert valid.all()
    for index, offset in enumerate((-.002, 0., .002)):
        np.testing.assert_array_equal(values[index], rows+offset)


def test_scene_stack_prepares_each_swath_only_once(tmp_path, monkeypatch):
    safes, dem, grid = multi_scenes(tmp_path, phases=(0., .4, .9), bursts=1, swaths=('IW1',))
    calls = []
    prepare = scene.prepare_swath

    def counted(*args):
        calls.append(args[0])
        return prepare(*args)

    def unexpected(*args):
        pytest.fail('A prepared acquisition was read again')

    monkeypatch.setattr(scene, 'prepare_swath', counted)
    monkeypatch.setattr(stack, 'prepare_swath', unexpected)
    monkeypatch.setattr(pipeline, 'prepare_swath', unexpected)
    result = scene.process_scene_stack([{'safe': p} for p in safes], dem, tmp_path / 'out',
        grid=grid, swaths=('IW1',), config=PairConfig(swath='IW1', coregistration='geometry',
        backend='python', unwrap=False, filter_alpha=None), connections=1)
    assert result['status'] == 'COMPLETED'
    assert len(calls) == len(safes)
