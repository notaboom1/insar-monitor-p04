"""Internal calibration equations and independently encoded packet flow."""
from dataclasses import replace
import json
import xml.etree.ElementTree as E

import numpy as np
import pytest

from isce2_s1.errors import CancelledError, ProcessingError
from isce2_s1.raw_auxiliary import PCCRule, load_calibration_auxiliary
from isce2_s1.raw_calibration import (
    build_internal_calibration, combine_calibration_pulses, reconstruct_replica,
    interpolate_complex_drift, _correlation, _validate_pg, _extract, InternalCalibrationConfig,
)
from tests.raw_calibration_fixture import make_calibration_case, write_auxiliary
from tests.test_raw_focus_integration import set_bits, serialize
from isce2_s1.raw import iter_raw_packets, RawSelection


def test_pcc2_order_average_and_isolation_have_the_physical_scaling():
    signal=np.array([2.+3j,7.-4j,-3.+6j])
    leakage=np.full(3,5.+2j)
    values=combine_calibration_pulses({'TxCal':[signal+leakage,-signal+leakage],
        'ApdnCal':[signal,signal*3]}, {'TxCal':PCCRule('TxCal',(1,2),'PCC2'),
        'ApdnCal':PCCRule('ApdnCal',(1,2),'Average')})
    np.testing.assert_allclose(values['TxCal'],signal)
    np.testing.assert_allclose(values['ApdnCal'],2*signal)
    isolated=combine_calibration_pulses({'TxCal':[signal+leakage], 'TxHCalIso':[leakage]},
        {'TxCal':PCCRule('TxCal',(1,),'Isolation Subtraction'),
         'TxHCalIso':PCCRule('TxHCalIso',(1,),'Isolation Subtraction')})
    np.testing.assert_array_equal(isolated['TxCal'],signal)
    hybrid=combine_calibration_pulses({'TxCal':[signal+leakage,-signal+leakage],
        'TxHCalIso':[2*leakage,np.zeros(3)]},
        {'TxCal':PCCRule('TxCal',(1,2),'PCC2 And Isolation Subtraction'),
         'TxHCalIso':PCCRule('TxHCalIso',(1,2),'PCC2')})
    np.testing.assert_allclose(hybrid['TxCal'],signal-leakage)


def test_rf_network_reconstruction_matches_independent_transfer_functions():
    n=64
    # Independent DFT path construction. Instrument response is Tx*Rx*TA;
    # known distribution paths cancel from their measured combinations.
    f=np.arange(n)
    tx=(1+.1*np.cos(2*np.pi*f/n))*np.exp(.2j*np.sin(2*np.pi*f/n))
    rx=(1+.05*np.sin(2*np.pi*f/n))*np.exp(-.12j*np.cos(2*np.pi*f/n))
    ta=np.full(n,.8+0.2j)
    epdn=np.full(n,1.3-.1j)
    apdn=(1.1+.03*np.cos(4*np.pi*f/n))*np.exp(.15j)
    measured={'TxCal':np.fft.ifft(tx*epdn),'RxCal':np.fft.ifft(rx*apdn),
        'TaCal':np.fft.ifft(ta),'EpdnCal':np.fft.ifft(epdn),'ApdnCal':np.fft.ifft(apdn)}
    actual,qc=reconstruct_replica(measured,sample_rate_hz=64.)
    np.testing.assert_allclose(actual,np.fft.ifft(tx*rx*ta),rtol=1e-13,atol=1e-14)
    assert qc['excluded_out_of_band_bins']==0
    measured['EpdnCal']=np.ones(n,dtype=complex)
    with pytest.raises(ProcessingError,match='RAW_CAL_SPECTRAL_NULL'):
        reconstruct_replica(measured,sample_rate_hz=64.)


