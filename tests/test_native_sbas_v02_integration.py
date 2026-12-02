"""Corrections, 2D I/O and large-network workflow acceptance, never science PASS."""
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path

import h5py
import numpy as np
import pytest

from insar_monitor.processing.native_sbas_corrections import create_correction_stack, correction_grid_id
from insar_monitor.processing.native_sbas_io import create_native_stack, StackReader
from insar_monitor.processing.native_sbas_workflow import NativeSBASConfig, run_native_sbas, verify_native_sbas_output


def corrected_input(tmp_path, uncertainty):
    dates=['2020-01-01','2020-02-01','2020-03-01'];pairs=np.array([[0,1],[1,2],[0,2]])
    true=np.array([0,.001,.004])[:,None,None]*np.array([[[0,1,2]]])
    contamination=np.array([[.10,.20,.18],[.12,.23,.25],[.09,.24,.22]])[:,None,:]
    epoch=true+contamination
    observations=epoch[pairs[:,1]]-epoch[pairs[:,0]]
    source=tmp_path/'observations.h5'
    create_native_stack(source,dates,pairs,observations,np.ones(observations.shape,dtype=bool),
        time_basis='UTC_DATE',components=np.ones(observations.shape,dtype=np.uint8),
        variance_m2=np.full(3,1e-6),uncertainty_reference_pixel=(0,0),metadata={'test_only':True})
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    field=tmp_path/'correction.h5'
    create_correction_stack(field,contamination,np.ones(contamination.shape,dtype=bool),dates=dates,
        domain='epoch',pairs=pairs,target_stack_sha256=digest,kind='troposphere',effect_id='troposphere:total',
        source_sha256='1'*64,model='explicit_analytic_test',grid_id=correction_grid_id(digest,observations.shape),
        uncertainty=uncertainty,time_basis='UTC_DATE',
        variance_m2=np.full(contamination.shape,1e-7) if uncertainty=='independent_external_variance' else None)
    return source,field,true,pairs


def test_external_correction_combines_full_epoch_covariance_and_solves_actual_data(tmp_path):
    source,field,true,pairs=corrected_input(tmp_path,'independent_external_variance')
    output=tmp_path/'corrected'
    config=NativeSBASConfig((0,0),0,'provided',tile_columns=1,store_covariance=True,correction_files=(str(field),))
    report=run_native_sbas(source,output,config=config)
    with h5py.File(output/'native_sbas.h5') as result:
        np.testing.assert_allclose(result['timeseries'][:],true,atol=1e-15)
        full=np.zeros((3,3));full[np.arange(3),pairs[:,0]]=-1;full[np.arange(3),pairs[:,1]]=1
        c=np.eye(3)*1e-6+full@np.diag(np.full(3,2e-7))@full.T
        a=full[:,1:];expected=np.linalg.inv(a.T@np.linalg.solve(c,a))
        np.testing.assert_allclose(result['timeseriesCovariance'][1:,1:,0,1],expected,rtol=1e-12)
        assert result['timeseriesStd'][1,0,1]>0
    assert report['uncertainty']['formal_standard_deviations_available']
    assert len(report['corrections_applied_by_engine'])==1
    assert verify_native_sbas_output(output)['status']=='INTEGRITY_VERIFIED'


@pytest.mark.parametrize('uncertainty',['unknown','estimated_from_observations'])
def test_unknown_correction_error_never_becomes_zero_formal_uncertainty(tmp_path,uncertainty):
    source,field,true,_=corrected_input(tmp_path,uncertainty)
    output=tmp_path/'result'
    report=run_native_sbas(source,output,config=NativeSBASConfig((0,0),0,'provided',correction_files=(str(field),)))
    with h5py.File(output/'native_sbas.h5') as result:
        np.testing.assert_allclose(result['timeseries'][:],true,atol=1e-15)
        assert np.isnan(result['timeseriesStd'][1:,0,1:]).all()
        assert np.isnan(result['velocityStd'][0,1:]).all()
        assert np.isnan(result['networkChiSquare'][0,1:]).all()
        assert np.isnan(result['velocityChiSquare'][0,1:]).all()
        assert result['dof'].attrs['SCOPE']=='nominal_observation_minus_design_rank'
        assert result['velocityDof'].attrs['SCOPE']=='nominal_observation_minus_design_rank'
        assert result['timeseriesStd'][0,0,1]==0
    assert report['uncertainty']['scope']=='UNQUANTIFIED_CORRECTION_UNCERTAINTY'
    assert not report['uncertainty']['formal_standard_deviations_available']
    assert report['uncertainty']['chi_square_scope']=='NOT_REPORTED_UNQUANTIFIED_CORRECTION'


