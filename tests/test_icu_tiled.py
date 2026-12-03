"""Tile gauge proofs, native analytic scenes and fail-closed seam cases."""
from dataclasses import replace
import json

import numpy as np
import pytest

from isce2_s1.errors import CancelledError, ProcessingError
from isce2_s1.icu_tiled import _GaugeGraph, icu_unwrap_tiled
import isce2_s1.icu_tiled as tiled


def smooth_scene(shape=(31, 47)):
    y, x = np.indices(shape)
    truth = .37*y+.29*x+.4
    wrapped = (truth+np.pi)%(2*np.pi)-np.pi
    return truth, wrapped.astype(np.float32), np.full(shape, .9, np.float32)


def run(phase, quality, directory, **kwargs):
    options = dict(tile_shape=(16, 18), overlap=4, minimum_overlap_samples=8,
        minimum_component_pixels=1, num_trees=3, max_branch_length=8,
        max_pixels=288, memory_limit_mb=64)
    options.update(kwargs)
    return icu_unwrap_tiled(phase, quality, directory, **options)


def test_weighted_graph_sign_path_compression_and_exact_cycle_rejection():
    graph=_GaugeGraph()
    graph.add(5)
    graph.constrain(0,1,3)
    graph.constrain(2,3,-5)
    graph.constrain(1,3,7)
    assert graph.find(1)[1]-graph.find(0)[1]==3
    assert graph.find(3)[1]-graph.find(0)[1]==10
    assert graph.find(2)[1]-graph.find(0)[1]==15
    assert graph.constrain(2,0,-15) is False
    assert graph.find(4)[0]!=graph.find(0)[0]
    with pytest.raises(ProcessingError,match='ICU_TILE_CYCLE'):
        graph.constrain(0,3,11)


def test_native_tiles_recover_multicycle_ramp_and_publish_closed_maps(tmp_path):
    truth,phase,quality=smooth_scene()
    result=run(phase,quality,tmp_path/'tiles')
    try:
        assert isinstance(result.phase,np.memmap)
        assert result.phase.dtype==np.float64
        assert result.components.dtype==np.uint32 and result.branch_cuts.dtype==bool
        assert result.component_count==1 and result.residue_count==0
        assert np.all(result.components==1)
        error=result.phase-truth
        np.testing.assert_allclose(error,error[0,0],atol=5e-6,rtol=0.)
        assert not result.branch_cuts.any()
        assert result.diagnostics['accepted_overlap_constraints']>0
        assert result.diagnostics['graph_cycle_checks']>0
        assert result.diagnostics['global_solver_equivalence'] is False
        assert result.diagnostics['maximum_assembled_edge_error_rad']<1e-5
        json.dumps(result.diagnostics,allow_nan=False)
        manifest=json.loads((tmp_path/'tiles/manifest.json').read_text())
        assert manifest['status']=='COMPLETED'
        assert not (tmp_path/'tiles/tiles').exists()
        assert not (tmp_path/'tiles/products.partial').exists()
        assert not (tmp_path/'tiles/run.lock').exists()
    finally:
        result.close()
    assert result.phase._mmap.closed and result.components._mmap.closed and result.branch_cuts._mmap.closed


def test_different_tile_sizes_agree_on_ramp_up_to_global_gauge(tmp_path):
    truth,phase,quality=smooth_scene((43,61))
    a=run(phase,quality,tmp_path/'a')
    b=run(phase,quality,tmp_path/'b',tile_shape=(24,26),overlap=5,max_pixels=624)
    try:
        common=np.isfinite(a.phase)&np.isfinite(b.phase)
        assert common.sum()>.99*truth.size
        delta=a.phase[common]-b.phase[common]
        np.testing.assert_allclose(delta,delta[0],atol=1e-5,rtol=0.)
        assert np.all(a.branch_cuts[~np.isfinite(a.phase)])
        assert np.all(b.branch_cuts[~np.isfinite(b.phase)])
        assert a.component_count==b.component_count==1
    finally:
        a.close();b.close()


def test_residue_dipole_in_owned_core_retains_native_cuts_and_unique_residue_count(tmp_path):
    y,x=np.mgrid[:96,:128]
    phase=np.arctan2(y-20.5,x-20.5)-np.arctan2(y-25.5,x-27.5)
    with run(phase,np.full(phase.shape,.9),tmp_path/'residues',tile_shape=(64,64),
             overlap=8,max_pixels=4096,max_branch_length=32) as result:
        assert result.residue_count==2
        assert result.branch_cuts.any()
        good=result.components>0
        assert good.sum()>.9*phase.size
        error=(result.phase-phase+np.pi)%(2*np.pi)-np.pi
        assert np.max(np.abs(error[good]))<1e-5
        assert result.inconsistent_edges==0


def test_disconnected_masked_regions_keep_independent_gauges(tmp_path):
    truth,phase,quality=smooth_scene()
    mask=np.ones(phase.shape,bool)
    mask[:,21:27]=False
    with run(phase,quality,tmp_path/'islands',valid=mask) as result:
        assert np.isnan(result.phase[:,21:27]).all()
        assert not result.components[:,21:27].any()
        left=set(np.unique(result.components[:,:20]))-{0}
        right=set(np.unique(result.components[:,28:]))-{0}
        assert left and right and not left.intersection(right)
        assert result.component_count>=2
        for component in np.unique(result.components):
            if not component:continue
            values=(result.phase-truth)[result.components==component]
            np.testing.assert_allclose(values,values[0],atol=1e-5,rtol=0.)


