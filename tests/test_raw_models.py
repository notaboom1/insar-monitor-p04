"""SYNTHETIC physical inputs through the file-backed calibrated RAW API."""
from dataclasses import replace
import json
from pathlib import Path
import xml.etree.ElementTree as E

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from isce2_s1.errors import ProcessingError
from isce2_s1.focus import FocusConfig, focus_raw
from isce2_s1.raw import RawSelection, iter_raw_packets
from isce2_s1.raw_models import AntennaConfig
from isce2_s1.radiometry import AuxRadiometricConfig
from tests.raw_calibration_fixture import make_calibration_case, _put
from tests.test_raw_focus_integration import ORIGIN, POINT, serialize


def models_fixture(tmp_path):
    f=make_calibration_case(tmp_path)
    ins,pp1=f['config'].aux_ins,f['config'].aux_pp1
    tree=E.parse(ins);sw=tree.getroot().find('swathParamsList/swathParams')
    radar=E.SubElement(sw,'radarParams');_put(radar,'azimuthSteeringRate',1.7)
    tree.write(ins)
    tree=E.parse(pp1);product=tree.getroot().find('productList/product')
    slc=E.SubElement(product,'slcProcParams');_put(slc,'rrfSpectrum','ExtendedTapered')
    rows=E.SubElement(slc,'swathParamsList',count='1');row=E.SubElement(rows,'swathParams')
    _put(row,'swath','IW1');_put(row,'gain','1 1 1 1',count='4');tree.write(pp1)
    root=E.Element('auxiliaryCalibration');rows=E.SubElement(root,'calibrationParamsList',count='1')
    row=E.SubElement(rows,'calibrationParams');_put(row,'swath','IW1');_put(row,'polarisation','VV')
    eap=E.SubElement(row,'elevationAntennaPattern');_put(eap,'elevationAngleIncrement',1)
    iq=1.3**2*np.exp(.4j)
    _put(eap,'values',' '.join(map(str,[iq.real,iq.imag]*3)),count='3')
    for tag in ('azimuthAntennaPattern','azimuthAntennaElementPattern'):
        beam=E.SubElement(row,tag);_put(beam,'azimuthAngleIncrement',1);_put(beam,'values','0 0 0',count='3')
    _put(row,'absoluteCalibrationConstant',1)
    cal=tmp_path/'SYNTHETIC-aux-cal.xml';E.ElementTree(root).write(cal)
    t=np.array([ORIGIN-.2,ORIGIN+.2]);positions,_=f['case']['orbit'].interpolate(t)
    # Physical antenna: azimuth along-track, boresight exactly at the target.
    z=POINT-positions;z/=np.linalg.norm(z,axis=1)[:,None]
    along=np.broadcast_to([0.,1.,0.],z.shape).copy();along-=np.sum(along*z,axis=1)[:,None]*z
    along/=np.linalg.norm(along,axis=1)[:,None];y=np.cross(z,along)
    quaternions=Rotation.from_matrix(np.stack((along,y,z),axis=-1)).as_quat()
    attitude=tmp_path/'SYNTHETIC_attitude.npz'
    np.savez(attitude,times=t,quaternions=quaternions,frame='antenna_to_ecef',quaternion_order='xyzw',
             source='independent synthetic pointing geometry',max_gap_seconds=1.)
    steering=tmp_path/'SYNTHETIC_steering.npz'
    np.savez(steering,addresses=np.array([0]),angles_deg=np.array([0.]),
             valid_from=ORIGIN-1,valid_to=ORIGIN+1,source='synthetic verified beam code table')
    reference=float(np.linalg.norm(POINT-positions[0]))
    config=AntennaConfig(cal,ins,'IW1','VV',ORIGIN-1,ORIGIN+1,attitude_file=attitude,
                         steering_file=steering,reference_range_m=reference)
    return f,config,AuxRadiometricConfig(pp1,'IW_SLC__1',reference,require_absolute_scale=False)


