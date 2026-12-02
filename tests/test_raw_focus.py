"""Real ESA-derived packet reference and analytic SAR focusing checks."""
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest

from isce2_s1.errors import ProcessingError, CancelledError
from isce2_s1.focus import FocusConfig, backproject, chirp_replica, range_compress
from isce2_s1.raw import RawSelection, gps_to_utc, inspect_raw, iter_raw_packets
from isce2_s1._vendor.s1isp._huffman import decode, HuffmanDecodingError

DATA=Path(__file__).parent/'data/s1isp'


@pytest.mark.parametrize('name',['000008-txcal','000000-noise','000408-echo'])
@pytest.mark.skipif(
    not all((DATA/(name+suffix)).is_file()
            for name in ('000008-txcal','000000-noise','000408-echo')
            for suffix in ('.dat','.npz')),
    reason='Optional ESA S1ISP reference packets are not included in this checkout',
)
def test_real_reference_packets(name):
    packets=list(iter_raw_packets(DATA/(name+'.dat'),platform='S1B'))
    assert len(packets)==1
    with np.load(DATA/(name+'.npz'),allow_pickle=False) as reference:
        expected=reference['udf']
    np.testing.assert_allclose(packets[0].samples,expected,rtol=2e-7,atol=3e-6)


@pytest.mark.skipif(not (DATA/'000408-echo.dat').is_file(),
                    reason='Optional ESA S1ISP echo packet is not included in this checkout')
def test_raw_inventory_and_selection():
    path=DATA/'000408-echo.dat'
    inventory=inspect_raw(path,platform='S1B')
    assert inventory['packet_count']==1
    assert inventory['groups'][0]['first']['swath_number']==2
    assert not list(iter_raw_packets(path,platform='S1B',selection=RawSelection(swath_number=3)))


@pytest.mark.parametrize('size',[1,5,6,20,68,100])
@pytest.mark.skipif(not (DATA/'000408-echo.dat').is_file(),
                    reason='Optional ESA S1ISP echo packet is not included in this checkout')
def test_truncated_raw_packet_is_error(tmp_path,size):
    p=tmp_path/'cut.dat';p.write_bytes((DATA/'000408-echo.dat').read_bytes()[:size])
    with pytest.raises(ProcessingError,match='RAW_TRUNCATED'):
        list(iter_raw_packets(p,platform='S1B'))


@pytest.mark.parametrize('brc',range(5))
def test_huffman_truncated_codeword_is_bounded(brc):
    with pytest.raises(HuffmanDecodingError):
        decode(np.ones(1,np.uint8),1,brc)


def test_gps_utc_and_future_table_boundary():
    utc=gps_to_utc(1276273467+61863.5/65536)
    expected=datetime(2020,6,15,16,24,9,tzinfo=timezone.utc).timestamp()+61863.5/65536
    assert abs(utc-expected)<1e-6
    with pytest.raises(ProcessingError,match='RAW_LEAP_TABLE_EXPIRED'):
        gps_to_utc(2e9)
    assert np.isfinite(gps_to_utc(2e9,gps_utc_offset_seconds=18))


@pytest.mark.skipif(not (DATA/'000408-echo.dat').is_file(),
                    reason='Optional ESA S1ISP echo packet is not included in this checkout')
def test_raw_cancellation():
    with pytest.raises(CancelledError):
        list(iter_raw_packets(DATA/'000408-echo.dat',platform='S1B',cancelled=lambda:True))


def test_linear_range_compression_peak_and_amplitude():
    replica=chirp_replica(20e6,3e-6,-5e6,10e6/3e-6)
    raw=np.zeros(512,np.complex64)
    amplitude=2+3j;delay=173
    raw[delay:delay+len(replica)]=amplitude*replica
    focused,valid=range_compress(raw,replica)
    assert np.argmax(abs(focused))==delay
    assert valid[delay]
    np.testing.assert_allclose(focused[delay],amplitude,rtol=2e-7,atol=1e-6)
    assert not valid[-len(replica)+1:].any()


def test_range_invalid_support_and_no_circular_leak():
    replica=np.ones(7,np.complex64)
    raw=np.zeros(30,np.complex64);raw[26:]=1
    result,valid=range_compress(raw,replica)
    assert abs(result[:10]).max()<1e-7
    assert not valid[24:].any()
    raw[10]=np.nan
    result,valid=range_compress(raw,replica)
    assert not valid[4:11].any()


def _point_target():
    pulses=31;nsamples=256;frequency=5.405e9
    xyz=np.array([[6378137.,0.,0.]])
    positions=np.column_stack((np.full(pulses,7000000.),np.linspace(-100,100,pulses),np.zeros(pulses)))
    delay=2*np.linalg.norm(positions-xyz,axis=1)/299792458.
    sample_rate=np.full(pulses,20e6)
    centres=np.full(pulses,100.25)
    start=delay-centres/sample_rate
    amplitude=np.exp(.73j)
    source=(np.sinc(np.arange(nsamples)[None,:]-centres[:,None])*
            np.exp(-2j*np.pi*frequency*delay[:,None])*amplitude).astype(np.complex64)
    return source,np.ones(source.shape,np.uint8),positions,np.zeros_like(positions),np.zeros_like(positions),start,sample_rate,xyz


def test_native_backprojection_preserves_point_target_phase():
    arrays=_point_target()
    out,valid,count=backproject(*arrays,carrier_frequency_hz=5.405e9,
        config=FocusConfig(bistatic_motion=False,minimum_pulses=16))
    assert valid.all() and count[0]==31
    assert abs(np.angle(out[0])-.73)<2e-5
    assert abs(abs(out[0])-1)<.015


def test_backprojection_tiles_do_not_change_phase_or_support():
    arrays=_point_target()
    outputs=[]
    for p in [3,31]:
        outputs.append(backproject(*arrays,carrier_frequency_hz=5.405e9,
            config=FocusConfig(bistatic_motion=False,pulse_tile=p,minimum_pulses=16)))
    np.testing.assert_allclose(outputs[0][0],outputs[1][0],rtol=2e-7,atol=2e-7)
    np.testing.assert_array_equal(outputs[0][1],outputs[1][1])
    np.testing.assert_array_equal(outputs[0][2],outputs[1][2])


def test_backprojection_cancellation_and_budget():
    arrays=_point_target()
    with pytest.raises(CancelledError):
        backproject(*arrays,carrier_frequency_hz=5.405e9,cancelled=lambda:True)
    with pytest.raises(ProcessingError,match='FOCUS_RESOURCE_LIMIT'):
        backproject(*arrays,carrier_frequency_hz=5.405e9,config=FocusConfig(maximum_evaluations=1))
