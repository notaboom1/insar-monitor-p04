"""Independent point-echo tests of the antenna-aware native operator."""
from types import SimpleNamespace

import numpy as np
import pytest

from isce2_s1.focus import FocusConfig, backproject
from isce2_s1.errors import ProcessingError


class MeasuredResponse:
    def __init__(self, response, support=None):
        self.response=np.asarray(response,np.complex64)
        self.support=np.ones(len(response),bool) if support is None else np.asarray(support,bool)

    def evaluate(self, pulse_slice, points):
        return SimpleNamespace(
            response=np.broadcast_to(self.response[pulse_slice,None],(len(self.response[pulse_slice]),len(points))),
            valid=np.broadcast_to(self.support[pulse_slice,None],(len(self.response[pulse_slice]),len(points))),
        )


def independent_echo():
    pulses=29;sample_rate=20e6;frequency=5.405e9
    ground=np.array([[6378137.,0.,0.]])
    positions=np.column_stack((np.full(pulses,7000000.),np.linspace(-120.,120.,pulses),np.zeros(pulses)))
    delay=2*np.linalg.norm(positions-ground,axis=1)/299792458.
    time=np.linspace(-1.,1.,pulses)
    response=(.25+.7*np.exp(-3*time**2))*np.exp(1j*(.8+1.6*time))
    target=1.7*np.exp(.63j)
    raw=(target*response[:,None]*np.sinc(np.arange(256)[None,:]-100.25)*
         np.exp(-2j*np.pi*frequency*delay[:,None])).astype(np.complex64)
    values=(raw,np.ones(raw.shape,np.uint8),positions,np.zeros_like(positions),
            np.zeros_like(positions),delay-100.25/sample_rate,np.full(pulses,sample_rate),ground)
    return values,MeasuredResponse(response),target,frequency


def test_complex_antenna_response_recovers_point_amplitude_and_phase():
    values,model,target,frequency=independent_echo()
    weights=np.linspace(.4,1.8,len(model.response))
    configuration=FocusConfig(bistatic_motion=False,minimum_pulses=8,pulse_tile=7)
    focused,valid,count,details=backproject(*values,carrier_frequency_hz=frequency,
        pulse_weights=weights,config=configuration,antenna=model,return_diagnostics=True)
    assert valid[0] and count[0]==len(model.response)
    assert abs(np.angle(focused[0]/target))<3e-5
    assert abs(abs(focused[0]/target)-1)<.015
    uncorrected,_,_=backproject(*values,carrier_frequency_hz=frequency,
        pulse_weights=weights,config=configuration)
    assert abs(uncorrected[0]-target)>.3
    np.testing.assert_allclose(details['normalization'],np.sum(weights*abs(model.response)**2),rtol=2e-7)
    assert details['antenna_applied'] is True


def test_illumination_support_excludes_unobserved_and_corrupted_pulses():
    values,model,target,frequency=independent_echo()
    model.support[::3]=False
    values[0][::3]*=1e5*np.exp(2j)
    model.response[::3]=np.nan+1j*np.nan
    outputs=[]
    for pulse_tile in (3,29):
        outputs.append(backproject(*values,carrier_frequency_hz=frequency,antenna=model,
            config=FocusConfig(bistatic_motion=False,minimum_pulses=8,pulse_tile=pulse_tile)))
    assert outputs[0][1][0] and outputs[0][2][0]==model.support.sum()
    assert abs(np.angle(outputs[0][0][0]/target))<3e-5
    np.testing.assert_allclose(outputs[0][0],outputs[1][0],atol=3e-7)


def test_supported_nonfinite_response_rejected():
    values,model,_,frequency=independent_echo()
    model.response[0]=np.nan
    with pytest.raises(ProcessingError,match='FOCUS_ANTENNA'):
        backproject(*values,carrier_frequency_hz=frequency,antenna=model,
            config=FocusConfig(bistatic_motion=False))


def test_zero_or_unilluminated_response_cannot_count_as_support():
    values,model,_,frequency=independent_echo()
    model.response[:]=0
    result,valid,count=backproject(*values,carrier_frequency_hz=frequency,antenna=model,
        config=FocusConfig(bistatic_motion=False))
    assert not valid.any() and not count.any() and not result.any()


