"""Independent analytic RAW packet streams through the real decoder and focuser.

These packets are SYNTHETIC physics/protocol fixtures, never provider scenes.
The test writer uses byte/bit offsets from S1-IF-ASD-PL-0007, not a monkeypatched
packet iterator. Propagation delay is solved independently in an inertial frame.
"""
from datetime import datetime, timezone
import json
import math
from pathlib import Path

import numpy as np
import pytest
from scipy.optimize import brentq

from isce2_s1.errors import CancelledError, ProcessingError
from isce2_s1.focus import FocusConfig, backproject, focus_raw
from isce2_s1.geometry import A, RegularDEM, llh_to_ecef
from isce2_s1.orbit import Orbit
from isce2_s1.raw import RawSelection, iter_raw_packets, iter_resolved_pulses


FREF = 37_534_722.24
C = 299_792_458.
OMEGA = 7.2921150e-5
GPS_EPOCH = datetime(1980, 1, 6, tzinfo=timezone.utc).timestamp()
ORIGIN = datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp()
FC = 5.405e9
LATCH_TO_TX = 1.439e-6
POINT = llh_to_ecef(-4., 0., 0.)


def set_bits(data, start, size, value):
    assert 0 <= int(value) < 2**size
    shift = len(data)*8-start-size
    bits = int.from_bytes(data, 'big')
    bits = (bits & ~((2**size-1) << shift)) | (int(value) << shift)
    data[:] = bits.to_bytes(len(data), 'big')


def packed_bypass(samples):
    """Independent sign/magnitude 10-bit IE/IO/QE/QO encoder, 16-bit padded."""
    result = []
    rounded = np.rint(np.asarray(samples).real)+1j*np.rint(np.asarray(samples).imag)
    for channel in (rounded.real[::2], rounded.real[1::2], rounded.imag[::2], rounded.imag[1::2]):
        integers = channel.astype(np.int16)
        assert np.max(np.abs(integers)) <= 511
        code = np.abs(integers).astype(np.uint16) | ((integers < 0).astype(np.uint16) << 9)
        bits = ((code[:, None] >> np.arange(9, -1, -1)) & 1).astype(np.uint8).reshape(-1)
        padded = np.pad(bits, (0, (-bits.size) % 16))
        result.append(np.packbits(padded, bitorder='big').tobytes())
    return b''.join(result)


