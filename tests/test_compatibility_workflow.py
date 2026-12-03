"""Selected compatibility algorithms exercised through the actual pipeline.

Every raster here is deliberately synthetic. Pristine upstream kernel tests
live in test_upstream_subset.py; these tests check the surrounding workflow,
phase conventions, resource controls and metadata rather than IPF equivalence.
"""
from dataclasses import replace

import numpy as np
import pytest

from fixtures import make_safe
from isce2_s1.coregistration import sample_burst
from isce2_s1.errors import CancelledError, ProcessingError
from isce2_s1.phase import carrier_phase, resample_tops
from isce2_s1.pipeline import GEOMETRY_KEYS, PairConfig, build_pair_products, process_pair
from isce2_s1.safe import read_safe
from test_end_to_end import esd_prior, scenes
from test_phase_filtering import burst


def profile(**kwargs):
    return PairConfig(resampling_kernel='isce2_table',
                      coherence_estimator='isce2_phase_only', **kwargs)


@pytest.mark.parametrize('change', [
    {'resampling_kernel':'unknown'}, {'half_width':3},
    {'coherence_estimator':'unknown'}, {'coherence_window':(3,5)},
    {'coherence_window':(129,129)},
])
def test_profile_rejects_incompatible_configuration_before_processing(change):
    with pytest.raises(ProcessingError, match='CONFIG_INVALID'):
        replace(profile(backend='python'), **change).validate()


def test_table_tops_keeps_high_doppler_and_absolute_tile_carrier():
    from isce2_s1.models import RangePolynomial
    b = burst(doppler=RangePolynomial(0., (210.,)))
    y, x = np.mgrid[:b.lines, :b.samples]
    # The test signal's linear phase is independent of the interpolation code.
    data = np.exp(1j*(carrier_phase(b,7500.,y,x)+2*np.pi*210*.002*y+.08*x)).astype(np.complex64)
    yy, xx = y[20:35,10:50]+.21, x[20:35,10:50]+.32
    full, fm = resample_tops(data,b,7500.,yy,xx,resampling_kernel='isce2_table')
    tile, tm = resample_tops(data[12:43],b,7500.,yy,xx,row_offset=12,
                            resampling_kernel='isce2_table')
    expected = np.exp(1j*(carrier_phase(b,7500.,yy,xx)+2*np.pi*210*.002*yy+.08*xx))
    assert fm.all() and np.array_equal(fm,tm)
    np.testing.assert_array_equal(full,tile)
    assert np.max(abs(np.angle(full*np.conj(expected)))) < .003


def test_profile_memory_and_cancellation_reach_the_sampler(tmp_path):
    b = burst()
    data = np.ones((b.lines,b.samples),np.complex64)
    with pytest.raises(ProcessingError,match='COMPAT_MEMORY'):
        resample_tops(data,b,7500.,np.full(200000,20.25),30.4,
                      resampling_kernel='isce2_table',memory_limit_mb=2)
    swath = read_safe(make_safe(tmp_path/'source'))
    calls = 0
    def cancelled():
        nonlocal calls
        calls += 1
        return calls >= 2
    with pytest.raises(CancelledError):
        sample_burst(swath,swath.bursts[0],20.25,30.4,
                     resampling_kernel='isce2_table',cancelled=cancelled)
    assert calls == 2