def test_raw_operator_energy_matches_independent_dense_filter_coefficients():
    values,model,_,frequency=independent_echo()
    rng=np.random.default_rng(38)
    replica=rng.normal(size=17)+1j*rng.normal(size=17)
    energy=float(np.vdot(replica,replica).real)
    half=8;lags=2*half
    covariance=np.zeros(lags,np.complex128)
    for lag in range(min(lags,len(replica))):
        covariance[lag]=np.vdot(replica[:len(replica)-lag],replica[lag:])/energy**2
    pulses=len(model.response);weights=np.linspace(.4,1.8,pulses)
    reference_power=np.linspace(.6,2.3,pulses)
    original_evaluate=model.evaluate
    def evaluate(pulse_slice,points):
        sample=original_evaluate(pulse_slice,points)
        sample.reference_input_power=np.broadcast_to(reference_power[pulse_slice,None],sample.response.shape)
        return sample
    model.evaluate=evaluate
    carrier=2.3e6
    _,_,_,details=backproject(*values,carrier_frequency_hz=frequency,antenna=model,
        range_carrier_hz=carrier,pulse_weights=weights,
        range_noise_covariance=np.tile(covariance,(pulses,1)),return_diagnostics=True,
        config=FocusConfig(bistatic_motion=False,half_width=half,minimum_pulses=8,pulse_tile=7))
    # Independently construct each raw-sample coefficient of interpolation
    # composed with the energy-normalized linear matched filter.
    travel=2*np.linalg.norm(values[2]-values[-1],axis=1)/299792458.
    index=(travel-values[5])*values[6]
    variances=[]
    for location in index:
        sample_indices=np.arange(int(np.floor(location))-half+1,int(np.floor(location))+half+1)
        difference=location-sample_indices
        kernel=np.sinc(difference)*np.sinc(difference/half)
        kernel[np.abs(difference)>=half]=0
        coefficients=kernel*np.exp(2j*np.pi*carrier*difference/20e6)/kernel.sum()
        dense=np.zeros(300,np.complex128)
        for at,coefficient in zip(sample_indices,coefficients):
            dense[at:at+len(replica)]+=coefficient*np.conj(replica)/energy
        variances.append(np.vdot(dense,dense).real)
    contributions=weights**2*abs(model.response)**2*np.array(variances)
    np.testing.assert_allclose(details['raw_operator_noise_energy'],contributions.sum(),rtol=2e-7)
    np.testing.assert_allclose(details['reference_operator_noise_energy'],np.sum(contributions*reference_power),rtol=2e-7)


def test_radiometric_moments_use_exact_accepted_antenna_and_range_support():
    values,model,_,frequency=independent_echo()
    n=len(model.response)
    weights=np.linspace(.7,1.8,n)
    area=np.linspace(2.,4.,n)
    rcs=np.linspace(.4,1.2,n)
    model.support[::4]=False
    values[1][1::5]=0
    geometry_support=np.ones(n,bool);geometry_support[2::7]=False
    class Radiometry:
        def evaluate(self,pulse_slice,points,*,antenna_sample):
            shape=antenna_sample.valid.shape
            return SimpleNamespace(psf_area_weight=np.broadcast_to(area[pulse_slice,None],shape),
                rcs_amplitude_gain=np.broadcast_to(rcs[pulse_slice,None],shape),
                valid=np.broadcast_to(geometry_support[pulse_slice,None],shape))
    outputs=[]
    for tile in (3,n):
        outputs.append(backproject(*values,carrier_frequency_hz=frequency,antenna=model,
            pulse_weights=weights,radiometric_model=Radiometry(),return_diagnostics=True,
            config=FocusConfig(bistatic_motion=False,minimum_pulses=3,pulse_tile=tile)))
    keep=model.support&geometry_support&np.any(values[1],axis=1)
    power=abs(model.response.astype(complex))**2
    for _,valid,counts,details in outputs:
        assert valid[0] and counts[0]==keep.sum()
        np.testing.assert_allclose(details['normalization'],np.sum(weights[keep]*power[keep]),rtol=2e-7)
        np.testing.assert_allclose(details['psf_area_numerator'],np.sum(weights[keep]**2*power[keep]*area[keep]),rtol=2e-7)
        np.testing.assert_allclose(details['rcs_gain_numerator'],np.sum(weights[keep]*power[keep]*rcs[keep]),rtol=2e-7)
    np.testing.assert_allclose(outputs[0][0],outputs[1][0],atol=3e-7)
