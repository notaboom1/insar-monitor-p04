"""Mask/resource/phase tests for explicit ISCE2 compatibility primitives.

Actual pristine C++/Python oracle comparisons are in test_upstream_subset.py;
these tests additionally exercise the portable adapter's declared extensions.
"""
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from isce2_s1.errors import CancelledError, ProcessingError
from isce2_s1.isce2_compat import phase_only_coherence, resample_complex_isce2


def test_fractional_constant_gain_keeps_original_unnormalized_table():
    value,valid=resample_complex_isce2(np.ones((20,24),np.complex64),10.375,11.625)
    assert bool(valid)
    assert abs(value.real-1)>1e-4
    assert value.imag==0


def test_integer_grid_identity_and_broadcast_shape():
    rng=np.random.default_rng(448)
    data=(rng.normal(size=(20,24))+1j*rng.normal(size=(20,24))).astype(np.complex64)
    rows=np.array([[6.],[10.]])
    cols=np.array([[7.,12.,15.]])
    values,valid=resample_complex_isce2(data,rows,cols,doppler=np.array([[-2.9,.1,2.7]]))
    assert values.shape==valid.shape==(2,3)
    assert valid.all()
    np.testing.assert_allclose(values,data[rows.astype(int),cols.astype(int)],atol=2e-7,rtol=2e-7)


def test_original_strict_chip_bounds_and_nonfinite_queries_are_explicit():
    data=np.ones((20,24),np.complex64)
    rows=np.array([3.99,4.,15.999,16.,np.nan,np.inf,-np.inf,10.])
    cols=np.array([10.,4.,19.999,10.,10.,10.,10.,20.])
    values,valid=resample_complex_isce2(data,rows,cols)
    assert valid.tolist()==[False,True,True,False,False,False,False,False]
    assert np.isnan(values[~valid]).all()


def test_only_consumed_64_taps_define_mask_support():
    data=np.ones((20,24),np.complex64);mask=np.ones(data.shape,bool)
    mask[6,7]=False  # Ninth chip row/column are never consumed by the 8-tap sum.
    _,valid=resample_complex_isce2(data,10.3,11.2,valid=mask)
    assert bool(valid)
    mask[7,8]=False
    values,valid=resample_complex_isce2(data,10.3,11.2,valid=mask)
    assert not bool(valid) and np.isnan(values)
    data[7,8]=np.nan
    values,valid=resample_complex_isce2(data,10.3,11.2)
    assert not bool(valid) and np.isnan(values)


def test_source_views_and_empty_queries_do_not_require_whole_source_copy():
    y,x=np.mgrid[:40,:48]
    data=np.exp(1j*(.2*y+.1*x)).astype(np.complex128)[::2,::2]
    value,valid=resample_complex_isce2(data,10.2,11.3,doppler=.4)
    assert bool(valid) and np.isfinite(value)
    empty,mask=resample_complex_isce2(data,np.empty((0,2)),np.empty((0,2)))
    assert empty.shape==mask.shape==(0,2)


def test_sinc_memory_guard_precedes_output_allocation():
    with pytest.raises(ProcessingError,match="COMPAT_MEMORY"):
        resample_complex_isce2(np.ones((20,24),np.complex64),np.zeros(200000),10.,memory_limit_mb=2)


def test_sinc_cancellation_between_bounded_chunks_does_not_poison_next_call():
    calls=0
    def cancel():
        nonlocal calls
        calls+=1
        return calls>=4
    data=np.ones((20,24),np.complex64)
    with pytest.raises(CancelledError):
        resample_complex_isce2(data,np.full(40000,10.2),11.3,memory_limit_mb=2,cancelled=cancel)
    assert calls==4
    _,valid=resample_complex_isce2(data,10.2,11.3)
    assert bool(valid)


def test_compatibility_cache_and_calls_are_thread_safe():
    data=np.ones((20,24),np.complex64)
    def run(_):return resample_complex_isce2(data,np.linspace(5,14.9,100),11.375)[0]
    with ThreadPoolExecutor(max_workers=3) as executor:
        results=list(executor.map(run,range(6)))
    assert all(np.array_equal(result,results[0]) for result in results)


