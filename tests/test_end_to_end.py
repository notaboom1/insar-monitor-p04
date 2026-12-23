"""End-to-end numerical tests use synthetic inputs only, never mock results."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path

import h5py
import numpy as np
import pytest

from fixtures import DEFAULT_TIME,make_safe,synthetic_orbit
from isce2_s1.cli import main
from isce2_s1.errors import ProcessingError
from isce2_s1.export import inspect_mintpy_inputs
from isce2_s1.geometry import RegularDEM
from isce2_s1.pipeline import PairConfig,process_pair
from isce2_s1.safe import read_safe
from isce2_s1.stack import process_stack


def scene_signal(phase_offset,*,lines=80,samples=96,bursts=2,overlap=28):
    # Independent closed-form signal: TOPS chirp, smooth shared scene and
    # a known later-epoch propagation phase. No production function makes it.
    y,x=np.mgrid[:lines,:samples]
    speed=7078137.*2*np.pi/6000.
    wavelength=299792458./5.405e9
    ks=2*speed*np.deg2rad(.979)/wavelength
    kt=ks/(1-ks/(-2300.))
    carrier=np.pi*kt*((y-lines//2)*.002)**2
    return np.asarray([np.exp(1j*(carrier+.04*(y+i*(lines-overlap))+.06*x-phase_offset))
                       for i in range(bursts)],np.complex64)


def scenes(tmp_path,offsets=(0.,.4,.9),*,bursts=2,metadata_shift=0.):
    products=[]
    for i,phase in enumerate(offsets):
        time=DEFAULT_TIME+i*12*86400
        shift=metadata_shift*.002 if i else 0.
        safe=make_safe(tmp_path/str(i),scene_signal(phase,bursts=bursts),start_time=time+shift,
            orbit=synthetic_orbit(time),burst_overlap=28)
        products.append(safe)
    coords=np.linspace(-10,10,80)
    dem=RegularDEM(coords,coords,np.zeros((80,80)))
    return products,dem


def configuration(**kwargs):
    return PairConfig(coregistration='geometry',looks=(2,3),tile_rows=13,unwrap=True,**kwargs)


def esd_prior(reference_safe, secondary_safe, *, center=0., half_width=.09):
    reference_id=read_safe(reference_safe).acquisition_id
    secondary_id=read_safe(secondary_safe).acquisition_id
    return {'schema_version':'isce2-s1-esd-prior/1','axis':'secondary_azimuth_sampling_row',
        'source':{'kind':'external_estimator','method':'synthetic test prior','reference':'analytic fixture oracle',
                  'created_utc':'2000-01-01T00:00:00+00:00'},
        'pairs':[{'reference_acquisition_id':reference_id,'secondary_acquisition_id':secondary_id,
                  'center_pixels':center,'half_width_pixels':half_width}]}


def test_pair_end_to_end_known_phase_geometry_and_provenance(tmp_path):
    safe,dem=scenes(tmp_path,offsets=(0.,.4))
    events=[]
    result=process_pair(safe[0],safe[1],dem,tmp_path/'pair',config=configuration(),progress=events.append)
    assert result['status']=='COMPLETED' and result['scientific_acceptance'] is False
    assert len(result['bursts'])==2 and result['reference_date']=='20240101'
    assert all(len(v['sha256'])==64 for v in result['artifacts'].values())
    assert any(e['stage']=='resampling' for e in events)
    for burst in result['bursts']:
        assert (tmp_path/'pair'/burst['full_directory']/'ecef.npy').is_file()
        paths=burst['products']['paths']
        phase=np.load(tmp_path/'pair'/paths['unwrapped'])
        good=np.isfinite(phase)
        assert good.mean()>.7
        assert np.quantile(np.abs(phase[good]-.4),.95)<.004
        assert burst['products']['unwrap']['residue_count']==0


def test_pair_can_omit_ecef_grid_without_changing_phase(tmp_path):
    safe,dem=scenes(tmp_path,offsets=(0.,.4))
    result=process_pair(safe[0],safe[1],dem,tmp_path/'compact',
                        config=configuration(retain_ecef=False))
    for burst in result['bursts']:
        assert not (tmp_path/'compact'/burst['full_directory']/'ecef.npy').exists()
        phase=np.load(tmp_path/'compact'/burst['products']['paths']['unwrapped'])
        assert np.quantile(np.abs(phase[np.isfinite(phase)]-.4),.95)<.004


def test_retain_ecef_requires_boolean():
    with pytest.raises(ProcessingError,match='retain_ecef'):
        configuration(retain_ecef=1).validate()


def test_esd_applies_and_rechecks_known_fractional_timing_error(tmp_path):
    safe,dem=scenes(tmp_path,offsets=(0.,0.),metadata_shift=.04)
    cfg=replace(configuration(),coregistration='esd',esd_range_step=2,esd_azimuth_step=1,
                esd_minimum_samples=32,esd_residual_tolerance_pixels=.003,
                esd_prior=esd_prior(safe[0],safe[1]))
    events=[]
    result=process_pair(safe[0],safe[1],dem,tmp_path/'esd',config=cfg,progress=events.append)
    assert result['esd']['applied'] is True
    assert abs(result['applied_secondary_azimuth_shift_pixels']-.04)<.005
    assert abs(result['esd']['residual_offset_pixels'])<cfg.esd_residual_tolerance_pixels
    assert len(result['esd']['history'])>=2
    assert result['esd_preflight'][0]['support_sufficient'] is True
    assert result['esd_preflight'][0]['prior_unambiguous'] is True
    assert result['esd_preflight'][0]['prior']['secondary_acquisition_id']==read_safe(safe[1]).acquisition_id
    assert [event['iteration'] for event in events if event.get('stage')=='esd_estimate']==[0,1]
    for burst in result['bursts']:
        phase=np.load(tmp_path/'esd'/burst['products']['paths']['unwrapped'])
        assert np.nanquantile(abs(phase),.95)<.005


def test_esd_missing_overlap_is_failed_execution(tmp_path):
    safe,dem=scenes(tmp_path,offsets=(0.,0.),bursts=1)
    with pytest.raises(ProcessingError,match='ESD_OVERLAP_REQUIRED'):
        process_pair(safe[0],safe[1],dem,tmp_path/'no_overlap',config=replace(configuration(),coregistration='esd',
            esd_prior=esd_prior(safe[0],safe[1])))
    record=json.loads((tmp_path/'no_overlap'/'manifest.json').read_text())
    assert record['status']=='FAILED' and not record['scientific_acceptance']
    assert not (tmp_path/'no_overlap'/'run.lock').exists()


def test_three_epoch_common_reference_stack_and_streaming_hdf5(tmp_path):
    safe,dem=scenes(tmp_path,bursts=1)
    result=process_stack([{'safe':p} for p in safe],dem,tmp_path/'stack',reference_date='20240113',
                         config=configuration(retain_ecef=False),export_mintpy=True)
    assert result['status']=='COMPLETED' and result['reference_date']=='20240113'
    assert result['network']=={'mode':'network','connected':True,'cycle_count':1}
    assert result['dates']==['20240101','20240113','20240125']
    assert not list((tmp_path/'stack').rglob('ecef.npy'))
    bundle=tmp_path/'stack'/'bursts'/'burst_0000'/'inputs'
    checked=inspect_mintpy_inputs(bundle)
    assert checked['schema_valid'] and checked['missing_workflow_metadata']==[]
    with h5py.File(bundle/'ifgramStack.h5','r') as file:
        phases=file['unwrapPhase'][:]
        means=[np.nanmedian(phase) for phase in phases]
        np.testing.assert_allclose(means,[.4,.9,.5],atol=.005)
        valid=np.isfinite(phases).all(axis=0)
        closure=phases[0]+phases[2]-phases[1]
        assert np.max(np.abs(closure[valid]))<2e-6
        assert file.attrs['REFERENCE_DATE']=='20240113'
        assert file.attrs['BPERP_REPRESENTATION']=='difference_of_epoch_baselines_relative_to_common_reference'
    # Every secondary SLC is saved on the selected middle epoch's radar grid.
    for date in ('20240101','20240125'):
        pair=json.loads((tmp_path/'stack'/'coregistered'/date/'manifest.json').read_text())
        assert pair['reference_date']=='20240113'


def test_stack_disconnected_and_unwrapped_admission(tmp_path):
    safe,dem=scenes(tmp_path,bursts=1)
    with pytest.raises(ProcessingError,match='NETWORK_DISCONNECTED'):
        process_stack([{'safe':p} for p in safe],dem,tmp_path/'bad_graph',
                      pairs=[('20240101','20240113')],config=configuration())
    assert not (tmp_path/'bad_graph').exists()
    with pytest.raises(ProcessingError,match='UNWRAPPING_REQUIRED'):
        process_stack([{'safe':p} for p in safe],dem,tmp_path/'bad_unwrap',
                      config=replace(configuration(),unwrap=False),export_mintpy=True)


def test_cli_real_execution_from_relative_json_paths(tmp_path,capsys):
    safe,dem=scenes(tmp_path,offsets=(0.,.2),bursts=1)
    np.savez(tmp_path/'dem.npz',latitudes=dem.latitudes,longitudes=dem.longitudes,
             heights=dem.heights,height_reference='ELLIPSOIDAL_H')
    request={'reference_safe':str(safe[0].relative_to(tmp_path)),
             'secondary_safe':str(safe[1].relative_to(tmp_path)),'dem':'dem.npz','output':'cli output',
             'config':{'coregistration':'geometry','looks':[2,3],'tile_rows':11,'unwrap':True}}
    (tmp_path/'request.json').write_text(json.dumps(request),encoding='utf-8')
    assert main(['process',str(tmp_path/'request.json')])==0
    printed=json.loads(capsys.readouterr().out)
    assert printed['status']=='COMPLETED'
    assert (tmp_path/'cli output'/'manifest.json').exists()


def test_cli_unknown_request_field_and_runtime_selftest(tmp_path,capsys):
    (tmp_path/'bad.json').write_text(json.dumps({'dem':'d','output':'o','surprise':True}),encoding='utf-8')
    assert main(['process',str(tmp_path/'bad.json')])==2
    assert 'REQUEST_FIELDS' in capsys.readouterr().err
    assert main(['self-test','--require-native'])==0
    assert json.loads(capsys.readouterr().out)['synthetic_only'] is True