def focus_physical_case(tmp_path, *, absolute_scale=False):
    f,antenna,radiometry=models_fixture(tmp_path);case=f['case']
    # Forward-model the physical antenna voltage into independently generated
    # encoded echoes. Calibration packets remain unchanged.
    tx=case['expected_times'];positions,_=case['orbit'].interpolate(tx)
    h=1.3*np.exp(.4j)*(antenna.reference_range_m/np.linalg.norm(POINT-positions,axis=1))**2
    packets=list(iter_raw_packets(case['path'],platform='S1A',selection=RawSelection(signal_type=None)))
    source=case['path'].read_bytes();new=[]
    for packet in packets:
        gain=1. if packet.index<case['rank'] else h[packet.index-case['rank']]
        new.append(serialize(source[packet.offset:packet.offset+68],packet.samples*gain))
    case['path'].write_bytes(b''.join(new))
    if absolute_scale:
        import hashlib
        from isce2_s1.raw_calibration import build_internal_calibration
        from isce2_s1.antenna import BeamPattern
        plan=build_internal_calibration(f['raw_paths'],platform='S1A',selected_pulses=f['pulses'],config=f['config'])
        assert len(plan.replicas)==1
        digest=hashlib.sha256(np.asarray(plan.replicas[0],np.complex128).tobytes()).hexdigest()
        pattern=BeamPattern.from_aux_cal(antenna.aux_cal,swath='IW1',polarization='VV',platform='S1A',
                                        valid_from=antenna.valid_from,valid_to=antenna.valid_to)
        # Independent SYNTHETIC calibration observations establish G=225DN²/m².
        # The target simulated above then has known RCS=150²/225=100m².
        # Candidate outputs are never used to derive these reference powers.
        rcs=np.array([25.,36.,64.]);power=225.*rcs
        reference=tmp_path/'SYNTHETIC_independent_target_powers.npy';np.save(reference,power)
        reference_hash=hashlib.sha256(reference.read_bytes()).hexdigest()
        scale=tmp_path/'SYNTHETIC_absolute_scale.npz'
        np.savez(scale,source='SYNTHETIC independent known-RCS calibration; prescribed receiver power gain225',
            platform='S1A',swath='IW1',polarization='VV',product_id='IW_SLC__1',
            valid_from=antenna.valid_from,valid_to=antenna.valid_to,reference_range_m=antenna.reference_range_m,
            antenna_lut_sha256=pattern.metadata['lut_sha256'],
            normalization_convention='antenna_range_corrected_point_normalized_backprojection',
            replica_sha256=np.array([digest]*3),measured_peak_power=power,known_rcs_m2=rcs,noise_power=np.zeros(3),
            target_id=np.array(['SYNTHETIC_A','SYNTHETIC_B','SYNTHETIC_C']),
            reference_product_sha256=np.array([reference_hash]*3))
        radiometry=replace(radiometry,absolute_scale_file=scale,require_absolute_scale=True)
    output=tmp_path/'focused'
    result=focus_raw(case['path'],case['orbit'],case['dem'],output,platform='S1A',
        latitudes=[-4.01,-4.,-3.99],longitudes=[-.01,0.,.01],selection=RawSelection(swath_number=2),
        config=FocusConfig(point_tile=4,pulse_tile=7,minimum_pulses=20),
        internal_calibration=f['config'],calibration_raw_paths=f['raw_paths'],antenna=antenna,radiometry=radiometry)
    return f,antenna,radiometry,output,result


def test_calibrated_focus_emits_antenna_and_explicit_radiometric_model_products(tmp_path):
    f,antenna,radiometry,output,result=focus_physical_case(tmp_path);case=f['case']
    slc=np.load(output/'slc.npy');ratio=slc[1,1]/case['amplitude']
    assert abs(abs(ratio)-1)<.015 and abs(np.angle(ratio))<.01
    assert result['antenna_illumination']['applied'] and result['radiometric_calibration']['applied']
    assert not result['radiometric_calibration']['absolute_backscatter_units']
    assert result['scientific_acceptance'] is False
    assert np.load(output/'radiometry_valid.npy')[1,1]
    assert np.load(output/'rcs_valid.npy')[1,1]
    incidence=np.deg2rad(np.load(output/'incidenceAngle.npy'))
    beta,sigma,gamma=[np.load(output/(name+'.npy')) for name in ('beta0','sigma0','gamma0')]
    np.testing.assert_allclose(sigma,beta*np.sin(incidence),equal_nan=True)
    np.testing.assert_allclose(gamma,beta*np.tan(incidence),equal_nan=True)
    assert beta[1,1]>0
    assert np.load(output/'rcs_gain_numerator.npy')[1,1]>0
    replicas=result['calibration']['replica_artifacts']
    assert replicas and replicas[0]['path'] in result['artifacts']
    assert np.load(output/replicas[0]['path']).ndim==2
    input_names={Path(record['path']).name for record in result['inputs']}
    assert Path(antenna.aux_cal).name in input_names and Path(antenna.attitude_file).name in input_names
    assert json.loads((output/'manifest.json').read_text())['status']=='COMPLETED'


