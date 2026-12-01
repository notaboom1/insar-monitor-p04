"""Closure observations are checked without fitting away component-cycle errors."""
from pathlib import Path

import numpy as np
import pytest

from isce2_s1.errors import ProcessingError, CancelledError
from isce2_s1.temporal import build_closure_products, fundamental_cycles


def products(root, *, unwrapped=True, cycle_error=0.):
    y,x=np.mgrid[:19,:23]
    epochs=[.1*y+.2*x,.3*y-.4*x,-.1*y+.5*x]
    pairs=[('a','b'),('b','c'),('a','c')]
    indices=[(0,1),(1,2),(0,2)]
    paths=[]
    for index,(a,b) in enumerate(indices):
        phase=epochs[a]-epochs[b]+(cycle_error if index==2 else 0.)
        valid=np.ones(phase.shape,bool)
        if index==1:valid[2:4,3:5]=False
        arrays={'valid':valid}
        if unwrapped:arrays.update(unwrapped=phase,connect_component=valid.astype('uint32'))
        else:arrays['wrapped']=np.exp(1j*phase).astype('complex64')
        item={}
        for key,values in arrays.items():
            path=root/f'{index}-{key}.npy'
            np.save(path,values,allow_pickle=False)
            item[key]=str(path)
        paths.append(item)
    return pairs,paths


def test_true_unwrapped_cycle_and_no_support_fabrication(tmp_path):
    pairs,paths=products(tmp_path)
    result=build_closure_products(tmp_path/'closure',['a','b','c'],pairs,paths,tile_rows=4)
    assert result['status']=='COMPLETED' and result['cycle_count']==1
    assert result['phase_representation']=='unwrapped'
    cycle=result['cycles'][0]
    closure=np.load(cycle['paths']['closure'])
    assert np.nanmax(abs(closure))<1e-14
    assert np.isnan(closure[2:4,3:5]).all()
    assert cycle['valid_pixels']==19*23-4
    assert not (tmp_path/'closure'/'run.lock').exists()


def test_integer_cycle_error_is_observed_not_removed(tmp_path):
    pairs,paths=products(tmp_path,cycle_error=2*np.pi)
    result=build_closure_products(tmp_path/'closure',['a','b','c'],pairs,paths)
    closure=np.load(result['cycles'][0]['paths']['closure'])
    np.testing.assert_allclose(abs(closure[np.isfinite(closure)]),2*np.pi,atol=1e-14)
    assert result['gauge_adjustment_applied'] is False


def test_wrapped_cycle_is_explicitly_modulo_only(tmp_path):
    pairs,paths=products(tmp_path,unwrapped=False,cycle_error=2*np.pi)
    result=build_closure_products(tmp_path/'closure',['a','b','c'],pairs,paths)
    assert result['phase_representation']=='wrapped_modulo_2pi'
    closure=np.load(result['cycles'][0]['paths']['closure'])
    assert np.nanmax(abs(closure))<2e-7


def test_tree_network_has_no_observable_cycles(tmp_path):
    result=build_closure_products(tmp_path/'absent',['a','b'],[('a','b')],[{}])
    assert result['status']=='NO_CYCLES' and not (tmp_path/'absent').exists()
    with pytest.raises(ProcessingError,match='CLOSURE_NETWORK'):
        fundamental_cycles(['a','b','c'],[('a','b')])


def test_independent_cycle_rank_and_orientation():
    edges=[('a','b'),('b','c'),('c','d'),('d','a'),('c','a')]
    cycles=fundamental_cycles(['a','b','c','d'],edges)
    assert len(cycles)==len(edges)-4+1
    positions={'a':2.,'b':-4.,'c':7.,'d':.1}
    phase=[positions[a]-positions[b] for a,b in edges]
    for cycle in cycles:assert abs(sum(sign*phase[edge] for edge,sign in cycle))<1e-14


def test_cancellation_preserves_inputs_and_closes_output(tmp_path):
    pairs,paths=products(tmp_path)
    with pytest.raises(CancelledError):
        build_closure_products(tmp_path/'closure',['a','b','c'],pairs,paths,cancelled=lambda:True)
    assert not (tmp_path/'closure'/'run.lock').exists()
    assert all(Path(p).exists() for item in paths for p in item.values())