def test_fractional_complex_correlation_preserves_phase():
    n=160
    t=np.arange(48)
    reference=np.exp(1j*(-1.2*t+.025*t*t))
    vector=np.zeros(n,complex);vector[:len(t)]=reference
    shifted=np.fft.ifft(np.fft.fft(vector)*np.exp(-2j*np.pi*np.fft.fftfreq(n)*19.375))*(1.3*np.exp(.73j))
    lag,peak,_,_=_correlation(shifted,reference,32)
    assert abs(lag-19.375)<.015
    assert abs(np.angle(peak)-.73)<.002
    assert abs(abs(peak)/(48*1.3)-1)<.003


def test_current_aux_threshold_units_override_stale_xsd_comments():
    # Original S1A AUX_PP1 V20190228T092500 G20250515T131849, IW_SLC__1.
    # Data XML SHA256:35ef1978fa1bc48b7dd30efa79af9ce419556927c064a135150771fe84ebe353.
    # These are actual published values, retained only as a units regression.
    thresholds={'maxPgAmpStdFraction':1_000_000.,'maxPgPhaseStdFraction':1_000_000.,
                'maxPgAmpError':1_000_000.,'maxPgPhaseError':6.28}
    values=np.array([np.exp(.3j),np.exp(-.3j)])
    accepted,_,_,amp_error,phase_error=_validate_pg(values,np.ones(2),thresholds)
    assert accepted.all()  # 0.3 radians must not become 17.19 degrees.
    np.testing.assert_allclose(phase_error,.3)
    thresholds={**thresholds,'maxPgAmpError':.2,'maxPgPhaseError':1.}
    accepted,_,_,amp_error,_=_validate_pg(np.array([1.15+0j,1.25+0j]),np.ones(2),thresholds)
    np.testing.assert_allclose(amp_error,[.15,.25])
    np.testing.assert_array_equal(accepted,[True,False])
    # The width gate is in original samples. An unchanged narrow-band chirp
    # may have zero percent broadening and still exceed a 1-sample limit.
    t=np.arange(80)
    chirp=np.exp(1j*(-.1*t+.001*t*t))
    packet=np.pad(chirp,(10,20))
    config=InternalCalibrationConfig('unused','unused','IW_SLC__1',0.)
    with pytest.raises(ProcessingError,match='RAW_CAL_REPLICA_QUALITY'):
        _extract(packet,chirp,1.,config,{'maxXCorrPulseIrw':1.,'maxXCorrPulsePslr':10.,'maxXCorrPulseIslr':10.},validate_shape=True)


def test_cartesian_complex_interpolation_and_extrapolation_gates():
    times=[0.,2.,6.];values=[1+0j,2+2j,3-1j]
    result,outside=interpolate_complex_drift(times,values,[1.,3.],maximum_gap_seconds=4)
    np.testing.assert_allclose(result,[1.5+1j,2.25+1.25j])
    assert not outside.any()
    with pytest.raises(ProcessingError,match='RAW_CAL_DRIFT_SUPPORT'):
        interpolate_complex_drift(times,values,[-.1],maximum_gap_seconds=4)
    with pytest.raises(ProcessingError,match='RAW_CAL_DRIFT_GAP'):
        interpolate_complex_drift(times,values,[3.],maximum_gap_seconds=3)
    actual,flags=interpolate_complex_drift(times,values,[-.2],maximum_gap_seconds=4,maximum_extrapolation_seconds=.2)
    assert flags[0] and actual[0]==pytest.approx(.9-.2j)
    with pytest.raises(ProcessingError,match='RAW_CAL_DRIFT_ZERO'):
        interpolate_complex_drift([0,1],[1,-1],[.5],maximum_gap_seconds=2)


