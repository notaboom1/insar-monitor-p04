"""Independent encoded-packet regression for the S1C/D three-RF-path design.

All waveforms here are synthetic. The 12/8+20+20 full-band packet
positions are transcribed from S1CD-PL-ASD-IN06-0013 issue 7, section 9.2.1.
A passing test does not mean IPF parity on a real Level-0 product.
"""
from dataclasses import replace
import numpy as np
import pytest
from isce2_s1.raw_calibration import build_internal_calibration, reconstruct_replica
from isce2_s1.errors import ProcessingError
from tests.raw_calibration_fixture import make_calibration_case


@pytest.mark.parametrize('platform', ['S1C', 'S1D'])
@pytest.mark.parametrize('transmit', ['H', 'V'])
@pytest.mark.parametrize('cross_pol', [False, True])
def test_s1cd_packet_blocks_and_three_path_reconstruction(tmp_path, platform, transmit, cross_pol):
    case = make_calibration_case(tmp_path, platform=platform, transmit=transmit, cross_pol=cross_pol)
    result = build_internal_calibration(case['raw_paths'], platform=platform,
        selected_pulses=case['pulses'], config=case['config'])
    assert result.metadata['platform'] == platform
    assert result.metadata['scientific_acceptance'] is False
    assert result.metadata['pg_records'][0]['spectral']['rf_chain_generation'] == 'S1CD_THREE_PATH'
    assert len(result.metadata['pg_records']) == 2
    gain = result.instrument_gain
    np.testing.assert_allclose(gain, case['expected_gain'], rtol=.006, atol=.006)
    np.testing.assert_allclose(result.range_delay_bias_seconds, -case['delay_seconds'], atol=.01/case['fs'])
    for pg in result.metadata['pg_records']:
        selected = pg['packets']
        # At least one packet in each full-band calibration block.
        assert len(selected) >= 3
        assert {r['sha256'] for r in selected}
    assert np.all(result.quality & 1)


def test_three_path_spectral_quotient_has_independent_oracle():
    rng = np.random.default_rng(27)
    sample_count, sampling = 128, 3e6
    tx = rng.normal(size=sample_count)+1j*rng.normal(size=sample_count)
    rx = rng.normal(size=sample_count)+1j*rng.normal(size=sample_count)
    epdn = np.zeros(sample_count, complex)
    epdn[0] = 1.
    actual, details = reconstruct_replica({'TxCal':tx, 'RxCal':rx, 'EpdnCal':epdn},
        sample_rate_hz=sampling)
    # Analytical convolution since FFT(impulse)=1.
    expected = np.fft.ifft(np.fft.fft(tx)*np.fft.fft(rx))
    np.testing.assert_allclose(actual, expected, rtol=1e-12, atol=1e-12)
    assert details['rf_chain_generation']=='S1CD_THREE_PATH'
    with pytest.raises(ProcessingError, match='RAW_CAL_SPECTRAL_NULL'):
        reconstruct_replica({'TxCal':tx, 'RxCal':rx, 'EpdnCal':np.zeros_like(epdn)},
            sample_rate_hz=sampling)


def test_azimuth_time_bias_is_applied_once_and_has_explicit_policy(tmp_path):
    b=.00031
    case=make_calibration_case(tmp_path, platform='S1C',azimuth_time_bias=b)
    biased=build_internal_calibration(case['raw_paths'],platform='S1C',
        selected_pulses=case['pulses'],config=case['config'])
    baseline=replace(case['config'],azimuth_time_bias_convention='reject_nonzero')
    with pytest.raises(ProcessingError,match='RAW_CAL_AZIMUTH_BIAS'):
        build_internal_calibration(case['raw_paths'],platform='S1C',
            selected_pulses=case['pulses'],config=baseline)
    assert biased.metadata['azimuth_time_bias_convention']=='add_to_processing_epoch'
    assert biased.metadata['azimuth_time_bias_external_ipf_parity_verified'] is False
    # Check that the nominal latch correction and signed AUX bias are both
    # represented in the actual focus-time vector rather than only metadata.
    from isce2_s1.raw import gps_to_utc
    for pulse, got in zip(case['pulses'], biased.transmit_time_bias_seconds):
        epoch=gps_to_utc(pulse.transmit_packet.gps_time)
        expected=epoch+1.439e-6-pulse.transmit_time+b
        assert abs(got-expected)<1e-9


@pytest.mark.parametrize('platform', ['S1C','S1D'])
@pytest.mark.parametrize('transmit', ['H','V'])
def test_s1cd_full_raw_to_focused_point_with_real_decoder(tmp_path, platform, transmit):
    """Synthetic point target encoded as Level-0 packets, then focused through
    the production RAW decoder, measured 20-PRI calibration and native kernel.
    """
    from isce2_s1.focus import FocusConfig, focus_raw
    from isce2_s1.raw import RawSelection
    case = make_calibration_case(tmp_path, platform=platform, transmit=transmit)
    target = tmp_path/'focused'
    result = focus_raw(case['case']['path'],case['case']['orbit'],case['case']['dem'],target,
        platform=platform,latitudes=[-4.01,-4.,-3.99],longitudes=[-.01,0.,.01],
        selection=RawSelection(swath_number=2),
        config=FocusConfig(point_tile=4,pulse_tile=7,minimum_pulses=20,
                           instrument_latch_to_tx_seconds=1.439e-6),
        internal_calibration=case['config'],calibration_raw_paths=case['raw_paths'])
    assert result['status']=='COMPLETED'
    assert result['scientific_acceptance'] is False
    slc = np.load(target/'slc.npy')
    assert abs(abs(slc[1,1]/case['case']['amplitude'])-1)<.015
    assert abs(np.angle(slc[1,1]/case['case']['amplitude'])) < .012


def test_azimuth_time_bias_subtractive_convention_is_explicit(tmp_path):
    bias=.00021
    case=make_calibration_case(tmp_path,platform='S1C',azimuth_time_bias=bias)
    plus=build_internal_calibration(case['raw_paths'],platform='S1C',
        selected_pulses=case['pulses'],config=case['config'])
    minus=build_internal_calibration(case['raw_paths'],platform='S1C',
        selected_pulses=case['pulses'],
        config=replace(case['config'],azimuth_time_bias_convention='subtract_from_processing_epoch'))
    np.testing.assert_allclose(plus.transmit_time_bias_seconds-minus.transmit_time_bias_seconds,
        2*bias,rtol=0,atol=1e-12)
    assert minus.metadata['azimuth_time_bias_external_ipf_parity_verified'] is False
