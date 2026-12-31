"""Synthetic regression cases for the SARVEX 67b20162 investigation."""
from types import SimpleNamespace

import numpy as np
import pytest

from isce2_s1 import esd_auto_prior as auto
from isce2_s1.errors import ProcessingError
from isce2_s1.esd import estimate_esd
from isce2_s1.pipeline import PairConfig


def test_final_refinement_rechecks_all_sample_resultant():
    phase = np.r_[np.linspace(-.39, .39, 67), np.full(33, 2.33)]
    k = np.repeat([52., 73.], [67, 33])
    with pytest.raises(ProcessingError) as error:
        estimate_esd(np.exp(1j * phase), np.ones(100, complex), k, max_abs_shift=.033)
    assert error.value.code == 'ESD_INCOHERENT'
    diagnostic = error.value.esd_diagnostics
    assert diagnostic['stage'] == 'after_final_refinement'
    assert diagnostic['initial_resultant'] >= .5
    assert diagnostic['resultant'] < .5


@pytest.mark.parametrize('attempt', [0, 1])
def test_patch_grid_uses_available_space_without_overlap(attempt):
    bursts = [SimpleNamespace(index=i, lines=223, samples=140,
        sensing_start=i * 175., azimuth_interval=1., starting_range=0.,
        range_pixel_spacing=1.) for i in range(3)]
    grid = auto._patch_grid([(b, b) for b in bursts], {}, PairConfig(), attempt)
    assert len(grid) == 9
    for burst in bursts:
        points = [(y, x) for rb, _, y, x in grid if rb.index == burst.index]
        assert len(points) == 3
        for y, x in points:
            assert 11 <= y <= 164 and 10 <= x <= 66
        assert all(abs(y-v) >= 63 or abs(x-u) >= 76
                   for i, (y, x) in enumerate(points) for v, u in points[i+1:])
    assert grid != auto._patch_grid([(b, b) for b in bursts], {}, PairConfig(), 1-attempt)


@pytest.mark.parametrize('shift', [0., .04, -.04])
def test_adaptive_amplitude_grid_recovers_known_shift(tmp_path, shift):
    from scipy.ndimage import gaussian_filter
    from fixtures import DEFAULT_TIME, make_safe, synthetic_orbit
    from test_end_to_end import scene_signal
    from isce2_s1.coregistration import match_bursts
    from isce2_s1.esd_auto_retry import verify_candidate
    from isce2_s1.geometry import RegularDEM
    from isce2_s1.pipeline import prepare_swath

    height, width, overlap = 223, 140, 48
    step = height - overlap
    field = np.exp(gaussian_filter(np.random.default_rng(537).normal(
        size=(3*step + overlap, width)), .8))
    amplitude = np.stack([field[i*step:i*step+height] for i in range(3)])
    iq = (amplitude * scene_signal(0., lines=height, samples=width, bursts=3, overlap=overlap)).astype('complex64')
    cfg = PairConfig(coregistration='esd', esd_prior_mode='auto', backend='python')
    swaths = []
    for i in range(2):
        time = DEFAULT_TIME + i * 12 * 86400
        safe = make_safe(tmp_path / str(i), iq, start_time=time + i * shift * .002,
                         orbit=synthetic_orbit(time), burst_overlap=overlap)
        swaths.append(prepare_swath(safe, None, cfg))
    axis = np.linspace(-10, 10, 80)
    dem = RegularDEM(axis, axis, np.zeros((80, 80)))
    matches = match_bursts(*swaths, dem)
    prior = auto.estimate_pair(*swaths, matches, dem, cfg)
    assert len(prior['patches']) == 9
    verified = verify_candidate(*swaths, matches, dem, cfg, prior)
    assert verified['accumulated_shift_pixels'] == pytest.approx(shift, abs=.001)


def test_geographic_ps_preflight_matches_explicit_window(tmp_path):
    from isce2_s1.crop import plan_window
    from isce2_s1.geometry import RegularDEM, ecef_to_llh, rdr2geo
    from isce2_s1.safe import read_safe
    from test_native_pipeline import _safe_input
    from insar_monitor.processing.native_pipeline import preflight_native_job

    spec = _safe_input(tmp_path, epochs=5, bursts=1, method='ps')
    settings = spec['bursts']['0']
    settings['parameters']['max_working_memory_mb'] = 2
    settings['points'] = dict(window=None, stride=[1, 1])
    master = read_safe(spec['acquisitions'][0]['safe'])
    burst = master.bursts[0]
    dem = RegularDEM.load(spec['dem'])
    xyz, valid = rdr2geo(master.orbit, burst.sensing_start + burst.azimuth_interval * 24,
                        burst.starting_range + burst.range_pixel_spacing * 30, dem)
    assert valid
    lat, lon, _ = map(float, ecef_to_llh(xyz))
    roi = dict(space='wgs84', bbox=[lon-.003, lat-.001, lon+.003, lat+.001])
    window = plan_window(master, burst, dem, roi, (1, 1), 16)['window']
    spec['pixel_roi'] = roi
    first = preflight_native_job(spec)
    settings['points']['window'] = window
    second = preflight_native_job(spec)
    assert first['ready'], first['blocking_issues']
    assert second['ready'], second['blocking_issues']
    a, b = (p['resource_estimate']['ps_candidate_windows']['0'] for p in (first, second))
    assert a['candidate_count'] == b['candidate_count'] == 483
    settings['parameters']['max_working_memory_mb'] = 1
    settings['points']['window'] = None
    spec.pop('pixel_roi')
    blocked = preflight_native_job(spec)
    assert not blocked['ready']
    assert 'PS_MEMORY_LIMIT' in {issue['code'] for issue in blocked['blocking_issues']}