def header(index, gps_latch, *, pri_count, pri_code, swst_code, rank=5,
           ramp_code=0x8000|400, start_code=1250, duration_code=800,
           decimation=10, signal=0, swath=2, swap=False, count=1024, take=1234):
    """Protocol offsets are octets from the start of the complete packet."""
    data = bytearray(68)
    coarse = math.floor(gps_latch)
    fine = math.floor((gps_latch-coarse)*65536)
    fields = [(4,1,1), (16,2,3), (18,14,index%16384),
        (6*8,32,coarse), (10*8,16,fine), (12*8,32,0x352ef853),
        (16*8,32,take), (20*8,8,8), (21*8+4,4,0),
        (29*8,32,index), (33*8,32,pri_count & 0xffffffff),
        (37*8+3,5,0), (38*8,8,31), (40*8,8,decimation),
        (42*8,16,ramp_code), (44*8,16,start_code), (46*8,24,duration_code),
        (49*8+3,5,rank), (50*8,24,pri_code), (53*8,24,swst_code),
        (56*8,24,2500), (59*8+1,3,6), (63*8,4,signal),
        (63*8+7,1,int(swap)), (64*8,8,swath), (65*8,16,count//2)]
    for field in fields:
        set_bits(data, *field)
    return data, GPS_EPOCH+coarse+(fine+.5)/65536-18.


def serialize(data, samples):
    payload = packed_bypass(samples)
    data = bytearray(data)
    set_bits(data, 32, 16, 62+len(payload)-1)
    return bytes(data)+payload


def state(time):
    return np.array([A+700000., 7500.*(time-ORIGIN), 0.])


def rotate(vector, angle):
    ca, sa = np.cos(angle), np.sin(angle)
    return np.array([ca*vector[0]-sa*vector[1], sa*vector[0]+ca*vector[1], vector[2]])


def inertial_delay(point, tx_time):
    """Independent root solution of both light paths in a common inertial frame."""
    slow = tx_time-ORIGIN
    transmit = rotate(state(tx_time), OMEGA*slow)
    bounce = lambda t: rotate(point, OMEGA*(slow+t))
    first = brentq(lambda t: C*t-np.linalg.norm(bounce(t)-transmit), 0., .02, xtol=1e-16)
    scatter = bounce(first)
    receive = lambda t: rotate(state(tx_time)+np.array([0.,7500.*t,0.]), OMEGA*(slow+t))
    return brentq(lambda t: C*(t-first)-np.linalg.norm(receive(t)-scatter), first, .04, xtol=1e-16)


def independent_chirp_parameters(ramp_code, start_code, duration_code):
    rate = (1. if ramp_code & 0x8000 else -1.)*(ramp_code & 0x7fff)*FREF**2/2**21
    start = rate/(4*FREF)+(1. if start_code & 0x8000 else -1.)*(start_code & 0x7fff)*FREF/2**14
    return rate, start, duration_code/FREF


def synthetic_stream(tmp_path, *, transitions=False, calibration=False, wrap=False):
    rank, selected, samples = 5, 33, 1024
    total = rank+selected
    pri = np.full(total, 37535, dtype=np.int64)
    if transitions:
        pri[20:] = 38000  # Change the actual PRI while echoes are in flight.
    latch = ORIGIN-GPS_EPOCH+18.-.017+np.r_[0., np.cumsum(pri[:-1]/FREF)]
    gains = ((1.25+.1*np.cos(np.arange(selected)))*np.exp(1j*np.linspace(-.4,.5,selected))
             if calibration else np.ones(selected, dtype=complex))
    biases = (np.linspace(-1.,1.,selected)/17_323_717.95692308 if calibration else np.zeros(selected))
    amplitude = 150.*np.exp(.63j)
    decoded_tags, headers, parameters, expected_times, expected_delays, expected_rates = [], [], [], [], [], []
    stream = []
    first_counter = 2**32-12 if wrap else 1000
    for i in range(total):
        changed = transitions and i >= 16
        ramp = 500 if changed else 0x8000|400
        start = 0x8000|1750 if changed else 1250
        duration = 900 if changed else 800
        decimation = 7 if transitions and i >= 22 else 10
        fs = 4*FREF*(1/6 if decimation == 7 else 3/26)
        span = math.fsum(pri[max(0,i-rank):i]/FREF)
        tx_time = decoded_tags[i-rank]+LATCH_TO_TX if i >= rank else ORIGIN
        delay = inertial_delay(POINT, tx_time)
        swst = max(1, round((delay-span-40/FREF-250.3/fs)*FREF)) if i >= rank else 20000
        head, tag = header(i,latch[i],pri_count=first_counter+i,pri_code=int(pri[i]),
            swst_code=swst,rank=rank,ramp_code=ramp,start_code=start,duration_code=duration,
            decimation=decimation,signal=0 if i>=rank else 1,swath=2 if i>=rank else 1,
            swap=changed,count=samples)
        headers.append(head)
        decoded_tags.append(tag)
        parameters.append((ramp,start,duration))
        data = np.zeros(samples, dtype=complex)
        if i >= rank:
            k = i-rank
            actual_start = span+swst/FREF+40/FREF+biases[k]
            tx_rate, tx_start, tx_duration = independent_chirp_parameters(*parameters[i-rank])
            fast = actual_start+np.arange(samples)/fs-delay
            inside = (fast >= 0.) & (fast < tx_duration)
            data[inside] = (gains[k]*amplitude*np.exp(-2j*np.pi*FC*delay)*
                np.exp(2j*np.pi*(tx_start*fast[inside]+.5*tx_rate*fast[inside]**2)))
            expected_times.append(tx_time)
            expected_delays.append(actual_start)
            expected_rates.append(fs)
        stream.append(serialize(head,data))
    path=tmp_path/'SYNTHETIC_physical_echo.dat'
    path.write_bytes(b''.join(stream))
    t=ORIGIN+np.linspace(-2.,2.,9)
    orbit=Orbit(t,np.stack([state(q) for q in t]),np.tile([0.,7500.,0.],(len(t),1)))
    dem=RegularDEM([-5.,-3.],[-1.,1.],np.zeros((2,2)))
    calibration_record = ({'instrument_gain':gains, 'range_delay_bias_seconds':biases,
        'provenance':'Explicit synthetic gain and fast-time bias for an analytic unit test'} if calibration else None)
    return dict(path=path,orbit=orbit,dem=dem,rank=rank,selected=selected,amplitude=amplitude,
        calibration=calibration_record,expected_times=np.asarray(expected_times),
        expected_delays=np.asarray(expected_delays),expected_rates=np.asarray(expected_rates),
        packet_bytes=stream,tx_parameters=parameters)


def focus_case(case, output, **kwargs):
    return focus_raw(case['path'],case['orbit'],case['dem'],output,platform='S1A',
        latitudes=[-4.01,-4.,-3.99],longitudes=[-.01,0.,.01],
        selection=RawSelection(swath_number=2),calibration=case['calibration'],
        config=FocusConfig(point_tile=4,pulse_tile=7,minimum_pulses=20),**kwargs)


@pytest.mark.parametrize('transitions,calibration', [(False,False),(True,False),(True,True)])
def test_real_packet_decoder_to_focus_preserves_simulated_phase_and_target(transitions,calibration,tmp_path):
    case=synthetic_stream(tmp_path,transitions=transitions,calibration=calibration)
    output=tmp_path/'focused'
    result=focus_case(case,output)
    assert result['status']=='COMPLETED' and result['scientific_acceptance'] is False
    slc=np.load(output/'slc.npy')
    valid=np.load(output/'valid.npy')
    assert valid[1,1]
    relative=slc[1,1]/case['amplitude']
    assert abs(np.angle(relative))<.01
    assert abs(abs(relative)-1.)<.015
    assert np.argmax(abs(slc))==4
    np.testing.assert_allclose(np.load(output/'pulse_transmit_time.npy'),case['expected_times'],atol=0.,rtol=0.)
    np.testing.assert_allclose(np.load(output/'pulse_delay_start.npy'),case['expected_delays'],atol=1e-15,rtol=0.)
    np.testing.assert_allclose(np.load(output/'pulse_sample_rate.npy'),case['expected_rates'],rtol=2e-15)
    np.testing.assert_array_equal(np.load(output/'transmit_packet_index.npy'),np.arange(case['selected']))
    assert result['timing']['latch_to_transmit_seconds']==1.439e-6
    assert result['calibration']['applied'] is calibration


def test_transmit_waveform_history_uses_other_swath_and_uint32_counter_wrap(tmp_path):
    case=synthetic_stream(tmp_path,transitions=True,wrap=True)
    resolved=list(iter_resolved_pulses(case['path'],platform='S1A',selection=RawSelection(swath_number=2)))
    assert resolved[0].transmit_packet.swath_number==1
    assert resolved[0].packet.swath_number==2
    assert len(resolved)==case['selected']
    for i,pulse in enumerate(resolved):
        assert pulse.transmit_packet.index==i
        assert pulse.packet.index==i+case['rank']
        assert pulse.transmit_packet.configuration.tx_ramp_rate==case['tx_parameters'][i][0]
    # At an update the present PRI times rank is demonstrably not the flight
    # span; the real per-PRI sum remains exact to the header clock resolution.
    changed=resolved[20-case['rank']]
    assert abs(changed.pri_span_seconds-changed.packet.configuration.rank*changed.packet.configuration.get_pri_sec())>1e-5


def test_missing_pri_history_is_rejected_instead_of_reusing_current_chirp(tmp_path):
    case=synthetic_stream(tmp_path)
    case['path'].write_bytes(b''.join(case['packet_bytes'][case['rank']:]))
    with pytest.raises(ProcessingError,match='RAW_PRI_HISTORY'):
        focus_case(case,tmp_path/'missing')
    manifest=json.loads((tmp_path/'missing/manifest.json').read_text())
    assert manifest['status']=='FAILED'
    assert not (tmp_path/'missing/run.lock').exists()


def test_ambiguous_counter_header_and_out_of_order_are_rejected(tmp_path):
    case=synthetic_stream(tmp_path)
    packets=case['packet_bytes']
    duplicate=bytearray(packets[2])
    set_bits(duplicate,42*8,16,0x8000|399)
    case['path'].write_bytes(b''.join(packets[:3]+[bytes(duplicate)]+packets[3:]))
    with pytest.raises(ProcessingError,match='RAW_PRI_AMBIGUOUS'):
        list(iter_resolved_pulses(case['path'],platform='S1A'))
    case['path'].write_bytes(b''.join(packets[:4]+[packets[2]]+packets[4:]))
    with pytest.raises(ProcessingError,match='RAW_PRI_ORDER'):
        list(iter_resolved_pulses(case['path'],platform='S1A'))


def test_counter_gaps_and_data_take_boundary_do_not_reuse_unrelated_history(tmp_path):
    case=synthetic_stream(tmp_path)
    packets=case['packet_bytes']
    case['path'].write_bytes(b''.join(packets[:3]+packets[4:]))
    with pytest.raises(ProcessingError,match='RAW_PRI_HISTORY'):
        list(iter_resolved_pulses(case['path'],platform='S1A'))
    changed=bytearray(packets[case['rank']])
    set_bits(changed,16*8,32,9876)
    case['path'].write_bytes(b''.join(packets[:case['rank']]+[bytes(changed)]))
    with pytest.raises(ProcessingError,match='RAW_PRI_HISTORY'):
        list(iter_resolved_pulses(case['path'],platform='S1A'))
    with pytest.raises(ProcessingError,match='RAW_INSTRUMENT_TIMING'):
        list(iter_resolved_pulses(case['path'],platform='S1C'))


def test_raw_calibration_failure_and_cancellation_close_intermediate_maps(tmp_path,monkeypatch):
    case=synthetic_stream(tmp_path)
    maps=[]
    original=np.lib.format.open_memmap
    def capture(*args,**kwargs):
        value=original(*args,**kwargs);maps.append(value);return value
    monkeypatch.setattr(np.lib.format,'open_memmap',capture)
    cancelled=False
    def progress(event):
        nonlocal cancelled
        if event['stage']=='raw_range_compression':cancelled=True
    with pytest.raises(CancelledError):
        focus_case(case,tmp_path/'cancelled',cancelled=lambda:cancelled,progress=progress)
    assert maps and all(value._mmap.closed for value in maps)
    assert json.loads((tmp_path/'cancelled/manifest.json').read_text())['status']=='CANCELLED'
    assert not (tmp_path/'cancelled/run.lock').exists()
    maps.clear()
    case['calibration']={'instrument_gain':0.,'provenance':'Explicit invalid synthetic calibration'}
    with pytest.raises(ProcessingError,match='RAW_CALIBRATION'):
        focus_case(case,tmp_path/'bad_calibration')
    assert maps and all(value._mmap.closed for value in maps)
    assert json.loads((tmp_path/'bad_calibration/manifest.json').read_text())['status']=='FAILED'


def test_bistatic_backprojection_matches_independent_inertial_light_path():
    times=ORIGIN+np.linspace(-.025,.025,21)
    positions=np.stack([state(t) for t in times])
    velocities=np.tile([0.,7500.,0.],(times.size,1))
    delays=np.array([inertial_delay(POINT,t) for t in times])
    rates=np.full(times.size,20e6)
    sample_index=150.37
    starts=delays-sample_index/rates
    x=np.arange(400)-sample_index
    target=np.exp(.83j)
    # A physically band-limited compressed pulse, oversampled in range.
    data=(np.sinc(.35*x)[None,:]*np.exp(-2j*np.pi*FC*delays[:,None])*target).astype(np.complex64)
    image,valid,count=backproject(data,np.ones(data.shape,bool),positions,velocities,
        np.zeros_like(positions),starts,rates,POINT[None,:],carrier_frequency_hz=FC,
        config=FocusConfig(minimum_pulses=20,bistatic_motion=True))
    assert valid[0] and count[0]==times.size
    np.testing.assert_allclose(image[0],target,atol=2e-5)
    stopgo,_,_=backproject(data,np.ones(data.shape,bool),positions,velocities,
        np.zeros_like(positions),starts,rates,POINT[None,:],carrier_frequency_hz=FC,
        config=FocusConfig(minimum_pulses=20,bistatic_motion=False))
    assert abs(stopgo[0]-target)>.01


def test_bypass_packet_writer_roundtrip_is_exact_quantization(tmp_path):
    raw=np.array([1+2j,-3+4j,5-6j,-7-8j]*16,dtype=complex)
    data,_=header(0,1_388_102_418.,pri_count=10,pri_code=37535,swst_code=20000,
        rank=0,count=len(raw))
    path=tmp_path/'independent_bypass.dat'
    path.write_bytes(serialize(data,raw))
    decoded=next(iter_raw_packets(path,platform='S1A')).samples
    np.testing.assert_array_equal(decoded,raw)
