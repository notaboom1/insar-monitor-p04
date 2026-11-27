import numpy as np
import pytest
from insar_monitor.deburst_diagnostics import (deburst_row_candidates as _mapping,
    compare_deburst_components as compare, inspect_deburst_border_support as borders)


def mapping(*args, **kwargs):
    kwargs.setdefault('end_policy', 'sample_center_inclusive')
    return _mapping(*args, **kwargs)


def test_midpoint_selection_and_declared_precision_ambiguity():
    # Ends 9, next begins 5; overlap midpoint is 7.
    rows=mapping([0,5],10,1,[6,7,8],timing_uncertainty_seconds=.001)
    assert [r['source_rows'] for r in rows]==[[6],[7,12],[13]]
    assert rows[1]['timing_ambiguous']
    assert mapping([0,5],10,1,[7])[0]['source_rows']==[7]


def test_gap_is_not_extrapolated():
    assert mapping([0,20],10,1,[12])[0]['source_rows']==[]


def test_terminal_row_policy_must_be_explicit_and_keeps_last_sample_center():
    with pytest.raises(ValueError, match='timing inputs'):
        _mapping([0], 10, 1, [9])
    assert _mapping([0], 10, 1, [9], end_policy='sample_center_inclusive')[0]['source_rows'] == [9]
    assert _mapping([0], 10, 1, [9], end_policy='half_open')[0]['source_rows'] == []
    assert _mapping([0], 10, 1, [10], end_policy='sample_center_inclusive')[0]['source_rows'] == []


def test_exact_copy_and_ambiguous_candidate_accounting():
    si=np.arange(20).reshape(20,1).astype(float);sq=-si
    ti=si[:10].copy();tq=-ti
    ti[7]=si[12];tq[7]=sq[12];ti[8]=si[13];tq[8]=sq[13]
    result=compare(si,sq,ti,tq,mapping([0,5],10,1,[6,7,8],timing_uncertainty_seconds=.001),column_start=0,column_stop=1)
    assert result['mismatching_complex_samples']==0
    assert result['timing_ambiguous_target_rows']==1
    assert result['row_selections'][1]['source_row']==12
    ti[8] *= -1
    assert compare(si,sq,ti,tq,mapping([0,5],10,1,[8]),column_start=0,column_stop=1)['mismatching_complex_samples']==1


def test_unsupported_row_is_incomplete_even_when_no_mismatch():
    a=np.zeros((30,2))
    r=compare(a,a,a,a,mapping([0,20],10,1,[12]),column_start=0,column_stop=2)
    assert r['status']=='DEBURST_COPY_COMPONENTS_INCOMPLETE'
    assert r['complex_samples_compared']==0


def test_zeros_and_nonfinite_are_not_phase_agreement():
    a=np.array([[0.,np.nan]])
    r=compare(a,a,a,a,[dict(target_row=0,source_rows=[0],timing_ambiguous=False,
                            terminal_sample_time_policy='sample_center_inclusive')],column_start=0,column_stop=2)
    assert r['mismatching_complex_samples']==1
    assert r['equal_zero_complex_samples']==1
    assert r['nonzero_phase_support_samples']==0


@pytest.mark.parametrize('kwargs',[dict(interval_seconds=0),dict(timing_uncertainty_seconds=.5),dict(lines_per_burst=1)])
def test_invalid_timing_fails(kwargs):
    args=dict(burst_start_seconds=[0,5],lines_per_burst=10,interval_seconds=1,target_rows=[6]);args.update(kwargs)
    with pytest.raises(ValueError):mapping(**args)


def test_cannot_search_arbitrary_rows_to_hide_wrong_mapping():
    a=np.zeros((3,2))
    with pytest.raises(ValueError):
        compare(a,a,a,a,[dict(target_row=0,source_rows=[0,1],timing_ambiguous=False)],column_start=0,column_stop=2)


def test_border_accounting_includes_entire_raster_without_phase_for_zeros():
    a=np.zeros((5,6));b=a.copy();a[1:4,2:5]=1
    a[2,3]=0
    r=borders(a,b,row_start=1,row_stop=4,column_start=2,column_stop=5)
    assert r['status']=='DEBURST_OUTSIDE_PADDING_ZERO_NOT_INSAR_READY'
    assert r['inside_declared_copy_rectangle']==dict(samples=9,finite_nonzero=8,finite_zero=1,nonfinite=0)
    assert r['outside_declared_copy_rectangle']==dict(samples=21,finite_nonzero=0,finite_zero=21,nonfinite=0)
    assert r['total_target_samples']==30


@pytest.mark.parametrize('value',[1.,float('nan'),float('inf')])
def test_border_values_cannot_be_hidden_as_padding(value):
    a=np.zeros((3,3));b=a.copy();b[0,2]=value
    r=borders(a,b,row_start=1,row_stop=2,column_start=1,column_stop=2)
    assert r['status']=='DEBURST_OUTSIDE_DECLARED_BOUNDS_HAS_DATA_OR_NONFINITE'
    assert r['first_unexpected_outside_sample_zero_based']==dict(line=0,sample=2)


@pytest.mark.parametrize('bounds',[(0,0,0,1),(-1,2,0,2),(0,4,0,2),(0,2,0,4)])
def test_invalid_border_bounds_fail(bounds):
    a=np.zeros((3,3));r0,r1,c0,c1=bounds
    with pytest.raises(ValueError):borders(a,a,row_start=r0,row_stop=r1,column_start=c0,column_stop=c1)