@pytest.mark.parametrize('cross_pol,transmit',[(False,'V'),(True,'V'),(False,'H'),(True,'H')])
def test_encoded_packets_original_aux_schema_to_measured_calibration(tmp_path,cross_pol,transmit):
    fixture=make_calibration_case(tmp_path,cross_pol=cross_pol,transmit=transmit)
    plan=build_internal_calibration(fixture['raw_paths'],platform='S1A',selected_pulses=fixture['pulses'],config=fixture['config'])
    assert plan.metadata['pg_source']=='Extracted'
    assert plan.metadata['replica_source']=='Extracted'
    assert plan.metadata['polarization']==transmit+('H' if transmit=='V' else 'V') if cross_pol else plan.metadata['polarization']==transmit*2
    assert len(plan.metadata['pg_records'])==2
    assert plan.metadata['absolute_backscatter_calibrated'] is False
    assert plan.metadata['scientific_acceptance'] is False
    np.testing.assert_allclose(plan.instrument_gain,fixture['expected_gain'],rtol=.006,atol=.006)
    np.testing.assert_allclose(plan.range_delay_bias_seconds,-fixture['delay_seconds'],atol=.01/fixture['fs'])
    template=plan.replica_for_pulse(0)
    assert template.dtype==np.complex64 and not template.flags.writeable
    assert np.mean(abs(template)**2)==pytest.approx(1,abs=1e-6)
    assert plan.instrument_gain.dtype==np.complex64 and plan.range_delay_bias_seconds.dtype==np.float64
    assert np.all(plan.quality==1)
    json.dumps(plan.metadata,allow_nan=False)
    packet_evidence=plan.metadata['pg_records'][0]['packets']
    assert all(len(x['sha256'])==64 and x['length']>68 for x in packet_evidence)


def test_measured_rx_attenuation_and_aux_nominal_are_explicit(tmp_path):
    fixture=make_calibration_case(tmp_path,attenuation_code=12,replica_source='Nominal')
    plan=build_internal_calibration(fixture['raw_paths'],platform='S1A',selected_pulses=fixture['pulses'],config=fixture['config'])
    np.testing.assert_allclose(plan.instrument_gain,fixture['expected_gain'],rtol=.006,atol=.006)
    assert np.all(plan.quality==5)
    assert plan.metadata['replica_source']=='Nominal'
    assert plan.metadata['quality_counts']['rx_attenuation_corrected']==len(fixture['pulses'])


def test_cross_pol_requires_real_co_pol_calibration_packets(tmp_path):
    fixture=make_calibration_case(tmp_path,cross_pol=True)
    keep=[]
    for data in fixture['calibration_packets']:
        channel=(data[21]&15)
        if channel==1:keep.append(data)
    fixture['calibration_path'].write_bytes(b''.join(keep))
    with pytest.raises(ProcessingError,match='RAW_CAL_SEQUENCE'):
        build_internal_calibration(fixture['raw_paths'],platform='S1A',selected_pulses=fixture['pulses'],config=fixture['config'])


def test_calibration_loss_mode_and_quality_fail_closed(tmp_path):
    fixture=make_calibration_case(tmp_path)
    args=dict(platform='S1A',selected_pulses=fixture['pulses'],config=fixture['config'])
    damaged=bytearray(fixture['calibration_packets'][0]);set_bits(damaged,62*8,2,2)
    fixture['calibration_path'].write_bytes(bytes(damaged)+b''.join(fixture['calibration_packets'][1:]))
    with pytest.raises(ProcessingError,match='RAW_CAL_PACKET_MODE'):
        build_internal_calibration(fixture['raw_paths'],**args)
    fixture['calibration_path'].write_bytes(b''.join(fixture['calibration_packets'][1:]))
    with pytest.raises(ProcessingError,match='RAW_CAL_TIMELINE'):
        build_internal_calibration(fixture['raw_paths'],**args)
    fixture['calibration_path'].write_bytes(b''.join(fixture['calibration_packets']))
    with pytest.raises(ProcessingError,match='RAW_CAL_AUXILIARY'):
        build_internal_calibration(fixture['raw_paths'],**{**args,'platform':'S1C'})
    root=E.parse(fixture['config'].aux_pp1)
    root.find('.//maxPgAmpError').text='0.00000001'
    root.write(fixture['config'].aux_pp1)
    with pytest.raises(ProcessingError,match='RAW_CAL_PG_QUALITY'):
        build_internal_calibration(fixture['raw_paths'],**args)