def test_insufficient_overlap_is_excluded_at_ownership_seams(tmp_path):
    _,phase,quality=smooth_scene()
    with run(phase,quality,tmp_path/'unresolved',minimum_overlap_samples=100000) as result:
        assert result.component_count>1
        assert result.diagnostics['insufficient_overlap_pairs']>0
        assert result.diagnostics['seam_exclusion_pixels']>0
        assert result.branch_cuts.any()
        labels=result.components
        for a,b in ((labels[:-1],labels[1:]),(labels[:,:-1],labels[:,1:])):
            assert not np.any((a!=0)&(b!=0)&(a!=b))


@pytest.mark.parametrize('mode,code',[('fractional','ICU_TILE_FRACTIONAL'),('mixed','ICU_TILE_MIXED_GAUGE')])
def test_bad_overlap_cannot_be_published(tmp_path,monkeypatch,mode,code):
    _,phase,quality=smooth_scene()
    real=tiled.icu_unwrap
    calls=0
    def corrupt(*args,**kwargs):
        nonlocal calls
        result=real(*args,**kwargs)
        calls+=1
        if calls==2:
            value=result.phase.copy()
            if mode=='fractional':value[:,4:6]+=.1
            else:value[:,4:6]+=2*np.pi
            result=replace(result,phase=value)
        return result
    monkeypatch.setattr(tiled,'icu_unwrap',corrupt)
    output=tmp_path/mode
    with pytest.raises(ProcessingError,match=code):
        run(phase,quality,output)
    assert not (output/'products').exists()
    assert not (output/'products.partial').exists()
    assert not (output/'tiles').exists()
    assert not (output/'run.lock').exists()
    assert json.loads((output/'manifest.json').read_text())['status']=='FAILED'


@pytest.mark.parametrize('mode',['fractional','mixed'])
def test_unowned_halo_mismatch_does_not_veto_owned_core_gauge(tmp_path,monkeypatch,mode):
    truth,phase,quality=smooth_scene()
    real=tiled.icu_unwrap
    calls=0
    expected_tile_count=4*5
    def corrupt(*args,**kwargs):
        nonlocal calls
        result=real(*args,**kwargs)
        calls+=1
        # Corrupt the final tile's halo so no later tile can consume it as overlap evidence.
        if calls==expected_tile_count:
            value=result.phase.copy()
            if mode=='fractional':value[:,:2]+=.1
            else:value[:,:2]+=2*np.pi
            result=replace(result,phase=value)
        return result
    monkeypatch.setattr(tiled,'icu_unwrap',corrupt)
    with run(phase,quality,tmp_path/'halo-mismatch') as result:
        assert result.component_count==1
        assert result.diagnostics['tile_count']>1
        assert result.diagnostics['overlap_constraint_region']=='new_tile_owned_core_intersect_prior_tile_extent'
        error=result.phase-truth
        np.testing.assert_allclose(error[np.isfinite(error)],error[np.isfinite(error)][0],atol=5e-6,rtol=0.)


def test_late_cancellation_removes_unpublished_maps_and_closes_handles(tmp_path,monkeypatch):
    _,phase,quality=smooth_scene()
    maps=[]
    original=np.lib.format.open_memmap
    def capture(*args,**kwargs):
        value=original(*args,**kwargs);maps.append(value);return value
    monkeypatch.setattr(np.lib.format,'open_memmap',capture)
    done=False;checks=0
    def progress(event):
        nonlocal done
        done=event['completed_tiles']==event['total_tiles']
    def cancel():
        nonlocal checks
        if done:checks+=1
        return done and checks>=3
    with pytest.raises(CancelledError):
        run(phase,quality,tmp_path/'cancelled',cancelled=cancel,progress=progress)
    assert maps and all(item._mmap.closed for item in maps)
    assert not (tmp_path/'cancelled/products').exists()
    assert not (tmp_path/'cancelled/products.partial').exists()
    assert json.loads((tmp_path/'cancelled/manifest.json').read_text())['status']=='CANCELLED'


def test_resource_limits_checked_before_output_and_existing_data_preserved(tmp_path):
    _,phase,quality=smooth_scene()
    for kwargs in ({'max_pixels':10},{'max_total_pixels':100},{'max_tiles':1},{'memory_limit_mb':.1}):
        target=tmp_path/'never_created'
        with pytest.raises(ProcessingError,match='UNWRAP_RESOURCE_LIMIT'):
            run(phase,quality,target,**kwargs)
        assert not target.exists()
    existing=tmp_path/'existing'
    existing.mkdir();(existing/'keep.txt').write_text('retain me')
    with pytest.raises(ProcessingError,match='OUTPUT_NOT_EMPTY'):
        run(phase,quality,existing)
    assert (existing/'keep.txt').read_text()=='retain me'


def test_empty_tiles_are_excluded_and_all_empty_is_an_error(tmp_path):
    _,phase,quality=smooth_scene()
    mask=np.zeros(phase.shape,bool);mask[:10,:10]=True
    with run(phase,quality,tmp_path/'partly',valid=mask) as result:
        assert result.diagnostics['empty_tiles']>0
        assert np.isnan(result.phase[~mask]).all()
        assert np.any(result.components[mask])
    with pytest.raises(ProcessingError,match='UNWRAP_EMPTY'):
        run(phase,quality,tmp_path/'empty',valid=np.zeros(phase.shape,bool))
    assert not (tmp_path/'empty/products').exists()