@pytest.mark.skipif(
    not (Path(__file__).parent/'data/native_sbas_fernandina/crop.h5').is_file()
    or not (Path(__file__).parent/'data/native_sbas_corrections/era5_crop.h5').is_file(),
    reason='Optional Fernandina and ERA5 integration fixtures are not included in this checkout',
)
def test_real_era5_correction_propagates_through_complete_workflow(tmp_path):
    data=Path(__file__).parent/'data'
    source=data/'native_sbas_fernandina/crop.h5';field=data/'native_sbas_corrections/era5_crop.h5'
    report=run_native_sbas(source,tmp_path/'era5',config=NativeSBASConfig((16,16),0,'residual_iid',
        coherence_min=.3,store_residuals=False,correction_files=(str(field.resolve()),)))
    with h5py.File(field) as c,h5py.File(tmp_path/'era5/native_sbas.h5') as result:
        raw=c['correction'][:]
        correction=raw-raw[:,16:17,16:17]
        correction-=correction[0:1]
        with np.load(data/'native_sbas_fernandina/expected.npz',allow_pickle=False) as frozen:
            # Frozen original estimator + exact linear epoch correction, derived
            # independently from the field and reference, not from this workflow.
            key='timeseries_m' if 'timeseries_m' in frozen else 'timeseries'
            original=frozen[key]
            if original.shape!=correction.shape:
                original=np.moveaxis(original.reshape(32,32,36),-1,0)
            np.testing.assert_allclose(result['timeseries'][:],original-correction,atol=1e-7,rtol=1e-6)
        assert np.isnan(result['timeseriesStd'][1:,0,0]).all()
    assert report['scientific_acceptance'] is False
    assert report['uncertainty']['scope']=='UNQUANTIFIED_CORRECTION_UNCERTAINTY'


def test_workflow_above_old_epoch_and_ifgram_limits_with_tiny_2d_tiles(tmp_path):
    n=300
    dates=[(date(2020,1,1)+timedelta(days=i)).isoformat() for i in range(n)]
    pairs=np.array([(i,i+1) for i in range(n-1)]+[(i,i+2) for i in range(n-2)])
    truth=np.arange(n,dtype=float)*.00002
    values=np.zeros((len(pairs),1,3));values[:,0,1:]=(truth[pairs[:,1]]-truth[pairs[:,0]])[:,None]
    source=tmp_path/'large-network.h5'
    create_native_stack(source,dates,pairs,values,np.ones(values.shape,dtype=bool),time_basis='UTC_DATE',
        components=np.ones(values.shape,dtype=np.uint8),metadata={'test_only':True})
    output=tmp_path/'large-result'
    report=run_native_sbas(source,output,config=NativeSBASConfig((0,0),0,'none',tile_columns=1,
        max_tile_bytes=256*1024,store_residuals=False))
    with h5py.File(output/'native_sbas.h5') as result:
        np.testing.assert_allclose(result['timeseries'][:,0,1],truth,atol=1e-11)
        assert result['rank'].dtype.itemsize==8
    assert report['shape']['epochs']==300 and report['shape']['ifgrams']==597
    assert verify_native_sbas_output(output)['status']=='INTEGRITY_VERIFIED'


def test_two_epoch_tree_has_no_invented_formal_uncertainty_availability(tmp_path):
    source=tmp_path/'single-edge.h5'
    values=np.array([[[0.,.001]]])
    create_native_stack(source,['2020-01-01','2020-02-01'],[[0,1]],values,
        np.ones(values.shape,dtype=bool),time_basis='UTC_DATE',
        components=np.ones(values.shape,dtype=np.uint8),metadata={'test_only':True})
    report=run_native_sbas(source,tmp_path/'result',config=NativeSBASConfig((0,0),0,'residual_iid'))
    assert not report['uncertainty']['formal_standard_deviations_available']
    assert report['uncertainty']['formal_timeseries_pixel_count']==0
    assert report['uncertainty']['formal_velocity_pixel_count']==0


def test_finite_large_observations_do_not_overflow_diagnostic_rms(tmp_path):
    source=tmp_path/'large-finite.h5'
    values=np.zeros((3,1,2));values[:,0,1]=[1e200,1e200,0.]
    create_native_stack(source,['2020-01-01','2020-02-01','2020-03-01'],
        [[0,1],[1,2],[0,2]],values,np.ones(values.shape,dtype=bool),
        time_basis='UTC_DATE',components=np.ones(values.shape,dtype=np.uint8),metadata={'test_only':True})
    output=tmp_path/'result'
    run_native_sbas(source,output,config=NativeSBASConfig((0,0),0,'none'))
    with h5py.File(output/'native_sbas.h5') as result:
        assert result['status'][0,1]==1
        for name in ('residualRMS','closureRMS','closureMaxAbs','velocityResidualRMS'):
            assert np.isfinite(result[name][0,1]),name
            assert result[name][0,1]>1e199,name
        np.testing.assert_allclose(result['closureRMS'][0,1],2e200,rtol=1e-14)
