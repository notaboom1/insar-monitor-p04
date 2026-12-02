"""Independent geometry/filter/Parseval checks, plus one original AUX record."""
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from isce2_s1.antenna import (AntennaIllumination,AttitudeSeries,BeamPattern,
                             BeamSteeringTable,NominalRollAttitude)
from isce2_s1.errors import ProcessingError
from isce2_s1.orbit import Orbit
from isce2_s1.radiometry import (AuxRadiometricConfig,azimuth_power_integral,
    build_aux_radiometry,calibration_from_reference_targets,
    interpolation_noise_energy,noise_normalized_backprojection,
    range_response_metrics,replica_noise_covariance,sampled_psf_area)


def beam(**kwargs):
    options=dict(source='synthetic measured-pattern fixture',valid_from=0.,valid_to=100.,
                 swath='IW1',polarization='VV',platform='S1A',
                 element_angles_deg=[-20,0,20],element_db=[-1,0,-1],
                 absolute_calibration_constant=2.)
    options.update(kwargs)
    return BeamPattern([-20,0,20],np.exp(.3j)*np.array([1,4,1]),
                       [-20,0,20],[-20,0,-20],**options)


def pp1(tmp_path):
    path=tmp_path/'aux_pp1.xml'
    path.write_text('''<l1AuxiliaryProcessorParameters schemaVersion="3.16">
      <productList count="1"><product><productId>IW_SLC__1</productId>
      <slcProcParams><rrfSpectrum>ExtendedTapered</rrfSpectrum>
      <swathParamsList count="1"><swathParams><swath>IW1</swath>
      <gain count="4">2 3 5 7</gain></swathParams></swathParamsList>
      </slcProcParams></product></productList></l1AuxiliaryProcessorParameters>''')
    return path


