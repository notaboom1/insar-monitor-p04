"""Encoded calibration and RAW preprocessing through the actual focuser.

Every radar packet and point target here is explicitly synthetic. The forward
point propagation, injected bias and receiver power law are independent of the
calibration and correction routines exercised below.
"""
import hashlib
import json
import math
from pathlib import Path
import xml.etree.ElementTree as E

import numpy as np

from isce2_s1.focus import FocusConfig, focus_raw
from isce2_s1.raw import RawSelection, iter_raw_packets
from tests.raw_calibration_fixture import make_calibration_case
from tests.test_raw_focus_integration import serialize


def test_encoded_calibration_preprocessing_to_physical_point_and_saved_evidence(tmp_path):
    f=make_calibration_case(tmp_path,attenuation_code=6)
    case=f['case']
    pp1=E.parse(f['config'].aux_pp1)
    for key in ('correctIQBiasFlag','correctRxVariationFlag'):
        pp1.find('.//'+key).text='true'
    pp1.write(f['config'].aux_pp1)
    ins=E.parse(f['config'].aux_ins)
    ins.find('.//gainTrendCoefficients').text='1.2 .002 0 0 0 1 0 0'
    ins.find('.//gainOvershootCoefficients').text='1.4 .15 .2 .25 .4'
    ins.write(f['config'].aux_ins)
    # Construct hardware distortion in forward order: receiver gain acts on
    # the echo, then ADC/digital bias is added. The inverse must remove bias
    # first and apply the inverse *amplitude* of this declared power gain.
    source=case['path'].read_bytes()
    stream=[]
    observed_means=[]
    for packet in iter_raw_packets(case['path'],platform='S1A'):
        if packet.index<case['rank']:
            stream.append(source[packet.offset:packet.offset+packet.length])
            continue
        cfg=packet.configuration
        delta_us=1e6*(cfg.get_swst_sec()+cfg.get_delta_t_suppr_sec()-cfg.get_tx_pulse_length_sec())
        factors=[]
        for j in range(packet.sample_count):
            ts=j*1e6/packet.sample_rate
            trend_db=1.2+.002*(ts+delta_us)
            overshoot_db=1.4*math.exp(-.15*ts)*math.sin(.25*ts+.4)+.2
            factors.append(math.sqrt(10**(trend_db/10)*10**(overshoot_db/10)))
        values=packet.samples*np.array(factors)+(8-11j)
        observed_means.append(np.mean(np.rint(values.real))+1j*np.mean(np.rint(values.imag)))
        stream.append(serialize(source[packet.offset:packet.offset+68],values))
    case['path'].write_bytes(b''.join(stream))
    out=tmp_path/'focused'
    record=focus_raw(case['path'],case['orbit'],case['dem'],out,platform='S1A',
        latitudes=[-4.01,-4.,-3.99],longitudes=[-.01,0.,.01],
        selection=RawSelection(swath_number=2),
        config=FocusConfig(point_tile=4,pulse_tile=7,minimum_pulses=20),
        internal_calibration=f['config'],calibration_raw_paths=f['raw_paths'])
    assert record['status']=='COMPLETED' and record['scientific_acceptance'] is False
    slc=np.load(out/'slc.npy')
    ratio=slc[1,1]/case['amplitude']
    assert abs(abs(ratio)-1)<.015
    assert abs(np.angle(ratio))<.01
    assert np.argmax(abs(slc))==4
    plan=record['raw_preprocessing']
    assert plan['flags']['correctIQBiasFlag'] and plan['flags']['correctRxVariationFlag']
    # A coherent point also has a nonzero measured RAW mean. The estimator
    # must report the actual acquired statistics, not the injected offset.
    measured_mean=np.mean(observed_means)
    assert abs(plan['groups'][0]['mean_i']-measured_mean.real)<1e-10
    assert abs(plan['groups'][0]['mean_q']-measured_mean.imag)<1e-10
    assert plan['groups'][0]['gain_trend_coefficients']==[1.2,.002,0,0,0,1,0,0]
    calibration=record['calibration']
    assert calibration['method']=='automatic_internal_calibration'
    assert calibration['automatic_packet_extraction']
    gain=np.load(out/'calibration_gain.npy')[:,0]
    delay=np.load(out/'calibration_range_delay.npy')[:,0]
    np.testing.assert_allclose(gain,f['expected_gain'],rtol=.006,atol=.006)
    np.testing.assert_allclose(delay,-f['delay_seconds'],atol=.01/f['fs'])
    assert hashlib.sha256(gain.tobytes()).hexdigest()==calibration['pulse_array_sha256']['instrument_gain']
    assert hashlib.sha256(delay.tobytes()).hexdigest()==calibration['pulse_array_sha256']['range_delay_bias_seconds']
    assert len(calibration['replica_artifacts'])==1
    replica=calibration['replica_artifacts'][0]
    assert np.load(out/replica['valid']).all()
    assert np.load(out/replica['path']).dtype==np.complex64
    manifest=json.loads((out/'manifest.json').read_text())
    assert manifest['raw_preprocessing']['flags']==plan['flags']
    assert {Path(x['path']).name for x in manifest['inputs']} >= {
        case['path'].name,f['calibration_path'].name,Path(f['config'].aux_ins).name,Path(f['config'].aux_pp1).name}
    json.dumps(record,allow_nan=False)
