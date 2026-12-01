"""Measured I/Q, receiver-transient units and actual packet-byte binding."""
from dataclasses import replace
import json
import math
import xml.etree.ElementTree as E

import numpy as np
import pytest

from isce2_s1.errors import CancelledError, ProcessingError
from isce2_s1.raw import RawSelection, iter_raw_packets, iter_resolved_pulses
from isce2_s1.raw_preprocessing import prepare_raw_preprocessing, receiver_amplitude_correction
from tests.raw_calibration_fixture import make_calibration_case
from tests.test_raw_focus_integration import serialize, set_bits, FREF


def _flags(fixture, **values):
    tree=E.parse(fixture['config'].aux_pp1)
    for name,value in values.items():tree.find('.//'+name).text=str(value).lower()
    tree.write(fixture['config'].aux_pp1)


def _iq_case(tmp_path, *, rho=1.37, theta=.18, bias=13-9j):
    fixture=make_calibration_case(tmp_path)
    data=[]
    expected=[]
    for index,packet in enumerate(fixture['case']['packet_bytes']):
        if index<fixture['case']['rank']:
            data.append(packet)
            continue
        phase=2*np.pi*np.arange(1024)/1024+(index%4)*np.pi/2
        clean=160*np.exp(1j*phase)
        observed=clean.real+1j*(clean.imag*math.cos(theta)+clean.real*math.sin(theta))/rho+bias
        data.append(serialize(packet[:68],observed))
        expected.append(clean)
    fixture['case']['path'].write_bytes(b''.join(data))
    fixture['pulses']=list(iter_resolved_pulses(fixture['case']['path'],platform='S1A',selection=RawSelection(swath_number=2)))
    return fixture,expected


def test_original_aux_flags_enable_ordered_measured_iq_correction(tmp_path):
    fixture,expected=_iq_case(tmp_path)
    _flags(fixture,correctIQBiasFlag=True,correctIQGainImbalanceFlag=True,correctIQOrthogonalityFlag=True)
    plan=prepare_raw_preprocessing(fixture['case']['path'],platform='S1A',selected_pulses=fixture['pulses'],config=fixture['config'])
    assert len(plan.groups)==1
    group=plan.groups[0]
    assert group['mean_i']==pytest.approx(13,abs=1e-10)
    assert group['mean_q']==pytest.approx(-9,abs=1e-10)
    assert group['gain_ratio']==pytest.approx(1.37,abs=.001)
    assert group['quadrature_departure_radians']==pytest.approx(.18,abs=.001)
    assert group['bias_significant_i'] and group['bias_significant_q']
    decoded=list(iter_raw_packets(fixture['case']['path'],platform='S1A',selection=RawSelection(swath_number=2)))
    before=decoded[0].samples.copy()
    actual=plan.correct_samples(0,decoded[0].samples)
    assert actual.dtype==np.complex64
    # Independent 10-bit rounding is bounded by .5 per input channel; gain
    # and quadrature inversion increase its maximum vector error to <.94.
    np.testing.assert_allclose(actual,expected[0],atol=.95,rtol=0)
    assert abs(np.mean(actual))<1e-5
    assert np.std(actual.real)==pytest.approx(np.std(actual.imag),abs=.03)
    assert abs(np.mean(actual.real*actual.imag))<.05
    np.testing.assert_array_equal(decoded[0].samples,before)
    assert group['packets'][0]['packet_index']==fixture['pulses'][0].packet.index
    assert all(len(x['sha256'])==64 for x in group['packets'])
    json.dumps(plan.metadata,allow_nan=False)


def test_gain_and_orthogonality_flags_are_independently_respected(tmp_path):
    fixture,_=_iq_case(tmp_path)
    _flags(fixture,correctIQGainImbalanceFlag=True)
    plan=prepare_raw_preprocessing(fixture['case']['path'],platform='S1A',selected_pulses=fixture['pulses'],config=fixture['config'])
    packet=next(iter_raw_packets(fixture['case']['path'],platform='S1A',selection=RawSelection(swath_number=2)))
    actual=plan.correct_samples(0,packet.samples)
    np.testing.assert_array_equal(actual.real,packet.samples.real)
    np.testing.assert_allclose(actual.imag,packet.samples.imag*plan.groups[0]['gain_ratio'],rtol=2e-7)
    _flags(fixture,correctIQGainImbalanceFlag=False,correctIQOrthogonalityFlag=True)
    plan=prepare_raw_preprocessing(fixture['case']['path'],platform='S1A',selected_pulses=fixture['pulses'],config=fixture['config'])
    actual=plan.correct_samples(0,packet.samples)
    theta=plan.groups[0]['quadrature_departure_radians']
    expected=packet.samples.imag/math.cos(theta)-packet.samples.real*math.tan(theta)
    np.testing.assert_allclose(actual.imag,expected,rtol=2e-6,atol=2e-5)