def model(tmp_path,*,count=65,variable_replica=False,steered=True):
    times=50.+(np.arange(count)-(count-1)/2)*.005
    point=np.array([6378137.,0.,0.])
    pos=np.column_stack((np.full(count,7078137.),(times-50)*7500.,np.full(count,-400000.)))
    vel=np.tile([0.,7500.,0.],(count,1))
    z=point-pos[count//2];z/=np.linalg.norm(z)
    x=np.array([0.,1.,0.]);y=np.cross(z,x)
    q=Rotation.from_matrix(np.column_stack((x,y,z))).as_quat()
    attitude=AttitudeSeries([0,100],[q,-q],source='synthetic exact attitude',max_gap_seconds=101)
    reference=float(np.linalg.norm(point-pos[count//2]))
    ant=AntennaIllumination(beam(),attitude,times,pos,
          steering_angles_deg=np.linspace(-.05,.05,count) if steered else np.zeros(count),
          steering_source='synthetic explicit command history',reference_range_m=reference)
    p=np.exp(1j*np.pi*.16*np.arange(33)**2)
    first=range_response_metrics(p,20e6)
    second=range_response_metrics((1+.2*np.sin(np.arange(33)))*p,20e6) if variable_replica else first
    metrics=[first if j%2==0 else second for j in range(count)]
    config=AuxRadiometricConfig(pp1(tmp_path),'IW_SLC__1',reference,require_absolute_scale=False)
    radiometry=build_aux_radiometry(config,ant,metrics,pos,vel,carrier_frequency_hz=5.405e9)
    return radiometry,ant,point,metrics


def accumulate(model,antenna,points):
    sample=antenna.evaluate(slice(None),points)
    radio=model.evaluate(slice(None),points,antenna_sample=sample)
    valid=sample.valid&radio.valid
    power=np.where(valid,np.abs(sample.response.astype(complex))**2,0)
    w=model.pulse_weights[:,None]
    den=np.sum(w*power,axis=0)
    area=np.sum(w*w*power*radio.psf_area_weight,axis=0)
    coherent=np.sum(w*power*radio.rcs_amplitude_gain,axis=0)
    return den,area,coherent,sample,radio


@pytest.mark.skipif(
    not (Path(__file__).parent/'data/auxiliary/s1a_aux_cal_iw1_vv.xml').is_file(),
    reason='Optional original ESA AUX calibration fixture is not included in this checkout',
)
def test_original_aux_cal_record_and_exact_storage_conventions():
    path=Path(__file__).parent/'data/auxiliary/s1a_aux_cal_iw1_vv.xml'
    p=BeamPattern.from_aux_cal(path,swath='IW1',polarization='VV',platform='S1A',valid_from=0,valid_to=100)
    assert p.elevation_iq.size==601 and p.azimuth_db.size==401 and p.element_db.size==201
    assert p.absolute_calibration_constant==1.
    eap=p.elevation_iq[300]
    expected=np.sqrt(abs(eap))*np.exp(1j*np.angle(eap))*10**(p.azimuth_db[200]/20)
    result=p.evaluate_angles(0,0,steering_deg=0,times=50)
    assert result.valid
    assert result.response==pytest.approx(expected,rel=1e-7)
    assert abs(result.response)>1e4  # Original AUX absolute EAP scale was retained.
    json.dumps(p.metadata,allow_nan=False)


def test_eap_interpolates_complex_iq_before_square_root():
    p=BeamPattern([-1,0,1],[1+0j,0+4j,-9+0j],[-1,0,1],[0,0,0],
                  source='fixture',valid_from=0,valid_to=10,swath='IW1',polarization='VV',platform='S1A')
    q=p.evaluate_angles(.5,0,steering_deg=0)
    iq=-4.5+2j
    assert q.response==pytest.approx(iq/np.sqrt(abs(iq)),rel=1e-7)
    assert abs(q.response-(np.sqrt(4)*1j-3)/2)>.2


def test_aap_db_interpolation_and_fixed_element_during_steering():
    p=beam()
    steering=1.
    equivalent=-.25
    azimuth=np.rad2deg(np.arcsin(np.sin(np.deg2rad(steering))+np.sin(np.deg2rad(equivalent))))
    result=p.evaluate_angles(0,azimuth,steering_deg=steering)
    # These piecewise-linear dB LUTs have closed forms independent of the evaluator.
    gain_db=-abs(equivalent)-.05*abs(azimuth)+.05*abs(equivalent)
    assert result.response==pytest.approx(2*np.exp(.3j)*10**(gain_db/20),rel=2e-7)
    missing=beam(element_angles_deg=None,element_db=None)
    with pytest.raises(ProcessingError,match='element'):
        missing.evaluate_angles(0,0,steering_deg=1.)


def test_pattern_support_time_holes_and_no_extrapolation():
    p=beam()
    result=p.evaluate_angles([0,21,0,np.nan],[0,0,40,0],steering_deg=0,times=[101,50,50,50])
    assert not result.valid.any()
    assert not result.response.any()
    q=BeamPattern([-1,0,1],[1,0,1],[-1,0,1],[0,0,0],source='fixture',
                  valid_from=0,valid_to=1,swath='IW1',polarization='VV',platform='S1A')
    assert not q.evaluate_angles(0,0,steering_deg=0).valid


def test_attitude_slerp_sign_convention_and_gap():
    q=Rotation.from_euler('z',np.array([0,90,180])[:,None],degrees=True).as_quat()
    q[1]*=-1
    attitude=AttitudeSeries([0,2,20],q,source='known rotations',max_gap_seconds=3.)
    matrices,valid=attitude.interpolate(np.array([-1,0,1,2,10,20,21]))
    np.testing.assert_array_equal(valid,[False,True,True,True,False,True,False])
    np.testing.assert_allclose(matrices[2]@np.array([1,0,0]),[2**-.5,2**-.5,0],atol=1e-14)
    assert np.isnan(matrices[4]).all()
    with pytest.raises(ProcessingError,match='norm'):
        AttitudeSeries([0,1],np.ones((2,4)),source='bad',max_gap_seconds=2)


def test_attitude_mount_rotation_and_npz_frame_are_explicit(tmp_path):
    body=Rotation.from_euler('z',90,degrees=True).as_quat()
    mount=Rotation.from_euler('x',90,degrees=True).as_matrix()
    a=AttitudeSeries.from_body_to_ecef([0,1],[body,body],mount,source='body and mount',max_gap_seconds=2)
    matrix,good=a.interpolate([.5])
    np.testing.assert_allclose(matrix[0]@np.array([0,0,1]),[1,0,0],atol=1e-14)
    p=tmp_path/'ambiguous.npz'
    np.savez(p,frame='GCRF',quaternion_order='xyzw',times=[0,1],quaternions=[body,body],source='ambiguous',max_gap_seconds=2)
    with pytest.raises(ProcessingError,match='antenna_to_ecef'):
        AttitudeSeries.load(p)


def test_nominal_roll_is_right_looking_and_labelled_nominal():
    t=np.arange(4.)
    positions=np.column_stack((np.full(4,7089837.),t*7500,np.zeros(4)))
    orbit=Orbit(t,positions,np.tile([0,7500,0],(4,1)))
    a=NominalRollAttitude(orbit,reference_angle_deg=30,reference_height_m=711700,
                         sensitivity_deg_per_m=0,source='declared roll law')
    matrix,valid=a.interpolate(np.array([0.]))
    assert valid[0]
    np.testing.assert_allclose(matrix[0,:,2],[-np.cos(np.pi/6),0,-.5],atol=1e-12)
    assert not a.metadata['measured_attitude']
    assert np.linalg.det(matrix[0])==pytest.approx(1.)


def test_steering_codes_are_not_angles():
    table=BeamSteeringTable([3,501,1000],[-1,0,1],source='actual command-map fixture',valid_from=0,valid_to=100)
    angles,valid=table.lookup([3,4,501,1000],[50,50,101,50])
    np.testing.assert_array_equal(valid,[True,False,False,True])
    np.testing.assert_allclose(angles[[0,3]],[-1,1])


def test_illumination_voltage_R4_and_reference_R3_are_distinct():
    q=[0,0,0,1]
    a=AttitudeSeries([0,100],[q,q],source='fixed attitude',max_gap_seconds=101)
    ant=AntennaIllumination(beam(),a,[49,50],[[0,0,0],[0,0,0]],
            steering_angles_deg=[0,0],steering_source='explicit zero commands',reference_range_m=1000)
    sample=ant.evaluate(slice(None),np.array([[0,0,1000],[0,0,2000],[0,0,-1000]]))
    assert sample.response[0,1]/sample.response[0,0]==pytest.approx(.25)
    assert sample.reference_input_power[0,1]/sample.reference_input_power[0,0]==pytest.approx(.125)
    assert not sample.valid[:,2].any()
    np.testing.assert_allclose(sample.reference_input_power[:,0],4.)


def test_illumination_budget_and_cancellation():
    q=[0,0,0,1]
    a=AttitudeSeries([0,100],[q,q],source='fixed',max_gap_seconds=101)
    ant=AntennaIllumination(beam(),a,[49,50],np.zeros((2,3)),steering_angles_deg=[0,0],
            steering_source='explicit commands',maximum_evaluations=2)
    with pytest.raises(ProcessingError,match='Reduce'):
        ant.evaluate(slice(None),np.ones((2,3)))
    ant.cancelled=lambda:True
    with pytest.raises(ProcessingError):
        ant.evaluate(slice(None),np.ones((1,3)))


def test_range_metrics_match_independent_full_linear_correlations():
    p=np.array([1+2j,2-.5j,-1+.2j,.7-1.3j,1.1+.4j])
    fs=13e6
    metric=range_response_metrics(p,fs)
    energy=np.vdot(p,p).real
    corr=np.correlate(p,p,'full')/energy
    reference=np.exp(1j*np.angle(p))/abs(p)
    refcorr=np.correlate(p,reference,'full')/np.linalg.norm(reference)
    spacing=299792458/(2*fs)
    assert metric.matched_area_m==pytest.approx(np.sum(abs(corr)**2)*spacing,rel=1e-14)
    assert metric.reference_area_m==pytest.approx(np.sum(abs(refcorr)**2)*spacing,rel=1e-14)
    assert abs(metric.reference_area_m-metric.replica_energy*metric.matched_area_m)>1
    with pytest.raises(ProcessingError,match='zero'):
        range_response_metrics(np.array([1,0,1],complex),fs)


def test_complex_covariance_orientation_matches_dense_raw_operator():
    rng=np.random.default_rng(9017)
    p=rng.normal(size=19)+1j*rng.normal(size=19)
    b=rng.normal(size=8)+1j*rng.normal(size=8)
    raw_operator=np.zeros(len(p)+len(b)-1,complex)
    for index,coefficient in enumerate(b):
        raw_operator[index:index+len(p)]+=coefficient*np.conj(p)/np.vdot(p,p).real
    expected=np.vdot(raw_operator,raw_operator).real
    covariance=replica_noise_covariance(p,4)
    actual=interpolation_noise_energy(b,covariance)
    assert actual==pytest.approx(expected,rel=2e-14)
    wrong=covariance.copy();wrong[1:]=np.conj(wrong[1:])
    assert abs(interpolation_noise_energy(b,wrong)-expected)>.01*expected


def test_noise_normalization_has_unit_input_coefficient_energy():
    raw_energy=np.array([2.,8.])
    denominator=np.array([4.,12.])
    diagnostic,valid=noise_normalized_backprojection([3+4j,1j],denominator,raw_energy)
    np.testing.assert_allclose(diagnostic,np.array([3+4j,1j])*denominator/np.sqrt(raw_energy))
    assert valid.all()


def test_aap_integral_in_direction_cosine_and_explicit_coverage():
    p=BeamPattern([-20,0,20],[1,1,1],[-20,0,20],[0,0,0],source='constant measured-test pattern',
                  valid_from=0,valid_to=100,swath='IW1',polarization='VV',platform='S1A')
    assert azimuth_power_integral(p)==pytest.approx(2*np.sin(np.deg2rad(20)),rel=1e-12)
    assert azimuth_power_integral(p,direction_cosine_bounds=(-.1,.2))==pytest.approx(.3,rel=1e-12)
    with pytest.raises(ProcessingError,match='complete reference PRF'):
        azimuth_power_integral(p,direction_cosine_bounds=(-.9,.9))


def test_aux_pp1_gain_is_amplitude_and_order_is_HH_HV_VV_VH(tmp_path):
    m,ant,point,metrics=model(tmp_path)
    assert m.processing_gain==5
    expected=2/(5**2*metrics[0].reference_area_m*ant.reference_range_m*m.antenna_integral)
    assert m.rcs_gain==pytest.approx(expected)
    assert m.metadata['processing']['rrf_spectrum_annotation']=='ExtendedTapered'
    assert not m.metadata['absolute_backscatter_units']
    json.dumps(m.metadata,allow_nan=False)


def reference_identity(m, ant):
    return dict(source='SYNTHETIC independent calibration observations',platform='S1A',swath='IW1',
        polarization='VV',product_id='IW_SLC__1',valid_from=0.,valid_to=100.,
        reference_range_m=m.config.reference_range_m,antenna_lut_sha256=ant.pattern.metadata['lut_sha256'])


def test_extended_reference_is_required_by_default_and_estimate_is_explicit(tmp_path):
    m,ant,point,metrics=model(tmp_path)
    with pytest.raises(ProcessingError,match='RADIOMETRY_REFERENCE_REQUIRED'):
        build_aux_radiometry(replace(m.config,require_absolute_scale=True),ant,metrics,m.positions,m.velocities,
                            carrier_frequency_hz=5.405e9)
    assert m.metadata['radiometric_status']=='relative_model_estimate'
    assert m.metadata['unresolved_reference_spectrum']
    source=Path(m.config.aux_pp1)
    source.write_text(source.read_text().replace('ExtendedTapered','Unextended'))
    exact=build_aux_radiometry(replace(m.config,require_absolute_scale=True),ant,metrics,m.positions,m.velocities,
                              carrier_frequency_hz=5.405e9)
    assert exact.metadata['absolute_backscatter_units']
    assert not exact.metadata['scientific_acceptance']


def test_explicit_reference_filter_changes_normalization_by_its_actual_response(tmp_path):
    m,ant,point,metrics=model(tmp_path)
    p=np.exp(1j*np.pi*.16*np.arange(33)**2)
    # A supplied independent reference operator, deliberately not the guessed
    # unextended inverse-amplitude template. This is a synthetic profile only.
    h=(.5+.5*np.cos(np.linspace(-np.pi,np.pi,41)))*np.exp(.07j*np.arange(41)**2)
    h/=np.linalg.norm(h)
    path=tmp_path/'SYNTHETIC_reference_filter.npz'
    np.savez(path,**reference_identity(m,ant),rrf_spectrum='ExtendedTapered',
        filter_convention='correlation_template_unit_energy',replica_samples=p,replica_offsets=[0,len(p)],
        reference_samples=h,reference_offsets=[0,len(h)],sample_rate_hz=[20e6])
    config=replace(m.config,reference_filter_file=path,require_absolute_scale=True)
    exact=build_aux_radiometry(config,ant,metrics,m.positions,m.velocities,carrier_frequency_hz=5.405e9)
    expected=np.sum(np.abs(np.correlate(p,h,'full'))**2)*299792458/(2*20e6)
    assert exact.reference_area[0]==pytest.approx(expected,rel=2e-14)
    assert exact.rcs_gain==pytest.approx(2/(25*expected*ant.reference_range_m*exact.antenna_integral))
    assert exact.metadata['absolute_backscatter_units'] and exact.metadata['radiometric_status']=='absolute_reference_operator'
    assert path.resolve() in exact.input_paths
    assert not exact.metadata['scientific_acceptance']


def test_reference_filter_uses_sample_rate_identity_and_never_normalizes_arbitrary_filter(tmp_path):
    p=np.array([1.,1j,-1.,-1j])
    with pytest.raises(ProcessingError,match='RADIOMETRY_REFERENCE_FILTER'):
        range_response_metrics(p,20e6,reference_template=p)
    zeros=np.array([1.,0.,1j,0.])
    metric=range_response_metrics(zeros,20e6,require_reference=False)
    assert metric.matched_area_m>0 and metric.reference_area_m is None
    supplied=range_response_metrics(zeros,20e6,reference_template=p/2)
    assert supplied.reference_area_m>0


def target_scale_fixture(tmp_path,m,ant,metrics):
    hashes=sorted({r.replica_sha256 for r in metrics})
    gains={key:3.+2*i for i,key in enumerate(hashes)}
    digest=np.repeat(hashes,2)
    rcs=np.tile([2.,7.],len(hashes));noise=np.full(len(digest),.25)
    power=rcs*np.array([gains[k] for k in digest])+noise
    data=dict(**reference_identity(m,ant),normalization_convention='antenna_range_corrected_point_normalized_backprojection',
        replica_sha256=digest,measured_peak_power=power,known_rcs_m2=rcs,noise_power=noise,
        target_id=np.array(['SYNTHETIC_target_'+str(i) for i in range(len(digest))]),
        reference_product_sha256=np.array(['a'*64]*len(digest)))
    path=tmp_path/'SYNTHETIC_known_targets.npz';np.savez(path,**data)
    return path,gains,data


def test_independent_known_RCS_closes_variable_replica_absolute_scale(tmp_path):
    m,ant,point,metrics=model(tmp_path,variable_replica=True)
    path,gains,_=target_scale_fixture(tmp_path,m,ant,metrics)
    calibrated=build_aux_radiometry(replace(m.config,absolute_scale_file=path,require_absolute_scale=True),
        ant,metrics,m.positions,m.velocities,carrier_frequency_hz=5.405e9)
    h=ant.evaluate(slice(None),point[None,:]).response[:,0].astype(complex)
    g=np.array([gains[r.replica_sha256] for r in metrics])
    power=np.abs(h)**2;den=power.sum()
    known_rcs=8.
    # Independent coherent forward model of an isolated target under unequal
    # physical per-waveform gains, followed by the actual LS denominator.
    slc=np.sqrt(known_rcs)*np.sum(power*np.sqrt(g))/den
    sample=calibrated.evaluate(slice(None),point[None,:])
    area=np.sum(power*sample.psf_area_weight[:,0])
    coherent=np.sum(power*sample.rcs_amplitude_gain[:,0])
    result=calibrated.calibrate(np.array([slc+0j]),[True],point[None,:],[35.],[den],[area],
                                rcs_gain_numerator=[coherent])
    assert result['rcs_valid'][0] and result['rcs'][0]==pytest.approx(known_rcs,rel=2e-12)
    assert result['metadata']['absolute_backscatter_units']
    assert result['metadata']['radiometric_status']=='absolute_known_targets'
    assert calibrated.antenna_integral is None
    json.dumps(result['metadata'],allow_nan=False)


@pytest.mark.parametrize('field,value',[('platform','S1B'),('antenna_lut_sha256','b'*64),
    ('reference_range_m',1.),('valid_to',20.),('normalization_convention','unknown')])
def test_known_target_reference_identity_is_bound_to_actual_operator(tmp_path,field,value):
    m,ant,point,metrics=model(tmp_path)
    path,_,data=target_scale_fixture(tmp_path,m,ant,metrics)
    data[field]=value;np.savez(path,**data)
    with pytest.raises(ProcessingError,match='RADIOMETRY_REFERENCE_'):
        build_aux_radiometry(replace(m.config,absolute_scale_file=path,require_absolute_scale=True),
                            ant,metrics,m.positions,m.velocities,carrier_frequency_hz=5.405e9)


def test_parseval_area_matches_independent_numerical_azimuth_PSF(tmp_path):
    m,ant,point,metrics=model(tmp_path,count=65)
    points=point[None,:]
    den,numerator,coherent,sample,radio=accumulate(m,ant,points)
    assert radio.valid.all()
    aperture=np.abs(sample.response[:,0].astype(complex))**2
    aperture/=aperture.sum()
    # Independent antenna-independent geometric spatial frequency on east axis.
    los=(point-m.positions)/np.linalg.norm(point-m.positions,axis=1)[:,None]
    freq=2/m.wavelength*los[:,1]
    delta=np.mean(abs(np.diff(freq)))
    period=1/delta
    x=(np.arange(8192)/8192-.5)*period
    psf=np.sum(aperture[:,None]*np.exp(2j*np.pi*freq[:,None]*x[None,:]),axis=0)
    direct_area=float(np.mean(abs(psf)**2)*period*metrics[0].matched_area_m)
    assert numerator[0]/den[0]**2==pytest.approx(direct_area,rel=2e-5)


def test_known_RCS_power_and_beta_sigma_gamma_conversion(tmp_path):
    m,ant,point,_=model(tmp_path)
    den,area,gain,_,_=accumulate(m,ant,point[None,:])
    rcs=37.5
    signal=np.array([np.sqrt(m.rcs_gain*rcs)*np.exp(.71j)])
    result=m.calibrate(signal,[True],point[None,:],[35.],den,area,rcs_gain_numerator=gain)
    assert result['rcs'][0]==pytest.approx(rcs)
    assert result['beta0'][0]==pytest.approx(rcs/(area[0]/den[0]**2))
    assert result['sigma0'][0]==pytest.approx(result['beta0'][0]*np.sin(np.deg2rad(35)))
    assert result['gamma0'][0]==pytest.approx(result['sigma0'][0]/np.cos(np.deg2rad(35)))
    assert result['valid'][0] and result['rcs_valid'][0]


def test_variable_replica_coherent_RCS_gain_and_partition_invariance(tmp_path):
    m,ant,point,_=model(tmp_path,variable_replica=True)
    den,area,gain,sample,radio=accumulate(m,ant,point[None,:])
    assert not m.constant_point_gain
    known=19.
    signal=np.array([np.sqrt(m.rcs_gain*known)*gain[0]/den[0]])
    result=m.calibrate(signal,[True],point[None,:],[35.],den,area,rcs_gain_numerator=gain)
    assert result['rcs'][0]==pytest.approx(known)
    assert result['rcs_valid'][0]
    block=m.evaluate(slice(20,40),point[None,:],antenna_sample=ant.evaluate(slice(20,40),point[None,:]))
    np.testing.assert_allclose(block.psf_area_weight,radio.psf_area_weight[20:40],rtol=1e-14)
    np.testing.assert_allclose(block.rcs_amplitude_gain,radio.rcs_amplitude_gain[20:40])


def test_bad_geometry_no_data_and_negative_noise_estimate_are_explicit(tmp_path):
    m,ant,point,_=model(tmp_path)
    den,area,gain,_,_=accumulate(m,ant,point[None,:])
    result=m.calibrate(np.array([0j]),[True],point[None,:],[35.],den,area,
                       thermal_noise_power=np.array([1.]),rcs_gain_numerator=gain)
    assert result['beta0'][0]<0 and result['valid'][0]
    assert result['metadata']['thermal_noise_removed']
    invalid=m.calibrate(np.array([1j]),[True],point[None,:],[90.],den,area)
    assert not invalid['valid'][0] and np.isnan(invalid['beta0'][0])
    bad=m.evaluate(slice(None),np.array([[np.nan,0,0]]))
    assert not bad.valid.any()


def test_reference_target_fit_and_PSF_boundary_check():
    r=calibration_from_reference_targets([8,15,29],[2,4,8],noise_power=1,source='independent measured targets')
    assert r['gain_dn2_per_m2']==pytest.approx(3.5)
    y,x=np.mgrid[-25:26,-25:26]
    h=np.exp(-(x*x+y*y)/20)
    result=sampled_psf_area(h,1.,normalization_at_target=1.,maximum_boundary_power_fraction=1e-8)
    assert result['area_m2']==pytest.approx(10*np.pi,rel=1e-8)
    with pytest.raises(ProcessingError,match='boundary'):
        sampled_psf_area(np.ones((5,5)),1,normalization_at_target=1,maximum_boundary_power_fraction=.01)

