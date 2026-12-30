"""Offline microbenchmark on synthetic bytes and test-only SAFE fixtures.

Run from the repository with the project environment:
    python tests/benchmark_coreg_reuse.py
"""
import tempfile
import time
from pathlib import Path

import numpy as np
from isce2_s1 import coregistration as coreg, pipeline, runtime
from test_scene import multi_scenes


def elapsed(fn):
    start = time.perf_counter()
    fn()
    return time.perf_counter() - start


with tempfile.TemporaryDirectory(prefix='pcbench_') as tmp:
    root = Path(tmp)
    path = root / 'synthetic.bin'
    with path.open('wb') as stream:
        for _ in range(64):
            stream.write(bytes(1024**2))

    def old_hash():
        for _ in range(12):
            runtime.input_fingerprints([path])

    def new_hash():
        with runtime.source_digest_session():
            for _ in range(12):
                runtime.input_fingerprints([path], register_sources=True)

    print('64 MiB / 12 SHA checks, old/new seconds', round(elapsed(old_hash), 3), round(elapsed(new_hash), 3))
    safes, _, _ = multi_scenes(root, phases=(0., .4), bursts=2, swaths=('IW1',))
    swath = pipeline.prepare_swath(safes[1], None, pipeline.PairConfig(swath='IW1'))
    burst = swath.bursts[0]
    rows, cols = np.broadcast_arrays(np.arange(10., 26.)[:, None], np.arange(5., 110., 3.)[None, :])
    options = dict(backend='auto', resampling_kernel='lanczos')

    def old_samples():
        for _ in range(20):
            for offset in (-.002, 0., .002):
                coreg.sample_burst(swath, burst, rows+offset, cols, **options)

    def new_samples():
        for _ in range(20):
            coreg._sample_esd_offsets(swath, burst, rows, cols, .002, options)

    print('ESD synthetic 20 triples, old/new seconds', round(elapsed(old_samples), 3), round(elapsed(new_samples), 3))
