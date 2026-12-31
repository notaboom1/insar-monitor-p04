import json
from types import SimpleNamespace

import numpy as np
import pytest
from isce2_s1 import esd_auto_retry as retry
from scipy.ndimage import gaussian_filter, map_coordinates

from isce2_s1 import esd_auto_prior as auto
from isce2_s1.errors import ProcessingError
from isce2_s1.esd_prior import prior_for_pair
from isce2_s1.pipeline import PairConfig


def test_amplitude_patch_recovers_secondary_sampling_shift():
    rng = np.random.default_rng(187)
    py, px = auto.AZ_SEARCH + 2, auto.RANGE_SEARCH + 2
    h, w = auto.PATCH_ROWS, auto.PATCH_COLS
    texture = gaussian_filter(rng.normal(size=(h+2*py, w+2*px)), 0.8)
    secondary = np.exp(texture)
    yy, xx = np.broadcast_arrays(np.arange(h)[:, None]+py, np.arange(w)[None, :]+px)
    reference = map_coordinates(secondary, [yy+0.18, xx-0.12], order=3)
    result = auto._patch_shift(reference, secondary, np.ones_like(secondary, bool), min_samples=256)
    assert result is not None
    assert result['azimuth'] == pytest.approx(0.18, abs=0.07)
    assert result['range'] == pytest.approx(-0.12, abs=0.07)
    assert result['correlation'] > 0.95


def observations():
    return [dict(secondary_shift=0.12 + (i % 3 - 1)*0.001,
                 interpolation_error=0.001, reference_range_shift=(i % 3 - 1)*0.001,
                 range_interpolation_error=0.001) for i in range(12)]


def test_empirical_envelope_checks_holdout_range_and_budget():
    obs = observations()
    result = auto._envelope(obs, 0.5, 0.01)
    assert result['center_pixels'] == pytest.approx(0.12, abs=0.002)
    assert result['half_width_pixels'] > 0.01
    assert result['interpretation'] == 'empirical_screen_not_validated_coverage'
    for bad in ('holdout', 'range', 'budget', 'count'):
        changed = observations()
        limit = 0.5
        if bad == 'holdout': changed[1]['secondary_shift'] = 0.4
        if bad == 'range': changed[1]['reference_range_shift'] = 0.7
        if bad == 'budget': limit = 0.1
        if bad == 'count': changed = changed[:7]
        with pytest.raises(ProcessingError) as error:
            auto._envelope(changed, limit, 0.01)
        assert error.value.code == 'ESD_AUTO_PRIOR_UNRELIABLE'


def test_generated_evidence_is_bound_to_pair_and_detects_tampering(tmp_path, monkeypatch):
    monkeypatch.setattr(retry, 'verify_candidate', lambda *a, **kw: {'history': []})
    ref = SimpleNamespace(acquisition_id='20240101T010101')
    sec = SimpleNamespace(acquisition_id='20240201T010101')
    monkeypatch.setattr(auto, 'estimate_pair', lambda *a, **kw: dict(
        reference_acquisition_id=ref.acquisition_id, secondary_acquisition_id=sec.acquisition_id,
        center_pixels=0.12, half_width_pixels=0.03, patches=observations()))
    path = tmp_path / 'evidence.json'
    prior = auto.make_prior(ref, [('date', sec)], {'date': []}, None, PairConfig(), {}, path)
    entry = prior_for_pair(prior, ref.acquisition_id, sec.acquisition_id, 0.5)
    assert entry['center_pixels'] == 0.12
    assert json.loads(path.read_text(encoding='utf-8'))['scientific_acceptance'] is False
    path.write_text('{}', encoding='utf-8')
    with pytest.raises(ProcessingError) as error:
        prior_for_pair(prior, ref.acquisition_id, sec.acquisition_id, 0.5)
    assert error.value.code == 'ESD_PRIOR_EVIDENCE'


def test_default_explicit_contract_and_auto_config():
    assert PairConfig().esd_prior_mode == 'explicit'
    assert PairConfig(esd_prior_mode='auto').esd_prior_mode == 'auto'


def test_geographic_grid_uses_footprint_and_separates_patches(monkeypatch):
    from isce2_s1 import geometry

    burst = SimpleNamespace(index=1, lines=1000, samples=2000, sensing_start=0.,
        azimuth_interval=1., starting_range=0., range_pixel_spacing=1.,
        first_valid=np.zeros(1000, dtype=int), last_valid=np.full(1000, 1999))
    def radar_geometry(orbit, rows, cols, dem, **kwargs):
        return np.stack((cols, rows, np.zeros_like(rows)), axis=-1), np.ones(rows.shape, bool)
    monkeypatch.setattr(geometry, 'rdr2geo', radar_geometry)
    monkeypatch.setattr(geometry, 'ecef_to_llh', lambda xyz: (xyz[..., 1], xyz[..., 0], xyz[..., 2]))
    roi = {'space': 'wgs84', 'bbox': [700, 200, 1400, 800]}
    config = PairConfig()
    args = (SimpleNamespace(orbit=None), [(burst, burst)], None, {1: (0, 1000, 0, 2000)}, config, roi)
    first, second = (auto._geographic_patch_grid(*args, attempt) for attempt in (0, 1))
    assert len(first) == len(second) == auto.MAX_PATCHES
    assert [(y, x) for _, _, y, x in first] != [(y, x) for _, _, y, x in second]
    for grid in (first, second):
        for i, (_, _, y, x) in enumerate(grid):
            assert 200 <= y and y + auto.PATCH_ROWS <= 800
            assert 700 <= x and x + auto.PATCH_COLS <= 1400
            for _, _, yy, xx in grid[:i]:
                assert abs(y-yy) >= auto.PATCH_ROWS + 3*(auto.AZ_SEARCH+2) or \
                       abs(x-xx) >= auto.PATCH_COLS + 3*(auto.RANGE_SEARCH+2)