def test_bounds_cancellation_and_auxiliary_security(tmp_path):
    fixture=make_calibration_case(tmp_path)
    common=dict(platform='S1A',selected_pulses=fixture['pulses'])
    with pytest.raises(CancelledError):
        build_internal_calibration(fixture['raw_paths'],config=fixture['config'],cancelled=lambda:True,**common)
    with pytest.raises(ProcessingError,match='RAW_CAL_LIMIT'):
        build_internal_calibration(fixture['raw_paths'],config=replace(fixture['config'],maximum_calibration_packets=4),**common)
    with pytest.raises(ProcessingError,match='RAW_CAL_MEMORY'):
        build_internal_calibration(fixture['raw_paths'],config=replace(fixture['config'],memory_limit_mb=1),**common)
    fixture['config'].aux_ins.write_text('<!DOCTYPE x [<!ENTITY y "x">]><auxiliaryInstrument/>')
    with pytest.raises(ProcessingError,match='RAW_CAL_AUXILIARY'):
        build_internal_calibration(fixture['raw_paths'],config=fixture['config'],**common)


def test_original_aux_counts_duplicates_and_disabled_calibration(tmp_path):
    ins,pp1=write_auxiliary(tmp_path)
    args=dict(platform='S1A',product_id='IW_SLC__1')
    aux=load_calibration_auxiliary(ins,pp1,**args)
    assert aux.channels[('IW1','VV')].replica_rules['TxCal'].order==(4,3)
    assert aux.timelines[8]['swath_map'][2]=='IW1'
    r=E.parse(ins);r.find('.//replicaPccParamsList/pccParams/order').set('count','3');r.write(ins)
    with pytest.raises(ProcessingError,match='RAW_CAL_AUXILIARY'):
        load_calibration_auxiliary(ins,pp1,**args)
    ins,pp1=write_auxiliary(tmp_path)
    r=E.parse(pp1);r.find('.//performInternalCalibrationFlag').text='false';r.write(pp1)
    with pytest.raises(ProcessingError,match='RAW_CAL_DISABLED'):
        load_calibration_auxiliary(ins,pp1,**args)


def test_quantizer_saturation_and_unverified_azimuth_bias_remain_explicit(tmp_path):
    fixture=make_calibration_case(tmp_path)
    args=dict(platform='S1A',selected_pulses=fixture['pulses'],config=fixture['config'])
    source=fixture['calibration_path'].read_bytes()
    modified=[]
    for packet in iter_raw_packets(fixture['calibration_path'],platform='S1A',selection=RawSelection(signal_type=None)):
        values=packet.samples.copy()
        if packet.signal_type==8:
            values[0]=511+0j
        modified.append(serialize(source[packet.offset:packet.offset+68],values))
    fixture['calibration_path'].write_bytes(b''.join(modified))
    with pytest.raises(ProcessingError,match='RAW_CAL_SATURATION'):
        build_internal_calibration(fixture['raw_paths'],**args)
    fixture['calibration_path'].write_bytes(source)
    tree=E.parse(fixture['config'].aux_ins)
    tree.find('.//azimuthTimeBias').text='0.00001'
    tree.write(fixture['config'].aux_ins)
    plan=build_internal_calibration(fixture['raw_paths'],**args)
    assert np.all(plan.transmit_time_bias_seconds > 9e-6)
    with pytest.raises(ProcessingError,match='RAW_CAL_AZIMUTH_BIAS'):
        build_internal_calibration(fixture['raw_paths'],**{**args,'config':replace(fixture['config'],azimuth_time_bias_convention='reject_nonzero')})
