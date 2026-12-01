import dataclasses
from pathlib import Path

import numpy as np
import pytest

from isce2_s1.errors import ProcessingError
from isce2_s1.filtering import coherence, goldstein_filter, multilook
from isce2_s1.models import Burst, RangePolynomial
from isce2_s1.phase import carrier_phase, deramp, geometric_phase, interferogram, phase_to_los, resample_tops, wrap_phase
from isce2_s1.unwrap import phase_residues, quality_guided_unwrap


def burst(shape=(64, 80), **kwargs):
    n, m = shape
    b = Burst(0, Path('test-only.tiff'), 0, n, m, 0., .002, 850000., 2.3,
              .05546576, .017, RangePolynomial(0., (-2300.,)),
              RangePolynomial(0., (0.,)), np.zeros(n, int), np.full(n, m-1))
    return dataclasses.replace(b, **kwargs)


def test_carrier_matches_upstream_closed_form_odd_and_even():
    for n in (63, 64):
        b = burst((n, 80))
        y, x = np.meshgrid(np.arange(n), np.arange(80), indexing='ij')
        ks = 2 * 7500 * b.steering_rate / b.wavelength
        expected = np.pi * (ks / (1-ks/(-2300.))) * ((y-n//2)*.002)**2
        np.testing.assert_allclose(carrier_phase(b, 7500, y, x), expected, rtol=2e-15)


def test_tops_resampling_carrier_and_high_doppler():
    b = burst(doppler=RangePolynomial(0., (210.,)))
    y, x = np.mgrid[:b.lines, :b.samples]
    phase = carrier_phase(b, 7500, y, x) + 2*np.pi*210*.002*y + .08*x
    data = np.exp(1j*phase).astype('complex64')
    yy, xx = y[8:-8, 8:-8]+.21, x[8:-8, 8:-8]+.32
    out, mask = resample_tops(data, b, 7500., yy, xx, backend='python')
    expected = np.exp(1j*(carrier_phase(b, 7500, yy, xx) + 2*np.pi*210*.002*yy + .08*xx))
    assert mask.all()
    assert np.max(np.abs(np.angle(out*np.conj(expected)))) < .003


def test_tops_source_window_is_identical():
    b = burst()
    y, x = np.mgrid[:b.lines, :b.samples]
    data = np.exp(1j*(carrier_phase(b, 7500, y, x)+.1*x+.12*y))
    yy, xx = y[20:30, 10:40]+.3, x[20:30, 10:40]+.2
    full, fm = resample_tops(data, b, 7500, yy, xx, backend='python')
    tile, tm = resample_tops(data[12:40], b, 7500, yy, xx, row_offset=12, backend='python')
    np.testing.assert_array_equal(fm, tm)
    np.testing.assert_allclose(full, tile, atol=2e-6)


def test_geometric_flatten_sign_and_motion():
    wavelength = .055
    reference_range = np.full((8, 8), 850000.)
    secondary_range = reference_range + np.arange(8)[None, :]*.003
    motion_away = .006
    reference = np.exp(-4j*np.pi*reference_range/wavelength)
    secondary = np.exp(-4j*np.pi*(secondary_range+motion_away)/wavelength)
    flat = geometric_phase(reference_range, secondary_range, wavelength)
    ifg, valid = interferogram(reference, secondary, flatten_phase=flat)
    assert valid.all()
    np.testing.assert_allclose(phase_to_los(np.angle(ifg), wavelength), motion_away, atol=1e-9)


def test_coherence_masks_and_flattening():
    rng = np.random.default_rng(4)
    ref = rng.normal(size=(20,20)) + 1j*rng.normal(size=(20,20))
    ramp = np.broadcast_to(np.arange(20)*.9, ref.shape)
    sec = ref*np.exp(-1j*ramp)
    mask = np.ones(ref.shape, bool)
    mask[8:10] = False
    coh, valid = coherence(ref, sec, valid=mask, flatten_phase=ramp)
    np.testing.assert_allclose(coh[valid], 1, atol=1e-6)
    assert np.isnan(coh[~mask]).all()
    raw, _ = coherence(ref, sec, valid=mask)
    assert np.nanmean(raw) < .8


def test_zero_power_is_not_valid_coherence():
    c, mask = coherence(np.zeros((5,5), complex), np.zeros((5,5), complex))
    assert not mask.any() and np.isnan(c).all()


def test_multilook_ignores_nodata_retains_measured_zero():
    data = np.array([[0,2,4,4],[2,np.nan,4,4],[9,9,9,9]], float)
    out, valid, count = multilook(data,(2,2))
    np.testing.assert_allclose(out,[[4/3,4]])
    np.testing.assert_array_equal(count,[[3,4]])
    assert valid.all()


@pytest.mark.parametrize('looks', [(0,2), (True,2), (1.5,2), (1,)])
def test_invalid_looks(looks):
    with pytest.raises(ProcessingError):
        multilook(np.ones((4,4)), looks)


def test_filter_identity_and_mask_preservation():
    data = np.exp(1j*np.arange(323).reshape(17,19)/20).astype('complex64')
    valid = np.ones(data.shape,bool); valid[2:5,4:9] = False
    out, mask = goldstein_filter(data,valid=valid,alpha=0)
    np.testing.assert_array_equal(out[valid],data[valid])
    np.testing.assert_array_equal(mask,valid)
    out, mask = goldstein_filter(data,valid=valid,alpha=.5,block_size=16)
    np.testing.assert_array_equal(mask,valid)
    np.testing.assert_allclose(np.abs(out[valid]),1,atol=1e-6)
    assert np.isfinite(out).all()


def test_unwrap_recovers_many_cycles_with_component_gauge():
    y,x = np.mgrid[:30,:40]
    truth = .8*y+.6*x+1.0
    phase = wrap_phase(truth)
    valid = np.ones(phase.shape,bool); valid[:,20]=False
    result = quality_guided_unwrap(phase,np.ones(phase.shape),valid=valid)
    assert result.component_count == 2
    for component in (1,2):
        mask = result.components == component
        residual = result.phase[mask]-truth[mask]
        np.testing.assert_allclose(residual,residual[0],atol=4e-6)
        assert abs(residual[0]/(2*np.pi)-round(residual[0]/(2*np.pi))) < 1e-6
    assert np.isnan(result.phase[~valid]).all()


def test_unwrap_rejects_vortex_residues():
    y,x = np.mgrid[:20,:20]
    phase = np.arctan2(y-9.5,x-9.5)
    residues,_ = phase_residues(phase)
    assert np.count_nonzero(residues) == 1
    with pytest.raises(ProcessingError,match='UNWRAP_RESIDUES'):
        quality_guided_unwrap(phase,np.ones(phase.shape))


def test_unwrap_hole_loop_and_resource_gate():
    y,x = np.mgrid[:20,:20]
    phase = np.arctan2(y-9.5,x-9.5)
    valid = np.ones(phase.shape,bool); valid[8:12,8:12]=False
    with pytest.raises(ProcessingError,match='UNWRAP_INCONSISTENT_LOOPS'):
        quality_guided_unwrap(phase,np.ones(phase.shape),valid=valid)
    with pytest.raises(ProcessingError,match='UNWRAP_RESOURCE_LIMIT'):
        quality_guided_unwrap(phase,np.ones(phase.shape),max_pixels=5)