def test_pair_estimator_uses_bounded_roi_and_checks_real_amplitudes(monkeypatch):
    rng = np.random.default_rng(114)
    shape = (420, 550)
    image = np.exp(gaussian_filter(rng.normal(size=shape), 0.8))
    yy, xx = np.indices(shape, dtype=float)
    reference_image = map_coordinates(image, [yy + 0.02, xx], order=3)
    calls = []
    rb = SimpleNamespace(index=0, lines=shape[0], samples=shape[1])
    ref = SimpleNamespace(acquisition_id='20240101T010101')
    sec = SimpleNamespace(acquisition_id='20240201T010101')

    def mapping(reference, secondary, rb, sb, dem, rows, cols, **kw):
        calls.append((rows.min(), rows.max(), cols.min(), cols.max()))
        xyz = np.zeros(rows.shape + (3,))
        xyz[..., 0] = 6378137
        return SimpleNamespace(valid=np.ones(rows.shape, bool), xyz=xyz,
                               secondary_rows=rows.astype(float), secondary_columns=cols.astype(float))

    def sample(swath, burst, rows, cols, **kw):
        return image[rows.astype(int), cols.astype(int)], np.ones(rows.shape, bool)

    def read(burst, y0, y1, *, col_start, col_stop):
        patch = reference_image[y0:y1, col_start:col_stop]
        return patch, np.ones(patch.shape, bool)

    monkeypatch.setattr(auto, 'map_to_secondary', mapping)
    monkeypatch.setattr(auto, 'sample_burst', sample)
    monkeypatch.setattr(auto, 'read_burst', read)
    monkeypatch.setattr(auto, 'MAX_PATCHES', 8)
    result = auto.estimate_pair(ref, sec, [(rb, rb)], None, PairConfig(esd_maximum_shift=0.5),
                                windows={0: (20, 400, 30, 520)},
                                roi={'space': 'radar', 'window': [20, 400, 30, 520]})
    assert result['center_pixels'] == pytest.approx(0.02, abs=0.04)
    assert len(result['patches']) >= 8
    assert all(20 <= y0 <= y1 < 400 and 30 <= x0 <= x1 < 520 for y0, y1, x0, x1 in calls)


def test_stack_persists_generated_prior_before_coregistration(tmp_path, monkeypatch):
    monkeypatch.setattr(retry, 'verify_candidate', lambda *a, **kw: {'history': []})
    from isce2_s1 import stack
    from test_native_pipeline import _safe_input

    spec = _safe_input(tmp_path, epochs=2, bursts=2)
    def estimate(reference, secondary, *args, **kwargs):
        return dict(reference_acquisition_id=reference.acquisition_id,
                    secondary_acquisition_id=secondary.acquisition_id,
                    center_pixels=0.0, half_width_pixels=0.03, patches=observations())
    monkeypatch.setattr(auto, 'estimate_pair', estimate)
    class ReachedCoreg(Exception):
        pass
    def stop(*args, **kwargs):
        assert kwargs['config'].esd_prior['source']['kind'] == auto.KIND
        raise ReachedCoreg()
    monkeypatch.setattr(stack, 'process_pair', stop)
    root = tmp_path / 'result'
    with pytest.raises(ReachedCoreg):
        stack.process_stack(spec['acquisitions'], spec['dem'], root,
                          config=PairConfig(coregistration='esd', esd_prior_mode='auto', backend='python'),
                          ps_only=True)
    manifest = json.loads((root/'manifest.json').read_text(encoding='utf-8'))
    evidence = next(i for i in manifest['inputs'] if i['path'].endswith('esd-amplitude-evidence.json'))
    assert manifest['esd_prior_parent']['evidence']['bytes'] == evidence['size']
    assert manifest['config']['esd_prior']['source']['reference'] == 'sha256:' + evidence['sha256']
    assert manifest['scientific_acceptance'] is False


@pytest.mark.parametrize('code,expected', [('ESD_BOUND', 'ESD_PAIR_REJECTED'), ('CANCELLED', 'CANCELLED')])
def test_final_coreg_gate_identifies_only_rejectable_auto_pairs(tmp_path, monkeypatch, code, expected):
    from isce2_s1 import stack
    from test_native_pipeline import _safe_input

    spec = _safe_input(tmp_path, epochs=2, bursts=2)
    monkeypatch.setattr(retry, 'verify_candidate', lambda *a, **kw: {'history': []})
    def estimate(reference, secondary, *args, **kwargs):
        return dict(reference_acquisition_id=reference.acquisition_id,
                    secondary_acquisition_id=secondary.acquisition_id,
                    center_pixels=0.0, half_width_pixels=0.03, patches=observations())
    monkeypatch.setattr(auto, 'estimate_pair', estimate)
    def fail(*args, **kwargs):
        raise ProcessingError(code, 'gate failed')
    monkeypatch.setattr(stack, 'process_pair', fail)
    root = tmp_path / 'result'
    with pytest.raises(ProcessingError) as exc:
        stack.process_stack(spec['acquisitions'], spec['dem'], root,
            config=PairConfig(coregistration='esd', esd_prior_mode='auto', backend='python'), ps_only=True)
    assert exc.value.code == expected
    report = root / 'esd-coreg-rejection.json'
    if code == 'ESD_BOUND':
        assert json.loads(report.read_text(encoding='utf-8'))['code'] == code
    else:
        assert not report.exists()
