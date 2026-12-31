from types import SimpleNamespace
import numpy as np
import pytest
from isce2_s1.coregistration import _esd_roi_mask


def test_radar_overlap_requires_both_bursts_inside():
    m = SimpleNamespace(rows=np.array([1, 2, 3, 4]), columns=np.array([1, 2, 3, 4]))
    mask = _esd_roi_mask({"space": "radar", "window": [1, 4, 1, 4]}, m,
                         np.array([1, 4, 3, 4]), np.array([1, 2, 3, 4]))
    np.testing.assert_array_equal(mask, [True, False, True, False])


@pytest.mark.parametrize('roi', [
    dict(space='radar', window=[0, 210, 32, 45]),
    dict(space='wgs84', bbox=[4.079, 0.56, 4.084, 0.62]),
])
@pytest.mark.parametrize('overlap,expected', [(140, 31), (144, 34), (148, 33), (152, 36)])
def test_esd_support_is_independent_of_block_boundaries(tmp_path, monkeypatch, roi, overlap, expected):
    from isce2_s1 import coregistration
    from fixtures import DEFAULT_TIME, make_safe, synthetic_orbit
    from test_end_to_end import scene_signal
    from isce2_s1.pipeline import PairConfig, prepare_swath
    from isce2_s1.geometry import RegularDEM
    from isce2_s1.errors import ProcessingError
    from scipy.ndimage import gaussian_filter

    height, width = 210, 100
    field = np.exp(gaussian_filter(np.random.default_rng(537).normal(
        size=(2 * (height-overlap) + overlap, width)), 0.8))
    iq = (np.stack([field[i*(height-overlap):i*(height-overlap)+height] for i in range(2)]) *
          scene_signal(0., lines=height, samples=width, bursts=2, overlap=overlap)).astype('complex64')
    cfg = PairConfig(coregistration='esd', esd_prior_mode='auto', backend='python')
    swaths = []
    for i in range(2):
        time = DEFAULT_TIME + i * 12 * 86400
        safe = make_safe(tmp_path / str(i), iq, start_time=time,
                         orbit=synthetic_orbit(time), burst_overlap=overlap)
        swaths.append(prepare_swath(safe, None, cfg))
    axis = np.linspace(-10, 10, 80)
    dem = RegularDEM(axis, axis, np.zeros((80, 80)))
    matches = coregistration.match_bursts(*swaths, dem)
    results = []
    for size in (5, 8, 16, 32, 256):
        monkeypatch.setattr(coregistration, '_ESD_BLOCK_ROWS', size)
        events = []
        try:
            estimate = coregistration.refine_esd(*swaths, matches, dem, maximum_shift=.06,
                backend='python', pixel_roi=roi, progress=events.append)
            result = estimate.offset_pixels
        except ProcessingError as exc:
            result = exc.code
        results.append((events[-1]['eligible_samples'], result))
    assert [n for n, _ in results] == [expected] * 5
    if expected < 32:
        assert all(code == 'ESD_SAMPLES' for _, code in results)
    else:
        assert all(abs(value - results[0][1]) <= 1e-6 for _, value in results)