@pytest.mark.parametrize("edge,count",[(0,3),(1,23),(2,35),(3,3),(4,35)])
def test_phase_only_coherence_retains_original_edge_modes(edge,count):
    values,valid=phase_only_coherence(np.ones((5,7),np.complex64),window=5,edge=edge)
    assert int(valid.sum())==count
    assert np.all(values[valid]==1.)
    assert np.isnan(values[~valid]).all()


def test_phase_only_estimator_is_amplitude_invariant_and_zero_is_valid_coherence():
    rng=np.random.default_rng(774)
    signal=np.exp(1j*rng.normal(size=(31,43))).astype(np.complex64)
    amplitude=np.exp(rng.normal(size=signal.shape)).astype(np.float32)
    first,good=phase_only_coherence(signal,edge=4)
    second,other=phase_only_coherence(signal*amplitude,edge=4)
    assert np.array_equal(good,other)
    np.testing.assert_allclose(first[good],second[good],atol=1.2e-7,rtol=0)
    # A supported cancellation must remain a measured value near zero.
    cancellation=np.tile(np.array([1.,-.5+np.sqrt(3)*.5j,-.5-np.sqrt(3)*.5j],np.complex64),(3,1))
    values,valid=phase_only_coherence(cancellation,window=3,edge=4)
    assert valid[1,1] and values[1,1]<1e-7
    assert np.isfinite(values[valid]).all()


def test_masked_and_nonfinite_phases_do_not_contaminate_supported_neighbours():
    signal=np.ones((21,31),np.complex64);signal[8,9]=np.nan;signal[11,17]=0
    mask=np.ones(signal.shape,bool);mask[12,18]=False
    values,valid=phase_only_coherence(signal,valid=mask,window=5,edge=4)
    assert not valid[8,9] and not valid[11,17] and not valid[12,18]
    assert np.all(values[valid]==1.)
    assert np.isnan(values[~valid]).all()


def test_row_chunks_with_halos_match_across_boundaries():
    rng=np.random.default_rng(984)
    signal=(rng.normal(size=(600,50))+1j*rng.normal(size=(600,50))).astype(np.complex64)
    mask=np.ones(signal.shape,bool);mask[87:91,16:24]=False
    first,valid=phase_only_coherence(signal,valid=mask,edge=4,memory_limit_mb=2)
    second,other=phase_only_coherence(signal,valid=mask,edge=4,memory_limit_mb=256)
    assert np.array_equal(valid,other)
    np.testing.assert_array_equal(first,second)


def test_legacy_edge_three_window_one_excludes_every_pixel():
    values,valid=phase_only_coherence(np.ones((3,5),np.complex64),window=1,edge=3)
    assert not valid.any() and np.isnan(values).all()


def test_coherence_cancellation_and_row_resource_guards():
    signal=np.ones((40,60),np.complex64)
    with pytest.raises(CancelledError):
        phase_only_coherence(signal,cancelled=lambda:True)
    wide=np.broadcast_to(np.complex64(1),(1,500000))
    with pytest.raises(ProcessingError,match="COMPAT_MEMORY"):
        phase_only_coherence(wide,window=127,memory_limit_mb=2)


@pytest.mark.parametrize("kwargs,code",[({"window":4},"COMPAT_WINDOW"),({"window":129},"COMPAT_WINDOW"),
    ({"edge":5},"COMPAT_EDGE"),({"min_samples":0},"COMPAT_SAMPLE_COUNT"),({"memory_limit_mb":True},"COMPAT_MEMORY_CONFIG")])
def test_invalid_compatibility_configuration_is_explicit(kwargs,code):
    with pytest.raises(ProcessingError,match=code):
        phase_only_coherence(np.ones((9,11),np.complex64),**kwargs)


def test_bad_sinc_masks_and_query_types_are_rejected():
    data=np.ones((20,24),np.complex64)
    with pytest.raises(ProcessingError,match="MASK_SHAPE"):
        resample_complex_isce2(data,10.,11.,valid=np.ones((1,1),bool))
    with pytest.raises(ProcessingError,match="MASK_TYPE"):
        resample_complex_isce2(data,10.,11.,valid=np.full(data.shape,np.nan))
    with pytest.raises(ProcessingError,match="COORDINATE_SHAPE"):
        resample_complex_isce2(data,"unknown",11.)
