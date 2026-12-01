"""Independent known-delay observations through the actual pair/stack pipeline."""
import json

import h5py
import numpy as np

from fixtures import DEFAULT_TIME
from test_end_to_end import configuration, scenes
from isce2_s1.pipeline import process_pair
from isce2_s1.stack import process_stack


def delay_files(root, phases=(.2,.4,.7)):
    files={}
    wavelength=299792458./5.405e9
    dates=('20240101','20240113','20240125')
    for i,(date,phase) in enumerate(zip(dates,phases)):
        path=root/(date+'-delay.npz')
        time=DEFAULT_TIME+i*12*86400
        np.savez(path,latitudes=[-10.,10.],longitudes=[-10.,10.],
                 delays=np.full((2,2),phase*wavelength/(4*np.pi)),epoch_id=date,
                 measurement_time=time,valid_from=time-3600,valid_to=time+3600,
                 units='m',geometry='slant',component='total',
                 positive_delay='increased_one_way_path')
        files[date]=path
    return files


def test_pair_delay_applied_once_and_masks_have_computed_provenance(tmp_path):
    safe,dem=scenes(tmp_path,offsets=(0.,.4),bursts=1)
    fields=delay_files(tmp_path,phases=(.2,.4))
    result=process_pair(*safe,dem,tmp_path/'pair',config=configuration(),atmospheric_files=fields)
    assert result['terrain_visibility']['applied'] and result['atmosphere']['applied']
    assert result['atmosphere']['model']['coverage']['total']==80*96
    assert result['atmosphere']['model']['coverage']['scope'].startswith('sum_of_')
    assert len(result['inputs'])>=2
    full=tmp_path/'pair'/result['bursts'][0]['full_directory']
    valid=np.load(full/'valid.npy').astype(bool)
    atmospheric=np.load(full/'atmospheric_phase.npy')
    geometry=np.load(full/'geometric_phase.npy')
    flattened=np.load(full/'flattening_phase.npy')
    np.testing.assert_allclose(atmospheric[valid],.2,atol=2e-7)
    np.testing.assert_allclose(flattened[valid],geometry[valid]+.2,atol=2e-6)
    for key in ('shadowMask','layoverMask','visibilityUnknown'):
        assert not np.load(full/(key+'.npy'))[valid].any()
    paths=result['bursts'][0]['products']['paths']
    phase=np.load(tmp_path/'pair'/paths['unwrapped'])
    assert np.nanquantile(abs(phase-.2),.95)<.004
    saved=json.loads((tmp_path/'pair'/'manifest.json').read_text())
    assert any('delay.npz' in str(item) for item in saved['inputs'])


def test_middle_master_stack_delay_differences_preserve_temporal_closure(tmp_path):
    safe,dem=scenes(tmp_path,bursts=1)
    result=process_stack([{'safe':p} for p in safe],dem,tmp_path/'stack',reference_date='20240113',
                         config=configuration(),atmospheric_files=delay_files(tmp_path),export_mintpy=True)
    assert result['atmosphere']['applied']
    with h5py.File(tmp_path/'stack'/'bursts'/'burst_0000'/'inputs'/'ifgramStack.h5') as file:
        phase=file['unwrapPhase'][:]
        np.testing.assert_allclose([np.nanmedian(p) for p in phase],[.2,.4,.2],atol=.005)
        good=np.isfinite(phase).all(axis=0)
        assert good.mean()>.7
        assert np.max(np.abs(phase[0,good]+phase[2,good]-phase[1,good]))<2e-6