def test_products_use_flattened_phase_only_coherence_with_complete_halo(tmp_path):
    shape = (31,43)
    y,x = np.mgrid[:shape[0],:shape[1]]
    geometric = .9*x+.23*y
    residual = .7*np.sin(.9*x)+.4*np.cos(.8*y)
    reference = (np.exp(1.2*np.sin(.41*x+.33*y))*np.exp(1j*(.4*y+.3*x))).astype(np.complex64)
    secondary = (np.exp(1.7*np.cos(.32*x-.21*y))*np.exp(1j*(.4*y+.3*x-geometric-residual))).astype(np.complex64)
    ifg = (reference*np.conj(secondary)*np.exp(-1j*geometric)).astype(np.complex64)
    valid = np.ones(shape,bool); valid[11:13,19:21] = False
    full = tmp_path/'full'; full.mkdir()
    for name,values in {'reference':reference,'secondary':secondary,
                        'interferogram':ifg,'valid':valid,'geometric_phase':geometric,
                        **{key:np.ones(shape) for key in GEOMETRY_KEYS}}.items():
        np.save(full/(name+'.npy'),values,allow_pickle=False)
    # Direct independent phasor average over every complete 5x5 window.
    unit = ifg/np.abs(ifg)
    windows = np.lib.stride_tricks.sliding_window_view(unit,(5,5))
    support = np.lib.stride_tricks.sliding_window_view(valid,(5,5)).all(axis=(-2,-1))
    expected_valid = np.zeros(shape,bool); expected_valid[2:-2,2:-2] = support
    expected = np.full(shape,np.nan,np.float32)
    expected[2:-2,2:-2] = np.where(support,np.abs(windows.mean(axis=(-2,-1))),np.nan)
    previous = None
    for tile_rows in (3,11):
        result = build_pair_products(full,tmp_path/f'products_{tile_rows}',
            profile(coregistration='geometry',looks=(1,1),tile_rows=tile_rows,terrain_visibility=False))
        actual = np.load(result['paths']['coherence'])
        actual_valid = np.load(result['paths']['valid']).astype(bool)
        assert np.array_equal(actual_valid,expected_valid)
        np.testing.assert_allclose(actual,expected,atol=2e-7,rtol=0,equal_nan=True)
        if previous is not None:
            np.testing.assert_array_equal(actual,previous)
        previous = actual
        assert result['coherence_estimator'] == 'isce2_phase_only'
        assert result['resampling_kernel'] == 'isce2_table'
        assert result['coherence_window'] == [5,5]
    weighted = build_pair_products(full,tmp_path/'weighted',
        PairConfig(coregistration='geometry',looks=(1,1),terrain_visibility=False))
    values = np.load(weighted['paths']['coherence'])
    assert np.nanmean(np.abs(values[expected_valid]-expected[expected_valid])) > .05


def test_profile_pair_preserves_known_phase_and_tile_independence(tmp_path):
    products,dem = scenes(tmp_path,offsets=(0.,.4),bursts=1)
    outputs = []
    for tile_rows in (7,16):
        root = tmp_path/f'pair_{tile_rows}'
        result = process_pair(*products,dem,root,config=profile(
            coregistration='geometry',looks=(2,3),tile_rows=tile_rows))
        assert result['status']=='COMPLETED' and result['scientific_acceptance'] is False
        bundle = result['bursts'][0]['products']
        assert bundle['coherence_estimator']=='isce2_phase_only'
        assert result['config']['resampling_kernel']=='isce2_table'
        arrays = {key:np.load(root/bundle['paths'][key]) for key in ('wrapped','coherence','valid')}
        good = arrays['valid'].astype(bool)
        assert good.mean() > .65
        assert np.quantile(abs(np.angle(arrays['wrapped'][good])-.4),.95) < .004
        assert np.nanmin(arrays['coherence']) > .99
        outputs.append(arrays)
    for key in outputs[0]:
        np.testing.assert_allclose(outputs[0][key],outputs[1][key],atol=1e-7,rtol=0,equal_nan=True)


def test_profile_esd_estimates_and_rechecks_actual_fractional_sampling(tmp_path):
    products,dem = scenes(tmp_path,offsets=(0.,0.),metadata_shift=.04)
    config = profile(coregistration='esd',looks=(2,3),tile_rows=13,
        esd_range_step=2,esd_azimuth_step=1,esd_minimum_samples=32,
        esd_residual_tolerance_pixels=.003,esd_prior=esd_prior(products[0],products[1]))
    result = process_pair(*products,dem,tmp_path/'esd',config=config)
    assert result['status']=='COMPLETED' and result['scientific_acceptance'] is False
    assert abs(result['applied_secondary_azimuth_shift_pixels']-.04) < .005
    assert abs(result['esd']['residual_offset_pixels']) < .003
    assert result['esd']['coherence_estimator']=='amplitude_weighted_3x3'
    assert len(result['esd']['history']) >= 2