def test_fullfocus_absolute_scale_uses_independent_known_rcs(tmp_path):
    _,_,_,output,record=focus_physical_case(tmp_path,absolute_scale=True)
    assert record['radiometric_calibration']['absolute_backscatter_units']
    assert record['scientific_acceptance'] is False
    assert np.load(output/'rcs_valid.npy')[1,1]
    assert abs(np.load(output/'rcs.npy')[1,1]/100.-1)<.03
    assert 'SYNTHETIC_absolute_scale.npz' in {Path(item['path']).name for item in record['inputs']}


def test_focus_closes_first_memmap_if_second_allocation_fails(tmp_path,monkeypatch):
    f,_,_=models_fixture(tmp_path);case=f['case'];opened=[]
    actual=np.lib.format.open_memmap
    def allocate(*args,**kwargs):
        if opened:raise OSError('Injected second allocation failure')
        result=actual(*args,**kwargs);opened.append(result);return result
    monkeypatch.setattr(np.lib.format,'open_memmap',allocate)
    with pytest.raises(OSError,match='second allocation'):
        focus_raw(case['path'],case['orbit'],case['dem'],tmp_path/'failed',platform='S1A',
            latitudes=[-4.01,-4.,-3.99],longitudes=[-.01,0.,.01],selection=RawSelection(swath_number=2))
    assert opened[0]._mmap.closed


def test_json_request_processes_file_backed_models_and_relative_paths(tmp_path,capsys):
    from dataclasses import asdict
    from isce2_s1.cli import main
    from tests.fixtures import make_eof
    f,antenna,radiometry=models_fixture(tmp_path);case=f['case']
    orbit=case['orbit']
    make_eof(tmp_path/'orbit.EOF',orbit=(orbit.times,orbit.positions,orbit.velocities))
    dem=case['dem']
    np.savez(tmp_path/'dem.npz',latitudes=dem.latitudes,longitudes=dem.longitudes,heights=dem.heights,
             height_reference='ELLIPSOIDAL_H')
    def relative(config):
        return {key:value.relative_to(tmp_path).as_posix() if isinstance(value,Path) else value for key,value in asdict(config).items()}
    request={'raw':case['path'].name,'orbit':'orbit.EOF','dem':'dem.npz','output':'cli-focused','platform':'S1A',
        'grid':{'west':-.01,'north':-3.99,'x_step':.01,'y_step':-.01,'width':3,'height':3},
        'selection':{'swath_number':2},'config':{'minimum_pulses':20,'point_tile':4,'pulse_tile':7},
        'internal_calibration':relative(f['config']),'calibration_raw_paths':[p.name for p in f['raw_paths']],
        'antenna':relative(antenna),'radiometry':relative(radiometry)}
    path=tmp_path/'request.json';path.write_text(json.dumps(request),encoding='utf8')
    assert main(['raw-focus',str(path)])==0
    result=json.loads(capsys.readouterr().out)
    assert result['status']=='COMPLETED' and result['radiometric_calibration']['applied']
    assert (tmp_path/'cli-focused'/'beta0.npy').is_file()


def test_steering_uses_actual_timeline_and_masks_gaps(tmp_path):
    f,configuration,_=models_fixture(tmp_path);times=f['case']['expected_times']
    positions,_=f['case']['orbit'].interpolate(times)
    timeline=tmp_path/'timeline.npz';mid=float(times[len(times)//2])
    np.savez(timeline,starts=[times[0]],stops=[mid],zero_crossings=[times[0]],source='synthetic acquisition timeline')
    model=replace(configuration,steering_model='nominal_timeline',steering_file=timeline).build(
        f['pulses'],times,positions,f['case']['orbit'],platform='S1A')
    supported=times<mid
    np.testing.assert_allclose(model.steering_angles_deg[supported],1.7*(times[supported]-times[0]))
    assert np.isnan(model.steering_angles_deg[~supported]).all()
    with pytest.raises(ProcessingError,match='ANTENNA_STEERING'):
        replace(configuration,steering_model='unsteered',steering_file=None).build(
            f['pulses'],times,positions,f['case']['orbit'],platform='S1A')


def test_channel_mismatch_and_model_budget_fail_before_focusing(tmp_path):
    f,configuration,_=models_fixture(tmp_path);times=f['case']['expected_times']
    positions,_=f['case']['orbit'].interpolate(times)
    with pytest.raises(ProcessingError,match='ANTENNA_IDENTITY'):
        replace(configuration,polarization='VH').build(f['pulses'],times,positions,f['case']['orbit'],platform='S1A')
    with pytest.raises(ProcessingError,match='RAW_MODEL_MEMORY'):
        replace(configuration,maximum_model_bytes=1024).build(f['pulses'],times,positions,f['case']['orbit'],platform='S1A')