def test_gv_curve_uses_microseconds_power_to_amplitude_and_chunk_origin():
    trend=[2.,.03,-.0001,1e-7,2e-10,1.,.002,.00001]
    overshoot=[1.2,.08,.17,.3,-.21]
    count=33
    actual=receiver_amplitude_correction(20e6,7e-6,count,trend,overshoot,first_sample=11)
    expected=[]
    for k in range(11,11+count):
        ts=k/20
        t=ts+7
        gv1=(2+.03*t-.0001*t*t+1e-7*t**3+2e-10*t**4)/(1+.002*t+.00001*t*t)
        gv2=1.2*math.exp(-.08*ts)*math.sin(.3*ts-.21)+.17
        expected.append(1/math.sqrt(10**(gv1/10)*10**(gv2/10)))
    np.testing.assert_allclose(actual,expected,rtol=2e-15)
    with pytest.raises(ProcessingError,match='RAW_RX_MODEL_SINGULAR'):
        receiver_amplitude_correction(1e6,0,4,[1,0,0,0,0,1,-1,0],[0]*5)
    with pytest.raises(ProcessingError,match='RAW_RX_TIMING'):
        receiver_amplitude_correction(1e6,-1e-9,4,trend,overshoot)


def test_actual_rx_header_current_tx_and_decimation_drive_model(tmp_path):
    fixture,_=_iq_case(tmp_path,rho=1,theta=0,bias=0)
    _flags(fixture,correctRxVariationFlag=True)
    tree=E.parse(fixture['config'].aux_ins)
    tree.find('.//gainTrendCoefficients').text='1 .005 0 0 0 1 0 0'
    tree.find('.//gainOvershootCoefficients').text='.3 .04 .1 .1 .2'
    tree.write(fixture['config'].aux_ins)
    # The final receiving packet transmits a different chirp. Its actual echo
    # still comes from the earlier TX and must not set the receiver recovery.
    packets=[]
    for p in iter_raw_packets(fixture['case']['path'],platform='S1A'):
        with fixture['case']['path'].open('rb') as stream:
            stream.seek(p.offset);packets.append(stream.read(p.length))
    head=bytearray(packets[-1][:68]);set_bits(head,46*8,24,1600)
    packets[-1]=bytes(head)+packets[-1][68:]
    fixture['case']['path'].write_bytes(b''.join(packets))
    pulses=list(iter_resolved_pulses(fixture['case']['path'],platform='S1A',selection=RawSelection(swath_number=2)))
    config=replace(fixture['config'],preprocessing_chunk_samples=37,statistics_maximum_lines=7)
    plan=prepare_raw_preprocessing(fixture['case']['path'],platform='S1A',selected_pulses=pulses,config=config)
    packet=list(iter_raw_packets(fixture['case']['path'],platform='S1A',selection=RawSelection(swath_number=2)))[-1]
    assert pulses[-1].transmit_packet.configuration.tx_pulse_length==800
    cfg=packet.configuration
    expected_delta=cfg.get_swst_sec()+cfg.get_delta_t_suppr_sec()-1600/FREF
    assert plan.delay_after_current_tx_seconds[-1]==pytest.approx(expected_delta,abs=1e-16)
    full=receiver_amplitude_correction(packet.sample_rate,expected_delta,1024,
        [1,.005,0,0,0,1,0,0],[.3,.04,.1,.1,.2])
    np.testing.assert_allclose(plan.correct_samples(len(pulses)-1,packet.samples),packet.samples*full,rtol=1e-7)
    assert plan.groups[0]['sampled_lines']==7


def test_preprocessing_admission_bounds_singular_statistics_and_byte_changes(tmp_path):
    fixture,_=_iq_case(tmp_path)
    args=dict(platform='S1A',selected_pulses=fixture['pulses'])
    with pytest.raises(CancelledError):
        prepare_raw_preprocessing(fixture['case']['path'],config=fixture['config'],cancelled=lambda:True,**args)
    with pytest.raises(ProcessingError,match='RAW_PREPROCESS_SUPPORT'):
        prepare_raw_preprocessing(fixture['case']['path'],config=replace(fixture['config'],statistics_minimum_samples=100_000),**args)
    with pytest.raises(ProcessingError,match='RAW_PREPROCESS_MEMORY'):
        prepare_raw_preprocessing(fixture['case']['path'],config=replace(fixture['config'],memory_limit_mb=1),**args)
    tree=E.parse(fixture['config'].aux_pp1);tree.find('.//inputMeanThreshold').text='1';tree.write(fixture['config'].aux_pp1)
    with pytest.raises(ProcessingError,match='RAW_PREPROCESS_QUALITY'):
        prepare_raw_preprocessing(fixture['case']['path'],config=fixture['config'],**args)
    tree.find('.//inputMeanThreshold').text='9e99';tree.write(fixture['config'].aux_pp1)
    raw=bytearray(fixture['case']['path'].read_bytes())
    raw[fixture['pulses'][0].packet.offset+20]^=1
    fixture['case']['path'].write_bytes(raw)
    with pytest.raises(ProcessingError,match='RAW_CAL_SOURCE_CHANGED'):
        prepare_raw_preprocessing(fixture['case']['path'],config=fixture['config'],**args)


def test_enabled_orthogonality_rejects_measured_collinear_channels(tmp_path):
    fixture,_=_iq_case(tmp_path,rho=1,theta=math.pi/2,bias=0)
    _flags(fixture,correctIQOrthogonalityFlag=True)
    with pytest.raises(ProcessingError,match='RAW_IQ_SINGULAR'):
        prepare_raw_preprocessing(fixture['case']['path'],platform='S1A',selected_pulses=fixture['pulses'],config=fixture['config'])
